"""API 冒烟：未就绪状态、无效输入、预设查询（不需要模型权重）。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from idphoto.models import ModelManager
from idphoto.server import app

client = TestClient(app, base_url="http://127.0.0.1")


def _model_ready() -> bool:
    return ModelManager().ready


def test_status_shape():
    r = client.get("/api/status")
    assert r.status_code == 200
    body = r.json()
    assert body["version"]
    assert isinstance(body["ready"], bool)
    if not body["ready"]:
        assert "modnet_photographic_portrait_matting.onnx" in body["missing_weights"]
        assert any(m["weights_license"] == "Apache-2.0" for m in body["models"])


def test_index_page_loads():
    r = client.get("/")
    assert r.status_code == 200
    assert "IDPhoto" in r.text


def test_presets_exposed():
    r = client.get("/api/presets")
    assert r.status_code == 200
    body = r.json()
    names = {s["name"] for s in body["sizes_px"]}
    assert {"一寸", "二寸"} <= names
    bg_names = {b["name"] for b in body["backgrounds"]}
    assert {"白色", "蓝色", "红色"} <= bg_names


def test_render_blocked_when_model_missing(synthetic_png_bytes):
    if _model_ready():
        pytest.skip("本机已放置权重，NOT_READY 路径不适用")
    files = {"files": ("t.png", synthetic_png_bytes, "image/png")}
    r = client.post(
        "/api/render",
        files=files,
        data={"size_spec": "preset:一寸", "dpi": "300", "mode": "auto"},
    )
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "NOT_READY"


def test_render_rejects_empty_file_list():
    if _model_ready():
        pytest.skip("本机已放置权重")
    r = client.post("/api/render", files=[("files", ("a.txt", b"x", "text/plain"))],
                    data={"mode": "auto"})
    assert r.status_code in (400, 503)


def test_detect_invalid_input():
    files = {"file": ("t.txt", b"not an image", "text/plain")}
    r = client.post("/api/detect", files=files)
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "INVALID_INPUT"


def test_detect_not_ready_when_weights_missing(synthetic_png_bytes):
    if _model_ready():
        pytest.skip("本机已放置权重")
    files = {"file": ("t.png", synthetic_png_bytes, "image/png")}
    r = client.post("/api/detect", files=files)
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "NOT_READY"


def test_job_404():
    r = client.get("/api/jobs/nonexistent")
    assert r.status_code == 404
