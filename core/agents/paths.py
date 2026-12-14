"""数据源路径定位：找到别人电脑上 WorkBuddy / Harness 的真实数据目录。

「打包给别人用」的核心难点在这里：这两家的数据目录不是写死的，
而是各有一套解析规则。本模块把这些规则收拢到一处，按可靠度从高到低
依次探测，返回「候选路径 + 依据」，界面据此展示、用户据此手动兜底。

WorkBuddy（会话转录在 <config>/.workbuddy/projects，库在 <config>/.workbuddy/workbuddy.db）：
    1. 环境变量 WORKBUDDY_CONFIG_DIR / CODEBUDDY_CONFIG_DIR（并列读取，谁有值用谁）
    2. 进程反查：枚举运行中的 WorkBuddy 主进程，从其 cmdline / cwd 反推安装目录
    3. 锚点目录 %USERPROFILE%\\.workbuddy（默认值）

DeepSeek Harness（会话在 <dsh_home>/sessions）：
    1. 环境变量 DSH_HOME
    2. 进程反查：枚举 *harness* / *dsh* 主进程，从 cmdline / cwd / 环境反推
    3. 锚点目录 ~/.dsh（默认值）
    4. 官方桌面版（Deepseek-Harness-Desktop）用 %APPDATA%\\Deepseek-Harness-Desktop\\dsh-home

所有探测都只读、可空、绝不让异常冒出去：读不到就返回空，交给手动配置兜底。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

try:
    import psutil
except Exception:  # pragma: no cover - 可选依赖
    psutil = None


@dataclass
class SourceLocation:
    """一个数据源（WorkBuddy / Harness）的定位结果。"""

    key: str                      # "workbuddy" / "harness"
    label: str                    # 给人看的名字
    paths: List[str] = field(default_factory=list)   # 候选数据目录（绝对路径）
    reasons: List[str] = field(default_factory=list)  # 与 paths 一一对应的依据

    @property
    def resolved(self) -> Optional[str]:
        """第一个真实存在的路径，即「现在要拿去读的目录」。"""
        for path in self.paths:
            if path and Path(path).is_dir():
                return path
        return None

    @property
    def found(self) -> bool:
        return self.resolved is not None


# ---- WorkBuddy ----

def _workbuddy_env_candidates() -> List[str]:
    """环境变量给的配置目录（并列读取，谁有值用谁）。"""
    out: List[str] = []
    for name in ("WORKBUDDY_CONFIG_DIR", "CODEBUDDY_CONFIG_DIR"):
        value = os.environ.get(name)
        if value:
            out.append(str(Path(value).expanduser()))
    return out


def _workbuddy_process_candidates() -> List[str]:
    """从运行中的 WorkBuddy 主进程反查数据目录。

    WorkBuddy 会把它解析出的配置目录回写进子进程环境（WORKBUDDY_CONFIG_DIR /
    CODEBUDDY_CONFIG_DIR），所以最可靠的是读进程的 environ；读不到才退回 cwd。
    """
    if psutil is None:
        return []
    out: List[str] = []
    for proc in psutil.process_iter(["name", "cmdline", "environ", "cwd"]):
        try:
            name = (proc.info.get("name") or "").lower()
            cmd = " ".join(proc.info.get("cmdline") or []).lower()
            if "workbuddy" not in name and "workbuddy" not in cmd and "codebuddy" not in cmd:
                continue
            # Electron 子进程带 --type=，主进程不带
            if "--type=" in cmd:
                continue
            env = proc.info.get("environ") or {}
            for key in ("WORKBUDDY_CONFIG_DIR", "CODEBUDDY_CONFIG_DIR"):
                value = env.get(key)
                if value and _looks_like_workbuddy_root(value):
                    out.append(str(Path(value).expanduser()))
            # cwd 只是最后兜底，且要长得像数据根才收（含 .workbuddy / workbuddy.db）
            cwd = proc.info.get("cwd")
            if cwd and _looks_like_workbuddy_root(cwd):
                out.append(str(cwd))
        except Exception:
            continue
    return out


def _looks_like_workbuddy_root(path: str) -> bool:
    """粗筛：WorkBuddy 数据根要么叫 .workbuddy，要么下面带着 workbuddy.db / projects。"""
    p = Path(path)
    if p.name in (".workbuddy", "workbuddy"):
        return True
    return (p / "workbuddy.db").is_file() or (p / "projects").is_dir()


def detect_workbuddy() -> SourceLocation:
    """按可靠度探测 WorkBuddy 数据目录（指向 .workbuddy 那一层）。"""
    paths: List[str] = []
    reasons: List[str] = []

    for path in _workbuddy_env_candidates():
        if path not in paths:
            paths.append(path)
            reasons.append("环境变量")

    for path in _workbuddy_process_candidates():
        if path and path not in paths:
            paths.append(path)
            reasons.append("运行进程")

    default = str((Path.home() / ".workbuddy"))
    if default not in paths:
        paths.append(default)
        reasons.append("默认位置")

    return SourceLocation("workbuddy", "WorkBuddy", paths, reasons)


# ---- DeepSeek Harness ----

def _harness_env_candidates() -> List[str]:
    value = os.environ.get("DSH_HOME")
    return [str(Path(value).expanduser())] if value else []


def _harness_process_candidates() -> List[str]:
    if psutil is None:
        return []
    out: List[str] = []
    for proc in psutil.process_iter(["name", "cmdline", "environ", "cwd"]):
        try:
            name = (proc.info.get("name") or "").lower()
            cmd = " ".join(proc.info.get("cmdline") or []).lower()
            if "harness" not in name and "harness" not in cmd and "dsh" not in name:
                continue
            if "--type=" in cmd:  # 跳过 Electron renderer/gpu/utility
                continue
            env = proc.info.get("environ") or {}
            value = env.get("DSH_HOME")
            if value and _looks_like_dsh_home(value):
                out.append(str(Path(value).expanduser()))
            cwd = proc.info.get("cwd")
            if cwd and _looks_like_dsh_home(cwd):
                out.append(str(cwd))
        except Exception:
            continue
    return out


def _looks_like_dsh_home(path: str) -> bool:
    """粗筛：Harness 数据根带 sessions / profiles / storages 这类特征子目录。

    注意：不能因为目录名就叫 harness 而放行——`D:\\harness` 可能是安装目录
    （里面是 DeepSeek Harness.exe、Electron 运行库），真正的数据根是 ~/.dsh
    或 dsh-home。只认「名字对得上」或「目录里真有数据特征」两种。
    """
    p = Path(path)
    if p.name in (".dsh", "dsh-home"):
        return True
    return (p / "sessions").is_dir() or (p / "profiles").is_dir() or (p / "storages").is_dir()


def _harness_anchor_candidates() -> List[str]:
    """锚点目录：官方 CLI 用 ~/.dsh；官方桌面版用 %APPDATA%\\...\\dsh-home。"""
    out = [str(Path.home() / ".dsh")]
    appdata = os.environ.get("APPDATA")
    if appdata:
        out.append(str(Path(appdata) / "Deepseek-Harness-Desktop" / "dsh-home"))
    return out


def detect_harness() -> SourceLocation:
    paths: List[str] = []
    reasons: List[str] = []

    def _accept(path: str, reason: str) -> None:
        """只有「长得像数据根」的路径才收，否则宁可交给手动兜底。

        DSH_HOME 可能被设成安装目录（D:\\harness 里是 exe 和 Electron 运行库），
        光看「目录存在」会被骗。这里用 _looks_like_dsh_home 再筛一道。
        """
        path = str(Path(path).expanduser()) if path else ""
        if not path or path in paths:
            return
        if not _looks_like_dsh_home(path):
            return
        paths.append(path)
        reasons.append(reason)

    for path in _harness_env_candidates():
        _accept(path, "环境变量")

    for path in _harness_process_candidates():
        _accept(path, "运行进程")

    for path in _harness_anchor_candidates():
        _accept(path, "默认位置")

    return SourceLocation("harness", "DeepSeek Harness", paths, reasons)


def detect_all() -> dict:
    """一次探测两个源，返回 {key: SourceLocation}。"""
    return {
        "workbuddy": detect_workbuddy(),
        "harness": detect_harness(),
    }
