"""图像解码校验、裁剪几何、背景合成与带 DPI 元数据的导出。

全部为传统图像处理（PIL + numpy），不依赖模型权重，可独立测试。
"""

from __future__ import annotations

import io
import math

import numpy as np
from PIL import Image, ImageFilter, ImageOps

from .errors import InvalidInputError
from .sizes import hex_to_rgb, normalize_hex

MAX_FILE_BYTES = 20 * 1024 * 1024
MIN_SIDE, MAX_SIDE = 64, 12000
THUMB_MAX_SIDE = 160

_MAGIC_PREFIXES = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF8", b"BM")


def decode_image(data: bytes, filename: str = "") -> Image.Image:
    """校验并解码上传文件，返回 RGB 或 RGBA 的 PIL 图像。"""

    label = filename or "输入文件"
    if not isinstance(data, (bytes, bytearray)) or len(data) == 0:
        raise InvalidInputError(f"{label}：文件为空")
    if len(data) > MAX_FILE_BYTES:
        raise InvalidInputError(f"{label}：文件超过 20MB 限制")

    head = data[:16]
    ok = head.startswith(_MAGIC_PREFIXES)
    if head[:4] == b"RIFF":  # WebP：RIFF....WEBP
        ok = head[8:12] == b"WEBP"
    if not ok:
        raise InvalidInputError(f"{label}：不支持的文件类型（仅支持 PNG/JPEG/WebP/BMP）")

    try:
        probe = Image.open(io.BytesIO(data))
        probe.verify()
        im: Image.Image = Image.open(io.BytesIO(data))
        im.load()
    except Exception as exc:  # noqa: BLE001 - 统一为用户可读错误
        raise InvalidInputError(f"{label}：图像无法解码（{exc}）") from exc

    # IDP-05：手机竖拍常把方向写进 EXIF，先按 EXIF 摆正再判断尺寸，避免横竖颠倒。
    im = ImageOps.exif_transpose(im)

    if im.width < MIN_SIDE or im.height < MIN_SIDE:
        raise InvalidInputError(f"{label}：图像短边小于 {MIN_SIDE}px，无法制作证件照")
    if im.width > MAX_SIDE or im.height > MAX_SIDE:
        raise InvalidInputError(f"{label}：图像边长超过 {MAX_SIDE}px")

    has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
    return im.convert("RGBA" if has_alpha else "RGB")


def compute_crop_rect(
    img_w: int,
    img_h: int,
    face_box,
    target_wh: tuple[int, int],
    top_pad_ratio: float = 0.35,
    face_height_fraction: float = 0.62,
    center_x: float | None = None,
) -> tuple[float, float, float, float]:
    """按人脸框推导裁剪矩形（左, 上, 宽, 高），允许越界（由 crop_with_padding 兜底）。

    规则（v1 简化几何，参数可在 API 调整）：
    - 裁剪高度 = 脸高 / face_height_fraction（默认脸高约占照片高 62%）；
    - 裁剪宽度按目标尺寸宽高比换算；
    - 水平中心默认对齐人脸中心，垂直方向头顶预留 top_pad_ratio × 脸高。
    """

    del img_w, img_h  # v1 不做整图边界收敛，交由 crop_with_padding 处理
    x1, y1, x2, y2 = (float(v) for v in face_box)
    fh = max(1.0, y2 - y1)
    tw, th = target_wh
    if tw <= 0 or th <= 0:
        raise InvalidInputError("目标尺寸必须为正")
    if not (0.0 < face_height_fraction <= 1.5):
        raise InvalidInputError("face_height_fraction 需在 (0, 1.5] 之间")

    crop_h = max(1.0, fh / face_height_fraction)
    crop_w = max(1.0, crop_h * tw / th)
    cx = (x1 + x2) / 2.0 if center_x is None else float(center_x)
    top = y1 - top_pad_ratio * fh
    left = cx - crop_w / 2.0
    return (left, top, crop_w, crop_h)


