"""HearthPhoenixService — base class for self-healing services.

This module distills the supervisor / update / rollback patterns found
in the Claude Bridge source code into a reusable, framework-agnostic
Python base class.
"""

from __future__ import annotations

import logging
import threading
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from .snapshot import SnapshotManager
from .health import HealthMonitor, HealthResult, HealthStatus, CrashLoopDetector
from .updater import SelfUpdater

logger = logging.getLogger(__name__)


class HearthPhoenixService(ABC):
    """Abstract base class for services that can self-heal.

    The lifecycle follows the pattern observed in
    ``bridge_supervisor.ps1`` + ``claude_bridge_server.py``:

    1. **Snapshot** the current known-good state.
    2. **Start** the service and a background health monitor.
    3. **Update** atomically with rollback on failure.
    4. **Shutdown** gracefully on demand.

    Subclasses must implement :meth:`health_check` and should
    override :meth:`run` (or manage their own event loop).
    """

    def __init__(
        self,
        *,
        name: str = "hearthphoenix-service",
        code_path: str | Path | None = None,
        snapshot_dir: str | Path = "./snapshots",
        health_interval: float = 5.0,
        health_timeout: float = 10.0,
        crash_threshold: int = 3,
        crash_window: float = 30.0,
    ) -> None:
        self.name = name
        self.code_path = Path(code_path) if code_path else None
        self._snapshot_dir = Path(snapshot_dir)

        self.snapshots = SnapshotManager(self._snapshot_dir)
        self.crash_detector = CrashLoopDetector(
            threshold=crash_threshold, window_seconds=crash_window
        )
        self.health = HealthMonitor(
            check_fn=self._health_check_wrapper,
            interval=health_interval,
            timeout=health_timeout,
            on_unhealthy=self._on_unhealthy,
        )
        self.updater = SelfUpdater(
            snapshot_manager=self.snapshots,
            health_monitor=self.health,
        )

        self._started = False
        self._shutdown_event = threading.Event()
        self._monitor_thread: threading.Thread | None = None
        self._version: str = "0.0.0"
        self._state: dict[str, Any] = {}

    @abstractmethod
    def health_check(self) -> HealthResult:
        """Return the current health of the service.

        Subclasses should perform whatever probe is appropriate:
        ping an internal endpoint, check a queue depth, verify a
        file lock, etc.
        """
        ...

    def on_rollback(self) -> None:
        """Callback invoked when a rollback occurs.

        Override to emit metrics, notify an operator, or perform
        cleanup (e.g. clear in-memory caches that may be stale).
        """
        logger.warning("[%s] Rollback occurred — service reverted to safe version", self.name)

    def on_stop(self) -> None:
        """Callback invoked during graceful shutdown.

        Override to close sockets, flush buffers, persist ephemeral
        state, etc.
        """
        logger.info("[%s] on_stop() called", self.name)

    def start(self) -> None:
        """Start the service and the background health monitor.

        If :attr:`code_path` is set, an initial snapshot is taken
        automatically so there is always a rollback target.
        """
        if self._started:
            logger.warning("[%s] Already started", self.name)
            return

        logger.info("[%s] Starting HearthPhoenix service", self.name)

        if self.code_path and self.code_path.exists():
            safe = self.snapshots.get_safe_version()
            if safe is None:
                self.snapshot(label="auto-start")

        self._started = True
        self._shutdown_event.clear()
        self.health.start()

        self._monitor_thread = threading.Thread(target=self._supervisor_loop, daemon=True)
        self._monitor_thread.start()

        logger.info("[%s] Service started (version=%s)", self.name, self._version)

    def stop(self) -> None:
        """Graceful shutdown with state preservation.

        1. Signal shutdown.
        2. Invoke :meth:`on_stop` so subclasses can persist state.
        3. Stop the health monitor.
        4. Wait for the supervisor thread to exit.
        """
        if not self._started:
            return

        logger.info("[%s] Stopping service...", self.name)
        self._shutdown_event.set()

        try:
            self.on_stop()
        except Exception:
            logger.exception("[%s] on_stop() raised", self.name)

        self.health.stop()

        if self._monitor_thread is not None:
            self._monitor_thread.join(timeout=5.0)
            self._monitor_thread = None

        self._started = False
        logger.info("[%s] Service stopped", self.name)

    def snapshot(self, label: str | None = None) -> str:
        """Save the current code/state as a known-good snapshot.

        Returns:
            The name of the created snapshot.
        """
        if self.code_path is None:
            raise RuntimeError("No code_path configured; cannot snapshot")
        info = self.snapshots.create_snapshot(self.code_path, label=label)
        return info.snapshot_path.name

    def update(self, new_code_path: str | Path) -> dict:
        """Hot-reload the service with *new_code_path*.

        If :attr:`code_path` is not set, this raises ``RuntimeError``.

        The flow is:

        1. Snapshot current code.
        2. Swap in the new code.
        3. Wait for health monitor to report healthy.
        4. If health check fails, automatically rollback and call
           :meth:`on_rollback`.

        Returns:
            An update-result dict (see :meth:`SelfUpdater.update`).
        """
        if self.code_path is None:
            raise RuntimeError("code_path must be set to use update()")
        if not self._started:
            raise RuntimeError("Service must be started before update()")

        result = self.updater.update(
            new_code_path=new_code_path,
            current_code_path=self.code_path,
            wait_for_healthy_secs=self.health.interval * 3,
            on_rollback=self.on_rollback,
        )

        if result["success"]:
            self._version = self._detect_version(new_code_path)
            self.crash_detector.reset()
        else:
            if self.crash_detector.record_crash():
                logger.critical(
                    "[%s] Crash loop detected after rollback — entering cooldown", self.name
                )
                time.sleep(30)

        return result

    def get_version(self) -> str:
        """Return the current version string."""
        return self._version

    def get_status(self) -> dict:
        """Return a full status snapshot for observability."""
        return {
            "name": self.name,
            "version": self._version,
            "started": self._started,
            "health": self.health.get_status().value,
            "crash_count": self.crash_detector.crash_count,
            "snapshots": len(self.snapshots.list_snapshots()),
            "safe_version_exists": self.snapshots.get_safe_version() is not None,
        }

    def _health_check_wrapper(self) -> HealthResult:
        """Thin wrapper that catches exceptions from user ``health_check``."""
        try:
            return self.health_check()
        except Exception as exc:
            logger.exception("[%s] health_check() raised", self.name)
            return HealthResult(
                status=HealthStatus.UNHEALTHY,
                message=f"Exception in health_check: {exc}",
            )

    def _on_unhealthy(self, result: HealthResult) -> None:
        """Called by the health monitor when a check returns unhealthy."""
        logger.error("[%s] Health monitor reports unhealthy: %s", self.name, result.message)

    def _supervisor_loop(self) -> None:
        """Lightweight supervisor thread."""
        while not self._shutdown_event.is_set():
            self._shutdown_event.wait(1.0)

    @staticmethod
    def _detect_version(path: str | Path) -> str:
        """Naïve version detection: look for ``__version__`` in Python files."""
        p = Path(path)
        candidates = list(p.rglob("*.py")) if p.is_dir() else [p]
        for f in candidates:
            try:
                text = f.read_text(encoding="utf-8")
                for line in text.splitlines():
                    if "__version__" in line and "=" in line:
                        parts = line.split("=")
                        if len(parts) == 2:
                            return parts[1].strip().strip('"\'')
            except Exception:
                continue
        return "unknown"
