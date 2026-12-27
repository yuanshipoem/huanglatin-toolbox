"""徽章画馆：每一枚都有图，可点、可读、可切换，也能跟随主题和改名。"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest

from core.sprite_medals import MEDAL_BOOKS, MEDAL_BY_ID, MEDALS
from ui import medal_art
from ui.medal_gallery import MedalGallery, MedalTile
from ui.sprite_panel import _palette


def _panel(qapp):
    panel = MedalGallery(_palette(False), sprite_name="纸团")
    panel.resize(640, 900)
    return panel


def _achievement(medal_id: str, *, unlocked: bool = False, at: str = "", progress: Any = None) -> Dict[str, Any]:
    medal = MEDAL_BY_ID[medal_id]
    item: Dict[str, Any] = {
        "id": medal_id,
        "book": medal["book"],
        "title": medal["title"],
        "unlocked": unlocked,
        "at": at,
    }
    if progress is not None:
        item["progress"] = progress
    return item


def test_every_medal_has_its_own_valid_pixel_picture(qapp) -> None:
    assert len(MEDALS) == len(MEDAL_BOOKS) * 6 == len(medal_art.GLYPHS) == 36
    assert len(set(medal_art.GLYPHS.values())) == 36
    for medal in MEDALS:
        glyph = medal["glyph"]
        rows = medal_art.glyph_matrix(glyph)
        assert len(rows) == 16 and all(len(row) == 16 for row in rows)
        assert any(char != "." for row in rows for char in row)
        # 解锁时小精灵会把称号和这句原话放在同一个气泡里，名字和台词都要完整。
        announcement = f"新徽章「{medal['title']}」点亮了！{medal['sprite']}"
        assert len(announcement) <= 56

    seen: set[bytes] = set()
    for medal in MEDALS:
        unlocked = medal_art.medal_image(medal["id"], unlocked=True, size=96)
        locked = medal_art.medal_image(medal["id"], unlocked=False, size=96)
        assert not unlocked.isNull() and unlocked.size().width() == unlocked.size().height() == 96
        rgb = unlocked.convertToFormat(QImage.Format.Format_RGB32)
        stone = locked.convertToFormat(QImage.Format.Format_RGB32)
        assert rgb.bits() != stone.bits()
        # 图案有墨、纸、亮、装饰等多种颜色，不是一颗星换颜色。
        colors = {
            unlocked.pixelColor(x, y).rgba()
            for y in range(0, unlocked.height(), 3)
            for x in range(0, unlocked.width(), 3)
            if unlocked.pixelColor(x, y).alpha() > 0
        }
        assert len(colors) >= 8
        seen.add(bytes(unlocked.constBits()))
    assert len(seen) == 36
    # 锁定态不是空白：徽章形体仍在，只是换成石色并多了一枚锁。
    locked = medal_art.medal_image("first_dot", unlocked=False, size=96)
    opaque = sum(1 for y in range(96) for x in range(96) if locked.pixelColor(x, y).alpha() > 0)
    assert opaque > 2000


def test_pixmap_cache_tracks_state_size_and_ratio(qapp) -> None:
    first = medal_art.medal_pixmap("first_dot", unlocked=True, size=96, ratio=1.0)
    again = medal_art.medal_pixmap("first_dot", unlocked=True, size=96, ratio=1.0)
    locked = medal_art.medal_pixmap("first_dot", unlocked=False, size=96, ratio=1.0)
    tight = medal_art.medal_pixmap("first_dot", unlocked=True, size=96, ratio=2.0)
    assert first.cacheKey() == again.cacheKey()
    assert first.cacheKey() != locked.cacheKey()
    assert tight.devicePixelRatio() == 2.0
    assert tight.width() == 192
    missing = medal_art.medal_pixmap("not_a_real_medal", unlocked=True, size=96)
    assert missing.cacheKey() == medal_art.medal_pixmap("first_dot", unlocked=True, size=96).cacheKey()


def test_gallery_defaults_to_most_recent_book_and_speaks_in_its_voice(qapp) -> None:
    gallery = _panel(qapp)
    achievements = [
        _achievement("first_dot", unlocked=True, at="2026-12-20T09:00:00"),
        _achievement("dawn_ink", unlocked=True, at="2026-12-26T07:30:00", progress={"text": "已收进这册书页。"}),
        _achievement(
            "dusk_drop",
            unlocked=False,
            progress={"remaining": 1, "text": "傍晚写下新字。", "current": 0, "target": 1},
        ),
        _achievement("first_feed", unlocked=False, progress={"remaining": 1, "text": "第一次喂墨果。"}),
        _achievement("first_pet", unlocked=False),
    ]
    gallery.set_snapshot(achievements)
    assert gallery.summary_label.text() == "已点亮 2/5 枚 · 六册小收藏"
    assert gallery.progress.maximum() == 5 and gallery.progress.value() == 2
    # 最近点亮的是「清晨的窗」（第三册），打开画馆先落到它，而非永远显示第一册。
    assert gallery.active_book == "windows"
    assert gallery.book_buttons["windows"].isChecked()
    assert len(gallery.tiles) == 6
    assert set(gallery.tiles) == {medal["id"] for medal in MEDALS if medal["book"] == "windows"}
    assert gallery.selected_id == "dawn_ink"
    assert gallery.detail_title.text() == "清晨的窗"
    assert "已点亮" in gallery.detail_status.text() and "2026-12-26" in gallery.detail_status.text()
    assert not gallery.detail_progress.isVisibleTo(gallery)
    assert gallery.detail_progress.text() == ""
    assert "清晨" in gallery.speech_label.text() or "纸团说" in gallery.speech_label.text()

    gallery.select_medal("dusk_drop")
    assert gallery.selected_id == "dusk_drop"
    assert gallery.tiles["dusk_drop"].isChecked()
    assert not gallery.tiles["dawn_ink"].isChecked()
    assert gallery.detail_title.text() == "傍晚的灯芯"
    assert "尚未点亮" in gallery.detail_status.text()
    assert "现在的进度 · 傍晚写下新字。" == gallery.detail_progress.text()
    assert "remaining" not in gallery.detail_progress.text()
    gallery.select_medal("first_feed")
    assert "现在的进度 · 第一次喂墨果。" == gallery.detail_progress.text()
    gallery.select_medal("dusk_drop")
    assert "这枚还没亮" in gallery.speech_label.text()
    assert "还盖着灰" in gallery.detail_memory.text()

    gallery.set_sprite_name("墨点")
    assert "墨点说" in gallery.speech_label.text()
    gallery.set_snapshot(achievements, sprite_name="纸团二号")
    assert gallery.active_book == "windows"
    assert gallery.selected_id == "dusk_drop"
    assert "纸团二号说" in gallery.speech_label.text()


def test_gallery_click_book_click_tile_keyboard_and_locked_copy(qapp) -> None:
    gallery = _panel(qapp)
    gallery.show()
    try:
        states = [
            _achievement("first_dot", unlocked=True, at="2026-12-27T00:10:00"),
            _achievement("first_pet", unlocked=False, progress="下一次摸摸头就点亮。"),
            _achievement("thousand_seed", unlocked=False),
        ]
        gallery.set_snapshot(states, "小墨")
        assert gallery.active_book == "chapters"

        gallery.book_buttons["drawers"].click()
        qapp.processEvents()
        assert gallery.active_book == "drawers"
        assert gallery.book_buttons["drawers"].isChecked()
        assert not gallery.book_buttons["chapters"].isChecked()
        assert all(medal["book"] == "drawers" for medal in gallery._grid_medals)
        assert gallery.selected_id == "first_pet"

        # 点当前另一枚（未点亮）的卡，选中它；收藏者仍能看条件与进度。
        gallery.tiles["first_handshake"].click()
        qapp.processEvents()
        assert gallery.selected_id == "first_handshake"
        assert gallery.detail_title.text() == "掌心的小声"
        assert "点亮条件" in gallery.detail_condition.text()
        assert "击掌" in gallery.detail_condition.text()

        # 已点亮的卡显示原有的小精灵原话与纪念册回忆。
        gallery.book_buttons["chapters"].click()
        qapp.processEvents()
        gallery.tiles["first_dot"].click()
        qapp.processEvents()
        assert "小墨说：“墨点很小，壳里的光一下就漏出来了！”" == gallery.speech_label.text()
        assert "纪念册里写着：" in gallery.detail_memory.text()
        assert gallery.tiles["first_dot"].isChecked()
        assert gallery.selected_id == "first_dot"

        # 方向键移到同册下一枚，既换详情也把键盘焦点带过去。
        QTest.keyClick(gallery.tiles["first_dot"], Qt.Key_Right)
        qapp.processEvents()
        assert gallery.selected_id == "first_page"
        assert gallery.tiles["first_page"].hasFocus()
        QTest.keyClick(gallery.tiles["first_page"], Qt.Key_Down)
        qapp.processEvents()
        assert gallery.selected_id == "first_finish"
        # 已在最右列继续右移不越界。
        before = gallery.selected_id
        gallery.select_medal("first_hundred")
        QTest.keyClick(gallery.tiles["first_hundred"], Qt.Key_Right)
        qapp.processEvents()
        assert gallery.selected_id == "first_hundred"
        # 从第三册跨册选中另一册的徽章时册签同步换过去。
        gallery.select_medal("first_pet")
        qapp.processEvents()
        assert gallery.active_book == "drawers"
        assert gallery.book_buttons["drawers"].isChecked()
        assert gallery.selected_id == "first_pet"
        assert gallery.tiles["first_pet"].isChecked()
    finally:
        gallery.close()
        gallery.deleteLater()
        qapp.processEvents()


def test_gallery_keeps_unknown_and_legacy_achievements_safe(qapp) -> None:
    gallery = _panel(qapp)
    gallery.set_snapshot(
        [
            {"id": "first_word", "title": "历史留字", "desc": "旧账", "unlocked": True, "at": "2026-11-01T08:00:00"},
        ]
    )
    # 旧版单条成就的展示约定仍然成立；未知徽章不冒充画馆里的任何一枚。
    assert "1/1" in gallery.summary_label.text()
    gallery.set_snapshot(
        [
            {"id": "first_dot", "kind": "legacy", "unlocked": True},
            {"id": "first_word", "kind": "legacy", "unlocked": True},
            {"id": "unknown_new", "title": "新徽章", "unlocked": False},
        ]
    )
    assert "已点亮 0/1 枚" in gallery.summary_label.text()
    assert gallery.progress.value() == 0 and gallery.progress.maximum() == 1
    gallery.set_snapshot([])
    assert "0/0" in gallery.summary_label.text()


def test_sprite_panel_uses_gallery_and_keeps_unknown_summary(qapp, tmp_path) -> None:
    from pathlib import Path

    from core.sprite import SpriteTracker, sprite_file_for_data_dir
    from ui.sprite_panel import SpritePanel

    tracker = SpriteTracker(sprite_file_for_data_dir(tmp_path))
    snapshot = tracker.scan([])
    panel = SpritePanel(snapshot, name="纸团")
    try:
        assert isinstance(panel.medal_gallery, MedalGallery)
        assert panel.achievement_summary is panel.medal_gallery.summary_label
        assert "/36" in panel.achievement_summary.text()
        # 名字变化应传进详情里的小精灵原话。
        panel.name_edit.setText("墨团")
        panel._apply_name()
        qapp.processEvents()
        assert panel.medal_gallery._sprite_name == "墨团"
        panel.update_snapshot({"achievements": [{"id": "first_word", "unlocked": True}]}, "墨团")
        assert "1/1" in panel.achievement_summary.text()
    finally:
        panel.close()
        panel.deleteLater()
        qapp.processEvents()


def test_all_books_render_six_tiles_with_unique_accessible_names(qapp) -> None:
    gallery = _panel(qapp)
    gallery.set_snapshot([_achievement("first_dot", unlocked=True)])
    for book in MEDAL_BOOKS:
        gallery.select_book(book["id"])
        assert gallery.active_book == book["id"]
        assert len(gallery.tiles) == 6
        assert len({tile.accessibleName() for tile in gallery.tiles.values()}) == 6
        assert all(isinstance(tile, MedalTile) and tile.height() == 174 for tile in gallery.tiles.values())
        expected_ids = {medal["id"] for medal in MEDALS if medal["book"] == book["id"]}
        assert set(gallery.tiles) == expected_ids
        assert gallery.grid.count() == 6
        assert gallery.detail_title.text()
    # 重复切换不会叠放旧卡片。
    gallery.select_book("chapters")
    gallery.select_book("windows")
    gallery.select_book("chapters")
    assert gallery.grid.count() == 6


def test_unlocking_a_badge_repaints_it_in_place_without_losing_selection(qapp) -> None:
    """追踪器刷新快照时，同一枚徽章从石色锁变成彩色，详情也同步换新。"""
    gallery = _panel(qapp)
    gallery.show()
    try:
        # 第一册无已点亮项时从第一枚未点亮徽章看起，并保留它已经显示的进度。
        gallery.set_snapshot(
            [_achievement("first_dot", progress={"text": "写下第一段文字。", "current": 0, "target": 1})]
        )
        qapp.processEvents()
        assert gallery.active_book == "chapters"
        assert gallery.selected_id == "first_dot"
        locked_tile_art = gallery.tiles["first_dot"].art.pixmap().cacheKey()
        locked_detail_art = gallery.detail_art.pixmap().cacheKey()
        assert "尚未点亮" in gallery.detail_status.text()
        assert gallery.detail_memory.isVisibleTo(gallery)
        assert gallery.tiles["first_dot"].meta.text() == "尚未点亮"

        gallery.set_snapshot(
            [_achievement("first_dot", unlocked=True, at="2026-12-27T00:30:00")]
        )
        qapp.processEvents()
        assert gallery.selected_id == "first_dot"
        assert gallery.tiles["first_dot"].isChecked()
        assert gallery.tiles["first_dot"].art.pixmap().cacheKey() != locked_tile_art
        assert gallery.detail_art.pixmap().cacheKey() != locked_detail_art
        assert gallery.tiles["first_dot"].meta.text() == "已点亮 · 12-27"
        assert "已点亮 · 收藏于 2026-12-27" in gallery.detail_status.text()
        assert not gallery.detail_progress.isVisibleTo(gallery)
        assert "纪念册里写着：" in gallery.detail_memory.text()
        assert "墨点很小" in gallery.speech_label.text()
    finally:
        gallery.close()
        gallery.deleteLater()
        qapp.processEvents()
