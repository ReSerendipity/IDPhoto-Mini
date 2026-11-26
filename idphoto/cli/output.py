"""CLI 输出契约：Result 信封 + Human/JSON 双渲染 + 语义化退出码。

stdout 只承载结果数据；日志/警告一律走 stderr。
`--json` 模式下先调用 `begin_json_mode()` 再导入业务模块，避免依赖的 print 污染 JSON。
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from typing import Any, Callable

EXIT_OK = 0
EXIT_BUSINESS_ERROR = 1
EXIT_USAGE_ERROR = 2
EXIT_NOT_READY = 3

# 与 HTTP _map_error 的 code 保持一致；人脸不可靠也前移为 NOT_READY(3)。
_ERROR_CODE_EXIT: dict[str, int] = {
    "NOT_READY": EXIT_NOT_READY,
    "FACE_DETECTION": EXIT_NOT_READY,
    "USAGE_ERROR": EXIT_USAGE_ERROR,
    "INVALID_INPUT": EXIT_USAGE_ERROR,
    "NOT_FOUND": EXIT_BUSINESS_ERROR,
    "CONFLICT": EXIT_BUSINESS_ERROR,
    "TIMEOUT": EXIT_BUSINESS_ERROR,
}


@dataclass
class Result:
    ok: bool = True
    data: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    error_code: str = "INTERNAL"
    warnings: list[str] = field(default_factory=list)
    command: str = ""

    @classmethod
    def success(cls, data: dict[str, Any] | None = None, **kwargs: Any) -> "Result":
        return cls(ok=True, data=dict(data or {}), **kwargs)

    @classmethod
    def failure(cls, error: str, error_code: str = "INTERNAL", **kwargs: Any) -> "Result":
        return cls(ok=False, error=error, error_code=error_code, **kwargs)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"ok": self.ok, "command": self.command}
        if self.ok:
            payload["data"] = self.data
        else:
            payload["error"] = self.error
            payload["error_code"] = self.error_code
        if self.warnings:
            payload["warnings"] = self.warnings
        return payload

    def exit_code(self) -> int:
        if self.ok:
            return EXIT_OK
        return _ERROR_CODE_EXIT.get(self.error_code, EXIT_BUSINESS_ERROR)


_ORIGINAL_STDOUT: Any = None


def begin_json_mode() -> None:
    """把业务 import/推理期的 stdout 重定向到 stderr（可重复调用）。"""
    global _ORIGINAL_STDOUT
    if _ORIGINAL_STDOUT is None:
        _ORIGINAL_STDOUT = sys.stdout
        sys.stdout = sys.stderr


def end_json_mode() -> None:
    global _ORIGINAL_STDOUT
    if _ORIGINAL_STDOUT is not None:
        sys.stdout = _ORIGINAL_STDOUT
        _ORIGINAL_STDOUT = None


def _result_stream() -> Any:
    return _ORIGINAL_STDOUT if _ORIGINAL_STDOUT is not None else sys.stdout


def emit(result: Result, as_json: bool, human_formatter: Callable[[Result], None] | None = None) -> int:
    """渲染结果并返回进程退出码。JSON 输出保证可被 json.loads 严格解析。"""
    if as_json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, sort_keys=False), file=_result_stream())
    elif human_formatter is not None:
        human_formatter(result)
    elif result.ok:
        for key, value in result.data.items():
            print(f"{key}: {value}")
    else:
        print(f"错误: {result.error}", file=sys.stderr)
        print(f"错误码: {result.error_code}", file=sys.stderr)
    return result.exit_code()


def warning(message: str, as_json: bool) -> None:
    """降级/提示信息：JSON 模式也只写 stderr，不污染结果。"""
    print(f"[警告] {message}", file=sys.stderr)
    if as_json:
        # JSON 结果里也留一份，方便 agent 从信封判断发生过降级。
        _DEFERRED_WARNINGS.append(message)


_DEFERRED_WARNINGS: list[str] = []


def take_warnings() -> list[str]:
    out = list(_DEFERRED_WARNINGS)
    _DEFERRED_WARNINGS.clear()
    return out


__all__ = [
    "EXIT_OK",
    "EXIT_BUSINESS_ERROR",
    "EXIT_USAGE_ERROR",
    "EXIT_NOT_READY",
    "Result",
    "begin_json_mode",
    "end_json_mode",
    "emit",
    "warning",
    "take_warnings",
]
