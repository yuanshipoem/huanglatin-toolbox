"""复古 CRT 小电脑与像素机器人：全部用 QPainter 现画，无位图资源。

三条纪律（来自 v3 设计）：
1. 外壳是"实体塑料"：平涂 + 1px 描边，不用模糊和渐变；
2. 机器人是像素精灵：16×16 网格、整数单元，禁半像素；
3. 屏幕内容整体不透明度受控，场景永远不许抢机器人。
"""

from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass
from datetime import datetime
from typing import Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)

from core.agents.models import AgentState, Provider

# ---------------------------------------------------------------- 结构比例

BASE_W = 132  # 外壳宽
BASE_H = 132  # 含提手的总高
PAD = 16  # 画布四周留给投影的余量

# 默认 110%：100% 时 3 列只剩 37px 格子，名牌会被挤掉；110% 起才装得下 4 个名字
DEFAULT_SCALE = 1.1

HANDLE_H = 12
FRAME_X = 10  # 屏框左/右内缩
FRAME_Y = 27  # 屏框上沿
FRAME_W = 112  # 4:3
FRAME_H = 84
CHIN_Y = FRAME_Y + FRAME_H  # 111
CHIN_H = BASE_H - CHIN_Y  # 21

GLASS_X = FRAME_X + 4
GLASS_Y = FRAME_Y + 4
GLASS_W = FRAME_W - 8
GLASS_H = FRAME_H - 8

CONTENT_PAD = 1
SCREEN = QRectF(
    GLASS_X + CONTENT_PAD,
    GLASS_Y + CONTENT_PAD,
    GLASS_W - CONTENT_PAD * 2,
    GLASS_H - CONTENT_PAD * 2,
)


def cell_gap(cols: int) -> float:
    """三列以上把间隙收到 2px，否则 100% 缩放下塞不进 32px 的机器人。"""
    return 2.0 if cols >= 3 else 4.0


def row_gap(rows: int, height: float) -> float:
    """多行且屏幕很矮时收紧行距，给每行脚下的名牌留出位置。"""
    return 2.0 if rows >= 2 and height < 64.0 else 4.0


def tape_height(scale: float) -> float:
    """名牌胶带高度：小缩放下也至少留 7px，不然 6px 的中文会被裁掉。"""
    return max(7.0, 9.0 * max(0.6, min(2.0, float(scale))))

BANNER_HOLD = 6.0  # 完成横幅停留时长

AMBER = "#FFB454"
PHOSPHOR = "#7FD1C1"
HOT = "#FF7A45"
DIM = "#8C8778"
SNOW = "#FF5F52"


@dataclass(frozen=True)
class Skin:
    """外壳材质。实体物件不跟系统主题改材质，只换"白天米白/夜里炭黑"两版。"""

    plastic: str
    edge: str
    bezel: str
    bezel_edge: str
    ink: str
    ink_dim: str
    glass: str
    screw: str

    @classmethod
    def of(cls, dark: bool) -> "Skin":
        if dark:
            return cls(
                plastic="#4A4338",
                edge="#241F18",
                bezel="#5C5444",
                bezel_edge="#332C21",
                ink="#F0E4C4",
                ink_dim="#B3A78D",
                glass="#0D0A06",
                screw="#3A3328",
            )
        return cls(
            plastic="#E9DCC2",
            edge="#C4B08C",
            bezel="#DCCBAA",
            bezel_edge="#BCA785",
            ink="#4A3B27",
            ink_dim="#8B7A5C",
            glass="#14110C",
            screw="#9C8865",
        )


# ---------------------------------------------------------------- 小工具


def _rect(p: QPainter, x: float, y: float, w: float, h: float, color: QColor) -> None:
    p.fillRect(QRectF(x, y, w, h), color)


def _alpha(hex_color: str, alpha: float) -> QColor:
    color = QColor(hex_color)
    color.setAlphaF(max(0.0, min(1.0, alpha)))
    return color


def _mix(a, b, t: float) -> QColor:
    """两个颜色按比例混一档：给像素画补中间调、手部亮色和脚底暗部用。"""
    ca, cb = QColor(a), QColor(b)
    t = max(0.0, min(1.0, float(t)))
    return QColor(
        round(ca.red() + (cb.red() - ca.red()) * t),
        round(ca.green() + (cb.green() - ca.green()) * t),
        round(ca.blue() + (cb.blue() - ca.blue()) * t),
        round(ca.alpha() + (cb.alpha() - ca.alpha()) * t),
    )


def device_pixmap(width: float, height: float, ratio: float) -> QPixmap:
    """按设备像素开一张透明位图，逻辑尺寸与请求值严格对齐。

    旧写法 `QPixmap(int(w * ratio), int(h * ratio))` 在 125% / 150% 这类缩放上
    会把 143.75 截成 143：位图比窗口窄半个设备像素，右/下沿留缝，内容还会被
    拉伸 0.5% —— 字发糊就是这么来的。这里向上取整、再把 DPR 回填成「像素/逻辑」，
    贴图时永远是整设备像素的 1:1，不重采样。
    """
    ratio = ratio if ratio > 0 else 1.0
    width = max(1.0, float(width))
    height = max(1.0, float(height))
    px = max(1, int(round(width * ratio)))
    py = max(1, int(round(height * ratio)))
    pixmap = QPixmap(px, py)
    pixmap.setDevicePixelRatio(px / width)
    pixmap.fill(Qt.transparent)
    return pixmap


def snap(value: float, ratio: float) -> float:
    """把逻辑坐标吸到设备像素栅格上。

    125% 下格线常落在半个设备像素，1px 描边和字沿会被摊成两个半透明像素：
    看着既糊又带彩。落位前吸一下，代价不到 0.5 逻辑像素。
    """
    if ratio <= 0:
        return value
    return round(value * ratio) / ratio


_FONTS: dict = {}
_METRICS: dict = {}


def _mono(size: float, bold: bool = True) -> QFont:
    """字体按 (种类, 尺寸) 缓存：每帧新建 QFont 会触发字体匹配，是绘制里最贵的一步。"""
    key = ("mono", round(size, 2), bold)
    font = _FONTS.get(key)
    if font is None:
        font = QFont()
        font.setFamilies(["Consolas", "Cascadia Mono", "DejaVu Sans Mono", "monospace"])
        font.setPixelSize(max(4, int(round(size))))
        font.setBold(bold)
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, max(0.2, size * 0.08))
        # 透明窗口上 ClearType 会出红蓝彩边，显像管上的字必须是纯灰度反走样
        font.setStyleStrategy(QFont.StyleStrategy.NoSubpixelAntialias | QFont.StyleStrategy.PreferAntialias)
        _FONTS[key] = font
    return font


def _cjk(size: float) -> QFont:
    key = ("cjk", round(size, 2))
    font = _FONTS.get(key)
    if font is None:
        font = QFont()
        font.setFamilies(["Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", "Segoe UI"])
        font.setPixelSize(max(6, int(round(size))))
        font.setWeight(QFont.Weight.DemiBold)
        font.setStyleStrategy(QFont.StyleStrategy.NoSubpixelAntialias | QFont.StyleStrategy.PreferAntialias)
        _FONTS[key] = font
    return font


def metrics_of(font: QFont) -> QFontMetricsF:
    key = (font.family(), font.pixelSize(), font.bold())
    metrics = _METRICS.get(key)
    if metrics is None:
        metrics = QFontMetricsF(font)
        _METRICS[key] = metrics
    return metrics


def elide(text: str, limit_cjk: int, limit_latin: int) -> str:
    """CJK 按字数、拉丁按字符数截断；混排按半宽折算。"""
    if not text:
        return ""
    used = 0.0
    out = []
    for ch in text:
        width = 1.0 if ord(ch) > 0x2E7F else 0.55
        cap = limit_cjk if ord(ch) > 0x2E7F else limit_latin
        if used + width > cap:
            out.append("…")
            break
        used += width
        out.append(ch)
    return "".join(out)


def fit_text(
    text: str, font: QFont, max_width: float, metrics: Optional[QFontMetricsF] = None
) -> str:
    """按实际字宽截断：胶带只有格子那么宽，靠字数猜一定会溢出。"""
    if not text:
        return ""
    metrics = metrics or metrics_of(font)
    if metrics.horizontalAdvance(text) <= max_width:
        return text
    ellipsis = "…"
    kept = ""
    for char in text:
        if metrics.horizontalAdvance(kept + char + ellipsis) > max_width:
            break
        kept += char
    return (kept + ellipsis) if kept else ""


# ---------------------------------------------------------------- 投影与噪点

_NOISE: Optional[QPixmap] = None


def _noise_tile() -> QPixmap:
    """48×48 的黑白噪点，只用来把 8bit 渐变的色阶打散成颗粒。"""
    global _NOISE
    if _NOISE is None:
        rnd = random.Random(20261213)
        size = 48
        image = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        for yy in range(size):
            for xx in range(size):
                tone = 255 if rnd.random() > 0.5 else 0
                image.setPixelColor(xx, yy, QColor(tone, tone, tone, rnd.randint(1, 11)))
        _NOISE = QPixmap.fromImage(image)
    return _NOISE


def draw_dither(p: QPainter, rect: QRectF, strength: float = 1.0) -> None:
    """在渐变面上撒一层极淡的颗粒。

    暗部渐变（显像管底、投影、光锥）在 8bit 下必然出现同心色阶，
    这是量化误差不是画错；撒 ±4/255 的噪点后断层就化成调子。
    """
    if rect.width() < 3 or rect.height() < 3 or strength <= 0:
        return
    p.save()
    p.setRenderHint(QPainter.Antialiasing, False)
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(_noise_tile()))
    p.setOpacity(0.42 * strength)
    p.drawRect(rect)
    p.restore()


def draw_soft_shadow(
    p: QPainter,
    box: QRectF,
    s: float = 1.0,
    dark: bool = False,
    spread: float = 8.0,
    dy: float = 5.0,
    radius: float = 10.0,
    strength: float = 1.0,
    squash: float = 1.0,
) -> None:
    """柔和投影：一串逐层外扩的圆角矩形，alpha 按二次曲线分配。

    原来是三层平涂矩形，最外圈仍是"一刀切"的硬边，看着像机器底下垫了块板。
    这里每层只吃一点点 alpha（最外层 <1/255），边界就没有台阶；
    再铺一层颗粒，杜绝大半径投影常见的色带。

    `squash` 是**纵向**扩散系数：默认 1.0 是四周均摊的"悬浮"投影；
    摆在桌面上的实物传 0.45 左右——影子只往两侧和下方长，顶边不许冒出来。
    否则物体顶沿上方会浮一层灰雾，看着像没对焦的第二层壳。
    """
    if box.width() <= 0 or box.height() <= 0:
        return
    target = (0.17 if not dark else 0.36) * max(0.0, strength)
    if target <= 0.001:
        return
    base = QColor(16, 12, 6) if not dark else QColor(0, 0, 0)
    layers = 20
    prev = 0.0
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(Qt.NoPen)
    for index in range(layers, 0, -1):
        t = index / layers                      # 1 = 最外圈，0 = 贴着机身
        cover = (1.0 - t) ** 2.0
        step = cover - prev
        prev = cover
        if step <= 0.0012:
            continue
        grow = spread * s * t
        grow_y = grow * squash
        tint = QColor(base)
        tint.setAlphaF(min(1.0, step * target / max(1e-6, 1.0 - cover + step)))
        p.setBrush(tint)
        p.drawRoundedRect(
            QRectF(
                box.left() - grow,
                box.top() - grow_y + dy * s,
                box.width() + grow * 2,
                box.height() + grow_y * 2,
            ),
            (radius + grow) * s,
            (radius + grow) * s,
        )
    p.restore()


# ---------------------------------------------------------------- 外壳
#
# 四套外壳共用同一个屏窗（GLASS_* 常量），机器人布局、场景构图因此跨方案一致；
# 换的只是机身轮廓、面板配色、天线与下巴上的机械件。

SHELL_STYLES = ("crt", "mac", "tv", "wood")
SHELL_LABELS = {
    "crt": "监视器",
    "mac": "麦金塔",
    "tv": "红白电视",
    "wood": "木纹电视",
}
DEFAULT_SHELL = "crt"


def shell_style(value) -> str:
    return value if value in SHELL_STYLES else DEFAULT_SHELL


@dataclass(frozen=True)
class Chrome:
    """下巴上三个机械件的落位（132×132 基准坐标），外加玻璃圆角。"""

    counter: Tuple[float, float, float, float]
    lever: Tuple[float, float, float, float]
    led: Tuple[float, float]
    glass_radius: float

    def counter_rect(self, box: QRectF, s: float) -> QRectF:
        x, y, w, h = self.counter
        return QRectF(box.left() + x * s, box.top() + y * s, w * s, h * s)

    def lever_rect(self, box: QRectF, s: float) -> QRectF:
        x, y, w, h = self.lever
        return QRectF(box.left() + x * s, box.top() + y * s, w * s, h * s)

    def led_point(self, box: QRectF, s: float) -> QPointF:
        return QPointF(box.left() + self.led[0] * s, box.top() + self.led[1] * s)


_CHROME = {
    "crt": Chrome(
        counter=(92, CHIN_Y + 4.5, 22, 12),
        lever=(118, CHIN_Y + 4.0, 7, 13),
        led=(14, CHIN_Y + 10.5),
        glass_radius=3.0,
    ),
    "mac": Chrome(
        counter=(94, CHIN_Y + 4.0, 20, 11),
        lever=(120, CHIN_Y + 3.5, 6, 14),
        led=(12, CHIN_Y + 10.5),
        glass_radius=2.0,
    ),
    "tv": Chrome(
        counter=(56, CHIN_Y + 4.0, 22, 12),
        lever=(116, CHIN_Y + 3.0, 7, 14),
        led=(46, CHIN_Y + 10.5),
        glass_radius=5.0,
    ),
    "wood": Chrome(
        counter=(56, CHIN_Y + 4.0, 22, 12),
        lever=(116, CHIN_Y + 3.0, 7, 14),
        led=(46, CHIN_Y + 10.5),
        glass_radius=5.0,
    ),
}


def chrome_of(style) -> Chrome:
    return _CHROME[shell_style(style)]


_SKIN_FIELDS = ("plastic", "edge", "bezel", "bezel_edge", "ink", "ink_dim", "glass", "screw")

