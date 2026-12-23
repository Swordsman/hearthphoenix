"""Integration tests: daemon process-group containment (fleet spec 3.1)."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "linux",
                                reason="subreaper is Linux-only")

# Daemon: forks a grandchild sleeper (which ignores SIGTERM when asked, to
# force the SIGKILL leg), appends "<daemon_pid> <grandchild_pid>" to a pid
# log, then either idles or, on its first run, crashes with code 3.
DAEMON = r'''
import os, signal, sys, time
log, mode, flag = sys.argv[1], sys.argv[2], sys.argv[3]
gc = os.fork()
if gc == 0:
    if mode.endswith("stubborn"):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    time.sleep(120)
    os._exit(0)
with open(log, "a") as f:
    f.write(f"{os.getpid()} {gc}\n")
if mode.startswith("crash") and not os.path.exists(flag):
    open(flag, "w").close()
    time.sleep(0.2)
    sys.exit(3)
signal.signal(signal.SIGTERM, lambda s, f: sys.exit(0))
while True:
    time.sleep(0.1)
'''


@pytest.fixture(autouse=True)
def _reap(reap_test_processes):
    yield


def _alive(pid: int) -> bool:
    try:
        with open(f"/proc/{pid}/stat") as fh:
            return fh.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def _group_members(pgid: int) -> list[int]:
    out = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat") as fh:
                fields = fh.read().rsplit(")", 1)[1].split()
        except OSError:
            continue
        if fields[0] != "Z" and int(fields[2]) == pgid:
            out.append(int(name))
    return out


def _wait(pred, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        v = pred()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError("condition not met")


def _state(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _pids(log: Path) -> list[tuple[int, int]]:
    try:
        return [tuple(map(int, ln.split())) for ln in log.read_text().splitlines()
                if ln.strip()]
    except OSError:
        return []


class Run:
    def __init__(self, tmp_path: Path, mode: str = "idle", respawn: str = "auto"):
        self.fifo = tmp_path / "fifo"
        self.state = tmp_path / "state.json"
        self.log = tmp_path / "pids.log"
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "hearthphoenix.bootstrap",
             "--fifo", str(self.fifo), "--state", str(self.state),
             "--graceful-timeout", "1.0", "--respawn", respawn, "--",
             sys.executable, "-c", DAEMON, str(self.log), mode,
             str(tmp_path / "crashed.flag")])

    def send(self, msg: dict) -> None:
        fd = os.open(self.fifo, os.O_WRONLY | os.O_NONBLOCK)
        try:
            os.write(fd, (json.dumps(msg) + "\n").encode())
        finally:
            os.close(fd)

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()


@pytest.fixture
def run(tmp_path):
    runs: list[Run] = []

    def make(**kw) -> Run:
        r = Run(tmp_path, **kw)
        runs.append(r)
        return r
    yield make
    for r in runs:
        r.close()


def test_daemon_in_own_group_pgid_recorded(run):
    r = run()
    st = _wait(lambda: (s := _state(r.state)) and s["status"] == "running"
               and _pids(r.log) and s)
    d = st["daemon"]
    assert d["pgid"] == d["pid"] == os.getpgid(d["pid"])
    assert d["pgid"] != os.getpgid(r.proc.pid)
    dpid, gc = _pids(r.log)[0]
    assert dpid == d["pid"] and os.getpgid(gc) == d["pgid"]


@pytest.mark.parametrize("mode", ["idle", "idle-stubborn"])
def test_restart_leaves_no_survivors(run, mode):
    r = run(mode=mode)
    _wait(lambda: _pids(r.log))
    old_pid, old_gc = _pids(r.log)[0]
    old_pgid = old_pid
    r.send({"cmd": "restart"})
    _wait(lambda: len(_pids(r.log)) == 2, timeout=15)
    st = _wait(lambda: (s := _state(r.state)) and s["generation"] == 2 and s)
    assert not _alive(old_pid) and not _alive(old_gc)
    assert _group_members(old_pgid) == []
    new_pid, new_gc = _pids(r.log)[1]
    assert st["daemon"]["pid"] == new_pid and _alive(new_gc)


def test_stop_leaves_no_survivors(run):
    r = run(mode="idle-stubborn")
    _wait(lambda: _pids(r.log))
    dpid, gc = _pids(r.log)[0]
    r.send({"cmd": "stop"})
    _wait(lambda: (s := _state(r.state)) and s["status"] == "stopped")
    _wait(lambda: not _alive(gc) and not _alive(dpid))
    assert _group_members(dpid) == []


def test_auto_respawn_preceded_by_group_kill(run):
    """A crashed daemon's orphaned grandchild dies before the respawn."""
    r = run(mode="crash")
    _wait(lambda: len(_pids(r.log)) == 2, timeout=15)
    (d1, gc1), (d2, gc2) = _pids(r.log)
    assert not _alive(gc1) and _group_members(d1) == []
    st = _wait(lambda: (s := _state(r.state)) and s["generation"] == 2 and s)
    assert st["last_exit"]["code"] == 3 and st["last_exit"]["generation"] == 1
    # At most one daemon tree: only the current group holds descendants.
    assert _alive(d2) and _alive(gc2)
    assert sorted(_group_members(d2)) == sorted([d2, gc2])


def test_hold_death_group_killed(run):
    r = run(mode="crash", respawn="hold")
    _wait(lambda: _pids(r.log))
    d1, gc1 = _pids(r.log)[0]
    _wait(lambda: (s := _state(r.state)) and s["status"] == "held-dead")
    _wait(lambda: not _alive(gc1))
    assert _group_members(d1) == []
    assert len(_pids(r.log)) == 1


def test_at_most_one_tree_across_cycles(run):
    r = run()
    _wait(lambda: _pids(r.log))
    for n in range(2, 5):
        r.send({"cmd": "restart"})
        _wait(lambda: len(_pids(r.log)) == n, timeout=15)
    _wait(lambda: (s := _state(r.state)) and s["generation"] == 4)
    pairs = _pids(r.log)
    live = [p for pair in pairs for p in pair if _alive(p)]
    assert sorted(live) == sorted(pairs[-1])
