"""本地周回顾：自然周、日汇总、安静生成与可带走的 Markdown。

周报只回答「这一周留下了什么记录」。所有数字先落到按本地自然日保存的小账本，
再从账本生成不可变快照；已有报表不依赖可能被容量上限收掉的原始明细。
"""

from __future__ import annotations

import copy
import json
import math
import time
from datetime import date, datetime, time as datetime_time, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from .storage import atomic_write_json, read_json_object

WEEKLY_VERSION = 1
MAX_REPORTS = 52
MAX_LEDGER_DAYS = 420
MAX_MESSAGE_CHARS = 160
MAX_RESPONSE_CHARS = 160

RESPONSE_LABELS = {
    "continuing": "还在做",
    "some": "做了些",
    "letting_go": "先放下",
}

WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(float(ts)).astimezone().isoformat(timespec="seconds")


def _local_date(ts: float) -> date:
    return datetime.fromtimestamp(float(ts)).date()


def _midnight(day: date) -> float:
    return datetime.combine(day, datetime_time.min).timestamp()


def week_key(ts: float) -> str:
    """时间戳所在自然周的 ISO 周键，例如 2026-W52。"""
    iso = _local_date(ts).isocalendar()
    return f"{iso.year:04d}-W{iso.week:02d}"


def week_key_for_day(day: str) -> str:
    parsed = date.fromisoformat(day)
    iso = parsed.isocalendar()
    return f"{iso.year:04d}-W{iso.week:02d}"


def monday_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


def week_bounds(key: str) -> Tuple[float, float, date, date]:
    """返回 [周一 00:00, 下周一 00:00) 时间戳及两端日期。"""
    try:
        year_text, week_text = key.split("-W", 1)
        monday = date.fromisocalendar(int(year_text), int(week_text), 1)
    except (ValueError, TypeError, OverflowError, OSError) as exc:
        raise ValueError(f"无效周编号：{key}") from exc
    try:
        next_monday = monday + timedelta(days=7)
        return _midnight(monday), _midnight(next_monday), monday, next_monday - timedelta(days=1)
    except (ValueError, OverflowError, OSError) as exc:
        raise ValueError(f"无效周编号：{key}") from exc


def shift_week(key: str, delta: int = 1) -> str:
    _start, _end, monday, _sunday = week_bounds(key)
    return week_key(_midnight(monday + timedelta(days=7 * int(delta))))


def previous_week(key: str) -> str:
    return shift_week(key, -1)


def response_label(status: Any) -> str:
    """把留言回应的内部取值换成界面/导出里的短标签。"""
    return RESPONSE_LABELS.get(str(status or ""), "")


def report_summary(report: Mapping[str, Any]) -> str:
    """往期目录用的一句事实摘要；只取数字，不带工具或文档名称。"""
    tools = report.get("tools") if isinstance(report.get("tools"), Mapping) else {}
    writing = report.get("writing") if isinstance(report.get("writing"), Mapping) else {}
    agent = report.get("agent") if isinstance(report.get("agent"), Mapping) else {}
    words = _safe_int(writing.get("words"))
    launches = _safe_int(tools.get("launches"))
    completed = _safe_int(agent.get("completed"))
    sessions = _safe_int(agent.get("sessions"))
    if words > 0:
        primary = f"写作 {words:,} 字"
    elif launches > 0:
        primary = f"工具启动 {launches:,} 次"
    elif completed > 0:
        primary = f"Agent 完成 {completed:,} 项"
    elif sessions > 0:
        primary = f"Agent 观察 {sessions:,} 个会话"
    elif _safe_float(tools.get("seconds")) > 0:
        primary = f"工具运行 {format_duration(_safe_float(tools.get('seconds')))}"
    elif _safe_float(writing.get("seconds")) > 0:
        primary = f"写作 {format_duration(_safe_float(writing.get('seconds')))}"
    else:
        primary = "有活动记录"
    rhythm = report.get("rhythm") if isinstance(report.get("rhythm"), list) else []
    active_days = sum(1 for row in rhythm if isinstance(row, Mapping) and row.get("active"))
    return f"{primary} · {active_days} 天有记录"


def public_headline(report: Mapping[str, Any], *, include_tool_names: bool = True) -> str:
    """导出时隐藏具体工具名后的标题；原快照仍保持原样。"""
    stored = str(report.get("headline") or "")
    if include_tool_names:
        return stored
    tools = report.get("tools") if isinstance(report.get("tools"), Mapping) else {}
    writing = report.get("writing") if isinstance(report.get("writing"), Mapping) else {}
    agent = report.get("agent") if isinstance(report.get("agent"), Mapping) else {}
    rhythm = report.get("rhythm") if isinstance(report.get("rhythm"), list) else []
    active_days = _safe_int(report.get("active_days"))
    if not active_days:
        active_days = sum(1 for row in rhythm if isinstance(row, Mapping) and row.get("active"))
    parts: List[str] = []
    launches = _safe_int(tools.get("launches"))
    used = _safe_int(tools.get("tools_used"))
    seconds = _safe_float(tools.get("seconds"))
    if launches > 0:
        parts.append(f"工具启动了 {launches:,} 次" + (f"，用过 {used} 个工具" if used else ""))
    elif seconds > 0:
        parts.append(f"工具运行了 {format_duration(seconds)}")
    words = _safe_int(writing.get("words"))
    if words > 0:
        parts.append(f"Word 写作新增 {words:,} 字")
    completed = _safe_int(agent.get("completed"))
    sessions = _safe_int(agent.get("sessions"))
    if completed > 0:
        parts.append(f"Agent 完成了 {completed:,} 项任务")
    elif sessions > 0:
        parts.append(f"观察到 {sessions:,} 个 Agent 会话")
    if not parts:
        return "这一周留下了记录，暂时没有更多可归纳的变化。"
    return f"这周有 {active_days} 天留下记录，" + "；".join(parts) + "。"


def _safe_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    try:
        if isinstance(value, float) and not math.isfinite(value):
            return default
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return min(max(0, number), 10**12)


