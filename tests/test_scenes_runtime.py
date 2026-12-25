from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path

from core import scenes as scenes_module
from core.scenes import Automation, Scene, SceneAction, SceneStore
from ui.scene_executor import SceneExecutor, action_summary, describe_report
from ui.scene_scheduler import SceneScheduler


def _wait_until(app, predicate, timeout: float = 2.0) -> None:
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.005)
    assert predicate(), "timed out waiting for Qt signal/event"


def _action(kind: str, **extra) -> SceneAction:
    raw = {"kind": kind}
    raw.update(extra)
    return SceneAction.from_dict(raw)


def test_executor_runs_in_order_keeps_going_and_reports_each_step(qapp) -> None:
    calls: list[str] = []
    scene = Scene(
        "组合动作",
        actions=[
            _action("notify", text="先提醒"),
            _action("launch_tool", tool_id="missing", tool_name="坏工具"),
            _action("open_folder", path="C:/不存在"),
        ],
    )

    def dispatch(action: SceneAction):
        calls.append(action.kind)
        if action.kind == "notify":
            return True, "提醒已出现"
        if action.kind == "launch_tool":
            raise RuntimeError("闹脾气")
        return False, "找不到路径"

    executor = SceneExecutor(dispatch)
    started: list[dict] = []
    stepped: list[dict] = []
    finished: list[dict] = []
    executor.runStarted.connect(started.append)
    executor.stepFinished.connect(lambda report, item: stepped.append(item))
    executor.runFinished.connect(finished.append)
    assert executor.run(scene) is True
    assert executor.running is True
    # Serial: another manual/scheduled request is ignored while one is running.
    assert executor.run(scene) is False
    _wait_until(qapp, lambda: bool(finished))
    assert executor.running is False
    assert calls == ["notify", "launch_tool", "open_folder"]
    assert len(started) == len(finished) == 1
    assert len(stepped) == 3
    report = finished[0]
    assert report["total"] == 3 and report["succeeded"] == 1 and report["failed"] == 2
    assert report["ok"] is False and report["cancelled"] is False
    assert [item["ok"] for item in report["items"]] == [True, False, False]
    assert "闹脾气" in report["items"][1]["message"]
    assert report["finished_at"]
    ok, summary = describe_report(report)
    assert ok is False and "完成 1/3" in summary and "2 项未成功" in summary


def test_executor_cancel_keeps_finished_steps_and_marks_rest_remaining(qapp) -> None:
    calls: list[str] = []
    scene = Scene(
        "等待中的场景",
        actions=[_action("notify", text="第一项"), _action("notify", text="第二项", delay_seconds=2)],
    )
    executor = SceneExecutor(lambda action: (calls.append(action.text) or (True, "已提醒")))
    finished: list[dict] = []
    executor.runFinished.connect(finished.append)
    assert executor.run(scene) is True
    _wait_until(qapp, lambda: len(calls) == 1)
    assert executor.running is True
    executor.cancel()
    assert executor.running is False
    assert len(finished) == 1
    report = finished[0]
    assert report["cancelled"] is True
    assert report["succeeded"] == 1 and report["failed"] == 0
    assert report["remaining"] == 1
    assert "已中止" in describe_report(report)[1]
    # Waiting after cancel must not execute the remaining item.
    until = time.monotonic() + 0.06
    while time.monotonic() < until:
        qapp.processEvents()
        time.sleep(0.005)
    assert calls == ["第一项"]


def test_executor_empty_scene_finishes_without_dispatch(qapp) -> None:
    executor = SceneExecutor(lambda _action: (True, "不会调用"))
    finished: list[dict] = []
    executor.runFinished.connect(finished.append)
    assert executor.run(Scene("空场景", actions=[])) is True
    assert finished[0]["total"] == 0 and finished[0]["ok"] is False
    ok, text = describe_report(finished[0])
    assert ok is False and "没有可执行的动作" in text


