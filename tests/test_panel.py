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


def test_status_carries_the_explain_line(server):
    st = server("GET", "/api/status")[1]
    assert "explain" in st and st["job"] == {"running": False, "steps": []}


def test_empty_gpu_stops_every_workload_and_skips_the_wait(cfg, monkeypatch):
    import time

    from test_service import FakeWorkload as FW

    from aigovernor import winapi

    monkeypatch.setattr(winapi, "gpu_memory", lambda: ({}, 0.0))
    primary, second = FW("My model", role="primary"), FW("LM Studio")
    svc = service.Service(
        cfg,
        games=FakeGames(),
        gpu=FakeGpu(),
        users=FakeUsers(),
        primary=primary,
        secondaries=[second],
    )
    state.set_override("gpu_mine", by="test")
    p = panel.Panel(cfg, svc)
    p.empty()
    t0 = time.time()
    while p.job["running"] and time.time() - t0 < 10:
        time.sleep(0.05)
    assert not primary.on and not second.on
    ov = state.read_override()
    assert ov["mode"] == "gpu_mine" and ov.get("resume_now")
    assert "still yours" in p.job["steps"][-1]


def test_empty_gpu_needs_the_header(server):
    assert server("POST", "/api/empty", {}, headers={"X-Governor": None})[0] == 403
