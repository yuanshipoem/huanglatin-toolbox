"""自检：把界面主要状态跑一遍，收集异常与 Qt 警告。

不是单元测试：它只回答一个问题——"用户可能点到的每条路，会不会抛异常/打警告"。
用法：python tools/selfcheck.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 自检也走独立数据目录：crash.log、退出日志与任何模块级路径都不能碰用户真实数据
_SANDBOX = Path(tempfile.mkdtemp(prefix="hlt-selfcheck-"))
os.environ["HUANGLATIN_DATA_DIR"] = str(_SANDBOX)

from PySide6.QtCore import Qt, qInstallMessageHandler
from PySide6.QtWidgets import QApplication

warnings: list[str] = []


def handler(mode, context, message):
    text = str(message)
    if "QPainter" in text or "painter" in text.lower() or "stylesheet" in text.lower():
        warnings.append(f"{context.file}:{context.line}  {text}")


qInstallMessageHandler(handler)

from core.models import Catalog  # noqa: E402
from core.agents.models import AgentSession, AgentState, Provider  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from ui.theme import Theme, stylesheet  # noqa: E402
from ui.settings_dialogs import AppSettingsDialog  # noqa: E402

failures: list[str] = []


def step(name: str, fn) -> None:
    try:
        fn()
        print(f"  ok   {name}")
    except Exception as exc:  # noqa: BLE001
        failures.append(f"{name}: {exc}")
        print(f"  FAIL {name}: {exc}")
        traceback.print_exc(limit=3)


def make_sessions(count: int, states=None) -> list[AgentSession]:
    now = time.time()
    states = states or [AgentState.WORKING, AgentState.WAITING, AgentState.IDLE, AgentState.THINKING]
    out = []
    for i in range(count):
        out.append(
            AgentSession(
                id=f"wb:fake-{i}",
                provider=Provider.WORKBUDDY if i % 2 == 0 else Provider.HARNESS,
                title=f"会话 {i} 名字很长用来测截断",
                project="press_db",
                state=states[i % len(states)],
                detail="Bash" if i % 3 == 0 else "",
                since=now - (i + 1) * 37,
                updated=now - i,
                done_at=now - 5 if i == 1 else 0.0,
            )
        )
    return out


def temp_catalog() -> Catalog:
    """用一份拷贝跑自检：绝不碰用户真实的 state.json / user_tools.json。"""
    import shutil

    sandbox = _SANDBOX
    for name in ("tools.json", "user_tools.json", "state.json"):
        src = ROOT / "data" / name
        if src.exists():
            shutil.copy2(src, sandbox / name)
    return Catalog(
        default_path=sandbox / "tools.json",
        user_path=sandbox / "user_tools.json",
        state_path=sandbox / "state.json",
    )


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyleSheet(stylesheet())

    catalog = temp_catalog()
    window = MainWindow(catalog)
    # 全新数据目录没有城市，首次 show() 会弹城市输入框；自检必须无人值守
    window._prompt_city_on_first_run = lambda: None
    window.show()
    for _ in range(3):
        app.processEvents()

    print("== 设置面板 ==")
    dialog = AppSettingsDialog(
        catalog.app_name,
        catalog.subtitle,
        ui=dict(catalog.ui),
        stats={"tools": catalog.tool_count, "launches": 0, "minutes": 0},
    )
    dialog.show()
    for _ in range(3):
        app.processEvents()
    for index in range(len(dialog.TABS)):
        def switch(i=index):
            dialog.tab_bar.set_current(i, emit=True)
            for _ in range(3):
                app.processEvents()
            page = dialog.stack.currentWidget().widget()
            assert page.height() > 100, f"第 {i} 页被压扁到 {page.height()}px"
        step(f"切到「{dialog.TABS[index]}」并量高", switch)

    for style in ("crt", "mac", "tv", "wood"):
        def pick(style=style):
            dialog.shell_picker.set_current(style, emit=True)
            for _ in range(2):
                app.processEvents()
            assert dialog.shell_picker.current() == style
            assert dialog.result()["shell_style"] == style
        step(f"选外壳 {style}", pick)

    # 造型现在按平台分开：两家各挑一套，互不影响
    for skin in ("classic", "round", "cat", "cyclops", "tv", "miffy"):
        def pick_skin(skin=skin):
            dialog.skin_picker.set_current(skin, emit=True)
            for _ in range(2):
                app.processEvents()
            assert dialog.result()["robot_skins"]["workbuddy"] == skin
        step(f"选造型 {skin}", pick_skin)

    def pick_harness_skin():
        dialog.skin_platform.set_current(1, emit=True)
        for _ in range(2):
            app.processEvents()
        dialog.skin_picker.set_current("cyclops", emit=True)
        for _ in range(2):
            app.processEvents()
        skins = dialog.result()["robot_skins"]
        assert skins["harness"] == "cyclops", skins
        assert skins["workbuddy"] == "miffy", skins   # 上一轮循环停在 miffy，切平台不该串
        dialog.skin_platform.set_current(0, emit=True)
        app.processEvents()
        assert dialog.skin_picker.current() == "miffy", dialog.skin_picker.current()
    step("Harness 单独挑造型（不影响 WorkBuddy）", pick_harness_skin)

    step("连续切换 30 次外壳", lambda: [
        (dialog.shell_picker.set_current(s, emit=True), app.processEvents())
        for _ in range(30)
        for s in ("crt", "mac", "tv", "wood")
    ])
    dialog.close()

    print("== 主题与悬浮球 ==")

    def toggle_theme():
        for _ in range(2):
            window.toggle_theme()
            app.processEvents()
        assert Theme.dark is False
    step("主题来回切换", toggle_theme)

    def ball_matrix():
        ball = window._ensure_ball()
        window.show_ball()
        for _ in range(3):
            app.processEvents()
        for shell in ("crt", "mac", "tv", "wood"):
            ball.set_shell_style(shell)
            for count in (0, 1, 2, 3, 4, 6):
                ball.set_sessions(make_sessions(count))
                ball.grab()  # 强制走一遍 paintEvent
            ball.set_sessions(make_sessions(2, [AgentState.DONE, AgentState.WAITING]))
            ball._banner_text = "✓ 完成 · 测试横幅"
            ball._banner_start = time.time()
            ball._flash_until = time.time() + 1.3
            ball.grab()
        assert ball.isVisible()
    step("四外壳 × 0–6 会话 × 完成态 全量重绘", ball_matrix)

    def scale_matrix():
        ball = window._ensure_ball()
        for scale in (0.6, 0.8, 1.0, 1.1, 1.4, 2.0):
            ball.set_scale(scale)
            ball.set_sessions(make_sessions(3))
            ball.grab()
        ball.set_scale(1.1)
    step("0.6–2.0 缩放全量重绘", scale_matrix)

    def small_screen_clamp():
        ball = window._ensure_ball()
        ball.move(-500, -500)
        ball._clamp_to_screen()
        assert ball.x() >= -1 and ball.y() >= -1
        ball.set_scale(2.0)
        ball._clamp_to_screen()
        ball.set_scale(1.1)
    step("拖出屏幕后夹回", small_screen_clamp)

    def offline_only():
        ball = window._ensure_ball()
        ball.set_sessions(make_sessions(2, [AgentState.OFFLINE]))
        ball.grab()
        assert ball._cells == [], "掉线会话不该占格子"
    step("全部掉线时不留空格子", offline_only)

    print("== 监视与快照 ==")

    def apply_settings():
        values = {
            "name": catalog.app_name,
            "subtitle": catalog.subtitle,
            "theme": "light",
            "show_tips": True,
            "hide_after_launch": False,
            "close_to_tray": True,
            "floating_ball": True,
            "watch_agents": True,
            "ball_style": "crt",
            "shell_style": "wood",
            "robot_skins": {"workbuddy": "cat", "harness": "round"},
            "ball_scale": 1.1,
            "snap_to_edge": False,
            "danmaku": False,
        }
        window.apply_ui_settings(values)
        for _ in range(3):
            app.processEvents()
        assert window._shell_style() == "wood"
        assert window._robot_skins() == {"workbuddy": "cat", "harness": "round"}
        assert window._ball is not None
        assert window._ball.skin_for(Provider.WORKBUDDY) == "cat"
        assert window._ball.skin_for(Provider.HARNESS) == "round"
        assert window._ball.snap_enabled() is False
        assert window._ball.danmaku() is False
        window.apply_ui_settings(values)
    step("保存设置（含外壳/造型）", apply_settings)

    def snapshots():
        window._agent_sessions = make_sessions(3)
        window._on_agent_snapshot(window._agent_sessions)
        for _ in range(3):
            app.processEvents()
        assert window._ball is not None
    step("收到快照后刷新悬浮球", snapshots)

    print("== 页面与搜索 ==")

    def pages():
        window._show_activity()
        for _ in range(4):
            app.processEvents()
        window._show_usage()
        for _ in range(4):
            app.processEvents()
        window._show_hardware()
        for _ in range(6):
            app.processEvents()
        first = catalog.categories[0] if catalog.categories else None
        if first is not None:
            window._show_category(first.id)
        for _ in range(4):
            app.processEvents()
        assert window.view_stack.currentWidget() is not None
    step("活动 / 使用记录 / 硬件 四页来回切", pages)

    def hydration_flow():
        window._show_hydration()
        for _ in range(4):
            app.processEvents()
        page = window.hydration_page
        before = page.tracker.summary().count
        page.record_btn.click()
        for _ in range(4):
            app.processEvents()
        summary = page.tracker.summary()
        assert summary.count == before + 1, (before, summary.count)
        assert abs(page.clock._target_ratio - summary.ratio) < 1e-6
        # 水钟的物理：拖动产生倾角与晃动，松手后目标回正
        page.on_drag_motion(50.0, 0.0)
        assert page.clock._tilt_target < 0, page.clock._tilt_target
        assert abs(page.clock._slosh_vel) > 0
        page.on_drag_stop()
        assert page.clock._tilt_target == 0
        page.clear_btn.click()
        for _ in range(4):
            app.processEvents()
        assert page.tracker.summary().count == 0
    step("喝水页：记录 / 水钟联动 / 拖动倾角 / 清空今日", hydration_flow)

    def search_flow():
        for text in ("python", "黄", "zzzz-不存在", "  ", "a" * 40, "\\", "%", "'"):
            window.search_edit.setText(text)
            for _ in range(3):
                app.processEvents()
        window.search_edit.clear()
        for _ in range(3):
            app.processEvents()
        assert not window._searching
    step("搜索：正常词 / 空 / 超长 / 特殊字符", search_flow)

    def activity_periods():
        page = window.activity_page
        for period in list(catalog.PERIODS) + ["不存在的周期"]:
            page.set_period(period)
            for _ in range(3):
                app.processEvents()
        page.set_period("week")
    step("活动页周期切换（含非法值）", activity_periods)

    def clipboard_pin():
        from core.clipboard import ClipboardStore

        path = _SANDBOX / "selfcheck_clip.json"
        path.unlink(missing_ok=True)
        store = ClipboardStore(path, max_items=5, exclude_apps=[])
        for name, text in (("甲", "A"), ("乙", "B"), ("丙", "C"), ("丁", "D"), ("戊", "E")):
            store.record(text, "", name)
        # 置顶最旧的“甲”：应升到最前，新复制内容插在置顶区之后，且不被上限挤掉
        old_index = next(i for i, item in enumerate(store.items) if item["text"] == "A")
        assert store.toggle_pin(old_index) is True
        assert store.items[0]["text"] == "A" and store.pinned_count() == 1
        store.record("F", "", "己")
        store.record("G", "", "庚")
        assert len(store.items) == 5
        assert store.items[0]["text"] == "A" and store.items[1]["text"] == "G"
        assert any(item["text"] == "A" and item.get("pinned") for item in store.items)
        # 再次加载：置顶状态持久化，仍排在首位
        reloaded = ClipboardStore(path, max_items=5, exclude_apps=[])
        assert reloaded.items[0]["text"] == "A" and reloaded.pinned_count() == 1
        assert reloaded.toggle_pin(0) is False
        assert reloaded.pinned_count() == 0
        reloaded.flush()
        path.unlink(missing_ok=True)
    step("剪贴板：单条置顶 / 持久化 / 不被淘汰", clipboard_pin)

    def clipboard_clear():
        from core.clipboard import ClipboardStore

        path = _SANDBOX / "selfcheck_clip_clear.json"
        backup = path.with_name(path.name + ".bak")
        tmp = path.with_name(path.name + ".tmp")
        for sibling in (path, backup, tmp):
            sibling.unlink(missing_ok=True)
        store = ClipboardStore(path, max_items=5, exclude_apps=[])
        store.record("敏感口令-AAA", "", "测试")
        store.flush()
        store.record("第二条", "", "测试")
        store.flush()
        assert not backup.exists(), "剪贴板落盘不应再生成保留旧明文的 .bak"
        assert not tmp.exists(), "落盘完成后不应残留 .tmp"
        # 模拟旧版本遗留的明文备份；清空历史时必须一起清掉。
        backup.write_text('{"items":[{"text":"旧版残留"}]}', encoding="utf-8")
        tmp.write_text("stale", encoding="utf-8")
        store.clear()
        assert not backup.exists(), "清空后 .bak 不应残留旧历史"
        assert not tmp.exists(), "清空后 .tmp 不应残留"
        raw = path.read_text(encoding="utf-8")
        assert "敏感口令-AAA" not in raw and "第二条" not in raw
        store._save_timer.stop()
        path.unlink(missing_ok=True)
    step("剪贴板：清空后不残留 .bak / .tmp", clipboard_clear)

    def report_image():
        from core.hardware import HardwareSnapshot
        from ui.report_image import render_report_image

        snap = HardwareSnapshot(
            cpu_name="AMD Ryzen 9 5900X", cpu_physical=12, cpu_logical=24,
            memory_total=32 * 1024 ** 3, motherboard="B550", gpu_names=["RTX 3080"],
            os_name="Windows 11", os_version="26200",
        )
        image = render_report_image(snap, {"cpu": 12.5, "memory": 61.0}, (48.0, 55.0))
        assert image.width() > 200 and image.height() > 200
        assert not image.isNull()
    step("硬件报告图离屏生成", report_image)

    def about_dialog():
        from ui.settings_dialogs import AboutDialog

        dialog = AboutDialog(catalog.app_name, catalog.subtitle, len(catalog.categories), catalog.tool_count)
        dialog.show()
        for _ in range(3):
            app.processEvents()
        dialog.close()
    step("关于面板", about_dialog)

    print("== 窗口状态 ==")

    def minimize_settle():
        window.showMinimized()
        for _ in range(6):
            app.processEvents()
        window._settle_after_minimize()
        window.summon()
        for _ in range(4):
            app.processEvents()
        assert window.isVisible()
    step("最小化 → 收进悬浮球 → 召唤", minimize_settle)

    def close_to_tray():
        window.close()
        for _ in range(4):
            app.processEvents()
        assert not window.isVisible(), "关闭应收到托盘/悬浮球"
        window.summon()
        for _ in range(4):
            app.processEvents()
    step("关闭 → 收进托盘 → 召唤", close_to_tray)

    window._force_quit = True
    window.close()
    app.processEvents()

    print("\n== 结果 ==")
    if warnings:
        print(f"Qt 警告 {len(warnings)} 条：")
        for line in dict.fromkeys(warnings):
            print("  ", line)
    else:
        print("Qt 警告：无")
    if failures:
        print(f"失败 {len(failures)} 项：")
        for line in failures:
            print("  ", line)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
