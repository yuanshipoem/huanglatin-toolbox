"""Harness 状态误报复现脚本。

用临时目录伪造 ~/.dsh 的结构（sessions/ 与 session_projcache/），
精确控制投影文件的 mtime 与内容，验证四种场景下 HarnessSource.collect()
给出的状态是否符合预期。

用法：
    ../.venv/Scripts/python.exe tools/repro_harness_state.py

脚本不修改用户真实的 ~/.dsh，只读写 tempfile 临时目录。
每个场景打印 PASS / FAIL，并汇总结果；全部 PASS 时退出码 0。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

# 让脚本能从 tools/ 目录直接 import 项目里的 core 包
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.agents.models import AgentState  # noqa: E402
from core.agents.sources.harness import HarnessSource  # noqa: E402

NOW = time.time()
MS = 1000.0


# ---------------------------------------------------------------------------
# 造数据辅助
# ---------------------------------------------------------------------------


def _row(val):
    """投影里每个字段的真实包装：{"ver":n,"seq":n,"val":...}。"""
    return {"ver": 1, "seq": 1, "val": val}


def make_projection(
    *,
    title: str,
    phase: str,
    turn_open: bool,
    phase_age: float,
    active_tools=None,
) -> dict:
    """按真实结构造一份投影 JSON（内容对应 record.rows）。"""
    phase_at = int((NOW - phase_age) * MS)
    return {
        "version": 7,
        "record": {
            "identity": {"cwd": "E:\\demo-workspace", "createdAt": int((NOW - 3600) * MS)},
            "rows": {
                "title": _row(title),
                "approvalState": _row({"policy": "never", "turnOpen": turn_open}),
                "workingActivity": _row(
                    {
                        "tracker": {
                            "version": 6,
                            "phase": phase,
                            "phaseStartedAt": phase_at,
                            "turnStartedAt": int((NOW - phase_age - 60) * MS),
                            "thinkingStartedAt": int((NOW - phase_age) * MS),
                            "activeTools": active_tools or [],
                            "toolCount": 3 if active_tools else 0,
                        }
                    }
                ),
                "sessionListMetadata": _row({"blank": False, "lastPromptAt": int((NOW - 3600) * MS)}),
                "subagentCatalog": _row({"inheritedEventCount": 0}),
            },
        },
    }


def make_dsh(root: Path, sessions: list[tuple[str, dict, float]]) -> Path:
    """在 root 下造 sessions/<ws>/<sid>/session.v4.jsonl.zstd 与投影 JSON。

    sessions 元素：(session_id, 投影dict, 投影mtime距今秒数)
    zstd 文件只造一个空壳（写几个字节），因为修复后不再依赖解它。
    """
    proj_dir = root / "storages" / "session_projcache" / "sessions"
    sess_dir = root / "sessions"
    proj_dir.mkdir(parents=True, exist_ok=True)
    (sess_dir / "demo").mkdir(parents=True, exist_ok=True)

    for sid, proj, proj_age in sessions:
        # 投影 JSON
        pfile = proj_dir / f"{sid}.json"
        pfile.write_text(json.dumps(proj, ensure_ascii=False), encoding="utf-8")
        os.utime(pfile, (NOW - proj_age, NOW - proj_age))

        # zstd 空壳（mtime 设为 5 分钟前，落在 WINDOW=600s 内）
        zfile = sess_dir / "demo" / sid / "session.v4.jsonl.zstd"
        zfile.parent.mkdir(parents=True, exist_ok=True)
        zfile.write_bytes(b"\x28\xb5\x2f\xfd" + b"\x00" * 64)
        os.utime(zfile, (NOW - 300, NOW - 300))
    return root


def collect(root: Path) -> list:
    """用伪造的 dsh 根跑一次 HarnessSource.collect。"""
    # _running() 里没有 psutil 就返回 True；这里显式给一个开关避免依赖真实进程
    src = HarnessSource(dsh_dir=root)
    src._running = lambda now: True  # 绕过进程探测，只测状态判定
    return src.collect(NOW)


# ---------------------------------------------------------------------------
# 四个场景
# ---------------------------------------------------------------------------


def scenario_done_session_still_present() -> tuple[bool, str]:
    """场景A：会话已 done 且投影 10 分钟没刷新 —— 不应出现在快照里。"""
    with tempfile.TemporaryDirectory() as td:
        root = make_dsh(
            Path(td),
            [
                (
                    "done-session",
                    make_projection(title="已完成的审查", phase="done", turn_open=False, phase_age=600),
                    600,  # 投影 10 分钟没动
                )
            ],
        )
        sessions = collect(root)
        ids = [s.id for s in sessions]
        ok = not any("done-session" in i for i in ids)
        return ok, f"期望不出现 done 会话，实际={ids}"


def scenario_tool_running() -> tuple[bool, str]:
    """场景B：工具执行中（phase=tool, turnOpen=true）—— 应是 WORKING 且带工具名。"""
    with tempfile.TemporaryDirectory() as td:
        root = make_dsh(
            Path(td),
            [
                (
                    "tool-session",
                    make_projection(
                        title="工具执行中",
                        phase="tool",
                        turn_open=True,
                        phase_age=20,
                        active_tools=[{"name": "Bash"}],
                    ),
                    20,
                )
            ],
        )
        sessions = collect(root)
        match = next((s for s in sessions if "tool-session" in s.id), None)
        ok = match is not None and match.state is AgentState.WORKING and "Bash" in match.detail
        actual = f"state={match.state.value if match else None}, detail={match.detail if match else None}"
        return ok, f"期望 WORKING·Bash，实际 {actual}"


def scenario_idle_gap() -> tuple[bool, str]:
    """场景C：回合开着但 phase=idle（思考空档）—— 应是 WAITING，不能误报 WORKING。"""
    with tempfile.TemporaryDirectory() as td:
        root = make_dsh(
            Path(td),
            [
                (
                    "idle-session",
                    make_projection(title="思考空档", phase="idle", turn_open=True, phase_age=30),
                    30,
                )
            ],
        )
        sessions = collect(root)
        match = next((s for s in sessions if "idle-session" in s.id), None)
        ok = match is not None and match.state is AgentState.WAITING
        actual = match.state.value if match else None
        return ok, f"期望 WAITING，实际 state={actual}"


def scenario_heartbeat_no_sessions() -> tuple[bool, str]:
    """场景D：全局心跳新鲜但没有任何会话目录 —— 不应出现聚合机器人。"""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "storages" / "session_projcache" / "sessions").mkdir(parents=True)
        (root / "sessions").mkdir(parents=True)
        (root / ".dshw-turn.json").write_text(
            json.dumps({"seq": 292, "updatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW))}),
            encoding="utf-8",
        )
        sessions = collect(root)
        ids = [s.id for s in sessions]
        ok = not any("aggregate" in i for i in ids)
        return ok, f"期望不出现聚合机器人，实际={ids}"


def scenario_stale_thinking_kept() -> tuple[bool, str]:
    """场景E：turnOpen=True 但投影 400s 没刷新 —— 必须保留（防修复误杀）。"""
    with tempfile.TemporaryDirectory() as td:
        root = make_dsh(
            Path(td),
            [
                (
                    "long-think",
                    make_projection(title="长思考", phase="thinking", turn_open=True, phase_age=400),
                    400,
                )
            ],
        )
        sessions = collect(root)
        match = next((s for s in sessions if "long-think" in s.id), None)
        ok = match is not None and match.state in (AgentState.THINKING, AgentState.WAITING)
        actual = match.state.value if match else None
        return ok, f"期望保留(thinking/waiting)，实际 state={actual}"


# ---------------------------------------------------------------------------


def main() -> int:
    cases = [
        ("A 已结束会话不再场", scenario_done_session_still_present),
        ("B 工具执行中→WORKING", scenario_tool_running),
        ("C 思考空档→WAITING", scenario_idle_gap),
        ("D 无会话不误报聚合", scenario_heartbeat_no_sessions),
        ("E 陈旧但回合开着不误杀", scenario_stale_thinking_kept),
    ]
    results = []
    print("=" * 64)
    print("Harness 状态误报复现  (now=%.0f)" % NOW)
    print("=" * 64)
    for name, fn in cases:
        try:
            ok, detail = fn()
        except Exception as exc:  # 脚本自身出错也要暴露
            ok, detail = False, f"脚本异常: {type(exc).__name__}: {exc}"
        mark = "PASS" if ok else "FAIL"
        print(f"[{mark}] {name}: {detail}")
        results.append(ok)

    passed = sum(results)
    print("-" * 64)
    print(f"结果: {passed}/{len(results)} 通过")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
