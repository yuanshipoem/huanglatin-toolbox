"""验证码助手的后台轮询与全局快捷键读取（不落盘，不打印验证码）。"""

from __future__ import annotations

import threading
import time
from typing import Callable

from PySide6.QtCore import QObject, Signal

from core.otp_alerts import (
    ALLOWED,
    UNSPECIFIED,
    OtpNotificationMonitor,
    request_windows_notification_access,
)


def _default_monitor_factory(reader_factory):
    reader = None
    if reader_factory is not None:
        try:
            reader = reader_factory()
        except Exception:
            reader = None
    return OtpNotificationMonitor(fallback_reader=reader)


def _default_reader_factory():
    from core.phone_link import PhoneLinkCodeReader

    return PhoneLinkCodeReader()


class OtpRuntime(QObject):
    newCodes = Signal(object)      # tuple[VerificationCode, ...]
    statusChanged = Signal(str)
    hotkeyReady = Signal(object)   # CodeSnapshot | None

    def __init__(
        self,
        monitor_factory: Callable[[], OtpNotificationMonitor] | None = None,
        reader_factory: Callable[[], object] | None = None,
        requester: Callable[[], bool] = request_windows_notification_access,
        # WinRT 枚举一次系统通知通常要 0.35～0.6 秒；高频轮询会在后台
        # 周期性抢 GIL/COM 时间。验证码有效数分钟，4 秒一次仍足够及时。
        interval: float = 4.0,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._reader_factory = reader_factory or _default_reader_factory
        self._monitor_factory = monitor_factory or (
            lambda: _default_monitor_factory(self._reader_factory)
        )
        self._requester = requester
        self._interval = max(0.2, float(interval))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._hotkey_busy = threading.Event()
        self._monitor: OtpNotificationMonitor | None = None
        self._status = ""

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._monitor = self._monitor_factory()
        self._thread = threading.Thread(target=self._run, name="otp-alerts", daemon=True)
        self._thread.start()

    def _emit_status(self, status: str) -> None:
        if status != self._status:
            self._status = status
            self.statusChanged.emit(status)

    def _run(self) -> None:
        monitor = self._monitor
        if monitor is None:
            return
        asked = False
        while not self._stop.is_set():
            try:
                update = monitor.poll()
                if update.status == UNSPECIFIED and not asked:
                    asked = True
                    self._requester()
                    continue
                if update.status == ALLOWED:
                    asked = False
                self._emit_status(update.status)
                if update.new_codes:
                    self.newCodes.emit(update.new_codes)
            except Exception:
                self._emit_status("unavailable")
            self._stop.wait(self._interval)

    def peek_active(self) -> tuple:
        if self._monitor is None:
            return ()
        try:
            return self._monitor.peek_active(time.time())
        except Exception:
            return ()

    def request_hotkey_read(self) -> bool:
        """从任意调用方安排一次后台只读读取；同一时刻只允许一次。"""
        if self._stop.is_set() or self._hotkey_busy.is_set():
            return False
        self._hotkey_busy.set()
        threading.Thread(target=self._read_hotkey, name="otp-hotkey", daemon=True).start()
        return True

    def _read_hotkey(self) -> None:
        snapshot = None
        try:
            snapshot = self._reader_factory().read(time.time())
        except Exception:
            snapshot = None
        finally:
            self._hotkey_busy.clear()
        try:
            self.hotkeyReady.emit(snapshot)
        except RuntimeError:
            pass

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=max(2.5, self._interval + 1.0))
        self._thread = None
        if self._monitor is not None:
            try:
                self._monitor.reset()
            except Exception:
                pass
        self._monitor = None
        self._status = ""
