"""场景执行器：在主线程里按等待时间逐个执行动作，不卡住界面。

核心层只交出动作数据；打开工具、写专注记录、发通知都由主窗口提供的 dispatch
回调完成。所有动作返回 (ok, message)，失败不会中断后续动作，报告会逐条列明。
"""

from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QObject, QTimer, Signal

from core.scenes import Scene, SceneAction

DispatchCallback = Callable[[SceneAction], Tuple[bool, str]]

ACTION_LABELS = {
    "launch_tool": "启动工具",
    "open_file": "打开文件",
    "open_folder": "打开文件夹",
    "start_focus": "开始专注",
    "notify": "桌面提醒",
}


def action_target_text(action: SceneAction) -> str:
    if action.kind == "launch_tool":
        return action.tool_name or action.tool_id or "未选择工具"
    if action.kind in ("open_file", "open_folder"):
        return Path(action.path).name or action.path or "未选择路径"
    if action.kind == "start_focus":
        return f"{action.minutes} 分钟"
    if action.kind == "notify":
        text = action.text.strip()
        return text if len(text) <= 24 else text[:23] + "…"
    return ""


def action_summary(action: SceneAction) -> str:
    prefix = f"等待 {action.delay_seconds} 秒 → " if action.delay_seconds else ""
    return f"{prefix}{ACTION_LABELS.get(action.kind, action.kind)} · {action_target_text(action)}"


class SceneExecutor(QObject):
    runStarted = Signal(object)
    stepFinished = Signal(object, object)
    runFinished = Signal(object)

    def __init__(
        self,
        dispatch: DispatchCallback,
        parent: Optional[QObject] = None,
    ):
        super().__init__(parent)
        self._dispatch = dispatch
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._execute_next)
        self._queue: List[SceneAction] = []
        self._report: Optional[Dict[str, Any]] = None
        self._started_perf = 0.0

    @property
    def running(self) -> bool:
        return self._report is not None

    def run(
        self,
        scene: Scene,
        origin: str = "手动执行",
        *,
        automation_id: str = "",
    ) -> bool:
        """开始执行；已有场景在跑时直接忽略，不打断也不排队。"""
        if self.running:
            return False
        started = datetime.now()
        self._started_perf = time.perf_counter()
        self._queue = list(scene.actions)
        self._report = {
            "scene_id": scene.id,
            "scene_name": scene.name,
            "origin": origin,
            "automation_id": automation_id,
            "started_at": started.isoformat(timespec="seconds"),
            "started_clock": started.strftime("%H:%M:%S"),
            "finished_at": "",
            "finished_clock": "",
            "elapsed_ms": 0,
            "ok": False,
            "total": len(self._queue),
            "succeeded": 0,
            "failed": 0,
            "items": [],
            "cancelled": False,
        }
        self.runStarted.emit(self._report)
        if self._queue:
            self._schedule_next()
        else:
            self._finish(cancelled=False)
        return True

    def _schedule_next(self) -> None:
        if not self._queue or self._report is None:
            return
        delay = self._queue[0].delay_seconds
        self._timer.start(max(0, int(delay)) * 1000)

    def _execute_next(self) -> None:
        if self._report is None or not self._queue:
            return
        action = self._queue.pop(0)
        ok = False
        try:
            result = self._dispatch(action)
            if isinstance(result, tuple) and len(result) >= 2:
                ok, message = bool(result[0]), str(result[1])
            else:
                ok, message = False, "动作没有返回结果"
        except Exception as exc:  # 第三方程序/系统接口的意外不应打断其余动作
            ok, message = False, f"执行时遇到问题：{exc}"
        item = {
            "kind": action.kind,
            "label": ACTION_LABELS.get(action.kind, action.kind),
            "target": action_target_text(action),
            "ok": ok,
            "message": message,
        }
        report = self._report
        if report is not None:
            report["items"].append(item)
            if ok:
                report["succeeded"] += 1
            else:
                report["failed"] += 1
        self.stepFinished.emit(report or {}, item)
        if self._report is None:
            return
        if self._queue:
            self._schedule_next()
        else:
            self._finish(cancelled=False)

    def _finish(self, *, cancelled: bool) -> None:
        report = self._report
        if report is None:
            return
        finished = datetime.now()
        report["finished_at"] = finished.isoformat(timespec="seconds")
        report["finished_clock"] = finished.strftime("%H:%M:%S")
        report["elapsed_ms"] = max(0, int((time.perf_counter() - self._started_perf) * 1000))
        report["cancelled"] = bool(cancelled)
        report["remaining"] = len(self._queue)
        report["ok"] = not cancelled and report["total"] > 0 and report["failed"] == 0
        self._queue.clear()
        self._timer.stop()
        self._report = None
        self.runFinished.emit(report)

    def shutdown(self) -> None:
        """退出时停表并交付真实报告；未执行的动作不会在退出后继续。"""
        self._timer.stop()
        if self.running:
            self._finish(cancelled=True)

    def cancel(self) -> None:
        """用户主动停掉尚未执行的动作；已完成的步骤仍保留在报告里。"""
        self._timer.stop()
        if self.running:
            self._finish(cancelled=True)


def describe_report(report: Dict[str, Any]) -> Tuple[bool, str]:
    """给 toast/通知用的短结论，不展开每条细节。"""
    name = str(report.get("scene_name") or "场景")
    total = int(report.get("total") or 0)
    succeeded = int(report.get("succeeded") or 0)
    failed = int(report.get("failed") or 0)
    if report.get("cancelled"):
        return False, f"「{name}」已中止：完成 {succeeded}/{total}，其余未执行"
    if total == 0:
        return False, f"「{name}」没有可执行的动作"
    if failed:
        return False, f"「{name}」完成 {succeeded}/{total}，{failed} 项未成功"
    return True, f"「{name}」的 {total} 项动作已全部完成"
