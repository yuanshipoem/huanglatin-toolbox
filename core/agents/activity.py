"""Agent 活动记录：把快照流压缩成可统计的「忙碌区段 + 完成事件」。

监视线程每 1.5~3 秒给一次会话快照，逐帧全量落盘既没必要也伤磁盘。
这里只留下两类有统计意义的事实：

- busy 区段：一个会话从开始忙到不再忙的连续区间（start / end）；
- done 事件：一次「干完活变成等你」的时刻，以及会话首次出现的时刻。

由这些事实可以算出活动页要的一切：会话数、完成任务数、忙碌时长、
逐日忙碌分布、来源占比、最近动态。写入复用 storage 的原子写，
坏文件静默降级为空记录，绝不让统计把主程序带崩。
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..storage import atomic_write_json, read_json_object

# 写盘节流：快照很频繁，但统计粒度到秒就够，没必要每次都碰磁盘
FLUSH_INTERVAL = 15.0
# 短于这个时长的忙碌区段没有统计价值（切一下状态就走）
MIN_BUSY_SECONDS = 5.0
# 容量上限：只留最近明细，防止长跑无限膨胀
MAX_SEGMENTS = 1200
MAX_EVENTS = 600
# 会话离开快照这么久后再回来，算一次新会话
REAPPEAR_AFTER = 300.0

PERIODS = {"week": 7, "month": 30, "all": 0}

PROVIDER_LABELS = {
    "workbuddy": "WorkBuddy",
    "harness": "Harness",
    "generic": "其它",
}

EVENT_LABELS = {"session": "会话启动", "done": "任务完成"}


def _provider_name(value: Any) -> str:
    key = getattr(value, "value", value)
    return str(key or "generic")


@dataclass
class AgentActivityReport:
    """活动页直接渲染的一份汇总。"""

    sessions: int = 0
    completed: int = 0
    busy_seconds: float = 0.0
    # (日期 YYYY-MM-DD, 忙碌秒数)
    daily: List[Tuple[str, float]] = field(default_factory=list)
    # (来源名, 会话数)
    providers: List[Tuple[str, int]] = field(default_factory=list)
    # (时间戳, 标题, 事件类型)
    recent: List[Tuple[float, str, str]] = field(default_factory=list)


class AgentActivityLog:
    """会话快照 → 统计明细的增量记录器。只在 GUI 线程调用。"""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.segments: List[Dict[str, Any]] = []
        self.events: List[Dict[str, Any]] = []
        self.warnings: List[str] = []
        self._open: Dict[str, Dict[str, Any]] = {}   # 尚未收尾的忙碌区段
        self._seen: Dict[str, float] = {}            # 会话 id → 最后一次出现在快照里
        self._last_done: Dict[str, float] = {}
        self._last_save = 0.0
        self._load()

    # ------------------------------------------------------------------
    # 落盘
    # ------------------------------------------------------------------

    def _load(self) -> None:
        payload, reason = read_json_object(self.path)
        if payload is None:
            if self.path.exists() and reason:
                self.warnings.append(reason)
            return
        segments = payload.get("segments")
        events = payload.get("events")
        if isinstance(segments, list):
            self.segments = [s for s in segments if isinstance(s, dict) and s.get("start")]
        if isinstance(events, list):
            self.events = [e for e in events if isinstance(e, dict) and e.get("ts")]
        # 重启后不能把仍在运行的会话和已经完成的 done_at 当成新事件重复记账。
        # 这些字段是旧版本文件的向后兼容增量；旧文件没有时仍能正常加载。
        loaded_seen = payload.get("last_seen")
        if isinstance(loaded_seen, dict):
            for sid, stamp in loaded_seen.items():
                try:
                    value = float(stamp)
                except (TypeError, ValueError):
                    continue
                if sid and not isinstance(stamp, bool) and math.isfinite(value) and value > 0:
                    self._seen[str(sid)] = value
        loaded_done = payload.get("last_done")
        if isinstance(loaded_done, dict):
            for sid, stamp in loaded_done.items():
                try:
                    value = float(stamp)
                except (TypeError, ValueError):
                    continue
                if sid and not isinstance(stamp, bool) and math.isfinite(value) and value > 0:
                    self._last_done[str(sid)] = value
        # 新版事件附带 sid；缺少状态字段时可从事件恢复。
        for event in self.events:
            sid = event.get("sid")
            if not sid:
                continue
            try:
                stamp = float(event.get("ts", 0))
            except (TypeError, ValueError):
                continue
            if not math.isfinite(stamp) or stamp <= 0:
                continue
            if event.get("type") == "done":
                self._last_done[str(sid)] = max(self._last_done.get(str(sid), 0.0), stamp)
            elif event.get("type") == "session":
                self._seen[str(sid)] = max(self._seen.get(str(sid), 0.0), stamp)

    def save(self) -> None:
        try:
            atomic_write_json(
                self.path,
                {
                    "version": 1,
                    "segments": self.segments,
                    "events": self.events,
                    "last_seen": self._seen,
                    "last_done": self._last_done,
                },
            )
            self._last_save = time.time()
        except OSError:
            self.warnings.append("Agent 活动记录写入失败，本次统计可能没有保存")

    def flush(self) -> None:
        """退出前收掉所有未闭合的区段并落盘。"""
        now = time.time()
        for sid in list(self._open):
            self._close_segment(sid, now)
        self.save()

    def clear(self) -> None:
        """清空全部统计；下一次快照会把仍在跑的会话算作新一轮。"""
        self.segments = []
        self.events = []
        self._open = {}
        self._seen = {}
        self._last_done = {}
        self.save()

    # ------------------------------------------------------------------
    # 增量观察
    # ------------------------------------------------------------------

    def observe(self, sessions: list, now: Optional[float] = None) -> None:
        """吃进一帧会话快照，只在状态真正变化时产生记录。"""
        now = now or time.time()
        alive = set()
        changed = False

        for session in sessions:
            sid = str(getattr(session, "id", "") or "")
            if not sid:
                continue
            alive.add(sid)
            provider = _provider_name(getattr(session, "provider", "generic"))
            title = str(getattr(session, "display_title", "") or "")
            project = str(getattr(session, "project", "") or "")

            # 离开超过 5 分钟再回来，算新一轮会话
            last_seen = self._seen.get(sid, 0.0)
            if not last_seen or now - last_seen > REAPPEAR_AFTER:
                self._add_event(now, "session", title, provider, project, sid=sid)
                changed = True
            self._seen[sid] = now

            # 完成事件：done_at 只在状态跃迁时被刷新，值变了才记一笔
            done_at = float(getattr(session, "done_at", 0) or 0)
            if done_at > self._last_done.get(sid, 0.0):
                self._last_done[sid] = done_at
                self._add_event(done_at, "done", title, provider, project, sid=sid)
                changed = True

            busy = bool(getattr(session, "is_busy", False))
            if busy and sid not in self._open:
                self._open[sid] = {
                    "id": sid,
                    "title": title,
                    "provider": provider,
                    "start": now,
                }
            elif not busy and sid in self._open:
                changed = self._close_segment(sid, now) or changed

        # 已从快照消失的会话，收尾它的忙碌区段
        for sid in list(self._open):
            if sid not in alive:
                changed = self._close_segment(sid, now) or changed

        # 记忆表也要收敛，否则长跑会越攒越多
        if len(self._seen) > 256:
            for key in sorted(self._seen, key=self._seen.get)[:128]:
                self._seen.pop(key, None)
        if len(self._last_done) > 256:
            for key in sorted(self._last_done, key=self._last_done.get)[:128]:
                self._last_done.pop(key, None)

        if changed or now - self._last_save >= FLUSH_INTERVAL:
            self.save()

    def _add_event(
        self, ts: float, kind: str, title: str, provider: str, project: str, sid: str = ""
    ) -> None:
        event: Dict[str, Any] = {
            "ts": float(ts),
            "type": kind,
            "title": title or project or "未命名会话",
            "provider": provider,
        }
        if sid:
            event["sid"] = sid
        self.events.append(event)
        del self.events[:-MAX_EVENTS]

    def _close_segment(self, sid: str, now: float) -> bool:
        segment = self._open.pop(sid, None)
        if segment is None:
            return False
        segment["end"] = float(now)
        if segment["end"] - segment["start"] < MIN_BUSY_SECONDS:
            return False
        self.segments.append(segment)
        del self.segments[:-MAX_SEGMENTS]
        return True

    # ------------------------------------------------------------------
    # 统计
    # ------------------------------------------------------------------

    def report(self, period: str = "week", days_for_chart: int = 14) -> AgentActivityReport:
        days = PERIODS.get(period, 7)
        now = time.time()
        since = now - days * 86400 if days else 0.0

        events = [e for e in self.events if float(e.get("ts", 0)) >= since]
        session_events = [e for e in events if e.get("type") == "session"]
        done_events = [e for e in events if e.get("type") == "done"]

        # 忙碌时长：区段与统计窗口取交集，跨天的段按天拆进柱子
        total_busy = 0.0
        day_buckets: Dict[str, float] = {}
        for segment in self.segments:
            start = max(float(segment.get("start", 0)), since)
            end = min(float(segment.get("end", 0) or now), now)
            if end <= start:
                continue
            total_busy += end - start
            cursor = start
            while cursor < end:
                # 按本地时区的自然日边界切，而不是固定 24h 切片
                midnight = (
                    datetime.fromtimestamp(cursor)
                    .replace(hour=0, minute=0, second=0, microsecond=0)
                    + timedelta(days=1)
                ).timestamp()
                day_end = min(end, midnight)
                day = time.strftime("%Y-%m-%d", time.localtime(cursor))
                day_buckets[day] = day_buckets.get(day, 0.0) + (day_end - cursor)
                cursor = day_end

        daily: List[Tuple[str, float]] = []
        for offset in range(days_for_chart - 1, -1, -1):
            day = time.strftime("%Y-%m-%d", time.localtime(now - offset * 86400))
            daily.append((day, day_buckets.get(day, 0.0)))

        provider_counts: Dict[str, int] = {}
        for event in session_events:
            name = PROVIDER_LABELS.get(str(event.get("provider", "")), "其它")
            provider_counts[name] = provider_counts.get(name, 0) + 1
        providers = sorted(provider_counts.items(), key=lambda item: -item[1])

        recent = [
            (
                float(event.get("ts", 0)),
                str(event.get("title", "")),
                str(event.get("type", "")),
            )
            for event in sorted(events, key=lambda e: float(e.get("ts", 0)), reverse=True)[:8]
        ]

        return AgentActivityReport(
            sessions=len(session_events),
            completed=len(done_events),
            busy_seconds=total_busy,
            daily=daily,
            providers=providers,
            recent=recent,
        )
