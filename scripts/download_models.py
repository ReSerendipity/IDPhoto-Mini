#!/usr/bin/env python3
"""下载 IDPhoto-Mini 所需模型权重到 weights/ 目录。

默认从魔搭公开仓 ReSerendipity/IDPhoto-Mini-Models 下载官方 MODNet ONNX
（Apache-2.0），失败时回退 GitHub release 与 swanhub 镜像。不下载
hivision_modnet（上游未单独明示权重许可）。本脚本仅在用户主动执行时运行。
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import urllib.request
from pathlib import Path
from typing import TypedDict


class ModelSpec(TypedDict):
    url: str
    filename: str
    size_mb: float
    bytes: int
    sha256: str
    license: str


REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DEST = REPO_ROOT / "weights"

MODELS: dict[str, ModelSpec] = {
    "modnet_photographic_portrait_matting": {
        "url": "https://modelscope.cn/models/ReSerendipity/IDPhoto-Mini-Models/resolve/master/modnet_photographic_portrait_matting.onnx",
        "filename": "modnet_photographic_portrait_matting.onnx",
        "size_mb": 24.7,
        "bytes": 25888640,
        "sha256": "07c308cf0fc7e6e8b2065a12ed7fc07e1de8febb7dc7839d7b7f15dd66584df9",
        "license": "Apache-2.0",
    }
}

# 魔搭不可用时的回退顺序：GitHub 官方 release → swanhub 镜像（需按文件名自取）。
FALLBACK_URLS: dict[str, list[str]] = {
    "modnet_photographic_portrait_matting.onnx": [
        "https://github.com/Zeyi-Lin/HivisionIDPhotos/releases/download/pretrained-model/modnet_photographic_portrait_matting.onnx",
    ]
}

MIRROR_HINT = (
    "魔搭与 GitHub 都不畅时，可用官方镜像：\n"
    "  https://swanhub.co/ZeYiLin/HivisionIDPhotos_models/tree/main\n"
    "下载后重命名为 modnet_photographic_portrait_matting.onnx 放入 weights/。"
)


def verify_model_file(path: Path, spec: ModelSpec) -> None:
    """硬校验字节数与 SHA256；任何不一致都拒绝替换正式权重。"""

    actual_bytes = path.stat().st_size
    if actual_bytes != spec["bytes"]:
        raise ValueError(
            f"模型字节数不匹配：expected={spec['bytes']} actual={actual_bytes}（{path.name}）"
        )
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    actual_sha = digest.hexdigest()
    if actual_sha.lower() != spec["sha256"].lower():
        raise ValueError(
            f"模型 SHA256 不匹配：expected={spec['sha256']} actual={actual_sha}（{path.name}）"
        )


def download(url: str, dest: Path, spec: ModelSpec) -> None:
    def progress(block: int, block_size: int, total: int) -> None:
        if total > 0:
            pct = min(100, block * block_size * 100 // total)
            print(f"\r  下载中 {pct}%", end="", flush=True)

    tmp = dest.with_suffix(dest.suffix + ".part")
    try:
        urllib.request.urlretrieve(url, tmp, reporthook=progress)
        print()
        verify_model_file(tmp, spec)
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
        urls = [item["url"], *FALLBACK_URLS.get(item["filename"], [])]
        last_exc: Exception | None = None
        for url in urls:
            try:
                if url != item["url"]:
                    print(f"[回退] {url}")
                download(url, target, item)
                size_mb = target.stat().st_size / 1024 / 1024
                print(f"[完成] {target} ({size_mb:.1f}MB)")
                last_exc = None
                break
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                print(f"[失败] {url}：{exc}", file=sys.stderr)
        if last_exc is not None:
            failed = True
            print(MIRROR_HINT, file=sys.stderr)

    print("\n提示：权重不入库、不随安装包分发；许可与来源见 docs/MODELS.md。")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
