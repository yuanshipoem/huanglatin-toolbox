"""默认侧栏应在一屏内完整显示九个分类，溢出时才出现滚动条。"""

from __future__ import annotations

from pathlib import Path
import time

from core.models import Catalog
from ui.main_window import MainWindow


ROOT = Path(__file__).resolve().parents[1]


def _settle(app, seconds: float = 0.12) -> None:
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        app.processEvents()
        time.sleep(0.01)


def test_default_and_custom_sidebar_fit_without_clipping(qapp, tmp_path: Path) -> None:
    catalog = Catalog(
        ROOT / "data" / "tools.json",
        tmp_path / "user_tools.json",
        tmp_path / "state.json",
    )
    window = MainWindow(catalog)
    window._prompt_city_on_first_run = lambda: None
    window.show()
    try:
        _settle(qapp, 0.3)
        buttons = list(window.category_buttons.values())
        assert len(buttons) == 9
        assert all(button.height() == 40 for button in buttons)
        scrollbar = window.category_scroll.verticalScrollBar()
        viewport_height = window.category_scroll.viewport().height()
        assert max(button.geometry().bottom() for button in buttons) < viewport_height
        assert scrollbar.maximum() == 0
        assert not scrollbar.isVisible()

        # 自定义模式多出“+ 新建分类”按钮，仍不应把第九个分类挤出首屏。
        window.set_custom_mode(True)
        _settle(qapp, 0.3)
        buttons = list(window.category_buttons.values())
        assert window.add_category_button.isVisible()
        assert len(buttons) == 9
        assert all(button.height() == 40 for button in buttons)
        viewport_height = window.category_scroll.viewport().height()
        assert max(button.geometry().bottom() for button in buttons) < viewport_height
        assert scrollbar.maximum() == 0

        # 真的放不下时仍应保留滚动能力，不能以隐藏内容换密度。
        catalog.add_category("第十类", icon="grid")
        window._rebuild_sidebar()
        _settle(qapp)
        assert len(window.category_buttons) == 10
        assert scrollbar.maximum() > 0
        assert scrollbar.isVisible()
    finally:
        window._force_quit = True
        window.hide()
        window.close()
        window.deleteLater()
        qapp.processEvents()
