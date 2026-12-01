"""按需加载的模型适配层。

- 权重不入库、不随包分发；缺失时对外明确 NOT_READY，绝不静默假成功。
- 首版只使用：官方 MODNet ONNX（Apache-2.0）+ MTCNN（mtcnn-runtime，Apache-2.0）。
- 禁止使用许可未单独明示的 hivision_modnet 权重。
"""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path

import numpy as np
from PIL import Image

from .errors import FaceDetectionError, InvalidInputError, ModelNotReadyError, ModelRuntimeError
from .paths import WEIGHTS_DIR

MODNET_FILENAME = "modnet_photographic_portrait_matting.onnx"
MODNET_INPUT_SIZE = 512
MAX_DETECTION_SIDE = 512
MIN_FACE_SCORE = 0.9

logger = logging.getLogger("idphoto.models")

# 引擎分派表：注册表、CLI choices、权重检查与这里的 loader 必须同源。
# "注册了却调不通"的头号原因是分派表漏注册，故把所有可加载引擎集中在此。
ENGINE_DISPATCH: dict[str, str] = {
    "modnet": "_get_session",
    "mtcnn": "_get_detector",
}


class ModelManager:
    """进程内单例：负责权重检查与惰性加载。"""

    _instance: "ModelManager | None" = None
    _singleton_lock = threading.Lock()

    def __new__(cls) -> "ModelManager":
        with cls._singleton_lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                # 用非双下划线前缀的标志，避免名称改写与字符串 getattr 不一致。
                cls._instance._init_done = False
        return cls._instance

    def __init__(self) -> None:
        if getattr(self, "_init_done", False):
            return
        self._lock = threading.RLock()
        self._session = None
        self._detector = None
        self._init_done = True

    # ------------------------------------------------------------------ 状态
    @property
    def weights_dir(self) -> Path:
        return WEIGHTS_DIR

    def modnet_path(self) -> Path:
        return WEIGHTS_DIR / MODNET_FILENAME

    def missing_weights(self) -> list[str]:
        missing = []
        if not self.modnet_path().is_file():
            missing.append(MODNET_FILENAME)
        return missing

    @property
    def ready(self) -> bool:
        return not self.missing_weights()

    def ensure_ready(self) -> None:
        missing = self.missing_weights()
        if missing:
            raise ModelNotReadyError(
                "NOT_READY：模型权重缺失 "
                + "、".join(missing)
                + "。请运行 scripts/download_models.py 或按 README 说明放入 weights/ 目录。"
            )

    def load_engine(self, name: str) -> str:
        """按分派表预加载引擎；未知引擎明确报错，不静默回退默认。"""
        method = ENGINE_DISPATCH.get(name)
        if method is None:
            raise InvalidInputError(
                f"未知引擎 {name!r}；可用引擎：{', '.join(sorted(ENGINE_DISPATCH))}"
            )
        self.ensure_ready()
        getattr(self, method)()
        return name

    # ------------------------------------------------------------- MODNet 抠图
    def _get_session(self):
        if self._session is None:
            try:
                import onnxruntime as ort
            except Exception as exc:  # noqa: BLE001
                raise ModelNotReadyError(f"NOT_READY：onnxruntime 不可用（{exc}）") from exc
            path = str(self.modnet_path())
            options = ort.SessionOptions()
            threads = os.environ.get("IDPHOTO_THREADS", "").strip()
            if threads.isdigit() and int(threads) > 0:
                options.intra_op_num_threads = int(threads)
            logger.info("自动加载 MODNet 会话：%s", path)
            try:
                self._session = ort.InferenceSession(
                    path, sess_options=options, providers=["CPUExecutionProvider"]
                )
            except Exception as exc:  # noqa: BLE001
                raise ModelNotReadyError(f"NOT_READY：MODNet 权重无法加载（{exc}）") from exc
        return self._session

    def matte(self, image: Image.Image) -> np.ndarray:
        """返回与原图同尺寸的 float32 alpha 掩码，范围 [0,1]。"""

        self.ensure_ready()
        src = image.convert("RGB")
        w, h = src.size
        small = src.resize((MODNET_INPUT_SIZE, MODNET_INPUT_SIZE), Image.Resampling.BILINEAR)
        arr = np.asarray(small, dtype=np.float32) / 255.0
        arr = (arr - 0.5) / 0.5
        arr = arr.transpose(2, 0, 1)[None, ...].astype(np.float32)
        session = self._get_session()
        try:
            with self._lock:
                outputs = session.run(None, {session.get_inputs()[0].name: arr})
        except Exception as exc:  # noqa: BLE001
            raise ModelRuntimeError(f"MODNet 推理失败：{exc}") from exc
        alpha = np.asarray(outputs[0], dtype=np.float32).squeeze()
        if alpha.ndim == 3 and alpha.shape[-1] == 1:
            alpha = alpha[..., 0]
        if alpha.ndim != 2:
            raise ModelRuntimeError(f"MODNet 输出形状异常：{alpha.shape}")
        alpha = np.clip(alpha, 0.0, 1.0)
        if alpha.shape != (h, w):
            alpha_img = Image.fromarray((alpha * 255).astype(np.uint8), mode="L").resize(
                (w, h), Image.Resampling.BILINEAR
            )
            alpha = np.asarray(alpha_img, dtype=np.float32) / 255.0
        return alpha

    # ------------------------------------------------------------- MTCNN 检测
    def _get_detector(self):
        if self._detector is None:
            try:
                from mtcnnruntime import MTCNN
            except Exception as exc:  # noqa: BLE001
                raise ModelNotReadyError(
                    f"NOT_READY：MTCNN 运行时（mtcnn-runtime）不可用（{exc}）"
                ) from exc
            logger.info("自动加载 MTCNN 检测器")
            try:
                self._detector = MTCNN()
            except Exception as exc:  # noqa: BLE001
                raise ModelNotReadyError(f"NOT_READY：MTCNN 初始化失败（{exc}）") from exc
        return self._detector

    def detect_faces(self, image: Image.Image) -> list[dict]:
        """返回 [{'box': [x1,y1,x2,y2], 'score': float, 'landmarks': ...}, ...]。

        仅缩小长边超过 512px 的检测输入；检测框与关键点始终还原到原图坐标。
        """

        self.ensure_ready()
        detector = self._get_detector()
        rgb_image = image.convert("RGB")
        scale = 1.0
        if max(rgb_image.size) > MAX_DETECTION_SIDE:
            scale = MAX_DETECTION_SIDE / max(rgb_image.size)
            source_w, source_h = rgb_image.size
            detection_size = (
                max(1, int(round(source_w * scale))),
                max(1, int(round(source_h * scale))),
            )
            rgb_image = rgb_image.resize(detection_size, Image.Resampling.BILINEAR)
        # mtcnn-runtime 的 detect() 按 BGR 输入约定内部转 RGB；此处显式转换，
        # 避免把 RGB 数组当作 BGR 送入而错换通道。
        rgb = np.asarray(rgb_image, dtype=np.uint8)
        arr = rgb[:, :, ::-1].copy()
        try:
            with self._lock:
                boxes, landmarks = detector.detect(arr)
        except ValueError as exc:
            # mtcnn-runtime 的空检测会在内部 concatenate 空数组，等同无脸。
            if "need at least one array to concatenate" not in str(exc):
                raise FaceDetectionError(f"人脸检测运行失败：{exc}") from exc
            return []
        except Exception as exc:  # noqa: BLE001
            raise FaceDetectionError(f"人脸检测运行失败：{exc}") from exc

        faces: list[dict] = []
        if boxes is None:
            return faces
        rows = np.asarray(boxes, dtype=float)
        if rows.size == 0:
            return faces
        if rows.ndim == 1:
            rows = rows.reshape(1, -1)
        restore = 1.0 / scale
        for idx in range(rows.shape[0]):
            vals = rows[idx].reshape(-1)
            if len(vals) < 5:
                continue
            if not np.isfinite(vals[:5]).all():
                continue
            score = float(vals[4])
            if score < MIN_FACE_SCORE:
                continue
            x1, y1, x2, y2 = (float(v) * restore for v in vals[:4])
            if x2 <= x1 or y2 <= y1:
                continue
            lm = None
            if landmarks is not None and idx < len(landmarks):
                vals_lm = np.asarray(landmarks[idx], dtype=float).reshape(-1)
                # mtcnn-runtime 的 Nx10 布局为 x1..x5,y1..y5，不是交错的 (x,y) 对。
                if vals_lm.size == 10:
                    xs, ys = vals_lm[:5], vals_lm[5:10]
                    lm = [[float(x) * restore, float(y) * restore] for x, y in zip(xs, ys)]
            faces.append({"box": [x1, y1, x2, y2], "score": score, "landmarks": lm})
        return faces
