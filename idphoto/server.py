"""IDPhoto-Mini 本地 Web 工作台（FastAPI，默认只监听 127.0.0.1）。"""

from __future__ import annotations

import asyncio
import io
import os
import time
import zipfile
from urllib.parse import urlsplit

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response

from . import __version__
from .errors import (
    FaceDetectionError,
    IdPhotoError,
    InvalidInputError,
    JobCanceled,
    ModelNotReadyError,
)
from .imaging import make_thumbnail
from .jobs import JOBS
from .models import ModelManager
from .paths import REPO_ROOT, ensure_data_dir
from .pipeline import MAX_BATCH_FILES, run_job
from .service import (
    load_manifest,
    detect_payload,
    presets_payload as _presets_payload,
    safe_name as _safe_name,
    validate_render_params,
    zip_entries as _zip_entries,
)

STATIC_DIR = REPO_ROOT / "static"
JOB_TIMEOUT = float(os.environ.get("IDPHOTO_JOB_TIMEOUT", "120"))

app = FastAPI(title="IDPhoto-Mini", version=__version__, docs_url=None, redoc_url=None)


MANIFEST = load_manifest()


def _err(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


def _map_error(exc: IdPhotoError) -> JSONResponse:
    if isinstance(exc, ModelNotReadyError):
        return _err(503, "NOT_READY", str(exc))
    if isinstance(exc, InvalidInputError):
        return _err(400, "INVALID_INPUT", str(exc))
    if isinstance(exc, FaceDetectionError):
        return _err(422, "FACE_DETECTION", str(exc))
    return _err(500, "INTERNAL", str(exc))


_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _authority(value: str) -> tuple[str, int | None] | None:
    """解析 Host/Origin authority；拒绝 userinfo、路径与非法端口。"""

    if not value or any(ch.isspace() for ch in value):
        return None
    try:
        parsed = urlsplit("//" + value)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        return None
    if (
        not hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
        or (port is not None and not 1 <= port <= 65535)
    ):
        return None
    return hostname.lower().rstrip("."), port


@app.middleware("http")
async def same_origin_write_guard(request: Request, call_next):
    """本机同源写保护：CLI 可无 Origin，浏览器跨源写请求默认拒绝。"""

    if request.method.upper() not in _WRITE_METHODS:
        return await call_next(request)
    host = _authority(request.headers.get("host", ""))
    if host is None:
        return _err(403, "FORBIDDEN", "Host 头无效")
    allow_nonlocal = os.environ.get("IDPHOTO_ALLOW_NONLOCAL_ORIGIN") == "1"
    if not allow_nonlocal and host[0] not in _LOOPBACK_HOSTS:
        return _err(403, "FORBIDDEN", "仅允许本机 Host 发起写请求")

    origin = request.headers.get("origin")
    if origin:
        try:
            parsed = urlsplit(origin)
            origin_host = parsed.hostname
            origin_port = parsed.port
        except ValueError:
            return _err(403, "FORBIDDEN", "Origin 头无效")
        if (
            parsed.scheme not in ("http", "https")
            or not origin_host
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
        ):
            return _err(403, "FORBIDDEN", "Origin 必须是合法的 HTTP(S) 同源地址")
        request_scheme = request.url.scheme.lower()
        host_port = host[1] if host[1] is not None else (443 if request_scheme == "https" else 80)
        origin_port = origin_port if origin_port is not None else (
            443 if parsed.scheme == "https" else 80
        )
        if (
            parsed.scheme != request_scheme
            or origin_host.lower().rstrip(".") != host[0]
            or origin_port != host_port
        ):
            return _err(403, "FORBIDDEN", "Origin 与 Host 不同源，已拒绝写请求")
    return await call_next(request)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/status")
def status() -> dict:
    mgr = ModelManager()
    return {
        "ready": mgr.ready,
        "missing_weights": mgr.missing_weights(),
        "weights_dir": str(mgr.weights_dir),
        "data_dir": str(ensure_data_dir()),
        "version": __version__,
        "models": MANIFEST.get("models", []),
        "avoided": MANIFEST.get("avoided", []),
    }


@app.get("/api/presets")
def presets() -> dict:
    return _presets_payload()


@app.post("/api/detect", response_model=None)
async def detect(
    file: UploadFile = File(...),
    size_spec: str = Form("preset:一寸"),
    dpi: int = Form(300),
) -> JSONResponse | dict:
    """检测人脸并给出建议裁剪框；无脸/多脸/不可靠框时返回明确提示（不静默失败）。"""

    data = await file.read()
    try:
        return detect_payload(data, file.filename or "输入文件", size_spec, dpi)
    except IdPhotoError as exc:
        return _map_error(exc)


@app.post("/api/render", response_model=None)
async def render(
    files: list[UploadFile] = File(...),
    size_spec: str = Form("preset:一寸"),
    dpi: int = Form(300),
    bg_color: str = Form("#ffffff"),
    format: str = Form("png"),
    mode: str = Form("auto"),
    crop_rect: str = Form(""),
    feather: float = Form(0.0),
) -> JSONResponse | dict:
    """创建渲染任务（异步，支持轮询与取消）。"""

    try:
        ModelManager().ensure_ready()
    except ModelNotReadyError as exc:
        return _err(503, "NOT_READY", str(exc))

    if not files:
        return _err(400, "INVALID_INPUT", "未选择任何文件")
    if len(files) > MAX_BATCH_FILES:
        return _err(400, "INVALID_INPUT", f"单次最多 {MAX_BATCH_FILES} 个文件")

    # 渲染参数前置校验与 CLI 共用同一实现，避免两条契约漂移。
    try:
        params = validate_render_params(
            size_spec, dpi, bg_color, format, mode, crop_rect, feather
        )
    except IdPhotoError as exc:
        return _err(400, "INVALID_INPUT", str(exc))

    datas: list[tuple[str, bytes]] = []
    for f in files:
        datas.append((f.filename or "input", await f.read()))

    job = JOBS.create(len(datas), params={k: v for k, v in params.items() if k != "crop_rect"})

    async def _runner() -> None:
        loop = asyncio.get_running_loop()
        try:
            await asyncio.wait_for(
                loop.run_in_executor(None, run_job, datas, params, job.id),
                timeout=JOB_TIMEOUT,
            )
        except asyncio.TimeoutError:
            JOBS.request_cancel(job.id)
            JOBS.update(
                job.id,
                status="error",
                error={"code": "TIMEOUT", "message": f"任务超过 {JOB_TIMEOUT:.0f}s 未完成，已中止"},
                finished_at=time.time(),
            )
        except JobCanceled:
            pass  # run_job 已登记 canceled
        except Exception as exc:  # noqa: BLE001
            JOBS.update(
                job.id,
                status="error",
                error={"code": "INTERNAL", "message": f"任务异常：{exc}"},
                finished_at=time.time(),
            )

    asyncio.create_task(_runner())
    return {"job_id": job.id, "files": len(datas)}


@app.get("/api/jobs/{job_id}", response_model=None)
def job_info(job_id: str) -> JSONResponse | dict:
    job = JOBS.get(job_id)
    if job is None:
        return _err(404, "NOT_FOUND", "任务不存在（服务重启后任务会被清空）")
    return job.to_public()


@app.post("/api/jobs/{job_id}/cancel", response_model=None)
def job_cancel(job_id: str) -> JSONResponse | dict:
    job = JOBS.get(job_id)
    if job is None:
        return _err(404, "NOT_FOUND", "任务不存在")
    if not JOBS.request_cancel(job_id):
        return _err(409, "CONFLICT", f"任务已处于 {job.status} 状态，无法取消")
    return {"job_id": job_id, "cancel_requested": True}


@app.get("/api/jobs/{job_id}/download", response_model=None)
def job_download(job_id: str, index: int | None = None, inline: bool = False) -> JSONResponse | Response:
    """下载结果：不带 index 时单张直出、多张打包 ZIP；带 index 时按结果序号取单张。

    inline=True 只给页面内 fetch 用：不写 attachment，避免浏览器下载保护把 ZIP 响应拦成 204。
    """

    job = JOBS.get(job_id)
    if job is None:
        return _err(404, "NOT_FOUND", "任务不存在")
    if job.status != "done":
        return _err(409, "NOT_DONE", f"任务尚未完成（当前 {job.status}）")

    if index is not None:
        if index < 0 or index >= len(job.results):
            return _err(404, "NOT_FOUND", f"结果序号 {index} 不存在（共 {len(job.results)} 个）")
        r = job.results[index]
        if not r.get("ok"):
            return _err(
                409,
                "RESULT_FAILED",
                f"第 {index} 个文件「{r.get('filename')}」处理失败：{r.get('error')}",
            )
        return _file_response(r)

    ok_results = [r for r in job.results if r.get("ok")]
    if not ok_results:
        return _err(400, "NO_SUCCESS", "本任务没有成功结果可下载")
    if len(ok_results) == 1:
        return _file_response(ok_results[0])

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in _zip_entries(ok_results):
            zf.writestr(name, data)
    buf.seek(0)
    headers = {"X-IDPhoto-Count": str(len(ok_results))}
    media = "application/octet-stream" if inline else "application/zip"
    if not inline:
        headers["Content-Disposition"] = (
            f'attachment; filename="idphoto_batch_{len(ok_results)}.zip"'
        )
    return Response(content=buf.getvalue(), media_type=media, headers=headers)


@app.get("/api/jobs/{job_id}/thumb", response_model=None)
def job_thumb(job_id: str, index: int = 0) -> JSONResponse | Response:
    """结果内联预览：返回最长边 ≤160px 的 JPEG 缩略图。"""

    job = JOBS.get(job_id)
    if job is None:
        return _err(404, "NOT_FOUND", "任务不存在")
    if job.status != "done":
        return _err(409, "NOT_DONE", f"任务尚未完成（当前 {job.status}）")
    if index < 0 or index >= len(job.results):
        return _err(404, "NOT_FOUND", f"结果序号 {index} 不存在（共 {len(job.results)} 个）")
    r = job.results[index]
    if not r.get("ok"):
        return _err(409, "RESULT_FAILED", f"第 {index} 个文件处理失败，无缩略图")
    try:
        data = make_thumbnail(r["data"])
    except IdPhotoError as exc:
        return _map_error(exc)
    return Response(content=data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


def _file_response(r: dict) -> Response:
    ext = "png" if r.get("format", "png") == "png" else "jpg"
    media = "image/png" if ext == "png" else "image/jpeg"
    return Response(
        content=r["data"],
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="{_safe_name(r, 0)}"',
            "X-IDPhoto-Format": ext,
        },
    )
