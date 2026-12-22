"""Integration: ordered shutdown, emergency stop_all, stop/restart and
health_all over real bootstraps (spec 5.8, spec_v1.0.0 5.2.1 F0, 5.2.12 F11).

Each daemon records its own name in a shared log when it receives SIGTERM,
so the log order is the order in which the fleet stopped the services.
"""

from __future__ import annotations

import os
import signal
import sys
import time
from pathlib import Path

import pytest

from hearthphoenix import lockfile
from hearthphoenix.bootstrap_handle import BootstrapHandle
from hearthphoenix.fleet import FleetManager
from hearthphoenix.fleet_health import FleetHealthLoop

RECORDER = r"""
import signal, sys, time
name, log, ready = sys.argv[1], sys.argv[2], sys.argv[3]
def on_term(*_):
    with open(log, "a") as f:
        f.write(name + "\n")
    sys.exit(0)
signal.signal(signal.SIGTERM, on_term)
open(ready, "w").close()
while True:
    time.sleep(1)
"""


def _wait(pred, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.05)
    return False


def _force_cleanup(fleet: FleetManager) -> None:
    """Last resort if a test failed before stopping its services."""
    for name in fleet.services():
        try:
            st = BootstrapHandle.attach(fleet.root / name).state()
        except Exception:
            continue
        pgid = (st.get("daemon") or {}).get("pgid")
        for pid in (st.get("bootstrap_pid"),):
            if pid:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
        if pgid:
            try:
                os.killpg(pgid, signal.SIGKILL)
            except OSError:
                pass
    for h in fleet._handles.values():
        if h.proc is not None and h.proc.poll() is None:
            h.proc.kill()
            h.proc.wait(5)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    fleet = FleetManager(tmp_path / "fleet")
    try:
        yield fleet, tmp_path
    finally:
        try:
            fleet.stop_all(timeout=10)
        except Exception:
            _force_cleanup(fleet)


def launch_recorder(fleet, tmp: Path, name: str, **kw):
    ready = tmp / f"{name}.ready"
    cmd = [sys.executable, "-c", RECORDER, name, str(tmp / "order.log"),
           str(ready)]
    h = fleet.launch(name, cmd, graceful_timeout=5.0, cwd=tmp, **kw)
    assert _wait(lambda: ready.exists() and h.daemon_alive()), name
    return h


def read_order(tmp: Path) -> list[str]:
    p = tmp / "order.log"
    return p.read_text().split() if p.exists() else []


def test_mixed_priorities_stop_in_ascending_order(env):
    fleet, tmp = env
    # Groups deliberately sort opposite to priority: group must not matter.
    launch_recorder(fleet, tmp, "db", priority=10, group="aaa")
    launch_recorder(fleet, tmp, "web", priority=0, group="zzz")
    launch_recorder(fleet, tmp, "cache", priority=5, group="aaa")
    launch_recorder(fleet, tmp, "api", priority=0, group="zzz")
    result = fleet.shutdown(timeout=10.0)
    assert read_order(tmp) == ["api", "web", "cache", "db"]
    assert result["order"] == ["api", "web", "cache", "db"]
    assert result["stopped"] == ["api", "web", "cache", "db"]
    assert result["skipped"] == []
    statuses = fleet.status_all()
    for name, st in statuses.items():
        assert not st["bootstrap_alive"], name
        assert not st["daemon_alive"], name
        assert st["status"] == "stopped", name
    for h in fleet._handles.values():
        assert h.proc.returncode == 0


def test_owned_hold_service_stops_after_its_supervisor(env):
    fleet, tmp = env
    launch_recorder(fleet, tmp, "worker", priority=0, respawn="hold")
    launch_recorder(fleet, tmp, "sup", priority=5)
    launch_recorder(fleet, tmp, "db", priority=10)
    token = lockfile.new_token()
    assert lockfile.claim(fleet.root / "worker" / "owner.lock",
                          lockfile.current_procid(), token)
    try:
        result = fleet.shutdown(timeout=10.0)
    finally:
        lockfile.release(fleet.root / "worker" / "owner.lock", token)
    assert read_order(tmp) == ["sup", "db", "worker"]
    assert result["order"] == ["sup", "db", "worker"]