_SHELL_SKINS = {
    "crt": (
        {"plastic": "#E9DCC2", "edge": "#C4B08C", "bezel": "#DCCBAA", "bezel_edge": "#BCA785",
         "ink": "#4A3B27", "ink_dim": "#8B7A5C", "glass": "#14110C", "screw": "#9C8865"},
        {"plastic": "#4A4338", "edge": "#241F18", "bezel": "#5C5444", "bezel_edge": "#332C21",
         "ink": "#F0E4C4", "ink_dim": "#B3A78D", "glass": "#0D0A06", "screw": "#3A3328"},
    ),
    "mac": (
        {"plastic": "#E9DFC9", "edge": "#B4A382", "bezel": "#D2C5A6", "bezel_edge": "#9A896D",
         "ink": "#4A3B27", "ink_dim": "#8B7A5C", "glass": "#14110C", "screw": "#B3A385"},
        {"plastic": "#4C4539", "edge": "#242018", "bezel": "#5A5344", "bezel_edge": "#322B21",
         "ink": "#F0E4C4", "ink_dim": "#B3A78D", "glass": "#0D0A06", "screw": "#3A332A"},
    ),
    "tv": (
        {"plastic": "#C0472F", "edge": "#7A2415", "bezel": "#F0E4C6", "bezel_edge": "#B9A277",
         "ink": "#5A2317", "ink_dim": "#8A6A54", "glass": "#15100B", "screw": "#F0E4C6"},
        {"plastic": "#7E3A2A", "edge": "#3A160C", "bezel": "#6B5D48", "bezel_edge": "#2A2116",
         "ink": "#F0E4C4", "ink_dim": "#B3A78D", "glass": "#0D0A06", "screw": "#5A4F3E"},
    ),
    "wood": (
        {"plastic": "#8A6244", "edge": "#4A2F1B", "bezel": "#DCC9A2", "bezel_edge": "#8A6F4A",
         "ink": "#3A2717", "ink_dim": "#7A6247", "glass": "#15100B", "screw": "#E8D9B4"},
        {"plastic": "#5E4630", "edge": "#2A1D10", "bezel": "#5C5342", "bezel_edge": "#2C251A",
         "ink": "#F0E4C4", "ink_dim": "#B3A78D", "glass": "#0D0A06", "screw": "#4A4032"},
    ),
}


def shell_skin(style, dark: bool) -> Skin:
    pair = _SHELL_SKINS[shell_style(style)]
    values = pair[1] if dark else pair[0]
    return Skin(**{name: values[name] for name in _SKIN_FIELDS})


def _bezel(
    p: QPainter,
    box: QRectF,
    s: float,
    skin: Skin,
    radius: float,
    recess: Optional[str] = None,
) -> QRectF:
    """屏幕凹槽：外圈一圈边线、内圈一道暗边，玻璃再嵌进去。"""
    frame = QRectF(
        box.left() + FRAME_X * s,
        box.top() + FRAME_Y * s,
        FRAME_W * s,
        FRAME_H * s,
    )
    p.setPen(QPen(QColor(skin.bezel_edge), 1.0))
    p.setBrush(QColor(recess or skin.bezel))
    p.drawRoundedRect(frame, radius * s, radius * s)
    p.setPen(QPen(_alpha("#000000", 0.42), 1.0))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(
        frame.adjusted(1.5 * s, 1.5 * s, -1.5 * s, -1.5 * s),
        max(1.0, radius - 1.0) * s,
        max(1.0, radius - 1.0) * s,
    )
    return frame


def _screws(p: QPainter, frame: QRectF, s: float, skin: Skin) -> None:
    if s < 1.15:
        return
    for cx, cy in (
        (frame.left() + 5 * s, frame.top() + 5 * s),
        (frame.right() - 5 * s, frame.top() + 5 * s),
        (frame.left() + 5 * s, frame.bottom() - 5 * s),
        (frame.right() - 5 * s, frame.bottom() - 5 * s),
    ):
        p.setPen(Qt.NoPen)
        p.setBrush(_alpha("#000000", 0.22))
        p.drawEllipse(QPointF(cx, cy), 2.4 * s, 2.4 * s)
        p.setBrush(QColor(skin.screw))
        p.drawEllipse(QPointF(cx, cy), 1.9 * s, 1.9 * s)
        p.setPen(QPen(_alpha("#000000", 0.4), 0.9 * s))
        p.drawLine(QPointF(cx - 1.4 * s, cy), QPointF(cx + 1.4 * s, cy))


def _knob(p: QPainter, center: QPointF, s: float, skin: Skin, angle: float) -> None:
    """旋钮：深色钮面 + 浅色指针。奶油面板上必须够深，否则"看不见的圆"只剩一道斜线。"""
    p.setPen(QPen(_alpha("#000000", 0.5), 1.0))
    p.setBrush(_alpha(skin.ink, 0.86))
    p.drawEllipse(center, 4.8 * s, 4.8 * s)
    p.setPen(QPen(_alpha("#FFFFFF", 0.22), 1.0))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(center, 4.0 * s, 4.0 * s)
    p.setPen(QPen(_alpha(skin.screw, 0.85), 1.4 * s, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(
        center,
        QPointF(
            center.x() + 3.0 * s * math.cos(angle),
            center.y() + 3.0 * s * math.sin(angle),
        ),
    )


# ---- 监视器（默认） ----


def _chin_crt(p: QPainter, box: QRectF, s: float, skin: Skin, dark: bool) -> None:
    x, y = box.left(), box.top()
    chin_mid = y + CHIN_Y * s

    # 喇叭孔（独占左侧，右侧留给拨杆——不对称才有复古味）
    if s >= 0.9:
        p.setPen(Qt.NoPen)
        hole = _alpha("#000000", 0.42 if not dark else 0.6)
        for row in range(2):
            for col in range(3):
                p.setBrush(hole)
                p.drawEllipse(
                    QPointF(x + (24 + col * 5) * s, chin_mid + (6.5 + row * 5) * s),
                    1.3 * s,
                    1.3 * s,
                )

    # 铭牌：两行等宽字（小尺寸下会糊，直接不画）
    if s >= 1.3:
        p.setPen(QColor(skin.ink))
        p.setFont(_mono(6.0 * s))
        p.drawText(
            QRectF(x + 42 * s, chin_mid + 4 * s, 46 * s, 7 * s),
            Qt.AlignLeft | Qt.AlignVCenter,
            "AGENT MON",
        )
        p.setPen(_alpha(skin.ink_dim, 0.9))
        p.setFont(_mono(4.8 * s, bold=False))
        p.drawText(
            QRectF(x + 42 * s, chin_mid + 11 * s, 46 * s, 6 * s),
            Qt.AlignLeft | Qt.AlignVCenter,
            "MODEL 01",
        )


def _shell_crt(p: QPainter, box: QRectF, s: float, skin: Skin, dark: bool) -> None:
    x, y = box.left(), box.top()
    w, h = box.width(), box.height()
    body_top = y + HANDLE_H * s

    # 提手：一条 U 形粗描边，省掉"挖洞"的麻烦
    pen = QPen(QColor(skin.edge if not dark else "#3A342B"), 5.0 * s)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    handle = QPainterPath()
    handle.moveTo(x + 44 * s, body_top + 2 * s)
    handle.lineTo(x + 44 * s, y + 7 * s)
    handle.quadTo(x + 44 * s, y + 1.5 * s, x + 52 * s, y + 1.5 * s)
    handle.lineTo(x + 80 * s, y + 1.5 * s)
    handle.quadTo(x + 88 * s, y + 1.5 * s, x + 88 * s, y + 7 * s)
    handle.lineTo(x + 88 * s, body_top + 2 * s)
    p.drawPath(handle)

    # 机壳
    p.setPen(QPen(QColor(skin.edge), 1.0))
    p.setBrush(QColor(skin.plastic))
    p.drawRoundedRect(QRectF(x, body_top, w, h - HANDLE_H * s), 9 * s, 9 * s)

    # 顶部受光：1px 亮线，暗示塑料有厚度
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255, 255, 255, 26 if dark else 110))
    p.drawRoundedRect(QRectF(x + 6 * s, body_top + 1 * s, w - 12 * s, 1.0), 0.5, 0.5)

    # 合模线（塑料件分型面）
    p.setBrush(_alpha(skin.edge if not dark else "#000000", 0.25))
    p.drawRect(QRectF(x + 1 * s, y + CHIN_Y * s - 0.5, w - 2 * s, 1.0))

    frame = _bezel(p, box, s, skin, 7)
    _screws(p, frame, s, skin)
    _chin_crt(p, box, s, skin, dark)


# ---- 麦金塔 ----


def _shell_mac(p: QPainter, box: QRectF, s: float, skin: Skin, dark: bool) -> None:
    x, y = box.left(), box.top()
    w, h = box.width(), box.height()

    # 机身：方正、无提手，顶面留一指宽的"壳沿"
    body = QRectF(x + 1 * s, y + 6 * s, w - 2 * s, h - 6 * s)
    p.setPen(QPen(QColor(skin.edge), 1.0))
    p.setBrush(QColor(skin.plastic))
    p.drawRoundedRect(body, 6 * s, 6 * s)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255, 255, 255, 30 if dark else 120))
    p.drawRoundedRect(QRectF(body.left() + 5 * s, body.top() + 1 * s, body.width() - 10 * s, 1.0), 0.5, 0.5)

    # 厚屏面板：麦金塔的屏框比别家厚一圈，这是它最好认的地方
    panel = QRectF(x + 4 * s, y + 11 * s, w - 8 * s, 96 * s)
    p.setPen(QPen(QColor(skin.bezel_edge), 1.0))
    p.setBrush(QColor(skin.bezel))
    p.drawRoundedRect(panel, 4 * s, 4 * s)
    p.setPen(QPen(_alpha("#000000", 0.16), 1.0))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(panel.adjusted(2 * s, 2 * s, -2 * s, -2 * s), 3 * s, 3 * s)

    _bezel(p, box, s, skin, 6, recess=skin.bezel_edge)

    # 下巴：软驱槽 + 散热缝 + 彩虹徽章
    slot = QRectF(x + 26 * s, y + (CHIN_Y + 5.5) * s, 26 * s, 4.0 * s)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#0C0A07"))
    p.drawRoundedRect(slot, 1.6 * s, 1.6 * s)
    p.setBrush(_alpha("#FFFFFF", 0.14 if not dark else 0.08))
    p.drawRect(QRectF(slot.left() + 1.5 * s, slot.top() + 0.6 * s, slot.width() - 3 * s, 1.0))

    if s >= 0.9:
        p.setBrush(_alpha("#000000", 0.34 if not dark else 0.55))
        for col in range(4):
            p.drawRect(QRectF(x + (60 + col * 3) * s, y + (CHIN_Y + 5.0) * s, 1.4 * s, 5.0 * s))

    if s >= 1.2:
        # 三道细彩色条：远看只是个小色块，近看才知道在朝谁致敬
        for index, tone in enumerate(("#7FA96B", "#D8A657", "#C0665A")):
            p.setBrush(_alpha(tone, 0.85))
            p.drawRect(QRectF(x + 12 * s, y + (CHIN_Y + 14.5 + index * 2.0) * s, 9 * s, 1.5 * s))


# ---- 老电视（红白 / 木纹共用几何） ----


