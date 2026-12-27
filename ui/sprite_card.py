"""把小精灵的成长与日记导出成可分享的像素风卡片（纯本地绘制）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QPen

from core.sprite_medals import MEDAL_BY_ID
from ui import medal_art, sprite_art


_WARM_BG = "#F7E9CC"
_WARM_PAPER = "#FFF7E3"
_WARM_INK = "#4B3524"
_WARM_SUB = "#8B6C4D"
_WARM_LINE = "#D7B98A"
_WARM_GOLD = "#E8AE4A"
_WARM_GREEN = "#709562"
_WARM_DEEP_GREEN = "#3F5C3A"


def _cjk_font(size: int, bold: bool = False) -> QFont:
    font = QFont("Microsoft YaHei UI")
    font.setPixelSize(max(9, int(size)))
    if bold:
        font.setBold(True)
    return font


def _fit_text_font(text: str, max_width: float, preferred: int, minimum: int) -> QFont:
    """标题放不下时逐级收字号，而不是裁掉用户自己取的名字。"""
    limit = max(1, int(max_width))
    for size in range(int(preferred), int(minimum) - 1, -1):
        font = _cjk_font(size, True)
        if QFontMetrics(font).horizontalAdvance(text) <= limit:
            return font
    return _cjk_font(int(minimum), True)


def _pixel_panel(p: QPainter, rect: QRectF, fill: str, border: str, cut: float = 10.0) -> None:
    """画一个带像素切角的外框。"""
    path = QPainterPath_poly(rect, cut)
    p.setPen(QPen(QColor(border), 2))
    p.setBrush(QColor(fill))
    p.drawPath(path)


def QPainterPath_poly(rect: QRectF, cut: float):
    from PySide6.QtGui import QPainterPath

    c = min(cut, rect.width() / 4, rect.height() / 4)
    path = QPainterPath()
    path.moveTo(rect.left() + c, rect.top())
    path.lineTo(rect.right() - c, rect.top())
    path.lineTo(rect.right() - c, rect.top() + c)
    path.lineTo(rect.right(), rect.top() + c)
    path.lineTo(rect.right(), rect.bottom() - c)
    path.lineTo(rect.right() - c, rect.bottom() - c)
    path.lineTo(rect.right() - c, rect.bottom())
    path.lineTo(rect.left() + c, rect.bottom())
    path.lineTo(rect.left() + c, rect.bottom() - c)
    path.lineTo(rect.left(), rect.bottom() - c)
    path.lineTo(rect.left(), rect.top() + c)
    path.lineTo(rect.left() + c, rect.top() + c)
    path.closeSubpath()
    return path


def _progress_bar(p: QPainter, rect: QRectF, progress: float, fill: str = _WARM_GOLD) -> None:
    p.setPen(QPen(QColor(_WARM_LINE), 2))
    p.setBrush(QColor("#EAD7B5"))
    p.drawRect(rect)
    value = max(0.0, min(1.0, float(progress or 0.0)))
    if value > 0:
        inner = rect.adjusted(3, 3, -3, -3)
        inner.setWidth(inner.width() * value)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(fill))
        p.drawRect(inner)
    # 像素分段刻度
    p.setPen(QPen(QColor("#CBAE82"), 1))
    for i in range(1, 10):
        x = rect.left() + rect.width() * i / 10.0
        p.drawLine(QPointF(x, rect.top() + 2), QPointF(x, rect.bottom() - 2))


def _draw_sprite(p: QPainter, rect: QRectF, level: int) -> None:
    canvas = sprite_art._build_canvas(max(1, min(6, int(level or 1))), False)
    grid = 20.0
    unit = min(rect.width() / (grid + 2.0), rect.height() / (grid + 2.0))
    ox = rect.center().x() - (grid * unit) / 2.0
    oy = rect.center().y() - (grid * unit) / 2.0
    sprite_art._render_canvas(p, ox, oy, unit, canvas)


def _recent_unlocked_badges(achievements: Any, *, limit: int = 3) -> List[Tuple[str, Dict[str, Any]]]:
    """按点亮时间倒序取最近有手绘图可展示的徽章；旧式重复记录取较晚那条。"""
    recent: Dict[str, Dict[str, Any]] = {}
    if not isinstance(achievements, (list, tuple)):
        return []
    for item in achievements:
        if not isinstance(item, dict) or not item.get("unlocked"):
            continue
        medal_id = str(item.get("id") or "")
        if medal_id not in MEDAL_BY_ID:
            continue
        previous = recent.get(medal_id)
        if previous is None or str(item.get("at") or "") > str(previous.get("at") or ""):
            recent[medal_id] = item
    return sorted(recent.items(), key=lambda pair: str(pair[1].get("at") or ""), reverse=True)[:limit]


def growth_card_image(
    snapshot: Dict[str, Any],
    name: str = "",
    *,
    width: int = 720,
    height: int = 450,
) -> QImage:
    """生成“我的小精灵成长卡”PNG 图像。"""
    snapshot = snapshot or {}
    sprite_name = str(name or "小精灵").strip() or "小精灵"
    stage = snapshot.get("stage") or {}
    level = int(stage.get("level", 1) or 1)
    stage_name = str(stage.get("stage_name") or "")
    image = QImage(int(width), int(height), QImage.Format_ARGB32_Premultiplied)
    image.fill(QColor(_WARM_BG))
    p = QPainter(image)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)

    # 背景点阵，增加绘本纸张的颗粒感。
    p.setPen(QColor("#EAD9B9"))
    for y in range(8, height, 16):
        for x in range(8, width, 16):
            if (x // 16 + y // 16) % 3 == 0:
                p.drawPoint(x, y)

    frame = QRectF(12, 12, width - 24, height - 24)
    _pixel_panel(p, frame, _WARM_PAPER, _WARM_INK, cut=16)

    # 左侧：小精灵展示卡。
    stage_rect = QRectF(34, 36, 250, 250)
    _pixel_panel(p, stage_rect, "#DCEAD0", _WARM_DEEP_GREEN, cut=12)
    p.setPen(QPen(QColor(_WARM_DEEP_GREEN), 2))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QRectF(74, 210, 170, 34))
    _draw_sprite(p, QRectF(58, 58, 206, 190), level)

    level_rect = QRectF(46, 248, 110, 28)
    _pixel_panel(p, level_rect, _WARM_GOLD, _WARM_INK, cut=6)
    p.setPen(QColor(_WARM_INK))
    p.setFont(_cjk_font(14, True))
    p.drawText(level_rect, Qt.AlignCenter, f"Lv.{level} · {stage_name}")

    # 右侧：文字与统计。
    left = 310.0
    p.setPen(QColor(_WARM_SUB))
    p.setFont(_cjk_font(13))
    p.drawText(QRectF(left, 34, width - left - 34, 22), Qt.AlignLeft | Qt.AlignVCenter, "小精灵成长卡")
    p.setPen(QColor(_WARM_INK))
    title_text = f"{sprite_name}的成长记录"
    title_width = width - left - 34
    p.setFont(_fit_text_font(title_text, title_width, 28, 16))
    p.drawText(QRectF(left, 58, title_width, 40), Qt.AlignLeft | Qt.AlignVCenter, title_text)

    total_xp = int(snapshot.get("total_xp", 0) or 0)
    next_name = str(stage.get("stage_next_name") or "")
    next_text = f"下一阶段：{next_name}" if next_name else "已经是最终形态啦"
    p.setFont(_cjk_font(13))
    p.setPen(QColor(_WARM_SUB))
    p.drawText(QRectF(left, 104, width - left - 34, 22), Qt.AlignLeft | Qt.AlignVCenter, f"经验 {total_xp}  ·  {next_text}")
    _progress_bar(p, QRectF(left, 132, width - left - 34, 22), float(stage.get("progress", 0.0) or 0.0))

    docs_words = int(snapshot.get("docs_words", 0) or 0)
    today_words = int(snapshot.get("today_words", 0) or 0)
    streak = snapshot.get("streak") or {}
    streak_days = int(streak.get("current", streak.get("days", 0)) or 0)
    focus = snapshot.get("focus") or {}
    focus_minutes = int(focus.get("today_minutes", 0) or 0)
    bond = snapshot.get("bond_level") or {}
    bond_name = str(bond.get("name") or bond.get("label") or "") or "初识"
    achievements = snapshot.get("achievements") or []
    unlocked = sum(1 for item in achievements if isinstance(item, dict) and item.get("unlocked"))
    # 成长卡不只写「成就 8/36」：把最近点亮的几枚真图也留下来作纪念。
    recent_badges = _recent_unlocked_badges(achievements)

    stats = [
        ("累计字数", f"{docs_words:,}"),
        ("今日字数", f"{today_words:,}"),
        ("连续写作", f"{streak_days} 天"),
        ("今日专注", f"{focus_minutes} 分钟"),
        ("默契", bond_name),
        ("成就", f"{unlocked}/{len(achievements)}"),
    ]
    start_x = left
    start_y = 176.0
    card_w = (width - left - 34 - 12) / 2.0
    card_h = 56.0
    for index, (label, value) in enumerate(stats):
        col = index % 2
        row = index // 2
        x = start_x + col * (card_w + 12)
        y = start_y + row * (card_h + 10)
        rect = QRectF(x, y, card_w, card_h)
        _pixel_panel(p, rect, "#F8EED8", _WARM_LINE, cut=6)
        p.setPen(QColor(_WARM_SUB))
        p.setFont(_cjk_font(11))
        p.drawText(rect.adjusted(10, 6, -8, -26), Qt.AlignLeft | Qt.AlignVCenter, label)
        p.setPen(QColor(_WARM_INK))
        p.setFont(_cjk_font(18, True))
        p.drawText(rect.adjusted(10, 22, -8, -4), Qt.AlignLeft | Qt.AlignVCenter, value)

    # 左下角的收藏架：最近点亮的最多三枚徽章，让图片也被带进成长卡。
    p.setPen(QColor(_WARM_SUB))
    p.setFont(_cjk_font(11, True))
    p.drawText(QRectF(36, 291, 240, 20), Qt.AlignLeft | Qt.AlignVCenter, "最近点亮的徽章")
    if recent_badges:
        for index, (medal_id, _state) in enumerate(recent_badges):
            row_y = 313 + index * 37
            badge = medal_art.medal_image(medal_id, unlocked=True, size=36)
            p.drawImage(QRectF(36, row_y, 36, 36), badge)
            title = str(MEDAL_BY_ID[medal_id].get("title") or "小徽章")
            title_font = _cjk_font(11, True)
            p.setFont(title_font)
            p.setPen(QColor(_WARM_INK))
            title_text = QFontMetrics(title_font).elidedText(title, Qt.ElideRight, 196)
            p.drawText(QRectF(80, row_y, 204, 36), Qt.AlignLeft | Qt.AlignVCenter, title_text)
    else:
        empty_rect = QRectF(36, 313, 244, 86)
        _pixel_panel(p, empty_rect, "#F8EED8", _WARM_LINE, cut=6)
        p.setPen(QColor(_WARM_SUB))
        p.setFont(_cjk_font(11))
        p.drawText(empty_rect, Qt.AlignCenter, "第一枚徽章还在路上")

    p.setPen(QColor(_WARM_SUB))
    p.setFont(_cjk_font(11))
    today_text = datetime.now().strftime("%Y.%m.%d")
    p.drawText(QRectF(left, height - 48, width - left - 34, 18), Qt.AlignRight | Qt.AlignVCenter, f"记录于 {today_text}")
    p.end()
    return image


def _postcard_metrics(width: int, height: int, body: str) -> tuple[int, int, int]:
    """Returns (card_height, body_width, body_height) for the postcard body."""
    body_width = max(1, int(width) - 196)
    body_flags = Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap
    measured = QFontMetrics(_cjk_font(15)).boundingRect(
        QRect(0, 0, body_width, 100_000), body_flags, body
    ).height()
    body_height = max(1, int(measured))
    card_height = max(int(height), 128 + body_height + 88 + 18)
    return card_height, body_width, body_height


def postcard_image(
    entry: Dict[str, Any],
    name: str = "",
    *,
    width: int = 640,
    height: int = 380,
) -> QImage:
    """把一篇日记或每周来信画成明信片风格的 PNG。"""
    entry = entry or {}
    sprite_name = str(name or entry.get("sprite_name") or "小精灵")
    is_week = str(entry.get("kind") or "") == "week"
    tone = "#F2E7C8" if is_week else "#FBF0D6"
    title = str(entry.get("title") or ("每周来信" if is_week else "今天的日记"))
    body = str(entry.get("body") or "")
    date_text = str(entry.get("week_start") or entry.get("date") or "")
    stamp = str(entry.get("stamp") or sprite_name)

    # 周信常常比日记长：先按正文实际占用的高度给卡片留足空间，
    # 免得最后几段被日期和落款盖住。短日记仍保持原来的 640×380。
    body_top = 128
    height, body_width, body_text_height = _postcard_metrics(width, height, body)

    image = QImage(int(width), int(height), QImage.Format_ARGB32_Premultiplied)
    image.fill(QColor("#E7D5B4"))
    p = QPainter(image)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)

    frame = QRectF(14, 14, width - 28, height - 28)
    _pixel_panel(p, frame, tone, _WARM_INK, cut=14)
    p.setPen(QPen(QColor(_WARM_GOLD), 2, Qt.DashLine))
    p.setBrush(Qt.NoBrush)
    p.drawRect(QRectF(28, 28, width - 56, height - 56))

    p.setPen(QColor(_WARM_SUB))
    p.setFont(_cjk_font(13, True))
    p.drawText(QRectF(48, 46, 260, 22), Qt.AlignLeft | Qt.AlignVCenter, "小精灵来信" if is_week else "小精灵日记")
    p.setPen(QColor(_WARM_INK))
    title_width = width - 190
    p.setFont(_fit_text_font(title, title_width, 24, 16))
    p.drawText(QRectF(48, 72, title_width, 38), Qt.AlignLeft | Qt.AlignVCenter, title)

    # 右上角的邮票与邮戳。
    stamp_rect = QRectF(width - 132, 48, 78, 86)
    _pixel_panel(p, stamp_rect, "#F8D8AB", _WARM_LINE, cut=8)
    stage_text = str(entry.get("stage_name") or "")
    p.setPen(QColor(_WARM_INK))
    stamp_font = _cjk_font(11, True)
    p.setFont(stamp_font)
    stamp_name = QFontMetrics(stamp_font).elidedText(sprite_name, Qt.ElideMiddle, int(stamp_rect.width() - 8))
    p.drawText(stamp_rect.adjusted(4, 8, -4, -40), Qt.AlignCenter, stamp_name)
    p.setPen(QColor(_WARM_SUB))
    p.setFont(_cjk_font(10))
    p.drawText(stamp_rect.adjusted(4, 44, -4, -4), Qt.AlignCenter | Qt.AlignBottom, stage_text or "陪伴中")
    p.setPen(QPen(QColor("#C98C63"), 2))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QRectF(width - 104, 94, 44, 44))

    p.setFont(_cjk_font(15))
    p.setPen(QColor(_WARM_INK))
    # 只把正文框画到实测高度，绝不借用到日期与落款所在的页脚区域。
    body_rect = QRectF(48, body_top, body_width, body_text_height)
    p.drawText(body_rect, Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap, body)

    p.setPen(QColor(_WARM_SUB))
    p.setFont(_cjk_font(11))
    p.drawText(QRectF(48, height - 88, 260, 20), Qt.AlignLeft | Qt.AlignVCenter, date_text)
    p.drawText(QRectF(48, height - 66, width - 96, 20), Qt.AlignLeft | Qt.AlignVCenter, stamp)

    p.setPen(QColor(_WARM_INK))
    signature_font = _cjk_font(12, True)
    p.setFont(signature_font)
    signature = QFontMetrics(signature_font).elidedText(f"— {sprite_name}", Qt.ElideMiddle, 132)
    p.drawText(QRectF(width - 180, height - 66, 132, 22), Qt.AlignRight | Qt.AlignVCenter, signature)
    p.end()
    return image


def save_image(image: QImage, path: str) -> bool:
    return bool(image.save(str(path)))
