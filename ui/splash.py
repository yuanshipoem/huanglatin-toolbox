"""启动加载页：无边框卡片 + 投影，进度条由启动流程真实驱动。

时序纪律：
- 启动页显示后立刻 processEvents 画第一帧，用户不会看到空白闪屏；
- 进度分两段：一段"自检动画"爬到 0.90，等真正的初始化（MainWindow 构造）
  完成后再收到 finish() 冲到 1.0，稍作停留再淡出；
- 这样既不会加载很快时一闪而过（有最短展示时间），也不会加载很慢时
  卡在 90% 太久（自检阶段单独有上限）。

淡出用窗口透明度：Qt 的 setWindowOpacity 在无边框顶层窗口上可靠，
比自己画半透明遮罩省事，也不会和子控件的样式表打架。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from . import agent_art as art
from . import splash_art
from .theme import Theme, app_icon

SHADOW = 26  # 投影留白
MIN_SHOW = 0.65          # 最短展示时间（秒）
BOOT_ANIM = 0.90         # 自检动画爬到 0.92 的时长（秒）
FINISH_HOLD = 0.22       # 进度满后停留
FADE_OUT = 0.24          # 淡出时长
TICK_MS = 33             # ~30fps，够顺又不费电


class SplashScreen(QWidget):
    """启动页。show() 后由 main 调用 mark_ready() 告知初始化完成。"""

    finished = Signal()  # 淡出结束，main 可以 show 主窗了

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.SplashScreen
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFixedSize(splash_art.W + SHADOW * 2, splash_art.H + SHADOW * 2)
        self.setWindowTitle("黄拉丁工具箱 · 启动中")

        self._t0 = time.monotonic()
        self._ready = False
        self._ready_at: Optional[float] = None
        self._done = False
        self._prog = 0.0
        self._stage_prog = 0.0
        self._stage_text = ""
        self._fade_progress = 0.0
        self._logo = self._load_logo()
        self._shadow_cache: Optional[QPixmap] = None
        self._shadow_key: Optional[tuple] = None

        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)

        self._center_on_screen()

    @staticmethod
    def _load_logo() -> QPixmap:
        """启动页专用高清 logo（用户抠好的透明底图）；缺失时回退到主题图标。"""
        path = Path(__file__).resolve().parent.parent / "assets" / "logo_splash.png"
        logo = QPixmap(str(path))
        if not logo.isNull():
            return logo
        return app_icon(256)

    # ------------------------------------------------------------------
    # 对外
    # ------------------------------------------------------------------

    def mark_ready(self) -> None:
        """初始化完成：把进度从自检段推到 100%。可多次调用，只认第一次。"""
        if self._ready or self._done:
            return
        self._ready = True
        self._ready_at = time.monotonic()

    def finish_now(self) -> None:
        """立即收尾（用于出错兜底：绝不让启动页赖着不走）。"""
        self._ready = True
        self._ready_at = time.monotonic() - FINISH_HOLD - FADE_OUT - 0.02

    def advance(self, fraction: float, label: str = "") -> None:
        """真实构建阶段汇报：进度只增不减，文案显示当前在做的事。"""
        if self._done:
            return
        fraction = max(0.0, min(1.0, float(fraction)))
        self._stage_prog = max(self._stage_prog, min(0.92, fraction * 0.92))
        self._prog = max(self._prog, self._stage_prog)
        if label:
            self._stage_text = label
        self.update()

    # ------------------------------------------------------------------
    # 动画
    # ------------------------------------------------------------------

    def _tick(self) -> None:
        if self._done:
            return
        now = time.monotonic()
        elapsed = now - self._t0

        if self._ready and self._ready_at is not None:
            since_ready = now - self._ready_at
            # 自检段最多走到 0.90，就绪后再用 0.22s 冲满，留一点"收尾"的仪式感
            boot_prog = min(0.92, (elapsed / BOOT_ANIM) * 0.92)
            ready_prog = 0.92 + 0.08 * min(1.0, since_ready / 0.22)
            self._prog = max(self._prog, boot_prog, ready_prog)
            # 同时满足「就绪后停留够」与「总展示时间够」，避免秒开时一闪而过
            if since_ready >= FINISH_HOLD and elapsed >= MIN_SHOW:
                self._fade_progress = min(1.0, (since_ready - FINISH_HOLD) / FADE_OUT)
                self.setWindowOpacity(1.0 - self._fade_progress)
                if self._fade_progress >= 1.0:
                    self._finish()
        else:
            # 未就绪：缓慢爬到 0.92，之后原地呼吸，不伪造完成
            self._prog = max(self._stage_prog, min(0.92, (elapsed / BOOT_ANIM) * 0.92))

        self.update()

    def _finish(self) -> None:
        self._done = True
        self._timer.stop()
        self.hide()
        self.finished.emit()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._center_on_screen()
        self._timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def _center_on_screen(self) -> None:
        screen = None
        app_window = QApplication.activeWindow()
        if app_window is not None and app_window.screen() is not None:
            screen = app_window.screen()
        if screen is None:
            screen = QGuiApplication.screenAt(QCursor.pos())
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        if screen is not None:
            center = screen.geometry().center()
            self.move(center - self.rect().center())

    # ------------------------------------------------------------------
    # 绘制
    # ------------------------------------------------------------------

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.drawPixmap(0, 0, self._shadow())
        painter.save()
        painter.translate(SHADOW, SHADOW)
        splash_art.draw_splash(
            painter,
            self._logo,
            self._prog,
            time.monotonic() - self._t0,
            self._ready,
            stage=self._stage_text,
        )
        painter.restore()
        painter.end()

    def _shadow(self) -> QPixmap:
        key = (self.width(), self.height(), Theme.dark,
               round(self.devicePixelRatioF(), 2))
        if self._shadow_cache is not None and self._shadow_key == key:
            return self._shadow_cache
        ratio = self.devicePixelRatioF()
        pixmap = art.device_pixmap(self.width(), self.height(), ratio)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)
        card = QRectF(SHADOW, SHADOW, splash_art.W, splash_art.H)
        art.draw_soft_shadow(
            painter, card, 1.0, Theme.dark,
            spread=20.0, dy=8.0, radius=20.0, strength=0.95,
        )
        painter.end()
        self._shadow_cache = pixmap
        self._shadow_key = key
        return pixmap
