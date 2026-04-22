"""Tests for WorkerLifecycle."""

from __future__ import annotations

import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from hearthphoenix.health import HealthResult, HealthStatus
from hearthphoenix.lifecycle import WorkerLifecycle


@pytest.fixture
def lifecycle():
    return WorkerLifecycle()


def test_spawn_and_kill(lifecycle: WorkerLifecycle):
    cmd = [sys.executable, "-c", "import time; time.sleep(60)"]
    proc = lifecycle.spawn(cmd, {})
    assert proc.poll() is None
    assert lifecycle.kill(proc, graceful_timeout=1.0) is True
    assert proc.poll() is not None


def test_kill_force(lifecycle: WorkerLifecycle):
    # Process that ignores SIGTERM
    cmd = [
        sys.executable,
        "-c",
        "import signal, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "time.sleep(60)",
    ]
    proc = lifecycle.spawn(cmd, {})
    assert proc.poll() is None
    time.sleep(0.3)  # Allow child to install signal handler
    result = lifecycle.kill(proc, graceful_timeout=0.5)
    # Should need SIGKILL
    assert result is False
    assert proc.poll() is not None


def test_await_healthy_passes(lifecycle: WorkerLifecycle):
    def check():
        return HealthResult(status=HealthStatus.HEALTHY)

    result = lifecycle.await_healthy(check, timeout=2.0, retries=3)
    assert result.status == HealthStatus.HEALTHY


def test_await_healthy_fails(lifecycle: WorkerLifecycle):
    def check():
        return HealthResult(status=HealthStatus.UNHEALTHY)

    result = lifecycle.await_healthy(check, timeout=1.0, retries=2)
    assert result.status == HealthStatus.UNHEALTHY


def test_rollback_and_restart(tmp_path: Path, lifecycle: WorkerLifecycle):
    safe = tmp_path / "safe.py"
    target = tmp_path / "target.py"
    safe.write_text("safe")
    target.write_text("target")
    cmd = [sys.executable, str(target)]
    proc = lifecycle.rollback_and_restart(safe, target, cmd, {})
    # Process will immediately exit because target.py is not a proper script,
    # but we can verify the file was restored
    assert target.read_text() == "safe"


def test_spawn_inherits_parent_env(lifecycle: WorkerLifecycle):
    cmd = [sys.executable, "-c", "import os, sys; sys.exit(0 if 'PATH' in os.environ else 1)"]
    proc = lifecycle.spawn(cmd, {"CUSTOM_VAR": "123"})
    proc.wait(timeout=5.0)
    assert proc.returncode == 0


def test_spawn_stdout_stderr_devnull(lifecycle: WorkerLifecycle):
    cmd = [sys.executable, "-c", "import sys; print('stdout'); print('stderr', file=sys.stderr)"]
    proc = lifecycle.spawn(cmd, {})
    proc.wait(timeout=5.0)
    # stdout/stderr were redirected to DEVNULL, so proc should exit cleanly
    assert proc.returncode == 0


# Gap 1.4: log_mode tests


def test_spawn_log_mode_inherit():
    lifecycle = WorkerLifecycle(log_mode="inherit")
    cmd = [sys.executable, "-c", "import time; time.sleep(60)"]
    proc = lifecycle.spawn(cmd, {})
    assert proc.poll() is None
    lifecycle.kill(proc, graceful_timeout=1.0)
    assert proc.poll() is not None


def test_spawn_log_mode_file(tmp_path: Path):
    # Override log dir to avoid polluting home directory
    lifecycle = WorkerLifecycle(log_mode="file")
    log_dir = tmp_path / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    # Monkey-patch _ensure_log_file to use our temp dir
    original_ensure = lifecycle._ensure_log_file

    def _mock_ensure():
        log_path = log_dir / f"worker-{time.strftime('%Y%m%d-%H%M%S')}.log"
        log_path.touch(exist_ok=True)
        return log_path

    lifecycle._ensure_log_file = _mock_ensure

    cmd = [sys.executable, "-c", "print('hello from worker')"]
    proc = lifecycle.spawn(cmd, {})
    proc.wait(timeout=5.0)
    assert proc.returncode == 0

    # Verify log file was written and contains worker output
    logs = list(log_dir.glob("worker-*.log"))
    assert len(logs) >= 1
    combined = "\n".join(log.read_text(encoding="utf-8") for log in logs)
    assert "hello from worker" in combined
