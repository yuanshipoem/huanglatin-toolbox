"""生成更新清单 update.json，或生成一对新的更新签名密钥。

由发布流程（tools/build_release.py --manifest 或 CI）调用：
    python tools/make_update_manifest.py --version 1.4.2 \
        --url https://github.com/<owner>/<repo>/releases/download/v1.4.2/HuangLatinToolbox-Setup-1.4.2.exe \
        --notes-file release_notes.md --output dist/update.json

清单格式与 core/update.py 的 parse_manifest 一致；下载地址必须是 HTTPS。
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import sys
from pathlib import Path
import urllib.parse

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import update_signing  # noqa: E402
from core.models import APP_VERSION  # noqa: E402
from core.update import MAX_UPDATE_BYTES, normalize_sha256, parse_manifest, parse_version  # noqa: E402
from ui.update_download import UpdateFileError, expected_size  # noqa: E402


def manifest_for_installer(manifest: Path, installer: Path, checksums: Path) -> None:
    """主流程接在生成清单后，把实际已签名的包的大小和校验值写入该版本清单。"""
    data = json.loads(manifest.read_text(encoding="utf-8"))
    manifest_version = str(data.get("version", "")).lstrip("v")
    if manifest_version != installer.name.removeprefix("HuangLatinToolbox-Setup-").removesuffix(".exe"):
        return
    parse_version(manifest_version)
    installer_name = installer.name
    with installer.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    wanted = urllib.parse.urlsplit(str(data.get("url") or "")).path.rsplit("/", 1)
    if wanted[-1] != installer_name:
        raise UpdateFileError("更新清单的安装包名称与本次构建不一致，停止发布")
    if f"{digest}  {installer.name}" not in checksums.read_text(encoding="utf-8").splitlines():
        raise UpdateFileError("构建的 SHA256SUMS 与本版本安装包不一致，停止发布")
    data["sha256"] = normalize_sha256(digest)
    data["download_size"] = expected_size(installer.stat().st_size)
    # 优先用 GitHub Release 随附的清单；若尚未上传，下载器回退到同版本 URL 的 SHA256SUMS.txt。
    data["checksum_url"] = ""
    manifest.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def verify_release_manifest(manifest: Path, installer: Path, checksums: Path) -> dict:
    """发布前核对清单与实际安装包，防止缺少或写错下载完整性字段。"""
    data = json.loads(manifest.read_text(encoding="utf-8"))
    version = str(data.get("version", "")).lstrip("v")
    try:
        parse_version(version)
    except ValueError as exc:
        raise UpdateFileError("更新清单的版本号无效") from exc
    if installer.name != f"HuangLatinToolbox-Setup-{version}.exe":
        raise UpdateFileError("更新清单版本与安装包文件名不一致，停止发布")
    wanted = urllib.parse.urlsplit(str(data.get("url") or "")).path.rsplit("/", 1)[-1]
    if wanted != installer.name:
        raise UpdateFileError("更新清单的安装包名称与本次构建不一致，停止发布")

    with installer.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    entries = checksums.read_text(encoding="utf-8").splitlines()
    if f"{digest}  {installer.name}" not in entries:
        raise UpdateFileError("构建的 SHA256SUMS 与本版本安装包不一致，停止发布")
    if normalize_sha256(data.get("sha256")) != digest:
        raise UpdateFileError("更新清单缺少或写错了安装包 SHA-256，停止发布")
    if data.get("download_size") != expected_size(installer.stat().st_size):
        raise UpdateFileError("更新清单缺少或写错了安装包大小，停止发布")
    parse_manifest(data, "0")
    return data


def build_manifest(version: str, url: str, notes: str = "", *, size: int = 0,
                   sha256: str = "", checksum_url: str = "") -> dict:
    data = {"version": str(version).lstrip("v"), "url": url, "notes": notes}
    if size or sha256 or checksum_url:
        data.update(download_size=expected_size(size), sha256=normalize_sha256(sha256), checksum_url=checksum_url)
        if not data["sha256"]:
            raise ValueError("SHA-256 必须是 64 位十六进制摘要")
    info = parse_manifest(
        data,
        "0",
    )
    return {
        "version": info.latest or version.lstrip("v"),
        "url": info.url or url,
        "notes": info.notes,
        **({key: data[key] for key in ("download_size", "sha256", "checksum_url")}
           if size or sha256 or checksum_url else {}),
    }


def file_sha256(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with Path(path).open("rb") as stream:
        while True:
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            digest.update(chunk)
    return digest.hexdigest(), size


def build_signed_manifest(
    version: str,
    asset: Path,
    *,
    asset_url: str,
    release_url: str,
    notes: str = "",
    published_at: str = "",
    seed: bytes | None = None,
    enforce_builtin_key: bool = True,
    filename: str = "HuangLatinToolbox.exe",
) -> dict:
    """生成 schema 2 自更新清单；签名覆盖除 signature 外的整个规范化正文。"""
    version = str(version).strip().lstrip("vV")
    parse_version(version)
    asset = Path(asset)
    if not asset.is_file():
        raise ValueError(f"更新包不存在：{asset}")
    if not filename.lower().endswith(".exe") or any(c in filename for c in '<>:"/\\|?*'):
        raise ValueError("更新包文件名不安全")
    if not asset_url.lower().startswith("https://") or not release_url.lower().startswith("https://"):
        raise ValueError("更新包地址和版本说明地址必须使用 HTTPS")
    digest, size = file_sha256(asset)
    if not (0 < size <= MAX_UPDATE_BYTES):
        raise ValueError("更新包大小不在允许范围内")
    signing_key = update_signing.load_signing_seed() if seed is None else seed
    public = update_signing.public_key_from_seed(signing_key)
    if enforce_builtin_key:
        if update_signing.public_key_b64(public) != update_signing.UPDATE_PUBLIC_KEY_B64:
            raise ValueError("签名私钥与程序内置更新公钥不匹配，拒绝生成清单")
    payload = {
        "schema": 2,
        "version": version,
        "published_at": str(published_at).strip(),
        "notes": str(notes or "").strip()[:2000],
        "url": release_url,
        "asset": {
            "filename": filename,
            "url": asset_url,
            "size": size,
            "sha256": digest,
        },
    }
    payload["signature"] = update_signing.make_signature_document(payload, signing_key)
    return payload


def verify_signed_release(manifest_path: Path, asset: Path) -> dict:
    """发布前独立复核：二进制大小/哈希和清单 Ed25519 签名都必须通过。"""
    data = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    info = parse_manifest(data, "0")
    if not info.can_self_update:
        raise UpdateFileError("签名清单不是可自更新清单")
    digest, size = file_sha256(Path(asset))
    if info.download_sha256 != digest or info.download_size != size:
        raise UpdateFileError("签名清单的更新包哈希或大小与实际文件不一致")
    return data


def generate_signing_key() -> dict[str, str]:
    seed = os.urandom(32)
    public = update_signing.public_key_from_seed(seed)
    return {
        "private_key_base64": base64.b64encode(seed).decode("ascii"),
        "public_key_base64": update_signing.public_key_b64(public),
        "key_id": update_signing.key_id_for(public),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成黄拉丁工具箱更新清单 update.json")
    parser.add_argument("--version", default="", help="新版本号，例如 1.4.2")
    parser.add_argument("--generate-key", action="store_true", help="生成新的 Ed25519 更新签名密钥（只在 stdout 打印一次）")
    parser.add_argument("--url", default="", help="旧版安装包/版本说明的 HTTPS 地址")
    parser.add_argument("--asset", default="", help="v2：签名自更新 exe 的本地路径")
    parser.add_argument("--asset-url", default="", help="v2：exe 的 HTTPS 下载地址")
    parser.add_argument("--release-url", default="", help="v2：版本说明页 HTTPS 地址")
    parser.add_argument("--sign-key", default="", help="v2：Ed25519 32 字节基钥（路径/base64/hex），也可用环境变量")
    parser.add_argument("--published-at", default="", help="v2：ISO 时间戳（UTC）")
    parser.add_argument("--size", type=int, default=0, help="安装包大小(字节)")
    parser.add_argument("--sha256", default="", help="安装包 SHA-256 值，也可用下载工具生成")
    parser.add_argument("--checksum-url", default="", help="同一版本发布的 SHA256SUMS.txt 地址")
    notes = parser.add_mutually_exclusive_group()
    notes.add_argument("--notes", default="", help="更新说明文本")
    notes.add_argument("--notes-file", help="从文本文件读取更新说明")
    parser.add_argument("--output", default="dist/update.json", help="输出路径")
    args = parser.parse_args(argv)

    if args.generate_key:
        print(json.dumps(generate_signing_key(), ensure_ascii=False, indent=2))
        print(
            "请把 private_key_base64 保存为仓库 Secret HUANGLATIN_UPDATE_SIGNING_KEY；"
            "将 public_key_base64 与 key_id 写入 core/update_signing.py 后再构建正式版。",
            file=sys.stderr,
        )
        return 0
    if not args.version:
        parser.error("需要 --version（生成密钥请用 --generate-key）")

    text = args.notes
    if args.notes_file:
        text = Path(args.notes_file).read_text(encoding="utf-8")
    try:
        if args.asset:
            if not args.asset_url or not args.release_url:
                raise ValueError("v2 清单必须同时提供 --asset-url 与 --release-url")
            seed = update_signing.load_signing_seed(args.sign_key)
            data = build_signed_manifest(
                args.version,
                Path(args.asset),
                asset_url=args.asset_url,
                release_url=args.release_url,
                notes=text,
                published_at=args.published_at,
                seed=seed,
            )
        else:
            if not args.url:
                raise ValueError("旧版清单需要 --url；自更新清单请使用 --asset")
            parse_version(args.version)
            data = build_manifest(args.version, args.url, text, size=args.size, sha256=args.sha256, checksum_url=args.checksum_url)
    except (ValueError, OSError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已写入 {target}（版本 {data['version']}）")
    if data.get("schema") == 2:
        print(f"已签名：key_id={data['signature']['key_id']}；内置程序版本 {APP_VERSION}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