def assess_crop_rect(
    rect, img_w: int, img_h: int, tolerance: float = 1.0
) -> list[str]:
    """检查自动裁剪框的有限性、正尺寸与四边边界，返回问题列表。"""

    issues: list[str] = []
    if not isinstance(rect, (list, tuple)) or len(rect) != 4:
        return ["裁剪框必须包含四个数值"]
    try:
        x, y, w, h = (float(v) for v in rect)
    except (TypeError, ValueError, OverflowError):
        return ["裁剪框包含无效数值"]
    if not all(math.isfinite(v) for v in (x, y, w, h)):
        issues.append("裁剪框包含非有限数值")
        return issues
    if w <= 0 or h <= 0:
        issues.append("裁剪框宽高必须为正")
    if not math.isfinite(tolerance) or tolerance < 0:
        tolerance = 1.0
    if x < -tolerance:
        issues.append("裁剪框左边越界")
    if y < -tolerance:
        issues.append("裁剪框上边越界（头顶余量不足）")
    if x + w > img_w + tolerance:
        issues.append("裁剪框右边越界")
    if y + h > img_h + tolerance:
        issues.append("裁剪框下边越界")
    return issues


def assess_face_quality(box, landmarks, img_w: int, img_h: int) -> list[str]:
    """判断检测框是否适合自动构图；返回空列表表示可自动裁剪。

    只看几何与关键点是否可用，不做“美化”或置信度猜测：任何可疑情况都要求用户手动裁剪，
    避免用不可靠的检测框静默产出错误证件照。
    """

    try:
        x1, y1, x2, y2 = (float(v) for v in box)
    except (TypeError, ValueError, OverflowError):
        return ["人脸框尺寸无效"]
    if not all(math.isfinite(v) for v in (x1, y1, x2, y2)):
        return ["人脸框尺寸无效"]
    fw, fh = x2 - x1, y2 - y1
    if fw <= 0 or fh <= 0:
        return ["人脸框尺寸无效"]
    issues: list[str] = []
    ratio = fw / fh
    if ratio < 0.55:
        issues.append("人脸框过窄，疑似大角度侧脸")
    elif ratio > 1.6:
        issues.append("人脸框过宽，疑似侧脸或遮挡")
    if fh < 0.06 * max(1, img_h):
        issues.append("人脸在画面中过小，自动构图不可靠")
    if x1 <= 1 or y1 <= 1 or x2 >= img_w - 1 or y2 >= img_h - 1:
        issues.append("人脸框贴边，面部可能被裁切")
    if landmarks is None or len(landmarks) < 5:
        issues.append("未取得五官关键点，疑似遮挡或侧脸")
    else:
        try:
            points = np.asarray(landmarks, dtype=float).reshape(-1, 2)
        except (TypeError, ValueError, OverflowError):
            issues.append("五官关键点坐标无效")
        else:
            if points.shape[0] < 5:
                issues.append("未取得五官关键点，疑似遮挡或侧脸")
            elif not np.isfinite(points).all():
                issues.append("五官关键点含非有限坐标")
            else:
                eyes = points[:2]
                angle = math.degrees(math.atan2(float(eyes[1, 1] - eyes[0, 1]),
                                                float(eyes[1, 0] - eyes[0, 0])))
                if abs(angle) > 15.0:
                    issues.append("人脸倾斜角度过大")
    return issues


