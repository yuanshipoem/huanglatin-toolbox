"""天气页：当前天气大卡 + 未来 7 天 + 逐小时温度，配合屏幕右上角的像素角标。

设计原则（延续硬件页 / 活动页的排版语言）：
- 页头（标题 + 城市 + 刷新）→ 当前大卡 → 7 天预报 → 逐小时温度
- 当前大卡用自绘的像素大图标，和悬浮球小电脑里的像素角标同源
- 7 天用「周几 + 像素图标 + 高低温」的胶囊行；逐小时用温度柱状图
- 数据由 core.weather 异步取（QThread），失败时用本地缓存兜底
"""

from __future__ import annotations

import time
from typing import List, Optional, Tuple

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPointF,
    QRectF,
    QThread,
    QTimer,
    Qt,
    Signal,
    QVariantAnimation,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QTransform,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.weather import DailyForecast, WeatherReport, WeatherService
from core.fishing import evaluate

from .theme import app_font, Theme, glyph_icon, icon_pixmap
from . import weather_art as wa
from .fishing_panel import PANEL_H as FISHING_H, FishingPanel

# 7 天卡片尺寸：day_scroll 的最小高度据此设定，避免面板被外层布局压缩变窄
DAY_CARD_W = 118
DAY_CARD_H = 196
DAY_CARD_PAD = 10  # day_layout 上下 margin(4+4) + 边框余量


def _font(size: int, bold: bool = False) -> QFont:
    return app_font(size, bold)


def _motion_enabled() -> bool:
    """尊重系统「显示动画」偏好；关掉时所有动画直接落到终态。"""
    import sys

    if sys.platform != "win32":
        return True
    try:
        import ctypes

        enabled = ctypes.c_int(1)
        ok = ctypes.windll.user32.SystemParametersInfoW(
            0x1042, 0, ctypes.byref(enabled), 0
        )  # SPI_GETCLIENTAREAANIMATION
        return bool(enabled.value) if ok else True
    except Exception:
        return True


def _with_alpha(color: str, alpha: int) -> QColor:
    c = QColor(color)
    c.setAlpha(alpha)
    return c


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _parse_coords(text: str) -> Optional[Tuple[float, float]]:
    """识别「纬度,经度」精确坐标输入，如 39.687,115.997。

    支持中英文逗号与常见分隔符；纬度范围 -90~90，经度 -180~180。
    不是坐标格式时返回 None，交由城市名流程处理。
    """
    raw = (text or "").strip()
    if "," not in raw and "，" not in raw:
        return None
    parts = raw.replace("，", ",").replace(" ", "").split(",")
    if len(parts) != 2:
        return None
    try:
        lat, lon = float(parts[0]), float(parts[1])
    except ValueError:
        return None
    if -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
        return lat, lon
    return None



class WeatherWorker(QThread):
    """后台取天气：联网慢，别卡界面。"""

    done = Signal(object)      # WeatherReport 或 None
    error = Signal(str)        # 失败提示（无缓存可兜底时）

    def __init__(
        self,
        service: WeatherService,
        city: str,
        parent=None,
        coords: Optional[Tuple[float, float]] = None,
    ):
        super().__init__(parent)
        self._service = service
        self._city = city
        self._coords = coords

    def run(self) -> None:  # pragma: no cover - 依赖网络
        try:
            if self._coords is not None:
                report = self._service.fetch_at(*self._coords, self._city)
            else:
                report = self._service.fetch(self._city)
            self.done.emit(report)
        except ValueError as exc:
            self.error.emit(str(exc))
        except Exception as exc:  # 保证界面一定能收到信号
            self.error.emit(f"天气获取失败：{exc}")


