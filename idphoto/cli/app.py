"""IDPhoto-Mini CLI：argparse 命令族 + 远程/直调编排 + 统一退出码。

`--json`、`--no-remote`、`--server`、`--allow-remote` 在 argparse 之前从 argv 预提取，任意位置生效。
JSON 模式在导入业务模块前隔离 stdout，保证输出严格可被 json.loads 解析。
"""

from __future__ import annotations

import argparse
import sys
from typing import Any, Callable

from ..errors import (
    FaceDetectionError,
    InvalidInputError,
    JobCanceled,
    ModelNotReadyError,
    ModelRuntimeError,
)
from ..family_cli import handle_meta_command
from .output import Result, emit, take_warnings, warning

COMMANDS = (
    "detect", "render", "jobs", "batch", "presets", "models", "engines",
    "download", "serve", "system",
)


def _add_render_args(parser: argparse.ArgumentParser, *, batch: bool = False) -> None:
    if batch:
        parser.add_argument("--input-dir", "--input", dest="input_dir", required=True,
                            help="批量输入目录（只取常见图片扩展名）")
    else:
        parser.add_argument("-i", "--input", action="append", required=True,
                            help="输入图片文件（可重复传；最多 20 张）")
    parser.add_argument("-o", "--output-dir", default="outputs", help="输出目录（默认 outputs/）")
    parser.add_argument("--size-spec", default="preset:一寸",
                        help="preset:一寸 / mm:25x35 / px:295x413")
    parser.add_argument("--dpi", type=int, default=300)
    parser.add_argument("--bg-color", default="#ffffff")
    parser.add_argument("--format", default="png", choices=["png", "jpg", "jpeg"])
    parser.add_argument("--mode", default="auto", choices=["auto", "manual"])
    parser.add_argument("--crop-rect", default="", help="手动裁剪 x,y,w,h 或 [x,y,w,h]")
    parser.add_argument("--feather", type=float, default=0.0)
    parser.add_argument("--resume", action="store_true", help="输出已存在则跳过（batch/render）")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="idphoto", description="IDPhoto-Mini CLI：本地证件照制作（人 / AI agent 均可调用）"
    )
    parser.add_argument("--json", action="store_true", help="输出稳定 JSON 信封到 stdout")
    parser.add_argument("--no-remote", action="store_true", help="强制直调，不复用常驻服务")
    parser.add_argument("--server", default=None, help="常驻服务地址（如 http://127.0.0.1:8765）")
    parser.add_argument("--allow-remote", action="store_true",
                        help="显式允许向非本机 HTTP(S) 服务发送图片")

    sub = parser.add_subparsers(dest="command", required=True)

    p_help = sub.add_parser("help", help="输出完整命令树；--json 输出机器可读契约")
    p_help.add_argument("command_path", nargs="*", help="要查看的子命令路径，如 jobs rerun")
    sub.add_parser("doctor", help="环境自检：Python/版本源/数据目录/磁盘/端口/发布工具链")

    p = sub.add_parser("detect", help="检测人脸并给出自动构图建议")
    p.add_argument("-i", "--input", required=True)
    p.add_argument("--size-spec", default="preset:一寸")
    p.add_argument("--dpi", type=int, default=300)

    p = sub.add_parser("render", help="制作证件照（同步，产物落 outputs/）")
    _add_render_args(p)

    p = sub.add_parser("batch", help="按目录批量制作证件照")
    _add_render_args(p, batch=True)

    p = sub.add_parser("jobs", help="任务查询与产物获取")
    jobs_sub = p.add_subparsers(dest="action", required=True)
    jobs_sub.add_parser("list", help="列出本地任务记录")
    for action in ("show", "cancel"):
        sp = jobs_sub.add_parser(action)
        sp.add_argument("job_id")
    sp = jobs_sub.add_parser("rerun", help="用保存的源文件与原始参数重跑（需常驻服务）")
    sp.add_argument("job_id")
    sp = jobs_sub.add_parser("download")
    sp.add_argument("job_id")
    sp.add_argument("-o", "--output-dir", default="outputs")
    sp.add_argument("--index", type=int, default=None)
    sp = jobs_sub.add_parser("thumb")
    sp.add_argument("job_id")
    sp.add_argument("--index", type=int, default=0)
    sp.add_argument("-o", "--output", default="thumb.jpg")

    p = sub.add_parser("presets", help="尺寸与底色预设")
    presets_sub = p.add_subparsers(dest="action", required=True)
    pl = presets_sub.add_parser("list")
    pl.add_argument("--kind", default="all", choices=["all", "sizes_px", "sizes_mm", "backgrounds"])
    ps = presets_sub.add_parser("show")
    ps.add_argument("name")
    ps.add_argument("--kind", default="all", choices=["all", "sizes_px", "sizes_mm", "backgrounds"])

    p = sub.add_parser("models", aliases=["model"], help="模型与权重盘查")
    models_sub = p.add_subparsers(dest="action", required=True)
    models_sub.add_parser("list")
    models_sub.add_parser("status")
    ml = models_sub.add_parser("load")
    ml.add_argument("--engine", required=True, choices=["modnet", "mtcnn"])

    p = sub.add_parser("engines", help="引擎分派表")
    p.add_subparsers(dest="action", required=True).add_parser("list")

    p = sub.add_parser("download", help="模型权重下载（默认只查看）")
    dl_sub = p.add_subparsers(dest="action", required=True)
    dm = dl_sub.add_parser("models")
    dm.add_argument("--model", default="all")
    dm.add_argument("--confirm", action="store_true", help="确认联网下载")

    p = sub.add_parser("serve", help="启动独立 FastAPI 服务并写端口文件")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)

    p = sub.add_parser("system", help="环境状态 / 健康检查 / 脱敏配置")
    system_sub = p.add_subparsers(dest="action", required=True)
    system_sub.add_parser("status")
    system_sub.add_parser("health")
    system_sub.add_parser("config")

    return parser


