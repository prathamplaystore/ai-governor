"""The panel's HTTP API on a real local port: security checks and every write."""

import http.client
import json
import socket

import pytest
from test_service import FakeGames, FakeGpu, FakeUsers, FakeWorkload

from aigovernor import config, panel, service, state


@pytest.fixture
def server(cfg):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    cfg["panel_port"] = port
    svc = service.Service(
        cfg,
        games=FakeGames(),
        gpu=FakeGpu(),
        users=FakeUsers(),
        primary=FakeWorkload("My model", role="primary"),
        secondaries=[],
    )
    assert panel.start(cfg, svc)

    def call(method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        h = {"Host": f"127.0.0.1:{port}", "Content-Type": "application/json", "X-Governor": "1"}
        h.update(headers or {})
        c.request(
            method,
            path,
            json.dumps(body) if body is not None else None,
            {k: v for k, v in h.items() if v is not None},
        )
        r = c.getresponse()
        data = r.read()
        return r.status, (
            json.loads(data)
            if r.getheader("Content-Type", "").startswith("application/json")
            else data
        )

    return call


def test_page_and_status_are_served(server):
    status, page = server("GET", "/")
    assert status == 200 and b"AI Governor" in page
    status, st = server("GET", "/api/status")
    assert status == 200 and st["label"] == "My model" and st["state"] == "STALE"


def test_a_foreign_host_is_refused(server):
    assert server("GET", "/api/status", headers={"Host": "evil.example:80"})[0] == 403


def test_writes_need_the_governor_header(server):
    assert server("POST", "/api/mode", {"mode": "pause"}, headers={"X-Governor": None})[0] == 403
    assert state.read_override()["mode"] == "auto"


def test_mode_ignore_and_priority_edits(server, cfg):
    assert server("POST", "/api/mode", {"mode": "pause", "minutes": 30})[0] == 200
    assert state.read_override()["mode"] == "pause"
    assert server("POST", "/api/mode", {"mode": "turbo"})[0] == 400
    assert (
        server("POST", "/api/ignore", {"name": "Game Bar.exe", "on": True})[1]["gpu_ignore_apps"][
            -1
        ]
        == "Game Bar.exe"
    )
    assert server("POST", "/api/priority", {"name": "alice", "on": True})[1] == {
        "priority_users": ["alice"]
    }
    assert config.load()["priority_users"] == ["alice"]  # saved to the config file
    assert cfg["priority_users"] == ["alice"]  # and live for the running service
    assert server("POST", "/api/priority", {"name": "  ", "on": True})[0] == 400
    assert server("POST", "/api/priority", {"name": "ALICE", "on": False})[1] == {
        "priority_users": []
    }
