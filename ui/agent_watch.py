"""agent 监视线程：文件 IO 与进程枚举全在后台，界面只收快照。

节奏跟「有没有人在干活」走：忙时 1.5s 一轮，全在等时 3s 一轮；
所有源内部还有缓存，所以空闲时几乎不产生读取。
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QThread, Signal

from core.agents.monitor import AgentMonitor


class AgentWatchThread(QThread):
    snapshotReady = Signal(list)

    def __init__(
        self,
        data_dir: Path,
        projects_dir: Optional[Path] = None,
        dsh_dir: Optional[Path] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.data_dir = Path(data_dir)
        self.projects_dir = Path(projects_dir) if projects_dir else None
        self.dsh_dir = Path(dsh_dir) if dsh_dir else None
        self._running = True

    def run(self) -> None:  # pragma: no cover - 依赖真实机器
        monitor = AgentMonitor(self.data_dir, self.projects_dir, self.dsh_dir)
        while self._running:
            try:
                sessions = monitor.snapshot()
            except Exception:
                sessions = []
            if not self._running:
                break
            self.snapshotReady.emit(sessions)

            interval = 1.5 if monitor.busy else 3.0
            # 分片睡眠，保证 stop() 能在 0.25s 内退出
            waited = 0.0
            while self._running and waited < interval:
                self.msleep(125)
                waited += 0.125

    def stop(self) -> None:
        self._running = False
        # snapshot() 里会读会话文件 / 进程表，不能假定 1.2s 内一定回来；
        # 退出时若线程还在跑，解释器销毁 QThread 会直接 abort。
        self.wait(5000)


class NullWatch:
    """未启用监视时的占位，避免调用方到处判空。"""

    def stop(self) -> None:
        return


def start_watch(
    data_dir: Path,
    on_snapshot,
    parent,
    projects_dir: Optional[Path] = None,
    dsh_dir: Optional[Path] = None,
) -> Optional[AgentWatchThread]:
    try:
        thread = AgentWatchThread(data_dir, projects_dir, dsh_dir, parent)
        thread.snapshotReady.connect(on_snapshot)
        thread.start()
        return thread
    except Exception:
        return None
