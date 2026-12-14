"""钓鱼指数面板：天气页里的彩蛋。

版式沿用整页的语言——同一张卡片底色、同一套字号纪律、同一套主题色——
只是这一块允许自己有点脾气：一条水波分隔线、一尾跟着曲线走的鱼、
一个仪表盘式的鱼口指数，再加上老钓友的口吻。

纪律：活泼靠「文案 + 三处图形点缀」（水波线、鱼标、胶囊），不靠换配色。
颜色一律取 Theme.palette()，换主题不会散架。
"""

from __future__ import annotations

import math
from typing import List, Optional

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QCompleter,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from core.fishing import FishingReport
from core.water import all_water_names

from .theme import Theme, app_font, glyph_icon

# 面板固定高度：标题 / 结论 / 仪表+因子 / 水波线 / 曲线 / 时段 / 携带 / 鱼种 / 水体
PANEL_H = 640


def _font(size: int, bold: bool = False) -> QFont:
    return app_font(size, bold)


def _with_alpha(color: str, alpha: int) -> QColor:
    c = QColor(color)
    c.setAlpha(alpha)
    return c


def _motion_enabled() -> bool:
    """尊重系统「显示动画」偏好。"""
    import sys

    if sys.platform != "win32":
        return True
    try:
        import ctypes

        enabled = ctypes.c_int(1)
        ok = ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)
        return bool(enabled.value) if ok else True
    except Exception:
        return True


