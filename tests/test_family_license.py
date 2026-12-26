"""FAM-09：IDPhoto 许可页/状态/接受记录契约。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from idphoto import server
from idphoto.licensing import LicenseStore
from idphoto.server import app


def test_license_page_and_status(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "LICENSE_STORE", LicenseStore(tmp_path / "licenses"))
    with TestClient(app, base_url="http://127.0.0.1") as client:
        page = client.get("/license")
        assert page.status_code == 200
        assert "模型许可矩阵" in page.text

        status = client.get("/api/license/status").json()
        assert status["product"] == "idphoto-mini"
        assert status["needs_acceptance"] is True
        assert any(item["name"] == "MODNet" for item in status["components"])


def test_accept_and_history_are_queryable(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "LICENSE_STORE", LicenseStore(tmp_path / "licenses"))
    with TestClient(app, base_url="http://127.0.0.1") as client:
        accepted = client.post("/api/license/accept", json={"user": "tester"})
        assert accepted.status_code == 200
        assert accepted.json()["record"]["user"] == "tester"

        status = client.get("/api/license/status").json()
        assert status["needs_acceptance"] is False
        assert status["latest_acceptance"]["user"] == "tester"

        history = client.get("/api/license/history").json()
        assert len(history["records"]) == 1
