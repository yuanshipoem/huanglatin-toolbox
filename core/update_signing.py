"""更新清单的 Ed25519 签名与验签（纯标准库，无第三方依赖）。

发布机器用 `tools/make_update_manifest.py --sign-key ...` 或环境变量
HUANGLATIN_UPDATE_SIGNING_KEY 提供 32 字节基钥（base64/hex）；私钥绝不进仓库
或程序。客户端只内置公钥，验签失败、缺少签名或密钥 ID 不匹配的一律不接受。
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Mapping

# 2^255 - 19；Ed25519 的 b 参数固定为 256
_P = 2**255 - 19
_L = 2**252 + 27742317777372353535851937790883648493
_D = (-121665 * pow(121666, _P - 2, _P)) % _P
_I = pow(2, (_P - 1) // 4, _P)
_B = (
    15112221349535400772501151409588531511454012693041857206046113283949847762202,
    46316835694926478169428394003475163141307993866256225615783033603165251855960,
)

# 由 tools/make_update_manifest.py --generate-key 生成；对应私钥只放在发布环境。
# key_id 是公钥 SHA-256 的前 16 位十六进制，签名文件与之共同校验。
UPDATE_SIGNING_KEY_ID = "7bb8a5eee59370ed"
UPDATE_PUBLIC_KEY_B64 = "SRMxryCB3R/+RVIpNyN5+MTK7vDudJnxqXFRr22iV6E="

UPDATE_SIGNATURE_MAX_BYTES = 4096
ENV_SIGNING_KEY = "HUANGLATIN_UPDATE_SIGNING_KEY"


class SignatureError(ValueError):
    """签名文件或签名密钥不符合要求。"""


def _point_add(left, right):
    x1, y1, z1, t1 = left
    x2, y2, z2, t2 = right
    a = ((y1 - x1) * (y2 - x2)) % _P
    b = ((y1 + x1) * (y2 + x2)) % _P
    c = (t1 * 2 * _D * t2) % _P
    d = (z1 * 2 * z2) % _P
    e = (b - a) % _P
    f = (d - c) % _P
    g = (d + c) % _P
    h = (b + a) % _P
    return (e * f % _P, g * h % _P, f * g % _P, e * h % _P)


def _point_mul(scalar: int, point):
    result = (0, 1, 1, 0)
    addend = point
    while scalar:
        if scalar & 1:
            result = _point_add(result, addend)
        addend = _point_add(addend, addend)
        scalar >>= 1
    return result


def _point_compress(point) -> bytes:
    x, y, z, _t = point
    inv_z = pow(z, _P - 2, _P)
    x = x * inv_z % _P
    y = y * inv_z % _P
    encoded = y | ((x & 1) << 255)
    return encoded.to_bytes(32, "little")


def _point_decompress(raw: bytes):
    if len(raw) != 32:
        raise SignatureError("Ed25519 点长度错误")
    value = int.from_bytes(raw, "little")
    sign = value >> 255
    y = value & ((1 << 255) - 1)
    if y >= _P:
        raise SignatureError("Ed25519 点无效")
    y2 = y * y % _P
    x2 = (y2 - 1) * pow(_D * y2 + 1, _P - 2, _P) % _P
    x = pow(x2, (_P + 3) // 8, _P)
    if x * x % _P != x2:
        x = x * _I % _P
    if x * x % _P != x2:
        raise SignatureError("Ed25519 点无效")
    if x == 0 and sign:
        raise SignatureError("Ed25519 点无效")
    if x & 1 != sign:
        x = _P - x
    return (x, y, 1, x * y % _P)


def public_key_from_seed(seed: bytes) -> bytes:
    if len(seed) != 32:
        raise SignatureError("Ed25519 私钥必须是 32 字节")
    digest = hashlib.sha512(seed).digest()
    scalar = int.from_bytes(digest[:32], "little")
    scalar &= (1 << 254) - 8
    scalar |= 1 << 254
    return _point_compress(_point_mul(scalar, (*_B, 1, _B[0] * _B[1] % _P)))


def ed25519_sign(seed: bytes, message: bytes) -> bytes:
    """RFC 8032 纯 Ed25519。仅发布工具调用，私钥不进入客户端运行路径。"""
    if len(seed) != 32:
        raise SignatureError("Ed25519 私钥必须是 32 字节")
    digest = hashlib.sha512(seed).digest()
    scalar = int.from_bytes(digest[:32], "little")
    scalar &= (1 << 254) - 8
    scalar |= 1 << 254
    public = public_key_from_seed(seed)
    nonce = int.from_bytes(hashlib.sha512(digest[32:] + message).digest(), "little") % _L
    r_encoded = _point_compress(_point_mul(nonce, (*_B, 1, _B[0] * _B[1] % _P)))
    challenge = int.from_bytes(hashlib.sha512(r_encoded + public + message).digest(), "little") % _L
    s = (nonce + challenge * scalar) % _L
    return r_encoded + s.to_bytes(32, "little")


def ed25519_verify(public_key: bytes, message: bytes, signature: bytes) -> bool:
    if len(public_key) != 32 or len(signature) != 64:
        return False
    try:
        a_point = _point_decompress(public_key)
        r_point = _point_decompress(signature[:32])
    except SignatureError:
        return False
    s = int.from_bytes(signature[32:], "little")
    if s >= _L:
        return False
    challenge = int.from_bytes(
        hashlib.sha512(signature[:32] + public_key + message).digest(), "little"
    ) % _L
    base = (*_B, 1, _B[0] * _B[1] % _P)
    left = _point_mul(s, base)
    right = _point_add(r_point, _point_mul(challenge, a_point))
    return _point_compress(left) == _point_compress(right)


def key_id_for(public_key: bytes) -> str:
    return hashlib.sha256(public_key).hexdigest()[:16]


def canonical_manifest_bytes(payload: Mapping[str, Any]) -> bytes:
    """签名覆盖的规范化字节：按 key 排序、紧凑 UTF-8 JSON，不含 signature 字段。"""
    body = {key: value for key, value in payload.items() if key != "signature"}
    return json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _decode_key_text(text: str, *, allow_prefix: bool = False) -> bytes:
    raw = str(text or "").strip()
    if allow_prefix and raw.startswith("ed25519:"):
        raw = raw.split(":", 1)[1]
    for decoder in (lambda v: base64.b64decode(v, validate=True),):
        try:
            value = decoder(raw)
            if len(value) == 32:
                return value
        except (binascii.Error, ValueError):
            pass
    try:
        value = bytes.fromhex(raw)
        if len(value) == 32:
            return value
    except ValueError:
        pass
    raise SignatureError("密钥必须是 32 字节的 base64 或十六进制")


def load_signing_seed(explicit: str = "") -> bytes:
    """发布工具读取私钥：命令行/环境变量优先，也允许本地未跟踪密钥文件路径。"""
    raw = explicit or os.environ.get(ENV_SIGNING_KEY, "")
    if raw and "\n" not in raw and "\r" not in raw and len(raw) < 1024:
        # Windows 盘符路径本身带冒号，不能因 "C:\\..." 就把它误当成 base64。
        try:
            candidate = Path(raw).expanduser()
            if candidate.is_file():
                raw = candidate.read_text(encoding="utf-8").strip()
        except OSError:
            pass
    if not raw:
        raise SignatureError(f"缺少更新签名私钥：设置 {ENV_SIGNING_KEY} 或传 --sign-key")
    return _decode_key_text(raw)


def signing_public_key(seed: bytes) -> bytes:
    return public_key_from_seed(seed)


def make_signature_document(body: Mapping[str, Any], seed: bytes) -> dict[str, str]:
    public = public_key_from_seed(seed)
    return {
        "alg": "ed25519",
        "key_id": key_id_for(public),
        "signature": base64.b64encode(ed25519_sign(seed, canonical_manifest_bytes(body))).decode("ascii"),
    }


def verify_signature_document(
    body: Mapping[str, Any],
    document: Mapping[str, Any] | str | bytes,
    public_key_b64: str | None = None,
    key_id: str | None = None,
) -> dict[str, str]:
    """验证清单与签名文件，成功返回签名文档；任何异常统一为 SignatureError。"""
    if isinstance(document, (str, bytes)):
        try:
            document = json.loads(document)
        except (TypeError, ValueError) as exc:
            raise SignatureError("更新签名文件不是有效 JSON") from exc
    if not isinstance(document, Mapping):
        raise SignatureError("更新签名文件必须是 JSON 对象")
    if str(document.get("alg") or "") != "ed25519":
        raise SignatureError("不支持的更新签名算法")
    expected_key = str(public_key_b64 if public_key_b64 is not None else UPDATE_PUBLIC_KEY_B64).strip()
    if not expected_key:
        raise SignatureError("程序未内置更新验签公钥")
    try:
        public = _decode_key_text(expected_key, allow_prefix=True)
    except SignatureError as exc:
        raise SignatureError("程序内置的更新公钥无效") from exc
    expected_id = key_id or UPDATE_SIGNING_KEY_ID or key_id_for(public)
    if expected_id and str(document.get("key_id") or "") != expected_id:
        raise SignatureError("更新签名密钥 ID 不匹配")
    try:
        signature = base64.b64decode(str(document.get("signature") or ""), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise SignatureError("更新签名不是有效 base64") from exc
    if len(signature) != 64:
        raise SignatureError("更新签名长度错误")
    if not ed25519_verify(public, canonical_manifest_bytes(body), signature):
        raise SignatureError("更新清单签名验证失败")
    return {"alg": "ed25519", "key_id": key_id_for(public), "signature": base64.b64encode(signature).decode("ascii")}


def public_key_b64(public: bytes) -> str:
    return base64.b64encode(public).decode("ascii")
