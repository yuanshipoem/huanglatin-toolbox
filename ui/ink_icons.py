"""现代艺术馆风格的线性图标。

一套统一的细线图标：24×24 网格、圆角端点、墨色单色、无填充块面（只保留必要的
圆点）。工具箱的侧栏、卡片、标题栏、菜单与图标选择器全部走这一套，避免旧版
「渐变彩色方块 + 白色实心图」与「实心剪影」混在一起显得廉价。

- `render_icon_pixmap(name, size, color, dpr)`：按目标 DPR 直接画，文字/界面用。
- `render_tile_pixmap(name, size, fill, border, ink, dpr)`：卡片上的纸色小方片，
  同色系细发丝边框 + 墨线图形，取代原来的高饱和渐变底。
"""

from __future__ import annotations

import math
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap

STROKE = 1.65


def _line(p: QPainter, x1: float, y1: float, x2: float, y2: float) -> None:
    p.drawLine(QPointF(x1, y1), QPointF(x2, y2))


def _rect(p: QPainter, x: float, y: float, w: float, h: float, r: float = 2.0) -> None:
    p.drawRoundedRect(QRectF(x, y, w, h), r, r)


def _circle(p: QPainter, cx: float, cy: float, r: float) -> None:
    p.drawEllipse(QPointF(cx, cy), r, r)


def _dot(p: QPainter, cx: float, cy: float, r: float, color: str) -> None:
    p.save()
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawEllipse(QPointF(cx, cy), r, r)
    p.restore()


def _path(p: QPainter, points: list[tuple[float, float]], close: bool = False) -> None:
    path = QPainterPath()
    path.moveTo(*points[0])
    for x, y in points[1:]:
        path.lineTo(x, y)
    if close:
        path.closeSubpath()
    p.drawPath(path)


