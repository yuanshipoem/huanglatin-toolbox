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


def _read_models_text(models_path: Path) -> str:
    with Path(models_path).open("r", encoding="utf-8", newline="") as handle:
        return handle.read()


def read_version(models_path: Path = MODELS_PATH) -> str:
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


def write_version(version: str, models_path: Path = MODELS_PATH) -> None:
    path = Path(models_path)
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
    return _run(["git", *args], check=check, quiet=quiet)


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
    result = _git("ls-remote", "--tags", "origin", f"refs/tags/{tag}", check=False)
    return result.returncode == 0 and bool((result.stdout or "").strip())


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
    target = next_available_version(version)
    if target != version:
        print(f"标签 v{version} 已存在，自动升级版本号：{version} → {target}", flush=True)
        write_version(target)
    else:
        print(f"本次发布版本：v{version}", flush=True)

    if not skip_tests:
        run_preflight()

    # 未提交改动一并打包进本次发布；版本号升级也会在这里被提交
    _git("add", "-A")
    diff = _git("diff", "--cached", "--quiet", check=False)
    if diff.returncode != 0:
        _git("commit", "-m", f"Release v{target}")

    print("\n== 推送到 GitHub ==", flush=True)
    _git("push", "-u", "origin", "main")

    print("\n== 创建并推送版本标签 ==", flush=True)
    _git("tag", f"v{target}", "-m", f"Release v{target}")
    _git("push", "origin", f"v{target}")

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