def test_action_summary_mentions_wait_and_target() -> None:
    action = _action("open_file", path="D:/资料/开题报告.docx", delay_seconds=5)
    summary = action_summary(action)
    assert summary.startswith("等待 5 秒 → 打开文件")
    assert "开题报告.docx" in summary
    long_text = action_summary(_action("notify", text="提醒" * 30))
    assert long_text.endswith("…") and len(long_text) < 40


def test_scheduler_fires_once_per_day_and_marks_before_start(tmp_path: Path) -> None:
    store = SceneStore(tmp_path / "scenes.json")
    scene = store.add_scene("开工", "", [_action("notify", text="开始")])
    item = store.add_automation("每日开工", scene.id, "08:30", [0, 1, 2, 3, 4, 5, 6])
    started: list[tuple] = []
    skipped: list[tuple] = []
    scheduler = SceneScheduler(
        store,
        lambda sc, auto, origin: (started.append((sc.id, auto.id, origin)) or True),
        lambda *args: skipped.append(args),
        lambda: False,
        lambda: False,
    )
    friday = datetime(2026, 12, 25, 8, 30, 10)
    scheduler.check(friday, wall_time=1000.0)
    assert len(started) == 1
    assert started[0] == (scene.id, item.id, "定时 · 每日开工")
    assert item.last_fired_on == "2026-12-25"
    assert SceneStore(tmp_path / "scenes.json").automation(item.id).last_fired_on == "2026-12-25"
    assert skipped == []
    scheduler.check(datetime(2026, 12, 25, 8, 30, 45), wall_time=1001.0)
    assert len(started) == 1

    # Editing the time or re-enabling clears last_fired_on and may fire again that day.
    store.update_automation(item.id, item.name, scene.id, "08:31", item.weekdays, True)
    scheduler.check(datetime(2026, 12, 25, 8, 31, 2), wall_time=1002.0)
    assert len(started) == 2
    store.set_automation_enabled(item.id, False)
    store.set_automation_enabled(item.id, True)
    scheduler.check(datetime(2026, 12, 25, 8, 31, 3), wall_time=1003.0)
    assert len(started) == 3