def preextract(argv: list[str]) -> tuple[list[str], bool, bool, str | None, bool]:
    """预提取全局开关：即使写在子命令后也生效。"""
    raw: list[str] = []
    as_json = False
    no_remote = False
    allow_remote = False
    server: str | None = None
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--json":
            as_json = True
        elif arg == "--no-remote":
            no_remote = True
        elif arg == "--allow-remote":
            allow_remote = True
        elif arg == "--server":
            i += 1
            if i >= len(argv):
                raise InvalidInputError("--server 缺少地址")
            server = argv[i]
        elif arg.startswith("--server="):
            server = arg.split("=", 1)[1]
        else:
            raw.append(arg)
        i += 1
    if server is not None and not server.strip():
        raise InvalidInputError("--server 地址不能为空")
    return raw, as_json, no_remote, server, allow_remote


def _render_options(args: argparse.Namespace) -> dict[str, Any]:
    return {
        "size_spec": args.size_spec,
        "dpi": args.dpi,
        "bg_color": args.bg_color,
        "format": args.format,
        "mode": args.mode,
        "crop_rect": args.crop_rect,
        "feather": args.feather,
    }


def _try_remote(args: argparse.Namespace, direct: Callable[[], dict[str, Any]],
                remote_call: Callable[[str], dict[str, Any]], as_json: bool) -> dict[str, Any]:
    if args.no_remote:
        return direct()
    from . import remote

    try:
        url = remote.discover_server(args.server, allow_remote=args.allow_remote)
        return remote_call(url)
    except remote.RemoteError as exc:
        warning(f"远程路径降级（{exc.reason}）：{exc}；改用直调", as_json)
        return direct()


def _dispatch(args: argparse.Namespace, as_json: bool) -> dict[str, Any]:
    from . import remote, service

    cmd = args.command
    if cmd == "detect":
        def direct_detect() -> dict[str, Any]:
            payload = service.detect(args.input, args.size_spec, args.dpi)
            if not payload.get("ready_for_auto"):
                raise FaceDetectionError(str(payload.get("advice") or "自动构图不可靠"))
            return payload

        def remote_detect(url: str) -> dict[str, Any]:
            payload = remote.detect(url, args.input, args.size_spec, args.dpi)
            if payload.get("crop_rect") is None:
                raise FaceDetectionError(
                    str(payload.get("message") or "自动构图不可靠")
                    + "。请用 --mode manual --crop-rect x,y,w,h 后改用直调重试。"
                )
            return payload

        return _try_remote(args, direct_detect, remote_detect, as_json)

    if cmd == "render":
        def direct_render() -> dict[str, Any]:
            return service.render(args.input, _render_options(args), args.output_dir,
                                  resume=args.resume)

        def remote_render(url: str) -> dict[str, Any]:
            return remote.render(url, args.input, _render_options(args), args.output_dir,
                                 resume=args.resume)

        return _try_remote(args, direct_render, remote_render, as_json)

    if cmd == "batch":
        def direct_batch() -> dict[str, Any]:
            return service.batch(args.input_dir, _render_options(args), args.output_dir,
                                 resume=args.resume)

        def remote_batch(url: str) -> dict[str, Any]:
            from ..service import discover_images
            paths = discover_images(args.input_dir)
            return remote.render(url, [str(p) for p in paths], _render_options(args),
                                 args.output_dir, resume=args.resume)

        return _try_remote(args, direct_batch, remote_batch, as_json)

    if cmd == "jobs":
        row = service.job_store.get(args.job_id) if hasattr(args, "job_id") else None
        url: str | None = None
        if (row is None or args.action == "rerun") and not args.no_remote:
            try:
                url = remote.discover_server(args.server, allow_remote=args.allow_remote)
            except remote.RemoteError as exc:
                warning(f"未发现常驻服务（{exc.reason}），改查本地任务记录", as_json)

        def local_job() -> dict[str, Any]:
            if args.action == "rerun":
                raise remote.RemoteError(
                    "重跑需要常驻服务（POST /api/jobs/{job_id}/rerun）", "NOT_READY"
                )
            if args.action == "show":
                return service.jobs_show(args.job_id)
            if args.action == "cancel":
                return service.jobs_cancel(args.job_id)
            if args.action == "download":
                return service.jobs_download(args.job_id, args.output_dir, args.index)
            return service.jobs_thumb(args.job_id, args.index, args.output)

        def remote_job(base: str) -> dict[str, Any]:
            if args.action == "rerun":
                return remote.jobs_rerun(base, args.job_id)
            if args.action == "show":
                return remote.jobs_show(base, args.job_id)
            if args.action == "cancel":
                return remote.jobs_cancel(base, args.job_id)
            if args.action == "download":
                return remote.jobs_download(base, args.job_id, args.output_dir, args.index)
            return remote.jobs_thumb(base, args.job_id, args.index, args.output)

        if args.action == "list":
            return service.jobs_list()
        if url:
            try:
                return remote_job(url)
            except remote.RemoteError as exc:
                warning(f"远程任务查询降级（{exc.reason}）：{exc}", as_json)
        return local_job()

    if cmd == "presets":
        def direct_presets() -> dict[str, Any]:
            return service.core.presets_payload()

        def remote_presets(url: str) -> dict[str, Any]:
            return remote.presets(url)

        payload = _try_remote(args, direct_presets, remote_presets, as_json) \
            if not args.no_remote and args.server else direct_presets()
        if args.action == "list":
            return {k: v for k, v in payload.items() if args.kind == "all" or k == args.kind}
        found: dict[str, Any] = {}
        for key, values in payload.items():
            if not isinstance(values, list):
                continue
            if args.kind != "all" and key != args.kind:
                continue
            hits = [v for v in values if str(v.get("name", "")).lower() == args.name.lower()]
            if hits:
                found[key] = hits
        if not found:
            raise InvalidInputError(f"未找到预设：{args.name}")
        return found

    if cmd == "models":
        if args.action == "load":
            return service.model_load(args.engine)
        return service.models_status()

    if cmd == "engines":
        return service.engines_list()

    if cmd == "download":
        return service.download_models(args.model, args.confirm)

    if cmd == "serve":
        return service.serve(args.host, args.port)

    if cmd == "system":
        if args.action == "status":
            return service.system_status()
        if args.action == "health":
            return service.system_health()
        return service.system_config()

    raise InvalidInputError(f"未知命令：{cmd}")


