"""粘贴面板：按快捷键唤出的剪贴板历史浮层。

与桌面悬浮球完全解耦：这是一个独立的无边框浮窗，默认隐藏，
由全局热键（默认 Alt+`）切换显示，Esc / 失焦即关闭。

外观延续工具箱的语言：柔和的主题自适应投影、圆角外壳、像素风的辉光点缀。
列表里每条显示来源应用 + 内容摘要 + 时间，回车或点击把该条写回剪贴板（保持原格式）。
标题栏可拖动（像普通窗口一样搬位置）。

打开期间还会只读查看手机连接最近收到的短信；仍在有效期内的验证码显示成醒目卡片，
点卡片临时写回剪贴板并粘贴，但不进入剪贴板历史。隐藏/退出即从内存清掉。
"""

from __future__ import annotations

import math
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, List, Optional

from PySide6.QtCore import (
    QEvent,
    QPoint,
    QRectF,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QPainter,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.clipboard import ClipboardStore, is_image_item
from core.storage import atomic_write_json, read_json_object
from core.verification_codes import CodeSnapshot

from .theme import Theme, glyph_icon

PANEL_WIDTH = 420
PANEL_MAX_HEIGHT = 460
ROW_HEIGHT = 64
GROUP_HEIGHT = 22
SHADOW = 26  # 投影画布余量（给柔和阴影留够扩散空间）
# 摘要可用像素宽：面板宽 - 外壳左右内边距 - 行左右边距 - 徽标 - 时间 - 间距 - 竖滚动条
# 用固定值而非 self.width()：行宽会被未省略文本的 sizeHint 撑大，形成"越量越宽"的反馈环。
TEXT_AVAIL = PANEL_WIDTH - 16 - 12 - 14 - 14 - 26 - 52 - 20 - 12
# 图片行左侧是 44px 缩略图而不是 26px 序号徽标，摘要可用宽度少 18px。
IMAGE_TEXT_AVAIL = TEXT_AVAIL - 18

# 面板位置单独存一个小 JSON，和剪贴板历史放在同一个 data 目录。
# 不塞进设置（ui_settings）里：位置是高频拖动写入，独立文件避免每次拖动都
# 重写整个设置对象；坏文件也不影响其它设置。
_POS_FILE = "clipboard_panel.json"


def _position_path(store: ClipboardStore) -> Path:
    return Path(store.path).parent / _POS_FILE


def _load_saved_pos(store: ClipboardStore) -> Optional[QPoint]:
    """读取上次拖动后的位置；文件缺失/损坏都当没存过，静默降级。"""
    data, _ = read_json_object(_position_path(store))
    if not isinstance(data, dict):
        return None
    x, y = data.get("x"), data.get("y")
    if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
        return None
    # 离谱的坐标（旧屏幕拔掉、分辨率变化）视为无效，交给调用方重新定位
    if abs(x) > 20000 or abs(y) > 20000:
        return None
    return QPoint(int(x), int(y))


def _save_pos(store: ClipboardStore, pos: QPoint) -> None:
    try:
        atomic_write_json(_position_path(store), {"x": pos.x(), "y": pos.y()})
    except OSError:
        pass  # 记不住位置不影响面板本身，静默失败


def _foreground_hwnd() -> int:
    """当前前台窗口句柄（粘贴目标）。非 Windows 返回 0。"""
    if sys.platform != "win32":
        return 0
    try:
        import ctypes

        return int(ctypes.windll.user32.GetForegroundWindow() or 0)
    except Exception:
        return 0


def _paste_into(hwnd: int) -> bool:
    """把焦点还给 hwnd 对应的窗口并发送 Ctrl+V；成功返回 True。

    这是「点击历史项即粘贴」的核心。必须在 QTimer 回调（已脱离鼠标事件链）
    里调用，且面板此时已 hide，否则焦点会被面板抢回导致粘错地方。
    """
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        u = ctypes.windll.user32
        # 目标窗口已关闭则放弃，免得粘到别的窗口
        if not u.IsWindow(hwnd):
            return False
        # 先把焦点还给原应用。SetForegroundWindow 有前台锁限制，
        # 用 AttachThreadInput 借当前前台线程的权限绕过。
        fg = u.GetForegroundWindow()
        cur_tid = u.GetCurrentThreadId()
        fg_tid = u.GetWindowThreadProcessId(fg, None)
        attached = False
        if fg_tid and fg_tid != cur_tid:
            attached = bool(u.AttachThreadInput(cur_tid, fg_tid, True))
        u.ShowWindow(hwnd, 9)  # SW_RESTORE
        u.SetForegroundWindow(hwnd)
        u.BringWindowToTop(hwnd)
        if attached:
            u.AttachThreadInput(cur_tid, fg_tid, False)
        if u.GetForegroundWindow() != hwnd:
            return False
        # SendInput 发 Ctrl+V（比 keybd_event 更可靠，不会被某些应用忽略）
        PUL = ctypes.POINTER(ctypes.c_ulong)

        class _KeyBdInput(ctypes.Structure):
            _fields_ = [
                ("wVk", wintypes.WORD),
                ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", PUL),
            ]

        class _InputUnion(ctypes.Union):
            _fields_ = [("ki", _KeyBdInput)]

        class _Input(ctypes.Structure):
            _fields_ = [("type", wintypes.DWORD), ("union", _InputUnion)]

        extra = ctypes.c_ulong(0)
        VK_CONTROL, VK_V, KEYEVENTF_KEYUP = 0x11, 0x56, 0x0002

        def key(vk: int, up: bool) -> None:
            inp = _Input()
            inp.type = 1  # INPUT_KEYBOARD
            inp.union.ki = _KeyBdInput(
                vk, 0, KEYEVENTF_KEYUP if up else 0, 0, ctypes.pointer(extra)
            )
            u.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))

        key(VK_CONTROL, False)
        key(VK_V, False)
        key(VK_V, True)
        key(VK_CONTROL, True)
        return True
    except Exception:
        return False


def _fmt_time(ts: float) -> str:
    """时间戳转成「刚刚 / N 分钟前 / HH:MM」这类短标签。"""
    delta = time.time() - ts
    if delta < 60:
        return "刚刚"
    if delta < 3600:
        return f"{int(delta // 60)} 分钟前"
    if delta < 86400:
        return time.strftime("%H:%M", time.localtime(ts))
    return time.strftime("%m-%d %H:%M", time.localtime(ts))


