#!/usr/bin/env python3
"""CLI 脚本入口（安装包内以 `python <app>/idphoto/cli_main.py` 直跑）。

脚本直跑没有包上下文，先把项目根注入 sys.path，再用绝对导入。
源码态也可用 `python -m idphoto.cli.app`。
"""

from __future__ import annotations

import os
import sys

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from idphoto.cli.app import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
