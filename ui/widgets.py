"""自定义控件集合：窗口按钮、分类按钮、工具卡片、流式布局与对话框。"""

from __future__ import annotations

import time
import uuid
from typing import List, Optional, Tuple

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPoint,
    QPointF,
    Property,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QUrl,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.agents.models import AgentState, Provider
from core.clipboard import DEFAULT_EXCLUDE_TEXT
from core.launcher import FILE_DIALOG_FILTER, pretty_path


def _device_has_battery() -> bool:
    """台式机没有电池：电池降帧开关对它没有意义，界面上要如实说明。"""
    try:
        import psutil

        return psutil.sensors_battery() is not None
    except Exception:
        return False
from core.models import APP_VERSION, Category, Tool
from core.paths import crash_log_path

from . import agent_art as art
from .agent_art import DEFAULT_SCALE, DEFAULT_SKIN
from .theme import (
    COLOR_NAMES,
    COLOR_NAMES_ZH,
    CATEGORY_ICONS,
    GLYPH_NAMES,
    Theme,
    app_icon,
    category_small_icon,
    category_tile_pixmap,
    device_pixel_ratio,
    glyph_icon,
    icon_from_file,
    icon_pixmap,
    looks_like_image_path,
    tint_for,
)


# 危险色：路径失效、删除等破坏性状态统一用它
_DANGER = "#E8605A"


def menu_style() -> str:
    p = Theme.palette()
    return (
        f"QMenu {{ background:{p.surface}; border:1px solid {p.border}; "
        f"border-radius:10px; padding:6px; }}"
        f"QMenu::item {{ padding:8px 26px 8px 12px; border-radius:6px; }}"
        f"QMenu::item:selected {{ background:{p.accent}; color:{p.accent_text}; }}"
        f"QMenu::separator {{ height:1px; background:{p.separator}; margin:5px 8px; }}"
    )


# ---------------------------------------------------------------------------
# 标题栏窗口按钮（替代 macOS 交通灯）
# ---------------------------------------------------------------------------


class WindowButton(QPushButton):
    """精致的图标式窗口按钮，关闭按钮悬停时变红。"""

    def __init__(self, symbol: str, tooltip: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.symbol = symbol
        self.setObjectName("windowButton")
        self.setToolTip(tooltip)
        self.setFixedSize(30, 30)
        self.setCursor(Qt.ArrowCursor)
        if symbol == "close":
            self.setProperty("close", True)
        self._refresh_icon()

    def _refresh_icon(self) -> None:
        p = Theme.palette()
        self.setIcon(glyph_icon(self.symbol, 15, p.window_btn))

    def refresh(self) -> None:
        self._refresh_icon()
        self.style().unpolish(self)
        self.style().polish(self)

    def enterEvent(self, event) -> None:  # noqa: N802
        if self.symbol == "close":
            self.setIcon(glyph_icon("close", 15, "#E8605A"))
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self.symbol == "close":
            self._refresh_icon()
        super().leaveEvent(event)


# ---------------------------------------------------------------------------
# 侧边栏分类按钮
# ---------------------------------------------------------------------------


def mix_color(a: QColor, b: QColor, t: float) -> QColor:
    """按 t（0→1）在两色之间插值，用来做悬停 / 选中的过渡。"""
    t = max(0.0, min(1.0, float(t)))
    return QColor(
        int(a.red() + (b.red() - a.red()) * t),
        int(a.green() + (b.green() - a.green()) * t),
        int(a.blue() + (b.blue() - a.blue()) * t),
        int(a.alpha() + (b.alpha() - a.alpha()) * t),
    )


class _MotionMixin:
    """给侧边栏条目用的「悬停 / 选中」缓动值。

    用 QVariantAnimation 而不是属性动画：这些类是纯 Python 自绘控件，
    没有元对象属性可绑，值动画最省事也最不会出岔子。
    """

    def _setup_motion(self, duration: int = 150) -> None:
        self._hov = 0.0
        self._sel = 0.0
        self._hov_anim = QVariantAnimation(self)
        self._hov_anim.setDuration(duration)
        self._hov_anim.valueChanged.connect(self._apply_hov)
        self._sel_anim = QVariantAnimation(self)
        self._sel_anim.setDuration(duration + 40)
        self._sel_anim.valueChanged.connect(self._apply_sel)

    def _apply_hov(self, value) -> None:
        self._hov = float(value)
        self.update()

    def _apply_sel(self, value) -> None:
        self._sel = float(value)
        self.update()

    def _animate_hover(self, target: float) -> None:
        self._hov_anim.stop()
        self._hov_anim.setStartValue(self._hov)
        self._hov_anim.setEndValue(float(target))
        self._hov_anim.start()

    def _animate_selected(self, target: float) -> None:
        self._sel_anim.stop()
        self._sel_anim.setStartValue(self._sel)
        self._sel_anim.setEndValue(float(target))
        self._sel_anim.start()


class CategoryButton(_MotionMixin, QFrame):
    """侧边栏中的单个分类入口。"""

    clicked = Signal(str)
    contextRequested = Signal(str, QPoint)

    def __init__(self, category: Category, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.category = category
        self.selected = False
        self.hovered = False
        self._focused = False
        self._setup_motion()
        self.setFixedHeight(42)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(f"分类：{category.name}")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(
            lambda pos: self.contextRequested.emit(self.category.id, pos)
        )

    def set_selected(self, selected: bool) -> None:
        if self.selected == selected:
            return
        self.selected = selected
        if selected:
            self._animate_selected(1.0)
        else:
            self._animate_selected(0.0)

    def enterEvent(self, event: QEvent) -> None:
        self.hovered = True
        self._animate_hover(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self.hovered = False
        self._animate_hover(0.0)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.category.id)

    def focusInEvent(self, event) -> None:  # noqa: N802
        self._focused = True
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802
        self._focused = False
        self.update()
        super().focusOutEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.clicked.emit(self.category.id)
            event.accept()
            return
        super().keyPressEvent(event)

    def refresh(self) -> None:
        self.update()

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
            painter.drawRoundedRect(rect, 8, 8)
        if sel > 0.01:
            pill = QColor(p.accent_soft)
            pill.setAlpha(int(255 * sel))
            painter.setBrush(pill)
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(rect, 8, 8)
            indicator = QRect(4, int(21 - 10 * sel), 3, int(20 * sel))
            painter.setBrush(QColor(p.accent))
            painter.drawRoundedRect(indicator, 1.5, 1.5)

        icon_color = mix_color(QColor(p.icon_tint), QColor(p.accent), sel)
        icon = category_small_icon(self.category.icon, 18, icon_color.name())
        painter.drawPixmap(15, 12, 18, 18, icon_pixmap(icon, 18))

        font = QFont()
        font.setPixelSize(Theme.px(13))
        font.setBold(sel > 0.5)
        painter.setFont(font)
        painter.setPen(mix_color(QColor(p.text), QColor(p.accent), sel))
        painter.drawText(43, 27, self.category.name)

        count_text = str(len(self.category.tools))
        count_font = QFont()
        count_font.setPixelSize(Theme.px(12))
        painter.setFont(count_font)
        metrics = QFontMetrics(count_font)
        count_width = metrics.horizontalAdvance(count_text)
        badge_rect = QRect(self.width() - count_width - 24, 13, count_width + 13, 18)
        painter.setBrush(mix_color(QColor(p.surface_alt), QColor(p.surface), sel))
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(badge_rect, 9, 9)
        painter.setPen(mix_color(QColor(p.text_tertiary), QColor(p.accent), sel))
        painter.drawText(badge_rect, Qt.AlignCenter, count_text)

        # 键盘焦点：Tab 过来时能一眼看到落点（QSS 全局关掉了原生 outline）
        if self._focused:
            focus = QColor(p.accent)
            focus.setAlpha(190)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(focus, 2))
            painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 7, 7)
        painter.end()


# ---------------------------------------------------------------------------
# 工具卡片
# ---------------------------------------------------------------------------


def _relative_time(timestamp: float) -> str:
    """把时间戳说成人话：刚刚 / N 分钟前 / N 小时前 / N 天前 / 月-日。"""
    if not timestamp:
        return "从未使用"
    delta = max(0.0, time.time() - timestamp)
    if delta < 60:
        return "刚刚"
    if delta < 3600:
        return f"{int(delta // 60)} 分钟前"
    if delta < 86400:
        return f"{int(delta // 3600)} 小时前"
    if delta < 86400 * 7:
        return f"{int(delta // 86400)} 天前"
    return time.strftime("%m-%d", time.localtime(timestamp))


def _tip_tile(icon: Optional[QIcon], tint: QColor, size: int = 44) -> QPixmap:
    """悬浮框左侧的图标块：真实图标直接居中，缺省时才用淡色底 + 兜底字形。

    全程按物理像素绘制、最后再统一设置 DPR：逻辑坐标与物理坐标一旦混用，
    图标就会偏离圆心。另外图标按**实际宽高比**等比缩放后再居中——
    QIcon.pixmap(w, h) 遇到非正方形图标（自绘 logo、宽字标）只返回 w×h' 的
    窄条，若按正方形内框定位，图标就会整体偏向一侧。
    """
    ratio = device_pixel_ratio()
    side = max(1, int(round(size * ratio)))
    pixmap = QPixmap(side, side)
    pixmap.fill(Qt.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

    # 只有没有真正图标时才画淡色底 + 兜底字形；分类纸面方片和程序图标
    # 本身就自带完整造型，再套一层底板会显得重复、发脏。
    sample = max(1, int(round(side * 0.56)))
    if icon is not None and not icon.isNull():
        drawn = icon.pixmap(sample, sample)
    else:
        background = QColor(tint)
        background.setAlpha(30 if not Theme.dark else 46)
        painter.setPen(Qt.NoPen)
        painter.setBrush(background)
        radius = side * 0.28
        painter.drawRoundedRect(QRectF(0, 0, side, side), radius, radius)
        drawn = glyph_icon("launch", sample, tint.name()).pixmap(sample, sample)
    if drawn.isNull() or drawn.width() == 0:
        painter.end()
        pixmap.setDevicePixelRatio(ratio)
        return pixmap

    # 用真实宽高比缩放：接近正方形的图标占 56%，长条 / 矮宽图放大到 68% 才不会显小
    gw, gh = drawn.width(), drawn.height()
    aspect = gw / gh if gh else 1.0
    box = side * (0.56 if 0.72 <= aspect <= 1.38 else 0.68)
    if gw >= gh:
        draw_w, draw_h = box, box * gh / gw
    else:
        draw_w, draw_h = box * gw / gh, box
    target = QRectF((side - draw_w) / 2.0, (side - draw_h) / 2.0, draw_w, draw_h)
    painter.drawPixmap(target, drawn, QRectF(drawn.rect()))
    painter.end()

    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def _tip_chip(text: str, foreground: str, background: str, bold: bool = False) -> QLabel:
    """悬浮框里的信息胶囊。"""
    chip = QLabel(text)
    font = QFont()
    font.setPixelSize(Theme.px(10))
    font.setBold(bold)
    chip.setFont(font)
    chip.setStyleSheet(
        f"color:{foreground}; background:{background}; border:none; "
        "border-radius:8px; padding:2px 7px;"
    )
    return chip


class CardTip(QFrame):
    """软件卡片悬浮框：图标 + 名称 + 版本 + 详细介绍 + 使用信息。

    Qt.ToolTip 顶级窗口：不接收鼠标、不抢焦点，鼠标离开卡片即消失。
    背景、阴影与指向卡片的小尖角全部自绘——QSS 做不出柔和投影，
    多层描边在圆角处还会留脏边。
    """

    PAD = 13  # 四周为阴影预留的空间
    RADIUS = 14

    def __init__(self):
        super().__init__(None, Qt.ToolTip | Qt.FramelessWindowHint)
        self.setObjectName("cardTip")
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self._tint = QColor("#4A8FE7")
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(self.PAD + 16, self.PAD + 15, self.PAD + 16, self.PAD + 14)
        self._layout.setSpacing(0)
        self.hide()

    # ---------- 自绘背景 ----------

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        body = QRectF(self.rect()).adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)
        radius = self.RADIUS

        # 柔和投影：多层低透明度圆角，越外层越大越淡
        base_alpha = 9 if Theme.dark else 7
        painter.setPen(Qt.NoPen)
        for step in range(6, 0, -1):
            alpha = int(base_alpha * (7 - step) / 3 + 3)
            layer = QColor(0, 0, 0, alpha)
            painter.setBrush(layer)
            painter.drawRoundedRect(
                body.adjusted(-step * 0.9, -step * 0.5 + 1.2, step * 0.9, step * 1.1),
                radius + step * 0.6,
                radius + step * 0.6,
            )

        # 指向卡片的小尖角（先填底色，再补两条描边，避免与主体接缝处出现竖线）
        caret_center = body.top() + 38
        caret = QPainterPath()
        caret.moveTo(body.left() + 1.0, caret_center - 7.0)
        caret.lineTo(body.left() - 6.5, caret_center)
        caret.lineTo(body.left() + 1.0, caret_center + 7.0)
        caret.closeSubpath()
        painter.setBrush(QColor(p.surface))
        painter.setPen(Qt.NoPen)
        painter.drawPath(caret)

        body_path = QPainterPath()
        body_path.addRoundedRect(body, radius, radius)
        painter.fillPath(body_path, QColor(p.surface))

        # 顶部一道极细的分类色晕，让浮框与卡片同气
        painter.save()
        painter.setClipPath(body_path)
        gradient = QLinearGradient(body.topLeft(), QPointF(body.left(), body.top() + 3.2))
        top_color = QColor(self._tint)
        top_color.setAlpha(150)
        clear = QColor(self._tint)
        clear.setAlpha(0)
        gradient.setColorAt(0.0, top_color)
        gradient.setColorAt(1.0, clear)
        painter.fillRect(QRectF(body.left(), body.top(), body.width(), 3.2), gradient)
        painter.restore()

        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(p.border), 1))
        painter.drawPath(body_path)

        # 尖角的两条斜边
        painter.setPen(QPen(QColor(p.border), 1))
        painter.drawLine(
            QPointF(body.left() - 6.5, caret_center), QPointF(body.left() + 0.5, caret_center - 7.0)
        )
        painter.drawLine(
            QPointF(body.left() - 6.5, caret_center), QPointF(body.left() + 0.5, caret_center + 7.0)
        )
        painter.end()

    # ---------- 内容 ----------

    def show_for(
        self,
        tool: Tool,
        anchor: QPoint,
        icon: Optional[QIcon] = None,
        usage: Optional[dict] = None,
        meta: str = "",
        tint: Optional[str] = None,
    ) -> None:
        p = Theme.palette()
        self._tint = QColor(tint) if tint else QColor(p.accent)

        while self._layout.count():
            item = self._layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                # 先解除父子关系再 deleteLater：否则旧内容会一直画在浮框上，
                # 直到事件循环真正回收（切换工具时会看到两层文字叠在一起）
                widget.setParent(None)
                widget.deleteLater()

        # —— 头部：图标块 + 名称/版本 + 分类与状态 ——
        header = QWidget()
        header.setStyleSheet("background:transparent;")
        header_row = QHBoxLayout(header)
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(11)

        icon_label = QLabel()
        icon_label.setFixedSize(44, 44)
        icon_label.setPixmap(_tip_tile(icon, self._tint))
        header_row.addWidget(icon_label, 0, Qt.AlignTop)

        text_column = QVBoxLayout()
        text_column.setSpacing(5)
        text_column.setContentsMargins(0, 1, 0, 0)

        name_row = QHBoxLayout()
        name_row.setSpacing(7)
        name_label = QLabel(tool.name)
        name_font = QFont()
        name_font.setPixelSize(Theme.px(14))
        name_font.setBold(True)
        name_label.setFont(name_font)
        name_label.setStyleSheet(f"color:{p.text}; background:transparent;")
        name_row.addWidget(name_label)
        if tool.version:
            name_row.addWidget(_tip_chip(tool.version, p.accent, p.accent_soft, bold=True))
        name_row.addStretch()
        text_column.addLayout(name_row)

        if meta:
            meta_label = QLabel(meta)
            meta_font = QFont()
            meta_font.setPixelSize(Theme.px(11))
            meta_label.setFont(meta_font)
            meta_label.setStyleSheet(f"color:{p.text_tertiary}; background:transparent;")
            text_column.addWidget(meta_label)

        header_row.addLayout(text_column, 1)
        self._layout.addWidget(header)

        # —— 详细介绍 ——
        body = (tool.detail or "").strip() or (tool.description or "").strip()
        self._layout.addSpacing(11)
        self._layout.addWidget(self._divider())
        self._layout.addSpacing(10)

        if body:
            detail_label = QLabel(body)
            detail_font = QFont()
            detail_font.setPixelSize(Theme.px(12))
            detail_label.setFont(detail_font)
            detail_label.setWordWrap(True)
            detail_label.setMaximumWidth(322)
            detail_label.setStyleSheet(
                f"color:{p.text_secondary}; background:transparent; line-height:150%;"
            )
            self._layout.addWidget(detail_label)
        else:
            hint = QLabel("还没有填写详细介绍")
            hint_font = QFont()
            hint_font.setPixelSize(Theme.px(12))
            hint.setFont(hint_font)
            hint.setStyleSheet(f"color:{p.text_tertiary}; background:transparent;")
            self._layout.addWidget(hint)

        # —— 尾部：使用信息 ——
        footer = QWidget()
        footer.setStyleSheet("background:transparent;")
        footer_row = QHBoxLayout(footer)
        footer_row.setContentsMargins(0, 0, 0, 0)
        footer_row.setSpacing(6)

        count = int((usage or {}).get("count", 0))
        last = float((usage or {}).get("last", 0) or 0)
        if count:
            footer_row.addWidget(_tip_chip(f"启动 {count} 次", p.text_secondary, p.surface_alt))
        if last:
            footer_row.addWidget(
                _tip_chip(f"最近 {_relative_time(last)}", p.text_secondary, p.surface_alt)
            )
        if not count and not last:
            footer_row.addWidget(_tip_chip("尚未启动过", p.text_tertiary, p.surface_alt))
        footer_row.addStretch()
        if tool.path:
            footer_row.addWidget(_tip_chip(pretty_path(tool.path), p.text_tertiary, p.surface_alt))

        self._layout.addSpacing(10)
        self._layout.addWidget(self._divider())
        self._layout.addSpacing(9)
        self._layout.addWidget(footer)

        # 失效说明放最后一行，颜色是这一块唯一的红
        if tool.path_state == "missing":
            warn = QLabel("程序路径已失效 · 右键卡片「重新定位」即可修复")
            warn_font = QFont()
            warn_font.setPixelSize(Theme.px(11))
            warn.setFont(warn_font)
            warn.setStyleSheet(f"color:{_DANGER}; background:transparent;")
            self._layout.addSpacing(7)
            self._layout.addWidget(warn)

        self.adjustSize()

        # 屏幕边界修正：默认出现在卡片右侧，放不下则贴边
        screen = self.screen() or QGuiApplication.primaryScreen()
        available = screen.availableGeometry() if screen is not None else None
        x, y = anchor.x(), anchor.y()
        if available is not None:
            if x + self.width() > available.right() - 8:
                x = available.right() - self.width() - 8
            y = min(y, available.bottom() - self.height() - 8)
            x = max(x, available.left() + 8)
            y = max(y, available.top() + 8)
        self.move(x, y)
        self.show()
        self.raise_()

    @staticmethod
    def _divider() -> QFrame:
        p = Theme.palette()
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background:{p.separator}; border:none;")
        return line


