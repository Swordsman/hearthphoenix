"""Integration tests for crash-loop detection and escalation."""

from __future__ import annotations

import json
import sys
import textwrap
import time
from pathlib import Path

import pytest

from hearthphoenix.lifecycle import WorkerLifecycle
from hearthphoenix.snapshot import SnapshotManager
from hearthphoenix.supervisor import Supervisor
from hearthphoenix.transports import FileTransport


def test_crash_loop_escalation(tmp_path: Path) -> None:
    """Worker that crashes repeatedly should trigger crash loop detection."""
    worker_path = tmp_path / "worker.py"
    worker_path.write_text("import sys; sys.exit(1)\n", encoding="utf-8")
    snap_dir = tmp_path / "snapshots"
    heartbeat = tmp_path / "hb.json"

    sup = Supervisor(
        transport=FileTransport(heartbeat_path=str(heartbeat)),
        snapshot_manager=SnapshotManager(snap_dir),
        lifecycle=WorkerLifecycle(),
        worker_cmd=[sys.executable, str(worker_path)],
        worker_path=worker_path,
        crash_threshold=1,
        crash_window=30.0,
        cooldown_seconds=0.1,
    )
    # Fast escalation: give up after 3 restarts
    sup._crash_detector.max_restarts = 3
    sup._crash_detector.restart_window_seconds = 30.0

    sup.start()
    # Monitor loop wakes every 1s; 3 crash cycles + cooldowns + margin
    time.sleep(4.5)

    assert sup.state == "unrecoverable"
    status = sup.status()
    assert status["started"] is True
    assert status["crash_count"] >= 0
    sup.stop()


def test_crash_loop_recovery(tmp_path: Path) -> None:
    """After crash loop, manual start() should work with a working worker."""
    worker_path = tmp_path / "worker.py"
    worker_path.write_text("import sys; sys.exit(1)\n", encoding="utf-8")
    snap_dir = tmp_path / "snapshots"
    heartbeat = tmp_path / "hb.json"

    sup = Supervisor(
        transport=FileTransport(heartbeat_path=str(heartbeat)),
        snapshot_manager=SnapshotManager(snap_dir),
        lifecycle=WorkerLifecycle(),
        worker_cmd=[sys.executable, str(worker_path)],
        worker_path=worker_path,
        crash_threshold=1,
        crash_window=30.0,
        cooldown_seconds=0.1,
    )
    sup._crash_detector.max_restarts = 2
    sup._crash_detector.restart_window_seconds = 30.0

    sup.start()
    time.sleep(3.5)
    assert sup.state == "unrecoverable"

    # Stop supervisor so we can start fresh
    sup.stop()
    assert sup.state == "cold"

    # Replace worker with a working version
    script = textwrap.dedent(f"""\
        import json
        import os
        import time

        hb_path = os.environ.get("HEARTH_PHOENIX_HEARTBEAT_PATH", {str(heartbeat)!r})
        while True:
            try:
                with open(hb_path, "w") as f:
                    json.dump({{"status": "ok"}}, f)
            except OSError:
                pass
            time.sleep(0.05)
    """)
    worker_path.write_text(script, encoding="utf-8")

    sup.start()
    time.sleep(0.5)
    assert sup.state == "running"
    status = sup.status()
    assert status["worker_status"] == "running"
    sup.stop()
