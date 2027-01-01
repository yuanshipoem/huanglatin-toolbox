"""数据模型：分类、工具条目与清单读写。

这一层只负责数据的描述与组织，不依赖任何界面代码。

两个文件各管一件事：
- `tools.json` / `user_tools.json`：清单（产品内容），只在用户改动时写；
- `state.json`：本机状态（统计、界面偏好），见 core/state.py。
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from .search import ranked_search
from .state import StateStore
from .storage import atomic_write_json, quarantine, read_json_object

# 版本号：关于面板与标题栏读取同一处，避免多处手改不一致
APP_VERSION = "1.5.16"

# 使用记录的容量上限：只留最近的明细，避免 user_tools.json 无限膨胀
ACTIVITY_LIMIT = 800
# 短于这个秒数的会话不记时长（启动失败、秒退的进程没有参考价值）
MIN_SESSION_SECONDS = 5.0


@dataclass
class ActivityReport:
    """使用记录的一次汇总结果，供界面直接渲染。"""

    launches: int = 0
    seconds: float = 0.0
    tools_used: int = 0
    daily: List[Tuple[str, int]] = field(default_factory=list)
    # (工具名, 分类名, 启动次数, 使用时长)
    top: List[Tuple[str, str, int, float]] = field(default_factory=list)
    # (时间戳, 工具名, 分类名)
    recent: List[Tuple[float, str, str]] = field(default_factory=list)


@dataclass
class Tool:
    """一个可启动的工具条目。"""

    id: str
    name: str
    description: str = ""
    path: Optional[str] = None
    args: str = ""
    icon: Optional[str] = None
    placeholder: bool = False
    category_id: str = ""
    version: str = ""      # 版本号，卡片悬浮框展示
    detail: str = ""       # 详细介绍，卡片悬浮框展示（可多行）
    favorite: bool = False  # 收藏置顶：显示时排在同分类其它工具之前
    section_id: str = ""   # 所属分栏；空字符串表示“未分栏”
    needs_confirmation: bool = False  # 从备份/清单新导入的可执行项，须本人确认一次

    @property
    def is_ready(self) -> bool:
        return bool(self.path) and Path(self.path).exists()

    @property
    def path_state(self) -> str:
        """路径三态：unbound（未绑定）/ ready（可用）/ missing（路径失效）。"""
        if not self.path:
            return "unbound"
        return "ready" if Path(self.path).exists() else "missing"

    @classmethod
    def from_dict(cls, data: Dict[str, Any], category_id: str = "") -> "Tool":
        return cls(
            id=str(data.get("id") or uuid.uuid4().hex[:10]),
            name=str(data.get("name") or "未命名工具"),
            description=str(data.get("description") or ""),
            path=data.get("path") or None,
            args=str(data.get("args") or ""),
            icon=data.get("icon") or None,
            placeholder=bool(data.get("placeholder", False)),
            category_id=category_id,
            version=str(data.get("version") or ""),
            detail=str(data.get("detail") or ""),
            favorite=bool(data.get("favorite", False)),
            section_id=str(data.get("section_id") or ""),
            needs_confirmation=bool(data.get("needs_confirmation", False)) and bool(data.get("path")),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "path": self.path,
            "args": self.args,
            "icon": self.icon,
            "placeholder": self.placeholder,
            "version": self.version,
            "detail": self.detail,
            "favorite": self.favorite,
            "section_id": self.section_id,
            "needs_confirmation": bool(self.needs_confirmation),
        }


@dataclass
class Section:
    """分类里的一个分栏（子分组），可自定义名称与说明。"""

    id: str
    name: str
    description: str = ""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Section":
        return cls(
            id=str(data.get("id") or uuid.uuid4().hex[:10]),
            name=str(data.get("name") or "未命名分栏"),
            description=str(data.get("description") or ""),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {"id": self.id, "name": self.name, "description": self.description}


@dataclass
class Category:
    """工具分类。"""

    id: str
    name: str
    icon: str = "grid"
    description: str = ""
    color: str = "blue"
    tools: List[Tool] = field(default_factory=list)
    sections: List[Section] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Category":
        category = cls(
            id=str(data.get("id") or uuid.uuid4().hex[:8]),
            name=str(data.get("name") or "未分类"),
            icon=str(data.get("icon") or "grid"),
            description=str(data.get("description") or ""),
            color=str(data.get("color") or "blue"),
        )
        category.sections = [Section.from_dict(item) for item in data.get("sections", [])]
        section_ids = {section.id for section in category.sections}
        category.tools = []
        for item in data.get("tools", []):
            tool = Tool.from_dict(item, category.id)
            if tool.section_id not in section_ids:
                tool.section_id = ""
            category.tools.append(tool)
        return category

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "icon": self.icon,
            "description": self.description,
            "color": self.color,
            "sections": [section.to_dict() for section in self.sections],
            "tools": [tool.to_dict() for tool in self.tools],
        }


class Catalog:
    """工具目录：清单读取、保存、分类与工具的增删改查。

    默认清单：data/tools.json；用户自定义结果：data/user_tools.json；
    本机状态（统计 / 界面偏好）另存 data/state.json。
    发布时只需分发 tools.json，删除 user_tools.json 即可恢复出厂状态。
    """

    def __init__(
        self,
        default_path: str | Path,
        user_path: str | Path,
        state_path: str | Path | None = None,
    ):
        self.default_path = Path(default_path)
        self.user_path = Path(user_path)
        self.state_path = Path(state_path) if state_path else self.user_path.with_name("state.json")
        self.state = StateStore(self.state_path)
        self.warnings: List[str] = list(self.state.warnings)
        self.app_name = "黄拉丁工具箱"
        self.version = 1
        self.settings: Dict[str, Any] = {}
        self.categories: List[Category] = []
        self.load()

    # ---------- 读取与保存 ----------

    def load(self) -> None:
        """按 用户清单 → 用户备份 → 默认清单 的顺序读取，坏文件留档后回退。

        以前这里是一句 json.load：user_tools.json 被写坏一次，应用就再也打不开，
        用户还得自己猜"删掉哪个文件能恢复"。现在最坏情况也只是丢自定义内容。
        """
        data = self._read_manifest()
        self.app_name = str(data.get("appName") or self.app_name)
        self.version = int(data.get("version", 1) or 1)
        self.settings = dict(data.get("settings") or {})
        self.categories = [Category.from_dict(item) for item in data.get("categories") or []]
        # 旧版把统计与界面偏好塞在 settings 里：搬去 state.json，settings 只留清单设置
        if self.state.migrate_legacy(self.settings):
            self.warnings.extend(self.state.warnings)

    def _read_manifest(self) -> Dict[str, Any]:
        """逐个候选文件尝试读取，返回第一份可用清单。"""
        candidates: List[Path] = [self.user_path, Path(str(self.user_path) + ".bak")]
        for candidate in candidates:
            payload, reason = read_json_object(candidate)
            if payload is not None and isinstance(payload.get("categories"), list):
                return payload
            if candidate == self.user_path:
                if not candidate.exists():
                    continue  # 首次运行，没有用户文件是正常的
                moved = quarantine(candidate)
                suffix = f"，已留档为 {moved.name}" if moved else ""
                self.warnings.append(f"{reason or '内容结构异常'}{suffix}，已回退到默认清单")

        payload, reason = read_json_object(self.default_path)
        if payload is not None and isinstance(payload.get("categories"), list):
            return payload
        self.warnings.append(f"默认清单不可用（{reason or '结构异常'}），已按空清单启动")
        return {"version": 1, "categories": []}

    def save(self) -> bool:
        """写回用户清单（原子写）。失败时记进 warnings，不打断正在进行的操作。"""
        payload = {
            "version": self.version,
            "appName": self.app_name,
            "settings": self.settings,
            "categories": [category.to_dict() for category in self.categories],
        }
        try:
            atomic_write_json(self.user_path, payload)
        except OSError as exc:
            self.warnings.append(f"清单保存失败：{exc}")
            return False
        return True

    def reset_to_default(self) -> None:
        for path in (self.user_path, Path(str(self.user_path) + ".bak")):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        self.load()
        # 恢复的是"出厂内容"：统计跟着旧工具一起清掉，主题/悬浮球这类偏好保留
        self.state.clear_activity()

    @property
    def is_customized(self) -> bool:
        return self.user_path.exists()

    @property
    def ui(self) -> Dict[str, Any]:
        """界面偏好（主题、悬浮球开关、悬浮球位置）——存在 state.json。"""
        return self.state.ui

    def update_ui(self, values: Dict[str, Any]) -> None:
        self.state.update_ui(values)

    @property
    def customization_locked(self) -> bool:
        """发布模式：彻底禁用自定义入口。"""
        return bool(self.settings.get("lockCustomization", False))

    @property
    def subtitle(self) -> str:
        return str(self.settings.get("subtitle", "TOOLS & RESEARCH"))

    @subtitle.setter
    def subtitle(self, value: str) -> None:
        self.settings["subtitle"] = value

    # ---------- 查询 ----------

    def category(self, category_id: str) -> Optional[Category]:
        return next((c for c in self.categories if c.id == category_id), None)

    def all_tools(self) -> Iterator[Tuple[Category, Tool]]:
        for category in self.categories:
            for tool in category.tools:
                yield category, tool

    def find_tool(self, tool_id: str) -> Optional[Tuple[Category, Tool]]:
        for category, tool in self.all_tools():
            if tool.id == tool_id:
                return category, tool
        return None

    def missing_path_tools(self) -> List[Tuple[Category, Tool]]:
        """所有「绑定了路径但文件已不存在」的工具。"""
        return [(category, tool) for category, tool in self.all_tools() if tool.path_state == "missing"]

    def search(self, keyword: str) -> List[Tuple[Category, Tool]]:
        """加权搜索：名称 > 版本 > 详情 > 描述 > 分类，并支持拼音首字母。"""
        if not keyword.strip():
            return []
        return ranked_search(self.all_tools(), keyword)

    @property
    def tool_count(self) -> int:
        return sum(len(category.tools) for category in self.categories)

    # ---------- 启动统计 ----------
    # 统计存在 state.json：usage{tool_id: {count,last,seconds}}、history（每次启动）、
    # sessions（每次使用时长）。清单文件因此不会因为"用了一次工具"而被写。

    def record_launch(self, tool_id: str, pid: int = 0) -> float:
        """记一次启动，返回时间戳。pid 用于随后统计这次使用的时长。"""
        now = time.time()
        entry = self.state.usage.setdefault(tool_id, {"count": 0, "last": 0.0, "seconds": 0.0})
        entry["count"] = int(entry.get("count", 0)) + 1
        entry["last"] = now
        history = self.state.history
        history.append({"id": tool_id, "ts": now, "pid": int(pid or 0)})
        del history[:-ACTIVITY_LIMIT]
        self.state.save()
        return now

    def record_session(self, tool_id: str, seconds: float) -> None:
        """记录一次「启动 → 退出」的持续时长。启动即失败的短会话不计。"""
        if not tool_id or seconds < MIN_SESSION_SECONDS:
            return
        now = time.time()
        entry = self.state.usage.setdefault(tool_id, {"count": 0, "last": 0.0, "seconds": 0.0})
        entry["seconds"] = float(entry.get("seconds", 0.0)) + float(seconds)
        sessions = self.state.sessions
        sessions.append({"id": tool_id, "ts": now, "sec": round(float(seconds), 1)})
        del sessions[:-ACTIVITY_LIMIT]
        self.state.save()

    def usage_entry(self, tool_id: str) -> Optional[Dict[str, Any]]:
        entry = self.state.usage.get(tool_id)
        return entry if entry else None

    def usage_count(self, tool_id: str) -> int:
        entry = self.state.usage.get(tool_id)
        return int(entry.get("count", 0)) if entry else 0

    # 使用记录时间窗
    PERIODS = {"week": 7, "month": 30, "all": 0}

    def activity_report(self, period: str = "week", days_for_chart: int = 14) -> "ActivityReport":
        """汇总某时间窗内的启动次数、使用时长、Top 5 与逐日活跃度。"""
        window_days = self.PERIODS.get(period, 7)
        now = time.time()
        since = now - window_days * 86400 if window_days else 0.0

        names: Dict[str, Tuple[str, str]] = {
            tool.id: (tool.name, category.name) for category, tool in self.all_tools()
        }
        history = [item for item in self.state.history if float(item.get("ts", 0)) >= since]
        sessions = [item for item in self.state.sessions if float(item.get("ts", 0)) >= since]

        counts: Dict[str, int] = {}
        for item in history:
            tool_id = str(item.get("id", ""))
            counts[tool_id] = counts.get(tool_id, 0) + 1
        seconds: Dict[str, float] = {}
        for item in sessions:
            tool_id = str(item.get("id", ""))
            seconds[tool_id] = seconds.get(tool_id, 0.0) + float(item.get("sec", 0) or 0)

        top_ids = sorted(
            set(counts) | set(seconds),
            key=lambda tool_id: (counts.get(tool_id, 0), seconds.get(tool_id, 0.0)),
            reverse=True,
        )[:5]
        top = [
            (
                names.get(tool_id, ("已删除的工具", ""))[0],
                names.get(tool_id, ("", ""))[1],
                counts.get(tool_id, 0),
                seconds.get(tool_id, 0.0),
            )
            for tool_id in top_ids
        ]

        # 逐日活跃度：以「今天」为最后一根柱子，往前补满 days_for_chart 天
        buckets: Dict[str, int] = {}
        for item in self.state.history:
            day = time.strftime("%Y-%m-%d", time.localtime(float(item.get("ts", 0))))
            buckets[day] = buckets.get(day, 0) + 1
        daily: List[Tuple[str, int]] = []
        for offset in range(days_for_chart - 1, -1, -1):
            day = time.strftime("%Y-%m-%d", time.localtime(now - offset * 86400))
            daily.append((day, buckets.get(day, 0)))

        # 最近动态：按时间戳取最新的 12 条并倒序，不依赖明细写入顺序
        recent = []
        for item in sorted(history, key=lambda row: float(row.get("ts", 0)), reverse=True)[:12]:
            tool_id = str(item.get("id", ""))
            name, category_name = names.get(tool_id, ("已删除的工具", ""))
            recent.append((float(item.get("ts", 0)), name, category_name))

        return ActivityReport(
            launches=len(history),
            seconds=sum(seconds.values()),
            tools_used=len(set(counts) | set(seconds)),
            daily=daily,
            top=top,
            recent=recent,
        )

    def _sorted_by_usage(self, key: str, limit: int) -> List[Tuple[Category, Tool]]:
        usage = self.state.usage
        scored = []
        for category, tool in self.all_tools():
            entry = usage.get(tool.id)
            if not entry:
                continue
            value = entry.get(key, 0)
            if value:
                scored.append((value, category, tool))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [(category, tool) for _value, category, tool in scored[:limit]]

    def recently_launched(self, limit: int = 24) -> List[Tuple[Category, Tool]]:
        """按最后启动时间倒序，最多 limit 个。"""
        return self._sorted_by_usage("last", limit)

    def most_launched(self, limit: int = 24) -> List[Tuple[Category, Tool]]:
        """按启动次数倒序，最多 limit 个。"""
        return self._sorted_by_usage("count", limit)

    # ---------- 分类增删改 ----------

    def add_category(
        self,
        name: str,
        icon: str = "grid",
        description: str = "",
        color: str = "blue",
        sections: Optional[List[Section]] = None,
    ) -> Category:
        category = Category(
            id=uuid.uuid4().hex[:10],
            name=name,
            icon=icon,
            description=description,
            color=color,
            sections=[section for section in (sections or []) if isinstance(section, Section)],
        )
        self.categories.append(category)
        self.save()
        return category

    def update_category(self, category_id: str, **changes: Any) -> Optional[Category]:
        category = self.category(category_id)
        if category is None:
            return None
        for key, value in changes.items():
            if key == "sections":
                category.sections = [
                    section if isinstance(section, Section) else Section.from_dict(section)
                    for section in value
                    if isinstance(section, (Section, dict))
                ]
                valid = {section.id for section in category.sections}
                for tool in category.tools:
                    if tool.section_id not in valid:
                        tool.section_id = ""
            elif hasattr(category, key) and key != "tools":
                setattr(category, key, value)
        self.save()
        return category

    def add_section(self, category_id: str, name: str, description: str = "") -> Optional[Section]:
        category = self.category(category_id)
        if category is None:
            return None
        section = Section(id=uuid.uuid4().hex[:10], name=name.strip() or "未命名分栏", description=description)
        category.sections.append(section)
        self.save()
        return section

    def update_section(self, category_id: str, section_id: str, **changes: Any) -> Optional[Section]:
        category = self.category(category_id)
        if category is None:
            return None
        section = next((item for item in category.sections if item.id == section_id), None)
        if section is None:
            return None
        for key, value in changes.items():
            if key in ("name", "description"):
                setattr(section, key, value)
        self.save()
        return section

    def remove_section(self, category_id: str, section_id: str) -> bool:
        category = self.category(category_id)
        if category is None:
            return False
        if not any(section.id == section_id for section in category.sections):
            return False
        category.sections = [section for section in category.sections if section.id != section_id]
        for tool in category.tools:
            if tool.section_id == section_id:
                tool.section_id = ""
        self.save()
        return True

    def move_section(self, category_id: str, section_id: str, delta: int) -> bool:
        category = self.category(category_id)
        if category is None:
            return False
        for index, section in enumerate(category.sections):
            if section.id != section_id:
                continue
            target = index + delta
            if target < 0 or target >= len(category.sections):
                return False
            category.sections[index], category.sections[target] = (
                category.sections[target],
                category.sections[index],
            )
            self.save()
            return True
        return False

    def remove_category(self, category_id: str) -> bool:
        category = self.category(category_id)
        if category is None:
            return False
        self.categories.remove(category)
        self.save()
        return True

    def move_category(self, category_id: str, delta: int) -> bool:
        for index, category in enumerate(self.categories):
            if category.id != category_id:
                continue
            target = index + delta
            if target < 0 or target >= len(self.categories):
                return False
            self.categories[index], self.categories[target] = (
                self.categories[target],
                self.categories[index],
            )
            self.save()
            return True
        return False

    def move_category_to(self, category_id: str, target_id: str, after: bool = False) -> bool:
        """拖拽排序：把分类插到目标分类前 / 后。"""
        if category_id == target_id:
            return False
        source = self.category(category_id)
        target = self.category(target_id)
        if source is None or target is None:
            return False
        self.categories.remove(source)
        target_index = self.categories.index(target)
        self.categories.insert(target_index + (1 if after else 0), source)
        self.save()
        return True

    # ---------- 工具增删改 ----------

    def add_tool(self, category_id: str, tool: Tool) -> None:
        category = self.category(category_id)
        if category is None:
            raise KeyError(f"未知分类: {category_id}")
        tool.category_id = category.id
        category.tools.append(tool)
        self.save()

    def update_tool(self, tool_id: str, **changes: Any) -> Optional[Tool]:
        found = self.find_tool(tool_id)
        if found is None:
            return None
        _category, tool = found
        for key, value in changes.items():
            if hasattr(tool, key):
                setattr(tool, key, value)
        self.save()
        return tool

    def remove_tool(self, tool_id: str) -> bool:
        for category in self.categories:
            for index, tool in enumerate(category.tools):
                if tool.id == tool_id:
                    category.tools.pop(index)
                    self.save()
                    return True
        return False

    def move_tool(self, tool_id: str, delta: int) -> bool:
        found = self.find_tool(tool_id)
        if found is None:
            return False
        category, tool = found
        index = category.tools.index(tool)
        target = index + delta
        if target < 0 or target >= len(category.tools):
            return False
        category.tools[index], category.tools[target] = category.tools[target], category.tools[index]
        self.save()
        return True

    def move_tool_to(self, tool_id: str, target_id: str, after: bool = False) -> bool:
        """拖拽排序：把工具插到目标工具前 / 后（目标可在另一分类）。"""
        if tool_id == target_id:
            return False
        found = self.find_tool(tool_id)
        target_found = self.find_tool(target_id)
        if found is None or target_found is None:
            return False
        category, tool = found
        target_category, target = target_found
        snapshot = self.export_layout()
        category.tools.remove(tool)
        target_index = target_category.tools.index(target)
        target_category.tools.insert(target_index + (1 if after else 0), tool)
        # 跨分类时分类与分栏都要跟着目标走；分栏分类里把工具拖到另一栏
        # 的卡片上，也顺手归入那一栏。
        tool.category_id = target_category.id
        if target_category.sections:
            tool.section_id = target.section_id
        elif target_category is not category or category.sections:
            tool.section_id = ""
        if not self.save():
            self.restore_layout(snapshot)
            return False
        return True

    def export_layout(self) -> Dict[str, Any]:
        """轻量快照：保留现有 JSON 字段，用于一次编辑会话内撤销。"""
        return {
            "appName": self.app_name,
            "subtitle": self.subtitle,
            "version": self.version,
            "settings": dict(self.settings),
            "categories": [cat.to_dict() for cat in self.categories],
        }

    def restore_layout(self, snapshot: Dict[str, Any]) -> bool:
        """仅用于本会话撤销到先前状态；不读取外部文件。"""
        if not isinstance(snapshot, dict):
            return False
        raw_categories = snapshot.get("categories")
        if not isinstance(raw_categories, list):
            return False
        categories = []
        for raw in raw_categories:
            if not isinstance(raw, dict):
                return False
            category = Category.from_dict(raw)
            if len({tool.id for tool in category.tools}) != len(category.tools):
                return False
            for tool in category.tools:
                tool.category_id = category.id
            categories.append(category)
        if len({category.id for category in categories}) != len(categories):
            return False
        state = (
            self.app_name, self.subtitle, self.version,
            dict(self.settings), list(self.categories),
        )
        previous_file = self.user_path.read_bytes() if self.user_path.exists() else None
        self.app_name = str(snapshot.get("appName", ""))
        self.subtitle = str(snapshot.get("subtitle", ""))
        self.version = int(snapshot.get("version", self.version) or self.version)
        settings = snapshot.get("settings")
        if isinstance(settings, dict):
            self.settings = dict(settings)
        self.categories = categories
        try:
            if not self.save():
                raise OSError("layout restore could not be saved")
        except OSError:
            self.app_name, self.subtitle, self.version, self.settings, self.categories = state
            raise
        return True

    def place_tool(
        self, tool_id: str, target_category_id: str, section_id: str = "",
        before_id: Optional[str] = None,
    ) -> Optional[Tool]:
        """移动或重排工具；跨分类清空失效分栏，目标为空时保留本分类原分栏。"""
        found = self.find_tool(tool_id)
        target = self.category(target_category_id)
        if found is None or target is None or tool_id == before_id:
            return None
        category, tool = found
        if before_id is not None and self.find_tool(before_id) is None:
            return None
        valid = {item.id for item in target.sections}
        section = section_id if section_id in valid else ""
        if category is target:
            if section_id == "" and tool.section_id in valid:
                section = tool.section_id
            elif section_id and not valid:
                return None
        if (
            category is target
            and tool.section_id == section
            and before_id is None
            and target.tools[-1] is tool
        ):
            return None
        category.tools.remove(tool)
        index = next(
            (i for i, item in enumerate(target.tools) if item.id == before_id),
            len(target.tools),
        )
        target.tools.insert(index, tool)
        tool.category_id = target.id
        tool.section_id = section
        self.save()
        return tool

    def move_tool_to_category(
        self, tool_id: str, target_category_id: str, section_id: str = ""
    ) -> bool:
        """把工具放进另一个分类的末尾（拖到左侧分类按钮 / 空分栏上）。"""
        found = self.find_tool(tool_id)
        target = self.category(target_category_id)
        if found is None or target is None:
            return False
        category, tool = found
        if category is target:
            return False
        valid_sections = {section.id for section in target.sections}
        snapshot = self.export_layout()
        category.tools.remove(tool)
        tool.category_id = target.id
        tool.section_id = section_id if section_id in valid_sections else ""
        target.tools.append(tool)
        if not self.save():
            self.restore_layout(snapshot)
            return False
        return True

    def move_tool_to_section(
        self, tool_id: str, target_category_id: str, section_id: str
    ) -> bool:
        """把工具放进指定分类 / 分栏的末尾；同分类同栏时不变。"""
        found = self.find_tool(tool_id)
        target = self.category(target_category_id)
        if found is None or target is None:
            return False
        category, tool = found
        valid_sections = {section.id for section in target.sections}
        target_section = section_id if section_id in valid_sections else ""
        if category is target and tool.section_id == target_section:
            return False
        snapshot = self.export_layout()
        category.tools.remove(tool)
        tool.category_id = target.id
        tool.section_id = target_section
        target.tools.append(tool)
        if not self.save():
            self.restore_layout(snapshot)
            return False
        return True