_CARD_TIP: Optional[CardTip] = None
# 悬浮框总开关（设置里可关掉；关掉后卡片悬停只做高亮，不再弹窗）
_CARD_TIPS_ENABLED = True


def set_card_tips_enabled(enabled: bool) -> None:
    global _CARD_TIPS_ENABLED
    _CARD_TIPS_ENABLED = bool(enabled)
    if not _CARD_TIPS_ENABLED:
        _hide_card_tip()


def card_tips_enabled() -> bool:
    return _CARD_TIPS_ENABLED


def _show_card_tip(
    tool: Tool,
    anchor: QPoint,
    icon: Optional[QIcon] = None,
    usage: Optional[dict] = None,
    meta: str = "",
    tint: Optional[str] = None,
) -> None:
    global _CARD_TIP
    if _CARD_TIP is None:
        _CARD_TIP = CardTip()
    _CARD_TIP.show_for(tool, anchor, icon, usage, meta, tint)


def _hide_card_tip() -> None:
    if _CARD_TIP is not None:
        _CARD_TIP.hide()


class ToolCard(QFrame):
    """工具网格中的卡片。双击启动，右键呼出菜单，悬停展示详情浮框。"""

    launched = Signal(str)
    editRequested = Signal(str)
    removeRequested = Signal(str)
    revealRequested = Signal(str)
    moveRequested = Signal(str, int)
    relocateRequested = Signal(str)

    CARD_WIDTH = 226
    CARD_HEIGHT = 158

    def __init__(
        self,
        tool: Tool,
        category: Category,
        custom_mode: bool = False,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.tool = tool
        self.category = category
        self.custom_mode = custom_mode
        self.hovered = False
        self.kb_selected = False
        self._focused = False
        self.extra_icon: Optional[QIcon] = None
        self.usage: Optional[dict] = None
        self.setFixedSize(self.CARD_WIDTH, self.CARD_HEIGHT)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(f"{tool.name}，{tool.description or '未填写描述'}")
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

        self._tip_timer = QTimer(self)
        self._tip_timer.setSingleShot(True)
        self._tip_timer.setInterval(550)
        self._tip_timer.timeout.connect(self._show_tip)

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(18)
        shadow.setOffset(0, 2)
        shadow.setColor(QColor(0, 0, 0, 12))
        self.setGraphicsEffect(shadow)

        # 悬停时阴影"抬起"：用动画推 blur/offset/alpha，卡片才有被托起的手感
        self._hover_p = 0.0
        self._lift = QVariantAnimation(self)
        self._lift.setDuration(180)
        self._lift.setEasingCurve(QEasingCurve.OutCubic)
        self._lift.valueChanged.connect(self._apply_lift)

    def _apply_lift(self, value) -> None:
        self._hover_p = float(value)
        effect = self.graphicsEffect()
        if isinstance(effect, QGraphicsDropShadowEffect):
            t = self._hover_p
            effect.setBlurRadius(18 + 9 * t)
            effect.setOffset(0, 2 + 3.2 * t)
            effect.setColor(QColor(0, 0, 0, int(12 + 14 * t)))
        self.update()

    def _animate_lift(self, target: float) -> None:
        self._lift.stop()
        self._lift.setStartValue(self._hover_p)
        self._lift.setEndValue(float(target))
        self._lift.start()

    def _show_tip(self) -> None:
        if not self.hovered or not _CARD_TIPS_ENABLED:
            return
        state = {"ready": "已就绪", "missing": "路径失效"}.get(self.tool.path_state, "待绑定")
        meta = f"{self.category.name} · {state}"
        _show_card_tip(
            self.tool,
            self.mapToGlobal(QPoint(self.width() + 10, 6)),
            icon=self.extra_icon,
            usage=self.usage,
            meta=meta,
            tint=tint_for(self.category.color)[0],
        )

    def set_extra_icon(self, icon: Optional[QIcon]) -> None:
        self.extra_icon = icon
        self.update()

    def set_usage(self, usage: Optional[dict]) -> None:
        """注入该工具的启动统计（次数 / 最后启动时间），供悬浮框展示。"""
        self.usage = usage

    def set_keyboard_selected(self, selected: bool) -> None:
        """键盘导航选中态：比悬停更明确的一圈细环 + 外晕。"""
        if self.kb_selected != selected:
            self.kb_selected = selected
            self.update()

    def refresh(self) -> None:
        self.update()

    def enterEvent(self, event: QEvent) -> None:
        self.hovered = True
        self._tip_timer.start()
        self._animate_lift(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self.hovered = False
        self._tip_timer.stop()
        _hide_card_tip()
        self._animate_lift(0.0)
        super().leaveEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            _hide_card_tip()
            self.launched.emit(self.tool.id)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        _hide_card_tip()
        super().mousePressEvent(event)

    def focusInEvent(self, event) -> None:  # noqa: N802
        self._focused = True
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802
        self._focused = False
        self.update()
        super().focusOutEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            _hide_card_tip()
            self.launched.emit(self.tool.id)
            event.accept()
            return
        if event.key() == Qt.Key_Menu or (
            event.key() == Qt.Key_F10 and event.modifiers() & Qt.ShiftModifier
        ):
            self._show_context_menu(self.rect().center())
            event.accept()
            return
        super().keyPressEvent(event)

    def _show_context_menu(self, position: QPoint) -> None:
        p = Theme.palette()
        menu = QMenu(self)
        menu.setStyleSheet(menu_style())
        if not self.custom_mode and not self.tool.is_ready:
            # 普通模式下待绑定的卡片：不给任何修改入口
            hint = menu.addAction(glyph_icon("lock", 15, p.text_tertiary), "待绑定 · 自定义模式中可设置")
            hint.setEnabled(False)
            menu.exec(self.mapToGlobal(position))
            return
        if self.tool.path_state == "missing":
            # 路径失效：把「重新定位」放到第一项，别让人先踩一次启动失败
            menu.addAction(
                glyph_icon("folder", 15, p.text),
                "重新定位…",
                lambda: self.relocateRequested.emit(self.tool.id),
            )
            lost = menu.addAction(glyph_icon("launch", 15, p.text_tertiary), "程序文件已失效", None)
            lost.setEnabled(False)
        else:
            menu.addAction(glyph_icon("launch", 15, p.text), "启动工具", lambda: self.launched.emit(self.tool.id))
            if self.tool.path:
                menu.addAction(glyph_icon("folder", 15, p.text), "打开所在文件夹", lambda: self.revealRequested.emit(self.tool.id))
        if self.custom_mode:
            menu.addSeparator()
            menu.addAction(glyph_icon("up", 15, p.text), "上移", lambda: self.moveRequested.emit(self.tool.id, -1))
            menu.addAction(glyph_icon("down", 15, p.text), "下移", lambda: self.moveRequested.emit(self.tool.id, 1))
            menu.addAction(glyph_icon("edit", 15, p.text), "编辑…", lambda: self.editRequested.emit(self.tool.id))
            danger = menu.addAction(glyph_icon("trash", 15, p.text), "移除", lambda: self.removeRequested.emit(self.tool.id))
            danger.setIcon(glyph_icon("trash", 15, "#E8605A"))
        menu.exec(self.mapToGlobal(position))

    def paintEvent(self, event) -> None:
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        rect = self.rect().adjusted(1, 1, -2, -2)
        selected = self.kb_selected or self._focused
        lift = 1.0 if selected else self._hover_p
        edge = mix_color(QColor(p.border), QColor(p.accent), lift * (0.85 if selected else 0.55))
        painter.setBrush(mix_color(QColor(p.surface), QColor(p.surface_hover), self._hover_p * 0.9))
        painter.setPen(QPen(edge, 2.0 if selected else 1.0))
        painter.drawRoundedRect(rect, 12, 12)
        if selected:
            glow = QColor(p.accent)
            glow.setAlpha(34)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(glow, 4))
            painter.drawRoundedRect(rect.adjusted(2, 2, -2, -2), 10, 10)

        # 分类图标（高 DPI 渲染）；路径失效时降透明度，让"坏"这件事第一眼可见
        state = self.tool.path_state
        painter.setOpacity(0.48 if state == "missing" else 1.0)
        if self.extra_icon and not self.extra_icon.isNull():
            painter.drawPixmap(18, 18, 52, 52, icon_pixmap(self.extra_icon, 52))
        else:
            pixmap = category_tile_pixmap(self.category.icon, self.category.color, 52)
            painter.drawPixmap(18, 18, 52, 52, pixmap)
        painter.setOpacity(1.0)
        if state == "missing":
            painter.setPen(QPen(QColor(p.surface), 2))
            painter.setBrush(QColor(_DANGER))
            painter.drawEllipse(QRect(58, 14, 11, 11))

        # 名称：精密字阶， semibold
        name_font = QFont()
        name_font.setPixelSize(Theme.px(14))
        name_font.setBold(True)
        painter.setFont(name_font)
        painter.setPen(QColor(p.text))
        painter.drawText(18, 94, self.tool.name)

        # 描述
        desc_font = QFont()
        desc_font.setPixelSize(Theme.px(12))
        painter.setFont(desc_font)
        painter.setPen(QColor(p.text_secondary))
        metrics = QFontMetrics(desc_font)
        description = metrics.elidedText(self.tool.description, Qt.ElideRight, self.width() - 36)
        painter.drawText(18, 115, description)

        # 底部状态：三态标签（已就绪 / 路径失效 / 待绑定）
        if state == "ready":
            status_text = "已就绪"
            status_bg = QColor(p.accent_soft)
            status_fg = QColor(p.accent_on_soft or p.accent)
        elif state == "missing":
            status_text = "路径失效"
            status_bg = QColor(232, 96, 90, 32)
            status_fg = QColor(_DANGER)
        else:
            status_text = "待绑定"
            status_bg = QColor(p.surface_alt)
            status_fg = QColor(p.text_secondary)
        status_font = QFont()
        status_font.setPixelSize(Theme.px(12))
        painter.setFont(status_font)
        metrics = QFontMetrics(status_font)
        status_width = metrics.horizontalAdvance(status_text) + 18
        status_rect = QRect(18, 126, status_width, 20)
        painter.setBrush(status_bg)
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(status_rect, 9.5, 9.5)
        painter.setPen(status_fg)
        painter.drawText(status_rect, Qt.AlignCenter, status_text)

        # 启动按钮：圆形微按钮，跟着悬停一起亮起来
        button_rect = QRect(self.width() - 46, 123, 28, 28)
        active = self.hovered or self.kb_selected or self._focused
        painter.setBrush(QColor(p.accent if active else p.surface_alt))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(button_rect)
        arrow = glyph_icon("arrow", 13, p.accent_text if active else p.accent)
        painter.drawPixmap(button_rect.center().x() - 6, button_rect.center().y() - 6, 12, 12, icon_pixmap(arrow, 12))
        painter.end()


class AddToolCard(QFrame):
    """网格末尾的“添加工具”入口。"""

    clicked = Signal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.hovered = False
        self._focused = False
        self.setFixedSize(ToolCard.CARD_WIDTH, ToolCard.CARD_HEIGHT)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("添加工具")
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def enterEvent(self, event: QEvent) -> None:
        self.hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self.hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.clicked.emit()

    def focusInEvent(self, event) -> None:  # noqa: N802
        self._focused = True
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802
        self._focused = False
        self.update()
        super().focusOutEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.clicked.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def refresh(self) -> None:
        self.update()

    def paintEvent(self, event) -> None:
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = self.rect().adjusted(1, 1, -2, -2)
        active = self.hovered or self._focused
        painter.setBrush(QColor(p.surface if active else Qt.transparent))
        painter.setPen(
            QPen(QColor(p.accent if active else p.border), 2 if self._focused else 1, Qt.DashLine)
        )
        painter.drawRoundedRect(rect, 12, 12)

        icon = glyph_icon("plus", 26, p.accent if active else p.text_tertiary)
        painter.drawPixmap((self.width() - 28) // 2, 50, 28, 28, icon_pixmap(icon, 28))
        font = QFont()
        font.setPixelSize(Theme.px(12))
        painter.setFont(font)
        painter.setPen(QColor(p.accent if active else p.text_secondary))
        painter.drawText(self.rect().adjusted(0, 92, 0, 0), Qt.AlignHCenter | Qt.AlignTop, "添加工具")
        painter.end()


# ---------------------------------------------------------------------------
# 流式布局
# ---------------------------------------------------------------------------


class FlowLayout(QLayout):
    """自动换行的卡片布局。"""

    def __init__(self, parent: Optional[QWidget] = None, spacing: int = 20, margin: int = 4):
        super().__init__(parent)
        self._items: List = []
        self._spacing = spacing
        self.setContentsMargins(margin, margin, margin, margin)

    def addItem(self, item) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int):
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self) -> Qt.Orientations:
        return Qt.Orientations(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        size += QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        return size

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        x, y = rect.x(), rect.y()
        line_height = 0
        margins = self.contentsMargins()
        effective_right = rect.right() - margins.right()
        for item in self._items:
            item_size = item.sizeHint()
            if item_size.width() <= 0 or item_size.height() <= 0:
                widget = item.widget()
                if widget is not None:
                    item_size = widget.size()
            next_x = x + item_size.width() + self._spacing
            if next_x - self._spacing > effective_right and line_height > 0:
                x = rect.x() + margins.left()
                y += line_height + self._spacing
                next_x = x + item_size.width() + self._spacing
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), item_size))
            x = next_x
            line_height = max(line_height, item_size.height())
        return y + line_height - rect.y() + margins.bottom()


# ---------------------------------------------------------------------------
# 轻提示
# ---------------------------------------------------------------------------


class Toast(QLabel):
    """底部浮出的轻量提示条。"""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAlignment(Qt.AlignCenter)
        self.setFixedHeight(38)
        self.setMargin(0)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.hide()
        self._effect = QGraphicsOpacityEffect(self)
        self._effect.setOpacity(0)
        self.setGraphicsEffect(self._effect)
        self._animation = QPropertyAnimation(self._effect, b"opacity", self)
        self._animation.setDuration(180)
        self._animation.setEasingCurve(QEasingCurve.OutCubic)
        # 从下方 14px 处滑上来，提示才有"浮出"的动势
        self._slide = QPropertyAnimation(self, b"pos", self)
        self._slide.setDuration(230)
        self._slide.setEasingCurve(QEasingCurve.OutCubic)

    def show_message(self, text: str, success: bool = True) -> None:
        p = Theme.palette()
        self.setText(text)
        self.setStyleSheet(
            f"color:{p.accent_text}; "
            f"background:{'rgba(40,200,110,0.96)' if success else 'rgba(232,96,90,0.96)'};"
            "border-radius:19px; padding:0 20px; font-size:12px; font-weight:600;"
        )
        self.adjustSize()
        self.setFixedHeight(38)
        parent_rect = self.parentWidget().rect()
        target = QPoint((parent_rect.width() - self.width()) // 2, parent_rect.height() - self.height() - 28)
        self.move(target.x(), target.y() + 14)
        self.raise_()
        self.show()
        self._animation.stop()
        self._animation.setStartValue(self._effect.opacity())
        self._animation.setEndValue(1)
        self._animation.start()
        self._slide.stop()
        self._slide.setStartValue(QPoint(target.x(), target.y() + 14))
        self._slide.setEndValue(target)
        self._slide.start()
        QTimer.singleShot(2200, self._fade_out)

    def _fade_out(self) -> None:
        self._animation.stop()
        self._animation.setStartValue(1)
        self._animation.setEndValue(0)
        self._animation.start()
        QTimer.singleShot(200, self.hide)


# ---------------------------------------------------------------------------
# 对话框
# ---------------------------------------------------------------------------


class ToggleSwitch(QWidget):
    """苹果式开关：圆角轨道 + 白色滑块，切换时滑块平滑滑动。"""

    toggled = Signal(bool)

    W = 44
    H = 26

    def __init__(self, checked: bool = False, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._checked = bool(checked)
        self._pos = 1.0 if checked else 0.0
        self._hovered = False
        self.setFixedSize(self.W, self.H)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        # 自绘开关也接键盘：Tab 能落脚，空格/回车能切换。
        self.setFocusPolicy(Qt.StrongFocus)

        self._anim = QPropertyAnimation(self, b"knob", self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    # 供 QPropertyAnimation 驱动的滑块位置（0 = 关，1 = 开）
    def _get_knob(self) -> float:
        return self._pos

    def _set_knob(self, value: float) -> None:
        self._pos = max(0.0, min(1.0, float(value)))
        self.update()

    knob = Property(float, _get_knob, _set_knob)

    def isChecked(self) -> bool:  # noqa: N802
        return self._checked

    def setChecked(self, checked: bool, animate: bool = True) -> None:  # noqa: N802
        checked = bool(checked)
        if checked == self._checked:
            return
        self._checked = checked
        self._anim.stop()
        if animate:
            self._anim.setStartValue(self._pos)
            self._anim.setEndValue(1.0 if checked else 0.0)
            self._anim.start()
        else:
            self._set_knob(1.0 if checked else 0.0)
        self.toggled.emit(checked)

    def enterEvent(self, event: QEvent) -> None:  # noqa: N802
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:  # noqa: N802
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.setChecked(not self._checked)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self.setChecked(not self._checked)
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        if not self.isEnabled():
            # 自绘控件不吃 QSS 的 disabled 配色，得自己压透明度，
            # 否则"总开关关了、下面几个还是亮的"，看着像没生效
            painter.setOpacity(0.35)

        track = QRectF(0.5, 0.5, self.W - 1.0, self.H - 1.0)
        on_color = QColor(p.accent)
        off_color = QColor(p.surface_alt if Theme.dark else p.border)
        # 滑动过程中在两种底色间插值，避免中途出现生硬色块
        mix = self._pos
        fill = QColor(
            int(off_color.red() + (on_color.red() - off_color.red()) * mix),
            int(off_color.green() + (on_color.green() - off_color.green()) * mix),
            int(off_color.blue() + (on_color.blue() - off_color.blue()) * mix),
        )
        painter.setPen(QPen(QColor(p.border), 1) if mix < 0.5 else Qt.NoPen)
        painter.setBrush(fill)
        painter.drawRoundedRect(track, track.height() / 2.0, track.height() / 2.0)

        size = self.H - 5.0
        left = 2.5
        right = self.W - size - 2.5
        x = left + (right - left) * self._pos
        knob_rect = QRectF(x, 2.5, size, size)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 26))
        painter.drawEllipse(knob_rect.adjusted(0, 1.2, 0, 1.2))
        painter.setBrush(QColor(p.surface))
        painter.drawEllipse(knob_rect)
        painter.end()


class SegmentBar(QWidget):
    """分段控件：等宽胶囊，选中项浮起为白色卡片，用于页内分类切换。"""

    changed = Signal(int)

    HEIGHT = 36
    PAD = 3

    def __init__(self, items: List[str], current: int = 0, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.items = list(items)
        self._current = max(0, min(current, len(self.items) - 1))
        self._hover = -1
        self.setFixedHeight(self.HEIGHT)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def current(self) -> int:
        return self._current

    def sizeHint(self) -> QSize:  # noqa: N802
        """按文字宽度给一个合理的最小宽度：放进带对齐的布局里也不会被压成 0。"""
        font = QFont()
        font.setPixelSize(Theme.px(12))
        font.setBold(True)
        metrics = QFontMetrics(font)
        width = sum(metrics.horizontalAdvance(item) for item in self.items)
        width += 26 * len(self.items) + self.PAD * 2 + 8
        return QSize(max(120, width), self.HEIGHT)

    def set_current(self, index: int, emit: bool = False) -> None:
        index = max(0, min(index, len(self.items) - 1))
        if index == self._current:
            return
        self._current = index
        self.update()
        if emit:
            self.changed.emit(index)

    def _item_rects(self) -> List[QRectF]:
        inner = QRectF(self.PAD, self.PAD, self.width() - self.PAD * 2, self.height() - self.PAD * 2)
        if not self.items:
            return []
        step = inner.width() / len(self.items)
        return [QRectF(inner.left() + step * i, inner.top(), step, inner.height()) for i in range(len(self.items))]

    def _index_at(self, x: float) -> int:
        for index, rect in enumerate(self._item_rects()):
            if rect.left() <= x <= rect.right():
                return index
        return -1

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        hover = self._index_at(event.position().x())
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
            index = self._index_at(event.position().x())
            if index >= 0 and index != self._current:
                self.set_current(index, emit=True)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        if not self.isEnabled():
            # 同 ToggleSwitch：自绘控件要自己表态，别让禁用项看着还能点
            painter.setOpacity(0.35)

        track = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        painter.setPen(QPen(QColor(p.border), 1))
        painter.setBrush(QColor(p.surface_alt))
        painter.drawRoundedRect(track, self.HEIGHT / 2.0, self.HEIGHT / 2.0)

        rects = self._item_rects()
        for index, rect in enumerate(rects):
            selected = index == self._current
            if selected:
                pill = rect.adjusted(1.5, 1.5, -1.5, -1.5)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(0, 0, 0, 16))
                painter.drawRoundedRect(pill.adjusted(0, 1.4, 0, 1.4), pill.height() / 2.0, pill.height() / 2.0)
                painter.setBrush(QColor(p.surface))
                painter.setPen(QPen(QColor(p.border), 1))
                painter.drawRoundedRect(pill, pill.height() / 2.0, pill.height() / 2.0)
            elif index == self._hover:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(p.surface_hover))
                painter.drawRoundedRect(rect.adjusted(4, 4, -4, -4), 9, 9)

            font = QFont()
            font.setPixelSize(Theme.px(12))
            font.setBold(selected)
            painter.setFont(font)
            painter.setPen(QColor(p.text if selected else p.text_secondary))
            painter.drawText(rect, Qt.AlignCenter, self.items[index])
        painter.end()


