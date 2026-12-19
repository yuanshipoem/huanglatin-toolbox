"""小精灵的动画状态机。

把“什么时候做什么动作、每帧给画布什么参数”从 ``floating_ball`` 里拆出来：
屏幕上每秒都在呼吸、张望、眨眼，每隔几秒按阶段随机做一个招牌动作；
点击/喂食/进化/成就等事件再触发一次性的动作与粒子，让精灵真的“活”起来。

这里不依赖 Qt，也不读写状态文件，只根据当前快照与墙钟时间算出一帧参数。
"""

from __future__ import annotations

import math
import random
import time
from functools import lru_cache
from dataclasses import dataclass, field


def pixel_frame_key(animator: "SpriteAnimator", frame: SpriteFrame) -> tuple:
    """仅保留离散姿态、位移；柔和渐变和粒子时间留给画布逐帧绘制。"""
    phase = frame.age / max(0.001, frame.duration)
    pose = (
        frame.sway, frame.arm, frame.wave, frame.bounce, frame.page, frame.glint,
        frame.flutter, frame.halo_phase, frame.blink, frame.mood, frame.look,
        frame.wink_side, frame.accessory,
        round(frame.dx_cells, 1), round(frame.dy_cells, 1),
        round(phase * 16) if frame.action in ("run", "read", "play", "halo") else 0,
    )
    return frame.action, pose


@dataclass
class SpriteFrame:
    """一帧动画参数；字段名与 ``sprite_art._build_canvas`` 的动作参数对齐。"""

    action: str = "idle"
    age: float = 0.0
    duration: float = 0.0
    sway: int = 0
    arm: int = 0
    wave: int = 0
    bounce: int = 0
    page: int = 0
    glint: int = 0
    flutter: int = 0
    halo_phase: int = 0
    blink: bool = False
    mood: str = "normal"
    look: int = 0
    wink_side: int = 1
    effect: str = ""
    intensity: float = 1.0
    sleeping: bool = False
    dx_cells: float = 0.0
    dy_cells: float = 0.0
    accessory: str = ""

    def as_kwargs(self) -> Dict[str, object]:
        return {
            "action": self.action,
            "age": self.age,
            "duration": self.duration,
            "sway": self.sway,
            "arm": self.arm,
            "wave": self.wave,
            "bounce": self.bounce,
            "page": self.page,
            "glint": self.glint,
            "flutter": self.flutter,
            "halo_phase": self.halo_phase,
            "blink": self.blink,
            "mood": self.mood,
            "look": self.look,
            "wink_side": self.wink_side,
            "effect": self.effect,
            "intensity": self.intensity,
            "sleeping": self.sleeping,
            "dx_cells": self.dx_cells,
            "dy_cells": self.dy_cells,
            "accessory": self.accessory,
        }


# 每个阶段的日常招牌动作：动作名 → 权重。
_IDLE_ACTIONS: Dict[int, List[Tuple[str, float]]] = {
    1: [("idle", 3.0), ("roll", 2.0), ("peek", 2.0), ("hop", 1.0)],
    2: [("idle", 3.0), ("hop", 2.0), ("wave", 2.0), ("sway", 1.5)],
    3: [("idle", 2.0), ("run", 3.0), ("leap", 2.0), ("scout", 1.5)],
    4: [("idle", 2.0), ("read", 3.0), ("glasses", 2.0), ("nod", 1.5)],
    5: [("idle", 2.0), ("cape", 3.0), ("turn", 2.0), ("hop", 1.0)],
    6: [("idle", 2.0), ("float", 3.0), ("halo", 2.0), ("turn", 1.5)],
}

# 专注写作时每个阶段使用的安静动作：不再满屏乱跑，只做适合伏案的陪伴动作。
_FOCUS_ACTIONS: Dict[int, str] = {
    1: "peek",
    2: "sway",
    3: "scout",
    4: "read",
    5: "turn",
    6: "float",
}
_ACTIVITY_WAIT = {"calm": 1.9, "normal": 1.0, "lively": 0.55}

