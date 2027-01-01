"""屏幕小精灵的成长账本。

小精灵不挑写作文件夹：它只吃工具箱里已经导入的 Word 类文件。每份文件
第一次被看到时只记基线和原文大小，之后**只把新增的字数**算成养料——
删掉再写回来不会重复加分，删掉也不会倒扣已有的成长。另有一小份时长
养料：从工具箱打开 Word 文件后的一小段时间里，小精灵跟着多积累一点。

数据只写用户数据目录下的 sprite.json，不联网、不上传。
"""

from __future__ import annotations

import itertools
import os
import re
import time
import zipfile
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional
from xml.etree import ElementTree

from .sprite_rules import (
    ACCESSORIES,
    ACCESSORY_BY_ID,
    ACHIEVEMENTS,
    DAILY_INTERACTION_BOND_CAP,
    DAILY_TASK_MOOD,
    DAILY_TASK_XP,
    DEFAULT_DAILY_GOAL,
    DEFAULT_MOOD,
    GOAL_BOND_REWARD,
    INTERACTION_COOLDOWNS,
    INTERACTION_LABELS,
    INTERACTION_MOOD,
    INTERACTION_POINTS,
    daily_goal_value,
)
from .sprite_journal import (
    daily_entry,
    daily_event_for_day,
    daily_task_for_day,
    interaction_line,
    weekly_letter,
)
from .storage import atomic_write_json, quarantine, read_json_object

SPRITE_FILE = "sprite.json"
SPRITE_VERSION = 3


class SpriteStorageError(RuntimeError):
    """成长账本无法安全读取时抛出：此时绝不能拿默认进度覆盖原文件。"""


def sprite_recovery_marker(path: str | Path) -> Path:
    """损坏账本旁的小标记：应用重启后仍保持只读，直到有效账本被恢复。"""
    target = Path(path)
    return target.with_name(target.name + ".recovery-needed")


# 只统计能稳定提取纯文本的格式：.doc/.wps 是旧二进制格式，缺解析库时
# 宁可跳过也不编一个假字数。
WORD_SUFFIXES = (".docx", ".docm", ".dotx", ".odt", ".txt", ".md")
LEGACY_WORD_SUFFIXES = (".doc", ".wps", ".rtf")
MAX_DOC_BYTES = 20 * 1024 * 1024
MAX_FILES = 5000
HISTORY_DAYS = 60
ACTIVITY_WINDOW_SECONDS = 10 * 60
DAILY_MINUTES_CAP = 240
WORDS_PER_MINUTE_XP = 15
SPRITE_DAILY_XP_HISTORY_DAYS = 60
MAX_MEMORIES = 50
MAX_PENDING_EVENTS = 40
FOCUS_OPTIONS = (25, 45, 60)
FOCUS_BOND_REWARD = 10
FOCUS_FRUIT_XP = 55
MAX_FOCUS_SESSIONS = 60
MAX_DIARY_DAYS = 120
MAX_DIARY_LETTERS = 26
MAX_DIARY_REPLIES = 40

# 六个阶段。经验 = 有效新增字数 + 活跃分钟 × 15。
STAGES = (
    {"level": 1, "name": "数码蛋", "xp": 0},
    {"level": 2, "name": "幼年期", "xp": 800},
    {"level": 3, "name": "成长期", "xp": 4000},
    {"level": 4, "name": "成熟期", "xp": 12000},
    {"level": 5, "name": "完全体", "xp": 30000},
    {"level": 6, "name": "究极体", "xp": 80000},
)

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_WORD_RE = re.compile(r"[A-Za-z0-9]+")
_WS_RE = re.compile(r"\s+")
_EVENT_SEQUENCE = itertools.count(1)


def count_effective_words(text: str) -> int:
    """中文按字、英文和数字按词；标点与空白不算。"""
    if not text:
        return 0
    return len(_CJK_RE.findall(text)) + len(_WORD_RE.findall(text))


def _clean_xml_text(raw: str) -> str:
    return _WS_RE.sub(" ", raw or "").strip()


def read_document_words(path: str | Path) -> Optional[int]:
    """读一份 Word/TXT/MD 的有效字数；读不了或格式不支持返回 None。"""
    target = Path(path)
    try:
        if not target.is_file() or target.suffix.lower() not in WORD_SUFFIXES:
            return None
        if target.stat().st_size > MAX_DOC_BYTES:
            return None
        suffix = target.suffix.lower()
        if suffix in (".txt", ".md"):
            raw = target.read_bytes()
            for encoding in ("utf-8-sig", "utf-16", "gb18030"):
                try:
                    text = raw.decode(encoding)
                    break
                except UnicodeError:
                    continue
            else:
                text = raw.decode("utf-8", errors="ignore")
            return count_effective_words(text)
        if suffix == ".odt":
            with zipfile.ZipFile(target) as archive:
                info = archive.getinfo("content.xml")
                if info.file_size > MAX_DOC_BYTES:
                    return None
                xml = archive.read(info)
            root = ElementTree.fromstring(xml)
            return count_effective_words(" ".join(root.itertext()))
        # docx / docm / dotx: 只读主文档，避免把样式表里的占位字也数进去。
        with zipfile.ZipFile(target) as archive:
            info = archive.getinfo("word/document.xml")
            if info.file_size > MAX_DOC_BYTES:
                return None
            xml = archive.read(info)
        root = ElementTree.fromstring(xml)
        texts = []
        for node in root.iter():
            if node.tag.endswith("}t") or node.tag == "t":
                if node.text:
                    texts.append(node.text)
        return count_effective_words(" ".join(texts))
    except (OSError, zipfile.BadZipFile, KeyError, ElementTree.ParseError, ValueError):
        return None


def stage_for_xp(total_xp: int) -> Dict[str, Any]:
    """返回当前阶段、下一阶段与进度。"""
    xp = max(0, int(total_xp))
    index = 0
    for i, stage in enumerate(STAGES):
        if xp >= stage["xp"]:
            index = i
        else:
            break
    stage = STAGES[index]
    next_stage = STAGES[index + 1] if index + 1 < len(STAGES) else None
    floor = stage["xp"]
    ceiling = next_stage["xp"] if next_stage is not None else None
    progress = 1.0 if ceiling is None else max(0.0, min(1.0, (xp - floor) / max(1, ceiling - floor)))
    return {
        "level": stage["level"],
        "stage_name": stage["name"],
        "stage_floor": floor,
        "stage_next": ceiling,
        "stage_next_name": next_stage["name"] if next_stage is not None else "",
        "progress": progress,
        "is_max": next_stage is None,
    }


def _stage_quarter(stage: Dict[str, Any]) -> int:
    if stage.get("is_max"):
        return 3
    return min(3, max(0, int(float(stage.get("progress", 0.0)) * 4)))


def _day_key(now: float) -> str:
    return datetime.fromtimestamp(now).astimezone().strftime("%Y-%m-%d")


def _iso(now: float) -> str:
    return datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds")


def sprite_file_for_data_dir(data_dir: str | Path) -> Path:
    return Path(data_dir) / SPRITE_FILE


