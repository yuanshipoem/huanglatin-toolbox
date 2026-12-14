from __future__ import annotations

import time
from pathlib import Path

from core.hydration import HydrationTracker


def test_record_debounce_summary_and_reload(tmp_path: Path):
    path = tmp_path / "hydration.json"
    tracker = HydrationTracker(path)
    tracker.configure(enabled=True, interval_min=45, amount_ml=250, goal_ml=2000)

    t0 = time.time()
    tracker.record(now=t0)
    tracker.record(now=t0 + 1)  # 3 秒内手滑不重复
    assert tracker.summary(now=t0 + 1).count == 1

    tracker.record(now=t0 + 5)
    summary = tracker.summary(now=t0 + 5)
    assert summary.count == 2
    assert summary.amount == 500
    assert summary.goal == 2000
    assert summary.ratio == 0.25

    reloaded = HydrationTracker(path)
    assert reloaded.enabled is True
    assert reloaded.interval_min == 45
    assert reloaded.summary(now=t0 + 5).count == 2

    tracker.clear_day(now=t0 + 5)
    # 清空后当天旧记录不能「复活」
    assert HydrationTracker(path).summary(now=t0 + 5).count == 0


def test_cross_day_isolation_and_pruning(tmp_path: Path):
    tracker = HydrationTracker(tmp_path / "hydration.json")
    tracker.configure(interval_min=30, amount_ml=150, goal_ml=1000)
    now = time.time()
    day1 = now - 86400
    day2 = now
    tracker.record(now=day1)
    tracker.record(now=day2)

    assert tracker.summary(now=day1).count == 1
    assert tracker.summary(now=day2).count == 1
    assert tracker.summary(now=day2).amount == 150

    # 载入时超过保留窗口的旧日期会被清理
    tracker.logs["2000-01-01"] = [{"ts": 0.1, "amount": 100}]
    tracker.save()
    reloaded = HydrationTracker(tmp_path / "hydration.json")
    assert "2000-01-01" not in reloaded.logs


def test_invalid_settings_fall_back_to_safe_defaults(tmp_path: Path):
    import json

    path = tmp_path / "hydration.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "settings": {"enabled": 1, "interval_min": 999, "amount_ml": 0, "goal_ml": -1},
                "logs": {},
            }
        ),
        encoding="utf-8",
    )
    tracker = HydrationTracker(path)
    assert tracker.enabled is True
    assert tracker.interval_min == 45
    assert tracker.amount_ml == 250
    assert tracker.goal_ml == 2000
