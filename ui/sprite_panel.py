"""屏幕小精灵面板：像素游戏风格的养成手账。

上半部是精灵立绘屏与状态栏，下半部分页展示默契/互动/配饰、纪念册与成就。
"""

from __future__ import annotations

import math
import time
from typing import Any, Dict, Optional

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.sprite_rules import ACCESSORIES, INTERACTION_LABELS

from . import sprite_art
from .theme import Theme

_INTERACTION_GLYPHS = {
    "pet": "♥",
    "play": "✦",
    "feed": "●",
    "nap": "zZ",
    "wake": "☀",
    "pose": "★",
    "highfive": "✧",
    "eraser": "◻",
    "read": "▤",
}


def _pixel_path(rect: QRectF, cut: float) -> QPainterPath:
    """切角矩形路径：用 8 个折点模拟像素边框，近看是阶梯，远看像卡带 UI。"""
    x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
    path = QPainterPath()
    path.moveTo(x + cut, y)
    path.lineTo(x + w - cut, y)
    path.lineTo(x + w, y + cut)
    path.lineTo(x + w, y + h - cut)
    path.lineTo(x + w - cut, y + h)
    path.lineTo(x + cut, y + h)
    path.lineTo(x, y + h - cut)
    path.lineTo(x, y + cut)
    path.closeSubpath()
    return path


def _palette(dark: bool) -> Dict[str, str]:
    """两套配色都带一点旧掌机卡带的暖黄纸感，而不是冷冰冰的现代卡片。"""
    if dark:
        return {
            "bg": "#211B14",
            "card": "#342B1F",
            "card_alt": "#2B241A",
            "tile": "#443828",
            "list_bg": "#2B241A",
            "list_alt": "#332A1E",
            "list_line": "#574832",
            "line": "#DDC79B",
            "text": "#F8ECD4",
            "muted": "#BDA987",
            "accent": "#F0BD4D",
            "accent_soft": "#5B4624",
            "orange": "#EF7A55",
            "orange_hover": "#F58A67",
            "button": "#4A3C2A",
            "button_hover": "#5E4D35",
            "disabled_bg": "#3A3226",
            "disabled_line": "#75664D",
            "track": "#19130E",
            "highlight": "#FFFFFF",
            "pet": "#D98D9B",
            "play": "#E7C15B",
            "feed": "#98B979",
            "nap": "#83A8CC",
            "wake": "#E4AE74",
            "pose": "#BEA4D8",
            "screen_sky": "#2B424B",
            "screen_cloud": "#D8E6E0",
            "screen_sun": "#D9B45A",
            "screen_hill": "#3D5849",
            "screen_ground": "#594A35",
            "screen_ground_dark": "#453928",
            "screen_platform": "#5D7747",
            "screen_platform_dark": "#374C2D",
            "screen_platform_light": "#89A869",
            "shadow": "#000000",
        }
    return {
        "bg": "#E9D6B0",
        "card": "#FFF9E8",
        "card_alt": "#F1E1BE",
        "tile": "#F6E5BE",
        "list_bg": "#FFFDF4",
        "list_alt": "#FAF0DA",
        "list_line": "#DCCBA6",
        "line": "#33291D",
        "text": "#30261A",
        "muted": "#7E6B52",
        "accent": "#F1BF4D",
        "accent_soft": "#F7DD9E",
        "orange": "#DD5E3B",
        "orange_hover": "#EA704B",
        "button": "#F6E7C1",
        "button_hover": "#FFF3D4",
        "disabled_bg": "#E3D5B8",
        "disabled_line": "#B9A884",
        "track": "#D6C39E",
        "highlight": "#FFFFFF",
        "pet": "#F3B5AE",
        "play": "#F3D472",
        "feed": "#B9D898",
        "nap": "#A8C4E2",
        "wake": "#F0BF88",
        "pose": "#D4BDED",
        "screen_sky": "#A9D7DD",
        "screen_cloud": "#F8FCF6",
        "screen_sun": "#F2CD70",
        "screen_hill": "#7FAE78",
        "screen_ground": "#D5B37B",
        "screen_ground_dark": "#BE9861",
        "screen_platform": "#88B361",
        "screen_platform_dark": "#5F8445",
        "screen_platform_light": "#B5D386",
        "shadow": "#3A2C1B",
    }


class PixelFrame(QFrame):
    """手绘切角卡片：边框、阴影和顶部高光全部自己画，不依赖 QSS 的圆角。"""

    def __init__(self, colors: Dict[str, str], tone: str = "card", shadow: bool = True, parent=None):
        super().__init__(parent)
        self._colors = colors
        self._tone = tone
        self._shadow = shadow
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt naming
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, False)
        width = float(self.width())
        height = float(self.height())
        if self._tone == "tile":
            body = _pixel_path(QRectF(1.5, 1.5, width - 3.5, height - 3.5), 4.0)
            shadow_path = None
            fill = self._colors["tile"]
            border_width = 2.0
        else:
            body = _pixel_path(QRectF(1.5, 1.5, width - 5.0, height - 5.0), 6.0)
            shadow_path = _pixel_path(QRectF(4.5, 4.5, width - 5.0, height - 5.0), 6.0)
            fill = self._colors["card"]
            border_width = 3.0
        if self._shadow and shadow_path is not None:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(self._colors["shadow"]))
            painter.setOpacity(0.28)
            painter.drawPath(shadow_path)
            painter.setOpacity(1.0)
        painter.setPen(
            QPen(
                QColor(self._colors["line"]),
                border_width,
                Qt.SolidLine,
                Qt.SquareCap,
                Qt.MiterJoin,
            )
        )
        painter.setBrush(QColor(fill))
        painter.drawPath(body)
        if self._tone != "tile":
            bounds = body.boundingRect()
            highlight = QColor(self._colors["highlight"])
            highlight.setAlpha(95)
            painter.setPen(QPen(highlight, 1.0))
            painter.drawLine(
                QPointF(bounds.left() + 11.0, bounds.top() + 4.5),
                QPointF(bounds.right() - 11.0, bounds.top() + 4.5),
            )
        painter.end()


class PixelBar(QProgressBar):
    """分段式像素进度条：深色描边、亮色填充、顶部一字高光。"""

    def __init__(
        self,
        colors: Dict[str, str],
        fill: str,
        *,
        height: int = 14,
        parent=None,
    ):
        super().__init__(parent)
        self._colors = colors
        self._fill = fill
        self.setRange(0, 1000)
        self.setTextVisible(False)
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt naming
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, False)
        width = float(self.width())
        height = float(self.height())
        outer = _pixel_path(QRectF(1.0, 1.0, width - 2.0, height - 2.0), 3.0)
        painter.setPen(QPen(QColor(self._colors["line"]), 2.0, Qt.SolidLine, Qt.SquareCap, Qt.MiterJoin))
        painter.setBrush(QColor(self._colors["track"]))
        painter.drawPath(outer)
        inner = QRectF(3.5, 3.5, width - 7.0, height - 7.0)
        if inner.width() <= 0 or inner.height() <= 0:
            painter.end()
            return
        painter.save()
        painter.setClipPath(_pixel_path(inner, 2.0))
        span = float(self.maximum() - self.minimum()) or 1.0
        ratio = max(0.0, min(1.0, (self.value() - self.minimum()) / span))
        fill_rect = QRectF(inner.x(), inner.y(), inner.width() * ratio, inner.height())
        if fill_rect.width() > 0:
            color = QColor(self._fill)
            painter.fillRect(fill_rect, color)
            if inner.height() >= 5:
                highlight = color.lighter(125)
                painter.fillRect(
                    QRectF(fill_rect.x(), fill_rect.y(), fill_rect.width(), max(2.0, inner.height() * 0.28)),
                    highlight,
                )
        tick = QColor(self._colors["line"])
        tick.setAlpha(65)
        painter.setPen(QPen(tick, 1.0))
        for fraction in (0.25, 0.5, 0.75):
            x = inner.x() + inner.width() * fraction
            painter.drawLine(QPointF(x, inner.top()), QPointF(x, inner.bottom()))
        painter.restore()
        painter.end()


