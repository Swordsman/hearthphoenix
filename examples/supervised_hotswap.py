#!/usr/bin/env python3
"""Pattern 2: Supervised Worker with Hotswap.

An end-to-end demo of transactional updates:
    1. Start a supervisor with worker v1 (REST transport)
    2. Update to a healthy v2: the update is committed
    3. Update to an unhealthy v3: the update is rolled back to v2
    4. Stop cleanly (no worker process is left behind)

Run:
    python examples/supervised_hotswap.py
"""

from __future__ import annotations

import os
import socket
import sys
import tempfile
import textwrap
from pathlib import Path

from hearthphoenix import SnapshotManager, Supervisor, WorkerLifecycle
from hearthphoenix.transports import RestTransport


def create_worker_file(path: Path, version: str, healthy: bool = True) -> None:
    """Write a minimal WorkerApp worker; it serves health on HEARTH_PHOENIX_REST_PORT."""
    status = "ok" if healthy else "unhealthy"
    code = textwrap.dedent(f"""\
    from hearthphoenix.worker import WorkerApp

    app = WorkerApp()

    @app.health_check
    def health():
        return {{"status": {status!r}, "message": "version {version}"}}

    @app.run
    def main():
        app.stopping.wait()

    if __name__ == "__main__":
        app.start()
    """)
    path.write_text(code)


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main() -> int:
    port = free_port()
    # Workers inherit the environment; WorkerApp reads the transport from it.
    os.environ["HEARTH_PHOENIX_TRANSPORT"] = "rest"
    os.environ["HEARTH_PHOENIX_REST_PORT"] = str(port)

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        worker_path = tmp / "worker.py"
        create_worker_file(worker_path, "v1")
        create_worker_file(tmp / "worker_v2.py", "v2")
        create_worker_file(tmp / "worker_v3.py", "v3", healthy=False)

        supervisor = Supervisor(
            transport=RestTransport(port=port),
            snapshot_manager=SnapshotManager(tmp / "snapshots"),
            lifecycle=WorkerLifecycle(log_mode="inherit"),
            worker_cmd=[sys.executable, str(worker_path)],
            worker_path=str(worker_path),
            crash_threshold=3,
            crash_window=10.0,
            cooldown_seconds=2.0,
        )

        ok = True
        print("=== Starting supervisor with worker v1 ===")
        supervisor.start()
        try:
            status = supervisor.status()
            print(f"Worker PID: {status['worker_pid']}  state: {status['state']}")

            print("\n=== Updating to healthy worker v2 ===")
            result = supervisor.update(str(tmp / "worker_v2.py"))
            print(f"Update v2: action={result['action']} success={result['success']} "
                  f"health={result['health'].status.value} ({result['health'].message})")
            ok &= result["action"] == "commit"

            print("\n=== Updating to unhealthy worker v3 ===")
            result = supervisor.update(str(tmp / "worker_v3.py"))
            print(f"Update v3: action={result['action']} success={result['success']} "
                  f"health={result['health'].status.value} ({result['health'].message})")
            ok &= result["action"] == "rollback"
            ok &= "v2" in worker_path.read_text()
            print(f"Running version after rollback: {'v2' if 'v2' in worker_path.read_text() else '?'}")
            print(f"Final state: {supervisor.status()['state']}")
        finally:
            print("\n=== Stopping supervisor ===")
            supervisor.stop()
        print("Done." if ok else "Unexpected update outcome.")
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
