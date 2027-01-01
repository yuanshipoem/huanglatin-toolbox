"""使用记录的统计报表页：把「启动次数 / 使用时长 / 活跃时段」讲成一张可读的报表。

布局顺序即阅读顺序：先给三个总量（启动、时长、用到的工具数），再往下
逐级细分——最常使用 Top 5、近 14 天活跃度、最近动态。每块都只回答一个问题，
不做无意义的花活。
"""

from __future__ import annotations

import time
from typing import List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.agents.activity import EVENT_LABELS, AgentActivityLog, AgentActivityReport
from core.models import ActivityReport, Catalog
from core.sprite import SpriteTracker

from .theme import app_font, Theme, glyph_icon, icon_pixmap

TIER_COLORS = ("#F0A32E", "#A1A1A6", "#C08A5A")  # 金 / 银 / 铜，第四名起用中性色
PERIOD_LABELS = (("week", "本周"), ("month", "本月"), ("all", "全部"))


def _font(size: int, bold: bool = False) -> QFont:
    return app_font(size, bold)


def _duration(seconds: float) -> str:
    """秒数说成人话：小时 + 分钟；不满一分钟给秒。"""
    seconds = max(0.0, float(seconds))
    if seconds < 60:
        return f"{int(seconds)} 秒"
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"{minutes} 分钟"
    hours, remain = divmod(minutes, 60)
    if hours < 24:
        return f"{hours} 小时 {remain} 分" if remain else f"{hours} 小时"
    days, hours = divmod(hours, 24)
    return f"{days} 天 {hours} 小时" if hours else f"{days} 天"


def _clock(timestamp: float) -> str:
    """绝对时间：今天 / 昨天 / 月-日 + 时分。"""
    if not timestamp:
        return "--"
    moment = time.localtime(timestamp)
    now = time.localtime()
    same_day = (moment.tm_year, moment.tm_yday) == (now.tm_year, now.tm_yday)
    yesterday = time.localtime(time.time() - 86400)
    is_yesterday = (moment.tm_year, moment.tm_yday) == (yesterday.tm_year, yesterday.tm_yday)
    prefix = "今天" if same_day else "昨天" if is_yesterday else time.strftime("%m-%d", moment)
    return f"{prefix} {time.strftime('%H:%M', moment)}"


def _short_duration(seconds: float) -> str:
    """柱状图上的紧凑时长：秒 / 分 / 小时，不占地方。"""
    seconds = max(0.0, float(seconds))
    if seconds < 60:
        return f"{int(seconds)}s"
    if seconds < 3600:
        return f"{seconds / 60:.0f}m"
    return f"{seconds / 3600:.1f}h"


def _minutes_text(minutes: float) -> str:
    """把分钟数说成人话，0 分钟时别显示成「0 秒」。"""
    minutes = max(0, int(round(float(minutes))))
    if minutes < 60:
        return f"{minutes} 分钟"
    hours, remain = divmod(minutes, 60)
    return f"{hours} 小时 {remain} 分" if remain else f"{hours} 小时"


def _short_words(count: int) -> str:
    """柱状图上的紧凑字数：字 / k / 万，不占地方。"""
    count = max(0, int(count))
    if count >= 10000:
        return f"{count / 10000:.1f}万"
    if count >= 1000:
        return f"{count / 1000:.1f}k"
    return f"{count}字"


# ---------------------------------------------------------------------------
# 紧凑空态
# ---------------------------------------------------------------------------


class InlineEmptyHint(QWidget):
    """报表卡片没有数据时的单行引导：保留标题，但不再铺开整套空图表。"""

    def __init__(self, glyph: str, title: str, hint: str, parent=None):
        super().__init__(parent)
        self.glyph = glyph
        self.title = title
        self.hint = hint
        self.setFixedHeight(64)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAccessibleName(f"{title}。{hint}")

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        body = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(p.surface_alt))
        painter.drawRoundedRect(body, 10, 10)

        badge = QRectF(16, (self.height() - 28) / 2, 28, 28)
        painter.setBrush(QColor(p.accent_soft))
        painter.drawRoundedRect(badge, 8, 8)
        painter.drawPixmap(
            QPointF(badge.center().x() - 7.5, badge.center().y() - 7.5),
            icon_pixmap(glyph_icon(self.glyph, 15, p.accent), 15),
        )

        text_width = max(80, self.width() - 72)
        painter.setFont(_font(12, True))
        painter.setPen(QColor(p.text_secondary))
        painter.drawText(QRectF(56, 10, text_width, 20), Qt.AlignLeft | Qt.AlignVCenter, self.title)

        painter.setFont(_font(10))
        painter.setPen(QColor(p.text_tertiary))
        hint = QFontMetrics(_font(10)).elidedText(self.hint, Qt.ElideRight, text_width)
        painter.drawText(QRectF(56, 31, text_width, 18), Qt.AlignLeft | Qt.AlignVCenter, hint)
        painter.end()


