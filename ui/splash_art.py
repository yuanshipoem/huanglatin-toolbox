"""启动页视觉：一张纸上的工作台开幕卡。

现代艺术馆语言：浅纸底、墨绿墨色、发丝线分隔、宋体大标题、克制留白。
四套主题各取一套纸面与墨色，不沿用 CRT 像素风；这一层只负责“画一帧”，
动画时序在 splash.py。
"""

from __future__ import annotations

import math
import sys

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontInfo,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)

from .theme import Theme
from core.models import APP_VERSION

# 卡片内容尺寸（不含四周投影留白）
W = 560
H = 340
RADIUS = 20

# 标题用宋体；正文用界面无衬线体，避免正文笔画过细。
# 只设一个真实存在的家族：setFamilies 多候选栈在首帧会让 DirectWrite
# 逐个试缺失家族，实测首帧能拖慢到 1.3 秒。
_SANS_FAMILY = ""
_SERIF_FAMILY = ""


def _available(name: str) -> bool:
    return QFontInfo(QFont(name)).family() == name


def _families() -> tuple[str, str]:
    global _SANS_FAMILY, _SERIF_FAMILY
    if _SANS_FAMILY:
        return _SANS_FAMILY, _SERIF_FAMILY
    if sys.platform.startswith("win"):
        sans = "Microsoft YaHei" if _available("Microsoft YaHei") else "Segoe UI"
        # 宋体优先 Noto Serif SC（纸面标题更细），退回系统宋体
        if _available("Noto Serif SC"):
            serif = "Noto Serif SC"
        elif _available("SimSun"):
            serif = "SimSun"
        else:
            serif = sans
    elif sys.platform == "darwin":
        sans = "PingFang SC" if _available("PingFang SC") else "Helvetica Neue"
        serif = "Songti SC" if _available("Songti SC") else "Times New Roman"
    else:
        sans = "Noto Sans CJK SC" if _available("Noto Sans CJK SC") else "DejaVu Sans"
        serif = "Noto Serif CJK SC" if _available("Noto Serif CJK SC") else sans
    _SANS_FAMILY, _SERIF_FAMILY = sans, serif
    return sans, serif

_THEME_PAPER = {
    "light": {
        "bg_top": "#FBF8F1", "bg_bottom": "#F3EEE2", "plate": "#FFFDF8",
        "ink": "#1E322B", "sub": "#686B60", "rule": "#D8D0BE",
        "accent": "#2F5D4E", "glow": "#5C8A78", "shadow": "#000000",
    },
    "cream": {
        "bg_top": "#FDF9EE", "bg_bottom": "#F6ECD9", "plate": "#FFFDF6",
        "ink": "#24362D", "sub": "#6A5F48", "rule": "#E2D6BA",
        "accent": "#B9781D", "glow": "#D99A3E", "shadow": "#1C1308",
    },
    "dark": {
        "bg_top": "#232925", "bg_bottom": "#181D1A", "plate": "#2A312C",
        "ink": "#F1EADB", "sub": "#A6A99C", "rule": "#3B443D",
        "accent": "#C9A66B", "glow": "#E0BE86", "shadow": "#000000",
    },
    "retro": {
        "bg_top": "#303D31", "bg_bottom": "#263026", "plate": "#3A473B",
        "ink": "#F5EFD8", "sub": "#C2CFAD", "rule": "#4D5A49",
        "accent": "#F0AE45", "glow": "#F0C477", "shadow": "#000000",
    },
}


def _colors() -> dict:
    return _THEME_PAPER.get(Theme.mode(), _THEME_PAPER["light"])


def _font(size: float, weight: QFont.Weight = QFont.Weight.Normal,
          serif: bool = False, spacing: float = 0.0) -> QFont:
    sans, serif_family = _families()
    font = QFont()
    font.setFamily(serif_family if serif else sans)
    font.setPixelSize(round(size))
    font.setWeight(weight)
    if spacing:
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
    return font


def _alpha(color: str | QColor, alpha: int) -> QColor:
    c = QColor(color)
    c.setAlpha(max(0, min(255, alpha)))
    return c


