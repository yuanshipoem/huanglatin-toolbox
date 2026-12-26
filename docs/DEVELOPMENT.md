# 开发与维护

> 本文面向开发者与维护者：本地运行、测试、目录结构和数据安全约定。发布流程见 [RELEASING.md](RELEASING.md)，功能说明见 [USER-GUIDE.md](USER-GUIDE.md)。

## 运行

```bash
pip install -r requirements.txt
python main.py
```

工作区已准备 `.venv` 虚拟环境，也可以直接双击 `run.bat` 启动。

界面预览：`preview/light.png`（浅色）、`preview/dark.png`（深色）、`preview/custom.png`（自定义模式）、`preview/dialog.png`（编辑对话框）、`preview/hardware.png`（硬件检测）、`preview/hydration_light.png` 等喝水页预览、`preview/splash_theme_*.png` 启动页四主题。

## 测试与质量

```bash
pip install -r requirements-dev.txt
python -m pytest                 # 核心/存储/剪贴板/喝水/Agent 监视/启动页单元测试
python tools/preflight.py        # 提交前快检：编译 + 单元 + UI 自检，一条命令
python tools/selfcheck.py        # 真实离屏 UI 与持久化冒烟
```

- `tests/conftest.py` 提供一次性的离屏 `QApplication`；测试不会读写真实用户数据。
- `.github/workflows/ci.yml` 在 Windows runner 上跑 `pytest` 与 `selfcheck.py`（`QT_QPA_PLATFORM=offscreen`）。
- `requirements-dev.txt` 只比运行时多一个 `pytest`（含 pytest-qt）。
- 单元测试覆盖：数据模型与旧数据迁移、剪贴板与置顶、验证码识别与过期、手机连接只读解析与降级、验证码卡片倒计时/收起/不落盘、Windows 通知过滤/基线去重/过期与短信回退、快捷键解析、后台提醒运行时启停、喝水记录与跨天、启动器格式、Agent 状态机、启动页阶段推进与淡出、剪贴板面板键盘操作、自定义模式卡片徽标与对话框名称校验、无边框主窗八方向缩放与圆角内容面。

粘贴面板的手机验证码通过可选依赖 `uiautomation`（及其 `comtypes`）读取 Windows「手机连接」窗口的当前会话预览；导入是延迟的，只在面板显示时于后台线程只读。读取失败、窗口缺失或依赖未装都会降级为不显示卡片，不记录原始界面文本。验证码只驻留内存，点按时调用 `ClipboardStore.copy_sensitive()` 写系统剪贴板，不调用会记历史的 `record()`。打包配置显式收集这两项依赖。

验证码到达提醒由 `core/otp_alerts.py`（通知记录投影、手机连接身份过滤、基线/去重/过期监控、WinRT 读取、WTS 锁屏探测，全部与 Qt 解耦）与 `ui/otp_runtime.py`（后台轮询线程、Qt 信号、热键时短生命周期只读 UIAutomation 线程）组成；主窗只负责托盘通知、点击/热键复制、剪贴板到期清理与设置。系统通知内容只在内存中投影且 `repr=False`，绝不打印或写文件；提醒正文只含服务名与快捷键提示。新码按 `(来源服务, 验证码)` 在有效期内只提醒一次，启动时已有验证码只建基线不补提醒。WinRT 通知需 `winrt-runtime` 与对应的 Windows WinRT 投影包（见 `requirements.txt`）；权限未授予、接口缺失或拒绝时回退到已有的 `PhoneLinkCodeReader`，不阻断启动。锁屏用 `WTSQuerySessionInformationW(WTSSessionInfoEx)` 的 `SessionFlags`（偏移 +8）判断，失败按未锁屏保守降级；锁屏时不展示新提醒、不响应热键复制，解锁时只补发仍有效的提醒。`ClipboardStore.copy_sensitive()` 只写系统剪贴板，主窗跟踪该临时码并在到期时仅当剪贴板仍等于它才清除，且不调用 `record()`。

