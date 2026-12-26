from __future__ import annotations

import sys
from contextlib import contextmanager
from datetime import datetime
from types import SimpleNamespace

from core.phone_link import (
    PhoneLinkCodeReader,
    _parse_clock_timestamp,
    _parse_dated_timestamp,
    _snapshot_from_window,
)


class FakeControl:
    def __init__(
        self,
        name: str = "",
        control_type: str = "",
        automation_id: str = "",
        children: tuple["FakeControl", ...] = (),
    ):
        self.Name = name
        self.ControlTypeName = control_type
        self.AutomationId = automation_id
        self._children = list(children)

    def GetChildren(self):
        return list(self._children)


def _text(name: str, aid: str = "") -> FakeControl:
    return FakeControl(name, "TextControl", aid)


def _message_item(
    body: str,
    timestamp: str,
    sender: str = "招商银行",
    *,
    outgoing: bool = False,
) -> FakeControl:
    who = sender if not outgoing else "你"
    return FakeControl(
        f"{who} 发送的消息 {body}。{timestamp}",
        "ListItemControl",
        "",
        (
            _text(who),
            _text(body, "MessageBody"),
            _text(timestamp, "ConversationTimeStamp"),
        ),
    )


def _root(
    *,
    connected: str = "已连接",
    conversations: tuple[FakeControl, ...] = (),
    messages: tuple[FakeControl, ...] = (),
    include_list: bool = True,
) -> FakeControl:
    children: list[FakeControl] = [_text(connected, "ConnectivityStatusTextBlock")]
    if include_list:
        children.append(FakeControl("会话", "ListControl", "CVSListView", conversations))
    children.extend(messages)
    return FakeControl("手机连接", "WindowControl", "", tuple(children))


def test_timestamp_variants_and_invalid_dates():
    now = datetime(2026, 12, 26, 11, 33).timestamp()
    assert _parse_dated_timestamp("12月 26, 2026 10:52", now) == datetime(2026, 12, 26, 10, 52).timestamp()
    assert _parse_dated_timestamp("2026年12月26日 10:36", now) == datetime(2026, 12, 26, 10, 36).timestamp()
    assert _parse_dated_timestamp("26/12/2026 10:36", now) == datetime(2026, 12, 26, 10, 36).timestamp()
    assert _parse_dated_timestamp("2026-12-26 10:36", now) == datetime(2026, 12, 26, 10, 36).timestamp()
    assert _parse_dated_timestamp("12月 32, 2026 10:52", now) is None
    assert _parse_dated_timestamp("没有时间", now) is None
    assert _parse_clock_timestamp("10:52", datetime(2026, 12, 26, 10, 53).timestamp()) == datetime(2026, 12, 26, 10, 52).timestamp()
    assert _parse_clock_timestamp("25:00", now) is None


def test_snapshot_accepts_fresh_incoming_and_rejects_expired_outgoing():
    now = datetime(2026, 12, 26, 10, 37).timestamp()
    body = "【测试银行】您的验证码是 123456，5分钟内有效。"
    fresh = _message_item(body, "12月 26, 2026 10:36 。26/12/2026 10:36。")
    outgoing = _message_item(body, "12月 26, 2026 10:36", outgoing=True)
    old = _message_item("【测试银行】验证码 654321，5分钟内有效。", "12月 26, 2026 10:20")
    snapshot = _snapshot_from_window(_root(messages=(outgoing, old, fresh)), now, max_codes=3)
    assert snapshot.status == "ok"
    assert [item.code for item in snapshot.codes] == ["123456"]
    assert snapshot.codes[0].sent_at == datetime(2026, 12, 26, 10, 36).timestamp()


def test_preview_fallback_same_minute_and_empty_states():
    now = datetime(2026, 12, 26, 10, 53).timestamp()
    preview = FakeControl(
        "会话预览",
        "ListItemControl",
        "",
        (
            _text("【测试银行】验证码 654321，5分钟内有效。", "PreviewTextUnread"),
            _text("10:52", "ConversationTimeStamp"),
        ),
    )
    snapshot = _snapshot_from_window(_root(conversations=(preview,)), now, max_codes=3)
    assert snapshot.status == "ok"
    assert [item.code for item in snapshot.codes] == ["654321"]

    assert _snapshot_from_window(_root(include_list=False), now, max_codes=3).status == "unavailable"
    disconnected = _root(connected="未连接", messages=(_message_item("验证码 123456，5分钟内有效。", "10:52"),))
    assert _snapshot_from_window(disconnected, now, max_codes=3).status == "not_connected"
    assert _snapshot_from_window(_root(), now, max_codes=3).status == "empty"


def test_reader_handles_missing_window_missing_dependency_and_errors(monkeypatch):
    @contextmanager
    def manager():
        yield

    class Candidate:
        def Exists(self, _depth, _timeout):
            return False

    monkeypatch.setitem(
        sys.modules,
        "uiautomation",
        SimpleNamespace(UIAutomationInitializerInThread=manager, WindowControl=lambda **_kw: Candidate()),
    )
    missing = PhoneLinkCodeReader().read(now=100.0)
    assert missing.status == "not_running"
    assert missing.checked_at == 100.0

    class BrokenWindow:
        def Exists(self, _depth, _timeout):
            return True

    @contextmanager
    def failing():
        raise RuntimeError("内部界面信息")
        yield  # pragma: no cover

    monkeypatch.setitem(
        sys.modules,
        "uiautomation",
        SimpleNamespace(UIAutomationInitializerInThread=failing, WindowControl=lambda **_kw: BrokenWindow()),
    )
    failed = PhoneLinkCodeReader().read(now=200.0)
    assert failed.status == "error"
    assert "内部界面信息" not in failed.message

    monkeypatch.setitem(sys.modules, "uiautomation", None)
    missing_dependency = PhoneLinkCodeReader().read(now=300.0)
    assert missing_dependency.status == "unavailable"


def test_reader_uses_fake_window_snapshot(monkeypatch):
    @contextmanager
    def manager():
        yield

    now = datetime(2026, 12, 26, 10, 37).timestamp()
    root = _root(messages=(_message_item("验证码 135790，5分钟内有效。", "12月 26, 2026 10:36"),))

    class Candidate:
        def Exists(self, _depth, _timeout):
            return True

        def GetChildren(self):
            return root.GetChildren()

    monkeypatch.setitem(
        sys.modules,
        "uiautomation",
        SimpleNamespace(UIAutomationInitializerInThread=manager, WindowControl=lambda **_kw: Candidate()),
    )
    snapshot = PhoneLinkCodeReader(max_codes=1).read(now=now)
    assert snapshot.status == "ok"
    assert [item.code for item in snapshot.codes] == ["135790"]