def _shell_tv(
    p: QPainter,
    box: QRectF,
    s: float,
    skin: Skin,
    dark: bool,
    wood: bool = False,
) -> None:
    x, y = box.left(), box.top()
    w, h = box.width(), box.height()

    # 天线：先画，被机壳压住根部才自然
    if wood:
        # T 形天线：一根立杆 + 一根横担，剪影和提手完全不像
        metal = QColor("#8E8377" if not dark else "#6A6159")
        p.setPen(QPen(metal, 1.8 * s, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(x + 66 * s, y + 19 * s), QPointF(x + 66 * s, y + 5 * s))
        p.drawLine(QPointF(x + 46 * s, y + 5 * s), QPointF(x + 86 * s, y + 5 * s))
        p.setPen(Qt.NoPen)
        p.setBrush(metal)
        p.drawEllipse(QPointF(x + 46 * s, y + 5 * s), 1.8 * s, 1.8 * s)
        p.drawEllipse(QPointF(x + 86 * s, y + 5 * s), 1.8 * s, 1.8 * s)
        p.setBrush(QColor("#6E6259" if not dark else "#2B2521"))
        p.drawRoundedRect(QRectF(x + 61 * s, y + 17 * s, 10 * s, 4 * s), 1.4 * s, 1.4 * s)
    else:
        metal = QColor("#4A4340" if not dark else "#6A6159")
        p.setPen(QPen(metal, 1.8 * s, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(x + 62 * s, y + 22 * s), QPointF(x + 27 * s, y + 2 * s))
        p.drawLine(QPointF(x + 70 * s, y + 22 * s), QPointF(x + 105 * s, y + 2 * s))
        p.setPen(Qt.NoPen)
        p.setBrush(metal)
        p.drawEllipse(QPointF(x + 27 * s, y + 2 * s), 2.2 * s, 2.2 * s)
        p.drawEllipse(QPointF(x + 105 * s, y + 2 * s), 2.2 * s, 2.2 * s)
        p.setBrush(QColor("#6E6259" if not dark else "#2B2521"))
        p.drawEllipse(QPointF(x + 66 * s, y + 21 * s), 3.0 * s, 2.2 * s)

    # 机身：圆肩，比监视器"胖"
    body = QRectF(x + 1 * s, y + 18 * s, w - 2 * s, h - 18 * s)
    p.setPen(QPen(QColor(skin.edge), 1.0))
    p.setBrush(QColor(skin.plastic))
    p.drawRoundedRect(body, 15 * s, 15 * s)

    # 木纹：只撒短促的细丝，不画整根竖条——整根一竖就成条纹纸了
    if wood:
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(body, 15 * s, 15 * s)
        p.setClipPath(clip)
        p.setPen(Qt.NoPen)
        for offset, top_at, height, alpha in (
            (9, 6, 26, 0.10),
            (12, 44, 30, 0.07),
            (18, 12, 18, 0.09),
            (21, 62, 24, 0.06),
            (27, 30, 34, 0.10),
            (33, 4, 20, 0.07),
            (36, 56, 28, 0.08),
            (42, 26, 22, 0.06),
            (48, 70, 18, 0.09),
            (56, 10, 26, 0.07),
            (63, 48, 30, 0.06),
            (72, 20, 22, 0.08),
            (80, 60, 24, 0.06),
            (88, 8, 30, 0.07),
            (96, 42, 26, 0.09),
            (104, 18, 20, 0.06),
            (112, 64, 22, 0.08),
        ):
            p.setBrush(_alpha("#241407", alpha))
            p.drawRect(QRectF(x + offset * s, (top_at + 18) * s, 1.2 * s, height * s))
        p.restore()

    # 正面板：奶油色，四周留出机身色 = 一道"包边"
    panel = QRectF(x + 5 * s, y + 22 * s, w - 10 * s, 94 * s)
    p.setPen(QPen(QColor(skin.bezel_edge), 1.0))
    p.setBrush(QColor(skin.bezel))
    p.drawRoundedRect(panel, 11 * s, 11 * s)
    p.setPen(Qt.NoPen)
    p.setBrush(_alpha("#FFFFFF", 0.28 if not dark else 0.06))
    p.drawRoundedRect(QRectF(panel.left() + 6 * s, panel.top() + 1.5 * s, panel.width() - 12 * s, 1.2 * s), 0.6, 0.6)

    _bezel(p, box, s, skin, 9, recess="#1A1510")

    # 下巴：横向格栅 + 两颗旋钮
    if s >= 0.85:
        p.setPen(Qt.NoPen)
        p.setBrush(_alpha("#000000", 0.46 if not dark else 0.6))
        for row in range(4):
            p.drawRoundedRect(
                QRectF(x + 11 * s, y + (CHIN_Y + 4.5 + row * 3.6) * s, 28 * s, 1.8 * s),
                0.9 * s,
                0.9 * s,
            )
    _knob(p, QPointF(x + 87 * s, y + (CHIN_Y + 10.0) * s), s, skin, -0.6)
    _knob(p, QPointF(x + 103 * s, y + (CHIN_Y + 10.0) * s), s, skin, 2.2)


# ---- 分派 ----


_SHELL_DRAW = {
    "crt": _shell_crt,
    "mac": _shell_mac,
    "tv": lambda p, box, s, skin, dark: _shell_tv(p, box, s, skin, dark, wood=False),
    "wood": lambda p, box, s, skin, dark: _shell_tv(p, box, s, skin, dark, wood=True),
}

# 机身剪影：(左内缩, 上内缩, 右内缩, 下内缩, 圆角)，单位是 132 基准下的像素。
# 投影必须照这个来，不能拿整个 box 画：麦金塔的机身顶在 +6s、两台电视在 +18s，
# 用整盒当剪影就会在天线底下浮一层灰板——这就是"阴影奇怪"的来源。
_SHELL_SILHOUETTE = {
    "crt": (0.0, HANDLE_H, 0.0, 0.0, 9.0),      # 提手在上，机身从 HANDLE_H 起
    "mac": (1.0, 6.0, 1.0, 0.0, 6.0),
    "tv": (1.0, 18.0, 1.0, 0.0, 15.0),          # 圆肩电视，机身压得很低
    "wood": (1.0, 18.0, 1.0, 0.0, 15.0),
}


def shell_silhouette(box: QRectF, s: float, style: str = DEFAULT_SHELL) -> Tuple[QRectF, float]:
    """外壳盒 → 真正"落地"的机身矩形与圆角，供投影与命中测试共用。"""
    left, top, right, bottom, radius = _SHELL_SILHOUETTE[shell_style(style)]
    return (
        QRectF(
            box.left() + left * s,
            box.top() + top * s,
            box.width() - (left + right) * s,
            box.height() - (top + bottom) * s,
        ),
        radius,
    )


def draw_shell(
    p: QPainter,
    box: QRectF,
    s: float,
    dark: bool,
    style: str = DEFAULT_SHELL,
) -> Skin:
    """正投影外壳：左右边线必须绝对垂直，禁止 skew / rotate。"""
    style = shell_style(style)
    skin = shell_skin(style, dark)

    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    body, radius = shell_silhouette(box, s, style)
    # ① 环境影：大范围、极淡，交代"它比桌面高一层"
    draw_soft_shadow(
        p,
        body,
        s,
        dark,
        spread=8.0,
        dy=4.0,
        radius=radius,
        squash=0.45,
    )
    # ② 落地影：贴着底边的窄一圈、更实一点。只有环境影时，摆件看着像悬空的贴纸；
    # 有这一层压在下沿，才像真的"坐在桌面上"。
    draw_soft_shadow(
        p,
        QRectF(
            body.left() + 2.5 * s,
            body.bottom() - 5.0 * s,
            body.width() - 5.0 * s,
            5.0 * s,
        ),
        s,
        dark,
        spread=3.2,
        dy=1.4,
        radius=3.0,
        strength=0.5,
        squash=0.55,
    )
    _SHELL_DRAW[style](p, box, s, skin, dark)
    p.restore()
    return skin


def _draw_counter(p: QPainter, rect: QRectF, s: float) -> None:
    """七段计数器由外部每帧写入数字（这里只画底槽）。"""
    p.setBrush(_alpha(AMBER, 0.16))
    for col in range(2):
        digit = QRectF(
            rect.left() + col * (rect.width() / 2),
            rect.top(),
            rect.width() / 2 - 1.2 * s,
            rect.height(),
        )
        p.drawRoundedRect(digit, 0.8, 0.8)


def draw_counter_value(
    p: QPainter,
    box: QRectF,
    s: float,
    count: int,
    dark: bool,
    chrome: Optional[Chrome] = None,
) -> None:
    rect = (chrome or _CHROME["crt"]).counter_rect(box, s)
    inner = rect.adjusted(3 * s, 2.6 * s, -3 * s, -2.6 * s)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#0B0906"))
    p.drawRoundedRect(rect, 1.6 * s, 1.6 * s)
    text = f"{min(99, max(0, count)):02d}"
    thickness = max(1.0, 1.05 * s)
    for index, char in enumerate(text):
        digit_rect = QRectF(
            inner.left() + index * (inner.width() / 2 + 0.6 * s),
            inner.top(),
            inner.width() / 2 - 0.6 * s,
            inner.height(),
        )
        _seven_seg(p, digit_rect, char, _alpha(AMBER, 0.92), thickness)


_SEGMENTS = {
    "0": "abcdef",
    "1": "bc",
    "2": "abged",
    "3": "abgcd",
    "4": "fgbc",
    "5": "afgcd",
    "6": "afgedc",
    "7": "abc",
    "8": "abcdefg",
    "9": "abcdfg",
    "-": "g",
}


def _seven_seg(p: QPainter, rect: QRectF, char: str, color: QColor, thickness: float) -> None:
    active = _SEGMENTS.get(char)
    if not active:
        return
    left, top = rect.left(), rect.top()
    width, height = rect.width(), rect.height()
    mid = top + height / 2
    horizontal = [
        ("a", left + thickness, top),
        ("g", left + thickness, mid - thickness / 2),
        ("d", left + thickness, top + height - thickness),
    ]
    vertical = [
        ("f", left, top + thickness),
        ("b", left + width - thickness, top + thickness),
        ("e", left, mid + thickness / 2),
        ("c", left + width - thickness, mid + thickness / 2),
    ]
    p.setBrush(color)
    for name, x, y in horizontal:
        if name in active:
            p.drawRect(QRectF(x, y, max(0.5, width - thickness * 2), thickness))
    for name, x, y in vertical:
        if name in active:
            p.drawRect(QRectF(x, y, thickness, max(0.5, height / 2 - thickness * 1.5)))


def draw_lever(
    p: QPainter,
    box: QRectF,
    s: float,
    on: bool,
    chrome: Optional[Chrome] = None,
) -> None:
    slot = (chrome or _CHROME["crt"]).lever_rect(box, s)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#0B0906"))
    p.drawRoundedRect(slot, 2 * s, 2 * s)
    # 槽高在基准坐标系（132 基准）里是 chrome.lever[3]，缩放后是 slot.height()。
    # knob 高 5.4，上档贴槽顶、下档贴槽底，各留 1.4 余量才对称、不顶死。
    # 这里统一用基准单位算偏移，再乘 s 还原——之前 slot.height()（已含 s）与
    # 基准常量 6.8 混在一起，s>1 时 knob 被推到槽外（"按钮飞出去"）。
    base_h = (chrome or _CHROME["crt"]).lever[3]  # 基准槽高（crt=13）
    margin = 1.4                                   # 上下各留的余量
    travel = max(0.0, base_h - 5.4 - margin * 2)   # 拨杆可移动的基准距离
    knob_y = slot.top() + (margin if on else margin + travel) * s
    # 下档也用亮一点的琥珀，别让按钮暗到"看起来像掉出槽外/消失"
    p.setBrush(QColor(AMBER) if on else _alpha(AMBER, 0.72))
    p.drawRoundedRect(
        QRectF(slot.left() + 0.8 * s, knob_y, slot.width() - 1.6 * s, 5.4 * s),
        1.2 * s,
        1.2 * s,
    )


# ---------------------------------------------------------------- 玻璃


def snap_rect(rect: QRectF, ratio: float = 0.0) -> QRectF:
    """矩形四条边一起吸到设备像素栅格：吸边不吸尺寸，缝隙会自己冒出来。"""
    if ratio <= 0:
        return rect
    return QRectF(
        snap(rect.left(), ratio),
        snap(rect.top(), ratio),
        snap(rect.width(), ratio),
        snap(rect.height(), ratio),
    )


def glass_rect(box: QRectF, s: float, ratio: float = 0.0) -> QRectF:
    """外壳盒 → 玻璃面。四套外壳共用同一套内缩，别在调用处各算一遍。"""
    return snap_rect(
        QRectF(
            box.left() + GLASS_X * s,
            box.top() + GLASS_Y * s,
            GLASS_W * s,
            GLASS_H * s,
        ),
        ratio,
    )


def screen_rect(box: QRectF, s: float, ratio: float = 0.0) -> QRectF:
    """外壳盒 → 屏幕内容区（玻璃再内缩 1px，给屏口留一道黑边）。"""
    return snap_rect(
        QRectF(
            box.left() + SCREEN.x() * s,
            box.top() + SCREEN.y() * s,
            SCREEN.width() * s,
            SCREEN.height() * s,
        ),
        ratio,
    )


def draw_glass(
    p: QPainter,
    box: QRectF,
    s: float,
    skin: Skin,
    t: float,
    radius: float = 6.0,
    ratio: float = 0.0,
) -> QRectF:
    """玻璃底色：中心亮、四周沉的磷光面。静态，可整块缓存。"""
    glass = glass_rect(box, s, ratio)
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(Qt.NoPen)
    # 显像管的"面"：中心被电子束打亮，越往边越黑，才有鼓起来的错觉
    glow = QRadialGradient(glass.center(), max(glass.width(), glass.height()) * 0.62)
    glow.setColorAt(0.0, QColor("#24201A"))
    glow.setColorAt(0.38, QColor("#171410"))
    glow.setColorAt(0.72, QColor(skin.glass))
    glow.setColorAt(1.0, QColor("#070604"))
    p.setBrush(glow)
    p.drawRoundedRect(glass, radius * s, radius * s)
    # 暗部大半径渐变一定出色阶，颗粒是最省事的解药
    draw_dither(p, glass, 0.85)
    p.restore()
    return glass


def draw_glass_overlay(
    p: QPainter, glass: QRectF, s: float, radius: float = 6.0,
    scan_alpha: int = 38,
) -> None:
    """内容之上的一层玻璃：扫描线、弧面暗角、斜向反光。

    这一层必须画在机器人**之后**，否则扫描线被内容盖住，
    屏幕就只是一块深色底板，显像管味全丢。整层可缓存成位图。

    纪律：只用"横线 + 暗角 + 斜带"三样。竖栅、大弧线一概不要——
    一横一竖加弧线，屏幕立刻变成方格纸或插了根铁丝。
    """
    p.save()
    p.setRenderHint(QPainter.Antialiasing, False)
    clip = QPainterPath()
    clip.addRoundedRect(glass, radius * s, radius * s)
    p.setClipPath(clip)
    p.setPen(Qt.NoPen)

    # 1. 扫描线：1px，间距取整数步进，避免缩放后出现摩尔纹
    #    水屏要读水位，扫描线压到很低，否则屏上像铺了横格纸
    step = max(3.0, round(3.0 * s))
    p.setBrush(QColor(0, 0, 0, scan_alpha))
    y = glass.top()
    while y < glass.bottom():
        p.drawRect(QRectF(glass.left(), y, glass.width(), 1.0))
        y += step

    # 2. 弧面：四圈逐层加深的内描边，玻璃"鼓"起来的错觉全靠它
    p.setBrush(Qt.NoBrush)
    for index, alpha in ((0, 104), (1, 62), (2, 34), (3, 16)):
        p.setPen(QPen(QColor(0, 0, 0, alpha), 1.0))
        inset = index + 0.5
        p.drawRoundedRect(glass.adjusted(inset, inset, -inset, -inset), radius * s, radius * s)

    # 3. 四角扇面压暗：显像管的圆角在这里，方形玻璃靠它才不像"贴了张图"
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(0, 0, 0, 28))
    corner = 7 * s
    for cx, cy, start in (
        (glass.left(), glass.top(), 90),
        (glass.right() - corner, glass.top(), 0),
        (glass.left(), glass.bottom() - corner, 180),
        (glass.right() - corner, glass.bottom() - corner, 270),
    ):
        p.drawPie(QRectF(cx, cy, corner, corner), start * 16, 90 * 16)

    # 4. 上下各压一条极淡的暗边：管子上下比中间暗，屏幕才有"面"的弧度
    p.setBrush(QColor(0, 0, 0, 22))
    p.drawRect(QRectF(glass.left(), glass.top(), glass.width(), 3 * s))
    p.drawRect(
        QRectF(glass.left(), glass.bottom() - 3 * s, glass.width(), 3 * s)
    )

    # 5. 斜向反光：两条平行的淡色斜带（矩形，不画弧），像窗户映在玻璃上
    for offset, wide, alpha in ((6.0, 16.0, 8), (16.0, 7.0, 6)):
        band = QPainterPath()
        band.moveTo(glass.left() + (offset + wide * 0.6) * s, glass.top())
        band.lineTo(glass.left() + (offset + wide * 1.6) * s, glass.top())
        band.lineTo(glass.left() + (offset + wide * 0.2) * s, glass.bottom())
        band.lineTo(glass.left() + (offset - wide * 0.8) * s, glass.bottom())
        band.closeSubpath()
        p.setBrush(QColor(255, 250, 236, alpha))
        p.drawPath(band)

    # 4. 内沿一圈极细高光：玻璃嵌进塑料里才有厚度
    p.setPen(QPen(QColor(255, 255, 255, 30), 1.0))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(glass.adjusted(0.5, 0.5, -0.5, -0.5), radius * s, radius * s)
    p.restore()


def draw_glass_band(p: QPainter, glass: QRectF, s: float, t: float) -> None:
    """2.4s 从上扫到下的一道亮带——最有显像管味的一笔。"""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, False)
    clip = QPainterPath()
    clip.addRoundedRect(glass, 6 * s, 6 * s)
    p.setClipPath(clip)
    band_h = 16 * s
    travel = glass.height() + band_h * 2
    progress = (t % 2.4) / 2.4
    band_y = glass.top() - band_h + travel * progress
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255, 246, 224, 12))
    p.drawRect(QRectF(glass.left(), band_y, glass.width(), band_h))
    # 带子前面拖一条更细的亮线，扫过时"啪"的一下更明显
    p.setBrush(QColor(255, 250, 238, 20))
    p.drawRect(QRectF(glass.left(), band_y + band_h - 1.0, glass.width(), 1.0))
    p.restore()


