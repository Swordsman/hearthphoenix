"""Tests: death cause (died/commanded) and long-interval reprobe (spec 5.2.17).

Covers work order R.bootstrap.cause-reprobe: every death record carries
``cause``; after 10 consecutive quick deaths or 3 consecutive exits 126/127
an auto-mode bootstrap backs off by the reprobe interval until a run
survives the quick-death threshold; ``--reprobe-interval`` and
``BootstrapHandle.launch(reprobe_interval=...)`` follow spec 5.2.18.
"""

from __future__ import annotations

import json
import logging
import math
import os
import signal
import sys
import time

import pytest

from hearthphoenix import bootstrap as bs
from hearthphoenix import bootstrap_handle as bh
from hearthphoenix.bootstrap import Bootstrap, reprobe_interval_setting
from hearthphoenix.bootstrap_handle import BootstrapHandle

pytestmark = pytest.mark.skipif(sys.platform != "linux",
                                reason="subreaper is Linux-only")

IDLE = [sys.executable, "-c",
        ("import signal, sys, time\n"
         "signal.signal(signal.SIGTERM, lambda s, f: sys.exit(0))\n"
         "while True: time.sleep(0.1)\n")]


@pytest.fixture(autouse=True)
def _reap(reap_test_processes):
    yield


def _wait(pred, timeout=10.0):
    deadline = time.monotonic() + timeout
    while True:
        v = pred()
        if v:
            return v
        if time.monotonic() >= deadline:
            raise AssertionError("condition not met")
        time.sleep(0.02)


def _st(h, pred, timeout=10.0):
    def check():
        try:
            s = h.state()
        except (bh.BootstrapError, ValueError):
            return None
        return s if pred(s) else None
    return _wait(check, timeout)


def _zombie_or_gone(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] == "Z"
    except FileNotFoundError:
        return True


@pytest.fixture
def launched(tmp_path):
    handles = []

    def make(cmd, **kw):
        kw.setdefault("graceful_timeout", 1.0)
        h = BootstrapHandle.launch(cmd, tmp_path / f"run{len(handles)}",
                                   cwd=tmp_path, **kw)
        handles.append(h)
        return h
    yield make
    for h in handles:
        if h.proc.poll() is None:
            h.shutdown(timeout=15)


# -- death cause: live bootstraps ---------------------------------------------

def test_fixture_restart_is_commanded(launched):
    h = launched(IDLE)
    _st(h, lambda s: s["status"] == "running")
    h.restart(timeout=10)
    s = _st(h, lambda s: s["generation"] == 2 and s["status"] == "running")
    assert s["last_exit"]["cause"] == "commanded"
    assert s["last_exit"]["generation"] == 1


def test_cas_restart_from_daemon_side_is_commanded(launched):
    h = launched(IDLE)
    _st(h, lambda s: s["status"] == "running")
    h.restart(expect_generation=1, timeout=10)
    s = _st(h, lambda s: s["generation"] == 2)
    assert s["last_exit"]["cause"] == "commanded"


def test_stop_is_commanded_and_spawn_kills_nothing(launched):
    h = launched(IDLE)
    _st(h, lambda s: s["status"] == "running")
    h.stop(timeout=10)
    s = h.state()
    assert s["status"] == "stopped"
    assert s["last_exit"] == {**s["last_exit"], "cause": "commanded",
                              "generation": 1}
    h.spawn(timeout=10)
    s = _st(h, lambda s: s["status"] == "running" and s["generation"] == 2)
    # spawn started a daemon without killing one: the record is unchanged.
    assert s["last_exit"]["cause"] == "commanded"
    assert s["last_exit"]["generation"] == 1
    # spawn while running is a no-op: still no new death record.
    h.spawn(wait=False)
    time.sleep(0.3)
    s = h.state()
    assert s["generation"] == 2 and s["last_exit"]["generation"] == 1


def test_exit_is_commanded(launched):
    h = launched(IDLE)
    _st(h, lambda s: s["status"] == "running")
    h.shutdown(timeout=15)
    s = h.state()
    assert s["status"] == "stopped"
    assert s["last_exit"]["cause"] == "commanded"
    assert s["last_exit"]["generation"] == 1


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_sigterm_is_commanded(launched, sig):
    h = launched(IDLE)
    _st(h, lambda s: s["status"] == "running")
    h.proc.send_signal(sig)
    assert h.proc.wait(timeout=15) == 0
    s = h.state()
    assert s["status"] == "stopped"
    assert s["last_exit"]["cause"] == "commanded"


