"""使用记录 · 周报：把一周里能确认的活动，排成一页安静、可保存的回顾。"""

from __future__ import annotations

import math
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.weekly import (
    MAX_MESSAGE_CHARS,
    MAX_RESPONSE_CHARS,
    RESPONSE_LABELS,
    WeeklyReportStore,
    format_duration,
    public_headline,
    response_label,
    report_summary,
    shift_week,
    week_bounds,
)

from .theme import Theme, app_font, style_control
from .widgets import SegmentBar
from .weekly_export import WeeklyExportDialog, build_printable_html, render_weekly_image


def _date_cn(day: str) -> str:
    try:
        parsed = time.strptime(day, "%Y-%m-%d")
    except ValueError:
        return day
    return f"{parsed.tm_mon} 月 {parsed.tm_mday} 日"


def _mix(first: Any, second: Any, amount: float) -> QColor:
    """在两种主题色之间取不透明中间色；0 偏 first，1 偏 second。"""
    a = QColor(first)
    b = QColor(second)
    t = max(0.0, min(1.0, float(amount)))
    return QColor(
        round(a.red() + (b.red() - a.red()) * t),
        round(a.green() + (b.green() - a.green()) * t),
        round(a.blue() + (b.blue() - a.blue()) * t),
    )


def _editorial_font(size: float, bold: bool = False) -> QFont:
    """周报的标题与数字用宋体/衬线，区别于操作界面里的无衬线正文。"""
    font = QFont()
    font.setFamilies(["Noto Serif SC", "Source Han Serif SC", "STSong", "SimSun"])
    font.setPixelSize(Theme.px(size))
    font.setWeight(QFont.DemiBold if bold else QFont.Normal)
    return font


def _accent_ink(p) -> str:
    # light / dark / retro 的 accent_on_soft 留空，不能把它直接拼进 QSS。
    return p.accent_on_soft or p.accent


class _AutoHeightPlainTextEdit(QPlainTextEdit):
    """随换行后的实际内容增高；周报里的短留言不在小框里套一层滚动条。"""

    def __init__(self, min_height: int, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._min_height = int(min_height)
        self._fitting_height = False
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFixedHeight(self._min_height)
        self.document().documentLayout().documentSizeChanged.connect(self.refit_height)

    def _content_height(self) -> int:
        document = self.document()
        layout = document.documentLayout()
        block = document.firstBlock()
        text_height = 0.0
        while block.isValid():
            text_height += layout.blockBoundingRect(block).height()
            block = block.next()
        return math.ceil(text_height + 2 * document.documentMargin())

    def refit_height(self, *_args: Any) -> None:
        if self._fitting_height:
            return
        chrome = max(0, self.height() - self.viewport().height())
        target = max(self._min_height, self._content_height() + chrome)
        if target != self.height():
            self._fitting_height = True
            try:
                self.setFixedHeight(target)
            finally:
                self._fitting_height = False
            self.updateGeometry()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.refit_height()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.refit_height()


class RhythmStrip(QWidget):
    """一周七天只标有没有记录，不对每天做深浅评分。"""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._rows: List[Dict[str, Any]] = []
        self.setMinimumHeight(102)
        self.setMaximumHeight(102)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_rows(self, rows: List[Dict[str, Any]]) -> None:
        self._rows = list(rows or [])[:7]
        described = "；".join(
            f"{row.get('weekday', '')}{'有记录' if row.get('active') else '没有记录'}"
            for row in self._rows
        )
        self.setAccessibleName(f"一周节律：{described}")
        self.setToolTip("只为一天有没有记录留下标记，不按多少打分。")
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        count = 7
        col_w = self.width() / count
        line_y = 55.0
        centers: List[float] = []

        # 先铺一条细线，再把“有记录”的日子连起来。没有多少、没有分数。
        for index in range(count):
            centers.append(col_w * (index + 0.5))
        for index in range(count - 1):
            both_active = bool(
                index < len(self._rows)
                and self._rows[index].get("active")
                and index + 1 < len(self._rows)
                and self._rows[index + 1].get("active")
            )
            line_color = QColor(p.accent)
            line_color.setAlpha(105 if both_active else 0)
            if not both_active:
                line_color = QColor(p.separator)
            painter.setPen(QPen(line_color, 1.15))
            painter.drawLine(QPointF(centers[index], line_y), QPointF(centers[index + 1], line_y))

        for index in range(count):
            row = self._rows[index] if index < len(self._rows) else {}
            active = bool(row.get("active"))
            x = index * col_w
            cx = centers[index]

            day_font = app_font(10, True)
            painter.setFont(day_font)
            painter.setPen(QColor(p.text if active else p.text_secondary))
            painter.drawText(
                QRectF(x, 0, col_w, 18), Qt.AlignHCenter | Qt.AlignVCenter, str(row.get("weekday") or "--")
            )

            date_value = str(row.get("date") or "")
            date_text = f"{int(date_value[-2:])}" if date_value[-2:].isdigit() else "·"
            painter.setFont(_editorial_font(19, True))
            painter.setPen(QColor(p.text if active else p.text_tertiary))
            painter.drawText(
                QRectF(x, 18, col_w, 29),
                Qt.AlignHCenter | Qt.AlignVCenter,
                date_text,
            )

            if active:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(p.accent_soft))
                painter.drawEllipse(QPointF(cx, line_y), 9.5, 9.5)
            painter.setPen(Qt.NoPen)
            if active:
                painter.setBrush(QColor(p.accent))
                painter.drawEllipse(QPointF(cx, line_y), 4.2, 4.2)
            else:
                painter.setBrush(QColor(p.surface))
                rim = _mix(p.surface, p.text_secondary, 0.42) if Theme.dark else QColor(p.border)
                painter.setPen(QPen(rim, 1.4))
                painter.drawEllipse(QPointF(cx, line_y), 4.4, 4.4)
            painter.setFont(app_font(9, active))
            painter.setPen(QColor(_accent_ink(p) if active else p.text_tertiary))
            painter.drawText(
                QRectF(x, 73, col_w, 20), Qt.AlignHCenter | Qt.AlignVCenter, "有记录" if active else "—"
            )
        painter.end()


class _QuietWeekMark(QWidget):
    """空状态里的抽象一周：七枚空心圆，不冒充满月记录。"""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFixedSize(250, 48)
        self.setAccessibleName("一周七天的示意线")

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        cy = self.height() / 2.0
        left, right = 19.0, self.width() - 19.0
        painter.setPen(QPen(QColor(p.separator), 1))
        painter.drawLine(QPointF(left, cy), QPointF(right, cy))
        step = (right - left) / 6.0
        for index in range(7):
            cx = left + index * step
            accent = index == 3
            painter.setPen(QPen(QColor(p.accent if accent else p.border), 1.5))
            painter.setBrush(QColor(p.window if accent else p.surface))
            painter.drawEllipse(QPointF(cx, cy), 5.0 if accent else 4.0, 5.0 if accent else 4.0)
        painter.end()


