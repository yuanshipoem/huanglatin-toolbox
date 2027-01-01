from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.weekly import (
    MAX_MESSAGE_CHARS,
    MAX_RESPONSE_CHARS,
    WeeklyReportStore,
    format_duration,
    merge_weekly_payload,
    previous_week,
    public_headline,
    report_summary,
    response_label,
    shift_week,
    week_bounds,
    week_key,
)


def ts(year: int, month: int, day: int, hour: int = 12, minute: int = 0) -> float:
    return datetime(year, month, day, hour, minute).timestamp()


class FakeCatalog:
    def __init__(self, state):
        self.state = state
        self.tools = {
            "wps": ("办公文档", "WPS 文字"),
            "browser": ("查询工具", "浏览器"),
        }

    def find_tool(self, tool_id):
        found = self.tools.get(tool_id)
        if not found:
            return None
        category, name = found
        return SimpleNamespace(name=category), SimpleNamespace(name=name)


class FakeTracker:
    def __init__(self, rows):
        self.rows = list(rows)

    def writing_daily_series(self, now=None):
        return list(self.rows)


class FakeAgentLog:
    def __init__(self, events=None, segments=None):
        self.events = list(events or [])
        self.segments = list(segments or [])


def make_state(**sections):
    state = SimpleNamespace(history=sections.pop("history", []), sessions=sections.pop("sessions", []))
    return FakeCatalog(state)


def seeded_store(tmp_path: Path, **kwargs) -> WeeklyReportStore:
    return WeeklyReportStore(tmp_path / "weekly_report.json", **kwargs)


def test_natural_week_bounds_shift_and_wrap_year():
    start, end, monday, sunday = week_bounds("2026-W53")
    assert (monday.isoformat(), sunday.isoformat()) == ("2026-12-28", "2027-01-03")
    assert end - start == pytest.approx(7 * 86400)
    assert week_key(ts(2027, 1, 3, 23, 59)) == "2026-W53"
    assert week_key(ts(2027, 1, 4, 0, 1)) == "2027-W01"
    assert previous_week("2027-W01") == "2026-W53"
    assert shift_week("2026-W53", -2) == "2026-W51"
    with pytest.raises(ValueError):
        week_bounds("not-a-week")


def test_empty_store_never_fabricates_a_zero_report(tmp_path):
    store = seeded_store(tmp_path, now=ts(2026, 12, 28, 8))
    created = store.sync(catalog=make_state(), now=ts(2027, 1, 4, 8))
    assert not created
    assert store.reports == {}
    assert store.report() is None
    assert store.markdown() == ""
    assert store.unread_count() == 0


def test_usage_sessions_split_at_midnight_and_never_double_count(tmp_path):
    # Sunday 23:30 → Monday 00:30：半个小时属于上一周，半个小时属于本周。
    end = ts(2026, 12, 28, 0, 30)
    state = {
        "history": [
            {"id": "wps", "ts": ts(2026, 12, 27, 23, 30)},
            {"id": "wps", "ts": end},
        ],
        "sessions": [{"id": "wps", "ts": end, "sec": 3600}],
    }
    catalog = make_state(**state)
    store = seeded_store(tmp_path)
    assert store.capture_usage(catalog, now=end) is True
    sunday = store._aggregate("2026-W52")
    monday = store._aggregate("2026-W53")
    assert sunday["tools"]["launches"] == 1
    assert sunday["tools"]["seconds"] == pytest.approx(1800, abs=0.2)
    assert monday["tools"]["launches"] == 1
    assert monday["tools"]["seconds"] == pytest.approx(1800, abs=0.2)
    assert sunday["tools"]["top"][0]["name"] == "WPS 文字"
    assert sunday["tools"]["top"][0]["category"] == "办公文档"
    # 重复同步不翻倍；工具改名会跟随当前清单，但账本数字不变。
    assert store.capture_usage(catalog, now=end) is False
    catalog.tools["wps"] = ("办公文档", "新版 WPS")
    store.capture_usage(catalog, now=end)
    assert store._aggregate("2026-W52")["tools"]["launches"] == 1
    assert store._aggregate("2026-W52")["tools"]["seconds"] == pytest.approx(1800, abs=0.2)
    assert store._aggregate("2026-W52")["tools"]["top"][0]["name"] == "新版 WPS"


def test_writing_and_agent_use_max_snapshots_and_split_busy_segments(tmp_path):
    store = seeded_store(tmp_path)
    tracker = FakeTracker(
        [
            {"date": "2026-12-21", "words": 800, "seconds": 600},
            {"date": "2026-12-22", "words": 350, "seconds": 120},
        ]
    )
    assert store.capture_writing(tracker, now=ts(2026, 12, 23, 9)) is True
    # 源数据退步/为空不会擦掉已经累计的日账本。
    tracker.rows = [{"date": "2026-12-21", "words": 500, "seconds": 500}]
    assert store.capture_writing(tracker, now=ts(2026, 12, 23, 9)) is False
    agent = FakeAgentLog(
        events=[
            {"type": "session", "ts": ts(2026, 12, 22, 10), "provider": "codex"},
            {"type": "done", "ts": ts(2026, 12, 22, 10, 30), "provider": "codex"},
            {"type": "session", "ts": ts(2026, 12, 23, 10), "provider": "workbuddy"},
        ],
        segments=[
            {"start": ts(2026, 12, 22, 23, 50), "end": ts(2026, 12, 23, 0, 10)},
            {"start": ts(2026, 12, 23, 1, 0), "end": ts(2026, 12, 23, 1, 20)},
        ],
    )
    assert store.capture_agent(agent, now=ts(2026, 12, 23, 2)) is True
    assert store.capture_agent(agent, now=ts(2026, 12, 23, 2)) is False
    agg = store._aggregate("2026-W52")
    assert agg["writing"] == {"words": 1150, "seconds": 720.0, "active_days": 2}
    assert agg["agent"]["sessions"] == 2
    assert agg["agent"]["completed"] == 1
    assert agg["agent"]["busy_seconds"] == pytest.approx(2400, abs=0.2)  # 600 + 10*60 + 20*60
    assert agg["agent"]["providers"] == [("codex", 1), ("workbuddy", 1)]
    assert [row["active"] for row in agg["rhythm"]] == [True, True, True, False, False, False, False]


