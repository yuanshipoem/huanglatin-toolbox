from __future__ import annotations

import pytest

from tools.one_click_release import (
    bump_patch,
    read_version,
    render_version,
    resolve_remote,
    write_version,
)


def test_bump_patch():
    assert bump_patch("1.4.1") == "1.4.2"
    assert bump_patch("2.0.9") == "2.0.10"
    with pytest.raises(ValueError):
        bump_patch("1.2")


def test_read_and_write_version_preserves_crlf(tmp_path):
    models = tmp_path / "models.py"
    models.write_bytes(b'# head\r\nAPP_VERSION = "1.4.1"\r\n# tail\r\n')
    assert read_version(models) == "1.4.1"
    write_version("1.4.2", models)
    raw = models.read_bytes()
    assert b'APP_VERSION = "1.4.2"\r\n' in raw
    assert raw.count(b"\r\n") == 3
    assert b"\n" not in raw.replace(b"\r\n", b"")


def test_render_version_rejects_missing_line():
    with pytest.raises(RuntimeError):
        render_version("# no version here\n", "1.4.2")


def test_resolve_remote_uses_existing_or_default():
    assert resolve_remote("https://example.com/a/b.git") == "https://example.com/a/b.git"
    assert resolve_remote("") == "https://github.com/yuanshipoem/huanglatin-toolbox.git"
    assert resolve_remote(None) == "https://github.com/yuanshipoem/huanglatin-toolbox.git"
