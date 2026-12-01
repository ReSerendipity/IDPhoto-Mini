"""运行目录解析：代码根、权重目录与用户数据目录。

- 源码态：权重回退仓库内 `weights/`，数据回退仓库内 `data/`（均不入库）。
- 安装态：桌面壳通过 `IDPHOTO_WEIGHTS_DIR` / `IDPHOTO_DATA_DIR` 注入
  `%LOCALAPPDATA%\\IDPhoto-Mini\\weights` 与 `...\\data`，绝不写安装目录。
"""

from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = REPO_ROOT / "config" / "models.json"
TEMPLATES_PATH = REPO_ROOT / "config" / "templates.json"


def _env_path(name: str, default: Path) -> Path:
    raw = os.environ.get(name, "").strip()
    return Path(raw).expanduser() if raw else default


WEIGHTS_DIR = _env_path("IDPHOTO_WEIGHTS_DIR", REPO_ROOT / "weights")
DATA_DIR = _env_path("IDPHOTO_DATA_DIR", REPO_ROOT / "data")


def ensure_data_dir() -> Path:
    """返回用户数据目录并确保存在（仅安装态/首次访问时创建）。"""

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return DATA_DIR
