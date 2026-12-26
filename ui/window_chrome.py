"""窗口外壳组件：可拖动标题栏、导航按钮、卡片流式网格与全局热键/会话计时。

原本全部挤在 main_window.py 里（约 360 行）。这些类只依赖 Theme/widgets/
Catalog，不依赖主窗口的业务逻辑，因此抽到这里；main_window.py 继续再导出
同名符号，现有调用方和旧导入路径不受影响。
"""

from __future__ import annotations

import sys
import time
from typing import Dict, Optional, Tuple

import psutil
from PySide6.QtCore import (
    QAbstractNativeEventFilter,
    QObject,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QWidget,
)

from core.models import Catalog

from .theme import Theme, glyph_icon, icon_pixmap
from .widgets import FlowLayout, WindowButton, _MotionMixin, mix_color


def _motion_enabled() -> bool:
    """尊重系统的「显示动画」偏好；关掉时所有过渡直接落到终态。"""
    if sys.platform != "win32":
        return True
    try:
        import ctypes

        enabled = ctypes.c_int(1)
        SPI_GETCLIENTAREAANIMATION = 0x1042
        ok = ctypes.windll.user32.SystemParametersInfoW(
            SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(enabled), 0
        )
        return bool(enabled.value) if ok else True
    except Exception:
        return True


class ClickableLabel(QLabel):
    """可点击的页脚标签，用于隐藏入口。"""

    def __init__(self, text: str = "", parent: Optional[QWidget] = None):
        super().__init__(text, parent)
        self._callback = None

    def set_callback(self, callback) -> None:
        self._callback = callback

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._callback:
            self._callback()
        super().mousePressEvent(event)


class GlobalHotkeyFilter(QAbstractNativeEventFilter):
    """Windows 全局热键：处理 WM_HOTKEY 消息（RegisterHotKey 配套）。"""

    WM_HOTKEY = 0x0312

    def __init__(self, hotkey_id: int, callback):
        super().__init__()
        self.hotkey_id = hotkey_id
        self.callback = callback

    def nativeEventFilter(self, event_type, message):  # noqa: N802
        if event_type == b"windows_generic_MSG":
            try:
                import ctypes.wintypes

                msg = ctypes.wintypes.MSG.from_address(int(message))
                if msg.message == self.WM_HOTKEY and int(msg.wParam) == self.hotkey_id:
                    # 绝不在原生事件过滤器上下文里直接做 GUI 操作（show /
                    # activateWindow / setFocus / 写剪贴板）。那会与 Qt 自身的
                    # 事件循环处理交错，在 Windows 上可引发重入崩溃（闪退）。
                    # 投递到下一轮主线程事件循环执行，回调就在安全的栈上跑。
                    QTimer.singleShot(0, self._safe_callback)
                    return True, 0
            except Exception:
                pass
        return False, 0

    def _safe_callback(self) -> None:
        try:
            self.callback()
        except Exception:
            pass