def _ellipsize(text: str, limit: int) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


class _DragHandle(QFrame):
    """标题栏：面板的可拖动区域，行为像普通窗口的标题条。"""

    dragFinished = Signal(QPoint)  # 松手时把窗口最终左上角交给面板存档

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("clipDragBar")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setCursor(Qt.OpenHandCursor)
        self._drag_origin: Optional[QPoint] = None  # 按下时鼠标全局坐标
        self._win_origin: Optional[QPoint] = None  # 按下时窗口左上角坐标
        self._moved = False  # 这次按下是否真的拖动过（区分点击与拖拽）

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            # 点击「清空」等子控件时，事件已被子控件消费，不会到这里；
            # 这里再挡一道，避免按在 grip 提示之类装饰上时误判。
            self._drag_origin = event.globalPosition().toPoint()
            win = self.window()
            self._win_origin = win.frameGeometry().topLeft()
            self._moved = False
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_origin is not None and self._win_origin is not None:
            if event.buttons() & Qt.LeftButton:
                delta = event.globalPosition().toPoint() - self._drag_origin
                self.window().move(self._win_origin + delta)
                self._moved = self._moved or delta.manhattanLength() > 3
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            if self._moved:
                # 用最终窗口位置存档，而不是鼠标位置：面板高度会随条数变化，
                # 存左上角才能让下次唤出时整个面板落在同一处。
                self.dragFinished.emit(self.window().frameGeometry().topLeft())
            self._drag_origin = None
            self._win_origin = None
            self._moved = False
            self.setCursor(Qt.OpenHandCursor)
        super().mouseReleaseEvent(event)


