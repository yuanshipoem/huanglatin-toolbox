"""P1 双向互动：日记留言、周信回信、每日事件/任务与新动作的测试。"""

from __future__ import annotations

import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

from core.sprite import SpriteTracker, sprite_file_for_data_dir, stage_for_xp
from core.sprite_journal import (
    daily_entry,
    daily_event_for_day,
    daily_task_for_day,
    interaction_line,
)
from core.sprite_rules import INTERACTION_COOLDOWNS, INTERACTION_LABELS


def _write_docx(path: Path, text: str) -> None:
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", xml)


def _at(day: datetime, hour: int = 9) -> float:
    return day.replace(hour=hour, minute=0, second=0, microsecond=0).timestamp()


def _day_key(day: datetime) -> str:
    return day.strftime("%Y-%m-%d")


def _find_task_date(key: str, start: datetime) -> datetime:
    day = start
    for _ in range(40):
        if daily_task_for_day(_day_key(day), "")["key"] == key:
            return day
        day += timedelta(days=1)
    raise AssertionError(f"没有找到 {key} 任务日期")


def test_user_note_is_read_in_next_days_diary(tmp_path: Path) -> None:
    tracker = SpriteTracker(sprite_file_for_data_dir(tmp_path))
    day1 = datetime(2026, 3, 2, 9)
    day2 = day1 + timedelta(days=1)
    tracker.scan([], now=_at(day1))

    saved = tracker.record_user_note("今天辛苦了，明天继续。", now=_at(day1, 10))
    assert saved["ok"] is True
    assert saved["snapshot"]["diary"]["today_note"]["text"] == "今天辛苦了，明天继续。"

    snapshot = tracker.scan([], now=_at(day2))
    entry = next(
        item for item in snapshot["diary"]["entries"] if item["date"] == _day_key(day2)
    )
    assert entry["user_note"] == "今天辛苦了，明天继续。"
    assert "今天辛苦了，明天继续。" in entry["body"]
    assert entry["note_reaction"] in {"开心", "害羞", "认真记下"}


def test_reply_to_weekly_letter_is_answered_in_next_letter(tmp_path: Path) -> None:
    tracker = SpriteTracker(sprite_file_for_data_dir(tmp_path))
    monday1 = datetime(2026, 3, 2, 9)
    for offset in (0, 2, 4):
        tracker.scan([], now=_at(monday1 + timedelta(days=offset)))

    monday2 = monday1 + timedelta(days=7)
    week2 = tracker.scan([], now=_at(monday2))
    first_letter = next(
        item for item in week2["diary"]["letters"] if item["week_start"] == _day_key(monday1)
    )
    assert first_letter["body"]

    replied = tracker.record_reply("下周也一起写吧。", now=_at(monday2, 10))
    assert replied["ok"] is True

    monday3 = monday2 + timedelta(days=7)
    week3 = tracker.scan([], now=_at(monday3))
    next_letter = next(
        item for item in week3["diary"]["letters"] if item["week_start"] == _day_key(monday2)
    )
    assert next_letter["user_reply"] == "下周也一起写吧。"
    assert "下周也一起写吧。" in next_letter["body"]


def test_reply_to_same_letter_replaces_pending_text(tmp_path: Path) -> None:
    tracker = SpriteTracker(sprite_file_for_data_dir(tmp_path))
    monday1 = datetime(2026, 3, 2, 9)
    tracker.scan([], now=_at(monday1))
    monday2 = monday1 + timedelta(days=7)
    tracker.scan([], now=_at(monday2))

    assert tracker.record_reply("第一句", now=_at(monday2, 10))["ok"] is True
    second = tracker.record_reply("第二句", now=_at(monday2, 11))
    assert second["ok"] is True
    pending = [
        item for item in second["snapshot"]["diary"]["replies"]
        if item.get("letter_key") == _day_key(monday1)
    ]
    assert [item["text"] for item in pending] == ["第二句"]

    monday3 = monday2 + timedelta(days=7)
    week3 = tracker.scan([], now=_at(monday3))
    next_letter = next(
        item for item in week3["diary"]["letters"] if item["week_start"] == _day_key(monday2)
    )
    assert next_letter["user_reply"] == "第二句"


