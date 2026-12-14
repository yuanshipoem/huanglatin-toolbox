"""离屏渲染喝水管理页（四套主题），检查纸面版式与水钟物理。

    python tools/preview_hydration.py

真实平台插件运行，中文不会变方块；不启动工具箱主程序。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication

from core.hydration import HydrationTracker
from ui.hydration_page import HydrationPage
from ui.theme import Theme, stylesheet

OUT = Path(__file__).resolve().parent.parent / "preview"


def shoot(page: HydrationPage, name: str) -> None:
    pixmap = page.grab()
    path = OUT / f"hydration_{name}.png"
    pixmap.save(str(path))
    print("saved", path.name, pixmap.width(), "x", pixmap.height())


def make_tracker(path: Path) -> HydrationTracker:
    tracker = HydrationTracker(path)
    tracker.configure(enabled=True, interval_min=45, amount_ml=250, goal_ml=2000)
    tracker.save = lambda: None
    # 从空数据开始，避免读到真实 hydration.json 的记录
    tracker.logs.clear()
    now = time.time()
    for minutes in (188, 154, 126, 95, 64, 36, 8):
        tracker.logs.setdefault(time.strftime("%Y-%m-%d", time.localtime(now)), []).append(
            {"ts": now - minutes * 60, "amount": 250}
        )
    return tracker


def main() -> None:
    app = QApplication(sys.argv)
    tracker = make_tracker(Path(__file__).resolve().parent.parent.parent / "hydration_preview.json")
    page = HydrationPage(tracker)
    page.resize(1000, 760)
    page.setStyleSheet(stylesheet())

    # (文件名, light_theme, dark_theme, dark)
    themes = (
        ("light", "light", "dark", False),
        ("cream", "cream", "dark", False),
        ("dark", "light", "dark", True),
        ("retro", "light", "retro", True),
    )
    for tag, light_theme, dark_theme, dark in themes:
        Theme.set_pair(light_theme, dark_theme, dark=dark, theme_mode="dark" if dark else "light")
        app.setStyleSheet(stylesheet())
        page.refresh_theme()
        page.refresh()
        page.show()
        # 等 700ms 目标水位动画走完再截主视图
        deadline = time.monotonic() + 1.05
        while time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.02)
        shoot(page, tag)

        # 模拟持续向右拖动：连续几帧各移动 15px，水面应稳定朝反方向倾斜（跟手）
        for _ in range(5):
            page.on_drag_motion(15.0, 0.0)
            app.processEvents()
            time.sleep(0.04)
            app.processEvents()
        shoot(page, tag + "_slosh")

        # 松手后：倾角归正，只留残余晃动
        page.on_drag_stop()
        app.processEvents()
        time.sleep(0.12)
        app.processEvents()
        shoot(page, tag + "_release")
        page.hide()

    # 空数据状态（空态文案与 0% 水钟）
    empty_tracker = make_tracker(Path(__file__).resolve().parent.parent.parent / "hydration_preview.json")
    empty_tracker.logs.clear()
    empty_page = HydrationPage(empty_tracker)
    empty_page.resize(1000, 760)
    Theme.set_pair("light", "dark", dark=False, theme_mode="light")
    app.setStyleSheet(stylesheet())
    empty_page.refresh_theme()
    empty_page.refresh()
    empty_page.show()
    app.processEvents()
    time.sleep(0.1)
    app.processEvents()
    shoot(empty_page, "empty_light")
    empty_page.hide()


if __name__ == "__main__":
    main()
