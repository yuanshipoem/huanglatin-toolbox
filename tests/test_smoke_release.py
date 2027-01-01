"""打包成品的发布烟测：要求真实回执、零退出码，并验证失败不留进程。"""

from __future__ import annotations

import json
from pathlib import Path

from tools import smoke_release


def _write_receipt(root: Path, token: str, *, ok: bool = True, pid: int = 731, parent_pid: int | None = None) -> None:
    health = root / "health"
    health.mkdir(parents=True, exist_ok=True)
    payload = {"token": token, "ok": ok, "pid": pid, "at": "2026-12-31T15:00:00Z"}
    if parent_pid is not None:
        payload["parent_pid"] = parent_pid
    (health / f"{token}.json").write_text(
        json.dumps(payload),
        encoding="utf-8",
    )


def test_health_receipt_requires_exact_token_pid_success_and_timestamp(tmp_path):
    token = "a" * 32
    path = tmp_path / "receipt.json"
    path.write_text(
        json.dumps({"token": token, "ok": True, "pid": 42, "at": "2026-12-31T15:00:00Z"}),
        encoding="utf-8",
    )
    assert smoke_release.read_health_receipt(path, token, 42) is not None
    assert smoke_release.read_health_receipt(path, "b" * 32, 42) is None
    assert smoke_release.read_health_receipt(path, token, 43) is None
    path.write_text(json.dumps({"token": token, "ok": False, "pid": 42, "at": "x"}), encoding="utf-8")
    assert smoke_release.read_health_receipt(path, token, 42) is None
    path.write_text(json.dumps({"token": token, "ok": True, "pid": 42, "at": ""}), encoding="utf-8")
    assert smoke_release.read_health_receipt(path, token, 42) is None
    path.write_text("{half", encoding="utf-8")
    assert smoke_release.read_health_receipt(path, token, 42) is None
    assert smoke_release.read_health_receipt(tmp_path / "missing.json", token, 42) is None


def test_health_receipt_accepts_pyinstaller_child_but_not_an_unrelated_parent(tmp_path):
    token = "c" * 32
    path = tmp_path / "receipt.json"
    path.write_text(
        json.dumps({"token": token, "ok": True, "pid": 42, "parent_pid": 731, "at": "2026-12-31T15:00:00Z"}),
        encoding="utf-8",
    )
    assert smoke_release.read_health_receipt(path, token, 731) is not None
    assert smoke_release.read_health_receipt(path, token, 42) is not None
    assert smoke_release.read_health_receipt(path, token, 732) is None
    assert smoke_release.read_health_receipt(path, "a" * 32, 731) is None
    path.write_text(
        json.dumps({"token": token, "ok": False, "pid": 42, "parent_pid": 731, "at": "x"}),
        encoding="utf-8",
    )
    assert smoke_release.read_health_receipt(path, token, 731) is None


def test_health_receipt_legacy_bootstrap_only_accepted_with_explicit_compatibility(tmp_path):
    token = "d" * 32
    path = tmp_path / "receipt.json"
    path.write_text(
        json.dumps({"token": token, "ok": True, "pid": 32400, "at": "2026-12-31T15:00:00Z"}),
        encoding="utf-8",
    )
    assert smoke_release.read_health_receipt(path, token, 34476) is None
    assert smoke_release.read_health_receipt(path, token, 34476, allow_legacy_bootstrap=True) is not None
    assert smoke_release.read_health_receipt(path, "e" * 32, 34476, allow_legacy_bootstrap=True) is None
    path.write_text(
        json.dumps({"token": token, "ok": True, "pid": 32400, "parent_pid": 1, "at": "x"}),
        encoding="utf-8",
    )
    assert smoke_release.read_health_receipt(path, token, 34476, allow_legacy_bootstrap=True) is None


def test_smoke_release_requires_existing_file_and_positive_timeout(tmp_path):
    ok, message = smoke_release.smoke_release(tmp_path / "missing.exe")
    assert not ok and "找不到" in message
    exe = tmp_path / "tool.exe"
    exe.write_bytes(b"not even reached")
    ok, message = smoke_release.smoke_release(exe, timeout=0)
    assert not ok and "超时时间" in message


def test_smoke_release_accepts_only_real_matching_receipt_and_zero_exit(tmp_path, monkeypatch):
    exe = tmp_path / "黄拉丁工具箱.exe"
    exe.write_bytes(b"fake")
    cache = tmp_path / "isolated-cache"
    cache.mkdir()
    monkeypatch.setattr(smoke_release.tempfile, "mkdtemp", lambda **kwargs: str(cache))

    class Process:
        pid = 731
        returncode = 0

        def __init__(self, argv, **kwargs):
            self.argv = argv
            token = argv[2]
            _write_receipt(cache, token)

        def poll(self):
            return self.returncode

        def communicate(self, timeout=None):
            return b"", b""

    monkeypatch.setattr(smoke_release.subprocess, "Popen", Process)
    ok, message = smoke_release.smoke_release(exe)
    assert ok and "731" in message and "真实启动" in message
    assert not cache.exists()


def test_smoke_release_rejects_zero_exit_without_receipt(tmp_path, monkeypatch):
    exe = tmp_path / "tool.exe"
    exe.write_bytes(b"fake")
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setattr(smoke_release.tempfile, "mkdtemp", lambda **kwargs: str(cache))

    class Process:
        pid = 731
        returncode = 0

        def __init__(self, argv, **kwargs):
            self.argv = argv

        def poll(self):
            return self.returncode

        def communicate(self, timeout=None):
            return b"", b""

    monkeypatch.setattr(smoke_release.subprocess, "Popen", Process)
    ok, message = smoke_release.smoke_release(exe)
    assert not ok and "没有写出" in message


def test_smoke_release_timeout_stops_process_tree_and_cleans_cache(tmp_path, monkeypatch):
    exe = tmp_path / "tool.exe"
    exe.write_bytes(b"fake")
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setattr(smoke_release.tempfile, "mkdtemp", lambda **kwargs: str(cache))
    stopped = []
    monkeypatch.setattr(smoke_release, "_stop_process_tree", lambda process: stopped.append(process.pid))

    class Process:
        pid = 999
        returncode = None

        def __init__(self, argv, **kwargs):
            self.argv = argv

        def poll(self):
            return None

    monkeypatch.setattr(smoke_release.subprocess, "Popen", Process)
    ok, message = smoke_release.smoke_release(exe, timeout=0.01)
    assert not ok and "没有完成" in message
    assert 999 in stopped
    assert not cache.exists()
