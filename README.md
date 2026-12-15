# 黄拉丁工具箱 · Huanglatin Toolbox

一个精致、严谨、本地优先的 **Windows 桌面工具启动器**：把你自己开发的小工具和常用软件收进一屏网格，同时带有桌面 Agent 监视、硬件检测、喝水管理、粘贴历史、天气与主题系统。

![主界面（黄鼹鼠主题）](docs/images/home-cream.png)

| 自定义模式（黄鼹鼠主题） | 喝水管理（黄鼹鼠主题） |
| --- | --- |
| <img src="docs/images/custom-cream.png" width="420" alt="自定义模式（黄鼹鼠主题）"> | <img src="docs/images/hydration-cream.png" width="420" alt="喝水管理（黄鼹鼠主题）"> |

| 桌面小电脑 · Agent 监视（麦金塔） | 桌面小电脑 · 天气（麦金塔） | 桌面小电脑 · 喝水（麦金塔） |
| --- | --- | --- |
| <img src="docs/images/mini-agent-mac.png" width="190" alt="桌面小电脑 Agent 监视（麦金塔外壳）"> | <img src="docs/images/mini-weather-mac.png" width="190" alt="桌面小电脑天气（麦金塔外壳）"> | <img src="docs/images/mini-water-mac.png" width="190" alt="桌面小电脑喝水（麦金塔外壳）"> |

![启动页（黄鼹鼠主题）](docs/images/splash-cream.png)

> 全部数据保存在本机；软件不会上传你的文件、剪贴板或使用记录。

## 下载与安装

前往 [Releases](https://github.com/yuanshipoem/huanglatin-toolbox/releases) 下载最新的 `HuangLatinToolbox-Setup-<版本>.exe`：

- 支持 Windows 10 / 11（64 位）。
- 安装包按用户安装，不要求管理员权限；卸载不会删除你的个人数据。
- 当前版本尚未进行代码签名，Windows 首次运行时可能弹出 SmartScreen 提示，选择「更多信息 → 仍要运行」即可。
- 下载后可用发布页的 `SHA256SUMS.txt` 校验安装包。

也可以从源码运行，环境要求与命令见 [开发与维护](docs/DEVELOPMENT.md)。

## 功能一览

- **工具启动器**：分类卡片的流式网格，支持搜索与拼音首字母；可绑定 `.exe` / `.lnk` / `.bat` / `.cmd` / `.ps1` / `.url` 或文件夹，也支持直接拖入。
- **桌面 Agent 监视（桌面小电脑）**：常驻桌面的小电脑屏幕里坐着一个个像素机器人，实时显示 WorkBuddy 与 DeepSeek Harness 会话的工作 / 思考 / 等待 / 完成状态，并带屏幕弹幕、悬停名单、外壳与机器人造型；同一平台的会话会稳定混用多种造型与配饰。最多同时监视 8 个会话；默认 110% 缩放时若放不下 8 只，会保留 4 只并用 `+N` 提示，放大到约 140% 即可完整显示 8 只。
- **圆片外观**：悬浮球可切换为赛博怀表样式的圆片，显示 CPU / 内存与 Agent 数量。
- **喝水管理**：水钟有真实的弹簧阻尼与倾斜晃动，支持提醒、目标、今日记录与节奏评议；离开页面后桌面小电脑还能切成整屏水缸。
- **粘贴管理器**：独立浮层记录历史剪贴板文本与富文本，支持来源排除、单条置顶、条数上限与退出时清空。
- **硬件检测**：CPU、内存、网络实时仪表与约 70 秒性能曲线，附磁盘占用和系统静态信息。
- **天气**：当前天气、未来 7 天与逐小时温度，悬浮球角标与天气页共用同一份数据。
- **主题与个性化**：四套主题（轻灵 / 黄鼹鼠 / 醇黑 / 暗鼹鼠）、三档字号、设置分页；改动实时预览，保存后落盘。
- **启动页与更新**：纸面开幕卡式启动页，四主题配色；关于面板内置手动「检查更新」，只跳转发布页，不自动下载。

## 快速上手

- **启动工具**：双击卡片即可启动；待绑定卡片双击后可选择程序、快捷方式、脚本或文件夹。
- **搜索**：`Ctrl + F` 聚焦搜索框，`Esc` 清空。
- **呼出工具箱**：`Ctrl + Alt + Space`。
- **剪贴板历史**：默认 `Alt` + 反引号（\`）键，可在设置中修改。
- **隐藏的自定义模式**：`Ctrl + Shift + E`，或连续点击侧边栏底部的统计文字 5 次；支持工具/分类拖拽排序与右键收藏置顶。
- **个人数据**：默认位于 `%APPDATA%\HuangLatinToolbox`，也可用 `--data-dir <目录>` 或环境变量 `HUANGLATIN_DATA_DIR` 覆盖。
- **桌面悬浮球**：直接拖动悬浮球即可移动；右键切换外观、尺寸、监视开关与屏幕弹幕。

更多操作说明见 [使用指南](docs/USER-GUIDE.md)。

## 文档

- [使用指南](docs/USER-GUIDE.md)：完整功能说明与操作细节
- [开发与维护](docs/DEVELOPMENT.md)：源码运行、测试、目录结构与数据安全
- [发布与更新](docs/RELEASING.md)：打包、安装包、签名、CI 与更新检查（维护者）
- [Agent 监视方案](docs/agent-monitor-plan.md)
- [打包方案](docs/packaging-plan.md)

## 数据与隐私

- 清单、设置、使用记录、剪贴板历史、喝水记录和日志全部保存在本机数据目录。
- Agent 监视只读取本机的 WorkBuddy / Harness 会话文件或进程，不会上传会话内容。
- 只有天气刷新与手动「检查更新」会按需发起网络请求。

## 反馈

遇到问题或有建议，欢迎在 [Issues](https://github.com/yuanshipoem/huanglatin-toolbox/issues) 反馈。
