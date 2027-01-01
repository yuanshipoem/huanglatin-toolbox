from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
import threading
import time
from pathlib import Path

import pytest

from core import self_update, update_signing
from core.update import (
    EMBEDDED_MANIFEST_END,
    EMBEDDED_MANIFEST_START,
    UpdateInfo,
    extract_embedded_signed_manifest,
    parse_manifest,
)
from tools.make_update_manifest import build_signed_manifest, verify_signed_release


SEED = b"huanglatin-self-update-test-seed"
assert len(SEED) == 32
ASSET = b"MZ" + b"signed-self-update-payload" * 3000


@pytest.fixture
def signing_key(monkeypatch):
    public = update_signing.public_key_from_seed(SEED)
    b64 = update_signing.public_key_b64(public)
    key_id = update_signing.key_id_for(public)
    monkeypatch.setattr(update_signing, "UPDATE_PUBLIC_KEY_B64", b64)
    monkeypatch.setattr(update_signing, "UPDATE_SIGNING_KEY_ID", key_id)
    return b64, key_id


def _manifest(tmp_path: Path, *, current="1.6.0") -> tuple[dict, bytes]:
    asset = tmp_path / "HuangLatinToolbox.exe"
    asset.write_bytes(ASSET)
    manifest = build_signed_manifest(
        "2.0.0",
        asset,
        asset_url="https://example.test/releases/download/v2.0.0/HuangLatinToolbox.exe",
        release_url="https://example.test/releases/tag/v2.0.0",
        notes="签名自更新测试",
        published_at="2026-12-25T00:00:00Z",
        seed=SEED,
        filename="HuangLatinToolbox.exe",
    )
    return manifest, ASSET


def test_ed25519_rfc8032_vector_and_key_id():
    # RFC 8032 section 7.1 test 1: empty message, fixed private seed.
    seed = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
    public = update_signing.public_key_from_seed(seed)
    assert public.hex() == "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
    signature = update_signing.ed25519_sign(seed, b"")
    assert signature.hex() == (
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46b"
        "d25bf5f0595bbe24655141438e7a100b"
    )
    assert update_signing.ed25519_verify(public, b"", signature)
    assert not update_signing.ed25519_verify(public, b"tampered", signature)


def test_generate_signing_key_cli_prints_one_matching_pair(capsys):
    import base64
    from tools.make_update_manifest import main

    assert main(["--generate-key"]) == 0
    output = capsys.readouterr()
    data = json.loads(output.out)
    seed = base64.b64decode(data["private_key_base64"], validate=True)
    assert len(seed) == 32
    public = update_signing.public_key_from_seed(seed)
    assert data["public_key_base64"] == update_signing.public_key_b64(public)
    assert data["key_id"] == update_signing.key_id_for(public)
    assert "HUANGLATIN_UPDATE_SIGNING_KEY" in output.err
    assert data["private_key_base64"] not in output.err


def test_signed_manifest_parses_and_tampering_is_rejected(tmp_path, signing_key):
    manifest, asset = _manifest(tmp_path)
    _, key_id = signing_key
    assert manifest["signature"]["key_id"] == key_id
    info = parse_manifest(manifest, "1.6.0")
    assert info.status == "available" and info.signed and info.schema == 2
    assert info.download_name == "HuangLatinToolbox.exe"
    assert info.download_sha256 == hashlib.sha256(asset).hexdigest()
    assert info.download_size == len(asset)
    assert info.can_self_update

    # Any signed body change invalidates the signature.
    for key, value in (("version", "9.9.9"), ("notes", "篡改说明"), ("published_at", "2030-01-01T00:00:00Z")):
        altered = copy.deepcopy(manifest)
        altered[key] = value
        with pytest.raises(ValueError, match="签名"):
            parse_manifest(altered, "1.6.0")
    bad_asset = copy.deepcopy(manifest)
    bad_asset["asset"]["url"] = "https://evil.test/HuangLatinToolbox.exe"
    with pytest.raises(ValueError, match="签名"):
        parse_manifest(bad_asset, "1.6.0")

    wrong_key = copy.deepcopy(manifest)
    wrong_key["signature"]["signature"] = "A" * 88
    with pytest.raises(ValueError, match="签名"):
        parse_manifest(wrong_key, "1.6.0")

    # Already latest is still signed but not an install candidate.
    latest = parse_manifest(manifest, "2.0.0")
    assert latest.status == "latest" and not latest.can_self_update

    path = tmp_path / "update-manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    assert verify_signed_release(path, tmp_path / "HuangLatinToolbox.exe")["version"] == "2.0.0"
    with pytest.raises(ValueError, match="不一致"):
        bad_file = tmp_path / "bad.exe"
        bad_file.write_bytes(asset + b"x")
        verify_signed_release(path, bad_file)


