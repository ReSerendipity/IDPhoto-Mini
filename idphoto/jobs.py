"""任务注册表：状态、阶段、错误、取消标志与结果引用。

首版为进程内内存实现，服务重启即清空；用于单用户本地工作台足够。
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Job:
    id: str
    status: str  # pending | running | done | error | canceled
    stage: str = ""
    error: dict | None = None
    results: list[dict] = field(default_factory=list)
    params: dict = field(default_factory=dict)
    cancel_requested: bool = False
    created_at: float = field(default_factory=time.time)
    finished_at: float | None = None

    def to_public(self) -> dict:
        oks = sum(1 for r in self.results if r["ok"])
        return {
            "job_id": self.id,
            "status": self.status,
            "stage": self.stage,
            "error": self.error,
            "ok_count": oks,
            "failed_count": len(self.results) - oks,
            "finished_at": self.finished_at,
            "results": [
                {
                    "filename": r["filename"],
                    "ok": r["ok"],
                    "status": r.get("status", "ok" if r["ok"] else "failed"),
                    "error": r.get("error"),
                    "width": r.get("width"),
                    "height": r.get("height"),
                    "dpi": r.get("dpi"),
                    "format": r.get("format"),
                    "source": r.get("source"),
                    "padded": r.get("padded"),
                    "bytes": r.get("bytes_len"),
                }
                for r in self.results
            ],
            "cancel_requested": self.cancel_requested,
        }


class JobRegistry:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def create(self, files_count: int, params: dict | None = None) -> Job:
        job = Job(id=uuid.uuid4().hex[:16], status="pending", params=params or {})
        with self._lock:
            self._jobs[job.id] = job
        return job

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def update(self, job_id: str, **kwargs: Any) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            if (
                job.status in ("done", "error", "canceled")
                and "status" in kwargs
                and kwargs["status"] != job.status
            ):
                return
            for key, value in kwargs.items():
                setattr(job, key, value)

    def request_cancel(self, job_id: str) -> bool:
        job = self.get(job_id)
        if job is None or job.status in ("done", "error", "canceled"):
            return False
        with self._lock:
            job.cancel_requested = True
        return True

    def is_canceled(self, job_id: str) -> bool:
        job = self.get(job_id)
        return bool(job and job.cancel_requested)


JOBS = JobRegistry()
