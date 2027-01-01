"""一键发布构建：PyInstaller onefile + 可选代码签名 + Inno Setup 安装包。

用法（Windows，仓库根目录）：
    python tools/build_release.py                 # 自动构建 exe 和安装包
    python tools/build_release.py --skip-sign     # 本地试构建，不签名
    python tools/build_release.py --dry-run       # 只检查配置与工具，不真的构建

签名（通过环境变量，不把证书/密码写进仓库）：
    HUANGLATIN_SIGN_CERT           .pfx 证书路径
    HUANGLATIN_SIGN_PASSWORD       .pfx 密码（可选）
    HUANGLATIN_SIGN_THUMBPRINT     改用当前用户的证书存储（与 CERT 二选一）
    HUANGLATIN_SIGN_TIMESTAMP_URL  时间戳服务，默认 http://timestamp.digicert.com
没有签名配置时会跳过签名并给出提示；CI 发布时传 --require-sign 强制要求签名。
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.models import APP_VERSION  # noqa: E402
from tools.version_info import numeric_version  # noqa: E402
from ui.update_download import UpdateFileError  # noqa: E402

APP_NAME = "黄拉丁工具箱"
EXE_NAME = f"{APP_NAME}.exe"
SPEC_PATH = ROOT / "packaging" / "huanglatin_toolbox.spec"
ISS_PATH = ROOT / "packaging" / "installer.iss"
DIST = ROOT / "dist"
EXE_PATH = DIST / EXE_NAME
DEFAULT_TIMESTAMP_URL = "http://timestamp.digicert.com"


class ReleaseError(RuntimeError):
    """发布流程中可以直接展示给用户的错误。"""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def find_iscc() -> Path | None:
    override = os.environ.get("HUANGLATIN_ISCC", "").strip()
    if override:
        path = Path(override).expanduser()
        return path if path.is_file() else None
    found = shutil.which("iscc") or shutil.which("ISCC.exe")
    if found:
        return Path(found)
    candidates = []
    for base in (
        os.environ.get("ProgramFiles(x86)"),
        os.environ.get("ProgramFiles"),
        os.environ.get("LOCALAPPDATA", "") + r"\Programs",
    ):
        if base:
            candidates.append(Path(base) / "Inno Setup 6" / "ISCC.exe")
            candidates.append(Path(base) / "Inno Setup 5" / "ISCC.exe")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def find_signtool() -> Path | None:
    override = os.environ.get("HUANGLATIN_SIGNTOOL", "").strip()
    if override:
        path = Path(override).expanduser()
        return path if path.is_file() else None
    found = shutil.which("signtool") or shutil.which("signtool.exe")
    if found:
        return Path(found)
    roots = []
    for env_name in ("ProgramFiles(x86)", "ProgramFiles"):
        base = os.environ.get(env_name)
        if base:
            roots.append(Path(base) / "Windows Kits" / "10" / "bin")
    for root in roots:
        if root.is_dir():
            candidates = sorted(root.glob("*/x64/signtool.exe"), reverse=True)
            if candidates:
                return candidates[0]
    return None


def _redact_command(cmd: list[str]) -> str:
    """命令回显时隐藏 signtool 的 /p 密码，避免 CI 或终端日志泄露。"""
    redacted: list[str] = []
    hide_next = False
    for part in cmd:
        text = str(part)
        if hide_next:
            redacted.append("***")
            hide_next = False
        else:
            redacted.append(text)
            hide_next = text == "/p"
    return " ".join(redacted)


def _run(cmd: list[str], *, cwd: Path = ROOT, env: dict[str, str] | None = None) -> None:
    print("+", _redact_command(cmd))
    subprocess.run([str(part) for part in cmd], cwd=str(cwd), env=env, check=True)


def _signing_config() -> tuple[str, str]:
    cert = os.environ.get("HUANGLATIN_SIGN_CERT", "").strip()
    thumbprint = os.environ.get("HUANGLATIN_SIGN_THUMBPRINT", "").strip()
    password = os.environ.get("HUANGLATIN_SIGN_PASSWORD", "")
    return (cert or thumbprint), password if cert else ""


def sign_file(path: Path, *, require_sign: bool, timestamp_url: str) -> bool:
    """用 signtool 签名；没有配置时返回 False（除非 require_sign）。"""
    target, password = _signing_config()
    cert_path = os.environ.get("HUANGLATIN_SIGN_CERT", "").strip()
    thumbprint = os.environ.get("HUANGLATIN_SIGN_THUMBPRINT", "").strip()
    if not target:
        if require_sign:
            raise ReleaseError(
                "已要求签名但未配置 HUANGLATIN_SIGN_CERT 或 HUANGLATIN_SIGN_THUMBPRINT"
            )
        print(f"跳过签名（未配置证书）：{path.name}")
        return False

    tool = find_signtool()
    if tool is None:
        raise ReleaseError("找不到 signtool.exe；安装 Windows SDK 或设置 HUANGLATIN_SIGNTOOL")
    if cert_path and not Path(cert_path).expanduser().is_file():
        raise ReleaseError(f"签名证书不存在：{cert_path}")

    cmd = [str(tool), "sign", "/fd", "SHA256", "/tr", timestamp_url, "/td", "SHA256"]
    if thumbprint:
        cmd += ["/sha1", thumbprint]
    else:
        cmd += ["/f", str(Path(cert_path).expanduser())]
        if password:
            cmd += ["/p", password]
    cmd.append(str(path))
    _run(cmd)
    print(f"已签名：{path.name}")
    return True


def build_exe(*, skip_build: bool, bundle_dir: Path | None) -> Path:
    if skip_build:
        if not EXE_PATH.is_file():
            raise ReleaseError(f"跳过构建但找不到现有程序：{EXE_PATH}")
        return EXE_PATH
    if importlib.util.find_spec("PyInstaller") is None:
        raise ReleaseError("未安装 PyInstaller；请先运行 pip install -r requirements-build.txt")
    if not SPEC_PATH.is_file():
        raise ReleaseError(f"找不到打包配置：{SPEC_PATH}")

    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    if bundle_dir is not None:
        if not bundle_dir.is_dir():
            raise ReleaseError(f"内置工具目录不存在：{bundle_dir}")
        env["HUANGLATIN_BUNDLE_DIR"] = str(bundle_dir)
    _run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", str(SPEC_PATH)],
        env=env,
    )
    if not EXE_PATH.is_file():
        raise ReleaseError(f"构建完成但找不到程序：{EXE_PATH}")
    return EXE_PATH


def build_installer() -> Path:
    iscc = find_iscc()
    if iscc is None:
        raise ReleaseError(
            "找不到 ISCC.exe（Inno Setup 6）；安装 Inno Setup 或设置 HUANGLATIN_ISCC"
        )
    if not ISS_PATH.is_file():
        raise ReleaseError(f"找不到安装脚本：{ISS_PATH}")
    numeric = ".".join(str(part) for part in numeric_version(APP_VERSION))
    _run(
        [
            str(iscc),
            f"/DAppVersion={APP_VERSION}",
            f"/DAppVersionNumeric={numeric}",
            str(ISS_PATH),
        ]
    )
    installer = DIST / f"HuangLatinToolbox-Setup-{APP_VERSION}.exe"
    if not installer.is_file():
        raise ReleaseError(f"安装包未生成：{installer}")
    return installer


def write_checksums(paths: list[Path]) -> Path:
    lines = [f"{sha256_file(path)}  {path.name}" for path in paths]
    target = DIST / "SHA256SUMS.txt"
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="构建黄拉丁工具箱发布包")
    parser.add_argument("--dry-run", action="store_true", help="只检查配置和工具，不执行构建")
    parser.add_argument("--skip-build", action="store_true", help="复用 dist/ 里已有的 exe")
    parser.add_argument("--skip-installer", action="store_true", help="只构建 exe")
    parser.add_argument("--skip-sign", action="store_true", help="跳过代码签名")
    parser.add_argument("--require-sign", action="store_true", help="缺少签名配置时直接失败")
    parser.add_argument(
        "--require-update-signing",
        action="store_true",
        help="要求配置 Ed25519 更新签名私钥并生成 dist/update-manifest.json",
    )
    parser.add_argument("--bundle-dir", type=Path, help="可选的绿色工具目录，整体打进包内 bundle/")
    parser.add_argument(
        "--timestamp-url",
        default=os.environ.get("HUANGLATIN_SIGN_TIMESTAMP_URL", DEFAULT_TIMESTAMP_URL),
        help="签名时间戳服务地址",
    )
    args = parser.parse_args(argv)

    if args.skip_sign and args.require_sign:
        parser.error("--skip-sign 与 --require-sign 不能同时使用")
    update_key = os.environ.get("HUANGLATIN_UPDATE_SIGNING_KEY", "").strip()
    if args.require_update_signing and not update_key:
        print("错误：要求签名更新清单，但未配置 HUANGLATIN_UPDATE_SIGNING_KEY", file=sys.stderr)
        return 2

    cert, _password = _signing_config()
    if args.dry_run:
        print(f"黄拉丁工具箱 {APP_VERSION} 发布 dry-run")
        print(f"  项目根目录 : {ROOT}")
        missing = [
            str(path.relative_to(ROOT))
            for path in (SPEC_PATH, ISS_PATH, ROOT / "assets" / "logo.ico", ROOT / "data" / "tools.json")
            if not path.is_file()
        ]
        print(f"  构建文件   : {'齐全' if not missing else '缺少 ' + ', '.join(missing)}")
        print(f"  PyInstaller: {'可用' if importlib.util.find_spec('PyInstaller') else '未安装'}")
        iscc = find_iscc()
        print(f"  Inno Setup : {iscc if iscc else '未安装'}")
        print(f"  signtool   : {find_signtool() or '未找到'}")
        print(f"  签名配置   : {'已配置' if cert else '未配置'}")
        print(f"  更新签名   : {'已配置' if update_key else '未配置'}")
        if cert:
            print("  证书/指纹  : ***")  # 不回显密钥材料或路径
        if args.require_sign and not cert and not args.skip_sign:
            print("  错误：要求签名但未配置证书", file=sys.stderr)
            return 2
        if missing:
            return 2
        print("dry-run 通过")
        return 0

    try:
        if args.bundle_dir is not None and not args.bundle_dir.is_dir():
            raise ReleaseError(f"内置工具目录不存在：{args.bundle_dir}")
        exe = build_exe(skip_build=args.skip_build, bundle_dir=args.bundle_dir)
        signed_paths: list[Path] = []
        if not args.skip_sign:
            if sign_file(exe, require_sign=args.require_sign, timestamp_url=args.timestamp_url):
                signed_paths.append(exe)
        elif args.require_sign:
            raise ReleaseError("--require-sign 与 --skip-sign 不能同时使用")

        outputs = [exe]
        if not args.skip_installer:
            installer = build_installer()
            outputs.append(installer)
            if not args.skip_sign:
                if sign_file(installer, require_sign=args.require_sign, timestamp_url=args.timestamp_url):
                    signed_paths.append(installer)
        checksums = write_checksums(outputs)
        print("\n构建完成：")
        for path in outputs + [checksums]:
            print(f"  {path}  ({path.stat().st_size / 1024 / 1024:.1f} MB)")
        manifest = DIST / "update.json"
        if not args.skip_installer and manifest.is_file():
            # 只有调用方（CI）已经写好对应本版本的正式清单时才补入信息。
            # 本地一次构建不会悄悄修改一份已有、可能是另一个版本的发布清单。
            from tools.make_update_manifest import manifest_for_installer
            manifest_for_installer(manifest, installer, checksums)
        if update_key or args.require_update_signing:
            from datetime import datetime, timezone
            from tools.make_update_manifest import build_signed_manifest, verify_signed_release
            from core import update_signing

            tag = f"v{APP_VERSION}"
            release_base = "https://github.com/yuanshipoem/huanglatin-toolbox/releases"
            notes_path = ROOT / "docs" / "release-notes.md"
            notes = notes_path.read_text(encoding="utf-8") if notes_path.is_file() else ""
            manifest = build_signed_manifest(
                APP_VERSION,
                exe,
                asset_url=f"{release_base}/download/{tag}/HuangLatinToolbox.exe",
                release_url=f"{release_base}/tag/{tag}",
                notes=notes,
                published_at=datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
                seed=update_signing.load_signing_seed(),
                filename="HuangLatinToolbox.exe",
            )
            # 发布用资产使用 ASCII 文件名，避免 GitHub 对中文附件的 URL 编码差异；
            # 与界面直接下载的 黄拉丁工具箱.exe 是同一份已签名字节。
            update_asset = DIST / "HuangLatinToolbox.exe"
            if exe.resolve() != update_asset.resolve():
                shutil.copy2(exe, update_asset)
            # SHA256SUMS 必须同时覆盖 Release 中两个文件名的同一份程序字节：
            # 中文名供用户手动核对，ASCII 名供应用内更新清单核对。
            checksums = write_checksums(outputs + [update_asset])
            manifest_path = DIST / "update-manifest.json"
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            verify_signed_release(manifest_path, update_asset)
            print(f"  {manifest_path}（Ed25519 签名，key_id={manifest['signature']['key_id']}）")
        return 0
    except (ReleaseError, UpdateFileError) as exc:
        print(f"构建失败：{exc}", file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as exc:
        print(f"构建失败：外部命令退出码 {exc.returncode}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
