"""本机运行状态：使用统计、活动明细、界面偏好。

为什么和清单分开存：
`tools.json` / `user_tools.json` 是"产品内容"（有哪些分类、哪个工具），
`state.json` 是"这台机器上发生过什么"（启动了几次、主题是深是浅）。

以前两者混在一个文件里，带来两个实际问题：
1. 清单只要被读过一次（记录启动就会 save 全量目录），就生成一份完整副本，
   之后发布新版 tools.json 再也进不来；
2. 统计写入频繁，一旦写坏，连分类和工具一起丢掉。

拆开之后，清单文件只在"用户真的改了内容"时才写，状态文件坏了顶多丢统计。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from .storage import atomic_write_json, read_json_object

# 状态文件里允许出现的键；其余内容（旧版本混进来的）在迁移时丢弃
STATE_KEYS = ("ui", "usage", "history", "sessions")


class StateStore:
    """状态文件的读写与旧数据迁移。"""

    _DEFAULTS: Dict[str, Any] = {"ui": {}, "usage": {}, "history": [], "sessions": []}

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.data: Dict[str, Any] = {}
        self.warnings: List[str] = []
        self.load()

    # ---------- 读写 ----------

    def load(self) -> None:
        payload, reason = read_json_object(self.path)
        if payload is not None:
            self.data = {key: payload[key] for key in STATE_KEYS if key in payload}
            return
        # 状态文件不存在是正常情况（首次运行）；存在但读不出来才需要提示
        if self.path.exists() and reason:
            self.warnings.append(reason)

    def save(self) -> None:
        payload = {key: self.data.get(key, self._DEFAULTS[key]) for key in STATE_KEYS}
        try:
            atomic_write_json(self.path, payload)
        except OSError:
            # 状态写不进去（只读盘 / 权限）不该让正在进行的操作炸掉
            self.warnings.append("状态文件写入失败，本次统计可能没有保存")

    # ---------- 分区访问 ----------

    def section(self, key: str, factory=None):
        """取一个分区，不存在时按 factory 建一个。"""
        if key not in self.data or not isinstance(self.data[key], (dict, list)):
            self.data[key] = factory() if factory is not None else {}
        return self.data[key]

    @property
    def ui(self) -> Dict[str, Any]:
        return self.section("ui", dict)

    def update_ui(self, values: Dict[str, Any]) -> None:
        self.ui.update(values)
        self.save()

    @property
    def usage(self) -> Dict[str, Any]:
        return self.section("usage", dict)

    @property
    def history(self) -> List[Dict[str, Any]]:
        return self.section("history", list)

    @property
    def sessions(self) -> List[Dict[str, Any]]:
        return self.section("sessions", list)

    def clear_activity(self) -> None:
        """只清统计，保留界面偏好（主题、悬浮球开关属于用户设置，不该被一起抹掉）。"""
        self.data["usage"] = {}
        self.data["history"] = []
        self.data["sessions"] = []
        self.save()

    def migrate_legacy(self, settings: Dict[str, Any]) -> bool:
        """把旧版混在 settings 里的 usage/history/sessions/ui 搬到状态文件。

        返回是否发生了迁移；迁移后旧键从 settings 里移除，
        随下一次清单保存自然消失，不会两边各留一份。
        """
        moved = False
        for key in STATE_KEYS:
            if key not in settings:
                continue
            value = settings.pop(key)
            if key in self.data:  # 状态文件已有更新数据时以状态文件为准
                continue
            if isinstance(value, (dict, list)):
                self.data[key] = value
                moved = True
        if moved:
            self.save()
        return moved