def draw_symbol(p: QPainter, name: str, color: str, stroke: float = STROKE) -> None:
    """在已经缩放好的 24×24 坐标系里画一个线性图标。"""
    pen = QPen(QColor(color), stroke, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    if name == "fish":
        path = QPainterPath()
        path.moveTo(3.5, 12)
        path.quadTo(8.5, 5.6, 15.2, 12)
        path.quadTo(8.5, 18.4, 3.5, 12)
        p.drawPath(path)
        _path(p, [(15.2, 12), (20.8, 7.6), (18.4, 12), (20.8, 16.4)], close=True)
        _dot(p, 7.4, 11.5, 0.95, color)

    elif name == "star":
        pts = []
        for i in range(10):
            ang = math.radians(-90 + i * 36)
            radius = 8.6 if i % 2 == 0 else 3.9
            pts.append((12 + radius * math.cos(ang), 12 + radius * math.sin(ang)))
        _path(p, pts, close=True)

    elif name == "flask":
        _line(p, 8.8, 4, 15.2, 4)
        _line(p, 10.2, 4, 10.2, 9)
        _line(p, 13.8, 4, 13.8, 9)
        path = QPainterPath()
        path.moveTo(10.2, 9)
        path.lineTo(5.4, 18.2)
        path.quadTo(4.6, 20, 6.8, 20)
        path.lineTo(17.2, 20)
        path.quadTo(19.4, 20, 18.6, 18.2)
        path.lineTo(13.8, 9)
        p.drawPath(path)
        _line(p, 7.6, 15, 16.4, 15)

    elif name == "edit":
        _path(p, [(5, 19), (6.2, 14.8), (15.6, 5.4), (18.6, 8.4), (9.2, 17.8)], close=True)
        _line(p, 13.8, 7.2, 16.8, 10.2)

    elif name == "chart":
        _line(p, 4, 4, 4, 20)
        _line(p, 4, 20, 21, 20)
        for x, y in ((8, 14.5), (12, 9.5), (16, 12.5)):
            _line(p, x, y, x, 20)

    elif name == "book":
        _rect(p, 5, 4, 14, 16, 2)
        _line(p, 9, 4, 9, 20)
        _line(p, 12, 8, 16, 8)
        _line(p, 12, 12, 16, 12)

    elif name == "book-open":
        left = QPainterPath()
        left.moveTo(12, 6.4)
        left.cubicTo(9.6, 5, 6.6, 5.4, 4, 6.6)
        left.lineTo(4, 18)
        left.cubicTo(6.6, 16.8, 9.6, 17, 12, 18.4)
        p.drawPath(left)
        right = QPainterPath()
        right.moveTo(12, 6.4)
        right.cubicTo(14.4, 5, 17.4, 5.4, 20, 6.6)
        right.lineTo(20, 18)
        right.cubicTo(17.4, 16.8, 14.4, 17, 12, 18.4)
        p.drawPath(right)
        _line(p, 12, 6.4, 12, 18.4)

    elif name == "code":
        _path(p, [(9, 7), (4.5, 12), (9, 17)])
        _path(p, [(15, 7), (19.5, 12), (15, 17)])
        _line(p, 13, 5.5, 11, 18.5)

    elif name == "bolt":
        _path(p, [(13, 3), (6.5, 13), (11.5, 13), (10.5, 21), (17.5, 10.5), (12.5, 10.5)], close=True)

    elif name == "info":
        _circle(p, 12, 12, 8.5)
        _line(p, 12, 11, 12, 17)
        _dot(p, 12, 7.8, 0.95, color)

    elif name == "wrench":
        p.drawArc(QRectF(3.5, 3, 11, 11), 90 * 16, 260 * 16)
        _line(p, 5.0, 6.5, 7.6, 8.2)
        _line(p, 7.6, 13.2, 10.2, 14.6)
        _line(p, 11.5, 12.5, 20.5, 19.5)

    elif name == "grid":
        for x, y in ((4, 4), (13, 4), (4, 13), (13, 13)):
            _rect(p, x, y, 7, 7, 1.8)

    elif name == "folder":
        path = QPainterPath()
        path.moveTo(3.5, 7)
        path.lineTo(3.5, 18)
        path.lineTo(20.5, 18)
        path.lineTo(20.5, 8.5)
        path.lineTo(11, 8.5)
        path.lineTo(9, 5.8)
        path.lineTo(3.5, 5.8)
        path.closeSubpath()
        p.drawPath(path)

    elif name == "monitor":
        _rect(p, 3, 4, 18, 12.5, 2)
        _line(p, 12, 16.5, 12, 20)
        _line(p, 8, 20, 16, 20)

    elif name == "network":
        _circle(p, 12, 5.5, 2.3)
        _circle(p, 5.5, 18, 2.3)
        _circle(p, 18.5, 18, 2.3)
        _line(p, 10.6, 7.5, 6.6, 15.9)
        _line(p, 13.4, 7.5, 17.4, 15.9)
        _line(p, 7.8, 18, 16.2, 18)

    elif name == "heart":
        path = QPainterPath()
        path.moveTo(12, 20)
        path.cubicTo(4.5, 14.5, 4, 8.5, 7.5, 6.5)
        path.cubicTo(9.7, 5.2, 11.4, 6.3, 12, 8)
        path.cubicTo(12.6, 6.3, 14.3, 5.2, 16.5, 6.5)
        path.cubicTo(20, 8.5, 19.5, 14.5, 12, 20)
        p.drawPath(path)

    elif name == "plus":
        _line(p, 12, 4.5, 12, 19.5)
        _line(p, 4.5, 12, 19.5, 12)

    elif name == "minus":
        _line(p, 5, 12, 19, 12)

    elif name == "square":
        _rect(p, 5.5, 5.5, 13, 13, 2)

    elif name == "restore":
        _rect(p, 4, 8, 11, 11, 2)
        _path(p, [(8, 8), (8, 5), (20, 5), (20, 17), (17, 17)])

    elif name == "close":
        _line(p, 6, 6, 18, 18)
        _line(p, 18, 6, 6, 18)

    elif name == "search":
        _circle(p, 10.5, 10.5, 6.5)
        _line(p, 15.2, 15.2, 20, 20)

    elif name == "clear":
        _circle(p, 12, 12, 8)
        _line(p, 9, 9, 15, 15)
        _line(p, 15, 9, 9, 15)

    elif name == "sun":
        _circle(p, 12, 12, 3.8)
        for angle in range(0, 360, 45):
            rad = math.radians(angle)
            _line(
                p,
                12 + 6.6 * math.cos(rad),
                12 + 6.6 * math.sin(rad),
                12 + 9.2 * math.cos(rad),
                12 + 9.2 * math.sin(rad),
            )

    elif name == "drop":
        path = QPainterPath()
        path.moveTo(12, 3.5)
        path.cubicTo(12, 3.5, 6.5, 10, 6.5, 14)
        path.cubicTo(6.5, 17.5, 9, 20, 12, 20)
        path.cubicTo(15, 20, 17.5, 17.5, 17.5, 14)
        path.cubicTo(17.5, 10, 12, 3.5, 12, 3.5)
        p.drawPath(path)

    elif name == "moon":
        path = QPainterPath()
        path.moveTo(15.4, 4.4)
        path.cubicTo(10.6, 5.4, 7.4, 9.1, 7.4, 13.4)
        path.cubicTo(7.4, 17.4, 10.4, 20, 14.5, 19.5)
        path.cubicTo(11.4, 17.6, 10.2, 15, 10.6, 12.1)
        path.cubicTo(11.1, 8.9, 12.9, 6.5, 15.4, 4.4)
        path.closeSubpath()
        p.drawPath(path)

    elif name == "arrow":
        _path(p, [(9, 5), (16, 12), (9, 19)])

    elif name == "launch":
        _path(p, [(5, 9), (5, 19), (15, 19), (15, 15)])
        _line(p, 10, 14, 19, 5)
        _path(p, [(14, 5), (19, 5), (19, 10)])

    elif name == "trash":
        _line(p, 5, 7, 19, 7)
        _path(p, [(9, 7), (9, 4.5), (15, 4.5), (15, 7)])
        _path(p, [(6.5, 7), (7.6, 20), (16.4, 20), (17.5, 7)])
        _line(p, 10.4, 10.5, 10.7, 16.5)
        _line(p, 13.6, 10.5, 13.3, 16.5)

    elif name == "up":
        _line(p, 12, 19, 12, 5)
        _path(p, [(6, 11), (12, 5), (18, 11)])

    elif name == "down":
        _line(p, 12, 5, 12, 19)
        _path(p, [(6, 13), (12, 19), (18, 13)])

    elif name == "lock":
        _rect(p, 5.5, 10.5, 13, 9.5, 2)
        path = QPainterPath()
        path.moveTo(8.5, 10.5)
        path.lineTo(8.5, 8)
        path.cubicTo(8.5, 5.8, 10, 4.5, 12, 4.5)
        path.cubicTo(14, 4.5, 15.5, 5.8, 15.5, 8)
        path.lineTo(15.5, 10.5)
        p.drawPath(path)
        _dot(p, 12, 15.2, 1.0, color)

    elif name == "palette":
        _circle(p, 12, 12, 8.5)
        _dot(p, 8.6, 9, 1.0, color)
        _dot(p, 13, 7.8, 1.0, color)
        _dot(p, 15.2, 12, 1.0, color)
        _dot(p, 10.8, 15.6, 1.0, color)

    elif name == "chip":
        _rect(p, 6.5, 6.5, 11, 11, 2)
        _rect(p, 9.8, 9.8, 4.4, 4.4, 1)
        for c in (9.5, 14.5):
            _line(p, c, 3.5, c, 6.5)
            _line(p, c, 17.5, c, 20.5)
            _line(p, 3.5, c, 6.5, c)
            _line(p, 17.5, c, 20.5, c)

    elif name == "gear":
        _circle(p, 12, 12, 6.2)
        _circle(p, 12, 12, 2.4)
        for angle in range(0, 360, 45):
            rad = math.radians(angle)
            _line(
                p,
                12 + 6.2 * math.cos(rad),
                12 + 6.2 * math.sin(rad),
                12 + 8.5 * math.cos(rad),
                12 + 8.5 * math.sin(rad),
            )

    elif name == "refresh":
        rect = QRectF(4.5, 4.5, 15, 15)
        p.drawArc(rect, 30 * 16, 300 * 16)
        e = math.radians(-30)
        ex = 12 + 7.5 * math.cos(e)
        ey = 12 - 7.5 * math.sin(e)
        tx = -math.sin(e)
        ty = -math.cos(e)
        _line(p, ex - tx * 2.4 + ty * 1.4, ey - ty * 2.4 - tx * 1.4, ex, ey)
        _line(p, ex + tx * 1.0 + ty * 2.6, ey + ty * 1.0 - tx * 2.6, ex, ey)

    elif name == "layers":
        _path(p, [(12, 3.4), (20.5, 8), (12, 12.6), (3.5, 8)], close=True)
        _path(p, [(3.5, 12), (12, 16.6), (20.5, 12)])
        _path(p, [(3.5, 16), (12, 20.6), (20.5, 16)])

    elif name == "atom":
        for angle in (0, 60):
            p.save()
            p.translate(12, 12)
            p.rotate(angle)
            p.drawEllipse(QRectF(-9, -3.4, 18, 6.8))
            p.restore()
        _dot(p, 12, 12, 1.1, color)

    elif name == "sparkle":
        path = QPainterPath()
        path.moveTo(12, 3.5)
        path.quadTo(13.3, 10.7, 20.5, 12)
        path.quadTo(13.3, 13.3, 12, 20.5)
        path.quadTo(10.7, 13.3, 3.5, 12)
        path.quadTo(10.7, 10.7, 12, 3.5)
        path.closeSubpath()
        p.drawPath(path)
        _dot(p, 19, 5.5, 1.0, color)

    elif name == "image":
        _rect(p, 3.5, 4.5, 17, 15, 2.4)
        _circle(p, 7.6, 9, 1.2)
        _path(p, [(4.2, 16.5), (9, 12), (12.5, 15), (16, 11.6), (20.2, 15.5)])

    elif name == "tower":
        _rect(p, 6.5, 3, 11, 18, 2)
        _line(p, 9, 7, 15, 7)
        _line(p, 9, 9.5, 15, 9.5)
        _dot(p, 12, 17, 0.95, color)

    elif name == "gpu":
        _rect(p, 4, 6.5, 16.5, 9, 1.8)
        _circle(p, 10, 11, 2.6)
        _line(p, 15.5, 11, 17.5, 11)
        _path(p, [(5, 15.5), (7, 19), (4, 19)])

    elif name == "drive":
        _rect(p, 3.5, 7, 17, 10.5, 2)
        _dot(p, 6.6, 15.2, 0.95, color)
        _line(p, 10, 15.2, 18, 15.2)
        _line(p, 6.5, 9.5, 18, 9.5)

    elif name == "sound":
        _path(p, [(4, 9.5), (8, 9.5), (13, 5.5), (13, 18.5), (8, 14.5), (4, 14.5)], close=True)
        p.drawArc(QRectF(14.5, 8.5, 6, 7), -65 * 16, 130 * 16)

    elif name == "battery":
        _rect(p, 3.5, 8, 15, 8.5, 2)
        _line(p, 19.5, 10.8, 21, 10.8)
        _line(p, 21, 10.8, 21, 13.7)
        _line(p, 6, 12.2, 12, 12.2)

    elif name == "clock":
        _circle(p, 12, 12, 8.5)
        _line(p, 12, 7.5, 12, 12)
        _line(p, 12, 12, 15.5, 14)

    elif name == "pin":
        # 图钉：平头 + 收腰 + 针尖 + 横向卡口
        _line(p, 8, 4.2, 16, 4.2)
        _line(p, 10, 4.2, 11.4, 12)
        _line(p, 14, 4.2, 12.6, 12)
        _line(p, 7.6, 12, 16.4, 12)
        _line(p, 12, 12, 12, 20.2)

    else:
        _rect(p, 4, 4, 16, 16, 3)


@lru_cache(maxsize=512)
def render_icon_pixmap(name: str, size: int, color: str, dpr: float) -> QPixmap:
    """按目标 DPR 直接绘制线性图标。

    结果按（名称、尺寸、颜色、DPR）缓存；QColor 与 DPR 都参与 key，切主题或
    换屏幕后会自然拿到新位图。调用方只读这份 pixmap，不要原地修改它。
    """
    px = max(1, int(round(size * dpr)))
    pixmap = QPixmap(px, px)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.scale(px / 24.0, px / 24.0)
    draw_symbol(painter, name, color)
    painter.end()
    pixmap.setDevicePixelRatio(dpr)
    return pixmap


@lru_cache(maxsize=256)
def render_tile_pixmap(
    name: str,
    size: int,
    fill: str,
    border: str,
    ink: str,
    dpr: float,
) -> QPixmap:
    """卡片图标：纸色圆角小片 + 细发丝边框 + 墨线图形，无彩色渐变。

    同样按全部绘制参数缓存，卡片悬停重绘时不会每帧重画图标。
    """
    px = max(1, int(round(size * dpr)))
    pixmap = QPixmap(px, px)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.scale(px / 52.0, px / 52.0)

    painter.setPen(QPen(QColor(border), 1.0))
    painter.setBrush(QColor(fill))
    painter.drawRoundedRect(QRectF(1.0, 1.0, 50.0, 50.0), 13.0, 13.0)

    painter.setPen(Qt.NoPen)
    painter.setBrush(Qt.NoBrush)
    painter.save()
    painter.translate(13.0, 13.0)
    painter.scale(26.0 / 24.0, 26.0 / 24.0)
    draw_symbol(painter, name, ink, stroke=1.55)
    painter.restore()
    painter.end()
    pixmap.setDevicePixelRatio(dpr)
    return pixmap
