"""离屏预览：小电脑像素水屏（静止 / 甩动 / 贴顶 / 已达成）。

关键：预览必须带 content 偏移，否则会漏掉"局部坐标当绝对坐标用"这类 bug。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "windows")

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ui.theme import Theme
from ui.water_art import draw_water_screen
from ui.water_physics import WaterPhysics

OUT = ROOT / "preview"
OUT.mkdir(exist_ok=True)

CASES = {
    "calm": (0.08, 1, 18 * 60, 0),
    "half": (0.52, 4, 18 * 60, 0),
    "full": (1.00, 8, 0, 0),
    "slosh": (0.52, 4, 18 * 60, 0),
    "peak": (0.52, 4, 18 * 60, 0),
}


def render(theme_key: str, mode: str) -> None:
    Theme.set_pair(
        theme_key if theme_key in {"light", "cream"} else "light",
        theme_key if theme_key in {"dark", "retro"} else "dark",
        dark=theme_key in {"dark", "retro"},
        theme_mode="dark" if theme_key in {"dark", "retro"} else "light",
    )
    ratio, count, secs, burst = CASES[mode]

    scale = 5
    # 模拟真实小电脑屏幕：外框 126×96，屏幕内容区内缩 12/10
    w, h = 126 * scale, 96 * scale
    inset_x, inset_y = 12 * scale, 11 * scale
    content = QRectF(inset_x, inset_y, w - inset_x * 2, h - inset_y * 2 - 6 * scale)

    img = QImage(w, h, QImage.Format_ARGB32)
    img.fill(QColor("#B9AF95"))
    painter = QPainter(img)
    phys = WaterPhysics()
    phys.t = 1.0
    if mode == "slosh":
        for _ in range(7):
            phys.on_drag_motion(22.0, 0.0)
            phys.step(1 / 30)
    elif mode == "peak":
        for _ in range(9):
            phys.on_drag_motion(28.0, 0.0)
            phys.step(1 / 30)
        for _ in range(14):
            phys.step(1 / 30)

    draw_water_screen(
        painter, content, phys,
        ratio=ratio, count=count, goal_ml=2000, amount_ml=250,
        seconds_until_due=secs, now=1.0, burst=burst,
    )
    painter.end()
    name = f"water_screen_{theme_key}_{mode}.png"
    img.save(str(OUT / name))
    print("saved", name)


def main() -> None:
    app = QApplication([])
    for theme_key in ("light", "cream", "dark", "retro"):
        for mode in CASES:
            render(theme_key, mode)


if __name__ == "__main__":
    main()
