from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_installer_closes_running_app_and_verifies_installed_version():
    raw = (ROOT / "packaging" / "installer.iss").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), "installer.iss 需要保留 UTF-8 BOM，否则编译时中文会乱码"
    text = raw.decode("utf-8-sig")

    assert "function PrepareToInstall" in text
    assert "taskkill.exe" in text
    assert "function KillRunningApp" in text
    assert "AfterInstall: VerifyInstalledExe" in text
    assert "procedure VerifyInstalledExe" in text
    assert "GetVersionNumbersString" in text
    assert "{#AppVersion}" in text