def test_monday_generation_is_idempotent_and_only_latest_is_unread(tmp_path):
    store = seeded_store(tmp_path, now=ts(2026, 12, 14, 8))
    store.capture_usage(
        make_state(
            history=[
                {"id": "wps", "ts": ts(2026, 12, 15, 9)},
                {"id": "wps", "ts": ts(2026, 12, 23, 9)},
            ]
        )
    )
    # W51 已结束：生成一个未读的 W51；仍在进行的 W52 不会提前生成。
    store.sync(now=ts(2026, 12, 24, 9))
    assert set(store.reports) == {"2026-W51"}
    assert store.unread_count() == 1
    created = store.generate_due(now=ts(2026, 12, 28, 8))
    assert created == ["2026-W52"]
    assert store.unread_count() == 1
    assert store.report("2026-W51")["seen"] is True
    assert store.report("2026-W52")["seen"] is False
    assert store.generate_due(now=ts(2026, 12, 28, 9)) == []
    assert store.mark_seen("2026-W52") is True
    assert store.unread_count() == 0
    assert store.mark_seen("2026-W52") is False


def test_comparison_requires_two_complete_weeks_and_meaningful_baseline(tmp_path):
    store = seeded_store(tmp_path, now=ts(2026, 12, 7, 8))
    store.capture_writing(
        FakeTracker(
            [
                {"date": "2026-12-07", "words": 300, "seconds": 100},
                {"date": "2026-12-14", "words": 450, "seconds": 120},
                {"date": "2026-12-21", "words": 900, "seconds": 200},
            ]
        )
    )
    report = store._build_report("2026-W51", ts(2026, 12, 28, 8))
    assert report is not None
    assert report["coverage_partial"] is False
    compare = {item["key"]: item for item in report["comparisons"]}
    assert compare["words"]["current"] == 450
    assert compare["words"]["previous"] == 300
    assert "多 150 字" in compare["words"]["summary"]
    assert "tool_seconds" not in compare and "completed" not in compare
    # 开启周报前的半周不强行对比，并明确注明覆盖可能不完整。
    store_after = seeded_store(tmp_path / "later", now=ts(2026, 12, 17, 8))
    store_after.days = {k: v for k, v in store.days.items()}
    partial = store_after._build_report("2026-W51", ts(2026, 12, 28, 8))
    assert partial["coverage_partial"] is True
    assert "覆盖可能不完整" in partial["coverage_note"]
    assert partial["comparisons"] == []


def test_late_finishing_cross_week_session_refreshes_existing_snapshot(tmp_path):
    store = seeded_store(tmp_path, now=ts(2026, 12, 20, 8))
    state = make_state(
        history=[{"id": "wps", "ts": ts(2026, 12, 27, 23, 50)}],
        sessions=[{"id": "wps", "ts": ts(2026, 12, 28, 0, 0), "sec": 600}],
    )
    catalog = FakeCatalog(state.state)
    assert store.sync(catalog=catalog, now=ts(2026, 12, 28, 0, 5)) is True
    first = store.report("2026-W52")
    assert first["tools"]["seconds"] == pytest.approx(600, abs=0.2)
    assert first["seen"] is False
    # 周一 00:10 才结束的会话，补回周日 23:50 起的 20 分钟，不把上周数字永远写死。
    state.state.sessions.append({"id": "wps", "ts": ts(2026, 12, 28, 0, 10), "sec": 1200})
    assert store.sync(catalog=catalog, now=ts(2026, 12, 28, 0, 12)) is True
    updated = store.report("2026-W52")
    assert updated["tools"]["seconds"] == pytest.approx(1200, abs=0.2)
    assert updated["tools"]["launches"] == 1
    assert "更新于" in store.markdown("2026-W52")


def test_snapshot_survives_detail_log_cleanup_and_prune_keeps_latest_52(tmp_path):
    store = seeded_store(tmp_path, now=ts(2026, 1, 1, 8))
    store.days["2026-01-05"] = {
        "tools": {"wps": {"name": "WPS 文字", "category": "办公文档", "launches": 2, "seconds": 90.0}},
        "writing": {"words": 0, "seconds": 0},
        "agent": {"sessions": 0, "completed": 0, "busy_seconds": 0.0, "providers": {}},
    }
    report = store._build_report("2026-W02", ts(2026, 1, 12, 8))
    store.reports["2026-W02"] = report
    # 模拟很久以后日账本被清理、原始明细也早已淘汰。
    store.days.clear()
    store._prune(ts(2028, 1, 12, 8))
    assert store.report("2026-W02")["tools"]["launches"] == 2
    assert "WPS 文字" in store.markdown("2026-W02")
    # 报告按周键排序只留最近 52 张。
    for week in range(1, 54):
        key = f"2026-W{week:02d}"
        store.reports[key] = {"id": key, "seen": True}
    store._prune(ts(2026, 12, 31, 8))
    assert len(store.reports) == 52
    assert "2026-W01" not in store.reports
    assert "2026-W52" in store.reports


