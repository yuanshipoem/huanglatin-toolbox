"""生成更新清单 update.json。

由发布流程（tools/build_release.py --manifest 或 CI）调用：
    python tools/make_update_manifest.py --version 1.4.2 \
        --url https://github.com/<owner>/<repo>/releases/download/v1.4.2/HuangLatinToolbox-Setup-1.4.2.exe \
        --notes-file release_notes.md --output dist/update.json

清单格式与 core/update.py 的 parse_manifest 一致；下载地址必须是 HTTPS。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.update import parse_manifest, parse_version  # noqa: E402


def build_manifest(version: str, url: str, notes: str = "") -> dict:
    info = parse_manifest(
        {
            "version": version,
            "url": url,
            "notes": notes,
        },
        "0",
    )
    return {
        "version": info.latest or version.lstrip("v"),
        "url": info.url or url,
        "notes": info.notes,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成黄拉丁工具箱更新清单 update.json")
    parser.add_argument("--version", required=True, help="新版本号，例如 1.4.2")
    parser.add_argument("--url", required=True, help="安装包的 HTTPS 下载地址")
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
        data = build_manifest(args.version, args.url, text)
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
