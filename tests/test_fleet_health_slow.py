"""Real-time policy tests (grace and crash window measured on the clock)."""

from __future__ import annotations

import time

import pytest

from hearthphoenix.bootstrap_handle import BootstrapHandle
from hearthphoenix.fleet import FleetManager
from hearthphoenix.fleet_health import FleetHealthLoop

from test_fleet_health_policy import HEALTHY, UNHEALTHY, make_service, set_gen


@pytest.fixture
def cmds(monkeypatch):
    log = []
    monkeypatch.setattr(BootstrapHandle, "restart",
                        lambda self, wait=True, timeout=10.0, expect_generation=None:
                        log.append(("restart", expect_generation)))
    monkeypatch.setattr(BootstrapHandle, "stop",
                        lambda self, expect_generation=None, wait=True, timeout=15.0:
                        log.append(("stop", expect_generation)))
    return log


def test_grace_elapses_in_real_time(tmp_path, cmds):
    fleet = FleetManager(tmp_path / "f")
    make_service(fleet.root, "a")
    loop = FleetHealthLoop(fleet, grace=0.6)
    loop.register("a", lambda: UNHEALTHY)
    for _ in range(5):
        loop.tick()
    assert cmds == []
    time.sleep(0.7)
    loop.tick()
    assert cmds == [("restart", 1)]


def test_crash_window_expiry_prevents_degraded(tmp_path, cmds):
    fleet = FleetManager(tmp_path / "f")
    d = make_service(fleet.root, "a")
    loop = FleetHealthLoop(fleet, grace=0.0, crash_window=0.5)
    loop.register("a", lambda: HEALTHY)
    loop.tick()
    set_gen(d, 3)  # 2 unrequested crashes
    loop.tick()
    time.sleep(0.6)
    set_gen(d, 4)  # third crash outside window
    assert loop.tick()["a"]["status"] == "healthy" and cmds == []
