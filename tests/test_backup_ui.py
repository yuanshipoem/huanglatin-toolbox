from __future__ import annotations

import json
from pathlib import Path

from core.backup import export_backup
from core.storage import atomic_write_json
from ui.settings_dialogs import AppSettingsDialog, BackupImportDialog
from ui.theme import Theme


def _info_with_clipboard(tmp_path: Path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    atomic_write_json(
        data_dir / "user_tools.json",
        {"version": 2, "appName": "黄拉丁工具箱", "subtitle": "", "categories": []},
    )
    atomic_write_json(data_dir / "state.json", {"ui": {}, "usage": {}, "history": []})
    atomic_write_json(
        data_dir / "clipboard_history.json",
        {
            "version": 1,
            "items": [
                {"sig": "a", "text": "剪贴板内容", "html": "", "source": "测试", "ts": 1.0, "pinned": False}
            ],
        },
    )
    info = export_backup(data_dir, tmp_path / "backup.hlbackup", include_clipboard=True)
    return info


def _info_without_clipboard(tmp_path: Path):
    data_dir = tmp_path / "data2"
    data_dir.mkdir()
    atomic_write_json(
        data_dir / "user_tools.json",
        {"version": 2, "appName": "黄拉丁工具箱", "subtitle": "", "categories": []},
    )
    atomic_write_json(data_dir / "state.json", {"ui": {}, "usage": {}, "history": []})
    return export_backup(data_dir, tmp_path / "backup2.hlbackup", include_clipboard=False)


def test_backup_import_dialog_shows_clipboard_choice_and_returns_choice(qapp, tmp_path: Path):
    info = _info_with_clipboard(tmp_path)
    dialog = BackupImportDialog(info)
    assert dialog.clip_check is not None
    dialog.clip_check.setChecked(True)
    dialog._choose("overwrite")
    assert dialog.mode == "overwrite"
    assert dialog.restore_clipboard is True


def test_backup_import_dialog_hides_clipboard_without_sensitive_data(qapp, tmp_path: Path):
    info = _info_without_clipboard(tmp_path)
    dialog = BackupImportDialog(info)
    assert dialog.clip_check is None
    dialog._choose("merge")
    assert dialog.mode == "merge"
    assert dialog.restore_clipboard is False


def test_settings_backup_actions_use_callbacks_and_handle_restart(qapp):
    calls = {"backup": [], "import": 0, "open": 0}

    def on_backup(include_clipboard):
        calls["backup"].append(include_clipboard)
        return True, "已备份到 demo.hlbackup（1.2 KB，2 个文件）"

    def on_import():
        calls["import"] += 1
        return True, "已覆盖导入 2 个文件，正在重新打开工具箱…", True

    dialog = AppSettingsDialog(
        "黄拉丁工具箱",
        "TOOLS & RESEARCH",
        ui={},
        stats={},
        on_backup=on_backup,
        on_import_backup=on_import,
        on_open_backups=lambda: calls.__setitem__("open", calls["open"] + 1),
        backup_status="还没有备份。",
    )
    dialog.tab_bar.set_current(3, emit=True)
    assert dialog.backup_status_label.text() == "还没有备份。"

    dialog.backup_clip_check.setChecked(True)
    dialog.backup_button.click()
    assert calls["backup"] == [True]
    assert "已备份到" in dialog.backup_status_label.text()

    dialog.import_backup_button.click()
    assert calls["import"] == 1
    assert dialog.import_restart_requested is True
    assert "已覆盖导入" in dialog.import_restart_message


def test_backup_export_roundtrip_from_ui_status_data(qapp, tmp_path: Path):
    info = _info_with_clipboard(tmp_path)
    assert info.includes_clipboard is True
    assert info.clipboard_items == 1
    # 再次读取磁盘上的备份摘要，确保界面能得到稳定的信息
    from core.backup import inspect_backup

    again = inspect_backup(info.path)
    assert again.includes_clipboard is True
    assert again.clipboard_items == 1
    assert again.files == info.files


def test_backup_import_dialog_has_no_clipboard_checkbox_when_empty(qapp, tmp_path: Path):
    info = _info_without_clipboard(tmp_path)
    dialog = BackupImportDialog(info)
    assert dialog.clip_check is None
    assert dialog.mode == "merge"
