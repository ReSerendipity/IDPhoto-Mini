"""CLI 远程层：可选复用已运行的常驻 FastAPI 服务。

服务发现优先级：显式 --server > 环境变量 IDPHOTO_CLI_SERVER > data/.server_port。
只让 detect / render / batch 默认尝试 HTTP；任何异常都带 reason 抛出，由 CLI 层
按 6 类原因回落直调，行为不退化。非本机地址必须显式授权，写请求由服务端同源中间件保护。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from .. import __version__, service as core
from ..errors import InvalidInputError
from ..server_port import read_port
from . import job_store
from .service import RenderFailure

PROBE_TIMEOUT = 2.0
REQUEST_TIMEOUT = 30.0
POLL_TIMEOUT = 180.0


class RemoteError(RuntimeError):
    """远程路径不可用；reason 用于六类降级原因统计。"""

    def __init__(self, message: str, reason: str = "UNAVAILABLE") -> None:
        super().__init__(message)
        self.reason = reason


LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _server_origin(value: str, allow_remote: bool) -> str:
    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise RemoteError(f"服务地址无效：{value}", "UNAVAILABLE") from exc
    if (
        parsed.scheme not in ("http", "https")
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or (port is not None and not 1 <= port <= 65535)
    ):
        raise RemoteError(
            "服务地址必须是带 http/https scheme 且不含 userinfo 的合法 URL",
            "UNAVAILABLE",
        )
    hostname = hostname.lower().rstrip(".")
    if not allow_remote and hostname not in LOOPBACK_HOSTS:
        raise RemoteError(
            f"拒绝向非本机服务发送图片：{hostname}；确认信任后显式加 --allow-remote",
            "UNAVAILABLE",
        )
    host = f"[{hostname}]" if ":" in hostname else hostname
    netloc = f"{host}:{port}" if port is not None else host
    return urlunsplit((parsed.scheme, netloc, "", "", ""))


def discover_server(explicit: str | None = None, allow_remote: bool = False) -> str:
    """发现并校验服务 origin；未授权非本机地址在任何网络请求前拒绝。"""

    for candidate in (explicit, os.environ.get("IDPHOTO_CLI_SERVER", ""), read_port()):
        if not candidate:
            continue
        # 端口文件里是纯数字，始终指向 loopback。
        if isinstance(candidate, int) or str(candidate).isdigit():
            port = int(candidate)
            if not 1 <= port <= 65535:
                raise RemoteError(f"服务端口无效：{port}", "UNAVAILABLE")
            return f"http://127.0.0.1:{port}"
        return _server_origin(str(candidate), allow_remote)
    raise RemoteError("未指定服务地址，且端口文件不存在", "UNAVAILABLE")


def _client(base_url: str, timeout: float = REQUEST_TIMEOUT) -> httpx.Client:
    return httpx.Client(base_url=base_url, timeout=timeout, trust_env=False)


def _reason_for(status: int) -> str:
    if status in (401, 403):
        return "AUTH"
    if status == 404:
        return "ENDPOINT"
    return "BUSINESS"


def probe(base_url: str) -> dict[str, Any]:
    """2 秒探测：必须是本项目 JSON 服务且版本一致，否则降级。"""
    try:
        with _client(base_url, PROBE_TIMEOUT) as client:
            response = client.get("/api/status")
    except httpx.TimeoutException as exc:
        raise RemoteError(f"探测超时：{base_url}", "TIMEOUT") from exc
    except Exception as exc:
        raise RemoteError(f"无法连接常驻服务 {base_url}：{exc}", "UNAVAILABLE") from exc
    if response.status_code >= 400:
        raise RemoteError(f"服务返回 HTTP {response.status_code}", _reason_for(response.status_code))
    try:
        payload = response.json()
    except Exception as exc:  # noqa: BLE001 - 非 JSON 必须显式降级
        raise RemoteError("服务响应不是合法 JSON", "NON_JSON") from exc
    if not isinstance(payload, dict) or "version" not in payload:
        raise RemoteError("服务响应缺少 version 字段", "NON_JSON")
    if payload.get("version") != __version__:
        raise RemoteError(
            f"服务版本不符（服务 {payload.get('version')}，CLI {__version__}）", "VERSION"
        )
    return payload


def _request(
    client: httpx.Client,
    method: str,
    path: str,
    *,
    files: Any = None,
    data: dict[str, str] | None = None,
    expect_json: bool = True,
) -> Any:
    try:
        response = client.request(method, path, files=files, data=data)
    except httpx.TimeoutException as exc:
        raise RemoteError(f"请求 {path} 超时", "TIMEOUT") from exc
    except Exception as exc:
        raise RemoteError(f"请求 {path} 失败：{exc}", "UNAVAILABLE") from exc
    if response.status_code >= 400:
        detail = ""
        if "json" in response.headers.get("Content-Type", ""):
            try:
                detail = str(response.json().get("error", {}).get("message", ""))
            except Exception:  # noqa: BLE001
                pass
        raise RemoteError(f"服务返回 HTTP {response.status_code} {detail}", _reason_for(response.status_code))
    if not expect_json:
        return response.content
    try:
        return response.json()
    except Exception as exc:
        raise RemoteError(f"{path} 响应不是合法 JSON", "NON_JSON") from exc


def _render_form(options: dict[str, Any]) -> dict[str, str]:
    rect = options.get("crop_rect")
    return {
        "size_spec": str(options["size_spec"]),
        "dpi": str(options["dpi"]),
        "bg_color": str(options["bg_color"]),
        "format": str(options["format"]),
        "mode": str(options["mode"]),
        "crop_rect": json.dumps(rect, ensure_ascii=False) if isinstance(rect, list) else "",
        "feather": str(options["feather"]),
    }


def detect(base_url: str, file_path: str, size_spec: str, dpi: int) -> dict[str, Any]:
    path = Path(file_path)
    if not file_path or not path.is_file():
        raise InvalidInputError(f"输入文件不存在：{file_path}")
    with _client(base_url) as client:
        status = probe(base_url)
        with path.open("rb") as fh:
            payload = _request(
                client, "POST", "/api/detect",
                files={"file": (path.name, fh, "application/octet-stream")},
                data={"size_spec": str(size_spec), "dpi": str(dpi)},
            )
    if not isinstance(payload, dict):
        raise RemoteError("/api/detect 返回结构异常", "NON_JSON")
    payload = dict(payload)
    payload["server_version"] = status.get("version", "")
    return payload


def render(
    base_url: str,
    inputs: list[str],
    options: dict[str, Any],
    output_dir: str,
    *,
    resume: bool = False,
) -> dict[str, Any]:
    if not inputs:
        raise InvalidInputError("至少需要一个输入文件")
    out_dir = Path(output_dir)
    if not output_dir or not str(output_dir).strip():
        raise InvalidInputError("输出目录不能为空")
    out_dir.mkdir(parents=True, exist_ok=True)

    handles = []
    for name in inputs:
        path = Path(name)
        if not name or not path.is_file():
            raise InvalidInputError(f"输入文件不存在：{name}")
        handles.append((path.name, path.open("rb")))
    try:
        with _client(base_url) as client:
            status = probe(base_url)
            files = [("files", (fname, fh, "application/octet-stream")) for fname, fh in handles]
            created = _request(client, "POST", "/api/render", files=files,
                               data=_render_form(options))
            job_id = str(created.get("job_id", "")) if isinstance(created, dict) else ""
            if not job_id:
                raise RemoteError("服务未返回 job_id", "BUSINESS")

            deadline = time.time() + POLL_TIMEOUT
            job = None
            while time.time() < deadline:
                job = _request(client, "GET", f"/api/jobs/{job_id}")
                if not isinstance(job, dict):
                    raise RemoteError("任务状态响应不是 JSON 对象", "NON_JSON")
                if job.get("status") == "done":
                    break
                if job.get("status") in ("error", "canceled"):
                    raise RemoteError(f"远程任务 {job.get('status')}：{job.get('error')}", "BUSINESS")
                time.sleep(0.3)
            else:
                raise RemoteError(f"远程任务 {job_id} 超时（{POLL_TIMEOUT:.0f}s）", "TIMEOUT")

            results: list[dict[str, Any]] = []
            failures: list[dict[str, str]] = []
            for index, item in enumerate(job.get("results") or []):
                if not item.get("ok"):
                    failures.append({"input": str(item.get("filename")), "error": str(item.get("error"))})
                    continue
                dest = out_dir / core.safe_name(item, index)
                skipped = resume and dest.is_file()
                if not skipped:
                    # download 是二进制端点，不能用统一 _request 的 JSON 分支。
                    try:
                        response = client.get(f"/api/jobs/{job_id}/download", params={"index": index})
                    except httpx.TimeoutException as exc:
                        raise RemoteError("下载结果超时", "TIMEOUT") from exc
                    except Exception as exc:
                        raise RemoteError(f"下载结果失败：{exc}", "UNAVAILABLE") from exc
                    if response.status_code >= 400:
                        raise RemoteError(f"下载结果 HTTP {response.status_code}",
                                          _reason_for(response.status_code))
                    blob = response.content
                    dest.write_bytes(blob)
                results.append({
                    "input": str(item.get("filename")),
                    "output": str(dest.resolve()),
                    "width": item.get("width"), "height": item.get("height"),
                    "dpi": item.get("dpi"), "format": item.get("format"),
                    "bytes": len(blob) if not skipped else dest.stat().st_size,
                    "skipped": skipped,
                })
    finally:
        for _, fh in handles:
            fh.close()

    record_results = [
        {**result, "output": Path(str(result["output"])).name} for result in results
    ]
    record = job_store.create(
        "remote",
        {
            "inputs": [Path(name).name for name in inputs],
            "output_dir": out_dir.name or ".",
            "server": _server_origin(base_url, allow_remote=True),
            "server_job_id": job_id,
            "params": _render_form(options),
        },
    )
    job_store.update(record["job_id"], status="done", finished_at=time.time(),
                     results=record_results, failures=failures)
    payload = {
        "mode": "remote", "job_id": record["job_id"], "server_job_id": job_id,
        "server_url": base_url, "server_version": status.get("version", ""),
        "output_dir": str(out_dir.resolve()), "succeeded": len(results),
        "failed": len(failures), "results": results, "failures": failures,
    }
    if not results and failures:
        raise RenderFailure(payload, "BUSINESS", failures[0]["error"])
    return payload


def jobs_show(base_url: str, job_id: str) -> dict[str, Any]:
    probe(base_url)
    with _client(base_url) as client:
        return _request(client, "GET", f"/api/jobs/{job_id}")


def jobs_cancel(base_url: str, job_id: str) -> dict[str, Any]:
    probe(base_url)
    with _client(base_url) as client:
        return _request(client, "POST", f"/api/jobs/{job_id}/cancel")


def jobs_download(base_url: str, job_id: str, output_dir: str, index: int | None) -> dict[str, Any]:
    probe(base_url)
    out_dir = Path(output_dir)
    if not output_dir or not str(output_dir).strip():
        raise InvalidInputError("输出目录不能为空")
    out_dir.mkdir(parents=True, exist_ok=True)
    info = jobs_show(base_url, job_id)
    with _client(base_url) as client:
        try:
            response = client.get(f"/api/jobs/{job_id}/download", params={"index": index} if index is not None else None)
        except httpx.TimeoutException as exc:
            raise RemoteError("下载任务结果超时", "TIMEOUT") from exc
        except Exception as exc:
            raise RemoteError(f"下载任务结果失败：{exc}", "UNAVAILABLE") from exc
    if response.status_code >= 400:
        raise RemoteError(f"下载任务结果 HTTP {response.status_code}", _reason_for(response.status_code))
    if index is not None:
        name = f"{job_id}_{index}.bin"
    else:
        oks = [r for r in (info.get("results") or []) if r.get("ok")]
        name = core.safe_name(oks[0], 0) if len(oks) == 1 else f"{job_id}.zip"
    dest = out_dir / name
    dest.write_bytes(response.content)
    return {"job_id": job_id, "mode": "remote", "output": str(dest.resolve()), "bytes": dest.stat().st_size}


def jobs_thumb(base_url: str, job_id: str, index: int, output_path: str) -> dict[str, Any]:
    probe(base_url)
    if not output_path or not output_path.strip():
        raise InvalidInputError("缩略图输出路径不能为空")
    with _client(base_url) as client:
        try:
            response = client.get(f"/api/jobs/{job_id}/thumb", params={"index": index})
        except httpx.TimeoutException as exc:
            raise RemoteError("下载缩略图超时", "TIMEOUT") from exc
        except Exception as exc:
            raise RemoteError(f"下载缩略图失败：{exc}", "UNAVAILABLE") from exc
    if response.status_code >= 400:
        raise RemoteError(f"下载缩略图 HTTP {response.status_code}", _reason_for(response.status_code))
    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(response.content)
    return {"job_id": job_id, "output": str(dest.resolve()), "bytes": dest.stat().st_size}


def presets(base_url: str) -> dict[str, Any]:
    probe(base_url)
    with _client(base_url) as client:
        return _request(client, "GET", "/api/presets")


def system_status(base_url: str) -> dict[str, Any]:
    return probe(base_url)
