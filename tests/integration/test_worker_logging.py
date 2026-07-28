"""Integration tests for worker log capture modes."""

from __future__ import annotations

import json
import os
import sys
import textwrap
import time
from pathlib import Path

import pytest

from hearthphoenix.lifecycle import WorkerLifecycle
from hearthphoenix.snapshot import SnapshotManager
from hearthphoenix.supervisor import Supervisor
from hearthphoenix.transports import FileTransport


def test_worker_logs_to_file(tmp_path: Path) -> None:
    """Worker output is captured to rotating log files."""
    worker_path = tmp_path / "worker.py"
    heartbeat = tmp_path / "hb.json"
    snap_dir = tmp_path / "snapshots"
    log_dir = tmp_path / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    script = textwrap.dedent("""\
        import json
        import os
        import sys
        import time

        hb_path = os.environ.get("HEARTH_PHOENIX_HEARTBEAT_PATH", "")
        print("hello from worker stdout", flush=True)
        print("hello from worker stderr", file=sys.stderr, flush=True)

        while True:
            try:
                with open(hb_path, "w") as f:
                    json.dump({"status": "ok"}, f)
            except OSError:
                pass
            time.sleep(0.05)
    """)
    worker_path.write_text(script, encoding="utf-8")

    lifecycle = WorkerLifecycle(log_mode="file")
    # Monkey-patch to use temp log dir
    original_ensure = lifecycle._ensure_log_file

    def _mock_ensure() -> Path:
        log_path = log_dir / f"worker-{time.strftime('%Y%m%d-%H%M%S')}.log"
        log_path.touch(exist_ok=True)
        return log_path

    lifecycle._ensure_log_file = _mock_ensure

    transport = FileTransport(heartbeat_path=str(heartbeat))
    sup = Supervisor(
        transport=transport,
        snapshot_manager=SnapshotManager(snap_dir),
        lifecycle=lifecycle,
        worker_cmd=[sys.executable, str(worker_path)],
        worker_path=worker_path,
    )

    sup.start()
    time.sleep(0.4)
    assert sup.state == "running"

    sup.stop()
    time.sleep(0.2)

    logs = list(log_dir.glob("worker-*.log"))
    assert len(logs) >= 1, "No log files found"

    combined = "\n".join(log.read_text(encoding="utf-8") for log in logs)
    assert "hello from worker stdout" in combined
    assert "hello from worker stderr" in combined


def test_worker_logs_inherit(tmp_path: Path) -> None:
    """Worker output inherits parent stdout."""
    worker_path = tmp_path / "worker.py"
    heartbeat = tmp_path / "hb.json"
    snap_dir = tmp_path / "snapshots"
    marker_file = tmp_path / "marker.txt"

    script = textwrap.dedent(f"""\
        import json
        import os
        import sys
        import time

        hb_path = os.environ.get("HEARTH_PHOENIX_HEARTBEAT_PATH", "")
        marker = {str(marker_file)!r}
        print("INHERIT_TEST_OUTPUT", flush=True)
        with open(marker, "w") as f:
            f.write("ready")

        while True:
            try:
                with open(hb_path, "w") as f:
                    json.dump({{"status": "ok"}}, f)
            except OSError:
                pass
            time.sleep(0.05)
    """)
    worker_path.write_text(script, encoding="utf-8")

    lifecycle = WorkerLifecycle(log_mode="inherit")
    transport = FileTransport(heartbeat_path=str(heartbeat))
    sup = Supervisor(
        transport=transport,
        snapshot_manager=SnapshotManager(snap_dir),
        lifecycle=lifecycle,
        worker_cmd=[sys.executable, str(worker_path)],
        worker_path=worker_path,
    )

    sup.start()
    # Wait until the worker has printed and written its marker
    for _ in range(50):
        if marker_file.exists():
            break
        time.sleep(0.01)

    assert sup.state == "running"
    assert marker_file.exists(), "Worker did not run far enough to write marker"

    sup.stop()
