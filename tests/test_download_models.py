"""模型临时文件字节数/SHA256 硬校验；全程不联网。"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from scripts import download_models


def spec_for(payload: bytes) -> download_models.ModelSpec:
    return {
        "url": "https://example.invalid/model.onnx",
        "filename": "model.onnx",
        "size_mb": 0.0,
        "bytes": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "license": "Apache-2.0",
    }


def test_verify_model_file_accepts_matching_bytes_and_hash(tmp_path):
    path = tmp_path / "model.onnx"
    path.write_bytes(b"verified model")
    download_models.verify_model_file(path, spec_for(b"verified model"))


def test_download_rejects_bad_size_and_preserves_old_weight(tmp_path, monkeypatch):
    target = tmp_path / "model.onnx"
    target.write_bytes(b"old weight")

    def fake_retrieve(url, tmp, reporthook=None):
        Path(tmp).write_bytes(b"bad")

    monkeypatch.setattr(download_models.urllib.request, "urlretrieve", fake_retrieve)
    with pytest.raises(ValueError, match="字节数不匹配"):
        download_models.download("https://example.invalid", target, spec_for(b"good"))
    assert target.read_bytes() == b"old weight"
    assert not target.with_suffix(".onnx.part").exists()


def test_force_download_still_rejects_bad_hash_and_preserves_old_weight(tmp_path, monkeypatch):
    target = tmp_path / "model.onnx"
    target.write_bytes(b"old weight")
    spec = spec_for(b"good")
    monkeypatch.setitem(download_models.MODELS, "fake", spec)

    def fake_retrieve(url, tmp, reporthook=None):
        Path(tmp).write_bytes(b"bad!")

    monkeypatch.setattr(download_models.urllib.request, "urlretrieve", fake_retrieve)
    monkeypatch.setattr(
        download_models.sys,
        "argv",
        ["download_models.py", "--model", "fake", "--dest", str(tmp_path), "--force"],
    )
    assert download_models.main() == 1
    assert target.read_bytes() == b"old weight"
    assert not target.with_suffix(".onnx.part").exists()


def test_download_replaces_only_after_successful_validation(tmp_path, monkeypatch):
    target = tmp_path / "model.onnx"
    target.write_bytes(b"old weight")

    def fake_retrieve(url, tmp, reporthook=None):
        Path(tmp).write_bytes(b"verified model")

    monkeypatch.setattr(download_models.urllib.request, "urlretrieve", fake_retrieve)
    download_models.download("https://example.invalid", target, spec_for(b"verified model"))
    assert target.read_bytes() == b"verified model"
    assert not target.with_suffix(".onnx.part").exists()
