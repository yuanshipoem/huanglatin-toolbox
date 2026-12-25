"""一键发布：本地快检 → 提交 → 推到 GitHub → 打版本标签 → 触发 Action。

用法（项目根目录）：
    .venv\\Scripts\\python.exe tools\\one_click_release.py [--skip-tests] [--no-browser]

双击根目录的「一键发布.cmd」效果相同。
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
MODELS_PATH = PROJECT_DIR / "core" / "models.py"
DEFAULT_REMOTE = "https://github.com/yuanshipoem/huanglatin-toolbox.git"
REPO_WEB = "https://github.com/yuanshipoem/huanglatin-toolbox"
ACTIONS_URL = f"{REPO_WEB}/actions"
RELEASES_URL = f"{REPO_WEB}/releases"
VERSION_LINE_RE = re.compile(r'^APP_VERSION\s*=\s*["\'](\d+\.\d+\.\d+)["\']\s*$', re.MULTILINE)
VERSION_REPLACE_RE = re.compile(r'^(APP_VERSION\s*=\s*)(["\'])(\d+\.\d+\.\d+)\2([ \t]*)(\r?)$', re.MULTILINE)
NETWORK_RETRY_ATTEMPTS = 3
NETWORK_RETRY_DELAY = 2.0
_TRANSIENT_GIT_ERROR_MARKERS = (
    "could not resolve host",
    "could not resolve hostname",
    "failed to connect",
    "connection timed out",
    "operation timed out",
    "timed out",
    "timeout",
    "connection reset",
    "connection was reset",
    "connection closed",
    "remote end hung up unexpectedly",
    "early eof",
    "unexpected disconnect",
    "transfer closed",
    "network is unreachable",
    "temporary failure in name resolution",
    "ssl_connect",
    "ssl_error_syscall",
    "openssl_connect",
    "gnutls_handshake",
    "proxy connect aborted",
    "schannel:",
    "http/2 stream",
    "returned error: 429",
    "returned error: 500",
    "returned error: 502",
    "returned error: 503",
    "returned error: 504",
    "recv failure",
    "send failure",
)


def _read_models_text(models_path: Path) -> str:
    with Path(models_path).open("r", encoding="utf-8", newline="") as handle:
        return handle.read()


def read_version(models_path: Path | None = None) -> str:
    models_path = MODELS_PATH if models_path is None else models_path
    text = _read_models_text(models_path)
    match = VERSION_LINE_RE.search(text)
    if not match:
        raise RuntimeError(f"找不到 APP_VERSION：{models_path}")
    return match.group(1)


def bump_patch(version: str) -> str:
    parts = [int(part) for part in version.split(".")]
    if len(parts) != 3:
        raise ValueError(f"无法升级版本号：{version}")
    return f"{parts[0]}.{parts[1]}.{parts[2] + 1}"


def render_version(models_text: str, version: str) -> str:
    def replace(match: re.Match[str]) -> str:
        return f'{match.group(1)}"{version}"{match.group(4)}{match.group(5)}'

    updated, count = VERSION_REPLACE_RE.subn(replace, models_text, count=1)
    if count != 1:
        raise RuntimeError("无法在 core/models.py 中找到唯一一行 APP_VERSION")
    return updated


def write_version(version: str, models_path: Path | None = None) -> None:
    path = Path(MODELS_PATH if models_path is None else models_path)
    text = _read_models_text(path)
    with path.open("w", encoding="utf-8", newline="") as handle:
        handle.write(render_version(text, version))


def resolve_remote(existing: str | None, default: str = DEFAULT_REMOTE) -> str:
    return (existing or "").strip() or default


def _run(
    args: list[str],
    *,
    cwd: Path = PROJECT_DIR,
    check: bool = True,
    quiet: bool = False,
) -> subprocess.CompletedProcess:
    if not quiet:
        print("> " + " ".join(args), flush=True)
    completed = subprocess.run(args, cwd=str(cwd), text=True, capture_output=True, encoding="utf-8", errors="replace")
    if not quiet:
        if completed.stdout.strip():
            print(completed.stdout.rstrip(), flush=True)
        if completed.stderr.strip():
            print(completed.stderr.rstrip(), file=sys.stderr, flush=True)
    if check and completed.returncode != 0:
        raise RuntimeError(f"命令失败（退出码 {completed.returncode}）：{' '.join(args)}")
    return completed


def _git(*args: str, check: bool = True, quiet: bool = False) -> subprocess.CompletedProcess:
    return _run(["git", *args], cwd=PROJECT_DIR, check=check, quiet=quiet)


def _is_transient_git_error(text: str) -> bool:
    lowered = str(text or "").lower()
    return any(marker in lowered for marker in _TRANSIENT_GIT_ERROR_MARKERS)


def _emit_git_output(completed: subprocess.CompletedProcess) -> None:
    if completed.stdout and completed.stdout.strip():
        print(completed.stdout.rstrip(), flush=True)
    if completed.stderr and completed.stderr.strip():
        print(completed.stderr.rstrip(), file=sys.stderr, flush=True)


def _git_network(
    *args: str,
    attempts: int | None = None,
    delay: float | None = None,
    sleeper=None,
) -> subprocess.CompletedProcess:
    """查询或推送远端；仅对可重试的网络错误做有限退避，认证/冲突失败立即报错。"""
    max_attempts = NETWORK_RETRY_ATTEMPTS if attempts is None else attempts
    if max_attempts < 1:
        raise ValueError("Git 网络重试次数至少为 1")
    initial_delay = NETWORK_RETRY_DELAY if delay is None else delay
    wait = time.sleep if sleeper is None else sleeper
    print("> git " + " ".join(args), flush=True)
    for attempt in range(1, max_attempts + 1):
        completed = _git(*args, check=False, quiet=True)
        if completed.returncode == 0:
            _emit_git_output(completed)
            return completed
        detail = "\n".join(
            part.strip() for part in (completed.stderr or "", completed.stdout or "") if part and part.strip()
        )
        if _is_transient_git_error(detail) and attempt < max_attempts:
            pause = initial_delay * (2 ** (attempt - 1))
            first_line = next((line.strip() for line in detail.splitlines() if line.strip()), "无错误详情")
            print(
                f"  Git 网络操作未成功（第 {attempt}/{max_attempts} 次）：{first_line}；{pause:g} 秒后重试",
                file=sys.stderr,
                flush=True,
            )
            wait(pause)
            continue
        _emit_git_output(completed)
        suffix = f"\n{detail}" if detail else ""
        raise RuntimeError(
            f"命令失败（退出码 {completed.returncode}）：git {' '.join(args)}{suffix}"
        )
    raise AssertionError("unreachable")


def ensure_remote(project_dir: Path = PROJECT_DIR) -> str:
    current = _git("remote", "get-url", "origin", check=False, quiet=True)
    if current.returncode != 0:
        url = resolve_remote(None)
        _git("remote", "add", "origin", url)
        print(f"已添加远端 origin：{url}", flush=True)
        return url
    url = (current.stdout or "").strip()
    if not url:
        url = resolve_remote(None)
        _git("remote", "set-url", "origin", url)
    return url


def tag_exists_local(tag: str) -> bool:
    return _git("rev-parse", "-q", "--verify", f"refs/tags/{tag}", check=False).returncode == 0


def tag_exists_remote(tag: str) -> bool:
    result = _git_network("ls-remote", "--tags", "origin", f"refs/tags/{tag}")
    return bool((result.stdout or "").strip())


def _revision(ref: str) -> str:
    result = _git("rev-parse", "--verify", f"{ref}^{{commit}}", quiet=True)
    return (result.stdout or "").strip()


def _worktree_changes() -> str:
    return (_git("status", "--porcelain", quiet=True).stdout or "").strip()


def next_available_version(current: str) -> str:
    """当前版本的标签已存在时，自动升 patch 版。"""
    version = current
    while tag_exists_local(f"v{version}") or tag_exists_remote(f"v{version}"):
        version = bump_patch(version)
    return version


def find_python(project_dir: Path = PROJECT_DIR, fallback: str | None = None) -> str:
    """优先用项目自己的 .venv；工作区在上级目录放 .venv 时也兼容。"""
    candidates = (
        project_dir / ".venv" / "Scripts" / "python.exe",
        project_dir.parent / ".venv" / "Scripts" / "python.exe",
    )
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return fallback or sys.executable


def preflight_python() -> list[str]:
    return [find_python()]


def run_preflight() -> None:
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONIOENCODING": "utf-8"}
    print("\n== 发布前快检（编译 / pytest / 离屏自检） ==", flush=True)
    completed = subprocess.run(preflight_python() + ["tools/preflight.py"], cwd=str(PROJECT_DIR), env=env)
    if completed.returncode != 0:
        raise RuntimeError("发布前快检未通过，已取消发布")


def current_branch() -> str:
    result = _git("rev-parse", "--abbrev-ref", "HEAD")
    branch = (result.stdout or "").strip()
    if not branch or branch == "HEAD":
        raise RuntimeError("当前不在任何分支上，无法发布")
    return branch


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    skip_tests = "--skip-tests" in args
    open_browser = "--no-browser" not in args

    print(f"项目目录：{PROJECT_DIR}", flush=True)
    branch = current_branch()
    if branch != "main":
        raise RuntimeError(f"当前分支是 {branch}，请先切回 main 再发布")

    ensure_remote()

    version = read_version()
    tag = f"v{version}"
    resuming = tag_exists_local(tag) and not tag_exists_remote(tag)
    if resuming:
        head = _revision("HEAD")
        tagged = _revision(tag)
        if tagged != head:
            raise RuntimeError(
                f"本地标签 {tag} 指向 {tagged[:12]}，当前 HEAD 是 {head[:12]}；"
                "为避免把同一版本发布成不同内容，请确认后手工处理该标签"
            )
        if _worktree_changes():
            raise RuntimeError(
                f"本地标签 {tag} 尚未推送，但工作区还有未提交改动；"
                "请先提交或清理这些改动，避免它们漏出本次已创建的发布标签"
            )
        target = version
        print(f"检测到上次发布未完成：本地标签 {tag} 待推送，将从断点继续。", flush=True)
    else:
        target = next_available_version(version)
        if target != version:
            print(f"标签 v{version} 已存在，自动升级版本号：{version} → {target}", flush=True)
            write_version(target)
        else:
            print(f"本次发布版本：v{version}", flush=True)

    if not skip_tests:
        run_preflight()

    target_tag = f"v{target}"
    if not resuming:
        # 未提交改动一并打包进本次发布；版本号升级也会在这里被提交。
        _git("add", "-A")
        diff = _git("diff", "--cached", "--quiet", check=False)
        if diff.returncode != 0:
            _git("commit", "-m", f"Release {target_tag}")

    print("\n== 推送到 GitHub ==", flush=True)
    try:
        _git_network("push", "-u", "origin", "main")
    except RuntimeError:
        print(
            f"本次发布的本地提交与版本号 {target} 已保留；网络恢复后重新运行脚本会从当前断点继续，"
            "不会重复提交。",
            file=sys.stderr,
            flush=True,
        )
        raise

    print("\n== 创建并推送版本标签 ==", flush=True)
    if not tag_exists_local(target_tag):
        _git("tag", target_tag, "-m", f"Release {target_tag}")
    else:
        head = _revision("HEAD")
        if _revision(target_tag) != head:
            raise RuntimeError(
                f"本地标签 {target_tag} 与当前发布提交不一致，停止推送；请先确认是否需要手工处理"
            )
    try:
        _git_network("push", "origin", target_tag)
    except RuntimeError:
        print(
            f"标签 {target_tag} 已创建在本地，main 也已推送；网络恢复后重新运行脚本只会补推标签，"
            "不会升级版本或重复提交。",
            file=sys.stderr,
            flush=True,
        )
        raise

    print("\n发布已触发。", flush=True)
    print(f"查看进度：{ACTIONS_URL}", flush=True)
    print(f"下载安装包：{RELEASES_URL}", flush=True)
    if open_browser:
        try:
            webbrowser.open(ACTIONS_URL)
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n已取消。", file=sys.stderr)
        raise SystemExit(130)
    except Exception as exc:
        print(f"\n发布失败：{exc}", file=sys.stderr)
        raise SystemExit(1)
