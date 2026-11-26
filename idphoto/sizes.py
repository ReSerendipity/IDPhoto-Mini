"""证件照尺寸预设与 DPI 计算。

像素预设取自官方 HivisionIDPhotos `demo/assets/size_list_CN.csv`（300 DPI，
访问日期 2026-11-24）；底色取自 `demo/assets/color_list_CN.csv`。
中国证件照尺寸仅作常用预设，不代表满足任何官方审核要求。
"""

from __future__ import annotations

from dataclasses import dataclass

from .errors import InvalidInputError

# (宽, 高) 像素 @300DPI，源自官方 size_list_CN.csv
OFFICIAL_PRESETS_PX: dict[str, tuple[int, int]] = {
    "一寸": (295, 413),
    "二寸": (413, 626),
    "小一寸": (260, 378),
    "小二寸": (413, 531),
    "大一寸": (390, 567),
    "大二寸": (413, 626),
    "五寸": (1050, 1499),
    "教师资格证": (295, 413),
    "国家公务员考试": (295, 413),
    "初级会计考试": (295, 413),
    "英语四六级考试": (144, 192),
    "计算机等级考试": (390, 567),
    "研究生考试": (531, 709),
    "社保卡": (358, 441),
    "电子驾驶证": (260, 378),
    "美国签证": (600, 600),
    "日本签证": (295, 413),
    "韩国签证": (413, 531),
}

# 常见公制尺寸（宽, 高）毫米，用于自定义毫米输入与换算展示
MM_PRESETS: dict[str, tuple[float, float]] = {
    "一寸": (25.0, 35.0),
    "二寸": (35.0, 49.0),
    "小一寸": (22.0, 32.0),
    "小二寸": (35.0, 45.0),
    "大一寸": (33.0, 48.0),
    "五寸": (89.0, 127.0),
    "美国签证": (51.0, 51.0),
    "日本签证": (35.0, 45.0),
    "韩国签证": (35.0, 45.0),
}

# 官方 color_list_CN.csv
BACKGROUND_COLORS: list[dict[str, str]] = [
    {"name": "白色", "hex": "#ffffff"},
    {"name": "蓝色", "hex": "#628bce"},
    {"name": "红色", "hex": "#d74532"},
    {"name": "黑色", "hex": "#000000"},
    {"name": "深蓝色", "hex": "#4b6190"},
    {"name": "浅灰色", "hex": "#f2f0f0"},
]

MIN_PX, MAX_PX = 16, 8000
MIN_MM, MAX_MM = 5.0, 300.0
MIN_DPI, MAX_DPI = 72, 1200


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
