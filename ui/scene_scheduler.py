"""定时触发：只在工具箱运行时工作，按本地分钟触发，错过不补。

调度与界面解耦：到点后先把当天触发记录写到磁盘，再决定启动、因专注跳过，
或提示磁盘写入失败。电脑睡眠/时钟停顿留下的空档只记为「已错过」，绝不追着启动。
"""

from __future__ import annotations

import time
from datetime import date, datetime
from typing import Callable, Optional, Set, Tuple

from PySide6.QtCore import QObject, QTimer

from core.scenes import Automation, Scene, SceneStore, due_automations, missed_triggers

StartCallback = Callable[[Scene, Automation, str], bool]
SkipCallback = Callable[[Automation, Scene, str, str, datetime], None]
ClockCallback = Callable[[], datetime]


def _date_ordinal(value: str) -> int:
    try:
        return date.fromisoformat(value).toordinal()
    except (TypeError, ValueError):
        return 0


class SceneScheduler(QObject):
    """每次轮询先处理时钟中断，再处理当前分钟；同分钟最多尝试一次。"""

    CLOCK_GAP_SECONDS = 15.0

    def __init__(
        self,
        store: SceneStore,
        start_scene: StartCallback,
        report_skip: SkipCallback,
        is_focus_active: Callable[[], bool],
        is_busy: Callable[[], bool],
        parent: Optional[QObject] = None,
        clock: Optional[ClockCallback] = None,
    ):
        super().__init__(parent)
        self.store = store
        self._start_scene = start_scene
        self._report_skip = report_skip
        self._is_focus_active = is_focus_active
        self._is_busy = is_busy
        self._clock = clock or datetime.now
        self._last_wall: Optional[float] = None
        # 同一任务同一天只尝试一次；把更新时间与当日触发标记也算进键里，
        # 这样用户改时间或重新启用（会清空 last_fired_on）后仍可在当天生效。
        self._attempted: Set[Tuple[str, str, str, str]] = set()
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.check)

    @property
    def running(self) -> bool:
        return self.timer.isActive()

    def start(self) -> None:
        self._last_wall = None
        self.timer.start()
        # 手动启动时若恰好落在计划分钟，就作为一次正常触发；启动前错过的历史不补。
        self.check()

    def stop(self) -> None:
        self.timer.stop()
        self._last_wall = None

    def check(
        self,
        now: Optional[datetime] = None,
        wall_time: Optional[float] = None,
    ) -> None:
        """可由 QTimer 调用，也可由测试传入明确时刻。"""
        current = now or self._clock()
        wall = float(wall_time if wall_time is not None else time.time())
        previous = self._last_wall
        self._last_wall = wall

        if previous is not None and wall - previous > self.CLOCK_GAP_SECONDS:
            since = datetime.fromtimestamp(previous)
            if current > since:
                self._handle_missed(since, current)

        cutoff = (current.date().toordinal() - 7)
        self._attempted = {
            key for key in self._attempted
            if _date_ordinal(key[1]) >= cutoff
        }
        for item in due_automations(self.store.automations, current):
            self._handle_due(item, current)

    @staticmethod
    def _key(item: Automation, day: str) -> Tuple[str, str, str, str]:
        return (item.id, day, item.updated_at, item.last_fired_on)

    def _handle_missed(self, since: datetime, current: datetime) -> None:
        for item, scheduled in missed_triggers(self.store.automations, since, current):
            day = scheduled.date().isoformat()
            key = self._key(item, day)
            if key in self._attempted:
                continue
            scene = self.store.scene(item.scene_id)
            if scene is None:
                self._attempted.add(key)
                self.store.record_result(item.id, "missed", "错过触发时，关联的场景已经不存在", scheduled)
                continue
            if not self.store.mark_fired(item.id, scheduled):
                self._attempted.add(self._key(item, day))
                self._report_skip(
                    item,
                    scene,
                    "missed",
                    "电脑休眠或时钟停顿导致错过；但触发记录无法保存，请检查磁盘空间。",
                    scheduled,
                )
                continue
            # 只记录一次；写入后的键包含新的 last_fired_on，所以用户随后修改
            # 定时时间或重新启用（清空该标记）时仍能在当天生效。
            self._attempted.add(self._key(item, day))
            reason = "电脑休眠或时钟停顿，错过这次，不补跑。"
            self.store.record_result(item.id, "missed", reason, scheduled)
            self._report_skip(item, scene, "missed", reason, scheduled)

    def _handle_due(self, item: Automation, now: datetime) -> None:
        day = now.date().isoformat()
        key = self._key(item, day)
        if key in self._attempted:
            return
        scene = self.store.scene(item.scene_id)
        reason = ""
        status = "skipped"
        if scene is None:
            reason = "关联的场景已不存在，未执行。"
            status = "failed"
        elif not self.store.mark_fired(item.id, now):
            reason = "触发记录无法保存，为避免重复未执行。请检查磁盘空间。"
        elif self._is_focus_active():
            reason = "专注计时进行中，自动场景已跳过，不打断当前专注。"
        elif self._is_busy():
            reason = "上一个场景仍在执行，本次定时触发已忽略。"
        else:
            origin = f"定时 · {item.name}"
            if self._start_scene(scene, item, origin):
                self._attempted.add(self._key(item, day))
                return
            reason = "场景未能启动（可能仍在执行），本次定时触发已忽略。"
        self._attempted.add(self._key(item, day))
        self.store.record_result(item.id, status, reason, now)
        if scene is not None:
            self._report_skip(item, scene, status, reason, now)