_ACTION_DURATION: Dict[str, float] = {
    "idle": 1.0,
    "roll": 1.8,
    "peek": 2.0,
    "hop": 0.85,
    "wave": 1.5,
    "sway": 1.8,
    "run": 1.7,
    "leap": 1.0,
    "scout": 1.5,
    "read": 2.6,
    "glasses": 1.3,
    "nod": 1.1,
    "cape": 2.0,
    "turn": 1.5,
    "float": 2.4,
    "halo": 1.9,
    "pet": 1.35,
    "play": 1.5,
    "feed": 1.45,
    "nap": 0.0,
    "wake": 1.0,
    "pose": 1.5,
    "highfive": 1.35,
    "eraser": 1.25,
    "celebrate": 2.2,
    "evolve": 2.6,
    "grow": 1.5,
}

_ACTION_EFFECT: Dict[str, str] = {
    "pet": "hearts",
    "play": "notes",
    "feed": "sparkle",
    "pose": "sparkle",
    "wake": "sparkle",
    "highfive": "sparkle",
    "eraser": "sparkle",
    "read": "notes",
    "celebrate": "stars",
    "evolve": "stars",
    "grow": "sparkle",
    "halo": "sparkle",
}

_ACTION_MOOD: Dict[str, str] = {
    "pet": "happy",
    "play": "happy",
    "feed": "happy",
    "pose": "wink",
    "highfive": "happy",
    "eraser": "normal",
    "read": "happy",
    "celebrate": "happy",
    "evolve": "happy",
    "wake": "normal",
}

_EFFECTS = {"hearts", "notes", "sparkle", "stars", "zzz"}

# FloatingBall / MainWindow 调用 trigger 时使用的动作名。
EVENT_ACTIONS = {
    "pet": "pet",
    "play": "play",
    "feed": "feed",
    "nap": "nap",
    "wake": "wake",
    "pose": "pose",
    "highfive": "highfive",
    "eraser": "eraser",
    "read": "read",
    "celebrate": "celebrate",
    "evolve": "evolve",
    "grow": "grow",
    "tick": "grow",
    "achievement": "celebrate",
    "goal": "celebrate",
    "focus": "celebrate",
    "daily_task": "celebrate",
}