def test_daily_event_is_stable_and_written_into_the_diary(tmp_path: Path) -> None:
    day = datetime(2026, 3, 2, 9)
    event = daily_event_for_day(_day_key(day))
    assert event["title"]
    assert event["line"]
    assert daily_event_for_day(_day_key(day))["key"] == event["key"]

    tracker = SpriteTracker(sprite_file_for_data_dir(tmp_path))
    snapshot = tracker.scan([], now=_at(day))
    assert snapshot["daily_event"]["key"] == event["key"]
    entry = snapshot["diary"]["today"]
    assert entry["daily_event"]["key"] == event["key"]
    assert event["title"] in entry["body"]


def test_daily_task_words_200_completes_once_and_adds_reward(tmp_path: Path) -> None:
    day = _find_task_date("words_200", datetime(2026, 3, 2, 9))
    docx = tmp_path / "note.docx"
    _write_docx(docx, "开头")
    tracker = SpriteTracker(sprite_file_for_data_dir(tmp_path))
    tools = [{"id": "t1", "name": "论文", "path": str(docx)}]
    first = tracker.scan(tools, now=_at(day))
    assert first["daily_task"]["key"] == "words_200"
    assert first["daily_task"]["done"] is False

    _write_docx(docx, "字" * 240)
    snapshot = tracker.scan(tools, now=_at(day, 10))
    assert snapshot["daily_task"]["done"] is True
    assert snapshot["diary"]["today"]["task_done"] is True
    assert any(event.get("kind") == "daily_task" for event in snapshot["pending_events"])
    assert snapshot["today_xp"] >= 20


def test_daily_task_focus_25_completes(tmp_path: Path) -> None:
    day = _find_task_date("focus_25", datetime(2026, 3, 2, 9))
    tracker = SpriteTracker(sprite_file_for_data_dir(tmp_path))
    tracker.scan([], now=_at(day))
    started = tracker.start_focus(25, now=_at(day))
    assert started["ok"] is True
    finished = tracker.finish_focus(now=_at(day) + 25 * 60 + 1)
    assert finished["ok"] is True
    assert finished["completed"] is True
    assert finished["snapshot"]["daily_task"]["done"] is True


def test_daily_task_open_yesterday_document_completes(tmp_path: Path) -> None:
    day = _find_task_date("open_yesterday", datetime(2026, 3, 2, 9))
    previous = day - timedelta(days=1)
    docx = tmp_path / "note.docx"
    _write_docx(docx, "昨天的文档")
    tracker = SpriteTracker(sprite_file_for_data_dir(tmp_path))
    tools = [{"id": "t1", "name": "论文", "path": str(docx)}]
    tracker.scan(tools, now=_at(previous))
    _write_docx(docx, "昨天的文档 又写了一点")
    tracker.scan(tools, now=_at(previous, 10))
    tracker.scan(tools, now=_at(day))

    result = tracker.record_open(str(docx), now=_at(day, 10))
    assert result["ok"] is True
    assert result["task_done"] is True
    assert result["snapshot"]["daily_task"]["done"] is True


def test_new_interactions_have_lines_cooldowns_and_mood_feedback(tmp_path: Path) -> None:
    tracker = SpriteTracker(sprite_file_for_data_dir(tmp_path))
    now = _at(datetime(2026, 3, 2, 9))
    tracker.scan([], now=now)
    for action in ("highfive", "eraser", "read"):
        assert action in INTERACTION_LABELS
        assert INTERACTION_COOLDOWNS.get(action, 0) > 0
        assert interaction_line(action, "seed")

    first = tracker.record_interaction("highfive", now=now + 1)
    assert first["ok"] is True
    assert "默契" in first["message"]
    second = tracker.record_interaction("highfive", now=now + 2)
    assert second["ok"] is False
    assert "秒后再来" in second["message"]
    third = tracker.record_interaction(
        "highfive", now=now + 2 + INTERACTION_COOLDOWNS["highfive"] + 1
    )
    assert third["ok"] is True


