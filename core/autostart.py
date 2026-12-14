"""开机自启：写用户级注册表 Run 键，并如实报告"是否真的会启动"。

## 为什么不用任务计划程序

任务计划需要更复杂的权限与 XML，收益不大。HKCU 的 Run 键是用户级、免管理员，
是这类桌面小工具的标准做法。

## 这里最容易做错的一件事

**只读 Run 键会误报"已开启"**。用户在任务管理器「启动」标签里把它禁用时，
Windows 并不删除 Run 键，而是在

    HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\StartupApproved\\Run

写一条同名二进制值：首字节**偶数=启用、奇数=禁用**（0x02 启用、0x03 禁用，
0x06/0x07 是来回切换后的变体）。

只查 Run 键的话，用户会看到开关是"开"、实际开机根本不启动——这种"开关说谎"
比没有开关更糟。所以 read_state() 两个键一起查。

## 还有一条：不偷偷重建

如果 Run 键被用户删了（或被安全软件清掉），我们**不自动加回去**。
用户删掉就是不想自启，程序没资格替他做主。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, Optional, Tuple

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
VALUE_NAME = "HuangLatinToolbox"

_BOOT_FLAG = "--autostart"


def is_supported() -> bool:
    return sys.platform == "win32"


# ---------------------------------------------------------------------------
# 命令行
# ---------------------------------------------------------------------------


def _python_launcher() -> str:
    """优先 pythonw.exe：python.exe 会带一个黑色控制台窗口闪一下，很难看。"""
    exe = Path(sys.executable)
    if exe.name.lower() == "python.exe":
        candidate = exe.with_name("pythonw.exe")
        if candidate.exists():
            return str(candidate)
    return str(exe)


def command_line() -> str:
    """自启时执行的完整命令行（含引号，路径带空格也不会断）。"""
    if getattr(sys, "frozen", False):        # PyInstaller 之类打包后
        return f'"{sys.executable}" {_BOOT_FLAG}'
    entry = Path(__file__).resolve().parents[1] / "main.py"
    return f'"{_python_launcher()}" "{entry}" {_BOOT_FLAG}'


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------


def _run_value(value_name: str) -> Optional[str]:
    try:
        import winreg
    except ImportError:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            data, _kind = winreg.QueryValueEx(key, value_name)
            return str(data)
    except FileNotFoundError:
        return None
    except OSError:
        return None


def _approved(value_name: str) -> Optional[bool]:
    """True=已启用，False=被任务管理器禁用，None=没有这条记录（视为启用）。"""
    try:
        import winreg
    except ImportError:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPROVED_KEY) as key:
            data, _kind = winreg.QueryValueEx(key, value_name)
    except FileNotFoundError:
        return None
    except OSError:
        return None
    try:
        raw = bytes(data)
    except (TypeError, ValueError):
        return None
    if not raw:
        return None
    return (raw[0] & 0x01) == 0


def _same_command(saved: Optional[str], current: str) -> bool:
    """只比路径，不比参数：参数由程序自己决定，用户不会去改它。"""
    if not saved:
        return False

    def norm(text: str) -> str:
        return text.strip().strip('"').lower().replace("/", "\\")

    import re

    saved_exe = re.findall(r'"([^"]+)"', saved)
    current_exe = re.findall(r'"([^"]+)"', current)
    if not saved_exe or not current_exe:
        return norm(saved) == norm(current)
    first_a, first_b = norm(saved_exe[0]), norm(current_exe[0])
    if first_a != first_b:
        return False
    if len(saved_exe) > 1 and len(current_exe) > 1:
        return norm(saved_exe[1]) == norm(current_exe[1])
    return True


def read_state(value_name: str = VALUE_NAME) -> Dict[str, object]:
    """返回 {supported, registered, approved, stale, command, current_command}。

    `enabled` 才是最终结论：已注册 **且** 没被任务管理器禁用。
    """
    supported = is_supported()
    current = command_line() if supported else ""
    saved = _run_value(value_name) if supported else None
    approved = _approved(value_name) if supported else None
    registered = saved is not None
    return {
        "supported": supported,
        "registered": registered,
        "approved": approved,                     # None / True / False
        "enabled": bool(registered and approved is not False),
        "stale": bool(registered and not _same_command(saved, current)),
        "command": saved or "",
        "current_command": current,
    }


def enable(value_name: str = VALUE_NAME, command: Optional[str] = None) -> Tuple[bool, str]:
    """写入自启项。返回 (是否成功, 出错说明)。"""
    if not is_supported():
        return False, "只有 Windows 支持开机自启"
    try:
        import winreg
    except ImportError:
        return False, "缺少 winreg 模块"
    cmd = command or command_line()
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, value_name, 0, winreg.REG_SZ, cmd)
    except OSError as exc:
        return False, f"写注册表失败：{exc}"
    return True, ""


def disable(value_name: str = VALUE_NAME) -> Tuple[bool, str]:
    """删除自启项。本来就没有也算成功。"""
    if not is_supported():
        return False, "只有 Windows 支持开机自启"
    try:
        import winreg
    except ImportError:
        return False, "缺少 winreg 模块"
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.DeleteValue(key, value_name)
    except FileNotFoundError:
        return True, ""
    except OSError as exc:
        return False, f"删除注册表项失败：{exc}"
    return True, ""


def repair_command(value_name: str = VALUE_NAME) -> bool:
    """路径变了（比如整个文件夹被搬走）就改写命令行。

    只在"已注册"时改写；被任务管理器禁用（StartupApproved 为 False）时也改写命令，
    但绝不去动那条批准记录——否则等于替用户把自启又打开了。
    """
    state = read_state(value_name)
    if not state["registered"] or not state["stale"]:
        return False
    ok, _msg = enable(value_name, str(state["current_command"]))
    return ok


def status_text(state: Dict[str, object]) -> str:
    """给设置页用的一句话状态，必须有话直说，不能含糊。"""
    if not state["supported"]:
        return "当前系统不支持"
    if not state["registered"]:
        return "未开启"
    if state["approved"] is False:
        return "任务管理器里被禁用，开机不会启动——到「启动应用」里启用它"
    if state["stale"]:
        return "已开启，但记录的路径已失效，将自动修正"
    return "已开启"
