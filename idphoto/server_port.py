"""常驻服务端口文件：复用 Rust port_manager 分配结果，供 CLI 只读发现。

- 路径固定在用户数据目录 `data/.server_port`（安装态为 %LOCALAPPDATA%，绝不写安装目录）；
- 写入方只有两个：桌面启动脚本 `scripts/desktop_launch.py` 与 CLI `serve`；
- 读取方只有 CLI 远程层；端口过期/损坏时探测失败即回落直调。
"""

from __future__ import annotations

import os
from pathlib import Path

from .paths import DATA_DIR, ensure_data_dir

PORT_FILENAME = ".server_port"


def port_file_path() -> Path:
    return ensure_data_dir() / PORT_FILENAME


def write_port(port: int) -> Path:
    """原子写入纯数字端口；非法端口直接拒绝。"""
    if not isinstance(port, int) or isinstance(port, bool) or not (1 <= port <= 65535):
        raise ValueError(f"端口必须在 1-65535 之间：{port!r}")
    path = port_file_path()
    tmp = path.with_name(PORT_FILENAME + ".tmp")
    tmp.write_text(str(port) + "\n", encoding="ascii")
    os.replace(tmp, path)
    return path


def read_port() -> int | None:
    """读取端口；文件不存在或内容不是纯数字时返回 None。"""
    path = DATA_DIR / PORT_FILENAME
    try:
        raw = path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    if not raw.isdigit():
        return None
    port = int(raw)
    return port if 1 <= port <= 65535 else None


def clear_port() -> None:
    """服务有序退出时清理；强杀留下的过期文件由探测失败自然降级。"""
    (DATA_DIR / PORT_FILENAME).unlink(missing_ok=True)
