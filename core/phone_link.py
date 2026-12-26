"""只读读取 Windows「手机连接」里最近收到的短信验证码。

不联网、不操作手机、不点击/标记已读，也不把短信写盘。UI Automation 只在
调用方线程读取；GUI 应把 ``read()`` 放到后台线程并只接收 CodeSnapshot。
"""

from __future__ import annotations

import re
import time
import unicodedata
from datetime import datetime, timedelta
from typing import Any, Iterable, Iterator

from .verification_codes import (
    CodeSnapshot,
    MAX_ACTIVE_CODES,
    SmsMessage,
    active_codes_from_messages,
)


WINDOW_NAMES = ("手机连接", "Phone Link")
_BIDI_RE = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_PRIVATE_ONLY_RE = re.compile(r"^[\ue000-\uf8ff\s]+$")
_CLOCK_RE = re.compile(r"^(\d{1,2}):(\d{2})$")
_CN_FULL_RE = re.compile(
    r"(\d{4})年\s*(\d{1,2})月\s*(\d{1,2})日?\s*(\d{1,2}):(\d{2})"
)
_CN_MONTH_FIRST_RE = re.compile(
    r"(\d{1,2})月\s*(\d{1,2})日?\s*[,，]?\s*(\d{4})\s*(\d{1,2}):(\d{2})"
)
_ISO_RE = re.compile(
    r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\s+(\d{1,2}):(\d{2})"
)
_NUMERIC_RE = re.compile(
    r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})\s+(\d{1,2}):(\d{2})"
)


def _clean(text: Any) -> str:
    return _BIDI_RE.sub("", unicodedata.normalize("NFKC", str(text or ""))).strip()


def _control_type(ctrl: Any) -> str:
    try:
        value = getattr(ctrl, "ControlTypeName", "")
        return str(value() if callable(value) else value or "")
    except Exception:
        return ""


def _name(ctrl: Any) -> str:
    try:
        value = getattr(ctrl, "Name", "")
        return str(value() if callable(value) else value or "")
    except Exception:
        return ""


def _automation_id(ctrl: Any) -> str:
    try:
        value = getattr(ctrl, "AutomationId", "")
        return str(value() if callable(value) else value or "")
    except Exception:
        return ""


def _walk(
    root: Any, max_depth: int = 16, max_nodes: int = 1400
) -> Iterator[tuple[Any, int]]:
    """深度优先枚举控件；有些列表节点的子项藏在包装 Group 下。"""
    stack: list[tuple[Any, int]] = [(root, 0)]
    visited = 0
    while stack and visited < max_nodes:
        ctrl, depth = stack.pop()
        visited += 1
        yield ctrl, depth
        if depth >= max_depth:
            continue
        try:
            children = list(ctrl.GetChildren())
        except Exception:
            continue
        for child in reversed(children):
            stack.append((child, depth + 1))


def _descendant_by_aid(root: Any, aids: Iterable[str]) -> Any | None:
    wanted = set(aids)
    for ctrl, _depth in _walk(root, max_depth=8, max_nodes=100):
        if _automation_id(ctrl) in wanted:
            return ctrl
    return None


def _is_selected(ctrl: Any) -> bool:
    try:
        return bool(ctrl.GetSelectionItemPattern().IsSelected)
    except Exception:
        return False


def _is_connected_text(text: str) -> bool:
    raw = _clean(text)
    low = raw.casefold()
    if any(token in low for token in ("未连接", "not connected", "disconnected", "正在连接")):
        return False
    return any(token in low for token in ("已连接", "已配对", "connected"))


def _parse_dated_timestamp(text: str, now: float) -> float | None:
    norm = _clean(text)
    candidates: list[tuple[int, int, int, int, int]] = []
    patterns = (
        (_CN_FULL_RE, (0, 1, 2)),
        (_CN_MONTH_FIRST_RE, (2, 0, 1)),
        (_ISO_RE, (0, 1, 2)),
    )
    for pattern, order in patterns:
        match = pattern.search(norm)
        if match:
            year, month, day = (int(match.group(i + 1)) for i in order)
            candidates.append((year, month, day, int(match.group(4)), int(match.group(5))))
            break
    if not candidates:
        match = _NUMERIC_RE.search(norm)
        if match:
            first, second = int(match.group(1)), int(match.group(2))
            year = int(match.group(3))
            # 手机连接中文环境按日/月/年显示；明确的月/日仍交给 datetime 校验。
            day, month = (first, second) if first > 12 else (first, second)
            candidates.append((year, month, day, int(match.group(4)), int(match.group(5))))
    for year, month, day, hour, minute in candidates:
        if not 2000 <= year <= 2100:
            continue
        try:
            return datetime(year, month, day, hour, minute).timestamp()
        except ValueError:
            continue
    return None


def _parse_clock_timestamp(text: str, now: float) -> float | None:
    norm = _clean(text)
    match = _CLOCK_RE.fullmatch(norm)
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        return None
    current = datetime.fromtimestamp(now)
    try:
        candidate = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
    except ValueError:
        return None
    if candidate.timestamp() > now + 120:
        candidate -= timedelta(days=1)
    return candidate.timestamp()