def test_message_roundtrip_into_next_report_markdown_and_sanitizes_length(tmp_path):
    store = seeded_store(tmp_path, now=ts(2026, 12, 14, 8))
    store.capture_writing(FakeTracker([{"date": "2026-12-15", "words": 260, "seconds": 300}]))
    report = store._build_report("2026-W51", ts(2026, 12, 21, 8))
    store.reports["2026-W51"] = report
    assert store.set_message("2026-W52", "  下周想先去散步。  ", now=ts(2026, 12, 21, 8)) is True
    assert store.message_for_week("2026-W52") == "下周想先去散步。"
    # 下一周生成时收进快照，原样带回，不判断完成情况。
    store.capture_usage(make_state(history=[{"id": "browser", "ts": ts(2026, 12, 22, 9)}]))
    store.sync(now=ts(2026, 12, 28, 8))
    next_report = store.report("2026-W52")
    assert next_report["from_previous_message"] == "下周想先去散步。"
    assert "上周你写道：下周想先去散步。" in store.markdown("2026-W52")
    assert store.markdown("2026-W52").count("下周想先去散步。") == 1
    # 查看 W52 时写的话属于 W53，导出 W52 时在页尾照应，但不再冒充 W52 的顶部回放。
    assert store.set_message("2026-W53", "下周少开浏览器", now=ts(2026, 12, 28, 9)) is True
    exported = store.markdown("2026-W52")
    assert "下周少开浏览器" in exported
    assert store.report("2026-W52")["from_previous_message"] == "下周想先去散步。"
    overlong = "字" * (MAX_MESSAGE_CHARS + 30)
    assert store.set_message("2027-W01", overlong) is True
    assert len(store.message_for_week("2027-W01")) == MAX_MESSAGE_CHARS
    assert store.set_message("2027-W02", "   ") is False
    # 导出的 Markdown 不包含原始明细中的私有字段/路径等内容。
    text = store.markdown("2026-W52")
    assert "history" not in text and "sessions" not in text and "provider_session" not in text


def test_clear_activity_removes_ledger_reports_messages_but_restart_keeps_history(tmp_path):
    store = seeded_store(tmp_path, now=ts(2026, 12, 14, 8))
    store.capture_writing(FakeTracker([{"date": "2026-12-15", "words": 260, "seconds": 300}]))
    store.sync(now=ts(2026, 12, 28, 8))
    assert store.report_keys() == ["2026-W51"]
    store.set_message("2026-W52", "留一句")
    store.restart_tracking(now=ts(2027, 1, 4, 8))
    assert store.report_keys() == ["2026-W51"]
    assert store.message_for_week("2026-W52") == "留一句"
    assert store.tracking_since == "2027-01-04"
    store.clear_activity(now=ts(2027, 1, 5, 8))
    assert store.days == {} and store.reports == {} and store.messages == {}
    reopened = WeeklyReportStore(tmp_path / "weekly_report.json", now=ts(2027, 1, 5, 8))
    assert reopened.days == {} and reopened.reports == {} and reopened.messages == {}


def test_corrupt_weekly_file_is_not_overwritten_on_load(tmp_path):
    path = tmp_path / "weekly_report.json"
    original = b"{not valid json"
    path.write_bytes(original)
    store = WeeklyReportStore(path, now=ts(2026, 12, 28, 8))
    assert store.warnings
    assert store.days == {} and store.reports == {}
    assert path.read_bytes() == original


def test_merge_keeps_local_and_only_fills_missing_weeks_and_days(tmp_path):
    template = seeded_store(tmp_path, now=ts(2026, 12, 7, 8))
    template.days["2026-12-07"] = {
        "tools": {},
        "writing": {"words": 200, "seconds": 100},
        "agent": {"sessions": 0, "completed": 0, "busy_seconds": 0, "providers": {}},
    }
    report_local = template._build_report("2026-W50", ts(2026, 12, 14, 8))
    report_incoming = template._build_report("2026-W50", ts(2026, 12, 14, 8))
    assert report_local is not None and report_incoming is not None
    report_local["headline"] = "本机标题"
    report_incoming["headline"] = "远端标题"
    local = {
        "version": 1,
        "tracking_since": "2026-12-20",
        "days": {
            "2026-12-21": {
                "tools": {"wps": {"name": "WPS 文字", "category": "办公", "launches": 2, "seconds": 60}},
                "writing": {"words": 800, "seconds": 300},
                "agent": {"sessions": 0, "completed": 0, "busy_seconds": 0, "providers": {}},
            }
        },
        "reports": {"2026-W50": report_local},
        "messages": {"2026-W52": "本机留言"},
    }
    incoming = {
        "version": 1,
        "tracking_since": "2026-12-14",
        "days": {
            "2026-12-21": {
                "tools": {"wps": {"name": "WPS 文字", "category": "办公", "launches": 5, "seconds": 120}},
                "writing": {"words": 900, "seconds": 240},
                "agent": {"sessions": 2, "completed": 1, "busy_seconds": 50, "providers": {"codex": 2}},
            },
            "2026-12-22": {"writing": {"words": 300, "seconds": 100}},
        },
        "reports": {"2026-W50": report_incoming},
        "messages": {"2026-W52": "远端留言", "2027-W01": "远端新留言"},
    }
    merged = merge_weekly_payload(local, incoming)
    assert merged["tracking_since"] == "2026-12-14"
    assert merged["reports"]["2026-W50"]["headline"] == "本机标题"
    assert merged["messages"] == {"2026-W52": "本机留言", "2027-W01": "远端新留言"}
    day = merged["days"]["2026-12-21"]
    assert day["tools"]["wps"]["launches"] == 5
    assert day["writing"]["words"] == 900
    assert day["agent"]["completed"] == 1
    assert merged["days"]["2026-12-22"]["writing"]["words"] == 300
    assert local["reports"]["2026-W50"]["headline"] == "本机标题"  # 不就地修改
    assert format_duration(59.4) == "59 秒"
    assert format_duration(3600) == "1 小时"
    assert format_duration(3660) == "1 小时 1 分"


