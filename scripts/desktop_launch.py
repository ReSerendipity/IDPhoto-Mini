"""桌面壳启动入口：接收 --host/--port，启动现有 FastAPI 服务。

与 Tauri 壳的双向契约：
- `--host` / `--port` 必填（端口由壳先绑定 127.0.0.1:0 抓空闲端口后传入，脚本不再探测）。
- 开头打印一行 `监听端口: N`，作为装后动态端口的唯一日志锚点。
- 不调用 `webbrowser.open`（WebView 即浏览器），也不做 pip 安装（runtime 已随包）。
- stdout/stderr 由壳重定向到 `logs/desktop_python_*.log`。
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="IDPhoto-Mini 桌面壳后端启动器")
    parser.add_argument("--host", required=True, help="监听地址（壳固定传 127.0.0.1）")
    parser.add_argument("--port", required=True, type=int, help="监听端口（由壳预分配）")
    args = parser.parse_args(argv)

    app_root = Path(__file__).resolve().parent.parent
    if str(app_root) not in sys.path:
        sys.path.insert(0, str(app_root))

    os.environ.setdefault("PYTHONUNBUFFERED", "1")

    # 先打印端口锚点：即使后续导入/加载模型失败，壳也能在日志里定位本次端口。
    print(f"监听端口: {args.port}", flush=True)
    print(f"[IDPhoto-Mini] 应用目录：{app_root}", flush=True)
    print(
        "[IDPhoto-Mini] 权重目录："
        + os.environ.get("IDPHOTO_WEIGHTS_DIR", str(app_root / "weights")),
        flush=True,
    )

    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print(
            f"[IDPhoto-Mini] 警告：正在监听 {args.host}，服务将对网络可达；桌面壳只会传 127.0.0.1。",
            file=sys.stderr,
            flush=True,
        )

    try:
        import uvicorn

        from idphoto.server import app
        from idphoto.server_port import clear_port, write_port
    except Exception as exc:  # noqa: BLE001 - 打包 runtime 缺依赖时必须明确失败
        print(f"[IDPhoto-Mini] 启动失败：导入依赖异常（{exc}）", file=sys.stderr, flush=True)
        return 2

    # 端口仍由 Rust port_manager 唯一分配；这里只把结果落盘供 CLI 只读发现。
    port_path = write_port(args.port)
    print(f"[IDPhoto-Mini] 端口文件：{port_path}", flush=True)
    try:
        uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    finally:
        clear_port()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
