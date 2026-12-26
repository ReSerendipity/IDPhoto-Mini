"""IDP-03：CLI 重跑命令与远程 POST 契约。"""
from __future__ import annotations

from idphoto.cli import remote
from idphoto.cli.app import build_parser


class _Resp:
    status_code = 200
    headers = {"Content-Type": "application/json"}

    def json(self):
        return {"job": {"job_id": "job-2"}, "state": "pending"}


class _Client:
    def __init__(self):
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def request(self, method, path, files=None, data=None):
        self.calls.append((method, path))
        return _Resp()


def test_jobs_rerun_parser_accepts_job_id():
    args = build_parser().parse_args(["jobs", "rerun", "job-1"])
    assert args.command == "jobs"
    assert args.action == "rerun"
    assert args.job_id == "job-1"


def test_jobs_rerun_posts_to_api(monkeypatch):
    client = _Client()
    monkeypatch.setattr(remote, "probe", lambda base: None)
    monkeypatch.setattr(remote, "_client", lambda base: client)
    payload = remote.jobs_rerun("http://127.0.0.1:1", "job-1")
    assert payload["state"] == "pending"
    assert client.calls == [("POST", "/api/jobs/job-1/rerun")]
