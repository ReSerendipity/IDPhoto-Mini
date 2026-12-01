"""证件照尺寸预设与 DPI 计算。

预设从 `config/templates.json` 加载；原始像素/公制规格源自官方
HivisionIDPhotos `demo/assets/size_list_CN.csv`（300 DPI，访问日期 2026-11-24），
底色取自 `demo/assets/color_list_CN.csv`。
中国证件照尺寸仅作常用预设，不代表满足任何官方审核要求。
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

from .errors import InvalidInputError
from .paths import TEMPLATES_PATH

MIN_PX, MAX_PX = 16, 8000
MIN_MM, MAX_MM = 5.0, 300.0
MIN_DPI, MAX_DPI = 72, 1200


@dataclass(frozen=True)
class TemplateSet:
    reference_dpi: int
    sizes_px: dict[str, tuple[int, int]]
    sizes_mm: dict[str, tuple[float, float]]
    backgrounds: list[dict[str, str]]


def _template_error(path: Path, reason: str) -> InvalidInputError:
    return InvalidInputError(f"模板配置 {path}：{reason}")


def load_templates(
    path: Path = TEMPLATES_PATH,
) -> TemplateSet:
    """加载并严格校验模板，返回带参考 DPI 的完整模板集。

    缺文件、坏 JSON 或任一字段不合法都直接报错，不静默回退硬编码预设。
    """

    path = Path(path)
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise _template_error(path, f"读取失败：{exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise _template_error(
            path, f"JSON 解析失败（第 {exc.lineno} 行第 {exc.colno} 列）：{exc.msg}"
        ) from exc

    if not isinstance(data, dict):
        raise _template_error(path, "根节点必须是 JSON 对象")
    version = data.get("schema_version")
    if isinstance(version, bool) or not isinstance(version, int) or version != 1:
        raise _template_error(path, "schema_version 必须是整数 1")
    reference_dpi = data.get("reference_dpi")
    if isinstance(reference_dpi, bool) or not isinstance(reference_dpi, int):
        raise _template_error(path, f"reference_dpi 必须是 {MIN_DPI}-{MAX_DPI} 的整数")
    if not MIN_DPI <= reference_dpi <= MAX_DPI:
        raise _template_error(path, f"reference_dpi 需在 {MIN_DPI}-{MAX_DPI} 之间")

    size_rows = data.get("sizes")
    if not isinstance(size_rows, list) or not size_rows:
        raise _template_error(path, "sizes 必须是非空列表")
    background_rows = data.get("backgrounds")
    if not isinstance(background_rows, list) or not background_rows:
        raise _template_error(path, "backgrounds 必须是非空列表")

    sizes_px: dict[str, tuple[int, int]] = {}
    sizes_mm: dict[str, tuple[float, float]] = {}
    for index, item in enumerate(size_rows):
        where = f"sizes[{index}]"
        if not isinstance(item, dict):
            raise _template_error(path, f"{where} 必须是对象")
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            raise _template_error(path, f"{where}.name 必须是非空字符串")
        if name in sizes_px:
            raise _template_error(path, f"{where}.name 重复：{name}")

        pixels: list[int] = []
        for field in ("width_px", "height_px"):
            value = item.get(field)
            if isinstance(value, bool) or not isinstance(value, int):
                raise _template_error(path, f"{where}.{field} 必须是整数（不能为 bool）")
            if not MIN_PX <= value <= MAX_PX:
                raise _template_error(path, f"{where}.{field} 需在 {MIN_PX}-{MAX_PX} 之间")
            pixels.append(value)
        sizes_px[name] = (pixels[0], pixels[1])

        has_width_mm = "width_mm" in item
        has_height_mm = "height_mm" in item
        if has_width_mm != has_height_mm:
            raise _template_error(path, f"{where} 的 width_mm/height_mm 必须成对提供")
        if has_width_mm:
            millimeters: list[float] = []
            for field in ("width_mm", "height_mm"):
                value = item[field]
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise _template_error(path, f"{where}.{field} 必须是有限数值")
                try:
                    finite = math.isfinite(value)
                except OverflowError:
                    finite = False
                if not finite:
                    raise _template_error(path, f"{where}.{field} 必须是有限数值")
                if not MIN_MM <= value <= MAX_MM:
                    raise _template_error(
                        path, f"{where}.{field} 需在 {MIN_MM:g}-{MAX_MM:g}mm 之间"
                    )
                millimeters.append(float(value))
            sizes_mm[name] = (millimeters[0], millimeters[1])

    backgrounds: list[dict[str, str]] = []
    background_names: set[str] = set()
    for index, item in enumerate(background_rows):
        where = f"backgrounds[{index}]"
        if not isinstance(item, dict):
            raise _template_error(path, f"{where} 必须是对象")
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            raise _template_error(path, f"{where}.name 必须是非空字符串")
        if name in background_names:
            raise _template_error(path, f"{where}.name 重复：{name}")
        color = item.get("hex")
        if not isinstance(color, str):
            raise _template_error(path, f"{where}.hex 必须是字符串")
        try:
            normalized = normalize_hex(color)
        except InvalidInputError as exc:
            raise _template_error(path, f"{where}.hex 不合法：{color}") from exc
        background_names.add(name)
        backgrounds.append({"name": name, "hex": normalized})

    return TemplateSet(reference_dpi, sizes_px, sizes_mm, backgrounds)


@dataclass(frozen=True)
class SizeSpec:
    width_px: int
    height_px: int
    dpi: int
    source: str
    width_mm: float | None = None
    height_mm: float | None = None


def mm_to_px(mm: float, dpi: int) -> int:
    return int(round(mm / 25.4 * dpi))


def px_to_mm(px: int, dpi: int) -> float:
    return round(px / dpi * 25.4, 2)


def _check_dpi(dpi) -> int:
    try:
        dpi_i = int(dpi)
    except (TypeError, ValueError):
        raise InvalidInputError("DPI 必须是整数")
    if not (MIN_DPI <= dpi_i <= MAX_DPI):
        raise InvalidInputError(f"DPI 需在 {MIN_DPI}-{MAX_DPI} 之间")
    return dpi_i


def _parse_pair(text: str, what: str) -> tuple[float, float]:
    parts = text.lower().replace("×", "x").split("x")
    if len(parts) != 2:
        raise InvalidInputError(f"{what}格式应为 宽x高，例如 25x35")
    try:
        a, b = float(parts[0].strip()), float(parts[1].strip())
    except ValueError:
        raise InvalidInputError(f"{what}的宽高必须是数字")
    return a, b


def parse_size_spec(spec, dpi=300) -> SizeSpec:
    """解析尺寸规格：preset:<名称> / mm:宽x高 / px:宽x高。"""

    spec = str(spec).strip()
    dpi_i = _check_dpi(dpi)

    if spec.startswith("preset:"):
        name = spec.split(":", 1)[1].strip()
        if name not in OFFICIAL_PRESETS_PX:
            raise InvalidInputError(f"未知预设尺寸：{name}")
        w, h = OFFICIAL_PRESETS_PX[name]
        return SizeSpec(
            width_px=w,
            height_px=h,
            dpi=dpi_i,
            source=f"官方预设·{name}",
            width_mm=px_to_mm(w, dpi_i),
            height_mm=px_to_mm(h, dpi_i),
        )

    if spec.startswith("mm:"):
        w_mm, h_mm = _parse_pair(spec.split(":", 1)[1], "毫米尺寸")
        if not (MIN_MM <= w_mm <= MAX_MM and MIN_MM <= h_mm <= MAX_MM):
            raise InvalidInputError(f"毫米尺寸需在 {MIN_MM:g}-{MAX_MM:g}mm 之间")
        w_px, h_px = mm_to_px(w_mm, dpi_i), mm_to_px(h_mm, dpi_i)
        return SizeSpec(w_px, h_px, dpi_i, f"自定义毫米 {w_mm:g}x{h_mm:g}mm", w_mm, h_mm)

    if spec.startswith("px:"):
        px_w, px_h = _parse_pair(spec.split(":", 1)[1], "像素尺寸")
        if not (MIN_PX <= px_w <= MAX_PX and MIN_PX <= px_h <= MAX_PX):
            raise InvalidInputError(f"像素尺寸需在 {MIN_PX}-{MAX_PX} 之间")
        w_i, h_i = int(round(px_w)), int(round(px_h))
        return SizeSpec(
            w_i, h_i, dpi_i, f"自定义像素 {w_i}x{h_i}",
            px_to_mm(w_i, dpi_i), px_to_mm(h_i, dpi_i),
        )

    raise InvalidInputError("尺寸格式应为 preset:<名称>、mm:宽x高 或 px:宽x高")


def normalize_hex(color: str) -> str:
    c = str(color).strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    if len(c) != 6 or any(ch not in "0123456789abcdefABCDEF" for ch in c):
        raise InvalidInputError(f"背景色 Hex 不合法：{color}")
    return "#" + c.lower()


def hex_to_rgb(color: str) -> tuple[int, int, int]:
    c = normalize_hex(color)[1:]
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


# 模块导入即加载默认配置；损坏时直接阻断 service、CLI 与 server 启动。
TEMPLATES = load_templates()
OFFICIAL_PRESETS_PX: dict[str, tuple[int, int]] = TEMPLATES.sizes_px
MM_PRESETS: dict[str, tuple[float, float]] = TEMPLATES.sizes_mm
BACKGROUND_COLORS: list[dict[str, str]] = TEMPLATES.backgrounds
