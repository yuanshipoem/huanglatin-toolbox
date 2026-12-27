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


def test_sprite_ball_announces_a_fresh_badge_with_its_own_voice(qapp) -> None:
    """首次读取不补播旧徽章；真正新点亮的那枚，要在庆祝时被念出来。"""
    from core.sprite_medals import MEDAL_BY_ID
    from ui.floating_ball import FloatingBall

    ball = FloatingBall("测试")
    try:
        ball.set_mini_mode("sprite")
        base = {"stage": stage_for_xp(0), "name": "黄鼹鼠", "docs_words": 0}
        old_event = {
            "id": "old-badge",
            "kind": "achievement",
            "achievement_id": "first_page",
            "title": "平整的第一页",
        }
        ball.set_sprite_snapshot({**base, "pending_events": [old_event]})
        assert ball._sprite_speech_text == ""

        medal = MEDAL_BY_ID["first_dot"]
        fresh_event = {
            "id": "new-badge",
            "kind": "achievement",
            "achievement_id": "first_dot",
            "title": medal["title"],
        }
        ball.set_sprite_snapshot(
            {**base, "docs_words": 3, "pending_events": [old_event, fresh_event]}
        )
        expected = f"新徽章「{medal['title']}」点亮了！{medal['sprite']}"
        assert ball._sprite_speech_text == expected
        assert len(expected) <= 56  # 气泡不会把刚点亮的徽章名字或台词截掉。
        assert ball._sprite_speech_until > time.time()
        assert ball._sprite_celebrate_at >= 0
        assert ball._sprite_animator.frame(time.time()).action == "celebrate"

        # 同一份快照再次到来时，不重复念同一枚，也不把上一次的提醒续杯。
        ball._sprite_speech_until = 0.0
        ball._sprite_speech_text = ""
        ball._sprite_badge_current = ""
        ball.set_sprite_snapshot({**base, "docs_words": 3, "pending_events": [old_event, fresh_event]})
        assert ball._sprite_speech_text == ""

        # 旧事件没有 achievement_id 时，仍能稳妥地用事件标题提醒。
        legacy = {"id": "legacy-format", "kind": "achievement", "title": "旧格式的徽章"}
        ball.set_sprite_snapshot({**base, "docs_words": 3, "pending_events": [legacy]})
        assert ball._sprite_speech_text == "新徽章「旧格式的徽章」点亮了！"
    finally:
        ball.close()


