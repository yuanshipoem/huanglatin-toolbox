"""在干净缓存目录启动打包后的 GUI，等待真实健康回执和自行退出。

这不是导入源码的单元测试：它只运行交付给用户的 exe，用于发布前确认
PyInstaller 单文件解包、Qt 启动和更新自检入口都在成品中可用。
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Mapping, Optional


HEALTH_FLAG = "--update-health-check"
ENV_CACHE_DIR = "HUANGLATIN_UPDATE_CACHE"


def read_health_receipt(
    path: Path, token: str, pid: int, *, allow_legacy_bootstrap: bool = False
) -> Optional[Mapping[str, Any]]:
    """只接受与本次启动进程对应的成功回执；半截、旧令牌或失败回执都无效。

    PyInstaller 单文件成品实际由引导进程解包后拉起子进程，回执里的
    `pid` 是子进程；`parent_pid` 才是本模块 Popen 拿到的引导进程。
    直接运行脚本或非单文件构建时两者相同，仍接受直接匹配的 `pid`。
    升级烟测还要验证旧版安装包；v1.5.9–v1.5.13 的回执尚无 `parent_pid`，
    只在该兼容开关下接受非零子进程 pid（仍必须匹配本次随机令牌与成功标记）。
    """
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    if (
        payload.get("token") != token
        or payload.get("ok") is not True
        or (
            payload.get("pid") != pid
            and payload.get("parent_pid") != pid
            and not (
                allow_legacy_bootstrap
                and "parent_pid" not in payload
                and type(payload.get("pid")) is int
                and payload["pid"] > 0
            )
        )
        or not isinstance(payload.get("at"), str)
        or not payload["at"]
    ):
        return None
    return payload


def _stop_process_tree(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=False,
        )
    if process.poll() is None:
        process.kill()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def smoke_release(executable: Path, timeout: float = 75.0) -> tuple[bool, str]:
    """运行打包成品；成功需要真实健康回执、零退出码且没有遗留进程。"""
    exe = Path(executable).resolve()
    if not exe.is_file():
        return False, f"找不到待检查的打包程序：{exe}"
    if timeout <= 0:
        return False, "超时时间必须大于 0 秒"

    cache_root = Path(tempfile.mkdtemp(prefix="huanglatin-release-smoke-")).resolve()
    token = secrets.token_hex(16)
    receipt = cache_root / "health" / f"{token}.json"
    process: Optional[subprocess.Popen[bytes]] = None
    try:
        environment = dict(os.environ)
        environment[ENV_CACHE_DIR] = str(cache_root)
        environment["PYTHONUTF8"] = "1"
        # 不碰桌面正式实例的单实例锁，也不让测试残留阻止下一次发布烟测。
        environment["HUANGLATIN_INSTANCE_KEY"] = f"release-smoke-{token[:12]}"
        # CI 的测试 job 使用 offscreen；交付物烟测应走真实 Windows GUI 平台。
        environment.pop("QT_QPA_PLATFORM", None)
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        process = subprocess.Popen(
            [str(exe), HEALTH_FLAG, token],
            cwd=str(exe.parent),
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            close_fds=True,
            creationflags=creationflags,
        )
        deadline = time.monotonic() + timeout
        payload: Optional[Mapping[str, Any]] = None
        while time.monotonic() < deadline:
            payload = read_health_receipt(receipt, token, process.pid, allow_legacy_bootstrap=True)
            if process.poll() is not None:
                break
            time.sleep(0.2)

        if process.poll() is None:
            _stop_process_tree(process)
            return False, f"打包程序在 {timeout:g} 秒内没有完成健康自检并退出"

        returncode = process.returncode
        try:
            _stdout, stderr = process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            _stop_process_tree(process)
            return False, "打包程序输出管道没有随主进程关闭"
        payload = read_health_receipt(receipt, token, process.pid, allow_legacy_bootstrap=True)
        if returncode != 0:
            detail = (stderr or b"").decode("utf-8", errors="replace").strip()[-1200:]
            return False, f"打包程序健康自检退出码 {returncode}" + (f"：{detail}" if detail else "")
        if payload is None:
            return False, "打包程序退出码为 0，但没有写出与本进程匹配的健康回执"
        return True, f"{exe.name} 已真实启动（pid={process.pid}），回执有效并自行退出"
    except OSError as exc:
        return False, f"无法启动打包程序：{exc}"
    except subprocess.SubprocessError as exc:
        return False, f"运行打包程序时外部进程失败：{exc}"
    finally:
        if process is not None and process.poll() is None:
            _stop_process_tree(process)
        shutil.rmtree(cache_root, ignore_errors=True)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="烟测真实打包后的黄拉丁工具箱")
    parser.add_argument("--exe", required=True, type=Path, help="打包后的可执行文件")
    parser.add_argument("--timeout", type=float, default=75.0, help="等待启动并退出的秒数")
    args = parser.parse_args(argv)
    ok, message = smoke_release(args.exe, args.timeout)
    print(("烟测通过：" if ok else "烟测失败：") + message, file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
