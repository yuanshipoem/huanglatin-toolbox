"""自定义控件集合：窗口按钮、分类按钮、工具卡片、流式布局与对话框。"""

from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import List, Optional, Tuple

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QMimeData,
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
    QDrag,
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
    QApplication,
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
    QListWidget,
    QMenu,
    QMessageBox,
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
from core.launcher import FILE_DIALOG_FILTER, pretty_path, resolve_launch_path
from core.metadata import program_fields


def _device_has_battery() -> bool:
    """台式机没有电池：电池降帧开关对它没有意义，界面上要如实说明。"""
    try:
        import psutil

        return psutil.sensors_battery() is not None
    except Exception:
        return False
from core.models import APP_VERSION, Category, Section, Tool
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


# 拖拽排序专用的 MIME 类型：只在本窗口内认，拒收外部文本/文件拖放
CATEGORY_MIME = "application/x-huanglatin-category-id"
TOOL_MIME = "application/x-huanglatin-tool-id"


def _mime_text(mime: Optional[QMimeData], fmt: str) -> Optional[str]:
    """读取内部拖放 MIME 的 UTF-8 文本；不是这种格式或解码失败返回 None。"""
    if mime is None or not mime.hasFormat(fmt):
        return None
    try:
        value = bytes(mime.data(fmt)).decode("utf-8")
    except (UnicodeDecodeError, TypeError):
        return None
    return value or None


# 危险色：路径失效、删除等破坏性状态统一用它
_DANGER = "#E8605A"


