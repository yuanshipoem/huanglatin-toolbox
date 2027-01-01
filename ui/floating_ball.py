"""桌面悬浮球：界面收起后留在桌面的一件小东西。

两种外观：
- `crt`（默认）：老式显像管小电脑，屏幕里坐着正在跑的 agent 机器人；
- `orb`：原来的 CPU 圆片，保留可切回。

三条纪律：
- 一个时钟驱动所有动作，没有每元素 QTimer；
- 只有「球可见 + 有会话在忙」才跑 30fps，全在等你降到 12fps，没会话就停表；
- 所有像素坐标按整数单元落位，悬浮球缩放到 200% 也不许出现半像素缝。
"""

from __future__ import annotations

import functools
import math
import time
import traceback
from pathlib import Path
from typing import List, Optional

import psutil
from PySide6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPixmapCache,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from core.agents.models import AgentSession, AgentState, Provider
from core.sprite_medals import MEDAL_BY_ID
from core.sprite_rules import INTERACTION_LABELS

from . import agent_art as art
from . import water_art, weather_art as wa
from .water_physics import WaterPhysics
from . import window_snap
from .theme import Theme, glyph_icon, icon_pixmap
from .sprite_anim import EVENT_ACTIONS, SpriteAnimator

BALL_SIZE = 84  # 圆片直径（逻辑像素）
SHADOW = 18  # 圆片画布留给投影的余量
_HOT = "#E8605A"  # 高负载警示色，与卡片「路径失效」同一支红
_BADGE_SPEECH_SECONDS = 5.5
_BADGE_SPEECH_GAP_MS = 180


def _best_work_area(rect: QRect, areas: list[QRect]) -> Optional[QRect]:
    """多屏桌面：选与窗口重叠最多的屏幕；都不重叠时选离窗口最近的。"""
    if not areas:
        return None
    overlapping = []
    for index, area in enumerate(areas):
        hit = rect.intersected(area)
        if not hit.isEmpty():
            overlapping.append((hit.width() * hit.height(), index, area))
    if overlapping:
        return max(overlapping, key=lambda item: (item[0], -item[1]))[2]

    cx = rect.x() + rect.width() / 2.0
    cy = rect.y() + rect.height() / 2.0

    def distance_sq(item: tuple[int, QRect]) -> float:
        index, area = item
        dx = max(area.left() - cx, 0.0, cx - area.right())
        dy = max(area.top() - cy, 0.0, cy - area.bottom())
        return dx * dx + dy * dy

    return min(enumerate(areas), key=distance_sq)[1]


def _clamp_rect_to_work_areas(rect: QRect, areas: list[QRect]) -> Optional[QPoint]:
    """把整个窗口夹进离它最近/重叠最多的那块屏幕，不强行拉回主屏。"""
    area = _best_work_area(rect, areas)
    if area is None:
        return None
    x = area.left() + min(max(0, rect.x() - area.left()), max(0, area.width() - rect.width()))
    y = area.top() + min(max(0, rect.y() - area.top()), max(0, area.height() - rect.height()))
    return QPoint(x, y)


def _work_areas() -> list[QRect]:
    return [
        area
        for screen in QApplication.screens()
        if not (area := screen.availableGeometry()).isEmpty()
    ]


STATE_COLOR = {
    AgentState.WORKING: art.AMBER,
    AgentState.THINKING: "#C9A84E",
    AgentState.WAITING: art.HOT,
    AgentState.DONE: art.PHOSPHOR,
    AgentState.IDLE: art.DIM,
    AgentState.OFFLINE: art.SNOW,
}

# 工具名 → 短促的中文动作。弹幕只有 6~10px 字，宁可说「跑命令」也不甩一串
# 英文标识符；匹配用子串，兼容 shell_exec / functions.bash / WebSearch 等写法。
_TOOL_ACTION_RULES = (
    (("web", "fetch", "http", "url", "browser", "联网"), "查资料"),
    (("test", "pytest", "unittest", "jest"), "跑测试"),
    (("bash", "shell", "terminal", "cmd", "powershell", "exec", "run"), "跑命令"),
    (("image", "screenshot", "看图"), "看图"),
    (("notebook", "笔记"), "改笔记"),
    (("todo", "plan", "计划"), "列清单"),
    (("task", "agent", "subagent", "delegate", "派活"), "派活"),
    (("edit", "write", "apply_patch", "patch", "replace", "修改"), "改代码"),
    (("read", "cat", "view", "open", "读取"), "翻文件"),
    (("glob", "find", "ls", "list", "tree", "查找文件"), "找文件"),
    (("grep", "search", "ripgrep", "rg", "搜代码"), "搜代码"),
    (("python", "script", "脚本"), "跑脚本"),
    (("整理回复", "回复", "reply"), "组织回复"),
)


def _describe_tool(detail: str) -> str:
    """把工具名压缩成弹幕可读的中文动作，如 Bash → 跑命令。"""
    raw = (detail or "").strip()
    if not raw:
        return ""
    lowered = raw.lower()
    short = lowered.rsplit(".", 1)[-1]
    for needles, verb in _TOOL_ACTION_RULES:
        if any(needle in short or needle in raw for needle in needles):
            return verb
    name = art.elide(raw.split()[0], 8, 12) or "工具"
    return f"调用 {name}"


def _provider_label(provider: Provider) -> str:
    """弹幕里只给两个真实来源起名字，泛型来源不硬凑一个英文名。"""
    value = getattr(provider, "value", str(provider))
    if value == "workbuddy":
        return "WorkBuddy"
    if value == "harness":
        return "Harness"
    return ""

# 赛博怀表圆片配色：金属表壳 + 辉光管（Nixie）橙红数字（深色模式）
_NIXIE = "#FF9A3C"        # 辉光管主辉光（经典霓虹橙）
_NIXIE_HI = "#FFC87A"     # 辉光管高亮（数字本体更亮一层）
_NIXIE_CORE = "#FFE2B0"   # 辉光管最亮芯（灯丝核心）
_NIXIE_DIM = "#7A4A22"    # 辉光管未点亮/暗部
_BEZEL = "#3A3D46"        # 表圈金属（暗钢灰）
_BEZEL_HI = "#5A5E6B"     # 表圈受光面
_DIAL = "#14151C"         # 表盘深底
_DIAL_HI = "#1C1E28"      # 表盘受光
_TICK = "#3E4456"         # 表盘刻度

# 浅色模式：浪琴式优雅白盘 + 蓝色宝玑针 + 深蓝刻度
_L_BEZEL = "#E7E9EE"       # 抛光钢表圈
_L_BEZEL_HI = "#FBFCFE"    # 表圈受光（近白）
_L_BEZEL_DK = "#C9CDD6"    # 表圈暗部
_L_DIAL = "#FAFBFC"        # 白表盘
_L_DIAL_HI = "#FFFFFF"     # 表盘受光
_L_DIAL_DK = "#EFF1F5"     # 表盘暗部
_L_TICK = "#8A93A6"        # 刻度线（灰蓝）
_L_NUM = "#1C3E6E"         # 数字/指针（宝玑蓝）
_L_NUM_HI = "#2E5A9E"      # 数字高亮蓝
_L_ACCENT = "#3D6FB8"      # 秒针/扫描光斑蓝
_L_CROWN = "#D5D9E1"       # 表冠（银）


def _nixie_palette(dark: bool) -> tuple:
    """返回辉光管数字的三层配色 (主辉光, 高亮, 最亮芯)。

    深色模式走经典霓虹橙（辉光管）；浅色模式走宝玑蓝（优雅白盘上的
    蓝钢指针色），但保留「发光字」的三层光晕画法，只是把橙换成蓝。
    """
    if dark:
        return (_NIXIE, _NIXIE_HI, _NIXIE_CORE)
    return (_L_NUM, _L_NUM_HI, "#6FA8E8")


def _display_font(size: int, weight: QFont.Weight = QFont.Weight.DemiBold) -> QFont:
    """数字与文字都用苹果字族优先级，缺字体时顺势落到系统 UI 字体。"""
    font = QFont()
    font.setFamilies(
        [
            "SF Pro Display",
            "SF Pro Text",
            "Segoe UI Variable Display",
            "Segoe UI",
            "PingFang SC",
            "Microsoft YaHei",
        ]
    )
    font.setPixelSize(size)
    font.setWeight(weight)
    # 圆片也是半透明窗口：ClearType 的红蓝边在这里最扎眼，字必须是纯灰度
    font.setStyleStrategy(
        QFont.StyleStrategy.NoSubpixelAntialias | QFont.StyleStrategy.PreferAntialias
    )
    return font


# ---------------------------------------------------------------------------
# Qt 回调异常隔离
#
# 背景：PySide6 里，任何从 Qt 回调（paintEvent / xxxEvent / 定时器槽 /
# 信号槽）冒出去的 Python 异常都会穿过 C++ 边界，令 Qt 以 0xC0000409
# （Qt6Core.dll 里的 qFatal / __fastfail）静默 abort——stderr 连 traceback
# 都没有，看起来就是"随机闪退"。跨屏拖动时 DPI 从 1.25 突变到 3.0，
# 事件与定时器交错更密集，最容易踩中。
#
# 这里用一个类装饰器把所有回调统一包一层：异常写进数据目录的 crash.log 后吞掉，
# 让该帧跳过即可，绝不让它穿透到 C++。定位问题靠 crash.log，而不是崩溃。
# ---------------------------------------------------------------------------

def _log_callback_exception(where: str, exc: BaseException) -> None:
    try:
        from core.paths import crash_log_path

        log = crash_log_path()
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(f"\n===== Qt callback exception: {where} =====\n")
            traceback.print_exception(type(exc), exc, exc.__traceback__, file=fh)
            fh.flush()
    except Exception:
        pass


def _qt_safe_callbacks(cls):
    """包装类里所有 Qt 回调方法：出错写日志并吞掉，避免穿界 abort。

    覆盖：以 Event 结尾的事件处理器、paintEvent、以及 refresh / _show_card /
    _follow_snap / _on_*_tick 等定时器与动画槽。只包一层薄壳，不改业务逻辑。
    """
    names = set()
    for name, fn in list(cls.__dict__.items()):
        if not callable(fn):
            continue
        is_event = name.endswith("Event") or name == "paintEvent"
        is_slot = (
            name in {"refresh", "_show_card", "_follow_snap", "_try_snap",
                     "_position_card", "_advance_danmaku"}
            or name.startswith("_on_")
        )
        if not (is_event or is_slot):
            continue
        names.add(name)

        @functools.wraps(fn)
        def wrapper(self, *args, _fn=fn, _name=name, **kwargs):
            try:
                return _fn(self, *args, **kwargs)
            except Exception as exc:  # noqa: BLE001 - 这里就是要兜住一切
                _log_callback_exception(f"{cls.__name__}.{_name}", exc)
                return None

        setattr(cls, name, wrapper)
    cls._qt_safe_wrapped = names
    return cls


class _DanmakuItem:
    """一条滚动弹幕：文案、状态色与 HUD 小牌的各个组成段。"""

    __slots__ = ("text", "color", "offset", "width", "icon", "head", "body", "seed")

    def __init__(
        self,
        text: str,
        color: str,
        offset: float,
        width: float,
        icon: str = "dot",
        head: str = "",
        body: str = "",
        seed: float = 0.0,
    ):
        self.text = text
        self.color = color
        self.offset = offset
        self.width = width
        self.icon = icon
        self.head = head
        self.body = body
        self.seed = seed


class _DanmakuLanes:
    """屏内弹幕的轨道，条数随屏幕高度动态伸缩。

    rows = [[_DanmakuItem, ...], ...]，下标越小越靠上。轨道多了弹幕才
    能散开，不会两行挤成一团。
    """

    __slots__ = ("rows",)

    def __init__(self, count: int = 2):
        self.rows = [[] for _ in range(max(1, count))]

    def resize(self, count: int) -> None:
        """屏幕尺寸变了就调整轨道数：多退少补，已有条目尽量保留在原轨。"""
        count = max(1, int(count))
        if count == len(self.rows):
            return
        if count > len(self.rows):
            self.rows.extend([] for _ in range(count - len(self.rows)))
        else:
            # 收轨时把被裁掉轨道里的条目并回最后一轨（就近，不丢内容）
            overflow = []
            for lane in self.rows[count:]:
                overflow.extend(lane)
            self.rows = self.rows[:count]
            if overflow and self.rows:
                self.rows[-1].extend(overflow)


def _motion_enabled() -> bool:
    """尊重系统的「显示动画」偏好；关掉时一切直接落到终态。"""
    import sys

    if sys.platform != "win32":
        return True
    try:
        import ctypes

        enabled = ctypes.c_int(1)
        ok = ctypes.windll.user32.SystemParametersInfoW(
            0x1042, 0, ctypes.byref(enabled), 0
        )
        return bool(enabled.value) if ok else True
    except Exception:
        return True


def _has_battery() -> bool:
    """本机是否是可电池供电设备（台式机返回 False）。

    用来决定「电池模式降帧」开关是否对用户有意义；台式机上永远不触发，
    设置页据此给出提示而不是摆一个假装生效的开关。
    """
    try:
        import psutil

        return psutil.sensors_battery() is not None
    except Exception:
        return False


def _on_battery_power() -> bool:
    """当前是否用电池（没电池 / 读不到一律当插电，避免误降帧）。"""
    try:
        import psutil

        battery = psutil.sensors_battery()
        if battery is None:
            return False
        return not battery.power_plugged
    except Exception:
        return False


# 闲时帧率档位 → 定时器间隔（毫秒）。忙时固定 33ms 不受此影响。
IDLE_FPS_OPTIONS = (("省电", 8), ("均衡", 12), ("顺滑", 24))
IDLE_FALLBACK_MS = 125  # 配置缺失/非法时的默认值（8fps）


