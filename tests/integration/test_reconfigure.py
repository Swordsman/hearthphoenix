"""Integration tests for runtime reconfiguration."""

from __future__ import annotations

import json
import socket
import sys
import textwrap
import time
from pathlib import Path

import pytest

from hearthphoenix.health import HealthResult, HealthStatus
from hearthphoenix.lifecycle import WorkerLifecycle
from hearthphoenix.snapshot import SnapshotManager
from hearthphoenix.supervisor import Supervisor
from hearthphoenix.transports import FileTransport, RestTransport


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("", 0))
        return int(s.getsockname()[1])


def test_reconfigure_transport(tmp_path: Path) -> None:
    """Swap from FileTransport to RestTransport while worker is running."""
    worker_path = tmp_path / "worker.py"
    heartbeat = tmp_path / "hb.json"
    snap_dir = tmp_path / "snapshots"
    port = _free_port()

    # Start with a FileTransport worker
    file_script = textwrap.dedent(f"""\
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
    worker_path.write_text(file_script, encoding="utf-8")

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
    assert isinstance(sup.transport, FileTransport)

    # Write a REST worker to worker_path so the restarted worker speaks REST
    rest_script = textwrap.dedent(f"""\
        import json
        import os
        from http.server import BaseHTTPRequestHandler, HTTPServer

        port = int(os.environ.get("HEARTH_PHOENIX_REST_PORT", "{port}"))

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/health":
                    body = json.dumps({{"status": "ok"}}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()
            def log_message(self, format, *args):
                pass

        server = HTTPServer(("127.0.0.1", port), Handler)
        server.serve_forever()
    """)
    worker_path.write_text(rest_script, encoding="utf-8")

    new_transport = RestTransport(port=port)
    sup.reconfigure(transport=new_transport)

    # Reconfigure should have restarted the worker with the new transport
    time.sleep(0.6)
    assert isinstance(sup.transport, RestTransport)
    assert sup.state == "running"
    status = sup.status()
    assert status["worker_status"] == "running"
    assert status["transport_connected"] is True

    sup.stop()


def test_reconfigure_health_check(tmp_path: Path) -> None:
    """Swap health check callable at runtime."""
    worker_path = tmp_path / "worker.py"
    heartbeat = tmp_path / "hb.json"
    snap_dir = tmp_path / "snapshots"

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

    call_counts = {"old": 0, "new": 0}

    def old_health_check() -> HealthResult:
        call_counts["old"] += 1
        return HealthResult(status=HealthStatus.HEALTHY)

    def new_health_check() -> HealthResult:
        call_counts["new"] += 1
        return HealthResult(status=HealthStatus.HEALTHY)

    sup = Supervisor(
        transport=FileTransport(heartbeat_path=str(heartbeat)),
        snapshot_manager=SnapshotManager(snap_dir),
        lifecycle=WorkerLifecycle(),
        health_check=old_health_check,
        worker_cmd=[sys.executable, str(worker_path)],
        worker_path=worker_path,
    )

    sup.start()
    time.sleep(0.4)
    assert sup.state == "running"

    # Trigger an update to exercise the old health check
    update_worker = tmp_path / "worker_same.py"
    update_worker.write_text(worker_path.read_text(encoding="utf-8"), encoding="utf-8")
    sup.update(update_worker)
    assert call_counts["old"] > 0
    old_count = call_counts["old"]

    sup.reconfigure(health_check=new_health_check)

    # Trigger another update to exercise the new health check
    update_worker2 = tmp_path / "worker_same2.py"
    update_worker2.write_text(worker_path.read_text(encoding="utf-8"), encoding="utf-8")
    sup.update(update_worker2)

    # Old health check should not have been called further,
    # new health check should have been called.
    assert call_counts["new"] > 0
    assert call_counts["old"] == old_count

    sup.stop()
