"""Agent 监视探针：不开界面，直接打印此刻发现的会话与判定依据。

用法：
    python tools/agent_probe.py            # 一轮
    python tools/agent_probe.py --watch 10 # 每 2 秒一轮，共 10 轮
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.agents import AgentMonitor  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--watch", type=int, default=0, help="轮数，0 表示只跑一轮")
    args = parser.parse_args()

    monitor = AgentMonitor(ROOT / "data")
    rounds = max(1, args.watch)
    for index in range(rounds):
        start = time.perf_counter()
        sessions = monitor.snapshot()
        cost = (time.perf_counter() - start) * 1000
        print(f"\n=== 第 {index + 1} 轮 · {time.strftime('%H:%M:%S')} · "
              f"{len(sessions)} 个会话 · {cost:.1f}ms")
        if not sessions:
            print("  （没有正在运行的会话）")
        for item in sessions:
            age = item.age_text()
            where = f"{item.provider.value}/{item.project}" if item.project else item.provider.value
            print(
                f"  [{item.state.value:8}] {item.display_title[:28]:28} "
                f"{where:26} {item.detail:10} {age:>6}"
            )
        if index + 1 < rounds:
            time.sleep(2)


if __name__ == "__main__":
    main()