class _EditorialHero(QWidget):
    """周报封面：纸感应用里的深墨衬底，留一个很大的周数水印。"""

    def __init__(self, week: int, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._week = int(week or 0)
        self.setObjectName("weeklyHero")
        self.setAttribute(Qt.WA_StyledBackground, False)

    def tones(self, p=None) -> Dict[str, QColor]:
        p = p or Theme.palette()
        if Theme.dark:
            start = QColor(p.surface)
            end = _mix(p.surface, p.accent_soft, 0.55)
            ink = QColor(p.text)
        else:
            start = _mix(p.text, "#000000", 0.08)
            end = _mix(p.text, p.accent, 0.18)
            ink = QColor(p.surface)
        # 封面是一块深色画布：注脚和强调字都要真的读得清。
        # 旧值在回应的半透明底板上只有 3.5–4.4:1；提高与墨色的混合比例后，
        # 四套主题的强调小字、弱化注脚在各自底板都达到 4.5:1。
        muted = _mix(ink, end, 0.22)
        accent = _mix(p.accent, ink, 0.52 if not Theme.dark else 0.28)
        return {"start": start, "end": end, "ink": ink, "muted": muted, "accent": accent}

    def paintEvent(self, event) -> None:  # noqa: N802
        tones = self.tones()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        gradient = QLinearGradient(rect.left(), rect.top(), rect.right(), rect.bottom())
        gradient.setColorAt(0.0, tones["start"])
        gradient.setColorAt(1.0, tones["end"])
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(gradient))
        painter.drawRoundedRect(rect, 20, 20)

        border = QColor(tones["ink"])
        border.setAlpha(24)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(border, 1))
        painter.drawRoundedRect(rect, 20, 20)

        if self._week > 0 and self.width() >= 860:
            watermark = QColor(tones["accent"])
            watermark.setAlpha(36 if not Theme.dark else 25)
            number_font = QFont("Georgia")
            number_font.setPixelSize(Theme.px(92))
            number_font.setWeight(QFont.Bold)
            painter.setFont(number_font)
            painter.setPen(watermark)
            band = QRectF(self.width() - 186, -1, 164, 84)
            painter.drawText(band, Qt.AlignHCenter | Qt.AlignVCenter, f"{self._week:02d}")
        painter.end()


class _MetricBlock(QFrame):
    def __init__(
        self, index: int, title: str, lead: str, value: str, unit: str,
        detail: str, extra: str, p, parent=None,
    ):
        super().__init__(parent)
        self.setObjectName("weeklyMetricBlock")
        self._wide_style = (
            f"QFrame#weeklyMetricBlock {{ background:transparent; border:none; "
            f"border-right:1px solid {p.separator}; }}"
        )
        self._compact_style = (
            f"QFrame#weeklyMetricBlock {{ background:transparent; border:none; "
            f"border-bottom:1px solid {p.separator}; }}"
        )
        self._plain_style = "QFrame#weeklyMetricBlock { background:transparent; border:none; }"
        self._compact: Optional[bool] = None
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAccessibleName(f"{title}：{lead} {value} {unit}。{detail}。{extra}")
        box = QVBoxLayout(self)
        box.setContentsMargins(24, 18, 24, 18)
        box.setSpacing(0)

        head = QHBoxLayout()
        head.setSpacing(9)
        ordinal = QLabel(f"{index:02d}")
        ordinal_font = app_font(10, True)
        ordinal_font.setLetterSpacing(QFont.AbsoluteSpacing, 1.1)
        ordinal.setFont(ordinal_font)
        ordinal.setStyleSheet(f"color:{_accent_ink(p)}; background:transparent;")
        head.addWidget(ordinal)
        title_label = QLabel(title)
        title_label.setFont(app_font(11, True))
        title_label.setStyleSheet(f"color:{p.text_secondary}; background:transparent;")
        head.addWidget(title_label)
        head.addStretch(1)
        box.addLayout(head)
        box.addSpacing(10)

        figures = QHBoxLayout()
        figures.setSpacing(7)
        if lead:
            lead_label = QLabel(lead)
            lead_label.setFont(app_font(11))
            lead_label.setStyleSheet(
                f"color:{p.text_secondary}; background:transparent; padding-bottom:5px;"
            )
            figures.addWidget(lead_label, 0, Qt.AlignBottom)
        number = QLabel(value)
        number.setFont(_editorial_font(31, True))
        number.setStyleSheet(f"color:{p.text}; background:transparent;")
        figures.addWidget(number)
        unit_label = QLabel(unit)
        unit_label.setFont(app_font(11))
        unit_label.setStyleSheet(f"color:{p.text_secondary}; background:transparent; padding-bottom:4px;")
        figures.addWidget(unit_label, 0, Qt.AlignBottom)
        figures.addStretch(1)
        box.addLayout(figures)
        box.addSpacing(5)

        detail_label = QLabel(detail)
        detail_label.setWordWrap(True)
        detail_label.setFont(app_font(11))
        detail_label.setStyleSheet(f"color:{p.text_secondary}; background:transparent;")
        box.addWidget(detail_label)
        box.addSpacing(6)
        box.addStretch(1)
        extra_label = QLabel(extra)
        extra_label.setWordWrap(True)
        extra_label.setFont(app_font(10))
        extra_label.setStyleSheet(f"color:{p.text_tertiary}; background:transparent;")
        box.addWidget(extra_label)
        self.set_compact(False)

    def set_compact(self, compact: bool) -> None:
        compact = bool(compact)
        if self._compact == compact:
            return
        self._compact = compact
        self.setStyleSheet(self._compact_style if compact else self._wide_style)


class WeeklyMetrics(QFrame):
    """三组事实共用一张纸，用细分隔线排版；窄页面自动纵向叠放。"""

    def __init__(self, blocks: List[_MetricBlock], p, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("weeklyMetrics")
        self.setStyleSheet(
            f"QFrame#weeklyMetrics {{ background:{p.surface}; border:1px solid {p.border}; border-radius:18px; }}"
        )
        self._blocks = blocks
        self._layout = QGridLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)
        self._compact: Optional[bool] = None
        self.set_compact(False)

    def set_compact(self, compact: bool) -> None:
        compact = bool(compact)
        if self._compact == compact:
            return
        self._compact = compact
        while self._layout.count():
            self._layout.takeAt(0)
        for column in range(3):
            self._layout.setColumnStretch(column, 0)
        for index, block in enumerate(self._blocks):
            block.set_compact(compact)
            if compact:
                block.setStyleSheet(block._plain_style if index == len(self._blocks) - 1 else block._compact_style)
                self._layout.addWidget(block, index, 0)
            else:
                block.setStyleSheet(block._plain_style if index == len(self._blocks) - 1 else block._wide_style)
                self._layout.addWidget(block, 0, index)
                self._layout.setColumnStretch(index, 1)
        if compact:
            self._layout.setColumnStretch(0, 1)
        for row in range(3):
            self._layout.setRowStretch(row, 0)
        self._layout.invalidate()


