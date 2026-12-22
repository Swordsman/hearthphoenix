"""Integration: FIFO exit/stop and real-timing backoff on a live bootstrap."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux-only")

IDLE = ("import signal, sys, time\n"
        "signal.signal(signal.SIGTERM, lambda s, f: sys.exit(0))\n"
        "while True: time.sleep(0.1)\n")


@pytest.fixture(autouse=True)
def _reap(reap_test_processes):
    yield


def _wait(pred, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        v = pred()
        if v:
            return v
        time.sleep(0.02)
    raise AssertionError("condition not met")


def _alive(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except FileNotFoundError:
        return False


class Run:
    def __init__(self, tmp_path, daemon):
        self.fifo = tmp_path / "fifo"
        self.state = tmp_path / "state.json"
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "hearthphoenix.bootstrap",
             "--fifo", str(self.fifo), "--state", str(self.state),
             "--graceful-timeout", "1.0", "--", *daemon])

    def send(self, msg):
        fd = os.open(self.fifo, os.O_WRONLY)
        try:
            os.write(fd, (json.dumps(msg) + "\n").encode())
        finally:
            os.close(fd)

    def read(self):
        try:
            return json.loads(self.state.read_text())
        except (FileNotFoundError, ValueError):
            return None

    def st(self, pred, timeout=10.0):
        return _wait(lambda: (s := self.read()) and pred(s) and s, timeout)

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()


@pytest.fixture
def run(tmp_path):
    runs = []

    def make(daemon):
        r = Run(tmp_path, daemon)
        runs.append(r)
        return r
    yield make
    for r in runs:
        r.close()


def test_exit_kills_daemon_and_exits_zero(run):
    r = run([sys.executable, "-c", IDLE])
    s = r.st(lambda s: s["status"] == "running")
    pid = s["daemon"]["pid"]
    r.send({"cmd": "exit", "expect_generation": 9})     # stale: no-op
    time.sleep(0.5)
    assert r.proc.poll() is None and _alive(pid)
    r.send({"cmd": "exit", "expect_generation": 1})
    assert r.proc.wait(timeout=10) == 0
    assert not _alive(pid)
    assert r.read()["status"] == "stopped"


def test_stop_keeps_bootstrap_then_spawn(run):
    r = run([sys.executable, "-c", IDLE])
    s = r.st(lambda s: s["status"] == "running")
    pid = s["daemon"]["pid"]
    r.send({"cmd": "stop"})
    r.st(lambda s: s["status"] == "stopped")
    _wait(lambda: not _alive(pid))
    time.sleep(0.3)
    assert r.proc.poll() is None
    r.send({"cmd": "spawn"})
    r.st(lambda s: s["status"] == "running" and s["generation"] == 2)
    r.send({"cmd": "exit"})
    assert r.proc.wait(timeout=10) == 0


def test_quick_deaths_back_off_and_fifo_served(run):
    # Daemon exits immediately: k = 1, 2, 3 -> delays 1.0, 2.0, 4.0 s.
    r = run([sys.executable, "-c", "import sys; sys.exit(3)"])
    s = r.st(lambda s: s["status"] == "backoff" and s["generation"] == 1)
    assert 0.5 < s["respawn_at"] - s["last_exit"]["at"] <= 1.1
    s = r.st(lambda s: s["status"] == "backoff" and s["generation"] == 2)
    assert 1.5 < s["respawn_at"] - s["last_exit"]["at"] <= 2.1
    s = r.st(lambda s: s["status"] == "backoff" and s["generation"] == 3,
             timeout=5)
    assert 3.5 < s["respawn_at"] - s["last_exit"]["at"] <= 4.1
    # FIFO served during backoff; stop cancels the wait.
    r.send({"cmd": "stop"})
    s = r.st(lambda s: s["status"] == "stopped", timeout=2)
    assert s["respawn_at"] is None
    time.sleep(4.5)
    assert r.read()["generation"] == 3 and r.proc.poll() is None
    r.send({"cmd": "exit"})
    assert r.proc.wait(timeout=10) == 0


def test_exec_failure_backs_off_and_exit_during_backoff(run):
    r = run(["/nonexistent-hp-daemon"])
    s = r.st(lambda s: s["status"] == "backoff")
    assert s["last_exit"]["code"] == 127
    r.send({"cmd": "exit"})
    assert r.proc.wait(timeout=5) == 0
    assert r.read()["status"] == "stopped"


def test_sigterm_exits_zero(run):
    r = run([sys.executable, "-c", IDLE])
    s = r.st(lambda s: s["status"] == "running")
    r.proc.send_signal(signal.SIGTERM)
    assert r.proc.wait(timeout=10) == 0
    assert not _alive(s["daemon"]["pid"])
