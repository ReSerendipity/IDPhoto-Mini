"""远程发现授权、CLI 全局开关与脱敏任务元数据。"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from idphoto import __version__
from idphoto.cli import job_store, remote
from idphoto.cli.app import main
from idphoto.cli.output import EXIT_OK


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8765",
    "http://localhost:8765",
    "http://[::1]:8765",
    "8765",
])
def test_loopback_discovery_is_allowed_without_remote_flag(url):
    expected = "http://127.0.0.1:8765" if url == "8765" else url
    assert remote.discover_server(url) == expected


@pytest.mark.parametrize("url", [
    "http://photos.example",
    "https://photos.example/path",
    "file:///tmp/service",
    "ftp://127.0.0.1/service",
    "http://user:secret@127.0.0.1:8765",
    "http://127.0.0.1:99999",
])
def test_disallowed_url_is_rejected_before_any_request(url, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("地址校验前不应创建 HTTP 客户端")

    monkeypatch.setattr(remote, "_client", forbidden)
    with pytest.raises(remote.RemoteError):
        remote.discover_server(url)


def test_allow_remote_accepts_third_party_but_still_rejects_userinfo():
    assert remote.discover_server("https://photos.example/path?q=1", allow_remote=True) == \
        "https://photos.example"
    with pytest.raises(remote.RemoteError):
        remote.discover_server("https://user@photos.example", allow_remote=True)


def test_cli_allow_remote_is_forwarded_at_any_position(monkeypatch, capsys):
    seen: list[bool] = []

    def discover(explicit=None, allow_remote=False):
        seen.append(allow_remote)
        return "https://photos.example"

    monkeypatch.setattr(remote, "discover_server", discover)
    monkeypatch.setattr(remote, "detect", lambda *args: {"crop_rect": [0, 0, 100, 100]})
    code = main([
        "detect", "--server", "https://photos.example", "-i", "unused.png",
        "--allow-remote", "--json",
    ])
    assert code == EXIT_OK
    assert seen == [True]
    json.loads(capsys.readouterr().out)


def test_cli_nonlocal_without_authorization_warns_and_uses_direct(
    monkeypatch, tmp_path, synthetic_png_bytes, fake_model, capsys
):
    image = tmp_path / "portrait.png"
    image.write_bytes(synthetic_png_bytes)

    def forbidden(*args, **kwargs):
        raise AssertionError("未授权非本机地址不应发起探测")

    monkeypatch.setattr(remote, "probe", forbidden)
    code = main([
        "detect", "--server", "https://photos.example", "-i", str(image), "--json",
    ])
    captured = capsys.readouterr()
    assert code == EXIT_OK
    assert json.loads(captured.out)["data"]["ready_for_auto"] is True
    assert "降级" in captured.err
    assert "--allow-remote" in captured.err


def test_jobs_and_presets_discovery_receive_allow_remote(monkeypatch, capsys):
    seen: list[bool] = []

    def discover(explicit=None, allow_remote=False):
        seen.append(allow_remote)
        return "https://photos.example"

    monkeypatch.setattr(remote, "discover_server", discover)
    monkeypatch.setattr(remote, "jobs_show", lambda *args: {"job_id": "remote-job"})
    monkeypatch.setattr(remote, "presets", lambda *args: {
        "reference_dpi": 300, "sizes_px": [], "sizes_mm": [], "backgrounds": [],
    })
    assert main([
        "jobs", "show", "remote-job", "--server", "https://photos.example",
        "--allow-remote", "--json",
    ]) == EXIT_OK
    assert main([
        "presets", "list", "--server", "https://photos.example", "--allow-remote", "--json",
    ]) == EXIT_OK
    capsys.readouterr()
    assert seen == [True, True]


def test_remote_render_record_contains_no_absolute_paths_or_image_bytes(
    monkeypatch, tmp_path, synthetic_png_bytes
):
    source = tmp_path / "private" / "portrait.png"
    source.parent.mkdir()
    source.write_bytes(synthetic_png_bytes)
    out_dir = tmp_path / "private" / "downloaded"
    store_path = tmp_path / "cli_jobs.json"
    monkeypatch.setattr(job_store, "DATA_DIR", tmp_path)
    monkeypatch.setattr(job_store, "_path", lambda: store_path)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/status":
            return httpx.Response(200, json={"version": __version__, "ready": True})
        if request.url.path == "/api/render":
            return httpx.Response(200, json={"job_id": "server-job"})
        if request.url.path == "/api/jobs/server-job":
            return httpx.Response(200, json={
                "status": "done",
                "results": [{
                    "filename": "portrait.png", "ok": True, "width": 295, "height": 413,
                    "dpi": 300, "format": "png", "bytes_len": len(synthetic_png_bytes),
                }],
            })
        if request.url.path == "/api/jobs/server-job/download":
            return httpx.Response(200, content=synthetic_png_bytes)
        return httpx.Response(404)

    monkeypatch.setattr(
        remote,
        "_client",
        lambda *args, **kwargs: httpx.Client(
            base_url=remote._server_origin(args[0], allow_remote=True),
            transport=httpx.MockTransport(handler)
        ),
    )
    options = {
        "size_spec": "preset:一寸", "dpi": 300, "bg_color": "#ffffff",
        "format": "png", "mode": "manual", "crop_rect": [100, 100, 300, 400], "feather": 0,
    }
    payload = remote.render(
        "http://127.0.0.1:8765/base/path", [str(source)], options, str(out_dir)
    )
    record = job_store.list_all()[0]
    assert record["request"]["inputs"] == ["portrait.png"]
    assert record["request"]["output_dir"] == "downloaded"
    assert record["request"]["server"] == "http://127.0.0.1:8765"
    assert Path(record["results"][0]["output"]).name == record["results"][0]["output"]
    assert not Path(record["results"][0]["output"]).is_absolute()
    serialized = json.dumps(record, ensure_ascii=False)
    assert str(tmp_path) not in serialized
    assert synthetic_png_bytes.decode("latin1") not in serialized
    # 当前命令仍返回完整产物路径，便于立即使用。
    assert Path(payload["results"][0]["output"]).is_absolute()
    assert Path(payload["results"][0]["output"]).is_file()
