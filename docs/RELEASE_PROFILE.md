# IDPhoto-Mini 发版档案（RELEASE_PROFILE）

- 版本单一事实源：`pyproject.toml` 的 `version`（当前 `0.1.0`），与 `idphoto.__version__` 及桌面壳三件套一致，由 `tests/test_desktop_version.py` 守护。
- 平台：Windows x64（Tauri v2 WebView2 + 当前用户 NSIS 安装器）。
- 产品名：`IDPhoto-Mini`（安装显示名「IDPhoto-Mini 证件照工作台」）。

## 1. 端口与启动入口

| 项 | 契约 |
| --- | --- |
| 默认开发端口 | `127.0.0.1:8765`（`python -m idphoto` / `IDPHOTO_PORT`） |
| 桌面壳端口 | 动态回环：壳用 `TcpListener::bind("127.0.0.1:0")` 预抓空闲端口，再以 `--host 127.0.0.1 --port N` 传给启动脚本；禁止固定端口 |
| 启动入口 | `desktop` 壳 → `app/scripts/desktop_launch.py` → `uvicorn.run(idphoto.server:app)` |
| 端口日志锚点 | `desktop_launch.py` 首行输出 `监听端口: N`，落 `logs/desktop_python_*.log` |
| 浏览器 | 壳不调用 `webbrowser.open`；WebView 即界面。启动脚本不得打开浏览器 |

## 2. 健康与就绪

- 健康端点：`GET /api/status`，HTTP 200 且 JSON 可解析即视为服务就绪（与是否具备权重无关）。
- 就绪判据字段：`ready` / `missing_weights` / `weights_dir` / `data_dir` / `version`。
- 壳轮询：500ms 间隔、单次 3s 超时、总超时 300s（可用 `IDPHOTO_STARTUP_TIMEOUT_SECS` 覆盖，仅测试用）；就绪后导航主窗口到 `http://127.0.0.1:<port>/`。
- 缺权重：服务照常启动，页面顶部 `NOT_READY · 权重缺失` 横幅显示 `weights_dir` 与放置指南；渲染接口返回 503，绝不伪造推理结果。
- watchdog 自动重启同样读取 `status.ready`：HTTP 200 但缺权重时发送 `NOT_READY`/`missing_weights`，不再一律 `ready=true`。
- relaunch 验收的 “Assert service healthy” 以 `/api/status` HTTP 200 为健康；2 分钟未就绪直接 `throw`，runner 缺权重不影响 HTTP 200 判定。

## 3. runtime 与模型边界

| 层 | 策略 |
| --- | --- |
| Python runtime | 打包 CPython 3.12.13（项目 `.venv` 的 base + `.venv\Lib\site-packages` 覆盖），纯 CPU `onnxruntime`，**不含 torch/Paddle**，不重新下载大 wheel |
| 代码 | 仅归档 git 跟踪代码（`git archive HEAD`） + 指定 runtime；排除 `.venv`、`results`、缓存、日志 |
| 模型权重 | `weights/modnet_photographic_portrait_matting.onnx` **不入库、不入包**；`*.onnx` 在 staging 内零命中 |
| 权重点 | 安装态 `IDPHOTO_WEIGHTS_DIR=%LOCALAPPDATA%\IDPhoto-Mini\weights`（壳注入，可被外部环境变量覆盖） |
| 用户数据 | `IDPHOTO_DATA_DIR=%LOCALAPPDATA%\IDPhoto-Mini\data`；壳日志 `%LOCALAPPDATA%\IDPhoto-Mini\logs`；三者均不写安装目录 |
| 开发态 | 权重回退 `<repo>\weights`、数据回退 `<repo>\data`（`.gitignore` 覆盖） |

放置指南：`docs/MODELS.md`（官方下载地址、SHA256、镜像、许可）；安装后同一文档随包在 `app/docs/MODELS.md`。

