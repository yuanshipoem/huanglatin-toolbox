"""成长页的折叠卡、单步建议与主题焦点环回归测试。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt

from core.sprite import SpriteTracker, sprite_file_for_data_dir
from ui.sprite_panel import DisclosureFrame, SpritePanel, _palette
from ui.theme import Theme, stylesheet


def _panel(qapp, tmp_path: Path, **kwargs) -> SpritePanel:
    tracker = SpriteTracker(sprite_file_for_data_dir(tmp_path))
    return SpritePanel(tracker.scan([]), name="纸团", **kwargs)


def _base_snapshot(docs: list[dict]) -> dict:
    return {
        "focus": {},
        "napping": False,
        "documents": docs,
        "goal": {"enabled": True, "done": False, "remaining": 300},
    }


def test_disclosure_title_is_keyboard_reachable_and_only_toggles_details(qapp) -> None:
    frame = DisclosureFrame(_palette(False), "配饰柜", expanded=False)
    toggle = frame.toggle
    assert toggle.focusPolicy() == Qt.StrongFocus
    assert toggle.isCheckable() and not toggle.isChecked()
    assert frame.body.isHidden()
    assert "已收起" in toggle.accessibleName()
    assert toggle.text().startswith("▸")

    toggle.click()
    assert frame.is_expanded() and not frame.body.isHidden()
    assert toggle.text().startswith("▾")
    assert "已展开" in toggle.accessibleName()
    assert toggle.accessibleName().startswith("配饰柜")

    frame.set_title("陪它玩 · 今日已互动 2 次")
    assert frame.is_expanded()
    assert toggle.text() == "▾  陪它玩 · 今日已互动 2 次"

    toggle.click()
    assert frame.body.isHidden() and "已收起" in toggle.accessibleName()
    frame.deleteLater()


def test_growth_suggestion_picks_one_next_step_for_each_state(qapp, tmp_path: Path) -> None:
    opened: list[bool] = []
    panel = _panel(qapp, tmp_path, on_open_toolbox=lambda: opened.append(True))
    try:
        cases = [
            (
                _base_snapshot([]),
                "今天还差 300 字",
                "打开工具箱",
                "toolbox",
                True,
            ),
            (
                _base_snapshot([{"name": "草稿.docx"}]),
                "今天还差 300 字",
                "去写作",
                "focus",
                True,
            ),
            (
                _base_snapshot([{"name": "草稿.docx"}]),
                "今日目标已达成",
                "去专注",
                "focus",
                True,
            ),
            (
                _base_snapshot([{"name": "草稿.docx"}]),
                "留一段不被打扰的时间",
                "去专注",
                "focus",
                True,
            ),
            (
                {**_base_snapshot([]), "goal": {"enabled": False}},
                "先让工具箱读到你的文档",
                "打开工具箱",
                "toolbox",
                True,
            ),
            (
                {**_base_snapshot([]), "napping": True},
                "它正在小睡",
                "去专注",
                "focus",
                True,
            ),
            (
                {**_base_snapshot([]), "focus": {"active": True, "paused": True}},
                "专注已暂停",
                "查看专注",
                "focus",
                True,
            ),
        ]
        # 第三个用例是已完成目标；第四个用例是关闭目标。
        cases[2][0]["goal"] = {"enabled": True, "done": True}
        cases[3][0]["goal"] = {"enabled": False}
        for snap, title, label, action, enabled in cases:
            panel._render_suggestion(snap)
            assert panel.suggestion_title.text() == title
            assert panel.suggestion_button.text() == label
            assert panel._suggestion_action == action
            assert panel.suggestion_button.isEnabled() is enabled

        # 接入工具箱回调时，主按钮点击可直接打开工具箱。
        panel._render_suggestion(_base_snapshot([]))
        panel.suggestion_button.click()
        assert opened == [True]
    finally:
        panel.close()


def test_suggestion_click_routes_to_toolbox_or_focus_tab(qapp, tmp_path: Path) -> None:
    opened: list[bool] = []
    panel = _panel(qapp, tmp_path, on_open_toolbox=lambda: opened.append(True))
    try:
        panel.update_snapshot(
            {
                **panel._snapshot,
                "focus": {"active": False},
                "goal": {"enabled": True, "done": False, "remaining": 300},
                "documents": [],
            },
            "纸团",
        )
        assert panel.tabs.currentIndex() == 0
        panel.suggestion_button.click()
        assert opened == [True]
        assert panel.tabs.currentIndex() == 0

        panel._snapshot["documents"] = [{"name": "草稿.docx"}]
        panel._render_suggestion(panel._snapshot)
        assert panel.suggestion_button.text() == "去写作"
        panel.suggestion_button.click()
        assert panel.tabs.currentIndex() == 1
        assert opened == [True]
    finally:
        panel.close()


def test_focus_ring_switches_with_theme_for_contrast(qapp) -> None:
    original = bool(Theme.dark)
    try:
        Theme.dark = False
        light_qss = stylesheet()
        assert "border: 2px solid #121212" in light_qss

        Theme.dark = True
        dark_qss = stylesheet()
        assert "border: 2px solid #FFFFFF" in dark_qss
        assert "border: 2px solid #121212" not in dark_qss
    finally:
        Theme.dark = original