class SessionTracker(QObject):
    """会话计时：轮询进程是否还活着，进程退出时把本次使用时长写进使用记录。

    工具箱启动的是独立进程，没法直接拿退出事件，所以用轻量轮询——
    每 8 秒一次、只碰自己启动的那几个 pid，开销可以忽略。
    """

    POLL_MS = 8000
    MAX_HOURS = 12.0

    def __init__(self, catalog: Catalog, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.catalog = catalog
        self._sessions: Dict[int, Tuple[str, float, float]] = {}
        self._timer = QTimer(self)
        self._timer.setInterval(self.POLL_MS)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

    def watch(self, tool_id: str, pid: int) -> None:
        if not pid:
            return
        try:
            created = psutil.Process(pid).create_time()
        except Exception:
            return
        self._sessions[int(pid)] = (tool_id, time.time(), created)

    @staticmethod
    def _alive(pid: int, created: float) -> bool:
        try:
            process = psutil.Process(pid)
            return process.is_running() and abs(process.create_time() - created) < 1.5
        except Exception:
            return False

    def _poll(self) -> None:
        now = time.time()
        for pid, (tool_id, start, created) in list(self._sessions.items()):
            elapsed = now - start
            if self._alive(pid, created) and elapsed < self.MAX_HOURS * 3600:
                continue
            self._sessions.pop(pid, None)
            self.catalog.record_session(tool_id, elapsed)

    def flush(self) -> None:
        """应用退出时，仍在运行的会话按「用到此刻」记账，不丢数据。"""
        now = time.time()
        for _pid, (tool_id, start, _created) in list(self._sessions.items()):
            self.catalog.record_session(tool_id, now - start)
        self._sessions.clear()


class NavButton(_MotionMixin, QFrame):
    """侧边栏固定导航项（硬件检测 / 使用记录）。"""

    def __init__(self, text: str, icon_name: str, callback, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.text = text
        self.icon_name = icon_name
        self.callback = callback
        self.selected = False
        self.hovered = False
        self._badge = False
        self._setup_motion()
        self.setFixedHeight(42)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_selected(self, selected: bool) -> None:
        if self.selected == selected:
            return
        self.selected = selected
        self._animate_selected(1.0 if selected else 0.0)

    def set_badge(self, visible: bool) -> None:
        """侧栏提醒只放一个小圆点；不改变文字、不弹窗。"""
        visible = bool(visible)
        if self._badge != visible:
            self._badge = visible
            self.update()

    def enterEvent(self, event) -> None:
        self.hovered = True
        self._animate_hover(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.hovered = False
        self._animate_hover(0.0)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.callback:
            self.callback()

    def paintEvent(self, event) -> None:
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        sel, hov = self._sel, self._hov
        rect = self.rect().adjusted(1, 0, -1, 0)
        if hov > 0.01 and sel < 0.99:
            hover_bg = QColor(p.surface)
            hover_bg.setAlpha(int(255 * hov * (1 - sel)))
            painter.setBrush(hover_bg)
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(rect, 10, 10)
        if sel > 0.01:
            pill = QColor(p.accent_soft)
            pill.setAlpha(int(255 * sel))
            painter.setBrush(pill)
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(rect, 10, 10)
            indicator = QRect(4, int(21 - 11 * sel), 3, int(22 * sel))
            painter.setBrush(QColor(p.accent))
            painter.drawRoundedRect(indicator, 1.5, 1.5)

        icon = glyph_icon(self.icon_name, 19, mix_color(QColor(p.icon_tint), QColor(p.accent), sel).name())
        painter.drawPixmap(15, 12, 19, 19, icon_pixmap(icon, 19))
        font = QFont()
        font.setPixelSize(Theme.px(13))
        font.setBold(sel > 0.5)
        painter.setFont(font)
        painter.setPen(mix_color(QColor(p.text), QColor(p.accent), sel))
        painter.drawText(45, 27, self.text)
        if self._badge:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(p.accent))
            painter.drawEllipse(QRectF(self.width() - 22.0, 17.0, 7.0, 7.0))
        painter.end()


class TitleBar(QWidget):
    """可拖动、可双击最大化的自定义标题栏。"""

    # 拖动位移 (dx, dy) / 松手：喝水页的水面据此产生跟手倾斜与惯性晃动
    dragMotion = Signal(float, float)
    dragStopped = Signal()

    def __init__(self, parent: "MainWindow"):
        super().__init__(parent)
        self.main_window = parent
        self.setFixedHeight(58)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._drag_position: Optional[QPoint] = None
        self._drag_last_pos: Optional[QPoint] = None
        self._drag_last_vel = QPointF(0.0, 0.0)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(22, 0, 16, 0)
        layout.setSpacing(8)

        # 左侧隐藏的天气小入口：配合小电脑屏幕的辅助功能，不占侧边栏正式导航位。
        # 一个低调的线性太阳图标，藏在标题栏最左端。
        self.weather_button = WindowButton("sun", "天气 · 当前与未来 7 天", self)
        self.weather_button.clicked.connect(self.main_window._show_weather)
        layout.addWidget(self.weather_button)

        # 喝水入口：紧跟天气 icon，风格一致的小圆按钮
        self.water_button = WindowButton("drop", "喝水管理 · 今日记录", self)
        self.water_button.clicked.connect(self.main_window._show_hydration)
        layout.addWidget(self.water_button)

        # 左侧留白：品牌区只在侧边栏出现，避免重复标识
        layout.addStretch()
        self.custom_badge = QLabel("自定义模式")
        custom_font = QFont()
        custom_font.setPixelSize(Theme.px(10))
        custom_font.setBold(True)
        self.custom_badge.setFont(custom_font)
        self.custom_badge.hide()
        layout.addWidget(self.custom_badge)

        self.settings_button = WindowButton("gear", "设置", self)
        self.settings_button.clicked.connect(self.main_window.open_app_settings)

        self.title_label = QLabel("", self)
        self.title_label.setAlignment(Qt.AlignCenter)
        title_font = QFont()
        title_font.setPixelSize(Theme.px(13))
        title_font.setBold(True)
        self.title_label.setFont(title_font)
        # 标题不放进布局流：由 resizeEvent 手动钉在整条标题栏的几何中心，
        # 否则会被右侧 6 个窗口按钮挤偏（左右 stretch 不对称）。
        layout.addStretch()

        # 右侧固定入口：设置 / 关于 常驻，不依赖自定义模式
        layout.addWidget(self.settings_button)
        self.about_button = WindowButton("info", "关于", self)
        self.about_button.clicked.connect(self.main_window.open_about)
        layout.addWidget(self.about_button)

        self.theme_button = WindowButton("moon", "切换浅色 / 深色外观", self)
        self.theme_button.clicked.connect(self.main_window.toggle_theme)
        layout.addWidget(self.theme_button)

        self.minimize_button = WindowButton("minus", "最小化", self)
        self.minimize_button.clicked.connect(self.main_window.showMinimized)
        layout.addWidget(self.minimize_button)

        self.maximize_button = WindowButton("square", "最大化 / 还原", self)
        self.maximize_button.clicked.connect(self.main_window.toggle_maximized)
        layout.addWidget(self.maximize_button)

        self.close_button = WindowButton("close", "关闭", self)
        self.close_button.clicked.connect(self.main_window.close)
        layout.addWidget(self.close_button)

        self.refresh()

    def resizeEvent(self, event) -> None:  # noqa: N802
        """让标题文字真正居中于整个标题栏宽度，而非「左右 stretch 之间」。

        布局流里左右 stretch 因右侧多出 6 个窗口按钮而不对称，标题会偏左。
        这里手动按标题自身宽度把它钉在整条标题栏的几何中心。
        """
        super().resizeEvent(event)
        self._center_title()

    def _center_title(self) -> None:
        # 标题占一个固定宽度的居中区域（文字在区域内 AlignCenter），
        # 这样 setText 改变文字内容时几何位置不动，仍稳稳钉在标题栏中心。
        label_w = int(self.width() * 0.6)
        label_h = self.height()
        x = int((self.width() - label_w) / 2)
        self.title_label.setGeometry(x, 0, label_w, label_h)

    def refresh(self) -> None:
        p = Theme.palette()
        self.title_label.setStyleSheet(f"color:{p.text_secondary}; background:transparent;")
        self.custom_badge.setStyleSheet(
            f"color:{p.custom_badge}; background:{p.accent_soft}; "
            "border-radius:9px; padding:3px 9px; margin-right:6px;"
        )
        self.theme_button.setIcon(
            glyph_icon("sun" if Theme.dark else "moon", 15, p.window_btn)
        )
        self.theme_button.setToolTip(f"切换主题（下一个：{Theme.next_label()}）")
        self.settings_button.refresh()
        self.about_button.refresh()
        self.minimize_button.refresh()
        self.maximize_button.refresh()
        self.close_button.refresh()
        self.update()

    def update_maximize_icon(self) -> None:
        p = Theme.palette()
        name = "restore" if self.main_window.isMaximized() else "square"
        self.maximize_button.symbol = name
        self.maximize_button.setIcon(glyph_icon(name, 15, p.window_btn))

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._drag_position = event.globalPosition().toPoint() - self.main_window.pos()
            self._drag_last_pos = self.main_window.pos()
            self._drag_last_vel = QPointF(0.0, 0.0)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_position is not None and event.buttons() & Qt.LeftButton:
            new_pos = event.globalPosition().toPoint() - self._drag_position
            self.main_window.move(new_pos)
            # 位移差→速度→加速度，传给水钟做惯性晃动。
            # 用 QPointF 保留小数，慢速拖动也能积累出足够的加速度。
            if self._drag_last_pos is not None:
                step = QPointF(new_pos - self._drag_last_pos)
                # 传位移而非加速度：鼠标事件的加速度噪声大、数值太小
                self.dragMotion.emit(step.x(), step.y())
                self._drag_last_vel = step
            self._drag_last_pos = new_pos
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_position is not None:
            self.dragStopped.emit()
        self._drag_position = None
        self._drag_last_pos = None
        self._drag_last_vel = QPointF(0.0, 0.0)
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.main_window.toggle_maximized()
        super().mouseDoubleClickEvent(event)


class CardGrid(QWidget):
    """承载流式卡片布局，并让高度随宽度自动变化。"""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.flow = FlowLayout(self, spacing=20, margin=4)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self.flow.heightForWidth(width)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.relayout()

    def relayout(self) -> None:
        needed = self.flow.heightForWidth(self.width())
        if needed > 0 and self.height() != needed:
            self.setFixedHeight(needed)


# 窗口四边留白 = 投影画布：左右各 26、顶 20、底 44（底部要容下 offset 6 + spread 20）
SHADOW_MARGINS = (26, 20, 26, 44)
