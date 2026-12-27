"""成就徽章画馆：六册小收藏，把每一枚勋章真正画出来、讲清楚。"""

from __future__ import annotations

import html
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.sprite_medals import MEDAL_BOOKS, MEDAL_BY_ID, MEDALS

from . import medal_art
from .theme import RADIUS, TYPE, Theme


def _book_meta(book_id: str) -> Mapping[str, str]:
    for book in MEDAL_BOOKS:
        if book["id"] == book_id:
            return book
    return MEDAL_BOOKS[0]


def _date_text(value: Any) -> str:
    return str(value or "").replace("T", " ").strip()[:10]


def _ordered_medals(book_id: str) -> List[Dict[str, Any]]:
    return [medal for medal in MEDALS if medal["book"] == book_id]


class MedalTile(QPushButton):
    """一枚可点亮查看的勋章卡，键盘与鼠标走同一个按钮信号。"""

    moveRequested = Signal(str)

    def __init__(
        self,
        medal: Mapping[str, Any],
        colors: Mapping[str, str],
        *,
        unlocked: bool,
        unlocked_at: Any = "",
        row: int,
        col: int,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.medal_id = str(medal["id"])
        self.row = row
        self.col = col
        self._colors = colors
        self._unlocked = bool(unlocked)
        self.setObjectName("medalTile")
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumWidth(0)
        self.setFixedHeight(174)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setToolTip(f"{medal.get('title', '')}\n{medal.get('hint', '')}")
        self.setAccessibleName(f"勋章：{medal.get('title', '')}")
        self.setAccessibleDescription(
            str(medal.get("desc", "")) + ("（已点亮）" if self._unlocked else "（尚未点亮）")
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(7, 7, 7, 7)
        layout.setSpacing(1)
        self.art = QLabel()
        self.art.setObjectName("medalTileArt")
        self.art.setAlignment(Qt.AlignCenter)
        self.art.setFixedHeight(96)
        self.art.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        ratio = max(1.0, float(self.devicePixelRatioF()))
        self.art.setPixmap(
            medal_art.medal_pixmap(self.medal_id, unlocked=self._unlocked, size=96, ratio=ratio)
        )
        layout.addWidget(self.art)

        self.title = QLabel(str(medal.get("title") or "未命名勋章"))
        self.title.setObjectName("medalTileTitle")
        self.title.setAlignment(Qt.AlignCenter)
        self.title.setWordWrap(True)
        self.title.setMinimumHeight(32)
        self.title.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.title.setStyleSheet(
            f"color:{colors['text']}; background:transparent; font-size:{Theme.px(TYPE.get('small', 12))}px; "
            "font-weight:600; padding:0px;"
        )
        layout.addWidget(self.title)

        if self._unlocked:
            when = _date_text(unlocked_at)
            meta = f"已点亮 · {when[5:]}" if when else "已点亮"
            tone = colors["accent"]
        else:
            meta = "尚未点亮"
            tone = colors["muted"]
        self.meta = QLabel(meta)
        self.meta.setObjectName("medalTileMeta")
        self.meta.setAlignment(Qt.AlignCenter)
        self.meta.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.meta.setStyleSheet(
            f"color:{tone}; background:transparent; font-size:{Theme.px(TYPE.get('caption', 10))}px; padding:0px;"
        )
        layout.addWidget(self.meta)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt naming
        directions = {
            Qt.Key_Left: "left",
            Qt.Key_Right: "right",
            Qt.Key_Up: "up",
            Qt.Key_Down: "down",
        }
        if event.key() in directions:
            self.moveRequested.emit(directions[event.key()])
            event.accept()
            return
        super().keyPressEvent(event)


class MedalGallery(QWidget):
    """画馆本体；不截屏、不依赖精灵主面板，可独立放进测试与预览。"""

    medalSelected = Signal(str)
    bookSelected = Signal(str)
    exportRequested = Signal()

    def __init__(
        self,
        colors: Mapping[str, str],
        *,
        sprite_name: str = "小精灵",
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._colors = dict(colors)
        self._sprite_name = str(sprite_name or "小精灵")
        self._snapshot: Dict[str, Dict[str, Any]] = {}
        self._unknown: List[Dict[str, Any]] = []
        self._active_book = ""
        self._selected_id: Optional[str] = None
        self.book_buttons: Dict[str, QPushButton] = {}
        self.tiles: Dict[str, MedalTile] = {}
        self._grid_medals: List[Dict[str, Any]] = []
        self._button_group = QButtonGroup(self)
        self._button_group.setExclusive(True)

        self.setObjectName("medalGallery")
        self.setAttribute(Qt.WA_StyledBackground, False)
        self._build_ui()
        self.setStyleSheet(self._gallery_style())
        self.set_snapshot([], self._sprite_name)
        # 空快照只用于搭建控件，不把「第一册」当成用户的选择；带上真实徽章后再定位。
        self._active_book = ""

    # ---------------------------------------------------------------- 构造
    def _build_ui(self) -> None:
        c = self._colors
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 14)
        root.setSpacing(9)

        header = QFrame()
        header.setObjectName("medalHeaderCard")
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(14, 11, 15, 12)
        header_layout.setSpacing(5)
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        title = QLabel("◆ 徽章画馆")
        title.setObjectName("medalGalleryTitle")
        title_row.addWidget(title)
        self.collection_note = QLabel("六册 · 每册六枚")
        self.collection_note.setObjectName("medalGalleryNote")
        title_row.addWidget(self.collection_note)
        title_row.addStretch(1)
        self.summary_label = QLabel("已点亮 0/0 枚")
        self.summary_label.setObjectName("achievementSummary")
        title_row.addWidget(self.summary_label)
        self.export_button = QPushButton("收藏画片")
        self.export_button.setObjectName("medalExport")
        self.export_button.setCursor(Qt.PointingHandCursor)
        self.export_button.setFocusPolicy(Qt.StrongFocus)
        self.export_button.setToolTip("把六册 36 枚徽章保存成一张暖纸收藏画片，亮起与灰着的都会留下")
        self.export_button.setAccessibleName("导出徽章收藏画片")
        self.export_button.clicked.connect(self.exportRequested.emit)
        title_row.addWidget(self.export_button)
        header_layout.addLayout(title_row)
        self.flavour = QLabel("每一枚都收着一件小事。点开徽章，看它的来历、条件和小精灵说的话。")
        self.flavour.setObjectName("medalGalleryFlavour")
        self.flavour.setWordWrap(True)
        header_layout.addWidget(self.flavour)
        self.progress = QProgressBar()
        self.progress.setObjectName("medalProgress")
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(10)
        self.progress.setAccessibleName("勋章点亮进度")
        header_layout.addWidget(self.progress)
        root.addWidget(header)

        self.book_bar = QWidget()
        self.book_bar.setObjectName("medalBookBar")
        bar = QHBoxLayout(self.book_bar)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(5)
        for book in MEDAL_BOOKS:
            bid = book["id"]
            button = QPushButton(book["title"])
            button.setObjectName("medalBook")
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setFocusPolicy(Qt.StrongFocus)
            button.setCursor(Qt.PointingHandCursor)
            button.setToolTip(f"{book['title']}：{book['note']}")
            button.setAccessibleName(f"{book['title']}册")
            button.clicked.connect(lambda _checked=False, target=bid: self.select_book(target))
            self.book_buttons[bid] = button
            self._button_group.addButton(button)
            bar.addWidget(button, 1)
        root.addWidget(self.book_bar)

        self.book_note = QLabel("")
        self.book_note.setObjectName("medalBookNote")
        self.book_note.setWordWrap(True)
        root.addWidget(self.book_note)

        self.grid_host = QWidget()
        self.grid_host.setObjectName("medalGrid")
        self.grid_host.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(8)
        self.grid.setVerticalSpacing(8)
        for col in range(3):
            self.grid.setColumnStretch(col, 1)
        root.addWidget(self.grid_host)

        self.detail_card = QFrame()
        self.detail_card.setObjectName("medalDetailCard")
        detail = QVBoxLayout(self.detail_card)
        detail.setContentsMargins(14, 12, 15, 13)
        detail.setSpacing(7)
        top = QHBoxLayout()
        top.setSpacing(13)
        self.detail_art = QLabel()
        self.detail_art.setObjectName("medalDetailArt")
        self.detail_art.setFixedSize(144, 144)
        self.detail_art.setAlignment(Qt.AlignCenter)
        top.addWidget(self.detail_art, 0, Qt.AlignTop)

        copy = QVBoxLayout()
        copy.setSpacing(3)
        self.detail_kicker = QLabel("")
        self.detail_kicker.setObjectName("medalDetailKicker")
        copy.addWidget(self.detail_kicker)
        self.detail_title = QLabel("")
        self.detail_title.setObjectName("medalDetailTitle")
        self.detail_title.setWordWrap(True)
        copy.addWidget(self.detail_title)
        self.detail_status = QLabel("")
        self.detail_status.setObjectName("medalDetailStatus")
        copy.addWidget(self.detail_status)
        self.detail_desc = QLabel("")
        self.detail_desc.setObjectName("medalDetailDesc")
        self.detail_desc.setWordWrap(True)
        self.detail_desc.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        copy.addWidget(self.detail_desc)
        copy.addStretch(1)
        top.addLayout(copy, 1)
        detail.addLayout(top)

        self.rule = QFrame()
        self.rule.setObjectName("medalRule")
        self.rule.setFrameShape(QFrame.HLine)
        self.rule.setFixedHeight(1)
        detail.addWidget(self.rule)
        self.detail_condition = QLabel("")
        self.detail_condition.setObjectName("medalDetailCondition")
        self.detail_condition.setWordWrap(True)
        self.detail_condition.setTextFormat(Qt.RichText)
        detail.addWidget(self.detail_condition)
        self.detail_progress = QLabel("")
        self.detail_progress.setObjectName("medalDetailProgress")
        self.detail_progress.setWordWrap(True)
        detail.addWidget(self.detail_progress)
        self.detail_memory = QLabel("")
        self.detail_memory.setObjectName("medalDetailMemory")
        self.detail_memory.setWordWrap(True)
        detail.addWidget(self.detail_memory)
        self.speech = QFrame()
        self.speech.setObjectName("medalSpeech")
        speech_layout = QVBoxLayout(self.speech)
        speech_layout.setContentsMargins(11, 7, 11, 8)
        speech_layout.setSpacing(0)
        self.speech_label = QLabel("")
        self.speech_label.setObjectName("medalSpeechText")
        self.speech_label.setWordWrap(True)
        speech_layout.addWidget(self.speech_label)
        detail.addWidget(self.speech)
        root.addWidget(self.detail_card)
        root.addStretch(1)

    def _gallery_style(self) -> str:
        c = self._colors
        return f"""
            QLabel#medalGalleryTitle {{ color: {c['text']}; font-size: {Theme.px(TYPE.get('title', 18))}px; font-weight: 600; }}
            QLabel#medalGalleryNote, QLabel#medalBookNote, QLabel#medalDetailProgress,
            QLabel#medalDetailMemory {{ color: {c['muted']}; font-size: {Theme.px(TYPE.get('caption', 11))}px; }}
            QLabel#achievementSummary {{ color: {c['accent']}; font-size: {Theme.px(TYPE.get('small', 12))}px; font-weight: 600; }}
            QPushButton#medalExport {{
                background: transparent; color: {c['accent']}; border: 1px solid {c['accent']};
                border-radius: {RADIUS.get('control', 8)}px; padding: 4px 9px; min-height: 24px;
                font-size: {Theme.px(TYPE.get('small', 12))}px; font-weight: 600; }}
            QPushButton#medalExport:hover {{ background: {c['accent_soft']}; }}
            QPushButton#medalExport:focus {{ border: 2px solid {c['focus']}; padding: 3px 8px; }}
            QLabel#medalGalleryFlavour {{ color: {c['muted']}; font-size: {Theme.px(TYPE.get('small', 12))}px; }}
            QFrame#medalHeaderCard, QFrame#medalDetailCard {{
                background: {c['card']}; border: 1px solid {c['line']}; border-radius: {RADIUS.get('card', 12)}px; }}
            QFrame#medalHeaderCard {{ border-left: 3px solid {c['accent']}; }}
            QProgressBar#medalProgress {{ background: {c['track']}; border: none; border-radius: 4px; }}
            QProgressBar#medalProgress::chunk {{ background: {c['accent']}; border-radius: 4px; }}
            QPushButton#medalBook {{
                background: {c['button']}; color: {c['muted']}; border: 1px solid {c['line']};
                border-radius: {RADIUS.get('control', 8)}px; padding: 5px 5px; min-height: 26px;
                font-size: {Theme.px(TYPE.get('small', 12))}px; font-weight: 500; }}
            QPushButton#medalBook:hover {{ background: {c['button_hover']}; color: {c['text']}; }}
            QPushButton#medalBook:checked {{
                background: {c['accent_soft']}; color: {c['text']}; border: 2px solid {c['accent']};
                font-weight: 600; padding: 4px 4px; }}
            QPushButton#medalBook:focus {{ border: 2px solid {c['focus']}; }}
            QPushButton#medalTile {{
                background: {c['list_bg']}; border: 1px solid {c['list_line']}; border-radius: {RADIUS.get('control', 9)}px;
                padding: 0px; min-height: 0px; outline: 0; }}
            QPushButton#medalTile:hover {{ background: {c['list_alt']}; border-color: {c['accent']}; }}
            QPushButton#medalTile:checked {{
                background: {c['accent_soft']}; border: 2px solid {c['accent']}; }}
            QPushButton#medalTile:focus {{ border: 2px solid {c['focus']}; }}
            QLabel#medalDetailKicker {{ color: {c['accent']}; font-size: {Theme.px(TYPE.get('caption', 11))}px; font-weight: 600; }}
            QLabel#medalDetailTitle {{ color: {c['text']}; font-size: {Theme.px(TYPE.get('title', 18))}px; font-weight: 600; }}
            QLabel#medalDetailStatus {{ color: {c['muted']}; font-size: {Theme.px(TYPE.get('small', 12))}px; }}
            QLabel#medalDetailDesc {{ color: {c['text']}; font-size: {Theme.px(TYPE.get('body', 13))}px; }}
            QLabel#medalDetailCondition {{ color: {c['text']}; font-size: {Theme.px(TYPE.get('small', 12))}px; }}
            QFrame#medalRule {{ color: {c['line']}; background: {c['line']}; border: none; }}
            QFrame#medalSpeech {{
                background: {c['accent_soft']}; border: none; border-left: 3px solid {c['accent']};
                border-radius: {RADIUS.get('inner', 6)}px; }}
            QLabel#medalSpeechText {{ color: {c['text']}; font-size: {Theme.px(TYPE.get('small', 12))}px; }}
        """

    # ---------------------------------------------------------------- 数据与状态
    @property
    def active_book(self) -> str:
        return self._active_book

    @property
    def selected_id(self) -> Optional[str]:
        return self._selected_id

    @property
    def snapshot(self) -> Mapping[str, Mapping[str, Any]]:
        return self._snapshot

    def set_sprite_name(self, name: str) -> None:
        display = str(name or "小精灵").strip() or "小精灵"
        if display != self._sprite_name:
            self._sprite_name = display
            self._render_detail()

    def set_snapshot(self, achievements: Iterable[Mapping[str, Any]], sprite_name: Optional[str] = None) -> None:
        if sprite_name is not None:
            self._sprite_name = str(sprite_name or "小精灵").strip() or "小精灵"
        states: Dict[str, Dict[str, Any]] = {}
        unknown: List[Dict[str, Any]] = []
        for raw in achievements or []:
            if not isinstance(raw, Mapping):
                continue
            if str(raw.get("kind") or "") == "legacy":
                continue
            item = dict(raw)
            mid = str(item.get("id") or "")
            if mid in MEDAL_BY_ID:
                existing = states.get(mid)
                if existing is None or (bool(item.get("unlocked")) and not bool(existing.get("unlocked"))):
                    states[mid] = item
            else:
                unknown.append(item)
        self._snapshot = states
        self._unknown = unknown

        provided = list(states.values()) + unknown
        unlocked_known = sum(1 for item in states.values() if bool(item.get("unlocked")))
        unlocked_unknown = sum(1 for item in unknown if bool(item.get("unlocked")))
        unlocked = unlocked_known + unlocked_unknown
        total = len(provided)
        self.summary_label.setText(f"已点亮 {unlocked}/{total} 枚 · 六册小收藏")
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(min(max(0, unlocked), max(1, total)))
        self.progress.setAccessibleDescription(f"{unlocked}/{total}")
        self.collection_note.setText("六册 · 每册六枚")

        # 默认打开最近点亮的那一册；只点开画馆查看时，仍从第一册开始。
        if not self._active_book:
            latest = max(
                (item for item in states.values() if bool(item.get("unlocked"))),
                key=lambda item: str(item.get("at") or ""),
                default=None,
            )
            target = str(latest.get("book") or "") if latest else ""
            if target not in self.book_buttons:
                target = MEDALS[0]["book"]
            self._active_book = target
        # 只改了名字等无关状态时不重新从第一枚跳起。
        preferred = self._selected_id
        self._show_book(self._active_book, preferred=preferred)

    # ---------------------------------------------------------------- 交互
    def select_book(self, book_id: str, *, preferred: Optional[str] = None) -> None:
        if book_id not in self.book_buttons:
            return
        self._active_book = book_id
        self._show_book(book_id, preferred=preferred)
        self.bookSelected.emit(book_id)

    def select_medal(self, medal_id: str) -> None:
        medal = MEDAL_BY_ID.get(str(medal_id))
        if medal is None:
            return
        book_id = str(medal["book"])
        if book_id != self._active_book:
            self._active_book = book_id
            self._show_book(book_id, preferred=str(medal_id), emit=False)
            self.bookSelected.emit(book_id)
        else:
            self._selected_id = str(medal_id)
            self._sync_checked()
            self._render_detail()
            self.medalSelected.emit(str(medal_id))

    def _show_book(self, book_id: str, *, preferred: Optional[str] = None, emit: bool = False) -> None:
        book = _book_meta(book_id)
        self._active_book = str(book["id"])
        button = self.book_buttons.get(self._active_book)
        if button is not None and not button.isChecked():
            button.setChecked(True)
        medals = _ordered_medals(self._active_book)
        self._grid_medals = medals
        selected = str(preferred or "")
        if selected not in {str(item["id"]) for item in medals}:
            selected = ""
            latest = max(
                (self._snapshot.get(str(m["id"])) for m in medals if bool(self._snapshot.get(str(m["id"]), {}).get("unlocked"))),
                key=lambda item: str(item.get("at") or ""),
                default=None,
            )
            if latest is not None:
                selected = str(latest.get("id") or "")
            if not selected:
                first_locked = next(
                    (str(m["id"]) for m in medals if not bool(self._snapshot.get(str(m["id"]), {}).get("unlocked"))),
                    "",
                )
                selected = first_locked or str(medals[0]["id"])
        self._selected_id = selected
        self.book_note.setText(f"{book['title']} · {book['note']}")
        self._populate_grid()
        self._render_detail()
        if emit and selected:
            self.bookSelected.emit(self._active_book)

    def _populate_grid(self) -> None:
        while self.grid.count():
            item = self.grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.tiles.clear()
        for index, medal in enumerate(self._grid_medals):
            mid = str(medal["id"])
            state = self._snapshot.get(mid) or {}
            tile = MedalTile(
                medal,
                self._colors,
                unlocked=bool(state.get("unlocked")),
                unlocked_at=state.get("at") if state.get("unlocked") else "",
                row=index // 3,
                col=index % 3,
            )
            tile.clicked.connect(lambda _checked=False, target=mid: self.select_medal(target))
            tile.moveRequested.connect(lambda direction, target=mid: self._move_focus(target, direction))
            self.tiles[mid] = tile
            self.grid.addWidget(tile, index // 3, index % 3)
            tile.setChecked(mid == self._selected_id)

    def _sync_checked(self) -> None:
        for mid, tile in self.tiles.items():
            tile.setChecked(mid == self._selected_id)

    def _move_focus(self, source_id: str, direction: str) -> None:
        ids = [str(m["id"]) for m in self._grid_medals]
        if source_id not in ids:
            return
        index = ids.index(source_id)
        row, col = divmod(index, 3)
        delta = {"left": (0, -1), "right": (0, 1), "up": (-1, 0), "down": (1, 0)}[direction]
        nr, nc = row + delta[0], col + delta[1]
        if not (0 <= nr < len(ids) // 3 or nr == 0 and len(ids) < 3) or not (0 <= nc < 3):
            return
        target_index = nr * 3 + nc
        if target_index >= len(ids):
            return
        target = ids[target_index]
        self.select_medal(target)
        self.tiles[target].setFocus(Qt.TabFocusReason)

    # ---------------------------------------------------------------- 详情
    def _render_detail(self) -> None:
        medal_id = self._selected_id
        medal = MEDAL_BY_ID.get(str(medal_id))
        if medal is None:
            self.detail_title.setText("没有找到这枚徽章")
            return
        state = self._snapshot.get(str(medal_id)) or {}
        unlocked = bool(state.get("unlocked"))
        book = _book_meta(str(medal["book"]))
        ordinal = next(
            (index + 1 for index, item in enumerate(_ordered_medals(book["id"])) if item["id"] == medal_id),
            1,
        )
        ratio = max(1.0, float(self.devicePixelRatioF()))
        self.detail_art.setPixmap(
            medal_art.medal_pixmap(str(medal_id), unlocked=unlocked, size=144, ratio=ratio)
        )
        self.detail_kicker.setText(f"{book['title']} · {book['note']} · {ordinal:02d}/06")
        self.detail_title.setText(str(medal.get("title") or ""))
        when = _date_text(state.get("at"))
        self.detail_status.setText(
            f"✦ 已点亮 · 收藏于 {when}" if unlocked and when else ("✦ 已点亮" if unlocked else "◇ 尚未点亮 · 点开图章也不会跑掉")
        )
        self.detail_desc.setText(str(medal.get("desc") or ""))
        self.detail_condition.setText(
            f"<span style='color:{self._colors['accent']}; font-weight:600;'>点亮条件</span>"
            f"　{html.escape(str(medal.get('hint') or ''))}"
        )
        raw_progress = state.get("progress")
        if isinstance(raw_progress, Mapping):
            progress = str(raw_progress.get("text") or "").strip()
        else:
            progress = str(raw_progress or "").strip()
        if progress and not unlocked:
            self.detail_progress.setText(f"现在的进度 · {progress}")
            self.detail_progress.setVisible(True)
        else:
            # 已点亮时不把追踪器内部的 current/target 字典摆到用户面前。
            self.detail_progress.setVisible(False)

        memory = str(medal.get("memory") or "").strip()
        if unlocked and memory:
            self.detail_memory.setText(f"纪念册里写着：{memory}")
            self.detail_memory.setVisible(True)
        elif not unlocked:
            self.detail_memory.setText("这枚徽章还盖着灰。条件达到后，它会自己亮起来，并把那天的小事记进纪念册。")
            self.detail_memory.setVisible(True)
        else:
            self.detail_memory.setVisible(False)

        quote = str(medal.get("sprite") or "").strip()
        name = html.escape(self._sprite_name)
        if unlocked and quote:
            self.speech_label.setText(f"{name}说：“{quote}”")
            self.speech.setVisible(True)
        elif not unlocked:
            self.speech_label.setText(f"{name}说：“这枚还没亮呢。别急，我替你看着它。”")
            self.speech.setVisible(True)
        else:
            self.speech.setVisible(False)

        self.detail_card.setAccessibleName(f"{medal.get('title')}，{'已点亮' if unlocked else '尚未点亮'}")
        self.detail_card.setAccessibleDescription(str(medal.get("desc") or ""))


__all__ = ["MedalGallery", "MedalTile"]
