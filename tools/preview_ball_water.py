"""离屏抓取真实小电脑控件：验证水屏在带偏移的 content 区里真的能看到水。

用法：.venv/Scripts/python.exe tools/preview_ball_water.py [cream|light|dark|retro]
输出 preview/ball_water_<theme>.png
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "windows")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPoint
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from ui.theme import Theme
from ui.floating_ball import FloatingBall

OUT = ROOT / "preview"
OUT.mkdir(exist_ok=True)


def shoot(theme_key: str, ratio: float, name: str) -> None:
    Theme.set_pair(
        theme_key if theme_key in {"light", "cream"} else "light",
        theme_key if theme_key in {"dark", "retro"} else "dark",
        dark=theme_key in {"dark", "retro"},
        theme_mode="dark" if theme_key in {"dark", "retro"} else "light",
    )
    ball = FloatingBall("预览")
    ball.resize(760, 600)
    ball.show()
    ball.enter_water_view()
    ball.set_water_data(ratio=ratio, count=5, due=False,
                        seconds_until_due=17 * 60, goal_ml=2000, amount_ml=250)
    ball._water_physics.t = 2.0
    # 直接抓控件：走的是真实 _paint_screen 路径（含 glass 裁切与 content 偏移）
    img = QImage(ball.size(), QImage.Format_ARGB32)
    img.fill(QColor("#00000000"))
    painter = QPainter(img)
    ball.render(painter, QPoint(0, 0))
    painter.end()
    path = OUT / name
    img.save(str(path))
    ball.close()
    print("saved", name)


def main() -> None:
    app = QApplication([])
    for key in ("cream", "dark"):
        shoot(key, 0.55, f"ball_water_{key}.png")


if __name__ == "__main__":
    main()
