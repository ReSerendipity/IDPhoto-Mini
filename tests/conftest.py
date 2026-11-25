"""测试公共夹具：合成人像（不依赖真实人像，也不需要模型权重）。"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 600×800 合成图上的一张小脸：比例正常、留边、带 5 点关键点。
GOOD_FACE = {
    "box": [180.0, 112.0, 420.0, 416.0],
    "landmarks": [[236.0, 180.0], [364.0, 180.0], [300.0, 236.0], [250.0, 300.0], [350.0, 300.0]],
}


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


def ellipse_alpha(width: int, height: int) -> np.ndarray:
    """中心椭圆为前景、四角为背景的硬边掩码，用于验证换底色与柔化。"""

    yy, xx = np.mgrid[0:height, 0:width]
    cx, cy = width / 2.0, height * 0.42
    rx, ry = max(1.0, width * 0.24), max(1.0, height * 0.30)
    return (((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2 <= 1).astype(np.float32)


@pytest.fixture()
def fake_model(monkeypatch):
    """替换 ModelManager 的检测/抠图/就绪判断，测试全程不加载任何权重。"""

    from idphoto.models import ModelManager

    ctl = SimpleNamespace(faces=[dict(GOOD_FACE)], alpha_mode="ellipse",
                          detect_calls=[], matte_calls=[])

    def _detect(self, image):
        ctl.detect_calls.append(image.size)
        return [dict(face) for face in ctl.faces]

    def _matte(self, image):
        ctl.matte_calls.append(image.size)
        w, h = image.size
        if ctl.alpha_mode == "opaque":
            return np.ones((h, w), dtype=np.float32)
        if ctl.alpha_mode == "gradient":
            return np.tile(np.linspace(0.0, 1.0, w, dtype=np.float32), (h, 1))
        return ellipse_alpha(w, h)

    monkeypatch.setattr(ModelManager, "missing_weights", lambda self: [])
    monkeypatch.setattr(ModelManager, "ensure_ready", lambda self: None)
    monkeypatch.setattr(ModelManager, "ready", property(lambda self: True))
    monkeypatch.setattr(ModelManager, "detect_faces", _detect)
    monkeypatch.setattr(ModelManager, "matte", _matte)
    return ctl
