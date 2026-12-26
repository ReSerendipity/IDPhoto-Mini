"""IDP-01/02 回归：结果落盘与恢复、TTL/LRU、流式上传限额。"""

from __future__ import annotations

import io
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from idphoto import server
from idphoto.jobs import JOBS, JobRegistry
from idphoto.server import app


def png_bytes(width: int = 600, height: int = 800) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (200, 200, 200)).save(buf, format="PNG")
    return buf.getvalue()


def wait_job(client: TestClient, job_id: str, timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        payload = client.get(f"/api/jobs/{job_id}").json()
        if payload["status"] in ("done", "error", "canceled"):
            return payload
        time.sleep(0.02)
    raise TimeoutError(job_id)


def test_job_results_land_on_disk_and_restore(tmp_path: Path):
    registry = JobRegistry(results_dir=tmp_path / "results")
    job = registry.create(1)
    name = registry.save_result(job.id, 0, "portrait.png", b"png-bytes", "png")
    registry.update(
        job.id,
        status="done",
        finished_at=time.time(),
        results=[
            {
                "filename": "portrait.png",
                "ok": True,
                "bytes_len": 9,
                "width": 295,
                "height": 413,
                "dpi": 300,
                "format": "png",
                "file": name,
            }
        ],
    )

    revived = JobRegistry(results_dir=tmp_path / "results")
    restored = revived.get(job.id)
    assert restored is not None and restored.status == "done"
    public = restored.to_public()
    assert "data" not in public["results"][0]
    assert public["results"][0]["download_url"].endswith("/download?index=0")
    assert revived.result_file(restored, restored.results[0]).read_bytes() == b"png-bytes"


def test_registry_ttl_and_lru_cleanup(tmp_path: Path):
    registry = JobRegistry(results_dir=tmp_path / "results", ttl_seconds=1, max_jobs=2)
    ids = []
    for index in range(3):
        job = registry.create(1)
        ids.append(job.id)
        registry.save_result(job.id, 0, "a.png", b"x", "png")
        registry.update(job.id, status="done", finished_at=time.time() - 100 + index)
    registry.cleanup()
    assert len(registry._jobs) <= 2
    assert sum(1 for path in (tmp_path / "results").iterdir()) <= 2

    fresh = registry.create(1)
    registry.update(fresh.id, status="done", finished_at=time.time() - 3600)
    registry.cleanup()
    assert registry.get(fresh.id) is None
    assert not (tmp_path / "results" / fresh.id).exists()


def test_batch_uses_file_references_not_memory_bytes(fake_model, monkeypatch, tmp_path):
    monkeypatch.setattr(JOBS, "results_dir", tmp_path / "results")
    data = png_bytes()
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.post(
            "/api/render",
            files=[("files", ("a.png", data, "image/png")), ("files", ("b.png", data, "image/png"))],
            data={"size_spec": "preset:一寸", "dpi": "300", "format": "png", "mode": "auto"},
        )
        assert response.status_code == 200, response.text
        payload = wait_job(client, response.json()["job_id"])
    assert payload["status"] == "done", payload
    for index, item in enumerate(payload["results"]):
        assert item["ok"] and item["bytes"] > 0
        assert "data" not in item
        assert item["download_url"].endswith(f"/download?index={index}")


def test_batch_upload_over_cap_is_413_without_spool_residue(fake_model, monkeypatch, tmp_path):
    monkeypatch.setattr(JOBS, "results_dir", tmp_path / "results")
    monkeypatch.setattr(server, "SPOOL_ROOT", tmp_path / "spool")
    monkeypatch.setattr(server, "MAX_BATCH_BYTES", 1500)
    client = TestClient(app, base_url="http://127.0.0.1")
    big = png_bytes() + b"\0" * 1200
    response = client.post(
        "/api/render",
        files=[("files", ("a.png", big, "image/png")), ("files", ("b.png", big, "image/png"))],
        data={"size_spec": "preset:一寸", "dpi": "300", "format": "png", "mode": "auto"},
    )
    assert response.status_code == 413, response.text
    assert response.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert list((tmp_path / "spool").glob("batch-*")) == []


def test_queue_position_reports_pending_order(tmp_path: Path):
    registry = JobRegistry(results_dir=tmp_path / "results")
    first = registry.create(1)
    second = registry.create(1)
    third = registry.create(1)
    assert registry.queue_position(first.id) == 1
    assert registry.queue_position(second.id) == 2
    assert registry.queue_position(third.id) == 3
    registry.update(first.id, status="running")
    assert registry.queue_position(first.id) == 0
