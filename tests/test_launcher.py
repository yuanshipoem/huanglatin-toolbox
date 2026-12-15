from __future__ import annotations

from pathlib import Path

from core.launcher import is_launchable, launch_tool, pretty_path, resolve_launch_path
from core.models import Tool


def _tool(path, args="", name="测试") -> Tool:
    return Tool(id="t1", name=name, path=str(path), args=args)


def test_launchable_suffixes_and_directories(tmp_path: Path):
    for name in (
        "a.exe",
        "a.lnk",
        "a.bat",
        "a.cmd",
        "a.ps1",
        "a.url",
        "a.msi",
        "a.docx",
        "a.doc",
        "a.odt",
        "a.wps",
    ):
        assert is_launchable(tmp_path / name), name
    assert is_launchable(tmp_path)
    assert is_launchable(tmp_path / "A.EXE")
    assert not is_launchable(tmp_path / "notes.txt")


def test_missing_and_unbound_paths_report_clear_errors(tmp_path: Path):
    unbound = Tool(id="t1", name="空")
    ok, message, pid = launch_tool(unbound)
    assert ok is False and pid == 0
    assert "尚未绑定" in message

    missing = _tool(tmp_path / "not-there.exe")
    ok, message, pid = launch_tool(missing)
    assert ok is False and pid == 0
    assert "找不到程序" in message


def test_shell_formats_use_os_startfile(tmp_path: Path, monkeypatch):
    target = tmp_path / "shortcut.lnk"
    target.write_text("", encoding="utf-8")
    opened = []
    monkeypatch.setattr("core.launcher.sys.platform", "win32")
    monkeypatch.setattr("core.launcher.os.startfile", lambda path: opened.append(path), raising=False)

    ok, message, pid = launch_tool(_tool(target, name="快捷方式"))
    assert ok is True and pid == 0
    assert "已启动" in message
    assert opened == [str(target)]


def test_batch_uses_cmd_and_returns_pid(tmp_path: Path, monkeypatch):
    target = tmp_path / "run.bat"
    target.write_text("@echo off\n", encoding="utf-8")
    calls = []

    class FakeProc:
        pid = 4321

    def fake_popen(command, **kwargs):
        calls.append((command, kwargs))
        return FakeProc()

    monkeypatch.setattr("core.launcher.subprocess.Popen", fake_popen)
    monkeypatch.setattr("core.launcher.sys.platform", "win32")

    ok, message, pid = launch_tool(_tool(target, args='--flag "two words"'))
    assert ok is True and pid == 4321
    assert "已启动" in message
    command, kwargs = calls[0]
    assert command[0].lower().endswith("cmd.exe")
    assert command[1] == "/c"
    assert command[2] == str(target)
    assert command[3:] == ["--flag", "two words"]
    assert kwargs["cwd"] == str(target.parent)
    assert kwargs["creationflags"] & 0x00000008


def test_resolve_launch_path_follows_shortcut_target(tmp_path: Path, monkeypatch):
    target = tmp_path / "real.exe"
    target.write_bytes(b"")
    shortcut = tmp_path / "shortcut.lnk"
    shortcut.write_bytes(b"")

    class FakeFileInfo:
        def __init__(self, path):
            self.path = path

        def symLinkTarget(self):
            return str(target)

    monkeypatch.setattr("core.launcher.QFileInfo", FakeFileInfo)
    assert resolve_launch_path(shortcut) == str(target)
    assert resolve_launch_path(target) == str(target)
    assert resolve_launch_path("") == ""


def test_documents_open_with_default_app(tmp_path: Path, monkeypatch):
    target = tmp_path / "材料.docx"
    target.write_text("", encoding="utf-8")
    opened = []
    monkeypatch.setattr("core.launcher.sys.platform", "win32")
    monkeypatch.setattr("core.launcher.os.startfile", lambda path, *args: opened.append(path), raising=False)

    ok, message, pid = launch_tool(_tool(target, name="写作模板"))
    assert ok is True and pid == 0
    assert message == "已打开 写作模板"
    assert opened == [str(target)]


def test_pretty_path_is_short_and_readable():
    assert pretty_path(None) == "未绑定程序"
    short = Path(r"C:\Program Files\App\app.exe")
    assert pretty_path(str(short)) == "app.exe"
    long = Path(
        r"C:\Program Files\A very long directory name\a-very-long-program-name-for-testing.exe"
    )
    text = pretty_path(str(long))
    assert len(text) <= 28 and text.endswith("...")
