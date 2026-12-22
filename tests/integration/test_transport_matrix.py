"""Supervised hotswap commit and rollback through each of the five transports (spec 12.3.3).

Each worker version is a WorkerApp script: v1 and v2 healthy, v3 unhealthy.
For ``cli`` the supervisor's health command reads the file the worker writes
at ``$HP_TEST_HEALTH_FILE`` (``ok`` or ``bad`` at startup) and exits 0 iff ok.
"""

from __future__ import annotations

import os
import sys
import textwrap
import time
from pathlib import Path

import pytest

from hearthphoenix.health import HealthResult, HealthStatus
from hearthphoenix.lifecycle import WorkerLifecycle
from hearthphoenix.snapshot import SnapshotManager
from hearthphoenix.supervisor import Supervisor
from hearthphoenix.transports import (
    CliTransport,
    FileTransport,
    PipeTransport,
    RestTransport,
    SocketTransport,
)
from tests.helpers import free_port

ROOT = str(Path(__file__).resolve().parents[2])
TRANSPORTS = ["rest", "socket", "file", "pipe", "cli"]

WORKER_TEMPLATE = """\
import os, time
from hearthphoenix.worker import WorkerApp

VERSION = {version!r}
HEALTHY = {healthy!r}
health_file = os.environ.get("HP_TEST_HEALTH_FILE", "")

app = WorkerApp()

@app.health_check
def health():
    return HEALTHY

@app.shutdown
def bye():
    # Drop this incarnation's health file so a successor is never judged by it.
    try:
        os.unlink(health_file)
    except FileNotFoundError:
        pass

@app.run
def main():
    while True:
        time.sleep(0.05)

# Side effects only when run as the worker: the supervisor's contract
# discovery imports this file and must not count as an incarnation.
if __name__ == "__main__":
    with open(health_file + ".tmp", "w") as fh:
        fh.write("ok" if HEALTHY else "bad")
    os.rename(health_file + ".tmp", health_file)
    with open(os.environ["HP_TEST_VERSION_LOG"], "a") as fh:
        fh.write(f"{{VERSION}}:{{os.getpid()}}\\n")
    app.start()
"""

CLI_HEALTH_CODE = (
    "import os, sys\n"
    "try:\n"
    "    s = open(os.environ['HP_TEST_HEALTH_FILE']).read().strip()\n"
    "except OSError:\n"
    "    s = ''\n"
    "print(s)\n"
    "sys.exit(0 if s == 'ok' else 1)\n"
)


def _write_version(path: Path, version: str, healthy: bool) -> Path:
    path.write_text(WORKER_TEMPLATE.format(version=version, healthy=healthy), encoding="utf-8")
    return path


def _make_transport(kind: str, tmp_path: Path):
    if kind == "rest":
        return RestTransport(port=free_port())
    if kind == "socket":
        return SocketTransport(socket_path=str(tmp_path / "w.sock"))
    if kind == "file":
        return FileTransport(heartbeat_path=str(tmp_path / "hb.json"))
    if kind == "pipe":
        return PipeTransport()
    return CliTransport(health_cmd=[sys.executable, "-c", CLI_HEALTH_CODE])


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:  # a zombie is not a running process
        with open(f"/proc/{pid}/stat", encoding="utf-8") as fh:
            return fh.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def _versions(log: Path) -> list[tuple[str, int]]:
    out = []
    for line in log.read_text(encoding="utf-8").splitlines():
        v, pid = line.split(":")
        out.append((v, int(pid)))
    return out


@pytest.fixture
def matrix(tmp_path, monkeypatch):
    """Build a supervisor factory; tear down every supervisor and check for strays."""
    monkeypatch.setenv("HP_TEST_HEALTH_FILE", str(tmp_path / "health.txt"))
    monkeypatch.setenv("HP_TEST_VERSION_LOG", str(tmp_path / "versions.log"))
    monkeypatch.setenv("HEARTH_PHOENIX_HEARTBEAT_INTERVAL", "0.1")
    monkeypatch.setenv("PYTHONPATH", ROOT + os.pathsep + os.environ.get("PYTHONPATH", ""))
    sups: list[Supervisor] = []

    def build(kind: str) -> Supervisor:
        worker = _write_version(tmp_path / "worker.py", "v1", True)
        sup = Supervisor(
            transport=_make_transport(kind, tmp_path),
            snapshot_manager=SnapshotManager(tmp_path / "snapshots"),
            lifecycle=WorkerLifecycle(),
            worker_cmd=[sys.executable, str(worker)],
            worker_path=worker,
        )
        sups.append(sup)
        sup.start(wait_healthy=True, timeout=10.0)
        return sup

    yield build
    for sup in sups:
        sup.stop()
    log = tmp_path / "versions.log"
    if log.exists():
        strays = [(v, pid) for v, pid in _versions(log) if _pid_alive(pid)]
        assert strays == [], f"stray worker processes: {strays}"


def _assert_result_shape(result: dict) -> None:
    assert set(result) >= {"success", "action", "state", "health"}
    assert isinstance(result["health"], HealthResult)


@pytest.mark.parametrize("kind", TRANSPORTS)
def test_healthy_update_commits(kind, matrix, tmp_path):
    sup = matrix(kind)
    v2 = _write_version(tmp_path / "v2.py", "v2", True)
    result = sup.update(v2)
    _assert_result_shape(result)
    assert result["success"] is True
    assert result["action"] == "commit"
    assert result["state"] == "running" == sup.state
    assert result["health"].status is HealthStatus.HEALTHY
    running = _versions(tmp_path / "versions.log")
    assert [v for v, _ in running] == ["v1", "v2"]
    assert not _pid_alive(running[0][1])
    assert _pid_alive(running[1][1])
    assert sup._proc is not None and sup._proc.pid == running[1][1]
    assert "VERSION = 'v2'" in (tmp_path / "worker.py").read_text(encoding="utf-8")


@pytest.mark.parametrize("kind", TRANSPORTS)
def test_unhealthy_update_rolls_back_to_safe(kind, matrix, tmp_path):
    sup = matrix(kind)
    assert sup.update(_write_version(tmp_path / "v2.py", "v2", True))["action"] == "commit"
    result = sup.update(_write_version(tmp_path / "v3.py", "v3", False))
    _assert_result_shape(result)
    assert result["success"] is False
    assert result["action"] == "rollback"
    assert result["state"] == "running" == sup.state
    assert result["health"].status is not HealthStatus.HEALTHY
    running = _versions(tmp_path / "versions.log")
    assert [v for v, _ in running] == ["v1", "v2", "v3", "v2"]
    assert all(not _pid_alive(pid) for _, pid in running[:3])
    assert _pid_alive(running[3][1])
    assert sup._proc is not None and sup._proc.pid == running[3][1]
    assert "VERSION = 'v2'" in (tmp_path / "worker.py").read_text(encoding="utf-8")
    # The safe version left running answers healthy through the transport.
    end = time.monotonic() + 10
    health = sup.transport.health_check(timeout=2.0)
    while health.status is not HealthStatus.HEALTHY and time.monotonic() < end:
        time.sleep(0.1)
        health = sup.transport.health_check(timeout=2.0)
    assert health.status is HealthStatus.HEALTHY, health
