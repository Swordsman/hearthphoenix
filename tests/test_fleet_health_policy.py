"""Unit tests for the FleetHealthLoop restart policy (no real processes)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from hearthphoenix import fleet_health
from hearthphoenix.bootstrap_handle import BootstrapHandle
from hearthphoenix.fleet import FleetManager
from hearthphoenix.fleet_health import FleetHealthLoop, read_health
from hearthphoenix.health import HealthResult, HealthStatus

HEALTHY = HealthResult(status=HealthStatus.HEALTHY)
UNHEALTHY = HealthResult(status=HealthStatus.UNHEALTHY)
DEAD_PID = 999999


def make_service(root: Path, name: str, *, generation: int = 1,
                 respawn: str = "auto", status: str = "running",
                 bootstrap_alive: bool = True, meta: dict | None = None) -> Path:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    state = {
        "bootstrap_pid": os.getpid() if bootstrap_alive else DEAD_PID,
        "status": status,
        "daemon": {"pid": DEAD_PID, "pgid": DEAD_PID, "start_jiffies": 1,
                   "generation": generation},
        "generation": generation, "respawn": respawn,
        "restarts": generation - 1, "argv": ["x"], "config_hash": None,
        "reaped": [], "last_exit": None, "held_exit": None, "respawn_at": None,
        "launch_env_hash": "0" * 64,
    }
    (d / "state.json").write_text(json.dumps(state))
    if meta is not None:
        (d / "meta.json").write_text(json.dumps(meta))
    return d


def set_gen(d: Path, gen: int) -> None:
    st = json.loads((d / "state.json").read_text())
    st["generation"] = gen
    st["daemon"]["generation"] = gen
    (d / "state.json").write_text(json.dumps(st))


@pytest.fixture
def fleet(tmp_path):
    return FleetManager(tmp_path / "fleet")


@pytest.fixture
def cmds(monkeypatch):
    """Record FIFO commands and launches instead of performing them."""
    log: list[tuple] = []

    def restart(self, wait=True, timeout=10.0, expect_generation=None):
        log.append(("restart", expect_generation))

    def stop(self, expect_generation=None, wait=True, timeout=15.0):
        log.append(("stop", expect_generation))

    def launch(cls, daemon_cmd, run_dir, graceful_timeout=30.0,
               respawn="auto", env=None, cwd=None, config_hash=None):
        log.append(("launch", list(daemon_cmd), graceful_timeout, respawn,
                    None if env is None else env.get("HP_X"), cwd))
        return BootstrapHandle(Path(run_dir) / "control.fifo",
                               Path(run_dir) / "state.json")

    monkeypatch.setattr(BootstrapHandle, "restart", restart)
    monkeypatch.setattr(BootstrapHandle, "stop", stop)
    monkeypatch.setattr(BootstrapHandle, "launch", classmethod(launch))
    return log


def loop_for(fleet, name, result, **kw):
    kw.setdefault("grace", 0.0)
    loop = FleetHealthLoop(fleet, **kw)
    loop.register(name, lambda: result[0])
    return loop


def test_defaults_exact(fleet):
    loop = FleetHealthLoop(fleet)
    assert (loop.interval, loop.unhealthy_threshold, loop.grace,
            loop.crash_threshold, loop.crash_window) == (10.0, 3, 30.0, 3, 600.0)


def test_threshold_restart_cas_guarded(fleet, cmds):
    """Fixture unhealthy-restarted: restart sent with the observed generation."""
    make_service(fleet.root, "a", generation=4)
    r = [UNHEALTHY]
    loop = loop_for(fleet, "a", r)
    loop.tick()
    loop.tick()
    assert cmds == []
    rec = loop.tick()["a"]
    assert cmds == [("restart", 4)]
    assert rec["status"] == "unhealthy" and rec["consecutive_failures"] == 3
    loop.tick()  # restart pending (generation not yet changed): no duplicate
    assert cmds == [("restart", 4)]


def test_counter_resets_on_healthy(fleet, cmds):
    make_service(fleet.root, "a")
    r = [UNHEALTHY]
    loop = loop_for(fleet, "a", r)
    loop.tick(); loop.tick()
    r[0] = HEALTHY
    assert loop.tick()["a"]["consecutive_failures"] == 0
    r[0] = UNHEALTHY
    loop.tick(); loop.tick()
    assert cmds == []
    loop.tick()
    assert cmds == [("restart", 1)]


def test_counter_resets_on_generation_change(fleet, cmds):
    d = make_service(fleet.root, "a")
    r = [UNHEALTHY]
    loop = loop_for(fleet, "a", r)
    loop.tick(); loop.tick()
    set_gen(d, 2)
    assert loop.tick()["a"]["consecutive_failures"] == 1
    loop.tick()
    assert not any(c[0] == "restart" for c in cmds)
    loop.tick()
    assert ("restart", 2) in cmds


def test_grace_from_first_observation_gen1(fleet, cmds):
    """A slow starter at generation 1 is not restarted inside grace."""
    make_service(fleet.root, "a", generation=1)
    r = [UNHEALTHY]
    loop = loop_for(fleet, "a", r, grace=3600.0)
    for _ in range(10):
        rec = loop.tick()["a"]
    assert cmds == [] and rec["status"] == "unhealthy"
    loop._grace_until["a"] = 0.0  # grace elapsed
    loop.tick()
    assert cmds == [("restart", 1)]


def test_grace_after_generation_change(fleet, cmds):
    d = make_service(fleet.root, "a")
    r = [UNHEALTHY]
    loop = loop_for(fleet, "a", r)
    loop.grace = 3600.0
    loop._grace_until["a"] = 0.0
    loop.tick()
    set_gen(d, 2)
    for _ in range(5):
        loop.tick()
    assert not any(c[0] == "restart" for c in cmds)


def test_hold_mode_report_only(fleet, cmds):
    make_service(fleet.root, "h", respawn="hold")
    make_service(fleet.root, "hd", respawn="hold", bootstrap_alive=False,
                 meta={"daemon_cmd": ["x"], "respawn": "hold"})
    loop = FleetHealthLoop(fleet, grace=0.0)
    loop.register("h", lambda: UNHEALTHY)
    loop.register("hd", lambda: UNHEALTHY)
    for _ in range(6):
        recs = loop.tick()
    assert cmds == []
    assert recs["h"]["status"] == "unhealthy"
    assert read_health(fleet.root / "hd")["consecutive_failures"] == 6


def test_crash_loop_degraded_and_stop(fleet, cmds):
    """Fixture crash-loop-degraded: 3 restarts in window -> degraded + stop."""
    d = make_service(fleet.root, "a")
    r = [UNHEALTHY]
    loop = loop_for(fleet, "a", r, unhealthy_threshold=1)
    loop.tick()                      # restart 1 (expect 1)
    set_gen(d, 2); loop.tick()       # restart 2 (expect 2)
    set_gen(d, 3); rec = loop.tick() # restart 3 -> degraded
    assert cmds == [("restart", 1), ("restart", 2), ("restart", 3), ("stop", 4)]
    assert rec["a"]["status"] == "degraded"
    for _ in range(3):
        assert loop.tick()["a"]["status"] == "degraded"
    assert len(cmds) == 4  # no further restarts while degraded
    assert read_health(d)["status"] == "degraded"


def test_unrequested_generation_deltas_count(fleet, cmds):
    """F14 b: generation increases the loop did not cause are crashes."""
    d = make_service(fleet.root, "a")
    loop = loop_for(fleet, "a", [HEALTHY])
    loop.tick()
    set_gen(d, 3)  # delta 2: two unrequested respawns
    assert loop.tick()["a"]["status"] == "healthy"
    set_gen(d, 4)
    rec = loop.tick()["a"]
    assert rec["status"] == "degraded"
    assert cmds == [("stop", 4)]


def test_own_restart_not_double_counted(fleet, cmds):
    d = make_service(fleet.root, "a")
    r = [UNHEALTHY]
    loop = loop_for(fleet, "a", r, unhealthy_threshold=1)
    loop.tick()                      # restart (1 crash)
    set_gen(d, 2)
    r[0] = HEALTHY
    loop.tick()                      # caused change: not counted again
    set_gen(d, 3)
    assert loop.tick()["a"]["status"] == "healthy"  # 2 crashes only
    assert loop._detector("a").crash_count == 2


def test_backoff_records_unhealthy_no_restart(fleet, cmds):
    """F14 a."""
    make_service(fleet.root, "a", status="backoff")
    loop = loop_for(fleet, "a", [HEALTHY], unhealthy_threshold=1)
    for _ in range(4):
        rec = loop.tick()["a"]
    assert rec["status"] == "unhealthy" and cmds == []


def test_manual_restart_rearms(fleet, cmds):
    """F14 d / spec 5.6: generation change while degraded clears it."""
    d = make_service(fleet.root, "a")
    r = [UNHEALTHY]
    loop = loop_for(fleet, "a", r, unhealthy_threshold=1)
    loop.tick(); set_gen(d, 2); loop.tick(); set_gen(d, 3); loop.tick()
    assert read_health(d)["status"] == "degraded"
    n = len(cmds)
    set_gen(d, 4)  # operator restart
    r[0] = HEALTHY
    rec = loop.tick()["a"]
    assert rec["status"] == "healthy" and len(cmds) == n
    assert loop._detector("a").crash_count == 0
    r[0] = UNHEALTHY
    loop.tick()
    assert cmds[-1] == ("restart", 4)


def test_degraded_persists_across_loop_restart(fleet, cmds):
    d = make_service(fleet.root, "a", generation=5)
    fleet_health.write_health(d, {"status": "degraded", "consecutive_failures": 0,
                                  "last_check": 0.0, "generation": 5})
    loop = loop_for(fleet, "a", [UNHEALTHY], unhealthy_threshold=1)
    for _ in range(3):
        assert loop.tick()["a"]["status"] == "degraded"
    assert cmds == []
    set_gen(d, 6)
    assert loop.tick()["a"]["status"] == "unhealthy"  # re-armed


def test_degraded_rearms_if_generation_moved_while_unwatched(fleet, cmds):
    d = make_service(fleet.root, "a", generation=7)
    fleet_health.write_health(d, {"status": "degraded", "consecutive_failures": 0,
                                  "last_check": 0.0, "generation": 5})
    loop = loop_for(fleet, "a", [HEALTHY])
    assert loop.tick()["a"]["status"] == "healthy"


def test_bootstrap_death_resurrects_from_meta(fleet, cmds, monkeypatch):
    killed = []
    monkeypatch.setattr(fleet_health.os, "killpg",
                        lambda pg, sig: killed.append(pg))
    meta = {"daemon_cmd": ["sleep", "100"], "graceful_timeout": 2.5,
            "respawn": "auto", "env": {"HP_X": "1"}, "cwd": "/tmp"}
    make_service(fleet.root, "a", bootstrap_alive=False, meta=meta)
    loop = loop_for(fleet, "a", [UNHEALTHY], grace=3600.0)
    loop.tick()
    assert killed == [DEAD_PID]
    assert cmds == [("launch", ["sleep", "100"], 2.5, "auto", "1", "/tmp")]
    assert loop._detector("a").crash_count == 1


def test_bootstrap_death_counts_toward_crash_loop(fleet, cmds, monkeypatch):
    monkeypatch.setattr(fleet_health.os, "killpg", lambda pg, sig: None)
    meta = {"daemon_cmd": ["x"], "graceful_timeout": 1.0, "respawn": "auto",
            "env": None, "cwd": None}
    d = make_service(fleet.root, "a", bootstrap_alive=False, meta=meta)
    loop = loop_for(fleet, "a", [HEALTHY])
    loop.tick()
    set_gen(d, 2); loop.tick()
    set_gen(d, 3); rec = loop.tick()["a"]
    assert [c[0] for c in cmds] == ["launch", "launch", "launch", "stop"]
    assert cmds[-1] == ("stop", 4) and rec["status"] == "degraded"
    loop.tick()
    assert len(cmds) == 4


def test_stopped_dead_bootstrap_not_resurrected(fleet, cmds):
    make_service(fleet.root, "a", status="stopped", bootstrap_alive=False,
                 meta={"daemon_cmd": ["x"]})
    loop_for(fleet, "a", [UNHEALTHY]).tick()
    assert cmds == []
