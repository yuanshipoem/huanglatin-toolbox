"""离屏预览：退出确认弹窗（四套主题 + 勾选「不再提醒」态）。

只渲染控件、不 exec()，顺便断言 ask 用的两个返回值已被正确暴露。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "windows")

from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ui.quit_dialog import QuitDialog
from ui.theme import Theme

OUT = ROOT / "preview"
OUT.mkdir(exist_ok=True)

# (文件名后缀, light_theme, dark_theme, dark)
THEMES = [
    ("light", "light", "dark", False),
    ("cream", "cream", "retro", False),
    ("dark", "light", "dark", True),
    ("retro", "cream", "retro", True),
]


def main() -> None:
    app = QApplication([])
    for suffix, light, dark_theme, dark in THEMES:
        Theme.set_pair(light, dark_theme, dark=dark, theme_mode="dark" if dark else "light")
        dlg = QuitDialog()
        if suffix == "cream":
            dlg.remember_box.setChecked(True)  # 也看看勾选态
        dlg.show()
        img = dlg.grab()
        path = OUT / f"quit_dialog_{suffix}.png"
        img.save(str(path))
        dlg.close()
        print(path)

    # 逻辑自检：默认未确认、未勾选；复选框状态能被 _remember 跟踪
    Theme.set_pair("light", "dark", dark=False, theme_mode="light")
    dlg = QuitDialog()
    assert dlg._confirmed is False and dlg._remember is False
    dlg.remember_box.setChecked(True)
    assert dlg._remember is True
    dlg._on_quit()
    assert dlg._confirmed is True
    print("logic-ok")


if __name__ == "__main__":
    main()
