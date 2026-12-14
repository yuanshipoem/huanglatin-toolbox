"""悬浮球贴住别的窗口边缘：找边、给位置、跟随目标移动。

不引第三方：用 user32 枚举可见顶层窗口，筛掉桌面 / 任务栏 / 工具窗 / 本进程，
再按「哪条边最近」决定贴哪边。Qt 自己的 screen 信息在这里不够用——
我们要的是**别的应用窗口**的矩形，不是屏幕工作区。

悬浮球贴的是窗口外缘：贴左 = 球右缘靠窗口左缘，贴右 = 球左缘靠窗口右缘，
贴顶 = 球底缘靠窗口上缘，贴底 = 球顶缘靠窗口下缘。
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from typing import List, Optional, Tuple

from PySide6.QtCore import QRect
from PySide6.QtGui import QGuiApplication

_EX_TOOLWINDOW = 0x00000080
_EX_NOACTIVATE = 0x08000000
_GWL_EXSTYLE = -20
_MONITOR_DEFAULTTONEAREST = 2


class _MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]

# 排除的窗口类名 / 标题关键字：桌面壳、任务栏、开始菜单、系统浮层
_SKIP_CLASS = {
    "progman", "workerw", "shell_traywnd", "shell_secondarytraywnd",
    "windows.ui.core.corewindow", "xaml_explorerhostislandwindow",
}
_SKIP_TITLE = ("program manager", "taskbar", "任务栏")

_SELF_PID = os.getpid()


def _exstyle(hwnd: int) -> int:
    return int(ctypes.windll.user32.GetWindowLongW(hwnd, _GWL_EXSTYLE) & 0xFFFFFFFF)


def _monitor_info(hwnd: int) -> Optional[_MONITORINFOEXW]:
    user32 = ctypes.windll.user32
    monitor = user32.MonitorFromWindow(hwnd, _MONITOR_DEFAULTTONEAREST)
    if not monitor:
        return None
    info = _MONITORINFOEXW()
    info.cbSize = ctypes.sizeof(_MONITORINFOEXW)
    if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return None
    return info


def _device_key(name: str) -> str:
    return name.upper().replace("\\\\.\\", "").replace("\\.\\", "").strip()


def _screen_for(info: _MONITORINFOEXW):
    """按 Win32 设备名找对应的 QScreen；找不够就按物理矩形中心兜底。"""
    app = QGuiApplication.instance()
    if app is None:
        return None
    screens = QGuiApplication.screens()
    device = _device_key(info.szDevice)
    for screen in screens:
        if _device_key(screen.name()) == device:
            return screen
    monitor = info.rcMonitor
    center = (
        (monitor.left + monitor.right) // 2,
        (monitor.top + monitor.bottom) // 2,
    )
    for screen in screens:
        native = screen.geometry()
        dpr = screen.devicePixelRatio() or 1.0
        # 逻辑坐标换回物理再判断，避免把 125% 屏的 QRect 当物理用
        left = round(native.left() * dpr)
        top = round(native.top() * dpr)
        width = round(native.width() * dpr)
        height = round(native.height() * dpr)
        if left <= center[0] < left + width and top <= center[1] < top + height:
            return screen
    return None


def _to_logical(hwnd: int, rect: QRect) -> QRect:
    """GetWindowRect 给的是物理像素，Qt 的 move/geometry 用的是逻辑像素。

    125%/150% 缩放下不换算，吸附会偏出 (dpr-1)×坐标 那么大——这正是
    「松手后球跑到窗口左上角」的来源。按目标窗口所在显示器映射：
    逻辑原点 + (物理 - 该显示器物理原点) / dpr。
    """
    info = _monitor_info(hwnd)
    if info is None:
        return rect
    screen = _screen_for(info)
    if screen is None:
        return rect
    dpr = screen.devicePixelRatio() or 1.0
    if abs(dpr - 1.0) < 0.001:
        return rect
    logical = screen.geometry()
    monitor = info.rcMonitor
    return QRect(
        logical.left() + round((rect.left() - monitor.left) / dpr),
        logical.top() + round((rect.top() - monitor.top) / dpr),
        max(1, round(rect.width() / dpr)),
        max(1, round(rect.height() / dpr)),
    )


def _window_rect(hwnd: int) -> Optional[QRect]:
    user32 = ctypes.windll.user32
    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    r = QRect(rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)
    if r.width() <= 0 or r.height() <= 0:
        return None
    return _to_logical(hwnd, r)


def _pid_of(hwnd: int) -> int:
    pid = wintypes.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def _enumerate() -> List[Tuple[int, QRect]]:
    """可见、有标题、非工具窗、非本进程的顶层窗口列表。"""
    user32 = ctypes.windll.user32
    out: List[Tuple[int, QRect]] = []

    def cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        if _exstyle(hwnd) & (_EX_TOOLWINDOW | _EX_NOACTIVATE):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title:
            return True
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        cname = cls.value.strip().lower()
        tname = title.lower()
        if cname in _SKIP_CLASS or any(k in tname for k in _SKIP_TITLE):
            return True
        if _pid_of(hwnd) == _SELF_PID:
            return True
        rect = _window_rect(hwnd)
        if rect is not None:
            out.append((int(hwnd), rect))
        return True

    try:
        proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows(proto(cb), 0)
    except Exception:
        return []
    return out


def find_snap(
    ball: QRect, threshold: int = 20
) -> Optional[Tuple[int, QRect, str]]:
    """找悬浮球该贴的那条边。

    返回 (hwnd, 目标窗口矩形, side)，side ∈ left/right/top/bottom；
    没有窗口在阈值内就返回 None。
    """
    best: Optional[Tuple[int, QRect, str, int]] = None
    for hwnd, rect in _enumerate():
        # 两个矩形按中心是否交叠判定"在一条边上"
        overlap_x = (
            min(ball.right(), rect.right()) - max(ball.left(), rect.left()) > 0
        )
        overlap_y = (
            min(ball.bottom(), rect.bottom()) - max(ball.top(), rect.top()) > 0
        )
        candidates = []
        if overlap_y:
            candidates.append(("left", abs(ball.right() - rect.left())))
            candidates.append(("right", abs(rect.right() - ball.left())))
        if overlap_x:
            candidates.append(("top", abs(ball.bottom() - rect.top())))
            candidates.append(("bottom", abs(rect.bottom() - ball.top())))
        for side, gap in candidates:
            if gap > threshold:
                continue
            if best is None or gap < best[3]:
                best = (hwnd, rect, side, gap)
    if best is None:
        return None
    hwnd, rect, side, _gap = best
    return hwnd, rect, side


def snap_position(ball: QRect, rect: QRect, side: str) -> QRect:
    """按贴边方向算出悬浮球的新位置（贴窗口外缘）。"""
    moved = QRect(ball)
    if side == "left":
        moved.moveRight(rect.left())
    elif side == "right":
        moved.moveLeft(rect.right())
    elif side == "top":
        moved.moveBottom(rect.top())
    else:  # bottom
        moved.moveTop(rect.bottom())
    return moved


def rect_of(hwnd: int) -> Optional[QRect]:
    """目标窗口此刻的矩形；它没了（关闭/最小化）返回 None。"""
    user32 = ctypes.windll.user32
    if not user32.IsWindow(hwnd) or not user32.IsWindowVisible(hwnd):
        return None
    if user32.IsIconic(hwnd):
        return None
    return _window_rect(hwnd)


def _edge_side(ball: QRect, rect: QRect) -> str:
    """给定已吸附的球与目标矩形，反推是贴哪条边（用于跟随移动）。"""
    d_left = abs(ball.right() - rect.left())
    d_right = abs(rect.right() - ball.left())
    d_top = abs(ball.bottom() - rect.top())
    d_bottom = abs(rect.bottom() - ball.top())
    side, d = "left", d_left
    if d_right < d:
        side, d = "right", d_right
    if d_top < d:
        side, d = "top", d_top
    if d_bottom < d:
        side, d = "bottom", d_bottom
    return side
