"""Bootstrap signal handling, group-kill edge cases and directory permissions."""

from __future__ import annotations

import json
import os
import signal
import stat
import subprocess
import sys
import time

import pytest

from hearthphoenix.bootstrap import Bootstrap

pytestmark = pytest.mark.skipif(sys.platform != "linux",
                                reason="subreaper is Linux-only")

DAEMON = r'''
import os, signal, sys, time
gc = os.fork()
if gc == 0:
    time.sleep(120)
    os._exit(0)
open(sys.argv[1], "w").write(f"{os.getpid()} {gc}")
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


def _wait(pred, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.05)
    raise AssertionError("condition not met")


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
def test_signal_stops_group_writes_stopped_exits_0(tmp_path, sig):
    """Fixture sigterm-clean (and its SIGINT twin)."""
    run = tmp_path / "svc" / "run"
    pidf = tmp_path / "pids"
    proc = subprocess.Popen(
        [sys.executable, "-m", "hearthphoenix.bootstrap",
         "--fifo", str(run / "fifo"), "--state", str(run / "state.json"),
         "--graceful-timeout", "1.0", "--",
         sys.executable, "-c", DAEMON, str(pidf)])
    try:
        _wait(lambda: pidf.exists() and pidf.read_text().count(" ") == 1)
        dpid, gc = map(int, pidf.read_text().split())
        proc.send_signal(sig)
        assert proc.wait(timeout=15) == 0
        st = json.loads((run / "state.json").read_text())
        assert st["status"] == "stopped"
        assert not _alive(dpid) and not _alive(gc)
        # Directories the bootstrap created are 0700.
        for d in (run, run.parent):
            assert stat.S_IMODE(os.stat(d).st_mode) == 0o700
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_make_dirs_0700_despite_umask(tmp_path):
    b = Bootstrap(["true"], tmp_path / "a" / "b" / "fifo",
                  tmp_path / "c" / "state.json")
    old = os.umask(0o022)
    try:
        b._make_dirs()
    finally:
        os.umask(old)
    for d in ("a", "a/b", "c"):
        assert stat.S_IMODE(os.stat(tmp_path / d).st_mode) == 0o700


def test_kill_group_gone_is_swallowed(tmp_path):
    """Fixture group-gone: group kill on an already reaped pgid does not raise."""
    p = subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True)
    p.wait()
    b = Bootstrap(["true"], tmp_path / "fifo", tmp_path / "state.json",
                  graceful_timeout=0.5)
    t0 = time.monotonic()
    assert b.kill_group(p.pid) is None
    assert time.monotonic() - t0 < 2.0


def test_kill_group_never_targets_own_group(tmp_path):
    b = Bootstrap(["true"], tmp_path / "fifo", tmp_path / "state.json")
    b.kill_group(os.getpgrp())  # must be a no-op, or pytest would die
    b.kill_group(None)
    b.kill_group(1)