class _Reply(io.BytesIO):
    def __init__(self, url: str, body: bytes):
        super().__init__(body)
        self._url = url
        self.status = 200
        self.headers = {"Content-Length": str(len(body))}

    def geturl(self):
        return self._url


def _wait(predicate, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(0.03)
    raise AssertionError("等待后台更新超时")


def test_manager_downloads_signed_update_then_installs_and_recovers(
    tmp_path, monkeypatch, signing_key
):
    from ui.update_manager import UpdateManager

    manifest, asset = _manifest(tmp_path)
    manifest_url = "https://example.test/releases/latest/download/update-manifest.json"
    asset_url = manifest["asset"]["url"]
    requests = []

    def fake_urlopen(request, timeout=None):
        url = request.full_url
        requests.append(url)
        if url == manifest_url:
            return _Reply(url, json.dumps(manifest).encode("utf-8"))
        if url == asset_url:
            return _Reply(url, asset)
        raise AssertionError(f"unexpected request {url}")

    monkeypatch.setattr("ui.update_manager.urllib.request.urlopen", fake_urlopen)
    target = tmp_path / "installed" / "HuangLatinToolbox.exe"
    target.parent.mkdir()
    target.write_bytes(b"old-version-binary")
    root = tmp_path / "cache"
    manager = UpdateManager(
        current_version="1.6.0",
        target_exe=target,
        root=root,
        frozen=True,
        manifest_url=manifest_url,
        parent_pid=0,
    )
    manager.set_preferences({"auto_check": True, "auto_download": True, "auto_install_on_exit": True})
    events = []
    manager.stateChanged.connect(lambda state: events.append(state["status"]))
    try:
        assert manager.start_check(force=True)
        ready = _wait(lambda: manager.state["status"] if manager.state["status"] in {"ready", "error"} else None)
        assert ready == "ready", manager.state
        state = manager.state
        assert state["info"].signed and state["progress"] == 1.0
        assert state["downloaded"] == state["total"] == len(asset)
        assert manager.can_install
        assert manager.preferences["auto_install_on_exit"] is True

        # Focus guard: never start worker or exit while focus is active.
        assert manager.start_install(relaunch=False, focus_active=True, manual=True) is False
        assert manager.state["status"] == "ready" and "专注" in manager.state["message"]

        # Install on normal exit. Real worker subprocess replaces the dummy target.
        old_sha = hashlib.sha256(target.read_bytes()).hexdigest()
        assert manager.start_install(relaunch=False, focus_active=False, manual=False, wait_for_parent=False, health_probe=False)
        assert manager.state["status"] == "installing"
        result_path = root / "results" / "latest.json"
        result = _wait(lambda: self_update.read_json(result_path), timeout=20.0)
        assert result["status"] == "installed", result
        assert result["old_version"] == "1.6.0" and result["new_version"] == "2.0.0"
        assert target.read_bytes() == asset
        assert hashlib.sha256(target.read_bytes()).hexdigest() == manifest["asset"]["sha256"]
        assert not (root / "pending.json").exists()
        backup = root / "backup" / f"before-{old_sha[:12]}.exe"
        assert backup.read_bytes() == b"old-version-binary"
        assert requests == [manifest_url, asset_url]

        # Next boot acknowledges the successful result without reinstalling it.
        reborn = UpdateManager(
            current_version="2.0.0", target_exe=target, root=root, frozen=True, manifest_url=manifest_url, parent_pid=0
        )
        assert reborn.state["status"] == "idle"
        assert reborn.state["install_result"]["status"] == "installed"
        assert not reborn.can_install
    finally:
        manager.shutdown()


def test_manager_exit_preference_focus_guard_and_rollback(tmp_path, monkeypatch, signing_key):
    manifest, asset = _manifest(tmp_path)
    from ui.update_manager import UpdateManager

    root = tmp_path / "cache"
    target = tmp_path / "app.exe"
    target.write_bytes(b"original")
    manager = UpdateManager(
        current_version="1.6.0", target_exe=target, root=root, frozen=True, manifest_url="https://example.test/m.json", parent_pid=0
    )
    manager._info = parse_manifest(manifest, "1.6.0")
    manager._payload = manifest
    base = self_update.ensure_cache_layout(root)
    temporary = tmp_path / "downloaded-update.exe"
    temporary.write_bytes(asset)
    staged = self_update.save_verified_staged(temporary, manager._info.download_sha256, manager._info.download_size, root=root)
    manager._state.update(status="ready", info=manager._info, progress=1.0, downloaded=len(asset), total=len(asset))
    # Explicit manual/relaunch installs allowed even if automatic exit install is disabled...
    manager.set_preferences({"auto_install_on_exit": False})
    # ...but a normal exit install must respect the user's preference.
    monkeypatch.setattr(self_update, "launch_detached_worker", lambda *a, **k: pytest.fail("should not launch worker"))
    assert manager.start_install(relaunch=False, manual=False) is False
    assert staged.exists() and manager.state["status"] == "ready"
    # A relaunch explicitly clicked in the update panel is user-initiated.
    launched = []
    monkeypatch.setattr(self_update, "launch_detached_worker", lambda job, root: launched.append(job))
    assert manager.start_install(relaunch=True, manual=False, wait_for_parent=False, health_probe=False)
    assert launched and manager.state["status"] == "installing"

    # Inject an after-replacement validation failure: worker must restore original bytes.
    target.write_bytes(b"original-for-rollback")
    job = self_update.create_install_job(
        target,
        old_version="1.6.0",
        new_version="2.0.0",
        staged_exe=staged,
        expected_sha256=manager._info.download_sha256,
        expected_size=manager._info.download_size,
        old_sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
        root=root,
        wait_pids=[],
        health_probe=False,
        test_fault="health",
        relaunch=False,
    )
    result = self_update.run_update_job(job, root=root)
    assert result["status"] == "rolled_back", result
    assert target.read_bytes() == b"original-for-rollback"
    assert not (root / "pending.json").exists()
    assert not list((base / "download").glob("*/*.exe"))
    recovered = UpdateManager(
        current_version="1.6.0", target_exe=target, root=root, frozen=True, manifest_url="https://example.test/m.json", parent_pid=0
    )
    assert recovered.last_install_result["status"] == "rolled_back"
    assert recovered.state["status"] == "error" and "恢复" in recovered.state["message"]
    assert not recovered.can_install
    # 启动提醒不能被紧接着的自动检查覆盖；失败的安装也不进入退出重试循环。
    events = []
    recovered.stateChanged.connect(lambda state: events.append(state))
    monkeypatch.setattr(
        "ui.update_manager.urllib.request.urlopen",
        lambda *a, **k: pytest.fail("回滚提醒后不应自动联网检查"),
    )
    recovered.recover_on_boot()
    assert [event["status"] for event in events] == ["error"]
    assert events[0]["install_result"]["status"] == "rolled_back"
    assert "自动回滚" in events[0]["message"]
    assert recovered.should_auto_check() is False


def test_manager_preferences_manual_update_and_pending_notice(tmp_path, monkeypatch, signing_key):
    from ui.update_manager import UpdateManager

    requests = []
    signed, asset = _manifest(tmp_path)
    manifest_url = "https://example.test/releases/latest/download/update-manifest.json"
    plain = {"version": "9.0.0", "url": "https://example.test/releases/tag/v9.0.0", "notes": "仅手动下载"}

    def fake_urlopen(request, timeout=None):
        requests.append(request.full_url)
        if request.full_url == manifest_url:
            return _Reply(request.full_url, json.dumps(signed).encode("utf-8"))
        if request.full_url == signed["asset"]["url"]:
            return _Reply(request.full_url, asset)
        raise AssertionError(f"unexpected request {request.full_url}")

    monkeypatch.setattr("ui.update_manager.urllib.request.urlopen", fake_urlopen)
    target = tmp_path / "app.exe"
    target.write_bytes(b"old")
    root = tmp_path / "cache"
    manager = UpdateManager(
        current_version="1.6.0", target_exe=target, root=root, frozen=True,
        manifest_url=manifest_url, parent_pid=0,
    )
    manager.set_preferences({"auto_check": False, "auto_download": False, "auto_install_on_exit": False})
    reopened = UpdateManager(
        current_version="1.6.0", target_exe=target, root=root, frozen=True,
        manifest_url=manifest_url, parent_pid=0,
    )
    assert reopened.preferences == {"auto_check": False, "auto_download": False, "auto_install_on_exit": False}
    assert manager.start_check() is False
    assert requests == []
    # 用户主动检查不受自动检查偏好限制；自动下载关闭时只提示可用，不拉安装包。
    assert manager.start_check(force=True)
    available = _wait(lambda: manager.state["status"] if manager.state["status"] in {"available", "error"} else None)
    assert available == "available", manager.state
    assert requests == [manifest_url]
    assert manager.can_install is False
    # 下载失败/成功产生的错误态与下载偏好即时生效。
    manager.set_preferences({"auto_download": True})
    ready = _wait(lambda: manager.state["status"] if manager.state["status"] in {"ready", "error"} else None)
    assert ready == "ready", manager.state
    assert requests == [manifest_url, signed["asset"]["url"]]
    assert manager.can_install
    manager.set_preferences({"auto_install_on_exit": False})
    assert manager.start_install(relaunch=False, manual=False) is False
    assert manager.state["status"] == "ready"

    # 已在本次启动前下载并写入 pending 的版本会在 recover 时补发事件，让标题栏红点亮起。
    reborn = UpdateManager(
        current_version="1.6.0", target_exe=target, root=root, frozen=True,
        manifest_url=manifest_url, parent_pid=0,
    )
    assert reborn.state["status"] == "ready" and reborn.can_install
    events = []
    reborn.stateChanged.connect(lambda state: events.append(state))
    reborn.recover_on_boot()
    assert [event["status"] for event in events] == ["ready"]
    assert events[0]["info"].latest == "2.0.0"
    manager.shutdown()
    reborn.shutdown()


def test_manager_unsigned_manifest_never_self_installs(tmp_path, monkeypatch):
    from ui.update_manager import UpdateManager

    manifest_url = "https://example.test/update.json"
    payload = {"version": "9.0.0", "url": "https://example.test/releases/tag/v9.0.0", "notes": "旧版未签名"}
    seen = []

    def fake_urlopen(request, timeout=None):
        seen.append(request.full_url)
        return _Reply(request.full_url, json.dumps(payload).encode("utf-8"))

    monkeypatch.setattr("ui.update_manager.urllib.request.urlopen", fake_urlopen)
    target = tmp_path / "app.exe"
    target.write_bytes(b"old")
    manager = UpdateManager(
        current_version="1.6.0", target_exe=target, root=tmp_path / "cache", frozen=True,
        manifest_url=manifest_url, parent_pid=0,
    )
    try:
        assert manager.start_check(force=True)
        status = _wait(lambda: manager.state["status"] if manager.state["status"] not in {"idle", "checking"} else None)
        assert status == "available_manual", manager.state
        assert seen == [manifest_url] and manager.can_install is False
        assert manager.start_install(relaunch=True, manual=True) is False
        assert manager.download_now() is False
    finally:
        manager.shutdown()


def _release_with_manifest(manifest: dict, *, tag: str = "v2.0.0", marker_manifest: object = None) -> dict:
    embedded = manifest if marker_manifest is None else marker_manifest
    encoded = base64.b64encode(json.dumps(embedded).encode("utf-8")).decode("ascii")
    body = (
        "## 更新说明\n\n"
        f"{EMBEDDED_MANIFEST_START}\n"
        f"{encoded}\n"
        f"{EMBEDDED_MANIFEST_END}\n"
    )
    return {"tag_name": tag, "html_url": f"https://example.test/releases/tag/{tag}", "body": body}


def test_embedded_manifest_decoder_accepts_base64_and_rejects_garbage(tmp_path, signing_key):
    manifest, _ = _manifest(tmp_path)
    release = _release_with_manifest(manifest)
    assert extract_embedded_signed_manifest(release["body"]) == manifest
    assert extract_embedded_signed_manifest("普通更新说明") is None
    assert extract_embedded_signed_manifest(
        f"{EMBEDDED_MANIFEST_START}\n***not-base64***\n{EMBEDDED_MANIFEST_END}"
    ) is None
    assert extract_embedded_signed_manifest(
        f"{EMBEDDED_MANIFEST_START}\naba\n{EMBEDDED_MANIFEST_END}"
    ) is None


def test_manager_prefers_signed_manifest_embedded_in_release_api(tmp_path, monkeypatch, signing_key):
    from ui.update_manager import UpdateManager

    manifest, _ = _manifest(tmp_path)
    manifest_url = "https://example.test/releases/latest/download/update-manifest.json"
    api_url = "https://api.example.test/releases/latest"
    release = _release_with_manifest(manifest)
    requests = []

    def fake_urlopen(request, timeout=None):
        requests.append(request.full_url)
        if request.full_url == api_url:
            return _Reply(api_url, json.dumps(release).encode("utf-8"))
        raise AssertionError(f"API 内已有有效签名清单，不应再依赖不稳定资产地址：{request.full_url}")

    monkeypatch.setattr("ui.update_manager.urllib.request.urlopen", fake_urlopen)
    manager = UpdateManager(
        current_version="1.6.0", target_exe=tmp_path / "app.exe", root=tmp_path / "cache",
        frozen=True, manifest_url=manifest_url, api_url=api_url, parent_pid=0,
    )
    manager.set_preferences({"auto_check": True, "auto_download": False, "auto_install_on_exit": False})
    try:
        assert manager.start_check(force=True)
        assert _wait(lambda: manager.state["status"] if manager.state["status"] not in {"idle", "checking"} else None) == "available"
        info = manager.state["info"]
        assert info.signed and info.schema == 2 and info.latest == "2.0.0" and info.can_self_update
        assert manager._payload == manifest
        assert requests == [api_url]
    finally:
        manager.shutdown()


def test_manager_falls_back_to_direct_signed_manifest_when_api_has_no_copy(
    tmp_path, monkeypatch, signing_key
):
    from ui.update_manager import UpdateManager

    manifest, _ = _manifest(tmp_path)
    manifest_url = "https://example.test/releases/latest/download/update-manifest.json"
    api_url = "https://api.example.test/releases/latest"
    direct = json.dumps(manifest).encode("utf-8")
    requests = []

    def fake_urlopen(request, timeout=None):
        requests.append(request.full_url)
        if request.full_url == api_url:
            return _Reply(api_url, json.dumps({"tag_name": "v2.0.0", "body": "旧版说明，没有嵌入副本"}).encode("utf-8"))
        if request.full_url == manifest_url:
            return _Reply(manifest_url, direct)
        raise AssertionError(request.full_url)

    monkeypatch.setattr("ui.update_manager.urllib.request.urlopen", fake_urlopen)
    manager = UpdateManager(
        current_version="1.6.0", target_exe=tmp_path / "app.exe", root=tmp_path / "cache",
        frozen=True, manifest_url=manifest_url, api_url=api_url, parent_pid=0,
    )
    manager.set_preferences({"auto_download": False})
    try:
        assert manager.start_check(force=True)
        assert _wait(lambda: manager.state["status"] if manager.state["status"] not in {"idle", "checking"} else None) == "available"
        assert manager.state["info"].signed and manager.state["info"].can_self_update
        assert requests == [api_url, manifest_url]
    finally:
        manager.shutdown()


def test_manager_retries_transient_check_failures(tmp_path, monkeypatch, signing_key):
    from ui.update_manager import UpdateManager

    manifest, _ = _manifest(tmp_path)
    manifest_url = "https://example.test/releases/latest/download/update-manifest.json"
    attempts = []

    def flaky_urlopen(request, timeout=None):
        attempts.append(request.full_url)
        if len(attempts) < 3:
            raise TimeoutError("temporary network timeout")
        return _Reply(manifest_url, json.dumps(manifest).encode("utf-8"))

    monkeypatch.setattr("ui.update_manager.urllib.request.urlopen", flaky_urlopen)
    monkeypatch.setattr("ui.update_manager.MANIFEST_RETRY_DELAYS", (0.0, 0.0))
    manager = UpdateManager(
        current_version="1.6.0", target_exe=tmp_path / "app.exe", root=tmp_path / "cache",
        frozen=True, manifest_url=manifest_url, parent_pid=0,
    )
    manager.set_preferences({"auto_download": False})
    try:
        assert manager.start_check(force=True)
        assert _wait(lambda: manager.state["status"] if manager.state["status"] not in {"idle", "checking"} else None) == "available"
        assert manager.state["info"].signed and len(attempts) == 3
    finally:
        manager.shutdown()


def test_manager_unsigned_api_fallback_is_manual_only_and_tamper_is_not_trusted(
    tmp_path, monkeypatch, signing_key
):
    from ui.update_manager import UpdateManager

    manifest, _ = _manifest(tmp_path)
    tampered = copy.deepcopy(manifest)
    tampered["asset"]["url"] = "https://evil.test/HuangLatinToolbox.exe"
    manifest_url = "https://example.test/releases/latest/download/update-manifest.json"
    api_url = "https://api.example.test/releases/latest"
    release = _release_with_manifest(manifest, marker_manifest=tampered)
    release["assets"] = [{
        "name": "HuangLatinToolbox.exe",
        "browser_download_url": "https://example.test/download/HuangLatinToolbox.exe",
        "size": 123,
    }]
    requests = []

    def fake_urlopen(request, timeout=None):
        requests.append(request.full_url)
        if request.full_url == api_url:
            return _Reply(api_url, json.dumps(release).encode("utf-8"))
        raise TimeoutError("asset endpoint unavailable")

    monkeypatch.setattr("ui.update_manager.urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr("ui.update_manager.MANIFEST_RETRY_DELAYS", (0.0, 0.0))
    manager = UpdateManager(
        current_version="1.6.0", target_exe=tmp_path / "app.exe", root=tmp_path / "cache",
        frozen=True, manifest_url=manifest_url, api_url=api_url, parent_pid=0,
    )
    try:
        assert manager.start_check(force=True)
        status = _wait(lambda: manager.state["status"] if manager.state["status"] not in {"idle", "checking"} else None)
        assert status == "available_manual", manager.state
        info = manager.state["info"]
        assert info.latest == "2.0.0" and not info.signed and not info.can_self_update
        assert manager._payload is None and manager.can_install is False
        assert manager.download_now() is False and manager.start_install(relaunch=True, manual=True) is False
        assert "签名清单暂时无法取得" in manager.state["message"]
        # API 一次成功；资产端点三次重试均失败后，才降级为仅手动提示。
        assert requests == [api_url, manifest_url, manifest_url, manifest_url]
    finally:
        manager.shutdown()


def test_manager_reports_error_after_retries_are_exhausted(tmp_path, monkeypatch, signing_key):
    from ui.update_manager import UpdateManager

    manifest_url = "https://example.test/update.json"
    attempts = []

    def offline(request, timeout=None):
        attempts.append(request.full_url)
        raise TimeoutError("network unreachable")

    monkeypatch.setattr("ui.update_manager.urllib.request.urlopen", offline)
    monkeypatch.setattr("ui.update_manager.MANIFEST_RETRY_DELAYS", (0.0, 0.0))
    manager = UpdateManager(
        current_version="1.6.0", target_exe=tmp_path / "app.exe", root=tmp_path / "cache",
        frozen=True, manifest_url=manifest_url, parent_pid=0,
    )
    try:
        assert manager.start_check(force=True)
        status = _wait(lambda: manager.state["status"] if manager.state["status"] not in {"idle", "checking"} else None)
        assert status == "error" and "检查更新失败：" in manager.state["message"]
        assert len(attempts) == 3
    finally:
        manager.shutdown()


class _DownloadReply(_Reply):
    def __init__(self, url: str, body: bytes, *, status: int = 200, headers: dict | None = None):
        super().__init__(url, body)
        self.status = status
        self.headers = {**self.headers, **(headers or {})}


@pytest.mark.parametrize("honor_range", [True, False])
def test_manager_resumes_truncated_download_and_rehashes(
    tmp_path, monkeypatch, signing_key, honor_range
):
    from ui.update_manager import UpdateManager

    manifest, asset = _manifest(tmp_path)
    manifest_url = "https://example.test/releases/latest/download/update-manifest.json"
    asset_url = manifest["asset"]["url"]
    split = len(asset) // 3
    asset_requests: list[str | None] = []

    def fake_urlopen(request, timeout=None):
        if request.full_url == manifest_url:
            return _Reply(manifest_url, json.dumps(manifest).encode("utf-8"))
        if request.full_url != asset_url:
            raise AssertionError(request.full_url)
        range_header = next(
            (value for key, value in request.header_items() if key.lower() == "range"), None
        )
        asset_requests.append(range_header)
        if range_header is None:
            # 第一次连接只给前 1/3 就断开。
            return _DownloadReply(
                asset_url, asset[:split], headers={"Content-Length": str(len(asset))}
            )
        assert range_header == f"bytes={split}-"
        if not honor_range:
            # 某些 CDN 会忽略 Range；客户端必须丢弃旧摘要并从头校验。
            return _DownloadReply(
                asset_url, asset, headers={"Content-Length": str(len(asset))}
            )
        remaining = asset[split:]
        return _DownloadReply(
            asset_url,
            remaining,
            status=206,
            headers={"Content-Range": f"bytes {split}-{len(asset) - 1}/{len(asset)}"},
        )

    monkeypatch.setattr("ui.update_manager.urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr("ui.update_manager.DOWNLOAD_RETRY_DELAYS", (0.0, 0.0, 0.0))
    manager = UpdateManager(
        current_version="1.6.0", target_exe=tmp_path / "app.exe", root=tmp_path / "cache",
        frozen=True, manifest_url=manifest_url, parent_pid=0,
    )
    manager.set_preferences({"auto_download": True})
    try:
        assert manager.start_check(force=True)
        status = _wait(
            lambda: manager.state["status"]
            if manager.state["status"] in {"ready", "error", "available"}
            else None
        )
        assert status == "ready", manager.state
        assert asset_requests == [None, f"bytes={split}-"]
        assert manager.state["downloaded"] == manager.state["total"] == len(asset)
        staged = self_update.staged_path(manifest["asset"]["sha256"], tmp_path / "cache")
        assert staged.read_bytes() == asset
    finally:
        manager.shutdown()
