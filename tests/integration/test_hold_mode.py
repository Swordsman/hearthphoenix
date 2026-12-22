"""Integration: hold/auto respawn, real FIFO commands, env fixity."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux-only")

# Daemon: logs pid, its bootstrap env vars and stdin target, then idles.
DAEMON = (
    "import json, os, signal, sys, time\n"
    "signal.signal(signal.SIGTERM, lambda s, f: sys.exit(0))\n"
    "rec = {'pid': os.getpid(),"
    " 'fifo': os.environ.get('HEARTH_PHOENIX_BOOTSTRAP_FIFO'),"
    " 'state': os.environ.get('HEARTH_PHOENIX_BOOTSTRAP_STATE'),"
    " 'extra': os.environ.get('HP_EXTRA'),"
    " 'stdin': os.readlink('/proc/self/fd/0')}\n"
    "open(sys.argv[1], 'a').write(json.dumps(rec) + '\\n')\n"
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
        time.sleep(0.05)
    raise AssertionError("condition not met")


def _state(p):
    try:
        return json.loads(p.read_text())
    except (FileNotFoundError, ValueError):
        return None


def _recs(p):
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


class Run:
    def __init__(self, tmp_path, respawn):
        self.fifo = tmp_path / "fifo"
        self.state = tmp_path / "state.json"
        self.log = tmp_path / "daemon.log"
        env = dict(os.environ, HP_EXTRA="fixed")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "hearthphoenix.bootstrap",
             "--fifo", str(self.fifo), "--state", str(self.state),
             "--graceful-timeout", "1.0", "--respawn", respawn, "--",
             sys.executable, "-c", DAEMON, str(self.log)],
            env=env, stdin=subprocess.PIPE)

    def send(self, msg):
        fd = os.open(self.fifo, os.O_WRONLY)
        try:
            os.write(fd, (msg if isinstance(msg, bytes)
                          else (json.dumps(msg) + "\n").encode()))
        finally:
            os.close(fd)

    def st(self, pred):
        return _wait(lambda: (s := _state(self.state)) and pred(s) and s)

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc.stdin.close()


@pytest.fixture
def run(tmp_path):
    runs = []

    def make(respawn="auto"):
        r = Run(tmp_path, respawn)
        runs.append(r)
        return r
    yield make
    for r in runs:
        r.close()


def test_hold_records_held_dead_and_waits(run):
    r = run("hold")
    s = r.st(lambda s: s["status"] == "running")
    _wait(lambda: _recs(r.log))
    os.kill(s["daemon"]["pid"], signal.SIGKILL)
    s = r.st(lambda s: s["status"] == "held-dead")
    assert s["held_exit"]["signal"] == signal.SIGKILL
    assert s["held_exit"]["generation"] == 1
    time.sleep(1.0)
    s = _state(r.state)
    assert s["status"] == "held-dead" and s["generation"] == 1
    assert len(_recs(r.log)) == 1
    r.send({"cmd": "spawn", "expect_generation": 1})
    s = r.st(lambda s: s["status"] == "running" and s["generation"] == 2)
    assert s["held_exit"] is None and s["restarts"] == 1


def test_auto_respawns_with_generation_bump(run):
    r = run("auto")
    s = r.st(lambda s: s["status"] == "running")
    os.kill(s["daemon"]["pid"], signal.SIGKILL)
    s = r.st(lambda s: s["generation"] == 2 and s["status"] == "running")
    assert s["restarts"] == 1


def test_fifo_matrix_end_to_end(run):
    r = run("auto")
    r.st(lambda s: s["status"] == "running")
    _wait(lambda: _recs(r.log))
    r.send({"cmd": "restart", "expect_generation": 9})   # stale: no-op
    r.send({"cmd": "spawn"})                             # running: no-op
    r.send(b"garbage\n" + b"x" * 5000 + b"\n")           # discarded
    r.send({"cmd": "stop", "expect_generation": 1})
    s = r.st(lambda s: s["status"] == "stopped")
    assert s["generation"] == 1 and r.proc.poll() is None
    pid1 = _recs(r.log)[0]["pid"]
    _wait(lambda: not os.path.exists(f"/proc/{pid1}"))
    r.send({"cmd": "stop"})                              # stopped: no-op
    r.send({"cmd": "restart"})
    s = r.st(lambda s: s["status"] == "running" and s["generation"] == 2)
    r.send({"cmd": "restart", "expect_generation": 2})
    r.st(lambda s: s["generation"] == 3)
    _wait(lambda: len(_recs(r.log)) == 3)


def test_env_fixed_across_respawns(run):
    r = run("auto")
    r.st(lambda s: s["status"] == "running")
    _wait(lambda: _recs(r.log))
    r.send({"cmd": "restart"})
    r.st(lambda s: s["generation"] == 2)
    recs = _wait(lambda: len(_recs(r.log)) == 2 and _recs(r.log))
    assert recs[0]["fifo"] == str(r.fifo.absolute())
    assert recs[0]["state"] == str(r.state.absolute())
    assert recs[0]["extra"] == "fixed" and recs[0]["stdin"] == "/dev/null"
    a, b = (dict(x, pid=0) for x in recs)
    assert a == b


def test_custom_argv_spawn_replaces_stored(run, tmp_path):
    r = run("hold")
    s = r.st(lambda s: s["status"] == "running")
    r.send({"cmd": "stop"})
    r.st(lambda s: s["status"] == "stopped")
    log2 = tmp_path / "d2.log"
    argv = [sys.executable, "-c", DAEMON, str(log2)]
    r.send({"cmd": "spawn", "argv": argv})
    s = r.st(lambda s: s["status"] == "running" and s["argv"] == argv)
    _wait(lambda: _recs(log2))
    r.send({"cmd": "restart"})
    r.st(lambda s: s["generation"] == 3)
    _wait(lambda: len(_recs(log2)) == 2)
