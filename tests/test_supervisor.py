"""Integration tests for Supervisor."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

from hearthphoenix.health import HealthResult, HealthStatus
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
    sup.stop()
    assert sup._started is False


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
    sup.stop()
