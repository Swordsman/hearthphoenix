"""Integration tests for Supervisor."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

from hearthphoenix.capabilities import Capability
from hearthphoenix.health import HealthCheck, HealthResult, HealthStatus
from hearthphoenix.lifecycle import WorkerLifecycle
from hearthphoenix.snapshot import SnapshotManager
from hearthphoenix.supervisor import Supervisor
from hearthphoenix.transports import FileTransport


@pytest.fixture
def tmp_worker_dir(tmp_path: Path):
    return tmp_path


def test_supervisor_start_stop(tmp_worker_dir: Path):
    source = tmp_worker_dir / "worker.py"
    source.write_text("import time; time.sleep(60)")
    snap_dir = tmp_worker_dir / "snapshots"
    mgr = SnapshotManager(snap_dir)
    lifecycle = WorkerLifecycle()
    transport = FileTransport(heartbeat_path=str(tmp_worker_dir / "hb.json"))

    def health_check():
        return HealthResult(status=HealthStatus.HEALTHY)

    sup = Supervisor(
        transport=transport,
        snapshot_manager=mgr,
        lifecycle=lifecycle,
        health_check=health_check,
        worker_cmd=[sys.executable, str(source)],
        worker_path=source,
    )
    sup.start()
    assert sup._started is True
    assert sup._proc is not None
    assert sup._proc.poll() is None
    assert sup.state == "running"
    sup.stop()
    assert sup._started is False
    assert sup.state == "cold"


def test_supervisor_update_rollback(tmp_worker_dir: Path):
    source = tmp_worker_dir / "worker.py"
    source.write_text("import time; time.sleep(60)")
    snap_dir = tmp_worker_dir / "snapshots"
    mgr = SnapshotManager(snap_dir)
    lifecycle = WorkerLifecycle()
    transport = FileTransport(heartbeat_path=str(tmp_worker_dir / "hb.json"))

    call_count = 0

    def health_check():
        nonlocal call_count
        call_count += 1
        # Return UNHEALTHY for the first 5 calls (update health check retries),
        # then HEALTHY for the rollback health check and any subsequent calls.
        if call_count <= 5:
            return HealthResult(status=HealthStatus.UNHEALTHY)
        return HealthResult(status=HealthStatus.HEALTHY)

    sup = Supervisor(
        transport=transport,
        snapshot_manager=mgr,
        lifecycle=lifecycle,
        health_check=health_check,
        worker_cmd=[sys.executable, str(source)],
        worker_path=source,
    )
    sup.start()
    time.sleep(0.2)

    bad_source = tmp_worker_dir / "worker_bad.py"
    bad_source.write_text("import time; time.sleep(60)")
    result = sup.update(bad_source)
    assert result["success"] is False
    assert result["action"] == "rollback"
    sup.stop()


def test_supervisor_crash_loop(tmp_worker_dir: Path):
    source = tmp_worker_dir / "worker.py"
    source.write_text("import sys; sys.exit(1)")
    snap_dir = tmp_worker_dir / "snapshots"
    mgr = SnapshotManager(snap_dir)
    lifecycle = WorkerLifecycle()
    transport = FileTransport(heartbeat_path=str(tmp_worker_dir / "hb.json"))

    sup = Supervisor(
        transport=transport,
        snapshot_manager=mgr,
        lifecycle=lifecycle,
        worker_cmd=[sys.executable, str(source)],
        worker_path=source,
        crash_threshold=2,
        crash_window=30.0,
    )
    sup.start()
    time.sleep(2.5)  # Allow multiple crash/restart cycles
    status = sup.status()
    # After crash loop, the supervisor should still be running and have tried to restart
    assert status["started"] is True
    # Crash count may be 0 because crashes are cleared when a loop is detected,
    # but restart_count should reflect the recovery attempts.
    assert status["restart_count"] > 0, "Expected at least one restart to be recorded"
    sup.stop()


# Gap 1.2: HealthCheck ABC support


class DummyHealthCheck(HealthCheck):
    def check(self) -> HealthResult:
        return HealthResult(status=HealthStatus.HEALTHY)


def test_supervisor_healthcheck_instance(tmp_worker_dir: Path):
    source = tmp_worker_dir / "worker.py"
    source.write_text("import time; time.sleep(60)")
    snap_dir = tmp_worker_dir / "snapshots"
    mgr = SnapshotManager(snap_dir)
    lifecycle = WorkerLifecycle()
    transport = FileTransport(heartbeat_path=str(tmp_worker_dir / "hb.json"))

    sup = Supervisor(
        transport=transport,
        snapshot_manager=mgr,
        lifecycle=lifecycle,
        health_check=DummyHealthCheck(),
        worker_cmd=[sys.executable, str(source)],
        worker_path=source,
    )
    sup.start()
    time.sleep(0.2)
    assert sup.state == "running"
    sup.stop()


# Gap 1.5 / F16: crash loop escalates up the recovery ladder to quarantine
# (the old terminal UNRECOVERABLE state is never set).


def test_supervisor_crash_loop_escalation(tmp_worker_dir: Path):
    source = tmp_worker_dir / "worker.py"
    source.write_text("import sys; sys.exit(1)")
    snap_dir = tmp_worker_dir / "snapshots"
    mgr = SnapshotManager(snap_dir)
    lifecycle = WorkerLifecycle()
    transport = FileTransport(heartbeat_path=str(tmp_worker_dir / "hb.json"))

    sup = Supervisor(
        transport=transport,
        snapshot_manager=mgr,
        lifecycle=lifecycle,
        worker_cmd=[sys.executable, str(source)],
        worker_path=source,
        cooldown_seconds=0.1,
        recovery={"restart_tries": 1, "stable_after": 2.0, "reprobe_interval": 60.0},
    )
    sup.start()
    deadline = time.monotonic() + 20.0
    while time.monotonic() < deadline and sup.state != "quarantined":
        assert sup.state != "unrecoverable"
        time.sleep(0.05)
    status = sup.status()
    assert status["state"] == "quarantined"
    assert status["worker_status"] == "not_running"
    assert status["recovery"]["rung"] == "quarantine"
    sup.stop()


# Gap 1.6: Rollback failure path


def test_supervisor_rollback_failure_degraded(tmp_worker_dir: Path):
    source = tmp_worker_dir / "worker.py"
    source.write_text("import time; time.sleep(60)")
    snap_dir = tmp_worker_dir / "snapshots"
    mgr = SnapshotManager(snap_dir)
    lifecycle = WorkerLifecycle()
    transport = FileTransport(heartbeat_path=str(tmp_worker_dir / "hb.json"))

    call_count = 0

    def health_check():
        nonlocal call_count
        call_count += 1
        # Always unhealthy to trigger rollback, then rollback health check also fails
        return HealthResult(status=HealthStatus.UNHEALTHY)

    sup = Supervisor(
        transport=transport,
        snapshot_manager=mgr,
        lifecycle=lifecycle,
        health_check=health_check,
        worker_cmd=[sys.executable, str(source)],
        worker_path=source,
    )
    sup.start()
    time.sleep(0.2)

    bad_source = tmp_worker_dir / "worker_bad.py"
    bad_source.write_text("import time; time.sleep(60)")
    result = sup.update(bad_source)
    assert result["success"] is False
    assert result["action"] in ("rollback-failed", "rollback-failed-recovered")
    assert isinstance(result["health"], HealthResult)
    assert result["state"] == sup.state
    assert "health" in result, "Expected 'health' key in update result"
    # After rollback failure, supervisor attempts cold restart from the same source.
    # The source is valid (just unhealthy per health_check), so cold restart should succeed.
    assert sup.state == "running", f"Expected running after cold restart, got {sup.state}"
    sup.stop()


# Gap 1.8: reconfigure releases lock during hooks


def test_supervisor_reconfigure(tmp_worker_dir: Path):
    source = tmp_worker_dir / "worker.py"
    source.write_text("import time; time.sleep(60)")
    snap_dir = tmp_worker_dir / "snapshots"
    mgr = SnapshotManager(snap_dir)
    lifecycle = WorkerLifecycle()
    transport = FileTransport(heartbeat_path=str(tmp_worker_dir / "hb.json"))

    def health_check():
        return HealthResult(status=HealthStatus.HEALTHY)

    sup = Supervisor(
        transport=transport,
        snapshot_manager=mgr,
        lifecycle=lifecycle,
        health_check=health_check,
        worker_cmd=[sys.executable, str(source)],
        worker_path=source,
    )
    sup.start()
    time.sleep(0.2)

    new_transport = FileTransport(heartbeat_path=str(tmp_worker_dir / "hb2.json"))
    sup.reconfigure(transport=new_transport)
    assert sup.transport is new_transport
    sup.stop()


# Gap 1.10: _validate_source import_check


def test_validate_source_syntax(tmp_worker_dir: Path):
    source = tmp_worker_dir / "worker.py"
    source.write_text("import time\ntime.sleep(60)\n")
    snap_dir = tmp_worker_dir / "snapshots"
    mgr = SnapshotManager(snap_dir)
    sup = Supervisor(
        transport=FileTransport(),
        snapshot_manager=mgr,
        lifecycle=WorkerLifecycle(),
        worker_path=source,
    )
    sup._validate_source(source)  # should not raise


def test_validate_source_import_check(tmp_worker_dir: Path):
    source = tmp_worker_dir / "good_worker.py"
    source.write_text("import os\n")
    snap_dir = tmp_worker_dir / "snapshots"
    mgr = SnapshotManager(snap_dir)
    sup = Supervisor(
        transport=FileTransport(),
        snapshot_manager=mgr,
        lifecycle=WorkerLifecycle(),
        worker_path=source,
    )
    sup._validate_source(source, import_check=True)  # should not raise


def test_validate_source_import_check_fails(tmp_worker_dir: Path):
    source = tmp_worker_dir / "bad_worker.py"
    source.write_text("import nonexistent_module_12345\n")
    snap_dir = tmp_worker_dir / "snapshots"
    mgr = SnapshotManager(snap_dir)
    sup = Supervisor(
        transport=FileTransport(),
        snapshot_manager=mgr,
        lifecycle=WorkerLifecycle(),
        worker_path=source,
    )
    with pytest.raises(ValueError):
        sup._validate_source(source, import_check=True)


# Gap 1.6: state property coverage


def test_supervisor_state_transitions(tmp_worker_dir: Path):
    source = tmp_worker_dir / "worker.py"
    source.write_text("import time; time.sleep(60)")
    snap_dir = tmp_worker_dir / "snapshots"
    mgr = SnapshotManager(snap_dir)
    lifecycle = WorkerLifecycle()
    transport = FileTransport(heartbeat_path=str(tmp_worker_dir / "hb.json"))

    sup = Supervisor(
        transport=transport,
        snapshot_manager=mgr,
        lifecycle=lifecycle,
        worker_cmd=[sys.executable, str(source)],
        worker_path=source,
    )
    assert sup.state == "cold"
    sup.start()
    assert sup.state == "running"
    sup.stop()
    assert sup.state == "cold"


def test_supervisor_wrap_auto_configuration(tmp_worker_dir: Path):
    source = tmp_worker_dir / "worker.py"
    source.write_text(
        "import signal\n"
        "def handler(signum, frame):\n"
        "    pass\n"
        "signal.signal(signal.SIGTERM, handler)\n"
        "import time\n"
        "time.sleep(60)\n"
    )
    supervisor, report = Supervisor.wrap(source, snapshot_dir=str(tmp_worker_dir / "snapshots"))
    assert supervisor.worker_path == source
    assert report.guarantee_level.name == "GRACEFUL"
    assert Capability.SIGTERM_HANDLER in report.detected