def sample_day(words=0, seconds=0, launches=0, tool_seconds=0.0):
    return {
        "tools": {
            "wps": {
                "name": "WPS 文字",
                "category": "办公文档",
                "launches": launches,
                "seconds": tool_seconds,
            }
        },
        "writing": {"words": words, "seconds": seconds},
        "agent": {"sessions": 0, "completed": 0, "busy_seconds": 0.0, "providers": {}},
    }


@pytest.mark.parametrize(
    "raw",
    [
        "[]",
        json.dumps({"version": 2}),
        json.dumps({"version": 1, "days": []}),
        json.dumps({"version": 1, "days": {"bad": {}}}),
        json.dumps({"version": 1, "reports": {"2026-W52": {"id": "2026-W52"}}}),
        json.dumps({"version": 1, "tracking_since": "not-a-date"}),
        json.dumps({"version": 1, "capture_after": "oops"}),
        json.dumps({"version": 1, "writing_baseline": {"2026-12-28": {"words": -1}}}),
        json.dumps({"version": 1, "writing_baseline_pending": "yes"}),
    ],
)
def test_bad_root_shapes_and_malformed_entries_stay_readonly(tmp_path, raw):
    path = tmp_path / "weekly_report.json"
    path.write_text(raw, encoding="utf-8")
    store = WeeklyReportStore(path, now=ts(2026, 12, 28, 8))
    assert store.warnings and store._readonly_reason
    assert store.set_message("2026-W52", "不能覆盖损坏文件") is False
    assert path.read_text(encoding="utf-8") == raw


def test_old_file_without_new_tracking_fields_is_still_compatible(tmp_path):
    path = tmp_path / "weekly_report.json"
    raw = json.dumps(
        {
            "version": 0,
            "days": {"2026-12-21": sample_day(words=40, seconds=20)},
            "reports": {},
            "messages": {"2026-W52": "旧版留言"},
        }
    )
    path.write_text(raw, encoding="utf-8")
    store = WeeklyReportStore(path, now=ts(2026, 12, 28, 8))
    assert store.warnings and store._readonly_reason
    assert path.read_text(encoding="utf-8") == raw
    # version 1 引入的四个新字段缺省即旧版兼容值。
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "tracking_since": "2026-12-21",
                "capture_after": 0,
                "days": {"2026-12-21": sample_day(words=40, seconds=20)},
                "reports": {},
                "messages": {"2026-W52": "旧版留言"},
            }
        ),
        encoding="utf-8",
    )
    store = WeeklyReportStore(path, now=ts(2026, 12, 28, 8))
    assert not store.warnings
    assert store.writing_baseline == {} and store.writing_baseline_pending is False


