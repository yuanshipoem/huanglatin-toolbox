"""喝水管理：轻量记录 + 到点提醒。

设计原则：
- 「记录」是核心，「提醒」只是记录的触发器。用户提醒前自己喝了也能随时记，
  记完就重置计时，不会再被打扰——这才是管理而不是骚扰。
- 数据只落本机 data/hydration.json，复用 storage 的原子写；坏文件静默降级。
- 只管「今天」：次数、总量、距上次多久、目标进度。不做周/月报表，那是健康 App 的事。
- 跨天自动切到新的一天，历史日志只保留最近 N 天，避免文件无限增长。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from .storage import atomic_write_json, read_json_object

_VERSION = 1
_KEEP_DAYS = 7
_MAX_PER_DAY = 200  # 单日记录上限，防手滑连点把文件撑爆


def _day_key(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))


@dataclass(frozen=True)
class Drink:
    ts: float
    amount: int


@dataclass(frozen=True)
class DaySummary:
    count: int
    amount: int
    goal: int
    first_ts: float
    last_ts: float

    @property
    def ratio(self) -> float:
        if self.goal <= 0:
            return 0.0
        return min(1.0, self.amount / float(self.goal))


class HydrationTracker:
    """喝水记录与提醒判断，纯数据层，不碰 Qt。"""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.enabled = False
        self.interval_min = 45
        self.amount_ml = 250
        self.goal_ml = 2000
        self.logs: Dict[str, List[Dict[str, Any]]] = {}
        self.warnings: List[str] = []
        self._load()

    # ------------------------------------------------------------------
    # 持久化
    # ------------------------------------------------------------------

    def _load(self) -> None:
        data, reason = read_json_object(self.path)
        if not data:
            # 首次启动文件不存在是正常情况，不算警告
            if reason and "文件不存在" not in reason:
                self.warnings.append(reason)
            return
        if data.get("version") != _VERSION:
            self.warnings.append("喝水记录版本不兼容，已忽略旧数据")
            return
        cfg = data.get("settings") or {}
        self.enabled = bool(cfg.get("enabled", False))
        try:
            self.interval_min = int(cfg.get("interval_min", 45))
        except (TypeError, ValueError):
            self.interval_min = 45
        if self.interval_min not in (30, 45, 60, 90):
            self.interval_min = 45
        try:
            self.amount_ml = int(cfg.get("amount_ml", 250))
        except (TypeError, ValueError):
            self.amount_ml = 250
        if self.amount_ml not in (150, 250, 350, 500):
            self.amount_ml = 250
        try:
            self.goal_ml = int(cfg.get("goal_ml", 2000))
        except (TypeError, ValueError):
            self.goal_ml = 2000
        if self.goal_ml not in (1000, 1500, 2000, 2500, 3000):
            self.goal_ml = 2000
        logs = data.get("logs") or {}
        if isinstance(logs, dict):
            for day, rows in logs.items():
                if not isinstance(day, str) or not isinstance(rows, list):
                    continue
                clean = []
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    try:
                        ts = float(row.get("ts", 0))
                        amount = int(row.get("amount", 0))
                    except (TypeError, ValueError):
                        continue
                    if ts > 0 and amount > 0:
                        clean.append({"ts": ts, "amount": amount})
                if clean:
                    self.logs[day] = clean[-_MAX_PER_DAY:]
        self._prune()

    def save(self) -> None:
        self._prune()
        atomic_write_json(
            self.path,
            {
                "version": _VERSION,
                "settings": {
                    "enabled": self.enabled,
                    "interval_min": self.interval_min,
                    "amount_ml": self.amount_ml,
                    "goal_ml": self.goal_ml,
                },
                "logs": self.logs,
            },
        )

    def _prune(self, now: Optional[float] = None) -> None:
        now = now or time.time()
        # 只保留最近 _KEEP_DAYS 天；用日期字符串排序即可（YYYY-MM-DD 字典序=时间序）
        cutoff = _day_key(now - (_KEEP_DAYS - 1) * 86400)
        for day in [d for d in self.logs if d < cutoff]:
            del self.logs[day]

    # ------------------------------------------------------------------
    # 设置
    # ------------------------------------------------------------------

    def configure(
        self,
        enabled: Optional[bool] = None,
        interval_min: Optional[int] = None,
        amount_ml: Optional[int] = None,
        goal_ml: Optional[int] = None,
    ) -> None:
        if enabled is not None:
            self.enabled = bool(enabled)
        if interval_min in (30, 45, 60, 90):
            self.interval_min = int(interval_min)
        if amount_ml in (150, 250, 350, 500):
            self.amount_ml = int(amount_ml)
        if goal_ml in (1000, 1500, 2000, 2500, 3000):
            self.goal_ml = int(goal_ml)
        self.save()

    # ------------------------------------------------------------------
    # 记录与查询
    # ------------------------------------------------------------------

    def record(self, amount: Optional[int] = None, now: Optional[float] = None) -> Drink:
        now = now if now is not None else time.time()
        amount = int(amount or self.amount_ml)
        day = _day_key(now)
        rows = self.logs.setdefault(day, [])
        # 手滑连点保护：3 秒内不重复记（系统时钟被往回调时不拦截）
        if rows and 0 <= now - rows[-1]["ts"] < 3:
            return Drink(rows[-1]["ts"], rows[-1]["amount"])
        rows.append({"ts": now, "amount": amount})
        del rows[:-_MAX_PER_DAY]
        self.save()
        return Drink(now, amount)

    def clear_day(self, now: Optional[float] = None) -> None:
        self.logs.pop(_day_key(now or time.time()), None)
        self.save()

    def clear_all(self) -> None:
        self.logs.clear()
        self.save()

    def drinks(self, now: Optional[float] = None) -> List[Drink]:
        rows = self.logs.get(_day_key(now or time.time()), [])
        return [Drink(float(r["ts"]), int(r["amount"])) for r in rows]

    def summary(self, now: Optional[float] = None) -> DaySummary:
        drinks = self.drinks(now)
        if not drinks:
            return DaySummary(0, 0, self.goal_ml, 0.0, 0.0)
        return DaySummary(
            count=len(drinks),
            amount=sum(d.amount for d in drinks),
            goal=self.goal_ml,
            first_ts=drinks[0].ts,
            last_ts=drinks[-1].ts,
        )

    def last_ts(self, now: Optional[float] = None) -> float:
        return self.summary(now).last_ts

    def progress(self, now: Optional[float] = None) -> float:
        """距下次提醒的进度 0..1。没记录过按 1.0（该喝了）处理。"""
        now = now if now is not None else time.time()
        last = self.last_ts(now)
        if not last:
            return 1.0
        span = self.interval_min * 60.0
        return max(0.0, min(1.0, (now - last) / span))

    def seconds_until_due(self, now: Optional[float] = None) -> float:
        now = now if now is not None else time.time()
        last = self.last_ts(now)
        if not last:
            return 0.0
        return max(0.0, self.interval_min * 60.0 - (now - last))

    def should_remind(self, now: Optional[float] = None) -> bool:
        return self.enabled and self.progress(now) >= 1.0