class CurrentCard(QWidget):
    """当前天气大卡：情景舞台 + 温度锚点 + 三仪表 + 今日温度区间条。

    动画纪律：
    - 环境动画（雨/雪/日轮/云）由外部 QTimer 推进 `phase`，仅在页面可见时更新；
    - 入场动画（温度滚动 / 仪表依次点亮 / 游标滑入）由内部 QVariantAnimation 驱动，
      一次加载播一遍；系统关闭「显示动画」时全部直接落到终态。
    """

    stage_tapped = Signal()   # 彩蛋入口：连点天气图标 3 次唤出钓鱼指数

    def __init__(self, parent=None):
        super().__init__(parent)
        self.report: Optional[WeatherReport] = None
        self._stage_rect = QRectF(20, 22, 148, 148)   # 情景舞台命中区，随绘制更新
        self.setMinimumHeight(236)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAttribute(Qt.WA_Hover, True)

        self._phase = 0.0          # 环境动画相位（外部推进）
        self._reveal = 1.0         # 入场进度 0→1
        self._hover_p = 0.0        # hover 抬升 0→1
        self._temp_display = 0.0   # 当前显示的温度（滚动值）
        self._temp_target = 0.0

        ease = QEasingCurve.OutCubic

        self._reveal_anim = QVariantAnimation(self)
        self._reveal_anim.setDuration(680)
        self._reveal_anim.setEasingCurve(ease)
        self._reveal_anim.valueChanged.connect(self._on_reveal)

        self._temp_anim = QVariantAnimation(self)
        self._temp_anim.setDuration(520)
        self._temp_anim.setEasingCurve(ease)
        self._temp_anim.valueChanged.connect(self._on_temp)

        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setDuration(170)
        self._hover_anim.setEasingCurve(ease)
        self._hover_anim.valueChanged.connect(self._on_hover)

    # ---- 动画槽 ----
    def _on_reveal(self, value) -> None:
        self._reveal = float(value)
        self.update()

    def _on_temp(self, value) -> None:
        self._temp_display = float(value)
        self.update()

    def _on_hover(self, value) -> None:
        self._hover_p = float(value)
        self.update()

    # ---- 外部驱动 ----
    def set_phase(self, t: float) -> None:
        """推进天气情景动画的相位。"""
        self._phase = t
        self.update()

    def set_report(self, report: Optional[WeatherReport], animate: bool = False) -> None:
        old = self.report
        self.report = report
        self._temp_target = (
            report.current.temperature if report is not None and report.current else 0.0
        )
        if animate and _motion_enabled():
            # 温度从旧值滚到新值，其余元素随 reveal 依次登场
            self._temp_display = (
                old.current.temperature
                if old is not None and old.current
                else self._temp_target - 8.0
            )
            self._temp_anim.stop()
            self._temp_anim.setStartValue(self._temp_display)
            self._temp_anim.setEndValue(self._temp_target)
            self._temp_anim.start()
            self._reveal = 0.0
            self._reveal_anim.stop()
            self._reveal_anim.setStartValue(0.0)
            self._reveal_anim.setEndValue(1.0)
            self._reveal_anim.start()
        else:
            self._temp_anim.stop()
            self._reveal_anim.stop()
            self._temp_display = self._temp_target
            self._reveal = 1.0
        self.update()

    def enterEvent(self, event) -> None:  # noqa: N802
        if _motion_enabled():
            self._hover_anim.stop()
            self._hover_anim.setStartValue(self._hover_p)
            self._hover_anim.setEndValue(1.0)
            self._hover_anim.start()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if _motion_enabled():
            self._hover_anim.stop()
            self._hover_anim.setStartValue(self._hover_p)
            self._hover_anim.setEndValue(0.0)
            self._hover_anim.start()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        # 卡片底：hover 时边框染上强调色，营造"被托起"的反馈
        body = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        border = QColor(p.accent if self._hover_p > 0.02 else p.border)
        border.setAlpha(int(120 + 100 * self._hover_p) if self._hover_p > 0.02 else 255)
        painter.setPen(QPen(border, 1))
        painter.setBrush(QColor(p.surface))
        painter.drawRoundedRect(body, 14, 14)

        report = self.report
        if report is None or report.current is None:
            painter.setFont(_font(14))
            painter.setPen(QColor(p.text_tertiary))
            painter.drawText(self.rect(), Qt.AlignCenter, "正在获取天气…")
            painter.end()
            return

        current = report.current
        reveal = self._reveal
        t = self._phase

        # ---- 左侧情景舞台：像素图标 + 环境动画 ----
        stage = QRectF(20, 22, 148, 148)
        self._stage_rect = stage
        painter.setPen(Qt.NoPen)
        painter.setBrush(_with_alpha(p.surface_alt, 255))
        painter.drawRoundedRect(stage, 12, 12)

        icon_side = 78.0
        icon_rect = QRectF(
            stage.center().x() - icon_side / 2,
            stage.center().y() - icon_side / 2 - 4,
            icon_side,
            icon_side,
        )
        # 图标本身跟随主题色；动画层叠加在图标区域，颜色也走主题色
        wa.draw_weather_icon(painter, current.icon, icon_rect)
        anim_zone = icon_rect.adjusted(-6, -6, 6, 6)
        if current.icon in ("rain", "drizzle", "storm"):
            wa._draw_rain_animation(painter, anim_zone, t, color=p.accent)
        elif current.icon == "snow":
            wa._draw_snow_animation(painter, anim_zone, t, color=p.text_secondary)
        elif current.icon in ("sun", "moon"):
            wa._draw_sun_rays(painter, anim_zone, t, color=p.accent)
        elif current.icon in ("cloud", "partly", "moon-partly", "fog"):
            wa._draw_cloud_drift(painter, anim_zone, t, color=p.text_secondary)

        # 舞台下方：天气问候语（复用现成文案）
        painter.setFont(_font(11))
        painter.setPen(QColor(p.text_secondary))
        painter.drawText(
            QRectF(20, 174, 148, 18), Qt.AlignCenter, wa._weather_mood(current.icon)
        )

        # ---- 右侧：温度锚点（淡入 + 轻微上浮）----
        rx = 188.0
        temp_rise = (1.0 - reveal) * 10.0
        temp_font = _font(58, True)
        painter.setFont(temp_font)
        painter.setPen(_with_alpha(p.text, int(255 * min(1.0, reveal * 1.4))))
        temp_text = f"{self._temp_display:.0f}"
        temp_rect = QRectF(rx, 30 + temp_rise, 150, 74)
        painter.drawText(temp_rect, Qt.AlignLeft | Qt.AlignVCenter, temp_text)
        # 度号：单独小字，贴着数字右上
        tw = QFontMetrics(temp_font).horizontalAdvance(temp_text)
        painter.setFont(_font(26, True))
        painter.setPen(_with_alpha(p.text_secondary, int(255 * min(1.0, reveal * 1.4))))
        painter.drawText(
            QRectF(rx + tw - 4, 34 + temp_rise, 30, 30), Qt.AlignLeft | Qt.AlignTop, "°"
        )

        # 天气描述
        painter.setFont(_font(15, True))
        painter.setPen(_with_alpha(p.text, int(255 * min(1.0, reveal * 1.4))))
        painter.drawText(
            QRectF(rx, 100, self.width() - rx - 20, 24),
            Qt.AlignLeft | Qt.AlignVCenter,
            current.text or "—",
        )

        # ---- 三仪表：依次点亮 ----
        gap = 8.0
        box_w = max(56.0, (self.width() - rx - 20 - gap * 2) / 3.0)
        box_y, box_h = 132.0, 52.0
        metrics = [
            ("体感", f"{current.apparent:.0f}°", wa._feel_tip(current.apparent)),
            ("湿度", f"{current.humidity:.0f}%", wa._humidity_desc(current.humidity)),
            ("风力", f"{current.wind_speed:.0f}", wa._wind_level(current.wind_speed)),
        ]
        for i, (label, value, note) in enumerate(metrics):
            local = max(0.0, min(1.0, (reveal - 0.18 - i * 0.11) / 0.34))
            bx = rx + i * (box_w + gap)
            box = QRectF(bx, box_y, box_w, box_h)
            painter.setPen(Qt.NoPen)
            painter.setBrush(_with_alpha(p.surface_alt, int(230 * local)))
            painter.drawRoundedRect(box, 9, 9)
            # 标签（弱化）
            painter.setFont(_font(10))
            painter.setPen(_with_alpha(p.text_tertiary, int(255 * local)))
            painter.drawText(
                QRectF(bx + 8, box_y + 5, box_w - 16, 14), Qt.AlignLeft | Qt.AlignVCenter, label
            )
            # 数值（强化）
            painter.setFont(_font(15, True))
            painter.setPen(_with_alpha(p.text, int(255 * local)))
            painter.drawText(
                QRectF(bx + 8, box_y + 19, box_w - 16, 20), Qt.AlignLeft | Qt.AlignVCenter, value
            )
            # 注记（口语化）
            painter.setFont(_font(9))
            painter.setPen(_with_alpha(p.accent if p.accent else p.text_secondary, int(220 * local)))
            painter.drawText(
                QRectF(bx + 8, box_y + 37, box_w - 16, 12), Qt.AlignLeft | Qt.AlignVCenter, note
            )

        # ---- 今日温度区间条：游标滑到"现在" ----
        daily = report.daily or []
        if daily:
            lo = daily[0].temp_min
            hi = daily[0].temp_max
            span = max(1.0, hi - lo)
            frac = max(0.0, min(1.0, (current.temperature - lo) / span))
            bar = QRectF(20, 212, self.width() - 40, 6)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(p.separator))
            painter.drawRoundedRect(bar, 3, 3)
            # 渐变填充（冷→暖，颜色取主题强调色与次色的组合）
            grad = QLinearGradient(bar.left(), 0, bar.right(), 0)
            grad.setColorAt(0.0, _with_alpha(p.text_secondary, 210))
            grad.setColorAt(1.0, _with_alpha(p.accent, 230))
            fill = QRectF(bar.left(), bar.top(), bar.width() * frac * reveal, bar.height())
            painter.setBrush(grad)
            painter.drawRoundedRect(fill, 3, 3)
            # 游标：一个随入场滑入的小圆点 + 当前温度标签
            cx = bar.left() + bar.width() * frac * reveal
            cy = bar.center().y()
            painter.setBrush(QColor(p.accent))
            painter.drawEllipse(QPointF(cx, cy), 5.5, 5.5)
            painter.setBrush(QColor(p.surface))
            painter.drawEllipse(QPointF(cx, cy), 2.2, 2.2)
            painter.setFont(_font(10))
            painter.setPen(QColor(p.text_tertiary))
            painter.drawText(
                QRectF(20, 198, 120, 14), Qt.AlignLeft | Qt.AlignVCenter, f"今日 {lo:.0f}° ~ {hi:.0f}°"
            )
        painter.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        # 彩蛋入口：点情景舞台（天气图标那一块）就上报一次，由天气页数到 3
        if event.button() == Qt.LeftButton and self._stage_rect.contains(event.position()):
            self.stage_tapped.emit()
        super().mousePressEvent(event)


