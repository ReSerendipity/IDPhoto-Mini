"""人脸边界：多脸、无脸、大角度侧脸、遮挡/裁切。

检测结果由 mock 提供，验证“明确提示 + 手动裁剪兜底”，不允许自动模式伪造成品。
"""

from __future__ import annotations

import io
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from idphoto.errors import FaceDetectionError, InvalidInputError
from idphoto.imaging import assess_crop_rect, assess_face_quality, compute_crop_rect
from idphoto.models import ModelManager
from idphoto.pipeline import render_single
from idphoto.server import app

from tests.conftest import GOOD_FACE, make_synthetic_portrait

NARROW_FACE = {"box": [260.0, 120.0, 340.0, 500.0], "landmarks": GOOD_FACE["landmarks"]}
WIDE_FACE = {"box": [120.0, 150.0, 560.0, 380.0], "landmarks": GOOD_FACE["landmarks"]}
TINY_FACE = {"box": [290.0, 300.0, 310.0, 330.0], "landmarks": GOOD_FACE["landmarks"]}
CLIPPED_FACE = {"box": [-20.0, 112.0, 220.0, 416.0], "landmarks": GOOD_FACE["landmarks"]}
OCCLUDED_FACE = {"box": GOOD_FACE["box"], "landmarks": None}
TILTED_LANDMARKS = [[236.0, 180.0], [364.0, 280.0], [300.0, 236.0],
                    [250.0, 300.0], [350.0, 300.0]]
TILTED_FACE = {"box": GOOD_FACE["box"], "landmarks": TILTED_LANDMARKS}
TOP_MARGIN_FACE = {"box": [100.0, 96.0, 500.0, 667.4285714285714],
                   "landmarks": GOOD_FACE["landmarks"]}
SECOND_FACE = {"box": [40.0, 112.0, 220.0, 300.0], "landmarks": GOOD_FACE["landmarks"]}


def portrait_png(width: int = 600, height: int = 800) -> bytes:
    buf = io.BytesIO()
    make_synthetic_portrait(width, height).save(buf, format="PNG")
    return buf.getvalue()


