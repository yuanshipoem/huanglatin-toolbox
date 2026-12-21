import hashlib
import io
import json
import threading
from dataclasses import asdict
from pathlib import Path

import pytest

from core.update import UpdateInfo, checksum_for_file, parse_manifest
from ui.update_download import (
    InstallerDownload, UpdateCancelled, UpdateFileError, check_expected,
    fetch_release_proof, launch_after_exit, proof_report, stage_installer,
    update_expected, validate_installer,
)

RELEASE = "https://github.com/yuanshipoem/huanglatin-toolbox/releases/download/v9.9.9"
NAME = "HuangLatinToolbox-Setup-9.9.9.exe"
PAYLOAD = b"MSupposedToBeASignedInstaller" * 500 + b"end"
HASH = hashlib.sha256(PAYLOAD).hexdigest()
SUMS = (HASH + "  " + NAME + "\n").encode()


def meta(**updates):
    return {
        "current": "1.9.0", "latest": "9.9.9", "download_url": f"{RELEASE}/{NAME}",
        "download_name": NAME, "download_size": len(PAYLOAD), "download_sha256": HASH,
        "checksum_url": f"{RELEASE}/SHA256SUMS.txt", **updates,
    }


class Network:
    def __init__(self, body=PAYLOAD, *, truncate_at=None, redirect_to=None, progress_limit=None):
        self.body = body
        self.truncate_at = truncate_at
        self.redirect_to = redirect_to
        self.progress_limit = progress_limit
        self.requests = []

    def __call__(self, req, *, timeout):
        headers = dict(req.header_items())
        headers["Url"] = req.full_url
        self.requests.append(headers)
        url = req.full_url
        if url.endswith("/SHA256SUMS.txt"):
            return Reply(url, SUMS if self.body is PAYLOAD else (hashlib.sha256(self.body).hexdigest() + "  " + NAME + "\n").encode())
        offset = int(req.get_header("Range", "bytes=0-").split("=")[1].split("-")[0])
        if self.redirect_to:
            return Reply(self.redirect_to, self.body[offset:], headers={"Content-Length": str(len(self.body) - offset)})
        if self.truncate_at:
            data = self.body[offset:self.truncate_at]
            self.truncate_at = None
        else:
            data = self.body[offset:]
        return Reply(url, data, range_offset=offset)


class Reply(io.BytesIO):
    def __init__(self, url, body, *, range_offset=0, headers=None):
        super().__init__(body)
        self._url = url
        self.headers = headers if headers is not None else {"Content-Length": str(len(body))}
        if range_offset:
            self.status = 206
            self.headers["Content-Range"] = f"bytes {range_offset}-{range_offset + len(body) - 1}/{len(PAYLOAD)}"
        else:
            self.status = 200

    def geturl(self):
        return self._url


@pytest.fixture(autouse=True)
def current_version(monkeypatch):
    monkeypatch.setattr("ui.update_download.APP_VERSION", "1.9.0")


def test_sha256sum_exact_name_and_digest():
    assert checksum_for_file(SUMS.decode(), NAME) == HASH
    assert checksum_for_file("bad " + NAME, NAME) == ""
    assert checksum_for_file(SUMS.decode(), "another.exe") == ""
    assert checksum_for_file(SUMS.decode(), "../" + NAME) == ""


def test_legacy_manifest_parser_preserves_download_and_no_downgrade():
    data = parse_manifest({"version": "9.9.9", "url": f"{RELEASE}/{NAME}", "notes": "兼容旧发布"},
                          "1.9.0")
    assert data.download_sha256 == ""
    assert update_expected(asdict(data))["download_name"] == NAME
    checksum = parse_manifest({"version": "9.9.9", "url": f"{RELEASE}/{NAME}",
                               "checksum_url": "https://example.com/bad", "sha256": "0" * 64}, "0")
    assert checksum.download_sha256 == "" and checksum.download_sha256_url == ""
    assert parse_manifest({"version": "1.1.0", "url": "https://example.com/one.exe"},
                          "1.9.0").status == "latest"


def test_download_saved_to_unique_dir_and_checked(tmp_path):
    network = Network()
    d = InstallerDownload(tmp_path / "v999", meta(), opener=network)
    events = []
    result = d.run(lambda got, total: events.append((got, total)), threading.Event())
    assert result.read_bytes() == PAYLOAD
    assert events[-1] == (len(PAYLOAD), len(PAYLOAD))
    assert d.accept_existing(HASH)
    assert any("SHA256SUMS" in req["Url"] for req in network.requests)
    report = proof_report(d.meta, HASH)
    assert report["verified"] == "sha256-and-size"
    assert report["authenticode"] == "not-checked"