def test_scheduler_skips_for_focus_busy_or_unwritable_trigger(tmp_path: Path, monkeypatch) -> None:
    store = SceneStore(tmp_path / "scenes.json")
    scene = store.add_scene("开工", "", [_action("notify", text="开始")])
    item = store.add_automation("每天十点", scene.id, "10:00", [0, 1, 2, 3, 4, 5, 6])
    focus = [True]
    busy = [False]
    started: list[str] = []
    skipped: list[tuple] = []
    scheduler = SceneScheduler(
        store,
        lambda *_args: (started.append("yes") or True),
        lambda *args: skipped.append(args),
        lambda: focus[0],
        lambda: busy[0],
    )
    day = datetime(2026, 12, 25, 10, 0, 8)
    scheduler.check(day, wall_time=2000.0)
    assert started == []
    assert skipped[-1][2] == "skipped" and "专注" in skipped[-1][3]
    assert item.last_status == "skipped" and item.last_fired_on == "2026-12-25"

    # Re-enable (clears the daily marker) and test busy.
    store.set_automation_enabled(item.id, False)
    store.set_automation_enabled(item.id, True)
    focus[0] = False
    busy[0] = True
    scheduler.check(day, wall_time=2001.0)
    assert started == []
    assert "仍在执行" in skipped[-1][3]
    assert item.last_status == "skipped"

    # Unwritable state: no start; the skipped notice explains data couldn't be saved.
    store.set_automation_enabled(item.id, False)
    store.set_automation_enabled(item.id, True)
    busy[0] = False
    original_write = scenes_module.atomic_write_json

    def fail(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(scenes_module, "atomic_write_json", fail)
    scheduler.check(day, wall_time=2002.0)
    assert started == []
    assert "无法保存" in skipped[-1][3]
    assert store.automation(item.id).last_fired_on == ""
    monkeypatch.setattr(scenes_module, "atomic_write_json", original_write)


def test_scheduler_stop_busy_and_start_returning_false(tmp_path: Path) -> None:
    store = SceneStore(tmp_path / "scenes.json")
    scene = store.add_scene("开工", "", [_action("notify", text="开始")])
    item = store.add_automation("每天十一点", scene.id, "11:00", [0, 1, 2, 3, 4, 5, 6])
    skipped: list[tuple] = []
    scheduler = SceneScheduler(
        store,
        lambda *_args: False,
        lambda *args: skipped.append(args),
        lambda: False,
        lambda: False,
    )
    scheduler.check(datetime(2026, 12, 25, 11, 0), wall_time=3000.0)
    assert skipped[-1][2] == "skipped" and "未能启动" in skipped[-1][3]
    assert item.last_fired_on == "2026-12-25"


def test_scheduler_clock_gap_records_missed_without_running(tmp_path: Path) -> None:
    store = SceneStore(tmp_path / "scenes.json")
    scene = store.add_scene("十二点问候", "", [_action("notify", text="午安")])
    item = store.add_automation("每天十二点", scene.id, "12:00", [0, 1, 2, 3, 4, 5, 6])
    started: list[str] = []
    skipped: list[tuple] = []
    scheduler = SceneScheduler(
        store,
        lambda *_args: (started.append("yes") or True),
        lambda *args: skipped.append(args),
        lambda: False,
        lambda: False,
    )
    since = datetime(2026, 12, 26, 9, 0)
    now = datetime(2026, 12, 28, 11, 55)
    scheduler.check(since, wall_time=since.timestamp())
    scheduler.check(now, wall_time=now.timestamp())
    assert started == []
    assert len(skipped) == 2
    assert [entry[4] for entry in skipped] == [datetime(2026, 12, 26, 12, 0), datetime(2026, 12, 27, 12, 0)]
    assert all(entry[2] == "missed" and "不补跑" in entry[3] for entry in skipped)
    assert item.last_status == "missed"
    assert item.last_fired_on == "2026-12-27"
    # No repeated reports for already handled dates.
    scheduler.check(datetime(2026, 12, 28, 11, 55, 1), wall_time=now.timestamp() + 1)
    assert len(skipped) == 2


def test_scheduler_timer_starts_and_stops(qapp, tmp_path: Path) -> None:
    store = SceneStore(tmp_path / "scenes.json")
    scheduler = SceneScheduler(store, lambda *_a: False, lambda *_a: None, lambda: False, lambda: False)
    assert scheduler.running is False
    scheduler.start()
    assert scheduler.running is True
    _wait_until(qapp, lambda: scheduler._last_wall is not None)
    scheduler.stop()
    assert scheduler.running is False


def test_scheduler_clock_jump_into_current_minute_runs_instead_of_reporting_missed(
    tmp_path: Path,
) -> None:
    store = SceneStore(tmp_path / "scenes.json")
    scene = store.add_scene("中午起身", "", [_action("notify", text="十二点啦")])
    item = store.add_automation("每天十二点", scene.id, "12:00", [0, 1, 2, 3, 4, 5, 6])
    started: list[tuple] = []
    skipped: list[tuple] = []
    scheduler = SceneScheduler(
        store,
        lambda *args: (started.append(args) or True),
        lambda *args: skipped.append(args),
        lambda: False,
        lambda: False,
    )
    since = datetime(2026, 12, 28, 11, 0)
    now = datetime(2026, 12, 29, 12, 0, 5)
    scheduler.check(since, wall_time=since.timestamp())
    scheduler.check(now, wall_time=now.timestamp())  # 电脑休眠 25 小时后恢复
    assert [entry[4] for entry in skipped] == [datetime(2026, 12, 28, 12, 0)]
    assert len(started) == 1 and started[0][1].id == item.id
    assert item.last_fired_on == "2026-12-29"
    assert item.last_result_at == "2026-12-28 12:00"  # 旧摘要保留到这一轮正常执行结束
