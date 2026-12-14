"""离屏预览：启动加载页（四套主题 + 动画各阶段）。

    python tools/preview_splash.py

必须用真实平台插件（offscreen 没字体，中文全变方框）。只画控件、不跑主程序。
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "windows")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication

from ui.theme import Theme
from ui import splash_art
from ui.splash import SplashScreen

OUT = ROOT / "preview"
OUT.mkdir(exist_ok=True)

THEMES = [
    ("light", "light", "dark", False),
    ("cream", "cream", "retro", False),
    ("dark", "light", "dark", True),
    ("retro", "cream", "retro", True),
]

# (名字, 进度, t, 是否就绪)
STAGES = [
    ("early", 0.08, 0.3, False),
    ("mid", 0.45, 0.8, False),
    ("almost", 0.90, 1.4, False),
    ("ready", 1.00, 2.0, True),
]


def shoot(name: str, prog: float, t: float, ready: bool) -> None:
    from PySide6.QtGui import QImage, QPainter, QColor
    img = QImage(splash_art.W, splash_art.H, QImage.Format_ARGB32)
    img.fill(QColor("#00000000"))
    p = QPainter(img)
    splash_art.draw_splash(p, SplashScreen._load_logo(), prog, t, ready)
    p.end()
    path = OUT / f"splash_{name}.png"
    img.save(str(path))
    print(path.name)


def main() -> None:
    app = QApplication([])
    # 四套主题的完成态
    for suffix, light, dark_theme, dark in THEMES:
        Theme.set_pair(light, dark_theme, dark=dark,
                       theme_mode="dark" if dark else "light")
        shoot(f"theme_{suffix}", 1.0, 2.0, True)
    # 黄鼹鼠的动画各阶段
    Theme.set_pair("cream", "retro", dark=False, theme_mode="light")
    for name, prog, t, ready in STAGES:
        shoot(f"stage_{name}", prog, t, ready)

    # ---- 时序逻辑自检（不依赖真实事件循环，直接推进状态机） ----
    from PySide6.QtCore import QTimer, QEventLoop

    s = SplashScreen()
    assert 0.0 <= s._prog <= 1.0
    s.mark_ready()
    s.mark_ready()  # 重复调用无害
    assert s._ready and not s._done
    s.finish_now()   # 兜底收尾必须能立刻结束
    assert s._ready and s._ready_at is not None

    # ---- 真·事件循环：模拟「启动页显示 → 0.3s 后初始化完成 → 淡出」 ----
    s2 = SplashScreen()
    loop = QEventLoop()
    t0 = time.monotonic()
    s2.finished.connect(loop.quit)
    s2.show()
    QTimer.singleShot(300, s2.mark_ready)
    # 兜底超时：万一状态机卡住，5s 后强行退出，不让自检挂死
    guard = QTimer()
    guard.setSingleShot(True)
    guard.timeout.connect(loop.quit)
    guard.start(5000)
    loop.exec()
    elapsed = time.monotonic() - t0
    assert s2._done, "启动页未能自行淡出"
    assert 0.6 <= elapsed <= 4.0, f"展示时长异常: {elapsed:.2f}s"
    s2.close()
    print(f"logic-ok (真实淡出 {elapsed:.2f}s)")


if __name__ == "__main__":
    main()
