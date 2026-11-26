"""ModelManager 单例回归：重复构造不得清空 session/detector 缓存。"""

from __future__ import annotations

from idphoto.models import ModelManager


def test_singleton_keeps_cached_sessions() -> None:
    first = ModelManager()
    sentinel_detector = object()
    sentinel_session = object()
    first._detector = sentinel_detector  # type: ignore[assignment]
    first._session = sentinel_session  # type: ignore[assignment]

    second = ModelManager()
    assert second is first
    assert second._detector is sentinel_detector
    assert second._session is sentinel_session


def test_engine_dispatch_table_is_registered() -> None:
    from idphoto.models import ENGINE_DISPATCH

    assert set(ENGINE_DISPATCH) == {"modnet", "mtcnn"}
    for method in ENGINE_DISPATCH.values():
        assert hasattr(ModelManager(), method)
