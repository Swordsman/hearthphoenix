"""Stress tests for HearthPhoenix."""

from __future__ import annotations

import json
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


def _make_worker(path: Path, heartbeat: Path, version: str) -> None:
    script = textwrap.dedent(f"""\
        import json
        import os
        import signal
        import sys
        import time

        def _on_term(s, f):
            sys.exit(0)

        def _run():
            signal.signal(signal.SIGTERM, _on_term)
            hb_path = os.environ.get("HEARTH_PHOENIX_HEARTBEAT_PATH", {str(heartbeat)!r})
            while True:
                try:
                    with open(hb_path, "w") as f:
                        json.dump({{"status": "ok", "version": {version!r}}}, f)
                except OSError:
                    pass
                time.sleep(0.02)

        # Guard the run loop: contract verification imports this file under a
        # non-__main__ module name to introspect it. Without this guard the
        # import would execute the infinite loop and the probe subprocess would
        # block until its timeout — turning each update() into a multi-second
        # stall. Real WorkerContract workers must guard their entrypoint too.
        if __name__ == "__main__":
            _run()
    """)
    path.write_text(script, encoding="utf-8")


@pytest.mark.slow
def test_stress_rapid_updates(tmp_path: Path) -> None:
    """Perform 100 rapid updates and verify no leaks or corruption."""
    worker_path = tmp_path / "worker.py"
    heartbeat = tmp_path / "hb.json"
    snap_dir = tmp_path / "snapshots"

    _make_worker(worker_path, heartbeat, "base")

    def health_check():
        # Fast health check so 100 updates complete in reasonable time
        return HealthResult(status=HealthStatus.HEALTHY)

    transport = FileTransport(heartbeat_path=str(heartbeat))
    sup = Supervisor(
        transport=transport,
        snapshot_manager=SnapshotManager(snap_dir, max_snapshots=10),
        lifecycle=WorkerLifecycle(),
        health_check=health_check,
        worker_cmd=[sys.executable, str(worker_path)],
        worker_path=worker_path,
    )

    sup.start()
    time.sleep(0.4)
    assert sup.state == "running"

    for i in range(100):
        new_worker = tmp_path / f"worker_{i}.py"
        _make_worker(new_worker, heartbeat, f"v{i}")
        result = sup.update(new_worker)
        assert result["success"] is True, f"Update {i} failed: {result}"
        assert sup.state == "running"

    status = sup.status()
    assert status["state"] == "running"
    assert status["worker_status"] == "running"
    assert status["safe_version_exists"] is True

    # Snapshot count should be reasonable (pruned to max_snapshots)
    assert status["snapshots"] <= 12  # max 10 + margin for pre/post update

    # No temp files left behind
    temps = list(tmp_path.glob("*.tmp"))
    assert len(temps) == 0, f"Temp files left behind: {temps}"

    sup.stop()
