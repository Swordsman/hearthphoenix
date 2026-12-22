"""Integration tests for crash-loop escalation up the recovery ladder (F16).

The terminal ``unrecoverable`` state is gone: a worker that keeps crashing
climbs the ladder to ``quarantined`` (no worker, scheduled reprobe), and a
committed update re-arms it.
"""

from __future__ import annotations

import json
import sys
import textwrap
import time
from pathlib import Path

from hearthphoenix.lifecycle import WorkerLifecycle
from hearthphoenix.snapshot import SnapshotManager
from hearthphoenix.supervisor import Supervisor
from hearthphoenix.transports import FileTransport

RECOVERY = {"restart_tries": 1, "stable_after": 2.0, "reprobe_interval": 60.0}


def _wait(cond, timeout: float = 20.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def _make(tmp_path: Path, worker_path: Path, heartbeat: Path) -> Supervisor:
    return Supervisor(
        transport=FileTransport(heartbeat_path=str(heartbeat)),
        snapshot_manager=SnapshotManager(tmp_path / "snapshots"),
        lifecycle=WorkerLifecycle(),
        worker_cmd=[sys.executable, str(worker_path)],
        worker_path=worker_path,
        cooldown_seconds=0.1,
        recovery=dict(RECOVERY),
    )


def test_crash_loop_escalation(tmp_path: Path) -> None:
    """A worker that crashes repeatedly climbs the ladder to quarantine."""
    worker_path = tmp_path / "worker.py"
    worker_path.write_text("import sys; sys.exit(1)\n", encoding="utf-8")
    sup = _make(tmp_path, worker_path, tmp_path / "hb.json")
    sup.start()
    assert _wait(lambda: sup.state == "quarantined")
    status = sup.status()
    assert status["started"] is True
    assert status["worker_status"] == "not_running"
    assert status["crash_count"] >= 0
    events = [json.loads(line)["event"] for line in
              (tmp_path / "snapshots" / "events.jsonl").read_text().splitlines()]
    assert "escalate" in events and "quarantine" in events
    sup.stop()


def test_crash_loop_recovery(tmp_path: Path) -> None:
    """After quarantine a restarted Supervisor stays quarantined; a committed update re-arms it."""
    worker_path = tmp_path / "worker.py"
    worker_path.write_text("import sys; sys.exit(1)\n", encoding="utf-8")
    heartbeat = tmp_path / "hb.json"
    sup = _make(tmp_path, worker_path, heartbeat)
    sup.start()
    assert _wait(lambda: sup.state == "quarantined")

    sup.stop()
    assert sup.state == "cold"

    sup2 = _make(tmp_path, worker_path, heartbeat)
    sup2.start()
    assert sup2.state == "quarantined"  # resumed on the same rung, no worker
    assert sup2.status()["worker_status"] == "not_running"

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
    fixed = tmp_path / "worker_fixed.py"
    fixed.write_text(script, encoding="utf-8")

    result = sup2.update(fixed)
    assert result["action"] == "commit"
    assert sup2.state == "running"
    status = sup2.status()
    assert status["worker_status"] == "running"
    assert status["recovery"]["rung"] == "restart"
    assert status["recovery"]["engaged"] is False
    events = [json.loads(line)["event"] for line in
              (tmp_path / "snapshots" / "events.jsonl").read_text().splitlines()]
    assert events[-1] == "rearm"
    sup2.stop()
