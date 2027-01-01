"""喝水管理页：一页安静的水账。

视觉语言是现代艺术馆的纸面标本页：
- 页头小标 + 宋体大标题 + 细线分隔；
- 左侧「水钟」是主视觉，放大到 230px，保留跟手倾斜、残余晃动、
  贴顶水膜、飞溅、甩顶水团和记录涟漪等全部水物理玩法；
- 右侧是大号饮水量、细目标线、杯数 / 跨度 / 最近三项纸面统计与今日评议；
- 下方三组下划线式「饮水刻度」代替原来的胶囊按钮，记录列表改为
  无框、无阴影的编辑式行，悬停才浮出一层浅底；
- 所有颜色、字体、字号走 Theme.palette() / Theme.px()，四套主题自动适配。
"""

from __future__ import annotations

import math
import time
from typing import List, Optional

from PySide6.QtCore import (
    QEasingCurve,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.hydration import DaySummary, Drink, HydrationTracker

from .splash_art import _families as _splash_families
from .theme import Theme, glyph_icon

# 与 App 设计保持一致的字体档位名
_WEIGHTS = {
    "normal": QFont.Weight.Normal,
    "medium": QFont.Weight.Medium,
    "demi": QFont.Weight.DemiBold,
    "bold": QFont.Weight.Bold,
}
_WEIGHT_NUMBERS = {"normal": 400, "medium": 500, "demi": 600, "bold": 700}


def _clock(ts: float) -> str:
    if not ts:
        return "--"
    return time.strftime("%H:%M", time.localtime(ts))


def _with_alpha(color: str | QColor, alpha: int) -> QColor:
    c = QColor(color)
    c.setAlpha(max(0, min(255, int(alpha))))
    return c


def _mix(a: str | QColor, b: str | QColor, t: float) -> QColor:
    ca, cb = QColor(a), QColor(b)
    t = max(0.0, min(1.0, float(t)))
    return QColor(
        int(ca.red() + (cb.red() - ca.red()) * t),
        int(ca.green() + (cb.green() - ca.green()) * t),
        int(ca.blue() + (cb.blue() - ca.blue()) * t),
        int(ca.alpha() + (cb.alpha() - ca.alpha()) * t),
    )


def _luminance(color: QColor) -> float:
    def channel(value: int) -> float:
        c = value / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * channel(color.red()) + 0.7152 * channel(color.green()) + 0.0722 * channel(color.blue())


def _contrast(a: QColor, b: QColor) -> float:
    la, lb = _luminance(a), _luminance(b)
    lighter, darker = max(la, lb), min(la, lb)
    return (lighter + 0.05) / (darker + 0.05)


def _readable_ink(background: QColor, palette) -> QColor:
    """从主题墨色里选一个在水面上仍读得清的颜色。"""
    candidates = (QColor(palette.text), QColor(palette.accent_text), QColor(palette.surface))
    return max(candidates, key=lambda color: _contrast(color, background))


def _page_font(
    size: int,
    weight: str = "normal",
    serif: bool = False,
    spacing: float = 0.0,
) -> QFont:
    """纸面页用的字体：标题走缓存的宋体，正文走无衬线。"""
    sans, serif_family = _splash_families()
    font = QFont()
    font.setFamily(serif_family if serif else sans)
    font.setPixelSize(max(1, Theme.px(size)))
    font.setWeight(_WEIGHTS.get(weight, QFont.Weight.Normal))
    if spacing:
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
    return font


def _span_text(seconds: float) -> str:
    if seconds < 60:
        return "不到 1 分钟"
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"{minutes} 分钟"
    hours = minutes / 60.0
    text = f"{hours:.1f}".rstrip("0").rstrip(".")
    return f"{text} 小时"


def _gap_text(seconds: float) -> str:
    if seconds < 60:
        return "刚刚"
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"{minutes} 分钟前"
    hours = minutes / 60.0
    text = f"{hours:.1f}".rstrip("0").rstrip(".")
    return f"{text} 小时前"


class _WaterClock(QWidget):
    """水钟：外圈目标进度 + 内部水位 + 波纹 + 气泡 + 呼吸光晕。

    水物理原样保留：跟手倾斜由拖动速度直接决定；速度突变注入弹簧-阻尼
    残余晃动；猛烈甩动抛出一颗水团，按「上升 → 贴顶 → 滑落」三段飞行。
    记录成功时由外层 `play_record_animation()` 触发一次涟漪扩散。
    """

    SIZE = 230
    BASE_SIZE = 150

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setAttribute(Qt.WA_TranslucentBackground, True)

        self._ratio = 0.0          # 显示用进度（向目标缓动）
        self._target_ratio = 0.0   # 真实进度
        self._count = 0
        self._due = False
        self._enabled = False
        self._t = 0.0
        self._burst = 0.0          # 0..1 记录涟漪
        self._hover = 0.0

        # 拖动物理：两段模型
        # 1) 跟手倾斜：目标倾角由当前拖动速度决定，快速逼近——手停倾角立刻回正
        # 2) 残余晃动：速度突变才注入能量，停手后阻尼衰减——这部分才是拖尾
        self._tilt = 0.0           # 实际显示倾角（弧度）
        self._tilt_target = 0.0    # 由当前速度算出的目标倾角
        self._drag_vx = 0.0        # 平滑后的横向拖动速度
        self._drag_last_vx = 0.0   # 上一帧速度，用于检测急停/急转
        self._slosh = 0.0          # 残余晃动量（像素）
        self._slosh_vel = 0.0
        # 甩顶水团：上升 → 贴顶停留 → 滑落，三段状态让轨迹看得清
        self._droplet_p = 0.0      # 行程 0..1
        self._droplet_v = 0.0
        self._droplet_side = 1
        self._droplet_active = False
        self._droplet_phase = "idle"   # idle / rise / stick / fall
        self._droplet_hold = 0.0

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(700)
        self._anim.setEasingCurve(QEasingCurve.OutQuart)
        self._anim.valueChanged.connect(self._on_anim)

        self._burst_anim = QVariantAnimation(self)
        self._burst_anim.setDuration(900)
        self._burst_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._burst_anim.valueChanged.connect(lambda v: self._set_burst(float(v)))

        self._timer = QTimer(self)
        self._timer.setInterval(40)  # 25fps 足够表现水面，避免抢悬浮球帧
        self._timer.timeout.connect(self._tick)

    # ------------------------------------------------------------------
    # 对外 API
    # ------------------------------------------------------------------
    def set_data(self, ratio: float, count: int, due: bool, enabled: bool) -> None:
        self._target_ratio = max(0.0, min(1.0, float(ratio)))
        self._count = int(count)
        self._due = bool(due)
        self._enabled = bool(enabled)
        try:
            current_end = float(self._anim.endValue())
        except (TypeError, ValueError):
            current_end = -1.0
        if abs(current_end - self._target_ratio) > 0.001:
            self._anim.stop()
            self._anim.setStartValue(self._ratio)
            self._anim.setEndValue(self._target_ratio)
            self._anim.start()
        if not self._timer.isActive():
            self._timer.start()

    def on_drag_motion(self, ax: float, ay: float) -> None:
        """窗口被拖动：ax/ay 是相邻帧的位移（像素）。

        跟手的关键是目标倾角由「当前速度」直接决定，而不是积分角速度；
        这样手往哪甩水立刻朝反方向倾，停手就回正。
        """
        if not self.isVisible():
            return
        vx = max(-95.0, min(95.0, float(ax)))
        vy = max(-60.0, min(60.0, float(ay)))
        self._drag_vx = self._drag_vx * 0.25 + vx * 0.75
        self._tilt_target = max(-1.48, min(1.48, -self._drag_vx * 0.060))
        dv = self._drag_vx - self._drag_last_vx
        self._slosh_vel += max(-30.0, min(30.0, dv)) * 0.70
        self._slosh_vel += vy * 0.35
        if abs(vx) > 12.0 and not self._droplet_active:
            self._droplet_active = True
            self._droplet_p = 0.0
            self._droplet_v = 0.014 + min(0.008, abs(vx) * 0.00018)
            self._droplet_side = 1 if vx > 0 else -1
            self._droplet_phase = "rise"
            self._droplet_hold = 0.0
        self._drag_last_vx = self._drag_vx
        if not self._timer.isActive():
            self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def play_record_animation(self) -> None:
        self._burst_anim.stop()
        self._burst_anim.setStartValue(0.0)
        self._burst_anim.setEndValue(1.0)
        self._burst_anim.start()

    def _set_burst(self, value: float) -> None:
        self._burst = math.sin(math.pi * max(0.0, min(1.0, value)))
        self.update()

    def _on_anim(self, value) -> None:
        self._ratio = float(value)
        self.update()

    def on_drag_stop(self) -> None:
        """松手瞬间调用：目标倾角立刻归零，只剩残余晃动自然衰减。"""
        self._drag_vx = 0.0
        self._drag_last_vx = 0.0
        self._tilt_target = 0.0

    def _tick(self) -> None:
        self._t += 0.04
        self._drag_vx *= 0.72
        if abs(self._drag_vx) < 0.05:
            self._drag_vx = 0.0
        self._tilt_target = max(-1.48, min(1.48, -self._drag_vx * 0.060))

        # 倾角快速逼近目标（跟手）
        self._tilt += (self._tilt_target - self._tilt) * 0.55

        # 残余晃动：弹簧-阻尼，幅度更大、衰减稍慢，甩完有余波
        k_slosh, c_slosh = 0.085, 0.91
        self._slosh_vel = (self._slosh_vel - k_slosh * self._slosh) * c_slosh
        self._slosh += self._slosh_vel
        self._slosh = max(-20.0, min(20.0, self._slosh))

        # 水团三段：上升（慢抛物）→ 贴顶停留 → 沿壁滑落淡出
        if self._droplet_active:
            if self._droplet_phase == "rise":
                self._droplet_p += self._droplet_v
                self._droplet_v -= 0.00035
                if self._droplet_p >= 1.0:
                    self._droplet_p = 1.0
                    self._droplet_phase = "stick"
                    self._droplet_hold = 0.30
            elif self._droplet_phase == "stick":
                self._droplet_hold -= 0.04
                if self._droplet_hold <= 0.0:
                    self._droplet_phase = "fall"
                    self._droplet_v = -0.008
            else:  # fall
                self._droplet_p += self._droplet_v
                self._droplet_v -= 0.0005
                if self._droplet_p <= 0.0:
                    self._droplet_active = False
                    self._droplet_phase = "idle"

        if (abs(self._tilt) < 0.0004 and abs(self._tilt_target) < 0.0004
                and abs(self._slosh) < 0.05 and abs(self._slosh_vel) < 0.05):
            self._tilt = self._tilt_target = self._slosh = self._slosh_vel = 0.0
        self.update()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = 1.0
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = 0.0
        super().leaveEvent(event)

    # ------------------------------------------------------------------
    # 绘制
    # ------------------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        s = self.SIZE / float(self.BASE_SIZE)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        cx = self.width() / 2.0
        cy = self.height() / 2.0
        radius = self.SIZE / 2.0 - 12.0

        # 呼吸光晕：仅在开启提醒且临近时缓缓起伏，关闭时完全静止
        breathe = 0.0
        if self._enabled:
            speed = 2.6 if self._due else 1.35
            breathe = (math.sin(self._t * speed) + 1.0) / 2.0
        glow_color = _with_alpha(p.accent, int(10 + 20 * breathe + 8 * self._hover + 24 * self._burst))
        glow = QRadialGradient(cx, cy, radius * 1.5, cx, cy, radius * 0.45)
        glow.setColorAt(0.0, glow_color)
        glow.setColorAt(1.0, _with_alpha(p.accent, 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(QRectF(cx - radius * 1.6, cy - radius * 1.6, radius * 3.2, radius * 3.2))

        # 表盘底盘：纸面器皿，两层柔和填充
        disc = QRectF(cx - radius, cy - radius, radius * 2, radius * 2)
        base = QLinearGradient(disc.topLeft(), disc.bottomRight())
        base.setColorAt(0.0, _mix(p.surface, "#FFFFFF", 0.18))
        base.setColorAt(1.0, _mix(p.surface, p.window, 0.42))
        painter.setBrush(base)
        painter.setPen(QPen(QColor(p.border), 1.0))
        painter.drawEllipse(disc)

        # 内圈水槽裁剪
        inner_r = radius - 10.0
        inner = QRectF(cx - inner_r, cy - inner_r, inner_r * 2, inner_r * 2)
        water_clip = QPainterPath()
        water_clip.addEllipse(inner)

        painter.save()
        painter.setClipPath(water_clip)

        # 静止水位由进度决定；晃动时水面绕圆心旋转（水量守恒）
        rest_top = inner.bottom() - inner.height() * (0.02 + 0.98 * self._ratio)

        tilt = max(-1.52, min(1.52, self._tilt))
        slope = math.sin(tilt) / max(0.05, math.cos(tilt))
        slope = max(-20.0, min(20.0, slope))
        wave_amp = (2.4 + abs(self._slosh) * 0.35) * s
        eff_slosh = self._slosh

        def surface_y(x: float) -> float:
            phase = (x - inner.left()) / max(1.0, inner.width()) * math.tau
            y = rest_top + slope * (x - cx)
            y += math.sin(phase * 2 + self._t * 1.6) * wave_amp
            y += math.sin(phase * 3.4 - self._t * 1.05) * (1.4 + abs(eff_slosh) * 0.18) * s
            y += math.sin(phase * 1.2 - self._t * 4.0) * eff_slosh * 0.30 * s
            return y

        # 水面渐变：被甩高的一侧更亮，像被灯照到
        lean = max(-1.0, min(1.0, self._tilt / 1.48))
        gx0 = cx - lean * inner_r * 0.8
        gx1 = cx + lean * inner_r * 0.8
        water_top = _mix(p.accent, p.surface, 0.40)
        water_deep = _mix(p.accent, p.text, 0.18)
        water = QLinearGradient(gx0, rest_top, gx1, inner.bottom())
        water.setColorAt(0.0, _with_alpha(water_top.lighter(112), 228))
        water.setColorAt(0.55, _with_alpha(QColor(p.accent), 205))
        water.setColorAt(1.0, _with_alpha(water_deep, 168))
        painter.setPen(Qt.NoPen)
        painter.setBrush(water)

        # 水体：沿水面切线下方的整个区域（圆形裁剪自然形成弓形）
        wave = QPainterPath()
        wave.moveTo(inner.left() - 6, inner.bottom() + 6)
        steps = 64
        for i in range(steps + 1):
            x = inner.left() - 6 + (inner.width() + 12) * i / steps
            wave.lineTo(x, surface_y(x))
        wave.lineTo(inner.right() + 6, inner.bottom() + 6)
        wave.closeSubpath()
        painter.drawPath(wave)

        # 离心贴顶水膜：倾角接近 90° 时，水真的沿上壁甩出一层弧形水膜
        ceiling = max(0.0, min(1.0, (abs(tilt) - 0.95) / (1.48 - 0.95)))
        if ceiling > 0.01:
            side = 1 if tilt > 0 else -1
            film = QPainterPath()
            film.moveTo(cx - inner_r, cy - inner_r * 0.15)
            for i in range(25):
                ang = math.pi + math.pi * i / 24
                film.lineTo(cx + math.cos(ang) * inner_r, cy + math.sin(ang) * inner_r)
            film.lineTo(cx + side * inner_r * 0.9, cy - inner_r * 0.22)
            film.closeSubpath()
            film_color = _with_alpha(water_top.lighter(105), int(120 * ceiling))
            painter.setPen(Qt.NoPen)
            painter.setBrush(film_color)
            painter.drawPath(film)

        # 离心飞溅：甩得猛时，迎风侧瓶壁上挂一小团被抛起的水
        if abs(self._tilt) > 0.12 or abs(eff_slosh) > 4.0:
            strength = min(1.0, max(abs(self._tilt) / 1.48, abs(eff_slosh) / 20.0))
            side = 1 if (self._tilt + eff_slosh * 0.02) > 0 else -1
            bx = cx + side * inner_r * (0.62 + 0.12 * math.sin(self._t * 6.0))
            by = surface_y(bx) - 4 * s - strength * 10 * s
            r_splash = (4.0 + strength * 7.0) * s
            splash = QRadialGradient(bx, by, r_splash, bx, by, 0)
            splash.setColorAt(0.0, _with_alpha(water_top.lighter(115), int(130 * strength)))
            splash.setColorAt(1.0, _with_alpha(p.accent, 0))
            painter.setBrush(splash)
            painter.setPen(Qt.NoPen)
            painter.drawEllipse(QRectF(bx - r_splash, by - r_splash, r_splash * 2, r_splash * 2))

        # 甩顶水团：上升 → 贴顶停留 → 沿壁滑落
        if self._droplet_active:
            t = self._droplet_p
            side = self._droplet_side
            start_x = cx + side * inner_r * 0.35
            start_y = surface_y(start_x)
            end_ang = -math.pi * 0.5 + side * 0.18
            end_x = cx + math.cos(end_ang) * inner_r * 0.99
            end_y = cy + math.sin(end_ang) * inner_r * 0.99
            dx = end_x - start_x
            dy = end_y - start_y
            arc = math.sin(t * math.pi) * inner_r * 0.30
            px = start_x + dx * t + side * arc
            py = start_y + dy * t - arc * 0.6

            phase = self._droplet_phase
            if phase == "rise":
                alpha = 235
                r_drop = (6.5 + 3.5 * math.sin(t * math.pi)) * s
                tail_len = (12.0 + 10.0 * t) * s
                trail = QPen(_with_alpha(water_top, 110), 2.2 * s, Qt.SolidLine, Qt.RoundCap)
                painter.setPen(trail)
                painter.setBrush(Qt.NoBrush)
                painter.drawLine(
                    QPointF(px, py),
                    QPointF(px - side * tail_len * 0.35, py + tail_len),
                )
            elif phase == "stick":
                alpha = 245
                r_drop = 9.0 * s
                px += side * 2.0 * s
                py -= 2.0 * s
            else:  # fall
                fade = max(0.0, min(1.0, t / 0.4))
                alpha = int(200 * fade)
                r_drop = (5.0 + 2.0 * (1.0 - t)) * s

            drop = QRadialGradient(px, py, r_drop * 1.6, px, py - r_drop * 0.3, 0)
            drop.setColorAt(0.0, _with_alpha(water_top.lighter(130), alpha))
            drop.setColorAt(0.55, _with_alpha(QColor(p.accent).lighter(118), int(alpha * 0.8)))
            drop.setColorAt(1.0, _with_alpha(p.accent, 0))
            painter.setPen(Qt.NoPen)
            painter.setBrush(drop)
            if phase == "stick":
                painter.drawEllipse(
                    QRectF(px - r_drop * 1.4, py - r_drop * 0.7, r_drop * 2.8, r_drop * 1.4)
                )
            else:
                painter.drawEllipse(
                    QRectF(px - r_drop, py - r_drop, r_drop * 2, r_drop * 2)
                )

        # 记录涟漪：一圈向外扩散的细线
        if self._burst > 0.01:
            ripple = QPen(_with_alpha(p.accent_text, int(120 * self._burst)), 1.4 * s)
            painter.setPen(ripple)
            painter.setBrush(Qt.NoBrush)
            rr = inner_r * (0.30 + 0.62 * self._burst)
            painter.drawEllipse(QRectF(cx - rr, cy - rr, rr * 2, rr * 2))

        # 气泡：固定 5 颗，贴着当前位置的水面向上浮
        bubble_count = 5
        for i in range(bubble_count):
            seed = i / bubble_count
            bx = cx + math.sin(self._t * (1.1 + seed) + seed * 8.0) * inner_r * 0.32
            bx += self._slosh * (0.6 + seed * 0.5)
            surface = surface_y(bx)
            life = (self._t * (0.13 + seed * 0.05) + seed) % 1.0
            by = inner.bottom() - life * max(1.0, inner.bottom() - surface)
            if by < surface + 2:
                continue
            r = (1.6 + seed * 1.8) * s
            bubble_color = _with_alpha("#FFFFFF", 90 if p.accent_text == "#FFFFFF" else 150)
            painter.setPen(Qt.NoPen)
            painter.setBrush(bubble_color)
            painter.drawEllipse(QRectF(bx - r, by - r, r * 2, r * 2))

        painter.restore()

        # 外圈进度：细线，从 12 点顺时针，端点带一颗小圆珠
        ring_r = radius - 4.0
        ring_rect = QRectF(cx - ring_r, cy - ring_r, ring_r * 2, ring_r * 2)
        painter.setPen(QPen(QColor(p.separator), 3.2, Qt.SolidLine, Qt.RoundCap))
        painter.setBrush(Qt.NoBrush)
        painter.drawArc(ring_rect, 0, 5760)
        if self._ratio > 0.001:
            painter.setPen(QPen(QColor(p.accent), 3.6, Qt.SolidLine, Qt.RoundCap))
            span = int(-5760 * self._ratio)
            painter.drawArc(ring_rect, 90 * 16, span)
            angle = math.radians(90.0 - 360.0 * self._ratio)
            end_x = cx + math.cos(angle) * ring_r
            end_y = cy - math.sin(angle) * ring_r
            painter.setPen(QPen(QColor(p.surface), 1.6))
            painter.setBrush(QColor(p.accent))
            painter.drawEllipse(QPointF(end_x, end_y), 4.4, 4.4)

        # 内边缘高光，像嵌在玻璃里（纯描边，不能继承上一笔圆珠的强调色画刷）
        edge = _with_alpha("#FFFFFF", 40 if not Theme.dark else 64)
        painter.setPen(QPen(edge, 1.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(disc.adjusted(1, 1, -1, -1))

        # 中心读数：大数字 + 小标签。水位高时底色是水，按实际水面亮度换墨色，
        # 避免墨绿/米色标题在浅蓝或琥珀色水上失掉对比。
        water_ink_bg = _mix(_mix(p.surface, p.window, 0.25), p.accent, 0.82)
        paper_ink_bg = _mix(p.surface, p.window, 0.25)
        number_rect = QRectF(cx - 76, cy - 42, 152, 60)
        font = QFont()
        font.setPixelSize(Theme.px(46))
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        number_on_water = self._ratio >= 0.70
        number_ink = _readable_ink(water_ink_bg if number_on_water else paper_ink_bg, p)
        number_halo = (
            _with_alpha("#111111", 70) if number_ink.lightness() >= 150 else _with_alpha("#FFFFFF", 130)
        )
        painter.setPen(QPen(number_halo, 3.2))
        painter.drawText(number_rect, Qt.AlignCenter, str(self._count))
        painter.setPen(number_ink)
        painter.drawText(number_rect, Qt.AlignCenter, str(self._count))

        font.setPixelSize(Theme.px(10))
        font.setWeight(QFont.Weight.Normal)
        painter.setFont(font)
        caption = QRectF(cx - 76, cy + 22, 152, 16)
        caption_on_water = self._ratio >= 0.50
        caption_ink = (
            _readable_ink(water_ink_bg, p) if caption_on_water else QColor(p.text_secondary)
        )
        caption_halo = (
            _with_alpha("#111111", 60) if caption_ink.lightness() >= 150 else _with_alpha("#FFFFFF", 120)
        )
        painter.setPen(QPen(caption_halo, 1.8))
        painter.drawText(caption, Qt.AlignCenter, "杯 · 今日")
        painter.setPen(caption_ink)
        painter.drawText(caption, Qt.AlignCenter, "杯 · 今日")

        painter.end()


class _GoalLine(QWidget):
    """细线目标进度：轨道 + 强调色填充 + 末端圆珠。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._ratio = 0.0
        self.setFixedHeight(16)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_ratio(self, ratio: float) -> None:
        self._ratio = max(0.0, min(1.0, float(ratio)))
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        y = self.height() / 2.0
        left, right = 4.0, self.width() - 6.0
        if right <= left:
            painter.end()
            return
        painter.setPen(QPen(QColor(p.separator), 2.0, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(QPointF(left, y), QPointF(right, y))
        if self._ratio > 0.0:
            end = left + (right - left) * self._ratio
            painter.setPen(QPen(QColor(p.accent), 2.4, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(left, y), QPointF(end, y))
            painter.setPen(QPen(QColor(p.surface), 1.4))
            painter.setBrush(QColor(p.accent))
            painter.drawEllipse(QPointF(end, y), 4.0, 4.0)
        painter.end()


class _ChoiceUnderline(QWidget):
    """下划线式选项：安静的预览刻度，替代旧的大胶囊按钮。"""

    changed = Signal(int)

    def __init__(self, items: List[str], current: int = 0, parent=None):
        super().__init__(parent)
        self.items = list(items)
        self.current = max(0, min(len(self.items) - 1, int(current))) if self.items else 0
        self._hover = -1
        self.setFixedHeight(32)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMouseTracking(True)

    def set_current(self, index: int, emit: bool = False) -> None:
        if not self.items:
            return
        index = max(0, min(len(self.items) - 1, int(index)))
        if index == self.current:
            return
        self.current = index
        self.update()
        if emit:
            self.changed.emit(index)

    def sizeHint(self) -> QSize:  # noqa: N802
        font = _page_font(11, "medium")
        width = max(72, len(self.items) * 58)
        return QSize(width, 32)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(max(72, len(self.items) * 42), 32)

    def _rects(self) -> List[QRectF]:
        n = max(1, len(self.items))
        w = self.width() / n
        return [QRectF(i * w, 0, w, self.height()) for i in range(n)]

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        hover = -1
        for i, rect in enumerate(self._rects()):
            if rect.left() <= event.position().x() <= rect.right():
                hover = i
                break
        if hover != self._hover:
            self._hover = hover
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = -1
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            for i, rect in enumerate(self._rects()):
                if rect.left() <= event.position().x() <= rect.right():
                    self.set_current(i, emit=True)
                    break
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key_Left, Qt.Key_Right) and self.items:
            step = -1 if event.key() == Qt.Key_Left else 1
            self.set_current((self.current + step) % len(self.items), emit=True)
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        if self.hasFocus():
            painter.setPen(QPen(_with_alpha(p.accent, 90), 1.0))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 7, 7)

        for i, rect in enumerate(self._rects()):
            selected = i == self.current
            hovered = i == self._hover
            if hovered and not selected:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(p.surface_hover))
                painter.drawRoundedRect(rect.adjusted(2, 2, -2, -2), 6, 6)
            font = _page_font(11, "demi" if selected else "normal")
            painter.setFont(font)
            color = p.accent if selected else (p.text if hovered else p.text_secondary)
            painter.setPen(QColor(color))
            painter.drawText(rect.adjusted(0, 0, 0, -5), Qt.AlignCenter, self.items[i])
            if selected:
                y = self.height() - 3.5
                x0 = rect.left() + rect.width() * 0.20
                x1 = rect.right() - rect.width() * 0.20
                painter.setPen(QPen(QColor(p.accent), 2.0, Qt.SolidLine, Qt.RoundCap))
                painter.drawLine(QPointF(x0, y), QPointF(x1, y))
        painter.end()


class _RecordRow(QFrame):
    """编辑式记录行：序号、水滴、时间、饮量，底部一条发丝线。"""

    def __init__(self, index: int, drink: Drink, parent=None, animate: bool = False):
        super().__init__(parent)
        self.setObjectName("hydrationRow")
        self.setAttribute(Qt.WA_Hover, True)
        self.setFixedHeight(44)
        self._hover = False
        self._index = index
        self._time_text = _clock(drink.ts)
        self._amount_text = f"{drink.amount} ml"
        self.setAccessibleName(
            f"第 {index} 杯，{self._time_text}，{drink.amount} 毫升"
        )

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 0, 6, 0)
        layout.setSpacing(12)

        self.num = QLabel(f"{index:02d}")
        self.num.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.num.setFixedWidth(24)
        layout.addWidget(self.num)

        self.icon = QLabel()
        self.icon.setFixedSize(14, 14)
        self.icon.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.icon)

        self.time_label = QLabel(self._time_text)
        layout.addWidget(self.time_label)

        layout.addStretch(1)

        self.amount = QLabel(self._amount_text)
        layout.addWidget(self.amount)

        self._apply_theme()
        if animate:
            effect = QGraphicsOpacityEffect(self)
            self.setGraphicsEffect(effect)
            self._fade = QVariantAnimation(self)
            self._fade.setDuration(280)
            self._fade.setEasingCurve(QEasingCurve.OutCubic)
            self._fade.setStartValue(0.0)
            self._fade.setEndValue(1.0)
            self._fade.valueChanged.connect(effect.setOpacity)
            self._fade.finished.connect(self._clear_fade)
            self._fade.start()

    def _clear_fade(self) -> None:
        # 淡入完成后拆掉 QGraphicsOpacityEffect，避免长期保留一层离屏合成，
        # 也避免 QWidget.render / 主题切换时首行被效果层漏绘。
        self.setGraphicsEffect(None)

    def _apply_theme(self) -> None:
        p = Theme.palette()
        num_font = _page_font(11, "medium", serif=True)
        self.num.setFont(num_font)
        self.num.setStyleSheet(
            f'color:{p.accent}; background: transparent; '
            f'font-family: "{num_font.family()}"; font-size: {Theme.px(11)}px; font-weight: 500;'
        )
        self.icon.setPixmap(glyph_icon("drop", 12, p.accent).pixmap(12, 12))

        time_font = _page_font(12, "demi")
        self.time_label.setFont(time_font)
        self.time_label.setStyleSheet(
            f'color:{p.text}; background: transparent; '
            f'font-family: "{time_font.family()}"; font-size: {Theme.px(12)}px; font-weight: 600;'
        )

        amount_font = _page_font(12)
        self.amount.setFont(amount_font)
        self.amount.setStyleSheet(
            f'color:{p.text_secondary}; background: transparent; '
            f'font-family: "{amount_font.family()}"; font-size: {Theme.px(12)}px; font-weight: 400;'
        )

    def refresh_theme(self) -> None:
        self._apply_theme()
        self.update()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        if self._hover:
            painter.fillRect(self.rect(), QColor(p.surface_hover))
        y = self.height() - 1
        painter.setPen(QPen(QColor(p.separator), 1.0))
        painter.drawLine(0, y, self.width(), y)
        painter.end()


class HydrationPage(QWidget):
    """喝水管理页。提醒与统计由 core.hydration 提供，本页只负责呈现。"""

    recordRequested = Signal()
    settingsChanged = Signal(dict)
    clearRequested = Signal()

    def __init__(self, tracker: HydrationTracker, parent=None):
        super().__init__(parent)
        self.tracker = tracker
        self._rows: List[_RecordRow] = []
        self._label_styles = []  # (QLabel, 主题色键, px, weight, serif, spacing)
        self._frames = []        # (QFrame, objectName, radius)
        self._rules = []         # 需要随主题变色的细线
        self._build()

    # ------------------------------------------------------------------
    # 构建
    # ------------------------------------------------------------------
    def _label(
        self,
        text: str,
        color_key: str,
        *,
        px: int = 12,
        weight: str = "normal",
        serif: bool = False,
        spacing: float = 0.0,
    ) -> QLabel:
        label = QLabel(text)
        self._label_styles.append((label, color_key, px, weight, serif, spacing))
        self._style_label(label, color_key, px, weight, serif, spacing)
        return label

    def _style_label(
        self,
        label: QLabel,
        color_key: str,
        px: int,
        weight: str,
        serif: bool,
        spacing: float,
    ) -> None:
        p = Theme.palette()
        font = _page_font(px, weight, serif, spacing)
        # 应用级 QSS 的 `* { font-family; font-size; }` 会覆盖 setFont，
        # 所以字号 / 字体族 / 字重要在标签自己的样式表里再写一遍。
        label.setFont(font)
        label.setStyleSheet(
            f'color:{getattr(p, color_key)}; background: transparent; '
            f'font-family: "{font.family()}"; font-size: {Theme.px(px)}px; '
            f'font-weight: {_WEIGHT_NUMBERS.get(weight, 400)};'
        )

    def _rule(self) -> QFrame:
        p = Theme.palette()
        rule = QFrame()
        rule.setFixedHeight(1)
        rule.setStyleSheet(f"background:{p.separator}; border:none;")
        self._rules.append(rule)
        return rule

    def _build(self) -> None:
        self.setObjectName("hydrationPage")
        self.setStyleSheet(f"QWidget#hydrationPage {{ background:{Theme.palette().window}; }}")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
        )
        self._scroll.viewport().setAutoFillBackground(False)
        outer.addWidget(self._scroll)

        content = QWidget()
        content.setObjectName("hydrationContent")
        content.setStyleSheet("QWidget#hydrationContent { background: transparent; }")
        self._scroll.setWidget(content)

        layout = QVBoxLayout(content)
        layout.setContentsMargins(28, 18, 28, 20)
        layout.setSpacing(14)

        self._build_header(layout)
        layout.addWidget(self._rule())
        self._build_stage(layout)
        self._build_tuning(layout)
        self._build_records(layout)
        self._apply_button_styles()

    def _build_header(self, layout: QVBoxLayout) -> None:
        p = Theme.palette()
        head = QHBoxLayout()
        head.setSpacing(16)

        left = QVBoxLayout()
        left.setSpacing(4)
        self.date_label = self._label(
            "HYDRATION · 今日", "accent",
            px=10, weight="demi", spacing=1.6,
        )
        title = self._label(
            "喝水管理", "text",
            px=34, weight="medium", serif=True, spacing=0.4,
        )
        subtitle = self._label(
            "把每一杯水，安放在今天的时间里。", "text_secondary", px=12,
        )
        left.addWidget(self.date_label)
        left.addWidget(title)
        left.addWidget(subtitle)
        head.addLayout(left)
        head.addStretch(1)

        right = QVBoxLayout()
        right.setSpacing(8)
        right.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.record_btn = QPushButton("  记录一杯")
        self.record_btn.setObjectName("hydrationPrimary")
        self.record_btn.setAccessibleName("记录一杯水")
        self.record_btn.setCursor(Qt.PointingHandCursor)
        self.record_btn.setFixedHeight(38)
        self.record_btn.clicked.connect(self.recordRequested.emit)
        right.addWidget(self.record_btn, 0, Qt.AlignRight)

        self.due_label = self._label("", "accent", px=11, weight="medium")
        self.due_label.setAlignment(Qt.AlignRight)
        right.addWidget(self.due_label, 0, Qt.AlignRight)
        head.addLayout(right)
        layout.addLayout(head)

    def _build_stage(self, layout: QVBoxLayout) -> None:
        card = QFrame()
        card.setObjectName("hydrationStage")
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._card = card
        self._frames.append((card, "hydrationStage", 18))

        card_layout = QHBoxLayout(card)
        card_layout.setContentsMargins(24, 20, 26, 18)
        card_layout.setSpacing(28)

        # 左：水钟舞台
        stage = QVBoxLayout()
        stage.setSpacing(4)
        stage.addWidget(
            self._label("WATER CLOCK · 水钟", "text_tertiary", px=9, weight="demi", spacing=1.4),
            0, Qt.AlignHCenter,
        )
        self.clock = _WaterClock()
        stage.addWidget(self.clock, 0, Qt.AlignHCenter)
        stage.addWidget(
            self._label("拖动窗口，水会跟着晃动", "text_tertiary", px=10),
            0, Qt.AlignHCenter,
        )
        card_layout.addLayout(stage)

        # 右：纸面数据
        stats = QVBoxLayout()
        stats.setSpacing(10)

        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        top_row.addWidget(
            self._label("TODAY · 今日已饮", "accent", px=9, weight="demi", spacing=1.4)
        )
        top_row.addStretch(1)
        self.percent_label = self._label("", "accent", px=11, weight="demi")
        top_row.addWidget(self.percent_label)
        stats.addLayout(top_row)

        amount_row = QHBoxLayout()
        amount_row.setSpacing(8)
        self.amount_label = self._label(
            "", "text", px=44, weight="medium", serif=True, spacing=0.2,
        )
        self.unit_label = self._label("", "text_secondary", px=13)
        amount_row.addWidget(self.amount_label, 0, Qt.AlignBottom)
        amount_row.addWidget(self.unit_label, 0, Qt.AlignBottom)
        amount_row.addStretch(1)
        stats.addLayout(amount_row)

        self.goal_line = _GoalLine()
        stats.addWidget(self.goal_line)

        stats_row = QHBoxLayout()
        stats_row.setSpacing(18)
        self.cups_value = self._add_stat(stats_row, "杯数")
        stats_row.addWidget(self._v_rule())
        self.span_value = self._add_stat(stats_row, "跨度")
        stats_row.addWidget(self._v_rule())
        self.last_value = self._add_stat(stats_row, "最近")
        stats_row.addStretch(1)
        stats.addLayout(stats_row)

        review = QHBoxLayout()
        review.setSpacing(12)
        self._review_bar = QFrame()
        self._review_bar.setFixedWidth(2)
        self._review_bar.setStyleSheet(
            f"background:{Theme.palette().accent}; border:none; border-radius:1px;"
        )
        review.addWidget(self._review_bar)
        review_box = QVBoxLayout()
        review_box.setSpacing(3)
        review_head = QHBoxLayout()
        review_head.setSpacing(8)
        review_head.addWidget(
            self._label("今日评议", "text_tertiary", px=9, weight="demi", spacing=1.2)
        )
        self.review_mood = self._label("", "accent", px=10, weight="demi")
        review_head.addWidget(self.review_mood)
        review_head.addStretch(1)
        review_box.addLayout(review_head)
        self.review_text = self._label(
            "今天还没有记录，先喝一杯再来看看吧。", "text_secondary", px=11,
        )
        self.review_text.setWordWrap(True)
        review_box.addWidget(self.review_text)
        review.addLayout(review_box, 1)
        stats.addLayout(review)

        card_layout.addLayout(stats, 1)
        layout.addWidget(card)

    def _add_stat(self, row: QHBoxLayout, title: str) -> QLabel:
        box = QVBoxLayout()
        box.setSpacing(2)
        box.addWidget(self._label(title, "text_tertiary", px=9, weight="medium"))
        value = self._label("—", "text", px=13, weight="medium")
        box.addWidget(value)
        row.addLayout(box)
        return value

    def _v_rule(self) -> QFrame:
        p = Theme.palette()
        rule = QFrame()
        rule.setFixedSize(1, 30)
        rule.setStyleSheet(f"background:{p.separator}; border:none;")
        self._rules.append(rule)
        return rule

    def _build_tuning(self, layout: QVBoxLayout) -> None:
        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(
            self._label("饮水刻度", "text", px=15, weight="medium", serif=True)
        )
        head.addStretch(1)
        head.addWidget(
            self._label("改动即时生效", "text_tertiary", px=10)
        )
        layout.addLayout(head)

        controls = QHBoxLayout()
        controls.setSpacing(22)
        self.interval_pills = self._add_choice(
            controls, "提醒间隔",
            ["30 分钟", "45 分钟", "60 分钟", "90 分钟"],
            [30, 45, 60, 90],
            self.tracker.interval_min, "interval_min",
        )
        controls.addWidget(self._v_rule())
        self.amount_pills = self._add_choice(
            controls, "每次饮量",
            ["150 ml", "250 ml", "350 ml", "500 ml"],
            [150, 250, 350, 500],
            self.tracker.amount_ml, "amount_ml",
        )
        controls.addWidget(self._v_rule())
        self.goal_pills = self._add_choice(
            controls, "今日目标",
            ["1 L", "1.5 L", "2 L", "2.5 L", "3 L"],
            [1000, 1500, 2000, 2500, 3000],
            self.tracker.goal_ml, "goal_ml",
        )
        layout.addLayout(controls)

    def _add_choice(
        self,
        row: QHBoxLayout,
        label: str,
        items: List[str],
        values,
        current: int,
        key: str,
    ) -> _ChoiceUnderline:
        col = QVBoxLayout()
        col.setSpacing(2)
        col.addWidget(self._label(label, "text_tertiary", px=10, weight="medium"))
        current_index = values.index(current) if current in values else 0
        choice = _ChoiceUnderline(items, current_index)
        choice.changed.connect(
            lambda idx, k=key, v=values: self.settingsChanged.emit({k: v[idx]})
        )
        col.addWidget(choice)
        row.addLayout(col, 1)
        return choice

    def _build_records(self, layout: QVBoxLayout) -> None:
        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(
            self._label("今日记录", "text", px=16, weight="medium", serif=True)
        )
        self.count_label = self._label("", "text_tertiary", px=11)
        head.addWidget(self.count_label)
        head.addStretch(1)
        self.clear_btn = QPushButton("清空今日")
        self.clear_btn.setObjectName("hydrationClear")
        self.clear_btn.setAccessibleName("清空今天的喝水记录")
        self.clear_btn.setCursor(Qt.PointingHandCursor)
        self.clear_btn.clicked.connect(self.clearRequested.emit)
        head.addWidget(self.clear_btn)
        layout.addLayout(head)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setMinimumHeight(200)
        self.scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
        )
        self.scroll.viewport().setAutoFillBackground(False)

        host = QWidget()
        host.setObjectName("hydrationListHost")
        host.setStyleSheet("QWidget#hydrationListHost { background: transparent; }")
        self._list_host = host
        self.list_layout = QVBoxLayout(host)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(0)

        self.empty_state = QWidget()
        empty_layout = QVBoxLayout(self.empty_state)
        empty_layout.setContentsMargins(0, 34, 0, 24)
        empty_layout.setSpacing(6)
        empty_layout.addWidget(
            self._label("今天还没有记录", "text_secondary", px=16, weight="medium", serif=True),
            0, Qt.AlignHCenter,
        )
        empty_layout.addWidget(
            self._label("喝下第一杯，水钟的水位会开始上涨。", "text_tertiary", px=11),
            0, Qt.AlignHCenter,
        )
        self.list_layout.addWidget(self.empty_state)
        self.list_layout.addStretch(1)
        self.scroll.setWidget(host)
        layout.addWidget(self.scroll, 1)

    # ------------------------------------------------------------------
    # 刷新
    # ------------------------------------------------------------------
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh()

    def hideEvent(self, event) -> None:  # noqa: N802
        # 页面不可见时停掉水钟动画，别和悬浮球抢帧
        self.clock.stop()
        super().hideEvent(event)

    def refresh(self) -> None:
        summary: DaySummary = self.tracker.summary()
        due = self.tracker.enabled and self.tracker.progress() >= 1.0
        self.clock.set_data(summary.ratio, summary.count, due, self.tracker.enabled)

        self.date_label.setText(
            "HYDRATION · %s · 周%s" % (
                time.strftime("%m月%d日"),
                "一二三四五六日"[time.localtime().tm_wday],
            )
        )
        self.amount_label.setText(f"{summary.amount:,}")
        self.unit_label.setText(f"/ {summary.goal:,} ml")
        self.percent_label.setText(f"{int(round(summary.ratio * 100))}%")
        self.goal_line.set_ratio(summary.ratio)

        self.cups_value.setText(f"{summary.count} 杯" if summary.count else "0 杯")
        if summary.count:
            span = summary.last_ts - summary.first_ts
            self.span_value.setText(_span_text(span) if summary.count > 1 else "—")
            self.last_value.setText(_gap_text(time.time() - summary.last_ts))
        else:
            self.span_value.setText("—")
            self.last_value.setText("—")

        if self.tracker.enabled:
            left = self.tracker.seconds_until_due()
            if left <= 0:
                self.due_label.setText("● 该喝水了")
            else:
                mins = int(left // 60) + 1
                self.due_label.setText(f"● 下次提醒约 {mins} 分钟后")
        else:
            self.due_label.setText("○ 提醒未开启 · 可在设置里打开")

        self._sync_pills()
        self._update_review(summary)

        drinks = list(reversed(self.tracker.drinks()))
        signature = [(round(d.ts), d.amount) for d in drinks]
        if signature != getattr(self, "_row_signature", None):
            for row in self._rows:
                self.list_layout.removeWidget(row)
                row.deleteLater()
            self._rows = []
            for idx, drink in enumerate(drinks, 1):
                row = _RecordRow(idx, drink, self._list_host, animate=(idx == 1))
                self.list_layout.insertWidget(self.list_layout.count() - 1, row)
                self._rows.append(row)
            self.empty_state.setVisible(not drinks)
            self.scroll.verticalScrollBar().setValue(0)
        else:
            self.empty_state.setVisible(not drinks)

        self.count_label.setText(f"{summary.count} 条记录" if summary.count else "0 条")
        self.clear_btn.setEnabled(bool(drinks))
        self._row_signature = signature

    def _sync_pills(self) -> None:
        for choice, values, current in (
            (self.interval_pills, (30, 45, 60, 90), self.tracker.interval_min),
            (self.amount_pills, (150, 250, 350, 500), self.tracker.amount_ml),
            (self.goal_pills, (1000, 1500, 2000, 2500, 3000), self.tracker.goal_ml),
        ):
            if current in values:
                choice.set_current(values.index(current))

    def _update_review(self, summary: DaySummary) -> None:
        """今日评议：根据完成度、节奏均匀度和距上次多久，给出一句真话。"""
        if summary.count == 0:
            self.review_mood.setText("待开始")
            self.review_text.setText("今天还没有记录。先喝一杯，水位和评议都会跟着动起来。")
            return

        ratio = summary.ratio
        pct = int(round(ratio * 100))
        gap_min = (time.time() - summary.last_ts) / 60.0
        target_gap = self.tracker.interval_min
        drinks = self.tracker.drinks()
        gaps = [
            (drinks[i].ts - drinks[i - 1].ts) / 60.0
            for i in range(1, len(drinks))
        ]
        avg_gap = sum(gaps) / len(gaps) if gaps else target_gap
        spread = max(gaps) - min(gaps) if gaps else 0.0

        if ratio >= 1.0:
            mood, text = "达标", "今天的饮水目标已经完成，节奏保持得不错。接下来按需补水就好，不必硬凑。"
        elif ratio >= 0.7:
            if gap_min > target_gap * 1.6:
                mood, text = "临近达标", f"已完成 {pct}%，但距上次喝水已 {int(gap_min)} 分钟，先补一杯再继续。"
            else:
                mood, text = "节奏稳定", f"已完成 {pct}%，间隔平均 {int(avg_gap)} 分钟，很接近推荐节奏。"
        elif ratio >= 0.35:
            if spread > target_gap * 1.2:
                mood, text = "节奏波动", f"已完成 {pct}%，但记录间隔忽长忽短（相差 {int(spread)} 分钟），尽量均匀一点会更好。"
            else:
                mood, text = "稳步进行", f"已完成 {pct}%，平均 {int(avg_gap)} 分钟一杯，保持这个节奏就能达标。"
        else:
            if gap_min > target_gap * 1.5:
                mood, text = "需要补上", f"只完成 {pct}%，且距上次已 {int(gap_min)} 分钟。现在喝一杯，把节奏拉回来。"
            else:
                mood, text = "刚刚开始", f"已完成 {pct}%，今天开了个头。按 {target_gap} 分钟一杯的节奏走就好。"

        self.review_mood.setText(mood)
        self.review_text.setText(text)

    def on_drag_motion(self, ax: float, ay: float) -> None:
        """主窗口拖动时由标题栏转发位移，水面产生跟手倾斜 + 惯性晃动。"""
        self.clock.on_drag_motion(ax, ay)

    def on_drag_stop(self) -> None:
        """松手：倾角归正，残余晃动继续衰减。"""
        self.clock.on_drag_stop()

    def on_recorded(self) -> None:
        """主窗口记录成功后调用：触发水钟涟漪，并立即刷新数据。"""
        self.clock.play_record_animation()
        self.refresh()

    def clear(self) -> None:
        # 主窗已清空数据；把签名置空强制重建，否则空列表签名会与 [] 相等而残留旧行
        self._row_signature = None
        self.refresh()

    # ------------------------------------------------------------------
    # 主题
    # ------------------------------------------------------------------
    def refresh_theme(self) -> None:
        p = Theme.palette()
        self.setStyleSheet(f"QWidget#hydrationPage {{ background:{p.window}; }}")
        for label, key, px, weight, serif, spacing in self._label_styles:
            self._style_label(label, key, px, weight, serif, spacing)

        for frame, name, radius in self._frames:
            frame.setStyleSheet(
                f"QFrame#{name} {{ background:{p.surface}; "
                f"border:1px solid {p.border}; border-radius:{radius}px; }}"
            )
        for rule in self._rules:
            rule.setStyleSheet(f"background:{p.separator}; border:none;")
        self._review_bar.setStyleSheet(
            f"background:{p.accent}; border:none; border-radius:1px;"
        )
        self.goal_line.update()
        self.clock.update()
        for choice in (self.interval_pills, self.amount_pills, self.goal_pills):
            choice.update()
        for row in self._rows:
            row.refresh_theme()
        self._apply_button_styles()

    def _apply_button_styles(self) -> None:
        p = Theme.palette()
        controls = p.control_colors()
        record_font = _page_font(12, "demi")
        clear_font = _page_font(11, "medium")
        self._button_style = (
            f'QPushButton#hydrationPrimary {{ background:{controls["primary"]}; color:{p.accent_text}; '
            f'border:1px solid {controls["primary"]}; border-radius:10px; padding:8px 18px; '
            f'font-family: "{record_font.family()}"; font-size: {Theme.px(12)}px; font-weight: 600; }}'
            f'QPushButton#hydrationPrimary:hover {{ background:{controls["hover"]}; '
            f'border-color:{controls["hover"]}; }}'
            f'QPushButton#hydrationPrimary:pressed {{ background:{controls["pressed"]}; '
            f'border-color:{controls["pressed"]}; }}'
            f'QPushButton#hydrationClear {{ background:transparent; color:{p.text_secondary}; '
            f'border:none; padding:4px 6px; border-radius:6px; '
            f'font-family: "{clear_font.family()}"; font-size: {Theme.px(11)}px; font-weight: 500; }}'
            f"QPushButton#hydrationClear:hover {{ color:{p.accent}; background:{p.surface_hover}; }}"
            f"QPushButton#hydrationClear:disabled {{ color:{p.text_tertiary}; background:transparent; }}"
        )
        self.setStyleSheet(
            f"QWidget#hydrationPage {{ background:{p.window}; }} " + self._button_style
        )
        self.record_btn.setFont(record_font)
        self.record_btn.setIcon(glyph_icon("drop", 15, p.accent_text))
        self.clear_btn.setFont(clear_font)