@_qt_safe_callbacks
class _AgentCard(QWidget):
    """悬停浮出的会话名单：只在需要看细节时才出现。"""

    ROW = 44
    WIDTH = 304
    HEADER = 30
    FOOTER = 20
    MAX_ROWS = 8

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.ToolTip | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint,
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._sessions: List[AgentSession] = []
        self._now = time.time()
        self._hint = "单击机器人回到该会话 · 拖动可移动小电脑"

    def set_sessions(self, sessions: List[AgentSession], now: float) -> None:
        self._sessions = list(sessions)
        self._now = now
        shown = min(self.MAX_ROWS, len(self._sessions))
        height = (
            self.HEADER
            + self.FOOTER
            + 6
            + max(1, shown) * self.ROW
        )
        self.setFixedSize(self.WIDTH, height)
        self.update()

    def set_hint(self, hint: str) -> None:
        self._hint = hint
        self.update()

    def _rows(self):
        return self._sessions[: self.MAX_ROWS]

    def _provider_label(self, session: AgentSession) -> str:
        if session.provider is None:
            return ""
        value = getattr(session.provider, "value", str(session.provider))
        return {"workbuddy": "WB", "harness": "HARNESS"}.get(value, value.upper())

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)

        painter.setPen(QPen(QColor(0, 0, 0, 110), 1))
        painter.setBrush(QColor(20, 18, 13, 248))
        painter.drawRoundedRect(rect, 9, 9)

        sessions = self._sessions
        rows = self._rows()

        # ---- 标题条：几个会话、各平台几只 ----
        counts: dict = {}
        for s in sessions:
            key = getattr(s.provider, "value", "generic") if s.provider else "generic"
            counts[key] = counts.get(key, 0) + 1
        parts = []
        if counts.get("workbuddy"):
            parts.append(f"WorkBuddy ×{counts['workbuddy']}")
        if counts.get("harness"):
            parts.append(f"Harness ×{counts['harness']}")
        head = f"{len(sessions)} 个会话 · " + " · ".join(parts)
        painter.setFont(art._cjk(10.5))
        painter.setPen(QColor(226, 214, 188, 235))
        painter.drawText(
            QRectF(13, 4, self.WIDTH - 26, 20), Qt.AlignLeft | Qt.AlignVCenter, head
        )
        painter.setPen(QPen(QColor(255, 255, 255, 18), 1))
        painter.drawLine(
            QPointF(12, self.HEADER - 2), QPointF(self.WIDTH - 12, self.HEADER - 2)
        )

        if not rows:
            painter.setFont(art._cjk(11.5))
            painter.setPen(QColor(200, 190, 165, 210))
            painter.drawText(
                rect.adjusted(13, 0, -13, 0), Qt.AlignVCenter, "没有正在运行的会话"
            )
            return

        for index, session in enumerate(rows):
            top = self.HEADER + 3 + index * self.ROW
            color = QColor(STATE_COLOR.get(session.state, art.AMBER))
            just_done = session.just_done(self._now) and session.state is AgentState.WAITING
            if just_done:
                color = QColor(art.PHOSPHOR)

            # 状态圆点
            painter.setPen(Qt.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(QPointF(15, top + 9), 3.2, 3.2)

            # 平台徽章
            badge = self._provider_label(session)
            if badge:
                painter.setFont(art._mono(7.0, bold=True))
                painter.setBrush(QColor(255, 255, 255, 26))
                painter.setPen(Qt.NoPen)
                bw = 12 + len(badge) * 5
                painter.drawRoundedRect(QRectF(24, top + 1, bw, 14), 4, 4)
                painter.setPen(QColor(210, 199, 173, 230))
                painter.drawText(
                    QRectF(24, top + 1, bw, 14), Qt.AlignCenter, badge
                )

            # 标题 + 状态标签同行
            title_x = 24 + (len(badge) * 5 + 16 if badge else 0)
            title_color = QColor(art.PHOSPHOR if just_done else QColor(244, 235, 214, 242))
            painter.setFont(art._cjk(11.5))
            painter.setPen(title_color)
            title_w = self.WIDTH - title_x - 70
            title = art.elide(session.display_title, 14, 22)
            painter.drawText(
                QRectF(title_x, top, title_w, 17),
                Qt.AlignLeft | Qt.AlignVCenter,
                title,
            )
            state_label = (
                "刚完成" if just_done else session.state_label
            )
            painter.setFont(art._cjk(9.5))
            painter.setPen(color)
            painter.drawText(
                QRectF(self.WIDTH - 78, top, 64, 17),
                Qt.AlignRight | Qt.AlignVCenter,
                state_label,
            )

            # 第二行：耗时 · 项目
            meta = " · ".join(
                part
                for part in (session.age_text(self._now), session.project)
                if part
            )
            painter.setFont(art._mono(8.5, bold=False))
            painter.setPen(QColor(168, 154, 126, 225))
            painter.drawText(
                QRectF(title_x, top + 17, self.WIDTH - title_x - 14, 12),
                Qt.AlignLeft | Qt.AlignVCenter,
                art.elide(meta, 24, 46),
            )

            # 第三行：详情
            if session.detail:
                painter.setFont(art._cjk(9.0))
                painter.setPen(QColor(150, 140, 118, 200))
                painter.drawText(
                    QRectF(24, top + 30, self.WIDTH - 38, 13),
                    Qt.AlignLeft | Qt.AlignVCenter,
                    art.elide(session.detail, 20, 42),
                )

        # ---- 底部提示 ----
        if len(sessions) > 5:
            hint = f"还有 {len(sessions) - 5} 个会话 · "
        else:
            hint = ""
        hint += self._hint
        painter.setFont(art._cjk(8.5))
        painter.setPen(QColor(150, 140, 118, 170))
        painter.drawText(
            QRectF(13, self.height() - self.FOOTER, self.WIDTH - 26, self.FOOTER),
            Qt.AlignLeft | Qt.AlignVCenter,
            hint,
        )


class _SpriteSpeechBubble(QWidget):
    """小精灵的台词气泡：单独浮在桌宠身旁，不遮住屏幕里正在表演的小精灵。"""

    _TEXT_WIDTH = 292.0
    _MARGIN = 5
    _TAIL = 10
    _PAD_X = 13
    _PAD_Y = 10
    _RADIUS = 11
    _BADGE_PX = 42.0
    _BADGE_GAP = 9.0

    def __init__(self, anchor: QWidget):
        flags = (
            Qt.ToolTip
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus
            | Qt.WindowTransparentForInput
        )
        super().__init__(anchor, flags)
        self._anchor = anchor
        self._text = ""
        self._below = False
        self._tail_x = 0.0
        self._font = QFont("Microsoft YaHei UI")
        self._font.setPixelSize(14)
        self._font.setWeight(QFont.Weight.Medium)
        self._lines: list[str] = []
        self._badge_id = ""
        self._badge_pixmap = QPixmap()
        self._badge_rect = QRectF()
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)
        self.hide()

    def _wrap(self, text: str) -> list[str]:
        metrics = QFontMetricsF(self._font)
        lines: list[str] = []
        current = ""
        for char in text:
            trial = current + char
            if current and metrics.horizontalAdvance(trial) > self._TEXT_WIDTH:
                # 标点不落在新行开头，宁可让它跟着上一行多伸一点点。
                if char in "，。！？：；、）」』”’…":
                    lines.append(trial)
                    current = ""
                else:
                    lines.append(current)
                    current = char
            elif char in "！？。：；" and trial:
                # 一句报完就换行，别把“壳里的光…”拆在半个词中间。
                lines.append(trial)
                current = ""
            else:
                current = trial
        if current:
            lines.append(current)
        return lines or [""]

    def show_speech(self, text: str, seconds: float, *, badge_id: str = "") -> None:
        self._text = str(text or "")
        if not self._text:
            self.hide()
            return
        self._badge_id = str(badge_id or "") if str(badge_id or "") in MEDAL_BY_ID else ""
        if self._badge_id:
            # 新徽章报喜时，把刚点亮的那枚彩色像素徽章也亮在气泡里。
            from .medal_art import medal_pixmap

            self._badge_pixmap = medal_pixmap(
                self._badge_id,
                unlocked=True,
                size=int(self._BADGE_PX),
                ratio=self.devicePixelRatioF(),
            )
        else:
            self._badge_pixmap = QPixmap()
        self._badge_rect = QRectF()
        self._lines = self._wrap(self._text)
        metrics = QFontMetricsF(self._font)
        line_height = metrics.lineSpacing()
        width = max(metrics.horizontalAdvance(line) for line in self._lines)
        text_w = min(self._TEXT_WIDTH, width)
        icon_space = self._BADGE_PX + self._BADGE_GAP if self._badge_id else 0.0
        self._body_h = len(self._lines) * line_height + self._PAD_Y * 2
        self._line_height = line_height
        self.resize(
            int(math.ceil(text_w + icon_space + self._PAD_X * 2 + self._MARGIN * 2)),
            int(math.ceil(self._body_h + self._TAIL + self._MARGIN * 2)),
        )
        self.reposition()
        self.show()
        self.raise_()
        self.update()
        self._timer.start(max(1000, int(max(1.0, float(seconds)) * 1000)))

    def reposition(self) -> None:
        if not self.isVisible() and not self._text:
            return
        anchor = self._anchor
        screen = anchor.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        origin = anchor.mapToGlobal(QPoint(0, 0))
        width, height = self.width(), self.height()
        x = origin.x() + anchor.width() // 2 - width // 2
        x = max(area.left() + 8, min(x, area.right() - width - 8))
        above = origin.y() - height - 2
        below = origin.y() + anchor.height() + 2
        if above >= area.top() + 8:
            self._below = False
            y = above
        elif below + height <= area.bottom() - 8:
            self._below = True
            y = below
        else:
            self._below = False
            y = max(area.top() + 8, above)
        self.move(x, y)
        center = origin.x() + anchor.width() // 2 - x
        inset = self._MARGIN + self._RADIUS + 9
        self._tail_x = max(inset, min(center, width - inset))
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        margin, tail = self._MARGIN, self._TAIL
        body = QRectF(
            margin,
            margin + (tail if self._below else 0),
            self.width() - margin * 2,
            self._body_h,
        )
        if self._below:
            triangle = QPolygonF([
                QPointF(self._tail_x - 7, body.top() + 1),
                QPointF(self._tail_x, body.top() - tail),
                QPointF(self._tail_x + 7, body.top() + 1),
            ])
        else:
            triangle = QPolygonF([
                QPointF(self._tail_x - 7, body.bottom() - 1),
                QPointF(self._tail_x, body.bottom() + tail),
                QPointF(self._tail_x + 7, body.bottom() - 1),
            ])
        shape = QPainterPath()
        shape.addRoundedRect(body, self._RADIUS, self._RADIUS)
        tail_path = QPainterPath()
        tail_path.addPolygon(triangle)
        shape = shape.united(tail_path)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(48, 32, 12, 42))
        painter.translate(0, 2)
        painter.drawPath(shape)
        painter.translate(0, -2)
        painter.setPen(QPen(QColor("#634622"), 1.35))
        painter.setBrush(QColor("#FFF5D8"))
        painter.drawPath(shape)
        painter.setFont(self._font)
        painter.setPen(QColor("#3B2917"))
        metrics = QFontMetricsF(self._font)
        text_left = body.left() + self._PAD_X
        if not self._badge_pixmap.isNull():
            self._badge_rect = QRectF(
                text_left,
                body.top() + (body.height() - self._BADGE_PX) / 2,
                self._BADGE_PX,
                self._BADGE_PX,
            )
            painter.drawPixmap(
                self._badge_rect,
                self._badge_pixmap,
                QRectF(self._badge_pixmap.rect()),
            )
            text_left += self._BADGE_PX + self._BADGE_GAP
        baseline = body.top() + self._PAD_Y + metrics.ascent()
        for line in self._lines:
            painter.drawText(QPointF(text_left, baseline), line)
            baseline += self._line_height
        painter.end()


