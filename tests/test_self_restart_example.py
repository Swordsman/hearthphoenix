"""Unit tests for examples/self_restart_daemon.py (no processes spawned)."""

from __future__ import annotations

import importlib.util
import json
import os
import threading
from pathlib import Path

import pytest

from hearthphoenix import bootstrap as bs

_PATH = Path(__file__).resolve().parent.parent / "examples" / "self_restart_daemon.py"
_spec = importlib.util.spec_from_file_location("self_restart_daemon", _PATH)
srd = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(srd)


def _write_state(p: Path, pid: int, gen: int) -> None:
    p.write_text(json.dumps({"status": "running", "generation": gen,
                             "daemon": {"pid": pid, "pgid": pid,
                                        "start_jiffies": 1, "generation": gen}}))


def test_env_names_match_bootstrap():
    assert srd.FIFO_ENV == bs.FIFO_ENV
    assert srd.STATE_ENV == bs.STATE_ENV


def test_restart_command_is_cas_guarded():
    line = srd.restart_command(7)
    assert line.endswith(b"\n") and len(line) < 4096
    assert json.loads(line) == {"cmd": "restart", "expect_generation": 7}
    with pytest.raises(ValueError):
        srd.restart_command(True)


def test_guard_rejects_pid_mismatch(tmp_path):
    st = tmp_path / "state.json"
    _write_state(st, os.getpid() + 1, 3)
    assert srd.own_generation(srd.read_state(st), os.getpid()) is None
    with pytest.raises(TimeoutError):
        srd.await_own_generation(st, timeout=0.2, interval=0.02)


def test_guard_retries_until_state_names_self(tmp_path):
    st = tmp_path / "state.json"
    _write_state(st, os.getpid() + 1, 3)  # stale: previous daemon
    t = threading.Timer(0.2, _write_state, (st, os.getpid(), 4))
    t.start()
    try:
        assert srd.await_own_generation(st, timeout=3.0, interval=0.02) == 4
    finally:
        t.join()


def test_guard_tolerates_missing_and_corrupt(tmp_path):
    st = tmp_path / "state.json"
    assert srd.read_state(st) is None
    st.write_text("{not json")
    assert srd.read_state(st) is None
    with pytest.raises(TimeoutError):
        srd.await_own_generation(st, timeout=0.1, interval=0.02)


def test_request_restart_writes_cas_to_fifo(tmp_path):
    """Fixture self-restart: composes {restart, own generation} from env+state."""
    fifo, st = tmp_path / "fifo", tmp_path / "state.json"
    os.mkfifo(fifo)
    _write_state(st, os.getpid(), 5)
    got = []
    rfd = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)
    try:
        env = {srd.FIFO_ENV: str(fifo), srd.STATE_ENV: str(st)}
        assert srd.request_restart(env, timeout=1.0) == 5
        got.append(os.read(rfd, 4096))
    finally:
        os.close(rfd)
    assert json.loads(got[0]) == {"cmd": "restart", "expect_generation": 5}


def test_reconcile_on_connect_uses_current_generation(tmp_path):
    """Generation is re-read at trigger time, not cached from startup."""
    fifo, st = tmp_path / "fifo", tmp_path / "state.json"
    os.mkfifo(fifo)
    _write_state(st, os.getpid(), 2)
    assert srd.await_own_generation(st, timeout=1.0) == 2
    _write_state(st, os.getpid(), 3)
    rfd = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)
    try:
        env = {srd.FIFO_ENV: str(fifo), srd.STATE_ENV: str(st)}
        assert srd.request_restart(env, timeout=1.0) == 3
        assert json.loads(os.read(rfd, 4096))["expect_generation"] == 3
    finally:
        os.close(rfd)


def _bootstrap(tmp_path, gen):
    b = bs.Bootstrap(["true"], tmp_path / "fifo", tmp_path / "state.json", 1.0)
    b.generation = gen
    b.status = "running"
    calls = []
    b._kill_daemon = lambda: calls.append("kill")
    b._spawn_daemon = lambda: calls.append("spawn")
    b._write_state = lambda: None
    return b, calls


def test_bootstrap_accepts_matching_generation(tmp_path):
    b, calls = _bootstrap(tmp_path, 4)
    b._handle(srd.restart_command(4))
    assert "spawn" in calls


def test_stale_generation_is_cas_noop(tmp_path):
    """Fixture stale-generation: an old expect_generation changes nothing."""
    b, calls = _bootstrap(tmp_path, 4)
    b._handle(srd.restart_command(3))
    assert calls == [] and b.generation == 4


def test_trigger_is_marker_file_not_stdin():
    src = _PATH.read_text()
    assert "--trigger" in src and "stdin" not in src.replace("never stdin", "").replace(
        "stdin on /dev/null", "")