def menu_style() -> str:
    p = Theme.palette()
    primary = p.control_colors()["primary"]
    return (
        f"QMenu {{ background:{p.surface}; border:1px solid {p.border}; "
        f"border-radius:10px; padding:6px; }}"
        f"QMenu::item {{ padding:8px 26px 8px 12px; border-radius:6px; }}"
        f"QMenu::item:selected {{ background:{primary}; color:{p.accent_text}; }}"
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
        # 纯图标按钮没有可见文字，显式给出稳定的无障碍名称。
        self.setAccessibleName(tooltip)
        self.setFixedSize(30, 30)
        self.setCursor(Qt.ArrowCursor)
        if symbol == "close":
            self.setProperty("close", True)
        self._badge = False
        self._refresh_icon()

    def _refresh_icon(self) -> None:
        p = Theme.palette()
        self.setIcon(glyph_icon(self.symbol, 15, p.window_btn))

    def set_badge(self, visible: bool) -> None:
        """在按钮角上显示更新提醒小红点。"""
        visible = bool(visible)
        if self._badge != visible:
            self._badge = visible
            self.update()

    def has_badge(self) -> bool:
        return self._badge

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if not self._badge:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor("#FFFFFF"), 1.4))
        painter.setBrush(QColor("#E8605A"))
        painter.drawEllipse(QRectF(self.width() - 11.0, 4.0, 8.0, 8.0))
        painter.end()

    def refresh(self) -> None:
        self._refresh_icon()
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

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
    reorderRequested = Signal(str, str, bool)
    # 工具卡片拖到分类按钮上：工具 id、目标分类 id
    toolDropRequested = Signal(str, str)

    def __init__(
        self,
        category: Category,
        parent: Optional[QWidget] = None,
        custom_mode: bool = False,
    ):
        super().__init__(parent)
        self.category = category
        self.custom_mode = custom_mode
        self.selected = False
        self.hovered = False
        self._focused = False
        self._press_pos: Optional[QPoint] = None
        self._drop_hover = False
        self._drop_after = True
        self._tool_drop_hover = False
        self._setup_motion()
        # 比旧版矮 2px，九个默认分类可在 800px 高的窗口里一屏排开。
        self.setFixedHeight(40)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(f"分类：{category.name}")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAcceptDrops(custom_mode)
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
            if not self.custom_mode:
                self.clicked.emit(self.category.id)
                event.accept()
                return
            self._press_pos = event.position().toPoint()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if (
            self.custom_mode
            and self._press_pos is not None
            and event.buttons() & Qt.LeftButton
            and (event.position().toPoint() - self._press_pos).manhattanLength()
            >= QApplication.startDragDistance()
        ):
            self._start_drag()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self._press_pos is not None:
            pos = event.position().toPoint()
            self._press_pos = None
            if self.rect().contains(pos):
                self.clicked.emit(self.category.id)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _start_drag(self) -> None:
        self._press_pos = None
        mime = QMimeData()
        mime.setData(CATEGORY_MIME, self.category.id.encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        pixmap = self.grab()
        drag.setPixmap(pixmap.scaledToWidth(160, Qt.SmoothTransformation))
        drag.setHotSpot(QPoint(18, 18))
        drag.exec(Qt.MoveAction)

    def _drag_source(self, event) -> Optional[str]:
        if not self.custom_mode:
            return None
        source = _mime_text(event.mimeData(), CATEGORY_MIME)
        return None if source == self.category.id else source

    def _tool_drag_source(self, event) -> Optional[str]:
        if not self.custom_mode:
            return None
        return _mime_text(event.mimeData(), TOOL_MIME)

    def _set_drop_hint(self, after: Optional[bool]) -> None:
        if after is None:
            self._drop_hover = False
        else:
            self._drop_hover = True
            self._drop_after = after
        self.update()

    def _set_tool_drop_hint(self, active: bool) -> None:
        if self._tool_drop_hover != active:
            self._tool_drop_hover = active
            self.update()

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        self._drag_has_hint = False
        self._tool_drag_active = self._tool_drag_source(event) is not None
        if self._drag_source(event) is not None or self._tool_drag_source(event) is not None:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_source(event) is not None:
            self._set_tool_drop_hint(False)
            point = event.position().toPoint()
            self._drag_has_hint = True
            self._set_drop_hint(point.y() >= self.height() // 2)
            event.acceptProposedAction()
        elif self._tool_drag_source(event) is not None:
            # 工具悬在分类上：整行高亮提示「松手放进这个分类」。
            self._set_drop_hint(None)
            self._tool_drag_active = True
            self._set_tool_drop_hint(True)
            self.setProperty("dropLabel", "将放入这里" if self.category.sections else "松手放入此分类")
            self.update()
            event.acceptProposedAction()
        else:
            self._set_drop_hint(None)
            self._set_tool_drop_hint(False)
            event.ignore()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self._drag_has_hint = False
        self._tool_drag_active = False
        self._set_drop_hint(None)
        self._set_tool_drop_hint(False)
        self.setProperty("dropLabel", "")
        self.update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        source = self._drag_source(event)
        tool_source = self._tool_drag_source(event)
        after = self._drop_after
        if source is not None and not getattr(self, "_drag_has_hint", False):
            after = True
        self._drag_has_hint = False
        self._tool_drag_active = False
        self.setProperty("dropLabel", "")
        self._set_drop_hint(None)
        self._set_tool_drop_hint(False)
        if source is not None:
            self.reorderRequested.emit(source, self.category.id, after)
            event.acceptProposedAction()
            return
        if tool_source is not None:
            self.toolDropRequested.emit(tool_source, self.category.id)
            event.acceptProposedAction()
            return
        event.ignore()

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
        controls = p.control_colors()
        cy = self.height() / 2
        center = round(cy)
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
            indicator = QRect(4, int(center - 10 * sel), 3, int(20 * sel))
            painter.setBrush(QColor(p.accent))
            painter.drawRoundedRect(indicator, 1.5, 1.5)

        icon_color = mix_color(QColor(p.icon_tint), QColor(p.accent), sel)
        icon = category_small_icon(self.category.icon, 18, icon_color.name())
        painter.drawPixmap(15, round(cy - 9), 18, 18, icon_pixmap(icon, 18))

        font = QFont()
        font.setPixelSize(Theme.px(13))
        font.setBold(sel > 0.5)
        painter.setFont(font)
        painter.setPen(mix_color(QColor(p.text), QColor(p.accent), sel))
        painter.drawText(43, center + 6, self.category.name)

        preview = str(self.property("dragPreview") or "")
        is_source = preview == "源工具"
        is_target = preview == "目标分类"
        if is_source:
            painter.save()
            tint = QColor(p.text_secondary)
            tint.setAlpha(32)
            painter.setPen(Qt.NoPen)
            painter.setBrush(tint)
            painter.drawRoundedRect(rect, 8, 8)
            painter.setPen(QColor(p.text_secondary))
            badge_text = "原处"
            painter.restore()
        elif is_target:
            wash = QColor(p.accent)
            wash.setAlpha(28)
            painter.save()
            painter.setBrush(wash)
            painter.setPen(QPen(QColor(p.accent), 2))
            painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 8, 8)
            painter.restore()
            badge_text = "目标"
        else:
            badge_text = None
        count_text = "移入" if self._tool_drop_hover else (badge_text or str(len(self.category.tools)))
        count_font = QFont()
        count_font.setPixelSize(Theme.px(12))
        painter.setFont(count_font)
        metrics = QFontMetrics(count_font)
        count_width = metrics.horizontalAdvance(count_text)
        badge_rect = QRect(self.width() - count_width - 24, round(cy - 8), count_width + 13, 18)
        if self._tool_drop_hover:
            target_text = self.property("dropLabel") or "移入"
            target_width = metrics.horizontalAdvance(target_text) + 13
            badge_rect = QRect(
                self.width() - target_width - 8, round(cy - 8), target_width, 18
            )
            painter.setBrush(QColor(controls["primary"]))
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(badge_rect, 9, 9)
            painter.setPen(QColor(p.accent_text))
            count_text = target_text
        else:
            painter.setBrush(mix_color(QColor(p.surface_alt), QColor(p.surface), sel))
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(badge_rect, 9, 9)
            painter.setPen(mix_color(QColor(p.text_tertiary), QColor(p.accent), sel))
        painter.drawText(badge_rect, Qt.AlignCenter, count_text)
        if self._tool_drop_hover:
            wash = QColor(p.accent)
            wash.setAlpha(26)
            painter.setBrush(wash)
            painter.setPen(QPen(QColor(p.accent), 2))
            painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 8, 8)

        # 键盘焦点：Tab 过来时能一眼看到落点（QSS 全局关掉了原生 outline）
        if self._focused:
            focus = QColor(p.accent)
            focus.setAlpha(190)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(focus, 2))
            painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 7, 7)
        if self._drop_hover:
            painter.setPen(QPen(QColor(p.accent), 2))
            y = self.height() - 1 if self._drop_after else 1
            painter.drawLine(14, y, self.width() - 14, y)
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
    # 先取高分辨率图标，按实际比例缩放后再居中；放大采样不会因原图留白偏到卡片左侧。
    sample = max(4, int(round(side * 0.56)))
    if icon is not None and not icon.isNull():
        drawn = icon.pixmap(icon.actualSize(QSize(sample, sample)))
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

    # 在同一个方框内适配：非正方形图标沿较短轴居中，不硬凑到框的满高满宽。
    gw, gh = drawn.width(), drawn.height()
    box = side * (0.56 if icon is not None and not icon.isNull() else 0.68)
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
                x = min(anchor.x() - self.width() - 10, available.right() - self.width() - 8)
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
    moveRequested = Signal(str, object)
    relocateRequested = Signal(str)
    favoriteRequested = Signal(str)
    reorderRequested = Signal(str, str, bool)

    CARD_WIDTH = 226
    CARD_HEIGHT = 158
    CARD_SCALES = {"small": 0.88, "medium": 1.0, "large": 1.18}
    LIST_HEIGHT = 70

    def __init__(
        self,
        tool: Tool,
        category: Category,
        custom_mode: bool = False,
        parent: Optional[QWidget] = None,
        list_mode: bool = False,
        card_size: str = "medium",
        categories: Optional[list] = None,
    ):
        super().__init__(parent)
        self.tool = tool
        self.category = category
        self._categories = list(categories) if categories is not None else [category]
        self.custom_mode = custom_mode
        self.list_mode = bool(list_mode)
        self.card_size = card_size if card_size in self.CARD_SCALES else "medium"
        self.scale = 1.0 if self.list_mode else self.CARD_SCALES[self.card_size]
        self.hovered = False
        self.kb_selected = False
        self._focused = False
        self._badge_hover = False
        self._press_pos: Optional[QPoint] = None
        self._drop_hover = False
        self._drop_after = True
        self.extra_icon: Optional[QIcon] = None
        self._extra_pixmap: Optional[QPixmap] = None
        self.usage: Optional[dict] = None
        if self.list_mode:
            self.setFixedHeight(self.LIST_HEIGHT)
            self.setMinimumWidth(320)
            self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        else:
            self.setFixedSize(
                round(self.CARD_WIDTH * self.scale), round(self.CARD_HEIGHT * self.scale)
            )
            self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAcceptDrops(custom_mode)
        self.setAccessibleName(f"{tool.name}，{tool.description or '未填写描述'}")
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)

        self._tip_timer = QTimer(self)
        self._tip_timer.setSingleShot(True)
        self._tip_timer.setInterval(550)
        self._tip_timer.timeout.connect(self._show_tip)

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(18)
        shadow.setOffset(0, 2)
        shadow.setColor(QColor(0, 0, 0, 12))
        self.setGraphicsEffect(shadow)

        # 悬停只动画自绘的底色/描边/按钮，不逐帧改 QGraphicsDropShadowEffect：
        # 改模糊半径会让 Qt 每帧重算阴影并连带重绘整片网格，滑过卡片时明显掉帧。
        self._hover_p = 0.0
        self._lift = QVariantAnimation(self)
        self._lift.setDuration(180)
        self._lift.setEasingCurve(QEasingCurve.OutCubic)
        self._lift.valueChanged.connect(self._apply_lift)

    def _apply_lift(self, value) -> None:
        self._hover_p = float(value)
        self.update()

    def _animate_lift(self, target: float) -> None:
        self._lift.stop()
        self._lift.setStartValue(self._hover_p)
        self._lift.setEndValue(float(target))
        self._lift.start()

    def _show_tip(self) -> None:
        if not self.hovered or not _CARD_TIPS_ENABLED:
            return
        if getattr(self.tool, "needs_confirmation", False) and self.tool.path_state == "ready":
            state = "待确认（双击查看程序并确认）"
        else:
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
        self._extra_pixmap = (
            icon_pixmap(icon, 52) if icon is not None and not icon.isNull() else None
        )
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
        self._badge_hover = False
        self._tip_timer.stop()
        _hide_card_tip()
        self._animate_lift(0.0)
        super().leaveEvent(event)

    def _edit_badge_rect(self) -> QRect:
        """自定义模式下卡片右上角的铅笔编辑入口。"""
        if self.list_mode:
            return QRect(self.width() - 82, 22, 26, 26)
        return QRect(
            round((self.CARD_WIDTH - 44) * self.scale),
            round(14 * self.scale),
            round(26 * self.scale),
            round(26 * self.scale),
        )

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        hover = self.custom_mode and self._edit_badge_rect().contains(event.position().toPoint())
        if hover != self._badge_hover:
            self._badge_hover = hover
            self.update()
        if (
            self.custom_mode
            and self._press_pos is not None
            and event.buttons() & Qt.LeftButton
            and (event.position().toPoint() - self._press_pos).manhattanLength()
            >= QApplication.startDragDistance()
        ):
            self._start_drag()
            return
        super().mouseMoveEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            _hide_card_tip()
            if self.custom_mode and self._edit_badge_rect().contains(event.position().toPoint()):
                return
            self.launched.emit(self.tool.id)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        _hide_card_tip()
        if (
            event.button() == Qt.LeftButton
            and self.custom_mode
            and self._edit_badge_rect().contains(event.position().toPoint())
        ):
            self.editRequested.emit(self.tool.id)
            event.accept()
            return
        if event.button() == Qt.LeftButton and self.custom_mode:
            self._press_pos = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._press_pos = None
        super().mouseReleaseEvent(event)

    def _start_drag(self) -> None:
        self._press_pos = None
        _hide_card_tip()
        mime = QMimeData()
        mime.setData(TOOL_MIME, self.tool.id.encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        pixmap = self.grab()
        drag.setPixmap(pixmap.scaledToWidth(180, Qt.SmoothTransformation))
        drag.setHotSpot(QPoint(20, 20))
        drag.exec(Qt.MoveAction)

    def _drag_source(self, event) -> Optional[str]:
        if not self.custom_mode:
            return None
        mime = event.mimeData()
        if not mime.hasFormat(TOOL_MIME):
            return None
        try:
            source = bytes(mime.data(TOOL_MIME)).decode("utf-8")
        except (UnicodeDecodeError, TypeError):
            return None
        return None if source == self.tool.id else source

    def _set_drop_hint(self, after: Optional[bool]) -> None:
        if after is None:
            self._drop_hover = False
            if getattr(self, "_line", None) is not None:
                self._line.hide()
        else:
            self._drop_hover = True
            self._drop_after = after
            if getattr(self, "_line", None) is None:
                self._line = _DropIndicator(self, Theme.palette().accent)
            self._line.show_side(after)
        self.update()

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        self._last_drag_had_hint = False
        if self._drag_source(event) is not None:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_source(event) is not None:
            point = event.position().toPoint()
            self._last_drag_had_hint = True
            self._set_drop_hint(point.x() >= self.width() // 2)
            event.acceptProposedAction()
        else:
            self._set_drop_hint(None)
            event.ignore()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        # Qt can skip DragLeave when a real drag ends without entering another widget.
        # No drop may use a hint left over from an earlier drag that passed here.
        self._last_drag_had_hint = False
        self._set_drop_hint(None)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        source = self._drag_source(event)
        after = self._drop_after if getattr(self, "_last_drag_had_hint", False) else True
        self._last_drag_had_hint = False
        self._set_drop_hint(None)
        if source is None:
            event.ignore()
            return
        self.reorderRequested.emit(source, self.tool.id, after)
        event.acceptProposedAction()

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
        self._context_menu = menu
        menu.aboutToHide.connect(lambda: setattr(self, "_context_menu", None))
        fav_text = "取消收藏置顶" if self.tool.favorite else "收藏置顶"
        fav_icon = glyph_icon("star", 15, p.accent if self.tool.favorite else p.text)

        def add_favorite() -> None:
            menu.addAction(fav_icon, fav_text, lambda: self.favoriteRequested.emit(self.tool.id))

        if not self.custom_mode and not self.tool.is_ready:
            # 普通模式下待绑定的卡片：不给任何修改入口
            add_favorite()
            menu.addSeparator()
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
        menu.addSeparator()
        add_favorite()
        if self.custom_mode:
            menu.addSeparator()
            move_menu = menu.addMenu("移到分类 / 分栏")
            for category in self._categories:
                if category.sections:
                    sub = move_menu.addMenu(category.name)
                    for section in category.sections:
                        sub.addAction(
                            section.name,
                            lambda cid=category.id, sid=section.id: self.moveRequested.emit(self.tool.id, (cid, sid)),
                        )
                    sub.addAction(
                        "未分栏",
                        lambda cid=category.id: self.moveRequested.emit(self.tool.id, (cid, "")),
                    )
                else:
                    move_menu.addAction(
                        category.name,
                        lambda cid=category.id: self.moveRequested.emit(self.tool.id, (cid, "")),
                    )
            menu.addAction(glyph_icon("up", 15, p.text), "上移", lambda: self.moveRequested.emit(self.tool.id, -1))
            menu.addAction(glyph_icon("down", 15, p.text), "下移", lambda: self.moveRequested.emit(self.tool.id, 1))
            menu.addAction(glyph_icon("edit", 15, p.text), "编辑…", lambda: self.editRequested.emit(self.tool.id))
            danger = menu.addAction(glyph_icon("trash", 15, p.text), "移除", lambda: self.removeRequested.emit(self.tool.id))
            danger.setIcon(glyph_icon("trash", 15, "#E8605A"))
        menu.exec(self.mapToGlobal(position))

    def _status_info(self, p) -> Tuple[str, QColor, QColor]:
        state = self.tool.path_state
        if state == "ready" and getattr(self.tool, "needs_confirmation", False):
            return "待确认", QColor(p.accent_soft), QColor(p.accent_on_soft or p.accent)
        if state == "ready":
            return "已就绪", QColor(p.accent_soft), QColor(p.accent_on_soft or p.accent)
        if state == "missing":
            return "路径失效", QColor(232, 96, 90, 32), QColor(_DANGER)
        return "待绑定", QColor(p.surface_alt), QColor(p.text_secondary)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if getattr(self, "_line", None) is not None and self._drop_hover:
            self._line.show_side(self._drop_after)

    def paintEvent(self, event) -> None:
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        if self.list_mode:
            self._paint_list(painter, p)
        else:
            painter.save()
            painter.scale(self.scale, self.scale)
            self._paint_grid(painter, p)
            painter.restore()
        painter.end()

    def _paint_grid(self, painter: QPainter, p) -> None:
        width, height = self.CARD_WIDTH, self.CARD_HEIGHT
        rect = QRect(1, 1, width - 3, height - 3)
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

        state = self.tool.path_state
        painter.setOpacity(0.48 if state == "missing" else 1.0)
        if self._extra_pixmap is not None:
            painter.drawPixmap(18, 18, 52, 52, self._extra_pixmap)
        else:
            pixmap = category_tile_pixmap(self.category.icon, self.category.color, 52)
            painter.drawPixmap(18, 18, 52, 52, pixmap)
        painter.setOpacity(1.0)
        if state == "missing":
            painter.setPen(QPen(QColor(p.surface), 2))
            painter.setBrush(QColor(_DANGER))
            painter.drawEllipse(QRect(58, 14, 11, 11))

        name_font = QFont()
        name_font.setPixelSize(Theme.px(14))
        name_font.setBold(True)
        painter.setFont(name_font)
        painter.setPen(QColor(p.text))
        name_x = 18
        if self.tool.favorite:
            star = glyph_icon("star", 14, p.accent)
            painter.drawPixmap(18, 81, 14, 14, icon_pixmap(star, 14))
            name_x = 36
        painter.drawText(name_x, 94, self.tool.name)

        desc_font = QFont()
        desc_font.setPixelSize(Theme.px(12))
        painter.setFont(desc_font)
        painter.setPen(QColor(p.text_secondary))
        metrics = QFontMetrics(desc_font)
        description = metrics.elidedText(self.tool.description, Qt.ElideRight, width - 36)
        painter.drawText(18, 115, description)

        status_text, status_bg, status_fg = self._status_info(p)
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

        button_rect = QRect(width - 46, 123, 28, 28)
        active = self.hovered or self.kb_selected or self._focused
        painter.setBrush(QColor(p.control_colors()["primary"] if active else p.surface_alt))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(button_rect)
        arrow = glyph_icon("arrow", 13, p.accent_text if active else p.accent)
        painter.drawPixmap(
            button_rect.center().x() - 6, button_rect.center().y() - 6, 12, 12, icon_pixmap(arrow, 12)
        )

        if self.custom_mode:
            badge = QRect(width - 44, 14, 26, 26)
            painter.setPen(QPen(QColor(p.accent if self._badge_hover else p.border), 1))
            painter.setBrush(QColor(p.accent_soft if self._badge_hover else p.surface_alt))
            painter.drawRoundedRect(badge, 8, 8)
            edit = glyph_icon("edit", 14, p.accent)
            painter.drawPixmap(
                badge.center().x() - 7, badge.center().y() - 7, 14, 14, icon_pixmap(edit, 14)
            )
        if self._drop_hover:
            painter.setPen(QPen(QColor(p.accent), 3))
            x = 3 if not self._drop_after else width - 4
            painter.drawLine(x, 12, x, height - 12)

    def _paint_list(self, painter: QPainter, p) -> None:
        width, height = self.width(), self.height()
        rect = QRect(1, 1, width - 3, height - 3)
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

        state = self.tool.path_state
        painter.setOpacity(0.48 if state == "missing" else 1.0)
        if self._extra_pixmap is not None:
            painter.drawPixmap(14, 15, 40, 40, self._extra_pixmap)
        else:
            painter.drawPixmap(
                14, 15, 40, 40, category_tile_pixmap(self.category.icon, self.category.color, 40)
            )
        painter.setOpacity(1.0)

        text_x = 68
        if self.tool.favorite:
            painter.drawPixmap(text_x, 18, 14, 14, icon_pixmap(glyph_icon("star", 14, p.accent), 14))
            text_x += 18
        name_font = QFont()
        name_font.setPixelSize(Theme.px(14))
        name_font.setBold(True)
        painter.setFont(name_font)
        painter.setPen(QColor(p.text))
        name_metrics = QFontMetrics(name_font)
        status_text, status_bg, status_fg = self._status_info(p)
        status_font = QFont()
        status_font.setPixelSize(Theme.px(12))
        status_metrics = QFontMetrics(status_font)
        status_width = status_metrics.horizontalAdvance(status_text) + 18
        status_x = width - 72 - status_width
        name_width = max(40, status_x - text_x - 14)
        painter.drawText(
            QRect(text_x, 12, name_width, 24),
            Qt.AlignLeft | Qt.AlignVCenter,
            name_metrics.elidedText(self.tool.name, Qt.ElideRight, name_width),
        )

        desc_font = QFont()
        desc_font.setPixelSize(Theme.px(12))
        painter.setFont(desc_font)
        painter.setPen(QColor(p.text_secondary))
        painter.drawText(
            QRect(text_x, 37, name_width, 22),
            Qt.AlignLeft | Qt.AlignVCenter,
            QFontMetrics(desc_font).elidedText(self.tool.description, Qt.ElideRight, name_width),
        )

        painter.setFont(status_font)
        status_rect = QRect(status_x, (height - 20) // 2 - 1, status_width, 20)
        painter.setBrush(status_bg)
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(status_rect, 9.5, 9.5)
        painter.setPen(status_fg)
        painter.drawText(status_rect, Qt.AlignCenter, status_text)

        active = self.hovered or self.kb_selected or self._focused
        button_rect = QRect(width - 46, (height - 28) // 2, 28, 28)
        painter.setBrush(QColor(p.control_colors()["primary"] if active else p.surface_alt))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(button_rect)
        arrow = glyph_icon("arrow", 13, p.accent_text if active else p.accent)
        painter.drawPixmap(
            button_rect.center().x() - 6, button_rect.center().y() - 6, 12, 12, icon_pixmap(arrow, 12)
        )
        if self.custom_mode:
            badge = self._edit_badge_rect()
            painter.setPen(QPen(QColor(p.accent if self._badge_hover else p.border), 1))
            painter.setBrush(QColor(p.accent_soft if self._badge_hover else p.surface_alt))
            painter.drawRoundedRect(badge, 8, 8)
            painter.drawPixmap(
                badge.center().x() - 7, badge.center().y() - 7, 14, 14,
                icon_pixmap(glyph_icon("edit", 14, p.accent), 14),
            )
        if self._drop_hover:
            painter.setPen(QPen(QColor(p.accent), 3))
            y = 6 if not self._drop_after else height - 7
            painter.drawLine(12, y, width - 12, y)
        painter.end()


class AddToolCard(QFrame):
    """网格末尾的“添加工具”入口。"""

    clicked = Signal()
    toolDropped = Signal(str)

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        list_mode: bool = False,
        card_size: str = "medium",
        section_id: str = "",
        category_id: str = "",
    ):
        super().__init__(parent)
        self.list_mode = bool(list_mode)
        self.card_size = card_size if card_size in ToolCard.CARD_SCALES else "medium"
        self.scale = 1.0 if self.list_mode else ToolCard.CARD_SCALES[self.card_size]
        self.section_id = section_id
        self.category_id = category_id
        self.hovered = False
        self._focused = False
        self._drop_hover = False
        self.setAcceptDrops(bool(category_id))
        if self.list_mode:
            self.setFixedHeight(56)
            self.setMinimumWidth(320)
            self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        else:
            self.setFixedSize(
                round(ToolCard.CARD_WIDTH * self.scale),
                round(ToolCard.CARD_HEIGHT * self.scale),
            )
            self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("添加工具")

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

    def _drop_source(self, event) -> Optional[str]:
        if not self.category_id:
            return None
        return _mime_text(event.mimeData(), TOOL_MIME)

    def _set_drop_hover(self, active: bool) -> None:
        if self._drop_hover != active:
            self._drop_hover = active
            self.update()

    def update_constraints(self, section_name: str) -> None:
        self._section_name = section_name
        self.setAccessibleDescription(f"松手放到「{section_name}」末尾；这里只接收工具卡片")
        self.update()

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if self._drop_source(event) is not None:
            self._set_drop_hover(True)
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        if self._drop_source(event) is not None:
            self._set_drop_hover(True)
            event.acceptProposedAction()
        else:
            self._set_drop_hover(False)
            event.ignore()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self._set_drop_hover(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        source = self._drop_source(event)
        self._set_drop_hover(False)
        if source is None:
            event.ignore()
            return
        self.toolDropped.emit(source)
        event.acceptProposedAction()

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
        active = self.hovered or self._focused or self._drop_hover
        rect = QRect(1, 1, self.width() - 3, self.height() - 3)
        painter.setBrush(QColor(p.surface if active else Qt.transparent))
        painter.setPen(
            QPen(
                QColor(p.accent if active else p.border),
                2 if (self._focused or self._drop_hover) else 1,
                Qt.SolidLine if self._drop_hover else Qt.DashLine,
            )
        )
        painter.drawRoundedRect(rect, 12, 12)
        font = QFont()
        font.setPixelSize(Theme.px(12))
        painter.setFont(font)

        if self.list_mode:
            painter.setPen(QColor(p.accent if active else p.text_secondary))
            painter.drawText(self.rect(), Qt.AlignCenter, "＋ 添加工具")
            painter.end()
            return

        painter.save()
        painter.scale(self.scale, self.scale)
        width, height = ToolCard.CARD_WIDTH, ToolCard.CARD_HEIGHT
        icon = glyph_icon("plus", 26, p.accent if active else p.text_tertiary)
        painter.drawPixmap((width - 28) // 2, 50, 28, 28, icon_pixmap(icon, 28))
        painter.setPen(QColor(p.accent if active else p.text_secondary))
        painter.drawText(QRect(0, 92, width, 20), Qt.AlignHCenter | Qt.AlignTop, "添加工具")
        hint_font = QFont()
        hint_font.setPixelSize(Theme.px(11))
        painter.setFont(hint_font)
        painter.setPen(QColor(p.text_tertiary))
        painter.drawText(
            QRect(14, 116, width - 28, 20),
            Qt.AlignHCenter | Qt.AlignTop,
            "松手移到这里" if self._drop_hover else "拖入程序或文件夹也可以",
        )
        painter.restore()
        painter.end()


class _DropIndicator(QWidget):
    """不抢占拖放命中的卡片落点指示线。before 时沿左缘，after 时沿右缘。"""

    def __init__(self, parent: QWidget, accent: str):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self._accent = QColor(accent)
        self._after = True
        self.hide()

    def show_side(self, after: bool) -> None:
        self._after = after
        if self.parentWidget() is not None:
            w = max(4, min(6, self.parentWidget().width()))
            self.setGeometry(self.parentWidget().width() - w if after else 0, 8, w, max(0, self.parentWidget().height() - 16))
        self.show()
        self.raise_()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setBrush(self._accent)
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(QRectF(self.rect()), self.width() / 2, self.width() / 2)
        painter.end()


class SectionDropPanel(QFrame):
    """可接收工具卡片的分栏容器：把卡片拖到栏内空白处即可移动进来。"""

    toolDropped = Signal(str, str)

    def __init__(self, section_id: str = "", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.section_id = section_id
        self._drop_hover = False
        self.setAcceptDrops(True)

    def _drop_source(self, event) -> Optional[str]:
        return _mime_text(event.mimeData(), TOOL_MIME)

    def _set_drop_hover(self, active: bool) -> None:
        if self._drop_hover != active:
            self._drop_hover = active
            self.update()

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if self._drop_source(event) is not None:
            self._set_drop_hover(True)
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        if self._drop_source(event) is not None:
            self._set_drop_hover(True)
            event.acceptProposedAction()
        else:
            self._set_drop_hover(False)
            event.ignore()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self._set_drop_hover(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        source = self._drop_source(event)
        self._set_drop_hover(False)
        if source is None:
            event.ignore()
            return
        self.toolDropped.emit(source, self.section_id)
        event.acceptProposedAction()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if not self._drop_hover:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        paint = Theme.palette()
        primary = paint.control_colors()["primary"]
        wash = QColor(paint.accent)
        wash.setAlpha(24)
        painter.setBrush(wash)
        painter.setPen(QPen(QColor(paint.accent), 2, Qt.DashLine))
        painter.drawRoundedRect(QRectF(1, 1, self.width() - 2, self.height() - 2), 12, 12)
        if self.width() > 132:
            text = f"放到「{getattr(self, '_section_name', self.section_id or '未分栏')}」末尾"
            font = painter.font()
            font.setPixelSize(max(10, Theme.px(11)))
            painter.setFont(font)
            metrics = QFontMetrics(font)
            box_w = metrics.horizontalAdvance(text) + 16
            box_h = metrics.height() + 8
            x = max(10, self.width() - box_w - 12)
            box = QRectF(x, 5, box_w, box_h)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(primary))
            painter.drawRoundedRect(box, 7, 7)
            painter.setPen(QColor(paint.accent_text))
            painter.drawText(box, Qt.AlignVCenter | Qt.AlignHCenter, text)
        painter.end()


# ---------------------------------------------------------------------------
# 流式布局
# ---------------------------------------------------------------------------


class FlowLayout(QLayout):
    """均匀铺满每行的工具卡片；“添加工具”占满剩余位置。"""
    """自动换行的卡片布局。"""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        spacing: int = 20,
        margin: int = 4,
        single_column: bool = False,
    ):
        super().__init__(parent)
        self._items: List = []
        self._spacing = spacing
        self._single_column = bool(single_column)
        self.setContentsMargins(margin, margin, margin, margin)

    def set_single_column(self, enabled: bool) -> None:
        self._single_column = bool(enabled)
        self.invalidate()

    def is_single_column(self) -> bool:
        return self._single_column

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
        rows: List[List[tuple]] = []
        if self._single_column:
            width = max(0, rect.width() - margins.left() - margins.right())
            row_x = rect.x() + margins.left()
            row_y = rect.y() + margins.top()
            for item in self._items:
                item_size = item.sizeHint()
                row_height = max(1, item_size.height())
                if not test_only:
                    item.setGeometry(QRect(row_x, row_y, width, row_height))
                row_y += row_height + self._spacing
            if not self._items:
                return margins.top() + margins.bottom()
            return row_y - self._spacing - rect.y() + margins.bottom()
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
                if item.widget() in getattr(self.parentWidget(), "_card_widgets", ()):
                    if not rows or line_height == 0:
                        rows.append([])
                    rows[-1].append((item.widget(), item_size, x))
            x = next_x
            line_height = max(line_height, item_size.height())
        # Keep a constant minimum gap between cards. Tracking is not part of
        # each item's size hint, so the ordinary Qt addStretch route would
        # swallow every spare pixel; give that space to the widgets instead.
        if not test_only and rows:
            line_x = rect.x() + margins.left()
            for row_items in rows:
                room = max(1, effective_right - line_x + 1)
                total = sum(item_size.width() for _, item_size, _ in row_items)
                gap = (room - total) / len(row_items)
                for widget, item_size, original_x in row_items:
                    box = widget.geometry()
                    box.setWidth(item_size.width() + round(gap))
                    box.moveLeft(round((original_x - rect.x() - margins.left()) * room / max(1, total + self._spacing * (len(row_items) - 1))) + line_x)
                    widget.setGeometry(box)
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
        self._pressed = False
        self._focus_from_keyboard = False
        self._dragging = False
        self.setFixedSize(self.W + 4, self.H + 4)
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
            if self.isEnabled():
                self._pressed = True
                self.setFocus(Qt.MouseFocusReason)
                self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if not self.isEnabled():
            self._pressed = False
        if event.button() == Qt.LeftButton and self._pressed:
            self._pressed = False
            self.update()
            if self.isEnabled() and self.rect().contains(event.position().toPoint()):
                self.setChecked(not self._checked)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self._focus_from_keyboard = event.reason() in (
            Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason
        )
        self.update()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.EnabledChange:
            self._pressed = False
            self.update()

    def focusOutEvent(self, event) -> None:
        self._focus_from_keyboard = False
        self.update()
        super().focusOutEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            if self.isEnabled() and not event.isAutoRepeat():
                self._focus_from_keyboard = True
                self.setChecked(not self._checked)
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        if not self.isEnabled():
            painter.setOpacity(0.45)

        track = QRectF(2.5, 2.5, self.W - 1.0, self.H - 1.0)
        on_color = QColor(p.control_colors()["primary"])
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
        left = track.left() + 2
        right = track.right() - 2 - size
        x = left + (right - left) * self._pos
        knob_rect = QRectF(x, track.top() + 2, size, size)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 26))
        painter.drawEllipse(knob_rect.adjusted(0, 1.2, 0, 1.2))
        painter.setBrush(QColor(p.surface))
        painter.drawEllipse(knob_rect)
        if self._focus_from_keyboard:
            painter.setOpacity(1)
            painter.setPen(QPen(QColor(p.focus), 2))
            painter.setBrush(Qt.NoBrush)
            # 焦点环在轨道外侧，不用颜色掩盖选中态。
            painter.drawRoundedRect(track.adjusted(1, 1, -1, -1), track.height() / 2, track.height() / 2)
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
        self._press = -1
        self.setFixedHeight(self.HEIGHT)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("选项")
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
            self._press = index
            self.setFocus(Qt.MouseFocusReason)
            if index >= 0 and index != self._current:
                self.set_current(index, emit=True)
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._press >= 0:
            self._press = -1
            self.update()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key_Left, Qt.Key_Up, Qt.Key_Right, Qt.Key_Down):
            step = -1 if event.key() in (Qt.Key_Left, Qt.Key_Up) else 1
            self.set_current(self._current + step, emit=True)
            self.update()
            event.accept()
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:
        self._press = -1
        super().focusOutEvent(event)
        self.update()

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
            if selected or index == self._press:
                pill = rect.adjusted(1.5, 1.5, -1.5, -1.5)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(0, 0, 0, 16))
                painter.drawRoundedRect(pill.adjusted(0, 1.4, 0, 1.4), pill.height() / 2.0, pill.height() / 2.0)
                painter.setBrush(QColor(p.accent_soft if index == self._press else p.surface))
                painter.setPen(QPen(QColor(p.accent if selected and index == self._press else p.border), 1))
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
        if self._press < 0 and self.hasFocus() and 0 <= self._current < len(rects):
            painter.setPen(QPen(QColor(p.focus), 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(rects[self._current].adjusted(1, 1, -1, -1), 9, 9)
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
        controls = p.control_colors()
        primary = controls["primary"]
        primary_hover = controls["hover"]
        primary_pressed = controls["pressed"]
        self.setStyleSheet(
            f"QDialog {{ background:transparent; }}"
            f"QFrame#dialogShell {{ background:{p.window}; border:1px solid {p.border}; border-radius:14px; }}"
            f"QLabel#dialogTitle {{ font-size:18px; font-weight:600; color:{p.text}; }}"
            f"QLabel#dialogDesc {{ color:{p.text_secondary}; font-size:12px; }}"
            f"QCheckBox {{ color:{p.text_secondary}; font-size:12px; spacing:7px; }}"
            f"QLabel#fieldLabel {{ color:{p.text_secondary}; font-size:12px; font-weight:600; }}"
            f"QLabel#autofillHint {{ color:{p.text_secondary}; font-size:11.5px; }}"
            f"QLineEdit#field, QComboBox#field, QPlainTextEdit#field {{ background:{p.surface}; color:{p.text}; "
            f"border:1px solid {p.border}; border-radius:9px; padding:8px 11px; }}"
            f"QPushButton#primary {{ background:{primary}; color:{p.accent_text}; border:none; "
            f"border-radius:9px; padding:9px 20px; font-weight:600; }}"
            f"QPushButton#primary:hover {{ background:{primary_hover}; }}"
            f"QPushButton#primary:pressed {{ background:{primary_pressed}; }}"
            f"QPushButton#secondary {{ background:{p.surface}; color:{p.text}; "
            f"border:1px solid {p.border}; border-radius:9px; padding:9px 20px; }}"
            f"QPushButton#secondary:hover {{ border-color:{primary}; background:{p.surface_hover}; }}"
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
        # 自动高度对话框里，说明文字只能占自己的行高，不能把剩余空间吃掉
        # 变成标题与正文之间的大空档。
        desc_label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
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
        # 标题、说明、边距和页脚加在一起是定值；正文视口怎么变它都不变。
        # 首次布局后量一次并记住，之后不能拿「当前窗高 - 当前视口」现减：
        # setFixedHeight 后 Qt 的布局/尺寸传播可能还没落定，那一减会把视口
        # 又被算进 chrome，展开时多长出一截，反而把页脚顶出小屏。
        self._dialog_chrome: Optional[int] = None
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

    def _available_height(self) -> int:
        """当前屏幕扣掉任务栏后的可用高度；测试可覆写来模拟小屏。"""
        screen = self.screen() or QGuiApplication.primaryScreen()
        return screen.availableGeometry().height() if screen is not None else 0

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._height_capped:
            return
        self._height_capped = True
        if not self._auto_height:
            # 定高的面板只在小屏上退让：页内自带滚动条，压一压还能用完
            available = self._available_height()
            if available > 0:
                limit = int(available * 0.9)
                if self.height() > limit:
                    self.setFixedHeight(max(360, limit))
            self._center_pending = True
            self._center_on_parent()
            return
        if self._dialog_chrome is None and self.scroll.height() > 0:
            # 显示前的首轮布局已经让窗体与滚动区形成了一套一致的几何，
            # 这是最可靠的一次「窗高 - 视口高」；之后再改视口就不能现减。
            measured = self.height() - self.scroll.height()
            if measured >= 80:
                self._dialog_chrome = measured
        self._relayout(first=True)
        self._center_pending = True  # 布局还会再长一次，等最终尺寸出来再居中
        self._center_on_parent()

    def _relayout(self, first: bool = False) -> None:
        """按当前内容重算内容区高度。

        换 tab 后两页内容能差一半长，不重算不是留一大块空白，就是把底下的行切掉。
        """
        available = self._available_height()
        if available <= 0:
            return
        # 先按内容要高度，超出可用空间才让内容区滚动。整窗（含阴影留白）
        # 不超过屏幕可用高度的 90%，小屏上任务栏、标题和底部按钮都留得住。
        content_height = self._content_height()
        self.body.setMinimumHeight(content_height)  # 别让行被压扁，说明文字才不会被切
        total_limit = max(1, int(available * 0.9))
        chrome = self._dialog_chrome
        if chrome is None:
            # 首次 showEvent 时还没有真实稳定几何，用 sizeHint 偏保守地估。
            chrome = max(80, self.sizeHint().height() - self.scroll.height())
        limit = max(1, total_limit - chrome)
        viewport = min(max(120, content_height + 3), limit)
        self.scroll.setFixedHeight(viewport)
        # adjustSize() 在顶层窗口上只可靠地放大，缩小时会沿用先前的默认
        # 高度；直接算出整窗目标高度，才能让小屏上的弹窗也真正缩下来。
        self.resize(self.width(), chrome + viewport)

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
        x = anchor.center().x() - self.width() // 2
        y = anchor.center().y() - self.height() // 2
        # 父窗靠边或小屏时也把弹窗夹回当前屏幕可用区域，不让底栏或
        # 右上角关闭键落到屏幕外。
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            x = max(available.left(), min(x, available.right() - self.width() + 1))
            y = max(available.top(), min(y, available.bottom() - self.height() + 1))
        self.move(x, y)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        # adjustSize 的几何传播要等这一轮布局落定；每次窗口真正定下来时
        # 顺手刷新固定部分高度。setFixedHeight(正文) 不会触发窗口 resize，
        # 所以不会把「新视口 + 旧窗高」那段瞬态量进去。
        if self._auto_height and self.scroll.height() > 0 and self.height() >= self.scroll.height() + 80:
            self._dialog_chrome = self.height() - self.scroll.height()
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
        visible_items = []
        for index in range(layout.count()):
            item = layout.itemAt(index)
            widget = item.widget()
            # 明确隐藏的控件（例如折叠起来的图标网格）不应占高度或间距。
            if widget is not None and widget.isHidden():
                continue
            visible_items.append(item)
        total += layout.spacing() * max(0, len(visible_items) - 1)
        for item in visible_items:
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


class IconTile(QAbstractButton):
    """图标选择网格中的单个候选块：可聚焦、可用键盘选择的紧凑芯片。"""

    TILE_W = 48
    TILE_H = 48
    ICON_SIZE = 20

    selected = Signal(str)
    focused = Signal(str)
    navigate = Signal(str, str)

    def __init__(self, token: str, title: str, render, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.token = token
        self.title = title
        self._render = render  # callable(size, selected_color) -> QPixmap
        self.selected_state = False
        self.hovered = False
        self._override: Optional[QPixmap] = None  # 本地图片预览
        self.setFixedSize(self.TILE_W, self.TILE_H)
        self.setCheckable(True)
        # 网格只保留一个 Tab 停靠点；其余芯片由方向键到达（见 IconPicker）。
        self.setFocusPolicy(Qt.ClickFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(title)
        self.setAccessibleName(f"选择图标：{title}")
        self.setAccessibleDescription("图标选项，未选中；按空格或回车选择")
        self.clicked.connect(lambda _checked=False: self.selected.emit(self.token))

    def set_selected(self, selected: bool) -> None:
        self.selected_state = selected
        if self.isChecked() != selected:
            self.blockSignals(True)
            self.setChecked(selected)
            self.blockSignals(False)
        self.setAccessibleDescription(
            "图标选项，已选中" if selected else "图标选项，未选中；按空格或回车选择"
        )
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

    def focusInEvent(self, event: QEvent) -> None:  # noqa: N802
        super().focusInEvent(event)
        self.focused.emit(self.token)
        self.update()

    def focusOutEvent(self, event: QEvent) -> None:  # noqa: N802
        super().focusOutEvent(event)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        # 背景：默认完全透明，悬停浅底，选中淡蓝底 + 细环
        box = QRectF(2, 2, self.width() - 4, self.height() - 4)
        selected = self.isChecked()
        if selected:
            painter.setPen(QPen(QColor(p.accent_fill or p.accent), 1.5))
            painter.setBrush(QColor(p.accent_soft))
            painter.drawRoundedRect(box, 9, 9)
        elif self.hovered:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(p.surface_hover))
            painter.drawRoundedRect(box, 9, 9)
        if self.hasFocus():
            # 键盘焦点用独立、清楚的环；和选中描边可同时出现，不靠颜色单独传达。
            focus_box = QRectF(0.75, 0.75, self.width() - 1.5, self.height() - 1.5)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(p.focus), 1.8))
            painter.drawRoundedRect(focus_box, 10, 10)

        # 图形
        icon_size = self.ICON_SIZE
        if self._override is not None and not self._override.isNull():
            pixmap = self._override
        else:
            pixmap = self._render(icon_size, p.accent if selected else p.icon_tint)
        painter.drawPixmap(
            (self.width() - icon_size) // 2, 6, icon_size, icon_size, pixmap
        )

        # 中文名
        name_font = QFont()
        name_font.setPixelSize(Theme.px(9))
        painter.setFont(name_font)
        painter.setPen(QColor(p.accent if selected else p.text_secondary))
        painter.drawText(
            QRectF(0, 30, self.width(), 14), Qt.AlignHCenter | Qt.AlignTop, self.title
        )
        painter.end()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        directions = {
            Qt.Key_Left: "left",
            Qt.Key_Right: "right",
            Qt.Key_Up: "up",
            Qt.Key_Down: "down",
            Qt.Key_Home: "home",
            Qt.Key_End: "end",
        }
        if event.key() in directions:
            self.navigate.emit(self.token, directions[event.key()])
            event.accept()
            return
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.click()
            event.accept()
            return
        super().keyPressEvent(event)


class IconPicker(QWidget):
    """可视化图标选择网格：自动 / 内置矢量（中文名） / 程序图标 / 本地图片。"""

    FILE_TOKEN = "__file__"
    AUTO_TOKEN = ""
    EXE_TOKEN = "@exe"
    GRID_COLUMNS = 9
    expandedChanged = Signal(bool)

    def __init__(
        self,
        initial: str = "",
        allow_program_icon: bool = False,
        parent: Optional[QWidget] = None,
        compact: bool = False,
    ):
        super().__init__(parent)
        self._value = ""
        self._file_name = ""
        self._compact = bool(compact)
        self._expanded = not self._compact
        self._active_token = ""
        self._toggle_button: Optional[QPushButton] = None
        self._preview: Optional[QLabel] = None

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)

        # 展开后的选择网格：48×48 紧凑芯片，固定 9 列，行优先排列。
        self.grid_host = QWidget()
        grid = QGridLayout(self.grid_host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(3)
        grid.setVerticalSpacing(3)
        grid.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self._grid = grid
        self._tile_count = 0
        self.tiles: dict[str, IconTile] = {}

        def make_tile(token: str, title: str, render) -> IconTile:
            tile = IconTile(token, title, render, self.grid_host)
            tile.selected.connect(self._pick)
            tile.focused.connect(self._set_active_token)
            tile.navigate.connect(self._move_focus)
            row, column = divmod(self._tile_count, self.GRID_COLUMNS)
            grid.addWidget(tile, row, column, Qt.AlignLeft | Qt.AlignTop)
            self._tile_count += 1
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

        # 当前选择的说明：始终单行，过长时中间省略，全文留在提示与可访问名里。
        self.caption = QLabel("")
        caption_font = QFont()
        caption_font.setPixelSize(Theme.px(11))
        self.caption.setFont(caption_font)
        self.caption.setWordWrap(False)
        self.caption.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.caption.setMinimumHeight(self.caption.fontMetrics().height() + 2)

        if self._compact:
            bar = QWidget(self)
            bar.setObjectName("iconPickerBar")
            bar_layout = QHBoxLayout(bar)
            bar_layout.setContentsMargins(0, 0, 0, 0)
            bar_layout.setSpacing(8)
            preview = QLabel(bar)
            preview.setObjectName("iconPickerPreview")
            preview.setFixedSize(IconTile.TILE_W, IconTile.TILE_H)
            preview.setAlignment(Qt.AlignCenter)
            preview.setAccessibleName("当前图标预览")
            bar_layout.addWidget(preview)
            bar_layout.addWidget(self.caption, 1)
            toggle = QPushButton("更换图标…", bar)
            toggle.setObjectName("secondary")
            toggle.setCheckable(True)
            toggle.setAccessibleName("更换图标")
            toggle.setToolTip("展开图标选择")
            toggle.clicked.connect(self._on_toggle_clicked)
            bar_layout.addWidget(toggle, 0, Qt.AlignVCenter)
            self._preview = preview
            self._toggle_button = toggle
            self.grid_host.hide()
            column.addWidget(bar)
            column.addWidget(self.grid_host)
        else:
            column.addWidget(self.grid_host)
            column.addWidget(self.caption)

        self.set_value(initial)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "caption"):
            self._refresh_caption()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        # 展开的网格是弹窗里的一个临时选择层：Esc 先退出这一层，不把
        # 整个添加/编辑工具弹窗一并关掉。焦点在磁贴时按键会冒泡到这里。
        if event.key() == Qt.Key_Escape and self._compact and self._expanded:
            self._set_expanded(False)
            event.accept()
            return
        super().keyPressEvent(event)

    # ---------- 紧凑模式与键盘导航 ----------

    def _on_toggle_clicked(self, checked: bool = False) -> None:
        self._set_expanded(bool(checked))

    def _set_expanded(self, expanded: bool) -> None:
        """紧凑模式的展开/收起；变更后由所属对话框重算高度。"""
        if not self._compact or self._toggle_button is None:
            return
        expanded = bool(expanded)
        if expanded == self._expanded:
            return
        self._expanded = expanded
        button = self._toggle_button
        button.blockSignals(True)
        button.setChecked(expanded)
        button.blockSignals(False)
        button.setText("收起图标" if expanded else "更换图标…")
        button.setToolTip("收起图标选择" if expanded else "展开图标选择")
        button.setAccessibleName("收起图标" if expanded else "更换图标")
        if expanded:
            self.grid_host.show()
            QTimer.singleShot(0, self, self._focus_active_tile)
        else:
            had_focus = self.grid_host.isAncestorOf(QApplication.focusWidget())
            self.grid_host.hide()
            if had_focus:
                button.setFocus(Qt.TabFocusReason)
        self.updateGeometry()
        self.expandedChanged.emit(expanded)

    def _focus_active_tile(self) -> None:
        tile = self.tiles.get(self._active_token) or self.tiles.get(self.AUTO_TOKEN)
        if tile is not None and tile.isVisible():
            tile.setFocus(Qt.TabFocusReason)

    def _tile_key_for_value(self) -> str:
        if self._value.startswith("file:"):
            return self.FILE_TOKEN
        if self._value in self.tiles:
            return self._value
        return self.AUTO_TOKEN

    def _set_active_token(self, token: str) -> None:
        """Roving tab stop：整个网格只有一个 Tab 入口，其余仅能点击/方向键到达。"""
        if token not in self.tiles:
            return
        self._active_token = token
        for key, tile in self.tiles.items():
            tile.setFocusPolicy(Qt.StrongFocus if key == token else Qt.ClickFocus)

    def _move_focus(self, token: str, direction: str) -> None:
        order = list(self.tiles)
        if token not in order:
            return
        index = order.index(token)
        target = index
        if direction == "home":
            target = 0
        elif direction == "end":
            target = len(order) - 1
        elif direction == "left":
            target = max(0, index - 1)
        elif direction == "right":
            target = min(len(order) - 1, index + 1)
        elif direction == "up":
            target = max(0, index - self.GRID_COLUMNS)
        elif direction == "down":
            candidate = index + self.GRID_COLUMNS
            target = candidate if candidate < len(order) else index
        tile = self.tiles[order[target]]
        tile.setFocus(Qt.TabFocusReason)
        self._set_active_token(tile.token)

    def _refresh_preview(self) -> None:
        if not self._compact or self._preview is None:
            return
        p = Theme.palette()
        key = self._tile_key_for_value()
        tile = self.tiles[key]
        size = IconTile.ICON_SIZE + 8
        pixmap: Optional[QPixmap] = None
        if key == self.FILE_TOKEN and self._value.startswith("file:"):
            icon = icon_from_file(self._value[5:], size)
            if not icon.isNull():
                pixmap = icon_pixmap(icon, size)
        if pixmap is None or pixmap.isNull():
            pixmap = tile._render(size, p.accent)
        self._preview.setPixmap(pixmap)
        self._preview.setStyleSheet(
            f"QLabel#iconPickerPreview {{ background:{p.accent_soft}; "
            f"border:1px solid {p.border}; border-radius:10px; }}"
        )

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
                # 点击已把候选芯片切到选中；取消选择文件时要退回原来的图标。
                self._sync_tiles()
                return
            token = f"file:{path}"
            self._file_name = path.replace("\\", "/").split("/")[-1]
        self._value = token
        self._sync_tiles()
        self._refresh_caption()
        if self._compact and self._expanded:
            self._set_expanded(False)

    def _sync_tiles(self) -> None:
        for token, tile in self.tiles.items():
            tile.set_selected(token == self._value)
        if self._value.startswith("file:"):
            icon = icon_from_file(self._value[5:], IconTile.ICON_SIZE)
            if not icon.isNull():
                self.tiles[self.FILE_TOKEN].set_pixmap_override(icon_pixmap(icon, IconTile.ICON_SIZE))
        else:
            self.tiles[self.FILE_TOKEN].set_pixmap_override(None)
        self._set_active_token(self._tile_key_for_value())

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
        self.caption.setToolTip(text)
        self.caption.setAccessibleName(text)
        if self._compact and self._preview is not None:
            self._preview.setAccessibleName(f"当前图标预览：{self.caption_plain_text(text)}")
            self._preview.setToolTip(text)
            self._refresh_preview()
        if self.caption.width() > 40:
            width = max(60, self.caption.width() - 2)
        else:
            reserved = 188 if self._compact else 4
            width = max(60, self.width() - reserved)
        self.caption.setText(self.caption.fontMetrics().elidedText(text, Qt.ElideMiddle, width))

    @staticmethod
    def caption_plain_text(text: str) -> str:
        return text.removeprefix("当前：")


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
        base = tint_for(self.color_name)[0]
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

    AUTOFILL_IDLE_HINT = "选择程序后，自动补全空着的资料。"

    def __init__(
        self,
        categories: List[Category],
        current_category_id: str,
        tool: Optional[Tool] = None,
        parent: Optional[QWidget] = None,
        section_id: str = "",
    ):
        super().__init__(
            "添加工具" if tool is None else "编辑工具",
            "先选择程序，空着的名称、版本与详情会自动补齐；再确认图标并保存。",
            parent,
            width=580,
        )
        self.tool = tool
        self.categories = categories
        self._initial_section_id = (tool.section_id if tool else section_id) or ""

        self.icon_picker = IconPicker(
            tool.icon if tool else "", allow_program_icon=True, parent=self, compact=True
        )
        self.icon_picker.expandedChanged.connect(self._on_icon_expanded)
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
        self.section_combo = QComboBox()
        self.section_combo.setObjectName("field")
        self.category_combo.currentIndexChanged.connect(self._sync_sections)
        self._sync_sections()

        self.path_edit = QLineEdit((tool.path or "") if tool else "")
        self.path_edit.setObjectName("field")
        self.path_edit.setPlaceholderText("选择 .exe 程序文件（可选）")
        self.path_edit.textEdited.connect(self._clear_autofill_hint)
        self.path_edit.editingFinished.connect(lambda: self._autofill_from_path(notify=True))
        self.args_edit = QLineEdit(tool.args if tool else "")
        self.args_edit.setObjectName("field")
        self.args_edit.setPlaceholderText("启动参数（可选）")
        self.autofill_hint = QLabel(self.AUTOFILL_IDLE_HINT)
        self.autofill_hint.setObjectName("autofillHint")
        self.autofill_hint.setWordWrap(False)
        self.autofill_hint.setToolTip(self.AUTOFILL_IDLE_HINT)
        self.autofill_hint.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

        # 主路径先行：先选程序并读取信息，再确认名称和图标；其余选填项放后面。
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

        autofill_row = QHBoxLayout()
        autofill_row.setSpacing(8)
        autofill = QPushButton("读取程序信息")
        autofill.setObjectName("secondary")
        autofill.setToolTip("从程序文件读取名称、版本、发行商等，只填入空白项")
        autofill.clicked.connect(lambda _checked=False: self._autofill_from_path(notify=True))
        autofill_row.addWidget(autofill)
        autofill_row.addWidget(self.autofill_hint, 1)
        self.root.addLayout(autofill_row)

        self.add_field("名称", self.name_edit)
        self.add_field("图标", self.icon_picker)
        self.add_field("描述", self.desc_edit)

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
        self.add_field("分栏", self.section_combo)
        self.add_field("详细介绍", self.detail_edit)
        self.add_field("启动参数", self.args_edit)
        self.add_buttons()
        # 编辑旧条目时顺手补齐此前空着的版本/详情，打开即可看到，取消则不落盘
        if tool is not None:
            self._autofill_from_path()

    def _sync_sections(self) -> None:
        """分类切换后，分栏候选跟着换；尽量保留已选分栏。"""
        category_id = self.category_combo.currentData()
        previous = self.section_combo.currentData() if hasattr(self, "section_combo") else ""
        if not previous:
            previous = self._initial_section_id
        category = next((item for item in self.categories if item.id == category_id), None)
        self.section_combo.blockSignals(True)
        self.section_combo.clear()
        self.section_combo.addItem("未分栏", "")
        for section in (category.sections if category else []):
            self.section_combo.addItem(section.name, section.id)
        index = self.section_combo.findData(previous or "")
        self.section_combo.setCurrentIndex(index if index >= 0 else 0)
        self.section_combo.blockSignals(False)

    def _set_autofill_hint(self, text: str) -> None:
        self.autofill_hint.setText(text)
        self.autofill_hint.setToolTip(text)

    def _clear_autofill_hint(self, *_args) -> None:
        self._set_autofill_hint(self.AUTOFILL_IDLE_HINT)

    def _on_icon_expanded(self, _expanded: bool) -> None:
        """图标区展开/收起后，让弹窗重新计算高度，页脚始终留在屏幕内。"""
        self.root.invalidate()
        self.root.activate()
        self.body.adjustSize()
        self._relayout()
        QTimer.singleShot(0, self, self._relayout)

    def _autofill_from_path(self, notify: bool = False) -> None:
        """从程序版本资源补全空白项；手动写过的内容永远不覆盖。"""
        raw = self.path_edit.text().strip()
        if not raw:
            if notify:
                self._set_autofill_hint("先在上方选择程序文件，再读取信息。")
            return
        resolved = resolve_launch_path(raw) or raw
        target = Path(resolved)
        if not target.exists():
            if notify:
                self._set_autofill_hint("找不到这个路径，请检查程序文件是否还在。")
            return
        if resolved != raw:
            self.path_edit.setText(resolved)
        self.path_edit.setCursorPosition(0)
        fields = program_fields(resolved)
        filled: List[str] = []
        if not self.name_edit.text().strip() and fields.get("name"):
            self.name_edit.setText(fields["name"])
            filled.append("名称")
        if not self.desc_edit.text().strip() and fields.get("description"):
            self.desc_edit.setText(fields["description"])
            filled.append("描述")
        if not self.version_edit.text().strip() and fields.get("version"):
            self.version_edit.setText(fields["version"])
            filled.append("版本")
        if not self.detail_edit.toPlainText().strip() and fields.get("detail"):
            self.detail_edit.setPlainText(fields["detail"])
            filled.append("详情")
        # 导入软件默认展示程序自身图标：自动态时切到程序图标
        if not self.icon_picker.value():
            self.icon_picker.set_value(IconPicker.EXE_TOKEN)
            filled.append("图标")
        if notify:
            if filled:
                self._set_autofill_hint("已读取程序信息，自动填入：" + "、".join(filled) + "。")
            else:
                self._set_autofill_hint("已读取程序信息；已有内容保持不变，可按需修改。")

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择程序", "", FILE_DIALOG_FILTER)
        if path:
            path = resolve_launch_path(path) or path
            self.path_edit.setText(path)
            self._autofill_from_path(notify=True)

    def _browse_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择文件夹")
        if path:
            self.path_edit.setText(path)
            self._autofill_from_path(notify=True)

    def accept(self) -> None:  # noqa: D401
        if not self.name_edit.text().strip():
            self._autofill_from_path()
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, "还差一个名称", "请给工具起个名字，方便在卡片上认出来。")
            self.name_edit.setFocus()
            return
        super().accept()

    def result_tool(self) -> Tool:
        tool = self.tool or Tool(id=uuid.uuid4().hex[:10], name="")
        tool.name = self.name_edit.text().strip() or "未命名工具"
        tool.description = self.desc_edit.text().strip()
        tool.version = self.version_edit.text().strip()
        tool.detail = self.detail_edit.toPlainText().strip()
        raw_path = self.path_edit.text().strip()
        tool.path = (resolve_launch_path(raw_path) or raw_path) if raw_path else None
        tool.args = self.args_edit.text().strip()
        tool.icon = self.icon_picker.value() or None
        tool.placeholder = not bool(tool.path)
        tool.category_id = self.category_combo.currentData()
        tool.section_id = self.section_combo.currentData() or ""
        return tool

    @property
    def selected_category_id(self) -> str:
        return self.category_combo.currentData()

    @property
    def selected_section_id(self) -> str:
        return self.section_combo.currentData() or ""


class SectionDialog(_DialogBase):
    """分类里的分栏：添加 / 重命名一个小分组。"""

    def __init__(self, section: Optional[Section] = None, parent: Optional[QWidget] = None):
        super().__init__(
            "添加分栏" if section is None else "编辑分栏",
            "分栏把同一分类里的工具再分组，方便把常用的一批收在一起。",
            parent,
            width=440,
        )
        self.section = section
        self.name_edit = QLineEdit(section.name if section else "")
        self.name_edit.setObjectName("field")
        self.name_edit.setPlaceholderText("分栏名称，例如：写作材料")
        self.desc_edit = QLineEdit(section.description if section else "")
        self.desc_edit.setObjectName("field")
        self.desc_edit.setPlaceholderText("一句话说明（可选）")
        self.add_field("名称", self.name_edit)
        self.add_field("说明", self.desc_edit)
        self.add_buttons()

    def result_section(self) -> Section:
        section = self.section or Section(id=uuid.uuid4().hex[:10], name="")
        section.name = self.name_edit.text().strip() or "未命名分栏"
        section.description = self.desc_edit.text().strip()
        return section

    def accept(self) -> None:  # noqa: D401
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, "还差一个名称", "请给分栏起个名字。")
            self.name_edit.setFocus()
            return
        super().accept()


