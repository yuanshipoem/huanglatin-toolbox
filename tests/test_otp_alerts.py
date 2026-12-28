from __future__ import annotations

import time

from core.hotkeys import parse_hotkey
from core.otp_alerts import (
    ALLOWED,
    DENIED,
    NotificationRecord,
    OtpNotificationMonitor,
    otp_codes_from_notifications,
)
from core.verification_codes import CodeSnapshot, VerificationCode
from ui.otp_runtime import OtpRuntime


def _notice(identifier: int, text: str, created: float, app: str = "手机连接") -> NotificationRecord:
    app_id = "Microsoft.YourPhone_8wekyb3d8bbwe" if app == "手机连接" else "Other.App"
    return NotificationRecord(identifier, app_id, app, created, (text,))


def test_notifications_only_accept_phone_link_and_active_codes():
    records = (
        _notice(1, "【测试银行】验证码 123456，5分钟内有效", 1000.0),
        _notice(2, "【测试银行】验证码 654321，5分钟内有效", 1001.0, app="其他应用"),
    )
    codes = otp_codes_from_notifications(records, now=1010.0)
    assert [(c.service, c.code) for c in codes] == [("测试银行", "123456")]
    assert otp_codes_from_notifications(records, now=1400.0) == ()


def test_monitor_baseline_dedup_and_expiry():
    state = {"status": ALLOWED, "records": (_notice(1, "【测试】验证码 111111，5分钟内有效", 1000.0),)}
    clock = [1010.0]
    monitor = OtpNotificationMonitor(fetcher=lambda: (state["status"], state["records"]), clock=lambda: clock[0])
    assert monitor.poll().new_codes == ()  # 启动时已有验证码只建基线，不补提醒
    state["records"] = (
        _notice(2, "【测试】验证码 222222，5分钟内有效", 1020.0),
        *state["records"],
    )
    update = monitor.poll()
    assert [c.code for c in update.new_codes] == ["222222"]
    # 同一条通知刷新或重复通知，不会重复提醒
    assert monitor.poll().new_codes == ()
    state["records"] = (_notice(3, "【测试】验证码 222222，5分钟内有效", 1021.0),)
    assert monitor.poll().new_codes == ()
    clock[0] = 1500.0
    assert monitor.poll().active_codes == ()
    state["records"] = (_notice(4, "【测试】验证码 222222，5分钟内有效", 1520.0),)
    assert [c.code for c in monitor.poll().new_codes] == ["222222"]


def test_monitor_uses_sms_reader_when_notification_access_denied():
    class Reader:
        def __init__(self):
            self.snapshots = []

        def read(self, now=None):
            return self.snapshots[-1]

    reader = Reader()
    clock = [1000.0]
    a = VerificationCode("333333", "测试", 990.0, 1300.0)
    b = VerificationCode("444444", "测试", 1010.0, 1320.0)
    reader.snapshots.append(CodeSnapshot("ok", (a,), "已有", 1000.0))
    monitor = OtpNotificationMonitor(
        fetcher=lambda: (DENIED, ()), fallback_reader=reader, clock=lambda: clock[0]
    )
    assert monitor.poll().new_codes == ()
    clock[0] = 1011.0
    reader.snapshots.append(CodeSnapshot("ok", (b, a), "有新", 1011.0))
    update = monitor.poll()
    assert update.status == "fallback:ok"
    assert [c.code for c in update.new_codes] == ["444444"]
    assert monitor.peek_active() == (b, a)


def test_hotkey_parser_supports_letters_digits_and_fkeys():
    assert parse_hotkey("ctrl+alt+c") == (0x0002 | 0x0001, ord("C"))
    assert parse_hotkey("ctrl+shift+7") == (0x0002 | 0x0004, ord("7"))
    assert parse_hotkey("win+f12") == (0x0008, 0x7B)
    assert parse_hotkey("alt+`") == (0x0001, 0xC0)
    assert parse_hotkey("c") == (0x0001, ord("C"))  # 无修饰键不会变成危险单键


def test_runtime_polls_in_background_and_stops(qapp):
    code = VerificationCode("555555", "测试", 1000.0, time.time() + 100.0)
    seen = []

    class FakeMonitor:
        def __init__(self):
            self.calls = 0

        def poll(self):
            from core.otp_alerts import OtpMonitorUpdate

            self.calls += 1
            return OtpMonitorUpdate("ok", (code,) if self.calls == 1 else (), (code,), time.time())

        def peek_active(self, now=None):
            return (code,)

        def reset(self):
            pass

    runtime = OtpRuntime(monitor_factory=FakeMonitor, interval=0.2)
    runtime.newCodes.connect(seen.append)
    runtime.start()
    deadline = time.monotonic() + 2.0
    while not seen and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    runtime.stop()
    assert len(seen) == 1 and seen[0][0].code == "555555"
    assert runtime.request_hotkey_read() is False  # 停止后不再启动读取


def test_runtime_default_interval_avoids_constant_winrt_enumeration(qapp):
    runtime = OtpRuntime(monitor_factory=lambda: None)
    assert runtime._interval == 4.0
