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


def test_installer_uses_bundled_simplified_chinese_language():
    raw = (ROOT / "packaging" / "installer.iss").read_bytes()
    text = raw.decode("utf-8-sig")
    languages = text.split("[Languages]", 1)[1].split("\n[", 1)[0]

    assert 'Name: "chinesesimplified"' in languages
    assert 'MessagesFile: "ChineseSimplified.isl"' in languages
    assert "ShowLanguageDialog=no" in text
    assert "english" not in languages.lower()

    isl = ROOT / "packaging" / "ChineseSimplified.isl"
    assert isl.is_file(), "缺少随仓库保存的简体中文语言文件"
    content = isl.read_text(encoding="utf-8-sig")
    assert "LanguageName=简体中文" in content
    assert "LanguageCodePage=936" in content