周报由 `core/weekly.py`（自然周与日汇总、跨午夜区间切分、基线、去重、周快照、回应与留言、Markdown 与备份合并）、`ui/weekly_page.py`（周报、往期切换、回应/留言输入与导出入口）和 `ui/weekly_export.py`（自包含可打印 HTML、QPainter 一页 PNG、导出选项对话框）组成，主窗每分钟用 `WeeklyReportStore.sync` 从清单、`SpriteTracker.writing_daily_series` 与 `AgentActivityLog` 取数。读取或合并坏账本时不覆盖原文件；无基线的首次启用和重新开启周报只统计之后的新增，历史缺漏在页脚标明。跨周运行的工具或 Agent 区段在结束后回写对应日汇总并更新已有快照，但不改写已导出文件。周报只存聚合数字、回应与留言，不存文档名、会话标题或读取内容；用户清空活动记录或关闭周报又重新开启时，同步重置跟踪基线，避免把旧累计灌回来。所有基准依赖传入的 `now`，核心测试不依赖系统时钟。界面沿用当前主题的纸色、墨色与强调色：头图只用一个深色块，周数水印只作版式装饰；三组事实共用一张卡并以细分隔线分段，页宽不足 900px 时改纵向布局；节律卡只区分「有记录 / 无记录」，不为各天着色评分。文案与颜色均不表示同时发生的工具运行、写作和 Agent 忙碌时间可以相加，静默空白周不生成空提醒。

回应按周键绑定，仅当该周回顾带回了上一周的留言才显示；可选「还在做 / 做了些 / 先放下」，可再补至多 160 字，写盘失败保留草稿。复制、切周、打开往期、导出和离开页面都会先尝试保存两份草稿，任一失败就阻止切走或导出。往期入口直接读取已有快照，不重新计算；方向键在输入框中让位给光标。导出默认包含留言和工具名，但选项可关闭；无论哪种格式都不包含原始文档名、会话标题、路径或通知正文。可打印 HTML 完全离线、内联样式并转义所有内容；PNG 采用固定的纸色排版，不依赖当前窗口大小或主题；三种格式写盘失败均返回失败并提示。

主窗缩放由 `ui/main_window.py` 的手动事件过滤器实现：`resize_edges_at` 计算可见边角命中，`resized_window_geometry` 钉住对边并限制在 980×640；交互控件的祖先链不参与起拖。PySide6 中空边集写成 `Qt.Edge(0)`（`Qt.Edges()` 会抛 `TypeError`），`Qt.Edges` 仅作类型注解。主题里 `#content` 必须保持透明，圆角统一由带投影的 `#container` 提供。

应用 logo：`assets/logo.png`（卡通黄鼹鼠），同时用作窗口图标；缺失时自动回退到内置矢量图标。

## 目录结构

