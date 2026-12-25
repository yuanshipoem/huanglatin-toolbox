"""场景页的短促、有边界的动效。

这里的动画只解释状态变化：卡片轻呼吸表示正在执行，报告条推进表示步骤完成。
动画对象都挂在对应控件上，控件隐藏或销毁时随之停下；系统关闭动画时不创建。
"""

from __future__ import annotations

import ctypes
import math
import sys
import time
from typing import Callable, Optional

from PySide6.QtCore import (
    QAbstractAnimation,
    QEvent,
    QEasingCurve,
    QObject,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QProgressBar,
    QSizePolicy,
    QWidget,
)

from .theme import Theme


def motion_enabled(widget: Optional[QWidget] = None) -> bool:
    """总开关：系统的客户端动画设置。"""
    if sys.platform != "win32":
        return True
    enabled = ctypes.c_int(1)
    try:
        ok = ctypes.windll.user32.SystemParametersInfoW(
            0x1042, 0, ctypes.byref(enabled), 0  # SPI_GETCLIENTAREAANIMATION
        )
    except Exception:
        return True
    return bool(ok) and bool(enabled.value)


def _visible_on_screen(widget: QWidget) -> bool:
    # 新加进可见布局的子控件要等下一轮 Show 事件才 isVisible()；
    # 只要所在窗口确实在前台可见且未最小化，就允许给这个新控件挂入场动画。
    window = widget.window()
    return bool(window.isVisible() and not window.isMinimized())


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


class _Reveal(QObject):
    """一次性的淡入；通过最大高度轻微展开，绝不留下定时器或半透明残影。"""

    def __init__(
        self,
        widget: QWidget,
        *,
        delay_ms: int,
        duration_ms: int,
        travel_px: int,
        collapse: bool,
    ) -> None:
        super().__init__(widget)
        self.widget = widget
        self.delay_ms = max(0, int(delay_ms))
        self.duration_ms = max(1, int(duration_ms))
        self.total_ms = self.delay_ms + self.duration_ms
        self.travel_px = max(0, int(travel_px))
        self.collapse = bool(collapse)
        self._finished = False
        self._original_min = widget.minimumHeight()
        self._original_max = widget.maximumHeight()
        self._target_height = 0
        self._start_height = 0
        self.effect = QGraphicsOpacityEffect(widget)
        self.effect.setOpacity(0.0)
        widget.setGraphicsEffect(self.effect)
        if self.collapse:
            widget.ensurePolished()
            hint = int(widget.sizeHint().height())
            actual = int(widget.height()) if widget.isVisible() else 0
            self._target_height = max(1, hint, actual)
            self._start_height = max(0, self._target_height - self.travel_px)
            widget.setMinimumHeight(0)
            widget.setMaximumHeight(self._start_height)
        self.anim = QVariantAnimation(self)
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(1.0)
        self.anim.setDuration(self.total_ms)
        self.anim.setEasingCurve(QEasingCurve.Type.Linear)
        self.anim.valueChanged.connect(self._tick)
        self.anim.finished.connect(self.finish)
        widget.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is self.widget and event.type() in (
            QEvent.Type.Hide,
            QEvent.Type.Close,
        ):
            self.finish()
        return False

    def start(self) -> None:
        self.anim.start()

    def _tick(self, raw) -> None:
        if self._finished:
            return
        raw_value = _clamp01(float(raw))
        delay_fraction = self.delay_ms / self.total_ms
        if raw_value <= delay_fraction:
            progress = 0.0
        else:
            progress = (raw_value - delay_fraction) / max(1e-9, 1.0 - delay_fraction)
        eased = 1.0 - (1.0 - progress) ** 3
        self.effect.setOpacity(eased)
        if self.collapse:
            height = self._start_height + (
                self._target_height - self._start_height
            ) * eased
            self.widget.setMaximumHeight(int(round(height)))

    def finish(self) -> None:
        if self._finished:
            return
        self._finished = True
        self.anim.stop()
        self.effect.setOpacity(1.0)
        self.widget.setGraphicsEffect(None)
        if self.collapse:
            self.widget.setMinimumHeight(self._original_min)
            self.widget.setMaximumHeight(self._original_max)
        if getattr(self.widget, "_scene_reveal", None) is self:
            self.widget._scene_reveal = None
        self.widget.removeEventFilter(self)
        self.anim.deleteLater()
        self.deleteLater()


