"""Unit tests for FleetManager unified status payload and status_* views."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import pytest

from hearthphoenix.fleet import FleetManager, classify_status
from hearthphoenix.mcp_schema import generate_tools
from hearthphoenix.procid import proc_start_jiffies

ME = os.getpid()
MY_JIFFIES = proc_start_jiffies(ME)
DEAD_PID = 2**22 - 7  # above default pid_max for most systems

KEYS = {"name", "bootstrap_alive", "daemon_alive", "daemon_pid", "restarts",
        "reaped_children", "generation", "respawn", "group", "priority",
        "health", "status"}


def write_service(root: Path, name: str, *, status: str = "running",
                  bootstrap_pid: int = ME, daemon_pid: int | None = ME,
                  jiffies: int | None = MY_JIFFIES, meta: dict | None = None,
                  health: dict | str | None = None,
                  raw_state: str | None = None) -> Path:
    d = root / name
    d.mkdir(mode=0o700)
    if raw_state is not None:
        (d / "state.json").write_text(raw_state)
    else:
        daemon = None if daemon_pid is None else {
            "pid": daemon_pid, "pgid": daemon_pid,
            "start_jiffies": jiffies, "generation": 3}
        (d / "state.json").write_text(json.dumps({
            "bootstrap_pid": bootstrap_pid, "status": status,
            "daemon": daemon, "generation": 3, "respawn": "auto",
            "restarts": 2, "argv": ["x"], "config_hash": None,
            "reaped": [11], "last_exit": None, "held_exit": None,
            "respawn_at": None, "launch_env_hash": "h"}))
    if meta is not None:
        (d / "meta.json").write_text(json.dumps(meta))
    if isinstance(health, str):
        (d / "health.json").write_text(health)
    elif health is not None:
        (d / "health.json").write_text(json.dumps(health))
    return d


def hj(status: str) -> dict:
    return {"status": status, "consecutive_failures": 0,
            "last_check": 1.0, "generation": 3}


@pytest.fixture
def fleet(tmp_path):
    return FleetManager(tmp_path / "fleet")


def build_mixed(fleet):
    r = fleet.root
    write_service(r, "run", meta={"group": "g", "priority": 5},
                  health=hj("healthy"))
    write_service(r, "held", status="held-dead", daemon_pid=DEAD_PID)
    write_service(r, "back", status="backoff", daemon_pid=DEAD_PID)
    write_service(r, "stop", status="stopped", daemon_pid=DEAD_PID)
    write_service(r, "deg", health=hj("degraded"))
    write_service(r, "nobs", bootstrap_pid=DEAD_PID)


def test_unified_payload_fields(fleet):
    build_mixed(fleet)
    p = fleet.status("run")
    assert set(p) == KEYS
    assert p["generation"] == 3 and p["respawn"] == "auto"
    assert p["group"] == "g" and p["priority"] == 5
    assert p["health"] == hj("healthy")
    assert p["status"] == "running"
    assert p["reaped_children"] == [11] and p["restarts"] == 2


def test_filters_never_reshape(fleet):
    build_mixed(fleet)
    full = fleet.status_all()
    assert all(set(v) == KEYS for v in full.values())
    views = {"running": fleet.status_running(),
             "stopped": fleet.status_stopped(),
             "error": fleet.status_error(),
             "degraded": fleet.status_degraded()}
    assert sorted(views["running"]) == ["run"]
    assert sorted(views["error"]) == ["back", "held"]
    assert sorted(views["stopped"]) == ["nobs", "stop"]
    assert sorted(views["degraded"]) == ["deg"]
    for view in views.values():
        for n, p in view.items():
            assert p == full[n]


def test_held_dead_is_error(fleet):
    write_service(fleet.root, "s", status="held-dead", daemon_pid=DEAD_PID)
    assert fleet.status("s")["status"] == "error"


def test_backoff_maps_to_error(fleet):
    write_service(fleet.root, "s", status="backoff", daemon_pid=DEAD_PID)
    assert fleet.status("s")["status"] == "error"


def test_intentional_stop_is_stopped_not_error(fleet):
    write_service(fleet.root, "s", status="stopped", daemon_pid=DEAD_PID)
    assert fleet.status("s")["status"] == "stopped"


def test_mid_update_window_is_stopped_not_error(fleet):
    # bootstrap alive, state still 'running' but daemon gone between kill and spawn
    write_service(fleet.root, "s", status="running", daemon_pid=DEAD_PID)
    assert fleet.status("s")["status"] == "stopped"
    # before first spawn
    write_service(fleet.root, "t", status="stopped", daemon_pid=None)
    assert fleet.status("t")["status"] == "stopped"


def test_no_live_bootstrap_is_stopped(fleet):
    write_service(fleet.root, "s", status="held-dead", bootstrap_pid=DEAD_PID)
    p = fleet.status("s")
    assert p["bootstrap_alive"] is False and p["status"] == "stopped"


def test_pid_reuse_not_alive(fleet):
    write_service(fleet.root, "s", jiffies=(MY_JIFFIES or 0) + 12345)
    p = fleet.status("s")
    assert p["daemon_alive"] is False
    assert p["status"] == "stopped"


def test_degraded_overrides_running(fleet):
    write_service(fleet.root, "s", health=hj("degraded"))
    p = fleet.status("s")
    assert p["daemon_alive"] is True and p["status"] == "degraded"


def test_missing_health_not_degraded(fleet):
    write_service(fleet.root, "s")
    p = fleet.status("s")
    assert p["health"] is None and p["status"] == "running"


def test_unhealthy_is_not_degraded(fleet):
    write_service(fleet.root, "s", health=hj("unhealthy"))
    assert fleet.status("s")["status"] == "running"


def test_corrupt_files_do_not_crash(fleet, caplog):
    caplog.set_level(logging.WARNING)
    write_service(fleet.root, "bad", raw_state="{not json",
                  health="also bad")
    (fleet.root / "bad" / "meta.json").write_text("[[[")
    p = fleet.status("bad")
    assert set(p) == KEYS
    assert p["status"] == "stopped" and p["health"] is None
    assert p["group"] is None and p["priority"] == 0
    assert caplog.records
    write_service(fleet.root, "ok", health="garbage")
    assert fleet.status("ok")["status"] == "running"
    assert set(fleet.status_all()) == {"bad", "ok"}


def test_missing_state_file_does_not_crash(fleet, caplog):
    caplog.set_level(logging.WARNING)
    d = write_service(fleet.root, "s")
    fleet.get("s")  # cache the handle
    (d / "state.json").unlink()
    p = fleet.status("s")
    assert p["status"] == "stopped" and p["daemon_alive"] is False
    assert caplog.records


def test_classify_status_table():
    assert classify_status("running", True, True, None) == "running"
    assert classify_status("held-dead", True, False, None) == "error"
    assert classify_status("backoff", True, False, None) == "error"
    assert classify_status("stopped", True, False, None) == "stopped"
    assert classify_status("running", False, True, None) == "stopped"
    assert classify_status(None, True, False, None) == "stopped"
    assert classify_status("running", True, True, hj("degraded")) == "degraded"


def test_status_views_become_mcp_tools():
    tools = {t["name"]: t for t in generate_tools(FleetManager)}
    for m in ("status_running", "status_stopped", "status_error",
              "status_degraded"):
        assert m in tools
        assert tools[m]["inputSchema"]["type"] == "object"
        assert tools[m]["inputSchema"].get("properties", {}) == {}
        assert tools[m]["description"]
    assert "_status_view" not in tools
    assert "_bootstrap_alive" not in tools
