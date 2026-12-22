"""Tests for the BootstrapHandle CAS/generation API (spec 5.2.1-5.2.13)."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

from hearthphoenix.bootstrap_handle import BootstrapError, BootstrapHandle

pytestmark = pytest.mark.skipif(sys.platform != "linux",
                                reason="subreaper is Linux-only")

DAEMON_CMD = [sys.executable, "-c",
              ("import os, signal, sys, time\n"
               "signal.signal(signal.SIGTERM, lambda s, f: sys.exit(0))\n"
               "open('cwd.txt', 'w').write(os.getcwd())\n"
               "while True: time.sleep(0.1)\n")]


@pytest.fixture(autouse=True)
def _reap(reap_test_processes):
    yield


def _write_state(run_dir: Path, **fields) -> BootstrapHandle:
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "state.json").write_text(json.dumps(fields))
    return BootstrapHandle.attach(run_dir)


class FifoReader:
    """Fake bootstrap end of the FIFO, to capture sent command lines."""

    def __init__(self, run_dir: Path) -> None:
        self.path = run_dir / "control.fifo"
        os.mkfifo(self.path)
        self.fd = os.open(self.path, os.O_RDONLY | os.O_NONBLOCK)

    def lines(self) -> list[dict]:
        try:
            data = os.read(self.fd, 65536)
        except BlockingIOError:
            return []
        return [json.loads(x) for x in data.decode().splitlines()]

    def close(self) -> None:
        os.close(self.fd)


@pytest.fixture
def fake(tmp_path):
    run = tmp_path / "svc"
    run.mkdir()
    r = FifoReader(run)
    yield run, r
    r.close()


def test_generation_reflects_disk(tmp_path):
    h = _write_state(tmp_path / "s", generation=7, status="running")
    assert h.generation() == 7
    (tmp_path / "s" / "state.json").write_text(json.dumps({"generation": 8}))
    assert h.generation() == 8
    assert BootstrapHandle.attach(tmp_path / "none").generation() == 0


def test_wait_for_generation_returns_on_bump(tmp_path):
    import threading
    h = _write_state(tmp_path / "s", generation=2)
    t = threading.Timer(0.3, lambda: (tmp_path / "s" / "state.json")
                        .write_text(json.dumps({"generation": 3})))
    t.start()
    try:
        assert h.wait_for_generation(3, timeout=5) == 3
    finally:
        t.cancel()


def test_wait_for_generation_timeout_fixture(tmp_path):
    h = _write_state(tmp_path / "s", generation=2)
    t0 = time.monotonic()
    with pytest.raises(BootstrapError):
        h.wait_for_generation(3, timeout=0.3)
    assert time.monotonic() - t0 >= 0.3


def test_attach_live_matching_fixture(tmp_path):
    # Fixture attach-live-matching: running state is read without spawning.
    h = _write_state(tmp_path / "s", status="running", generation=2,
                     daemon={"pid": 5000, "pgid": 5000, "start_jiffies": 100,
                             "generation": 2})
    assert h.generation() == 2
    assert h.daemon_pid == 5000
    assert not (tmp_path / "s" / "control.fifo").exists()


def test_restart_stop_emit_cas_lines(fake):
    run, r = fake
    (run / "state.json").write_text(json.dumps(
        {"generation": 7, "status": "running"}))
    h = BootstrapHandle.attach(run)
    h.restart(expect_generation=7, wait=False)
    h.stop(expect_generation=7, wait=False)
    h.spawn(["x"], expect_generation=7, wait=False)
    h.shutdown(wait=False)
    h.restart(wait=False)
    assert r.lines() == [
        {"cmd": "restart", "expect_generation": 7},
        {"cmd": "stop", "expect_generation": 7},
        {"cmd": "spawn", "expect_generation": 7, "argv": ["x"]},
        {"cmd": "exit"},
        {"cmd": "restart"},
    ]


def test_stale_restart_returns_none_without_waiting(fake):
    run, r = fake
    (run / "state.json").write_text(json.dumps({"generation": 7}))
    h = BootstrapHandle.attach(run)
    t0 = time.monotonic()
    assert h.restart(expect_generation=6, timeout=5) is None
    assert time.monotonic() - t0 < 1


def test_stop_and_shutdown_timeout_raise_bootstrap_error(fake, tmp_path):
    run, r = fake
    (run / "state.json").write_text(json.dumps(
        {"generation": 1, "status": "running", "bootstrap_pid": os.getpid()}))
    h = BootstrapHandle.attach(run)
    with pytest.raises(BootstrapError):
        h.stop(timeout=0.2)
    with pytest.raises(BootstrapError):
        h.shutdown(timeout=0.2)


def test_env_hash_matches_bootstrap():
    from hearthphoenix.bootstrap import env_hash
    assert BootstrapHandle.env_hash({"A": "1"}) == env_hash({"A": "1"})


def test_bad_respawn_raises(tmp_path, caplog):
    """spec 5.2.18 (F17): a bad respawn mode no longer raises; it warns and
    launches in auto mode."""
    import logging
    with caplog.at_level(logging.WARNING, logger="hearthphoenix.bootstrap_handle"):
        h = BootstrapHandle.launch(["sleep", "30"], tmp_path / "s", respawn="bogus")
    try:
        h.wait_for_daemon(timeout=10)
        assert h.state()["respawn"] == "auto"
        assert any("'bogus'" in r.getMessage() and "'auto'" in r.getMessage()
                   for r in caplog.records)
    finally:
        h.shutdown(timeout=15)


def test_launch_passthrough_and_lifecycle(tmp_path):
    """respawn, env, cwd, config_hash reach the bootstrap; spawn/restart/
    stop/shutdown follow the command matrix and generations."""
    wd = tmp_path / "wd"
    wd.mkdir()
    env = dict(os.environ, HP_TEST_MARK="1")
    h = BootstrapHandle.launch(DAEMON_CMD, tmp_path / "svc", respawn="hold",
                               env=env, cwd=wd, config_hash="abc",
                               graceful_timeout=2.0)
    try:
        assert h.wait_for_generation(1, timeout=10) == 1
        st = h.state()
        assert st["respawn"] == "hold"
        assert h.config_hash() == "abc"
        assert h.launch_env_hash() == BootstrapHandle.env_hash(env)
        assert h.launch_env == env
        deadline = time.monotonic() + 10
        while not (wd / "cwd.txt").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert (wd / "cwd.txt").read_text() == str(wd)
        # spawn while running is a no-op
        assert h.spawn(timeout=2) is None
        assert h.generation() == 1
        new = h.restart(expect_generation=1, timeout=10)
        assert h.generation() == 2 and new == h.daemon_pid
        h.stop(expect_generation=2, timeout=15)
        assert h.state()["status"] == "stopped" and h.bootstrap_alive()
        pid = h.spawn(timeout=10)
        assert pid == h.daemon_pid and h.generation() == 3
        h.shutdown(timeout=15)
        assert h.proc.returncode == 0
        assert not h.bootstrap_alive()
    finally:
        if h.proc.poll() is None:
            h.proc.kill()
            h.proc.wait()


def test_attached_shutdown(tmp_path):
    h = BootstrapHandle.launch(DAEMON_CMD, tmp_path / "svc",
                               cwd=tmp_path, graceful_timeout=2.0)
    try:
        h.wait_for_generation(1, timeout=10)
        a = BootstrapHandle.attach(tmp_path / "svc")
        a.stop(timeout=15)
        a.shutdown(timeout=15)
        assert not a.bootstrap_alive()
    finally:
        if h.proc.poll() is None:
            h.proc.kill()
        h.proc.wait()