def draw_screen_flicker(p: QPainter, glass: QRectF, s: float, t: float) -> None:
    """整屏 1%~3% 的呼吸式亮度抖动：静止画面也能看出"这台机器在通电"。"""
    alpha = 1.6 + 1.4 * math.sin(t * 13.7) + 0.8 * math.sin(t * 3.1)
    if alpha <= 0.2:
        return
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255, 248, 232, int(min(6, alpha))))
    p.drawRoundedRect(glass, 6 * s, 6 * s)
    p.restore()


def draw_led(
    p: QPainter,
    box: QRectF,
    s: float,
    t: float,
    busy: bool,
    watching: bool,
    done: bool = False,
    chrome: Optional[Chrome] = None,
) -> None:
    center = (chrome or _CHROME["crt"]).led_point(box, s)
    p.save()
    p.setPen(Qt.NoPen)
    if not watching:
        p.setBrush(_alpha("#000000", 0.4))
        p.drawEllipse(center, 2.0 * s, 2.0 * s)
        p.restore()
        return
    tone = PHOSPHOR if done else AMBER
    rate = 2.4 if busy else (5.0 if done else 1.1)
    pulse = 0.55 + 0.45 * (0.5 + 0.5 * math.sin(t * rate))
    p.setBrush(_alpha(tone, 0.18 * pulse))
    p.drawEllipse(center, 4.6 * s, 4.6 * s)
    p.setBrush(_alpha(tone, 0.55 + 0.45 * pulse))
    p.drawEllipse(center, 1.9 * s, 1.9 * s)
    p.restore()


# ---------------------------------------------------------------- 屏内场景


def draw_scene(
    p: QPainter, content: QRectF, t: float, busy: bool, lod: int, floor_offset: float = 11.0
) -> None:
    """屏内的小房间：墙、顶角线、踢脚线、地板、地毯、挂画、挂钟、吊灯、浮尘。

    它是"背景"，但不许看不见：结构线 0.18~0.40 透明度，机器人是唯一的高饱和块面，
    一眼就能分出前后。忙的时候整屋灯亮一档。

    构图（112×81 的屏）：左上挂钟、左中吊灯，
    右上角留给天气角标（城市/图标/温度），下三分之一是地板与地毯，
    机器人正站在这条"地平线"上。

    只往**墙的上沿与地面**放东西：机器人最多能长到 48px，占掉屏幕下半，
    任何落在视线高度的家具都会被整块挡住、只露一根竖线——那比不画更难看。
    """
    if lod <= 0:
        return
    p.save()
    p.setRenderHint(QPainter.Antialiasing, False)
    left, right = content.left(), content.right()
    top = content.top()
    width = content.width()
    floor_y = content.bottom() - floor_offset
    boost = 1.22 if busy else 1.0

    def ink(color: str, alpha: float) -> QColor:
        return _alpha(color, min(0.92, alpha * boost))

    def box(x: float, y: float, w: float, h: float, color: QColor) -> None:
        p.fillRect(
            QRectF(round(x), round(y), max(1.0, round(w)), max(1.0, round(h))), color
        )

    p.setPen(Qt.NoPen)

    # ── 墙与地：两种底色分开，房间立刻有了"进深"
    # 底子是近黑的显像管玻璃，墙的透明度低于 0.12 就等于没画：亮到看得出是"墙"，
    # 但仍是低饱和的米灰，机器人一站上去就压住它。
    # 墙用竖向渐变（上亮下暗）：一条平的色块只是"一块褐色"，有落差才像被顶灯照着的房间。
    wall = QLinearGradient(QPointF(left, top), QPointF(left, floor_y))
    wall.setColorAt(0.0, ink("#F2E6C8", 0.30))
    wall.setColorAt(0.45, ink("#E8DCC0", 0.20))
    wall.setColorAt(1.0, ink("#C8B893", 0.13))
    p.setBrush(wall)
    p.drawRect(QRectF(left, top, width, floor_y - top))
    p.setBrush(Qt.NoBrush)
    floor_tone = ink("#C8B893", 0.44)
    box(left, floor_y, width, content.bottom() - floor_y, floor_tone)

    # ── 顶角线与踢脚线：一上一下两条横线，就是"墙"
    if lod >= 2:
        box(left, top, width, 1, ink("#E8DCC0", 0.22))
    box(left, floor_y - 2, width, 2, ink("#E8DCC0", 0.34))
    box(left, floor_y, width, 1, ink("#F2E6C8", 0.42))

    # ── 地板：横向近密远疏的砖缝 + 两道向外撇的纵缝
    if lod >= 2 and content.bottom() - floor_y > 5:
        step = 2.0
        y = floor_y + 2.0
        while y < content.bottom() - 1:
            box(left, y, width, 1, ink("#E8DCC0", 0.20))
            step += 1.5
            y += step

    # ── 地毯：机器人的落脚点，也是画面里唯一的暖色块
    if lod >= 1 and width >= 64:
        rug_w = width * 0.66
        rug = QRectF(
            left + (width - rug_w) / 2,
            floor_y + 2,
            rug_w,
            max(3.0, content.bottom() - floor_y - 4),
        )
        p.setBrush(ink(HOT, 0.16))
        p.drawRect(rug)
        p.setPen(QPen(ink(HOT, 0.34), 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawRect(rug)
        p.setPen(Qt.NoPen)
        box(rug.left() + 3, rug.top() + 1, rug.width() - 6, 1, ink(HOT, 0.12))

    # ── 挂钟：走真实时间，零成本的"活着"
    # 注意：右上角留给天气角标（城市/图标/温度），挂钟挪到左上角避免重叠。
    now = datetime.now()
    if lod >= 1:
        # 离玻璃圆角至少 6px：贴到边上会被圆角切掉半个表盘，像坏了
        center = QPointF(left + 12, top + 12)
        radius = 5.5 if width >= 100 else 4.5
        p.setBrush(ink("#000000", 0.34))
        p.drawEllipse(center, radius, radius)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(ink("#E8DCC0", 0.44), 1.0))
        p.drawEllipse(center, radius, radius)
        for angle in range(0, 360, 90):  # 四个刻度：小尺寸下也读得出是钟
            radians = math.radians(angle - 90)
            p.drawPoint(
                QPointF(
                    center.x() + math.cos(radians) * (radius - 1),
                    center.y() + math.sin(radians) * (radius - 1),
                )
            )
        for angle_deg, length in (
            ((now.hour % 12) * 30 + now.minute * 0.5 - 90, radius * 0.46),
            (now.minute * 6 - 90, radius * 0.76),
        ):
            radians = math.radians(angle_deg)
            p.drawLine(
                center,
                QPointF(
                    center.x() + math.cos(radians) * length,
                    center.y() + math.sin(radians) * length,
                ),
            )
        p.setPen(Qt.NoPen)

    if lod >= 2:
        # ── 吊灯：挂在偏左，光锥很窄——它是背景，不许在屏幕正中压出一块三角形
        swing = math.sin(t * 0.35) * 1.4
        rod_x = left + 27 + swing
        # 灯下的墙面光池：一圈很淡的暖光，房间立刻有了纵深
        pool = QRadialGradient(
            QPointF(rod_x, top + 14), max(18.0, (floor_y - top) * 0.9)
        )
        pool.setColorAt(0.0, ink(AMBER, 0.16))
        pool.setColorAt(0.6, ink(AMBER, 0.06))
        pool.setColorAt(1.0, _alpha(AMBER, 0.0))
        p.setBrush(pool)
        p.drawEllipse(
            QPointF(rod_x, top + 14),
            max(18.0, (floor_y - top) * 0.9),
            max(14.0, (floor_y - top) * 0.8),
        )
        p.setPen(Qt.NoPen)
        p.setBrush(ink("#E8DCC0", 0.28))
        p.setBrush(ink("#E8DCC0", 0.28))
        p.drawRect(QRectF(rod_x, top, 1, 5))
        p.drawRect(QRectF(rod_x - 3, top + 5, 7, 1))
        p.setBrush(ink(AMBER, 0.95 if busy else 0.8))
        p.drawRect(QRectF(rod_x - 1, top + 6, 3, 2))
        cone = QPainterPath()
        cone.moveTo(rod_x - 2, top + 8)
        cone.lineTo(rod_x + 2, top + 8)
        cone.lineTo(rod_x + 12, floor_y)
        cone.lineTo(rod_x - 12, floor_y)
        cone.closeSubpath()
        p.setBrush(ink(AMBER, 0.09))
        p.drawPath(cone)

        # ── 浮尘：6 颗慢漂的点，房间才不是一张静止贴图
        for index in range(6):
            phase = t * (0.09 + index * 0.017) + index * 1.7
            dx = left + 8 + (width - 16) * (0.5 + 0.5 * math.sin(phase))
            dy = top + 10 + max(4.0, floor_y - top - 14) * (
                0.5 + 0.5 * math.cos(phase * 0.7)
            )
            p.setBrush(ink("#E8DCC0", 0.42))
            p.drawRect(QRectF(round(dx), round(dy), 1.0, 1.0))
    # 墙面的竖向渐变跨度只有 50 多像素，8bit 下会出横向色带：整屏撒一遍颗粒压掉
    draw_dither(p, content, 0.5)
    p.restore()


def draw_banner(
    p: QPainter, content: QRectF, text: str, age: float, s: float = 1.0
) -> None:
    """完成横幅：从中间向两侧撕开，亮 6 秒，最后 1 秒淡出。

    3 秒的瞬态动画没人盯得住；横幅在屏幕正中顶部停住，
    抬眼就能读到"谁干完了"，这才是"能感知"。
    """
    if not text or age < 0 or age > BANNER_HOLD:
        return
    grow = min(1.0, age / 0.22)
    fade = 1.0 if age < BANNER_HOLD - 1.0 else max(0.0, (BANNER_HOLD - age) / 1.0)
    # 横幅跟着小电脑的缩放走：60% 时用 7px 高，140% 时 17px，
    # 不再在 60% 的机身里顶出一条固定 12px 的黑条。
    s = max(0.45, min(2.0, float(s or 1.0)))
    # 高度也跟着缩，但给一个 9px 的下限：60% 时 12*0.6=7.2px 会切掉 6px 字的
    # 上下沿，下限让最小档仍能完整读出一行「✓ 完成 · 谁」。
    height = max(9.0, 12.0 * s)
    box = QRectF(content.left() + 1, content.top() + 2, content.width() - 2, height)
    shown_w = max(24.0, box.width() * grow)
    shown = QRectF(
        box.left() + (box.width() - shown_w) / 2, box.top(), shown_w, height
    )
    p.save()
    p.setRenderHint(QPainter.Antialiasing, False)
    p.setPen(Qt.NoPen)
    p.setBrush(_alpha("#0B1410", 0.82 * fade))
    p.drawRect(shown)
    p.setBrush(_alpha(PHOSPHOR, 0.85 * fade))
    p.drawRect(QRectF(shown.left(), shown.top(), shown.width(), 1.0))
    p.drawRect(QRectF(shown.left(), shown.bottom() - 1, shown.width(), 1.0))

    font = _cjk(max(6.0, min(9.0 * s, height - 2.0)))
    label = fit_text(text, font, shown.width() - 8, metrics_of(font))
    if label:
        p.setFont(font)
        blink = 1.0 if (age % 1.0) < 0.72 else 0.45
        p.setPen(_alpha(PHOSPHOR, 0.98 * fade * blink))
        p.drawText(
            QRectF(shown.left() + 2, shown.top() + 1, shown.width() - 4, height - 2),
            Qt.AlignHCenter | Qt.AlignVCenter,
            label,
        )
    p.restore()


# 弹幕：多条轨道，在机器人身后的屏内从右往左滚。字号随屏宽自适应。
DANMAKU_GAP = 18.0  # 同轨相邻两条弹幕的最小间隔（像素）
DANMAKU_TOP_CLEARANCE = 16.0  # 顶部留白：让位给「最及时的消息提醒」横幅
DANMAKU_BOTTOM_CLEARANCE = 5.0  # 底部留白：别贴到屏底
DANMAKU_CHIP_PAD = 2.6
DANMAKU_ICON_GAP = 2.2

_DANMAKU_ICON_BY_STATE = {
    AgentState.WORKING: "working",
    AgentState.THINKING: "thinking",
    AgentState.WAITING: "waiting",
    AgentState.DONE: "done",
    AgentState.IDLE: "idle",
    AgentState.OFFLINE: "offline",
}


def danmaku_font_size(content_width: float) -> float:
    """弹幕字号随内容宽度缩放，夹在 7~11px，让不同缩放比例下字与屏的
    比例始终协调——194% 缩放下逻辑宽度小，字也会相应变小，不会挤爆或失踪。"""
    size = content_width * 0.058
    return max(7.0, min(11.0, size))


def danmaku_icon_for_state(state: AgentState) -> str:
    """状态到弹幕前导图标的映射；未知状态退到一个小圆点。"""
    return _DANMAKU_ICON_BY_STATE.get(state, "dot")


def danmaku_label(head: str, body: str) -> str:
    """弹幕的可读文本：名字与正文用一段留白隔开，渲染时再分色。"""
    head = (head or "").strip()
    body = (body or "").strip()
    if head and body:
        return f"{head} · {body}"
    return head or body


def danmaku_icon_width(font: QFont) -> float:
    """前导图标跟着字号走，6~9px 之间，窄屏不会把小图标挤成一点。"""
    return min(9.0, max(6.0, float(font.pixelSize()) * 0.95))


def danmaku_item_width(font: QFont, head: str, body: str) -> float:
    """整条弹幕（底板 + 图标 + 文本）的宽度，只在进场时算一次。"""
    text_width = metrics_of(font).horizontalAdvance(danmaku_label(head, body))
    return (
        DANMAKU_CHIP_PAD * 2.0
        + danmaku_icon_width(font)
        + DANMAKU_ICON_GAP
        + text_width
    )


def _with_alpha(color, alpha: float) -> QColor:
    value = QColor(color)
    value.setAlphaF(max(0.0, min(1.0, alpha)))
    return value


def _draw_danmaku_icon(
    p: QPainter,
    x: float,
    cy: float,
    size: float,
    icon: str,
    color: str,
    phase: float,
    fade: float,
) -> None:
    """画弹幕前导小图标：像素几何比字体符号更清晰，也能各自做小动效。"""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, False)
    p.setPen(Qt.NoPen)
    base = QColor(color)

    if icon == "working":
        pulse = 0.78 + 0.22 * (0.5 + 0.5 * math.sin(phase * 4.4))
        base.setAlphaF(0.94 * fade * pulse)
        p.setBrush(base)
        p.drawPolygon(
            QPolygonF(
                [
                    QPointF(x + size * 0.12, cy - size * 0.42),
                    QPointF(x + size * 0.84, cy),
                    QPointF(x + size * 0.12, cy + size * 0.42),
                ]
            )
        )
        # 两条速度线：让它看起来是在往前赶，而不是静止的播放键
        p.setBrush(_with_alpha(color, 0.55 * fade * pulse))
        p.drawRect(QRectF(x - size * 0.16, cy - size * 0.28, size * 0.16, max(1.0, size * 0.14)))
        p.drawRect(QRectF(x - size * 0.16, cy + size * 0.14, size * 0.16, max(1.0, size * 0.14)))
    elif icon == "thinking":
        dot = max(1.0, size * 0.17)
        for index in range(3):
            bob = math.sin(phase * 5.0 + index * 1.15)
            alpha = 0.55 + 0.35 * (0.5 + 0.5 * bob)
            p.setBrush(_with_alpha(color, alpha * fade))
            dx = x + size * (0.10 + index * 0.32)
            dy = cy - dot / 2.0 - size * 0.16 * bob
            p.drawRect(QRectF(dx, dy, dot, dot))
    elif icon == "waiting":
        pulse = 0.72 + 0.28 * (0.5 + 0.5 * math.sin(phase * 4.2))
        p.setBrush(_with_alpha(color, 0.96 * fade * pulse))
        bar_w = max(1.2, size * 0.26)
        p.drawRect(QRectF(x + size * 0.36, cy - size * 0.56, bar_w, size * 0.64))
        p.drawRect(QRectF(x + size * 0.36, cy + size * 0.26, bar_w, size * 0.28))
        # 等待越久，旁侧的小心跳越亮
        p.setBrush(_with_alpha(color, 0.5 * fade * pulse))
        p.drawRect(QRectF(x + size * 0.82, cy - size * 0.10, max(1.0, size * 0.14), max(1.0, size * 0.20)))
    elif icon == "done":
        pulse = 0.82 + 0.18 * (0.5 + 0.5 * math.sin(phase * 5.2))
        pen = QPen(_with_alpha(color, 0.95 * fade * pulse), max(1.0, size * 0.17))
        pen.setCapStyle(Qt.SquareCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawLine(QPointF(x + size * 0.10, cy + size * 0.02), QPointF(x + size * 0.36, cy + size * 0.30))
        p.drawLine(QPointF(x + size * 0.36, cy + size * 0.30), QPointF(x + size * 0.86, cy - size * 0.38))
        # 小星点
        p.setPen(Qt.NoPen)
        p.setBrush(_with_alpha(color, 0.75 * fade * pulse))
        star = max(1.0, size * 0.13)
        p.drawRect(QRectF(x + size * 0.78, cy - size * 0.58, star, star))
    elif icon == "idle":
        p.setBrush(_with_alpha(color, 0.55 * fade))
        for index, width in enumerate((0.22, 0.34, 0.5)):
            p.drawRect(
                QRectF(
                    x + size * 0.10,
                    cy - size * 0.30 + index * size * 0.28,
                    size * width,
                    max(1.0, size * 0.13),
                )
            )
    elif icon == "broadcast":
        pulse = 0.70 + 0.30 * (0.5 + 0.5 * math.sin(phase * 2.8))
        p.setBrush(_with_alpha(color, 0.90 * fade * pulse))
        p.drawPolygon(
            QPolygonF(
                [
                    QPointF(x + size * 0.48, cy - size * 0.46),
                    QPointF(x + size * 0.92, cy),
                    QPointF(x + size * 0.48, cy + size * 0.46),
                    QPointF(x + size * 0.04, cy),
                ]
            )
        )
    elif icon == "offline":
        pen = QPen(_with_alpha(color, 0.9 * fade), max(1.0, size * 0.16))
        pen.setCapStyle(Qt.SquareCap)
        p.setPen(pen)
        p.drawLine(QPointF(x + size * 0.18, cy - size * 0.34), QPointF(x + size * 0.78, cy + size * 0.34))
        p.drawLine(QPointF(x + size * 0.78, cy - size * 0.34), QPointF(x + size * 0.18, cy + size * 0.34))
    else:
        p.setBrush(_with_alpha(color, 0.85 * fade))
        dot = max(1.0, size * 0.20)
        p.drawRect(QRectF(x + size * 0.38, cy - dot / 2.0, dot, dot))
    p.restore()


def draw_danmaku(
    p: QPainter,
    content: QRectF,
    lanes: object,
    t: float,
) -> None:
    """屏内滚动弹幕：机器人身后实时滚过的 agent 信息。

    每条弹幕是一块半透明 HUD 小牌：状态色前导图标 + 亮色会话名 + 柔和正文，
    状态决定图标的呼吸/闪动节奏；文字在右缘 24px 淡入、离场 24px 淡出，
    进入时从下方轻托 2px。机器人永远是主角，弹幕只压低亮度从身后流过去。
    """
    if lanes is None:
        return
    rows = getattr(lanes, "rows", None)
    if not rows:
        return
    p.save()
    p.setRenderHint(QPainter.Antialiasing, False)
    font = _cjk(danmaku_font_size(content.width()))
    p.setFont(font)
    metrics = metrics_of(font)
    lane_count = len(rows)
    line_h = metrics.height() + 5.0
    usable_top = content.top() + DANMAKU_TOP_CLEARANCE
    usable_h = content.height() - DANMAKU_TOP_CLEARANCE - DANMAKU_BOTTOM_CLEARANCE
    top = usable_top + (usable_h - lane_count * line_h) / 2.0

    for lane_index, lane in enumerate(rows):
        row_top = top + lane_index * line_h
        baseline_y = row_top + (line_h - metrics.height()) / 2.0 + metrics.ascent()
        for item in lane:
            left = content.right() - item.offset
            right = left + item.width
            if right < content.left() or left > content.right():
                continue

            # 进场：文字左缘刚过屏幕右缘，24px 淡入并轻托 2px；
            # 出场：文字右缘快出屏幕左缘，用 24px 淡出。
            fade = 1.0
            entering = False
            if right > content.right():
                fade = max(0.0, min(1.0, (content.right() - left) / 24.0))
                entering = True
            elif right < content.left() + 24.0:
                fade = max(0.0, min(1.0, (right - content.left()) / 24.0))
            if fade <= 0.02:
                continue

            icon = getattr(item, "icon", "dot") or "dot"
            head = getattr(item, "head", "") or ""
            body = getattr(item, "body", "") or ""
            if head or body:
                label = danmaku_label(head, body)
            else:
                label = getattr(item, "text", "")
            phase = t + float(getattr(item, "seed", 0.0))
            if icon == "waiting":
                pulse = 0.74 + 0.26 * (0.5 + 0.5 * math.sin(phase * 4.2))
            elif icon == "done":
                pulse = 0.86 + 0.14 * (0.5 + 0.5 * math.sin(phase * 5.2))
            elif icon == "working":
                pulse = 0.90 + 0.10 * (0.5 + 0.5 * math.sin(phase * 4.4))
            else:
                pulse = 1.0
            lift = (1.0 - fade) * 2.0 if entering else 0.0
            item_top = row_top + lift
            item_base = baseline_y + lift
            chip = QRectF(left, item_top + 0.8, item.width, line_h - 1.6)

            # 半透明状态色底板 + 左侧 1.4px 色条：在 CRT 暗底上更醒目，仍然很轻
            p.setPen(Qt.NoPen)
            p.setBrush(_with_alpha(item.color, 0.10 * fade * pulse))
            p.drawRoundedRect(chip, 2.2, 2.2)
            p.setBrush(_with_alpha(item.color, 0.62 * fade * pulse))
            p.drawRect(QRectF(left + 0.6, item_top + 1.4, 1.4, line_h - 2.8))

            icon_size = danmaku_icon_width(font)
            icon_x = left + DANMAKU_CHIP_PAD
            _draw_danmaku_icon(
                p, icon_x, item_top + line_h / 2.0, icon_size, icon, item.color, phase, fade * pulse
            )
            text_x = icon_x + icon_size + DANMAKU_ICON_GAP

            # 文字下的 1px 暗影：轻但能让 7px 字在亮场景/暖灯下也立得住
            p.setPen(_with_alpha("#000000", 0.52 * fade))
            p.drawText(QPointF(text_x + 0.6, item_base + 0.6), label)

            if head and body:
                head_color = _with_alpha(item.color, 0.96 * fade * pulse)
                body_color = _mix(item.color, "#F2EAD8", 0.58)
                body_color.setAlphaF(max(0.0, min(1.0, 0.74 * fade * pulse)))
                p.setPen(head_color)
                p.drawText(QPointF(text_x, item_base), head)
                p.setPen(body_color)
                p.drawText(
                    QPointF(text_x + metrics.horizontalAdvance(head), item_base),
                    f" · {body}",
                )
            elif head:
                p.setPen(_with_alpha(item.color, 0.94 * fade * pulse))
                p.drawText(QPointF(text_x, item_base), head)
            else:
                body_color = _mix(item.color, "#F2EAD8", 0.58)
                body_color.setAlphaF(max(0.0, min(1.0, 0.78 * fade * pulse)))
                p.setPen(body_color)
                p.drawText(QPointF(text_x, item_base), body)

            # 工作中的小光标在底板右沿一闪一闪：像正在敲字
            if icon == "working":
                blink = 0.25 + 0.75 * (0.5 + 0.5 * math.sin(phase * 7.0))
                p.setPen(Qt.NoPen)
                p.setBrush(_with_alpha(item.color, 0.70 * fade * blink))
                p.drawRect(
                    QRectF(
                        left + item.width - DANMAKU_CHIP_PAD + 0.6,
                        item_top + line_h * 0.28,
                        max(1.0, 1.2),
                        line_h * 0.44,
                    )
                )
    p.restore()


def draw_done_flash(p: QPainter, glass: QRectF, s: float, k: float) -> None:
    """整屏泛一层磷光绿：1.2 秒内衰减，眼角都能扫到。"""
    if k <= 0.01:
        return
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(Qt.NoPen)
    p.setBrush(_alpha(PHOSPHOR, 0.16 * k))
    p.drawRoundedRect(glass, 6 * s, 6 * s)
    p.restore()


def draw_done_glow(p: QPainter, box: QRectF, s: float, k: float) -> None:
    """外壳边缘泛一圈绿光：写在余光里的提示，不用盯着屏幕也能察觉。"""
    if k <= 0.01:
        return
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    body = QRectF(box.left(), box.top() + HANDLE_H * s, box.width(), box.height() - HANDLE_H * s)
    for index, width in ((0, 4.0), (1, 2.0)):
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(_alpha(PHOSPHOR, (0.22 if index else 0.12) * k), width * s))
        p.drawRoundedRect(
            body.adjusted(-index * s, -index * s, index * s, index * s), 9 * s, 9 * s
        )
    p.restore()


