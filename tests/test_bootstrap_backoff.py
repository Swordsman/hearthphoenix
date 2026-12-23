"""Unit tests: auto-respawn backoff schedule and FIFO exit/stop in backoff."""

from __future__ import annotations

import json

import pytest

from hearthphoenix import bootstrap as bs
from hearthphoenix.bootstrap import Bootstrap, backoff_delay


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def boot(tmp_path, monkeypatch):
    clock = Clock()
    b = Bootstrap(["true"], tmp_path / "fifo", tmp_path / "state.json",
                  respawn="auto", launch_env={}, clock=clock)
    spawned = []

    def fake_spawn():
        b.generation += 1
        b._spawned_mono = clock()
        b.status = "running"
        b.respawn_at = None
        b._respawn_due = None
        spawned.append(b.generation)
        b._write_state()
    monkeypatch.setattr(b, "_spawn_daemon", fake_spawn)
    monkeypatch.setattr(b, "_kill_daemon", lambda: None)
    b._spawn_daemon()
    b.clock, b.spawned = clock, spawned
    return b


def _state(b):
    return json.loads(b.state_path.read_text())


@pytest.mark.parametrize("k,delay", [(0, 0.5), (1, 1.0), (2, 2.0), (3, 4.0),
                                     (6, 30.0), (100, 30.0)])
def test_backoff_delay_formula(k, delay):
    assert backoff_delay(k) == delay


def test_backoff_delay_rejects_negative():
    with pytest.raises(ValueError):
        backoff_delay(-1)


def _quick_death(b, lived=1.0):
    b.clock.t += lived
    return b._schedule_respawn()


def test_fixture_third_quick_death(boot):
    delays = []
    for _ in range(3):
        delays.append(_quick_death(boot))
        boot.clock.t += delays[-1]
        if _ != 2:
            boot._maybe_respawn()
    assert delays == [1.0, 2.0, 4.0]
    s = _state(boot)
    assert s["status"] == "backoff" and s["respawn_at"] is not None


def test_non_quick_death_resets_to_half_second(boot):
    _quick_death(boot)
    boot.clock.t += 5
    boot._maybe_respawn()
    assert _quick_death(boot, lived=10.0) == 0.5
    assert boot._quick_deaths == 0


def test_respawn_waits_until_due(boot):
    d = _quick_death(boot)
    assert boot._select_timeout() == pytest.approx(min(d, 1.0))
    boot.clock.t += d - 0.01
    boot._maybe_respawn()
    assert boot.status == "backoff" and boot.spawned == [1]
    boot.clock.t += 0.01
    boot._maybe_respawn()
    assert boot.status == "running" and boot.spawned == [1, 2]
    s = _state(boot)
    assert s["respawn_at"] is None


def test_commanded_restart_leaves_counter(boot):
    _quick_death(boot)
    boot._handle(b'{"cmd":"restart"}')          # during backoff: spawn now
    assert boot.status == "running" and boot._quick_deaths == 1
    boot._handle(b'{"cmd":"restart"}')          # running: cycle
    assert boot._quick_deaths == 1 and boot.generation == 3
    assert _quick_death(boot) == 2.0


def test_spawn_during_backoff_spawns_at_once(boot):
    _quick_death(boot)
    boot._handle(b'{"cmd":"spawn"}')
    assert boot.status == "running" and boot.spawned == [1, 2]


def test_stop_during_backoff_records_stopped(boot):
    _quick_death(boot)
    boot._handle(b'{"cmd":"stop"}')
    s = _state(boot)
    assert s["status"] == "stopped" and s["respawn_at"] is None
    boot.clock.t += 100
    boot._maybe_respawn()
    assert boot.status == "stopped" and not boot._stopping


def test_exit_during_backoff(boot):
    _quick_death(boot)
    boot._handle(b'{"cmd":"exit"}')
    assert boot._stopping and _state(boot)["status"] == "stopped"


def test_fixture_exit_wrong_generation(boot):
    boot._handle(b'{"cmd":"restart"}')
    assert boot.generation == 2
    boot._handle(b'{"cmd":"exit","expect_generation":1}')
    assert not boot._stopping and boot.status == "running"
    boot._handle(b'{"cmd":"exit","expect_generation":2}')
    assert boot._stopping


def test_exec_failure_counts_as_quick_death(tmp_path):
    """execvp failure exits 127 and is scheduled as a quick death."""
    import os
    import time
    b = Bootstrap(["/nonexistent-hp-binary"], tmp_path / "fifo",
                  tmp_path / "state.json", respawn="auto", launch_env={})
    b._spawn_daemon()
    deadline = time.monotonic() + 5
    while b.status == "running" and time.monotonic() < deadline:
        b._reap()
        time.sleep(0.01)
    s = _state(b)
    assert s["status"] == "backoff" and s["last_exit"]["code"] == 127
    assert b._quick_deaths == 1 and s["respawn_at"] > time.time()
    os.close(b._sig_r)
    os.close(b._sig_w)


def test_schema_keys(boot):
    _quick_death(boot)
    assert set(_state(boot)) == {
        "bootstrap_pid", "status", "daemon", "generation", "respawn",
        "restarts", "argv", "config_hash", "reaped", "last_exit",
        "held_exit", "respawn_at", "launch_env_hash"}
    assert "exit" in bs.FIFO_COMMANDS
