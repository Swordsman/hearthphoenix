"""Supervisor orchestrator."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .contracts import Contract, precondition
from .health import HealthResult, HealthStatus, CrashLoopDetector
from .lifecycle import WorkerLifecycle
from .snapshot import SnapshotManager
from .transports.base import Transport

logger = logging.getLogger(__name__)


class Supervisor(Contract):
    """Owns transport, snapshot manager, and worker lifecycle."""

    def __init__(
        self,
        transport: Transport,
        snapshot_manager: SnapshotManager,
        lifecycle: WorkerLifecycle,
        health_check: Callable[[], HealthResult] | None = None,
        *,
        worker_cmd: list[str] | None = None,
        worker_path: str | Path | None = None,
        crash_threshold: int = 3,
        crash_window: float = 30.0,
    ) -> None:
        self.transport = transport
        self.snapshots = snapshot_manager
        self.lifecycle = lifecycle
        self.health_check = health_check
        self.worker_cmd = worker_cmd or []
        self.worker_path = Path(worker_path) if worker_path else None

        self._proc: subprocess.Popen | None = None
        self._started = False
        self._lock = threading.Lock()
        self._crash_detector = CrashLoopDetector(
            threshold=crash_threshold, window_seconds=crash_window
        )
        self._monitor_thread: threading.Thread | None = None
        self._stop_event = threading.Event()

    @precondition(lambda self: not self._started)
    def start(self) -> None:
        """Start the supervisor and the initial worker."""
        self.transport.on_supervisor_start()
        if self.worker_path and self.worker_path.exists():
            safe = self.snapshots.get_safe_path()
            if safe is None:
                snap = self.snapshots.snapshot(self.worker_path, label="auto-start")
                self.snapshots.promote(snap)

        config = self.transport.configure()
        proc = self.lifecycle.spawn(self.worker_cmd, config)
        with self._lock:
            self._proc = proc
            self._started = True
        self._stop_event.clear()

        self._monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self._monitor_thread.start()
        logger.info("Supervisor started with worker PID %s", proc.pid)

    def update(self, source_path: str | Path) -> dict[str, Any]:
        """Transactional update: validate, snapshot, swap, health-check, commit/rollback."""
        source_path = Path(source_path).expanduser().resolve()
        if not source_path.exists():
            raise FileNotFoundError(f"Source path does not exist: {source_path}")

        # Validate
        self._validate_source(source_path)

        # Snapshot current
        if self.worker_path and self.worker_path.exists():
            self.snapshots.snapshot(self.worker_path, label="pre-update")

        with self._lock:
            # Stop old worker
            if self._proc is not None and self._proc.poll() is None:
                self.lifecycle.kill(self._proc, graceful_timeout=5.0)
            self._proc = None

            # Atomic swap of worker_path
            if self.worker_path:
                tmp_path = self.worker_path.with_suffix('.tmp')
                if tmp_path.exists():
                    if tmp_path.is_dir():
                        shutil.rmtree(tmp_path)
                    else:
                        tmp_path.unlink()
                if source_path.is_dir():
                    shutil.copytree(source_path, tmp_path)
                else:
                    shutil.copy2(source_path, tmp_path)
                os.replace(tmp_path, self.worker_path)

            config = self.transport.configure()
            new_proc = self.lifecycle.spawn(self.worker_cmd, config)
            self._proc = new_proc

        # Health check
        if self.health_check is not None:
            result = self.lifecycle.await_healthy(
                self.health_check, timeout=10.0, retries=5
            )
        else:
            result = self.transport.health_check(timeout=10.0)

        if result.status == HealthStatus.HEALTHY:
            # Commit
            new_snap = (
                self.snapshots.snapshot(self.worker_path, label="post-update")
                if self.worker_path
                else None
            )
            if new_snap:
                self.snapshots.promote(new_snap)
            with self._lock:
                self._crash_detector.reset()
            logger.info("Update committed successfully")
            return {"success": True, "action": "commit", "health": result}
        else:
            # Rollback
            logger.warning("Update failed health check; rolling back")
            with self._lock:
                if self._proc is not None and self._proc.poll() is None:
                    self.lifecycle.kill(self._proc, graceful_timeout=3.0)
                self._proc = None

                safe = self.snapshots.get_safe_path()
                if safe and self.worker_path:
                    self._proc = self.lifecycle.rollback_and_restart(
                        safe, self.worker_path, self.worker_cmd, config
                    )
                rollback_proc = self._proc

            if rollback_proc:
                # Re-run health check on rolled-back version
                if self.health_check is not None:
                    rollback_result = self.lifecycle.await_healthy(
                        self.health_check, timeout=10.0, retries=5
                    )
                else:
                    rollback_result = self.transport.health_check(timeout=10.0)
                if rollback_result.status != HealthStatus.HEALTHY:
                    logger.critical("Rollback version failed health check; stopping worker")
                    with self._lock:
                        if self._proc is not None and self._proc.poll() is None:
                            self.lifecycle.kill(self._proc, graceful_timeout=3.0)
                        self._proc = None
                    return {"success": False, "action": "rollback-failed", "health": result}
                logger.info("Rollback complete; worker restarted from safe version")
            return {"success": False, "action": "rollback", "health": result}

    def stop(self) -> None:
        """Stop the supervisor and worker."""
        self._stop_event.set()
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                self.lifecycle.kill(self._proc, graceful_timeout=5.0)
            self._proc = None
            self._started = False
        self.transport.on_supervisor_stop()
        if self._monitor_thread is not None:
            self._monitor_thread.join(timeout=5.0)
            self._monitor_thread = None
        logger.info("Supervisor stopped")

    def status(self) -> dict[str, Any]:
        """Return supervisor status."""
        with self._lock:
            proc = self._proc
            started = self._started
        proc_status = "not_running"
        if proc is not None:
            proc_status = (
                "running"
                if proc.poll() is None
                else f"exited({proc.returncode})"
            )
        return {
            "started": started,
            "worker_pid": proc.pid if proc else None,
            "worker_status": proc_status,
            "transport_connected": self.transport.is_connected(),
            "crash_count": self._crash_detector.crash_count,
            "snapshots": len(self.snapshots.list_snapshots()),
            "safe_version_exists": self.snapshots.get_safe_path() is not None,
        }

    def reconfigure(
        self,
        transport: Transport | None = None,
        snapshot_manager: SnapshotManager | None = None,
        lifecycle: WorkerLifecycle | None = None,
        health_check: Callable[[], HealthResult] | None = None,
    ) -> None:
        """Swap injected dependencies without restarting the supervisor process."""
        with self._lock:
            if transport is not None:
                old = self.transport
                self.transport = transport
                old.on_supervisor_stop()
                self.transport.on_supervisor_start()
            if snapshot_manager is not None:
                self.snapshots = snapshot_manager
            if lifecycle is not None:
                self.lifecycle = lifecycle
            if health_check is not None:
                self.health_check = health_check
        logger.info("Supervisor reconfigured")

    def _validate_source(self, source_path: Path) -> None:
        """Basic validation of source code."""
        if source_path.is_dir():
            py_files = list(source_path.rglob("*.py"))
            if not py_files:
                raise ValueError("Source directory contains no Python files")
        elif source_path.suffix == ".py":
            # Syntax check
            compile(source_path.read_text(encoding="utf-8"), str(source_path), "exec")
        else:
            # Non-Python files are allowed but not validated
            pass

    def _monitor_loop(self) -> None:
        """Watch for unexpected child death and crash loops."""
        while not self._stop_event.is_set():
            self._stop_event.wait(1.0)
            with self._lock:
                started = self._started
                proc = self._proc
            if not started:
                continue

            if proc is not None and proc.poll() is not None:
                # Child died unexpectedly
                exit_code = proc.returncode
                logger.error("Worker exited unexpectedly with code %s", exit_code)
                in_loop = self._crash_detector.record_crash()
                if in_loop:
                    logger.critical("Crash loop detected — entering cooldown")
                    time.sleep(10.0)

                safe = self.snapshots.get_safe_path()
                if safe and self.worker_path:
                    config = self.transport.configure()
                    try:
                        new_proc = self.lifecycle.rollback_and_restart(
                            safe, self.worker_path, self.worker_cmd, config
                        )
                        with self._lock:
                            self._proc = new_proc
                        logger.info("Restarted worker from safe version after crash")
                    except Exception:
                        logger.exception("Failed to restart worker after crash")
                elif self.worker_cmd:
                    config = self.transport.configure()
                    try:
                        new_proc = self.lifecycle.spawn(self.worker_cmd, config)
                        with self._lock:
                            self._proc = new_proc
                        logger.info("Restarted worker without safe version")
                    except Exception:
                        logger.exception("Failed to restart worker")
