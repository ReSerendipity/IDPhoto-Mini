#!/usr/bin/env python3
"""下载 IDPhoto-Mini 所需模型权重到 weights/ 目录。

默认只下载官方 MODNet ONNX（Apache-2.0）。不下载 hivision_modnet
（上游未单独明示权重许可）。本脚本仅在用户主动执行时运行。
"""

from __future__ import annotations

import argparse
import sys
import urllib.request
from pathlib import Path
from typing import TypedDict


class ModelSpec(TypedDict):
    url: str
    filename: str
    size_mb: float
    license: str


REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DEST = REPO_ROOT / "weights"

MODELS: dict[str, ModelSpec] = {
    "modnet_photographic_portrait_matting": {
        "url": "https://github.com/Zeyi-Lin/HivisionIDPhotos/releases/download/pretrained-model/modnet_photographic_portrait_matting.onnx",
        "filename": "modnet_photographic_portrait_matting.onnx",
        "size_mb": 24.7,
        "license": "Apache-2.0",
    }
}

MIRROR_HINT = (
    "若 GitHub 下载不畅，可改用官方 README 给出的镜像：\n"
    "  https://swanhub.co/ZeYiLin/HivisionIDPhotos_models/tree/main\n"
    "下载后重命名为 modnet_photographic_portrait_matting.onnx 放入 weights/。"
)


def download(url: str, dest: Path) -> None:
    def progress(block: int, block_size: int, total: int) -> None:
        if total > 0:
            pct = min(100, block * block_size * 100 // total)
            print(f"\r  下载中 {pct}%", end="", flush=True)

    tmp = dest.with_suffix(dest.suffix + ".part")
    try:
        urllib.request.urlretrieve(url, tmp, reporthook=progress)
        print()
        tmp.replace(dest)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description="下载 IDPhoto-Mini 模型权重")
    parser.add_argument("--model", default="all", choices=["all", *MODELS.keys()])
    parser.add_argument("--dest", default=str(DEFAULT_DEST))
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    dest = Path(args.dest)
    dest.mkdir(parents=True, exist_ok=True)
    targets = list(MODELS.values()) if args.model == "all" else [MODELS[args.model]]

    failed = False
    for item in targets:
        target = dest / item["filename"]
        if target.exists() and not args.force:
            print(f"[跳过] {target} 已存在（--force 覆盖）")
            continue
        print(f"[下载] {item['url']}\n       许可：{item['license']}，约 {item['size_mb']}MB")
        try:
            download(item["url"], target)
            size_mb = target.stat().st_size / 1024 / 1024
            print(f"[完成] {target} ({size_mb:.1f}MB)")
        except Exception as exc:  # noqa: BLE001
            failed = True
            print(f"[失败] {exc}\n{MIRROR_HINT}", file=sys.stderr)

    print("\n提示：权重不入库、不随安装包分发；许可与来源见 docs/MODELS.md。")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
