"""JSON 模板迁移、严格校验与既有预设契约。"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from idphoto.errors import InvalidInputError
from idphoto.paths import TEMPLATES_PATH
from idphoto.server import app
from idphoto.service import presets_payload
from idphoto.sizes import (
    BACKGROUND_COLORS,
    MM_PRESETS,
    OFFICIAL_PRESETS_PX,
    TEMPLATES,
    TemplateSet,
    load_templates,
)

EXPECTED_PX = {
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
EXPECTED_MM = {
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
EXPECTED_BACKGROUNDS = [
    {"name": "白色", "hex": "#ffffff"},
    {"name": "蓝色", "hex": "#628bce"},
    {"name": "红色", "hex": "#d74532"},
    {"name": "黑色", "hex": "#000000"},
    {"name": "深蓝色", "hex": "#4b6190"},
    {"name": "浅灰色", "hex": "#f2f0f0"},
]


@pytest.fixture()
def valid_config() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "reference_dpi": 300,
        "sizes": [
            {
                "name": "测试尺寸",
                "width_px": 295,
                "height_px": 413,
                "width_mm": 25.0,
                "height_mm": 35.0,
            }
        ],
        "backgrounds": [{"name": "测试白色", "hex": "#ffffff"}],
    }


def _write_config(path: Path, config: Any) -> None:
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")


def _assert_invalid(path: Path, reason: str) -> None:
    with pytest.raises(InvalidInputError) as exc_info:
        load_templates(path)
    message = str(exc_info.value)
    assert str(path) in message
    assert reason in message


def test_default_config_preserves_all_presets_and_order():
    raw = json.loads(TEMPLATES_PATH.read_text(encoding="utf-8"))
    templates = load_templates()
    assert isinstance(templates, TemplateSet)
    sizes_px, sizes_mm, backgrounds = templates.sizes_px, templates.sizes_mm, templates.backgrounds

    assert raw["schema_version"] == 1
    assert raw["reference_dpi"] == 300
    assert len(raw["sizes"]) == len(sizes_px) == len(EXPECTED_PX) == 18
    assert len(raw["backgrounds"]) == len(backgrounds) == 6
    assert list(sizes_px.items()) == list(EXPECTED_PX.items())
    assert list(sizes_mm.items()) == list(EXPECTED_MM.items())
    assert backgrounds == EXPECTED_BACKGROUNDS
    assert [
        (row["name"], row["width_px"], row["height_px"]) for row in raw["sizes"]
    ] == [(name, *pair) for name, pair in EXPECTED_PX.items()]
    assert {
        row["name"]: (row["width_mm"], row["height_mm"])
        for row in raw["sizes"]
        if "width_mm" in row
    } == EXPECTED_MM
    assert raw["backgrounds"] == EXPECTED_BACKGROUNDS

    assert sizes_px == OFFICIAL_PRESETS_PX
    assert sizes_mm == MM_PRESETS
    assert backgrounds == BACKGROUND_COLORS


def test_presets_payload_and_api_match_constants():
    expected = {
        "reference_dpi": TEMPLATES.reference_dpi,
        "sizes_px": [
            {
                "name": name,
                "width": pair[0],
                "height": pair[1],
                "physical_width_mm": round(pair[0] / TEMPLATES.reference_dpi * 25.4, 2),
                "physical_height_mm": round(pair[1] / TEMPLATES.reference_dpi * 25.4, 2),
            }
            for name, pair in OFFICIAL_PRESETS_PX.items()
        ],
        "sizes_mm": [
            {"name": name, "width_mm": pair[0], "height_mm": pair[1]}
            for name, pair in MM_PRESETS.items()
        ],
        "backgrounds": BACKGROUND_COLORS,
    }
    assert presets_payload() == expected
    with TestClient(app) as client:
        response = client.get("/api/presets")
    assert response.status_code == 200
    assert response.json() == expected


def test_nominal_and_physical_mm_remain_distinct():
    payload = presets_payload()
    pixels = {row["name"]: row for row in payload["sizes_px"]}
    nominal = {row["name"]: row for row in payload["sizes_mm"]}
    assert pixels["二寸"]["width"] == 413 and pixels["二寸"]["height"] == 626
    assert pixels["二寸"]["physical_width_mm"] == 34.97
    assert pixels["二寸"]["physical_height_mm"] == 53.0
    assert (nominal["二寸"]["width_mm"], nominal["二寸"]["height_mm"]) == (35.0, 49.0)
    assert pixels["日本签证"]["width"] == 295 and pixels["日本签证"]["height"] == 413
    assert pixels["日本签证"]["physical_width_mm"] == 24.98
    assert pixels["日本签证"]["physical_height_mm"] == 34.97
    assert (nominal["日本签证"]["width_mm"], nominal["日本签证"]["height_mm"]) == (35.0, 45.0)


def test_sample_loads_but_is_not_the_default():
    sample_path = TEMPLATES_PATH.with_name("templates.sample.json")
    raw = json.loads(sample_path.read_text(encoding="utf-8"))
    sample = load_templates(sample_path)
    default = load_templates()

    assert raw["schema_version"] == 1
    assert raw["reference_dpi"] == 300
    assert len(raw["sizes"]) == len(sample.sizes_px) >= 3
    assert len(raw["backgrounds"]) == len(sample.backgrounds) >= 3
    assert all("样例" in name for name in sample.sizes_px)
    assert all("样例" in row["name"] for row in sample.backgrounds)
    assert sample != default
    assert ("一寸", (295, 413)) in default.sizes_px.items()
    assert "一寸" not in sample.sizes_px


@pytest.mark.parametrize("root", [[], None, "templates", 1])
def test_root_must_be_an_object(tmp_path, valid_config, root):
    path = tmp_path / "templates.json"
    _write_config(path, root)
    _assert_invalid(path, "根节点必须是 JSON 对象")


@pytest.mark.parametrize("version", [True, 2, "1", None])
def test_schema_version_is_strict(tmp_path, valid_config, version):
    valid_config["schema_version"] = version
    path = tmp_path / "templates.json"
    _write_config(path, valid_config)
    _assert_invalid(path, "schema_version")


@pytest.mark.parametrize("dpi", [True, 300.0, "300", None, 71, 1201])
def test_reference_dpi_is_strict(tmp_path, valid_config, dpi):
    valid_config["reference_dpi"] = dpi
    path = tmp_path / "templates.json"
    _write_config(path, valid_config)
    _assert_invalid(path, "reference_dpi")


@pytest.mark.parametrize("field", ["sizes", "backgrounds"])
@pytest.mark.parametrize("value", [None, {}, [], "not-a-list"])
def test_preset_categories_must_be_nonempty_lists(tmp_path, valid_config, field, value):
    valid_config[field] = value
    path = tmp_path / "templates.json"
    _write_config(path, valid_config)
    _assert_invalid(path, f"{field} 必须是非空列表")


@pytest.mark.parametrize("category", ["sizes", "backgrounds"])
def test_category_items_must_be_objects(tmp_path, valid_config, category):
    valid_config[category][0] = None
    path = tmp_path / "templates.json"
    _write_config(path, valid_config)
    _assert_invalid(path, f"{category}[0] 必须是对象")


@pytest.mark.parametrize("category", ["sizes", "backgrounds"])
@pytest.mark.parametrize("name", [None, 1, "", "   "])
def test_names_must_be_nonempty_strings(tmp_path, valid_config, category, name):
    valid_config[category][0]["name"] = name
    path = tmp_path / "templates.json"
    _write_config(path, valid_config)
    _assert_invalid(path, f"{category}[0].name")


@pytest.mark.parametrize("category", ["sizes", "backgrounds"])
def test_duplicate_names_are_rejected_within_category(tmp_path, valid_config, category):
    valid_config[category].append(deepcopy(valid_config[category][0]))
    path = tmp_path / "templates.json"
    _write_config(path, valid_config)
    _assert_invalid(path, f"{category}[1].name 重复")


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("width_px", True, "width_px 必须是整数"),
        ("height_px", 413.0, "height_px 必须是整数"),
        ("width_px", "295", "width_px 必须是整数"),
        ("width_px", 15, "width_px 需在 16-8000"),
        ("height_px", 8001, "height_px 需在 16-8000"),
        ("width_mm", True, "width_mm 必须是有限数值"),
        ("height_mm", "35", "height_mm 必须是有限数值"),
        ("width_mm", float("nan"), "width_mm 必须是有限数值"),
        ("height_mm", float("inf"), "height_mm 必须是有限数值"),
        ("width_mm", 4.9, "width_mm 需在 5-300mm"),
        ("height_mm", 300.1, "height_mm 需在 5-300mm"),
    ],
)
def test_size_values_are_strict(tmp_path, valid_config, field, value, reason):
    valid_config["sizes"][0][field] = value
    path = tmp_path / "templates.json"
    _write_config(path, valid_config)
    _assert_invalid(path, reason)


def test_millimeter_fields_must_be_paired(tmp_path, valid_config):
    del valid_config["sizes"][0]["width_mm"]
    path = tmp_path / "templates.json"
    _write_config(path, valid_config)
    _assert_invalid(path, "width_mm/height_mm 必须成对提供")


@pytest.mark.parametrize("color", [None, 123, "#12", "#gggggg"])
def test_background_hex_is_validated(tmp_path, valid_config, color):
    valid_config["backgrounds"][0]["hex"] = color
    path = tmp_path / "templates.json"
    _write_config(path, valid_config)
    _assert_invalid(path, "backgrounds[0].hex")


def test_missing_file_fails_with_path(tmp_path):
    path = tmp_path / "missing.json"
    _assert_invalid(path, "读取失败")


def test_bad_json_fails_with_path_and_location(tmp_path):
    path = tmp_path / "templates.json"
    path.write_text('{"schema_version": 1,', encoding="utf-8")
    _assert_invalid(path, "JSON 解析失败")
