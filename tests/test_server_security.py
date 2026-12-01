"""服务端本机 Host 与同源 Origin 写请求保护。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from idphoto.server import app


def test_cross_origin_write_is_forbidden():
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.post("/api/detect", headers={"Origin": "https://evil.example"})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"


def test_https_origin_with_http_host_is_forbidden():
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.post("/api/detect", headers={"Origin": "https://127.0.0.1"})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"


def test_legitimate_loopback_origin_passes_guard():
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.post(
            "/api/detect",
            files={"file": ("bad.txt", b"not an image", "text/plain")},
            headers={"Origin": "http://127.0.0.1"},
        )
    # 中间件放行后由业务校验拒绝空上传，而不是安全层 403。
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_INPUT"


def test_cli_without_origin_is_allowed():
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.post(
            "/api/detect", files={"file": ("bad.txt", b"not an image", "text/plain")}
        )
    assert response.status_code == 400


def test_non_loopback_host_is_forbidden_by_default(monkeypatch):
    monkeypatch.delenv("IDPHOTO_ALLOW_NONLOCAL_ORIGIN", raising=False)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.post("/api/detect", headers={"Host": "photos.example"})
    assert response.status_code == 403


def test_nonlocal_host_can_be_enabled_but_origin_still_must_match(monkeypatch):
    monkeypatch.setenv("IDPHOTO_ALLOW_NONLOCAL_ORIGIN", "1")
    with TestClient(app, base_url="http://127.0.0.1") as client:
        uploads = {"file": ("bad.txt", b"not an image", "text/plain")}
        assert client.post("/api/detect", files=uploads,
                           headers={"Host": "photos.example"}).status_code == 400
        same = client.post(
            "/api/detect", files=uploads,
            headers={"Host": "photos.example", "Origin": "http://photos.example"},
        )
        assert same.status_code == 400
        cross = client.post(
            "/api/detect", files=uploads,
            headers={"Host": "photos.example", "Origin": "http://evil.example"},
        )
        assert cross.status_code == 403


@pytest.mark.parametrize("origin", [
    "file:///tmp/photo",
    "null",
    "http://127.0.0.1:9999",
    "http://user@127.0.0.1",
])
def test_invalid_or_mismatched_origin_is_forbidden(origin):
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.post("/api/detect", headers={"Origin": origin})
    assert response.status_code == 403
