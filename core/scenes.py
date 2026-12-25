"""场景与定时：把几次手动操作按顺序收成一键动作，数据独立落盘。

这里只负责数据、校验和“此刻该不该触发”；真正打开工具、写专注状态和发通知
交给界面层。时间一律用运行机器的本地时间，不引入时区换算或补跑机制。
"""

from __future__ import annotations

import copy
import re
import threading
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .storage import atomic_write_json, read_json_object

SCENES_VERSION = 1
ACTION_KINDS = ("launch_tool", "open_file", "open_folder", "start_focus", "notify")
FOCUS_MINUTES = (25, 45, 60)
MAX_SCENES = 100
MAX_ACTIONS = 12
MAX_AUTOMATIONS = 200
MAX_DELAY_SECONDS = 30
WEEKDAY_LABELS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
SCENE_ICONS = (
    "layers", "star", "flask", "edit", "chart", "book", "book-open", "code",
    "bolt", "wrench", "grid", "info", "folder", "monitor", "network", "heart",
    "chip", "gear", "refresh", "atom", "clock",
)
SCENE_COLORS = (
    "blue", "indigo", "violet", "teal", "amber", "orange", "green", "cyan",
    "slate", "rose",
)
LAST_STATUSES = ("", "success", "partial", "failed", "skipped", "missed")
_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


class SceneStoreError(RuntimeError):
    """场景文件无法保存；调用方可据此提示并保留内存里的编辑。"""


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def _now_text() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def normalize_time(value: Any) -> str:
    text = str(value or "").strip()
    found = _TIME_RE.match(text)
    if not found:
        raise ValueError("定时时间需写成 HH:MM，例如 08:30")
    return f"{int(found.group(1)):02d}:{found.group(2)}"


def normalize_weekdays(values: Iterable[Any]) -> Tuple[int, ...]:
    try:
        days = sorted(
            {
                int(day)
                for day in values
                if not isinstance(day, bool) and isinstance(day, int) and 0 <= day <= 6
            }
        )
    except TypeError as exc:
        raise ValueError("定时任务至少选择一天") from exc
    if not days:
        raise ValueError("定时任务至少选择一天")
    return tuple(days)


def normalize_icon(value: Any) -> str:
    icon = str(value or "").strip().lower()
    return icon if icon in SCENE_ICONS else "layers"


def normalize_color(value: Any) -> str:
    color = str(value or "").strip().lower()
    return color if color in SCENE_COLORS else "orange"


@dataclass
class SceneAction:
    kind: str
    delay_seconds: int = 0
    tool_id: str = ""
    tool_name: str = ""
    path: str = ""
    minutes: int = 25
    text: str = ""
    id: str = field(default_factory=lambda: _new_id("act"))

    @classmethod
    def from_dict(cls, raw: Any, *, strict: bool = True) -> "SceneAction":
        if not isinstance(raw, dict):
            raise ValueError("动作格式异常")
        kind = str(raw.get("kind") or "").strip()
        if kind not in ACTION_KINDS:
            raise ValueError("未知的动作类型")
        delay = _as_int(raw.get("delay_seconds"), 0)
        if strict and not 0 <= delay <= MAX_DELAY_SECONDS:
            raise ValueError(f"动作开始前的等待需在 0–{MAX_DELAY_SECONDS} 秒之间")
        action = cls(
            kind=kind,
            delay_seconds=max(0, min(MAX_DELAY_SECONDS, delay)),
            tool_id=str(raw.get("tool_id") or "").strip()[:100],
            tool_name=str(raw.get("tool_name") or "").strip()[:80],
            path=str(raw.get("path") or "").strip()[:1000],
            minutes=max(1, min(180, _as_int(raw.get("minutes"), 25))),
            text=str(raw.get("text") or "").strip()[:500],
            id=str(raw.get("id") or "").strip()[:48] or _new_id("act"),
        )
        if strict:
            if kind == "launch_tool" and not action.tool_id:
                raise ValueError("请为「启动工具」选择要打开的工具")
            if kind in ("open_file", "open_folder") and not action.path:
                raise ValueError("请选择要打开的文件或文件夹")
            if kind == "notify" and not action.text:
                raise ValueError("请填写提醒内容")
        return action

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "delay_seconds": self.delay_seconds,
            "tool_id": self.tool_id,
            "tool_name": self.tool_name,
            "path": self.path,
            "minutes": self.minutes,
            "text": self.text,
        }


