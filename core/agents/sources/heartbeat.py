"""自报心跳：任何 agent 写一行 JSON 就能被认。

约定 `data/agents/*.json`：
    {"id":"x","provider":"codex","title":"改登录页","state":"working",
     "tool":"bash","project":"shop","ts":1797134662}

这是「接新工具不用改本程序」的扩展位；WorkBuddy / Harness 有原生源，
不依赖它。`ts` 缺省用文件 mtime；超过 8 秒没刷新的心跳视为过期。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Dict, List

from ..models import AgentSession, AgentState, Provider

STALE = 8.0


def _provider(raw: str) -> Provider:
    try:
        return Provider(str(raw).lower())
    except Exception:
        return Provider.GENERIC


def _state(raw: str) -> AgentState:
    try:
        return AgentState(str(raw).lower())
    except Exception:
        return AgentState.WORKING


class HeartbeatSource:
    provider = Provider.GENERIC  # 真正的 provider 由文件内容决定

    def __init__(self, agents_dir: Path):
        self.dir = Path(agents_dir)

    def collect(self, now: float = 0.0) -> List[AgentSession]:
        now = now or time.time()
        try:
            entries = list(os.scandir(self.dir))
        except OSError:
            return []
        out: List[AgentSession] = []
        for entry in entries:
            if not entry.name.endswith(".json"):
                continue
            try:
                stat = entry.stat()
                data: Dict[str, object] = json.loads(
                    Path(entry.path).read_text(encoding="utf-8")
                )
            except Exception:
                continue
            try:
                stamp = float(data.get("ts") or 0.0)
            except (TypeError, ValueError):
                stamp = 0.0
            updated = stamp if stamp > 0 else stat.st_mtime
            if now - updated > STALE:
                continue
            state = _state(str(data.get("state") or "working"))
            out.append(
                AgentSession(
                    id=f"hb:{data.get('id') or entry.name}",
                    provider=_provider(str(data.get("provider") or "")),
                    title=str(data.get("title") or ""),
                    project=str(data.get("project") or ""),
                    state=state,
                    detail=str(data.get("tool") or ""),
                    since=updated,
                    updated=updated,
                    path=entry.path,
                    # 自报 WAITING 就是「这一轮交回给用户了」；自报方最清楚
                    finished=state is AgentState.WAITING,
                )
            )
        return out