@contextmanager
def _file_lock(path: Path) -> Iterator[None]:
    """同一进程的多个 sprite.json 读写也串行化，避免互相覆盖。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_suffix(path.suffix + ".lock")
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR)
    try:
        if os.name == "nt":
            import msvcrt

            if os.fstat(fd).st_size == 0:
                os.write(fd, b"0")
            deadline = time.monotonic() + 10.0
            while True:
                try:
                    os.lseek(fd, 0, 0)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("sprite state is busy")
                    time.sleep(0.03)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                import msvcrt

                try:
                    os.lseek(fd, 0, 0)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _empty_today(key: str) -> Dict[str, Any]:
    return {
        "date": key,
        "word_gain": 0,
        "active_seconds": 0.0,
        "xp": 0,
        "interactions": 0,
        "interaction_points": 0,
        "bond_gain": 0,
        "goal_done": False,
        "feed_used": False,
        "first_word_at": "",
        "last_word_at": "",
        "last_interactions": {},
        "opened_docs": [],
        "written_docs": [],
        "daily_task_done": False,
    }


def _normalize_focus(raw: Any, now: float) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    try:
        started = float(raw.get("started_at", 0) or 0)
        planned = int(raw.get("planned_minutes", 25) or 0)
    except (TypeError, ValueError):
        return None
    if started <= 0 or planned <= 0:
        return None
    try:
        paused_at = float(raw.get("paused_at", 0) or 0)
        paused_total = max(0.0, float(raw.get("paused_total", 0) or 0))
    except (TypeError, ValueError):
        paused_at = 0.0
        paused_total = 0.0
    paused = bool(raw.get("paused", False))
    if paused and paused_at <= 0:
        paused_at = float(now)
    return {
        "id": str(raw.get("id") or f"focus-{int(started * 1000)}"),
        "started_at": started,
        "planned_minutes": max(5, min(180, planned)),
        "paused": paused,
        "paused_at": paused_at if paused else 0.0,
        "paused_total": paused_total,
    }


def _normalize_focus_sessions(raw: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    sessions: List[Dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            started = float(item.get("started_at", 0) or 0)
            ended = float(item.get("ended_at", 0) or 0)
            planned = int(item.get("planned_minutes", 25) or 25)
            seconds = max(0.0, float(item.get("actual_seconds", 0) or 0))
        except (TypeError, ValueError):
            continue
        if started <= 0:
            continue
        sessions.append({
            "id": str(item.get("id") or f"focus-{int(started * 1000)}"),
            "started_at": started,
            "ended_at": ended,
            "planned_minutes": max(1, planned),
            "actual_seconds": seconds,
            "completed": bool(item.get("completed", False)),
            "date": str(item.get("date") or _day_key(started)),
            "xp_gain": max(0, int(item.get("xp_gain", 0) or 0)),
            "bond_gain": max(0, int(item.get("bond_gain", 0) or 0)),
            "fruit_gain": max(0, int(item.get("fruit_gain", 0) or 0)),
            "task_accrual": bool(item.get("task_accrual", False)),
        })
    return sessions[-MAX_FOCUS_SESSIONS:]


def _normalize_diary(raw: Any) -> Dict[str, Any]:
    result: Dict[str, Any] = {"days": {}, "letters": {}, "user_notes": {}, "replies": []}
    if not isinstance(raw, dict):
        return result
    days = raw.get("days")
    if isinstance(days, dict):
        for key, value in sorted(days.items()):
            if isinstance(value, dict):
                result["days"][str(key)] = value
        result["days"] = dict(list(result["days"].items())[-MAX_DIARY_DAYS:])
    letters = raw.get("letters")
    if isinstance(letters, dict):
        for key, value in sorted(letters.items()):
            if isinstance(value, dict):
                result["letters"][str(key)] = value
        result["letters"] = dict(list(result["letters"].items())[-MAX_DIARY_LETTERS:])
    notes = raw.get("user_notes")
    if isinstance(notes, dict):
        for key, value in sorted(notes.items()):
            if not isinstance(value, dict):
                continue
            text = str(value.get("text") or "").strip()
            if not text:
                continue
            result["user_notes"][str(key)] = {
                "date": str(value.get("date") or key),
                "text": text[:120],
                "at": str(value.get("at") or ""),
            }
        result["user_notes"] = dict(list(result["user_notes"].items())[-MAX_DIARY_DAYS:])
    replies = raw.get("replies")
    if isinstance(replies, list):
        cleaned = []
        for item in replies:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            cleaned.append({
                "letter_key": str(item.get("letter_key") or ""),
                "text": text[:160],
                "date": str(item.get("date") or ""),
                "at": str(item.get("at") or ""),
                "replied_in": str(item.get("replied_in") or ""),
            })
        result["replies"] = cleaned[-MAX_DIARY_REPLIES:]
    return result


def _default_state(now: Optional[float] = None) -> Dict[str, Any]:
    now = float(now if now is not None else time.time())
    return {
        "version": SPRITE_VERSION,
        "total_xp": 0,
        "word_xp": 0,
        "time_xp": 0,
        "files": {},
        "active": [],
        "today": _empty_today(_day_key(now)),
        "history": [],
        "last_tick": 0.0,
        "last_scan": "",
        "stage_tick_level": 1,
        "stage_tick_quarter": 0,
        "bond": 0,
        "mood": int(DEFAULT_MOOD),
        "napping": False,
        "achievements": {},
        "memories": [],
        "pending_events": [],
        "equipped": "",
        "focus": None,
        "focus_sessions": [],
        "diary": {"days": {}, "letters": {}, "user_notes": {}, "replies": []},
        "daily_goal": DEFAULT_DAILY_GOAL,
        "counters": {},
        "moments": {},
        "medal_facts": {},
        "achievement_baseline": {},
        "recent_medals": [],
    }


def _normalize_today(raw: Any, now: float) -> Dict[str, Any]:
    base = _empty_today(_day_key(now))
    if not isinstance(raw, dict):
        return base
    base["date"] = str(raw.get("date") or base["date"])
    try:
        base["word_gain"] = max(0, int(raw.get("word_gain", 0) or 0))
    except (TypeError, ValueError):
        pass
    try:
        base["active_seconds"] = max(0.0, float(raw.get("active_seconds", 0) or 0))
    except (TypeError, ValueError):
        pass
    try:
        base["xp"] = max(0, int(raw.get("xp", 0) or 0))
    except (TypeError, ValueError):
        pass
    try:
        base["interactions"] = max(0, int(raw.get("interactions", 0) or 0))
    except (TypeError, ValueError):
        pass
    try:
        base["interaction_points"] = max(0, int(raw.get("interaction_points", 0) or 0))
    except (TypeError, ValueError):
        pass
    try:
        base["bond_gain"] = max(0, int(raw.get("bond_gain", 0) or 0))
    except (TypeError, ValueError):
        pass
    base["goal_done"] = bool(raw.get("goal_done", False))
    base["feed_used"] = bool(raw.get("feed_used", False))
    base["first_word_at"] = str(raw.get("first_word_at") or "")
    base["last_word_at"] = str(raw.get("last_word_at") or "")
    base["daily_task_done"] = bool(raw.get("daily_task_done", False))
    last_map = raw.get("last_interactions")
    if isinstance(last_map, dict):
        cleaned: Dict[str, float] = {}
        for action, value in last_map.items():
            try:
                stamp = float(value or 0)
            except (TypeError, ValueError):
                continue
            if stamp > 0:
                cleaned[str(action)] = stamp
        base["last_interactions"] = cleaned
    events = raw.get("events")
    if isinstance(events, dict):
        base["events"] = {
            str(k): str(v) for k, v in events.items() if isinstance(v, (str, int)) and str(k) and len(str(k)) <= 24
        }
    for key in ("daily_task_rewarded", "daily_task_skipped", "task_done_at"):
        if key in raw:
            base[key] = bool(raw.get(key, False))
    try:
        goal = daily_goal_value(raw.get("daily_goal", DEFAULT_DAILY_GOAL))
        if goal:
            base["daily_goal"] = goal
    except Exception:
        pass
    opened = raw.get("opened_docs")
    if isinstance(opened, list):
        docs = []
        for item in opened:
            if not isinstance(item, dict):
                continue
            path = str(item.get("path") or "").strip()
            if not path:
                continue
            docs.append({
                "path": path,
                "name": str(item.get("name") or Path(path).name),
                "at": str(item.get("at") or ""),
            })
        base["opened_docs"] = docs[-20:]
    written = raw.get("written_docs")
    if isinstance(written, list):
        paths: List[str] = []
        for item in written:
            path = str(item or "").strip()
            if path and path not in paths:
                paths.append(path)
        base["written_docs"] = paths[-50:]
    return base


def _normalize_state(payload: Dict[str, Any], now: float) -> Dict[str, Any]:
    data = _default_state(now)
    try:
        version = int(payload.get("version", 1) or 1)
    except (TypeError, ValueError):
        version = 1
    data["version"] = SPRITE_VERSION if version >= SPRITE_VERSION else 1
    if isinstance(payload.get("files"), dict):
        data["files"] = payload["files"]
    if isinstance(payload.get("active"), list):
        data["active"] = [str(item) for item in payload["active"]][:MAX_FILES]
    for key in ("total_xp", "word_xp", "time_xp"):
        try:
            data[key] = max(0, int(payload.get(key, 0) or 0))
        except (TypeError, ValueError):
            data[key] = 0
    data["today"] = _normalize_today(payload.get("today"), now)
    # 旧账本没有日目标字段；默认 300 不应影响历史测试。保存用户实际设过的目标，避免次日回退。
    if "daily_goal" in payload:
        try:
            goal = daily_goal_value(payload.get("daily_goal"))
            if goal:
                data["daily_goal"] = goal
                data["today"]["daily_goal"] = goal
        except Exception:
            pass
    for name in ("counters", "moments", "medal_facts", "achievement_baseline"):
        raw_map = payload.get(name)
        if isinstance(raw_map, dict):
            data[name] = dict(raw_map)
    if isinstance(payload.get("recent_medals"), list):
        data["recent_medals"] = [item for item in payload["recent_medals"] if isinstance(item, dict)][-30:]
    history = payload.get("history")
    if isinstance(history, list):
        data["history"] = [item for item in history if isinstance(item, dict)][-HISTORY_DAYS:]
    try:
        data["last_tick"] = max(0.0, float(payload.get("last_tick", 0) or 0))
    except (TypeError, ValueError):
        data["last_tick"] = 0.0
    data["last_scan"] = str(payload.get("last_scan") or "")
    try:
        data["stage_tick_level"] = max(1, min(len(STAGES), int(payload.get("stage_tick_level", 1) or 1)))
    except (TypeError, ValueError):
        data["stage_tick_level"] = 1
    try:
        data["stage_tick_quarter"] = max(0, min(3, int(payload.get("stage_tick_quarter", 0) or 0)))
    except (TypeError, ValueError):
        data["stage_tick_quarter"] = 0
    try:
        data["bond"] = max(0, min(500, int(payload.get("bond", 0) or 0)))
    except (TypeError, ValueError):
        data["bond"] = 0
    try:
        data["mood"] = max(0, min(100, int(round(float(payload.get("mood", DEFAULT_MOOD) or 0)))))
    except (TypeError, ValueError):
        data["mood"] = int(DEFAULT_MOOD)
    data["napping"] = bool(payload.get("napping", False))
    achievements = payload.get("achievements")
    if isinstance(achievements, dict):
        data["achievements"] = {
            str(k): str(v) for k, v in achievements.items() if str(k) in {item["id"] for item in ACHIEVEMENTS}
        }
    memories = payload.get("memories")
    if isinstance(memories, list):
        data["memories"] = [item for item in memories if isinstance(item, dict)][-MAX_MEMORIES:]
    events = payload.get("pending_events")
    if isinstance(events, list):
        data["pending_events"] = [item for item in events if isinstance(item, dict)][-MAX_PENDING_EVENTS:]
    equipped = str(payload.get("equipped") or "")
    data["equipped"] = equipped if equipped in ACCESSORY_BY_ID else ""
    data["focus"] = _normalize_focus(payload.get("focus"), now)
    data["focus_sessions"] = _normalize_focus_sessions(payload.get("focus_sessions"))
    # 旧账本有已结束的专注，却没有每日任务入账标记。升级时保留这些会话，
    # 但不从升级前的历史追认今天的小任务；新结束的会话显式参与累计。
    if version >= SPRITE_VERSION:
        data["daily_task_floor"] = max(0.0, float(payload.get("daily_task_floor", 0) or 0))
    else:
        data["daily_task_floor"] = float(now)
    data["diary"] = _normalize_diary(payload.get("diary"))
    return data


def _as_tool_fields(tool: Any) -> Dict[str, Any]:
    if isinstance(tool, dict):
        return tool
    return {
        "id": getattr(tool, "id", ""),
        "name": getattr(tool, "name", ""),
        "path": getattr(tool, "path", ""),
    }


def _normalize_path(value: str) -> str:
    try:
        return str(Path(value).resolve()).casefold()
    except OSError:
        return str(value).casefold()


def _append_memory(data: Dict[str, Any], kind: str, title: str, detail: str, now: float) -> None:
    data["memories"].append({
        "kind": kind,
        "title": title,
        "detail": detail,
        "date": _iso(now),
    })
    data["memories"] = data["memories"][-MAX_MEMORIES:]


def _append_event(data: Dict[str, Any], event: Dict[str, Any]) -> None:
    event = dict(event)
    event.setdefault("id", f"{event.get('kind', 'event')}-{int(time.time() * 1000)}-{next(_EVENT_SEQUENCE)}")
    data["pending_events"].append(event)
    data["pending_events"] = data["pending_events"][-MAX_PENDING_EVENTS:]


def _roll_day(data: Dict[str, Any], now: float) -> bool:
    key = _day_key(now)
    today = data["today"]
    if today.get("date") == key:
        return False
    old_date = str(today.get("date") or "")
    has_activity = (
        today.get("xp")
        or today.get("word_gain")
        or today.get("active_seconds")
        or today.get("interactions")
        or today.get("goal_done")
    )
    if old_date and has_activity:
        focus_seconds = sum(
            float(item.get("actual_seconds", 0) or 0)
            for item in (data.get("focus_sessions") or [])
            if isinstance(item, dict) and str(item.get("date") or "") == old_date
        )
        data["history"].append({
            "date": old_date,
            "xp": int(today.get("xp", 0) or 0),
            "words": int(today.get("word_gain", 0) or 0),
            "minutes": round(float(today.get("active_seconds", 0) or 0) / 60.0, 1),
            "interactions": int(today.get("interactions", 0) or 0),
            "bond_gain": int(today.get("bond_gain", 0) or 0),
            "goal_done": bool(today.get("goal_done", False)),
            "focus_minutes": int(focus_seconds // 60),
            "first_word_at": str(today.get("first_word_at") or ""),
            "last_word_at": str(today.get("last_word_at") or ""),
            "daily_task_done": bool(today.get("daily_task_done", False)),
            "daily_goal": int(today.get("daily_goal", data.get("daily_goal", DEFAULT_DAILY_GOAL)) or DEFAULT_DAILY_GOAL),
            "events": dict(today.get("events") or {}),
            "written_docs": list(today.get("written_docs") or [])[-50:],
            "opened_docs": list(today.get("opened_docs") or [])[-20:],
        })
        data["history"] = data["history"][-HISTORY_DAYS:]
    data["today"] = _empty_today(key)
    goal = data.get("daily_goal")
    try:
        goal = daily_goal_value(goal)
        if goal:
            data["today"]["daily_goal"] = goal
    except Exception:
        pass
    return True


def _migrate_silently(data: Dict[str, Any], now: float) -> bool:
    """从 v1 升级：补齐默契/阶段刻度等字段，不补发成就事件。"""
    migrated = int(data.get("version", 1) or 1) < SPRITE_VERSION
    data["version"] = SPRITE_VERSION
    if migrated:
        stage = stage_for_xp(data["total_xp"])
        data["stage_tick_level"] = int(stage["level"])
        data["stage_tick_quarter"] = _stage_quarter(stage)
        _seed_legacy_achievements(data, _streak_for(data, now), now)
    return migrated


def _seed_legacy_achievements(data: Dict[str, Any], streak: Dict[str, Any], now: float) -> None:
    """升级前的账本只补四枚旧成就；新花样从今天记录之后才诞生。"""
    from .sprite_rules import _LEGACY_ACHIEVEMENT_IDS
    files = data.get("files") or {}
    best = max((int(row.get("gain_words", 0) or 0) for row in files.values() if isinstance(row, dict)), default=0)
    values = {
        "first_word": int(data.get("word_xp", 0) or 0), "thousand_words": int(data.get("word_xp", 0) or 0),
        "ten_thousand_words": int(data.get("word_xp", 0) or 0), "one_book": best,
    }
    for old, new in _LEGACY_ACHIEVEMENT_IDS.items():
        if values[old] >= (10000 if old == "ten_thousand_words" else 1000 if old in ("thousand_words", "one_book") else 1):
            data["achievements"].setdefault(new, _iso(now))


def _streak_for(data: Dict[str, Any], now: float) -> Dict[str, Any]:
    from .sprite_rules import compute_streak

    return compute_streak(data.get("history") or [], int((data.get("today") or {}).get("word_gain", 0) or 0), now)


def _satisfied_achievements(data: Dict[str, Any], streak: Dict[str, Any]) -> List[Dict[str, Any]]:
    from .sprite_rules import satisfied_achievements

    now = time.time()
    return satisfied_achievements(data, streak, _medal_metrics(data, now, data.get("daily_goal", DEFAULT_DAILY_GOAL)))


def _apply_stage_progress(data: Dict[str, Any], previous_total: int, now: float) -> None:
    """根据新旧总经验补记成长刻度与进化事件。"""
    old_stage = stage_for_xp(previous_total)
    new_stage = stage_for_xp(data["total_xp"])
    old_level = int(old_stage["level"])
    new_level = int(new_stage["level"])
    if new_level > old_level:
        _append_event(data, {
            "kind": "evolve",
            "at": float(now),
            "from_level": old_level,
            "to_level": new_level,
            "from_name": old_stage["stage_name"],
            "to_name": new_stage["stage_name"],
        })
        _append_memory(
            data,
            "evolve",
            "进化了！",
            f"{old_stage['stage_name']} → {new_stage['stage_name']}",
            now,
        )
        data["stage_tick_level"] = new_level
        data["stage_tick_quarter"] = _stage_quarter(new_stage)
        return
    if new_stage.get("is_max"):
        data["stage_tick_level"] = new_level
        data["stage_tick_quarter"] = 3
        return
    if new_level != old_level:
        data["stage_tick_level"] = new_level
        data["stage_tick_quarter"] = 0
    use_level = int(data.get("stage_tick_level", new_level) or new_level)
    use_quarter = int(data.get("stage_tick_quarter", 0) or 0)
    if use_level != new_level:
        use_level = new_level
        use_quarter = 0
    target_quarter = _stage_quarter(new_stage)
    while use_quarter < target_quarter:
        use_quarter += 1
        _append_event(data, {
            "kind": "tick",
            "at": float(now),
            "level": new_level,
            "quarter": use_quarter,
            "stage_name": new_stage["stage_name"],
        })
        percent = {1: 25, 2: 50, 3: 75}.get(use_quarter, use_quarter * 25)
        _append_memory(
            data,
            "grow",
            f"{new_stage['stage_name']}的成长印记",
            f"完成了这一阶段 {percent}% 的成长",
            now,
        )
    data["stage_tick_level"] = new_level
    data["stage_tick_quarter"] = use_quarter


def _focus_elapsed(focus: Dict[str, Any], now: float) -> float:
    try:
        started = float(focus.get("started_at", 0) or 0)
        paused_total = max(0.0, float(focus.get("paused_total", 0) or 0))
        if focus.get("paused"):
            end = float(focus.get("paused_at", started) or started)
        else:
            end = float(now)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, end - started - paused_total)


def _focus_snapshot(data: Dict[str, Any], now: float) -> Dict[str, Any]:
    focus = data.get("focus") if isinstance(data.get("focus"), dict) else None
    today_key = _day_key(now)
    sessions = [
        item for item in (data.get("focus_sessions") or [])
        if isinstance(item, dict) and str(item.get("date") or "") == today_key
    ]
    today_seconds = sum(float(item.get("actual_seconds", 0) or 0) for item in sessions)
    if focus:
        planned = int(focus.get("planned_minutes", 25) or 25)
        elapsed = _focus_elapsed(focus, now)
        planned_seconds = max(1, planned * 60)
        remaining = max(0.0, planned_seconds - elapsed)
        info = {
            "active": True,
            "options": list(FOCUS_OPTIONS),
            "planned_minutes": planned,
            "started_at": float(focus.get("started_at", 0) or 0),
            "paused": bool(focus.get("paused", False)),
            "elapsed_seconds": round(elapsed, 1),
            "remaining_seconds": round(remaining, 1),
            "progress": max(0.0, min(1.0, elapsed / planned_seconds)),
        }
    else:
        info = {
            "active": False,
            "options": list(FOCUS_OPTIONS),
            "planned_minutes": 0,
            "started_at": 0.0,
            "paused": False,
            "elapsed_seconds": 0.0,
            "remaining_seconds": 0.0,
            "progress": 1.0,
        }
    all_sessions = [item for item in (data.get("focus_sessions") or []) if isinstance(item, dict)]
    info.update({
        "today_minutes": int(today_seconds // 60),
        "today_sessions": len(sessions),
        "today_completed": sum(1 for item in sessions if item.get("completed")),
        "today_fruit": sum(int(item.get("fruit_gain", 0) or 0) for item in sessions),
        "last_session": all_sessions[-1] if all_sessions else None,
        "generated_at": float(now),
    })
    return info


def _words_for_day(data: Dict[str, Any], day: str, now: float) -> int:
    if not day:
        return 0
    today = data.get("today") if isinstance(data.get("today"), dict) else {}
    if day == str(today.get("date") or _day_key(now)):
        return max(0, int(today.get("word_gain", 0) or 0))
    for item in data.get("history") or []:
        if isinstance(item, dict) and str(item.get("date") or "") == day:
            return max(0, int(item.get("words", 0) or 0))
    return 0


def _streak_days_for(data: Dict[str, Any], day: str, words: int, now: float) -> int:
    from .sprite_rules import compute_streak

    try:
        stamp = datetime.strptime(day, "%Y-%m-%d").replace(hour=12).timestamp()
    except (TypeError, ValueError):
        stamp = now
    history = [
        item for item in (data.get("history") or [])
        if isinstance(item, dict)
        and str(item.get("date") or "") <= day
        and str(item.get("date") or "") != day
    ]
    return int(compute_streak(history, words, stamp).get("current", 0) or 0)


def _achievement_titles_for_day(data: Dict[str, Any], day: str) -> List[str]:
    titles = []
    known = {str(item.get("id")): str(item.get("title") or "") for item in ACHIEVEMENTS}
    for aid, when in (data.get("achievements") or {}).items():
        if str(when or "")[:10] != day:
            continue
        title = known.get(str(aid))
        if title and title not in titles:
            titles.append(title)
    return titles


def _activity_for_day(data: Dict[str, Any], day: str, now: float) -> Dict[str, Any]:
    today = data.get("today") if isinstance(data.get("today"), dict) else {}
    today_key = str(today.get("date") or _day_key(now))
    words = minutes = xp = interactions = bond_gain = 0
    goal_done = False
    daily_task_done = False
    first_word_at = last_word_at = ""
    if day == today_key:
        words = max(0, int(today.get("word_gain", 0) or 0))
        minutes = int(float(today.get("active_seconds", 0) or 0) // 60)
        xp = max(0, int(today.get("xp", 0) or 0))
        interactions = max(0, int(today.get("interactions", 0) or 0))
        bond_gain = max(0, int(today.get("bond_gain", 0) or 0))
        goal_done = bool(today.get("goal_done", False))
        daily_task_done = bool(today.get("daily_task_done", False))
        first_word_at = str(today.get("first_word_at") or "")
        last_word_at = str(today.get("last_word_at") or "")
    else:
        for item in data.get("history") or []:
            if not isinstance(item, dict) or str(item.get("date") or "") != day:
                continue
            words = max(0, int(item.get("words", 0) or 0))
            minutes = max(0, int(round(float(item.get("minutes", 0) or 0))))
            xp = max(0, int(item.get("xp", 0) or 0))
            interactions = max(0, int(item.get("interactions", 0) or 0))
            bond_gain = max(0, int(item.get("bond_gain", 0) or 0))
            goal_done = bool(item.get("goal_done", False))
            daily_task_done = bool(item.get("daily_task_done", False))
            first_word_at = str(item.get("first_word_at") or "")
            last_word_at = str(item.get("last_word_at") or "")
            break
    sessions = [
        item for item in (data.get("focus_sessions") or [])
        if isinstance(item, dict) and str(item.get("date") or "") == day
    ]
    focus_seconds = sum(float(item.get("actual_seconds", 0) or 0) for item in sessions)
    focus_minutes = int(focus_seconds // 60)
    if focus_minutes == 0:
        for item in data.get("history") or []:
            if isinstance(item, dict) and str(item.get("date") or "") == day:
                focus_minutes = max(0, int(item.get("focus_minutes", 0) or 0))
                break
    memories = [
        item for item in (data.get("memories") or [])
        if isinstance(item, dict) and str(item.get("date", ""))[:10] == day
    ]
    achievements = _achievement_titles_for_day(data, day)
    try:
        previous_day = (datetime.strptime(day, "%Y-%m-%d").date() - timedelta(days=1)).isoformat()
    except (TypeError, ValueError):
        previous_day = ""
    previous_words = _words_for_day(data, previous_day, now) if previous_day else 0
    earlier_words = any(
        isinstance(item, dict)
        and str(item.get("date") or "") < previous_day
        and int(item.get("words", 0) or 0) > 0
        for item in (data.get("history") or [])
    )
    returned = bool(words > 0 and previous_words <= 0 and earlier_words)
    return {
        "words": words,
        "minutes": minutes,
        "xp": xp,
        "interactions": interactions,
        "bond_gain": bond_gain,
        "goal_done": goal_done,
        "daily_task_done": daily_task_done,
        "focus_minutes": focus_minutes,
        "focus_sessions": len(sessions),
        "memories": memories,
        "achievements": achievements,
        "streak_days": _streak_days_for(data, day, words, now),
        "previous_words": previous_words,
        "returned": returned,
        "first_word_at": first_word_at,
        "last_word_at": last_word_at,
    }


def _diary_entry_for_day(data: Dict[str, Any], day: str, now: float, stage_name: str) -> Dict[str, Any]:
    activity = _activity_for_day(data, day, now)
    note_text = ""
    try:
        previous_day = (datetime.strptime(day, "%Y-%m-%d").date() - timedelta(days=1)).isoformat()
        diary = data.get("diary") if isinstance(data.get("diary"), dict) else {}
        notes = diary.get("user_notes") if isinstance(diary.get("user_notes"), dict) else {}
        note_entry = notes.get(previous_day)
        if isinstance(note_entry, dict):
            note_text = str(note_entry.get("text") or "")
    except (TypeError, ValueError):
        note_text = ""
    event = daily_event_for_day(day, stage_name)
    task = daily_task_for_day(day, stage_name)
    return daily_entry(
        date_text=day,
        words=activity["words"],
        minutes=activity["minutes"],
        xp=activity["xp"],
        bond_gain=activity["bond_gain"],
        interactions=activity["interactions"],
        goal_done=activity["goal_done"],
        focus_minutes=activity["focus_minutes"],
        focus_sessions=activity["focus_sessions"],
        memories=activity["memories"][-3:],
        stage_name=stage_name,
        achievements=activity["achievements"],
        streak_days=activity["streak_days"],
        previous_words=activity["previous_words"],
        returned=activity["returned"],
        first_word_at=activity["first_word_at"],
        last_word_at=activity["last_word_at"],
        user_note=note_text,
        daily_event=event,
        daily_task=task,
        task_done=bool(activity.get("daily_task_done", False)),
    )


def _daily_task_satisfied(data: Dict[str, Any], task_key: str, now: float) -> bool:
    today = data.get("today") if isinstance(data.get("today"), dict) else {}
    day = str(today.get("date") or _day_key(now))
    if task_key == "words_200":
        return int(today.get("word_gain", 0) or 0) >= 200
    if task_key == "focus_25":
        seconds = 0.0
        after_upgrade = today.get("daily_task_floor", data.get("daily_task_floor", 0))
        for item in data.get("focus_sessions") or []:
            if not isinstance(item, dict):
                continue
            if str(item.get("date") or "") != day or not item.get("completed"):
                continue
            if item.get("task_accrual") is False or (
                item.get("ended_at", 0) < after_upgrade and not item.get("task_accrual")
            ):
                continue
            seconds += float(item.get("actual_seconds", 0) or 0)
        return seconds >= 25 * 60
    if task_key == "open_yesterday":
        try:
            yesterday = (datetime.strptime(day, "%Y-%m-%d").date() - timedelta(days=1)).isoformat()
        except (TypeError, ValueError):
            return False
        opened = {
            _normalize_path(str(item.get("path") or ""))
            for item in (today.get("opened_docs") or [])
            if isinstance(item, dict) and str(item.get("path") or "").strip()
        }
        if not opened:
            return False
        yesterday_docs: List[str] = []
        for item in data.get("history") or []:
            if not isinstance(item, dict) or str(item.get("date") or "") != yesterday:
                continue
            yesterday_docs = [str(path) for path in (item.get("written_docs") or []) if str(path).strip()]
            break
        if yesterday_docs:
            return bool(opened & {_normalize_path(path) for path in yesterday_docs})
        # 刚启用记录功能的第一天，没有昨天的文件清单；打开一份已经在工具箱里的旧文档即可。
        files = data.get("files") if isinstance(data.get("files"), dict) else {}
        return any(path in files for path in opened)
    return False


def _evaluate_daily_task_locked(data: Dict[str, Any], now: float) -> bool:
    today = data.get("today") if isinstance(data.get("today"), dict) else {}
    if not today or today.get("daily_task_done"):
        return False
    today_key = str(today.get("date") or _day_key(now))
    stage_name = str(stage_for_xp(int(data.get("total_xp", 0) or 0)).get("stage_name") or "")
    task = daily_task_for_day(today_key, stage_name)
    if not _daily_task_satisfied(data, str(task.get("key") or ""), now):
        return False
    today["daily_task_done"] = True
    old_total = int(data.get("total_xp", 0) or 0)
    data["total_xp"] = old_total + DAILY_TASK_XP
    today["xp"] = max(0, int(today.get("xp", 0) or 0)) + DAILY_TASK_XP
    data["mood"] = max(0, min(100, int(data.get("mood", DEFAULT_MOOD) or 0) + DAILY_TASK_MOOD))
    _apply_stage_progress(data, old_total, now)
    title = str(task.get("title") or "")
    _append_event(data, {
        "kind": "daily_task",
        "at": float(now),
        "task_key": str(task.get("key") or ""),
        "title": title,
        "xp": DAILY_TASK_XP,
    })
    _append_memory(data, "daily_task", f"完成每日小任务：{title}", f"「{title}」完成啦", now)
    return True


_MEDAL_CHECKPOINTS = (10, 50, 100, 200)


def _medal_metrics(data: Dict[str, Any], now: float, daily_goal: Any = DEFAULT_DAILY_GOAL) -> Dict[str, Any]:
    """从已有账本输出勋章所需的小计数；不读文档正文，也不按会话/帧数计枚。"""
    today = data.get("today") or _empty_today(_day_key(now))
    history = [row for row in (data.get("history") or []) if isinstance(row, dict)]
    facts = data.get("medal_facts") or {}
    totals = {**dict(data.get("achievement_baseline") or {}), **dict(data.get("counters") or {})}
    counts = {**dict(facts), **dict(data.get("moments") or {})}
    counts = {str(k): v for k, v in counts.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    hours: set[int] = set(facts.get("hours") or [])
    days: set[str] = set(facts.get("days") or [])
    first_hours: set[int] = set(facts.get("first_hours") or [])
    focus_hours: set[int] = set(facts.get("focus_hours") or [])
    word_hours: set[int] = set(facts.get("word_hours") or [])
    # 旧账本只在 history 中记录日常写作：从 same-day 目标值和专注会话补回最低限度事实。
    for row in history:
        words = int(row.get("words", 0) or 0)
        day = str(row.get("date") or "")
        if words > 0:
            days.add(day)
            if row.get("first_word_at"):
                try:
                    hour = datetime.fromisoformat(str(row.get("first_word_at"))).hour
                    first_hours.add(hour)
                    word_hours.add(hour)
                except (TypeError, ValueError):
                    pass
        if int(row.get("focus_minutes", 0) or 0) > 0 and row.get("focus_hour") is not None:
            try:
                focus_hours.add(int(row.get("focus_hour")))
            except (TypeError, ValueError):
                pass
    for session in (data.get("focus_sessions") or []):
        if isinstance(session, dict) and session.get("completed"):
            try:
                focus_hours.add(datetime.fromtimestamp(float(session.get("started_at", 0))).hour)
            except (TypeError, ValueError):
                pass
    if int(today.get("word_gain", 0) or 0) > 0:
        days.add(str(today.get("date") or _day_key(now)))
        if today.get("first_word_at"):
            try:
                hour = datetime.fromisoformat(str(today.get("first_word_at"))).hour
                first_hours.add(hour)
                word_hours.add(hour)
            except (TypeError, ValueError):
                pass
    counts["writing_days"] = len(days)
    counts["writing_hours"] = len(set(hours) | first_hours | word_hours)
    for hour in first_hours:
        if 5 <= hour <= 8:
            counts[f"hour_first:{hour}"] = 1
    for hour in word_hours:
        counts[f"hour_words:{hour}"] = 1
    for hour in focus_hours:
        if 9 <= hour <= 11:
            counts[f"hour_focus:{hour}"] = 1
    if totals:
        for key, value in totals.items():
            if key.startswith("direct:"):
                counts[key[len("direct:"):]] = value
    goal_now = daily_goal_value(daily_goal)
    if goal_now:
        counts["daily_goal"] = goal_now
    for goal in (200, 300, 500, 1000):
        count = 0
        for row in history:
            if row.get("daily_goal") == goal and int(row.get("words", 0) or 0) >= goal * 0.6 and int(row.get("words", 0) or 0) < goal and not row.get("goal_done"):
                count += 1
        if goal == goal_now and today.get("daily_goal") == goal and int(today.get("word_gain", 0) or 0) >= goal * 0.6 and int(today.get("word_gain", 0) or 0) < goal and not today.get("goal_done"):
            count += 1
        if count:
            counts[f"just_short_days:{goal}"] = count
    return counts



def _sync_diary_locked(data: Dict[str, Any], now: float) -> bool:
    """把今天的日记和上周来信补齐并落盘到内存状态。"""
    changed = _evaluate_daily_task_locked(data, now)
    diary = data.get("diary")
    if not isinstance(diary, dict):
        diary = {"days": {}, "letters": {}, "user_notes": {}, "replies": []}
    days = diary.get("days") if isinstance(diary.get("days"), dict) else {}
    letters = diary.get("letters") if isinstance(diary.get("letters"), dict) else {}
    if not isinstance(diary.get("user_notes"), dict):
        diary["user_notes"] = {}
        changed = True
    if not isinstance(diary.get("replies"), list):
        diary["replies"] = []
        changed = True
    if diary.get("days") is not days or diary.get("letters") is not letters:
        changed = True
    stage_name = str(stage_for_xp(int(data.get("total_xp", 0) or 0)).get("stage_name") or "")
    today_key = _day_key(now)
    today_entry = _diary_entry_for_day(data, today_key, now, stage_name)
    if days.get(today_key) != today_entry:
        days[today_key] = today_entry
        changed = True
    today_date = datetime.fromtimestamp(now).date()
    monday = today_date - timedelta(days=today_date.weekday() + 7)
    week_key = monday.isoformat()
    if week_key not in letters:
        week_days = []
        for offset in range(7):
            day = (monday + timedelta(days=offset)).isoformat()
            stored = days.get(day)
            if isinstance(stored, dict):
                week_days.append(stored)
            else:
                week_days.append(_diary_entry_for_day(data, day, now, stage_name))
        previous_week_key = (monday - timedelta(days=7)).isoformat()
        reply_text = ""
        for item in reversed(diary.get("replies") or []):
            if not isinstance(item, dict):
                continue
            if str(item.get("replied_in") or ""):
                continue
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            reply_text = text
            # 一封回信只交给下一封信回应，形成连续往来，而不是每封信重复同一句。
            item["replied_in"] = week_key
            changed = True
            break
        letters[week_key] = weekly_letter(
            week_start=week_key,
            days=week_days,
            stage_name=stage_name,
            user_reply=reply_text,
        )
        changed = True
    # 只保留最近一段时间的日记与来信。
    if len(days) > MAX_DIARY_DAYS:
        keep = dict(sorted(days.items())[-MAX_DIARY_DAYS:])
        days.clear()
        days.update(keep)
        changed = True
    if len(letters) > MAX_DIARY_LETTERS:
        keep = dict(sorted(letters.items())[-MAX_DIARY_LETTERS:])
        letters.clear()
        letters.update(keep)
        changed = True
    diary["days"] = days
    diary["letters"] = letters
    data["diary"] = diary
    return changed


class SpriteTracker:
    """读/写 sprite.json 并计算每次扫描的成长。"""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.read_only = False
        self.storage_warning = ""

    def _load_locked(self, now: float) -> tuple[Dict[str, Any], bool]:
        payload, err = read_json_object(self.path)
        if isinstance(payload, dict):
            marker = sprite_recovery_marker(self.path)
            if marker.exists():
                try:
                    marker.unlink()
                except OSError:
                    pass
            self.read_only = False
            self.storage_warning = ""
            data = _normalize_state(payload, now)
            migrated = int(payload.get("version", 1) or 1) < SPRITE_VERSION
            return data, migrated
        marker = sprite_recovery_marker(self.path)
        if not self.path.exists() and marker.exists() and not self.read_only:
            info, _ = read_json_object(marker)
            self.read_only = True
            self.storage_warning = str((info or {}).get("message") or "") or (
                "小精灵成长账本此前无法读取，原始文件已隔离保留；"
                "本次仍为只读预览，请从备份恢复账本后重新打开工具箱。"
            )
        elif self.path.exists() and not self.read_only:
            # 文件存在但读不出来：先原样改名留档，再以只读预览继续运行。
            # 关键是绝不让默认进度写回，否则第一版坏文件会被第一次保存顶到 .bak，
            # 第二次保存又把 .bak 也换成“新用户”，原始成长记录就彻底没有了。
            saved = quarantine(self.path)
            self.read_only = True
            if saved is not None:
                self.storage_warning = (
                    f"小精灵成长账本无法读取（{err or '内容损坏'}）。"
                    f"原文件已另存为 {saved.name}，本次不会写入新进度；"
                    "请从备份恢复该文件后重新打开工具箱。"
                )
            else:
                self.storage_warning = (
                    f"小精灵成长账本无法读取（{err or '内容损坏'}），且原文件暂时无法改名保留。"
                    "本次不会写入任何进度，请先保留原文件并检查磁盘权限。"
                )
            try:
                # 让同一份原始账本在下次启动时仍保持只读；普通 JSON 写入失败
                # 不影响本次保护，当前进程里已经拒绝任何覆盖。
                atomic_write_json(marker, {"message": self.storage_warning})
            except OSError:
                pass
        if self.read_only:
            return _default_state(now), False
        return _default_state(now), False

    def _save(self, data: Dict[str, Any]) -> None:
        if self.read_only:
            raise SpriteStorageError(self.storage_warning or "小精灵成长账本当前为只读保护状态")
        atomic_write_json(self.path, data)

    def _build_snapshot(
        self,
        data: Dict[str, Any],
        now: float,
        daily_goal: Any = DEFAULT_DAILY_GOAL,
    ) -> Dict[str, Any]:
        from .sprite_rules import (
            bond_level_for,
            bond_level_for as level_for,
            goal_progress,
            mood_key,
            mood_label,
            sanitize_equipped,
            unlocked_accessories,
        )

        _sync_diary_locked(data, now)
        active_docs: List[Dict[str, Any]] = []
        active = data.get("active")
        active_set = set(active) if isinstance(active, list) else None
        for key, entry in data.get("files", {}).items():
            if not isinstance(entry, dict):
                continue
            if active_set is not None and key not in active_set:
                continue
            active_docs.append({
                "name": str(entry.get("name") or Path(str(entry.get("path", ""))).name),
                "path": str(entry.get("path", "")),
                "words": int(entry.get("words", 0) or 0),
                "gain_words": int(entry.get("gain_words", 0) or 0),
            })
        active_docs.sort(key=lambda doc: (-doc["words"], doc["name"]))
        stage = stage_for_xp(data["total_xp"])
        today = data.get("today") or _empty_today(_day_key(now))
        today_words = int(today.get("word_gain", 0) or 0)
        streak = _streak_for(data, now)
        bond = int(data.get("bond", 0) or 0)
        bond_info = bond_level_for(bond)
        achievements_map = data.get("achievements") or {}
        achievement_list = [
            {
                **item,
                "unlocked": str(item["id"]) in achievements_map,
                "at": str(achievements_map.get(str(item["id"]), "")),
            }
            for item in ACHIEVEMENTS
        ]
        from .sprite_rules import _LEGACY_ACHIEVEMENT_IDS, achievement_progress
        legacy_entries = {
            "first_word": "最开始的一粒新字", "thousand_words": "写到第一千字",
            "ten_thousand_words": "写到第一万字", "one_book": "写完一本书",
        }
        for old in _LEGACY_ACHIEVEMENT_IDS:
            achievement_list.append({"id": old, "title": legacy_entries.get(old, old), "desc": "", "kind": "legacy", "value": 1, "unlocked": True, "at": str(achievements_map.get(old, ""))})
        done_ids = {item["id"] for item in achievement_list if item["unlocked"]}
        for old, new in _LEGACY_ACHIEVEMENT_IDS.items():
            if old in achievements_map and new not in done_ids:
                for item in achievement_list:
                    if item["id"] == old:
                        item.update({"unlocked": True, "at": str(achievements_map[old])})
        progress_metrics = _medal_metrics(data, now, daily_goal)
        progress_metrics["today_words"] = int(today.get("word_gain", 0) or 0)
        progress_metrics["word_xp"] = int(data.get("word_xp", 0) or 0)
        progress_metrics["single_doc"] = max((int(row.get("gain_words", 0) or 0) for row in (data.get("files") or {}).values() if isinstance(row, dict)), default=0)
        progress_metrics["docs_500"] = sum(1 for row in (data.get("files") or {}).values() if isinstance(row, dict) and int(row.get("gain_words", 0) or 0) >= 500)
        for row in achievement_list:
            row["progress"] = achievement_progress(row, data, progress_metrics, bool(row["unlocked"]))
        unlocked_accessory_ids = unlocked_accessories(bond)
        accessories = [
            {
                **item,
                "unlocked": str(item["id"]) in unlocked_accessory_ids,
                "equipped": str(item["id"]) == sanitize_equipped(data.get("equipped"), bond),
            }
            for item in ACCESSORIES
        ]
        events = [item for item in (data.get("pending_events") or []) if isinstance(item, dict)]
        diary_data = data.get("diary") if isinstance(data.get("diary"), dict) else {}
        diary_days = diary_data.get("days") if isinstance(diary_data.get("days"), dict) else {}
        diary_letters = diary_data.get("letters") if isinstance(diary_data.get("letters"), dict) else {}
        diary_notes = diary_data.get("user_notes") if isinstance(diary_data.get("user_notes"), dict) else {}
        diary_replies = diary_data.get("replies") if isinstance(diary_data.get("replies"), list) else []
        diary_entries = sorted(
            (item for item in diary_days.values() if isinstance(item, dict)),
            key=lambda item: str(item.get("date") or ""),
            reverse=True,
        )[:14]
        reply_by_letter: Dict[str, Dict[str, Any]] = {}
        for item in diary_replies:
            if isinstance(item, dict) and str(item.get("letter_key") or ""):
                reply_by_letter[str(item.get("letter_key"))] = item
        letters = sorted(
            (
                {**item, "reply": reply_by_letter.get(str(item.get("week_start") or ""), {})}
                for item in diary_letters.values()
                if isinstance(item, dict)
            ),
            key=lambda item: str(item.get("week_start") or ""),
            reverse=True,
        )[:6]
        latest_reply = diary_replies[-1] if diary_replies else {}
        today_key = _day_key(now)
        stage_name = str(stage.get("stage_name") or "")
        today_event = daily_event_for_day(today_key, stage_name)
        today_task = daily_task_for_day(today_key, stage_name)
        today_task = {**today_task, "done": bool(today.get("daily_task_done", False))}
        today_note = diary_notes.get(today_key)
        if not isinstance(today_note, dict):
            today_note = {}
        cooldowns: Dict[str, int] = {}
        last_map = today.get("last_interactions")
        if isinstance(last_map, dict):
            for action, started in last_map.items():
                try:
                    left = float(INTERACTION_COOLDOWNS.get(str(action), 0.0) or 0.0) - (
                        now - float(started or 0.0)
                    )
                except (TypeError, ValueError):
                    left = 0.0
                if left > 0:
                    cooldowns[str(action)] = max(1, int(left + 0.999))
        return {
            "total_xp": int(data["total_xp"]),
            "word_xp": int(data["word_xp"]),
            "time_xp": int(data["time_xp"]),
            "files": len(active_docs),
            "docs_words": sum(doc["words"] for doc in active_docs),
            "today_words": today_words,
            "today_minutes": int(float(today.get("active_seconds", 0.0) or 0.0) // 60),
            "today_xp": int(today.get("xp", 0) or 0),
            "documents": active_docs[:8],
            "skipped": {"missing": 0, "unsupported": 0, "unreadable": 0},
            "last_scan": str(data.get("last_scan") or ""),
            "stage": stage,
            "bond": bond,
            "bond_level": bond_info,
            "mood": int(data.get("mood", DEFAULT_MOOD) or 0),
            "mood_label": mood_label(data.get("mood", DEFAULT_MOOD), bool(data.get("napping", False))),
            "mood_key": mood_key(data.get("mood", DEFAULT_MOOD), bool(data.get("napping", False))),
            "napping": bool(data.get("napping", False)),
            "today_feed_used": bool(today.get("feed_used", False)),
            "today_interactions": int(today.get("interactions", 0) or 0),
            "today_bond": int(today.get("bond_gain", 0) or 0),
            "interaction_cooldowns": cooldowns,
            "goal": goal_progress(today_words, daily_goal),
            "daily_goal": int(goal_progress(today_words, daily_goal).get("goal", 0) or 0),
            "streak": streak,
            "achievements": achievement_list,
            "memories": list(reversed(data.get("memories") or [])),
            "accessories": accessories,
            "unlocked_accessories": unlocked_accessory_ids,
            "equipped": sanitize_equipped(data.get("equipped"), bond),
            "pending_events": events,
            "focus": _focus_snapshot(data, now),
            "daily_event": today_event,
            "daily_task": today_task,
            "diary": {
                "today": diary_days.get(today_key)
                or _diary_entry_for_day(data, today_key, now, stage_name),
                "entries": diary_entries,
                "letters": letters,
                "user_notes": [notes for _, notes in sorted(diary_notes.items())[-30:]],
                "replies": diary_replies[-20:],
                "today_note": today_note,
                "latest_reply": latest_reply,
            },
            "storage_warning": self.storage_warning,
        }

    def scan(
        self,
        tools: Iterable[Any],
        now: Optional[float] = None,
        activity_until: float = 0.0,
        daily_goal: Any = DEFAULT_DAILY_GOAL,
    ) -> Dict[str, Any]:
        """扫描一次工具箱清单并落盘，返回给小电脑/面板用的快照。"""
        now = float(now if now is not None else datetime.now().timestamp())
        with _file_lock(self.path):
            data, migrated = self._load_locked(now)
            _roll_day(data, now)
            _migrate_silently(data, now)
            today = data["today"]
            files = data["files"]
            old_total = int(data["total_xp"])
            gained_words = 0

            # 时长养料：只在最近从工具箱打开过文档的窗口内累计，单次步进最多 10 分钟。
            if activity_until > now and data.get("last_tick"):
                delta = min(max(0.0, now - float(data["last_tick"])), ACTIVITY_WINDOW_SECONDS)
                cap_left = max(0.0, DAILY_MINUTES_CAP * 60.0 - float(today.get("active_seconds", 0.0)))
                delta = min(delta, cap_left)
                if delta > 0:
                    before_minutes = float(today["active_seconds"]) / 60.0
                    after_minutes = (float(today["active_seconds"]) + delta) / 60.0
                    gain = int(after_minutes * WORDS_PER_MINUTE_XP) - int(before_minutes * WORDS_PER_MINUTE_XP)
                    if gain > 0:
                        data["total_xp"] += gain
                        data["time_xp"] += gain
                        today["xp"] += gain
                    today["active_seconds"] = float(today["active_seconds"]) + delta
            data["last_tick"] = now

            active_docs: List[Dict[str, Any]] = []
            skipped_missing = 0
            skipped_unsupported = 0
            skipped_unreadable = 0
            seen_keys = set()
            tool_list = list(tools)
            for raw_tool in tool_list[:MAX_FILES]:
                tool = _as_tool_fields(raw_tool)
                path_raw = str(tool.get("path") or "").strip()
                if not path_raw:
                    continue
                target = Path(path_raw)
                suffix = target.suffix.lower()
                if suffix not in WORD_SUFFIXES:
                    if suffix in LEGACY_WORD_SUFFIXES:
                        skipped_unsupported += 1
                    continue
                key = _normalize_path(path_raw)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                try:
                    if not target.is_file():
                        skipped_missing += 1
                        continue
                    stat = target.stat()
                except OSError:
                    skipped_missing += 1
                    continue
                entry = files.get(key)
                is_new = not isinstance(entry, dict)
                cached = (
                    not is_new
                    and int(entry.get("mtime_ns", -1) or -1) == int(stat.st_mtime_ns)
                    and int(entry.get("size", -1) or -1) == int(stat.st_size)
                )
                if cached:
                    words = int(entry.get("words", 0) or 0)
                else:
                    words = read_document_words(target)
                    if words is None:
                        skipped_unreadable += 1
                        continue
                if is_new:
                    # 第一次看到这份文档只建立基线，不把原有内容一次性算成新增。
                    entry = {
                        "path": str(target),
                        "name": str(tool.get("name") or target.name),
                        "words": int(words),
                        "gain_words": 0,
                        "last_seen": "",
                    }
                else:
                    high_water = int(entry.get("words", 0) or 0)
                    if words > high_water:
                        gain = words - high_water
                        entry["words"] = words
                        entry["gain_words"] = int(entry.get("gain_words", 0) or 0) + gain
                        data["total_xp"] += gain
                        data["word_xp"] += gain
                        today["word_gain"] += gain
                        today["xp"] += gain
                        gained_words += gain
                        written_docs = today.get("written_docs")
                        if not isinstance(written_docs, list):
                            written_docs = []
                            today["written_docs"] = written_docs
                        doc_path = str(entry.get("path") or target)
                        if all(_normalize_path(str(item)) != key for item in written_docs):
                            written_docs.append(doc_path)
                            today["written_docs"] = written_docs[-50:]
                    else:
                        entry["words"] = max(high_water, words)
                entry["path"] = str(target)
                entry["name"] = str(tool.get("name") or entry.get("name") or target.name)
                entry["mtime_ns"] = int(stat.st_mtime_ns)
                entry["size"] = int(stat.st_size)
                entry["last_seen"] = _iso(now)
                files[key] = entry
                active_docs.append({
                    "name": entry["name"],
                    "path": entry["path"],
                    "words": int(entry["words"]),
                    "gain_words": int(entry.get("gain_words", 0) or 0),
                })

            if len(files) > MAX_FILES:
                keep = sorted(
                    files.items(),
                    key=lambda item: str((item[1] or {}).get("last_seen", "")),
                    reverse=True,
                )[:MAX_FILES]
                data["files"] = dict(keep)

            # 超过上限的旧文件只保留在账本里，不再参与当前文档总字数。
            active_docs.sort(key=lambda doc: (-doc["words"], doc["name"]))
            data["active"] = sorted(seen_keys)
            data["last_scan"] = _iso(now)

            if gained_words > 0:
                data["mood"] = max(0, min(100, int(data.get("mood", DEFAULT_MOOD) or 0) + min(8, 1 + gained_words // 100)))
                data["napping"] = False
                if not str(today.get("first_word_at") or ""):
                    today["first_word_at"] = _iso(now)
                today["last_word_at"] = _iso(now)

            _apply_stage_progress(data, old_total, now)

            goal_value = 0
            try:
                from .sprite_rules import daily_goal_value
                goal_value = daily_goal_value(daily_goal)
            except Exception:
                goal_value = 0
            if migrated:
                # 老用户升级：今天已经写够目标就静默记成已达成，不补发奖励和事件。
                today["goal_done"] = bool(goal_value > 0 and int(today.get("word_gain", 0) or 0) >= goal_value)
            elif goal_value > 0 and not today.get("goal_done") and int(today.get("word_gain", 0) or 0) >= goal_value:
                today["goal_done"] = True
                before_bond = int(data.get("bond", 0) or 0)
                after_bond = max(0, min(500, before_bond + GOAL_BOND_REWARD))
                data["bond"] = after_bond
                today["bond_gain"] = int(today.get("bond_gain", 0) or 0) + (after_bond - before_bond)
                _append_event(data, {
                    "kind": "goal",
                    "at": float(now),
                    "goal": goal_value,
                    "words": int(today.get("word_gain", 0) or 0),
                    "bond": after_bond,
                })
                _append_memory(
                    data,
                    "goal",
                    "今日目标达成",
                    f"写下 {int(today.get('word_gain', 0) or 0)} 字，默契 +{after_bond - before_bond}",
                    now,
                )

            streak = _streak_for(data, now)
            for item in _satisfied_achievements(data, streak):
                for aid, subitem in [(str(item["id"]), item)]:
                    if aid in data["achievements"]:
                        continue
                    data["achievements"][aid] = _iso(now)
                    _append_event(data, {
                        "kind": "achievement",
                        "at": float(now),
                        "achievement_id": aid,
                        "title": str(subitem.get("title") or ""),
                        "detail": str(subitem.get("desc") or ""),
                    })
                    _append_memory(data, "achievement", str(subitem.get("title") or ""), str(subitem.get("desc") or ""), now)

            _sync_diary_locked(data, now)
            self._save(data)
            snapshot = self._build_snapshot(data, now, daily_goal)
            snapshot["skipped"] = {
                "missing": skipped_missing,
                "unsupported": skipped_unsupported,
                "unreadable": skipped_unreadable,
            }
            return snapshot

    def snapshot(
        self,
        now: Optional[float] = None,
        daily_goal: Any = DEFAULT_DAILY_GOAL,
    ) -> Dict[str, Any]:
        """只读快照（不扫描文件），App 刚启动时先给界面一个底。"""
        now = float(now if now is not None else datetime.now().timestamp())
        with _file_lock(self.path):
            data, _migrated = self._load_locked(now)
            changed = _roll_day(data, now)
            if _sync_diary_locked(data, now):
                changed = True
            if changed:
                if not self.read_only:
                    self._save(data)
            return self._build_snapshot(data, now, daily_goal)

    def record_interaction(
        self,
        action: str,
        now: Optional[float] = None,
        daily_goal: Any = DEFAULT_DAILY_GOAL,
    ) -> Dict[str, Any]:
        """记录一次互动：摸头/陪玩/喂食/哄睡/叫醒/摆姿势/击掌/递橡皮/陪读。"""
        now = float(now if now is not None else time.time())
        action = str(action or "")
        if action not in INTERACTION_POINTS:
            return {"ok": False, "message": "不认识这个动作", "snapshot": self.snapshot(now, daily_goal)}
        with _file_lock(self.path):
            data, migrated = self._load_locked(now)
            _roll_day(data, now)
            _migrate_silently(data, now)
            today = data["today"]
            label = INTERACTION_LABELS.get(action, action)
            if action == "feed" and today.get("feed_used"):
                return {
                    "ok": False,
                    "message": "今天已经喂过墨果啦",
                    "snapshot": self._build_snapshot(data, now, daily_goal),
                }
            last_map = today.get("last_interactions")
            if not isinstance(last_map, dict):
                last_map = {}
            try:
                last_at = float(last_map.get(action, 0) or 0)
            except (TypeError, ValueError):
                last_at = 0.0
            cooldown = float(INTERACTION_COOLDOWNS.get(action, 0.0) or 0.0)
            if last_at > 0 and cooldown > 0 and now - last_at < cooldown:
                remaining = max(1, int(cooldown - (now - last_at) + 0.999))
                _sync_diary_locked(data, now)
                self._save(data)
                return {
                    "ok": False,
                    "message": f"刚{label}过啦，{remaining} 秒后再来～",
                    "cooldown": remaining,
                    "snapshot": self._build_snapshot(data, now, daily_goal),
                }
            last_map[action] = float(now)
            today["last_interactions"] = last_map
            old_mood = int(data.get("mood", DEFAULT_MOOD) or 0)
            mood_gain = INTERACTION_MOOD.get(action, 0)
            data["mood"] = max(0, min(100, old_mood + mood_gain))
            if action == "nap":
                data["napping"] = True
            elif action == "wake":
                data["napping"] = False

            if action == "feed":
                today["feed_used"] = True
                old_total = int(data["total_xp"])
                data["total_xp"] = old_total + 80
                today["xp"] = int(today.get("xp", 0) or 0) + 80
                _apply_stage_progress(data, old_total, now)

            points_remaining = max(0, DAILY_INTERACTION_BOND_CAP - int(today.get("interaction_points", 0) or 0))
            base = INTERACTION_POINTS.get(action, 0)
            gain = max(0, min(base, points_remaining))
            before_bond = int(data.get("bond", 0) or 0)
            after_bond = max(0, min(500, before_bond + gain))
            data["bond"] = after_bond
            applied = after_bond - before_bond
            today["interactions"] = int(today.get("interactions", 0) or 0) + 1
            today["interaction_points"] = int(today.get("interaction_points", 0) or 0) + applied
            today["bond_gain"] = int(today.get("bond_gain", 0) or 0) + applied

            _sync_diary_locked(data, now)
            self._save(data)
            snapshot = self._build_snapshot(data, now, daily_goal)
            line = interaction_line(
                action,
                f"{_day_key(now)}|{action}|{int(today.get('interactions', 0) or 0)}",
            )
            if applied > 0:
                message = f"{line or label}（默契 +{applied}，心情 +{mood_gain}）"
            else:
                message = f"{line or label}（今天默契值已经拿满啦，明天再涨～心情 +{mood_gain}）"
            return {"ok": True, "message": message, "snapshot": snapshot}

    def record_user_note(
        self,
        text: str,
        now: Optional[float] = None,
        daily_goal: Any = DEFAULT_DAILY_GOAL,
    ) -> Dict[str, Any]:
        """给今天的小精灵留一句话；明天生成的日记会引用它并给出反应。"""
        now = float(now if now is not None else time.time())
        text = str(text or "").strip()[:120]
        if not text:
            return {
                "ok": False,
                "message": "写一句话再留给它吧",
                "snapshot": self.snapshot(now, daily_goal),
            }
        with _file_lock(self.path):
            data, _migrated = self._load_locked(now)
            _roll_day(data, now)
            _migrate_silently(data, now)
            diary = data.get("diary")
            if not isinstance(diary, dict):
                diary = {"days": {}, "letters": {}, "user_notes": {}, "replies": []}
            notes = diary.get("user_notes")
            if not isinstance(notes, dict):
                notes = {}
            day = _day_key(now)
            notes[day] = {"date": day, "text": text, "at": _iso(now)}
            diary["user_notes"] = dict(sorted(notes.items())[-MAX_DIARY_DAYS:])
            data["diary"] = diary
            _sync_diary_locked(data, now)
            self._save(data)
            snapshot = self._build_snapshot(data, now, daily_goal)
            return {
                "ok": True,
                "message": "留好啦，明天它会认真读到这句话。",
                "snapshot": snapshot,
            }

    def record_reply(
        self,
        text: str,
        now: Optional[float] = None,
        daily_goal: Any = DEFAULT_DAILY_GOAL,
        letter_key: str = "",
    ) -> Dict[str, Any]:
        """回复一封周信；下一周生成的信里会回应这句话。"""
        now = float(now if now is not None else time.time())
        text = str(text or "").strip()[:160]
        if not text:
            return {
                "ok": False,
                "message": "写一句回信再发给它吧",
                "snapshot": self.snapshot(now, daily_goal),
            }
        with _file_lock(self.path):
            data, _migrated = self._load_locked(now)
            _roll_day(data, now)
            _migrate_silently(data, now)
            diary = data.get("diary")
            if not isinstance(diary, dict):
                diary = {"days": {}, "letters": {}, "user_notes": {}, "replies": []}
            letters = diary.get("letters") if isinstance(diary.get("letters"), dict) else {}
            target_key = str(letter_key or "").strip()
            if not target_key:
                keys = sorted(str(key) for key, value in letters.items() if isinstance(value, dict))
                if not keys:
                    return {
                        "ok": False,
                        "message": "还没有来信可以回复",
                        "snapshot": self._build_snapshot(data, now, daily_goal),
                    }
                target_key = keys[-1]
            replies = diary.get("replies")
            if not isinstance(replies, list):
                replies = []
            entry = {
                "letter_key": target_key,
                "text": text,
                "date": _day_key(now),
                "at": _iso(now),
            }
            # 同一封信只留一次回信；再写会替换尚未被下一封信引用的那条。
            replaced = False
            for index in range(len(replies) - 1, -1, -1):
                item = replies[index]
                if (
                    isinstance(item, dict)
                    and str(item.get("letter_key") or "") == target_key
                    and not str(item.get("replied_in") or "")
                ):
                    replies[index] = entry
                    replaced = True
                    break
            if not replaced:
                replies.append(entry)
            diary["replies"] = replies[-MAX_DIARY_REPLIES:]
            data["diary"] = diary
            _sync_diary_locked(data, now)
            self._save(data)
            snapshot = self._build_snapshot(data, now, daily_goal)
            return {
                "ok": True,
                "message": "回信收好啦，下一封来信里它会回应你。",
                "snapshot": snapshot,
            }

    def record_open(
        self,
        path: str,
        now: Optional[float] = None,
        daily_goal: Any = DEFAULT_DAILY_GOAL,
    ) -> Dict[str, Any]:
        """记下在工具箱里打开过的 Word 文档，用于“打开昨天的文档”每日小任务。"""
        now = float(now if now is not None else time.time())
        path = str(path or "").strip()
        if not path:
            return {
                "ok": False,
                "message": "没有可记录的文档",
                "snapshot": self.snapshot(now, daily_goal),
            }
        with _file_lock(self.path):
            data, _migrated = self._load_locked(now)
            _roll_day(data, now)
            _migrate_silently(data, now)
            today = data["today"]
            key = _normalize_path(path)
            opened = today.get("opened_docs")
            if not isinstance(opened, list):
                opened = []
            opened = [
                item for item in opened
                if not (isinstance(item, dict) and _normalize_path(str(item.get("path") or "")) == key)
            ]
            opened.append({
                "path": path,
                "name": Path(path).name,
                "at": _iso(now),
            })
            today["opened_docs"] = opened[-20:]
            _sync_diary_locked(data, now)
            self._save(data)
            snapshot = self._build_snapshot(data, now, daily_goal)
            done = bool((snapshot.get("daily_task") or {}).get("done", False))
            return {
                "ok": True,
                "message": "它看到你翻开了书页，开心地晃了晃叶子。" if done else "记下这次打开了。",
                "task_done": done,
                "snapshot": snapshot,
            }

    def _finish_focus_locked(
        self, data: Dict[str, Any], now: float
    ) -> tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
        """在当前已持有的文件锁内结算一段专注，返回 (result, snapshot)。"""
        focus = data.get("focus")
        if not isinstance(focus, dict):
            return {"ok": False, "message": "现在没有进行中的专注"}, None
        planned = max(1, int(focus.get("planned_minutes", 25) or 25))
        elapsed = _focus_elapsed(focus, now)
        completed = elapsed >= planned * 60 - 0.5
        recorded_seconds = float(planned * 60) if completed else elapsed
        actual_minutes = planned if completed else int(elapsed // 60)
        session = {
            "id": str(focus.get("id") or f"focus-{int(float(focus.get('started_at', now)) * 1000)}"),
            "started_at": float(focus.get("started_at", now) or now),
            "ended_at": float(now),
            "planned_minutes": planned,
            "actual_seconds": round(recorded_seconds, 1),
            "completed": bool(completed),
            "date": _day_key(now),
            "xp_gain": 0,
            "bond_gain": 0,
            "fruit_gain": 0,
        }
        data["focus"] = None
        sessions = list(data.get("focus_sessions") or [])
        sessions.append(session)
        data["focus_sessions"] = sessions[-MAX_FOCUS_SESSIONS:]
        today = data["today"]
        if completed:
            session["task_accrual"] = True
            old_total = int(data["total_xp"])
            before_bond = int(data.get("bond", 0) or 0)
            after_bond = max(0, min(500, before_bond + FOCUS_BOND_REWARD))
            applied_bond = after_bond - before_bond
            data["bond"] = after_bond
            today["bond_gain"] = int(today.get("bond_gain", 0) or 0) + applied_bond
            data["total_xp"] = old_total + FOCUS_FRUIT_XP
            today["xp"] = int(today.get("xp", 0) or 0) + FOCUS_FRUIT_XP
            data["mood"] = max(0, min(100, int(data.get("mood", DEFAULT_MOOD) or 0) + 6))
            data["napping"] = False
            session["xp_gain"] = FOCUS_FRUIT_XP
            session["bond_gain"] = applied_bond
            session["fruit_gain"] = 1
            data["focus_sessions"][-1] = session
            _apply_stage_progress(data, old_total, now)
            _append_event(data, {
                "kind": "focus",
                "at": float(now),
                "minutes": planned,
                "xp": FOCUS_FRUIT_XP,
                "bond": applied_bond,
                "fruit": 1,
            })
            _append_memory(
                data,
                "focus",
                "完成一次专注写作",
                f"专注了 {planned} 分钟，得到一颗墨果",
                now,
            )
            message = f"专注完成！默契 +{applied_bond}，得到 1 颗墨果"
        else:
            message = f"专注提前结束：记录了 {actual_minutes} 分钟"
        data["focus_sessions"][-1] = session
        _sync_diary_locked(data, now)
        snapshot = self._build_snapshot(data, now)
        return {
            "ok": True,
            "message": message,
            "completed": bool(completed),
            "minutes": int(actual_minutes),
            "snapshot": snapshot,
        }, snapshot

    def start_focus(
        self,
        minutes: int = FOCUS_OPTIONS[0],
        now: Optional[float] = None,
        daily_goal: Any = DEFAULT_DAILY_GOAL,
    ) -> Dict[str, Any]:
        """开始一段专注写作：25/45/60 分钟，期间小精灵切换为安静陪伴动作。"""
        now = float(now if now is not None else time.time())
        try:
            planned = int(minutes)
        except (TypeError, ValueError):
            return {"ok": False, "message": "专注时长无效", "snapshot": self.snapshot(now, daily_goal)}
        if planned not in FOCUS_OPTIONS:
            return {
                "ok": False,
                "message": "专注时长只能是 25、45 或 60 分钟",
                "snapshot": self.snapshot(now, daily_goal),
            }
        with _file_lock(self.path):
            data, _migrated = self._load_locked(now)
            _roll_day(data, now)
            _migrate_silently(data, now)
            if isinstance(data.get("focus"), dict):
                return {
                    "ok": False,
                    "message": "已经有一段专注在进行啦",
                    "snapshot": self._build_snapshot(data, now, daily_goal),
                }
            data["focus"] = {
                "id": f"focus-{int(now * 1000)}",
                "started_at": float(now),
                "planned_minutes": planned,
                "paused": False,
                "paused_at": 0.0,
                "paused_total": 0.0,
            }
            _sync_diary_locked(data, now)
            self._save(data)
            snapshot = self._build_snapshot(data, now, daily_goal)
            return {
                "ok": True,
                "message": f"开始专注 {planned} 分钟，小精灵会安静地陪着你",
                "snapshot": snapshot,
                "completed": False,
            }

    def pause_focus(
        self,
        now: Optional[float] = None,
        daily_goal: Any = DEFAULT_DAILY_GOAL,
    ) -> Dict[str, Any]:
        now = float(now if now is not None else time.time())
        with _file_lock(self.path):
            data, _migrated = self._load_locked(now)
            _roll_day(data, now)
            _migrate_silently(data, now)
            focus = data.get("focus")
            if not isinstance(focus, dict):
                return {
                    "ok": False,
                    "message": "现在没有进行中的专注",
                    "snapshot": self._build_snapshot(data, now, daily_goal),
                }
            if focus.get("paused"):
                return {
                    "ok": False,
                    "message": "专注已经暂停了",
                    "snapshot": self._build_snapshot(data, now, daily_goal),
                }
            focus["paused"] = True
            focus["paused_at"] = float(now)
            self._save(data)
            snapshot = self._build_snapshot(data, now, daily_goal)
            return {"ok": True, "message": "专注已暂停", "snapshot": snapshot, "completed": False}

    def resume_focus(
        self,
        now: Optional[float] = None,
        daily_goal: Any = DEFAULT_DAILY_GOAL,
    ) -> Dict[str, Any]:
        now = float(now if now is not None else time.time())
        with _file_lock(self.path):
            data, _migrated = self._load_locked(now)
            _roll_day(data, now)
            _migrate_silently(data, now)
            focus = data.get("focus")
            if not isinstance(focus, dict):
                return {
                    "ok": False,
                    "message": "现在没有进行中的专注",
                    "snapshot": self._build_snapshot(data, now, daily_goal),
                }
            if not focus.get("paused"):
                return {
                    "ok": False,
                    "message": "专注正在进行中，不用继续",
                    "snapshot": self._build_snapshot(data, now, daily_goal),
                }
            paused_at = float(focus.get("paused_at", now) or now)
            focus["paused_total"] = max(0.0, float(focus.get("paused_total", 0) or 0) + max(0.0, now - paused_at))
            focus["paused"] = False
            focus["paused_at"] = 0.0
            self._save(data)
            snapshot = self._build_snapshot(data, now, daily_goal)
            return {"ok": True, "message": "继续专注", "snapshot": snapshot, "completed": False}

    def finish_focus(
        self,
        now: Optional[float] = None,
        daily_goal: Any = DEFAULT_DAILY_GOAL,
    ) -> Dict[str, Any]:
        """手动结束专注；达到计划时长则结算奖励，否则只记录已专注时间。"""
        now = float(now if now is not None else time.time())
        with _file_lock(self.path):
            data, _migrated = self._load_locked(now)
            _roll_day(data, now)
            _migrate_silently(data, now)
            result, snapshot = self._finish_focus_locked(data, now)
            if snapshot is None:
                return {
                    "ok": False,
                    "message": result.get("message", "现在没有进行中的专注"),
                    "snapshot": self._build_snapshot(data, now, daily_goal),
                }
            self._save(data)
            result["snapshot"] = self._build_snapshot(data, now, daily_goal)
            return result

    def cancel_focus(
        self,
        now: Optional[float] = None,
        daily_goal: Any = DEFAULT_DAILY_GOAL,
    ) -> Dict[str, Any]:
        result = self.finish_focus(now, daily_goal)
        if result.get("ok") and not result.get("completed"):
            result["message"] = f"已结束专注，本次记录 {int(result.get('minutes', 0))} 分钟"
        return result

    def finish_due_focus(
        self,
        now: Optional[float] = None,
        daily_goal: Any = DEFAULT_DAILY_GOAL,
    ) -> Optional[Dict[str, Any]]:
        """后台到点自动结算：没有到点的专注或已暂停时返回 None。"""
        now = float(now if now is not None else time.time())
        with _file_lock(self.path):
            data, _migrated = self._load_locked(now)
            _roll_day(data, now)
            _migrate_silently(data, now)
            focus = data.get("focus")
            if not isinstance(focus, dict) or focus.get("paused"):
                return None
            planned = max(1, int(focus.get("planned_minutes", 25) or 25))
            if _focus_elapsed(focus, now) < planned * 60 - 0.5:
                return None
            result, _snapshot = self._finish_focus_locked(data, now)
            self._save(data)
            result["snapshot"] = self._build_snapshot(data, now, daily_goal)
            return result

    def acknowledge_events(self, event_ids: Iterable[str]) -> None:
        ids = {str(item) for item in event_ids}
        if not ids:
            return
        with _file_lock(self.path):
            data, _migrated = self._load_locked(time.time())
            events = [item for item in (data.get("pending_events") or []) if isinstance(item, dict)]
            filtered = [item for item in events if str(item.get("id", "")) not in ids]
            if len(filtered) != len(events):
                data["pending_events"] = filtered
                self._save(data)

    def equip_accessory(self, accessory_id: str) -> bool:
        with _file_lock(self.path):
            data, _migrated = self._load_locked(time.time())
            accessory_id = str(accessory_id or "")
            if accessory_id:
                from .sprite_rules import unlocked_accessories

                if accessory_id not in ACCESSORY_BY_ID or accessory_id not in unlocked_accessories(data.get("bond", 0)):
                    return False
            data["equipped"] = accessory_id
            self._save(data)
            return True

    def writing_report(
        self, period: str = "week", days_for_chart: int = 14, now: Optional[float] = None
    ) -> Dict[str, Any]:
        """只读汇总 Word 写作统计：当前文档、本期新增字数与写作时长、近 N 天新增字数。

        使用记录页的统计报表用它；只读 sprite.json，不触发扫描。
        """
        now = float(now if now is not None else datetime.now().timestamp())
        with _file_lock(self.path):
            data, _migrated = self._load_locked(now)
            _roll_day(data, now)
            snapshot = self._build_snapshot(data, now)
            today_key = _day_key(now)
            history: List[Dict[str, Any]] = []
            for item in data["history"]:
                if not isinstance(item, dict):
                    continue
                date = str(item.get("date") or "")
                if not date or date == today_key:
                    continue
                try:
                    words = max(0, int(item.get("words", 0) or 0))
                    minutes = max(0.0, float(item.get("minutes", 0) or 0))
                except (TypeError, ValueError):
                    continue
                history.append({"date": date, "words": words, "minutes": minutes})

            period_days = {"week": 7, "month": 30, "all": 0}.get(period, 7)
            if period_days > 0:
                cutoff = _day_key(now - (period_days - 1) * 86400)
                selected = [item for item in history if item["date"] >= cutoff]
            else:
                selected = history
            today_words = int(snapshot.get("today_words", 0) or 0)
            today_minutes = float((data.get("today") or {}).get("active_seconds", 0.0) or 0.0) / 60.0
            period_words = sum(item["words"] for item in selected) + today_words
            period_minutes = sum(item["minutes"] for item in selected) + today_minutes

            words_by_day = {item["date"]: item["words"] for item in history}
            days = max(1, int(days_for_chart))
            daily: List[tuple[str, int]] = []
            for offset in range(days - 1, -1, -1):
                day = _day_key(now - offset * 86400)
                value = today_words if day == today_key else words_by_day.get(day, 0)
                daily.append((day, int(value)))
            top = [
                (str(doc.get("name") or "未命名文档"), int(doc.get("words", 0) or 0),
                 int(doc.get("gain_words", 0) or 0))
                for doc in (snapshot.get("documents") or [])[:5]
                if isinstance(doc, dict)
            ]
            return {
                "documents": int(snapshot.get("files", 0) or 0),
                "docs_words": int(snapshot.get("docs_words", 0) or 0),
                "period_words": int(period_words),
                "period_minutes": round(float(period_minutes), 1),
                "today_words": today_words,
                "today_minutes": int(today_minutes),
                "daily": daily,
                "top": top,
                "stage": snapshot.get("stage") or {},
                "last_scan": str(snapshot.get("last_scan") or ""),
            }

    def writing_daily_series(self, now: Optional[float] = None) -> List[Dict[str, Any]]:
        """返回逐自然日的写作字数与时长，供周报的日汇总取数。

        历史日只保留到一位小数的分钟数；今天直接使用 active_seconds，避免先取整再还原。
        这里与 writing_report 一样只读，不触发文档扫描。
        """
        now = float(now if now is not None else datetime.now().timestamp())
        with _file_lock(self.path):
            data, _migrated = self._load_locked(now)
            _roll_day(data, now)
            snapshot = self._build_snapshot(data, now)
            today_key = _day_key(now)
            rows: Dict[str, Dict[str, Any]] = {}
            for item in data["history"]:
                if not isinstance(item, dict):
                    continue
                day = str(item.get("date") or "")
                if not day or day == today_key:
                    continue
                try:
                    parsed = datetime.strptime(day, "%Y-%m-%d").date().isoformat()
                    words = max(0, int(item.get("words", 0) or 0))
                    minutes = max(0.0, float(item.get("minutes", 0) or 0))
                except (TypeError, ValueError):
                    continue
                rows[parsed] = {
                    "date": parsed,
                    "words": words,
                    "seconds": round(minutes * 60.0, 1),
                }
            today_words = int(snapshot.get("today_words", 0) or 0)
            today_seconds = float((data.get("today") or {}).get("active_seconds", 0.0) or 0.0)
            rows[today_key] = {
                "date": today_key,
                "words": max(0, today_words),
                "seconds": round(max(0.0, today_seconds), 1),
            }
            return [rows[day] for day in sorted(rows)]


def reset_progress_file(path: str | Path) -> None:
    """把成长账本归零；保留文件本身，下一次扫描会重新建基线。"""
    target = Path(path)
    with _file_lock(target):
        try:
            sprite_recovery_marker(target).unlink(missing_ok=True)
        except OSError:
            pass
        atomic_write_json(target, _default_state(time.time()))