```
huanglatin_toolbox/
├── main.py                 # 程序入口、高 DPI 策略、单实例
├── core/
│   ├── models.py           # Tool / Category / Catalog 数据模型与 CRUD
│   ├── state.py            # 本机状态（统计 / 界面偏好）读写与旧数据迁移
│   ├── scenes.py           # 本地场景与定时任务的数据模型、校验、触发计算与持久化
│   ├── clipboard.py        # 剪贴板历史：监听、去重、持久化、写回（与悬浮球解耦）
│   ├── verification_codes.py # 短信验证码识别、TTL、排序与发送时间窗
│   ├── phone_link.py      # 可选只读读取 Windows 手机连接当前会话（不自动填码）
│   ├── otp_alerts.py      # 系统通知投影、验证码提醒基线/去重、锁屏探测
│   ├── hotkeys.py         # 全局快捷键字符串解析与显示
│   ├── weekly.py          # 自然周日汇总、写作/Agent 基线、周报快照、回应/留言与 Markdown
│   ├── backup.py           # 数据备份/迁移：.hlbackup 导出校验、合并/覆盖导入、自动备份
│   ├── storage.py          # 原子写入、上一版备份、坏文件隔离
│   ├── paths.py            # 数据目录定位：APPDATA / --data-dir / 旧数据迁移
│   ├── update.py           # 轻量更新检查：版本比较、清单解析、HTTPS 抓取
│   ├── launcher.py         # 启动程序、定位文件、提取系统图标
│   ├── hardware.py         # 硬件静态信息与实时采样
│   └── agents/             # agent 会话发现与状态推断（不依赖 Qt）
│       ├── models.py       # Provider / AgentState / AgentSession
│       ├── monitor.py      # 三源聚合、完成瞬态、排序
│       └── sources/
│           ├── transcript.py  # WorkBuddy 转录文件末尾增量
│           ├── harness.py     # Harness 进程 + zstd 帧尾 + 回合心跳
│           └── heartbeat.py   # 数据目录 agents/*.json 自报心跳（扩展位）
├── ui/
│   ├── theme.py            # 配色、QSS、矢量图标、DPR 感知位图
│   ├── widgets.py          # 窗口按钮、卡片、图标选择器、对话框
│   ├── hardware_page.py    # 硬件检测页：仪表、曲线、扫描动画
│   ├── activity_page.py    # 使用记录的统计报表页
│   ├── weekly_page.py      # 自然周回顾页：往期切换、复制导出与下周留言
│   ├── weekly_export.py    # 周报可打印 HTML、一页 PNG 与导出选项对话框
│   ├── scenes_page.py      # 场景与定时页：列表、执行进度与报告
│   ├── scene_motion.py     # 场景卡悬停/呼吸、入场淡入与报告进度条的自绘动效
│   ├── scene_dialogs.py    # 场景 / 定时编辑器、步骤编辑与动作参数选择
│   ├── scene_executor.py   # 在 UI 线程外等待、在 UI 线程执行启动 / 专注 / 提醒的场景运行器
│   ├── scene_scheduler.py  # 本地秒级轮询、错过检测、专注与忙碌跳过
│   ├── agent_art.py        # CRT 外壳、像素机器人、屏幕场景（纯 QPainter）
│   ├── agent_watch.py      # 监视线程（文件 IO 与进程枚举在后台）
│   ├── floating_ball.py    # 桌面悬浮球：小电脑 / 圆片两种外观
│   ├── clipboard_panel.py  # 粘贴历史浮层：自绘无边框面板、快捷键唤出
│   ├── otp_runtime.py     # 验证码提醒后台轮询/热键只读线程（Qt 信号桥）
│   ├── quit_dialog.py      # 退出确认：辉光电源徽标的无边框卡片，默认「取消」防误触；可勾「不再提醒」
│   ├── splash.py           # 启动加载页：无边框卡片、投影、两段式进度与淡出时序
│   ├── splash_art.py       # 启动页绘制：纸面卡片、宋体标题、细线进度、四主题配色
│   ├── single_instance.py  # 单实例锁 + 二次启动唤醒
│   └── main_window.py      # 主窗口组装与隐藏自定义模式
├── assets/
│   ├── logo.png            # 应用图标（主题可选）
│   ├── logo.ico            # PyInstaller / 安装包图标（多尺寸）
│   └── logo_splash.png     # 启动页专用高清 logo（透明底）
├── packaging/
│   ├── huanglatin_toolbox.spec  # PyInstaller onefile 配置
│   └── installer.iss       # Inno Setup 6 安装脚本
├── tools/
│   ├── agent_probe.py      # 探针：不开界面打印会话与状态判定依据
│   ├── preflight.py        # 提交前快检：编译 + pytest + selfcheck
│   ├── selfcheck.py        # 真实离屏 UI 与持久化自检
│   ├── version_info.py     # 生成 exe 版本资源
│   ├── build_release.py    # 本地一键 exe + 安装包 + 可选签名 + SHA256
│   ├── one_click_release.py # 一键提交/推送/打标签，触发 GitHub Actions 发布
│   ├── make_update_manifest.py  # 生成 update.json
│   └── repro_harness_state.py  # 回归：伪造 .dsh 验证 Harness 5 种状态场景（只读，不碰真实数据）
├── tests/                  # pytest 单元测试（Qt 离屏，不碰真实用户数据）
├── .github/workflows/ci.yml      # GitHub Actions：Windows + pytest + selfcheck
├── .github/workflows/release.yml # 标签发布：构建、可选签名、上传产物
├── data/
│   └── tools.json          # 只放出厂清单与发布设置（用户数据不在这里）
├── docs/
│   ├── agent-monitor-plan.md  # 悬浮球 agent 监视方案（含设计规格）
│   └── packaging-plan.md      # 打包策略与内置工具清单
├── preview/                # 预览图（`_old_scripts/` 是停用的早期截图脚本，现行脚本在 tools/）
├── requirements.txt
├── requirements-dev.txt    # 开发依赖（pytest / pytest-qt）
├── requirements-build.txt  # 发布依赖（PyInstaller）
├── 一键发布.cmd            # 双击一键发布到 GitHub Releases
└── run.bat
```

