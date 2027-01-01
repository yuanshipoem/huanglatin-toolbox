from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from core.clipboard import (
    HISTORY_TTL_DAYS,
    MAX_HTML_BYTES,
    MAX_TEXT_BYTES,
    ClipboardStore,
)


def _store(tmp_path: Path, max_items: int = 100) -> ClipboardStore:
    return ClipboardStore(tmp_path / "clipboard_history.json", max_items=max_items)


def test_record_newest_first_dedup_and_limit(qapp, tmp_path: Path):
    store = _store(tmp_path, max_items=3)
    store.record("first", "", "记事本")
    store.record("second", "", "记事本")
    store.record("third", "", "记事本")
    store.record("fourth", "", "记事本")
    store.flush()

    assert [it["text"] for it in store.items] == ["fourth", "third", "second"]
    assert store.record("fourth", "", "记事本") is None
    assert len(store.items) == 3

    store.record("fifth", "", "记事本")
    assert [it["text"] for it in store.items] == ["fifth", "fourth", "third"]


def test_excluded_source_and_truncation(qapp, tmp_path: Path):
    store = _store(tmp_path)
    store.record("secret", "", "1Password 8 - 主密码")
    assert store.items == []

    long_text = "汉" * ((MAX_TEXT_BYTES // 3) + 100)
    long_html = "<p>" + ("x" * (MAX_HTML_BYTES + 50)) + "</p>"
    store.record(long_text, long_html, "记事本")
    item = store.items[0]
    assert len(item["text"].encode("utf-8")) <= MAX_TEXT_BYTES
    assert item["html"] == ""
    assert item["truncated"] is True


def test_pin_moves_to_top_persists_and_survives_limits(qapp, tmp_path: Path):
    store = _store(tmp_path, max_items=3)
    store.record("A", "", "记事本")
    store.record("B", "", "记事本")
    store.record("C", "", "记事本")

    assert store.toggle_pin(2) is True  # A
    assert [it["text"] for it in store.items] == ["A", "C", "B"]
    assert store.pinned_count() == 1

    store.record("D", "", "记事本")
    store.record("E", "", "记事本")
    assert [it["text"] for it in store.items] == ["A", "E", "D"]
    assert store.pinned_count() == 1
    store.flush()

    reloaded = _store(tmp_path, max_items=3)
    assert [it["text"] for it in reloaded.items] == ["A", "E", "D"]
    assert reloaded.items[0]["pinned"] is True


def test_expired_items_are_dropped_but_pinned_survive(qapp, tmp_path: Path):
    path = tmp_path / "clipboard_history.json"
    old = time.time() - (HISTORY_TTL_DAYS + 2) * 86400
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "items": [
                    {"text": "old", "ts": old, "pinned": False},
                    {"text": "keep", "ts": old, "pinned": True},
                    {"text": "fresh", "ts": time.time(), "pinned": False},
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    store = ClipboardStore(path)
    assert [it["text"] for it in store.items] == ["keep", "fresh"]
    assert store.items[0]["pinned"] is True


def test_clear_removes_plaintext_backups(qapp, tmp_path: Path):
    path = tmp_path / "clipboard_history.json"
    store = ClipboardStore(path)
    store.record("第一段", "", "记事本")
    store.flush()
    store.record("第二段", "", "记事本")
    store.flush()
    # 新保存不再轮转出明文 .bak；即使用户目录里留有旧版本备份，清空也会删掉。
    assert not (tmp_path / "clipboard_history.json.bak").exists()
    (tmp_path / "clipboard_history.json.bak").write_text("old", encoding="utf-8")
    (tmp_path / "clipboard_history.json.tmp").write_text("{}", encoding="utf-8")

    store.clear()

    assert store.items == []
    assert not path.with_name(path.name + ".bak").exists()
    assert not path.with_name(path.name + ".tmp").exists()
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["items"] == []
    assert ClipboardStore(path).items == []


@pytest.mark.parametrize("source", ["Code"])
def test_empty_and_large_paste_sanity(qapp, tmp_path: Path, source: str):
    store = _store(tmp_path)
    store.record("   ", "", source)
    assert store.items == []
    store.record("hello", "", source)
    assert store.items[0]["source"] == source


def _png_bytes(width: int = 4, height: int = 4) -> bytes:
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QColor, QImage

    image = QImage(width, height, QImage.Format_ARGB32)
    image.fill(QColor("#f2b632"))
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    assert image.save(buf, "PNG")
    return bytes(buf.data())


def test_image_clipboard_off_by_default_and_skips_when_disabled(qapp, tmp_path: Path):
    store = _store(tmp_path)
    data = _png_bytes()
    assert store.images_enabled is False
    assert store.record_image(data, 4, 4, "截图") is False
    assert store.items == []
    assert "未开启" in (store.last_skip_reason or "")


def test_image_clipboard_limit_enabled_persist_and_remove(qapp, tmp_path: Path):
    path = tmp_path / "clipboard_history.json"
    store = ClipboardStore(path, images_enabled=True, image_max_kb=512)
    data = _png_bytes()
    # 超过 512KB 的图片直接跳过，不落盘。
    assert store.record_image(b"x" * (512 * 1024 + 1), 1, 1, "截图") is False
    assert "上限" in (store.last_skip_reason or "")

    assert store.record_image(data, 4, 4, "截图工具") is True
    assert store.items[0]["kind"] == "image"
    assert store.items[0]["width"] == 4 and store.items[0]["height"] == 4
    image_file = store.image_path(store.items[0])
    assert image_file is not None and image_file.is_file()
    store.flush()

    reloaded = ClipboardStore(path, images_enabled=True)
    assert reloaded.items and reloaded.items[0]["kind"] == "image"
    assert reloaded.image_path(reloaded.items[0]) == image_file

    assert reloaded.remove(0) is True
    assert reloaded.items == []
    assert not image_file.exists()
    assert not path.with_name(path.name + ".bak").exists()


def test_copy_sensitive_writes_clipboard_without_changing_history(qapp, tmp_path: Path):
    path = tmp_path / "clipboard_history.json"
    store = ClipboardStore(path)
    store.record("普通内容", "", "记事本")
    store.flush()
    before = path.read_bytes()

    assert store.copy_sensitive("  654321  ") is True
    assert qapp.clipboard().text() == "654321"
    assert [item["text"] for item in store.items] == ["普通内容"]
    assert store._dirty is False
    assert store.copy_sensitive("   ") is False
    store.flush()
    assert path.read_bytes() == before


def test_excluded_content_stays_blocked_after_foreground_changes(qapp, tmp_path: Path):
    """F01：密码管理器复制 → 工具箱粘贴面板成为前台，同一内容也不能再入账。"""
    store = _store(tmp_path)
    store.record("secret-token", "", "1Password 8 - 主密码")
    assert store.items == []
    store.record("secret-token", "", "黄拉丁工具箱 · 粘贴面板")
    assert store.items == []
    store.record("secret-token", "", "")
    assert store.items == []
    # 真正换了新内容，才解除内存里的拦截；拦截指纹本身不落盘。
    store.record("公开的下一段", "", "记事本")
    assert [it["text"] for it in store.items] == ["公开的下一段"]


def test_unknown_source_and_excluded_image_fail_closed(qapp, tmp_path: Path):
    store = ClipboardStore(tmp_path / "clipboard_history.json", images_enabled=True)
    store.record("source unknown", "", "")
    assert store.items == []
    image = _png_bytes()
    assert store.record_image(image, 4, 4, "") is False
    assert store.record_image(image, 4, 4, "1Password 浏览器扩展") is False
    assert store.record_image(image, 4, 4, "黄拉丁工具箱 · 粘贴面板") is False
    assert store.items == []


def test_automatic_cleanup_and_startup_leave_no_plaintext_backups(qapp, tmp_path: Path):
    """F03：过期/超限后主文件与 .bak/.tmp 都不应残留旧明文。"""
    path = tmp_path / "clipboard_history.json"
    store = ClipboardStore(path, max_items=2)
    legacy_bak = path.with_name(path.name + ".bak")
    legacy_bak.write_text('{"old": "遗留明文"}', encoding="utf-8")
    store = ClipboardStore(path, max_items=2)
    assert not legacy_bak.exists()

    store.record("sentinel-old", "", "记事本")
    store.flush()
    store.record("第二个", "", "记事本")
    store.flush()
    store.record("第三个", "", "记事本")  # 超限淘汰 sentinel-old
    store.flush()
    assert all("sentinel-old" not in it["text"] for it in store.items)
    for name in (path.name, path.name + ".bak", path.name + ".tmp"):
        sibling = path.with_name(name)
        assert not sibling.exists() or "sentinel-old" not in sibling.read_text(encoding="utf-8")
    # 即使手动伪造出旧备份，下一次正常保存也会清掉它。
    legacy_bak.write_text('{"old": "sentinel-old"}', encoding="utf-8")
    store.record("第四个", "", "记事本")
    store.flush()
    assert not legacy_bak.exists()
