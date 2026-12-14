"""Agent 会话模型与状态推断的公共类型。

这一层只有数据与判定规则，不 import 任何 Qt：监视线程在后台跑它，
界面层只读快照。所有状态都由「最后事件 + 停滞时长」推导，不做主观猜测。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import Enum
from typing import Optional


class Provider(str, Enum):
    """机器人外形由 provider 决定，未知来源落到 generic。"""

    WORKBUDDY = "workbuddy"
    HARNESS = "harness"
    GENERIC = "generic"


class AgentState(str, Enum):
    WORKING = "working"  # 正在跑工具
    THINKING = "thinking"  # 正在推理
    WAITING = "waiting"  # 活干完了，在等你
    DONE = "done"  # 瞬态：从干活变成等你的那 3 秒
    IDLE = "idle"  # 进程还在，长时间没动静
    OFFLINE = "offline"  # 掉线（界面淡出，不常驻）


STATE_LABEL = {
    AgentState.WORKING: "工作中",
    AgentState.THINKING: "思考中",
    AgentState.WAITING: "等你",
    AgentState.DONE: "刚完成",
    AgentState.IDLE: "空闲",
    AgentState.OFFLINE: "掉线",
}

# 停滞多久算「不再是活跃工作」
THINKING_STALE = 25.0  # 推理后 25s 无新事件 → 大概率在等你
WAITING_GRACE = 4.0  # assistant 消息落盘到判「等你」的缓冲
IDLE_STALE = 150.0  # 超过 2.5 分钟没动静 → 空闲
DONE_HOLD = 3.0  # 完成庆祝时长
DONE_RECENT = 180.0  # 完成标记挂多久：3 秒的瞬态太短，人抬眼就错过了


@dataclass
class AgentSession:
    """一个正在跑的 agent 会话（快照，可跨线程传递）。"""

    id: str
    provider: Provider = Provider.GENERIC
    title: str = ""
    project: str = ""
    state: AgentState = AgentState.IDLE
    detail: str = ""
    since: float = 0.0
    updated: float = 0.0
    path: str = ""
    pid: int = 0
    done_at: float = 0.0  # 上一次「干完活变成等你」的时刻，用来挂完成标记
    finished: bool = False  # 这一轮真的结束了；多步任务中途的 WAITING 不算完成

    @property
    def state_label(self) -> str:
        return STATE_LABEL.get(self.state, "")

    def just_done(self, now: Optional[float] = None, window: float = DONE_RECENT) -> bool:
        """最近完成过（且没被新的活覆盖）：名牌挂勾、屏幕出横幅都靠它。"""
        if not self.done_at:
            return False
        return 0 <= (now or time.time()) - self.done_at < window

    @property
    def is_busy(self) -> bool:
        return self.state in (AgentState.WORKING, AgentState.THINKING, AgentState.DONE)

    @property
    def display_title(self) -> str:
        return self.title or self.project or "未命名会话"

    def age_text(self, now: Optional[float] = None) -> str:
        """正在忙显示已跑多久，在等你显示等了多久。"""
        if not self.since:
            return ""
        span = max(0.0, (now or time.time()) - self.since)
        if span < 60:
            return f"{span:.0f}s"
        if span < 3600:
            return f"{span / 60:.0f}m"
        return f"{span / 3600:.1f}h"


def humanize_state(session: AgentSession) -> str:
    label = session.state_label
    if session.detail:
        return f"{label} · {session.detail}"
    return label
