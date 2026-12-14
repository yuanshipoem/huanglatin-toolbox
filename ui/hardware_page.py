"""硬件检测页面：实时仪表、动画扫描与性能曲线。

设计原则（对应"层级清晰 / 动画克制而精致 / 排版严谨"）：
- 页面层级：页头（标题 + 状态胶囊）→ 本机概览 → 实时状态 → 性能曲线 → 磁盘 → 系统信息
- 统一字阶：26 / 17 / 13 / 12 / 11 / 10，卡片内一律左标签右数值对齐
- 动画：60fps，指数平滑 + 呼吸辉光，扫描结束整体淡入呈现
- 系统信息：图标徽章 + 微可视化（内存插槽图 / 电池电量条 / 胶囊列表），帮助阅读
"""

from __future__ import annotations

import math
import re
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Deque, Dict, List, Optional

from PySide6.QtCore import (
    QPointF,
    QPropertyAnimation,
    QRectF,
    QThread,
    QTimer,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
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

from core.hardware import HardwareSnapshot, MetricsSampler, collect_snapshot, probe_temperatures

from .report_image import save_report_image
from .theme import app_font, Theme, glyph_icon, icon_pixmap
from .widgets import FlowLayout, SegmentBar

# 苹果系仪表配色：浅色 / 深色模式下都有足够对比度
ACCENT_CPU = "#0A84FF"
ACCENT_MEMORY = "#5E5CE6"
ACCENT_NETWORK = "#32ADE6"
ACCENT_CPUTEMP = "#FF9F0A"   # 温度：琥珀橙，热感语义
ACCENT_GPUTEMP = "#FF6482"   # 显卡温度：玫瑰红
LEVEL_SAFE = "#34B464"
LEVEL_WARN = "#F0A32E"
LEVEL_DANGER = "#FA5A5A"


def _font(size: int, bold: bool = False) -> QFont:
    return app_font(size, bold)


class ScanWorker(QThread):
    """后台采集静态硬件信息，避免界面卡住。"""

    finished_scan = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._running = True

    def run(self) -> None:  # pragma: no cover - 依赖真实机器
        try:
            # 先发送快速结果，让页面尽早显示；WMI 详细信息稍后补齐
            self.finished_scan.emit(collect_snapshot(include_wmi=False))
            if not self._running:
                return
            self.finished_scan.emit(collect_snapshot(include_wmi=True))
        except Exception as exc:  # 保证界面一定能收到信号
            self.finished_scan.emit(HardwareSnapshot(errors=[str(exc)]))

    def stop(self) -> None:
        """退出/换页时调用：置标志并有限等待，别让 QThread 在运行中被析构。

        WMI 采集本身不可中断，只能等它这一轮回来；_query_cim 的子进程
        timeout=8s，再留出启动与快速扫描的余量，不能只等 5s。
        """
        self._running = False
        self.wait(12000)


class TempWorker(QThread):
    """后台线程：每 5 秒探测一次 CPU / GPU 温度。

    只在硬件页可见时运行——温度探测每次都要起 nvidia-smi 和 PowerShell，
    为一个看不见的页面每 5 秒拉两个进程，是纯粹的电量浪费。
    """

    temperatures = Signal(float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._running = True

    def run(self) -> None:  # pragma: no cover - 依赖真实机器
        while self._running:
            temps = probe_temperatures(should_continue=lambda: self._running)
            if not self._running:
                break
            self.temperatures.emit(temps.get("cpu", 0.0), temps.get("gpu", 0.0))
            # 分片睡眠，保证 request_stop() 能在 200ms 内生效
            for _ in range(30):
                if not self._running:
                    return
                self.msleep(167)

    def request_stop(self) -> None:
        """只置标志、立即返回：界面线程不该为后台探测等上几秒。"""
        self._running = False

    def stop(self) -> None:
        """退出应用时使用：置标志并有限等待，避免 QThread 运行中被析构。

        温度探测最坏情况是 nvidia-smi(3s) + PowerShell 热区(4s)，加上
        子进程拉起开销，等 2s 根本不够——CI 上就是这样在进程退出时崩溃的。
        """
        self._running = False
        self.wait(10000)


# ---------------------------------------------------------------------------
# 状态胶囊：脉冲圆点 + 文案，页面状态的唯一出处
# ---------------------------------------------------------------------------


class StatusPill(QWidget):
    """标题旁的状态胶囊：扫描中（琥珀）/ 实时采样（脉冲蓝）/ 待机（灰）。"""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.state = "idle"  # idle / scanning / live
        self.text = "准备就绪"
        self.phase = 0.0
        self.setFixedHeight(26)
        self.setMinimumWidth(96)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def set_state(self, state: str, text: str) -> None:
        self.state = state
        self.text = text
        self.setMinimumWidth(QFontMetrics(_font(11, True)).horizontalAdvance(text) + 46)
        self.update()

    def tick(self) -> None:
        if self.state == "live":
            self.phase += 0.05
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        bg = p.accent_soft if self.state in ("live", "scanning") else p.surface_alt
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 13, 13)

        if self.state == "scanning":
            dot = QColor(LEVEL_WARN)
        elif self.state == "live":
            dot = QColor(p.accent)
        else:
            dot = QColor(p.text_tertiary)
        glow = QColor(dot)
        glow.setAlpha(int(70 + 50 * math.sin(self.phase * 2)))
        painter.setBrush(glow)
        painter.drawEllipse(QRectF(13, 8, 10, 10))
        painter.setBrush(dot)
        painter.drawEllipse(QRectF(15, 10, 6, 6))

        painter.setFont(_font(11, True))
        painter.setPen(QColor(p.accent if self.state == "live" else p.text_secondary))
        painter.drawText(QRectF(28, 0, self.width() - 30, self.height()), Qt.AlignVCenter, self.text)
        painter.end()


# ---------------------------------------------------------------------------
# 环形仪表：刻度点 + 分层辉光 + 端点呼吸 + 大数字
# ---------------------------------------------------------------------------


class GaugeDial(QWidget):
    """带弹簧平滑的环形仪表盘。"""

    def __init__(
        self,
        title: str,
        accent: str,
        parent=None,
        *,
        maximum: float = 100.0,
        unit: str = "%",
        decimals: int = 0,
    ):
        super().__init__(parent)
        self.title = title
        self.accent = QColor(accent)
        self.maximum = max(1.0, float(maximum))
        self.unit = unit
        self.decimals = max(0, int(decimals))
        self.value = 0.0
        self.target = 0.0
        self.detail = ""
        self.phase = 0.0
        self.setMinimumHeight(182)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_value(self, value: float, detail: str = "") -> None:
        # 数值本身不封顶：超出量程时弧线满格，但数字仍显示真实值
        self.target = max(0.0, float(value))
        self.detail = detail

    def tick(self) -> None:
        self.value += (self.target - self.value) * 0.14
        if abs(self.value - self.target) < 0.02:
            self.value = self.target
        self.phase += 0.055
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        side = min(self.width(), self.height() - 40)
        rect = QRectF(
            (self.width() - side) / 2, 4, side, side,
        ).adjusted(14, 14, -14, -14)
        radius = rect.width() / 2
        center = rect.center()

        # 细刻度点：每 27° 一枚，仪器般的精密感
        tick_color = QColor(p.text_secondary)
        tick_color.setAlpha(190)
        painter.setPen(Qt.NoPen)
        painter.setBrush(tick_color)
        for index in range(11):
            angle = math.radians(135 + index * 27)
            tx = center.x() + (radius + 8) * math.cos(angle)
            ty = center.y() + (radius + 8) * math.sin(angle)
            painter.drawEllipse(QRectF(tx - 1, ty - 1, 2, 2))

        # 轨道
        track_pen = QPen(QColor(p.separator), 8, Qt.SolidLine, Qt.RoundCap)
        painter.setPen(track_pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawArc(rect, int(135 * 16), int(270 * 16))

        fraction = max(0.0, min(1.0, self.value / self.maximum))
        if fraction > 0.001:
            sweep = int(270 * 16 * fraction)
            pulse = 0.75 + 0.25 * math.sin(self.phase * 2)

            # 分层辉光：宽而淡 + 窄而亮，再上主弧
            for width, alpha in ((16, int(22 * pulse)), (11, int(38 * pulse))):
                glow = QColor(self.accent)
                glow.setAlpha(alpha)
                painter.setPen(QPen(glow, width, Qt.SolidLine, Qt.RoundCap))
                painter.drawArc(rect, int(135 * 16), sweep)

            gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
            gradient.setColorAt(0, QColor(self.accent).lighter(118))
            gradient.setColorAt(1, self.accent)
            painter.setPen(QPen(gradient, 8, Qt.SolidLine, Qt.RoundCap))
            painter.drawArc(rect, int(135 * 16), sweep)

            # 端点：呼吸光环 + 白芯
            angle = math.radians(135 + 270 * fraction)
            dot = QPointF(
                center.x() + radius * math.cos(angle),
                center.y() + radius * math.sin(angle),
            )
            halo = QColor(self.accent)
            halo.setAlpha(int(60 + 30 * math.sin(self.phase * 2)))
            painter.setPen(Qt.NoPen)
            painter.setBrush(halo)
            painter.drawEllipse(dot, 6.5, 6.5)
            painter.setBrush(QColor("#FFFFFF"))
            painter.drawEllipse(dot, 3, 3)

        # 中央大数字：数值大字 + 单位小字基线对齐
        value_text = f"{self.value:.{self.decimals}f}"
        number_font = _font(27, True)
        unit_font = _font(11)
        fm_value = QFontMetrics(number_font)
        fm_unit = QFontMetrics(unit_font)
        unit_text = self.unit
        total_width = (
            fm_value.horizontalAdvance(value_text)
            + 3
            + fm_unit.horizontalAdvance(unit_text)
        )
        baseline = center.y() + fm_value.ascent() / 2 - 5
        painter.setFont(number_font)
        painter.setPen(QColor(p.text))
        painter.drawText(
            QPointF(center.x() - total_width / 2, baseline), value_text
        )
        painter.setFont(unit_font)
        painter.setPen(QColor(p.text_secondary))
        painter.drawText(
            QPointF(center.x() - total_width / 2 + fm_value.horizontalAdvance(value_text) + 3,
                    baseline),
            unit_text,
        )

        # 底部：标题在上、详情在下，两级灰度
        painter.setFont(_font(11))
        painter.setPen(QColor(p.text_secondary))
        painter.drawText(
            QRectF(0, self.height() - 30, self.width(), 16), Qt.AlignHCenter, self.title
        )
        if self.detail:
            painter.setFont(_font(10))
            painter.setPen(QColor(p.text_tertiary))
            painter.drawText(
                QRectF(0, self.height() - 15, self.width(), 13), Qt.AlignHCenter, self.detail
            )
        painter.end()


# ---------------------------------------------------------------------------
# 性能曲线：平滑贝塞尔 + 渐变填充 + 端点脉冲
# ---------------------------------------------------------------------------


class Sparkline(QWidget):
    """CPU / 内存负载与 CPU / GPU 温度的同图曲线。

    负载走左侧 0–100%，温度走右侧 30–100°C 轴；温度用虚线绘制且不填充，
    一眼能分清"占用"与"温度"这两类量纲，也能看出负载升高后温度的滞后爬坡。
    """

    MAX_POINTS = 90
    TEMP_LOW = 30.0
    TEMP_HIGH = 100.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cpu: Deque[float] = deque([0.0] * self.MAX_POINTS, maxlen=self.MAX_POINTS)
        self.memory: Deque[float] = deque([0.0] * self.MAX_POINTS, maxlen=self.MAX_POINTS)
        self.cpu_temp: Deque[float] = deque([0.0] * self.MAX_POINTS, maxlen=self.MAX_POINTS)
        self.gpu_temp: Deque[float] = deque([0.0] * self.MAX_POINTS, maxlen=self.MAX_POINTS)
        self.visible = {"cpu": True, "memory": True, "cpu_temp": True, "gpu_temp": True}
        self.phase = 0.0
        self.setMinimumHeight(190)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    # ---------- 数据 ----------

    def push(self, cpu: float, memory: float, cpu_temp: float = 0.0, gpu_temp: float = 0.0) -> None:
        self.cpu.append(max(0.0, min(100.0, cpu)))
        self.memory.append(max(0.0, min(100.0, memory)))
        self.cpu_temp.append(max(0.0, min(120.0, cpu_temp)))
        self.gpu_temp.append(max(0.0, min(120.0, gpu_temp)))

    def tick(self) -> None:
        self.phase += 0.06
        self.update()

    def has_temperature(self) -> bool:
        """是否采到过任何温度点（决定右侧温度轴是否出现）。"""
        return any(value > 0 for value in self.cpu_temp) or any(
            value > 0 for value in self.gpu_temp
        )

    # ---------- 几何 ----------

    def _plot_rect(self) -> QRectF:
        right_margin = 34 if self.has_temperature() else 8
        return QRectF(26, 10, self.width() - 26 - right_margin, self.height() - 20)

    @staticmethod
    def _scaled_points(
        plot: QRectF, values: Deque[float], low: float, high: float
    ) -> List[QPointF]:
        step_x = plot.width() / (Sparkline.MAX_POINTS - 1)
        span = max(1e-6, high - low)
        return [
            QPointF(
                plot.left() + index * step_x,
                plot.bottom() - max(0.0, min(1.0, (value - low) / span)) * plot.height(),
            )
            for index, value in enumerate(values)
        ]

    @classmethod
    def _segments(
        cls, plot: QRectF, values: Deque[float], low: float, high: float
    ) -> List[List[QPointF]]:
        """把温度序列按「采不到」的缺口切成若干连续段。"""
        step_x = plot.width() / (cls.MAX_POINTS - 1)
        span = max(1e-6, high - low)
        segments: List[List[QPointF]] = []
        current: List[QPointF] = []
        for index, value in enumerate(values):
            if value <= 0:
                if current:
                    segments.append(current)
                    current = []
                continue
            ratio = max(0.0, min(1.0, (value - low) / span))
            current.append(
                QPointF(plot.left() + index * step_x, plot.bottom() - ratio * plot.height())
            )
        if current:
            segments.append(current)
        return segments

    @staticmethod
    def _smooth_path(points: List[QPointF]) -> QPainterPath:
        """中点二次贝塞尔：把折线润成平滑曲线。"""
        path = QPainterPath(points[0])
        if len(points) == 1:
            return path
        for index in range(1, len(points) - 1):
            previous = points[index - 1]
            current = points[index]
            mid = QPointF((previous.x() + current.x()) / 2, (previous.y() + current.y()) / 2)
            path.quadTo(previous, mid)
        path.lineTo(points[-1])
        return path

    # ---------- 绘制 ----------

    def _draw_load(
        self,
        painter: QPainter,
        plot: QRectF,
        values: Deque[float],
        color: QColor,
        fill_alpha: int,
    ) -> None:
        points = self._scaled_points(plot, values, 0.0, 100.0)
        path = self._smooth_path(points)

        fill_path = QPainterPath(path)
        fill_path.lineTo(QPointF(points[-1].x(), plot.bottom()))
        fill_path.lineTo(QPointF(points[0].x(), plot.bottom()))
        fill_path.closeSubpath()
        fill = QColor(color)
        fill.setAlpha(fill_alpha)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(fill))
        painter.drawPath(fill_path)

        painter.setPen(QPen(color, 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)

        # 端点：呼吸光晕 + 实心芯
        last = points[-1]
        halo = QColor(color)
        halo.setAlpha(int(46 + 26 * math.sin(self.phase * 2)))
        painter.setPen(Qt.NoPen)
        painter.setBrush(halo)
        radius = 7 + 1.6 * math.sin(self.phase * 2)
        painter.drawEllipse(last, radius, radius)
        painter.setBrush(QColor("#FFFFFF" if not Theme.dark else color.lighter(130)))
        painter.drawEllipse(last, 2.6, 2.6)

    def _draw_temperature(
        self, painter: QPainter, plot: QRectF, values: Deque[float], color: QColor
    ) -> None:
        segments = self._segments(plot, values, self.TEMP_LOW, self.TEMP_HIGH)
        if not segments:
            return
        pen = QPen(color, 1.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        pen.setDashPattern([4.4, 3.2])
        pen.setDashOffset(0.0)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        for segment in segments:
            if len(segment) == 1:
                painter.setBrush(color)
                painter.drawEllipse(segment[0], 1.7, 1.7)
                painter.setBrush(Qt.NoBrush)
            else:
                painter.drawPath(self._smooth_path(segment))

        last = segments[-1][-1]
        halo = QColor(color)
        halo.setAlpha(int(38 + 22 * math.sin(self.phase * 2)))
        painter.setPen(Qt.NoPen)
        painter.setBrush(halo)
        radius = 5.4 + 1.2 * math.sin(self.phase * 2)
        painter.drawEllipse(last, radius, radius)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        plot = self._plot_rect()
        show_temp_axis = self.has_temperature()

        # 水平参考线 + 左侧负载刻度（0 / 50 / 100）
        grid = QColor(p.separator)
        grid.setAlpha(150)
        painter.setFont(_font(9))
        for ratio, text in ((0.0, "0"), (0.5, "50"), (1.0, "100")):
            y = plot.bottom() - plot.height() * ratio
            painter.setPen(QPen(grid, 1))
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.setPen(QColor(p.text_tertiary))
            painter.drawText(QRectF(0, y - 6, 20, 12), Qt.AlignRight | Qt.AlignVCenter, text)

        # 右侧温度刻度：与负载刻度共用同一条网格，只换标注
        if show_temp_axis:
            for ratio, text in ((0.0, f"{self.TEMP_LOW:.0f}°"), (0.5, "65°"), (1.0, f"{self.TEMP_HIGH:.0f}°")):
                y = plot.bottom() - plot.height() * ratio
                painter.setPen(QColor(ACCENT_CPUTEMP))
                painter.setOpacity(0.72)
                painter.drawText(
                    QRectF(plot.right() + 6, y - 6, 30, 12), Qt.AlignLeft | Qt.AlignVCenter, text
                )
                painter.setOpacity(1.0)

        letters = self.visible
        if letters["memory"]:
            self._draw_load(painter, plot, self.memory, QColor(ACCENT_MEMORY), 20)
        if letters["cpu"]:
            self._draw_load(painter, plot, self.cpu, QColor(ACCENT_CPU), 40)
        # 温度画在负载之上：虚线本来就细，压在填充里会糊掉
        if letters["gpu_temp"]:
            self._draw_temperature(painter, plot, self.gpu_temp, QColor(ACCENT_GPUTEMP))
        if letters["cpu_temp"]:
            self._draw_temperature(painter, plot, self.cpu_temp, QColor(ACCENT_CPUTEMP))
        painter.end()


# ---------------------------------------------------------------------------
# 图例：可点击切换的曲线标签（色点 + 名称 + 实时数值）
# ---------------------------------------------------------------------------


class LegendChip(QWidget):
    """曲线图例。点击可显示 / 隐藏对应曲线，隐藏时整体降为灰阶。"""

    toggled = Signal(bool)

    def __init__(self, label: str, color: str, unit: str = "%", parent=None):
        super().__init__(parent)
        self.label = label
        self.color = QColor(color)
        self.unit = unit
        self.active = True
        self.available = True
        self.value_text = "--"
        self._label_width = QFontMetrics(_font(10, True)).horizontalAdvance(label)
        self._value_width = 56
        self.setFixedSize(12 + self._label_width + 8 + self._value_width, 22)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(f"点击显示 / 隐藏「{label}」")

    def set_value(self, value: float) -> None:
        if self.unit == "°C":
            self.value_text = f"{value:.0f} °C" if value > 0 else "--"
        else:
            self.value_text = f"{value:.0f}%"
        self.update()

    def set_available(self, available: bool) -> None:
        """采集不到温度时置灰（不影响用户手动开关的意图）。"""
        if self.available != available:
            self.available = available
            self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.active = not self.active
            self.toggled.emit(self.active)
            self.update()
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        effective = self.active and self.available
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        dot_color = QColor(self.color) if effective else QColor(p.text_tertiary)
        if effective:
            painter.setPen(Qt.NoPen)
            painter.setBrush(dot_color)
        else:
            painter.setPen(QPen(dot_color, 1.2))
            painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(QRectF(3, self.height() / 2 - 3.2, 6.4, 6.4))

        painter.setFont(_font(10, True))
        painter.setPen(QColor(p.text if effective else p.text_tertiary))
        painter.drawText(
            QRectF(12, 0, self._label_width + 2, self.height()), Qt.AlignVCenter, self.label
        )

        painter.setFont(_font(10))
        painter.setPen(QColor(p.text_secondary if effective else p.text_tertiary))
        painter.drawText(
            QRectF(12 + self._label_width + 8, 0, self._value_width, self.height()),
            Qt.AlignVCenter | Qt.AlignLeft,
            self.value_text,
        )
        painter.end()


# ---------------------------------------------------------------------------
# 磁盘占用条：分级配色 + 扫光
# ---------------------------------------------------------------------------


class DiskBar(QWidget):
    """单块磁盘的动画占用条。占用越高颜色越警示，并有周期扫光。"""

    def __init__(self, mount: str, fs: str, percent: float, detail: str, parent=None):
        super().__init__(parent)
        self.mount = mount
        self.fs = fs
        self.percent = float(percent)
        self.detail = detail
        self.value = 0.0
        self.phase = 0.0
        self.setFixedHeight(58)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    @property
    def level_color(self) -> QColor:
        if self.percent >= 85:
            return QColor(LEVEL_DANGER)
        if self.percent >= 60:
            return QColor(LEVEL_WARN)
        return QColor(LEVEL_SAFE)

    def tick(self) -> None:
        self.value += (self.percent - self.value) * 0.13
        if abs(self.value - self.percent) < 0.05:
            self.value = self.percent
        self.phase = (self.phase + 0.008) % 1.0
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        # 首行：盘符（主）+ 文件系统（次）· 右侧百分比按等级着色
        painter.setFont(_font(12, True))
        painter.setPen(QColor(p.text))
        painter.drawText(2, 17, self.mount)
        painter.setFont(_font(10))
        painter.setPen(QColor(p.text_tertiary))
        painter.drawText(
            2 + QFontMetrics(_font(12, True)).horizontalAdvance(self.mount) + 8, 17, self.fs
        )
        percent_text = f"{self.value:.0f}%"
        painter.setFont(_font(12, True))
        painter.setPen(self.level_color)
        painter.drawText(
            QRectF(0, 0, self.width() - 2, 22), Qt.AlignRight | Qt.AlignVCenter, percent_text
        )

        # 轨道与填充
        track = QRectF(2, 28, self.width() - 4, 7)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(p.separator))
        painter.drawRoundedRect(track, 3.5, 3.5)

        width = track.width() * max(0.0, min(1.0, self.value / 100.0))
        if width > 1:
            fill = QRectF(track.left(), track.top(), width, track.height())
            gradient = QLinearGradient(fill.topLeft(), fill.topRight())
            gradient.setColorAt(0, self.level_color.lighter(112))
            gradient.setColorAt(1, self.level_color)
            painter.setBrush(QBrush(gradient))
            painter.drawRoundedRect(fill, 3.5, 3.5)

            # 扫光：一条柔和光带周期掠过填充区
            painter.save()
            painter.setClipPath(_rounded_path(fill, 3.5))
            band_x = -44 + self.phase * (self.width() + 88)
            band = QLinearGradient(QPointF(band_x, 0), QPointF(band_x + 44, 0))
            sheen = QColor("#FFFFFF")
            sheen.setAlpha(0)
            band.setColorAt(0, sheen)
            mid = QColor("#FFFFFF")
            mid.setAlpha(46)
            band.setColorAt(0.5, mid)
            band.setColorAt(1, sheen)
            painter.setBrush(QBrush(band))
            painter.drawRect(fill)
            painter.restore()

        # 第三行：容量详情
        painter.setFont(_font(10))
        painter.setPen(QColor(p.text_tertiary))
        painter.drawText(2, self.height() - 7, self.detail)
        painter.end()


def _rounded_path(rect: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


# ---------------------------------------------------------------------------
# 扫描遮罩：双反向旋转弧 + 脉冲芯片 + 进度，结束后淡出
# ---------------------------------------------------------------------------


class ScanOverlay(QWidget):
    """首次扫描时的旋转环动画。"""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.phase = 0.0
        self.progress = 0.0
        self.hide()

    def tick(self) -> None:
        self.phase += 0.05
        self.progress = min(0.97, self.progress + 0.011)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if not self.isVisible():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        p = Theme.palette()
        painter.fillRect(self.rect(), QColor(p.window))

        center = self.rect().center()
        ring_center = QPointF(center.x(), center.y() - 26)

        # 外弧：主色顺时针；内弧：浅色逆时针
        painter.setBrush(Qt.NoBrush)
        outer = QColor(p.accent)
        outer.setAlpha(220)
        painter.setPen(QPen(outer, 3.2, Qt.SolidLine, Qt.RoundCap))
        painter.drawArc(
            QRectF(ring_center.x() - 44, ring_center.y() - 44, 88, 88),
            int((self.phase * 220) * 16),
            int(120 * 16),
        )
        # 内弧用主色的浅一档，跟随主题；过去固定成内存紫，暗鼹鼠里会冒出
        # 一条不属于调色板的蓝紫弧。
        inner = QColor(p.accent).lighter(135)
        inner.setAlpha(150)
        painter.setPen(QPen(inner, 2.6, Qt.SolidLine, Qt.RoundCap))
        painter.drawArc(
            QRectF(ring_center.x() - 32, ring_center.y() - 32, 64, 64),
            int((-self.phase * 300) * 16),
            int(100 * 16),
        )

        # 中心芯片：呼吸
        icon = icon_pixmap(glyph_icon("chip", 24, p.accent), 24)
        painter.drawPixmap(
            int(ring_center.x() - 12), int(ring_center.y() - 12), 24, 24, icon
        )

        # 文案两级灰度
        painter.setFont(_font(16, True))
        painter.setPen(QColor(p.text))
        painter.drawText(
            QRectF(0, ring_center.y() + 62, self.width(), 24), Qt.AlignHCenter, "正在扫描本机硬件"
        )
        painter.setFont(_font(11))
        painter.setPen(QColor(p.text_secondary))
        painter.drawText(
            QRectF(0, ring_center.y() + 86, self.width(), 16),
            Qt.AlignHCenter,
            "读取处理器 · 主板 · 显卡 · 磁盘信息",
        )

        # 进度条 + 百分比
        bar = QRectF(center.x() - 110, ring_center.y() + 116, 220, 4)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(p.separator))
        painter.drawRoundedRect(bar, 2, 2)
        fill = QColor(p.accent)
        fill.setAlpha(235)
        painter.setBrush(fill)
        painter.drawRoundedRect(
            QRectF(bar.left(), bar.top(), bar.width() * self.progress, bar.height()), 2, 2
        )
        painter.setFont(_font(10))
        painter.setPen(QColor(p.text_tertiary))
        painter.drawText(
            QRectF(0, bar.bottom() + 8, self.width(), 14),
            Qt.AlignHCenter,
            f"{int(self.progress * 100)}%",
        )
        painter.end()


# ---------------------------------------------------------------------------
# 系统信息可视化组件：图标行 / 内存插槽图 / 电池电量条 / 胶囊列表
# ---------------------------------------------------------------------------


class InfoRow(QWidget):
    """信息行：圆形图标徽章 + 标签 + 值（文本或自定义可视化 widget）。"""

    def __init__(
        self,
        glyph: str,
        label: str,
        value: str = "",
        widget: Optional[QWidget] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.glyph = glyph
        self._widget = widget

        row = QHBoxLayout(self)
        row.setContentsMargins(0, 9, 0, 9)
        row.setSpacing(12)

        self.badge = QLabel()
        self.badge.setFixedSize(28, 28)
        self.badge.setAlignment(Qt.AlignCenter)
        row.addWidget(self.badge, 0, Qt.AlignVCenter)

        self.key = QLabel(label)
        self.key.setFont(_font(12))
        self.key.setFixedWidth(80)
        row.addWidget(self.key, 0, Qt.AlignVCenter)

        if widget is not None:
            row.addWidget(widget, 1)
            self.value_label = None
        else:
            self.value_label = QLabel(value or "未知")
            self.value_label.setFont(_font(12))
            self.value_label.setWordWrap(True)
            row.addWidget(self.value_label, 1)

        self.refresh()

    def refresh(self) -> None:
        p = Theme.palette()
        self.badge.setStyleSheet(f"background:{p.accent_soft}; border:none; border-radius:9px;")
        self.badge.setPixmap(icon_pixmap(glyph_icon(self.glyph, 15, p.accent), 15))
        self.key.setStyleSheet(f"color:{p.text_secondary}; background:transparent;")
        if self.value_label is not None:
            self.value_label.setStyleSheet(f"color:{p.text}; background:transparent;")
        if self._widget is not None and hasattr(self._widget, "refresh"):
            self._widget.refresh()


class MemoryModules(QWidget):
    """内存插槽示意：总计 + 每根内存条的容量 / 频率胶囊。"""

    def __init__(self, total_text: str, sticks: List[str], parent=None):
        super().__init__(parent)
        self._frames: List[QFrame] = []
        self._cap_labels: List[QLabel] = []
        self._speed_labels: List[QLabel] = []
        self._total = QLabel(total_text)
        self._total.setFont(_font(12, True))

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(7)
        column.addWidget(self._total)

        if sticks:
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(7)
            for stick in sticks:
                capacity, _, speed = stick.partition(" @ ")
                frame = QFrame()
                frame_layout = QVBoxLayout(frame)
                frame_layout.setContentsMargins(10, 6, 10, 6)
                frame_layout.setSpacing(1)
                cap_label = QLabel(capacity)
                cap_label.setFont(_font(12, True))
                frame_layout.addWidget(cap_label)
                if speed:
                    speed_label = QLabel(speed)
                    speed_label.setFont(_font(9))
                    frame_layout.addWidget(speed_label)
                    self._speed_labels.append(speed_label)
                self._frames.append(frame)
                self._cap_labels.append(cap_label)
                row_layout.addWidget(frame)
            row_layout.addStretch()
            column.addWidget(row)
        self.refresh()

    def refresh(self) -> None:
        p = Theme.palette()
        self._total.setStyleSheet(f"color:{p.text}; background:transparent;")
        for frame in self._frames:
            frame.setStyleSheet(f"QFrame {{ background:{p.surface_alt}; border:none; border-radius:8px; }}")
        for label in self._cap_labels:
            label.setStyleSheet(f"color:{p.text}; background:transparent;")
        for label in self._speed_labels:
            label.setStyleSheet(f"color:{p.text_tertiary}; background:transparent;")


class _BatteryMeter(QWidget):
    """电量条：轨道 + 分级着色填充。"""

    def __init__(self, percent: Optional[int], parent=None):
        super().__init__(parent)
        self.percent = percent
        self.setFixedSize(110, 14)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        track = QRectF(0, 3, self.width() - 12, 8)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(p.separator))
        painter.drawRoundedRect(track, 4, 4)
        # 正极凸头
        painter.drawRoundedRect(QRectF(track.right() + 2, 5.5, 3, 3), 1.2, 1.2)
        if self.percent is not None:
            if self.percent > 50:
                color = QColor(LEVEL_SAFE)
            elif self.percent > 20:
                color = QColor(LEVEL_WARN)
            else:
                color = QColor(LEVEL_DANGER)
            width = max(4.0, track.width() * self.percent / 100.0)
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(track.left(), track.top(), width, track.height()), 4, 4)
        painter.end()


class BatteryBar(QWidget):
    """电池行可视化：电量条 + 原始文案。"""

    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        match = re.search(r"(\d+)", text)
        self.percent = int(match.group(1)) if match else None
        self.percent = min(100, max(0, self.percent)) if self.percent is not None else None

        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        self.meter = _BatteryMeter(self.percent)
        row.addWidget(self.meter, 0, Qt.AlignVCenter)
        self.text_label = QLabel(text)
        self.text_label.setFont(_font(12))
        row.addWidget(self.text_label, 0, Qt.AlignVCenter)
        row.addStretch()
        self.refresh()

    def refresh(self) -> None:
        p = Theme.palette()
        self.text_label.setStyleSheet(f"color:{p.text}; background:transparent;")


class ChipList(QWidget):
    """胶囊列表：多值（磁盘型号 / IP 地址）以流式胶囊展示。"""

    def __init__(self, items: List[str], parent=None):
        super().__init__(parent)
        self._chips: List[QLabel] = []
        flow = FlowLayout(self, 6, 0)
        for item in items:
            chip = QLabel(item)
            self._chips.append(chip)
            flow.addWidget(chip)
        self.refresh()

    def refresh(self) -> None:
        p = Theme.palette()
        for chip in self._chips:
            chip.setStyleSheet(
                f"QLabel {{ background:{p.surface_alt}; color:{p.text}; border:none; "
                "border-radius:7px; padding:4px 10px; font-size:11px; }"
            )


# ---------------------------------------------------------------------------
# 主页面
# ---------------------------------------------------------------------------


class HardwarePage(QWidget):
    """硬件检测主页面。"""

    reportSaved = Signal(str, bool)  # (路径或提示文案, 是否成功)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.sampler = MetricsSampler()
        self.snapshot: Optional[HardwareSnapshot] = None
        self._worker: Optional[ScanWorker] = None
        self._temp_worker: Optional[TempWorker] = None
        self._last_temps = (0.0, 0.0)
        self._last_metrics: Dict[str, float] = {}
        self._scan_started = time.monotonic()

        root = QVBoxLayout(self)
        root.setContentsMargins(34, 26, 34, 24)
        root.setSpacing(16)

        # ---- 页头：标题 + 状态胶囊 + 重扫按钮 ----
        header = QHBoxLayout()
        header.setSpacing(14)
        self.title_label = QLabel("硬件检测")
        self.title_label.setFont(_font(26, True))
        header.addWidget(self.title_label)
        self.status_pill = StatusPill()
        header.addWidget(self.status_pill, 0, Qt.AlignVCenter)
        header.addStretch()
        self.export_button = QPushButton(" 导出报告")
        self.export_button.setObjectName("ghost")
        self.export_button.setIcon(glyph_icon("book", 14))
        self.export_button.setToolTip("导出为本机配置长图（PNG），也可另存为纯文本")
        self.export_button.clicked.connect(self._export_report)
        header.addWidget(self.export_button)
        self.refresh_button = QPushButton(" 重新扫描")
        self.refresh_button.setObjectName("primary")
        self.refresh_button.setIcon(glyph_icon("refresh", 14))
        self.refresh_button.clicked.connect(self.start_scan)
        header.addWidget(self.refresh_button)
        root.addLayout(header)

        # ---- 分段条：把一整屏的卡片按阅读目的切成四组 ----
        self.GROUP_KEYS = ["overview", "performance", "storage", "info"]
        self.GROUP_TITLES = ["概览", "性能", "存储", "系统信息"]
        self.segment = SegmentBar(self.GROUP_TITLES)
        self.segment.changed.connect(self._switch_group)
        root.addWidget(self.segment)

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

        # 每组一页，切换时只显示一页；隐藏页不再参与排版，滚动长度随之变化
        self.groups: Dict[str, QWidget] = {}
        for key in self.GROUP_KEYS:
            page = QWidget()
            page_layout = QVBoxLayout(page)
            page_layout.setContentsMargins(0, 0, 0, 0)
            page_layout.setSpacing(14)
            page.setVisible(key == "overview")
            self.content_layout.addWidget(page)
            self.groups[key] = page
        self._active_group = "overview"

        self._build_hero()
        self._build_metrics()
        self._active_group = "performance"
        self._build_chart()
        self._build_temperature()
        self._active_group = "storage"
        self._build_disks()
        self._active_group = "info"
        self._build_info()
        self._active_group = "overview"
        # 每组末尾留一段弹簧：卡片按内容取高，不被滚动视口强行拉长
        for page in self.groups.values():
            page.layout().addStretch(1)

        self.overlay = ScanOverlay(self)
        self.overlay.setGeometry(self.rect())

        # 60fps 动画时钟与 1s 采样：创建但不启动，等页面真正可见再跑（set_live）
        self.anim_timer = QTimer(self)
        # 30fps 已足够让描边动画看起来连续；60fps 在这个页面上是纯功耗，
        # 尤其风扇转速/实时曲线本身只每秒采一次。
        self.anim_timer.setInterval(33)
        self.anim_timer.timeout.connect(self._animate)

        self.sample_timer = QTimer(self)
        self.sample_timer.setInterval(1000)
        self.sample_timer.timeout.connect(self._sample)

        self._live = False
        self._retired_workers: List[TempWorker] = []

        # 应用退出时收掉扫描/温度线程，避免 "QThread destroyed while running"
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.shutdown)

    # ------------------------------------------------------------------
    # 可见性：隐藏即停表，别为看不见的页面每秒唤醒 60 次
    # ------------------------------------------------------------------

    def set_live(self, live: bool) -> None:
        """页面可见才启动动画时钟、采样与温度线程；隐藏时全停。"""
        live = bool(live)
        if live == self._live:
            return
        self._live = live
        if live:
            self.anim_timer.start()
            self.sample_timer.start()
            self._sample()  # 立刻给一帧真实读数，别让仪表空等一秒
            self._start_temp_worker()
        else:
            self.anim_timer.stop()
            self.sample_timer.stop()
            self._stop_temp_worker()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.set_live(True)

    def hideEvent(self, event) -> None:  # noqa: N802
        self.set_live(False)
        super().hideEvent(event)

    def _start_temp_worker(self) -> None:
        if self._temp_worker is not None:
            return
        worker = TempWorker(self)
        worker.temperatures.connect(self._on_temperatures)
        worker.finished.connect(worker.deleteLater)
        self._temp_worker = worker
        worker.start()

    def _stop_temp_worker(self) -> None:
        """离开页面：只发停止信号，不等线程——探测可能正卡在 PowerShell 上。"""
        worker = self._temp_worker
        if worker is None:
            return
        self._temp_worker = None
        self._retired_workers.append(worker)
        worker.finished.connect(lambda w=worker: self._forget_worker(w))
        worker.request_stop()

    def _forget_worker(self, worker: TempWorker) -> None:
        if worker in self._retired_workers:
            self._retired_workers.remove(worker)

    def shutdown(self) -> None:
        """退出时收掉所有后台线程；自检/强制退出也走这里。"""
        self.set_live(False)
        worker = self._worker
        self._worker = None
        if worker is not None:
            worker.stop()
        self._shutdown_temp_worker()

    def _shutdown_temp_worker(self) -> None:
        """退出时有限等待，保证 QThread 不是"运行中被析构"。"""
        pending = [self._temp_worker] if self._temp_worker is not None else []
        pending.extend(self._retired_workers)
        self._temp_worker = None
        self._retired_workers.clear()
        for worker in pending:
            worker.stop()
        # 仍卡在 PowerShell 里的线程保留引用：摘掉引用会让它在运行中被析构，
        # Qt 会直接抛 "QThread destroyed while running"，比多留一个对象危险得多
        self._retired_workers.extend(worker for worker in pending if worker.isRunning())

    # ------------------------------------------------------------------
    # 界面构建
    # ------------------------------------------------------------------

    def _card(self, title: str, meta: str = "") -> QFrame:
        """统一卡片：标题行（左标题 13px semibold · 右 meta 11px tertiary）+ 内容。"""
        p = Theme.palette()
        card = QFrame()
        card.setObjectName("hwCard")
        card.setStyleSheet(
            f"QFrame#hwCard {{ background:{p.surface}; border:1px solid {p.border}; "
            "border-radius:14px; }"
        )
        layout = QVBoxLayout(card)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)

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

        self.groups[self._active_group].layout().addWidget(card)
        card._meta_label = meta_label  # type: ignore[attr-defined]
        card._title_label = title_label  # type: ignore[attr-defined]
        return card

    def _switch_group(self, index: int) -> None:
        """切换分组：只留一页可见，并把滚动位置拉回顶部。"""
        index = max(0, min(index, len(self.GROUP_KEYS) - 1))
        self._active_group = self.GROUP_KEYS[index]
        for key, page in self.groups.items():
            page.setVisible(key == self._active_group)
        self.segment.set_current(index)
        self.scroll.verticalScrollBar().setValue(0)

    def _build_hero(self) -> None:
        p = Theme.palette()
        hero = QFrame()
        hero.setObjectName("hwCard")
        hero.setMinimumHeight(120)
        hero.setStyleSheet(
            f"QFrame#hwCard {{ background:{p.surface}; border:1px solid {p.border}; "
            "border-radius:14px; }"
        )
        layout = QHBoxLayout(hero)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(16)

        badge = QLabel()
        badge.setFixedSize(54, 54)
        badge.setAlignment(Qt.AlignCenter)
        badge.setPixmap(icon_pixmap(glyph_icon("chip", 26, p.accent), 26))
        badge.setStyleSheet(f"border-radius:14px; background:{p.accent_soft};")
        layout.addWidget(badge)

        text_column = QVBoxLayout()
        text_column.setSpacing(6)
        self.cpu_label = QLabel("正在识别处理器…")
        self.cpu_label.setFont(_font(17, True))
        self.cpu_label.setStyleSheet(f"color:{p.text}; background:transparent;")
        text_column.addWidget(self.cpu_label)
        self.hero_detail = QLabel("等待硬件信息")
        self.hero_detail.setFont(_font(12))
        self.hero_detail.setStyleSheet(f"color:{p.text_secondary}; background:transparent;")
        text_column.addWidget(self.hero_detail)
        layout.addLayout(text_column, 1)

        self.hero_chip = QLabel("本机")
        self.hero_chip.setFont(_font(11, True))
        self.hero_chip.setStyleSheet(
            f"color:{p.accent}; background:{p.accent_soft}; border-radius:11px; padding:5px 12px;"
        )
        self.hero_chip.setMaximumWidth(240)
        layout.addWidget(self.hero_chip, 0, Qt.AlignTop)
        self.groups["overview"].layout().addWidget(hero)

    def _build_metrics(self) -> None:
        card = self._card("实时状态", "每秒采样 · 平滑动画")
        row = QHBoxLayout()
        row.setSpacing(12)
        self.cpu_gauge = GaugeDial("处理器负载", ACCENT_CPU)
        self.memory_gauge = GaugeDial("内存占用", ACCENT_MEMORY)
        # 网络是 0–320 MB/s 的吞吐量（覆盖 2.5GbE），不是百分比：单位与量程都要跟着换
        self.net_gauge = GaugeDial(
            "网络吞吐", ACCENT_NETWORK, maximum=320.0, unit="MB/s", decimals=2
        )
        for gauge in (self.cpu_gauge, self.memory_gauge, self.net_gauge):
            row.addWidget(gauge, 1)
        card.layout().addLayout(row)

    def _build_temperature(self) -> None:
        """温度监控卡片：两枚温度仪表，由 TempWorker 每 5 秒驱动。"""
        self.temp_card = self._card("温度监控", "每 5 秒采样")
        self.temp_meta = self.temp_card._meta_label  # type: ignore[attr-defined]
        row = QHBoxLayout()
        row.setSpacing(12)
        self.cpu_temp_gauge = GaugeDial(
            "处理器温度", ACCENT_CPUTEMP, maximum=110.0, unit="°C", decimals=0
        )
        self.gpu_temp_gauge = GaugeDial(
            "显卡温度", ACCENT_GPUTEMP, maximum=110.0, unit="°C", decimals=0
        )
        for gauge in (self.cpu_temp_gauge, self.gpu_temp_gauge):
            gauge.set_value(0, "检测中…")
            row.addWidget(gauge, 1)
        self.temp_card.layout().addLayout(row)

    def _on_temperatures(self, cpu_temp: float, gpu_temp: float) -> None:
        """温度线程回调：仪表按 0–110°C 直接显示温度，不再伪装成百分比。"""
        self._last_temps = (cpu_temp, gpu_temp)
        for gauge, temp in ((self.cpu_temp_gauge, cpu_temp), (self.gpu_temp_gauge, gpu_temp)):
            if temp > 0:
                gauge.set_value(temp)
            else:
                gauge.set_value(0, "不可用")
        # 图例与曲线同步：采不到的通道置灰，曲线自动断开
        self.cpu_temp_legend.set_available(cpu_temp > 0)
        self.gpu_temp_legend.set_available(gpu_temp > 0)
        self.cpu_temp_legend.set_value(cpu_temp)
        self.gpu_temp_legend.set_value(gpu_temp)
        # 曲线每 5 秒才拿到新温度，直接把当前这一秒的点补齐，看起来才是连续的
        self.sparkline.cpu_temp[-1] = max(0.0, cpu_temp)
        self.sparkline.gpu_temp[-1] = max(0.0, gpu_temp)
        self.sparkline.update()
        if cpu_temp <= 0 and gpu_temp <= 0:
            self.temp_meta.setText("无法读取 · 需管理员权限或 NVIDIA 驱动")
        else:
            self.temp_meta.setText("每 5 秒采样")

    def _build_chart(self) -> None:
        card = self._card("性能曲线", "最近 90 秒 · 点击图例可隐藏曲线")
        self.chart_meta = card._meta_label  # type: ignore[attr-defined]
        head_row = QHBoxLayout()
        head_row.setSpacing(14)
        head_row.addStretch()
        self.cpu_legend = LegendChip("CPU", ACCENT_CPU)
        self.memory_legend = LegendChip("内存", ACCENT_MEMORY)
        self.cpu_temp_legend = LegendChip("CPU 温度", ACCENT_CPUTEMP, "°C")
        self.gpu_temp_legend = LegendChip("GPU 温度", ACCENT_GPUTEMP, "°C")
        self._series_chips = {
            "cpu": self.cpu_legend,
            "memory": self.memory_legend,
            "cpu_temp": self.cpu_temp_legend,
            "gpu_temp": self.gpu_temp_legend,
        }
        for key, chip in self._series_chips.items():
            chip.toggled.connect(lambda active, name=key: self._on_series_toggled(name, active))
            head_row.addWidget(chip, 0, Qt.AlignVCenter)
        self.sparkline = Sparkline()
        card.layout().addLayout(head_row)
        card.layout().addWidget(self.sparkline)

    def _on_series_toggled(self, key: str, active: bool) -> None:
        self.sparkline.visible[key] = active
        self.sparkline.update()

    def _build_disks(self) -> None:
        self.disk_card = self._card("磁盘空间", "")
        self.disk_meta = self.disk_card._meta_label  # type: ignore[attr-defined]
        self.disk_layout = self.disk_card.layout()
        self.disk_bars: List[DiskBar] = []

    def _build_info(self) -> None:
        self.info_card = self._card("系统信息", "本机详情 · 图标与微图表")
        info_host = QWidget()
        self.info_host_layout = QVBoxLayout(info_host)
        self.info_host_layout.setContentsMargins(0, 0, 0, 0)
        self.info_host_layout.setSpacing(0)
        self.info_card.layout().addWidget(info_host)
        self.info_rows: List[QWidget] = []

    def _info(self, glyph: str, label: str, value: str = "", widget: Optional[QWidget] = None) -> None:
        """信息行：图标徽章 + 标签 + 值 / 可视化 widget，行间发丝线。"""
        p = Theme.palette()
        row = InfoRow(glyph, label, value, widget)
        self.info_host_layout.addWidget(row)
        self.info_rows.append(row)

        separator = QFrame()
        separator.setFixedHeight(1)
        separator.setStyleSheet(f"background:{p.separator}; border:none;")
        self.info_host_layout.addWidget(separator)
        self.info_rows.append(separator)

    def _add_section(self, title: str) -> None:
        """信息区分组小标题：小号半粗、宽字距，建立第三级层次。"""
        p = Theme.palette()
        label = QLabel(title)
        label.setFont(_font(10, True))
        label.setStyleSheet(
            f"color:{p.text_tertiary}; background:transparent; letter-spacing:2px;"
        )
        label.setContentsMargins(0, 14, 0, 2)
        self.info_host_layout.addWidget(label)
        self.info_rows.append(label)

    def _clear_info_rows(self) -> None:
        while self.info_host_layout.count():
            item = self.info_host_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self.info_rows.clear()

    # ------------------------------------------------------------------
    # 数据与动画
    # ------------------------------------------------------------------

    def start_scan(self) -> None:
        self.status_pill.set_state("scanning", "正在扫描")
        self.cpu_label.setText("正在识别处理器…")
        self.hero_detail.setText("读取 CPU / 主板 / 显卡信息")
        self.overlay.progress = 0.0
        self.overlay.show()
        self.overlay.raise_()
        self.overlay.setGeometry(self.rect())
        self._scan_started = time.monotonic()
        if self._worker is not None and self._worker.isRunning():
            return
        self._worker = ScanWorker(self)
        self._worker.finished_scan.connect(self._on_scanned)
        self._worker.start()

        # 温度只在页面可见时采集（set_live 负责起停）
        if self._live:
            self._start_temp_worker()

    def _on_scanned(self, snapshot: object) -> None:
        self.snapshot = snapshot if isinstance(snapshot, HardwareSnapshot) else HardwareSnapshot()
        elapsed = time.monotonic() - self._scan_started
        delay = max(0, int((900 - elapsed * 1000)))
        QTimer.singleShot(delay, self._reveal)

    def _reveal(self) -> None:
        self.overlay.hide()
        snapshot = self.snapshot
        if snapshot is None:
            return

        self.cpu_label.setText(snapshot.cpu_name)
        self.hero_detail.setText(
            f"{snapshot.cpu_physical or '?'} 核 {snapshot.cpu_logical or '?'} 线程"
            f"  ·  {snapshot.memory_gb} 内存"
            + (f"  ·  最高 {snapshot.cpu_max_mhz:.0f} MHz" if snapshot.cpu_max_mhz else "")
        )
        self.hero_chip.setText(snapshot.os_name or "本机")

        # 显示器信息由 Qt 直接补齐（分辨率 / 刷新率）
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            geometry = screen.geometry()
            rate = screen.refreshRate()
            snapshot.screen_info = (
                f"{geometry.width()} × {geometry.height()}  @  {rate:.0f} Hz"
                if rate
                else f"{geometry.width()} × {geometry.height()}"
            )

        # 磁盘行整体重建：先彻底移除旧条（扫描会回调两次，防止重复堆叠）
        for bar in self.disk_bars:
            self.disk_layout.removeWidget(bar)
            bar.deleteLater()
        self.disk_bars.clear()
        for disk in snapshot.disks:
            total = disk.get("total", 0) / (1024 ** 3)
            used = disk.get("used", 0) / (1024 ** 3)
            free = max(0.0, total - used)
            bar = DiskBar(
                disk.get("mount", ""),
                disk.get("fstype", ""),
                float(disk.get("percent", 0)),
                f"剩余 {free:.1f} GB  ·  已用 {used:.1f} GB / 共 {total:.1f} GB",
            )
            self.disk_layout.addWidget(bar)
            self.disk_bars.append(bar)
        self.disk_meta.setText(f"共 {len(snapshot.disks)} 个分区")

        # 系统信息行整体重建（每个条目都是独立 widget，可靠清理）
        self._clear_info_rows()
        self._add_section("核心硬件")
        self._info("chip", "处理器", snapshot.cpu_name)
        if snapshot.computer_model:
            self._info("tower", "电脑型号", snapshot.computer_model)
        self._info(
            "gpu",
            "显卡",
            "\n".join(snapshot.gpu_names) if snapshot.gpu_names else "未获取到显卡信息",
        )
        if snapshot.memory_sticks:
            memory_widget = MemoryModules(f"总计 {snapshot.memory_gb}", snapshot.memory_sticks)
            self._info("layers", "内存", widget=memory_widget)
        else:
            self._info("layers", "内存", snapshot.memory_gb)
        self._info("gear", "主板", snapshot.motherboard)
        self._info("bolt", "BIOS", snapshot.bios)

        self._add_section("存储与外设")
        if snapshot.disk_models:
            self._info("drive", "物理磁盘", widget=ChipList(snapshot.disk_models))
        self._info("sound", "声卡", snapshot.audio_device or "未检测到")
        self._info("network", "网卡", snapshot.net_adapter or "未检测到")
        if snapshot.network_ips:
            self._info("network", "网络地址", widget=ChipList(snapshot.network_ips))
        else:
            self._info("network", "网络地址", "未连接网络")
        self._info("monitor", "显示器", snapshot.screen_info or "未知")
        if snapshot.battery:
            self._info("battery", "电池", widget=BatteryBar(snapshot.battery))

        self._add_section("操作系统")
        self._info(
            "book",
            "操作系统",
            f"{snapshot.os_name} {snapshot.os_version} ({snapshot.architecture})",
        )
        if snapshot.install_date:
            self._info("clock", "安装日期", snapshot.install_date)
        self._info("star", "计算机名", snapshot.computer_name)
        self._info("clock", "运行时间", snapshot.uptime_text)
        if snapshot.errors:
            self._info("info", "提示", "；".join(snapshot.errors))

        self.status_pill.set_state("live", "实时采样中")

        # 内容淡入呈现
        effect = QGraphicsOpacityEffect(self.scroll)
        effect.setOpacity(0)
        self.scroll.setGraphicsEffect(effect)
        reveal = QPropertyAnimation(effect, b"opacity", self)
        reveal.setDuration(340)
        reveal.setStartValue(0.0)
        reveal.setEndValue(1.0)
        reveal.finished.connect(lambda: self.scroll.setGraphicsEffect(None))
        reveal.start()

    def _sample(self) -> None:
        metrics = self.sampler.sample()
        self._last_metrics = metrics
        self.cpu_gauge.set_value(
            metrics["cpu"], f"{metrics['cpu_mhz']:.0f} MHz" if metrics["cpu_mhz"] else ""
        )
        memory_used = metrics["memory_used"] / (1024 ** 3)
        self.memory_gauge.set_value(metrics["memory"], f"已用 {memory_used:.1f} GB")
        up_mb = metrics["net_up"] / (1024 ** 2)
        down_mb = metrics["net_down"] / (1024 ** 2)
        # net_up/net_down 已经是字节/秒，这里换算成 MB/s 后直接当吞吐量用；
        # 之前又除了一次 1024**2，导致读数永远接近 0
        self.net_gauge.set_value(
            max(up_mb, down_mb), f"↑ {up_mb:.2f}   ↓ {down_mb:.2f} MB/s"
        )
        self.sparkline.push(metrics["cpu"], metrics["memory"], *self._last_temps)
        self.cpu_legend.set_value(metrics["cpu"])
        self.memory_legend.set_value(metrics["memory"])

    def _animate(self) -> None:
        self.cpu_gauge.tick()
        self.memory_gauge.tick()
        self.net_gauge.tick()
        self.cpu_temp_gauge.tick()
        self.gpu_temp_gauge.tick()
        self.sparkline.tick()
        self.status_pill.tick()
        for bar in self.disk_bars:
            bar.tick()
        if self.overlay.isVisible():
            self.overlay.tick()

    # ------------------------------------------------------------------
    # 报告导出
    # ------------------------------------------------------------------

    def _export_report(self) -> None:
        """导出检测报告：默认生成可分享的图文长图，也可选纯文本。"""
        snapshot = self.snapshot
        if snapshot is None:
            self.reportSaved.emit("尚未完成硬件扫描，请稍后再试", False)
            return
        stem = f"硬件检测报告_{datetime.now():%Y%m%d_%H%M%S}"
        path, selected = QFileDialog.getSaveFileName(
            self,
            "导出硬件检测报告",
            f"{stem}.png",
            "PNG 长图 (*.png);;文本报告 (*.txt)",
        )
        if not path:
            return
        suffix = Path(path).suffix.lower()
        if suffix not in (".png", ".txt"):
            suffix = ".txt" if "txt" in selected.lower() else ".png"
            path = f"{path}{suffix}"
        try:
            if suffix == ".png":
                ok, message = save_report_image(
                    path, snapshot, self._last_metrics, self._last_temps
                )
                self.reportSaved.emit(path if ok else message, ok)
                return
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("\n".join(self._report_lines(snapshot)) + "\n")
            self.reportSaved.emit(path, True)
        except Exception as exc:  # 磁盘只读 / 路径非法等
            self.reportSaved.emit(f"导出失败：{exc}", False)

    def _report_lines(self, s: HardwareSnapshot) -> List[str]:
        """组装对齐排版的纯文本报告。"""
        lines: List[str] = [
            "黄拉丁工具箱 · 硬件检测报告",
            f"生成时间：{datetime.now():%Y-%m-%d %H:%M:%S}",
            "=" * 48,
            "",
            "【核心硬件】",
            f"  处理器　{s.cpu_name}",
            f"  核心线程　{s.cpu_physical} 核 {s.cpu_logical} 线程"
            + (f"　最高 {s.cpu_max_mhz:.0f} MHz" if s.cpu_max_mhz else ""),
        ]
        if s.computer_model:
            lines.append(f"  电脑型号　{s.computer_model}")
        gpu_text = "；".join(s.gpu_names) if s.gpu_names else "未获取到"
        lines.append(f"  显卡　{gpu_text}")
        lines.append(f"  内存　{s.memory_gb}")
        for stick in s.memory_sticks:
            lines.append(f"    内存条　{stick}")
        lines.append(f"  主板　{s.motherboard}")
        lines.append(f"  BIOS　{s.bios}")

        lines += ["", "【存储与外设】"]
        for model in s.disk_models:
            lines.append(f"  物理磁盘　{model}")
        lines.append(f"  声卡　{s.audio_device or '未检测到'}")
        lines.append(f"  网卡　{s.net_adapter or '未检测到'}")
        for ip in s.network_ips:
            lines.append(f"  网络地址　{ip}")
        lines.append(f"  显示器　{s.screen_info or '未知'}")
        if s.battery:
            lines.append(f"  电池　{s.battery}")

        lines += [
            "",
            "【操作系统】",
            f"  系统　{s.os_name} {s.os_version} ({s.architecture})",
        ]
        if s.install_date:
            lines.append(f"  安装日期　{s.install_date}")
        lines.append(f"  计算机名　{s.computer_name}")
        lines.append(f"  运行时间　{s.uptime_text}")

        lines += ["", "【磁盘分区】"]
        if s.disks:
            for disk in s.disks:
                total = disk.get("total", 0) / (1024 ** 3)
                used = disk.get("used", 0) / (1024 ** 3)
                lines.append(
                    f"  {disk.get('mount', '?')}　已用 {disk.get('percent', 0):.0f}%"
                    f"　（{used:.1f} / {total:.1f} GB，{disk.get('fstype', '')}）"
                )
        else:
            lines.append("  未获取到分区信息")

        lines += ["", "【导出时实时状态】"]
        m = self._last_metrics
        cpu_temp, gpu_temp = self._last_temps
        lines.append(
            f"  处理器负载 {m.get('cpu', 0):.0f}%　内存占用 {m.get('memory', 0):.0f}%"
        )
        lines.append(
            f"  网络　↑ {m.get('net_up', 0) / 1024:.1f}  ↓ {m.get('net_down', 0) / 1024:.1f} KB/s"
        )
        cpu_temp_text = f"{cpu_temp:.0f} °C" if cpu_temp > 0 else "不可用"
        gpu_temp_text = f"{gpu_temp:.0f} °C" if gpu_temp > 0 else "不可用"
        lines.append(f"  温度　处理器 {cpu_temp_text}　显卡 {gpu_temp_text}")
        if s.errors:
            lines += ["", "【提示】", f"  {"；".join(s.errors)}"]
        lines += ["", "-" * 48, "本报告由黄拉丁工具箱自动生成"]
        return lines

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self.overlay is not None:
            self.overlay.setGeometry(self.rect())

    def refresh(self) -> None:
        p = Theme.palette()
        self.title_label.setStyleSheet(f"color:{p.text}; background:transparent;")
        self.cpu_label.setStyleSheet(f"color:{p.text}; background:transparent;")
        self.hero_detail.setStyleSheet(f"color:{p.text_secondary}; background:transparent;")
        for card in self.findChildren(QFrame):
            if card.objectName() == "hwCard":
                card.setStyleSheet(
                    f"QFrame#hwCard {{ background:{p.surface}; "
                    f"border:1px solid {p.border}; border-radius:14px; }}"
                )
        # 卡片标题与 meta 文字：切主题时必须跟着换色，否则浅色主题的深色字会糊进深色底
        for label in self.findChildren(QLabel):
            if label.objectName() == "cardTitle":
                label.setStyleSheet(f"color:{p.text}; background:transparent;")
            elif label.objectName() == "cardMeta":
                label.setStyleSheet(f"color:{p.text_tertiary}; background:transparent;")
        for row in self.info_rows:
            if isinstance(row, InfoRow):
                row.refresh()
        self.update()