class DragScrollArea(QScrollArea):
    """横向拖拽滚动区：不要滚动条，按住左键左右拽动，松手带轻微惯性。

    术语上这是「拨」，不是「滑条」：手指压住内容拖动，内容跟着走，
    松手后按最后的拖动速度再滑一段并缓停——和苹果原生列表的手感一致。

    与子控件点击的兼容：这里只负责移动视口，从不消费事件；
    子控件（DayCard）自己比较按下与松开的位移，超过阈值就不算点击。

    防闪烁三道保险（缺一个都会在拖动时闪）：
    1. viewport 关掉 autoFillBackground —— 否则每滚一像素，新露出的窄条会先被
       palette 底色（浅色主题下是纯白）填一遍再让子控件重绘，肉眼就是白闪。
    2. 内容宿主画不透明底色 —— 透明背景在滚动重绘时会露出下层，形成闪动。
    3. 拖动/惯性期间冻结卡片 hover 抬升 —— 内容从静止指针下掠过会连续触发
       enter/leave，一堆 160ms 动画同时跑，表现为抖动。
    """

    DRAG_THRESHOLD = 4.0     # 位移小于此值仍算「点」，不算「拖」
    VELOCITY_EPS = 0.05     # 松手速度低于此值(px/ms)不再惯性滑行
    GLIDE_FACTOR = 220.0    # 惯性滑行距离 ≈ 速度 × 该系数(ms)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.NoFrame)
        self.setStyleSheet("QScrollArea { background: transparent; }")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        # 保险 1：新露出的区域由内容宿主自己画，viewport 不要抢着填底色
        self.viewport().setAutoFillBackground(False)

        self._pressed = False
        self._dragging = False
        self._press_x = 0.0
        self._press_value = 0
        self._last_x = 0.0
        self._last_t = 0.0
        self._velocity = 0.0
        self._apply_cursor(Qt.OpenHandCursor)

        self._inertia = QVariantAnimation(self)
        self._inertia.setDuration(520)
        self._inertia.setEasingCurve(QEasingCurve.OutCubic)
        self._inertia.valueChanged.connect(self._on_inertia)

    # -- 光标：整条内容区都用开手/握手，明确「这里能拨」 --------------
    def _apply_cursor(self, shape) -> None:
        self.viewport().setCursor(shape)
        host = self.widget()
        if host is not None:
            host.setCursor(shape)
            for child in host.findChildren(QWidget):
                child.setCursor(shape)

    def _watch(self, widget: QWidget) -> None:
        """让子控件把按下/移动/松开都交给这里，同时保留它自己的点击逻辑。"""
        widget.installEventFilter(self)
        widget._drag_strip = self  # type: ignore[attr-defined]

    def pointer_busy(self) -> bool:
        """正被按住/拖动/惯性滑行——此时子控件的 hover 应保持安静。"""
        return self._pressed or self._dragging or self._inertia.state() == QVariantAnimation.Running

    def _freeze_hover(self) -> None:
        """拖动开始时把卡片压回稳定态：取消抬升、补满不透明度。

        入场动画若被打断，卡片会停在半透明状态；半透明卡片在滚动重绘时
        会与底下混色，看起来就是闪。所以这里直接落到终态。
        """
        host = self.widget()
        if host is None:
            return
        for child in host.findChildren(QWidget):
            for name in ("reset_hover", "settle_appear"):
                fn = getattr(child, name, None)
                if callable(fn):
                    fn()

    # -- 拖拽核心 ------------------------------------------------------
    # 一律用「屏幕全局坐标」算位移。若用 event.position()（相对被拖控件的局部
    # 坐标），被拖的卡片本身正在移动，同一个鼠标点算出的局部 x 会随滚动一起变，
    # 位移量被反复修正 → 内容来回打摆，肉眼就是抽搐。
    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        kind = event.type()
        if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            self._begin_drag(event.globalPosition().x())
        elif kind == QEvent.MouseMove and self._pressed:
            self._update_drag(event.globalPosition().x())
        elif kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            self._end_drag()
        return False  # 始终放行，子控件自己要处理点击

    def _begin_drag(self, x: float) -> None:
        self._inertia.stop()
        self._pressed = True
        self._dragging = False
        self._press_x = x
        self._press_value = self.horizontalScrollBar().value()
        self._last_x = x
        self._last_t = time.monotonic()
        self._velocity = 0.0
        self._freeze_hover()

    def _update_drag(self, x: float) -> None:
        dx = x - self._press_x
        if not self._dragging and abs(dx) > self.DRAG_THRESHOLD:
            self._dragging = True
            self._apply_cursor(Qt.ClosedHandCursor)
            self._freeze_hover()
        if not self._dragging:
            return

        bar = self.horizontalScrollBar()
        target = self._press_value - dx      # 向右拨 → 露出左边的日子
        bar.setValue(int(target))

        now = time.monotonic()
        dt = max(0.001, now - self._last_t)
        self._velocity = -(x - self._last_x) / dt   # 内容移动速度(px/ms)
        self._last_x = x
        self._last_t = now

    def _end_drag(self) -> None:
        was_dragging = self._dragging
        self._pressed = False
        self._dragging = False
        if was_dragging:
            self._apply_cursor(Qt.OpenHandCursor)
            bar = self.horizontalScrollBar()
            if abs(self._velocity) > self.VELOCITY_EPS:
                glide = self._velocity * self.GLIDE_FACTOR
                target = max(bar.minimum(), min(bar.maximum(), bar.value() + glide))
                self._inertia.stop()
                self._inertia.setStartValue(float(bar.value()))
                self._inertia.setEndValue(float(target))
                self._inertia.start()

    def _on_inertia(self, value) -> None:
        self.horizontalScrollBar().setValue(int(float(value)))

    def wheelEvent(self, event) -> None:  # noqa: N802
        # 竖向滚轮放行给外层页面，别在窄条里抢走页面的滚动
        event.ignore()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._begin_drag(event.globalPosition().x())
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._pressed:
            self._update_drag(event.globalPosition().x())
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._end_drag()
        super().mouseReleaseEvent(event)


