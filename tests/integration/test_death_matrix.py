"""Death matrix (fleet spec 2): real bootstrap + BootstrapLifecycle + Supervisor."""

from __future__ import annotations

import signal
import sys

import pytest

from hearthphoenix.procid import same_process

from ._supervisor_harness import ServiceHarness, group_empty, wait_for

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"),
                                reason="Linux subreaper and /proc")


@pytest.fixture
def service(tmp_path):
    h = ServiceHarness(tmp_path)
    try:
        yield h
    finally:
        h.stop_all()


def test_worker_dies_supervisor_alive(service):
    """Row a / fixture kill-worker: held-dead recorded, Supervisor decides, FIFO respawn."""
    sup = service.start_supervisor()
    st = service.state()
    assert st["respawn"] == "hold" and st["generation"] == 1
    boot = st["bootstrap_pid"]
    old = service.kill_worker()
    # Hold mode decides nothing: it records the death as held-dead first.
    held = wait_for(lambda: (service.state().get("last_exit") or {}).get("generation") == 1
                    and service.state(), what="held-dead record")
    assert held["last_exit"]["signal"] == signal.SIGKILL
    new = wait_for(lambda: service.daemon().get("generation") == 2 and service.daemon(),
                   what="Supervisor respawn")
    # Respawn went via FIFO spawn on the same bootstrap, not a relaunch.
    assert service.bootstrap_pid() == boot
    assert new["pid"] != old["pid"]
    assert not same_process(old["pid"], old["start_jiffies"])
    wait_for(lambda: sup._proc is not None and sup._proc.pid == new["pid"],
             what="Supervisor bound to new proxy")
    # Crash recorded by policy, not raised.
    assert len(sup._crash_detector._crashes) == 1
    assert sup.state == "running"


def test_supervisor_dies_worker_alive(service):
    """Row b / fixture kill-supervisor-adopt: attach path, zero worker downtime."""
    p1, info1 = service.start_supervisor_process()
    d1 = service.daemon()
    boot = service.bootstrap_pid()
    assert info1 == {"pid": d1["pid"], "generation": 1}
    service.kill_supervisor_process(p1)
    assert same_process(d1["pid"], d1["start_jiffies"])  # worker unaffected
    p2, info2 = service.start_supervisor_process()
    assert info2 == {"pid": d1["pid"], "generation": 1}  # adopted, not respawned
    assert same_process(d1["pid"], d1["start_jiffies"])  # same incarnation throughout
    st = service.state()
    assert st["generation"] == 1 and st["bootstrap_pid"] == boot
    assert st["daemon"]["start_jiffies"] == d1["start_jiffies"]


def test_both_die_cold_start(service):
    """Row c: adoption finds held-dead and cold-starts; generation continues."""
    p1, info1 = service.start_supervisor_process()
    boot = service.bootstrap_pid()
    service.kill_supervisor_process(p1)
    old = service.kill_worker()
    wait_for(lambda: service.state().get("status") == "held-dead", what="held-dead")
    assert service.state()["held_exit"]["generation"] == 1
    p2, info2 = service.start_supervisor_process()
    assert info2["generation"] == 2  # continues, never resets to 1
    assert info2["pid"] != old["pid"]
    st = service.state()
    assert st["bootstrap_pid"] == boot and st["status"] == "running"
    assert st["generation"] == 2


def test_bootstrap_dies_orphan_group_killed(service):
    """Row d: lifecycle group-kills the orphan, relaunches bootstrap; counted as a crash."""
    sup = service.start_supervisor()
    old = service.daemon()
    old_boot = service.kill_bootstrap()
    assert same_process(old["pid"], old["start_jiffies"])  # orphaned, still alive
    new = wait_for(lambda: (service.bootstrap_pid() not in (None, old_boot))
                   and service.daemon().get("generation") == 2 and service.daemon(),
                   what="bootstrap relaunch")
    assert not same_process(old["pid"], old["start_jiffies"])
    assert group_empty(old["pgid"])  # no orphaned worker group
    assert new["pgid"] != old["pgid"]
    wait_for(lambda: sup._proc is not None and sup._proc.pid == new["pid"],
             what="Supervisor bound to relaunched worker")
    assert len(sup._crash_detector._crashes) == 1
    assert sup.state == "running"


def test_harness_teardown_kills_every_tree(tmp_path):
    """stop_all reaps supervisors, bootstraps and daemon groups it observed."""
    h = ServiceHarness(tmp_path)
    try:
        p, _ = h.start_supervisor_process()
        d = h.daemon()
        boot = h.bootstrap_pid()
    finally:
        h.stop_all()
    assert p.poll() is not None
    assert not same_process(boot, None)
    assert not same_process(d["pid"], d["start_jiffies"])
    assert group_empty(d["pgid"])
