"""Tests for supervisor op lock, update result shape, start(wait_healthy), stop (S1-S4, S8)."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest

from hearthphoenix.health import HealthResult, HealthStatus
from hearthphoenix.snapshot import SnapshotManager
from hearthphoenix.supervisor import Supervisor

STATES = {"cold", "running", "updated", "rolling_back", "degraded", "unrecoverable"}


class FakeProc:
    _next = 1000

    def __init__(self) -> None:
        FakeProc._next += 1
        self.pid = FakeProc._next
        self.returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode

    def die(self, code: int = 1) -> None:
        self.returncode = code


class FakeTransport:
    def __init__(self, sup_ref: list) -> None:
        self.sup_ref = sup_ref
        self.violations: list[str] = []

    def _chk(self, name: str) -> None:
        if self.sup_ref and self.sup_ref[0]._lock.locked():
            self.violations.append(name)

    def on_supervisor_start(self) -> None:
        self._chk("on_supervisor_start")

    def on_supervisor_stop(self) -> None:
        self._chk("on_supervisor_stop")

    def configure(self) -> dict[str, str]:
        self._chk("configure")
        return {}

    def health_check(self, timeout: float = 5.0) -> HealthResult:
        self._chk("health_check")
        return HealthResult(status=HealthStatus.HEALTHY)

    def is_connected(self) -> bool:
        return True


class FakeLifecycle:
    """Records calls and flags any lifecycle call made while _lock is held."""

    def __init__(self, sup_ref: list, healthy: list[bool] | None = None, delay: float = 0.0) -> None:
        self.sup_ref = sup_ref
        self.healthy = list(healthy or [])
        self.delay = delay
        self.procs: list[FakeProc] = []
        self.violations: list[str] = []
        self.events: list[str] = []
        self.active = 0
        self.max_active = 0
        self.spawn_hook = None

    def _chk(self, name: str) -> None:
        if self.sup_ref and self.sup_ref[0]._lock.locked():
            self.violations.append(name)
        self.events.append(name)

    def spawn(self, cmd, config):
        self._chk("spawn")
        if self.spawn_hook:
            self.spawn_hook()
        p = FakeProc()
        self.procs.append(p)
        return p

    def kill(self, proc, graceful_timeout=5.0):
        self._chk("kill")
        proc.die(-15)
        return True

    def reset(self):
        self._chk("reset")

    def rollback_and_restart(self, safe, target, cmd, config):
        self._chk("rollback_and_restart")
        return self.spawn(cmd, config)

    def await_healthy(self, fn, timeout=10.0, retries=5):
        self._chk("await_healthy")
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            time.sleep(self.delay)
            ok = self.healthy.pop(0) if self.healthy else True
            return HealthResult(
                status=HealthStatus.HEALTHY if ok else HealthStatus.UNHEALTHY,
                message="ok" if ok else "worker said no",
            )
        finally:
            self.active -= 1

    def live(self) -> list[FakeProc]:
        return [p for p in self.procs if p.poll() is None]


def make(tmp_path: Path, healthy=None, delay=0.0, worker_path=True, health_check=None):
    ref: list = []
    worker = tmp_path / "worker.py"
    worker.write_text("x = 1\n")
    lc = FakeLifecycle(ref, healthy, delay)
    tr = FakeTransport(ref)
    sup = Supervisor(
        transport=tr,  # type: ignore[arg-type]
        snapshot_manager=SnapshotManager(tmp_path / "snaps"),
        lifecycle=lc,  # type: ignore[arg-type]
        health_check=health_check,
        worker_cmd=["fake"],
        worker_path=worker if worker_path else None,
        cooldown_seconds=0.0,
    )
    ref.append(sup)
    return sup, lc, tr


def src(tmp_path: Path, name: str = "v2.py") -> Path:
    p = tmp_path / name
    p.write_text("x = 2\n")
    return p


def check_shape(r: dict[str, Any], sup: Supervisor) -> None:
    assert set(r) == {"success", "action", "state", "health"}
    assert isinstance(r["health"], HealthResult)
    assert r["state"] == sup.state
    assert r["state"] in STATES


def test_fixture_healthy_update_commits(tmp_path):
    sup, lc, tr = make(tmp_path, healthy=[True])
    sup.start()
    try:
        r = sup.update(src(tmp_path))
        check_shape(r, sup)
        assert r["success"] is True and r["action"] == "commit"
        assert r["state"] == "running"
        assert r["health"].status == HealthStatus.HEALTHY
        assert lc.violations == [] and tr.violations == []
    finally:
        sup.stop()
    assert lc.live() == []


def test_fixture_no_worker_path(tmp_path):
    sup, lc, _ = make(tmp_path, worker_path=False)
    sup.start()
    try:
        first = sup._proc
        n_events = len(lc.events)
        with pytest.raises(ValueError, match=r"^update\(\) requires worker_path$"):
            sup.update(src(tmp_path))
        assert sup._proc is first and first.poll() is None
        assert len(lc.events) == n_events
        assert sup.state == "running"
    finally:
        sup.stop()


def test_rollback_shape(tmp_path):
    sup, lc, tr = make(tmp_path, healthy=[False, True])
    sup.start()
    try:
        r = sup.update(src(tmp_path))
        check_shape(r, sup)
        assert r["action"] == "rollback" and r["success"] is False
        assert r["state"] == "running"
        assert r["health"].status == HealthStatus.UNHEALTHY
        assert len(lc.live()) == 1
        assert lc.violations == [] and tr.violations == []
    finally:
        sup.stop()


def test_rollback_failed_recovered_shape(tmp_path):
    sup, lc, tr = make(tmp_path, healthy=[False, False])
    sup.start()
    try:
        r = sup.update(src(tmp_path))
        check_shape(r, sup)
        assert r["action"] == "rollback-failed-recovered"
        assert r["state"] == "running"
        assert r["health"].status == HealthStatus.UNHEALTHY
        assert len(lc.live()) == 1
        assert lc.violations == [] and tr.violations == []
    finally:
        sup.stop()


def test_rollback_failed_shape(tmp_path):
    sup, lc, tr = make(tmp_path, healthy=[False, False])
    sup.start()
    try:
        sup.worker_cmd = []  # cold restart impossible
        r = sup.update(src(tmp_path))
        check_shape(r, sup)
        assert r["action"] == "rollback-failed"
        assert r["state"] == "degraded"
        assert r["health"].status == HealthStatus.UNHEALTHY
        assert lc.live() == []
        assert lc.violations == []
    finally:
        sup.stop()


def test_concurrent_updates_serialized(tmp_path):
    sup, lc, tr = make(tmp_path, healthy=[True, True], delay=0.3)
    sup.start()
    results: list[dict] = []
    try:
        ts = [threading.Thread(target=lambda i=i: results.append(sup.update(src(tmp_path, f"v{i}.py")))) for i in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(10)
        assert len(results) == 2
        assert all(r["action"] == "commit" for r in results)
        assert lc.max_active == 1
        assert lc.violations == [] and tr.violations == []
        assert len(lc.live()) == 1
    finally:
        sup.stop()


def test_lock_order_op_then_state(tmp_path):
    sup, _, _ = make(tmp_path)
    assert isinstance(sup._op_lock, type(threading.RLock()))
    # Holding _op_lock, update path may take _lock; another thread's reconfigure waits.
    sup.start()
    try:
        done = threading.Event()
        with sup._op_lock:
            t = threading.Thread(target=lambda: (sup.reconfigure(health_check=None), done.set()))
            t.start()
            time.sleep(0.2)
            assert not done.is_set()
            assert not sup._lock.locked()
        t.join(5)
        assert done.is_set()
    finally:
        sup.stop()


def test_start_wait_healthy_failure(tmp_path):
    sup, lc, _ = make(tmp_path, healthy=[False])
    with pytest.raises(RuntimeError, match="worker said no"):
        sup.start(wait_healthy=True, timeout=0.5)
    assert sup.state == "cold"
    assert sup._started is False
    assert lc.live() == []
    assert sup._monitor_thread is None
    assert lc.violations == []


def test_start_wait_healthy_success(tmp_path):
    sup, lc, _ = make(tmp_path, healthy=[True])
    sup.start(wait_healthy=True)
    try:
        assert sup.state == "running"
        assert "await_healthy" in lc.events
    finally:
        sup.stop()


def test_start_default_does_not_wait(tmp_path):
    sup, lc, _ = make(tmp_path, healthy=[False])
    sup.start()
    try:
        assert sup.state == "running"
        assert "await_healthy" not in lc.events
    finally:
        sup.stop()


def test_stop_during_monitor_restart_leaves_no_worker(tmp_path):
    sup, lc, _ = make(tmp_path)
    sup.start()
    entered = threading.Event()
    release = threading.Event()

    def hook():
        if threading.current_thread() is sup._monitor_thread:
            entered.set()
            release.wait(5)

    lc.spawn_hook = hook
    sup._proc.die(1)
    assert entered.wait(5), "monitor did not begin restart"
    stopper = threading.Thread(target=sup.stop)
    stopper.start()
    time.sleep(0.2)
    release.set()
    stopper.join(10)
    assert lc.live() == []
    assert sup.state == "cold"
    assert sup._proc is None