def test_sprite_ball_announces_every_badge_unlocked_together_and_yields_to_new_speech(qapp) -> None:
    """一次同时点亮多枚时按顺序都念到；新提醒先显示，被打断的徽章稍后接着念。"""
    import time as _time

    from core.sprite_medals import MEDAL_BY_ID
    from ui.floating_ball import FloatingBall

    def line(mid: str) -> str:
        medal = MEDAL_BY_ID[mid]
        return f"新徽章「{medal['title']}」点亮了！{medal['sprite']}"

    ball = FloatingBall("测试")
    try:
        ball.set_mini_mode("sprite")
        base = {"stage": stage_for_xp(0), "name": "黄鼹鼠", "docs_words": 0}
        old = {"id": "old-batch", "kind": "achievement", "achievement_id": "first_page"}
        ball.set_sprite_snapshot({**base, "pending_events": [old]})
        fresh = [
            {"id": "new-a", "kind": "achievement", "achievement_id": "first_dot"},
            {"id": "new-b", "kind": "achievement", "achievement_id": "first_page"},
            {"id": "new-c", "kind": "achievement", "achievement_id": "first_hundred"},
        ]
        ball.set_sprite_snapshot(
            {**base, "docs_words": 120, "pending_events": [old, *fresh]}
        )
        # 窗口还没显示也先备好第一句；其余留在队列，等真正出现时再逐枚念。
        assert ball._sprite_speech_text == line("first_dot")
        assert ball._sprite_badge_current == line("first_dot")
        assert ball._sprite_badge_queue == [line("first_page"), line("first_hundred")]
        ball.show()
        qapp.processEvents()
        assert ball._sprite_speech_popup is not None
        assert ball._sprite_speech_popup.isVisible()
        assert ball._sprite_speech_popup._text == line("first_dot")
        assert ball._sprite_badge_timer.isActive()

        ball._show_next_sprite_badge_announcement()
        assert ball._sprite_speech_text == line("first_page")
        assert ball._sprite_badge_queue == [line("first_hundred")]
        assert ball._sprite_speech_popup._text == line("first_page")

        # 暂时收起时暂停消耗队列，回来时把剩下的接着念。
        ball.hide()
        qapp.processEvents()
        assert not ball._sprite_badge_timer.isActive()
        assert ball._sprite_badge_queue == [line("first_hundred")]
        ball.show()
        qapp.processEvents()
        assert ball._sprite_speech_text == line("first_page")
        assert ball._sprite_speech_popup.isVisible()
        assert ball._sprite_badge_timer.isActive()
        assert ball._sprite_badge_queue == [line("first_hundred")]

        # 点一下或别的场景先冒出一句：新台词立刻显示；正在念的和余下的都先让位。
        ball.set_sprite_speech("先歇口气，我再陪你慢慢写。", 4.0)
        assert ball._sprite_speech_text == "先歇口气，我再陪你慢慢写。"
        assert ball._sprite_badge_queue == [line("first_page"), line("first_hundred")]
        assert ball._sprite_badge_current == ""
        assert ball._sprite_badge_timer.isActive()

        # 哪怕这时误触了下一枚的定时器，也不能盖掉眼前的互动台词。
        ball._show_next_sprite_badge_announcement()
        assert ball._sprite_speech_text == "先歇口气，我再陪你慢慢写。"
        assert ball._sprite_badge_queue == [line("first_page"), line("first_hundred")]
        # 别的提醒又插进来，同样要把徽章继续往后排。
        ball.set_sprite_speech("慢慢来，先挑一件最要紧的事。", 2.0)
        assert ball._sprite_speech_text == "慢慢来，先挑一件最要紧的事。"
        assert ball._sprite_badge_queue == [line("first_page"), line("first_hundred")]
        assert ball._sprite_badge_timer.isActive()

        # 新台词说完后，被打断的那枚从头完整念起，后面的仍依次等着。
        ball._sprite_speech_until = _time.time() - 0.1
        ball._show_next_sprite_badge_announcement()
        assert ball._sprite_speech_text == line("first_page")
        assert ball._sprite_badge_current == line("first_page")
        assert ball._sprite_speech_popup._text == line("first_page")
        assert ball._sprite_badge_queue == [line("first_hundred")]
        assert ball._sprite_badge_timer.isActive()
    finally:
        ball.close()


def test_new_badge_waits_for_a_sprite_line_that_is_already_showing(qapp) -> None:
    """徽章刷新恰逢别的台词还在说话：不抢话，也不把它悄悄吞掉。"""
    import time as _time

    from core.sprite_medals import MEDAL_BY_ID
    from ui.floating_ball import FloatingBall

    ball = FloatingBall("测试")
    try:
        ball.set_mini_mode("sprite")
        ball.show()
        qapp.processEvents()
        ball.set_sprite_speech("先歇口气，我再陪你慢慢写。", 4.0)
        medal = MEDAL_BY_ID["first_hundred"]
        line = f"新徽章「{medal['title']}」点亮了！{medal['sprite']}"

        ball._queue_sprite_badge_announcements([line])
        assert ball._sprite_speech_text == "先歇口气，我再陪你慢慢写。"
        assert ball._sprite_badge_queue == [line]
        assert ball._sprite_badge_current == ""
        assert ball._sprite_badge_timer.isActive()
        ball._show_next_sprite_badge_announcement()
        assert ball._sprite_speech_text == "先歇口气，我再陪你慢慢写。"

        ball._sprite_speech_until = _time.time() - 0.1
        ball._show_next_sprite_badge_announcement()
        assert ball._sprite_speech_text == line
        assert ball._sprite_badge_current == line
        assert ball._sprite_badge_queue == []
        assert ball._sprite_speech_popup._text == line
    finally:
        ball.close()


