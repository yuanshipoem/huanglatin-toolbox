"""把小电脑离屏渲染成图片，用来盯美术细节（不动桌面、不写状态文件）。

    python tools/preview_crt.py            # 默认出 110% 三会话 + 完成横幅
    python tools/preview_crt.py 1.65       # 指定缩放

注意：必须在真实平台插件下跑（offscreen 平台没有字体，中文全变方框）。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication

from core.agents.models import AgentSession, AgentState, Provider
from ui import agent_art as art
from ui.floating_ball import FloatingBall
from ui.theme import Theme


def demo(
    scale: float, done: bool, out: Path, shell: str = art.DEFAULT_SHELL
) -> None:
    ball = FloatingBall("预览")
    ball.set_style("crt")
    ball.set_shell_style(shell)
    ball.set_scale(scale)
    now = time.time()
    sessions = [
        AgentSession(
            id="wb:1",
            provider=Provider.WORKBUDDY,
            title="黄拉丁工具箱",
            project="2026-12-12",
            state=AgentState.WORKING,
            detail="Bash",
            since=now - 12,
            updated=now,
        ),
        AgentSession(
            id="dsh:2",
            provider=Provider.HARNESS,
            title="解帧",
            project="jiezhen-annotator",
            state=AgentState.DONE if done else AgentState.WAITING,
            since=now - 3,
            updated=now,
            done_at=now - 1.0 if done else 0.0,
        ),
        AgentSession(
            id="dsh:3",
            provider=Provider.HARNESS,
            title="大烟馆期刊数据库",
            project="press_db",
            state=AgentState.IDLE,
            since=now - 220,
            updated=now - 200,
        ),
    ]
    ball._watching = True
    ball._sessions = sessions
    ball._primed = True
    if done:
        ball._banner_text = "✓ 完成 · 解帧"
        ball._banner_start = time.time() - 0.6
        ball._flash_until = time.time() + 0.6
    ball.update()
    pixmap = ball.grab()
    pixmap.save(str(out))
    print(f"{out}  {pixmap.width()}x{pixmap.height()}  scale={scale} shell={shell} done={done}")


def main() -> None:
    app = QApplication(sys.argv)
    scale = float(sys.argv[1]) if len(sys.argv) > 1 else art.DEFAULT_SCALE
    target = Path(__file__).resolve().parent.parent.parent
    for dark in (False, True):
        Theme.dark = dark  # type: ignore[attr-defined]
        tag = "dark" if dark else "light"
        demo(scale, False, target / f"preview_crt_{tag}.png")
        demo(scale, True, target / f"preview_crt_{tag}_done.png")

    # 四套外壳各出一张（浅色、三会话），挑外壳时直接看这种尺寸
    Theme.dark = False  # type: ignore[attr-defined]
    for style in art.SHELL_STYLES:
        demo(scale, False, target / f"preview_shell_{style}.png", style)
    app.quit()


if __name__ == "__main__":
    main()