def test_restart_tracking_cutoff_rejects_old_and_future_rows_and_crossing_spans(tmp_path):
    path = tmp_path / "weekly_report.json"
    store = seeded_store(tmp_path, now=ts(2026, 12, 27, 12))
    cutoff = ts(2026, 12, 28, 0, 0)
    store.restart_tracking(now=cutoff)
    assert store.tracking_since == "2026-12-28" and store.capture_after == cutoff
    assert store.writing_baseline_pending is True

    catalog = make_state(
        history=[
            {"id": "browser", "ts": cutoff - 60},
            {"id": "wps", "ts": cutoff},
            {"id": "wps", "ts": cutoff + 60},
        ],
        sessions=[
            {"id": "wps", "ts": cutoff - 60, "sec": 90},
            {"id": "wps", "ts": cutoff + 600, "sec": 900},
        ],
    )
    assert store.capture_usage(catalog, now=cutoff + 3600) is True
    assert store.capture_usage(catalog, now=cutoff + 3600) is False
    day = store.days["2026-12-28"]
    assert set(day["tools"]) == {"wps"}
    assert day["tools"]["wps"]["launches"] == 1
    assert day["tools"]["wps"]["seconds"] == pytest.approx(600, abs=0.2)

    agent = FakeAgentLog(
        events=[
            {"type": "session", "ts": cutoff - 1, "provider": "codex"},
            {"type": "session", "ts": cutoff, "provider": "codex"},
            {"type": "session", "ts": cutoff + 120, "provider": "workbuddy"},
            {"type": "done", "ts": cutoff + 180, "provider": "workbuddy"},
        ],
        segments=[
            {"start": cutoff - 600, "end": cutoff + 600},
            {"start": cutoff - 100, "end": cutoff + 50},
        ],
    )
    assert store.capture_agent(agent, now=cutoff + 3600) is True
    agent_day = store.days["2026-12-28"]["agent"]
    assert agent_day["sessions"] == 1 and agent_day["completed"] == 1
    assert agent_day["busy_seconds"] == pytest.approx(650, abs=0.2)
    assert agent_day["providers"] == {"workbuddy": 1}

    tracker = FakeTracker(
        [
            {"date": "2026-12-27", "words": 800, "seconds": 300},
            {"date": "not-a-date", "words": 100, "seconds": 10},
            {"date": "2026-12-28", "words": True, "seconds": 10},
            {"date": "2026-12-28", "words": 10, "seconds": float("nan")},
        ]
    )
    assert store.capture_writing(tracker, now=cutoff + 120) is True
    assert store.writing_baseline_pending is False
    assert store.writing_baseline == {"2026-12-27": {"words": 800, "seconds": 300}}
    assert "2026-12-27" not in store.days
    assert store.days["2026-12-28"]["writing"] == {"words": 0, "seconds": 0.0}

    tracker.rows = [
        {"date": "2026-12-27", "words": 800, "seconds": 300},
        {"date": "2026-12-28", "words": 40, "seconds": 25},
    ]
    assert store.capture_writing(tracker, now=cutoff + 180) is True
    assert store.capture_writing(tracker, now=cutoff + 180) is False
    assert store.days["2026-12-28"]["writing"] == {"words": 40, "seconds": 25}
    # 新的一天和旧日期都不补算开启前的历史。
    tracker.rows = [
        {"date": "2026-12-27", "words": 800, "seconds": 300},
        {"date": "2026-12-28", "words": 40, "seconds": 25},
        {"date": "2026-12-29", "words": 12, "seconds": 7},
    ]
    assert store.capture_writing(tracker, now=cutoff + 86400) is True
    assert store.days["2026-12-29"]["writing"] == {"words": 12, "seconds": 7}
    store.save()

    reopened = WeeklyReportStore(path, now=cutoff + 86400)
    assert not reopened.warnings and reopened.writing_baseline_pending is False
    assert reopened.writing_baseline["2026-12-27"]["words"] == 800
    tracker.rows = [{"date": "2026-12-28", "words": 70, "seconds": 30}]
    assert reopened.capture_writing(tracker, now=cutoff + 2 * 86400) is True
    # 重启前这天没有录制到基线（当时追踪器尚未列出该日），重启后先看到的是
    # 当日累计 70/30；基线只排除启用前已有的历史，不重复相加已入账的快照。
    assert reopened.days["2026-12-28"]["writing"] == {"words": 70, "seconds": 30}


def test_restart_tracking_with_tracker_saves_baseline_and_clear_without_tracker_rebaselines(tmp_path):
    store = seeded_store(tmp_path, now=ts(2026, 12, 26, 12))
    tracker = FakeTracker(
        [
            {"date": "2026-12-21", "words": 500, "seconds": 220},
            {"date": "2026-12-28", "words": 120, "seconds": 30},
        ]
    )
    store.restart_tracking(now=ts(2026, 12, 28, 0, 0), tracker=tracker)
    assert store.writing_baseline_pending is False
    assert store.writing_baseline["2026-12-28"] == {"words": 120, "seconds": 30}
    assert store.days == {}
    store.messages["2026-W52"] = "先记一句"
    store.restart_tracking(now=ts(2026, 12, 28, 8))  # 无 tracker：等下一帧真实行重建基线
    assert store.writing_baseline_pending is True and store.writing_baseline == {}
    assert store.messages == {"2026-W52": "先记一句"}
    tracker.rows = [
        {"date": "2026-12-21", "words": 500, "seconds": 220},
        {"date": "2026-12-28", "words": 160, "seconds": 40},
    ]
    assert store.capture_writing(tracker, now=ts(2026, 12, 28, 8, 1)) is True
    assert store.writing_baseline_pending is False and store.days == {}
    tracker.rows = [
        {"date": "2026-12-21", "words": 500, "seconds": 220},
        {"date": "2026-12-28", "words": 190, "seconds": 52},
    ]
    assert store.capture_writing(tracker, now=ts(2026, 12, 28, 8, 2)) is True
    assert store.days["2026-12-28"]["writing"] == {"words": 30, "seconds": 12}

    store.clear_activity(now=ts(2027, 1, 5, 8), tracker=tracker)
    assert store.days == {} and store.messages == {}
    assert store.writing_baseline_pending is False
    assert store.writing_baseline["2026-12-28"]["words"] == 190
    tracker.rows = [
        {"date": "2026-12-28", "words": 190, "seconds": 52},
        {"date": "2027-01-05", "words": 35, "seconds": 11},
    ]
    store.capture_writing(tracker, now=ts(2027, 1, 5, 8, 5))
    assert set(store.days) == {"2027-01-05"}
    assert store.days["2027-01-05"]["writing"] == {"words": 35, "seconds": 11}


