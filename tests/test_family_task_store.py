from __future__ import annotations

import time

from fastapi.testclient import TestClient

from idphoto.family_task_store import SQLiteTaskStore
from idphoto.jobs import JobRegistry
from idphoto.server import app


def test_registry_mirrors_tasks_and_paginates(tmp_path):
    store = SQLiteTaskStore(tmp_path / "tasks.sqlite3")
    registry = JobRegistry(results_dir=tmp_path / "results", task_store=store)
    job = registry.create(1, {"preset": "one-inch"})
    registry.update(job.id, status="done", finished_at=time.time())
    page = registry.list_page(limit=1)
    assert page["total"] == 1
    assert page["items"][0]["task_id"] == job.id
    assert page["items"][0]["status"] == "done"


def test_tasks_endpoint_contract():
    client = TestClient(app)
    response = client.get("/api/tasks?offset=0&limit=1")
    assert response.status_code == 200
    payload = response.json()
    assert {"items", "total", "offset", "limit"} <= set(payload)
    for item in payload["items"]:
        assert {"task_id", "status", "stage", "progress", "created_at"} <= set(item)
