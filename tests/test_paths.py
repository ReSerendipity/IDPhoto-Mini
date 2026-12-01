"""路径解析测试：环境变量覆盖优先于仓库默认值。"""

from __future__ import annotations

import importlib
from pathlib import Path


def test_defaults_point_into_repo(monkeypatch) -> None:
    import idphoto.paths as paths

    # 显式清除外部覆盖，默认值契约不随测试进程的数据隔离方式变化。
    with monkeypatch.context() as patch:
        patch.delenv("IDPHOTO_WEIGHTS_DIR", raising=False)
        patch.delenv("IDPHOTO_DATA_DIR", raising=False)
        importlib.reload(paths)
        assert paths.REPO_ROOT == Path(__file__).resolve().parent.parent
        assert paths.WEIGHTS_DIR == paths.REPO_ROOT / "weights"
        assert paths.DATA_DIR == paths.REPO_ROOT / "data"
    importlib.reload(paths)


def test_env_overrides_win(monkeypatch, tmp_path) -> None:
    import idphoto.paths as paths

    monkeypatch.setenv("IDPHOTO_WEIGHTS_DIR", str(tmp_path / "w"))
    monkeypatch.setenv("IDPHOTO_DATA_DIR", str(tmp_path / "d"))
    importlib.reload(paths)
    assert paths.WEIGHTS_DIR == tmp_path / "w"
    assert paths.DATA_DIR == tmp_path / "d"
    assert paths.ensure_data_dir() == tmp_path / "d"
    assert (tmp_path / "d").is_dir()

    # 复原模块状态，避免影响同进程其它用例
    monkeypatch.delenv("IDPHOTO_WEIGHTS_DIR")
    monkeypatch.delenv("IDPHOTO_DATA_DIR")
    importlib.reload(paths)
