from __future__ import annotations

from pathlib import Path

import pytest

from core.sprite import (
    SpriteStorageError,
    SpriteTracker,
    reset_progress_file,
    sprite_file_for_data_dir,
    sprite_recovery_marker,
)


def test_corrupt_sprite_is_quarantined_read_only_and_kept_after_restart(tmp_path: Path):
    path = sprite_file_for_data_dir(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    original = b'{"version": 3, "total_xp": 987, "achievements": {"first": "2026-01-01"'
    path.write_bytes(original)

    tracker = SpriteTracker(path)
    first = tracker.snapshot(now=1_700_000_000.0)
    assert tracker.read_only is True
    assert "无法读取" in first["storage_warning"]
    assert "另存为" in first["storage_warning"]
    saved = list(path.parent.glob("sprite.corrupt-*.json"))
    assert len(saved) == 1 and saved[0].read_bytes() == original
    assert not path.exists()
    # 继续运行、反复取快照和扫描都不能凭空写出“新用户”账本。
    tracker.snapshot(now=1_700_000_030.0)
    tracker.snapshot(now=1_700_000_060.0)
    with pytest.raises(SpriteStorageError):
        tracker.scan([], now=1_700_000_090.0)
    assert not path.exists()
    assert not path.with_name(path.name + ".bak").exists()

    # 重启后，旁路标记继续阻止默认进度创建；原始损坏文件也不会被清理。
    restarted = SpriteTracker(path)
    again = restarted.snapshot(now=1_700_000_120.0)
    assert restarted.read_only is True
    assert saved[0].name in again["storage_warning"]
    assert not path.exists()
    assert saved[0].read_bytes() == original


def test_valid_sprite_restore_clears_recovery_lock_and_reset_discards_marker(tmp_path: Path):
    path = sprite_file_for_data_dir(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    original = '{"version": 3, "total_xp": 42'
    path.write_text(original, encoding="utf-8")
    locked = SpriteTracker(path)
    locked.snapshot(now=1_700_000_000.0)
    marker = sprite_recovery_marker(path)
    assert marker.exists() and locked.read_only

    # 用户从备份恢复有效账本后，同路径下一次读取自动回到可写状态。
    valid_path = tmp_path / "valid-sprite.json"
    SpriteTracker(valid_path).scan([], now=1_700_000_005.0)
    path.write_bytes(valid_path.read_bytes())
    restored = SpriteTracker(path)
    snap = restored.snapshot(now=1_700_000_010.0)
    assert restored.read_only is False and not snap["storage_warning"]
    assert not marker.exists()
    assert restored.scan([], now=1_700_000_020.0)["total_xp"] == 0

    # 明确执行“重置成长”时清掉只读保护，之后才允许从默认值重新开始。
    path.unlink()
    marker.write_text('{"message": "损坏保护"}', encoding="utf-8")
    reset_progress_file(path)
    assert not marker.exists()
    fresh = SpriteTracker(path)
    assert fresh.scan([], now=1_700_000_030.0)["total_xp"] == 0
    assert fresh.read_only is False
