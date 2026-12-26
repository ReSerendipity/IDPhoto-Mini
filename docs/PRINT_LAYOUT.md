# 打印排版模板与 ICC（IDP-06）

提供三套按毫米定义的拼版模板；照片按原始像素粘贴，不缩放，避免二次重采样。

| 模板 ID | 名称 | 画布（300 DPI） | 默认边距 | 默认间距 |
| --- | --- | --- | --- | --- |
| `photo-6` | 6 寸（4×6 英寸） | 1200×1800 | 3 mm | 2 mm |
| `photo-5` | 5 寸（3.5×5 英寸） | 1050×1500 | 3 mm | 2 mm |
| `a4` | A4（210×297 mm） | 2480×3508 | 3 mm | 2 mm |

## API

- `GET /api/print/templates`：模板目录、像素尺寸、ICC 配置状态。
- `POST /api/print/sheet`：

```json
{
  "job_id": "已完成任务 ID",
  "template": "photo-6",
  "indexes": [0, 1]
}
```

`indexes` 可省略，默认使用全部成功结果；返回 `image/png`，文件名为
`idphoto_print_<template>_<count>.png`。单张照片超过模板可用区域或数量超过容量时返回
`400 LAYOUT_FAILED`，不会静默裁切。

## ICC

- 环境变量 `IDPHOTO_ICC_PROFILE` 指向 ICC 文件绝对路径；设置后排版会把 sRGB 转为该 profile 并写入 PNG。
- 未设置、文件不存在或 profile 无法解析时回退 sRGB，不阻断排版。
- 当前不提供 UI 上传 ICC；避免任意文件路径进入渲染链。需要换 profile 时改环境变量并重启服务。

## 验证

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_print_layout.py -q
```

覆盖：三模板目录、网格容量/越界、真实 PNG 拼版尺寸、ICC 读取与应用、API 契约。
