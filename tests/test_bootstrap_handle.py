"""Tests for BootstrapHandle (hearthphoenix/bootstrap_handle.py)."""

from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest

from hearthphoenix.bootstrap_handle import BootstrapError, BootstrapHandle

pytestmark = pytest.mark.skipif(sys.platform != "linux",
                                reason="subreaper is Linux-only")


@pytest.fixture(autouse=True)
def _reap(reap_test_processes):
    """Kill every process this test started, orphans included."""
    yield

DAEMON_CMD = [sys.executable, "-c",
              ("import signal, sys, time\n"
               "signal.signal(signal.SIGTERM, lambda s, f: sys.exit(0))\n"
               "while True: time.sleep(0.1)\n")]


@pytest.fixture
def handle(tmp_path):
    h = BootstrapHandle.launch(DAEMON_CMD, tmp_path / "svc",
                               graceful_timeout=2.0)
    yield h
    if h.proc is not None and h.proc.poll() is None:
        h.proc.terminate()  # graceful: bootstrap stops its daemon
        try:
            h.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            h.proc.kill()
        h.proc.wait()


def test_launch_and_daemon_up(handle):
    pid = handle.wait_for_daemon(timeout=10)
    assert pid > 0
    assert handle.daemon_alive()
    assert handle.bootstrap_alive()


def test_restart_returns_new_pid(handle):
    old = handle.wait_for_daemon(timeout=10)
    new = handle.restart(timeout=10)
    assert new != old
    assert handle.daemon_alive()


def test_stop_shuts_everything_down(handle):
    """Spec 5.2.1 (F0): stop keeps the bootstrap; shutdown exits it."""
    daemon = handle.wait_for_daemon(timeout=10)
    handle.stop(timeout=15)
    assert handle.state()["status"] == "stopped"
    assert handle.bootstrap_alive()
    with pytest.raises(ProcessLookupError):
        os.kill(daemon, 0)
    handle.shutdown(timeout=15)
    assert handle.proc.returncode == 0


def test_attach_reads_same_state(handle, tmp_path):
    handle.wait_for_daemon(timeout=10)
    other = BootstrapHandle.attach(tmp_path / "svc")
    assert other.daemon_pid == handle.daemon_pid
    assert other.bootstrap_alive()


def test_spawn_via_handle(handle, tmp_path):
    """Spec 5.2.3 (F2): spawn restarts a stopped daemon with a new argv."""
    handle.wait_for_daemon(timeout=10)
    handle.stop(timeout=15)
    marker = tmp_path / "marker.txt"
    pid = handle.spawn([sys.executable, "-c",
                        f"open({str(marker)!r}, 'w').write('ok')\n"
                        "import time\ntime.sleep(30)"], timeout=10)
    assert pid and pid > 0
    deadline = time.monotonic() + 10
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert marker.read_text() == "ok"
    assert handle.state()["argv"][0] == sys.executable


def test_send_to_dead_bootstrap_raises(tmp_path):
    h = BootstrapHandle.attach(tmp_path / "nothing")
    with pytest.raises(BootstrapError):
        h.send({"cmd": "restart"})
    assert not h.bootstrap_alive()


def test_procid_detects_own_process():
    from hearthphoenix.procid import proc_start_jiffies, same_process
    start = proc_start_jiffies(os.getpid())
    assert isinstance(start, int)
    assert same_process(os.getpid(), start)
    assert not same_process(os.getpid(), start + 12345)


def test_daemon_alive_rejects_pid_reuse(handle):
    import json
    handle.wait_for_daemon(timeout=10)
    assert handle.daemon_alive()
    # Simulate PID reuse: state claims a wrong start-time identity
    st = handle.state()
    st["daemon"]["start_jiffies"] = (st["daemon"]["start_jiffies"] or 0) + 999999
    handle.state_path.write_text(json.dumps(st))
    assert not handle.daemon_alive()


def test_send_rejects_line_at_pipe_buf(tmp_path):
    """A command whose line (newline included) reaches 4096 bytes is refused."""
    from hearthphoenix.bootstrap_handle import BootstrapHandle
    h = BootstrapHandle(tmp_path / "cmd.fifo", tmp_path / "state.json")
    pad = "x" * 4096
    with pytest.raises(ValueError, match="under 4096"):
        h.send({"cmd": "spawn", "argv": [pad]})
