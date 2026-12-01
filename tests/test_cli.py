"""CLI 契约测试：P0-P4 子命令、退出码、JSON 严格解析与降级行为。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image

from idphoto.cli import job_store
from idphoto.cli.app import main, preextract
from idphoto.cli.output import EXIT_NOT_READY, EXIT_OK, EXIT_USAGE_ERROR, Result
from idphoto.cli.service import model_load
from idphoto.errors import InvalidInputError


def run_json(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, dict, str]:
    code = main([*argv, "--json"])
    captured = capsys.readouterr()
    lines = [line for line in captured.out.splitlines() if line.strip()]
    assert lines, "JSON 模式必须向 stdout 输出结果"
    payload = json.loads(lines[-1])  # 严格解析：stdout 不能有 import 污染
    return code, payload, captured.err


@pytest.fixture(autouse=True)
def clean_job_records():
    job_store.clear()
    yield
    job_store.clear()


def test_result_envelope_exit_codes() -> None:
    assert Result.success({"x": 1}).exit_code() == EXIT_OK
    assert Result.failure("bad", "USAGE_ERROR").exit_code() == EXIT_USAGE_ERROR
    assert Result.failure("missing", "NOT_READY").exit_code() == EXIT_NOT_READY
    assert Result.failure("face", "FACE_DETECTION").exit_code() == EXIT_NOT_READY
    assert json.loads(json.dumps(Result.success({"x": 1}).to_dict()))["ok"] is True


def test_preextract_json_and_server_at_any_position() -> None:
    raw, as_json, no_remote, server, allow_remote = preextract(
        ["render", "-i", "a.png", "--json", "--no-remote", "--allow-remote",
         "--server=http://127.0.0.1:9999"]
    )
    assert raw == ["render", "-i", "a.png"]
    assert as_json is True and no_remote is True
    assert server == "http://127.0.0.1:9999"
    assert allow_remote is True


def test_help_and_bad_args_exit_codes(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--help"]) == 0
    capsys.readouterr()
    assert main(["not-a-command"]) == EXIT_USAGE_ERROR
    capsys.readouterr()


def test_presets_list_and_show(capsys: pytest.CaptureFixture[str]) -> None:
    code, payload, _ = run_json(["presets", "list", "--kind", "sizes_px"], capsys)
    assert code == EXIT_OK and "sizes_px" in payload["data"]
    code, payload, _ = run_json(["presets", "show", "一寸"], capsys)
    assert code == EXIT_OK and payload["data"]["sizes_px"][0]["name"] == "一寸"


def test_models_and_engines(capsys: pytest.CaptureFixture[str]) -> None:
    code, payload, _ = run_json(["engines", "list"], capsys)
    assert code == EXIT_OK and {e["name"] for e in payload["data"]["engines"]} == {"modnet", "mtcnn"}
    code, payload, _ = run_json(["models", "status"], capsys)
    assert code == EXIT_OK and payload["data"]["engines"] == ["modnet", "mtcnn"]
    # 别名 model 与 models 等价
    code, payload, _ = run_json(["model", "status"], capsys)
    assert code == EXIT_OK and payload["command"] == "models"


def test_system_config_redacts_secret_values(monkeypatch: pytest.MonkeyPatch) -> None:
    from idphoto.cli.service import _redact

    redacted = _redact({"token": "abc", "nested": {"api_key": "xyz", "safe": 1}})
    assert redacted["token"] == "***REDACTED***"
    assert redacted["nested"]["api_key"] == "***REDACTED***"
    assert redacted["nested"]["safe"] == 1


def test_unknown_engine_rejected_before_load() -> None:
    with pytest.raises(InvalidInputError):
        model_load("not-registered")


def test_detect_and_render_with_fake_model(
    tmp_path: Path, synthetic_png_bytes: bytes, fake_model, capsys: pytest.CaptureFixture[str]
) -> None:
    image = tmp_path / "portrait.png"
    image.write_bytes(synthetic_png_bytes)

    code, payload, _ = run_json(["detect", "--no-remote", "-i", str(image)], capsys)
    assert code == EXIT_OK and payload["data"]["ready_for_auto"] is True

    out = tmp_path / "out"
    code, payload, stderr = run_json(
        ["render", "--no-remote", "-i", str(image), "-o", str(out)], capsys
    )
    assert code == EXIT_OK, stderr
    assert payload["data"]["succeeded"] == 1
    produced = Path(payload["data"]["results"][0]["output"])
    assert produced.is_file() and produced.stat().st_size > 0
    assert produced.parent.resolve() == out.resolve()

    code, jobs, _ = run_json(["jobs", "list"], capsys)
    assert code == EXIT_OK and jobs["data"]["count"] == 1
    job_id = payload["data"]["job_id"]
    code, shown, _ = run_json(["jobs", "show", job_id], capsys)
    assert code == EXIT_OK and shown["data"]["mode"] == "direct"


def test_face_failure_is_not_ready_with_advice(
    tmp_path: Path, synthetic_png_bytes: bytes, fake_model, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_model.faces = []
    image = tmp_path / "no_face.png"
    image.write_bytes(synthetic_png_bytes)

    code, payload, _ = run_json(["detect", "--no-remote", "-i", str(image)], capsys)
    assert code == EXIT_NOT_READY
    assert payload["error_code"] == "NOT_READY"
    assert "手动裁剪" in payload["error"]

    code, payload, _ = run_json(
        ["render", "--no-remote", "-i", str(image), "-o", str(tmp_path / "out")], capsys
    )
    assert code == EXIT_NOT_READY and payload["error_code"] == "NOT_READY"


def test_batch_resume_and_jobs_artifacts(
    tmp_path: Path, synthetic_png_bytes: bytes, fake_model, capsys: pytest.CaptureFixture[str]
) -> None:
    src = tmp_path / "input"
    src.mkdir()
    for name in ("a.png", "b.png"):
        (src / name).write_bytes(synthetic_png_bytes)
    out = tmp_path / "out"

    code, payload, _ = run_json(
        ["batch", "--no-remote", "--input-dir", str(src), "-o", str(out)], capsys
    )
    assert code == EXIT_OK and payload["data"]["total"] == 2

    code, payload, _ = run_json(
        ["batch", "--no-remote", "--input-dir", str(src), "-o", str(out), "--resume"], capsys
    )
    assert code == EXIT_OK and all(r["skipped"] for r in payload["data"]["results"])

    job_id = payload["data"]["job_id"]
    download_dir = tmp_path / "downloads"
    code, payload, _ = run_json(
        ["jobs", "download", job_id, "-o", str(download_dir)], capsys
    )
    assert code == EXIT_OK and Path(payload["data"]["output"]).is_file()

    code, payload, _ = run_json(
        ["jobs", "thumb", job_id, "--index", "0", "-o", str(tmp_path / "thumb.jpg")], capsys
    )
    assert code == EXIT_OK and Path(payload["data"]["output"]).stat().st_size > 0
    with Image.open(tmp_path / "thumb.jpg") as thumb:
        assert max(thumb.size) <= 160


def test_remote_unavailable_degrades_to_direct(
    tmp_path: Path, synthetic_png_bytes: bytes, fake_model, capsys: pytest.CaptureFixture[str]
) -> None:
    image = tmp_path / "portrait.png"
    image.write_bytes(synthetic_png_bytes)
    code, payload, stderr = run_json(
        ["detect", "--server", "http://127.0.0.1:1", "-i", str(image)], capsys
    )
    assert code == EXIT_OK
    assert payload["data"]["ready_for_auto"] is True
    assert "降级" in stderr  # 降级原因必须可见，但不能污染 JSON
