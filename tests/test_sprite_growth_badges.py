from __future__ import annotations

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFontMetrics

from core.sprite_journal import daily_entry, weekly_letter
from core.sprite_medals import MEDALS
from ui.sprite_card import (
    _cjk_font,
    _fit_text_font,
    _postcard_metrics,
    _recent_unlocked_badges,
    growth_card_image,
    postcard_image,
)


def _snapshot(achievements):
    return {
        "stage": {"level": 4, "stage_name": "书签学徒", "stage_next_name": "书房伙伴", "progress": 0.62},
        "total_xp": 286,
        "docs_words": 18320,
        "today_words": 420,
        "streak": {"current": 4},
        "focus": {"today_minutes": 50},
        "bond_level": {"name": "熟识"},
        "achievements": achievements,
    }


def _states(unlocked_count: int):
    return [
        {
            "id": medal["id"],
            "unlocked": index < unlocked_count,
            "at": f"2026-12-{10 + index:02d}T08:30:00" if index < unlocked_count else "",
        }
        for index, medal in enumerate(MEDALS)
    ]


def test_growth_card_picks_each_latest_known_badge_three_at_most() -> None:
    first, second, third, fourth, fifth = [str(medal["id"]) for medal in MEDALS[:5]]
    achievements = [
        {"id": first, "unlocked": True, "at": "2026-12-01T09:00:00"},
        {"id": second, "unlocked": True, "at": "2026-12-09T09:00:00"},
        {"id": third, "unlocked": True, "at": "2026-12-05T09:00:00"},
        {"id": fourth, "unlocked": True, "at": "2026-12-04T09:00:00"},
        # 重复的旧快照不得盖过同一枚较新的点亮时间。
        {"id": fourth, "unlocked": True, "at": "2026-12-11T09:00:00"},
        {"id": fourth, "unlocked": True, "at": "2026-12-02T09:00:00"},
        {"id": fifth, "unlocked": False, "at": "2026-12-31T09:00:00"},
        {"id": "future_badge", "unlocked": True, "at": "2027-01-01T09:00:00"},
        "not-a-record",
    ]
    picked = _recent_unlocked_badges(achievements)
    assert [pair[0] for pair in picked] == [fourth, second, third]
    assert picked[0][1]["at"] == "2026-12-11T09:00:00"
    assert _recent_unlocked_badges("bad") == []


def test_growth_card_draws_recent_badge_art_and_empty_shelf(qapp) -> None:
    empty = growth_card_image(_snapshot(_states(0)), "阿团")
    earned = growth_card_image(_snapshot(_states(8)), "阿团")
    assert (empty.width(), empty.height()) == (720, 450)
    assert (earned.width(), earned.height()) == (720, 450)
    assert earned != empty

    # 左下收藏架区域从空文案变成三枚真实彩图：应出现远多于纸底与线框的颜色。
    shelf_colors = set()
    for x in range(36, 278, 2):
        for y in range(313, 427, 2):
            shelf_colors.add(QColor(earned.pixel(x, y)).name())
    assert len(shelf_colors) >= 16
    assert QColor(earned.pixel(40, 348)).name() != QColor(empty.pixel(40, 348)).name()


def test_long_sprite_name_stays_inside_growth_card_and_stamp_text_areas(qapp) -> None:
    # 阿团 fits in 28px; a 16-character custom name must shrink rather than be clipped.
    short_title = "阿团的成长记录"
    title_width = 720 - 124 - 34
    assert _fit_text_font(short_title, title_width, 28, 16).pixelSize() == 28

    long_name = "花卷团子小黄鼹鼠芝麻汤圆奶盖儿呀"
    assert len(long_name) == 16
    long_title = f"{long_name}的成长记录"
    fitted = _fit_text_font(long_title, title_width, 28, 16)
    assert 16 <= fitted.pixelSize() < 28
    assert QFontMetrics(fitted).horizontalAdvance(long_title) <= title_width
    # Latin names can be wider than CJK at the same size; the floor still has to fit.
    wide_title = "WWWWWWWWWWWWWWWW的成长记录"
    wide_fitted = _fit_text_font(wide_title, title_width, 28, 16)
    assert wide_fitted.pixelSize() >= 16
    assert QFontMetrics(wide_fitted).horizontalAdvance(wide_title) <= title_width

    # A weekly letter can embed the sprite name in its title; that title must fit too.
    weekly_title = f"这一周，{long_name}想对你说"
    postcard_title_width = 640 - 190
    weekly_fitted = _fit_text_font(weekly_title, postcard_title_width, 24, 16)
    assert 16 <= weekly_fitted.pixelSize() < 24
    assert QFontMetrics(weekly_fitted).horizontalAdvance(weekly_title) <= postcard_title_width

    # The postcard stamp and signature clip long names to their own text areas.
    card = postcard_image(
        {
            "kind": "week",
            "week_start": "2026-12-21",
            "title": weekly_title,
            "body": "慢慢来，也在前进。",
            "stage_name": "书签学徒",
        },
        long_name,
    )
    assert (card.width(), card.height()) == (640, 380)
    stamp_font = _cjk_font(11, True)
    stamp_name = QFontMetrics(stamp_font).elidedText(long_name, Qt.ElideMiddle, 70)
    assert "…" in stamp_name and QFontMetrics(stamp_font).horizontalAdvance(stamp_name) <= 70
    signature_font = _cjk_font(12, True)
    signature = QFontMetrics(signature_font).elidedText(f"— {long_name}", Qt.ElideMiddle, 132)
    assert "…" in signature and QFontMetrics(signature_font).horizontalAdvance(signature) <= 132


def test_long_weekly_letter_grows_postcard_above_footer_instead_of_clipping(qapp) -> None:
    days = [
        daily_entry(
            date_text=f"2026-03-0{day}",
            words=600,
            minutes=30,
            xp=70,
            goal_done=True,
            focus_minutes=25,
            sprite_name="阿团",
            stage_name="成熟期",
            streak_days=4,
            interactions=2,
            bond_gain=4,
        )
        for day in range(2, 7)
    ]
    letter = weekly_letter(
        week_start="2026-03-02", days=days, sprite_name="阿团", stage_name="成熟期"
    )
    short = postcard_image({"date": "2026-03-08", "title": "短短一句", "body": "今天也写了一点。"}, "阿团")
    long_card = postcard_image(letter, "阿团")
    assert (short.width(), short.height()) == (640, 380)
    assert long_card.width() == 640 and long_card.height() > 380

    # The body box itself (not only the canvas) must stay above the date row.
    card_height, body_width, body_height = _postcard_metrics(640, 380, letter["body"])
    assert body_width == 444 and body_height > 172 - 88
    assert card_height == long_card.height()
    assert 128 + body_height <= card_height - 88 - 18
