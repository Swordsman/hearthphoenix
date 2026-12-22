"""Tests for the bootstrap subreaper (hearthphoenix/bootstrap.py)."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time

import pytest

from hearthphoenix.bootstrap import set_child_subreaper

pytestmark = pytest.mark.skipif(sys.platform != "linux",
                                reason="subreaper is Linux-only")


@pytest.fixture(autouse=True)
def _reap(reap_test_processes):
    """Kill every process this test started, orphans included."""
    yield

DAEMON = ("import signal, sys, time\n"
          "signal.signal(signal.SIGTERM, lambda s, f: sys.exit(0))\n"
          "while True: time.sleep(0.1)\n")


def _read_state(state_path, predicate, timeout=10.0):
    """Poll the state file until predicate(state) is truthy; return state."""
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            last = json.loads(state_path.read_text())
            if predicate(last):
                return last
        except (FileNotFoundError, json.JSONDecodeError):
            pass
        time.sleep(0.05)
    raise AssertionError(f"state condition not met within {timeout}s: {last}")


@pytest.fixture
def bootstrap_proc(tmp_path):
    fifo = tmp_path / "ctl.fifo"
    state = tmp_path / "state.json"
    proc = subprocess.Popen(
        [sys.executable, "-m", "hearthphoenix.bootstrap",
         "--fifo", str(fifo), "--state", str(state),
         "--graceful-timeout", "2.0", "--",
         sys.executable, "-c", DAEMON],
    )
    yield proc, fifo, state
    if proc.poll() is None:
        proc.terminate()  # graceful: bootstrap stops its daemon
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        proc.wait()


def _send(fifo, msg):
    fd = os.open(fifo, os.O_WRONLY)
    os.write(fd, (json.dumps(msg) + "\n").encode())
    os.close(fd)


def test_set_child_subreaper():
    # In a forked child so we don't taint the test runner process.
    pid = os.fork()
    if pid == 0:
        os._exit(0 if set_child_subreaper() else 1)
    _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == 0


def test_daemon_starts(bootstrap_proc):
    _, _, state = bootstrap_proc
    st = _read_state(state, lambda s: s["daemon"])
    assert st["daemon"]["pid"] > 0
    os.kill(st["daemon"]["pid"], 0)  # alive


def test_restart_command_cycles_daemon(bootstrap_proc):
    _, fifo, state = bootstrap_proc
    st = _read_state(state, lambda s: s["daemon"])
    old_pid = st["daemon"]["pid"]
    _send(fifo, {"cmd": "restart"})
    st = _read_state(state, lambda s: s["daemon"] and s["daemon"]["pid"] != old_pid)
    assert st["generation"] == 2 and st["restarts"] == 1
    os.kill(st["daemon"]["pid"], 0)


def test_daemon_crash_respawns(bootstrap_proc):
    _, _, state = bootstrap_proc
    st = _read_state(state, lambda s: s["daemon"])
    old_pid = st["daemon"]["pid"]
    os.kill(old_pid, signal.SIGKILL)
    st = _read_state(state, lambda s: s["daemon"] and s["daemon"]["pid"] != old_pid)
    assert st["generation"] == 2 and st["restarts"] == 1
    assert st["last_exit"]["signal"] == signal.SIGKILL
    assert st["last_exit"]["generation"] == 1


def test_stop_command_stops_daemon_bootstrap_stays(bootstrap_proc):
    proc, fifo, state = bootstrap_proc
    st = _read_state(state, lambda s: s["daemon"])
    daemon_pid = st["daemon"]["pid"]
    _send(fifo, {"cmd": "stop"})
    st = _read_state(state, lambda s: s["status"] == "stopped")
    assert st["held_exit"] is None and proc.poll() is None
    with pytest.raises(ProcessLookupError):
        os.kill(daemon_pid, 0)
    proc.terminate()
    assert proc.wait(timeout=10) == 0


def test_spawn_command(bootstrap_proc, tmp_path):
    """F2: spawn is a no-op while running; after stop it starts the daemon."""
    _, fifo, state = bootstrap_proc
    _read_state(state, lambda s: s["daemon"])
    marker = tmp_path / "spawned.txt"
    argv = [sys.executable, "-c",
            f"open({str(marker)!r}, 'w').write('hi')\n" + DAEMON]
    _send(fifo, {"cmd": "spawn", "argv": argv})
    _send(fifo, {"cmd": "stop"})
    _read_state(state, lambda s: s["status"] == "stopped")
    assert not marker.exists()
    _send(fifo, {"cmd": "spawn", "argv": argv})
    st = _read_state(state, lambda s: s["status"] == "running"
                     and s["generation"] == 2)
    assert st["argv"] == argv
    deadline = time.monotonic() + 10
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert marker.read_text() == "hi"
