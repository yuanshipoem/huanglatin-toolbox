"""
黄拉丁工具箱 · Huanglatin Toolbox

一个 macOS 风格的分类工具启动器骨架。
数据驱动：分类与工具条目来自 data/tools.json，用户改动写入用户数据目录
（Windows 默认 %APPDATA%\\HuangLatinToolbox，可用 --data-dir 覆盖）。
"""

from __future__ import annotations

import faulthandler
import os
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

if "--apply-update" in sys.argv[1:]:
    # 自更新 worker：不初始化 Qt、不建窗口、不碰单实例锁，只负责替换与启动自检。
    try:
        from core.self_update import run_update_job

        _index = sys.argv.index("--apply-update")
        _result = run_update_job(Path(sys.argv[_index + 1]))
        raise SystemExit(0 if _result.get("status") == "installed" else 1)
    except SystemExit:
        raise
    except Exception:
        raise SystemExit(1)

from core.paths import resolve_data_dir  # noqa: E402  （只依赖标准库，必须在 Qt 之前）

# 用户数据放用户目录：onefile 打包后程序目录是临时解压目录，写进去重启就丢；
# 装在 Program Files 时普通用户也没有写权限。这里在 Qt 初始化前先定好目录。
DATA_DIR = resolve_data_dir(sys.argv, ROOT)

# Qt 回调（paintEvent / 信号槽 / 原生事件过滤器）里抛出的 Python 异常会穿过
# C++ 边界，导致进程以 0xC0000409 静默 abort（连带 Qt6Core.dll 崩溃），
# stderr 里连 traceback 都没有。把 faulthandler 指向真实文件 + 兜底 excepthook，
# 让每一次崩溃都留下可定位的 Python 堆栈，而不是只有一个 Windows 错误码。
_CRASH_LOG = DATA_DIR / "crash.log"
CRASH_LOG_LIMIT = 512 * 1024  # 单份崩溃日志上限，超过就轮转一份，避免无限长


def _rotate_crash_log(path: Path, limit: int = CRASH_LOG_LIMIT) -> None:
    """启动时若上一份日志过大，改名留一份旧档；失败也不影响主流程。"""
    try:
        if path.exists() and path.stat().st_size > limit:
            backup = path.with_name(path.name + ".1")
            if backup.exists():
                backup.unlink()
            path.replace(backup)
    except OSError:
        pass


_rotate_crash_log(_CRASH_LOG)
try:
    _CRASH_LOG.parent.mkdir(parents=True, exist_ok=True)
    faulthandler.enable(file=open(_CRASH_LOG, "a", encoding="utf-8", buffering=1))
except Exception:
    try:
        faulthandler.enable()
    except Exception:
        pass


def _excepthook(exc_type, exc, tb) -> None:  # noqa: ANN001
    try:
        with open(_CRASH_LOG, "a", encoding="utf-8") as fh:
            fh.write("\n===== uncaught exception =====\n")
            traceback.print_exception(exc_type, exc, tb, file=fh)
            fh.flush()
    except Exception:
        pass
    # 保留默认行为（stderr）
    sys.__excepthook__(exc_type, exc, tb)


sys.excepthook = _excepthook

try:
    import PySide6  # noqa: F401
except ImportError:
    print("缺少依赖 PySide6，请先运行：pip install -r requirements.txt", file=sys.stderr)
    sys.exit(1)

from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtGui import QFont, QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from core.backup import auto_backup
from core.models import Catalog
from ui.main_window import MainWindow
from ui.single_instance import SingleInstance
from ui.splash import SplashScreen
from ui.theme import Theme, app_icon, stylesheet
from ui.widgets import set_card_tips_enabled


def _parse_start_args(argv: list[str]) -> tuple[bool, bool, float]:
    """只认自己的三个启动参数，其余（Qt 的）照旧透传。

    - `--autostart`  由开机自启项拉起；用来判定要不要提示"我在后台"、要不要延迟
    - `--silent`     硬保险：无论设置成什么，都不弹主窗
    - `--delay N`    显式延迟（调试用；正常走设置里的"启动延迟"）
    """
    silent = "--silent" in argv
    autostart = "--autostart" in argv
    delay = 0.0
    for index, arg in enumerate(argv):
        raw = None
        if arg == "--delay" and index + 1 < len(argv):
            raw = argv[index + 1]
        elif arg.startswith("--delay="):
            raw = arg.split("=", 1)[1]
        if raw is not None:
            try:
                delay = max(0.0, min(120.0, float(raw)))
            except (TypeError, ValueError):
                delay = 0.0
    return silent, autostart, delay


