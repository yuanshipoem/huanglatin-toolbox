from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent

from core.clipboard import ClipboardStore
from ui.clipboard_panel import ClipboardPanel


def _press(panel: ClipboardPanel, key: Qt.Key) -> None:
    panel.keyPressEvent(QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier))


def _panel(tmp_path: Path) -> ClipboardPanel:
    store = ClipboardStore(tmp_path / "clipboard_history.json")
    store.record("第一段", "", "备忘录")
    store.record("第二段", "", "备忘录")
    store.record("第三段", "", "备忘录")
    return ClipboardPanel(store)


def test_keyboard_navigation_and_paste(qapp, tmp_path: Path):
    panel = _panel(tmp_path)
    assert panel._selected == 0

    _press(panel, Qt.Key_Down)
    assert panel._selected == 1
    _press(panel, Qt.Key_End)
    assert panel._selected == 2
    _press(panel, Qt.Key_Down)
    assert panel._selected == 2
    _press(panel, Qt.Key_Home)
    assert panel._selected == 0

    picked = []
    panel._on_pick = lambda index: picked.append(index)  # type: ignore[method-assign]
    _press(panel, Qt.Key_Return)
    assert picked == [0]
    panel._selected = 1
    _press(panel, Qt.Key_Enter)
    assert picked == [0, 1]


def test_pin_shortcut_toggles_and_keeps_selection(qapp, tmp_path: Path):
    panel = _panel(tmp_path)
    panel._selected = 2
    _press(panel, Qt.Key_P)
    assert panel.store.pinned_count() == 1
    assert panel.store.items[0]["text"] == "第一段"
    assert panel._selected == 0
    assert panel._group_count == 2  # 置顶分组 + 历史分组

    _press(panel, Qt.Key_P)  # 再按一次取消置顶
    assert panel.store.pinned_count() == 0
    assert panel._selected == 0
    assert panel._group_count == 0


def test_escape_closes_panel(qapp, tmp_path: Path):
    panel = _panel(tmp_path)
    panel._visible = True
    _press(panel, Qt.Key_Escape)
    assert panel._visible is False


def test_search_source_filter_and_delete(qapp, tmp_path: Path):
    store = ClipboardStore(tmp_path / "clipboard_history.json")
    store.record("黄拉丁发布说明", "", "编辑器")
    store.record("天气截图说明", "", "浏览器")
    store.record("黄拉丁版本号", "", "编辑器")
    panel = ClipboardPanel(store)
    assert [row.index for row in panel._rows] == [0, 1, 2]

    panel.search_edit.setText("黄拉丁")
    assert [row.index for row in panel._rows] == [0, 2]
    assert panel.count_label.text().startswith("匹配 2/3")

    panel._on_delete(0)
    assert [it["text"] for it in store.items] == ["天气截图说明", "黄拉丁发布说明"]
    assert [row.index for row in panel._rows] == [1]

    panel.search_edit.clear()
    idx = panel.source_combo.findData("浏览器")
    assert idx > 0
    panel.source_combo.setCurrentIndex(idx)
    assert [store.items[r.index]["source"] for r in panel._rows] == ["浏览器"]
