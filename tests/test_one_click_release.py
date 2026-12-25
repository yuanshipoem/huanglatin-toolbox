from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import tools.one_click_release as release
from tools.one_click_release import (
    bump_patch,
    find_python,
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


def test_find_python_prefers_project_then_parent_venv(tmp_path):
    project = tmp_path / "huanglatin_toolbox"
    project.mkdir()
    (project / ".venv" / "Scripts").mkdir(parents=True)
    own = project / ".venv" / "Scripts" / "python.exe"
    own.write_text("", encoding="utf-8")
    assert find_python(project, "fallback") == str(own)

    other = tmp_path / "other"
    other.mkdir()
    (tmp_path / ".venv" / "Scripts").mkdir(parents=True)
    parent_python = tmp_path / ".venv" / "Scripts" / "python.exe"
    parent_python.write_text("", encoding="utf-8")
    assert find_python(other, "fallback") == str(parent_python)

    lonely = tmp_path / "lonely" / "deep" / "project"
    lonely.mkdir(parents=True)
    assert find_python(lonely, "fallback") == "fallback"


def _git_result(returncode: int = 0, stdout: str = "", stderr: str = ""):
    return subprocess.CompletedProcess(["git"], returncode, stdout=stdout, stderr=stderr)


def test_git_network_retries_transient_failures_then_succeeds(monkeypatch, capsys):
    responses = [
        _git_result(128, stderr="fatal: unable to access repo: Could not resolve host: github.com"),
        _git_result(128, stderr="fatal: the remote end hung up unexpectedly"),
        _git_result(0, stdout="abc\trefs/tags/v9.9.9\n"),
    ]
    calls = []
    sleeps = []

    def fake_git(*args, **kwargs):
        calls.append((args, kwargs))
        return responses.pop(0)

    monkeypatch.setattr(release, "_git", fake_git)
    result = release._git_network(
        "ls-remote", "origin", "v9.9.9", attempts=3, delay=2.0, sleeper=sleeps.append
    )
    assert result.returncode == 0
    assert len(calls) == 3
    assert calls[0][1] == {"check": False, "quiet": True}
    assert sleeps == [2.0, 4.0]
    assert "第 1/3 次" in capsys.readouterr().err


def test_git_network_stops_after_finite_attempts_and_skips_permanent_errors(monkeypatch):
    transient_calls = []
    transient_sleeps = []

    def always_timeout(*args, **kwargs):
        transient_calls.append(args)
        return _git_result(128, stderr="fatal: Unable to access: Operation timed out after 30000 ms")

    monkeypatch.setattr(release, "_git", always_timeout)
    with pytest.raises(RuntimeError, match="timed out"):
        release._git_network("push", "origin", "main", attempts=3, delay=1.0, sleeper=transient_sleeps.append)
    assert len(transient_calls) == 3
    assert transient_sleeps == [1.0, 2.0]

    permanent_calls = []
    permanent_sleeps = []

    def authentication_failed(*args, **kwargs):
        permanent_calls.append(args)
        return _git_result(128, stderr="fatal: Authentication failed for 'https://example.com/repo'")

    monkeypatch.setattr(release, "_git", authentication_failed)
    with pytest.raises(RuntimeError, match="Authentication failed"):
        release._git_network("push", "origin", "main", attempts=3, delay=1.0, sleeper=permanent_sleeps.append)
    assert len(permanent_calls) == 1
    assert permanent_sleeps == []


def test_remote_tag_lookup_error_is_not_mistaken_for_missing_tag(monkeypatch):
    def fail_lookup(*args, **kwargs):
        raise RuntimeError("远端查询失败")

    monkeypatch.setattr(release, "tag_exists_local", lambda tag: False)
    monkeypatch.setattr(release, "_git_network", fail_lookup)
    with pytest.raises(RuntimeError, match="远端查询失败"):
        release.next_available_version("99.0.0")


def _run_git(cwd: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return (completed.stdout or "").strip()


@pytest.fixture
def release_sandbox(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "core").mkdir(parents=True)
    models = repo / "core" / "models.py"
    models.write_text('APP_VERSION = "1.5.5"\n', encoding="utf-8", newline="\n")
    (repo / "README.md").write_text("sandbox\n", encoding="utf-8", newline="\n")
    _run_git(repo, "init", "-b", "main")
    _run_git(repo, "config", "user.email", "release-test@example.invalid")
    _run_git(repo, "config", "user.name", "Release Test")
    _run_git(repo, "add", "-A")
    _run_git(repo, "commit", "-m", "Initial")
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
    _run_git(repo, "remote", "add", "origin", str(bare))
    _run_git(repo, "push", "-u", "origin", "main")
    _run_git(repo, "tag", "-a", "v1.5.5", "-m", "Release v1.5.5")
    _run_git(repo, "push", "origin", "v1.5.5")
    monkeypatch.setattr(release, "PROJECT_DIR", repo)
    monkeypatch.setattr(release, "MODELS_PATH", models)
    monkeypatch.setattr(release, "NETWORK_RETRY_ATTEMPTS", 2)
    monkeypatch.setattr(release, "NETWORK_RETRY_DELAY", 0.0)
    return SimpleNamespace(repo=repo, bare=bare, models=models, monkeypatch=monkeypatch)


def _bare_rev(sandbox, ref: str) -> str:
    return _run_git(sandbox.repo, "--git-dir", str(sandbox.bare), "rev-parse", "--verify", f"{ref}^{{commit}}")


def _subjects(sandbox) -> list[str]:
    return _run_git(sandbox.repo, "log", "--format=%s").splitlines()


def _remote_tag_commit(sandbox, tag: str) -> str:
    return _run_git(sandbox.repo, "--git-dir", str(sandbox.bare), "rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}")


def test_one_click_release_first_run_and_next_version(release_sandbox):
    assert release.main(["--skip-tests", "--no-browser"]) == 0
    assert release.read_version(release_sandbox.models) == "1.5.6"
    first_header = _run_git(release_sandbox.repo, "rev-parse", "HEAD")
    assert _subjects(release_sandbox) == ["Release v1.5.6", "Initial"]
    assert _bare_rev(release_sandbox, "refs/heads/main") == first_header
    assert _remote_tag_commit(release_sandbox, "v1.5.6") == first_header
    assert _remote_tag_commit(release_sandbox, "v1.5.5") != first_header

    # 已完整发布的版本再次运行会按原规则升级到下一补丁版，不会重复使用旧标签。
    assert release.main(["--skip-tests", "--no-browser"]) == 0
    assert release.read_version(release_sandbox.models) == "1.5.7"
    assert _subjects(release_sandbox) == ["Release v1.5.7", "Release v1.5.6", "Initial"]
    assert _remote_tag_commit(release_sandbox, "v1.5.6") == first_header
    assert _remote_tag_commit(release_sandbox, "v1.5.7") == _run_git(release_sandbox.repo, "rev-parse", "HEAD")


def test_one_click_release_resumes_after_main_push_failure_without_duplicate_commit(
    release_sandbox, capsys
):
    sandbox = release_sandbox
    original_network = release._git_network
    old_remote_main = _bare_rev(sandbox, "refs/heads/main")

    def refuse_main_push(*args, **kwargs):
        if args[:1] == ("push",) and "main" in args:
            raise RuntimeError("simulated main push failure")
        return original_network(*args, **kwargs)

    monkeypatch = sandbox.monkeypatch
    monkeypatch.setattr(release, "_git_network", refuse_main_push)
    with pytest.raises(RuntimeError, match="simulated main push failure"):
        release.main(["--skip-tests", "--no-browser"])
    local_head = _run_git(sandbox.repo, "rev-parse", "HEAD")
    assert release.read_version(sandbox.models) == "1.5.6"
    assert _subjects(sandbox) == ["Release v1.5.6", "Initial"]
    assert _bare_rev(sandbox, "refs/heads/main") == old_remote_main
    assert _run_git(sandbox.repo, "tag", "--list", "v1.5.6") == ""
    assert "本地提交与版本号 1.5.6 已保留" in capsys.readouterr().err

    monkeypatch.setattr(release, "_git_network", original_network)
    assert release.main(["--skip-tests", "--no-browser"]) == 0
    assert _run_git(sandbox.repo, "rev-parse", "HEAD") == local_head
    assert release.read_version(sandbox.models) == "1.5.6"
    assert _subjects(sandbox) == ["Release v1.5.6", "Initial"]
    assert _bare_rev(sandbox, "refs/heads/main") == local_head
    assert _remote_tag_commit(sandbox, "v1.5.6") == local_head


def test_one_click_release_resumes_pending_local_tag_without_bumping_or_recommit(
    release_sandbox, capsys
):
    sandbox = release_sandbox
    original_network = release._git_network

    def refuse_tag_push(*args, **kwargs):
        if args[:1] == ("push",) and "v1.5.6" in args:
            raise RuntimeError("simulated tag push failure")
        return original_network(*args, **kwargs)

    monkeypatch = sandbox.monkeypatch
    monkeypatch.setattr(release, "_git_network", refuse_tag_push)
    with pytest.raises(RuntimeError, match="simulated tag push failure"):
        release.main(["--skip-tests", "--no-browser"])
    released_head = _run_git(sandbox.repo, "rev-parse", "HEAD")
    assert release.read_version(sandbox.models) == "1.5.6"
    assert _subjects(sandbox) == ["Release v1.5.6", "Initial"]
    assert _run_git(sandbox.repo, "rev-parse", "v1.5.6^{commit}") == released_head
    assert _bare_rev(sandbox, "refs/heads/main") == released_head
    assert _run_git(sandbox.repo, "--git-dir", str(sandbox.bare), "tag", "--list", "v1.5.6") == ""
    assert "只会补推标签" in capsys.readouterr().err

    monkeypatch.setattr(release, "_git_network", original_network)
    assert release.main(["--skip-tests", "--no-browser"]) == 0
    assert release.read_version(sandbox.models) == "1.5.6"
    assert _run_git(sandbox.repo, "rev-parse", "HEAD") == released_head
    assert _subjects(sandbox) == ["Release v1.5.6", "Initial"]
    assert _bare_rev(sandbox, "refs/heads/main") == released_head
    assert _remote_tag_commit(sandbox, "v1.5.6") == released_head
    assert "从断点继续" in capsys.readouterr().out


def test_one_click_release_refuses_stale_or_dirty_pending_tag(release_sandbox):
    sandbox = release_sandbox
    assert release.main(["--skip-tests", "--no-browser"]) == 0
    released_head = _run_git(sandbox.repo, "rev-parse", "HEAD")
    # 模拟远端标签丢失但本地标签仍在；之后又出现未纳入该标签的本地提交。
    _run_git(sandbox.repo, "push", "origin", ":refs/tags/v1.5.6")
    (sandbox.repo / "README.md").write_text("unreleased change\n", encoding="utf-8", newline="\n")
    _run_git(sandbox.repo, "add", "README.md")
    _run_git(sandbox.repo, "commit", "-m", "Local change after tag")
    moved_head = _run_git(sandbox.repo, "rev-parse", "HEAD")
    with pytest.raises(RuntimeError, match="同一版本发布成不同内容"):
        release.main(["--skip-tests", "--no-browser"])
    assert _run_git(sandbox.repo, "rev-parse", "HEAD") == moved_head
    assert _bare_rev(sandbox, "refs/heads/main") == released_head

    # 标签与 HEAD 一致但工作区仍有改动时，也不把改动漏在已创建的发布标签之外。
    _run_git(sandbox.repo, "reset", "--hard", released_head)
    (sandbox.repo / "README.md").write_text("dirty pending release\n", encoding="utf-8", newline="\n")
    with pytest.raises(RuntimeError, match="工作区还有未提交改动"):
        release.main(["--skip-tests", "--no-browser"])
    assert _run_git(sandbox.repo, "rev-parse", "HEAD") == released_head
    assert _bare_rev(sandbox, "refs/heads/main") == released_head
