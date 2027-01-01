"""应用内自更新管理器（后台检查 / 下载 / 退出安装）。

只使用标准库下载与安装核心；通过 Qt 信号把状态送到主线程。网络、哈希和
进程等待都在后台线程，主界面不卡顿，也不需要安装器或管理员权限。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import threading
import time
import urllib.request
from dataclasses import asdict
from pathlib import Path
from typing import Any, Mapping, Optional

from PySide6.QtCore import QObject, Signal

from core import self_update
from core.self_update import UpdateInstallError
from core.update import (
    MAX_MANIFEST_BYTES,
    MAX_UPDATE_BYTES,
    SELF_UPDATE_API_URL,
    SELF_UPDATE_MANIFEST_URL,
    ENV_UPDATE_URL,
    UpdateInfo,
    extract_embedded_signed_manifest,
    is_newer,
    parse_manifest,
    update_signing,
)

AUTO_CHECK_SECONDS = 24 * 60 * 60
MANIFEST_FETCH_ATTEMPTS = 3
MANIFEST_RETRY_DELAYS = (0.6, 1.5)
MANIFEST_TIMEOUT_SECONDS = 10
MAX_API_RELEASE_BYTES = 512 * 1024
DOWNLOAD_ATTEMPTS = 4
DOWNLOAD_RETRY_DELAYS = (0.6, 1.5, 3.0)
_INSTALL_RESULT_STATUSES = frozenset({"installed", "rolled_back", "failed", "rollback_failed"})
_FAILED_INSTALL_STATUSES = frozenset({"rolled_back", "failed", "rollback_failed"})
DEFAULT_PREFERENCES = {
    "auto_check": True,
    "auto_download": True,
    "auto_install_on_exit": True,
}
# 仅用于界面展示；实际重建版本由构建机写入 core.models.APP_VERSION。


def _safe_error(exc: BaseException, limit: int = 220) -> str:
    message = " ".join(str(exc or type(exc).__name__).split())
    return message[:limit]


class UpdateManager(QObject):
    """一个主窗口一个实例；默认完全静默，只有状态信号。"""

    stateChanged = Signal(object)

    def __init__(
        self,
        *,
        current_version: str,
        target_exe: Optional[Path] = None,
        root: Optional[Path] = None,
        frozen: Optional[bool] = None,
        manifest_url: str = "",
        api_url: str = "",
        parent_pid: Optional[int] = None,
    ) -> None:
        super().__init__()
        self.current_version = str(current_version)
        self.target_exe = Path(target_exe or sys.executable).resolve()
        self.root = (root or self_update.update_cache_root()).resolve()
        self.frozen = bool(getattr(sys, "frozen", False)) if frozen is None else bool(frozen)
        self.manifest_url = str(manifest_url or "").strip()
        self.api_url = str(api_url or "").strip()
        self.parent_pid = int(os.getpid() if parent_pid is None else parent_pid)
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._download_cancel = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._info: Optional[UpdateInfo] = None
        self._payload: Optional[dict[str, Any]] = None
        self._preferences = dict(DEFAULT_PREFERENCES)
        self._meta: dict[str, Any] = {}
        self._install_result: Optional[dict[str, Any]] = None
        self._state: dict[str, Any] = {
            "status": "idle",
            "message": "尚未检查更新",
            "info": None,
            "progress": 0.0,
            "downloaded": 0,
            "total": 0,
            "last_checked_at": 0.0,
            "install_result": None,
            "busy": False,
            "can_restart": False,
            "source": "",
        }
        self._load_local_state()

    # ---------- 状态、偏好与恢复 ----------

    @property
    def state(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    @property
    def preferences(self) -> dict[str, bool]:
        with self._lock:
            return dict(self._preferences)

    @property
    def last_install_result(self) -> Optional[dict[str, Any]]:
        with self._lock:
            return dict(self._install_result) if self._install_result else None

    def _meta_path(self) -> Path:
        return self.root / "settings.json"

    def _results_path(self) -> Path:
        return self.root / "results" / "latest.json"

    def _pending_path(self) -> Path:
        return self.root / "pending.json"

    def _load_local_state(self) -> None:
        self_update.ensure_cache_layout(self.root)
        stored = self_update.read_json(self._meta_path()) or {}
        prefs = stored.get("preferences")
        if isinstance(prefs, dict):
            for key in DEFAULT_PREFERENCES:
                if isinstance(prefs.get(key), bool):
                    self._preferences[key] = prefs[key]
        if isinstance(stored.get("meta"), dict):
            self._meta = dict(stored["meta"])
        self._acknowledge_install_result(stored)

        pending = self_update.read_json(self._pending_path())
        restored = False
        if pending:
            payload = pending.get("payload")
            try:
                if isinstance(payload, dict):
                    info = parse_manifest(payload, self.current_version)
                    staged = self_update.staged_path(info.download_sha256, self.root)
                    if (
                        info.can_self_update
                        and staged.is_file()
                        and staged.stat().st_size == info.download_size
                    ):
                        self_update.verify_staged_file(staged, info.download_sha256, info.download_size)
                        self._info = info
                        self._payload = payload
                        restored = True
                        self._state.update(
                            status="ready",
                            message=f"新版本 {info.latest} 已准备好，退出时自动安装",
                            info=info,
                            progress=1.0,
                            downloaded=info.download_size,
                            total=info.download_size,
                            can_restart=self.can_install,
                        )
            except (ValueError, OSError, UpdateInstallError):
                pass
        if pending and not restored:
            self._clear_pending(remove_file=True)
            try:
                self._pending_path().unlink(missing_ok=True)
            except OSError:
                pass

    def _acknowledge_install_result(self, stored: Mapping[str, Any]) -> None:
        result = self_update.read_json(self._results_path())
        if not result:
            return
        job_id = str(result.get("job_id") or "")
        if not job_id or stored.get("seen_result_job") == job_id:
            return
        status = str(result.get("status") or "")
        if status not in _INSTALL_RESULT_STATUSES:
            return
        self._install_result = dict(result)
        self._state["install_result"] = dict(result)
        self._state["last_checked_at"] = float(stored.get("last_checked_at") or 0.0)
        self._meta["seen_result_job"] = job_id
        self._save_meta()
        # 一个安装任务已经结束。无论成功、回滚还是失败，都不应该让下一版启动
        # 继续把旧暂存包当成待安装；失败类型也不再自动重试，避免退出循环。
        pending = self_update.read_json(self._pending_path())
        try:
            self._pending_path().unlink(missing_ok=True)
        except OSError:
            pass
        if status != "installed" and isinstance(pending, dict):
            try:
                payload = pending.get("payload")
                sha = str((payload or {}).get("download_sha256") or "") if isinstance(payload, dict) else ""
                if len(sha) == 64 and all(c in "0123456789abcdef" for c in sha.lower()):
                    staged = self_update.staged_path(sha, self.root)
                    staged.unlink(missing_ok=True)
                    staged.parent.rmdir()
            except (OSError, UpdateInstallError):
                pass
        if status == "rolled_back":
            self._state.update(
                status="error",
                message="新版本未通过启动自检，旧版本已自动恢复",
                info=None,
            )
        elif status in {"failed", "rollback_failed"}:
            self._state.update(status="error", message=str(result.get("message") or "上次安装失败"), info=None)
        elif status == "installed":
            self._state.update(status="idle", message="更新已安装", info=None)

    def _save_meta(self) -> None:
        try:
            self_update._write_json(
                self._meta_path(),
                {"preferences": self._preferences, "meta": self._meta},
            )
        except OSError:
            pass

    def set_preferences(self, values: Mapping[str, Any]) -> dict[str, bool]:
        with self._lock:
            for key in DEFAULT_PREFERENCES:
                if key in values and isinstance(values[key], bool):
                    self._preferences[key] = values[key]
            self._save_meta()
            start_download = (
                self._state["status"] == "available"
                and self._info is not None
                and self._info.can_self_update
                and self._preferences["auto_download"]
            )
        if start_download:
            self.download_now()
        return self.preferences

    def _save_pending(self) -> None:
        if self._payload is None:
            return
        try:
            self_update._write_json(self._pending_path(), {"payload": self._payload})
        except OSError:
            pass

    def _clear_pending(self, *, remove_file: bool = True) -> None:
        self._payload = None
        try:
            self._pending_path().unlink(missing_ok=True)
        except OSError:
            pass
        if remove_file and self._info is not None:
            path = self_update.staged_path(self._info.download_sha256, self.root)
            try:
                path.unlink(missing_ok=True)
                path.parent.rmdir()
            except OSError:
                pass

    @property
    def can_install(self) -> bool:
        with self._lock:
            return bool(
                self.frozen
                and self._state["status"] == "ready"
                and self._info is not None
                and self._info.can_self_update
                and self.target_exe.is_file()
            )

    def _publish(self, **changes: Any) -> None:
        with self._lock:
            self._state.update(changes)
            status = self._state["status"]
            self._state["busy"] = status in {"checking", "downloading", "installing"}
            self._state["can_restart"] = self.can_install
            snapshot = dict(self._state)
        self.stateChanged.emit(snapshot)

    # ---------- 自动检查与下载 ----------

    def should_auto_check(self, now: Optional[float] = None) -> bool:
        now = time.time() if now is None else now
        if not self._preferences["auto_check"]:
            return False
        # 上次安装失败/回滚是明确的提醒，不能刚启动就被定时检查覆盖；
        # 用户手动点「重新检查」或重启程序后才恢复自动检查。
        with self._lock:
            problem = self._state.get("install_result")
            if isinstance(problem, dict) and str(problem.get("status") or "") in _FAILED_INSTALL_STATUSES:
                return False
        status = self._state["status"]
        if status in {"checking", "downloading", "installing", "ready"}:
            return False
        last = float(self._meta.get("last_checked_at") or 0.0)
        return last <= 0 or now - last >= AUTO_CHECK_SECONDS

    def recover_on_boot(self) -> None:
        """主窗口启动后调用：报告上次安装/回滚结果，并按 24 小时间隔自动检查。"""
        result = self.last_install_result
        if result:
            result_id = str(result.get("job_id") or "")
            reported_id = str(getattr(self, "_reported_result_job", "") or "")
            if result_id and result_id == reported_id:
                result = None
        if result:
            self._reported_result_job = str(result.get("job_id") or "")
            status = result.get("status")
            if status == "rolled_back":
                self._publish(
                    status="error",
                    message="新版本未通过验证，已自动回滚到旧版本",
                    install_result=dict(result),
                )
            elif status == "rollback_failed":
                self._publish(status="error", message=str(result.get("message") or "更新失败"), install_result=dict(result))
            else:
                self._publish(status=self._state["status"], install_result=dict(result))
        elif self._state["status"] == "ready" and self._info is not None:
            # 构造期间恢复的 pending 对主窗口还不可见；这里补发一次，标题栏
            # 红点才会在启动后立即提示，而不是等第一次检查或打开面板。
            info = self._info
            self._publish(
                status="ready",
                message=f"已校验 v{info.latest}，退出时可安装",
                info=info,
                progress=1.0,
                downloaded=info.download_size,
                total=info.download_size,
            )
        if self.should_auto_check():
            self.start_check()

    def _resolve_manifest_url(self) -> str:
        return self.manifest_url or os.environ.get(ENV_UPDATE_URL, "").strip() or SELF_UPDATE_MANIFEST_URL

    def _resolve_api_url(self) -> str:
        """仅官方默认通道使用 API 回退；自定义/测试清单不访问真实 GitHub。"""
        if self.api_url:
            return self.api_url
        if not self.manifest_url and not os.environ.get(ENV_UPDATE_URL, "").strip():
            return SELF_UPDATE_API_URL
        return ""

    def _start_thread(self, target, name: str) -> bool:
        with self._lock:
            if (
                self._thread is not None
                and self._thread.is_alive()
                and self._thread is not threading.current_thread()
            ):
                return False
            self._stop.clear()
            self._thread = threading.Thread(target=self._guard_thread, args=(target, name), name=name, daemon=True)
            self._thread.start()
            return True

    def _guard_thread(self, target, name: str) -> None:
        try:
            target()
        except Exception as exc:  # noqa: BLE001 - 后台异常转换为可读状态
            self._publish(status="error", message=f"更新任务失败：{_safe_error(exc)}")

    def start_check(self, *, force: bool = False) -> bool:
        with self._lock:
            if self._state["status"] in {"checking", "downloading", "installing"}:
                return False
            if self._state["status"] == "ready":
                if force:
                    self._publish(status="ready", message="已下载并校验的新版本正等待安装", info=self._info)
                return False
            if not force and not self.should_auto_check():
                return False
            previous = self._state["status"]
            self._publish(
                status="checking",
                message="正在检查更新…",
                progress=0.0,
                downloaded=0,
                total=0,
                install_result=None,
            )
        started = self._start_thread(self._check_worker, "huanglatin-update-check")
        if not started:
            self._publish(status=previous, message="上一项更新任务还在收尾，请稍后重试", info=self._info)
        return started

    def _check_worker(self) -> None:
        url = self._resolve_manifest_url()
        if not url:
            self._publish(status="error", message="尚未配置更新清单地址")
            return
        self._fetch_and_parse(url)

    def _read_json_document(self, url: str, *, max_bytes: int, timeout: int) -> dict[str, Any]:
        if not url.lower().startswith("https://"):
            raise ValueError("更新清单地址必须使用 HTTPS")
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": f"HuangLatinToolbox/{self.current_version}",
                "Accept": "application/json, application/octet-stream",
                "Cache-Control": "no-cache",
            },
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", 200)
            if status != 200:
                raise ValueError(f"更新服务器返回 HTTP {status}")
            final_url = str(getattr(response, "geturl", lambda: url)())
            if not final_url.lower().startswith("https://"):
                raise ValueError("更新清单被重定向到非 HTTPS 地址")
            raw = response.read(max_bytes + 1)
        if len(raw) > max_bytes:
            raise ValueError("更新清单过大")
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("更新清单顶层必须是 JSON 对象")
        return payload

    def _read_json_resilient(self, url: str, *, max_bytes: int) -> dict[str, Any]:
        """给短暂的 DNS/连接中断留重试机会；格式/签名错误仍由调用方严格拒绝。"""
        last_error: Optional[BaseException] = None
        for attempt in range(MANIFEST_FETCH_ATTEMPTS):
            if self._stop.is_set():
                raise InterruptedError("更新检查已停止")
            try:
                return self._read_json_document(
                    url,
                    max_bytes=max_bytes,
                    timeout=MANIFEST_TIMEOUT_SECONDS,
                )
            except Exception as exc:  # noqa: BLE001 - 只重试读取，验签错误不在本函数内
                last_error = exc
                if attempt + 1 >= MANIFEST_FETCH_ATTEMPTS:
                    break
                delay = MANIFEST_RETRY_DELAYS[min(attempt, len(MANIFEST_RETRY_DELAYS) - 1)]
                if delay > 0 and self._stop.wait(delay):
                    raise InterruptedError("更新检查已停止") from exc
        assert last_error is not None
        raise last_error

    def _parse_embedded_manifest(self, release_payload: Mapping[str, Any]) -> tuple[Optional[dict[str, Any]], UpdateInfo]:
        embedded = extract_embedded_signed_manifest(release_payload.get("body"))
        if embedded is None:
            raise ValueError("Release 说明中没有可解码的签名更新清单")
        info = parse_manifest(embedded, self.current_version)
        tag = str(release_payload.get("tag_name") or "").strip()
        expected = tag[1:] if tag[:1] in {"v", "V"} else tag
        if not tag or info.latest != expected:
            raise ValueError("签名清单版本与 Release 标签不一致")
        return embedded, info

    def _fetch_and_parse(self, url: str) -> None:
        errors: list[BaseException] = []
        payload: Optional[dict[str, Any]] = None
        info: Optional[UpdateInfo] = None
        api_payload: Optional[dict[str, Any]] = None
        api_url = self._resolve_api_url()
        if api_url:
            try:
                api_payload = self._read_json_resilient(api_url, max_bytes=MAX_API_RELEASE_BYTES)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
        if api_payload is not None:
            try:
                payload, info = self._parse_embedded_manifest(api_payload)
            except Exception as exc:  # noqa: BLE001 - 副本缺失/损坏时仍尝试官方签名资产
                errors.append(exc)
        if info is None:
            try:
                primary_payload = self._read_json_resilient(url, max_bytes=MAX_MANIFEST_BYTES)
                info = parse_manifest(primary_payload, self.current_version)
                payload = primary_payload
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
        if info is None and api_payload is not None:
            # 未签名 API 数据只够告知“有新版”并打开官方发布页，不能触发下载。
            try:
                parsed = parse_manifest(api_payload, self.current_version)
                if parsed.status in {"available", "latest"}:
                    info = parsed
                    payload = None
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
        if info is None:
            error = errors[-1] if errors else ValueError("没有可用的更新清单")
            self._publish(status="error", message=f"检查更新失败：{_safe_error(error)}", info=None)
            return
        now = time.time()
        with self._lock:
            self._meta["last_checked_at"] = now
            self._save_meta()
        with self._lock:
            previous_pending_version = self._info.latest if self._info is not None else ""
            previous_pending_sha = self._info.download_sha256 if self._info is not None else ""
        if info.status == "latest":
            if previous_pending_version and previous_pending_version != info.latest:
                self._clear_pending()
            self._info = None
            self._publish(status="up_to_date", message="已是最新版本", info=info, last_checked_at=now)
            return
        if not info.can_self_update:
            self._info = info
            self._payload = None
            reason = "签名清单暂时无法取得" if payload is None else "此清单未签名"
            self._publish(
                status="available_manual",
                message=f"发现新版本 {info.latest}；{reason}，请前往发布页手动下载",
                info=info,
                last_checked_at=now,
            )
            return
        with self._lock:
            if previous_pending_version and previous_pending_version != info.latest:
                self._clear_pending()
            self._info = info
            self._payload = dict(payload) if payload is not None else None
            auto_download = self._preferences["auto_download"]
        self._state["last_checked_at"] = now
        if previous_pending_version == info.latest and previous_pending_sha == info.download_sha256:
            try:
                existing = self_update.staged_path(info.download_sha256, self.root)
                self_update.verify_staged_file(existing, info.download_sha256, info.download_size)
                self._payload = payload
                self._save_pending()
                self._publish(
                    status="ready",
                    message=f"v{info.latest} 已下载并验签，正等待安装",
                    info=info,
                    progress=1.0,
                    downloaded=info.download_size,
                    total=info.download_size,
                    last_checked_at=now,
                )
                return
            except (ValueError, OSError, UpdateInstallError):
                self._clear_pending(remove_file=True)
        if auto_download:
            self._publish(
                status="available",
                message=f"发现 v{info.latest}，准备后台下载…",
                info=info,
                progress=0.0,
                downloaded=0,
                total=info.download_size,
            )
            self._start_thread(self._download_worker, "huanglatin-update-download")
        else:
            self._publish(
                status="available",
                message=f"发现新版本 v{info.latest}，点击下载更新",
                info=info,
                progress=0.0,
                downloaded=0,
                total=info.download_size,
            )

    def download_now(self) -> bool:
        with self._lock:
            info = self._info
            if info is None or not info.can_self_update or self._state["status"] not in {"available", "error"}:
                return False
            if self._state["status"] == "checking" or self._state["status"] == "downloading":
                return False
            previous = self._state["status"]
            self._publish(status="available", message=f"准备下载 v{info.latest}…", info=info, progress=0.0, downloaded=0, total=info.download_size)
        started = self._start_thread(self._download_worker, "huanglatin-update-download")
        if not started:
            self._publish(status=previous, message="上一项更新任务还在收尾，请稍后重试", info=info)
        return started

    def _download_worker(self) -> None:
        info = self._info
        if info is None or not info.can_self_update:
            return
        self._download_cancel.clear()
        with self._lock:
            self._publish(status="downloading", message=f"正在后台下载 v{info.latest}…", info=info, progress=0.0, downloaded=0, total=info.download_size)
        base = self_update.ensure_cache_layout(self.root)
        temporary = base / "download" / f"download-{os.getpid()}-{int(time.time())}.part"
        digest = hashlib.sha256()
        received = 0
        last_publish = 0.0
        try:
            if not info.download_url.lower().startswith("https://"):
                raise ValueError("更新包地址必须使用 HTTPS")
            for attempt in range(DOWNLOAD_ATTEMPTS):
                if self._download_cancel.is_set() or self._stop.is_set():
                    raise InterruptedError("下载已取消")
                headers = {
                    "User-Agent": f"HuangLatinToolbox/{self.current_version}",
                    "Accept": "application/octet-stream",
                    "Cache-Control": "no-cache",
                }
                if received > 0:
                    headers["Range"] = f"bytes={received}-"
                request = urllib.request.Request(info.download_url, headers=headers)
                try:
                    with urllib.request.urlopen(request, timeout=25) as response:
                        status = getattr(response, "status", 200)
                        final_url = str(getattr(response, "geturl", lambda: info.download_url)())
                        if not final_url.lower().startswith("https://"):
                            raise ValueError("更新包被重定向到非 HTTPS 地址")
                        length_header = response.headers.get("Content-Length")
                        try:
                            announced = int(length_header) if length_header else 0
                        except ValueError:
                            announced = 0
                        if status == 206 and received > 0:
                            content_range = str(response.headers.get("Content-Range") or "")
                            match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+|\*)", content_range.strip())
                            if not match:
                                raise ValueError("更新包续传响应缺少有效的 Content-Range")
                            start, end = int(match.group(1)), int(match.group(2))
                            total = match.group(3)
                            if (
                                start != received
                                or end < start
                                or end >= info.download_size
                                or (total != "*" and int(total) != info.download_size)
                            ):
                                raise ValueError("更新包续传范围与签名清单不一致")
                            if announced and announced != end - start + 1:
                                raise ValueError("更新包续传长度与 Content-Range 不一致")
                            mode = "ab"
                        elif status == 200:
                            if announced and announced != info.download_size:
                                raise ValueError("更新包大小与签名清单不一致")
                            if received > 0:
                                # 服务器忽略了 Range，只能从头覆盖；不能让旧摘要污染校验。
                                received = 0
                                digest = hashlib.sha256()
                            mode = "wb"
                        else:
                            raise ValueError(f"下载服务器返回 HTTP {status}")
                        with temporary.open(mode) as handle:
                            while True:
                                if self._download_cancel.is_set() or self._stop.is_set():
                                    raise InterruptedError("下载已取消")
                                chunk = response.read(256 * 1024)
                                if not chunk:
                                    break
                                received += len(chunk)
                                if received > info.download_size or received > MAX_UPDATE_BYTES:
                                    raise ValueError("更新包超过签名清单声明的大小")
                                digest.update(chunk)
                                handle.write(chunk)
                                now = time.monotonic()
                                if now - last_publish >= 0.12:
                                    last_publish = now
                                    progress = min(1.0, received / info.download_size) if info.download_size else 0.0
                                    self._publish(
                                        status="downloading",
                                        message=f"正在后台下载 v{info.latest}… {int(received * 100 / info.download_size)}%",
                                        progress=progress,
                                        downloaded=received,
                                        total=info.download_size,
                                    )
                            handle.flush()
                            os.fsync(handle.fileno())
                    if received == info.download_size:
                        break
                    raise ConnectionError(f"连接提前中断，已收到 {received}/{info.download_size} 字节")
                except InterruptedError:
                    raise
                except ValueError:
                    raise
                except Exception as exc:  # noqa: BLE001 - 网络抖动时保留 .part 并续传
                    if attempt + 1 >= DOWNLOAD_ATTEMPTS:
                        raise
                    delay = DOWNLOAD_RETRY_DELAYS[min(attempt, len(DOWNLOAD_RETRY_DELAYS) - 1)]
                    percent = int(received * 100 / info.download_size) if info.download_size else 0
                    self._publish(
                        status="downloading",
                        message=f"网络波动，正在重试下载 v{info.latest}（{attempt + 2}/{DOWNLOAD_ATTEMPTS}，已保留 {percent}%）…",
                        info=info,
                        progress=min(1.0, received / info.download_size) if info.download_size else 0.0,
                        downloaded=received,
                        total=info.download_size,
                    )
                    if delay > 0 and self._stop.wait(delay):
                        raise InterruptedError("下载已取消") from exc
            if received != info.download_size:
                raise ValueError(f"更新包大小不符：期望 {info.download_size}，实际 {received}")
            if digest.hexdigest().lower() != info.download_sha256.lower():
                raise ValueError("更新包 SHA-256 校验失败")
            destination = self_update.save_verified_staged(temporary, info.download_sha256, info.download_size, root=self.root)
            self._save_pending()
            self._publish(
                status="ready",
                message=f"v{info.latest} 已下载并验签，退出时自动安装",
                info=info,
                progress=1.0,
                downloaded=info.download_size,
                total=info.download_size,
            )
        except InterruptedError as exc:
            if self._info is info:
                self._publish(
                    status="available",
                    message="已取消下载；需要时可重新下载",
                    info=info,
                    progress=0.0,
                    downloaded=0,
                    total=info.download_size,
                )
        except Exception as exc:  # noqa: BLE001
            if self._info is info:
                self._publish(status="error", message=f"下载更新失败：{_safe_error(exc)}", info=info)
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass

    def cancel_download(self, *, discard: bool = False) -> None:
        self._download_cancel.set()
        if discard:
            self._clear_pending()
            with self._lock:
                self._info = None
            self._publish(status="idle", message="已取消更新", info=None, progress=0.0, downloaded=0, total=0)
        else:
            info = self._info
            if info is not None and self._state["status"] == "downloading":
                self._publish(
                    status="available",
                    message="正在取消下载…",
                    info=info,
                    progress=0.0,
                    downloaded=0,
                    total=info.download_size,
                )

    # ---------- 安装 ----------

    def focus_blocks_install(self, focus_active: bool) -> bool:
        return bool(focus_active)

    def start_install(
        self,
        *,
        relaunch: bool,
        focus_active: bool = False,
        manual: bool = False,
        wait_for_parent: bool = True,
        health_probe: bool = True,
        test_fault: str = "",
    ) -> bool:
        """准备并启动脱离的安装 worker。成功返回 True，调用方随后关闭本进程。"""
        with self._lock:
            info = self._info
            if not self.can_install or info is None:
                return False
            if focus_active:
                self._publish(status="ready", message="专注计时进行中，本次暂不安装更新；请在结束专注后再试")
                return False
            if not relaunch and not manual and not self._preferences["auto_install_on_exit"]:
                return False
            message = "正在准备下次启动更新…" if relaunch else "正在准备退出后更新…"
            self._publish(status="installing", message=message, info=info)
        try:
            staged = self_update.staged_path(info.download_sha256, self.root)
            self_update.verify_staged_file(staged, info.download_sha256, info.download_size)
            old_sha = self_update.sha256_file(self.target_exe)
            wait_pids = [self.parent_pid] if wait_for_parent and self.parent_pid > 0 else []
            job = self_update.create_install_job(
                self.target_exe,
                old_version=self.current_version,
                new_version=info.latest,
                staged_exe=staged,
                expected_sha256=info.download_sha256,
                expected_size=info.download_size,
                old_sha256=old_sha,
                root=self.root,
                wait_pids=wait_pids,
                health_probe=health_probe,
                test_fault=test_fault,
                relaunch=relaunch,
            )
            self_update.launch_detached_worker(job, root=self.root)
            # worker 的日志与结果共用路径；记录任务 id 用于下次启动识别回滚。
            job_id = str((self_update.read_json(job) or {}).get("job_id") or "")
            self._meta["last_install_job"] = job_id
            self._save_meta()
            return True
        except Exception as exc:  # noqa: BLE001 - 安装准备失败不应阻止退出
            self._publish(status="error", message=f"无法开始安装更新：{_safe_error(exc)}", info=info)
            return False

    def shutdown(self) -> None:
        self._stop.set()
        self._download_cancel.set()
