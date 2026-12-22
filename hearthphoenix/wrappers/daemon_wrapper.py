"""DaemonWrapper — top-level orchestrator for interface translation layer."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

from ..defaults import number_setting
from ..health import CrashLoopDetector, HealthResult, HealthStatus
from ..lifecycle import WorkerLifecycle
from .interface_registry import InterfaceRegistry
from .translation_engine import TranslationEngine
from .protocol import InterfaceDirection

logger = logging.getLogger(__name__)


class DaemonWrapper:
    """Wraps an external daemon with multi-interface translation.

    Owns the daemon lifecycle (via WorkerLifecycle), the InterfaceRegistry,
    the TranslationEngine, and optionally a FileHealthMonitor.

    States: cold, running, degraded, unrecoverable.

    With ``manage_daemon=True`` (default) the wrapper spawns and kills the
    daemon, creating a ``WorkerLifecycle`` when none is given. With
    ``manage_daemon=False`` it attaches to an external daemon: nothing is
    started or killed and state follows backend health alone.

    A monitor thread runs while started. Every ``health_interval`` seconds
    it evaluates backend health; after ``unhealthy_threshold`` consecutive
    non-HEALTHY results the state becomes ``degraded`` and the first HEALTHY
    result returns it to ``running``. Daemon death handling takes precedence
    and ``unrecoverable`` is never left automatically.

    No ``reconfigure()`` hot-swap in v1 — adapter changes require
    ``stop()`` / ``start()`` cycle.
    """

    def __init__(
        self,
        daemon_cmd: list[str],
        backend: Any,
        frontends: list[Any],
        lifecycle: Any | None = None,
        health_check: Callable[[], HealthResult] | None = None,
        file_monitor: Any | None = None,
        crash_threshold: int = 3,
        crash_window: float = 30.0,
        max_restarts: int = 10,
        cooldown_seconds: float = 10.0,
        manage_daemon: bool = True,
        health_interval: float = 5.0,
        unhealthy_threshold: int = 3,
    ) -> None:
        # spec 5.2.18 (F17): an unusable setting warns once and uses its default.
        health_interval = number_setting("DaemonWrapper health_interval",
                                         health_interval, 5.0, minimum=0.0,
                                         allow_equal=False)
        unhealthy_threshold = number_setting("DaemonWrapper unhealthy_threshold",
                                             unhealthy_threshold, 3, integer=True,
                                             minimum=1)
        self.daemon_cmd = daemon_cmd
        self.manage_daemon = manage_daemon
        if manage_daemon and lifecycle is None:
            lifecycle = WorkerLifecycle()
        self.lifecycle = lifecycle
        self.health_interval = float(health_interval)
        self.unhealthy_threshold = int(unhealthy_threshold)
        self._consecutive_health_failures = 0
        self._custom_health_check = health_check
        self.file_monitor = file_monitor
        self._proc: Any = None
        self._started = False
        self._state = "cold"
        self._lock = threading.Lock()

        # Build InterfaceRegistry, TranslationEngine
        self.registry = InterfaceRegistry(backend=backend)
        for fe in frontends:
            self.registry.register(fe)

        self.translation_engine = TranslationEngine(
            backend=backend,
            frontends=self.registry.frontends,
        )
        self.registry.set_translation_engine(self.translation_engine)

        # Crash loop detection
        self._crash_detector = CrashLoopDetector(
            threshold=crash_threshold,
            window_seconds=crash_window,
            max_restarts=max_restarts,
            restart_window_seconds=300.0,
        )
        self._cooldown_seconds = cooldown_seconds
        self._monitor_thread: Any = None
        self._stop_event = threading.Event()

    @property
    def state(self) -> str:
        """Return current wrapper state."""
        with self._lock:
            return self._state

    def _set_state(self, value: str) -> None:
        with self._lock:
            old = self._state
            self._state = value
            if old != value:
                logger.info("DaemonWrapper state: %s -> %s", old, value)

    # ── Public API ────────────────────────────────────────────────────

    def start(self) -> None:
        """Spawn the daemon, start the backend adapter, start all enabled frontends."""
        logger.info("DaemonWrapper starting: %s", " ".join(self.daemon_cmd))

        # Spawn daemon
        if self.manage_daemon and self.lifecycle:
            config = self.registry.backend.configure()
            self._proc = self.lifecycle.spawn(self.daemon_cmd, config)

        # Start backend and all enabled frontends via registry
        self.registry.start_all()
        if self._proc is not None:
            self._bind_backend(self._proc)

        with self._lock:
            self._consecutive_health_failures = 0
        self._started = True
        self._set_state("running")
        self._stop_event.clear()

        # The monitor runs whenever started: health always, death if managing.
        self._monitor_thread = threading.Thread(
            target=self._monitor_loop, daemon=True
        )
        self._monitor_thread.start()

        logger.info("DaemonWrapper started")

    def stop(self) -> None:
        """Gracefully stop frontends, backend, and kill the daemon."""
        logger.info("DaemonWrapper stopping")
        self._stop_event.set()

        # Join the monitor first so it cannot restart a daemon we are killing.
        if self._monitor_thread is not None:
            self._monitor_thread.join(timeout=10.0)
            self._monitor_thread = None

        # Stop frontends first, then backend
        self.registry.stop_all()

        # Kill daemon
        if self.manage_daemon and self.lifecycle and self._proc is not None:
            try:
                self.lifecycle.kill(self._proc, graceful_timeout=5.0)
            except Exception:
                logger.exception("Error killing daemon")
            self._proc = None

        self._started = False
        with self._lock:
            self._consecutive_health_failures = 0
        self._set_state("cold")
        logger.info("DaemonWrapper stopped")

    def status(self) -> dict[str, Any]:
        """Return wrapper status with health aggregation.

        Health aggregation policy (see design doc §6.4):
        - Backend health is canonical for state machine
        - Frontend health is advisory (reported, does not affect state)
        - FileHealthMonitor contributes to reporting only
        - Custom health_check (if provided) overrides backend health
        """
        proc_status = "not_running"
        if self._proc is not None:
            proc_status = (
                "running"
                if self._proc.poll() is None
                else f"exited({self._proc.returncode})"
            )

        # Backend health (canonical for state machine)
        backend_health = None
        if self._started:
            try:
                if self._custom_health_check:
                    backend_health = self._custom_health_check()
                else:
                    backend_health = self.registry.backend.health_check(timeout=5.0)
            except Exception as exc:
                backend_health = HealthResult(
                    status=HealthStatus.UNHEALTHY, message=str(exc)
                )

        # Frontend health (advisory)
        frontend_statuses: dict[str, Any] = {}
        for name in self.registry.list_frontends():
            adapter = self.registry.frontends.get(name)
            enabled = self.registry.list_frontends().get(name, False)
            frontend_statuses[name] = {
                "enabled": enabled,
                "connected": adapter.is_connected() if adapter else False,
            }
            if enabled and adapter:
                try:
                    fh = adapter.health_check(timeout=2.0)
                    frontend_statuses[name]["health"] = {
                        "status": fh.status.value,
                        "message": fh.message,
                    }
                except Exception as exc:
                    frontend_statuses[name]["health"] = {
                        "status": "unhealthy",
                        "message": str(exc),
                    }

        # File monitor health (advisory)
        file_monitor_health = None
        if self.file_monitor:
            try:
                fmh = self.file_monitor.health_check()
                file_monitor_health = {
                    "status": fmh.status.value,
                    "message": fmh.message,
                }
            except Exception as exc:
                file_monitor_health = {"status": "unhealthy", "message": str(exc)}

        result: dict[str, Any] = {
            "state": self._state,
            "started": self._started,
            "daemon_pid": self._proc.pid if self._proc else None,
            "daemon_status": proc_status,
            "frontends": frontend_statuses,
            "backend_health": {
                "status": backend_health.status.value,
                "message": backend_health.message,
            }
            if backend_health
            else None,
            "file_monitor": file_monitor_health,
            "crash_count": self._crash_detector.crash_count,
            "restart_count": self._crash_detector.restart_count,
            "consecutive_health_failures": self._consecutive_health_failures,
        }
        return result

    def toggle_frontend(self, name: str, enabled: bool) -> None:
        """Enable or disable a frontend interface at runtime."""
        if name not in self.registry.frontends:
            raise KeyError(f"Unknown frontend: {name}")

        if enabled:
            self.registry.enable(name)
        else:
            self.registry.disable(name)

        logger.info("Frontend %s %s", name, "enabled" if enabled else "disabled")

    # ── Internal: backend binding, health and crash loop monitoring ──

    def _bind_backend(self, proc: Any) -> None:
        """Hand a freshly spawned daemon to a backend that talks over its pipes."""
        set_process = getattr(self.registry.backend, "set_process", None)
        if callable(set_process):
            set_process(proc)

    def _evaluate_health(self) -> HealthResult:
        try:
            if self._custom_health_check:
                return self._custom_health_check()
            return self.registry.backend.health_check(timeout=2.0)
        except Exception as exc:
            return HealthResult(status=HealthStatus.UNHEALTHY, message=str(exc))

    def _apply_health(self, result: HealthResult) -> None:
        """Update degraded/running from one health result (never leaves unrecoverable)."""
        with self._lock:
            if self._state == "unrecoverable" or not self._started:
                return
            if result.status == HealthStatus.HEALTHY:
                self._consecutive_health_failures = 0
                target = "running" if self._state == "degraded" else self._state
            else:
                self._consecutive_health_failures += 1
                target = self._state
                if (
                    self._consecutive_health_failures >= self.unhealthy_threshold
                    and self._state == "running"
                ):
                    target = "degraded"
            old = self._state
            self._state = target
        if old != target:
            logger.info("DaemonWrapper state: %s -> %s (%s)", old, target, result.message)

    def _monitor_loop(self) -> None:
        """Watch for unexpected child death, crash loops and backend health."""
        tick = min(1.0, self.health_interval)
        next_health = time.monotonic() + self.health_interval
        while not self._stop_event.is_set():
            self._stop_event.wait(tick)
            if self._stop_event.is_set():
                break
            with self._lock:
                started = self._started
                proc = self._proc
                state = self._state

            if not started or state == "unrecoverable":
                continue

            if self.manage_daemon and proc is not None and proc.poll() is not None:
                self._handle_daemon_death(proc)
                continue

            if time.monotonic() >= next_health:
                next_health = time.monotonic() + self.health_interval
                self._apply_health(self._evaluate_health())

    def _handle_daemon_death(self, proc: Any) -> None:
        logger.error("Daemon exited unexpectedly with code %s", proc.returncode)

        in_loop = self._crash_detector.record_crash()
        if in_loop:
            logger.critical("Crash loop detected — entering cooldown")
            if self._stop_event.wait(self._cooldown_seconds):
                return

        self._crash_detector.record_restart()
        if self._crash_detector.give_up():
            logger.critical(
                "Max restarts (%d) exceeded; entering UNRECOVERABLE state",
                self._crash_detector.max_restarts,
            )
            self._set_state("unrecoverable")
            return

        if not self.lifecycle or self._stop_event.is_set():
            return
        config = self.registry.backend.configure()
        try:
            new_proc = self.lifecycle.spawn(self.daemon_cmd, config)
        except Exception:
            logger.exception("Failed to restart daemon")
            self._set_state("degraded")
            return
        with self._lock:
            self._proc = new_proc
        self._bind_backend(new_proc)
        self._set_state("running")
        logger.info("Daemon restarted after crash")
