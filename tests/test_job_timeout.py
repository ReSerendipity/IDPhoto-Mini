"""任务超时终态与晚到 worker 的防覆盖测试。"""

from __future__ import annotations

import threading
import time

import numpy as np
from fastapi.testclient import TestClient

from idphoto import server
from idphoto.jobs import JOBS, JobRegistry
from idphoto.models import ModelManager


def wait_terminal(client: TestClient, job_id: str, timeout: float = 3.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        payload = client.get(f"/api/jobs/{job_id}").json()
        if payload["status"] not in ("pending", "running"):
            return payload
        time.sleep(0.01)
    raise AssertionError("任务未在期限内进入终态")


def test_terminal_status_cannot_be_overwritten():
    registry = JobRegistry()
    job = registry.create(1)
    registry.update(job.id, status="error", error={"code": "TIMEOUT"})
    registry.update(job.id, status="done", results=[{"ok": True}])
    registry.update(job.id, status="canceled")
    current = registry.get(job.id)
    assert current is not None
    assert current.status == "error"
    assert current.error == {"code": "TIMEOUT"}
    assert current.results == []


def test_slow_matte_times_out_and_late_worker_cannot_change_terminal_state(
    monkeypatch, fake_model, synthetic_png_bytes
):
    release = threading.Event()
    started = threading.Event()
    finished = threading.Event()

    def slow_matte(self, image):
        started.set()
        try:
            release.wait(5.0)
            w, h = image.size
            return np.ones((h, w), dtype=np.float32)
        finally:
            finished.set()

    monkeypatch.setattr(ModelManager, "matte", slow_matte)
    monkeypatch.setattr(server, "JOB_TIMEOUT", 0.05)
    try:
        with TestClient(server.app, base_url="http://127.0.0.1") as client:
            response = client.post(
                "/api/render",
                files={"files": ("portrait.png", synthetic_png_bytes, "image/png")},
                data={"mode": "auto", "size_spec": "preset:一寸", "dpi": "300"},
            )
            assert response.status_code == 200, response.text
            job_id = response.json()["job_id"]
            assert started.wait(2.0)
            timed_out = wait_terminal(client, job_id)
            assert timed_out["status"] == "error"
            assert timed_out["error"]["code"] == "TIMEOUT"
            assert timed_out["cancel_requested"] is True
            assert JOBS.get(job_id) is not None
            release.set()
            assert finished.wait(2.0)
            time.sleep(0.1)
            for _ in range(3):
                stable = client.get(f"/api/jobs/{job_id}").json()
                assert stable["status"] == "error"
                assert stable["error"]["code"] == "TIMEOUT"
    finally:
        release.set()
