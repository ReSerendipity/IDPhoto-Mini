"""本地启动入口：python -m idsnap（默认 127.0.0.1:8765）。"""

from __future__ import annotations

import os
import sys

import uvicorn


def main() -> None:
    host = os.environ.get("IDSNAP_HOST", "127.0.0.1")
    port = int(os.environ.get("IDSNAP_PORT", "8765"))
    if host not in ("127.0.0.1", "localhost", "::1"):
        print(
            f"[IDSnap-Lite] 警告：正在监听 {host}，服务将对网络可达。默认仅应使用 127.0.0.1。",
            file=sys.stderr,
        )
    print(f"[IDSnap-Lite] 本地工作台地址：http://{host}:{port} （仅本机使用，图片不会上传）")
    uvicorn.run("idsnap.server:app", host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