class DayCard(QWidget):
    """详实预报卡：周几/日期 + 像素图标 + 天气 + 温度区间条 + 降水/风/UV。

    点击卡片发出 clicked(index)，由天气页展开当日详情。
    """

    clicked = Signal(int)

    def __init__(self, index: int = 0, parent=None):
        super().__init__(parent)
        self.index = index
        self.day: Optional[DailyForecast] = None
        self.scale_lo = 0.0
        self.scale_hi = 1.0
        self.highlight = False
        self.selected = False
        self._hover_p = 0.0
        self._appear = 1.0
        self._press_pos = None
        self.setFixedSize(DAY_CARD_W, DAY_CARD_H)
        self.setAttribute(Qt.WA_Hover, True)
        self.setCursor(Qt.OpenHandCursor)
        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setDuration(160)
        self._hover_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._hover_anim.valueChanged.connect(self._on_hover)

    def _on_hover(self, value) -> None:
        self._hover_p = float(value)
        self.update()

    def set_appear(self, value: float) -> None:
        self._appear = float(value)
        self.update()

    def clear(self) -> None:
        self.day = None
        self.selected = False
        self.update()

    def set_data(
        self,
        day: Optional[DailyForecast],
        scale_lo: float = 0.0,
        scale_hi: float = 1.0,
        highlight: bool = False,
        selected: bool = False,
    ) -> None:
        self.day = day
        self.scale_lo = scale_lo
        self.scale_hi = scale_hi
        self.highlight = highlight
        self.selected = selected
        self.update()

    def set_selected(self, value: bool) -> None:
        self.selected = bool(value)
        self.update()

    def reset_hover(self) -> None:
        """立即取消 hover 抬升（拖动时内容从指针下掠过，不该一直抬着）。"""
        self._hover_anim.stop()
        if self._hover_p != 0.0:
            self._hover_p = 0.0
            self.update()

    def settle_appear(self) -> None:
        """把入场淡入直接落到不透明终态，避免半透明卡片在滚动时混色发闪。"""
        if self._appear != 1.0:
            self._appear = 1.0
            self.update()

    def _hover_blocked(self) -> bool:
        """拖动/惯性期间冻结 hover，避免多张卡同时抬升导致抖动。"""
        strip = getattr(self, "_drag_strip", None)
        return bool(strip is not None and strip.pointer_busy())

    def enterEvent(self, event) -> None:  # noqa: N802
        if _motion_enabled() and not self._hover_blocked():
            self._hover_anim.stop()
            self._hover_anim.setStartValue(self._hover_p)
            self._hover_anim.setEndValue(1.0)
            self._hover_anim.start()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hover_blocked():
            self.reset_hover()
        elif _motion_enabled():
            self._hover_anim.stop()
            self._hover_anim.setStartValue(self._hover_p)
            self._hover_anim.setEndValue(0.0)
            self._hover_anim.start()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        # 只记下按下位置（全局坐标）：是否算「点击」留到松开时判断，
        # 这样按住拖动（面板横移）不会误触发当日详情。
        # 必须用全局坐标——拖动时卡片自己跟着移动，局部坐标几乎不变，
        # 会把「拖了 100px」误判成「点了一下」。
        if event.button() == Qt.LeftButton:
            self._press_pos = event.globalPosition()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self._press_pos is not None:
            moved = (event.globalPosition() - self._press_pos).manhattanLength()
            if moved <= DragScrollArea.DRAG_THRESHOLD:
                self.clicked.emit(self.index)
        self._press_pos = None
        super().mouseReleaseEvent(event)

    def _norm(self, temp: float) -> float:
        span = max(0.001, self.scale_hi - self.scale_lo)
        return max(0.0, min(1.0, (temp - self.scale_lo) / span))

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        w = self.width()
        h = self.height()
        lift = self._hover_p * 3.0
        painter.translate(0, -lift)
        painter.setOpacity(self._appear)
        body = QRectF(0.5, 0.5 + lift, w - 1, h - 1)

        # 卡片底：选中态用加粗强调描边；今天/明天用强调底；hover 描边渐染
        if self.selected:
            painter.setPen(QPen(QColor(p.accent), 2))
            accent_bg = QColor(p.accent)
            accent_bg.setAlpha(30)
            painter.setBrush(accent_bg)
        elif self.highlight:
            accent_bg = QColor(p.accent)
            accent_bg.setAlpha(22)
            painter.setPen(QPen(QColor(p.accent), 1))
            painter.setBrush(accent_bg)
        else:
            edge = QColor(p.accent if self._hover_p > 0.02 else p.border)
            edge.setAlpha(int(120 + 90 * self._hover_p) if self._hover_p > 0.02 else 255)
            painter.setPen(QPen(edge, 1))
            painter.setBrush(QColor(p.surface))
        painter.drawRoundedRect(body, 12, 12)

        day = self.day
        if day is None:
            painter.end()
            return

        # 顶部：周几（左，粗）+ 日期（右，次级）
        painter.setFont(_font(12, True))
        painter.setPen(QColor(p.accent if (self.highlight or self.selected) else p.text))
        painter.drawText(QRectF(10, 9, w - 50, 18), Qt.AlignLeft | Qt.AlignVCenter, day.weekday)
        painter.setFont(_font(10))
        painter.setPen(QColor(p.text_tertiary))
        painter.drawText(QRectF(w - 42, 9, 32, 18), Qt.AlignRight | Qt.AlignVCenter, day.date_label)

        # 像素图标（居中）
        icon_side = 38.0
        wa.draw_weather_icon(painter, day.icon, QRectF((w - icon_side) / 2, 30, icon_side, icon_side))

        # 天气描述（图标下方）
        painter.setFont(_font(10))
        painter.setPen(QColor(p.text_secondary))
        painter.drawText(QRectF(4, 70, w - 8, 15), Qt.AlignCenter, day.text)

        # 温度大字：高温（左，粗）+ 低温（右，次级）
        painter.setFont(_font(16, True))
        painter.setPen(QColor(p.text))
        painter.drawText(QRectF(10, 88, w / 2 - 10, 22), Qt.AlignLeft | Qt.AlignVCenter, f"{day.temp_max:.0f}°")
        painter.setFont(_font(12))
        painter.setPen(QColor(p.text_tertiary))
        painter.drawText(QRectF(w / 2, 89, w / 2 - 10, 20), Qt.AlignRight | Qt.AlignVCenter, f"{day.temp_min:.0f}°")

        # 温度区间条：冷蓝 → 暖橙渐变，两端对应全局温标，游标标当日均值
        bar_x, bar_y, bar_w, bar_h = 10.0, 116.0, float(w - 20), 5.0
        painter.setPen(Qt.NoPen)
        painter.setBrush(_with_alpha(p.separator, 110))
        painter.drawRoundedRect(QRectF(bar_x, bar_y, bar_w, bar_h), bar_h / 2, bar_h / 2)
        x1 = bar_x + bar_w * self._norm(day.temp_min)
        x2 = bar_x + bar_w * self._norm(day.temp_max)
        grad = QLinearGradient(bar_x, 0, bar_x + bar_w, 0)
        grad.setColorAt(0.0, QColor("#5B9BD5"))
        grad.setColorAt(1.0, QColor(p.accent))
        painter.setBrush(grad)
        painter.drawRoundedRect(QRectF(x1, bar_y, max(3.0, x2 - x1), bar_h), bar_h / 2, bar_h / 2)
        mid_x = bar_x + bar_w * self._norm((day.temp_max + day.temp_min) / 2.0)
        painter.setBrush(QColor(p.text))
        painter.drawEllipse(QPointF(mid_x, bar_y + bar_h / 2), 3.0, 3.0)

        # 底部三行：降水概率（高则高亮）/ 最大风速 / 紫外线
        wet = day.precip_prob >= 50
        dot_r = 2.5
        painter.setBrush(QColor("#5B9BD5" if wet else p.text_tertiary))
        painter.drawEllipse(QPointF(14, 137), dot_r, dot_r)
        painter.setFont(_font(10, wet))
        painter.setPen(QColor("#4A86C8" if wet else p.text_secondary))
        painter.drawText(QRectF(23, 128, w - 30, 18), Qt.AlignLeft | Qt.AlignVCenter,
                         f"降水 {day.precip_prob:.0f}%")

        painter.setBrush(QColor(p.text_tertiary))
        painter.drawEllipse(QPointF(14, 155), dot_r, dot_r)
        painter.setFont(_font(10))
        painter.setPen(QColor(p.text_secondary))
        painter.drawText(QRectF(23, 146, w - 30, 18), Qt.AlignLeft | Qt.AlignVCenter,
                         f"风速 {day.wind_max:.0f} km/h")

        uv = day.uv_index
        uv_desc = "强" if uv >= 8 else ("中等" if uv >= 3 else "弱")
        uv_color = "#D98A3D" if uv >= 6 else p.text_secondary
        painter.setBrush(QColor(uv_color))
        painter.drawEllipse(QPointF(14, 173), dot_r, dot_r)
        painter.setFont(_font(10))
        painter.setPen(QColor(uv_color))
        painter.drawText(QRectF(23, 164, w - 30, 18), Qt.AlignLeft | Qt.AlignVCenter,
                         f"UV {uv:.1f} · {uv_desc}")
        painter.end()


