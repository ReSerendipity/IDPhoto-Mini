"""导出格式/尺寸/DPI/底色/柔化组合矩阵，保持 295×413 @300DPI 契约。"""

from __future__ import annotations

import io

import numpy as np
import pytest
from PIL import Image

from idphoto.errors import InvalidInputError
from idphoto.pipeline import render_single
from idphoto.sizes import hex_to_rgb, parse_size_spec

from tests.conftest import make_synthetic_portrait


def source_png() -> bytes:
    buf = io.BytesIO()
    make_synthetic_portrait(600, 800).save(buf, format="PNG")
    return buf.getvalue()


def render(params: dict) -> dict:
    return render_single(source_png(), "input.png", params)


def case_params(fmt: str, size_spec: str, dpi: int, bg: str, feather: float) -> dict:
    return {
        "size_spec": size_spec,
        "dpi": dpi,
        "bg_color": bg,
        "format": fmt,
        "mode": "auto",
        "feather": feather,
    }


MATRIX = [
    # fmt, size_spec, dpi, bg, feather, expected px
    ("png", "preset:一寸", 300, "#ffffff", 0.0, (295, 413)),
    ("jpeg", "preset:一寸", 300, "#ffffff", 0.0, (295, 413)),
    ("jpg", "preset:一寸", 300, "#628bce", 1.0, (295, 413)),
    ("png", "px:300x400", 600, "#628bce", 1.5, (300, 400)),
    ("jpeg", "px:300x400", 600, "#d74532", 2.0, (300, 400)),
    ("png", "mm:25x35", 300, "#000000", 0.0, (295, 413)),
    ("jpeg", "mm:25x35", 600, "#4b6190", 0.5, (591, 827)),
    ("png", "px:120x160", 72, "#f2f0f0", 0.0, (120, 160)),
]


@pytest.mark.parametrize("fmt,size_spec,dpi,bg,feather,expected", MATRIX)
def test_render_matrix(fake_model, fmt, size_spec, dpi, bg, feather, expected):
    out = render(case_params(fmt, size_spec, dpi, bg, feather))
    assert (out["width"], out["height"]) == expected
    assert (out["width"], out["height"]) == (
        parse_size_spec(size_spec, dpi).width_px,
        parse_size_spec(size_spec, dpi).height_px,
    )
    assert out["dpi"] == dpi
    assert out["format"] == ("png" if fmt == "png" else "jpeg")
    assert out["padded"] is False

    with Image.open(io.BytesIO(out["bytes"])) as im:
        assert im.size == expected
        assert im.format == ("PNG" if fmt == "png" else "JPEG")
        dpi_meta = im.info.get("dpi")
        assert dpi_meta is not None
        assert abs(float(dpi_meta[0]) - dpi) <= 0.6
        assert abs(float(dpi_meta[1]) - dpi) <= 0.6
        if fmt == "png":
            assert im.mode in ("RGB", "RGBA")
        else:
            assert im.mode == "RGB"  # JPEG 不允许 alpha

        rgb = hex_to_rgb(bg)
        corner = im.convert("RGB").getpixel((0, 0))
        tol = 2 if fmt == "png" else 12  # JPEG 有量化/色度抽样误差
        assert all(abs(corner[i] - rgb[i]) <= tol for i in range(3)), (corner, rgb)


def test_preset_contract_295x413_300dpi(fake_model):
    """既有契约：一寸预设固定 295×413px / 300DPI。"""

    out = render(case_params("png", "preset:一寸", 300, "#ffffff", 0.0))
    assert (out["width"], out["height"], out["dpi"]) == (295, 413, 300)
    assert out["source"] == "官方预设·一寸"
    with Image.open(io.BytesIO(out["bytes"])) as im:
        assert im.format == "PNG" and im.size == (295, 413)
        dpi_meta = im.info["dpi"]  # PNG pHYs 按像素/米存储，回读有浮点误差
        assert abs(dpi_meta[0] - 300) < 0.1 and abs(dpi_meta[1] - 300) < 0.1


def test_feather_changes_edge_pixels_only(fake_model):
    hard = render(case_params("png", "preset:一寸", 300, "#ff0000", 0.0))
    soft = render(case_params("png", "preset:一寸", 300, "#ff0000", 3.0))
    a_hard = np.asarray(Image.open(io.BytesIO(hard["bytes"])).convert("RGB"))
    a_soft = np.asarray(Image.open(io.BytesIO(soft["bytes"])).convert("RGB"))
    assert not np.array_equal(a_hard, a_soft)
    # 四角远离人脸边缘，柔化后仍是纯底色
    assert tuple(a_soft[0, 0]) == (255, 0, 0)
    assert tuple(a_soft[-1, -1]) == (255, 0, 0)


@pytest.mark.parametrize("bad", [{"feather": -1}, {"feather": 25}, {"format": "gif"}])
def test_render_single_rejects_bad_params(fake_model, bad):
    params = case_params("png", "preset:一寸", 300, "#ffffff", 0.0)
    params.update(bad)
    with pytest.raises(InvalidInputError):
        render(params)


def test_mm_and_px_are_equivalent_at_300dpi():
    mm = parse_size_spec("mm:25x35", 300)
    px = parse_size_spec("px:295x413", 300)
    assert (mm.width_px, mm.height_px) == (px.width_px, px.height_px)
    assert (mm.width_mm, mm.height_mm) == (25.0, 35.0)