def _text(p: QPainter, rect: QRectF, align: Qt.AlignmentFlag,
          text: str, font: QFont, color: str | QColor,
          opacity: float = 1.0) -> None:
    p.save()
    p.setFont(font)
    p.setPen(QColor(color))
    p.setOpacity(opacity)
    p.drawText(rect, align | Qt.AlignVCenter, text)
    p.restore()


def _draw_card(p: QPainter) -> None:
    c = _colors()
    path = QPainterPath()
    path.addRoundedRect(QRectF(0.5, 0.5, W - 1, H - 1), RADIUS, RADIUS)

    grad = QLinearGradient(0, 0, 0, H)
    grad.setColorAt(0.0, QColor(c["bg_top"]))
    grad.setColorAt(1.0, QColor(c["bg_bottom"]))
    p.fillPath(path, grad)

    # 外框：一道克制的纸边
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(c["rule"]), 1.0))
    p.drawRoundedRect(QRectF(0.5, 0.5, W - 1, H - 1), RADIUS, RADIUS)

    # 内框：装裱线，离纸边 10px
    p.setPen(QPen(_alpha(c["rule"], 150), 1.0))
    p.drawRoundedRect(QRectF(10.5, 10.5, W - 21, H - 21),
                      RADIUS - 9, RADIUS - 9)
    p.setPen(Qt.NoPen)


def _draw_header(p: QPainter) -> None:
    c = _colors()

    f_eyebrow = _font(9, QFont.Weight.Medium, spacing=1.8)
    _text(p, QRectF(46, 31, 300, 18), Qt.AlignLeft,
          "TOOLS & RESEARCH", f_eyebrow, c["sub"])
    _text(p, QRectF(W - 200, 31, 154, 18), Qt.AlignRight,
          f"v{APP_VERSION} · 本地工作台", _font(9, spacing=0.4), c["sub"])

    p.setPen(QPen(_alpha(c["rule"], 175), 1.0))
    p.drawLine(46, 58, W - 46, 58)
    p.setPen(Qt.NoPen)


def _draw_plate(p: QPainter, logo: QPixmap | None) -> None:
    c = _colors()
    plate = QRectF(46, 95, 130, 130)

    # 展签底板：一点投影 + 纸面 + 细线
    p.setPen(Qt.NoPen)
    p.setBrush(_alpha(c["shadow"], 24 if not Theme.dark else 90))
    p.drawRoundedRect(plate.translated(0, 4), 17, 17)
    p.setBrush(QColor(c["plate"]))
    p.setPen(QPen(_alpha(c["rule"], 220), 1.0))
    p.drawRoundedRect(plate, 17, 17)
    p.setPen(Qt.NoPen)

    inner = QRectF(plate.left() + 6.5, plate.top() + 6.5,
                   plate.width() - 13, plate.height() - 13)
    if logo is not None and not logo.isNull():
        p.save()
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        size = 100.0
        target = QRectF(inner.center().x() - size / 2,
                        inner.center().y() - size / 2, size, size)
        p.drawPixmap(target, logo, QRectF(0, 0, logo.width(), logo.height()))
        p.restore()
    else:
        f = _font(40, QFont.Weight.Medium, serif=True)
        _text(p, inner, Qt.AlignCenter, "黄", f, c["accent"])
        p.setRenderHint(QPainter.SmoothPixmapTransform, False)