def _safe_float(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(number) or number < 0:
        return default
    return min(number, 1e12)


def empty_day() -> Dict[str, Any]:
    return {
        "tools": {},
        "writing": {"words": 0, "seconds": 0.0},
        "agent": {"sessions": 0, "completed": 0, "busy_seconds": 0.0, "providers": {}},
    }


def day_has_activity(day: Mapping[str, Any]) -> bool:
    tools = day.get("tools") if isinstance(day.get("tools"), dict) else {}
    if any(
        _safe_int(item.get("launches")) > 0 or _safe_float(item.get("seconds")) > 0
        for item in tools.values()
        if isinstance(item, dict)
    ):
        return True
    writing = day.get("writing") if isinstance(day.get("writing"), dict) else {}
    if _safe_int(writing.get("words")) > 0 or _safe_float(writing.get("seconds")) > 0:
        return True
    agent = day.get("agent") if isinstance(day.get("agent"), dict) else {}
    return bool(
        _safe_int(agent.get("sessions")) > 0
        or _safe_int(agent.get("completed")) > 0
        or _safe_float(agent.get("busy_seconds")) > 0
    )


def format_duration(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    if seconds < 60:
        return f"{int(round(seconds))} 秒"
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"{minutes} 分钟"
    hours, remain = divmod(minutes, 60)
    return f"{hours} 小时 {remain} 分" if remain else f"{hours} 小时"


def _max_into(mapping: Dict[str, Any], key: str, value: Any) -> bool:
    old = mapping.get(key)
    if old is None and isinstance(value, dict):
        mapping[key] = copy.deepcopy(value)
        return True
    if isinstance(value, dict) and isinstance(old, dict):
        changed = False
        for subkey, subvalue in value.items():
            if isinstance(subvalue, dict):
                if not isinstance(old.get(subkey), dict):
                    old[subkey] = {}
                changed = _max_into(old, subkey, subvalue) or changed
            elif isinstance(subvalue, (int, float)) and not isinstance(subvalue, bool):
                if subvalue > old.get(subkey, 0):
                    old[subkey] = subvalue
                    changed = True
        return changed
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if old is None:
            if value > 0:
                mapping[key] = value
                return True
            return False
        if value > old:
            mapping[key] = value
            return True
        return False
    if old is None and value not in (None, ""):
        mapping[key] = value
        return True
    return False


def _clean_day(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        return empty_day()
    result = empty_day()
    tools = raw.get("tools") if isinstance(raw.get("tools"), dict) else {}
    for tool_id, item in tools.items():
        if not isinstance(item, dict) or not str(tool_id):
            continue
        result["tools"][str(tool_id)] = {
            "name": str(item.get("name") or "已删除的工具"),
            "category": str(item.get("category") or ""),
            "launches": _safe_int(item.get("launches")),
            "seconds": round(_safe_float(item.get("seconds")), 1),
        }
    writing = raw.get("writing") if isinstance(raw.get("writing"), dict) else {}
    result["writing"] = {
        "words": _safe_int(writing.get("words")),
        "seconds": round(_safe_float(writing.get("seconds")), 1),
    }
    agent = raw.get("agent") if isinstance(raw.get("agent"), dict) else {}
    providers = agent.get("providers") if isinstance(agent.get("providers"), dict) else {}
    result["agent"] = {
        "sessions": _safe_int(agent.get("sessions")),
        "completed": _safe_int(agent.get("completed")),
        "busy_seconds": round(_safe_float(agent.get("busy_seconds")), 1),
        "providers": {
            str(name): _safe_int(count)
            for name, count in providers.items()
            if _safe_int(count) > 0
        },
    }
    return result


def _split_interval(start: float, end: float) -> Iterable[Tuple[str, float]]:
    """把时间区间按本地午夜切开，分别归属自然日。"""
    if end <= start:
        return
    cursor = float(start)
    while cursor < end:
        day = _local_date(cursor)
        next_midnight = _midnight(day + timedelta(days=1))
        part_end = min(float(end), next_midnight)
        if part_end > cursor:
            yield day.isoformat(), part_end - cursor
        cursor = max(part_end, cursor + 1e-6)


def _finite_number(value: Any, allow_negative: bool = False) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and (allow_negative or float(value) >= 0)
    )


def _valid_report(key: str, raw: Any) -> bool:
    """备份里的周报快照必须是一份可安全绘制的完整结构。

    只检查已知字段；来自旧版或损坏备份的半截快照会被跳过，不能让它拖垮页面。
    """
    if not isinstance(raw, Mapping) or raw.get("id") != key:
        return False
    try:
        _start_ts, _end_ts, monday, sunday = week_bounds(key)
    except ValueError:
        return False
    iso = monday.isocalendar()
    if (
        raw.get("year") != iso.year
        or raw.get("week") != iso.week
        or raw.get("start_date") != monday.isoformat()
        or raw.get("end_date") != sunday.isoformat()
        or not isinstance(raw.get("headline"), str)
        or not isinstance(raw.get("coverage_partial"), bool)
        or not isinstance(raw.get("coverage_note"), str)
        or not isinstance(raw.get("seen"), bool)
        or not isinstance(raw.get("from_previous_message", ""), str)
        or not _finite_number(raw.get("active_days"))
        or float(raw["active_days"]) > 7
    ):
        return False
    for field in ("created_at", "updated_at"):
        stamp = raw.get(field)
        if not isinstance(stamp, str):
            return False
        try:
            datetime.fromisoformat(stamp)
        except ValueError:
            return False
    tools = raw.get("tools")
    if not isinstance(tools, Mapping) or not _finite_number(tools.get("seconds")):
        return False
    if not _finite_number(tools.get("launches")) or not _finite_number(tools.get("tools_used")):
        return False
    top = tools.get("top")
    if not isinstance(top, list):
        return False
    for item in top:
        if not isinstance(item, Mapping) or not isinstance(item.get("name"), str):
            return False
        if not _finite_number(item.get("launches")) or not _finite_number(item.get("seconds")):
            return False
    writing = raw.get("writing")
    if not isinstance(writing, Mapping) or not all(
        _finite_number(writing.get(field)) for field in ("words", "seconds", "active_days")
    ):
        return False
    agent = raw.get("agent")
    if not isinstance(agent, Mapping) or not all(
        _finite_number(agent.get(field)) for field in ("sessions", "completed", "busy_seconds")
    ):
        return False
    providers = agent.get("providers")
    if not isinstance(providers, list):
        return False
    for pair in providers:
        if (
            not isinstance(pair, (list, tuple))
            or len(pair) != 2
            or not isinstance(pair[0], str)
            or not _finite_number(pair[1])
        ):
            return False
    rhythm = raw.get("rhythm")
    if not isinstance(rhythm, list) or len(rhythm) != 7:
        return False
    for offset, row in enumerate(rhythm):
        day = monday + timedelta(days=offset)
        if not isinstance(row, Mapping) or row.get("date") != day.isoformat() or row.get("weekday") != WEEKDAYS[offset]:
            return False
        for flag in ("active", "tools", "writing", "agent"):
            if not isinstance(row.get(flag), bool):
                return False
        for field in (
            "launches",
            "tool_seconds",
            "words",
            "writing_seconds",
            "sessions",
            "completed",
            "busy_seconds",
        ):
            if not _finite_number(row.get(field)):
                return False
    comparisons = raw.get("comparisons")
    if not isinstance(comparisons, list):
        return False
    for item in comparisons:
        if not isinstance(item, Mapping) or not isinstance(item.get("summary"), str):
            return False
        if not all(_finite_number(item.get(field)) for field in ("current", "previous")):
            return False
        if not _finite_number(item.get("delta"), allow_negative=True):
            return False
    return True


class WeeklyReportStore:
    """周报账本、留言与已生成快照。只做本地读写，不依赖 Qt。"""

    def __init__(self, path: str | Path, now: Optional[float] = None):
        self.path = Path(path)
        self.warnings: List[str] = []
        self._readonly_reason: Optional[str] = None
        self._save_warned = False
        self.days: Dict[str, Dict[str, Any]] = {}
        self.reports: Dict[str, Dict[str, Any]] = {}
        self.messages: Dict[str, str] = {}
        self.responses: Dict[str, Dict[str, str]] = {}
        self.capture_after = 0.0
        self.writing_baseline: Dict[str, Dict[str, Any]] = {}
        self.writing_baseline_pending = False
        self.tracking_since = _local_date(time.time() if now is None else now).isoformat()
        fresh = not self.path.exists()
        self._load(now)
        if fresh:
            self.save()

    # ------------------------------------------------------------------
    # 存取
    # ------------------------------------------------------------------

    def _load(self, now: Optional[float]) -> None:
        payload, reason = read_json_object(self.path)
        if self.path.exists() and payload is None:
            self.warnings.append(reason or "weekly_report.json 无法读取")
            self._readonly_reason = "原文件损坏"
            return
        if not isinstance(payload, dict):
            return
        if payload.get("version") != WEEKLY_VERSION:
            self.warnings.append("周报文件版本不受支持，已暂不加载")
            self._readonly_reason = "版本不受支持"
            return
        if any(not isinstance(payload.get(field), dict) for field in ("days", "reports", "messages")):
            self.warnings.append("周报文件结构异常，已只读保护，未覆盖原文件")
            self._readonly_reason = "文件结构异常"
            return
        raw_responses = payload.get("responses", {})
        if not isinstance(raw_responses, Mapping):
            self.warnings.append("周报文件结构异常，已只读保护，未覆盖原文件")
            self._readonly_reason = "文件结构异常"
            return
        damaged = False
        days = payload.get("days")
        for key, raw in days.items():
            try:
                parsed = date.fromisoformat(str(key))
            except ValueError:
                damaged = True
                continue
            if not isinstance(raw, Mapping):
                damaged = True
                continue
            self.days[parsed.isoformat()] = _clean_day(raw)
        reports = payload.get("reports")
        for key, value in reports.items():
            try:
                week_bounds(str(key))
            except ValueError:
                damaged = True
                continue
            if _valid_report(str(key), value):
                self.reports[str(key)] = copy.deepcopy(value)
            else:
                damaged = True
        messages = payload.get("messages")
        for key, value in messages.items():
            try:
                week_bounds(str(key))
            except ValueError:
                damaged = True
                continue
            if not isinstance(value, str):
                damaged = True
                continue
            text = value.strip()[:MAX_MESSAGE_CHARS]
            if text:
                self.messages[str(key)] = text
        for key, value in raw_responses.items():
            try:
                week_bounds(str(key))
            except ValueError:
                damaged = True
                continue
            if not isinstance(value, Mapping):
                damaged = True
                continue
            status = value.get("status", "")
            text_value = value.get("text", "")
            if not isinstance(status, str) or status not in ("", *RESPONSE_LABELS):
                damaged = True
                continue
            if not isinstance(text_value, str):
                damaged = True
                continue
            text = text_value.strip()[:MAX_RESPONSE_CHARS]
            if status or text:
                self.responses[str(key)] = {"status": status, "text": text}
        since = str(payload.get("tracking_since") or "")
        try:
            self.tracking_since = date.fromisoformat(since).isoformat()
        except ValueError:
            self.tracking_since = _local_date(time.time() if now is None else now).isoformat()
            damaged = True
        after = payload.get("capture_after", 0.0)
        if _finite_number(after):
            self.capture_after = float(after)
        elif after not in (None, 0, 0.0):
            damaged = True
        baseline = payload.get("writing_baseline", {})
        if isinstance(baseline, Mapping):
            for day, values in baseline.items():
                try:
                    name = date.fromisoformat(str(day)).isoformat()
                except ValueError:
                    damaged = True
                    continue
                if not isinstance(values, Mapping):
                    damaged = True
                    continue
                words = values.get("words", 0)
                seconds = values.get("seconds", 0.0)
                if not _finite_number(words) or not _finite_number(seconds):
                    damaged = True
                    continue
                self.writing_baseline[name] = {
                    "words": _safe_int(words),
                    "seconds": _safe_float(seconds),
                }
        else:
            damaged = True
        pending = payload.get("writing_baseline_pending", False)
        if isinstance(pending, bool):
            self.writing_baseline_pending = pending
        else:
            damaged = True
        if damaged:
            self.warnings.append("周报文件含异常条目，已只读保护，未覆盖原文件")
            self._readonly_reason = "文件含异常条目"

    def _payload(self) -> Dict[str, Any]:
        return {
            "version": WEEKLY_VERSION,
            "tracking_since": self.tracking_since,
            "capture_after": self.capture_after,
            "writing_baseline": self.writing_baseline,
            "writing_baseline_pending": self.writing_baseline_pending,
            "days": self.days,
            "reports": self.reports,
            "messages": self.messages,
            "responses": self.responses,
        }

    def save(self) -> bool:
        if self._readonly_reason is not None:
            if not self._save_warned:
                self.warnings.append(f"周报文件{self._readonly_reason}，已只读保护，未覆盖原文件")
                self._save_warned = True
            return False
        try:
            atomic_write_json(self.path, self._payload())
            return True
        except OSError:
            self.warnings.append("周报文件写入失败，本次统计可能没有保存")
            return False

    # ------------------------------------------------------------------
    # 原始来源 → 日汇总（只增不减，重复刷新不会翻倍）
    # ------------------------------------------------------------------

    def capture_usage(self, catalog: Any, now: Optional[float] = None) -> bool:
        state = getattr(catalog, "state", None)
        if state is None:
            return False
        cutoff = self.capture_after
        launches: Dict[str, Dict[str, Dict[str, Any]]] = {}
        sessions: Dict[str, Dict[str, Dict[str, Any]]] = {}
        for item in list(getattr(state, "history", []) or []):
            if not isinstance(item, dict):
                continue
            tool_id = str(item.get("id") or "")
            ts = _safe_float(item.get("ts"))
            if not tool_id or ts <= 0 or ts <= cutoff:
                continue
            day = _local_date(ts).isoformat()
            bucket = launches.setdefault(day, {}).setdefault(
                tool_id, {"launches": 0, "seconds": 0.0, "name": "", "category": ""}
            )
            bucket["launches"] += 1
        for item in list(getattr(state, "sessions", []) or []):
            if not isinstance(item, dict):
                continue
            tool_id = str(item.get("id") or "")
            ts = _safe_float(item.get("ts"))
            seconds = _safe_float(item.get("sec"))
            if not tool_id or ts <= 0 or seconds <= 0 or ts <= cutoff:
                continue
            start = max(ts - seconds, cutoff)
            if ts <= start:
                continue
            for day, overlap in _split_interval(start, ts):
                bucket = sessions.setdefault(day, {}).setdefault(
                    tool_id, {"launches": 0, "seconds": 0.0, "name": "", "category": ""}
                )
                bucket["seconds"] += overlap

        changed = False
        raw_days = set(launches) | set(sessions)
        for day in sorted(raw_days):
            target = self.days.setdefault(day, empty_day())
            ids = sorted(set(launches.get(day, {})) | set(sessions.get(day, {})))
            for tool_id in ids:
                raw = launches.get(day, {}).get(tool_id) or sessions.get(day, {}).get(tool_id) or {}
                found = catalog.find_tool(tool_id)
                if found:
                    category, tool = found
                    name, category_name = str(tool.name), str(category.name)
                else:
                    name, category_name = "已删除的工具", ""
                existing = target["tools"].get(tool_id)
                la = int((launches.get(day, {}).get(tool_id) or {}).get("launches", 0))
                se = round(float((sessions.get(day, {}).get(tool_id) or {}).get("seconds", 0.0)), 1)
                if existing is None:
                    target["tools"][tool_id] = {
                        "name": name,
                        "category": category_name,
                        "launches": la,
                        "seconds": se,
                    }
                    changed = True
                    continue
                if la > existing.get("launches", 0):
                    existing["launches"] = la
                    changed = True
                if se > existing.get("seconds", 0.0):
                    existing["seconds"] = se
                    changed = True
                # 优先显示当前清单中的名称；已删除工具保留最后知道的名称
                if found and existing.get("name") != name:
                    existing["name"], existing["category"] = name, category_name
                    changed = True
        return changed

    def _writing_rows(self, tracker: Any, now: Optional[float]) -> Dict[str, Dict[str, Any]]:
        method = getattr(tracker, "writing_daily_series", None)
        if method is None:
            return {}
        rows = method(now=now) or []
        result: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            try:
                day = date.fromisoformat(str(row.get("date") or "")).isoformat()
            except ValueError:
                continue
            raw_words = row.get("words", 0)
            raw_seconds = row.get("seconds", 0)
            if not _finite_number(raw_words) or not _finite_number(raw_seconds):
                continue
            words = _safe_int(raw_words)
            seconds = round(_safe_float(raw_seconds), 1)
            if words <= 0 and seconds <= 0:
                continue
            result[day] = {"words": words, "seconds": seconds}
        return result

    def capture_writing(self, tracker: Any, now: Optional[float] = None) -> bool:
        method = getattr(tracker, "writing_daily_series", None)
        if method is None:
            return False
        rows = self._writing_rows(tracker, now)
        if self.writing_baseline_pending:
            # 重启/清空时若没有带上追踪器，下一次捕获先把它此刻的累计值当作起点，
            # 只统计之后新增的部分，不能把旧历史重新灌回来。
            self.writing_baseline = copy.deepcopy(rows)
            self.writing_baseline_pending = False
            return True
        changed = False
        for day, row in rows.items():
            base = self.writing_baseline.get(day, {})
            words = max(0, row["words"] - _safe_int(base.get("words")))
            seconds = max(0.0, row["seconds"] - _safe_float(base.get("seconds")))
            if words <= 0 and seconds <= 0:
                continue
            target = self.days.setdefault(day, empty_day())
            if words > target["writing"].get("words", 0):
                target["writing"]["words"] = words
                changed = True
            if seconds > target["writing"].get("seconds", 0.0):
                target["writing"]["seconds"] = seconds
                changed = True
        return changed

    def capture_agent(self, agent_log: Any, now: Optional[float] = None) -> bool:
        cutoff = self.capture_after
        events: Dict[str, Dict[str, Any]] = {}
        segments: Dict[str, Dict[str, float]] = {}
        for event in list(getattr(agent_log, "events", []) or []):
            if not isinstance(event, dict):
                continue
            ts = _safe_float(event.get("ts"))
            if ts <= 0 or ts <= cutoff:
                continue
            day = _local_date(ts).isoformat()
            bucket = events.setdefault(day, {"sessions": 0, "completed": 0, "providers": {}})
            kind = str(event.get("type") or "")
            if kind == "session":
                bucket["sessions"] += 1
                provider = str(event.get("provider") or "generic")
                bucket["providers"][provider] = bucket["providers"].get(provider, 0) + 1
            elif kind == "done":
                bucket["completed"] += 1
        for segment in list(getattr(agent_log, "segments", []) or []):
            if not isinstance(segment, dict):
                continue
            start = _safe_float(segment.get("start"))
            end = _safe_float(segment.get("end"))
            if start <= 0 or end <= start:
                continue
            start = max(start, cutoff)
            if end <= start:
                continue
            for day, overlap in _split_interval(start, end):
                segments[day] = segments.get(day, {})
                segments[day]["busy"] = segments[day].get("busy", 0.0) + overlap

        changed = False
        for day in sorted(set(events) | set(segments)):
            target = self.days.setdefault(day, empty_day())["agent"]
            raw = events.get(day, {"sessions": 0, "completed": 0, "providers": {}})
            for key in ("sessions", "completed"):
                if raw[key] > target.get(key, 0):
                    target[key] = raw[key]
                    changed = True
            busy = round(segments.get(day, {}).get("busy", 0.0), 1)
            if busy > target.get("busy_seconds", 0.0):
                target["busy_seconds"] = busy
                changed = True
            for provider, count in raw["providers"].items():
                if count > target["providers"].get(provider, 0):
                    target["providers"][provider] = count
                    changed = True
        return changed

    # ------------------------------------------------------------------
    # 从日汇总生成与刷新周快照
    # ------------------------------------------------------------------

    def _week_days(self, key: str) -> List[Tuple[str, Dict[str, Any]]]:
        start_ts, end_ts, monday, sunday = week_bounds(key)
        rows: List[Tuple[str, Dict[str, Any]]] = []
        cursor = monday
        while cursor <= sunday:
            name = cursor.isoformat()
            if name in self.days:
                rows.append((name, self.days[name]))
            cursor += timedelta(days=1)
        return rows

    def _aggregate(self, key: str) -> Dict[str, Any]:
        rows = self._week_days(key)
        tools: Dict[str, Dict[str, Any]] = {}
        writing = {"words": 0, "seconds": 0.0, "active_days": 0}
        agent = {"sessions": 0, "completed": 0, "busy_seconds": 0.0, "providers": {}}
        rhythm: List[Dict[str, Any]] = []
        active_days = 0
        start_ts, end_ts, monday, sunday = week_bounds(key)
        for offset in range(7):
            day = (monday + timedelta(days=offset)).isoformat()
            data = self.days.get(day, empty_day())
            day_tools = data["tools"]
            day_launches = sum(_safe_int(v.get("launches")) for v in day_tools.values())
            day_tool_seconds = sum(_safe_float(v.get("seconds")) for v in day_tools.values())
            day_writing = data["writing"]
            day_agent = data["agent"]
            active = day_has_activity(data)
            if active:
                active_days += 1
            if day_writing["words"] > 0 or day_writing["seconds"] > 0:
                writing["active_days"] += 1
            writing["words"] += _safe_int(day_writing["words"])
            writing["seconds"] += _safe_float(day_writing["seconds"])
            for tool_id, item in day_tools.items():
                merged = tools.setdefault(
                    tool_id,
                    {
                        "id": tool_id,
                        "name": str(item.get("name") or "已删除的工具"),
                        "category": str(item.get("category") or ""),
                        "launches": 0,
                        "seconds": 0.0,
                    },
                )
                if item.get("name"):
                    merged["name"] = str(item.get("name"))
                if item.get("category"):
                    merged["category"] = str(item.get("category"))
                merged["launches"] += _safe_int(item.get("launches"))
                merged["seconds"] += _safe_float(item.get("seconds"))
            agent["sessions"] += _safe_int(day_agent["sessions"])
            agent["completed"] += _safe_int(day_agent["completed"])
            agent["busy_seconds"] += _safe_float(day_agent["busy_seconds"])
            for provider, count in day_agent["providers"].items():
                agent["providers"][provider] = agent["providers"].get(provider, 0) + _safe_int(count)
            rhythm.append(
                {
                    "date": day,
                    "weekday": WEEKDAYS[offset],
                    "active": active,
                    "tools": day_launches > 0 or day_tool_seconds > 0,
                    "launches": day_launches,
                    "tool_seconds": round(day_tool_seconds, 1),
                    "writing": day_writing["words"] > 0 or day_writing["seconds"] > 0,
                    "words": _safe_int(day_writing["words"]),
                    "writing_seconds": round(_safe_float(day_writing["seconds"]), 1),
                    "agent": day_agent["sessions"] > 0 or day_agent["completed"] > 0 or day_agent["busy_seconds"] > 0,
                    "sessions": _safe_int(day_agent["sessions"]),
                    "completed": _safe_int(day_agent["completed"]),
                    "busy_seconds": round(_safe_float(day_agent["busy_seconds"]), 1),
                }
            )
        tool_list = sorted(
            tools.values(),
            key=lambda item: (-item["launches"], -item["seconds"], item["name"]),
        )
        for item in tool_list:
            item["seconds"] = round(float(item["seconds"]), 1)
        return {
            "tools": {
                "launches": sum(item["launches"] for item in tool_list),
                "seconds": round(sum(item["seconds"] for item in tool_list), 1),
                "tools_used": len(tool_list),
                "top": tool_list[:3],
            },
            "writing": {
                "words": writing["words"],
                "seconds": round(writing["seconds"], 1),
                "active_days": writing["active_days"],
            },
            "agent": {
                "sessions": agent["sessions"],
                "completed": agent["completed"],
                "busy_seconds": round(agent["busy_seconds"], 1),
                "providers": sorted(
                    agent["providers"].items(), key=lambda item: (-item[1], item[0])
                ),
            },
            "rhythm": rhythm,
            "active_days": active_days,
        }

    def _comparison(
        self, key: str, current: Mapping[str, Any], previous: Optional[Mapping[str, Any]], prev_coverage: bool
    ) -> List[Dict[str, Any]]:
        current_start = week_bounds(key)[2].isoformat()
        current_complete = current_start >= self.tracking_since
        if not current_complete or not prev_coverage or previous is None:
            return []
        specs = [
            ("words", "Word 写作新增字数", "writing", "words", 200, "字", "字数"),
            ("tool_seconds", "工具运行时长", "tools", "seconds", 600, "duration", "时长"),
            ("completed", "Agent 完成任务", "agent", "completed", 3, "项", "任务"),
        ]
        results: List[Dict[str, Any]] = []
        for metric_key, label, section, field, threshold, unit, noun in specs:
            cur = _safe_float(current.get(section, {}).get(field))
            prev = _safe_float(previous.get(section, {}).get(field))
            if max(cur, prev) < threshold:
                continue
            delta = cur - prev
            if unit == "duration":
                cur_text = format_duration(cur)
                delta_text = format_duration(abs(delta))
                if abs(delta) < 60:
                    trend = "与上周基本持平"
                else:
                    trend = f"比上周{'多' if delta > 0 else '少'} {delta_text}"
                summary = f"{cur_text}，{trend}"
            elif unit == "项":
                trend = "与上周持平" if delta == 0 else f"比上周{'多' if delta > 0 else '少'} {abs(int(round(delta)))} 项"
                summary = f"完成 {int(round(cur))} 项，{trend}"
            else:
                if delta == 0:
                    trend = "与上周持平"
                else:
                    trend = f"比上周{'多' if delta > 0 else '少'} {abs(int(round(delta))):,} 字"
                summary = f"新增 {int(round(cur)):,} 字，{trend}"
            results.append(
                {
                    "key": metric_key,
                    "label": label,
                    "current": round(cur, 1),
                    "previous": round(prev, 1),
                    "delta": round(delta, 1),
                    "summary": summary,
                }
            )
        return results

    def _headline(self, agg: Mapping[str, Any]) -> str:
        parts: List[str] = []
        tools = agg["tools"]
        if tools["top"] and tools["launches"] > 0:
            parts.append(f"最常用的是「{tools['top'][0]['name']}」")
        elif tools["seconds"] > 0:
            parts.append(f"工具运行了 {format_duration(tools['seconds'])}")
        writing = agg["writing"]
        if writing["words"] > 0:
            parts.append(f"Word 写作新增 {writing['words']:,} 字")
        agent = agg["agent"]
        if agent["completed"] > 0:
            parts.append(f"Agent 完成了 {agent['completed']} 项任务")
        elif agent["sessions"] > 0:
            parts.append(f"观察到 {agent['sessions']} 个 Agent 会话")
        if not parts:
            return "这一周留下了记录，暂时没有更多可归纳的变化。"
        text = f"这周有 {agg['active_days']} 天留下记录，" + "；".join(parts[:2])
        if len(parts) > 2:
            text += f"；{parts[2]}"
        return text + "。"

    def _build_report(
        self, key: str, now: float, existing: Optional[Mapping[str, Any]] = None
    ) -> Optional[Dict[str, Any]]:
        agg = self._aggregate(key)
        if agg["active_days"] <= 0:
            return None
        start_ts, end_ts, monday, sunday = week_bounds(key)
        previous = previous_week(key)
        prev_agg = self._aggregate(previous)
        prev_coverage = week_bounds(previous)[2].isoformat() >= self.tracking_since
        partial = monday.isoformat() < self.tracking_since
        stamp = _iso(now)
        report = {
            "id": key,
            "year": monday.isocalendar().year,
            "week": monday.isocalendar().week,
            "start_date": monday.isoformat(),
            "end_date": sunday.isoformat(),
            "start_ts": start_ts,
            "end_ts": end_ts,
            "tools": agg["tools"],
            "writing": agg["writing"],
            "agent": agg["agent"],
            "rhythm": agg["rhythm"],
            "active_days": agg["active_days"],
            "comparisons": self._comparison(key, agg, prev_agg if prev_coverage else None, prev_coverage),
            "headline": self._headline(agg),
            "coverage_partial": partial,
            "coverage_note": (
                "根据启用周报时已有的记录生成，覆盖可能不完整。"
                if partial
                else "这一周从周一开始由工具箱记录。"
            ),
            # 留言以「目标周」为键：在 W51 的周报页写给下周的话存进 W52。
            # 所以 W52 的回顾要带回 messages[W52]，而不是再去减一周。
            "from_previous_message": self.messages.get(key, ""),
            "created_at": str((existing or {}).get("created_at") or stamp),
            "updated_at": stamp,
            "seen": bool((existing or {}).get("seen", False)),
        }
        return report

    def _refresh_existing(self, now: float) -> bool:
        changed = False
        for key in sorted(list(self.reports)):
            existing = self.reports.get(key)
            if not isinstance(existing, dict):
                continue
            rebuilt = self._build_report(key, now, existing)
            if rebuilt is None:
                continue
            old_compare = {k: v for k, v in existing.items() if k != "updated_at"}
            new_compare = {k: v for k, v in rebuilt.items() if k != "updated_at"}
            if old_compare != new_compare:
                self.reports[key] = rebuilt
                changed = True
        return changed

    def _prune(self, now: float) -> bool:
        changed = False
        cutoff = (_local_date(now) - timedelta(days=MAX_LEDGER_DAYS)).isoformat()
        for day in sorted(list(self.days)):
            if day < cutoff:
                del self.days[day]
                changed = True
        keys = sorted(self.reports)
        for key in keys[:-MAX_REPORTS] if len(keys) > MAX_REPORTS else []:
            del self.reports[key]
            changed = True
        keep_weeks = set(sorted(self.messages)[-(MAX_REPORTS + 1):])
        for key in list(self.messages):
            if key not in keep_weeks:
                del self.messages[key]
                changed = True
        keep_responses = set(sorted(self.responses)[-(MAX_REPORTS + 1):])
        for key in list(self.responses):
            if key not in keep_responses:
                del self.responses[key]
                changed = True
        return changed

    def generate_due(self, now: Optional[float] = None) -> List[str]:
        """为所有已结束且有记录的周补快照；只让最新一张成为未读。"""
        now = float(time.time() if now is None else now)
        current = week_key(now)
        candidates = set()
        for day in self.days:
            try:
                key = week_key_for_day(day)
            except ValueError:
                continue
            if key < current:
                candidates.add(key)
        created: List[str] = []
        for key in sorted(candidates)[-MAX_REPORTS:]:
            if key in self.reports:
                continue
            report = self._build_report(key, now)
            if report is not None:
                self.reports[key] = report
                created.append(key)
        if self.reports:
            newest = max(self.reports)
            changed = False
            for key, report in self.reports.items():
                if key != newest and not report.get("seen", False):
                    report["seen"] = True
                    changed = True
        else:
            changed = False
        if created or changed:
            self._prune(now)
            self.save()
        return created

    def refresh_reports(self, now: Optional[float] = None) -> bool:
        now = float(time.time() if now is None else now)
        changed = self._refresh_existing(now)
        if changed:
            self.save()
        return changed

    def sync(
        self,
        catalog: Any = None,
        tracker: Any = None,
        agent_log: Any = None,
        now: Optional[float] = None,
        generate: bool = True,
    ) -> bool:
        now = float(time.time() if now is None else now)
        changed = False
        if catalog is not None:
            changed = self.capture_usage(catalog, now) or changed
        if tracker is not None:
            changed = self.capture_writing(tracker, now) or changed
        if agent_log is not None:
            changed = self.capture_agent(agent_log, now) or changed
        if changed:
            changed = self._prune(now) or changed
        # 即使没有新原始记录，也要用已有日汇总刷新快照：备份合并可能刚补齐了旧账本，
        # 或之前一次在周一才结束的跨周会话现在才落进原始记录。
        changed = self._refresh_existing(now) or changed
        if changed:
            self.save()
        created = self.generate_due(now) if generate else []
        return changed or bool(created)

    # ------------------------------------------------------------------
    # 读取、留言、提醒与导出
    # ------------------------------------------------------------------

    def report_keys(self) -> List[str]:
        return sorted(self.reports)

    def report(self, key: Optional[str] = None) -> Optional[Dict[str, Any]]:
        key = key if key is not None else (max(self.reports) if self.reports else None)
        if key is None:
            return None
        value = self.reports.get(key)
        return copy.deepcopy(value) if isinstance(value, dict) else None

    def latest_key(self) -> Optional[str]:
        return max(self.reports) if self.reports else None

    def unread_count(self) -> int:
        return sum(1 for item in self.reports.values() if not item.get("seen", False))

    def mark_seen(self, key: Optional[str] = None) -> bool:
        changed = False
        for wid, report in self.reports.items():
            if key is not None and wid != key:
                continue
            if not report.get("seen", False):
                report["seen"] = True
                changed = True
        if changed:
            self.save()
        return changed

    def message_for_week(self, key: str) -> str:
        return self.messages.get(str(key), "")

    def response_for_week(self, key: str) -> Optional[Dict[str, str]]:
        value = self.responses.get(str(key))
        return copy.deepcopy(value) if isinstance(value, dict) else None

    def set_message(self, key: str, text: str, now: Optional[float] = None) -> bool:
        week_bounds(key)
        value = str(text or "").strip()[:MAX_MESSAGE_CHARS]
        previous = self.messages.get(key)
        if not value:
            if key not in self.messages:
                return False
            self.messages.pop(key, None)
        else:
            if self.messages.get(key) == value:
                return False
            self.messages[key] = value
        stamp = float(time.time() if now is None else now)
        self._refresh_existing(stamp)
        if not self.save():
            # 写盘失败时回滚内存态，否则重试会被误认成“没有改动”。
            if previous is None:
                self.messages.pop(key, None)
            else:
                self.messages[key] = previous
            self._refresh_existing(stamp)
            return False
        return True

    def set_response(
        self,
        key: str,
        status: str,
        text: str = "",
        now: Optional[float] = None,
    ) -> bool:
        """记下对上一周留言的回应；空状态与空正文表示清除。"""
        week_bounds(key)
        status = str(status or "").strip()
        if status not in ("", *RESPONSE_LABELS):
            raise ValueError(f"未知的回应：{status}")
        value = str(text or "").strip()[:MAX_RESPONSE_CHARS]
        previous = self.response_for_week(key)
        if not status and not value:
            if key not in self.responses:
                return False
            self.responses.pop(key, None)
        else:
            current = {"status": status, "text": value}
            if self.responses.get(key) == current:
                return False
            self.responses[key] = current
        if not self.save():
            # 与留言一样，写盘失败时恢复旧回应，不假装已经保存。
            if previous is None:
                self.responses.pop(key, None)
            else:
                self.responses[key] = previous
            return False
        return True

    def clear_activity(self, now: Optional[float] = None, tracker: Any = None) -> None:
        stamp = float(time.time() if now is None else now)
        self.days = {}
        self.reports = {}
        self.messages = {}
        self.responses = {}
        self.tracking_since = _local_date(stamp).isoformat()
        self.capture_after = stamp
        if tracker is not None:
            self.writing_baseline = self._writing_rows(tracker, stamp)
            self.writing_baseline_pending = False
        else:
            self.writing_baseline = {}
            self.writing_baseline_pending = True
        self.save()

    def restart_tracking(self, now: Optional[float] = None, tracker: Any = None) -> None:
        """关闭后再开启周报时，从今天重新起算；已有快照和留言继续保留。"""
        stamp = float(time.time() if now is None else now)
        self.tracking_since = _local_date(stamp).isoformat()
        self.capture_after = stamp
        if tracker is not None:
            self.writing_baseline = self._writing_rows(tracker, stamp)
            self.writing_baseline_pending = False
        else:
            self.writing_baseline = {}
            self.writing_baseline_pending = True
        self.save()

    def markdown(
        self,
        key: Optional[str] = None,
        app_name: str = "黄拉丁工具箱",
        *,
        include_messages: bool = True,
        include_tool_names: bool = True,
    ) -> str:
        report = self.report(key)
        if report is None:
            return ""
        wid = str(report.get("id") or key or "")
        lines: List[str] = []
        lines.append(f"# {app_name} · {report.get('year')} 年第 {report.get('week')} 周回顾")
        lines.append("")
        start_label = date.fromisoformat(str(report.get("start_date"))).strftime("%m 月 %d 日").lstrip("0")
        end_label = date.fromisoformat(str(report.get("end_date"))).strftime("%m 月 %d 日").lstrip("0")
        lines.append(f"**{start_label}—{end_label}**")
        lines.append("")
        from_previous = str(report.get("from_previous_message") or "").strip()
        if include_messages and from_previous:
            lines.append(f"> 上周你写道：{from_previous}")
            lines.append("")
            response = self.response_for_week(wid) or {}
            response_text = str(response.get("text") or "").strip()
            response_name = response_label(response.get("status"))
            if response_name or response_text:
                lines.append("**这一周，我回应：**" + response_name)
                lines.append("")
                if response_text:
                    lines.append(response_text)
                    lines.append("")
        lines.append(f"## 本周一句话")
        lines.append("")
        lines.append(public_headline(report, include_tool_names=include_tool_names))
        lines.append("")
        tools = report.get("tools") or {}
        lines.append("## 工具使用")
        lines.append("")
        lines.append(
            f"- 启动 {int(tools.get('launches', 0))} 次 · 使用 {int(tools.get('tools_used', 0))} 个工具 · "
            f"运行时长 {format_duration(float(tools.get('seconds', 0.0)))}"
        )
        if include_tool_names:
            for item in tools.get("top") or []:
                category = f"（{item.get('category')}）" if item.get("category") else ""
                lines.append(
                    f"- {item.get('name', '已删除的工具')}{category}：启动 {int(item.get('launches', 0))} 次，"
                    f"运行 {format_duration(float(item.get('seconds', 0.0)))}"
                )
        elif tools.get("top"):
            lines.append("- 已按导出设置隐藏具体工具名和分类。")
        if not tools.get("top") and include_tool_names:
            lines.append("- 这一周没有工具运行记录。")
        lines.append("")
        writing = report.get("writing") or {}
        lines.append("## Word 写作")
        lines.append("")
        lines.append(
            f"- 新增 {int(writing.get('words', 0)):,} 字 · 写作时长 {format_duration(float(writing.get('seconds', 0.0)))} · "
            f"有写作的天数 {int(writing.get('active_days', 0))} 天"
        )
        if not writing.get("words") and not writing.get("seconds"):
            lines.append("- 这一周没有工具箱内的 Word 写作记录。")
        lines.append("")
        agent = report.get("agent") or {}
        lines.append("## Agent 活动")
        lines.append("")
        lines.append(
            f"- 会话 {int(agent.get('sessions', 0))} 个 · 完成任务 {int(agent.get('completed', 0))} 项 · "
            f"忙碌时长 {format_duration(float(agent.get('busy_seconds', 0.0)))}"
        )
        if include_tool_names:
            for provider, count in agent.get("providers") or []:
                lines.append(f"- 来源 {provider}：{int(count)} 个会话")
        elif agent.get("providers"):
            lines.append("- 已按导出设置隐藏具体来源名称。")
        if not agent.get("sessions") and not agent.get("busy_seconds"):
            lines.append("- 这一周没有观察到 Agent 活动。")
        lines.append("")
        lines.append("## 一周节律")
        lines.append("")
        lines.append("| 日期 | 工具 | 写作 | Agent |")
        lines.append("| --- | --- | --- | --- |")
        for row in report.get("rhythm") or []:
            day_text = date.fromisoformat(str(row.get("date"))).strftime("%m-%d")
            tool_text = f"{int(row.get('launches', 0))} 次" if row.get("tools") else "—"
            write_text = f"{int(row.get('words', 0)):,} 字" if row.get("writing") else "—"
            agent_text = f"{int(row.get('completed', 0))} 项完成" if row.get("completed") else ("有会话" if row.get("agent") else "—")
            lines.append(
                f"| {row.get('weekday', '')} {day_text} | {tool_text} | {write_text} | {agent_text} |"
            )
        lines.append("")
        lines.append("## 和上周相比")
        lines.append("")
        comparisons = report.get("comparisons") or []
        if comparisons:
            for item in comparisons:
                lines.append(f"- {item.get('label', '')}：{item.get('summary', '')}")
        else:
            lines.append("- 暂无可靠对比（需要两个完整周，且基数不过小）。")
        lines.append("")
        if include_messages:
            lines.append("## 给下周留一句话")
            lines.append("")
            # 页尾照应「给下周留一句话」输入区：查看 W52 时写的话属于 W53。
            own = self.messages.get(shift_week(wid), "").strip()
            lines.append(own if own else "（这周没有留言。）")
            lines.append("")
        lines.append("---")
        lines.append("")
        note = str(report.get("coverage_note") or "").strip()
        lines.append("统计口径：自然周（周一 00:00 至下周一 00:00，本地时间）；只记录工具箱内可观察的活动。")
        if note:
            lines.append(note)
        generated = str(report.get("updated_at") or report.get("created_at") or "")
        if generated:
            try:
                lines.append(f"快照更新于 {datetime.fromisoformat(generated).strftime('%Y-%m-%d %H:%M')}")
            except ValueError:
                pass
        lines.append("")
        return "\n".join(lines)


def merge_weekly_payload(local: Mapping[str, Any], incoming: Mapping[str, Any]) -> Dict[str, Any]:
    """合并来自备份的周报数据：保留本机，只补本机缺失的快照与留言。"""
    if not isinstance(local, Mapping) or local.get("version") != WEEKLY_VERSION:
        raise ValueError("本机周报文件版本或结构异常")
    if not isinstance(incoming, Mapping) or incoming.get("version") != WEEKLY_VERSION:
        raise ValueError("备份中的周报版本不受支持")
    for field in ("days", "reports", "messages"):
        for payload in (local, incoming):
            if field in payload and payload[field] is not None and not isinstance(payload[field], Mapping):
                raise ValueError("周报备份结构异常")
    for payload in (local, incoming):
        value = payload.get("responses")
        if value is not None and not isinstance(value, Mapping):
            raise ValueError("周报备份结构异常")

    def mapping(payload: Mapping[str, Any], field: str) -> Mapping[str, Any]:
        value = payload.get(field)
        return value if isinstance(value, Mapping) else {}

    def valid_day(value: Any) -> Optional[str]:
        try:
            return date.fromisoformat(str(value)).isoformat()
        except (ValueError, TypeError):
            return None

    result_days: Dict[str, Dict[str, Any]] = {}
    for day, raw in mapping(local, "days").items():
        name = valid_day(day)
        if name is not None and isinstance(raw, Mapping):
            result_days[name] = _clean_day(raw)
    result_reports: Dict[str, Dict[str, Any]] = {}
    for key, value in mapping(local, "reports").items():
        if _valid_report(str(key), value):
            result_reports[str(key)] = copy.deepcopy(value)
    result_messages: Dict[str, str] = {}
    for key, value in mapping(local, "messages").items():
        try:
            week_bounds(str(key))
        except ValueError:
            continue
        if isinstance(value, str):
            text = value.strip()[:MAX_MESSAGE_CHARS]
            if text:
                result_messages[str(key)] = text
    result_responses: Dict[str, Dict[str, str]] = {}

    def add_response(source: Mapping[str, Any], only_missing: bool) -> None:
        for key, value in mapping(source, "responses").items():
            try:
                week_bounds(str(key))
            except ValueError:
                continue
            if only_missing and str(key) in result_responses:
                continue
            if not isinstance(value, Mapping):
                continue
            status = value.get("status", "")
            text_value = value.get("text", "")
            if not isinstance(status, str) or status not in ("", *RESPONSE_LABELS):
                continue
            if not isinstance(text_value, str):
                continue
            text = text_value.strip()[:MAX_RESPONSE_CHARS]
            if status or text:
                result_responses[str(key)] = {"status": status, "text": text}

    add_response(local, False)
    add_response(incoming, True)

    since_values: List[str] = []
    for payload in (local, incoming):
        raw_since = payload.get("tracking_since")
        if isinstance(raw_since, str):
            try:
                since_values.append(date.fromisoformat(raw_since).isoformat())
            except ValueError:
                pass
    tracking_since = min(since_values) if since_values else ""

    cutoffs = [
        float(value)
        for payload in (local, incoming)
        if _finite_number(value := payload.get("capture_after"))
    ]
    # capture_after 是“从何时开始计入”的边界，不是最后处理到某个事件的水位。
    # 另一台设备可能已经记下原始事件，却还没来得及写入周账本；合并时若取
    # max，本机更晚的清除/重启边界会永久跳过这些事件。取 min 让下一次
    # capture_* 用合并后的原始记录重放并补齐；日汇总只取 max，不会重复相加。
    capture_after = min(cutoffs) if cutoffs else 0.0

    baseline: Dict[str, Dict[str, Any]] = {}
    for payload in (incoming, local):
        for day, values in mapping(payload, "writing_baseline").items():
            name = valid_day(day)
            if name is None or not isinstance(values, Mapping):
                continue
            words = values.get("words", 0)
            seconds = values.get("seconds", 0.0)
            if _finite_number(words) and _finite_number(seconds):
                baseline[name] = {"words": _safe_int(words), "seconds": _safe_float(seconds)}
    pending = local.get("writing_baseline_pending") is True or incoming.get("writing_baseline_pending") is True

    for day, raw in mapping(incoming, "days").items():
        key = valid_day(day)
        if key is None or not isinstance(raw, Mapping):
            continue
        if key not in result_days:
            result_days[key] = _clean_day(raw)
            continue
        local_day = _clean_day(result_days[key])
        other_day = _clean_day(raw)
        _max_into(local_day, "writing", other_day["writing"])
        for tool_id, item in other_day["tools"].items():
            bucket = local_day["tools"].setdefault(
                tool_id,
                {"name": item["name"], "category": item["category"], "launches": 0, "seconds": 0.0},
            )
            _max_into(bucket, "launches", item["launches"])
            _max_into(bucket, "seconds", item["seconds"])
        for field in ("sessions", "completed", "busy_seconds"):
            _max_into(local_day["agent"], field, other_day["agent"][field])
        _max_into(local_day["agent"], "providers", other_day["agent"]["providers"])
        result_days[key] = local_day

    for key, value in mapping(incoming, "reports").items():
        name = str(key)
        if name not in result_reports and _valid_report(name, value):
            result_reports[name] = copy.deepcopy(value)
    for key, value in mapping(incoming, "messages").items():
        name = str(key)
        try:
            week_bounds(name)
        except ValueError:
            continue
        if name not in result_messages and isinstance(value, str):
            text = value.strip()[:MAX_MESSAGE_CHARS]
            if text:
                result_messages[name] = text
    result: Dict[str, Any] = {
        "version": WEEKLY_VERSION,
        "tracking_since": tracking_since,
        "capture_after": capture_after,
        "writing_baseline": baseline,
        "writing_baseline_pending": pending,
        "days": result_days,
        "reports": result_reports,
        "messages": result_messages,
        "responses": result_responses,
    }
    return result
