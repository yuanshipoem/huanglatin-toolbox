"""Windows 手机连接验证码提醒的纯逻辑：只读系统通知，不落盘、不打印正文。

WinRT 通知仅用于发现新验证码；通知内容留在内存中，界面只显示服务名与操作提示。
"""

from __future__ import annotations

import ctypes
import sys
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable

from core.verification_codes import (
    MAX_ACTIVE_CODES,
    active_codes_from_messages,
    extract_verification_code,
)

WTS_CURRENT_SERVER_HANDLE = None
WTS_CURRENT_SESSION = 0xFFFFFFFF
WTSSESSIONINFOEX = 25
WTS_SESSIONSTATE_LOCK = 0
WTS_SESSIONSTATE_UNLOCK = 1

ALLOWED = "allowed"
DENIED = "denied"
UNSPECIFIED = "unspecified"
UNAVAILABLE = "unavailable"
UNKNOWN = "unknown"

_PHONE_HINTS = (
    "yourphone",
    "your phone",
    "phoneexperience",
    "phone link",
    "phone_link",
    "crossdevice",
    "mobile devices",
    "手机连接",
    "连接至 Windows",
)
_STATUS_NAMES = {0: UNSPECIFIED, 1: ALLOWED, 2: DENIED}


@dataclass(frozen=True)
class NotificationRecord:
    """一条系统通知的内存投影；正文不进入 repr。"""

    id: int
    app_id: str
    app_name: str
    created_at: float | None
    texts: tuple[str, ...] = field(default_factory=tuple, repr=False)


@dataclass(frozen=True)
class OtpMonitorUpdate:
    status: str
    new_codes: tuple = ()
    active_codes: tuple = ()
    checked_at: float = 0.0


def is_phone_link_notification(record: NotificationRecord) -> bool:
    identity = f"{record.app_id} {record.app_name}".casefold()
    return any(hint in identity for hint in _PHONE_HINTS)


def otp_codes_from_notifications(
    records: Iterable[NotificationRecord], now: float | None = None
) -> tuple:
    """从手机连接通知里取仍在有效期内的验证码，按到达时间从新到旧。"""
    checked = time.time() if now is None else float(now)
    seen: dict[tuple[str, str], object] = {}
    for record in records:
        if not is_phone_link_notification(record) or record.created_at is None:
            continue
        text = "\n".join(t for t in record.texts if t)[:4096]
        item = extract_verification_code(text, record.created_at, now=checked)
        if item is None:
            continue
        key = (item.service.casefold(), item.code)
        old = seen.get(key)
        if old is None or item.expires_at >= old.expires_at:
            seen[key] = item
    ordered = sorted(seen.values(), key=lambda it: (it.sent_at, it.expires_at), reverse=True)
    return tuple(ordered[:MAX_ACTIVE_CODES])


def notification_records_from_winrt(items) -> tuple[NotificationRecord, ...]:
    """把 WinRT UserNotification 对象转成不携带 COM 引用的记录。"""
    result = []
    for item in items:
        try:
            app = item.app_info
            app_id = str(getattr(app, "app_user_model_id", "") or "")
            display = getattr(app, "display_info", None)
            app_name = str(getattr(display, "display_name", "") or "") if display else ""
            created = item.creation_time
            created_at = created.timestamp() if hasattr(created, "timestamp") else None
            texts = []
            visual = item.notification.visual
            for binding in visual.bindings if visual is not None else ():
                getter = getattr(binding, "get_text_elements", None)
                elements = getter() if callable(getter) else getter
                if elements is None:
                    continue
                for element in elements:
                    text = str(getattr(element, "text", "") or "").strip()
                    if text and text not in texts:
                        texts.append(text)
            result.append(
                NotificationRecord(
                    int(item.id), app_id, app_name, created_at, tuple(texts)
                )
            )
        except Exception:
            continue
    return tuple(result)


def fetch_windows_notifications() -> tuple[str, tuple[NotificationRecord, ...]]:
    """读取手机连接等应用的系统通知。失败不抛异常，也不记录通知正文。"""
    if sys.platform != "win32":
        return UNAVAILABLE, ()
    try:
        import asyncio

        from winrt.windows.ui.notifications.management import UserNotificationListener
    except Exception:
        return UNAVAILABLE, ()
    try:
        listener = UserNotificationListener.current
        status = _STATUS_NAMES.get(int(listener.get_access_status()), UNKNOWN)
        if status != ALLOWED:
            return status, ()
        async def _collect():
            operation = listener.get_notifications_async(0)
            return [item for item in await operation]

        items = asyncio.run(_collect())
        return ALLOWED, notification_records_from_winrt(items)
    except Exception:
        return UNAVAILABLE, ()


