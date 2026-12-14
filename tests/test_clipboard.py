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
    store.record("first", "", "")
    store.record("second", "", "")
    store.record("third", "", "")
    store.record("fourth", "", "")
    store.flush()

    assert [it["text"] for it in store.items] == ["fourth", "third", "second"]
    assert store.record("fourth", "", "") is None
    assert len(store.items) == 3

    store.record("fifth", "", "")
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
    store.record("A", "", "")
    store.record("B", "", "")
    store.record("C", "", "")

    assert store.toggle_pin(2) is True  # A
    assert [it["text"] for it in store.items] == ["A", "C", "B"]
    assert store.pinned_count() == 1

    store.record("D", "", "")
    store.record("E", "", "")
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
    store.record("第一段", "", "")
    store.flush()
    store.record("第二段", "", "")
    store.flush()
    assert (tmp_path / "clipboard_history.json.bak").exists()
    (tmp_path / "clipboard_history.json.tmp").write_text("{}", encoding="utf-8")

    store.clear()

    assert store.items == []
    assert not path.with_name(path.name + ".bak").exists()
    assert not path.with_name(path.name + ".tmp").exists()
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["items"] == []
    assert ClipboardStore(path).items == []


@pytest.mark.parametrize("source", ["", "Code"])
def test_empty_and_large_paste_sanity(qapp, tmp_path: Path, source: str):
    store = _store(tmp_path)
    store.record("   ", "", source)
    assert store.items == []
    store.record("hello", "", source)
    assert store.items[0]["source"] == source