def main() -> None:
    from core.self_update import complete_health_check, parse_health_token

    health_token = parse_health_token(sys.argv)
    if health_token:
        # 自检实例只写回执：不启动更新恢复、检查、下载或退出安装。
        os.environ["HUANGLATIN_HEALTH_CHECK"] = "1"
    silent, autostart, cli_delay = _parse_start_args(sys.argv)
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("黄拉丁工具箱")
    app.setWindowIcon(QIcon(app_icon(256)))

    # 全局灰度反走样。125% / 150% 缩放 + 半透明窗口下，Windows 的 ClearType
    # 会给每一笔字的左右沿加红蓝边（"彩边"）。这里定下默认字体策略，
    # 之后所有 QFont() / 样式表派生出来的字体都会继承——不用挨个改 40 处。
    base_font = QFont()
    base_font.setStyleStrategy(
        QFont.StyleStrategy.NoSubpixelAntialias | QFont.StyleStrategy.PreferAntialias
    )
    app.setFont(base_font)

    if health_token:
        # 升级自检只验证「新程序能解包并拉起 Qt 事件循环」；不加载主窗口的
        # 托盘、热键、天气、场景、Agent 监视线程和用户数据。旧版本把自检
        # 送进完整主窗口，窗关闭后仍在析构期触发 Qt6Core 0xC0000409，使
        # worker 把已安装的新版误判为损坏并回滚。轻量自检退出清晰、可重复，
        # 且主窗口依赖在模块导入时已经全部验证可用。
        if not complete_health_check(health_token):
            raise SystemExit(1)
        QTimer.singleShot(0, app.quit)
        raise SystemExit(app.exec())

    # 单实例：第二次启动只把已有窗口叫到前台，避免两个进程同时写数据文件
    # HUANGLATIN_INSTANCE_KEY 只给并行测试/打包冒烟用，正式用户保持默认 key。
    instance_key = os.environ.get("HUANGLATIN_INSTANCE_KEY", "huanglatin-toolbox")
    instance = SingleInstance(instance_key)
    if not instance.acquire():
        if not instance.notified:
            # 旧实例拿着锁却没应答（卡在模态框、正在启动）：说清楚，别静默退出
            QMessageBox.warning(
                None,
                "黄拉丁工具箱",
                "检测到已经有一份在运行，但没能把它的窗口叫出来。\n"
                "它可能正卡在某个对话框里——请在任务管理器里结束 python.exe 后重试。",
            )
        sys.exit(0)

    # 自动备份是纯文件操作，放在创建主窗口前；失败不影响启动
    auto_backup(DATA_DIR)

    catalog = Catalog(
        default_path=ROOT / "data" / "tools.json",
        user_path=DATA_DIR / "user_tools.json",
        state_path=DATA_DIR / "state.json",
    )

    # 先读用户设置，再套样式表：主题与悬浮框开关必须在第一帧就生效
    ui_settings = dict(catalog.ui)
    Theme.apply_settings(ui_settings)
    Theme.logo = ui_settings.get("logo", "default")
    set_card_tips_enabled(ui_settings.get("show_tips", True))
    app.setStyleSheet(stylesheet())

    app.aboutToQuit.connect(instance.release)

    # 「启动延迟」只对开机自启生效：手动点开还等 30 秒就没道理了
    delay = cli_delay
    if delay <= 0 and autostart:
        try:
            delay = max(0.0, min(120.0, float(catalog.ui.get("start_delay", 0) or 0)))
        except (TypeError, ValueError):
            delay = 0.0

    state: dict = {"window": None, "splash": None}

    def finish_boot() -> None:
        """启动页淡出结束后，才真正把工具箱界面亮出来。"""
        window = state["window"]
        if window is None:
            return
        # 首帧显示什么由主窗口按「启动时显示」决定，不再无条件 show()
        window.boot(silent=silent, autostart=autostart)
        # 清单回退 / 文件损坏这类问题不能只写日志——用户得知道发生了什么
        if catalog.warnings:
            print("\n".join(catalog.warnings), file=sys.stderr)
            if window.isVisible():
                window.toast.show_message(catalog.warnings[0], False)

    def build_window(progress=None) -> None:
        """构造主窗口；慢的话由启动页的进度条盖住这段等待。"""
        splash = state["splash"]
        failed = False
        try:
            window = MainWindow(catalog, progress=progress)
            instance.activated.connect(window.summon)
            state["window"] = window
        except Exception:
            failed = True
            traceback.print_exc()
            QMessageBox.critical(
                None,
                "黄拉丁工具箱",
                f"界面初始化失败，详情见：\n{_CRASH_LOG}",
            )
            app.quit()
        finally:
            # 无论构造成功与否都要收掉启动页，绝不让用户卡在启动画面
            if splash is not None:
                if failed:
                    splash.finish_now()
                else:
                    splash.mark_ready()

    def do_start() -> None:
        # 静默启动（后台自启）没人看，跳过启动页，直接造窗口
        if silent:
            build_window()
            finish_boot()
            return
        splash = SplashScreen()
        state["splash"] = splash
        splash.finished.connect(finish_boot)
        splash.show()
        # 先画第一帧，用户立刻看到启动页，再开始较慢的窗口构造
        app.processEvents()

        def pump_boot(fraction: float, label: str) -> None:
            """主窗口分阶段构造时刷新启动页，别让动画在同步构造期间冻住。"""
            splash.advance(fraction, label)
            # 只让定时器和重绘跑，不处理用户输入：启动尚未就绪时点击不该生效
            app.processEvents(QEventLoop.ExcludeUserInputEvents)
            splash.repaint()

        build_window(progress=pump_boot)

    if delay > 0:
        # 不阻塞事件循环：先把 app 跑起来，到点再建界面
        QTimer.singleShot(int(delay * 1000), do_start)
    else:
        do_start()

    exit_code = app.exec()
    window = state.get("window")
    if window is not None and bool(getattr(window, "_restart_requested", False)):
        # 导入备份后重新拉起一份干净的进程，避免旧内存状态覆盖刚写入的数据。
        # 同一份数据目录的 --data-dir 等参数原样带过去。
        import subprocess

        frozen = bool(getattr(sys, "frozen", False))
        if frozen:
            command = [sys.executable] + list(sys.argv[1:])
            workdir = str(Path(sys.executable).resolve().parent)
        else:
            command = [sys.executable, str(ROOT / "main.py")] + list(sys.argv[1:])
            workdir = str(ROOT)
        try:
            subprocess.Popen(
                command,
                cwd=workdir,
                env=os.environ.copy(),
                close_fds=True,
            )
        except OSError as exc:
            print(f"无法重新启动工具箱：{exc}", file=sys.stderr)
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