def _human(result: Result) -> None:
    if not result.ok:
        print(f"错误: {result.error}（{result.error_code}）", file=sys.stderr)
        return
    for key, value in result.data.items():
        if isinstance(value, list) and len(value) > 5:
            print(f"{key}: {len(value)} 项")
            for item in value[:5]:
                print(f"  - {item}")
        else:
            print(f"{key}: {value}")
    for item in result.warnings:
        print(f"警告: {item}", file=sys.stderr)


def _to_result(data: dict[str, Any], command: str) -> Result:
    result = Result.success(data, command=command)
    result.warnings = take_warnings()
    return result


def _failed_result(exc: Exception, command: str) -> Result:
    from .service import RenderFailure

    code = "INTERNAL"
    data: dict[str, Any] = {}
    if isinstance(exc, RenderFailure):
        code = exc.error_code
        data = exc.data
    elif isinstance(exc, (InvalidInputError, ValueError)):
        code = "USAGE_ERROR"
    elif isinstance(exc, FaceDetectionError):
        code = "NOT_READY"
    elif isinstance(exc, (ModelNotReadyError, ModelRuntimeError, FileNotFoundError)):
        code = "NOT_READY"
    elif isinstance(exc, JobCanceled):
        code = "INTERNAL"
    result = Result.failure(str(exc), code, command=command, data=data)
    result.warnings = take_warnings()
    return result


def _main_impl(raw: list[str], as_json: bool, server: str | None, no_remote: bool,
               allow_remote: bool) -> int:
    from . import service  # noqa: F401 - 提前导入，便于失败时也走统一异常收口

    parser = build_parser()
    try:
        args = parser.parse_args(raw)
    except SystemExit as exc:
        return 2 if exc.code else 0
    args.server = server
    args.no_remote = no_remote
    args.allow_remote = allow_remote
    command = args.command if isinstance(args.command, str) else "unknown"
    command = {"model": "models"}.get(command, command)  # argparse 别名保留原字符串
    args.command = command
    try:
        data = _dispatch(args, as_json)
        return emit(_to_result(data, command), as_json, _human)
    except Exception as exc:  # noqa: BLE001 - CLI 必须永远返回可解析的结果与退出码
        return emit(_failed_result(exc, command), as_json, _human)


def main(argv: list[str] | None = None) -> int:
    import logging

    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s",
                            stream=sys.stderr)
    raw = list(sys.argv[1:] if argv is None else argv)
    meta = handle_meta_command(raw, build_parser(), prog="idphoto", port=8765)
    if meta is not None:
        return meta
    try:
        raw, as_json, no_remote, server, allow_remote = preextract(raw)
    except InvalidInputError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2
    if as_json:
        from .output import begin_json_mode, end_json_mode

        begin_json_mode()
        try:
            return _main_impl(raw, as_json, server, no_remote, allow_remote)
        finally:
            end_json_mode()
    return _main_impl(raw, as_json, server, no_remote, allow_remote)
