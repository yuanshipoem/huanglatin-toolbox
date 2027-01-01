"""四项界面打磨的回归：对比度、滚动条、周报主题、工具弹窗与键盘可达性。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from core.models import Catalog, Category
from core.weekly import WeeklyReportStore
from ui.weekly_page import WeeklyPage, _EditorialHero
from ui.theme import THEMES, Theme
from ui.widgets import IconPicker, IconTile, ToolDialog, WindowButton


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def preserve_theme():
    state = (
        Theme.light_theme,
        Theme.dark_theme,
        Theme.theme_mode,
        bool(Theme.dark),
        Theme.font_size,
    )
    try:
        yield
    finally:
        Theme.light_theme, Theme.dark_theme, Theme.theme_mode, dark, Theme.font_size = state
        Theme.dark = dark


def _relative_luminance(hex_color: str) -> float:
    color = QColor(hex_color)

    def linear(channel: int) -> float:
        level = channel / 255.0
        return level / 12.92 if level <= 0.04045 else ((level + 0.055) / 1.055) ** 2.4

    return (
        0.2126 * linear(color.red())
        + 0.7152 * linear(color.green())
        + 0.0722 * linear(color.blue())
    )


def _contrast(first: str, second: str) -> float:
    high, low = sorted((_relative_luminance(first), _relative_luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_control_palettes_keep_white_or_dark_labels_legible_in_every_state() -> None:
    for name, palette in THEMES.items():
        controls = palette.control_colors()
        for role in ("primary", "hover", "pressed"):
            ratio = _contrast(controls[role], controls["primary_fg"])
            assert ratio >= 4.5, f"{name} 主按钮 {role} 对比度仅 {ratio:.2f}:1"
        assert controls["primary"] != controls["hover"] != controls["pressed"]
        assert controls["primary"] != controls["pressed"]
        assert _contrast(controls["secondary"], controls["secondary_fg"]) >= 4.5
        assert _contrast(controls["soft"], controls["soft_fg"]) >= 4.5
        # 醇黑主题的亮蓝仍可用于文字/描边，但不再被当作白字的实心按钮底色。
        if name == "dark":
            assert palette.accent != palette.accent_fill


def test_scroll_handles_remain_visible_on_surfaces_and_tracks() -> None:
    for name, palette in THEMES.items():
        for surface in (palette.surface, palette.scroll_track, palette.surface_alt):
            ratio = _contrast(palette.scroll_handle, surface)
            assert ratio >= 3.0, f"{name} 滚动滑块对比度仅 {ratio:.2f}:1"
        assert palette.scroll_track and palette.scroll_track != palette.surface


@pytest.mark.parametrize(
    ("palette_key", "dark"),
    (("light", False), ("cream", False), ("dark", True), ("retro", True)),
)
def test_weekly_cover_tones_and_response_choices_follow_the_active_theme(
    qapp, tmp_path: Path, preserve_theme, palette_key: str, dark: bool
) -> None:
    Theme.set_pair(
        light_theme=palette_key if not dark else "light",
        dark_theme=palette_key if dark else "dark",
        dark=dark,
        theme_mode="dark" if dark else "light",
    )
    palette = Theme.palette()
    assert Theme.mode() == palette_key and Theme.dark is dark

    hero = _EditorialHero(52)
    try:
        tones = hero.tones()
        for token in ("muted", "accent"):
            for stop in ("start", "end"):
                ratio = _contrast(tones[token].name(), tones[stop].name())
                assert ratio >= 4.5, f"{palette_key} 封面 {token}/{stop} 对比度仅 {ratio:.2f}:1"
        for stop in ("start", "end"):
            assert _contrast(tones["ink"].name(), tones[stop].name()) >= 7.0
    finally:
        hero.deleteLater()
        qapp.processEvents()

    def day(words: int, launches: int) -> dict:
        return {
            "tools": {
                "wps": {
                    "name": "WPS 文字",
                    "category": "办公文档",
                    "launches": launches,
                    "seconds": launches * 30.0,
                }
            },
            "writing": {"words": words, "seconds": words // 3},
            "agent": {"sessions": 0, "completed": 0, "busy_seconds": 0.0, "providers": {}},
        }

    stamp = datetime(2026, 12, 14, 8).timestamp()
    store = WeeklyReportStore(tmp_path / "weekly_report.json", now=stamp)
    store.days = {
        "2026-12-08": day(120, 1),
        "2026-12-14": day(260, 2),
        "2026-12-21": day(400, 3),
    }
    for key, value in (
        ("2026-W50", datetime(2026, 12, 14, 8)),
        ("2026-W51", datetime(2026, 12, 21, 8)),
        ("2026-W52", datetime(2026, 12, 28, 8)),
    ):
        report = store._build_report(key, value.timestamp())
        assert report is not None
        store.reports[key] = report
    store.reports["2026-W52"]["from_previous_message"] = "上周写的话"
    store.set_message("2026-W52", "上周写的话")

    page = WeeklyPage(store)
    try:
        page.refresh()
        choices = page.findChildren(QPushButton, "weeklyResponseChoice")
        assert len(choices) == 3
        controls = palette.control_colors()
        for button in choices:
            qss = button.styleSheet()
            assert f"background:{controls['primary']}; color:{controls['primary_fg']};" in qss
            assert button.accessibleName().startswith("回应：")
        assert page._response_edit is not None
        assert f"color:{tones['ink'].name()}" in page._response_edit.styleSheet()
    finally:
        page.deleteLater()
        qapp.processEvents()


def test_tool_dialog_puts_path_first_and_opens_icons_on_demand(qapp) -> None:
    dialog = ToolDialog([Category(id="c1", name="测试分类")], "c1")
    try:
        labels = {
            label.text(): label
            for label in dialog.findChildren(QLabel)
            if label.objectName() == "fieldLabel"
        }
        expected = ("程序路径", "名称", "图标", "描述", "分栏", "详细介绍", "启动参数")
        rows = [dialog.root.indexOf(labels[text]) for text in expected]
        assert all(index >= 0 for index in rows)
        assert rows == sorted(rows), "应先选程序，再确认名称/图标，最后才是其余选填项"

        picker = dialog.icon_picker
        assert picker._compact and not picker._expanded
        assert picker.grid_host.isHidden()
        assert picker._toggle_button.text() == "更换图标…"
        assert picker.caption.toolTip().startswith("当前：")
        assert picker._preview.accessibleName()
        assert dialog.autofill_hint.text() == ToolDialog.AUTOFILL_IDLE_HINT
        assert dialog.autofill_hint.toolTip() == ToolDialog.AUTOFILL_IDLE_HINT

        dialog.show()
        qapp.processEvents()
        QTest.qWait(1)
        qapp.processEvents()
        available_limit = int(dialog._available_height() * 0.9)
        assert dialog.height() <= available_limit
        picker._toggle_button.click()
        qapp.processEvents()
        QTest.qWait(1)
        qapp.processEvents()
        assert picker._expanded
        assert picker.grid_host.isVisible()
        assert picker._toggle_button.text() == "收起图标"
        # 宽屏也不能为图标网格顶出屏幕；空间不够时让正文滚动。
        assert dialog.height() <= available_limit
        assert dialog.scroll.verticalScrollBar().maximum() > 0
        for button in dialog.findChildren(QPushButton):
            if button.text() not in ("取消", "保存") or not button.isVisible():
                continue
            bottom = button.mapTo(dialog, QPoint(0, button.height())).y()
            assert 0 <= bottom <= dialog.height(), f"{button.text()} 被挤出弹窗底边"
        assert all(tile.width() == IconTile.TILE_W and tile.height() == IconTile.TILE_H for tile in picker.tiles.values())

        picker._toggle_button.click()
        qapp.processEvents()
        QTest.qWait(1)
        assert not picker._expanded and picker.grid_host.isHidden()
        assert picker.value() == ""
    finally:
        dialog.close()
        dialog.deleteLater()
        qapp.processEvents()


def test_icon_picker_supports_roving_arrows_and_keyboard_selection(qapp) -> None:
    picker = IconPicker(compact=True, allow_program_icon=True)
    try:
        picker.show()
        qapp.processEvents()
        toggle = picker._toggle_button
        assert toggle.accessibleName() == "更换图标"
        toggle.click()
        qapp.processEvents()
        QTest.qWait(1)
        assert picker.grid_host.isVisible()
        order = list(picker.tiles)
        assert len(order) >= 10
        first, second = picker.tiles[order[0]], picker.tiles[order[1]]
        for tile in picker.tiles.values():
            assert tile.accessibleName() == f"选择图标：{tile.title}"
            assert tile.toolTip() == tile.title
            assert tile.isCheckable()
            state = "已选中" if tile.selected_state else "未选中"
            assert state in tile.accessibleDescription()
        first.setFocus(Qt.TabFocusReason)
        qapp.processEvents()
        assert first.focusPolicy() == Qt.StrongFocus
        assert all(tile.focusPolicy() == Qt.ClickFocus for tile in picker.tiles.values() if tile is not first)

        QTest.keyClick(first, Qt.Key_Right)
        qapp.processEvents()
        assert QApplication.focusWidget() is second
        assert second.focusPolicy() == Qt.StrongFocus
        assert first.focusPolicy() == Qt.ClickFocus
        assert picker._active_token == second.token

        last = picker.tiles[order[-1]]
        QTest.keyClick(second, Qt.Key_End)
        qapp.processEvents()
        assert QApplication.focusWidget() is last
        QTest.keyClick(last, Qt.Key_Home)
        qapp.processEvents()
        assert QApplication.focusWidget() is first
        down = picker.tiles[order[picker.GRID_COLUMNS]]
        QTest.keyClick(first, Qt.Key_Down)
        qapp.processEvents()
        assert QApplication.focusWidget() is down
        QTest.keyClick(down, Qt.Key_Up)
        qapp.processEvents()
        assert QApplication.focusWidget() is first

        QTest.keyClick(first, Qt.Key_Right)
        qapp.processEvents()
        QTest.keyClick(second, Qt.Key_Return)
        qapp.processEvents()
        assert picker.value() == second.token
        assert second.selected_state and second.isChecked()
        assert "已选中" in second.accessibleDescription()
        assert not first.selected_state and not first.isChecked()
        assert not picker._expanded and picker.grid_host.isHidden()
        assert toggle.text() == "更换图标…" and not toggle.isChecked()
        assert picker.caption.accessibleName() == picker.caption.toolTip()
        assert second.title in picker.caption.accessibleName()
    finally:
        picker.close()
        picker.deleteLater()
        qapp.processEvents()


def test_tool_dialog_autofill_reports_what_happened_without_overwriting(qapp, tmp_path, monkeypatch) -> None:
    exe = tmp_path / "sample.exe"
    exe.write_bytes(b"")
    monkeypatch.setattr(
        "ui.widgets.program_fields",
        lambda path: {
            "name": "示例工具",
            "description": "示例出品",
            "version": "2.3.4",
            "detail": "第一行\n第二行",
        },
    )
    dialog = ToolDialog([Category(id="c1", name="测试分类")], "c1")
    try:
        dialog._autofill_from_path(notify=True)
        assert "先在上方选择程序文件" in dialog.autofill_hint.text()
        dialog.path_edit.setText(str(tmp_path / "missing.exe"))
        dialog._autofill_from_path(notify=True)
        assert "找不到这个路径" in dialog.autofill_hint.text()

        dialog.path_edit.setText(str(exe))
        dialog._autofill_from_path(notify=True)
        hint = dialog.autofill_hint.text()
        for label in ("名称", "描述", "版本", "详情", "图标"):
            assert label in hint
        assert dialog.autofill_hint.toolTip() == hint
        assert dialog.icon_picker.value() == IconPicker.EXE_TOKEN
        assert dialog.icon_picker.caption.toolTip() == "当前：使用程序自带图标"

        dialog.name_edit.setText("手写名称")
        dialog._autofill_from_path(notify=True)
        assert dialog.name_edit.text() == "手写名称"
        assert "已有内容保持不变" in dialog.autofill_hint.text()
        dialog.path_edit.setText("")
        dialog.path_edit.textEdited.emit("")
        assert dialog.autofill_hint.text() == ToolDialog.AUTOFILL_IDLE_HINT
    finally:
        dialog.close()
        dialog.deleteLater()
        qapp.processEvents()


def test_icon_only_window_and_search_controls_have_accessible_names(qapp, tmp_path: Path) -> None:
    button = WindowButton("close", "关闭")
    assert button.accessibleName() == button.toolTip() == "关闭"
    button.deleteLater()

    catalog = Catalog(
        ROOT / "data" / "tools.json",
        tmp_path / "user_tools.json",
        tmp_path / "state.json",
    )
    from ui.main_window import MainWindow

    window = MainWindow(catalog)
    window._prompt_city_on_first_run = lambda: None
    try:
        clear_button = window.search_clear_button
        assert clear_button is not None
        assert clear_button.accessibleName() == clear_button.toolTip() == "清空搜索"
        assert clear_button.focusPolicy() == Qt.TabFocus
        assert window.add_category_button.accessibleName() == "添加分类"
        for name in (
            "weather_button",
            "water_button",
            "settings_button",
            "about_button",
            "theme_button",
            "minimize_button",
            "maximize_button",
            "close_button",
        ):
            control = getattr(window.title_bar, name)
            assert control.accessibleName() and control.toolTip()
            if name != "theme_button":
                assert control.accessibleName() == control.toolTip()

        window.show()
        qapp.processEvents()
        window.search_edit.setText("不存在的工具名")
        qapp.processEvents()
        assert window.search_action.isVisible() and clear_button.isVisible()
        edit = window.search_edit
        assert clear_button.width() >= 32 and clear_button.height() >= 32
        # 四角与中心都落在父输入框内且实际命中的是清除按钮，不是被裁掉的不可点区域。
        corners = (
            QPoint(0, 0),
            QPoint(clear_button.width() - 1, 0),
            QPoint(0, clear_button.height() - 1),
            QPoint(clear_button.width() - 1, clear_button.height() - 1),
            clear_button.rect().center(),
        )
        for point in corners:
            assert edit.rect().contains(clear_button.mapTo(edit, point))
            assert edit.childAt(clear_button.pos() + point) is clear_button
        old_x = clear_button.x()
        edit.resize(edit.width() + 48, edit.height())
        qapp.processEvents()
        assert clear_button.x() > old_x
        assert clear_button.geometry().right() < edit.width()
        QTest.mouseClick(
            clear_button,
            Qt.LeftButton,
            Qt.NoModifier,
            QPoint(clear_button.width() - 2, clear_button.height() - 2),
        )
        qapp.processEvents()
        assert window.search_edit.text() == ""
        assert not clear_button.isVisible()
        assert QApplication.focusWidget() is edit
    finally:
        window._force_quit = True
        window.hide()
        window.close()
        window.deleteLater()
        qapp.processEvents()


def test_tool_dialog_is_centered_inside_available_screen(qapp) -> None:
    dialog = ToolDialog([Category(id="c1", name="测试分类")], "c1")
    try:
        dialog.show()
        qapp.processEvents()
        QTest.qWait(1)
        qapp.processEvents()
        screen = dialog.screen() or QApplication.primaryScreen()
        available = screen.availableGeometry()
        frame = dialog.frameGeometry()
        assert available.contains(frame)
        assert abs(frame.center().x() - available.center().x()) <= 1
        assert abs(frame.center().y() - available.center().y()) <= 1
    finally:
        dialog.close()
        dialog.deleteLater()
        qapp.processEvents()


@pytest.mark.parametrize("available_height", (600, 480, 360))
def test_tool_dialog_fits_small_screen_and_keeps_footer_above_bottom_edge(
    qapp, monkeypatch, available_height: int
) -> None:
    dialog = ToolDialog([Category(id="c1", name="测试分类")], "c1")
    monkeypatch.setattr(dialog, "_available_height", lambda: available_height)
    picker = dialog.icon_picker

    def assert_fits() -> None:
        assert dialog.height() <= int(available_height * 0.9)
        header_top = dialog.header.mapTo(dialog, QPoint(0, 0)).y()
        scroll_top = dialog.scroll.mapTo(dialog, QPoint(0, 0)).y()
        scroll_bottom = dialog.scroll.mapTo(dialog, QPoint(0, dialog.scroll.height())).y()
        assert 0 <= header_top < scroll_top < scroll_bottom <= dialog.height()
        buttons = {
            button.text(): button
            for button in dialog.findChildren(QPushButton)
            if button.text() in ("取消", "保存") and button.isVisible()
        }
        assert set(buttons) == {"取消", "保存"}
        for button in buttons.values():
            top = button.mapTo(dialog, QPoint(0, 0)).y()
            bottom = button.mapTo(dialog, QPoint(0, button.height())).y()
            assert scroll_bottom <= top < bottom <= dialog.height()

    try:
        dialog.show()
        qapp.processEvents()
        QTest.qWait(1)
        qapp.processEvents()
        assert_fits()
        collapsed_max = dialog.scroll.verticalScrollBar().maximum()
        assert collapsed_max > 0

        picker._toggle_button.click()
        qapp.processEvents()
        QTest.qWait(1)
        qapp.processEvents()
        assert picker._expanded and picker.grid_host.isVisible()
        assert_fits()
        assert dialog.scroll.verticalScrollBar().maximum() > collapsed_max

        tile = next(tile for tile in picker.tiles.values() if tile.isVisible())
        tile.setFocus(Qt.TabFocusReason)
        qapp.processEvents()
        assert QApplication.focusWidget() is tile
        QTest.keyClick(tile, Qt.Key_Escape)
        qapp.processEvents()
        QTest.qWait(1)
        qapp.processEvents()
        assert dialog.isVisible()
        assert not picker._expanded and picker.grid_host.isHidden()
        assert QApplication.focusWidget() is picker._toggle_button
        assert_fits()

        QTest.keyClick(picker._toggle_button, Qt.Key_Escape)
        qapp.processEvents()
        assert not dialog.isVisible()
    finally:
        dialog.close()
        dialog.deleteLater()
        qapp.processEvents()
