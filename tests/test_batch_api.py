"""批量渲染与下载分支：ZIP、逐文件、部分失败保留成功结果、缩略预览。

全部使用 fake 模型（conftest.fake_model），不加载任何真实权重。
"""

from __future__ import annotations

import io
import time
import zipfile

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from idphoto.jobs import JOBS
from idphoto.server import app

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def png_bytes(width: int = 600, height: int = 800, color=(200, 200, 200)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


def default_data(**overrides) -> dict:
    data = {
        "size_spec": "preset:一寸",
        "dpi": "300",
        "bg_color": "#ffffff",
        "format": "png",
        "mode": "auto",
        "feather": "0",
    }
    data.update(overrides)
    return data


def uploads(items: list[tuple[str, bytes, str]]):
    return [("files", (name, content, mime)) for name, content, mime in items]


def wait_job(client: TestClient, job_id: str, timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        payload = client.get(f"/api/jobs/{job_id}").json()
        if payload.get("status") not in ("pending", "running"):
            return payload
        time.sleep(0.05)
    raise AssertionError(f"任务未在 {timeout}s 内结束：{job_id}")


def start_batch(client: TestClient, items, data=None) -> dict:
    resp = client.post("/api/render", files=uploads(items), data=data or default_data())
    assert resp.status_code == 200, resp.text
    job_id = resp.json()["job_id"]
    return wait_job(client, job_id)


# ---------------------------------------------------------------- 批量成功
def test_batch_two_files_zip_and_individual(fake_model):
    with TestClient(app, base_url="http://127.0.0.1") as client:
        job = start_batch(client, [
            ("a.png", png_bytes(), "image/png"),
            ("b.png", png_bytes(), "image/png"),
        ])
        assert job["status"] == "done"
        assert job["ok_count"] == 2 and job["failed_count"] == 0
        assert [r["status"] for r in job["results"]] == ["ok", "ok"]
        assert all((r["width"], r["height"], r["dpi"]) == (295, 413, 300) for r in job["results"])
        assert job["results"][0]["source"] == "官方预设·一寸"

        resp = client.get(f"/api/jobs/{job['job_id']}/download")
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "application/zip"
        assert resp.headers["x-idphoto-count"] == "2"
        assert "idphoto_batch_2.zip" in resp.headers["content-disposition"]

        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            names = zf.namelist()
            assert len(names) == 2 and len(set(names)) == 2
            for name, entry in zip(names, [r["filename"] for r in job["results"]]):
                assert name.startswith(entry.split(".")[0])
                assert name.endswith(".png")
                assert "295x413_300dpi" in name
                data = zf.read(name)
                assert data.startswith(PNG_MAGIC)
                assert len(data) > 0

        for index in (0, 1):
            resp = client.get(f"/api/jobs/{job['job_id']}/download?index={index}")
            assert resp.status_code == 200
            assert resp.headers["content-type"] == "image/png"
            assert resp.headers["x-idphoto-format"] == "png"
            assert resp.headers["accept-ranges"] == "bytes"
            etag = resp.headers["etag"]
            assert client.get(
                f"/api/jobs/{job['job_id']}/download?index={index}", headers={"If-None-Match": etag}
            ).status_code == 304
            partial = client.get(
                f"/api/jobs/{job['job_id']}/download?index={index}", headers={"Range": "bytes=0-3"}
            )
            assert partial.status_code == 206
            assert len(partial.content) == 4
            assert resp.content.startswith(PNG_MAGIC)
            with Image.open(io.BytesIO(resp.content)) as im:
                assert im.size == (295, 413) and im.format == "PNG"

        # 页面内 fetch 用的 inline 流：不带 attachment（避免浏览器下载保护拦成 204）
        inline = client.get(f"/api/jobs/{job['job_id']}/download?inline=1")
        assert inline.status_code == 200
        assert inline.headers["content-type"] == "application/octet-stream"
        assert "content-disposition" not in inline.headers
        assert inline.headers["x-idphoto-count"] == "2"
        with zipfile.ZipFile(io.BytesIO(inline.content)) as zf:
            assert len(zf.namelist()) == 2


def test_batch_zip_filename_is_configurable(fake_model, monkeypatch):
    monkeypatch.setenv("IDPHOTO_BATCH_ZIP_NAME", "batch_{count}_{job_id}.zip")
    with TestClient(app, base_url="http://127.0.0.1") as client:
        job = start_batch(client, [
            ("a.png", png_bytes(), "image/png"),
            ("b.png", png_bytes(), "image/png"),
        ])
        resp = client.get(f"/api/jobs/{job['job_id']}/download")
        assert resp.status_code == 200
        disposition = resp.headers["content-disposition"]
        assert f'filename="batch_2_{job["job_id"]}.zip"' in disposition


def test_batch_zip_dedupes_same_filename(fake_model):
    with TestClient(app, base_url="http://127.0.0.1") as client:
        same = png_bytes()
        job = start_batch(client, [
            ("same.png", same, "image/png"),
            ("same.png", same, "image/png"),
        ])
        resp = client.get(f"/api/jobs/{job['job_id']}/download")
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            names = zf.namelist()
            assert len(names) == 2
            assert len({n.lower() for n in names}) == 2, names
            assert names[1].endswith("_2.png")


# ------------------------------------------------------------ 部分失败保留成功
def test_batch_partial_failure_keeps_success(fake_model):
    with TestClient(app, base_url="http://127.0.0.1") as client:
        job = start_batch(client, [
            ("ok-1.png", png_bytes(), "image/png"),
            ("broken.txt", b"this is not an image" * 20, "text/plain"),
            ("ok-2.png", png_bytes(color=(180, 190, 200)), "image/png"),
        ])
        assert job["status"] == "done"
        assert job["ok_count"] == 2 and job["failed_count"] == 1
        assert [r["status"] for r in job["results"]] == ["ok", "failed", "ok"]
        assert "不支持的文件类型" in job["results"][1]["error"]
        assert job["results"][1]["width"] is None

        # 默认下载仍打包成功结果，失败文件不进入 ZIP
        resp = client.get(f"/api/jobs/{job['job_id']}/download")
        assert resp.status_code == 200 and resp.headers["content-type"] == "application/zip"
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            assert len(zf.namelist()) == 2

        # 逐文件下载按结果序号定位：0/2 成功，1 明确报失败
        assert client.get(f"/api/jobs/{job['job_id']}/download?index=0").status_code == 200
        assert client.get(f"/api/jobs/{job['job_id']}/download?index=2").status_code == 200
        failed = client.get(f"/api/jobs/{job['job_id']}/download?index=1")
        assert failed.status_code == 409
        assert failed.json()["error"]["code"] == "RESULT_FAILED"
        assert "broken.txt" in failed.json()["error"]["message"]


def test_download_index_out_of_range(fake_model):
    with TestClient(app, base_url="http://127.0.0.1") as client:
        job = start_batch(client, [("only.png", png_bytes(), "image/png")])
        resp = client.get(f"/api/jobs/{job['job_id']}/download?index=5")
        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "NOT_FOUND"


def test_manual_batch_mixed_sizes_fail_even_when_both_contain_rect(fake_model):
    with TestClient(app, base_url="http://127.0.0.1") as client:
        job = start_batch(client, [
            ("tall.png", png_bytes(600, 800), "image/png"),
            ("square.png", png_bytes(1000, 1000), "image/png"),
        ], default_data(mode="manual", crop_rect="100,100,400,500"))
        assert job["status"] == "done"
        assert job["ok_count"] == 1 and job["failed_count"] == 1
        assert job["results"][0]["ok"] is True
        assert "同尺寸" in job["results"][1]["error"]
        assert "600×800" in job["results"][1]["error"]
        assert "1000×1000" in job["results"][1]["error"]
        assert client.get(f"/api/jobs/{job['job_id']}/download?index=1").status_code == 409


def test_manual_batch_same_size_succeeds(fake_model):
    with TestClient(app, base_url="http://127.0.0.1") as client:
        job = start_batch(client, [
            ("a.png", png_bytes(600, 800), "image/png"),
            ("b.png", png_bytes(600, 800), "image/png"),
        ], default_data(mode="manual", crop_rect="[100,100,400,500]"))
        assert job["ok_count"] == 2
        assert all((r["width"], r["height"]) == (295, 413) for r in job["results"])


# ---------------------------------------------------------------- 缩略预览
def test_thumb_endpoint_returns_small_jpeg(fake_model):
    with TestClient(app, base_url="http://127.0.0.1") as client:
        job = start_batch(client, [("a.png", png_bytes(), "image/png")])
        resp = client.get(f"/api/jobs/{job['job_id']}/thumb?index=0")
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "image/jpeg"
        with Image.open(io.BytesIO(resp.content)) as im:
            assert im.format == "JPEG"
            assert max(im.size) <= 160
            assert abs(im.width / im.height - 295 / 413) < 0.02


def test_thumb_rejects_failed_or_missing_index(fake_model):
    with TestClient(app, base_url="http://127.0.0.1") as client:
        job = start_batch(client, [
            ("ok.png", png_bytes(), "image/png"),
            ("bad.txt", b"nope" * 10, "text/plain"),
        ])
        failed = client.get(f"/api/jobs/{job['job_id']}/thumb?index=1")
        assert failed.status_code == 409
        assert failed.json()["error"]["code"] == "RESULT_FAILED"
        assert client.get(f"/api/jobs/{job['job_id']}/thumb?index=9").status_code == 404


def test_download_and_thumb_require_done(fake_model):
    job = JOBS.create(1, params={})
    with TestClient(app, base_url="http://127.0.0.1") as client:
        for suffix in ("download", "thumb"):
            resp = client.get(f"/api/jobs/{job.id}/{suffix}")
            assert resp.status_code == 409
            assert resp.json()["error"]["code"] == "NOT_DONE"


# ---------------------------------------------------------------- 参数前置校验
@pytest.mark.parametrize("overrides, needle", [
    ({"format": "gif"}, "导出格式"),
    ({"feather": "30"}, "边缘柔化半径"),
    ({"bg_color": "#12"}, "渲染参数不合法"),
    ({"size_spec": "px:5x5"}, "渲染参数不合法"),
    ({"size_spec": "一寸"}, "渲染参数不合法"),
    ({"mode": "turbo"}, "模式"),
])
def test_render_rejects_bad_params_before_batch(fake_model, overrides, needle):
    with TestClient(app, base_url="http://127.0.0.1") as client:
        resp = client.post(
            "/api/render",
            files=uploads([("a.png", png_bytes(), "image/png")]),
            data=default_data(**overrides),
        )
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "INVALID_INPUT"
        assert needle in resp.json()["error"]["message"]


def test_rerun_uses_saved_source_and_original_params(fake_model):
    with TestClient(app, base_url="http://127.0.0.1") as client:
        first = start_batch(
            client,
            [("a.png", png_bytes(), "image/png")],
            default_data(mode="manual", crop_rect="[100,100,400,500]"),
        )
        assert first["status"] == "done"
        assert first["can_rerun"] is True
        assert first["params"]["crop_rect"] == [100, 100, 400, 500]

        resp = client.post(f"/api/jobs/{first['job_id']}/rerun")
        assert resp.status_code == 200, resp.text
        assert resp.json()["rerun_of"] == first["job_id"]
        second = wait_job(client, resp.json()["job_id"])
        assert second["status"] == "done"
        assert second["ok_count"] == 1
        assert second["params"]["crop_rect"] == [100, 100, 400, 500]