@_qt_safe_callbacks
class FloatingBall(QWidget):
    """始终置顶的小窗：桌面小电脑或 CPU 圆片，兼作「界面已收起」的指示器。"""

    activated = Signal()
    hiddenRequested = Signal()
    quitRequested = Signal()
    movedTo = Signal(QPoint)
    scaleChanged = Signal(float)
    styleChanged = Signal(str)
    watchChanged = Signal(bool)
    sessionActivated = Signal(str)
    snapChanged = Signal(bool)
    danmakuChanged = Signal(bool)
    weatherRequested = Signal()  # 下档（天气视图）点屏幕：打开工具箱的天气详情页
    waterRequested = Signal()    # 水屏点屏幕：唤起工具箱的喝水页
    spriteRequested = Signal()   # 小精灵模式双击精灵本体：打开小精灵面板
    spriteInteracted = Signal(str)  # 小精灵模式单击/菜单互动：带动作名（pet/play/feed…）
    miniModeChanged = Signal(str)  # 小电脑模式：agent / sprite
    spriteFocusRequested = Signal(str)  # 专注操作：start:25 / pause / resume / finish / cancel
    spriteQuietChanged = Signal(bool)  # 小精灵勿扰模式开关

    def __init__(self, title: str = "黄拉丁工具箱", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.title = title
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        # 手形光标只在机器人身上给（见 mouseMoveEvent）：需要不按键也收到移动事件
        self.setMouseTracking(True)
        self.setCursor(Qt.ArrowCursor)
        self.setToolTip("单击打开工具箱 · 拖动可移动 · Ctrl+滚轮缩放 · 右键更多")

        self._style = "crt"
        self._shell = art.DEFAULT_SHELL
        self._scale = art.DEFAULT_SCALE
        self._sessions: List[AgentSession] = []
        self._watching = True
        # 屏幕视图：lever 拨杆控制。上档="agent"（监视 agent），下档="weather"（天气详情）
        # 工具箱进入喝水页时临时切到 "water"（像素水屏），退出自动切回
        self._view = "agent"
        self._view_before_water: str | None = None
        # 水屏数据 + 共享物理（与喝水页同一套水体物理）
        self._water_data: dict = {"ratio": 0.0, "count": 0, "due": False, "seconds": None}
        self._water_physics = WaterPhysics()
        self._water_burst = 0.0
        self._water_burst_start = 0.0
        # 天气角标：屏幕右上角的一行小字（像素图标 + 温度 + 城市），可空
        self._weather: Optional[object] = None
        self._weather_city: str = ""
        # 小电脑屏幕的双模式：agent（原 AI 监视）/ sprite（屏幕小精灵）
        self._mini_mode = "agent"
        self._sprite_snapshot: dict = {}
        # 小精灵动画事件：刚被点一下 / 刚涨字或进化，用于触发蹦跳、爱心与彩纸。
        self._sprite_poke_at = -1.0
        self._sprite_celebrate_at = -1.0
        self._sprite_prev_words: Optional[int] = None
        self._sprite_prev_xp: Optional[int] = None
        self._sprite_prev_level: Optional[int] = None
        self._sprite_animator = SpriteAnimator()
        self._sprite_seen_events: set = set()
        self._sprite_quiet = False
        self._sprite_animation = "normal"
        # 小精灵台词气泡：日常事件、互动台词和每日任务庆祝都从这里冒出来。
        self._sprite_speech_text = ""
        self._sprite_speech_badge_id = ""
        self._sprite_speech_until = -1.0
        self._sprite_speech_popup: Optional[_SpriteSpeechBubble] = None
        self._sprite_event_speech_day = ""
        # 一次写入可能同时点亮好几枚（例如第一字、第一页和百字）。逐枚念完，
        # 不把其余徽章当成「已经提醒过」而悄悄咽掉。
        self._sprite_badge_queue: List[str] = []
        self._sprite_badge_current = ""
        self._sprite_badge_paused_remaining: Optional[float] = None
        self._sprite_badge_timer = QTimer(self)
        self._sprite_badge_timer.setSingleShot(True)
        self._sprite_badge_timer.timeout.connect(self._show_next_sprite_badge_announcement)
        # 造型按来源分开存：米色的 WorkBuddy 与蓝色的 Harness 可以各挑各的形状
        self._robot_skins: dict = {}

        self._cpu = 0.0
        self._mem = 0.0
        self._draw_cpu = 0.0
        self._draw_mem = 0.0
        self._hover = 0.0
        self._press = 0.0
        self._enter = 1.0
        self._drag_offset: Optional[QPoint] = None
        self._dragged = False
        self._pressed_session: Optional[str] = None
        self._cells: List[tuple[QRectF, AgentSession]] = []
        self._lever_hit: Optional[QRectF] = None
        self._pressed_lever = False
        self._shell_cache: Optional[QPixmap] = None
        self._shell_key: Optional[tuple] = None
        self._overlay_cache: Optional[QPixmap] = None
        self._overlay_key: Optional[tuple] = None
        self._orb_base_cache: Optional[QPixmap] = None
        self._orb_base_key: Optional[tuple] = None
        self._sprite_cache: dict = {}
        self._robot_cache: dict = {}
        self._sprite_frame_cache: Optional[tuple] = None
        self._sprite_frame_qimage = QImage()
        self._role_reuse = True
        self._scene_cache: Optional[QPixmap] = None
        self._scene_key: Optional[tuple] = None

        # 完成反馈：横幅 + 整屏闪光 + 外壳绿晕，都是为了"抬眼就知道谁干完了"
        self._done_seen: dict = {}
        self._primed = False
        self._banner_text = ""
        self._banner_start = 0.0
        self._flash_until = 0.0

        # 窗口边缘吸附：拖到别的窗口边就贴上去，目标移动时跟着走
        self._snap_enabled = True
        self._snapped_hwnd: Optional[int] = None
        self._snapped_side = ""
        self._snap_timer: Optional[QTimer] = None

        # 桌面摆放：是否压在其他窗口之上；空闲时降透明度，别一直抢视线
        self._on_top = True
        self._idle_dim = False
        self._idle_timer = QTimer(self)
        self._idle_timer.setSingleShot(True)
        self._idle_timer.setInterval(6000)
        self._idle_timer.timeout.connect(self._on_idle_timeout)

        # 屏内弹幕：机器人身后滚动的 agent 信息，可开关
        self._danmaku = True
        self._lanes = _DanmakuLanes()
        self._last_danmaku = 0.0

        # 数值缓动：读数跳变时过渡一段，避免数字闪（仅圆片外观用）
        self._cpu_anim = QVariantAnimation(self)
        self._cpu_anim.setDuration(520)
        self._cpu_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._cpu_anim.valueChanged.connect(self._on_cpu_tick)
        self._mem_anim = QVariantAnimation(self)
        self._mem_anim.setDuration(520)
        self._mem_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._mem_anim.valueChanged.connect(self._on_mem_tick)

        # 悬停 / 按下 / 入场：三套曲线各管一件事，互不抢占
        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setDuration(180)
        self._hover_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._hover_anim.valueChanged.connect(self._on_hover_tick)
        self._press_anim = QVariantAnimation(self)
        self._press_anim.setDuration(110)
        self._press_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._press_anim.valueChanged.connect(self._on_press_tick)
        self._enter_anim = QVariantAnimation(self)
        self._enter_anim.setDuration(220)
        self._enter_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._enter_anim.valueChanged.connect(self._on_enter_tick)

        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(180)
        self._fade.setEasingCurve(QEasingCurve.OutCubic)
        self._fade.finished.connect(self._on_fade_done)
        self._fade_target = 1.0

        # 圆片的占用采样（切到小电脑外观时不用 CPU 读数，直接停表）
        psutil.cpu_percent(interval=0.08)
        self._timer = QTimer(self)
        self._timer.setInterval(2000)
        self._timer.timeout.connect(self.refresh)

        # 动画时钟：30fps 忙时 / 可配置闲时 / 无会话停表
        self._clock = QTimer(self)
        # 默认 CoarseTimer 允许提前/延后数毫秒触发，叠在透明窗口上会看出节奏发飘。
        # 动画本来就只在可见且需要运动时运行，用精确计时换稳定的帧间隔。
        self._clock.setTimerType(Qt.PreciseTimer)
        self._clock.setInterval(33)
        self._clock.timeout.connect(self._on_clock_tick)

        # 帧率策略：闲时档位（8/12/24fps）+ 电池模式自动再降一档
        self._idle_fps = 8
        self._battery_saver = True

        # 秒针相位积分器：让秒针转速能平滑跟随 agent 忙碌程度，避免转速突变跳针
        self._hand_phase = 0.0      # 累计角度（弧度）
        self._hand_last = 0.0       # 上一帧时间戳

        # 金额悬停名单
        self._card = _AgentCard()
        self._card_timer = QTimer(self)
        self._card_timer.setSingleShot(True)
        self._card_timer.setInterval(320)
        self._card_timer.timeout.connect(self._show_card)

        # 吸附后的跟随：目标窗口移动时跟着贴；它关闭/最小化就松开
        self._snap_timer = QTimer(self)
        self._snap_timer.setInterval(250)
        self._snap_timer.timeout.connect(self._follow_snap)

        # 精灵本体命中区由绘制时写入；单击等一个双击间隔再互动，避免双击时
        # 第一次松开先误触「摸摸头」——双击只负责打开精灵面板。
        self._sprite_hit = QRectF()
        self._sprite_press_in_body = False
        self._sprite_cache_used = False
        self._pressed_sprite = False
        # 双击抬手时 Qt 还会再发一次 mouseRelease；这次不能又排进单击互动，
        # 也不能被误当成点空白处而唤出工具箱。
        self._suppress_sprite_release = False
        self._sprite_click_timer = QTimer(self)
        self._sprite_click_timer.setSingleShot(True)
        try:
            delay = int(QApplication.doubleClickInterval())
        except Exception:
            delay = 400
        self._sprite_click_timer.setInterval(max(180, min(600, delay or 400)))
        self._sprite_click_timer.timeout.connect(self._on_sprite_click_timeout)

        self._apply_size()
        self.move_to_saved(None)
        self.refresh()

    def _on_clock_tick(self) -> None:
        """统一时钟：水屏时推进水体物理，其余视图只重绘。"""
        self._clock_frame = time.monotonic()
        self._clock_frame = time.monotonic()
        if self._view == "water":
            # 用真实墙钟计算 dt，掉帧时物理不会变慢/跳步
            now = time.monotonic()
            dt = min(0.12, max(0.01, now - getattr(self, "_water_last_tick", now)))
            self._water_last_tick = now
            self._water_physics.step(dt)  # 真实秒数，动画相位不能跳
            elapsed = now - self._water_burst_start
            self._water_burst = max(0.0, 1.0 - elapsed / 0.9) if elapsed < 0.9 else 0.0
        if self._mini_mode == "sprite" and self._view == "agent":
            # 交互兴奋期结束就收回省电档位，同时释放气泡到期的常驻缓存。
            self._sync_clock()
        self.update()

    # ------------------------------------------------------------------
    # 外观 / 尺寸
    # ------------------------------------------------------------------

    @property
    def ball_style(self) -> str:
        """当前外观。名字不能叫 style：QWidget.style() 是 Qt 自己的，
        同名属性会把它盖掉，别处一调就拿到字符串。"""
        return self._style

    @property
    def robot_skins(self) -> dict:
        """按平台分开的造型表：{"workbuddy": "classic", "harness": "classic"}。"""
        return dict(self._robot_skins)

    def skin_for(self, provider) -> str:
        """这只机器人该用哪个造型：没单独设就落回默认那套。"""
        default = self._robot_skins.get("default", art.DEFAULT_SKIN)
        if provider is None:
            return default
        key = getattr(provider, "value", str(provider))
        return self._robot_skins.get(key, default)

    def set_robot_skins(self, skins: dict) -> None:
        """换造型表：精灵是按造型画好的位图，必须整批作废。"""
        cleaned = {
            str(key): art.robot_skin(value) for key, value in dict(skins or {}).items()
        }
        if cleaned == self._robot_skins:
            return
        self._robot_skins = cleaned
        self._sprite_cache.clear()
        self.update()

    def set_robot_skin(self, skin: str) -> None:
        """兼容旧调用：只给没单独设过的平台改默认造型。"""
        skin = art.robot_skin(skin)
        merged = {key: value for key, value in self._robot_skins.items()}
        merged["default"] = skin
        self.set_robot_skins(merged)

    @property
    def shell_style(self) -> str:
        """外壳方案：监视器 / 麦金塔 / 红白电视 / 木纹电视。"""
        return self._shell

    @property
    def scale(self) -> float:
        return self._scale

    def set_style(self, style: str) -> None:
        style = "crt" if style == "crt" else "orb"
        if self._mini_mode == "sprite":
            style = "crt"
        if style == self._style:
            return
        self._style = style
        if style == "orb":
            self._timer.start()
            self.refresh()
        else:
            self._timer.stop()  # 小电脑不看 CPU，别为它每 2 秒唤醒一次
        self._apply_size()
        self._sync_clock()
        self._card.hide()
        self.update()

    def set_scale(self, scale: float, persist: bool = False) -> None:
        scale = max(0.6, min(2.0, float(scale)))
        if abs(scale - self._scale) < 0.001:
            return
        self._scale = scale
        self._apply_size()
        if persist:
            self.scaleChanged.emit(scale)
        self.update()

    def set_watching(self, watching: bool) -> None:
        self._watching = bool(watching)
        self._sync_clock()
        self.update()

    def set_snap_enabled(self, enabled: bool) -> None:
        """开关窗口边缘吸附。关掉时若正吸附着，也一并松开。"""
        self._snap_enabled = bool(enabled)
        if not self._snap_enabled:
            self._release_snap()

    def snap_enabled(self) -> bool:
        return self._snap_enabled

    def set_always_on_top(self, enabled: bool) -> None:
        """是否压在所有普通窗口之上。

        `setWindowFlags` 在 Windows 上会重建原生窗口（顺带隐藏它），
        所以必须先记住可见性，改完立刻 show 回来，否则球会凭空消失。
        """
        enabled = bool(enabled)
        if enabled == self._on_top:
            return
        self._on_top = enabled
        visible = self.isVisible()
        flags = self.windowFlags()
        if enabled:
            flags |= Qt.WindowStaysOnTopHint
        else:
            flags &= ~Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        if visible:
            self.show()
            self.raise_()
            self._sync_clock()

    def always_on_top(self) -> bool:
        return self._on_top

    def set_idle_dim(self, enabled: bool) -> None:
        """空闲变淡：鼠标离开一会儿就把整个球降到半透明。"""
        self._idle_dim = bool(enabled)
        if not self._idle_dim:
            self._idle_timer.stop()
            if self.isVisible() and self.windowOpacity() < 0.99:
                self._fade_to(1.0)
            return
        if self.isVisible():
            self._idle_timer.start()

    def idle_dim(self) -> bool:
        return self._idle_dim

    def _fade_to(self, value: float) -> None:
        """只改透明度，不改去留：_fade_target 保持在 1，淡出到 0 才 hide。"""
        self._fade_target = 1.0 if value > 0.01 else 0.0
        self._fade.stop()
        self._fade.setStartValue(float(self.windowOpacity()))
        self._fade.setEndValue(value)
        self._fade.start()

    def _on_idle_timeout(self) -> None:
        if not self._idle_dim or not self.isVisible():
            return
        if self._drag_offset is not None or self.underMouse():
            self._idle_timer.start()
            return
        self._fade_to(0.45)

    def set_danmaku(self, enabled: bool) -> None:
        self._danmaku = bool(enabled)
        if not self._danmaku:
            self._lanes = _DanmakuLanes()
        self.update()

    def danmaku(self) -> bool:
        return self._danmaku

    # ------------------------------------------------------------------
    # 帧率策略
    # ------------------------------------------------------------------

    def set_idle_fps(self, fps: int) -> None:
        """设置闲时帧率档位；只接受预设值，其它一律回落到 8fps。"""
        allowed = {value for _label, value in IDLE_FPS_OPTIONS}
        self._idle_fps = int(fps) if int(fps) in allowed else 8
        self._sync_clock()

    def set_battery_saver(self, enabled: bool) -> None:
        """电池供电时是否自动把闲时帧率再压一档（最低 5fps）。"""
        self._battery_saver = bool(enabled)
        self._sync_clock()

    def _idle_interval_ms(self) -> int:
        """算出当前该用的闲时帧间隔；电池模式额外降档。"""
        interval = max(1, int(round(1000.0 / self._idle_fps)))
        if self._battery_saver and _on_battery_power():
            interval = max(interval * 2, 200)  # 电池上再减半，最低 5fps
        return min(interval, IDLE_FALLBACK_MS * 4)  # 上限 500ms，别卡成幻灯片

    def battery_saver_active(self) -> bool:
        """给设置页回显：当前是否真的处在电池降帧状态。"""
        return self._battery_saver and _on_battery_power()

    def set_weather(self, report, city: str = "") -> None:
        """设置屏幕右上角的天气角标数据；report 为 None 则隐藏角标。"""
        self._weather = report
        self._weather_city = city or ""
        self.update()

    def mini_mode(self) -> str:
        return self._mini_mode

    def set_mini_mode(self, mode: str) -> None:
        mode = "sprite" if mode == "sprite" else "agent"
        if mode == self._mini_mode:
            return
        self._sprite_click_timer.stop()
        self._sprite_hit = QRectF()
        self._sprite_glass = QPainterPath()
        self._sprite_mask = QImage()
        self._sprite_grid = QImage()
        self._sprite_glass = QPainterPath()
        self._sprite_hit = QRectF()
        self._sprite_scale = 1.0
        self._sprite_press_in_body = False
        if self._drag_offset is not None:
            self._drag_offset = None
            self._dragged = False
            self._ease_to(self._press_anim, self._press, 0.0)
        self._mini_mode = mode
        if mode != "sprite":
            self._cancel_sprite_badge_playback()
        self._cells = []
        self._pressed = None
        if mode == "sprite":
            self._hide_agent_card()
            if self._view != "agent":
                self.set_view("agent")
            if self._style != "crt":
                self.set_style("crt")
            self._sprite_animator.reset()
        self._sync_clock()
        self._restore_sprite_speech_visibility()
        self._update_sprite_tooltip()
        self.update()

    def set_sprite_preferences(self, *, quiet: bool = False, animation: str = "normal") -> None:
        """应用主窗口下发的勿扰与动画强度设置。"""
        self._sprite_quiet = bool(quiet)
        level = animation if animation in ("calm", "normal", "lively") else "normal"
        self._sprite_animation = level
        self._sprite_animator.set_activity(level)
        if self._sprite_quiet:
            # 勿扰期间不积攒徽章：关掉勿扰后也不要突然补播沉默期间的通知。
            self._cancel_sprite_badge_playback()
            self._hide_agent_card()
        self._restore_sprite_speech_visibility()
        self._update_sprite_tooltip()
        self._sync_clock()
        self.update()

    def sprite_quiet(self) -> bool:
        return self._sprite_quiet

    def set_sprite_snapshot(self, snapshot: dict) -> None:
        """小精灵快照只影响屏幕内容与提示气泡，不重建窗口。"""
        previous = self._sprite_snapshot
        self._sprite_snapshot = dict(snapshot or {})
        stage = self._sprite_snapshot.get("stage") or {}
        words = int(self._sprite_snapshot.get("docs_words", 0) or 0)
        xp = int(self._sprite_snapshot.get("total_xp", 0) or 0)
        level = int(stage.get("level", 1) or 1)
        prev_stage = previous.get("stage") or {}
        prev_words = self._sprite_prev_words
        if prev_words is None:
            prev_words = int(previous.get("docs_words", 0) or 0) if previous else None
        prev_xp = self._sprite_prev_xp
        if prev_xp is None and previous:
            prev_xp = int(previous.get("total_xp", 0) or 0)
        prev_level = self._sprite_prev_level
        prev_level = (
            prev_level
            if prev_level is not None
            else (int(prev_stage.get("level", 1) or 1) if previous else None)
        )
        now = time.time()
        grew = any(
            old is not None and new > old
            for old, new in ((prev_words, words), (prev_xp, xp), (prev_level, level))
        )
        level_up = prev_level is not None and level > prev_level
        if grew:
            self._sprite_celebrate_at = now
        event_action = self._consume_sprite_events(now)
        if level_up:
            self._sprite_animator.trigger("evolve", now)
        elif grew and prev_words is not None and event_action not in ("celebrate", "evolve"):
            self._sprite_animator.trigger("grow", now)
        old_task = previous.get("daily_task") or {}
        new_task = self._sprite_snapshot.get("daily_task") or {}
        if new_task.get("done") and not old_task.get("done") and not self._sprite_quiet:
            self._sprite_celebrate_at = now
            self._sprite_animator.trigger("celebrate", now)
            self.set_sprite_speech("每日小任务完成啦，彩蛋已经写进今天的日记～", 5.0)
        self._sprite_prev_words = words
        self._sprite_prev_xp = xp
        self._sprite_prev_level = level
        self._update_sprite_tooltip()
        if self._mini_mode == "sprite":
            self._sync_clock()
            self.update()

    def _consume_sprite_events(self, now: float) -> str:
        """把快照里还没播过的成长/成就事件变成一次动作；首次加载不补播历史。"""
        events = self._sprite_snapshot.get("pending_events") or []
        ids = {
            str(event.get("id"))
            for event in events
            if isinstance(event, dict) and event.get("id")
        }
        if not self._sprite_seen_events and self._sprite_prev_words is None:
            self._sprite_seen_events = ids
            return ""
        fresh = [
            event
            for event in events
            if isinstance(event, dict) and str(event.get("id")) not in self._sprite_seen_events
        ]
        self._sprite_seen_events = ids
        if not fresh or self._sprite_quiet:
            return ""
        # 一次只播最重要的那个，避免连续触发时动作互相覆盖。
        priority = {"evolve": 4, "achievement": 3, "goal": 3, "tick": 2, "grow": 2}
        kind = max(
            (str(event.get("kind") or "") for event in fresh),
            key=lambda value: priority.get(value, 1),
        )
        action = EVENT_ACTIONS.get(kind, "")
        if action:
            self._sprite_animator.trigger(action, now)
        # 新徽章点亮时，小精灵亲口把刚刚拿到的每一枚都念出来。
        # 现在与过去的事件格式都兼容：优先按 id 查画馆里的正式标题和台词。
        new_badges = [
            event for event in fresh if str(event.get("kind") or "") == "achievement"
        ]
        if new_badges:
            announcements: List[str] = []
            for event in new_badges:
                medal = MEDAL_BY_ID.get(str(event.get("achievement_id") or ""))
                title = str((medal or {}).get("title") or event.get("title") or "新徽章").strip()
                line = str((medal or {}).get("sprite") or "").strip()
                if title:
                    announcements.append(f"新徽章「{title}」点亮了！{line}")
            if announcements:
                self._queue_sprite_badge_announcements(announcements)
        return action

    def play_sprite_event(self, action: str) -> None:
        """外部面板/菜单触发的互动动作：立刻演一遍并启动帧时钟。"""
        now = time.time()
        mapped = self._sprite_animator.trigger(action, now)
        if mapped in ("pet", "play", "feed", "pose", "highfive", "eraser", "read"):
            self._sprite_poke_at = now
        self._sync_clock()
        self.update()

    def set_sprite_speech(self, text: str, seconds: float = 4.0) -> bool:
        """在小精灵身旁冒出一句台词；返回气泡这次是否真的显示出来。"""
        clean = " ".join(str(text or "").split())
        if self._sprite_quiet:
            self._cancel_sprite_badge_playback()
            return False
        if not clean:
            # 空台词直接忽略，不能借一次空更新把正在报喜的徽章赶到队尾。
            return False
        # 新互动/提醒立即显示；正在念的徽章暂放回队首，其余待它说完再接着念。
        # 不能丢掉刚解锁的徽章：完成互动往往同时触发了新徽章。
        if self._sprite_badge_current and clean != self._sprite_badge_current:
            interrupted = self._sprite_badge_current
            self._sprite_badge_timer.stop()
            self._sprite_badge_paused_remaining = None
            if interrupted not in self._sprite_badge_queue:
                self._sprite_badge_queue.insert(0, interrupted)
            self._sprite_badge_current = ""
        badge_id = self._badge_id_for_announcement(clean) if clean == self._sprite_badge_current else ""
        shown = self._show_sprite_speech(clean, seconds, badge_id=badge_id)
        self._defer_sprite_badge_queue_to_speech()
        return shown

    def _show_sprite_speech(self, clean: str, seconds: float, *, badge_id: str = "") -> bool:
        if self._sprite_quiet or not clean:
            return False
        self._sprite_speech_text = clean[:56]
        self._sprite_speech_badge_id = str(badge_id or "")
        duration = max(1.0, float(seconds))
        self._sprite_speech_until = time.time() + duration
        shown = False
        if self._sprite_speech_can_show():
            if self._sprite_speech_popup is None:
                self._sprite_speech_popup = _SpriteSpeechBubble(self)
            self._sprite_speech_popup.show_speech(
                self._sprite_speech_text, duration, badge_id=self._sprite_speech_badge_id
            )
            shown = bool(self._sprite_speech_popup.isVisible())
        self._sync_clock()
        self.update()
        return shown

    def _clear_sprite_badge_queue(self) -> None:
        self._sprite_badge_timer.stop()
        self._sprite_badge_queue.clear()
        self._sprite_badge_current = ""
        self._sprite_badge_paused_remaining = None

    def _cancel_sprite_badge_playback(self) -> None:
        """清空徽章队列；若眼前正念着徽章，也收掉它，别在恢复后再闪出来。"""
        if self._sprite_badge_current and self._sprite_speech_text == self._sprite_badge_current:
            self._sprite_speech_text = ""
            self._sprite_speech_until = 0.0
            self._sprite_speech_badge_id = ""
        self._clear_sprite_badge_queue()

    @staticmethod
    def _badge_id_for_announcement(text: str) -> str:
        """由报喜台词找回对应徽章，供气泡摆上刚点亮的那枚像素图。"""
        for medal_id, medal in MEDAL_BY_ID.items():
            title = str(medal.get("title") or "").strip()
            line = str(medal.get("sprite") or "").strip()
            if text == f"新徽章「{title}」点亮了！{line}":
                return medal_id
        return ""

    def _defer_sprite_badge_queue_to_speech(self) -> bool:
        """眼前若是新互动/提醒的台词，先把徽章留到它念完，别插话或弄丢。"""
        if not self._sprite_badge_queue:
            return False
        if self._sprite_badge_current and self._sprite_speech_text == self._sprite_badge_current:
            return False
        remaining = self._sprite_speech_until - time.time()
        if not self._sprite_speech_text or remaining <= 0.05:
            return False
        if self._sprite_speech_can_show():
            self._sprite_badge_timer.stop()
            self._sprite_badge_timer.start(int(remaining * 1000) + _BADGE_SPEECH_GAP_MS)
        return True

    def _queue_sprite_badge_announcements(self, announcements: List[str]) -> None:
        if self._sprite_quiet:
            self._cancel_sprite_badge_playback()
            return
        if not announcements:
            return
        if self._mini_mode != "sprite" or self._view != "agent":
            self._cancel_sprite_badge_playback()
            return
        # 徽章可能在一个快照里一起点亮，也可能在前一枚还没念完时陆续拿到。
        # 后续快照接到队尾，不冲掉正在念或还没念的徽章。
        known = set(self._sprite_badge_queue)
        if self._sprite_badge_current:
            known.add(self._sprite_badge_current)
        for announcement in announcements:
            text = str(announcement or "").strip()
            if text and text not in known:
                self._sprite_badge_queue.append(text)
                known.add(text)
        if not self._sprite_badge_queue:
            return
        if self._sprite_badge_current and self._sprite_speech_text == self._sprite_badge_current:
            # 当前这枚还没念完：让它说完整句，再按剩余时长续上后面的。
            if self._sprite_speech_can_show():
                remaining = self._sprite_speech_until - time.time()
                self._sprite_badge_timer.stop()
                self._sprite_badge_timer.start(
                    max(0, int(remaining * 1000)) + _BADGE_SPEECH_GAP_MS
                )
            return
        self._show_next_sprite_badge_announcement()

    def _resume_sprite_badge_queue(self) -> None:
        """窗口重新出现时接上暂停的徽章队列，不把剩下的重新念一遍。"""
        if (
            self._sprite_badge_paused_remaining is not None
            and self._sprite_badge_current
            and self._sprite_speech_text == self._sprite_badge_current
        ):
            # 收起前记下的是真实剩余时长；隐藏期间墙钟照走，不能因此跳过当前徽章。
            remaining = max(0.0, self._sprite_badge_paused_remaining)
            self._sprite_badge_paused_remaining = None
            self._sprite_speech_until = time.time() + remaining
        if not self._sprite_badge_queue:
            return
        if self._sprite_badge_current and self._sprite_speech_text == self._sprite_badge_current:
            remaining = self._sprite_speech_until - time.time()
            if remaining > 0.05:
                self._sprite_badge_timer.start(int(remaining * 1000) + _BADGE_SPEECH_GAP_MS)
                return
        self._show_next_sprite_badge_announcement()

    def _show_next_sprite_badge_announcement(self) -> None:
        self._sprite_badge_timer.stop()
        if not self._sprite_badge_queue:
            self._sprite_badge_current = ""
            return
        if self._sprite_quiet or self._mini_mode != "sprite" or self._view != "agent":
            self._cancel_sprite_badge_playback()
            return
        if self._defer_sprite_badge_queue_to_speech():
            return
        if not self.isVisible() and self._sprite_badge_current:
            # 已经念着一枚时先暂停，showEvent 再接着念；隐藏期间别偷偷耗掉剩下的。
            return
        if self._sprite_badge_current and self._sprite_speech_text != self._sprite_badge_current:
            self._clear_sprite_badge_queue()
            return
        text = self._sprite_badge_queue.pop(0)
        self._sprite_badge_current = text
        self._sprite_badge_paused_remaining = None
        badge_id = self._badge_id_for_announcement(text)
        self._show_sprite_speech(text, _BADGE_SPEECH_SECONDS, badge_id=badge_id)
        if self._sprite_badge_queue:
            self._sprite_badge_timer.start(
                int(_BADGE_SPEECH_SECONDS * 1000) + _BADGE_SPEECH_GAP_MS
            )

    def _sprite_speech_can_show(self) -> bool:
        return bool(
            self.isVisible()
            and self._mini_mode == "sprite"
            and self._view == "agent"
            and not self._sprite_quiet
        )

    def _restore_sprite_speech_visibility(self) -> None:
        popup = self._sprite_speech_popup
        remaining = self._sprite_speech_until - time.time()
        if not self._sprite_speech_text or remaining <= 0 or not self._sprite_speech_can_show():
            if popup is not None and popup.isVisible():
                popup.hide()
            return
        if popup is None:
            popup = _SpriteSpeechBubble(self)
            self._sprite_speech_popup = popup
        if not popup.isVisible():
            popup.show_speech(
                self._sprite_speech_text, remaining, badge_id=self._sprite_speech_badge_id
            )
        else:
            popup.reposition()

    def _place_sprite_speech_popup(self) -> None:
        popup = getattr(self, "_sprite_speech_popup", None)
        if popup is not None and popup.isVisible():
            popup.reposition()

    def _maybe_show_daily_event_speech(self) -> None:
        """每天第一次靠近或点击时，把今天的小事件当成一句悄悄话冒出来。"""
        if self._sprite_quiet:
            return
        if time.time() < self._sprite_speech_until:
            return
        today = time.strftime("%Y-%m-%d")
        if self._sprite_event_speech_day == today:
            return
        event = self._sprite_snapshot.get("daily_event") or {}
        line = str(event.get("line") or "").strip()
        if not line:
            return
        self._sprite_event_speech_day = today
        title = str(event.get("title") or "").strip()
        self.set_sprite_speech(f"{title}：{line}" if title else line, 5.0)

    def _pet_sprite(self) -> None:
        # 动作统一由主窗口在互动入账成功后再播，避免单击时先演一遍、随后又被覆盖。
        self._maybe_show_daily_event_speech()
        self.spriteInteracted.emit("pet")

    def _update_sprite_tooltip(self) -> None:
        if self._mini_mode != "sprite":
            self.setToolTip("单击打开工具箱 · 拖动可移动 · Ctrl+滚轮缩放 · 右键更多")
            return
        snap = self._sprite_snapshot
        stage = snap.get("stage") or {}
        name = str(snap.get("name") or "小精灵")
        stage_name = str(stage.get("stage_name") or "数码蛋")
        level = int(stage.get("level", 1) or 1)
        today = int(snap.get("today_words", 0) or 0)
        focus = snap.get("focus") or {}
        if focus.get("active"):
            remaining = int(float(focus.get("remaining_seconds", 0) or 0))
            minutes, seconds = divmod(max(0, remaining), 60)
            if focus.get("paused"):
                focus_line = f"专注已暂停 · 还剩 {minutes:02d}:{seconds:02d}"
            else:
                focus_line = f"专注中 · 还剩 {minutes:02d}:{seconds:02d}"
        else:
            focus_line = "右键可开始专注"
        quiet_line = " · 勿扰中" if self._sprite_quiet else ""
        self.setToolTip(
            f"{name} · Lv{level} {stage_name} · 今日 +{today} 字\n"
            f"{focus_line}{quiet_line}\n"
            "单击摸摸头 · 双击查看面板 · 点屏幕空白打开工具箱 · 拖动可移动 · 右键更多"
        )

    def _hide_agent_card(self) -> None:
        try:
            self._card.hide()
        except Exception:
            pass

    def set_view(self, view: str) -> None:
        """切换屏幕视图：agent / weather / water（像素水屏）。"""
        if view not in ("agent", "weather", "water"):
            view = "agent"
        if view == self._view:
            return
        self._sprite_click_timer.stop()
        self._view = view
        if view != "agent":
            self._cancel_sprite_badge_playback()
        self._restore_sprite_speech_visibility()
        self._sync_clock()
        self.update()

    def enter_water_view(self) -> None:
        """工具箱进入喝水页：记住原视图，切到像素水屏。"""
        if self._view == "water":
            return
        self._view_before_water = self._view
        self._water_last_tick = time.monotonic()
        self.set_view("water")

    def leave_water_view(self) -> None:
        """离开喝水页：恢复进入前的视图。"""
        if self._view != "water":
            return
        self.set_view(self._view_before_water or "agent")
        self._view_before_water = None

    def set_water_data(self, ratio: float, count: int, due: bool = False,
                       seconds_until_due: float | None = None,
                       goal_ml: int = 2000, amount_ml: int = 250) -> None:
        """更新水屏读数；数据源是工具箱的 HydrationTracker。"""
        self._water_data = {
            "ratio": max(0.0, min(1.0, float(ratio))),
            "count": max(0, int(count)),
            "due": bool(due),
            "seconds": seconds_until_due,
            "goal_ml": goal_ml,
            "amount_ml": amount_ml,
        }
        self.update()

    def on_water_drag(self, ax: float, ay: float) -> None:
        """悬浮球被拖动时把位移注入水屏物理（只有水屏视图才响应）。"""
        if self._view == "water":
            self._water_physics.on_drag_motion(ax, ay)

    def on_water_drag_stop(self) -> None:
        if self._view == "water":
            self._water_physics.on_drag_stop()

    def play_water_burst(self) -> None:
        """记录一杯水：小电脑水屏扩散一圈像素涟漪。"""
        self._water_burst_start = time.monotonic()
        self._water_physics.splash()
        self.update()

    def toggle_view(self) -> str:
        """拨杆拨一下：在两档之间切换，返回切换后的视图。"""
        if self._view == "water":
            self._view_before_water = None
        self._view = "weather" if self._view == "agent" else "agent"
        self._sync_clock()
        self.update()
        return self._view

    def view(self) -> str:
        return self._view

    def set_shell_style(self, style: str) -> None:
        """换外壳：外壳与玻璃层都是缓存位图，换方案必须让缓存失效。"""
        style = art.shell_style(style)
        if style == self._shell:
            return
        self._shell = style
        self._shell_cache = None
        self._shell_key = None
        self._overlay_cache = None
        self._overlay_key = None
        self.update()

    def set_sessions(self, sessions: List[AgentSession]) -> None:
        self._sessions = list(sessions)
        self._note_completions(self._sessions)
        self._sync_clock()
        if self._card.isVisible():
            self._card.set_sessions(self._sessions, time.time())
            self._position_card()
        if self._hover > 0.5:
            self._card_timer.start()
        self.update()

    def _note_completions(self, sessions: List[AgentSession]) -> None:
        """发现新的「刚完成」就点亮横幅、闪光与外壳绿晕。

        第一次拿到快照不算"新鲜完成"——否则一开软件就把历史完成全报一遍。
        """
        now = time.time()
        for session in sessions:
            stamp = session.done_at or 0.0
            if not stamp or stamp <= self._done_seen.get(session.id, 0.0):
                continue
            self._done_seen[session.id] = stamp
            if self._primed:
                self._banner_text = f"✓ 完成 · {session.display_title}"
                self._banner_start = now
                self._flash_until = now + 1.3
        # 只按数量收敛，不按"这一轮还活着"清：会话临时掉出前 8 名又回来时，
        # 按存活集清会让同一笔完成再报一遍（假横幅比漏报更烦人）
        if len(self._done_seen) > 64:
            for key in sorted(self._done_seen, key=self._done_seen.get)[:32]:
                self._done_seen.pop(key, None)
        self._primed = True
    def _apply_size(self) -> None:
        """按外观与缩放重设窗口，底边中点不动，随后夹回屏幕内。"""
        before = self.geometry()
        if self._style == "crt":
            width = int(round(art.BASE_W * self._scale)) + art.PAD * 2
            height = int(round(art.BASE_H * self._scale)) + art.PAD * 2
        else:
            size = int(round(BALL_SIZE * self._scale))
            # 阴影余量跟着缩放走：固定 18px 在放大时会切掉外圈投影，产生硬边断层
            margin = int(round(SHADOW * max(1.0, self._scale)))
            width = height = size + margin * 2
        self.setFixedSize(width, height)
        # 底边中点不动：放大时往下长，不会把摆件顶出屏幕
        self.move(before.center().x() - width // 2, before.bottom() - height + 1)
        self._clamp_to_screen()

    def _clamp_to_screen(self) -> None:
        target = _clamp_rect_to_work_areas(self.geometry(), _work_areas())
        if target is not None and target != self.pos():
            self.move(target)

    def _sync_clock(self) -> None:
        """只有能看见、且有东西在动时才跑帧。"""
        sprite_active = self._mini_mode == "sprite" and self._view == "agent"
        if not self.isVisible() or (not self._watching and not sprite_active):
            self._clock.stop()
            return
        # 圆片外观：无论有无会话都要跑帧——赛博怀表的辉光呼吸、刻度扫描、
        # 流光、指针都要动，是"活"的。有会话时帧率高些，无会话回落到 CPU
        # 表也保持低帧率动画（数字辉光呼吸），不再完全静止。
        idle_ms = self._idle_interval_ms()
        if self._style == "orb":
            busy = any(s.is_busy for s in self._sessions)
            # 忙时固定 30fps 保证指针转速顺滑；闲时走用户设定的档位
            interval = 33 if (busy and _motion_enabled()) else idle_ms
            if self._clock.interval() != interval:
                self._clock.setInterval(interval)
            if not self._clock.isActive():
                self._clock.start()
            return
        if self._style != "crt":
            self._clock.stop()
            return
        # 水屏：水位/气泡/甩顶水团/扫描线都要帧驱动，30fps 保证跟手不卡
        if self._view == "water":
            interval = 33 if _motion_enabled() else min(idle_ms, 80)
            if self._clock.interval() != interval:
                self._clock.setInterval(interval)
            if not self._clock.isActive():
                self._clock.start()
            return
        # 天气视图：即使没有会话，也要跑动画（雨滴/雪花/光芒都靠帧驱动）
        # 天气对帧率更敏感，夹一个上限 84ms（不比原来的 12fps 更卡）
        if self._view == "weather":
            interval = min(idle_ms, 84)
            if self._clock.interval() != interval:
                self._clock.setInterval(interval)
            if not self._clock.isActive():
                self._clock.start()
            return
        # 小精灵：没有 AI 会话也要一直动；点一下/涨字/鼠标悬停时临时升到 30fps。
        # 精灵是独立的桌面宠物，不依赖「监视 AI」开关。
        if sprite_active:
            now = time.time()
            focus = self._sprite_snapshot.get("focus") or {}
            focus_active = bool(focus.get("active")) and not bool(focus.get("paused"))
            user_action = (
                (self._sprite_poke_at >= 0 and now - self._sprite_poke_at < 1.4)
                or (self._sprite_celebrate_at >= 0 and now - self._sprite_celebrate_at < 2.8)
            )
            excited = (
                user_action
                or (self._hover > 0.05 and not self._sprite_quiet)
                or self._sprite_animator.is_busy(now)
            )
            if self._sprite_quiet and not user_action:
                # 勿扰模式：不弹通知、不演自发动画，只保留很慢的等待帧。
                interval = max(idle_ms, 180)
            elif _motion_enabled():
                # 小精灵是桌面宠物：待机也要持续跑动作，只是有动作/悬停时升到 30fps。
                if excited:
                    interval = 33
                elif focus_active:
                    interval = 66
                else:
                    interval = min(idle_ms, 50)
            else:
                interval = idle_ms
            if self._clock.interval() != interval:
                self._clock.setInterval(interval)
            if not self._clock.isActive():
                self._clock.start()
            return
        if not self._sessions:
            self._clock.stop()
            return
        now = time.time()
        busy = any(session.is_busy for session in self._sessions)
        celebrating = (
            now - self._banner_start < art.BANNER_HOLD or now < self._flash_until
        )
        interval = 33 if (busy or celebrating) and _motion_enabled() else idle_ms
        if self._clock.interval() != interval:
            self._clock.setInterval(interval)
        if not self._clock.isActive():
            self._clock.start()

    # ------------------------------------------------------------------
    # 动画属性
    # ------------------------------------------------------------------

    def _on_cpu_tick(self, value) -> None:
        self._draw_cpu = float(value)
        self.update()

    def _on_mem_tick(self, value) -> None:
        self._draw_mem = float(value)
        self.update()

    def _on_hover_tick(self, value) -> None:
        self._hover = float(value)
        if self._mini_mode == "sprite":
            if self._hover > 0.82:
                self._maybe_show_daily_event_speech()
            self._sync_clock()
        self.update()

    def _on_press_tick(self, value) -> None:
        self._press = float(value)
        self.update()

    def _on_enter_tick(self, value) -> None:
        self._enter = float(value)
        self.update()

    def _ease_to(self, anim: QVariantAnimation, start: float, target: float) -> None:
        anim.stop()
        anim.setStartValue(float(start))
        anim.setEndValue(float(target))
        anim.start()

    # ------------------------------------------------------------------
    # 数据
    # ------------------------------------------------------------------

    def refresh(self) -> None:
        if self._style != "orb":
            return
        try:
            cpu = float(psutil.cpu_percent(interval=None))
            mem = float(psutil.virtual_memory().percent)
        except Exception:
            return
        self._cpu, self._mem = cpu, mem
        self._ease_to(self._cpu_anim, self._draw_cpu, cpu)
        self._ease_to(self._mem_anim, self._draw_mem, mem)
        # 圆片的状态详情改由悬停浮出卡片承担，这里只留一句极简的兜底提示，
        # 不再每 2 秒刷整屏文字 tooltip（会跟卡片叠成两层）
        active = [s for s in self._sessions if s.state is not AgentState.OFFLINE]
        if active:
            self.setToolTip(f"{self.title}\n{len(active)} 个 agent 在跑 · 悬停查看详情")
        else:
            self.setToolTip(f"{self.title}\n处理器 {cpu:.0f}% · 内存 {mem:.0f}%")

    # ------------------------------------------------------------------
    # 进出场
    # ------------------------------------------------------------------

    def appear(self) -> None:
        self._fade_target = 1.0
        if not self.isVisible():
            self.setWindowOpacity(0.0)
            self._enter = 0.9
        self.show()
        self.raise_()
        if self._style == "orb":
            self._timer.start()  # 收起来时停表，别为看不见的球每 2 秒唤醒一次
            self.refresh()
        self._sync_clock()
        self._fade.stop()
        self._fade.setStartValue(float(self.windowOpacity()))
        self._fade.setEndValue(1.0)
        self._fade.start()
        self._ease_to(self._enter_anim, self._enter, 1.0)
        if self._idle_dim:
            self._idle_timer.start()

    def fade_out(self) -> None:
        if not self.isVisible():
            return
        self._fade_target = 0.0
        self._fade.stop()
        self._fade.setStartValue(float(self.windowOpacity()))
        self._fade.setEndValue(0.0)
        self._fade.start()

    def _on_fade_done(self) -> None:
        if self._fade_target <= 0.01:
            self._timer.stop()
            self._clock.stop()
            self._card.hide()
            self.hide()

    # ------------------------------------------------------------------
    # 交互
    # ------------------------------------------------------------------

    def enterEvent(self, event) -> None:  # noqa: N802
        point = self.mapFromGlobal(self.cursor().pos())
        over = (
            self._session_at(point) is not None
            or self._lever_at(point)
            or self._sprite_at(point)
        )
        self.setCursor(Qt.PointingHandCursor if over else Qt.ArrowCursor)
        if self._sprite_interactive():
            self._set_sprite_hover(self._sprite_at(point))
        else:
            self._ease_to(self._hover_anim, self._hover, 1.0)
        self._idle_timer.stop()
        self._sync_clock()
        # 变淡状态下鼠标一进来就回到全不透明：这是"醒来"，用短一点的时间
        if self.windowOpacity() < 0.99:
            self._fade_to(1.0)
        if self._sessions:
            self._card_timer.start()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._ease_to(self._hover_anim, self._hover, 0.0)
        self._card_timer.stop()
        self._card.hide()
        self._sync_clock()
        if self._idle_dim:
            self._idle_timer.start()
        super().leaveEvent(event)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._sync_clock()
        self._resume_sprite_badge_queue()
        self._restore_sprite_speech_visibility()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._sprite_click_timer.stop()
        self._clock.stop()
        self._card.hide()
        if self._sprite_badge_current and self._sprite_speech_text == self._sprite_badge_current:
            self._sprite_badge_paused_remaining = max(
                0.0, self._sprite_speech_until - time.time()
            )
        self._sprite_badge_timer.stop()
        if self._sprite_speech_popup is not None:
            self._sprite_speech_popup.hide()
        super().hideEvent(event)

    def moveEvent(self, event) -> None:  # noqa: N802
        super().moveEvent(event)
        self._place_sprite_speech_popup()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._place_sprite_speech_popup()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._idle_timer.stop()
            # 手按住就暂停跟随；真拖起来后松开吸附关系，轻点则松手恢复。
            self._snap_timer.stop()
            if self.windowOpacity() < 0.99:
                self._fade_to(1.0)
            self._drag_offset = event.globalPosition().toPoint() - self.pos()
            self._dragged = False
            self._pressed_session = self._session_at(event.position())
            self._pressed_lever = self._lever_at(event.position())
            self._pressed_sprite = self._sprite_at(event.position())
            self._sprite_press_in_body = self._pressed_sprite
            self._ease_to(self._press_anim, self._press, 1.0)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_offset is None or not (event.buttons() & Qt.LeftButton):
            # 手形光标只在机器人/拨杆/小精灵本体上出现：落在机壳或屏幕空白处
            # 时给箭头，让用户知道哪里可以点。
            over = (
                self._session_at(event.position()) is not None
                or self._lever_at(event.position())
                or self._sprite_at(event.position())
            )
            self.setCursor(Qt.PointingHandCursor if over else Qt.ArrowCursor)
            if self._sprite_interactive():
                self._set_sprite_hover(self._sprite_at(event.position()))
            return
        target = event.globalPosition().toPoint() - self._drag_offset
        if (target - self.pos()).manhattanLength() > 3:
            if not self._dragged:
                self._release_snap()
            self._dragged = True
            self._card.hide()
        step = target - self.pos()
        self.move(target)
        if self._view == "water" and self._dragged:
            self.on_water_drag(step.x(), step.y())

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.LeftButton:
            return
        if not self._dragged and self._snapped_hwnd is not None and self._snap_enabled:
            # 只是点了一下：继续跟随原窗口，不让点按顺手把手动吸附解开。
            self._snap_timer.start()
        if self._suppress_sprite_release and not self._dragged:
            self._pressed_session = None
            self._pressed_lever = False
            self._pressed_sprite = False
            self._sprite_press_in_body = False
            self._suppress_sprite_release = False
            self._drag_offset = None
            self._ease_to(self._press_anim, self._press, 0.0)
            return
        if self._sprite_click_timer.isActive() and self._sprite_interactive():
            # 已经排队的单击被第二次按下/空白点击打断；释放不再排队也不误开工具箱。
            self._sprite_click_timer.stop()
            was_in_body = self._sprite_press_in_body
            self._pressed_sprite = False
            self._pressed_session = None
            self._pressed_lever = False
            self._sprite_press_in_body = False
            queued_was_in_body = self._sprite_at(event.position()) or was_in_body
            self._ease_to(self._press_anim, self._press, 0.0)
            self._drag_offset = None
            if not queued_was_in_body and not self._dragged and not self._suppress_sprite_release:
                self.activated.emit()
            return
        self._ease_to(self._press_anim, self._press, 0.0)
        # 第二次按下是 Qt 的手势识别，不能在按下时取消尚未完成的单击。
        pressed, self._pressed_session = self._pressed_session, None
        pressed_lever, self._pressed_lever = self._pressed_lever, False
        pressed_sprite, self._pressed_sprite = self._pressed_sprite, False
        press_in_body, self._sprite_press_in_body = self._sprite_press_in_body, False
        was_pressed = pressed or pressed_lever or bool(pressed_sprite)
        if self._dragged:
            self._drag_offset = None
            self._clamp_to_screen()
            if not self._try_snap():
                self.movedTo.emit(self.pos())
            self.on_water_drag_stop()
            return
        self._drag_offset = None
        if pressed_lever:
            # 点拨杆：切换 agent / 天气视图，不触发「打开工具箱」
            self.toggle_view()
            return
        if pressed:
            self.sessionActivated.emit(pressed)
            return
        if self._view == "weather":
            # 下档（天气详情）时点屏幕：直接进工具箱的天气页，而不是默认唤出
            self.weatherRequested.emit()
            return
        if self._view == "water":
            # 水屏时点屏幕：唤起工具箱的喝水页
            self.waterRequested.emit()
            return
        if self._sprite_interactive():
            # 只有落在精灵本体上才算「摸它」；机壳/屏幕空白处照常唤出工具箱。
            # 等一个双击间隔再互动，双击时不会先误触一次摸摸头。
            if press_in_body and pressed_sprite and self._sprite_at(event.position()):
                # 从本体拖出去松手既不算点击，也不顺手打开工具箱。
                self._sprite_click_timer.start()
                return
            if not was_pressed:
                self.activated.emit()
            return
        self.activated.emit()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and not self._dragged:
            if self._sprite_interactive() and self._sprite_at(event.position()):
                self._sprite_click_timer.stop()
                self._pressed_sprite = False
                self._suppress_sprite_release = True
                self.spriteRequested.emit()
                event.accept()
                return
            # 空白屏的首次松开已经唤出工具箱；重复释放只标记抑制，不重发激活。
            self._suppress_sprite_release = True
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def _sprite_interactive(self) -> bool:
        """当前是否正在显示可互动的小精灵（天气/水屏优先，不抢它们的点击）。"""
        return self._mini_mode == "sprite" and self._view == "agent"

    def _sprite_at(self, point: QPointF) -> bool:
        """命中可见小精灵本体；背景、外框、透明像素和玻璃裁外都不可点。"""
        hit = self._sprite_hit
        if not self._sprite_interactive() or hit is None or hit.isEmpty():
            return False
        x, y = point.x(), point.y()
        # 入场时整屏会从 0.9 缩放到 1.0，必须用同一变换采样。
        enter = float(getattr(self, "_enter", 1.0) or 1.0)
        if 0.05 < enter < 0.999:
            cx, cy = self.width() / 2.0, self.height() / 2.0
            x, y = cx + (x - cx) / enter, cy + (y - cy) / enter
        # 精灵为整数像素绘制，不相邻的像素之间不会因浮点缩放变成可点区域。
        xi, yi = math.floor(x), math.floor(y)
        if not hit.contains(xi + 0.5, yi + 0.5):
            return False
        if float(getattr(self, "_sprite_scale", 1.0) or 1.0) < 0.999:
            cx, cy = self.width() / 2.0, self.height() / 2.0
            x, y = cx + (x - cx) / self._sprite_scale, cy + (y - cy) / self._sprite_scale
        path = self._sprite_glass
        if path is not None and not path.isEmpty() and not path.contains(QPointF(x, y)):
            return False
        i = int(math.floor((x - hit.left()) / hit.width() * self._sprite_grid.width()))
        j = int(math.floor((y - hit.top()) / hit.height() * self._sprite_grid.height()))
        mask = self._sprite_mask
        return bool(mask and 0 <= i < mask.width() and 0 <= j < mask.height()
                    and mask.pixelColor(i, j).alpha() >= 128)

    def _set_sprite_hover(self, over: bool) -> None:
        target = 1.0 if over else 0.0
        anim = self._hover_anim
        if anim.state() == QAbstractAnimation.Running:
            end = anim.endValue()
            if end is not None and abs(float(end) - target) < 0.01:
                return
        elif abs(self._hover - target) < 0.01:
            return
        self._ease_to(anim, self._hover, target)
        self.update()

    def _on_sprite_click_timeout(self) -> None:
        if self._sprite_interactive():
            self._pet_sprite()

    def leave_after_drag(self) -> None:
        self._drag_offset = None

    # ------------------------------------------------------------------
    # 窗口边缘吸附
    # ------------------------------------------------------------------

    def _try_snap(self) -> bool:
        """松手时看有没有窗口在吸附阈值内，有就贴过去。返回是否吸附了。"""
        if not self._snap_enabled or self._style != "crt":
            return False
        try:
            found = window_snap.find_snap(self.geometry(), 20)
        except Exception:
            return False
        if found is None:
            return False
        hwnd, rect, side = found
        target = window_snap.snap_position(self.geometry(), rect, side)
        # 先落位再 clamp：以前先 clamp 旧位置、再 move 到未夹紧的目标，
        # 贴屏幕边缘的窗口会把球顶出屏幕外
        self.move(target.topLeft())
        self._clamp_to_screen()
        self._snapped_hwnd = hwnd
        self._snapped_side = side
        self._snap_timer.start()
        self.movedTo.emit(self.pos())
        return True

    def _follow_snap(self) -> None:
        """已吸附时跟随目标窗口移动；目标关闭/最小化/缩小到装不下就松开。"""
        if self._snapped_hwnd is None:
            self._snap_timer.stop()
            return
        # 已经按住准备拖走：旧定时器就算恰好在队列里也不能再拽一下。
        if self._drag_offset is not None:
            return
        try:
            rect = window_snap.rect_of(self._snapped_hwnd)
        except Exception:
            rect = None
        if rect is None or rect.width() < 12 or rect.height() < 12:
            self._release_snap()
            return
        target = window_snap.snap_position(self.geometry(), rect, self._snapped_side)
        if (target.topLeft() - self.pos()).manhattanLength() > 0:
            self.move(target.topLeft())
            self._clamp_to_screen()
            self.movedTo.emit(self.pos())

    def _release_snap(self) -> None:
        self._snapped_hwnd = None
        self._snapped_side = ""
        if self._snap_timer is not None:
            self._snap_timer.stop()

    def wheelEvent(self, event) -> None:  # noqa: N802
        if not (event.modifiers() & Qt.ControlModifier):
            super().wheelEvent(event)
            return
        step = 0.05 if event.angleDelta().y() > 0 else -0.05
        self.set_scale(round(self._scale + step, 2), persist=True)
        event.accept()

    def _session_at(self, point: QPointF) -> Optional[str]:
        for rect, session in reversed(self._cells):
            if rect.contains(point):
                return session.id
        return None

    def _lever_at(self, point: QPointF) -> bool:
        """点是否落在拨杆命中区（仅小电脑外观）。"""
        if self._style != "crt" or self._lever_hit is None:
            return False
        return self._lever_hit.contains(point)

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        menu = QMenu(self)
        menu.setAttribute(Qt.WA_TranslucentBackground, True)
        menu.setStyleSheet(
            f"QMenu {{ background:{p.surface}; border:1px solid {p.border}; border-radius:12px; padding:7px 5px; }}"
            f"QMenu::item {{ color:{p.text}; padding:7px 22px 7px 12px; border-radius:6px; font-size:12px; }}"
            f"QMenu::item:selected {{ background:{p.accent_soft}; color:{p.accent}; }}"
            f"QMenu::separator {{ height:1px; margin:5px 8px; background:{p.border}; }}"
        )
        menu.addAction(glyph_icon("monitor", 15, p.accent), "打开工具箱", self.activated.emit)
        menu.addSeparator()

        appearance = menu.addMenu("外观")
        for key, label in (("crt", "小电脑（agent 监视）"), ("orb", "圆形占用表")):
            action = appearance.addAction(label)
            action.setCheckable(True)
            action.setChecked(self._style == key)
            action.setEnabled(not (self._mini_mode == "sprite" and key == "orb"))
            action.triggered.connect(lambda _=False, value=key: self._pick_style(value))

        mode_menu = appearance.addMenu("小电脑屏幕")
        for key, label in (("agent", "AI 会话监视"), ("sprite", "屏幕小精灵")):
            action = mode_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(self._mini_mode == key)
            action.triggered.connect(lambda _=False, value=key: self._pick_mini_mode(value))
        if self._mini_mode == "sprite":
            appearance.addSeparator()
            interact_menu = appearance.addMenu("互动")
            for key in ("pet", "highfive", "eraser", "read"):
                label = INTERACTION_LABELS.get(key, key)
                interact_menu.addAction(
                    label,
                    lambda _=False, value=key: self.spriteInteracted.emit(value),
                )
            appearance.addAction("查看小精灵…", self.spriteRequested.emit)
            quiet_action = appearance.addAction("勿扰模式")
            quiet_action.setCheckable(True)
            quiet_action.setChecked(self._sprite_quiet)
            quiet_action.triggered.connect(self._toggle_sprite_quiet)
            sprite_menu = menu.addMenu("专注模式")
            focus = self._sprite_snapshot.get("focus") or {}
            if focus.get("active"):
                remaining = int(float(focus.get("remaining_seconds", 0) or 0))
                minutes, seconds = divmod(max(0, remaining), 60)
                status = "已暂停" if focus.get("paused") else "专注中"
                sprite_menu.addAction(f"{status} · 剩余 {minutes:02d}:{seconds:02d}").setEnabled(False)
                sprite_menu.addSeparator()
                if focus.get("paused"):
                    resume = sprite_menu.addAction("继续专注")
                    resume.triggered.connect(self._resume_focus)
                else:
                    pause = sprite_menu.addAction("暂停专注")
                    pause.triggered.connect(self._pause_focus)
                finish = sprite_menu.addAction("完成本次专注")
                finish.triggered.connect(self._finish_focus)
                cancel = sprite_menu.addAction("放弃本次专注")
                cancel.triggered.connect(self._cancel_focus)
            else:
                for minutes in (25, 45, 60):
                    action = sprite_menu.addAction(f"开始 {minutes} 分钟专注")
                    action.triggered.connect(
                        lambda _=False, value=minutes: self._start_focus(value)
                    )

        size_menu = menu.addMenu("尺寸")
        for preset in (0.6, 0.8, 1.0, 1.4, 2.0):
            action = size_menu.addAction(f"{int(preset * 100)}%")
            action.setCheckable(True)
            action.setChecked(abs(self._scale - preset) < 0.02)
            action.triggered.connect(lambda _=False, value=preset: self.set_scale(value, persist=True))

        watch = menu.addAction("监视 agent 状态")
        watch.setCheckable(True)
        watch.setEnabled(self._mini_mode != "sprite")
        watch.setChecked(self._watching)
        watch.triggered.connect(self._toggle_watch)

        weather_view = menu.addAction("屏幕显示天气")
        weather_view.setCheckable(True)
        weather_view.setChecked(self._view == "weather")
        weather_view.triggered.connect(self._toggle_weather_view)

        water_view = menu.addAction("屏幕显示水屏")
        water_view.setCheckable(True)
        water_view.setChecked(self._view == "water")
        water_view.triggered.connect(
            lambda checked: self.set_view("water" if checked else "agent")
        )

        snap = menu.addAction("吸附到窗口边缘")
        snap.setCheckable(True)
        snap.setChecked(self._snap_enabled)
        snap.triggered.connect(self._toggle_snap)

        danmaku = menu.addAction("屏幕弹幕")
        danmaku.setCheckable(True)
        danmaku.setChecked(self._danmaku)
        danmaku.triggered.connect(self._toggle_danmaku)

        menu.addSeparator()
        menu.addAction(glyph_icon("minus", 15, p.text), "隐藏悬浮球", self.hiddenRequested.emit)
        menu.addAction(glyph_icon("close", 15, p.text), "退出", self.quitRequested.emit)
        menu.exec(event.globalPos())

    def _pick_style(self, style: str) -> None:
        if self._mini_mode == "sprite" and style != "crt":
            return
        if style == self._style:
            return
        self.set_style(style)
        self.styleChanged.emit(style)

    def _pick_mini_mode(self, mode: str) -> None:
        if mode == self._mini_mode:
            return
        self.set_mini_mode(mode)
        self.miniModeChanged.emit(mode)

    def _toggle_sprite_quiet(self, checked: bool) -> None:
        self._sprite_quiet = bool(checked)
        self._sync_clock()
        self._update_sprite_tooltip()
        self.spriteQuietChanged.emit(self._sprite_quiet)

    def _start_focus(self, minutes: int) -> None:
        self.spriteFocusRequested.emit(f"start:{int(minutes)}")

    def _pause_focus(self) -> None:
        self.spriteFocusRequested.emit("pause")

    def _resume_focus(self) -> None:
        self.spriteFocusRequested.emit("resume")

    def _finish_focus(self) -> None:
        self.spriteFocusRequested.emit("finish")

    def _cancel_focus(self) -> None:
        self.spriteFocusRequested.emit("cancel")

    def _toggle_watch(self, checked: bool) -> None:
        self.set_watching(checked)
        self.watchChanged.emit(checked)

    def _toggle_weather_view(self, checked: bool) -> None:
        self.set_view("weather" if checked else "agent")

    def _toggle_snap(self, checked: bool) -> None:
        self.set_snap_enabled(checked)
        self.snapChanged.emit(checked)

    def _toggle_danmaku(self, checked: bool) -> None:
        self.set_danmaku(checked)
        self.danmakuChanged.emit(checked)

    # ------------------------------------------------------------------
    # 悬停名单
    # ------------------------------------------------------------------

    def _show_card(self) -> None:
        if self._mini_mode == "sprite" and self._view == "agent":
            # 精灵模式不弹会话名单；进度在屏幕与点击面板里看。
            return
        # 圆片外观下只看「有正在跑的 agent」：空闲时也弹卡片反而吵
        if self._style == "orb":
            if not any(s.state is not AgentState.OFFLINE for s in self._sessions):
                return
        if not self._sessions or not self.isVisible():
            return
        self._card.set_hint(
            "单击机器人回到该会话 · 拖动可移动小电脑"
            if self._style == "crt"
            else "单击圆片打开工具箱 · Ctrl+滚轮缩放"
        )
        self._card.set_sessions(self._sessions, time.time())
        self._position_card()
        self._card.show()
        self._card.raise_()

    def _position_card(self) -> None:
        screen = self.screen() or QApplication.primaryScreen()
        area = screen.availableGeometry() if screen else None
        x = self.x() + (self.width() - self._card.width()) // 2
        y = self.y() - self._card.height() - 8
        if area is not None:
            x = max(area.left() + 4, min(x, area.right() - self._card.width() - 4))
            if y < area.top() + 4:
                y = self.y() + self.height() + 8
            y = min(y, area.bottom() - self._card.height() - 4)
        self._card.move(x, y)

    # ------------------------------------------------------------------
    # 绘制
    # ------------------------------------------------------------------

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        if self._style == "crt":
            self._paint_crt(painter)
        else:
            self._paint_orb(painter)
        painter.end()

    # ---------------------------------------------------------- 小电脑

    def _paint_crt(self, painter: QPainter) -> None:
        s = self._scale
        now = time.time()
        self._last_paint_frame = time.monotonic()
        dpr = self.devicePixelRatioF()
        # 外壳盒先吸到设备像素：里面每一处内缩都是由它推出来的，
        # 源头落在半个像素上，屏框描边、屏幕格子、名牌会一起糊
        box = art.snap_rect(
            QRectF(art.PAD, art.PAD, art.BASE_W * s, art.BASE_H * s), dpr
        )
        chrome = art.chrome_of(self._shell)

        # 入场：整体轻微放大，不做位移动画（桌面上不该有东西突然窜出来）
        if self._enter < 0.999:
            painter.save()
            painter.translate(self.width() / 2, self.height() / 2)
            painter.scale(self._enter, self._enter)
            painter.translate(-self.width() / 2, -self.height() / 2)
        self._sprite_scale = s

        # 外壳、玻璃底色、扫描线与暗角都是静态的：缓存成位图，
        # 每帧只重画机器人、场景与光带（省下的正是 AA 圆角与文字排版）
        painter.drawPixmap(0, 0, self._shell_pixmap(box, s))

        glass = art.glass_rect(box, s, dpr)
        content = art.screen_rect(box, s, dpr)

        painter.save()
        clip = QPainterPath()
        clip.addRoundedRect(glass, chrome.glass_radius * s, chrome.glass_radius * s)
        self._sprite_glass = clip
        painter.setClipPath(clip)
        self._paint_screen(painter, content, now)
        art.draw_glass_band(painter, glass, s, now)
        # 玻璃层压在内容之上：扫描线、暗角、反光要盖过机器人，屏才有"玻璃"
        painter.drawPixmap(0, 0, self._overlay_pixmap(box, s))
        if now < self._flash_until:
            art.draw_done_flash(
                painter, glass, s, (self._flash_until - now) / 1.3
            )
        art.draw_screen_flicker(painter, glass, s, now)
        painter.restore()

        done = any(session.just_done(now) for session in self._sessions)
        sprite_mode = self._mini_mode == "sprite" and self._view == "agent"
        if sprite_mode:
            count = int(((self._sprite_snapshot.get("stage") or {}).get("level", 1)) or 1)
        else:
            count = len(self._sessions) if self._watching else 0
        art.draw_counter_value(painter, box, s, count, Theme.dark, chrome)
        # 拨杆：上档=agent 监视（on=True），下档=天气详情（on=False）
        art.draw_lever(painter, box, s, self._view == "agent", chrome)
        # 命中区：拨杆矩形向外扩一圈，方便点中（小屏上杆身很细）
        lever = chrome.lever_rect(box, s)
        self._lever_hit = lever.adjusted(-3 * s, -4 * s, 3 * s, 4 * s)
        busy = any(session.is_busy for session in self._sessions)
        art.draw_led(painter, box, s, now, busy, self._watching, done, chrome)

        # 完工的外壳绿晕：持续 3 秒衰减，写在余光里
        if self._banner_start:
            spent = now - self._banner_start
            if 0 <= spent < 3.0:
                art.draw_done_glow(painter, box, s, 1.0 - spent / 3.0)

        if self._enter < 0.999:
            painter.restore()

    def _shell_pixmap(self, box: QRectF, s: float) -> QPixmap:
        key = (
            self.width(),
            self.height(),
            round(s, 4),
            Theme.dark,
            self._shell,
            round(self.devicePixelRatioF(), 2),
        )
        if self._shell_cache is not None and self._shell_key == key:
            return self._shell_cache
        ratio = self.devicePixelRatioF()
        pixmap = art.device_pixmap(self.width(), self.height(), ratio)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        skin = art.draw_shell(painter, box, s, Theme.dark, self._shell)
        art.draw_glass(
            painter,
            box,
            s,
            skin,
            0.0,
            art.chrome_of(self._shell).glass_radius,
            ratio=ratio,
        )
        painter.end()
        self._shell_cache = pixmap
        self._shell_key = key
        return pixmap

    def _overlay_pixmap(self, box: QRectF, s: float) -> QPixmap:
        """玻璃层只有换尺寸/换主题/换外壳才重画一次。"""
        key = (
            self.width(),
            self.height(),
            round(s, 4),
            self._shell,
            round(self.devicePixelRatioF(), 2),
            self._view,
        )
        if self._overlay_cache is not None and self._overlay_key == key:
            return self._overlay_cache
        ratio = self.devicePixelRatioF()
        pixmap = art.device_pixmap(self.width(), self.height(), ratio)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, False)
        glass = art.glass_rect(box, s, ratio)
        art.draw_glass_overlay(
            painter, glass, s, art.chrome_of(self._shell).glass_radius,
            # 水屏要看清水位：扫描线压到 1/3，屏面别像横格纸
            scan_alpha=13 if self._view == "water" else 38,
        )
        painter.end()
        self._overlay_cache = pixmap
        self._overlay_key = key
        return pixmap

    def _scene_pixmap(
        self, content: QRectF, now: float, busy: bool, lod: int, floor_offset: float
    ) -> QPixmap:
        """背景场景按 4fps 缓存：吊灯摆动、灰尘和挂钟不随精灵逐帧重画。"""
        from datetime import datetime

        clock = datetime.now().strftime("%H:%M") if lod else ""
        tick = (clock, int(now * 4))
        dpr = self.devicePixelRatioF()
        key = (
            "scene", content.left(), content.top(), content.width(), content.height(),
            round(dpr, 4), busy, lod, floor_offset, self._shell, tick,
        )
        if self._scene_key == key and self._scene_cache is not None:
            return self._scene_cache
        pixmap = art.device_pixmap(content.width(), content.height(), dpr)
        painter = QPainter(pixmap)
        # 场景画在内容区坐标系里：位移同样吸整设备像素，否则整屏背景糊一层
        painter.translate(-art.snap(content.left(), dpr), -art.snap(content.top(), dpr))
        art.draw_scene(painter, content, now, busy, lod, floor_offset)
        painter.end()
        self._scene_cache = pixmap
        self._scene_key = key
        return pixmap

    def _robot_pixmap(
        self,
        provider,
        state,
        unit: int,
        since: float,
        now: float,
        seed: float,
        skin: str,
        look: Optional[art.RobotLook] = None,
        session_id: str = "",
    ) -> QPixmap:
        """按会话保留当前帧的机器人成图。

        等待和完成状态也有辉光、时钟或跳闪动画。此前只缓存了三种状态，
        其它机器人会跟着 30fps 的整窗刷新逐帧重画几十个像素矩形。
        这里把依赖墙钟的动画也量化到同一帧率；每个会话只留最新一帧，
        姿势交替不会把缓存顶满，也不会周期性整表清空造成掉帧。
        """
        # 姿势帧与光环/眨眼这些墙钟动画统一在同一个 12fps 时间栅格上取样。
        # 若分别用原始 since 和 now 计算，两套取整边界错开，缓存会被
        # 交替失效到近 24fps，既费 CPU 又没带来更顺的观感。
        tick = int(now * art.ROBOT_FPS)
        render_t = tick / art.ROBOT_FPS
        render_since = max(0.0, render_t - (now - since))
        frame = int(render_since * art.ROBOT_FPS)
        closed = state is AgentState.IDLE or art.blink_at(render_t, seed)
        dpr = self.devicePixelRatioF()
        key = (
            session_id,
            provider,
            state,
            unit,
            frame,
            tick,
            closed,
            round(seed, 4),
            round(dpr, 4),
            skin,
            look,
        )
        slot = session_id or key
        cached = self._robot_cache.get(slot)
        if cached is not None and cached[0] == key:
            return cached[1]

        side, top = 1, 8  # 给思考点、Zzz 与完成碎光留出上方余量
        pixmap = art.device_pixmap(
            (16 + side * 2) * unit, (16 + top + side) * unit, dpr
        )
        painter = QPainter(pixmap)
        # 精灵是 16×16 整数网格画出来的，位移一旦落在半个设备像素，
        # 整个机器人就糊成一块——这里必须吸整
        painter.translate(art.snap(side * unit, dpr), art.snap(top * unit, dpr))
        art.draw_robot(
            painter,
            QPointF(0, 0),
            unit,
            provider,
            state,
            render_since,
            render_t,
            seed,
            skin,
            look=look,
        )
        painter.end()
        self._robot_cache[slot] = (key, pixmap)
        # 正常最多同时展示 8 个会话；给切换尺寸、换肤时的旧槽留一点余量。
        while len(self._robot_cache) > 32:
            self._robot_cache.pop(next(iter(self._robot_cache)))
        return pixmap

    def _paint_sprite_screen(self, painter: QPainter, content: QRectF, now: float) -> None:
        """精灵角色按整数 16×16 帧缓存，屏幕其余元素独立绘制。"""
        from . import sprite_art
        from .sprite_anim import pixel_frame_key
        snap = self._sprite_snapshot if isinstance(self._sprite_snapshot, dict) else {}
        level = max(1, min(6, int((snap.get("stage") or {}).get("level", 1) or 1)))
        poke_at = self._sprite_poke_at if now - self._sprite_poke_at < 1.4 else -1.0
        celebrate_at = self._sprite_celebrate_at if now - self._sprite_celebrate_at < 2.8 else -1.0
        poke = sprite_art._pulse_since(now, poke_at, 1.4)
        celebrate = sprite_art._decay_since(now, self._sprite_celebrate_at, 2.8)
        frame = self._sprite_animator.frame(
            level,
            now,
            napping=bool(snap.get("napping")),
            mood=str(snap.get("mood") or "calm"),
            hover=self._hover,
            accessory=str(snap.get("equipped") or ""),
            focus=bool((snap.get("focus") or {}).get("active")),
            quiet=self._sprite_quiet,
        )
        blink = frame.blink or (level == 1 and poke > 0.62)
        mood, wink_side = sprite_art._sprite_mood(now, poke, celebrate, self._hover, level)
        key = (
            tuple(sorted(snap.items())) if len(repr(snap)) < 4096 else repr(snap),
            pixel_frame_key(self._sprite_animator, frame),
            round(frame.dy_cells, 2), round(frame.intensity, 1),
            frame.dx_cells == 0 and frame.dy_cells > -2,
            blink, mood, wink_side,
        )
        parts = self._sprite_frame_cache
        if not isinstance(parts, dict):
            parts = {"key": None, "bg": QPixmap(), "sprite": QImage(), "grid": QImage(), "text": QPixmap(), "size": ()}
            self._sprite_frame_cache = parts
        size_key = (self.size(), round(self.devicePixelRatioF(), 4), content)
        width, height = content.width(), content.height()
        padding = max(3.0, width * 0.055)
        font_size = max(7.0, min(11.0, width * 0.105))
        sprite_box_h = max(20.0, height * 0.58)
        unit = max(1.0, round(max(1.0, min(
            (width - padding * 2) / 22.0,
            sprite_box_h / 22.0,
        )), 1))
        pixels = max(sprite_art._GRID, round(sprite_art._GRID * unit))
        shell_key = (size_key, level, bool(snap.get("napping")), str(snap.get("equipped") or ""), bool((snap.get("focus") or {}).get("active")), repr(snap))
        if parts.get("shell_key") != shell_key:
            bg = art.device_pixmap(content.width(), content.height(), self.devicePixelRatioF())
            shell_layer = art.device_pixmap(content.width(), content.height(), self.devicePixelRatioF())
            shell_layer.fill(Qt.transparent)
            bp = QPainter(bg)
            bp.setRenderHint(QPainter.TextAntialiasing, True)
            bp.translate(-content.left(), -content.top())
            sprite_art.art.draw_scene(bp, content, 0.0, False, 2 if content.width() >= 90 else (1 if content.width() >= 56 else 0), 18.0)
            bp.end()
            # 静态屏幕壳：房间与文字不必参与按下/庆祝/每帧绘制的内存分配
            sp = QPainter(shell_layer)
            sp.setRenderHint(QPainter.TextAntialiasing, True)
            sp.translate(-content.left(), -content.top())
            from . import sprite_art as sa
            sa.draw_sprite_screen(sp, content, dict(snap, stage=dict(snap.get("stage") or {}, level=level)), 0.0, animation=dict(vars(frame), sprite_frame=QImage()))
            sp.end()
            parts.update({"size": size_key, "shell_key": shell_key, "bg": bg, "text": shell_layer})
        if parts["key"] != key or parts["sprite"].isNull() or parts["sprite"].width() != pixels:
            pose = dict(
                blink=blink, mood=mood, wink_side=wink_side, accessory=frame.accessory,
                sway=frame.sway, arm=frame.arm, wave=frame.wave, bounce=frame.bounce,
                page=frame.page, glint=frame.glint, flutter=frame.flutter,
                halo_phase=frame.halo_phase, look=frame.look,
            )
            grid = sprite_art.pixel_canvas_grid(level, **pose)
            parts.update(
                key=key, grid=grid,
                sprite=grid.scaled(
                    pixels, pixels,
                    Qt.IgnoreAspectRatio, Qt.FastTransformation,
                ),
            )
        merged = dict(snap)
        merged["stage"] = dict(snap.get("stage") or {}, level=level)
        merged["equipped"] = frame.accessory
        painter.drawPixmap(content.topLeft(), parts["bg"])
        ox = content.center().x() - sprite_art._GRID * unit / 2.0
        oy = content.top() + max(3.0, content.width() * 0.055) + max(7.0, min(11.0, content.width() * 0.105)) * 1.5 + (max(20.0, content.height() * 0.58) - sprite_art._GRID * unit) / 2.0
        dx, dy = sprite_art._sprite_motion(level, now, poke, celebrate, self._hover)
        sy = int(math.floor(dy + 0.5)) * unit
        painter.save()
        painter.setRenderHint(QPainter.SmoothPixmapTransform, False)
        body = QRectF(ox + dx * unit, oy + sy, sprite_art._GRID * unit, sprite_art._GRID * unit)
        painter.drawImage(body, parts["sprite"])
        # 保留整数像素变换；命中区由实际采样位图、边界和玻璃路径共同决定。
        self._sprite_hit = body.intersected(content)
        self._sprite_mask = parts["grid"]
        self._sprite_grid = self._sprite_mask
        if self._drag_offset is not None or not self._sprite_interactive():
            self._sprite_hit = QRectF()
        painter.restore()
        painter.drawPixmap(content.topLeft(), parts["text"])

    def _advance_danmaku(self, content: QRectF, now: float) -> None:
        """推进弹幕：从屏幕右缘之外匀速左移，滚出左边界后回收。

        B 站式弹幕的关键是「匀速 + 散开」：
        - 速度锚在内容宽度上，每条匀速左漂，穿越全屏时长一致；
        - 轨道数随屏幕高度伸缩，弹幕散在多行而不是挤两行；
        - 进场前先挑「最空」的轨道，且该轨尾弹幕右缘已完全进屏并留够间隔，
          同轨两条永不重叠。
        """
        if not self._lanes.rows:
            self._lanes = _DanmakuLanes()
        # 穿越整个屏约 6~8 秒
        speed = max(24.0, content.width() / 7.0)

        # 轨道数 = 可用高度能放几行（顶部/底部留白后，字高约 10px，行距再留呼吸）
        font = art._cjk(art.danmaku_font_size(content.width()))
        metrics = QFontMetricsF(font)
        line_h = metrics.height() + 5.0
        usable_h = (
            content.height()
            - art.DANMAKU_TOP_CLEARANCE
            - art.DANMAKU_BOTTOM_CLEARANCE
        )
        lane_count = max(2, min(4, int(usable_h / line_h)))
        self._lanes.resize(lane_count)

        if self._last_danmaku == 0.0:
            self._last_danmaku = now
        dt = now - self._last_danmaku
        self._last_danmaku = now
        if dt < 0.0:
            dt = 0.0
        elif dt > 0.1:  # 掉帧/遮挡时最多补 100ms，绝不瞬移
            dt = 0.1

        # 先推进已有条目：offset 是「文字左缘离屏幕右缘的像素」，匀速递增
        for lane in self._lanes.rows:
            for item in lane:
                item.offset += speed * dt
            # 文字右缘（x+width）完全滚出屏幕左缘才回收
            lane[:] = [
                it for it in lane
                if content.right() - it.offset + it.width > content.left()
            ]

        # 进场：从「最空」的轨道里挑一条放新弹幕。
        # 判空标准 = 该轨尾弹幕的「右缘」离屏幕右缘越远越空（即尾弹幕滚得越深）。
        # 空轨（没有尾弹幕）永远最优先，其次是尾弹幕右缘已完全进入屏幕的轨道。
        gap = art.DANMAKU_GAP
        candidates = []
        for lane_index, lane in enumerate(self._lanes.rows):
            tail = lane[-1] if lane else None
            if tail is None:
                candidates.append((lane_index, 0.0))
                continue
            # 尾弹幕右缘 = (右缘 - offset) + width；它越靠左，这条轨越空
            tail_right = content.right() - tail.offset + tail.width
            # 只有尾弹幕右缘已完全进入屏幕（tail_right <= right），
            # 且和屏幕右缘之间留出 gap 才安全，否则新弹幕会和它重叠
            if tail_right > content.right() - gap:
                continue
            candidates.append((lane_index, tail_right))
        if not candidates:
            return

        # 节流：两条新弹幕之间至少隔这么久，避免信息刷屏、相同内容连发
        self._danmaku_next_at = getattr(self, "_danmaku_next_at", 0.0)
        if now < self._danmaku_next_at:
            return
        # 最空的轨道（tail_right 最小）优先；并列时按轨道顺序错开
        candidates.sort(key=lambda pair: (pair[1], pair[0]))
        lane_index = candidates[0][0]
        lane = self._lanes.rows[lane_index]

        text, color, icon, head, body = self._next_danmaku(lane_index, now)
        if not text:
            return
        if head or body:
            width = art.danmaku_item_width(font, head, body)
        else:
            width = metrics.horizontalAdvance(text)
        # 新弹幕左缘放在屏幕右缘 + 间隔处，整条从右侧滑入
        lane.append(
            _DanmakuItem(
                text,
                color,
                -gap,
                width,
                icon=icon,
                head=head,
                body=body,
                seed=(now * 0.37 + lane_index * 0.87) % 6.283,
            )
        )
        # 记下下次允许进场的时间：基础间隔 + 按文案长短加点余量，长句多歇一会
        hold = 1.0 + min(1.0, width / max(1.0, content.width()) * 1.4)
        self._danmaku_next_at = now + hold

    def _next_danmaku(self, lane_index: int, now: float = 0.0):
        """按当前会话状态生成一条弹幕，返回 (text, color, icon, head, body)。

        内容分两层：
        - 单会话：状态色图标 + 会话名 + 随状态/工具/项目/耗时变化的中文短句；
        - 全局简报：会话多于一个时，每 5 条插一条汇总（在线数、在忙/等你/刚完成），
          让弹幕不只是各个会话的独白，也有整屏的节奏。
        同一「名字 + 正文」在最近 24 条内不重复；若全被最近用过，轮转最旧的一条。
        """
        if not self._sessions:
            return "", art.AMBER, "dot", "", ""
        active = [s for s in self._sessions if s.state is not AgentState.OFFLINE]
        if not active:
            return "", art.AMBER, "dot", "", ""
        now = now or time.time()
        # 用一个稳定递增的序号轮转，各轨道起点错开、互不复读同一条
        self._danmaku_seq = getattr(self, "_danmaku_seq", 0) + 1
        seq = self._danmaku_seq

        busy_n = sum(1 for s in active if s.is_busy)
        waiting_n = sum(1 for s in active if s.state is AgentState.WAITING)
        done_n = sum(1 for s in active if s.state is AgentState.DONE or s.just_done(now))
        aggregate = len(active) > 1 and seq % 5 == 0

        if aggregate:
            color = art.PHOSPHOR
            icon = "broadcast"
            head = "简报"
            body_options = [
                f"{len(active)} 个会话在线 · {busy_n} 个在忙",
                f"{busy_n} 个在忙 / {len(active)} 个在线",
                f"{waiting_n} 个会话正在等你" if waiting_n else f"画面里还有 {len(active)} 个会话",
                f"{done_n} 个刚交付，去看看吧" if done_n else f"共 {len(active)} 个会话，各忙各的",
                f"眼下 {waiting_n} 个等你 · {busy_n} 个在忙",
            ]
        else:
            session = active[(seq + lane_index) % len(active)]
            state = session.state
            color = STATE_COLOR.get(state, art.AMBER)
            icon = art.danmaku_icon_for_state(state)
            head = art.elide(session.display_title.strip() or "未命名会话", 8, 12) or "未命名会话"
            action = _describe_tool(session.detail)
            age = session.age_text(now)
            project = art.elide(session.project.strip(), 6, 10) if session.project.strip() else ""
            provider = _provider_label(session.provider)

            if state is AgentState.WORKING:
                if action:
                    body_options = [
                        f"正在{action}",
                        f"还在{action}",
                        f"专心{action}",
                        f"{action}中" + (f" · {age}" if age else ""),
                        f"{provider} · {action}" if provider else f"正在{action}",
                    ]
                    if project:
                        body_options.append(f"{project} · {action}")
                else:
                    body_options = [
                        "正在敲键盘" + (f" · 已跑 {age}" if age else ""),
                        "忙得正起劲",
                        "埋头干活中",
                        f"{provider} · 在线干活" if provider else "手指在键盘上飞",
                        "这一轮还没完",
                    ]
            elif state is AgentState.THINKING:
                body_options = [
                    "正在推演中" + (f" · {age}" if age else ""),
                    "把步骤拆开来想",
                    "在脑子里跑方案",
                    "灵光一闪之前",
                    "认真琢磨中",
                    f"{provider} · 帮你想主意" if provider else "仔细盘一盘",
                ]
                if project:
                    body_options.append(f"{project} · 正在构思")
            elif state is AgentState.WAITING:
                wait_age = f" · {age}" if age else ""
                body_options = [
                    "等你确认" + wait_age,
                    "把球传给你了",
                    "就差你一句话",
                    "来验收一下吧",
                    "等你回一声",
                    "待你定夺" + wait_age,
                ]
            elif state is AgentState.DONE:
                body_options = [
                    "收工了，来验收",
                    "又搞定一件",
                    "交付完成",
                    "值得鼓个掌",
                    "刚刚交卷",
                    "成果已就绪",
                ]
            elif state is AgentState.IDLE:
                idle_age = f" · 静了 {age}" if age else ""
                body_options = [
                    "歇着呢" + idle_age,
                    "待命中",
                    "暂时安静",
                    "喝口茶等你",
                    "在后台打盹",
                ]
            else:
                body_options = ["暂时离线", "不在状态", "等它回来"]

        # 去重：最近发过的「完整文案」不再重复。宁可换一句，也不让同一条
        # 在短时间内刷屏。窗口取最近 24 条，覆盖约十余秒内的所有弹幕。
        self._danmaku_recent = getattr(self, "_danmaku_recent", [])
        pairs = [(f"{head} · {body}", body) for body in body_options if body]
        chosen = next((pair for pair in pairs if pair[0] not in self._danmaku_recent), None)
        if chosen is None:
            # 全部都在最近出现过（极端：长时间状态不变且只有一条会话）：
            # 退而求其次，轮转最旧的那句，避免总是重复同一句
            chosen = pairs[len(self._danmaku_recent) % len(pairs)]
        full, body = chosen
        self._danmaku_recent.append(full)
        if len(self._danmaku_recent) > 24:
            self._danmaku_recent = self._danmaku_recent[-24:]
        return full, color, icon, head, body

    def _paint_screen(self, painter: QPainter, content: QRectF, now: float) -> None:
        self._sprite_hit = QRectF()
        # 水屏：工具箱在喝水页时，小电脑屏幕切成整屏像素水缸
        if self._view == "water":
            self._cells = []
            d = self._water_data
            water_art.draw_water_screen(
                painter, content, self._water_physics,
                d["ratio"], d["count"],
                d.get("goal_ml", 2000), d.get("amount_ml", 250),
                d.get("seconds"), now, burst=self._water_burst,
            )
            return
        # 天气视图：lever 拨到下档时，屏幕整块切成天气详情，不画机器人和弹幕
        if self._view == "weather":
            self._cells = []
            wa.draw_weather_screen(
                painter, content, self._weather, self._weather_city, now
            )
            return
        # 精灵模式：小电脑屏幕换成小精灵，水屏/天气作为页面联动仍优先。
        if self._mini_mode == "sprite":
            self._cells = []
            self._paint_sprite_screen(painter, content, now)
            return
        sessions = [s for s in self._sessions if s.state is not AgentState.OFFLINE]
        busy = any(session.is_busy for session in sessions)
        lod = 2 if content.width() >= 90 else (1 if content.width() >= 56 else 0)

        self._cells = []
        # 所有落位前先吸到设备像素栅格：125% 缩放下不吸就是半个像素，字沿发糊带彩
        dpr = self.devicePixelRatioF()

        def sn(value: float) -> float:
            return art.snap(value, dpr)

        tape_h = art.tape_height(self._scale)
        rows, cols, unit, visible, show_tape = art.plan_layout(
            len(sessions), content.width(), content.height(), tape_h
        )
        gap_x = art.cell_gap(cols) if cols else 4.0
        gap_y = art.row_gap(rows, content.height()) if rows else 4.0
        if not show_tape:
            tape_h = 0.0
        cell_w = (content.width() - (cols - 1) * gap_x) / max(1, cols)
        cell_h = (content.height() - (rows - 1) * gap_y) / max(1, rows)
        sprite = art.robot_size(unit)

        # 地板跟着名牌走：有胶带时抬起来，没有就贴底。
        floor_offset = tape_h + 2.0 if show_tape else 3.0
        painter.drawPixmap(
            int(sn(content.left())),
            int(sn(content.top())),
            self._scene_pixmap(content, now, busy, lod, floor_offset),
        )

        # 弹幕画在场景之上、机器人之下：是"身后"的信息流
        if self._danmaku and sessions:
            self._advance_danmaku(content, now)
            art.draw_danmaku(painter, content, self._lanes, now)
        elif not self._danmaku and (self._lanes.rows[0] or self._lanes.rows[1]):
            self._lanes = _DanmakuLanes()

        # 天气角标：屏幕右上角一行小字，无论有没有会话都常驻（有数据时）
        self._paint_weather_badge(painter, content)

        if not sessions:
            art.draw_standby(painter, content, now, self.skin_for(None))
            # 会话刚跑完就掉出视野（超过 15 分钟窗口）时，屏幕只剩空房间：
            # 这种时候更该让"谁干完了"留在屏幕上，所以横幅要在提前返回之前画
            self._paint_banner(painter, content, now)
            return

        # 同平台每个会话的剪影、配饰与偏色都由 id 哈希决定：
        # 同一平台内会混用多种造型，会话增减或重启都不会改变已生效的外观。
        looks: dict = {}
        for item in sessions:
            looks[id(item)] = art.look_for_session(
                item.id, item.provider, self.skin_for(item.provider)
            )

        for index, session in enumerate(sessions[:visible]):
            row, col = divmod(index, cols)
            cell = QRectF(
                sn(content.left() + col * (cell_w + gap_x)),
                sn(content.top() + row * (cell_h + gap_y)),
                sn(cell_w),
                sn(cell_h),
            )
            # 脚踩基线：机器人站在格子的下沿，脚不压名牌、头顶也留得出星星
            origin_x = sn(cell.center().x() - sprite / 2)
            origin_y = sn(max(cell.top(), cell.bottom() - tape_h - sprite - 3))
            # 脚下的投影：有了它机器人才是"站在屋里"，不是贴在背景上
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(0, 0, 0, 78))
            painter.drawEllipse(
                QRectF(
                    origin_x + sprite * 0.16,
                    origin_y + sprite - 1.6,
                    sprite * 0.68,
                    3.2,
                )
            )
            since = max(0.0, now - session.since if session.since else 0.0)
            seed = (hash(session.id) % 100) / 10.0
            look = looks.get(id(session))
            skin = look.skin if look is not None else self.skin_for(session.provider)
            # 姿势随帧号、眨眼/等待/完成动效随墙钟；按透明的角色小图合成，
            # 弹幕和名牌仍独立绘制。
            pixmap = self._robot_pixmap(
                session.provider,
                session.state,
                unit,
                since,
                now,
                seed,
                skin,
                look,
                session_id=session.id,
            )
            # 角色偶尔会把手、道具或思考点伸到本格之外；只让成图
            # 越过屏幕边缘的部分被裁掉，不截到旁边的会话或名牌上。
            painter.save()
            painter.setClipRect(content)
            painter.drawPixmap(
                QPointF(sn(origin_x - unit), sn(origin_y - 8 * unit)), pixmap
            )
            painter.restore()
            if show_tape:
                art.draw_tape(
                    painter,
                    QRectF(cell.left(), cell.bottom() - tape_h, cell.width(), tape_h),
                    session.display_title,
                    1.0 if session.state is not AgentState.IDLE else 0.72,
                    session.just_done(now),
                    s=self._scale,
                )
            # 命中区就是机器人本体（含 1 单位余量），不是整个格子：
            # 按整格算的话点名牌、点空地板都会跳走，"点机壳开工具箱"的手感全乱
            self._cells.append(
                (
                    QRectF(
                        origin_x - unit * 0.5,
                        origin_y - unit * 1.5,
                        sprite + unit,
                        sprite + unit * 2,
                    ),
                    session,
                )
            )

        extra = len(sessions) - visible
        if extra > 0:
            art.draw_overflow(painter, content, extra, s=self._scale)

        # 横幅压在最上层：谁完成了，直接写在屏幕正中
        self._paint_banner(painter, content, now)

    def _paint_banner(self, painter: QPainter, content: QRectF, now: float) -> None:
        if self._banner_text:
            art.draw_banner(
                painter,
                content,
                self._banner_text,
                now - self._banner_start,
                s=self._scale,
            )

    def _paint_weather_badge(self, painter: QPainter, content: QRectF) -> None:
        """屏幕右上角的天气角标：像素图标 + 温度 + 城市，有数据才画。"""
        report = self._weather
        if report is None or getattr(report, "current", None) is None:
            return
        current = report.current
        icon_key = current.icon
        temperature = f"{current.temperature:.0f}°"
        city = self._weather_city or getattr(report, "city", "") or ""
        wa.draw_weather_badge(painter, content, icon_key, temperature, city)

    # ---------------------------------------------------------- 圆片

    def _paint_orb(self, painter: QPainter) -> None:
        scale = self._enter * (1.0 + 0.026 * self._hover - 0.030 * self._press) * self._scale
        radius = BALL_SIZE / 2 * scale
        center = QPointF(self.width() / 2.0, self.height() / 2.0)

        # 投影和表壳是静态的渐变/金属层，只有改变尺寸、主题或悬停形变才需要重画。
        # 30fps 时把这两层提前合成一次，远比重画径向渐变省 CPU。
        key = (
            self.width(),
            self.height(),
            round(radius, 3),
            round(self._scale, 3),
            round(self._hover, 3),
            Theme.dark,
            round(self.devicePixelRatioF(), 3),
        )
        if self._orb_base_cache is None or self._orb_base_key != key:
            pixmap = art.device_pixmap(self.width(), self.height(), self.devicePixelRatioF())
            base = QPainter(pixmap)
            base.setRenderHint(QPainter.Antialiasing, True)
            self._paint_shadow(base, center, radius)
            self._paint_watch_case(base, center, radius)
            base.end()
            self._orb_base_cache = pixmap
            self._orb_base_key = key
        painter.drawPixmap(QPointF(0, 0), self._orb_base_cache)

        # 有 agent 会话：辉光管显示活跃会话数 + 状态刻度；没有则回落 CPU 占用表
        active = [s for s in self._sessions if s.state is not AgentState.OFFLINE]
        busy = any(s.is_busy for s in active)
        if active:
            self._paint_status_ticks(painter, center, radius, active)
            self._paint_nixie_digits(painter, center, radius, f"{len(active)}")
            self._paint_second_hand(painter, center, radius, busy)
            self._paint_state_word(painter, center, radius, active)
        else:
            self._paint_status_ticks(painter, center, radius, [])
            self._paint_nixie_digits(painter, center, radius, f"{self._draw_cpu:.0f}")
            self._paint_second_hand(painter, center, radius, False)
            self._paint_reading(painter, center, radius)

    def _paint_second_hand(
        self,
        painter: QPainter,
        center: QPointF,
        radius: float,
        busy: bool,
    ) -> None:
        """表盘中央的秒针：宝玑式细长针 + 菱形针尖 + 尾锤。

        它现在是一根「活动指示针」——转速跟随 agent 忙碌程度：
        - 有 agent 在忙：指针高速匀速旋转（约 3 秒一圈），像表在「运转」；
        - 全部空闲/无会话：指针停摆，只在 12 点附近小幅来回摆动（节拍器），
          像呼吸一样暗示「活着但没在跑」。
        用相位积分器平滑累加，转速切换时指针连续、不跳针。
        """
        scale = self._scale
        now = time.time()

        # ---- 相位积分：根据忙碌程度算目标角速度，平滑累加 ----
        dt = now - self._hand_last if self._hand_last else 0.0
        self._hand_last = now
        if dt > 0.25:  # 跳帧/暂停后不猛冲
            dt = 0.033
        if busy:
            # 忙碌：约 9 秒一圈（40°/s），舒缓运转，不晃眼
            target_w = math.radians(40.0)
            self._hand_phase += target_w * dt
            ang = self._hand_phase
        else:
            # 空闲：不匀速转，而是做节拍器式摆动——围绕 12 点方向（90°）
            # 在 ±22° 间来回摆，像呼吸一样，暗示「活着但没在跑」
            ang = math.radians(90.0) + math.sin(now * 2.2) * math.radians(22.0)
            self._hand_phase = ang

        hand_len = radius - 11.0 * scale   # 针尖几乎抵到刻度内圈
        tail_len = 9.0 * scale             # 反向尾端

        # 方向单位向量（针尖方向 / 尾端方向）
        dx = math.cos(ang)
        dy = -math.sin(ang)
        hx = center.x() + hand_len * dx
        hy = center.y() + hand_len * dy
        tx = center.x() - tail_len * dx
        ty = center.y() - tail_len * dy

        dark = Theme.dark
        if dark:
            glow_c, hand_c, tip_c = (_NIXIE, _NIXIE_HI, _NIXIE_CORE)
            glow_a = 0.38
        else:
            # 蓝钢宝玑针：白盘上深蓝细针，辉光很克制，只有淡淡蓝晕
            glow_c, hand_c, tip_c = (_L_ACCENT, _L_NUM, "#2E5A9E")
            glow_a = 0.22

        painter.setRenderHint(QPainter.Antialiasing, True)
        # 秒针辉光（柔光垫底）
        glow = QColor(glow_c)
        glow.setAlphaF(glow_a)
        painter.setPen(QPen(glow, 3.0 * scale, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(QPointF(tx, ty), QPointF(hx, hy))
        # 秒针本体（细）
        hand = QColor(hand_c)
        painter.setPen(QPen(hand, 1.4 * scale, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(QPointF(tx, ty), QPointF(hx, hy))

        # 菱形针尖：针身顶端收成一颗菱形（沿针方向拉长的纺锤）
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(tip_c))
        dia_len = 8.0 * scale      # 菱形长半轴
        dia_wid = 3.0 * scale      # 菱形宽半轴
        # 菱形四个顶点：尖端、尾点、左右两侧（垂直于针方向）
        px = -dy
        py = dx
        tip_pt = QPointF(hx + dia_len * dx, hy + dia_len * dy)
        base_pt = QPointF(hx - dia_len * 0.6 * dx, hy - dia_len * 0.6 * dy)
        side_a = QPointF(hx + dia_wid * px, hy + dia_wid * py)
        side_b = QPointF(hx - dia_wid * px, hy - dia_wid * py)
        poly = QPolygonF([tip_pt, side_a, base_pt, side_b])
        painter.drawPolygon(poly)

        # 尾锤：反向尾端的菱形配重，让针有重心感
        painter.setBrush(QColor(tip_c))
        tail_dia = 4.0 * scale
        tail_pt = QPointF(tx, ty)
        tail_a = QPointF(tx + tail_dia * px, ty + tail_dia * py)
        tail_b = QPointF(tx - tail_dia * px, ty - tail_dia * py)
        painter.drawPolygon(QPolygonF([
            QPointF(tx - tail_dia * dx, ty - tail_dia * dy),
            tail_a,
            QPointF(tx + tail_dia * dx, ty + tail_dia * dy),
            tail_b,
        ]))

        # 中心轴点
        painter.setBrush(QColor(tip_c))
        painter.drawEllipse(center, 1.8 * scale, 1.8 * scale)
        # 针尖菱形中心一颗小亮点，强化"针"的存在感
        tip = QColor(tip_c)
        painter.setBrush(tip)
        painter.drawEllipse(QPointF(hx, hy), 1.1 * scale, 1.1 * scale)

    def _paint_status_ticks(
        self,
        painter: QPainter,
        center: QPointF,
        radius: float,
        sessions: List[AgentSession],
    ) -> None:
        """表盘外围的辉光刻度：一圈淡刻度 + 每个会话点亮一个辉光点。

        像怀表盘面边缘的刻度线；有会话时，每个会话对应一颗小辉光灯，
        颜色按其状态、忙时呼吸。刻度就是「状态环」的怀表化表达。
        """
        scale = self._scale
        painter.setPen(Qt.NoPen)
        now = time.time()
        dark = Theme.dark
        tick_col = QColor(_TICK if dark else _L_TICK)
        scan_hi = QColor(_NIXIE_HI if dark else _L_ACCENT)
        scan_core = QColor(_NIXIE if dark else _L_ACCENT)

        # 一圈淡刻度线（表盘刻度）
        tick_r = radius - 6.0 * scale
        tick_len = 3.0 * scale
        tick_col.setAlphaF(0.7 if dark else 0.85)
        painter.setBrush(tick_col)
        for a in range(0, 360, 15):
            ang = math.radians(a)
            ix = center.x() + tick_r * math.cos(ang)
            iy = center.y() - tick_r * math.sin(ang)
            ox = center.x() + (tick_r - tick_len) * math.cos(ang)
            oy = center.y() - (tick_r - tick_len) * math.sin(ang)
            painter.setPen(QPen(tick_col, max(1, int(1.0 * scale))))
            painter.drawLine(QPointF(ix, iy), QPointF(ox, oy))

        # 12/3/9 点位罗马数字：高级腕表的标志性刻度；6 点位让给状态词
        # （真实腕表 6 点位常是日期窗/小盘，此处状态词充当"6 点位功能显示"）
        roman = {90: "XII", 0: "III", 180: "IX"}
        roman_col = QColor(_TICK if dark else _L_NUM)
        roman_col.setAlphaF(0.9 if dark else 0.95)
        roman_font = _display_font(max(6, int(9 * scale)), QFont.Weight.DemiBold)
        roman_fm = QFontMetricsF(roman_font)
        roman_r = tick_r - tick_len - 8.0 * scale
        painter.setFont(roman_font)
        painter.setPen(roman_col)
        for a, label in roman.items():
            ang = math.radians(a)
            rx = center.x() + roman_r * math.cos(ang)
            ry = center.y() - roman_r * math.sin(ang)
            rw = roman_fm.horizontalAdvance(label)
            painter.drawText(
                QRectF(rx - rw / 2.0, ry - 6 * scale, rw, 12 * scale),
                Qt.AlignHCenter | Qt.AlignVCenter,
                label,
            )

        # 旋转扫描光斑：一道沿刻度环顺时针游走的辉光，像雷达扫过表盘
        scan_ang = math.radians((now * 60.0) % 360.0)  # 约 6 秒一圈
        scan_r = tick_r - tick_len * 0.5
        # 主光斑（更亮更大）
        sx = center.x() + scan_r * math.cos(scan_ang)
        sy = center.y() - scan_r * math.sin(scan_ang)
        scan_hi.setAlphaF(0.95)
        painter.setBrush(scan_hi)
        painter.drawEllipse(QPointF(sx, sy), 2.4 * scale, 2.4 * scale)
        # 主光斑外圈光晕
        scan_halo = QColor(scan_core)
        scan_halo.setAlphaF(0.35 if dark else 0.28)
        painter.setBrush(scan_halo)
        painter.drawEllipse(QPointF(sx, sy), 4.5 * scale, 4.5 * scale)
        # 拖尾：光斑「身后」跟一小段渐隐尾巴（逆着运动方向，即角度减小方向）
        for k in range(1, 6):
            tail_ang = scan_ang - math.radians(k * 7.0)
            tx = center.x() + scan_r * math.cos(tail_ang)
            ty = center.y() - scan_r * math.sin(tail_ang)
            tail = QColor(scan_core)
            tail.setAlphaF(max(0.0, 0.6 - k * 0.11))
            painter.setBrush(tail)
            painter.drawEllipse(QPointF(tx, ty), 1.8 * scale, 1.8 * scale)

        # 会话辉光点：沿刻度内圈分布
        if not sessions:
            return
        n = len(sessions)
        dot_r = 2.2 * scale
        for i, session in enumerate(sessions):
            a = 90.0 - i * (360.0 / n)
            ang = math.radians(a)
            dot_r_cur = tick_r - tick_len - 3.0 * scale
            dx = center.x() + dot_r_cur * math.cos(ang)
            dy = center.y() - dot_r_cur * math.sin(ang)
            color = STATE_COLOR.get(session.state, art.DIM)
            # 忙的会话明显呼吸，其余轻微呼吸，整圈都"活"着
            # 呼吸幅度适中：忙时亮度 0.5~1.0 间脉动，光晕轻微涨缩
            if session.is_busy:
                pulse = 0.5 + 0.5 * math.sin(now * 4.0 + i)
            else:
                pulse = 0.82 + 0.18 * math.sin(now * 2.0 + i * 1.7)
            col = QColor(color)
            col.setAlphaF(0.65 + 0.35 * pulse)
            # 辉光光晕：半径随呼吸轻微涨缩，亮度同步
            halo = QColor(color)
            halo.setAlphaF(0.30 * pulse)
            halo_r = dot_r * (2.3 + 0.6 * pulse)
            painter.setBrush(halo)
            painter.drawEllipse(QPointF(dx, dy), halo_r, halo_r)
            halo2 = QColor(color)
            halo2.setAlphaF(0.12 * pulse)
            painter.setBrush(halo2)
            painter.drawEllipse(QPointF(dx, dy), halo_r * 1.4, halo_r * 1.4)
            painter.setBrush(col)
            painter.drawEllipse(QPointF(dx, dy), dot_r, dot_r)

    def _paint_nixie_digits(
        self,
        painter: QPainter,
        center: QPointF,
        radius: float,
        text: str,
    ) -> None:
        """辉光管（Nixie）数字：橙红发光字 + 柔和光晕，中心大号。

        辉光管的标志性观感是「光从阴极丝边缘晕开，玻璃管内一片泛光」。
        先铺一层以数字为心的径向渐变光晕，再画几层扩大的柔光文字，最后叠
        亮白芯的数字本体。辉光强度随电流波动呼吸，偶尔轻颤，像真辉光管。
        """
        scale = self._scale
        size = max(16, int(34 * scale))
        font = _display_font(size, QFont.Weight.DemiBold)
        fm = QFontMetricsF(font)
        w = fm.horizontalAdvance(text)
        baseline = center.y() + fm.capHeight() / 2.0 - 2.0 * scale

        dark = Theme.dark
        glow_c, hi_c, core_c = _nixie_palette(dark)

        # 辉光电流波动：主呼吸 + 高频微颤 + 偶尔的灯丝闪烁
        now = time.time()
        breathe = 0.82 + 0.18 * math.sin(now * 1.8)                      # 慢呼吸
        flicker = 1.0 + 0.06 * math.sin(now * 7.3) + 0.04 * math.sin(now * 13.7)  # 微颤
        spike = 1.0 + 0.25 * max(0.0, math.sin(now * 0.9 + 1.3)) ** 8    # 偶尔闪一下
        glow_k = breathe * flicker * spike
        # 浅色模式下辉光收着点，避免白盘上糊成一团（泛光更淡、更轻）
        if not dark:
            glow_k = 0.55 + 0.45 * glow_k
            glow_alpha = 0.30   # 泛光主层 alpha 起点（深色 0.55，浅色减半再减）
        else:
            glow_alpha = 0.55
        # 呼吸、微颤和偶尔的灯丝闪烁峰值会叠到 1.4 左右。颜色 alpha 只能
        # 落在 [0, 1]；不钳制时 Qt 会拒绝 setAlphaF 并报 invalid value，
        # 受影响的柔光层要么保持上一次的强度、要么直接丢失渐变。
        glow_k = max(0.0, min(1.0, glow_k))

        # 1. 大范围泛光：以数字为中心的径向渐变，向外晕开，强度随电流波动
        # 浅色泛光收小、更淡，避免白盘上糊成一片压住秒针
        if dark:
            glow_r = size * 1.15 * (0.95 + 0.05 * breathe)
        else:
            glow_r = size * 0.92 * (0.95 + 0.05 * breathe)
        glow = QRadialGradient(center, glow_r)
        g0 = QColor(glow_c); g0.setAlphaF(glow_alpha * glow_k)
        g1 = QColor(glow_c); g1.setAlphaF(glow_alpha * 0.55 * glow_k)
        g2 = QColor(glow_c); g2.setAlphaF(glow_alpha * 0.22 * glow_k)
        g3 = QColor(glow_c); g3.setAlphaF(0.0)
        glow.setColorAt(0.0, g0)
        glow.setColorAt(0.4, g1)
        glow.setColorAt(0.7, g2)
        glow.setColorAt(1.0, g3)
        painter.setPen(Qt.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(center, glow_r, glow_r)

        # 2. 柔光文字：几层略大的字，逐层淡出，制造阴极丝的晕开
        painter.setFont(font)
        soft_k = 0.55 if not dark else 1.0   # 浅色柔光层减半，白盘上更清透
        # 原先把 alpha 与字号增量错位解包：第一层拿 3.0 当 alpha，后两层拿
        # 1.5 / 0.5 当 alpha，前两层几乎一直超过 1，Qt 拒绝变色并持续刷警告。
        # 这里直接按真实含义解包。
        for alpha, grow in ((0.30, 3), (0.16, 2), (0.10, 1)):
            col = QColor(glow_c)
            col.setAlphaF(alpha * glow_k * soft_k)
            painter.setPen(col)
            lf = _display_font(size + int(grow), QFont.Weight.Black)
            painter.setFont(lf)
            lfm = QFontMetricsF(lf)
            lw = lfm.horizontalAdvance(text)
            lbl = center.y() + lfm.capHeight() / 2.0 - 2.0 * scale
            painter.drawText(QPointF(center.x() - lw / 2.0, lbl), text)

        # 3. 数字本体：亮色，纤细一点，最亮的是芯
        painter.setFont(font)
        hi = QColor(hi_c)
        hi.setAlphaF(min(1.0, 0.9 * glow_k + 0.1))
        painter.setPen(hi)
        painter.drawText(QPointF(center.x() - w / 2.0, baseline), text)
        core = QColor(core_c)
        core.setAlphaF(min(1.0, 0.85 * glow_k + 0.15))
        painter.setPen(core)
        painter.drawText(QPointF(center.x() - w / 2.0, baseline), text)

    def _paint_state_word(
        self,
        painter: QPainter,
        center: QPointF,
        radius: float,
        sessions: List[AgentSession],
    ) -> None:
        """数字下方一小行辉光状态词，用怀表的低调方式表达当前最紧急状态。"""
        scale = self._scale
        busy = [s for s in sessions if s.is_busy]
        waiting = [s for s in sessions if s.state is AgentState.WAITING]
        dark = Theme.dark
        if busy:
            label = "WORKING"
            tone = QColor(_NIXIE if dark else _L_ACCENT)
        elif waiting:
            label = "WAITING"
            tone = QColor(art.HOT)
        else:
            label = "STANDBY"
            tone = QColor(_NIXIE_DIM if dark else _L_TICK)
        font = _display_font(max(6, int(7 * scale)), QFont.Weight.Bold)
        painter.setFont(font)
        fm = QFontMetricsF(font)
        w = fm.horizontalAdvance(label)
        # 状态词辉光呼吸：忙时明显脉动，其余轻微；呼吸作用于亮度+光晕一起，起伏更明显
        now = time.time()
        if busy:
            word_k = 0.55 + 0.45 * math.sin(now * 3.2)
        else:
            word_k = 0.85 + 0.15 * math.sin(now * 1.5)
        word_y = center.y() + radius * 0.40
        # 光晕字垫底（光晕呼吸幅度更大，营造"灯在喘"的观感）
        halo = QColor(tone)
        halo.setAlphaF(0.45 * word_k)
        painter.setPen(halo)
        glow_font = _display_font(max(6, int(7 * scale)), QFont.Weight.Black)
        painter.setFont(glow_font)
        painter.drawText(
            QRectF(center.x() - w / 2.0, word_y, w, 12 * scale),
            Qt.AlignHCenter | Qt.AlignVCenter,
            label,
        )
        # 本体
        painter.setFont(font)
        body = QColor(tone)
        body.setAlphaF(min(1.0, 0.6 + 0.4 * word_k))
        painter.setPen(body)
        painter.drawText(
            QRectF(center.x() - w / 2.0, word_y, w, 12 * scale),
            Qt.AlignHCenter | Qt.AlignVCenter,
            label,
        )

    def _paint_shadow(self, painter: QPainter, center: QPointF, radius: float) -> None:
        """一层宽而淡的投影：桌面控件要像浮着，不能像贴了一张灰边。

        芯片是深色的，投影比玻璃球略收、略淡，避免和暗底糊成一团。
        """
        painter.setPen(Qt.NoPen)
        solid = 26 if not Theme.dark else 90
        grow = min(11.0 * self._scale, SHADOW * self._scale * 0.9)
        offset = QPointF(center.x(), center.y() + 3.0 + 1.2 * self._hover)
        r = radius + grow
        grad = QRadialGradient(offset, r)
        base = QColor(6, 8, 14)
        import math as _m
        for i in range(12):
            stop = i / 11.0
            factor = (0.5 + 0.5 * _m.cos(stop * _m.pi)) ** 1.35
            tint = QColor(base)
            tint.setAlpha(int(round(solid * factor)))
            grad.setColorAt(stop, tint)
        painter.setBrush(grad)
        painter.drawEllipse(offset, r, r)
        art.draw_dither(
            painter,
            QRectF(offset.x() - r, offset.y() - r, r * 2, r * 2),
            0.6,
        )

    def _paint_watch_case(self, painter: QPainter, center: QPointF, radius: float) -> None:
        """赛博怀表表壳：圆形金属表圈 + 深色表盘 + 顶部表冠（旋钮）。

        怀表 = 圆。表圈是暗钢金属（带受光面），内圈深色表盘，辉光数字浮在
        表盘上；顶部一枚小表冠强化「怀表」的身份。
        """
        scale = self._scale
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        dark = Theme.dark

        # ---- 金属表圈 ----
        bezel_r = radius
        if dark:
            bezel = QRadialGradient(
                QPointF(center.x() - radius * 0.3, center.y() - radius * 0.35), radius * 1.5
            )
            bezel.setColorAt(0.0, QColor(_BEZEL_HI))
            bezel.setColorAt(0.55, QColor(_BEZEL))
            bezel.setColorAt(1.0, QColor("#26282F"))
        else:
            # 抛光钢圈：上下分界的硬明暗过渡（上半亮、下半暗），像镜面金属反光
            bezel = QLinearGradient(center.x(), center.y() - bezel_r,
                                    center.x(), center.y() + bezel_r)
            bezel.setColorAt(0.0, QColor(_L_BEZEL_HI))
            bezel.setColorAt(0.49, QColor(_L_BEZEL_HI))
            bezel.setColorAt(0.51, QColor(_L_BEZEL_DK))
            bezel.setColorAt(1.0, QColor("#9AA1AE"))
        painter.setPen(Qt.NoPen)
        painter.setBrush(bezel)
        painter.drawEllipse(QPointF(center.x(), center.y()), bezel_r, bezel_r)

        # 表圈外轮廓线：最外缘一圈收边，让怀表轮廓利落、和投影/背景明确分开
        if dark:
            # 暗钢圈在深色桌面上要靠一圈微亮金属边"浮"出来
            outline = QPen(QColor("#4A4E5A"), 1)
        else:
            # 抛光钢圈用一圈中灰细边收口
            outline = QPen(QColor("#8A93A6"), 1)
        painter.setPen(outline)
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(QPointF(center.x(), center.y()), bezel_r - 0.5, bezel_r - 0.5)

        # 浅色：表圈左右两端（3点/9点）的分界高光，强化抛光钢的"镜面折线"
        if not dark:
            seam = QPen(QColor(255, 255, 255, 150), max(1, int(1.2 * scale)))
            painter.setPen(seam)
            painter.setBrush(Qt.NoBrush)
            seam_rect = QRectF(center.x() - bezel_r + 1.5, center.y() - bezel_r + 1.5,
                               bezel_r * 2 - 3, bezel_r * 2 - 3)
            painter.drawArc(seam_rect, 355 * 16, 10 * 16)   # 右侧 3 点附近
            painter.drawArc(seam_rect, 175 * 16, 10 * 16)   # 左侧 9 点附近

        # 表圈外缘一道高光（金属反光）
        highlight = QPen(QColor(255, 255, 255, 36 if dark else 90), max(1, int(1.0 * scale)))
        painter.setPen(highlight)
        painter.setBrush(Qt.NoBrush)
        painter.drawArc(
            QRectF(center.x() - bezel_r + 1, center.y() - bezel_r + 1,
                   bezel_r * 2 - 2, bezel_r * 2 - 2),
            40 * 16, 100 * 16,
        )

        # ---- 表盘 ----
        dial_r = radius - 6.0 * scale
        dial = QRadialGradient(
            QPointF(center.x() - dial_r * 0.25, center.y() - dial_r * 0.3), dial_r * 1.7
        )
        if dark:
            dial.setColorAt(0.0, QColor(_DIAL_HI))
            dial.setColorAt(0.6, QColor(_DIAL))
            dial.setColorAt(1.0, QColor("#0D0E13"))
        else:
            dial.setColorAt(0.0, QColor(_L_DIAL_HI))
            dial.setColorAt(0.6, QColor(_L_DIAL))
            dial.setColorAt(1.0, QColor(_L_DIAL_DK))
        painter.setPen(Qt.NoPen)
        painter.setBrush(dial)
        painter.drawEllipse(QPointF(center.x(), center.y()), dial_r, dial_r)

        # 表盘内阴影：沿内缘一圈由外向内晕开的暗影，让表盘像"凹"进表圈里
        # （中心透明、边缘渐深，只作用于表盘最外一环，不动中央数字区）
        recess = QRadialGradient(center, dial_r)
        if dark:
            shadow_c = QColor("#05060A")
            shadow_a = 120
        else:
            shadow_c = QColor("#8A93A6")
            shadow_a = 90
        s0 = QColor(shadow_c); s0.setAlphaF(0.0)
        s1 = QColor(shadow_c); s1.setAlphaF(0.0)
        s2 = QColor(shadow_c); s2.setAlphaF(shadow_a / 255.0 * 0.55)
        s3 = QColor(shadow_c); s3.setAlphaF(shadow_a / 255.0)
        recess.setColorAt(0.0, s0)
        recess.setColorAt(0.70, s1)
        recess.setColorAt(0.90, s2)
        recess.setColorAt(1.0, s3)
        painter.setBrush(recess)
        painter.drawEllipse(QPointF(center.x(), center.y()), dial_r, dial_r)

        # 表盘内圈一道极细轮廓线（区分表盘与表圈）
        if dark:
            inner_ring = QPen(QColor(255, 255, 255, 18), 1)
        else:
            # 白盘需要一条清晰的细线勾边，否则和浅灰表圈糊在一起；
            # 用带蓝调的金属灰，和宝玑蓝指针呼应，比纯黑更柔和。
            inner_ring = QPen(QColor("#8A93A6"), 1)
        painter.setPen(inner_ring)
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(QPointF(center.x(), center.y()), dial_r - 1, dial_r - 1)

        # ---- 表冠（顶部小旋钮）----
        crown_w = 10.0 * scale
        crown_h = 7.0 * scale
        crown_x = center.x() - crown_w / 2
        crown_y = center.y() - bezel_r - crown_h + 3.0 * scale
        crown_grad = QLinearGradient(crown_x, crown_y, crown_x, crown_y + crown_h)
        if dark:
            crown_grad.setColorAt(0.0, QColor(_BEZEL_HI))
            crown_grad.setColorAt(1.0, QColor("#2A2C33"))
        else:
            crown_grad.setColorAt(0.0, QColor(_L_CROWN))
            crown_grad.setColorAt(1.0, QColor("#B9BDC8"))
        painter.setPen(Qt.NoPen)
        painter.setBrush(crown_grad)
        painter.drawRoundedRect(
            QRectF(crown_x, crown_y, crown_w, crown_h),
            2.0 * scale, 2.0 * scale,
        )
        # 表冠上的齿纹（几道竖线）
        crown_line = QPen(QColor(0, 0, 0, 60 if dark else 40), 1)
        painter.setPen(crown_line)
        for i in range(1, 4):
            lx = crown_x + crown_w * i / 4
            painter.drawLine(
                QPointF(lx, crown_y + 1), QPointF(lx, crown_y + crown_h - 1)
            )

        # ---- 表盘玻璃反光（左上角一抹柔光）----
        glass = QLinearGradient(
            center.x() - dial_r, center.y() - dial_r,
            center.x() + dial_r * 0.2, center.y() + dial_r * 0.2,
        )
        glass.setColorAt(0.0, QColor(255, 255, 255, 40 if dark else 90))
        glass.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(glass)
        painter.drawEllipse(QPointF(center.x() - dial_r * 0.35, center.y() - dial_r * 0.35),
                            dial_r * 0.55, dial_r * 0.55)

        painter.restore()

    def _paint_reading(self, painter: QPainter, center: QPointF, radius: float) -> None:
        """CPU 回落形态：数字已是辉光管显示，这里补一行内存 + 百分比的小字。"""
        hover = self._hover
        scale = self._scale
        # 数字下方：百分比号 + 内存（悬停时显示内存，否则只显示 %）
        sub_font = _display_font(max(8, int(10 * scale)), QFont.Weight.Bold)
        painter.setFont(sub_font)
        pct = QColor(_NIXIE_DIM if Theme.dark else _L_TICK)
        painter.setPen(pct)
        if hover > 0.02:
            label = f"CPU {self._draw_cpu:.0f}% · MEM {self._draw_mem:.0f}%"
        else:
            label = "CPU LOAD"
        painter.drawText(
            QRectF(center.x() - radius * 0.6, center.y() + radius * 0.42,
                   radius * 1.2, 12 * scale),
            Qt.AlignHCenter | Qt.AlignVCenter,
            label,
        )

    # ------------------------------------------------------------------
    # 位置
    # ------------------------------------------------------------------

    def move_to_saved(self, pos: Optional[QPoint]) -> None:
        """恢复上次位置；没有记录就贴右侧屏幕中部。"""
        if pos is not None:
            target = _clamp_rect_to_work_areas(QRect(pos, self.size()), _work_areas())
            if target is not None:
                self.move(target)
            return
        screen = QApplication.primaryScreen() or self.screen()
        area = screen.availableGeometry() if screen else None
        if area is None:
            return
        self.move(
            area.left() + area.width() - self.width() - 18,
            area.top() + (area.height() - self.height()) // 2,
        )