def test_daily_entry_note_reaction_and_event_copy() -> None:
    entry = daily_entry(
        date_text="2026-03-02",
        words=120,
        minutes=10,
        xp=30,
        bond_gain=3,
        interactions=2,
        goal_done=False,
        focus_minutes=0,
        memories=[],
        stage_name="幼年期",
        sprite_name="黄鼹鼠",
        streak_days=2,
        previous_words=80,
        focus_sessions=0,
        achievements=[],
        returned=False,
        first_word_at="09:10",
        last_word_at="09:40",
        user_note="明天继续",
        daily_event=daily_event_for_day("2026-03-02", "幼年期"),
        daily_task=daily_task_for_day("2026-03-02", "幼年期"),
        task_done=False,
    )
    assert entry["user_note"] == "明天继续"
    assert "明天继续" in entry["body"]
    assert entry["daily_event"]["title"] in entry["body"]


def test_sprite_ball_shows_daily_event_speech_once(qapp) -> None:
    from ui.floating_ball import FloatingBall

    ball = FloatingBall("测试")
    try:
        ball.set_mini_mode("sprite")
        ball.set_sprite_snapshot(
            {
                "stage": stage_for_xp(0),
                "name": "黄鼹鼠",
                "daily_event": {"title": "旧书签", "line": "在书页里发现一枚旧书签。"},
            }
        )
        ball._sprite_speech_until = 0.0
        ball._sprite_event_speech_day = ""
        ball._maybe_show_daily_event_speech()
        assert ball._sprite_speech_text == "旧书签：在书页里发现一枚旧书签。"
        assert ball._sprite_speech_until > time.time()

        ball._sprite_speech_until = 0.0
        ball._sprite_speech_text = ""
        ball._maybe_show_daily_event_speech()
        assert ball._sprite_speech_text == ""
    finally:
        ball.close()


def test_sprite_ball_celebrates_when_daily_task_finishes(qapp) -> None:
    from ui.floating_ball import FloatingBall

    ball = FloatingBall("测试")
    try:
        ball.set_mini_mode("sprite")
        ball.set_sprite_snapshot(
            {"stage": stage_for_xp(0), "name": "黄鼹鼠", "daily_task": {"done": False}}
        )
        ball.set_sprite_snapshot(
            {"stage": stage_for_xp(0), "name": "黄鼹鼠", "daily_task": {"done": True}}
        )
        assert ball._sprite_celebrate_at >= 0
        assert "每日小任务" in ball._sprite_speech_text
    finally:
        ball.close()


def test_sprite_panel_has_diary_note_and_reply_inputs(qapp) -> None:
    from ui.sprite_panel import SpritePanel

    notes: list[str] = []
    replies: list[str] = []
    panel = SpritePanel(
        {
            "stage": stage_for_xp(0),
            "diary": {
                "today": {"date": "2026-03-02", "title": "小记", "body": "今天写了几行字。"},
                "entries": [{"date": "2026-03-01", "title": "小记", "body": "昨天也写了。"}],
                "letters": [
                    {"week_start": "2026-02-23", "title": "周信", "body": "这一周辛苦啦。"}
                ],
            },
        },
        "黄鼹鼠",
        on_note=notes.append,
        on_reply=replies.append,
    )
    try:
        panel.note_input.setText("明天继续。")
        panel._send_note()
        assert notes == ["明天继续。"]
        panel.reply_input.setText("下周也一起写。")
        panel._send_reply()
        assert replies == ["下周也一起写。"]
    finally:
        panel.close()


def test_sprite_panel_cooldown_refreshes_without_new_snapshot(qapp) -> None:
    from ui.sprite_panel import SpritePanel

    panel = SpritePanel(
        {
            "stage": stage_for_xp(0),
            "interaction_cooldowns": {"pet": 9},
        },
        "黄鼹鼠",
    )
    try:
        button = panel.interact_buttons["pet"]
        assert not button.isEnabled()
        assert button.text().endswith("s")
        panel._cooldown_until["pet"] = time.monotonic() - 0.1
        panel._refresh_interaction_buttons()
        assert button.isEnabled()
        assert INTERACTION_LABELS["pet"] in button.text()
    finally:
        panel.close()