@dataclass
class Scene:
    name: str
    description: str = ""
    actions: List[SceneAction] = field(default_factory=list)
    icon: str = "layers"
    color: str = "orange"
    id: str = field(default_factory=lambda: _new_id("scene"))
    created_at: str = field(default_factory=_now_text)
    updated_at: str = field(default_factory=_now_text)

    @classmethod
    def from_dict(cls, raw: Any, *, strict: bool = True) -> "Scene":
        if not isinstance(raw, dict):
            raise ValueError("场景格式异常")
        name = str(raw.get("name") or "").strip()[:60]
        if strict and not name:
            raise ValueError("请填写场景名称")
        raw_actions = raw.get("actions")
        if not isinstance(raw_actions, list):
            raise ValueError("场景动作格式异常")
        actions: List[SceneAction] = []
        for item in raw_actions[:MAX_ACTIONS]:
            try:
                actions.append(SceneAction.from_dict(item, strict=strict))
            except ValueError:
                if strict:
                    raise
        if strict and not actions:
            raise ValueError("一个场景至少需要一个动作")
        return cls(
            id=str(raw.get("id") or "").strip()[:48] or _new_id("scene"),
            name=name,
            description=str(raw.get("description") or "").strip()[:200],
            actions=actions,
            icon=normalize_icon(raw.get("icon")),
            color=normalize_color(raw.get("color")),
            created_at=str(raw.get("created_at") or _now_text()),
            updated_at=str(raw.get("updated_at") or _now_text()),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "actions": [action.to_dict() for action in self.actions],
            "icon": self.icon,
            "color": self.color,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass
class Automation:
    name: str
    scene_id: str
    time_hhmm: str
    weekdays: Tuple[int, ...]
    enabled: bool = True
    id: str = field(default_factory=lambda: _new_id("auto"))
    last_fired_on: str = ""
    last_status: str = ""
    last_message: str = ""
    last_result_at: str = ""
    created_at: str = field(default_factory=_now_text)
    updated_at: str = field(default_factory=_now_text)

    @classmethod
    def from_dict(cls, raw: Any, *, strict: bool = True) -> "Automation":
        if not isinstance(raw, dict):
            raise ValueError("定时任务格式异常")
        name = str(raw.get("name") or "").strip()[:60]
        scene_id = str(raw.get("scene_id") or "").strip()
        if strict and (not name or not scene_id):
            raise ValueError("定时任务需要名称和关联的场景")
        weekdays = normalize_weekdays(raw.get("weekdays") or [])
        return cls(
            id=str(raw.get("id") or "").strip()[:48] or _new_id("auto"),
            name=name,
            scene_id=scene_id,
            time_hhmm=normalize_time(raw.get("time_hhmm") or raw.get("time") or ""),
            weekdays=weekdays,
            enabled=bool(raw.get("enabled", True)),
            last_fired_on=str(raw.get("last_fired_on") or ""),
            last_status=(
                str(raw.get("last_status") or "")
                if str(raw.get("last_status") or "") in LAST_STATUSES
                else ""
            ),
            last_message=str(raw.get("last_message") or "").strip()[:200],
            last_result_at=str(raw.get("last_result_at") or ""),
            created_at=str(raw.get("created_at") or _now_text()),
            updated_at=str(raw.get("updated_at") or _now_text()),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "scene_id": self.scene_id,
            "time_hhmm": self.time_hhmm,
            "weekdays": list(self.weekdays),
            "enabled": self.enabled,
            "last_fired_on": self.last_fired_on,
            "last_status": self.last_status,
            "last_message": self.last_message,
            "last_result_at": self.last_result_at,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @property
    def schedule_text(self) -> str:
        days = list(self.weekdays)
        if days == [0, 1, 2, 3, 4]:
            day_text = "工作日"
        elif days == [0, 1, 2, 3, 4, 5, 6]:
            day_text = "每天"
        elif len(days) == 2 and days == [5, 6]:
            day_text = "周末"
        else:
            day_text = "、".join(WEEKDAY_LABELS[day] for day in days)
        return f"{day_text} {self.time_hhmm}"


def due_automations(automations: Iterable[Automation], now: datetime) -> List[Automation]:
    """当前这一分钟应触发的任务；不补跑错过的时间，同一天只触发一次。"""
    today = now.date().isoformat()
    minute = f"{now.hour:02d}:{now.minute:02d}"
    weekday = now.weekday()
    due: List[Automation] = []
    for item in automations:
        if (
            item.enabled
            and item.scene_id
            and item.time_hhmm == minute
            and weekday in item.weekdays
            and item.last_fired_on != today
        ):
            due.append(item)
    return due


def next_run_at(item: Automation, now: datetime) -> Optional[datetime]:
    """下一条严格晚于 now 的计划时间；停用或没有可用星期时返回 None。"""
    if not item.enabled or not item.weekdays:
        return None
    try:
        parsed = time.fromisoformat(normalize_time(item.time_hhmm))
    except ValueError:
        return None
    for offset in range(8):
        day = now.date() + timedelta(days=offset)
        if day.weekday() not in item.weekdays:
            continue
        candidate = datetime.combine(day, parsed)
        if candidate > now:
            return candidate
    return None


def next_run_text(item: Automation, now: Optional[datetime] = None) -> str:
    """给卡片直接显示的下次触发说明，不假装暂停或失效的规则还会运行。"""
    if not item.enabled:
        return "已暂停，不会自动运行"
    current = now or datetime.now()
    candidate = next_run_at(item, current)
    if candidate is None:
        return "暂无下次触发"
    delta_days = (candidate.date() - current.date()).days
    if delta_days == 0:
        prefix = "今天"
    elif delta_days == 1:
        prefix = "明天"
    elif delta_days < 7:
        prefix = WEEKDAY_LABELS[candidate.weekday()]
    else:
        prefix = f"{candidate.month}月{candidate.day}日"
    return f"{prefix} {candidate:%H:%M}"


def missed_triggers(
    automations: Iterable[Automation], since: datetime, now: datetime
) -> List[Tuple[Automation, datetime]]:
    """计算(since, now]之间本应触发、但运行时钟曾中断的计划。

    调用方只在检测到系统睡眠或卡顿时调用；普通启动不会拿它补历史，
    当前分钟的正常触发仍由 due_automations 负责。
    """
    if now <= since:
        return []
    found: List[Tuple[Automation, datetime]] = []
    # 当前这一分钟交给 due_automations 正常触发（并经过专注/忙碌检查），
    # 这里只认已经过去的分钟，免得分秒级重启把当次任务误记成“已错过”。
    current_minute = now.replace(second=0, microsecond=0)
    day_count = min((now.date() - since.date()).days + 1, 366)
    for item in automations:
        if not item.enabled or not item.scene_id or not item.weekdays:
            continue
        try:
            parsed = time.fromisoformat(normalize_time(item.time_hhmm))
        except ValueError:
            continue
        last_day = item.last_fired_on
        for offset in range(day_count):
            day: date = since.date() + timedelta(days=offset)
            if day.weekday() not in item.weekdays:
                continue
            candidate = datetime.combine(day, parsed)
            if since < candidate < current_minute and last_day != day.isoformat():
                found.append((item, candidate))
    found.sort(key=lambda pair: (pair[1], pair[0].id))
    return found


class SceneStore:
    """场景与定时的唯一数据源；每次修改原子写入 scenes.json。"""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.scenes: List[Scene] = []
        self.automations: List[Automation] = []
        self.warnings: List[str] = []
        self.read_only_reason: Optional[str] = None
        self._lock = threading.RLock()
        self._load()

    def _protect(self, reason: str) -> None:
        """读入的数据不完整时锁住写入，保留原文件给用户修复或另作备份。"""
        self.read_only_reason = reason
        if reason not in self.warnings:
            self.warnings.append(reason)

    def _load(self) -> None:
        raw, error = read_json_object(self.path)
        if raw is None:
            if error and "不存在" not in error:
                self._protect(
                    f"场景数据无法读取，已保留 {self.path.name} 原文件并设为只读：{error}"
                )
            return
        if raw.get("version") != SCENES_VERSION:
            self._protect("场景文件的版本暂不支持，原文件已保留并设为只读")
            return
        raw_scenes = raw.get("scenes", [])
        raw_automations = raw.get("automations", [])
        structural: List[str] = []
        if not isinstance(raw_scenes, list):
            structural.append("场景列表格式异常")
            raw_scenes = []
        if not isinstance(raw_automations, list):
            structural.append("定时任务列表格式异常")
            raw_automations = []
        skipped = max(0, len(raw_scenes) - MAX_SCENES) + max(
            0, len(raw_automations) - MAX_AUTOMATIONS
        )
        scenes: List[Scene] = []
        seen_scene_ids = set()
        for item in raw_scenes[:MAX_SCENES]:
            raw_actions = item.get("actions") if isinstance(item, dict) else None
            if isinstance(raw_actions, list) and len(raw_actions) > MAX_ACTIONS:
                skipped += 1
                continue
            try:
                scene = Scene.from_dict(item, strict=True)
            except (ValueError, TypeError, KeyError):
                skipped += 1
                continue
            if scene.id in seen_scene_ids:
                skipped += 1
                continue
            seen_scene_ids.add(scene.id)
            scenes.append(scene)
        automations: List[Automation] = []
        seen_auto_ids = set()
        for item in raw_automations[:MAX_AUTOMATIONS]:
            try:
                automation = Automation.from_dict(item, strict=True)
            except (ValueError, TypeError, KeyError):
                skipped += 1
                continue
            if (
                automation.scene_id not in seen_scene_ids
                or automation.id in seen_auto_ids
            ):
                skipped += 1
                continue
            seen_auto_ids.add(automation.id)
            automations.append(automation)
        self.scenes = scenes
        self.automations = automations
        if structural or skipped:
            detail = "、".join(structural) if structural else f"有 {skipped} 条记录无法识别、重复或超出上限"
            self._protect(
                f"场景文件含{detail}，已保留原文件并设为只读；请先备份或修复 {self.path.name}"
            )

    def _save(self) -> None:
        if self.read_only_reason:
            raise SceneStoreError(self.read_only_reason)
        payload = {
            "version": SCENES_VERSION,
            "scenes": [scene.to_dict() for scene in self.scenes],
            "automations": [item.to_dict() for item in self.automations],
        }
        try:
            atomic_write_json(self.path, payload)
        except OSError as exc:
            raise SceneStoreError(f"场景数据暂时无法保存：{exc}") from exc

    def _restore(self, scenes: List[Scene], automations: List[Automation]) -> None:
        self.scenes = scenes
        self.automations = automations

    def _commit(self, before_scenes: List[Scene], before_automations: List[Automation]) -> None:
        try:
            self._save()
        except SceneStoreError:
            self._restore(before_scenes, before_automations)
            raise

    def scene(self, scene_id: str) -> Optional[Scene]:
        return next((scene for scene in self.scenes if scene.id == scene_id), None)

    def automation(self, automation_id: str) -> Optional[Automation]:
        return next((item for item in self.automations if item.id == automation_id), None)

    def automations_for(self, scene_id: str) -> List[Automation]:
        return [item for item in self.automations if item.scene_id == scene_id]

    def add_scene(
        self,
        name: str,
        description: str = "",
        actions: Optional[Iterable[SceneAction]] = None,
        icon: str = "layers",
        color: str = "orange",
    ) -> Scene:
        with self._lock:
            if len(self.scenes) >= MAX_SCENES:
                raise ValueError(f"最多保存 {MAX_SCENES} 个场景")
            cleaned = [SceneAction.from_dict(item.to_dict()) for item in (actions or [])][:MAX_ACTIONS]
            if not cleaned:
                raise ValueError("一个场景至少需要一个动作")
            scene = Scene(
                name=str(name).strip()[:60],
                description=str(description).strip()[:200],
                actions=cleaned,
                icon=normalize_icon(icon),
                color=normalize_color(color),
            )
            if not scene.name:
                raise ValueError("请填写场景名称")
            before_s = copy.deepcopy(self.scenes)
            before_a = copy.deepcopy(self.automations)
            self.scenes.append(scene)
            self._commit(before_s, before_a)
            return scene

    def update_scene(
        self,
        scene_id: str,
        name: str,
        description: str,
        actions: Iterable[SceneAction],
        icon: Optional[str] = None,
        color: Optional[str] = None,
    ) -> Scene:
        with self._lock:
            scene = self.scene(scene_id)
            if scene is None:
                raise ValueError("场景已经不存在")
            cleaned = [SceneAction.from_dict(item.to_dict()) for item in actions][:MAX_ACTIONS]
            if not cleaned:
                raise ValueError("一个场景至少需要一个动作")
            name = str(name).strip()[:60]
            if not name:
                raise ValueError("请填写场景名称")
            before_s = copy.deepcopy(self.scenes)
            before_a = copy.deepcopy(self.automations)
            scene.name = name
            scene.description = str(description).strip()[:200]
            scene.actions = cleaned
            if icon is not None:
                scene.icon = normalize_icon(icon)
            if color is not None:
                scene.color = normalize_color(color)
            scene.updated_at = _now_text()
            self._commit(before_s, before_a)
            return scene

    def duplicate_scene(self, scene_id: str) -> Scene:
        """复制场景与动作；副本插在原场景之后，不复制它绑定的定时任务。"""
        with self._lock:
            if len(self.scenes) >= MAX_SCENES:
                raise ValueError(f"最多保存 {MAX_SCENES} 个场景")
            index = next((i for i, scene in enumerate(self.scenes) if scene.id == scene_id), -1)
            if index < 0:
                raise ValueError("场景已经不存在")
            source = self.scenes[index]
            if not source.actions:
                raise ValueError("这个场景还没有动作，请先编辑后再复制")
            suffix = " 副本"
            clone = Scene.from_dict(source.to_dict(), strict=False)
            clone.name = (source.name[: 60 - len(suffix)] + suffix).strip()
            clone.id = _new_id("scene")
            clone.created_at = _now_text()
            clone.updated_at = clone.created_at
            for action in clone.actions:
                action.id = _new_id("act")
            before_s = copy.deepcopy(self.scenes)
            before_a = copy.deepcopy(self.automations)
            self.scenes.insert(index + 1, clone)
            self._commit(before_s, before_a)
            return clone

    def delete_scene(self, scene_id: str) -> Tuple[bool, int]:
        """删除场景及绑定它的定时，返回（是否删除，连带删除的定时数）。"""
        with self._lock:
            if self.scene(scene_id) is None:
                return False, 0
            before_s = copy.deepcopy(self.scenes)
            before_a = copy.deepcopy(self.automations)
            removed_auto = len(self.automations_for(scene_id))
            self.scenes = [scene for scene in self.scenes if scene.id != scene_id]
            self.automations = [item for item in self.automations if item.scene_id != scene_id]
            self._commit(before_s, before_a)
            return True, removed_auto

    def move_scene(self, scene_id: str, offset: int) -> bool:
        with self._lock:
            index = next((i for i, scene in enumerate(self.scenes) if scene.id == scene_id), -1)
            target = index + int(offset)
            if index < 0 or target < 0 or target >= len(self.scenes):
                return False
            before_s = copy.deepcopy(self.scenes)
            before_a = copy.deepcopy(self.automations)
            self.scenes[index], self.scenes[target] = self.scenes[target], self.scenes[index]
            try:
                self._commit(before_s, before_a)
            except SceneStoreError:
                return False
            return True

    def add_automation(
        self,
        name: str,
        scene_id: str,
        time_hhmm: str,
        weekdays: Iterable[int],
        enabled: bool = True,
    ) -> Automation:
        with self._lock:
            if len(self.automations) >= MAX_AUTOMATIONS:
                raise ValueError(f"最多保存 {MAX_AUTOMATIONS} 个定时任务")
            if self.scene(scene_id) is None:
                raise ValueError("请选择已存在的场景")
            clean_name = str(name).strip()[:60] or "定时场景"
            item = Automation(
                name=clean_name,
                scene_id=scene_id,
                time_hhmm=normalize_time(time_hhmm),
                weekdays=normalize_weekdays(weekdays),
                enabled=bool(enabled),
            )
            before_s = copy.deepcopy(self.scenes)
            before_a = copy.deepcopy(self.automations)
            self.automations.append(item)
            self._commit(before_s, before_a)
            return item

    def update_automation(
        self,
        automation_id: str,
        name: str,
        scene_id: str,
        time_hhmm: str,
        weekdays: Iterable[int],
        enabled: bool,
    ) -> Automation:
        with self._lock:
            item = self.automation(automation_id)
            if item is None:
                raise ValueError("定时任务已经不存在")
            if self.scene(scene_id) is None:
                raise ValueError("请选择已存在的场景")
            parsed_time = normalize_time(time_hhmm)
            parsed_days = normalize_weekdays(weekdays)
            before_s = copy.deepcopy(self.scenes)
            before_a = copy.deepcopy(self.automations)
            item.name = str(name).strip()[:60] or "定时场景"
            item.scene_id = scene_id
            item.time_hhmm = parsed_time
            item.weekdays = parsed_days
            item.enabled = bool(enabled)
            item.updated_at = _now_text()
            # 改到另一个时刻后，当天的新时刻仍应有机会触发。
            item.last_fired_on = ""
            self._commit(before_s, before_a)
            return item

    def set_automation_enabled(self, automation_id: str, enabled: bool) -> bool:
        with self._lock:
            item = self.automation(automation_id)
            if item is None:
                return False
            before_s = copy.deepcopy(self.scenes)
            before_a = copy.deepcopy(self.automations)
            item.enabled = bool(enabled)
            item.updated_at = _now_text()
            if enabled:
                # 停用后当天重新开启，不应被上一次的已触发记录压住。
                item.last_fired_on = ""
            try:
                self._commit(before_s, before_a)
            except SceneStoreError:
                return False
            return True

    def delete_automation(self, automation_id: str) -> bool:
        with self._lock:
            item = self.automation(automation_id)
            if item is None:
                return False
            before_s = copy.deepcopy(self.scenes)
            before_a = copy.deepcopy(self.automations)
            self.automations.remove(item)
            try:
                self._commit(before_s, before_a)
            except SceneStoreError:
                return False
            return True

    def mark_fired(self, automation_id: str, now: datetime) -> bool:
        """先记下今天的触发，即使随后跳过或失败也不会在同一分钟反复重入。"""
        with self._lock:
            item = self.automation(automation_id)
            if item is None:
                return False
            before_s = copy.deepcopy(self.scenes)
            before_a = copy.deepcopy(self.automations)
            item.last_fired_on = now.date().isoformat()
            try:
                self._save()
            except SceneStoreError:
                self._restore(before_s, before_a)
                return False
            return True

    def record_result(
        self,
        automation_id: str,
        status: str,
        message: str = "",
        when: Optional[datetime] = None,
    ) -> bool:
        """保存最近一次定时执行/跳过结果；失败时回滚内存，不挡住报告。"""
        if status not in LAST_STATUSES:
            status = ""
        with self._lock:
            item = self.automation(automation_id)
            if item is None:
                return False
            before_s = copy.deepcopy(self.scenes)
            before_a = copy.deepcopy(self.automations)
            item.last_status = status
            item.last_message = str(message or "").strip()[:200]
            item.last_result_at = (when or datetime.now()).strftime("%Y-%m-%d %H:%M")
            try:
                self._save()
            except SceneStoreError:
                self._restore(before_s, before_a)
                return False
            return True

    def snapshot_payload(self) -> Dict[str, Any]:
        """备份/诊断用；返回独立副本，不暴露内部可变对象。"""
        return {"version": SCENES_VERSION, "scenes": [scene.to_dict() for scene in self.scenes], "automations": [item.to_dict() for item in self.automations]}
