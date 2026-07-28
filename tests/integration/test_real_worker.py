"""Integration tests with real subprocess workers."""

from __future__ import annotations

import os
import signal
import sys
import textwrap
import time
from pathlib import Path

import pytest

from hearthphoenix.health import HealthResult, HealthStatus
from hearthphoenix.lifecycle import WorkerLifecycle
from hearthphoenix.snapshot import SnapshotManager
from hearthphoenix.supervisor import Supervisor
from hearthphoenix.transports import FileTransport


def _write_file_worker(path: Path, version_file: Path, heartbeat: Path, version: str) -> None:
    script = textwrap.dedent(f"""\
        import json
        import os
        import signal
        import sys
        import time

        def _on_term(signum, frame):
            sys.exit(0)

        signal.signal(signal.SIGTERM, _on_term)

        hb_path = os.environ.get("HEARTH_PHOENIX_HEARTBEAT_PATH", {str(heartbeat)!r})
        version_path = {str(version_file)!r}
        version = {version!r}

        with open(version_path, "w") as f:
            f.write(version)

        while True:
            try:
                with open(hb_path, "w") as f:
                    json.dump({{"status": "ok"}}, f)
            except OSError:
                pass
            time.sleep(0.05)
    """)
    path.write_text(script, encoding="utf-8")


def test_real_worker_hotswap(tmp_path: Path) -> None:
    """Start a worker, hotswap to a new version, verify new version is running."""
    worker_path = tmp_path / "worker.py"
    version_file = tmp_path / "version.txt"
    heartbeat = tmp_path / "hb.json"
    snap_dir = tmp_path / "snapshots"

    _write_file_worker(worker_path, version_file, heartbeat, "v1")

    transport = FileTransport(heartbeat_path=str(heartbeat))
    sup = Supervisor(
        transport=transport,
        snapshot_manager=SnapshotManager(snap_dir),
        lifecycle=WorkerLifecycle(),
        worker_cmd=[sys.executable, str(worker_path)],
        worker_path=worker_path,
    )

    sup.start()
    time.sleep(0.4)

    assert version_file.read_text(encoding="utf-8") == "v1"
    assert sup.state == "running"
    status = sup.status()
    assert status["worker_status"] == "running"

    # Prepare v2 worker in a separate file
    v2_path = tmp_path / "worker_v2.py"
    _write_file_worker(v2_path, version_file, heartbeat, "v2")

    result = sup.update(v2_path)
    assert result["success"] is True
    assert result["action"] == "commit"
    assert sup.state == "running"
    assert version_file.read_text(encoding="utf-8") == "v2"

    sup.stop()


def test_real_worker_rollback(tmp_path: Path) -> None:
    """Update to a broken worker, verify rollback restores the working version."""
    worker_path = tmp_path / "worker.py"
    version_file = tmp_path / "version.txt"
    heartbeat = tmp_path / "hb.json"
    snap_dir = tmp_path / "snapshots"

    _write_file_worker(worker_path, version_file, heartbeat, "v1")

    transport = FileTransport(heartbeat_path=str(heartbeat))
    sup = Supervisor(
        transport=transport,
        snapshot_manager=SnapshotManager(snap_dir),
        lifecycle=WorkerLifecycle(),
        worker_cmd=[sys.executable, str(worker_path)],
        worker_path=worker_path,
    )

    sup.start()
    time.sleep(0.4)
    assert version_file.read_text(encoding="utf-8") == "v1"
    assert sup.state == "running"

    # Broken v2 worker that crashes immediately
    v2_path = tmp_path / "worker_v2.py"
    v2_path.write_text("import sys; sys.exit(1)\n", encoding="utf-8")

    result = sup.update(v2_path)
    assert result["success"] is False
    assert result["action"] == "rollback"
    assert sup.state == "running"
    # Rolled-back worker should still report v1
    assert version_file.read_text(encoding="utf-8") == "v1"

    sup.stop()


def test_real_worker_graceful_shutdown(tmp_path: Path) -> None:
    """Verify SIGTERM is sent and worker has time to clean up."""
    worker_path = tmp_path / "worker.py"
    cleanup_file = tmp_path / "clean_exit"
    heartbeat = tmp_path / "hb.json"
    snap_dir = tmp_path / "snapshots"

    script = textwrap.dedent(f"""\
        import json
        import os
        import signal
        import sys
        import time

        hb_path = os.environ.get("HEARTH_PHOENIX_HEARTBEAT_PATH", {str(heartbeat)!r})
        cleanup_path = {str(cleanup_file)!r}

        def handler(signum, frame):
            with open(cleanup_path, "w") as f:
                f.write("clean_exit")
            sys.exit(0)

        signal.signal(signal.SIGTERM, handler)

        while True:
            try:
                with open(hb_path, "w") as f:
                    json.dump({{"status": "ok"}}, f)
            except OSError:
                pass
            time.sleep(0.05)
    """)
    worker_path.write_text(script, encoding="utf-8")

    transport = FileTransport(heartbeat_path=str(heartbeat))
    sup = Supervisor(
        transport=transport,
        snapshot_manager=SnapshotManager(snap_dir),
        lifecycle=WorkerLifecycle(),
        worker_cmd=[sys.executable, str(worker_path)],
        worker_path=worker_path,
    )

    sup.start()
    time.sleep(0.4)
    assert sup.state == "running"

    sup.stop()
    time.sleep(0.2)
    assert cleanup_file.exists()
    assert cleanup_file.read_text(encoding="utf-8") == "clean_exit"


def test_real_worker_forced_kill(tmp_path: Path) -> None:
    """Verify SIGKILL is sent when worker ignores SIGTERM."""
    worker_path = tmp_path / "worker.py"
    heartbeat = tmp_path / "hb.json"
    snap_dir = tmp_path / "snapshots"

    script = textwrap.dedent("""\
        import json
        import os
        import signal
        import time

        hb_path = os.environ.get("HEARTH_PHOENIX_HEARTBEAT_PATH", "")
        signal.signal(signal.SIGTERM, signal.SIG_IGN)

        while True:
            try:
                with open(hb_path, "w") as f:
                    json.dump({"status": "ok"}, f)
            except OSError:
                pass
            time.sleep(0.05)
    """)
    worker_path.write_text(script, encoding="utf-8")

    transport = FileTransport(heartbeat_path=str(heartbeat))
    sup = Supervisor(
        transport=transport,
        snapshot_manager=SnapshotManager(snap_dir),
        lifecycle=WorkerLifecycle(),
        worker_cmd=[sys.executable, str(worker_path)],
        worker_path=worker_path,
    )

    sup.start()
    time.sleep(0.4)
    assert sup.state == "running"

    pid = sup._proc.pid
    sup.stop()
    time.sleep(0.3)

    # Verify process no longer exists
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