def _draw_copy(p: QPainter, prog: float, t: float, booted: bool, stage: str = "") -> None:
    c = _colors()

    # 竖细线，把展签和文字分成两栏
    p.setPen(QPen(_alpha(c["rule"], 150), 1.0))
    p.drawLine(204, 102, 204, 228)
    p.setPen(Qt.NoPen)

    x = 230
    width = W - x - 46

    eyebrow = _font(9, QFont.Weight.Medium, spacing=2.0)
    _text(p, QRectF(x, 104, width, 16), Qt.AlignLeft,
          "PERSONAL WORKBENCH", eyebrow, c["accent"], 0.95)

    title = _font(34, QFont.Weight.Medium, serif=True, spacing=0.4)
    _text(p, QRectF(x, 122, width, 50), Qt.AlignLeft,
          "黄拉丁工具箱", title, c["ink"])

    # 标题下短横线：进度推进时长一点，作为克制的动效
    line_w = 34 + 16 * max(0.0, min(1.0, prog))
    p.setPen(QPen(_alpha(c["accent"], 230), 1.6))
    p.drawLine(x, 183, x + line_w, 183)
    p.setPen(Qt.NoPen)

    subtitle = _font(13)
    _text(p, QRectF(x, 192, width, 22), Qt.AlignLeft,
          "把常用工具，收进一间纸上的书房。", subtitle, c["sub"], 0.96)

    # 状态行：呼吸圆点 + 诚实的状态文案
    dot_y = 241.0
    breathe = 0.5 + 0.5 * math.sin(t * 2.6)
    if booted:
        halo_a, dot_a, label = 40, 255, "已就绪 · 正在进入工具箱"
    else:
        halo_a, dot_a, label = int(26 + 34 * breathe), int(180 + 70 * breathe), stage or "正在整理工作台"
    p.setPen(Qt.NoPen)
    p.setBrush(_alpha(c["glow"], halo_a))
    p.drawEllipse(QRectF(x - 2, dot_y - 5, 10, 10))
    p.setBrush(_alpha(c["accent"], dot_a))
    p.drawEllipse(QRectF(x + 1, dot_y - 2, 4, 4))
    _text(p, QRectF(x + 14, dot_y - 9, width - 14, 18), Qt.AlignLeft,
          label, _font(11, QFont.Weight.Medium), c["ink"], 0.86)


def _draw_footer(p: QPainter, prog: float, t: float, booted: bool) -> None:
    c = _colors()
    pct = int(round(max(0.0, min(1.0, prog)) * 100))

    p.setPen(QPen(_alpha(c["rule"], 175), 1.0))
    p.drawLine(46, 270, W - 46, 270)
    p.setPen(Qt.NoPen)

    track_x, track_w = 46.0, W - 92.0
    track_y = 291.0
    p.setBrush(_alpha(c["rule"], 210))
    p.drawRoundedRect(QRectF(track_x, track_y, track_w, 2.0), 1.0, 1.0)

    fill = max(0.0, min(1.0, prog)) * track_w
    if fill > 0.5:
        p.setBrush(QColor(c["accent"]))
        p.drawRoundedRect(QRectF(track_x, track_y, fill, 2.0), 1.0, 1.0)

    head_x = track_x + fill
    p.setBrush(_alpha(c["glow"], 46 if booted else 40 + int(26 * (0.5 + 0.5 * math.sin(t * 2.6)))))
    p.drawEllipse(QRectF(head_x - 6, track_y - 5.5, 12, 12))
    p.setBrush(QColor(c["accent"]))
    p.drawEllipse(QRectF(head_x - 3, track_y - 2.5, 6, 6))

    _text(p, QRectF(46, 301, track_w - 80, 20), Qt.AlignLeft,
          "本地运行 · 数据只留在这台电脑", _font(10), c["sub"])
    pct_color = c["accent"] if booted and pct >= 100 else c["sub"]
    _text(p, QRectF(W - 46 - 80, 301, 80, 20), Qt.AlignRight,
          f"{pct}%", _font(10, QFont.Weight.Medium, spacing=0.4), pct_color)


def draw_splash(
    p: QPainter,
    logo: QPixmap | None,
    prog: float,
    t: float,
    booted: bool,
    stage: str = "",
) -> None:
    """画一帧启动页。坐标以卡片左上角 (0,0) 为原点，调用方负责 translate。"""
    p.save()
    p.setRenderHints(
        QPainter.Antialiasing | QPainter.TextAntialiasing
        | QPainter.SmoothPixmapTransform
    )
    _draw_card(p)
    _draw_header(p)
    _draw_plate(p, logo)
    _draw_copy(p, prog, t, booted, stage)
    _draw_footer(p, prog, t, booted)
    p.restore()
