"""任务注册表：状态、阶段、错误、取消标志与结果文件引用。

IDP-01：结果 PNG/JPG 落 `data/results/<job>/`，任务只保留元数据与文件名；
注册表带 TTL/LRU 清理，并从 `job.json` 恢复历史任务（重启后仍可下载）。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .paths import DATA_DIR
from .family_task_store import SQLiteTaskStore, TaskRecord

DEFAULT_TTL_SECONDS = 24 * 3600
DEFAULT_MAX_JOBS = 20
_TERMINAL = ("done", "error", "canceled")
_UNSAFE = re.compile(r"[^\w.-]+", re.UNICODE)


def _iso_ts(value: float | None) -> str | None:
    if value is None:
        return None
    return datetime.fromtimestamp(value, tz=timezone.utc).isoformat()


@dataclass
class Job:
    id: str
    status: str  # pending | running | done | error | canceled
    stage: str = ""
    error: dict | None = None
    results: list[dict] = field(default_factory=list)
    params: dict = field(default_factory=dict)
    #: IDP-03：保留原始上传文件名，配合 job 目录 sources/ 支持同参数重跑
    source_files: list[str] = field(default_factory=list)
    cancel_requested: bool = False
    created_at: float = field(default_factory=time.time)
    finished_at: float | None = None

    def to_public(self) -> dict:
        oks = sum(1 for r in self.results if r["ok"])
        results = []
        for index, r in enumerate(self.results):
            item = {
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
            if r.get("ok") and r.get("file"):
                item["download_url"] = f"/api/jobs/{self.id}/download?index={index}"
                item["thumb_url"] = f"/api/jobs/{self.id}/thumb?index={index}"
            results.append(item)
        return {
            "job_id": self.id,
            "status": self.status,
            "stage": self.stage,
            "error": self.error,
            "ok_count": oks,
            "failed_count": len(self.results) - oks,
            "finished_at": self.finished_at,
            "results": results,
            "cancel_requested": self.cancel_requested,
            "params": dict(self.params or {}),
            "source_files": list(self.source_files or []),
            "can_rerun": bool(self.source_files) and self.status in {"done", "error", "canceled"},
        }

    def snapshot(self) -> dict:
        """落盘用快照：保留内部 `file` 引用，公开视图再看 to_public()。"""
        return {
            "job_id": self.id,
            "status": self.status,
            "stage": self.stage,
            "error": self.error,
            "results": self.results,
            "params": self.params,
            "source_files": self.source_files,
            "cancel_requested": self.cancel_requested,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
        }


class JobRegistry:
    def __init__(
        self,
        results_dir: str | Path | None = None,
        ttl_seconds: float | None = None,
        max_jobs: int | None = None,
        task_store: SQLiteTaskStore | None = None,
    ) -> None:
        self.results_dir = Path(results_dir) if results_dir else DATA_DIR / "results"
        self.ttl_seconds = float(
            ttl_seconds
            if ttl_seconds is not None
            else os.environ.get("IDPHOTO_JOB_TTL_SECONDS", DEFAULT_TTL_SECONDS)
        )
        self.max_jobs = int(
            max_jobs
            if max_jobs is not None
            else os.environ.get("IDPHOTO_MAX_JOBS", DEFAULT_MAX_JOBS)
        )
        self.task_store = task_store or SQLiteTaskStore(self.results_dir.parent / "tasks.sqlite3")
        self._jobs: dict[str, Job] = {}
        self._lock = threading.RLock()
        self._restore()

    # -- persistence -------------------------------------------------
    def job_dir(self, job_id: str) -> Path:
        return self.results_dir / job_id

    def _job_json(self, job_id: str) -> Path:
        return self.job_dir(job_id) / "job.json"

    def _persist(self, job: Job) -> None:
        directory = self.job_dir(job.id)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "job.json"
        temp = directory / f"job.json.{uuid.uuid4().hex}.tmp"
        temp.write_text(json.dumps(job.snapshot(), ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)
        self._mirror(job)

    def _mirror(self, job: Job) -> None:
        """FAM-02：把任务快照镜像到统一 TaskStore，磁盘 job.json 仍是事实源。"""
        status = {
            "pending": "pending",
            "running": "running",
            "done": "done",
            "error": "failed",
            "canceled": "cancelled",
        }.get(job.status, "failed")
        error = job.error if isinstance(job.error, dict) else None
        try:
            self.task_store.upsert(
                TaskRecord(
                    task_id=job.id,
                    kind="idphoto",
                    status=status,
                    stage=job.stage,
                    message=str(error.get("message", "")) if error else job.stage,
                    progress=1.0 if status == "done" else 0.0,
                    created_at=_iso_ts(job.created_at),
                    finished_at=_iso_ts(job.finished_at),
                    error_code=str(error.get("code", "")) if error else "",
                    error_detail=error,
                    artifacts=list(job.results or []),
                    params=dict(job.params or {}),
                    meta={"cancel_requested": job.cancel_requested},
                )
            )
        except Exception:  # noqa: BLE001 - mirror failure must not break job execution
            return

    def _restore(self) -> None:
        if not self.results_dir.is_dir():
            return
        for child in sorted(self.results_dir.iterdir()):
            meta = child / "job.json"
            if not child.is_dir() or not meta.is_file():
                continue
            try:
                payload = json.loads(meta.read_text(encoding="utf-8"))
                job = Job(
                    id=str(payload["job_id"]),
                    status=str(payload.get("status", "error")),
                    stage=str(payload.get("stage", "")),
                    error=payload.get("error"),
                    results=list(payload.get("results") or []),
                    params=dict(payload.get("params") or {}),
                    source_files=list(payload.get("source_files") or []),
                    cancel_requested=bool(payload.get("cancel_requested", False)),
                    created_at=float(payload.get("created_at") or time.time()),
                    finished_at=payload.get("finished_at"),
                )
            except (OSError, ValueError, KeyError, TypeError):
                continue
            if job.finished_at is None and job.status in _TERMINAL:
                # 旧版本 job.json 可能没写 finished_at：用创建时间兜底，保证
                # TTL/LRU 能清理，而不是永久占用注册表。
                job.finished_at = job.created_at
            if job.status not in _TERMINAL:
                # 进程中断：不能假装还在跑，也不能把半批结果当成功。
                job.status = "error"
                job.error = {
                    "code": "INTERRUPTED",
                    "message": "服务重启导致任务中断，请重新提交。",
                }
                job.finished_at = job.finished_at or time.time()
                self._persist(job)
            self._jobs[job.id] = job
            self._mirror(job)

    # -- lifecycle ---------------------------------------------------
    def cleanup(self) -> None:
        now = time.time()
        with self._lock:
            terminal = [
                job
                for job in self._jobs.values()
                if job.status in _TERMINAL and job.finished_at
            ]
            expired = [
                job
                for job in terminal
                if job.finished_at is not None and now - job.finished_at > self.ttl_seconds
            ]
            for job in expired:
                self._drop(job)

            remaining = [
                job
                for job in self._jobs.values()
                if job.status in _TERMINAL and job.finished_at
            ]
            # 只对“已有完成时间”的任务做 LRU 淘汰；restore 的历史任务可能缺
            # finished_at，不能把它们算进 overflow 后误删刚完成的新任务。
            overflow = len(remaining) - self.max_jobs
            if overflow > 0:
                for job in sorted(remaining, key=lambda item: item.finished_at or 0)[:overflow]:
                    self._drop(job)

    def _drop(self, job: Job) -> None:
        self._jobs.pop(job.id, None)
        try:
            self.task_store.delete(job.id)
        except Exception:  # noqa: BLE001 - cleanup is best effort
            pass
        shutil.rmtree(self.job_dir(job.id), ignore_errors=True)

    def create(self, files_count: int, params: dict | None = None) -> Job:
        self.cleanup()
        job = Job(id=uuid.uuid4().hex[:16], status="pending", params=params or {})
        with self._lock:
            self._jobs[job.id] = job
        self._persist(job)
        return job

    def get(self, job_id: str) -> Job | None:
        self.cleanup()
        with self._lock:
            return self._jobs.get(job_id)

    def queue_position(self, job_id: str) -> int:
        """IDP-04：返回 1 基排队位置；非 pending 或不存在返回 0。"""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.status != "pending":
                return 0
            # 同一时钟滴答内连续 create 会撞 created_at；sorted 稳定排序保留 _jobs
            # 的插入顺序，不能再按随机 uuid 兜底（否则排队位次会随 id 抖动）。
            pending = sorted(
                (item for item in self._jobs.values() if item.status == "pending"),
                key=lambda item: item.created_at,
            )
            for index, item in enumerate(pending, start=1):
                if item.id == job_id:
                    return index
            return 0

    def update(self, job_id: str, **kwargs: Any) -> None:
        persist = False
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            if (
                job.status in _TERMINAL
                and "status" in kwargs
                and kwargs["status"] != job.status
            ):
                return
            if "status" in kwargs and kwargs["status"] != job.status:
                persist = True
            if "results" in kwargs:
                persist = True
            if "source_files" in kwargs:
                persist = True
            for key, value in kwargs.items():
                setattr(job, key, value)
        if persist:
            self._persist(job)

    def request_cancel(self, job_id: str) -> bool:
        job = self.get(job_id)
        if job is None or job.status in _TERMINAL:
            return False
        with self._lock:
            job.cancel_requested = True
            job.stage = job.stage or "取消中"
        self._persist(job)
        return True

    def is_canceled(self, job_id: str) -> bool:
        job = self.get(job_id)
        return bool(job and job.cancel_requested)

    def list_page(
        self,
        offset: int = 0,
        limit: int = 50,
        *,
        status: str | None = None,
        query: str | None = None,
    ) -> dict:
        """FAM-02：统一任务分页视图，数据来自 SQLite 镜像。"""
        self.cleanup()
        return self.task_store.list_page(offset, limit, status=status, kind="idphoto", query=query)

    # -- result files ------------------------------------------------
    def save_result(self, job_id: str, index: int, filename: str, data: bytes, fmt: str) -> str:
        """把单张结果写盘，返回相对文件名（不把图片字节留在任务对象里）。"""
        directory = self.job_dir(job_id)
        directory.mkdir(parents=True, exist_ok=True)
        stem = Path(str(filename or f"result_{index}")).stem or f"result_{index}"
        stem = _UNSAFE.sub("_", stem).strip(" ._")[:80] or f"result_{index}"
        ext = "png" if str(fmt).lower() in ("png", "image/png") else "jpg"
        relative = f"{index:02d}_{stem}.{ext}"
        path = directory / relative
        temp = directory / f"{relative}.{uuid.uuid4().hex}.tmp"
        temp.write_bytes(data)
        temp.replace(path)
        return relative

    def result_file(self, job: Job, result: dict) -> Path:
        relative = str(result.get("file") or "")
        if not relative:
            raise FileNotFoundError("result file is not recorded")
        directory = self.job_dir(job.id).resolve()
        path = (directory / relative).resolve()
        if directory not in path.parents and path != directory:
            raise FileNotFoundError("result file escapes job directory")
        if not path.is_file():
            raise FileNotFoundError(str(path))
        return path


JOBS = JobRegistry()
