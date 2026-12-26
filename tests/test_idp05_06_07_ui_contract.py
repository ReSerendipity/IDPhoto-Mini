"""IDP-05/06/07：手动视角变换、打印模板与 ZIP 命名契约。"""

from __future__ import annotations

from PIL import Image

from idphoto.imaging import apply_crop_transform
from idphoto.print_layout import PRINT_TEMPLATES, templates_payload
from idphoto.service import batch_zip_filename, validate_render_params


def test_rotate_and_zoom_keep_target_size():
    img = Image.new("RGB", (300, 400), "white")
    rotated = apply_crop_transform(img, rotate=90, zoom=1.0)
    assert rotated.size == (400, 300)
    zoomed = apply_crop_transform(rotated, rotate=0, zoom=2.0)
    assert zoomed.size == (400, 300)


def test_manual_params_accept_rotate_zoom_and_reject_bad_values():
    params = validate_render_params(
        "preset:一寸", 300, "#ffffff", "png", "manual", "[0,0,100,140]", 0.0,
        rotate=90, zoom=1.5,
    )
    assert params["rotate"] == 90 and params["zoom"] == 1.5
    for bad in ({"rotate": 45}, {"zoom": 0.5}, {"zoom": 5}):
        try:
            validate_render_params(
                "preset:一寸", 300, "#ffffff", "png", "manual", "[0,0,100,140]", 0.0, **bad
            )
        except Exception as exc:  # InvalidInputError
            assert "旋转" in str(exc) or "缩放" in str(exc)
        else:
            raise AssertionError(f"expected rejection for {bad}")


def test_print_templates_and_zip_name_are_configurable(monkeypatch):
    assert set(PRINT_TEMPLATES) == {"photo-6", "photo-5", "a4"}
    assert {t["id"] for t in templates_payload()["templates"]} == set(PRINT_TEMPLATES)
    monkeypatch.setenv("IDPHOTO_BATCH_ZIP_NAME", "证件照_{date}_{count}.zip")
    assert batch_zip_filename(3, "job1").startswith("证件照_")
    assert batch_zip_filename(3, "job1").endswith("_3.zip")