class WeeklyPage(QWidget):
    """使用记录中的第三个分页。只读 store；数据采集与保存由主窗口调度。"""

    notice = Signal(str, bool)
    dataChanged = Signal()

    def __init__(self, store: WeeklyReportStore, catalog: Any = None, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.store = store
        self.catalog = catalog
        self.view_key: Optional[str] = None
        self._message_dirty = False
        self._message_edit: Optional[QPlainTextEdit] = None
        self._message_count: Optional[QLabel] = None
        self._save_button: Optional[QPushButton] = None
        self._response_status = ""
        self._response_dirty = False
        self._response_stored = False
        self._response_edit: Optional[QPlainTextEdit] = None
        self._response_count: Optional[QLabel] = None
        self._response_save_button: Optional[QPushButton] = None
        self._response_clear_button: Optional[QPushButton] = None
        self._response_buttons: Dict[str, QPushButton] = {}
        self.setFocusPolicy(Qt.StrongFocus)
        self._build_shell()
        self.refresh()

    # ------------------------------------------------------------------
    # 外壳与导航
    # ------------------------------------------------------------------

    def _build_shell(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(34, 26, 34, 24)
        root.setSpacing(0)

        self.title_label = QLabel("使用记录")
        self.title_label.setFont(app_font(28, True))
        root.addWidget(self.title_label)
        root.addSpacing(3)
        self.subtitle_label = QLabel("把一个自然周留下的痕迹，整理成一页可保存的回顾。只在本机生成。")
        self.subtitle_label.setFont(app_font(12))
        root.addWidget(self.subtitle_label)
        root.addSpacing(14)

        self.segment_bar = SegmentBar(["使用明细", "统计报表", "周报"])
        self.segment_bar.setFixedWidth(342)
        self.segment_bar.set_current(2)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.segment_bar)
        row.addStretch(1)
        root.addLayout(row)
        root.addSpacing(14)

        nav = QHBoxLayout()
        nav.setSpacing(0)
        self.week_nav = QFrame()
        self.week_nav.setObjectName("weeklyWeekNav")
        week_nav_layout = QHBoxLayout(self.week_nav)
        week_nav_layout.setContentsMargins(5, 2, 5, 2)
        week_nav_layout.setSpacing(2)
        self.prev_button = QPushButton("‹")
        self.prev_button.setObjectName("weeklyNavArrow")
        self.prev_button.setToolTip("上一周")
        self.prev_button.setAccessibleName("上一周")
        self.prev_button.setFixedSize(30, 30)
        self.prev_button.clicked.connect(lambda: self.step_week(-1))
        week_nav_layout.addWidget(self.prev_button)
        self.week_label = QLabel("")
        self.week_label.setFont(app_font(12, True))
        self.week_label.setAlignment(Qt.AlignCenter)
        self.week_label.setMinimumWidth(142)
        week_nav_layout.addWidget(self.week_label)
        self.next_button = QPushButton("›")
        self.next_button.setObjectName("weeklyNavArrow")
        self.next_button.setToolTip("下一周")
        self.next_button.setAccessibleName("下一周")
        self.next_button.setFixedSize(30, 30)
        self.next_button.clicked.connect(lambda: self.step_week(1))
        week_nav_layout.addWidget(self.next_button)
        nav.addWidget(self.week_nav)
        nav.addStretch(1)
        nav.setSpacing(8)
        self.copy_button = QPushButton("复制 Markdown")
        style_control(self.copy_button, "ghost")
        self.copy_button.setFixedHeight(32)
        self.copy_button.clicked.connect(self.copy_markdown)
        nav.addWidget(self.copy_button)
        self.export_button = QPushButton("导出…")
        style_control(self.export_button, "primary")
        self.export_button.setFixedHeight(32)
        self.export_button.setToolTip("复制或导出这一周：Markdown、可打印页、一页图片")
        self.export_button.clicked.connect(self.choose_export)
        nav.addWidget(self.export_button)
        for button in (self.prev_button, self.next_button, self.copy_button, self.export_button):
            button.installEventFilter(self)
        root.addLayout(nav)
        root.addSpacing(16)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setFocusPolicy(Qt.NoFocus)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        root.addWidget(self.scroll, 1)

    def _style_shell(self, p) -> None:
        self.title_label.setStyleSheet(f"color:{p.text}; background:transparent;")
        self.subtitle_label.setStyleSheet(f"color:{p.text_secondary}; background:transparent;")
        self.week_label.setStyleSheet(f"color:{p.text}; background:transparent;")
        self.week_nav.setStyleSheet(
            f"QFrame#weeklyWeekNav {{ background:{p.surface}; border:1px solid {p.border}; border-radius:12px; }}"
        )
        self.prev_button.setStyleSheet(
            f"QPushButton#weeklyNavArrow {{ border:none; border-radius:8px; background:transparent; "
            f"color:{p.text}; font-size:20px; font-weight:600; padding:0 0 3px 0; }}"
            f"QPushButton#weeklyNavArrow:hover {{ background:{p.surface_hover}; }}"
            f"QPushButton#weeklyNavArrow:pressed {{ background:{p.surface_selected}; }}"
            f"QPushButton#weeklyNavArrow:disabled {{ color:{p.text_tertiary}; background:transparent; }}"
        )
        self.next_button.setStyleSheet(self.prev_button.styleSheet())

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        metrics = getattr(self, "_metrics", None)
        if metrics is not None:
            metrics.set_compact(self.width() < 900)

    def sync_segment(self, index: int) -> None:
        self.segment_bar.blockSignals(True)
        self.segment_bar.set_current(index)
        self.segment_bar.blockSignals(False)

    def _keys(self) -> List[str]:
        return self.store.report_keys()

    def _default_key(self) -> Optional[str]:
        latest = self.store.latest_key()
        week_now = time.strftime("%G-W%V", time.localtime())
        if latest is not None:
            return latest
        # 没有已生成快照时也告诉用户现在是哪一周，但不造出空报告。
        return week_now

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        # 周报没有正在编辑的文字时，左右键直接翻到相邻的一期；输入框里仍只移动光标。
        if (
            event.type() == QEvent.KeyPress
            and event.key() in (Qt.Key_Left, Qt.Key_Right)
            and event.modifiers() in (Qt.NoModifier, Qt.KeypadModifier)
            and isinstance(watched, QPushButton)
            and watched in self.findChildren(QPushButton)
        ):
            self.step_week(-1 if event.key() == Qt.Key_Left else 1)
            event.accept()
            return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key_Left, Qt.Key_Right) and event.modifiers() in (
            Qt.NoModifier,
            Qt.KeypadModifier,
        ):
            self.step_week(-1 if event.key() == Qt.Key_Left else 1)
            event.accept()
            return
        super().keyPressEvent(event)

    def step_week(self, delta: int) -> None:
        if not self._commit_pending_edits(silent=True):
            return
        keys = [key for key in self._keys() if key != self.view_key]
        if self.view_key is None:
            keys = self._keys()
        if not keys:
            return
        if delta < 0:
            candidates = sorted(k for k in keys if k < (self.view_key or "9999-W99"))
            self.view_key = candidates[-1] if candidates else self.view_key
        else:
            candidates = sorted(k for k in keys if k > (self.view_key or ""))
            self.view_key = candidates[0] if candidates else self.view_key
        self._mark_viewed()
        self.refresh()

    def open_week(self, key: str) -> bool:
        """从往期目录直接打开某一周；与翻周一样先守住未保存的草稿。"""
        if key == self.view_key:
            return False
        if key not in self._keys():
            return False
        if not self._commit_pending_edits(silent=True):
            return False
        self.view_key = key
        self._mark_viewed()
        self.refresh()
        return True

    def _mark_viewed(self) -> None:
        if self.view_key is not None and self.store.mark_seen(self.view_key):
            self.dataChanged.emit()

    # ------------------------------------------------------------------
    # 数据刷新与绘制
    # ------------------------------------------------------------------

    def refresh(self) -> None:
        old_view = self.view_key
        draft: Optional[str] = None
        if self._message_dirty and self._message_edit is not None:
            draft = self._message_edit.toPlainText()
        response_draft: Optional[Tuple[str, str]] = None
        if self._response_dirty and self._response_edit is not None:
            response_draft = (self._response_status, self._response_edit.toPlainText())
        p = Theme.palette()
        self._style_shell(p)
        keys = self._keys()
        if self.view_key not in self.store.reports:
            self.view_key = (keys[-1] if keys else None)
        report = self.store.report(self.view_key)
        effective_key = self.view_key or self._default_key()
        if not effective_key:
            self.week_label.setText("还没有完整的一周")
        else:
            year, week = effective_key.split("-W", 1)
            self.week_label.setText(f"{year} 年 · 第 {int(week)} 周")
        self.prev_button.setEnabled(bool(keys) and bool(self.view_key and any(k < self.view_key for k in keys)))
        self.next_button.setEnabled(bool(keys) and bool(self.view_key and any(k > self.view_key for k in keys)))
        self.copy_button.setEnabled(report is not None)
        self.export_button.setEnabled(report is not None)
        self._message_edit = None
        self._message_count = None
        self._save_button = None
        self._message_dirty = False
        self._metrics: Optional[WeeklyMetrics] = None
        self._response_status = ""
        self._response_dirty = False
        self._response_stored = False
        self._response_edit = None
        self._response_count = None
        self._response_save_button = None
        self._response_clear_button = None
        self._response_buttons = {}

        body = QWidget()
        body.setObjectName("weeklyBody")
        body.setStyleSheet("QWidget#weeklyBody { background: transparent; }")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 10, 16)
        layout.setSpacing(12)
        if report is None:
            self._build_empty(layout, effective_key, p)
        else:
            self._build_report(layout, report, p)
        if draft is not None and report is not None and self.view_key == old_view and self._message_edit is not None:
            # 每分钟同步或换色可能重建正文；用户尚未保存的留言必须原样留在输入框里。
            self._message_edit.blockSignals(True)
            self._message_edit.setPlainText(draft[:MAX_MESSAGE_CHARS])
            cursor = self._message_edit.textCursor()
            cursor.movePosition(cursor.MoveOperation.End)
            self._message_edit.setTextCursor(cursor)
            self._message_edit.blockSignals(False)
            self._message_dirty = True
            if self._message_count is not None:
                self._message_count.setText(f"{len(draft[:MAX_MESSAGE_CHARS])} / {MAX_MESSAGE_CHARS}")
        if (
            response_draft is not None
            and report is not None
            and self.view_key == old_view
            and self._response_edit is not None
        ):
            self._response_status = response_draft[0]
            self._response_edit.blockSignals(True)
            self._response_edit.setPlainText(response_draft[1][:MAX_RESPONSE_CHARS])
            cursor = self._response_edit.textCursor()
            cursor.movePosition(cursor.MoveOperation.End)
            self._response_edit.setTextCursor(cursor)
            self._response_edit.blockSignals(False)
            self._response_dirty = True
            self._sync_response_controls()
        layout.addStretch(1)
        self.scroll.setWidget(body)

    def _card_frame(self, p) -> Tuple[QFrame, QVBoxLayout]:
        frame = QFrame()
        frame.setObjectName("weeklyCard")
        frame.setStyleSheet(
            f"QFrame#weeklyCard {{ background:{p.surface}; border:1px solid {p.border}; border-radius:18px; }}"
        )
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(9)
        return frame, layout

    def _text_label(self, text: str, size: int, color: str, *, bold: bool = False, wrap: bool = True) -> QLabel:
        label = QLabel(text)
        label.setFont(app_font(size, bold))
        label.setWordWrap(wrap)
        label.setStyleSheet(f"color:{color}; background:transparent;")
        return label

    def _section_title(self, text: str, p, *, size: int = 17) -> QLabel:
        label = QLabel(text)
        label.setFont(_editorial_font(size, True))
        label.setStyleSheet(f"color:{p.text}; background:transparent;")
        return label

    def _build_empty(self, layout: QVBoxLayout, key: Optional[str], p) -> None:
        card, box = self._card_frame(p)
        box.setContentsMargins(36, 34, 36, 36)
        box.setSpacing(0)
        mark = _QuietWeekMark()
        box.addWidget(mark, 0, Qt.AlignHCenter)
        box.addSpacing(14)
        kicker = self._text_label("WEEKLY REVIEW", 10, _accent_ink(p), bold=True)
        kicker_font = kicker.font()
        kicker_font.setLetterSpacing(QFont.AbsoluteSpacing, 1.5)
        kicker.setFont(kicker_font)
        kicker.setAlignment(Qt.AlignCenter)
        box.addWidget(kicker)
        box.addSpacing(6)
        title = self._text_label("还没有可以回顾的一周", 23, p.text, wrap=True)
        title.setFont(_editorial_font(23, True))
        title.setAlignment(Qt.AlignCenter)
        box.addWidget(title)
        box.addSpacing(8)
        hint = self._text_label(
            "一个完整的自然周里，工具使用、Word 写作或 Agent 活动只要留下过记录，"
            "下一周起这里就会出现一份回顾。空白不会被当成“什么都没做”。",
            11,
            p.text_secondary,
        )
        hint.setMaximumWidth(560)
        hint_row = QHBoxLayout()
        hint_row.setContentsMargins(0, 0, 0, 0)
        hint_row.addStretch(1)
        hint_row.addWidget(hint)
        hint_row.addStretch(1)
        box.addLayout(hint_row)
        if key:
            try:
                start, end, monday, sunday = week_bounds(key)
                note = self._text_label(
                    f"当前周 · {_date_cn(monday.isoformat())}—{_date_cn(sunday.isoformat())}\n"
                    "它结束后会在工具箱下次运行时安静生成。",
                    11,
                    p.text_tertiary,
                )
                note.setAlignment(Qt.AlignCenter)
                box.addSpacing(14)
                box.addWidget(note)
            except ValueError:
                pass
        layout.addWidget(card)

    def _build_report(self, layout: QVBoxLayout, report: Dict[str, Any], p) -> None:
        start_date = str(report.get("start_date") or "")
        end_date = str(report.get("end_date") or "")
        range_text = f"{_date_cn(start_date)}—{_date_cn(end_date)}"
        report_week = int(report.get("week") or 0)

        # ① 封面式的一句话回顾
        hero = _EditorialHero(report_week)
        tones = hero.tones(p)
        controls = p.control_colors()
        box = QVBoxLayout(hero)
        box.setContentsMargins(30, 18, 30, 19)
        box.setSpacing(0)
        overline = self._text_label(
            f"WEEK {report_week:02d}   ·   {range_text}", 10, tones["accent"].name(), bold=True
        )
        overline_font = overline.font()
        overline_font.setLetterSpacing(QFont.AbsoluteSpacing, 1.1)
        overline.setFont(overline_font)
        box.addWidget(overline)
        box.addSpacing(8)
        headline = self._text_label(str(report.get("headline") or ""), 24, tones["ink"].name())
        headline.setFont(_editorial_font(24, True))
        box.addWidget(headline)
        from_previous = str(report.get("from_previous_message") or "").strip()
        if from_previous:
            box.addSpacing(12)
            quote = QFrame()
            quote.setObjectName("weeklyQuote")
            quote_bg = _mix(tones["end"], tones["ink"], 0.085)
            quote.setStyleSheet(
                f"QFrame#weeklyQuote {{ background:{quote_bg.name()}; border:none; "
                f"border-left:2px solid {tones['accent'].name()}; border-radius:8px; }}"
            )
            quote_box = QVBoxLayout(quote)
            quote_box.setContentsMargins(15, 8, 15, 9)
            quote_box.setSpacing(2)
            quote_kicker = self._text_label("上周留给这一周的话", 10, tones["accent"].name(), bold=True)
            quote_box.addWidget(quote_kicker)
            quote_text = self._text_label(f"“{from_previous}”", 14, tones["ink"].name())
            quote_text.setFont(_editorial_font(14))
            quote_box.addWidget(quote_text)
            quote_note = self._text_label("只原样带回，不替你判断完成没有。", 10, tones["muted"].name())
            quote_box.addWidget(quote_note)
            box.addWidget(quote)
            # 回应留在这一周的回顾里，不改变上周留言，也不进入统计。
            response = self.store.response_for_week(str(report.get("id"))) or {}
            self._response_status = str(response.get("status") or "")
            saved_response_text = str(response.get("text") or "")
            self._response_stored = bool(self._response_status or saved_response_text)
            panel_bg = _mix(tones["end"], tones["ink"], 0.045)
            panel_border = _mix(tones["end"], tones["ink"], 0.17)
            panel = QFrame()
            panel.setObjectName("weeklyResponse")
            panel.setStyleSheet(
                f"QFrame#weeklyResponse {{ background:{panel_bg.name()}; border:1px solid {panel_border.name()}; "
                "border-radius:10px; }"
            )
            response_box = QVBoxLayout(panel)
            response_box.setContentsMargins(14, 11, 14, 11)
            response_box.setSpacing(7)
            response_box.addWidget(self._text_label("这一周，我的回应", 10, tones["accent"].name(), bold=True))
            choices = QHBoxLayout()
            choices.setContentsMargins(0, 0, 0, 0)
            choices.setSpacing(7)
            idle_bg = _mix(tones["end"], tones["ink"], 0.035)
            hover_bg = _mix(tones["end"], tones["ink"], 0.10)
            for status, label in RESPONSE_LABELS.items():
                button = QPushButton(label)
                button.setObjectName("weeklyResponseChoice")
                button.setCheckable(True)
                button.setChecked(self._response_status == status)
                button.setFixedHeight(28)
                button.setCursor(Qt.PointingHandCursor)
                button.setAccessibleName(f"回应：{label}")
                button.setStyleSheet(
                    f"QPushButton#weeklyResponseChoice {{ background:{idle_bg.name()}; color:{tones['ink'].name()}; "
                    f"border:1px solid {panel_border.name()}; border-radius:14px; padding:0 12px; "
                    "font-size:11px; }"
                    f"QPushButton#weeklyResponseChoice:hover {{ background:{hover_bg.name()}; "
                    f"border-color:{tones['accent'].name()}; }}"
                    f"QPushButton#weeklyResponseChoice:checked {{ background:{controls['primary']}; "
                    f"color:{controls['primary_fg']}; border-color:{controls['primary']}; font-weight:600; }}"
                )
                button.clicked.connect(lambda _checked=False, value=status: self._on_response_choice(value))
                button.installEventFilter(self)
                self._response_buttons[status] = button
                choices.addWidget(button)
            choices.addStretch(1)
            response_box.addLayout(choices)
            response_edit = _AutoHeightPlainTextEdit(54)
            response_edit.setObjectName("weeklyResponseText")
            response_edit.setPlaceholderText("补一句（可选）：这周实际做到哪了？")
            response_edit.setPlainText(saved_response_text)
            response_edit.setTabChangesFocus(True)
            response_edit.setFont(app_font(11))
            response_edit.setStyleSheet(
                f"QPlainTextEdit#weeklyResponseText {{ background:{tones['end'].name()}; color:{tones['ink'].name()}; "
                f"border:1px solid {panel_border.name()}; border-radius:8px; padding:6px 8px; "
                f"selection-background-color:{controls['primary']}; selection-color:{controls['primary_fg']}; }}"
                f"QPlainTextEdit#weeklyResponseText:focus {{ border:1px solid {tones['accent'].name()}; }}"
            )
            self._response_edit = response_edit
            response_box.addWidget(response_edit)
            response_actions = QHBoxLayout()
            response_actions.setContentsMargins(0, 0, 0, 0)
            response_actions.setSpacing(6)
            self._response_count = self._text_label(
                f"{len(saved_response_text)} / {MAX_RESPONSE_CHARS}", 10, tones["muted"].name(), wrap=False
            )
            response_actions.addWidget(self._response_count)
            response_actions.addStretch(1)
            clear_button = QPushButton("清除回应")
            clear_button.setObjectName("weeklyResponseClear")
            clear_button.setFixedHeight(28)
            clear_button.setCursor(Qt.PointingHandCursor)
            clear_button.setStyleSheet(
                f"QPushButton#weeklyResponseClear {{ background:transparent; color:{tones['muted'].name()}; "
                f"border:none; padding:0 7px; font-size:10px; }}"
                f"QPushButton#weeklyResponseClear:hover {{ color:{tones['ink'].name()}; }}"
            )
            clear_button.clicked.connect(self.clear_response)
            clear_button.installEventFilter(self)
            self._response_clear_button = clear_button
            response_actions.addWidget(clear_button)
            save_response_button = QPushButton("保存回应")
            save_response_button.setObjectName("weeklyResponseSave")
            save_response_button.setFixedHeight(28)
            save_response_button.setCursor(Qt.PointingHandCursor)
            save_response_button.setStyleSheet(
                f"QPushButton#weeklyResponseSave {{ background:{tones['ink'].name()}; color:{tones['end'].name()}; "
                "border:none; border-radius:8px; padding:0 12px; font-size:11px; font-weight:600; }"
                f"QPushButton#weeklyResponseSave:hover {{ background:{controls['primary']}; "
                f"color:{controls['primary_fg']}; }}"
            )
            save_response_button.clicked.connect(self.save_response)
            save_response_button.installEventFilter(self)
            self._response_save_button = save_response_button
            response_actions.addWidget(save_response_button)
            response_box.addLayout(response_actions)
            response_edit.textChanged.connect(self._on_response_changed)
            self._sync_response_controls()
            box.addSpacing(10)
            box.addWidget(panel)
        if report.get("coverage_partial"):
            box.addSpacing(10)
            partial = self._text_label(
                "覆盖提示 · " + str(report.get("coverage_note") or ""), 10, tones["accent"].name()
            )
            box.addWidget(partial)
        layout.addWidget(hero)

        # ② 三组活动事实：同一张纸里分三栏，用细线分隔
        tools = report.get("tools") or {}
        writing = report.get("writing") or {}
        agent = report.get("agent") or {}

        top_items = tools.get("top") or []
        top_text = " · ".join(
            f"{item.get('name', '工具')} {int(item.get('launches', 0))} 次" for item in top_items[:3]
        )
        tool_detail = (
            f"运行 {format_duration(float(tools.get('seconds', 0)))}"
            f" · 用过 {int(tools.get('tools_used', 0))} 个工具"
        )
        tool_extra = ("最常用 · " + top_text) if top_text else "这一周还没有工具运行记录"

        providers = agent.get("providers") or []
        provider_text = " · ".join(f"{name} {int(count)} 个" for name, count in providers[:3])
        agent_extra = ("会话来源 · " + provider_text) if provider_text else "仅计入开启会话监视后观察到的活动"
        blocks = [
            _MetricBlock(
                1, "工具使用", "", f"{int(tools.get('launches', 0)):,}", "次启动",
                tool_detail, tool_extra, p,
            ),
            _MetricBlock(
                2, "Word 写作", "新增", f"{int(writing.get('words', 0)):,}", "字",
                f"写作 {format_duration(float(writing.get('seconds', 0)))}"
                f" · {int(writing.get('active_days', 0))} 天有写作",
                "只统计可读的 Word / 文本文件，不是总写作时长",
                p,
            ),
            _MetricBlock(
                3, "Agent 活动", "完成", f"{int(agent.get('completed', 0)):,}", "项任务",
                f"观察到 {int(agent.get('sessions', 0))} 个会话"
                f" · 忙碌 {format_duration(float(agent.get('busy_seconds', 0)))}",
                agent_extra,
                p,
            ),
        ]
        metrics = WeeklyMetrics(blocks, p)
        metrics.set_compact(self.width() < 900)
        self._metrics = metrics
        layout.addWidget(metrics)

        # ③ 一周节律
        rhythm_rows = report.get("rhythm") or []
        active_days = sum(1 for row in rhythm_rows if row.get("active"))
        rhythm_card, rhythm_box = self._card_frame(p)
        rhythm_box.setContentsMargins(24, 17, 24, 16)
        rhythm_top = QHBoxLayout()
        rhythm_top.setSpacing(10)
        rhythm_top.addWidget(self._section_title("一周节律", p))
        rhythm_top.addStretch(1)
        rhythm_top.addWidget(self._text_label("只标记有无记录，不比较多少", 10, p.text_tertiary, wrap=False))
        count_label = self._text_label(f"{active_days} / 7 天", 10, _accent_ink(p), bold=True, wrap=False)
        rhythm_top.addWidget(count_label)
        rhythm_box.addLayout(rhythm_top)
        rhythm_box.addSpacing(4)
        rhythm = RhythmStrip()
        rhythm.set_rows(rhythm_rows)
        rhythm_box.addWidget(rhythm)
        layout.addWidget(rhythm_card)

        # ④ 和上周相比
        compare_card, compare_box = self._card_frame(p)
        compare_box.setContentsMargins(24, 17, 24, 15)
        compare_box.setSpacing(0)
        compare_top = QHBoxLayout()
        compare_top.addWidget(self._section_title("和上周相比", p))
        compare_top.addStretch(1)
        compare_top.addWidget(self._text_label("同口径 · 相邻两个完整周", 10, p.text_tertiary, wrap=False))
        compare_box.addLayout(compare_top)
        compare_box.addSpacing(4)
        comparisons = report.get("comparisons") or []
        if comparisons:
            for row_index, item in enumerate(comparisons):
                if row_index:
                    divider = QFrame()
                    divider.setFixedHeight(1)
                    divider.setStyleSheet(f"background:{p.separator}; border:none;")
                    compare_box.addWidget(divider)
                row_widget = QWidget()
                row = QHBoxLayout(row_widget)
                row.setContentsMargins(0, 7, 0, 7)
                row.setSpacing(12)
                marker = self._text_label("—", 11, _accent_ink(p), bold=True, wrap=False)
                marker.setFixedWidth(12)
                row.addWidget(marker)
                label = self._text_label(str(item.get("label") or ""), 11, p.text_secondary, wrap=False)
                label.setMinimumWidth(148)
                row.addWidget(label)
                summary = self._text_label(str(item.get("summary") or ""), 12, p.text, wrap=True)
                row.addWidget(summary, 1)
                compare_box.addWidget(row_widget)
        else:
            compare_box.addSpacing(5)
            compare_box.addWidget(self._text_label(
                "暂无可靠对比。需要本周和上周都是完整记录的自然周，而且同类指标达到最低样本量，量化对比才会出现。",
                11,
                p.text_tertiary,
            ))
        layout.addWidget(compare_card)

        # ⑤ 给下周留一句话
        note_card, note_box = self._card_frame(p)
        note_box.setContentsMargins(24, 20, 24, 20)
        note_box.setSpacing(0)
        note_box.addWidget(self._text_label("给下周留一句话", 10, _accent_ink(p), bold=True))
        note_box.addSpacing(3)
        note_box.addWidget(self._section_title("把想先做的事，留给下一周", p))
        note_box.addSpacing(6)
        note_box.addWidget(self._text_label(
            "写下周想先做的事，或想少开的一个工具。下周回顾会把这句话原样带回；只作提醒，不自动评分。",
            11,
            p.text_secondary,
        ))
        next_key = shift_week(str(report.get("id")))
        existing = self.store.message_for_week(next_key)
        edit = _AutoHeightPlainTextEdit(76)
        edit.setObjectName("weeklyMessage")
        edit.setPlaceholderText("例如：下周想先把文献综述收个尾。")
        edit.setPlainText(existing)
        edit.setTabChangesFocus(True)
        edit.setFont(app_font(12))
        edit.setStyleSheet(
            f"QPlainTextEdit#weeklyMessage {{ background:{p.window}; color:{p.text}; "
            f"border:1px solid {p.border}; border-radius:11px; padding:9px 11px; "
            f"selection-background-color:{p.accent_soft}; selection-color:{p.text}; }}"
            f"QPlainTextEdit#weeklyMessage:focus {{ border:1px solid {p.accent}; }}"
        )
        self._message_edit = edit
        note_box.addSpacing(12)
        note_box.addWidget(edit)
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 9, 0, 0)
        count_label = self._text_label(f"{len(existing)} / {MAX_MESSAGE_CHARS}", 10, p.text_tertiary, wrap=False)
        self._message_count = count_label
        actions.addWidget(count_label)
        actions.addStretch(1)
        save_button = QPushButton("保存给下周")
        style_control(save_button, "primary")
        save_button.setFixedHeight(32)
        save_button.clicked.connect(lambda: self.save_message())
        self._save_button = save_button
        actions.addWidget(save_button)
        note_box.addLayout(actions)
        edit.textChanged.connect(self._on_message_changed)
        layout.addWidget(note_card)

        # ⑥ 往期：只看已形成的快照，不重新计算，也不把未读的周伪造出来。
        current_id = str(report.get("id") or "")
        archive_keys = [key for key in reversed(self._keys()) if key != current_id][:5]
        archive_rows: List[Tuple[str, Dict[str, Any]]] = []
        for key in archive_keys:
            archived = self.store.report(key)
            if archived is not None:
                archive_rows.append((key, archived))
        if archive_rows:
            archive_card, archive_box = self._card_frame(p)
            archive_box.setContentsMargins(24, 17, 24, 16)
            archive_box.setSpacing(0)
            archive_top = QHBoxLayout()
            archive_top.setSpacing(10)
            archive_top.addWidget(self._section_title("往期回顾", p))
            archive_top.addStretch(1)
            archive_top.addWidget(
                self._text_label("直接打开 · 回应也留在对应周里", 10, p.text_tertiary, wrap=False)
            )
            archive_box.addLayout(archive_top)
            archive_box.addSpacing(9)
            for index, (key, archived) in enumerate(archive_rows):
                if index:
                    divider = QFrame()
                    divider.setFixedHeight(1)
                    divider.setStyleSheet(f"background:{p.separator}; border:none;")
                    archive_box.addWidget(divider)
                archived_week = int(archived.get("week") or 0)
                archived_year = int(archived.get("year") or 0)
                archived_range = (
                    f"{_date_cn(str(archived.get('start_date') or ''))}—"
                    f"{_date_cn(str(archived.get('end_date') or ''))}"
                )
                line_one = f"{archived_year} 年 · 第 {archived_week} 周　{archived_range}"
                summary_bits = [report_summary(archived)]
                response = self.store.response_for_week(key) or {}
                response_name = response_label(response.get("status"))
                if response_name:
                    summary_bits.append(f"我的回应：{response_name}")
                row_button = QPushButton(f"{line_one}\n" + " · ".join(summary_bits))
                row_button.setObjectName("weeklyArchiveRow")
                row_button.setFont(app_font(11))
                row_button.setMinimumHeight(52)
                row_button.setCursor(Qt.PointingHandCursor)
                row_button.setAccessibleName(f"打开 {archived_year} 年第 {archived_week} 周回顾")
                row_button.setToolTip(f"打开 {key} 的周报")
                row_button.setStyleSheet(
                    f"QPushButton#weeklyArchiveRow {{ text-align:left; background:transparent; color:{p.text}; "
                    f"border:1px solid transparent; border-radius:9px; padding:7px 9px; }}"
                    f"QPushButton#weeklyArchiveRow:hover {{ background:{p.surface_hover}; border-color:{p.border}; }}"
                    f"QPushButton#weeklyArchiveRow:focus {{ background:{p.surface_hover}; border-color:{p.accent}; }}"
                )
                row_button.clicked.connect(lambda _checked=False, week_id=key: self.open_week(week_id))
                row_button.installEventFilter(self)
                archive_box.addWidget(row_button)
            layout.addWidget(archive_card)

        # 口径与更新时间
        raw_updated = report.get("updated_at")
        updated_at = 0.0
        try:
            if isinstance(raw_updated, str):
                updated_at = datetime.fromisoformat(raw_updated).timestamp()
            elif raw_updated is not None:
                updated_at = float(raw_updated)
        except (TypeError, ValueError, OverflowError, OSError):
            updated_at = 0.0
        updated_text = time.strftime("%Y-%m-%d %H:%M", time.localtime(updated_at)) if updated_at > 0 else "--"
        footer_coverage = "" if report.get("coverage_partial") else str(report.get("coverage_note") or "")
        footer_lead = f"{footer_coverage}　" if footer_coverage else ""
        footer = self._text_label(
            f"{footer_lead}更新于 {updated_text}。\n"
            "各来源分别统计，不把工具运行、写作和 Agent 忙碌时间相加。已导出的文件不会随重算自动改写。",
            10,
            p.text_tertiary,
        )
        footer.setContentsMargins(2, 0, 0, 0)
        layout.addWidget(footer)

    # ------------------------------------------------------------------
    # 留言、复制、导出
    # ------------------------------------------------------------------

    def _on_response_choice(self, status: str) -> None:
        self._response_status = "" if self._response_status == status else status
        self._response_dirty = True
        self._sync_response_controls()

    def _on_response_changed(self) -> None:
        if self._response_edit is None:
            return
        text = self._response_edit.toPlainText()
        if len(text) > MAX_RESPONSE_CHARS:
            cursor = self._response_edit.textCursor()
            pos = cursor.position()
            self._response_edit.blockSignals(True)
            self._response_edit.setPlainText(text[:MAX_RESPONSE_CHARS])
            cursor = self._response_edit.textCursor()
            cursor.setPosition(min(pos, MAX_RESPONSE_CHARS))
            self._response_edit.setTextCursor(cursor)
            self._response_edit.blockSignals(False)
            text = text[:MAX_RESPONSE_CHARS]
        self._response_dirty = True
        self._sync_response_controls()

    def _sync_response_controls(self) -> None:
        for status, button in self._response_buttons.items():
            button.setChecked(status == self._response_status)
        text = self._response_edit.toPlainText() if self._response_edit is not None else ""
        if self._response_count is not None:
            self._response_count.setText(f"{len(text)} / {MAX_RESPONSE_CHARS}")
        if self._response_clear_button is not None:
            self._response_clear_button.setVisible(
                bool(self._response_stored or self._response_status or text.strip())
            )

    def response_status(self) -> str:
        return self._response_status

    def response_text(self) -> str:
        if self._response_edit is None:
            return ""
        return self._response_edit.toPlainText().strip()[:MAX_RESPONSE_CHARS]

    def save_response(self) -> bool:
        if not self._commit_response_if_dirty(silent=True):
            return False
        if not self.store.response_for_week(self.view_key or ""):
            self.notice.emit("还没有可保存的回应", False)
            return False
        self.notice.emit("回应已保存", True)
        return True

    def clear_response(self) -> bool:
        if self.view_key is None:
            return False
        if self._response_stored:
            ok = self.store.set_response(self.view_key, "", "")
            if not ok and self.store.response_for_week(self.view_key) is not None:
                self.notice.emit("回应清除失败，已保留原回应", False)
                return False
            self._response_stored = False
            if ok:
                self.dataChanged.emit()
        self._response_status = ""
        self._response_dirty = False
        if self._response_edit is not None:
            self._response_edit.blockSignals(True)
            self._response_edit.setPlainText("")
            self._response_edit.blockSignals(False)
        self._sync_response_controls()
        self.notice.emit("回应已清除", True)
        return True

    def _commit_response_if_dirty(self, silent: bool = False) -> bool:
        if not self._response_dirty:
            return True
        if self.view_key is None or self._response_edit is None:
            return False
        key = self.view_key
        status = self._response_status
        text = self.response_text()
        ok = self.store.set_response(key, status, text)
        saved = self.store.response_for_week(key) or {}
        if ok or (str(saved.get("status") or "") == status and str(saved.get("text") or "") == text):
            self._response_dirty = False
            self._response_stored = bool(saved or status or text)
            if ok:
                if not silent:
                    self.notice.emit("回应已保存", True)
                self.dataChanged.emit()
            self._sync_response_controls()
            return True
        self.notice.emit("回应保存失败，草稿已保留", False)
        return False

    def _commit_pending_edits(self, silent: bool = False) -> bool:
        message_ok = self._commit_message_if_dirty(silent=silent)
        response_ok = self._commit_response_if_dirty(silent=silent)
        return message_ok and response_ok

    def _on_message_changed(self) -> None:
        if self._message_edit is None:
            return
        text = self._message_edit.toPlainText()
        count = len(text)
        if self._message_edit is not None and count > MAX_MESSAGE_CHARS:
            cursor = self._message_edit.textCursor()
            pos = cursor.position()
            self._message_edit.blockSignals(True)
            self._message_edit.setPlainText(text[:MAX_MESSAGE_CHARS])
            cursor = self._message_edit.textCursor()
            cursor.setPosition(min(pos, MAX_MESSAGE_CHARS))
            self._message_edit.setTextCursor(cursor)
            self._message_edit.blockSignals(False)
            text = text[:MAX_MESSAGE_CHARS]
            count = MAX_MESSAGE_CHARS
        self._message_dirty = True
        if self._message_count is not None:
            self._message_count.setText(f"{count} / {MAX_MESSAGE_CHARS}")

    def message_text(self) -> str:
        if self._message_edit is None:
            return ""
        return self._message_edit.toPlainText().strip()[:MAX_MESSAGE_CHARS]

    def save_message(self) -> bool:
        ok = self._commit_message_if_dirty(silent=True)
        if ok:
            self.notice.emit("留言已留给下周", True)
        return ok

    def _commit_message_if_dirty(self, silent: bool = False) -> bool:
        if not self._message_dirty:
            return True
        if self.view_key is None or self._message_edit is None:
            return False
        next_key = shift_week(self.view_key)
        text = self.message_text()
        ok = self.store.set_message(next_key, text)
        if ok or self.store.message_for_week(next_key) == text:
            self._message_dirty = False
            if ok:
                if not silent:
                    self.notice.emit("留言已保存", True)
                self.dataChanged.emit()
            return True
        # 写盘失败时保留草稿和脏标记；切周/复制/导出都不能假装已经保存。
        self.notice.emit("留言保存失败，草稿已保留", False)
        return False

    def commit_pending_message(self) -> bool:
        # 主窗口沿用这个旧入口；它必须同时守住留言与回应两份尚未保存的草稿。
        return self._commit_pending_edits(silent=True)

    def hideEvent(self, event) -> None:  # noqa: N802
        if self._message_dirty or self._response_dirty:
            self.commit_pending_message()
        super().hideEvent(event)

    def copy_markdown(self) -> bool:
        if not self._commit_pending_edits(silent=True):
            return False
        text = self.store.markdown(self.view_key)
        if not text:
            return False
        clipboard = QApplication.clipboard()
        if clipboard is None:
            self.notice.emit("没有可用的剪贴板", False)
            return False
        clipboard.setText(text)
        self.notice.emit("周报已复制为 Markdown", True)
        return True

    def export_to(
        self,
        path: str | Path,
        *,
        fmt: Optional[str] = None,
        include_messages: bool = True,
        include_tool_names: bool = True,
    ) -> bool:
        """把当前周报写成文件。未指定格式时按后缀选择，未知/无后缀沿用 Markdown。"""
        if not self._commit_pending_edits(silent=True):
            return False
        if self.view_key is None:
            return False
        target = Path(path)
        selected = str(fmt or "").lower() or target.suffix.lower().lstrip(".") or "md"
        selected = {"markdown": "md", "htm": "html"}.get(selected, selected)
        if selected not in {"md", "html", "png"}:
            self.notice.emit("不支持这种导出格式", False)
            return False
        report = self.store.report(self.view_key)
        if report is None:
            return False
        wid = str(report.get("id") or self.view_key)
        response = self.store.response_for_week(wid) if include_messages else None
        next_message = self.store.message_for_week(shift_week(wid)) if include_messages else ""
        try:
            if selected == "md":
                text = self.store.markdown(
                    wid,
                    include_messages=include_messages,
                    include_tool_names=include_tool_names,
                )
                if not text:
                    return False
                target.write_text(text, encoding="utf-8")
            elif selected == "html":
                document = build_printable_html(
                    report,
                    response=response,
                    next_message=next_message,
                    include_messages=include_messages,
                    include_tool_names=include_tool_names,
                )
                target.write_text(document, encoding="utf-8")
            else:
                image = render_weekly_image(
                    report,
                    response=response,
                    next_message=next_message,
                    include_messages=include_messages,
                    include_tool_names=include_tool_names,
                )
                if image.isNull() or not image.save(str(target), "PNG"):
                    raise OSError("无法写出图片")
        except OSError as exc:
            self.notice.emit(f"导出失败：{exc.strerror or exc}", False)
            return False
        self.notice.emit(f"周报已导出到 {target.name}", True)
        return True

    def choose_export(self) -> bool:
        """先选内容与格式，再选保存位置。取消对话框不写任何文件。"""
        if self.view_key is None:
            return False
        # 先保住草稿，再打开对话框；对话框停留在前台时不能留下半份导出。
        if not self._commit_pending_edits(silent=True):
            return False
        dialog = WeeklyExportDialog(self)
        try:
            accepted = dialog.exec() == QDialog.Accepted
            fmt = dialog.selected_format
            include_messages = dialog.include_messages
            include_tool_names = dialog.include_tool_names
        finally:
            dialog.deleteLater()
        if not accepted or fmt not in {"md", "html", "png"}:
            return False
        return self._pick_export_target(
            str(fmt),
            include_messages=include_messages,
            include_tool_names=include_tool_names,
        )

    def _pick_export_target(
        self, fmt: str, *, include_messages: bool = True, include_tool_names: bool = True
    ) -> bool:
        extensions = {"md": ".md", "html": ".html", "png": ".png"}
        filters = {
            "md": "Markdown 文件 (*.md);;全部文件 (*)",
            "html": "可打印网页 (*.html);;全部文件 (*)",
            "png": "PNG 图片 (*.png);;全部文件 (*)",
        }
        extension = extensions[fmt]
        default_name = f"黄拉丁周报-{self.view_key}{extension}"
        path, _selected = QFileDialog.getSaveFileName(
            self, "导出这一周", str(Path.home() / default_name), filters[fmt]
        )
        if not path:
            return False
        target = Path(path)
        if not target.name.lower().endswith(extension):
            target = Path(str(target) + extension)
        return self.export_to(
            target,
            fmt=fmt,
            include_messages=include_messages,
            include_tool_names=include_tool_names,
        )

    def export_markdown(self) -> bool:
        """保留旧入口：直接导出默认内容的 Markdown。"""
        if self.view_key is None:
            return False
        return self._pick_export_target("md")
