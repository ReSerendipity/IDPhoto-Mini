"""IDPhoto-Mini 本地 Web 工作台（FastAPI，默认只监听 127.0.0.1）。"""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
import time
import zipfile
from urllib.parse import quote
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.background import BackgroundTask

from . import __version__
from .errors import (
    FaceDetectionError,
    IdPhotoError,
    InvalidInputError,
    JobCanceled,
    ModelNotReadyError,
)
from .imaging import make_thumbnail
from .family_health import install_healthz
from .family_media import ranged_file_response
from .family_security import install_local_security
from .jobs import JOBS
from .licensing import LicenseStore, acceptance_payload, load_product
from .models import ModelManager
from .paths import DATA_DIR, REPO_ROOT, ensure_data_dir
from .pipeline import MAX_BATCH_FILES, run_job
from .print_layout import (
    get_template as _get_print_template,
    load_icc_profile as _load_icc_profile,
    save_sheet as _save_print_sheet,
    templates_payload as _print_templates_payload,
)
from .service import (
    batch_zip_filename as _batch_zip_filename,
    load_manifest,
    detect_payload,
    presets_payload as _presets_payload,
    safe_name as _safe_name,
    validate_render_params,
    zip_entries as _zip_entries,
)

STATIC_DIR = REPO_ROOT / "static"
JOB_TIMEOUT = float(os.environ.get("IDPHOTO_JOB_TIMEOUT", "120"))
MAX_RUNNING_JOBS = max(1, int(os.environ.get("IDPHOTO_MAX_RUNNING", "1")))
_RENDER_SLOTS = asyncio.Semaphore(MAX_RUNNING_JOBS)

#: IDP-02：与 20 文件/120MB 的产品语义一致，但改为流式计数，不先全量 read()。
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_BATCH_BYTES = 120 * 1024 * 1024
UPLOAD_CHUNK_BYTES = 1024 * 1024
SPOOL_ROOT = DATA_DIR / "spool"

#: FAM-09：许可矩阵与接受记录（与安装包内 LICENSES/ 同源）。
try:
    LICENSE_PRODUCT, LICENSE_MATRIX_VERSION = load_product(REPO_ROOT)
except Exception:  # noqa: BLE001 - 精简安装包可能未带 LICENSES，不得阻断主流程
    LICENSE_PRODUCT = {
        "id": "idphoto-mini",
        "name": "IDPhoto-Mini",
        "license_version": "1.0.0",
        "eula_version": "1.0.0",
        "components": [],
    }
    LICENSE_MATRIX_VERSION = "unavailable"
LICENSE_STORE = LicenseStore(DATA_DIR / "licenses")


class _UploadTooLarge(Exception):
    pass

app = FastAPI(title="IDPhoto-Mini", version=__version__, docs_url=None, redoc_url=None)
install_local_security(app)
install_healthz(app, "IDPhoto-Mini", __version__, model_state="see /api/status")


@app.get("/license", response_class=HTMLResponse)
def license_page() -> HTMLResponse:
    """FAM-09：模型许可矩阵与 EULA 入口。"""
    page = REPO_ROOT / "LICENSES" / "index.html"
    if page.is_file():
        return HTMLResponse(page.read_text(encoding="utf-8"))
    return HTMLResponse(
        "<!doctype html><meta charset='utf-8'><h1>IDPhoto-Mini 模型许可</h1>"
        f"<p>许可版本 {LICENSE_PRODUCT['license_version']}；"
        f"EULA 版本 {LICENSE_PRODUCT['eula_version']}。</p>"
        "<p>安装包未附带完整矩阵，请从仓库 LICENSES/ 查看。</p>"
    )


@app.get("/api/license/status")
def license_status() -> JSONResponse:
    latest = LICENSE_STORE.latest(LICENSE_PRODUCT["id"])
    return JSONResponse(
        {
            "product": LICENSE_PRODUCT["id"],
            "license_version": LICENSE_PRODUCT["license_version"],
            "eula_version": LICENSE_PRODUCT["eula_version"],
            "matrix_version": LICENSE_MATRIX_VERSION,
            "components": LICENSE_PRODUCT.get("components", []),
            "needs_acceptance": LICENSE_STORE.needs_acceptance(LICENSE_PRODUCT),
            "latest_acceptance": acceptance_payload(latest),
        }
    )


@app.post("/api/license/accept")
async def license_accept(request: Request) -> JSONResponse:
    """记录当前版本接受；版本变化后需重新调用。"""
    user = "local"
    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        try:
            payload = await request.json()
            user = str(payload.get("user") or user)[:64]
        except Exception:  # noqa: BLE001 - 非法 JSON 退回匿名本地用户
            user = "local"
    record = LICENSE_STORE.accept(LICENSE_PRODUCT, user=user)
    return JSONResponse({"accepted": True, "record": acceptance_payload(record)})


