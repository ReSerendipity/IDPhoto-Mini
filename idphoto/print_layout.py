"""打印排版模板（IDP-06）：5 寸 / 6 寸 / A4 拼版与 ICC 配置。

只做纯图像计算，不依赖 FastAPI；HTTP 路由负责取任务结果并返回文件。
所有尺寸以毫米定义，按模板 DPI 换算为像素；照片按原像素粘贴，不缩放，
避免二次重采样破坏证件照清晰度。
"""

from __future__ import annotations

import io
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from PIL import Image, ImageCms


@dataclass(frozen=True)
class PrintTemplate:
    id: str
    label: str
    width_mm: float
    height_mm: float
    dpi: int = 300
    margin_mm: float = 3.0
    gap_mm: float = 2.0

    @property
    def width_px(self) -> int:
        return _mm_to_px(self.width_mm, self.dpi)

    @property
    def height_px(self) -> int:
        return _mm_to_px(self.height_mm, self.dpi)


PRINT_TEMPLATES: dict[str, PrintTemplate] = {
    "photo-6": PrintTemplate("photo-6", "6 寸（4×6 英寸）", 101.6, 152.4),
    "photo-5": PrintTemplate("photo-5", "5 寸（3.5×5 英寸）", 88.9, 127.0),
    "a4": PrintTemplate("a4", "A4（210×297 mm）", 210.0, 297.0),
}


def _mm_to_px(mm: float, dpi: int) -> int:
    return max(1, round(mm / 25.4 * dpi))


def get_template(template_id: str) -> PrintTemplate:
    try:
        return PRINT_TEMPLATES[template_id]
    except KeyError as exc:
        raise ValueError(f"未知打印模板: {template_id}") from exc


def templates_payload() -> dict[str, Any]:
    return {
        "templates": [
            {
                "id": t.id,
                "label": t.label,
                "width_mm": t.width_mm,
                "height_mm": t.height_mm,
                "width_px": t.width_px,
                "height_px": t.height_px,
                "dpi": t.dpi,
                "margin_mm": t.margin_mm,
                "gap_mm": t.gap_mm,
            }
            for t in PRINT_TEMPLATES.values()
        ],
        "icc": {
            "env": "IDPHOTO_ICC_PROFILE",
            "configured": bool(os.environ.get("IDPHOTO_ICC_PROFILE")),
            "note": "设置该环境变量为 ICC 文件绝对路径；缺失时按 sRGB 输出，不阻断排版。",
        },
    }


def plan_sheet(template: PrintTemplate, photo_w: int, photo_h: int, count: int) -> dict[str, Any]:
    """计算网格位置；照片不缩放，放不下时抛 ValueError。"""
    if photo_w <= 0 or photo_h <= 0:
        raise ValueError("照片尺寸必须为正数")
    if count <= 0:
        raise ValueError("至少需要一张照片")

    margin = _mm_to_px(template.margin_mm, template.dpi)
    gap = _mm_to_px(template.gap_mm, template.dpi)
    usable_w = template.width_px - margin * 2
    usable_h = template.height_px - margin * 2
    if photo_w > usable_w or photo_h > usable_h:
        raise ValueError("单张照片超过模板可用区域，请降低 DPI 或换更大模板")

    cols = max(1, (usable_w + gap) // (photo_w + gap))
    rows = max(1, (usable_h + gap) // (photo_h + gap))
    capacity = cols * rows
    if count > capacity:
        raise ValueError(f"模板最多容纳 {capacity} 张，当前 {count} 张")

    grid_w = cols * photo_w + (cols - 1) * gap
    grid_h = rows * photo_h + (rows - 1) * gap
    start_x = margin + (usable_w - grid_w) // 2
    start_y = margin + (usable_h - grid_h) // 2

    positions = []
    for index in range(count):
        row, col = divmod(index, cols)
        positions.append(
            {
                "index": index,
                "x": start_x + col * (photo_w + gap),
                "y": start_y + row * (photo_h + gap),
            }
        )
    return {
        "template": template.id,
        "width_px": template.width_px,
        "height_px": template.height_px,
        "dpi": template.dpi,
        "columns": cols,
        "rows": rows,
        "capacity": capacity,
        "positions": positions,
    }


def load_icc_profile(path: str | None = None) -> bytes | None:
    """读取 ICC 文件并返回原始字节；未配置/不可读时返回 None（回退 sRGB）。"""
    raw = path or os.environ.get("IDPHOTO_ICC_PROFILE", "")
    if not raw:
        return None
    profile_path = Path(raw)
    if not profile_path.is_file():
        return None
    try:
        profile = ImageCms.getOpenProfile(str(profile_path))
        return profile.tobytes()
    except (OSError, ImageCms.PyCMSError):
        return None


def compose_sheet(
    image_paths: Iterable[str | Path],
    template: PrintTemplate,
    *,
    background: str = "#ffffff",
    icc_profile: bytes | None = None,
) -> tuple[Image.Image, bytes | None]:
    """把照片按网格拼到白底画布，返回 (RGB 图像, ICC 字节)。"""
    paths = [Path(p) for p in image_paths]
    if not paths:
        raise ValueError("至少需要一张照片")

    opened: list[Image.Image] = []
    try:
        for path in paths:
            with Image.open(path) as source:
                opened.append(source.convert("RGB").copy())
        photo_w, photo_h = opened[0].size
        for image in opened[1:]:
            if image.size != (photo_w, photo_h):
                raise ValueError("同一版面的照片尺寸必须一致")
        plan = plan_sheet(template, photo_w, photo_h, len(opened))
        canvas = Image.new("RGB", (template.width_px, template.height_px), background)
        for image, pos in zip(opened, plan["positions"]):
            canvas.paste(image, (pos["x"], pos["y"]))

        # 有 ICC 时做一次 sRGB -> 目标 profile 转换；失败则保留 sRGB 原图。
        output_profile = None
        if icc_profile:
            try:
                src = ImageCms.createProfile("sRGB")
                dst = ImageCms.ImageCmsProfile(io.BytesIO(icc_profile))
                converted = ImageCms.profileToProfile(
                    canvas,
                    src,
                    dst,
                    outputMode="RGB",
                    renderingIntent=0,  # type: ignore[arg-type]
                )
                if converted is not None:
                    canvas = converted
                    output_profile = icc_profile
            except (OSError, ImageCms.PyCMSError):
                output_profile = None
        return canvas, output_profile
    finally:
        for image in opened:
            image.close()


def save_sheet(
    image_paths: Iterable[str | Path],
    template: PrintTemplate,
    output_path: str | Path,
    *,
    background: str = "#ffffff",
    icc_profile: bytes | None = None,
) -> Path:
    canvas, profile = compose_sheet(
        image_paths, template, background=background, icc_profile=icc_profile
    )
    try:
        kwargs: dict[str, Any] = {"format": "PNG", "dpi": (template.dpi, template.dpi)}
        if profile:
            kwargs["icc_profile"] = profile
        canvas.save(output_path, **kwargs)
        return Path(output_path)
    finally:
        canvas.close()
