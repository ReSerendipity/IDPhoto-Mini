"""裁剪边界、背景合成、边缘柔化与带 DPI 导出。"""

from __future__ import annotations

import io

import numpy as np
import pytest
from PIL import Image

from idphoto.errors import InvalidInputError
from idphoto.imaging import (
    composite_on_color,
    compute_crop_rect,
    crop_with_padding,
    decode_image,
    export_image,
    fit_to_aspect,
)
from idphoto.pipeline import parse_manual_rect
from tests.conftest import make_synthetic_portrait


# ---------------------------------------------------------------- 输入校验
def test_decode_rejects_non_image():
    with pytest.raises(InvalidInputError):
        decode_image(b"this is not an image at all" * 10, "fake.png")


def test_decode_rejects_empty():
    with pytest.raises(InvalidInputError):
        decode_image(b"", "empty.png")


def test_decode_ok_keeps_size(synthetic_png_bytes):
    img = decode_image(synthetic_png_bytes, "synthetic.png")
    assert img.size == (600, 800)
    assert img.mode in ("RGB", "RGBA")


def test_decode_rejects_tiny_image():
    tiny = Image.new("RGB", (16, 16))
    buf = io.BytesIO()
    tiny.save(buf, format="PNG")
    with pytest.raises(InvalidInputError):
        decode_image(buf.getvalue(), "tiny.png")


# ---------------------------------------------------------------- 裁剪几何
def test_compute_crop_rect_geometry():
    rect = compute_crop_rect(600, 800, [200, 150, 300, 250], (295, 413))
    left, top, w, h = rect
    face_h = 250 - 150
    expected_h = face_h / 0.62
    assert h == pytest.approx(expected_h)
    assert w == pytest.approx(expected_h * 295 / 413)
    assert top == pytest.approx(150 - 0.35 * face_h)
    assert left + w / 2 == pytest.approx(250)  # 水平居中于人脸中心


def test_crop_with_padding_clamps_and_fills():
    img = Image.new("RGB", (100, 100), (0, 0, 0))
    crop, meta = crop_with_padding(img, (-20, -10, 60, 80), fill=(255, 255, 255))
    assert crop.size == (60, 80)
    assert meta["pad_left"] == 20 and meta["pad_top"] == 10
    assert crop.getpixel((0, 0)) == (255, 255, 255)  # 补边为填充色
    assert crop.getpixel((30, 20)) == (0, 0, 0)      # 原图区域保持


def test_parse_manual_rect_clamped_to_image():
    x, y, w, h = parse_manual_rect([-50, -50, 1000, 1000], 300, 200)
    assert (x, y) == (0, 0)
    assert (w, h) == (300, 200)


def test_fit_to_aspect_pads_without_stretch():
    img = Image.new("RGB", (100, 50), (9, 9, 9))
    out = fit_to_aspect(img, (200, 200), fill=(255, 255, 255))
    assert out.size == (200, 200)
    assert out.getpixel((100, 5)) == (255, 255, 255)   # 上下补边（100×50→满宽 200×100）
    assert out.getpixel((100, 100)) == (9, 9, 9)      # 中部为原图等比缩放


# ---------------------------------------------------------------- 背景合成
def test_composite_exact_fill(solid_rgba):
    fg, alpha = solid_rgba
    out = composite_on_color(fg.convert("RGB"), alpha, "#ff0000", feather_radius=0)
    arr = np.asarray(out)
    assert tuple(arr[0, 0]) == (10, 20, 30)    # 不透明处保持前景
    assert tuple(arr[1, 1]) == (40, 50, 60)
    assert tuple(arr[0, 1]) == (255, 0, 0)     # 全透明处精确底色
    assert tuple(arr[1, 0]) == (255, 0, 0)


def test_feather_softens_edge(solid_rgba):
    fg, alpha = solid_rgba
    hard = np.asarray(composite_on_color(fg.convert("RGB"), alpha, "#ff0000", 0))
    soft = np.asarray(composite_on_color(fg.convert("RGB"), alpha, "#ff0000", 1.5))
    assert not np.array_equal(hard, soft)      # 柔化确实改变边缘像素
    assert tuple(soft[0, 1]) != (255, 0, 0)    # 边缘不再硬切到底色


def test_composite_rejects_mask_size_mismatch(synthetic_portrait):
    with pytest.raises(InvalidInputError):
        composite_on_color(synthetic_portrait, np.zeros((4, 4), dtype=np.float32), "#ffffff")


# ---------------------------------------------------------------- 导出与 DPI
def test_export_png_dpi_and_size(synthetic_portrait):
    data = export_image(synthetic_portrait, "png", 300)
    im = Image.open(io.BytesIO(data))
    assert im.format == "PNG"
    assert im.size == (600, 800)
    dpi = im.info.get("dpi")
    assert dpi is not None and abs(dpi[0] - 300) < 0.1 and abs(dpi[1] - 300) < 0.1


def test_export_jpeg_dpi_rgb(synthetic_portrait):
    data = export_image(synthetic_portrait, "jpeg", 300)
    im = Image.open(io.BytesIO(data))
    assert im.format == "JPEG"
    assert im.mode == "RGB"
    assert im.info.get("dpi") == (300, 300)


def test_export_rejects_bad_format(synthetic_portrait):
    with pytest.raises(InvalidInputError):
        export_image(synthetic_portrait, "gif", 300)


def test_export_rejects_bad_dpi(synthetic_portrait):
    with pytest.raises(InvalidInputError):
        export_image(synthetic_portrait, "png", 10)


def test_make_synthetic_portrait_shape():
    img = make_synthetic_portrait()
    assert img.size == (600, 800)


@pytest.mark.parametrize(
    ("orientation", "expected"),
    [
        (1, (100, 200)),
        (2, (100, 200)),
        (3, (100, 200)),
        (4, (100, 200)),
        (5, (200, 100)),
        (6, (200, 100)),
        (7, (200, 100)),
        (8, (200, 100)),
    ],
)
def test_decode_applies_exif_orientation(orientation, expected):
    image = Image.new("RGB", (100, 200), (120, 130, 140))
    exif = Image.Exif()
    exif[0x0112] = orientation
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", exif=exif)
    decoded = decode_image(buffer.getvalue(), f"exif-{orientation}.jpg")
    assert decoded.size == expected
