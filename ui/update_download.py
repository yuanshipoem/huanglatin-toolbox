"""安装包的纯文件操作：异步 HTTP 下载与就地验签式校验。

下载器只接受明确的新版本 HTTPS 地址；暂停保留已收字节，续传有些服务器会
强制 206 + 精确 Content-Range。未完成或校验失败的文件不会交给系统运行。
这里只做版本声明完整性检查，不等价于 Windows Authenticode 签名认证。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import tempfile
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping

from core import models as _core_models
from core.update import MAX_UPDATE_BYTES, checksum_for_file, is_newer, normalize_sha256

APP_VERSION = _core_models.APP_VERSION


class UpdateFileError(ValueError):
    pass


def is_unusable_installer(meta: Mapping) -> bool:
    """旧清单缺少大小，只有直接提供哈希时才可以预取并下载。"""
    has_hash = bool(
        normalize_sha256(meta.get("download_sha256"))
        or (
            str(meta.get("checksum_url") or "").startswith("https://")
            and str(meta.get("checksum_url") or "").startswith(
                str(meta.get("download_url") or "").rsplit("/", 1)[0] + "/"
            )
        )
    )
    return not has_hash


class UpdateCancelled(Exception):
    pass


def expected_size(value: object) -> int:
    if value in (None, 0, ""):
        return 0
    if isinstance(value, bool) or not isinstance(value, int) or value < 1024 or value > MAX_UPDATE_BYTES:
        raise UpdateFileError("安装包大小信息无效")
    return value


def safe_download_name(value: str, expected: str | None = None) -> str:
    name = str(value or "").strip()
    if (not name or name != Path(name).name or name in (".", "..") or name.endswith((".", " "))
            or any(c in name for c in '<>:"/\\|?*') or not name.lower().endswith(".exe")):
        raise UpdateFileError("安装包文件名无效")
    if expected and name.casefold() != expected.casefold():
        raise UpdateFileError("安装包与目标版本不匹配")
    return name


def update_expected(meta: Mapping) -> dict:
    return {k: meta.get(k, "") for k in (
        "current", "latest", "download_url", "download_name", "download_size",
        "download_sha256", "download_sha256_url", "published_at",
    )}


def _app_version() -> str:
    return str(globals().get("APP_VERSION") or getattr(_core_models, "APP_VERSION", ""))


def check_expected(meta: Mapping, current_version: str | None = None) -> None:
    if current_version is None:
        current_version = _app_version()
    if meta.get("current") != current_version:
        raise UpdateFileError("版本已变化，请重新检查更新")
    latest = str(meta.get("latest") or "")
    if not is_newer(latest, current_version):
        raise UpdateFileError("目标版本不比当前版本新")
    expected_size(meta.get("download_size", 0))
    if meta.get("download_sha256"):
        normalize_sha256(meta.get("download_sha256"))
    url = str(meta.get("download_url") or "")
    if not url:
        if meta.get("download_sha256") or meta.get("download_size"):
            raise UpdateFileError("安装包下载地址无效")
    else:
        if urllib.parse.urlsplit(url).scheme != "https":
            raise UpdateFileError("安装包下载地址无效")
        if (meta.get("download_name") and latest not in str(meta.get("download_name"))
                and latest not in url and latest in str(meta.get("download_sha256_url") or "")):
            raise UpdateFileError("版本已变化，请重新检查更新")


def verify_installer(meta: Mapping, path: Path) -> str:
    check_expected(meta)
    if not path.is_file() or any(p.is_symlink() for p in (path, *path.parents)):
        raise UpdateFileError("安装包不存在或路径不安全")
    want = expected_size(meta.get("download_size", 0))
    size = path.stat().st_size
    if size > MAX_UPDATE_BYTES or (want and size != want):
        raise UpdateFileError("安装包大小与发布信息不符")
    actual = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            actual.update(chunk)
    return actual.hexdigest()


def validate_installer(meta: Mapping, path: Path, expected_hash: str) -> str:
    digest = normalize_sha256(expected_hash)
    if not digest:
        raise UpdateFileError("发布文件尚未提供 SHA-256")
    if verify_installer(meta, path) != digest:
        raise UpdateFileError("SHA-256 与发布校验值不符")
    return digest


def atomic_json(path: Path, payload: Mapping) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def load_expected(meta: Mapping, directory: Path) -> bool:
    """从本地缓存取回以前发布的校验值；不信任或丢失就必须查看原始校验文件。"""
    try:
        data = json.loads((directory / "expected.json").read_text(encoding="utf-8"))
        return isinstance(data, dict) and update_expected(data) == update_expected(meta) and bool(normalize_sha256(data.get("download_sha256")))
    except (OSError, ValueError):
        return False


def read_checksum_list(meta: Mapping, raw: bytes) -> tuple[str, bool]:
    try:
        text = raw[:65536].decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise UpdateFileError("校验文件不是 UTF-8 文本") from e
    digest = checksum_for_file(text, str(meta.get("download_name") or ""))
    if not digest:
        raise UpdateFileError("校验文件中没有这个安装包")
    declared = normalize_sha256(meta.get("download_sha256"))
    if declared and digest != declared:
        raise UpdateFileError("校验文件与发布清单的摘要不一致")
    return digest, bool(declared)


@dataclass(frozen=True)
class Collected:
    digest: str = ""
    checksum_list: bytes = b""
    matching: bool = False
    error: str = ""


def fetch_release_proof(urls: tuple[str, ...], name: str, expected: str, *,
                        opener: Callable | None = None, stop: threading.Event | None = None,
                        max_budget: dict | None = None) -> Collected:
    """补取 GitHub 同一 tag 的 SHA256SUMS；同时存在两个不同摘要值则拒绝。"""
    allowed = {"github.com", "api.github.com", "objects.githubusercontent.com"}
    opener = opener or urllib.request.urlopen
    remaining = max_budget if max_budget is not None else {"bytes": 24 * 1024 * 1024}
    declared = normalize_sha256(expected)
    found: list[str] = []
    error = ""
    for raw in urls:
        if stop is not None and stop.is_set():
            return Collected(error="下载已取消")
        try:
            url = urllib.parse.urlsplit(raw)
            if remaining["bytes"] <= 0:
                return Collected(error="校验文件响应超过大小上限")
            if url.scheme != "https" or (url.hostname or "").lower() not in allowed:
                continue
            if any(seg in ("..", ".") for seg in url.path.split("/")):
                raise UpdateFileError("校验文件地址无效")
            req = urllib.request.Request(raw, headers={"User-Agent": f"HuangLatinToolbox/{_app_version()}", "Accept": "application/octet-stream"})
            with opener(req, timeout=12) as reply:
                if urllib.parse.urlsplit(reply.geturl()).scheme != "https":
                    continue
                length = reply.headers.get("Content-Length", "")
                if length and (not length.isdecimal() or int(length) > 65536):
                    raise UpdateFileError("校验文件过大")
                chunk = reply.read(min(65537, remaining["bytes"] + 1))
                remaining["bytes"] -= len(chunk)
                if len(chunk) > 65536:
                    raise UpdateFileError("校验文件过大")
                if len(chunk) == 65537 or not length and reply.read(1):
                    return Collected(error="校验文件响应超过大小上限")
            digest, matched = read_checksum_list({"download_name": name, "download_sha256": declared}, chunk)
            if digest not in found:
                found.append(digest)
            if found[0] != digest:
                return Collected(error="发布时同时公布了不同的校验值，暂停打开安装包")
            return Collected(digest=digest, checksum_list=chunk, matching=bool(matched))
        except UpdateFileError as exc:
            return Collected(error=str(exc))
        except (OSError, ValueError) as exc:
            error = str(exc) or error
    return Collected(error=error or "未能取得发布方校验值，请重新检查更新或到发布页核对")


class InstallerDownload:
    """可取消的下载引擎，不触碰 Qt，也不启动任何新进程。"""

    def __init__(self, directory: Path, meta: Mapping, *, opener: Callable | None = None):
        check_expected(meta)
        self.directory = directory
        self.meta = update_expected(meta)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.name = safe_download_name(str(self.meta.get("download_name") or ""), f"HuangLatinToolbox-Setup-{self.meta.get('latest', '')}.exe")
        self.path = self.directory / self.name
        self.part = self.directory / (self.name + ".download")
        self.verified = self.directory / (self.name + ".ready.json")
        self.opener = opener or urllib.request.urlopen
        self.proof_budget = {"bytes": 24 * 1024 * 1024}

    def _response(self, current: int, offset: int):
        headers = {"User-Agent": f"HuangLatinToolbox/{_app_version()}", "Accept": "application/octet-stream", "Range": f"bytes={offset}-"}
        request = urllib.request.Request(self.meta["download_url"], headers=headers)
        reply = self.opener(request, timeout=15)
        try:
            final = urllib.parse.urlsplit(reply.geturl())
            if final.scheme != "https":
                raise UpdateFileError("下载被重定向至不安全的地址")
            # 永远不能把 HTTP 错误响应的正文追加到安装包。
            status = getattr(reply, "status", 200)
            if offset and status == 416:
                raise UpdateFileError("服务器拒绝续传，请取消并重新下载")
            if offset and status != 206 and offset != current:
                raise UpdateFileError("服务器不支持断点续传，请取消并重新下载")
            if status == 206:
                content_range = reply.headers.get("Content-Range", "").strip()
                match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+|\*)", content_range)
                if offset and not match or match and int(match.group(1)) != offset:
                    raise UpdateFileError("续传区间与已下载的文件不连续")
                if match and match.group(3) != "*":
                    tail = int(match.group(3))
                    want = expected_size(self.meta.get("download_size", 0))
                    if want and tail != want:
                        raise UpdateFileError("续传长度与发布大小不符")
            elif status == 200:
                if offset != current:
                    raise UpdateFileError("服务器要求从头下载，请取消后重试")
            else:
                raise UpdateFileError(f"下载返回 HTTP {status}")
            return reply, status
        except Exception:
            reply.close()
            raise

    def collect_checksum(self, stop: threading.Event) -> str:
        expected_url = str(self.meta.get("download_sha256_url") or "")
        probe = {"download_name": self.name, "download_sha256": self.meta.get("download_sha256", "")}
        urls = [url for url in (self.meta.get("checksum_url"), expected_url, self.meta["download_url"].rsplit("/", 1)[0] + "/SHA256SUMS.txt") if url]
        proof = Collected()
        for index, url in enumerate(dict.fromkeys(urls)):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": f"HUANG_TEST/{_app_version()}", "Accept": "application/octet-stream"})
                with self.opener(req, timeout=12) as reply:
                    if urllib.parse.urlsplit(reply.geturl()).scheme != "https":
                        raise UpdateFileError("校验文件被跳转到不安全的地址")
                    chunk = reply.read(65537)
                    if len(chunk) > 65536 or reply.read(1):
                        raise UpdateFileError("校验文件过大")
                digest, matched = read_checksum_list(probe, chunk)
                proof = Collected(digest=digest, checksum_list=chunk, matching=matched)
                if matched and expected_url and expected_url != url and str(self.meta.get("checksum_url") or "") == url:
                    raise UpdateFileError("更新清单的校验文件与同一版本发布中的 SHA256SUMS 不一致")
                break
            except (OSError, ValueError, UpdateFileError) as exc:
                if index + 1 >= len(dict.fromkeys(urls)):
                    raise UpdateFileError(f"未能取得发布校验值：{exc}") from exc
        if not proof.digest:
            raise UpdateFileError("未取得发布校验值")
        self.meta["download_sha256"] = proof.digest
        atomic_json(self.directory / "expected.json", self.meta)
        return proof.digest

    def run(self, progress: Callable[[int, int], None], stop: threading.Event) -> Path:
        if load_expected(self.meta, self.directory):
            cached = json.loads((self.directory / "expected.json").read_text(encoding="utf-8"))
            self.meta["download_sha256"] = normalize_sha256(cached.get("download_sha256"))
        else:
            self.collect_checksum(stop)
        current = self.part.stat().st_size if self.part.exists() else 0
        want = expected_size(self.meta.get("download_size", 0))
        if current > MAX_UPDATE_BYTES or (want and current > want):
            raise UpdateFileError("已下载的部分大小与发布不符，请重新下载")
        if current != want:
            if not load_expected(self.meta, self.directory):
                self.collect_checksum(stop)
            if stop.is_set():
                raise UpdateCancelled()
            reply, _ = self._response(current, current)
            self.part.parent.mkdir(parents=True, exist_ok=True)
            with reply, self.part.open("ab") as handle:
                while not want or current != want:
                    if stop.is_set():
                        raise UpdateCancelled()
                    # read1 可保留已收字节，等待下一段网络数据时也能响应取消。
                    amount = min(128 * 1024, want - current) if want else 128 * 1024
                    try:
                        data = reply.read1(amount)
                    except Exception as exc:
                        raise UpdateFileError("连接中断，可继续下载") from exc
                    if not data:
                        if not want:
                            break
                        raise UpdateFileError("连接提前结束，可继续下载")
                    handle.write(data)
                    current += len(data)
                    progress(current, want)
                    if current > MAX_UPDATE_BYTES:
                        raise UpdateFileError("下载超过安装包大小上限")
                # 无 Content-Length 也接受有上限的摘要文件；不进无限流。
                if not want and reply.read(1):
                    raise UpdateFileError("下载超过发布校验值的大小范围")
        got = self.collect_checksum(stop)
        digest = validate_installer(self.meta, self.part, got)
        atomic_json(self.verified, {"name": self.name, "sha256": digest, "size": current, "latest": self.meta["latest"]})
        self.part.replace(self.path)
        return self.path

    def accept_existing(self, digest: str) -> bool:
        """文件经过同版摘要校验后，保留缓存证明用于再次打开。"""
        if not load_expected(self.meta, self.directory):
            return False
        try:
            validate_installer(self.meta, self.path, digest)
            proof = json.loads(self.verified.read_text(encoding="utf-8"))
            return proof.get("sha256") == digest and proof.get("size") == self.path.stat().st_size and proof.get("latest") == self.meta["latest"]
        except (OSError, ValueError):
            return False


def stage_installer(source: Path, target: Path, expected: str | None = None) -> Path:
    """安装器在运行时无法覆盖，先创建同目录的启动副本，校验后原子替换。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="HuangLatin-update-", suffix=".exe", dir=str(target.parent))
    os.close(fd)
    temp = Path(name)
    try:
        shutil.copyfile(source, temp)
        def digest(path: Path) -> str:
            result = hashlib.sha256()
            with path.open("rb") as stream:
                while data := stream.read(1024 * 1024):
                    result.update(data)
            return result.hexdigest()
        if digest(temp) != digest(source):
            raise UpdateFileError("更新副本校验失败，暂未打开")
        if expected and digest(temp) != normalize_sha256(expected):
            raise UpdateFileError("更新副本校验失败，暂未打开")
        temp.replace(target)
        return target
    finally:
        if temp.exists():
            temp.unlink()


