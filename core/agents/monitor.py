"""会话聚合器：三个源合并成一份快照，处理「完成」瞬态与排序。

不依赖 Qt，可脱离界面单测。界面拿到的是纯粹的快照列表。
"""

from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path
from typing import Dict, List, Optional

from .models import DONE_HOLD, DONE_RECENT, AgentSession, AgentState
from .paths import detect_workbuddy, detect_harness
from .sources.harness import HarnessSource
from .sources.heartbeat import HeartbeatSource
from .sources.transcript import WorkBuddySource

_STATE_ORDER = {
    AgentState.WAITING: 0,  # 等你的排最前：这才是桌面宠物该干的事
    AgentState.DONE: 1,
    AgentState.WORKING: 2,
    AgentState.THINKING: 3,
    AgentState.IDLE: 4,
    AgentState.OFFLINE: 5,
}


class AgentMonitor:
    """把三路信号合成"现在桌面上有谁"。

    记忆两件事：哪些 session 的"这一轮结束"已经庆祝过（按结束时刻去重），
    以及完成瞬态还剩多久。全局的「上一状态是 WORKING 就抬 DONE」不再使用：
    Harness 的回合中途也会出现 WAITING，那会把长任务拆成一串假「干完了」。
    """

    # 结束事件必须足够新才值得庆祝：程序刚启动时翻到 10 分钟前跑完的会话，
    # 不应该再响一声「干完了」
    FINISH_FRESH = 20.0

    def __init__(
        self,
        data_dir: Path,
        projects_dir: Optional[Path] = None,
        dsh_dir: Optional[Path] = None,
        limit: int = 8,
    ):
        self.limit = limit
        # projects_dir / dsh_dir 的语义都是「数据根目录」：
        #   WorkBuddy → .workbuddy 根（下面有 projects/ 与 workbuddy.db）
        #   Harness   → .dsh 根（下面有 sessions/ storages/）
        # 没显式给就自动探测：环境变量 → 运行进程 → 锚点目录，读不到则回落各自默认。
        workbuddy_root = Path(projects_dir) if projects_dir else _resolved_workbuddy_dir()
        harness_root = Path(dsh_dir) if dsh_dir else _resolved_harness_dir()
        self.sources = [
            HeartbeatSource(Path(data_dir) / "agents"),
            WorkBuddySource(
                workbuddy_root / "projects" if workbuddy_root else None,
                db_path=workbuddy_root / "workbuddy.db" if workbuddy_root else None,
            ),
            # 源级上限与聚合上限保持一致：旧默认值 3 会把第 4 个有效会话直接截掉
            HarnessSource(harness_root, limit=limit),
        ]
        self._done_until: Dict[str, float] = {}
        self._done_at: Dict[str, float] = {}
        # session id → 已庆祝过的结束时刻（来源的 since），防止同一轮结束反复庆祝
        self._done_since: Dict[str, float] = {}
        self._last: List[AgentSession] = []

    # ------------------------------------------------------------------

    def snapshot(self, now: Optional[float] = None) -> List[AgentSession]:
        now = now or time.time()
        merged: Dict[str, AgentSession] = {}
        # 后出现的源覆盖先出现的：自报 > WorkBuddy > Harness
        for source in self.sources:
            try:
                for session in source.collect(now):
                    # 复制一份再改：来源可能缓存对象，不能把 since/state 写回它们
                    merged[session.id] = replace(session)
            except Exception:
                continue  # 任何源坏掉都不许影响其它源

        for session in merged.values():
            self._promote_done(session, now)

        sessions = sorted(
            merged.values(),
            key=lambda s: (_STATE_ORDER.get(s.state, 9), -s.updated),
        )[: self.limit]

        for session in sessions:
            session.done_at = self._done_at.get(session.id, 0.0)

        # 按"这一轮发现的所有会话"收敛记忆，而不是截断后的前 8 个：
        # 排名变化时第 9 个会话的 done_at 会被误删，回来时"完成"标记就没了
        self._prune(now, set(merged))
        _dedupe_titles(sessions)
        self._last = sessions
        return sessions

    @property
    def last_snapshot(self) -> List[AgentSession]:
        return list(self._last)

    @property
    def busy(self) -> bool:
        return any(s.is_busy for s in self._last)

    # ------------------------------------------------------------------

    def _promote_done(self, session: AgentSession, now: float) -> None:
        alive_until = self._done_until.get(session.id, 0.0)
        celebrated_since = self._done_since.get(session.id, 0.0)
        # 只有来源明确说「这一轮结束了」（finished=True）才算完成。
        # 多步任务的回合中途也会 WAITING（等工具/等批准），那只是暂停，不是结束。
        just_finished = (
            session.finished
            and session.state is AgentState.WAITING
            and celebrated_since != session.since
            and now - session.since <= self.FINISH_FRESH
        )

        if just_finished:
            self._done_since[session.id] = session.since
            alive_until = now + DONE_HOLD
            self._done_until[session.id] = alive_until
            # 记下这一刻：界面靠它挂 3 分钟的「完成」标记，而不是只靠 3 秒瞬态
            self._done_at[session.id] = now
            session.since = now

        if session.state in (AgentState.WORKING, AgentState.THINKING):
            # 又开工了，上一次的完成标记就该撤掉
            self._done_at.pop(session.id, None)

        if session.state is AgentState.WAITING and alive_until > now:
            session.state = AgentState.DONE
            return

        if session.state is not AgentState.WAITING:
            self._done_until.pop(session.id, None)

    def _prune(self, now: float, alive: set) -> None:
        for key in list(self._done_until):
            if key not in alive:
                self._done_until.pop(key, None)
                self._done_at.pop(key, None)
                self._done_since.pop(key, None)
        for key, until in list(self._done_until.items()):
            if until < now - 30:
                self._done_until.pop(key, None)
        for key, at in list(self._done_at.items()):
            if now - at > DONE_RECENT + 30:
                self._done_at.pop(key, None)
        for key in list(self._done_since):
            if key not in alive:
                self._done_since.pop(key, None)


_MARKS = "②③④⑤⑥⑦⑧⑨"


def _dedupe_titles(sessions: List[AgentSession]) -> None:
    """同名会话（并行子代理最常见的场景）加序号，别让铭牌全长得一样。"""
    seen: Dict[str, int] = {}
    for session in sessions:
        base = session.title or session.project
        count = seen.get(base, 0) + 1
        seen[base] = count
        if count > 1:
            session.title = f"{base} {_MARKS[min(count - 2, len(_MARKS) - 1)]}"


def _resolved_workbuddy_dir() -> Optional[Path]:
    """WorkBuddy 数据目录：探测到的第一个真实路径，读不到就 None（回落默认）。"""
    resolved = detect_workbuddy().resolved
    return Path(resolved) if resolved else None


def _resolved_harness_dir() -> Optional[Path]:
    resolved = detect_harness().resolved
    return Path(resolved) if resolved else None
