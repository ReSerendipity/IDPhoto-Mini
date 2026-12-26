"""常驻服务端口文件：复用 Rust port_manager 分配结果，供 CLI 只读发现。

- 路径固定在用户数据目录 `data/.server_port`（安装态为 %LOCALAPPDATA%，绝不写安装目录）；
- 原子写/读/删走 `family_core.ports` 的统一契约；
- 端口过期/损坏时探测失败即回落直调。
"""

from __future__ import annotations

from pathlib import Path

from family_core.ports import (
    PORT_FILENAME,
    clear_port_file,
    read_port_file,
    write_port_file,
)

from .paths import DATA_DIR, ensure_data_dir


def port_file_path() -> Path:
    return ensure_data_dir() / PORT_FILENAME


def write_port(port: int) -> Path:
    return write_port_file(port_file_path(), port)


def read_port() -> int | None:
    return read_port_file(DATA_DIR / PORT_FILENAME)


def clear_port() -> None:
    clear_port_file(DATA_DIR / PORT_FILENAME)
