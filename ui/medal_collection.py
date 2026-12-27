"""把六册共 36 枚徽章画成一张可保存的收藏画片（纯本地绘制）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable, Mapping

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFontMetrics, QImage, QPainter, QPen

from core.sprite_medals import MEDAL_BOOKS, MEDAL_BY_ID, MEDALS
from ui import medal_art
from ui.sprite_card import _cjk_font, _fit_text_font


POSTER_WIDTH = 1080
POSTER_HEIGHT = 1016

_PAPER = "#FFF7E3"
_INK = "#4B3524"
_SUB = "#81664B"
_LINE = "#D9BD8D"
_GOLD = "#DFA342"


def _blend(first: str, second: str, ratio: float) -> QColor:
    a, b = QColor(first), QColor(second)
    ratio = min(1.0, max(0.0, float(ratio)))
    return QColor(
        round(a.red() * ratio + b.red() * (1.0 - ratio)),
        round(a.green() * ratio + b.green() * (1.0 - ratio)),
        round(a.blue() * ratio + b.blue() * (1.0 - ratio)),
    )


def _unlocked_at(value: Any) -> str:
    raw = str(value or "").strip()
    head = raw[:10]
    if len(head) == 10 and head[4] == "-" and head[7] == "-" and head.replace("-", "").isdigit():
        return "已点亮 · " + head.replace("-", ".")
    return "已点亮" if raw else ""


def _collection_states(achievements: Iterable[Any] | None) -> dict[str, dict[str, Any]]:
    states: dict[str, dict[str, Any]] = {}
    for item in achievements or []:
        if not isinstance(item, Mapping) or str(item.get("kind") or "") == "legacy":
            continue
        medal_id = str(item.get("id") or "")
        if medal_id not in MEDAL_BY_ID:
            continue
        unlocked = bool(item.get("unlocked"))
        previous = states.get(medal_id)
        if previous is None or (unlocked and not previous["unlocked"]):
            states[medal_id] = {"unlocked": unlocked, "at": str(item.get("at") or "")}
    return states


def medal_collection_image(
    achievements: Iterable[Any] | None,
    sprite_name: str = "",
    *,
    today: str | None = None,
) -> QImage:
    """返回一张 1080×1016 的暖纸徽章收藏画片。

    只读取六册中已知的 36 枚徽章；重复或未知记录不会把画面撑乱。
    未点亮徽章仍显示灰色真图与名字，点亮进度和每枚日期来自传入快照。
    """
    states = _collection_states(achievements)
    name = str(sprite_name or "小精灵").strip() or "小精灵"
    unlocked = sum(1 for mid in states if states[mid]["unlocked"])
    image = QImage(POSTER_WIDTH, POSTER_HEIGHT, QImage.Format_ARGB32_Premultiplied)
    image.fill(QColor("#EAD8B4"))
    p = QPainter(image)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)

    # 双层暖纸边框，像一张压在书里的拼图画片。
    p.setPen(QPen(QColor(_INK), 2))
    p.setBrush(QColor(_PAPER))
    p.drawRoundedRect(QRectF(16, 16, POSTER_WIDTH - 32, POSTER_HEIGHT - 32), 16, 16)
    p.setPen(QPen(QColor(_LINE), 1.5))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(27, 27, POSTER_WIDTH - 54, POSTER_HEIGHT - 54), 10, 10)

    p.setPen(QColor(_INK))
    p.setFont(_cjk_font(29, True))
    p.drawText(QRectF(42, 40, 760, 40), Qt.AlignLeft | Qt.AlignVCenter, "徽章画馆 · 收藏画片")
    p.setPen(QColor(_SUB))
    p.setFont(_cjk_font(13))
    subtitle = QFontMetrics(_cjk_font(13)).elidedText(
        f"{name} 的六册小徽章 · 每一枚都收着一件小事", Qt.ElideRight, 980
    )
    p.drawText(QRectF(44, 82, 980, 22), Qt.AlignLeft | Qt.AlignVCenter, subtitle)

    # 顶部总进度。
    p.setPen(QPen(QColor(_LINE), 1.5))
    p.setBrush(QColor("#EBD9B6"))
    p.drawRoundedRect(QRectF(44, 114, 992, 10), 5, 5)
    if unlocked:
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(_GOLD))
        p.drawRoundedRect(QRectF(44, 114, max(10.0, 992.0 * unlocked / len(MEDALS)), 10), 5, 5)
    p.setPen(QColor(_INK))
    p.setFont(_cjk_font(13, True))
    p.drawText(QRectF(760, 100, 276, 24), Qt.AlignRight | Qt.AlignVCenter, f"已点亮 {unlocked} / {len(MEDALS)} 枚")

    col_gap = 10.0
    col_w = (POSTER_WIDTH - 80 - col_gap * 5) / 6.0
    col_top = 143.0
    col_h = 778.0
    grid_top = col_top + 72.0
    row_h = 116.0

    for col_index, book in enumerate(MEDAL_BOOKS):
        bid = str(book["id"])
        accent = str(book.get("color") or _GOLD)
        x = 40.0 + col_index * (col_w + col_gap)
        card = QRectF(x, col_top, col_w, col_h)
        fill = _blend(accent, "#FFFAEB", 0.16)
        p.setPen(QPen(_blend(accent, _LINE, 0.48), 1.5))
        p.setBrush(fill)
        p.drawRoundedRect(card, 12, 12)

        p.setPen(QColor(_INK))
        p.setFont(_cjk_font(15, True))
        p.drawText(QRectF(x + 6, col_top + 10, col_w - 12, 25), Qt.AlignCenter, str(book.get("title") or ""))
        p.setPen(_blend(accent, _INK, 0.58))
        p.setFont(_cjk_font(10))
        p.drawText(QRectF(x + 4, col_top + 36, col_w - 8, 18), Qt.AlignCenter, str(book.get("note") or ""))
        p.setPen(QPen(_blend(accent, _PAPER, 0.63), 1.5))
        p.drawLine(int(x + 20), int(col_top + 61), int(x + col_w - 20), int(col_top + 61))

        for row_index, medal in enumerate(item for item in MEDALS if str(item.get("book") or "") == bid):
            # 版式始终按画馆目录顺序展示；徽章数据来自同一份 core 定义。
            if not isinstance(medal, Mapping):
                continue
            mid = str(medal.get("id") or "")
            if mid not in MEDAL_BY_ID:
                continue
            row_top = grid_top + row_index * row_h
            state = states.get(mid) or {"unlocked": False, "at": ""}
            is_unlocked = bool(state["unlocked"])
            art_size = 76
            art = medal_art.medal_image(mid, unlocked=is_unlocked, size=art_size)
            art_x = x + (col_w - art_size) / 2.0
            p.drawImage(QRectF(art_x, row_top + 2, art_size, art_size), art)

            p.setPen(QColor(_INK if is_unlocked else "#74695D"))
            title_font = _fit_text_font(str(medal.get("title") or ""), col_w - 12, 12, 9)
            p.setFont(title_font)
            p.drawText(QRectF(x + 6, row_top + 81, col_w - 12, 18), Qt.AlignCenter, str(medal.get("title") or ""))
            p.setPen(_blend(accent, _INK, 0.68) if is_unlocked else "#8C7C6B")
            p.setFont(_cjk_font(10))
            meta = _unlocked_at(state["at"]) if is_unlocked else "尚未点亮"
            p.drawText(QRectF(x + 4, row_top + 99, col_w - 8, 16), Qt.AlignCenter, meta)

    p.setPen(QColor(_SUB))
    p.setFont(_cjk_font(11))
    date_text = today or datetime.now().strftime("%Y.%m.%d")
    p.drawText(QRectF(44, 944, 500, 22), Qt.AlignLeft | Qt.AlignVCenter, "黄拉丁工具箱 · 徽章画馆")
    p.drawText(
        QRectF(560, 944, 480, 22), Qt.AlignRight | Qt.AlignVCenter,
        f"{name} 的收藏画片 · {date_text}",
    )
    p.end()
    return image


__all__ = ["POSTER_HEIGHT", "POSTER_WIDTH", "medal_collection_image"]
