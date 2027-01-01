"""在隔离目录演练正式安装包：安装、启动、升级/重装、卸载。

所有安装都在系统临时目录内进行并强制使用当前用户，不修改已安装的正式版本。
传入 --previous-installer 时会先安装上一版，再运行新安装包并检查版本确实升级。
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Optional

# 发布工作流以 `python tools/smoke_installer.py` 直接运行；此时 sys.path[0]
# 是 tools/ 而不是仓库根目录，需补上根目录才能导入 tools.smoke_release。
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.smoke_release import smoke_release


def _running_instances() -> Optional[int]:
    """安装器会结束所有同名主程序；桌面烟测前先检查，避免打断用户正在用的工具箱。"""
    script = (
        "$p=Get-Process -Name '黄拉丁工具箱' -ErrorAction SilentlyContinue | "
        "Select-Object -First 1 -ExpandProperty Id; if ($p) { [Console]::Out.Write($p) }"
    )
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=15,
            check=False,
        )
        return int(result.stdout.decode("ascii", errors="ignore").strip()) if result.stdout.strip() else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def _run_installer(executable: Path, arguments: list[str], *, timeout: float) -> tuple[bool, str]:
    try:
        result = subprocess.run(
            [str(executable), *arguments],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"运行 {executable.name} 失败：{exc}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or b"").decode("utf-8", errors="replace").strip()[-1000:]
        return False, f"{executable.name} 退出码 {result.returncode}" + (f"：{detail}" if detail else "")
    return True, ""


def _installed_version(application: Path) -> Optional[str]:
    """读取安装后主程序的 ProductVersion，不能用源码中的 APP_VERSION 代替。"""
    if not application.is_file():
        return None
    environment = dict(os.environ)
    environment["HUANGLATIN_SMOKE_FILE"] = str(application)
    script = (
        "$ErrorActionPreference='Stop';"
        "$v=(Get-Item -LiteralPath $env:HUANGLATIN_SMOKE_FILE).VersionInfo.ProductVersion;"
        "[Console]::Out.Write($v)"
    )
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    value = result.stdout.decode("utf-8", errors="replace").strip()
    # ProductVersion 可能是 1.5.14 或 1.5.14.0；去掉仅用于补齐的末尾 .0。
    while value.endswith(".0"):
        value = value[:-2]
    return value or None


def _wait_absent(path: Path, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not path.exists():
            return True
        time.sleep(0.25)
    return not path.exists()


def _uninstall(install_dir: Path, log_path: Path, timeout: float) -> tuple[bool, str]:
    uninstaller = install_dir / "unins000.exe"
    if not uninstaller.is_file():
        return False, "找不到 unins000.exe，安装可能不完整"
    ok, error = _run_installer(
        uninstaller,
        ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", f"/LOG={log_path}"],
        timeout=timeout,
    )
    if not ok:
        return False, error
    if not _wait_absent(install_dir / "黄拉丁工具箱.exe"):
        return False, "卸载后主程序仍然存在"
    if not _wait_absent(uninstaller):
        return False, "卸载后卸载入口仍然存在"
    return True, ""


def smoke_installer(
    installer: Path,
    expected_version: str,
    *,
    previous_installer: Optional[Path] = None,
    timeout: float = 120.0,
) -> tuple[bool, str]:
    setup = Path(installer).resolve()
    if not setup.is_file():
        return False, f"找不到待检查的安装包：{setup}"
    if timeout <= 0:
        return False, "超时时间必须大于 0 秒"
    if os.name != "nt":  # pragma: no cover - 发布构建只在 Windows 上运行
        return False, "安装包烟测仅支持 Windows"
    previous = Path(previous_installer).resolve() if previous_installer is not None else None
    if previous is not None and not previous.is_file():
        return False, f"找不到上一版安装包：{previous}"
    if previous == setup:
        return False, "上一版安装包不能与待检查安装包是同一个文件"
    running = _running_instances()
    if running is not None:
        return False, f"检测到正在运行的黄拉丁工具箱（pid={running}）；请先从托盘退出，再做安装烟测"
    root = Path(tempfile.mkdtemp(prefix="huanglatin-installer-smoke-")).resolve()
    install_dir = root / "install"
    executable = install_dir / "黄拉丁工具箱.exe"
    shared = [
        "/VERYSILENT",
        "/SUPPRESSMSGBOXES",
        "/NORESTART",
        "/SP-",
        "/CURRENTUSER",
        "/NOICONS",
        '/MERGETASKS="!desktopicon"',
        f"/DIR={install_dir}",
    ]
    installed_before: Optional[str] = None
    try:
        if previous is not None:
            ok, error = _run_installer(previous, [*shared, f"/LOG={root / 'previous-install.log'}"], timeout=timeout)
            if not ok:
                return False, f"安装上一版失败：{error}"
            installed_before = _installed_version(executable)
            if installed_before is None:
                return False, "上一版安装后读不到主程序版本"
            if installed_before == expected_version:
                return False, f"上一版安装包版本已是 {expected_version}，无法验证真实升级"
            ok, message = smoke_release(executable, timeout=75)
            if not ok:
                return False, f"上一版启动失败：{message}"

        ok, error = _run_installer(setup, [*shared, f"/LOG={root / 'install.log'}"], timeout=timeout)
        if not ok:
            return False, f"安装失败：{error}"
        actual = _installed_version(executable)
        if actual != expected_version:
            return False, f"安装后程序版本为 {actual or '缺失'}，预期 {expected_version}"
        ok, message = smoke_release(executable, timeout=75)
        if not ok:
            return False, f"安装后的程序启动失败：{message}"

        # 同版本重复运行安装器也必须可修复/重装，而不是留下半个程序或卡住。
        ok, error = _run_installer(setup, [*shared, f"/LOG={root / 'reinstall.log'}"], timeout=timeout)
        if not ok:
            return False, f"同版本重装失败：{error}"
        if _installed_version(executable) != expected_version:
            return False, "重装后程序版本不正确"
        ok, message = smoke_release(executable, timeout=75)
        if not ok:
            return False, f"重装后的程序启动失败：{message}"

        ok, error = _uninstall(install_dir, root / "uninstall.log", timeout)
        if not ok:
            return False, f"卸载失败：{error}"
        if previous is not None:
            return True, f"安装包烟测通过：{installed_before} → {expected_version}，重装、真实启动与卸载均成功"
        return True, f"安装包烟测通过：{expected_version} 安装、重装、真实启动与卸载均成功"
    finally:
        # 失败时也尽力卸载，绝不在临时机器上遗留后台程序或安装目录。
        if executable.is_file() and (install_dir / "unins000.exe").is_file():
            _uninstall(install_dir, root / "cleanup-uninstall.log", timeout)
        shutil.rmtree(root, ignore_errors=True)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="在隔离目录烟测黄拉丁工具箱的 Inno Setup 安装包")
    parser.add_argument("--installer", required=True, type=Path, help="待检查的正式安装包")
    parser.add_argument("--expected-version", required=True, help="安装后主程序应有的版本号")
    parser.add_argument("--previous-installer", type=Path, help="可选的上一版安装包；提供时验证真实升级")
    parser.add_argument("--timeout", type=float, default=120.0, help="单次安装/卸载命令的超时秒数")
    args = parser.parse_args(argv)
    ok, message = smoke_installer(
        args.installer,
        args.expected_version,
        previous_installer=args.previous_installer,
        timeout=args.timeout,
    )
    print(("安装烟测通过：" if ok else "安装烟测失败：") + message, file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