def test_badges_unlocked_in_later_snapshots_join_the_queue_without_cutting_in(qapp) -> None:
    """先拿一枚，写着写着又拿一枚：后面的接着排，不冲掉正在念或还在等的徽章。"""
    import time as _time

    from core.sprite_medals import MEDAL_BY_ID
    from ui.floating_ball import FloatingBall

    def line(mid: str) -> str:
        medal = MEDAL_BY_ID[mid]
        return f"新徽章「{medal['title']}」点亮了！{medal['sprite']}"

    ball = FloatingBall("测试")
    try:
        ball.set_mini_mode("sprite")
        ball.show()
        qapp.processEvents()
        base = {"stage": stage_for_xp(0), "name": "黄鼹鼠", "docs_words": 0}
        old = {"id": "old", "kind": "achievement", "achievement_id": "first_page"}
        ball.set_sprite_snapshot({**base, "pending_events": [old]})
        first = {"id": "new-a", "kind": "achievement", "achievement_id": "first_dot"}
        ball.set_sprite_snapshot({**base, "docs_words": 3, "pending_events": [old, first]})
        assert ball._sprite_speech_text == line("first_dot")
        assert ball._sprite_badge_current == line("first_dot")

        second = {"id": "new-b", "kind": "achievement", "achievement_id": "first_page"}
        third = {"id": "new-c", "kind": "achievement", "achievement_id": "first_hundred"}
        ball.set_sprite_snapshot(
            {**base, "docs_words": 120, "pending_events": [old, first, second, third]}
        )
        # 当前这枚照常说完；新点亮的两枚排在后面，并续上计时器。
        assert ball._sprite_speech_text == line("first_dot")
        assert ball._sprite_badge_current == line("first_dot")
        assert ball._sprite_badge_queue == [line("first_page"), line("first_hundred")]
        assert ball._sprite_speech_popup._text == line("first_dot")
        assert ball._sprite_badge_timer.isActive()

        # 再次收到同一份快照不会重复排队，也不会重置当前徽章的进度。
        until = ball._sprite_speech_until
        ball.set_sprite_snapshot(
            {**base, "docs_words": 120, "pending_events": [old, first, second, third]}
        )
        assert ball._sprite_speech_until == until
        assert ball._sprite_badge_queue == [line("first_page"), line("first_hundred")]

        ball._sprite_speech_until = _time.time() - 0.1
        ball._show_next_sprite_badge_announcement()
        assert ball._sprite_badge_current == line("first_page")
        assert ball._sprite_badge_queue == [line("first_hundred")]
        assert ball._sprite_speech_popup._text == line("first_page")
        assert ball._sprite_badge_timer.isActive()
    finally:
        ball.close()


def test_quiet_mode_cancels_current_and_waiting_badges_immediately(qapp) -> None:
    """勿扰不是把徽章藏起来攒着：当下就收掉，关掉勿扰后也不补播。"""
    from ui.floating_ball import FloatingBall

    ball = FloatingBall("测试")
    try:
        ball.set_mini_mode("sprite")
        ball.show()
        qapp.processEvents()
        base = {"stage": stage_for_xp(0), "name": "黄鼹鼠", "docs_words": 0}
        old = {"id": "old", "kind": "achievement", "achievement_id": "first_page"}
        ball.set_sprite_snapshot({**base, "pending_events": [old]})
        fresh = [
            {"id": "new-a", "kind": "achievement", "achievement_id": "first_dot"},
            {"id": "new-b", "kind": "achievement", "achievement_id": "first_page"},
            {"id": "new-c", "kind": "achievement", "achievement_id": "first_hundred"},
        ]
        ball.set_sprite_snapshot(
            {**base, "docs_words": 120, "pending_events": [old, *fresh]}
        )
        bubble = ball._sprite_speech_popup
        assert bubble.isVisible()
        assert ball._sprite_badge_queue and ball._sprite_badge_timer.isActive()

        ball.set_sprite_preferences(quiet=True)
        assert ball._sprite_badge_current == ""
        assert ball._sprite_badge_queue == []
        assert not ball._sprite_badge_timer.isActive()
        assert ball._sprite_speech_text == ""
        assert ball._sprite_speech_until == 0.0
        assert not bubble.isVisible()

        ball.set_sprite_preferences(quiet=False)
        assert ball._sprite_badge_current == ""
        assert ball._sprite_badge_queue == []
        assert not ball._sprite_badge_timer.isActive()
        assert not bubble.isVisible()
    finally:
        ball.close()


