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
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional
from xml.etree import ElementTree

from .sprite_rules import (
    ACCESSORIES,
    ACCESSORY_BY_ID,
    ACHIEVEMENTS,
    DEFAULT_DAILY_GOAL,
    DEFAULT_MOOD,
    GOAL_BOND_REWARD,
    INTERACTION_LABELS,
    INTERACTION_MOOD,
    INTERACTION_POINTS,
    DAILY_INTERACTION_BOND_CAP,
)
from .storage import atomic_write_json, read_json_object

SPRITE_FILE = "sprite.json"
SPRITE_VERSION = 2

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
    }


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
    if old_date and (today.get("xp") or today.get("word_gain") or today.get("active_seconds")):
        data["history"].append({
            "date": old_date,
            "xp": int(today.get("xp", 0) or 0),
            "words": int(today.get("word_gain", 0) or 0),
            "minutes": round(float(today.get("active_seconds", 0) or 0) / 60.0, 1),
        })
        data["history"] = data["history"][-HISTORY_DAYS:]
    data["today"] = _empty_today(key)
    return True


def _migrate_silently(data: Dict[str, Any], now: float) -> bool:
    """从 v1 升级：补齐默契/阶段刻度等字段，不补发成就事件。"""
    migrated = int(data.get("version", 1) or 1) < SPRITE_VERSION
    data["version"] = SPRITE_VERSION
    if migrated:
        stage = stage_for_xp(data["total_xp"])
        data["stage_tick_level"] = int(stage["level"])
        data["stage_tick_quarter"] = _stage_quarter(stage)
        streak = _streak_for(data, now)
        for item in _satisfied_achievements(data, streak):
            data["achievements"].setdefault(str(item["id"]), _iso(now))
    return migrated


def _streak_for(data: Dict[str, Any], now: float) -> Dict[str, Any]:
    from .sprite_rules import compute_streak

    return compute_streak(data.get("history") or [], int((data.get("today") or {}).get("word_gain", 0) or 0), now)


def _satisfied_achievements(data: Dict[str, Any], streak: Dict[str, Any]) -> List[Dict[str, Any]]:
    from .sprite_rules import satisfied_achievements

    return satisfied_achievements(data, streak)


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


class SpriteTracker:
    """读/写 sprite.json 并计算每次扫描的成长。"""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def _load_locked(self, now: float) -> tuple[Dict[str, Any], bool]:
        payload, _err = read_json_object(self.path)
        if isinstance(payload, dict):
            data = _normalize_state(payload, now)
            migrated = int(payload.get("version", 1) or 1) < SPRITE_VERSION
            return data, migrated
        return _default_state(now), False

    def _save(self, data: Dict[str, Any]) -> None:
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
            "goal": goal_progress(today_words, daily_goal),
            "daily_goal": int(goal_progress(today_words, daily_goal).get("goal", 0) or 0),
            "streak": streak,
            "achievements": achievement_list,
            "memories": list(reversed(data.get("memories") or [])),
            "accessories": accessories,
            "unlocked_accessories": unlocked_accessory_ids,
            "equipped": sanitize_equipped(data.get("equipped"), bond),
            "pending_events": events,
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
                aid = str(item["id"])
                if aid in data["achievements"]:
                    continue
                data["achievements"][aid] = _iso(now)
                _append_event(data, {
                    "kind": "achievement",
                    "at": float(now),
                    "achievement_id": aid,
                    "title": str(item.get("title") or ""),
                    "detail": str(item.get("desc") or ""),
                })
                _append_memory(data, "achievement", str(item.get("title") or ""), str(item.get("desc") or ""), now)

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
            if _roll_day(data, now):
                self._save(data)
            return self._build_snapshot(data, now, daily_goal)

    def record_interaction(
        self,
        action: str,
        now: Optional[float] = None,
        daily_goal: Any = DEFAULT_DAILY_GOAL,
    ) -> Dict[str, Any]:
        """记录一次互动：摸头/陪玩/喂食/哄睡/叫醒/摆姿势。"""
        now = float(now if now is not None else time.time())
        action = str(action or "")
        if action not in INTERACTION_POINTS:
            return {"ok": False, "message": "不认识这个动作", "snapshot": self.snapshot(now, daily_goal)}
        with _file_lock(self.path):
            data, migrated = self._load_locked(now)
            _roll_day(data, now)
            _migrate_silently(data, now)
            today = data["today"]
            if action == "feed" and today.get("feed_used"):
                return {
                    "ok": False,
                    "message": "今天已经喂过墨果啦",
                    "snapshot": self._build_snapshot(data, now, daily_goal),
                }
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

            self._save(data)
            snapshot = self._build_snapshot(data, now, daily_goal)
            label = INTERACTION_LABELS.get(action, action)
            if applied > 0:
                message = f"摸摸头～默契 +{applied}" if action == "pet" else f"{label}完成：默契 +{applied}，心情 +{mood_gain}"
            else:
                message = f"{label}完成：今天默契值已经拿满啦，明天再涨～心情 +{mood_gain}"
            return {"ok": True, "message": message, "snapshot": snapshot}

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


def reset_progress_file(path: str | Path) -> None:
    """把成长账本归零；保留文件本身，下一次扫描会重新建基线。"""
    target = Path(path)
    with _file_lock(target):
        atomic_write_json(target, _default_state(time.time()))

