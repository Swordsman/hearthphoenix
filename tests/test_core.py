"""Tests for HearthPhoenix core functionality."""

import json
import tempfile
import time
from pathlib import Path

import pytest

from hearthphoenix import HearthPhoenixService
from hearthphoenix.health import HealthResult, HealthStatus, HealthMonitor
from hearthphoenix.snapshot import SnapshotManager
from hearthphoenix.updater import SelfUpdater, python_syntax_validator


class FakeService(HearthPhoenixService):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._healthy = True

    def health_check(self) -> HealthResult:
        if self._healthy:
            return HealthResult(status=HealthStatus.HEALTHY)
        return HealthResult(status=HealthStatus.UNHEALTHY, message="simulated")


def test_snapshot_manager_create_and_restore():
    with tempfile.TemporaryDirectory() as td:
        sm = SnapshotManager(td, max_snapshots=5)
        src = Path(td) / "source.txt"
        src.write_text("hello v1")

        info = sm.create_snapshot(src, label="v1")
        assert info.snapshot_path.exists()

        dest = Path(td) / "restored.txt"
        sm.restore_snapshot(info.snapshot_path.name, dest)
        assert dest.read_text() == "hello v1"


def test_snapshot_manager_promote_safe():
    with tempfile.TemporaryDirectory() as td:
        sm = SnapshotManager(td, max_snapshots=5)
        src = Path(td) / "main.py"
        src.write_text("code v1")

        info = sm.create_snapshot(src)
        safe = sm.promote_to_safe(info.snapshot_path.name)
        assert safe.exists()
        assert safe.read_text() == "code v1"
        assert sm.get_safe_version() == safe


def test_crash_loop_detector():
    from hearthphoenix.health import CrashLoopDetector

    detector = CrashLoopDetector(threshold=3, window_seconds=1.0)
    assert not detector.record_crash()
    assert not detector.record_crash()
    assert detector.record_crash()
    assert detector.crash_count == 0


def test_health_monitor_calls_check_fn():
    calls = []

    def check():
        calls.append(1)
        return HealthResult(status=HealthStatus.HEALTHY)

    monitor = HealthMonitor(check, interval=0.05, timeout=1.0)
    monitor.start()
    time.sleep(0.2)
    monitor.stop()
    assert len(calls) >= 2


def test_fake_service_lifecycle():
    with tempfile.TemporaryDirectory() as td:
        code = Path(td) / "svc.py"
        code.write_text("print('hello')")

        svc = FakeService(
            name="test",
            code_path=code,
            snapshot_dir=Path(td) / "snapshots",
            health_interval=0.1,
        )
        svc.start()
        assert svc.get_status()["started"]
        svc.stop()
        assert not svc.get_status()["started"]


def test_python_syntax_validator():
    with tempfile.TemporaryDirectory() as td:
        good = Path(td) / "good.py"
        good.write_text("x = 1 + 2\n")
        assert python_syntax_validator(good)

        bad = Path(td) / "bad.py"
        bad.write_text("def foo(:\n")
        assert not python_syntax_validator(bad)


def test_self_updater_rolls_back_on_bad_health():
    with tempfile.TemporaryDirectory() as td:
        current = Path(td) / "svc.py"
        current.write_text("v1")
        new_code = Path(td) / "svc_v2.py"
        new_code.write_text("v2")

        sm = SnapshotManager(Path(td) / "snapshots")

        health_calls = []

        def bad_check():
            health_calls.append(1)
            return HealthResult(status=HealthStatus.UNHEALTHY, message="always bad")

        hm = HealthMonitor(bad_check, interval=0.1, timeout=1.0)
        hm.start()
        try:
            updater = SelfUpdater(sm, health_monitor=hm)

            result = updater.update(
                new_code_path=new_code,
                current_code_path=current,
                wait_for_healthy_secs=0.5,
            )

            assert result["rolled_back"] is True
            assert result["success"] is False
            assert current.read_text() == "v1"
        finally:
            hm.stop()
