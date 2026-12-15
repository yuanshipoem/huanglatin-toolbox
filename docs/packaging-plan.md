# 打包策略：把"我的软件 + 别人的小工具"一起打包给别人用

> 目标：像图吧工具箱那样，把黄拉丁工具箱（外壳）和自己写的软件、以及觉得好用的第三方绿色小工具一起打包，别人拿到手就能双击运行。
>
> 本文记录 2026-12-13 讨论定下的策略，作为后续真正打包时的唯一依据，避免重复解释。

---

## 1. 核心结论

**完全可行。** 你的场景就是图吧工具箱的翻版，而且条件很理想：

- **自己的软件（Folio）**：已经是 PyInstaller 打好的绿色 exe，`Folio.exe + _internal/` 整个目录复制即用，直接内置即可。
- **别人的工具（超星工具）**：全是"解压即用"的绿色便携版（exe 挨着 dll/ini/dat，无需安装），正是适合内置打包的那种。

### "内置"的本质

你的主程序 exe 里带上一批绿色便携工具，**运行时解压到固定目录，再用 `subprocess` 调起对应 exe**。图吧工具箱就是这么干的——它自己只当外壳，不重新编译每个工具。

---

## 2. 参与打包的两个来源

| 来源 | 路径 | 性质 |
|------|------|------|
| 自己的软件 | `D:\Folio` | PyInstaller 打包的绿色 exe（`Folio.exe` + `_internal/`），无需安装 |
| 别人的工具 | `D:\超星工具` | 一堆独立的绿色便携小工具，每个自带 exe + 少量伴生文件 |

---

## 3. 内置清单（去水后的最终名单）

> 原则：**完整优先 + 剔除大文件**。工具本体（exe + 运行所需的 dll/ini/dat）全部保留；视频教程、PDF 说明书、`.zip`/`.rar` 源压缩包、垃圾 `.url` 快捷方式一律剔除。

### 3.1 自己的软件

| 项 | 内容 | 说明 |
|----|------|------|
| Folio | `Folio.exe` + `_internal/`（整个目录） | 直接整体内置，绿色便携 |
| passwords.txt | **不再打进安装包** | 密码随软件分发等于公开；需要时由本机用户自己放进数据目录，或打包时显式加 `--with-secrets`（默认不带） |

### 3.2 第三方工具（D:\超星工具）

| 工具 | 内置（保留） | 剔除 |
|------|------------|------|
| 一键合成工具 | `PDF一键合成工具.exe`、`Pdg2Pic.exe`、`Newtonsoft.Json.dll`、`IrisSkin4.dll`、`ICSharpCode.SharpZipLib.dll`、`MSN.ssk`、`Pdg2Pic.ini` | `Pdg2Pic图文指导.png`（可留可去） |
| 书签工具 | `PdgCntEditor.exe`、`PdgCntEditor.ini`、`书签获取器1.exe` | `书签编辑视频教程.mp4`(24MB)、`书签编辑方法使用说明.pdf`、`如何给电子书加上书签.pdf`、`书签工具说明.txt` |
| 图片合成PDF | `Pdg2Pic.exe`（与上面去重，只留一份） | `.zip`/`.rar` 源压缩包、`图文指导.jpg` |
| DJVU合成PDF | `DjVu合成PDF` 目录里的工具 | `.zip`、`图文指导.jpg` |
| CoffeeEnt | `CoffeeEnt 2.1.0.exe`、`Coffee_ENT_Glede.dat`、`snr_offsets.ldr`、`点我一次.exe` | `.url` 快捷方式、`jb51.net.txt` |
| UnicornViewer | `UnicornViewer/` 整个目录 | — |

### 3.3 去重关键点

- **`Pdg2Pic.exe` 重复出现**：在"一键合成工具"和独立 `Pdg2Pic` 文件夹里各一份，只保留一份。

---

## 4. 交付形态与打包架构

**最终交付：单个 exe 文件**（PyInstaller `--onefile`）。

```
黄拉丁工具箱.exe                    ← 主程序（agent 监视 + 工具清单 + 内置工具）
  ├─ 内置 Folio（自己的软件）：Folio.exe + _internal/
  └─ 内置第三方工具：第 3 节清单里的 exe + 伴生 dll/ini/dat

用户数据 → %APPDATA%\HuangLatinToolbox（清单 / 状态 / 剪贴板 / 日志）
之后点工具 → subprocess 调起对应 exe
```