def make_thumbnail(data: bytes, max_side: int = THUMB_MAX_SIDE, quality: int = 80) -> bytes:
    """把结果字节流转成内联预览用的小 JPEG（RGBA 先压到白底）。"""

    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception as exc:  # noqa: BLE001
        raise InvalidInputError(f"结果缩略图生成失败：{exc}") from exc
    rgba = im.convert("RGBA")
    canvas = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    rgb = Image.alpha_composite(canvas, rgba).convert("RGB")
    rgb.thumbnail((int(max_side), int(max_side)), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    rgb.save(buf, format="JPEG", quality=int(quality))
    return buf.getvalue()


def crop_with_padding(
    img: Image.Image,
    rect,
    fill=(255, 255, 255),
) -> tuple[Image.Image, dict]:
    """按矩形裁剪；越界部分用 fill 补齐，并返回各方向补边像素数。"""

    x, y, w, h = (int(round(float(v))) for v in rect)
    w, h = max(1, w), max(1, h)
    W, H = img.size
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(W, x + w), min(H, y + h)
    mode = "RGBA" if img.mode == "RGBA" else "RGB"
    fill_px = tuple(fill) + ((255,) if mode == "RGBA" else ())
    canvas = Image.new(mode, (w, h), fill_px)  # type: ignore[arg-type]
    if x1 > x0 and y1 > y0:
        canvas.paste(img.crop((x0, y0, x1, y1)), (x0 - x, y0 - y))
    meta = {
        "pad_left": x0 - x,
        "pad_top": y0 - y,
        "pad_right": x + w - x1,
        "pad_bottom": y + h - y1,
        "source_box": (x0, y0, x1, y1),
    }
    return canvas, meta


def apply_crop_transform(
    img: Image.Image,
    rotate: int = 0,
    zoom: float = 1.0,
) -> Image.Image:
    """IDP-05：对裁剪结果做 90° 旋转与中心缩放；非法参数抛 InvalidInputError。"""

    try:
        angle = int(rotate or 0)
        factor = float(zoom or 1.0)
    except (TypeError, ValueError) as exc:
        raise InvalidInputError("旋转角度与缩放倍数必须是数字") from exc
    if angle % 90 != 0 or not 0 <= angle < 360:
        raise InvalidInputError("旋转角度仅支持 0/90/180/270")
    if not (1.0 <= factor <= 4.0):
        raise InvalidInputError("缩放倍数需在 1.0-4.0 之间")

    out = img
    if angle:
        # PIL 正角度为逆时针；用户界面按顺时针按钮递增，这里取负。
        out = out.rotate(-angle, expand=True, resample=Image.Resampling.BICUBIC)
    if factor > 1.0:
        cw = max(1, int(round(out.width / factor)))
        ch = max(1, int(round(out.height / factor)))
        left = (out.width - cw) // 2
        top = (out.height - ch) // 2
        out = out.crop((left, top, left + cw, top + ch))
        out = out.resize((img.width, img.height), Image.Resampling.LANCZOS)
    return out


def fit_to_aspect(
    img: Image.Image,
    target_wh: tuple[int, int],
    fill=(255, 255, 255),
) -> Image.Image:
    """等比缩放并居中贴到目标画布（不足处补 fill），不拉伸变形。"""

    tw, th = target_wh
    scale = min(tw / img.width, th / img.height)
    nw, nh = max(1, int(round(img.width * scale))), max(1, int(round(img.height * scale)))
    resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
    mode = "RGBA" if img.mode == "RGBA" else "RGB"
    fill_px = tuple(fill) + ((255,) if mode == "RGBA" else ())
    canvas = Image.new(mode, (tw, th), fill_px)  # type: ignore[arg-type]
    canvas.paste(resized, ((tw - nw) // 2, (th - nh) // 2))
    return canvas


def composite_on_color(
    rgb: Image.Image,
    alpha: np.ndarray,
    color_hex: str,
    feather_radius: float = 0.0,
) -> Image.Image:
    """用 alpha 掩码把 RGB 图像合成到纯色背景；feather_radius>0 时对边缘做高斯柔化。"""

    color_hex = normalize_hex(color_hex)
    arr = np.asarray(rgb.convert("RGB"), dtype=np.float32)
    a = np.asarray(alpha, dtype=np.float32)
    if a.ndim == 3:
        a = a[..., 0]
    if a.shape != arr.shape[:2]:
        raise InvalidInputError(f"掩码尺寸 {a.shape} 与图像尺寸 {arr.shape[:2]} 不一致")
    a = np.clip(a, 0.0, 1.0)
    if feather_radius and feather_radius > 0:
        soft = Image.fromarray((a * 255).astype(np.uint8)).filter(
            ImageFilter.GaussianBlur(radius=float(feather_radius))
        )
        a = np.asarray(soft, dtype=np.float32) / 255.0
    bg = np.array(hex_to_rgb(color_hex), dtype=np.float32)
    out = arr * a[..., None] + bg * (1.0 - a[..., None])
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))


def export_image(img: Image.Image, fmt: str, dpi: int, quality: int = 95) -> bytes:
    """导出为 PNG/JPEG 字节流，并写入 DPI 元数据（PNG pHYs / JPEG JFIF 密度）。"""

    fmt = str(fmt).lower()
    if fmt not in ("png", "jpg", "jpeg"):
        raise InvalidInputError("导出格式仅支持 png 或 jpeg")
    if not (72 <= int(dpi) <= 1200):
        raise InvalidInputError("DPI 需在 72-1200 之间")
    buf = io.BytesIO()
    if fmt == "png":
        img.convert("RGBA" if img.mode == "RGBA" else "RGB").save(
            buf, format="PNG", dpi=(int(dpi), int(dpi))
        )
    else:
        img.convert("RGB").save(
            buf, format="JPEG", dpi=(int(dpi), int(dpi)), quality=int(quality)
        )
    return buf.getvalue()
