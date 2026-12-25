from __future__ import annotations

import json
import hashlib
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
    assert dialog.update_button.text() == "下载更新"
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


def _fake_release_artifacts(tmp_path: Path):
    from tools.make_update_manifest import build_manifest

    version = "1.5.6"
    payload = b"fake-signed-installer-" * 100
    installer = tmp_path / f"HuangLatinToolbox-Setup-{version}.exe"
    installer.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    checksums = tmp_path / "SHA256SUMS.txt"
    checksums.write_text(
        f"{digest}  {installer.name}\n{'0' * 64}  黄拉丁工具箱.exe\n", encoding="utf-8"
    )
    url = f"https://github.com/example/repo/releases/download/v{version}/{installer.name}"
    manifest = tmp_path / "update.json"
    manifest.write_text(json.dumps(build_manifest(version, url, "修复"), ensure_ascii=False), encoding="utf-8")
    return manifest, installer, checksums, digest


def test_manifest_for_installer_adds_and_verifies_integrity_fields(tmp_path: Path, capsys):
    from tools.make_update_manifest import manifest_for_installer
    from tools.verify_update_manifest import main as verify_main

    manifest, installer, checksums, digest = _fake_release_artifacts(tmp_path)
    base = json.loads(manifest.read_text(encoding="utf-8"))
    assert "sha256" not in base and "download_size" not in base

    manifest_for_installer(manifest, installer, checksums)
    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert data["version"] == "1.5.6"
    assert data["sha256"] == digest
    assert data["download_size"] == installer.stat().st_size
    assert data["checksum_url"] == ""

    info = parse_manifest(data, "1.5.5")
    assert info.status == "available"
    # 兼容清单用于旧安装包手动下载；未签名字段不能成为自更新安装包的信任依据。
    assert info.schema == 0 and info.signed is False
    assert info.download_size == 0 and info.download_sha256 == ""
    assert info.can_self_update is False
    assert verify_main(["--manifest", str(manifest), "--installer", str(installer),
                        "--checksums", str(checksums)]) == 0
    assert "更新清单校验通过" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("sha256", "0" * 64, "SHA-256"),
        ("download_size", 1, "大小"),
        ("download_size", None, "大小"),
    ],
)
def test_verify_release_manifest_rejects_wrong_integrity_fields(
    tmp_path: Path, field, value, message
):
    from tools.make_update_manifest import manifest_for_installer, verify_release_manifest
    from ui.update_download import UpdateFileError

    manifest, installer, checksums, _digest = _fake_release_artifacts(tmp_path)
    manifest_for_installer(manifest, installer, checksums)
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data[field] = value
    manifest.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(UpdateFileError, match=message):
        verify_release_manifest(manifest, installer, checksums)


def test_manifest_for_installer_refuses_checksum_mismatch_without_writing(tmp_path: Path):
    from tools.make_update_manifest import manifest_for_installer
    from ui.update_download import UpdateFileError

    manifest, installer, checksums, _digest = _fake_release_artifacts(tmp_path)
    original = manifest.read_text(encoding="utf-8")
    checksums.write_text(f"{'1' * 64}  {installer.name}\n", encoding="utf-8")
    with pytest.raises(UpdateFileError, match="SHA256SUMS"):
        manifest_for_installer(manifest, installer, checksums)
    assert manifest.read_text(encoding="utf-8") == original


def test_release_workflow_builds_signed_manifest_and_verifies_release_assets():
    workflow = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "release.yml").read_text(
        encoding="utf-8"
    )
    steps = [
        "Run tests and UI smoke",
        "Build release",
        "Verify signed update manifest",
        "Upload build artifacts",
        "Create GitHub release",
    ]
    positions = [workflow.index(f"- name: {step}") for step in steps]
    assert positions == sorted(positions)
    assert "python tools/verify_update_manifest.py --manifest dist/update-manifest.json --asset dist/HuangLatinToolbox.exe" in workflow
    assert "HUANGLATIN_UPDATE_SIGNING_KEY" in workflow
    assert "--require-update-signing" in workflow
    assert "Generate update manifest" not in workflow
    assert "dist/update-manifest.json" in workflow
    assert "dist/HuangLatinToolbox.exe" in workflow