class CategoryDialog(_DialogBase):
    """分类添加 / 编辑面板，包含分栏结构。"""

    def __init__(self, category: Optional[Category] = None, parent: Optional[QWidget] = None):
        super().__init__(
            "添加分类" if category is None else "编辑分类",
            "分类用来组织你的工具；还可以在分类里再分栏。",
            parent,
            width=580,
        )
        self.category = category
        self.sections = [
            Section(id=item.id, name=item.name, description=item.description)
            for item in (category.sections if category else [])
        ]

        self.name_edit = QLineEdit(category.name if category else "")
        self.name_edit.setObjectName("field")
        self.name_edit.setPlaceholderText("分类名称")
        self.desc_edit = QLineEdit(category.description if category else "")
        self.desc_edit.setObjectName("field")
        self.desc_edit.setPlaceholderText("一句话描述（可选）")

        self.icon_picker = IconPicker(category.icon if category else "grid", parent=self)

        self.color_picker = ColorPicker(category.color if category else "blue", parent=self)

        sections_box = QWidget()
        sections_layout = QVBoxLayout(sections_box)
        sections_layout.setContentsMargins(0, 0, 0, 0)
        sections_layout.setSpacing(8)
        self.sections_list = QListWidget()
        self.sections_list.setObjectName("field")
        self.sections_list.setFixedHeight(96)
        self.sections_list.itemDoubleClicked.connect(lambda _item: self._edit_section())
        sections_layout.addWidget(self.sections_list)
        buttons_row = QHBoxLayout()
        buttons_row.setSpacing(6)
        for text, handler in (
            ("添加", self._add_section),
            ("编辑", self._edit_section),
            ("删除", self._remove_section),
            ("上移", lambda: self._move_section(-1)),
            ("下移", lambda: self._move_section(1)),
        ):
            button = QPushButton(text)
            button.setObjectName("secondary")
            button.clicked.connect(handler)
            buttons_row.addWidget(button)
        buttons_row.addStretch(1)
        sections_layout.addLayout(buttons_row)
        self._refresh_sections()

        self.add_field("名称", self.name_edit)
        self.add_field("描述", self.desc_edit)
        self.add_field("分栏", sections_box)
        self.add_field("图标", self.icon_picker)
        self.add_field("配色", self.color_picker)
        self.add_buttons()

    def _refresh_sections(self, select_id: str = "") -> None:
        self.sections_list.clear()
        for section in self.sections:
            self.sections_list.addItem(section.name)
            item = self.sections_list.item(self.sections_list.count() - 1)
            item.setData(Qt.UserRole, section.id)
            if section.description:
                item.setToolTip(section.description)
            if section.id == select_id:
                self.sections_list.setCurrentItem(item)

    def _current_section(self) -> Optional[Section]:
        item = self.sections_list.currentItem()
        if item is None:
            return None
        section_id = item.data(Qt.UserRole)
        return next((item for item in self.sections if item.id == section_id), None)

    def _add_section(self) -> None:
        dialog = SectionDialog(None, self)
        if dialog.exec() != SectionDialog.Accepted:
            return
        section = dialog.result_section()
        self.sections.append(section)
        self._refresh_sections(section.id)

    def _edit_section(self) -> None:
        current = self._current_section()
        if current is None:
            return
        dialog = SectionDialog(current, self)
        if dialog.exec() != SectionDialog.Accepted:
            return
        result = dialog.result_section()
        current.name = result.name
        current.description = result.description
        self._refresh_sections(current.id)

    def _remove_section(self) -> None:
        current = self._current_section()
        if current is None:
            return
        answer = QMessageBox.question(
            self,
            "删除分栏",
            f"删除分栏“{current.name}”后，里面的工具会回到“未分栏”，确定吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self.sections = [item for item in self.sections if item.id != current.id]
        self._refresh_sections()

    def _move_section(self, delta: int) -> None:
        current = self._current_section()
        if current is None:
            return
        index = self.sections.index(current)
        target = index + delta
        if target < 0 or target >= len(self.sections):
            return
        self.sections[index], self.sections[target] = self.sections[target], self.sections[index]
        self._refresh_sections(current.id)

    def result_category(self) -> Category:
        category = self.category or Category(id=uuid.uuid4().hex[:10], name="")
        category.name = self.name_edit.text().strip() or "未命名分类"
        category.description = self.desc_edit.text().strip()
        category.icon = self.icon_picker.value() or "grid"
        category.color = self.color_picker.value() or "blue"
        category.sections = [
            Section(id=item.id, name=item.name, description=item.description)
            for item in self.sections
        ]
        return category

    def accept(self) -> None:  # noqa: D401
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, "还差一个名称", "请给分类起个名字，侧栏里才能一眼找到它。")
            self.name_edit.setFocus()
            return
        super().accept()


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
        self._was_focused = False
        self.set_current(current)

    def refresh_theme(self) -> None:
        """Repolish in place without refurbishing checked buttons or losing focus."""
        for button in self._buttons:
            style = button.style()
            style.unpolish(button)
            style.polish(button)
            button.update()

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



def __getattr__(name: str):
    """惰性兼容旧导入：from ui.widgets import AppSettingsDialog/AboutDialog。"""
    if name in {"AppSettingsDialog", "AboutDialog"}:
        from .settings_dialogs import AppSettingsDialog, AboutDialog

        return {"AppSettingsDialog": AppSettingsDialog, "AboutDialog": AboutDialog}[name]
    raise AttributeError(name)