# ---------------------------------------------------------------- 机器人

_BODY = {
    Provider.WORKBUDDY: ("#E7C67C", "#4A3A21", "#FFF2D2"),
    Provider.HARNESS: ("#7FA8B8", "#1F2E35", "#DDEEF5"),
    Provider.GENERIC: ("#B9AE93", "#3A3327", "#F1E8D2"),
}

_STATE_ACCENT = {
    AgentState.WORKING: AMBER,
    AgentState.THINKING: "#C9A84E",
    AgentState.WAITING: HOT,
    AgentState.DONE: PHOSPHOR,
    AgentState.IDLE: DIM,
    AgentState.OFFLINE: SNOW,
}


def robot_size(unit: int) -> int:
    return 16 * unit


# 像素动画帧率：8fps 太"省电"，工作/思考时会给手臂一点更利索的节奏；
# 缓存键与 draw_robot 共用这一个值，改这里两边不会错帧。
ROBOT_FPS = 12
BLINK_PERIOD = 4.6


def blink_at(t: float, seed: float) -> bool:
    """眨眼时间：调用方与绘制端共用，缓存键里的 closed 才不会和画面不同步。"""
    return (t + seed) % BLINK_PERIOD < 0.12


# 机器人造型：ids 写进 state.json，labels 给设置页的挑选手牌用。
# 造型只管"剪影"，配色仍按 provider 走——挑了自己喜欢的形状，也还分得清
# 哪只是 WorkBuddy（米色）、哪只是 Harness（蓝色）。
SKIN_LABELS = {
    "classic": "经典",
    "round": "圆头",
    "cat": "猫耳",
    "cyclops": "独眼",
    "tv": "电视头",
    "miffy": "米菲",
}
ROBOT_SKINS = tuple(SKIN_LABELS)
DEFAULT_SKIN = "classic"


def robot_skin(value) -> str:
    """把外部存来的值收敛到已知造型：老配置文件里没有这一项就是 classic。"""
    value = str(value or "")
    return value if value in SKIN_LABELS else DEFAULT_SKIN


# 同一平台的不同会话：在平台基础造型上再叠一件小配饰，并做一点稳定偏色。
# 造型数固定为 8，调用方给同一平台的会话排 rank 时，8 个会话以内必然错开。
LOOK_VARIANTS = 8


@dataclass(frozen=True)
class RobotLook:
    """一个会话的稳定外观：平台剪影 + 小配饰 + 略微偏色后的三档配色。"""

    skin: str = DEFAULT_SKIN
    variant: int = 0
    body: str = ""
    dark: str = ""
    light: str = ""


def _tinted_color(hex_color: str, hue_shift: float, sat_shift: float, val_shift: float) -> str:
    """在 HSV 空间做小幅平移：色相 ±4°、饱和度 ±4%、明度 ±4%，色系不变。"""
    color = QColor(hex_color)
    h, s, v, _a = color.getHsvF()
    if h >= 0:
        color.setHsvF(
            (h + hue_shift) % 1.0,
            max(0.0, min(1.0, s + sat_shift)),
            max(0.0, min(1.0, v + val_shift)),
            1.0,
        )
    return color.name()


