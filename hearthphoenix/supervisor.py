"""Supervisor orchestrator."""

from __future__ import annotations

import errno
import logging
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import warnings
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
from .recovery import Decision, Failure, FailureClass, Ladder, RecoveryPolicy, emit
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
        crash_threshold: int | None = None,
        crash_window: float | None = None,
        cooldown_seconds: float = 10.0,
        recovery: dict | None = None,
    ) -> None:
        """Build a Supervisor.

        ``recovery`` is the spec 5.2.17 ladder policy (see
        :meth:`RecoveryPolicy.from_config`); bad keys warn and use defaults.
        ``crash_threshold`` and ``crash_window`` are deprecated: they map onto
        ``restart_tries`` and onto ``quick_death``/``post_change_window``
        unless ``recovery`` sets those keys. ``cooldown_seconds`` is the base
        of the restart rung's backoff (attempt n >= 2 waits
        ``cooldown_seconds * 2**(n-2)``, capped at 60 s).
        """
        self.transport = self._transport_for(transport, lifecycle)
        self.snapshots = snapshot_manager
        self.lifecycle = lifecycle
        self.health_check = health_check
        self.worker_path = Path(worker_path) if worker_path else None
        self.worker_cmd = list(worker_cmd) if worker_cmd else self._default_worker_cmd(
            self.worker_path)

        self._proc: subprocess.Popen | None = None
        self._started = False
        self._state = "cold"
        self._lock = threading.Lock()
        self._op_lock = threading.RLock()
        # Kept only as failure/restart counters for status(); never gives up.
        self._crash_detector = CrashLoopDetector(
            threshold=crash_threshold if isinstance(crash_threshold, int) else 3,
            window_seconds=crash_window if isinstance(crash_window, (int, float)) else 30.0,
        )
        self._cooldown_seconds = self._checked_cooldown(cooldown_seconds)
        self._policy = self._build_policy(recovery, crash_threshold, crash_window)
        self._ladder_lock = threading.RLock()
        self._last_change_at: float | None = None
        self._ladder = self._load_ladder()
        self._pending_failure: Failure | None = None
        self._spawned_at = time.monotonic()
        self._clean_warned: set[tuple[str, str]] = set()
        self._monitor_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._capability_report: CapabilityReport | None = None
        self._verification_report: VerificationReport | None = None
        self._prior_verification_report: VerificationReport | None = None

    @staticmethod
    def _default_worker_cmd(worker_path: Path | None) -> list[str]:
        """worker_cmd derived from worker_path when none is given (spec 5.2.18).

        A ``.py`` file or a directory holding ``__main__.py`` runs under this
        interpreter; an executable file runs as itself. One WARNING names the
        command chosen. With nothing to derive from, the empty command stays
        (there is no sensible program to run).
        """
        if worker_path is None:
            return []
        if (worker_path.suffix == ".py" and worker_path.is_file()) or (
                worker_path.is_dir() and (worker_path / "__main__.py").is_file()):
            cmd = [sys.executable, str(worker_path)]
        elif worker_path.is_file() and os.access(worker_path, os.X_OK):
            cmd = [str(worker_path)]
        else:
            return []
        logger.warning("Supervisor worker_cmd is not set; using %s (from worker_path)", cmd)
        return cmd

    @staticmethod
    def _transport_for(transport: Transport, lifecycle: Any) -> Transport:
        """A pipe transport cannot reach a worker under a bootstrap (F9): a
        BootstrapLifecycle swaps it for a socket transport in its run dir,
        with one WARNING, instead of failing (spec 5.2.18)."""
        from .bootstrap_lifecycle import BootstrapLifecycle
        if isinstance(lifecycle, BootstrapLifecycle):
            return lifecycle.transport_for(transport)
        return transport

    @property
    def state(self) -> str:
        """Return current supervisor state.

        States:
            cold          — no worker started
            running       — worker is up and healthy
            updated       — new version deployed, awaiting health confirmation
            rolling_back  — reverting to safe version
            degraded      — worker missing, attempting recovery (after a failed
                            rollback the recovery ladder continues on its own)
            quarantined   — recovery ladder exhausted: no worker runs except a
                            scheduled reprobe trial (spec 5.2.17); replaces
                            the old ``unrecoverable``, which is never set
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
        When the persisted recovery ladder is quarantined, no worker is
        spawned and no health wait happens: the state is ``quarantined`` and
        the monitor reprobes on schedule (spec 5.2.17).
        """
        with self._op_lock:
            self.transport.on_supervisor_start()
            self._recover_interrupted_update()
            if self.worker_path and self.worker_path.exists():
                safe = self.snapshots.get_safe_path()
                if safe is None:
                    snap = self.snapshots.snapshot(self.worker_path, label="auto-start")
                    self.snapshots.promote(snap)

            if self._resume_quarantine():
                return

            config = self.transport.configure()
            proc = self.lifecycle.spawn(self.worker_cmd, config)
            with self._lock:
                self._proc = proc
                self._started = True
                self._state = "running"
            self._spawned_at = time.monotonic()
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

    def _resume_quarantine(self) -> bool:
        """On start, stay quarantined if the persisted ladder says so.

        A restarted Supervisor resumes on the same rung (spec 5.2.17): when
        that rung is quarantine, no worker is spawned (the lifecycle's
        ``reset`` stops any leftover incarnation) and the monitor reprobes on
        schedule. Returns True when start() must not spawn.
        """
        with self._ladder_lock:
            quarantined = self._ladder.quarantined
        if not quarantined:
            return False
        logger.warning("Recovery ladder is quarantined (%s); not spawning a worker, "
                       "reprobing every %ss", self._recovery_path(),
                       self._policy.reprobe_interval)
        self.lifecycle.reset()
        with self._lock:
            self._proc = None
            self._started = True
            self._state = "quarantined"
        self._stop_event.clear()
        self._monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self._monitor_thread.start()
        return True

    def update(self, source_path: str | Path) -> dict[str, Any]:
        """Transactional update: validate, snapshot, swap, health-check, commit/rollback.

        Returns ``{"success", "action", "state", "health"}`` where ``action`` is
        one of ``commit``, ``rollback``, ``rollback-failed-recovered`` or
        ``rollback-failed`` and ``state`` is the actual state after the call.

        Without a ``worker_path`` it is derived from ``worker_cmd`` (the first
        argument after the interpreter naming an existing file or directory)
        with one WARNING (spec 5.2.18); ``ValueError`` only when nothing can
        be derived.
        """
        with self._op_lock:
            if self.worker_path is None:
                self._adopt_derived_worker_path()
            self._write_intent(source_path)
            try:
                return self._update_locked(source_path)
            finally:
                self._clear_intent()

    def _derive_worker_path(self) -> Path | None:
        """First argument of worker_cmd after the interpreter that names an
        existing file or directory, as an absolute path; None if there is none."""
        for arg in list(self.worker_cmd)[1:]:
            if isinstance(arg, (str, os.PathLike)) and str(arg) and Path(arg).exists():
                return Path(arg).absolute()
        return None

    def _adopt_derived_worker_path(self) -> None:
        """Set worker_path from worker_cmd (spec 5.2.18) or raise ValueError.

        The current code is snapshotted and promoted as the safe version when
        none exists yet, as start() does, so a failed update can roll back.
        """
        derived = self._derive_worker_path()
        if derived is None:
            raise ValueError("update() requires worker_path")
        logger.warning("Supervisor worker_path is not set; using %s (from worker_cmd)",
                       derived)
        self.worker_path = derived
        if self.snapshots.get_safe_path() is None:
            self.snapshots.promote(self.snapshots.snapshot(derived, label="auto-derived"))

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
        self._take_pending_failure()  # a new deliberate change supersedes it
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
        self._spawned_at = time.monotonic()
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
            self._note_change()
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
            self._spawned_at = time.monotonic()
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
        """Enter DEGRADED and attempt a cold restart from worker_cmd.

        When the cold restart fails too, the outcome is handed to the
        recovery ladder (spec 5.2.17: no runtime step waits on a human): a
        failure is queued for the monitor, which continues with rollback,
        older, clean and finally quarantine with reprobe. The returned dict
        keeps its documented ``rollback-failed`` shape.
        """
        self._set_state("degraded")
        if self.worker_cmd:
            config = self.transport.configure()
            try:
                proc = self.lifecycle.spawn(self.worker_cmd, config)
                with self._lock:
                    self._proc = proc
                    self._state = "running"
                self._spawned_at = time.monotonic()
                if hasattr(self.transport, "set_process"):
                    self.transport.set_process(proc)
                logger.info("Cold restart succeeded after rollback failure")
                return {"success": False, "action": "rollback-failed-recovered", "state": self.state, "health": health}
            except Exception:
                logger.exception("Cold restart failed after rollback failure")
        with self._lock:
            self._proc = None
            self._state = "degraded"
            started = self._started
        if started:
            self._queue_ladder_failure()
        return {"success": False, "action": "rollback-failed", "state": self.state, "health": health}

    def _queue_ladder_failure(self) -> None:
        """Queue a post-change failure for the monitor's ladder (rollback-failed path)."""
        now = time.time()
        with self._ladder_lock:
            self._pending_failure = Failure(
                at=now, exit_code=None, signal=None, uptime=0.0, alive=False,
                since_change=0.0)
        logger.warning("Update rollback and cold restart failed; the recovery ladder "
                       "takes over (rollback, older, clean, quarantine with reprobe)")

    def _take_pending_failure(self) -> Failure | None:
        """Pop the failure queued by the rollback-failed path, if any."""
        with self._ladder_lock:
            failure, self._pending_failure = self._pending_failure, None
        return failure

    def stop(self) -> None:
        """Stop the supervisor and worker, leaving no live worker behind."""
        with self._op_lock:
            self._stop_event.set()
            self._take_pending_failure()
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
            "recovery": self._ladder_state(),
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
            if transport is not None or lifecycle is not None:
                adapted = self._transport_for(transport or self.transport,
                                              lifecycle or self.lifecycle)
                if adapted is not (transport or self.transport):
                    transport = adapted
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


    # -- recovery ladder (spec 5.2.17, F16) -------------------------------

    RECOVERY_NAME = "recovery.json"
    EVENTS_NAME = "events.jsonl"
    RESTART_BACKOFF_CAP = 60.0

    @staticmethod
    def _build_policy(
        recovery: dict | None, crash_threshold: Any, crash_window: Any
    ) -> RecoveryPolicy:
        """Build the ladder policy; map the deprecated crash_* kwargs onto it.

        ``crash_threshold`` becomes ``restart_tries`` and ``crash_window``
        becomes ``quick_death`` and ``post_change_window``, unless *recovery*
        sets those keys. Never raises (bad values warn and use defaults).
        """
        cfg: Any = recovery
        if crash_threshold is not None or crash_window is not None:
            warnings.warn(
                "Supervisor crash_threshold/crash_window are deprecated; "
                "use recovery={'restart_tries': ..., 'quick_death': ...}",
                DeprecationWarning,
                stacklevel=3,
            )
            if cfg is None or isinstance(cfg, dict):
                cfg = dict(cfg or {})
                if crash_threshold is not None:
                    cfg.setdefault("restart_tries", crash_threshold)
                if crash_window is not None:
                    cfg.setdefault("quick_death", crash_window)
                    cfg.setdefault("post_change_window", crash_window)
        return RecoveryPolicy.from_config(cfg, source="Supervisor recovery")

    @staticmethod
    def _checked_cooldown(value: Any) -> float:
        """cooldown_seconds as a non-negative float; a bad value warns and uses 10.0 (F17)."""
        if (isinstance(value, (int, float)) and not isinstance(value, bool)
                and value >= 0 and value != float("inf")):
            return float(value)
        logger.warning("Supervisor cooldown_seconds=%r is not a non-negative number; "
                       "using 10.0", value)
        return 10.0

    def _snapshot_dir(self) -> Path | None:
        """The snapshot manager's directory, or None when it exposes none.

        A snapshot manager without ``snapshot_dir`` (a duck-typed stand-in)
        is not an error (F17): the ladder then runs in memory only, without
        recovery.json or events.jsonl, after one WARNING.
        """
        raw = getattr(self.snapshots, "snapshot_dir", None)
        if isinstance(raw, (str, os.PathLike)):
            return Path(raw)
        if not getattr(self, "_no_snapdir_warned", False):
            self._no_snapdir_warned = True
            logger.warning("Snapshot manager %r has no snapshot_dir; recovery state "
                           "and events are kept in memory only", self.snapshots)
        return None

    def _recovery_path(self) -> Path | None:
        """``<snapshot_dir>/recovery.json``: persisted ladder state (None: memory only)."""
        snap_dir = self._snapshot_dir()
        return snap_dir / self.RECOVERY_NAME if snap_dir is not None else None

    def _events_path(self) -> Path | None:
        """``<snapshot_dir>/events.jsonl``: recovery event log (None: not recorded)."""
        snap_dir = self._snapshot_dir()
        return snap_dir / self.EVENTS_NAME if snap_dir is not None else None

    def _load_ladder(self) -> Ladder:
        """Resume the ladder from recovery.json; a missing or bad file starts fresh."""
        state = None
        path = self._recovery_path()
        if path is None:
            return Ladder(self._policy)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raw = None
        except (OSError, ValueError) as exc:
            logger.warning("Recovery state %s unreadable (%s); starting a fresh ladder",
                           path, exc)
            raw = None
        if isinstance(raw, dict):
            state = raw
            last = raw.get("last_change_at")
            if isinstance(last, (int, float)) and not isinstance(last, bool):
                self._last_change_at = float(last)
        elif raw is not None:
            logger.warning("Recovery state %s is not an object; starting a fresh ladder", path)
        return Ladder(self._policy, state)

    def _persist_ladder(self) -> None:
        """Atomically write the ladder state (plus last_change_at); warn on failure."""
        with self._ladder_lock:
            data = dict(self._ladder.state())
            data["last_change_at"] = self._last_change_at
        path = self._recovery_path()
        if path is None:
            return
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            os.replace(tmp, path)
        except OSError as exc:
            logger.warning("Cannot persist recovery state to %s: %s", path, exc)

    def _ladder_state(self) -> dict:
        """Current ladder state, as status()['recovery'] reports it."""
        with self._ladder_lock:
            return self._ladder.state()

    def _service_name(self) -> str:
        """Service name used in recovery events."""
        return self.worker_path.name if self.worker_path else "worker"

    def _emit(self, events: list[dict]) -> None:
        """Record, log and announce recovery events (never raises)."""
        if events:
            emit(events, events_path=self._events_path(), policy=self._policy,
                 service=self._service_name(),
                 cwd=str(self.worker_path.parent) if self.worker_path else None)

    def _note_change(self) -> None:
        """A committed update is a deliberate change: re-arm the ladder."""
        with self._ladder_lock:
            self._last_change_at = time.time()
            events = self._ladder.on_change()
            self._persist_ladder()
        self._emit(events)

    def _since_change(self, now: float) -> float | None:
        """Seconds since the last deliberate change, or None if none is known."""
        if self._last_change_at is None:
            return None
        return max(0.0, now - self._last_change_at)

    def _tick(self) -> float:
        """Monitor poll interval: a quarter of the shortest ladder timing, 0.05 to 1 s."""
        shortest = min(self._policy.stable_after, self._policy.reprobe_interval)
        return min(1.0, max(0.05, shortest / 4.0))

    def _monitor_loop(self) -> None:
        """Watch the worker and run the recovery ladder; never dies on an error."""
        while not self._stop_event.is_set():
            self._stop_event.wait(self._tick())
            if self._stop_event.is_set():
                break
            try:
                self._monitor_tick()
            except Exception:
                logger.exception("Supervisor monitor tick failed; continuing")

    def _monitor_tick(self) -> None:
        """One observation: stable check, superseded rebind, death, or reprobe."""
        with self._lock:
            started = self._started
            proc = self._proc
            state = self._state
        if not started or state in ("updated", "rolling_back"):
            return
        if proc is None:
            pending = self._take_pending_failure()
            if pending is not None:
                self._recover(None, pending)
            else:
                self._maybe_reprobe()
            return
        rc = proc.poll()
        if rc is None:
            self._check_stable()
            return
        if getattr(proc, "superseded", False):
            self._rebind_superseded(proc)
            return
        logger.error("Worker exited unexpectedly with code %s", rc)
        self._crash_detector.record_crash()
        self._recover(proc, self._failure_for(rc))

    def _is_current(self, proc: Any) -> bool:
        """True while *proc* is still the bound worker and no update is in flight."""
        with self._lock:
            return (self._started and self._proc is proc
                    and self._state not in ("updated", "rolling_back"))

    def _with_op(self, proc: Any, fn: Callable[[], Any]) -> Any:
        """Run *fn* under the operation lock if *proc* is still current.

        Gives up (returns None) when stop() is under way or the worker was
        replaced meanwhile, so the monitor never fights update() or stop().
        """
        while not self._op_lock.acquire(timeout=0.1):
            if self._stop_event.is_set():
                return None
        try:
            if self._stop_event.is_set() or not self._is_current(proc):
                return None
            return fn()
        finally:
            self._op_lock.release()

    def _bind(self, proc: Any, state: str | None) -> None:
        """Make *proc* the current worker; set *state* unless None."""
        with self._lock:
            self._proc = proc
            if state is not None and self._started:
                self._state = state
        self._spawned_at = time.monotonic()
        if hasattr(self.transport, "set_process"):
            self.transport.set_process(proc)

    def _rebind_superseded(self, proc: Any) -> None:
        """Attach to the newer incarnation; a superseded one is never a failure (F10)."""
        logger.info("Worker incarnation superseded; rebinding to new incarnation")

        def rebind() -> Failure | None:
            try:
                new_proc = self._spawn_current()
            except Exception as exc:
                logger.exception("Failed to rebind superseded worker")
                return self._spawn_failure(exc)
            self._bind(new_proc, state=None)
            return None

        failure = self._with_op(proc, rebind)
        if failure is not None:
            self._recover(proc, failure)

    def _failure_for(self, rc: int) -> Failure:
        """Describe an unexpected exit with return code *rc* (Popen sign convention)."""
        now = time.time()
        is_int = isinstance(rc, int) and not isinstance(rc, bool)
        return Failure(
            at=now,
            exit_code=rc if is_int and rc >= 0 else None,
            signal=-rc if is_int and rc < 0 else None,
            uptime=max(0.0, time.monotonic() - self._spawned_at),
            alive=False,
            since_change=self._since_change(now),
        )

    def _spawn_failure(self, exc: BaseException) -> Failure:
        """Describe a recovery action that could not start a worker."""
        now = time.time()
        err = exc.errno if isinstance(exc, OSError) else None
        return Failure(at=now, exit_code=None, signal=None, uptime=0.0, alive=False,
                       since_change=self._since_change(now), spawn_errno=err)

    def _recover(self, proc: Any, failure: Failure) -> None:
        """Feed *failure* to the ladder and perform decisions until a worker runs or quarantine.

        A recovery action that cannot start a worker is itself a failure and
        goes back to the ladder, which escalates; quarantine always ends it.
        """
        while not self._stop_event.is_set():
            if not self._is_current(proc):
                return
            decision = self._decide(failure)
            if decision.action == "quarantine":
                self._with_op(proc, self._enter_quarantine)
                return
            if not self._backoff(decision):
                return
            failure = self._with_op(proc, lambda d=decision: self._perform(d))
            if failure is None:
                return

    def _decide(self, failure: Failure) -> Decision:
        """Record *failure* in the ladder, persist it and emit its events."""
        with self._ladder_lock:
            decision = self._ladder.on_failure(failure, self._available)
            self._persist_ladder()
        self._emit(decision.events)
        logger.warning("Recovery: %s failure -> %s (attempt %d)",
                       decision.failure_class.value, decision.action, decision.attempt)
        return decision

    def _backoff(self, decision: Decision) -> bool:
        """Wait before a repeated restart; return False if stop() interrupted it."""
        if decision.action != "restart" or decision.attempt < 2:
            return True
        delay = min(self._cooldown_seconds * 2 ** (decision.attempt - 2),
                    self.RESTART_BACKOFF_CAP)
        return not self._stop_event.wait(max(0.0, delay))

    def _available(self, rung: str) -> bool:
        """Whether the host can perform *rung* now (the ladder skips it otherwise)."""
        if not self.worker_cmd:
            return False
        if rung == "restart":
            return True
        if rung == "rollback":
            return self.worker_path is not None and self.snapshots.get_safe_path() is not None
        if rung == "older":
            if self.worker_path is None:
                return False
            st = self._ladder.state()
            used = st["attempts"] if st["rung"] == "older" and st["engaged"] else 0
            return len(self._older_candidates()) > used
        if rung == "clean":
            return bool(self._clean_targets())
        return False

    def _older_candidates(self) -> list[Path]:
        """Once-promoted snapshots other than the current safe one, newest first, up to max_older."""
        snaps = self.snapshots.promoted_history()[: self._policy.max_older]
        return [s.snapshot_path for s in snaps if s.snapshot_path.exists()]

    def _perform(self, decision: Decision) -> Failure | None:
        """Carry out one rung; return a Failure if no worker could be started."""
        rung = decision.action
        try:
            if rung == "rollback":
                proc = self._restore_and_spawn(self._safe_source())
            elif rung == "older":
                candidates = self._older_candidates()
                if decision.attempt > len(candidates):
                    raise LookupError(f"no older checkpoint #{decision.attempt}")
                proc = self._restore_and_spawn(candidates[decision.attempt - 1])
            elif rung == "clean":
                self._clean_contents()
                safe = self._safe_source()
                proc = self._restore_and_spawn(safe) if safe else self._spawn_current()
            else:
                proc = self._spawn_current()
        except Exception as exc:
            logger.exception("Recovery rung %s could not start a worker", rung)
            return self._spawn_failure(exc)
        self._bind(proc, state="running")
        self._crash_detector.record_restart()
        logger.info("Recovery rung %s (attempt %d) started worker PID %s",
                    rung, decision.attempt, getattr(proc, "pid", None))
        return None

    def _safe_source(self) -> Path | None:
        """Resolved safe snapshot when a worker_path exists to restore it over."""
        safe = self.snapshots.get_safe_path()
        if safe is None or self.worker_path is None:
            return None
        return safe.resolve()

    def _spawn_current(self) -> Any:
        """Spawn the code currently at worker_path."""
        config = self.transport.configure()
        return self.lifecycle.spawn(self.worker_cmd, config)

    def _restore_and_spawn(self, source: Path | None) -> Any:
        """Restore *source* over worker_path and spawn it (lifecycle's rollback path)."""
        if source is None or self.worker_path is None:
            raise LookupError("no checkpoint to restore")
        config = self.transport.configure()
        return self.lifecycle.rollback_and_restart(
            source, self.worker_path, self.worker_cmd, config
        )

    def _clean_targets(self) -> list[Path]:
        """Usable clean_paths directories (relative ones are under worker_path's directory).

        An entry is skipped, with one WARNING per entry and reason, when it
        is a symlink, is the filesystem root, contains the snapshot dir or
        the worker path, or lies inside the snapshot dir (cleaning it would
        delete checkpoints); a missing entry or a file has nothing to clean.
        """
        base = self.worker_path.parent if self.worker_path else Path.cwd()
        snap_dir = self._snapshot_dir()
        snap_dir = snap_dir.resolve() if snap_dir is not None else None
        protected = [snap_dir] if snap_dir is not None else []
        if self.worker_path is not None:
            protected.append(self.worker_path.resolve())
        targets: list[Path] = []
        for raw in self._policy.clean_paths:
            path = Path(raw).expanduser()
            if not path.is_absolute():
                path = base / path
            if path.is_symlink():
                self._warn_clean(raw, "is a symlink")
                continue
            if not path.is_dir():
                continue
            real = path.resolve()
            if real == Path(real.anchor):
                self._warn_clean(raw, "is the filesystem root")
                continue
            if any(p == real or real in p.parents for p in protected):
                self._warn_clean(raw, "contains the worker or snapshot directory")
                continue
            if snap_dir is not None and snap_dir in real.parents:
                self._warn_clean(raw, "is inside the snapshot directory")
                continue
            targets.append(real)
        return targets

    def _warn_clean(self, raw: str, reason: str) -> None:
        """Warn once per clean_paths entry and reason that it is skipped."""
        if (raw, reason) not in self._clean_warned:
            self._clean_warned.add((raw, reason))
            logger.warning("Recovery clean_paths entry %r %s; skipping it", raw, reason)

    def _clean_contents(self) -> None:
        """Delete the contents of each clean target, never the target itself.

        Symlinks inside are removed as links (never followed), so nothing
        outside a target is touched.
        """
        for target in self._clean_targets():
            for entry in os.scandir(target):
                path = Path(entry.path)
                try:
                    if entry.is_dir(follow_symlinks=False):
                        shutil.rmtree(path)
                    else:
                        path.unlink()
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    logger.warning("Recovery clean could not remove %s: %s", path, exc)
            logger.warning("Recovery clean emptied %s", target)

    def _enter_quarantine(self) -> None:
        """Stop spending effort: no worker runs; the monitor reprobes on schedule."""
        with self._lock:
            proc = self._proc
            self._proc = None
            self._state = "quarantined"
        if proc is not None and proc.poll() is None:
            self.lifecycle.kill(proc, graceful_timeout=5.0)
        logger.warning("Recovery ladder exhausted; quarantined, reprobing every %ss",
                       self._policy.reprobe_interval)

    def _check_stable(self) -> None:
        """Reset the ladder once the current incarnation has run for stable_after."""
        uptime = time.monotonic() - self._spawned_at
        if uptime < self._policy.stable_after:
            return
        with self._ladder_lock:
            events = self._ladder.on_stable(uptime)
            if events:
                self._persist_ladder()
        if events:
            self._emit(events)
            with self._lock:
                if self._started and self._state == "quarantined":
                    self._state = "running"

    def _command_resolves(self) -> bool:
        """True when worker_cmd[0] resolves (path exists, or found on PATH)."""
        if not self.worker_cmd:
            return False
        exe = self.worker_cmd[0]
        if os.sep in exe or (os.altsep and os.altsep in exe):
            return Path(exe).exists()
        return shutil.which(exe) is not None

    def _maybe_reprobe(self) -> None:
        """While quarantined, make one trial with the safe snapshot when due."""
        with self._lock:
            if self._state != "quarantined":
                return
        now = time.time()
        with self._ladder_lock:
            if not self._ladder.quarantined:
                return
            due = self._ladder.reprobe_due(now)
            if due:
                self._persist_ladder()
            fc = self._ladder.state()["failure_class"]
        if not due:
            return
        base = {"at": now, "rung": "quarantine", "attempt": None, "failure_class": fc}
        if fc == FailureClass.NOT_FOUND.value and not self._command_resolves():
            self._emit([{**base, "event": "reprobe_skipped",
                         "detail": {"reason": "executable not found",
                                    "command": self.worker_cmd[:1]}}])
            return
        safe = self._safe_source()
        self._emit([{**base, "event": "reprobe",
                     "detail": {"snapshot": str(safe) if safe else None}}])

        def trial() -> Failure | None:
            try:
                proc = self._restore_and_spawn(safe) if safe else self._spawn_current()
            except Exception as exc:
                logger.exception("Reprobe trial could not start a worker")
                return self._spawn_failure(exc)
            self._bind(proc, state=None)
            return None

        failure = self._with_op(None, trial)
        if failure is not None:
            self._recover(None, failure)
