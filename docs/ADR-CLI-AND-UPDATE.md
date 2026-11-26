# ADR：CLI 适配与更新路线收敛

- 状态：已批准（任务书 `01-IDPhoto-Mini.md`）；2026-11-26 实施
- 适用范围：仅 `C:\Users\Doro\APP\repository\IDPhoto-Mini`
- 相关方法论：`Agent-Knowledge/skills/local-app-dependency-and-update`

## 1. 背景与现状复核（以实际源码为准）

| 维度 | 实际结论 |
|---|---|
| 后端 | FastAPI `idphoto/server.py`，`app = FastAPI(...)`；共 9 条路由（含 `/`，8 条 `/api/*`） |
| 伪 CLI | `idphoto/__main__.py` 只是 uvicorn 封装；`scripts/desktop_launch.py` 只接受 `--host/--port`，均非面向人/agent 的 CLI |
| 引擎 | 2 个：MODNet 抠图（ONNX 25MB，用户数据目录）+ MTCNN 检测（依赖 wheel 内置 ONNX） |
| 模型状态 | `ModelManager` 进程内单例，session/detector 惰性缓存；缺权重 → `NOT_READY` |
| 任务状态 | `JOBS` 仅内存，服务重启清空 |
| 错误契约 | HTTP 为 `{"error":{"code","message"}}`；CLI 复用 code，不另造一套 |
| 桌面壳 | Tauri v2 + single-instance；**全仓无 updater / check-update / 增量配置**（不是"两条假路线"，而是零路线） |
| 端口 | Rust `port_manager.rs` 预抓空闲端口传入 Python；无端口文件 |
| 安装布局 | `$INSTDIR\app\{idphoto,static,config,scripts,runtime}`；权重/数据在 `%LOCALAPPDATA%\IDPhoto-Mini` |
| 门禁 | 基线 99 个 pytest；无 ruff / mypy / pre-commit / CI |
| 仓库 | 无 git remote，无法本机校验 GitHub Release/CI 端到端 |

与任务书第 2 节的差异：① 任务书称"9 个 API 端点"，实为 8 条 `/api/*` + `/` 共 9 条路由；② 任务书称桌面壳"仅 single-instance、无 updater"，复核确认连死配置都没有，U 阶段需新建而不是删配置；③ README 声称 97 项测试，实收 99；④ 安装包内 CLI 位置是 `app\idphoto\cli_main.py`（单层 `app`），不是参考项目的 `app\app\integrated_app`；⑤ 任务书称 `ModelManager` "已常驻"，实测单例初始化判定用了名称改写不一致的标志（`__initialized` vs `_ModelManager__initialized`），每次构造都清空缓存，导致 MTCNN 反复加载——S4 已修并加回归测试。

## 2. 方案选型

1. **CLI 定位**：`idphoto`（安装后全局命令）= 直调 service layer 的可交付 CLI；HTTP 复用是可选加速，不是依赖。选"直调 service layer + JSON 双输出"，因为模型已进程内缓存、8 条 API 契约干净，且每命令独立进程天然需要明确退出码。
2. **命令族**：`detect / render / jobs / batch / presets / models(model) / engines / download / serve / system`。`--json` 与 `--no-remote`、`--server` 做 argv 预提取，任意位置生效。
3. **退出码**：0 成功 / 1 业务失败 / 2 用法错误 / 3 未就绪（含缺权重、人脸不可靠）。错误 code 复用 HTTP 侧：`NOT_READY / INVALID_INPUT / FACE_DETECTION / NOT_FOUND / CONFLICT / INTERNAL`。
4. **产物**：固定落 `outputs/`（可 `-o` 改），不再临时目录；文件名沿用 HTTP 下载端点的 `_safe_name` 规则。
5. **任务持久化**：直调路径下任务记录（仅元数据与输出路径，不含图片字节）落 `data/cli_jobs.json`，使 `jobs` 子命令跨进程可用；HTTP 路径任务的实时状态以服务端内存 `JOBS` 为准。边界：服务端重启后历史任务仍不可恢复，CLI 只保留"文件仍在"的记录。
6. **端口文件**：复用 Rust `port_manager.rs` 的唯一端口分配结果，由 Python 启动脚本（桌面 `desktop_launch.py` 与 CLI `serve`）把同一端口写入 `data/.server_port`；CLI 侧只读。显式 `--server` > `IDPHOTO_CLI_SERVER` > 端口文件，2s 探测。
7. **更新路线**：单一完整包（完整 NSIS 安装包）。安装包接受 `/S /RELAUNCH`；Rust 下载完整 exe + SHA256 → emit `update-installing` → `/S` 启动安装器 → 安装器装完自动拉起应用（自更新第 7 步）。官网与客户端更新使用同一资产，不做增量/原子换载。Release 历史资产不动。
8. **全局命令名**：全仓统一 `idphoto`（ADR 定名）；不引入 `idphoto-mini` 别名以免 PATH/快捷方式双份。