# ---------------------------------------------------------------------------
# 总量卡片
# ---------------------------------------------------------------------------


class StatTile(QFrame):
    """一个总量指标：图标 + 标签 + 大字数值 + 注解。"""

    def __init__(self, glyph: str, label: str, accent: str, parent=None):
        super().__init__(parent)
        self.glyph = glyph
        self.label = label
        self.accent = accent
        self.value_text = "--"
        self.sub_text = ""
        self.setMinimumHeight(96)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_value(self, value: str, sub: str = "") -> None:
        self.value_text = value
        self.sub_text = sub
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        body = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(QColor(p.border), 1))
        painter.setBrush(QColor(p.surface))
        painter.drawRoundedRect(body, 14, 14)

        # 图标
        badge = QRectF(18, 20, 26, 26)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(p.accent_soft))
        painter.drawRoundedRect(badge, 8, 8)
        painter.drawPixmap(
            QPointF(badge.center().x() - 7, badge.center().y() - 7),
            icon_pixmap(glyph_icon(self.glyph, 14, self.accent), 14),
        )

        painter.setFont(_font(11))
        painter.setPen(QColor(p.text_secondary))
        painter.drawText(QRectF(54, 22, self.width() - 70, 22), Qt.AlignLeft | Qt.AlignVCenter, self.label)

        painter.setFont(_font(24, True))
        painter.setPen(QColor(p.text))
        painter.drawText(
            QRectF(18, 50, self.width() - 36, 30), Qt.AlignLeft | Qt.AlignVCenter, self.value_text
        )

        if self.sub_text:
            painter.setFont(_font(10))
            painter.setPen(QColor(p.text_tertiary))
            painter.drawText(
                QRectF(18, 78, self.width() - 36, 16),
                Qt.AlignLeft | Qt.AlignVCenter,
                QFontMetrics(_font(10)).elidedText(
                    self.sub_text, Qt.ElideRight, max(10, self.width() - 36)
                ),
            )
        painter.end()


# ---------------------------------------------------------------------------
# Top 5 排行
# ---------------------------------------------------------------------------