def test_fixture_crash_is_died(launched):
    h = launched([sys.executable, "-c",
                  "import sys, time; time.sleep(0.1); sys.exit(3)"])
    s = _st(h, lambda s: s["status"] == "backoff")
    assert s["last_exit"]["code"] == 3
    assert s["last_exit"]["cause"] == "died"


def test_external_kill_is_died(launched):
    h = launched(IDLE)
    s = _st(h, lambda s: s["status"] == "running")
    os.kill(s["daemon"]["pid"], signal.SIGKILL)
    s = _st(h, lambda s: s["status"] == "backoff")
    assert s["last_exit"]["signal"] == signal.SIGKILL
    assert s["last_exit"]["cause"] == "died"


def test_hold_mode_held_exit_mirrors_died(launched):
    h = launched([sys.executable, "-c", "import sys; sys.exit(4)"],
                 respawn="hold")
    s = _st(h, lambda s: s["status"] == "held-dead")
    assert s["held_exit"] == s["last_exit"]
    assert s["held_exit"]["cause"] == "died" and s["held_exit"]["code"] == 4


def test_restart_during_backoff_keeps_died_record(launched):
    h = launched([sys.executable, "-c", "import sys; sys.exit(3)"])
    _st(h, lambda s: s["status"] == "backoff" and s["generation"] == 1)
    h.restart(wait=False)
    s = _st(h, lambda s: s["generation"] >= 2)
    # Nothing was running to kill; the death on record is still the crash.
    assert s["last_exit"]["cause"] == "died"


# -- death cause: in-process units --------------------------------------------

def _close(b):
    for fd in (b._sig_r, b._sig_w):
        try:
            os.close(fd)
        except OSError:
            pass


def test_record_exit_cause_follows_commanding_flag(tmp_path):
    b = Bootstrap(["true"], tmp_path / "fifo", tmp_path / "state.json",
                  launch_env={})
    try:
        b._record_exit(None)
        assert b.last_exit["cause"] == "died"
        b._commanding = True
        b._record_exit(None)
        assert b.last_exit["cause"] == "commanded"
        assert set(b.last_exit) == {"code", "signal", "at", "generation",
                                    "cause"}
        assert b.last_exit["cause"] in bs.CAUSES
    finally:
        _close(b)


def test_death_before_command_is_recorded_died(tmp_path):
    """A daemon already dead when stop arrives is a crash, not commanded."""
    b = Bootstrap([sys.executable, "-c", "import sys; sys.exit(5)"],
                  tmp_path / "fifo", tmp_path / "state.json",
                  launch_env=dict(os.environ), graceful_timeout=1.0)
    try:
        b._spawn_daemon()
        pid = b.daemon_pid
        _wait(lambda: _zombie_or_gone(pid))
        b._handle(b'{"cmd":"stop"}')
        assert b.status == "stopped"
        assert b.last_exit["code"] == 5 and b.last_exit["cause"] == "died"
        assert not b._commanding
    finally:
        b._kill_daemon()
        _close(b)


def test_commanded_flag_cleared_after_kill(tmp_path):
    b = Bootstrap(IDLE, tmp_path / "fifo", tmp_path / "state.json",
                  launch_env=dict(os.environ), graceful_timeout=1.0)
    try:
        b._spawn_daemon()
        b._handle(b'{"cmd":"stop"}')
        assert b.last_exit["cause"] == "commanded" and not b._commanding
    finally:
        b._kill_daemon()
        _close(b)


# -- reprobe: fake-clock units ------------------------------------------------

class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def boot(tmp_path, monkeypatch):
    clock = Clock()
    b = Bootstrap(["true"], tmp_path / "fifo", tmp_path / "state.json",
                  respawn="auto", launch_env={}, clock=clock,
                  reprobe_interval=7.0)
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
    yield b
    _close(b)


def _death(b, lived=1.0, code=1):
    """One unrequested death after *lived* s with exit *code*; return delay."""
    b.clock.t += lived
    b.daemon_pid = None
    b._record_exit(code << 8)  # raw wait status for exit(code)
    d = b._schedule_respawn()
    return d


def _respawn(b, d):
    b.clock.t += d
    b._maybe_respawn()
    assert b.status == "running"


def _state(b):
    return json.loads(b.state_path.read_text())