@app.get("/api/license/history")
def license_history() -> JSONResponse:
    return JSONResponse(
        {
            "product": LICENSE_PRODUCT["id"],
            "records": [acceptance_payload(item) for item in LICENSE_STORE.history(LICENSE_PRODUCT["id"])],
        }
    )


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


@app.get("/api/tasks")
def list_tasks(
    offset: int = 0,
    limit: int = 50,
    status: str | None = None,
    q: str | None = None,
) -> dict:
    """FAM-02：统一任务列表，分页/状态/关键词筛选。"""
    if offset < 0 or limit <= 0:
        raise HTTPException(status_code=400, detail="offset 必须 >= 0 且 limit > 0")
    return JOBS.list_page(offset=offset, limit=limit, status=status, query=q)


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


@app.get("/api/print/templates")
def print_templates() -> dict:
    """打印排版模板目录（IDP-06）：5 寸 / 6 寸 / A4 与 ICC 配置状态。"""
    return _print_templates_payload()


@app.post("/api/print/sheet", response_model=None)
async def print_sheet(request: Request) -> JSONResponse | Response:
    """把已完成任务的结果拼到指定打印模板；返回 PNG。"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    job_id = str(body.get("job_id", "")).strip()
    if not job_id:
        return _err(400, "INVALID_INPUT", "缺少 job_id")
    template_id = str(body.get("template", "photo-6")).strip() or "photo-6"
    try:
        template = _get_print_template(template_id)
    except ValueError as exc:
        return _err(400, "INVALID_TEMPLATE", str(exc))
    if not 150 <= template.dpi <= 1200:
        return _err(400, "INVALID_TEMPLATE", "模板 DPI 超出范围")

    job = JOBS.get(job_id)
    if job is None:
        return _err(404, "NOT_FOUND", "任务不存在或已过期清理")
    if job.status != "done":
        return _err(409, "NOT_DONE", f"任务尚未完成（当前 {job.status}）")

    raw_indexes = body.get("indexes")
    wanted: set[int] | None = None
    if raw_indexes is not None:
        if not isinstance(raw_indexes, list) or not all(
            isinstance(i, int) for i in raw_indexes
        ):
            return _err(400, "INVALID_INPUT", "indexes 必须是整数数组")
        wanted = set(raw_indexes)

    selected = [
        (i, r)
        for i, r in enumerate(job.results)
        if r.get("ok") and (wanted is None or i in wanted)
    ]
    if not selected:
        return _err(400, "NO_SUCCESS", "没有成功结果可排版")
    if wanted is not None and len(selected) != len(wanted):
        return _err(400, "INVALID_INDEX", "indexes 含失败或越界的结果序号")

    paths: list[Path] = []
    for _, result in selected:
        try:
            paths.append(JOBS.result_file(job, result))
        except FileNotFoundError:
            return _err(410, "RESULT_GONE", "结果文件已被清理，请重新生成")

    directory = JOBS.job_dir(job.id)
    directory.mkdir(parents=True, exist_ok=True)
    filename = f"idphoto_print_{template.id}_{len(paths)}.png"
    output = directory / filename
    try:
        _save_print_sheet(
            paths,
            template,
            output,
            icc_profile=_load_icc_profile(),
        )
    except ValueError as exc:
        return _err(400, "LAYOUT_FAILED", str(exc))
    except OSError as exc:
        return _err(500, "INTERNAL", f"排版写入失败: {exc}")

    return FileResponse(
        output,
        media_type="image/png",
        filename=filename,
        headers={"Cache-Control": "no-store"},
    )


async def _read_limited(file: UploadFile, limit: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        block = await file.read(UPLOAD_CHUNK_BYTES)
        if not block:
            break
        total += len(block)
        if total > limit:
            raise _UploadTooLarge(f"单个文件超过 {limit // (1024 * 1024)}MB 上限")
        chunks.append(block)
    return b"".join(chunks)


async def _spool_batch(files: list[UploadFile]) -> tuple[Path, list[tuple[str, Path]]]:
    """流式落盘到本次请求专属目录，边写边计数；任何超限立即中止并清理。"""
    SPOOL_ROOT.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix="batch-", dir=SPOOL_ROOT))
    entries: list[tuple[str, Path]] = []
    total = 0
    try:
        for index, file in enumerate(files):
            name = Path(file.filename or f"input_{index}").name
            destination = directory / f"{index:02d}_{name}"
            size = 0
            with open(destination, "wb") as out:
                while True:
                    block = await file.read(UPLOAD_CHUNK_BYTES)
                    if not block:
                        break
                    size += len(block)
                    total += len(block)
                    if size > MAX_FILE_BYTES:
                        raise _UploadTooLarge(f"「{name}」超过 20MB 单文件上限")
                    if total > MAX_BATCH_BYTES:
                        raise _UploadTooLarge("批量上传超过 120MB 上限")
                    out.write(block)
            if size == 0:
                raise InvalidInputError(f"「{name}」是空文件")
            entries.append((name, destination))
        return directory, entries
    except BaseException:
        shutil.rmtree(directory, ignore_errors=True)
        raise


@app.post("/api/detect", response_model=None)
async def detect(
    file: UploadFile = File(...),
    size_spec: str = Form("preset:一寸"),
    dpi: int = Form(300),
) -> JSONResponse | dict:
    """检测人脸并给出建议裁剪框；无脸/多脸/不可靠框时返回明确提示（不静默失败）。"""

    try:
        data = await _read_limited(file, MAX_FILE_BYTES)
    except _UploadTooLarge as exc:
        return _err(413, "PAYLOAD_TOO_LARGE", str(exc))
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
    rotate: int = Form(0),
    zoom: float = Form(1.0),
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
            size_spec, dpi, bg_color, format, mode, crop_rect, feather,
            rotate=rotate, zoom=zoom,
        )
    except IdPhotoError as exc:
        return _err(400, "INVALID_INPUT", str(exc))

    try:
        spool_dir, datas = await _spool_batch(files)
    except _UploadTooLarge as exc:
        return _err(413, "PAYLOAD_TOO_LARGE", str(exc))
    except IdPhotoError as exc:
        return _map_error(exc)

    job = JOBS.create(len(datas), params=dict(params))
    source_files = _store_job_sources(job.id, datas)
    JOBS.update(job.id, source_files=source_files)
    _start_job(job, datas, params, spool_dir=spool_dir, cleanup_spool=True)
    return {"job_id": job.id, "files": len(datas)}


def _store_job_sources(job_id: str, entries: list[tuple[str, Path]]) -> list[str]:
    """IDP-03：把原始上传复制进 job 目录，供同参数重跑；随任务 TTL 一起清理。"""
    directory = JOBS.job_dir(job_id) / "sources"
    directory.mkdir(parents=True, exist_ok=True)
    stored: list[str] = []
    for index, (name, source) in enumerate(entries):
        target = directory / f"{index:02d}_{Path(name).name}"
        shutil.copy2(source, target)
        stored.append(target.name)
    return stored


def _remove_if_exists(path: str) -> None:
    if os.path.exists(path):
        os.unlink(path)


def _start_job(
    job,
    entries: list[tuple[str, Path]],
    params: dict,
    *,
    spool_dir: Path | None,
    cleanup_spool: bool,
) -> None:
    async def _runner() -> None:
        loop = asyncio.get_running_loop()
        try:
            async with _RENDER_SLOTS:
                await asyncio.wait_for(
                    loop.run_in_executor(None, lambda: run_job(entries, params, job.id)),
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
        finally:
            if cleanup_spool and spool_dir is not None:
                shutil.rmtree(spool_dir, ignore_errors=True)

    asyncio.create_task(_runner())


@app.post("/api/jobs/{job_id}/rerun", response_model=None)
async def job_rerun(job_id: str) -> JSONResponse | dict:
    """IDP-03：用原任务参数与已保留的源文件重跑，生成新的 job_id。"""
    source = JOBS.get(job_id)
    if source is None:
        return _err(404, "NOT_FOUND", "任务不存在或已过期清理")
    if source.status in {"pending", "running"}:
        return _err(409, "CONFLICT", "任务尚未结束，不能重跑")
    if not source.source_files:
        return _err(409, "SOURCE_GONE", "原任务未保留源文件，无法重跑")
    entries: list[tuple[str, Path]] = []
    for stored in source.source_files:
        path = JOBS.job_dir(source.id) / "sources" / Path(stored).name
        if not path.is_file():
            return _err(410, "SOURCE_GONE", "原始上传文件已被清理，无法重跑")
        name = Path(stored).name.split("_", 1)[1] if "_" in Path(stored).name else Path(stored).name
        entries.append((name, path))
    job = JOBS.create(len(entries), params=dict(source.params or {}))
    stored_names = _store_job_sources(job.id, entries)
    JOBS.update(job.id, source_files=stored_names)
    _start_job(job, entries, dict(source.params or {}), spool_dir=None, cleanup_spool=False)
    return {"job_id": job.id, "files": len(entries), "rerun_of": source.id}


@app.get("/api/jobs/{job_id}", response_model=None)
def job_info(job_id: str) -> JSONResponse | dict:
    job = JOBS.get(job_id)
    if job is None:
        return _err(404, "NOT_FOUND", "任务不存在或已过期清理")
    payload = job.to_public()
    payload["queue_position"] = JOBS.queue_position(job_id)
    return payload


@app.post("/api/jobs/{job_id}/cancel", response_model=None)
def job_cancel(job_id: str) -> JSONResponse | dict:
    job = JOBS.get(job_id)
    if job is None:
        return _err(404, "NOT_FOUND", "任务不存在")
    if not JOBS.request_cancel(job_id):
        return _err(409, "CONFLICT", f"任务已处于 {job.status} 状态，无法取消")
    return {"job_id": job_id, "cancel_requested": True}


@app.get("/api/jobs/{job_id}/download", response_model=None)
def job_download(request: Request, job_id: str, index: int | None = None, inline: bool = False) -> JSONResponse | Response:
    """下载结果：不带 index 时单张直出、多张打包 ZIP；带 index 时按结果序号取单张。

    inline=True 只给页面内 fetch 用：不写 attachment，避免浏览器下载保护把 ZIP 响应拦成 204。
    """

    job = JOBS.get(job_id)
    if job is None:
        return _err(404, "NOT_FOUND", "任务不存在或已过期清理")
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
        try:
            return _file_response(request, job, r, index)
        except FileNotFoundError:
            return _err(410, "RESULT_GONE", "结果文件已被清理，请重新生成")

    ok_results = [(i, r) for i, r in enumerate(job.results) if r.get("ok")]
    if not ok_results:
        return _err(400, "NO_SUCCESS", "本任务没有成功结果可下载")
    if len(ok_results) == 1:
        try:
            return _file_response(request, job, ok_results[0][1], ok_results[0][0])
        except FileNotFoundError:
            return _err(410, "RESULT_GONE", "结果文件已被清理，请重新生成")

    headers = {"X-IDPhoto-Count": str(len(ok_results))}
    media = "application/octet-stream" if inline else "application/zip"
    if not inline:
        filename = _batch_zip_filename(len(ok_results), job.id)
        ascii_name = filename.encode("ascii", "ignore").decode("ascii") or (
            f"idphoto_batch_{len(ok_results)}.zip"
        )
        headers["Content-Disposition"] = (
            f"attachment; filename=\"{ascii_name}\"; "
            f"filename*=UTF-8''{quote(filename, safe='')}"
        )
    # ZIP 先流式落到任务目录，再交给 FileResponse 分块发送；不在内存里拼整包。
    directory = JOBS.job_dir(job.id)
    directory.mkdir(parents=True, exist_ok=True)
    descriptor, archive = tempfile.mkstemp(prefix="bundle-", suffix=".zip", dir=directory)
    os.close(descriptor)
    try:
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
            entries = _zip_entries([result for _, result in ok_results])
            for (arcname, _), (_, result) in zip(entries, ok_results):
                try:
                    path = JOBS.result_file(job, result)
                except FileNotFoundError:
                    continue
                zf.write(path, arcname=arcname)
        headers["Cache-Control"] = "no-store"
        return FileResponse(
            archive,
            media_type=media,
            headers=headers,
            background=BackgroundTask(_remove_if_exists, archive),
        )
    except BaseException:
        if os.path.exists(archive):
            os.unlink(archive)
        raise


@app.get("/api/jobs/{job_id}/thumb", response_model=None)
def job_thumb(job_id: str, index: int = 0) -> JSONResponse | Response:
    """结果内联预览：返回最长边 ≤160px 的 JPEG 缩略图。"""

    job = JOBS.get(job_id)
    if job is None:
        return _err(404, "NOT_FOUND", "任务不存在或已过期清理")
    if job.status != "done":
        return _err(409, "NOT_DONE", f"任务尚未完成（当前 {job.status}）")
    if index < 0 or index >= len(job.results):
        return _err(404, "NOT_FOUND", f"结果序号 {index} 不存在（共 {len(job.results)} 个）")
    r = job.results[index]
    if not r.get("ok"):
        return _err(409, "RESULT_FAILED", f"第 {index} 个文件处理失败，无缩略图")
    try:
        path = JOBS.result_file(job, r)
        data = make_thumbnail(path.read_bytes())
    except FileNotFoundError:
        return _err(410, "RESULT_GONE", "结果文件已被清理，请重新生成")
    except IdPhotoError as exc:
        return _map_error(exc)
    return Response(content=data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


def _file_response(request: Request, job, r: dict, index: int) -> Response:
    path = JOBS.result_file(job, r)
    ext = "png" if r.get("format", "png") == "png" else "jpg"
    media = "image/png" if ext == "png" else "image/jpeg"
    return ranged_file_response(
        request,
        path,
        media_type=media,
        filename=_safe_name(r, index),
        extra_headers={"X-IDPhoto-Format": ext},
    )