def play_reveal(
    widget: Optional[QWidget],
    *,
    delay_ms: int = 0,
    duration_ms: int = 280,
    travel_px: int = 8,
    collapse: bool = True,
):
    if widget is None:
        return None
    settle_reveal(widget)
    if not motion_enabled(widget) or not _visible_on_screen(widget):
        return None
    animation = _Reveal(
        widget,
        delay_ms=delay_ms,
        duration_ms=duration_ms,
        travel_px=travel_px,
        collapse=collapse,
    )
    widget._scene_reveal = animation
    animation.start()
    return animation


def settle_reveal(widget: Optional[QWidget]) -> None:
    if widget is None:
        return
    animation = getattr(widget, "_scene_reveal", None)
    if animation is not None:
        animation.finish()


class RunningPulseDriver(QObject):
    """页面级单一定时器：只有运行中且可见的卡片/报告才需要它。"""

    def __init__(
        self,
        page: QWidget,
        *,
        interval_ms: int = 40,
        period_ms: int = 1800,
    ) -> None:
        super().__init__(page)
        self.page = page
        self.interval_ms = max(16, int(interval_ms))
        self.period_ms = max(400, int(period_ms))
        self._started_at = 0.0
        self._active = False
        self._tick_callback: Optional[Callable[[float, float], None]] = None
        self.timer = QTimer(self)
        self.timer.setInterval(self.interval_ms)
        self.timer.timeout.connect(self._tick)

    @property
    def is_active(self) -> bool:
        return self.timer.isActive()

    def connect_tick(self, callback: Callable[[float, float], None]) -> None:
        self._tick_callback = callback

    def set_active(self, active: bool) -> None:
        if active and not self.timer.isActive():
            if not motion_enabled(self.page) or not _visible_on_screen(self.page):
                return
            self._active = True
            self._started_at = time.monotonic()
            self.timer.start()
        elif not active and self.timer.isActive():
            self.timer.stop()
            self._active = False

    def _tick(self) -> None:
        if not self._active:
            return
        if not motion_enabled(self.page):
            if self._tick_callback is not None:
                self._tick_callback(0.5, 0.0)
            self.set_active(False)
            return
        if not _visible_on_screen(self.page):
            self.set_active(False)
            return
        phase = ((time.monotonic() - self._started_at) * 1000.0 % self.period_ms) / self.period_ms
        pulse = 0.5 - 0.5 * math.cos(2.0 * math.pi * phase)
        if self._tick_callback is not None:
            self._tick_callback(pulse, phase)


class SceneCard(QFrame):
    """场景卡：自绘悬停边与运行呼吸，整卡双击仍只作为快捷执行。"""

    doubleClicked = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._hover = 0.0
        self._pulse = 0.0
        self._running = False
        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setStartValue(0.0)
        self._hover_anim.setEndValue(1.0)
        self._hover_anim.setDuration(170)
        self._hover_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover_anim.valueChanged.connect(self._set_hover_value)
        self.setAttribute(Qt.WA_StyledBackground, True)

    @property
    def running(self) -> bool:
        return self._running

    @property
    def motion_active(self) -> bool:
        return self._running

    @property
    def pulse(self) -> float:
        return self._pulse

    @property
    def hover_progress(self) -> float:
        return self._hover

    def set_running(self, running: bool, *, animated: bool = False) -> None:
        running = bool(running)
        if not running:
            self._pulse = 0.0
        elif not animated or not motion_enabled(self):
            self._pulse = 0.5
        elif not self._running:
            self._pulse = 0.0
        self._running = running
        self.update()

    def set_pulse(self, value: float) -> None:
        if not self._running:
            return
        self._pulse = _clamp01(value)
        self.update()

    def _set_hover_value(self, value) -> None:
        self._hover = _clamp01(float(value))
        self.update()

    def _animate_hover(self, target: float) -> None:
        self._hover_anim.stop()
        if not motion_enabled(self) or not self.isVisible():
            self._hover = target
            self.update()
            return
        self._hover_anim.setStartValue(self._hover)
        self._hover_anim.setEndValue(target)
        self._hover_anim.start()

    def enterEvent(self, event) -> None:  # noqa: N802
        if self.isEnabled():
            self._animate_hover(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._animate_hover(0.0)
        super().leaveEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._hover_anim.stop()
        self._hover = 0.0
        self._pulse = 0.0
        super().hideEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if (
            event.button() == Qt.LeftButton
            and event.modifiers() == Qt.NoModifier
            and self.isEnabled()
        ):
            self.doubleClicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if self._hover <= 0.005 and not self._running:
            return
        palette = Theme.palette()
        accent = QColor(palette.accent)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.8, 0.8, -0.8, -0.8)
        radius = 12.5
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        painter.setPen(Qt.PenStyle.NoPen)
        wash = QColor(accent)
        wash_alpha = 0.0
        if self._hover > 0.005:
            wash_alpha += 6.0 * self._hover
        if self._running:
            wash_alpha += 5.0 + 8.0 * self._pulse
        if wash_alpha > 0.0:
            wash.setAlpha(int(round(wash_alpha)))
            painter.fillPath(path, wash)
        border = QColor(accent)
        hover_alpha = 185.0 * self._hover
        run_alpha = 120.0 + 105.0 * self._pulse if self._running else 0.0
        border.setAlpha(int(round(max(hover_alpha, run_alpha))))
        painter.setPen(QPen(border, 1.25))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)