## 3. 分阶段决策

### P0（输出契约）
- `Result(ok/data/error/error_code/warnings/command)`；`emit` 支持 Human/JSON；JSON 模式下 stdout 在 import 前隔离（`begin_json_mode`）。
- `sys.exit(main())` 保证退出码落地；脚本直跑注入项目根到 `sys.path`，用绝对导入。

### P1（动作族）
- `detect` 与 HTTP `/api/detect` 共用 `service.detect_payload`；`render` 共用 `service.validate_render_params` 与 `pipeline.run_job`。
- 产物固定 `outputs/`；`jobs` 通过 JSON 记录跨进程查询。

### P2（数据类）
- `presets` 列表/详情复用 `sizes.py` 常量；顺序固定为字典声明序。
- `batch` 支持目录输入与 `--resume`（输出已存在则跳过）。

### P3（运维类）
- `models`/`engines`/`download` 走显式分派表 `ModelManager.ENGINE_DISPATCH`；未知引擎在加载前拒绝，不静默走默认。
- `download models` 默认只展示状态，需 `--confirm` 才联网；空路径参数一律先判空，避免 `abspath("")` 误读当前目录。

### P4（服务类）
- `serve` 拉起独立 FastAPI；`system status/health/config` 中配置项递归脱敏（token/password/secret/key/credential）。

### S3（复用常驻服务）
- 只让 `detect/render/batch` 默认尝试 HTTP；`--no-remote` 强制直调。
- 6 种降级（不可用 / 版本不符 / 端点缺失 / 响应非 JSON / 超时 / 认证失败）统一回落直调并在 stderr 记原因；行为不退化。
- 每命令独立进程，`model load` 不跨命令保持；这是 S3 存在的根本原因。

### S4（阻塞修复）
- 实测发现单例初始化标志名称改写不一致，修复为 `_init_done`；修复前服务端连续三次 detect 触发三次 MTCNN 自动加载，修复后第二次 detect 不再加载。
- 分派表显式登记，人脸不可靠场景在 CLI 前移为 `NOT_READY(3)` + 手动裁剪建议，不返回空图。
- 依赖版本冲突未在本仓发现（requirements 锁 CPU onnxruntime）；若后续出现，按方法论用隔离 venv + 子进程委托，主环境锁不动。
- 输出质量先人眼定性，数值只做回归证据。

### U（更新）
- 无旧增量路线可删；新增最小 updater（std + PowerShell，无新 Rust 依赖），与自写 NSIS 的 `/RELAUNCH` 成对实现。
- 验收三层：L1 静态契约测试；L2 最小 NSIS 探针；L3 CI workflow（本仓无 remote，L3 需配置远端后才能触发，如实标注 blocking）。

## 4. 风险与边界

- 用户权重不在安装包内；CLI 与桌面壳必须从 `%LOCALAPPDATA%\IDPhoto-Mini\weights` 读取，否则一律 `NOT_READY(3)`。
- CLI 复用服务时 `jobs` 依赖同一服务端进程；直调与 HTTP 的任务记录分别标注 `mode`，不混用。
- Windows `.cmd` 按活动代码页解析，shim 保持 ASCII-only；工具禁止直接调 `cmd.exe`，其逻辑用等价 Python 测试覆盖。
- 删除/清理一律精确单文件路径，禁止宽 glob。
