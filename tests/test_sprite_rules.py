"""屏幕小精灵成长系统的规则测试：互动、每日目标、成就、配饰与面板。"""

from __future__ import annotations

import zipfile
from pathlib import Path

from core.sprite_medals import MEDAL_BY_ID
from core.sprite import SpriteTracker, sprite_file_for_data_dir
from core.sprite_rules import (
    ACCESSORIES,
    bond_level_for,
    daily_goal_value,
    goal_progress,
    unlocked_accessories,
)
from core.storage import atomic_write_json, read_json_object


def _write_docx(path: Path, text: str) -> None:
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", xml)


def test_bond_levels_and_accessory_unlocks() -> None:
    assert bond_level_for(0)["level"] == 1
    assert bond_level_for(80)["name"] == "熟悉"
    assert bond_level_for(500)["name"] == "羁绊"
    assert bond_level_for(500)["is_max"] is True
    assert unlocked_accessories(0) == []
    assert unlocked_accessories(350) == ["leaf_hat"]
    assert unlocked_accessories(500) == ["leaf_hat", "scarf", "star_pin"]
    assert {item["id"] for item in ACCESSORIES} == {"leaf_hat", "scarf", "star_pin"}


def test_daily_goal_values() -> None:
    assert daily_goal_value(0) == 0
    assert daily_goal_value(300) == 300
    assert daily_goal_value(999) == 300
    assert goal_progress(120, 0)["enabled"] is False
    assert goal_progress(120, 200)["done"] is False
    assert goal_progress(200, 200)["done"] is True
    assert goal_progress(200, 200)["remaining"] == 0


def test_interactions_raise_bond_cap_daily_points_and_feed_once(tmp_path: Path) -> None:
    tracker = SpriteTracker(sprite_file_for_data_dir(tmp_path))
    now = 1_700_000_000.0
    tracker.scan([], now=now)

    first = tracker.record_interaction("pet", now=now + 1)
    assert first["ok"] is True
    assert first["snapshot"]["bond"] == 3
    assert first["snapshot"]["mood"] == 65
    for index in range(10):
        tracker.record_interaction("pet", now=now + 10 + index * 5)
    capped = tracker.snapshot(now=now + 100)
    assert capped["bond"] == 20  # 每日默契总上限 20
    assert capped["today_bond"] == 20

    fed = tracker.record_interaction("feed", now=now + 101)
    assert fed["ok"] is True
    assert fed["snapshot"]["total_xp"] == 80
    feed_again = tracker.record_interaction("feed", now=now + 102)
    assert feed_again["ok"] is False
    assert "已经喂过" in feed_again["message"]

    asleep = tracker.record_interaction("nap", now=now + 103)
    assert asleep["snapshot"]["napping"] is True
    awake = tracker.record_interaction("wake", now=now + 104)
    assert awake["snapshot"]["napping"] is False
    unknown = tracker.record_interaction("dance", now=now + 105)
    assert unknown["ok"] is False


def test_daily_goal_rewards_once_and_writes_memory(tmp_path: Path) -> None:
    docx = tmp_path / "note.docx"
    _write_docx(docx, "甲" * 10)
    tracker = SpriteTracker(sprite_file_for_data_dir(tmp_path))
    tools = [{"id": "t1", "name": "论文", "path": str(docx)}]
    tracker.scan(tools, now=1_700_000_000.0)

    _write_docx(docx, "甲" * 210)
    grown = tracker.scan(tools, now=1_700_000_010.0, daily_goal=200)
    assert grown["today_words"] == 200
    assert grown["goal"]["done"] is True
    assert grown["bond"] == 10
    assert any(event.get("kind") == "goal" for event in grown["pending_events"])
    assert any(item.get("kind") == "goal" for item in grown["memories"])

    again = tracker.scan(tools, now=1_700_000_020.0, daily_goal=200)
    assert again["bond"] == 10  # 同一天不重复发奖励


def test_achievements_and_memories_are_created(tmp_path: Path) -> None:
    docx = tmp_path / "note.docx"
    _write_docx(docx, "甲" * 3)
    tracker = SpriteTracker(sprite_file_for_data_dir(tmp_path))
    tools = [{"id": "t1", "name": "论文", "path": str(docx)}]
    tracker.scan(tools, now=1_700_000_000.0)

    _write_docx(docx, "甲" * 5)
    grown = tracker.scan(tools, now=1_700_000_010.0)
    unlocked = {item["id"] for item in grown["achievements"] if item["unlocked"]}
    assert "first_word" in unlocked
    badge_events = [event for event in grown["pending_events"] if event.get("kind") == "achievement"]
    assert badge_events
    # 实时解锁事件带着画馆里的同一枚徽章 id 与标题，屏幕小精灵才能叫对名字。
    assert all(event.get("achievement_id") in MEDAL_BY_ID for event in badge_events)
    assert all(event.get("title") == MEDAL_BY_ID[event["achievement_id"]]["title"] for event in badge_events)
    assert any(item.get("kind") == "achievement" for item in grown["memories"])


