"""六类远程降级路径：任何远程异常都必须回落直调，行为不退化。"""

from __future__ import annotations

from pathlib import Path

import pytest

from idphoto.cli import remote
from idphoto.cli.app import main
from idphoto.cli.output import EXIT_OK
from idphoto.errors import InvalidInputError

REASONS = ("UNAVAILABLE", "VERSION", "ENDPOINT", "NON_JSON", "TIMEOUT", "AUTH")


@pytest.fixture()
def no_port_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(remote, "discover_server",
                        lambda explicit=None, allow_remote=False: "http://127.0.0.1:1")


@pytest.mark.parametrize("reason", REASONS)
def test_each_reason_falls_back_to_direct(
    reason: str,
    no_port_file: None,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    synthetic_png_bytes: bytes,
    fake_model,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail(_url: str):
        raise remote.RemoteError(f"模拟故障：{reason}", reason)

    monkeypatch.setattr(remote, "probe", fail)
    image = tmp_path / "portrait.png"
    image.write_bytes(synthetic_png_bytes)

    assert main(["detect", "--server", "http://127.0.0.1:1", "-i", str(image), "--json"]) == EXIT_OK
    captured = capsys.readouterr()
    assert reason in captured.err
    assert "降级" in captured.err
    # stdout 仍只有一行严格 JSON，降级日志没有混入结果
    assert captured.out.strip().startswith("{")


def test_no_remote_skips_probe(
    no_port_file: None,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    synthetic_png_bytes: bytes,
    fake_model,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def forbidden(*_args, **_kwargs):
        raise AssertionError("--no-remote 不应触碰远程路径")

    monkeypatch.setattr(remote, "probe", forbidden)
    image = tmp_path / "portrait.png"
    image.write_bytes(synthetic_png_bytes)
    assert main(["detect", "--no-remote", "-i", str(image), "--json"]) == EXIT_OK
    assert "降级" not in capsys.readouterr().err


def test_probe_rejects_wrong_version(monkeypatch: pytest.MonkeyPatch) -> None:
    class Resp:
        status_code = 200
        headers: dict[str, str] = {}

        def json(self):
            return {"version": "0.0.0"}

    class Client:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, _path):
            return Resp()

    monkeypatch.setattr(remote, "_client", lambda base_url, timeout=30.0: Client())
    with pytest.raises(remote.RemoteError) as exc:
        remote.probe("http://127.0.0.1:1")
    assert exc.value.reason == "VERSION"


def test_discover_server_priority(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(remote, "read_port", lambda: 18765)
    monkeypatch.setenv("IDPHOTO_CLI_SERVER", "http://127.0.0.1:28654")
    assert remote.discover_server() == "http://127.0.0.1:28654"
    assert remote.discover_server("http://example.com", allow_remote=True) == "http://example.com"
    monkeypatch.delenv("IDPHOTO_CLI_SERVER")
    assert remote.discover_server() == "http://127.0.0.1:18765"


def test_empty_server_arg_rejected() -> None:
    from idphoto.cli.app import preextract

    with pytest.raises(InvalidInputError):
        preextract(["detect", "--server", ""])
