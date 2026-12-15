from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.update import (
    UpdateInfo,
    check_for_update,
    is_newer,
    parse_manifest,
    parse_version,
    resolve_update_url,
)


def test_version_parsing_and_compare():
    assert parse_version("v1.4.1") == (1, 4, 1)
    assert parse_version("1.4-beta") == (1, 4)
    assert is_newer("1.5", "1.4.9")
    assert is_newer("v1.4.1", "1.4")
    assert not is_newer("1.4.0", "1.4")
    assert not is_newer("1.4.1", "1.4.1")
    with pytest.raises(ValueError):
        parse_version("beta")


def test_resolve_update_url_priority(monkeypatch):
    assert resolve_update_url(" https://a.example/manifest.json ", env={}) == "https://a.example/manifest.json"
    assert resolve_update_url(env={"HUANGLATIN_UPDATE_URL": " https://env.example/update.json "}) == "https://env.example/update.json"
    # 正式版在 core/update.py 里配置了默认更新源；没有默认源时仍应返回空串。
    monkeypatch.setattr("core.update.UPDATE_MANIFEST_URL", "")
    assert resolve_update_url(env={}) == ""


def test_parse_manifest_simple_and_github():
    info = parse_manifest(
        {"version": "1.5.0", "url": "https://example.com/download", "notes": "修复若干问题"},
        "1.4.1",
    )
    assert info.status == "available"
    assert info.has_update
    assert info.latest == "1.5.0"
    assert info.url == "https://example.com/download"
    assert info.notes == "修复若干问题"

    latest = parse_manifest(
        {"tag_name": "v1.4.1", "html_url": "https://github.com/a/b/releases/tag/v1.4.1", "body": "notes"},
        "1.4.1",
    )
    assert latest.status == "latest"
    assert not latest.has_update
    assert latest.latest == "1.4.1"


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {},
        {"version": "1.5.0"},
        {"version": "1.5.0", "url": "http://insecure.example/x.exe"},
        {"version": "nope", "url": "https://example.com/x"},
    ],
)
def test_parse_manifest_rejects_bad_payload(payload):
    with pytest.raises(ValueError):
        parse_manifest(payload, "1.4.1")


class _FakeResponse:
    def __init__(self, payload: object | bytes, status: int = 200):
        if not isinstance(payload, (bytes, bytearray)):
            payload = json.dumps(payload).encode("utf-8")
        self._raw = bytes(payload)
        self.status = status

    def read(self, limit: int = -1) -> bytes:
        return self._raw if limit is None or limit < 0 else self._raw[:limit]

    def close(self) -> None:
        pass


def test_check_for_update_success_and_errors(monkeypatch):
    seen = {}

    def opener(request, timeout):
        seen["url"] = request.full_url
        seen["timeout"] = timeout
        return _FakeResponse({"version": "1.5.0", "url": "https://example.com/dl", "notes": "新"})

    info = check_for_update("1.4.1", "https://example.com/update.json", opener=opener, timeout=3)
    assert info.status == "available"
    assert seen == {"url": "https://example.com/update.json", "timeout": 3}

    def bad_opener(request, timeout):
        raise OSError("网络不可用")

    failed = check_for_update("1.4.1", "https://example.com/update.json", opener=bad_opener)
    assert failed.status == "error"
    assert "网络不可用" in failed.message

    monkeypatch.setattr("core.update.UPDATE_MANIFEST_URL", "")
    no_source = check_for_update("1.4.1", env={})
    assert no_source.status == "no-source"


def test_check_for_update_rejects_non_200_and_oversize():
    info = check_for_update(
        "1.4.1",
        "https://example.com/update.json",
        opener=lambda request, timeout: _FakeResponse({}, status=404),
    )
    assert info.status == "error"

    huge = b"x" * (128 * 1024 + 1)
    info = check_for_update(
        "1.4.1",
        "https://example.com/update.json",
        opener=lambda request, timeout: _FakeResponse(huge),
    )
    assert info.status == "error"


