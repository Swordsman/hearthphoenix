"""Integration (spec 4.8 / 5.11): example daemon self-restarts through a real bootstrap."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux-only")

EXAMPLE = (Path(__file__).resolve().parents[2] / "examples"
           / "self_restart_daemon.py")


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


def _group_members(pgid):
    out = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat") as fh:
                rest = fh.read().rsplit(")", 1)[1].split()
        except OSError:
            continue
        if int(rest[2]) == pgid and rest[0] != "Z":
            out.append(int(name))
    return out


class Rig:
    def __init__(self, tmp_path):
        self.fifo = tmp_path / "fifo"
        self.state = tmp_path / "state.json"
        self.trigger = tmp_path / "restart.marker"
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "hearthphoenix.bootstrap",
             "--fifo", str(self.fifo), "--state", str(self.state),
             "--graceful-timeout", "1.0", "--respawn", "auto", "--",
             sys.executable, str(EXAMPLE), "--trigger", str(self.trigger)],
            stdin=subprocess.DEVNULL)

    def st(self, pred, timeout=10.0):
        return _wait(lambda: (s := _state(self.state)) and pred(s) and s,
                     timeout)

    def close(self):
        s = _state(self.state)
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        # Finalizer: no daemon group may survive the bootstrap.
        if s and s.get("daemon"):
            pg = s["daemon"]["pgid"]
            if _group_members(pg):
                try:
                    os.killpg(pg, 9)
                except ProcessLookupError:
                    pass


@pytest.fixture
def rig(tmp_path):
    r = Rig(tmp_path)
    try:
        yield r
    finally:
        r.close()


def _up(r):
    """Running state, and the daemon itself has confirmed its identity."""
    return r.st(lambda s: s["status"] == "running" and s["daemon"]
                and s["generation"] == 1)


def _self_restart(r):
    s1 = _up(r)
    time.sleep(0.5)  # let the daemon pass its startup race guard
    r.trigger.touch()
    s2 = r.st(lambda s: s["generation"] == 2 and s["status"] == "running"
              and s["daemon"] and s["daemon"]["pid"] != s1["daemon"]["pid"])
    return s1, s2


def test_new_generation_observed(rig):
    s1, s2 = _self_restart(rig)
    assert s2["daemon"]["generation"] == 2
    assert not rig.trigger.exists()  # daemon consumed the marker


def test_old_group_fully_gone_no_strays(rig):
    s1, s2 = _self_restart(rig)
    old = s1["daemon"]
    assert _group_members(old["pgid"]) == []
    assert not os.path.exists(f"/proc/{old['pid']}")
    assert _group_members(s2["daemon"]["pgid"]) == [s2["daemon"]["pid"]]


def test_restarts_incremented_and_death_recorded(rig):
    s1, s2 = _self_restart(rig)
    assert s1["restarts"] == 0 and s2["restarts"] == 1
    le = s2["last_exit"]
    assert le is not None and le["generation"] == 1


@pytest.mark.xfail(strict=True, reason="defect: bootstrap records a commanded "
                   "daemon death in last_exit only, never in reaped")
def test_reaped_records_old_pid(rig):
    s1, s2 = _self_restart(rig)
    assert s1["daemon"]["pid"] in s2["reaped"]


def test_tree_intact(rig):
    s1, s2 = _self_restart(rig)
    assert rig.proc.poll() is None
    bpid = rig.proc.pid
    with open(f"/proc/{s2['daemon']['pid']}/stat") as fh:
        ppid = int(fh.read().rsplit(")", 1)[1].split()[1])
    assert ppid == bpid
    # A second self-restart still works: the tree keeps functioning.
    time.sleep(0.5)
    rig.trigger.touch()
    s3 = rig.st(lambda s: s["generation"] == 3 and s["status"] == "running")
    assert s3["restarts"] == 2


def test_stale_cas_is_noop(rig):
    """Fixture stale-cas: stale expect_generation -> no restart, delta 0."""
    s1 = _up(rig)
    fd = os.open(rig.fifo, os.O_WRONLY)
    try:
        os.write(fd, b'{"cmd": "restart", "expect_generation": 0}\n')
    finally:
        os.close(fd)
    time.sleep(1.5)
    s = _state(rig.state)
    assert s["generation"] - s1["generation"] == 0
    assert s["daemon"]["pid"] == s1["daemon"]["pid"] and s["restarts"] == 0


def test_finalizer_tears_down_on_failure(tmp_path):
    r = Rig(tmp_path)
    try:
        s = _up(r)
        with pytest.raises(AssertionError):
            try:
                assert False, "simulated test failure"
            finally:
                r.close()
    finally:
        r.close()
    assert r.proc.poll() is not None
    assert _group_members(s["daemon"]["pgid"]) == []
