"""离屏渲染设置面板（三个标签页）与全部机器人造型，用来盯版式与像素细节。

    python tools/preview_settings.py

注意：必须用真实平台插件跑（offscreen 平台没有字体，中文全变方框）。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter
from PySide6.QtWidgets import QApplication

from core.agents.models import AgentState, Provider
from ui import agent_art as art
from ui.theme import Theme, stylesheet
from ui.settings_dialogs import AppSettingsDialog

OUT = Path(__file__).resolve().parent.parent.parent


def shoot(dialog: AppSettingsDialog, name: str, background: str) -> None:
    ratio = dialog.devicePixelRatioF()
    image = QImage(
        int(dialog.width() * ratio), int(dialog.height() * ratio), QImage.Format_ARGB32_Premultiplied
    )
    image.setDevicePixelRatio(ratio)
    image.fill(QColor(background))
    painter = QPainter(image)
    dialog.render(painter, QPoint(0, 0))
    painter.end()
    image.save(str(OUT / f"preview_settings_{name}.png"))
    print("saved", name, image.width(), "x", image.height())


def skins_strip(path: Path, unit: int = 6) -> None:
    """五种造型 × 四种状态，放大后看像素毛病。每行一种造型，左边标名字。"""
    states = (
        (AgentState.WORKING, "working"),
        (AgentState.THINKING, "thinking"),
        (AgentState.WAITING, "waiting"),
        (AgentState.DONE, "done"),
    )
    cell = 16 * unit
    pad = 6
    label_w = 60
    width = label_w + pad + cell * len(states) + pad
    height = pad + (cell + 16) * len(art.ROBOT_SKINS) + pad
    image = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
    image.fill(QColor("#2A241C"))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.TextAntialiasing, True)
    for row, skin in enumerate(art.ROBOT_SKINS):
        top = pad + row * (cell + 16)
        painter.setPen(QColor("#F2E6C8"))
        font = QFont()
        font.setPixelSize(13)
        painter.setFont(font)
        painter.drawText(
            QRectF(6, top, label_w - 8, cell), Qt.AlignLeft | Qt.AlignVCenter, f"{skin}\n{art.SKIN_LABELS[skin]}"
        )
        for col, (state, _label) in enumerate(states):
            left = label_w + col * cell
            art.draw_robot(
                painter,
                QPointF(left, top),
                unit,
                Provider.WORKBUDDY if skin != "classic" or col % 2 == 0 else Provider.HARNESS,
                state,
                0.4,
                time.time(),
                0.0,
                skin,
            )
    painter.end()
    image.save(str(path))
    print("saved", path.name, width, "x", height)


def shells_strip(path: Path, s: float = 2.2) -> None:
    """四套外壳 × 明暗两版，放大看机身轮廓、天线与下巴机械件。"""
    side = art.BASE_W * s
    pad = art.PAD * s
    cell_w = int(side + pad * 2)
    cell_h = int(side + pad * 2)
    width = cell_w * len(art.SHELL_STYLES) + pad
    height = cell_h * 2 + pad
    image = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
    image.fill(QColor("#E4E1DA"))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    for row, dark in enumerate((False, True)):
        painter.fillRect(
            QRectF(0, pad + row * cell_h, width, cell_h),
            QColor("#26262A") if dark else QColor("#E4E1DA"),
        )
        for col, style in enumerate(art.SHELL_STYLES):
            box = QRectF(pad + col * cell_w + pad, pad + row * cell_h + pad, side, side)
            skin = art.draw_shell(painter, box, s, dark, style)
            art.draw_glass(painter, box, s, skin, 0.0, art.chrome_of(style).glass_radius)
            art.draw_counter_value(painter, box, s, 3, dark, art.chrome_of(style))
            art.draw_lever(painter, box, s, True, art.chrome_of(style))
            art.draw_led(painter, box, s, 0.4, True, True, False, art.chrome_of(style))
    painter.end()
    image.save(str(path))
    print("saved", path.name, width, "x", height)


def main() -> None:
    app = QApplication(sys.argv)
    for dark in (False, True):
        Theme.dark = dark
        app.setStyleSheet(stylesheet())
        tag = "dark" if dark else "light"
        dialog = AppSettingsDialog(
            "黄拉丁工具箱",
            "TOOLS & RESEARCH",
            ui={
                "light_theme": "light",
                "dark_theme": "dark",
                "dark": dark,
                "ball_scale": art.DEFAULT_SCALE,
                "robot_skin": "cat",
            },
            stats={"launches": 42, "tools_used": 7, "seconds": 3600 * 3 + 120},
        )
        dialog.show()
        for _ in range(3):
            app.processEvents()
        for index, name in enumerate(("general", "ball", "data")):
            dialog.tab_bar.set_current(index, emit=True)
            for _ in range(3):
                app.processEvents()
            shoot(dialog, f"{name}_{tag}", "#D9D6CF" if not dark else "#2A2A2E")
        dialog.close()

    Theme.dark = False
    skins_strip(OUT / "preview_skins.png")
    shells_strip(OUT / "preview_shells.png")
    app.quit()


if __name__ == "__main__":
    main()
