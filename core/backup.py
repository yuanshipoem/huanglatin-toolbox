"""数据备份与迁移：把本机数据打成可校验的 .hlbackup 压缩包，并能预览与导入。

备份只包含用户自己的数据文件，不包含程序代码、工具本体、日志转储和 .bak。
剪贴板历史属于敏感内容，默认不放进备份，只有明确选择时才写入。
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import tempfile
import time
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .models import APP_VERSION
from .storage import atomic_write_json, read_json_object

ARCHIVE_FORMAT = "huanglatin-toolbox-backup"
ARCHIVE_VERSION = 1
ARCHIVE_EXT = ".hlbackup"
BACKUP_DIR_NAME = "backups"
AUTO_EVERY_DAYS = 7
AUTO_KEEP = 5
MAX_MEMBER_BYTES = 48 * 1024 * 1024
MAX_TOTAL_BYTES = 96 * 1024 * 1024
MAX_MANIFEST_BYTES = 512 * 1024
MAX_ARCHIVE_MEMBERS = 256
MAX_COMPRESSION_RATIO = 200
CLIPBOARD_IMAGE_DIR = "clipboard_images"
_CLIPBOARD_IMAGE_RE = re.compile(r"^clipboard_images/[A-Za-z0-9_-]{1,128}\.png$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

CORE_FILES = (
    "user_tools.json",
    "state.json",
    "hydration.json",
    "weather_cache.json",
    "agent_activity.json",
    "sprite.json",
    "scenes.json",
    "weekly_report.json",
)
CLIPBOARD_FILES = ("clipboard_history.json", "clipboard_panel.json")
ALLOWED_FILES = CORE_FILES + CLIPBOARD_FILES

MAX_SEGMENTS = 1200
MAX_EVENTS = 600
MAX_CLIP_ITEMS = 100
MAX_DAY_RECORDS = 200


class BackupError(Exception):
    """备份文件不可用或导入失败；消息直接给用户看。"""


def _is_clipboard_image(name: str) -> bool:
    return bool(_CLIPBOARD_IMAGE_RE.fullmatch(str(name or "")))


def _atomic_write_bytes(path: Path, raw: bytes) -> None:
    """同目录临时文件写完再替换；用于备份里的图片与导入回滚。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, path)
    except Exception:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


@dataclass
class BackupInfo:
    path: Path
    archive_version: int
    app_version: str
    created_at: str
    includes_clipboard: bool
    files: List[str]
    total_bytes: int
    app_name: str = ""
    categories: int = 0
    tools: int = 0
    launches: int = 0
    history: int = 0
    drinks: int = 0
    has_state: bool = False
    has_hydration: bool = False
    has_weather: bool = False
    has_activity: bool = False
    clipboard_items: int = 0
    scenes: int = 0
    automations: int = 0
    weeks: int = 0


@dataclass
class ImportResult:
    info: BackupInfo
    mode: str
    restored: List[str]
    skipped_clipboard: bool
    safety_backup: Optional[Path] = None


