"""生成更新清单 update.json。

由发布流程（tools/build_release.py --manifest 或 CI）调用：
    python tools/make_update_manifest.py --version 1.4.2 \
        --url https://github.com/<owner>/<repo>/releases/download/v1.4.2/HuangLatinToolbox-Setup-1.4.2.exe \
        --notes-file release_notes.md --output dist/update.json

清单格式与 core/update.py 的 parse_manifest 一致；下载地址必须是 HTTPS。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
import urllib.parse

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.update import normalize_sha256, parse_manifest, parse_version  # noqa: E402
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成黄拉丁工具箱更新清单 update.json")
    parser.add_argument("--version", required=True, help="新版本号，例如 1.4.2")
    parser.add_argument("--url", required=True, help="安装包的 HTTPS 下载地址")
    parser.add_argument("--size", type=int, default=0, help="安装包大小(字节)")
    parser.add_argument("--sha256", default="", help="安装包 SHA-256 值，也可用下载工具生成")
    parser.add_argument("--checksum-url", default="", help="同一版本发布的 SHA256SUMS.txt 地址")
    notes = parser.add_mutually_exclusive_group()
    notes.add_argument("--notes", default="", help="更新说明文本")
    notes.add_argument("--notes-file", help="从文本文件读取更新说明")
    parser.add_argument("--output", default="dist/update.json", help="输出路径")
    args = parser.parse_args(argv)

    text = args.notes
    if args.notes_file:
        text = Path(args.notes_file).read_text(encoding="utf-8")
    try:
        parse_version(args.version)
        data = build_manifest(args.version, args.url, text, size=args.size, sha256=args.sha256, checksum_url=args.checksum_url)
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已写入 {target}（版本 {data['version']}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
