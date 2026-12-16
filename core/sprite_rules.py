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

ACHIEVEMENTS: Tuple[Dict[str, Any], ...] = (
    {"id": "first_word", "title": "初次落笔", "desc": "写下第一段新文字", "kind": "word_xp", "value": 1},
    {"id": "thousand_words", "title": "千字小树", "desc": "累计写作 1,000 字", "kind": "word_xp", "value": 1000},
    {"id": "ten_thousand_words", "title": "万字森林", "desc": "累计写作 10,000 字", "kind": "word_xp", "value": 10000},
    {"id": "one_book", "title": "一本书的朋友", "desc": "单份文档累计新增 1,000 字", "kind": "single_doc", "value": 1000},
    {"id": "streak_3", "title": "三日不断", "desc": "连续 3 天写作不少于 50 字", "kind": "streak", "value": 3},
    {"id": "streak_7", "title": "七日笔耕", "desc": "连续 7 天写作不少于 50 字", "kind": "streak", "value": 7},
    {"id": "streak_14", "title": "半月成章", "desc": "连续 14 天写作不少于 50 字", "kind": "streak", "value": 14},
    {"id": "streak_30", "title": "满月长篇", "desc": "连续 30 天写作不少于 50 字", "kind": "streak", "value": 30},
)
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
) -> List[Dict[str, Any]]:
    """返回此刻满足条件的成就定义（不关心是否已经发过）。"""
    files = data.get("files") or {}
    best_doc = 0
    for entry in files.values():
        if isinstance(entry, dict):
            try:
                best_doc = max(best_doc, int(entry.get("gain_words", 0) or 0))
            except (TypeError, ValueError):
                continue
    values = {
        "word_xp": int(data.get("word_xp", 0) or 0),
        "single_doc": best_doc,
        "streak": int(streak.get("current", 0) or 0),
    }
    result = []
    for item in ACHIEVEMENTS:
        if values.get(str(item["kind"]), 0) >= int(item["value"]):
            result.append(dict(item))
    return result