def test_make_update_manifest(tmp_path: Path):
    from tools.make_update_manifest import build_manifest, main

    data = build_manifest("v1.4.2", "https://example.com/Setup.exe", "说明")
    assert data == {"version": "1.4.2", "url": "https://example.com/Setup.exe", "notes": "说明"}

    out = tmp_path / "update.json"
    assert main([
        "--version", "1.4.2",
        "--url", "https://example.com/Setup.exe",
        "--notes", "修复",
        "--output", str(out),
    ]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["version"] == "1.4.2"

    assert main([
        "--version", "1.4.2",
        "--url", "http://example.com/Setup.exe",
        "--output", str(out),
    ]) == 2


def test_version_info_generation(tmp_path: Path):
    from tools.version_info import render_version_info, write_version_info

    text = render_version_info("1.4.1")
    assert "filevers=(1, 4, 1, 0)" in text
    assert "FileVersion" in text and "1.4.1.0" in text
    path = write_version_info(tmp_path / "version_info.txt", "1.4.1")
    assert path.read_text(encoding="utf-8") == text


def test_build_release_dry_run(capsys):
    from tools.build_release import main

    assert main(["--dry-run"]) == 0
    output = capsys.readouterr().out
    assert "发布 dry-run" in output
    assert "dry-run 通过" in output


def test_parse_manifest_exposes_installer_download():
    info = parse_manifest(
        {
            "version": "1.5.0",
            "url": "https://example.com/Setup-1.5.0.exe",
            "notes": "修复",
        },
        "1.4.1",
    )
    assert info.download_url == "https://example.com/Setup-1.5.0.exe"
    assert info.download_name == "Setup-1.5.0.exe"
    assert info.has_installer

    github = parse_manifest(
        {
            "tag_name": "v1.5.0",
            "url": "https://api.github.com/repos/a/b/releases/1",
            "html_url": "https://github.com/a/b/releases/tag/v1.5.0",
            "assets": [
                {"name": "notes.zip", "browser_download_url": "https://example.com/notes.zip"},
                {
                    "name": "HuangLatinToolbox-Setup-1.5.0.exe",
                    "browser_download_url": "https://example.com/HuangLatinToolbox-Setup-1.5.0.exe",
                },
            ],
        },
        "1.4.1",
    )
    assert github.status == "available"
    assert github.url == "https://github.com/a/b/releases/tag/v1.5.0"
    assert github.download_url == "https://example.com/HuangLatinToolbox-Setup-1.5.0.exe"
    assert github.download_name == "HuangLatinToolbox-Setup-1.5.0.exe"


def test_about_dialog_shows_update_available(qapp):
    from ui.settings_dialogs import AboutDialog
    from ui.theme import Theme

    Theme.apply_settings({})
    dialog = AboutDialog("黄拉丁工具箱", "TOOLS & RESEARCH", 6, 14)
    dialog._apply_update_info(
        UpdateInfo(
            status="available",
            current="1.4.1",
            latest="1.5.0",
            url="https://example.com/releases/1.5.0",
            notes="新版本说明",
            message="发现新版本 1.5.0",
        )
    )
    assert dialog.update_button.text() == "打开发布页"
    assert dialog._update_download_url == "https://example.com/releases/1.5.0"
    assert "1.5.0" in dialog.update_status.toolTip()
    dialog.done(0)


def test_update_service_timeout_reports_once(qapp):
    from ui.update_service import UpdateService

    service = UpdateService()
    seen = []
    service.checked.connect(seen.append)

    class FakeReply:
        def abort(self):
            service._on_finished()

        def deleteLater(self):
            pass

    service._reply = FakeReply()
    service._on_timeout()
    assert len(seen) == 1
    assert seen[0].status == "error"
    assert "超时" in seen[0].message
    assert service.busy is False


def test_about_dialog_offers_installer_download(qapp):
    from ui.settings_dialogs import AboutDialog
    from ui.theme import Theme

    Theme.apply_settings({})
    dialog = AboutDialog("黄拉丁工具箱", "TOOLS & RESEARCH", 6, 14)
    dialog._apply_update_info(
        UpdateInfo(
            status="available",
            current="1.4.1",
            latest="1.5.0",
            url="https://github.com/a/b/releases/tag/v1.5.0",
            notes="新版本说明",
            message="发现新版本 1.5.0",
            download_url="https://example.com/HuangLatinToolbox-Setup-1.5.0.exe",
            download_name="HuangLatinToolbox-Setup-1.5.0.exe",
        )
    )
    assert dialog.update_button.text() == "下载并安装"
    assert dialog._update_installer_url == "https://example.com/HuangLatinToolbox-Setup-1.5.0.exe"
    assert dialog._update_download_url == "https://github.com/a/b/releases/tag/v1.5.0"
    assert "1.5.0" in dialog.update_status.toolTip()
    dialog.done(0)


def test_build_release_redacts_signing_password():
    from tools.build_release import _redact_command

    shown = _redact_command(
        ["signtool", "sign", "/fd", "SHA256", "/f", "cert.pfx", "/p", "secret-pass", "app.exe"]
    )
    assert "/p ***" in shown
    assert "secret-pass" not in shown

