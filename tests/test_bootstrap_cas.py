"""expect_generation CAS on FIFO commands (fleet spec 3.2, 5.4)."""

from __future__ import annotations

import json
import logging

import pytest

from hearthphoenix.bootstrap import Bootstrap


@pytest.fixture
def bs(tmp_path, monkeypatch):
    b = Bootstrap(["true"], tmp_path / "fifo", tmp_path / "state.json")
    b.calls = []
    monkeypatch.setattr(b, "_spawn_daemon", lambda: b.calls.append("spawn"))
    monkeypatch.setattr(b, "_kill_daemon", lambda: b.calls.append("kill"))
    monkeypatch.setattr(b, "_write_state", lambda: None)
    b.generation, b.status, b.daemon_pid = 3, "running", 42
    return b


@pytest.mark.parametrize("cmd", ["restart", "stop", "spawn"])
def test_stale_generation_noops_at_info(bs, cmd, caplog):
    bs.status = "stopped" if cmd == "spawn" else "running"
    with caplog.at_level(logging.INFO, logger="hearthphoenix.bootstrap"):
        bs._handle(json.dumps({"cmd": cmd, "expect_generation": 2}).encode())
    assert bs.calls == []
    rec = [r for r in caplog.records if "expect_generation" in r.getMessage()]
    assert rec and rec[0].levelno == logging.INFO


def test_current_generation_restarts(bs):
    bs._handle(b'{"cmd": "restart", "expect_generation": 3}')
    assert bs.calls == ["kill", "spawn"]


def test_current_generation_stops(bs):
    bs._handle(b'{"cmd": "stop", "expect_generation": 3}')
    assert bs.calls == ["kill"] and bs.status == "stopped"
