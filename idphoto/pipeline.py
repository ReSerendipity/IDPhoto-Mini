"""渲染流水线：输入校验 → 人脸检测/手动裁剪 → 抠图 → 换底 → 带 DPI 导出。"""

from __future__ import annotations

import time
from collections.abc import Sequence
from pathlib import Path

from .errors import FaceDetectionError, IdPhotoError, InvalidInputError, JobCanceled
from .imaging import (
    assess_crop_rect,
    assess_face_quality,
    apply_crop_transform,
    compute_crop_rect,
    composite_on_color,
    crop_with_padding,
    decode_image,
    export_image,
    fit_to_aspect,
)
from .jobs import JOBS
from .models import ModelManager
from .sizes import normalize_hex, parse_size_spec

STAGES = ("验证输入", "人脸检测", "裁剪", "抠图", "背景替换", "导出")
MAX_BATCH_FILES = 20
MAX_TOTAL_RESULT_BYTES = 120 * 1024 * 1024
MAX_FEATHER = 20.0


def _check_cancel(job_id: str | None) -> None:
    if job_id and JOBS.is_canceled(job_id):
        raise JobCanceled("任务已被取消")


def _stage(job_id: str | None, name: str) -> None:
    if job_id:
        JOBS.update(job_id, stage=name)


def parse_manual_rect(
    rect, img_w: int, img_h: int, strict: bool = False
) -> tuple[float, float, float, float]:
    """把用户给出的 [x,y,w,h]（像素）收敛到图像范围内。

    strict=True 用于批量手动裁剪：框必须完整落在本图内，不做静默裁剪，
    否则不同尺寸的图片会得到位置错位的成品。
    """

    if not isinstance(rect, (list, tuple)) or len(rect) != 4:
        raise InvalidInputError("手动裁剪参数应为 [x,y,w,h]（像素）")
    try:
        x, y, w, h = (float(v) for v in rect)
    except (TypeError, ValueError) as exc:
        raise InvalidInputError("手动裁剪数值必须是数字") from exc
    if w <= 0 or h <= 0:
        raise InvalidInputError("手动裁剪的宽高必须为正")
    if strict and (x < 0 or y < 0 or x + w > img_w or y + h > img_h):
        raise InvalidInputError(
            f"手动裁剪框超出图像范围（{img_w}×{img_h}px）；批量手动模式要求各图与首图同尺寸，"
            "请改用自动模式或单张处理"
        )
    x = min(max(x, 0.0), float(img_w - 1))
    y = min(max(y, 0.0), float(img_h - 1))
    w = min(w, float(img_w) - x)
    h = min(h, float(img_h) - y)
    return (x, y, w, h)