def request_windows_notification_access() -> bool:
    """当通知访问尚未决定时请求一次授权；已有决定时不会重复打扰。"""
    if sys.platform != "win32":
        return False
    try:
        import asyncio

        from winrt.windows.ui.notifications.management import UserNotificationListener

        listener = UserNotificationListener.current
        if int(listener.get_access_status()) != 0:
            return False
        async def _request():
            return await listener.request_access_async()

        asyncio.run(_request())
        return int(listener.get_access_status()) == 1
    except Exception:
        return False


def is_windows_session_locked() -> bool:
    """用 WTSSessionInfoEx 的 SessionFlags 判断本机会话是否锁屏；失败时不误报。"""
    if sys.platform != "win32":
        return False
    try:
        wts = ctypes.windll.wtsapi32
        ole = ctypes.windll.ole32
        buf = ctypes.c_void_p()
        length = ctypes.c_uint32()
        ok = wts.WTSQuerySessionInformationW(
            WTS_CURRENT_SERVER_HANDLE,
            WTS_CURRENT_SESSION,
            WTSSESSIONINFOEX,
            ctypes.byref(buf),
            ctypes.byref(length),
        )
        if not ok or not buf.value or length.value < 12:
            return False
        try:
            # WTSINFOEXW: SessionId (+0), SessionState (+4), SessionFlags (+8), Level (+12)
            flags = ctypes.c_int32.from_address(buf.value + 8).value
            return flags == WTS_SESSIONSTATE_LOCK
        finally:
            wts.WTSFreeMemory(buf)
    except Exception:
        return False


class OtpNotificationMonitor:
    """把系统通知（或兼容的短信读取快照）变成“新出现且仍有效”的提醒事件。"""

    def __init__(
        self,
        fetcher: Callable[[], tuple[str, tuple[NotificationRecord, ...]]] = fetch_windows_notifications,
        fallback_reader=None,
        clock: Callable[[], float] = time.time,
        fallback_enabled: bool = True,
    ) -> None:
        self.fetcher = fetcher
        self.fallback_reader = fallback_reader
        self.clock = clock
        self.fallback_enabled = fallback_enabled
        self._initialized = False
        self._seen_ids: set[int] = set()
        self._seen_code_keys: set[tuple[str, str]] = set()
        self._active: tuple = ()
        self._status = UNKNOWN

    def _remember_active(self, active: tuple) -> tuple:
        keys = {(c.service.casefold(), c.code) for c in active}
        old = set(self._seen_code_keys)
        new = tuple(
            c for c in active if (c.service.casefold(), c.code) not in old
        ) if self._initialized else ()
        # 同一验证码在有效期内只提醒一次；过期后才允许同码再次提醒。
        self._seen_code_keys = keys
        self._active = active
        self._initialized = True
        return new

    def poll(self) -> OtpMonitorUpdate:
        now = float(self.clock())
        status, records = self.fetcher()
        if status == ALLOWED:
            self._seen_ids = {r.id for r in records}
            active = otp_codes_from_notifications(records, now)
            new = self._remember_active(active)
            self._status = status
            return OtpMonitorUpdate(status, new, active, now)

        if self.fallback_enabled and self.fallback_reader is not None:
            try:
                snapshot = self.fallback_reader.read(now)
                active = tuple(
                    c for c in snapshot.codes
                    if c.sent_at <= now + 120 and c.expires_at > now
                )
                new = self._remember_active(active)
                self._status = "fallback:" + snapshot.status
                return OtpMonitorUpdate(self._status, new, active, now)
            except Exception:
                pass
        self._status = status
        return OtpMonitorUpdate(status, (), self.peek_active(now), now)

    def peek_active(self, now: float | None = None) -> tuple:
        checked = float(self.clock() if now is None else now)
        return tuple(c for c in self._active if c.expires_at > checked)

    def reset(self) -> None:
        self._initialized = False
        self._seen_ids.clear()
        self._seen_code_keys.clear()
        self._active = ()
        self._status = UNKNOWN
