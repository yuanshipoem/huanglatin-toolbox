from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from core import scenes as scenes_module
from core.scenes import (
    Automation,
    Scene,
    SceneAction,
    SceneStore,
    SceneStoreError,
    due_automations,
    missed_triggers,
    next_run_at,
    next_run_text,
    normalize_time,
    normalize_weekdays,
)


def _action(kind: str = "launch_tool", **extra) -> SceneAction:
    base = {"kind": kind}
    base.update(extra)
    return SceneAction.from_dict(base)


def test_action_and_scene_normalization() -> None:
    action = SceneAction.from_dict(
        {
            "kind": "start_focus",
            "minutes": 999,
            "delay_seconds": 99,
            "text": "  " + "提醒" * 400,
        },
        strict=False,
    )
    assert action.minutes == 180
    assert action.delay_seconds == 30
    assert len(action.text) == 500
    with pytest.raises(ValueError, match="至少选择一天"):
        normalize_weekdays([])
    with pytest.raises(ValueError, match="至少选择一天"):
        normalize_weekdays(3)  # type: ignore[arg-type]
    assert normalize_weekdays([6, 0, 6, True, 9, "1"]) == (0, 6)  # type: ignore[list-item]
    assert normalize_time("8:05") == "08:05"
    for bad in ("24:00", "08:60", "8点", ""):
        with pytest.raises(ValueError):
            normalize_time(bad)
    with pytest.raises(ValueError, match="场景动作格式异常"):
        Scene.from_dict({"name": "坏场景", "actions": {}}, strict=True)
    one = Scene.from_dict(
        {
            "name": "坏动作被跳过",
            "actions": [{"kind": "unknown"}, {"kind": "notify", "text": "hi"}],
            "icon": "not-real",
            "color": "neon",
        },
        strict=False,
    )
    assert len(one.actions) == 1
    assert one.icon == "layers" and one.color == "orange"


def test_scene_store_crud_round_trip_and_cascade(tmp_path: Path) -> None:
    path = tmp_path / "scenes.json"
    store = SceneStore(path)
    scene = store.add_scene(
        "早晨写论文",
        "先打开文献，再专注 25 分钟",
        [
            _action(tool_id="tool-1", tool_name="文献"),
            _action("start_focus", minutes=25),
            _action("notify", text="开始写吧"),
        ],
        icon="star",
        color="teal",
    )
    auto = store.add_automation("工作日开工", scene.id, "8:05", [0, 1, 2, 3, 4])
    duplicate = store.duplicate_scene(scene.id)
    assert duplicate.id != scene.id
    assert {a.id for a in duplicate.actions}.isdisjoint({a.id for a in scene.actions})
    assert store.move_scene(duplicate.id, -1) is True
    assert store.scenes[0].id == duplicate.id
    assert store.automations_for(duplicate.id) == []

    reloaded = SceneStore(path)
    assert [s.name for s in reloaded.scenes] == [duplicate.name, "早晨写论文"]
    loaded_auto = reloaded.automations[0]
    assert loaded_auto.time_hhmm == "08:05"
    assert loaded_auto.weekdays == (0, 1, 2, 3, 4)
    assert loaded_auto.schedule_text == "工作日 08:05"
    assert reloaded.scenes[1].actions[1].minutes == 25

    reloaded.update_scene(
        scene.id,
        "新名称",
        "新说明",
        [_action("launch_tool", tool_id="tool-2", tool_name="排版")],
        icon="edit",
        color="blue",
    )
    changed = reloaded.scene(scene.id)
    assert changed and changed.name == "新名称" and changed.icon == "edit"
    reloaded.update_automation(auto.id, "改到晚上", scene.id, "21:30", [5, 6], False)
    assert reloaded.automation(auto.id).schedule_text == "周末 21:30"
    assert reloaded.automation(auto.id).last_fired_on == ""

    now = datetime(2026, 12, 25, 8, 5, 10)
    assert reloaded.mark_fired(auto.id, now) is True
    assert reloaded.record_result(auto.id, "success", "全部完成", now) is True
    reloaded.set_automation_enabled(auto.id, True)
    assert reloaded.mark_fired(auto.id, now) is True
    assert reloaded.record_result(auto.id, "partial", "一项未成功", now) is True
    again = SceneStore(path).automation(auto.id)
    assert again and again.last_status == "partial" and again.last_fired_on == "2026-12-25"
    assert again.last_result_at == "2026-12-25 08:05"

    assert reloaded.delete_scene(scene.id) == (True, 1)
    assert reloaded.scene(scene.id) is None
    assert reloaded.automation(auto.id) is None
    assert SceneStore(path).scenes[0].id == duplicate.id


def test_saving_a_scene_requires_at_least_one_action(tmp_path: Path) -> None:
    path = tmp_path / "scenes.json"
    store = SceneStore(path)
    with pytest.raises(ValueError, match="至少需要一个动作"):
        Scene.from_dict({"name": "空场景", "actions": []}, strict=True)
    with pytest.raises(ValueError, match="至少需要一个动作"):
        store.add_scene("空场景", "", [])
    assert store.scenes == [] and not path.exists()

    scene = store.add_scene("有内容", "", [_action("notify", text="开始吧")])
    with pytest.raises(ValueError, match="至少需要一个动作"):
        store.update_scene(scene.id, "有内容", "", [])
    assert store.scene(scene.id).actions == scene.actions
    assert len(SceneStore(path).scene(scene.id).actions) == 1


