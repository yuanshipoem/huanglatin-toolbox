"""屏幕小精灵的监视线程：扫工具箱里的 Word 文件，界面只收快照。"""

from __future__ import annotations

from pathlib import Path
import threading
import time
from typing import Any, Iterable, List, Optional, Tuple

from PySide6.QtCore import QThread, Signal

from core.sprite import SpriteStorageError, SpriteTracker, sprite_file_for_data_dir

SPRITE_SCAN_SECONDS = 30.0


class SpriteWatchThread(QThread):
    snapshotReady = Signal(object)
    interactionResult = Signal(str, object)

    def __init__(
        self,
        data_dir: Path,
        tools: Iterable[object],
        daily_goal: Any = None,
        parent=None,
    ):
        super().__init__(parent)
        self.data_dir = Path(data_dir)
        self._lock = threading.Lock()
        self._tools: List[dict] = []
        self.set_tools(tools)
        self._daily_goal = daily_goal
        self._pending_actions: List[Tuple[str, str]] = []
        self._running = True
        self._activity_until = 0.0
        self._scan_requested = False

    def set_daily_goal(self, daily_goal: Any) -> None:
        with self._lock:
            self._daily_goal = daily_goal
            self._scan_requested = True

    def request_interaction(self, action: str) -> None:
        """把面板/单击的互动排进线程，和扫描共用同一个 tracker 与文件锁。"""
        with self._lock:
            self._pending_actions.append(("interact", str(action or "")))
            self._scan_requested = True

    def request_equip(self, accessory_id: str) -> None:
        with self._lock:
            self._pending_actions.append(("equip", str(accessory_id or "")))
            self._scan_requested = True

    def request_note(self, text: str) -> None:
        """给今天的小精灵留一句话。"""
        with self._lock:
            self._pending_actions.append(("note", str(text or "")))
            self._scan_requested = True

    def request_reply(self, text: str) -> None:
        """回复最新一封周信。"""
        with self._lock:
            self._pending_actions.append(("reply", str(text or "")))
            self._scan_requested = True

    def request_open(self, path: str) -> None:
        """记录从工具箱打开过的文档，用于“打开昨天的文档”任务。"""
        with self._lock:
            self._pending_actions.append(("open", str(path or "")))
            self._scan_requested = True

    def request_focus(self, action: str, minutes: Optional[int] = None) -> None:
        """把专注操作排进线程：start / pause / resume / finish / cancel。"""
        action = str(action or "start")
        value = str(int(minutes)) if minutes is not None else ""
        with self._lock:
            self._pending_actions.append((f"focus_{action}", value))
            self._scan_requested = True

    def _take_pending_actions(self) -> List[Tuple[str, str]]:
        with self._lock:
            actions = list(self._pending_actions)
            self._pending_actions.clear()
            return actions

    def _daily_goal_value(self) -> Any:
        with self._lock:
            return self._daily_goal

    def set_tools(self, tools: Iterable[object]) -> None:
        cleaned: List[dict] = []
        for tool in tools:
            if isinstance(tool, dict):
                cleaned.append({
                    "id": str(tool.get("id") or ""),
                    "name": str(tool.get("name") or ""),
                    "path": str(tool.get("path") or ""),
                })
            else:
                cleaned.append({
                    "id": str(getattr(tool, "id", "") or ""),
                    "name": str(getattr(tool, "name", "") or ""),
                    "path": str(getattr(tool, "path", "") or ""),
                })
        with self._lock:
            self._tools = cleaned

    def note_activity(self, until: float) -> None:
        """从工具箱打开一份 Word 后，告诉线程接下来几分钟算作活跃。"""
        with self._lock:
            self._activity_until = max(self._activity_until, float(until))

    def request_scan(self) -> None:
        """立即触发下一轮扫描（重置成长、刚导入 Word 后用）。"""
        with self._lock:
            self._scan_requested = True

    def _take_scan_request(self) -> bool:
        with self._lock:
            requested = self._scan_requested
            self._scan_requested = False
            return requested

    def _snapshot_tools(self) -> List[dict]:
        with self._lock:
            return list(self._tools)

    def _activity(self) -> float:
        with self._lock:
            return self._activity_until

    def run(self) -> None:  # pragma: no cover - 依赖真实机器与文件
        tracker = SpriteTracker(sprite_file_for_data_dir(self.data_dir))
        while self._running:
            try:
                for kind, value in self._take_pending_actions():
                    if kind == "equip":
                        ok = tracker.equip_accessory(value)
                        self.interactionResult.emit(
                            "equip",
                            {
                                "ok": bool(ok),
                                "accessory": value,
                                "snapshot": tracker.snapshot(
                                    time.time(), daily_goal=self._daily_goal_value()
                                ),
                                "message": "已换上配饰" if ok else "这件配饰还没解锁",
                            },
                        )
                    elif kind == "note":
                        result = tracker.record_user_note(
                            value,
                            now=time.time(),
                            daily_goal=self._daily_goal_value(),
                        )
                        self.interactionResult.emit("note", result)
                    elif kind == "reply":
                        result = tracker.record_reply(
                            value,
                            now=time.time(),
                            daily_goal=self._daily_goal_value(),
                        )
                        self.interactionResult.emit("reply", result)
                    elif kind == "open":
                        result = tracker.record_open(
                            value,
                            now=time.time(),
                            daily_goal=self._daily_goal_value(),
                        )
                        self.interactionResult.emit("open", result)
                    elif kind.startswith("focus_"):
                        action = kind[len("focus_"):]
                        now = time.time()
                        goal = self._daily_goal_value()
                        if action == "start":
                            try:
                                minutes = int(value or 25)
                            except (TypeError, ValueError):
                                minutes = 25
                            result = tracker.start_focus(minutes, now=now, daily_goal=goal)
                        elif action == "pause":
                            result = tracker.pause_focus(now=now, daily_goal=goal)
                        elif action == "resume":
                            result = tracker.resume_focus(now=now, daily_goal=goal)
                        elif action == "cancel":
                            result = tracker.cancel_focus(now=now, daily_goal=goal)
                        else:
                            result = tracker.finish_focus(now=now, daily_goal=goal)
                        self.interactionResult.emit(kind, result)
                    else:
                        self.interactionResult.emit(
                            value,
                            tracker.record_interaction(
                                value,
                                now=time.time(),
                                daily_goal=self._daily_goal_value(),
                            ),
                        )
                due = tracker.finish_due_focus(now=time.time(), daily_goal=self._daily_goal_value())
                if due is not None:
                    self.interactionResult.emit("focus_finish", due)
                snapshot = tracker.scan(
                    self._snapshot_tools(),
                    now=time.time(),
                    activity_until=self._activity(),
                    daily_goal=self._daily_goal_value(),
                )
            except SpriteStorageError as exc:
                # 账本损坏时 tracker 已是只读预览。继续把受限快照和警告送到界面，
                # 让用户知道原文件被另存到了哪里，而不是悄悄显示一只全新小精灵。
                snapshot = tracker.snapshot(
                    time.time(), daily_goal=self._daily_goal_value()
                )
                snapshot["storage_warning"] = str(exc)
            except Exception:
                snapshot = None
            if not self._running:
                break
            if snapshot is not None:
                self.snapshotReady.emit(snapshot)
            waited = 0.0
            while self._running and waited < SPRITE_SCAN_SECONDS:
                if self._take_scan_request():
                    break
                self.msleep(125)
                waited += 0.125

    def stop(self) -> None:
        self._running = False
        self.wait(5000)


def start_sprite_watch(
    data_dir: Path,
    tools: Iterable[object],
    on_snapshot,
    parent,
) -> Optional[SpriteWatchThread]:
    try:
        thread = SpriteWatchThread(data_dir, tools, parent=parent)
        thread.snapshotReady.connect(on_snapshot)
        thread.start()
        return thread
    except Exception:
        return None
