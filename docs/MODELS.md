# 模型清单与许可（docs/MODELS.md）

> 核查日期：2026-11-24。权重**不入库、不随安装包分发**；下载由用户主动执行。

## 首版使用的模型

### 1. MODNet（人像抠图）

- 代码与权重许可：**Apache-2.0**（MODNet 仓库声明「code, models, and demos（不含 doc/gif）均 Apache-2.0」）
- 上游：<https://github.com/ZHKKKe/MODNet>（访问日期 2026-11-24）
- 使用文件：`weights/modnet_photographic_portrait_matting.onnx`（官方权重转 ONNX，24.7MB）
- 下载地址（官方发布页托管）：
  `https://github.com/Zeyi-Lin/HivisionIDPhotos/releases/download/pretrained-model/modnet_photographic_portrait_matting.onnx`
- 备用镜像（官方 README 明示）：<https://swanhub.co/ZeYiLin/HivisionIDPhotos_models/tree/main>
- 硬件：纯 CPU 即可。官方性能参考（Mac M1 Max、非 GPU、CPU）：MODNet+MTCNN 组合内存约 410MB，512×715 图约 0.21s，764×1146 图约 0.25s。→ 6GB 消费级档有官方依据；Windows 实测数值可能不同（估算，未实测）。

### 2. MTCNN（人脸检测）

- 许可：**Apache-2.0**（PyPI 元数据；homepage <https://github.com/SAKURA-CAT/mtcnn-runtime>）
- 引入方式：`pip install mtcnn-runtime>=1.0.0`（wheel 约 1.9MB，内置 P/R/O-Net 权重）
- 特点：离线、纯 CPU、毫秒级；官方标注检测精度较低（侧脸/遮挡场景可能漏检）
- 对策：检测失败必须明确提示并允许手动裁剪，不得静默输出错误照片。

## 明确不使用（许可或硬件不适合首版）

| 项目 | 原因 |
|---|---|
| `hivision_modnet.onnx` | 对纯色换底适配更好，但上游**未单独明示该权重许可**；按 COMMON-R1 约束禁用 |
| `rmbg-1.4`（BRIA） | 非首版选型；体积 176MB 起 |
| `birefnet-v1-lite`（ZhengPeng7） | 非首版选型；官方 GPU 加速路径约需 16GB 显存 |
| Face++ 在线 API | 需要上传人脸到第三方，违反「图片只在本地」的隐私边界 |

## 下载方式

```powershell
python scripts/download_models.py            # 下载 MODNet ONNX 到 weights/
python scripts/download_models.py --force    # 覆盖已有
```

无权重时服务照常启动，UI 显示 `NOT_READY`，渲染接口返回 503，绝不静默假成功。

## 代码许可 vs 权重许可

| 层 | 许可 |
|---|---|
| 本项目外壳代码 | Apache-2.0（LICENSE） |
| MODNet 代码 + 权重 | Apache-2.0（继承自上游，不覆盖） |
| mtcnn-runtime 代码 + 内置权重 | Apache-2.0 |
| 运行依赖（FastAPI/Pillow/onnxruntime 等） | 各自上游许可，见 THIRD_PARTY_NOTICES.md |
