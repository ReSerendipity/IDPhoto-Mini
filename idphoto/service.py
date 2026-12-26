"""共用 service layer：HTTP 路由与 CLI 命令共用同一套业务规则。

这里只放无框架依赖的纯逻辑（解析/校验/盘查/命名），不与 FastAPI、argparse 耦合。
错误一律抛 `IdPhotoError` 子类，由调用方映射到 HTTP 状态码或 CLI 退出码。
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

from . import __version__
from .errors import FaceDetectionError, InvalidInputError
from .imaging import assess_crop_rect, assess_face_quality, compute_crop_rect, decode_image
from .models import ENGINE_DISPATCH, MODNET_FILENAME, ModelManager
from .paths import CONFIG_PATH, REPO_ROOT
from .sizes import (
    BACKGROUND_COLORS,
    MM_PRESETS,
    OFFICIAL_PRESETS_PX,
    TEMPLATES,
    normalize_hex,
    parse_size_spec,
)

MAX_BATCH_FILES = 20
MAX_FEATHER = 20.0


def presets_payload() -> dict[str, Any]:
    """与 /api/presets 完全一致的数据结构。"""
    return {
        "reference_dpi": TEMPLATES.reference_dpi,
        "sizes_px": [
            {
                "name": k,
                "width": v[0],
                "height": v[1],
                "physical_width_mm": round(v[0] / TEMPLATES.reference_dpi * 25.4, 2),
                "physical_height_mm": round(v[1] / TEMPLATES.reference_dpi * 25.4, 2),
            }
            for k, v in OFFICIAL_PRESETS_PX.items()
        ],
        "sizes_mm": [
            {"name": k, "width_mm": v[0], "height_mm": v[1]} for k, v in MM_PRESETS.items()
        ],
        "backgrounds": BACKGROUND_COLORS,
    }


def load_manifest() -> dict[str, Any]:
    """读取权重清单；配置缺失时返回空清单，不让服务/CLI 起不来。"""
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 配置缺失是可降级状态
        return {"models": [], "avoided": []}


def models_payload() -> dict[str, Any]:
    """模型盘查：清单 + 权重缺失 + 就绪状态。"""
    mgr = ModelManager()
    return {
        "version": __version__,
        "ready": mgr.ready,
        "missing_weights": mgr.missing_weights(),
        "weights_dir": str(mgr.weights_dir),
        "config_path": str(CONFIG_PATH),
        "manifest": load_manifest(),
        "engines": sorted(ENGINE_DISPATCH),
    }


def engines_payload() -> dict[str, Any]:
    """引擎分派表：注册表与权重状态同源，避免"注册了却调不通"。"""
    mgr = ModelManager()
    return {
        "engines": [
            {
                "name": name,
                "dispatch": method,
                "detail": ("MODNet ONNX " + MODNET_FILENAME) if name == "modnet" else "MTCNN (wheel 内置 ONNX)",
                "weight_present": name != "modnet" or not mgr.missing_weights(),
            }
            for name, method in ENGINE_DISPATCH.items()
        ],
        "missing_weights": mgr.missing_weights(),
    }


def detect_payload(data: bytes, filename: str, size_spec: str, dpi: int) -> dict[str, Any]:
    """人脸检测与构图建议；无脸/多脸/侧脸遮挡只返回提示，绝不静默给空框。"""
    img = decode_image(data, filename)
    size = parse_size_spec(size_spec, dpi)
    faces = ModelManager().detect_faces(img)
    payload: dict[str, Any] = {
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
            rect = compute_crop_rect(
                img.width, img.height, face["box"], (size.width_px, size.height_px)
            )
            crop_issues = assess_crop_rect(rect, img.width, img.height)
            if crop_issues:
                issues.extend(crop_issues)
                payload["quality"] = {"issues": issues}
                payload["message"] = (
                    "检测到 1 张人脸，但建议裁剪框超出图像范围："
                    + "；".join(crop_issues)
                    + "。请在预览中使用「手动裁剪」圈出人像区域。"
                )
            else:
                payload["crop_rect"] = rect
                payload["message"] = ""
    elif not faces:
        payload["message"] = "未检测到人脸，无法自动定位；请在预览中使用「手动裁剪」圈出人像区域。"
    else:
        payload["message"] = (
            f"检测到 {len(faces)} 张人脸，无法自动定位；"
            "请在预览中使用「手动裁剪」圈出人像区域。"
        )
    return payload


def validate_render_params(
    size_spec: str,
    dpi: int,
    bg_color: str,
    format: str,
    mode: str,
    crop_rect: str,
    feather: float,
    rotate: int = 0,
    zoom: float = 1.0,
) -> dict[str, Any]:
    """渲染参数前置校验：返回可直接交给 pipeline.run_job 的 params。"""
    fmt = str(format).strip().lower()
    if fmt not in ("png", "jpg", "jpeg"):
        raise InvalidInputError("导出格式仅支持 png 或 jpeg")
    if mode not in ("auto", "manual"):
        raise InvalidInputError("模式只能是 auto 或 manual")
    try:
        parse_size_spec(size_spec, dpi)
        normalize_hex(bg_color)
        feather_v = float(feather)
    except (InvalidInputError, TypeError, ValueError) as exc:
        raise InvalidInputError(f"渲染参数不合法：{exc}") from exc
    if not (0.0 <= feather_v <= MAX_FEATHER):
        raise InvalidInputError(f"边缘柔化半径需在 0-{MAX_FEATHER:g}px 之间")
    try:
        rotate_v = int(rotate or 0)
        zoom_v = float(zoom or 1.0)
    except (TypeError, ValueError) as exc:
        raise InvalidInputError("旋转角度与缩放倍数必须是数字") from exc
    if rotate_v % 90 != 0 or not 0 <= rotate_v < 360:
        raise InvalidInputError("旋转角度仅支持 0/90/180/270")
    if not (1.0 <= zoom_v <= 4.0):
        raise InvalidInputError("缩放倍数需在 1.0-4.0 之间")

    rect: Any = None
    if mode == "manual":
        try:
            rect = json.loads(crop_rect) if crop_rect.strip().startswith("[") else [
                float(v) for v in crop_rect.split(",")
            ]
        except Exception as exc:  # noqa: BLE001 - 统一为用法错误
            raise InvalidInputError("手动裁剪参数解析失败，应为 [x,y,w,h]") from exc
        if not isinstance(rect, list) or len(rect) != 4:
            raise InvalidInputError("手动裁剪参数应为 [x,y,w,h]（像素）")

    return {
        "size_spec": size_spec,
        "dpi": dpi,
        "bg_color": bg_color,
        "format": fmt,
        "mode": mode,
        "crop_rect": rect,
        "feather": feather_v,
        "rotate": rotate_v,
        "zoom": zoom_v,
    }


def check_face_result(payload: dict[str, Any]) -> None:
    """把「不可靠自动构图」前移为显式错误，CLI 映射为 NOT_READY(3)。"""
    if payload.get("crop_rect") is None and "message" in payload:
        raise FaceDetectionError(str(payload["message"]))


def safe_name(result: dict[str, Any], index: int) -> str:
    """沿用 HTTP 下载端点的命名规则，CLI 落盘与页面下载得到同样的文件名。"""
    stem = Path(str(result.get("filename", f"idphoto_{index}"))).stem or f"idphoto_{index}"
    ext = "png" if result.get("format", "png") == "png" else "jpg"
    return f"{stem}_{result.get('width')}x{result.get('height')}_{result.get('dpi')}dpi.{ext}"


def zip_entries(ok_results: list[dict[str, Any]]) -> list[tuple[str, Any]]:
    """生成 ZIP 条目名；同名文件自动加序号，避免互相覆盖。

    IDP-01 起结果只保留服务端文件引用，调用方按 `file` 从任务目录读取。
    """
    used: set[str] = set()
    entries: list[tuple[str, Any]] = []
    for i, result in enumerate(ok_results):
        name = safe_name(result, i)
        if name.lower() in used:
            stem, suffix = Path(name).stem, Path(name).suffix
            n = 2
            while f"{stem}_{n}{suffix}".lower() in used:
                n += 1
            name = f"{stem}_{n}{suffix}"
        used.add(name.lower())
        entries.append((name, result.get("file")))
    return entries


DEFAULT_BATCH_ZIP_TEMPLATE = "idphoto_batch_{count}.zip"


def batch_zip_filename(count: int, job_id: str = "", template: str | None = None) -> str:
    """批量 ZIP 文件名（IDP-07）。

    模板来自 ``IDPHOTO_BATCH_ZIP_NAME``，支持 ``{count}`` / ``{job_id}`` /
    ``{date}``。模板非法、缺键或清洗后为空时回退默认名；只取 basename，
    防止配置值带路径穿越；统一补 ``.zip`` 后缀。
    """
    raw = template if template is not None else os.environ.get(
        "IDPHOTO_BATCH_ZIP_NAME", DEFAULT_BATCH_ZIP_TEMPLATE
    )
    try:
        name = str(raw).format(count=count, job_id=job_id, date=time.strftime("%Y%m%d"))
    except (KeyError, IndexError, ValueError):
        name = DEFAULT_BATCH_ZIP_TEMPLATE.format(count=count)
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", str(name))
    name = Path(name).name.strip(" .")
    if not name:
        name = DEFAULT_BATCH_ZIP_TEMPLATE.format(count=count)
    elif not name.lower().endswith(".zip"):
        name += ".zip"
    if len(name) > 120:
        name = DEFAULT_BATCH_ZIP_TEMPLATE.format(count=count)
    return name


IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}


def discover_images(directory: str | Path) -> list[Path]:
    """批量输入：只取常见图片扩展名，按文件名排序（输出顺序可预期）。"""
    base = Path(directory)
    if not base.is_dir():
        raise InvalidInputError(f"批量输入必须是目录: {directory}")
    names = sorted(
        name
        for name in base.iterdir()
        if name.is_file() and name.suffix.lower() in IMAGE_EXTENSIONS
    )
    if not names:
        raise InvalidInputError(f"输入目录没有图片: {directory}")
    return names


def repo_root() -> Path:
    """供 CLI system 子命令展示代码根（不写入）。"""
    return REPO_ROOT