class _ClipRow(QFrame):
    """一条粘贴历史：来源 + 摘要 + 时间 + 置顶/删除，悬停高亮，点击写回。"""

    clicked = Signal(int)
    pinned = Signal(int)
    deleted = Signal(int)

    def __init__(
        self,
        index: int,
        source: str,
        text: str,
        ts: float,
        pinned: bool = False,
        parent: Optional[QWidget] = None,
        kind: str = "text",
        image_path: Optional[Path] = None,
        width: int = 0,
        height: int = 0,
        size_bytes: int = 0,
    ):
        super().__init__(parent)
        self.index = index
        self.item_sig = ""
        self._hovered = False
        self._pinned = bool(pinned)
        self._kind = "image" if kind == "image" else "text"
        self._raw_text = text
        self._raw_source = source or "未知来源"
        self._image_path = image_path
        self._width = int(width or 0)
        self._height = int(height or 0)
        self._size_bytes = int(size_bytes or 0)
        self.setObjectName("clipRow")
        self.setFixedHeight(ROW_HEIGHT)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAccessibleName(
            f"第 {index + 1} 条{'图片' if self._kind == 'image' else ''}剪贴内容"
        )

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 9, 14, 9)
        layout.setSpacing(10)

        # 左侧：文本是序号徽标（辉光色小方块），图片是 44px 缩略图。
        self.badge = QLabel()
        self.badge.setAlignment(Qt.AlignCenter)
        if self._kind == "image":
            self.badge.setObjectName("clipThumb")
            self.badge.setFixedSize(44, 44)
            thumb = QPixmap(str(image_path)) if image_path is not None else QPixmap()
            if not thumb.isNull():
                self.badge.setPixmap(
                    thumb.scaled(42, 42, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                )
            else:
                self.badge.setText("图")
                f = QFont(); f.setPixelSize(12); f.setBold(True)
                self.badge.setFont(f)
            if self._size_bytes:
                self.setToolTip(
                    f"图片 {self._width}×{self._height} · {self._size_bytes / 1024:.0f} KB"
                )
            else:
                self.setToolTip(f"图片 {self._width}×{self._height}")
        else:
            self.badge.setObjectName("clipBadge")
            self.badge.setText(f"{index + 1}")
            self.badge.setFixedSize(26, 26)
        layout.addWidget(self.badge, 0, Qt.AlignTop)

        # 中间：来源（小字）+ 摘要（大字）；都按像素宽度省略，绝不让长文本顶掉时间
        column = QVBoxLayout()
        column.setSpacing(3)
        self.source_label = QLabel(self._raw_source)
        self.source_label.setObjectName("clipSource")
        self.source_label.setWordWrap(False)
        self.text_label = QLabel(text)
        self.text_label.setObjectName("clipText")
        self.text_label.setWordWrap(False)
        # 关键：允许这两个标签被压缩到省略后的宽度，否则 sizeHint 会把整行撑宽
        self.source_label.setMinimumWidth(0)
        self.text_label.setMinimumWidth(0)
        column.addWidget(self.source_label)
        column.addWidget(self.text_label)
        layout.addLayout(column, 1)

        # 右侧：时间在上，置顶图钉 + 删除按钮在下；固定宽度，永不被长文本挤掉
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(2)
        self.time_label = QLabel(_fmt_time(ts))
        self.time_label.setObjectName("clipTime")
        self.time_label.setFixedWidth(52)
        self.time_label.setAlignment(Qt.AlignRight | Qt.AlignTop)
        right.addWidget(self.time_label, 0, Qt.AlignRight | Qt.AlignTop)
        right.addStretch(1)
        self.pin_button = QLabel()
        self.pin_button.setObjectName("clipPin")
        self.pin_button.setFixedSize(24, 24)
        self.pin_button.setAlignment(Qt.AlignCenter)
        self.pin_button.setCursor(Qt.PointingHandCursor)
        self.pin_button.setToolTip("取消置顶" if self._pinned else "置顶这条")
        self.pin_button.setAccessibleName("取消置顶" if self._pinned else "置顶这条")
        self.pin_button.mousePressEvent = self._on_pin_press
        self.delete_button = QLabel()
        self.delete_button.setObjectName("clipDelete")
        self.delete_button.setFixedSize(24, 24)
        self.delete_button.setAlignment(Qt.AlignCenter)
        self.delete_button.setCursor(Qt.PointingHandCursor)
        self.delete_button.setToolTip("删除这条（Del）")
        self.delete_button.setAccessibleName("删除这条")
        self.delete_button.mousePressEvent = self._on_delete_press
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(4)
        buttons.addWidget(self.pin_button)
        buttons.addWidget(self.delete_button)
        right.addLayout(buttons)
        layout.addLayout(right, 0)

        # 字体必须在 Python 侧显式设置：QSS 的 font-size 只影响渲染、不改 widget.font()，
        # 会让 elidedText 的度量用默认小字号算，结果"以为放得下"却渲染溢出。
        self._set_fonts()
        self._apply_sheet()
        self._elide()

    def _set_fonts(self) -> None:
        f_badge = QFont(); f_badge.setPixelSize(11); f_badge.setBold(True)
        f_src = QFont(); f_src.setPixelSize(10)
        f_text = QFont(); f_text.setPixelSize(13)
        f_time = QFont(); f_time.setPixelSize(10)
        self.badge.setFont(f_badge)
        self.source_label.setFont(f_src)
        self.text_label.setFont(f_text)
        self.time_label.setFont(f_time)

    def _elide(self) -> None:
        """按固定可用像素宽给来源/摘要加省略号（中文按字宽算，不用字数猜）。"""
        avail = max(60, IMAGE_TEXT_AVAIL if self._kind == "image" else TEXT_AVAIL)
        self.text_label.setText(
            QFontMetricsF(self.text_label.font()).elidedText(
                " ".join(self._raw_text.split()), Qt.ElideRight, avail
            )
        )
        self.source_label.setText(
            QFontMetricsF(self.source_label.font()).elidedText(
                self._raw_source, Qt.ElideRight, avail
            )
        )

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._elide()

    def _apply_sheet(self) -> None:
        p = Theme.palette()
        hover = p.accent_soft
        pin_color = p.accent if self._pinned else p.text_secondary
        self.pin_button.setPixmap(glyph_icon("pin", 16, pin_color).pixmap(16, 16))
        self.delete_button.setPixmap(glyph_icon("trash", 15, p.text_secondary).pixmap(15, 15))
        self.setStyleSheet(
            f"QFrame#clipRow {{ background:{p.surface}; border-radius:10px; border:1px solid transparent; }}"
            f"QFrame#clipRow:hover {{ background:{hover}; }}"
            f"QFrame#clipRow[selected=\"true\"] {{ background:{hover}; border:1px solid {p.accent}; }}"
            f"QLabel#clipBadge {{ background:{p.accent_soft}; color:{p.accent}; "
            f"border-radius:13px; font-size:11px; font-weight:700; }}"
            f"QLabel#clipThumb {{ background:{p.accent_soft}; border-radius:8px; color:{p.accent}; }}"
            f"QLabel#clipSource {{ color:{p.text_tertiary}; font-size:10px; }}"
            f"QLabel#clipText {{ color:{p.text}; font-size:13px; }}"
            f"QLabel#clipTime {{ color:{p.text_tertiary}; font-size:10px; }}"
            f"QLabel#clipPin {{ background:transparent; border-radius:9px; }}"
            f"QLabel#clipPin:hover {{ background:{p.accent_soft}; }}"
            f"QLabel#clipDelete {{ background:transparent; border-radius:9px; }}"
            f"QLabel#clipDelete:hover {{ background:{p.accent_soft}; }}"
        )

    def refresh_theme(self) -> None:
        self._apply_sheet()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        super().leaveEvent(event)

    def _on_pin_press(self, event) -> None:  # noqa: N802
        # 置顶会重排列表并重建行，和点击条目一样挪到下一轮事件循环再处理。
        if event.button() == Qt.LeftButton:
            QTimer.singleShot(0, lambda idx=self.index: self.pinned.emit(idx))
            event.accept()
            return

    def _on_delete_press(self, event) -> None:  # noqa: N802
        # 删除会重建列表，同样延后一拍再处理，避免在按钮事件链里销毁自己。
        if event.button() == Qt.LeftButton:
            QTimer.singleShot(0, lambda idx=self.index: self.deleted.emit(idx))
            event.accept()
            return

    def mousePressEvent(self, event) -> None:  # noqa: N802
        # 关键：把真正的处理投递到下一轮事件循环，而不是在鼠标按下事件链里
        # 同步执行「写剪贴板 + 关窗口 + 焦点切换」。后者在 Windows 的
        # WindowStaysOnTopHint + 透明窗口上曾引发崩溃（闪退）。
        if event.button() == Qt.LeftButton:
            QTimer.singleShot(0, lambda idx=self.index: self.clicked.emit(idx))
            event.accept()
            return
        super().mousePressEvent(event)


class _OtpCard(QFrame):
    """临时验证码卡片：只活在面板显示期间，点按才写回剪贴板。"""

    picked = Signal(str)

    def __init__(
        self, code: str, service: str, expires_at: float, parent: Optional[QWidget] = None
    ):
        super().__init__(parent)
        self._code = str(code)
        self.expires_at = float(expires_at)
        self.setObjectName("clipOtpCard")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(64)
        self.setAccessibleName(f"手机验证码 {self._code}，{service}，点按粘贴")
        self.setAccessibleDescription("点按后直接粘贴到刚才的应用")
        self.setToolTip("点按复制并粘贴验证码（不会记入剪贴板历史）")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(10)
        self.icon = QLabel()
        self.icon.setObjectName("clipOtpIcon")
        self.icon.setFixedSize(34, 34)
        self.icon.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.icon, 0, Qt.AlignVCenter)

        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(1)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)
        self.source_label = QLabel(f"手机验证码 · {service}")
        self.source_label.setObjectName("clipOtpSource")
        self.source_label.setMinimumWidth(0)
        top.addWidget(self.source_label)
        top.addStretch(1)
        self.action_label = QLabel("点按粘贴")
        self.action_label.setObjectName("clipOtpAction")
        top.addWidget(self.action_label)
        column.addLayout(top)

        bottom = QHBoxLayout()
        bottom.setContentsMargins(0, 0, 0, 0)
        bottom.setSpacing(6)
        self.code_label = QLabel(self._code)
        self.code_label.setObjectName("clipOtpCode")
        code_font = QFont(self.code_label.font())
        code_font.setPixelSize(23)
        code_font.setBold(True)
        code_font.setLetterSpacing(QFont.AbsoluteSpacing, 1.5)
        self.code_label.setFont(code_font)
        bottom.addWidget(self.code_label)
        bottom.addStretch(1)
        self.count_label = QLabel("")
        self.count_label.setObjectName("clipOtpCount")
        self.count_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        bottom.addWidget(self.count_label)
        column.addLayout(bottom)
        layout.addLayout(column, 1)

        for child in (self.icon, self.source_label, self.action_label, self.code_label, self.count_label):
            child.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._apply_sheet()

    def _apply_sheet(self) -> None:
        p = Theme.palette()
        self.icon.setPixmap(glyph_icon("lock", 18, p.accent).pixmap(18, 18))
        self.setStyleSheet(
            f"QFrame#clipOtpCard {{ background:{p.surface}; border:1px solid {p.accent}; border-radius:10px; }}"
            f"QFrame#clipOtpCard:hover {{ background:{p.accent_soft}; }}"
            f"QLabel#clipOtpIcon {{ background:{p.accent_soft}; border-radius:8px; }}"
            f"QLabel#clipOtpSource {{ color:{p.text_tertiary}; font-size:10px; font-weight:700; }}"
            f"QLabel#clipOtpAction {{ color:{p.accent}; font-size:10px; font-weight:700; }}"
            f"QLabel#clipOtpCode {{ color:{p.text}; }}"
            f"QLabel#clipOtpCount {{ color:{p.text_secondary}; font-size:11px; font-weight:600; }}"
        )

    def refresh_theme(self) -> None:
        self._apply_sheet()

    def update_countdown(self, now: float) -> bool:
        remaining = self.expires_at - now
        if remaining <= 0:
            self.count_label.setText("已过期")
            return False
        seconds = int(math.ceil(remaining))
        hours, remainder = divmod(seconds, 3600)
        minutes, secs = divmod(remainder, 60)
        if hours:
            self.count_label.setText(f"剩余 {hours}:{minutes:02d}:{secs:02d}")
        else:
            self.count_label.setText(f"剩余 {minutes:02d}:{secs:02d}")
        return True

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            # 和剪贴板行一致：让点击先脱离 Qt 鼠标事件链，避免关闭透明浮层时崩溃。
            QTimer.singleShot(0, self._emit_pick)
        event.accept()

    def _emit_pick(self) -> None:
        self.picked.emit(self._code)


