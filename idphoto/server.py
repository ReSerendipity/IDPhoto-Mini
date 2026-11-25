"""IDPhoto-Mini 本地 Web 工作台（FastAPI，默认只监听 127.0.0.1）。"""

from __future__ import annotations

import asyncio
import io
import json
import os
import time
import zipfile
from pathlib import Path

from fastapi import FastAPI, File, Form, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response

from . import __version__
from .errors import (
    FaceDetectionError,
    IdPhotoError,
    InvalidInputError,
    JobCanceled,
    ModelNotReadyError,
)
from .imaging import assess_face_quality, compute_crop_rect, decode_image, make_thumbnail
from .jobs import JOBS
from .models import ModelManager
from .paths import REPO_ROOT, ensure_data_dir
from .pipeline import MAX_BATCH_FILES, MAX_FEATHER, run_job
from .sizes import BACKGROUND_COLORS, MM_PRESETS, OFFICIAL_PRESETS_PX, normalize_hex, parse_size_spec

STATIC_DIR = REPO_ROOT / "static"
CONFIG_PATH = REPO_ROOT / "config" / "models.json"
JOB_TIMEOUT = float(os.environ.get("IDPHOTO_JOB_TIMEOUT", "120"))

app = FastAPI(title="IDPhoto-Mini", version=__version__, docs_url=None, redoc_url=None)


def _load_manifest() -> dict:
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 配置缺失不应让服务起不来
        return {"models": [], "avoided": []}


MANIFEST = _load_manifest()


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
    return {
        "sizes_px": [{"name": k, "width": v[0], "height": v[1]} for k, v in OFFICIAL_PRESETS_PX.items()],
        "sizes_mm": [{"name": k, "width_mm": v[0], "height_mm": v[1]} for k, v in MM_PRESETS.items()],
        "backgrounds": BACKGROUND_COLORS,
    }


@app.post("/api/detect", response_model=None)
async def detect(
    file: UploadFile = File(...),
    size_spec: str = Form("preset:一寸"),
    dpi: int = Form(300),
) -> JSONResponse | dict:
    """检测人脸并给出建议裁剪框；无脸/多脸/不可靠框时返回明确提示（不静默失败）。"""

    data = await file.read()
    try:
        img = decode_image(data, file.filename or "输入文件")
        size = parse_size_spec(size_spec, dpi)
        faces = ModelManager().detect_faces(img)
        payload: dict = {
            "faces": len(faces),
            "image_size": [img.width, img.height],
            "target": {"width": size.width_px, "height": size.height_px, "dpi": size.dpi},
            "quality": {"issues": []},
        }
        if len(faces) == 1:
            face = faces[0]
            issues = assess_face_quality(face["box"], face.get("landmarks"), img.width, img.height)
            payload["face"] = face
            payload["quality"] = {"issues": issues}
            if issues:
                payload["message"] = (
                    "检测到 1 张人脸，但无法可靠自动构图：" + "；".join(issues)
                    + "。请在预览中使用「手动裁剪」圈出人像区域。"
                )
            else:
                payload["crop_rect"] = compute_crop_rect(
                    img.width, img.height, face["box"], (size.width_px, size.height_px)
                )
                payload["message"] = ""
        elif not faces:
            payload["message"] = (
                "未检测到人脸，无法自动定位；请在预览中使用「手动裁剪」圈出人像区域。"
            )
        else:
            payload["message"] = (
                f"检测到 {len(faces)} 张人脸，无法自动定位；"
                "请在预览中使用「手动裁剪」圈出人像区域。"
            )
        return payload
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

    # 渲染参数前置校验：参数错误直接 400，避免每个文件重复失败。
    fmt = str(format).strip().lower()
    if fmt not in ("png", "jpg", "jpeg"):
        return _err(400, "INVALID_INPUT", "导出格式仅支持 png 或 jpeg")
    if mode not in ("auto", "manual"):
        return _err(400, "INVALID_INPUT", "模式只能是 auto 或 manual")
    try:
        parse_size_spec(size_spec, dpi)
        normalize_hex(bg_color)
        feather_v = float(feather)
    except (IdPhotoError, TypeError, ValueError) as exc:
        return _err(400, "INVALID_INPUT", f"渲染参数不合法：{exc}")
    if not (0.0 <= feather_v <= MAX_FEATHER):
        return _err(400, "INVALID_INPUT", f"边缘柔化半径需在 0-{MAX_FEATHER:g}px 之间")

    rect = None
    if mode == "manual":
        try:
            rect = json.loads(crop_rect) if crop_rect.strip().startswith("[") else [
                float(v) for v in crop_rect.split(",")
            ]
        except Exception:  # noqa: BLE001
            return _err(400, "INVALID_INPUT", "手动裁剪参数解析失败，应为 [x,y,w,h]")

    params = {
        "size_spec": size_spec,
        "dpi": dpi,
        "bg_color": bg_color,
        "format": fmt,
        "mode": mode,
        "crop_rect": rect,
        "feather": feather_v,
    }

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


def _zip_entries(ok_results: list[dict]) -> list[tuple[str, bytes]]:
    """生成 ZIP 条目名；同名文件自动加序号，避免互相覆盖。"""

    used: set[str] = set()
    entries: list[tuple[str, bytes]] = []
    for i, r in enumerate(ok_results):
        name = _safe_name(r, i)
        if name.lower() in used:
            stem, suffix = Path(name).stem, Path(name).suffix
            n = 2
            while f"{stem}_{n}{suffix}".lower() in used:
                n += 1
            name = f"{stem}_{n}{suffix}"
        used.add(name.lower())
        entries.append((name, r["data"]))
    return entries


def _safe_name(r: dict, index: int) -> str:
    stem = Path(str(r.get("filename", f"idphoto_{index}"))).stem or f"idphoto_{index}"
    ext = "png" if r.get("format", "png") == "png" else "jpg"
    return f"{stem}_{r.get('width')}x{r.get('height')}_{r.get('dpi')}dpi.{ext}"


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
