#!/usr/bin/env python3
"""IDPhoto-Mini 真实推理脚本（官方 MODNet ONNX + MTCNN/mtcnn-runtime）。

走项目既有流水线：人脸检测 → 裁剪 → MODNet 抠图 → 纯色换底（可选柔化）→
带 DPI 元数据导出 PNG/JPEG，并把耗时、alpha 统计、权重哈希等证据落盘。

用法：
    .venv\\Scripts\\python.exe scripts\\real_infer.py \
        --input results/real-<ts>/input.jpg --outdir results/real-<ts>

权重缺失时直接报错退出，绝不静默假成功。
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from idphoto.errors import IdPhotoError
from idphoto.imaging import (
    compute_crop_rect,
    composite_on_color,
    crop_with_padding,
    decode_image,
    export_image,
    fit_to_aspect,
)
from idphoto.models import MODNET_FILENAME, ModelManager
from idphoto.sizes import parse_size_spec


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _library_version(name: str) -> str:
    try:
        return importlib.metadata.version(name)
    except Exception:  # noqa: BLE001
        return "unknown"


def main() -> int:
    parser = argparse.ArgumentParser(description="IDPhoto-Mini 真实推理")
    parser.add_argument("--input", required=True, help="输入人像路径")
    parser.add_argument("--outdir", required=True, help="输出目录")
    parser.add_argument("--size", default="preset:一寸", help="尺寸预设，如 preset:一寸 / preset:二寸")
    parser.add_argument("--dpi", type=int, default=300)
    parser.add_argument("--bg", default="#ffffff", help="背景色十六进制")
    parser.add_argument("--feather", type=float, default=0.0, help="边缘柔化半径（像素）")
    args = parser.parse_args()

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    log_path = outdir / "inference.log"
    lines: list[str] = []

    def log(message: str) -> None:
        print(message, flush=True)
        lines.append(message)

    started = time.perf_counter()
    mgr = ModelManager()
    metrics: dict = {
        "argv": sys.argv[1:],
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "onnxruntime": _library_version("onnxruntime"),
        "mtcnn_runtime": _library_version("mtcnn-runtime"),
        "weights_file": MODNET_FILENAME,
    }

    log(f"[real_infer] 输入：{args.input}")
    if not mgr.ready:
        log(f"[real_infer] 权重缺失：{mgr.missing_weights()}，终止（不静默假成功）")
        log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return 3

    input_path = Path(args.input)
    input_bytes = input_path.read_bytes()
    metrics["input"] = {
        "path": str(input_path),
        "bytes": len(input_bytes),
        "sha256": hashlib.sha256(input_bytes).hexdigest(),
    }
    metrics["weight"] = {
        "path": str(mgr.modnet_path()),
        "bytes": mgr.modnet_path().stat().st_size,
        "sha256": sha256_file(mgr.modnet_path()),
    }

    size = parse_size_spec(args.size, args.dpi)
    metrics["params"] = {
        "size": args.size,
        "width_px": size.width_px,
        "height_px": size.height_px,
        "dpi": size.dpi,
        "source": size.source,
        "bg": args.bg,
        "feather": args.feather,
    }

    try:
        # 1) 解码校验
        t0 = time.perf_counter()
        img = decode_image(input_bytes, input_path.name)
        metrics["decode_seconds"] = round(time.perf_counter() - t0, 4)
        log(f"[real_infer] 图像 {img.width}x{img.height} mode={img.mode}")

        # 2) MTCNN 真实检测
        t0 = time.perf_counter()
        faces = mgr.detect_faces(img)
        metrics["detect_seconds"] = round(time.perf_counter() - t0, 4)
        metrics["faces"] = [
            {"box": [round(float(v), 2) for v in f["box"]], "landmarks": f["landmarks"]}
            for f in faces
        ]
        log(f"[real_infer] MTCNN 检出 {len(faces)} 张人脸：{metrics['faces']}")
        if len(faces) != 1:
            raise IdPhotoError(
                f"检测到 {len(faces)} 张人脸，无法自动制作证件照；请改用手动裁剪重试。"
            )

        # 3) 裁剪
        t0 = time.perf_counter()
        rect = compute_crop_rect(
            img.width, img.height, faces[0]["box"], (size.width_px, size.height_px)
        )
        crop_img, pad_meta = crop_with_padding(img, rect)
        if crop_img.size != (size.width_px, size.height_px):
            crop_img = fit_to_aspect(crop_img, (size.width_px, size.height_px))
        metrics["crop_seconds"] = round(time.perf_counter() - t0, 4)
        metrics["crop_rect"] = [round(float(v), 2) for v in rect]
        metrics["pad"] = pad_meta
        crop_img.save(outdir / "crop.png")

        # 4) MODNet 真实抠图
        t0 = time.perf_counter()
        alpha = mgr.matte(crop_img)
        metrics["matte_seconds"] = round(time.perf_counter() - t0, 4)
        metrics["alpha"] = {
            "shape": list(alpha.shape),
            "min": float(np.min(alpha)),
            "max": float(np.max(alpha)),
            "mean": float(np.mean(alpha)),
            "fg_ratio_gt_0.5": float(np.mean(alpha > 0.5)),
            "empty_ratio_eq_0": float(np.mean(alpha == 0.0)),
        }
        Image.fromarray((np.clip(alpha, 0, 1) * 255).astype(np.uint8)).save(outdir / "alpha.png")
        log(
            "[real_infer] MODNet alpha "
            f"shape={alpha.shape} min={metrics['alpha']['min']:.4f} "
            f"max={metrics['alpha']['max']:.4f} mean={metrics['alpha']['mean']:.4f}"
        )

        # 5) 换底 + 导出
        t0 = time.perf_counter()
        out = composite_on_color(crop_img.convert("RGB"), alpha, args.bg, args.feather)
        outputs: dict = {}
        for fmt, ext in (("png", "png"), ("jpeg", "jpg")):
            data = export_image(out, fmt, size.dpi)
            name = f"idphoto_{size.width_px}x{size.height_px}_{size.dpi}dpi.{ext}"
            (outdir / name).write_bytes(data)
            check = Image.open(outdir / name)
            outputs[fmt] = {
                "filename": name,
                "bytes": len(data),
                "width": check.width,
                "height": check.height,
                "dpi": check.info.get("dpi"),
            }
        metrics["export_seconds"] = round(time.perf_counter() - t0, 4)
        metrics["outputs"] = outputs
        log(f"[real_infer] 导出：{json.dumps(outputs, ensure_ascii=False)}")
    except IdPhotoError as exc:
        metrics["error"] = str(exc)
        log(f"[real_infer] 失败：{exc}")
        metrics["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        metrics["total_seconds"] = round(time.perf_counter() - started, 4)
        (outdir / "metrics.json").write_text(
            json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return 2

    metrics["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    metrics["total_seconds"] = round(time.perf_counter() - started, 4)
    (outdir / "metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log("[real_infer] 完成，退出码 0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