class SpriteAnimator:
    """按时间推进小精灵的日常动作、眨眼与一次性事件动作。"""

    def __init__(self, seed: Optional[int] = None):
        self._rng = random.Random(time.time_ns() if seed is None else int(seed))
        self._started = False
        self._action = "idle"
        self._action_start = 0.0
        self._action_until = 0.0
        self._next_idle = 0.0
        self._next_blink = 0.0
        self._blink_until = 0.0
        self._forced_effect = ""
        self._forced_duration = 0.0
        self._activity = "normal"
        self._focus_started: Optional[float] = None

    def reset(self, now: Optional[float] = None) -> None:
        self._started = False
        self._action = "idle"
        self._action_start = self._action_until = 0.0
        self._next_idle = self._next_blink = self._blink_until = 0.0
        self._forced_effect = ""
        self._forced_duration = 0.0
        self._focus_started = None

    def set_activity(self, level: str) -> None:
        """设置日常动画活跃度：calm / normal / lively。"""
        self._activity = level if level in _ACTIVITY_WAIT else "normal"

    def activity(self) -> str:
        return self._activity

    def trigger(self, action: str, now: Optional[float] = None, duration: Optional[float] = None) -> str:
        """触发一次动作（互动、进化、成就等），返回实际动作名。"""
        now = float(now if now is not None else time.time())
        mapped = EVENT_ACTIONS.get(str(action or ""), str(action or ""))
        if mapped not in _ACTION_DURATION:
            mapped = "pose"
        if not self._started:
            self._started = True
            self._signal_initial(now)
        length = _ACTION_DURATION.get(mapped, 1.2) if duration is None else max(0.05, float(duration))
        if mapped != "nap":
            self._action = mapped
            self._action_start = now
            self._action_until = now + length
            self._forced_effect = _ACTION_EFFECT.get(mapped, "")
            self._forced_duration = length
            self._next_idle = max(self._next_idle, self._action_until + 0.4)
        return mapped

    def _signal_initial(self, now: float) -> None:
        self._started = True
        self._next_blink = now + self._rng.uniform(1.2, 3.2)
        self._next_idle = now + self._rng.uniform(2.0, 4.0)

    def is_busy(self, now: Optional[float] = None) -> bool:
        """是否正处在一次招牌动作/互动动作中（用于临时提高帧率）。"""
        now = float(now if now is not None else time.time())
        return bool(self._started and now < self._action_until)

    def _pick_idle(self, level: int, now: float) -> None:
        choices = _IDLE_ACTIONS.get(max(1, min(6, int(level))), _IDLE_ACTIONS[1])
        weighted = []
        for name, weight in choices:
            if self._activity == "calm":
                weight = weight * (3.0 if name == "idle" else 0.7)
            elif self._activity == "lively":
                weight = weight * (0.6 if name == "idle" else 1.6)
            weighted.append((name, weight))
        total = sum(weight for _name, weight in weighted)
        pick = self._rng.uniform(0.0, total)
        chosen = weighted[0][0]
        for name, weight in weighted:
            pick -= weight
            if pick <= 0:
                chosen = name
                break
        self._action = chosen
        self._action_start = now
        self._action_until = now + _ACTION_DURATION.get(chosen, 1.0)
        self._next_idle = self._action_until + self._rng.uniform(1.1, 2.8) * _ACTIVITY_WAIT.get(self._activity, 1.0)
        self._forced_effect = ""
        self._forced_duration = 0.0

    def _blink(self, now: float, sleeping: bool) -> bool:
        if sleeping:
            return True
        if self._next_blink <= 0.0:
            self._next_blink = now + self._rng.uniform(1.5, 3.0)
        if now >= self._next_blink:
            self._blink_until = now + 0.14
            self._next_blink = now + self._rng.uniform(2.2, 5.2)
        return now < self._blink_until

    def frame(
        self,
        level: int,
        now: Optional[float] = None,
        *,
        napping: bool = False,
        mood: str = "calm",
        hover: float = 0.0,
        accessory: str = "",
        focus: bool = False,
        quiet: bool = False,
    ) -> SpriteFrame:
        """算出 ``now`` 时刻的一帧。focus=专注陪同，quiet=勿扰低动画。"""
        now = float(now if now is not None else time.time())
        level = max(1, min(6, int(level or 1)))
        if not self._started:
            self._signal_initial(now)
        elif now + 0.5 < self._action_start:
            # 时钟被回拨或测试重新开始：重新对齐。
            self._signal_initial(now)
            self._action_start = now
        hover = max(0.0, min(1.0, float(hover or 0.0)))

        active_trigger = now < self._action_until
        focus_mode = bool(focus) and not napping
        quiet_mode = bool(quiet) and not focus_mode
        if napping:
            self._focus_started = None
            action = "nap"
            age = max(0.0, now - self._action_start)
            duration = 0.0
            effect = "zzz"
        elif focus_mode:
            if self._focus_started is None:
                self._focus_started = now
            action = _FOCUS_ACTIONS.get(level, "sway")
            age = max(0.0, now - self._focus_started)
            duration = max(2.0, _ACTION_DURATION.get(action, 2.0))
            effect = ""
            self._next_idle = max(self._next_idle, now + 1.5)
        else:
            if self._focus_started is not None:
                self._focus_started = None
                self._next_idle = max(self._next_idle, now + self._rng.uniform(1.5, 3.0))
                self._action_until = min(self._action_until, now)
            if quiet_mode:
                action = "idle"
                age = 1.0
                duration = 1.0
                effect = ""
            elif not active_trigger:
                if now >= self._next_idle:
                    self._pick_idle(level, now)
                if now < self._action_until:
                    action = self._action
                    age = now - self._action_start
                    duration = max(0.001, self._action_until - self._action_start)
                else:
                    action = "idle"
                    age = 1.0
                    duration = 1.0
                effect = _ACTION_EFFECT.get(action, "")
            else:
                action = self._action
                age = max(0.0, now - self._action_start)
                duration = max(0.001, self._action_until - self._action_start)
                effect = _ACTION_EFFECT.get(action, "")

        sleeping = bool(napping)
        blink = self._blink(now, sleeping)
        sleepy = str(mood or "").lower() == "sleepy" and not sleeping
        if sleepy:
            blink = blink or (int(now * 1.4) % 5 in (0, 1))
        face_mood = _ACTION_MOOD.get(action, "normal")
        if action in ("idle", "float", "sway", "peek", "roll", "scout", "turn", "cape"):
            if str(mood or "").lower() == "happy":
                face_mood = "happy"
            elif str(mood or "").lower() == "wink":
                face_mood = "wink"
        if hover > 0.55 and action in ("idle", "float") and face_mood == "normal":
            face_mood = "happy"

        t = now
        age = max(0.0, age)
        frame = SpriteFrame(
            action=action,
            age=age,
            duration=duration,
            blink=blink,
            mood=face_mood,
            effect=effect,
            sleeping=sleeping,
            accessory=str(accessory or ""),
            intensity=0.75 if quiet_mode else 1.0,
        )

        # 所有动作共享的轻微呼吸；悬停时再加上一点期待的小跳。
        if action == "nap":
            frame.dy_cells = -0.18 * (0.5 + 0.5 * math.sin(t * 0.9))
            frame.sway = 0
            frame.halo_phase = int(t * 0.5) % 4
            frame.intensity = 1.0
            return frame

        phase = age / max(0.001, duration)
        if action == "roll":
            frame.dx_cells = math.sin(phase * math.tau) * 0.9
            frame.sway = 1 if math.sin(phase * math.tau * 2) >= 0 else -1
            frame.bounce = -1 if math.sin(phase * math.pi) > 0.7 else 0
            frame.look = 1 if math.sin(phase * math.tau) >= 0 else -1
        elif action == "peek":
            frame.look = 1 if math.sin(age * 2.6) >= 0 else -1
            frame.sway = 1 if frame.look > 0 else -1
            frame.arm = 1
            frame.dy_cells = -0.14 * abs(math.sin(age * 2.4))
        elif action == "hop":
            frame.dy_cells = -1.1 * abs(math.sin(phase * math.pi))
            frame.bounce = -1 if math.sin(phase * math.pi) > 0.3 else 0
            frame.wave = 1 if math.sin(phase * math.pi * 2) >= 0 else -1
        elif action == "wave":
            frame.wave = 1 if math.sin(age * 9.0) >= 0 else -1
            frame.arm = 1
            frame.sway = 1 if math.sin(age * 3.0) >= 0 else -1
            frame.dy_cells = -0.12 * abs(math.sin(age * 6.0))
        elif action == "sway":
            frame.dx_cells = 0.42 * math.sin(age * 3.2)
            frame.sway = int(round(math.sin(age * 3.2)))
            frame.bounce = -1 if math.sin(age * 4.0) > 0.5 else 0
        elif action == "run":
            frame.dx_cells = 1.35 * math.sin(age * 5.2)
            frame.sway = int(round(math.sin(age * 5.2)))
            frame.arm = 1 if math.sin(age * 10.4) >= 0 else 0
            frame.wave = 1 if math.sin(age * 10.4) >= 0 else -1
            frame.dy_cells = -0.3 * abs(math.sin(age * 5.2))
        elif action == "leap":
            frame.dy_cells = -1.5 * abs(math.sin(phase * math.pi))
            frame.wave = 1
            frame.arm = 1
            frame.sway = 1 if phase < 0.5 else -1
        elif action == "scout":
            frame.look = int(round(math.sin(age * 2.8)))
            frame.arm = 1
            frame.sway = 1 if frame.look >= 0 else -1
        elif action == "read":
            frame.page = 1 + (int(age * 2.2) % 3)
            frame.look = 0
            frame.glint = 1 if int(age * 1.5) % 3 == 0 else 0
            frame.dy_cells = -0.10 * (0.5 + 0.5 * math.sin(age * 2.4))
        elif action == "glasses":
            frame.glint = 1
            frame.arm = 1
            frame.look = 0
            frame.bounce = -1 if 0.35 < phase < 0.65 else 0
        elif action == "nod":
            frame.bounce = -1 if math.sin(age * 6.5) > 0.45 else 0
            frame.look = 1 if math.sin(age * 3.0) > 0.4 else 0
        elif action == "cape":
            frame.flutter = 1 if math.sin(age * 6.0) >= 0 else -1
            frame.sway = 1 if math.sin(age * 3.0) >= 0 else -1
            frame.dy_cells = -0.16 * abs(math.sin(age * 3.4))
        elif action == "turn":
            frame.look = 1 if math.sin(age * 2.6) >= 0 else -1
            frame.sway = frame.look
            frame.flutter = frame.look
        elif action == "float":
            frame.dy_cells = -0.55 - 0.28 * math.sin(age * 2.2)
            frame.halo_phase = int(age * 2.4) % 4
            frame.sway = 1 if math.sin(age * 1.4) >= 0 else -1
            frame.look = int(round(math.sin(age * 1.2)))
        elif action == "halo":
            frame.halo_phase = (int(age * 7) % 4)
            frame.glint = 1 if int(age * 3) % 2 == 0 else 0
            frame.dy_cells = -0.25 - 0.15 * math.sin(age * 3.0)
        elif action == "highfive":
            frame.dy_cells = -0.8 * abs(math.sin(phase * math.pi))
            frame.bounce = -1 if 0.25 < phase < 0.75 else 0
            frame.arm = 1
            frame.wave = 1
            frame.glint = 1 if int(age * 6) % 2 == 0 else 0
        elif action == "eraser":
            frame.dy_cells = -0.24 * abs(math.sin(phase * math.pi))
            frame.arm = 1
            frame.wave = 1 if math.sin(age * 7.5) >= 0 else -1
            frame.look = 0
            frame.glint = 1 if phase < 0.5 else 0
        elif action in ("pet", "play", "feed", "pose", "celebrate", "evolve", "grow", "wake"):
            frame.dx_cells = 0.22 * math.sin(age * 7.0) if action in ("play", "celebrate") else 0.0
            if action in ("pet", "feed"):
                frame.bounce = -1 if math.sin(age * 8.0) > 0.25 else 0
                frame.dy_cells = -0.35 * abs(math.sin(age * 4.5))
                frame.sway = 1 if math.sin(age * 4.0) >= 0 else -1
            elif action == "play":
                frame.dy_cells = -1.15 * abs(math.sin(phase * math.pi * 2.0))
                frame.bounce = -1
                frame.wave = 1 if math.sin(age * 10.0) >= 0 else -1
            elif action == "pose":
                frame.wave = 1 if math.sin(age * 8.0) >= 0 else -1
                frame.glint = 1
                frame.sway = 1 if math.sin(age * 4.0) >= 0 else -1
                frame.dy_cells = -0.16 * abs(math.sin(age * 5.0))
            elif action == "celebrate":
                frame.dy_cells = -0.95 * abs(math.sin(age * 7.0))
                frame.bounce = -1
                frame.wave = 1
                frame.glint = 1
                frame.dy_cells += -0.2
            elif action == "evolve":
                frame.dy_cells = -1.05 * abs(math.sin(age * 4.5))
                frame.bounce = -1
                frame.glint = 1
                frame.halo_phase = int(age * 8) % 4
                frame.flutter = 1 if math.sin(age * 5.0) >= 0 else -1
                frame.intensity = 1.35
            elif action == "grow":
                frame.dy_cells = -0.45 * abs(math.sin(age * 5.0))
                frame.glint = 1
                frame.bounce = -1 if math.sin(age * 6.0) > 0.3 else 0
            elif action == "wake":
                frame.dy_cells = -0.3 * abs(math.sin(age * 5.0))
                frame.wave = 1 if age < 0.6 else 0
                frame.look = 0
        else:
            # idle 与未知动作：呼吸 + 阶段性的小表情。
            frame.dy_cells = 0.10 * math.sin(t * 2.0 + level * 0.6)
            frame.sway = int(round(math.sin(t * 1.7 + level * 0.8) * 0.6))
            frame.arm = 1 if math.sin(t * 2.3 + level) > 0.72 else 0
            frame.wave = int(round(math.sin(t * 2.7 + level) * 0.7))
            frame.flutter = int(round(math.sin(t * 3.0 + level) * 0.8))
            frame.halo_phase = int(t * 1.6) % 4
            frame.page = 0
            frame.look = 0 if level == 4 else int(round(math.sin(t * 0.8 + level) * 0.9))
            frame.blink = blink or frame.blink
            if level == 6:
                frame.dy_cells -= 0.38

        # hover 时多一点点迫不及待的小弹跳；勿扰模式下不打扰。
        if hover > 0.01 and not quiet_mode:
            frame.dy_cells -= 0.18 * hover * abs(math.sin(t * 5.2))
            if hover > 0.3:
                frame.intensity = max(frame.intensity, 1.08)

        frame.blink = blink or frame.blink
        if frame.blink and face_mood == "happy":
            # 开心闭眼的动作仍保持笑脸即可，不额外眨眼。
            pass
        return frame


def effect_is_alive(frame: SpriteFrame) -> bool:
    return bool(frame.effect and frame.effect in _EFFECTS)
