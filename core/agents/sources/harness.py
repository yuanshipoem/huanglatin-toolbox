"""DeepSeek Harness 会话源。

三路信号，按可靠性排序：

1. 进程：`DeepSeek Harness.exe` 主进程（无 `--type=` 的那个）在不在。
2. 会话投影：`~/.dsh/storages/session_projcache/sessions/<id>.json`。
   Harness 界面自己就是读这份：`rows.title` 是界面上显示的名字（含用户改名），
   `rows.workingActivity.tracker.phase` 是实时阶段，`rows.approvalState.turnOpen`
   是这一回合还开着没有。小文件、随事件刷新，比解 27MB 的 zstd 流又快又准。
3. 会话事件流：`~/.dsh/sessions/<工作区>/<会话>/session.v4.jsonl.zstd`。
   只在投影缺失时兜底：读末尾 192KB、回扫帧魔数 `28 B5 2F FD` 解 1–2 帧；
   开头第一帧里的 `session` 事件带 `origin` / `parentSession`，用来认子代理。

子代理（`mnemon-*` 之类）不是独立会话，界面上只是父会话后面的
「N 个子智能体」。这里按 `origin=subagent` 折叠掉，别再各算一个机器人。
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ..models import (
    IDLE_STALE,
    THINKING_STALE,
    AgentSession,
    AgentState,
    Provider,
)

try:  # 可选依赖：没有也能跑聚合级
    import zstandard
except Exception:  # pragma: no cover - 依赖缺失属于部署环境问题
    zstandard = None

try:
    import psutil
except Exception:  # pragma: no cover
    psutil = None

MAGIC = b"\x28\xb5\x2f\xfd"
TAIL_BYTES = 192 * 1024
HEAD_BYTES = 256 * 1024
WINDOW = 600.0      # 10 分钟内有写入才算这轮活着（外层粗筛）
LIVE_WINDOW = 150.0  # 投影超过这个时间没刷新且回合已关 → 判定不再场（与 IDLE_STALE 对齐）
SCAN_TTL = 1.0   # 会话目录扫描缓存：1s，让新会话/新写入手快跟手
PROC_TTL = 3.0
PENDING_STALE = 300.0  # 工具调用 5 分钟没结果：多半是 result 丢了，不能永远占着 WORKING

# 界面上的阶段名 → 状态。Harness 自己用的是 thinking/tool/streaming/idle/done。
_PHASE_STATE = {
    "thinking": AgentState.THINKING,
    "reasoning": AgentState.THINKING,
    "tool": AgentState.WORKING,
    "tools": AgentState.WORKING,
    "working": AgentState.WORKING,
    "streaming": AgentState.WORKING,
    "compacting": AgentState.WORKING,
    # idle：回合开着但两步之间的空档（模型在喘气 / 等下一步）。
    # 旧实现刻意不映射，导致回退到 zstd 尾部猜测；zstd 是异步追加的，
    # 空窗几秒太常见，回退反而把「思考中」误判成 idle/waiting。
    # 现在直接按 turnOpen 分支映射：开着=WAITING（还在这一轮里），
    # 关着=done/WAGING 由 _state_of 的 !open_turn 分支处理。
    "idle": AgentState.WAITING,
    "done": AgentState.WAITING,
}

_TITLE_RULES = (
    ("mnemon-review-owner", "Mnemon 主评审"),
    ("mnemon-review", "Mnemon 评审"),
    ("mnemon-run", "Mnemon 运行"),
    ("mnemon-task", "Mnemon 子任务"),
    ("session-", "主会话"),
)

_BRACKET = re.compile(r"\[[^\]]{1,60}\]")
_MARKUP = re.compile(r"[#>*`]+")
_SPACES = re.compile(r"\s+")


def _dir_label(dir_name: str) -> str:
    """目录名只用来兜底：`mnemon-review-v1-<guid>` 里的 guid 对人没意义。"""
    for prefix, label in _TITLE_RULES:
        if dir_name.startswith(prefix):
            return label
    cleaned = dir_name.strip("-")
    return cleaned[:12] or "Harness"


def _clean_title(raw: str, limit: int = 18) -> str:
    """把消息原文压成一行能贴在小铭牌上的短标签。"""
    text = _BRACKET.sub(" ", raw or "")
    text = _MARKUP.sub(" ", text)
    text = _SPACES.sub(" ", text).strip(" ·-—:：.,，")
    if not text:
        return ""
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def _message_text(data: dict) -> str:
    content = data.get("content")
    if isinstance(content, str):
        return content
    parts: List[str] = []
    for block in content or []:
        if isinstance(block, dict) and block.get("type") == "text":
            parts.append(str(block.get("text") or ""))
    return "\n".join(parts)


def _seconds(raw) -> float:
    """投影里的时间戳是毫秒。"""
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 0.0
    return value / 1000.0 if value > 1e12 else value


def _workspace_name(slug: str) -> str:
    """`--192.168.31.27-...-press_db--` → `press_db`。"""
    cleaned = slug.strip("-")
    if not cleaned:
        return ""
    return cleaned.split("-")[-1] or cleaned[-12:]


def _head_meta(path: str) -> Dict[str, str]:
    """只看开头第一帧：拿到 origin / parentSession / cwd。

    `session` 事件永远是第 0 行的第一条，所以读完第一帧就能停。
    """
    if zstandard is None:
        return {}
    try:
        with open(path, "rb") as fh:
            blob = fh.read(HEAD_BYTES)
    except OSError:
        return {}
    index = blob.find(MAGIC)
    if index < 0:
        return {}
    try:
        raw = zstandard.ZstdDecompressor().decompressobj().decompress(blob[index:])
    except Exception:
        return {}
    for line in raw.decode("utf-8", "replace").splitlines():
        try:
            item = json.loads(line)
        except Exception:
            continue
        if item.get("type") == "session":
            return {
                "origin": str(item.get("origin") or ""),
                "parent": str(item.get("parentSession") or ""),
                "cwd": str(item.get("cwd") or ""),
            }
    return {}


def _decode_tail(path: str, frames: int = 6) -> List[dict]:
    if zstandard is None:
        return []
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            fh.seek(max(0, size - TAIL_BYTES))
            blob = fh.read()
    except OSError:
        return []
    starts: List[int] = []
    index = blob.find(MAGIC)
    while index >= 0:
        starts.append(index)
        index = blob.find(MAGIC, index + 1)
    if not starts:
        return []

    events: List[dict] = []
    for start in starts[-frames:]:
        try:
            raw = zstandard.ZstdDecompressor().decompressobj().decompress(blob[start:])
        except Exception:
            continue
        for line in raw.decode("utf-8", "replace").splitlines():
            if not line.strip():
                continue
            try:
                events.append(json.loads(line))
            except Exception:
                continue
    return events[-400:]


def _title_of(events: List[dict], dir_name: str) -> str:
    """事件流里的兜底标题：Harness 标题事件 > 子代理描述 > 首条用户消息。"""
    for item in reversed(events):  # 用户改过名的话，最后一条才是准的
        if item.get("type") == "session/title":
            title = _clean_title(str((item.get("data") or {}).get("title") or ""))
            if title:
                return title
    for item in events:
        if item.get("type") == "subagent/descriptor":
            label = _clean_title(str((item.get("data") or {}).get("label") or ""))
            if label:
                return label
    for item in events:
        if item.get("type") == "user/message":
            title = _clean_title(_message_text(item.get("data") or {}))
            if title:
                return title
    return _dir_label(dir_name)


def _row(rows: dict, key: str):
    row = rows.get(key)
    return row.get("val") if isinstance(row, dict) else None


def _state_of(
    rows: dict, now: float, updated: float
) -> Optional[Tuple[AgentState, str, float, bool]]:
    """用投影里的实时阶段判定状态；读不到就返回 None 交给事件流兜底。

    第四个返回值是 `finished`：这一轮是否真的结束了。只有 turnOpen=False 时
    才为 True；回合开着时的 WAITING（等工具、等批准、两步之间的空档）不算完成，
    否则悬浮球会在多步任务中途反复报「干完了」。
    """
    activity = _row(rows, "workingActivity") or {}
    tracker = activity.get("tracker") or {}
    phase = str(tracker.get("phase") or "")
    if not phase:
        return None

    approval = _row(rows, "approvalState") or {}
    open_turn = bool(approval.get("turnOpen"))
    phase_at = _seconds(tracker.get("phaseStartedAt"))
    turn_at = _seconds(tracker.get("turnStartedAt")) or phase_at or updated

    if not open_turn:
        # 回合关了：phase=done/idle 就是「交给你了」
        if now - updated > IDLE_STALE:
            return AgentState.IDLE, "", phase_at or updated, True
        return AgentState.WAITING, "", phase_at or updated, True

    state = _PHASE_STATE.get(phase)
    if state is None:
        # 投影的 phase 是没见过的枚举值，但 turnOpen=True 说明这一轮还开着。
        # 旧实现返回 None → _state/_infer 回退到 zstd 尾部按最后事件猜测，
        # zstd 异步追加的空窗会把活跃会话误判成 IDLE/WAITING。
        # 投影是 Harness 界面同款实时数据，比猜事件流可靠：宁可保守判 WAITING，
        # 也不要用滞后的事件流制造 busy/idle 抖动。回合没关，就不算完成。
        return AgentState.WAITING, "", phase_at or updated, False

    detail = ""
    if state is AgentState.WORKING:
        tools = tracker.get("activeTools") or []
        if isinstance(tools, list) and tools:
            last = tools[-1]
            detail = str((last or {}).get("name") or "") if isinstance(last, dict) else str(last)
        since = turn_at
    elif state is AgentState.THINKING:
        since = _seconds(tracker.get("thinkingStartedAt")) or phase_at or turn_at
    else:
        since = phase_at or updated
    return state, detail, since, False


def _infer(events: List[dict], mtime: float, now: float) -> Tuple[AgentState, str, float, bool]:
    gap = max(0.0, now - mtime)
    if not events:
        return AgentState.IDLE, "", mtime, False
    events = events[-120:]

    pending: Dict[str, Tuple[str, float]] = {}
    for item in events:
        kind = item.get("type")
        data = item.get("data") or {}
        call_id = data.get("callId") or ""
        if kind == "tool/call" and call_id:
            pending[call_id] = (str(data.get("name") or "工具"), _at(item, mtime))
        elif kind == "tool/result" and call_id:
            pending.pop(call_id, None)
        elif kind == "tool/result":
            pending.clear()

    last = events[-1]
    kind = last.get("type")
    at = _at(last, mtime)

    if pending:
        name, started = next(reversed(pending.values()))
        # 工具调用一直没有 result：短等是正常执行，超过 PENDING_STALE 多半是
        # 结果事件丢了或被截断，不能让它把会话永远钉在 WORKING 上
        if now - started <= PENDING_STALE:
            return AgentState.WORKING, name, started, False

    if kind == "turn/end":
        return AgentState.WAITING, "", at, True
    if kind == "assistant/message":
        return (AgentState.THINKING, "", at, False) if gap <= THINKING_STALE else _stale(gap, at)
    if kind in ("tool/result", "step/end"):
        return (AgentState.WORKING, "", at, False) if gap < 8.0 else _stale(gap, at)
    if kind == "request/context":
        return (AgentState.THINKING, "", at, False) if gap <= THINKING_STALE else _stale(gap, at)
    return _stale(gap, at)


def _at(item: dict, fallback: float) -> float:
    try:
        value = float(item.get("time"))
    except (TypeError, ValueError):
        return fallback
    return value / 1000.0 if value > 1e12 else value


def _stale(gap: float, at: float, finished: bool = False) -> Tuple[AgentState, str, float, bool]:
    if gap > IDLE_STALE:
        return AgentState.IDLE, "", at, finished
    return AgentState.WAITING, "", at, finished


class HarnessSource:
    provider = Provider.HARNESS

    def __init__(self, dsh_dir: Optional[Path] = None, limit: int = 8):
        self.root = Path(dsh_dir or (Path.home() / ".dsh"))
        self.sessions_dir = self.root / "sessions"
        self.proj_dir = self.root / "storages" / "session_projcache" / "sessions"
        self.turn_file = self.root / ".dshw-turn.json"
        self.limit = limit
        self._tail_cache: Dict[str, Tuple[float, int, List[dict]]] = {}
        self._head_cache: Dict[str, Tuple[float, int, Dict[str, str]]] = {}
        self._proj_cache: Dict[str, Tuple[float, int, dict]] = {}
        self._proc_ok = False
        self._proc_at = 0.0
        self._scan_at = 0.0
        self._scan: List[Tuple[float, str, str, str]] = []

    # ------------------------------------------------------------------

    def collect(self, now: Optional[float] = None) -> List[AgentSession]:
        now = now or time.time()
        if not self._running(now):
            return []
        recent = self._recent(now)
        # 先扫一遍投影，收齐「谁是子代理」：父会话的 subagentCatalog 里列着 childId，
        # 那些不是独立会话，界面上只算「N 个子智能体」。
        children = set()
        for _mtime, _path, _slug, session_id in recent:
            _rows, _pmtime = self._projection(session_id)
            catalog = (_row(_rows, "subagentCatalog") or {}).get("head") or {}
            for value in catalog.get("values") or []:
                if isinstance(value, dict):
                    child = str(value.get("childId") or "")
                    if child:
                        children.add(child)

        sessions: List[AgentSession] = []
        for mtime, path, slug, session_id in recent:
            rows, proj_mtime = self._projection(session_id)
            meta = self._head(path, mtime)
            if session_id in children or meta.get("origin") == "subagent" or meta.get("parent"):
                continue  # 子代理并进父会话
            listing = _row(rows, "sessionListMetadata") or {}
            if listing.get("blank"):
                continue  # 还没开聊 / 只在子代理里存在的空壳，别占一个机器人
            # 判断「活不活跃」用投影 mtime（Harness 最后一次刷新这份会话），
            # 而不是 zstd 的 mtime——zstd 是追加写，done 之后可能长时间不再动，
            # 用它当「最近有没有动静」会把跑完的会话误判成还活着。
            fresh = proj_mtime or mtime
            state, detail, since, finished = self._state(rows, path, fresh, now)
            title = _clean_title(str(_row(rows, "title") or ""))
            if not title:
                title = _title_of(self._tail(path, mtime), session_id)
            cwd = str((_row(rows, "identity") or {}).get("cwd") or "") or meta.get("cwd") or ""
            project = Path(cwd.replace("\\", "/")).name if cwd else _workspace_name(slug)
            sessions.append(
                AgentSession(
                    id=f"dsh:{session_id}",
                    provider=Provider.HARNESS,
                    title=title,
                    project=project,
                    state=state,
                    detail=detail,
                    since=since,
                    updated=mtime,
                    path=path,
                    finished=finished,
                )
            )
            if len(sessions) >= self.limit:
                break
        if not sessions:
            aggregate = self._aggregate(now)
            if aggregate is not None:
                sessions.append(aggregate)
        return sessions

    # ------------------------------------------------------------------

    def _state(
        self, rows: dict, path: str, mtime: float, now: float
    ) -> Tuple[AgentState, str, float, bool]:
        """投影里的实时阶段优先；没有就退回事件流。"""
        from_rows = _state_of(rows, now, mtime)
        if from_rows is not None:
            return from_rows
        return _infer(self._tail(path, mtime), mtime, now)

    def _running(self, now: float) -> bool:
        if psutil is None:
            return True  # 没有 psutil 就不做否定判断，宁可留着
        if now - self._proc_at < PROC_TTL:
            return self._proc_ok
        alive = False
        try:
            for proc in psutil.process_iter(["name", "cmdline"]):
                try:
                    name = (proc.info.get("name") or "").lower()
                    if "harness" not in name:
                        continue
                    cmd = " ".join(proc.info.get("cmdline") or [])
                    # Electron 的 renderer / gpu / utility 子进程带 --type=，主进程没有
                    if "--type=" not in cmd:
                        alive = True
                        break
                except Exception:
                    continue
        except Exception:
            alive = True
        self._proc_ok = alive
        self._proc_at = now
        return alive

    def _recent(self, now: float) -> List[Tuple[float, str, str, str]]:
        if now - self._scan_at < SCAN_TTL:
            return self._scan
        found: List[Tuple[float, str, str, str]] = []
        try:
            workspaces = list(os.scandir(self.sessions_dir))
        except OSError:
            self._scan, self._scan_at = [], now
            return self._scan
        for workspace in workspaces:
            try:
                if not workspace.is_dir():
                    continue
                for session in os.scandir(workspace.path):
                    if not session.is_dir():
                        continue
                    target = os.path.join(session.path, "session.v4.jsonl.zstd")
                    try:
                        stat = os.stat(target)
                    except OSError:
                        continue
                    if now - stat.st_mtime > WINDOW:
                        continue
                    # 粗筛之后再做「投影新鲜度」精筛：已明确结束且长时间没刷新的会话
                    # 不再占一个机器人。只在投影 *明确* stale 且回合已关时跳过——
                    # turnOpen=True 的长思考会话即使投影旧也保留，避免误杀。
                    session_id = session.name
                    rows, proj_mtime = self._projection(session_id)
                    if proj_mtime and (now - proj_mtime) > LIVE_WINDOW:
                        approval = _row(rows, "approvalState") or {}
                        activity = _row(rows, "workingActivity") or {}
                        tracker = activity.get("tracker") or {}
                        phase = str(tracker.get("phase") or "")
                        if not approval.get("turnOpen") or phase in ("done", "idle"):
                            continue
                    found.append((stat.st_mtime, target, workspace.name, session.name))
            except OSError:
                continue
        found.sort(reverse=True)
        self._scan, self._scan_at = found, now
        return found

    def _head(self, path: str, mtime: float) -> Dict[str, str]:
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
        cached = self._head_cache.get(path)
        if cached and cached[0] == mtime and cached[1] == size:
            return cached[2]
        meta = _head_meta(path)
        self._head_cache[path] = (mtime, size, meta)
        return meta

    def _tail(self, path: str, mtime: float) -> List[dict]:
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
        cached = self._tail_cache.get(path)
        if cached and cached[0] == mtime and cached[1] == size:
            return cached[2]
        events = _decode_tail(path)
        self._tail_cache[path] = (mtime, size, events)
        return events

    def _projection(self, session_id: str) -> Tuple[dict, float]:
        """Harness 界面读的那份投影：标题、实时阶段、回合状态都在里面。

        返回 (rows, mtime)：mtime 是投影文件最后一次被 Harness 刷新的时间，
        用来判断「这个会话最近有没有动静」——比 zstd 的 mtime 靠谱得多。
        """
        path = self.proj_dir / f"{session_id}.json"
        try:
            stat = os.stat(path)
        except OSError:
            return {}, 0.0
        cached = self._proj_cache.get(session_id)
        if cached and cached[0] == stat.st_mtime and cached[1] == stat.st_size:
            return cached[2], stat.st_mtime
        try:
            rows = json.loads(path.read_text(encoding="utf-8"))["record"]["rows"]
        except Exception:
            rows = {}
        if len(self._proj_cache) > 64:
            self._proj_cache.clear()
        self._proj_cache[session_id] = (stat.st_mtime, stat.st_size, rows)
        return rows, stat.st_mtime

    def _aggregate(self, now: float) -> Optional[AgentSession]:
        """拿不到具体会话时退回一个聚合机器人：至少告诉你它在忙还是在等。

        前提：必须真的扫到过会话目录。全局心跳 .dshw-turn.json 是任何会话
        动一下都会更新的，光凭它新鲜就造机器人，会在「Harness 开着但没在
        跑任务」时误报一个工作中——这正是之前 D 场景 FAIL 的根因。
        """
        if not self._scan:  # 一个会话目录都没有 → 不凭全局心跳误报
            return None
        try:
            data = json.loads(self.turn_file.read_text(encoding="utf-8"))
        except Exception:
            return None
        stamp = str(data.get("updatedAt") or "")
        try:
            from datetime import datetime

            moment = datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
        except Exception:
            moment = 0.0
        gap = now - moment if moment else 999.0
        if gap > 300:
            return None
        state = AgentState.WORKING if gap < 15 else AgentState.WAITING
        return AgentSession(
            id="dsh:aggregate",
            provider=Provider.HARNESS,
            title="Harness",
            project="",
            state=state,
            detail="" if state is AgentState.WAITING else "回合进行中",
            since=moment,
            updated=moment,
            path=str(self.turn_file),
        )