class RankRow(QWidget):
    """一行排行：名次圆点 + 名称/分类 + 使用占比条 + 次数与时长。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rank = 0
        self.name = ""
        self.category = ""
        self.count = 0
        self.seconds = 0.0
        self.ratio = 0.0
        self.setFixedHeight(56)

    def set_data(self, rank: int, name: str, category: str, count: int, seconds: float, ratio: float) -> None:
        self.rank = rank
        self.name = name
        self.category = category
        self.count = count
        self.seconds = seconds
        self.ratio = max(0.02, min(1.0, ratio))
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        # 名次
        circle = QRectF(0, 8, 24, 24)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(TIER_COLORS[self.rank - 1]) if self.rank <= 3 else QColor(p.surface_alt))
        painter.drawEllipse(circle)
        painter.setFont(_font(11, True))
        painter.setPen(QColor("#FFFFFF" if self.rank <= 3 else p.text_secondary))
        painter.drawText(circle, Qt.AlignCenter, str(self.rank))

        # 名称 + 分类
        painter.setFont(_font(12, True))
        painter.setPen(QColor(p.text))
        metrics = QFontMetrics(_font(12, True))
        name = metrics.elidedText(self.name, Qt.ElideRight, max(60, self.width() - 300))
        painter.drawText(QRectF(34, 4, self.width() - 300, 22), Qt.AlignLeft | Qt.AlignVCenter, name)
        if self.category:
            painter.setFont(_font(10))
            painter.setPen(QColor(p.text_tertiary))
            painter.drawText(
                QRectF(34, 24, self.width() - 300, 18), Qt.AlignLeft | Qt.AlignVCenter, self.category
            )

        # 占比条
        track = QRectF(34, 46, max(40, self.width() - 240), 4)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(p.surface_alt))
        painter.drawRoundedRect(track, 2, 2)
        fill = QRectF(track)
        fill.setWidth(max(4.0, track.width() * self.ratio))
        gradient = QLinearGradient(fill.topLeft(), fill.topRight())
        gradient.setColorAt(0.0, QColor(p.accent))
        gradient.setColorAt(1.0, QColor(p.accent).lighter(135))
        painter.setBrush(gradient)
        painter.drawRoundedRect(fill, 2, 2)

        # 右侧数值
        painter.setFont(_font(12, True))
        painter.setPen(QColor(p.text))
        painter.drawText(
            QRectF(self.width() - 196, 8, 90, 22), Qt.AlignRight | Qt.AlignVCenter, f"{self.count} 次"
        )
        painter.setFont(_font(10))
        painter.setPen(QColor(p.text_tertiary))
        painter.drawText(
            QRectF(self.width() - 196, 28, 196, 18),
            Qt.AlignRight | Qt.AlignVCenter,
            _duration(self.seconds) if self.seconds else "时长未记录",
        )
        painter.end()


# ---------------------------------------------------------------------------
# 近 14 天柱状图
# ---------------------------------------------------------------------------


class DayBars(QWidget):
    """逐日启动次数柱状图：今天在最右，最高的一天标注数值。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.data: List[Tuple[str, float]] = []
        self.value_text = str  # 峰值标注格式；忙碌秒数时换成 _short_duration
        self.empty_title = "近段时间还没有启动记录"
        self.empty_hint = "双击任意工具卡片，活跃度就会出现在这里"
        self.setMinimumHeight(150)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_empty_text(self, title: str, hint: str = "") -> None:
        self.empty_title = title
        self.empty_hint = hint
        self.update()

    def set_data(
        self,
        data: List[Tuple[str, float]],
        value_text=None,
    ) -> None:
        self.data = list(data or [])
        if value_text is not None:
            self.value_text = value_text
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        empty = not self.data or all(count <= 0 for _day, count in self.data)
        if empty:
            # 全空时画一条引导，别用一排 2px 的假柱子冒充「图表」
            mid = self.height() / 2.0
            painter.setPen(QColor(p.text_secondary))
            painter.setFont(_font(12))
            painter.drawText(
                QRectF(0, mid - 22, self.width(), 20), Qt.AlignCenter, self.empty_title
            )
            painter.setPen(QColor(p.text_tertiary))
            painter.setFont(_font(10))
            if self.empty_hint:
                painter.drawText(
                    QRectF(0, mid + 2, self.width(), 18),
                    Qt.AlignCenter,
                    self.empty_hint,
                )
            painter.end()
            return

        label_height = 20
        plot = QRectF(6, 22, self.width() - 12, self.height() - label_height - 26)
        peak = max(1, max(count for _day, count in self.data))
        slot = plot.width() / len(self.data)
        bar_width = min(20.0, slot * 0.52)
        peak_index = max(range(len(self.data)), key=lambda index: self.data[index][1])

        # 基线
        painter.setPen(QPen(QColor(p.separator), 1))
        painter.drawLine(QPointF(plot.left(), plot.bottom()), QPointF(plot.right(), plot.bottom()))

        painter.setFont(_font(10, True))
        for index, (day, count) in enumerate(self.data):
            center = plot.left() + slot * (index + 0.5)
            is_today = index == len(self.data) - 1
            if count > 0:
                height = plot.height() * (count / peak)
                bar_height = max(height, 2.0)
                rect = QRectF(
                    center - bar_width / 2, plot.bottom() - bar_height, bar_width, bar_height
                )
                color = QColor(p.accent)
                if not is_today:
                    color.setAlpha(120)
                painter.setPen(Qt.NoPen)
                painter.setBrush(color)
                painter.drawRoundedRect(rect, bar_width / 2.4, bar_width / 2.4)

            if index == peak_index and count:
                painter.setPen(QColor(p.text))
                painter.drawText(
                    QRectF(center - 40, rect.top() - 20, 80, 16),
                    Qt.AlignCenter,
                    self.value_text(count),
                )

            if index % 2 == 0 or is_today:
                painter.setFont(_font(9))
                painter.setPen(QColor(p.text_tertiary))
                painter.drawText(
                    QRectF(center - 22, plot.bottom() + 4, 44, 16),
                    Qt.AlignCenter,
                    day[5:],
                )
                painter.setFont(_font(10, True))
        painter.end()


# ---------------------------------------------------------------------------
# 最近动态
# ---------------------------------------------------------------------------