def test_set_message_rolls_back_and_keeps_dirty_text_when_save_fails(tmp_path, monkeypatch):
    store = seeded_store(tmp_path, now=ts(2026, 12, 28, 8))
    store.set_message("2026-W52", "旧话")
    store.days["2026-12-24"] = sample_day(words=50, seconds=20)
    report = store._build_report("2026-W52", ts(2027, 1, 4, 8))
    assert report is not None and report["from_previous_message"] == "旧话"
    store.reports["2026-W52"] = report
    store.save()
    monkeypatch.setattr(store, "save", lambda: False)
    assert store.set_message("2026-W52", "新话") is False
    assert store.messages["2026-W52"] == "旧话"
    assert store.report("2026-W52")["from_previous_message"] == "旧话"
    reopened = WeeklyReportStore(tmp_path / "weekly_report.json", now=ts(2027, 1, 5, 8))
    assert reopened.message_for_week("2026-W52") == "旧话"

    monkeypatch.setattr(store, "save", lambda: WeeklyReportStore.save(store))
    assert store.set_message("2026-W52", "新话") is True
    reopened = WeeklyReportStore(tmp_path / "weekly_report.json", now=ts(2027, 1, 5, 8))
    assert reopened.message_for_week("2026-W52") == "新话"
    assert reopened.report("2026-W52")["from_previous_message"] == "新话"


def test_merge_rejects_malformed_container_and_sanitizes_rows_reports_and_baselines(tmp_path):
    for invalid in (None, [], {"version": 2}, {"days": []}):
        with pytest.raises(ValueError):
            merge_weekly_payload({}, invalid)
    template = seeded_store(tmp_path / "template", now=ts(2026, 12, 7, 8))
    template.days = {
        "2026-12-07": sample_day(words=100, seconds=50, launches=1, tool_seconds=20),
        "2026-12-14": sample_day(words=200, seconds=80, launches=2, tool_seconds=40),
        "2026-12-21": sample_day(words=400, seconds=120, launches=3, tool_seconds=60),
    }
    reports = {
        key: template._build_report(key, ts(2027, 1, 4, 8))
        for key in ("2026-W50", "2026-W51", "2026-W52")
    }
    local_report52 = json.loads(json.dumps(reports["2026-W52"]))
    remote_report52 = json.loads(json.dumps(reports["2026-W52"]))
    remote_report51 = json.loads(json.dumps(reports["2026-W51"]))
    remote_report50 = json.loads(json.dumps(reports["2026-W50"]))
    local_report52["headline"] = "本机 W52"
    remote_report52["headline"] = "远端不该覆盖 W52"
    remote_report50["headline"] = "远端补齐 W50"

    local = {
        "version": 1,
        "tracking_since": "2026-12-20",
        "capture_after": 100,
        "writing_baseline": {"2026-12-21": {"words": 800, "seconds": 300}},
        "writing_baseline_pending": False,
        "days": {"2026-12-21": sample_day(words=800, seconds=300, launches=2, tool_seconds=60)},
        "reports": {
            "2026-W51": {"id": "2026-W51"},  # 局部损坏条目
            "2026-W50": {"id": "bad"},
            "2026-W52": local_report52,
        },
        "messages": {"2026-W52": "本机留言"},
    }
    local["reports"].pop("2026-W50")
    incoming = {
        "version": 1,
        "tracking_since": "2026-12-14",
        "capture_after": 250,
        "writing_baseline": {
            "2026-12-20": {"words": 10, "seconds": 2},
            "2026-12-21": {"words": 900, "seconds": 250},
            "2026-12-22": {"words": "bad", "seconds": 20},
        },
        "writing_baseline_pending": True,
        "days": {
            "2026-12-21": sample_day(words=900, seconds=250, launches=5, tool_seconds=120),
            "2026-12-22": sample_day(words=300, seconds=100),
            "2026-12-23": {"tools": {"wps": {"launches": -1}}},
        },
        "reports": {
            "2026-W52": remote_report52,
            "2026-W51": remote_report51,
            "2026-W50": remote_report50,
        },
        "messages": {"2026-W52": "远端留言", "2026-W53": "下周", "not-a-week": "坏数据"},
    }
    merged = merge_weekly_payload(local, incoming)
    assert set(merged["days"]) == {"2026-12-21", "2026-12-22", "2026-12-23"}
    assert merged["days"]["2026-12-21"]["tools"]["wps"]["launches"] == 5
    assert merged["days"]["2026-12-21"]["writing"] == {"words": 900, "seconds": 300}
    assert merged["days"]["2026-12-22"]["writing"] == {"words": 300, "seconds": 100}
    cleaned = merged["days"]["2026-12-23"]
    assert cleaned["tools"]["wps"]["launches"] == 0
    assert all(not number for key, number in cleaned["writing"].items())
    assert cleaned["agent"]["sessions"] == 0 and cleaned["agent"]["completed"] == 0
    assert set(merged["reports"]) == {"2026-W50", "2026-W51", "2026-W52"}
    assert merged["reports"]["2026-W52"]["headline"] == "本机 W52"
    assert merged["reports"]["2026-W51"]["id"] == "2026-W51"
    assert merged["reports"]["2026-W50"]["headline"] == "远端补齐 W50"
    assert merged["messages"] == {"2026-W52": "本机留言", "2026-W53": "下周"}
    assert merged["tracking_since"] == "2026-12-14"
    assert merged["capture_after"] == 100
    assert merged["writing_baseline_pending"] is True
    assert merged["writing_baseline"]["2026-12-21"] == {"words": 800, "seconds": 300}
    assert merged["writing_baseline"]["2026-12-20"] == {"words": 10, "seconds": 2}
    assert "2026-12-22" not in merged["writing_baseline"]


