"""徽章收藏画片：六册真图都能收进一张图，状态、进度和导出入口都要准确。"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest

from core.sprite_medals import MEDAL_BOOKS, MEDALS
from ui.medal_collection import POSTER_HEIGHT, POSTER_WIDTH, medal_collection_image
from ui.medal_gallery import MedalGallery
from ui.sprite_panel import _palette


def _states(unlocked_ids):
    unlocked_ids = set(unlocked_ids)
    return [
        {
            "id": medal["id"],
            "unlocked": medal["id"] in unlocked_ids,
            "at": "2026-12-20T09:30:00" if medal["id"] in unlocked_ids else "",
        }
        for medal in MEDALS
    ]


def test_collection_poster_contains_all_36_illustrations_in_canonical_book_order(qapp) -> None:
    ids = {str(medal["id"]) for medal in MEDALS}
    poster = medal_collection_image(_states(list(ids)[:13]), "阿团", today="2026.12.27")
    assert not poster.isNull()
    assert (poster.width(), poster.height()) == (POSTER_WIDTH, POSTER_HEIGHT) == (1080, 1016)
    assert sum(len([m for m in MEDALS if m["book"] == book["id"]]) for book in MEDAL_BOOKS) == 36

    # 六列 × 六行每一格都有真实像素图（不是只画一个数字或一个空圆）。
    col_w = (POSTER_WIDTH - 80 - 50) / 6.0
    for col, book in enumerate(MEDAL_BOOKS):
        medals = [m for m in MEDALS if m["book"] == book["id"]]
        assert len(medals) == 6
        for row, medal in enumerate(medals):
            x = 40.0 + col * (col_w + 10)
            center = QRectF(x + (col_w - 76) / 2, 215 + row * 116 + 2, 76, 76)
            colors = {
                poster.pixelColor(int(px), int(py)).rgba()
                for py in range(int(center.top()) + 8, int(center.bottom()) - 7, 3)
                for px in range(int(center.left()) + 8, int(center.right()) - 7, 3)
            }
            assert len(colors) >= 12, medal["id"]


def test_collection_poster_reflects_dates_locked_state_and_progress_only_once(qapp) -> None:
    lit = _states([m["id"] for m in MEDALS[:12]])
    dark = _states([])
    a = medal_collection_image(lit, "阿团", today="2026.12.27")
    b = medal_collection_image(dark, "阿团", today="2026.12.27")
    assert a != b

    # 12/36 ≈ 275px 进度；条内已填区域是金色，未填区域仍是纸轨颜色。
    assert QColor(a.pixel(200, 118)).name().lower() == "#dfa342"
    assert QColor(a.pixel(600, 118)).name().lower() == "#ebd9b6"
    assert QColor(b.pixel(100, 118)).name().lower() == "#ebd9b6"

    # 重复的未点亮记录不能覆盖已点亮状态；未知、旧版、非映射记录被忽略。
    noisy = [
        *lit,
        {"id": MEDALS[0]["id"], "unlocked": False, "at": ""},
        {"id": MEDALS[0]["id"], "unlocked": True, "at": "2026-12-20T09:30:00"},
        {"id": "retired_medal", "unlocked": True, "at": "2026-12-21"},
        {"id": MEDALS[1]["id"], "kind": "legacy", "unlocked": True},
        "bad row",
        None,
    ]
    assert medal_collection_image(noisy, "阿团", today="2026.12.27") == a
    # 空名字、空日期也不能把画片画坏。
    fallback = medal_collection_image(
        [{"id": MEDALS[0]["id"], "unlocked": True, "at": ""}], " ", today="2026.12.27"
    )
    assert not fallback.isNull()


def test_gallery_offers_collection_export_and_keeps_keyboard_access(qapp) -> None:
    gallery = MedalGallery(_palette(False), sprite_name="纸团")
    events = []
    gallery.exportRequested.connect(lambda: events.append("export"))
    assert gallery.export_button.isEnabled()
    assert gallery.export_button.focusPolicy() == Qt.StrongFocus
    assert gallery.export_button.accessibleName() == "导出徽章收藏画片"
    assert "36" in gallery.export_button.toolTip()
    QTest.mouseClick(gallery.export_button, Qt.MouseButton.LeftButton)
    assert events == ["export"]
    gallery.close()