def _int_or_zero(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _read_json_bytes(raw: bytes, name: str) -> Dict[str, Any]:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise BackupError(f"备份中的 {name} 不是有效的 JSON：{exc}") from exc
    if not isinstance(data, dict):
        raise BackupError(f"备份中的 {name} 结构不正确")
    return data


def _collect_files(data_dir: Path, include_clipboard: bool) -> Dict[str, bytes]:
    names = CORE_FILES + (CLIPBOARD_FILES if include_clipboard else ())
    files: Dict[str, bytes] = {}
    total = 0
    for name in names:
        path = data_dir / name
        if not path.is_file():
            continue
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise BackupError(f"读取 {name} 失败：{exc}") from exc
        if len(raw) > MAX_MEMBER_BYTES:
            raise BackupError(f"{name} 太大（{len(raw) / 1024 / 1024:.1f} MB），无法放进备份")
        total += len(raw)
        if total > MAX_TOTAL_BYTES:
            raise BackupError("本机数据超过备份大小上限，无法导出")
        files[name] = raw
    if include_clipboard:
        image_dir = data_dir / CLIPBOARD_IMAGE_DIR
        if image_dir.is_dir():
            try:
                candidates = sorted(image_dir.iterdir(), key=lambda item: item.name)
            except OSError as exc:
                raise BackupError(f"读取剪贴板图片目录失败：{exc}") from exc
            for path in candidates:
                relative = f"{CLIPBOARD_IMAGE_DIR}/{path.name}"
                if not _is_clipboard_image(relative) or not path.is_file():
                    continue
                try:
                    raw = path.read_bytes()
                except OSError as exc:
                    raise BackupError(f"读取 {relative} 失败：{exc}") from exc
                if len(raw) > MAX_MEMBER_BYTES:
                    raise BackupError(f"{relative} 太大，无法放进备份")
                total += len(raw)
                if total > MAX_TOTAL_BYTES:
                    raise BackupError("本机数据（含剪贴板图片）超过备份大小上限，无法导出")
                files[relative] = raw
    if not files:
        raise BackupError("数据目录里还没有可以备份的内容")
    return files


def _summary_from_files(files: Dict[str, bytes]) -> Dict[str, Any]:
    summary: Dict[str, Any] = {
        "app_name": "",
        "categories": 0,
        "tools": 0,
        "launches": 0,
        "history": 0,
        "drinks": 0,
        "has_state": "state.json" in files,
        "has_hydration": "hydration.json" in files,
        "has_weather": "weather_cache.json" in files,
        "has_activity": "agent_activity.json" in files,
        "scenes": 0,
        "automations": 0,
        "weeks": 0,
        "clipboard_items": 0,
    }
    if "user_tools.json" in files:
        data = _read_json_bytes(files["user_tools.json"], "user_tools.json")
        summary["app_name"] = str(data.get("appName") or "")
        categories = data.get("categories")
        if isinstance(categories, list):
            summary["categories"] = len(categories)
            tools = 0
            for category in categories:
                if isinstance(category, dict) and isinstance(category.get("tools"), list):
                    tools += len(category["tools"])
            summary["tools"] = tools
    if "state.json" in files:
        data = _read_json_bytes(files["state.json"], "state.json")
        usage = data.get("usage")
        if isinstance(usage, dict):
            launches = 0
            for item in usage.values():
                if isinstance(item, dict):
                    try:
                        launches += max(0, int(item.get("count") or 0))
                    except (TypeError, ValueError):
                        pass
            summary["launches"] = launches
        history = data.get("history")
        if isinstance(history, list):
            summary["history"] = len(history)
    if "hydration.json" in files:
        data = _read_json_bytes(files["hydration.json"], "hydration.json")
        logs = data.get("logs")
        if isinstance(logs, dict):
            drinks = 0
            for day in logs.values():
                if isinstance(day, list):
                    drinks += len(day)
            summary["drinks"] = drinks
    if "clipboard_history.json" in files:
        data = _read_json_bytes(files["clipboard_history.json"], "clipboard_history.json")
        items = data.get("items")
        if isinstance(items, list):
            summary["clipboard_items"] = len(items)
    if "scenes.json" in files:
        data = _read_json_bytes(files["scenes.json"], "scenes.json")
        scenes = data.get("scenes")
        automations = data.get("automations")
        if isinstance(scenes, list):
            summary["scenes"] = len(scenes)
        if isinstance(automations, list):
            summary["automations"] = len(automations)
    if "weekly_report.json" in files:
        data = _read_json_bytes(files["weekly_report.json"], "weekly_report.json")
        reports = data.get("reports")
        if isinstance(reports, dict):
            summary["weeks"] = len(reports)
    return summary


def _manifest(files: Dict[str, bytes], include_clipboard: bool) -> Dict[str, Any]:
    entries = []
    for name in sorted(files):
        raw = files[name]
        entries.append(
            {
                "name": name,
                "size": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
        )
    return {
        "format": ARCHIVE_FORMAT,
        "version": ARCHIVE_VERSION,
        "app_version": APP_VERSION,
        "created_at": _now_iso(),
        "includes_clipboard": bool(include_clipboard),
        "summary": _summary_from_files(files),
        "files": entries,
    }


def _ensure_destination(path: Path) -> Path:
    path = path.expanduser()
    if path.suffix.lower() != ARCHIVE_EXT:
        path = path.with_name(path.name + ARCHIVE_EXT)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def export_backup(data_dir: Path, destination: Path, include_clipboard: bool = False) -> BackupInfo:
    """把数据目录里的用户数据导出为一个 .hlbackup 文件。"""
    data_dir = Path(data_dir)
    destination = _ensure_destination(Path(destination))
    files = _collect_files(data_dir, include_clipboard)
    manifest = _manifest(files, include_clipboard)

    tmp_fd, tmp_name = tempfile.mkstemp(prefix=".hlt-backup-", suffix=".tmp", dir=str(destination.parent))
    os.close(tmp_fd)
    tmp_path = Path(tmp_name)
    try:
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(
                "manifest.json",
                json.dumps(manifest, ensure_ascii=False, indent=2),
            )
            for name in sorted(files):
                zf.writestr(name, files[name])
        os.replace(tmp_path, destination)
    except OSError as exc:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise BackupError(f"写入备份失败：{exc}") from exc
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    summary = manifest["summary"]
    return BackupInfo(
        path=destination,
        archive_version=ARCHIVE_VERSION,
        app_version=str(manifest.get("app_version") or ""),
        created_at=str(manifest.get("created_at") or ""),
        includes_clipboard=include_clipboard,
        files=sorted(files),
        total_bytes=sum(len(raw) for raw in files.values()),
        app_name=str(summary.get("app_name") or ""),
        categories=int(summary.get("categories") or 0),
        tools=int(summary.get("tools") or 0),
        launches=int(summary.get("launches") or 0),
        history=int(summary.get("history") or 0),
        drinks=int(summary.get("drinks") or 0),
        has_state=bool(summary.get("has_state")),
        has_hydration=bool(summary.get("has_hydration")),
        has_weather=bool(summary.get("has_weather")),
        has_activity=bool(summary.get("has_activity")),
        clipboard_items=int(summary.get("clipboard_items") or 0),
        scenes=int(summary.get("scenes") or 0),
        automations=int(summary.get("automations") or 0),
    )


def _read_archive(path: Path) -> Tuple[BackupInfo, Dict[str, bytes], Dict[str, Any]]:
    path = Path(path)
    if not path.is_file():
        raise BackupError("找不到这个备份文件")
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            if len(names) != len(set(names)):
                raise BackupError("备份中包含重复条目")
            if len(names) > MAX_ARCHIVE_MEMBERS:
                raise BackupError("备份里包含过多条目")
            if "manifest.json" not in names:
                raise BackupError("这不是黄拉丁工具箱的备份文件（缺少 manifest）")
            manifest_info = zf.getinfo("manifest.json")
            if manifest_info.flag_bits & 0x1:
                raise BackupError("不支持加密的备份文件")
            if manifest_info.file_size > MAX_MANIFEST_BYTES:
                raise BackupError("备份清单异常大")
            try:
                with zf.open("manifest.json") as stream:
                    manifest_raw = stream.read(MAX_MANIFEST_BYTES + 1)
            except Exception as exc:
                raise BackupError(f"读取备份清单失败：{exc}") from exc
            if len(manifest_raw) > MAX_MANIFEST_BYTES:
                raise BackupError("备份清单异常大")
            try:
                manifest = json.loads(manifest_raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as exc:
                raise BackupError(f"备份清单不是有效的 JSON：{exc}") from exc
            if not isinstance(manifest, dict):
                raise BackupError("备份清单结构不正确")
            if manifest.get("format") != ARCHIVE_FORMAT:
                raise BackupError("备份格式不受支持")
            try:
                version = int(manifest.get("version") or 0)
            except (TypeError, ValueError):
                version = 0
            if version < 1:
                raise BackupError("备份版本号不正确")
            if version > ARCHIVE_VERSION:
                raise BackupError("这个备份来自更新版本的工具箱，请先更新程序再导入")
            entries = manifest.get("files")
            if not isinstance(entries, list):
                raise BackupError("备份清单缺少文件列表")
            declared: Dict[str, Dict[str, Any]] = {}
            for item in entries:
                if not isinstance(item, dict):
                    raise BackupError("备份清单中的文件条目不正确")
                name = str(item.get("name") or "")
                if name not in ALLOWED_FILES and not _is_clipboard_image(name):
                    raise BackupError(f"备份里包含未知文件：{name or '?'}")
                if name in declared:
                    raise BackupError(f"备份清单重复列出：{name}")
                expected_size = item.get("size")
                expected_hash = item.get("sha256")
                if type(expected_size) is not int or not (0 <= expected_size <= MAX_MEMBER_BYTES):
                    raise BackupError(f"备份清单中 {name} 的大小不正确")
                if not isinstance(expected_hash, str) or not _SHA256_RE.fullmatch(expected_hash):
                    raise BackupError(f"备份清单中 {name} 的校验值不正确")
                declared[name] = item
            archive_members = set(names) - {"manifest.json"}
            if archive_members != set(declared):
                raise BackupError("备份清单与实际文件不一致")
            includes_clipboard_raw = manifest.get("includes_clipboard")
            includes_clipboard = includes_clipboard_raw is True
            has_clipboard_members = any(name in CLIPBOARD_FILES or _is_clipboard_image(name) for name in declared)
            if has_clipboard_members and not includes_clipboard:
                raise BackupError("备份包含剪贴板数据，但清单没有标注")
            if any(_is_clipboard_image(name) for name in declared) and not any(
                name in CLIPBOARD_FILES for name in declared
            ):
                raise BackupError("备份中的剪贴板图片缺少历史索引")
            if sum(int(declared[name]["size"]) for name in declared) > MAX_TOTAL_BYTES:
                raise BackupError("备份清单声明的解压大小超出限制")
            files: Dict[str, bytes] = {}
            total = 0
            for name in sorted(declared):
                info = zf.getinfo(name)
                if info.flag_bits & 0x1:
                    raise BackupError("不支持加密的备份文件")
                if info.file_size > MAX_MEMBER_BYTES:
                    raise BackupError(f"备份中的 {name} 超出大小限制")
                if info.file_size > 1024 * 1024:
                    if info.compress_size <= 0 or info.file_size / info.compress_size > MAX_COMPRESSION_RATIO:
                        raise BackupError(f"备份中的 {name} 压缩比例异常")
                try:
                    with zf.open(name) as stream:
                        raw = stream.read(MAX_MEMBER_BYTES + 1)
                except Exception as exc:
                    raise BackupError(f"读取 {name} 失败：{exc}") from exc
                if len(raw) > MAX_MEMBER_BYTES:
                    raise BackupError(f"备份中的 {name} 超出大小限制")
                total += len(raw)
                if total > MAX_TOTAL_BYTES:
                    raise BackupError("备份解压后超出大小限制")
                expected_size = declared[name]["size"]
                expected_hash = declared[name]["sha256"]
                if expected_size != len(raw):
                    raise BackupError(f"{name} 的大小与清单不一致")
                if hashlib.sha256(raw).hexdigest() != expected_hash:
                    raise BackupError(f"{name} 的校验值不一致，文件可能损坏")
                if _is_clipboard_image(name):
                    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
                        raise BackupError(f"备份中的 {name} 不是有效的 PNG 图片")
                else:
                    _read_json_bytes(raw, name)
                files[name] = raw
    except BackupError:
        raise
    except Exception as exc:
        raise BackupError(f"无法读取备份：{exc}") from exc

    summary = manifest.get("summary")
    if not isinstance(summary, dict):
        summary = _summary_from_files(files)
    info = BackupInfo(
        path=path,
        archive_version=version,
        app_version=str(manifest.get("app_version") or ""),
        created_at=str(manifest.get("created_at") or ""),
        includes_clipboard=includes_clipboard,
        files=sorted(files),
        total_bytes=sum(len(raw) for raw in files.values()),
        app_name=str(summary.get("app_name") or ""),
        categories=_int_or_zero(summary.get("categories")),
        tools=_int_or_zero(summary.get("tools")),
        launches=_int_or_zero(summary.get("launches")),
        history=_int_or_zero(summary.get("history")),
        drinks=_int_or_zero(summary.get("drinks")),
        has_state=bool(summary.get("has_state")),
        has_hydration=bool(summary.get("has_hydration")),
        has_weather=bool(summary.get("has_weather")),
        has_activity=bool(summary.get("has_activity")),
        clipboard_items=_int_or_zero(summary.get("clipboard_items")),
        scenes=_int_or_zero(summary.get("scenes")),
        automations=_int_or_zero(summary.get("automations")),
        weeks=_int_or_zero(summary.get("weeks")),
    )
    return info, files, manifest


def inspect_backup(path: Path) -> BackupInfo:
    """只读取并校验备份，返回摘要；不修改任何本机数据。"""
    info, _files, _manifest = _read_archive(path)
    return info


def _unique_json_list(*lists: Any) -> List[Any]:
    result: List[Any] = []
    seen = set()
    for items in lists:
        if not isinstance(items, list):
            continue
        for item in items:
            try:
                key = json.dumps(item, ensure_ascii=False, sort_keys=True)
            except (TypeError, ValueError):
                key = repr(item)
            if key not in seen:
                seen.add(key)
                result.append(copy.deepcopy(item))
    return result


def _fill_missing(base: Dict[str, Any], incoming: Dict[str, Any]) -> Dict[str, Any]:
    """合并字典：保留本机已有值，只补充本机没有的键。"""
    result = copy.deepcopy(base)
    for key, value in incoming.items():
        if key not in result:
            result[key] = copy.deepcopy(value)
        elif isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _fill_missing(result[key], value)
    return result


def _merge_catalog(local: Dict[str, Any], incoming: Dict[str, Any]) -> Dict[str, Any]:
    result = copy.deepcopy(local)
    for key in ("appName", "subtitle"):
        if not result.get(key) and incoming.get(key):
            result[key] = incoming[key]
    if isinstance(local.get("settings"), dict) and isinstance(incoming.get("settings"), dict):
        result["settings"] = _fill_missing(local["settings"], incoming["settings"])
    elif not result.get("settings") and isinstance(incoming.get("settings"), dict):
        result["settings"] = copy.deepcopy(incoming["settings"])
    result.setdefault("version", incoming.get("version", 2))
    local_categories = result.get("categories")
    if not isinstance(local_categories, list):
        local_categories = []
        result["categories"] = local_categories
    by_id: Dict[str, Dict[str, Any]] = {}
    for category in local_categories:
        if isinstance(category, dict) and category.get("id"):
            by_id[str(category["id"])] = category
    for incoming_category in incoming.get("categories") or []:
        if not isinstance(incoming_category, dict):
            continue
        cid = str(incoming_category.get("id") or "")
        local_category = by_id.get(cid)
        if local_category is None:
            cloned = copy.deepcopy(incoming_category)
            local_categories.append(cloned)
            if cid:
                by_id[cid] = cloned
            continue
        local_tools = local_category.get("tools")
        if not isinstance(local_tools, list):
            local_tools = []
            local_category["tools"] = local_tools
        tools_by_id: Dict[str, Dict[str, Any]] = {}
        for tool in local_tools:
            if isinstance(tool, dict) and tool.get("id"):
                tools_by_id[str(tool["id"])] = tool
        for incoming_tool in incoming_category.get("tools") or []:
            if not isinstance(incoming_tool, dict):
                continue
            tid = str(incoming_tool.get("id") or "")
            if tid and tid in tools_by_id:
                existing = tools_by_id[tid]
                for key, value in incoming_tool.items():
                    if key not in existing and key not in {"path", "args", "needs_confirmation"}:
                        existing[key] = copy.deepcopy(value)
            else:
                cloned_tool = copy.deepcopy(incoming_tool)
                if cloned_tool.get("path"):
                    cloned_tool["needs_confirmation"] = True
                local_tools.append(cloned_tool)
                if tid:
                    tools_by_id[tid] = cloned_tool
    return result


def _mark_imported_tools_untrusted(catalog: Dict[str, Any]) -> Dict[str, Any]:
    """覆盖导入时，带程序的工具都必须由用户重新确认，不能自带可信标记。"""
    result = copy.deepcopy(catalog)
    categories = result.get("categories")
    if not isinstance(categories, list):
        return result
    for category in categories:
        if not isinstance(category, dict) or not isinstance(category.get("tools"), list):
            continue
        for tool in category["tools"]:
            if isinstance(tool, dict):
                tool["needs_confirmation"] = bool(tool.get("path"))
    return result


def _merge_state(local: Dict[str, Any], incoming: Dict[str, Any]) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for key in ("ui", "usage", "history", "sessions"):
        lv = local.get(key)
        iv = incoming.get(key)
        if isinstance(lv, dict) and isinstance(iv, dict):
            if key == "usage":
                usage = _fill_missing(lv, iv)
                for tool_id, item in iv.items():
                    if tool_id in lv and isinstance(lv[tool_id], dict) and isinstance(item, dict):
                        merged = dict(usage[tool_id])
                        try:
                            merged["count"] = max(int(lv[tool_id].get("count", 0)), int(item.get("count", 0)))
                        except (TypeError, ValueError):
                            pass
                        try:
                            merged["last"] = max(float(lv[tool_id].get("last", 0)), float(item.get("last", 0)))
                        except (TypeError, ValueError):
                            pass
                        usage[tool_id] = merged
                result[key] = usage
            else:
                result[key] = _fill_missing(lv, iv)
        elif lv is None and iv is not None:
            result[key] = copy.deepcopy(iv)
        elif isinstance(lv, list) and isinstance(iv, list):
            result[key] = _unique_json_list(lv, iv)
        elif lv is not None:
            result[key] = copy.deepcopy(lv)
        elif iv is not None:
            result[key] = copy.deepcopy(iv)
    for key, value in local.items():
        if key not in result:
            result[key] = copy.deepcopy(value)
    return result


def _merge_hydration(local: Dict[str, Any], incoming: Dict[str, Any]) -> Dict[str, Any]:
    result = copy.deepcopy(local)
    if isinstance(local.get("settings"), dict) and isinstance(incoming.get("settings"), dict):
        result["settings"] = _fill_missing(local["settings"], incoming["settings"])
    elif not result.get("settings") and isinstance(incoming.get("settings"), dict):
        result["settings"] = copy.deepcopy(incoming["settings"])
    result.setdefault("version", incoming.get("version", 1))
    logs_in = incoming.get("logs")
    if isinstance(logs_in, dict):
        logs = result.get("logs")
        if not isinstance(logs, dict):
            logs = {}
            result["logs"] = logs
        for day, incoming_rows in logs_in.items():
            if not isinstance(incoming_rows, list):
                continue
            rows = logs.get(day)
            if not isinstance(rows, list):
                rows = []
                logs[day] = rows
            seen = set()
            merged: List[Dict[str, Any]] = []
            for row in list(rows) + list(incoming_rows):
                if not isinstance(row, dict):
                    continue
                try:
                    key = (float(row.get("ts", 0)), int(row.get("amount", 0)))
                except (TypeError, ValueError):
                    continue
                if key in seen:
                    continue
                seen.add(key)
                merged.append(copy.deepcopy(row))
            merged.sort(key=lambda item: float(item.get("ts", 0)))
            logs[day] = merged[-MAX_DAY_RECORDS:]
    return result


def _merge_activity(local: Dict[str, Any], incoming: Dict[str, Any]) -> Dict[str, Any]:
    result = copy.deepcopy(local)
    result["version"] = max(int(result.get("version") or 1), int(incoming.get("version") or 1)) if isinstance(result.get("version"), (int, float)) else 1
    segments = _unique_json_list(local.get("segments"), incoming.get("segments"))
    segments.sort(key=lambda item: float(item.get("start", 0)) if isinstance(item, dict) else 0)
    result["segments"] = segments[-MAX_SEGMENTS:]
    events = _unique_json_list(local.get("events"), incoming.get("events"))
    events.sort(key=lambda item: float(item.get("ts", 0)) if isinstance(item, dict) else 0)
    result["events"] = events[-MAX_EVENTS:]
    return result


def _merge_clipboard(local: Dict[str, Any], incoming: Dict[str, Any]) -> Dict[str, Any]:
    result = copy.deepcopy(local)
    items = _unique_json_list(local.get("items"), incoming.get("items"))
    items.sort(key=lambda item: float(item.get("ts", 0)) if isinstance(item, dict) else 0, reverse=True)
    result["version"] = max(int(result.get("version") or 1), int(incoming.get("version") or 1)) if isinstance(result.get("version"), (int, float)) else 1
    result["items"] = items[:MAX_CLIP_ITEMS]
    return result


def _merge_scenes(local: Dict[str, Any], incoming: Dict[str, Any]) -> Dict[str, Any]:
    """场景按 id 合并：保留本机已校验的条目与顺序，只补入有效且缺失的远端项。"""
    from .scenes import (
        MAX_ACTIONS,
        MAX_AUTOMATIONS,
        MAX_SCENES,
        SCENES_VERSION,
        Automation,
        Scene,
    )

    try:
        local_scenes = local.get("scenes", [])
        local_automations = local.get("automations", [])
        incoming_scenes = incoming.get("scenes", [])
        incoming_automations = incoming.get("automations", [])
        if (
            local.get("version") != SCENES_VERSION
            or incoming.get("version") != SCENES_VERSION
        ):
            raise BackupError("场景压缩包版本不受支持，未修改本机场景")
        if not all(
            isinstance(items, list)
            for items in (
                local_scenes,
                local_automations,
                incoming_scenes,
                incoming_automations,
            )
        ):
            raise BackupError("场景压缩包列表格式异常，未修改本机场景")

        # 本机文件必须完整可解析；发现疑似旧版或损坏数据时宁可中止，也不覆盖/裁剪。
        scene_ids: Set[str] = set()
        automation_ids: Set[str] = set()
        if len(local_scenes) > MAX_SCENES or len(local_automations) > MAX_AUTOMATIONS:
            raise BackupError("本机场景或定时任务超出上限，未修改本机场景")
        for item in local_scenes:
            actions = item.get("actions") if isinstance(item, dict) else None
            if isinstance(actions, list) and len(actions) > MAX_ACTIONS:
                raise BackupError("本机场景含有超出上限的动作，未修改本机场景")
            try:
                scene = Scene.from_dict(item, strict=True)
            except (ValueError, TypeError, KeyError):
                raise BackupError("本机 scenes.json 含有损坏或旧版场景，未修改本机场景")
            if scene.id in scene_ids:
                raise BackupError("本机 scenes.json 含有重复场景 ID，未修改本机场景")
            scene_ids.add(scene.id)
        for item in local_automations:
            try:
                automation = Automation.from_dict(item, strict=True)
            except (ValueError, TypeError, KeyError):
                raise BackupError("本机 scenes.json 含有损坏或旧版定时任务，未修改本机场景")
            if automation.id in automation_ids or automation.scene_id not in scene_ids:
                raise BackupError("本机 scenes.json 含有重复或孤立定时任务，未修改本机场景")
            automation_ids.add(automation.id)

        result = copy.deepcopy(local)
        result["version"] = SCENES_VERSION
        merged_scenes = result["scenes"]
        merged_automations = result["automations"]

        # 远端坏项跳过而不拖累其他有效项；写入前统一规范化为当前格式。
        for item in incoming_scenes:
            if len(merged_scenes) >= MAX_SCENES:
                break
            actions = item.get("actions") if isinstance(item, dict) else None
            if isinstance(actions, list) and len(actions) > MAX_ACTIONS:
                continue
            try:
                scene = Scene.from_dict(item, strict=True)
            except (ValueError, TypeError, KeyError):
                continue
            if scene.id in scene_ids:
                continue
            merged_scenes.append(scene.to_dict())
            scene_ids.add(scene.id)
        for item in incoming_automations:
            if len(merged_automations) >= MAX_AUTOMATIONS:
                break
            try:
                automation = Automation.from_dict(item, strict=True)
            except (ValueError, TypeError, KeyError):
                continue
            if automation.id in automation_ids or automation.scene_id not in scene_ids:
                continue
            merged_automations.append(automation.to_dict())
            automation_ids.add(automation.id)
        return result
    except BackupError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise BackupError("场景压缩包结构异常，未修改本机场景") from exc


def _merge_weekly(local: Dict[str, Any], incoming: Dict[str, Any]) -> Dict[str, Any]:
    """周报沿用本地账本和快照，只补入本机尚无的周，不静默丢格式异常的旧文件。"""
    from .weekly import merge_weekly_payload

    try:
        return merge_weekly_payload(local, incoming)
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise BackupError("本机或备份中的周报文件结构异常，未修改本机周报") from exc


def backup_dir(data_dir: Path) -> Path:
    return Path(data_dir) / BACKUP_DIR_NAME


def list_backups(data_dir: Path) -> List[Path]:
    folder = backup_dir(data_dir)
    if not folder.is_dir():
        return []
    try:
        files = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ARCHIVE_EXT]
    except OSError:
        return []
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return files


def auto_backup_due(data_dir: Path, now: Optional[float] = None, interval_days: float = AUTO_EVERY_DAYS) -> bool:
    folder = backup_dir(data_dir)
    if not folder.is_dir():
        return True
    now = time.time() if now is None else float(now)
    latest = None
    try:
        for path in folder.iterdir():
            if path.is_file() and path.name.startswith("auto-") and path.suffix.lower() == ARCHIVE_EXT:
                try:
                    mtime = path.stat().st_mtime
                except OSError:
                    continue
                if latest is None or mtime > latest:
                    latest = mtime
    except OSError:
        return True
    if latest is None:
        return True
    return now - latest >= interval_days * 86400


def auto_backup(data_dir: Path, now: Optional[float] = None, keep: int = AUTO_KEEP) -> Optional[BackupInfo]:
    """到期时导出自动备份，只保留最近 keep 份；不到期或没有数据时返回 None。"""
    data_dir = Path(data_dir)
    if not auto_backup_due(data_dir, now):
        return None
    stamp = datetime.fromtimestamp(time.time() if now is None else float(now)).strftime("%Y%m%d-%H%M%S")
    folder = backup_dir(data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    destination = folder / f"auto-{stamp}{ARCHIVE_EXT}"
    try:
        info = export_backup(data_dir, destination, include_clipboard=False)
    except BackupError:
        return None
    autos = []
    try:
        for path in folder.iterdir():
            if path.is_file() and path.name.startswith("auto-") and path.suffix.lower() == ARCHIVE_EXT:
                autos.append(path)
    except OSError:
        pass
    autos.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for old in autos[max(1, int(keep)):]:
        try:
            old.unlink()
        except OSError:
            pass
    return info


def import_backup(
    data_dir: Path,
    source: Path,
    mode: str = "overwrite",
    restore_clipboard: bool = False,
) -> ImportResult:
    """导入备份；先校验并生成安全备份，再串行提交，不留下半套文件。"""
    if mode not in ("overwrite", "merge"):
        raise ValueError("mode must be overwrite or merge")
    data_dir = Path(data_dir)
    info, files, _manifest = _read_archive(Path(source))

    restore_names = [
        name
        for name in sorted(files)
        if restore_clipboard or (name not in CLIPBOARD_FILES and not _is_clipboard_image(name))
    ]
    skipped_clipboard = any(
        name in CLIPBOARD_FILES or _is_clipboard_image(name) for name in files
    ) and not restore_clipboard
    if not restore_names:
        raise BackupError("备份里只有剪贴板历史，而你没有选择恢复它")

    from .sprite import _file_lock

    # 小精灵扫描线程每次读写都会取同一把锁并重新读盘。持有它直到提交完成，
    # 可避免后台线程用导入前的旧状态覆盖新数据。
    with _file_lock(data_dir / "sprite.json"):
        existing_files = data_dir / "user_tools.json"
        existing_clipboard = data_dir / "clipboard_history.json"
        has_existing = any(
            (data_dir / name).is_file() for name in ALLOWED_FILES
        ) or any((data_dir / name).is_file() for name in files if _is_clipboard_image(name))
        if not has_existing and not existing_files.exists() and not existing_clipboard.exists():
            image_dir = data_dir / CLIPBOARD_IMAGE_DIR
            has_existing = image_dir.is_dir() and any(
                _is_clipboard_image(f"{CLIPBOARD_IMAGE_DIR}/{item.name}")
                and item.is_file()
                for item in image_dir.iterdir()
            )

        safety_path: Optional[Path] = None
        if has_existing:
            try:
                existing = _collect_files(data_dir, include_clipboard=True)
            except (BackupError, OSError) as exc:
                raise BackupError(f"无法保存导入前的本机数据，已中止导入：{exc}") from exc
            if existing:
                folder = backup_dir(data_dir)
                try:
                    folder.mkdir(parents=True, exist_ok=True)
                    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                    safety_path = folder / f"pre-import-{stamp}{ARCHIVE_EXT}"
                    counter = 2
                    while safety_path.exists():
                        safety_path = folder / f"pre-import-{stamp}-{counter}{ARCHIVE_EXT}"
                        counter += 1
                    safety_path = export_backup(data_dir, safety_path, include_clipboard=True).path
                except (BackupError, OSError) as exc:
                    raise BackupError(f"无法保存导入前的本机数据，已中止导入：{exc}") from exc

        prepared: Dict[str, bytes] = {}
        restored: List[str] = []
        # 所有解析、合并和校验在写入第一个文件之前完成。
        for name in restore_names:
            if _is_clipboard_image(name):
                prepared[name] = files[name]
                restored.append(name)
                continue
            incoming = _read_json_bytes(files[name], name)
            target = data_dir / name
            if mode == "overwrite":
                payload = incoming
                if name == "user_tools.json":
                    payload = _mark_imported_tools_untrusted(incoming)
            else:
                local_payload: Optional[Dict[str, Any]]
                if target.exists():
                    local_payload, reason = read_json_object(target)
                    if local_payload is None:
                        raise BackupError(f"本机 {name} 无法读取，已中止合并：{reason or '格式损坏'}")
                else:
                    local_payload = None
                if local_payload is None:
                    payload = incoming
                    if name == "user_tools.json":
                        payload = _mark_imported_tools_untrusted(incoming)
                elif name == "user_tools.json":
                    payload = _merge_catalog(local_payload, incoming)
                elif name == "state.json":
                    payload = _merge_state(local_payload, incoming)
                elif name == "hydration.json":
                    payload = _merge_hydration(local_payload, incoming)
                elif name == "agent_activity.json":
                    payload = _merge_activity(local_payload, incoming)
                elif name == "scenes.json":
                    payload = _merge_scenes(local_payload, incoming)
                elif name == "weekly_report.json":
                    payload = _merge_weekly(local_payload, incoming)
                elif name in CLIPBOARD_FILES:
                    payload = _merge_clipboard(local_payload, incoming) if name == "clipboard_history.json" else incoming
                else:
                    # 天气缓存是按机器/时间生成的缓存，合并时保留本机已有缓存
                    payload = incoming if not local_payload else local_payload
            if name == "clipboard_history.json" and restore_clipboard:
                history = payload.get("items")
                if isinstance(history, list):
                    for item in history:
                        if not isinstance(item, dict) or not (item.get("kind") == "image" or item.get("image")):
                            continue
                        image_name = item.get("image")
                        member = f"{CLIPBOARD_IMAGE_DIR}/{image_name}" if isinstance(image_name, str) else ""
                        if not _is_clipboard_image(member):
                            raise BackupError("备份中的剪贴板图片引用不安全，已中止导入")
                        available_in_backup = member in files
                        available_locally = mode == "merge" and (data_dir / member).is_file()
                        if not available_in_backup and not available_locally:
                            raise BackupError("备份缺少剪贴板图片附件，已中止导入以免删除本机图片历史")
            prepared[name] = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
            restored.append(name)

        if not restored:
            raise BackupError("没有可导入的数据")

        # 先保留旧字节，再逐个原子替换；任何中途失败都恢复已写目标。
        originals: Dict[str, Optional[bytes]] = {}
        try:
            for name in restored:
                target = data_dir / name
                originals[name] = target.read_bytes() if target.is_file() else None
        except OSError as exc:
            raise BackupError(f"读取本机原文件失败，未修改任何数据：{exc}") from exc

        committed: List[str] = []
        try:
            for name in restored:
                _atomic_write_bytes(data_dir / name, prepared[name])
                committed.append(name)
        except Exception as exc:
            rollback_errors: List[str] = []
            for name in reversed(committed):
                target = data_dir / name
                try:
                    previous = originals[name]
                    if previous is None:
                        target.unlink(missing_ok=True)
                    else:
                        _atomic_write_bytes(target, previous)
                except OSError as rollback_exc:
                    rollback_errors.append(f"{name}: {rollback_exc}")
            if rollback_errors:
                raise BackupError(
                    f"写入 {name} 失败，且部分回滚未完成（{'; '.join(rollback_errors)}）；"
                    f"导入前快照在 {safety_path or '未生成'}"
                ) from exc
            raise BackupError(f"写入 {name} 失败，已恢复导入前的数据：{exc}") from exc

    return ImportResult(
        info=info,
        mode=mode,
        restored=restored,
        skipped_clipboard=skipped_clipboard,
        safety_backup=safety_path,
    )