def _session_skin_pool(base_skin: str) -> tuple[str, ...]:
    """一个平台可用的造型池：选中的作为首选给两个槽位，其余五种各一槽。

    同平台不同会话从池里按会话 id 取，所以一家里可以同时冒出好几种剪影；
    首选造型仍占约三成，不会让设置里的选择形同虚设。
    """
    base = robot_skin(base_skin)
    return (base, base) + tuple(skin for skin in ROBOT_SKINS if skin != base)


def look_for_session(
    session_id: str,
    provider: Provider,
    base_skin: str = DEFAULT_SKIN,
) -> RobotLook:
    """按会话 id 生成稳定外观；同一会话每次启动都长得一样。

    剪影也从平台造型池里由 id 哈希选出：同平台多会话会混用不同剪影，
    配饰与偏色同样只由 id 决定，不随其它会话增减而变化。
    """
    digest = hashlib.sha1(str(session_id or "").encode("utf-8", "surrogatepass")).digest()
    variant = digest[0] % LOOK_VARIANTS
    pool = _session_skin_pool(base_skin)
    skin = pool[digest[4] % len(pool)]
    hue_shift = ((digest[1] % 9) - 4) / 360.0
    sat_shift = ((digest[2] % 9) - 4) / 100.0
    val_shift = ((digest[3] % 9) - 4) / 100.0
    body, dark, light = _BODY.get(provider, _BODY[Provider.GENERIC])
    return RobotLook(
        skin=skin,
        variant=variant,
        body=_tinted_color(body, hue_shift, sat_shift, val_shift),
        dark=_tinted_color(dark, hue_shift, sat_shift, val_shift),
        light=_tinted_color(light, hue_shift, sat_shift, val_shift),
    )


