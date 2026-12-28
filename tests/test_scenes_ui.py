from __future__ import annotations

import time
from datetime import datetime, time as clock_time
from pathlib import Path

from PySide6.QtWidgets import QFrame, QLabel, QPushButton

from core.models import Catalog, Category, Tool
from core.scenes import Automation, Scene, SceneAction, SceneStore
from core.sprite import SpriteTracker
from ui.scene_dialogs import (
    AutomationEditorDialog,
    SceneEditorDialog,
)
from ui.scenes_page import ScenesPage
from ui.theme import Theme, stylesheet


ROOT = Path(__file__).resolve().parents[1]


def _catalog(tmp_path: Path) -> Catalog:
    catalog = Catalog(tmp_path / "tools.json", tmp_path / "user_tools.json", tmp_path / "state.json")
    catalog.categories = [
        Category(
            id="writing",
            name="写作排版",
            tools=[
                Tool(
                    id="notes",
                    name="文献笔记工坊",
                    description="把读过的内容整理成笔记",
                    path=str(ROOT / "README.md"),
                    category_id="writing",
                )
            ],
        )
    ]
    return catalog


def _texts(widget) -> str:
    return "\n".join(label.text() for label in widget.findChildren(QLabel))


def _buttons(widget) -> dict[str, QPushButton]:
    return {button.text(): button for button in widget.findChildren(QPushButton)}