class _SchemeOption(QAbstractButton):
    """主题方案选项：微型配色色带 + 名称 + 选中态。

    UI 设计要点：主题选择必须「看得见颜色」，纯文字标签让用户无法预判结果。
    这里用 4 色微型色带（窗口 / 表面 / 强调 / 文字）直观呈现整套方案，
    选中态用 accent 描边 + 柔和底，未选中保持安静的次级边框。
    """

    chosen = Signal()

    def __init__(self, key: str, label: str, selected: bool = False, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(selected)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(52)
        self._key = key
        self._label = label
        self._hover = False
        # 该组是否正在生效：只有生效侧的选中项才用 accent 高亮，
        # 另一侧的选中项保持低调，避免误以为它正在显示。
        self._active = False
        from .theme import THEMES

        pal = THEMES.get(key)
        self._swatches = (
            pal.window if pal else "#FFFFFF",
            pal.surface if pal else "#FFFFFF",
            pal.accent if pal else "#0071E3",
            pal.text if pal else "#1D1D1F",
        )
        self.toggled.connect(lambda checked: self.chosen.emit() if checked else None)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        checked = self.isChecked()
        if checked and self._active:
            painter.setBrush(QColor(p.accent_soft))
            painter.setPen(QPen(QColor(p.accent), 1.5))
        elif checked:
            painter.setBrush(QColor(p.surface_alt))
            painter.setPen(QPen(QColor(p.text_tertiary), 1))
        else:
            painter.setBrush(
                QColor(p.surface_hover) if self._hover else QColor(p.surface)
            )
            painter.setPen(
                QPen(QColor(p.border if not self._hover else p.accent), 1)
            )
        painter.drawRoundedRect(rect, 10, 10)

        # 色带：4 个圆角色块，等宽排列，嵌在左侧
        sw = 9.0
        gap = 2.0
        x0 = 11.0
        y0 = (self.height() - sw) / 2.0
        for i, color in enumerate(self._swatches):
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(QRectF(x0 + i * (sw + gap), y0, sw, sw), 2.5, 2.5)

        # 名称
        font = QFont()
        font.setPixelSize(Theme.px(12))
        font.setBold(checked)
        painter.setFont(font)
        painter.setPen(QColor(p.text if checked else p.text_secondary))
        painter.drawText(
            QRectF(x0 + 4 * (sw + gap) + 6, 0, self.width() - x0 - 4 * (sw + gap) - 16, self.height()),
            Qt.AlignLeft | Qt.AlignVCenter,
            self._label,
        )
        painter.end()


class _ThemePicker(QWidget):
    """主题选择器：先选顶层模式（跟随系统 / 浅色 / 深色），再选两套方案。

    布局对齐参考软件的两级结构：
      第一行：模式段（跟随系统 / 浅色 / 深色）
      下方两张卡片：浅色方案（轻灵 / 黄鼹鼠）、深色方案（醇黑 / 暗鼹鼠）
    选方案只记录到对应组，不改变当前明暗态——明暗由模式或系统决定。
    信号 changed 带 (light_theme, dark_theme, theme_mode, dark) 四值。
    """

    changed = Signal(str, str, str, bool)

    _GROUPS = (
        ("浅色方案", ("light", "cream")),
        ("深色方案", ("dark", "retro")),
    )
    _MODES = ("system", "light", "dark")

    def __init__(
        self,
        light_theme: str,
        dark_theme: str,
        theme_mode: str,
        dark: bool,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        from .theme import THEME_MODE_NAMES, THEME_NAMES, system_is_dark

        self._light_theme = light_theme if light_theme in ("light", "cream") else "light"
        self._dark_theme = dark_theme if dark_theme in ("dark", "retro") else "dark"
        self._theme_mode = theme_mode if theme_mode in self._MODES else "system"
        self._dark = bool(dark)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        p = Theme.palette()

        # ---- 第一行：模式（主决策，视觉权重最高）----
        mode_card = QFrame()
        mode_card.setObjectName("themeModeCard")
        mode_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        mode_layout = QHBoxLayout(mode_card)
        mode_layout.setContentsMargins(14, 12, 14, 12)
        mode_layout.setSpacing(14)

        mode_title = QLabel("外观模式")
        mode_title.setObjectName("themeModeTitle")
        mode_title.setFixedWidth(56)
        mode_title.setStyleSheet(
            f"color:{p.text}; font-size:{Theme.px(13)}px; font-weight:600;"
        )
        mode_layout.addWidget(mode_title)

        self.mode_segment = SegmentBar(
            [THEME_MODE_NAMES[m] for m in self._MODES],
            self._MODES.index(self._theme_mode),
        )
        self.mode_segment.setFixedWidth(276)
        self.mode_segment.changed.connect(self._on_mode)
        mode_layout.addWidget(self.mode_segment)
        mode_layout.addStretch(1)
        root.addWidget(mode_card)

        # ---- 第二行：两套方案（从决策，带配色预览）----
        self._options: dict[str, list[_SchemeOption]] = {}
        self._group_labels: dict[str, QLabel] = {}
        self._active_dots: dict[str, QFrame] = {}
        for group_name, keys in self._GROUPS:
            is_dark_group = group_name == "深色方案"
            row = QHBoxLayout()
            row.setSpacing(10)

            dot = QFrame()
            dot.setObjectName("themeActiveDot")
            dot.setFixedSize(7, 7)
            self._active_dots[group_name] = dot
            row.addWidget(dot, 0, Qt.AlignVCenter)

            caption = QLabel(group_name)
            caption.setObjectName("themeGroupLabel")
            caption.setFixedWidth(56)
            caption.setStyleSheet(f"color:{p.text_secondary}; font-size:{Theme.px(12)}px;")
            row.addWidget(caption)
            self._group_labels[group_name] = caption

            selected_key = self._dark_theme if is_dark_group else self._light_theme
            opts = []
            for key in keys:
                opt = _SchemeOption(key, THEME_NAMES[key], key == selected_key)
                opt.chosen.connect(
                    lambda k=key, dg=is_dark_group: self._on_scheme_key(k, dg)
                )
                opts.append(opt)
                row.addWidget(opt, 1)
            self._options[group_name] = opts
            root.addLayout(row)

        # ---- 底部：状态说明胶囊 ----
        self.hint = QLabel()
        self.hint.setObjectName("themeHint")
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet(
            f"color:{p.text_secondary}; font-size:{Theme.px(11)}px; "
            f"background:{p.surface_alt}; border-radius:8px; padding:7px 10px;"
        )
        self._refresh_hint()
        root.addWidget(self.hint)

    def _refresh_hint(self) -> None:
        from .theme import THEME_NAMES, system_is_dark

        active_key = self._dark_theme if self._dark else self._light_theme
        if self._theme_mode == "system":
            scheme = "深色" if system_is_dark() else "浅色"
            text = f"● 跟随系统 · 当前系统为{scheme}，正在使用「{THEME_NAMES[active_key]}」"
        elif self._theme_mode == "light":
            text = f"● 固定浅色 · 正在使用「{THEME_NAMES[self._light_theme]}」"
        else:
            text = f"● 固定深色 · 正在使用「{THEME_NAMES[self._dark_theme]}」"
        self.hint.setText(text)
        # 当前生效侧的状态点点亮；只有生效侧的选中项用 accent 高亮
        p = Theme.palette()
        for group_name, dot in self._active_dots.items():
            active = (group_name == "深色方案") == self._dark
            dot.setStyleSheet(
                f"QFrame#themeActiveDot {{ background:{p.accent if active else p.border}; "
                f"border-radius:3px; }}"
            )
            label = self._group_labels[group_name]
            label.setStyleSheet(
                f"color:{p.text if active else p.text_secondary}; "
                f"font-size:{Theme.px(12)}px; font-weight:{600 if active else 400};"
            )
            for opt in self._options[group_name]:
                opt._active = active
                opt.update()

    def _on_mode(self, idx: int) -> None:
        from .theme import system_is_dark

        self._theme_mode = self._MODES[idx] if 0 <= idx < len(self._MODES) else "system"
        if self._theme_mode == "system":
            self._dark = system_is_dark()
        else:
            self._dark = self._theme_mode == "dark"
        self._refresh_hint()
        self.changed.emit(
            self._light_theme, self._dark_theme, self._theme_mode, self._dark
        )

    def _on_scheme_key(self, key: str, is_dark_group: bool) -> None:
        if is_dark_group:
            self._dark_theme = key
            opts = self._options["深色方案"]
        else:
            self._light_theme = key
            opts = self._options["浅色方案"]
        for opt in opts:
            opt.setChecked(opt._key == key)
        self._refresh_hint()
        # 选方案不改变明暗态
        self.changed.emit(
            self._light_theme, self._dark_theme, self._theme_mode, self._dark
        )

    def refresh_theme(self) -> None:
        """主题切换后刷新各卡片与说明文字。"""
        p = Theme.palette()
        mode_card = self.findChild(QFrame, "themeModeCard")
        if mode_card is not None:
            mode_card.setStyleSheet(
                f"QFrame#themeModeCard {{ background:{p.surface}; "
                f"border:1px solid {p.border}; border-radius:12px; }}"
            )
        title = self.findChild(QLabel, "themeModeTitle")
        if title is not None:
            title.setStyleSheet(
                f"color:{p.text}; font-size:{Theme.px(13)}px; font-weight:600;"
            )
        self.hint.setStyleSheet(
            f"color:{p.text_secondary}; font-size:{Theme.px(11)}px; "
            f"background:{p.surface_alt}; border-radius:8px; padding:7px 10px;"
        )
        self._refresh_hint()

    def current(self) -> dict:
        """返回当前选择：light_theme / dark_theme / theme_mode / dark 四字段。"""
        return {
            "light_theme": self._light_theme,
            "dark_theme": self._dark_theme,
            "theme_mode": self._theme_mode,
            "dark": self._dark,
        }


class _DialogHeader(QWidget):
    """对话框标题栏：标题 + 关闭按钮，可拖动整个窗口。"""

    def __init__(self, title: str, dialog: "_DialogBase"):
        super().__init__(dialog.shell)
        self._dialog = dialog
        self._drag: Optional[QPoint] = None
        p = Theme.palette()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        label = QLabel(title)
        label.setObjectName("dialogTitle")
        layout.addWidget(label, 1)

        self.close_button = WindowButton("close", "关闭（Esc）", self)
        self.close_button.clicked.connect(dialog.reject)
        layout.addWidget(self.close_button, 0, Qt.AlignTop | Qt.AlignRight)
        self.setFixedHeight(34)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._dialog._center_pending = False
            self._drag = event.globalPosition().toPoint() - self._dialog.pos()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag is not None and (event.buttons() & Qt.LeftButton):
            self._dialog.move(event.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag = None



class _DialogBase(QDialog):
    def _apply_dialog_sheet(self) -> None:
        """整套对话框配色：换主题后重刷这里，不用重建控件。"""
        p = Theme.palette()
        self.setStyleSheet(
            f"QDialog {{ background:transparent; }}"
            f"QFrame#dialogShell {{ background:{p.window}; border:1px solid {p.border}; border-radius:14px; }}"
            f"QLabel#dialogTitle {{ font-size:18px; font-weight:600; color:{p.text}; }}"
            f"QLabel#dialogDesc {{ color:{p.text_secondary}; font-size:12px; }}"
            f"QLabel#fieldLabel {{ color:{p.text_secondary}; font-size:12px; font-weight:600; }}"
            f"QLineEdit#field, QComboBox#field, QPlainTextEdit#field {{ background:{p.surface}; color:{p.text}; "
            f"border:1px solid {p.border}; border-radius:9px; padding:8px 11px; }}"
            f"QPushButton#primary {{ background:{p.accent}; color:{p.accent_text}; border:none; "
            f"border-radius:9px; padding:9px 20px; font-weight:600; }}"
            f"QPushButton#secondary {{ background:{p.surface}; color:{p.text}; "
            f"border:1px solid {p.border}; border-radius:9px; padding:9px 20px; }}"
            f"QPushButton#small {{ background:{p.surface}; color:{p.text}; "
            f"border:1px solid {p.border}; border-radius:8px; padding:5px 12px; "
            f"font-size:11.5px; min-height:18px; }}"
            f"QPushButton#small:hover {{ border-color:{p.accent}; color:{p.accent}; }}"
            f"QPushButton#smallDanger {{ background:{p.surface}; color:#C0403F; "
            f"border:1px solid {p.border}; border-radius:8px; padding:5px 12px; "
            f"font-size:11.5px; min-height:18px; }}"
            f"QPushButton#smallDanger:hover {{ border-color:#C0403F; background:rgba(192,64,63,0.06); }}"
            f"QPushButton#tab {{ background:transparent; border:none; "
            f"border-bottom:2px solid transparent; padding:7px 13px 8px; "
            f"color:{p.text_tertiary}; font-size:12.5px; font-weight:600; }}"
            f"QPushButton#tab:hover {{ color:{p.text}; }}"
            f"QPushButton#tab:checked {{ color:{p.accent}; border-bottom-color:{p.accent}; }}"
            f"QFrame#tabRule {{ background:{p.separator}; border:none; }}"
            f"QScrollArea {{ background:transparent; border:none; }}"
            f"QScrollArea > QWidget > QWidget {{ background:transparent; }}"
            f"QPushButton#windowButton {{ background:transparent; border:none; border-radius:7px; }}"
            f"QPushButton#windowButton:hover {{ background:{p.window_btn_hover}; }}"
            f"QPushButton#windowButton[close=\"true\"]:hover {{ background:rgba(232,96,90,0.16); }}"
        )

    def __init__(self, title: str, description: str, parent: Optional[QWidget] = None, width: int = 440):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setFixedWidth(width)
        # 显式要一个系统关闭按钮：默认的 QDialog 标志里没有它，
        # 父窗口又是无边框的，Windows 会把标题栏的 × 画成不可用状态，点了没反应。
        # 和主窗口同一套语言：无边框 + 自绘标题栏，× 与 Esc 都走 reject()
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self._apply_dialog_sheet()

        self._pad = 26  # 内容左右内边距
        outer = QVBoxLayout(self)
        # 留白就是投影的画布：blur 38 只给 12px 时，模糊会被窗口边界切出一条硬边
        outer.setContentsMargins(16, 14, 16, 18)
        outer.setSpacing(0)

        self.shell = QFrame()
        self.shell.setObjectName("dialogShell")
        self.shell.setAttribute(Qt.WA_StyledBackground, True)
        outer.addWidget(self.shell)

        shell_layout = QVBoxLayout(self.shell)
        shell_layout.setContentsMargins(self._pad, 16, self._pad, 18)
        shell_layout.setSpacing(9)

        self.header = _DialogHeader(title, self)
        shell_layout.addWidget(self.header)

        desc_label = QLabel(description)
        desc_label.setObjectName("dialogDesc")
        desc_label.setWordWrap(True)
        shell_layout.addWidget(desc_label)

        # 内容区可滚动：窗口再小，标题栏和底部按钮也不会被挤出屏幕
        self.body = QWidget()
        self.root = QVBoxLayout(self.body)
        # 右边留出一条给滚动条，条子就不会压在输入框边上
        self.root.setContentsMargins(0, 4, 10, 0)
        self.root.setSpacing(9)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setWidget(self.body)
        shell_layout.addWidget(self.scroll, 1)

        self.footer = QHBoxLayout()
        self.footer.setContentsMargins(0, 4, 10, 0)  # 与内容区右边界对齐
        self.footer.setSpacing(10)
        shell_layout.addLayout(self.footer)
        self._height_capped = False
        # 高度自适应是默认：内容多长窗口多高。带标签页的面板自己定高，
        # 免得换一页就跳一次高度（见 AppSettingsDialog）。
        self._auto_height = True

    def add_field(self, label: str, widget) -> None:
        label_widget = QLabel(label)
        label_widget.setObjectName("fieldLabel")
        self.root.addWidget(label_widget)
        if isinstance(widget, QLayout):
            self.root.addLayout(widget)
        else:
            self.root.addWidget(widget)

    def add_buttons(self) -> None:
        self.footer.addStretch()
        cancel = QPushButton("取消")
        cancel.setObjectName("secondary")
        cancel.clicked.connect(self.reject)
        save = QPushButton("保存")
        save.setObjectName("primary")
        save.setDefault(True)
        save.clicked.connect(self.accept)
        self.footer.addWidget(cancel)
        self.footer.addWidget(save)

    # ---- 高度：装不下就滚动，标题栏永远留在屏幕里 ----

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._height_capped:
            return
        self._height_capped = True
        if not self._auto_height:
            # 定高的面板只在小屏上退让：页内自带滚动条，压一压还能用完
            screen = self.screen() or QGuiApplication.primaryScreen()
            if screen is not None:
                limit = int(screen.availableGeometry().height() * 0.9)
                if self.height() > limit:
                    self.setFixedHeight(max(360, limit))
            self._center_pending = True
            return
        self._relayout(first=True)
        self._center_pending = True  # 布局还会再长一次，等最终尺寸出来再居中

    def _relayout(self, first: bool = False) -> None:
        """按当前内容重算内容区高度。

        换 tab 后两页内容能差一半长，不重算不是留一大块空白，就是把底下的行切掉。
        """
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry().height()
        # 先按内容要高度，超出可用空间才让内容区滚动
        content_height = self._content_height()
        self.body.setMinimumHeight(content_height)  # 别让行被压扁，说明文字才不会被切
        # 标题、说明、底部按钮的高度是固定的，剩下的才留给内容区
        if first:
            chrome = max(80, self.sizeHint().height() - self.scroll.height())
        else:
            chrome = max(80, self.height() - self.scroll.height())
        limit = max(160, int(available * 0.9) - chrome)
        self.scroll.setFixedHeight(min(max(120, content_height + 3), limit))
        self.adjustSize()

    def _center_on_parent(self) -> None:
        """首次显示时把自己摆在父窗口中央（无父窗口则摆屏幕中央）。"""
        parent = self.parentWidget()
        if parent is not None and parent.isVisible():
            anchor = parent.window().frameGeometry()
        else:
            screen = self.screen() or QGuiApplication.primaryScreen()
            if screen is None:
                return
            anchor = screen.availableGeometry()
        self.move(anchor.center().x() - self.width() // 2, anchor.center().y() - self.height() // 2)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if getattr(self, "_center_pending", False):
            self._center_on_parent()

    def paintEvent(self, event) -> None:  # noqa: N802
        """投影自绘：`QGraphicsDropShadowEffect` 的模糊会被窗口边界裁掉。

        和主窗口当初一个毛病——blur 38 的模糊，窗口外只留 12px，切出来的边缘
        是一条笔直的硬边，看着像贴了一张灰纸。这里改成逐层外扩的柔和投影。
        """
        shell = getattr(self, "shell", None)
        if shell is None:
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        art.draw_soft_shadow(
            painter,
            QRectF(shell.geometry()),
            1.0,
            Theme.dark,
            spread=13.0,
            dy=4.0,
            radius=14.0,
            strength=0.9,
        )
        painter.end()

    def _layout_height(self, layout, width: int) -> int:
        """按给定宽度逐项累加一个布局要占的高度。

        QScrollArea 只用 sizeHint 决定高度，而带自动换行的说明文字要靠
        heightForWidth 才算得准，所以这里自己量一遍，避免行被压扁。
        """
        margins = layout.contentsMargins()
        total = margins.top() + margins.bottom()
        total += layout.spacing() * max(0, layout.count() - 1)
        for index in range(layout.count()):
            item = layout.itemAt(index)
            widget = item.widget()
            if widget is not None and widget.hasHeightForWidth():
                height = max(widget.heightForWidth(width), widget.minimumSizeHint().height())
                widget.setMinimumHeight(height)  # 只保底，行自己还会按真实宽度补一次
                total += height
            else:
                total += item.sizeHint().height()
        return total

    def _content_height(self) -> int:
        width = self.width() - 24 - self._pad * 2 - 10
        return self._layout_height(self.root, width)

    def closeEvent(self, event) -> None:  # noqa: N802
        """窗口的 × 一律按「取消」处理，保证 exec() 一定返回。"""
        super().closeEvent(event)
        self.reject()


class IconTile(QWidget):
    """图标选择网格中的单个候选块：自绘精修，无边框、悬停浅底、选中细环。"""

    TILE_W = 46
    TILE_H = 52
    ICON_SIZE = 20

    selected = Signal(str)

    def __init__(self, token: str, title: str, render, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.token = token
        self.title = title
        self._render = render  # callable(size, selected_color) -> QPixmap
        self.selected_state = False
        self.hovered = False
        self._override: Optional[QPixmap] = None  # 本地图片预览
        self.setFixedSize(self.TILE_W, self.TILE_H)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(title)

    def set_selected(self, selected: bool) -> None:
        self.selected_state = selected
        self.update()

    def set_pixmap_override(self, pixmap: Optional[QPixmap]) -> None:
        self._override = pixmap
        self.update()

    def enterEvent(self, event: QEvent) -> None:  # noqa: N802
        self.hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:  # noqa: N802
        self.hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        # 背景：默认完全透明，悬停浅底，选中淡蓝底 + 细环
        box = QRectF(1, 1, self.width() - 2, self.height() - 2)
        if self.selected_state:
            painter.setPen(QPen(QColor(p.accent), 1.2))
            painter.setBrush(QColor(p.accent_soft))
            painter.drawRoundedRect(box, 9, 9)
        elif self.hovered:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(p.surface_alt))
            painter.drawRoundedRect(box, 9, 9)

        # 图形
        icon_size = self.ICON_SIZE
        if self._override is not None and not self._override.isNull():
            pixmap = self._override
        else:
            pixmap = self._render(icon_size, p.accent if self.selected_state else p.icon_tint)
        painter.drawPixmap(
            (self.width() - icon_size) // 2, 7, icon_size, icon_size, pixmap
        )

        # 中文名
        name_font = QFont()
        name_font.setPixelSize(Theme.px(9))
        painter.setFont(name_font)
        painter.setPen(QColor(p.accent if self.selected_state else p.text_secondary))
        painter.drawText(
            QRectF(0, 32, self.width(), 14), Qt.AlignHCenter | Qt.AlignTop, self.title
        )
        painter.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.selected.emit(self.token)
        super().mousePressEvent(event)


class IconPicker(QWidget):
    """可视化图标选择网格：自动 / 内置矢量（中文名） / 程序图标 / 本地图片。"""

    FILE_TOKEN = "__file__"
    AUTO_TOKEN = ""
    EXE_TOKEN = "@exe"

    def __init__(
        self,
        initial: str = "",
        allow_program_icon: bool = False,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._value = ""
        self._file_name = ""

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)

        # 网格
        self.grid_host = QWidget()
        grid = FlowLayout(self.grid_host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(6)
        self.tiles: dict[str, IconTile] = {}

        def make_tile(token: str, title: str, render) -> IconTile:
            tile = IconTile(token, title, render, self.grid_host)
            tile.selected.connect(self._pick)
            grid.addWidget(tile)
            self.tiles[token] = tile
            return tile

        make_tile(self.AUTO_TOKEN, "自动", lambda s, c: icon_pixmap(glyph_icon("sparkle", s, c), s))
        for glyph in CATEGORY_ICONS:
            make_tile(
                f"glyph:{glyph}",
                GLYPH_NAMES.get(glyph, glyph),
                lambda s, c, g=glyph: icon_pixmap(glyph_icon(g, s, c), s),
            )
        if allow_program_icon:
            make_tile(self.EXE_TOKEN, "程序图标", lambda s, c: self._exe_tile(s, c))
        make_tile(self.FILE_TOKEN, "本地图片", lambda s, c: self._file_tile(s, c))

        column.addWidget(self.grid_host)

        # 当前选择的说明
        self.caption = QLabel("")
        caption_font = QFont()
        caption_font.setPixelSize(Theme.px(11))
        self.caption.setFont(caption_font)
        column.addWidget(self.caption)

        self.set_value(initial)

    # ---------- 值语义 ----------
    # ""          自动（分类图标 / 程序图标）
    # "glyph:xxx" 内置矢量
    # "file:..."  本地图片
    # "@exe"      取程序图标

    def value(self) -> str:
        return self._value

    def _exe_tile(self, size: int, color: str) -> QPixmap:
        pixmap = QPixmap(size * 2, size * 2)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.scale(2, 2)
        painter.setPen(QPen(QColor(color), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(QRectF(1.5, 2, size - 3, size - 4), 3, 3)
        font = QFont()
        font.setPixelSize(int(size * 0.34))
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(color))
        painter.drawText(QRectF(0, 2, size, size - 4), Qt.AlignCenter, "EXE")
        painter.end()
        return pixmap

    def _file_tile(self, size: int, color: str) -> QPixmap:
        return icon_pixmap(glyph_icon("image", size, color), size)

    def set_value(self, value: str) -> None:
        token = self._normalize(value)
        self._value = token
        if token.startswith("file:"):
            self._file_name = token[5:].replace("\\", "/").split("/")[-1]
        self._sync_tiles()
        self._refresh_caption()

    @staticmethod
    def _normalize(value: str) -> str:
        if not value:
            return ""
        if value.startswith(("glyph:", "file:", "@")):
            return value if value != "@" else "@exe"
        if looks_like_image_path(value):
            return f"file:{value}"
        return f"glyph:{value}"

    def _pick(self, token: str) -> None:
        if token == self.FILE_TOKEN:
            path, _ = QFileDialog.getOpenFileName(
                self,
                "选择图标图片",
                "",
                "图片文件 (*.png *.jpg *.jpeg *.bmp *.ico *.svg *.webp);;所有文件 (*.*)",
            )
            if not path:
                return
            token = f"file:{path}"
            self._file_name = path.replace("\\", "/").split("/")[-1]
        self._value = token
        self._sync_tiles()
        self._refresh_caption()

    def _sync_tiles(self) -> None:
        for token, tile in self.tiles.items():
            tile.set_selected(token == self._value)
        if self._value.startswith("file:"):
            icon = icon_from_file(self._value[5:], IconTile.ICON_SIZE)
            if not icon.isNull():
                self.tiles[self.FILE_TOKEN].set_pixmap_override(icon_pixmap(icon, IconTile.ICON_SIZE))
        else:
            self.tiles[self.FILE_TOKEN].set_pixmap_override(None)

    def _refresh_caption(self) -> None:
        p = Theme.palette()
        token = self._value
        if token == self.AUTO_TOKEN:
            text = "当前：自动（跟随分类或程序）"
        elif token == self.EXE_TOKEN:
            text = "当前：使用程序自带图标"
        elif token.startswith("file:"):
            text = f"当前：本地图片 {self._file_name}"
        else:
            glyph = token[6:]
            text = f"当前：{GLYPH_NAMES.get(glyph, glyph)}"
        self.caption.setStyleSheet(f"color:{p.text_secondary}; background:transparent;")
        self.caption.setText(text)


class ColorSwatch(QLabel):
    """配色选择网格中的单个色块。"""

    selected = Signal(str)

    def __init__(self, color_name: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.color_name = color_name
        self.selected_state = False
        self.setFixedSize(30, 30)
        self.setAlignment(Qt.AlignCenter)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(COLOR_NAMES_ZH.get(color_name, color_name))

    def set_selected(self, selected: bool) -> None:
        self.selected_state = selected
        self._repaint()

    def _repaint(self) -> None:
        p = Theme.palette()
        base, _ = tint_for(self.color_name)
        pixmap = QPixmap(44, 44)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)
        if self.selected_state:
            ring = QPen(QColor(p.accent), 2)
            painter.setPen(ring)
        else:
            painter.setPen(QPen(QColor(p.border), 1))
        painter.setBrush(QColor(base))
        painter.drawEllipse(6, 6, 32, 32)
        if self.selected_state:
            painter.setPen(QPen(QColor("#FFFFFF"), 2.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.drawLine(16, 23, 20.5, 27.5)
            painter.drawLine(20.5, 27.5, 28, 18)
        painter.end()
        self.setPixmap(pixmap)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.selected.emit(self.color_name)
        super().mousePressEvent(event)


class ColorPicker(QWidget):
    """配色选择网格：色板圆点 + 中文名说明。"""

    def __init__(self, initial: str = "blue", parent: Optional[QWidget] = None):
        super().__init__(parent)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)

        self.grid_host = QWidget()
        grid = FlowLayout(self.grid_host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(10)
        self.swatches: dict[str, ColorSwatch] = {}
        for color_name in COLOR_NAMES:
            swatch = ColorSwatch(color_name, self.grid_host)
            swatch.selected.connect(self._pick)
            grid.addWidget(swatch)
            self.swatches[color_name] = swatch
        column.addWidget(self.grid_host)

        self.caption = QLabel("")
        caption_font = QFont()
        caption_font.setPixelSize(Theme.px(11))
        self.caption.setFont(caption_font)
        column.addWidget(self.caption)

        self.set_value(initial)

    def value(self) -> str:
        return self._value

    def set_value(self, value: str) -> None:
        self._value = value if value in self.swatches else "blue"
        for name, swatch in self.swatches.items():
            swatch.set_selected(name == self._value)
        p = Theme.palette()
        self.caption.setStyleSheet(f"color:{p.text_secondary}; background:transparent;")
        self.caption.setText(f"当前：{COLOR_NAMES_ZH.get(self._value, self._value)}")

    def _pick(self, color_name: str) -> None:
        self.set_value(color_name)


class ToolDialog(_DialogBase):
    """工具添加 / 编辑面板。"""

    def __init__(
        self,
        categories: List[Category],
        current_category_id: str,
        tool: Optional[Tool] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(
            "添加工具" if tool is None else "编辑工具",
            "填写工具信息，路径可以稍后再绑定。",
            parent,
            width=560,
        )
        self.tool = tool

        self.icon_picker = IconPicker(tool.icon if tool else "", allow_program_icon=True, parent=self)
        self.name_edit = QLineEdit(tool.name if tool else "")
        self.name_edit.setObjectName("field")
        self.name_edit.setPlaceholderText("工具名称")
        self.desc_edit = QLineEdit(tool.description if tool else "")
        self.desc_edit.setObjectName("field")
        self.desc_edit.setPlaceholderText("一句话描述（可选）")
        self.version_edit = QLineEdit(tool.version if tool else "")
        self.version_edit.setObjectName("field")
        self.version_edit.setPlaceholderText("例如 1.2.0")
        self.detail_edit = QPlainTextEdit(tool.detail if tool else "")
        self.detail_edit.setObjectName("field")
        self.detail_edit.setPlaceholderText("完整介绍，鼠标悬停在卡片上时展示（可换行，选填）")
        self.detail_edit.setFixedHeight(76)

        self.category_combo = QComboBox()
        self.category_combo.setObjectName("field")
        for category in categories:
            self.category_combo.addItem(category.name, category.id)
        index = self.category_combo.findData(current_category_id)
        if index >= 0:
            self.category_combo.setCurrentIndex(index)

        self.path_edit = QLineEdit((tool.path or "") if tool else "")
        self.path_edit.setObjectName("field")
        self.path_edit.setPlaceholderText("选择 .exe 程序文件（可选）")
        self.args_edit = QLineEdit(tool.args if tool else "")
        self.args_edit.setObjectName("field")
        self.args_edit.setPlaceholderText("启动参数（可选）")

        self.add_field("图标", self.icon_picker)
        self.add_field("名称", self.name_edit)
        self.add_field("描述", self.desc_edit)
        self.add_field("详细介绍", self.detail_edit)

        # 版本与分类并排一行，控制对话框高度
        version_column = QVBoxLayout()
        version_column.setSpacing(6)
        version_label = QLabel("版本")
        version_label.setObjectName("fieldLabel")
        version_column.addWidget(version_label)
        version_column.addWidget(self.version_edit)
        category_column = QVBoxLayout()
        category_column.setSpacing(6)
        category_label = QLabel("分类")
        category_label.setObjectName("fieldLabel")
        category_column.addWidget(category_label)
        category_column.addWidget(self.category_combo)
        pair_row = QHBoxLayout()
        pair_row.setSpacing(10)
        pair_row.addLayout(version_column, 1)
        pair_row.addLayout(category_column, 1)
        self.root.addLayout(pair_row)

        path_row = QHBoxLayout()
        path_row.setSpacing(8)
        path_row.addWidget(self.path_edit, 1)
        browse = QPushButton("浏览…")
        browse.setObjectName("secondary")
        browse.clicked.connect(self._browse)
        path_row.addWidget(browse)
        browse_folder = QPushButton("文件夹…")
        browse_folder.setObjectName("secondary")
        browse_folder.clicked.connect(self._browse_folder)
        path_row.addWidget(browse_folder)
        self.add_field("程序路径", path_row)
        self.add_field("启动参数", self.args_edit)
        self.add_buttons()

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择程序", "", FILE_DIALOG_FILTER)
        if path:
            self.path_edit.setText(path)
            # 导入软件默认展示程序自身图标：自动态时切到程序图标
            if not self.icon_picker.value():
                self.icon_picker.set_value(IconPicker.EXE_TOKEN)

    def _browse_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择文件夹")
        if path:
            self.path_edit.setText(path)
            if not self.icon_picker.value():
                self.icon_picker.set_value(IconPicker.EXE_TOKEN)

    def result_tool(self) -> Tool:
        tool = self.tool or Tool(id=uuid.uuid4().hex[:10], name="")
        tool.name = self.name_edit.text().strip() or "未命名工具"
        tool.description = self.desc_edit.text().strip()
        tool.version = self.version_edit.text().strip()
        tool.detail = self.detail_edit.toPlainText().strip()
        tool.path = self.path_edit.text().strip() or None
        tool.args = self.args_edit.text().strip()
        tool.icon = self.icon_picker.value() or None
        tool.placeholder = not bool(tool.path)
        tool.category_id = self.category_combo.currentData()
        return tool

    @property
    def selected_category_id(self) -> str:
        return self.category_combo.currentData()


class CategoryDialog(_DialogBase):
    """分类添加 / 编辑面板。"""

    def __init__(self, category: Optional[Category] = None, parent: Optional[QWidget] = None):
        super().__init__(
            "添加分类" if category is None else "编辑分类",
            "分类用来组织你的工具，名称与图标随时可以修改。",
            parent,
            width=520,
        )
        self.category = category

        self.name_edit = QLineEdit(category.name if category else "")
        self.name_edit.setObjectName("field")
        self.name_edit.setPlaceholderText("分类名称")
        self.desc_edit = QLineEdit(category.description if category else "")
        self.desc_edit.setObjectName("field")
        self.desc_edit.setPlaceholderText("一句话描述（可选）")

        self.icon_picker = IconPicker(category.icon if category else "grid", parent=self)

        self.color_picker = ColorPicker(category.color if category else "blue", parent=self)

        self.add_field("名称", self.name_edit)
        self.add_field("描述", self.desc_edit)
        self.add_field("图标", self.icon_picker)
        self.add_field("配色", self.color_picker)
        self.add_buttons()

    def result_category(self) -> Category:
        category = self.category or Category(id=uuid.uuid4().hex[:10], name="")
        category.name = self.name_edit.text().strip() or "未命名分类"
        category.description = self.desc_edit.text().strip()
        category.icon = self.icon_picker.value() or "grid"
        category.color = self.color_picker.value() or "blue"
        return category


class _SettingRow(QWidget):
    """设置项一行：左侧标题 + 说明，右侧控件。

    说明文字会换行，所以按宽度自己算高度；QWidget 默认的 heightForWidth
    经 QHBoxLayout → QVBoxLayout 两层后算不准，会把说明文字切掉。
    """

    GAP = 3

    def __init__(self, title: str, description: str, control: QWidget, parent: Optional[QWidget] = None):
        super().__init__(parent)
        p = Theme.palette()
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        column = QVBoxLayout()
        column.setSpacing(self.GAP)
        self.title_label = QLabel(title)
        self.title_label.setStyleSheet(
            f"color:{p.text}; font-size:{Theme.px(12)}px; font-weight:600;"
        )
        self.desc_label = QLabel(description)
        self.desc_label.setWordWrap(True)
        # 说明文字是设置页的主要阅读负荷：提到 12px 并用次级文字色，别用最淡的 tertiary
        self.desc_label.setStyleSheet(
            f"color:{p.text_secondary}; font-size:{Theme.px(12)}px;"
        )
        column.addWidget(self.title_label)
        column.addWidget(self.desc_label)
        layout.addLayout(column, 1)
        layout.addWidget(control, 0, Qt.AlignRight | Qt.AlignVCenter)
        self.control = control
        self._fitting = False

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        # 实际宽度定了才知道说明文字要几行：按宽度补一次最小高度，
        # 否则文字一多就会溢出到下一行去（压住别的设置项）
        self._fit()

    def _fit(self) -> None:
        """按当前宽度锁住说明文字的高度。

        只设自身最小高度不够：QHBoxLayout 里右侧控件是定高的，行高被撑起来时
        QLabel 仍可能按自己的 sizeHint 分配，文字就被下一行盖住。所以标签本身
        也要设一个最小高度，两道一起上才真的不裁字。
        """
        if self._fitting or self.width() <= 0:
            return
        self._fitting = True
        try:
            text_width = max(120, self.width() - self._control_width() - 14)
            desc_height = max(
                self.desc_label.fontMetrics().height(),
                self.desc_label.heightForWidth(text_width),
            )
            self.desc_label.setMinimumHeight(desc_height)
            need = self.title_label.sizeHint().height() + self.GAP + desc_height
            if need > self.minimumHeight():
                self.setMinimumHeight(need)
                self.updateGeometry()
        finally:
            self._fitting = False

    def _control_width(self) -> int:
        """右侧控件的实际占宽。

        setFixedWidth 的控件（分段条、开关、滑块行）sizeHint 常常比实际宽：
        按 sizeHint 算会把说明文字算窄、行高算矮，文字就溢出到下一行去了。
        """
        if self.control is None:
            return 0
        hint = self.control.sizeHint().width()
        fixed = self.control.minimumWidth()
        return min(hint, fixed) if fixed > 0 else hint

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        text_width = max(120, width - self._control_width() - 14)
        title_height = self.title_label.sizeHint().height()
        desc_height = max(self.desc_label.fontMetrics().height(), self.desc_label.heightForWidth(text_width))
        return title_height + self.GAP + desc_height

    def sizeHint(self) -> QSize:  # noqa: N802
        hint = super().sizeHint()
        return QSize(hint.width(), max(hint.height(), self.heightForWidth(hint.width())))


class _TabBar(QWidget):
    """标签栏：一排文字按钮，选中的那条下沿亮一线。

    没用 QTabWidget：它自带一圈边框和页签底板，跟这套无边框对话框不搭；
    这里只要"文字 + 下划线"，页面内容按自己的节奏排。
    """

    changed = Signal(int)

    def __init__(self, labels: List[str], current: int = 0, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._buttons: List[QPushButton] = []
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        for index, text in enumerate(labels):
            button = QPushButton(text)
            button.setObjectName("tab")
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, i=index: self.set_current(i, emit=True))
            row.addWidget(button)
            self._buttons.append(button)
        row.addStretch(1)
        self._current = -1
        self.set_current(current)

    def current(self) -> int:
        return self._current

    def set_current(self, index: int, emit: bool = False) -> None:
        if not self._buttons:
            return
        index = max(0, min(index, len(self._buttons) - 1))
        if index == self._current:
            return
        self._current = index
        for position, button in enumerate(self._buttons):
            button.setChecked(position == index)
        if emit:
            self.changed.emit(index)


class _ShellTile(QWidget):
    """外壳手牌：一张缩到 40% 的小电脑，下面一行名字。

    缩略图直接调绘制函数而不是塞位图资源：换主题、换配色都会自动跟上，
    也只在这几张牌重绘时才跑，代价可以忽略。
    """

    W, H = 66, 76
    SCALE = 0.40

    clicked = Signal(str)

    def __init__(self, style: str, label: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.shell = style
        self.label = label
        self.selected = False
        self._hovered = False
        self.setFixedSize(self.W, self.H)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(f"{label}外壳")

    def set_selected(self, selected: bool) -> None:
        selected = bool(selected)
        if selected == self.selected:
            return
        self.selected = selected
        self.update()

    def set_provider(self, provider: Provider) -> None:
        if provider is self.provider:
            return
        self.provider = provider
        self.update()

    def enterEvent(self, event: QEvent) -> None:  # noqa: N802
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:  # noqa: N802
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.shell)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(0.5, 0.5, self.W - 1, self.H - 1)
        if self.selected:
            fill = QColor(p.accent_soft)
        elif self._hovered:
            fill = QColor(p.surface_alt)
        else:
            fill = QColor(p.surface)
        painter.setBrush(fill)
        painter.setPen(QPen(QColor(p.accent if self.selected else p.border), 1))
        painter.drawRoundedRect(rect, 10, 10)

        s = self.SCALE
        side = art.BASE_W * s
        box = QRectF((self.W - side) / 2, 2.0, side, side)
        skin = art.draw_shell(painter, box, s, Theme.dark, self.shell)
        art.draw_glass(
            painter, box, s, skin, 0.0, art.chrome_of(self.shell).glass_radius
        )
        # 缩略图里坐一只 1 单位的小机器人：否则整张牌只剩一块黑屏，认不出是小电脑
        glass = art.glass_rect(box, s, self.devicePixelRatioF())
        art.draw_robot(
            painter,
            QPointF(glass.center().x() - 8.0, glass.top() + 3.0),
            1,
            Provider.WORKBUDDY,
            AgentState.IDLE,
            0.0,
            0.0,
            0.0,
            DEFAULT_SKIN,
        )

        font = QFont()
        font.setPixelSize(Theme.px(10))
        painter.setFont(font)
        painter.setPen(QColor(p.accent if self.selected else p.text_secondary))
        painter.drawText(
            QRectF(0, self.H - 18, self.W, 14), Qt.AlignCenter, self.label
        )
        painter.end()


class _ShellPicker(QWidget):
    """外壳选择：四张手牌，点哪台就用哪台。"""

    changed = Signal(str)

    def __init__(self, current: str = art.DEFAULT_SHELL, parent: Optional[QWidget] = None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self._tiles: List[_ShellTile] = []
        for style in art.SHELL_STYLES:
            tile = _ShellTile(style, art.SHELL_LABELS[style])
            tile.clicked.connect(self._on_tile)
            layout.addWidget(tile)
            self._tiles.append(tile)
        layout.addStretch(1)
        self._current = art.shell_style(current)
        self._sync()

    def current(self) -> str:
        return self._current

    def set_current(self, style: str, emit: bool = False) -> None:
        style = art.shell_style(style)
        if style == self._current:
            return
        self._current = style
        self._sync()
        if emit:
            self.changed.emit(style)

    def _on_tile(self, style: str) -> None:
        self.set_current(style, emit=True)

    def _sync(self) -> None:
        for tile in self._tiles:
            tile.set_selected(tile.shell == self._current)


class _SkinTile(QWidget):
    """造型手牌：浅底上坐着一只 48px 的机器人，下面一行名字。"""

    W, H = 58, 72
    UNIT = 3

    clicked = Signal(str)

    def __init__(
        self,
        skin: str,
        label: str,
        provider: Provider = Provider.WORKBUDDY,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.skin = skin
        self.label = label
        # 手牌用哪一家的配色：挑 Harness 的造型时就该看到蓝的那只
        self.provider = provider
        self.selected = False
        self._hovered = False
        self.setFixedSize(self.W, self.H)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(f"{label}造型")

    def set_selected(self, selected: bool) -> None:
        selected = bool(selected)
        if selected == self.selected:
            return
        self.selected = selected
        self.update()

    def set_provider(self, provider: Provider) -> None:
        """手牌跟着平台换配色：挑 Harness 的造型时看到的是蓝那只。"""
        if provider is self.provider:
            return
        self.provider = provider
        self.update()

    def enterEvent(self, event: QEvent) -> None:  # noqa: N802
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:  # noqa: N802
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.skin)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(0.5, 0.5, self.W - 1, self.H - 1)
        if self.selected:
            fill = QColor(p.accent_soft)
        elif self._hovered:
            fill = QColor(p.surface_alt)
        else:
            fill = QColor(p.surface)
        painter.setBrush(fill)
        painter.setPen(QPen(QColor(p.accent if self.selected else p.border), 1))
        painter.drawRoundedRect(rect, 10, 10)

        size = 16 * self.UNIT
        art.draw_robot(
            painter,
            QPointF((self.W - size) / 2.0, 4),
            self.UNIT,
            self.provider,
            AgentState.WORKING,
            0.0,
            0.0,
            0.0,
            self.skin,
        )

        font = QFont()
        font.setPixelSize(Theme.px(10))
        painter.setFont(font)
        painter.setPen(QColor(p.accent if self.selected else p.text_secondary))
        painter.drawText(QRectF(0, self.H - 19, self.W, 15), Qt.AlignCenter, self.label)
        painter.end()


class _SkinPicker(QWidget):
    """机器人造型选择：一排手牌，点哪只就用哪只。"""

    changed = Signal(str)

    def __init__(
        self,
        current: str = DEFAULT_SKIN,
        provider: Provider = Provider.WORKBUDDY,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self._tiles: List[_SkinTile] = []
        for skin in art.ROBOT_SKINS:
            tile = _SkinTile(skin, art.SKIN_LABELS[skin], provider)
            tile.clicked.connect(self._on_tile)
            layout.addWidget(tile)
            self._tiles.append(tile)
        layout.addStretch(1)
        self._current = art.robot_skin(current)
        self._sync()

    def current(self) -> str:
        return self._current

    def set_provider(self, provider: Provider) -> None:
        """换平台：手牌跟着换配色，选中的仍是原来那只。"""
        for tile in self._tiles:
            tile.set_provider(provider)

    def set_current(self, skin: str, emit: bool = False) -> None:
        skin = art.robot_skin(skin)
        if skin == self._current:
            return
        self._current = skin
        self._sync()
        if emit:
            self.changed.emit(skin)

    def _on_tile(self, skin: str) -> None:
        self.set_current(skin, emit=True)

    def _sync(self) -> None:
        for tile in self._tiles:
            tile.set_selected(tile.skin == self._current)


class AppSettingsDialog(_DialogBase):
    """设置面板：分「通用 / 桌面小电脑 / 粘贴 / 数据」四页，一屏能看完。

    原来是一长条，滚两屏才到底。分成标签页后同类改动挨在一起，
    找开关不用上下找；每页长度不同，换页时由 _relayout() 重算对话框高度。
    所有开关仍由调用方写回 state.json，不依赖系统注册表。
    """

    TABS = ("通用", "桌面小电脑", "粘贴", "数据")
    HEIGHT = 960

    # 每改一项就发一次（只带改动的那几个键）：主窗口拿它做实时预览。
    # 没有这条通道时，换外壳/造型要按「保存」才生效，等于设置面板没有预览。
    liveChanged = Signal(dict)

    def __init__(
        self,
        app_name: str,
        subtitle: str,
        ui: Optional[dict] = None,
        stats: Optional[dict] = None,
        on_clear_activity=None,
        parent: Optional[QWidget] = None,
        autostart: Optional[dict] = None,
        on_autostart_change=None,
        on_preview_sound=None,
        hydration: Optional[dict] = None,
        on_water_record=None,
    ):
        super().__init__("设置", "改动会保存在本机数据目录（state.json / user_tools.json），不联网、不上传。", parent, width=560)
        self.reset_requested = False
        self._on_clear_activity = on_clear_activity
        self._hydration = dict(hydration or {})
        self._on_water_record = on_water_record
        self._ui = dict(ui or {})
        self._stats = dict(stats or {})
        # 开机自启不在 state.json 里，唯一真相是注册表：面板只负责展示 + 转发开关，
        # 状态文案由主窗口回读后传回来（"已开启"必须等于"真的会启动"）
        self._autostart = dict(autostart or {})
        self._on_autostart_change = on_autostart_change
        self._autostart_busy = False
        # 试听：真正的播放器在主窗口手里（它管音量档与开关），面板只发意图
        self._on_preview_sound = on_preview_sound
        self._app_name = app_name
        self._subtitle = subtitle
        self._path_edits: dict = {}  # key -> QLineEdit，_path_row 回填，result() 读取
        self._on_clear_clipboard_cb = None

        # 高度定死：换页时窗口不跟着跳，翻标签才不晃眼。
        # 页面比可视区高的话各自带一条滚动条，不靠外层撑。
        self._auto_height = False
        self.setFixedHeight(self.HEIGHT)

        # ---- 标签栏 ----
        self.tab_bar = _TabBar(list(self.TABS), 0)
        self.tab_bar.changed.connect(self._on_tab_changed)
        self.root.addWidget(self.tab_bar)

        # 标签栏下沿一条细分隔线，把「页签」和「内容」两层的层级分开
        tab_rule = QFrame()
        tab_rule.setObjectName("tabRule")
        tab_rule.setFixedHeight(1)
        self.root.addWidget(tab_rule)

        self.stack = None
        self._stack_index = self.root.count()
        self._build_pages()

        self.add_buttons()

    def _build_pages(self) -> None:
        """三页内容按当前 palette 建出来；换主题时整段重跑一次（见 refresh_theme）。"""
        self.stack = QStackedWidget()
        self.root.insertWidget(self._stack_index, self.stack)
        for build in (self._build_general, self._build_ball, self._build_clipboard, self._build_data):
            page = QWidget()
            page_layout = QVBoxLayout(page)
            page_layout.setContentsMargins(0, 10, 8, 0)
            page_layout.setSpacing(10)
            build(page_layout)
            # 页面比可视区短时，余量全留在底部：不然会被各段均分，行距忽宽忽窄
            page_layout.addStretch(1)
            holder = QScrollArea()
            holder.setWidgetResizable(True)
            holder.setFrameShape(QFrame.NoFrame)
            holder.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            holder.setWidget(page)
            self.stack.addWidget(holder)
        self.stack.setCurrentIndex(self.tab_bar.current())
        self._style_side_labels()

    def refresh_theme(self) -> None:
        """换主题后重建面板：配色是建控件时烤进样式表的，不重建会黑字黑底。

        先把当前控件的值取回来（result 就是面板的全部状态），重建后再填回去，
        用户刚改的设置不会丢。
        """
        if self.stack is None:
            return
        snapshot = self.result()
        self._ui = {**self._ui, **snapshot}
        current = self.tab_bar.current()
        self.root.removeWidget(self.stack)
        self.stack.setParent(None)
        self.stack.deleteLater()
        self._build_pages()
        self.tab_bar.set_current(current)
        self._apply_dialog_sheet()
        self.update()

    def _style_side_labels(self) -> None:
        """面板里几处常驻说明（统计行、恢复提示、尺寸读数）跟着主题重上色。"""
        p = Theme.palette()
        for name in ("stats_label", "scale_value_label", "reset_hint_label"):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.setStyleSheet(f"color:{p.text_secondary}; font-size:11px;")

    # ---------- 三个页面 ----------

    def _build_general(self, layout: QVBoxLayout) -> None:
        ui = self._ui
        light_theme = ui.get("light_theme", "light")
        dark_theme = ui.get("dark_theme", "dark")
        theme_mode = ui.get("theme_mode", "light" if "dark" in ui else "system")
        dark_state = bool(ui.get("dark", False))

        card, body = self._section_card("界面")
        self.theme_picker = _ThemePicker(light_theme, dark_theme, theme_mode, dark_state)
        body.addWidget(self.theme_picker)
        self.theme_picker.changed.connect(
            lambda lt, dt, tm, d: self._emit_live(
                {"light_theme": lt, "dark_theme": dt, "theme_mode": tm, "dark": d}
            )
        )
        # 界面字号：紧凑 / 标准 / 宽松，切档即时生效（样式表 + 页面重建）
        font_value = ui.get("font_size", "normal")
        font_index = {"compact": 0, "normal": 1, "large": 2}.get(font_value, 1)
        self.font_segment = SegmentBar(["紧凑", "标准", "宽松"], font_index)
        self.font_segment.setFixedWidth(228)
        body.addWidget(
            self._row(
                "界面字号",
                "整体放大或缩小界面文字，说明与状态文字也会跟着调整",
                self.font_segment,
            )
        )
        self.font_segment.changed.connect(
            lambda index: self._emit_live(
                {"font_size": ("compact", "normal", "large")[index]}
            )
        )
        layout.addWidget(card)

        # ---- 喝水管理：开关 / 间隔 / 每次量 / 目标 / 今日概览 ----
        card, body = self._section_card("喝水管理")
        p = Theme.palette()
        h = self._hydration
        # 设置面板只保留总开关：间隔、饮量、目标都搬到喝水自己的页面里
        self.water_switch = ToggleSwitch(bool(h.get("enabled", False)))
        body.addWidget(
            self._row(
                "喝水提醒",
                "开启后到点托盘轻提醒；详细设置请到喝水页面",
                self.water_switch,
            )
        )
        self.water_switch.toggled.connect(
            lambda checked: self._emit_live({"water_enabled": bool(checked)})
        )
        layout.addWidget(card)

        card, body = self._section_card("应用图标")
        logo_value = ui.get("logo", "default")
        self.logo_segment = SegmentBar(
            ["经典鼹鼠", "复古终端"], 0 if logo_value != "retro" else 1
        )
        body.addWidget(
            self._row(
                "应用图标",
                "换软件的 logo，侧边栏、托盘与关于页都会跟着变",
                self.logo_segment,
            )
        )
        self.logo_segment.changed.connect(
            lambda index: self._emit_live({"logo": "retro" if index == 1 else "default"})
        )
        layout.addWidget(card)

        # ---- 启动与实例 ----
        # 这一组回答的是"开机之后它怎么出现"，和「交互」里的"用起来怎样"分开：
        # 自启、首帧、延迟、单实例是同一件事的四个面，放一起才讲得通。
        p = Theme.palette()
        card, body = self._section_card("启动与实例")
        state = self._autostart
        self.autostart_switch = ToggleSwitch(bool(state.get("enabled")))
        body.addWidget(
            self._row(
                "开机自启",
                "登录后自动在后台运行，不弹窗、不抢焦点（改完立即生效）",
                self.autostart_switch,
            )
        )
        self.autostart_status = QLabel(str(state.get("summary") or "未开启"))
        self.autostart_status.setWordWrap(True)
        self.autostart_status.setStyleSheet(
            f"color:{p.text_secondary}; font-size:{Theme.px(11)}px;"
        )
        body.addWidget(self.autostart_status)
        self.autostart_switch.toggled.connect(self._on_autostart_toggled)

        start_view = str(ui.get("start_view", "window"))
        self.start_view_segment = SegmentBar(
            ["主窗口", "悬浮球", "托盘"],
            {"window": 0, "ball": 1, "tray": 2}.get(start_view, 0),
        )
        self.start_view_segment.setFixedWidth(198)
        body.addWidget(
            self._row(
                "启动时显示",
                "自己点开时首帧露哪一面；开机自启一律走后台",
                self.start_view_segment,
            )
        )
        self.start_view_segment.changed.connect(
            lambda index: self._emit_live(
                {"start_view": ("window", "ball", "tray")[index]}
            )
        )

        self.start_delay_slider = QSlider(Qt.Horizontal)
        self.start_delay_slider.setRange(0, 120)
        self.start_delay_slider.setSingleStep(5)
        self.start_delay_slider.setPageStep(15)
        self.start_delay_slider.setValue(int(ui.get("start_delay", 0) or 0))
        self.start_delay_slider.setFixedWidth(150)
        self.start_delay_value = QLabel()
        self.start_delay_value.setFixedWidth(46)
        self.start_delay_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.start_delay_value.setStyleSheet(
            f"color:{p.text_secondary}; font-size:{Theme.px(11)}px;"
        )

        def _delay_text(value: int) -> str:
            return "立即" if value <= 0 else f"{value} 秒"

        self.start_delay_value.setText(_delay_text(self.start_delay_slider.value()))
        self.start_delay_slider.valueChanged.connect(
            lambda value: self.start_delay_value.setText(_delay_text(value))
        )
        self.start_delay_slider.valueChanged.connect(
            lambda value: self._emit_live({"start_delay": int(value)})
        )
        delay_row = QWidget()
        delay_layout = QHBoxLayout(delay_row)
        delay_layout.setContentsMargins(0, 0, 0, 0)
        delay_layout.setSpacing(8)
        delay_layout.addWidget(self.start_delay_slider)
        delay_layout.addWidget(self.start_delay_value)
        body.addWidget(
            self._row(
                "启动延迟",
                "只在开机自启时生效：等桌面加载完再起，登录不会变慢",
                delay_row,
            )
        )

        single = QLabel("已启用")
        single.setStyleSheet(
            f"color:{p.accent}; background:{p.accent_soft}; border-radius:8px; "
            f"padding:2px 9px; font-size:{Theme.px(10)}px; font-weight:700;"
        )
        body.addWidget(
            self._row(
                "只运行一份",
                "再次双击快捷方式不会开出第二个副本，只会把已有窗口叫到前台——避免两个进程同时写数据文件",
                single,
            )
        )
        layout.addWidget(card)

        card, body = self._section_card("交互")
        self.tips_switch = ToggleSwitch(bool(ui.get("show_tips", True)))
        body.addWidget(
            self._row(
                "软件预览悬浮框",
                "鼠标停留在卡片上时浮出名称、版本与详细介绍",
                self.tips_switch,
            )
        )
        self.tips_switch.toggled.connect(
            lambda checked: self._emit_live({"show_tips": bool(checked)})
        )
        self.hide_switch = ToggleSwitch(bool(ui.get("hide_after_launch", False)))
        body.addWidget(
            self._row(
                "启动软件后收起",
                "双击卡片启动某个软件后，把工具箱收进托盘（开着悬浮球就收进悬浮球）",
                self.hide_switch,
            )
        )
        self.hide_switch.toggled.connect(
            lambda checked: self._emit_live({"hide_after_launch": bool(checked)})
        )
        self.tray_switch = ToggleSwitch(bool(ui.get("close_to_tray", True)))
        body.addWidget(
            self._row(
                "关闭时最小化到托盘",
                "关掉窗口仍在后台运行，可用 Ctrl+Alt+Space 随时呼出",
                self.tray_switch,
            )
        )
        self.tray_switch.toggled.connect(
            lambda checked: self._emit_live({"close_to_tray": bool(checked)})
        )
        self.confirm_quit_switch = ToggleSwitch(bool(ui.get("confirm_quit", True)))
        body.addWidget(
            self._row(
                "退出前二次确认",
                "点退出时先弹确认框，防止悬浮球或托盘一点就走；在弹窗里勾『不再提醒』可关掉本项",
                self.confirm_quit_switch,
            )
        )
        self.confirm_quit_switch.toggled.connect(
            lambda checked: self._emit_live({"confirm_quit": bool(checked)})
        )
        self.ball_switch = ToggleSwitch(bool(ui.get("floating_ball", True)))
        body.addWidget(
            self._row(
                "桌面悬浮球",
                "最小化或关闭后，桌面留一枚小圆窗显示占用，点一下召回工具箱",
                self.ball_switch,
            )
        )
        self.ball_switch.toggled.connect(
            lambda checked: self._emit_live({"floating_ball": bool(checked)})
        )
        layout.addWidget(card)

    def _build_ball(self, layout: QVBoxLayout) -> None:
        ui = self._ui
        # 这一页内容太多，按「外观 / 监视 / 声音 / 耗电」分成四个子页；
        # 先建卡片，最后统一塞进子页栈，避免一屏 1200px 的滚动。
        cards = {"look": [], "monitor": [], "sound": [], "power": []}
        card, body = self._section_card("监视与行为")
        self.watch_switch = ToggleSwitch(bool(ui.get("watch_agents", True)))
        body.addWidget(
            self._row(
                "监视 agent 状态",
                "小电脑屏幕里坐着正在跑的会话：工作中、思考中、等你确认、刚完成各有姿态；"
                "支持 WorkBuddy 与 DeepSeek Harness",
                self.watch_switch,
            )
        )
        self.watch_switch.toggled.connect(
            lambda checked: self._emit_live({"watch_agents": bool(checked)})
        )
        self.snap_switch = ToggleSwitch(bool(ui.get("snap_to_edge", True)))
        body.addWidget(
            self._row(
                "吸附到窗口边缘",
                "拖到别的窗口边自动贴住并跟随移动",
                self.snap_switch,
            )
        )
        self.snap_switch.toggled.connect(
            lambda checked: self._emit_live({"snap_to_edge": bool(checked)})
        )
        self.danmaku_switch = ToggleSwitch(bool(ui.get("danmaku", True)))
        body.addWidget(
            self._row(
                "屏幕弹幕",
                "机器人身后实时滚过 agent 状态与在做什么",
                self.danmaku_switch,
            )
        )
        self.danmaku_switch.toggled.connect(
            lambda checked: self._emit_live({"danmaku": bool(checked)})
        )
        cards["monitor"].append(card)

        # ---- 动画帧率：闲时档位 + 电池自动降帧 ----
        p = Theme.palette()
        card, body = self._section_card("动画与耗电")
        note = QLabel(
            "忙时固定 30fps 保证指针顺滑；这里只调没有 agent 在跑时的闲时帧率。"
            "帧率越低越省电，动画会稍微没那么顺。"
        )
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{p.text_secondary}; font-size:{Theme.px(11)}px;")
        body.addWidget(note)

        idle_fps = int(ui.get("idle_fps", 8))
        fps_index = {8: 0, 12: 1, 24: 2}.get(idle_fps, 0)
        self.idle_fps_segment = SegmentBar(["省电 8", "均衡 12", "顺滑 24"], fps_index)
        body.addWidget(self._row("闲时帧率", "无会话时的动画刷新速度", self.idle_fps_segment))
        self.idle_fps_segment.changed.connect(
            lambda idx: self._emit_live({"idle_fps": (8, 12, 24)[idx]})
        )

        self.battery_saver_switch = ToggleSwitch(bool(ui.get("battery_saver", True)))
        body.addWidget(
            self._row(
                "电池模式自动降帧",
                "用电池时再把闲时帧率减半，插电后自动恢复",
                self.battery_saver_switch,
            )
        )
        self.battery_saver_switch.toggled.connect(
            lambda checked: self._emit_live({"battery_saver": bool(checked)})
        )
        if not _device_has_battery():
            hint = QLabel("当前设备未检测到电池，此选项仅在笔记本上生效。")
            hint.setWordWrap(True)
            hint.setStyleSheet(f"color:{p.text_tertiary}; font-size:{Theme.px(10)}px;")
            body.addWidget(hint)
        cards["power"].append(card)

        # ---- 音效：四个事件一套音色，这里只摆开关与音量 ----
        p = Theme.palette()
        card, body = self._section_card("音效")
        note = QLabel(
            "四个音由同一台合成器发出，音色同源，靠音高与节奏区分："
            "完成是句号，催你是敲门。总开关关掉后，下面几项都不响。"
        )
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{p.text_secondary}; font-size:{Theme.px(11)}px;")
        body.addWidget(note)

        self.sound_switch = ToggleSwitch(bool(ui.get("agent_sound", True)))
        body.addWidget(
            self._row("启用音效", "声音只在你看不到屏幕时替你看一眼", self.sound_switch)
        )
        self.sound_switch.toggled.connect(
            lambda checked: self._emit_live({"agent_sound": bool(checked)})
        )
        self.sound_switch.toggled.connect(self._sync_sound_children)

        self.chime_switch = ToggleSwitch(bool(ui.get("sound_done", True)))
        self._sound_rows = []
        _row = self._row(
            "干完了", "三音上行，落在高音上，听起来是个句号", self.chime_switch
        )
        self._sound_rows.append(_row)
        body.addWidget(_row)
        self.chime_switch.toggled.connect(
            lambda checked: self._emit_live({"sound_done": bool(checked)})
        )

        self.nudge_switch = ToggleSwitch(bool(ui.get("sound_nudge", True)))
        _row = self._row(
            "没搭理我再敲一次",
            "干完 40 秒还没人理，且窗口不在前台时，敲两下——同一个任务只催一次",
            self.nudge_switch,
        )
        self._sound_rows.append(_row)
        body.addWidget(_row)
        self.nudge_switch.toggled.connect(
            lambda checked: self._emit_live({"sound_nudge": bool(checked)})
        )

        self.tap_switch = ToggleSwitch(bool(ui.get("sound_tap", False)))
        _row = self._row(
            "开工了", "一声轻「嗒」。派活频繁时会有点吵，默认关", self.tap_switch
        )
        self._sound_rows.append(_row)
        body.addWidget(_row)
        self.tap_switch.toggled.connect(
            lambda checked: self._emit_live({"sound_tap": bool(checked)})
        )

        self.night_switch = ToggleSwitch(bool(ui.get("sound_night", True)))
        _row = self._row(
            "夜间静音",
            "22:00–08:00 一声不响；真需要知道的事，早上打开还在那儿",
            self.night_switch,
        )
        self._sound_rows.append(_row)
        body.addWidget(_row)
        self.night_switch.toggled.connect(
            lambda checked: self._emit_live({"sound_night": bool(checked)})
        )

        self.sound_volume_segment = SegmentBar(
            ["轻", "标准"],
            0 if str(ui.get("sound_volume", "normal")) == "soft" else 1,
        )
        self.sound_volume_segment.setFixedWidth(140)
        _row = self._row(
            "音量", "合成时就把波形压低，不依赖系统音量", self.sound_volume_segment
        )
        self._sound_rows.append(_row)
        body.addWidget(_row)
        self.sound_volume_segment.changed.connect(
            lambda index: self._emit_live({"sound_volume": "soft" if index == 0 else "normal"})
        )

        preview_row = QWidget()
        preview_layout = QHBoxLayout(preview_row)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        preview_layout.setSpacing(6)
        for event, label in (("chime", "完成"), ("knocks", "催促"), ("tap", "开工")):
            button = QPushButton(label)
            button.setObjectName("small")
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda _c=False, e=event: self._preview_sound(e))
            preview_layout.addWidget(button)
        body.addWidget(self._row("试听", "照当前音量放一遍，挑档位不用等真事发生", preview_row))
        self._sync_sound_children(self.sound_switch.isChecked())
        cards["sound"].append(card)

        card, body = self._section_card("桌面摆放")
        self.on_top_switch = ToggleSwitch(bool(ui.get("ball_always_on_top", True)))
        body.addWidget(
            self._row(
                "总在最前",
                "关掉后小电脑会被其他窗口盖住，想让它变回一块普通桌面摆件时用",
                self.on_top_switch,
            )
        )
        self.on_top_switch.toggled.connect(
            lambda checked: self._emit_live({"ball_always_on_top": bool(checked)})
        )
        self.idle_dim_switch = ToggleSwitch(bool(ui.get("ball_idle_dim", False)))
        body.addWidget(
            self._row(
                "空闲时变淡",
                "鼠标离开后慢慢降到半透明，不抢桌面视线；碰一下就恢复",
                self.idle_dim_switch,
            )
        )
        self.idle_dim_switch.toggled.connect(
            lambda checked: self._emit_live({"ball_idle_dim": bool(checked)})
        )
        self.ball_click_segment = SegmentBar(
            ["叫出工具箱", "打开天气"],
            0 if str(ui.get("ball_click_action", "toolbox")) != "weather" else 1,
        )
        self.ball_click_segment.setFixedWidth(206)
        body.addWidget(
            self._row(
                "单击小电脑",
                "单击机身时做什么；点屏幕和拨杆仍按各自原本的含义响应",
                self.ball_click_segment,
            )
        )
        self.ball_click_segment.changed.connect(
            lambda index: self._emit_live(
                {"ball_click_action": "weather" if index == 1 else "toolbox"}
            )
        )
        self.ball_screen_segment = SegmentBar(
            ["记住位置", "主屏右下"],
            0 if str(ui.get("ball_screen", "last")) != "primary" else 1,
        )
        self.ball_screen_segment.setFixedWidth(206)
        body.addWidget(
            self._row(
                "显示在",
                "换了显示器或分辨率后小电脑跑到屏幕外时，改成「主屏右下」重新落位",
                self.ball_screen_segment,
            )
        )
        self.ball_screen_segment.changed.connect(
            lambda index: self._emit_live(
                {"ball_screen": "primary" if index == 1 else "last"}
            )
        )
        cards["look"].append(card)

        card, body = self._section_card("数据源路径")
        body.addWidget(self._path_note())
        self.workbuddy_path_edit, self.workbuddy_path_status = self._path_row(
            "WorkBuddy", "workbuddy_dir", "会话转录与 workbuddy.db 所在的 .workbuddy 目录"
        )
        body.addWidget(self.workbuddy_path_edit)
        self.harness_path_edit, self.harness_path_status = self._path_row(
            "Harness", "harness_dir", "会话记录所在的 .dsh 目录（DSH_HOME）"
        )
        body.addWidget(self.harness_path_edit)
        cards["monitor"].append(card)

        card, body = self._section_card("悬浮球外观")
        self.ball_style_segment = SegmentBar(
            ["小电脑", "圆片"], 0 if ui.get("ball_style", "crt") == "crt" else 1
        )
        body.addWidget(
            self._row(
                "外观样式",
                "小电脑能同时装下几个会话；圆片只看 CPU 与内存，更安静",
                self.ball_style_segment,
            )
        )
        self.ball_style_segment.changed.connect(
            lambda index: self._emit_live({"ball_style": "crt" if index == 0 else "orb"})
        )

        self.ball_scale_slider = QSlider(Qt.Horizontal)
        self.ball_scale_slider.setRange(60, 200)
        self.ball_scale_slider.setSingleStep(5)
        self.ball_scale_slider.setPageStep(10)
        self.ball_scale_slider.setValue(int(round(float(ui.get("ball_scale", DEFAULT_SCALE)) * 100)))
        self.ball_scale_slider.setFixedWidth(150)
        self.ball_scale_value = QLabel(f"{self.ball_scale_slider.value()}%")
        self.scale_value_label = self.ball_scale_value
        self.ball_scale_value.setFixedWidth(42)
        self.ball_scale_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.ball_scale_value.setStyleSheet(
            f"color:{Theme.palette().text_secondary}; font-size:11px;"
        )
        self.ball_scale_slider.valueChanged.connect(
            lambda value: self.ball_scale_value.setText(f"{value}%")
        )
        self.ball_scale_slider.valueChanged.connect(
            lambda value: self._emit_live({"ball_scale": round(value / 100.0, 2)})
        )
        scale_row = QWidget()
        scale_layout = QHBoxLayout(scale_row)
        scale_layout.setContentsMargins(0, 0, 0, 0)
        scale_layout.setSpacing(8)
        scale_layout.addWidget(self.ball_scale_slider)
        scale_layout.addWidget(self.ball_scale_value)
        body.addWidget(
            self._row("悬浮球大小", "60%–200%，也可以 Ctrl + 滚轮直接在桌面上缩放", scale_row)
        )
        cards["look"].append(card)

        shell_card, body = self._section_card("外壳与造型")
        # 外壳与造型都不是一行能装下的：各自一块，标题与说明单列
        body.addWidget(self._shell_block(ui))
        body.addWidget(self._skin_block(ui))
        cards["look"].append(shell_card)

        # 四个子页：外观（外壳/造型/大小/摆放）、监视（agent/路径）、
        # 声音（音效）、耗电（帧率/电池）。子页内仍可滚动，但每页只留
        # 一组相关问题，不再是一条 1200px 的长表。
        self.ball_subtabs = SegmentBar(["外观", "监视", "声音", "耗电"], 0)
        self.ball_subtabs.changed.connect(self._on_ball_subtab)
        layout.addWidget(self.ball_subtabs)
        self.ball_substack = QStackedWidget()
        self._ball_subpages = []
        for key in ("look", "monitor", "sound", "power"):
            page = QWidget()
            page_layout = QVBoxLayout(page)
            page_layout.setContentsMargins(0, 6, 0, 0)
            page_layout.setSpacing(14)
            for card in cards[key]:
                page_layout.addWidget(card)
            page_layout.addStretch(1)
            self.ball_substack.addWidget(page)
            self._ball_subpages.append(page)
        layout.addWidget(self.ball_substack, 1)
        # 外壳/造型放第一子页的最上面
        first = self._ball_subpages[0].layout()
        shell_index = first.indexOf(shell_card)
        if shell_index > 0:
            first.removeWidget(shell_card)
            first.insertWidget(0, shell_card)

    def _on_ball_subtab(self, index: int) -> None:
        if 0 <= index < len(getattr(self, "_ball_subpages", [])):
            self.ball_substack.setCurrentIndex(index)

    def _build_clipboard(self, layout: QVBoxLayout) -> None:
        """粘贴管理器页：开关、快捷键、条数上限、敏感来源排除、清空。"""
        ui = self._ui
        card, body = self._section_card("粘贴管理器")
        self.clip_switch = ToggleSwitch(bool(ui.get("clip_enabled", True)))
        body.addWidget(
            self._row(
                "启用粘贴历史",
                "后台记录复制的文本与富文本，Alt+` 随时唤出历史面板",
                self.clip_switch,
            )
        )
        self.clip_switch.toggled.connect(
            lambda checked: self._emit_live({"clip_enabled": bool(checked)})
        )
        layout.addWidget(card)

        card, body = self._section_card("快捷键")
        self.clip_hotkey_edit = QLineEdit(str(ui.get("clip_hotkey", "alt+`")))
        self.clip_hotkey_edit.setObjectName("field")
        self.clip_hotkey_edit.setPlaceholderText("alt+`")
        self.clip_hotkey_edit.setMaximumWidth(140)
        self.clip_hotkey_edit.textChanged.connect(
            lambda _v: self._emit_live({"clip_hotkey": self.clip_hotkey_edit.text().strip() or "alt+`"})
        )
        body.addWidget(
            self._row(
                "唤出快捷键",
                "支持 ctrl / alt / shift / win 组合；键可用 ` v b space f1~f4",
                self.clip_hotkey_edit,
            )
        )
        layout.addWidget(card)

        card, body = self._section_card("存储")
        self.clip_max_slider = QSlider(Qt.Horizontal)
        self.clip_max_slider.setRange(10, 300)
        self.clip_max_slider.setSingleStep(10)
        self.clip_max_slider.setPageStep(50)
        self.clip_max_slider.setValue(int(ui.get("clip_max_items", 100)))
        self.clip_max_slider.setFixedWidth(150)
        self.clip_max_value = QLabel(f"{self.clip_max_slider.value()} 条")
        self.clip_max_value.setFixedWidth(48)
        self.clip_max_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.clip_max_value.setStyleSheet(
            f"color:{Theme.palette().text_secondary}; font-size:11px;"
        )
        self.clip_max_slider.valueChanged.connect(
            lambda value: self.clip_max_value.setText(f"{value} 条")
        )
        self.clip_max_slider.valueChanged.connect(
            lambda value: self._emit_live({"clip_max_items": int(value)})
        )
        max_row = QWidget()
        max_layout = QHBoxLayout(max_row)
        max_layout.setContentsMargins(0, 0, 0, 0)
        max_layout.setSpacing(8)
        max_layout.addWidget(self.clip_max_slider)
        max_layout.addWidget(self.clip_max_value)
        body.addWidget(self._row("历史条数上限", "超过上限自动淘汰最旧的记录；单条文本 64KB、30 天后自动过期；置顶条目不自动淘汰", max_row))
        layout.addWidget(card)

        card, body = self._section_card("隐私")
        self.clip_exclude_edit = QLineEdit(str(ui.get("clip_exclude_apps", DEFAULT_EXCLUDE_TEXT)))
        self.clip_exclude_edit.setObjectName("field")
        self.clip_exclude_edit.setPlaceholderText("例如：密码、银行、keepass")
        self.clip_exclude_edit.textChanged.connect(
            lambda _v: self._emit_live(
                {"clip_exclude_apps": self.clip_exclude_edit.text().strip()}
            )
        )
        body.addWidget(
            self._row(
                "来源应用排除",
                "来源窗口标题含这些关键词时不记录（逗号分隔），避免密码/密钥进历史",
                self.clip_exclude_edit,
            )
        )
        self.clip_clear_switch = ToggleSwitch(bool(ui.get("clip_clear_on_exit", False)))
        self.clip_clear_switch.toggled.connect(
            lambda checked: self._emit_live({"clip_clear_on_exit": bool(checked)})
        )
        body.addWidget(
            self._row(
                "退出时清空",
                "关闭工具箱时删除全部粘贴历史，适合共用电脑",
                self.clip_clear_switch,
            )
        )
        clear_clip = QPushButton("清空粘贴历史")
        clear_clip.setObjectName("smallDanger")
        clear_clip.setCursor(Qt.PointingHandCursor)
        clear_clip.clicked.connect(self._clear_clipboard)
        clear_row = QWidget()
        clear_layout = QHBoxLayout(clear_row)
        clear_layout.setContentsMargins(0, 6, 0, 0)
        clear_layout.setSpacing(10)
        clear_hint = QLabel("立即删除已记录的全部粘贴内容，不可恢复")
        clear_hint.setWordWrap(True)
        clear_hint.setStyleSheet(
            f"color:{Theme.palette().text_tertiary}; font-size:11px;"
        )
        clear_layout.addWidget(clear_hint, 1)
        clear_layout.addWidget(clear_clip, 0, Qt.AlignTop)
        body.addWidget(clear_row)
        layout.addWidget(card)

    def _clear_clipboard(self) -> None:
        """清空剪贴板历史：走回调让主窗口清内存态 + 落盘。"""
        if self._on_clear_clipboard_cb is not None:
            self._on_clear_clipboard_cb()

    def set_clip_clear_callback(self, callback) -> None:
        self._on_clear_clipboard_cb = callback

    def _path_note(self) -> QLabel:
        """数据源路径区块的说明：自动探测为主，手动指定兜底。"""
        note = QLabel("留空则自动探测：环境变量 → 运行进程 → 默认位置；找不到时再手动指定目录")
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{Theme.palette().text_tertiary}; font-size:11px;")
        return note

    def _path_row(self, label: str, key: str, hint: str) -> Tuple[QWidget, QLabel]:
        """一行路径配置：左侧名称+说明，右侧输入框（下缀浏览按钮+状态）。返回 (行控件, 状态标签)。

        输入框里预填当前解析出的路径；留空代表「自动探测」。浏览按钮弹目录选择。
        版式与 _SettingRow 对齐：名称在上、说明在下，右侧控件右对齐。
        """
        p = Theme.palette()
        stored = str(self._ui.get(key, "") or "").strip()
        detected = _detected_path(key)

        box = QWidget()
        box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(14)

        # 左侧：名称 + 说明
        column = QVBoxLayout()
        column.setSpacing(3)
        name = QLabel(label)
        name.setStyleSheet(f"color:{p.text}; font-size:12px; font-weight:600;")
        desc = QLabel(hint)
        desc.setWordWrap(True)
        desc.setStyleSheet(f"color:{p.text_tertiary}; font-size:11px;")
        column.addWidget(name)
        column.addWidget(desc)
        row.addLayout(column, 1)

        # 右侧：输入框 + （浏览 + 状态）一行
        right = QVBoxLayout()
        right.setSpacing(5)
        edit = QLineEdit(stored)
        edit.setObjectName("field")
        edit.setPlaceholderText(detected or hint)
        edit.setMinimumWidth(210)
        edit.textChanged.connect(lambda _v: self._emit_live({key: edit.text().strip()}))
        right.addWidget(edit)

        controls = QHBoxLayout()
        controls.setSpacing(8)
        status = QLabel()
        status.setStyleSheet(f"color:{p.text_tertiary}; font-size:11px;")
        browse = QPushButton("浏览…")
        browse.setObjectName("small")
        browse.setCursor(Qt.PointingHandCursor)
        browse.clicked.connect(lambda _c=False, e=edit: self._pick_path(e, key))
        controls.addWidget(status)
        controls.addStretch(1)
        controls.addWidget(browse)
        right.addLayout(controls)

        row.addLayout(right, 0)

        _sync_path_status(status, stored, detected, key)
        self._path_edits[key] = edit

        return box, status

    def _pick_path(self, edit: QLineEdit, key: str) -> None:
        """弹出目录选择，选完回填输入框并同步状态。"""
        start = edit.text().strip() or edit.placeholderText()
        chosen = QFileDialog.getExistingDirectory(self, "选择数据目录", start)
        if not chosen:
            return
        edit.setText(chosen)
        self._emit_live({key: chosen})

    def _build_data(self, layout: QVBoxLayout) -> None:
        stats = self._stats
        ui = self._ui
        card, body = self._section_card("刷新频率")
        interval = int(ui.get("weather_interval", 30) or 30)
        self.weather_interval_segment = SegmentBar(
            ["15 分钟", "30 分钟", "1 小时"],
            {15: 0, 30: 1, 60: 2}.get(interval, 1),
        )
        self.weather_interval_segment.setFixedWidth(210)
        body.addWidget(
            self._row(
                "天气自动刷新",
                "球上角标与天气页共用这份数据；接口本身半小时才更新一次",
                self.weather_interval_segment,
            )
        )
        self.weather_interval_segment.changed.connect(
            lambda index: self._emit_live({"weather_interval": (15, 30, 60)[index]})
        )
        layout.addWidget(card)

        card, body = self._section_card("活动记录")
        self.stats_label = QLabel(
            f"已记录 {int(stats.get('launches', 0))} 次启动 · "
            f"{int(stats.get('tools_used', 0))} 个工具 · "
            f"{_duration_text(float(stats.get('seconds', 0.0)))}"
        )
        self.stats_label.setStyleSheet(
            f"color:{Theme.palette().text_secondary}; font-size:11px;"
        )
        clear_button = QPushButton("清空活动记录")
        clear_button.setObjectName("smallDanger")
        clear_button.setCursor(Qt.PointingHandCursor)
        clear_button.clicked.connect(self._clear_activity)
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(10)
        row_layout.addWidget(self.stats_label, 1)
        row_layout.addWidget(clear_button)
        body.addWidget(row)
        layout.addWidget(card)

        card, body = self._section_card("运行日志")
        log_hint = QLabel(
            "崩溃与异常堆栈写入 crash.log；超过 512KB 会轮转一份 .1。"
            "启动闪退时先来这里看最后几行。"
        )
        log_hint.setWordWrap(True)
        log_hint.setStyleSheet(
            f"color:{Theme.palette().text_secondary}; font-size:11px;"
        )
        open_logs = QPushButton("打开日志目录")
        open_logs.setObjectName("small")
        open_logs.setCursor(Qt.PointingHandCursor)
        open_logs.clicked.connect(self._open_log_dir)
        log_row = QWidget()
        log_layout = QHBoxLayout(log_row)
        log_layout.setContentsMargins(0, 0, 0, 0)
        log_layout.setSpacing(10)
        log_layout.addWidget(log_hint, 1)
        log_layout.addWidget(open_logs, 0, Qt.AlignTop)
        body.addWidget(log_row)
        layout.addWidget(card)

        card, body = self._section_card("清单")
        name_label = QLabel("应用名称")
        name_label.setObjectName("fieldLabel")
        self.name_edit = QLineEdit(self._app_name)
        self.name_edit.setObjectName("field")
        subtitle_label = QLabel("副标题")
        subtitle_label.setObjectName("fieldLabel")
        self.subtitle_edit = QLineEdit(self._subtitle)
        self.subtitle_edit.setObjectName("field")
        body.addWidget(name_label)
        body.addWidget(self.name_edit)
        body.addSpacing(6)
        body.addWidget(subtitle_label)
        body.addWidget(self.subtitle_edit)

        reset = QPushButton("恢复默认清单")
        reset.setObjectName("smallDanger")
        reset.setCursor(Qt.PointingHandCursor)
        reset.clicked.connect(self._request_reset)
        reset_row = QWidget()
        reset_layout = QHBoxLayout(reset_row)
        reset_layout.setContentsMargins(0, 6, 0, 0)
        reset_layout.setSpacing(10)
        hint = QLabel("删除全部自定义分类与工具，恢复出厂内容")
        self.reset_hint_label = hint
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color:{Theme.palette().text_tertiary}; font-size:11px;")
        reset_layout.addWidget(hint, 1)
        reset_layout.addWidget(reset, 0, Qt.AlignTop)
        body.addWidget(reset_row)
        layout.addWidget(card)

    def _shell_block(self, ui: dict) -> QWidget:
        """外壳选择整块：标题 + 说明 + 一排手牌。"""
        p = Theme.palette()
        block = QWidget()
        layout = QVBoxLayout(block)
        layout.setContentsMargins(0, 2, 0, 0)
        layout.setSpacing(5)
        title = QLabel("小电脑外壳")
        title.setStyleSheet(f"color:{p.text}; font-size:12px; font-weight:600;")
        note = QLabel("屏窗四套一致，只换机身：监视器、麦金塔、红白电视、木纹电视")
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{p.text_tertiary}; font-size:11px;")
        self.shell_picker = _ShellPicker(ui.get("shell_style", art.DEFAULT_SHELL))
        self.shell_picker.changed.connect(
            lambda style: self._emit_live({"shell_style": style})
        )
        layout.addWidget(title)
        layout.addWidget(note)
        layout.addWidget(self.shell_picker)
        return block

    def _skin_block(self, ui: dict) -> QWidget:
        """造型选择整块：两个平台各存一套，先选平台再挑形状。

        原来只有一份 `robot_skin`，给 WorkBuddy 挑了猫耳，Harness 也跟着变。
        现在按平台分开：上面一行切平台，下面一排手牌只改当前这一家。
        """
        p = Theme.palette()
        self._skins = self._skins_from(ui)
        block = QWidget()
        layout = QVBoxLayout(block)
        layout.setContentsMargins(0, 2, 0, 0)
        layout.setSpacing(6)
        title = QLabel("机器人造型")
        title.setStyleSheet(f"color:{p.text}; font-size:12px; font-weight:600;")
        note = QLabel("造型是平台默认剪影；同平台的不同会话会自动带不同小配饰和轻微偏色，仍保留平台色系")
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{p.text_tertiary}; font-size:11px;")
        self.skin_platform = SegmentBar(["WorkBuddy", "Harness"], 0)
        self.skin_platform.setFixedHeight(28)
        self.skin_platform.setFixedWidth(196)
        self.skin_platform.changed.connect(self._on_skin_platform)
        self.skin_picker = _SkinPicker(self._skins["workbuddy"])
        self.skin_picker.changed.connect(self._on_skin_picked)

        # 平台切换放在标题右侧同一行：单独占一行会把「悬浮球大小」挤到折叠线以下
        head = QWidget()
        head_layout = QHBoxLayout(head)
        head_layout.setContentsMargins(0, 0, 0, 0)
        head_layout.setSpacing(12)
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(3)
        column.addWidget(title)
        column.addWidget(note)
        head_layout.addLayout(column, 1)
        head_layout.addWidget(self.skin_platform, 0, Qt.AlignTop)

        layout.addWidget(head)
        layout.addWidget(self.skin_picker)
        return block

    @staticmethod
    def _skins_from(ui: dict) -> dict:
        """读出两家造型：老配置只有一个 robot_skin，当作两家共同的起点。"""
        stored = ui.get("robot_skins")
        if isinstance(stored, dict) and stored:
            base = {str(key): art.robot_skin(value) for key, value in stored.items()}
        else:
            legacy = art.robot_skin(ui.get("robot_skin", DEFAULT_SKIN))
            base = {"workbuddy": legacy, "harness": legacy}
        fallback = base.get("default", DEFAULT_SKIN)
        return {
            "workbuddy": base.get("workbuddy", fallback),
            "harness": base.get("harness", fallback),
        }

    def _skin_key(self) -> str:
        return "workbuddy" if self.skin_platform.current() == 0 else "harness"

    def _on_skin_platform(self, index: int) -> None:
        """切平台不动设置值，只把手牌换成那一家的当前选择。"""
        key = "workbuddy" if index == 0 else "harness"
        self.skin_picker.set_provider(
            Provider.WORKBUDDY if key == "workbuddy" else Provider.HARNESS
        )
        self.skin_picker.set_current(self._skins[key])

    def _on_skin_picked(self, skin: str) -> None:
        key = self._skin_key()
        if self._skins.get(key) == skin:
            return
        self._skins[key] = skin
        self._emit_live({"robot_skins": dict(self._skins)})

    # ---------- 标签切换 ----------

    def _on_tab_changed(self, index: int) -> None:
        self.stack.setCurrentIndex(index)

    def _emit_live(self, values: dict) -> None:
        """把改动同步给主窗口做预览；面板还没接上信号时也不能炸。"""
        if values:
            self.liveChanged.emit(dict(values))

    # ---------- 小部件工厂 ----------

    def _section(self, title: str) -> QLabel:
        p = Theme.palette()
        label = QLabel(title)
        font = QFont()
        font.setPixelSize(Theme.px(11))
        font.setBold(True)
        label.setFont(font)
        label.setStyleSheet(f"color:{p.text_secondary}; letter-spacing:1px;")
        return label

    def _divider(self) -> QFrame:
        p = Theme.palette()
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background:{p.separator}; border:none;")
        return line

    def _section_card(self, title: str) -> Tuple[QWidget, QVBoxLayout]:
        """一个分区卡片：圆角容器 + 顶部标题，内容往返回的布局里加。

        把原来「裸标题 + 分隔线」混搭的统一成卡片，层级一眼看清；
        卡片之间靠外层 spacing 留呼吸感，组内行距收紧。
        """
        p = Theme.palette()
        card = QFrame()
        card.setObjectName("settingsCard")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setStyleSheet(
            f"QFrame#settingsCard {{ background:{p.surface}; "
            f"border:1px solid {p.border}; border-radius:12px; }}"
        )
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(9)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(0)
        title_label = QLabel(title)
        title_font = QFont()
        title_font.setPixelSize(Theme.px(12))
        title_font.setBold(True)
        title_label.setFont(title_font)
        title_label.setStyleSheet(f"color:{p.text};")
        header.addWidget(title_label)
        header.addStretch(1)
        layout.addLayout(header)

        return card, layout

    def _row(self, title: str, description: str, control: QWidget) -> _SettingRow:
        # 读屏用户靠控件自己的名字区分开关；这里统一从设置行标题补上。
        if not control.accessibleName():
            control.setAccessibleName(title)
        if description and not control.accessibleDescription():
            control.setAccessibleDescription(description)
        return _SettingRow(title, description, control)

    # ---------- 行为 ----------

    def _clear_activity(self) -> None:
        if self._on_clear_activity is not None:
            self._on_clear_activity()

    def _open_log_dir(self) -> None:
        """把崩溃日志所在的目录交给资源管理器；打不开也不弹错误。"""
        try:
            path = crash_log_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))
        except Exception:
            pass

    def _sync_sound_children(self, enabled: bool) -> None:
        """总开关关了就把下面几项一起按灭。

        让它们保持亮着能点、点了又没声音，是最糟的一种交互：
        用户会以为功能坏了，而不是以为自己关掉了它。
        """
        for widget in (
            self.chime_switch,
            self.nudge_switch,
            self.tap_switch,
            self.night_switch,
            self.sound_volume_segment,
        ):
            widget.setEnabled(bool(enabled))
        # 标题也跟着淡下去：只压暗开关、标题仍然乌黑，看着还是"能用"
        color = Theme.palette().text if enabled else Theme.palette().text_tertiary
        for row in getattr(self, "_sound_rows", []):
            row.title_label.setStyleSheet(
                f"color:{color}; font-size:{Theme.px(12)}px; font-weight:600;"
            )

    def _preview_sound(self, event: str) -> None:
        """试听：交给主窗口按「面板里刚选的音量」放一遍。

        音量改动已经通过 _emit_live 进了预览覆盖层，所以试听听到的就是
        按保存之后的效果——不用先存再听。
        """
        if self._on_preview_sound is not None:
            self._on_preview_sound(event)

    def _on_autostart_toggled(self, checked: bool) -> None:
        """自启开关：立刻写注册表，再按真实结果回填开关与状态文案。

        这一项不走 result()/保存——自启是系统状态的副作用，不是偏好设置。
        写失败（被安全软件拦、注册表权限异常）时开关必须弹回去，
        否则用户会以为下次开机会启动，实际不会。
        """
        if self._on_autostart_change is None or self._autostart_busy:
            return
        outcome = self._on_autostart_change(bool(checked))
        ok, summary, actual = True, "", bool(checked)
        if isinstance(outcome, dict):
            ok = bool(outcome.get("ok", True))
            summary = str(outcome.get("summary") or "")
            actual = bool(outcome.get("enabled", checked))
        elif isinstance(outcome, tuple) and len(outcome) == 3:
            ok, summary, actual = bool(outcome[0]), str(outcome[1]), bool(outcome[2])
        if summary:
            self.autostart_status.setText(summary)
        # 记进 _autostart：换主题会整页重建，新页面要从这里读回真实状态
        self._autostart["enabled"] = actual
        if summary:
            self._autostart["summary"] = summary
        if not ok or actual != bool(checked):
            self._autostart_busy = True
            self.autostart_switch.setChecked(actual)
            self._autostart_busy = False

    def _request_reset(self) -> None:
        self.reset_requested = True
        self.reject()

    def result(self) -> dict:
        theme = self.theme_picker.current()
        return {
            "name": self.name_edit.text().strip() or "黄拉丁工具箱",
            "subtitle": self.subtitle_edit.text().strip() or "TOOLS & RESEARCH",
            "light_theme": theme["light_theme"],
            "dark_theme": theme["dark_theme"],
            "theme_mode": theme["theme_mode"],
            "dark": theme["dark"],
            "water_enabled": self.water_switch.isChecked(),
            "font_size": ("compact", "normal", "large")[self.font_segment.current()],
            "logo": "retro" if self.logo_segment.current() == 1 else "default",
            "show_tips": self.tips_switch.isChecked(),
            "hide_after_launch": self.hide_switch.isChecked(),
            "close_to_tray": self.tray_switch.isChecked(),
            "floating_ball": self.ball_switch.isChecked(),
            "start_view": ("window", "ball", "tray")[self.start_view_segment.current()],
            "start_delay": int(self.start_delay_slider.value()),
            "watch_agents": self.watch_switch.isChecked(),
            "ball_always_on_top": self.on_top_switch.isChecked(),
            "ball_idle_dim": self.idle_dim_switch.isChecked(),
            "ball_click_action": "weather" if self.ball_click_segment.current() == 1 else "toolbox",
            "ball_screen": "primary" if self.ball_screen_segment.current() == 1 else "last",
            "weather_interval": (15, 30, 60)[self.weather_interval_segment.current()],
            "ball_style": "crt" if self.ball_style_segment.current() == 0 else "orb",
            "shell_style": self.shell_picker.current(),
            "robot_skins": dict(self._skins),
            "robot_skin": self._skins["workbuddy"],
            "ball_scale": round(self.ball_scale_slider.value() / 100.0, 2),
            "snap_to_edge": self.snap_switch.isChecked(),
            "danmaku": self.danmaku_switch.isChecked(),
            "idle_fps": (8, 12, 24)[self.idle_fps_segment.current()],
            "battery_saver": self.battery_saver_switch.isChecked(),
            "agent_sound": self.sound_switch.isChecked(),
            "sound_done": self.chime_switch.isChecked(),
            "sound_nudge": self.nudge_switch.isChecked(),
            "sound_tap": self.tap_switch.isChecked(),
            "sound_night": self.night_switch.isChecked(),
            "sound_volume": "soft" if self.sound_volume_segment.current() == 0 else "normal",
            "workbuddy_dir": self._path_edits.get("workbuddy_dir").text().strip() if self._path_edits.get("workbuddy_dir") else "",
            "harness_dir": self._path_edits.get("harness_dir").text().strip() if self._path_edits.get("harness_dir") else "",
            "clip_enabled": self.clip_switch.isChecked(),
            "clip_hotkey": self.clip_hotkey_edit.text().strip() or "alt+`",
            "clip_max_items": int(self.clip_max_slider.value()),
            "clip_exclude_apps": self.clip_exclude_edit.text().strip(),
            "clip_clear_on_exit": self.clip_clear_switch.isChecked(),
        }


class AboutDialog(_DialogBase):
    """关于面板：名称、简介、制作人、使用说明与版本。

    继承 `_DialogBase`：无边框外壳 + 自绘标题栏 + 可点击的 × 关闭按钮。
    原来的版本直接继承 QDialog、用系统原生标题栏——主窗口是无边框的，
    Windows 会把子对话框原生标题栏的 × 画成灰色不可点状态，正是「X 按不动」的根因。
    """

    def __init__(self, app_name: str, subtitle: str, category_count: int, tool_count: int, parent=None):
        super().__init__(f"关于 {app_name}", f"本地运行 · 数据全程留在本机", parent, width=560)
        p = Theme.palette()

        # ---- 头部：品牌展示区（渐变底 + 徽标 + 标题 + 版本）----
        hero = QFrame()
        hero.setObjectName("aboutHero")
        hero.setAttribute(Qt.WA_StyledBackground, True)
        hero.setStyleSheet(
            f"QFrame#aboutHero {{"
            f"background:qlineargradient(x1:0,y1:0,x2:1,y2:1,"
            f"stop:0 {p.surface},stop:1 {p.surface_alt});"
            f"border:1px solid {p.border};border-radius:14px;}}"
        )
        hero_lay = QHBoxLayout(hero)
        hero_lay.setContentsMargins(18, 16, 18, 16)
        hero_lay.setSpacing(16)

        logo = QLabel()
        logo.setFixedSize(66, 66)
        logo.setPixmap(app_icon(66))
        logo.setAlignment(Qt.AlignCenter)
        hero_lay.addWidget(logo, 0, Qt.AlignVCenter)

        brand = QVBoxLayout()
        brand.setSpacing(5)
        eyebrow = QLabel(subtitle)
        eyebrow.setStyleSheet(
            f"color:{p.text_tertiary}; font-size:{Theme.px(9)}px; "
            "font-weight:700; letter-spacing:2px;"
        )
        brand.addWidget(eyebrow)

        name_label = QLabel(app_name)
        name_font = QFont()
        name_font.setPixelSize(Theme.px(22))
        name_font.setBold(True)
        name_label.setFont(name_font)
        name_label.setStyleSheet(f"color:{p.text};")
        brand.addWidget(name_label)

        badge_row = QHBoxLayout()
        badge_row.setSpacing(8)
        version_chip = QLabel(f"v{APP_VERSION}")
        version_chip.setStyleSheet(
            f"color:{p.accent}; background:transparent; border:1px solid {p.accent}; "
            f"border-radius:8px; padding:1px 8px; "
            f"font-size:{Theme.px(10)}px; font-weight:700;"
        )
        badge_row.addWidget(version_chip)
        tagline = QLabel("本地工作台 · 启动器 / 仪表盘 / 智能体监视 / 粘贴管理")
        tagline.setStyleSheet(
            f"color:{p.text_secondary}; font-size:{Theme.px(10)}px;"
        )
        badge_row.addWidget(tagline)
        badge_row.addStretch()
        brand.addLayout(badge_row)
        hero_lay.addLayout(brand, 1)
        self.root.addWidget(hero)
        self.root.addSpacing(16)

        # ---- 简介：左侧强调线的引语块 ----
        intro = QLabel(
            "把常用软件、硬件状态、天气与喝水提醒、桌面小电脑和粘贴历史"
            "收进一块本地工作台，随手可用。"
            "<span style='color:%s'>所有数据只留在本机。</span>" % p.accent
        )
        intro.setTextFormat(Qt.RichText)
        intro.setWordWrap(True)
        intro.setStyleSheet(
            f"color:{p.text_secondary}; font-size:{Theme.px(12)}px; "
            f"line-height:180%; border-left:2px solid {p.accent}; "
            "padding-left:12px;"
        )
        self.root.addWidget(intro)
        self.root.addSpacing(18)

        # ---- 01 信息：2×2 图标卡 ----
        self.root.addWidget(self._section_header("01", "关于", p))
        self.root.addSpacing(10)
        info_grid = QWidget()
        grid = QGridLayout(info_grid)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(9)
        for i, (glyph, label, value) in enumerate(
            (
                ("heart", "制作人", "tony·黄"),
                ("code", "技术栈", "Python 3 · PySide6 · psutil · zstandard"),
                ("grid", "内容", f"{category_count} 个分类 · {tool_count} 个工具"),
                ("folder", "数据位置", "本机数据目录（清单 · 状态 · 记录 · 剪贴板）"),
            )
        ):
            grid.addWidget(self._info_tile(glyph, label, value, p), i // 2, i % 2)
        self.root.addWidget(info_grid)
        self.root.addSpacing(18)

        # ---- 02 功能：2 列图标网格 ----
        self.root.addWidget(self._section_header("02", "功能一览", p))
        self.root.addSpacing(10)
        feature_grid = QWidget()
        grid = QGridLayout(feature_grid)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(9)
        for i, (glyph, name, desc) in enumerate(
            (
                ("launch", "启动器", "分类网格、拼音搜索、悬停预览；双击启动，拖入文件绑定"),
                ("clock", "使用记录", "最常用与最近使用，启动次数与活跃时长"),
                ("chip", "硬件检测", "四页仪表与 70 秒曲线，系统信息、温度监控与报告导出"),
                ("sun", "天气", "当前天气、未来 7 天与逐小时温度，悬浮球角标同步"),
                ("drop", "喝水管理", "定时轻提醒，间隔 / 饮量 / 目标可调，水钟记录今日进度"),
                ("monitor", "桌面小电脑", "监视 WorkBuddy / DeepSeek Harness 会话，小电脑与圆片两种外观"),
                ("layers", "粘贴管理器", "富文本历史、来源排除、单条置顶、快捷键唤出"),
                ("palette", "自定义与主题", "隐藏入口增删分类与工具；四套主题与界面字号"),
            )
        ):
            grid.addWidget(self._feature_tile(glyph, name, desc, p), i // 2, i % 2)
        self.root.addWidget(feature_grid)
        self.root.addSpacing(18)

        # ---- 03 快捷键：拟物键帽 ----
        self.root.addWidget(self._section_header("03", "快捷键", p))
        self.root.addSpacing(10)
        for caps, desc in (
            (("Ctrl", "F"), "聚焦搜索，支持拼音首字母"),
            (("↑", "↓", "Enter"), "选择并启动工具"),
            (("Ctrl", "Alt", "Space"), "全局呼出或隐藏窗口"),
            (("Alt", "`"), "唤出粘贴管理器（可在设置里改）"),
            (("Ctrl", "Shift", "E"), "进入隐藏的自定义模式"),
            (("Esc",), "关闭浮层或清空搜索"),
        ):
            self.root.addWidget(self._key_line(caps, desc, p))
            self.root.addSpacing(4)
        self.root.addSpacing(16)

        # ---- 小提示 ----
        for tip in (
            "双击卡片启动软件；单击只选中，不会误触",
            "右键卡片可重新定位失效路径、在文件夹中显示",
            "把 exe、快捷方式、批处理或文件夹拖进窗口，可快速添加工具",
            "悬浮球可拖动并吸附窗口边缘，右键切换小电脑 / 圆片、外壳与尺寸",
            "粘贴历史里点每条的图钉置顶；置顶项不会过期，也不会被后来的内容挤掉",
        ):
            self.root.addWidget(self._tip_line(tip, p))
            self.root.addSpacing(3)

        # ---- 底部：一个「关闭」按钮（标题栏的 × 同样可用）----
        self.footer.addStretch()
        close_button = QPushButton("关闭")
        close_button.setObjectName("primary")
        close_button.setAccessibleName("关闭关于窗口")
        close_button.setFixedHeight(32)
        close_button.clicked.connect(self.accept)
        self.footer.addWidget(close_button)

    # ---------- 小部件 ----------

    @staticmethod
    def _divider(p) -> QFrame:
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background:{p.separator}; border:none;")
        return line

    def _section_header(self, index: str, title: str, p) -> QWidget:
        """分区标题：序号徽标 + 名称 + 右侧延伸的细线。"""
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)
        badge = QLabel(index)
        badge.setStyleSheet(
            f"color:{p.accent}; background:{p.accent_soft}; border-radius:5px; "
            f"padding:1px 6px; font-size:{Theme.px(9)}px; font-weight:700;"
        )
        layout.addWidget(badge)
        label = QLabel(title)
        label.setStyleSheet(
            f"color:{p.text}; font-size:{Theme.px(11)}px; font-weight:700; "
            "letter-spacing:0.5px;"
        )
        layout.addWidget(label)
        line = QFrame()
        line.setFixedHeight(1)
        line.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        line.setStyleSheet(f"background:{p.separator}; border:none;")
        layout.addWidget(line, 1)
        return row

    def _info_tile(self, glyph: str, label: str, value: str, p) -> QFrame:
        """信息卡：上方小图标 + 标签，下方取值。"""
        card = QFrame()
        card.setObjectName("aboutTile")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setStyleSheet(
            f"QFrame#aboutTile {{ background:{p.surface}; "
            f"border:1px solid {p.border}; border-radius:10px; }}"
        )
        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 10, 12, 11)
        lay.setSpacing(7)

        head = QHBoxLayout()
        head.setSpacing(7)
        icon = QLabel()
        icon.setPixmap(icon_pixmap(glyph_icon(glyph, 13, p.accent), 13))
        icon.setFixedSize(14, 14)
        head.addWidget(icon)
        key = QLabel(label)
        key.setStyleSheet(
            f"color:{p.text_tertiary}; font-size:{Theme.px(10)}px; font-weight:600;"
        )
        head.addWidget(key)
        head.addStretch()
        lay.addLayout(head)

        val = QLabel(value)
        val.setWordWrap(True)
        val.setStyleSheet(f"color:{p.text}; font-size:{Theme.px(11)}px; font-weight:600;")
        lay.addWidget(val)
        return card

    def _feature_tile(self, glyph: str, name: str, desc: str, p) -> QFrame:
        """功能卡：淡色圆角图标底 + 名称 + 一行说明。"""
        card = QFrame()
        card.setObjectName("aboutFeature")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setStyleSheet(
            f"QFrame#aboutFeature {{ background:{p.surface}; "
            f"border:1px solid {p.border}; border-radius:10px; }}"
        )
        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 11, 12, 12)
        lay.setSpacing(7)

        head = QHBoxLayout()
        head.setSpacing(9)
        icon_wrap = QFrame()
        icon_wrap.setFixedSize(30, 30)
        icon_wrap.setStyleSheet(
            f"background:{p.accent_soft}; border-radius:9px;"
        )
        wrap_lay = QVBoxLayout(icon_wrap)
        wrap_lay.setContentsMargins(0, 0, 0, 0)
        icon = QLabel()
        icon.setPixmap(icon_pixmap(glyph_icon(glyph, 15, p.accent), 15))
        icon.setAlignment(Qt.AlignCenter)
        wrap_lay.addWidget(icon)
        head.addWidget(icon_wrap)

        title = QLabel(name)
        title.setStyleSheet(
            f"color:{p.text}; font-size:{Theme.px(11)}px; font-weight:700;"
        )
        head.addWidget(title)
        head.addStretch()
        lay.addLayout(head)

        detail = QLabel(desc)
        detail.setWordWrap(True)
        detail.setStyleSheet(
            f"color:{p.text_secondary}; font-size:{Theme.px(10)}px; line-height:150%;"
        )
        lay.addWidget(detail)
        return card

    def _key_line(self, caps: tuple, desc: str, p) -> QWidget:
        """快捷键：每个按键画成拟物键帽，用 + 连接。"""
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        caps_box = QHBoxLayout()
        caps_box.setContentsMargins(0, 0, 0, 0)
        caps_box.setSpacing(4)
        for i, cap in enumerate(caps):
            if i:
                plus = QLabel("+")
                plus.setStyleSheet(
                    f"color:{p.text_tertiary}; font-size:{Theme.px(10)}px;"
                )
                caps_box.addWidget(plus)
            key = QLabel(cap)
            key.setAlignment(Qt.AlignCenter)
            key.setStyleSheet(
                f"color:{p.text}; background:{p.surface_alt}; "
                f"border:1px solid {p.border}; border-bottom-width:2px; "
                f"border-radius:5px; padding:2px 7px; "
                f"font-size:{Theme.px(10)}px; font-weight:600;"
            )
            caps_box.addWidget(key)
        caps_box.addStretch()

        holder = QWidget()
        holder.setLayout(caps_box)
        holder.setFixedWidth(182)
        layout.addWidget(holder, 0, Qt.AlignTop)

        detail = QLabel(desc)
        detail.setWordWrap(True)
        detail.setStyleSheet(
            f"color:{p.text_secondary}; font-size:{Theme.px(11)}px;"
        )
        layout.addWidget(detail, 1)
        return row

    def _tip_line(self, text: str, p) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)
        dot = QLabel("•")
        dot.setFixedWidth(8)
        dot.setStyleSheet(f"color:{p.accent}; font-size:{Theme.px(12)}px;")
        dot.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
        label = QLabel(text)
        label.setWordWrap(True)
        label.setStyleSheet(f"color:{p.text_secondary}; font-size:{Theme.px(11)}px;")
        layout.addWidget(dot, 0, Qt.AlignTop)
        layout.addWidget(label, 1)
        return row


def _duration_text(seconds: float) -> str:
    """秒数说成人话：<1 分钟按秒，其余按分钟 / 小时。"""
    seconds = max(0.0, float(seconds))
    if seconds < 60:
        return f"{int(seconds)} 秒"
    minutes = seconds / 60.0
    if minutes < 60:
        return f"{minutes:.0f} 分钟"
    return f"{minutes / 60.0:.1f} 小时"


def _detected_path(key: str) -> str:
    """探测到的数据源路径，给输入框当占位提示。探测失败返回空串。"""
    try:
        from core.agents.paths import detect_all

        locations = detect_all()
        location = locations.get("workbuddy" if key == "workbuddy_dir" else "harness")
        return (location.resolved or "") if location else ""
    except Exception:
        return ""


def _sync_path_status(status: QLabel, stored: str, detected: str, key: str) -> None:
    """根据「已存 / 探测」更新路径行的状态小字。"""
    from pathlib import Path

    p = Theme.palette()
    if stored:
        exists = Path(stored).is_dir()
        if exists:
            status.setText("已指定")
            status.setStyleSheet(f"color:{p.accent}; font-size:11px;")
        else:
            status.setText("路径失效")
            status.setStyleSheet(f"color:{p.danger if hasattr(p, 'danger') else '#C0403F'}; font-size:11px;")
    elif detected:
        status.setText("自动")
        status.setStyleSheet(f"color:{p.text_tertiary}; font-size:11px;")
    else:
        status.setText("未找到")
        status.setStyleSheet(f"color:{p.text_tertiary}; font-size:11px;")
