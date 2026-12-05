# 第三方组件声明

IDPhoto-Mini 的外壳代码为独立实现（Apache-2.0），运行时依赖以下第三方软件。
本文件仅列示依赖与其许可，不含任何上游源码或权重。

## 运行时依赖（pip）

| 组件 | 许可 | 用途 |
|---|---|---|
| FastAPI | MIT | 本地 Web 工作台 HTTP 层 |
| Starlette | BSD-3-Clause | ASGI 框架（FastAPI 依赖） |
| Pydantic | MIT | 请求校验（FastAPI 依赖） |
| uvicorn | BSD-3-Clause | ASGI 服务器 |
| numpy | BSD-3-Clause | 图像数组运算 |
| Pillow | HPND（历史开源许可，类 BSD） | 图像解码、裁剪、导出与 DPI 元数据 |
| onnxruntime | MIT | MODNet / MTCNN(onnx) 推理运行时 |
| opencv-python-headless | Apache-2.0 | mtcnn-runtime 内部图像处理依赖 |
| mtcnn-runtime | Apache-2.0 | MTCNN 人脸检测（wheel 内置权重） |
| pytest | MIT | 自动化测试 |

以上组件均随 PyPI 正常安装，未被修改、未被重新许可。

## 模型权重（不随项目分发，需用户自行下载）

| 权重 | 许可 | 来源 | 说明 |
|---|---|---|---|
| modnet_photographic_portrait_matting.onnx | Apache-2.0 | MODNet 官方权重转 ONNX，由 HivisionIDPhotos Release 托管 | 详见 docs/MODELS.md |
| MTCNN 三网权重（P/R/O-Net） | Apache-2.0 | mtcnn-runtime wheel 内置 | 同上 |

## 明确不使用

- `hivision_modnet.onnx`：上游未单独明示权重许可，首版禁用（见 config/models.json 的 avoided 列表）。
- RMBG-1.4、BiRefNet 系列：非首版选型。