def _draw_look_variant(
    box,
    body: QColor,
    dark: QColor,
    light: QColor,
    accent: QColor,
    variant: int,
    hop: float,
    frame: int = 0,
) -> None:
    """在平台基础剪影上叠的小配饰。位置避开眼睛，挂在脑门/耳侧/脖子。"""
    y = hop
    if variant == 1:  # 右侧短天线
        box(13, 0 + y, 1, 1, accent)
        box(13, 1 + y, 1, 2, light)
        box(12, 2 + y, 1, 1, dark)
        # 顶端信号点轻轻闪
        if (frame // 3) % 2 == 0:
            box(14, 0 + y, 1, 1, _alpha(light.name(), 0.65))
    elif variant == 2:  # 头顶一小撮呆毛
        sway = 1 if (frame // 4) % 2 else 0
        box(4, 1 + y, 2, 1, light)
        box(5 + sway, 0 + y, 1, 1, light)
        box(6, 1 + y, 1, 1, _alpha(accent.name(), 0.8))
    elif variant == 3:  # 半透明护目镜 + 侧夹
        box(3, 3 + y, 10, 1, _alpha(accent.name(), 0.62))
        box(13, 3 + y, 1, 2, dark)
        # 一道高光沿镜片慢慢扫过去
        glint = 4 + (frame // 3) % 7
        box(glint, 3 + y, 1, 1, _alpha(light.name(), 0.55))
    elif variant == 4:  # 头戴耳机
        pulse = 0.5 + 0.5 * (0.5 + 0.5 * math.sin(frame * 0.55))
        box(1, 4 + y, 2, 4, dark)
        box(13, 4 + y, 2, 4, dark)
        box(1, 5 + y, 1, 2, _alpha(accent.name(), 0.55 + 0.35 * pulse))
        box(14, 5 + y, 1, 2, _alpha(accent.name(), 0.55 + 0.35 * pulse))
        box(3, 1 + y, 10, 1, dark)
        box(4, 0 + y, 8, 1, dark)
        box(6, 0 + y, 2, 1, _alpha(light.name(), 0.35))
    elif variant == 5:  # 贝雷帽
        tilt = 1 if (frame // 6) % 2 else 0
        box(5 + tilt, 0 + y, 6, 1, dark)
        box(4 + tilt, 1 + y, 8, 2, body)
        box(3 + tilt, 3 + y, 10, 1, accent)
        box(7 + tilt, 0 + y, 2, 1, light)
    elif variant == 6:  # 脖子上的领结
        spread = 1 if (frame // 4) % 2 else 0
        box(5 - spread, 8 + y, 2, 2, _alpha(accent.name(), 0.82))
        box(9 + spread, 8 + y, 2, 2, _alpha(accent.name(), 0.82))
        box(7, 8 + y, 2, 2, dark)
        box(7, 8 + y, 2, 1, _alpha(light.name(), 0.25))
    elif variant == 7:  # 围巾
        tail = 1 if (frame // 4) % 2 else 0
        box(4, 8 + y, 8, 1, accent)
        box(10, 9 + y, 2, 2, _alpha(accent.name(), 0.9))
        box(10 + tail, 11 + y, 2, 1, _alpha(accent.name(), 0.55))
        box(5, 8 + y, 2, 1, _alpha(light.name(), 0.18))


def draw_robot(
    p: QPainter,
    origin: QPointF,
    unit: int,
    provider: Provider,
    state: AgentState,
    t_state: float,
    t: float,
    seed: float,
    skin: str = DEFAULT_SKIN,
    *,
    look: Optional[RobotLook] = None,
) -> None:
    """在 16×16 网格上画一只机器人。所有坐标都是整数格，天然对齐像素。

    look 由会话决定：保留 provider 的基础色系与平台造型，只叠加小配饰和轻微偏色；
    不传 look 时（设置页预览、待机画面）保持平台默认形象。
    """
    if look is not None:
        body, dark, light = look.body, look.dark, look.light
        skin = robot_skin(look.skin)
        variant = look.variant
    else:
        body, dark, light = _BODY.get(provider, _BODY[Provider.GENERIC])
        variant = 0
    accent = _STATE_ACCENT.get(state, AMBER)
    body_c = QColor(body)
    dark_c = QColor(dark)
    light_c = QColor(light)
    accent_c = QColor(accent)
    skin = robot_skin(skin)

    p.save()
    p.setRenderHint(QPainter.Antialiasing, False)
    p.setRenderHint(QPainter.SmoothPixmapTransform, False)
    p.translate(origin.x(), origin.y())
    p.scale(unit, unit)

    def box(x: float, y: float, w: float, h: float, color: QColor) -> None:
        p.fillRect(QRectF(x, y, w, h), color)

    frame = int(t_state * ROBOT_FPS)
    blink = blink_at(t, seed)
    hop = 0.0
    if state is AgentState.DONE:
        # 完成时连蹦两下，整格跳，像素边缘保持利落
        phase = min(1.0, t_state / 0.65)
        hop = round(-2.2 * abs(math.sin(math.pi * 2 * phase)) * (1.0 - phase * 0.25))

    # 光环：在机器人背后，虚线随等待时间流动
    if state is AgentState.WAITING:
        pulse = 0.55 + 0.45 * (0.5 + 0.5 * math.sin(t * 2.6))
        pen = QPen(_alpha(HOT, 0.55 * pulse), 0.55)
        pen.setStyle(Qt.CustomDashLine)
        pen.setDashPattern([1.6, 1.4])
        pen.setDashOffset(-(t * 1.8) % 3.0)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(8, 8 + hop), 7.6, 7.6)
        p.setPen(Qt.NoPen)

    # 星星 + 四散的碎光：完成瞬间头顶亮起来
    if state is AgentState.DONE:
        size = 1.0 + 0.2 * math.sin(min(1.0, t_state / 3.0) * math.pi * 4)
        cx, cy = 8.0, -2.6 + hop
        box(cx - 1.5 * size, cy - 0.5, 3.0 * size, 1, accent_c)
        box(cx - 0.5, cy - 1.5 * size, 1, 3.0 * size, accent_c)
        for index, (sx, sy) in enumerate(((1.0, -0.5), (14.8, 0.5), (2.2, 4.0), (13.6, 6.2))):
            drift = (t_state * (1.3 + index * 0.17) + index * 0.41) % 1.0
            alpha = max(0.0, 0.95 * (1.0 - drift))
            color = QColor(accent if index % 2 == 0 else "#FFE7B8")
            color.setAlphaF(alpha)
            yy = sy - drift * 2.2 + hop
            box(sx, yy, 1, 1, color)
            if index % 2 == 0:
                box(sx - 1, yy, 1, 1, QColor(color.red(), color.green(), color.blue(), int(alpha * 55)))
                box(sx + 1, yy, 1, 1, QColor(color.red(), color.green(), color.blue(), int(alpha * 55)))

    # 眼睑/表情参数
    eyes_closed = state is AgentState.IDLE or blink
    look = 0
    if state is AgentState.THINKING:
        look = -1
    elif state is AgentState.WORKING:
        look = 1

    if skin == "classic":
        if provider is Provider.HARNESS:
            _draw_harness(
                p, box, body_c, dark_c, light_c, accent_c, state, frame, hop, eyes_closed
            )
        else:
            _draw_workbuddy(
                p, box, body_c, dark_c, light_c, accent_c, state, frame, hop, eyes_closed, look
            )
    else:
        _skin_draw(skin)(p, box, body_c, dark_c, light_c, accent_c, state, frame, hop, eyes_closed, look)

    if variant:
        _draw_look_variant(box, body_c, dark_c, light_c, accent_c, variant, hop, frame)

    # 思考三点：逐帧浮起，像在脑子里数拍子
    if state is AgentState.THINKING:
        step = (frame // 2) % 3
        for index in range(3):
            on = index <= step
            color = _alpha(accent, 0.95 if on else 0.22)
            bob = 1 if (frame // 2 + index) % 2 else 0
            box(6 + index * 2, -3 + hop - bob, 1, 1, color)
            if on:
                box(6 + index * 2, -3 + hop - bob, 1, 1, color)
    elif state is AgentState.WAITING:
        # 举手之外再加一枚闪烁的小“！”，从上半身外沿冒出来
        if (frame // 3) % 2 == 0:
            box(14.6, 2.0 + hop, 1, 2, accent_c)
            box(14.6, 4.6 + hop, 1, 1, _alpha(accent, 0.65))
    elif state is AgentState.IDLE:
        float_y = (t_state * 1.1) % 3.0
        alpha = max(0.0, 0.7 - float_y * 0.22)
        p.setPen(QColor(0, 0, 0, 0))
        p.setFont(_mono(2.8, bold=True))
        p.setPen(_alpha(DIM, alpha * 0.8))
        p.drawText(QRectF(9.8, -2.4 - float_y, 3, 3), Qt.AlignLeft | Qt.AlignVCenter, "z")
        p.drawText(QRectF(11.6, -4.2 - float_y, 3, 3), Qt.AlignLeft | Qt.AlignVCenter, "z")

    # 掉线：三条雪花横条
    if state is AgentState.OFFLINE:
        p.setBrush(_alpha(SNOW, 0.5))
        for index in range(3):
            width = 4 + ((frame + index * 3) % 7)
            box(4 + ((frame + index * 5) % 8), 3 + index * 4, width, 1, _alpha(SNOW, 0.45))
    p.restore()


def _draw_workbuddy(p, box, body, dark, light, accent, state, frame, hop, closed, look) -> None:
    """圆头、双圆眼、耳钮、栅格嘴——像台老式收音机。

    骨架固定为「头 1..7 / 脖子空一行 / 身体 9..12 / 腿 13..14」，
    中间那行主体留空，只在正中补一小段暗色脖子，否则头和身子会糊成一整块。
    """
    y = hop
    # 耳钮：亮面 + 底部暗边，左耳带状态灯
    box(2, 3 + y, 2, 3, body)
    box(12, 3 + y, 2, 3, body)
    box(2, 4 + y, 1, 1, _mix(body, light, 0.55))
    box(12, 4 + y, 1, 1, _mix(body, light, 0.55))
    box(2, 5 + y, 2, 1, _mix(body, dark, 0.28))
    box(12, 5 + y, 2, 1, _mix(body, dark, 0.28))
    box(2, 3 + y, 1, 1, accent if state is AgentState.WORKING else light)
    if state in (AgentState.WAITING, AgentState.DONE):
        box(13, 3 + y, 1, 1, accent)
    # 头（1px 切角模拟圆头）+ 高光/右侧阴影
    box(5, 1 + y, 6, 1, body)
    box(4, 2 + y, 8, 5, body)
    box(5, 7 + y, 6, 1, body)
    box(5, 1 + y, 2, 1, light)
    box(11, 2 + y, 1, 5, _mix(body, dark, 0.22))
    box(5, 7 + y, 6, 1, _mix(body, dark, 0.14))
    # 脸颊一点暖色
    cheek = _alpha(accent.name(), 0.32)
    box(4, 5 + y, 1, 1, cheek)
    box(11, 5 + y, 1, 1, cheek)
    # 眼睛
    if state is AgentState.DONE:
        box(5, 4 + y, 2, 1, dark)
        box(6, 3 + y, 1, 1, dark)
        box(9, 4 + y, 2, 1, dark)
        box(10, 3 + y, 1, 1, dark)
    elif state is AgentState.OFFLINE:
        for ex in (5, 9):
            box(ex, 3 + y, 1, 1, dark)
            box(ex + 1, 4 + y, 1, 1, dark)
            box(ex + 1, 3 + y, 1, 1, dark)
            box(ex, 4 + y, 1, 1, dark)
    elif closed:
        box(5, 4 + y, 2, 1, dark)
        box(9, 4 + y, 2, 1, dark)
    else:
        box(5, 3 + y, 2, 2, light)
        box(9, 3 + y, 2, 2, light)
        pupil_x = 6 if look > 0 else 5
        pupil_y = 4 if look >= 0 else 3
        box(pupil_x, pupil_y + y, 1, 1, dark)
        box(pupil_x + 4, pupil_y + y, 1, 1, dark)
        if state is AgentState.WAITING:
            box(6, 3 + y, 1, 1, _alpha(accent.name(), 0.8))
            box(10, 3 + y, 1, 1, _alpha(accent.name(), 0.8))
    # 嘴：工作专注、等待张嘴、完成笑、思考抿成一点
    if state is AgentState.DONE:
        box(6, 6 + y, 1, 1, dark)
        box(9, 6 + y, 1, 1, dark)
        box(7, 7 + y, 2, 1, dark)
    elif state is AgentState.WAITING:
        box(7, 6 + y, 2, 2, dark)
    elif state is AgentState.THINKING:
        box(7, 6 + y, 2, 1, _alpha(dark.name(), 0.7))
    else:
        box(6, 6 + y, 1, 1, dark)
        box(8, 6 + y, 1, 1, dark)
    # 身体：肩线、胸口小面板、底部暗边
    box(5, 9 + y, 6, 4, body)
    box(5, 9 + y, 6, 1, _mix(body, light, 0.45))
    box(6, 10 + y, 1, 2, _alpha("#000000", 0.12))
    box(7, 10 + y, 2, 2, _mix(body, dark, 0.45))
    blink_frame = (frame // 3) % 2 == 0 if state is AgentState.WORKING else True
    led = accent if blink_frame and state is not AgentState.IDLE else _alpha(accent.name(), 0.45)
    box(7, 10 + y, 2, 1, led)
    box(5, 12 + y, 6, 1, _mix(body, dark, 0.16))
    box(7, 8 + y, 2, 1, _mix(body, dark, 0.30))
    _draw_limbs(box, body, dark, light, state, frame, hop, 2, 12, 5, 9)


def _draw_harness(p, box, body, dark, light, accent, state, frame, hop, closed) -> None:
    """方头、单条眼槽、顶部提手——示波器语汇，和玩具感拉开距离。"""
    y = hop
    # 提手：顶面高光
    box(6, 0 + y, 4, 1, body)
    box(5, 1 + y, 1, 1, body)
    box(10, 1 + y, 1, 1, body)
    box(7, 0 + y, 2, 1, light)
    # 方头
    box(3, 2 + y, 10, 6, body)
    box(4, 2 + y, 4, 1, light)
    box(11, 3 + y, 1, 4, _mix(body, dark, 0.24))
    box(4, 7 + y, 8, 1, _mix(body, dark, 0.14))
    # 机壳角上的小螺丝
    box(3, 2 + y, 1, 1, _mix(body, dark, 0.45))
    box(12, 7 + y, 1, 1, _mix(body, dark, 0.45))
    # 眼槽
    box(4, 4 + y, 8, 2, dark)
    box(4, 4 + y, 2, 1, _alpha(light.name(), 0.12))
    box(11, 5 + y, 1, 1, _alpha(light.name(), 0.28))
    if state is AgentState.DONE:
        box(5, 5 + y, 2, 1, light)
        box(6, 4 + y, 1, 1, light)
        box(9, 5 + y, 2, 1, light)
        box(10, 4 + y, 1, 1, light)
    elif state is AgentState.OFFLINE:
        for ex in (5, 9):
            box(ex, 4 + y, 1, 1, light)
            box(ex + 1, 5 + y, 1, 1, light)
            box(ex + 1, 4 + y, 1, 1, light)
            box(ex, 5 + y, 1, 1, light)
    elif closed:
        box(5, 5 + y, 6, 1, light)
    else:
        if state is AgentState.WAITING:
            pupil_x = 7
            pupil_color = accent
        elif state is AgentState.THINKING:
            pupil_x = 5
            pupil_color = light
        else:
            scan = (frame // 3) % 3
            pupil_x = 5 + scan * 2
            pupil_color = light
        box(pupil_x, 4 + y, 2, 2, pupil_color)
        if pupil_color is not light:
            box(pupil_x, 4 + y, 1, 1, _alpha(light.name(), 0.55))
    # 脖子
    box(6, 8 + y, 4, 1, _mix(body, dark, 0.30))
    # 身体 + 散热槽 + 状态灯
    box(4, 9 + y, 8, 4, body)
    box(4, 9 + y, 8, 1, _mix(body, light, 0.35))
    box(5, 10 + y, 6, 1, _alpha("#000000", 0.22))
    box(5, 11 + y, 6, 1, _alpha(light.name(), 0.10))
    box(5, 12 + y, 6, 1, _alpha("#000000", 0.18))
    led = accent if (frame // 3) % 2 == 0 else _alpha(accent.name(), 0.4)
    box(10, 10 + y, 1, 1, led)
    _draw_limbs(box, body, dark, light, state, frame, hop, 1, 13, 4, 10, reach=0)


def _draw_limbs(
    box, body, dark, light, state, frame, hop, arm_l: float, arm_r: float,
    leg_l: float, leg_r: float, reach: int = 1,
) -> None:
    """手臂与腿：姿态随状态变，手套亮一档、鞋底压暗一格。

    横向位置必须由造型给：身子 4 格宽的手贴着身子，8 格宽的得往外挪，
    一套固定坐标画所有造型，手就会浮在半空或者长进身子里。
    reach 是「举手时往外张几格」——两格宽的手再往外挪会顶到 16 格边界。
    """
    y = hop
    hand = _mix(body, light, 0.62)

    def arm(x: float, top: float) -> None:
        box(x, top, 2, 2, body)
        box(x, top + 2, 2, 1, hand)

    if state is AgentState.WORKING:
        # 四拍打字：左右手交替，指尖像在敲东西
        tap = (frame // 3) % 4
        l_up = tap in (0, 1)
        r_up = tap in (2, 3)
        arm(arm_l, 9 + y - (1 if l_up else 0))
        arm(arm_r, 9 + y - (1 if r_up else 0))
    elif state is AgentState.WAITING:
        # 右手举起来招手：左右摆一格
        wave = 1 if (frame // 3) % 2 else 0
        arm(arm_l, 9 + y)
        arm(arm_r + wave, 5 + y)
    elif state is AgentState.DONE:
        # 举双手欢呼，两臂交错上下摆
        cheer = (frame // 4) % 2
        arm(arm_l - reach, 5 + y - cheer)
        arm(arm_r + reach, 5 + y - (1 - cheer))
    elif state is AgentState.THINKING:
        # 右手托腮，手指轻点下巴
        bob = 1 if (frame // 4) % 2 else 0
        arm(arm_l, 9 + y)
        arm(arm_r - 1, 6 + y + bob)
    elif state is AgentState.OFFLINE:
        arm(arm_l, 10 + y)
        arm(arm_r, 10 + y)
    else:
        arm(arm_l, 9 + y)
        arm(arm_r, 9 + y)

    # 腿：比身子暗、但比暗部亮一档；脚底再压暗一格，像穿了小靴子
    leg = _mix(dark, body, 0.45)
    sole = _mix(dark, body, 0.22)
    box(leg_l, 13 + y, 2, 1, leg)
    box(leg_l, 14 + y, 2, 1, sole)
    box(leg_r, 13 + y, 2, 1, leg)
    box(leg_r, 14 + y, 2, 1, sole)


def _draw_round(p, box, body, dark, light, accent, state, frame, hop, closed, look) -> None:
    """圆脑袋、单像素豆眼、胸前一盏小灯——最讨喜的一只。"""
    y = hop
    # 天线：一格杆顶着一个小球，工作时明灭
    ant = accent if state in (AgentState.WORKING, AgentState.WAITING) else light
    if state is AgentState.WORKING and (frame // 3) % 2:
        ant = _alpha(accent.name(), 0.45)
    box(8, 0 + y, 1, 1, ant)
    box(8, 1 + y, 1, 1, _mix(body, dark, 0.30))
    # 圆头：中间三行最宽、上下各收一档，10 格宽才真的"圆"得起来
    box(5, 1 + y, 6, 1, body)
    box(4, 2 + y, 8, 1, body)
    box(3, 3 + y, 10, 3, body)
    box(4, 6 + y, 8, 1, body)
    box(5, 7 + y, 6, 1, body)
    box(5, 1 + y, 2, 1, light)
    box(11, 3 + y, 1, 3, _mix(body, dark, 0.22))
    box(4, 6 + y, 1, 1, _mix(body, dark, 0.16))
    box(11, 6 + y, 1, 1, _mix(body, dark, 0.16))
    # 脸颊
    box(4, 5 + y, 1, 1, _alpha(accent.name(), 0.35))
    box(11, 5 + y, 1, 1, _alpha(accent.name(), 0.35))
    # 眼：1px 豆眼，会看向干活的方向；等待时睁大，完成弯成月牙
    if state is AgentState.DONE:
        box(5, 4 + y, 2, 1, dark)
        box(6, 3 + y, 1, 1, dark)
        box(9, 4 + y, 2, 1, dark)
        box(10, 3 + y, 1, 1, dark)
    elif state is AgentState.OFFLINE:
        for ex in (5, 9):
            for dx, dy in ((0, 0), (1, 0), (0, 1), (1, 1)):
                if dx == dy:
                    box(ex + dx, 4 + y + dy, 1, 1, dark)
                else:
                    box(ex + dx, 4 + y + dy, 1, 1, dark)
    elif closed:
        box(5, 4 + y, 2, 1, dark)
        box(9, 4 + y, 2, 1, dark)
    else:
        ex = 5 + (1 if look > 0 else (-1 if look < 0 else 0))
        height = 2 if state is AgentState.WAITING else 1
        box(ex, 4 + y, 1, height, dark)
        box(ex + 4, 4 + y, 1, height, dark)
    # 嘴：一格暖色，状态不同宽窄不同
    if state is AgentState.DONE:
        box(6, 6 + y, 1, 1, dark)
        box(9, 6 + y, 1, 1, dark)
        box(7, 7 + y, 2, 1, dark)
    elif state is AgentState.WAITING:
        box(7, 6 + y, 2, 1, dark)
    else:
        box(7, 6 + y, 2, 1, _alpha(accent, 0.65))
    # 身子：肩线亮一档，胸口一盏灯（工作时呼吸明灭）
    box(5, 9 + y, 6, 4, body)
    box(5, 9 + y, 6, 1, light)
    box(5, 12 + y, 6, 1, _mix(body, dark, 0.16))
    lamp = accent if state is not AgentState.IDLE else _alpha(accent, 0.4)
    if state is AgentState.WORKING and (frame // 3) % 2:
        lamp = _alpha(accent.name(), 0.45)
    box(7, 10 + y, 2, 1, _mix(body, dark, 0.28))
    box(7, 11 + y, 2, 1, lamp)
    _draw_limbs(box, body, dark, light, state, frame, hop, 2, 12, 5, 9)


def _draw_cat(p, box, body, dark, light, accent, state, frame, hop, closed, look) -> None:
    """方脑袋 + 两只三角耳 + 三根胡须：像只会干活的猫。"""
    y = hop
    # 耳朵：2×2 方块切掉外上角就是像素三角
    box(4, 1 + y, 2, 1, body)
    box(3, 2 + y, 2, 1, body)
    box(10, 1 + y, 2, 1, body)
    box(11, 2 + y, 2, 1, body)
    box(4, 1 + y, 1, 1, _alpha(accent, 0.55))  # 耳窝
    box(11, 1 + y, 1, 1, _alpha(accent, 0.55))
    # 头 + 高光/侧影
    box(4, 2 + y, 8, 6, body)
    box(4, 2 + y, 8, 1, light)
    box(11, 3 + y, 1, 4, _mix(body, dark, 0.22))
    box(4, 7 + y, 8, 1, _mix(body, dark, 0.14))
    # 眼：竖着的亮线，闭眼就是两条横线
    if state is AgentState.DONE:
        box(5, 5 + y, 2, 1, light)
        box(6, 4 + y, 1, 1, light)
        box(10, 5 + y, 2, 1, light)
        box(11, 4 + y, 1, 1, light)
    elif state is AgentState.OFFLINE:
        for ex in (5, 10):
            box(ex, 4 + y, 1, 1, dark)
            box(ex, 5 + y, 1, 1, dark)
            box(ex + 1, 4 + y, 1, 1, dark)
            box(ex + 1, 5 + y, 1, 1, dark)
    elif closed:
        box(5, 4 + y, 2, 1, dark)
        box(9, 4 + y, 2, 1, dark)
    else:
        box(5, 4 + y, 1, 2, light)
        box(10, 4 + y, 1, 2, light)
        if look > 0:
            box(5, 5 + y, 1, 1, dark)
            box(10, 5 + y, 1, 1, dark)
        elif look < 0:
            box(5, 4 + y, 1, 1, dark)
            box(10, 4 + y, 1, 1, dark)
    # 胡须：贴着脸颊往外两根，外端偶尔抖一下
    twitch = (frame // 10) % 2
    box(1, 4 + y, 2, 1, dark)
    box(2, 6 + y + twitch, 1, 1, dark)
    box(13, 4 + y, 2, 1, dark)
    box(12, 6 + y + twitch, 1, 1, dark)
    # 鼻子 + 小嘴
    box(7, 5 + y, 2, 1, _alpha(accent, 0.7))
    box(6, 6 + y, 1, 1, dark)
    box(8, 6 + y, 1, 1, dark)
    # 身子 + 项圈 + 小铃铛
    box(5, 9 + y, 6, 4, body)
    box(5, 9 + y, 6, 1, _alpha(accent, 0.6))
    box(5, 12 + y, 6, 1, _mix(body, dark, 0.16))
    box(7, 10 + y, 2, 1, accent if state in (AgentState.WORKING, AgentState.WAITING) else _alpha(accent, 0.45))
    _draw_limbs(box, body, dark, light, state, frame, hop, 2, 12, 5, 9)


def _draw_cyclops(p, box, body, dark, light, accent, state, frame, hop, closed, look) -> None:
    """宽眼槽、一根天线、下巴格栅：更"机器"的一只。"""
    y = hop
    ant = accent if state in (AgentState.WORKING, AgentState.WAITING) else light
    if state is AgentState.WORKING and (frame // 3) % 2:
        ant = _alpha(accent.name(), 0.45)
    box(7, 0 + y, 1, 1, ant)
    # 头：1px 切角
    box(4, 1 + y, 8, 1, body)
    box(3, 2 + y, 10, 5, body)
    box(4, 7 + y, 8, 1, body)
    box(5, 1 + y, 2, 1, light)
    box(11, 2 + y, 1, 4, _mix(body, dark, 0.22))
    box(4, 7 + y, 8, 1, _mix(body, dark, 0.14))
    # 独眼：暗槽 + 亮瞳，像一枚镜头——比"亮底暗瞳"更像只有一只眼
    box(4, 3 + y, 8, 3, dark)
    box(4, 3 + y, 2, 1, _alpha(light.name(), 0.12))
    if state is AgentState.DONE:
        box(5, 5 + y, 6, 1, light)
        box(6, 4 + y, 4, 1, light)
    elif state is AgentState.OFFLINE:
        for ex in (5, 9):
            box(ex, 4 + y, 1, 1, light)
            box(ex + 1, 5 + y, 1, 1, light)
            box(ex + 1, 4 + y, 1, 1, light)
            box(ex, 5 + y, 1, 1, light)
    elif closed:
        box(5, 4 + y, 6, 1, light)  # 眯起来：只剩一条亮缝
    else:
        if state is AgentState.WAITING:
            px = 6
            pupil = accent
        elif state is AgentState.THINKING:
            px = 5
            pupil = light
        else:
            px = 6 + ((frame // 3) % 2) * 2
            pupil = light
        box(px, 4 + y, 2, 2, pupil)
        if pupil is not light:
            box(px, 4 + y, 1, 1, _alpha(light.name(), 0.55))
        else:
            box(px, 4 + y, 1, 1, _alpha(accent.name(), 0.65))
    # 下巴格栅
    box(6, 6 + y, 1, 1, dark)
    box(8, 6 + y, 1, 1, dark)
    # 身子 + 散热槽 + 指示灯
    box(4, 9 + y, 8, 4, body)
    box(4, 9 + y, 8, 1, _mix(body, light, 0.35))
    box(5, 10 + y, 6, 1, _alpha("#000000", 0.20))
    box(5, 12 + y, 6, 1, _mix(body, dark, 0.16))
    box(10, 10 + y, 1, 1, accent if (frame // 3) % 2 == 0 else _alpha(accent.name(), 0.4))
    _draw_limbs(box, body, dark, light, state, frame, hop, 1, 13, 4, 10, reach=0)


def _draw_tv(p, box, body, dark, light, accent, state, frame, hop, closed, look) -> None:
    """电视脑袋：两根天线、一块小屏、右侧一颗旋钮。"""
    y = hop
    # 天线：顶端信号灯明灭
    tip = accent if (frame // 3) % 2 == 0 else light
    box(4, 0 + y, 1, 2, light)
    box(11, 0 + y, 1, 2, light)
    box(3, 0 + y, 1, 1, tip)
    box(12, 0 + y, 1, 1, tip)
    # 电视头 3..12：比肩膀宽一点就够，再宽手臂会像挂在脑袋上
    box(3, 2 + y, 10, 6, body)
    box(3, 2 + y, 10, 1, light)
    box(12, 3 + y, 1, 4, _mix(body, dark, 0.22))
    box(3, 7 + y, 10, 1, _mix(body, dark, 0.14))
    # 屏：暗底 + 一条反光
    box(4, 3 + y, 6, 4, dark)
    box(4, 3 + y, 6, 1, _alpha(light, 0.22))
    if state is AgentState.DONE:
        box(5, 5 + y, 2, 1, light)
        box(6, 4 + y, 1, 1, light)
        box(8, 5 + y, 2, 1, light)
        box(9, 4 + y, 1, 1, light)
    elif state is AgentState.OFFLINE:
        for ex in (5, 8):
            box(ex, 4 + y, 1, 1, light)
            box(ex + 1, 5 + y, 1, 1, light)
            box(ex + 1, 4 + y, 1, 1, light)
            box(ex, 5 + y, 1, 1, light)
    elif closed:
        box(5, 5 + y, 4, 1, light)
    else:
        eye = accent if state is AgentState.WAITING else light
        ex = 5 + (1 if look > 0 else (-1 if look < 0 else 0))
        box(ex, 4 + y, 1, 2, eye)
        box(ex + 3, 4 + y, 1, 2, eye)
    # 右侧旋钮：亮面、暗槽、暖色刻度
    box(10, 3 + y, 2, 1, light)
    box(10, 4 + y, 2, 1, _mix(body, dark, 0.25))
    box(10, 5 + y, 2, 1, _alpha(accent, 0.75))
    # 脖子 + 身子 + 通风口 + 指示灯
    box(7, 8 + y, 2, 1, dark)
    box(4, 9 + y, 8, 4, body)
    box(4, 9 + y, 8, 1, _mix(body, light, 0.35))
    box(5, 10 + y, 6, 1, _alpha("#000000", 0.18))
    box(5, 12 + y, 6, 1, _mix(body, dark, 0.16))
    box(10, 10 + y, 1, 1, accent if (frame // 3) % 2 == 0 else _alpha(accent.name(), 0.4))
    _draw_limbs(box, body, dark, light, state, frame, hop, 1, 13, 4, 10, reach=0)


def _draw_miffy(p, box, body, dark, light, accent, state, frame, hop, closed, look) -> None:
    """米菲兔：两只长耳、豆眼、× 嘴、脸颊一点红、下身一条小裙子。

    立耳把头顶一整行都占了，所以头比别的造型低一档（1..7），身子仍旧 9..12，
    脖子留一行空，才不会被耳朵压成一团。配色仍按 provider 走——米色的是只
    会干活的米菲，蓝色的是另一只，形状一样、来头还分得清。
    """
    y = hop
    ear = accent if state is AgentState.WORKING else body
    # 两只长耳：竖直 3 格，顶上加一点高光，内耳压一档暗
    box(5, 0 + y, 2, 3, ear)
    box(9, 0 + y, 2, 3, ear)
    box(5, 0 + y, 1, 1, light)
    box(9, 0 + y, 1, 1, light)
    box(6, 1 + y, 1, 2, _alpha(dark.name(), 0.18))
    box(10, 1 + y, 1, 2, _alpha(dark.name(), 0.18))
    # 圆头：中间三行最宽，上沿让位给耳朵
    box(5, 2 + y, 6, 1, body)
    box(4, 3 + y, 8, 1, body)
    box(3, 4 + y, 10, 3, body)
    box(4, 7 + y, 8, 1, body)
    box(5, 2 + y, 2, 1, light)
    box(11, 4 + y, 1, 3, _mix(body, dark, 0.20))
    box(4, 7 + y, 8, 1, _mix(body, dark, 0.14))
    # 豆眼：会看向干活的方向；完成弯成笑眼
    if state is AgentState.DONE:
        box(5, 5 + y, 2, 1, dark)
        box(6, 4 + y, 1, 1, dark)
        box(9, 5 + y, 2, 1, dark)
        box(10, 4 + y, 1, 1, dark)
    elif state is AgentState.OFFLINE:
        for ex in (5, 9):
            box(ex, 4 + y, 1, 1, dark)
            box(ex + 1, 5 + y, 1, 1, dark)
            box(ex + 1, 4 + y, 1, 1, dark)
            box(ex, 5 + y, 1, 1, dark)
    elif closed:
        box(5, 5 + y, 2, 1, dark)
        box(9, 5 + y, 2, 1, dark)
    else:
        ex = 5 + (1 if look > 0 else (-1 if look < 0 else 0))
        box(ex, 5 + y, 1, 1, dark)
        box(ex + 4, 5 + y, 1, 1, dark)
    # × 嘴：2×2 实心对角两笔，是米菲的标志性小嘴（太小了放大也认不出）
    box(5, 6 + y, 1, 1, dark)
    box(7, 6 + y, 1, 1, dark)
    box(6, 7 + y, 1, 1, dark)
    box(6, 6 + y, 1, 1, dark)
    box(8, 6 + y, 1, 1, dark)
    # 脸颊一点红
    box(3, 6 + y, 1, 1, _alpha(accent, 0.5))
    box(12, 6 + y, 1, 1, _alpha(accent, 0.5))
    # 身子：比头窄，裙摆往外张一格；肩线亮、裙摆压暗
    box(5, 9 + y, 6, 3, body)
    box(4, 12 + y, 8, 1, body)
    box(5, 9 + y, 6, 1, light)
    box(5, 11 + y, 6, 1, _mix(body, dark, 0.12))
    box(4, 12 + y, 8, 1, _mix(body, dark, 0.10))
    _draw_limbs(box, body, dark, light, state, frame, hop, 2, 12, 5, 9)

def _skin_draw(skin: str):
    """造型 → 画法。未知值退回圆头，别让配置文件里一个错字把机器人画没。"""
    return {
        "round": _draw_round,
        "cat": _draw_cat,
        "cyclops": _draw_cyclops,
        "tv": _draw_tv,
        "miffy": _draw_miffy,
    }.get(skin, _draw_round)


def draw_tape(
    p: QPainter,
    rect: QRectF,
    text: str,
    opacity: float = 1.0,
    done: bool = False,
    s: float = 1.0,
) -> None:
    """脚下的一条胶带标签：像手贴的，不像 UI 的 caption。

    完成过的会话胶带前面多一个 ✓ 并转成磷光绿——3 分钟的"我刚干完了"凭证。
    高度与字号一起跟小电脑缩放，避免 60% 机身里贴一条相对过大的胶带。
    """
    if not text or rect.height() < 6:
        return
    p.save()
    p.setRenderHint(QPainter.Antialiasing, False)
    s = max(0.45, min(2.0, float(s or 1.0)))
    height = min(rect.height(), max(7.0, 9.0 * s))
    # 按格子宽度限一下字号：8 个会话时格子只有 34~50px，
    # 不能继续跟着整个球放大，否则名字会被截成「黄…」。
    font = _cjk(min(9.0 * s, max(6.0, height * 0.92), max(6.0, rect.width() / 4.4)))
    metrics = metrics_of(font)
    max_text = max(8.0, rect.width() - 4)
    label = fit_text(text, font, max_text, metrics)
    if not label:
        p.restore()
        return
    # 完成态的 ✓ 前缀不能挤掉名字：放得下才加，放不下就只靠磷光绿表示完成。
    prefix = "✓ " if done else ""
    if prefix and metrics.horizontalAdvance(prefix + label) <= max_text:
        label = prefix + label
    width = min(rect.width() - 1, metrics.horizontalAdvance(label) + 5)
    # 坐标对齐到整数像素：小数位置会让 8px 的中文糊出彩边
    width = round(width)
    left = round(rect.center().x() - width / 2)
    top = round(rect.bottom() - height)
    tape = QRectF(left, top, width, round(height))
    p.setPen(Qt.NoPen)
    p.setBrush(_alpha(PHOSPHOR if done else "#E8DCC0", (0.22 if done else 0.13) * opacity))
    p.drawRect(QRectF(left, top, width, round(height) - 0.5))
    p.setFont(font)
    p.setPen(_alpha(PHOSPHOR if done else "#F7EDD6", (1.0 if done else 0.92) * opacity))
    baseline = round(top + (height + metrics.ascent() - metrics.descent()) / 2)
    p.drawText(QPointF(round(left + (width - metrics.horizontalAdvance(label)) / 2), baseline), label)
    p.restore()


# ---------------------------------------------------------------- 待机


def draw_standby(p: QPainter, content: QRectF, t: float, skin: str = DEFAULT_SKIN) -> None:
    """0 会话不显示空屏：一台睡着的小机器人 + 一行字。"""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, False)
    unit = max(1, int(min(content.width(), content.height()) / 26))
    cx = content.center().x() - 8 * unit
    cy = content.center().y() - 6 * unit
    p.setOpacity(0.42)
    draw_robot(
        p,
        QPointF(cx, cy),
        unit,
        Provider.WORKBUDDY,
        AgentState.IDLE,
        0.0,
        t,
        1.7,
        skin,
    )
    p.setOpacity(1.0)
    p.setFont(_mono(7.0, bold=False))
    p.setPen(_alpha(AMBER, 0.42 + 0.12 * math.sin(t * 1.4)))
    p.drawText(
        QRectF(content.left(), content.bottom() - 12, content.width(), 10),
        Qt.AlignHCenter | Qt.AlignVCenter,
        "STANDBY",
    )
    p.restore()


def draw_overflow(p: QPainter, content: QRectF, extra: int, s: float = 1.0) -> None:
    if extra <= 0:
        return
    p.save()
    p.setFont(_mono(9.0))
    p.setPen(_alpha(AMBER, 0.85))
    p.drawText(
        QRectF(content.right() - 26, content.bottom() - 12, 24, 10),
        Qt.AlignRight | Qt.AlignVCenter,
        f"+{extra}",
    )
    p.restore()


def plan_layout(
    count: int, width: float, height: float, tape_h: float
) -> Tuple[int, int, int, int, bool]:
    """选行/列与像素单元，返回 (rows, cols, unit, visible, show_tape)。

    名字是每个机器人的身份标签：名牌高度永远计入排版，优先保证可见。
    8 个会话在支持缩放范围内尽量按 2×4 全部显示；极小尺寸退回
    2×2 显示 4 个 + 溢出，仍然保留名牌，而不是用名字换更大的机器人。
    """
    if count <= 0:
        return 0, 0, 0, 0, False
    layouts = ((1, 1), (1, 2), (1, 3), (1, 4), (2, 2), (2, 3), (2, 4), (3, 3))

    def unit_for(rows: int, cols: int):
        gap_x = cell_gap(cols)
        gap_y = row_gap(rows, height)
        cell_w = (width - (cols - 1) * gap_x) / cols
        cell_h = (height - (rows - 1) * gap_y) / rows
        unit = int(min(cell_w / 16.0, (cell_h - tape_h - 3.0) / 16.0))
        if unit == 0:
            # 只有极小的 60% 档会走到这里：允许名牌贴住机器人脚边约 3px，
            # 保留 16px 的像素精灵，也保留名字。
            unit = int(min(cell_w / 16.0, (cell_h - tape_h + 3.0) / 16.0))
        return max(0, min(4, unit)), cell_w, cell_h

    def score_of(rows: int, cols: int, unit: int) -> int:
        cells = rows * cols
        return (
            unit * 1000
            - (rows + cols) * 10
            - max(0, cells - count) * 500
            - max(0, count - cells) * 400
        )

    def pick(require_all: bool, min_unit: int, layouts_wanted=None):
        best = None
        for rows, cols in (layouts_wanted or layouts):
            cells = rows * cols
            if require_all and cells < count:
                continue
            unit, _, _ = unit_for(rows, cols)
            if unit < min_unit:
                continue
            key = score_of(rows, cols, unit)
            if best is None or key > best[0]:
                best = (key, rows, cols, unit)
        return best

    # 1) 优先全部装下且至少 2 倍像素。
    chosen = pick(True, 2)
    if chosen is None and count > 4:
        # 2) 放不下全部时，2×2 显示 4 个 + 溢出，仍尽量保住 2 倍像素。
        fallback = pick(False, 2, ((2, 2),))
        if fallback is not None:
            _, rows, cols, unit = fallback
            return rows, cols, unit, min(count, rows * cols), True
    if chosen is None:
        # 3) 退让到 1 倍像素；先尽量全部装下。
        chosen = pick(True, 1)
    if chosen is None:
        fallback = pick(False, 1, ((2, 2),))
        if fallback is not None:
            _, rows, cols, unit = fallback
            return rows, cols, unit, min(count, rows * cols), True
    if chosen is None:
        return 1, 1, 1, 1, True
    _, rows, cols, unit = chosen
    return rows, cols, unit, min(count, rows * cols), True
