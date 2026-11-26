"""端口文件读写契约：只写用户数据目录，坏文件/过期内容安全降级。"""

from __future__ import annotations

from pathlib import Path

import pytest

from idphoto import server_port


@pytest.fixture()
def port_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(server_port, "DATA_DIR", data)
    monkeypatch.setattr(server_port, "ensure_data_dir", lambda: data)
    return data


def test_write_read_clear(port_dir: Path) -> None:
    path = server_port.write_port(38765)
    assert path == port_dir / ".server_port"
    assert server_port.read_port() == 38765
    assert path.read_text(encoding="ascii").strip() == "38765"
    server_port.clear_port()
    assert server_port.read_port() is None


def test_invalid_port_rejected(port_dir: Path) -> None:
    for value in (0, 65536, -1, True, "1234"):  # type: ignore[list-item]
        with pytest.raises(ValueError):
            server_port.write_port(value)  # type: ignore[arg-type]


def test_corrupt_port_file_degrades(port_dir: Path) -> None:
    port_file = port_dir / ".server_port"
    port_file.write_text("not-a-port\n", encoding="ascii")
    assert server_port.read_port() is None
    port_file.write_text("99999\n", encoding="ascii")
    assert server_port.read_port() is None
