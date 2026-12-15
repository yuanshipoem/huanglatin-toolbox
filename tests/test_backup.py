from __future__ import annotations

import json
import os
import time
import zipfile
from pathlib import Path

import pytest

from core.backup import (
    BackupError,
    auto_backup,
    auto_backup_due,
    backup_dir,
    export_backup,
    import_backup,
    inspect_backup,
    list_backups,
)
from core.storage import atomic_write_json


def _seed(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        data_dir / "user_tools.json",
        {
            "version": 2,
            "appName": "黄拉丁工具箱",
            "subtitle": "TOOLS & RESEARCH",
            "settings": {"theme": "cream"},
            "categories": [
                {
                    "id": "my",
                    "name": "我的作品",
                    "icon": "star",
                    "color": "green",
                    "description": "自己开发的小工具",
                    "tools": [
                        {
                            "id": "tool-1",
                            "name": "演示工具",
                            "path": "C:/demo.exe",
                            "description": "演示",
                            "args": "",
                            "icon": None,
                            "placeholder": False,
                        }
                    ],
                }
            ],
        },
    )
    atomic_write_json(
        data_dir / "state.json",
        {
            "ui": {"light_theme": "cream", "show_tips": True},
            "usage": {"tool-1": {"count": 2, "last": 100.0}},
            "history": [{"tool": "tool-1", "ts": 100.0}],
            "sessions": [{"tool": "tool-1", "start": 1.0, "end": 2.0}],
        },
    )
    atomic_write_json(
        data_dir / "hydration.json",
        {
            "version": 1,
            "settings": {"enabled": True, "interval_min": 45, "amount_ml": 250},
            "logs": {"2026-12-15": [{"ts": 100.0, "amount": 250}]},
        },
    )
    atomic_write_json(data_dir / "weather_cache.json", {"city": "北京", "update": "now"})
    atomic_write_json(data_dir / "agent_activity.json", {"version": 1, "segments": [], "events": []})
    atomic_write_json(
        data_dir / "clipboard_history.json",
        {
            "version": 1,
            "items": [
                {"sig": "abc", "text": "敏感内容", "html": "", "source": "测试", "ts": 1.0, "pinned": False}
            ],
        },
    )


def test_export_and_inspect_default_excludes_clipboard(tmp_path: Path):
    data_dir = tmp_path / "data"
    _seed(data_dir)
    target = tmp_path / "my-backup"

    info = export_backup(data_dir, target, include_clipboard=False)

    assert info.path.name == "my-backup.hlbackup"
    assert info.path.is_file()
    assert info.includes_clipboard is False
    assert "clipboard_history.json" not in info.files
    assert info.categories == 1
    assert info.tools == 1
    assert info.launches == 2
    assert info.history == 1
    assert info.drinks == 1
    assert inspect_backup(info.path).includes_clipboard is False


def test_export_can_include_clipboard(tmp_path: Path):
    data_dir = tmp_path / "data"
    _seed(data_dir)

    info = export_backup(data_dir, tmp_path / "with-clip.hlbackup", include_clipboard=True)

    assert info.includes_clipboard is True
    assert "clipboard_history.json" in info.files
    assert info.clipboard_items == 1


def test_overwrite_import_creates_safety_backup_and_keeps_unselected_clipboard(tmp_path: Path):
    data_dir = tmp_path / "data"
    _seed(data_dir)
    backup = export_backup(data_dir, tmp_path / "v1.hlbackup", include_clipboard=True)

    # 改动本机当前数据，模拟之后的一次覆盖导入
    atomic_write_json(data_dir / "state.json", {"ui": {"light_theme": "dark"}, "usage": {}, "history": []})
    atomic_write_json(
        data_dir / "clipboard_history.json",
        {
            "version": 1,
            "items": [{"sig": "new", "text": "新内容", "html": "", "source": "本机", "ts": 2.0, "pinned": False}],
        },
    )
    before_clip = (data_dir / "clipboard_history.json").read_text(encoding="utf-8")

    result = import_backup(data_dir, backup.path, mode="overwrite", restore_clipboard=False)

    assert result.mode == "overwrite"
    assert result.skipped_clipboard is True
    assert result.safety_backup is not None and result.safety_backup.is_file()
    assert "clipboard_history.json" not in result.restored
    restored_state = json.loads((data_dir / "state.json").read_text(encoding="utf-8"))
    assert restored_state["usage"]["tool-1"]["count"] == 2
    # 未选择恢复剪贴板时，本机当前剪贴板历史保持不变
    assert (data_dir / "clipboard_history.json").read_text(encoding="utf-8") == before_clip