def test_hiding_sprite_pauses_current_badge_and_resumes_its_remaining_time(qapp) -> None:
    """暂时收起时，墙钟继续走也不能把当前徽章跳过去；回来先补足它的剩余时长。"""
    import time as _time

    from core.sprite_medals import MEDAL_BY_ID
    from ui.floating_ball import FloatingBall

    def line(mid: str) -> str:
        medal = MEDAL_BY_ID[mid]
        return f"新徽章「{medal['title']}」点亮了！{medal['sprite']}"

    ball = FloatingBall("测试")
    try:
        ball.set_mini_mode("sprite")
        ball.show()
        qapp.processEvents()
        base = {"stage": stage_for_xp(0), "name": "黄鼹鼠", "docs_words": 0}
        old = {"id": "old", "kind": "achievement", "achievement_id": "first_page"}
        ball.set_sprite_snapshot({**base, "pending_events": [old]})
        fresh = [
            {"id": "new-a", "kind": "achievement", "achievement_id": "first_dot"},
            {"id": "new-b", "kind": "achievement", "achievement_id": "first_page"},
            {"id": "new-c", "kind": "achievement", "achievement_id": "first_hundred"},
        ]
        ball.set_sprite_snapshot(
            {**base, "docs_words": 120, "pending_events": [old, *fresh]}
        )
        bubble = ball._sprite_speech_popup
        assert ball._sprite_badge_current == line("first_dot")

        ball.hide()
        qapp.processEvents()
        stored = ball._sprite_badge_paused_remaining
        assert stored is not None and stored > 5.0
        assert not ball._sprite_badge_timer.isActive()
        assert not bubble.isVisible()
        # 模拟已经收起了很久，原先记下的墙钟截止时间早就过去了。
        ball._sprite_speech_until = _time.time() - 99.0
        ball.show()
        qapp.processEvents()
        remaining = ball._sprite_speech_until - _time.time()
        assert remaining > 4.0
        assert ball._sprite_badge_current == line("first_dot")
        assert ball._sprite_speech_text == line("first_dot")
        assert ball._sprite_badge_queue == [line("first_page"), line("first_hundred")]
        assert bubble.isVisible()
        assert bubble._text == line("first_dot")
        assert ball._sprite_badge_timer.isActive()
    finally:
        ball.close()


