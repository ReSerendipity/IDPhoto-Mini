"""CLI 轻量任务记录：只存元数据与输出路径，不存图片字节。

直调路径下每命令一个进程，JOBS 内存态无法跨命令查询；这里把记录落
`data/cli_jobs.json`，使 `jobs list/show/download/thumb` 可用。服务端实时状态
仍以 FastAPI 进程内 JOBS 为准，二者用 `mode` 字段区分。
"""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any

from ..paths import DATA_DIR, ensure_data_dir

JOB_FILENAME = "cli_jobs.json"
MAX_RECORDS = 200


def _path() -> Path:
    return ensure_data_dir() / JOB_FILENAME


def new_id() -> str:
    return "cli-" + uuid.uuid4().hex[:12]


def _load() -> list[dict[str, Any]]:
    path = DATA_DIR / JOB_FILENAME
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(payload, list):
        return []
    return [row for row in payload if isinstance(row, dict)]


def _save(rows: list[dict[str, Any]]) -> None:
    path = _path()
    tmp = path.with_name(JOB_FILENAME + ".tmp")
    payload = json.dumps(rows[-MAX_RECORDS:], ensure_ascii=False, indent=2)
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(payload + "\n")
    os.replace(tmp, path)


def create(mode: str, request: dict[str, Any]) -> dict[str, Any]:
    record: dict[str, Any] = {
        "job_id": new_id(),
        "mode": mode,
        "status": "running",
        "created_at": time.time(),
        "finished_at": None,
        "request": request,
        "results": [],
        "failures": [],
        "error": None,
    }
    rows = _load()
    rows.append(record)
    _save(rows)
    return record


def get(job_id: str) -> dict[str, Any] | None:
    if not job_id:
        return None
    for row in reversed(_load()):
        if row.get("job_id") == job_id:
            return row
    return None


def update(job_id: str, **changes: Any) -> dict[str, Any] | None:
    if not job_id:
        return None
    rows = _load()
    for row in rows:
        if row.get("job_id") == job_id:
            row.update(changes)
            _save(rows)
            return row
    return None


def list_all() -> list[dict[str, Any]]:
    return list(reversed(_load()))


def clear() -> None:
    """只用于测试：精确删除记录文件，不做任何宽 glob。"""
    (DATA_DIR / JOB_FILENAME).unlink(missing_ok=True)
