"""把某个 agent 的窗口叫到前台。

不引第三方库：用 user32 枚举顶层窗口。匹配顺序：
1. 窗口标题里带这个会话的名字（Harness 的窗口标题就是 `<会话名> — DeepSeek Harness`）；
2. 退回按 provider 关键字找（Harness / WorkBuddy）。

同一家可能同时开着好几个窗口（主窗、弹出的任务窗、面板），所以命中后还要
**挑面积最大的那个**：取枚举到的第一个，经常抓到的是一块小窗，用户就又得自己
把主窗找回来、重新拉大。

匹配不到就返回 False，由调用方降级为「提示 + 复制会话信息」。
"""

from __future__ import annotations

from typing import List, Tuple

from core.agents.models import AgentSession, Provider

_HINTS = {
    Provider.HARNESS: ("harness",),
    Provider.WORKBUDDY: ("workbuddy",),
    Provider.GENERIC: (),
}

_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x00000080
_SW_SHOW = 5
_SW_RESTORE = 9
_SW_MAXIMIZE = 3


def _windows() -> List[Tuple[int, str]]:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found: List[Tuple[int, str]] = []
    prototype = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        if user32.GetWindowLongW(hwnd, _GWL_EXSTYLE) & _WS_EX_TOOLWINDOW:
            return True  # 托盘气泡、浮动工具条：叫出来也没用
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        found.append((int(hwnd), buffer.value))
        return True

    try:
        user32.EnumWindows(prototype(callback), 0)
    except Exception:
        return []
    return found


def _area(hwnd: int) -> int:
    """窗口面积：用来在"同一家的好几个窗口"里挑主窗，而不是抓到的小窗。"""
    import ctypes
    from ctypes import wintypes

    rect = wintypes.RECT()
    ok = ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
    if not ok:
        return 0
    return max(0, rect.right - rect.left) * max(0, rect.bottom - rect.top)


def _raise(hwnd: int, maximize: bool = False) -> None:
    """把窗口叫到前台。

    点机器人弹 agent 页时，用户要的就是「最大化铺满」的沉浸感，所以默认把目标
    窗口直接最大化。`SW_MAXIMIZE` 对最小化、普通、已最大化三种状态都安全：
    前两种会拉到最大，已最大化的保持不变，不会来回切。
    """
    import ctypes

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    if maximize:
        # 先确保窗口可见（最小化状态直接 SW_MAXIMIZE 也会顺带还原并最大化）
        user32.ShowWindow(hwnd, _SW_MAXIMIZE)
    elif user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, _SW_RESTORE)  # 仅最小化窗口需要
    else:
        user32.ShowWindow(hwnd, _SW_SHOW)  # 不改尺寸，也不改最大化状态

    # 抢前台：Windows 只在「调用方已是前台进程」时放行 SetForegroundWindow。
    # 从置顶小窗点过来常常不满足，临时接上目标线程的输入队列再断开。
    foreground = user32.GetForegroundWindow()
    if foreground and foreground != hwnd:
        self_tid = kernel32.GetCurrentThreadId()
        other_tid = user32.GetWindowThreadProcessId(foreground, None)
        attached = False
        if other_tid and other_tid != self_tid:
            attached = bool(user32.AttachThreadInput(self_tid, other_tid, True))
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        if attached:
            user32.AttachThreadInput(self_tid, other_tid, False)
        return
    user32.SetForegroundWindow(hwnd)


def focus_session(session: AgentSession) -> bool:
    hints = _HINTS.get(session.provider, ())
    if not hints:
        return False
    windows = _windows()
    title = (session.title or "").strip().lower()
    try:
        # 先把范围收在本 provider 的窗口里：浏览器标签页也可能带着同样的会话名
        owned = [
            (hwnd, name) for hwnd, name in windows if any(h in name.lower() for h in hints)
        ]
        if not owned:
            return False
        # 标题命中的优先；同一档里取面积最大的，别把弹出的任务小窗当主窗
        matched = [hwnd for hwnd, name in owned if len(title) >= 2 and title in name.lower()]
        if matched:
            _raise(max(matched, key=_area), maximize=True)
            return True
        _raise(max((hwnd for hwnd, _name in owned), key=_area), maximize=True)
        return True
    except Exception:
        return False
