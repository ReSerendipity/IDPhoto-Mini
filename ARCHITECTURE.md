# 架构 — IDPhoto-Mini

> 台账：`delivery=tool`、`lifecycle=active`（`governance/desired-state.json`）。

## 1. 定位

本地证件照制作工具：输入人像，经可选人脸检测、手动裁剪、尺寸/底色配置与图像合成，输出常见规格的 PNG/JPEG。它不做云端人脸身份核验或官方证件审核；预设尺寸不构成审核保证。

## 2. 组件与依赖方向

```text
desktop/src-tauri → scripts/desktop_launch.py
  → idphoto/__main__.py 或 idphoto/cli_main.py / idphoto/cli/app.py
  → idphoto/server.py 与 cli/{remote,service,job_store}.py
  → idphoto/jobs.py、pipeline.py、imaging.py、models.py、sizes.py
  → ONNX Runtime / MTCNN / MODNet
```

| 组件 | 目录/入口 | 职责 | 入库 |
|---|---|---|---|
| 核心图像与任务 | `idphoto/` | 路径、模板/尺寸、人脸边界、抠图合成、任务注册和 HTTP API | 是 |
| CLI | `idphoto/cli/`、`idphoto/cli_main.py` | 检测、渲染、批量、任务查询、服务复用与远程边界 | 是 |
| Web UI | `static/index.html` | 单页人像、裁剪、参数、批量结果与下载界面 | 是 |
| 配置 | `config/models.json`、`templates.json` | 权重来源/校验、尺寸、底色与 DPI 预设 | 是 |
| 桌面与安装器 | `desktop/`、`scripts/installer/` | Tauri 壳、Python 进程、更新、PATH 与 NSIS | 是 |
| 权重/数据 | `weights/`、`data/`、`results/`、`outputs/` | MODNet 权重、CLI 元数据和导出物 | 否 |

`server.py`/CLI 调用任务与图像层；图像层只读 `config/` 和权重目录。API 任务注册在内存中，CLI 的跨进程元数据由 `cli/job_store.py` 单独持久化，两者不是同一套恢复机制。

## 3. 数据流

1. **输入**：`POST /api/detect` 或 `/api/render` 接收图片，`imaging.py` 校验格式、尺寸与像素；检测失败可转显式手动裁剪。
2. **处理**：`pipeline.py`/`imaging.py` 完成 MTCNN 检测、MODNet alpha、裁剪补边、底色替换、缩放和 DPI 元数据；`jobs.py` 串行/批量记录逐文件状态，部分失败不抹掉成功结果。
3. **输出/持久化**：`server.py` 提供单张下载、批量 ZIP 和缩略图；API 任务结果在进程重启后清空，CLI 产物写入 `-o` 指定目录，任务记录写入 `data/cli_jobs.json`。安装态由 `IDPHOTO_WEIGHTS_DIR`、`IDPHOTO_DATA_DIR` 指向用户数据目录。

## 4. 外部依赖

| 依赖 | 用途 | 缺失或不可用时的行为 |
|---|---|---|
| FastAPI/Uvicorn、Pillow、NumPy、OpenCV | 本地服务与图像处理 | 缺失时服务无法启动；非法图片返回明确 4xx |
| onnxruntime、MODNet ONNX | 人像 alpha 抠图 | `/api/status` 显示缺失权重和 `NOT_READY`，渲染返回 503，不使用假图 |
| mtcnn-runtime 及其随 wheel 的 P/R/O-Net | 自动人脸检测 | 检测不可靠时拒绝自动构图并提示手动裁剪；wheel 权重由 staging 校验 |
| 显式远程 Service | CLI 复用/远程任务 | 默认仅允许回环；非本机须 `--allow-remote`，失败警告并回落本地直调 |
| Tauri/Rust/Node、NSIS、独立 7za | 桌面构建和安装 | 不影响 Python 源码服务；缺 7za 时打包给出参数/环境变量指引 |

## 5. 边界与非目标

- 不做身份识别、真人核验、官方证件合规承诺、云端识别或自动模型下载（用户显式运行 `scripts/download_models.py` 除外）。
- 不引入 CUDA/torch 运行时；安装包只带 CPU onnxruntime，项目权重不入库、不入包。
- 不把真实人像、`weights/`、`data/`、`results/`、虚拟环境、缓存或 `local/` 私有文件作为源码资产。
- 与 DocScan-Swift、Matting-Flash 等兄弟仓没有共享代码或模型目录；远程能力也不是多用户云服务。

## 6. 变更影响面

| 改什么 | 必须同步 | 由谁校验 |
|---|---|---|
| 尺寸、毫米/DPI 或底色预设 | `config/templates.json`、`sizes.py`、`docs/TEMPLATES.md`、模板与渲染矩阵测试 | 维护者 |
| 人脸质量规则、裁剪/补边 | `idphoto/imaging.py`、`docs/FACE-BOUNDARIES.md`、人脸边界测试 | 维护者；真实 MTCNN 回归需另行记录 |
| 权重文件、URL、哈希或许可 | `config/models.json`、`scripts/download_models.py`、`docs/MODELS.md`、`docs/THIRD_PARTY_NOTICES.md` | 维护者 |
| API/CLI 任务与下载契约 | `server.py`、`jobs.py`、`idphoto/cli/`、静态 UI 和对应 API/CLI 测试 | 维护者 |
| 桌面版本/安装路径 | `idphoto/__init__.py`、`pyproject.toml`、壳三件套、NSIS、`tests/test_desktop_version.py` 与 installer 测试 | 维护者 |