class SpritePortrait(QWidget):
    """立绘小屏：像素草地舞台 + 会眨眼/摇晃/被逗时跳一下的本体。"""

    def __init__(self, colors: Dict[str, str], parent=None):
        super().__init__(parent)
        self._colors = colors
        self._level = 1
        self._accessory = ""
        self._napping = False
        self._started = time.monotonic()
        self._react_at = -10.0
        self.setFixedSize(132, 132)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._timer = QTimer(self)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self.update)
        self._timer.start()

    def set_state(self, level: int, accessory: str, *, napping: bool = False) -> None:
        self._level = max(1, min(6, int(level or 1)))
        self._accessory = str(accessory or "")
        self._napping = bool(napping)
        self.update()

    def react(self, action: str = "") -> None:
        self._react_at = time.monotonic()
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt naming
        super().showEvent(event)
        self._timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt naming
        super().hideEvent(event)
        self._timer.stop()

    @staticmethod
    def _pixel_heart(painter: QPainter, x: float, y: float, cell: float, color: QColor) -> None:
        rows = ("01010", "11111", "01110", "00100")
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        for row, pattern in enumerate(rows):
            for col, bit in enumerate(pattern):
                if bit == "1":
                    painter.drawRect(QRectF(x + col * cell, y + row * cell, cell + 0.2, cell + 0.2))

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt naming
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, False)
        colors = self._colors
        width, height = float(self.width()), float(self.height())
        body = _pixel_path(QRectF(1.5, 1.5, width - 5.0, height - 5.0), 8.0)
        shadow = _pixel_path(QRectF(4.5, 4.5, width - 5.0, height - 5.0), 8.0)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(colors["shadow"]))
        painter.setOpacity(0.30)
        painter.drawPath(shadow)
        painter.setOpacity(1.0)
        painter.setPen(
            QPen(QColor(colors["line"]), 3.0, Qt.SolidLine, Qt.SquareCap, Qt.MiterJoin)
        )
        painter.setBrush(QColor(colors["screen_sky"]))
        painter.drawPath(body)

        inner = QRectF(4.5, 4.5, width - 13.0, height - 13.0)
        clip = _pixel_path(inner, 5.0)
        painter.save()
        painter.setClipPath(clip)
        now = time.monotonic()
        elapsed = now - self._started

        # 背景：天空、云、远山、草地与小舞台
        painter.fillRect(inner, QColor(colors["screen_sky"]))
        painter.fillRect(
            QRectF(inner.right() - 26.0, inner.top() + 12.0, 10.0, 10.0),
            QColor(colors["screen_sun"]),
        )
        cloud = QColor(colors["screen_cloud"])
        cloud.setAlpha(210)
        painter.fillRect(QRectF(inner.left() + 12.0, inner.top() + 20.0, 22.0, 6.0), cloud)
        painter.fillRect(QRectF(inner.left() + 18.0, inner.top() + 15.0, 10.0, 5.0), cloud)
        painter.fillRect(QRectF(inner.left() + 38.0, inner.top() + 50.0, 26.0, 6.0), cloud)
        horizon = inner.top() + inner.height() * 0.62
        hill = QColor(colors["screen_hill"])
        painter.fillRect(QRectF(inner.left(), horizon - 8.0, inner.width(), 9.0), hill)
        painter.fillRect(QRectF(inner.left() + 14.0, horizon - 16.0, 34.0, 9.0), hill)
        painter.fillRect(QRectF(inner.right() - 52.0, horizon - 13.0, 38.0, 8.0), hill)
        ground = QColor(colors["screen_ground"])
        painter.fillRect(QRectF(inner.left(), horizon, inner.width(), inner.bottom() - horizon), ground)
        ground_dark = QColor(colors["screen_ground_dark"])
        painter.fillRect(QRectF(inner.left(), horizon + 9.0, inner.width(), 2.0), ground_dark)
        for dx in (10, 28, 47, 70, 93):
            painter.fillRect(QRectF(inner.left() + dx, horizon + 18.0, 3.0, 2.0), ground_dark)
        center_x = inner.center().x()
        base_y = inner.bottom() - 9.0
        painter.fillRect(
            QRectF(center_x - inner.width() * 0.30, base_y - 3.0, inner.width() * 0.60, 6.0),
            QColor(colors["screen_platform_dark"]),
        )
        painter.fillRect(
            QRectF(center_x - inner.width() * 0.38, base_y - 9.0, inner.width() * 0.76, 6.0),
            QColor(colors["screen_platform"]),
        )
        painter.fillRect(
            QRectF(center_x - inner.width() * 0.24, base_y - 13.0, inner.width() * 0.48, 5.0),
            QColor(colors["screen_platform_light"]),
        )

        # 本体与简单待机动画
        unit = min((inner.width() - 10.0) / 20.0, (inner.height() - 12.0) / 22.0)
        ox = center_x - 10.0 * unit
        jump = 0.0
        reaction = now - self._react_at
        if 0.0 <= reaction < 0.62:
            jump = -5.0 * math.sin(math.pi * reaction / 0.62)
        oy = inner.bottom() - 10.0 - 17.6 * unit + jump
        painter.fillRect(
            QRectF(center_x - 22.0, base_y - 12.0, 44.0, 4.0),
            QColor(colors["shadow"]),
        )
        blink = self._napping or (elapsed % 4.8) < 0.14
        sway = 0 if self._napping else (1 if int(elapsed * 1.1) % 2 == 0 else -1)
        canvas = sprite_art._build_canvas(
            self._level,
            blink,
            sway=sway,
            flutter=int(elapsed * 2.2) % 2,
            halo_phase=int(elapsed * 3.0) % 3,
            glint=1 if (elapsed % 5.7) < 0.35 else 0,
            page=int(elapsed * 0.7) % 2,
            accessory=self._accessory,
        )
        sprite_art._render_canvas(painter, ox, oy, unit, canvas)

        # 被逗时的像素爱心
        if 0.0 <= reaction < 0.95:
            progress = min(1.0, reaction / 0.95)
            heart_colors = (
                colors["orange"],
                colors["accent"],
                colors["pet"],
            )
            for index, offset in enumerate((-18.0, 2.0, 20.0)):
                x = center_x + offset + (index - 1) * progress * 4.0
                y = oy - 8.0 - progress * 24.0 - index * 5.0
                self._pixel_heart(
                    painter,
                    x,
                    y,
                    1.8,
                    QColor(heart_colors[index % len(heart_colors)]),
                )
        painter.restore()

        # 等级徽章（压在屏幕左上角，像游戏里的属性牌）
        badge = QRectF(inner.left() + 6.0, inner.top() + 6.0, 42.0, 18.0)
        painter.setPen(QPen(QColor(colors["line"]), 1.5))
        painter.setBrush(QColor(42, 35, 26, 185))
        painter.drawRect(badge)
        font = QFont()
        font.setPixelSize(10)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor("#FFF3D6"))
        painter.drawText(badge, Qt.AlignCenter, f"Lv.{self._level}")

        # 最后一层：像素边框的描边和顶部高光
        painter.setBrush(Qt.NoBrush)
        painter.setPen(
            QPen(QColor(colors["line"]), 3.0, Qt.SolidLine, Qt.SquareCap, Qt.MiterJoin)
        )
        painter.drawPath(body)
        highlight = QColor(colors["highlight"])
        highlight.setAlpha(110)
        painter.setPen(QPen(highlight, 1.0))
        bounds = body.boundingRect()
        painter.drawLine(
            QPointF(bounds.left() + 11.0, bounds.top() + 4.5),
            QPointF(bounds.right() - 11.0, bounds.top() + 4.5),
        )
        painter.end()


