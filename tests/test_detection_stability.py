"""多分辨率 MTCNN 输入、坐标还原、置信度过滤与多脸保留。"""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from idphoto.models import MAX_DETECTION_SIDE, MIN_FACE_SCORE, ModelManager


class FakeDetector:
    def __init__(self, boxes, landmarks=None) -> None:
        self.boxes = np.asarray(boxes, dtype=float)
        self.landmarks = landmarks
        self.input_sizes: list[tuple[int, int]] = []

    def detect(self, image):
        self.input_sizes.append((image.shape[1], image.shape[0]))
        return self.boxes, self.landmarks


def manager_with(monkeypatch: pytest.MonkeyPatch, detector: FakeDetector) -> ModelManager:
    manager = ModelManager()
    monkeypatch.setattr(manager, "ensure_ready", lambda: None)
    monkeypatch.setattr(manager, "_get_detector", lambda: detector)
    return manager


def test_large_image_is_downscaled_and_coordinates_restored(monkeypatch):
    boxes = [[100.0, 50.0, 200.0, 250.0, 0.95]]
    landmarks = [[[120.0, 180.0, 150.0, 130.0, 170.0,
                   90.0, 90.0, 120.0, 160.0, 160.0]]]
    detector = FakeDetector(boxes, landmarks)
    manager = manager_with(monkeypatch, detector)

    faces = manager.detect_faces(Image.new("RGB", (1024, 600)))

    assert MAX_DETECTION_SIDE == 512
    assert detector.input_sizes == [(512, 300)]
    assert len(faces) == 1
    assert faces[0]["box"] == pytest.approx([200.0, 100.0, 400.0, 500.0])
    assert np.asarray(faces[0]["landmarks"]) == pytest.approx(np.asarray([
        [240.0, 180.0], [360.0, 180.0], [300.0, 240.0],
        [260.0, 320.0], [340.0, 320.0],
    ]))
    assert faces[0]["score"] == pytest.approx(0.95)


def test_low_scores_are_filtered_without_discarding_other_faces(monkeypatch):
    detector = FakeDetector([
        [10.0, 10.0, 50.0, 80.0, MIN_FACE_SCORE - 0.01],
        [60.0, 10.0, 110.0, 80.0, MIN_FACE_SCORE],
        [120.0, 10.0, 170.0, 80.0, 0.99],
    ])
    faces = manager_with(monkeypatch, detector).detect_faces(Image.new("RGB", (200, 100)))

    assert [face["score"] for face in faces] == [MIN_FACE_SCORE, 0.99]
    assert [face["box"][0] for face in faces] == [60.0, 120.0]


def test_small_image_is_not_upscaled_and_normal_multi_face_is_preserved(monkeypatch):
    detector = FakeDetector([
        [10.0, 10.0, 50.0, 80.0, 0.95],
        [60.0, 10.0, 110.0, 80.0, 0.96],
    ])
    faces = manager_with(monkeypatch, detector).detect_faces(Image.new("RGB", (200, 100)))

    assert detector.input_sizes == [(200, 100)]
    assert len(faces) == 2
