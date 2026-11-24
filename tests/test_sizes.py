"""尺寸预设、DPI 计算与背景色校验。"""

from __future__ import annotations

import pytest

from idphoto.errors import InvalidInputError
from idphoto.sizes import (
    BACKGROUND_COLORS,
    mm_to_px,
    normalize_hex,
    parse_size_spec,
    px_to_mm,
)


def test_official_preset_at_300dpi():
    spec = parse_size_spec("preset:一寸", dpi=300)
    assert (spec.width_px, spec.height_px) == (295, 413)
    assert spec.dpi == 300
    assert spec.source.startswith("官方预设")


def test_er_cun_preset():
    spec = parse_size_spec("preset:二寸")
    assert (spec.width_px, spec.height_px) == (413, 626)


def test_mm_input_matches_official_preset():
    # 25×35mm @300DPI 应等于「一寸」官方像素值
    spec = parse_size_spec("mm:25x35", dpi=300)
    assert (spec.width_px, spec.height_px) == (295, 413)


def test_mm_dpi_scaling():
    spec = parse_size_spec("mm:25x35", dpi=150)
    assert (spec.width_px, spec.height_px) == (mm_to_px(25, 150), mm_to_px(35, 150))
    assert spec.width_px == 148 and spec.height_px == 207


def test_px_to_mm_roundtrip():
    # pHYs/JFIF 与 mm 换算是浮点，允许 0.05mm 级误差
    assert abs(px_to_mm(295, 300) - 25.0) < 0.05
    assert abs(px_to_mm(413, 300) - 35.0) < 0.05


@pytest.mark.parametrize("bad", ["px:5x5", "px:9000x9000", "mm:1x35", "mm:25x500"])
def test_out_of_range_rejected(bad):
    with pytest.raises(InvalidInputError):
        parse_size_spec(bad, dpi=300)


@pytest.mark.parametrize("bad_dpi", [0, 50, 2000, "abc"])
def test_bad_dpi_rejected(bad_dpi):
    with pytest.raises(InvalidInputError):
        parse_size_spec("preset:一寸", dpi=bad_dpi)


def test_unknown_preset_rejected():
    with pytest.raises(InvalidInputError):
        parse_size_spec("preset:九寸")


def test_malformed_spec_rejected():
    with pytest.raises(InvalidInputError):
        parse_size_spec("一寸")  # 缺少 preset: 前缀


def test_background_palette_has_required_colors():
    names = {b["name"] for b in BACKGROUND_COLORS}
    assert {"白色", "蓝色", "红色"} <= names
    for b in BACKGROUND_COLORS:
        assert normalize_hex(b["hex"]).startswith("#")


def test_normalize_hex():
    assert normalize_hex("#FFF") == "#ffffff"
    assert normalize_hex("d74532") == "#d74532"
    with pytest.raises(InvalidInputError):
        normalize_hex("#12")
    with pytest.raises(InvalidInputError):
        normalize_hex("#gggggg")