class RunProgressBar(QProgressBar):
    """报告卡里的细进度条；填充推进，执行中在笔尖保留一点柔光。"""

    def __init__(
        self,
        fill: QColor,
        target: float,
        *,
        start: Optional[float] = None,
        running: bool = False,
        animate: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("runProgress")
        self.setTextVisible(False)
        self.setRange(0, 1000)
        self.setFixedHeight(6)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAccessibleName("场景执行进度")
        self._fill_color = QColor(fill)
        self._target = _clamp01(target)
        self._ratio = self._target if start is None else _clamp01(start)
        self._running = bool(running)
        self._phase = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(self._ratio)
        self._anim.setEndValue(self._target)
        self._anim.setDuration(360)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_animated)
        self.set_progress(self._ratio)
        if animate and motion_enabled(self) and abs(self._target - self._ratio) > 0.002:
            self._anim.start()
        else:
            self.set_progress(self._target)

    @property
    def ratio(self) -> float:
        return self._ratio

    @property
    def target(self) -> float:
        return self._target

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def pulse_phase(self) -> float:
        return self._phase

    @property
    def is_animating(self) -> bool:
        return self._anim.state() == QAbstractAnimation.State.Running

    def set_progress(self, value: float) -> None:
        self._ratio = _clamp01(value)
        super().setValue(int(round(self._ratio * 1000)))
        self.setAccessibleDescription(f"已完成 {int(round(self._ratio * 100))}%")
        self.update()

    def _on_animated(self, value) -> None:
        self.set_progress(float(value))

    def set_phase(self, phase: float) -> None:
        if not self._running:
            return
        self._phase = _clamp01(phase)
        self.update()

    def finish_motion(self) -> None:
        self._anim.stop()
        if abs(self._ratio - self._target) > 1e-9:
            self.set_progress(self._target)

    def hideEvent(self, event) -> None:  # noqa: N802
        self.finish_motion()
        super().hideEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        palette = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.0, 0.5, 0.0, -0.5)
        radius = rect.height() / 2.0
        surface_alt = QColor(palette.surface_alt)
        border = QColor(palette.border)
        track = QColor(
            int((surface_alt.red() + border.red()) * 0.5),
            int((surface_alt.green() + border.green()) * 0.5),
            int((surface_alt.blue() + border.blue()) * 0.5),
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track)
        painter.drawRoundedRect(rect, radius, radius)
        fill_width = rect.width() * self._ratio
        if fill_width <= 0.05:
            return
        fill_rect = QRectF(rect.left(), rect.top(), fill_width, rect.height())
        painter.setClipRect(fill_rect)
        fill = QColor(self._fill_color)
        fill.setAlpha(238)
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, radius, radius)
        if self._running:
            tip = rect.left() + fill_width
            sweep = QLinearGradient(tip - 18.0, 0.0, tip + 2.0, 0.0)
            sheen = QColor(self._fill_color.lighter(175))
            sheen.setAlpha(int(round(42.0 + 128.0 * self._pulse_for_sheen())))
            transparent = QColor(sheen)
            transparent.setAlpha(0)
            sweep.setColorAt(0.0, transparent)
            sweep.setColorAt(0.72, sheen)
            sweep.setColorAt(1.0, transparent)
            painter.setBrush(sweep)
            painter.drawRoundedRect(rect, radius, radius)

    def _pulse_for_sheen(self) -> float:
        return 0.5 - 0.5 * math.cos(2.0 * math.pi * self._phase)
