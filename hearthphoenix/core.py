"""Abstract base class for self-healing services."""

import logging
import threading
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, Optional

from .health import HealthMonitor
from .snapshot import SnapshotManager
from .updater import UpdateResult, Updater

logger = logging.getLogger(__name__)


class HearthPhoenixService(ABC):
    """Abstract base class that implements the five self-healing patterns.

    Subclasses must implement :meth:`health_check` and :meth:`_run`.
    They may also override :meth:`_apply_update`, :meth:`_capture_state`,
    :meth:`_restore_state`, and :meth:`_on_stop` to customize behaviour.

    Args:
        name: Logical name of the service.
        version: Semver-style version string.
        snapshot_dir: Directory where snapshots are stored.
        health_interval: Seconds between health checks.
        health_failure_threshold: Consecutive failures before rollback/restart.
    """

    def __init__(
        self,
        name: str,
        version: str = "0.1.0",
        snapshot_dir: str = ".hearthphoenix/snapshots",
        health_interval: float = 5.0,
        health_failure_threshold: int = 3,
    ):
        self.name = name
        self.version = version
        self.snapshot_dir = snapshot_dir
        self.health_interval = health_interval
        self.health_failure_threshold = health_failure_threshold

        self._started_at = time.monotonic()
        self._shutdown_event = threading.Event()
        self._run_thread: Optional[threading.Thread] = None

        self._snapshot_manager = SnapshotManager(snapshot_dir)
        self._health_monitor = HealthMonitor(
            check_fn=self.health_check,
            interval=health_interval,
            failure_threshold=health_failure_threshold,
            on_unhealthy=self._on_unhealthy,
        )
        self._updater = Updater(self._snapshot_manager, self._health_monitor)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Start the service.

        1. Snapshot current code/state.
        2. Start the subclass main loop in a background thread.
        3. Start the health monitor.
        """
        if self._run_thread is not None and self._run_thread.is_alive():
            logger.warning("Service already running")
            return

        logger.info("Starting %s v%s", self.name, self.version)
        self._snapshot_manager.snapshot(
            self._get_source_path(), label="startup"
        )
        self._shutdown_event.clear()
        self._started_at = time.monotonic()

        self._run_thread = threading.Thread(target=self._run_wrapper, daemon=True)
        self._run_thread.start()
        self._health_monitor.start()
        logger.info("%s started", self.name)

    def stop(self, timeout: float = 10.0) -> None:
        """Gracefully shut down the service.

        Args:
            timeout: Seconds to wait for the main loop to exit.
        """
        logger.info("Stopping %s ...", self.name)
        self._shutdown_event.set()
        self._health_monitor.stop()

        try:
            self._on_stop()
        except Exception:
            logger.exception("_on_stop raised an exception")

        if self._run_thread is not None:
            self._run_thread.join(timeout=timeout)
            if self._run_thread.is_alive():
                logger.warning("Main loop did not exit within %.1fs", timeout)
            self._run_thread = None

        logger.info("%s stopped", self.name)

    def snapshot(self, label: Optional[str] = None) -> str:
        """Save current state as a versioned snapshot.

        Returns:
            The snapshot ID.
        """
        source = self._get_source_path()
        meta: Dict[str, Any] = {
            "service": self.name,
            "version": self.version,
            "state": self._capture_state(),
        }
        snap_id = self._snapshot_manager.snapshot(source, label=label, metadata=meta)
        if label == "safe":
            logger.info("Known-good snapshot saved: %s", snap_id)
        return snap_id

    def update(self, new_code_path: str) -> UpdateResult:
        """Attempt a hot reload; roll back automatically on health failure.

        Args:
            new_code_path: Filesystem path to the new code / artifact.

        Returns:
            :class:`~hearthphoenix.updater.UpdateResult` describing the outcome.
        """
        path = Path(new_code_path)
        if not path.exists():
            return UpdateResult(
                success=False,
                rolled_back=False,
                message=f"Path does not exist: {new_code_path}",
            )

        logger.info("Update requested: %s", new_code_path)

        def apply_fn(src: str) -> None:
            self._apply_update(src)
            # Reset health monitor counters so we don't inherit old failures
            self._health_monitor._consecutive_failures = 0
            self._health_monitor._consecutive_successes = 0

        def rollback_fn() -> None:
            self.on_rollback()
            safe = self._snapshot_manager.get_safe_snapshot()
            if safe is None:
                logger.error("No .safe snapshot available for rollback")
                return
            self._snapshot_manager.restore(".safe", self._get_source_path())
            self._restore_state(self._snapshot_manager.list_snapshots()[0].get("extra", {}).get("state", {}))

        return self._updater.attempt_update(
            source_path=str(path),
            apply_fn=apply_fn,
            rollback_fn=rollback_fn,
        )

    def get_version(self) -> Dict[str, Any]:
        """Return version and runtime metadata."""
        return {
            "name": self.name,
            "version": self.version,
            "uptime": time.monotonic() - self._started_at,
            "healthy": self._health_monitor.healthy,
        }

    # ------------------------------------------------------------------
    # Hooks & callbacks
    # ------------------------------------------------------------------

    @abstractmethod
    def health_check(self) -> bool:
        """Return ``True`` if the service is healthy.

        Called periodically by the background health monitor.
        """
        ...

    def on_rollback(self) -> None:
        """Called after a failed update triggers a rollback.

        Override to emit metrics, alerts, etc.
        """
        logger.warning("Rollback occurred for %s", self.name)

    def _on_unhealthy(self) -> None:
        """Internal callback when the health monitor declares the service unhealthy.

        Default behaviour: attempt to restore the ``.safe`` snapshot and restart.
        """
        logger.critical("Service %s declared unhealthy — initiating recovery", self.name)
        safe = self._snapshot_manager.get_safe_snapshot()
        if safe is not None:
            try:
                self._snapshot_manager.restore(".safe", self._get_source_path())
                self._restore_state(
                    self._snapshot_manager.list_snapshots()[0].get("extra", {}).get("state", {})
                )
                logger.info("Recovered from .safe snapshot")
            except Exception:
                logger.exception("Recovery from .safe snapshot failed")
        else:
            logger.error("No .safe snapshot available for recovery")

    @abstractmethod
    def _run(self) -> None:
        """Main service loop. Run until :attr:`_shutdown_event` is set."""
        ...

    def _run_wrapper(self) -> None:
        """Wraps ``_run`` so exceptions are logged but don't silently vanish."""
        try:
            self._run()
        except Exception:
            logger.exception("Unhandled exception in %s main loop", self.name)

    def _on_stop(self) -> None:
        """Called during :meth:`stop` after signalling shutdown but before joining.

        Override to persist state, close connections, flush buffers, etc.
        """

    def _capture_state(self) -> Dict[str, Any]:
        """Return a JSON-serializable dict representing service state.

        Override to snapshot counters, queues, caches, etc.
        """
        return {}

    def _restore_state(self, state: Dict[str, Any]) -> None:
        """Restore service state from a previously captured dict.

        Override to repopulate counters, queues, caches, etc.
        """

    def _apply_update(self, new_code_path: str) -> None:
        """Apply new code at runtime.

        Override with implementation-specific logic (e.g. reload a module,
        copy a file, patch a class).  The default does nothing.
        """
        logger.info("No-op _apply_update for %s", new_code_path)

    def _get_source_path(self) -> str:
        """Return the filesystem path that should be snapshotted.

        Defaults to ``__file__`` of the concrete subclass.
        """
        import inspect
        try:
            return Path(inspect.getfile(self.__class__)).absolute().as_posix()
        except TypeError:
            # Fallback for classes defined in interactive shells
            return Path.cwd().as_posix()
