"""测试公共夹具：合成人像（不依赖真实人像，也不需要模型权重）。"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def make_synthetic_portrait(width: int = 600, height: int = 800) -> Image.Image:
    """灰色纯色背景 + 深色头像剪影 + 肩部，用于裁剪/导出验证。"""

    img = Image.new("RGB", (width, height), (205, 205, 205))
    d = ImageDraw.Draw(img)
    d.ellipse([width * 0.30, height * 0.14, width * 0.70, height * 0.52], fill=(70, 70, 70))
    d.polygon(
        [(width * 0.18, height), (width * 0.22, height * 0.72),
         (width * 0.78, height * 0.72), (width * 0.82, height)],
        fill=(50, 50, 50),
    )
    return img


@pytest.fixture()
def synthetic_portrait() -> Image.Image:
    return make_synthetic_portrait()


@pytest.fixture()
def synthetic_png_bytes(synthetic_portrait: Image.Image) -> bytes:
    import io

    buf = io.BytesIO()
    synthetic_portrait.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture()
def solid_rgba() -> tuple[Image.Image, np.ndarray]:
    """2×2 RGBA：左上/右下为不透明前景，其余全透明。"""

    fg = Image.new("RGBA", (2, 2))
    arr = np.zeros((2, 2, 4), dtype=np.uint8)
    arr[0, 0] = [10, 20, 30, 255]
    arr[1, 1] = [40, 50, 60, 255]
    alpha = np.array([[1.0, 0.0], [0.0, 1.0]], dtype=np.float32)
    return Image.fromarray(arr), alpha