def launch_after_exit(target: Path, *, spawn=shutil.which) -> bool:
    """在永久退出前安排独立 PowerShell 等待本进程结束、再拉起已确认的安装器。"""
    powershell = spawn("powershell.exe")
    if not powershell or os.environ.get("HUANGLATIN_DISABLE_UPDATE_LAUNCH") == "1":
        return False
    script = (
        f"$owned={int(os.getpid())}; "
        "$p=Get-Process -Id $owned -ErrorAction SilentlyContinue; "
        "if ($p) { [void]$p.WaitForExit(15000) }; "
        "if (-not $p -or $p.HasExited) { "
        "if (Test-Path -LiteralPath $env:HUANGLATIN_UPDATE_TARGET -PathType Leaf) { "
        "Start-Process -FilePath $env:HUANGLATIN_UPDATE_TARGET } }"
    )
    try:
        env = {k: v for k, v in os.environ.items() if not k.startswith("PSModule")}
        env["HUANGLATIN_UPDATE_TARGET"] = str(target)
        # detach -> 启动按钮已经完成交接，不把 UAC/安装器的等待阻塞在主窗口中。
        subprocess.Popen([powershell, "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", script],
                         env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         close_fds=True)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def proof_report(metadata: Mapping, digest: str) -> dict:
    """本地可读的校验报告，未做 Authenticode 时不称“已验证签名”。"""
    return {**update_expected(metadata), "sha256": digest, "verified": "sha256-and-size", "authenticode": "not-checked"}