class SpritePanel(QDialog):
    """双击小电脑里的精灵时打开：成长概览、互动按钮、纪念册与成就。"""

    def __init__(
        self,
        snapshot: Optional[Dict[str, Any]] = None,
        name: str = "小精灵",
        on_open_toolbox=None,
        on_reset=None,
        on_rename=None,
        on_interact=None,
        on_equip=None,
        on_focus=None,
        on_export_card=None,
        on_note=None,
        on_reply=None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("屏幕小精灵")
        self.setMinimumSize(620, 720)
        self.resize(660, 810)
        self.setModal(False)
        self._snapshot: Dict[str, Any] = dict(snapshot or {})
        self._name = str(name or "小精灵")
        self._on_open_toolbox = on_open_toolbox
        self._on_reset = on_reset
        self._on_rename = on_rename
        self._on_interact = on_interact
        self._on_equip = on_equip
        self._on_focus = on_focus
        self._on_export_card = on_export_card
        self._on_note = on_note
        self._on_reply = on_reply
        self._cooldown_until: Dict[str, float] = {}
        self._diary_entries: list[Dict[str, Any]] = []
        self._diary_entry: Optional[Dict[str, Any]] = None
        self._letter: Optional[Dict[str, Any]] = None
        self._today_letter_key = ""
        self._colors = _palette(bool(Theme.dark))
        self.setStyleSheet(self._stylesheet())
        self._build_ui()
        self.update_snapshot(self._snapshot, self._name)
        self._focus_timer = QTimer(self)
        self._focus_timer.setInterval(1000)
        self._focus_timer.timeout.connect(self._tick_focus)
        self._focus_timer.start()

    # ---------------------------------------------------------------- 外观
    def _stylesheet(self) -> str:
        c = self._colors
        return f"""
            QDialog {{ background: {c['bg']}; color: {c['text']};
                font-family: "Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", sans-serif;
                font-size: 13px; }}
            QLabel {{ color: {c['text']}; background: transparent; }}
            QLabel#title {{ font-size: 20px; font-weight: 800; }}
            QLabel#hint {{ color: {c['muted']}; font-size: 11px; }}
            QLabel#sectionTitle {{ font-size: 13px; font-weight: 700; }}
            QLabel#strong {{ font-size: 13px; font-weight: 700; }}
            QLabel#moodText {{ color: {c['orange']}; font-size: 13px; font-weight: 700; }}
            QLabel#goalText {{ font-size: 12px; font-weight: 600; }}
            QLabel#statTile {{ font-size: 11px; font-weight: 600; }}
            QLabel#achievementSummary {{ font-size: 12px; font-weight: 700; }}
            QLabel#focusTimer {{ font-size: 30px; font-weight: 800; color: {c['orange']}; }}
            QLabel#diaryTitle {{ font-size: 15px; font-weight: 700; }}
            QLabel#diaryBody {{ font-size: 13px; }}
            QLineEdit {{ background: {c['list_bg']}; border: 2px solid {c['line']};
                border-bottom: 4px solid {c['line']}; border-radius: 5px; color: {c['text']};
                padding: 4px 8px; selection-background-color: {c['accent']};
                selection-color: #2B2215; }}
            QLineEdit:focus {{ border-color: {c['orange']}; }}
            QPushButton {{ background: {c['button']}; border: 2px solid {c['line']};
                border-bottom: 4px solid {c['line']}; border-radius: 7px; color: {c['text']};
                padding: 6px 8px; font-size: 12px; font-weight: 600; }}
            QPushButton:hover {{ background: {c['button_hover']}; border-color: {c['orange']}; }}
            QPushButton:pressed {{ border-bottom-width: 2px; padding-top: 8px; padding-bottom: 4px; }}
            QPushButton:disabled {{ background: {c['disabled_bg']}; color: {c['muted']};
                border-color: {c['disabled_line']}; border-bottom-width: 2px; }}
            QPushButton#primary {{ background: {c['orange']}; color: #FFF5E2; }}
            QPushButton#primary:hover {{ background: {c['orange_hover']}; }}
            QPushButton#ghost {{ background: {c['button']}; }}
            QPushButton#miniGold {{ background: {c['accent']}; color: #2B2215;
                border-bottom-width: 3px; padding: 4px 10px; }}
            QPushButton#chosen {{ background: {c['accent']}; color: #2B2215; }}
            QPushButton[action="pet"] {{ background: {c['pet']}; color: #2B2215; }}
            QPushButton[action="play"] {{ background: {c['play']}; color: #2B2215; }}
            QPushButton[action="feed"] {{ background: {c['feed']}; color: #2B2215; }}
            QPushButton[action="nap"] {{ background: {c['nap']}; color: #2B2215; }}
            QPushButton[action="wake"] {{ background: {c['wake']}; color: #2B2215; }}
            QPushButton[action="pose"] {{ background: {c['pose']}; color: #2B2215; }}
            QPushButton[action="highfive"] {{ background: {c['wake']}; color: #2B2215; }}
            QPushButton[action="eraser"] {{ background: {c['nap']}; color: #2B2215; }}
            QPushButton[action="read"] {{ background: {c['feed']}; color: #2B2215; }}
            QPushButton[action="pet"]:disabled, QPushButton[action="play"]:disabled,
            QPushButton[action="feed"]:disabled, QPushButton[action="nap"]:disabled,
            QPushButton[action="wake"]:disabled, QPushButton[action="pose"]:disabled,
            QPushButton[action="highfive"]:disabled, QPushButton[action="eraser"]:disabled,
            QPushButton[action="read"]:disabled {{
                background: {c['disabled_bg']}; color: {c['muted']}; border-color: {c['disabled_line']}; }}
            QPushButton#smallAction {{ padding: 4px 8px; font-size: 11px; }}
            QTabWidget::pane {{ background: {c['card_alt']}; border: 3px solid {c['line']};
                border-radius: 10px; top: -2px; }}
            QTabBar::tab {{ background: {c['button']}; color: {c['muted']};
                border: 2px solid {c['line']}; border-bottom: none;
                border-top-left-radius: 8px; border-top-right-radius: 8px;
                padding: 7px 12px; margin-right: 4px; font-size: 13px; font-weight: 700;
                min-width: 78px; }}
            QTabBar::tab:selected {{ background: {c['accent']}; color: #2B2215; }}
            QTabBar::tab:hover:!selected {{ background: {c['button_hover']}; color: {c['text']}; }}
            QScrollArea {{ background: transparent; border: none; }}
            QScrollArea > QWidget > QWidget {{ background: transparent; }}
            QScrollBar:vertical {{ background: {c['card_alt']}; width: 12px; margin: 2px; }}
            QScrollBar::handle:vertical {{ background: {c['button']}; border: 2px solid {c['line']};
                border-radius: 4px; min-height: 24px; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
            QListWidget {{ background: {c['list_bg']}; border: 2px solid {c['line']};
                border-radius: 6px; color: {c['text']}; padding: 3px; outline: 0; }}
            QListWidget::item {{ padding: 6px 8px; border-bottom: 1px dashed {c['list_line']}; }}
            QListWidget::item:hover {{ background: {c['list_alt']}; }}
            QListWidget::item:selected {{ background: {c['accent_soft']}; color: {c['text']}; }}
        """

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt naming
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, False)
        color = QColor(self._colors["line"])
        color.setAlpha(18 if Theme.dark else 22)
        step = 26
        for row, y in enumerate(range(12, self.height(), step)):
            offset = 14 if row % 2 == 0 else 27
            for x in range(offset, self.width(), step):
                painter.fillRect(x, y, 2, 2, color)
        painter.end()

    def _section_title(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("sectionTitle")
        return label

    def _game_button(self, text: str, *, action: str = "", object_name: str = "") -> QPushButton:
        button = QPushButton(text)
        if action:
            button.setProperty("action", action)
        if object_name:
            button.setObjectName(object_name)
        button.setCursor(Qt.PointingHandCursor)
        button.setMinimumHeight(32)
        return button

    def _build_ui(self) -> None:
        c = self._colors
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        # 顶部状态卡：左边像素屏幕，右边昵称、经验条和三格状态栏
        header = PixelFrame(c, "card", shadow=True)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(15, 12, 19, 16)
        header_layout.setSpacing(12)
        self.portrait = SpritePortrait(c)
        header_layout.addWidget(self.portrait, 0, Qt.AlignVCenter)
        right = QVBoxLayout()
        right.setSpacing(4)
        self.title_label = QLabel()
        self.title_label.setObjectName("title")
        right.addWidget(self.title_label)
        self.subtitle_label = QLabel("只统计工具箱里 Word 文件的新增字数，不选文件夹、不上传。")
        self.subtitle_label.setObjectName("hint")
        self.subtitle_label.setWordWrap(True)
        right.addWidget(self.subtitle_label)

        name_row = QHBoxLayout()
        name_row.setSpacing(6)
        name_caption = QLabel("名字")
        name_caption.setObjectName("hint")
        name_row.addWidget(name_caption)
        self.name_edit = QLineEdit(self._name)
        self.name_edit.setMaxLength(16)
        self.name_edit.setPlaceholderText("小精灵")
        self.name_edit.setMinimumWidth(110)
        self.name_edit.returnPressed.connect(self._apply_name)
        name_row.addWidget(self.name_edit, 1)
        self.name_save_button = self._game_button("改名", object_name="miniGold")
        self.name_save_button.clicked.connect(self._apply_name)
        name_row.addWidget(self.name_save_button)
        right.addLayout(name_row)

        xp_row = QHBoxLayout()
        xp_row.setSpacing(6)
        xp_caption = QLabel("经验")
        xp_caption.setObjectName("hint")
        xp_row.addWidget(xp_caption)
        self.progress = PixelBar(c, fill=c["accent"])
        xp_row.addWidget(self.progress, 1)
        right.addLayout(xp_row)
        self.next_label = QLabel()
        self.next_label.setObjectName("hint")
        self.next_label.setWordWrap(True)
        right.addWidget(self.next_label)

        stats_row = QHBoxLayout()
        stats_row.setSpacing(7)
        self.words_label = QLabel()
        self.today_label = QLabel()
        self.time_label = QLabel()
        for label in (self.words_label, self.today_label, self.time_label):
            label.setObjectName("statTile")
            label.setAlignment(Qt.AlignCenter)
            label.setWordWrap(True)
            label.setMinimumHeight(40)
            tile = PixelFrame(c, "tile", shadow=False)
            tile_layout = QVBoxLayout(tile)
            tile_layout.setContentsMargins(10, 5, 12, 7)
            tile_layout.setSpacing(0)
            tile_layout.addWidget(label)
            stats_row.addWidget(tile, 1)
        right.addLayout(stats_row)
        header_layout.addLayout(right, 1)
        root.addWidget(header)

        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(False)
        self.tabs.tabBar().setExpanding(True)
        self.tabs.addTab(self._build_growth_tab(), "成长")
        self.tabs.addTab(self._build_focus_tab(), "专注")
        self.tabs.addTab(self._build_diary_tab(), "日记")
        self.tabs.addTab(self._build_memories_tab(), "纪念册")
        self.tabs.addTab(self._build_achievements_tab(), "成就")
        root.addWidget(self.tabs, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.open_button = self._game_button("打开工具箱", object_name="primary")
        self.open_button.clicked.connect(self._open_toolbox)
        self.export_button = self._game_button("导出成长卡", object_name="ghost")
        self.export_button.clicked.connect(self._export_growth)
        self.reset_button = self._game_button("重置成长", object_name="ghost")
        self.reset_button.clicked.connect(self._ask_reset)
        self.close_button = self._game_button("关闭", object_name="ghost")
        self.close_button.clicked.connect(self.close)
        buttons.addWidget(self.open_button)
        buttons.addWidget(self.export_button)
        buttons.addWidget(self.reset_button)
        buttons.addStretch(1)
        buttons.addWidget(self.close_button)
        root.addLayout(buttons)

    def _scroll_page(self, content: QWidget) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.setSpacing(0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        page_layout.addWidget(scroll)
        return page

    def _build_growth_tab(self) -> QWidget:
        c = self._colors
        content = QWidget()
        content.setObjectName("tabContent")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        # 默契与目标
        bond_card = PixelFrame(c, "card", shadow=True)
        bond_layout = QVBoxLayout(bond_card)
        bond_layout.setContentsMargins(15, 9, 19, 13)
        bond_layout.setSpacing(5)
        bond_layout.addWidget(self._section_title("◆ 默契与每日目标"))
        bond_row = QHBoxLayout()
        self.bond_label = QLabel()
        self.bond_label.setObjectName("strong")
        self.mood_label = QLabel()
        self.mood_label.setObjectName("moodText")
        self.mood_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        bond_row.addWidget(self.bond_label, 1)
        bond_row.addWidget(self.mood_label)
        bond_layout.addLayout(bond_row)
        self.bond_progress = PixelBar(c, fill=c["pet"])
        bond_layout.addWidget(self.bond_progress)
        self.goal_label = QLabel()
        self.goal_label.setObjectName("goalText")
        bond_layout.addWidget(self.goal_label)
        self.goal_progress = PixelBar(c, fill=c["feed"])
        bond_layout.addWidget(self.goal_progress)
        self.streak_label = QLabel()
        self.streak_label.setObjectName("hint")
        bond_layout.addWidget(self.streak_label)
        layout.addWidget(bond_card)

        # 互动按钮与配饰柜并排，像游戏里的指令区和背包格
        middle = QHBoxLayout()
        middle.setSpacing(10)

        interact_card = PixelFrame(c, "card", shadow=True)
        interact_layout = QVBoxLayout(interact_card)
        interact_layout.setContentsMargins(15, 9, 19, 13)
        interact_layout.setSpacing(6)
        self.interact_title = self._section_title("◆ 陪它玩")
        interact_layout.addWidget(self.interact_title)
        grid = QGridLayout()
        grid.setSpacing(6)
        self.interact_buttons: Dict[str, QPushButton] = {}
        actions = ("pet", "play", "feed", "highfive", "eraser", "read", "nap", "wake", "pose")
        for index, action in enumerate(actions):
            glyph = _INTERACTION_GLYPHS.get(action, "●")
            button = self._game_button(
                f"{glyph} {INTERACTION_LABELS.get(action, action)}",
                action=action,
            )
            button.setToolTip(str(INTERACTION_LABELS.get(action, action)))
            button.clicked.connect(lambda _=False, value=action: self._interact(value))
            grid.addWidget(button, index // 3, index % 3)
            self.interact_buttons[action] = button
        for column in range(3):
            grid.setColumnStretch(column, 1)
        interact_layout.addLayout(grid)
        self.interact_hint = QLabel("每天互动最多积累 20 点默契；喂墨果每天一次，还能额外长经验。每个动作都有短暂冷却，慢慢来。")
        self.interact_hint.setObjectName("hint")
        self.interact_hint.setWordWrap(True)
        interact_layout.addWidget(self.interact_hint)
        middle.addWidget(interact_card, 1)

        accessory_card = PixelFrame(c, "card", shadow=True)
        accessory_layout = QVBoxLayout(accessory_card)
        accessory_layout.setContentsMargins(15, 9, 19, 13)
        accessory_layout.setSpacing(6)
        accessory_layout.addWidget(self._section_title("◆ 配饰柜"))
        accessory_grid = QGridLayout()
        accessory_grid.setSpacing(6)
        self.accessory_buttons: Dict[str, QPushButton] = {}
        none_button = self._game_button("不戴")
        none_button.clicked.connect(lambda: self._equip(""))
        accessory_grid.addWidget(none_button, 0, 0)
        self.accessory_buttons[""] = none_button
        for index, item in enumerate(ACCESSORIES):
            button = self._game_button(str(item["name"]))
            button.setToolTip(str(item["desc"]))
            button.clicked.connect(lambda _=False, value=str(item["id"]): self._equip(value))
            accessory_grid.addWidget(button, (index + 1) // 2, (index + 1) % 2)
            self.accessory_buttons[str(item["id"])] = button
        accessory_grid.setColumnStretch(0, 1)
        accessory_grid.setColumnStretch(1, 1)
        accessory_layout.addLayout(accessory_grid)
        self.accessory_hint = QLabel()
        self.accessory_hint.setObjectName("hint")
        self.accessory_hint.setWordWrap(True)
        accessory_layout.addWidget(self.accessory_hint)
        accessory_layout.addStretch(1)
        middle.addWidget(accessory_card, 1)
        layout.addLayout(middle)

        # Word 文档列表
        docs_card = PixelFrame(c, "card", shadow=True)
        docs_layout = QVBoxLayout(docs_card)
        docs_layout.setContentsMargins(15, 9, 19, 13)
        docs_layout.setSpacing(5)
        self.section_label = self._section_title("◆ 工具箱里的 Word 文件")
        docs_layout.addWidget(self.section_label)
        self.doc_list = QListWidget()
        self.doc_list.setMinimumHeight(62)
        self.doc_list.setMaximumHeight(96)
        self.doc_list.setWordWrap(True)
        self.doc_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        docs_layout.addWidget(self.doc_list)
        self.note_label = QLabel()
        self.note_label.setObjectName("hint")
        self.note_label.setWordWrap(True)
        docs_layout.addWidget(self.note_label)
        layout.addWidget(docs_card)
        layout.addStretch(1)
        return self._scroll_page(content)

    def _build_focus_tab(self) -> QWidget:
        c = self._colors
        content = QWidget()
        content.setObjectName("tabContent")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)

        card = PixelFrame(c, "card", shadow=True)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(18, 14, 22, 18)
        card_layout.setSpacing(9)
        card_layout.addWidget(self._section_title("◆ 专注写作"))
        hint = QLabel("小精灵会安静地陪着你写完这一段时间。到点自动结算，得到一颗墨果。")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        card_layout.addWidget(hint)

        self.focus_timer_label = QLabel("00:00")
        self.focus_timer_label.setObjectName("focusTimer")
        self.focus_timer_label.setAlignment(Qt.AlignCenter)
        self.focus_timer_label.setMinimumHeight(46)
        card_layout.addWidget(self.focus_timer_label)
        self.focus_progress = PixelBar(c, fill=c["accent"])
        card_layout.addWidget(self.focus_progress)
        self.focus_status_label = QLabel("准备好就开始一段专注吧")
        self.focus_status_label.setObjectName("strong")
        self.focus_status_label.setAlignment(Qt.AlignCenter)
        card_layout.addWidget(self.focus_status_label)

        self.focus_idle_row = QWidget()
        idle_layout = QHBoxLayout(self.focus_idle_row)
        idle_layout.setContentsMargins(0, 2, 0, 0)
        idle_layout.setSpacing(8)
        caption = QLabel("开始一段专注")
        caption.setObjectName("hint")
        idle_layout.addWidget(caption)
        idle_layout.addStretch(1)
        self.focus_buttons: Dict[int, QPushButton] = {}
        for minutes in (25, 45, 60):
            button = self._game_button(f"{minutes} 分钟", object_name="miniGold")
            button.clicked.connect(
                lambda _=False, value=minutes: self._focus("start", value)
            )
            idle_layout.addWidget(button)
            self.focus_buttons[minutes] = button
        card_layout.addWidget(self.focus_idle_row)

        self.focus_active_row = QWidget()
        active_layout = QHBoxLayout(self.focus_active_row)
        active_layout.setContentsMargins(0, 2, 0, 0)
        active_layout.setSpacing(8)
        self.focus_toggle_button = self._game_button("暂停", object_name="primary")
        self.focus_toggle_button.clicked.connect(self._focus_toggle)
        self.focus_finish_button = self._game_button("提前完成", object_name="ghost")
        self.focus_finish_button.clicked.connect(lambda: self._focus("finish"))
        self.focus_cancel_button = self._game_button("放弃", object_name="ghost")
        self.focus_cancel_button.clicked.connect(lambda: self._focus("cancel"))
        active_layout.addWidget(self.focus_toggle_button)
        active_layout.addWidget(self.focus_finish_button)
        active_layout.addWidget(self.focus_cancel_button)
        active_layout.addStretch(1)
        card_layout.addWidget(self.focus_active_row)

        rule = QLabel("完成一段 25 分钟专注：专注经验 +55、默契 +10，并得到 1 颗墨果；提前结束只记录已专注的时间。")
        rule.setObjectName("hint")
        rule.setWordWrap(True)
        card_layout.addWidget(rule)
        layout.addWidget(card)

        summary_card = PixelFrame(c, "card", shadow=True)
        summary_layout = QVBoxLayout(summary_card)
        summary_layout.setContentsMargins(18, 12, 22, 16)
        summary_layout.setSpacing(6)
        summary_layout.addWidget(self._section_title("◆ 今天的专注"))
        self.focus_summary_label = QLabel("今天还没有专注记录")
        self.focus_summary_label.setObjectName("strong")
        self.focus_summary_label.setWordWrap(True)
        summary_layout.addWidget(self.focus_summary_label)
        self.focus_last_label = QLabel()
        self.focus_last_label.setObjectName("hint")
        self.focus_last_label.setWordWrap(True)
        summary_layout.addWidget(self.focus_last_label)
        layout.addWidget(summary_card)
        layout.addStretch(1)
        return self._scroll_page(content)

    def _build_diary_tab(self) -> QWidget:
        c = self._colors
        content = QWidget()
        content.setObjectName("tabContent")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)

        diary_card = PixelFrame(c, "card", shadow=True)
        diary_layout = QVBoxLayout(diary_card)
        diary_layout.setContentsMargins(16, 10, 20, 14)
        diary_layout.setSpacing(6)
        diary_layout.addWidget(self._section_title("◆ 小精灵日记"))
        self.diary_title = QLabel()
        self.diary_title.setObjectName("diaryTitle")
        self.diary_title.setWordWrap(True)
        diary_layout.addWidget(self.diary_title)
        self.diary_meta = QLabel()
        self.diary_meta.setObjectName("hint")
        self.diary_meta.setWordWrap(True)
        diary_layout.addWidget(self.diary_meta)
        self.diary_body = QLabel()
        self.diary_body.setObjectName("diaryBody")
        self.diary_body.setWordWrap(True)
        diary_layout.addWidget(self.diary_body)
        diary_actions = QHBoxLayout()
        diary_actions.addStretch(1)
        self.diary_export_button = self._game_button("导出这张明信片", object_name="ghost")
        self.diary_export_button.clicked.connect(self._export_selected_diary)
        diary_actions.addWidget(self.diary_export_button)
        diary_layout.addLayout(diary_actions)
        layout.addWidget(diary_card)

        note_card = PixelFrame(c, "card", shadow=True)
        note_layout = QVBoxLayout(note_card)
        note_layout.setContentsMargins(16, 10, 20, 14)
        note_layout.setSpacing(6)
        note_layout.addWidget(self._section_title("◆ 给它留句话"))
        note_hint = QLabel("写一句今天想对它说的话。明天它读到以后，会开心、害羞，或认真记下来。")
        note_hint.setObjectName("hint")
        note_hint.setWordWrap(True)
        note_layout.addWidget(note_hint)
        note_row = QHBoxLayout()
        note_row.setSpacing(8)
        self.note_input = QLineEdit()
        self.note_input.setMaxLength(120)
        self.note_input.setPlaceholderText("今天辛苦了，明天继续。")
        self.note_input.returnPressed.connect(self._send_note)
        note_row.addWidget(self.note_input, 1)
        self.note_button = self._game_button("留句话", object_name="miniGold")
        self.note_button.clicked.connect(self._send_note)
        note_row.addWidget(self.note_button)
        note_layout.addLayout(note_row)
        self.note_hint = QLabel("")
        self.note_hint.setObjectName("hint")
        self.note_hint.setWordWrap(True)
        note_layout.addWidget(self.note_hint)
        layout.addWidget(note_card)

        specials_card = PixelFrame(c, "card", shadow=True)
        specials_layout = QVBoxLayout(specials_card)
        specials_layout.setContentsMargins(16, 10, 20, 14)
        specials_layout.setSpacing(5)
        specials_layout.addWidget(self._section_title("◆ 今天的小事件与小任务"))
        self.event_title = QLabel()
        self.event_title.setObjectName("strong")
        specials_layout.addWidget(self.event_title)
        self.event_line = QLabel()
        self.event_line.setObjectName("hint")
        self.event_line.setWordWrap(True)
        specials_layout.addWidget(self.event_line)
        self.task_title = QLabel()
        self.task_title.setObjectName("strong")
        specials_layout.addWidget(self.task_title)
        self.task_line = QLabel()
        self.task_line.setObjectName("hint")
        self.task_line.setWordWrap(True)
        specials_layout.addWidget(self.task_line)
        layout.addWidget(specials_card)

        history_card = PixelFrame(c, "card", shadow=True)
        history_layout = QVBoxLayout(history_card)
        history_layout.setContentsMargins(16, 10, 20, 14)
        history_layout.setSpacing(6)
        history_layout.addWidget(self._section_title("◆ 最近的日子"))
        self.diary_list = QListWidget()
        self.diary_list.setMinimumHeight(80)
        self.diary_list.setMaximumHeight(140)
        self.diary_list.setWordWrap(True)
        self.diary_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.diary_list.currentRowChanged.connect(self._select_diary)
        history_layout.addWidget(self.diary_list)
        layout.addWidget(history_card)

        letter_card = PixelFrame(c, "card", shadow=True)
        letter_layout = QVBoxLayout(letter_card)
        letter_layout.setContentsMargins(16, 10, 20, 14)
        letter_layout.setSpacing(6)
        letter_layout.addWidget(self._section_title("◆ 每周来信"))
        self.letter_title = QLabel()
        self.letter_title.setObjectName("diaryTitle")
        self.letter_title.setWordWrap(True)
        letter_layout.addWidget(self.letter_title)
        self.letter_meta = QLabel()
        self.letter_meta.setObjectName("hint")
        self.letter_meta.setWordWrap(True)
        letter_layout.addWidget(self.letter_meta)
        self.letter_body = QLabel()
        self.letter_body.setObjectName("diaryBody")
        self.letter_body.setWordWrap(True)
        letter_layout.addWidget(self.letter_body)
        reply_row = QHBoxLayout()
        reply_row.setSpacing(8)
        self.reply_input = QLineEdit()
        self.reply_input.setMaxLength(160)
        self.reply_input.setPlaceholderText("回一句给它，下一封来信里会有回应…")
        self.reply_input.returnPressed.connect(self._send_reply)
        reply_row.addWidget(self.reply_input, 1)
        self.reply_button = self._game_button("回信", object_name="miniGold")
        self.reply_button.clicked.connect(self._send_reply)
        reply_row.addWidget(self.reply_button)
        letter_layout.addLayout(reply_row)
        self.reply_hint = QLabel("")
        self.reply_hint.setObjectName("hint")
        self.reply_hint.setWordWrap(True)
        letter_layout.addWidget(self.reply_hint)
        letter_actions = QHBoxLayout()
        letter_actions.addStretch(1)
        self.letter_export_button = self._game_button("导出这封来信", object_name="ghost")
        self.letter_export_button.clicked.connect(self._export_letter)
        letter_actions.addWidget(self.letter_export_button)
        letter_layout.addLayout(letter_actions)
        layout.addWidget(letter_card)
        layout.addStretch(1)
        return self._scroll_page(content)

    def _build_memories_tab(self) -> QWidget:
        c = self._colors
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(12, 12, 12, 12)
        page_layout.setSpacing(8)
        card = PixelFrame(c, "card", shadow=True)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(15, 12, 19, 16)
        card_layout.setSpacing(8)
        card_layout.addWidget(self._section_title("◆ 成长纪念册"))
        self.memory_summary = QLabel()
        self.memory_summary.setObjectName("hint")
        self.memory_summary.setWordWrap(True)
        card_layout.addWidget(self.memory_summary)
        self.memory_list = QListWidget()
        self.memory_list.setWordWrap(True)
        self.memory_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        card_layout.addWidget(self.memory_list, 1)
        page_layout.addWidget(card, 1)
        return page

    def _build_achievements_tab(self) -> QWidget:
        c = self._colors
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(12, 12, 12, 12)
        page_layout.setSpacing(8)
        card = PixelFrame(c, "card", shadow=True)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(15, 12, 19, 16)
        card_layout.setSpacing(8)
        card_layout.addWidget(self._section_title("◆ 成就徽章"))
        self.achievement_summary = QLabel()
        self.achievement_summary.setObjectName("achievementSummary")
        card_layout.addWidget(self.achievement_summary)
        self.achievement_list = QListWidget()
        self.achievement_list.setWordWrap(True)
        self.achievement_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        card_layout.addWidget(self.achievement_list, 1)
        page_layout.addWidget(card, 1)
        return page

    # ---------------------------------------------------------------- 行为
    def _apply_name(self) -> None:
        """面板里直接改名；回车或「改名」按钮都能提交，最多 16 个字。"""
        name = (self.name_edit.text() or "").strip()[:16] or self._name or "小精灵"
        if self.name_edit.text() != name:
            self.name_edit.blockSignals(True)
            self.name_edit.setText(name)
            self.name_edit.blockSignals(False)
        if name != self._name:
            self._name = name
            if callable(self._on_rename):
                self._on_rename(name)
        self.update_snapshot(self._snapshot, self._name)

    def _interact(self, action: str) -> None:
        self.portrait.react(action)
        if callable(self._on_interact):
            self._on_interact(action)

    def _equip(self, accessory_id: str) -> None:
        if callable(self._on_equip):
            self._on_equip(accessory_id)

    def _send_note(self) -> None:
        text = (self.note_input.text() or "").strip()
        if not text:
            self.note_hint.setText("先写一句想留给它的话吧。")
            return
        if callable(self._on_note):
            self._on_note(text)
        self.note_input.clear()
        self.note_hint.setText("已经留给它啦，明天它会认真读到这句话。")

    def _send_reply(self) -> None:
        text = (self.reply_input.text() or "").strip()
        if not text:
            self.reply_hint.setText("先写一句回信吧。")
            return
        if callable(self._on_reply):
            self._on_reply(text)
        self.reply_input.clear()
        self.reply_hint.setText("回信已经收好，下一封来信里会出现回应。")

    def update_snapshot(self, snapshot: Dict[str, Any], name: str = "") -> None:
        self._snapshot = dict(snapshot or {})
        if name:
            self._name = str(name)
        if self.name_edit.text().strip() != self._name and not self.name_edit.hasFocus():
            self.name_edit.setText(self._name)
        snap = self._snapshot
        stage = snap.get("stage") or {}
        level = int(stage.get("level", 1) or 1)
        stage_name = str(stage.get("stage_name") or "数码蛋")
        progress = float(stage.get("progress", 0.0) or 0.0)
        total_xp = int(snap.get("total_xp", 0) or 0)
        total_words = int(snap.get("docs_words", 0) or 0)
        today_words = int(snap.get("today_words", 0) or 0)
        today_minutes = int(snap.get("today_minutes", 0) or 0)
        napping = bool(snap.get("napping"))
        equipped = str(snap.get("equipped") or "")

        self.portrait.set_state(level, equipped, napping=napping)
        self.title_label.setText(f"{self._name} · Lv{level} {stage_name}")
        self.words_label.setText(f"Word 文档\n{snap.get('files', 0)} 份 · {total_words} 字")
        self.today_label.setText(f"今日新增\n+{today_words} 字")
        self.time_label.setText(f"今日陪伴\n{today_minutes} 分钟")
        self.progress.setValue(int(max(0.0, min(1.0, progress)) * 1000))
        if stage.get("is_max"):
            self.next_label.setText(f"总经验 {total_xp} · 已经长到最高阶段")
        else:
            nxt = int(stage.get("stage_next", 0) or 0)
            self.next_label.setText(
                f"总经验 {total_xp} · 下一阶段「{stage.get('stage_next_name', '')}」还差 {max(0, nxt - total_xp)}"
            )

        bond_level = snap.get("bond_level") or {}
        bond = int(snap.get("bond", 0) or 0)
        bond_progress = float(bond_level.get("progress", 0.0) or 0.0)
        self.bond_label.setText(
            f"默契 {bond}/500 · {bond_level.get('name', '初识')}（Lv{bond_level.get('level', 1)}）"
        )
        mood = int(snap.get("mood", 60) or 0)
        mood_label = str(snap.get("mood_label") or "平静")
        self.mood_label.setText(f"♥ 心情 {mood_label} · {mood}")
        self.bond_progress.setValue(int(max(0.0, min(1.0, bond_progress)) * 1000))

        goal = snap.get("goal") or {}
        if goal.get("enabled"):
            if goal.get("done"):
                goal_text = f"今日目标 {goal.get('goal', 0)} 字：已达成，默契 +10"
            else:
                goal_text = (
                    f"今日目标 {goal.get('words', 0)}/{goal.get('goal', 0)} 字，"
                    f"还差 {goal.get('remaining', 0)} 字"
                )
            goal_value = int(max(0.0, min(1.0, float(goal.get("progress", 0.0) or 0.0))) * 1000)
        else:
            goal_text = "每日目标：已关闭（可在设置里开启）"
            goal_value = 0
        self.goal_label.setText(goal_text)
        self.goal_progress.setValue(goal_value)

        streak = snap.get("streak") or {}
        streak_text = (
            f"连续写作 {int(streak.get('current', 0) or 0)} 天"
            f"（最长 {int(streak.get('best', 0) or 0)} 天）"
        )
        if streak.get("today_done"):
            streak_text += " · 今日已打卡"
        self.streak_label.setText(streak_text)

        cooldowns = snap.get("interaction_cooldowns") or {}
        now_mono = time.monotonic()
        self._cooldown_until = {
            action: now_mono + float(left)
            for action, left in cooldowns.items()
            if int(left or 0) > 0
        }
        self._refresh_interaction_buttons()
        self.interact_title.setText(
            f"◆ 陪它玩 · 今日已互动 {int(snap.get('today_interactions', 0) or 0)} 次"
        )

        accessories = snap.get("accessories") or []
        unlocked_count = sum(1 for item in accessories if item.get("unlocked"))
        for accessory_id, button in self.accessory_buttons.items():
            if accessory_id == "":
                button.setEnabled(True)
                button.setObjectName("chosen" if not equipped else "")
            else:
                item = next((entry for entry in accessories if entry.get("id") == accessory_id), None)
                unlocked = bool(item and item.get("unlocked"))
                button.setEnabled(unlocked)
                label = str(item.get("name")) if item else accessory_id
                button.setText(label + (" ✓" if equipped == accessory_id else ""))
                button.setObjectName("chosen" if equipped == accessory_id else "")
            button.style().unpolish(button)
            button.style().polish(button)
        if unlocked_count:
            self.accessory_hint.setText(
                f"已解锁 {unlocked_count}/{len(ACCESSORIES)} 件配饰；默契到「信赖」解锁叶芽帽，到「羁绊」解锁围巾和星星发卡。"
            )
        else:
            self.accessory_hint.setText("和它多互动、多默契：信赖解锁叶芽帽，羁绊解锁围巾和星星发卡。")

        self.doc_list.clear()
        docs = snap.get("documents") or []
        for doc in docs[:8]:
            words = int(doc.get("words", 0) or 0)
            gain = int(doc.get("gain_words", 0) or 0)
            suffix = f"（已新增 +{gain}）" if gain else ""
            self.doc_list.addItem(f"{doc.get('name', '未命名')} — {words} 字 {suffix}")
        if not docs:
            self.doc_list.addItem(
                "工具箱里还没有可统计的 Word 文件；导入 .docx/.docm/.dotx/.odt/.txt/.md 后会自动出现。"
            )
        skipped = snap.get("skipped") or {}
        missing = int(skipped.get("missing", 0) or 0)
        unsupported = int(skipped.get("unsupported", 0) or 0)
        unreadable = int(skipped.get("unreadable", 0) or 0)
        note = "只算新增/改写的字，删掉再写回来不会重复加分；旧版 .doc/.wps 暂不统计。"
        extra = []
        if unsupported:
            extra.append(f"跳过 {unsupported} 个旧版/暂不支持的文件")
        if unreadable:
            extra.append(f"{unreadable} 个文件读取失败")
        if missing:
            extra.append(f"{missing} 个路径已失效")
        if extra:
            note += " " + "，".join(extra) + "。"
        self.note_label.setText(note)

        memories = snap.get("memories") or []
        self.memory_list.clear()
        for item in memories[:50]:
            when = str(item.get("date") or "").replace("T", " ")[:16]
            kind = str(item.get("kind") or "")
            tag = {
                "goal": "目标",
                "achievement": "成就",
                "evolution": "成长",
                "feed": "投喂",
                "interaction": "陪伴",
                "word": "写作",
                "digest": "日记",
                "focus": "专注",
            }.get(kind, "回忆")
            title = str(item.get("title") or "小记")
            detail = str(item.get("detail") or "")
            entry = f"【{tag}】{title}"
            meta = "  ".join(part for part in (when, detail) if part)
            if meta:
                entry += f"\n{meta}"
            memory_item = QListWidgetItem(entry)
            self.memory_list.addItem(memory_item)
        if not memories:
            self.memory_list.addItem("还没有值得记住的瞬间；写下文字、升阶或达成目标后会留在这里。")
        self.memory_summary.setText(f"成长纪念册 · 最近 {len(memories)} 条（最多保留 50 条）")

        achievements = snap.get("achievements") or []
        unlocked = [item for item in achievements if item.get("unlocked")]
        self.achievement_list.clear()
        for item in achievements:
            is_unlocked = bool(item.get("unlocked"))
            mark = "★" if is_unlocked else "☆"
            when = str(item.get("at") or "").replace("T", " ")[:10]
            suffix = f"（{when}）" if when else ""
            achievement_item = QListWidgetItem(
                f"{mark} {item.get('title', '')} — {item.get('desc', '')}{suffix}"
            )
            color = QColor(self._colors["orange"] if is_unlocked else self._colors["muted"])
            achievement_item.setForeground(color)
            self.achievement_list.addItem(achievement_item)
        self.achievement_summary.setText(f"已解锁 {len(unlocked)}/{len(achievements)} 个成就")
        self._render_focus(snap.get("focus") or {})
        self._render_diary(snap.get("diary") or {})

    # ---------------------------------------------------------------- 专注
    def _focus_clicked(self, action: str, minutes: Optional[int] = None) -> None:
        if callable(self._on_focus):
            self._on_focus(action, minutes)

    def _focus(self, action: str, minutes: Optional[int] = None) -> None:
        self._focus_clicked(action, minutes)

    def _focus_toggle(self) -> None:
        focus = self._snapshot.get("focus") or {}
        self._focus("resume" if focus.get("paused") else "pause")

    def _focus_live(self) -> Optional[tuple[float, float, int, bool]]:
        focus = self._snapshot.get("focus") or {}
        if not focus.get("active"):
            return None
        try:
            remaining = float(focus.get("remaining_seconds", 0.0) or 0.0)
            elapsed = float(focus.get("elapsed_seconds", 0.0) or 0.0)
            planned = int(focus.get("planned_minutes", 25) or 25)
            started = float(focus.get("generated_at", time.time()) or time.time())
        except (TypeError, ValueError):
            return None
        paused = bool(focus.get("paused"))
        if not paused:
            delta = max(0.0, time.time() - started)
            remaining = max(0.0, remaining - delta)
            elapsed = min(float(planned * 60), elapsed + delta)
        return remaining, elapsed, planned, paused

    def _render_focus_clock(self) -> None:
        live = self._focus_live()
        if live is None:
            self.focus_timer_label.setText("00:00")
            self.focus_progress.setValue(0)
            return
        remaining, elapsed, planned, paused = live
        seconds = int(max(0.0, math.ceil(remaining - 0.001)))
        self.focus_timer_label.setText(f"{seconds // 60:02d}:{seconds % 60:02d}")
        self.focus_progress.setValue(
            int(max(0.0, min(1.0, elapsed / max(1.0, planned * 60.0))) * 1000)
        )
        if paused:
            self.focus_status_label.setText("已暂停 · 休息一下再继续")
        elif remaining <= 0.0:
            self.focus_status_label.setText("到点了 · 正在结算这份专注…")
        else:
            self.focus_status_label.setText(f"专注中 · 这一节 {planned} 分钟")

    def _refresh_interaction_buttons(self) -> None:
        """每秒刷新冷却倒计时，让按钮不用等下一次快照才恢复。"""
        snap = self._snapshot
        napping = bool(snap.get("napping"))
        feed_used = bool(snap.get("today_feed_used"))
        now_mono = time.monotonic()
        for action, button in self.interact_buttons.items():
            if action == "feed":
                button.setEnabled(not feed_used)
                glyph = _INTERACTION_GLYPHS["feed"]
                button.setText(
                    f"{glyph} 今日已喂" if feed_used else f"{glyph} {INTERACTION_LABELS['feed']}"
                )
                button.setToolTip(
                    "今天已经喂过墨果了，明天再来" if feed_used else str(INTERACTION_LABELS["feed"])
                )
            elif action == "nap":
                button.setEnabled(not napping)
            elif action == "wake":
                button.setEnabled(napping)
            else:
                remaining = self._cooldown_until.get(action, 0.0) - now_mono
                left = max(0, int(remaining + 0.999))
                glyph = _INTERACTION_GLYPHS.get(action, "●")
                label = str(INTERACTION_LABELS.get(action, action))
                button.setEnabled(left <= 0)
                button.setText(f"{glyph} {left}s" if left > 0 else f"{glyph} {label}")
                button.setToolTip(
                    f"{label}：再等 {left} 秒，让它缓一缓" if left > 0 else label
                )

    def _tick_focus(self) -> None:
        self._render_focus_clock()
        self._refresh_interaction_buttons()

    def _render_focus(self, focus: Dict[str, Any]) -> None:
        active = bool(focus.get("active"))
        self.focus_idle_row.setVisible(not active)
        self.focus_active_row.setVisible(active)
        self.focus_toggle_button.setText("继续" if focus.get("paused") else "暂停")
        self.focus_toggle_button.setEnabled(active)
        self.focus_finish_button.setEnabled(active)
        self.focus_cancel_button.setEnabled(active)
        if active:
            self._render_focus_clock()
        else:
            self.focus_timer_label.setText("00:00")
            self.focus_progress.setValue(0)
            self.focus_status_label.setText("准备好就开始一段专注吧")
        today_minutes = int(focus.get("today_minutes", 0) or 0)
        today_sessions = int(focus.get("today_sessions", 0) or 0)
        today_completed = int(focus.get("today_completed", 0) or 0)
        today_fruit = int(focus.get("today_fruit", 0) or 0)
        self.focus_summary_label.setText(
            f"今天专注 {today_minutes} 分钟 · 共 {today_sessions} 段"
            f"（完成 {today_completed} 段）· 墨果 +{today_fruit}"
        )
        last = focus.get("last_session") if isinstance(focus.get("last_session"), dict) else None
        if last:
            try:
                when = time.strftime("%m-%d %H:%M", time.localtime(float(last.get("ended_at", 0) or 0)))
            except (OverflowError, OSError, ValueError):
                when = ""
            result = "完成" if last.get("completed") else "提前结束"
            minutes = int(round(float(last.get("actual_seconds", 0) or 0) / 60.0))
            self.focus_last_label.setText(f"最近一次：{when} · {result} · {minutes} 分钟")
        else:
            self.focus_last_label.setText("还没有专注记录；完成或提前结束的专注会留在这里。")

    # ---------------------------------------------------------------- 日记
    def _named_diary_entry(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        """日记由核心模板生成，默认署名会写成「黄鼹鼠」；显示时换成当前自定义名。"""
        item = dict(entry)
        current = str(self._name or "").strip()
        if current and current != "黄鼹鼠":
            for key in ("title", "body", "stamp"):
                if key in item:
                    item[key] = str(item.get(key) or "").replace("黄鼹鼠", current)
            if str(item.get("sprite_name") or "") == "黄鼹鼠":
                item["sprite_name"] = current
        return item

    def _render_diary(self, diary: Dict[str, Any]) -> None:
        event = self._snapshot.get("daily_event")
        if isinstance(event, dict) and event:
            self.event_title.setText(f"今天的小事件 · {event.get('title', '小小发现')}")
            self.event_line.setText(str(event.get("line") or ""))
        else:
            self.event_title.setText("今天的小事件")
            self.event_line.setText("它今天安安静静地待在屏幕角落，等你来发现。")
        task = self._snapshot.get("daily_task")
        if isinstance(task, dict) and task:
            done = bool(task.get("done"))
            self.task_title.setText(
                f"{'✓' if done else '○'} 今日小任务 · {task.get('title', '')}"
            )
            if done:
                self.task_line.setText(
                    f"{task.get('done_line') or task.get('desc', '')}（已完成：经验 +20，心情 +4）"
                )
            else:
                self.task_line.setText(f"{task.get('desc', '')} · {task.get('line', '')}")
        else:
            self.task_title.setText("今日小任务")
            self.task_line.setText("写一点字、专注一会儿，或者翻开昨天的文档。")
        today_note = diary.get("today_note")
        if isinstance(today_note, dict) and str(today_note.get("text") or "").strip():
            self.note_hint.setText(f"今天已经留过：{str(today_note.get('text'))[:120]}")
        else:
            self.note_hint.setText("")
        entries = [
            self._named_diary_entry(item)
            for item in (diary.get("entries") or [])
            if isinstance(item, dict)
        ]
        self._diary_entries = entries
        selected_date = str(self._diary_entry.get("date") or "") if self._diary_entry else ""
        self.diary_list.blockSignals(True)
        self.diary_list.clear()
        for entry in entries:
            date = str(entry.get("date") or "")
            title = str(entry.get("title") or date or "小精灵日记")
            self.diary_list.addItem(f"{date}  {title}".strip())
        self.diary_list.blockSignals(False)
        index = 0
        for position, entry in enumerate(entries):
            if selected_date and str(entry.get("date") or "") == selected_date:
                index = position
                break
        if entries:
            self.diary_list.setCurrentRow(index)
            self._select_diary(index)
        else:
            self._diary_entry = None
            self.diary_title.setText("今天还没有日记")
            self.diary_meta.setText("")
            self.diary_body.setText(
                "写下一点文字、陪小精灵说说话，或者完成一段专注，这里就会留下今天的小记。"
            )
            self.diary_export_button.setEnabled(False)
        letters = [
            self._named_diary_entry(item)
            for item in (diary.get("letters") or [])
            if isinstance(item, dict)
        ]
        letter = letters[0] if letters else None
        self._letter = letter
        self._today_letter_key = str(letter.get("week_start") or "") if letter else ""
        if letter:
            self.letter_title.setText(str(letter.get("title") or "来自小精灵的每周来信"))
            self.letter_meta.setText(
                f"{letter.get('week_start', '')} ~ {letter.get('week_end', '')}"
                f" · 动笔 {int(letter.get('active_days', 0) or 0)} 天"
                f" · {int(letter.get('words', 0) or 0)} 字"
            )
            self.letter_body.setText(str(letter.get("body") or ""))
            self.letter_export_button.setEnabled(True)
            self.reply_input.setEnabled(True)
            self.reply_button.setEnabled(True)
            reply = letter.get("reply") if isinstance(letter.get("reply"), dict) else {}
            if reply:
                self.reply_hint.setText(f"你回过：{str(reply.get('text') or '')}")
            else:
                self.reply_hint.setText("回一句给它，下一封来信里会认真回应你。")
        else:
            self.letter_title.setText("第一封信还在路上")
            self.letter_meta.setText("")
            self.letter_body.setText("再写几天，小精灵就会把这一周的陪伴汇成一封短信收进日记里。")
            self.letter_export_button.setEnabled(False)
            self.reply_input.setEnabled(False)
            self.reply_button.setEnabled(False)
            self.reply_hint.setText("等第一封信到了再回它吧。")

    def _select_diary(self, row: int) -> None:
        entries = self._diary_entries
        if row < 0 or row >= len(entries):
            self._diary_entry = None
            return
        entry = entries[row]
        self._diary_entry = entry
        date = str(entry.get("date") or "")
        weekday = str(entry.get("weekday") or "")
        words = int(entry.get("words", 0) or 0)
        minutes = int(entry.get("minutes", 0) or 0)
        focus_minutes = int(entry.get("focus_minutes", 0) or 0)
        parts = [date, weekday]
        if words:
            parts.append(f"{words} 字")
        if minutes:
            parts.append(f"{minutes} 分钟")
        if focus_minutes:
            parts.append(f"专注 {focus_minutes} 分钟")
        self.diary_title.setText(str(entry.get("title") or "今天的小记"))
        self.diary_meta.setText(" · ".join(part for part in parts if part))
        self.diary_body.setText(str(entry.get("body") or ""))
        self.diary_export_button.setEnabled(True)

    def _export_growth(self) -> None:
        if callable(self._on_export_card):
            self._on_export_card("growth", None)

    def _export_selected_diary(self) -> None:
        if self._diary_entry and callable(self._on_export_card):
            self._on_export_card("postcard", dict(self._diary_entry))

    def _export_letter(self) -> None:
        if self._letter and callable(self._on_export_card):
            self._on_export_card("postcard", dict(self._letter))

    def _open_toolbox(self) -> None:
        if callable(self._on_open_toolbox):
            self._on_open_toolbox()
        self.close()

    def _ask_reset(self) -> None:
        if not callable(self._on_reset):
            return
        answer = QMessageBox.question(
            self,
            "重置成长",
            "确定要把小精灵的成长、默契和每日记录归零吗？\n已收藏的 Word 文件不会被删除，下一次扫描会重新建立基线。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self._on_reset()
        self.close()
