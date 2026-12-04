# 模型清单与许可（docs/MODELS.md）

> 核查日期：2026-11-24。权重**不入库、不随安装包分发**；下载由用户主动执行。

## 首版使用的模型

### 1. MODNet（人像抠图）

- 代码与权重许可：**Apache-2.0**（MODNet 仓库声明「code, models, and demos（不含 doc/gif）均 Apache-2.0」）
- 上游：<https://github.com/ZHKKKe/MODNet>（访问日期 2026-11-24）
- 使用文件：`weights/modnet_photographic_portrait_matting.onnx`（官方权重转 ONNX，24.7MB）
- 下载地址（魔搭镜像，默认源）：
  <https://modelscope.cn/models/ReSerendipity/IDPhoto-Mini-Models>
  `https://modelscope.cn/models/ReSerendipity/IDPhoto-Mini-Models/resolve/master/modnet_photographic_portrait_matting.onnx`
- 回退源：GitHub 官方发布页
  `https://github.com/Zeyi-Lin/HivisionIDPhotos/releases/download/pretrained-model/modnet_photographic_portrait_matting.onnx`
- 人工兜底镜像（官方 README 明示）：<https://swanhub.co/ZeYiLin/HivisionIDPhotos_models/tree/main>
- 硬件：纯 CPU 即可。官方性能参考（Mac M1 Max、非 GPU、CPU）：MODNet+MTCNN 组合内存约 410MB，512×715 图约 0.21s，764×1146 图约 0.25s。→ 6GB 消费级档有官方依据。
- **本机验证（2026-11-24）**：字节数 25,888,640；SHA256 `07c308cf0fc7e6e8b2065a12ed7fc07e1de8febb7dc7839d7b7f15dd66584df9`；
  ONNX I/O 为 `input` float32 `[batch,3,H,W]` → `output` float32 `[batch,1,H,W]`；onnxruntime 1.32.0（CPUExecutionProvider）加载与真实推理通过。

### 2. MTCNN（人脸检测）

- 许可：**Apache-2.0**（PyPI 元数据；homepage <https://github.com/SAKURA-CAT/mtcnn-runtime>）
- 引入方式：`pip install mtcnn-runtime>=1.0.0`（wheel 约 1.9MB，内置 P/R/O-Net 权重）
- 特点：离线、纯 CPU、毫秒级；官方标注检测精度较低（侧脸/遮挡场景可能漏检）
- 对策：检测失败必须明确提示并允许手动裁剪，不得静默输出错误照片。
  本版对漏检、多检、贴边裁切、不可靠框（比例异常/无关键点）统一转手动裁剪，
  规则与阈值见 [FACE-BOUNDARIES.md](FACE-BOUNDARIES.md)。

## 明确不使用（许可或硬件不适合首版）

| 项目 | 原因 |
|---|---|
| `hivision_modnet.onnx` | 对纯色换底适配更好，但上游**未单独明示该权重许可**；按 COMMON-R1 约束禁用 |
| `rmbg-1.4`（BRIA） | 非首版选型；体积 176MB 起 |
| `birefnet-v1-lite`（ZhengPeng7） | 非首版选型；官方 GPU 加速路径约需 16GB 显存 |
| Face++ 在线 API | 需要上传人脸到第三方，违反「图片只在本地」的隐私边界 |

## 下载方式

```powershell
python scripts/download_models.py            # 默认从魔搭下载 MODNet ONNX 到 weights/
python scripts/download_models.py --force    # 覆盖已有（仍执行完整校验）
```

脚本与 `config/models.json` 记录同一字节数 `25,888,640` 与 SHA256
`07c308cf0fc7e6e8b2065a12ed7fc07e1de8febb7dc7839d7b7f15dd66584df9`。
默认源为魔搭 `ReSerendipity/IDPhoto-Mini-Models`，失败后按顺序回退 GitHub release；
下载先写入 `*.part`，在 `replace` 到正式权重前硬校验字节数和 SHA256；任一不一致都会删除临时文件、
明确报错并保留旧权重。`--force` 只允许重新下载，不能绕过校验。已有权重且未加 `--force` 时直接跳过。

走 GitHub 回退时若因 TLS 吊销检查失败或大文件传输中断，可对**同一 URL**使用
`curl -L --ssl-no-revoke ...` 并以 `Range` 分片下载后按顺序拼接，再校验字节数与 SHA256
（本机 2026-11-24 即以此方式取得，哈希见上）。SwanHub 镜像在部分网络下不可达。

无权重时服务照常启动，UI 显示 `NOT_READY`，渲染接口返回 503，绝不静默假成功。

## 代码许可 vs 权重许可

| 层 | 许可 |
|---|---|
| 本项目外壳代码 | Apache-2.0（LICENSE） |
| MODNet 代码 + 权重 | Apache-2.0（继承自上游，不覆盖） |
| mtcnn-runtime 代码 + 内置权重 | Apache-2.0 |
| 运行依赖（FastAPI/Pillow/onnxruntime 等） | 各自上游许可，见 THIRD_PARTY_NOTICES.md |