class DayDetailPanel(QWidget):
    """点选某天后在 7 天面板内展开的当日详情条，带淡入 + 上浮。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.day: Optional[DailyForecast] = None
        self._progress = 0.0
        self.setFixedHeight(72)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_day(self, day: Optional[DailyForecast]) -> None:
        self.day = day
        self.update()

    def set_progress(self, value: float) -> None:
        self._progress = max(0.0, min(1.0, float(value)))
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._progress <= 0.001 or self.day is None:
            return
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setOpacity(self._progress)
        painter.translate(0, (1.0 - self._progress) * 8.0)

        w = self.width()
        body = QRectF(0.5, 0.5, w - 1, self.height() - 1)
        tint = QColor(p.accent)
        tint.setAlpha(14)
        painter.setPen(QPen(QColor(p.border), 1))
        painter.setBrush(tint)
        painter.drawRoundedRect(body, 10, 10)

        day = self.day
        # 标题行
        painter.setFont(_font(12, True))
        painter.setPen(QColor(p.accent))
        painter.drawText(QRectF(14, 8, w - 28, 18), Qt.AlignLeft | Qt.AlignVCenter,
                         f"{day.date_label} · {day.weekday} · {day.text}")
        painter.setFont(_font(10))
        painter.setPen(QColor(p.text_tertiary))
        span = f"温差 {day.temp_span:.1f}°"
        painter.drawText(QRectF(14, 8, w - 28, 18), Qt.AlignRight | Qt.AlignVCenter, span)

        # 详情指标：日出 / 日落 / 降水量 / 最大风 / UV
        metrics = [
            ("日出", day.sunrise_label),
            ("日落", day.sunset_label),
            ("降水量", f"{day.precip_sum:.1f} mm"),
            ("最大风", f"{day.wind_max:.0f} km/h"),
            ("紫外线", f"{day.uv_index:.1f}"),
        ]
        col_w = (w - 28) / len(metrics)
        for i, (label, value) in enumerate(metrics):
            x = 14 + i * col_w
            painter.setFont(_font(9))
            painter.setPen(QColor(p.text_tertiary))
            painter.drawText(QRectF(x, 32, col_w - 6, 14), Qt.AlignLeft | Qt.AlignVCenter, label)
            painter.setFont(_font(12, True))
            painter.setPen(QColor(p.text))
            painter.drawText(QRectF(x, 46, col_w - 6, 18), Qt.AlignLeft | Qt.AlignVCenter, value)
        painter.end()


class DayRow(QWidget):
    """一行 7 天预报：周几 + 像素小图标 + 高低温。（保留兼容，已改用 DayCard）"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.weekday = ""
        self.icon = "sun"
        self.text = ""
        self.hi = ""
        self.lo = ""
        self.setFixedHeight(52)

    def set_data(self, weekday: str, icon: str, text: str, hi: str, lo: str) -> None:
        self.weekday = weekday
        self.icon = icon
        self.text = text
        self.hi = hi
        self.lo = lo
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, False)

        painter.setFont(_font(12, True))
        painter.setPen(QColor(p.text))
        painter.drawText(QRectF(0, 0, 48, 52), Qt.AlignLeft | Qt.AlignVCenter, self.weekday)

        wa.draw_weather_icon(painter, self.icon, QRectF(56, 12, 28, 28))

        painter.setFont(_font(11))
        painter.setPen(QColor(p.text_secondary))
        painter.drawText(QRectF(94, 0, 90, 52), Qt.AlignLeft | Qt.AlignVCenter, self.text)

        painter.setFont(_font(12, True))
        painter.setPen(QColor(p.text))
        painter.drawText(QRectF(self.width() - 70, 0, 40, 52), Qt.AlignRight | Qt.AlignVCenter, self.hi)
        painter.setPen(QColor(p.text_tertiary))
        painter.drawText(QRectF(self.width() - 28, 0, 28, 52), Qt.AlignRight | Qt.AlignVCenter, self.lo)
        painter.end()