class FishingPanel(QWidget):
    """鱼口指数面板：玩法 + 水体 + 仪表 + 因子 + 曲线 + 该钓谁。"""

    changed = Signal(str, str)      # (水体名, 玩法)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.report: Optional[FishingReport] = None
        self._t = 0.0            # 入场进度 0→1，驱动仪表、数字与曲线生长
        self._fish_key = None
        self._fish_pix = None
        self._mode = "rod"
        self._water = ""
        self.setFixedHeight(PANEL_H)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        # ---- 玩法切换：手竿 / 路亚 ----
        self._mode_buttons = {}
        for key, text in (("rod", "手竿"), ("lure", "路亚")):
            btn = QPushButton(text, self)
            btn.setCheckable(True)
            btn.setChecked(key == "rod")
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedSize(46, 24)
            btn.clicked.connect(lambda _=False, k=key: self._on_mode(k))
            self._mode_buttons[key] = btn

        # ---- 钓点水体输入：带本地水体库补全 ----
        self._water_edit = QLineEdit(self)
        self._water_edit.setPlaceholderText("钓点水体，如 永定河")
        self._water_edit.setFixedHeight(24)
        self._water_edit.returnPressed.connect(self._on_water_committed)
        self._water_edit.editingFinished.connect(self._on_water_committed)
        completer = QCompleter(all_water_names(), self)
        completer.setFilterMode(Qt.MatchContains)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.setMaxVisibleItems(8)
        self._water_edit.setCompleter(completer)
        self._style()

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(660)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_tick)

    # ---- 子控件样式 / 布局 -------------------------------------------
    def _style(self) -> None:
        """分段按钮的配色必须逐主题过对比度，否则奶油/深色下会看不清。

        实测（WCAG 小字门槛 4.5）：
        - 未激活用 text_tertiary 只有 2.57/2.75/2.72 —— 不合格，改用 text_secondary（全部 ≥4.8）；
        - 激活用 accent 字配 accent_soft 底，奶油主题只有 2.18 —— 报废；
          改用 text 字配 accent_soft 底（9.77~15.02），靠底色和高亮描边区分选中。
        """
        p = Theme.palette()
        for key, btn in self._mode_buttons.items():
            active = key == self._mode
            # 顺序很重要：必须先 setFont 再 setStyleSheet。
            # 反过来的话样式表 polish 时会把字体刷回应用默认（13px），
            # 于是按钮比同一行的月相胶囊（10px）大一圈——实测踩过。
            btn.setFont(app_font(10, True))
            btn.setStyleSheet(
                "QPushButton {"
                f" background:{p.accent_soft if active else 'transparent'};"
                f" border:1px solid {p.accent if active else p.border};"
                " border-radius:7px;"
                f" color:{p.text if active else p.text_secondary};"
                f" padding:0px; }}"
                f"QPushButton:hover {{ background:{p.surface_selected};"
                f" border:1px solid {p.accent}; }}"
            )
        self._water_edit.setFont(app_font(11))
        self._water_edit.setStyleSheet(
            "QLineEdit {"
            f" background:{p.surface_alt}; border:1px solid {p.border};"
            " border-radius:7px; padding:2px 8px;"
            f" color:{p.text}; }}"
            f"QLineEdit:focus {{ border:1px solid {p.accent}; }}"
        )

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        # 手竿/路亚按钮靠右排，水体输入框在最后一行左侧
        x = self.width() - 20 - 46 * 2 - 6 - 132   # 132 给月相胶囊
        for key in ("rod", "lure"):
            self._mode_buttons[key].move(max(20, x), 8)
            x += 46 + 6
        self._water_edit.setGeometry(78, PANEL_H - 40, 158, 24)

    def set_prefs(self, water: str = "", mode: str = "rod") -> None:
        """外部（持久化状态）恢复水体与玩法，不触发回调。"""
        self._water = water or ""
        self._mode = mode if mode in ("rod", "lure") else "rod"
        self._water_edit.setText(self._water)
        for key, btn in self._mode_buttons.items():
            btn.setChecked(key == self._mode)
        self._style()

    def _on_mode(self, key: str) -> None:
        if key == self._mode:
            for k, btn in self._mode_buttons.items():
                btn.setChecked(k == self._mode)
            return
        self._mode = key
        for k, btn in self._mode_buttons.items():
            btn.setChecked(k == self._mode)
        self._style()
        self.changed.emit(self._water, self._mode)

    def _on_water_committed(self) -> None:
        text = self._water_edit.text().strip()
        if text == self._water:
            return
        self._water = text
        self.changed.emit(self._water, self._mode)

    # ---- 数据与动画 --------------------------------------------------
    def set_data(self, report: Optional[FishingReport], animate: bool = True) -> None:
        self.report = report
        # 换主题时 paintEvent 会自己取新调色板，但子控件不会——
        # 不在此重刷样式，深色主题下按钮会留着浅色的配色，直接看不清。
        self._style()
        if animate and _motion_enabled():
            self._anim.stop()
            self._t = 0.0
            self._anim.setStartValue(0.0)
            self._anim.setEndValue(1.0)
            self._anim.start()
        else:
            self._anim.stop()
            self._t = 1.0
        self.update()

    def _on_tick(self, value) -> None:
        self._t = float(value)
        self.update()

    def _fish(self, size: int, color: str):
        """缓存版小鱼图元，避免每帧重建 QPixmap。"""
        key = (size, color)
        if self._fish_key != key:
            self._fish_pix = glyph_icon("fish", size, color).pixmap(size, size)
            self._fish_key = key
        return self._fish_pix

    # ---- 绘制 --------------------------------------------------------
    def _score_color(self, palette, score: int) -> QColor:
        if score >= 66:
            return QColor(palette.accent)
        if score >= 52:
            return QColor("#D98A3D")
        return QColor(palette.text_tertiary)

    def _draw_wavy_rule(
        self, painter: QPainter, x0: float, x1: float, y: float, color: QColor
    ) -> None:
        """水波分隔线：两条相位错开的正弦，替掉直线上那股「表格味」。

        颜色用分隔线而不是硬编码的蓝——波纹的形状本身就够表达「水」了，
        染成蓝色在深色/复古主题下会跳出去。
        """
        painter.setBrush(Qt.NoBrush)
        for phase, alpha, amp in ((0.0, 230, 2.2), (math.pi, 110, 1.5)):
            pen = QPen(QColor(color), 1.0)
            pen.setColor(QColor(color.red(), color.green(), color.blue(), alpha))
            painter.setPen(pen)
            path = QPainterPath()
            x = x0
            first = True
            while x <= x1:
                yy = y + math.sin((x - x0) / 13.0 + phase) * amp
                if first:
                    path.moveTo(x, yy)
                    first = False
                else:
                    path.lineTo(x, yy)
                x += 4.0
            painter.drawPath(path)

    def _draw_chip(
        self, painter: QPainter, rect: QRectF, text: str, palette, strong: bool
    ) -> None:
        painter.setPen(QPen(QColor(palette.accent if strong else palette.border), 1))
        painter.setBrush(_with_alpha(palette.accent, 26) if strong else QColor(palette.surface))
        painter.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        painter.setPen(QColor(palette.accent if strong else palette.text_secondary))
        painter.drawText(rect, Qt.AlignCenter, text)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        w, h = self.width(), self.height()
        painter.setPen(QPen(QColor(p.border), 1))
        painter.setBrush(QColor(p.surface))
        painter.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 14, 14)

        report = self.report
        if report is None or not report.available:
            painter.setFont(_font(12))
            painter.setPen(QColor(p.text_tertiary))
            painter.drawText(self.rect(), Qt.AlignCenter, "天气数据不足，算不出鱼口")
            painter.end()
            return

        t = self._t
        left, right = 20.0, w - 20.0
        score_color = self._score_color(p, report.score)

        # ---- 标题行 ----
        painter.drawPixmap(int(left), 11, self._fish(16, p.accent))
        painter.setFont(_font(13, True))
        painter.setPen(QColor(p.text))
        painter.drawText(QRectF(left + 22, 9, 120, 20), Qt.AlignLeft | Qt.AlignVCenter, "钓鱼指数")
        painter.setFont(_font(10))
        painter.setPen(QColor(p.text_tertiary))
        # 副标题要给右侧的玩法按钮让位：窄窗口下省略，绝不压到按钮上
        sub_room = (w - 20 - 46 * 2 - 6 - 132 - 12) - (left + 86)
        if sub_room > 80:
            sub = painter.fontMetrics().elidedText(
                "天气数据推算 · 仅供娱乐，别再空军了", Qt.ElideRight, int(sub_room)
            )
            painter.drawText(QRectF(left + 86, 9, sub_room, 20), Qt.AlignLeft | Qt.AlignVCenter, sub)

        moon_text = f"{report.moon_name} · 亮面 {report.moon_illum * 100:.0f}%"
        painter.setFont(_font(10))
        mw = painter.fontMetrics().horizontalAdvance(moon_text) + 20
        chip = QRectF(right - mw, 8, mw, 24)
        painter.setPen(QPen(QColor(p.border), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(chip, 12, 12)
        painter.setPen(QColor(p.text_secondary))
        painter.drawText(chip, Qt.AlignCenter, moon_text)

        # ---- 结论：一句人话，前面蹲一条小鱼 ----
        painter.drawPixmap(int(left), 43, self._fish(14, score_color.name()))
        painter.setFont(_font(13, True))
        painter.setPen(QColor(p.text))
        painter.drawText(QRectF(left + 21, 39, right - left - 21, 24),
                         Qt.AlignLeft | Qt.AlignVCenter, report.headline)

        # ---- 左：弧形仪表 ----
        cx, cy, radius = left + 86, 152.0, 52.0
        rect = QRectF(cx - radius, cy - radius, radius * 2, radius * 2)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(_with_alpha(p.separator, 200), 9, Qt.SolidLine, Qt.RoundCap))
        painter.drawArc(rect, 210 * 16, -240 * 16)
        value = report.score / 100.0 * t
        if value > 0.001:
            painter.setPen(QPen(score_color, 9, Qt.SolidLine, Qt.RoundCap))
            painter.drawArc(rect, 210 * 16, int(-240 * 16 * value))

        shown = int(round(report.score * t))
        painter.setFont(_font(34, True))
        painter.setPen(score_color)
        painter.drawText(QRectF(cx - 62, cy - 24, 124, 48), Qt.AlignCenter, f"{shown}")

        painter.setFont(_font(15, True))
        painter.drawText(QRectF(left, cy + radius + 2, 172, 24), Qt.AlignCenter, report.grade)
        painter.setFont(_font(10))
        painter.setPen(QColor(p.text_tertiary))
        painter.drawText(QRectF(left, cy + radius + 28, 172, 16), Qt.AlignCenter, report.grade_note)

        painter.setFont(_font(9))
        painter.drawText(QRectF(left, cy + radius + 50, 172, 14), Qt.AlignCenter, "鱼获预期（开玩笑）")
        painter.setFont(_font(11, True))
        painter.setPen(QColor(p.text_secondary))
        painter.drawText(QRectF(left, cy + radius + 64, 172, 18), Qt.AlignCenter, report.catch_text)

        # ---- 右：六因子，两列三行 ----
        fx = left + 190
        fw = right - fx
        col_w = fw / 2.0
        for index, factor in enumerate(report.factors):
            x = fx + (index % 2) * col_w
            y = 92.0 + (index // 2) * 54.0

            painter.setFont(_font(10, True))
            painter.setPen(QColor(p.text_secondary))
            painter.drawText(QRectF(x, y, 30, 15), Qt.AlignLeft | Qt.AlignVCenter, factor.label)

            painter.setFont(_font(9))
            painter.setPen(QColor(p.text_tertiary))
            painter.drawText(QRectF(x + 30, y, col_w - 76, 15), Qt.AlignLeft | Qt.AlignVCenter,
                             factor.value_text)
            painter.drawText(QRectF(x + col_w - 48, y, 44, 15), Qt.AlignRight | Qt.AlignVCenter,
                             f"{factor.points}/{int(round(factor.weight * 100))}")

            bar_w = col_w - 16
            bar_y = y + 18
            painter.setPen(Qt.NoPen)
            painter.setBrush(_with_alpha(p.separator, 150))
            painter.drawRoundedRect(QRectF(x, bar_y, bar_w, 3.5), 1.75, 1.75)
            fill = bar_w * factor.ratio * t
            if fill > 0.5:
                painter.setBrush(_with_alpha(p.accent, 210 if factor.ratio >= 0.7 else 120))
                painter.drawRoundedRect(QRectF(x, bar_y, fill, 3.5), 1.75, 1.75)

            painter.setFont(_font(9))
            painter.setPen(QColor(p.text_tertiary))
            painter.drawText(QRectF(x, bar_y + 5, col_w - 16, 14), Qt.AlignLeft | Qt.AlignVCenter,
                             factor.note)

        # ---- 水波分隔线 ----
        self._draw_wavy_rule(painter, left, right, 296.0, QColor(p.separator))

        # ---- 今日鱼口曲线 ----
        painter.setFont(_font(11, True))
        painter.setPen(QColor(p.text))
        painter.drawText(QRectF(left, 304, 220, 18), Qt.AlignLeft | Qt.AlignVCenter, "今日鱼口曲线")
        painter.setFont(_font(9))
        painter.setPen(QColor(p.text_tertiary))
        painter.drawText(QRectF(right - 240, 304, 240, 18), Qt.AlignRight | Qt.AlignVCenter,
                         f"峰值 {report.peak_label} · {report.peak_score} 分")

        self._draw_curve(painter, p, QRectF(left, 324, right - left, 72), t)

        # ---- 时段 + 最佳日（同一行，左右各据一侧）----
        wy = 420.0
        if report.windows:
            painter.setFont(_font(9))
            painter.setPen(QColor(p.text_tertiary))
            painter.drawText(QRectF(left, wy, 54, 22), Qt.AlignLeft | Qt.AlignVCenter, "去这几段")
            x = left + 56
            for win in report.windows[:2]:
                text = f"{win.label} {win.start}–{win.end}"
                painter.setFont(_font(10, True))
                cw = painter.fontMetrics().horizontalAdvance(text) + 22
                if x + cw > right - 210:      # 给右侧「本周最佳」留位置
                    break
                self._draw_chip(painter, QRectF(x, wy, cw, 22), text, p, win.score >= 80)
                x += cw + 8
        else:
            painter.setFont(_font(10))
            painter.setPen(QColor(p.text_tertiary))
            painter.drawText(QRectF(left, wy, 300, 22), Qt.AlignLeft | Qt.AlignVCenter,
                             "今天没有像样的窗口，别硬去")

        best = report.days[report.best_index] if 0 <= report.best_index < len(report.days) else None
        if best is not None:
            painter.setFont(_font(10, True))
            painter.setPen(QColor(p.accent))
            painter.drawText(QRectF(right - 230, wy, 230, 22), Qt.AlignRight | Qt.AlignVCenter,
                             f"本周最佳 {best.date_label} {best.weekday} · {best.score}")

        # ---- 携带建议 ----
        painter.setFont(_font(9))
        painter.setPen(QColor(p.text_tertiary))
        painter.drawText(QRectF(left, 452, 50, 20), Qt.AlignLeft | Qt.AlignVCenter, "顺手带")
        x = left + 52
        for item in report.chips:
            painter.setFont(_font(9, True))
            cw = painter.fontMetrics().horizontalAdvance(item) + 18
            if x + cw > right:              # 窄窗口下不硬塞，宁可少画一个
                break
            self._draw_chip(painter, QRectF(x, 452, cw, 20), item, p, False)
            x += cw + 6

        # ---- 今天该钓谁 ----
        painter.setPen(QPen(QColor(p.separator), 1))
        painter.drawLine(QPointF(left, 484), QPointF(right, 484))

        painter.setFont(_font(11, True))
        painter.setPen(QColor(p.text))
        title = "今天该钓谁" if report.mode == "rod" else "今天该打谁"
        painter.drawText(QRectF(left, 492, 120, 18), Qt.AlignLeft | Qt.AlignVCenter, title)

        painter.setFont(_font(9))
        if report.closed_notice:
            painter.setPen(QColor("#D98A3D"))
            painter.drawText(QRectF(right - 380, 492, 380, 18), Qt.AlignRight | Qt.AlignVCenter,
                             f"⚠ {report.closed_notice}")
        else:
            painter.setPen(QColor(p.text_tertiary))
            desc = painter.fontMetrics().elidedText(report.water_desc, Qt.ElideRight, 380)
            painter.drawText(QRectF(right - 380, 492, 380, 18), Qt.AlignRight | Qt.AlignVCenter, desc)

        self._draw_species(painter, p, QRectF(left, 516, right - left, 76), t)

        # ---- 水体输入 ----
        painter.setFont(_font(9))
        painter.setPen(QColor(p.text_tertiary))
        painter.drawText(QRectF(left, PANEL_H - 40, 56, 24), Qt.AlignLeft | Qt.AlignVCenter, "钓点水体")
        painter.setFont(_font(9))
        painter.setPen(QColor(p.text_tertiary))
        note = "填了才知道那片水有什么鱼；留空按坐标推断流域"
        painter.drawText(QRectF(246, PANEL_H - 40, right - 246, 24),
                         Qt.AlignLeft | Qt.AlignVCenter | Qt.TextWordWrap, note)

        painter.end()

    def _draw_species(self, painter: QPainter, p, area: QRectF, t: float) -> None:
        """三张鱼种卡：适配度 + 类别水层 + 一句可直接照做的钓法。"""
        species = self.report.species if self.report else []
        if not species:
            painter.setFont(_font(10))
            painter.setPen(QColor(p.text_tertiary))
            painter.drawText(area, Qt.AlignLeft | Qt.AlignVCenter,
                             "这片水域暂时没有可推荐的鱼种，换个水体或换个玩法试试")
            return

        gap = 10.0
        card_w = (area.width() - gap * (len(species) - 1)) / max(1, len(species))
        for index, sp in enumerate(species):
            x = area.left() + index * (card_w + gap)
            rect = QRectF(x, area.top(), card_w, area.height())
            top1 = index == 0
            painter.setPen(QPen(QColor(p.accent if top1 else p.border), 1))
            painter.setBrush(_with_alpha(p.accent, 24) if top1 else QColor(p.surface))
            painter.drawRoundedRect(rect, 10, 10)

            # 名字 + 适配度
            painter.setFont(_font(12, True))
            painter.setPen(QColor(p.accent if top1 else p.text))
            painter.drawText(QRectF(x + 12, area.top() + 8, card_w - 60, 18),
                             Qt.AlignLeft | Qt.AlignVCenter, sp.name)
            painter.setFont(_font(14, True))
            painter.setPen(QColor(p.accent if sp.fit >= 66 else p.text_secondary))
            painter.drawText(QRectF(x + card_w - 56, area.top() + 6, 44, 20),
                             Qt.AlignRight | Qt.AlignVCenter, f"{int(sp.fit * t)}")

            # 类别 · 水层
            painter.setFont(_font(9))
            painter.setPen(QColor(p.text_tertiary))
            painter.drawText(QRectF(x + 12, area.top() + 27, card_w - 24, 14),
                             Qt.AlignLeft | Qt.AlignVCenter, f"{sp.category} · {sp.layer}")

            # 钓法（两行）
            painter.setPen(QColor(p.text_secondary))
            painter.drawText(QRectF(x + 12, area.top() + 43, card_w - 24, 28),
                             Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap, sp.tip)

    def _draw_curve(self, painter: QPainter, p, area: QRectF, t: float) -> None:
        """24 小时鱼口面积曲线：渐变填充 + 峰值鱼标 + 现在竖线。"""
        hours: List = self.report.hours if self.report else []
        if len(hours) < 2:
            return

        scores = [h.score for h in hours]
        lo = min(scores) - 6
        hi = max(scores) + 4
        span = max(1.0, hi - lo)

        def y_of(score: float) -> float:
            return area.bottom() - (score - lo) / span * area.height()

        step = area.width() / (len(hours) - 1)
        points = [QPointF(area.left() + i * step, y_of(s)) for i, s in enumerate(scores)]

        # 好口参考线
        good_y = y_of(66)
        if area.top() < good_y < area.bottom():
            pen = QPen(_with_alpha(p.separator, 170), 1)
            pen.setStyle(Qt.DashLine)
            painter.setPen(pen)
            painter.drawLine(QPointF(area.left(), good_y), QPointF(area.right(), good_y))

        # 面积填充：随入场进度从左往右长出来
        visible = max(2, int(len(points) * t))
        path = QPainterPath()
        path.moveTo(points[0].x(), area.bottom())
        for pt in points[:visible]:
            path.lineTo(pt)
        path.lineTo(points[visible - 1].x(), area.bottom())
        path.closeSubpath()
        grad = QLinearGradient(0, area.top(), 0, area.bottom())
        grad.setColorAt(0.0, _with_alpha(p.accent, 90))
        grad.setColorAt(1.0, _with_alpha(p.accent, 8))
        painter.setPen(Qt.NoPen)
        painter.setBrush(grad)
        painter.drawPath(path)

        # 曲线
        pen = QPen(QColor(p.accent), 2.0)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        line = QPainterPath()
        line.moveTo(points[0])
        for pt in points[1:visible]:
            line.lineTo(pt)
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(line)

        # 峰值：放一尾鱼，比三角标记有意思
        peak_index = max(range(len(scores)), key=lambda i: scores[i])
        if peak_index < visible:
            peak_pt = points[peak_index]
            painter.drawPixmap(
                int(peak_pt.x() - 7), int(peak_pt.y() - 19), self._fish(15, p.accent)
            )

        # 「现在」竖线
        now_x = points[0].x()
        pen = QPen(_with_alpha(p.text_tertiary, 160), 1)
        pen.setStyle(Qt.DotLine)
        painter.setPen(pen)
        painter.drawLine(QPointF(now_x, area.top()), QPointF(now_x, area.bottom()))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(p.text_tertiary))
        painter.drawEllipse(QPointF(now_x, y_of(scores[0])), 2.6, 2.6)

        # 时间刻度：每 4 小时
        painter.setFont(_font(9))
        painter.setPen(QColor(p.text_tertiary))
        for i, hour in enumerate(hours):
            if i % 4:
                continue
            painter.drawText(
                QRectF(points[i].x() - 20, area.bottom() + 2, 40, 14),
                Qt.AlignCenter,
                f"{hour.label}:00",
            )