def test_shutdown_skips_already_stopped_service(env):
    fleet, tmp = env
    launch_recorder(fleet, tmp, "a", priority=0)
    launch_recorder(fleet, tmp, "b", priority=1)
    fleet.stop("a", timeout=10.0)
    result = fleet.shutdown(timeout=10.0)
    assert result == {"order": ["a", "b"], "stopped": ["b"], "skipped": ["a"]}
    assert read_order(tmp) == ["a", "b"]


def test_stop_all_emergency_stops_everything(env):
    fleet, tmp = env
    for name, prio in [("x", 3), ("y", 0), ("z", 9)]:
        launch_recorder(fleet, tmp, name, priority=prio)
    fleet.stop_all(timeout=10.0)
    assert sorted(read_order(tmp)) == ["x", "y", "z"]
    assert all(not s["bootstrap_alive"] for s in fleet.status_all().values())


def test_stop_then_restart_resurrects_from_meta(env):
    fleet, tmp = env
    h = launch_recorder(fleet, tmp, "svc", priority=2, group="g")
    gen = h.generation()
    fleet.stop("svc", timeout=10.0)
    st = fleet.status("svc")
    assert not st["bootstrap_alive"] and st["status"] == "stopped"
    (tmp / "svc.ready").unlink()
    pid = fleet.restart("svc", timeout=10.0)
    assert _wait(lambda: (tmp / "svc.ready").exists())
    st = fleet.status("svc")
    assert st["bootstrap_alive"] and st["daemon_alive"]
    assert st["status"] == "running"
    assert st["daemon_pid"] == pid
    assert st["generation"] == gen + 1
    assert st["group"] == "g" and st["priority"] == 2
    new = fleet.get("svc")
    assert new is not h and new.proc.pid != h.proc.pid
    fleet.stop("svc", timeout=10.0)
    assert read_order(tmp) == ["svc", "svc"]


def test_restart_after_stop_from_fresh_manager(env):
    fleet, tmp = env
    launch_recorder(fleet, tmp, "svc")
    fleet.stop("svc", timeout=10.0)
    other = FleetManager(fleet.root)
    pid = other.restart("svc", timeout=10.0)
    assert other.status("svc")["daemon_pid"] == pid
    assert other.status("svc")["status"] == "running"
    other.stop("svc", timeout=10.0)
    assert not other.status("svc")["bootstrap_alive"]


def test_stop_keep_bootstrap_then_restart(env):
    fleet, tmp = env
    h = launch_recorder(fleet, tmp, "svc")
    bpid = h.proc.pid
    old = h.daemon_pid
    fleet.stop("svc", keep_bootstrap=True, timeout=10.0)
    st = fleet.status("svc")
    assert st["bootstrap_alive"] and not st["daemon_alive"]
    assert st["status"] == "stopped"
    assert h.state()["status"] == "stopped"
    fleet.stop("svc", keep_bootstrap=True, timeout=1.0)  # idempotent
    new = fleet.restart("svc", timeout=10.0)
    assert new != old
    assert fleet.get("svc").proc.pid == bpid  # same bootstrap
    assert fleet.status("svc")["status"] == "running"


def test_health_all_reflects_loop_and_omits_unwatched(env):
    fleet, tmp = env
    launch_recorder(fleet, tmp, "watched")
    FleetHealthLoop(fleet, grace=0.0).tick()
    launch_recorder(fleet, tmp, "unwatched")
    out = fleet.health_all()
    assert set(out) == {"watched", "unwatched"}
    assert out["watched"]["status"] == "healthy"
    assert out["watched"]["generation"] == 1
    assert out["unwatched"] is None