class HourBars(QWidget):
    """逐小时温度曲线：今天此刻起 24 小时，平滑曲线 + 渐变填充 + 游标。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.hours: List = []
        self._grow = 1.0  # 入场生长 0→1
        self.setMinimumHeight(140)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._grow_anim = QVariantAnimation(self)
        self._grow_anim.setDuration(640)
        self._grow_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._grow_anim.valueChanged.connect(self._on_grow)

    def _on_grow(self, value) -> None:
        self._grow = float(value)
        self.update()

    def set_data(self, hours: List, animate: bool = False) -> None:
        self.hours = list(hours or [])
        if animate and _motion_enabled() and self.hours:
            self._grow = 0.0
            self._grow_anim.stop()
            self._grow_anim.setStartValue(0.0)
            self._grow_anim.setEndValue(1.0)
            self._grow_anim.start()
        else:
            self._grow_anim.stop()
            self._grow = 1.0
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        if not self.hours:
            painter.setPen(QColor(p.text_tertiary))
            painter.setFont(_font(12))
            painter.drawText(self.rect(), Qt.AlignCenter, "暂无数据")
            painter.end()
            return

        plot = QRectF(8, 20, self.width() - 16, self.height() - 46)
        temps = [h.temperature for h in self.hours]
        lo = min(temps)
        hi = max(temps)
        span = max(1.0, hi - lo)
        n = len(self.hours)
        slot = plot.width() / max(1, n - 1)

        def point_x(i: int) -> float:
            return plot.left() + slot * i

        def point_y(temp: float) -> float:
            norm = (temp - lo) / span
            return plot.bottom() - (0.18 + 0.72 * norm) * plot.height()

        # 每条竖向淡参考线（每 3 小时）
        painter.setPen(QPen(_with_alpha(p.separator, 120), 1))
        for i in range(0, n, 3):
            x = point_x(i)
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))

        # 平滑曲线：用控制点做二次贝塞尔，连接各小时中点
        visible = max(1, int((n - 1) * self._grow) + 1)
        pts = [QPointF(point_x(i), point_y(self.hours[i].temperature)) for i in range(visible)]
        curve = QPainterPath()
        if pts:
            curve.moveTo(pts[0])
            for i in range(1, len(pts)):
                prev = pts[i - 1]
                cur = pts[i]
                mid = QPointF((prev.x() + cur.x()) / 2, (prev.y() + cur.y()) / 2)
                curve.quadTo(prev.x(), prev.y(), mid.x(), mid.y())
            curve.lineTo(pts[-1])

        # 渐变填充区：曲线 → 底部
        fill_path = QPainterPath(curve)
        if pts:
            fill_path.lineTo(pts[-1].x(), plot.bottom())
            fill_path.lineTo(pts[0].x(), plot.bottom())
            fill_path.closeSubpath()
        grad = QLinearGradient(0, plot.top(), 0, plot.bottom())
        grad.setColorAt(0.0, _with_alpha(p.accent, 90))
        grad.setColorAt(1.0, _with_alpha(p.accent, 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(grad)
        painter.drawPath(fill_path)

        # 曲线描边
        pen = QPen(QColor(p.accent), 2.2)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(curve)

        # 极值标注（最高/最低各一处）
        hi_i = temps.index(hi)
        lo_i = temps.index(lo)
        for idx, txt in ((hi_i, f"{hi:.0f}°"), (lo_i, f"{lo:.0f}°")):
            if idx >= visible:
                continue
            x = point_x(idx)
            y = point_y(temps[idx])
            painter.setPen(QColor(p.text))
            painter.setFont(_font(10, True))
            painter.drawText(QRectF(x - 18, y - 20, 36, 15), Qt.AlignCenter, txt)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(p.accent))
            painter.drawEllipse(QPointF(x, y), 3.0, 3.0)

        # 当前时刻游标（第 0 个小时）的轻微呼吸点
        if pts:
            cx, cy = pts[0].x(), pts[0].y()
            painter.setPen(Qt.NoPen)
            painter.setBrush(_with_alpha(p.text, 150))
            painter.drawEllipse(QPointF(cx, cy), 4.5, 4.5)
            painter.setBrush(QColor(p.surface))
            painter.drawEllipse(QPointF(cx, cy), 2.0, 2.0)

        # 小时标签：每 3 小时
        for i in range(0, n, 3):
            painter.setFont(_font(9))
            painter.setPen(QColor(p.text_tertiary))
            painter.drawText(
                QRectF(point_x(i) - 16, plot.bottom() + 6, 32, 14),
                Qt.AlignCenter,
                self.hours[i].hour + "时",
            )
        painter.end()


class WeatherPage(QWidget):
    """天气主页面。"""

    cityChanged = Signal(str)  # 用户输入/确认了城市，供上层记住
    loaded = Signal(object)    # 天气数据加载完成（WeatherReport 或 None）
    fishingPrefsChanged = Signal(str, str)  # 钓鱼面板的(水体, 玩法)，供上层持久化

    def __init__(self, service: WeatherService, parent=None):
        super().__init__(parent)
        self.service = service
        self.report: Optional[WeatherReport] = None
        self._worker: Optional[WeatherWorker] = None

        # ---- 动画基础设施 ----
        self._first_load = True       # 首次加载不播入场，避免开屏闪动
        self._phase = 0.0             # 环境动画相位（秒）
        self._visible = False         # 页面是否可见（控制定时器）
        self._env_timer = QTimer(self)
        self._env_timer.setInterval(62)  # ~16 fps，压低重绘开销
        self._env_timer.timeout.connect(self._tick_env)

        # 刷新按钮旋转：点击时图标转一圈，给出"正在取数"的即时反馈
        self._spin = QVariantAnimation(self)
        self._spin.setDuration(620)
        self._spin.setEasingCurve(QEasingCurve.InOutCubic)
        self._spin.valueChanged.connect(self._on_spin)

        root = QVBoxLayout(self)
        root.setContentsMargins(34, 26, 34, 24)
        root.setSpacing(16)

        # ---- 页头 ----
        header = QHBoxLayout()
        header.setSpacing(14)
        self.title_label = QLabel("天气")
        self.title_label.setFont(_font(26, True))
        header.addWidget(self.title_label)
        self.meta_label = QLabel("")
        self.meta_label.setFont(_font(11))
        header.addWidget(self.meta_label, 0, Qt.AlignVCenter)
        header.addStretch()

        # 钓鱼指数入口：一尾小鱼。看得见、点得着，比藏在图标后面点三下体面得多
        self.fishing_button = QPushButton()
        self.fishing_button.setObjectName("iconButton")
        self.fishing_button.setIcon(glyph_icon("fish", 17))
        self.fishing_button.setFixedSize(28, 28)
        self.fishing_button.setCursor(Qt.PointingHandCursor)
        self.fishing_button.setToolTip("钓鱼指数 · 今天值不值得下杆")
        self.fishing_button.clicked.connect(self._on_fishing_button)
        header.addWidget(self.fishing_button)

        self.city_edit = QLineEdit()
        self.city_edit.setPlaceholderText("城市或经纬度，如：北京-房山区")
        self.city_edit.setFixedWidth(140)
        self.city_edit.setFixedHeight(28)
        self.city_edit.returnPressed.connect(self._on_city_entered)
        header.addWidget(self.city_edit)

        self.refresh_button = QPushButton(" 刷新")
        self.refresh_button.setObjectName("soft")
        self.refresh_button.setIcon(glyph_icon("refresh", 14))
        self.refresh_button.setFixedHeight(28)
        # 用 lambda 显式传 spin=True，避免 clicked(bool) 混进刷新参数；
        # 主题切换等程序性 refresh 不转按钮
        self.refresh_button.clicked.connect(lambda: self.refresh(spin=True))
        header.addWidget(self.refresh_button)
        root.addLayout(header)

        # ---- 滚动内容 ----
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.NoFrame)
        host = QWidget()
        self.content_layout = QVBoxLayout(host)
        self.content_layout.setContentsMargins(0, 0, 8, 0)
        self.content_layout.setSpacing(14)
        self.scroll.setWidget(host)
        root.addWidget(self.scroll, 1)

        self.current_card = CurrentCard()
        self.current_card.stage_tapped.connect(self._on_stage_tapped)
        self.content_layout.addWidget(self.current_card)

        # ---- 彩蛋：钓鱼指数面板（懒加载，连点天气图标 3 次唤出）----
        self.fishing_panel: Optional[FishingPanel] = None
        self._fish_anim: Optional[QVariantAnimation] = None
        self._fish_open = False
        self._fishing_water = ""      # 钓点水体（用户输入，持久化）
        self._fishing_mode = "rod"    # rod 手竿 / lure 路亚
        self._stage_taps = 0

        self.daily_card = self._card("未来 7 天", "按住左右拖动")
        self.daily_meta = self.daily_card._meta_label  # type: ignore[attr-defined]
        # 关键修复：7 天面板不参与垂直压缩。外层 scroll 空间紧张时，Qt 只会压缩
        # 「没有高度下限」的控件——当前大卡(236)与逐小时图(140)都有 minimumHeight，
        # 唯独这里没有，导致面板被压扁、卡片下半截被裁。给它 Fixed 垂直策略 + 最小高度。
        self.daily_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        # 横向拖拽区：不要滚动条，按住鼠标左右拨动
        self.day_scroll = DragScrollArea()
        self.day_scroll.setMinimumHeight(DAY_CARD_H + DAY_CARD_PAD)
        day_host = QWidget()
        # 保险 2：内容宿主自吞底色（不透明），滚动时新露出的窄条由它自己填满，
        # 不依赖下层补画，杜绝「先透明露底、再重绘」造成的闪动。
        day_host.setAutoFillBackground(True)
        self.day_host = day_host
        self._paint_day_host()
        self.day_layout = QHBoxLayout(day_host)
        self.day_layout.setContentsMargins(2, 4, 2, 4)
        self.day_layout.setSpacing(10)
        self.day_layout.addStretch(1)
        self.day_scroll.setWidget(day_host)
        self.day_scroll._watch(day_host)
        self.daily_card.layout().addWidget(self.day_scroll)

        self.day_cards: List[DayCard] = []
        for _index in range(7):
            card = DayCard(index=_index)
            card.clicked.connect(self._on_day_clicked)
            self.day_layout.insertWidget(self.day_layout.count() - 1, card)
            self.day_scroll._watch(card)
            self.day_cards.append(card)
        # 建成后统一刷成「开手」光标，整条内容区都能拨
        self.day_scroll._apply_cursor(Qt.OpenHandCursor)

        # 点选某天展开的详情条：挂在 7 天面板内、卡片下方
        self.day_detail = DayDetailPanel()
        self.day_detail.hide()
        self.daily_card.layout().addWidget(self.day_detail)
        self._detail_anim = QVariantAnimation(self)
        self._detail_anim.setDuration(220)
        self._detail_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._detail_anim.valueChanged.connect(self.day_detail.set_progress)
        self._detail_anim.finished.connect(self._on_detail_anim_finished)
        self._selected_day = -1

        self.hour_card = self._card("逐小时温度", "今天此刻起 24 小时")
        self.hour_meta = self.hour_card._meta_label  # type: ignore[attr-defined]
        self.hour_bars = HourBars()
        self.hour_card.layout().addWidget(self.hour_bars)

        self.error_label = QLabel("")
        self.error_label.setFont(_font(12))
        self.error_label.setAlignment(Qt.AlignCenter)
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        self.content_layout.addWidget(self.error_label)

        self.refresh()

    # ------------------------------------------------------------------
    # 界面构建
    # ------------------------------------------------------------------

    def _card(self, title: str, meta: str = "") -> QFrame:
        p = Theme.palette()
        card = QFrame()
        card.setObjectName("weatherCard")
        card.setStyleSheet(
            f"QFrame#weatherCard {{ background:{p.surface}; border:1px solid {p.border}; "
            "border-radius:14px; }"
        )
        layout = QVBoxLayout(card)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(6)

        head = QHBoxLayout()
        head.setSpacing(10)
        title_label = QLabel(title)
        title_label.setObjectName("cardTitle")
        title_label.setFont(_font(13, True))
        title_label.setStyleSheet(f"color:{p.text}; background:transparent;")
        head.addWidget(title_label)
        head.addStretch()
        meta_label = QLabel(meta)
        meta_label.setObjectName("cardMeta")
        meta_label.setFont(_font(11))
        meta_label.setStyleSheet(f"color:{p.text_tertiary}; background:transparent;")
        head.addWidget(meta_label, 0, Qt.AlignVCenter)
        layout.addLayout(head)

        self.content_layout.addWidget(card)
        card._meta_label = meta_label  # type: ignore[attr-defined]
        card._title_label = title_label  # type: ignore[attr-defined]
        return card

    # ------------------------------------------------------------------
    # 动画：环境相位 / 可见性 / 刷新旋转
    # ------------------------------------------------------------------

    def _tick_env(self) -> None:
        """推进情景动画相位，分发给当前大卡。"""
        self._phase += 0.062
        self.current_card.set_phase(self._phase)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._visible = True
        # 尊重系统「显示动画」：关闭时不启动环境动画定时器
        if _motion_enabled() and self.report is not None and not self._env_timer.isActive():
            self._env_timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._visible = False
        self._env_timer.stop()  # 页面不可见立即停表，不空耗 CPU
        super().hideEvent(event)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        # 窗口宽到 7 天全放下时就不该再提示「拖动」
        QTimer.singleShot(0, self._sync_day_hint)

    # ------------------------------------------------------------------
    # 彩蛋：钓鱼指数
    # ------------------------------------------------------------------

    def _on_stage_tapped(self) -> None:
        """彩蛋的另一条路：连点天气图标 3 次也能唤出。"""
        self._stage_taps += 1
        if self._stage_taps < 3:
            return
        self._stage_taps = 0
        self._on_fishing_button()

    def _on_fishing_button(self) -> None:
        if self.fishing_panel is None:
            self._build_fishing_panel()
        self._toggle_fishing()

    def _sync_fishing_button(self) -> None:
        """按钮随开合换状态：打开时染色描边 + 强调色小鱼，一眼看出是开关。"""
        p = Theme.palette()
        if self._fish_open:
            self.fishing_button.setStyleSheet(
                f"QPushButton {{ background:{p.accent_soft}; border:1px solid {p.accent}; "
                "border-radius:8px; }"
            )
            self.fishing_button.setIcon(glyph_icon("fish", 17, p.accent))
        else:
            self.fishing_button.setStyleSheet("")
            self.fishing_button.setIcon(glyph_icon("fish", 17))

    def _build_fishing_panel(self) -> None:
        panel = FishingPanel()
        panel.hide()
        panel.set_prefs(self._fishing_water, self._fishing_mode)
        panel.changed.connect(self._on_fishing_changed)
        # 紧贴当前大卡下方：鱼口是由当前天气推出来的，放这里最顺
        self.content_layout.insertWidget(1, panel)
        self.fishing_panel = panel
        self._fish_anim = QVariantAnimation(self)
        self._fish_anim.setDuration(340)
        self._fish_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._fish_anim.valueChanged.connect(self._on_fish_anim)
        self._fish_anim.finished.connect(self._on_fish_anim_done)

    def set_fishing_prefs(self, water: str, mode: str) -> None:
        """上层恢复持久化的水体与玩法。"""
        self._fishing_water = water or ""
        self._fishing_mode = mode if mode in ("rod", "lure") else "rod"
        if self.fishing_panel is not None:
            self.fishing_panel.set_prefs(self._fishing_water, self._fishing_mode)
            self._update_fishing(animate=False)

    def _on_fishing_changed(self, water: str, mode: str) -> None:
        self._fishing_water = water
        self._fishing_mode = mode
        self._update_fishing(animate=True)
        self.fishingPrefsChanged.emit(water, mode)

    def _toggle_fishing(self) -> None:
        if self.fishing_panel is None:
            return
        self._fish_open = not self._fish_open
        self._sync_fishing_button()
        if self._fish_open:
            self._update_fishing(animate=True)
            self.fishing_panel.show()
            self.fishing_panel.setMaximumHeight(0)

        anim = self._fish_anim
        if anim is None:
            return
        anim.stop()
        if _motion_enabled():
            anim.setStartValue(0.0 if self._fish_open else 1.0)
            anim.setEndValue(1.0 if self._fish_open else 0.0)
            anim.start()
        else:
            self._on_fish_anim(1.0 if self._fish_open else 0.0)
            self._on_fish_anim_done()

    def _on_fish_anim(self, value) -> None:
        if self.fishing_panel is None:
            return
        v = float(value)
        # 高度随进度撑开，避免瞬移；到 0 由 finished 收尾隐藏
        self.fishing_panel.setMaximumHeight(int(FISHING_H * v))
        self.fishing_panel.setVisible(v > 0.001)

    def _on_fish_anim_done(self) -> None:
        if self.fishing_panel is not None and not self._fish_open:
            self.fishing_panel.hide()

    def _update_fishing(self, animate: bool = False) -> None:
        if self.fishing_panel is None:
            return
        self.fishing_panel.set_data(
            evaluate(self.report, self._fishing_water, self._fishing_mode),
            animate=animate,
        )

    def _paint_day_host(self) -> None:
        """让内容宿主的底色跟随主题，保持不透明（防拖动闪烁）。"""
        p = Theme.palette()
        pal = self.day_host.palette()
        pal.setColor(QPalette.Window, QColor(p.surface))
        self.day_host.setPalette(pal)

    def _sync_day_hint(self) -> None:
        """按是否真能拖动来切换副标题，避免给不可拖的状态写「按住拖动」。"""
        overflow = self.day_scroll.horizontalScrollBar().maximum() > 0
        text = "按住左右拖动" if overflow else "本周概览"
        if self.daily_meta.text() != text:
            self.daily_meta.setText(text)

    def _on_spin(self, value) -> None:
        """旋转刷新图标（0→360）。"""
        angle = int(float(value))
        icon = glyph_icon("refresh", 14)
        if icon.isNull():
            return
        # QIcon 没有 transformed()，须先取 QPixmap 再旋转
        pm = icon.pixmap(14, 14)
        rotated = pm.transformed(QTransform().rotate(angle), Qt.SmoothTransformation)
        self.refresh_button.setIcon(QIcon(rotated))

    def _spin_refresh(self) -> None:
        if not _motion_enabled():
            return
        self._spin.stop()
        self._spin.setStartValue(0)
        self._spin.setEndValue(360)
        self._spin.start()

    def _play_entrance(self) -> None:
        """数据到齐后播放一次入场序列。"""
        if self._first_load:
            self._first_load = False
            return  # 首次加载直接呈现，不开屏闪动
        if not _motion_enabled():
            return
        # 当前大卡：温度滚动 + reveal（set_report 内部已处理）
        # 7 天卡片错峰浮现 + 逐小时曲线生长，由 QVariantAnimation 统一驱动
        if not hasattr(self, "_day_appear_anim"):
            self._day_appear_anim = QVariantAnimation(self)
            self._day_appear_anim.setDuration(520)
            self._day_appear_anim.setEasingCurve(QEasingCurve.OutCubic)
            self._day_appear_anim.valueChanged.connect(self._on_day_appear)
        self._day_appear_anim.stop()
        self._day_appear_anim.setStartValue(0.0)
        self._day_appear_anim.setEndValue(1.0)
        self._day_appear_anim.start()

    def _on_day_appear(self, value) -> None:
        """7 张卡按 index 错峰：共享进度 value，各自映射到不同区间。"""
        v = float(value)
        for i, card in enumerate(self.day_cards):
            delay = i * 0.06
            local = max(0.0, min(1.0, (v - delay) / max(0.001, 1.0 - delay)))
            card.set_appear(local)

    def _on_day_clicked(self, index: int) -> None:
        """点选某天：再次点击同一天则收起，否则展开该日详情。"""
        if index == self._selected_day:
            self._collapse_detail()
            return

        report = self.report
        if report is None or index >= len(report.daily):
            return
        self._selected_day = index
        for i, card in enumerate(self.day_cards):
            card.set_selected(i == index)
        self.day_detail.set_day(report.daily[index])
        self.day_detail.show()
        self._detail_anim.stop()
        if _motion_enabled():
            self._detail_anim.setStartValue(self.day_detail._progress)
            self._detail_anim.setEndValue(1.0)
            self._detail_anim.start()
        else:
            self.day_detail.set_progress(1.0)

    def _collapse_detail(self) -> None:
        self._selected_day = -1
        for card in self.day_cards:
            card.set_selected(False)
        self._detail_anim.stop()
        if _motion_enabled():
            self._detail_anim.setStartValue(self.day_detail._progress)
            self._detail_anim.setEndValue(0.0)
            self._detail_anim.start()
        else:
            self.day_detail.hide()
            self.day_detail.set_progress(0.0)

    def _on_detail_anim_finished(self) -> None:
        """收起动画播完后隐藏面板，避免空白占位。"""
        if self.day_detail._progress <= 0.01:
            self.day_detail.hide()

    # ------------------------------------------------------------------
    # 数据与状态
    # ------------------------------------------------------------------

    def set_city(self, city: str) -> None:
        self.city_edit.setText(city)
        self.refresh()

    def refresh(self, spin: bool = False) -> None:
        """重新取数并重建内容，同时按当前主题刷新配色。

        spin=True 时旋转刷新按钮（仅用户主动刷新/回车），主题切换等程序性
        刷新不转，避免误导成"正在重新取数"。
        """
        p = Theme.palette()
        self.title_label.setStyleSheet(f"color:{p.text}; background:transparent;")
        self.meta_label.setStyleSheet(f"color:{p.text_tertiary}; background:transparent;")
        for card in self.findChildren(QFrame):
            if card.objectName() == "weatherCard":
                card.setStyleSheet(
                    f"QFrame#weatherCard {{ background:{p.surface}; border:1px solid {p.border}; "
                    "border-radius:14px; }"
                )
        for label in self.findChildren(QLabel):
            if label.objectName() == "cardTitle":
                label.setStyleSheet(f"color:{p.text}; background:transparent;")
            elif label.objectName() == "cardMeta":
                label.setStyleSheet(f"color:{p.text_tertiary}; background:transparent;")
        # 拖动条的内容宿主底色也要跟着主题走，否则换肤后边缘会露旧色
        self._paint_day_host()
        # 小鱼按钮的图标颜色与激活底色同样跟主题
        self._sync_fishing_button()

        city = self.city_edit.text().strip()
        coords = _parse_coords(city)
        if not city:
            # 无城市：读缓存或提示输入
            cached = self.service.load_cached()
            if cached:
                self.city_edit.setText(cached.city or "")
                city = cached.city or ""
            else:
                self.error_label.setText(
                    "请输入城市名（如「上海」「北京-房山区」）或经纬度（如 39.687,115.997），然后回车。"
                )
                self.error_label.show()
                return

        self.meta_label.setText(f"· {'坐标 ' + city if coords else city} · 获取中…")
        self.error_label.hide()
        self.current_card.set_report(self.report)
        if spin:
            self._spin_refresh()

        if self._worker is not None and self._worker.isRunning():
            return
        self._worker = WeatherWorker(self.service, city, self, coords=coords)
        self._worker.done.connect(self._on_loaded)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _on_loaded(self, report: object) -> None:
        self.report = report if isinstance(report, WeatherReport) else None
        self._render(animate=True)
        # 数据到齐且页面可见时启动常驻情景动画
        if self._visible and _motion_enabled() and not self._env_timer.isActive():
            self._env_timer.start()
        self.loaded.emit(self.report)

    def _on_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.show()
        # 有缓存则仍显示缓存内容，但提示必须保留——缓存是兜底，不是查询结果
        self.report = self.service.load_cached()
        if self.report and not self.report.fallback_note:
            self.report.fallback_note = f"{message}；以下是上次缓存的「{self.report.city}」数据"
        if self.report:
            self._render(animate=True)

    def _render(self, animate: bool = False) -> None:
        """把 report 渲染到界面。"""
        report = self.report
        self.current_card.set_report(report, animate=animate)
        # 数据刷新后旧的展开态失效，收起详情
        if self._selected_day >= 0:
            self._collapse_detail()
        if report is None:
            for card in self.day_cards:
                card.clear()
                card.set_appear(1.0)
            self.hour_bars.set_data([])
            return

        # 数据来源必须如实标注：兜底缓存时明确写出实际显示的地点
        source = "缓存" if report.source == "cache" else "更新于"
        self.meta_label.setText(f"· {report.city} · {source} {report.age_text}")
        if report.fallback_note:
            self.error_label.setText(f"⚠ {report.fallback_note}")
            self.error_label.show()
        else:
            self.error_label.hide()

        # 7 天：横向小卡片，今天/明天高亮；温度区间条用全局温标
        scale_lo = min((d.temp_min for d in report.daily), default=0.0)
        scale_hi = max((d.temp_max for d in report.daily), default=1.0)
        for index, card in enumerate(self.day_cards):
            if index < len(report.daily):
                card.set_data(
                    report.daily[index],
                    scale_lo=scale_lo,
                    scale_hi=scale_hi,
                    highlight=(index <= 1),
                )
            else:
                card.clear()
                card.set_appear(1.0)

        self.hour_bars.set_data(report.hourly, animate=animate)
        # 面板已唤出时，跟着新数据重算鱼口
        if self._fish_open:
            self._update_fishing(animate=animate)
        if animate:
            self._play_entrance()
        # 布局刷新后再判断是否溢出，决定副标题写「拖动」还是「概览」
        QTimer.singleShot(0, self._sync_day_hint)
        self.update()

    def _on_city_entered(self) -> None:
        city = self.city_edit.text().strip()
        if city:
            self.cityChanged.emit(city)
        self.refresh(spin=True)