class RecentRow(QWidget):
    """一行动态：时间 + 工具名 + 分类胶囊。"""

    def __init__(self, timestamp: float, name: str, category: str, parent=None):
        super().__init__(parent)
        self.timestamp = timestamp
        self.name = name
        self.category = category
        self.setFixedHeight(38)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        painter.setFont(_font(10))
        painter.setPen(QColor(p.text_tertiary))
        painter.drawText(QRectF(0, 0, 96, self.height()), Qt.AlignLeft | Qt.AlignVCenter, _clock(self.timestamp))

        painter.setFont(_font(12))
        painter.setPen(QColor(p.text))
        metrics = QFontMetrics(_font(12))
        name = metrics.elidedText(self.name, Qt.ElideRight, max(60, self.width() - 240))
        painter.drawText(QRectF(104, 0, self.width() - 240, self.height()), Qt.AlignLeft | Qt.AlignVCenter, name)

        if self.category:
            chip_font = _font(10)
            painter.setFont(chip_font)
            width = QFontMetrics(chip_font).horizontalAdvance(self.category) + 16
            chip = QRectF(self.width() - width, (self.height() - 20) / 2, width, 20)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(p.surface_alt))
            painter.drawRoundedRect(chip, 10, 10)
            painter.setPen(QColor(p.text_secondary))
            painter.drawText(chip, Qt.AlignCenter, self.category)
        painter.end()


# ---------------------------------------------------------------------------
# Agent 活动统计
# ---------------------------------------------------------------------------


class AgentMetricStrip(QWidget):
    """一条三指标的紧凑统计条：默认是会话数 / 完成任务 / 忙碌时长，
    也允许传入别的三项标签（Word 写作卡片复用）。"""

    def __init__(self, parent=None, labels: Optional[Tuple[str, ...]] = None):
        super().__init__(parent)
        self.values = ("--", "--", "--")
        self.labels = labels or ("会话", "完成任务", "忙碌时长")
        self.setFixedHeight(74)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_data(self, sessions: str, completed: str, busy: str) -> None:
        self.values = (sessions, completed, busy)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(p.surface_alt))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)

        labels = self.labels
        colors = (p.accent, "#44A860", "#F0A32E")
        slot = self.width() / 3.0
        for index, (label, value, color) in enumerate(zip(labels, self.values, colors)):
            left = slot * index
            if index:
                painter.setPen(QPen(QColor(p.separator), 1))
                painter.drawLine(QPointF(left, 14), QPointF(left, self.height() - 14))
                painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(QRectF(left + 18, 22, 4, 15), 2, 2)
            painter.setFont(_font(10))
            painter.setPen(QColor(p.text_tertiary))
            painter.drawText(
                QRectF(left + 30, 16, max(20, slot - 46), 20),
                Qt.AlignLeft | Qt.AlignVCenter,
                label,
            )
            painter.setFont(_font(20, True))
            painter.setPen(QColor(p.text))
            painter.drawText(
                QRectF(left + 18, 36, max(20, slot - 36), 26),
                Qt.AlignLeft | Qt.AlignVCenter,
                value,
            )
        painter.end()