## 4. staging / 安装 / 卸载契约

### staging（`scripts/assemble_desktop_staging.ps1`）

```
<staging>/
├─ IDPhoto-Mini.exe            # cargo build --release 产物（仅冒烟/打包用，不入数据卷）
└─ app/                        # 应用根（数据卷内容）
   ├─ scripts/desktop_launch.py
   ├─ idphoto/ static/ config/ docs/
   ├─ runtime/python.exe ...   # 指定 runtime
   └─ pyproject.toml requirements.txt README.md LICENSE NOTICE ...
```

- staging 根即「安装根」：壳的 `resolve_app_dir()` 认 `<exe_dir>\app\scripts\desktop_launch.py`；后端 `REPO_ROOT` 亦为 `app/` 这一级。
- 归档命令：Windows `System32\tar.exe` 解 `git archive` 的 tar；`package.json`/`pyproject.toml` 必须随包（版本来源）。
- 禁止归档：`weights/`、`results/`、`.venv/`、`__pycache__`、`*.onnx`、日志、`.git`。

### 安装（`scripts/installer/setup.nsi`）

- MUI2、`RequestExecutionLevel user`、`InstallDir "$LOCALAPPDATA\Programs\IDPhoto-Mini"`，无需管理员。
- 单文件安装包：内嵌 `IDPhoto-Mini-Data.7z.001` 与独立 `7za.exe`（7z.exe 依赖 7z.dll，不可替代），解压到 `$INSTDIR`。
- `7za.exe` 不纳入源码仓库；构建时通过 `-SevenZipStandalone <path>` 显式指定仓外工具路径（只读内嵌进 Setup）。
- 快捷方式：桌面 + 开始菜单；卸载信息写 `HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\IDPhoto-Mini`（DisplayName/DisplayVersion/UninstallString/EstimatedSize）。
- 安装时创建 `%LOCALAPPDATA%\IDPhoto-Mini\{weights,data,logs}`，覆盖安装不清理。
- 所有 MessageBox 均有 `IfSilent` 守卫：`/S` 静默安装不弹窗、不挂起。
- CLI 全局命令：安装器把 `idphoto.cmd` 放到 `$INSTDIR` 并以 `;条目;` 全包围方式幂等追加 `$INSTDIR` 到 HKCU `Environment\Path`，广播 `WM_SETTINGCHANGE`；卸载精确移除该条目，不误删相似路径。
- 自更新第 7 步：应用内更新器以 `/S /RELAUNCH` 启动本安装器；安装段末尾（写 `WriteUninstaller` 之后）检测 `/RELAUNCH` 并 `Exec "$INSTDIR\IDPhoto-Mini.exe"` 自动拉起。官网下载与客户端更新共用同一完整安装包。

### 卸载

- 静默 `/S`：默认**保留**用户数据（权重/数据/日志），只删程序目录与快捷方式/注册表。
- 交互卸载：询问「是否保留用户数据」，默认保留；选择删除才移除 `%LOCALAPPDATA%\IDPhoto-Mini`。绝不静默删权重。

## 5. 产物

| 文件 | 说明 |
| --- | --- |
| `IDPhoto-Mini-Setup-v<version>.exe` | NSIS 当前用户安装器（内嵌数据卷与 7za） |
| `IDPhoto-Mini-Data.7z.001..NNN` | 数据卷（`app/` 全量，单卷 ≤1900MB） |
| `SHA256SUMS` | 覆盖 Setup 与全部分卷 |
| `SHA256SUMS.sig` | SSH Ed25519 分离签名；更新器内置 `family-release-2026` 公钥，缺少或验签失败即拒绝安装 |
| `upload-list.json` | 待上传清单（文件名/字节/SHA256） |

构建根：默认 `<仓库根>/build/`，可用 `-BuildRoot` 覆盖；`cargo-target`、`runtime`、`staging`、`dist`、`tmp` 均位于该目录。