def test_ten_quick_deaths_switch_to_reprobe_interval(boot, caplog):
    caplog.set_level(logging.WARNING, logger="hearthphoenix.bootstrap")
    delays = []
    for i in range(10):
        delays.append(_death(boot))
        if i < 9:
            _respawn(boot, delays[-1])
    assert delays == [1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0, 30.0, 30.0, 7.0]
    s = _state(boot)
    assert s["status"] == "backoff"
    assert s["respawn_at"] - time.time() == pytest.approx(7.0, abs=0.5)
    assert sum("reprobe" in r.getMessage() and "7.0" in r.getMessage()
               for r in caplog.records) == 1


def test_nine_quick_deaths_stay_at_cap(boot):
    for i in range(9):
        d = _death(boot)
        _respawn(boot, d)
    assert d == 30.0 and not boot._reprobing


def test_reprobe_persists_and_waits_via_select_timeout(boot):
    for _ in range(10):
        d = _death(boot)
        _respawn(boot, d)
    assert boot._reprobing
    # Every further quick death, whatever its code, keeps the long interval.
    assert _death(boot, code=2) == 7.0
    assert boot._select_timeout() == 1.0      # select timeout, never sleep
    boot.clock.t += 6.99
    boot._maybe_respawn()
    assert boot.status == "backoff"
    boot.clock.t += 0.01
    boot._maybe_respawn()
    assert boot.status == "running"


@pytest.mark.parametrize("code", [127, 126])
def test_three_not_found_exits_switch(boot, code, caplog):
    caplog.set_level(logging.WARNING, logger="hearthphoenix.bootstrap")
    d1 = _death(boot, code=code)
    _respawn(boot, d1)
    d2 = _death(boot, code=code)
    _respawn(boot, d2)
    d3 = _death(boot, code=code)
    assert (d1, d2, d3) == (1.0, 2.0, 7.0)
    s = _state(boot)
    assert s["status"] == "backoff" and s["last_exit"]["code"] == code
    assert any("reprobe" in r.getMessage() for r in caplog.records)


def test_not_found_count_must_be_consecutive(boot):
    _respawn(boot, _death(boot, code=127))
    _respawn(boot, _death(boot, code=127))
    _respawn(boot, _death(boot, code=1))      # breaks the run
    assert boot._not_found == 0 and not boot._reprobing
    d = _death(boot, code=127)
    assert boot._not_found == 1 and d == backoff_k(4)


def backoff_k(k):
    return bs.backoff_delay(k)


def test_surviving_run_resets_after_death(boot, caplog):
    for _ in range(10):
        d = _death(boot)
        _respawn(boot, d)
    assert boot._reprobing
    caplog.set_level(logging.WARNING, logger="hearthphoenix.bootstrap")
    assert _death(boot, lived=10.0) == 0.5
    assert not boot._reprobing
    assert boot._quick_deaths == 0 and boot._not_found == 0
    assert any("normal backoff schedule restored" in r.getMessage()
               for r in caplog.records)
    _respawn(boot, 0.5)
    assert _death(boot) == 1.0


def test_surviving_run_resets_while_running(boot, caplog):
    for _ in range(3):
        _respawn(boot, _death(boot, code=127))
    assert boot._reprobing and boot.status == "running"
    boot.clock.t += 9.9
    boot._check_survival()
    assert boot._reprobing
    caplog.set_level(logging.WARNING, logger="hearthphoenix.bootstrap")
    boot.clock.t += 0.1
    boot._check_survival()
    assert not boot._reprobing and boot._not_found == 0
    assert any("normal backoff schedule restored" in r.getMessage()
               for r in caplog.records)
    # A later failure of a fresh incarnation starts the normal schedule
    # from the bottom.
    boot._handle(b'{"cmd":"restart"}')
    assert _death(boot, code=127) == 1.0


def test_commanded_cycle_leaves_reprobe_counters(boot):
    _respawn(boot, _death(boot, code=127))
    _death(boot, code=127)
    boot._handle(b'{"cmd":"restart"}')       # during backoff: spawn now
    boot._handle(b'{"cmd":"restart"}')       # running: commanded cycle
    assert boot._not_found == 2 and boot._quick_deaths == 2
    assert _death(boot, code=127) == 7.0


def test_default_reprobe_interval_is_600(tmp_path):
    clock = Clock()
    b = Bootstrap(["true"], tmp_path / "fifo", tmp_path / "state.json",
                  launch_env={}, clock=clock)
    try:
        assert b.reprobe_interval == 600.0 == bs.REPROBE_INTERVAL_S
        b._spawned_mono = clock()
        for _ in range(3):
            b._record_exit(127 << 8)
            d = b._schedule_respawn()
        assert d == 600.0 and b.status == "backoff"
    finally:
        _close(b)


# -- reprobe_interval setting (spec 5.2.18) -----------------------------------