def render_single(
    file_bytes: bytes,
    filename: str,
    params: dict,
    job_id: str | None = None,
    expected_source_size: tuple[int, int] | None = None,
) -> dict:
    """处理单个文件，返回结果字典（含 bytes）。"""

    size = parse_size_spec(params.get("size_spec", "preset:一寸"), params.get("dpi", 300))
    fmt = str(params.get("format", "png")).lower()
    if fmt == "jpg":
        fmt = "jpeg"
    bg = normalize_hex(params.get("bg_color", "#ffffff"))
    try:
        feather = float(params.get("feather", 0) or 0)
    except (TypeError, ValueError) as exc:
        raise InvalidInputError("边缘柔化半径必须是数字") from exc
    if not (0.0 <= feather <= MAX_FEATHER):
        raise InvalidInputError(f"边缘柔化半径需在 0-{MAX_FEATHER:g}px 之间")
    mode = str(params.get("mode", "auto"))
    if mode not in ("auto", "manual"):
        raise InvalidInputError("模式只能是 auto 或 manual")

    _stage(job_id, "验证输入")
    _check_cancel(job_id)
    img = decode_image(file_bytes, filename)
    if expected_source_size is not None and img.size != expected_source_size:
        raise InvalidInputError(
            f"{filename}：批量手动模式要求各图与首张成功图片同尺寸；"
            f"首张为 {expected_source_size[0]}×{expected_source_size[1]}px，"
            f"本张为 {img.width}×{img.height}px，请改用自动模式或单张处理"
        )

    if mode == "auto":
        _stage(job_id, "人脸检测")
        _check_cancel(job_id)
        faces = ModelManager().detect_faces(img)
        if len(faces) != 1:
            detail = "未检测到人脸" if not faces else f"检测到 {len(faces)} 张人脸"
            raise FaceDetectionError(
                f"{filename}：{detail}，无法自动制作证件照；"
                "请在预览图中改用「手动裁剪」圈出人像后重试。"
            )
        issues = assess_face_quality(
            faces[0]["box"], faces[0].get("landmarks"), img.width, img.height
        )
        if issues:
            raise FaceDetectionError(
                f"{filename}：人脸检测结果无法可靠自动构图（{'；'.join(issues)}）；"
                "请在预览图中改用「手动裁剪」圈出人像后重试。"
            )
        rect = compute_crop_rect(
            img.width, img.height, faces[0]["box"], (size.width_px, size.height_px)
        )
        crop_issues = assess_crop_rect(rect, img.width, img.height)
        if crop_issues:
            raise FaceDetectionError(
                f"{filename}：建议裁剪框超出图像范围（{'；'.join(crop_issues)}）；"
                "请在预览图中改用「手动裁剪」圈出人像后重试。"
            )
    else:
        rect = parse_manual_rect(
            params.get("crop_rect"),
            img.width,
            img.height,
            strict=bool(params.get("strict_manual_bounds")),
        )

    _stage(job_id, "裁剪")
    _check_cancel(job_id)
    crop_img, meta = crop_with_padding(img, rect)
    # IDP-05：手动裁剪后的视角调整；自动模式默认不旋转/缩放。
    crop_img = apply_crop_transform(
        crop_img,
        rotate=int(params.get("rotate", 0) or 0),
        zoom=float(params.get("zoom", 1.0) or 1.0),
    )
    if crop_img.size != (size.width_px, size.height_px):
        crop_img = fit_to_aspect(crop_img, (size.width_px, size.height_px))

    _stage(job_id, "抠图")
    _check_cancel(job_id)
    alpha = ModelManager().matte(crop_img)

    _stage(job_id, "背景替换")
    _check_cancel(job_id)
    out = composite_on_color(crop_img.convert("RGB"), alpha, bg, feather)

    _stage(job_id, "导出")
    _check_cancel(job_id)
    data = export_image(out, fmt, size.dpi)

    padded = any(meta[k] > 0 for k in ("pad_left", "pad_top", "pad_right", "pad_bottom"))
    return {
        "bytes": data,
        "width": out.width,
        "height": out.height,
        "dpi": size.dpi,
        "format": fmt,
        "padded": padded,
        "source": size.source,
        "source_size": img.size,
    }


def run_job(files: Sequence[tuple[str, bytes | Path]], params: dict, job_id: str) -> None:
    """批量任务执行体（在线程池里跑）；结果写盘，任务只留元数据。"""

    params = dict(params)
    if str(params.get("mode", "auto")) == "manual" and len(files) > 1:
        # 手动框是首图的像素坐标，批量时要求各图同尺寸；不做静默收敛。
        params["strict_manual_bounds"] = True

    JOBS.update(job_id, status="running", stage="排队")
    results: list[dict] = []
    total = 0
    expected_source_size: tuple[int, int] | None = None
    try:
        for index, (name, source) in enumerate(files):
            _check_cancel(job_id)
            render_params = dict(params)
            try:
                # 一次只把一张图读进内存；100 文件批量不再常驻几百 MB。
                data = source.read_bytes() if isinstance(source, Path) else source
                r = render_single(
                    data,
                    name,
                    render_params,
                    job_id,
                    expected_source_size=expected_source_size,
                )
                if expected_source_size is None and params.get("strict_manual_bounds"):
                    expected_source_size = r["source_size"]
                total += len(r["bytes"])
                if total > MAX_TOTAL_RESULT_BYTES:
                    raise InvalidInputError("批量结果超过 120MB 上限，请减少文件数量或改用单张处理")
                relative = JOBS.save_result(job_id, index, name, r["bytes"], r["format"])
                results.append(
                    {
                        "filename": name,
                        "ok": True,
                        "status": "ok",
                        "bytes_len": len(r["bytes"]),
                        "width": r["width"],
                        "height": r["height"],
                        "dpi": r["dpi"],
                        "format": r["format"],
                        "padded": r["padded"],
                        "source": r["source"],
                        "file": relative,
                    }
                )
            except IdPhotoError as exc:
                # 单个文件失败不影响本任务已成功的结果；失败原因逐条保留。
                results.append(
                    {"filename": name, "ok": False, "status": "failed", "error": str(exc)}
                )
        if JOBS.is_canceled(job_id):
            raise JobCanceled("任务已被取消")
        JOBS.update(job_id, status="done", results=results, stage="完成", finished_at=time.time())
    except JobCanceled:
        JOBS.update(job_id, status="canceled", finished_at=time.time())
    except IdPhotoError as exc:
        JOBS.update(
            job_id,
            status="error",
            error={"code": "PIPELINE", "message": str(exc)},
            finished_at=time.time(),
        )