class ProviderChips(QWidget):
    """来源分布：一小排胶囊，直接看出 WorkBuddy / Harness 各占多少。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.items: List[Tuple[str, int]] = []
        self.setFixedHeight(28)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_data(self, items: List[Tuple[str, int]]) -> None:
        self.items = list(items or [])
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if not self.items:
            return
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setFont(_font(10))
        metrics = QFontMetrics(_font(10))
        x = 0.0
        for index, (name, count) in enumerate(self.items):
            text = f"{name}  {count}"
            width = metrics.horizontalAdvance(text) + 20
            if x + width > self.width():
                break
            chip = QRectF(x, 3, width, 21)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(p.accent_soft if index == 0 else p.surface_alt))
            painter.drawRoundedRect(chip, 10, 10)
            painter.setPen(QColor(p.accent if index == 0 else p.text_secondary))
            painter.drawText(chip, Qt.AlignCenter, text)
            x += width + 8
        painter.end()


class AgentEventRow(QWidget):
    """一行 agent 动态：时间 + 会话名 + 事件胶囊。"""

    def __init__(self, timestamp: float, title: str, kind: str, parent=None):
        super().__init__(parent)
        self.timestamp = timestamp
        self.title = title
        self.kind = kind
        self.setFixedHeight(30)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        painter.setFont(_font(10))
        painter.setPen(QColor(p.text_tertiary))
        painter.drawText(QRectF(0, 0, 84, self.height()), Qt.AlignLeft | Qt.AlignVCenter, _clock(self.timestamp))

        painter.setFont(_font(11))
        painter.setPen(QColor(p.text))
        name = QFontMetrics(_font(11)).elidedText(
            self.title, Qt.ElideRight, max(40, self.width() - 200)
        )
        painter.drawText(QRectF(92, 0, self.width() - 200, self.height()), Qt.AlignLeft | Qt.AlignVCenter, name)

        label = EVENT_LABELS.get(self.kind, self.kind)
        chip_font = _font(10)
        painter.setFont(chip_font)
        width = QFontMetrics(chip_font).horizontalAdvance(label) + 18
        chip = QRectF(self.width() - width, 5, width, 20)
        done = self.kind == "done"
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(p.accent_soft if done else p.surface_alt))
        painter.drawRoundedRect(chip, 10, 10)
        painter.setPen(QColor(p.accent if done else p.text_secondary))
        painter.drawText(chip, Qt.AlignCenter, label)
        painter.end()


class WordDocRow(QWidget):
    """一行 Word 写作明细：文档名 + 当前总字数 + 累计新增字数。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.name = ""
        self.words = 0
        self.gain_words = 0
        self.setFixedHeight(42)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_data(self, name: str, words: int, gain_words: int = 0) -> None:
        self.name = name
        self.words = int(words)
        self.gain_words = int(gain_words)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        badge = QRectF(0, 8, 26, 26)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(p.accent_soft))
        painter.drawRoundedRect(badge, 8, 8)
        painter.drawPixmap(
            QPointF(badge.center().x() - 7, badge.center().y() - 7),
            icon_pixmap(glyph_icon("edit", 14, p.accent), 14),
        )

        painter.setFont(_font(12))
        painter.setPen(QColor(p.text))
        name_width = max(60, self.width() - 170)
        name = QFontMetrics(_font(12)).elidedText(self.name, Qt.ElideRight, name_width)
        painter.drawText(QRectF(38, 4, name_width, 20), Qt.AlignLeft | Qt.AlignVCenter, name)
        painter.setFont(_font(10))
        painter.setPen(QColor(p.text_tertiary))
        gain_text = f"累计新增 +{self.gain_words:,} 字" if self.gain_words else "尚未新增"
        painter.drawText(QRectF(38, 22, name_width, 16), Qt.AlignLeft | Qt.AlignVCenter, gain_text)

        painter.setFont(_font(12, True))
        painter.setPen(QColor(p.text))
        painter.drawText(
            QRectF(self.width() - 150, 4, 150, 20),
            Qt.AlignRight | Qt.AlignVCenter,
            f"{self.words:,} 字",
        )
        painter.setFont(_font(10))
        painter.setPen(QColor(p.text_tertiary))
        painter.drawText(
            QRectF(self.width() - 150, 22, 150, 16),
            Qt.AlignRight | Qt.AlignVCenter,
            "当前总字数",
        )
        painter.end()


# ---------------------------------------------------------------------------
# 主页面
# ---------------------------------------------------------------------------


