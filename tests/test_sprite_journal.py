"""小精灵事件驱动日记与每周来信的测试。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from core.sprite import SpriteTracker, sprite_file_for_data_dir
from core.sprite_journal import daily_entry, weekly_letter


def _day(date_text: str, **overrides):
    values = {
        "date_text": date_text,
        "words": 600,
        "minutes": 30,
        "xp": 70,
        "goal_done": True,
        "focus_minutes": 25,
        "sprite_name": "阿团",
        "stage_name": "成长期",
        "streak_days": 4,
    }
    values.update(overrides)
    return daily_entry(**values)


def test_daily_entry_is_deterministic_and_carries_events_keywords() -> None:
    kwargs = {
        "date_text": "2026-03-07",  # 周六
        "words": 1000,
        "minutes": 40,
        "xp": 90,
        "goal_done": True,
        "focus_minutes": 25,
        "streak_days": 7,
        "previous_words": 900,
        "returned": False,
        "sprite_name": "阿团",
        "stage_name": "成长期",
        "achievements": ["初次落笔"],
        "interactions": 2,
        "bond_gain": 6,
        "memories": [{"title": "第一次给小精灵换了新叶子"}],
        "first_word_at": "2026-03-07T06:30:00+08:00",
        "last_word_at": "2026-03-07T23:10:00+08:00",
    }

    first = daily_entry(**kwargs)
    second = daily_entry(**kwargs)
    assert first == second

    events = set(first["events"])
    assert {"mid", "focus", "goal", "streak", "rise", "achievement", "interaction",
            "weekend", "night", "early"} <= events
    assert first["keywords"]
    assert "目标达成" in first["keywords"]
    assert first["memory_note"] == "第一次给小精灵换了新叶子"
    assert "第一次给小精灵换了新叶子" in first["body"]
    assert "阿团" in first["stamp"] and "成长期" in first["stamp"]
    assert first["achievements"] == ["初次落笔"]
    assert first["stage_name"] == "成长期"
    assert first["has_sentences"]


def test_daily_entry_quiet_day_and_custom_name() -> None:
    entry = daily_entry(date_text="2026-03-08", sprite_name="阿团")
    assert entry["events"] == ["quiet", "weekend"]
    assert entry["keywords"] == ["安静书桌", "周末慢写"]
    assert entry["words"] == 0 and entry["focus_minutes"] == 0
    assert entry["body"]
    assert entry["stamp"] == "阿团"


def test_daily_entry_uses_sprite_name_in_events() -> None:
    entry = daily_entry(
        date_text="2026-03-10",
        words=3,
        sprite_name="阿团",
        memories=[{"title": "记得"}],
    )
    assert "阿团" in entry["body"] or "阿团" in entry["title"]
    assert "记得" in entry["body"]


def test_weekly_letter_is_deterministic_and_has_keywords() -> None:
    days = [
        _day("2026-03-02", words=800, interactions=2, bond_gain=6),
        _day("2026-03-03", words=1500, focus_minutes=50, interactions=1, bond_gain=2),
        _day(
            "2026-03-04",
            words=0,
            minutes=0,
            goal_done=False,
            focus_minutes=0,
            interactions=0,
            bond_gain=0,
        ),
        _day("2026-03-05", words=700, goal_done=True, interactions=1, bond_gain=2),
        _day("2026-03-06", words=1200, focus_minutes=25, interactions=0, bond_gain=0),
    ]
    letter = weekly_letter(
        week_start="2026-03-02", days=days, sprite_name="阿团", stage_name="成熟期"
    )
    other = weekly_letter(
        week_start="2026-03-02", days=days, sprite_name="阿团", stage_name="成熟期"
    )
    assert letter == other
    assert letter["kind"] == "week"
    assert letter["words"] == 4200
    assert letter["active_days"] == 4
    assert letter["focus_minutes"] == 125
    assert letter["goal_days"] == 4
    assert letter["best_day"] == "2026-03-03"
    assert letter["keywords"]
    assert letter["keyword"] == letter["keywords"][0]
    assert "阿团" in letter["body"]
    assert letter["keyword"] in letter["body"]
    assert letter["stamp"] == "阿团 · 成熟期"
    assert letter["title"]
    assert "3月2日" in letter["body"] or "3月2日" in letter["title"] or "3月3日" in letter["body"]


def test_weekly_letter_quiet_week_and_stage_tone() -> None:
    quiet = weekly_letter(week_start="2026-03-09", days=[], sprite_name="阿团", stage_name="幼年期")
    assert quiet["words"] == 0 and quiet["active_days"] == 0
    assert quiet["keywords"]
    assert "安静" in quiet["body"]
    assert "阿团" in quiet["body"]

    days = [_day("2026-03-02", stage_name="幼年期"), _day("2026-03-03", stage_name="幼年期")]
    young = weekly_letter(week_start="2026-03-02", days=days, sprite_name="阿团", stage_name="幼年期")
    final = weekly_letter(week_start="2026-03-02", days=days, sprite_name="阿团", stage_name="究极体")
    assert young["body"] != final["body"]


def test_tracker_diary_includes_interactions_and_focus(tmp_path: Path) -> None:
    tracker = SpriteTracker(sprite_file_for_data_dir(tmp_path))
    base = datetime(2026, 3, 10, 12).timestamp()

    tracker.record_interaction("pet", now=base)
    today = tracker.snapshot(now=base)["diary"]["today"]
    assert today["interactions"] == 1
    assert today["bond_gain"] >= 1
    assert "interaction" in today["events"]
    assert "亲密互动" in today["keywords"] or today["keywords"]

    tracker.start_focus(25, now=base)
    tracker.finish_focus(now=base + 1500)
    today = tracker.snapshot(now=base + 1500)["diary"]["today"]
    assert today["focus_minutes"] == 25
    assert "focus" in today["events"]

    # 跨天后旧日子的互动/羁绊应写进历史与日记
    later = tracker.snapshot(now=base + 2 * 24 * 3600)
    old_entry = next(
        item for item in later["diary"]["entries"] if item.get("date") == "2026-03-10"
    )
    assert old_entry["interactions"] == 1
    assert old_entry["bond_gain"] >= 1
    assert "interaction" in old_entry["events"]
