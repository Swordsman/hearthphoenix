"""Unit tests for the FleetHealthLoop core (no real processes spawned)."""

from __future__ import annotations

import json
import os
import signal
import threading
import time
from pathlib import Path

import pytest

from hearthphoenix import lockfile
from hearthphoenix.fleet import FleetManager
from hearthphoenix.fleet_health import (
    FleetHealthLoop, WatchLockError, read_health, write_health,
)
from hearthphoenix.health import HealthCheck, HealthResult, HealthStatus

HEALTHY = HealthResult(status=HealthStatus.HEALTHY)
UNHEALTHY = HealthResult(status=HealthStatus.UNHEALTHY)


def make_service(root: Path, name: str, *, generation: int = 1,
                 respawn: str = "auto", meta: dict | str | None = None) -> Path:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    state = {
        "bootstrap_pid": 999999, "status": "running",
        "daemon": {"pid": 999999, "pgid": 999999, "start_jiffies": 1,
                   "generation": generation},
        "generation": generation, "respawn": respawn,
        "restarts": max(generation - 1, 0), "argv": ["x"], "config_hash": None,
        "reaped": [], "last_exit": None, "held_exit": None, "respawn_at": None,
        "launch_env_hash": "0" * 64,
    }
    (d / "state.json").write_text(json.dumps(state))
    if isinstance(meta, str):
        (d / "meta.json").write_text(meta)
    elif meta is not None:
        (d / "meta.json").write_text(json.dumps(meta))
    return d


@pytest.fixture
def fleet(tmp_path):
    return FleetManager(tmp_path / "fleet")


def test_constructor_defaults_and_validation(fleet, caplog):
    loop = FleetHealthLoop(fleet)
    assert (loop.interval, loop.unhealthy_threshold, loop.grace,
            loop.crash_threshold, loop.crash_window) == (10.0, 3, 30.0, 3, 600.0)
    # spec 5.2.18 (F17): an unusable interval warns and uses 10.0 instead of
    # raising; a numeric string is usable.
    import logging
    for bad in (0, -5, "x", True):
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="hearthphoenix"):
            assert FleetHealthLoop(fleet, interval=bad).interval == 10.0
        assert any(repr(bad) in r.getMessage() for r in caplog.records)
    assert FleetHealthLoop(fleet, interval="1").interval == 1.0


def test_default_pid_probe_dead_daemon_is_unhealthy(fleet):
    d = make_service(fleet.root, "a")
    rec = FleetHealthLoop(fleet).tick()["a"]
    assert rec["status"] == "unhealthy" and rec["consecutive_failures"] == 1
    assert read_health(d) == rec


def test_precedence_programmatic_over_declarative_over_default(fleet, tmp_path):
    hb = tmp_path / "hb"
    hb.write_text("x")
    make_service(fleet.root, "decl", meta={"health": {
        "type": "heartbeat-file", "path": str(hb), "max_age": 60.0}})
    make_service(fleet.root, "prog", meta={"health": {
        "type": "heartbeat-file", "path": str(hb), "max_age": 60.0}})
    make_service(fleet.root, "dflt", meta={"health": None})
    loop = FleetHealthLoop(fleet)
    loop.register("prog", lambda: UNHEALTHY)
    obs = {n: loop.observe(n) for n in ("decl", "prog", "dflt")}
    assert obs["prog"].source == "programmatic"
    assert obs["prog"].result.status == HealthStatus.UNHEALTHY
    assert obs["decl"].source == "declarative"
    assert obs["decl"].result.status == HealthStatus.HEALTHY
    assert obs["dflt"].source == "default"
    assert obs["dflt"].result.status == HealthStatus.UNHEALTHY  # daemon dead


def test_register_accepts_healthcheck_instance(fleet):
    class Ok(HealthCheck):
        def check(self) -> HealthResult:
            return HEALTHY
    make_service(fleet.root, "a", meta={"health": {"type": "pid"}})
    loop = FleetHealthLoop(fleet)
    loop.register("a", Ok())
    assert loop.tick()["a"]["status"] == "healthy"
    # spec 5.2.18 (F17): an unusable check is ignored with a warning; the
    # registered one stays.
    loop.register("a", 42)
    assert loop.tick()["a"]["status"] == "healthy"


def test_reenumeration_and_meta_edit_take_effect_next_tick(fleet, tmp_path):
    make_service(fleet.root, "a")
    loop = FleetHealthLoop(fleet)
    assert set(loop.tick()) == {"a"}
    b = make_service(fleet.root, "b")
    assert set(loop.tick()) == {"a", "b"}
    assert loop.tick()["b"]["status"] == "unhealthy"
    hb = tmp_path / "hb"
    hb.write_text("x")
    (b / "meta.json").write_text(json.dumps({"health": {
        "type": "heartbeat-file", "path": str(hb), "max_age": 60.0}}))
    rec = loop.tick()["b"]
    assert rec["status"] == "healthy" and rec["consecutive_failures"] == 0


