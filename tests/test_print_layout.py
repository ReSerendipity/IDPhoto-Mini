"""IDP-06：打印模板目录、网格计算、ICC 读取与真实拼版输出。"""

from __future__ import annotations

import io
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageCms

from idphoto.print_layout import (
    PRINT_TEMPLATES,
    compose_sheet,
    get_template,
    load_icc_profile,
    plan_sheet,
    save_sheet,
    templates_payload,
)
from idphoto.server import app

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def png_bytes(width: int = 295, height: int = 413, color=(200, 180, 160)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture()
def client(fake_model):
    with TestClient(app, base_url="http://127.0.0.1") as test_client:
        yield test_client


def test_three_templates_are_switchable():
    payload = templates_payload()
    ids = [t["id"] for t in payload["templates"]]
    assert ids == ["photo-6", "photo-5", "a4"]
    assert payload["icc"]["env"] == "IDPHOTO_ICC_PROFILE"


def test_plan_sheet_fits_and_centers():
    plan = plan_sheet(get_template("photo-6"), 295, 413, 2)
    assert plan["width_px"] == 1200 and plan["height_px"] == 1800
    assert plan["capacity"] >= 2
    assert len(plan["positions"]) == 2
    assert plan["positions"][0]["x"] < plan["positions"][1]["x"]


def test_plan_sheet_rejects_oversize_or_too_many():
    with pytest.raises(ValueError, match="超过模板"):
        plan_sheet(get_template("photo-5"), 5000, 5000, 1)
    with pytest.raises(ValueError, match="最多容纳"):
        plan_sheet(get_template("photo-5"), 295, 413, 999)


def test_compose_and_save_real_sheet(tmp_path):
    a = tmp_path / "a.png"
    b = tmp_path / "b.png"
    a.write_bytes(png_bytes())
    b.write_bytes(png_bytes(color=(120, 160, 200)))
    out = tmp_path / "sheet.png"
    save_sheet([a, b], get_template("photo-6"), out)
    assert out.read_bytes().startswith(PNG_MAGIC)
    with Image.open(out) as image:
        assert image.size == (1200, 1800)
        assert image.info.get("dpi") == pytest.approx((300, 300), rel=1e-3)


def test_icc_profile_load_and_apply(tmp_path):
    profile_path = tmp_path / "srgb.icc"
    profile = ImageCms.createProfile("sRGB")
    profile_path.write_bytes(ImageCms.ImageCmsProfile(profile).tobytes())
    loaded = load_icc_profile(str(profile_path))
    assert loaded

    a = tmp_path / "a.png"
    a.write_bytes(png_bytes())
    image, applied = compose_sheet([a], get_template("photo-5"), icc_profile=loaded)
    try:
        assert image.size == (1050, 1500)
        assert applied == loaded
    finally:
        image.close()


def test_missing_icc_falls_back_without_error():
    assert load_icc_profile("Z:/definitely/missing.icc") is None


def test_print_templates_endpoint_and_invalid_template(client):
    resp = client.get("/api/print/templates")
    assert resp.status_code == 200
    assert [t["id"] for t in resp.json()["templates"]] == ["photo-6", "photo-5", "a4"]
    bad = client.post("/api/print/sheet", json={"job_id": "nope", "template": "bad"})
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "INVALID_TEMPLATE"


def test_print_sheet_endpoint_composes_completed_job(fake_model, client):
    files = [("files", ("a.png", png_bytes(600, 800), "image/png")),
             ("files", ("b.png", png_bytes(600, 800), "image/png"))]
    data = {
        "size_spec": "preset:一寸",
        "dpi": "300",
        "bg_color": "#ffffff",
        "format": "png",
        "mode": "auto",
        "feather": "0",
    }
    created = client.post("/api/render", files=files, data=data)
    assert created.status_code == 200, created.text
    job_id = created.json()["job_id"]
    deadline = time.time() + 10
    while time.time() < deadline:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job.get("status") not in ("pending", "running"):
            break
        time.sleep(0.05)
    assert job["status"] == "done"

    resp = client.post(
        "/api/print/sheet", json={"job_id": job_id, "template": "photo-6"}
    )
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "image/png"
    with Image.open(io.BytesIO(resp.content)) as image:
        assert image.size == (1200, 1800)