def test_scene_store_save_failure_rolls_back(tmp_path: Path, monkeypatch) -> None:
    store = SceneStore(tmp_path / "scenes.json")
    scene = store.add_scene("保留场景", "", [_action("notify", text="ok")])
    second = store.add_scene("第二个", "", [_action("notify", text="也在")])
    auto = store.add_automation("原本的定时", scene.id, "09:00", [0])

    def fail(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(scenes_module, "atomic_write_json", fail)
    with pytest.raises(SceneStoreError, match="disk full"):
        store.add_scene("写不进去", "", [_action("notify", text="no")])
    with pytest.raises(SceneStoreError):
        store.update_scene(scene.id, "改名", "", scene.actions)
    with pytest.raises(SceneStoreError):
        store.delete_scene(scene.id)
    before_ids = [item.id for item in store.scenes]
    # Bool-returning operations used by inline controls report failure instead of throwing.
    assert store.move_scene(before_ids[0], 1) is False
    assert store.set_automation_enabled(auto.id, False) is False
    assert store.delete_automation(auto.id) is False
    assert store.scenes == [scene, second]
    assert [item.id for item in store.automations] == [auto.id]
    assert store.mark_fired(auto.id, datetime(2026, 12, 25, 9, 0)) is False
    assert store.automation(auto.id).last_fired_on == ""
    assert store.record_result(auto.id, "success", "不会保存") is False
    assert store.automation(auto.id).last_status == ""


def test_store_load_skips_orphan_and_duplicate_records(tmp_path: Path) -> None:
    path = tmp_path / "scenes.json"
    path.write_text(
        """
        {
          "version": 1,
          "scenes": [
            {"id": "s1", "name": "有效", "actions": [{"kind": "notify", "text": "好"}]},
            {"id": "s1", "name": "重复编号", "actions": []},
            {"id": "s2", "name": "", "actions": []}
          ],
          "automations": [
            {"id": "a1", "name": "有效", "scene_id": "s1", "time_hhmm": "07:00", "weekdays": [0]},
            {"id": "a2", "name": "孤立", "scene_id": "gone", "time_hhmm": "07:00", "weekdays": [0]},
            {"id": "a1", "name": "重复", "scene_id": "s1", "time_hhmm": "08:00", "weekdays": [1]}
          ]
        }
        """,
        encoding="utf-8",
    )
    original = path.read_text(encoding="utf-8")
    store = SceneStore(path)
    assert [s.id for s in store.scenes] == ["s1"]
    assert [a.id for a in store.automations] == ["a1"]
    assert store.read_only_reason and "只读" in store.read_only_reason
    assert any("只读" in warning for warning in store.warnings)
    with pytest.raises(SceneStoreError, match="只读"):
        store.add_scene("不应写入", "", [_action("notify", text="no")])
    assert store.mark_fired("a1", datetime(2026, 12, 25, 7, 0)) is False
    assert store.record_result("a1", "success", "不应写入") is False
    assert path.read_text(encoding="utf-8") == original


def test_due_next_and_missed_are_local_and_no_catch_up() -> None:
    every_day = Automation("每天", "s1", "08:30", (0, 1, 2, 3, 4, 5, 6), last_fired_on="2026-12-24")
    weekday = Automation("工作日", "s1", "09:00", (0, 1, 2, 3, 4))
    paused = Automation("停了", "s1", "08:30", (0, 1, 2, 3, 4, 5, 6), enabled=False)
    friday = datetime(2026, 12, 25, 8, 30, 10)
    assert [a.id for a in due_automations([every_day, weekday, paused], friday)] == [every_day.id]
    # Same day is only fired once.
    every_day.last_fired_on = "2026-12-25"
    assert due_automations([every_day], friday) == []
    # Friday 09:01 -> next weekday run is Monday 09:00.
    next_monday = next_run_at(weekday, datetime(2026, 12, 25, 9, 1))
    assert next_monday == datetime(2026, 12, 28, 9, 0)
    assert next_run_text(weekday, datetime(2026, 12, 25, 8, 59)) == "今天 09:00"
    assert next_run_text(paused, friday) == "已暂停，不会自动运行"
    assert next_run_at(Automation("坏表", "s1", "99:99", (0,)), friday) is None

    # Sleep from Saturday morning to Monday morning: weekend reminders were missed,
    # current-minute tasks are not returned as missed.
    weekend = Automation("周末问候", "s1", "10:00", (5, 6))
    monday_ten = Automation("当前分钟工作日", "s1", "10:00", (0, 1, 2, 3, 4))
    since = datetime(2026, 12, 26, 9, 0)
    now = datetime(2026, 12, 28, 10, 0)
    missed = missed_triggers([weekend, monday_ten], since, now)
    assert [when for _item, when in missed] == [
        datetime(2026, 12, 26, 10, 0),
        datetime(2026, 12, 27, 10, 0),
    ]
    weekend.last_fired_on = "2026-12-27"
    assert [
        when for _item, when in missed_triggers([weekend], since, now)
    ] == [datetime(2026, 12, 26, 10, 0)]