class ClipboardPanel(QWidget):
    """剪贴板历史浮层：无边框、透明背景、自绘柔和投影，快捷键切换。"""

    _phone_codes_ready = Signal(int, object)

    def __init__(
        self,
        store: ClipboardStore,
        parent: Optional[QWidget] = None,
        code_reader: Any = None,
        code_clock: Optional[Callable[[], float]] = None,
    ):
        super().__init__(None)  # 顶层窗口，不挂父控件，否则会被裁掉
        self.store = store
        self._rows: List[_ClipRow] = []
        self._visible = False
        self._selected = 0
        self._pending_select_sig: Optional[str] = None
        self._group_count = 0
        self._shadow_pm = QPixmap()
        self._shown_at = 0.0  # 最近一次显示的时间，用于失焦关闭的宽限
        self._paste_target = 0  # 唤出面板前的前台窗口，点击历史项时把内容粘回这里
        self._saved_pos = _load_saved_pos(store)  # 上次拖到的位置，跨启动保留
        self._code_reader = code_reader
        self._code_clock = code_clock or time.time
        self._phone_snapshot: Optional[CodeSnapshot] = None
        self._phone_request_id = 0
        self._phone_loading = False
        self._otp_cards: List[_OtpCard] = []
        self._otp_signature: tuple = ()
        self._phone_codes_ready.connect(self._on_phone_codes_ready)

        # 面板开着时也保持同步：剪贴板 dataChanged 跨进程可能漏发，用轻量轮询兜底
        self._sync_timer = QTimer(self)
        self._sync_timer.setInterval(600)
        self._sync_timer.timeout.connect(self._sync_now)
        self._phone_refresh_timer = QTimer(self)
        self._phone_refresh_timer.setInterval(5000)
        self._phone_refresh_timer.timeout.connect(self._request_phone_codes)
        self._phone_tick_timer = QTimer(self)
        self._phone_tick_timer.setInterval(1000)
        self._phone_tick_timer.timeout.connect(self._tick_phone_cards)

        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setWindowTitle("粘贴历史")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(SHADOW, SHADOW, SHADOW, SHADOW)
        outer.setSpacing(0)

        self.shell = QFrame()
        self.shell.setObjectName("clipShell")
        self.shell.setAttribute(Qt.WA_StyledBackground, True)
        outer.addWidget(self.shell)

        shell_layout = QVBoxLayout(self.shell)
        shell_layout.setContentsMargins(16, 14, 12, 14)
        shell_layout.setSpacing(8)

        # 头部：可拖动的标题栏（grip 提示 + 标题 + 计数 + 清空）
        self.drag_bar = _DragHandle()
        self.drag_bar.dragFinished.connect(self._on_drag_finished)
        head = QHBoxLayout(self.drag_bar)
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)
        self.grip = QLabel("⠿")
        self.grip.setObjectName("clipGrip")
        self.grip.setCursor(Qt.OpenHandCursor)
        head.addWidget(self.grip)
        self.title_label = QLabel("剪贴板历史")
        self.title_label.setObjectName("clipTitle")
        head.addWidget(self.title_label)
        head.addStretch(1)
        self.count_label = QLabel("")
        self.count_label.setObjectName("clipCount")
        head.addWidget(self.count_label)
        self.clear_button = QLabel("清空")
        self.clear_button.setObjectName("clipClear")
        self.clear_button.setCursor(Qt.PointingHandCursor)
        self.clear_button.mousePressEvent = self._on_clear_press
        head.addWidget(self.clear_button)
        shell_layout.addWidget(self.drag_bar)

        # 第二行：历史搜索 + 来源应用筛选
        self.toolbar = QWidget()
        tool_layout = QHBoxLayout(self.toolbar)
        tool_layout.setContentsMargins(0, 0, 0, 0)
        tool_layout.setSpacing(8)
        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("clipSearch")
        self.search_edit.setPlaceholderText("搜索历史…（Ctrl+F）")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setFixedHeight(30)
        self.search_edit.textChanged.connect(self._on_filter_changed)
        self.search_edit.installEventFilter(self)
        tool_layout.addWidget(self.search_edit, 1)
        self.source_combo = QComboBox()
        self.source_combo.setObjectName("clipSource")
        self.source_combo.setFixedWidth(126)
        self.source_combo.setFixedHeight(30)
        self.source_combo.setToolTip("按来源应用筛选")
        self.source_combo.currentIndexChanged.connect(self._on_filter_changed)
        tool_layout.addWidget(self.source_combo, 0)
        shell_layout.addWidget(self.toolbar)

        # 顶部临时验证码卡片：只有读到仍在有效期内的验证码时才展开
        self.phone_codes_section = QWidget()
        phone_layout = QVBoxLayout(self.phone_codes_section)
        phone_layout.setContentsMargins(0, 2, 0, 2)
        phone_layout.setSpacing(0)
        self.phone_codes_layout = QVBoxLayout()
        self.phone_codes_layout.setContentsMargins(0, 0, 0, 0)
        self.phone_codes_layout.setSpacing(6)
        phone_layout.addLayout(self.phone_codes_layout)
        self.phone_codes_section.hide()
        shell_layout.addWidget(self.phone_codes_section)

        # 列表
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list_host = QWidget()
        self.list_layout = QVBoxLayout(self.list_host)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(6)
        self.list_layout.addStretch(1)
        self.scroll.setWidget(self.list_host)
        shell_layout.addWidget(self.scroll, 1)

        # 底部提示
        self.hint_label = QLabel("↑↓ 选择 · Enter 粘贴 · P 置顶 · Del 删除 · Ctrl+F 搜索 · Esc 关闭")
        self.hint_label.setObjectName("clipHint")
        shell_layout.addWidget(self.hint_label)

        self._apply_sheet()
        self._build_rows()
        self.hide()

    # ---------- 主题 ----------

    def _apply_sheet(self) -> None:
        p = Theme.palette()
        self.setStyleSheet(
            f"QFrame#clipShell {{ background:{p.window}; border:1px solid {p.border}; "
            f"border-radius:14px; }}"
            f"QFrame#clipDragBar {{ background:transparent; }}"
            f"QLabel#clipGrip {{ color:{p.text_tertiary}; font-size:15px; }}"
            f"QLabel#clipTitle {{ color:{p.text}; font-size:14px; font-weight:700; }}"
            f"QLabel#clipCount {{ color:{p.text_tertiary}; font-size:11px; }}"
            f"QLabel#clipClear {{ color:{p.accent}; font-size:11px; font-weight:600; }}"
            f"QLabel#clipHint {{ color:{p.text_tertiary}; font-size:10px; }}"
            f"QLineEdit#clipSearch {{ background:{p.surface}; color:{p.text}; "
            f"border:1px solid {p.border}; border-radius:8px; padding:0 10px; font-size:12px; }}"
            f"QComboBox#clipSource {{ background:{p.surface}; color:{p.text}; "
            f"border:1px solid {p.border}; border-radius:8px; padding:0 8px; font-size:11px; }}"
            f"QComboBox#clipSource::drop-down {{ border:none; width:18px; }}"
            f"QLabel#clipGroup {{ color:{p.text_tertiary}; font-size:10px; font-weight:700; }}"
            f"QLabel#clipGroupPinned {{ color:{p.accent}; font-size:10px; font-weight:700; }}"
            f"QLabel#clipEmpty {{ color:{p.text_tertiary}; font-size:12px; padding:18px 4px; }}"
            f"QScrollArea {{ background:transparent; border:none; }}"
            f"QScrollArea > QWidget > QWidget {{ background:transparent; }}"
            f"QScrollBar:vertical {{ width:8px; background:transparent; }}"
            f"QScrollBar::handle:vertical {{ background:{p.border}; border-radius:4px; "
            f"min-height:30px; }}"
            f"QScrollBar::add-line, QScrollBar::sub-line {{ height:0; }}"
        )
        for row in self._rows:
            row.refresh_theme()
        for card in self._otp_cards:
            card.refresh_theme()

    def refresh_theme(self) -> None:
        self._apply_sheet()
        self._make_shadow()  # 阴影颜色随主题走
        self.update()

    # ---------- 列表构建 ----------

    def _populate_sources(self) -> None:
        """刷新来源筛选下拉：保留当前筛选值，新增/消失的来源自动跟上。"""
        current = self.source_combo.currentData()
        sources = sorted({str(it.get("source") or "") for it in self.store.items})
        self.source_combo.blockSignals(True)
        self.source_combo.clear()
        self.source_combo.addItem("全部来源", None)
        for src in sources:
            self.source_combo.addItem(src or "未知来源", src)
        idx = self.source_combo.findData(current)
        self.source_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.source_combo.blockSignals(False)

    def _filtered_entries(self) -> List[tuple[int, dict]]:
        """返回 (store 下标, 条目)：先按来源筛选，再按搜索词匹配文本/来源/图片。"""
        query = self.search_edit.text().strip().casefold()
        source_filter = self.source_combo.currentData()
        out: List[tuple[int, dict]] = []
        for i, it in enumerate(self.store.items):
            if source_filter is not None and str(it.get("source") or "") != source_filter:
                continue
            if query:
                parts = [str(it.get("text") or ""), str(it.get("source") or "")]
                if is_image_item(it):
                    parts.append("图片 image")
                if query not in " ".join(parts).casefold():
                    continue
            out.append((i, it))
        return out

    @staticmethod
    def _row_display_text(it: dict) -> str:
        if is_image_item(it):
            width, height = int(it.get("width") or 0), int(it.get("height") or 0)
            return f"图片 · {width}×{height}" if width and height else "图片"
        return str(it.get("text") or "")

    def _add_group(self, title: str, count: int, pinned: bool) -> None:
        box = QWidget()
        box.setFixedHeight(GROUP_HEIGHT)
        layout = QHBoxLayout(box)
        layout.setContentsMargins(4, 0, 4, 0)
        layout.setSpacing(6)
        p = Theme.palette()
        icon = QLabel()
        icon.setPixmap(
            glyph_icon(
                "pin" if pinned else "clock",
                12,
                p.accent if pinned else p.text_tertiary,
            ).pixmap(12, 12)
        )
        label = QLabel(f"{title} · {count}")
        label.setObjectName("clipGroupPinned" if pinned else "clipGroup")
        layout.addWidget(icon)
        layout.addWidget(label)
        layout.addStretch(1)
        self.list_layout.insertWidget(self.list_layout.count() - 1, box)
        self._group_count += 1

    def _add_row(self, index: int, it: dict) -> None:
        image_path = self.store.image_path(it) if is_image_item(it) else None
        row = _ClipRow(
            index,
            it.get("source", ""),
            self._row_display_text(it),
            it.get("ts", 0.0),
            bool(it.get("pinned")),
            kind="image" if is_image_item(it) else "text",
            image_path=image_path,
            width=int(it.get("width") or 0),
            height=int(it.get("height") or 0),
            size_bytes=int(it.get("bytes") or 0),
        )
        row.item_sig = str(it.get("sig") or "")
        row.clicked.connect(self._on_pick)
        row.pinned.connect(self._on_pin)
        row.deleted.connect(self._on_delete)
        self.list_layout.insertWidget(self.list_layout.count() - 1, row)
        self._rows.append(row)

    def _build_rows(self) -> None:
        # 清掉旧行（保留末尾的 stretch）
        while self.list_layout.count() > 1:
            item = self.list_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                # 先摘离父级再延后 delete：deleteLater 要等主事件循环才执行，
                # 中间若马上重建并重绘，旧行会画在新分组/新行上面形成重影。
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._rows = []
        self._group_count = 0
        self._populate_sources()
        entries = self._filtered_entries()
        pinned_entries = [(i, it) for i, it in entries if it.get("pinned")]
        normal_entries = [(i, it) for i, it in entries if not it.get("pinned")]

        if pinned_entries:
            self._add_group("置顶", len(pinned_entries), True)
            for i, it in pinned_entries:
                self._add_row(i, it)
        if normal_entries:
            if pinned_entries:
                self._add_group("历史", len(normal_entries), False)
            for i, it in normal_entries:
                self._add_row(i, it)
        if not entries:
            filtered = bool(self.search_edit.text().strip()) or self.source_combo.currentData() is not None
            empty = QLabel("没有匹配的剪贴内容" if filtered else "还没有剪贴内容")
            empty.setObjectName("clipEmpty")
            empty.setAlignment(Qt.AlignCenter)
            self.list_layout.insertWidget(self.list_layout.count() - 1, empty)

        if not self._rows:
            self._selected = -1
        elif self._pending_select_sig is not None:
            target = next(
                (pos for pos, row in enumerate(self._rows) if row.item_sig == self._pending_select_sig),
                None,
            )
            self._pending_select_sig = None
            self._selected = target if target is not None else 0
        else:
            self._selected = max(0, min(self._selected, len(self._rows) - 1))
        self._apply_selection(scroll=False)
        pinned = len(pinned_entries)
        total = len(self.store.items)
        shown = len(self._rows)
        if shown == total:
            self.count_label.setText(
                f"{shown} 条 · {pinned} 置顶" if pinned else f"{shown} 条"
            )
        else:
            self.count_label.setText(
                f"匹配 {shown}/{total} 条"
                + (f" · {pinned} 置顶" if pinned else "")
            )
        self._fit_height()

    def _apply_selection(self, scroll: bool = True) -> None:
        """把键盘选中态落到行样式与无障碍属性上，并滚进可视区。"""
        for i, row in enumerate(self._rows):
            selected = i == self._selected
            if row.property("selected") != selected:
                row.setProperty("selected", selected)
                row.style().unpolish(row)
                row.style().polish(row)
                row.update()
            row.setAccessibleDescription("已选中" if selected else "")
        if scroll and 0 <= self._selected < len(self._rows):
            self.scroll.ensureWidgetVisible(self._rows[self._selected], 0, 8)

    def _fit_height(self) -> None:
        rows = len(self._rows)
        content = min(rows, 6) * (ROW_HEIGHT + 6) + self._group_count * GROUP_HEIGHT
        extra = 60 if rows == 0 else 0
        codes_height = (
            self.phone_codes_section.sizeHint().height() + 8
            if not self.phone_codes_section.isHidden()
            else 0
        )
        target = min(
            PANEL_MAX_HEIGHT + codes_height,
            160 + content + extra + codes_height,
        )
        self.setFixedSize(PANEL_WIDTH + SHADOW * 2, target + SHADOW * 2)
        self._make_shadow()

    def _on_pick(self, index: int) -> None:
        # 已在 QTimer 回调里，脱离了鼠标事件链；这里同步执行是安全的。
        if not self.store.restore(index):
            return
        target = self._paste_target
        self.hide_panel()
        # 延迟一拍：等面板真正 hide、剪贴板 ownership 交到系统，再把焦点还给
        # 原窗口发 Ctrl+V，否则焦点可能被面板/悬浮球抢回，粘到错误的地方。
        if target:
            QTimer.singleShot(90, lambda h=target: _paste_into(h))

    def _reset_filters(self) -> None:
        self.search_edit.blockSignals(True)
        self.search_edit.clear()
        self.search_edit.blockSignals(False)
        self.source_combo.blockSignals(True)
        if self.source_combo.count():
            self.source_combo.setCurrentIndex(0)
        self.source_combo.blockSignals(False)

    def _on_clear_press(self, event) -> None:
        self.store.clear()
        self._reset_filters()
        self._build_rows()
        event.accept()

    def _on_pin(self, index: int) -> None:
        """图钉切换置顶；store 立即落盘，列表按新顺序重建并保持选中同一条。"""
        if index < 0 or index >= len(self.store.items):
            return
        sig = str(self.store.items[index].get("sig") or "")
        self.store.toggle_pin(index)
        self._pending_select_sig = sig or None
        self._build_rows()

    def _on_delete(self, index: int) -> None:
        """快捷删除一条；图片文件与明文备份由 store 一起清掉。"""
        current = self._rows[self._selected] if 0 <= self._selected < len(self._rows) else None
        old_sig = current.item_sig if current is not None and current.index != index else None
        if not self.store.remove(index):
            return
        if old_sig:
            self._pending_select_sig = old_sig
        self._build_rows()

    def _on_filter_changed(self, *_args) -> None:
        """搜索词或来源筛选变化：保持当前选中项（若仍可见），否则回到第一条。"""
        current = self._rows[self._selected] if 0 <= self._selected < len(self._rows) else None
        self._pending_select_sig = current.item_sig if current is not None else None
        self._build_rows()

    # ---------- 显示 / 隐藏 ----------

    def toggle(self) -> None:
        if self._visible:
            self.hide_panel()
        else:
            self.show_panel()

    def show_panel(self) -> None:
        # 抢焦点之前先记下用户原本在用的窗口，点击历史项时把内容粘回那里。
        fw = _foreground_hwnd()
        # 若当前前台就是面板自己（连按热键 toggling），沿用上一次的目标，别覆盖成自己
        try:
            if fw and fw != int(self.winId()):
                self._paste_target = fw
        except Exception:
            pass
        # 唤出时主动补读一次：跨进程复制的 dataChanged 可能漏发，
        # 这一步保证「刚复制的东西」立刻出现在列表顶部。
        self.store.poll_current()
        self._reset_filters()
        self._build_rows()
        self._place_panel()
        self._visible = True
        self._shown_at = time.monotonic()
        self._selected = 0
        self._apply_selection(scroll=False)
        self.show()
        self.raise_()
        self.activateWindow()
        # 焦点给到面板，方向键 / 回车 / P 才可用；Ctrl+F 再切到搜索框
        self.setFocus()
        self._sync_timer.start()
        self._phone_refresh_timer.start()
        self._phone_tick_timer.start()
        self._request_phone_codes()

    def hide_panel(self) -> None:
        self._visible = False
        self._sync_timer.stop()
        self._phone_refresh_timer.stop()
        self._phone_tick_timer.stop()
        self._phone_request_id += 1
        self._phone_loading = False
        self._phone_snapshot = None
        self._clear_phone_cards()
        self.hide()

    def _sync_now(self) -> None:
        """开着面板时定期补读剪贴板，有新内容就重建列表。"""
        if not self._visible:
            return
        if self.store.poll_current():
            self._build_rows()

    # ---------- 临时手机验证码 ----------

    def _clear_phone_cards(self) -> None:
        while self.phone_codes_layout.count():
            item = self.phone_codes_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self._otp_cards = []
        self._otp_signature = ()
        self.phone_codes_section.hide()

    def _show_phone_snapshot(self, snapshot: CodeSnapshot) -> None:
        """只把未过期的候选渲染成卡片；旧签名不变就不重建，避免每 5 秒闪烁。"""
        self._phone_snapshot = snapshot
        now = self._code_clock()
        codes = (
            [item for item in snapshot.codes if item.expires_at > now]
            if snapshot.status == "ok"
            else []
        )
        signature = tuple(
            (item.code, item.service, item.sent_at, item.expires_at) for item in codes
        )
        was_visible = not self.phone_codes_section.isHidden()
        if signature != self._otp_signature:
            self._clear_phone_cards()
            for item in codes:
                card = _OtpCard(
                    item.code,
                    item.service,
                    item.expires_at,
                )
                card.picked.connect(self._on_phone_code_picked)
                card.update_countdown(now)
                self.phone_codes_layout.addWidget(card)
                self._otp_cards.append(card)
            self._otp_signature = signature
        else:
            for card in self._otp_cards:
                card.update_countdown(now)
        visible = bool(codes)
        self.phone_codes_section.setVisible(visible)
        if visible != was_visible:
            self._fit_height()

    def _request_phone_codes(self) -> None:
        """在后台只读一次手机连接；同一时刻只跑一个读取任务。"""
        if not self._visible or self._phone_loading:
            return
        try:
            if self._code_reader is None:
                from core.phone_link import PhoneLinkCodeReader

                self._code_reader = PhoneLinkCodeReader()
            reader = self._code_reader
        except Exception:
            self._show_phone_snapshot(
                CodeSnapshot("unavailable", message="手机连接读取不可用", checked_at=time.time())
            )
            return
        self._phone_request_id += 1
        request_id = self._phone_request_id
        self._phone_loading = True

        def work() -> None:
            try:
                snapshot = reader.read()
                if not isinstance(snapshot, CodeSnapshot):
                    snapshot = CodeSnapshot("error", message="读取手机连接失败", checked_at=time.time())
            except Exception:
                snapshot = CodeSnapshot("error", message="读取手机连接失败", checked_at=time.time())
            try:
                self._phone_codes_ready.emit(request_id, snapshot)
            except RuntimeError:
                pass

        threading.Thread(target=work, name="clipboard-phone-codes", daemon=True).start()

    def _on_phone_codes_ready(self, request_id: int, snapshot: object) -> None:
        if not self._visible or request_id != self._phone_request_id:
            return
        self._phone_loading = False
        if not isinstance(snapshot, CodeSnapshot):
            return
        self._show_phone_snapshot(snapshot)

    def _tick_phone_cards(self) -> None:
        if not self._visible:
            return
        now = self._code_clock()
        expired = False
        for card in self._otp_cards:
            if not card.update_countdown(now):
                expired = True
        if expired and self._phone_snapshot is not None:
            snapshot = self._phone_snapshot
            active = tuple(item for item in snapshot.codes if item.expires_at > now)
            self._show_phone_snapshot(
                CodeSnapshot(snapshot.status, active, snapshot.message, snapshot.checked_at)
            )

    def _on_phone_code_picked(self, code: str) -> None:
        if not self.store.copy_sensitive(code):
            return
        target = self._paste_target
        self.hide_panel()
        if target:
            QTimer.singleShot(90, lambda h=target: _paste_into(h))

    def _on_drag_finished(self, pos: QPoint) -> None:
        """松手后记下位置，下一次（含下次启动）唤出就回到这里。"""
        self._saved_pos = QPoint(pos)
        _save_pos(self.store, pos)

    def _place_panel(self) -> None:
        """优先回到用户拖过的位置；没有/已失效时才跟鼠标。"""
        if self._restore_saved_pos():
            return
        self._place_near_cursor()

    def _restore_saved_pos(self) -> bool:
        """把面板放回存档位置；屏幕布局变了导致落点不可见则返回 False。"""
        if self._saved_pos is None:
            return False
        pos = self._saved_pos
        for screen in QApplication.screens():
            area = screen.availableGeometry()
            # 只要存档点在屏幕范围内，就贴回该屏并把越出的边缘拉回来
            if area.adjusted(-8, -8, 8, 8).contains(pos):
                x = max(area.left(), min(pos.x(), area.right() - self.width() + 1))
                y = max(area.top(), min(pos.y(), area.bottom() - self.height() + 1))
                self.move(x, y)
                return True
        return False  # 显示器拔了/分辨率变了：重新跟着鼠标走

    def _place_near_cursor(self) -> None:
        """没有存档位置时，面板出现在鼠标附近，但不越出屏幕。"""
        screen = QApplication.primaryScreen() or self.screen()
        if screen is None:
            return
        area = screen.availableGeometry()
        cursor = screen.geometry().center()
        try:
            from PySide6.QtGui import QCursor

            cursor = QCursor.pos()
        except Exception:
            pass
        x = cursor.x() - self.width() // 2
        y = cursor.y() + 18
        x = max(area.left() + 8, min(x, area.right() - self.width() - 8))
        y = max(area.top() + 8, min(y, area.bottom() - self.height() - 8))
        self.move(x, y)

    # ---------- 键盘 ----------

    def _move_selection(self, delta: int) -> None:
        if not self._rows:
            return
        self._selected = max(0, min(len(self._rows) - 1, self._selected + delta))
        self._apply_selection()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        key = event.key()
        if key == Qt.Key_Escape:
            self.hide_panel()
            return
        if key in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Home, Qt.Key_End):
            if not self._rows:
                return
            if key == Qt.Key_Home:
                self._selected = 0
            elif key == Qt.Key_End:
                self._selected = len(self._rows) - 1
            else:
                delta = -1 if key == Qt.Key_Up else 1
                self._selected = max(0, min(len(self._rows) - 1, self._selected + delta))
            self._apply_selection()
            return
        if key in (Qt.Key_Return, Qt.Key_Enter):
            idx = self._current_index()
            if idx is not None:
                self._on_pick(idx)
            return
        if key == Qt.Key_P:
            idx = self._current_index()
            if idx is not None:
                self._on_pin(idx)
            return
        if key == Qt.Key_Delete:
            idx = self._current_index()
            if idx is not None:
                self._on_delete(idx)
            return
        if key == Qt.Key_F and event.modifiers() & Qt.ControlModifier:
            self.search_edit.setFocus()
            self.search_edit.selectAll()
            return
        super().keyPressEvent(event)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        """搜索框里也能用方向键/回车/删除，Esc 先清空搜索再关面板。"""
        if obj is self.search_edit and event.type() == QEvent.KeyPress:
            key = event.key()
            if key == Qt.Key_Escape:
                if self.search_edit.text():
                    self.search_edit.clear()
                else:
                    self.hide_panel()
                return True
            if key in (Qt.Key_Down, Qt.Key_Up):
                self._move_selection(1 if key == Qt.Key_Down else -1)
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                idx = self._current_index()
                if idx is not None:
                    self._on_pick(idx)
                return True
            if key == Qt.Key_Delete:
                idx = self._current_index()
                if idx is not None:
                    self._on_delete(idx)
                    return True
        return super().eventFilter(obj, event)

    def _current_index(self) -> Optional[int]:
        """当前选中行对应的 store 下标；筛选/分组后行序不再等于 store 序。"""
        if 0 <= self._selected < len(self._rows):
            return self._rows[self._selected].index
        return None

    # ---------- 失焦即关 ----------

    def focusOutEvent(self, event) -> None:  # noqa: N802
        # 刚显示时 activateWindow/setFocus 可能立刻触发一次 focusOut，
        # 给 300ms 宽限，避免面板"一闪而过"。
        if self._visible and (time.monotonic() - self._shown_at) > 0.30:
            QTimer.singleShot(150, self._close_if_unfocused)
        super().focusOutEvent(event)

    def _close_if_unfocused(self) -> None:
        if not self._visible:
            return
        focus = QApplication.focusWidget()
        # 焦点在面板内部（或已无焦点）则保持；否则关闭
        if focus is not None and focus is not self and not self.isAncestorOf(focus):
            self.hide_panel()

    # ---------- 阴影 ----------

    def _make_shadow(self) -> None:
        """预渲染高斯衰减投影：紧贴轮廓、向下略沉、向外自然散开。

        上一版 20 层"等 alpha"矩形叠加，合成强度随距离近似线性下降，
        于是整圈厚度一致、边缘发闷，看着像围了一圈暗雾。真实投影应该是
        「近处最浓 → 很快变淡 → 留一条很长的淡尾」的高斯形态。

        做法：先定目标曲线 T(d) = peak * exp(-d²/2σ²)，再逐层反推每层该
        贡献多少 alpha，使叠加后的合成曲线贴合 T(d)。层数加密到 48
        （每层不到 0.6px），消除等值线感；底部多留 3px 模拟光源在上方时
        阴影自然沉降，破除"四边一模一样"的围圈感。
        """
        m = SHADOW
        w, h = self.width(), self.height()
        if w <= m * 2 or h <= m * 2:
            return
        pm = QPixmap(w, h)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)

        peak = 78 if Theme.dark else 31  # 壳体边缘处的合成 alpha（0-255）
        sigma = m * 0.33                 # ~8.6px：8px 内降到 37%，16px 后几乎为 0
        dy = 3.0                         # 底部沉降量，避免四边等厚的"围圈"
        layers = 48
        grows = [m * (1.0 - i / (layers - 1)) for i in range(layers)]
        tint = QColor(6, 8, 14)
        composite = 0.0  # 当前已叠加出的不透明度，用来反推下一层的 alpha
        for k, grow in enumerate(grows):
            inner = grows[k + 1] if k + 1 < layers else 0.0
            mid = (grow + inner) / 2.0
            target = (peak / 255.0) * math.exp(-0.5 * (mid / sigma) ** 2)
            if target > composite:
                alpha = (target - composite) / (1.0 - composite)
                composite = target
            else:
                alpha = 0.0
            if alpha <= 0:
                continue
            tint.setAlpha(int(round(255 * alpha)))
            p.setBrush(tint)
            # 圆角半径随外扩同步加大，保持等距轮廓；底部额外高 dy 做沉降
            p.drawRoundedRect(
                QRectF(
                    m - grow,
                    m - grow,
                    w - 2 * m + 2 * grow,
                    h - 2 * m + 2 * grow + dy,
                ),
                14 + grow,
                14 + grow,
            )
        p.end()
        self._shadow_pm = pm

    def paintEvent(self, event) -> None:  # noqa: N802
        """透明窗口下 Qt 的 DropShadowEffect 会被边界裁掉，故自绘缓存投影。"""
        if not self._shadow_pm.isNull():
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.drawPixmap(0, 0, self._shadow_pm)
            painter.end()