def test_merged_weekly_earliest_cutoff_replays_raw_events_not_yet_in_either_ledger(tmp_path):
    incoming_cutoff = ts(2026, 12, 22, 8)
    local_cutoff = ts(2026, 12, 24, 8)
    launch_at = ts(2026, 12, 22, 10)
    session_end = ts(2026, 12, 22, 11)
    local = {
        "version": 1,
        "tracking_since": "2026-12-21",
        "capture_after": local_cutoff,
        "days": {},
        "reports": {},
        "messages": {},
    }
    incoming = {
        "version": 1,
        "tracking_since": "2026-12-21",
        "capture_after": incoming_cutoff,
        "days": {},
        "reports": {},
        "messages": {},
    }
    merged = merge_weekly_payload(local, incoming)
    # 不能沿用本机更晚的边界，否则备份设备尚未入账的原始事件会被永久跳过。
    assert merged["capture_after"] == incoming_cutoff

    path = tmp_path / "merged_weekly.json"
    path.write_text(json.dumps(merged, ensure_ascii=False), encoding="utf-8")
    restored = WeeklyReportStore(path, now=local_cutoff)
    catalog = make_state(
        history=[{"id": "wps", "ts": launch_at}],
        sessions=[{"id": "wps", "ts": session_end, "sec": 1800}],
    )
    assert restored.capture_usage(catalog, now=local_cutoff) is True
    day = restored.days["2026-12-22"]["tools"]["wps"]
    assert day["launches"] == 1
    assert day["seconds"] == pytest.approx(1800, abs=0.2)
    # 重放采用 max 收敛，不会因再次捕获或再次合并而叠加。
    assert restored.capture_usage(catalog, now=local_cutoff) is False
    remerged = merge_weekly_payload(restored._payload(), incoming)
    assert remerged["capture_after"] == incoming_cutoff
    assert remerged["days"]["2026-12-22"]["tools"]["wps"]["launches"] == 1


def test_agent_activity_log_persists_sessions_done_and_closed_segments(tmp_path):
    from core.agents.activity import AgentActivityLog

    path = tmp_path / "agent_activity.json"
    log = AgentActivityLog(path)
    def snapshot(sid, done=0.0, busy=False):
        return SimpleNamespace(
            id=sid, done_at=done, is_busy=busy, provider="codex", display_title="", project=""
        )

    log.observe([snapshot("same", busy=True)], now=1000.0)
    first = json.loads(path.read_text(encoding="utf-8"))
    assert [event["type"] for event in first["events"]] == ["session"]
    assert first["last_done"] == {}

    reloaded = AgentActivityLog(path)
    reloaded.observe([snapshot("same", busy=True)], now=1001.0)
    assert len(reloaded.events) == 1 and reloaded._open["same"]["start"] == 1001.0
    reloaded.observe([snapshot("same")], now=1007.0)
    assert len(reloaded.segments) == 1
    assert reloaded.segments[0]["start"] == 1001.0 and reloaded.segments[0]["end"] == 1007.0
    assert len(reloaded.events) == 1
    reloaded.observe([snapshot("same", 150.0)], now=1010.0)
    assert [event["type"] for event in reloaded.events] == ["session", "done"]
    persisted = json.loads(path.read_text(encoding="utf-8"))
    assert persisted["last_seen"]["same"] == 1010.0
    assert persisted["last_done"]["same"] == 150.0

    third = AgentActivityLog(path)
    third.observe([snapshot("same", 150.0)], now=1015.0)
    assert len(third.events) == 2 and len(third.segments) == 1


def test_response_roundtrip_label_validation_truncation_and_clear(tmp_path):
    path = tmp_path / "weekly_report.json"
    store = seeded_store(path.parent, now=ts(2026, 12, 28, 8))
    store.days["2026-12-22"] = {
        "tools": {},
        "writing": {"words": 260, "seconds": 300},
        "agent": {"sessions": 0, "completed": 0, "busy_seconds": 0, "providers": {}},
    }
    store.reports["2026-W52"] = store._build_report("2026-W52", ts(2026, 12, 28, 8))
    store.messages["2026-W52"] = "先做完这一节。"
    assert store.set_response("2026-W52", "continuing", "  做了开头，还没结束。  ", now=ts(2026, 12, 28, 8, 5))
    assert store.response_for_week("2026-W52") == {"status": "continuing", "text": "做了开头，还没结束。"}
    assert response_label("continuing") == "还在做"
    assert response_label("some") == "做了些"
    assert response_label("letting_go") == "先放下"
    assert response_label("unknown") == ""
    reopened = WeeklyReportStore(path, now=ts(2026, 12, 28, 9))
    assert reopened.response_for_week("2026-W52") == {"status": "continuing", "text": "做了开头，还没结束。"}
    assert reopened.messages["2026-W52"] == "先做完这一节。"
    # 回应是单独的一层，不篡改已生成的周快照，也不改变每周话语的回显。
    assert "response" not in reopened.report("2026-W52")
    assert "做了开头" not in reopened.markdown("2026-W52")
    long_text = "应" * (MAX_RESPONSE_CHARS + 80)
    assert store.set_response("2026-W51", "some", long_text) is True
    assert len(store.response_for_week("2026-W51")["text"]) == MAX_RESPONSE_CHARS
    with pytest.raises(ValueError):
        store.set_response("2026-W52", "done", "不行")
    with pytest.raises(ValueError):
        store.set_response("not-a-week", "some", "不行")
    assert store.set_response("2026-W52", "continuing", "做了开头，还没结束。") is False
    assert store.set_response("2026-W52", "", "") is True
    assert store.response_for_week("2026-W52") is None
    assert store.response_for_week("2026-W51") is not None
    # 未保存草稿/失败回滚时，不留下半截回应。
    previous_save = store.save
    store.save = lambda: False
    assert store.set_response("2026-W52", "letting_go", "下周再继续") is False
    assert store.response_for_week("2026-W52") is None
    store.save = previous_save
    # 清空活动会连同回应删除；重新开始计时也保留它（回应属于已结束的周次）。
    store.set_response("2026-W52", "letting_go", "下周再继续")
    store.restart_tracking(now=ts(2027, 1, 4, 8))
    assert store.response_for_week("2026-W52")["status"] == "letting_go"
    store.clear_activity(now=ts(2027, 1, 5, 8))
    assert store.responses == {}
    assert WeeklyReportStore(path).responses == {}


