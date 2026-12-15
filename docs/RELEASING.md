# 发布与更新

> 本文面向维护者，说明如何构建、签名、发布与更新黄拉丁工具箱。普通使用请看 [README](../README.md)。

## 发布流程与安装包

**一键发布（推荐）**：双击项目根目录的 `一键发布.cmd`（或运行 `.venv\Scripts\python.exe tools\one_click_release.py`）。脚本会依次执行本地快检 → 提交所有改动 → 推送 `main` → 打 `v<APP_VERSION>` 标签并推送，由 GitHub Actions 自动构建并发布安装包；如果该版本标签已存在，会自动把 `APP_VERSION` 的补丁位加一后继续。首次需要完成一次 GitHub 登录授权。

手动/本地构建：

```bash
pip install -r requirements-dev.txt -r requirements-build.txt
python tools/preflight.py                    # 先跑测试 + 离屏自检
python tools/build_release.py --dry-run      # 检查 PyInstaller / Inno Setup / 签名配置
python tools/build_release.py                # 生成 dist/黄拉丁工具箱.exe 与安装包
```

- **产物**：`dist/黄拉丁工具箱.exe`（onefile）、`dist/HuangLatinToolbox-Setup-<版本>.exe`（Inno Setup 6，按用户安装、不要求管理员）、`dist/SHA256SUMS.txt`。
- **版本号**：唯一来源是 `core/models.py` 的 `APP_VERSION`，同时写入关于面板、`tools/version_info.py` 生成的 exe 版本资源与安装包版本。
- **安装包**：`packaging/installer.iss`；安装界面为简体中文（语言文件 `packaging/ChineseSimplified.isl` 随仓库保存）；配置了 `assets/logo.ico`，安装到 `{autopf}\黄拉丁工具箱`；卸载不会删除 `%APPDATA%\HuangLatinToolbox` 的用户数据。安装前脚本会强制结束仍在托盘中运行的旧版 `黄拉丁工具箱.exe`（避免旧程序锁住 exe 导致文件未替换），安装并写入新 exe 后立即校验文件版本与本次安装包版本一致，不一致会报错中止并提示先手动退出旧程序。
- **代码签名**（可选）：`HUANGLATIN_SIGN_CERT`（.pfx 路径）+ `HUANGLATIN_SIGN_PASSWORD`，或 `HUANGLATIN_SIGN_THUMBPRINT` 使用证书存储；找不到证书时默认跳过，CI 发布用 `--require-sign` 强制要求。时间戳地址默认 `http://timestamp.digicert.com`，可用 `HUANGLATIN_SIGN_TIMESTAMP_URL` 覆盖。
- **更新检查**：应用启动后后台静默检查一次，发现新版本会在标题栏「关于」按钮上显示小红点；关于面板底部「检查更新」可手动触发，只读 HTTPS 清单，不会静默安装。清单中有安装包直链（GitHub Release 会自动选择 Setup `.exe`）时，手动检查后自动下载到系统临时目录并打开安装包；只有发布页时则打开发布页。清单地址优先级：`core/update.py` 的 `UPDATE_MANIFEST_URL` > 环境变量 `HUANGLATIN_UPDATE_URL`；也可用 `python tools/make_update_manifest.py --version 1.4.2 --url https://…/HuangLatinToolbox-Setup-1.4.2.exe --notes-file notes.md --output dist/update.json` 生成清单。
- **CI 发布**：`.github/workflows/release.yml` 在推送 `v*` 标签（或手动触发）时构建并上传产物；配置 `HUANGLATIN_SIGN_CERT_BASE64` / `HUANGLATIN_SIGN_PASSWORD` secrets 后自动签名。发布前更新 `docs/release-notes.md`，CI 会同时把它写入 GitHub Release 正文和 `update.json` 的 `notes` 字段（应用内最多显示 2000 字）。
- 「内置绿色工具」打包预留 `--bundle-dir <目录>`（会放进 `bundle/`）；清单与启动路径的对接仍按 `docs/packaging-plan.md` 推进，默认不把 `passwords.txt`、用户数据或调试文件带进包。
- 构建机还需安装 Inno Setup 6（例如 `winget install JRSoftware.InnoSetup`）；并行冒烟测试打包版时可用环境变量 `HUANGLATIN_INSTANCE_KEY` 隔离单实例锁，正式运行不要设置。

### 发布时防止篡改

在 `data/tools.json` 中设置：

```json
"settings": { "lockCustomization": true }
```

此时隐藏入口完全失效，普通使用者无法进入自定义模式。发布时只需分发 `tools.json`，不要附带 `user_tools.json`，用户端即为出厂状态。
