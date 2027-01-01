"""单文件自更新的后台安装器：供界面进程和脱离后的安装 worker 共用。

安全边界：
* 只有 update_signing 已验签的清单、且大小/哈希都吻合的包才能下载和进入这里；
* target 是当前正在运行的单文件 exe；先把旧版本备份到用户缓存，再替换；
* 新版本通过一次隐藏的启动自检才算成功，否则原子回滚旧 exe。
此模块只依赖标准库（不含 Qt）。
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional

STAGED_NAME = "HuangLatinToolbox.exe"
HEALTH_FLAG = "--update-health-check"
ENV_CACHE_DIR = "HUANGLATIN_UPDATE_CACHE"
JOB_SCHEMA = 1


class UpdateInstallError(RuntimeError):
    """安装阶段的可读错误；界面和 worker 日志用它说明原因。"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def update_cache_root() -> Path:
    explicit = os.environ.get(ENV_CACHE_DIR, "").strip()
    if explicit:
        return Path(explicit).expanduser().resolve()
    local = os.environ.get("LOCALAPPDATA", "").strip()
    base = Path(local) if local else Path.home() / ".huanglatin-toolbox"
    return (base / "HuangLatinToolbox").resolve()


def ensure_cache_layout(root: Optional[Path] = None) -> Path:
    base = (root or update_cache_root()).resolve()
    for name in ("download", "jobs", "worker", "backup", "logs", "health", "results"):
        (base / name).mkdir(parents=True, exist_ok=True)
    return base


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".{secrets.token_hex(4)}.tmp")
    temporary.write_text(json.dumps(dict(payload), ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def read_json(path: Path) -> Optional[dict[str, Any]]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def sha256_file(path: Path, *, progress=None, cancel=None) -> str:
    digest = hashlib.sha256()
    total = path.stat().st_size
    done = 0
    with path.open("rb") as handle:
        while True:
            if cancel is not None and cancel.is_set():
                raise UpdateInstallError("已取消下载")
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            done += len(chunk)
            if progress is not None:
                progress(done, total)
    return digest.hexdigest()


def verify_staged_file(path: Path, expected_sha256: str, expected_size: int) -> None:
    if not path.is_file():
        raise UpdateInstallError("更新包尚未下载完整")
    size = path.stat().st_size
    if size != expected_size:
        raise UpdateInstallError(f"更新包大小不符：期望 {expected_size}，实际 {size}")
    actual = sha256_file(path)
    if actual.lower() != str(expected_sha256).lower():
        raise UpdateInstallError("更新包 SHA-256 校验失败")


def staged_path(sha256: str, root: Optional[Path] = None) -> Path:
    normalized = str(sha256 or "").lower()
    if len(normalized) != 64 or any(c not in "0123456789abcdef" for c in normalized):
        raise UpdateInstallError("更新包哈希格式无效")
    base = (root or update_cache_root()).resolve()
    return base / "download" / normalized[:16] / "HuangLatinToolbox.exe"


def save_verified_staged(
    temporary: Path, expected_sha256: str, expected_size: int, *, root: Optional[Path] = None
) -> Path:
    base = ensure_cache_layout(root)
    verify_staged_file(temporary, expected_sha256, expected_size)
    destination = staged_path(expected_sha256, base)
    destination.parent.mkdir(parents=True, exist_ok=True)
    os.replace(temporary, destination)
    return destination


def clean_staged(*, root: Optional[Path] = None, keep_sha256: str = "") -> None:
    base = (root or update_cache_root()).resolve() / "download"
    if not base.exists():
        return
    keep = keep_sha256.lower()
    for child in base.iterdir():
        try:
            if keep and child.name == keep[:16] and child.is_dir():
                continue
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
        except OSError:
            pass


def _wait_for_pids(pids: list[int], timeout: float, log) -> None:
    if not pids:
        return
    if os.name == "nt":
        synchronize = 0x00100000
        handles = []
        try:
            for pid in pids:
                if pid <= 0 or pid == os.getpid():
                    continue
                handle = ctypes.windll.kernel32.OpenProcess(synchronize, False, int(pid))
                if handle:
                    handles.append(handle)
            deadline = time.monotonic() + timeout
            for handle in handles:
                remaining = max(0.0, deadline - time.monotonic())
                result = ctypes.windll.kernel32.WaitForSingleObject(handle, int(remaining * 1000))
                if result != 0:
                    raise UpdateInstallError("原版本未在限定时间内退出，暂未替换")
        finally:
            for handle in handles:
                try:
                    ctypes.windll.kernel32.CloseHandle(handle)
                except Exception:
                    pass
        return
    deadline = time.monotonic() + timeout
    for pid in pids:
        while _pid_alive(pid) and time.monotonic() < deadline:
            time.sleep(0.2)
        if _pid_alive(pid):
            raise UpdateInstallError("原版本未在限定时间内退出，暂未替换")


def _pid_alive(pid: int) -> bool:
    if pid <= 0 or pid == os.getpid():
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _replace_with_retry(source: Path, destination: Path, timeout: float, log) -> None:
    deadline = time.monotonic() + timeout
    last_error: Optional[OSError] = None
    while True:
        try:
            os.replace(source, destination)
            return
        except PermissionError as exc:
            last_error = exc
            if time.monotonic() >= deadline:
                break
            time.sleep(0.25)
        except OSError as exc:
            last_error = exc
            if time.monotonic() >= deadline:
                break
            time.sleep(0.25)
    raise UpdateInstallError(f"无法替换程序文件（可能仍被占用）：{last_error}")


def _remove_quietly(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _health_check(target: Path, token: str, root: Path, timeout: float, log) -> None:
    if len(token) != 32 or any(c not in "0123456789abcdef" for c in token):
        raise UpdateInstallError("启动自检令牌无效")
    health_file = root / "health" / f"{token}.json"
    _remove_quietly(health_file)
    environment = dict(os.environ)
    environment[ENV_CACHE_DIR] = str(root)
    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    process = subprocess.Popen(
        [str(target), HEALTH_FLAG, token],
        env=environment,
        creationflags=creationflags,
        close_fds=True,
    )
    log(f"已启动新版本自检 pid={process.pid}")
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
        raise UpdateInstallError("新版本启动自检超时，已结束自检进程") from exc
    payload = read_json(health_file)
    _remove_quietly(health_file)
    if process.returncode != 0 or not payload or payload.get("token") != token or payload.get("ok") is not True:
        raise UpdateInstallError(f"新版本启动自检未通过（退出码 {process.returncode}）")


def _job_logger(log_path: Path):
    log_path.parent.mkdir(parents=True, exist_ok=True)

    def log(message: str) -> None:
        try:
            with log_path.open("a", encoding="utf-8") as handle:
                handle.write(f"[{utc_now()}] {message}\n")
        except OSError:
            pass

    return log


def write_result(result: Mapping[str, Any], root: Optional[Path] = None) -> None:
    base = ensure_cache_layout(root)
    _write_json(base / "results" / "latest.json", {**result, "finished_at": utc_now()})


def run_update_job(job_path: Path, *, root: Optional[Path] = None) -> dict[str, Any]:
    """worker 的实际工作函数；返回结果并尽量不抛异常（失败也写成结果）。"""
    job_path = Path(job_path).resolve()
    job = read_json(job_path) or {}
    base = (root or job_path.parent.parent).resolve()
    log = _job_logger(base / "logs" / "worker.log")
    result: dict[str, Any] = {
        "status": "failed",
        "job_id": str(job.get("job_id") or ""),
        "old_version": str(job.get("old_version") or ""),
        "new_version": str(job.get("new_version") or ""),
        "message": "",
        "log_path": str(base / "logs" / "worker.log"),
    }
    log(f"worker 开始，任务 {job_path.name}")

    def fail(message: str, status: str = "failed") -> dict[str, Any]:
        result["status"] = status
        result["message"] = message
        log(f"结果 {status}：{message}")
        # 任务已经得到终态：清掉待安装标记与本次暂存包，避免下次退出/启动
        # 对同一失败版本自动重试；成功与回滚都不再需要下载缓存。
        _remove_quietly(base / "pending.json")
        clean_staged(root=base)
        write_result(result, base)
        return result

    if job.get("schema") != JOB_SCHEMA or not job.get("job_id"):
        return fail("更新任务格式无效")
    if not job.get("target_exe") or not job.get("staged_exe") or not job.get("expected_sha256"):
        return fail("更新任务缺少必要字段")
    target = Path(str(job["target_exe"])).resolve()
    staged = Path(str(job["staged_exe"])).resolve()
    expected_sha = str(job["expected_sha256"]).lower()
    expected_size = int(job.get("expected_size") or 0)
    try:
        if not target.is_file():
            raise UpdateInstallError(f"当前程序文件不存在：{target}")
        if not staged.is_file():
            raise UpdateInstallError("暂存的更新包不存在，请重新下载")
        try:
            staged.relative_to(base)
        except ValueError as exc:
            raise UpdateInstallError("暂存路径不在更新缓存内") from exc
        try:
            verify_staged_file(staged, expected_sha, expected_size)
        except UpdateInstallError as exc:
            raise UpdateInstallError(str(exc)) from exc
        old_sha = sha256_file(target)
        if job.get("old_sha256") and str(job["old_sha256"]).lower() != old_sha:
            raise UpdateInstallError("当前程序文件与准备更新时不一致，已取消安装")
        if old_sha == expected_sha:
            return fail("当前已是更新包中的版本，无需替换", "installed")

        if job.get("wait_for_parent", True):
            pids = [int(pid) for pid in job.get("wait_pids", []) if int(pid) > 0]
            log(f"等待原版本退出：{pids}")
            _wait_for_pids(pids, float(job.get("wait_timeout", 45.0)), log)
        if job.get("test_fault") == "before_replace":
            raise UpdateInstallError("测试注入：替换前失败")

        backup_dir = base / "backup"
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup = backup_dir / f"before-{old_sha[:12]}.exe"
        if not backup.is_file() or sha256_file(backup) != old_sha:
            shutil.copy2(target, backup)
            if sha256_file(backup) != old_sha:
                raise UpdateInstallError("旧版本备份校验失败，未替换程序")
        log(f"已备份旧版本：{backup.name}")

        temporary = target.with_name(f".{target.stem}.update-{job['job_id']}.exe")
        _remove_quietly(temporary)
        shutil.copy2(staged, temporary)
        try:
            verify_staged_file(temporary, expected_sha, expected_size)
            if job.get("test_fault") == "after_replace":
                # fault 应在替换后触发；这里先让替换发生，再由外层捕获。
                pass
        except Exception:
            _remove_quietly(temporary)
            raise

        replaced = False
        try:
            _replace_with_retry(temporary, target, float(job.get("replace_timeout", 25.0)), log)
            replaced = True
            log(f"已原子替换 {target}")
            if job.get("test_fault") == "after_replace":
                raise UpdateInstallError("测试注入：替换后自检失败")
            if job.get("test_fault") == "health":
                raise UpdateInstallError("测试注入：新版本启动失败")
            if job.get("health_probe", True):
                _health_check(
                    target,
                    str(job.get("health_token") or secrets.token_hex(16)),
                    base,
                    float(job.get("health_timeout", 75.0)),
                    log,
                )
                log("新版本启动自检通过")
            if sha256_file(target) != expected_sha:
                raise UpdateInstallError("替换后的程序哈希不符")
        except Exception as exc:
            _remove_quietly(temporary)
            if not replaced:
                raise
            log(f"安装后验证失败，开始回滚：{exc}")
            rollback_temp = target.with_name(f".{target.stem}.rollback-{job['job_id']}.exe")
            try:
                shutil.copy2(backup, rollback_temp)
                if sha256_file(rollback_temp) != old_sha:
                    raise UpdateInstallError("回滚副本损坏")
                _replace_with_retry(rollback_temp, target, float(job.get("replace_timeout", 25.0)), log)
                if sha256_file(target) != old_sha:
                    raise UpdateInstallError("回滚后程序哈希仍不符")
                log("已恢复旧版本")
                return fail(f"新版本未通过验证，已自动恢复到旧版本：{exc}", "rolled_back")
            except Exception as rollback_error:
                log(f"自动回滚失败：{rollback_error}")
                try:
                    _write_json(
                        base / "results" / "rollback-needed.json",
                        {"target_exe": str(target), "backup_exe": str(backup), "old_sha256": old_sha, "error": str(rollback_error)},
                    )
                except OSError:
                    pass
                return fail(
                    f"新版本验证失败且自动回滚失败：{rollback_error}。可从备份手动恢复：{backup}",
                    "rollback_failed",
                )
        log("更新成功")
        if job.get("relaunch") and os.environ.get("HUANGLATIN_UPDATE_TEST_NO_RELAUNCH") != "1":
            try:
                relaunch_flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                subprocess.Popen([str(target)], cwd=str(target.parent), env=dict(os.environ), creationflags=relaunch_flags, close_fds=True)
                log("已请求重新启动新版本")
            except OSError as exc:
                log(f"已更新但重新启动失败：{exc}")
        # 成功的暂存包可清理；保留最后一次备份，供极端情况下手动恢复。
        try:
            staged.parent.rmdir()
        except OSError:
            pass
        _remove_quietly(base / "pending.json")
        result.update(status="installed", message="更新已安全安装")
        write_result(result, base)
        return result
    except Exception as exc:  # noqa: BLE001 - worker 必须落盘结果
        log(traceback.format_exc())
        return fail(str(exc))


def parse_health_token(argv: Optional[list[str]] = None) -> str:
    args = list(sys.argv[1:] if argv is None else argv)
    for index, value in enumerate(args):
        if value == HEALTH_FLAG and index + 1 < len(args):
            token = str(args[index + 1]).strip().lower()
            if len(token) == 32 and all(c in "0123456789abcdef" for c in token):
                return token
    return ""


def complete_health_check(token: str, *, root: Optional[Path] = None) -> bool:
    """新版本启动到 Qt 事件循环后调用：写自检回执，worker 据此保留新版本。"""
    if not token:
        return False
    try:
        base = ensure_cache_layout(root)
        _write_json(
            base / "health" / f"{token}.json",
            {
                "token": token,
                "ok": True,
                "pid": os.getpid(),
                # PyInstaller 单文件成品由引导进程解包后再拉起子进程写回执。
                # 发布烟测据此把回执对应回它亲自启动的引导进程。
                "parent_pid": os.getppid(),
                "at": utc_now(),
            },
        )
        return True
    except OSError:
        return False


def create_install_job(
    target_exe: Path,
    *,
    old_version: str,
    new_version: str,
    staged_exe: Path,
    expected_sha256: str,
    expected_size: int,
    old_sha256: str,
    root: Optional[Path] = None,
    wait_pids: Optional[list[int]] = None,
    wait_timeout: float = 45.0,
    health_probe: bool = True,
    test_fault: str = "",
    relaunch: bool = False,
) -> Path:
    base = ensure_cache_layout(root)
    token = secrets.token_hex(16)
    job_id = secrets.token_hex(6)
    payload = {
        "schema": JOB_SCHEMA,
        "job_id": job_id,
        "created_at": utc_now(),
        "target_exe": str(Path(target_exe).resolve()),
        "staged_exe": str(staged_exe.resolve()),
        "old_version": str(old_version),
        "new_version": str(new_version),
        "old_sha256": str(old_sha256).lower(),
        "expected_sha256": str(expected_sha256).lower(),
        "expected_size": int(expected_size),
        "wait_pids": list(wait_pids or []),
        "wait_timeout": float(wait_timeout),
        "health_token": token,
        "health_probe": bool(health_probe),
        "replace_timeout": 25.0,
        "test_fault": str(test_fault),
        "relaunch": bool(relaunch),
    }
    job_path = base / "jobs" / f"{job_id}.json"
    _write_json(job_path, payload)
    return job_path


def launch_detached_worker(job_path: Path, *, root: Optional[Path] = None, test_no_detach: bool = False) -> subprocess.Popen:
    """冻结版把当前 exe 复制成独立 worker 后启动；旧进程随后退出，worker 才能替换它。"""
    base = ensure_cache_layout(root)
    job = read_json(job_path) or {}
    if not job:
        raise UpdateInstallError("未能读取更新任务")
    env = dict(os.environ)
    env[ENV_CACHE_DIR] = str(base)
    creationflags = 0
    kwargs: dict[str, Any] = dict(env=env, close_fds=True)
    if getattr(sys, "frozen", False):
        worker_dir = base / "worker" / str(job.get("job_id") or secrets.token_hex(6))
        worker_dir.mkdir(parents=True, exist_ok=True)
        worker_exe = worker_dir / "HuangLatinToolbox-update-worker.exe"
        try:
            shutil.copy2(Path(sys.executable), worker_exe)
        except OSError as exc:
            raise UpdateInstallError(f"无法准备更新 worker：{exc}") from exc
        command = [str(worker_exe), "--apply-update", str(job_path)]
        if os.name == "nt" and not test_no_detach:
            creationflags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        kwargs["stdin"] = subprocess.DEVNULL
        kwargs["stdout"] = subprocess.DEVNULL
        kwargs["stderr"] = subprocess.DEVNULL
    else:
        main_script = Path(__file__).resolve().parent.parent / "main.py"
        command = [sys.executable, str(main_script), "--apply-update", str(job_path)]
        kwargs["cwd"] = str(main_script.parent)
        if test_no_detach:
            kwargs["stdout"] = subprocess.PIPE
            kwargs["stderr"] = subprocess.PIPE
        else:
            kwargs["stdin"] = subprocess.DEVNULL
            kwargs["stdout"] = subprocess.DEVNULL
            kwargs["stderr"] = subprocess.DEVNULL
    return subprocess.Popen(command, creationflags=creationflags, **kwargs)
