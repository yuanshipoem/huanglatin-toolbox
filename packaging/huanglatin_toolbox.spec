# -*- mode: python ; coding: utf-8 -*-
r"""PyInstaller onefile 打包配置。

用法（从仓库根目录）：python tools/build_release.py
或直接：pyinstaller packaging/huanglatin_toolbox.spec --noconfirm --clean

发布包只带出厂 data/tools.json 和 assets/；用户数据在 %APPDATA%
\HuangLatinToolbox，由 core/paths.py 在首次启动时播种，不会打进 exe。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

PROJECT_ROOT = Path(SPECPATH).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.models import APP_VERSION  # noqa: E402
from tools.version_info import write_version_info  # noqa: E402

BUILD_DIR = PROJECT_ROOT / "build"
VERSION_FILE = write_version_info(BUILD_DIR / "version_info.txt", APP_VERSION)

datas = [
    (str(PROJECT_ROOT / "data" / "tools.json"), "data"),
    (str(PROJECT_ROOT / "assets"), "assets"),
]
# uiautomation 通过 __file__/bin 直接装载随包 DLL；PyInstaller 的 ctypes
# 静态扫描不会自动收集它们，需按原包相对位置带进 onefile 包。
import uiautomation  # noqa: E402

datas.append(
    (str(Path(uiautomation.__file__).resolve().parent / "bin"), "uiautomation/bin")
)
# 可选：`--bundle-dir <dir>` 交给 build_release.py 时，把整理好的绿色工具
# 目录整体带进包（默认不带；敏感文件与用户数据绝不在这里）。
bundle_dir = os.environ.get("HUANGLATIN_BUNDLE_DIR", "").strip()
if bundle_dir:
    bundle_path = Path(bundle_dir).expanduser().resolve()
    if not bundle_path.is_dir():
        raise SystemExit(f"HUANGLATIN_BUNDLE_DIR 不是目录：{bundle_path}")
    datas.append((str(bundle_path), "bundle"))

hiddenimports = (
    collect_submodules("core")
    + collect_submodules("ui")
    # 手机连接的可选读取按需延迟导入，显式带上供 onefile 包使用。
    + collect_submodules("uiautomation")
    + ["comtypes", "comtypes.automation", "comtypes.client"]
)

a = Analysis(
    [str(PROJECT_ROOT / "main.py")],
    pathex=[str(PROJECT_ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="黄拉丁工具箱",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(PROJECT_ROOT / "assets" / "logo.ico"),
    version=str(VERSION_FILE),
)