def parse_message_timestamp(item_name: str, body: str, now: float) -> float | None:
    """从消息项的完整无障碍名尾部解析日期时间；定位不到正文则不猜。"""
    norm_name, norm_body = _clean(item_name), _clean(body)
    if not norm_name or not norm_body:
        return None
    for candidate in (norm_body, _clean(body).strip("。.")):
        if not candidate:
            continue
        idx = norm_name.rfind(candidate)
        if idx >= 0:
            return _parse_dated_timestamp(norm_name[idx + len(candidate) :], now)
    return None


def _sender_text(descendants: list[tuple[Any, int]]) -> str:
    for ctrl, _depth in descendants:
        if _control_type(ctrl) != "TextControl":
            continue
        aid = _automation_id(ctrl)
        if aid in ("MessageBody", "InitialsTextBlock"):
            continue
        raw = _name(ctrl)
        norm = _clean(raw)
        if not norm or _PRIVATE_ONLY_RE.fullmatch(norm):
            continue
        if aid == "ConversationTimeStamp" or _CLOCK_RE.fullmatch(norm):
            continue
        return norm
    return ""


def _looks_outgoing(sender: str, item_name: str) -> bool:
    sender_low = _clean(sender).casefold()
    if sender_low in {"你", "您", "我", "you", "me", "自己"}:
        return True
    prefix = _clean(item_name).split("发送的消息", 1)[0].strip().casefold()
    return prefix in {"你", "您", "我", "you", "me", "自己"}


def _snapshot_from_window(root: Any, now: float, max_codes: int) -> CodeSnapshot:
    nodes = list(_walk(root))
    connect_text = ""
    for ctrl, _depth in nodes:
        aid = _automation_id(ctrl)
        if aid == "ConnectivityStatusTextBlock":
            connect_text = _name(ctrl) or connect_text
        elif aid == "ConnectivityCardOpenButton" and not connect_text:
            connect_text = _name(ctrl)
    if connect_text and not _is_connected_text(connect_text):
        return CodeSnapshot("not_connected", message="手机连接尚未连接", checked_at=now)

    conv_list = next(
        (
            ctrl
            for ctrl, _depth in nodes
            if _automation_id(ctrl) == "CVSListView" and _control_type(ctrl) == "ListControl"
        ),
        None,
    )
    if conv_list is None:
        return CodeSnapshot("unavailable", message="未找到手机会话列表", checked_at=now)

    messages: list[SmsMessage] = []
    conversation_items = [
        ctrl for ctrl, _depth in _walk(conv_list) if _control_type(ctrl) == "ListItemControl"
    ]
    for item in conversation_items:
        preview_ctrl = _descendant_by_aid(item, ("PreviewTextRead", "PreviewTextUnread"))
        stamp_ctrl = _descendant_by_aid(item, ("ConversationTimeStamp",))
        if preview_ctrl is None:
            continue
        body = _name(preview_ctrl)
        sent_at = _parse_clock_timestamp(_name(stamp_ctrl), now) if stamp_ctrl is not None else None
        if body and sent_at is not None:
            messages.append(SmsMessage(body=body, sent_at=sent_at, incoming=True))

    for ctrl, _depth in nodes:
        if _control_type(ctrl) != "ListItemControl":
            continue
        descendants = list(_walk(ctrl, max_depth=8, max_nodes=100))
        body_ctrl = next(
            (node for node, _d in descendants if _automation_id(node) == "MessageBody"), None
        )
        if body_ctrl is None:
            continue
        body = _name(body_ctrl)
        item_name = _name(ctrl)
        sender = _sender_text(descendants)
        if not body or _looks_outgoing(sender, item_name):
            continue
        sent_at = parse_message_timestamp(item_name, body, now)
        if sent_at is not None:
            messages.append(SmsMessage(body=body, sent_at=sent_at, incoming=True))

    codes = active_codes_from_messages(messages, now=now, max_codes=max_codes)
    return CodeSnapshot(
        "ok" if codes else "empty",
        codes=codes,
        message="已读取" if codes else "暂无有效验证码",
        checked_at=now,
    )


class PhoneLinkCodeReader:
    """只在显式调用 read() 时触碰手机连接窗口；无后台线程/持久状态。"""

    def __init__(
        self,
        max_codes: int = MAX_ACTIVE_CODES,
        window_names: tuple[str, ...] = WINDOW_NAMES,
    ):
        self.max_codes = max(1, min(MAX_ACTIVE_CODES, int(max_codes)))
        self.window_names = tuple(window_names)

    def read(self, now: float | None = None) -> CodeSnapshot:
        checked = time.time() if now is None else float(now)
        try:
            import uiautomation as auto
        except Exception:
            return CodeSnapshot("unavailable", message="未安装手机连接读取组件", checked_at=checked)
        try:
            with auto.UIAutomationInitializerInThread():
                win = None
                for name in self.window_names:
                    candidate = auto.WindowControl(searchDepth=1, Name=name)
                    if candidate.Exists(0.35, 0.08):
                        win = candidate
                        break
                if win is None:
                    return CodeSnapshot("not_running", message="手机连接未打开", checked_at=checked)
                return _snapshot_from_window(win, checked, self.max_codes)
        except Exception:
            # 不把异常文本（可能包含界面数据）带给日志或历史；只返回状态。
            return CodeSnapshot("error", message="读取手机连接失败", checked_at=checked)