def test_accessories_require_bond_and_can_be_equipped(tmp_path: Path) -> None:
    tracker = SpriteTracker(sprite_file_for_data_dir(tmp_path))
    tracker.scan([], now=1_700_000_000.0)
    assert tracker.equip_accessory("scarf") is False

    path = sprite_file_for_data_dir(tmp_path)
    payload, error = read_json_object(path)
    assert error == ""
    assert isinstance(payload, dict)
    payload["bond"] = 500
    payload["mood"] = 80
    atomic_write_json(path, payload)

    assert tracker.equip_accessory("scarf") is True
    snap = tracker.snapshot(now=1_700_000_010.0)
    assert snap["equipped"] == "scarf"
    assert {item["id"] for item in snap["accessories"] if item["unlocked"]} == {
        "leaf_hat",
        "scarf",
        "star_pin",
    }
    assert tracker.equip_accessory("unknown") is False


def test_sprite_panel_shows_and_triggers_interactions_and_accessories(qapp) -> None:
    from ui.sprite_panel import SpritePanel

    # 直接构造完整快照，验证面板的文字、按钮与回调。
    snapshot = {
        "stage": {"level": 3, "stage_name": "成长期", "progress": 0.25, "is_max": False, "stage_next": 4000, "stage_next_name": "成熟期"},
        "files": 1,
        "docs_words": 1200,
        "today_words": 120,
        "today_minutes": 6,
        "total_xp": 3000,
        "bond": 500,
        "bond_level": bond_level_for(500),
        "mood": 80,
        "mood_label": "开心",
        "goal": goal_progress(120, 300),
        "today_feed_used": False,
        "today_interactions": 2,
        "napping": False,
        "streak": {"current": 4, "best": 7, "today_done": True},
        "accessories": [
            {"id": "leaf_hat", "name": "叶芽帽", "desc": "信赖之后戴上的小叶子", "unlocked": True, "equipped": False},
            {"id": "scarf", "name": "小围巾", "desc": "羁绊之后系上的暖色围巾", "unlocked": True, "equipped": False},
            {"id": "star_pin", "name": "星星发卡", "desc": "羁绊之后别在耳边的星光", "unlocked": True, "equipped": False},
        ],
        "equipped": "",
        "documents": [{"name": "论文", "words": 1200, "gain_words": 120}],
        "memories": [{"date": "2026-12-16T10:00:00", "title": "初次落笔", "detail": "写下第一段新文字"}],
        "achievements": [{"id": "first_word", "title": "初次落笔", "desc": "写下第一段新文字", "unlocked": True, "at": "2026-12-16T10:00:00"}],
    }
    interactions: list[str] = []
    equips: list[str] = []
    panel = SpritePanel(
        snapshot,
        name="黄鼹鼠",
        on_interact=interactions.append,
        on_equip=equips.append,
    )
    assert "黄鼹鼠" in panel.title_label.text()
    assert "成长期" in panel.title_label.text()
    assert "今日目标" in panel.goal_label.text()
    assert "连续写作 4 天" in panel.streak_label.text()
    assert "1/1" in panel.achievement_summary.text()
    panel.interact_buttons["pet"].click()
    panel.interact_buttons["feed"].click()
    assert interactions == ["pet", "feed"]
    panel.accessory_buttons["scarf"].click()
    assert equips == ["scarf"]
    panel.close()


def test_sprite_watch_thread_processes_interaction(qapp, tmp_path: Path) -> None:
    import time

    from ui.sprite_watch import SpriteWatchThread

    thread = SpriteWatchThread(tmp_path, [], daily_goal=300)
    results: list[tuple[str, dict]] = []
    thread.interactionResult.connect(lambda action, result: results.append((action, result)))
    thread.start()
    try:
        thread.request_interaction("pet")
        deadline = time.time() + 5.0
        while not results and time.time() < deadline:
            qapp.processEvents()
            time.sleep(0.01)
    finally:
        thread.stop()
    assert results
    action, result = results[0]
    assert action == "pet"
    assert result["ok"] is True
    assert result["snapshot"]["bond"] == 3
