# 尺寸与底色模板

尺寸和背景色预设由仓库根目录的 `config/templates.json` 驱动。Web、CLI 与
`/api/presets` 共用 `TemplateSet`；原模块常量保持兼容。模板只在程序启动时加载，不提供运行时热更新。
`load_templates(path)` 返回 `TemplateSet(reference_dpi, sizes_px, sizes_mm, backgrounds)`。

## JSON schema

根节点是 JSON 对象，示例结构如下（字段值仅作格式示意）：

```json
{
  "schema_version": 1,
  "reference_dpi": 300,
  "sizes": [
    {
      "name": "尺寸名称",
      "width_px": 295,
      "height_px": 413,
      "width_mm": 25.0,
      "height_mm": 35.0
    }
  ],
  "backgrounds": [
    {"name": "底色名称", "hex": "#ffffff"}
  ]
}
```

| 字段 | 约束 |
| --- | --- |
| `schema_version` | 必须是整数 `1`；布尔值 `true` 不算整数 `1` |
| `reference_dpi` | 必须是 `72`–`1200` 的整数；默认配置为 `300` |
| `sizes` | 非空列表；各项必须是对象 |
| `sizes[].name` | 非空字符串；在尺寸类别内唯一 |
| `sizes[].width_px` / `height_px` | 必须是 `16`–`8000` 的整数；布尔值不允许 |
| `sizes[].width_mm` / `height_mm` | 可选的成对字段；必须是 `5`–`300`mm 的有限数值，布尔值不允许 |
| `backgrounds` | 非空列表；各项必须是对象 |
| `backgrounds[].name` | 非空字符串；在底色类别内唯一 |
| `backgrounds[].hex` | 字符串；沿用现有 Hex 规则，支持 `#RGB`/`#RRGGBB`（可省略 `#`），加载后规范为小写 `#rrggbb` |

尺寸与底色允许同名，因为唯一性分别在各自类别内检查。列表顺序就是 API 和页面展示顺序。
缺少毫米字段的尺寸只会出现在 `sizes_px` 中，不会生成 `sizes_mm` 项。

## 默认配置与对照样例

- `config/templates.json`：唯一自动启用的默认配置，完整保留原有 18 个像素尺寸、9 个毫米尺寸和 6 个底色。
- `config/templates.sample.json`：可直接调用 `load_templates()` 验证的对照样例，含 3 个名称明确带“样例”的尺寸和 3 个对比底色；程序不会自动读取或启用它。

样例可用于检查加载器或本地试验，但不代表官方规格。确认内容后，可将所需字段合并到默认配置。
不要直接把样例当作已审核的证件照规格使用。

## 修改模板

1. 编辑 `config/templates.json`，保持 UTF-8 JSON 格式与上述字段约束。
2. 运行下方的模板测试，确认数量、关键值及失败路径均通过。
3. 重启使用该仓库的 Web 服务或 CLI 进程。已启动的进程不会重新读取模板。

尺寸名称会组成 `preset:<名称>` 参数，重命名或删除已有尺寸可能影响现有调用方；建议先保留旧名称并新增条目。
修改像素会直接改变输出尺寸，修改 Hex 会改变默认底色，因此修改后应运行尺寸与导出矩阵测试。

缺文件、无法读取、JSON 损坏、版本/DPI 错误、空列表、重复名、类型错误、越界值、非有限毫米值或非法 Hex
都会抛出 `InvalidInputError`，消息中包含配置文件路径与具体原因。加载器绝不静默回退硬编码预设；
因此任何导入 `idphoto.sizes` 的入口（service、CLI、server）都会在默认模板损坏时启动失败。

## DPI 与规格口径

- `preset:<名称>` 的 `width_px`/`height_px` 是固定输出像素，不因请求中的 DPI 改变。
- 请求或 CLI 参数中的 DPI 只改变导出文件的 DPI 元数据，以及按 `px / dpi × 25.4` 得到的物理尺寸换算。
- `reference_dpi` 是模板来源的参考 DPI；用于把 `sizes_px` 换算为 API 的 physical 毫米，不缩放预设像素，也不覆盖 nominal 毫米字段。
- `width_mm`/`height_mm` 是保留的 nominal（标称）规格，用于原有 `sizes_mm` API；它们不一定等于像素按参考 DPI 换算出的物理尺寸。
- `/api/presets` 顶层返回 `reference_dpi`；`sizes_px[]` 保留 `name/width/height`，并新增 `physical_width_mm/physical_height_mm = round(px / reference_dpi × 25.4, 2)`。
- `sizes_mm[]` 的 `name/width_mm/height_mm` 保持 nominal 原值。调用方需要打印物理尺寸时使用 `sizes_px[]` 的 `physical_*`，需要标称规格时使用 `sizes_mm[]`，不要混用。

已知差异（本次迁移刻意保留，不作修正）：

- 二寸：像素 `413×626 @300DPI` 的 physical 尺寸为 `34.97×53.00mm`，nominal 毫米值为 `35×49mm`。
- 日本签证：像素 `295×413 @300DPI` 的 physical 尺寸为 `24.98×34.97mm`，nominal 毫米值为 `35×45mm`。

这些预设只是本地制作的常用起点，不保证通过官方审核；实际用途应以受理方当前公布的规格为准。

## 规格验收命令

在仓库根目录执行（Windows Git Bash）：

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/Scripts/python.exe -m pytest -p no:cacheprovider tests/test_templates_config.py tests/test_sizes.py tests/test_render_matrix.py
PYTHONDONTWRITEBYTECODE=1 .venv/Scripts/python.exe -m pytest -p no:cacheprovider
.venv/Scripts/python.exe -m ruff check idphoto tests scripts
.venv/Scripts/python.exe -m mypy idphoto scripts tests
```

模板与导出矩阵测试使用临时目录和合成图，不下载权重，也不执行真实模型推理。