def test_switching_away_from_agent_view_really_clears_badge_broadcast(qapp) -> None:
    """切换成天气/水屏时收起当前徽章；切回默认屏幕也不让旧气泡闪出来。"""
    from core.sprite_medals import MEDAL_BY_ID
    from ui.floating_ball import FloatingBall

    ball = FloatingBall("测试")
    try:
        ball.set_mini_mode("sprite")
        ball.show()
        qapp.processEvents()
        base = {"stage": stage_for_xp(0), "name": "黄鼹鼠", "docs_words": 0}
        old = {"id": "old", "kind": "achievement", "achievement_id": "first_page"}
        ball.set_sprite_snapshot({**base, "pending_events": [old]})
        fresh = [
            {"id": "new-a", "kind": "achievement", "achievement_id": "first_dot"},
            {"id": "new-b", "kind": "achievement", "achievement_id": "first_page"},
        ]
        ball.set_sprite_snapshot(
            {**base, "docs_words": 120, "pending_events": [old, *fresh]}
        )
        bubble = ball._sprite_speech_popup
        expected = f"新徽章「{MEDAL_BY_ID['first_dot']['title']}」点亮了！"
        assert ball._sprite_speech_text.startswith(expected)
        assert bubble.isVisible()

        ball.set_view("weather")
        assert ball._sprite_badge_current == ""
        assert ball._sprite_badge_queue == []
        assert not ball._sprite_badge_timer.isActive()
        assert ball._sprite_speech_text == ""
        assert ball._sprite_speech_until == 0.0
        assert not bubble.isVisible()

        ball.set_view("agent")
        assert ball._sprite_badge_current == ""
        assert ball._sprite_badge_queue == []
        assert not ball._sprite_badge_timer.isActive()
        assert ball._sprite_speech_text == ""
        assert not bubble.isVisible()
    finally:
        ball.close()


def test_sprite_badge_speech_is_visible_beside_ball_without_covering_celebration(qapp) -> None:
    """真实气泡要显示在桌宠身旁：整句不截断，不压住屏幕里庆祝的小精灵。"""
    from PySide6.QtGui import QFontMetricsF

    from core.sprite_medals import MEDAL_BY_ID
    from ui.floating_ball import FloatingBall

    ball = FloatingBall("测试")
    try:
        ball.set_mini_mode("sprite")
        ball.show()
        qapp.processEvents()
        base = {"stage": stage_for_xp(0), "name": "黄鼹鼠", "docs_words": 0}
        old = {"id": "old", "kind": "achievement", "achievement_id": "first_page"}
        ball.set_sprite_snapshot({**base, "pending_events": [old]})
        medal = MEDAL_BY_ID["first_dot"]
        fresh = {
            "id": "fresh",
            "kind": "achievement",
            "achievement_id": "first_dot",
            "title": medal["title"],
        }
        ball.set_sprite_snapshot(
            {**base, "docs_words": 3, "pending_events": [old, fresh]}
        )
        bubble = ball._sprite_speech_popup
        assert bubble is not None
        assert bubble.isVisible()
        expected = f"新徽章「{medal['title']}」点亮了！{medal['sprite']}"
        assert bubble._text == expected
        assert "".join(bubble._lines) == expected
        assert len(bubble._lines) >= 2
        metrics = QFontMetricsF(bubble._font)
        assert all(
            metrics.horizontalAdvance(line) <= bubble._TEXT_WIDTH + 16
            for line in bubble._lines
        )
        # 气泡在球外侧，而不是盖在 177×177 的屏幕小精灵脸上。
        assert not bubble.geometry().intersects(ball.geometry())
        available = ball.screen().availableGeometry()
        assert available.contains(bubble.geometry())
        rendered = bubble.grab().toImage()
        assert not rendered.isNull()
        dark_pixels = 0
        for y in range(32, min(rendered.height(), 120), 3):
            for x in range(24, rendered.width() - 24, 3):
                color = rendered.pixelColor(x, y)
                if color.red() < 100 and color.green() < 90 and color.blue() < 90:
                    dark_pixels += 1
        assert dark_pixels > 30  # 文字真的画出来了，不再只是把文案存进状态里。

        ball.set_sprite_preferences(quiet=True)
        assert not bubble.isVisible()
    finally:
        ball.close()


def test_every_badge_announcement_wraps_without_losing_the_original_line(qapp) -> None:
    from core.sprite_medals import MEDALS
    from ui.floating_ball import FloatingBall, _SpriteSpeechBubble

    ball = FloatingBall("测试")
    try:
        bubble = _SpriteSpeechBubble(ball)
        for medal in MEDALS:
            full = f"新徽章「{medal['title']}」点亮了！{medal['sprite']}"
            lines = bubble._wrap(full)
            assert "".join(lines) == full
            assert len(lines) <= 4
            assert ball._badge_id_for_announcement(full) == medal["id"]
        assert ball._badge_id_for_announcement("新徽章「并不存在」点亮了！") == ""
        assert ball._badge_id_for_announcement("普通的一句提醒。") == ""
    finally:
        ball.close()