def test_setting_none_is_default_silently(caplog):
    caplog.set_level(logging.WARNING, logger="hearthphoenix.bootstrap")
    assert reprobe_interval_setting(None) == 600.0
    assert not caplog.records


@pytest.mark.parametrize("value,expected", [("5", 5.0), (2.5, 2.5), (1, 1.0)])
def test_setting_valid(value, expected, caplog):
    caplog.set_level(logging.WARNING, logger="hearthphoenix.bootstrap")
    assert reprobe_interval_setting(value) == expected
    assert not caplog.records


@pytest.mark.parametrize("value", ["junk", "", -1, 0, "-5", math.nan, "inf",
                                   math.inf, True, [], {}])
def test_setting_bad_warns_and_defaults(value, caplog):
    caplog.set_level(logging.WARNING, logger="hearthphoenix.bootstrap")
    assert reprobe_interval_setting(value) == 600.0
    msgs = [r.getMessage() for r in caplog.records]
    assert len(msgs) == 1 and "reprobe_interval" in msgs[0]
    assert "600.0" in msgs[0]


def test_bootstrap_bad_setting_never_raises(tmp_path):
    b = Bootstrap(["true"], tmp_path / "fifo", tmp_path / "state.json",
                  launch_env={}, reprobe_interval="nope")
    try:
        assert b.reprobe_interval == 600.0
    finally:
        _close(b)


# -- BootstrapHandle.launch forwarding ----------------------------------------

class _FakePopen:
    calls: list = []

    def __init__(self, argv, **kw):
        _FakePopen.calls.append(list(argv))

    def poll(self):
        return 0


@pytest.mark.parametrize("value,flag", [(None, None), (2.5, "2.5"),
                                        (600.0, "600.0")])
def test_launch_forwards_reprobe_only_when_set(tmp_path, monkeypatch,
                                               value, flag):
    _FakePopen.calls = []
    monkeypatch.setattr(bh.subprocess, "Popen", _FakePopen)
    BootstrapHandle.launch(["x"], tmp_path / "run", reprobe_interval=value)
    argv = _FakePopen.calls[0]
    cmd_at = argv.index("--")
    if flag is None:
        assert "--reprobe-interval" not in argv
    else:
        i = argv.index("--reprobe-interval")
        assert i < cmd_at and argv[i + 1] == flag
    assert argv[cmd_at + 1:] == ["x"]


# -- reprobe: live bootstraps -------------------------------------------------

def test_fixture_exit_127_thrice_long_interval(launched, tmp_path):
    h = launched(["/nonexistent-hp-reprobe"], reprobe_interval=5.0)
    s = _st(h, lambda s: s["status"] == "backoff" and s["generation"] == 3,
            timeout=15)
    assert s["last_exit"]["code"] == 127
    assert s["last_exit"]["cause"] == "died"
    assert s["respawn_at"] - time.time() >= 4.0
    # Stronger than the fixture: the normal k=3 delay would be 4.0 s.
    assert s["respawn_at"] - s["last_exit"]["at"] >= 4.9
    log = (h.state_path.parent / "bootstrap.log").read_text()
    assert "reprobe" in log
    # Still waiting in backoff, FIFO served: a stop cancels the long wait.
    time.sleep(1.0)
    assert h.state()["generation"] == 3
    h.stop(timeout=5)
    assert h.state()["respawn_at"] is None


def test_cli_bad_reprobe_interval_warns_and_runs(launched):
    for value in ("junk", "-5"):
        h = launched(IDLE, reprobe_interval=value)
        _st(h, lambda s: s["status"] == "running")
        assert h.proc.poll() is None
        log = (h.state_path.parent / "bootstrap.log").read_text()
        assert "reprobe_interval" in log and "600.0" in log
        h.shutdown(timeout=15)


def test_cli_parses_reprobe_interval(tmp_path, monkeypatch):
    seen = {}

    class Fake:
        def __init__(self, *a, **kw):
            seen.update(kw)

        def run(self):
            pass
    monkeypatch.setattr(bs, "Bootstrap", Fake)
    monkeypatch.setattr(bs.logging, "basicConfig", lambda **kw: None)
    assert bs.main(["--fifo", str(tmp_path / "f"), "--state",
                    str(tmp_path / "s"), "--reprobe-interval", "3.5",
                    "--", "true"]) == 0
    assert seen["reprobe_interval"] == "3.5"
    seen.clear()
    bs.main(["--fifo", str(tmp_path / "f"), "--state", str(tmp_path / "s"),
             "--", "true"])
    assert seen["reprobe_interval"] is None
