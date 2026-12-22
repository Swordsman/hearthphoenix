"""Real-time policy tests (grace measured on the clock).

The crash-window test (F14 c) is superseded by the F16 ladder; its
replacement, test_stable_run_resets_ladder_real_time, is in
tests/test_fleet_recovery.py.
"""

from __future__ import annotations

import time

import pytest

from hearthphoenix.bootstrap_handle import BootstrapHandle
from hearthphoenix.fleet import FleetManager
from hearthphoenix.fleet_health import FleetHealthLoop

from test_fleet_health_policy import UNHEALTHY, make_service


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