def test_badge_announcement_bubble_carries_the_real_colored_medal_picture(qapp) -> None:
    """报喜不只报名字：气泡左侧摆着刚点亮的那枚彩色像素徽章，普通台词不带图。"""
    from core.sprite import stage_for_xp
    from ui.floating_ball import FloatingBall

    ball = FloatingBall("测试")
    try:
        ball.set_mini_mode("sprite")
        ball.show()
        qapp.processEvents()
        base = {"stage": stage_for_xp(0), "name": "黄鼹鼠", "docs_words": 0}
        old = {"id": "old", "kind": "achievement", "achievement_id": "first_page"}
        ball.set_sprite_snapshot({**base, "pending_events": [old]})
        fresh = {"id": "fresh", "kind": "achievement", "achievement_id": "first_dot"}
        ball.set_sprite_snapshot({**base, "docs_words": 3, "pending_events": [old, fresh]})
        bubble = ball._sprite_speech_popup
        assert bubble is not None and bubble.isVisible()
        assert bubble._badge_id == "first_dot"
        assert bubble._badge_pixmap.width() == bubble._badge_pixmap.height() == 42
        rendered = bubble.grab().toImage()
        rect = bubble._badge_rect
        assert rect.isValid() and rect.width() == rect.height() == 42
        colored = 0
        for y in range(int(rect.top()), int(rect.bottom())):
            for x in range(int(rect.left()), int(rect.right())):
                color = rendered.pixelColor(x, y)
                spread = max(color.red(), color.green(), color.blue()) - min(
                    color.red(), color.green(), color.blue()
                )
                if color.alpha() > 128 and spread > 35:
                    colored += 1
        assert colored > 100  # 金色边、绿色点缀都在，不是拿一个空矩形占位。

        ball.set_sprite_speech("普通的一句提醒。", 3)
        assert bubble._text == "普通的一句提醒。"
        assert bubble._badge_id == ""
        assert bubble._badge_pixmap.isNull()
        assert not bubble._badge_rect.isValid()

        ball.set_sprite_preferences(quiet=True)
    finally:
        ball.close()


def test_real_sprite_ball_reports_whether_the_speech_bubble_actually_showed(qapp) -> None:
    """提醒方要能分辨“气泡已亮出来”和“勿扰/没显示”，空台词也不能打断报喜。"""
    from core.sprite import stage_for_xp
    from ui.floating_ball import FloatingBall

    ball = FloatingBall("测试")
    try:
        ball.set_mini_mode("sprite")
        ball.show()
        qapp.processEvents()
        base = {"stage": stage_for_xp(0), "name": "黄鼹鼠", "docs_words": 0}
        old = {"id": "old", "kind": "achievement", "achievement_id": "first_page"}
        ball.set_sprite_snapshot({**base, "pending_events": [old]})
        fresh = {"id": "fresh", "kind": "achievement", "achievement_id": "first_dot"}
        ball.set_sprite_snapshot({**base, "docs_words": 3, "pending_events": [old, fresh]})
        bubble = ball._sprite_speech_popup
        current_badge = ball._sprite_badge_current
        assert bubble is not None and bubble.isVisible()
        assert ball.set_sprite_speech("   ", 4.0) is False
        assert ball._sprite_badge_current == current_badge
        assert bubble.isVisible() and bubble._badge_id == "first_dot"

        assert ball.set_sprite_speech("先歇口气，我再陪你慢慢写。", 4.0) is True
        assert bubble.isVisible() and bubble._text == "先歇口气，我再陪你慢慢写。"
        assert bubble._badge_id == ""

        ball.set_sprite_preferences(quiet=True)
        assert not bubble.isVisible()
        assert ball.set_sprite_speech("勿扰时不该显示。", 4.0) is False
        assert not bubble.isVisible()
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
