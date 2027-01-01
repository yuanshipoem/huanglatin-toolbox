"""主窗口：无边框容器、标题栏、侧边栏与工具网格的组装。"""

from __future__ import annotations

import os
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from core.paths import crash_log_path

_CRASH_LOG_PATH = crash_log_path()


def tool_entries(category: Category) -> List[Tool]:
    """Tools in stored order; all visible entry points use this for layout comparisons."""
    return list(category.tools)

import psutil
from PySide6.QtCore import (
    QAbstractNativeEventFilter,
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QCursor,
    QDesktopServices,
    QFont,
    QIcon,
    QKeySequence,
    QPainter,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractSlider,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QSystemTrayIcon,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core import autostart
from core.agents.activity import AgentActivityLog
from core.backup import (
    BackupError,
    backup_dir,
    export_backup,
    import_backup,
    inspect_backup,
    list_backups,
)
from core.clipboard import (
    DEFAULT_EXCLUDE_TEXT,
    DEFAULT_IMAGE_MAX_KB,
    ClipboardStore,
    ClipboardWatcher,
    clamp_image_max_kb,
)
from core.hotkeys import human_hotkey, parse_hotkey
from core.otp_alerts import is_windows_session_locked
from core.launcher import (
    FILE_DIALOG_FILTER,
    find_replacement,
    icon_for_path,
    is_launchable,
    launch_tool,
    resolve_launch_path,
    reveal_in_explorer,
)
from core.metadata import program_fields
from core.models import APP_VERSION, Catalog, Category, Section, Tool
from core.scenes import Automation, Scene, SceneAction, SceneStore
from core.sprite import (
    ACTIVITY_WINDOW_SECONDS,
    WORD_SUFFIXES,
    SpriteTracker,
    reset_progress_file,
    sprite_file_for_data_dir,
)
from core.sprite_rules import DEFAULT_DAILY_GOAL, INTERACTION_LABELS, daily_goal_value
from core.update import UpdateInfo
from core.weather import WeatherService
from core.weekly import WeeklyReportStore

from .activity_page import ActivityPage
from .agent_watch import AgentWatchThread
from . import agent_art as art
from .clipboard_panel import ClipboardPanel
from .floating_ball import FloatingBall
from .hardware_page import HardwarePage
from .otp_runtime import OtpRuntime
from .quit_dialog import QuitDialog
from .scene_executor import SceneExecutor, describe_report
from .scene_scheduler import SceneScheduler
from .scenes_page import ScenesPage
from .session_focus import focus_session
from .sound import SoundKit
from .sprite_card import growth_card_image, postcard_image, save_image
from .medal_collection import medal_collection_image
from .sprite_panel import SpritePanel
from .sprite_watch import SpriteWatchThread
from .weather_page import WeatherPage
from .hydration_page import HydrationPage
from .weekly_page import WeeklyPage
from core.hydration import HydrationTracker
from .theme import (
    Theme,
    app_icon,
    category_tile_pixmap,
    glyph_icon,
    icon_from_file,
    icon_pixmap,
    style_control,
    stylesheet,
)
from .settings_dialogs import AboutDialog, AppSettingsDialog, BackupImportDialog
from .update_manager import UpdateManager
from .update_ui import SelfUpdateDialog
from .widgets import (
    AddToolCard,
    CategoryButton,
    CategoryDialog,
    FlowLayout,
    SectionDropPanel,
    Toast,
    ToolCard,
    ToolDialog,
    WindowButton,
    _MotionMixin,
    menu_style,
    mix_color,
    set_card_tips_enabled,
)


# 窗口外壳组件已拆到 ui/window_chrome.py；这里再导出一次，保持旧导入路径兼容。
from .window_chrome import (  # noqa: E402
    SHADOW_MARGINS,
    CardGrid,
    ClickableLabel,
    GlobalHotkeyFilter,
    NavButton,
    SessionTracker,
    TitleBar,
    _motion_enabled,
)


def _delay_setting(value) -> int:
    """启动延迟只允许 0–120 秒。state.json 是手改得动的，读坏了不能连累启动。"""
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        return 0
    return max(0, min(120, seconds))


def _interval_setting(value) -> int:
    """天气刷新间隔只认三档，其余一律回落到 30 分钟。"""
    try:
        minutes = int(value)
    except (TypeError, ValueError):
        return 30
    return minutes if minutes in (15, 30, 60) else 30


def favorite_first(entries: list) -> list:
    """普通模式下收藏的工具排在同分类其它工具之前；收藏项之间保持原相对顺序。"""
    favorites = [pair for pair in entries if pair[1].favorite]
    rest = [pair for pair in entries if not pair[1].favorite]
    return favorites + rest


def fit_window_geometry(rect: QRect, available: QRect, min_w: int, min_h: int) -> QRect:
    """把窗口矩形夹进某块屏幕；完全在屏外时回到屏幕中央。

    几何值只用于“下次打开还在这儿”。用户拔掉外接屏或改了分辨率后，
    旧坐标可能整块落在屏幕外，因此先按交集挑屏，再夹进可用区域。
    """
    width = min(max(rect.width(), min_w), max(available.width(), 1))
    height = min(max(rect.height(), min_h), max(available.height(), 1))
    visible = rect.intersected(available)
    if visible.width() >= 160 and visible.height() >= 80:
        x = min(max(rect.x(), available.left()), available.right() - width + 1)
        y = min(max(rect.y(), available.top()), available.bottom() - height + 1)
    else:
        x = available.x() + (available.width() - width) // 2
        y = available.y() + (available.height() - height) // 2
    return QRect(x, y, width, height)


# 无边框窗的可见边缘落在 container 上；透明投影留白不算有效抓取区。
RESIZE_GRAB = 8
RESIZE_HALO = 2


def resize_edges_at(
    pos: QPoint,
    visible_rect: QRect,
    grab: int = RESIZE_GRAB,
    halo: int = RESIZE_HALO,
) -> Qt.Edges:
    """返回窗口坐标点的可拖拽边；边缘向可见框内抓取，向投影留白多容 2px。"""
    edges = Qt.Edge(0)
    if visible_rect.isEmpty() or grab <= 0:
        return edges
    if not visible_rect.adjusted(-halo, -halo, halo, halo).contains(pos):
        return edges
    x, y = pos.x(), pos.y()
    if visible_rect.left() - halo <= x <= visible_rect.left() + grab - 1:
        edges |= Qt.LeftEdge
    elif visible_rect.right() - grab + 1 <= x <= visible_rect.right() + halo:
        edges |= Qt.RightEdge
    if visible_rect.top() - halo <= y <= visible_rect.top() + grab - 1:
        edges |= Qt.TopEdge
    elif visible_rect.bottom() - grab + 1 <= y <= visible_rect.bottom() + halo:
        edges |= Qt.BottomEdge
    return edges


def resize_cursor_for(edges: Qt.Edges) -> Optional[Qt.CursorShape]:
    """把命中的窗口边映射成对应方向的双向箭头；不在边缘时返回 None。"""
    horizontal = bool(edges & (Qt.LeftEdge | Qt.RightEdge))
    vertical = bool(edges & (Qt.TopEdge | Qt.BottomEdge))
    if horizontal and vertical:
        # 左上/右下走 F 方向「\」，右上/左下走反斜线「/」。
        if bool(edges & Qt.LeftEdge) == bool(edges & Qt.TopEdge):
            return Qt.SizeFDiagCursor
        return Qt.SizeBDiagCursor
    if horizontal:
        return Qt.SizeHorCursor
    if vertical:
        return Qt.SizeVerCursor
    return None


def resized_window_geometry(
    start: QRect,
    edges: Qt.Edges,
    delta: QPoint,
    min_w: int,
    min_h: int,
) -> QRect:
    """按抓取的边移动对应坐标，另一侧保持不动；到达最小尺寸后不再继续收缩。"""
    x, y, w, h = start.x(), start.y(), start.width(), start.height()
    min_w, min_h = max(1, min_w), max(1, min_h)
    if edges & Qt.LeftEdge:
        dx = min(delta.x(), w - min_w)
        x += dx
        w -= dx
    elif edges & Qt.RightEdge:
        w = max(min_w, w + delta.x())
    if edges & Qt.TopEdge:
        dy = min(delta.y(), h - min_h)
        y += dy
        h -= dy
    elif edges & Qt.BottomEdge:
        h = max(min_h, h + delta.y())
    return QRect(x, y, w, h)


RESIZE_BLOCKING_TYPES = (
    QAbstractButton,
    QAbstractItemView,
    QAbstractSlider,
    QAbstractSpinBox,
    QComboBox,
    QLineEdit,
    QPlainTextEdit,
    QTextEdit,
)


def is_interactive_resize_child(widget: Optional[QWidget]) -> bool:
    """落在边缘内侧的按钮、滚动条、输入框仍优先接收自己的点击，不抢成缩放。"""
    return isinstance(widget, RESIZE_BLOCKING_TYPES)


class MainWindow(QWidget):
    """黄拉丁工具箱主窗口。"""

    UNLOCK_CLICKS = 5
    CUSTOM_HINT = "拖动工具到另一分类、分栏，或用 ▲ ▼ 调整顺序 · Ctrl+Z 撤销"

    def __init__(
        self,
        catalog: Catalog,
        progress: Optional[Callable[[float, str], None]] = None,
    ):
        super().__init__()
        self.catalog = catalog
        self._boot_progress = progress
        self.current_category_id = catalog.categories[0].id if catalog.categories else ""
        self.category_buttons: Dict[str, CategoryButton] = {}
        self.card_widgets: list = []
        self._searching = False
        self._search_results: list = []
        self._search_index = 0
        self._custom_mode = False
        self._custom_base_category = ""
        self._unlock_clicks = 0
        self._hardware_scan_started = False
        self._smart_view: Optional[str] = None  # None / "recent" / "frequent"
        self._tray: Optional[QSystemTrayIcon] = None
        self._tray_hint_shown = False
        self._force_quit = False
        self._skip_save_on_quit = False
        self._restart_requested = False
        self._ball: Optional[FloatingBall] = None
        self._ball_screen_mode: Optional[str] = None
        self._weather_timer: Optional[QTimer] = None
        self._settings_dialog = None  # 设置面板开着时用它做实时预览
        self._update_dialog = None
        # 自更新只操作本程序的可执行文件；写作数据、工具清单和设置始终不在这里搬运。
        self._health_check = (
            os.environ.get("HUANGLATIN_HEALTH_CHECK") == "1"
            or "--update-health-check" in sys.argv[1:]
        )
        self._update_manager: Optional[UpdateManager] = None
        self._update_info: Optional[UpdateInfo] = None
        self._reported_update_result_job = ""
        self._self_update_started = False
        self._self_update_installing = False
        self._update_exit_attempted = False
        # 跟随系统配色：Windows 设置里改浅色/深色时即时同步（仅 system 模式生效）
        self._system_scheme = None
        try:
            hints = QApplication.instance().styleHints()
            self._system_scheme = hints
            hints.colorSchemeChanged.connect(self._on_system_scheme_changed)
        except Exception:
            pass  # 老版本 Qt 无此信号，跟随系统退化为启动时读取一次
        # 预览期的设置覆盖：不写盘，读设置时先看这里（见 preview_ui_settings）
        self._ui_preview: Optional[dict] = None
        self._agent_thread: Optional[AgentWatchThread] = None
        self._agent_sessions: list = []
        # 屏幕小精灵：只吃工具箱里 Word 文件的新增字数，不另选写作文件夹
        self._sprite_thread: Optional[SpriteWatchThread] = None
        self._sprite_snapshot: dict = {}
        self._sprite_panel: Optional[SpritePanel] = None
        self._sprite_tools_sig = None
        self._sprite_daily_goal = DEFAULT_DAILY_GOAL
        self._done_seen: dict = {}
        self._done_primed = False
        # 音效：四个事件共用一条通道（见 ui/sound.py），音量档与开关都读设置
        self._sound = SoundKit(catalog.user_path.parent)
        saved_volume = str(catalog.ui.get("sound_volume", "normal"))
        self._sound.set_volume(saved_volume if saved_volume in ("soft", "normal") else "normal")
        # 会话状态快照：只存 id → state.value，用来识别"开工/等你"这类跃迁
        self._agent_states: dict = {}
        self._nudged: set = set()
        # Agent 活动统计：快照流压缩成忙碌区段 + 完成事件，落盘独立小文件
        self._agent_log = AgentActivityLog(catalog.user_path.parent / "agent_activity.json")
        for warning in self._agent_log.warnings:
            print(warning, file=sys.stderr)
        # 场景与定时：数据独立存盘；执行器和调度器在主窗装配完成后接入。
        self.scenes_store = SceneStore(catalog.user_path.parent / "scenes.json")
        for warning in self.scenes_store.warnings:
            print(warning, file=sys.stderr)
        self._weekly_store = WeeklyReportStore(catalog.user_path.parent / "weekly_report.json")
        for warning in self._weekly_store.warnings:
            print(warning, file=sys.stderr)
        self._weekly_timer: Optional[QTimer] = None
        self._weekly_was_enabled = bool(catalog.ui.get("weekly_enabled", True))
        self.scene_executor: Optional[SceneExecutor] = None
        self._scene_scheduler: Optional[SceneScheduler] = None
        self._scene_shutting_down = False
        # 喝水管理：记录 + 到点提醒；视觉暂不进悬浮球，先在工具箱页里落地
        self.hydration = HydrationTracker(catalog.user_path.parent / "hydration.json")
        for warning in self.hydration.warnings:
            print(warning, file=sys.stderr)
        self._water_timer: Optional[QTimer] = None
        self._water_reminded_at = 0.0
        # 天气服务：缓存落在 data 目录旁，首次启动时无城市、由用户输入后记住
        self.weather_service = WeatherService(catalog.user_path.parent / "weather_cache.json")
        self._weather_city: str = str(catalog.ui.get("weather_city", ""))
        # 钓鱼面板的水体与玩法也要记住，否则每次重启都得重填
        self._fishing_water: str = str(catalog.ui.get("fishing_water", ""))
        self._fishing_mode: str = str(catalog.ui.get("fishing_mode", "rod"))
        self._page_anim: Optional[QPropertyAnimation] = None
        self._grid_anim: Optional[QPropertyAnimation] = None
        self._opacity_anim: Optional[QPropertyAnimation] = None
        self._first_show = True
        # 窗口几何记忆：恢复时按可用屏幕夹取，保存走防抖，避免拖动时频繁写盘
        self._geometry_ready = False
        self._restore_maximized = False
        self._last_maximized = False
        self._geometry_timer = QTimer(self)
        self._geometry_timer.setSingleShot(True)
        self._geometry_timer.setInterval(450)
        self._geometry_timer.timeout.connect(self._save_window_geometry)
        self._hotkey_filter: Optional[GlobalHotkeyFilter] = None
        self.HOTKEY_ID = 0xB108
        # 剪贴板管理器：独立浮层，与悬浮球零耦合；默认 Alt+` 唤出
        self._clip_hotkey_filter: Optional[GlobalHotkeyFilter] = None
        self.CLIP_HOTKEY_ID = 0xB109
        self._clip_store: Optional[ClipboardStore] = None
        self._clip_watcher: Optional[ClipboardWatcher] = None
        self._clip_panel: Optional[ClipboardPanel] = None
        # 验证码提醒只读系统通知；数字不进入通知正文、历史或磁盘。
        self.OTP_HOTKEY_ID = 0xB10A
        self._otp_runtime: Optional[OtpRuntime] = None
        self._otp_hotkey_filter: Optional[GlobalHotkeyFilter] = None
        self._otp_clipboard_code = ""
        self._otp_clipboard_expires_at = 0.0
        self._otp_pending_codes: tuple = ()
        self._otp_last_alert_code = None
        self._otp_last_alert_at = 0.0
        self._otp_timer: Optional[QTimer] = None
        # 自更新只通过 UpdateManager：签名清单检查、后台下载和校验结果共用一份状态。
        try:
            self._update_manager = UpdateManager(
                current_version=APP_VERSION,
            )
            self._update_manager.stateChanged.connect(self._on_self_update_state)
        except Exception as exc:  # 更新是可选能力，初始化失败不能拦住主程序
            self._update_manager = None
            print(f"更新模块初始化失败：{exc}", file=sys.stderr)
        self._last_move_history: list[dict] = []
        self._pending_move_snapshot: Optional[dict] = None
        self._drag_hint = ""
        self._drag_preview_source = ""

        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle("黄拉丁工具箱")
        self.resize(1220, 800)
        self.setMinimumSize(980, 640)
        self._restore_window_geometry()
        self.setAcceptDrops(True)
        self._resize_cursor: Optional[Qt.CursorShape] = None
        self._resize_filter_app: Optional[QApplication] = None
        self._resize_edges = Qt.Edge(0)
        self._resize_start_global = QPoint()
        self._resize_start_geometry = QRect()

        outer_layout = QVBoxLayout(self)
        # 四边留白就是投影的"画布"：原来只留 12px，44px 的模糊投影被窗口边缘切出一道硬边
        outer_layout.setContentsMargins(*SHADOW_MARGINS)
        outer_layout.setSpacing(0)

        self.container = QFrame()
        self.container.setObjectName("container")
        container_layout = QVBoxLayout(self.container)
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.setSpacing(0)

        # 投影改由 paintEvent 自己画（见 _shadow_pixmap）：Qt 的 DropShadowEffect
        # 只看得到 44px 模糊的一半，边缘被切成硬片，还带明显色阶。
        self._shadow_cache: Optional[QPixmap] = None
        self._shadow_key: Optional[tuple] = None

        self.title_bar = TitleBar(self)
        container_layout.addWidget(self.title_bar)

        body = QFrame()
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)
        container_layout.addWidget(body, 1)

        body_layout.addWidget(self._build_sidebar())
        body_layout.addWidget(self._build_content(), 1)

        outer_layout.addWidget(self.container)
        self._boot_stage(0.25, "搭好窗口骨架")

        self.toast = Toast(self.container)
        if self._update_manager is not None:
            initial_info = self._update_manager.state.get("info")
            if isinstance(initial_info, UpdateInfo):
                self._update_info = initial_info
                self._set_update_badge(bool(initial_info.has_update))
        self.tracker = SessionTracker(catalog, self)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self._about_to_quit_tracker)
            app.aboutToQuit.connect(self._stop_agent_watch)
            app.aboutToQuit.connect(self._stop_sprite_watch)
            app.aboutToQuit.connect(self._about_to_quit_agent_log)
            app.aboutToQuit.connect(self._about_to_quit_clipboard)
            app.aboutToQuit.connect(self._shutdown_update_manager)
            app.aboutToQuit.connect(self._shutdown_scenes)
            app.aboutToQuit.connect(self._shutdown_otp_alerts)
        self.hardware_page.reportSaved.connect(self._on_report_saved)
        self._setup_scene_runtime()
        self._setup_weekly_reports()
        self._install_shortcuts()
        self._rebuild_sidebar()
        self._boot_stage(0.50, "载入分类与工具")
        self._show_category(self.current_category_id)
        self._boot_stage(0.68, "装配首页")
        self._setup_tray()
        self._register_global_hotkey()
        self._setup_clipboard()
        self._setup_otp_alerts()
        self._sync_agent_watch()
        self._sync_sprite_watch()
        self._setup_weather_timer()
        self._setup_water_timer()
        if self._scene_scheduler is not None:
            self._scene_scheduler.start()
        self._boot_stage(0.88, "连接系统服务")
        # 音效合成让出启动路径：等界面稳下来再算那 0.2 秒
        QTimer.singleShot(2500, self._sound.warm_up)
        self._boot_stage(1.0, "准备就绪")
        self._geometry_ready = True
        # 主窗四边是透明的无边框阴影；在应用级先截获边缘移动与按压。
        app_instance = QApplication.instance()
        if app_instance is not None:
            app_instance.installEventFilter(self)
            self._resize_filter_app = app_instance
        # 硬件静态信息不在启动时预扫：首次进入硬件页才扫（WMI 要起 PowerShell，
        # 与启动速度无关的事不该抢开机那几百毫秒）

    # ------------------------------------------------------------------
    # 界面构建
    # ------------------------------------------------------------------

    def _boot_stage(self, fraction: float, label: str) -> None:
        """启动分阶段汇报；回调由 main 的启动页接管，失败不能影响构造。"""
        callback = self._boot_progress
        if callback is None:
            return
        try:
            callback(fraction, label)
        except Exception:
            pass

    def _build_sidebar(self) -> QWidget:
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(248)
        sidebar.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        layout = QVBoxLayout(sidebar)
        # 给默认 9 个分类（含自定义模式的“+”按钮）和新场景入口留出一屏余量。
        layout.setContentsMargins(20, 12, 18, 10)
        layout.setSpacing(4)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(11)
        self.brand_icon = QLabel()
        self.brand_icon.setFixedSize(42, 42)
        self.brand_icon.setPixmap(app_icon(42))
        brand_row.addWidget(self.brand_icon)

        brand_text = QVBoxLayout()
        brand_text.setSpacing(2)
        self.brand_title = QLabel(self.catalog.app_name)
        self.brand_title.setObjectName("brandTitle")
        brand_font = QFont()
        brand_font.setPixelSize(Theme.px(15))
        brand_font.setBold(True)
        self.brand_title.setFont(brand_font)
        self.brand_subtitle = QLabel(self.catalog.subtitle)
        self.brand_subtitle.setObjectName("brandSubtitle")
        subtitle_font = QFont()
        subtitle_font.setPixelSize(Theme.px(9))
        subtitle_font.setBold(True)
        self.brand_subtitle.setFont(subtitle_font)
        brand_text.addWidget(self.brand_title)
        brand_text.addWidget(self.brand_subtitle)
        brand_row.addLayout(brand_text, 1)
        layout.addLayout(brand_row)
        layout.addSpacing(4)

        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("search")
        self.search_edit.setPlaceholderText("搜索工具 · 拼音")
        # 至少容纳 32×32 的清除热区与上下留白；无全局样式表时也不能挤成 22px 高。
        self.search_edit.setMinimumHeight(36)
        self.search_edit.setToolTip("↑↓ 选择 · Enter 启动 · Esc 清空（Ctrl+F 聚焦）")
        self.search_edit.installEventFilter(self)
        self.search_edit.addAction(glyph_icon("search", 16), QLineEdit.LeadingPosition)
        # QLineEdit 自带的尾部动作只有约 22×18，既是低视力用户的难点，也不便触屏。
        # 用同属搜索框的 32×32 按钮接管清空动作：动作的可见性、图标与提示仍同源。
        self.search_action = QAction(glyph_icon("clear", 14), "清空搜索", self)
        self.search_action.setToolTip("清空搜索")
        self.search_action.setVisible(False)
        self.search_action.triggered.connect(self._clear_search_button_clicked)
        self.search_clear_button = QToolButton(self.search_edit)
        self.search_clear_button.setObjectName("searchClearButton")
        self.search_clear_button.setDefaultAction(self.search_action)
        self.search_action.changed.connect(self._sync_search_clear_button_visibility)
        self.search_clear_button.setAutoRaise(True)
        self.search_clear_button.setIconSize(QSize(16, 16))
        self.search_clear_button.setFixedSize(32, 32)
        self.search_clear_button.setCursor(QCursor(Qt.PointingHandCursor))
        self.search_clear_button.setAccessibleName("清空搜索")
        # 不依赖 QLineEdit 的私有尾部按钮几何；尺寸或字体变化后仍贴右缘并留在框内。
        self.search_clear_button.move(self.search_edit.width() - self.search_clear_button.width() - 2, 2)
        self.search_clear_button.setFocusPolicy(Qt.TabFocus)
        self.search_edit.textChanged.connect(self._on_search)
        layout.addWidget(self.search_edit)

        # 使用明细与统计报表合并为一个入口，页内用分段条切换
        self.usage_nav = NavButton("使用记录", "clock", self._show_usage)
        self.usage_nav.setToolTip("使用明细、统计报表与每周回顾，一页看完")
        layout.addWidget(self.usage_nav)

        self.scenes_nav = NavButton("场景与定时", "layers", self._show_scenes)
        self.scenes_nav.setToolTip("把常用操作编排成手动场景，或按本地时间自动执行")
        layout.addWidget(self.scenes_nav)

        self.hardware_nav = NavButton("硬件检测", "chip", self._show_hardware)
        layout.addWidget(self.hardware_nav)
        # 九个默认分类应一屏看全；给列表多留一点高度，空间足够时不出现滚动条。

        section_row = QHBoxLayout()
        section = QLabel("分类")
        section.setObjectName("sectionLabel")
        section_font = QFont()
        section_font.setPixelSize(Theme.px(10))
        section_font.setBold(True)
        section.setFont(section_font)
        self.section_label = section
        section_row.addWidget(section)
        section_row.addStretch()

        self.add_category_button = QPushButton()
        style_control(self.add_category_button, "icon")
        self.add_category_button.setIcon(glyph_icon("plus", 15))
        self.add_category_button.setToolTip("添加分类")
        self.add_category_button.setAccessibleName("添加分类")
        self.add_category_button.setFixedSize(26, 26)
        self.add_category_button.clicked.connect(lambda: self.open_category_dialog(None))
        self.add_category_button.hide()
        section_row.addWidget(self.add_category_button)
        layout.addLayout(section_row)

        self.category_scroll = QScrollArea()
        self.category_scroll.setWidgetResizable(True)
        self.category_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.category_host = QWidget()
        self.category_layout = QVBoxLayout(self.category_host)
        self.category_layout.setContentsMargins(0, 0, 6, 0)
        self.category_layout.setSpacing(1)
        self.category_layout.addStretch()
        self.category_scroll.setWidget(self.category_host)
        layout.addWidget(self.category_scroll, 1)

        self.footer_label = ClickableLabel("")
        self.footer_label.setObjectName("footerLabel")
        footer_font = QFont()
        footer_font.setPixelSize(Theme.px(10))
        self.footer_label.setFont(footer_font)
        self.footer_label.setAlignment(Qt.AlignCenter)
        self.footer_label.setContentsMargins(0, 4, 0, 0)
        self.footer_label.setCursor(Qt.PointingHandCursor)
        self.footer_label.set_callback(lambda: self._try_unlock("footer"))
        layout.addWidget(self.footer_label)

        return sidebar

    def _build_content(self) -> QWidget:
        content = QWidget()
        content.setObjectName("content")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(36, 26, 36, 24)
        layout.setSpacing(0)

        header = QHBoxLayout()
        header.setSpacing(14)
        header_text = QVBoxLayout()
        header_text.setSpacing(6)

        self.header_title = QLabel("")
        self.header_title.setObjectName("headerTitle")
        title_font = QFont()
        title_font.setPixelSize(Theme.px(28))
        title_font.setBold(True)
        self.header_title.setFont(title_font)
        self.header_title.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        header_text.addWidget(self.header_title)

        self.header_subtitle = QLabel("")
        self.header_subtitle.setObjectName("headerSubtitle")
        subtitle_font = QFont()
        subtitle_font.setPixelSize(Theme.px(12))
        self.header_subtitle.setFont(subtitle_font)
        self.header_subtitle.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        header_text.addWidget(self.header_subtitle)
        header.addLayout(header_text, 1)

        self.count_label = QLabel("")
        self.count_label.setObjectName("countLabel")
        count_font = QFont()
        count_font.setPixelSize(Theme.px(12))
        count_font.setBold(True)
        self.count_label.setFont(count_font)
        self.count_label.setAlignment(Qt.AlignVCenter | Qt.AlignRight)
        header.addWidget(self.count_label)
        header_host = QWidget()
        header_host.setLayout(header)
        header_host.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        layout.addWidget(header_host)

        # 使用记录模块的分段条：明细 / 统计报表。两个页面各放一条、状态同步，
        # 视觉上就是同一模块的两个分页，避免把 ActivityPage 拆散重排。
        from .widgets import SegmentBar

        self.usage_segment_host = QWidget()
        segment_row = QHBoxLayout(self.usage_segment_host)
        segment_row.setContentsMargins(0, 14, 0, 0)
        self.usage_segment_detail = SegmentBar(["使用明细", "统计报表", "周报"])
        self.usage_segment_detail.setFixedWidth(342)
        self.usage_segment_detail.changed.connect(self._on_usage_segment)
        segment_row.addWidget(self.usage_segment_detail)
        segment_row.addStretch()
        self.usage_segment_host.hide()
        layout.addWidget(self.usage_segment_host)

        # 自定义模式工作台：说明 + 主要动作 + 完成编辑
        self.custom_banner = QFrame()
        self.custom_banner.setObjectName("customBanner")
        banner_layout = QHBoxLayout(self.custom_banner)
        banner_layout.setContentsMargins(16, 12, 12, 12)
        banner_layout.setSpacing(12)
        self.custom_banner.setAttribute(Qt.WA_StyledBackground, True)

        banner_icon = QLabel()
        banner_icon.setObjectName("customBannerIcon")
        banner_icon.setFixedSize(38, 38)
        banner_icon.setAlignment(Qt.AlignCenter)
        banner_icon.setPixmap(glyph_icon("edit", 19).pixmap(19, 19))
        banner_layout.addWidget(banner_icon)
        self.banner_icon = banner_icon

        banner_text_col = QVBoxLayout()
        banner_text_col.setSpacing(2)
        banner_title_row = QHBoxLayout()
        banner_title_row.setSpacing(8)
        banner_text = QLabel("自定义模式")
        banner_text.setToolTip("添加、导入、编辑与排序你的工具与分类")
        banner_font = QFont()
        banner_font.setPixelSize(Theme.px(14))
        banner_font.setBold(True)
        banner_text.setFont(banner_font)
        self.banner_text = banner_text
        banner_title_row.addWidget(banner_text)
        self.banner_tag = QLabel("拖动整理")
        self.banner_tag.setObjectName("customBannerTag")
        self.banner_tag.setAlignment(Qt.AlignCenter)
        banner_title_row.addWidget(self.banner_tag)
        banner_title_row.addStretch()
        banner_text_col.addLayout(banner_title_row)
        self.banner_hint = QLabel(self.CUSTOM_HINT)
        self.banner_hint.setObjectName("customBannerHint")
        hint_font = QFont()
        hint_font.setPixelSize(Theme.px(11))
        self.banner_hint.setFont(hint_font)
        # 窗口可以缩到 980 宽：提示语允许在中间列换行，不能挤掉右侧按钮。
        self.banner_hint.setWordWrap(True)
        self.banner_hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        banner_text_col.addWidget(self.banner_hint)
        banner_layout.addLayout(banner_text_col, 1)

        banner_actions = QHBoxLayout()
        banner_actions.setSpacing(8)

        def _banner_button(text: str, tooltip: str, handler, role: str = "ghost") -> QPushButton:
            button = QPushButton(text)
            style_control(button, role)
            button.setFixedHeight(32)
            button.setCursor(Qt.PointingHandCursor)
            button.setToolTip(tooltip)
            button.clicked.connect(handler)
            button.setFocusPolicy(Qt.StrongFocus)
            banner_actions.addWidget(button)
            return button

        self.add_tool_button = _banner_button(
            "添加工具",
            "在当前分类里新建一个工具",
            lambda: self.open_tool_dialog(None, self.current_category_id),
            role="primary",
        )
        self.new_category_button = _banner_button(
            "新建分类", "新建一个分类", lambda: self.open_category_dialog(None)
        )
        self.import_button = _banner_button(
            "导入", "从本地选择程序、Word 文档或文件夹导入到当前分类", self._on_import_tools
        )
        # 仅在存在失效路径时出现的维护入口（自定义模式内可见）
        self.repair_button = _banner_button(
            "修复失效路径", "在系统 PATH 中按同名程序尝试自动修复", self._repair_missing_paths
        )
        self.repair_button.hide()
        self.exit_custom_button = _banner_button(
            "完成编辑",
            "退出自定义模式",
            lambda: self.set_custom_mode(False),
            role="soft",
        )
        banner_layout.addLayout(banner_actions)
        self.custom_banner.hide()
        # The edit strip scrolls with the category instead of shrinking the workspace.
        self.separator = QFrame()
        self.separator.setFrameShape(QFrame.HLine)
        self.separator.setFixedHeight(1)
        layout.addSpacing(18)
        layout.addWidget(self.separator)
        layout.addSpacing(16)
        # 编辑控制始终留在视口内；仅工具、分栏与分类列表随工作区滚动。
        self.banner_wrap = self.custom_banner
        self.banner_wrap.hide()
        layout.addWidget(self.banner_wrap)
        layout.addSpacing(16)

        # ---- 滚动区：分类 / 搜索网格 与 使用记录页共用一个滚动容器 ----
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        self.scroll_host = QWidget()
        self.scroll_layout = QVBoxLayout(self.scroll_host)
        self.scroll_layout.setContentsMargins(0, 0, 0, 0)
        self.scroll_layout.setSpacing(0)

        # 使用记录页：最常用（按次数）在上，最近使用（按时间）在下
        self.usage_host = QWidget()
        usage_layout = QVBoxLayout(self.usage_host)
        usage_layout.setContentsMargins(0, 0, 0, 0)
        usage_layout.setSpacing(0)

        self.frequent_title, self.frequent_hint, self.frequent_count = self._section_header(
            usage_layout, "最常用", "按启动次数排序 · 最多 12 个"
        )
        self.frequent_grid = CardGrid()
        usage_layout.addWidget(self.frequent_grid)
        self.frequent_empty = self._section_empty(usage_layout)

        usage_layout.addSpacing(26)
        self.recent_title, self.recent_hint, self.recent_count = self._section_header(
            usage_layout, "最近使用", "按最后启动时间排序 · 最多 12 个"
        )
        self.recent_grid = CardGrid()
        usage_layout.addWidget(self.recent_grid)
        self.recent_empty = self._section_empty(usage_layout)
        usage_layout.addStretch()

        self.usage_host.hide()
        self.scroll_layout.addWidget(self.usage_host)

        self.grid = CardGrid()
        self.scroll_layout.addWidget(self.grid)
        self.section_host = QWidget()
        self.section_layout = QVBoxLayout(self.section_host)
        self.section_layout.setContentsMargins(0, 0, 0, 0)
        self.section_layout.setSpacing(0)
        self.section_host.hide()
        self.scroll_layout.addWidget(self.section_host)
        self.scroll_layout.addStretch()
        self.scroll_area.setWidget(self.scroll_host)
        layout.addWidget(self.scroll_area, 1)

        self.empty_state = QFrame()
        self.empty_state.setObjectName("emptyState")
        empty_outer = QHBoxLayout(self.empty_state)
        empty_outer.setContentsMargins(12, 12, 12, 24)
        self.empty_card = QFrame()
        self.empty_card.setObjectName("emptyCard")
        self.empty_card.setAttribute(Qt.WA_StyledBackground, True)
        self.empty_card.setFixedWidth(520)
        self.empty_card.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Maximum)
        empty_card_layout = QVBoxLayout(self.empty_card)
        empty_card_layout.setContentsMargins(28, 26, 28, 26)
        empty_card_layout.setSpacing(8)
        self.empty_icon = QLabel()
        self.empty_icon.setObjectName("emptyIcon")
        self.empty_icon.setFixedSize(44, 44)
        self.empty_icon.setAlignment(Qt.AlignCenter)
        empty_card_layout.addWidget(self.empty_icon, 0, Qt.AlignHCenter)
        empty_card_layout.addSpacing(4)
        self.empty_title = QLabel()
        self.empty_title.setObjectName("emptyTitle")
        self.empty_title.setAlignment(Qt.AlignCenter)
        self.empty_title.setWordWrap(True)
        self.empty_title.setTextFormat(Qt.PlainText)
        empty_card_layout.addWidget(self.empty_title)
        self.empty_label = self.empty_title  # 旧代码/检查只关心这块提示文本
        self.empty_hint = QLabel()
        self.empty_hint.setObjectName("emptyHint")
        self.empty_hint.setAlignment(Qt.AlignCenter)
        self.empty_hint.setWordWrap(True)
        self.empty_hint.setTextFormat(Qt.PlainText)
        empty_card_layout.addWidget(self.empty_hint)
        self.empty_action = QPushButton()
        style_control(self.empty_action, "primary")
        self.empty_action.setCursor(Qt.PointingHandCursor)
        self.empty_action.setMinimumWidth(112)
        self.empty_action.clicked.connect(self._on_empty_action)
        self.empty_action.hide()
        empty_card_layout.addSpacing(8)
        empty_card_layout.addWidget(self.empty_action, 0, Qt.AlignHCenter)
        empty_outer.addWidget(self.empty_card, 0, Qt.AlignCenter)
        self.empty_state.hide()
        layout.addWidget(self.empty_state, 1)
        self._empty_icon_name = "folder"
        self._empty_action_callback = None

        self.tools_page = content
        self.hardware_page = HardwarePage()
        self.activity_page = ActivityPage(self.catalog, self._agent_log)
        # 统计报表页顶部放同一条分段控件，选中态与明细页互相同步
        self.usage_segment_report = SegmentBar(["使用明细", "统计报表", "周报"])
        self.usage_segment_report.setFixedWidth(342)
        self.usage_segment_report.set_current(1)
        self.usage_segment_report.changed.connect(self._on_usage_segment)
        self.activity_page.layout().insertWidget(1, self.usage_segment_report)
        self.weather_page = WeatherPage(self.weather_service)
        self.weather_page.cityChanged.connect(self._on_weather_city_changed)
        self.weather_page.loaded.connect(self._on_weather_loaded)
        self.weather_page.fishingPrefsChanged.connect(self._on_fishing_prefs_changed)
        self.weather_page.set_fishing_prefs(self._fishing_water, self._fishing_mode)
        self.hydration_page = HydrationPage(self.hydration)
        self.hydration_page.recordRequested.connect(self._record_drink)
        self.hydration_page.settingsChanged.connect(self._apply_hydration_page_settings)
        self.hydration_page.clearRequested.connect(self._clear_today_drinks)
        # 拖动窗口时水面产生真实惯性：标题栏把加速度送进来
        self.title_bar.dragMotion.connect(self.hydration_page.on_drag_motion)
        self.title_bar.dragStopped.connect(self.hydration_page.on_drag_stop)
        self.scenes_page = ScenesPage(self.scenes_store, self.catalog)
        self.scenes_page.runRequested.connect(self._run_scene_manually)
        self.scenes_page.stopRequested.connect(self._stop_scene_run)
        self.scenes_page.notice.connect(self._on_scene_notice)
        self.weekly_page = WeeklyPage(self._weekly_store, self.catalog)
        self.weekly_page.segment_bar.changed.connect(self._on_usage_segment)
        self.weekly_page.notice.connect(self._on_weekly_notice)
        self.weekly_page.dataChanged.connect(self._on_weekly_data_changed)
        self.view_stack = QStackedWidget()
        self.view_stack.addWidget(self.tools_page)
        self.view_stack.addWidget(self.hardware_page)
        self.view_stack.addWidget(self.activity_page)
        self.view_stack.addWidget(self.weather_page)
        self.view_stack.addWidget(self.hydration_page)
        self.view_stack.addWidget(self.scenes_page)
        self.view_stack.addWidget(self.weekly_page)
        return self.view_stack

    def _set_empty_state(
        self,
        title: str,
        hint: str,
        *,
        icon: str = "folder",
        action_text: str = "",
        action=None,
    ) -> None:
        """给空状态一个明确的说明、图标和一个首要动作，而不只是一句灰字。"""
        self._empty_icon_name = icon
        self.empty_title.setText(title)
        self.empty_hint.setText(hint)
        self._empty_action_callback = action if callable(action) else None
        if action_text and self._empty_action_callback is not None:
            self.empty_action.setText(action_text)
            self.empty_action.show()
        else:
            self.empty_action.hide()
        self._refresh_empty_state_icon()

    def _on_empty_action(self, _checked: bool = False) -> None:
        callback = self._empty_action_callback
        if callable(callback):
            callback()

    def _refresh_empty_state_icon(self) -> None:
        p = Theme.palette()
        color = p.accent_on_soft or p.accent
        icon = glyph_icon(self._empty_icon_name, 22, color)
        self.empty_icon.setPixmap(icon_pixmap(icon, 22))

    def _install_shortcuts(self) -> None:
        search_shortcut = QShortcut(QKeySequence("Ctrl+F"), self)
        search_shortcut.activated.connect(self.search_edit.setFocus)
        clear_shortcut = QShortcut(QKeySequence("Escape"), self)
        clear_shortcut.activated.connect(self._clear_search)
        custom_shortcut = QShortcut(QKeySequence("Ctrl+Shift+E"), self)
        custom_shortcut.activated.connect(lambda: self._try_unlock("shortcut"))
        undo_shortcut = QShortcut(QKeySequence("Ctrl+Z"), self)
        undo_shortcut.activated.connect(self._undo_move_from_shortcut)

    # ------------------------------------------------------------------
    # 自定义模式（隐藏入口）
    # ------------------------------------------------------------------

    @property
    def custom_mode(self) -> bool:
        return self._custom_mode

    def _try_unlock(self, source: str = "shortcut") -> None:
        if self.catalog.customization_locked:
            self.toast.show_message("当前为发布模式，自定义已锁定", False)
            return
        if self._custom_mode:
            self.set_custom_mode(False)
            return
        if source == "footer":
            self._unlock_clicks += 1
            if self._unlock_clicks >= self.UNLOCK_CLICKS:
                self._unlock_clicks = 0
                self.set_custom_mode(True)
            return
        self.set_custom_mode(True)

    def set_custom_mode(self, enabled: bool) -> None:
        self._custom_mode = enabled
        if enabled:
            self._custom_base_category = self.current_category_id
            if self.search_edit.text():
                self.search_edit.blockSignals(True)
                self.search_edit.clear()
                self.search_edit.blockSignals(False)
            self._searching = False
            self._search_results = []
            self.search_action.setVisible(False)
            self._clear_smart_state()
            self._switch_page(self.tools_page)
            self.hardware_nav.set_selected(False)
            self.usage_nav.set_selected(False)
            self.usage_segment_host.hide()
            self._show_category(self.current_category_id)
        elif self._custom_base_category:
            self._show_category(self._custom_base_category)
            self._custom_base_category = ""
        self.add_category_button.setVisible(enabled)
        # 顶栏标题必须保持居中，徽标会与它重叠；页面里的工具栏已说明当前模式
        self.title_bar.custom_badge.hide()
        self.banner_wrap.setVisible(enabled)
        self.toast.show_message("自定义模式已开启" if enabled else "自定义模式已关闭", True)
        self._rebuild_sidebar()
        self._render_current_view()
        self._update_repair_button()
        self._scroll_banner_into_view()
        self._apply_text_colors()

    def _start_hardware_scan(self) -> None:
        if self._hardware_scan_started:
            return
        self._hardware_scan_started = True
        self.hardware_page.start_scan()

    def _sync_window_title(self) -> None:
        """顶栏只放应用名：页面标题已经在大标题里，重复两遍只会显得没主次。"""
        name = (self.catalog.app_name or "").strip() or "黄拉丁工具箱"
        self.title_bar.title_label.setText(name)

    def _show_hardware(self) -> None:
        self.search_edit.blockSignals(True)
        self.search_edit.clear()
        self.search_edit.blockSignals(False)
        self.search_action.setVisible(False)
        self._searching = False
        self._clear_smart_state()
        self._switch_page(self.hardware_page)
        self.hardware_nav.set_selected(True)
        self._sync_window_title()
        for button in self.category_buttons.values():
            button.set_selected(False)
        self._start_hardware_scan()

    def _show_activity(self) -> None:
        """使用记录的统计报表分页：每次进入都重新取数。"""
        self.search_edit.blockSignals(True)
        self.search_edit.clear()
        self.search_edit.blockSignals(False)
        self.search_action.setVisible(False)
        self._searching = False
        self._clear_smart_state()
        self._switch_page(self.activity_page)
        self.hardware_nav.set_selected(False)
        self.usage_nav.set_selected(True)
        self._sync_window_title()
        for button in self.category_buttons.values():
            button.set_selected(False)
        self._sync_usage_segment(1)
        self.activity_page.refresh()

    def _sync_usage_segment(self, index: int) -> None:
        """两个分页各有一条分段控件，静默同步选中态，别让信号自己再触发切页。"""
        for bar in (self.usage_segment_detail, self.usage_segment_report):
            bar.blockSignals(True)
            bar.set_current(index)
            bar.blockSignals(False)
        weekly_bar = getattr(self, "weekly_page", None)
        if weekly_bar is not None:
            weekly_bar.sync_segment(index)

    def _on_usage_segment(self, index: int) -> None:
        """分段条点击：0 使用明细 / 1 统计报表 / 2 周报。"""
        self._sync_usage_segment(index)
        if index == 1:
            self._show_activity()
        elif index == 2:
            self._show_weekly()
        else:
            self._show_usage()

    # ------------------------------------------------------------------
    # 周报：日汇总同步、安静提醒与页面切换
    # ------------------------------------------------------------------

    def _setup_weekly_reports(self) -> None:
        if self._weekly_timer is None:
            self._weekly_timer = QTimer(self)
            self._weekly_timer.setInterval(60_000)
            self._weekly_timer.timeout.connect(self._tick_weekly_reports)
            self._weekly_timer.start()
        # 启动骨架完成后先同步一次；不阻塞首屏。
        QTimer.singleShot(900, self._tick_weekly_reports)
        self._refresh_weekly_badge()

    def _weekly_enabled(self) -> bool:
        # 只是打开设置面板、还没点保存时，预览开关不能改变后台统计或消费提醒。
        return bool(self.catalog.ui.get("weekly_enabled", True))

    def _tick_weekly_reports(self) -> None:
        """从三份原始活动记录取数到日汇总；每分钟一次，数据没变不写盘。"""
        if not self._weekly_enabled() or getattr(self, "_weekly_store", None) is None:
            self._refresh_weekly_badge()
            return
        try:
            tracker = SpriteTracker(self._sprite_state_path())
            changed = self._weekly_store.sync(
                catalog=self.catalog,
                tracker=tracker,
                agent_log=self._agent_log,
                now=time.time(),
            )
        except Exception as exc:  # 周报永远不能拖垮工具启动或其他页面
            print(f"周报同步失败：{exc}", file=sys.stderr)
            return
        if self.view_stack.currentWidget() is self.weekly_page:
            # 正看着周报时，新生成的快照直接算已读并刷新。
            if self._weekly_store.mark_seen(self.weekly_page.view_key):
                self.weekly_page.refresh()
            elif changed:
                self.weekly_page.refresh()
        self._refresh_weekly_badge()

    def _refresh_weekly_badge(self) -> None:
        store = getattr(self, "_weekly_store", None)
        nav = getattr(self, "usage_nav", None)
        if store is None or nav is None:
            return
        unread = store.unread_count() if self._weekly_enabled() else 0
        nav.set_badge(unread > 0)
        nav.setToolTip(
            "本周回顾已生成 · 点开使用记录查看"
            if unread > 0
            else "使用明细、统计报表与每周回顾，一页看完"
        )

    def _on_weekly_notice(self, message: str, ok: bool) -> None:
        self.toast.show_message(str(message), bool(ok))

    def _on_weekly_data_changed(self) -> None:
        self._refresh_weekly_badge()

    def _show_weekly(self) -> None:
        """周报分页：进入即同步一次，并把当前查看的回顾标为已读。"""
        self.search_edit.blockSignals(True)
        self.search_edit.clear()
        self.search_edit.blockSignals(False)
        self.search_action.setVisible(False)
        self._searching = False
        self._clear_smart_state()
        self._switch_page(self.weekly_page)
        self.hardware_nav.set_selected(False)
        self.scenes_nav.set_selected(False)
        self.usage_nav.set_selected(True)
        self._sync_window_title()
        for button in self.category_buttons.values():
            button.set_selected(False)
        self._sync_usage_segment(2)
        enabled = self._weekly_enabled()
        if enabled:
            try:
                self._weekly_store.sync(
                    catalog=self.catalog,
                    tracker=SpriteTracker(self._sprite_state_path()),
                    agent_log=self._agent_log,
                    now=time.time(),
                )
            except Exception as exc:
                print(f"周报同步失败：{exc}", file=sys.stderr)
        self.weekly_page.refresh()
        if enabled:
            self._weekly_store.mark_seen(self.weekly_page.view_key)
        self._refresh_weekly_badge()

    def _show_weather(self) -> None:
        """天气页：进入时按记住的城市取数（没有则提示输入）。"""
        self.search_edit.blockSignals(True)
        self.search_edit.clear()
        self.search_edit.blockSignals(False)
        self.search_action.setVisible(False)
        self._searching = False
        self._clear_smart_state()
        self._switch_page(self.weather_page)
        self.hardware_nav.set_selected(False)
        self._sync_window_title()
        for button in self.category_buttons.values():
            button.set_selected(False)
        if self._weather_city:
            self.weather_page.set_city(self._weather_city)
        else:
            self.weather_page.refresh()

    def _show_hydration(self) -> None:
        """喝水管理页：标题栏水滴入口。"""
        self.search_edit.blockSignals(True)
        self.search_edit.clear()
        self.search_edit.blockSignals(False)
        self.search_action.setVisible(False)
        self._searching = False
        self._clear_smart_state()
        self._switch_page(self.hydration_page)
        self.hardware_nav.set_selected(False)
        self.usage_nav.set_selected(False)
        self._sync_window_title()
        for button in self.category_buttons.values():
            button.set_selected(False)
        self.hydration_page.refresh()

    def _show_scenes(self) -> None:
        """场景与定时页：手动编排和按本地时间触发的任务都在这里。"""
        self.search_edit.blockSignals(True)
        self.search_edit.clear()
        self.search_edit.blockSignals(False)
        self.search_action.setVisible(False)
        self._searching = False
        self._clear_smart_state()
        self._switch_page(self.scenes_page)
        self.hardware_nav.set_selected(False)
        self.scenes_nav.set_selected(True)
        self._sync_window_title()
        for button in self.category_buttons.values():
            button.set_selected(False)
        self.scenes_page.refresh_data()

    # ------------------------------------------------------------------
    # 场景执行与本地定时
    # ------------------------------------------------------------------

    def _setup_scene_runtime(self) -> None:
        """手动场景和定时任务共用一条串行执行器，主窗口负责真正落地动作。"""
        if self.scene_executor is not None:
            return
        self.scene_executor = SceneExecutor(self._dispatch_scene_action, self)
        self.scene_executor.runStarted.connect(self._on_scene_run_started)
        self.scene_executor.stepFinished.connect(self._on_scene_step_finished)
        self.scene_executor.runFinished.connect(self._on_scene_run_finished)
        self._scene_scheduler = SceneScheduler(
            self.scenes_store,
            self._start_scene_from_scheduler,
            self._report_scene_skip,
            self._focus_in_progress,
            lambda: bool(self.scene_executor is not None and self.scene_executor.running),
            parent=self,
        )

    def _shutdown_scenes(self) -> None:
        """停掉本地定时轮询，并让正在等待的动作交付一次真实的“已中止”报告。"""
        if self._scene_shutting_down:
            return
        self._scene_shutting_down = True
        scheduler = self._scene_scheduler
        if scheduler is not None:
            try:
                scheduler.stop()
            except Exception:
                pass
        executor = self.scene_executor
        if executor is not None:
            try:
                executor.shutdown()
            except Exception:
                pass

    def _on_scene_notice(self, message: str, ok: bool) -> None:
        if self._scene_shutting_down:
            return
        self.toast.show_message(str(message), bool(ok))

    def _scene_notify(self, message: str, ok: bool = True, title: str = "场景与定时") -> bool:
        """页面可见时用内嵌提示；收进悬浮球/托盘时用气泡或系统通知，不强行弹出主窗。

        返回是否至少交付到一种用户看得见的提示面，避免气泡因模式/静默不出声却报成功。
        """
        text = str(message or "").strip()
        if not text or self._scene_shutting_down:
            return False
        shown = False
        visible = self.isVisible() and not self.isMinimized()
        if visible:
            try:
                self.toast.show_message(text, bool(ok))
                shown = True
            except Exception:
                pass
        elif self._ball is not None and self._ball_enabled():
            try:
                ball_visible = bool(self._ball.isVisible())
            except Exception:
                ball_visible = False
            if ball_visible and self._ball_mini_mode() == "sprite" and not self._sprite_quiet():
                try:
                    if self._ball.set_sprite_speech(text, 5.0) is True:
                        shown = True
                except Exception:
                    pass
        if self._tray is not None and self._tray.isVisible() and (not visible or not self.isActiveWindow()):
            try:
                icon = QSystemTrayIcon.Information if ok else QSystemTrayIcon.Warning
                self._tray.showMessage(title, text, icon, 5000)
                shown = True
            except Exception:
                pass
        return shown

    def _run_scene_manually(self, scene_id: str, origin: str = "手动执行") -> None:
        scene = self.scenes_store.scene(scene_id)
        if scene is None:
            self._on_scene_notice("这个场景已经不存在了，请刷新页面后重试。", False)
            return
        executor = self.scene_executor
        if executor is None or executor.running:
            self._on_scene_notice("上一个场景还在执行，本次运行已忽略，没有排队。", False)
            return
        if not executor.run(scene, origin or "手动执行"):
            self._on_scene_notice("场景未能启动：可能仍有动作在执行。", False)

    def _stop_scene_run(self) -> None:
        executor = self.scene_executor
        if executor is None or not executor.running:
            return
        executor.cancel()

    def _start_scene_from_scheduler(self, scene: Scene, item: Automation, origin: str) -> bool:
        if self._scene_shutting_down or self.scene_executor is None:
            return False
        # mark_fired 已由调度器写入；这里只负责启动。同步结束的零动作场景会直接交付报告。
        return self.scene_executor.run(scene, origin, automation_id=item.id)

    def _report_scene_skip(
        self,
        item: Automation,
        scene: Scene,
        status: str,
        reason: str,
        when: datetime,
    ) -> None:
        if self._scene_shutting_down:
            return
        self.scenes_page.on_scheduled_skip(item, scene, status, reason, when)
        # 专注与忙碌是设计内的跳过，只静默留档；写入/关联失败才需要主动提醒。
        if status == "failed" or "无法保存" in reason:
            self._scene_notify(f"定时任务「{item.name}」未执行：{reason}", False, "定时任务未执行")

    def _on_scene_run_started(self, report: object) -> None:
        if isinstance(report, dict):
            self.scenes_page.on_run_started(report)

    def _on_scene_step_finished(self, report: object, item: object) -> None:
        if isinstance(report, dict) and isinstance(item, dict):
            self.scenes_page.on_run_step(report, item)

    def _on_scene_run_finished(self, report: object) -> None:
        if not isinstance(report, dict):
            return
        automation_id = str(report.get("automation_id") or "")
        ok, summary = describe_report(report)
        if automation_id:
            total = int(report.get("total") or 0)
            succeeded = int(report.get("succeeded") or 0)
            if report.get("cancelled"):
                status = "failed"
            elif total > 0 and not report.get("failed"):
                status = "success"
            elif total > 0 and succeeded > 0:
                status = "partial"
            else:
                status = "failed"
            self.scenes_store.record_result(automation_id, status, summary, datetime.now())
        self.scenes_page.on_run_finished(report)
        if not self._scene_shutting_down:
            notice = summary
            items = report.get("items")
            # 收尾动作是提醒时，保留真正要告诉用户的话，不让“已完成”摘要把它盖掉。
            if ok and isinstance(items, list) and items and isinstance(items[-1], dict):
                last = items[-1]
                if last.get("kind") == "notify" and last.get("ok"):
                    reminder = str(last.get("message") or "")
                    if reminder.startswith("已提醒："):
                        reminder = reminder[len("已提醒：") :].strip()
                    if reminder:
                        notice = reminder
            self._scene_notify(notice, ok, "场景执行结果")

    def _dispatch_scene_action(self, action: SceneAction) -> Tuple[bool, str]:
        """把一个场景动作交给现有工具启动、系统打开或专注逻辑，并返回可读结果。"""
        kind = action.kind
        if kind == "launch_tool":
            found = self.catalog.find_tool(action.tool_id)
            if found is None:
                return False, f"找不到工具「{action.tool_name or action.tool_id}」，可能已被删除"
            _category, tool = found
            if tool.path_state == "unbound":
                return False, f"工具「{tool.name}」尚未绑定程序"
            if tool.path_state == "missing":
                return False, f"工具「{tool.name}」的程序路径已失效，请重新绑定"
            ok, message, pid = launch_tool(tool)
            if ok:
                self.catalog.record_launch(tool.id, pid)
                self.tracker.watch(tool.id, pid)
                self._note_sprite_activity(tool)
                if self._smart_view == "usage":
                    self._render_usage()
                return True, f"已启动「{tool.name}」"
            return False, str(message or f"「{tool.name}」未能启动")
        if kind in ("open_file", "open_folder"):
            raw = str(action.path or "").strip()
            if not raw:
                return False, "没有填写要打开的路径"
            path = Path(os.path.expandvars(os.path.expanduser(raw)))
            if kind == "open_file":
                if not path.is_file():
                    return False, f"文件不存在或不是普通文件：{path.name or path}"
                label = "文件"
            else:
                if not path.is_dir():
                    return False, f"文件夹不存在：{path.name or path}"
                label = "文件夹"
            try:
                os.startfile(str(path))
            except OSError as exc:
                return False, f"无法打开{label}：{exc}"
            return True, f"已打开{label}「{path.name or path}」"
        if kind == "start_focus":
            minutes = int(action.minutes or 25)
            if self._focus_in_progress():
                return False, "已经有一段专注在进行中，未重复开启"
            try:
                tracker = SpriteTracker(self._sprite_state_path())
                result = tracker.start_focus(minutes, daily_goal=self._daily_goal())
            except Exception as exc:
                return False, f"无法开始专注：{exc}"
            if not isinstance(result, dict):
                return False, "专注状态没有返回结果"
            self._on_sprite_interaction_result("focus_start", result)
            ok = bool(result.get("ok"))
            return ok, str(result.get("message") or ("已开始专注" if ok else "未能开始专注"))
        if kind == "notify":
            text = str(action.text or "").strip() or "到点啦"
            if self._scene_notify(text, True, "场景提醒"):
                return True, f"已提醒：{text}"
            return False, f"提醒未能显示：{text}"
        return False, f"不认识的动作类型：{kind}"

    def _hydration_for_settings(self) -> dict:
        s = self.hydration.summary()
        if s.count:
            text = f"今日 {s.count} 次 · {s.amount}/{s.goal} ml（{int(s.ratio * 100)}%）"
        else:
            text = "今日暂无记录"
        return {
            "enabled": self.hydration.enabled,
            "interval_min": self.hydration.interval_min,
            "amount_ml": self.hydration.amount_ml,
            "goal_ml": self.hydration.goal_ml,
            "summary": text,
        }

    def _apply_hydration_page_settings(self, values: dict) -> None:
        """喝水页改了自己的间隔/饮量/目标：持久化、重置提醒计时、立即刷新评议。"""
        self.hydration.configure(
            enabled=bool(values.get("water_enabled", self.hydration.enabled)),
            interval_min=values.get("interval_min", self.hydration.interval_min),
            amount_ml=values.get("amount_ml", self.hydration.amount_ml),
            goal_ml=values.get("goal_ml", self.hydration.goal_ml),
        )
        self._water_reminded_at = 0.0
        self._setup_water_timer()
        self.hydration_page.refresh()
        self._push_ball_water_data()
        # 设置面板还开着的话，把总开关状态同步过去
        dlg = self._settings_dialog
        if dlg is not None and getattr(dlg, "water_switch", None) is not None:
            dlg.water_switch.setChecked(self.hydration.enabled)

    def _record_drink(self) -> None:
        """记一次喝水：重置提醒计时，刷新页面（页面开着时）。"""
        self.hydration.record()
        self._water_reminded_at = 0.0
        self.hydration_page.on_recorded()
        self._push_ball_water_data()
        ball = getattr(self, "_ball", None)
        if ball is not None:
            ball.play_water_burst()
        if self._tray is not None:
            self._tray.showMessage(
                self.catalog.app_name, "已记一次喝水，提醒已重置",
                QSystemTrayIcon.Information, 1800,
            )

    def _clear_today_drinks(self) -> None:
        self.hydration.clear_day()
        self._water_reminded_at = 0.0
        self.hydration_page.clear()
        self._push_ball_water_data()

    def _setup_water_timer(self) -> None:
        """到点提醒计时：低频轮询，不干扰悬浮球 30fps 动画。"""
        if self._water_timer is None:
            self._water_timer = QTimer(self)
            self._water_timer.timeout.connect(self._on_water_tick)
        if self.hydration.enabled:
            if not self._water_timer.isActive():
                self._water_timer.start(30_000)  # 30 秒一查
            self._on_water_tick()
        else:
            self._water_timer.stop()

    def _on_water_tick(self) -> None:
        now = time.time()
        if self.hydration.should_remind(now):
            # 30 秒轮询，每轮会重复命中；用 last_ts 去重，一次喝水只提醒一次
            last = self.hydration.last_ts(now)
            if last and self._water_reminded_at < last:
                self._water_reminded_at = last
                if self._tray is not None:
                    self._tray.showMessage(
                        "该喝水了", f"距上次喝水已 {int(self.hydration.interval_min)} 分钟 · 点标题栏水滴记录",
                        QSystemTrayIcon.Information, 5000,
                    )
        if self.view_stack.currentWidget() is self.hydration_page:
            self.hydration_page.refresh()

    def _on_weather_city_changed(self, city: str) -> None:
        """用户确认了城市：记住到 state.json，下次启动沿用。"""
        self._weather_city = city.strip()
        if self._weather_city:
            self.catalog.update_ui({"weather_city": self._weather_city})
            if self._weather_timer is not None and not self._weather_timer.isActive():
                # 首次运行时还没有城市，定时器没起过；城市一有就该开始转
                self._weather_timer.start()

    def _on_fishing_prefs_changed(self, water: str, mode: str) -> None:
        """记住钓鱼面板的钓点水体与玩法。"""
        self._fishing_water = water
        self._fishing_mode = mode
        self.catalog.update_ui({"fishing_water": water, "fishing_mode": mode})

    def _on_weather_loaded(self, report: object) -> None:
        """天气数据加载完成：同步给悬浮球，让屏幕右上角显示像素角标。"""
        self._sync_weather_to_ball(report)

    def _sync_weather_to_ball(self, report: object = None) -> None:
        """把天气报告推给悬浮球；ball 未创建时等创建时再设。"""
        if report is None:
            report = self.weather_page.report
        if self._ball is not None:
            self._ball.set_weather(report, self._weather_city)

    def _weather_interval_ms(self) -> int:
        try:
            minutes = int(self._ui_setting("weather_interval", 30) or 30)
        except (TypeError, ValueError):
            minutes = 30
        return max(5, min(240, minutes)) * 60_000

    def _setup_weather_timer(self) -> None:
        """定时刷新天气：球上的角标不打开天气页也要自己更新。

        数据源本身就是半小时粒度（见 core/weather 的缓存策略），所以间隔只提供
        15 / 30 / 60 分钟三档，再密也只是重复请求。
        """
        if self._weather_timer is None:
            self._weather_timer = QTimer(self)
            self._weather_timer.timeout.connect(self._auto_refresh_weather)
        self._weather_timer.setInterval(self._weather_interval_ms())
        if self._weather_city:
            self._weather_timer.start()

    def _auto_refresh_weather(self) -> None:
        if not self._weather_city:
            return
        self.weather_page.set_city(self._weather_city)

    def _on_report_saved(self, path: str, ok: bool) -> None:
        """硬件报告导出结果 → Toast 提示。"""
        if ok:
            self.toast.show_message(f"报告已保存：{Path(path).name}", True)
        else:
            self.toast.show_message(path, False)

    # ------------------------------------------------------------------
    # 视图切换：短促淡入，别让整页像被"啪"一下拍上去
    # ------------------------------------------------------------------

    def _sync_ball_water_view(self, page: QWidget) -> None:
        """小电脑屏幕跟随工具箱页面：喝水页↔像素水屏，其余页自动切回。"""
        ball = getattr(self, "_ball", None)
        if ball is None:
            return
        if page is self.hydration_page:
            self._push_ball_water_data()
            ball.enter_water_view()
        else:
            ball.leave_water_view()

    def _push_ball_water_data(self) -> None:
        """把今日喝水读数推给小电脑水屏（记录/改设置后也会调用）。"""
        ball = getattr(self, "_ball", None)
        if ball is None:
            return
        s = self.hydration.summary()
        due = self.hydration.should_remind()
        secs = self.hydration.seconds_until_due()
        ball.set_water_data(
            ratio=s.ratio, count=s.count, due=due, seconds_until_due=secs,
            goal_ml=self.hydration.goal_ml, amount_ml=self.hydration.amount_ml,
        )

    def _switch_page(self, page: QWidget) -> None:
        if self.view_stack.currentWidget() is page:
            return
        if self.view_stack.currentWidget() is self.weekly_page:
            self.weekly_page.commit_pending_message()
        # 小电脑屏幕跟随页面：进入喝水页切像素水屏，离开自动切回
        self._sync_ball_water_view(page)
        self.view_stack.setCurrentWidget(page)
        # 切换后确认硬件页该不该跑：离开即停表，回来再启动
        self._sync_hardware_live()
        if not _motion_enabled():
            return
        if self._page_anim is not None:
            self._page_anim.stop()
        effect = QGraphicsOpacityEffect(page)
        page.setGraphicsEffect(effect)
        effect.setOpacity(0.0)
        anim = QPropertyAnimation(effect, b"opacity", page)
        anim.setDuration(190)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)

        def _cleanup() -> None:
            page.setGraphicsEffect(None)
            self._page_anim = None

        anim.finished.connect(_cleanup)
        self._page_anim = anim
        anim.start()

    def _fade_window(self, start: float, end: float, duration: int) -> None:
        if not _motion_enabled():
            self.setWindowOpacity(1.0)
            return
        if self._opacity_anim is not None:
            self._opacity_anim.stop()
        anim = QPropertyAnimation(self, b"windowOpacity", self)
        anim.setDuration(duration)
        anim.setStartValue(start)
        anim.setEndValue(end)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        self.setWindowOpacity(start)
        self._opacity_anim = anim
        anim.start()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._first_show:
            self._first_show = False
            self._fade_window(0.0, 1.0, 260)
            self._prompt_city_on_first_run()
        self._sync_hardware_live()
        # 小电脑和主窗口并排放在桌面上：开机就得在，不用等收起界面
        if self._ball_stays():
            self.show_ball()

    def _prompt_city_on_first_run(self) -> None:
        """首次运行且没设过城市时，引导输入一次，之后记住不再打扰。"""
        if self._weather_city:
            return
        # 等窗口先亮出来再弹，别让输入框和开机淡入抢焦点
        QTimer.singleShot(600, self._ask_city)

    def _ask_city(self) -> None:
        city, ok = QInputDialog.getText(
            self,
            "设置天气城市",
            "欢迎使用黄拉丁工具箱。\n\n请输入你所在的城市（如「上海」），\n天气会显示在小电脑屏幕的右上角：",
            text="",
        )
        if ok and city.strip():
            self._weather_city = city.strip()
            self.catalog.update_ui({"weather_city": self._weather_city})
            self.weather_page.set_city(self._weather_city)
            self._sync_weather_to_ball(self.weather_page.report)
            if self._weather_timer is not None and not self._weather_timer.isActive():
                self._weather_timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        # 收进托盘 / 悬浮球时，页面自身收不到 hideEvent（只是父窗口不可见了），
        # 这里显式停掉硬件页的 60fps 时钟与采样，别在后台空转
        self.hardware_page.set_live(False)
        super().hideEvent(event)

    def _sync_hardware_live(self) -> None:
        """窗口可见且正停在硬件页时才让硬件页跑动画与采样。"""
        current = self.view_stack.currentWidget()
        self.hardware_page.set_live(self.isVisible() and current is self.hardware_page)

    # ------------------------------------------------------------------
    # 桌面悬浮球
    # ------------------------------------------------------------------

    def _ball_enabled(self) -> bool:
        return bool(self._ui_setting("floating_ball", True))

    def _watch_enabled(self) -> bool:
        return bool(self._ui_setting("watch_agents", True))

    def _ensure_ball(self) -> FloatingBall:
        if self._ball is None:
            ball = FloatingBall(self.catalog.app_name)
            ball.activated.connect(self._summon_from_ball)
            ball.hiddenRequested.connect(self._hide_ball_from_menu)
            ball.quitRequested.connect(lambda: self._confirm_quit("悬浮球右键菜单"))
            ball.movedTo.connect(self._remember_ball_pos)
            ball.scaleChanged.connect(self._on_ball_scale)
            ball.styleChanged.connect(self._on_ball_style)
            ball.watchChanged.connect(self._on_ball_watch)
            ball.snapChanged.connect(self._on_ball_snap)
            ball.danmakuChanged.connect(self._on_ball_danmaku)
            ball.sessionActivated.connect(self._on_session_activated)
            ball.weatherRequested.connect(self._show_weather_from_ball)
            ball.waterRequested.connect(self._show_hydration_from_ball)
            ball.spriteRequested.connect(self._open_sprite_panel)
            ball.spriteInteracted.connect(self._on_sprite_interacted)
            ball.miniModeChanged.connect(self._on_ball_mini_mode)
            ball.spriteFocusRequested.connect(self._on_sprite_focus_requested)
            ball.spriteQuietChanged.connect(self._on_ball_sprite_quiet)

            ball.set_scale(float(self._ui_setting("ball_scale", art.DEFAULT_SCALE)))
            ball.set_mini_mode(self._ball_mini_mode())
            ball.set_sprite_snapshot(self._sprite_snapshot_with_name())
            ball.set_sprite_preferences(
                quiet=self._sprite_quiet(), animation=self._sprite_animation()
            )
            ball.set_style(self._ball_style())
            ball.set_robot_skins(self._robot_skins())
            ball.set_shell_style(self._shell_style())
            ball.set_watching(self._watch_enabled())
            ball.set_snap_enabled(bool(self._ui_setting("snap_to_edge", True)))
            ball.set_danmaku(bool(self._ui_setting("danmaku", True)))
            ball.set_idle_fps(int(self._ui_setting("idle_fps", 8)))
            ball.set_battery_saver(bool(self._ui_setting("battery_saver", True)))
            ball.set_always_on_top(bool(self._ui_setting("ball_always_on_top", True)))
            ball.set_idle_dim(bool(self._ui_setting("ball_idle_dim", False)))
            ball.set_sessions(self._agent_sessions)
            ball.set_weather(self.weather_page.report, self._weather_city)
            self._push_ball_water_data()

            saved = self._ui_settings().get("ball_pos")
            pos = QPoint(int(saved[0]), int(saved[1])) if isinstance(saved, (list, tuple)) and len(saved) == 2 else None
            ball.move_to_saved(pos)
            self._ball = ball
            # 「显示在：主屏右下」优先于上次位置：换过显示器后位置常常已经落在屏幕外
            self._apply_ball_screen()
        return self._ball

    def _ball_style(self) -> str:
        """小精灵模式固定使用小电脑屏幕；Agent 模式才在监视关闭时退回圆片。"""
        if self._ball_mini_mode() == "sprite":
            return "crt"
        style = str(self._ui_setting("ball_style", "crt"))
        if not self._watch_enabled():
            return "orb"
        return style if style in ("crt", "orb") else "crt"

    def _ball_mini_mode(self) -> str:
        return "sprite" if str(self._ui_setting("mini_mode", "agent")) == "sprite" else "agent"

    def _sprite_name(self) -> str:
        name = str(self._ui_setting("sprite_name", "小精灵") or "").strip()
        return name[:16] or "小精灵"

    def _sprite_quiet(self) -> bool:
        return bool(self._ui_setting("sprite_quiet", False))

    def _sprite_animation(self) -> str:
        value = str(self._ui_setting("sprite_animation", "normal"))
        return value if value in ("calm", "normal", "lively") else "normal"

    def _sprite_state_path(self):
        return sprite_file_for_data_dir(self.catalog.user_path.parent)

    def _sprite_snapshot_with_name(self, snapshot: Optional[dict] = None) -> dict:
        snap = dict(self._sprite_snapshot if snapshot is None else snapshot)
        snap["name"] = self._sprite_name()
        return snap

    def _sprite_tools(self) -> list:
        return [
            {"id": tool.id, "name": tool.name, "path": tool.path}
            for _category, tool in self.catalog.all_tools()
        ]

    def _robot_skins(self) -> dict:
        """屏内机器人造型，按平台分开存。

        老配置只有 `robot_skin` 一个值，读到时当作两家的共同默认，
        用户一旦在设置里分别挑过就用 `robot_skins`。
        """
        stored = self._ui_setting("robot_skins", None)
        if isinstance(stored, dict) and stored:
            return {str(key): art.robot_skin(value) for key, value in stored.items()}
        legacy = art.robot_skin(self._ui_setting("robot_skin", art.DEFAULT_SKIN))
        return {"default": legacy}

    def _shell_style(self) -> str:
        """外壳方案：监视器 / 麦金塔 / 红白电视 / 木纹电视。"""
        return art.shell_style(self._ui_setting("shell_style", art.DEFAULT_SHELL))

    def _ball_stays(self) -> bool:
        """悬浮球（小电脑与圆片）都是桌面常驻摆件：主窗口开着也留在桌面，
        点一下只会把工具箱叫到前台，不会收走。"""
        return True

    def show_ball(self) -> None:
        """把悬浮球放回桌面；已经在桌面上就只刷新内容，不重播出现动画。"""
        if not self._ball_enabled():
            return
        ball = self._ensure_ball()
        ball.setWindowTitle(self.catalog.app_name)
        ball.refresh()
        if not ball.isVisible():
            ball.appear()

    def hide_ball(self) -> None:
        if self._ball is not None and self._ball.isVisible():
            self._ball.fade_out()

    def _sync_ball(self) -> None:
        """设置里改了开关：按当前窗口是否可见决定球的去留。"""
        if self._ball is not None:
            self._ball.set_mini_mode(self._ball_mini_mode())
            self._ball.set_sprite_snapshot(self._sprite_snapshot_with_name())
            self._ball.set_sprite_preferences(
                quiet=self._sprite_quiet(), animation=self._sprite_animation()
            )
            self._ball.set_style(self._ball_style())
            self._ball.set_robot_skins(self._robot_skins())
            self._ball.set_shell_style(self._shell_style())
            self._ball.set_watching(self._watch_enabled())
            self._ball.set_scale(float(self._ui_setting("ball_scale", art.DEFAULT_SCALE)))
            self._ball.set_snap_enabled(bool(self._ui_setting("snap_to_edge", True)))
            self._ball.set_danmaku(bool(self._ui_setting("danmaku", True)))
            self._ball.set_idle_fps(int(self._ui_setting("idle_fps", 8)))
            self._ball.set_battery_saver(bool(self._ui_setting("battery_saver", True)))
            self._ball.set_always_on_top(bool(self._ui_setting("ball_always_on_top", True)))
            self._ball.set_idle_dim(bool(self._ui_setting("ball_idle_dim", False)))
        self._apply_ball_screen()
        if not self._ball_enabled():
            self.hide_ball()
        elif self._ball_stays():
            self.show_ball()
        elif self.isVisible() and not self.isMinimized():
            self.hide_ball()
        else:
            self.show_ball()

    def _apply_ball_screen(self) -> None:
        """「显示在：主屏右下」只在模式真正切换时落一次位。

        如果每次同步都挪，用户拖到别处后随便改一项设置都会把球弹回角落；
        但完全不挪又救不回"换显示器后球落在屏幕外"的情况——所以按模式变化触发。
        """
        mode = str(self._ui_setting("ball_screen", "last"))
        if self._ball is None:
            # 球还没建：先别记这个模式，等 _ensure_ball 里落位时再判一次
            return
        if mode == self._ball_screen_mode:
            return
        self._ball_screen_mode = mode
        if mode != "primary":
            return
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        self._ball.move(
            area.right() - self._ball.width() - 24,
            area.bottom() - self._ball.height() - 24,
        )
        self._remember_ball_pos(self._ball.pos())

    # ------------------------------------------------------------------
    # agent 监视
    # ------------------------------------------------------------------

    def _sync_agent_watch(self) -> None:
        if self._watch_enabled():
            # 手动指定的数据源路径（设置里「数据源路径」可配）；没配就 None，
            # 交给 AgentMonitor 自己探测（环境变量 → 进程 → 锚点目录）。
            projects_dir = self._ui_setting("workbuddy_dir", "") or None
            dsh_dir = self._ui_setting("harness_dir", "") or None
            new_projects = Path(projects_dir) if projects_dir else None
            new_dsh = Path(dsh_dir) if dsh_dir else None

            if self._agent_thread is not None and (
                getattr(self._agent_thread, "projects_dir", None) != new_projects
                or getattr(self._agent_thread, "dsh_dir", None) != new_dsh
            ):
                # 数据源路径变了：停掉旧线程，下面按新路径重建
                self._agent_thread.stop()
                self._agent_thread = None

            if self._agent_thread is None:
                thread = AgentWatchThread(
                    self.catalog.user_path.parent,
                    projects_dir=new_projects,
                    dsh_dir=new_dsh,
                    parent=self,
                )
                thread.snapshotReady.connect(self._on_agent_snapshot)
                thread.start()
                self._agent_thread = thread
        elif self._agent_thread is not None:
            self._agent_thread.stop()
            self._agent_thread = None
            self._agent_sessions = []
            if self._ball is not None:
                self._ball.set_sessions([])

    def _stop_agent_watch(self) -> None:
        """退出前收掉监视线程，避免 QThread 在运行中被析构。"""
        if self._agent_thread is not None:
            self._agent_thread.stop()
            self._agent_thread = None

    def _on_agent_snapshot(self, sessions: list) -> None:
        self._agent_sessions = list(sessions)
        try:
            self._agent_log.observe(self._agent_sessions)
        except Exception:
            pass  # 统计是附加能力，绝不能让它影响悬浮球/完成提醒
        self._note_done_alerts(self._agent_sessions)
        self._note_agent_sounds(self._agent_sessions)
        if self._ball is not None:
            self._ball.set_sessions(self._agent_sessions)

    # ------------------------------------------------------------------
    # 屏幕小精灵：吃工具箱内 Word 文件新增字数
    # ------------------------------------------------------------------

    def _daily_goal(self) -> int:
        return int(
            daily_goal_value(self._ui_setting("daily_goal", DEFAULT_DAILY_GOAL)) or 0
        )

    def _sync_sprite_watch(self) -> None:
        if self._ball_mini_mode() == "sprite":
            tools = self._sprite_tools()
            sig = tuple((item["id"], item["name"], item["path"]) for item in tools)
            goal = self._daily_goal()
            if self._sprite_thread is None:
                thread = SpriteWatchThread(
                    self.catalog.user_path.parent,
                    tools,
                    daily_goal=goal,
                    parent=self,
                )
                thread.snapshotReady.connect(self._on_sprite_snapshot)
                thread.interactionResult.connect(self._on_sprite_interaction_result)
                thread.start()
                self._sprite_thread = thread
            else:
                if sig != self._sprite_tools_sig:
                    self._sprite_thread.set_tools(tools)
                    self._sprite_thread.request_scan()
                if goal != self._sprite_daily_goal:
                    self._sprite_thread.set_daily_goal(goal)
            self._sprite_tools_sig = sig
            self._sprite_daily_goal = goal
            if not self._sprite_snapshot:
                self._sprite_snapshot = SpriteTracker(self._sprite_state_path()).snapshot(
                    daily_goal=goal
                )
                self._publish_sprite_snapshot()
        elif self._sprite_thread is not None:
            self._sprite_thread.stop()
            self._sprite_thread = None

    def _stop_sprite_watch(self) -> None:
        if self._sprite_thread is not None:
            self._sprite_thread.stop()
            self._sprite_thread = None

    def _on_sprite_snapshot(self, snapshot: dict) -> None:
        self._sprite_snapshot = dict(snapshot or {})
        self._publish_sprite_snapshot()

    def _publish_sprite_snapshot(self) -> None:
        snap = self._sprite_snapshot_with_name()
        if self._ball is not None:
            self._ball.set_sprite_snapshot(snap)
        if self._sprite_panel is not None:
            try:
                self._sprite_panel.update_snapshot(snap, self._sprite_name())
            except Exception:
                pass

    def _on_ball_mini_mode(self, mode: str) -> None:
        self._store_ui_settings({"mini_mode": "sprite" if mode == "sprite" else "agent"})
        self._sync_sprite_watch()
        self._sync_ball()

    def _on_ball_sprite_quiet(self, enabled: bool) -> None:
        self._store_ui_settings({"sprite_quiet": bool(enabled)})
        if self._ball is not None:
            self._ball.set_sprite_preferences(
                quiet=self._sprite_quiet(), animation=self._sprite_animation()
            )

    def _on_sprite_focus_requested(self, payload: str) -> None:
        """悬浮球快捷菜单里的专注操作，交给监视线程落盘。"""
        action = str(payload or "start")
        minutes: Optional[int] = None
        if action.startswith("start:"):
            try:
                minutes = int(action.split(":", 1)[1])
            except (TypeError, ValueError):
                minutes = 25
            action = "start"
        if self._sprite_thread is not None:
            self._sprite_thread.request_focus(action, minutes)
            return
        try:
            tracker = SpriteTracker(self._sprite_state_path())
            goal = self._daily_goal()
            if action == "start":
                result = tracker.start_focus(minutes or 25, daily_goal=goal)
            elif action == "pause":
                result = tracker.pause_focus(daily_goal=goal)
            elif action == "resume":
                result = tracker.resume_focus(daily_goal=goal)
            elif action == "finish":
                result = tracker.finish_focus(daily_goal=goal)
            else:
                result = tracker.cancel_focus(daily_goal=goal)
        except Exception:
            return
        self._on_sprite_interaction_result(f"focus_{action}", result)

    def _on_sprite_panel_focus(self, action: str, minutes: Optional[int] = None) -> None:
        if action == "start":
            self._on_sprite_focus_requested(f"start:{int(minutes or 25)}")
        else:
            self._on_sprite_focus_requested(str(action))

    def _on_sprite_interacted(self, action: str) -> None:
        """单击小精灵或面板按钮触发的互动，交给监视线程统一落盘。"""
        if self._sprite_thread is not None:
            self._sprite_thread.request_interaction(action)
            return
        try:
            result = SpriteTracker(self._sprite_state_path()).record_interaction(
                action, daily_goal=self._daily_goal()
            )
        except Exception:
            return
        self._on_sprite_interaction_result(action, result)

    def _on_sprite_equip(self, accessory_id: str) -> None:
        if self._sprite_thread is not None:
            self._sprite_thread.request_equip(accessory_id)
            return
        try:
            tracker = SpriteTracker(self._sprite_state_path())
            ok = tracker.equip_accessory(accessory_id)
            snapshot = tracker.snapshot(daily_goal=self._daily_goal())
        except Exception:
            ok = False
            snapshot = None
        self._on_sprite_interaction_result(
            "equip",
            {
                "ok": bool(ok),
                "snapshot": snapshot,
                "message": "已换上配饰" if ok else "这件配饰还没解锁",
            },
        )

    def _on_sprite_note(self, text: str) -> None:
        """日记页给今天的小精灵留一句话。"""
        if self._sprite_thread is not None:
            self._sprite_thread.request_note(text)
            return
        try:
            result = SpriteTracker(self._sprite_state_path()).record_user_note(
                text, daily_goal=self._daily_goal()
            )
        except Exception:
            return
        self._on_sprite_interaction_result("note", result)

    def _on_sprite_reply(self, text: str) -> None:
        """回复一封周信，让下一周的来信可以接上这段对话。"""
        if self._sprite_thread is not None:
            self._sprite_thread.request_reply(text)
            return
        try:
            result = SpriteTracker(self._sprite_state_path()).record_reply(
                text, daily_goal=self._daily_goal()
            )
        except Exception:
            return
        self._on_sprite_interaction_result("reply", result)

    def _on_sprite_open(self, path: str) -> None:
        """记录从工具箱打开的 Word 文档，用于“打开昨天的文档”每日小任务。"""
        path = str(path or "").strip()
        if not path:
            return
        if self._sprite_thread is not None:
            self._sprite_thread.request_open(path)
            return
        try:
            result = SpriteTracker(self._sprite_state_path()).record_open(
                path, daily_goal=self._daily_goal()
            )
        except Exception:
            return
        self._on_sprite_interaction_result("open", result)

    def _on_sprite_interaction_result(self, action: str, result: object) -> None:
        result = result if isinstance(result, dict) else {}
        ok = bool(result.get("ok", True))
        previous_task = self._sprite_snapshot.get("daily_task") or {}
        snapshot = result.get("snapshot")
        if ok and isinstance(snapshot, dict):
            self._sprite_snapshot = dict(snapshot)
            self._publish_sprite_snapshot()
        quiet = self._sprite_quiet()
        message = str(result.get("message") or "")
        if not message:
            if action == "equip":
                message = "已换上配饰" if ok else "这件配饰还没解锁"
            elif action.startswith("focus_"):
                message = "专注状态已更新" if ok else "专注操作没成功"
            elif action == "note":
                message = "留好啦，明天它会认真读到这句话。" if ok else "这句话没送到日记里"
            elif action == "reply":
                message = "回信收好啦，下一封来信里它会回应你。" if ok else "回信没送出去"
            elif action == "open":
                message = "记下这次打开了。" if ok else "这次打开没记上"
            else:
                message = INTERACTION_LABELS.get(action, "互动") + ("完成" if ok else "没成功")
        newly_done = bool((snapshot or {}).get("daily_task", {}).get("done")) if isinstance(
            snapshot, dict
        ) else False
        newly_done = newly_done and not bool(previous_task.get("done"))
        if self._ball is not None and not quiet:
            if ok:
                if action in INTERACTION_LABELS:
                    self._ball.play_sprite_event(action)
                elif action == "focus_start":
                    self._ball.play_sprite_event("focus")
                elif action == "focus_finish" and result.get("completed"):
                    self._ball.play_sprite_event("celebrate")
                if newly_done:
                    self._ball.play_sprite_event("daily_task")
                    message = message or "每日小任务完成啦，彩蛋已经写进今天的日记～"
            # 冷却、空留言等也算一次回应，用台词气泡而不是只有一条报错提示。
            if message:
                self._ball.set_sprite_speech(message, 4.5)
        if quiet:
            return
        try:
            self.toast.show_message(message, ok)
        except Exception:
            pass

    def _open_sprite_panel(self) -> None:
        snap = self._sprite_snapshot_with_name()
        if self._sprite_panel is None:
            self._sprite_panel = SpritePanel(
                snap,
                self._sprite_name(),
                on_open_toolbox=self._activate_window,
                on_reset=self._reset_sprite_growth,
                on_rename=self._rename_sprite,
                on_interact=self._on_sprite_interacted,
                on_equip=self._on_sprite_equip,
                on_focus=self._on_sprite_panel_focus,
                on_export_card=self._on_sprite_export_card,
                on_note=self._on_sprite_note,
                on_reply=self._on_sprite_reply,
                parent=self,
            )
        else:
            self._sprite_panel.update_snapshot(snap, self._sprite_name())
        self._sprite_panel.show()
        self._sprite_panel.raise_()
        self._sprite_panel.activateWindow()

    def _on_sprite_export_card(self, kind: str, payload: object = None) -> None:
        """导出成长卡或日记明信片到 PNG，文件选择交给用户。"""
        if kind == "growth":
            suggested = f"{self._sprite_name()}-成长卡.png"
            image = growth_card_image(self._sprite_snapshot_with_name(), self._sprite_name())
        elif kind == "medals":
            suggested = f"{self._sprite_name()}-徽章收藏画片.png"
            image = medal_collection_image(
                self._sprite_snapshot_with_name().get("achievements") or [],
                self._sprite_name(),
            )
        elif kind == "postcard" and isinstance(payload, dict):
            title = str(payload.get("title") or "小精灵明信片")
            suggested = f"{title}-明信片.png"
            image = postcard_image(payload, self._sprite_name())
        else:
            return
        path, _selected = QFileDialog.getSaveFileName(
            self,
            "导出图片",
            str(Path.home() / suggested),
            "PNG 图片 (*.png)",
        )
        if not path:
            return
        target = Path(path)
        if target.suffix.lower() != ".png":
            target = target.with_suffix(".png")
        ok = save_image(image, target)
        toast = getattr(self, "toast", None)
        if toast is not None:
            toast.show_message(
                f"已导出到 {target.name}" if ok else "导出失败，请换个位置再试",
                ok,
            )

    def _rename_sprite(self, name: str) -> None:
        """面板顶部改名后立即保存，并同步到小电脑屏幕、气泡与面板。"""
        cleaned = str(name or "").strip()[:16] or "小精灵"
        if cleaned == self._sprite_name():
            return
        self._store_ui_settings({"sprite_name": cleaned})
        self._publish_sprite_snapshot()

    def _reset_sprite_growth(self) -> None:
        reset_progress_file(self._sprite_state_path())
        self._sprite_snapshot = SpriteTracker(self._sprite_state_path()).snapshot()
        self._publish_sprite_snapshot()
        if self._sprite_thread is not None:
            self._sprite_thread.request_scan()
        self.toast.show_message("小精灵成长已重置，将从当前字数重新开始", True)

    def _note_sprite_activity(self, tool) -> None:
        try:
            path = resolve_launch_path(tool.path) or tool.path
            if Path(path).suffix.lower() not in WORD_SUFFIXES:
                return
            self._on_sprite_open(path)
            if self._sprite_thread is not None:
                self._sprite_thread.note_activity(time.time() + ACTIVITY_WINDOW_SECONDS)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 音效：完成 / 催促 / 开工
    # ------------------------------------------------------------------

    def _sound_enabled(self) -> bool:
        return bool(self._ui_setting("agent_sound", True))

    # 事件 → (设置键, 默认值)：总开关之外，每个音还能单独关
    EVENT_SWITCH = {
        "chime": ("sound_done", True),
        "chord": ("sound_done", True),
        "knocks": ("sound_nudge", True),
        "tap": ("sound_tap", False),
    }

    def _sound_volume(self) -> str:
        volume = str(self._ui_setting("sound_volume", "normal"))
        return volume if volume in ("soft", "normal") else "normal"

    def _night_quiet(self) -> bool:
        """夜间静音：22:00–08:00 一声不响。默认开，因为半夜"咣"一声很吓人。"""
        if not bool(self._ui_setting("sound_night", True)):
            return False
        hour = datetime.now().hour
        return hour >= 22 or hour < 8

    def _play_sound(self, event: str, force: bool = False) -> bool:
        """唯一的出口：总开关、子开关、夜间静音、音量档都在这里定。

        `force=True`（设置页试听）绕过全部开关与夜间静音——用户点试听却听不到，
        只会以为功能坏了。音量档仍然生效，否则试听就失去意义。
        """
        if not self._sound_enabled():
            return False
        if not force:
            if self._night_quiet():
                return False
            switch, default = self.EVENT_SWITCH.get(event, ("", True))
            if switch and not bool(self._ui_setting(switch, default)):
                return False
        self._sound.set_volume(self._sound_volume())
        return self._sound.play(event, force=force)

    def preview_sound(self, event: str) -> None:
        """设置页的试听：绕过节流与夜间静音，让用户听到真实音量。"""
        self._play_sound(event, force=True)

    def _note_agent_sounds(self, sessions: list) -> None:
        """状态跃迁 → 音效（完成音不在这里，见 _note_done_alerts）。

        刻意不给「思考中」配音：思考是过程不是事件，给过程配音等于给心跳配音，
        听半小时就会想去把它关掉。
        """
        if not self._sound_enabled():
            self._agent_states = {s.id: s.state.value for s in sessions}
            return

        now = time.time()
        foreground = self.isActiveWindow()
        for session in sessions:
            previous = self._agent_states.get(session.id)
            current = session.state.value

            if previous is not None and previous != current and current == "working":
                # 从静止转为动起来才算"开工"；思考↔工具 这种来回切不算
                self._nudged.discard(session.id)
                if previous in ("idle", "waiting", "offline") and bool(
                    self._ui_setting("sound_tap", False)
                ):
                    self._play_sound("tap")

            # 催：干完 40 秒还没人理，而且人不在这个窗口前（在的话屏幕已经说明一切）
            if (
                current == "waiting"
                and session.done_at
                and session.id not in self._nudged
                and not foreground
                and bool(self._ui_setting("sound_nudge", True))
            ):
                age = now - session.done_at
                if 40.0 <= age < 75.0:
                    self._nudged.add(session.id)
                    self._play_sound("knocks")

            self._agent_states[session.id] = current

        # 会话退出后清掉它的记录，别让 dict 无限长
        alive = {session.id for session in sessions}
        if len(self._agent_states) > len(alive):
            self._agent_states = {
                key: value for key, value in self._agent_states.items() if key in alive
            }
            self._nudged &= alive

    def _note_done_alerts(self, sessions: list) -> None:
        """有会话刚干完：闪一下任务栏，工具箱开着就再补一条 toast。

        小电脑没开、或者被窗口挡住时，"完成"仍然要能被感知到——
        这是一条与屏内横幅并行的第二条通道。
        """
        fresh = []
        for session in sessions:
            stamp = session.done_at or 0.0
            if stamp and stamp > self._done_seen.get(session.id, 0.0):
                self._done_seen[session.id] = stamp
                fresh.append(session)
        # 记的是"已经提示过的完成时刻"，不按期清理：按存活集清会让同一个会话
        # 短暂掉出快照后，把同一笔完成再提示一遍。数量上限够大，只防长跑膨胀
        if len(self._done_seen) > 128:
            for key in sorted(self._done_seen, key=self._done_seen.get)[:64]:
                self._done_seen.pop(key, None)
        if not self._done_primed:
            self._done_primed = True
            return
        if not fresh:
            return
        # 一次完成是句号，几个一起完成是和弦——不给每个都放一遍
        self._play_sound("chord" if len(fresh) > 1 else "chime")
        if not self.isActiveWindow():
            QApplication.alert(self, 2500)
        if self.isVisible() and not self.isMinimized():
            self.toast.show_message(f"{fresh[0].display_title} · 已完成", True)

    def _on_ball_scale(self, scale: float) -> None:
        self._store_ui_settings({"ball_scale": round(float(scale), 2)})

    def _on_ball_style(self, style: str) -> None:
        self._store_ui_settings({"ball_style": style if style in ("crt", "orb") else "crt"})

    def _on_ball_watch(self, watched: bool) -> None:
        """右键关掉监视：立刻停线程，并退回圆片（小电脑没内容可显示）。"""
        self._store_ui_settings({"watch_agents": bool(watched)})
        self._sync_agent_watch()
        self._sync_ball()

    def _on_ball_snap(self, enabled: bool) -> None:
        self._store_ui_settings({"snap_to_edge": bool(enabled)})

    def _on_ball_danmaku(self, enabled: bool) -> None:
        self._store_ui_settings({"danmaku": bool(enabled)})

    def _on_session_activated(self, session_id: str) -> None:
        """点机器人：把那个会话的宿主叫到前台，实在叫不动就给出信息。"""
        session = next((s for s in self._agent_sessions if s.id == session_id), None)
        if session is None:
            return
        if focus_session(session):
            if not self._ball_stays():
                self.hide_ball()
            return
        if session.provider.value == "workbuddy":
            # 找不到 WorkBuddy 的窗口时才退回工具箱本体
            if not self._ball_stays():
                self.hide_ball()
            self._activate_window()
            self.toast.show_message(f"{session.display_title} · 已回到工具箱", True)
            return
        QApplication.clipboard().setText(f"{session.title}\n{session.path}")
        self.toast.show_message("已复制会话信息（没找到它的窗口）", False)


    def _summon_from_ball(self) -> None:
        """点小电脑＝把工具箱叫出来。小电脑是桌面摆件，不跟着收走。

        设置里可以把"单击机身"改成直接进天气页——钓鱼彩蛋的常客会想要这条捷径。
        """
        if str(self._ui_setting("ball_click_action", "toolbox")) == "weather":
            self._show_weather_from_ball()
            return
        self._activate_window()

    def _show_weather_from_ball(self) -> None:
        """下档（天气详情）点小电脑屏幕＝唤出工具箱并直接切到天气页。"""
        self._activate_window()
        self._show_weather()

    def _show_hydration_from_ball(self) -> None:
        """水屏点小电脑屏幕＝唤出工具箱并直接切到喝水页。"""
        self._activate_window()
        self._show_hydration()

    def _hide_ball_from_menu(self) -> None:
        self._store_ui_settings({"floating_ball": False})
        self.hide_ball()
        self.toast.show_message("悬浮球已隐藏 · 可在设置中重新打开", True)

    def _remember_ball_pos(self, pos: QPoint) -> None:
        self._store_ui_settings({"ball_pos": [pos.x(), pos.y()]})

    def _about_to_quit_tracker(self) -> None:
        if not self._skip_save_on_quit:
            self.tracker.flush()

    def _about_to_quit_agent_log(self) -> None:
        if not self._skip_save_on_quit:
            self._agent_log.flush()

    def _about_to_quit_clipboard(self) -> None:
        if not self._skip_save_on_quit:
            self._shutdown_clipboard()

    def _backup_status_text(self) -> str:
        data_dir = self.catalog.user_path.parent
        backups = list_backups(data_dir)
        if not backups:
            return "还没有备份。建议先做一份备份，再继续折腾。"
        latest = backups[0]
        try:
            size_kb = latest.stat().st_size / 1024.0
            stamp = datetime.fromtimestamp(latest.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        except OSError:
            size_kb, stamp = 0.0, ""
        kind = "自动备份" if latest.name.startswith("auto-") else "备份"
        return f"最近{kind}：{latest.name} · {stamp} · {size_kb:.1f} KB（共 {len(backups)} 份）"

    def _backup_data(self, include_clipboard: bool = False):
        data_dir = self.catalog.user_path.parent
        suggested_dir = backup_dir(data_dir)
        try:
            suggested_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        stamp = datetime.now().strftime("%Y%m%d-%H%M")
        suggested = suggested_dir / f"黄拉丁工具箱-{stamp}.hlbackup"
        path, _selected = QFileDialog.getSaveFileName(
            self,
            "导出备份",
            str(suggested),
            "黄拉丁工具箱备份 (*.hlbackup)",
        )
        if not path:
            return None
        try:
            info = export_backup(data_dir, Path(path), include_clipboard=bool(include_clipboard))
        except BackupError as exc:
            return False, f"备份失败：{exc}"
        except Exception as exc:
            return False, f"备份失败：{exc}"
        size_kb = info.total_bytes / 1024.0
        return True, f"已备份到 {info.path.name}（{size_kb:.1f} KB，{len(info.files)} 个文件）"

    def _import_backup(self):
        data_dir = self.catalog.user_path.parent
        folder = backup_dir(data_dir)
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        path, _selected = QFileDialog.getOpenFileName(
            self,
            "选择备份文件",
            str(folder),
            "黄拉丁工具箱备份 (*.hlbackup)",
        )
        if not path:
            return None
        try:
            info = inspect_backup(Path(path))
        except BackupError as exc:
            return False, f"无法读取备份：{exc}", False
        confirm = BackupImportDialog(info, self)
        if confirm.exec() != QDialog.Accepted:
            return None
        # 小精灵扫描线程会写 sprite.json；先等它停下，再由 import_backup 持同一把
        # 共享锁写入，避免导入刚完成就被后台的旧快照覆盖。
        sprite_thread = self._sprite_thread
        if sprite_thread is not None:
            sprite_thread.stop()
            if sprite_thread.isRunning():
                return False, "小精灵后台任务还没有停下，本次没有导入；请稍后再试。", False
            self._sprite_thread = None
        try:
            result = import_backup(
                data_dir,
                Path(path),
                mode=confirm.mode,
                restore_clipboard=confirm.restore_clipboard,
            )
        except BackupError as exc:
            self._sync_sprite_watch()
            return False, f"导入失败：{exc}", False
        except Exception as exc:
            self._sync_sprite_watch()
            return False, f"导入失败：{exc}", False
        self._skip_save_on_quit = True
        self._restart_requested = True
        mode_text = "覆盖导入" if result.mode == "overwrite" else "合并导入"
        return (
            True,
            f"已{mode_text} {len(result.restored)} 个文件，正在重新打开工具箱…",
            True,
        )

    def _open_backups_dir(self) -> None:
        data_dir = self.catalog.user_path.parent
        folder = backup_dir(data_dir)
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _settings_stats(self) -> dict:
        """数据页的统计摘要；只在用户第一次打开「数据」页时才调用。"""
        report = self.catalog.activity_report("all")
        return {
            "launches": report.launches,
            "tools_used": report.tools_used,
            "seconds": report.seconds,
        }

    def open_app_settings(self) -> None:
        """设置面板：外观、交互、活动记录与清单，改动即时生效。"""
        # 打开面板前顺一次启动路径：整个文件夹被搬走时命令行会失效，
        # 这时状态行写的是"将自动修正"——那就真的修，别让文案空承诺
        autostart.repair_command()
        boot_state = autostart.read_state()
        dialog = AppSettingsDialog(
            self.catalog.app_name,
            self.catalog.subtitle,
            ui=self._ui_settings(),
            # 设置分页懒构建；统计与备份状态等真正点开「数据」页再查询，
            # 打开面板只同步读一次很轻的注册表状态。
            stats_provider=self._settings_stats,
            on_clear_activity=self._clear_activity,
            parent=self,
            autostart={
                "enabled": bool(boot_state["enabled"]),
                "summary": autostart.status_text(boot_state),
            },
            on_autostart_change=self._toggle_autostart,
            on_preview_sound=self.preview_sound,
            hydration=self._hydration_for_settings(),
            on_water_record=self._record_drink,
            on_backup=self._backup_data,
            on_import_backup=self._import_backup,
            on_open_backups=self._open_backups_dir,
            backup_status_provider=self._backup_status_text,
            update_manager=self._update_manager,
        )
        dialog.set_clip_clear_callback(self._clear_clipboard_history)
        dialog.updateInstallRequested.connect(self._install_update_from_settings)
        # 面板里每改一项就地预览：桌面上的小电脑当场上色/换壳/改大小
        self._settings_dialog = dialog
        dialog.liveChanged.connect(self._on_settings_preview)
        outcome = dialog.exec()
        self._settings_dialog = None
        if self._self_update_installing:
            return
        if dialog.import_restart_requested:
            # 导入回调已经写好数据，这里直接退出；旧内存状态绝不会在退出时覆盖它
            self._skip_save_on_quit = True
            self._restart_requested = True
            self._quit_app()
            return
        if dialog.reset_requested:
            answer = QMessageBox.question(
                self,
                "恢复默认清单",
                "这会删除所有自定义分类与工具，确定继续吗？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer == QMessageBox.Yes:
                self.catalog.reset_to_default()
                self.current_category_id = (
                    self.catalog.categories[0].id if self.catalog.categories else ""
                )
                self.brand_title.setText(self.catalog.app_name)
                self.brand_subtitle.setText(self.catalog.subtitle)
                self.setWindowTitle(self.catalog.app_name)
                self._rebuild_sidebar()
                self._render_current_view()
                self.toast.show_message("已恢复默认清单", True)
            return
        if outcome != AppSettingsDialog.Accepted:
            # 取消：面板里试过的外观已经预览在桌面上了，退回保存过的那一套
            self.restore_ui_settings()
            return
        self.apply_ui_settings(dialog.result())

    def apply_ui_settings(
        self, values: dict, persist: bool = True, notify: bool = True
    ) -> None:
        """套用设置面板的返回值。

        `persist=False` 时不写 state.json、不弹「已保存」——面板里每改一项就调一次，
        桌面上的小电脑当场跟着换（原来要按确定才生效，等于没有预览）。
        """
        name = str(values.get("name") or self.catalog.app_name)
        subtitle = str(values.get("subtitle") or self.catalog.subtitle)
        self.catalog.app_name = name
        self.catalog.subtitle = subtitle

        skins = values.get("robot_skins")
        if not isinstance(skins, dict) or not skins:
            legacy = art.robot_skin(values.get("robot_skin", art.DEFAULT_SKIN))
            skins = {"default": legacy}
        skins = {str(key): art.robot_skin(value) for key, value in skins.items()}

        payload = {
            "light_theme": values.get("light_theme") if values.get("light_theme") in ("light", "cream") else "light",
            "dark_theme": values.get("dark_theme") if values.get("dark_theme") in ("dark", "retro") else "dark",
            "theme_mode": values.get("theme_mode")
            if values.get("theme_mode") in ("system", "light", "dark")
            else ("dark" if values.get("dark") else "light"),
            "dark": bool(values.get("dark", False)),
            "font_size": values.get("font_size", "normal")
            if values.get("font_size") in ("compact", "normal", "large")
            else "normal",
            "tool_view": "list" if values.get("tool_view") == "list" else "grid",
            "card_size": values.get("card_size", "medium")
            if values.get("card_size") in ("small", "medium", "large")
            else "medium",
            "logo": values.get("logo", "default"),
            "show_tips": bool(values.get("show_tips", True)),
            "hide_after_launch": bool(values.get("hide_after_launch", False)),
            "close_to_tray": bool(values.get("close_to_tray", True)),
            "confirm_quit": bool(values.get("confirm_quit", True)),
            "floating_ball": bool(values.get("floating_ball", True)),
            "start_view": values.get("start_view", "window")
            if values.get("start_view") in ("window", "ball", "tray")
            else "window",
            "start_delay": _delay_setting(values.get("start_delay", 0)),
            "ball_always_on_top": bool(values.get("ball_always_on_top", True)),
            "ball_idle_dim": bool(values.get("ball_idle_dim", False)),
            "ball_click_action": "weather"
            if values.get("ball_click_action") == "weather"
            else "toolbox",
            "ball_screen": "primary" if values.get("ball_screen") == "primary" else "last",
            "weather_interval": _interval_setting(values.get("weather_interval", 30)),
            "ball_style": values.get("ball_style", "crt"),
            "mini_mode": "sprite"
            if values.get("mini_mode", self._ui_setting("mini_mode", "agent")) == "sprite"
            else "agent",
            "sprite_name": (
                str(values.get("sprite_name", self._ui_setting("sprite_name", "小精灵")) or "")
                .strip()[:16]
                or "小精灵"
            ),
            "sprite_quiet": bool(values.get("sprite_quiet", self._ui_setting("sprite_quiet", False))),
            "sprite_animation": (
                values.get("sprite_animation", self._ui_setting("sprite_animation", "normal"))
                if values.get("sprite_animation", self._ui_setting("sprite_animation", "normal"))
                in ("calm", "normal", "lively")
                else "normal"
            ),
            "daily_goal": int(
                daily_goal_value(
                    values.get("daily_goal", self._ui_setting("daily_goal", DEFAULT_DAILY_GOAL))
                )
            ),
            "shell_style": art.shell_style(values.get("shell_style", art.DEFAULT_SHELL)),
            "robot_skins": skins,
            "ball_scale": float(values.get("ball_scale", art.DEFAULT_SCALE)),
            "watch_agents": bool(values.get("watch_agents", True)),
            "snap_to_edge": bool(values.get("snap_to_edge", True)),
            "danmaku": bool(values.get("danmaku", True)),
            "idle_fps": int(values.get("idle_fps", 8)) if int(values.get("idle_fps", 8)) in (8, 12, 24) else 8,
            "battery_saver": bool(values.get("battery_saver", True)),
            "agent_sound": bool(values.get("agent_sound", True)),
            "sound_done": bool(values.get("sound_done", True)),
            "sound_nudge": bool(values.get("sound_nudge", True)),
            "sound_tap": bool(values.get("sound_tap", False)),
            "sound_night": bool(values.get("sound_night", True)),
            "sound_volume": "soft"
            if str(values.get("sound_volume", "normal")) == "soft"
            else "normal",
            "workbuddy_dir": str(values.get("workbuddy_dir") or "").strip(),
            "harness_dir": str(values.get("harness_dir") or "").strip(),
            "clip_enabled": bool(values.get("clip_enabled", True)),
            "clip_hotkey": str(values.get("clip_hotkey") or "alt+`").strip(),
            "clip_max_items": int(values.get("clip_max_items", 100)),
            "clip_exclude_apps": str(values.get("clip_exclude_apps") or "").strip(),
            "clip_clear_on_exit": bool(values.get("clip_clear_on_exit", False)),
            "clip_images": bool(values.get("clip_images", False)),
            "clip_image_max_kb": clamp_image_max_kb(
                values.get("clip_image_max_kb", DEFAULT_IMAGE_MAX_KB)
            ),
            "otp_enabled": bool(values.get("otp_enabled", True)),
            "otp_hotkey": str(values.get("otp_hotkey") or "ctrl+alt+c").strip() or "ctrl+alt+c",
            "weekly_enabled": bool(values.get("weekly_enabled", True)),
        }
        # 先把全局主题状态对齐，再刷样式表：否则设置里选深色要等下次启动才生效
        Theme.set_pair(
            payload["light_theme"],
            payload["dark_theme"],
            dark=payload["dark"],
            theme_mode=payload["theme_mode"],
        )
        Theme.set_font_size(payload["font_size"])
        Theme.logo = payload["logo"]
        if persist:
            # 存盘这份就是新基准：预览覆盖没用了，清掉免得下次读到旧值
            self._ui_preview = None
            self._store_ui_settings(payload)
        # 喝水设置由 tracker 自己持久化，不塞进 state.json 的 ui 白名单
        if any(k in values for k in ("water_enabled", "interval_min", "amount_ml", "goal_ml")):
            self.hydration.configure(
                enabled=bool(values.get("water_enabled", self.hydration.enabled)),
                interval_min=values.get("interval_min", self.hydration.interval_min),
                amount_ml=values.get("amount_ml", self.hydration.amount_ml),
                goal_ml=values.get("goal_ml", self.hydration.goal_ml),
            )
            self._setup_water_timer()

        self.brand_title.setText(name)
        self.brand_subtitle.setText(subtitle)
        self.setWindowTitle(name)
        set_card_tips_enabled(payload["show_tips"])
        self._sound.set_volume(payload["sound_volume"])
        self._apply_theme()
        self._sync_agent_watch()  # 监视开关先定，外观才知道该显示什么
        self._sync_sprite_watch()
        self._sync_ball()  # 悬浮球开关立即生效
        self._setup_weather_timer()  # 刷新间隔改了要按新节拍重排
        self._apply_clip_settings(values)
        self._apply_otp_settings(values)
        weekly_now = bool(payload["weekly_enabled"])
        if persist:
            # 预览和取消不改运行态；只有真正存盘的开关变化才重启捕获窗口。
            if weekly_now and not self._weekly_was_enabled:
                # 关闭期间没记日汇总；重新打开从今天起算，不把空白周伪装成没有活动。
                self._weekly_store.restart_tracking(tracker=SpriteTracker(self._sprite_state_path()))
            self._weekly_was_enabled = weekly_now
        self._refresh_weekly_badge()
        if notify:
            self.toast.show_message("设置已保存", True)

    def _toggle_autostart(self, enabled: bool) -> dict:
        """写 / 删开机自启项，并把注册表里的真实结果交回设置面板。

        "开"不等于"会启动"：被任务管理器禁用时 Run 键还在，批准记录是禁用。
        我们不偷偷去改那条记录（那是越权替用户做主），只把真相摆出来——
        开关宁可弹回去，也不能显示一个不会兑现的"已开启"。
        """
        if not autostart.is_supported():
            state = autostart.read_state()
            return {"ok": False, "enabled": False, "summary": autostart.status_text(state)}
        ok, message = autostart.enable() if enabled else autostart.disable()
        state = autostart.read_state()
        if not ok:
            summary = f"没能{'开启' if enabled else '关闭'}：{message}"
        elif enabled and state["registered"] and state["approved"] is False:
            summary = "启动项已写入，但它在任务管理器里仍被禁用——请到「任务管理器 → 启动应用」里启用它"
        else:
            summary = autostart.status_text(state)
        return {"ok": ok, "enabled": bool(state["enabled"]), "summary": summary}

    def _on_settings_preview(self, values: dict) -> None:
        """设置面板的实时预览入口：保留表单位置，只刷新相关外观。"""
        self.preview_ui_settings(values)
        if any(k in values for k in ("light_theme", "dark_theme", "theme_mode", "dark", "font_size")) and self._settings_dialog is not None:
            self._settings_dialog.refresh_theme()

    def restore_ui_settings(self) -> None:
        """面板取消：丢掉预览覆盖层，界面退回保存过的那套（主题也会退回来）。"""
        self._ui_preview = None
        merged = {"name": self.catalog.app_name, "subtitle": self.catalog.subtitle}
        merged.update(self._ui_settings())
        self.apply_ui_settings(merged, persist=False, notify=False)

    def preview_ui_settings(self, values: dict) -> None:
        """设置面板里的改动立刻落到桌面：只改运行态，不写盘、不弹 toast。

        改动先进 `_ui_preview` 覆盖层——`_shell_style()` 这些读的都是"已存盘"那份，
        光把值传给 apply 是没用的：不写盘就等于没改（实时预览失效的真实原因）。
        面板取消时清空覆盖层，界面自动退回保存过的那套。
        """
        pending = dict(self._ui_preview or {})
        pending.update(values)
        self._ui_preview = pending or None
        merged = {"name": self.catalog.app_name, "subtitle": self.catalog.subtitle}
        merged.update(self._ui_settings())
        self.apply_ui_settings(merged, persist=False, notify=False)

    def open_about(self) -> None:
        if self._update_manager is None:
            self.toast.show_message("更新模块暂不可用，请稍后重试", False)
            return
        dialog = SelfUpdateDialog(
            self._update_manager,
            app_name=self.catalog.app_name,
            parent=self,
        )
        dialog.installRequested.connect(self._install_update_from_dialog)
        self._update_dialog = dialog
        try:
            dialog.exec()
        finally:
            if self._update_dialog is dialog:
                self._update_dialog = None

    def _quit_for_update(self, installer: str) -> None:
        """安装器已由其更新面板校验并安排启动；这里只处理用户的正常退出。"""
        if self._update_dialog is not None:
            self._update_dialog.stop_for_update()
        self._quit_app()

    def _on_self_update_state(self, state: object) -> None:
        snapshot = dict(state or {})
        info = snapshot.get("info")
        self._update_info = info if isinstance(info, UpdateInfo) else None
        self._set_update_badge(bool(self._update_info and self._update_info.has_update))
        result = snapshot.get("install_result")
        if isinstance(result, dict) and result.get("status") in {
            "installed", "rolled_back", "failed", "rollback_failed"
        }:
            job_id = str(result.get("job_id") or "")
            marker = job_id or repr(sorted(result.items()))
            if marker != self._reported_update_result_job:
                self._reported_update_result_job = marker
                status = str(result.get("status"))
                if status == "installed":
                    version = str(result.get("new_version") or "")
                    self.toast.show_message(f"已更新到 v{version}" if version else "更新已安装", True)
                elif status == "rolled_back":
                    self.toast.show_message("新版启动自检未通过，已自动回滚到原版本", False)
                elif status == "rollback_failed":
                    self.toast.show_message(str(result.get("message") or "更新失败且自动回滚未完成，请重新安装"), False)
                else:
                    self.toast.show_message(str(result.get("message") or "上次更新安装失败，当前版本不受影响"), False)

    def _check_update_background(self) -> None:
        if self._health_check:
            return
        manager = self._update_manager
        if manager is None:
            return
        if not self._self_update_started:
            self._self_update_started = True
            try:
                manager.recover_on_boot()
            except Exception as exc:
                print(f"更新恢复失败：{exc}", file=sys.stderr)
            timer = QTimer(self)
            timer.setInterval(30 * 60 * 1000)
            timer.timeout.connect(self._periodic_update_check)
            timer.start()
            self._update_timer = timer

    def _periodic_update_check(self) -> None:
        if self._health_check or self._update_manager is None:
            return
        try:
            if self._update_manager.should_auto_check():
                self._update_manager.start_check()
        except Exception as exc:
            print(f"自动检查更新失败：{exc}", file=sys.stderr)

    def _set_update_badge(self, visible: bool) -> None:
        button = self.title_bar.about_button
        button.set_badge(visible)
        latest = getattr(self._update_info, "latest", "") if visible and self._update_info else ""
        button.setToolTip(f"关于 · 发现新版本 v{latest}" if latest else "关于")

    def _clear_update_badge(self) -> None:
        self._set_update_badge(False)

    def _focus_in_progress(self) -> bool:
        previous = self._sprite_snapshot.get("focus") if isinstance(self._sprite_snapshot, dict) else None
        previous_active = bool(isinstance(previous, dict) and previous.get("active"))
        try:
            tracker = SpriteTracker(self._sprite_state_path())
            now = time.time()
            due = tracker.finish_due_focus(now=now, daily_goal=self._daily_goal())
            if isinstance(due, dict):
                # 场景调度在专注时段内先查这里，到时会顺手把遗留专注正常收尾。
                self._on_sprite_interaction_result("focus_finish", due)
                snapshot = due.get("snapshot")
            else:
                snapshot = tracker.snapshot(now=now, daily_goal=self._daily_goal())
            focus = snapshot.get("focus") if isinstance(snapshot, dict) else None
            active = bool(isinstance(focus, dict) and focus.get("active"))
            if isinstance(snapshot, dict) and active != previous_active:
                self._sprite_snapshot = dict(snapshot)
                self._publish_sprite_snapshot()
            return active
        except Exception:
            # 读取/收尾失败时不凭空认定忙碌，也不让后续场景调度本身崩溃。
            return previous_active

    def _install_update_from_settings(self, relaunch: bool) -> None:
        self._request_self_update_install(bool(relaunch))

    def _install_update_from_dialog(self, relaunch: bool) -> None:
        if self._request_self_update_install(bool(relaunch)):
            if self._update_dialog is not None:
                self._update_dialog.accept()

    def _confirm_self_update(self, relaunch: bool) -> bool:
        manager = self._update_manager
        if manager is None:
            return False
        info = (manager.state or {}).get("info")
        latest = str(getattr(info, "latest", "") or manager.current_version)
        action = "重启并安装" if relaunch else "退出并安装"
        text = (
            f"新版本 v{latest} 已通过签名和文件校验。\n\n"
            f"现在{action}吗？程序会先保存当前状态，再关闭并替换自己的 EXE。\n"
            "更新不会改动写作内容、工具清单或设置。"
        )
        answer = QMessageBox.question(
            self,
            "安装更新",
            text,
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        return answer == QMessageBox.Yes

    def _request_self_update_install(self, relaunch: bool) -> bool:
        if self._health_check or self._update_manager is None:
            return False
        manager = self._update_manager
        if not manager.can_install:
            self.toast.show_message("当前没有可安装的已校验更新", False)
            return False
        if self._focus_in_progress():
            manager.start_install(relaunch=relaunch, focus_active=True, manual=True)
            self.toast.show_message("专注计时进行中，本次不安装更新；请结束专注后再试", False)
            return False
        if not self._confirm_self_update(relaunch):
            return False
        try:
            started = manager.start_install(relaunch=relaunch, focus_active=False, manual=True)
        except Exception as exc:
            print(f"安装更新失败：{exc}", file=sys.stderr)
            return False
        if not started:
            return False
        self._self_update_installing = True
        self._quit_app()
        return True

    def _maybe_auto_install_on_exit(self) -> bool:
        """正常退出前尝试安装已验证的新版；专注中、自检进程和导入重启都不触发。"""
        if self._update_exit_attempted:
            return False
        self._update_exit_attempted = True
        manager = self._update_manager
        if self._health_check or self._restart_requested or manager is None:
            return False
        if not manager.can_install:
            return False
        try:
            return bool(
                manager.start_install(
                    relaunch=False,
                    focus_active=self._focus_in_progress(),
                    manual=False,
                )
            )
        except Exception as exc:
            print(f"退出时安装更新失败：{exc}", file=sys.stderr)
            return False

    def _shutdown_update_manager(self) -> None:
        """进程退出时叫停仍在跑的下载/检查线程，避免留下半截临时文件。"""
        manager = self._update_manager
        if manager is not None:
            try:
                manager.shutdown()
            except Exception:
                pass

    # ------------------------------------------------------------------
    # 设置存取
    # ------------------------------------------------------------------

    def _ui_settings(self) -> dict:
        """当前生效的设置：存盘那份叠上预览覆盖（面板里刚改、还没保存的）。"""
        merged = dict(self.catalog.ui)
        if self._ui_preview:
            merged.update(self._ui_preview)
        return merged

    def _ui_setting(self, key: str, default):
        if self._ui_preview and key in self._ui_preview:
            return self._ui_preview[key]
        return self.catalog.ui.get(key, default)

    def _store_ui_settings(self, values: dict) -> None:
        self.catalog.update_ui(values)

    def _clear_activity(self) -> None:
        """清空活动记录：usage / history / sessions 一并归零（界面偏好保留）。"""
        answer = QMessageBox.question(
            self,
            "清空活动记录",
            "将删除全部启动次数、使用时长、Agent 活动统计、周报日汇总、已经生成的每周回顾与留言，确定继续吗？\n\n剪贴板历史不在这里清理。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self.catalog.state.clear_activity()
        self._agent_log.clear()
        self._weekly_store.clear_activity(tracker=SpriteTracker(self._sprite_state_path()))
        self.weekly_page.view_key = None
        self.weekly_page.refresh()
        self._refresh_weekly_badge()
        self.activity_page.refresh()
        if self._smart_view == "usage":
            self._render_usage()
        self.toast.show_message("活动记录已清空", True)

    def _clear_clipboard_history(self) -> None:
        """清空粘贴历史：内存态 + 落盘一起清。"""
        answer = QMessageBox.question(
            self,
            "清空粘贴历史",
            "将删除全部已记录的粘贴内容，确定继续吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        if self._clip_store is not None:
            self._clip_store.clear()
        if self._clip_panel is not None:
            self._clip_panel._build_rows()
        self.toast.show_message("粘贴历史已清空", True)

    # ------------------------------------------------------------------
    # 数据渲染
    # ------------------------------------------------------------------

    def _rebuild_sidebar(self) -> None:
        self._clear_drop_preview()
        for button in self.category_buttons.values():
            self.category_layout.removeWidget(button)
            # 先脱离父级再延迟释放，避免重建时旧按钮在下一帧事件循环前留在原处。
            button.setParent(None)
            button.deleteLater()
        self.category_buttons.clear()
        for category in self.catalog.categories:
            button = CategoryButton(category, custom_mode=self._custom_mode)
            button.clicked.connect(self._show_category)
            button.contextRequested.connect(
                lambda cid, pos, b=button: self._show_category_menu(cid, b.mapToGlobal(pos))
            )
            button.reorderRequested.connect(self._on_reorder_category)
            button.toolDropRequested.connect(self._on_tool_drop_on_category)
            self.category_layout.insertWidget(self.category_layout.count() - 1, button)
            self.category_buttons[category.id] = button
        self._refresh_section_titles()

        suffix = " · 自定义" if self._custom_mode else ""
        self.footer_label.setText(
            f"{len(self.catalog.categories)} 个分类 · {self.catalog.tool_count} 个工具{suffix}"
        )
        self._update_selection_styles()
        self._apply_text_colors()

    def _show_category(self, category_id: str) -> None:
        if not category_id:
            return
        self._clear_drop_preview()
        # 只有真的换了分类才做入场过渡；同一分类内的重渲染（启动后刷新等）保持安静
        changed = category_id != self.current_category_id or self._smart_view is not None
        self.current_category_id = category_id
        if self.search_edit.text():
            self.search_edit.blockSignals(True)
            self.search_edit.clear()
            self.search_edit.blockSignals(False)
        self._searching = False
        self._clear_smart_state()
        self._switch_page(self.tools_page)
        self.hardware_nav.set_selected(False)
        self._update_selection_styles()

        category = self.catalog.category(category_id)
        if category is None:
            return
        self._sync_window_title()
        self.header_title.setText(category.name)
        self.header_subtitle.setText(category.description)
        self._refresh_section_titles()
        self.count_label.setText(f"{len(category.tools)} 个工具")
        self._set_empty_state(
            "把常用工具收到这里",
            "把程序、快捷方式、Word 文档或文件夹拖进窗口；也可以按 Ctrl+Shift+E 进入编辑，再添加工具。",
            icon="folder",
            action_text="添加工具",
            action=lambda: self.open_tool_dialog(None, self.current_category_id),
        )
        entries = [(category, tool) for tool in category.tools]
        if not self._custom_mode:
            entries = favorite_first(entries)
        if category.sections:
            self._render_sectioned_category(category, entries, animate=changed)
        else:
            self._render_cards(
                entries,
                show_add_card=self._custom_mode,
                animate=changed,
            )

    # ------------------------------------------------------------------
    # 使用记录页：最常用 + 最近使用（同一页上下两段）
    # ------------------------------------------------------------------

    def _clear_smart_state(self) -> None:
        self._smart_view = None
        self.usage_nav.set_selected(False)
        if hasattr(self, "scenes_nav"):
            self.scenes_nav.set_selected(False)
        self.usage_segment_host.hide()

    def _section_header(self, layout: QVBoxLayout, title: str, hint: str) -> Tuple[QLabel, QLabel, QLabel]:
        """段落标题行：大标题 + 说明 + 右侧计数。"""
        p = Theme.palette()
        wrap = QWidget()
        row = QHBoxLayout(wrap)
        row.setContentsMargins(4, 0, 8, 12)
        row.setSpacing(10)

        title_label = QLabel(title)
        title_font = QFont()
        title_font.setPixelSize(Theme.px(15))
        title_font.setBold(True)
        title_label.setFont(title_font)
        title_label.setStyleSheet(f"color:{p.text}; background:transparent;")

        hint_label = QLabel(hint)
        hint_font = QFont()
        hint_font.setPixelSize(Theme.px(11))
        hint_label.setFont(hint_font)
        hint_label.setStyleSheet(f"color:{p.text_tertiary}; background:transparent;")

        count_label = QLabel("")
        count_label.setFont(hint_font)
        count_label.setStyleSheet(f"color:{p.text_tertiary}; background:transparent;")

        row.addWidget(title_label)
        row.addWidget(hint_label)
        row.addStretch()
        row.addWidget(count_label)
        layout.addWidget(wrap)
        return title_label, hint_label, count_label

    def _section_empty(self, layout: QVBoxLayout) -> QLabel:
        """段落为空时的占位提示（默认隐藏）。"""
        p = Theme.palette()
        label = QLabel("还没有启动记录。双击任意卡片启动一次，这里就会自动生成。")
        label_font = QFont()
        label_font.setPixelSize(Theme.px(12))
        label.setFont(label_font)
        label.setAlignment(Qt.AlignCenter)
        label.setFixedHeight(88)
        label.setStyleSheet(f"color:{p.text_tertiary}; background:transparent;")
        label.hide()
        layout.addWidget(label)
        return label

    def _show_usage(self) -> None:
        if self.search_edit.text():
            self.search_edit.blockSignals(True)
            self.search_edit.clear()
            self.search_edit.blockSignals(False)
        self.search_action.setVisible(False)
        self._searching = False
        self._smart_view = "usage"
        self._switch_page(self.tools_page)
        self.hardware_nav.set_selected(False)
        self.scenes_nav.set_selected(False)
        self.usage_nav.set_selected(True)
        self.usage_segment_host.show()
        self._sync_usage_segment(0)
        for button in self.category_buttons.values():
            button.set_selected(False)
        self._render_usage()

    def _render_usage(self) -> None:
        """一次取两段数据：次数降序 / 时间降序，各自独立成网格。"""
        frequent = self.catalog.most_launched(limit=12)
        recent = self.catalog.recently_launched(limit=12)

        self._sync_window_title()
        self.header_title.setText("使用记录")
        self.header_subtitle.setText("最常用与最近使用合在一页 · 双击卡片即可启动")
        self.count_label.setText(f"{len(recent)} 条记录")
        self._set_empty_state(
            "还没有启动记录",
            "双击任意工具卡片启动一次，它的使用次数和最近使用时间就会出现在这里。",
            icon="clock",
            action_text="去挑选工具",
            action=lambda: self._show_category(self.current_category_id),
        )

        self._fill_usage_grid(self.frequent_grid, frequent)
        self._fill_usage_grid(self.recent_grid, recent)
        self.frequent_count.setText(f"{len(frequent)} 个")
        self.recent_count.setText(f"{len(recent)} 个")
        self.frequent_empty.setVisible(not frequent)
        self.recent_empty.setVisible(not recent)
        self.frequent_grid.setVisible(bool(frequent))
        self.recent_grid.setVisible(bool(recent))

        empty = not frequent and not recent
        self.usage_host.setVisible(not empty)
        self.grid.hide()
        self.section_host.hide()
        self.scroll_area.setVisible(not empty)
        self.empty_state.setVisible(empty)
        self.frequent_grid.relayout()
        self.recent_grid.relayout()

    def _on_search(self, text: str) -> None:
        # 搜索不是分类落点；否则主窗口会接走 Drop，把工具送回原分类。
        self.setAcceptDrops(not self._custom_mode or not text.strip())
        self.search_action.setVisible(bool(text))
        if not text.strip():
            self._search_results = []
            self._search_index = 0
            self._clear_smart_state()
            self._show_category(self.current_category_id)
            return
        self._clear_smart_state()
        self._searching = True
        self._ensure_custom_drop_targets()
        self._switch_page(self.tools_page)
        self.hardware_nav.set_selected(False)
        self._update_selection_styles()
        results = self.catalog.search(text)
        if not self._custom_mode:
            results = favorite_first(results)
        self._search_results = list(results)
        self._search_index = 0
        self._sync_window_title()
        self.header_title.setText("搜索结果")
        self._update_search_status()
        self._render_cards(results, show_add_card=False)
        self._apply_search_selection()
        if self._custom_mode:
            self._scroll_banner_into_view()

    def _update_search_status(self) -> None:
        """搜索态文案：结果数 / 当前选中位置 / 键盘提示。"""
        total = len(self._search_results)
        keyword = self.search_edit.text().strip()
        if total == 0:
            self.header_subtitle.setText(f"没有找到与「{keyword}」相关的工具")
            self.count_label.setText("0 个工具")
            self._set_empty_state(
                "没有找到匹配的工具",
                f"没有与「{keyword}」相关的结果。换个关键词试试；支持名称、描述、分类，以及拼音首字母（如 sj 找「数据」）。",
                icon="search",
                action_text="清除搜索",
                action=self.search_edit.clear,
            )
            return
        self.header_subtitle.setText(f"关键词：{keyword} · ↑↓ 选择 · Enter 启动 · Esc 返回")
        self.count_label.setText(f"{self._search_index + 1} / {total}")

    def _scroll_banner_into_view(self) -> None:
        if self._custom_mode and self.banner_wrap.isVisible():
            self.scroll_area.verticalScrollBar().setValue(self.banner_wrap.y() - 8)

    def _apply_search_selection(self) -> None:
        """把键盘选中态落到卡片上，并保证它在可视区域内。"""
        cards = [card for card in self.card_widgets if isinstance(card, ToolCard)]
        target = None
        for index, card in enumerate(cards):
            card.set_keyboard_selected(index == self._search_index)
            if index == self._search_index:
                target = card
        if target is not None:
            if not self._custom_mode:
                self.scroll_area.ensureWidgetVisible(target, 24, 16)
        elif self._custom_mode and self.card_widgets:
            self.count_label.setText(f"编辑中 · {len(self.card_widgets) - 1} 个工具")

    def _move_search_selection(self, delta: int) -> None:
        if not self._searching or not self.search_edit.text().strip():
            return
        if not self._search_results:
            return
        count = len(self._search_results)
        self._search_index = max(0, min(count - 1, self._search_index + delta))
        self._apply_search_selection()
        self.count_label.setText(f"{self._search_index + 1} / {count}")

    def _launch_search_selection(self) -> bool:
        """Enter：启动当前选中的搜索结果。"""
        if not self._searching or not self.search_edit.text().strip():
            return False
        if not self._search_results:
            return False
        index = max(0, min(len(self._search_results) - 1, self._search_index))
        _category, tool = self._search_results[index]
        self._on_launch(tool.id)
        return True

    def _position_search_clear_button(self) -> None:
        """让清除按钮贴住输入框右缘，但不越出可点击的父控件区域。"""
        button = getattr(self, "search_clear_button", None)
        edit = getattr(self, "search_edit", None)
        if button is None or edit is None:
            return
        x = max(0, edit.width() - button.width() - 2)
        y = max(0, (edit.height() - button.height()) // 2)
        button.move(x, y)

    def _sync_search_clear_button_visibility(self) -> None:
        """自定义子按钮不随 QAction 自动隐藏，显式镜像动作的可见性。"""
        button = getattr(self, "search_clear_button", None)
        action = getattr(self, "search_action", None)
        if button is not None and action is not None:
            button.setVisible(action.isVisible())

    def _clear_search_button_clicked(self) -> None:
        self.search_edit.clear()
        # 按钮随搜索词清空而隐藏，焦点回到输入框，键盘用户可以继续输入。
        self.search_edit.setFocus(Qt.OtherFocusReason)

    def _clear_search(self) -> None:
        if self.search_edit.text():
            self.search_edit.clear()
        else:
            self._show_category(self.current_category_id)

    def _update_selection_styles(self) -> None:
        for category_id, button in self.category_buttons.items():
            button.set_selected(not self._searching and category_id == self.current_category_id)
        self._clear_drop_preview()

    def _tool_view(self) -> str:
        return "list" if self._ui_setting("tool_view", "grid") == "list" else "grid"

    def _card_size(self) -> str:
        value = self._ui_setting("card_size", "medium")
        return value if value in ("small", "medium", "large") else "medium"

    def _make_card(self, category: Category, tool: Tool) -> ToolCard:
        """建一张工具卡片并接好全部信号（分类页与使用记录页共用）。"""
        card = ToolCard(
            tool,
            category,
            custom_mode=self._custom_mode,
            list_mode=self._tool_view() == "list",
            card_size=self._card_size(),
            categories=self.catalog.categories if self._custom_mode else None,
        )
        card.set_extra_icon(self._tool_icon(tool, category))
        card.set_usage(self.catalog.usage_entry(tool.id))
        card.launched.connect(self._on_launch)
        card.editRequested.connect(self.open_tool_dialog)
        card.removeRequested.connect(self._on_remove)
        card.revealRequested.connect(self._on_reveal)
        card.relocateRequested.connect(self._relocate_tool)
        card.moveRequested.connect(self._on_move_tool)
        card.favoriteRequested.connect(self._on_toggle_favorite)
        card.reorderRequested.connect(self._on_reorder_tool)
        return card

    @staticmethod
    def _clear_grid(grid: CardGrid) -> None:
        while grid.flow.count():
            item = grid.flow.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        grid.flow.invalidate()

    def _fill_usage_grid(self, grid: CardGrid, entries) -> None:
        self._clear_grid(grid)
        grid.flow.set_single_column(self._tool_view() == "list")
        for category, tool in entries:
            grid.flow.addWidget(self._make_card(category, tool))
        grid.relayout()

    def _clear_section_views(self) -> None:
        if not hasattr(self, "section_layout"):
            return
        while self.section_layout.count():
            item = self.section_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def _make_section_header(self, title_text: str, hint: str, count_text: str) -> QWidget:
        p = Theme.palette()
        wrap = QWidget()
        row = QHBoxLayout(wrap)
        row.setContentsMargins(4, 0, 8, 6)
        row.setSpacing(10)
        title = QLabel(title_text)
        title_font = QFont()
        title_font.setPixelSize(Theme.px(15))
        title_font.setBold(True)
        title.setFont(title_font)
        title.setStyleSheet(f"color:{p.text}; background:transparent;")
        hint_label = QLabel(hint)
        hint_font = QFont()
        hint_font.setPixelSize(Theme.px(11))
        hint_label.setFont(hint_font)
        hint_label.setStyleSheet(f"color:{p.text_tertiary}; background:transparent;")
        count_label = QLabel(count_text)
        count_label.setFont(hint_font)
        count_label.setStyleSheet(f"color:{p.text_tertiary}; background:transparent;")
        row.addWidget(title)
        row.addWidget(hint_label)
        row.addStretch()
        row.addWidget(count_label)
        return wrap

    def _render_sectioned_category(self, category: Category, entries, animate: bool = False) -> None:
        self.usage_host.hide()
        self.grid.hide()
        for widget in self.card_widgets:
            self.grid.flow.removeWidget(widget)
            widget.deleteLater()
        self.card_widgets.clear()
        self._clear_section_views()

        valid = {section.id for section in category.sections}
        ungrouped = [(cat, tool) for cat, tool in entries if tool.section_id not in valid]
        groups = []
        for section in category.sections:
            section_entries = [
                (cat, tool) for cat, tool in entries if tool.section_id == section.id
            ]
            if section_entries or self._custom_mode:
                groups.append((section, section_entries))
        if ungrouped or self._custom_mode:
            groups.append((None, ungrouped))

        if not groups:
            self.section_host.hide()
            self.scroll_area.hide()
            self.empty_state.setVisible(True)
            self._update_repair_button()
            return

        list_mode = self._tool_view() == "list"
        card_size = self._card_size()
        self.section_layout.setSpacing(14)
        for section, section_entries in groups:
            section_id = section.id if section is not None else ""
            panel = SectionDropPanel(section_id)
            panel.toolDropped.connect(self._on_tool_drop_on_section)
            panel_layout = QVBoxLayout(panel)
            panel_layout.setContentsMargins(0, 0, 0, 0)
            panel_layout.setSpacing(0)
            title = section.name if section is not None else "未分栏"
            hint = (section.description if section is not None else "未归入任何分栏") or ""
            panel._section_name = title
            header = self._make_section_header(title, hint, f"{len(section_entries)} 个工具")
            panel_layout.addWidget(header)
            grid = CardGrid()
            grid.flow.set_single_column(list_mode)
            for cat, tool in section_entries:
                card = self._make_card(cat, tool)
                card.setToolTip("拖动卡片到另一分栏、分类，或拖到卡片左侧 / 右侧调整位置" if self._custom_mode else "")
                grid.flow.addWidget(card)
            if self._custom_mode:
                add_card = AddToolCard(
                    list_mode=list_mode,
                    card_size=card_size,
                    section_id=section_id,
                    category_id=self.current_category_id,
                )
                add_card.clicked.connect(
                    lambda _checked=False, sid=section_id: self.open_tool_dialog(
                        None, self.current_category_id, sid
                    )
                )
                add_card.toolDropped.connect(
                    lambda tool_id, sid=section_id: self._on_tool_drop_on_section(tool_id, sid)
                )
                grid.flow.addWidget(add_card)
            panel_layout.addWidget(grid)
            if self._custom_mode:
                entry = QFrame(self.section_host)
                entry.setObjectName("sectionEntry")
                entry.setProperty("dragOver", False)
                entry_layout = QVBoxLayout(entry)
                entry_layout.setContentsMargins(12, 10, 12, 12)
                entry_layout.setSpacing(8)
                panel.setParent(entry)
                entry_layout.addWidget(panel)
                self.section_layout.addWidget(entry)
            else:
                self.section_layout.addWidget(panel)
            grid.relayout()

        self.section_host.show()
        self.section_layout.invalidate()
        self.section_layout.activate()
        self.scroll_area.setVisible(True)
        self.empty_state.setVisible(False)
        self._update_repair_button()
        if animate and entries:
            self._fade_grid_in()

    def _render_cards(self, entries, show_add_card: bool, animate: bool = False) -> None:
        # 分类 / 搜索结果使用主网格；使用记录页与分栏视图此时收起
        self.usage_host.hide()
        self.section_host.hide()
        self._clear_section_views()
        self.grid.show()
        self.grid.flow.set_single_column(self._tool_view() == "list")

        for widget in self.card_widgets:
            self.grid.flow.removeWidget(widget)
            widget.deleteLater()
        self.card_widgets.clear()

        for category, tool in entries:
            card = self._make_card(category, tool)
            self.grid.flow.addWidget(card)
            self.card_widgets.append(card)

        if show_add_card:
            add_card = AddToolCard(
                list_mode=self._tool_view() == "list",
                card_size=self._card_size(),
                category_id=self.current_category_id,
            )
            add_card.clicked.connect(lambda: self.open_tool_dialog(None, self.current_category_id))
            add_card.toolDropped.connect(self._on_tool_drop_on_add_card)
            self.grid.flow.addWidget(add_card)
            self.card_widgets.append(add_card)

        self.empty_state.setVisible(len(entries) == 0 and not show_add_card)
        # 自定义模式下空分类也要露出网格，让「添加工具」虚线卡可点
        self.scroll_area.setVisible(
            bool(entries) or self._custom_mode or self._smart_view == "usage"
        )
        self.grid.flow.invalidate()
        self.grid.relayout()
        self._update_repair_button()
        if animate and entries:
            self._fade_grid_in()

    def _fade_grid_in(self) -> None:
        """换分类 / 换视图时让网格轻轻浮上来，别让整块卡片硬切。"""
        if not _motion_enabled():
            return
        host = self.scroll_area.widget()
        if host is None:
            return
        if self._grid_anim is not None:
            self._grid_anim.stop()
            host.setGraphicsEffect(None)
        effect = QGraphicsOpacityEffect(host)
        host.setGraphicsEffect(effect)
        effect.setOpacity(0.0)
        anim = QPropertyAnimation(effect, b"opacity", host)
        anim.setDuration(200)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)

        def _cleanup() -> None:
            host.setGraphicsEffect(None)
            self._grid_anim = None

        anim.finished.connect(_cleanup)
        self._grid_anim = anim
        anim.start()

    @staticmethod
    def _tool_icon(tool: Tool, category: Category) -> QIcon:
        value = tool.icon or ""
        if value.startswith("file:"):
            icon = icon_from_file(value[5:], 52)
            if not icon.isNull():
                return icon
        elif value == "@exe":
            icon = icon_for_path(tool.path)
            if not icon.isNull():
                return icon
        elif value.startswith("glyph:"):
            return QIcon(category_tile_pixmap(value[6:], category.color, 52))
        elif value:
            # 兼容旧版本直接保存的图片路径
            icon = icon_from_file(value, 52)
            if not icon.isNull():
                return icon

        system_icon = icon_for_path(tool.path)
        if not system_icon.isNull():
            return system_icon
        return QIcon(category_tile_pixmap(category.icon, category.color, 52))

    # ------------------------------------------------------------------
    # 分类管理
    # ------------------------------------------------------------------

    def _show_category_menu(self, category_id: str, position: QPoint) -> None:
        if not self._custom_mode:
            return
        category = self.catalog.category(category_id)
        if category is None:
            return
        p = Theme.palette()
        menu = QMenu(self)
        menu.setStyleSheet(menu_style())
        menu.addAction(glyph_icon("plus", 15, p.text), "在此添加工具", lambda: self.open_tool_dialog(None, category_id))
        menu.addSeparator()
        menu.addAction(glyph_icon("up", 15, p.text), "上移分类", lambda: self._on_move_category(category_id, -1))
        menu.addAction(glyph_icon("down", 15, p.text), "下移分类", lambda: self._on_move_category(category_id, 1))
        menu.addAction(
            glyph_icon("edit", 15, p.text), "编辑分类与分栏…", lambda: self.open_category_dialog(category_id)
        )
        delete_action = menu.addAction(glyph_icon("trash", 15, p.text), "删除分类", lambda: self._on_remove_category(category_id))
        delete_action.setIcon(glyph_icon("trash", 15, "#E8605A"))
        # 调用方传入的已经是按钮映射后的屏幕坐标，直接在鼠标处弹出。
        menu.exec(position)

    def open_category_dialog(self, category_id: Optional[str]) -> None:
        if not self._custom_mode:
            return
        category = self.catalog.category(category_id) if category_id else None
        dialog = CategoryDialog(category, self)
        if dialog.exec() != CategoryDialog.Accepted:
            return
        result = dialog.result_category()
        if category is None:
            created = self.catalog.add_category(
                result.name,
                result.icon,
                result.description,
                result.color,
                sections=result.sections,
            )
            self.current_category_id = created.id
            message = f"已添加分类“{created.name}”"
        else:
            self.catalog.update_category(
                category_id,
                name=result.name,
                icon=result.icon,
                description=result.description,
                color=result.color,
                sections=result.sections,
            )
            message = f"已更新分类“{result.name}”"
        self._rebuild_sidebar()
        self._render_current_view()
        self.toast.show_message(message, True)

    def _on_move_category(self, category_id: str, delta: int) -> None:
        if self.catalog.move_category(category_id, delta):
            self._rebuild_sidebar()
            self._render_current_view()

    def _on_reorder_category(self, category_id: str, target_id: str, after: bool) -> None:
        self._clear_drop_preview()
        if self.catalog.move_category_to(category_id, target_id, after):
            self._rebuild_sidebar()
            self._render_current_view()
            self.toast.show_message("分类顺序已更新", True)

    def _on_remove_category(self, category_id: str) -> None:
        category = self.catalog.category(category_id)
        if category is None:
            return
        answer = QMessageBox.question(
            self,
            "删除分类",
            f"确定删除分类“{category.name}”及其中的 {len(category.tools)} 个工具吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        if self.catalog.remove_category(category_id):
            if self.current_category_id == category_id:
                self.current_category_id = self.catalog.categories[0].id if self.catalog.categories else ""
            self._rebuild_sidebar()
            self._render_current_view()
            self.toast.show_message("已删除分类", True)

    def _on_add_category(self) -> None:
        if not self._custom_mode or self.catalog.customization_locked:
            return
        self.open_category_dialog(None)

    def _sync_tool_count_label(self) -> None:
        category = self.catalog.category(self.current_category_id)
        if category is not None and not self._searching and self._smart_view != "usage":
            self.count_label.setText(f"{len(category.tools)} 个工具")

    def _refresh_section_titles(self) -> None:
        for panel in self.findChildren(SectionDropPanel):
            if not hasattr(panel, "update_constraints"):
                continue
            category = self.catalog.category(self.current_category_id)
            if category is None:
                return
            valid = {section.id for section in category.sections}
            label = next((s.name for s in category.sections if s.id == panel.section_id), "未分栏") if panel.section_id in valid else "未分栏"
            panel.update_constraints(label)

    def _update_drag_now_hint(self) -> None:
        self._clear_drop_preview()

    def undo_last_move(self) -> bool:
        if not self._last_move_history:
            self.toast.show_message("还没有可撤销的整理操作", False)
            return False
        before = self._last_move_history.pop()
        try:
            undone = self.catalog.restore_layout(before)
        except Exception:
            undone = False
        if not undone:
            self._last_move_history.append(before)
            self.toast.show_message("撤销没有保存成功，请稍后再试", False)
            return False
        category_ids = {cat.id for cat in self.catalog.categories}
        if self.current_category_id not in category_ids:
            self.current_category_id = self.catalog.categories[0].id if self.catalog.categories else ""
        self._rebuild_sidebar()
        self._render_current_view()
        if self._custom_mode and self.custom_banner.isVisible():
            self._set_drag_preview("", "已撤销上一步整理", state="done")
            self.banner_tag.setText("已撤销")
        self.toast.show_message("已撤销上一步整理", True)
        return True

    def _undo_move_from_shortcut(self) -> None:
        if self._custom_mode and QApplication.focusWidget() is not self.search_edit:
            self.undo_last_move()

    # ------------------------------------------------------------------
    # 工具管理
    # ------------------------------------------------------------------

    def _confirm_imported_tool(self, tool: Tool) -> bool:
        """导入清单里的可执行项只在本人看过程序与参数后放行一次。"""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("确认运行导入的工具")
        box.setText(f"“{tool.name}”来自导入的工具清单。")
        program = resolve_launch_path(tool.path) or str(tool.path or "")
        arguments = str(tool.args or "（无）")
        box.setInformativeText(
            "请确认你信任下面这个程序，再允许它运行。\n\n"
            f"程序：{program}\n"
            f"参数：{arguments}\n\n"
            "确认只会放行这一个工具；之后它像本机手动添加的工具一样启动。"
        )
        run_button = box.addButton("确认并运行", QMessageBox.AcceptRole)
        cancel_button = box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(cancel_button)
        box.setEscapeButton(cancel_button)
        box.exec()
        return box.clickedButton() is run_button

    def _on_launch(self, tool_id: str) -> None:
        found = self.catalog.find_tool(tool_id)
        if found is None:
            return
        _category, tool = found
        if not tool.is_ready:
            if tool.path_state == "missing":
                # 绑定过但现在找不到文件：自定义模式直接给重定位，普通模式给指引
                if self._custom_mode:
                    self._relocate_tool(tool_id)
                else:
                    self.toast.show_message("程序路径已失效：右键卡片可「重新定位」", False)
                return
            if not self._custom_mode:
                # 普通模式：不给绑定入口，提示如何进入自定义模式
                if self.catalog.customization_locked:
                    self.toast.show_message("该工具尚未绑定程序（发布版已锁定修改）", False)
                else:
                    self.toast.show_message("双击卡片前请先绑定程序：按 Ctrl+Shift+E 进入自定义模式", False)
                return
            path, _ = QFileDialog.getOpenFileName(
                self, f"为“{tool.name}”选择程序", "", FILE_DIALOG_FILTER
            )
            if not path:
                self.toast.show_message("已取消绑定", False)
                return
            path = resolve_launch_path(path) or path
            self.catalog.update_tool(tool_id, path=path, placeholder=False)
            tool.path = path
            self._render_current_view()
        if getattr(tool, "needs_confirmation", False):
            if not self._confirm_imported_tool(tool):
                self.toast.show_message(f"已取消启动“{tool.name}”", False)
                return
            tool.needs_confirmation = False
            if not self.catalog.save():
                tool.needs_confirmation = True
                self.toast.show_message("确认状态没能保存，本次没有启动工具", False)
                return
            self._render_current_view()
        ok, message, pid = launch_tool(tool)
        if ok:
            self.catalog.record_launch(tool.id, pid)
            self.tracker.watch(tool.id, pid)
            self._note_sprite_activity(tool)
            if self._smart_view == "usage":
                self._render_usage()
        self.toast.show_message(message, ok)
        # 「启动后最小化」：把工具箱让给刚打开的程序
        if ok and self._ui_setting("hide_after_launch", False):
            # 开着悬浮球就收进球，否则退化成最小化——两种都让刚启动的程序露在前面
            if self._ball_enabled():
                self._collapse_to_ball()
            else:
                self.showMinimized()

    def _on_reveal(self, tool_id: str) -> None:
        found = self.catalog.find_tool(tool_id)
        if found is None:
            return
        ok, message = reveal_in_explorer(found[1].path)
        self.toast.show_message(message, ok)

    def _relocate_tool(self, tool_id: str) -> None:
        """为失效工具重新选择可执行文件，保留名称、图标、统计与分类。"""
        found = self.catalog.find_tool(tool_id)
        if found is None:
            return
        _category, tool = found
        if self.catalog.customization_locked:
            self.toast.show_message("发布版已锁定修改，无法重新定位", False)
            return
        start_dir = ""
        if tool.path:
            parent = Path(tool.path).parent
            if parent.exists():
                start_dir = str(parent)
        path, _ = QFileDialog.getOpenFileName(
            self, f"重新定位「{tool.name}」", start_dir, FILE_DIALOG_FILTER
        )
        if not path:
            return
        path = resolve_launch_path(path) or path
        self.catalog.update_tool(tool_id, path=path, placeholder=False)
        self._render_current_view()
        self.toast.show_message(f"已重新定位 {tool.name}", True)

    def _repair_missing_paths(self) -> None:
        """批量尝试自动修复：在系统 PATH 中按同名程序查找。"""
        missing = self.catalog.missing_path_tools()
        if not missing:
            self.toast.show_message("没有需要修复的工具路径", True)
            return
        fixed = 0
        for _category, tool in missing:
            replacement = find_replacement(tool)
            if replacement:
                tool.path = replacement
                tool.placeholder = False
                fixed += 1
        if fixed:
            self.catalog.save()
        self._render_current_view()
        remaining = len(missing) - fixed
        if fixed and remaining:
            self.toast.show_message(f"已自动修复 {fixed} 个，仍有 {remaining} 个需手动定位", True)
        elif fixed:
            self.toast.show_message(f"已自动修复全部 {fixed} 个失效路径", True)
        else:
            self.toast.show_message(f"{len(missing)} 个路径仍未找到，请右键卡片逐个重新定位", False)

    def _update_repair_button(self) -> None:
        """横幅维护入口只在「自定义模式 + 确实有失效项」时出现。"""
        button = getattr(self, "repair_button", None)
        if button is None:
            return
        count = len(self.catalog.missing_path_tools())
        button.setVisible(self._custom_mode and count > 0)
        button.setText(f"修复失效路径 · {count}")

    def _on_move_tool(self, tool_id: str, delta) -> None:
        if not self._custom_mode:
            return
        self._clear_move_result()
        if isinstance(delta, tuple) and len(delta) == 2:
            found = self.catalog.find_tool(tool_id)
            if found is not None:
                _source, tool = found
                self._on_tool_drop_on_section(tool_id, delta[0], delta[1])
            return
        snapshot = self.catalog.export_layout()
        if self.catalog.move_tool(tool_id, delta) and self.catalog.export_layout() != snapshot:
            self._last_move_history.append(snapshot)
            del self._last_move_history[:-20]
            self._render_current_view()
            self._set_drag_preview(tool_id, f"已移到「{self._tool_dest_label(tool_id)}」", state="done")

    def _tool_dest_label(self, tool_id: str) -> str:
        found = self.catalog.find_tool(tool_id)
        if found is None:
            return "工具已移动，目标不再可用"
        category, tool = found
        tool_section = next((sec for sec in category.sections if sec.id == tool.section_id), None)
        return f"{category.name} › {tool_section.name if tool_section else '未分栏'}"

    def _finish_after_move(self, tool_id: str) -> bool:
        snapshot = self._pending_move_snapshot
        self._pending_move_snapshot = None
        self._rebuild_sidebar()
        if snapshot is not None and self.catalog.export_layout() != snapshot:
            # 模型移动方法已把布局写回；保存成功后才允许记入撤销栈与显示成功。
            self._last_move_history.append(snapshot)
            del self._last_move_history[:-20]
        self._render_current_view()
        self._set_drag_preview(source=tool_id, message=f"已移到「{self._tool_dest_label(tool_id)}」", state="done")
        return True

    def _on_reorder_tool(self, tool_id: str, target_id: str, after: bool) -> None:
        self._clear_move_result()
        found = self.catalog.find_tool(tool_id)
        target_found = self.catalog.find_tool(target_id)
        if found is None or target_found is None:
            self._render_current_view()
            self._set_drag_preview(tool_id, "工具或目标已变化，未移动；列表已刷新")
            self.toast.show_message("工具或目标已变化，未移动；列表已刷新", False)
            return
        if target_id == tool_id:
            self._render_current_view()
            self._set_drag_preview(tool_id, "已在原处，无需移动")
            self.toast.show_message("已在原处，无需移动", False)
            return
        source, tool = found
        target_category, target = target_found
        if target is tool:
            self._render_current_view()
            self._set_drag_preview(tool_id, "已在原处，无需移动")
            self.toast.show_message("已在原处，无需移动", False)
            return
        target_section = next((sec.name for sec in target_category.sections if sec.id == target.section_id), "未分栏")
        self._set_drag_preview(tool_id, f"松手移到「{target_category.name} · {target_section}」→「{target.name}」{'后' if after else '前'}", state="ready")
        before = [(cat.id, t.id, t.section_id) for cat in self.catalog.categories for t in tool_entries(cat)]
        self._pending_move_snapshot = self.catalog.export_layout()
        try:
            moved = self.catalog.move_tool_to(tool_id, target_id, after)
        except OSError:
            self._pending_move_snapshot = None
            self._render_current_view()
            self._set_drag_preview(tool_id, "移动没有保存成功，请稍后再试")
            self.toast.show_message("移动没有保存成功，请稍后再试", False)
            return
        # The stored snapshot is taken before the move; only unchanged
        # leading blank rows are trimmed by the catalog's insert-only API.
        after_order = [(cat.id, t.id, t.section_id) for cat in self.catalog.categories
                       for t in tool_entries(cat)]
        if not moved or before == after_order:
            self._pending_move_snapshot = None
            self._render_current_view()
            self._set_drag_preview(tool_id, "已在原处，无需移动")
            self.toast.show_message("已在原处，无需移动", False)
            return
        if not self._finish_after_move(tool_id):
            self.toast.show_message("移动没有保存成功，请稍后再试", False)

    def _on_tool_drop_on_category(self, tool_id: str, target_category_id: str) -> None:
        """把卡片拖到左侧分类按钮：跨分类移到目标末尾。"""
        if not self._custom_mode:
            return
        self._clear_move_result()
        found = self.catalog.find_tool(tool_id)
        target = self.catalog.category(target_category_id)
        if found is None or target is None:
            self._render_current_view()
            self._set_drag_preview(tool_id, "目标已变化，未移动；列表已刷新")
            self.toast.show_message("目标已变化，未移动；列表已刷新", False)
            return
        source, tool = found
        self._set_drag_preview(tool_id, f"松手移到「{target.name} · 未分栏」末尾", state="ready")
        for button in self.category_buttons.values():
            if button.category.id == target.id and source.id != target.id:
                button.setProperty("dragPreview", "目标分类")
                button.refresh()
        if source.id == target.id:
            self._pending_move_snapshot = None
            self._render_current_view()
            self._set_drag_preview(tool_id, "已经在这个分类里了；要换栏，拖到目标分栏或卡片")
            self.toast.show_message("已经在这个分类里了；要换栏，拖到目标分栏或卡片", False)
            return
        self._pending_move_snapshot = self.catalog.export_layout()
        try:
            moved = self.catalog.place_tool(tool_id, target.id)
        except OSError:
            self._pending_move_snapshot = None
            self._render_current_view()
            self._set_drag_preview(tool_id, "移动没有保存成功，请稍后再试")
            self.toast.show_message("移动没有保存成功，请稍后再试", False)
            return
        if moved:
            if not self._finish_after_move(tool_id):
                self.toast.show_message("移动没有保存成功，请稍后再试", False)
        else:
            self._pending_move_snapshot = None
            self._render_current_view()
            self._set_drag_preview(tool_id, "目标已变化，未移动；列表已刷新")
            self.toast.show_message("目标已变化，未移动；列表已刷新", False)

    def _on_tool_drop_on_section(self, tool_id: str, section_id: str, category_id: str = "") -> None:
        """把卡片拖到分栏/未分栏的空白区域或「添加工具」卡：放到该栏末尾。"""
        if not self._custom_mode:
            return
        self._clear_move_result()
        category = self.catalog.category(category_id or self.current_category_id)
        if category is None:
            self._render_current_view()
            self._set_drag_preview(tool_id, "分栏已不可用，未移动；列表已刷新")
            self.toast.show_message("分栏已不可用，未移动；列表已刷新", False)
            return
        found = self.catalog.find_tool(tool_id)
        if found is None:
            self._render_current_view()
            self._set_drag_preview(tool_id, "工具已变化，未移动；列表已刷新")
            self.toast.show_message("工具已变化，未移动；列表已刷新", False)
            return
        tool = found[1]
        section = next((item for item in category.sections if item.id == section_id), None)
        label = f"{category.name} · {section.name if section is not None else '未分栏'}"
        self._show_category(category.id)
        self._set_drag_preview(tool_id, f"松手放到「{label}」末尾", state="ready")
        if category.sections and section is None:
            self._set_drag_preview(tool_id, f"「{category.name}」没有可用的分栏，未移动")
            self.toast.show_message("目标分栏已不可用，未移动；请拖到现有分栏或左侧分类", False)
            return
        if found[0] is category and (section.id if section is not None else "") == tool.section_id and category.tools[-1] is tool:
            self._clear_drop_preview()
            self._set_drag_preview(tool_id, f"「{tool.name}」已在「{label}」末尾，无需移动")
            self.toast.show_message(f"「{tool.name}」已经在「{label}」里了，无需移动", False)
            return
        self._pending_move_snapshot = self.catalog.export_layout()
        try:
            moved = self.catalog.place_tool(tool_id, category.id, section.id if section is not None else "")
        except OSError:
            self._pending_move_snapshot = None
            self._render_current_view()
            self._set_drag_preview(tool_id, "移动没有保存成功，请稍后再试")
            self.toast.show_message("移动没有保存成功，请稍后再试", False)
            return
        if not moved:
            self._pending_move_snapshot = None
            self._render_current_view()
            self._set_drag_preview(tool_id, "目标已变化，未移动；列表已刷新")
            self.toast.show_message("目标已变化，未移动；列表已刷新", False)
            return
        if not self._finish_after_move(tool_id):
            self.toast.show_message("移动没有保存成功，请稍后再试", False)

    def _ensure_custom_drop_targets(self) -> None:
        """常用和最近使用里也能接收工具；搜索保持原来的用途。"""
        if not self._custom_mode:
            return
        for grid in (self.frequent_grid, self.recent_grid):
            if grid.property("customDropTarget"):
                continue
            grid.setProperty("customDropTarget", True)
            grid.setAcceptDrops(True)
            grid.installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is getattr(self, "search_edit", None) and event.type() in (QEvent.Resize, QEvent.Show):
            self._position_search_clear_button()
        if obj is getattr(self, "search_edit", None) and event.type() == QEvent.KeyPress:
            key = event.key()
            modifiers = event.modifiers()
            if key in (Qt.Key_Down, Qt.Key_Up):
                self._move_search_selection(1 if key == Qt.Key_Down else -1)
                return True
            if modifiers & Qt.ControlModifier and key in (Qt.Key_N, Qt.Key_P):
                self._move_search_selection(1 if key == Qt.Key_N else -1)
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                self._launch_search_selection()
                return True
            if key == Qt.Key_Escape:
                if self.search_edit.text():
                    self.search_edit.clear()
                return True
        if self._handle_window_resize_event(event):
            return True
        if self._custom_mode and obj.property("customDropTarget") and event.type() in (
            QEvent.DragEnter, QEvent.DragMove, QEvent.Drop, QEvent.DragLeave,
        ):
            from ui.widgets import _mime_text, TOOL_MIME
            if event.type() == QEvent.DragLeave:
                return False
            tool_id = _mime_text(event.mimeData(), TOOL_MIME)
            if not tool_id:
                event.ignore()
                return True
            if event.type() == QEvent.Drop:
                category = self.catalog.category(self.current_category_id)
                found = self.catalog.find_tool(tool_id)
                if category is None or found is None:
                    self._clear_drop_preview()
                    self._render_current_view()
                    self.toast.show_message("目标或工具已变化，未移动；列表已刷新", False)
                    event.ignore()
                    return True
                if category.sections:
                    # 共享网格没有分栏落点，不把卡片塞进当前栏。
                    self._clear_drop_preview()
                    self._set_drag_preview(tool_id, "这个视图没有分栏落点，未移动；请拖到目标分栏标题或卡片。")
                    event.ignore()
                    return True
                else:
                    self._on_tool_drop_on_add_card(tool_id)
                    return True
            event.acceptProposedAction()
            return True
        return super().eventFilter(obj, event)

    def _resize_edges_for_global(self, global_pos: QPoint) -> Qt.Edges:
        """仅主窗可见且可缩放时，命中外侧可见边框才返回拉伸手柄。"""
        if (
            self._resize_filter_app is None
            or not self.isVisible()
            or self.isMinimized()
            or self.isMaximized()
            or self.isFullScreen()
            or QApplication.activePopupWidget() is not None
            or QApplication.activeModalWidget() is not None
        ):
            return Qt.Edge(0)
        active = QApplication.activeWindow()
        if active is not None and active is not self:
            return Qt.Edge(0)
        local = self.mapFromGlobal(global_pos)
        if not self.rect().contains(local):
            return Qt.Edge(0)
        edges = resize_edges_at(local, self.container.geometry())
        if edges:
            child = self.childAt(local)
            while child is not None and child is not self:
                if is_interactive_resize_child(child):
                    return Qt.Edge(0)
                child = child.parentWidget()
        return edges

    def _sync_resize_cursor(self, edges: Qt.Edges) -> None:
        """页面内的滚动区、卡片会自己设光标，所以用应用覆盖光标统一提边手感。"""
        app = self._resize_filter_app
        wanted = resize_cursor_for(edges) if edges else None
        if wanted == self._resize_cursor:
            return
        if self._resize_cursor is not None and app is not None:
            app.restoreOverrideCursor()
        self._resize_cursor = None
        if wanted is not None and app is not None:
            app.setOverrideCursor(QCursor(wanted))
            self._resize_cursor = wanted

    def _handle_window_resize_event(self, event) -> bool:
        """应用级缩放命中：悬停换方向光标，按住边缘拖动则改几何且钉住对边。"""
        kind = event.type()
        if kind == QEvent.MouseMove:
            if self._resize_filter_app is not None:
                edges = self._resize_edges_for_global(event.globalPosition().toPoint())
                if self._resize_edges:
                    delta = event.globalPosition().toPoint() - self._resize_start_global
                    target = resized_window_geometry(
                        self._resize_start_geometry,
                        self._resize_edges,
                        delta,
                        self.minimumWidth(),
                        self.minimumHeight(),
                    )
                    if target != self.geometry():
                        self.setGeometry(target)
                    self._sync_resize_cursor(self._resize_edges)
                    return True
                self._sync_resize_cursor(edges)
            return False
        if kind == QEvent.MouseButtonPress:
            if event.button() != Qt.LeftButton or self._resize_filter_app is None:
                return False
            edges = self._resize_edges_for_global(event.globalPosition().toPoint())
            if not edges:
                return False
            self._resize_edges = edges
            self._resize_start_global = event.globalPosition().toPoint()
            self._resize_start_geometry = self.geometry()
            self.grabMouse()
            self._sync_resize_cursor(edges)
            return True
        if kind == QEvent.MouseButtonRelease:
            if self._resize_filter_app is not None:
                if self._resize_edges:
                    self._finish_window_resize()
                    return True
                self._sync_resize_cursor(
                    self._resize_edges_for_global(event.globalPosition().toPoint())
                )
            return False
        if kind == QEvent.Leave and self._resize_cursor is not None:
            if self._resize_edges:
                return False
            edges = self._resize_edges_for_global(QCursor.pos())
            self._sync_resize_cursor(edges)
            return False
        if kind in (QEvent.Hide, QEvent.WindowDeactivate, QEvent.Close):
            if self._resize_edges:
                self._finish_window_resize()
            elif self._resize_cursor is not None:
                self._sync_resize_cursor(Qt.Edge(0))
        return False

    def _finish_window_resize(self) -> None:
        self._resize_edges = Qt.Edge(0)
        self.releaseMouse()
        self._sync_resize_cursor(Qt.Edge(0))

    def _on_tool_drop_on_add_card(self, tool_id: str) -> None:
        """没有分栏的分类里，拖到「添加工具」卡 = 移到当前分类末尾。"""
        if not self._custom_mode:
            return
        self._clear_move_result()
        category = self.catalog.category(self.current_category_id)
        if category is None or not category.tools:
            self._clear_drop_preview()
            return
        found = self.catalog.find_tool(tool_id)
        if found is None:
            self._render_current_view()
            self.toast.show_message("工具已变化，未移动；列表已刷新", False)
            return
        tool = found[1]
        self._set_drag_preview(tool_id, f"松手移到「{category.name}」末尾", state="ready")
        snapshot = self.catalog.export_layout()
        target_section = tool.section_id if found[0] is category else ""
        if found[0].id == category.id:
            last_id = category.tools[-1].id
            if last_id == tool_id:
                self._set_drag_preview(tool_id, f"「{tool.name}」已在「{category.name}」末尾，无需移动")
                self.toast.show_message(f"「{tool.name}」已经在末尾了", False)
                return
        if self.catalog.place_tool(tool_id, category.id, target_section) is None:
            self._clear_drop_preview()
            self._render_current_view()
            self.toast.show_message("目标已变化，未移动；列表已刷新", False)
            return
        try:
            self.catalog.save()
        except OSError:
            self.catalog.restore_layout(snapshot)
            self._clear_drop_preview()
            self._render_current_view()
            self.toast.show_message("移动没有保存成功，请稍后再试", False)
            return
        self._last_move_history.append(snapshot)
        del self._last_move_history[:-20]
        self._rebuild_sidebar()
        self._render_current_view()
        self._set_drag_preview(tool_id, f"已移到「{self._tool_dest_label(tool_id)}」", state="done")

    def _on_toggle_favorite(self, tool_id: str) -> None:
        if not self._custom_mode:
            return
        found = self.catalog.find_tool(tool_id)
        if found is None:
            return
        _category, tool = found
        tool.favorite = not tool.favorite
        self.catalog.save()
        self._render_current_view()
        self.toast.show_message("已收藏置顶" if tool.favorite else "已取消收藏置顶", True)

    def _on_remove(self, tool_id: str) -> None:
        if not self._custom_mode:
            return
        found = self.catalog.find_tool(tool_id)
        if found is None:
            return
        answer = QMessageBox.question(
            self,
            "移除工具",
            f"确定要从工具箱中移除“{found[1].name}”吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer == QMessageBox.Yes and self.catalog.remove_tool(tool_id):
            self._rebuild_sidebar()
            self._render_current_view()
            self.toast.show_message("已移除工具", True)

    def open_tool_dialog(
        self,
        tool_id: Optional[str],
        current_category_id: Optional[str] = None,
        current_section_id: Optional[str] = None,
    ) -> None:
        if not self._custom_mode:
            return
        found = self.catalog.find_tool(tool_id) if tool_id else None
        tool = found[1] if found else None
        category_id = current_category_id or (tool.category_id if tool else self.current_category_id)
        dialog = ToolDialog(
            self.catalog.categories, category_id, tool, self, section_id=current_section_id or ""
        )
        if dialog.exec() != ToolDialog.Accepted:
            return

        new_tool = dialog.result_tool()
        if new_tool.path:
            new_tool.path = resolve_launch_path(new_tool.path) or new_tool.path
        target_category = dialog.selected_category_id
        if tool is None:
            self.catalog.add_tool(target_category, new_tool)
            message = f"已添加 {new_tool.name}"
        else:
            old_category, old_tool = found
            if old_category.id == target_category:
                self.catalog.update_tool(
                    tool_id,
                    name=new_tool.name,
                    description=new_tool.description,
                    path=new_tool.path,
                    args=new_tool.args,
                    placeholder=new_tool.placeholder,
                    # 显式写回全部可编辑字段：ToolDialog 目前复用同一个 Tool 对象，
                    # 但只传 5 个字段的写法太脆，任何一次“先复制再编辑”的改动都会静默丢数据
                    version=new_tool.version,
                    detail=new_tool.detail,
                    icon=new_tool.icon,
                    section_id=new_tool.section_id,
                )
            else:
                self.catalog.remove_tool(tool_id)
                new_tool.id = old_tool.id
                self.catalog.add_tool(target_category, new_tool)
            message = f"已更新 {new_tool.name}"

        self._rebuild_sidebar()
        self._render_current_view()
        self.toast.show_message(message, True)

    def _render_current_view(self) -> None:
        if self.view_stack.currentWidget() is self.scenes_page:
            self.scenes_page.refresh_data()
            return
        self._ensure_custom_drop_targets()
        if self._ball_mini_mode() == "sprite":
            self._sync_sprite_watch()
        if self._searching:
            previous = self._search_index
            self._on_search(self.search_edit.text())
            # 重渲染后恢复键盘选中位置（如启动工具后 usage 变化触发刷新）
            if self._search_results:
                self._search_index = max(0, min(previous, len(self._search_results) - 1))
                self._apply_search_selection()
                self.count_label.setText(f"{self._search_index + 1} / {len(self._search_results)}")
        elif self._smart_view == "usage":
            self._render_usage()
        else:
            self._show_category(self.current_category_id)
        # 这里不清理：列表重绘不代表用户换页，保留已有的移动结果说明。

    def _clear_drop_preview(self) -> None:
        self._drag_preview_source = ""
        for button in self.category_buttons.values():
            button.setProperty("dragPreview", "")
            button.refresh()
        for button in self.findChildren(QPushButton):
            if button.property("customDropTarget"):
                button.setProperty("dragPreview", "")
                button.style().unpolish(button)
                button.style().polish(button)
        if (getattr(self, "_drag_hint", "") or self.custom_banner.property("dragState")) and hasattr(self, "custom_banner"):
            self.custom_banner.setProperty("dragState", "")
            self.custom_banner.style().unpolish(self.custom_banner)
            self.custom_banner.style().polish(self.custom_banner)
            self._drag_hint = ""
            self.banner_tag.setText("拖动整理")
            self.banner_hint.setText(self.CUSTOM_HINT)

    def _clear_move_result(self) -> None:
        if self._custom_mode and (self._drag_hint or self.custom_banner.property("dragState")):
            self._clear_drop_preview()

    def _set_drag_preview(self, source: str, message: str, *, state: str = "") -> None:
        if not self._custom_mode:
            return
        if state != "ready" and self.custom_banner.property("dragState") == "done":
            self._clear_drop_preview()
        self._drag_preview_source = source
        found = self.catalog.find_tool(source)
        source_category = found[0].id if found is not None else ""
        for button in self.category_buttons.values():
            button.setProperty("dragPreview", "源工具" if button.category.id == source_category else "")
            button.refresh()
        self._drag_hint = message
        self.custom_banner.setProperty("dragState", state)
        self.custom_banner.style().unpolish(self.custom_banner)
        self.custom_banner.style().polish(self.custom_banner)
        if state == "done":
            self.banner_tag.setText("已移动")
        elif state == "ready":
            self.banner_tag.setText("拖动整理")
        else:
            self.banner_tag.setText("未能移动")
        self.banner_hint.setText(message)

    # ------------------------------------------------------------------
    # 拖拽导入
    # ------------------------------------------------------------------

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if self.catalog.customization_locked:
            return
        for url in event.mimeData().urls():
            local = url.toLocalFile()
            if local and is_launchable(local):
                event.acceptProposedAction()
                return

    def _import_tool_paths(self, paths: list[str]) -> int:
        """把若干本地路径导入当前分类；已存在的同名路径跳过，返回新增数量。"""
        target_id = (
            self.current_category_id
            if self.current_category_id
            else (self.catalog.categories[0].id if self.catalog.categories else "")
        )
        if not target_id:
            self.toast.show_message("请先创建一个分类再导入工具", False)
            return 0
        existing = {
            os.path.normcase(os.path.abspath(tool.path))
            for category in self.catalog.categories
            for tool in category.tools
            if tool.path
        }
        added = 0
        skipped = 0
        for path in paths:
            bound = resolve_launch_path(path) or path
            key = os.path.normcase(os.path.abspath(bound))
            if key in existing:
                skipped += 1
                continue
            existing.add(key)
            fields = program_fields(bound)
            tool = Tool(
                id=uuid.uuid4().hex[:10],
                name=fields.get("name")
                or Path(bound).stem
                or Path(bound).name
                or Path(path).stem
                or "未命名工具",
                description=fields.get("description", ""),
                path=bound,
                args="",
                icon=None,  # 自动：卡片显示程序自身图标
                placeholder=False,
                version=fields.get("version", ""),
                detail=fields.get("detail", ""),
            )
            self.catalog.add_tool(target_id, tool)
            added += 1
        if added:
            self._clear_smart_state()
            self._rebuild_sidebar()
            self._show_category(target_id)
            suffix = f"，跳过 {skipped} 个重复项" if skipped else ""
            self.toast.show_message(f"已导入 {added} 个工具到当前分类{suffix}", True)
        elif skipped:
            self.toast.show_message(f"这 {skipped} 个工具已经在清单里了", False)
        return added

    def _on_import_tools(self) -> None:
        if self.catalog.customization_locked:
            self.toast.show_message("发布模式下不能导入工具", False)
            return
        menu = QMenu(self)
        menu.addAction("选择程序、Word 文档…", self._import_files)
        menu.addAction("选择文件夹…", self._import_folder)
        menu.exec(self.import_button.mapToGlobal(QPoint(0, self.import_button.height())))

    def _import_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "导入工具", "", FILE_DIALOG_FILTER)
        if paths:
            self._import_tool_paths(paths)

    def _import_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "导入文件夹")
        if path:
            self._import_tool_paths([path])

    def dropEvent(self, event) -> None:  # noqa: N802
        if self.catalog.customization_locked:
            self.toast.show_message("发布模式下不能导入工具", False)
            return
        paths = []
        for url in event.mimeData().urls():
            local = url.toLocalFile()
            if local and is_launchable(local):
                paths.append(local)
        if not paths:
            return
        self._import_tool_paths(paths)

    # ------------------------------------------------------------------
    # 托盘与全局热键
    # ------------------------------------------------------------------

    def _setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        # 关闭窗口只是回到托盘，退出必须走托盘菜单
        QApplication.instance().setQuitOnLastWindowClosed(False)
        tray = QSystemTrayIcon(self)
        tray.setIcon(QIcon(app_icon(64)))
        tray.setToolTip(self.catalog.app_name)
        menu = QMenu()
        menu.addAction(glyph_icon("search", 15), "显示主窗口", self._activate_window)
        menu.addAction(glyph_icon("monitor", 15), "收起到悬浮球", self._collapse_to_ball)
        menu.addSeparator()
        menu.addAction(glyph_icon("close", 15), "退出", lambda: self._confirm_quit("托盘菜单"))
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self._tray = tray

    def _on_tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self._activate_window()

    def _activate_window(self, focus_search: bool = False) -> None:
        if not self._ball_stays():
            self.hide_ball()
        # 从悬浮球回来时窗口还挂着最小化状态，先摘掉再显示，否则会缩着弹回去
        if self.windowState() & Qt.WindowMinimized:
            self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        if not self.isVisible():
            self._show_main_window()
        if self.windowOpacity() < 0.99:
            self._fade_window(0.0, 1.0, 200)
        self.raise_()
        self.activateWindow()
        if focus_search:
            self.search_edit.setFocus()
            self.search_edit.selectAll()

    def summon(self) -> None:
        """外部唤出（第二次启动 / 单实例通知）：直接亮出窗口并聚焦搜索框。"""
        self._activate_window(focus_search=True)

    def boot(self, silent: bool = False, autostart: bool = False) -> None:
        """首帧：按「启动时显示」决定露哪一面。

        三种落法回答的是同一个问题——它开机后该多"吵"：
        主窗口（自己点开时）、悬浮球（在桌面上但不抢焦点）、托盘（完全安静）。

        自启与 --silent 一律走后台：用户这时多半不在电脑前，
        弹一个窗口正对着他的脸是最讨嫌的行为。
        """
        kind = str(self._ui_setting("start_view", "window"))
        if kind not in ("window", "ball", "tray"):
            kind = "window"
        if kind == "ball" and not self._ball_enabled():
            kind = "window"
        if (silent or autostart) and kind == "window":
            kind = "ball" if self._ball_enabled() else "tray"
        if kind == "tray" and self._tray is None:
            # 没有托盘就无处可去：宁可露窗口，也别让它"启动了却找不到"
            kind = "ball" if self._ball_enabled() else "window"

        if kind == "window":
            self._show_main_window()
            self.raise_()
            self.activateWindow()
        elif kind == "ball":
            self.show_ball()
        elif autostart and self._tray is not None:
            self._tray.showMessage(
                self.catalog.app_name,
                "已在后台运行 · 按 Ctrl+Alt+Space 随时唤出",
                QSystemTrayIcon.Information,
                4000,
            )

        if kind != "window" and self._weather_city:
            # 窗口没露脸时没人会去点天气页，但球上的角标得先有数据
            self.weather_page.set_city(self._weather_city)
        QTimer.singleShot(2500, self._check_update_background)

    def _collapse_to_ball(self) -> None:
        """把界面收进悬浮球（未启用悬浮球时退化为最小化到托盘）。"""
        self._save_window_geometry()
        self.hide()
        if self._ball_enabled():
            self.show_ball()
            return
        if self._tray is not None:
            self._tray.showMessage(
                self.catalog.app_name,
                "已收到托盘 · 可在设置中开启桌面悬浮球",
                QSystemTrayIcon.Information,
                2600,
            )

    def _toggle_window(self) -> None:
        if self.isVisible() and self.isActiveWindow():
            self._collapse_to_ball()
        else:
            self._activate_window(focus_search=True)

    def _register_global_hotkey(self) -> None:
        """Ctrl+Alt+Space 全局呼出 / 隐藏（仅 Windows；被占用时静默降级）。"""
        if sys.platform != "win32":
            return
        try:
            import ctypes

            user32 = ctypes.windll.user32
            MOD_CONTROL, MOD_ALT, VK_SPACE = 0x0002, 0x0001, 0x20
            if user32.RegisterHotKey(None, self.HOTKEY_ID, MOD_CONTROL | MOD_ALT, VK_SPACE):
                self._hotkey_filter = GlobalHotkeyFilter(self.HOTKEY_ID, self._toggle_window)
                QApplication.instance().installNativeEventFilter(self._hotkey_filter)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 剪贴板管理器（独立浮层，与悬浮球零耦合）
    # ------------------------------------------------------------------

    def _setup_clipboard(self) -> None:
        """初始化剪贴板监听与浮层，并注册唤出热键（默认 Alt+`）。"""
        data_dir = self.catalog.user_path.parent
        store = ClipboardStore(
            data_dir / "clipboard_history.json",
            max_items=int(self._ui_setting("clip_max_items", 100)),
            exclude_apps=self._clip_exclude_apps(),
            images_enabled=bool(self._ui_setting("clip_images", False)),
            image_max_kb=clamp_image_max_kb(
                self._ui_setting("clip_image_max_kb", DEFAULT_IMAGE_MAX_KB)
            ),
        )
        self._clip_store = store
        for w in store.warnings:
            print(w, file=sys.stderr)
        self._clip_watcher = ClipboardWatcher(store)
        # 关掉粘贴管理器时不监听、也不注册热键（历史仍保留，重新打开即可用）
        if bool(self._ui_setting("clip_enabled", True)):
            self._clip_watcher.bind()
            self._clip_panel = ClipboardPanel(store)
            self._register_clip_hotkey()
        else:
            self._clip_panel = ClipboardPanel(store)  # 面板建好但不注册热键


    def _clip_exclude_apps(self) -> List[str]:
        raw = self._ui_setting("clip_exclude_apps", DEFAULT_EXCLUDE_TEXT)
        if isinstance(raw, (list, tuple)):
            return [str(s) for s in raw if str(s).strip()]
        return [s.strip() for s in str(raw or "").split(",") if s.strip()]

    def _shutdown_clipboard(self) -> None:
        """退出前处理剪贴板历史：按设置清空，否则把 2 秒合并写里攒着的改动落盘。"""
        store = getattr(self, "_clip_store", None)
        if store is None:
            return
        try:
            if bool(self._ui_setting("clip_clear_on_exit", False)):
                store.clear()
            else:
                store.flush()
        except Exception:
            pass

    def _clip_hotkey_parts(self):
        """把设置里的快捷键字符串解析成 (mods, vk)。默认 Alt+`（反引号）。"""
        spec = str(self._ui_setting("clip_hotkey", "alt+`") or "").strip()
        return parse_hotkey(spec)

    def _register_clip_hotkey(self) -> None:
        """注册粘贴面板的全局唤出热键；被占用时静默降级为不可用。"""
        if sys.platform != "win32" or self._clip_panel is None:
            return
        # 先注销旧的热键（改键时避免残留）
        self._unregister_clip_hotkey()
        try:
            import ctypes

            user32 = ctypes.windll.user32
            mods, vk = self._clip_hotkey_parts()
            if user32.RegisterHotKey(None, self.CLIP_HOTKEY_ID, mods, vk):
                self._clip_hotkey_filter = GlobalHotkeyFilter(
                    self.CLIP_HOTKEY_ID, self._clip_panel.toggle
                )
                QApplication.instance().installNativeEventFilter(self._clip_hotkey_filter)
        except Exception:
            pass

    def _unregister_clip_hotkey(self) -> None:
        if self._clip_hotkey_filter is not None:
            try:
                app = QApplication.instance()
                if app is not None:
                    app.removeNativeEventFilter(self._clip_hotkey_filter)
            except Exception:
                pass
            self._clip_hotkey_filter = None
        if sys.platform == "win32":
            try:
                import ctypes

                ctypes.windll.user32.UnregisterHotKey(None, self.CLIP_HOTKEY_ID)
            except Exception:
                pass

    def _apply_clip_settings(self, values: dict) -> None:
        """套用设置面板里粘贴管理器的改动。"""
        # 开关变化时：开→监听+注册热键，关→停监听+注销热键并收起面板
        if "clip_enabled" in values:
            enabled = bool(values["clip_enabled"])
            if self._clip_watcher is not None:
                if enabled:
                    self._clip_watcher.bind()
                else:
                    self._clip_watcher.unbind()
            if enabled:
                self._register_clip_hotkey()
            else:
                self._unregister_clip_hotkey()
                if self._clip_panel is not None:
                    self._clip_panel.hide_panel()
        if self._clip_store is None:
            return
        if "clip_max_items" in values:
            self._clip_store.set_max_items(int(values["clip_max_items"]))
        if "clip_exclude_apps" in values:
            self._clip_store.set_exclude_apps(self._clip_exclude_apps())
        if "clip_images" in values or "clip_image_max_kb" in values:
            self._clip_store.set_images(
                bool(values.get("clip_images", self._clip_store.images_enabled)),
                values.get("clip_image_max_kb", self._clip_store.image_max_kb),
            )
        if "clip_hotkey" in values and bool(self._ui_setting("clip_enabled", True)):
            self._register_clip_hotkey()
        if self._clip_panel is not None:
            self._clip_panel.refresh_theme()

    # ------------------------------------------------------------------
    # 验证码到达提醒：只读系统通知；快捷键只读手机连接并临时复制
    # ------------------------------------------------------------------

    def _setup_otp_alerts(self) -> None:
        self._otp_runtime = OtpRuntime(parent=self)
        self._otp_runtime.newCodes.connect(self._on_otp_codes)
        self._otp_runtime.hotkeyReady.connect(self._on_otp_hotkey_ready)
        self._otp_timer = QTimer(self)
        self._otp_timer.setInterval(1000)
        self._otp_timer.timeout.connect(self._tick_otp_privacy)
        self._otp_timer.start()
        if self._tray is not None:
            self._tray.messageClicked.connect(self._on_tray_message_clicked)
        if bool(self._ui_setting("otp_enabled", True)):
            self._otp_runtime.start()
            self._register_otp_hotkey()

    def _register_otp_hotkey(self) -> None:
        if sys.platform != "win32" or self._otp_runtime is None:
            return
        self._unregister_otp_hotkey()
        try:
            import ctypes

            spec = str(self._ui_setting("otp_hotkey", "ctrl+alt+c") or "ctrl+alt+c")
            mods, vk = parse_hotkey(spec, default_vk=0x43)
            if ctypes.windll.user32.RegisterHotKey(None, self.OTP_HOTKEY_ID, mods, vk):
                self._otp_hotkey_filter = GlobalHotkeyFilter(
                    self.OTP_HOTKEY_ID, self._on_otp_hotkey
                )
                app = QApplication.instance()
                if app is not None:
                    app.installNativeEventFilter(self._otp_hotkey_filter)
        except Exception:
            self._otp_hotkey_filter = None

    def _unregister_otp_hotkey(self) -> None:
        if self._otp_hotkey_filter is not None:
            try:
                app = QApplication.instance()
                if app is not None:
                    app.removeNativeEventFilter(self._otp_hotkey_filter)
            except Exception:
                pass
            self._otp_hotkey_filter = None
        if sys.platform == "win32":
            try:
                import ctypes

                ctypes.windll.user32.UnregisterHotKey(None, self.OTP_HOTKEY_ID)
            except Exception:
                pass

    def _apply_otp_settings(self, values: dict) -> None:
        if self._otp_runtime is None:
            return
        if "otp_enabled" in values:
            enabled = bool(values["otp_enabled"])
            if enabled:
                self._otp_runtime.start()
                self._register_otp_hotkey()
            else:
                self._unregister_otp_hotkey()
                self._otp_runtime.stop()
                self._otp_pending_codes = ()
                self._otp_last_alert_code = None
                self._clear_tracked_otp(clear_clipboard=True)
        elif "otp_hotkey" in values and bool(self._ui_setting("otp_enabled", True)):
            self._register_otp_hotkey()

    def _clear_tracked_otp(self, *, clear_clipboard: bool = True) -> None:
        code = self._otp_clipboard_code
        self._otp_clipboard_code = ""
        self._otp_clipboard_expires_at = 0.0
        if not clear_clipboard or not code:
            return
        try:
            clipboard = QApplication.clipboard()
            if clipboard is not None and clipboard.text() == code:
                clipboard.clear()
        except Exception:
            pass

    def _tick_otp_privacy(self) -> None:
        now = time.time()
        if self._otp_clipboard_code and now >= self._otp_clipboard_expires_at:
            self._clear_tracked_otp(clear_clipboard=True)
        if is_windows_session_locked():
            if self._clip_panel is not None and self._clip_panel.isVisible():
                self._clip_panel.hide_panel()
            return
        pending = self._otp_pending_codes
        self._otp_pending_codes = ()
        if pending and bool(self._ui_setting("otp_enabled", True)):
            active = tuple(c for c in pending if c.expires_at > now)
            if active:
                self._present_otp_alert(active)

    def _on_otp_codes(self, codes) -> None:
        items = tuple(codes or ())
        if not items or not bool(self._ui_setting("otp_enabled", True)):
            return
        if is_windows_session_locked():
            self._otp_pending_codes = items
            return
        self._present_otp_alert(items)

    def _present_otp_alert(self, codes: tuple) -> None:
        now = time.time()
        active = tuple(c for c in codes if c.expires_at > now)
        if not active:
            return
        latest = active[0]
        self._otp_last_alert_code = latest
        self._otp_last_alert_at = time.monotonic()
        hotkey = human_hotkey(str(self._ui_setting("otp_hotkey", "ctrl+alt+c") or "ctrl+alt+c"))
        if self._tray is not None and QSystemTrayIcon.supportsMessages():
            extra = f"（另有 {len(active) - 1} 个新验证码）" if len(active) > 1 else ""
            # 通知只写来源与动作，数字留在内存里等点击/快捷键复制。
            self._tray.showMessage(
                f"新验证码 · {latest.service}",
                f"点此复制验证码，或按 {hotkey}{extra}",
                QSystemTrayIcon.Information,
                9000,
            )
        else:
            self.toast.show_message(f"新验证码 · {latest.service}，按 {hotkey} 复制", True)

    def _on_tray_message_clicked(self) -> None:
        code = self._otp_last_alert_code
        if code is None or time.monotonic() - self._otp_last_alert_at > 15.0:
            return
        if not bool(self._ui_setting("otp_enabled", True)) or is_windows_session_locked():
            return
        if code.expires_at <= time.time():
            self._otp_last_alert_code = None
            self._notify_otp_feedback("验证码已过期", "可以稍后重试或重新获取验证码")
            return
        self._copy_otp_code(code)

    def _on_otp_hotkey(self) -> None:
        if self._otp_runtime is None or not bool(self._ui_setting("otp_enabled", True)):
            return
        if is_windows_session_locked():
            return
        self._otp_runtime.request_hotkey_read()

    def _on_otp_hotkey_ready(self, snapshot) -> None:
        if not bool(self._ui_setting("otp_enabled", True)) or is_windows_session_locked():
            return
        now = time.time()
        codes = tuple(
            c for c in (getattr(snapshot, "codes", ()) or ())
            if c.expires_at > now and c.sent_at <= now + 120
        )
        if not codes and self._otp_runtime is not None:
            codes = tuple(c for c in self._otp_runtime.peek_active() if c.expires_at > now)
        if not codes:
            self._notify_otp_feedback("暂无有效验证码", "请确认手机连接已打开并收到短信")
            return
        latest = max(codes, key=lambda c: (c.sent_at, c.expires_at))
        self._copy_otp_code(latest)

    def _notify_otp_feedback(self, title: str, message: str) -> None:
        if self._tray is not None and QSystemTrayIcon.supportsMessages():
            self._tray.showMessage(title, message, QSystemTrayIcon.Information, 2400)
        else:
            self.toast.show_message(f"{title}：{message}", True)

    def _copy_otp_code(self, code) -> None:
        if self._clip_store is None:
            self._notify_otp_feedback("暂时无法复制", "粘贴管理器尚未就绪")
            return
        try:
            ok = self._clip_store.copy_sensitive(code.code)
        except Exception:
            ok = False
        if not ok:
            self._notify_otp_feedback("暂时无法复制", "剪贴板当前不可用")
            return
        self._otp_clipboard_code = code.code
        self._otp_clipboard_expires_at = code.expires_at
        seconds = max(1, int(code.expires_at - time.time()))
        self._notify_otp_feedback(
            f"验证码已复制 · {code.service}",
            f"约 {seconds} 秒内有效；到期自动清除，不进粘贴历史",
        )

    def _shutdown_otp_alerts(self) -> None:
        self._unregister_otp_hotkey()
        if self._otp_timer is not None:
            try:
                self._otp_timer.stop()
            except Exception:
                pass
        if self._otp_runtime is not None:
            try:
                self._otp_runtime.stop()
            except Exception:
                pass
        self._otp_last_alert_code = None
        self._otp_pending_codes = ()
        self._otp_clipboard_code = ""
        self._otp_clipboard_expires_at = 0.0

    def _log_exit(self, source: str) -> None:
        """记录退出请求来源，便于区分「误触/主动退出」和「真崩溃」。"""
        try:
            import time as _time

            with open(_CRASH_LOG_PATH, "a", encoding="utf-8") as fh:
                fh.write(
                    f"\n===== quit requested: {source} "
                    f"@ {_time.strftime('%Y-%m-%d %H:%M:%S')} =====\n"
                )
                fh.flush()
        except Exception:
            pass

    def _confirm_quit(self, source: str) -> None:
        """退出前二次确认，防止误触（悬浮球/托盘的『退出』一点就走）。

        用户可在弹窗里勾「默认不再提醒」，偏好记到 state.json；之后退出
        直接走。想恢复确认框，去设置→交互里把「退出前二次确认」打开。
        """
        self._log_exit(f"{source} (请求退出)")
        # 已设不再提醒：跳过确认，直接退出（设置面板是唯一恢复入口）
        if not bool(self.catalog.ui.get("confirm_quit", True)):
            self._log_exit(f"{source} (已设不再提醒，直接退出)")
            self._quit_app()
            return
        # 自定义无边框对话框：默认焦点在「取消」，回车/Esc 都不退出，
        # 必须主动点危险色的「退出」——比系统 QMessageBox 更贴合工具箱语言。
        remember = False
        try:
            confirmed, remember = QuitDialog.ask(self)
        except Exception:
            # 自绘对话框万一出问题，退回系统确认框，绝不让"退出"功能失效
            confirmed = QMessageBox.question(
                self,
                "退出黄拉丁工具箱",
                "确定要完全退出吗？\n\n退出后悬浮球与粘贴面板都会关闭。",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            ) == QMessageBox.Yes
        if confirmed:
            # 勾了「不再提醒」：先落盘，再退——务必在 _quit_app 之前写，
            # 否则退出流程可能来不及保存这次的偏好
            if remember:
                self._store_ui_settings({"confirm_quit": False})
            self._log_exit(f"{source} (用户确认退出, 不再提醒={remember})")
            self._quit_app()

    def _quit_app(self) -> None:
        if getattr(self, "weekly_page", None) is not None:
            self.weekly_page.commit_pending_message()
        self._save_window_geometry()
        self._shutdown_scenes()
        # 退出时自动安装：只在用户正常退出、且已有下载验签通过的新版时触发。
        # 专注进行中不打断计时；本次跳过，下次退出再尝试。导入备份的重启和
        # 更新 worker 的启动自检都不会走到这里。
        self._maybe_auto_install_on_exit()
        self._force_quit = True
        if sys.platform == "win32":
            try:
                import ctypes

                ctypes.windll.user32.UnregisterHotKey(None, self.HOTKEY_ID)
            except Exception:
                pass
        if self._tray is not None:
            self._tray.hide()
        self._stop_agent_watch()
        self._stop_sprite_watch()
        # 硬件页的 WMI 扫描/温度探测都跑在 QThread：扫描常常要 1–3 秒，
        # 退出时不收，进程收尾会 abort（0xC0000409）
        try:
            self.hardware_page.shutdown()
        except Exception:
            pass
        self._shutdown_otp_alerts()
        self._unregister_clip_hotkey()
        if self._clip_watcher is not None:
            self._clip_watcher.unbind()
        if self._clip_panel is not None:
            self._clip_panel.hide_panel()
            self._clip_panel.close()
        if self._ball is not None:
            self._ball.close()
        QApplication.instance().quit()

    def closeEvent(self, event) -> None:  # noqa: N802
        if getattr(self, "weekly_page", None) is not None:
            self.weekly_page.commit_pending_message()
        self._save_window_geometry()
        if self._force_quit:
            # 自检/强制退出不经过 _quit_app，线程得在这里收掉：否则窗口析构后
            # QThread 仍在 run()，Qt 在进程收尾时会直接 abort（0xC0000409）
            self._shutdown_scenes()
            self._stop_agent_watch()
            self._stop_sprite_watch()
            try:
                self.hardware_page.shutdown()
            except Exception:
                pass
            self._shutdown_otp_alerts()
            event.accept()
            return
        # 设置里关掉「关闭时最小化到托盘」→ 关闭即退出
        if not self._ui_setting("close_to_tray", True):
            self._log_exit("主窗口关闭按钮 (close_to_tray=False)")
            event.accept()
            self._quit_app()
            return
        # 点关闭 = 收进悬浮球 / 托盘；退出走托盘菜单
        event.ignore()
        self.hide()
        if self._ball_enabled():
            self.show_ball()
            return
        if self._tray is not None and not self._tray_hint_shown:
            self._tray_hint_shown = True
            self._tray.showMessage(
                self.catalog.app_name,
                "已最小化到托盘 · Ctrl+Alt+Space 随时呼出",
                QSystemTrayIcon.Information,
                3000,
            )

    # ------------------------------------------------------------------
    # 窗口与主题
    # ------------------------------------------------------------------

    def _screen_for_rect(self, rect: QRect):
        """挑与这个矩形交集面积最大的屏幕；都不相交时视为在主屏。"""
        best = None
        best_area = 0
        for screen in QApplication.screens():
            area = rect.intersected(screen.availableGeometry())
            hit = max(0, area.width()) * max(0, area.height())
            if hit > best_area:
                best, best_area = screen, hit
        if best is None:
            best = QApplication.primaryScreen()
        return best

    def _restore_window_geometry(self) -> None:
        """恢复上次关闭时的窗口大小、位置与最大化状态。"""
        raw = self.catalog.ui.get("window_geometry")
        if isinstance(raw, (list, tuple)) and len(raw) == 4:
            try:
                x, y, width, height = (int(value) for value in raw)
            except (TypeError, ValueError):
                x = y = width = height = 0
            if width >= 200 and height >= 150:
                rect = QRect(x, y, width, height)
                screen = self._screen_for_rect(rect)
                if screen is not None:
                    available = screen.availableGeometry()
                    self.setGeometry(
                        fit_window_geometry(
                            rect,
                            available,
                            self.minimumWidth(),
                            self.minimumHeight(),
                        )
                    )
        self._restore_maximized = bool(self.catalog.ui.get("window_maximized", False))
        self._last_maximized = self._restore_maximized

    def _save_window_geometry(self) -> None:
        """把窗口几何写进 state.json；值没变就不碰磁盘。"""
        if self._skip_save_on_quit or not self._geometry_ready:
            return
        if not (self.isVisible() or self.isMinimized()):
            return
        minimized = self.isMinimized()
        maximized = self._last_maximized if minimized else self.isMaximized()
        rect = self.normalGeometry() if (maximized or minimized) else self.geometry()
        if rect.width() < 200 or rect.height() < 150:
            return
        values = {
            "window_geometry": [rect.x(), rect.y(), rect.width(), rect.height()],
            "window_maximized": bool(maximized),
        }
        if (
            self.catalog.ui.get("window_geometry") != values["window_geometry"]
            or bool(self.catalog.ui.get("window_maximized", False)) != values["window_maximized"]
        ):
            self._store_ui_settings(values)

    def _schedule_window_geometry_save(self) -> None:
        if self._geometry_ready and self.isVisible() and not self.isMinimized():
            self._geometry_timer.start()

    def _show_main_window(self) -> None:
        """显示主窗；若是上次最大化退出，则在第一次露出时还原。"""
        restore_maximized = self._restore_maximized
        self._restore_maximized = False
        if restore_maximized:
            self.showMaximized()
        else:
            self.show()

    def moveEvent(self, event) -> None:  # noqa: N802
        super().moveEvent(event)
        self._schedule_window_geometry_save()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._schedule_window_geometry_save()

    def toggle_maximized(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()
        self.title_bar.update_maximize_icon()

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802
        if event.type() == QEvent.WindowStateChange:
            margins = (0, 0, 0, 0) if self.isMaximized() else SHADOW_MARGINS
            self.layout().setContentsMargins(*margins)
            self._shadow_cache = None
            self.title_bar.update_maximize_icon()
            if not self.isMinimized():
                self._last_maximized = self.isMaximized()
            self._schedule_window_geometry_save()
            if self.isMinimized():
                # 最小化时不发送 hideEvent，硬件页的时钟得在这个时机手动停掉
                self.hardware_page.set_live(False)
                # 等系统的最小化动画走完再收，直接 hide 会和动画抢
                QTimer.singleShot(0, self._settle_after_minimize)
            else:
                self._sync_hardware_live()
        super().changeEvent(event)

    def _settle_after_minimize(self) -> None:
        """最小化和关闭同一个归宿：收进悬浮球，而不是缩进任务栏。

        没开悬浮球时保持系统默认行为，窗口留在任务栏里。
        """
        if not self.isMinimized() or not self._ball_enabled():
            return
        self._save_window_geometry()
        self.hide()
        self.show_ball()

    def toggle_theme(self) -> None:
        Theme.toggle()  # system 模式下会自动转为固定模式，记住用户这次覆盖
        self._store_ui_settings({"dark": Theme.dark, "theme_mode": Theme.theme_mode})
        self._apply_theme()

    def _on_system_scheme_changed(self, scheme=None) -> None:
        """Windows 配色方案变化：仅「跟随系统」模式下同步界面。"""
        if Theme.theme_mode != "system":
            return
        if not Theme.sync_system_dark():
            return
        self._apply_theme()
        if self._settings_dialog is not None:
            QTimer.singleShot(0, self._settings_dialog.refresh_theme)

    # ------------------------------------------------------------------
    # 投影
    # ------------------------------------------------------------------

    def paintEvent(self, event) -> None:  # noqa: N802
        if self.isMaximized():
            return  # 铺满屏幕时没有"桌面"可投影，留白也已经是 0
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._shadow_pixmap())

    def _shadow_pixmap(self) -> QPixmap:
        """整窗投影：画在容器之下，按尺寸缓存，只有改大小/换主题才重算。

        不用 QGraphicsDropShadowEffect：它的模糊会被父控件边界裁掉，
        只剩贴着窗口的一条硬边，暗部还会裂成同心色阶。
        """
        key = (
            self.width(),
            self.height(),
            Theme.dark,
            round(self.devicePixelRatioF(), 2),
        )
        if self._shadow_cache is not None and self._shadow_key == key:
            return self._shadow_cache
        ratio = self.devicePixelRatioF()
        pixmap = art.device_pixmap(self.width(), self.height(), ratio)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)
        art.draw_soft_shadow(
            painter,
            QRectF(self.container.geometry()),
            1.0,
            Theme.dark,
            spread=20.0,
            dy=6.0,
            radius=12.0,
            strength=0.85,
        )
        painter.end()
        self._shadow_cache = pixmap
        self._shadow_key = key
        return pixmap

    def _apply_theme(self) -> None:
        """重刷已创建的自绘控件与样式表——切换主题、改设置后都走这里。

        预览只刷新当前页和弹窗承担外观更新的控件；不打断页面日志输入、
        滚动位置，也不为每个相关设置重建未显示的硬件/活动页面。
        """
        sheet = stylesheet()
        # 日志/剪贴板等内嵌控件的行样式从 QApplication 继承，这里变化会波及
        # 它们；主窗只重放自有面板的 QSS，不重置整个应用的全部内联样式。
        changed = getattr(self, "_theme_sheet", None) != sheet
        self._theme_sheet = sheet
        if changed:
            self.setStyleSheet(sheet)
            self.custom_banner.style().unpolish(self.custom_banner)
            self.custom_banner.style().polish(self.custom_banner)
        self._refresh_theme_chrome()
        if changed:
            # 仅处理已建好的自绘页面；尚未打开的数据无需为预览造一份。
            for page in (self.hardware_page, self.activity_page, self.weather_page):
                if page.isVisible():
                    page.refresh()
            if self.hydration_page.isVisible():
                self.hydration_page.refresh_theme()
            for button in self.category_buttons.values():
                button.refresh()
        self._shadow_cache = None  # 换主题要重算投影（明暗两套 alpha 差一倍）
        self._shadow_key = None
        if self._ball is not None:
            self._ball.update()
        if changed:
            self._refresh_visible_shell(rebuild=True)
        self.update()

    def _refresh_theme_chrome(self) -> None:
        """更换品牌图标的路径不替代画笔、外壳和页签的换色。"""
        self.brand_icon.setPixmap(app_icon(42))
        if self._tray is not None:
            self._tray.setIcon(QIcon(app_icon(64)))
        QApplication.instance().setWindowIcon(QIcon(app_icon(256)))
        self.title_bar.refresh()
        self._apply_text_colors()
        self.hardware_nav.update()
        self.usage_nav.update()
        self.scenes_nav.update()

    def _refresh_visible_shell(self, *, rebuild: bool) -> None:
        """在当前页重绘换色内容；保留搜索输入、列表结构与控件状态。"""
        if not rebuild:
            return
        if self.view_stack.currentWidget() is self.scenes_page:
            self.scenes_page.refresh_theme()
            return
        if self.view_stack.currentWidget() is self.weekly_page:
            self.weekly_page.refresh()
            return
        if self._searching:
            previous = self._search_index
            self._on_search(self.search_edit.text())
            if self._search_results:
                self._search_index = max(0, min(previous, len(self._search_results) - 1))
                self._apply_search_selection()
                self.count_label.setText(f"{self._search_index + 1} / {len(self._search_results)}")
        elif self._smart_view == "usage":
            self._render_usage()
        elif self.current_category_id:
            self._show_category(self.current_category_id)

    def _apply_text_colors(self) -> None:
        p = Theme.palette()
        self.brand_title.setStyleSheet(f"color:{p.text}; background:transparent;")
        self.brand_subtitle.setStyleSheet(f"color:{p.text_tertiary}; background:transparent;")
        self.section_label.setStyleSheet(f"color:{p.text_tertiary}; background:transparent;")
        self.footer_label.setStyleSheet(f"color:{p.text_tertiary}; background:transparent;")
        self.header_title.setStyleSheet(f"color:{p.text}; background:transparent;")
        self.header_subtitle.setStyleSheet(f"color:{p.text_secondary}; background:transparent;")
        self.count_label.setStyleSheet(
            f"color:{p.text_secondary}; background:transparent; font-weight:500;"
        )
        self._refresh_empty_state_icon()
        self.separator.setStyleSheet(f"background:{p.separator}; border:none;")
        self.banner_icon.setPixmap(icon_pixmap(glyph_icon("edit", 19, p.accent), 19))
        self.add_category_button.setIcon(glyph_icon("plus", 15, p.text_secondary))
        for button, icon_name, color in (
            (self.add_tool_button, "plus", p.accent_text),
            (self.new_category_button, "folder", p.text_secondary),
            (self.import_button, "arrow", p.text_secondary),
            (self.repair_button, "wrench", p.text_secondary),
        ):
            button.setIcon(glyph_icon(icon_name, 14, color))
            button.setIconSize(QSize(14, 14))
        self.exit_custom_button.setIconSize(QSize(14, 14))

        # 使用记录页的两段标题与占位提示
        for label in (self.frequent_title, self.recent_title):
            label.setStyleSheet(f"color:{p.text}; background:transparent;")
        for label in (
            self.frequent_hint,
            self.recent_hint,
            self.frequent_count,
            self.recent_count,
            self.frequent_empty,
            self.recent_empty,
        ):
            label.setStyleSheet(f"color:{p.text_tertiary}; background:transparent;")