用户数据目录（默认 `%APPDATA%\HuangLatinToolbox`，可用 `--data-dir` 覆盖）：

```
user_tools.json              # 自定义后的清单（自动生成）
state.json                   # 使用统计与界面偏好（自动生成）
clipboard_history.json       # 粘贴历史（自动生成）
clipboard_panel.json         # 粘贴面板上次拖放的位置（自动生成）
agent_activity.json          # Agent 忙碌区段与完成事件（自动生成）
weekly_report.json           # 日汇总、最近 52 份周报快照与下周留言（自动生成）
scenes.json                  # 手动场景与本地定时任务（首次保存时自动生成）
hydration.json               # 喝水记录与提醒设置（自动生成，只留最近 7 天）
weather_cache.json           # 天气缓存（自动生成）
backups/                     # .hlbackup 备份；auto-* 为自动备份，pre-import-* 为导入前安全备份
crash.log                    # 崩溃堆栈（自动生成）
agents/                      # 自报心跳目录（可选，任何 agent 可写）
```

## 数据安全

清单与状态分开存，是这一版最实质的改动：

- **两个文件各管一件事**：`user_tools.json` 只存分类与工具（用户改了才写）；
  使用统计、活动明细、主题与悬浮球偏好都在 `state.json`。
  以前统计混在清单里，随便启动一个工具就会把整份目录重写一遍，
  发布版因此永远拿不到更新后的 `tools.json`。
- **原子写**：先写 `.tmp` 并 `fsync`，再 `os.replace` 替换，上一版留成 `.bak`。
  断电或两个进程撞在一起，也不会留下半截 JSON。
- **坏了也能开**：清单读取顺序为 用户文件 → `.bak` → 默认清单。
  损坏的文件会被改名成 `user_tools.corrupt-时间戳.json` 留档，
  启动时用壳提示告知，而不是闪退等用户去猜该删哪个文件。
- **单实例**：第二次双击不会再生一份，而是把已有窗口叫到前台；
  旧实例不应答（卡在模态框里）时会连试三次并明确提示，不再静默退出
  （两个进程写同一份状态文件，才是真正的数据风险）。
- **空闲不耗电**：硬件页只在可见时跑 60fps 时钟与采样，离开页面即停表；
  温度探测（每次都要起 `nvidia-smi` 与 PowerShell）同样只在页面打开时进行。
- **备份与迁移**：`.hlbackup` 是带 `manifest.json` 与逐文件 SHA-256 的 ZIP，仅允许白名单数据文件；
  读取时检查清单、版本、文件集合、单文件/总解压大小与校验值，写入目标为原子 JSON。
  导入前自动生成 `pre-import-*.hlbackup`；剪贴板历史默认不导出、不恢复，只有显式勾选才处理。
  自动备份在启动时按 7 天节流、最多保留 5 份，失败静默不阻塞启动。
- **场景数据保护**：`SceneStore` 对损坏、旧版、重复 ID、孤立定时或超限数据启用只读保护，写入前不覆盖原文件；备份合并只接受本机完整有效的 `scenes.json`，远端坏条目跳过，不会裁剪本机条目。专注保护与自动调度共享内存快照，提醒只有实际显示成功才报告完成。
- **场景动效边界**：`ui/scene_motion.py` 提供一次性的 `play_reveal` / `settle_reveal`、自绘悬停与呼吸的 `SceneCard`、细进度条 `RunProgressBar`，以及页面唯一的 40ms `RunningPulseDriver`（周期 1.8 秒）。驱动只在有运行中卡片或进度条且页面可见、未最小化、系统允许动画时计时，其余情况立即回写静止状态；每张卡片/报告行/进度条隐藏或销毁时都会收尾，不留半透明残影。所有动效均为纯 UI，不改变执行器、报告或持久化语义；`motion_enabled()` 读取 Windows `SPI_GETCLIENTAREAANIMATION`。

## 后续可扩展

- 打包为单文件 exe、自动扫描 `tools/` 目录
- Codex / Cursor 等来源的原生读取
