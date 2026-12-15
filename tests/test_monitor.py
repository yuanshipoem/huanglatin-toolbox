from __future__ import annotations

from pathlib import Path

from core.agents.models import AgentSession, AgentState
from core.agents.monitor import AgentMonitor
from core.agents.sources.harness import HarnessSource


class FakeSource:
    def __init__(self, sessions):
        self.sessions = list(sessions)

    def collect(self, now):
        return list(self.sessions)


def _session(**kwargs) -> AgentSession:
    data = dict(id="s1", title="任务", project="proj", state=AgentState.WAITING)
    data.update(kwargs)
    return AgentSession(**data)


def _monitor(tmp_path: Path, sessions) -> AgentMonitor:
    monitor = AgentMonitor(tmp_path, projects_dir=tmp_path, dsh_dir=tmp_path)
    monitor.sources = [sessions if isinstance(sessions, FakeSource) else FakeSource(sessions)]
    return monitor


def test_waiting_without_finished_is_not_done(tmp_path: Path):
    source = FakeSource([_session(finished=False, since=100.0, updated=100.0)])
    monitor = _monitor(tmp_path, source)
    snap = monitor.snapshot(now=101.0)
    assert snap[0].state is AgentState.WAITING
    assert snap[0].done_at == 0.0
    assert monitor.busy is False


def test_finished_promotes_once_then_keeps_done_mark(tmp_path: Path):
    source = FakeSource([_session(finished=True, since=100.0, updated=100.0)])
    monitor = _monitor(tmp_path, source)

    first = monitor.snapshot(now=101.0)[0]
    assert first.state is AgentState.DONE
    assert first.done_at == 101.0

    # 3 秒瞬态结束后回到「等你」，但完成时刻仍保留给人看
    after_hold = monitor.snapshot(now=104.1)[0]
    assert after_hold.state is AgentState.WAITING
    assert after_hold.done_at == 101.0

    # 来源缓存同一个 finished=True 且 since 未变，不应再庆祝一次
    again = monitor.snapshot(now=105.0)[0]
    assert again.state is AgentState.WAITING
    assert again.done_at == 101.0


def test_new_turn_finished_celebrates_again(tmp_path: Path):
    source = FakeSource([_session(finished=True, since=100.0, updated=100.0)])
    monitor = _monitor(tmp_path, source)
    monitor.snapshot(now=101.0)

    source.sessions = [_session(finished=True, since=120.0, updated=120.0)]
    second = monitor.snapshot(now=121.0)[0]
    assert second.state is AgentState.DONE
    assert second.done_at == 121.0


def test_stale_finish_is_not_celebrated(tmp_path: Path):
    source = FakeSource([_session(finished=True, since=10.0, updated=10.0)])
    monitor = _monitor(tmp_path, source)
    snap = monitor.snapshot(now=200.0)[0]
    assert snap.state is AgentState.WAITING
    assert snap.done_at == 0.0


def test_harness_source_limit_matches_monitor_limit(tmp_path: Path):
    monitor = AgentMonitor(tmp_path, projects_dir=tmp_path, dsh_dir=tmp_path)
    harness = next(source for source in monitor.sources if isinstance(source, HarnessSource))
    assert harness.limit == monitor.limit == 8


def test_default_limit_is_eight_sessions(tmp_path: Path):
    source = FakeSource(
        [
            _session(id=f"s{i}", title=f"会话{i}", updated=100.0 + i, since=100.0 + i)
            for i in range(10)
        ]
    )
    monitor = _monitor(tmp_path, source)
    snap = monitor.snapshot(now=200.0)
    assert len(snap) == 8
    # 按 updated 从新到旧排序，最新的 8 个进入前 8
    assert [s.id for s in snap] == [f"s{i}" for i in range(9, 1, -1)]


def test_working_clears_recent_done_mark_and_title_dedupe(tmp_path: Path):
    source = FakeSource(
        [
            _session(id="a", title="同名", finished=True, since=100.0, updated=100.0),
            _session(id="b", title="同名", finished=False, since=100.0, updated=100.0),
        ]
    )
    monitor = _monitor(tmp_path, source)
    snap = monitor.snapshot(now=101.0)
    assert [s.title for s in snap] == ["同名", "同名 ②"]

    source.sessions[0] = _session(id="a", title="同名", state=AgentState.WORKING, updated=102.0)
    snap = monitor.snapshot(now=102.0)
    by_id = {session.id: session for session in snap}
    assert by_id["a"].state is AgentState.WORKING
    assert by_id["a"].done_at == 0.0
