"""CLI 直调服务层：与 HTTP 共用 core service / pipeline，不重复业务规则。"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from typing import Any

from .. import __version__, service as core
from ..errors import IdPhotoError, InvalidInputError, ModelNotReadyError
from ..imaging import make_thumbnail
from ..jobs import JOBS
from ..models import ENGINE_DISPATCH, ModelManager
from ..paths import DATA_DIR, WEIGHTS_DIR, ensure_data_dir
from ..pipeline import MAX_BATCH_FILES, run_job
from ..server_port import clear_port, write_port
from . import job_store

IMAGE_EXTENSIONS = core.IMAGE_EXTENSIONS
SECRET_HINTS = ("token", "password", "secret", "api_key", "apikey", "credential", "private_key")


def _require_file(value: str | None, label: str) -> Path:
    """空参数先判，避免 Path('') 指向当前目录误读文件。"""
    if not value or not str(value).strip():
        raise InvalidInputError(f"{label} 不能为空")
    path = Path(value).expanduser()
    if not path.is_file():
        raise InvalidInputError(f"{label} 不是文件：{value}")
    return path


def _require_dir(value: str | None, label: str) -> Path:
    if not value or not str(value).strip():
        raise InvalidInputError(f"{label} 不能为空")
    path = Path(value).expanduser()
    ensure_data_dir()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _read_inputs(inputs: list[str]) -> list[tuple[str, bytes]]:
    paths = [_require_file(name, "输入文件") for name in inputs]
    if not paths:
        raise InvalidInputError("至少需要一个输入文件")
    if len(paths) > MAX_BATCH_FILES:
        raise InvalidInputError(f"单次最多 {MAX_BATCH_FILES} 个文件")
    return [(p.name, p.read_bytes()) for p in paths]


def _face_advice() -> str:
    return (
        "自动构图不可靠：请用 --mode manual --crop-rect x,y,w,h "
        "给出像素坐标，或改用人工裁剪后重试。"
    )


def detect(input_path: str, size_spec: str, dpi: int) -> dict[str, Any]:
    path = _require_file(input_path, "输入文件")
    payload = core.detect_payload(path.read_bytes(), path.name, size_spec, dpi)
    ready = payload.get("crop_rect") is not None
    return {
        **payload,
        "ready_for_auto": ready,
        "advice": "" if ready else (str(payload.get("message") or "") + "。" + _face_advice()),
    }


def render(
    inputs: list[str],
    options: dict[str, Any],
    output_dir: str,
    *,
    resume: bool = False,
) -> dict[str, Any]:
    """同步渲染并把成功结果写到固定输出目录；记录落盘供 jobs 子命令查询。"""
    ModelManager().ensure_ready()
    params = core.validate_render_params(
        options["size_spec"], options["dpi"], options["bg_color"],
        options["format"], options["mode"], options["crop_rect"], options["feather"],
    )
    datas = _read_inputs(inputs)
    out_dir = _require_dir(output_dir, "输出目录")

    record = job_store.create(
        "direct",
        {"inputs": [name for name, _ in datas], "output_dir": str(out_dir), "params": {
            k: v for k, v in params.items() if k != "crop_rect"
        }},
    )
    internal = JOBS.create(len(datas), params={k: v for k, v in params.items() if k != "crop_rect"})
    run_job(datas, params, internal.id)
    job = JOBS.get(internal.id)

    results: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []
    face_failures = False
    for index, item in enumerate(job.results if job else []):
        if not item.get("ok"):
            failures.append({"input": str(item.get("filename")), "error": str(item.get("error"))})
            face_failures = "人脸" in str(item.get("error")) or "构图" in str(item.get("error"))
            continue
        dest = out_dir / core.safe_name(item, index)
        skipped = resume and dest.is_file()
        if not skipped:
            # IDP-01：结果由服务端落盘，CLI 只按文件复制，不再依赖内存 bytes。
            source = JOBS.result_file(job, item) if job is not None else None
            if source is None:
                raise InvalidInputError(f"结果文件缺失：{item.get('file')}")
            shutil.copyfile(source, dest)
        results.append({
            "input": str(item.get("filename")),
            "output": str(dest.resolve()),
            "width": item.get("width"),
            "height": item.get("height"),
            "dpi": item.get("dpi"),
            "format": item.get("format"),
            "bytes": item.get("bytes_len"),
            "skipped": skipped,
        })

    status = "done" if job and job.status == "done" else str(job.status if job else "error")
    job_store.update(
        record["job_id"], status=status, finished_at=time.time(), results=results, failures=failures
    )
    payload = {
        "mode": "direct",
        "job_id": record["job_id"],
        "output_dir": str(out_dir.resolve()),
        "succeeded": len(results),
        "failed": len(failures),
        "results": results,
        "failures": failures,
    }
    if not results and failures:
        code = "NOT_READY" if face_failures or "NOT_READY" in failures[0]["error"] else "INTERNAL"
        advice = _face_advice() if face_failures else "请检查输入文件与日志后重试。"
        raise RenderFailure(payload, code, failures[0]["error"] + "。" + advice)
    return payload


class RenderFailure(RuntimeError):
    """全部输入失败时携带部分结果与建议，供 CLI 输出 NOT_READY(3)。"""

    def __init__(self, data: dict[str, Any], error_code: str, message: str) -> None:
        super().__init__(message)
        self.data = data
        self.error_code = error_code


def batch(input_dir: str, options: dict[str, Any], output_dir: str, *, resume: bool) -> dict[str, Any]:
    paths = core.discover_images(input_dir)
    data = render([str(p) for p in paths], options, output_dir, resume=resume)
    return {**data, "mode": "batch", "input_dir": str(Path(input_dir).resolve()), "total": len(paths)}


def jobs_list() -> dict[str, Any]:
    rows = job_store.list_all()
    return {
        "jobs": [
            {
                "job_id": r.get("job_id"),
                "mode": r.get("mode"),
                "status": r.get("status"),
                "succeeded": len(r.get("results") or []),
                "failed": len(r.get("failures") or []),
                "created_at": r.get("created_at"),
                "finished_at": r.get("finished_at"),
            }
            for r in rows
        ],
        "count": len(rows),
    }


def jobs_show(job_id: str) -> dict[str, Any]:
    row = job_store.get(job_id)
    if row is None:
        raise InvalidInputError(f"任务不存在：{job_id}")
    return row


def jobs_cancel(job_id: str) -> dict[str, Any]:
    row = job_store.get(job_id)
    if row is None:
        raise InvalidInputError(f"任务不存在：{job_id}")
    if row.get("status") in ("done", "error", "canceled"):
        raise IdPhotoError(f"任务已处于 {row['status']} 状态，无法取消")
    job_store.update(job_id, status="canceled", finished_at=time.time())
    return {"job_id": job_id, "cancel_requested": True, "note": "直调命令已结束，记录标记为 canceled"}


def _job_outputs(row: dict[str, Any]) -> list[tuple[str, Path]]:
    out: list[tuple[str, Path]] = []
    for index, result in enumerate(row.get("results") or []):
        raw = result.get("output")
        if not raw:
            continue
        path = Path(str(raw))
        if path.is_file():
            out.append((core.safe_name({"filename": result.get("input", f"idphoto_{index}"),
                                        "format": result.get("format"),
                                        "width": result.get("width"),
                                        "height": result.get("height"),
                                        "dpi": result.get("dpi")}, index), path))
    return out


def jobs_download(job_id: str, output_dir: str, index: int | None) -> dict[str, Any]:
    row = job_store.get(job_id)
    if row is None:
        raise InvalidInputError(f"任务不存在：{job_id}")
    outputs = _job_outputs(row)
    if not outputs:
        raise IdPhotoError("该任务没有可下载的结果文件")
    out_dir = _require_dir(output_dir, "输出目录")
    if index is not None:
        if not (0 <= index < len(outputs)):
            raise InvalidInputError(f"结果序号 {index} 不存在（共 {len(outputs)} 个）")
        name, source = outputs[index]
        dest = out_dir / name
        dest.write_bytes(source.read_bytes())
        return {"job_id": job_id, "output": str(dest.resolve()), "count": 1}
    if len(outputs) == 1:
        name, source = outputs[0]
        dest = out_dir / name
        dest.write_bytes(source.read_bytes())
        return {"job_id": job_id, "output": str(dest.resolve()), "count": 1}
    zip_path = out_dir / f"{job_id}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, source in outputs:
            zf.writestr(name, source.read_bytes())
    return {"job_id": job_id, "output": str(zip_path.resolve()), "count": len(outputs)}


def jobs_thumb(job_id: str, index: int, output_path: str) -> dict[str, Any]:
    row = job_store.get(job_id)
    if row is None:
        raise InvalidInputError(f"任务不存在：{job_id}")
    outputs = _job_outputs(row)
    if not (0 <= index < len(outputs)):
        raise InvalidInputError(f"结果序号 {index} 不存在（共 {len(outputs)} 个）")
    if not output_path or not output_path.strip():
        raise InvalidInputError("缩略图输出路径不能为空")
    dest = Path(output_path).expanduser()
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(make_thumbnail(outputs[index][1].read_bytes()))
    return {"job_id": job_id, "index": index, "output": str(dest.resolve()), "size": dest.stat().st_size}


def models_status() -> dict[str, Any]:
    return core.models_payload()


def engines_list() -> dict[str, Any]:
    return core.engines_payload()


def model_load(engine: str) -> dict[str, Any]:
    if not engine or not engine.strip():
        raise InvalidInputError("引擎名不能为空")
    loaded = ModelManager().load_engine(engine)
    return {"engine": loaded, "loaded": True, "note": "仅在本进程有效；每条 CLI 命令会重新加载"}


def download_models(model: str, confirm: bool) -> dict[str, Any]:
    if not model or not model.strip():
        raise InvalidInputError("模型名不能为空")
    script = core.repo_root() / "scripts" / "download_models.py"
    if not script.is_file():
        raise ModelNotReadyError(f"下载脚本不存在：{script}")
    if not confirm:
        return {
            "confirmed": False,
            "model": model,
            "dest": str(WEIGHTS_DIR),
            "hint": "加 --confirm 才会联网下载；权重不入库、不随安装包分发。",
        }
    proc = subprocess.run(
        [sys.executable, str(script), "--model", model, "--dest", str(WEIGHTS_DIR)],
        capture_output=True, text=True, check=False,
    )
    return {
        "confirmed": True,
        "model": model,
        "exit_code": proc.returncode,
        "stdout": proc.stdout.strip(),
        "stderr": proc.stderr.strip(),
    }


def system_status() -> dict[str, Any]:
    payload = core.models_payload()
    payload.update({
        "data_dir": str(DATA_DIR),
        "repo_root": str(core.repo_root()),
        "port_file": str(DATA_DIR / ".server_port"),
    })
    return payload


def system_health() -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    mgr = ModelManager()
    checks.append({"name": "weights", "ok": mgr.ready, "detail": mgr.missing_weights()})
    for name in ("fastapi", "uvicorn", "onnxruntime", "mtcnnruntime"):
        try:
            __import__(name)
            checks.append({"name": name, "ok": True, "detail": ""})
        except Exception as exc:  # noqa: BLE001 - 依赖缺失必须逐项呈现
            checks.append({"name": name, "ok": False, "detail": str(exc)})
    return {"healthy": all(c["ok"] for c in checks), "checks": checks}


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            k: ("***REDACTED***" if any(h in str(k).lower() for h in SECRET_HINTS) else _redact(v))
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact(v) for v in value]
    return value


def system_config() -> dict[str, Any]:
    env_keys = sorted(k for k in os.environ if k.startswith("IDPHOTO_") or k.startswith("HF_"))
    return {
        "version": __version__,
        "config_path": str(core.repo_root() / "config" / "models.json"),
        "manifest": _redact(core.load_manifest()),
        "env_keys_present": env_keys,  # 只报键名，绝不输出值
        "paths": {"data_dir": str(DATA_DIR), "weights_dir": str(WEIGHTS_DIR)},
        "engines": sorted(ENGINE_DISPATCH),
    }


def serve(host: str, port: int) -> dict[str, Any]:
    """拉起独立服务并写端口文件；返回时服务已退出。"""
    if not host or host not in ("127.0.0.1", "localhost", "::1"):
        raise InvalidInputError("serve 默认只允许本机地址（127.0.0.1 / localhost / ::1）")
    import uvicorn

    path = write_port(port)
    print(f"[IDPhoto-Mini] 端口文件：{path}", file=sys.stderr, flush=True)
    try:
        uvicorn.run("idphoto.server:app", host=host, port=port, log_level="info")
    finally:
        clear_port()
    return {"host": host, "port": port, "port_file": str(path)}