def _wait(qapp, predicate, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qapp.processEvents()
        if predicate():
            return True
        time.sleep(0.005)
    qapp.processEvents()
    return bool(predicate())


def _sample_report(store: SceneStore) -> dict:
    scene = store.scenes[0]
    return {
        "scene_id": scene.id,
        "scene_name": scene.name,
        "origin": "手动执行",
        "started_clock": "10:00:00",
        "finished_clock": "10:00:03",
        "elapsed_ms": 3000,
        "ok": False,
        "total": 2,
        "succeeded": 1,
        "failed": 1,
        "remaining": 0,
        "cancelled": False,
        "items": [],
    }


def test_scenes_page_empty_then_cards_and_manual_run_feedback(qapp, tmp_path: Path):
    store = SceneStore(tmp_path / "scenes.json")
    page = ScenesPage(store, _catalog(tmp_path))
    assert "把一个常用流程收成一个按钮" in _texts(page.scene_layout.itemAt(0).widget())
    assert page.store is store

    scene = store.add_scene(
        "晨间写作",
        "准备好桌面再开工",
        [
            SceneAction(kind="launch_tool", tool_id="notes", tool_name="文献笔记工坊"),
            SceneAction(kind="notify", text="喝口水", delay_seconds=2),
        ],
        icon="edit",
        color="blue",
    )
    store.add_automation("工作日开工", scene.id, "08:30", [0, 1, 2, 3, 4])
    page.refresh_data()

    scene_card = page.scene_layout.itemAt(0).widget()
    text = _texts(scene_card)
    assert "晨间写作" in text and "准备好桌面再开工" in text
    assert "1. 启动工具 · 文献笔记工坊" in text
    assert "2. 等待 2 秒 → 桌面提醒 · 喝口水" in text
    auto_card = page.auto_layout.itemAt(0).widget()
    auto_text = _texts(auto_card)
    assert "工作日开工" in auto_text and "工作日 08:30" in auto_text
    assert "下次触发" in auto_text

    requested: list[tuple[str, str]] = []
    page.runRequested.connect(lambda sid, origin: requested.append((sid, origin)))
    buttons = _buttons(scene_card)
    buttons["立即执行"].click()
    assert requested == [(scene.id, "手动执行")]
    # 卡片整卡双击也走同一个请求；按钮事件不应冒泡成第二次请求。
    scene_card.doubleClicked.emit()
    assert len(requested) == 2

    report = _sample_report(store)
    page.on_run_started(report)
    busy_card = page.scene_layout.itemAt(0).widget()
    busy_buttons = _buttons(busy_card)
    assert "执行中…" in busy_buttons and busy_buttons["执行中…"].isEnabled() is False
    report_view = page.report_layout.itemAt(0).widget()
    assert "执行中 · 已完成 0 / 2 步" in _texts(report_view)

    report.update(
        ok=False,
        succeeded=1,
        failed=1,
        items=[
            {"kind": "launch_tool", "label": "启动工具", "target": "文献笔记工坊", "ok": True, "message": "已启动"},
            {"kind": "notify", "label": "桌面提醒", "target": "喝口水", "ok": False, "message": "通知失败"},
        ],
    )
    page.on_run_finished(report)
    done_card = page.scene_layout.itemAt(0).widget()
    assert done_card.isEnabled() is True
    assert "立即执行" in _buttons(done_card)
    finished = page.report_layout.itemAt(0).widget()
    finished_text = _texts(finished)
    assert "已完成，但有 1 项失败" in finished_text
    assert "文献笔记工坊" in finished_text and "已启动" in finished_text
    assert "通知失败" in finished_text and "用时 3.0 秒" in finished_text
    assert "手动执行" in finished_text and "10:00:00" in finished_text


def test_scenes_page_skip_report_and_empty_actions(qapp, tmp_path: Path):
    store = SceneStore(tmp_path / "scenes.json")
    page = ScenesPage(store, _catalog(tmp_path))
    scene = store.add_scene("安静收尾", "", [SceneAction(kind="notify", text="收好桌面")])
    auto = store.add_automation("睡前", scene.id, "22:15", [0, 1, 2, 3, 4, 5, 6])
    when = datetime(2026, 12, 25, 22, 15)
    page.on_scheduled_skip(auto, scene, "skipped", "专注计时进行中，自动场景已跳过，不打断当前专注。", when)
    assert page.reports[0]["skipped"] is True
    card = page.report_layout.itemAt(0).widget()
    text = _texts(card)
    assert "已跳过 · 本次未执行" in text
    assert "专注计时进行中" in text
    assert "启动工具" not in text

    live = _sample_report(store)
    page.on_run_started(live)
    assert page.report_picker is not None
    assert page.report_picker.count() == 2
    assert "共 2 次记录" in _texts(page.report_layout.itemAt(0).widget().parentWidget())
    # 选择旧报告，再切回正在执行的报告：不能因 combo 拷贝 dict 而丢掉 live 身份。
    page.report_picker.setCurrentIndex(1)
    assert page._selected_report is page.reports[1]
    assert "已跳过" in _texts(page.report_layout.itemAt(1).widget())
    page.report_picker.setCurrentIndex(0)
    assert page._selected_report is live
    live_view = page.report_layout.itemAt(1).widget()
    assert "执行中" in _texts(live_view) and "停止后续" in _buttons(live_view)
    page.on_run_finished(live)


def test_scenes_page_explains_read_only_protected_file(qapp, tmp_path: Path):
    path = tmp_path / "scenes.json"
    path.write_text('{"version": 1, "scenes": "broken", "automations": []}', encoding="utf-8")
    original = path.read_text(encoding="utf-8")
    store = SceneStore(path)
    page = ScenesPage(store, _catalog(tmp_path))
    notice = page.startup_label.text()
    assert "只读保护" in notice and "列表格式异常" in notice and "不会覆盖原文件" in notice
    assert store.read_only_reason
    assert path.read_text(encoding="utf-8") == original


def test_scene_editor_keeps_drafts_and_saves_actions(qapp, tmp_path: Path):
    path = tmp_path / "scenes.json"
    store = SceneStore(path)
    dialog = SceneEditorDialog(store, _catalog(tmp_path))
    assert len(dialog._rows) == 1

    dialog._on_save()
    assert dialog.saved_scene is None
    assert dialog.error_label.text() == "请先填写场景名称"

    dialog.name_edit.setText("晨间准备")
    first = dialog._rows[0]
    first.delay_spin.setValue(0)
    dialog._append_action()
    second = dialog._rows[1]
    second.kind_combo.setCurrentIndex(second.kind_combo.findData("notify"))
    qapp.processEvents()
    second._targets["text"].setText("起来喝口水")
    second.delay_spin.setValue(3)
    # 切到另一种动作再切回来，目标与等待时间都应还原。
    second.kind_combo.setCurrentIndex(second.kind_combo.findData("start_focus"))
    qapp.processEvents()
    second._targets["minutes"].setCurrentIndex(second._targets["minutes"].findData(45))
    second.kind_combo.setCurrentIndex(second.kind_combo.findData("open_file"))
    qapp.processEvents()
    second._targets["path"].setText("C:/作品/提纲.docx")
    second.kind_combo.setCurrentIndex(second.kind_combo.findData("notify"))
    qapp.processEvents()
    assert second._targets["text"].text() == "起来喝口水"
    assert second.delay_spin.value() == 3

    dialog._on_save()
    assert dialog.saved_scene is not None, dialog.error_label.text()
    saved = dialog.saved_scene
    assert saved.name == "晨间准备"
    assert [action.kind for action in saved.actions] == ["launch_tool", "notify"]
    assert saved.actions[0].tool_id == "notes"
    assert saved.actions[1].text == "起来喝口水"
    assert saved.actions[1].delay_seconds == 3

    reloaded = SceneStore(path)
    assert reloaded.scene(saved.id).actions[1].to_dict() == saved.actions[1].to_dict()
    assert dialog.result() == dialog.DialogCode.Accepted


def test_scene_editor_refuses_to_save_after_all_actions_removed(qapp, tmp_path: Path):
    store = SceneStore(tmp_path / "scenes.json")
    dialog = SceneEditorDialog(store, _catalog(tmp_path))
    dialog.name_edit.setText("空场景")
    dialog._rows[0].remove_button.click()
    qapp.processEvents()
    assert dialog._rows == [] and not dialog.empty_actions.isHidden()

    dialog._on_save()
    assert dialog.saved_scene is None
    assert dialog.result() != dialog.DialogCode.Accepted
    assert dialog.error_label.text() == "至少添加一个动作，场景才有内容可执行"
    assert store.scenes == []


def test_automation_editor_validates_and_persists(qapp, tmp_path: Path):
    store = SceneStore(tmp_path / "scenes.json")
    scene = store.add_scene("晨间准备", "", [SceneAction(kind="notify", text="起床")])
    dialog = AutomationEditorDialog(store, scene.id)
    assert dialog.name_edit.text() == "晨间准备 · 定时"
    assert dialog.time_edit.text() == "08:30"
    assert [check.isChecked() for check in dialog.day_checks] == [True, True, True, True, True, False, False]

    dialog.name_edit.setText("每日晨间")
    dialog.time_edit.setText("25:61")
    dialog._on_save()
    assert dialog.saved_automation is None
    assert dialog.error_label.text()
    assert store.automations == []

    dialog.time_edit.setText("08:30")
    dialog._set_days([5, 6])
    dialog._on_save()
    assert dialog.saved_automation is not None
    saved = dialog.saved_automation
    assert saved.name == "每日晨间" and saved.scene_id == scene.id
    assert saved.time_hhmm == "08:30" and saved.weekdays == (5, 6)
    assert dialog.result() == dialog.DialogCode.Accepted
    reloaded = SceneStore(tmp_path / "scenes.json").automation(saved.id)
    assert reloaded is not None and reloaded.weekdays == (5, 6) and reloaded.scene_id == scene.id


def test_scenes_page_buttons_stay_compact_in_all_themes(qapp, tmp_path: Path):
    old = (Theme.light_theme, Theme.dark_theme, Theme.theme_mode, Theme.dark)
    store = SceneStore(tmp_path / "scenes.json")
    scene = store.add_scene("晨间写作", "一次点击准备好环境", [SceneAction(kind="notify", text="开始吧")])
    store.add_automation("工作日开工", scene.id, "08:30", [0, 1, 2, 3, 4])
    page = ScenesPage(store, _catalog(tmp_path))
    page.resize(900, 700)
    page.show()
    try:
        for light_theme, dark_theme, dark, mode in (
            ("light", "dark", False, "light"),
            ("cream", "dark", False, "light"),
            ("cream", "dark", True, "dark"),
            ("cream", "retro", True, "dark"),
        ):
            Theme.set_pair(light_theme, dark_theme, dark=dark, theme_mode=mode)
            qapp.setStyleSheet(stylesheet())
            page.refresh_theme()
            qapp.processEvents()
            primary_buttons = [
                button
                for button in page.findChildren(QPushButton)
                if button.objectName() == "scenesPrimary" and button.isVisible()
            ]
            secondary_buttons = [
                button
                for button in page.findChildren(QPushButton)
                if button.objectName() == "scenesSecondary" and button.isVisible()
            ]
            assert len(primary_buttons) == 1
            assert all(28 <= button.height() <= 38 for button in primary_buttons)
            assert all(button.width() < 200 for button in primary_buttons), [
                button.geometry().getRect() for button in primary_buttons
            ]
            assert secondary_buttons and all(28 <= button.height() <= 38 for button in secondary_buttons)
            assert 28 <= _buttons(page.scene_layout.itemAt(0).widget())["复制"].height() <= 38
            new_button = page.new_scene_button
            assert 28 <= new_button.height() <= 38 and new_button.width() < 110
    finally:
        page.hide()
        page.deleteLater()
        qapp.processEvents()
        Theme.set_pair(old[0], old[1], dark=old[3], theme_mode=old[2])
        qapp.setStyleSheet(stylesheet())


def test_scenes_page_overview_counts_follow_saved_schedule(qapp, tmp_path: Path):
    store = SceneStore(tmp_path / "scenes.json")
    page = ScenesPage(store, _catalog(tmp_path))
    try:
        assert page._hero_scene_value.text() == "00"
        assert page._hero_auto_value.text() == "00"

        first = store.add_scene("晨间写作", "整理好桌面再开始", [SceneAction(kind="notify", text="开工")])
        second = store.add_scene("午间休息", "离开屏幕歇一会儿", [SceneAction(kind="notify", text="喝水")])
        active = store.add_automation("工作日写作", first.id, "08:30", [0, 1, 2, 3, 4])
        paused = store.add_automation("周末休息", second.id, "13:00", [5, 6])
        assert active is not None and paused is not None
        assert store.set_automation_enabled(paused.id, False) is True
        page.refresh_data()

        assert (page._hero_scene_value.text(), page._hero_auto_value.text()) == ("02", "01")
        assert page.findChild(QFrame, "sceneHero") is page.hero
        assert page.hero.accessibleName() == "场景与定时概览"
        assert len([b for b in page.findChildren(QPushButton) if b.text() == "立即执行"]) == 2

        auto_cards = [page.auto_layout.itemAt(i).widget() for i in range(page.auto_layout.count())]
        auto_text = "\n".join(_texts(card) for card in auto_cards)
        assert "工作日 08:30" in auto_text and "周末 13:00" in auto_text
        assert "已启用" in _buttons(auto_cards[0]) and "已暂停" in _buttons(auto_cards[1])

        assert store.delete_scene(second.id)[0] is True
        page.refresh_data()
        assert (page._hero_scene_value.text(), page._hero_auto_value.text()) == ("01", "01")
    finally:
        page.hide()
        page.deleteLater()
        qapp.processEvents()


def test_main_window_scenes_navigation_manual_and_scheduled(qapp, tmp_path: Path):
    import ui.main_window as main_window

    catalog = _catalog(tmp_path)
    window = main_window.MainWindow(catalog)
    # 这是隔离界面测试，不弹首次天气城市输入框；否则执行稍慢就会阻塞在模态框里。
    window._prompt_city_on_first_run = lambda: None
    notices: list[tuple[str, bool, str]] = []

    def collect_notice(message, ok=True, title="提醒") -> bool:
        notices.append((message, ok, title))
        return True

    window._scene_notify = collect_notice
    window.show()
    try:
        window._show_scenes()
        assert window.view_stack.currentWidget() is window.scenes_page
        assert window.scenes_nav.selected is True
        assert window.scenes_store.path == tmp_path / "scenes.json"

        store = window.scenes_store
        scene = store.add_scene("喝水提醒", "", [SceneAction(kind="notify", text="起来喝口水")])
        auto = store.add_automation("定时喝水", scene.id, "08:30", [0])
        window.scenes_page.refresh_data()
        window._run_scene_manually(scene.id, "手动执行")
        assert _wait(
            qapp,
            lambda: window.scenes_page.reports
            and not window.scene_executor.running
            and bool(window.scenes_page.reports[0].get("finished_at")),
        )
        manual = window.scenes_page.reports[0]
        assert manual["ok"] is True and manual["failed"] == 0 and manual["total"] == 1
        assert manual["items"][0]["message"] == "已提醒：起来喝口水"
        assert any(message == "起来喝口水" and title == "场景提醒" for message, _ok, title in notices), notices
        # 执行结束的摘要不能再把刚出现的提醒盖掉。
        assert any(message == "起来喝口水" and title == "场景执行结果" for message, _ok, title in notices), notices

        fired_at = datetime.now()
        assert store.mark_fired(auto.id, fired_at) is True
        fired = store.automation(auto.id)
        assert window._start_scene_from_scheduler(scene, fired, "定时 · 定时喝水") is True
        assert _wait(
            qapp,
            lambda: store.automation(auto.id).last_status == "success" and not window.scene_executor.running,
        )
        after = store.automation(auto.id)
        assert after.last_status == "success" and after.last_fired_on == fired_at.date().isoformat()
        assert "完成" in after.last_message
        assert window.scenes_page.reports[0]["automation_id"] == auto.id
        assert window.scenes_page.reports[0]["origin"] == "定时 · 定时喝水"

        # 专注中跳过由调度器落状态并记说明，不伪造一次执行，也不打扰当前专注。
        quiet_scene = store.add_scene("不该启动", "", [SceneAction(kind="notify", text="不要执行")])
        quiet_auto = store.add_automation("专注时跳过", quiet_scene.id, "23:59", [0, 1, 2, 3, 4, 5, 6])
        assert quiet_auto is not None
        before_notices = len(notices)
        scheduler = window._scene_scheduler
        scheduler._is_focus_active = lambda: True
        now = datetime.combine(datetime.now().date(), clock_time(23, 59))
        scheduler.check(
            now=now,
            wall_time=time.time(),
        )
        skipped = window.scenes_page.reports[0]
        assert skipped["skipped"] is True and skipped["total"] == 0
        assert skipped["scene_name"] == "不该启动"
        assert store.automation(quiet_auto.id).last_status == "skipped"
        assert "专注计时进行中" in store.automation(quiet_auto.id).last_message
        assert not any(message == "不要执行" for message, _ok, _title in notices)
        assert len(notices) == before_notices
    finally:
        window._force_quit = True
        window._shutdown_scenes()
        window.hide()
        window.close()
        window.deleteLater()
        qapp.processEvents()


def test_scene_notify_through_the_real_sprite_bubble_reports_delivery_truthfully(
    qapp, tmp_path: Path
) -> None:
    """不靠替身：真气泡亮出来才算交付，真实小精灵静默时不能算成功。"""
    import ui.main_window as main_window
    from ui.floating_ball import FloatingBall

    window = main_window.MainWindow(_catalog(tmp_path))
    original_ball, original_tray = window._ball, window._tray
    ball = FloatingBall("测试")
    try:
        window.hide()
        window._ball, window._tray = ball, None
        window._ball_mini_mode = lambda: "sprite"
        window._sprite_quiet = lambda: False
        ball.set_mini_mode("sprite")
        ball.show()
        qapp.processEvents()
        assert window._scene_notify("场景已经完成，桌面提醒来啦。", True) is True
        popup = ball._sprite_speech_popup
        assert popup is not None and popup.isVisible()
        assert popup._text == "场景已经完成，桌面提醒来啦。"
        assert popup._badge_id == ""

        # 即使主窗仍以为可说话，真小精灵自身的静默也必须判为未显示。
        ball.set_sprite_preferences(quiet=True)
        assert window._scene_notify("这一条不该显示。", True) is False
        assert not popup.isVisible()
    finally:
        window._ball, window._tray = original_ball, original_tray
        ball.close()
        window._force_quit = True
        window._shutdown_scenes()
        window.hide()
        window.close()
        window.deleteLater()
        qapp.processEvents()


def test_scene_focus_guard_settles_expired_timer(qapp, tmp_path: Path) -> None:
    import ui.main_window as main_window

    window = main_window.MainWindow(_catalog(tmp_path))
    try:
        tracker = SpriteTracker(window._sprite_state_path())
        started = tracker.start_focus(25, now=time.time() - 26 * 60, daily_goal=window._daily_goal())
        assert started["ok"] is True
        window._sprite_snapshot = dict(started["snapshot"])
        assert window._sprite_snapshot["focus"]["active"] is True

        # 计时已到点，真实状态应该结算为完成，并立即清除调度器的专注拦截。
        assert window._focus_in_progress() is False
        settled = tracker.snapshot(now=time.time(), daily_goal=window._daily_goal())
        assert settled["focus"]["active"] is False
        assert window._sprite_snapshot["focus"]["active"] is False
    finally:
        window._force_quit = True
        window._shutdown_scenes()
        window.hide()
        window.close()
        window.deleteLater()
        qapp.processEvents()


def test_scene_notify_only_reports_a_surface_that_actually_shows(qapp, tmp_path: Path) -> None:
    import ui.main_window as main_window

    window = main_window.MainWindow(_catalog(tmp_path))
    original_ball, original_tray = window._ball, window._tray
    try:
        window._ball = None
        window._tray = None
        assert window._scene_notify("没人看得见", True) is False
        ok, message = window._dispatch_scene_action(SceneAction(kind="notify", text="没人看得见"))
        assert ok is False and "提醒未能显示" in message

        class BallStub:
            def __init__(self) -> None:
                self.calls: list[str] = []
                self.result: object = True

            def isVisible(self) -> bool:
                return True

            def set_sprite_speech(self, text: str, _seconds: float):
                self.calls.append(text)
                return self.result

        ball = BallStub()
        window._ball = ball
        # 默认 Agent 模式没有精灵气泡：不能调用它并假装提醒成功。
        assert window._scene_notify("Agent 模式不显示", True) is False
        assert ball.calls == []
        window._ball_mini_mode = lambda: "sprite"
        window._sprite_quiet = lambda: False
        assert window._scene_notify("精灵气泡", True) is True
        assert ball.calls == ["精灵气泡"]
        ball.result = None
        assert window._scene_notify("气泡被静默", True) is False
        ball.result = False
        assert window._scene_notify("气泡没显示", True) is False
        window._sprite_quiet = lambda: True
        assert window._scene_notify("小精灵不想说话", True) is False
        assert ball.calls == ["精灵气泡", "气泡被静默", "气泡没显示"]
    finally:
        window._ball, window._tray = original_ball, original_tray
        window._force_quit = True
        window._shutdown_scenes()
        window.hide()
        window.close()
        window.deleteLater()
        qapp.processEvents()
