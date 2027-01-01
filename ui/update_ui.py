"""软件更新面板与对话框：展示后台校验进度，并承接用户的下载/安装操作。"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QSignalBlocker, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .theme import Theme
from .widgets import ToggleSwitch, _DialogBase


def _human_size(value: int) -> str:
    amount = float(max(0, int(value)))
    for unit in ("B", "KB", "MB", "GB"):
        if amount < 1024 or unit == "GB":
            return f"{amount:.1f} {unit}" if unit != "B" else f"{int(amount)} B"
        amount /= 1024
    return ""


class UpdatePanel(QWidget):
    """可嵌入「软件更新」对话框和设置页的实时更新面板。"""

    installRequested = Signal(bool)  # True=安装后重新打开；False=直接退出

    def __init__(self, manager, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.manager = manager
        self._last_status = ""
        self._frozen = bool(getattr(manager, "frozen", False))
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        p = Theme.palette()
        controls = p.control_colors()
        self.status_card = QFrame()
        self.status_card.setObjectName("selfUpdateCard")
        self.status_card.setAttribute(Qt.WA_StyledBackground, True)
        self.status_card.setStyleSheet(
            f"QFrame#selfUpdateCard {{ background:{p.surface}; border:1px solid {p.border}; border-radius:11px; }}"
            f"QProgressBar {{ border:none; border-radius:3px; background:{p.surface_alt}; height:6px; text-align:center; }}"
            f"QProgressBar::chunk {{ background:{controls['primary']}; border-radius:3px; }}"
        )
        status_layout = QVBoxLayout(self.status_card)
        status_layout.setContentsMargins(16, 13, 16, 13)
        status_layout.setSpacing(7)

        heading = QHBoxLayout()
        heading.setSpacing(10)
        self.state_label = QLabel("")
        self.state_label.setWordWrap(True)
        state_font = QFont()
        state_font.setPixelSize(Theme.px(14))
        state_font.setBold(True)
        self.state_label.setFont(state_font)
        heading.addWidget(self.state_label, 1)
        self.version_badge = QLabel("")
        self.version_badge.setAlignment(Qt.AlignCenter)
        heading.addWidget(self.version_badge, 0, Qt.AlignTop)
        status_layout.addLayout(heading)

        self.detail_label = QLabel("")
        self.detail_label.setWordWrap(True)
        self.detail_label.setStyleSheet(f"color:{p.text_secondary}; font-size:{Theme.px(11)}px;")
        status_layout.addWidget(self.detail_label)

        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        status_layout.addWidget(self.progress)
        self.progress.hide()

        self.progress_label = QLabel("")
        self.progress_label.setStyleSheet(f"color:{p.text_secondary}; font-size:{Theme.px(10)}px;")
        status_layout.addWidget(self.progress_label)
        self.progress_label.hide()

        self.notes_label = QLabel("")
        self.notes_label.setWordWrap(True)
        self.notes_label.setTextFormat(Qt.PlainText)
        self.notes_label.setStyleSheet(f"color:{p.text}; font-size:{Theme.px(12)}px;")
        self.notes_label.hide()
        status_layout.addWidget(self.notes_label)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.primary_button = QPushButton("检查更新")
        self.primary_button.setObjectName("primary")
        self.primary_button.setMinimumHeight(34)
        self.primary_button.clicked.connect(self._on_primary)
        actions.addWidget(self.primary_button)
        self.secondary_button = QPushButton("")
        self.secondary_button.setObjectName("secondary")
        self.secondary_button.setMinimumHeight(34)
        self.secondary_button.clicked.connect(self._on_secondary)
        self.secondary_button.hide()
        actions.addWidget(self.secondary_button)
        actions.addStretch(1)
        self.result_label = QLabel("")
        self.result_label.setWordWrap(True)
        self.result_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        actions.addWidget(self.result_label)
        status_layout.addLayout(actions)

        if not self._frozen:
            mode_tip = QLabel("当前是源码开发模式：可检查和校验下载，但不会替换程序文件。")
            mode_tip.setWordWrap(True)
            mode_tip.setStyleSheet(f"color:{p.text_tertiary}; font-size:{Theme.px(10)}px;")
            status_layout.addWidget(mode_tip)
        layout.addWidget(self.status_card)

        sources = QLabel(
            "更新清单与 EXE 均由内置 Ed25519 公钥验签；下载后再核对 SHA-256。"
            "更新只替换本程序，不读取、不上传任何写作内容。"
        )
        sources.setWordWrap(True)
        sources.setStyleSheet(f"color:{p.text_secondary}; font-size:{Theme.px(10)}px;")
        layout.addWidget(sources)

        prefs = QFrame()
        prefs.setObjectName("selfUpdatePrefs")
        prefs.setStyleSheet(
            f"QFrame#selfUpdatePrefs {{ background:{p.surface_alt}; border:1px solid {p.border}; border-radius:11px; }}"
        )
        self.prefs_layout = QVBoxLayout(prefs)
        self.prefs_layout.setContentsMargins(16, 11, 16, 11)
        self.prefs_layout.setSpacing(9)
        prefs_title = QLabel("更新偏好")
        prefs_font = QFont()
        prefs_font.setPixelSize(Theme.px(12))
        prefs_font.setBold(True)
        prefs_title.setFont(prefs_font)
        self.prefs_layout.addWidget(prefs_title)
        self.auto_check_switch = ToggleSwitch(bool(manager.preferences.get("auto_check", True)))
        self.auto_download_switch = ToggleSwitch(bool(manager.preferences.get("auto_download", True)))
        self.auto_install_switch = ToggleSwitch(bool(manager.preferences.get("auto_install_on_exit", True)))
        self._add_pref("自动检查更新", "启动后按需静默检查，约每 24 小时一次；手动检查不受此限制", self.auto_check_switch, "auto_check")
        self._add_pref("后台下载新版本", "发现新版后在后台下载并验签，不打断当前使用", self.auto_download_switch, "auto_download")
        self._add_pref("退出时自动安装", "已下载并通过校验的新版在本程序退出后替换，专注进行中不触发", self.auto_install_switch, "auto_install_on_exit")
        layout.addWidget(prefs)

        self.manager.stateChanged.connect(self._apply_state)
        self._apply_state(self.manager.state)

    def _add_pref(self, title: str, hint: str, switch: ToggleSwitch, key: str) -> None:
        row = QHBoxLayout()
        row.setSpacing(12)
        col = QVBoxLayout()
        col.setSpacing(1)
        label = QLabel(title)
        label.setStyleSheet(f"color:{Theme.palette().text}; font-size:{Theme.px(11)}px; font-weight:600;")
        hint_label = QLabel(hint)
        hint_label.setWordWrap(True)
        hint_label.setStyleSheet(f"color:{Theme.palette().text_secondary}; font-size:{Theme.px(10)}px;")
        col.addWidget(label)
        col.addWidget(hint_label)
        row.addLayout(col, 1)
        row.addWidget(switch, 0, Qt.AlignVCenter)
        self.prefs_layout.addLayout(row)
        switch.toggled.connect(lambda checked, k=key: self.manager.set_preferences({k: bool(checked)}))

    def _sync_preferences(self) -> None:
        prefs = self.manager.preferences
        for switch, key in (
            (self.auto_check_switch, "auto_check"),
            (self.auto_download_switch, "auto_download"),
            (self.auto_install_switch, "auto_install_on_exit"),
        ):
            wanted = bool(prefs.get(key, True))
            if switch.isChecked() != wanted:
                with QSignalBlocker(switch):
                    switch.setChecked(wanted, animate=False)

    def _set_badge(self, text: str, color: str) -> None:
        p = Theme.palette()
        self.version_badge.setText(text)
        self.version_badge.setStyleSheet(
            f"color:{color}; font-size:{Theme.px(10)}px; font-weight:700; padding:4px 9px;"
            f"background:transparent; border:1px solid {color}; border-radius:9px;"
        )
        self.version_badge.setVisible(bool(text))
        self.version_badge.setProperty("_palette_hint", p.accent)

    def _apply_state(self, snapshot) -> None:
        state = dict(snapshot or {})
        status = str(state.get("status") or "idle")
        info = state.get("info")
        message = str(state.get("message") or "")
        self._sync_preferences()
        p = Theme.palette()
        self.result_label.setText("")
        self.secondary_button.hide()
        self.secondary_button.setEnabled(True)
        self.primary_button.setObjectName("primary")
        self.primary_button.setVisible(True)
        self.primary_button.setEnabled(True)
        self.primary_button.setText("检查更新")
        self.notes_label.hide()
        self.progress.hide()
        self.progress_label.hide()

        if status == "checking":
            self._set_badge("检查中", p.accent)
            self.state_label.setText("正在检查新版本…")
            self.detail_label.setText(message or f"当前 v{self.manager.current_version}；只读取公开的签名更新清单。")
            self.primary_button.setEnabled(False)
            self.primary_button.setText("检查中…")
        elif status == "up_to_date":
            self._set_badge("最新", p.ok if hasattr(p, "ok") else p.accent)
            self.state_label.setText(f"已是最新版本 v{self.manager.current_version}")
            self.detail_label.setText("没有发现比当前更新的正式版本。")
        elif status == "available":
            latest = getattr(info, "latest", "") or ""
            self._set_badge("发现新版", p.accent)
            self.state_label.setText(f"发现新版本 v{latest}，等待下载")
            self.detail_label.setText(f"当前 v{self.manager.current_version} · 更新包 {_human_size(int(state.get('total') or 0))}")
            self.primary_button.setText("立即下载")
        elif status == "downloading":
            latest = getattr(info, "latest", "") or ""
            self._set_badge("下载中", p.accent)
            self.state_label.setText(f"正在后台下载 v{latest}")
            ratio = max(0.0, min(1.0, float(state.get("progress") or 0.0)))
            self.detail_label.setText("下载完成后会自动核对大小与 SHA-256；校验通过前不会安装。")
            self.progress.setValue(int(ratio * 1000))
            self.progress.show()
            self.progress_label.setText(
                f"{ratio * 100:.0f}% · {_human_size(int(state.get('downloaded') or 0))} / {_human_size(int(state.get('total') or 0))}"
            )
            self.progress_label.show()
            self.primary_button.setText("取消下载")
            self.primary_button.setObjectName("secondary")
        elif status == "ready":
            latest = getattr(info, "latest", "") or ""
            self._set_badge("已校验", p.accent)
            self.state_label.setText(f"新版本 v{latest} 已准备好")
            if self._frozen and self.manager.can_install:
                auto_exit = bool(self.manager.preferences.get("auto_install_on_exit", False))
                exit_hint = (
                    "退出时会自动安装，也可在这里立即重启安装。"
                    if auto_exit
                    else "「退出时自动安装」已关闭；可在这里手动重启或仅退出并安装。"
                )
                self.detail_label.setText(
                    f"已通过清单签名、文件大小与 SHA-256 校验。{exit_hint}专注计时进行中不会安装；下一版启动自检失败会自动回滚。"
                )
            else:
                self.detail_label.setText(
                    "已通过清单签名、文件大小与 SHA-256 校验。当前环境不执行程序文件替换。"
                )
            self.progress.setValue(1000)
            self.progress.show()
            if self._frozen and self.manager.can_install:
                self.primary_button.setText("重启并安装")
                self.secondary_button.setText("退出并安装")
                self.secondary_button.show()
            else:
                self.primary_button.setText("已校验")
                self.primary_button.setEnabled(False)
                self.result_label.setText("此环境不执行程序替换")
        elif status == "installing":
            self._set_badge("安装中", p.accent)
            self.state_label.setText("正在准备安装更新…")
            self.detail_label.setText(message or "安装进程已准备就绪，本窗口即将关闭。")
            self.primary_button.setEnabled(False)
            self.primary_button.setText("安装中…")
        elif status == "available_manual":
            latest = getattr(info, "latest", "") or ""
            self._set_badge("手动更新", p.text_secondary)
            self.state_label.setText(f"发现新版本 v{latest}")
            self.detail_label.setText("该更新清单没有签名自更新包。为保护本机安全，本程序不会自动替换，请打开发布页手动下载。")
            self.primary_button.setText("打开发布页")
            if getattr(info, "url", "").startswith("https://"):
                self.secondary_button.setText("重新检查")
                self.secondary_button.show()
        elif status == "error":
            self._set_badge("需要注意", p.danger if hasattr(p, "danger") else "#C0403F")
            self.state_label.setText(message or "更新检查暂时失败")
            self.detail_label.setText(
                f"当前 v{self.manager.current_version} 不受影响；可稍后重试。"
                + ("已下载的更新包仍在，可重新下载或检查下一次更新。" if info is not None else "")
            )
            if info is not None and getattr(info, "can_self_update", False):
                self.primary_button.setText("重新下载")
            else:
                self.primary_button.setText("重新检查")
            if info is not None and getattr(info, "url", "").startswith("https://"):
                self.secondary_button.setText("打开发布页")
                self.secondary_button.show()
        else:
            self._set_badge(f"v{self.manager.current_version}", p.accent)
            self.state_label.setText(f"黄拉丁工具箱 v{self.manager.current_version}")
            self.detail_label.setText(message if status != "idle" or message else "尚未检查更新。点击下方按钮检查已签名的官方版本。")

        if info is not None and getattr(info, "notes", ""):
            self.notes_label.setText("更新说明\n" + str(info.notes))
            self.notes_label.show()
        self._restyle_actions()
        self._last_status = status

    def _restyle_actions(self) -> None:
        for button in (self.primary_button, self.secondary_button):
            button.style().unpolish(button)
            button.style().polish(button)

    def _on_primary(self) -> None:
        state = self.manager.state
        status = state.get("status")
        info = state.get("info")
        if status in {"idle", "up_to_date"}:
            self.manager.start_check(force=True)
        elif status == "available_manual":
            self._open_release_page(info)
        elif status == "available":
            self.manager.download_now()
        elif status == "downloading":
            self.manager.cancel_download()
        elif status in {"ready", "installing"}:
            if status == "ready" and self._frozen and self.manager.can_install:
                # 立即重启安装：由主窗口确认后启动 worker 并退出。
                self.installRequested.emit(True)
        elif status == "error":
            if info is not None and getattr(info, "can_self_update", False):
                self.manager.download_now()
            else:
                self.manager.start_check(force=True)

    def _on_secondary(self) -> None:
        state = self.manager.state
        status = state.get("status")
        info = state.get("info")
        if status == "ready" and self._frozen and self.manager.can_install:
            self.installRequested.emit(False)
        elif status == "available_manual":
            self.manager.start_check(force=True)
        elif info is not None and getattr(info, "url", "").startswith("https://"):
            self._open_release_page(info)
        else:
            self.manager.start_check(force=True)

    def _open_release_page(self, info) -> None:
        url = str(getattr(info, "url", "") or "")
        if url.startswith("https://"):
            QDesktopServices.openUrl(QUrl(url))


class SelfUpdateDialog(_DialogBase):
    """主窗口标题栏的「软件更新」入口；保持打开时实时显示下载与校验进度。"""

    installRequested = Signal(bool)

    def __init__(self, manager, *, app_name: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(app_name, "只替换本程序的单文件 exe；更新过程不改动你的写作内容、工具清单和设置。", parent, width=560)
        self.manager = manager
        self.panel = UpdatePanel(manager, self)
        self.panel.installRequested.connect(self._request_install)
        self.root.addWidget(self.panel)
        self.add_buttons()
        buttons = self.shell.findChildren(QPushButton)
        for button in buttons:
            if button.text() == "取消":
                button.setText("关闭")
                button.setObjectName("secondary")
            elif button.text() == "保存":
                button.setText("完成")
                button.setObjectName("primary")
                button.clicked.disconnect()
                button.clicked.connect(self.accept)
        self._restyle()

    def _restyle(self) -> None:
        for button in self.shell.findChildren(QPushButton):
            button.style().unpolish(button)
            button.style().polish(button)

    def _request_install(self, relaunch: bool) -> None:
        # 由主窗口先确认、检查专注状态，再启动 worker；本对话框只转发意图。
        self.installRequested.emit(bool(relaunch))
        # 若主窗口未能开始安装（例如专注进行中），保持对话框打开并刷新状态。
        if self.manager.state.get("status") != "installing":
            self.panel._apply_state(self.manager.state)
            return
        self.accept()