def test_merge_import_keeps_local_preferences_and_unions_lists(tmp_path: Path):
    data_dir = tmp_path / "data"
    _seed(data_dir)
    backup = export_backup(data_dir, tmp_path / "v1.hlbackup", include_clipboard=True)

    atomic_write_json(
        data_dir / "user_tools.json",
        {
            "version": 2,
            "appName": "黄拉丁工具箱",
            "subtitle": "TOOLS & RESEARCH",
            "settings": {"theme": "dark"},
            "categories": [
                {
                    "id": "my",
                    "name": "我的作品",
                    "tools": [
                        {
                            "id": "tool-1",
                            "name": "演示工具",
                            "path": "C:/local.exe",
                            "description": "本机改动",
                        }
                    ],
                },
                {
                    "id": "new",
                    "name": "新分类",
                    "tools": [{"id": "tool-2", "name": "新工具", "path": "C:/new.exe"}],
                },
            ],
        },
    )
    atomic_write_json(
        data_dir / "state.json",
        {
            "ui": {"light_theme": "dark", "show_tips": False},
            "usage": {"tool-1": {"count": 5, "last": 200.0}},
            "history": [{"tool": "tool-1", "ts": 200.0}],
            "sessions": [{"tool": "tool-1", "start": 3.0, "end": 4.0}],
        },
    )
    atomic_write_json(
        data_dir / "hydration.json",
        {
            "version": 1,
            "settings": {"enabled": True, "interval_min": 60, "amount_ml": 300},
            "logs": {"2026-12-15": [{"ts": 200.0, "amount": 300}]},
        },
    )
    atomic_write_json(data_dir / "clipboard_history.json", {"version": 1, "items": []})

    result = import_backup(data_dir, backup.path, mode="merge", restore_clipboard=True)

    assert result.mode == "merge"
    merged_catalog = json.loads((data_dir / "user_tools.json").read_text(encoding="utf-8"))
    assert merged_catalog["settings"]["theme"] == "dark"  # 本机设置优先
    assert [c["id"] for c in merged_catalog["categories"]] == ["my", "new"]
    my_tools = merged_catalog["categories"][0]["tools"]
    # 同 id 工具保留本机已有字段，只补充缺失字段
    assert my_tools[0]["path"] == "C:/local.exe"
    assert my_tools[0]["description"] == "本机改动"
    assert merged_catalog["categories"][1]["tools"][0]["id"] == "tool-2"

    merged_state = json.loads((data_dir / "state.json").read_text(encoding="utf-8"))
    assert merged_state["ui"]["light_theme"] == "dark"
    assert merged_state["usage"]["tool-1"]["count"] == 5
    assert len(merged_state["history"]) == 2
    assert len(merged_state["sessions"]) == 2

    merged_hydration = json.loads((data_dir / "hydration.json").read_text(encoding="utf-8"))
    assert merged_hydration["settings"]["interval_min"] == 60
    assert len(merged_hydration["logs"]["2026-12-15"]) == 2

    merged_clipboard = json.loads((data_dir / "clipboard_history.json").read_text(encoding="utf-8"))
    assert len(merged_clipboard["items"]) == 1

    # 天气缓存是机器本地缓存，合并时不应被备份里的旧缓存覆盖
    assert json.loads((data_dir / "weather_cache.json").read_text(encoding="utf-8"))["update"] == "now"


def test_import_restores_clipboard_when_requested(tmp_path: Path):
    data_dir = tmp_path / "data"
    _seed(data_dir)
    backup = export_backup(data_dir, tmp_path / "v1.hlbackup", include_clipboard=True)
    atomic_write_json(data_dir / "clipboard_history.json", {"version": 1, "items": []})

    result = import_backup(data_dir, backup.path, mode="overwrite", restore_clipboard=True)

    assert "clipboard_history.json" in result.restored
    restored = json.loads((data_dir / "clipboard_history.json").read_text(encoding="utf-8"))
    assert restored["items"][0]["text"] == "敏感内容"


def test_tampered_archive_is_rejected(tmp_path: Path):
    data_dir = tmp_path / "data"
    _seed(data_dir)
    backup = export_backup(data_dir, tmp_path / "v1.hlbackup")
    tampered = tmp_path / "tampered.hlbackup"
    with zipfile.ZipFile(backup.path) as src, zipfile.ZipFile(tampered, "w") as dst:
        for item in src.infolist():
            raw = src.read(item.filename)
            if item.filename == "state.json":
                raw = raw.replace(b"100.0", b"999.0")
            dst.writestr(item, raw)

    with pytest.raises(BackupError, match="校验值"):
        inspect_backup(tampered)


def test_unknown_or_malformed_archive_is_rejected(tmp_path: Path):
    not_backup = tmp_path / "not-backup.hlbackup"
    with zipfile.ZipFile(not_backup, "w") as zf:
        zf.writestr("readme.txt", "hello")
    with pytest.raises(BackupError, match="缺少 manifest"):
        inspect_backup(not_backup)

    bad = tmp_path / "bad.hlbackup"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr(
            "manifest.json",
            json.dumps(
                {
                    "format": "huanglatin-toolbox-backup",
                    "version": 1,
                    "files": [{"name": "../escape.json", "size": 2, "sha256": "x"}],
                }
            ),
        )
    with pytest.raises(BackupError, match="未知文件"):
        inspect_backup(bad)


def test_auto_backup_respects_interval_and_retention(tmp_path: Path):
    data_dir = tmp_path / "data"
    _seed(data_dir)
    now = time.time()

    assert auto_backup_due(data_dir, now=now) is True
    first = auto_backup(data_dir, now=now)
    assert first is not None and first.path.is_file()
    assert auto_backup_due(data_dir, now=now) is False
    assert auto_backup(data_dir, now=now) is None

    # 把上一份自动备份改旧，模拟 8 天后再次到期
    old_time = now - 8 * 86400
    os.utime(first.path, (old_time, old_time))
    later = now + 8 * 86400
    assert auto_backup_due(data_dir, now=later) is True
    second = auto_backup(data_dir, now=later)
    assert second is not None

    back_files = list_backups(data_dir)
    assert len(back_files) >= 2
    assert all(p.name.startswith("auto-") for p in back_files)

    # keep=1 时应只保留最新一份自动备份
    os.utime(second.path, (old_time, old_time))
    third_time = later + 8 * 86400
    assert auto_backup_due(data_dir, now=third_time) is True
    auto_backup(data_dir, now=third_time, keep=1)
    remaining = list_backups(data_dir)
    assert len(remaining) == 1
    assert remaining[0].name.startswith("auto-")


def test_export_without_any_user_data_raises(tmp_path: Path):
    with pytest.raises(BackupError, match="没有可以备份"):
        export_backup(tmp_path / "empty", tmp_path / "x.hlbackup")
