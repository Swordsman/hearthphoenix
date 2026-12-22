"""Supervisor orchestrator."""

from __future__ import annotations

import logging
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .capabilities import Capability, CapabilityScanner, CapabilityReport, GuaranteeLevel
from .contracts import (
    Contract,
    VerificationReport,
    precondition,
    run_contract_verification,
)
from .health import HealthCheck, HealthResult, HealthStatus, CrashLoopDetector
from .lifecycle import WorkerLifecycle
from .snapshot import SnapshotManager, replace_path
from .transports.base import Transport

logger = logging.getLogger(__name__)


class Supervisor(Contract):
    """Owns transport, snapshot manager, and worker lifecycle."""

    def __init__(
        self,
        transport: Transport,
        snapshot_manager: SnapshotManager,
        lifecycle: WorkerLifecycle,
        health_check: Callable[[], HealthResult] | HealthCheck | None = None,
        *,
        worker_cmd: list[str] | None = None,
        worker_path: str | Path | None = None,
        crash_threshold: int = 3,
        crash_window: float = 30.0,
        cooldown_seconds: float = 10.0,
    ) -> None:
        self.transport = transport
        self.snapshots = snapshot_manager
        self.lifecycle = lifecycle
        self.health_check = health_check
        self.worker_cmd = worker_cmd or []
        self.worker_path = Path(worker_path) if worker_path else None

        self._proc: subprocess.Popen | None = None
        self._started = False
        self._state = "cold"
        self._lock = threading.Lock()
        self._op_lock = threading.RLock()
        self._crash_detector = CrashLoopDetector(
            threshold=crash_threshold, window_seconds=crash_window
        )
        self._cooldown_seconds = cooldown_seconds
        self._monitor_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._capability_report: CapabilityReport | None = None
        self._verification_report: VerificationReport | None = None
        self._prior_verification_report: VerificationReport | None = None

    @property
    def state(self) -> str:
        """Return current supervisor state.

        States:
            cold          — no worker started
            running       — worker is up and healthy
            updated       — new version deployed, awaiting health confirmation
            rolling_back  — reverting to safe version
            degraded      — worker missing, attempting recovery
            unrecoverable — crash loop max exceeded, manual intervention required
        """
        with self._lock:
            return self._state

    def _set_state(self, value: str) -> None:
        with self._lock:
            old = self._state
            self._state = value
            if old != value:
                logger.info("Supervisor state: %s -> %s", old, value)

    def _invoke_health_check(self) -> HealthResult:
        """Dispatch to either a callable or a HealthCheck instance."""
        if self.health_check is None:
            raise RuntimeError("No health_check configured")
        if isinstance(self.health_check, HealthCheck):
            return self.health_check.check()
        return self.health_check()

    def _run_contract_verification_if_applicable(self) -> VerificationReport | None:
        """Run contract verification on the worker file if it supports WorkerContract.

        Returns the report, or ``None`` if the worker file is not a Python
        file or does not contain a WorkerContract subclass.
        """
        if (
            self.worker_path is None
            or not self.worker_path.exists()
            or self.worker_path.suffix != ".py"
        ):
            return None
        try:
            report = run_contract_verification(self.worker_path)
            # Only store if there are declared operations (WorkerContract detected)
            if report.verified:
                logger.info(
                    "Contract verification complete: %d verified, %d unverified",
                    sum(1 for v in report.verified.values() if v),
                    len(report.unverified_operations),
                )
                return report
            return None
        except Exception:
            logger.debug("Contract verification skipped (not a WorkerContract worker)", exc_info=True)
            return None

    def _await_health(self, timeout: float = 5.0, retries: int = 5) -> HealthResult:
        """Wait for the worker to become healthy via the configured check or transport."""
        if self.health_check is not None:
            return self.lifecycle.await_healthy(
                self._invoke_health_check, timeout=timeout, retries=retries
            )
        return self.lifecycle.await_healthy(
            lambda: self.transport.health_check(timeout=timeout),
            timeout=timeout,
            retries=retries,
        )

    def _kill_current(self, graceful_timeout: float) -> None:
        """Detach the current worker under ``_lock`` and kill it outside the lock."""
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is not None and proc.poll() is None:
            self.lifecycle.kill(proc, graceful_timeout=graceful_timeout)

    @precondition(lambda self, wait_healthy=False, timeout=10.0: not self._started)
    def start(self, wait_healthy: bool = False, timeout: float = 10.0) -> None:
        """Start the supervisor and the initial worker.

        With ``wait_healthy=True`` the call waits up to ``timeout`` seconds for
        the worker to report healthy; if it does not, the worker is stopped,
        the supervisor returns to ``cold`` and ``RuntimeError`` is raised.
        """
        with self._op_lock:
            self.transport.on_supervisor_start()
            self._recover_interrupted_update()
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
                self._state = "running"
            self._stop_event.clear()

            # If transport supports process binding (e.g., PipeTransport), bind it now
            if hasattr(self.transport, "set_process"):
                self.transport.set_process(proc)

            if wait_healthy:
                result = self._await_health(timeout=timeout, retries=5)
                if result.status != HealthStatus.HEALTHY:
                    self._kill_current(graceful_timeout=5.0)
                    with self._lock:
                        self._started = False
                        self._state = "cold"
                    self.transport.on_supervisor_stop()
                    raise RuntimeError(
                        f"Worker failed to become healthy: {result.message}"
                    )

            self._monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True)
            self._monitor_thread.start()

            # Run contract verification on first start (backward compatible —
            # non-WorkerContract workers are silently skipped).
            self._verification_report = self._run_contract_verification_if_applicable()

            logger.info("Supervisor started with worker PID %s", proc.pid)

    def update(self, source_path: str | Path) -> dict[str, Any]:
        """Transactional update: validate, snapshot, swap, health-check, commit/rollback.

        Returns ``{"success", "action", "state", "health"}`` where ``action`` is
        one of ``commit``, ``rollback``, ``rollback-failed-recovered`` or
        ``rollback-failed`` and ``state`` is the actual state after the call.
        Raises ``ValueError`` if the supervisor has no ``worker_path``.
        """
        with self._op_lock:
            if self.worker_path is None:
                raise ValueError("update() requires worker_path")
            self._write_intent(source_path)
            try:
                return self._update_locked(source_path)
            finally:
                self._clear_intent()

    INTENT_NAME = "update.intent"

    def _intent_path(self) -> Path:
        return Path(self.snapshots.snapshot_dir) / self.INTENT_NAME

    def _write_intent(self, source_path: str | Path) -> None:
        """Atomically write the update intent marker into the snapshot dir."""
        path = self._intent_path()
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        data = {"source": str(source_path), "pid": os.getpid(), "started_at": time.time()}
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.rename(tmp, path)

    def _clear_intent(self) -> None:
        try:
            self._intent_path().unlink()
        except FileNotFoundError:
            pass

    def _recover_interrupted_update(self) -> None:
        """Restore the safe version if a previous update was interrupted."""
        if not self._intent_path().exists():
            return
        safe = self.snapshots.get_safe_path()
        if safe is None or self.worker_path is None:
            logger.warning("Found %s but no safe snapshot to restore; ignoring", self._intent_path())
            self._clear_intent()
            return
        self.lifecycle.reset()
        replace_path(safe.resolve(), self.worker_path)
        self._clear_intent()
        logger.warning(
            "Interrupted update detected; restored safe version %s over %s",
            safe, self.worker_path,
        )

    def _update_locked(self, source_path: str | Path) -> dict[str, Any]:
        source_path = Path(source_path).expanduser().resolve()
        if not source_path.exists():
            raise FileNotFoundError(f"Source path does not exist: {source_path}")
        worker_path = self.worker_path
        assert worker_path is not None

        self._validate_source(source_path)

        if worker_path.exists():
            self.snapshots.snapshot(worker_path, label="pre-update")

        self._prior_verification_report = self._verification_report

        with self._lock:
            self._state = "updated"
        self._kill_current(graceful_timeout=5.0)

        # Clear stale transport state so the health check validates the new worker
        self.transport.on_supervisor_stop()

        replace_path(source_path, worker_path)

        config = self.transport.configure()
        new_proc = self.lifecycle.spawn(self.worker_cmd, config)
        with self._lock:
            self._proc = new_proc
        if hasattr(self.transport, "set_process"):
            self.transport.set_process(new_proc)

        result = self._await_health()

        if result.status == HealthStatus.HEALTHY:
            new_report = self._run_contract_verification_if_applicable()
            new_snap = self.snapshots.snapshot(worker_path, label="post-update")
            self.snapshots.promote(new_snap)
            with self._lock:
                self._crash_detector.reset()
                self._state = "running"
                if new_report is not None:
                    self._verification_report = new_report
            logger.info("Update committed successfully")
            return {"success": True, "action": "commit", "state": self.state, "health": result}

        logger.warning("Update failed health check; rolling back")
        with self._lock:
            self._state = "rolling_back"
            self._verification_report = self._prior_verification_report
        self._kill_current(graceful_timeout=3.0)

        safe = self.snapshots.get_safe_path()
        rollback_proc = None
        rollback_result = result
        if safe is not None:
            try:
                rollback_proc = self.lifecycle.rollback_and_restart(
                    safe, worker_path, self.worker_cmd, config
                )
            except Exception:
                logger.exception("Rollback restart failed")
        if rollback_proc is not None:
            with self._lock:
                self._proc = rollback_proc
            if hasattr(self.transport, "set_process"):
                self.transport.set_process(rollback_proc)
            rollback_result = self._await_health()
            if rollback_result.status == HealthStatus.HEALTHY:
                with self._lock:
                    self._state = "running"
                logger.info("Rollback complete; worker restarted from safe version")
                return {"success": False, "action": "rollback", "state": self.state, "health": result}
            logger.critical("Rollback version failed health check; stopping worker")
            self._kill_current(graceful_timeout=3.0)
        return self._attempt_recovery_after_rollback(rollback_result)

    def _attempt_recovery_after_rollback(self, health: HealthResult) -> dict[str, Any]:
        """Enter DEGRADED and attempt a cold restart from worker_cmd."""
        self._set_state("degraded")
        if self.worker_cmd:
            config = self.transport.configure()
            try:
                proc = self.lifecycle.spawn(self.worker_cmd, config)
                with self._lock:
                    self._proc = proc
                    self._state = "running"
                if hasattr(self.transport, "set_process"):
                    self.transport.set_process(proc)
                logger.info("Cold restart succeeded after rollback failure")
                return {"success": False, "action": "rollback-failed-recovered", "state": self.state, "health": health}
            except Exception:
                logger.exception("Cold restart failed after rollback failure")
        with self._lock:
            self._started = False
            self._state = "degraded"
        return {"success": False, "action": "rollback-failed", "state": self.state, "health": health}

    def stop(self) -> None:
        """Stop the supervisor and worker, leaving no live worker behind."""
        with self._op_lock:
            self._stop_event.set()
            with self._lock:
                self._started = False
                self._state = "cold"
            self._kill_current(graceful_timeout=5.0)
            self.transport.on_supervisor_stop()
            if self._monitor_thread is not None:
                self._monitor_thread.join(timeout=5.0)
                self._monitor_thread = None
            # S8: a monitor-thread restart may have spawned a worker during the join.
            self._kill_current(graceful_timeout=5.0)
            logger.info("Supervisor stopped")

    @classmethod
    def wrap_worker(
        cls, script_path: str | Path, **kwargs: Any
    ) -> tuple[Supervisor, CapabilityReport]:
        """Auto-configure a Supervisor for a worker script (existing behavior)."""
        script_path = Path(script_path).expanduser().resolve()
        report = CapabilityScanner().scan_script(script_path)

        from .transports import FileTransport

        transport = kwargs.pop("transport", None)
        if transport is None:
            transport = FileTransport()

        health_check = kwargs.pop("health_check", None)
        snapshots = kwargs.pop(
            "snapshot_manager", None
        ) or SnapshotManager(kwargs.pop("snapshot_dir", ".snapshots"))
        lifecycle = kwargs.pop("lifecycle", None) or WorkerLifecycle()
        worker_cmd = kwargs.pop("worker_cmd", None) or ["python", str(script_path)]
        worker_path = kwargs.pop("worker_path", None) or script_path

        supervisor = cls(
            transport=transport,
            snapshot_manager=snapshots,
            lifecycle=lifecycle,
            health_check=health_check,
            worker_cmd=worker_cmd,
            worker_path=worker_path,
            **kwargs,
        )
        supervisor._capability_report = report
        return supervisor, report

    @classmethod
    def wrap(
        cls, script_path: str | Path, **kwargs: Any
    ) -> tuple[Supervisor, CapabilityReport]:
        """Auto-configure a Supervisor based on detected capabilities.

        .. deprecated::
            Use :meth:`wrap_worker` instead. This method will be removed in a
            future release.
        """
        import warnings

        warnings.warn(
            "Supervisor.wrap() is deprecated; use Supervisor.wrap_worker() instead",
            DeprecationWarning,
            stacklevel=2,
        )
        return cls.wrap_worker(script_path, **kwargs)

    @classmethod
    def wrap_daemon(
        cls,
        daemon_cmd: list[str],
        *,
        backend: Any,
        frontends: list[Any],
        **kwargs: Any,
    ) -> tuple[Any, CapabilityReport]:
        """Auto-configure a DaemonWrapper for an external daemon.

        Returns:
            A tuple of (DaemonWrapper, CapabilityReport).
        """
        from .wrappers import DaemonWrapper

        # An external daemon is not a Python script we can scan, so no
        # capabilities are detected and the guarantee level is the floor.
        report = CapabilityReport(
            detected=set(),
            missing=set(Capability),
            guarantee_level=GuaranteeLevel.BRUTE_FORCE,
            risks=[
                "Daemon mode wraps an external process; capabilities are not "
                "scanned. Hotswap and graceful shutdown are best-effort."
            ],
            recommendations=[
                "Provide a custom health_check or FileHealthMonitor for liveness.",
                "Ensure the daemon handles SIGTERM for graceful shutdown.",
            ],
        )

        wrapper = DaemonWrapper(
            daemon_cmd=daemon_cmd,
            backend=backend,
            frontends=frontends,
            **kwargs,
        )
        return wrapper, report

    def status(self) -> dict[str, Any]:
        """Return supervisor status."""
        with self._lock:
            proc = self._proc
            started = self._started
            state = self._state
        proc_status = "not_running"
        if proc is not None:
            proc_status = (
                "running"
                if proc.poll() is None
                else f"exited({proc.returncode})"
            )
        result: dict[str, Any] = {
            "started": started,
            "worker_pid": proc.pid if proc else None,
            "worker_status": proc_status,
            "state": state,
            "transport_connected": self.transport.is_connected(),
            "crash_count": self._crash_detector.crash_count,
            "restart_count": self._crash_detector.restart_count,
            "snapshots": len(self.snapshots.list_snapshots()),
            "safe_version_exists": self.snapshots.get_safe_path() is not None,
        }
        report = getattr(self, "_capability_report", None)
        if report is not None:
            result["guarantee_level"] = report.guarantee_level.name
            result["detected_capabilities"] = [c.value for c in report.detected]
            result["missing_capabilities"] = [c.value for c in report.missing]
            result["hotswap_risk"] = (
                "; ".join(report.risks) if report.risks else "none"
            )
        else:
            result["guarantee_level"] = GuaranteeLevel.BRUTE_FORCE.name
            result["detected_capabilities"] = []
            result["missing_capabilities"] = [c.value for c in Capability]
            result["hotswap_risk"] = (
                "Capabilities not scanned; assume lowest guarantee."
            )

        # Per-operation guarantee matrix from verified contracts
        vreport = getattr(self, "_verification_report", None)
        if vreport is not None and vreport.matrix:
            result["per_operation_guarantees"] = vreport.matrix
            result["verification_status"] = (
                "all_verified" if vreport.all_verified else "partial"
            )
            result["contracts_verified"] = sum(
                1 for v in vreport.verified.values() if v
            )
            result["contracts_unverified"] = len(vreport.unverified_operations)
        else:
            result["per_operation_guarantees"] = {
                op: "UNKNOWN"
                for op in (
                    "start", "stop", "restart", "health_check",
                    "hotswap", "rollback", "state_transfer",
                )
            }
            result["verification_status"] = "not_run"
            result["contracts_verified"] = 0
            result["contracts_unverified"] = 0

        return result

    def reconfigure(
        self,
        transport: Transport | None = None,
        snapshot_manager: SnapshotManager | None = None,
        lifecycle: WorkerLifecycle | None = None,
        health_check: Callable[[], HealthResult] | HealthCheck | None = None,
    ) -> None:
        """Swap injected dependencies without restarting the supervisor process."""
        with self._op_lock:
            # Gap 1.8: validate new transport before swapping, release lock during hooks
            if transport is not None:
                # Validate before any swap
                transport.configure()
                with self._lock:
                    old = self.transport
                    self.transport = transport
                # Release lock while calling external hooks
                old.on_supervisor_stop()
                self.transport.on_supervisor_start()

            with self._lock:
                if snapshot_manager is not None:
                    self.snapshots = snapshot_manager
                if lifecycle is not None:
                    self.lifecycle = lifecycle
                if health_check is not None:
                    self.health_check = health_check
            logger.info("Supervisor reconfigured")

    def _validate_source(
        self, source_path: Path, import_check: bool = False
    ) -> None:
        """Basic validation of source code."""
        if source_path.is_dir():
            py_files = list(source_path.rglob("*.py"))
            if not py_files:
                raise ValueError("Source directory contains no Python files")
            if import_check:
                # Find the first non-__init__.py file to import-check
                for py_file in py_files:
                    if py_file.name == "__init__.py":
                        continue
                    self._import_check_source(py_file)
                    break
        elif source_path.suffix == ".py":
            # Syntax check
            compile(source_path.read_text(encoding="utf-8"), str(source_path), "exec")
            if import_check:
                self._import_check_source(source_path)
        else:
            # Non-Python files are allowed but not validated
            pass

    def _import_check_source(self, source_path: Path) -> None:
        """Attempt to import the module in a subprocess to verify dependencies."""
        cmd = [sys.executable, "-c", f"import importlib.util; spec = importlib.util.spec_from_file_location('__hp_check', {str(source_path)!r}); mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)"]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30.0)
            if proc.returncode != 0:
                raise ValueError(
                    f"Import check failed for {source_path}: {proc.stderr.strip()}"
                )
        except subprocess.TimeoutExpired:
            raise ValueError(f"Import check timed out for {source_path}")

    def _monitor_loop(self) -> None:
        """Watch for unexpected child death and crash loops."""
        while not self._stop_event.is_set():
            self._stop_event.wait(1.0)
            with self._lock:
                started = self._started
                proc = self._proc
                state = self._state
            if not started:
                continue

            if state in ("unrecoverable", "updated", "rolling_back"):
                continue

            if proc is not None and proc.poll() is not None and getattr(proc, "superseded", False):
                logger.info("Worker incarnation superseded; rebinding to new incarnation")
                config = self.transport.configure()
                try:
                    new_proc = self.lifecycle.spawn(self.worker_cmd, config)
                    with self._lock:
                        self._proc = new_proc
                    if hasattr(self.transport, "set_process"):
                        self.transport.set_process(new_proc)
                except Exception:
                    logger.exception("Failed to rebind superseded worker")
                    self._set_state("degraded")
                continue

            if proc is not None and proc.poll() is not None:
                # Child died unexpectedly
                exit_code = proc.returncode
                logger.error("Worker exited unexpectedly with code %s", exit_code)
                in_loop = self._crash_detector.record_crash()
                if in_loop:
                    logger.critical("Crash loop detected — entering cooldown")
                    time.sleep(self._cooldown_seconds)

                # Gap 1.5: check if we should give up
                self._crash_detector.record_restart()
                if self._crash_detector.give_up():
                    logger.critical(
                        "Max restarts (%d) exceeded within window; entering UNRECOVERABLE state",
                        self._crash_detector.max_restarts,
                    )
                    self._set_state("unrecoverable")
                    continue

                safe = self.snapshots.get_safe_path()
                if safe and self.worker_path:
                    config = self.transport.configure()
                    try:
                        new_proc = self.lifecycle.rollback_and_restart(
                            safe, self.worker_path, self.worker_cmd, config
                        )
                        with self._lock:
                            self._proc = new_proc
                            if self._started and self._state not in ("rolling_back", "updated"):
                                self._state = "running"
                        if hasattr(self.transport, "set_process"):
                            self.transport.set_process(new_proc)
                        logger.info("Restarted worker from safe version after crash")
                    except Exception:
                        logger.exception("Failed to restart worker after crash")
                        self._set_state("degraded")
                elif self.worker_cmd:
                    config = self.transport.configure()
                    try:
                        new_proc = self.lifecycle.spawn(self.worker_cmd, config)
                        with self._lock:
                            self._proc = new_proc
                            if self._started and self._state not in ("rolling_back", "updated"):
                                self._state = "running"
                        if hasattr(self.transport, "set_process"):
                            self.transport.set_process(new_proc)
                        logger.info("Restarted worker without safe version")
                    except Exception:
                        logger.exception("Failed to restart worker")
                        self._set_state("degraded")
