"""安装包烟测的输入边界与安全护栏（真实安装流程在发布机/CI执行）。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tools import smoke_installer as smoke


ROOT = Path(__file__).resolve().parents[1]


def test_smoke_installer_can_run_as_a_script_from_repository_root():
    script = ROOT / "tools" / "smoke_installer.py"
    result = subprocess.run(
        [sys.executable, "-B", str(script), "--help"],
        cwd=ROOT,
        capture_output=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert b"--previous-installer" in result.stdout


def test_installer_smoke_rejects_missing_setup_and_invalid_timeout(tmp_path):
    ok, message = smoke.smoke_installer(tmp_path / "missing-setup.exe", "1.5.14")
    assert not ok and "找不到待检查的安装包" in message
    setup = tmp_path / "setup.exe"
    setup.write_bytes(b"not run")
    ok, message = smoke.smoke_installer(setup, "1.5.14", timeout=0)
    assert not ok and "超时时间" in message


def test_installer_smoke_rejects_missing_or_identical_previous(tmp_path, monkeypatch):
    setup = tmp_path / "setup.exe"
    setup.write_bytes(b"not run")
    ok, message = smoke.smoke_installer(setup, "1.5.14", previous_installer=tmp_path / "old.exe")
    assert not ok and "找不到上一版安装包" in message
    ok, message = smoke.smoke_installer(setup, "1.5.14", previous_installer=setup)
    assert not ok and "同一个文件" in message


def test_installer_smoke_stops_before_touching_running_toolbox(tmp_path, monkeypatch):
    setup = tmp_path / "setup.exe"
    setup.write_bytes(b"not run")
    monkeypatch.setattr(smoke, "_running_instances", lambda: 4242)
    monkeypatch.setattr(smoke.tempfile, "mkdtemp", lambda **kwargs: (_ for _ in ()).throw(AssertionError("不应创建临时目录")))
    ok, message = smoke.smoke_installer(setup, "1.5.14")
    assert not ok and "4242" in message and "请先从托盘退出" in message


def test_release_workflow_checks_real_installer_and_cross_version_upgrade():
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "tools/smoke_installer.py" in workflow
    assert "--previous-installer" in workflow
    assert "gh release download" in workflow and "--exclude-drafts" in workflow and "--exclude-pre-releases" in workflow
    assert "--expected-version" in workflow
