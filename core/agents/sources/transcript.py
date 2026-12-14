"""WorkBuddy 会话转录（`~/.workbuddy/projects/<项目>/<会话>.jsonl`）。

只读文件末尾：一次读 96KB，解析最后若干行。状态判定靠"未配对的 function_call"，
实测事件结构（2026-12-13 本机）：
    {"type":"function_call","callId":"call_...","name":"Bash","timestamp":"1797..."}
    {"type":"function_call_result","callId":"call_...","status":"completed"}
    {"type":"reasoning"} / {"type":"message","role":"assistant"}

标题分两路：先查 WorkBuddy 自己的 `workbuddy.db`（`sessions.custom_title` 才是
用户改过的名字），查不到才退回转录里的 `ai-title`（那是自动标题）。
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ..models import (
    IDLE_STALE,
    THINKING_STALE,
    WAITING_GRACE,
    AgentSession,
    AgentState,
    Provider,
)

TAIL_BYTES = 96 * 1024
MAX_EVENTS = 80
WINDOW = 900.0  # 15 分钟内有写入才认这个会话
STATUS_TRUST = 90.0  # `sessions.status` 说在干活就信它多久（超过就只能信文件）
PENDING_STALE = 300.0  # 工具调用 5 分钟没结果：多半是 result 事件丢了，不能永远算 WORKING
DB_PATH = Path.home() / ".workbuddy" / "workbuddy.db"
EVENT_TYPES = {
    "reasoning",
    "function_call",
    "function_call_result",
    "message",
    "acp-terminal-state",
    "ai-title",
}


class SessionTitles:
    """会话名以 `workbuddy.db` 的 `sessions` 表为准（`custom_title` 优先）。

    转录里只有自动生成的 `ai-title`，用户重命名不会写回 jsonl，只改这张表；
    会话 id 就是转录文件名，所以能一一对上。只读连接常驻，单次查询 0.02ms；
    库被锁住、被删、结构变了都只是"这条名字不知道"，退回转录标题即可。
    """

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.path = Path(db_path or DB_PATH)
        self._conn: Optional[sqlite3.Connection] = None

    def lookup(self, ids: List[str]) -> Dict[str, str]:
        return {sid: title for sid, (title, _) in self.entries(ids).items()}

    def entries(self, ids: List[str]) -> Dict[str, Tuple[str, str]]:
        """id → (标题, status)。status 是 WorkBuddy 自己对会话的判定。"""
        if not ids:
            return {}
        rows = self._query(ids, "custom_title, title, status")
        if rows is None:
            return {}
        out: Dict[str, Tuple[str, str]] = {}
        for session_id, custom, auto, status in rows:
            out[str(session_id)] = (
                str(custom or auto or "").strip(),
                str(status or "").strip().lower(),
            )
        return out

    def _query(self, ids: List[str], columns: str):
        sql = (
            f"select id, {columns} from sessions "
            f"where id in ({','.join('?' * len(ids))})"
        )
        for _ in range(2):  # 连接被关掉/库被换掉时重建一次
            conn = self._connection()
            if conn is None:
                return None
            try:
                return conn.execute(sql, list(ids)).fetchall()
            except sqlite3.Error:
                self._drop()
        return None

    def _connection(self) -> Optional[sqlite3.Connection]:
        if self._conn is not None:
            return self._conn
        try:
            if not self.path.is_file():
                return None
        except OSError:
            return None
        # 只读 + WAL：不拿写锁，也不改人家的库。immutable=1 读不到 -wal 里的最新行，
        # 只在正常只读打不开时兜底。
        for suffix in ("?mode=ro", "?mode=ro&immutable=1"):
            try:
                conn = sqlite3.connect(
                    f"file:{self.path.as_posix()}{suffix}",
                    uri=True,
                    timeout=0.8,
                    check_same_thread=False,
                )
                conn.execute("select id from sessions limit 1").fetchall()
            except sqlite3.Error:
                continue
            self._conn = conn
            return conn
        self._conn = None
        return None

    def _drop(self) -> None:
        try:
            if self._conn is not None:
                self._conn.close()
        except sqlite3.Error:
            pass
        self._conn = None


def _title_from(item: dict) -> str:
    """一条事件里能读出的会话标题。

    `session-meta` 的 `meta["codebuddy.ai/sessionTitle"]` 是标题栈，最后一个才是当前名。
    """
    if item.get("type") == "session-meta":
        stack = (item.get("meta") or {}).get("codebuddy.ai/sessionTitle") or []
        if isinstance(stack, list) and stack:
            last = stack[-1]
            if isinstance(last, dict):
                return str(last.get("aiTitle") or last.get("title") or "").strip()
        return ""
    return str(item.get("aiTitle") or "").strip()


def _events(path: str) -> List[dict]:
    """读末尾 96KB，返回按文件顺序排列的事件（坏行直接跳过）。"""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            fh.seek(max(0, size - TAIL_BYTES))
            blob = fh.read()
    except OSError:
        return []
    out: List[dict] = []
    for line in blob.splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except Exception:
            continue  # 末尾可能正写到一半，正常现象
        if item.get("type") in EVENT_TYPES:
            out.append(item)
    return out[-MAX_EVENTS:]


def _ts(item: dict, fallback: float) -> float:
    raw = item.get("timestamp")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return fallback
    return value / 1000.0 if value > 1e12 else value


def infer(events: List[dict], mtime: float, now: float) -> Tuple[AgentState, str, float, bool]:
    """返回 (状态, 细节, 起点, 是否真的结束了一轮)。

    最后一位只在「assistant 消息且已过缓冲」时为 True——那才是交回给用户；
    reasoning 停顿、工具空窗都可能只是回合中间，不能算完成。
    """
    gap = max(0.0, now - mtime)
    if not events:
        return AgentState.IDLE, "", mtime, False

    pending: Dict[str, Tuple[str, float]] = {}
    for item in events:
        kind = item.get("type")
        call_id = item.get("callId") or ""
        if kind == "function_call" and call_id:
            pending[call_id] = (str(item.get("name") or "工具"), _ts(item, mtime))
        elif kind == "function_call_result" and call_id:
            pending.pop(call_id, None)

    last = events[-1]
    kind = last.get("type")
    at = _ts(last, mtime)

    if pending:
        name, started = next(reversed(pending.values()))
        if now - started <= PENDING_STALE:
            return AgentState.WORKING, name, started, False

    if kind == "message" and last.get("role") == "assistant":
        if gap < WAITING_GRACE:
            return AgentState.WORKING, "整理回复", at, False
        return AgentState.WAITING, "", at, True

    if kind == "reasoning":
        if gap <= THINKING_STALE:
            return AgentState.THINKING, "", at, False
        return _stale(gap, at)

    if kind == "function_call_result":
        if gap < 8.0:
            return AgentState.WORKING, "", at, False
        return _stale(gap, at)

    if kind == "acp-terminal-state":
        if gap < 10.0:
            return AgentState.WORKING, "", at, False
        return _stale(gap, at)

    return _stale(gap, at)


def _stale(gap: float, at: float) -> Tuple[AgentState, str, float, bool]:
    if gap > IDLE_STALE:
        return AgentState.IDLE, "", at, False
    # 卡在两次事件之间：既没在跑工具，也不像在想，先按"等你"处理
    return AgentState.WAITING, "", at, False


class WorkBuddySource:
    """扫项目目录，只读近期会话。"""

    provider = Provider.WORKBUDDY

    def __init__(
        self, projects_dir: Optional[Path] = None, limit: int = 4, db_path: Optional[Path] = None
    ):
        self.projects = Path(projects_dir or (Path.home() / ".workbuddy" / "projects"))
        self.limit = limit
        self._titles = SessionTitles(db_path)
        self._tail_cache: Dict[str, Tuple[float, int, List[dict]]] = {}
        self._title_cache: Dict[str, Tuple[float, int, str]] = {}

    # ------------------------------------------------------------------

    def collect(self, now: Optional[float] = None) -> List[AgentSession]:
        now = now or time.time()
        candidates: List[Tuple[float, str, str]] = []
        try:
            projects = list(os.scandir(self.projects))
        except OSError:
            return []
        for project in projects:
            try:
                if not project.is_dir():
                    continue
                for entry in os.scandir(project.path):
                    if not entry.name.endswith(".jsonl"):
                        continue
                    stat = entry.stat()
                    if now - stat.st_mtime > WINDOW:
                        continue
                    candidates.append((stat.st_mtime, entry.path, project.name))
            except OSError:
                continue
        candidates.sort(reverse=True)

        sessions: List[AgentSession] = []
        picked = candidates[: self.limit]
        # 一次查完这批会话的标题与 status：custom_title 优先，status 用来压误报
        try:
            known = self._titles.entries([Path(path).stem for _, path, _ in picked])
        except Exception:
            known = {}
        for mtime, path, slug in picked:
            stem = Path(path).stem
            events = self._tail(path, mtime)
            state, detail, since, finished = infer(events, mtime, now)
            cwd = self._cwd(events)
            title, status = known.get(stem, ("", ""))
            if not title:
                title = self._title(path)
            if not title:
                title = Path(cwd).name if cwd else slug[-24:]
            # WorkBuddy 自己说"还在跑"，就别把回合中间的停顿当成"等你"或"刚完成"：
            # 转录里只有"最后一条是什么事件"，分不出"思考下一句"和"交回给用户"，
            # 但 sessions.status 分得出。超过 STATUS_TRUST 还写 working 的，当它不可信。
            if (
                status == "working"
                and state in (AgentState.WAITING, AgentState.IDLE)
                and (now - mtime) <= STATUS_TRUST
            ):
                state, detail = AgentState.WORKING, detail or ""
                finished = False
            sessions.append(
                AgentSession(
                    id=f"wb:{Path(path).stem}",
                    provider=Provider.WORKBUDDY,
                    title=title,
                    project=Path(cwd).name if cwd else slug,
                    state=state,
                    detail=detail,
                    since=since,
                    updated=mtime,
                    path=path,
                    finished=finished,
                )
            )
        self._prune(now)
        return sessions

    # ------------------------------------------------------------------

    def _tail(self, path: str, mtime: float) -> List[dict]:
        """同一个文件只在 mtime 变了才重读，避免 2s 一轮做无谓 IO。"""
        cached = self._tail_cache.get(path)
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
        if cached and cached[0] == mtime and cached[1] == size:
            return cached[2]
        events = _events(path)
        self._tail_cache[path] = (mtime, size, events)
        return events

    def _title(self, path: str) -> str:
        """标题：先看末尾的 session-meta / ai-title（改名会写在这里），
        再退回文件头的 ai-title。缓存跟 mtime+size 走，改名后立刻能刷出来。
        """
        try:
            stat = os.stat(path)
        except OSError:
            return ""
        cached = self._title_cache.get(path)
        if cached and cached[0] == stat.st_mtime and cached[1] == stat.st_size:
            return cached[2]

        title = ""
        # 尾部优先：先扫末尾 256KB，按写入顺序取最后一条标题
        try:
            with open(path, "rb") as fh:
                fh.seek(max(0, stat.st_size - 256 * 1024))
                tail = fh.read().decode("utf-8", "replace")
            for line in tail.splitlines():
                if "sessionTitle" not in line and '"ai-title"' not in line:
                    continue
                try:
                    item = json.loads(line)
                except Exception:
                    continue
                title = _title_from(item) or title
        except OSError:
            title = ""

        if not title:
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    head = fh.read(24 * 1024)
                for line in head.splitlines():
                    if '"ai-title"' not in line:
                        continue
                    try:
                        title = _title_from(json.loads(line))
                    except Exception:
                        continue
                    if title:
                        break
            except OSError:
                title = ""

        if len(self._title_cache) > 32:
            self._title_cache.clear()
        self._title_cache[path] = (stat.st_mtime, stat.st_size, title)
        return title

    @staticmethod
    def _cwd(events: List[dict]) -> str:
        for item in reversed(events):
            cwd = item.get("cwd")
            if cwd:
                return str(cwd)
        return ""

    def _prune(self, now: float) -> None:
        """缓存只留还会被扫到的文件，长期运行不涨内存。"""
        for path in list(self._tail_cache):
            try:
                if now - os.path.getmtime(path) > WINDOW:
                    del self._tail_cache[path]
            except OSError:
                self._tail_cache.pop(path, None)