class ActivityPage(QWidget):
    """使用记录的统计报表页：启动次数、时长与活跃度。"""

    def __init__(
        self,
        catalog: Catalog,
        agent_log: Optional[AgentActivityLog] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.catalog = catalog
        self.agent_log = agent_log
        self.period = "week"
        self.report = ActivityReport()
        self._period_buttons = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(34, 26, 34, 24)
        root.setSpacing(16)

        # ---- 页头 ----
        header = QHBoxLayout()
        header.setSpacing(14)
        self.title_label = QLabel("使用记录")
        self.title_label.setFont(_font(26, True))
        header.addWidget(self.title_label)
        self.meta_label = QLabel("")
        self.meta_label.setFont(_font(11))
        header.addWidget(self.meta_label, 0, Qt.AlignVCenter)
        header.addStretch()

        for key, text in PERIOD_LABELS:
            button = QPushButton(text)
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            button.setFixedHeight(28)
            button.setMinimumWidth(58)
            button.clicked.connect(lambda _checked=False, name=key: self.set_period(name))
            self._period_buttons[key] = button
            header.addWidget(button)

        self.refresh_button = QPushButton(" 刷新")
        self.refresh_button.setObjectName("soft")
        self.refresh_button.setIcon(glyph_icon("refresh", 14))
        self.refresh_button.setFixedHeight(28)
        self.refresh_button.clicked.connect(self.refresh)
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

        self._build_stat_tiles()
        self._build_word_card()
        self._build_agent_card()
        self._build_rank_card()
        self._build_daily_card()
        self._build_recent_card()

        self._style_period_buttons()
        self.set_period("week")

    # ------------------------------------------------------------------
    # 界面构建
    # ------------------------------------------------------------------

    def _card(self, title: str, meta: str = "") -> QFrame:
        p = Theme.palette()
        card = QFrame()
        card.setObjectName("actCard")
        card.setStyleSheet(
            f"QFrame#actCard {{ background:{p.surface}; border:1px solid {p.border}; "
            "border-radius:14px; }"
        )
        layout = QVBoxLayout(card)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)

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

    def _build_stat_tiles(self) -> None:
        row = QHBoxLayout()
        row.setSpacing(14)
        self.launch_tile = StatTile("bolt", "启动次数", "#F0A32E")
        self.time_tile = StatTile("clock", "使用时长", "#0A84FF")
        self.tool_tile = StatTile("grid", "活跃工具", "#5E5CE6")
        for tile in (self.launch_tile, self.time_tile, self.tool_tile):
            row.addWidget(tile, 1)
        self.content_layout.addLayout(row)

    def _build_word_card(self) -> None:
        card = self._card("Word 写作", "只统计工具箱里的文档")
        self.word_meta = card._meta_label  # type: ignore[attr-defined]
        layout = card.layout()

        self.word_metrics = AgentMetricStrip(
            labels=("本期新增", "写作时长", "Word 文档")
        )
        layout.addWidget(self.word_metrics)
        self.word_empty_hint = InlineEmptyHint(
            "edit",
            "还没有 Word 写作记录",
            "导入 .docx / .odt / .txt / .md 文档并开始写作后，这里会汇总新增字数与写作时长",
        )
        layout.addWidget(self.word_empty_hint)

        self.word_bars_label = QLabel("近 14 天每日新增字数")
        self.word_bars_label.setObjectName("cardMeta")
        self.word_bars_label.setFont(_font(11))
        self.word_bars_label.setStyleSheet(
            f"color:{Theme.palette().text_tertiary}; background:transparent;"
        )
        layout.addWidget(self.word_bars_label)

        self.word_bars = DayBars()
        self.word_bars.setMinimumHeight(118)
        self.word_bars.set_empty_text(
            "还没有 Word 写作记录",
            "把 .docx / .docm / .dotx / .odt / .txt / .md 放进工具箱，新增字数和写作时长会统计在这里",
        )
        layout.addWidget(self.word_bars)

        self.word_top_label = QLabel("常写文档 · 按总字数排序 · 前 3 条")
        self.word_top_label.setObjectName("cardMeta")
        self.word_top_label.setFont(_font(11))
        self.word_top_label.setStyleSheet(
            f"color:{Theme.palette().text_tertiary}; background:transparent;"
        )
        layout.addWidget(self.word_top_label)

        self.word_rows: List[WordDocRow] = []
        for _index in range(3):
            row = WordDocRow()
            layout.addWidget(row)
            self.word_rows.append(row)
        self.word_docs_empty = QLabel("还没有可统计的 Word 文档。")
        self.word_docs_empty.setFont(_font(11))
        self.word_docs_empty.setAlignment(Qt.AlignCenter)
        self.word_docs_empty.setFixedHeight(38)
        layout.addWidget(self.word_docs_empty)

    def _writing_report(self) -> dict:
        """现取 sprite.json：小精灵后台可能刚写过新数据，别用旧缓存。"""
        path = self.catalog.user_path.with_name("sprite.json")
        return SpriteTracker(path).writing_report(self.period)

    def _build_agent_card(self) -> None:
        card = self._card("Agent 活动", "")
        self.agent_meta = card._meta_label  # type: ignore[attr-defined]
        layout = card.layout()

        self.agent_metrics = AgentMetricStrip()
        layout.addWidget(self.agent_metrics)
        self.agent_empty_hint = InlineEmptyHint(
            "clock",
            "还没有 Agent 活动记录",
            "开启会话监视后，这里会汇总会话、完成次数与忙碌时长",
        )
        layout.addWidget(self.agent_empty_hint)

        self.agent_bars = DayBars()
        self.agent_bars.setMinimumHeight(118)
        self.agent_bars.set_empty_text(
            "近段时间还没有忙碌记录",
            "会话出现可计时的忙碌时段后，这里会显示每日分布",
        )
        layout.addWidget(self.agent_bars)

        self.agent_providers = ProviderChips()
        layout.addWidget(self.agent_providers)

        self.agent_recent_host = QWidget()
        self.agent_recent_layout = QVBoxLayout(self.agent_recent_host)
        self.agent_recent_layout.setContentsMargins(0, 0, 0, 0)
        self.agent_recent_layout.setSpacing(0)
        layout.addWidget(self.agent_recent_host)
        self.agent_recent_rows: List[AgentEventRow] = []
        self.agent_empty = QLabel("还没有 agent 活动记录。开启会话监视后，这里会统计会话、完成次数与忙碌时长。")
        self.agent_empty.setFont(_font(11))
        self.agent_empty.setAlignment(Qt.AlignCenter)
        self.agent_empty.setFixedHeight(42)
        layout.addWidget(self.agent_empty)

    def _build_rank_card(self) -> None:
        card = self._card("最常使用", "按启动次数排序 · 前 5 名")
        self.rank_meta = card._meta_label  # type: ignore[attr-defined]
        self.rank_rows: List[RankRow] = []
        for _index in range(5):
            item = RankRow()
            card.layout().addWidget(item)
            self.rank_rows.append(item)
        self.rank_empty = QLabel("还没有启动记录。双击任意工具卡片后，这里会自动统计。")
        self.rank_empty.setFont(_font(12))
        self.rank_empty.setAlignment(Qt.AlignCenter)
        self.rank_empty.setFixedHeight(60)
        card.layout().addWidget(self.rank_empty)

    def _build_daily_card(self) -> None:
        card = self._card("近 14 天活跃度", "")
        self.daily_meta = card._meta_label  # type: ignore[attr-defined]
        self.day_bars = DayBars()
        card.layout().addWidget(self.day_bars)

    def _build_recent_card(self) -> None:
        card = self._card("最近动态", "最近 12 次启动")
        self.recent_host = QWidget()
        self.recent_layout = QVBoxLayout(self.recent_host)
        self.recent_layout.setContentsMargins(0, 0, 0, 0)
        self.recent_layout.setSpacing(0)
        card.layout().addWidget(self.recent_host)
        self.recent_rows: List[RecentRow] = []
        self.recent_empty = QLabel("暂无动态。")
        self.recent_empty.setFont(_font(12))
        self.recent_empty.setAlignment(Qt.AlignCenter)
        self.recent_empty.setFixedHeight(48)
        card.layout().addWidget(self.recent_empty)

    # ------------------------------------------------------------------
    # 数据与状态
    # ------------------------------------------------------------------

    def set_period(self, key: str) -> None:
        self.period = key if key in self.catalog.PERIODS else "week"
        for name, button in self._period_buttons.items():
            button.setChecked(name == self.period)
        self.refresh()

    def refresh(self) -> None:
        """重新取数并重建内容，同时按当前主题刷新配色。"""
        self.report = self.catalog.activity_report(self.period)
        report = self.report
        p = Theme.palette()

        self.title_label.setStyleSheet(f"color:{p.text}; background:transparent;")
        self.meta_label.setStyleSheet(f"color:{p.text_tertiary}; background:transparent;")
        self.meta_label.setText(f"统计报表 · {dict(PERIOD_LABELS)[self.period]}")
        for card in self.findChildren(QFrame):
            if card.objectName() == "actCard":
                card.setStyleSheet(
                    f"QFrame#actCard {{ background:{p.surface}; border:1px solid {p.border}; "
                    "border-radius:14px; }"
                )
        # 卡片标题与 meta 文字：切主题时必须跟着换色，否则浅色主题的深色字会糊进深色底
        for label in self.findChildren(QLabel):
            if label.objectName() == "cardTitle":
                label.setStyleSheet(f"color:{p.text}; background:transparent;")
            elif label.objectName() == "cardMeta":
                label.setStyleSheet(f"color:{p.text_tertiary}; background:transparent;")
        for label in (self.rank_empty, self.recent_empty, self.agent_empty, self.word_docs_empty):
            label.setStyleSheet(f"color:{p.text_tertiary}; background:transparent;")
        self._style_period_buttons()

        self.launch_tile.set_value(str(report.launches), self._launch_sub(report))
        self.time_tile.set_value(_duration(report.seconds), "按工具运行时长累计")
        self.tool_tile.set_value(str(report.tools_used), f"清单共 {self.catalog.tool_count} 个工具")

        # Word 写作：来自小精灵成长账本；只统计工具箱里的文档
        word = self._writing_report()
        self.word_metrics.set_data(
            f"+{word['period_words']:,}",
            _minutes_text(word["period_minutes"]),
            str(word["documents"]),
        )
        self.word_bars.set_data(word["daily"], _short_words)
        stage_name = str((word.get("stage") or {}).get("stage_name") or "数码蛋")
        self.word_meta.setText(f"今日 +{word['today_words']:,} 字 · 小精灵 {stage_name}")
        top_docs = word.get("top") or []
        word_daily = word.get("daily") or []
        word_is_empty = (
            not top_docs
            and int(word.get("documents") or 0) == 0
            and not any(int(count or 0) > 0 for _day, count in word_daily)
        )
        self.word_empty_hint.setVisible(word_is_empty)
        self.word_metrics.setVisible(not word_is_empty)
        self.word_bars_label.setVisible(not word_is_empty)
        self.word_bars.setVisible(not word_is_empty)
        for index, row in enumerate(self.word_rows):
            if not word_is_empty and index < len(top_docs):
                name, words, gain = top_docs[index]
                row.set_data(name, words, gain)
                row.show()
            else:
                row.hide()
        self.word_top_label.setVisible(not word_is_empty and bool(top_docs))
        self.word_docs_empty.setVisible(not word_is_empty and not top_docs)

        # Agent 活动：会话 / 完成 / 忙碌时长 + 逐日分布 + 来源 + 最近动态
        agent = (
            self.agent_log.report(self.period)
            if self.agent_log is not None
            else AgentActivityReport()
        )
        agent_has_activity = bool(
            agent.sessions
            or agent.completed
            or agent.busy_seconds > 0
            or agent.providers
            or agent.recent
            or any(count > 0 for _day, count in agent.daily)
        )
        self.agent_empty_hint.setVisible(not agent_has_activity)
        self.agent_metrics.setVisible(agent_has_activity)
        self.agent_bars.setVisible(agent_has_activity)
        self.agent_providers.setVisible(agent_has_activity and bool(agent.providers))
        self.agent_recent_host.setVisible(agent_has_activity)
        self.agent_metrics.set_data(
            str(agent.sessions), str(agent.completed), _duration(agent.busy_seconds)
        )
        self.agent_bars.set_data(agent.daily, _short_duration)
        self.agent_providers.set_data(agent.providers)
        self.agent_meta.setText("会话快照自动汇总" if agent.sessions else "等待会话数据")
        for row in self.agent_recent_rows:
            self.agent_recent_layout.removeWidget(row)
            row.setParent(None)  # 先摘掉再回收，否则旧行会继续画在卡片上
            row.deleteLater()
        self.agent_recent_rows.clear()
        for ts, title, kind in agent.recent:
            row = AgentEventRow(ts, title, kind)
            self.agent_recent_layout.addWidget(row)
            self.agent_recent_rows.append(row)
        self.agent_empty.setText(
            "最近还没有可显示的动态。" if agent_has_activity else "还没有 Agent 活动记录。"
        )
        self.agent_empty.setVisible(agent_has_activity and not agent.recent)

        # Top 5
        peak = max([count for _n, _c, count, _s in report.top] + [1])
        for index, row in enumerate(self.rank_rows):
            if index < len(report.top):
                name, category, count, seconds = report.top[index]
                row.set_data(index + 1, name, category, count, seconds, count / peak)
                row.show()
            else:
                row.hide()
        self.rank_empty.setVisible(not report.top)
        total_days = len(report.daily)
        self.day_bars.set_data(report.daily)

        # 活跃度
        total = sum(count for _day, count in report.daily)
        busiest = max(report.daily, key=lambda item: item[1]) if report.daily else ("", 0)
        if total:
            self.daily_meta.setText(
                f"共 {total} 次 · 最活跃 {busiest[0][5:]}（{busiest[1]} 次）"
            )
        else:
            self.daily_meta.setText(f"近 {total_days} 天暂无启动")

        # 最近动态
        for row in self.recent_rows:
            self.recent_layout.removeWidget(row)
            row.setParent(None)  # 先摘掉再回收，否则旧行会继续画在卡片上
            row.deleteLater()
        self.recent_rows.clear()
        for timestamp, name, category in report.recent:
            row = RecentRow(timestamp, name, category)
            self.recent_layout.addWidget(row)
            self.recent_rows.append(row)
        self.recent_empty.setVisible(not report.recent)
        self.update()

    def _launch_sub(self, report: ActivityReport) -> str:
        """启动次数下方的注解：周/月给日均，全部给时间跨度。"""
        days = self.catalog.PERIODS.get(self.period, 0)
        if not days:
            return "全部历史记录"
        if not report.launches:
            return f"近 {days} 天还没有启动记录"
        return f"近 {days} 天 · 日均 {report.launches / days:.1f} 次"

    def _style_period_buttons(self) -> None:
        p = Theme.palette()
        controls = p.control_colors()
        for key, button in self._period_buttons.items():
            checked = key == self.period
            button.setStyleSheet(
                "QPushButton {"
                f"color:{p.accent_text if checked else p.text_secondary};"
                f"background:{controls['primary'] if checked else p.surface_alt};"
                "border:none; border-radius:8px; padding:0 12px; font-size:11px;"
                "}"
                f"QPushButton:hover {{ background:{controls['hover'] if checked else p.surface_hover}; }}"
                f"QPushButton:pressed {{ background:{controls['pressed'] if checked else p.surface_alt}; }}"
            )
