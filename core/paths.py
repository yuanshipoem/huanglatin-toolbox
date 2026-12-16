"""数据目录定位：用户数据默认放在 %APPDATA%，不再写进程序目录。

为什么必须分开：
- 打包成 onefile 后程序目录是临时解包目录，重启即丢；写在那里的清单、
  剪贴板历史、活动记录会像"每次都被重置"。
- 程序目录常被安装在 Program Files，普通用户没有写权限。
- 旧版本把 passwords.txt 打进包，等于把密码随软件一起分发出去；数据目录
  独立后，敏感文件只留在本机用户目录，打包脚本不再需要它。

优先级：`--data-dir 路径` > 环境变量 `HUANGLATIN_DATA_DIR` > 平台默认目录。
首次运行会把仓库自带的 tools.json 播种过去，并把旧 data/ 里的用户数据
单向复制一次；之后一切读写都只发生在新目录。
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Iterable, Optional

APP_DIR_NAME = "HuangLatinToolbox"
ENV_VAR = "HUANGLATIN_DATA_DIR"

# 旧版本放在程序目录 data/ 下的用户数据（tools.json 是出厂清单，单独播种）
_USER_FILES = (
    "user_tools.json",
    "state.json",
    "clipboard_history.json",
    "agent_activity.json",
    "weather_cache.json",
    "hydration.json",
    "clipboard_panel.json",
    "sprite.json",
)

_DATA_DIR: Optional[Path] = None


def _platform_default() -> Path:
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA")
        if base:
            return Path(base) / APP_DIR_NAME
        return Path.home() / "AppData" / "Roaming" / APP_DIR_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_DIR_NAME
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "huanglatin-toolbox"


def _cli_value(argv: Iterable[str]) -> Optional[str]:
    args = list(argv)
    for index, arg in enumerate(args):
        if arg == "--data-dir" and index + 1 < len(args):
            return args[index + 1]
        if arg.startswith("--data-dir="):
            value = arg.split("=", 1)[1]
            if value:
                return value
    return None


def _writable(path: Path) -> bool:
    probe = path / ".write_probe"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def _seed(target: Path, source_data: Path) -> None:
    """只补缺，不覆盖：用户已经改过的清单永远优先。"""
    tools = target / "tools.json"
    if not tools.exists():
        factory = source_data / "tools.json"
        if factory.exists():
            shutil.copy2(factory, tools)


def _migrate_legacy(target: Path, legacy: Path) -> int:
    """把旧 data/ 的用户数据搬到新目录；目标已存在的一律不碰。"""
    if not legacy.is_dir() or legacy.resolve() == target.resolve():
        return 0
    moved = 0
    for name in _USER_FILES:
        source = legacy / name
        destination = target / name
        if not source.exists() or destination.exists():
            continue
        try:
            shutil.copy2(source, destination)
            moved += 1
        except OSError:
            # 迁移是尽力而为：坏掉一个文件不应阻止程序启动
            continue
    return moved


def _legacy_data_dirs(project_dir: Path) -> list[Path]:
    """旧数据可能所在的 data/ 目录。

    onefile 打包后 `project_dir` 是临时解包目录，旧版本的用户数据其实在
    exe 旁边（`Path(sys.executable).parent/data`）；两处都要找，否则换新包
    的人会以为自己的清单被“重置”了。
    """
    dirs = [project_dir / "data"]
    if getattr(sys, "frozen", False):
        exe_data = Path(sys.executable).resolve().parent / "data"
        if exe_data not in dirs:
            dirs.insert(0, exe_data)
    return dirs


def resolve_data_dir(argv: Iterable[str], project_dir: Path) -> Path:
    """确定数据目录并完成首次播种 / 迁移，失败时回退到程序目录 data/。"""
    global _DATA_DIR
    cli = _cli_value(argv)
    explicit = Path(cli).expanduser() if cli else None
    if explicit is None:
        env = os.environ.get(ENV_VAR)
        explicit = Path(env).expanduser() if env else None
    target = explicit or _platform_default()
    source_data = project_dir / "data"

    try:
        target.mkdir(parents=True, exist_ok=True)
        _seed(target, source_data)
        for legacy in _legacy_data_dirs(project_dir):
            _migrate_legacy(target, legacy)
        if not _writable(target):
            raise OSError(f"数据目录不可写：{target}")
    except OSError:
        target = source_data
        target.mkdir(parents=True, exist_ok=True)

    _DATA_DIR = target
    # 让 core/models、悬浮球等不直接依赖 main.py 的模块也能拿到同一目录
    os.environ[ENV_VAR] = str(target)
    return target


def data_dir(project_dir: Optional[Path] = None) -> Path:
    """当前数据目录；未初始化时按环境变量 / 程序目录 data 推导。"""
    global _DATA_DIR
    if _DATA_DIR is not None:
        return _DATA_DIR
    env = os.environ.get(ENV_VAR)
    if env:
        _DATA_DIR = Path(env).expanduser()
    elif project_dir is not None:
        _DATA_DIR = project_dir / "data"
    else:
        _DATA_DIR = Path(__file__).resolve().parent.parent / "data"
    return _DATA_DIR


def crash_log_path() -> Path:
    return data_dir() / "crash.log"
