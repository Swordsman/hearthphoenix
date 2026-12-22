"""Tests for FleetManager (hearthphoenix/fleet.py)."""

from __future__ import annotations

import sys

import pytest

from hearthphoenix.bootstrap_handle import BootstrapError
from hearthphoenix.fleet import FleetManager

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
def fleet(tmp_path):
    f = FleetManager(tmp_path / "fleet")
    yield f
    for name in f.services():
        h = f.get(name)
        if h.proc is not None and h.proc.poll() is None:
            h.proc.terminate()  # graceful: bootstrap stops its daemon
            try:
                h.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                h.proc.kill()
            h.proc.wait()


def test_launch_two_services(fleet):
    fleet.launch("alpha", DAEMON_CMD, graceful_timeout=2.0)
    fleet.launch("beta", DAEMON_CMD, graceful_timeout=2.0)
    fleet.get("alpha").wait_for_daemon(timeout=10)
    fleet.get("beta").wait_for_daemon(timeout=10)
    assert fleet.services() == ["alpha", "beta"]
    statuses = fleet.status_all()
    assert statuses["alpha"]["daemon_alive"]
    assert statuses["beta"]["daemon_alive"]
    assert statuses["alpha"]["daemon_pid"] != statuses["beta"]["daemon_pid"]


def test_double_launch_rejected(fleet):
    fleet.launch("svc", DAEMON_CMD, graceful_timeout=2.0)
    fleet.get("svc").wait_for_daemon(timeout=10)
    with pytest.raises(BootstrapError):
        fleet.launch("svc", DAEMON_CMD)


def test_restart_one_service(fleet):
    fleet.launch("svc", DAEMON_CMD, graceful_timeout=2.0)
    old = fleet.get("svc").wait_for_daemon(timeout=10)
    new = fleet.restart("svc")
    assert new != old
    assert fleet.status("svc")["restarts"] >= 1


def test_stop_all(fleet):
    fleet.launch("a", DAEMON_CMD, graceful_timeout=2.0)
    fleet.launch("b", DAEMON_CMD, graceful_timeout=2.0)
    fleet.get("a").wait_for_daemon(timeout=10)
    fleet.get("b").wait_for_daemon(timeout=10)
    fleet.stop_all()
    statuses = fleet.status_all()
    assert not statuses["a"]["daemon_alive"]
    assert not statuses["b"]["daemon_alive"]


def test_discovery_from_run_dirs(fleet, tmp_path):
    fleet.launch("svc", DAEMON_CMD, graceful_timeout=2.0)
    fleet.get("svc").wait_for_daemon(timeout=10)
    # A fresh manager over the same root discovers the running service
    other = FleetManager(tmp_path / "fleet")
    assert other.services() == ["svc"]
    assert other.status("svc")["daemon_alive"]
    other.stop("svc")


def test_unknown_service(fleet):
    with pytest.raises(KeyError):
        fleet.get("ghost")


def test_cli_end_to_end(tmp_path):
    import json
    import subprocess

    root = str(tmp_path / "fleet")

    def cli(*args):
        r = subprocess.run(
            [sys.executable, "-m", "hearthphoenix.fleet", "--root", root, *args],
            capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout)

    launched = cli("launch", "svc", "--graceful-timeout", "2.0", "--", *DAEMON_CMD)
    assert launched["daemon_pid"] > 0
    assert cli("list") == ["svc"]
    st = cli("status", "svc")
    assert st["daemon_alive"]
    new = cli("restart", "svc")
    assert new["daemon_pid"] != launched["daemon_pid"]
    cli("stop", "svc")
    assert not cli("status", "svc")["daemon_alive"]
