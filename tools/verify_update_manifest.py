"""在发布前校验 dist/update.json 已写入与安装包一致的完整性字段。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.make_update_manifest import verify_release_manifest, verify_signed_release  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="校验黄拉丁工具箱更新清单的安装包完整性字段")
    parser.add_argument("--manifest", type=Path, default=ROOT / "dist" / "update.json")
    parser.add_argument("--installer", type=Path, help="默认按清单版本从清单同目录查找安装包")
    parser.add_argument("--asset", type=Path, help="v2 签名自更新 exe，默认 dist/HuangLatinToolbox.exe")
    parser.add_argument("--checksums", type=Path, default=ROOT / "dist" / "SHA256SUMS.txt")
    args = parser.parse_args(argv)
    try:
        data = json.loads(args.manifest.read_text(encoding="utf-8"))
        if data.get("schema") == 2:
            asset = args.asset or args.manifest.parent / "HuangLatinToolbox.exe"
            verified = verify_signed_release(args.manifest, asset)
            print(
                f"签名更新清单校验通过：{asset.name}，{verified['asset']['size']} 字节，"
                f"SHA-256 {verified['asset']['sha256']}，key_id {verified['signature']['key_id']}"
            )
            return 0
        version = str(data.get("version", "")).lstrip("v")
        installer = args.installer or args.manifest.parent / f"HuangLatinToolbox-Setup-{version}.exe"
        verified = verify_release_manifest(args.manifest, installer, args.checksums)
    except (OSError, ValueError) as exc:
        print(f"更新清单校验失败：{exc}", file=sys.stderr)
        return 1
    print(
        f"更新清单校验通过：{installer.name}，{verified['download_size']} 字节，"
        f"SHA-256 {verified['sha256']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
