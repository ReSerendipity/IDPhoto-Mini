# IDPhoto-Mini

[![CI](https://img.shields.io/github/actions/workflow/status/ReSerendipity/IDPhoto-Mini/ci.yml?branch=main)](https://github.com/ReSerendipity/IDPhoto-Mini/actions/workflows/ci.yml)
[![License](https://img.shields.io/github/license/ReSerendipity/IDPhoto-Mini)](LICENSE)

本地证件照制作工具（源码首版）：输入一张人像，输出常见尺寸与背景色的证件照。
**默认只做本地图像处理**——不做云端人脸识别、身份验证或真实证件审核；只有显式使用 CLI `--allow-remote` 才可向非本机服务发送图片。

> **当前状态：`MODEL_TESTED`**
> 源码、自动化测试与开发模式冒烟已完成；已下载官方权重并跑通真实 MTCNN+MODNet 推理，
> 导出 295×413px / 300DPI 的一寸证件照（PNG + JPEG）。
> 首版模型组合：官方 MODNet（Apache-2.0）+ MTCNN（mtcnn-runtime，Apache-2.0），纯 CPU 可跑。

> 治理规范：[ReSerendipity/.github/governance](https://github.com/ReSerendipity/.github/tree/main/governance)
> 公开契约：[docs/agent-contract.md](docs/agent-contract.md) · 打印排版：[docs/PRINT_LAYOUT.md](docs/PRINT_LAYOUT.md)

## 功能（首版）

1. 导入本地人像，预览人脸区域与建议裁剪框（检测失败可手动裁剪）。
2. 预设一寸/二寸等常见尺寸（取自官方公开预设），支持自定义像素与 DPI、毫米换算；尺寸与底色由 `config/templates.json` JSON 驱动，配置说明见 [docs/TEMPLATES.md](docs/TEMPLATES.md)。
3. 白/蓝/红/黑/深蓝/浅灰背景替换，纯色填充 + 可选边缘柔化。
4. 单个或批量（≤20 张）同参数处理：逐文件状态、部分失败不影响已成功结果，多张结果打包 ZIP，也可按序号单张下载。
5. 结果区展示内联缩略预览（首张成功产物必显示），保留下载链接与尺寸/DPI/格式/体积元信息。
6. 人脸检测失败时明确提示手动裁剪，绝不静默输出错误照片：无脸、多脸、贴边裁切、大角度侧脸/遮挡、眼线倾斜超过 15° 或建议裁剪框越界都会拒绝自动构图。
7. 无权重时服务照常启动，但 UI 明确显示 `NOT_READY`，渲染接口返回 503。批量手动裁剪要求各图与首图同尺寸，否则逐文件明确报错。

**工作台实拍（2026-12-14，真实运行界面）**

![主界面：导入人像后显示人脸检测框（绿）与建议裁剪框（蓝虚线），顶部状态 READY](docs/assets/readme-idphoto-mini-01-home-20261214.png)

*图注：自动模式下导入人像后的工作台主界面——绿框为 MTCNN 检出的人脸，蓝色虚线框为建议裁剪框，顶部徽标 `READY · 模型已就绪`；示例输入为公有领域样本图。*

## 安装

```powershell
cd <仓库根>
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Python ≥ 3.10（开发验证使用 3.12）。依赖均为小型包，不含模型权重。

## 模型下载（用户主动执行）

```powershell
python scripts/download_models.py            # 从魔搭下载官方 MODNet ONNX（约 24.7MB）到 weights/
python scripts/download_models.py --force    # 覆盖已有
```

- 默认源：魔搭 <https://modelscope.cn/models/ReSerendipity/IDPhoto-Mini-Models>；失败自动回退 GitHub release，仍失败时可用官方镜像 <https://swanhub.co/ZeYiLin/HivisionIDPhotos_models/tree/main>。
- MTCNN 权重随 `mtcnn-runtime` wheel 内置，无需单独下载。
- 权重不入库、不随安装包分发；下载脚本先写 `.part`，硬校验字节数与 SHA256 后才替换正式权重；校验失败（包括 `--force`）保留旧权重并明确报错。清单与许可见 [docs/MODELS.md](docs/MODELS.md)。
- **不使用** `hivision_modnet` 权重（上游未单独明示许可）。

## 启动与最小使用

```powershell
python -m idphoto        # 默认 http://127.0.0.1:8765 ，仅监听本机
```

浏览器打开后：选择图片 →（可选）「检测人脸」查看人脸框与建议裁剪框 →
选择尺寸/底色/DPI/格式 → 「开始制作」→ 轮询任务状态 → 下载结果。
未下载权重时页面顶部显示 `NOT_READY`，制作按钮不可用并给出下载指引。

## API 速查

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/status` | 就绪状态、缺失权重、`weights_dir`/`data_dir`、模型清单 |
| GET | `/api/presets` | 尺寸/底色预设；含 `reference_dpi`、像素物理毫米与独立 nominal 毫米，详见 [docs/TEMPLATES.md](docs/TEMPLATES.md) |
| POST | `/api/detect` | 人脸检测 + 建议裁剪框；无脸/多脸/侧脸遮挡时返回 `quality.issues` 与中文提示，不返回 `crop_rect` |
| POST | `/api/render` | 创建渲染任务（multipart，支持多文件），返回 `job_id`；参数错误前置 400 |
| GET | `/api/jobs/{id}` | 任务状态/阶段/逐文件结果（`status`、`ok_count`、`failed_count`） |
| POST | `/api/jobs/{id}/cancel` | 取消任务 |
| GET | `/api/jobs/{id}/download` | 不带 `index`：单张直出、多张打包 ZIP；`?index=N`：按结果序号下载单张（失败序号 409 `RESULT_FAILED`）；`?inline=1`：页面 fetch 用无 attachment ZIP 流（Chromium 会把 attachment ZIP 拦成 204） |
| GET | `/api/jobs/{id}/thumb` | `?index=N`：结果内联预览（最长边 ≤160px 的 JPEG） |

错误格式统一为 `{"error": {"code": "...", "message": "中文说明"}}`。人脸边界规则见
[docs/FACE-BOUNDARIES.md](docs/FACE-BOUNDARIES.md)。

写请求（POST/PUT/PATCH/DELETE）默认要求 loopback Host；带 `Origin` 时还必须是合法 HTTP(S) 同源地址（scheme、hostname 与有效端口一致）。无 Origin 的本机 CLI 仍允许。`IDPHOTO_ALLOW_NONLOCAL_ORIGIN=1` 可显式放开非本机 Host 检查，但不会放开跨源 Origin；默认拒绝跨源写请求（403 `FORBIDDEN`）。

## 测试

```powershell
pytest
```

覆盖：尺寸/DPI/毫米换算、裁剪边界与补边、背景合成与边缘柔化、PNG/JPEG DPI 元数据、
输入校验（坏文件/超限）、API 的 `NOT_READY`/无效输入/预设查询；批量 ZIP 与逐文件下载、
同名去重、部分失败保留成功结果、缩略图端点；JPEG/自定义像素/DPI/底色/feather 组合矩阵；
无脸/多脸/侧脸/遮挡的 mock 检测拒绝与手动裁剪兜底。

批量、人脸边界与导出矩阵均使用 `tests/conftest.py` 的 fake 模型（真实权重不加载），
合成图验证裁剪与导出，不依赖真实人像。

本机已放置权重时，`NOT_READY` 用例按设计跳过。执行上方 `pytest` 命令后，以汇总中的通过/跳过/失败数量为准，不固定测试数量。
`tests/test_desktop_version.py` 守护主仓与桌面壳三件套（`desktop/package.json`、
`src-tauri/tauri.conf.json`、`src-tauri/Cargo.toml`）版本一致。

## 桌面版（Tauri v2 + NSIS 当前用户安装器）

```powershell
# 构建根默认 <仓库根>\build；可用 -BuildRoot 改到其他位置
.\scripts\build_desktop_bundle.ps1 `
    -SevenZipStandalone 'C:\path\to\standalone\7za.exe'
```

- 产物：`dist\IDPhoto-Mini-Setup-v<version>.exe`、`IDPhoto-Mini-Data.7z.001..NNN`、
  `SHA256SUMS`、`SHA256SUMS.sig`、`upload-list.json`。
- 安装到 `%LOCALAPPDATA%\Programs\IDPhoto-Mini`（无需管理员），快捷方式写桌面与开始菜单，
  卸载信息写 HKCU。
- 安装态权重目录 `%LOCALAPPDATA%\IDPhoto-Mini\weights`，数据/日志同级的 `data`、`logs`；
  安装器只带 CPU runtime（onnxruntime），**不带权重、不带 torch**，缺权重时 UI 明确 `NOT_READY`。
- 静默安装/卸载：`IDPhoto-Mini-Setup-v<version>.exe /S`；静默卸载默认保留用户数据。
- 发版契约（端口、启动入口、健康端点、staging/安装/卸载）见
  [docs/RELEASE_PROFILE.md](docs/RELEASE_PROFILE.md)。

## 浏览器验收（准备阶段）

```powershell
# 用一个不含权重的目录启动 NOT_READY 开发模式（不触碰真实权重）
$env:IDPHOTO_WEIGHTS_DIR = "$env:TEMP\idphoto-notready"
python -m uvicorn idphoto.server:app --host 127.0.0.1 --port 8871
# 另一个终端（需要 playwright + 系统 Edge）
python scripts/browser_real.py --base-url http://127.0.0.1:8871 --prepare-only
```

准备阶段断言：NOT_READY 横幅与按钮禁用、单图预览、批量选择 2 图（`multiple` 生效）、
JPEG 选项可选中、自定义像素 300×400 生效、全程不产生 `/api/render`/`/api/detect` POST。
真实阶段额外校验下载产物 295×413/300DPI 与结果缩略图可见。

## 真实推理验证

```powershell
.\.venv\Scripts\python.exe scripts\real_infer.py `
    --input results/real-<时间戳>/input.jpg --outdir results/real-<时间戳>
```

2026-11-24 在本机以公有领域样本（matplotlib `sample_data/grace_hopper.jpg`，61,306 B）实测：
MTCNN 检出 1 张人脸；MODNet 抠图 alpha 均值 0.7352；单张总耗时约 2.4s（纯 CPU）；
导出 `idphoto_295x413_300dpi.png`（180,555 B）与 `.jpg`（49,829 B），均为 295×413px / 300DPI。
权重 SHA256 `07c308cf…84df9`（25,888,640 B），逐项证据见该目录下的 `metrics.json`
与 `inference.log`；服务链路（`/api/status` `ready=true`、`/api/detect`、`/api/render`）同图复验通过。
> 证据快照说明：`metrics.json` / `inference.log` 生成于仓名迁移前，`weight.path` 仍写旧目录 `IDPhoto-Lite\weights\…`；当前仓为 `IDPhoto-Mini`，权重文件按现仓 `weights/` 解析，历史路径不影响复现。

## 显存与性能

- 首版设计档位：**6GB 消费级**。官方参考（Mac M1 Max、非 GPU、CPU）：MODNet+MTCNN 内存约 410MB，
  单张千像素级图片约 0.2–0.3s。
- 本机实测（Windows + CPU，onnxruntime 1.32.0）：512×600 输入走完整链路约 **2.4s**
  （人脸检测 1.31s + MODNet 抠图 0.86s + 裁剪/导出 0.05s），与设计档位相符。
- 无独显要求；不引入 CUDA 依赖。

## 许可

- 本项目外壳代码：Apache-2.0（[LICENSE](LICENSE)）。
- 权重：MODNet Apache-2.0；MTCNN（mtcnn-runtime）Apache-2.0。详见 [docs/MODELS.md](docs/MODELS.md) 与 [THIRD_PARTY_NOTICES.md](docs/THIRD_PARTY_NOTICES.md)。
- 中国证件照尺寸仅作常用预设，**不保证满足任何官方证件审核要求**。

## 隐私边界

- 默认在本机内存与回环服务中处理；远程服务发现仅允许 `127.0.0.1`/`localhost`/`::1`，拒绝 `file` 等 scheme 与 URL userinfo。
- 只有显式 `--allow-remote` 才可向非本机 HTTP(S) 服务发送图片；未授权时 CLI 明确警告并回退直调，不发出请求。
- 不提供、也不计划提供云端识别/审核能力；远程任务记录只存文件/目录 basename、服务 origin 与输出文件名，不存图片字节或绝对路径。

## 已知限制（首版）

- 无人脸旋转对齐；侧脸/大角度倾斜不做自动构图，直接转手动裁剪。
- 抠图仅 MODNet；对纯色换底场景未使用 `hivision_modnet`（许可原因）。
- 任务结果保存在进程内存，服务重启即清空。
- 真实推理已在单张公有领域人像上跑通自动链路；批量多张、JPEG/自定义像素/DPI/多底色/
  feather 组合、部分失败与缩略图均由 fake 模型的自动化测试覆盖（R5-A），未做真实模型批量回归。
- 人脸边界（无脸/多脸/侧脸/遮挡/贴边）只用 mock 检测结果验证了拒绝与手动兜底，
  真实 MTCNN 在这些场景下的检出表现待 R5-B 串行回归。
- MTCNN 在低分辨率/强噪点老照片上依赖默认阈值；漏检时按设计转「手动裁剪」，不会伪造结果。
- 本次 `canvasPos` 显示尺寸换算与预设 change 清空自定义值仅为静态代码改动；未运行浏览器、Playwright、内置浏览器或 GUI，UI 行为未验证。

## CLI（全局命令）

安装桌面包后，安装目录会加入当前用户 PATH，可在任意终端调用 `idphoto`；
开发态可用 `python idphoto/cli_main.py ...` 或 `python -m idphoto.cli.app ...`。

```powershell
idphoto --help
idphoto presets list --json
idphoto detect -i photo.jpg --json
idphoto render -i photo.jpg -o outputs --size-spec preset:二寸 --json
idphoto batch --input-dir photos/ -o outputs --resume --json
idphoto jobs list --json
idphoto models status --json
idphoto system health --json
idphoto serve --port 8765          # 独立服务；端口写入 %LOCALAPPDATA%\IDPhoto-Mini\data\.server_port
```

- `--json`、`--no-remote`、`--server`、`--allow-remote` 可写在任意位置；stdout 只输出稳定 JSON 信封（`ok/command/data` 或 `ok/error/error_code`），日志与降级原因走 stderr。
- 退出码：`0` 成功 / `1` 业务失败 / `2` 用法错误 / `3` 未就绪（缺权重、人脸不可靠）。
- `detect/render/batch` 默认尝试复用常驻服务（显式 `--server` > `IDPHOTO_CLI_SERVER` > 端口文件，2s 探测）；`--no-remote` 强制直调。远程发现默认只允许 loopback，非本机地址须显式 `--allow-remote`；未授权或六种远程失败均带明确警告回落直调。
- 产物固定落 `outputs/`（`-o` 可改）；任务元数据落 `data/cli_jobs.json`，使 `jobs` 跨命令可查。远程记录不保存绝对路径或图片字节。
- 人脸不可靠时 CLI 返回 `NOT_READY(3)` 并提示 `--mode manual --crop-rect x,y,w,h`，不会交付空图。
- 详细决策与边界见 [docs/ADR-CLI-AND-UPDATE.md](docs/ADR-CLI-AND-UPDATE.md)。

## 更新路线（单一完整包）

桌面端「检查更新」与官网下载使用**同一个完整安装包**，没有增量 zip 或第二套资产：

1. 客户端检查最新 Release，只认 `IDPhoto-Mini-Setup-v<version>.exe`（不存在则明确提示不可用）。
2. 用户点击授权后下载完整 exe；更新器先用内置 `family-release-2026` 公钥验证 `SHA256SUMS.sig`，再按 `SHA256SUMS` 校验安装包；验签或哈希失败即中止，不安装。
3. 发出 `update-installing` 事件 → 应用有序退出 → 更新助手备份 `app/`，以 `/S /RELAUNCH` 启动 NSIS 静默安装。
4. 安装器装完按 `/RELAUNCH` 自动拉起应用；更新助手读取 `FAMILY_UPDATE_RESULT` 并做 `/api/status` 健康检查，失败则恢复备份 `app/` 并重启旧版。
5. 老用户重复运行安装包是就地覆盖（用户数据在 `%LOCALAPPDATA%\IDPhoto-Mini`，不被删除）；新用户是**全新安装**。

更新源默认是 `ReSerendipity/IDPhoto-Mini`，可用环境变量 `IDPHOTO_UPDATE_REPO` 覆盖；
历史 Release 资产默认不动。CI 端到端验收见 `.github/workflows/verify-relaunch.yml`。

## 质量门禁

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check idphoto tests scripts
.\.venv\Scripts\python.exe -m mypy idphoto scripts tests
```

CI（`.github/workflows/ci.yml`）跑同一组命令 + `cargo test`；pre-commit 使用 `language: system` hooks。

## 目录结构

```
idphoto/            核心包（sizes/imaging/models/pipeline/jobs/server/paths/service/server_port）
idphoto/cli/        CLI 命令族（app/output/service/remote/job_store）
idphoto/cli_main.py CLI 脚本直跑入口
static/index.html  本地 Web 工作台（单页，无外部 CDN）
scripts/           权重下载、浏览器验收、desktop_launch.py、staging/构建脚本
scripts/installer/idphoto.cmd  CLI shim（ASCII-only）
scripts/installer/setup.nsi  NSIS 安装器（PATH 注册 + 卸载精确移除 + /S /RELAUNCH）
desktop/           Tauri v2 桌面壳（加载页 + Python 进程管理 + 健康轮询 + 更新）
config/models.json 模型清单（URL/许可/档位）
docs/MODELS.md     代码与权重许可逐项说明
docs/FACE-BOUNDARIES.md 人脸边界与手动裁剪规则
docs/RELEASE_PROFILE.md 发版档案（端口/入口/健康/安装契约）
docs/ADR-CLI-AND-UPDATE.md CLI 与更新路线 ADR
tests/             自动化测试
```

## 架构

组件依赖、数据流、外部运行时与变更影响面见 [ARCHITECTURE.md](ARCHITECTURE.md)。

## English

IDPhoto-Mini is a local ID-photo studio. You drop in a portrait, optionally detect the face and adjust the crop, pick a size / background / DPI preset, and export standard PNG or JPEG photos. The server binds 127.0.0.1 and processes images locally; pictures are only sent to a non-local service when you explicitly pass `--allow-remote` on the CLI. Start it with `python -m idphoto` (default http://127.0.0.1:8765). Weights are not bundled: run `scripts/download_models.py` to fetch the official MODNet ONNX (~24.7 MB, Apache-2.0), while the MTCNN weights ship inside the `mtcnn-runtime` wheel. With no weights present the UI shows NOT_READY and refuses to produce blank or fabricated photos.

![Completed job: result entry with inline thumbnail, 295×413px · 300DPI · PNG metadata and a download link](docs/assets/readme-idphoto-mini-02-result-20261214.png)

*Caption: a completed render job in the workbench — the result entry shows an inline thumbnail, `295×413px · 300DPI · PNG` metadata and a download link. Screenshot taken on 2026-12-14 from the real running local server.*
