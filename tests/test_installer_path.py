"""NSIS PATH 增删算法的等价语言模拟（不调用 cmd.exe / 注册表）。

与 scripts/installer/setup.nsi 的 AddToUserPath / un.RemoveFromUserPath 一一对应：
先用分号把 PATH 全包围，再按 `;<条目>;` 精确匹配，最后折叠重复分号并去掉首尾分隔符。
NSIS 的 StrStr / UnStrStr 区分大小写，模拟保持同样语义。
"""

from __future__ import annotations

import os
import tempfile

# 合成夹具：按本机环境动态拼出同形态安装目录，源码不写死机器路径。
_ENTRY_ROOT = os.environ.get("LOCALAPPDATA", tempfile.gettempdir()).rstrip("\\")
ENTRY = _ENTRY_ROOT + r"\Programs\IDPhoto-Mini"


def add_to_user_path(path: str, entry: str = ENTRY) -> tuple[str, bool]:
    """返回 (新 PATH, 是否发生写入)。entry 为空时不做任何事。"""
    if not entry:
        return path, False
    if f";{entry};" in f";{path};":
        return path, False
    if not path:
        return entry, True
    return path + ("" if path.endswith(";") else ";") + entry, True


def remove_from_user_path(path: str, entry: str = ENTRY) -> tuple[str, bool]:
    """返回 (新 PATH, 是否发生写入)。只删除完整条目，不碰相似前缀。"""
    if not entry:
        return path, False
    wrapped = f";{path};"
    if f";{entry};" not in wrapped:
        return path, False
    wrapped = wrapped.replace(f";{entry};", ";")
    while ";;" in wrapped:
        wrapped = wrapped.replace(";;", ";")
    if wrapped.startswith(";"):
        wrapped = wrapped[1:]
    if wrapped.endswith(";"):
        wrapped = wrapped[:-1]
    return wrapped, True


def test_empty_path_adds_entry() -> None:
    assert add_to_user_path("") == (ENTRY, True)


def test_duplicate_add_is_idempotent() -> None:
    once, changed = add_to_user_path("")
    assert changed is True
    twice, changed = add_to_user_path(once)
    assert (twice, changed) == (once, False)


def test_trailing_separator_is_not_doubled() -> None:
    assert add_to_user_path(r"C:\Tools;") == (r"C:\Tools;" + ENTRY, True)


def test_entry_in_middle_is_not_duplicated() -> None:
    path = rf"C:\A;{ENTRY};C:\B"
    assert add_to_user_path(path) == (path, False)


def test_case_variant_is_a_distinct_entry() -> None:
    # NSIS StrStr 区分大小写：大小写不同的路径不会被当成同一条目。
    lowered = ENTRY.lower()
    assert add_to_user_path(lowered) == (lowered + ";" + ENTRY, True)


def test_empty_entry_is_noop() -> None:
    assert add_to_user_path("C:\\Tools", "") == ("C:\\Tools", False)
    assert remove_from_user_path("C:\\Tools", "") == ("C:\\Tools", False)


def test_uninstall_removes_only_exact_entry() -> None:
    path = rf"C:\A;{ENTRY};C:\B"
    assert remove_from_user_path(path) == (r"C:\A;C:\B", True)


def test_uninstall_keeps_similar_prefix_paths() -> None:
    similar = ENTRY + "-Extra"
    path = rf"C:\A;{similar};{ENTRY};C:\B"
    assert remove_from_user_path(path) == (rf"C:\A;{similar};C:\B", True)


def test_uninstall_of_first_and_last_entry() -> None:
    assert remove_from_user_path(ENTRY + r";C:\B") == (r"C:\B", True)
    assert remove_from_user_path(r"C:\A;" + ENTRY) == (r"C:\A", True)
    assert remove_from_user_path(ENTRY) == ("", True)


def test_uninstall_without_entry_does_not_rewrite() -> None:
    assert remove_from_user_path(r"C:\A;C:\B") == (r"C:\A;C:\B", False)