def test_corrupt_meta_and_state_do_not_crash(fleet, caplog):
    make_service(fleet.root, "bad", meta="{not json")
    make_service(fleet.root, "badspec", meta={"health": {"type": "bogus"}})
    s = make_service(fleet.root, "badstate")
    (s / "state.json").write_text("garbage")
    good = make_service(fleet.root, "good")
    loop = FleetHealthLoop(fleet)
    loop.register("good", lambda: HEALTHY)
    out = loop.tick()
    assert out["good"]["status"] == "healthy"
    assert out["bad"]["status"] == "unhealthy"
    assert out["badspec"]["status"] == "unhealthy"
    assert out["badstate"]["generation"] == 0
    assert any("treating as absent" in r.message for r in caplog.records)
    assert read_health(good)["status"] == "healthy"


def test_raising_check_is_unhealthy_not_crash(fleet):
    make_service(fleet.root, "a")
    loop = FleetHealthLoop(fleet)
    loop.register("a", lambda: 1 / 0)
    assert loop.tick()["a"]["status"] == "unhealthy"


def test_reads_state_each_tick_generation_resets_failures(fleet):
    make_service(fleet.root, "a", generation=1, respawn="hold")
    loop = FleetHealthLoop(fleet)
    loop.register("a", lambda: UNHEALTHY)
    assert loop.observe("a").respawn == "hold"
    loop.tick()
    assert loop.tick()["a"]["consecutive_failures"] == 2
    make_service(fleet.root, "a", generation=2, respawn="auto")
    assert loop.observe("a").respawn == "auto"
    rec = loop.tick()["a"]
    assert rec == {**rec, "generation": 2, "consecutive_failures": 1}


def test_health_json_round_trip_and_absence(tmp_path, caplog):
    rec = {"status": "degraded", "consecutive_failures": 4,
           "last_check": 123.5, "generation": 7}
    write_health(tmp_path, rec)
    assert read_health(tmp_path) == rec
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]
    (tmp_path / "health.json").unlink()
    assert read_health(tmp_path) is None
    (tmp_path / "health.json").write_text("{oops")
    assert read_health(tmp_path) is None
    assert any("treating as absent" in r.message for r in caplog.records)
    assert read_health(tmp_path / "missing-dir") is None


def test_single_watcher_second_loop_refused(fleet):
    a, b = FleetHealthLoop(fleet), FleetHealthLoop(fleet)
    assert a.token != b.token
    a.acquire()
    try:
        with pytest.raises(WatchLockError):
            b.acquire()
        with pytest.raises(WatchLockError):
            b.run()
        rec = lockfile.read_lock(fleet.root / "watch.lock")
        assert rec["token"] == a.token and rec["pid"] == os.getpid()
    finally:
        a.release()
    b.acquire()  # released -> claimable
    b.release()


def test_stale_watch_lock_is_reclaimed(fleet):
    (fleet.root / "watch.lock").write_text(json.dumps(
        {"pid": 999999, "start_jiffies": 1, "token": "dead"}))
    loop = FleetHealthLoop(fleet)
    loop.acquire()
    assert lockfile.read_lock(loop.lock_path)["token"] == loop.token
    loop.release()


def test_stop_ends_run_and_releases_lock(fleet):
    make_service(fleet.root, "a")
    loop = FleetHealthLoop(fleet, interval=0.05)
    t = threading.Thread(target=loop.run)
    t.start()
    time.sleep(0.3)
    loop.stop()
    t.join(5)
    assert not t.is_alive()
    assert read_health(fleet.root / "a") is not None
    assert not (fleet.root / "watch.lock").exists()


def test_interval_is_minimum_sequential_probes(fleet):
    for n in ("a", "b"):
        make_service(fleet.root, n)
    loop = FleetHealthLoop(fleet, interval=0.01)
    calls: list[float] = []

    def slow() -> HealthResult:
        calls.append(time.monotonic())
        time.sleep(0.1)
        return HEALTHY
    loop.register("a", slow)
    loop.register("b", slow)
    t = threading.Thread(target=loop.run)
    t.start()
    time.sleep(0.35)
    loop.stop()
    t.join(5)
    gaps = [y - x for x, y in zip(calls, calls[1:])]
    assert gaps and all(g >= 0.1 for g in gaps)  # sequential, never overlapping


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_signal_exits_run_cleanly(fleet, sig):
    before = signal.getsignal(sig)
    loop = FleetHealthLoop(fleet, interval=0.05)
    threading.Timer(0.2, os.kill, (os.getpid(), sig)).start()
    loop.run()  # main thread: must return, not raise KeyboardInterrupt
    assert signal.getsignal(sig) is before
    assert not (fleet.root / "watch.lock").exists()


def test_fixture_missing_health_json_not_degraded(fleet):
    d = make_service(fleet.root, "unwatched")
    assert read_health(d) is None  # absence = not watched, never degraded
