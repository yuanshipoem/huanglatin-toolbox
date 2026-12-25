"""自更新面板：按钮对应真实动作，偏好关闭时不会悄悄替用户安装。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QObject, Signal

from core.update import UpdateInfo
from ui.settings_dialogs import AppSettingsDialog
from ui.update_ui import UpdatePanel, _human_size

ROOT = Path(__file__).resolve().parents[1]

class _FakeManager(QObject):
    stateChanged = Signal(object)

    def __init__(self, *, frozen: bool = True, **settings) -> None:
        super().__init__()
        self.frozen = frozen
        self.current_version = settings.get("current_version", "1.6.0")
        self.preferences = {"auto_check": True, "auto_download": True, "auto_install_on_exit": True}
        # UpdatePanel 用它判分支，真实管理器这里是只读 property。
        self.can_install = False
        self.calls = []
        self.state = {"status": "idle", "message": ""}

    def publish(self, status: str, *, can_install: bool = False, **values) -> None:
        self.can_install = can_install
        self.state = {"status": status, "message": "", **values}
        self.stateChanged.emit(self.state)

    def start_check(self, *, force=False):
        self.calls.append(("start_check", force))
        return True

    def download_now(self):
        self.calls.append("download_now")
        return True

    def cancel_download(self):
        self.calls.append("cancel_download")

    def start_install(self, *, relaunch=False, manual=True, **options):
        self.calls.append(("start_install", relaunch, manual, options.get("focus_active")))
        return True

    def set_preferences(self, changes):
        self.preferences.update(changes)

    def shutdown(self):
        self.calls.append("shutdown")


def _info(**overrides):
    values = {"latest": "2.4.0", "url": "https://example.test/releases/v2.4.0", "notes": "修复与体验更新", "can_self_update": True}
    values.update(overrides)
    return SimpleNamespace(**values)


def test_update_panel_actions_follow_state(qapp, monkeypatch) -> None:
    manager = _FakeManager()
    panel = UpdatePanel(manager)
    opened = []
    panel._open_release_page = lambda info: opened.append(info.url)
    requests = []
    panel.installRequested.connect(requests.append)

    # 未签名清单只能人工去发布页；重新检查是手动强制检查。
    manual = _info(can_self_update=False)
    manager.publish("available_manual", info=manual)
    assert panel.primary_button.text() == "打开发布页"
    assert panel.secondary_button.text() == "重新检查"
    panel.primary_button.click()
    assert opened == [manual.url]
    panel.secondary_button.click()
    assert ("start_check", True) in manager.calls
    assert "更新说明\n修复与体验更新" == panel.notes_label.text()

    manager.calls.clear()
    signed = _info()
    manager.publish("available", info=signed, total=2 * 1024 * 1024)
    assert panel.primary_button.text() == "立即下载"
    panel.primary_button.click()
    manager.publish("downloading", info=signed, progress=0.42, downloaded=430000, total=1048576)
    assert panel.primary_button.text() == "取消下载"
    assert panel.progress.isHidden() is False
    panel.primary_button.click()
    assert manager.calls == ["download_now", "cancel_download"]

    manager.calls.clear()
    manager.publish("ready", info=signed, can_install=True)
    assert (panel.primary_button.text(), panel.secondary_button.text()) == ("重启并安装", "退出并安装")
    panel.primary_button.click()
    panel.secondary_button.click()
    assert requests == [True, False]

    manager.calls.clear()
    manager.publish("up_to_date")
    panel.primary_button.click()
    manager.publish("checking")
    assert panel.primary_button.isEnabled() is False
    manager.publish("available", info=signed, total=1048576)
    manager.calls.clear()
    panel.primary_button.click()
    assert manager.calls == ["download_now"]

    # 下载失败且留下已签名 info → 重新下载；没有可用 info → 重新检查。
    manager.publish("error", info=signed)
    assert panel.primary_button.text() == "重新下载" and panel.secondary_button.text() == "打开发布页"
    manager.calls.clear()
    panel.primary_button.click()
    panel.secondary_button.click()
    assert manager.calls == ["download_now"] and opened[-1] == signed.url
    manager.publish("error", message="网络暂时不可用")
    assert panel.primary_button.text() == "重新检查" and panel.secondary_button.isHidden()
    panel.primary_button.click()
    assert manager.calls[-1] == ("start_check", True)
    manager.publish("installing")
    assert panel.primary_button.isEnabled() is False

    assert _human_size(0) == "0 B" and _human_size(1536) == "1.5 KB"


def test_update_panel_respects_preferences_and_mode(qapp) -> None:
    manager = _FakeManager()
    panel = UpdatePanel(manager)
    info = _info()
    manager.publish("ready", info=info, can_install=True)
    assert "退出时会自动安装" in panel.detail_label.text()
    panel.auto_install_switch.setChecked(False, animate=False)
    assert manager.preferences["auto_install_on_exit"] is False
    manager.publish("ready", info=info, can_install=True)
    assert "已关闭" in panel.detail_label.text()
    assert panel.primary_button.isEnabled()
    panel.auto_check_switch.setChecked(False, animate=False)
    panel.auto_download_switch.setChecked(False, animate=False)
    assert manager.preferences == {"auto_check": False, "auto_download": False, "auto_install_on_exit": False}

    # 外部改偏好后重新发布状态，面板应同步显示真实开关。
    manager.preferences["auto_check"] = True
    manager.publish("idle")
    assert panel.auto_check_switch.isChecked() is True

    source_mode = _FakeManager(frozen=False)
    source_panel = UpdatePanel(source_mode)
    source_requests = []
    source_panel.installRequested.connect(source_requests.append)
    source_mode.publish("ready", info=info, can_install=True)
    assert source_panel.primary_button.text() == "已校验" and source_panel.primary_button.isEnabled() is False
    assert source_panel.secondary_button.isHidden() is True
    assert "不执行程序文件替换" in source_panel.detail_label.text()
    source_panel.primary_button.click()
    assert source_requests == []


def test_settings_update_tab_uses_live_manager_and_forwards_install(qapp) -> None:
    manager = _FakeManager()
    dialog = AppSettingsDialog("黄拉丁工具箱", "TOOLS", update_manager=manager)
    try:
        dialog._ensure_page(4)
        assert dialog.update_panel is not None
        requested = []
        dialog.updateInstallRequested.connect(requested.append)
        manager.publish("ready", info=_info(), can_install=True)
        dialog.update_panel.primary_button.click()
        assert requested == [True]
        # 偏好是直接持久化的用户选择，不应等到点「保存」或关闭设置页才写入。
        dialog.update_panel.auto_check_switch.setChecked(False, animate=False)
        assert manager.preferences["auto_check"] is False
    finally:
        dialog.deleteLater()
        qapp.processEvents()


def test_main_window_shows_update_badge_toasts_and_installs_on_exit(qapp, tmp_path, monkeypatch) -> None:
    import ui.main_window as main_window_module
    from core.models import Catalog

    monkeypatch.setattr(main_window_module, "UpdateManager", _FakeManager)
    catalog = Catalog(
        ROOT / "data" / "tools.json",
        tmp_path / "user_tools.json",
        tmp_path / "state.json",
    )
    window = main_window_module.MainWindow(catalog)
    window._prompt_city_on_first_run = lambda: None
    window.show()
    try:
        qapp.processEvents()
        manager = window._update_manager
        assert isinstance(manager, _FakeManager)
        toasts = []
        monkeypatch.setattr(window.toast, "show_message", lambda text, success=True: toasts.append((text, success)))
        info = UpdateInfo(
            status="available", current="1.6.0", latest="1.7.0", url="https://example.test/v1.7.0",
            schema=2, signed=True, download_url="https://example.test/app-1.7.0.exe",
            download_name="app-1.7.0.exe", download_sha256="a" * 64, download_size=123,
        )
        manager.publish("available", info=info)
        assert window.title_bar.about_button.has_badge() is True
        assert "1.7.0" in window.title_bar.about_button.toolTip()

        # 带 job_id 的失败结果只提示一次；不同任务再提示，成功后转为成功色。
        manager.publish("error", install_result={"job_id": "job-1", "status": "rolled_back"})
        manager.publish("error", install_result={"job_id": "job-1", "status": "rolled_back"})
        assert window.title_bar.about_button.has_badge() is False
        assert toasts == [("新版启动自检未通过，已自动回滚到原版本", False)]
        manager.publish("error", install_result={"job_id": "job-2", "status": "installed", "new_version": "1.7.0"})
        assert toasts[-1] == ("已更新到 v1.7.0", True)

        # 正常退出且已有验签更新：调用一次自动安装；二次进入不重复启动 worker。
        manager.can_install = True
        manager.calls.clear()
        window._focus_in_progress = lambda: False
        window._update_exit_attempted = False
        assert window._maybe_auto_install_on_exit() is True
        assert manager.calls == [("start_install", False, False, False)]
        assert window._maybe_auto_install_on_exit() is False
        assert len(manager.calls) == 1
        window._shutdown_update_manager()
        assert manager.calls[-1] == "shutdown"
    finally:
        window._force_quit = True
        window.hide()
        window.close()
        window.deleteLater()
        qapp.processEvents()