def test_async_cancel_pause_resume_exact_range(tmp_path):
    network = Network(truncate_at=2048)
    d = InstallerDownload(tmp_path / "pause", meta(), opener=network)
    with pytest.raises(UpdateFileError, match="连接提前结束"):
        d.run(lambda got, total: None, threading.Event())
    assert d.part.stat().st_size == 2048 and not d.path.exists()
    resumed = d.run(lambda got, total: None, threading.Event())
    assert resumed.read_bytes() == PAYLOAD
    assert any(req.get("Range") == "bytes=2048-" for req in network.requests)
    stop = threading.Event()
    stop.set()
    with pytest.raises(UpdateCancelled):
        InstallerDownload(tmp_path / "cancel", meta(), opener=network).run(lambda *args: None, stop)


def test_tampered_size_and_wrong_hash_do_not_produce_exe(tmp_path):
    d = InstallerDownload(tmp_path / "wrong", meta(download_sha256="42" * 32), opener=Network())
    with pytest.raises(UpdateFileError, match="摘要不一致"):
        d.run(lambda _got, _total: None, threading.Event())
    assert not d.path.exists()
    d = InstallerDownload(tmp_path / "size", meta(download_size=len(PAYLOAD) + 1), opener=Network())
    with pytest.raises(UpdateFileError):
        d.run(lambda *_: None, threading.Event())
    assert not d.path.exists()


def test_redirect_and_wrong_version(tmp_path):
    d = InstallerDownload(tmp_path / "redirect", meta(), opener=Network(redirect_to="http://example.com/payload.exe"))
    with pytest.raises(UpdateFileError, match="不安全"):
        d.run(lambda *_: None, threading.Event())
    with pytest.raises(UpdateFileError, match="版本"):
        check_expected(meta(), "9.9.9")
    with pytest.raises(UpdateFileError, match="SHA-256"):
        validate_installer(meta(download_sha256=""), d.path, "not-a-digest")


def test_stage_copy_and_unchanged_source(tmp_path):
    source = tmp_path / NAME
    source.write_bytes(PAYLOAD)
    target = tmp_path / "staged.exe"
    assert stage_installer(source, target, HASH).read_bytes() == PAYLOAD
    target.write_bytes(b"broken")
    with pytest.raises(UpdateFileError):
        stage_installer(source, target, "11" * 32)
    assert target.read_bytes() == b"broken"
    assert not launch_after_exit(target, spawn=lambda _: None)


def test_dialog_no_automatic_download_and_old_plan_delegates(qapp, tmp_path, monkeypatch):
    from ui.settings_dialogs import AboutDialog
    from ui.theme import Theme
    Theme.apply_settings({})
    dialog = AboutDialog("黄拉丁工具箱", "TEST", 1, 1)
    try:
        dialog._update_download_dir = lambda: tmp_path
        seen = []
        dialog.restart_requested.connect(seen.append)
        network = asdict(parse_manifest({"version": "9.9.9", "url": f"{RELEASE}/{NAME}", "notes": "安全更新"},
                                        "1.9.0"))
        network["status"] = "available"
        dialog._apply_update_info(UpdateInfo(**network), auto_download=True)
        assert dialog.update_button.text() == "下载更新"
        assert dialog.update_card.isVisibleTo(dialog) and not seen
        assert "安全更新" in dialog.update_notes.toPlainText()
        assert dialog._download_thread is None
        dialog._apply_update_info(UpdateInfo(status="available", current="1.9.0", latest="9.9.9",
                                             url=f"{RELEASE}/{NAME}", message="新版本",
                                             download_url=f"{RELEASE}/{NAME}", download_name=NAME))
        assert dialog.update_button.text() == "下载更新"
        assert dialog._update_installer_url.endswith(NAME)
        dialog.update_button.click()
        assert dialog._download_thread is None and not seen
        dialog._apply_update_info(UpdateInfo(status="available", current="1.9.0", latest="9.9.9", url="https://example.com/release",
                                             message="新版本", download_url="", download_name="", download_sha256_url=""))
        assert dialog.update_button.text() == "打开发布页"
        assert dialog._open_installer(str(tmp_path / "unexpected.exe")) is False
    finally:
        dialog.stop_for_update()
        dialog.done(0)