def post_detect(client: TestClient, ctl, faces, data: dict | None = None) -> dict:
    ctl.faces = faces
    resp = client.post(
        "/api/detect",
        files={"file": ("t.png", portrait_png(), "image/png")},
        data=data or {"size_spec": "preset:一寸", "dpi": "300"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def wait_job(client: TestClient, job_id: str, timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        payload = client.get(f"/api/jobs/{job_id}").json()
        if payload.get("status") not in ("pending", "running"):
            return payload
        time.sleep(0.05)
    raise AssertionError(f"任务未在 {timeout}s 内结束：{job_id}")


def render(client: TestClient, ctl, faces, data: dict) -> dict:
    ctl.faces = faces
    resp = client.post(
        "/api/render",
        files={"files": ("t.png", portrait_png(), "image/png")},
        data=data,
    )
    assert resp.status_code == 200, resp.text
    return wait_job(client, resp.json()["job_id"])


AUTO = {"size_spec": "preset:一寸", "dpi": "300", "bg_color": "#ffffff",
        "format": "png", "mode": "auto", "feather": "0"}
MANUAL = {**AUTO, "mode": "manual", "crop_rect": "150,120,300,400"}


# ---------------------------------------------------------------- 几何判定
@pytest.mark.parametrize("face,needle", [
    (NARROW_FACE, "过窄"),
    (WIDE_FACE, "过宽"),
    (TINY_FACE, "过小"),
    (CLIPPED_FACE, "贴边"),
    (OCCLUDED_FACE, "关键点"),
])
def test_assess_face_quality_flags(face, needle):
    issues = assess_face_quality(face["box"], face["landmarks"], 600, 800)
    assert any(needle in issue for issue in issues), issues


def test_assess_face_quality_accepts_normal_face():
    assert assess_face_quality(GOOD_FACE["box"], GOOD_FACE["landmarks"], 600, 800) == []


def test_assess_face_quality_rejects_tilted_eye_line():
    landmarks = [list(point) for point in GOOD_FACE["landmarks"]]
    landmarks[1][1] += 100.0
    issues = assess_face_quality(GOOD_FACE["box"], landmarks, 600, 800)
    assert "人脸倾斜角度过大" in issues


def test_assess_face_quality_rejects_nonfinite_landmarks():
    landmarks = [list(point) for point in GOOD_FACE["landmarks"]]
    landmarks[2][1] = float("inf")
    issues = assess_face_quality(GOOD_FACE["box"], landmarks, 600, 800)
    assert any("非有限" in issue for issue in issues)


@pytest.mark.parametrize("rect,needle", [
    ([0.0, 0.0, 0.0, 100.0], "宽高必须为正"),
    ([0.0, 0.0, float("nan"), 100.0], "非有限"),
    ([-2.0, 0.0, 100.0, 100.0], "左边越界"),
    ([0.0, -104.0, 300.0, 400.0], "头顶余量不足"),
    ([500.0, 0.0, 200.0, 100.0], "右边越界"),
    ([0.0, 700.0, 100.0, 200.0], "下边越界"),
])
def test_assess_crop_rect_flags_invalid_geometry(rect, needle):
    assert any(needle in issue for issue in assess_crop_rect(rect, 600, 800))


def test_assess_crop_rect_accepts_normal_rect_and_tolerance():
    assert assess_crop_rect([0.0, 0.0, 600.0, 800.0], 600, 800) == []
    assert assess_crop_rect([-0.5, 0.0, 600.5, 800.0], 600, 800) == []


def test_assess_face_quality_rejects_invalid_box():
    assert assess_face_quality([10, 10, 10, 100], None, 600, 800) == ["人脸框尺寸无效"]


def test_detect_faces_maps_empty_numpy_failure_to_no_faces(monkeypatch):
    class EmptyDetector:
        def detect(self, image):
            raise ValueError("need at least one array to concatenate")

    manager = ModelManager()
    monkeypatch.setattr(manager, "ensure_ready", lambda: None)
    monkeypatch.setattr(manager, "_get_detector", lambda: EmptyDetector())

    assert manager.detect_faces(Image.new("RGB", (32, 32))) == []


def test_detect_faces_preserves_unexpected_value_errors(monkeypatch):
    class BrokenDetector:
        def detect(self, image):
            raise ValueError("unexpected detector failure")

    manager = ModelManager()
    monkeypatch.setattr(manager, "ensure_ready", lambda: None)
    monkeypatch.setattr(manager, "_get_detector", lambda: BrokenDetector())

    with pytest.raises(FaceDetectionError, match="unexpected detector failure"):
        manager.detect_faces(Image.new("RGB", (32, 32)))


# ---------------------------------------------------------------- 检测接口提示
def test_detect_no_face_reports_manual(fake_model):
    with TestClient(app, base_url="http://127.0.0.1") as client:
        body = post_detect(client, fake_model, [])
        assert body["faces"] == 0
        assert "crop_rect" not in body
        assert "未检测到人脸" in body["message"]
        assert "手动裁剪" in body["message"]


def test_detect_multi_face_reports_count(fake_model):
    with TestClient(app, base_url="http://127.0.0.1") as client:
        body = post_detect(client, fake_model, [GOOD_FACE, SECOND_FACE])
        assert body["faces"] == 2
        assert "crop_rect" not in body
        assert "2 张人脸" in body["message"]
        assert "手动裁剪" in body["message"]


def test_detect_profile_face_withholds_crop_rect(fake_model):
    with TestClient(app, base_url="http://127.0.0.1") as client:
        body = post_detect(client, fake_model, [WIDE_FACE])
        assert body["faces"] == 1
        assert body["face"]["box"] == WIDE_FACE["box"]
        assert "crop_rect" not in body
        assert body["quality"]["issues"]
        assert "无法可靠自动构图" in body["message"]
        assert "手动裁剪" in body["message"]


def test_detect_occluded_face_withholds_crop_rect(fake_model):
    with TestClient(app, base_url="http://127.0.0.1") as client:
        body = post_detect(client, fake_model, [OCCLUDED_FACE])
        assert "crop_rect" not in body
        assert any("关键点" in issue for issue in body["quality"]["issues"])
        assert "手动裁剪" in body["message"]


def test_detect_good_face_returns_crop_rect(fake_model):
    with TestClient(app, base_url="http://127.0.0.1") as client:
        body = post_detect(client, fake_model, [GOOD_FACE])
        assert body["faces"] == 1
        assert body["quality"]["issues"] == []
        assert body["message"] == ""
        left, top, w, h = body["crop_rect"]
        assert w / h == pytest.approx(295 / 413, rel=0.01)
        assert left + w / 2 == pytest.approx(300, abs=0.5)


def test_detect_withholds_crop_when_top_margin_would_be_minus_104(fake_model):
    rect = compute_crop_rect(600, 800, TOP_MARGIN_FACE["box"], (295, 413))
    assert rect[1] == pytest.approx(-104.0)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        body = post_detect(client, fake_model, [TOP_MARGIN_FACE])
        assert "crop_rect" not in body
        assert any("头顶余量不足" in issue for issue in body["quality"]["issues"])
        assert "手动裁剪" in body["message"]


def test_auto_render_rejects_crop_with_negative_top_margin(fake_model):
    fake_model.faces = [TOP_MARGIN_FACE]
    with pytest.raises(FaceDetectionError) as exc:
        render_single(portrait_png(), "p.png", AUTO)
    assert "头顶余量不足" in str(exc.value)
    assert "手动裁剪" in str(exc.value)
    assert fake_model.matte_calls == []


# ---------------------------------------------------------------- 自动模式拒绝
@pytest.mark.parametrize("faces,needle", [
    ([], "未检测到人脸"),
    ([GOOD_FACE, SECOND_FACE], "2 张人脸"),
    ([WIDE_FACE], "无法可靠自动构图"),
    ([TILTED_FACE], "人脸倾斜角度过大"),
    ([CLIPPED_FACE], "贴边"),
    ([OCCLUDED_FACE], "关键点"),
])
def test_auto_render_refuses_without_fake_success(fake_model, faces, needle):
    with TestClient(app, base_url="http://127.0.0.1") as client:
        job = render(client, fake_model, faces, AUTO)
        assert job["status"] == "done"
        assert job["ok_count"] == 0 and job["failed_count"] == 1
        assert job["results"][0]["status"] == "failed"
        assert needle in job["results"][0]["error"]
        assert "手动裁剪" in job["results"][0]["error"]
        # 未产出任何可下载结果，也没有进入抠图阶段
        assert client.get(f"/api/jobs/{job['job_id']}/download").status_code == 400
        assert client.get(f"/api/jobs/{job['job_id']}/thumb?index=0").status_code == 409
        assert fake_model.matte_calls == []


# ---------------------------------------------------------------- 手动裁剪兜底
@pytest.mark.parametrize("faces", [[], [GOOD_FACE, SECOND_FACE], [WIDE_FACE], [OCCLUDED_FACE]])
def test_manual_rect_makes_output_for_every_edge_case(fake_model, faces):
    with TestClient(app, base_url="http://127.0.0.1") as client:
        job = render(client, fake_model, faces, MANUAL)
        assert job["status"] == "done"
        assert job["ok_count"] == 1
        r = job["results"][0]
        assert (r["width"], r["height"], r["dpi"]) == (295, 413, 300)
        img = client.get(f"/api/jobs/{job['job_id']}/download")
        assert img.status_code == 200
        with Image.open(io.BytesIO(img.content)) as im:
            assert im.size == (295, 413)
        # 手动模式不调用人脸检测
        assert fake_model.detect_calls == []


def test_manual_rect_clamped_in_single_mode(fake_model):
    """单张手动裁剪沿用旧契约：越界部分收敛到图内，不报错。"""

    with TestClient(app, base_url="http://127.0.0.1") as client:
        job = render(client, fake_model, [], {**MANUAL, "crop_rect": "500,700,300,300"})
        assert job["ok_count"] == 1
        assert (job["results"][0]["width"], job["results"][0]["height"]) == (295, 413)


def test_render_single_auto_gate_blocks_profiled_face(fake_model):
    fake_model.faces = [WIDE_FACE]
    with pytest.raises(FaceDetectionError) as exc:
        render_single(portrait_png(), "p.png", AUTO)
    assert "无法可靠自动构图" in str(exc.value)


def test_render_single_reports_source_size_and_rejects_mismatch(fake_model):
    manual = {**MANUAL, "crop_rect": [150, 120, 300, 400]}
    result = render_single(portrait_png(), "p.png", manual)
    assert result["source_size"] == (600, 800)
    with pytest.raises(InvalidInputError, match="同尺寸"):
        render_single(portrait_png(1000, 1000), "square.png", manual,
                      expected_source_size=(600, 800))
    assert fake_model.matte_calls == [(295, 413)]
