"""设置与关于对话框（从 ui/widgets.py 拆出）。

这两个对话框各自 1000+/300+ 行，且只被主窗口与工具脚本调用；它们依赖
widgets 里的基础控件，而基础控件不依赖它们，因此放在独立模块里，
保持单向依赖。widgets.py 末尾提供惰性兼容导出，旧导入路径仍可用。
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Optional, Tuple

from PySide6.QtCore import QIODevice, QSaveFile, Qt, QTimer, QUrl, Signal, QEventLoop
from PySide6.QtGui import QDesktopServices, QFont, QTextCursor
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QTextBrowser,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)

from core.agents.models import Provider
from core.clipboard import (
    DEFAULT_EXCLUDE_TEXT,
    DEFAULT_IMAGE_MAX_KB,
    IMAGE_MAX_CHOICES_KB,
    clamp_image_max_kb,
)
from core.models import APP_VERSION
from core.paths import crash_log_path
from core.sprite_rules import DAILY_GOAL_OPTIONS, DEFAULT_DAILY_GOAL, daily_goal_value

from . import agent_art as art
from .agent_art import DEFAULT_SCALE, DEFAULT_SKIN
from .theme import Theme, app_icon, glyph_icon, icon_pixmap
from .update_ui import UpdatePanel
from .update_service import UpdateService
from .update_download import (
    InstallerDownload, UpdateCancelled, UpdateFileError, check_expected, expected_size,
    launch_after_exit, proof_report, safe_download_name, stage_installer, update_expected,
)
from core.update import checksum_for_file, normalize_sha256
from .widgets import (
    SegmentBar,
    ToggleSwitch,
    _DialogBase,
    _device_has_battery,
    _SettingRow,
    _ShellPicker,
    _SkinPicker,
    _TabBar,
    _ThemePicker,
)


class AppSettingsDialog(_DialogBase):
    """设置面板：分「通用 / 桌面小电脑 / 粘贴 / 数据 / 更新」五页，一屏能看完。

    原来是一长条，滚两屏才到底。分成标签页后同类改动挨在一起，
    找开关不用上下找；每页长度不同，换页时由 _relayout() 重算对话框高度。
    所有开关仍由调用方写回 state.json，不依赖系统注册表。
    """

    TABS = ("通用", "桌面小电脑", "粘贴", "数据", "更新")
    HEIGHT = 960

    # 每改一项就发一次（只带改动的那几个键）：主窗口拿它做实时预览。
    # 没有这条通道时，换外壳/造型要按「保存」才生效，等于设置面板没有预览。
    liveChanged = Signal(dict)
    updateInstallRequested = Signal(bool)

    def __init__(
        self,
        app_name: str,
        subtitle: str,
        ui: Optional[dict] = None,
        stats: Optional[dict] = None,
        on_clear_activity=None,
        parent: Optional[QWidget] = None,
        autostart: Optional[dict] = None,
        on_autostart_change=None,
        on_preview_sound=None,
        hydration: Optional[dict] = None,
        on_water_record=None,
        on_backup=None,
        on_import_backup=None,
        on_open_backups=None,
        backup_status: str = "",
        stats_provider=None,
        backup_status_provider=None,
        update_manager=None,
    ):
        super().__init__(
            "设置",
            "改动保存在本机数据目录（state.json / user_tools.json）；更新检查只读取公开清单，不上传任何写作内容。",
            parent,
            width=560,
        )
        self.reset_requested = False
        self.import_restart_requested = False
        self.import_restart_message = ""
        self._on_clear_activity = on_clear_activity
        self._on_backup = on_backup
        self._on_import_backup = on_import_backup
        self._on_open_backups = on_open_backups
        self._backup_status = str(backup_status or "")
        self._backup_status_provider = backup_status_provider
        self._backup_status_loaded = backup_status_provider is None or bool(backup_status)
        self._backup_include_clipboard = False
        self._hydration = dict(hydration or {})
        self._on_water_record = on_water_record
        self._ui = dict(ui or {})
        self._stats = dict(stats or {})
        self._stats_provider = stats_provider
        self._stats_loaded = stats is not None
        # 开机自启不在 state.json 里，唯一真相是注册表：面板只负责展示 + 转发开关，
        # 状态文案由主窗口回读后传回来（"已开启"必须等于"真的会启动"）
        self._autostart = dict(autostart or {})
        self._on_autostart_change = on_autostart_change
        self._autostart_busy = False
        # 试听：真正的播放器在主窗口手里（它管音量档与开关），面板只发意图
        self._on_preview_sound = on_preview_sound
        self._app_name = app_name
        self._subtitle = subtitle
        self._update_manager = update_manager
        self.update_panel = None
        self._path_edits: dict = {}  # key -> QLineEdit，_path_row 回填，result() 读取
        self._on_clear_clipboard_cb = None

        # 高度定死：换页时窗口不跟着跳，翻标签才不晃眼。
        # 页面比可视区高的话各自带一条滚动条，不靠外层撑。
        self._auto_height = False
        self.setFixedHeight(self.HEIGHT)

        # ---- 标签栏 ----
        self.tab_bar = _TabBar(list(self.TABS), 0)
        self.tab_bar.changed.connect(self._on_tab_changed)
        self.root.addWidget(self.tab_bar)

        # 标签栏下沿一条细分隔线，把「页签」和「内容」两层的层级分开
        tab_rule = QFrame()
        tab_rule.setObjectName("tabRule")
        tab_rule.setFixedHeight(1)
        self.root.addWidget(tab_rule)

        self.stack = None
        self._built_pages: set[int] = set()
        self._theme_builders: list = []
        self._stack_index = self.root.count()
        self._build_pages()

        self.add_buttons()

    def _build_pages(self, built: Optional[set[int]] = None) -> None:
        """建立页面容器与占位页，只构建已经需要的页面。

        打开设置时默认只造「通用」页；其余页面第一次点开时才由 `_ensure_page` 构建。
        换主题时（见 refresh_theme）传入 built，只重建用户已经打开过的页面。
        """
        self.stack = QStackedWidget()
        self.root.insertWidget(self._stack_index, self.stack)
        self._built_pages = set()
        self._theme_builders = []
        for _ in self.TABS:
            # 先占位，保证标签下标与 stack 下标始终一致
            self.stack.addWidget(QWidget())
        if built is None:
            self._ensure_page(self.tab_bar.current())
        else:
            for index in sorted(i for i in built if 0 <= i < len(self.TABS)):
                self._ensure_page(index)
        self.stack.setCurrentIndex(self.tab_bar.current())
        self._style_side_labels()

    def _ensure_page(self, index: int) -> None:
        """第一次进入某个标签时才创建它的内容，并替换占位页。"""
        if not (0 <= index < len(self.TABS)) or index in self._built_pages:
            return
        if index == 3:
            # 统计与备份状态只在真正打开数据页时查询，不拖慢打开设置
            self._load_data_snapshot()
        builders = (self._build_general, self._build_ball, self._build_clipboard, self._build_data, self._build_update)
        page = QWidget()
        self._theme_builders.append(page)
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 10, 8, 0)
        page_layout.setSpacing(10)
        builders[index](page_layout)
        # 页面比可视区短时，余量全留在底部：不然会被各段均分，行距忽宽忽窄
        page_layout.addStretch(1)
        holder = QScrollArea()
        holder.setWidgetResizable(True)
        holder.setFrameShape(QFrame.NoFrame)
        holder.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        holder.setWidget(page)
        placeholder = self.stack.widget(index)
        self.stack.insertWidget(index, holder)
        if placeholder is not None:
            self.stack.removeWidget(placeholder)
            placeholder.deleteLater()
        self._built_pages.add(index)

    def _load_data_snapshot(self) -> None:
        """数据页的统计/备份状态等只读查询延迟到第一次打开数据页。"""
        if not self._stats_loaded and self._stats_provider is not None:
            self._stats_loaded = True
            try:
                self._stats = dict(self._stats_provider() or {})
            except Exception:
                self._stats = {}
        if not self._backup_status_loaded and self._backup_status_provider is not None:
            self._backup_status_loaded = True
            try:
                self._backup_status = str(self._backup_status_provider() or "")
            except Exception:
                pass

    def _build_update(self, layout: QVBoxLayout) -> None:
        """第五页：自更新实时状态与三个偏好开关。"""
        if self._update_manager is None:
            card, body = self._section_card("软件更新")
            tip = QLabel("当前入口未连接更新管理器，请从主窗口标题栏的更新按钮检查版本。")
            tip.setWordWrap(True)
            tip.setStyleSheet(f"color:{Theme.palette().text_secondary}; font-size:{Theme.px(11)}px;")
            body.addWidget(tip)
            layout.addWidget(card)
            return
        panel = UpdatePanel(self._update_manager)
        self.update_panel = panel
        panel.installRequested.connect(lambda relaunch: self.updateInstallRequested.emit(bool(relaunch)))
        layout.addWidget(panel)

    def refresh_theme(self) -> None:
        """原地重刷样式：保留已填写的设置、焦点、页签与滚动位置，不查询数据。"""
        if self.stack is not None:
            self._apply_dialog_sheet()
            # 切换页签时其余 built 页不一定在 isVisible 范围内；全都重刷，
            # 才能保证回来时内置 QSS 和自绘控件都已经是新配色。
            self._repolish_pages()
            self.tab_bar.refresh_theme()
            self.update()

    def _repolish_pages(self) -> None:
        for page in self._theme_builders:
            for widget in [page, *page.findChildren(QWidget)]:
                style = widget.style()
                style.unpolish(widget)
                style.polish(widget)
                widget.update()
            page.updateGeometry()
        self._style_side_labels()

    def _style_side_labels(self) -> None:
        """面板里几处常驻说明（统计行、恢复提示、尺寸读数）跟着主题重上色。"""
        p = Theme.palette()
        for name in ("stats_label", "scale_value_label", "reset_hint_label"):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.setStyleSheet(f"color:{p.text_secondary}; font-size:11px;")

    # ---------- 三个页面 ----------

    def _build_general(self, layout: QVBoxLayout) -> None:
        ui = self._ui
        light_theme = ui.get("light_theme", "light")
        dark_theme = ui.get("dark_theme", "dark")
        theme_mode = ui.get("theme_mode", "light" if "dark" in ui else "system")
        dark_state = bool(ui.get("dark", False))

        card, body = self._section_card("界面")
        self.theme_picker = _ThemePicker(light_theme, dark_theme, theme_mode, dark_state)
        body.addWidget(self.theme_picker)
        self.theme_picker.changed.connect(
            lambda lt, dt, tm, d: self._emit_live(
                {"light_theme": lt, "dark_theme": dt, "theme_mode": tm, "dark": d}
            )
        )
        # 界面字号：紧凑 / 标准 / 宽松，切档即时生效（样式表 + 页面重建）
        font_value = ui.get("font_size", "normal")
        font_index = {"compact": 0, "normal": 1, "large": 2}.get(font_value, 1)
        self.font_segment = SegmentBar(["紧凑", "标准", "宽松"], font_index)
        self.font_segment.setFixedWidth(228)
        body.addWidget(
            self._row(
                "界面字号",
                "整体放大或缩小界面文字，说明与状态文字也会跟着调整",
                self.font_segment,
            )
        )
        self.font_segment.changed.connect(
            lambda index: self._emit_live(
                {"font_size": ("compact", "normal", "large")[index]}
            )
        )
        view_value = str(ui.get("tool_view") or "grid")
        self.tool_view_segment = SegmentBar(["网格", "列表"], 1 if view_value == "list" else 0)
        self.tool_view_segment.setFixedWidth(168)
        body.addWidget(
            self._row(
                "工具展示方式",
                "网格排成卡片墙；列表一行一个，适合工具很多时快速查找",
                self.tool_view_segment,
            )
        )
        self.tool_view_segment.changed.connect(
            lambda index: self._emit_live({"tool_view": "list" if index == 1 else "grid"})
        )
        size_value = str(ui.get("card_size") or "medium")
        self.card_size_segment = SegmentBar(
            ["紧凑", "标准", "舒适"], {"small": 0, "medium": 1, "large": 2}.get(size_value, 1)
        )
        self.card_size_segment.setFixedWidth(210)
        body.addWidget(
            self._row(
                "卡片大小（网格）",
                "调整卡片墙单张卡片的尺寸；列表视图不受影响",
                self.card_size_segment,
            )
        )
        self.card_size_segment.changed.connect(
            lambda index: self._emit_live(
                {"card_size": ("small", "medium", "large")[index]}
            )
        )
        layout.addWidget(card)

        # ---- 喝水管理：开关 / 间隔 / 每次量 / 目标 / 今日概览 ----
        card, body = self._section_card("喝水管理")
        p = Theme.palette()
        h = self._hydration
        # 设置面板只保留总开关：间隔、饮量、目标都搬到喝水自己的页面里
        self.water_switch = ToggleSwitch(bool(h.get("enabled", False)))
        body.addWidget(
            self._row(
                "喝水提醒",
                "开启后到点托盘轻提醒；详细设置请到喝水页面",
                self.water_switch,
            )
        )
        self.water_switch.toggled.connect(
            lambda checked: self._emit_live({"water_enabled": bool(checked)})
        )
        layout.addWidget(card)

        card, body = self._section_card("应用图标")
        logo_value = ui.get("logo", "default")
        self.logo_segment = SegmentBar(
            ["经典鼹鼠", "复古终端"], 0 if logo_value != "retro" else 1
        )
        body.addWidget(
            self._row(
                "应用图标",
                "换软件的 logo，侧边栏、托盘与关于页都会跟着变",
                self.logo_segment,
            )
        )
        self.logo_segment.changed.connect(
            lambda index: self._emit_live({"logo": "retro" if index == 1 else "default"})
        )
        layout.addWidget(card)

        # ---- 启动与实例 ----
        # 这一组回答的是"开机之后它怎么出现"，和「交互」里的"用起来怎样"分开：
        # 自启、首帧、延迟、单实例是同一件事的四个面，放一起才讲得通。
        p = Theme.palette()
        card, body = self._section_card("启动与实例")
        state = self._autostart
        self.autostart_switch = ToggleSwitch(bool(state.get("enabled")))
        body.addWidget(
            self._row(
                "开机自启",
                "登录后自动在后台运行，不弹窗、不抢焦点（改完立即生效）",
                self.autostart_switch,
            )
        )
        self.autostart_status = QLabel(str(state.get("summary") or "未开启"))
        self.autostart_status.setWordWrap(True)
        self.autostart_status.setStyleSheet(
            f"color:{p.text_secondary}; font-size:{Theme.px(11)}px;"
        )
        body.addWidget(self.autostart_status)
        self.autostart_switch.toggled.connect(self._on_autostart_toggled)

        start_view = str(ui.get("start_view", "window"))
        self.start_view_segment = SegmentBar(
            ["主窗口", "悬浮球", "托盘"],
            {"window": 0, "ball": 1, "tray": 2}.get(start_view, 0),
        )
        self.start_view_segment.setFixedWidth(198)
        body.addWidget(
            self._row(
                "启动时显示",
                "自己点开时首帧露哪一面；开机自启一律走后台",
                self.start_view_segment,
            )
        )
        self.start_view_segment.changed.connect(
            lambda index: self._emit_live(
                {"start_view": ("window", "ball", "tray")[index]}
            )
        )

        self.start_delay_slider = QSlider(Qt.Horizontal)
        self.start_delay_slider.setRange(0, 120)
        self.start_delay_slider.setSingleStep(5)
        self.start_delay_slider.setPageStep(15)
        self.start_delay_slider.setValue(int(ui.get("start_delay", 0) or 0))
        self.start_delay_slider.setFixedWidth(150)
        self.start_delay_value = QLabel()
        self.start_delay_value.setFixedWidth(46)
        self.start_delay_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.start_delay_value.setStyleSheet(
            f"color:{p.text_secondary}; font-size:{Theme.px(11)}px;"
        )

        def _delay_text(value: int) -> str:
            return "立即" if value <= 0 else f"{value} 秒"

        self.start_delay_value.setText(_delay_text(self.start_delay_slider.value()))
        self.start_delay_slider.valueChanged.connect(
            lambda value: self.start_delay_value.setText(_delay_text(value))
        )
        self.start_delay_slider.valueChanged.connect(
            lambda value: self._emit_live({"start_delay": int(value)})
        )
        delay_row = QWidget()
        delay_layout = QHBoxLayout(delay_row)
        delay_layout.setContentsMargins(0, 0, 0, 0)
        delay_layout.setSpacing(8)
        delay_layout.addWidget(self.start_delay_slider)
        delay_layout.addWidget(self.start_delay_value)
        body.addWidget(
            self._row(
                "启动延迟",
                "只在开机自启时生效：等桌面加载完再起，登录不会变慢",
                delay_row,
            )
        )

        single = QLabel("已启用")
        single.setStyleSheet(
            f"color:{p.accent}; background:{p.accent_soft}; border-radius:8px; "
            f"padding:2px 9px; font-size:{Theme.px(10)}px; font-weight:700;"
        )
        body.addWidget(
            self._row(
                "只运行一份",
                "再次双击快捷方式不会开出第二个副本，只会把已有窗口叫到前台——避免两个进程同时写数据文件",
                single,
            )
        )
        layout.addWidget(card)

        card, body = self._section_card("交互")
        self.tips_switch = ToggleSwitch(bool(ui.get("show_tips", True)))
        body.addWidget(
            self._row(
                "软件预览悬浮框",
                "鼠标停留在卡片上时浮出名称、版本与详细介绍",
                self.tips_switch,
            )
        )
        self.tips_switch.toggled.connect(
            lambda checked: self._emit_live({"show_tips": bool(checked)})
        )
        self.hide_switch = ToggleSwitch(bool(ui.get("hide_after_launch", False)))
        body.addWidget(
            self._row(
                "启动软件后收起",
                "双击卡片启动某个软件后，把工具箱收进托盘（开着悬浮球就收进悬浮球）",
                self.hide_switch,
            )
        )
        self.hide_switch.toggled.connect(
            lambda checked: self._emit_live({"hide_after_launch": bool(checked)})
        )
        self.tray_switch = ToggleSwitch(bool(ui.get("close_to_tray", True)))
        body.addWidget(
            self._row(
                "关闭时最小化到托盘",
                "关掉窗口仍在后台运行，可用 Ctrl+Alt+Space 随时呼出",
                self.tray_switch,
            )
        )
        self.tray_switch.toggled.connect(
            lambda checked: self._emit_live({"close_to_tray": bool(checked)})
        )
        self.confirm_quit_switch = ToggleSwitch(bool(ui.get("confirm_quit", True)))
        body.addWidget(
            self._row(
                "退出前二次确认",
                "点退出时先弹确认框，防止悬浮球或托盘一点就走；在弹窗里勾『不再提醒』可关掉本项",
                self.confirm_quit_switch,
            )
        )
        self.confirm_quit_switch.toggled.connect(
            lambda checked: self._emit_live({"confirm_quit": bool(checked)})
        )
        self.ball_switch = ToggleSwitch(bool(ui.get("floating_ball", True)))
        body.addWidget(
            self._row(
                "桌面悬浮球",
                "最小化或关闭后，桌面留一枚小圆窗显示占用，点一下召回工具箱",
                self.ball_switch,
            )
        )
        self.ball_switch.toggled.connect(
            lambda checked: self._emit_live({"floating_ball": bool(checked)})
        )
        layout.addWidget(card)

    def _build_ball(self, layout: QVBoxLayout) -> None:
        ui = self._ui
        # 这一页内容太多，按「外观 / 监视 / 声音 / 耗电」分成四个子页；
        # 先建卡片，最后统一塞进子页栈，避免一屏 1200px 的滚动。
        cards = {"look": [], "monitor": [], "sound": [], "power": []}
        card, body = self._section_card("监视与行为")
        self.watch_switch = ToggleSwitch(bool(ui.get("watch_agents", True)))
        body.addWidget(
            self._row(
                "监视 agent 状态",
                "小电脑屏幕里坐着正在跑的会话：工作中、思考中、等你确认、刚完成各有姿态；"
                "支持 WorkBuddy 与 DeepSeek Harness",
                self.watch_switch,
            )
        )
        self.watch_switch.toggled.connect(
            lambda checked: self._emit_live({"watch_agents": bool(checked)})
        )
        self.snap_switch = ToggleSwitch(bool(ui.get("snap_to_edge", True)))
        body.addWidget(
            self._row(
                "吸附到窗口边缘",
                "拖到别的窗口边自动贴住并跟随移动",
                self.snap_switch,
            )
        )
        self.snap_switch.toggled.connect(
            lambda checked: self._emit_live({"snap_to_edge": bool(checked)})
        )
        self.danmaku_switch = ToggleSwitch(bool(ui.get("danmaku", True)))
        body.addWidget(
            self._row(
                "屏幕弹幕",
                "机器人身后实时滚过 agent 状态与在做什么",
                self.danmaku_switch,
            )
        )
        self.danmaku_switch.toggled.connect(
            lambda checked: self._emit_live({"danmaku": bool(checked)})
        )
        cards["monitor"].append(card)

        # ---- 动画帧率：闲时档位 + 电池自动降帧 ----
        p = Theme.palette()
        card, body = self._section_card("动画与耗电")
        note = QLabel(
            "忙时固定 30fps 保证指针顺滑；这里只调没有 agent 在跑时的闲时帧率。"
            "帧率越低越省电，动画会稍微没那么顺。"
        )
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{p.text_secondary}; font-size:{Theme.px(11)}px;")
        body.addWidget(note)

        idle_fps = int(ui.get("idle_fps", 8))
        fps_index = {8: 0, 12: 1, 24: 2}.get(idle_fps, 0)
        self.idle_fps_segment = SegmentBar(["省电 8", "均衡 12", "顺滑 24"], fps_index)
        body.addWidget(self._row("闲时帧率", "无会话时的动画刷新速度", self.idle_fps_segment))
        self.idle_fps_segment.changed.connect(
            lambda idx: self._emit_live({"idle_fps": (8, 12, 24)[idx]})
        )

        self.battery_saver_switch = ToggleSwitch(bool(ui.get("battery_saver", True)))
        body.addWidget(
            self._row(
                "电池模式自动降帧",
                "用电池时再把闲时帧率减半，插电后自动恢复",
                self.battery_saver_switch,
            )
        )
        self.battery_saver_switch.toggled.connect(
            lambda checked: self._emit_live({"battery_saver": bool(checked)})
        )
        if not _device_has_battery():
            hint = QLabel("当前设备未检测到电池，此选项仅在笔记本上生效。")
            hint.setWordWrap(True)
            hint.setStyleSheet(f"color:{p.text_tertiary}; font-size:{Theme.px(10)}px;")
            body.addWidget(hint)
        cards["power"].append(card)

        # ---- 音效：四个事件一套音色，这里只摆开关与音量 ----
        p = Theme.palette()
        card, body = self._section_card("音效")
        note = QLabel(
            "四个音由同一台合成器发出，音色同源，靠音高与节奏区分："
            "完成是句号，催你是敲门。总开关关掉后，下面几项都不响。"
        )
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{p.text_secondary}; font-size:{Theme.px(11)}px;")
        body.addWidget(note)

        self.sound_switch = ToggleSwitch(bool(ui.get("agent_sound", True)))
        body.addWidget(
            self._row("启用音效", "声音只在你看不到屏幕时替你看一眼", self.sound_switch)
        )
        self.sound_switch.toggled.connect(
            lambda checked: self._emit_live({"agent_sound": bool(checked)})
        )
        self.sound_switch.toggled.connect(self._sync_sound_children)

        self.chime_switch = ToggleSwitch(bool(ui.get("sound_done", True)))
        self._sound_rows = []
        _row = self._row(
            "干完了", "三音上行，落在高音上，听起来是个句号", self.chime_switch
        )
        self._sound_rows.append(_row)
        body.addWidget(_row)
        self.chime_switch.toggled.connect(
            lambda checked: self._emit_live({"sound_done": bool(checked)})
        )

        self.nudge_switch = ToggleSwitch(bool(ui.get("sound_nudge", True)))
        _row = self._row(
            "没搭理我再敲一次",
            "干完 40 秒还没人理，且窗口不在前台时，敲两下——同一个任务只催一次",
            self.nudge_switch,
        )
        self._sound_rows.append(_row)
        body.addWidget(_row)
        self.nudge_switch.toggled.connect(
            lambda checked: self._emit_live({"sound_nudge": bool(checked)})
        )

        self.tap_switch = ToggleSwitch(bool(ui.get("sound_tap", False)))
        _row = self._row(
            "开工了", "一声轻「嗒」。派活频繁时会有点吵，默认关", self.tap_switch
        )
        self._sound_rows.append(_row)
        body.addWidget(_row)
        self.tap_switch.toggled.connect(
            lambda checked: self._emit_live({"sound_tap": bool(checked)})
        )

        self.night_switch = ToggleSwitch(bool(ui.get("sound_night", True)))
        _row = self._row(
            "夜间静音",
            "22:00–08:00 一声不响；真需要知道的事，早上打开还在那儿",
            self.night_switch,
        )
        self._sound_rows.append(_row)
        body.addWidget(_row)
        self.night_switch.toggled.connect(
            lambda checked: self._emit_live({"sound_night": bool(checked)})
        )

        self.sound_volume_segment = SegmentBar(
            ["轻", "标准"],
            0 if str(ui.get("sound_volume", "normal")) == "soft" else 1,
        )
        self.sound_volume_segment.setFixedWidth(140)
        _row = self._row(
            "音量", "合成时就把波形压低，不依赖系统音量", self.sound_volume_segment
        )
        self._sound_rows.append(_row)
        body.addWidget(_row)
        self.sound_volume_segment.changed.connect(
            lambda index: self._emit_live({"sound_volume": "soft" if index == 0 else "normal"})
        )

        preview_row = QWidget()
        preview_layout = QHBoxLayout(preview_row)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        preview_layout.setSpacing(6)
        for event, label in (("chime", "完成"), ("knocks", "催促"), ("tap", "开工")):
            button = QPushButton(label)
            button.setObjectName("small")
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda _c=False, e=event: self._preview_sound(e))
            preview_layout.addWidget(button)
        body.addWidget(self._row("试听", "照当前音量放一遍，挑档位不用等真事发生", preview_row))
        self._sync_sound_children(self.sound_switch.isChecked())
        cards["sound"].append(card)

        card, body = self._section_card("桌面摆放")
        self.on_top_switch = ToggleSwitch(bool(ui.get("ball_always_on_top", True)))
        body.addWidget(
            self._row(
                "总在最前",
                "关掉后小电脑会被其他窗口盖住，想让它变回一块普通桌面摆件时用",
                self.on_top_switch,
            )
        )
        self.on_top_switch.toggled.connect(
            lambda checked: self._emit_live({"ball_always_on_top": bool(checked)})
        )
        self.idle_dim_switch = ToggleSwitch(bool(ui.get("ball_idle_dim", False)))
        body.addWidget(
            self._row(
                "空闲时变淡",
                "鼠标离开后慢慢降到半透明，不抢桌面视线；碰一下就恢复",
                self.idle_dim_switch,
            )
        )
        self.idle_dim_switch.toggled.connect(
            lambda checked: self._emit_live({"ball_idle_dim": bool(checked)})
        )
        self.ball_click_segment = SegmentBar(
            ["叫出工具箱", "打开天气"],
            0 if str(ui.get("ball_click_action", "toolbox")) != "weather" else 1,
        )
        self.ball_click_segment.setFixedWidth(206)
        body.addWidget(
            self._row(
                "单击小电脑",
                "单击机身时做什么；点屏幕和拨杆仍按各自原本的含义响应",
                self.ball_click_segment,
            )
        )
        self.ball_click_segment.changed.connect(
            lambda index: self._emit_live(
                {"ball_click_action": "weather" if index == 1 else "toolbox"}
            )
        )
        self.ball_screen_segment = SegmentBar(
            ["记住位置", "主屏右下"],
            0 if str(ui.get("ball_screen", "last")) != "primary" else 1,
        )
        self.ball_screen_segment.setFixedWidth(206)
        body.addWidget(
            self._row(
                "显示在",
                "换了显示器或分辨率后小电脑跑到屏幕外时，改成「主屏右下」重新落位",
                self.ball_screen_segment,
            )
        )
        self.ball_screen_segment.changed.connect(
            lambda index: self._emit_live(
                {"ball_screen": "primary" if index == 1 else "last"}
            )
        )
        cards["look"].append(card)

        card, body = self._section_card("数据源路径")
        body.addWidget(self._path_note())
        self.workbuddy_path_edit, self.workbuddy_path_status = self._path_row(
            "WorkBuddy", "workbuddy_dir", "会话转录与 workbuddy.db 所在的 .workbuddy 目录"
        )
        body.addWidget(self.workbuddy_path_edit)
        self.harness_path_edit, self.harness_path_status = self._path_row(
            "Harness", "harness_dir", "会话记录所在的 .dsh 目录（DSH_HOME）"
        )
        body.addWidget(self.harness_path_edit)
        cards["monitor"].append(card)

        card, body = self._section_card("小电脑屏幕")
        self.mini_mode_segment = SegmentBar(
            ["AI 会话", "屏幕小精灵"], 1 if ui.get("mini_mode") == "sprite" else 0
        )
        body.addWidget(
            self._row(
                "屏幕内容",
                "AI 会话：机器人盯住 WorkBuddy / Harness 会话；屏幕小精灵：把工具箱里的 Word 文件当养料，陪自己写材料",
                self.mini_mode_segment,
            )
        )
        self.mini_mode_segment.changed.connect(
            lambda index: self._emit_live({"mini_mode": "sprite" if index == 1 else "agent"})
        )
        goal_value = daily_goal_value(ui.get("daily_goal", DEFAULT_DAILY_GOAL))
        try:
            goal_index = DAILY_GOAL_OPTIONS.index(goal_value)
        except ValueError:
            goal_index = DAILY_GOAL_OPTIONS.index(DEFAULT_DAILY_GOAL)
        self.daily_goal_segment = SegmentBar(
            ["关闭", "200 字", "300 字", "500 字", "1000 字"], goal_index
        )
        body.addWidget(
            self._row(
                "每日写字目标",
                "以工具箱里 Word 文件当天新增字数为准；达成后默契 +10，同一天只奖励一次",
                self.daily_goal_segment,
            )
        )
        self.daily_goal_segment.changed.connect(
            lambda index: self._emit_live({"daily_goal": DAILY_GOAL_OPTIONS[index]})
        )
        self.sprite_name_edit = QLineEdit(str(ui.get("sprite_name", "小精灵")))
        self.sprite_name_edit.setMaxLength(16)
        self.sprite_name_edit.setPlaceholderText("小精灵")
        self.sprite_name_edit.setFixedWidth(150)
        self.sprite_name_edit.textChanged.connect(
            lambda text: self._emit_live({"sprite_name": text.strip() or "小精灵"})
        )
        body.addWidget(
            self._row("小精灵名字", "最多 16 个字，显示在小电脑屏幕和成长面板里", self.sprite_name_edit)
        )
        self.sprite_quiet_switch = ToggleSwitch(bool(ui.get("sprite_quiet", False)))
        self.sprite_quiet_switch.toggled.connect(
            lambda checked: self._emit_live({"sprite_quiet": bool(checked)})
        )
        body.addWidget(
            self._row(
                "勿扰模式",
                "开启后不弹出小精灵通知和悬停卡片；专注计时与互动照常工作",
                self.sprite_quiet_switch,
            )
        )
        animation_value = str(ui.get("sprite_animation", "normal"))
        animation_index = {"calm": 0, "normal": 1, "lively": 2}.get(animation_value, 1)
        self.sprite_animation_segment = SegmentBar(["安静", "正常", "活泼"], animation_index)
        self.sprite_animation_segment.changed.connect(
            lambda index: self._emit_live(
                {"sprite_animation": ("calm", "normal", "lively")[max(0, min(2, int(index)))]}
            )
        )
        body.addWidget(
            self._row(
                "动画强度",
                "安静：少动、间隔长；活泼：动作更频繁、幅度更大（开启勿扰时自动收敛）",
                self.sprite_animation_segment,
            )
        )
        sprite_hint = QLabel(
            "Word 文件直接放进工具箱即可，不用另外选写作文件夹；"
            "支持 .docx/.docm/.dotx/.odt/.txt/.md，旧版 .doc/.wps 暂不统计。"
            "小精灵模式固定使用小电脑屏幕。"
        )
        sprite_hint.setWordWrap(True)
        sprite_hint.setStyleSheet(
            f"color:{Theme.palette().text_secondary}; font-size:{Theme.px(11)}px;"
        )
        body.addWidget(sprite_hint)
        cards["look"].append(card)

        card, body = self._section_card("悬浮球外观")
        self.ball_style_segment = SegmentBar(
            ["小电脑", "圆片"], 0 if ui.get("ball_style", "crt") == "crt" else 1
        )
        body.addWidget(
            self._row(
                "外观样式",
                "小电脑能同时装下几个会话；圆片只看 CPU 与内存，更安静",
                self.ball_style_segment,
            )
        )
        self.ball_style_segment.changed.connect(
            lambda index: self._emit_live({"ball_style": "crt" if index == 0 else "orb"})
        )

        self.ball_scale_slider = QSlider(Qt.Horizontal)
        self.ball_scale_slider.setRange(60, 200)
        self.ball_scale_slider.setSingleStep(5)
        self.ball_scale_slider.setPageStep(10)
        self.ball_scale_slider.setValue(int(round(float(ui.get("ball_scale", DEFAULT_SCALE)) * 100)))
        self.ball_scale_slider.setFixedWidth(150)
        self.ball_scale_value = QLabel(f"{self.ball_scale_slider.value()}%")
        self.scale_value_label = self.ball_scale_value
        self.ball_scale_value.setFixedWidth(42)
        self.ball_scale_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.ball_scale_value.setStyleSheet(
            f"color:{Theme.palette().text_secondary}; font-size:11px;"
        )
        self.ball_scale_slider.valueChanged.connect(
            lambda value: self.ball_scale_value.setText(f"{value}%")
        )
        self.ball_scale_slider.valueChanged.connect(
            lambda value: self._emit_live({"ball_scale": round(value / 100.0, 2)})
        )
        scale_row = QWidget()
        scale_layout = QHBoxLayout(scale_row)
        scale_layout.setContentsMargins(0, 0, 0, 0)
        scale_layout.setSpacing(8)
        scale_layout.addWidget(self.ball_scale_slider)
        scale_layout.addWidget(self.ball_scale_value)
        body.addWidget(
            self._row("悬浮球大小", "60%–200%，也可以 Ctrl + 滚轮直接在桌面上缩放", scale_row)
        )
        cards["look"].append(card)

        shell_card, body = self._section_card("外壳与造型")
        # 外壳与造型都不是一行能装下的：各自一块，标题与说明单列
        body.addWidget(self._shell_block(ui))
        body.addWidget(self._skin_block(ui))
        cards["look"].append(shell_card)

        # 四个子页：外观（外壳/造型/大小/摆放）、监视（agent/路径）、
        # 声音（音效）、耗电（帧率/电池）。子页内仍可滚动，但每页只留
        # 一组相关问题，不再是一条 1200px 的长表。
        self.ball_subtabs = SegmentBar(["外观", "监视", "声音", "耗电"], 0)
        self.ball_subtabs.changed.connect(self._on_ball_subtab)
        layout.addWidget(self.ball_subtabs)
        self.ball_substack = QStackedWidget()
        self._ball_subpages = []
        for key in ("look", "monitor", "sound", "power"):
            page = QWidget()
            page_layout = QVBoxLayout(page)
            page_layout.setContentsMargins(0, 6, 0, 0)
            page_layout.setSpacing(14)
            for card in cards[key]:
                page_layout.addWidget(card)
            page_layout.addStretch(1)
            self.ball_substack.addWidget(page)
            self._ball_subpages.append(page)
        layout.addWidget(self.ball_substack, 1)
        # 外壳/造型放第一子页的最上面
        first = self._ball_subpages[0].layout()
        shell_index = first.indexOf(shell_card)
        if shell_index > 0:
            first.removeWidget(shell_card)
            first.insertWidget(0, shell_card)

    def _on_ball_subtab(self, index: int) -> None:
        if 0 <= index < len(getattr(self, "_ball_subpages", [])):
            self.ball_substack.setCurrentIndex(index)

    def _build_clipboard(self, layout: QVBoxLayout) -> None:
        """粘贴管理器页：开关、快捷键、条数上限、敏感来源排除、清空。"""
        ui = self._ui
        card, body = self._section_card("粘贴管理器")
        self.clip_switch = ToggleSwitch(bool(ui.get("clip_enabled", True)))
        body.addWidget(
            self._row(
                "启用粘贴历史",
                "后台记录复制的文本与富文本，Alt+` 随时唤出历史面板",
                self.clip_switch,
            )
        )
        self.clip_switch.toggled.connect(
            lambda checked: self._emit_live({"clip_enabled": bool(checked)})
        )
        layout.addWidget(card)

        card, body = self._section_card("快捷键")
        self.clip_hotkey_edit = QLineEdit(str(ui.get("clip_hotkey", "alt+`")))
        self.clip_hotkey_edit.setObjectName("field")
        self.clip_hotkey_edit.setPlaceholderText("alt+`")
        self.clip_hotkey_edit.setMaximumWidth(140)
        self.clip_hotkey_edit.textChanged.connect(
            lambda _v: self._emit_live({"clip_hotkey": self.clip_hotkey_edit.text().strip() or "alt+`"})
        )
        body.addWidget(
            self._row(
                "唤出快捷键",
                "支持 ctrl / alt / shift / win 组合与字母、数字、space、F1~F12",
                self.clip_hotkey_edit,
            )
        )
        self.otp_switch = ToggleSwitch(bool(ui.get("otp_enabled", True)))
        self.otp_switch.toggled.connect(
            lambda checked: self._emit_live({"otp_enabled": bool(checked)})
        )
        body.addWidget(
            self._row(
                "验证码到达提醒",
                "只读系统「手机连接」通知；提醒不含数字，点击通知或按快捷键可复制最新有效验证码，不写入粘贴历史",
                self.otp_switch,
            )
        )
        self.otp_hotkey_edit = QLineEdit(str(ui.get("otp_hotkey", "ctrl+alt+c")))
        self.otp_hotkey_edit.setObjectName("field")
        self.otp_hotkey_edit.setPlaceholderText("ctrl+alt+c")
        self.otp_hotkey_edit.setMaximumWidth(140)
        self.otp_hotkey_edit.textChanged.connect(
            lambda _v: self._emit_live({"otp_hotkey": self.otp_hotkey_edit.text().strip() or "ctrl+alt+c"})
        )
        body.addWidget(
            self._row(
                "复制验证码快捷键",
                "按下时从手机连接读取最新未过期验证码，只放进剪贴板；到期自动清掉，不进历史",
                self.otp_hotkey_edit,
            )
        )
        layout.addWidget(card)

        card, body = self._section_card("存储")
        self.clip_max_slider = QSlider(Qt.Horizontal)
        self.clip_max_slider.setRange(10, 300)
        self.clip_max_slider.setSingleStep(10)
        self.clip_max_slider.setPageStep(50)
        self.clip_max_slider.setValue(int(ui.get("clip_max_items", 100)))
        self.clip_max_slider.setFixedWidth(150)
        self.clip_max_value = QLabel(f"{self.clip_max_slider.value()} 条")
        self.clip_max_value.setFixedWidth(48)
        self.clip_max_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.clip_max_value.setStyleSheet(
            f"color:{Theme.palette().text_secondary}; font-size:11px;"
        )
        self.clip_max_slider.valueChanged.connect(
            lambda value: self.clip_max_value.setText(f"{value} 条")
        )
        self.clip_max_slider.valueChanged.connect(
            lambda value: self._emit_live({"clip_max_items": int(value)})
        )
        max_row = QWidget()
        max_layout = QHBoxLayout(max_row)
        max_layout.setContentsMargins(0, 0, 0, 0)
        max_layout.setSpacing(8)
        max_layout.addWidget(self.clip_max_slider)
        max_layout.addWidget(self.clip_max_value)
        body.addWidget(self._row("历史条数上限", "超过上限自动淘汰最旧的记录；单条文本 64KB、30 天后自动过期；置顶条目不自动淘汰", max_row))

        self.clip_images_switch = ToggleSwitch(bool(ui.get("clip_images", False)))
        self.clip_images_switch.toggled.connect(self._on_clip_images_toggled)
        body.addWidget(
            self._row(
                "记录图片剪贴板",
                "默认关闭。开启后复制图片也会进历史并显示缩略图；超过下方上限的图片直接跳过、不落盘",
                self.clip_images_switch,
            )
        )
        current_kb = clamp_image_max_kb(ui.get("clip_image_max_kb", DEFAULT_IMAGE_MAX_KB))
        choice_kb = current_kb if current_kb in IMAGE_MAX_CHOICES_KB else DEFAULT_IMAGE_MAX_KB
        labels = [f"{kb // 1024} MB" if kb >= 1024 else f"{kb} KB" for kb in IMAGE_MAX_CHOICES_KB]
        self.clip_image_segment = SegmentBar(labels, IMAGE_MAX_CHOICES_KB.index(choice_kb))
        self.clip_image_segment.setFixedWidth(228)
        self.clip_image_segment.changed.connect(
            lambda idx: self._emit_live({"clip_image_max_kb": int(IMAGE_MAX_CHOICES_KB[idx])})
        )
        self.clip_image_limit_row = self._row(
            "单张图片上限",
            "图片单独存到本机 data/clipboard_images；清空历史时连图片文件一起删掉",
            self.clip_image_segment,
        )
        body.addWidget(self.clip_image_limit_row)
        self._sync_clip_image_children(self.clip_images_switch.isChecked())
        layout.addWidget(card)

        card, body = self._section_card("隐私")
        self.clip_exclude_edit = QLineEdit(str(ui.get("clip_exclude_apps", DEFAULT_EXCLUDE_TEXT)))
        self.clip_exclude_edit.setObjectName("field")
        self.clip_exclude_edit.setPlaceholderText("例如：密码、银行、keepass")
        self.clip_exclude_edit.textChanged.connect(
            lambda _v: self._emit_live(
                {"clip_exclude_apps": self.clip_exclude_edit.text().strip()}
            )
        )
        body.addWidget(
            self._row(
                "来源应用排除",
                "来源窗口标题含这些关键词时不记录（逗号分隔），避免密码/密钥进历史",
                self.clip_exclude_edit,
            )
        )
        self.clip_clear_switch = ToggleSwitch(bool(ui.get("clip_clear_on_exit", False)))
        self.clip_clear_switch.toggled.connect(
            lambda checked: self._emit_live({"clip_clear_on_exit": bool(checked)})
        )
        body.addWidget(
            self._row(
                "退出时清空",
                "关闭工具箱时删除全部粘贴历史，适合共用电脑",
                self.clip_clear_switch,
            )
        )
        clear_clip = QPushButton("清空粘贴历史")
        clear_clip.setObjectName("smallDanger")
        clear_clip.setCursor(Qt.PointingHandCursor)
        clear_clip.clicked.connect(self._clear_clipboard)
        clear_row = QWidget()
        clear_layout = QHBoxLayout(clear_row)
        clear_layout.setContentsMargins(0, 6, 0, 0)
        clear_layout.setSpacing(10)
        clear_hint = QLabel("立即删除已记录的全部粘贴内容，不可恢复")
        clear_hint.setWordWrap(True)
        clear_hint.setStyleSheet(
            f"color:{Theme.palette().text_tertiary}; font-size:11px;"
        )
        clear_layout.addWidget(clear_hint, 1)
        clear_layout.addWidget(clear_clip, 0, Qt.AlignTop)
        body.addWidget(clear_row)
        layout.addWidget(card)

    def _clear_clipboard(self) -> None:
        """清空剪贴板历史：走回调让主窗口清内存态 + 落盘。"""
        if self._on_clear_clipboard_cb is not None:
            self._on_clear_clipboard_cb()

    def set_clip_clear_callback(self, callback) -> None:
        self._on_clear_clipboard_cb = callback

    def _path_note(self) -> QLabel:
        """数据源路径区块的说明：自动探测为主，手动指定兜底。"""
        note = QLabel("留空则自动探测：环境变量 → 运行进程 → 默认位置；找不到时再手动指定目录")
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{Theme.palette().text_tertiary}; font-size:11px;")
        return note

    def _path_row(self, label: str, key: str, hint: str) -> Tuple[QWidget, QLabel]:
        """一行路径配置：左侧名称+说明，右侧输入框（下缀浏览按钮+状态）。返回 (行控件, 状态标签)。

        输入框里预填当前解析出的路径；留空代表「自动探测」。浏览按钮弹目录选择。
        版式与 _SettingRow 对齐：名称在上、说明在下，右侧控件右对齐。
        """
        p = Theme.palette()
        stored = str(self._ui.get(key, "") or "").strip()
        detected = _detected_path(key)

        box = QWidget()
        box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(14)

        # 左侧：名称 + 说明
        column = QVBoxLayout()
        column.setSpacing(3)
        name = QLabel(label)
        name.setStyleSheet(f"color:{p.text}; font-size:12px; font-weight:600;")
        desc = QLabel(hint)
        desc.setWordWrap(True)
        desc.setStyleSheet(f"color:{p.text_tertiary}; font-size:11px;")
        column.addWidget(name)
        column.addWidget(desc)
        row.addLayout(column, 1)

        # 右侧：输入框 + （浏览 + 状态）一行
        right = QVBoxLayout()
        right.setSpacing(5)
        edit = QLineEdit(stored)
        edit.setObjectName("field")
        edit.setPlaceholderText(detected or hint)
        edit.setMinimumWidth(210)
        edit.textChanged.connect(lambda _v: self._emit_live({key: edit.text().strip()}))
        right.addWidget(edit)

        controls = QHBoxLayout()
        controls.setSpacing(8)
        status = QLabel()
        status.setStyleSheet(f"color:{p.text_tertiary}; font-size:11px;")
        browse = QPushButton("浏览…")
        browse.setObjectName("small")
        browse.setCursor(Qt.PointingHandCursor)
        browse.clicked.connect(lambda _c=False, e=edit: self._pick_path(e, key))
        controls.addWidget(status)
        controls.addStretch(1)
        controls.addWidget(browse)
        right.addLayout(controls)

        row.addLayout(right, 0)

        _sync_path_status(status, stored, detected, key)
        self._path_edits[key] = edit

        return box, status

    def _pick_path(self, edit: QLineEdit, key: str) -> None:
        """弹出目录选择，选完回填输入框并同步状态。"""
        start = edit.text().strip() or edit.placeholderText()
        chosen = QFileDialog.getExistingDirectory(self, "选择数据目录", start)
        if not chosen:
            return
        edit.setText(chosen)
        self._emit_live({key: chosen})

    def _build_data(self, layout: QVBoxLayout) -> None:
        stats = self._stats
        ui = self._ui
        card, body = self._section_card("刷新频率")
        interval = int(ui.get("weather_interval", 30) or 30)
        self.weather_interval_segment = SegmentBar(
            ["15 分钟", "30 分钟", "1 小时"],
            {15: 0, 30: 1, 60: 2}.get(interval, 1),
        )
        self.weather_interval_segment.setFixedWidth(210)
        body.addWidget(
            self._row(
                "天气自动刷新",
                "球上角标与天气页共用这份数据；接口本身半小时才更新一次",
                self.weather_interval_segment,
            )
        )
        self.weather_interval_segment.changed.connect(
            lambda index: self._emit_live({"weather_interval": (15, 30, 60)[index]})
        )
        layout.addWidget(card)

        card, body = self._section_card("活动记录")
        self.weekly_switch = ToggleSwitch(bool(ui.get("weekly_enabled", True)))
        self.weekly_switch.toggled.connect(
            lambda checked: self._emit_live({"weekly_enabled": bool(checked)})
        )
        body.addWidget(
            self._row(
                "每周生成回顾",
                "自然周结束后，用本机记录整理一页周报，只在「使用记录」留一个小圆点；不弹窗、不上传、不造历史",
                self.weekly_switch,
            )
        )
        self.stats_label = QLabel(
            f"已记录 {int(stats.get('launches', 0))} 次启动 · "
            f"{int(stats.get('tools_used', 0))} 个工具 · "
            f"{_duration_text(float(stats.get('seconds', 0.0)))}"
        )
        self.stats_label.setStyleSheet(
            f"color:{Theme.palette().text_secondary}; font-size:11px;"
        )
        clear_button = QPushButton("清空活动记录")
        clear_button.setObjectName("smallDanger")
        clear_button.setCursor(Qt.PointingHandCursor)
        clear_button.clicked.connect(self._clear_activity)
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(10)
        row_layout.addWidget(self.stats_label, 1)
        row_layout.addWidget(clear_button)
        body.addWidget(row)
        layout.addWidget(card)

        card, body = self._section_card("运行日志")
        log_hint = QLabel(
            "崩溃与异常堆栈写入 crash.log；超过 512KB 会轮转一份 .1。"
            "启动闪退时先来这里看最后几行。"
        )
        log_hint.setWordWrap(True)
        log_hint.setStyleSheet(
            f"color:{Theme.palette().text_secondary}; font-size:11px;"
        )
        open_logs = QPushButton("打开日志目录")
        open_logs.setObjectName("small")
        open_logs.setCursor(Qt.PointingHandCursor)
        open_logs.clicked.connect(self._open_log_dir)
        log_row = QWidget()
        log_layout = QHBoxLayout(log_row)
        log_layout.setContentsMargins(0, 0, 0, 0)
        log_layout.setSpacing(10)
        log_layout.addWidget(log_hint, 1)
        log_layout.addWidget(open_logs, 0, Qt.AlignTop)
        body.addWidget(log_row)
        layout.addWidget(card)

        card, body = self._section_card("备份与迁移")
        p = Theme.palette()
        self.backup_status_label = QLabel(
            self._backup_status or "还没有备份。建议先做一份备份，再继续折腾。"
        )
        self.backup_status_label.setWordWrap(True)
        self.backup_status_label.setStyleSheet(
            f"color:{p.text_secondary}; font-size:11px;"
        )
        body.addWidget(self.backup_status_label)
        backup_note = QLabel(
            "备份是一个 .hlbackup 文件（清单、主题、使用记录、周报与本周留言、喝水、天气、Agent 活动），"
            "不含程序本体；导入前会自动保存当前数据，导入后工具箱会自动重新打开。"
        )
        backup_note.setWordWrap(True)
        backup_note.setStyleSheet(
            f"color:{p.text_tertiary}; font-size:11px;"
        )
        body.addWidget(backup_note)
        self.backup_clip_check = QCheckBox("同时备份剪贴板历史（敏感）")
        self.backup_clip_check.setChecked(self._backup_include_clipboard)
        self.backup_clip_check.toggled.connect(self._on_backup_clip_toggled)
        body.addWidget(self.backup_clip_check)
        backup_row = QWidget()
        backup_layout = QHBoxLayout(backup_row)
        backup_layout.setContentsMargins(0, 4, 0, 0)
        backup_layout.setSpacing(8)
        self.backup_button = QPushButton("立即备份")
        self.backup_button.setObjectName("small")
        self.backup_button.setCursor(Qt.PointingHandCursor)
        self.backup_button.clicked.connect(self._do_backup)
        self.backup_button.setEnabled(self._on_backup is not None)
        self.import_backup_button = QPushButton("导入备份…")
        self.import_backup_button.setObjectName("small")
        self.import_backup_button.setCursor(Qt.PointingHandCursor)
        self.import_backup_button.clicked.connect(self._do_import_backup)
        self.import_backup_button.setEnabled(self._on_import_backup is not None)
        open_backups_button = QPushButton("打开备份目录")
        open_backups_button.setObjectName("small")
        open_backups_button.setCursor(Qt.PointingHandCursor)
        open_backups_button.clicked.connect(self._open_backups)
        open_backups_button.setEnabled(self._on_open_backups is not None)
        backup_layout.addWidget(self.backup_button)
        backup_layout.addWidget(self.import_backup_button)
        backup_layout.addWidget(open_backups_button)
        backup_layout.addStretch(1)
        body.addWidget(backup_row)
        layout.addWidget(card)

        card, body = self._section_card("清单")
        name_label = QLabel("应用名称")
        name_label.setObjectName("fieldLabel")
        self.name_edit = QLineEdit(self._app_name)
        self.name_edit.setObjectName("field")
        subtitle_label = QLabel("副标题")
        subtitle_label.setObjectName("fieldLabel")
        self.subtitle_edit = QLineEdit(self._subtitle)
        self.subtitle_edit.setObjectName("field")
        body.addWidget(name_label)
        body.addWidget(self.name_edit)
        body.addSpacing(6)
        body.addWidget(subtitle_label)
        body.addWidget(self.subtitle_edit)

        reset = QPushButton("恢复默认清单")
        reset.setObjectName("smallDanger")
        reset.setCursor(Qt.PointingHandCursor)
        reset.clicked.connect(self._request_reset)
        reset_row = QWidget()
        reset_layout = QHBoxLayout(reset_row)
        reset_layout.setContentsMargins(0, 6, 0, 0)
        reset_layout.setSpacing(10)
        hint = QLabel("删除全部自定义分类与工具，恢复出厂内容")
        self.reset_hint_label = hint
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color:{Theme.palette().text_tertiary}; font-size:11px;")
        reset_layout.addWidget(hint, 1)
        reset_layout.addWidget(reset, 0, Qt.AlignTop)
        body.addWidget(reset_row)
        layout.addWidget(card)

    def _shell_block(self, ui: dict) -> QWidget:
        """外壳选择整块：标题 + 说明 + 一排手牌。"""
        p = Theme.palette()
        block = QWidget()
        layout = QVBoxLayout(block)
        layout.setContentsMargins(0, 2, 0, 0)
        layout.setSpacing(5)
        title = QLabel("小电脑外壳")
        title.setStyleSheet(f"color:{p.text}; font-size:12px; font-weight:600;")
        note = QLabel("屏窗四套一致，只换机身：监视器、麦金塔、红白电视、木纹电视")
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{p.text_tertiary}; font-size:11px;")
        self.shell_picker = _ShellPicker(ui.get("shell_style", art.DEFAULT_SHELL))
        self.shell_picker.changed.connect(
            lambda style: self._emit_live({"shell_style": style})
        )
        layout.addWidget(title)
        layout.addWidget(note)
        layout.addWidget(self.shell_picker)
        return block

    def _skin_block(self, ui: dict) -> QWidget:
        """造型选择整块：两个平台各存一套，先选平台再挑形状。

        原来只有一份 `robot_skin`，给 WorkBuddy 挑了猫耳，Harness 也跟着变。
        现在按平台分开：上面一行切平台，下面一排手牌只改当前这一家。
        """
        p = Theme.palette()
        self._skins = self._skins_from(ui)
        block = QWidget()
        layout = QVBoxLayout(block)
        layout.setContentsMargins(0, 2, 0, 0)
        layout.setSpacing(6)
        title = QLabel("机器人造型")
        title.setStyleSheet(f"color:{p.text}; font-size:12px; font-weight:600;")
        note = QLabel("选中的是平台首选造型；同平台不同会话还会按会话 id 稳定混用其它剪影与小配饰，重启不变，仍保留平台色系")
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{p.text_tertiary}; font-size:11px;")
        self.skin_platform = SegmentBar(["WorkBuddy", "Harness"], 0)
        self.skin_platform.setFixedHeight(28)
        self.skin_platform.setFixedWidth(196)
        self.skin_platform.changed.connect(self._on_skin_platform)
        self.skin_picker = _SkinPicker(self._skins["workbuddy"])
        self.skin_picker.changed.connect(self._on_skin_picked)

        # 平台切换放在标题右侧同一行：单独占一行会把「悬浮球大小」挤到折叠线以下
        head = QWidget()
        head_layout = QHBoxLayout(head)
        head_layout.setContentsMargins(0, 0, 0, 0)
        head_layout.setSpacing(12)
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(3)
        column.addWidget(title)
        column.addWidget(note)
        head_layout.addLayout(column, 1)
        head_layout.addWidget(self.skin_platform, 0, Qt.AlignTop)

        layout.addWidget(head)
        layout.addWidget(self.skin_picker)
        return block

    @staticmethod
    def _skins_from(ui: dict) -> dict:
        """读出两家造型：老配置只有一个 robot_skin，当作两家共同的起点。"""
        stored = ui.get("robot_skins")
        if isinstance(stored, dict) and stored:
            base = {str(key): art.robot_skin(value) for key, value in stored.items()}
        else:
            legacy = art.robot_skin(ui.get("robot_skin", DEFAULT_SKIN))
            base = {"workbuddy": legacy, "harness": legacy}
        fallback = base.get("default", DEFAULT_SKIN)
        return {
            "workbuddy": base.get("workbuddy", fallback),
            "harness": base.get("harness", fallback),
        }

    def _skin_key(self) -> str:
        return "workbuddy" if self.skin_platform.current() == 0 else "harness"

    def _on_skin_platform(self, index: int) -> None:
        """切平台不动设置值，只把手牌换成那一家的当前选择。"""
        key = "workbuddy" if index == 0 else "harness"
        self.skin_picker.set_provider(
            Provider.WORKBUDDY if key == "workbuddy" else Provider.HARNESS
        )
        self.skin_picker.set_current(self._skins[key])

    def _on_skin_picked(self, skin: str) -> None:
        key = self._skin_key()
        if self._skins.get(key) == skin:
            return
        self._skins[key] = skin
        self._emit_live({"robot_skins": dict(self._skins)})

    # ---------- 标签切换 ----------

    def _on_tab_changed(self, index: int) -> None:
        # 懒加载：页面在这一刻才真正创建，之后切换只是换 stack 页
        self._ensure_page(index)
        self.stack.setCurrentIndex(index)

    def _emit_live(self, values: dict) -> None:
        """把改动同步给主窗口做预览；面板还没接上信号时也不能炸。"""
        if values:
            self.liveChanged.emit(dict(values))

    # ---------- 小部件工厂 ----------

    def _section(self, title: str) -> QLabel:
        p = Theme.palette()
        label = QLabel(title)
        font = QFont()
        font.setPixelSize(Theme.px(11))
        font.setBold(True)
        label.setFont(font)
        label.setStyleSheet(f"color:{p.text_secondary}; letter-spacing:1px;")
        return label

    def _divider(self) -> QFrame:
        p = Theme.palette()
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background:{p.separator}; border:none;")
        return line

    def _section_card(self, title: str) -> Tuple[QWidget, QVBoxLayout]:
        """一个分区卡片：圆角容器 + 顶部标题，内容往返回的布局里加。

        把原来「裸标题 + 分隔线」混搭的统一成卡片，层级一眼看清；
        卡片之间靠外层 spacing 留呼吸感，组内行距收紧。
        """
        p = Theme.palette()
        card = QFrame()
        card.setObjectName("settingsCard")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setStyleSheet(
            f"QFrame#settingsCard {{ background:{p.surface}; "
            f"border:1px solid {p.border}; border-radius:12px; }}"
        )
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(9)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(0)
        title_label = QLabel(title)
        title_font = QFont()
        title_font.setPixelSize(Theme.px(12))
        title_font.setBold(True)
        title_label.setFont(title_font)
        title_label.setStyleSheet(f"color:{p.text};")
        header.addWidget(title_label)
        header.addStretch(1)
        layout.addLayout(header)

        return card, layout

    def _row(self, title: str, description: str, control: QWidget) -> _SettingRow:
        # 读屏用户靠控件自己的名字区分开关；这里统一从设置行标题补上。
        if not control.accessibleName():
            control.setAccessibleName(title)
        if description and not control.accessibleDescription():
            control.setAccessibleDescription(description)
        return _SettingRow(title, description, control)

    # ---------- 行为 ----------

    def _clear_activity(self) -> None:
        if self._on_clear_activity is not None:
            self._on_clear_activity()

    def _on_backup_clip_toggled(self, checked: bool) -> None:
        self._backup_include_clipboard = bool(checked)

    def set_backup_status(self, text: str, ok: bool = True) -> None:
        self._backup_status = str(text or "")
        label = getattr(self, "backup_status_label", None)
        if label is not None:
            p = Theme.palette()
            label.setText(self._backup_status or "还没有备份。")
            label.setStyleSheet(
                f"color:{p.text_secondary if ok else '#C0403F'}; font-size:11px;"
            )

    def _do_backup(self) -> None:
        if self._on_backup is None:
            return
        try:
            outcome = self._on_backup(bool(self._backup_include_clipboard))
        except Exception as exc:  # 界面回调失败不该让设置面板崩掉
            outcome = (False, f"备份失败：{exc}")
        ok, message = True, ""
        if isinstance(outcome, tuple) and outcome:
            ok = bool(outcome[0])
            if len(outcome) > 1:
                message = str(outcome[1] or "")
        elif isinstance(outcome, str):
            message = outcome
        if message:
            self.set_backup_status(message, ok)

    def _do_import_backup(self) -> None:
        if self._on_import_backup is None:
            return
        try:
            outcome = self._on_import_backup()
        except Exception as exc:
            outcome = (False, f"导入失败：{exc}", False)
        ok, message, restart = True, "", False
        if isinstance(outcome, tuple):
            if outcome:
                ok = bool(outcome[0])
            if len(outcome) > 1:
                message = str(outcome[1] or "")
            if len(outcome) > 2:
                restart = bool(outcome[2])
        elif isinstance(outcome, str):
            message = outcome
        if message:
            self.set_backup_status(message, ok)
        if ok and restart:
            self.import_restart_requested = True
            self.import_restart_message = message
            self.reject()

    def _open_backups(self) -> None:
        if self._on_open_backups is not None:
            self._on_open_backups()

    def _open_log_dir(self) -> None:
        """把崩溃日志所在的目录交给资源管理器；打不开也不弹错误。"""
        try:
            path = crash_log_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))
        except Exception:
            pass

    def _on_clip_images_toggled(self, checked: bool) -> None:
        self._emit_live({"clip_images": bool(checked)})
        self._sync_clip_image_children(bool(checked))

    def _sync_clip_image_children(self, enabled: bool) -> None:
        """图片剪贴板关着时，体积上限那一行一起压暗，避免"能点但没生效"的错觉。"""
        row = getattr(self, "clip_image_limit_row", None)
        segment = getattr(self, "clip_image_segment", None)
        if segment is not None:
            segment.setEnabled(bool(enabled))
        if row is not None:
            color = Theme.palette().text if enabled else Theme.palette().text_tertiary
            row.title_label.setStyleSheet(
                f"color:{color}; font-size:{Theme.px(12)}px; font-weight:600;"
            )

    def _sync_sound_children(self, enabled: bool) -> None:
        """总开关关了就把下面几项一起按灭。

        让它们保持亮着能点、点了又没声音，是最糟的一种交互：
        用户会以为功能坏了，而不是以为自己关掉了它。
        """
        for widget in (
            self.chime_switch,
            self.nudge_switch,
            self.tap_switch,
            self.night_switch,
            self.sound_volume_segment,
        ):
            widget.setEnabled(bool(enabled))
        # 标题也跟着淡下去：只压暗开关、标题仍然乌黑，看着还是"能用"
        color = Theme.palette().text if enabled else Theme.palette().text_tertiary
        for row in getattr(self, "_sound_rows", []):
            row.title_label.setStyleSheet(
                f"color:{color}; font-size:{Theme.px(12)}px; font-weight:600;"
            )

    def _preview_sound(self, event: str) -> None:
        """试听：交给主窗口按「面板里刚选的音量」放一遍。

        音量改动已经通过 _emit_live 进了预览覆盖层，所以试听听到的就是
        按保存之后的效果——不用先存再听。
        """
        if self._on_preview_sound is not None:
            self._on_preview_sound(event)

    def _on_autostart_toggled(self, checked: bool) -> None:
        """自启开关：立刻写注册表，再按真实结果回填开关与状态文案。

        这一项不走 result()/保存——自启是系统状态的副作用，不是偏好设置。
        写失败（被安全软件拦、注册表权限异常）时开关必须弹回去，
        否则用户会以为下次开机会启动，实际不会。
        """
        if self._on_autostart_change is None or self._autostart_busy:
            return
        outcome = self._on_autostart_change(bool(checked))
        ok, summary, actual = True, "", bool(checked)
        if isinstance(outcome, dict):
            ok = bool(outcome.get("ok", True))
            summary = str(outcome.get("summary") or "")
            actual = bool(outcome.get("enabled", checked))
        elif isinstance(outcome, tuple) and len(outcome) == 3:
            ok, summary, actual = bool(outcome[0]), str(outcome[1]), bool(outcome[2])
        if summary:
            self.autostart_status.setText(summary)
        # 记进 _autostart：换主题会整页重建，新页面要从这里读回真实状态
        self._autostart["enabled"] = actual
        if summary:
            self._autostart["summary"] = summary
        if not ok or actual != bool(checked):
            self._autostart_busy = True
            self.autostart_switch.setChecked(actual)
            self._autostart_busy = False

    def _request_reset(self) -> None:
        self.reset_requested = True
        self.reject()

    def _result_from_ui(self) -> dict:
        """未构建页面的返回值：沿用打开时读到的 ui，按控件的规则归一化。

        只是把未触碰过的页面值原样带回去；只要用户点开过某页，result() 就会用
        该页控件的当前值覆盖这里的值，所以不会发生"没打开就不保存"。
        """
        ui = self._ui
        skins = self._skins_from(ui)
        idle_fps = int(ui.get("idle_fps", 8))
        if idle_fps not in (8, 12, 24):
            idle_fps = 8
        ball_scale = round(
            int(round(float(ui.get("ball_scale", DEFAULT_SCALE)) * 100)) / 100.0, 2
        )
        current_kb = clamp_image_max_kb(ui.get("clip_image_max_kb", DEFAULT_IMAGE_MAX_KB))
        choice_kb = current_kb if current_kb in IMAGE_MAX_CHOICES_KB else DEFAULT_IMAGE_MAX_KB
        interval = int(ui.get("weather_interval", 30) or 30)
        if interval not in (15, 30, 60):
            interval = 30
        animation = str(ui.get("sprite_animation", "normal"))
        if animation not in ("calm", "normal", "lively"):
            animation = "normal"
        return {
            "name": str(self._app_name).strip() or "黄拉丁工具箱",
            "subtitle": str(self._subtitle).strip() or "TOOLS & RESEARCH",
            "weather_interval": interval,
            "watch_agents": bool(ui.get("watch_agents", True)),
            "ball_always_on_top": bool(ui.get("ball_always_on_top", True)),
            "ball_idle_dim": bool(ui.get("ball_idle_dim", False)),
            "ball_click_action": "weather" if ui.get("ball_click_action") == "weather" else "toolbox",
            "ball_screen": "primary" if ui.get("ball_screen") == "primary" else "last",
            "ball_style": "crt" if ui.get("ball_style", "crt") == "crt" else "orb",
            "mini_mode": "sprite" if ui.get("mini_mode") == "sprite" else "agent",
            "daily_goal": int(daily_goal_value(ui.get("daily_goal", DEFAULT_DAILY_GOAL))),
            "sprite_name": str(ui.get("sprite_name", "小精灵")).strip() or "小精灵",
            "sprite_quiet": bool(ui.get("sprite_quiet", False)),
            "sprite_animation": animation,
            "shell_style": art.shell_style(ui.get("shell_style", art.DEFAULT_SHELL)),
            "robot_skins": dict(skins),
            "robot_skin": skins["workbuddy"],
            "ball_scale": ball_scale,
            "snap_to_edge": bool(ui.get("snap_to_edge", True)),
            "danmaku": bool(ui.get("danmaku", True)),
            "idle_fps": idle_fps,
            "battery_saver": bool(ui.get("battery_saver", True)),
            "agent_sound": bool(ui.get("agent_sound", True)),
            "sound_done": bool(ui.get("sound_done", True)),
            "sound_nudge": bool(ui.get("sound_nudge", True)),
            "sound_tap": bool(ui.get("sound_tap", False)),
            "sound_night": bool(ui.get("sound_night", True)),
            "sound_volume": "soft" if ui.get("sound_volume", "normal") == "soft" else "normal",
            "workbuddy_dir": str(ui.get("workbuddy_dir") or "").strip(),
            "harness_dir": str(ui.get("harness_dir") or "").strip(),
            "clip_enabled": bool(ui.get("clip_enabled", True)),
            "clip_hotkey": str(ui.get("clip_hotkey", "alt+`")).strip() or "alt+`",
            "clip_max_items": max(10, min(300, int(ui.get("clip_max_items", 100)))),
            "clip_exclude_apps": str(ui.get("clip_exclude_apps", DEFAULT_EXCLUDE_TEXT)).strip(),
            "clip_clear_on_exit": bool(ui.get("clip_clear_on_exit", False)),
            "clip_images": bool(ui.get("clip_images", False)),
            "clip_image_max_kb": int(choice_kb),
            "otp_enabled": bool(ui.get("otp_enabled", True)),
            "otp_hotkey": str(ui.get("otp_hotkey", "ctrl+alt+c")).strip() or "ctrl+alt+c",
            "weekly_enabled": bool(ui.get("weekly_enabled", True)),
        }

    def result(self) -> dict:
        """返回全部 52 个设置值。

        只读取已经构建的页面控件；没有打开过的页面用打开时的 ui 值补齐，
        因此取消/保存时不会丢掉从未展示过的设置，也不会为了读取它们去构建重型页面。
        """
        values = self._result_from_ui()
        if 0 in self._built_pages:
            theme = self.theme_picker.current()
            values.update(
                {
                    "light_theme": theme["light_theme"],
                    "dark_theme": theme["dark_theme"],
                    "theme_mode": theme["theme_mode"],
                    "dark": theme["dark"],
                    "water_enabled": self.water_switch.isChecked(),
                    "font_size": ("compact", "normal", "large")[self.font_segment.current()],
                    "tool_view": "list" if self.tool_view_segment.current() == 1 else "grid",
                    "card_size": ("small", "medium", "large")[self.card_size_segment.current()],
                    "logo": "retro" if self.logo_segment.current() == 1 else "default",
                    "show_tips": self.tips_switch.isChecked(),
                    "hide_after_launch": self.hide_switch.isChecked(),
                    "close_to_tray": self.tray_switch.isChecked(),
                    "floating_ball": self.ball_switch.isChecked(),
                    "start_view": ("window", "ball", "tray")[self.start_view_segment.current()],
                    "start_delay": int(self.start_delay_slider.value()),
                }
            )
        if 1 in self._built_pages:
            values.update(
                {
                    "watch_agents": self.watch_switch.isChecked(),
                    "ball_always_on_top": self.on_top_switch.isChecked(),
                    "ball_idle_dim": self.idle_dim_switch.isChecked(),
                    "ball_click_action": "weather" if self.ball_click_segment.current() == 1 else "toolbox",
                    "ball_screen": "primary" if self.ball_screen_segment.current() == 1 else "last",
                    "ball_style": "crt" if self.ball_style_segment.current() == 0 else "orb",
                    "mini_mode": "sprite" if self.mini_mode_segment.current() == 1 else "agent",
                    "daily_goal": DAILY_GOAL_OPTIONS[self.daily_goal_segment.current()],
                    "sprite_name": self.sprite_name_edit.text().strip() or "小精灵",
                    "sprite_quiet": self.sprite_quiet_switch.isChecked(),
                    "sprite_animation": ("calm", "normal", "lively")[
                        self.sprite_animation_segment.current()
                    ],
                    "shell_style": self.shell_picker.current(),
                    "robot_skins": dict(self._skins),
                    "robot_skin": self._skins["workbuddy"],
                    "ball_scale": round(self.ball_scale_slider.value() / 100.0, 2),
                    "snap_to_edge": self.snap_switch.isChecked(),
                    "danmaku": self.danmaku_switch.isChecked(),
                    "idle_fps": (8, 12, 24)[self.idle_fps_segment.current()],
                    "battery_saver": self.battery_saver_switch.isChecked(),
                    "agent_sound": self.sound_switch.isChecked(),
                    "sound_done": self.chime_switch.isChecked(),
                    "sound_nudge": self.nudge_switch.isChecked(),
                    "sound_tap": self.tap_switch.isChecked(),
                    "sound_night": self.night_switch.isChecked(),
                    "sound_volume": "soft" if self.sound_volume_segment.current() == 0 else "normal",
                    "workbuddy_dir": (
                        self._path_edits.get("workbuddy_dir").text().strip()
                        if self._path_edits.get("workbuddy_dir")
                        else ""
                    ),
                    "harness_dir": (
                        self._path_edits.get("harness_dir").text().strip()
                        if self._path_edits.get("harness_dir")
                        else ""
                    ),
                }
            )
        if 2 in self._built_pages:
            values.update(
                {
                    "clip_enabled": self.clip_switch.isChecked(),
                    "clip_hotkey": self.clip_hotkey_edit.text().strip() or "alt+`",
                    "clip_max_items": int(self.clip_max_slider.value()),
                    "clip_exclude_apps": self.clip_exclude_edit.text().strip(),
                    "clip_clear_on_exit": self.clip_clear_switch.isChecked(),
                    "clip_images": self.clip_images_switch.isChecked(),
                    "clip_image_max_kb": int(IMAGE_MAX_CHOICES_KB[self.clip_image_segment.current()]),
                    "otp_enabled": self.otp_switch.isChecked(),
                    "otp_hotkey": self.otp_hotkey_edit.text().strip() or "ctrl+alt+c",
                }
            )
        if 3 in self._built_pages:
            values.update(
                {
                    "name": self.name_edit.text().strip() or "黄拉丁工具箱",
                    "subtitle": self.subtitle_edit.text().strip() or "TOOLS & RESEARCH",
                    "weather_interval": (15, 30, 60)[self.weather_interval_segment.current()],
                    "weekly_enabled": self.weekly_switch.isChecked(),
                }
            )
        return values


class BackupImportDialog(_DialogBase):
    """导入前确认：展示备份内容，选择合并/覆盖，以及是否恢复剪贴板历史。"""

    def __init__(self, info, parent: Optional[QWidget] = None):
        super().__init__(
            "导入备份",
            "先确认备份里有什么，再选择合并或覆盖；导入前会自动保存当前数据。",
            parent,
            width=520,
        )
        self.info = info
        self.mode = "merge"
        self.restore_clipboard = False
        p = Theme.palette()

        def row(title: str, value: str) -> None:
            label = QLabel(f"<b>{title}</b>　{value}")
            label.setWordWrap(True)
            label.setTextFormat(Qt.RichText)
            label.setStyleSheet(f"color:{p.text_secondary}; font-size:12px;")
            self.root.addWidget(label)

        app_name = str(getattr(info, "app_name", "") or "未知应用")
        version = str(getattr(info, "app_version", "") or "未知")
        created = str(getattr(info, "created_at", "") or "未知时间")
        if created:
            created = created.replace("T", " ")[:19]
        row("来源", f"{app_name} · 程序版本 {version} · 导出时间 {created}")
        files = list(getattr(info, "files", []) or [])
        row(
            "内容",
            f"{int(getattr(info, 'categories', 0))} 个分类 · "
            f"{int(getattr(info, 'tools', 0))} 个工具 · "
            f"{int(getattr(info, 'launches', 0))} 次启动 · "
            f"{int(getattr(info, 'drinks', 0))} 条喝水记录",
        )
        row("包含文件", "、".join(files) if files else "（无）")
        kb = max(0.1, float(getattr(info, "total_bytes", 0) or 0) / 1024.0)
        row("数据大小", f"{kb:.1f} KB")

        includes_clipboard = bool(getattr(info, "includes_clipboard", False))
        self.clip_check = None
        if includes_clipboard:
            self.clip_check = QCheckBox(
                f"同时恢复剪贴板历史（{int(getattr(info, 'clipboard_items', 0))} 条，可能含敏感内容）"
            )
            self.root.addWidget(self.clip_check)
        else:
            note = QLabel("这个备份不包含剪贴板历史。")
            note.setStyleSheet(f"color:{p.text_tertiary}; font-size:11.5px;")
            self.root.addWidget(note)

        warning = QLabel(
            "合并导入：保留本机已有内容，只补充备份里的新条目。\n"
            "覆盖导入：用备份中的数据替换同名本机文件（导入前会自动备份当前数据）。\n"
            "安全提示：工具清单可能带有程序路径和启动参数。导入后，新加入的可执行工具会标为「待确认」，"
            "第一次双击时先让你核验程序和参数。\n"
            "导入完成后，工具箱会自动重新打开以加载新数据。"
        )
        warning.setWordWrap(True)
        warning.setStyleSheet(f"color:{p.text_secondary}; font-size:11.5px;")
        self.root.addWidget(warning)
        # 让多余高度落在底部，而不是把每行说明文字拉开
        self.root.addStretch(1)

        self.footer.addStretch()
        cancel = QPushButton("取消")
        cancel.setObjectName("secondary")
        cancel.clicked.connect(self.reject)
        overwrite = QPushButton("覆盖导入")
        overwrite.setObjectName("secondary")
        overwrite.clicked.connect(lambda _c=False: self._choose("overwrite"))
        merge = QPushButton("合并导入")
        merge.setObjectName("primary")
        merge.setDefault(True)
        merge.clicked.connect(lambda _c=False: self._choose("merge"))
        self.footer.addWidget(cancel)
        self.footer.addWidget(overwrite)
        self.footer.addWidget(merge)

    def _choose(self, mode: str) -> None:
        self.mode = "overwrite" if mode == "overwrite" else "merge"
        self.restore_clipboard = bool(self.clip_check is not None and self.clip_check.isChecked())
        self.accept()


class AboutDialog(_DialogBase):
    """关于面板：名称、简介、制作人、使用说明与版本。

    继承 `_DialogBase`：无边框外壳 + 自绘标题栏 + 可点击的 × 关闭按钮。
    原来的版本直接继承 QDialog、用系统原生标题栏——主窗口是无边框的，
    Windows 会把子对话框原生标题栏的 × 画成灰色不可点状态，正是「X 按不动」的根因。
    """

    update_started = Signal()
    restart_requested = Signal(str)
    download_changed = Signal(object)

    def __init__(
        self,
        app_name: str,
        subtitle: str,
        category_count: int,
        tool_count: int,
        parent=None,
        update_service: Optional[UpdateService] = None,
        initial_update=None,
    ):
        super().__init__(f"关于 {app_name}", f"本地运行 · 数据全程留在本机", parent, width=560)
        p = Theme.palette()
        self._update_service = update_service or UpdateService(self)
        self._update_service.checked.connect(self._on_update_service_checked)
        self._update_connected = True
        self._manual_update_check = False
        self._update_info = None
        self._update_download_url = ""
        self._update_installer_url = ""
        self._download_name = ""
        self._downloaded_path = ""
        self._update_manager = QNetworkAccessManager(self)
        self._download_reply = None
        self._download_file = None
        self._download_path = None
        self._download_failed = False
        self._download_timer = QTimer(self)
        self._download_timer.setSingleShot(True)
        self._download_timer.setInterval(120000)
        self._download_timer.timeout.connect(self._on_download_timeout)
        self._update_requested = False
        self._update_result_serial = 0
        self._installer_digest = ""
        self._installer_verified = False
        self._installer_receipt = ""
        self._installer_task = None
        self._verified_meta = {}
        self._download_update_id = ""
        self._download_result = None
        self._download_cancel = None
        self._download_thread = None
        self._download_loop = None
        self.update_status = QLabel("")
        self.update_button = QPushButton("检查更新")

        # ---- 头部：品牌展示区（渐变底 + 徽标 + 标题 + 版本）----
        hero = QFrame()
        hero.setObjectName("aboutHero")
        hero.setAttribute(Qt.WA_StyledBackground, True)
        hero.setStyleSheet(
            f"QFrame#aboutHero {{"
            f"background:qlineargradient(x1:0,y1:0,x2:1,y2:1,"
            f"stop:0 {p.surface},stop:1 {p.surface_alt});"
            f"border:1px solid {p.border};border-radius:14px;}}"
        )
        hero_lay = QHBoxLayout(hero)
        hero_lay.setContentsMargins(18, 16, 18, 16)
        hero_lay.setSpacing(16)

        logo = QLabel()
        logo.setFixedSize(66, 66)
        logo.setPixmap(app_icon(66))
        logo.setAlignment(Qt.AlignCenter)
        hero_lay.addWidget(logo, 0, Qt.AlignVCenter)

        brand = QVBoxLayout()
        brand.setSpacing(5)
        eyebrow = QLabel(subtitle)
        eyebrow.setStyleSheet(
            f"color:{p.text_tertiary}; font-size:{Theme.px(9)}px; "
            "font-weight:700; letter-spacing:2px;"
        )
        brand.addWidget(eyebrow)

        name_label = QLabel(app_name)
        name_font = QFont()
        name_font.setPixelSize(Theme.px(22))
        name_font.setBold(True)
        name_label.setFont(name_font)
        name_label.setStyleSheet(f"color:{p.text};")
        brand.addWidget(name_label)

        badge_row = QHBoxLayout()
        badge_row.setSpacing(8)
        version_chip = QLabel(f"v{APP_VERSION}")
        version_chip.setStyleSheet(
            f"color:{p.accent}; background:transparent; border:1px solid {p.accent}; "
            f"border-radius:8px; padding:1px 8px; "
            f"font-size:{Theme.px(10)}px; font-weight:700;"
        )
        badge_row.addWidget(version_chip)
        tagline = QLabel("本地工作台 · 启动器 / 仪表盘 / 智能体监视 / 粘贴管理")
        tagline.setStyleSheet(
            f"color:{p.text_secondary}; font-size:{Theme.px(10)}px;"
        )
        badge_row.addWidget(tagline)
        badge_row.addStretch()
        brand.addLayout(badge_row)
        hero_lay.addLayout(brand, 1)
        self.root.addWidget(hero)
        self.root.addSpacing(16)

        # ---- 简介：左侧强调线的引语块 ----
        intro = QLabel(
            "把常用软件、硬件状态、天气与喝水提醒、桌面小电脑和粘贴历史"
            "收进一块本地工作台，随手可用。"
            "<span style='color:%s'>所有数据只留在本机。</span>" % p.accent
        )
        intro.setTextFormat(Qt.RichText)
        intro.setWordWrap(True)
        intro.setStyleSheet(
            f"color:{p.text_secondary}; font-size:{Theme.px(12)}px; "
            f"line-height:180%; border-left:2px solid {p.accent}; "
            "padding-left:12px;"
        )
        self.root.addWidget(intro)
        self.root.addSpacing(18)

        # ---- 01 信息：2×2 图标卡 ----
        self.root.addWidget(self._section_header("01", "关于", p))
        self.root.addSpacing(10)
        info_grid = QWidget()
        grid = QGridLayout(info_grid)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(9)
        for i, (glyph, label, value) in enumerate(
            (
                ("heart", "制作人", "tony·黄"),
                ("code", "技术栈", "Python 3 · PySide6 · psutil · zstandard"),
                ("grid", "内容", f"{category_count} 个分类 · {tool_count} 个工具"),
                ("folder", "数据位置", "本机数据目录（清单 · 状态 · 记录 · 剪贴板）"),
            )
        ):
            grid.addWidget(self._info_tile(glyph, label, value, p), i // 2, i % 2)
        self.root.addWidget(info_grid)
        self.root.addSpacing(18)

        # ---- 02 功能：2 列图标网格 ----
        self.root.addWidget(self._section_header("02", "功能一览", p))
        self.root.addSpacing(10)
        feature_grid = QWidget()
        grid = QGridLayout(feature_grid)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(9)
        for i, (glyph, name, desc) in enumerate(
            (
                ("launch", "启动器", "分类网格、拼音搜索、悬停预览；双击启动，拖入文件绑定"),
                ("clock", "使用记录", "最常用与最近使用，启动次数与活跃时长"),
                ("chip", "硬件检测", "四页仪表与 70 秒曲线，系统信息、温度监控与报告导出"),
                ("sun", "天气", "当前天气、未来 7 天与逐小时温度，悬浮球角标同步"),
                ("drop", "喝水管理", "定时轻提醒，间隔 / 饮量 / 目标可调，水钟记录今日进度"),
                ("monitor", "桌面小电脑", "监视 WorkBuddy / DeepSeek Harness 会话，小电脑与圆片两种外观"),
                ("layers", "粘贴管理器", "富文本历史、来源排除、单条置顶、快捷键唤出"),
                ("palette", "自定义与主题", "隐藏入口增删分类与工具；四套主题与界面字号"),
            )
        ):
            grid.addWidget(self._feature_tile(glyph, name, desc, p), i // 2, i % 2)
        self.root.addWidget(feature_grid)
        self.root.addSpacing(18)

        # ---- 03 快捷键：拟物键帽 ----
        self.root.addWidget(self._section_header("03", "快捷键", p))
        self.root.addSpacing(10)
        for caps, desc in (
            (("Ctrl", "F"), "聚焦搜索，支持拼音首字母"),
            (("↑", "↓", "Enter"), "选择并启动工具"),
            (("Ctrl", "Alt", "Space"), "全局呼出或隐藏窗口"),
            (("Alt", "`"), "唤出粘贴管理器（可在设置里改）"),
            (("Ctrl", "Shift", "E"), "进入隐藏的自定义模式"),
            (("Esc",), "关闭浮层或清空搜索"),
        ):
            self.root.addWidget(self._key_line(caps, desc, p))
            self.root.addSpacing(4)
        self.root.addSpacing(16)

        # ---- 小提示 ----
        for tip in (
            "双击卡片启动软件；单击只选中，不会误触",
            "右键卡片可重新定位失效路径、在文件夹中显示",
            "把 exe、快捷方式、批处理或文件夹拖进窗口，可快速添加工具",
            "悬浮球可拖动并吸附窗口边缘，右键切换小电脑 / 圆片、外壳与尺寸",
            "粘贴历史里点每条的图钉置顶；置顶项不会过期，也不会被后来的内容挤掉",
        ):
            self.root.addWidget(self._tip_line(tip, p))
            self.root.addSpacing(3)

        # ---- 底部：检查更新 + 关闭（标题栏的 × 同样可用）----
        self.footer.addStretch()
        self.update_status.setStyleSheet(
            f"color:{p.text_tertiary}; font-size:{Theme.px(10)}px;"
        )
        self.update_status.setMaximumWidth(210)
        self.update_status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.update_status.setAccessibleName("更新检查状态")
        self.footer.addWidget(self.update_status)
        self.update_button.setObjectName("small")
        self.update_button.setAccessibleName("检查更新")
        self.update_button.setToolTip("只在点击时访问更新清单，不上报使用数据")
        self.update_button.setFixedHeight(32)
        self.update_button.clicked.connect(self._on_update_clicked)
        self.footer.addWidget(self.update_button)
        close_button = QPushButton("关闭")
        close_button.setObjectName("primary")
        close_button.setAccessibleName("关闭关于窗口")
        close_button.setFixedHeight(32)
        close_button.clicked.connect(self.reject)
        self.footer.addWidget(close_button)

        # 更新卡片：在版本变更时展开，保留原有「关于」信息，不让下载状态只剩一行提示。
        self.update_card = QFrame()
        self.update_card.setObjectName("updateCard")
        self.update_card.setAttribute(Qt.WA_StyledBackground, True)
        self.update_card.setStyleSheet(
            f"QFrame#updateCard {{ background:{p.surface_alt}; border:1px solid {p.border}; border-radius:10px; }}"
        )
        update_layout = QVBoxLayout(self.update_card)
        update_layout.setContentsMargins(14, 11, 14, 11)
        update_layout.setSpacing(7)
        self.update_title = QLabel("版本更新")
        self.update_title.setStyleSheet(f"font-size:{Theme.px(13)}px;font-weight:700;color:{p.text};")
        update_layout.addWidget(self.update_title)
        self.update_meta = QLabel("")
        self.update_meta.setWordWrap(True)
        self.update_meta.setStyleSheet(f"font-size:{Theme.px(10)}px;color:{p.text_secondary};")
        update_layout.addWidget(self.update_meta)
        self.update_notes = QTextBrowser()
        self.update_notes.setMaximumHeight(112)
        self.update_notes.setOpenLinks(False)
        self.update_notes.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.update_notes.setAccessibleName("版本更新说明")
        self.update_notes.setStyleSheet(f"QTextBrowser {{ border:0; background:transparent; color:{p.text_secondary}; }}")
        update_layout.addWidget(self.update_notes)
        self.update_progress = QProgressBar()
        self.update_progress.setRange(0, 100)
        self.update_progress.setFormat("%v%")
        self.update_progress.setFixedHeight(8)
        self.update_progress.setTextVisible(False)
        self.update_progress.hide()
        update_layout.addWidget(self.update_progress)
        self.update_recheck = QPushButton("重新检查")
        self.update_recheck.setObjectName("small")
        self.update_recheck.setToolTip("重新核实版本与下载链接；不会删除已下载的完整文件")
        self.update_recheck.clicked.connect(self._check_update)
        update_layout.addWidget(self.update_recheck, 0, Qt.AlignLeft)
        self.update_card.hide()
        self.root.addWidget(self.update_card)
        self.root.addSpacing(8)

        cached = initial_update if initial_update is not None else self._update_service.info
        if cached is not None:
            self._apply_update_info(cached)

    # ---------- 更新检查（异步、手动触发） ----------

    def _set_update_status(self, text: str, *, accent: bool = False, tip: str = "") -> None:
        p = Theme.palette()
        self.update_status.setText(text)
        self.update_status.setStyleSheet(
            f"color:{p.accent if accent else p.text_tertiary}; "
            f"font-size:{Theme.px(10)}px;"
        )
        self.update_status.setToolTip(tip)
        self.update_status.setAccessibleDescription(tip or text)

    def _on_update_clicked(self) -> None:
        if self._download_thread is not None:
            return
        if self._installer_verified and Path(self._downloaded_path).is_file():
            self.restart_requested.emit(self._installer_task or self._downloaded_path)
            return
        if self._update_info is not None and self._update_info.status == "available":
            if self._download_thread is None and self.update_button.text() == "暂停下载":
                self._pause_update_download()
                return
            if self._update_installer_url and self._update_info.can_download_installer():
                self._start_update_download()
                return
            if self._update_download_url:
                QDesktopServices.openUrl(QUrl(self._update_download_url))
                return
            return
        self._check_update(recheck=True)

    def _check_update(self, *, recheck: bool = False) -> None:
        """刷新版本和清单；清掉临时已校验路径，不对旧版本发动新下载。"""
        if self._download_thread is not None:
            return
        self._update_result_serial += 1
        self._installer_verified = False
        self._installer_digest = ""
        self._installer_receipt = ""
        self._installer_task = None
        self._downloaded_path = ""
        self._download_result = None
        self._download_update_id = ""
        self._verified_meta = {}
        self._update_installer_url = ""
        self._update_download_url = ""
        self.update_progress.hide()
        self.update_button.setText("检查更新")
        self._set_update_status("检查中…")
        if self._update_service.busy:
            self._update_requested = True
            self.update_button.setEnabled(False)
            return
        self._update_requested = False
        self._manual_update_check = recheck
        self.update_button.setEnabled(False)
        self._update_service.check()

    def _on_update_service_checked(self, info) -> None:
        if self._update_requested or self._manual_update_check:
            self._update_requested = False
            self._manual_update_check = False
            self._apply_update_info(info)
            return
        # 启动时的静默检查只更新红点，不打断已经打开的面板。
        if info.status == "available":
            self._update_info = info
            self._manual_update_check = False
            self._set_update_status(f"发现 v{info.latest}", accent=True, tip=info.message)

    def _update_id(self, meta: dict) -> str:
        return f"{meta.get('latest','')}:{self._update_result_serial}:{uuid.uuid4().hex[:10]}"

    def _change_installer_plan(self) -> None:
        if self._download_thread is not None or self._download_loop is not None:
            return
        meta = update_expected(vars(self._update_info))
        if self._verified_meta == meta:
            return
        self._verified_meta = meta
        self._installer_verified = False
        self._installer_task = None
        self._installer_digest = ""
        self._installer_receipt = ""
        self.download_changed.emit(None)
        self._update_cache_hint()

    def _update_cache_hint(self) -> None:
        """已有完整且本次会话确认过的文件请「打开安装程序」，否则先下载。"""
        path = Path(self._downloaded_path) if self._downloaded_path else None
        if self._installer_verified and path is not None and path.is_file():
            self.update_button.setText("退出并打开安装程序")
            self._set_update_status(f"已校验 v{self._update_info.latest}；退出后打开安装", accent=True)
        else:
            self.update_button.setText("下载更新")
            self._set_update_status(f"发现 v{self._update_info.latest} · 由你决定何时下载", accent=True, tip=self._update_info.message)

    def _apply_update_info(self, info, auto_download: bool = False) -> None:
        # auto_download 保留兼容签名，但新流程从不自动下载或安装。
        self._abort_download()
        self._update_info = info
        self._update_result_serial += 1
        self._verified_meta = {}
        self.update_button.setEnabled(True)
        self.update_recheck.setEnabled(True)
        self.update_recheck.setText("重新检查")
        self.update_card.hide()
        self.update_progress.hide()
        self._update_installer_url = ""
        self._update_download_url = info.url
        self.update_button.setProperty("updateRole", "check")
        if info.status == "available":
            download_url = info.download_url or ""
            if info.can_download_installer():
                try:
                    meta = update_expected(vars(info))
                    check_expected(meta, info.current)
                    safe_download_name(meta["download_name"], f"HuangLatinToolbox-Setup-{info.latest}.exe")
                except (UpdateFileError, ValueError) as exc:
                    # 旧/无效清单不派发请求，仍可回到官方发布页手动操作。
                    self._update_download_url = info.url or ""
                    self.update_button.setText("打开发布页")
                    self._set_update_status("此更新包无法自动校验，请前往发布页", tip=str(exc))
                    return
                self._update_installer_url = download_url
                self._download_name = meta["download_name"]
                self.update_card.show()
                self.update_title.setText(f"可用更新 · v{info.latest}")
                self.update_meta.setText(f"当前 v{info.current}   →   v{meta['latest']}     "
                                         + (f"{meta['download_size'] / (1024 * 1024):.1f} MB" if meta["download_size"] else "下载时计算大小")
                                         + ("     · 预发布" if info.channel == "pre-release" else ""))
                from html import escape
                notes_lines = "</p><p>".join(escape(line) for line in info.notes.splitlines()) if info.notes else "这个版本没有附带更新说明。"
                self.update_notes.setHtml(f"<p>{notes_lines}</p>")
                self.update_recheck.setText("重新检查更新")
                self.update_button.setToolTip("下载到工具箱的更新目录；校验通过后由你确认退出并打开安装程序")
                self.update_button.setEnabled(True)
                self._change_installer_plan()
            else:
                self.update_card.hide()
                self.update_button.setText("打开发布页")
                self.update_button.setToolTip("打开更新清单提供的 HTTPS 发布页")
                self._set_update_status(f"发现 v{info.latest}", accent=True, tip=info.message)
        elif info.status == "latest":
            self.update_button.setText("检查更新")
            self.update_button.setToolTip("只在点击时访问更新清单，不上报使用数据")
            self._set_update_status("已是最新版本", tip=info.message)
        elif info.status == "no-source":
            self.update_button.setText("检查更新")
            self._set_update_status("未配置更新源", tip="设置环境变量 HUANGLATIN_UPDATE_URL 后重试")
        else:
            self._finish_update_error(info.message or "检查失败")

    def _start_update_download(self) -> None:
        if self._download_thread is not None or self._update_info is None:
            return
        url = self._update_installer_url
        if not url:
            return
        try:
            meta = update_expected(vars(self._update_info))
            check_expected(meta)
            dest_dir = self._update_download_dir()
            engine = InstallerDownload(dest_dir / self._update_id(meta), meta)
        except (UpdateFileError, OSError, ValueError) as exc:
            self._finish_update_error(f"无法开始下载：{exc}")
            return
        self._installer_verified = False
        self._installer_task = None
        self._downloaded_path = ""
        self.update_started.emit()
        self._drive_update_download(engine, "download", meta)
        self._set_update_status("准备下载并核对发布校验文件…")
        self.update_recheck.setEnabled(False)
        self.update_button.setEnabled(True)
        self.update_button.setText("暂停下载")

    def _update_download_dir(self) -> Path:
        return Path(tempfile.gettempdir()) / "HuangLatinToolbox" / "updates"

    def _drive_update_download(self, engine: InstallerDownload, kind: str, meta: dict) -> None:
        """专用事件循环等待后台 I/O，导航、取消与打开进度不会阻塞主线程。"""
        request_id = uuid.uuid4().hex
        stop = threading.Event()
        self._download_cancel = stop
        self._download_update_id = request_id
        self._download_result = None
        self._download_thread = None
        if kind == "verify":
            self._set_update_status("正在核对已下载安装包的 SHA-256…")
            self.update_progress.setRange(0, 0)

        def work() -> None:
            try:
                if kind == "download":
                    result = engine.run(lambda got, total: self.download_changed.emit((request_id, "progress", got, total, 0)), stop)
                else:
                    from .update_download import validate_installer
                    result = validate_installer(engine.meta, engine.path, self._verified_digest)
                    if not engine.accept_existing(result):
                        raise UpdateFileError("更新安装包没有通过同一版本的确认记录，请重新下载")
                self._download_result = (request_id, kind, True, result)
            except UpdateCancelled:
                self._download_result = (request_id, kind, False, "已暂停，已下载的部分会保留")
            except (UpdateFileError, OSError, ValueError) as exc:
                self._download_result = (request_id, kind, False, str(exc))
            except Exception:
                self._download_result = (request_id, kind, False, "更新下载时发生意外错误，可稍后重试")
            finally:
                self.download_changed.emit((request_id, "done"))

        if kind == "download":
            from .update_download import validate_installer
        worker = threading.Thread(target=work, name="update-installer", daemon=True)
        self._download_thread = worker
        if self._download_loop is None:
            self._download_loop = QEventLoop(self)
            self.download_changed.connect(self._on_update_download_event)
            self.update_started.connect(self._on_update_download_event)
        self.update_progress.setValue(0)
        self.update_progress.show()
        worker.start()
        if not stop.is_set():
            self._download_loop.exec()
        worker.join(timeout=12)
        if worker.is_alive():
            stop.set()
            self._finish_update_error("下载任务收尾超时，请关闭面板后重试")
        self._download_thread = None

    def _on_update_download_event(self, payload=None) -> None:
        if payload is None or getattr(payload, "status", None) == "available":
            self._abort_download()
            return
        request_id, kind = payload[0], payload[1]
        if request_id != self._download_update_id:
            return
        if kind == "progress":
            _, _, got, total, value = payload
            if total:
                self.update_progress.setRange(0, 1000)
                self.update_progress.setValue(int(got * 1000 / total))
                self._set_update_status(f"下载中 {got / (1024 * 1024):.1f} / {total / (1024 * 1024):.1f} MB")
            else:
                self.update_progress.setRange(0, 0)
                self._set_update_status(f"下载中 {got / (1024 * 1024):.1f} MB")
        elif kind == "done":
            if self._download_loop is not None and self._download_loop.isRunning():
                self._download_loop.quit()
        elif kind == "paused":
            self._download_cancel.set()
            self._set_update_status("正在暂停… 已下载的内容会保留")
            self.update_button.setEnabled(False)

    def _pause_update_download(self) -> None:
        self._abort_download()

    def _on_update_complete(self, engine: InstallerDownload, path: Path, meta: dict) -> None:
        self.update_button.setEnabled(True)
        self.update_button.setText("退出并打开安装程序")
        self.update_recheck.setEnabled(True)
        self.update_recheck.setText("重新检查更新")
        self.update_progress.setRange(0, 100)
        self.update_progress.setValue(100)
        self._installer_verified = True
        self._verified_meta = meta
        self._downloaded_path = str(path)
        self._verified_digest = str(engine.meta["download_sha256"])
        self._installer_task = str(stage_installer(path, self._update_download_dir() / f"HuangLatinToolbox-Update-{meta['latest']}.exe"))
        self._installer_receipt = str(engine.directory / "verified.json")
        self._download_result = None
        report = proof_report(meta, self._verified_digest)
        Path(self._installer_receipt).write_text(__import__("json").dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        self.update_meta.setText(self.update_meta.text().split("\n")[0] + "\n已确认发布校验值 · 请保存工作后退出工具箱")
        self._set_update_status(f"v{meta['latest']} 已下载，SHA-256 与发布校验值一致。确认退出后打开安装程序。", accent=True, tip=self._verified_digest)

    def stop_for_update(self) -> None:
        """主窗口永久退出时调用，避免 QThread 与界面销毁后继续回调。"""
        self._abort_download()
        if self._download_loop is not None and self._download_loop.isRunning():
            self._download_loop.quit()
        if self._download_thread is not None:
            self._download_thread.join(timeout=15)

    def _abort_download(self) -> None:
        if self._download_cancel is not None:
            self._download_cancel.set()
        self._download_timer.stop()

    def _on_download_timeout(self) -> None:
        self._abort_download()

    def _on_download_finished(self) -> None:
        pass  # 已由带版本标识的后台任务替换；保留方法以兼容旧调用方。

    def _open_installer(self, path: str) -> bool:
        """仅在刚完成同一版本 SHA-256 验证后调用，永远不改写系统启动策略。"""
        target = Path(path)
        if not self._installer_verified or target != Path(self._installer_task or ""):
            return False
        return self._open_verified_installer()

    def _open_verified_installer(self, *, dry_run: bool = False) -> bool:
        try:
            if self._update_info is None or self._update_info.status != "available" or not self._installer_verified:
                raise UpdateFileError("请先下载并核对这个版本的安装包")
            meta = update_expected(vars(self._update_info))
            if meta != self._verified_meta:
                raise UpdateFileError("版本已变化，请重新检查更新")
            digest = self._verified_digest
            actual = __import__("ui.update_download", fromlist=["verify_installer"]).verify_installer(meta, Path(self._installer_task))
            if actual != digest:
                raise UpdateFileError("安装程序已被修改，请重新下载")
            receipt = Path(self._installer_receipt).read_text(encoding="utf-8")
            if __import__("json").loads(receipt).get("sha256") != digest:
                raise UpdateFileError("更新确认记录不一致，请重新下载")
            if dry_run:
                return True
            if not launch_after_exit(Path(self._installer_task)):
                raise UpdateFileError("无法启动安装程序，请手动打开 " + str(self._installer_task))
            self.restart_requested.emit(self._installer_task)
            return True
        except (UpdateFileError, OSError, ValueError) as exc:
            self._installer_verified = False
            self._finish_update_error(str(exc))
            return False

    def _finish_update_error(self, message: str) -> None:
        self.update_button.setEnabled(True)
        self.update_recheck.setEnabled(True)
        self.update_progress.hide()
        if self._installer_verified:
            self.update_button.setText("退出并打开安装程序")
            self._set_update_error_status("无法打开已校验的安装程序", message)
        elif self._update_installer_url and self._update_info and self._update_info.status == "available":
            self.update_button.setText("继续下载" if list(self._update_download_dir().glob("*.download")) else "下载更新")
            self._set_update_error_status("下载未完成", message)
        elif self._update_download_url and self._update_info and self._update_info.status == "available":
            self.update_button.setText("打开发布页")
            self._set_update_error_status("无法自动更新", message)
        else:
            self.update_button.setText("检查更新")
            self._set_update_error_status("检查失败", message)

    def _set_update_error_status(self, title: str, message: str) -> None:
        self._set_update_status(f"{title} · {message}", tip=message)

    def done(self, result: int) -> None:  # noqa: N802 - Qt 命名
        self._manual_update_check = False
        if self._update_connected:
            self._update_connected = False
            try:
                self._update_service.checked.disconnect(self._on_update_service_checked)
            except (TypeError, RuntimeError):
                pass
        self._abort_download()
        super().done(result)

    # ---------- 小部件 ----------

    @staticmethod
    def _divider(p) -> QFrame:
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background:{p.separator}; border:none;")
        return line

    def _section_header(self, index: str, title: str, p) -> QWidget:
        """分区标题：序号徽标 + 名称 + 右侧延伸的细线。"""
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)
        badge = QLabel(index)
        badge.setStyleSheet(
            f"color:{p.accent}; background:{p.accent_soft}; border-radius:5px; "
            f"padding:1px 6px; font-size:{Theme.px(9)}px; font-weight:700;"
        )
        layout.addWidget(badge)
        label = QLabel(title)
        label.setStyleSheet(
            f"color:{p.text}; font-size:{Theme.px(11)}px; font-weight:700; "
            "letter-spacing:0.5px;"
        )
        layout.addWidget(label)
        line = QFrame()
        line.setFixedHeight(1)
        line.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        line.setStyleSheet(f"background:{p.separator}; border:none;")
        layout.addWidget(line, 1)
        return row

    def _info_tile(self, glyph: str, label: str, value: str, p) -> QFrame:
        """信息卡：上方小图标 + 标签，下方取值。"""
        card = QFrame()
        card.setObjectName("aboutTile")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setStyleSheet(
            f"QFrame#aboutTile {{ background:{p.surface}; "
            f"border:1px solid {p.border}; border-radius:10px; }}"
        )
        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 10, 12, 11)
        lay.setSpacing(7)

        head = QHBoxLayout()
        head.setSpacing(7)
        icon = QLabel()
        icon.setPixmap(icon_pixmap(glyph_icon(glyph, 13, p.accent), 13))
        icon.setFixedSize(14, 14)
        head.addWidget(icon)
        key = QLabel(label)
        key.setStyleSheet(
            f"color:{p.text_tertiary}; font-size:{Theme.px(10)}px; font-weight:600;"
        )
        head.addWidget(key)
        head.addStretch()
        lay.addLayout(head)

        val = QLabel(value)
        val.setWordWrap(True)
        val.setStyleSheet(f"color:{p.text}; font-size:{Theme.px(11)}px; font-weight:600;")
        lay.addWidget(val)
        return card

    def _feature_tile(self, glyph: str, name: str, desc: str, p) -> QFrame:
        """功能卡：淡色圆角图标底 + 名称 + 一行说明。"""
        card = QFrame()
        card.setObjectName("aboutFeature")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setStyleSheet(
            f"QFrame#aboutFeature {{ background:{p.surface}; "
            f"border:1px solid {p.border}; border-radius:10px; }}"
        )
        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 11, 12, 12)
        lay.setSpacing(7)

        head = QHBoxLayout()
        head.setSpacing(9)
        icon_wrap = QFrame()
        icon_wrap.setFixedSize(30, 30)
        icon_wrap.setStyleSheet(
            f"background:{p.accent_soft}; border-radius:9px;"
        )
        wrap_lay = QVBoxLayout(icon_wrap)
        wrap_lay.setContentsMargins(0, 0, 0, 0)
        icon = QLabel()
        icon.setPixmap(icon_pixmap(glyph_icon(glyph, 15, p.accent), 15))
        icon.setAlignment(Qt.AlignCenter)
        wrap_lay.addWidget(icon)
        head.addWidget(icon_wrap)

        title = QLabel(name)
        title.setStyleSheet(
            f"color:{p.text}; font-size:{Theme.px(11)}px; font-weight:700;"
        )
        head.addWidget(title)
        head.addStretch()
        lay.addLayout(head)

        detail = QLabel(desc)
        detail.setWordWrap(True)
        detail.setStyleSheet(
            f"color:{p.text_secondary}; font-size:{Theme.px(10)}px; line-height:150%;"
        )
        lay.addWidget(detail)
        return card

    def _key_line(self, caps: tuple, desc: str, p) -> QWidget:
        """快捷键：每个按键画成拟物键帽，用 + 连接。"""
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        caps_box = QHBoxLayout()
        caps_box.setContentsMargins(0, 0, 0, 0)
        caps_box.setSpacing(4)
        for i, cap in enumerate(caps):
            if i:
                plus = QLabel("+")
                plus.setStyleSheet(
                    f"color:{p.text_tertiary}; font-size:{Theme.px(10)}px;"
                )
                caps_box.addWidget(plus)
            key = QLabel(cap)
            key.setAlignment(Qt.AlignCenter)
            key.setStyleSheet(
                f"color:{p.text}; background:{p.surface_alt}; "
                f"border:1px solid {p.border}; border-bottom-width:2px; "
                f"border-radius:5px; padding:2px 7px; "
                f"font-size:{Theme.px(10)}px; font-weight:600;"
            )
            caps_box.addWidget(key)
        caps_box.addStretch()

        holder = QWidget()
        holder.setLayout(caps_box)
        holder.setFixedWidth(182)
        layout.addWidget(holder, 0, Qt.AlignTop)

        detail = QLabel(desc)
        detail.setWordWrap(True)
        detail.setStyleSheet(
            f"color:{p.text_secondary}; font-size:{Theme.px(11)}px;"
        )
        layout.addWidget(detail, 1)
        return row

    def _tip_line(self, text: str, p) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)
        dot = QLabel("•")
        dot.setFixedWidth(8)
        dot.setStyleSheet(f"color:{p.accent}; font-size:{Theme.px(12)}px;")
        dot.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
        label = QLabel(text)
        label.setWordWrap(True)
        label.setStyleSheet(f"color:{p.text_secondary}; font-size:{Theme.px(11)}px;")
        layout.addWidget(dot, 0, Qt.AlignTop)
        layout.addWidget(label, 1)
        return row


def _duration_text(seconds: float) -> str:
    """秒数说成人话：<1 分钟按秒，其余按分钟 / 小时。"""
    seconds = max(0.0, float(seconds))
    if seconds < 60:
        return f"{int(seconds)} 秒"
    minutes = seconds / 60.0
    if minutes < 60:
        return f"{minutes:.0f} 分钟"
    return f"{minutes / 60.0:.1f} 小时"


def _detected_path(key: str) -> str:
    """探测到的数据源路径，给输入框当占位提示。探测失败返回空串。"""
    try:
        from core.agents.paths import detect_all

        locations = detect_all()
        location = locations.get("workbuddy" if key == "workbuddy_dir" else "harness")
        return (location.resolved or "") if location else ""
    except Exception:
        return ""


def _sync_path_status(status: QLabel, stored: str, detected: str, key: str) -> None:
    """根据「已存 / 探测」更新路径行的状态小字。"""
    from pathlib import Path

    p = Theme.palette()
    if stored:
        exists = Path(stored).is_dir()
        if exists:
            status.setText("已指定")
            status.setStyleSheet(f"color:{p.accent}; font-size:11px;")
        else:
            status.setText("路径失效")
            status.setStyleSheet(f"color:{p.danger if hasattr(p, 'danger') else '#C0403F'}; font-size:11px;")
    elif detected:
        status.setText("自动")
        status.setStyleSheet(f"color:{p.text_tertiary}; font-size:11px;")
    else:
        status.setText("未找到")
        status.setStyleSheet(f"color:{p.text_tertiary}; font-size:11px;")