---

## 5. "单个 exe"的三个已知代价（打包前须有心理准备）

1. **启动时要解压**：`--onefile` 每次启动把整个包解压到临时目录再跑，工具越多、体积越大，启动越慢（几秒到十几秒）。
2. **运行时依赖**：第三方工具若依赖 .NET / VC++ 运行库，要么一起带（体积涨），要么依赖对方机器已有环境。优先选"真正的绿色便携版"。
3. **写文件漂移**：解压临时目录路径可能每次变，工具要写配置时须引导到固定用户目录 `%APPDATA%\HuangLatinToolbox\<工具名>\`，避免数据丢失。

---

## 6. 待办（真正打包时执行）

1. 把第 3 节清单整理成正式的内置工具清单（扩展 `data/tools.json`，每条记录：工具名 / 主程序 / 伴生文件 / 剔除项），作为调起和打包的统一依据。
2. 搭 PyInstaller 打包配置（含图标、资源、依赖；注意 `psutil`、`zstandard` 等运行时依赖）。
3. 打通"主程序 → 调起内置工具"链路（`subprocess` + 固定用户数据目录）。
4. 数据目录：清单 / 状态 / 剪贴板 / 活动记录写 `%APPDATA%\HuangLatinToolbox`（已由 `core/paths.py` 实现）；打包时确认 `--add-data data/tools.json` 只带出厂清单，不带 `user_tools.json`、`state.json`、`crash.log`。
5. 确认安装包里**不包含** `passwords.txt`；需要随包的敏感文件必须走显式开关。

---

## 7. 决策记录（2026-12-13 已定）

| 议题 | 决定 |
|------|------|
| 工具形式 | 两者都有（自己的脚本 + 第三方软件） |
| 交付形态 | 单个 exe 文件 |
| 大文件（视频/PDF/压缩包） | 剔除 |
| 体积 vs 完整性 | 完整优先 |
| passwords.txt | 2026-12-14 改：不随包分发（原"一定打包"决定作废，安全优先） |

## 8. Sprint 3 已落地的发布骨架（2026-12-14）

- **exe**：`packaging/huanglatin_toolbox.spec`（PyInstaller onefile，控制台关闭、exe 图标与版本资源来自 `assets/logo.ico` + `core/models.py` 的 `APP_VERSION`）。只带 `data/tools.json` 和 `assets/`，不带用户数据、`passwords.txt`、调试探针。
- **安装包**：`packaging/installer.iss`（Inno Setup 6），把单个 exe 装到 `{autopf}\黄拉丁工具箱`，**按用户安装免管理员**；卸载保留 `%APPDATA%\HuangLatinToolbox`。
- **一键脚本**：`tools/build_release.py`（`--dry-run` / `--skip-sign` / `--require-sign` / `--bundle-dir`），生成 `dist/HuangLatinToolbox-Setup-<版本>.exe` 和 `dist/SHA256SUMS.txt`。`--bundle-dir` 目前只把目录带进包内 `bundle/`，还没与 `data/tools.json` 的启动路径自动对接。
- **更新检查**：`core/update.py` + `ui/update_service.py` + 关于面板底部「检查更新」按钮；清单由 `tools/make_update_manifest.py` 生成。启动后静默检查并在「关于」按钮显示小红点，手动检查发现安装包直链时自动下载到临时目录并打开安装包（不静默安装）；配置 `UPDATE_MANIFEST_URL` 或环境变量 `HUANGLATIN_UPDATE_URL` 后可用。
- **CI**：`.github/workflows/release.yml` 在 `v*` 标签上构建；配置 `HUANGLATIN_SIGN_CERT_BASE64` / `HUANGLATIN_SIGN_PASSWORD` secrets 后自动签名，否则给未签名构建警告并继续。
- 第 6 节剩余待办：把内置工具清单映射进 `data/tools.json`、并让启动器解析包内 `bundle/` 路径（Sprint 4 之后继续）。
- 2026-12-14 实机验证：PyInstaller 6.22.3 构建出 43.9MB onefile；Inno Setup 6.7.3 构建出 45.6MB 安装包；静默安装 / 卸载成功且卸载清理安装目录；打包 exe 在隔离单实例键（测试环境变量 `HUANGLATIN_INSTANCE_KEY`，默认仍为 `huanglatin-toolbox`）下可正常启动并写数据目录。真实签名与 tag 发布仍需配证书后验证。
