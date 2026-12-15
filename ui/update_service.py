"""Qt 异步更新检查服务：主窗口启动检查与关于面板手动检查共用。"""

from __future__ import annotations

import json
from typing import Optional

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from core.models import APP_VERSION
from core.update import (
    MAX_MANIFEST_BYTES,
    UpdateInfo,
    parse_manifest,
    resolve_update_url,
)

CHECK_TIMEOUT_MS = 8000


class UpdateService(QObject):
    """一次只跑一个检查请求，结果通过 checked(UpdateInfo) 异步回传。"""

    checked = Signal(object)

    def __init__(self, parent: Optional[QObject] = None, url: Optional[str] = None, current_version: str = APP_VERSION):
        super().__init__(parent)
        self._url = url
        self._current_version = str(current_version)
        self._manager = QNetworkAccessManager(self)
        self._reply: Optional[QNetworkReply] = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(CHECK_TIMEOUT_MS)
        self._timer.timeout.connect(self._on_timeout)
        self.info: Optional[UpdateInfo] = None

    @property
    def busy(self) -> bool:
        return self._reply is not None

    def check(self) -> None:
        if self._reply is not None:
            return
        target = resolve_update_url(self._url)
        if not target:
            self._finish(UpdateInfo(status="no-source", current=self._current_version, message="尚未配置更新源"))
            return
        if not target.lower().startswith("https://"):
            self._finish(
                UpdateInfo(status="error", current=self._current_version, message="检查更新失败：更新源必须使用 HTTPS")
            )
            return

        request = QNetworkRequest(QUrl(target))
        request.setAttribute(
            QNetworkRequest.Attribute.RedirectPolicyAttribute,
            QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy,
        )
        request.setRawHeader(b"User-Agent", f"HuangLatinToolbox/{self._current_version}".encode("utf-8"))
        request.setRawHeader(b"Accept", b"application/json")
        self._reply = self._manager.get(request)
        self._reply.finished.connect(self._on_finished)
        self._timer.start()

    def _finish(self, info: UpdateInfo) -> None:
        self._timer.stop()
        reply = self._reply
        self._reply = None
        if reply is not None:
            reply.deleteLater()
        self.info = info
        self.checked.emit(info)

    def _on_timeout(self) -> None:
        reply = self._reply
        if reply is None:
            return
        # 先把当前请求摘掉再 abort，避免 abort 同步触发 finished 导致重复上报。
        self._reply = None
        self._timer.stop()
        reply.abort()
        reply.deleteLater()
        info = UpdateInfo(
            status="error", current=self._current_version, message="检查更新超时，请稍后再试"
        )
        self.info = info
        self.checked.emit(info)

    def _on_finished(self) -> None:
        reply = self._reply
        if reply is None:
            return
        if reply.error() != QNetworkReply.NetworkError.NoError:
            self._finish(
                UpdateInfo(
                    status="error",
                    current=self._current_version,
                    message=f"检查更新失败：{reply.errorString()}",
                )
            )
            return
        raw = bytes(reply.readAll())
        if len(raw) > MAX_MANIFEST_BYTES:
            self._finish(
                UpdateInfo(status="error", current=self._current_version, message="检查更新失败：更新清单过大")
            )
            return
        try:
            payload = json.loads(raw.decode("utf-8"))
            info = parse_manifest(payload, self._current_version)
        except Exception as exc:  # noqa: BLE001 - 失败交给界面显示
            info = UpdateInfo(
                status="error",
                current=self._current_version,
                message=f"检查更新失败：{exc}",
            )
        self._finish(info)