def test_corrupt_responses_protect_weekly_file_and_merges_are_fill_only(tmp_path):
    path = tmp_path / "weekly_report.json"
    store = seeded_store(path.parent, now=ts(2026, 12, 28, 8))
    assert store.set_response("2026-W52", "some", "本机回应")
    original = path.read_bytes()
    payload = json.loads(original)
    payload["responses"]["bad-week"] = {"status": "some", "text": "孤立回应"}
    broken = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    path.write_bytes(broken)
    guarded = WeeklyReportStore(path, now=ts(2026, 12, 28, 9))
    assert guarded.warnings and guarded._readonly_reason is not None
    assert guarded.responses == {"2026-W52": {"status": "some", "text": "本机回应"}}
    assert guarded.set_response("2026-W52", "some", "不应覆盖") is False
    assert guarded.set_message("2026-W52", "不应覆盖") is False
    assert path.read_bytes() == broken
    local = {
        "version": 1,
        "responses": {
            "2026-W52": {"status": "some", "text": "本机回应"},
            "2026-W50": {"status": "", "text": ""},
        },
    }
    incoming = {
        "version": 1,
        "responses": {
            "2026-W52": {"status": "letting_go", "text": "远端不应覆盖"},
            "2026-W51": {"status": "continuing", "text": "补入的旧回应"},
            "2026-W99": {"status": "some", "text": "非法周"},
            "2026-W53": {"status": "bogus", "text": "非法状态"},
            "2026-W54": {"status": "some", "text": 12},
        },
    }
    merged = merge_weekly_payload(local, incoming)
    assert merged["responses"] == {
        "2026-W52": {"status": "some", "text": "本机回应"},
        "2026-W51": {"status": "continuing", "text": "补入的旧回应"},
    }
    assert merge_weekly_payload(local, local)["responses"] == {
        "2026-W52": {"status": "some", "text": "本机回应"}
    }


def test_markdown_response_export_privacy_and_tiny_summary(tmp_path):
    store = seeded_store(tmp_path, now=ts(2026, 12, 28, 8))
    store.days = {
        "2026-12-22": {
            "tools": {"wps": {"name": "WPS 文字", "category": "办公文档", "launches": 3, "seconds": 90}},
            "writing": {"words": 600, "seconds": 300},
            "agent": {"sessions": 2, "completed": 1, "busy_seconds": 50, "providers": {"codex": 2}},
        },
        "2026-12-24": {
            "tools": {},
            "writing": {"words": 100, "seconds": 40},
            "agent": {"sessions": 0, "completed": 0, "busy_seconds": 0, "providers": {}},
        },
    }
    store.messages["2026-W52"] = "上周写的话"
    report = store._build_report("2026-W52", ts(2026, 12, 28, 8))
    store.reports["2026-W52"] = report
    assert store.set_message("2026-W53", "下周再说")
    assert store.set_response("2026-W52", "some", "先做了一半。")
    full = store.markdown("2026-W52")
    assert "上周你写道：上周写的话" in full
    assert "**这一周，我回应：**做了些" in full and "先做了一半。" in full
    assert "下周再说" in full and "WPS 文字" in full and "codex" in full
    no_messages = store.markdown("2026-W52", include_messages=False)
    for hidden in ("上周写的话", "先做了一半", "下周再说", "这一周，我回应", "给下周留一句话"):
        assert hidden not in no_messages
    assert "WPS 文字" in no_messages and "codex" in no_messages
    no_tools = store.markdown("2026-W52", include_tool_names=False)
    assert "WPS 文字" not in no_tools and "codex" not in no_tools
    assert "WPS 文字" not in public_headline(report, include_tool_names=False)
    assert "工具启动了 3 次" in public_headline(report, include_tool_names=False)
    assert "上周写的话" in no_tools and "先做了一半。" in no_tools
    assert "上周写的话" not in store.markdown("2026-W52", include_messages=False, include_tool_names=False)
    # 摘要是一句轻量事实，不是分数；单量很小也如实显示。
    assert report_summary(report) == "写作 700 字 · 2 天有记录"
    assert "Word 写作" in no_messages and "WPS 文字" in no_messages
    assert "这一周" in full and "下周" in full
