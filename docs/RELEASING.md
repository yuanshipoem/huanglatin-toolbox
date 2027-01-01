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
- **代码签名**：本地草稿构建可使用 `--skip-sign`。正式 CI 默认要求 Windows 签名证书 `HUANGLATIN_SIGN_CERT_BASE64`（对应的密码 `HUANGLATIN_SIGN_PASSWORD`）与更新清单私钥 `HUANGLATIN_UPDATE_SIGNING_KEY`；推送版本标签时任一缺失都会直接失败，不会静默退化成未签名正式包。时间戳地址默认 `http://timestamp.digicert.com`，可用 `HUANGLATIN_SIGN_TIMESTAMP_URL` 覆盖。构建后还会逐个验证 exe 与安装包的 Authenticode 状态为 `Valid`，并核对安装包程序摘要与更新清单。
- **没有 Windows 证书时的应急发布**：只有在 Actions 手动触发 `Release` 并显式勾选 `allow_unsigned=true`，且更新清单私钥仍可用时，才允许生成 Windows 未签名构建。自动的标签推送永远不走该分支。应急版本仍必须通过更新清单 Ed25519 验签、真实启动、跨版本安装/重装/卸载冒烟；发布任务会自动在 Release 置顶说明“Windows 程序与安装包未做 Authenticode 签名”，不会把它标成已签名。配置证书后请重新按正常签名流程构建发布。
- **自更新 v2（单文件 exe）**：正式打包版默认在启动后按需静默检查签名清单（约每 24 小时一次；清单检查成功才记录时间，因此离线启动最多每次尝试一次），发现新版在标题栏「关于」按钮显示红点；默认后台下载 `.exe`（HTTPS、有界大小、可取消），核对清单大小与 SHA-256 后进入「已校验」。通过「关于」或「设置 → 更新」可重启安装、仅退出并安装；开启「退出时自动安装」后正常关闭也会安装，专注计时进行中不触发。更新只替换当前 exe；新版本首次启动由脱离的 worker 做只读可用性自检，失败则回滚到上一版。自动检查 / 后台下载 / 退出安装可在「设置 → 更新」分别关闭。源码模式只可检查和校验下载，不替换程序文件。默认先尝试 Release API；发布任务会把与附件相同的已签清单编码进 Release 正文，客户端取回后仍须通过内置公钥验签并核对标签版本，失败时再尝试附件 `SELF_UPDATE_MANIFEST_URL`。两类读取各有有限重试；下载中断会保留临时分片、用 HTTP Range 续传（最多 4 次尝试），服务器忽略续传时从头重写并重算摘要。未签名 API 资料只用于告知“有新版、请手动下载”，绝不触发下载或安装；完整检查失败只显示错误，不会降级下载。可用环境变量 `HUANGLATIN_UPDATE_URL` 指向另一份 HTTPS 签名清单（仅用于测试或自建发布源）。
- **签名与完整性**：v2 清单 `update-manifest.json` 必须包含 `schema: 2`、`version`、`asset.url`（HTTPS `.exe`）、`asset.filename`、`asset.size`、`asset.sha256`、`url`、`notes` 与 `signature`。应用只内置 Ed25519 公钥；私钥只放 CI secret `HUANGLATIN_UPDATE_SIGNING_KEY`（32 字节种子，base64/hex），绝不能提交到仓库。验签通过前不采信 URL、文件名、大小或哈希；下载时只接受 HTTPS、不跟随重定向到降级地址、限制体积并写下载锁。旧的未签名清单不再触发下载，只显示版本说明与发布页链接。
- **首次启用自动更新（或更换密钥）**：仓库里的更新公钥是构建时必须与 Secret 配对的身份。请在可信的本机运行 `python tools/make_update_manifest.py --generate-key`，把输出的 `private_key_base64` 保存到仓库 Secret `HUANGLATIN_UPDATE_SIGNING_KEY`（只显示一次，不要粘贴到 issue、日志或对话中），把 `public_key_base64` 和 `key_id` 写入 `core/update_signing.py` 的两个常量。用一把全新且未泄露的离线备份私钥，不要尝试恢复旧私钥；更换内置公钥后，旧客户端无法验新签名，必须发一次手动安装包完成公钥迁移。
- **CI 发布**：`.github/workflows/release.yml` 由推送的 `v*` 标签自动触发，另保留仅供维护者处理缺证书时的手动应急入口。`build` 任务使用锁定的 `requirements-release.txt`，第三方 action 固定到完整提交 SHA；它依次跑测试与界面自检、构建 exe/安装包、验证更新清单；正常路径还强制验证 Windows 签名，只有显式 `allow_unsigned=true` 的应急路径才跳过 Authenticode 并在 Release 置顶披露。随后用 `tools/smoke_release.py` 在隔离缓存中真实启动打包后的 exe，等待健康回执和零退出码，并验证真实安装、升级与卸载，全部通过才上传产物。只有独立的 `publish` 任务拥有 `contents: write` 权限，它下载已校验产物，把 Release 说明正文、附件清单 base64 副本写入同一份发布正文，再用 `gh release create --verify-tag` 发布。构建失败时尽量保留 pytest 与构建诊断 artifact。升级 `requirements-release.txt` 中任何依赖后，要重新跑全量测试、构建与成品烟测。发布前更新 `docs/release-notes.md`；清单里的 `asset.sha256` 对应构建出的 `dist/HuangLatinToolbox.exe`。`update-manifest.json` 是应用自更新读取的清单；`update.json` 不是自更新入口。公开发布前运行 `python -m pytest` 与 `tools/preflight.py`，并妥善保管私钥（丢失后不能给已发布客户端推送签名更新，只能换公钥发手动版本）。
- 「内置绿色工具」打包预留 `--bundle-dir <目录>`（会放进 `bundle/`）；清单与启动路径的对接仍按 `docs/packaging-plan.md` 推进，默认不把 `passwords.txt`、用户数据或调试文件带进包。
- 构建机还需安装 Inno Setup 6（例如 `winget install JRSoftware.InnoSetup`）；并行冒烟测试打包版时可用环境变量 `HUANGLATIN_INSTANCE_KEY` 隔离单实例锁，正式运行不要设置。

### 发布时防止篡改

在 `data/tools.json` 中设置：

```json
"settings": { "lockCustomization": true }
```

此时隐藏入口完全失效，普通使用者无法进入自定义模式。发布时只需分发 `tools.json`，不要附带 `user_tools.json`，用户端即为出厂状态。
