"""屏幕小精灵的养成规则：默契、心情、每日目标、成就、配饰。

这里只放纯数据与纯函数，不碰文件、Qt 或时间以外的状态，
方便 ``core.sprite`` 与界面共同引用，也方便单元测试。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Sequence, Tuple

BOND_MAX = 500
DAILY_INTERACTION_BOND_CAP = 20
DAILY_GOAL_OPTIONS: Tuple[int, ...] = (0, 200, 300, 500, 1000)
DEFAULT_DAILY_GOAL = 300
GOAL_BOND_REWARD = 10
STREAK_MIN_WORDS = 50

BOND_LEVELS: Tuple[Dict[str, Any], ...] = (
    {"level": 1, "name": "初识", "floor": 0},
    {"level": 2, "name": "熟悉", "floor": 80},
    {"level": 3, "name": "亲近", "floor": 200},
    {"level": 4, "name": "信赖", "floor": 350},
    {"level": 5, "name": "羁绊", "floor": 500},
)

INTERACTION_POINTS: Dict[str, int] = {
    "pet": 3,
    "play": 3,
    "feed": 8,
    "nap": 2,
    "wake": 1,
    "pose": 1,
    "highfive": 4,
    "eraser": 3,
    "read": 4,
}
INTERACTION_MOOD: Dict[str, int] = {
    "pet": 5,
    "play": 7,
    "feed": 10,
    "nap": 6,
    "wake": 2,
    "pose": 3,
    "highfive": 8,
    "eraser": 5,
    "read": 8,
}
INTERACTION_LABELS: Dict[str, str] = {
    "pet": "摸摸头",
    "play": "一起玩",
    "feed": "喂墨果",
    "nap": "哄睡",
    "wake": "叫醒",
    "pose": "摆姿势",
    "highfive": "举手击掌",
    "eraser": "递橡皮",
    "read": "陪读",
}
# 每个动作的短暂冷却（秒）：避免连点刷数值，也让每一次回应都有呼吸感。
INTERACTION_COOLDOWNS: Dict[str, float] = {
    "pet": 4.0,
    "play": 8.0,
    "feed": 60.0,
    "nap": 10.0,
    "wake": 5.0,
    "pose": 6.0,
    "highfive": 8.0,
    "eraser": 8.0,
    "read": 20.0,
}
DAILY_TASK_XP = 20
DAILY_TASK_MOOD = 4
DEFAULT_MOOD = 60.0
LOW_MOOD = 35.0
HIGH_MOOD = 70.0

# 旧版 id 留作账本迁移钥匙；已有记录原样保留，不把历史改成新的获得日期。
_LEGACY_ACHIEVEMENT_IDS = {
    "first_word": "first_dot", "thousand_words": "thousand_seed",
    "ten_thousand_words": "ten_thousand_forest", "one_book": "chapter_companion",
}
_RULE_ALIASES = {"word_xp": "first_word", "single_doc": "one_book"}
_MEDAL_REQUIREMENTS = {
    "first_dot": ("word_xp", 1, "累计新增 1 字"),
    "first_page": ("today_words", 1, "今天新增 1 字"),
    "first_hundred": ("word_xp", 100, "累计新增 100 字"),
    "first_saved": ("daily_checkpoints", 2, "今天在两次不同的字数驿站各有新字"),
    "first_finish": ("focus_completed", 1, "完成 1 次完整专注"),
    "first_inkdrop": ("focus_fruit", 1, "完成专注并收到 1 颗墨果"),
    "thousand_seed": ("word_xp", 1000, "累计新增 1,000 字"),
    "ten_thousand_forest": ("word_xp", 10000, "累计新增 10,000 字"),
    "chapter_companion": ("single_doc", 1000, "单份文档累计新增 1,000 字"),
    "two_books": ("docs_500", 2, "2 份不同文档各累计新增 500 字"),
    "gentle_goal": ("just_short_days", 1, "任一已记录日子的新增字达到所选目标的 60%，未达成当天目标"),
    "returned_ink": ("returned_docs", 1, "第 2 个不同日期继续增写同一份文档"),
    "dawn_ink": ("hour_first:5-8", 1, "5–8 点写下当天的第一段新字"),
    "morning_window": ("hour_focus:9-11", 1, "9–11 点完整完成 1 次专注"),
    "afternoon_page": ("hour_first:12-17", 1, "12–17 点写下当天的第一段新字"),
    "dusk_drop": ("hour_words:18-21", 1, "18–21 点写下新字"),
    "night_lamp": ("hour_words:22-23", 1, "22–23 点写下新字"),
    "last_page": ("hour_words:0-4", 1, "0–4 点写下新字"),
    "streak_3": ("streak", 3, "连续 3 天每天新增至少 50 字"),
    "streak_7": ("streak", 7, "连续 7 天每天新增至少 50 字"),
    "streak_14": ("streak", 14, "连续 14 天每天新增至少 50 字"),
    "streak_30": ("streak", 30, "连续 30 天每天新增至少 50 字"),
    "another_hour": ("writing_hours", 2, "2 个不同钟点各有新字记录"),
    "another_day": ("writing_days", 3, "3 个不同日期各有新字记录"),
    "first_pet": ("interactions:pet", 1, "摸头 1 次"),
    "first_handshake": ("interactions:highfive", 1, "击掌 1 次"),
    "first_errand": ("interactions:eraser", 1, "递橡皮 1 次"),
    "first_reading": ("interactions:read", 1, "陪读 1 次"),
    "first_note": ("interactions:note", 1, "给今天的精灵留 1 句话"),
    "first_reply": ("interactions:reply", 1, "回复 1 封周信"),
    "first_feed": ("interactions:feed", 1, "喂 1 次墨果"),
    "first_nap": ("interactions:nap", 1, "哄睡 1 次"),
    "first_highfive": ("day_handshakes", 2, "同一天隔着冷却完成 2 次击掌"),
    "ten_games": ("interactions:play", 10, "累计一起玩 10 次"),
    "ten_rests": ("interactions:nap", 10, "累计哄睡 10 次"),
    "ten_erasers": ("interactions:eraser", 10, "累计递橡皮 10 次"),
}

from .sprite_medals import BOOK_BY_ID, MEDALS, MEDAL_BY_ID

ACHIEVEMENTS: Tuple[Dict[str, Any], ...] = tuple({
    **item,
    "name": item["title"],
    "rank": 2 if item["book"] in ("windows", "keepsakes") else 1,
    "kind": _MEDAL_REQUIREMENTS[item["id"]][0],
    "value": _MEDAL_REQUIREMENTS[item["id"]][1],
    "condition": _MEDAL_REQUIREMENTS[item["id"]][2],
} for item in MEDALS)
ACHIEVEMENT_BY_ID: Dict[str, Dict[str, Any]] = {item["id"]: item for item in ACHIEVEMENTS}

ACCESSORIES: Tuple[Dict[str, Any], ...] = (
    {"id": "leaf_hat", "name": "叶芽帽", "desc": "信赖之后戴上的小叶子", "bond_level": 4},
    {"id": "scarf", "name": "小围巾", "desc": "羁绊之后系上的暖色围巾", "bond_level": 5},
    {"id": "star_pin", "name": "星星发卡", "desc": "羁绊之后别在耳边的星光", "bond_level": 5},
)
ACCESSORY_BY_ID: Dict[str, Dict[str, Any]] = {item["id"]: item for item in ACCESSORIES}


def clamp_bond(value: Any) -> int:
    try:
        return max(0, min(BOND_MAX, int(value or 0)))
    except (TypeError, ValueError):
        return 0


def bond_for_level(level: int) -> Dict[str, Any]:
    index = max(0, min(len(BOND_LEVELS) - 1, int(level) - 1))
    return BOND_LEVELS[index]


def unlocked_accessories(bond: Any) -> List[str]:
    level = bond_level_for(bond)["level"]
    return [item["id"] for item in ACCESSORIES if int(item["bond_level"]) <= level]


def sanitize_equipped(value: Any, bond: Any) -> str:
    text = str(value or "")
    return text if text in unlocked_accessories(bond) else ""


def bond_level_for(bond: Any) -> Dict[str, Any]:
    """把默契值翻译成等级、进度和下一级信息。"""
    points = clamp_bond(bond)
    current = BOND_LEVELS[0]
    for item in BOND_LEVELS:
        if points >= int(item["floor"]):
            current = item
        else:
            break
    index = BOND_LEVELS.index(current)
    next_item = BOND_LEVELS[index + 1] if index + 1 < len(BOND_LEVELS) else None
    floor = int(current["floor"])
    ceiling = int(next_item["floor"]) if next_item else None
    progress = 1.0 if ceiling is None else max(0.0, min(1.0, (points - floor) / max(1, ceiling - floor)))
    return {
        "level": int(current["level"]),
        "name": str(current["name"]),
        "floor": floor,
        "next": ceiling,
        "next_name": str(next_item["name"]) if next_item else "",
        "progress": progress,
        "is_max": next_item is None,
    }


def clamp_mood(value: Any) -> int:
    try:
        return max(0, min(100, int(round(float(value)))))
    except (TypeError, ValueError):
        return int(DEFAULT_MOOD)


def mood_label(mood: Any, napping: bool = False) -> str:
    if napping:
        return "安睡"
    value = clamp_mood(mood)
    if value < LOW_MOOD:
        return "犯困"
    if value >= HIGH_MOOD:
        return "开心"
    return "平静"


def mood_key(mood: Any, napping: bool = False) -> str:
    """给动画层用的心情键：sleepy / happy / calm。"""
    if napping:
        return "sleepy"
    value = clamp_mood(mood)
    if value < LOW_MOOD:
        return "sleepy"
    if value >= HIGH_MOOD:
        return "happy"
    return "calm"


def day_key(now: float) -> str:
    return datetime.fromtimestamp(now).astimezone().strftime("%Y-%m-%d")


def iso_time(now: float) -> str:
    return datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds")


def compute_streak(
    history: Iterable[Dict[str, Any]],
    today_words: int,
    now: float,
) -> Dict[str, Any]:
    """根据历史与今日新增计算连续写作天数（每天不少于 50 字）。"""
    today = datetime.fromtimestamp(now).astimezone().date()
    today_str = today.strftime("%Y-%m-%d")
    words_by_day: Dict[str, int] = {}
    for item in history:
        if not isinstance(item, dict):
            continue
        date = str(item.get("date") or "")
        if not date or date == today_str:
            continue
        try:
            words_by_day[date] = max(0, int(item.get("words", 0) or 0))
        except (TypeError, ValueError):
            continue
    today_value = max(0, int(today_words or 0))
    words_by_day[today_str] = today_value

    def qualifies(day) -> bool:
        return words_by_day.get(day.strftime("%Y-%m-%d"), 0) >= STREAK_MIN_WORDS

    today_done = qualifies(today)
    cursor = today if today_done else today - timedelta(days=1)
    current = 0
    for _ in range(3660):
        if not qualifies(cursor):
            break
        current += 1
        cursor -= timedelta(days=1)

    best = 0
    run = 0
    previous = None
    for text in sorted(words_by_day):
        day = datetime.strptime(text, "%Y-%m-%d").date()
        if words_by_day[text] < STREAK_MIN_WORDS:
            run = 0
            previous = None
            continue
        if previous is not None and day == previous + timedelta(days=1):
            run += 1
        else:
            run = 1
        best = max(best, run)
        previous = day
    return {
        "current": current,
        "best": max(best, current),
        "today_done": today_done,
        "today_words": today_value,
        "min_words": STREAK_MIN_WORDS,
    }


def daily_goal_value(value: Any) -> int:
    try:
        goal = int(value or 0)
    except (TypeError, ValueError):
        goal = DEFAULT_DAILY_GOAL
    if goal <= 0:
        return 0
    return goal if goal in DAILY_GOAL_OPTIONS else DEFAULT_DAILY_GOAL


def goal_progress(today_words: Any, goal: Any) -> Dict[str, Any]:
    words = max(0, int(today_words or 0))
    target = daily_goal_value(goal)
    if target <= 0:
        return {"enabled": False, "goal": 0, "words": words, "progress": 0.0, "done": False, "remaining": 0}
    return {
        "enabled": True,
        "goal": target,
        "words": words,
        "progress": max(0.0, min(1.0, words / target)),
        "done": words >= target,
        "remaining": max(0, target - words),
    }


def satisfied_achievements(
    data: Dict[str, Any],
    streak: Dict[str, Any],
    metrics: Dict[str, Any] | None = None,
) -> List[Dict[str, Any]]:
    """返回此刻满足条件的勋章（一次性事件看账本有没有记录，累计值看进度）。"""
    files = data.get("files") or {}
    best_doc = 0
    qualifying_docs = 0
    for entry in files.values():
        if isinstance(entry, dict):
            try:
                gain = int(entry.get("gain_words", 0) or 0)
                best_doc = max(best_doc, gain)
                qualifying_docs += int(gain >= 500)
            except (TypeError, ValueError):
                continue
    counters = data.get("counters") or {}
    moments = data.get("moments") or {}
    metrics = metrics or {}
    values: Dict[str, Any] = {
        "first_word": int(data.get("word_xp", 0) or 0),
        "word_xp": int(data.get("word_xp", 0) or 0),
        "today_words": int((data.get("today") or {}).get("word_gain", 0) or 0),
        "single_doc": best_doc,
        "one_book": best_doc,
        "docs_500": qualifying_docs,
        "streak": int(streak.get("current", 0) or 0),
        "focus_completed": sum(1 for row in data.get("focus_sessions") or [] if isinstance(row, dict) and row.get("completed")),
        "focus_fruit": sum(max(0, int(row.get("fruit_gain", 0) or 0)) for row in data.get("focus_sessions") or [] if isinstance(row, dict)),
    }
    counters = data.get("counters") or {}
    moments = data.get("moments") or {}
    values.update(metrics)
    values.update(counters)
    values.update(moments)
    unlocked = set((data.get("achievements") or {}).keys()) | set(_LEGACY_ACHIEVEMENT_IDS.keys())
    # 旧勋章 id 会被归一化成新 id；如果旧账本的 timeline 仍保留，则视为同一枚。
    legacy_to_new = _LEGACY_ACHIEVEMENT_IDS
    for old, new in legacy_to_new.items():
        if old in unlocked:
            unlocked.add(new)
    def rule_value(kind: str) -> Any:
        if kind in values:
            return values[kind]
        alias = _RULE_ALIASES.get(kind)
        if alias and alias in values:
            return values[alias]
        if ":" in kind:
            base, _, arg = kind.partition(":")
            if base in ("hour_first", "hour_words", "hour_focus") and arg:
                try:
                    lo, _, hi = arg.partition("-")
                    low = int(lo); high = int(hi or lo)
                except ValueError:
                    return 0
                return sum(1 for key, got in values.items() if key.startswith(kind + ":") and got)
        return values.get(kind, 0)

    # 同一天两人完成两次击掌：只数当日的第二次尝试，冷却由 record_interaction 强制。
    if not metrics.get("day_handshakes") and int((counters.get("interactions:highfive") or 0)) >= 2:
        values["day_handshakes"] = max(0, int((counters.get("interactions:highfive") or 0)) - 1)
    result = []
    for item in ACHIEVEMENTS:
        key = str(item["id"])
        target = int(item["value"])
        matched = key in unlocked
        if not matched and ":" in key:
            # id 不是规则 key；仍以标准化规则为准。
            pass
        kind = str(item["kind"])
        raw = rule_value(kind)
        if not matched and isinstance(raw, (int, float)) and raw >= target:
            matched = True
        if matched:
            result.append(dict(item))
    return result


def achievement_progress(
    item: Dict[str, Any],
    data: Dict[str, Any],
    metrics: Dict[str, Any],
    unlocked: bool,
) -> Dict[str, Any]:
    """给卡片一句可以直接行动的话，不把章节、日期这类一次性事件装进假进度条。"""
    if unlocked:
        return {"remaining": 0, "text": "已收进这册书页。", "current": 0, "target": 0}
    key = str(item["id"])
    kind = str(item.get("kind") or "")
    target = int(item.get("value") or 0)
    if ":" in kind:
        alias = kind
        current = int(metrics.get(alias, 4 if False else 0) or 0)
    else:
        current = int(metrics.get(kind, metrics.get(_RULE_ALIASES.get(kind, kind), 0)) or 0)
    labels = {
        "word_xp": ("累计新字", "字"),
        "today_words": ("今天的第一次落笔", "字"),
        "single_doc": ("同一份文档里的新字", "字"),
        "docs_500": ("已攒够 500 字新字的书", "本"),
        "streak": ("连续写作", "天"),
        "focus_completed": ("完整的专注", "次"),
        "interactions:play": ("一起玩", "次"),
        "interactions:nap": ("被哄睡", "次"),
        "interactions:eraser": ("递橡皮", "次"),
        "writing_days": ("已有新字的日期", "天"),
        "writing_hours": ("已有新字的钟点", "点"),
    }
    if kind in labels:
        name, unit = labels[kind]
        return {"remaining": max(0, target - current), "text": f"{name} {min(current, target)} / {target} {unit}。", "current": current, "target": target}
    if kind == "daily_checkpoints":
        return {"remaining": max(0, target - current), "text": f"今天已到 {min(current, target)} 个字数驿站，到下一个约有新字就多一枚纸角。", "current": current, "target": target}
    if kind == "just_short_days":
        goal = daily_goal_value(metrics.get("daily_goal", DEFAULT_DAILY_GOAL))
        if goal <= 0:
            return {"remaining": 1, "text": "在设置里选一个每日目标，走着走着就会遇到这一页。", "current": 0, "target": 1}
        return {"remaining": 1, "text": f"选个目标（{goal} 字）的午后，往它的六成走去；我会替你记路。", "current": 0, "target": 1}
    if kind == "day_handshakes":
        return {"remaining": max(0, target - current), "text": f"今天手掌已经碰过 {min(current, target)} 次，再隔几秒打招呼吧。", "current": current, "target": target}
    return {"remaining": 1, "text": str(item.get("desc") or ""), "current": 0, "target": 1}
