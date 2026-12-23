"""Integration: real bootstraps under the health loop policy."""

from __future__ import annotations

import json
import os
import signal
import sys
import time

import pytest

from hearthphoenix.bootstrap_handle import BootstrapHandle
from hearthphoenix.fleet import FleetManager
from hearthphoenix.fleet_health import FleetHealthLoop, read_health
from hearthphoenix.health import HealthResult, HealthStatus

DAEMON = [sys.executable, "-c", "import time; time.sleep(600)"]


def _wait(pred, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.05)
    return False


def _kill_all(fleet, loop):
    for name in fleet.services():
        d = fleet.root / name
        try:
            st = BootstrapHandle.attach(d).state()
        except Exception:
            continue
        for pid in (st.get("bootstrap_pid"),):
            if pid:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
        pg = (st.get("daemon") or {}).get("pgid")
        if pg:
            try:
                os.killpg(pg, signal.SIGKILL)
            except OSError:
                pass
    for h in list(loop.relaunched.values()) + list(fleet._handles.values()):
        if h.proc is not None:
            try:
                h.proc.kill()
            except OSError:
                pass
            h.proc.wait(5)


@pytest.fixture
def env(tmp_path):
    fleet = FleetManager(tmp_path / "fleet")
    loop = FleetHealthLoop(fleet, grace=0.0)
    try:
        yield fleet, loop
    finally:
        _kill_all(fleet, loop)
        time.sleep(0.2)


def _launch(fleet, name, respawn="auto"):
    h = fleet.launch(name, DAEMON, respawn=respawn, graceful_timeout=1.0)
    assert _wait(lambda: h.generation() >= 1 and h.daemon_alive())
    return h


def _kill_bootstrap(h):
    h.proc.send_signal(signal.SIGKILL)
    h.proc.wait(5)


def test_unhealthy_restarted_generation_delta_1(env):
    fleet, loop = env
    h = _launch(fleet, "a")
    loop.unhealthy_threshold = 1
    loop.register("a", lambda: HealthResult(status=HealthStatus.UNHEALTHY))
    loop.tick()
    assert _wait(lambda: h.generation() == 2)
    time.sleep(0.5)
    assert h.generation() == 2


def test_bootstrap_death_resurrected_generation_continues(env):
    fleet, loop = env
    h = _launch(fleet, "a")
    old_daemon = h.daemon_pid
    _kill_bootstrap(h)
    assert not BootstrapHandle.attach(fleet.root / "a").bootstrap_alive()
    loop.tick()
    assert "a" in loop.relaunched
    a = BootstrapHandle.attach(fleet.root / "a")
    assert _wait(lambda: a.generation() == 2 and a.daemon_alive())
    assert a.daemon_pid != old_daemon
    assert _wait(lambda: not os.path.exists(f"/proc/{old_daemon}")
                 or open(f"/proc/{old_daemon}/stat").read().split()[2] == "Z")
    rec = json.loads((fleet.root / "a" / "recovery.json").read_text())
    assert (rec["rung"], rec["attempts"]) == ("restart", 1)  # one failure (F16)
    loop.tick()
    assert read_health(fleet.root / "a")["status"] == "healthy"


def test_hold_mode_bootstrap_death_report_only(env):
    fleet, loop = env
    h = _launch(fleet, "h", respawn="hold")
    _kill_bootstrap(h)
    loop.tick(); loop.tick()
    assert loop.relaunched == {}
    assert BootstrapHandle.attach(fleet.root / "h").generation() == 1
    assert read_health(fleet.root / "h") is not None
