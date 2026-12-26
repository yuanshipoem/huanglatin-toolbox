from __future__ import annotations

from ui.settings_dialogs import AppSettingsDialog

EXPECTED_KEYS = 55


def test_settings_dialog_builds_pages_and_queries_stats_lazily(qapp):
    calls = {"stats": 0, "backup": 0}

    def stats_provider():
        calls["stats"] += 1
        return {"launches": 3, "tools_used": 2, "seconds": 90}

    def backup_provider():
        calls["backup"] += 1
        return "还没有备份。"

    dialog = AppSettingsDialog(
        "黄拉丁工具箱",
        "TOOLS",
        ui={},
        stats_provider=stats_provider,
        backup_status_provider=backup_provider,
    )
    try:
        assert dialog._built_pages == {0}
        assert calls == {"stats": 0, "backup": 0}
        # 未打开的页面也能读取完整设置，且不因此构建它
        result = dialog.result()
        assert len(result) == EXPECTED_KEYS
        assert dialog._built_pages == {0}
        assert calls == {"stats": 0, "backup": 0}

        dialog.tab_bar.set_current(1, emit=True)
        assert dialog._built_pages == {0, 1}
        assert calls == {"stats": 0, "backup": 0}

        dialog.tab_bar.set_current(3, emit=True)
        assert dialog._built_pages == {0, 1, 3}
        assert calls == {"stats": 1, "backup": 1}
        assert dialog.stats_label.text()  # 数据页控件已真正建出来

        # 来回切页不重复查询、也不反复重建
        dialog.tab_bar.set_current(0, emit=True)
        dialog.tab_bar.set_current(3, emit=True)
        assert calls == {"stats": 1, "backup": 1}
    finally:
        dialog.close()


def test_unopened_settings_keep_their_ui_values_and_full_result_matches(qapp):
    ui = {
        "tool_view": "list",
        "card_size": "large",
        "logo": "retro",
        "font_size": "large",
        "start_view": "ball",
        "start_delay": 45,
        "watch_agents": False,
        "ball_always_on_top": False,
        "ball_idle_dim": True,
        "ball_click_action": "weather",
        "ball_screen": "primary",
        "ball_style": "orb",
        "mini_mode": "sprite",
        "daily_goal": 500,
        "sprite_name": "小墨",
        "sprite_quiet": True,
        "sprite_animation": "calm",
        "shell_style": "mac",
        "robot_skins": {"workbuddy": "miffy", "harness": "cyclops"},
        "ball_scale": 1.15,
        "snap_to_edge": False,
        "danmaku": False,
        "idle_fps": 24,
        "battery_saver": False,
        "agent_sound": False,
        "sound_done": False,
        "sound_nudge": False,
        "sound_tap": True,
        "sound_night": False,
        "sound_volume": "soft",
        "workbuddy_dir": "C:/WorkBuddy",
        "harness_dir": "D:/harness",
        "clip_enabled": False,
        "clip_hotkey": "ctrl+alt+v",
        "clip_max_items": 240,
        "clip_exclude_apps": "1Password",
        "clip_clear_on_exit": True,
        "clip_images": True,
        "clip_image_max_kb": 2048,
        "weather_interval": 60,
        "weekly_enabled": False,
        "theme_mode": "dark",
        "light_theme": "cream",
        "dark_theme": "retro",
        "dark": True,
        "water_enabled": False,
        "show_tips": False,
        "hide_after_launch": True,
        "close_to_tray": False,
        "floating_ball": False,
    }
    dialog = AppSettingsDialog("黄拉丁工具箱", "TOOLS", ui=ui)
    try:
        partial = dialog.result()
        assert len(partial) == EXPECTED_KEYS
        assert partial["tool_view"] == "list"
        assert partial["ball_style"] == "orb"
        assert partial["shell_style"] == "mac"
        assert partial["robot_skins"] == {"workbuddy": "miffy", "harness": "cyclops"}
        assert partial["clip_images"] is True
        assert partial["sprite_name"] == "小墨"
        assert partial["weather_interval"] == 60
        assert partial["weekly_enabled"] is False
        assert partial["name"] == "黄拉丁工具箱"
        assert partial["subtitle"] == "TOOLS"
        assert dialog._built_pages == {0}

        # 只打开通用页并修改，再与全部页面建好后的结果对照：
        # 未打开页面不能被覆盖成默认值，回退值与真正构建后的值必须一致。
        dialog.tool_view_segment.set_current(0)
        partial_after_edit = dialog.result()
        assert partial_after_edit["tool_view"] == "grid"
        assert partial_after_edit["ball_style"] == "orb"
        for index in (1, 2, 3):
            dialog.tab_bar.set_current(index, emit=True)
        assert dialog._built_pages == {0, 1, 2, 3}
        fully_built = dialog.result()
        partial_after_edit["tool_view"] = "grid"
        assert fully_built == partial_after_edit
    finally:
        dialog.close()


def test_refresh_theme_only_rebuilds_opened_pages_and_keeps_values(qapp):
    calls = {"stats": 0, "backup": 0}

    def stats_provider():
        calls["stats"] += 1
        return {"launches": 3, "tools_used": 2, "seconds": 90}

    def backup_provider():
        calls["backup"] += 1
        return "还没有备份。"

    dialog = AppSettingsDialog(
        "黄拉丁工具箱",
        "TOOLS",
        ui={"tool_view": "list", "shell_style": "mac", "clip_images": True},
        stats_provider=stats_provider,
        backup_status_provider=backup_provider,
    )
    try:
        dialog.tab_bar.set_current(1, emit=True)
        assert dialog._built_pages == {0, 1}
        dialog.shell_picker.set_current("tv", emit=True)
        original_pages = list(dialog._theme_builders)
        dialog.refresh_theme()
        assert dialog._built_pages == {0, 1}
        assert dialog._theme_builders == original_pages
        assert calls == {"stats": 0, "backup": 0}
        assert dialog.shell_picker.current() == "tv"
        result = dialog.result()
        assert result["shell_style"] == "tv"
        assert result["clip_images"] is True
        assert result["name"] == "黄拉丁工具箱"
        assert len(result) == EXPECTED_KEYS

        dialog.tab_bar.set_current(3, emit=True)
        assert calls == {"stats": 1, "backup": 1}
    finally:
        dialog.close()


def test_theme_refresh_repolishes_buttons_without_recreating_controls(qapp):
    from ui.theme import Theme
    from ui.widgets import ToggleSwitch, _TabBar

    dialog = AppSettingsDialog("黄拉丁工具箱", "TOOLS", ui={}, hydration={"enabled": True})
    original_window = Theme.palette().window
    try:
        dialog.tab_bar.set_current(1, emit=True)
        tab_bar = dialog.tab_bar
        switches = dialog.findChildren(ToggleSwitch)
        assert switches
        switch = switches[0]
        assert switch.isChecked()
        dialog.refresh_theme()
        assert dialog.tab_bar is tab_bar
        assert dialog.findChildren(ToggleSwitch)[0] is switch
        assert switch.isChecked()
        polished = []
        switch.style().polish = lambda widget: polished.append(widget)
        dialog.refresh_theme()
        assert switch in polished
        assert dialog._built_pages == {0, 1}
    finally:
        Theme.set_pair("light", "dark", dark=Theme.dark, theme_mode=Theme.theme_mode)
        dialog.close()
        assert Theme.palette().window == original_window
