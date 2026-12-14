"""轻量更新检查：只读清单，不自动下载、不自动安装、不上报使用数据。

清单地址优先级：调用方显式传入 > 环境变量 `HUANGLATIN_UPDATE_URL` >
本文件里的 `UPDATE_MANIFEST_URL`（发布时填写）。

清单格式二选一：
1. 简单清单：
   {"version": "1.5.0", "url": "https://example.com/download",
    "notes": "本版更新说明"}
2. GitHub Releases API 的 latest release 响应（tag_name / html_url / body）。

网络与解析层只依赖标准库，便于测试，也方便在没有 Qt 的环境里跑。
界面层在 AboutDialog 里用 QNetworkAccessManager 异步触发，不阻塞主线程。
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional

ENV_UPDATE_URL = "HUANGLATIN_UPDATE_URL"
# 正式发布时改这里，或让安装脚本/环境设置 HUANGLATIN_UPDATE_URL。
# 仓库公开后直接读取 GitHub Releases 的最新版本接口（清单格式已兼容）。
UPDATE_MANIFEST_URL = "https://api.github.com/repos/yuanshipoem/huanglatin-toolbox/releases/latest"
MAX_MANIFEST_BYTES = 128 * 1024
DEFAULT_TIMEOUT = 6.0
MAX_NOTES_CHARS = 2000


@dataclass(frozen=True)
class UpdateInfo:
    """一次检查的结果；status 只会是 available / latest / no-source / error。"""

    status: str
    current: str
    latest: str = ""
    url: str = ""
    notes: str = ""
    message: str = ""

    @property
    def has_update(self) -> bool:
        return self.status == "available"

    @property
    def is_error(self) -> bool:
        return self.status in {"error", "no-source"}


def _version_match(text: object) -> Optional[tuple[int, ...]]:
    raw = str(text or "").strip()
    if raw[:1] in {"v", "V"}:
        raw = raw[1:]
    match = re.match(r"^(\d+(?:\.\d+)*)", raw)
    if not match:
        return None
    return tuple(int(part) for part in match.group(1).split("."))


def parse_version(text: object) -> tuple[int, ...]:
    """把 'v1.4.1' / '1.4' / '1.4.1-beta' 解析成可比较的数字元组。"""
    parsed = _version_match(text)
    if parsed is None:
        raise ValueError(f"无法识别的版本号：{text!r}")
    return parsed


def _version_key(text: object) -> tuple[int, ...]:
    parsed = parse_version(text)
    # 1.4 与 1.4.0 等价
    while len(parsed) > 1 and parsed[-1] == 0:
        parsed = parsed[:-1]
    return parsed


def is_newer(latest: object, current: object) -> bool:
    left, right = _version_key(latest), _version_key(current)
    width = max(len(left), len(right))
    left = left + (0,) * (width - len(left))
    right = right + (0,) * (width - len(right))
    return left > right


def resolve_update_url(
    url: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> str:
    if url is not None:
        return str(url).strip()
    source = os.environ if env is None else env
    from_env = str(source.get(ENV_UPDATE_URL, "") or "").strip()
    return from_env or str(UPDATE_MANIFEST_URL or "").strip()


def _validate_https(value: str, label: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError(f"更新清单缺少{label}")
    if not value.lower().startswith("https://"):
        raise ValueError(f"{label}必须使用 HTTPS")
    return value


def parse_manifest(payload: Any, current_version: str) -> UpdateInfo:
    """解析简单清单或 GitHub Releases latest，返回与当前版本比较的结果。"""
    if not isinstance(payload, dict):
        raise ValueError("更新清单顶层必须是 JSON 对象")

    raw_version = payload.get("version")
    if raw_version is None:
        raw_version = payload.get("tag_name")
    if raw_version is None or not str(raw_version).strip():
        raise ValueError("更新清单缺少 version")
    latest = str(raw_version).strip()
    if latest[:1] in {"v", "V"}:
        latest = latest[1:]
    parse_version(latest)  # 提前给出格式错误

    current = str(current_version).strip()
    parse_version(current)

    raw_url = payload.get("url")
    if raw_url is None:
        raw_url = payload.get("html_url")
    download_url = _validate_https(str(raw_url or ""), "下载地址")

    raw_notes = payload.get("notes")
    if raw_notes is None:
        raw_notes = payload.get("body")
    notes = str(raw_notes or "").strip()[:MAX_NOTES_CHARS]

    if is_newer(latest, current):
        return UpdateInfo(
            status="available",
            current=current,
            latest=latest,
            url=download_url,
            notes=notes,
            message=f"发现新版本 {latest}",
        )
    return UpdateInfo(
        status="latest",
        current=current,
        latest=latest,
        url=download_url,
        notes=notes,
        message="已是最新版本",
    )


def check_for_update(
    current_version: str,
    url: Optional[str] = None,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    opener: Optional[Callable[..., Any]] = None,
    env: Optional[Mapping[str, str]] = None,
) -> UpdateInfo:
    """读取更新清单并比较版本。所有网络/解析错误都收敛成 error 结果。"""
    current = str(current_version).strip()
    target = resolve_update_url(url, env)
    if not target:
        return UpdateInfo(
            status="no-source",
            current=current,
            message="尚未配置更新源",
        )

    try:
        target = _validate_https(target, "更新源")
        request = urllib.request.Request(
            target,
            headers={
                "User-Agent": f"HuangLatinToolbox/{current}",
                "Accept": "application/json",
            },
        )
        fetch = opener or urllib.request.urlopen
        response = fetch(request, timeout=timeout)
        try:
            status = getattr(response, "status", None)
            if status is None:
                status = getattr(response, "code", 200)
            if status is not None and int(status) != 200:
                raise ValueError(f"更新源返回 HTTP {status}")
            raw = response.read(MAX_MANIFEST_BYTES + 1)
        finally:
            close = getattr(response, "close", None)
            if callable(close):
                close()
        if len(raw) > MAX_MANIFEST_BYTES:
            raise ValueError("更新清单过大")
        payload = json.loads(raw.decode("utf-8"))
        return parse_manifest(payload, current)
    except Exception as exc:  # noqa: BLE001 - 更新检查的失败必须安静地交给界面
        return UpdateInfo(
            status="error",
            current=current,
            message=f"检查更新失败：{exc}",
        )
