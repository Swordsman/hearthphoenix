"""DaemonWrapper — top-level orchestrator for interface translation layer."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

from ..defaults import number_setting
from ..health import CrashLoopDetector, HealthResult, HealthStatus
from ..lifecycle import WorkerLifecycle
from ..recovery import Decision, Failure, Ladder, RecoveryPolicy, emit
from .interface_registry import InterfaceRegistry
from .translation_engine import TranslationEngine
from .protocol import InterfaceDirection

logger = logging.getLogger(__name__)

#: Longest wait between restart attempts, seconds (as the Supervisor).
RESTART_BACKOFF_CAP = 60.0


class DaemonWrapper:
    """Wraps an external daemon with multi-interface translation.

    Owns the daemon lifecycle (via WorkerLifecycle), the InterfaceRegistry,
    the TranslationEngine, and optionally a FileHealthMonitor.

    States: cold, running, degraded, quarantined. (``unrecoverable`` is no
    longer emitted; ``quarantined`` replaces it, spec 5.2.17.)

    With ``manage_daemon=True`` (default) the wrapper spawns and kills the
    daemon, creating a ``WorkerLifecycle`` when none is given. With
    ``manage_daemon=False`` it attaches to an external daemon: nothing is
    started or killed and state follows backend health alone.

    A monitor thread runs while started. Every ``health_interval`` seconds
    it evaluates backend health; after ``unhealthy_threshold`` consecutive
    non-HEALTHY results the state becomes ``degraded`` and the first HEALTHY
    result returns it to ``running``. Daemon death handling takes precedence.

    An unexpected daemon death goes to the recovery ladder
    (:mod:`hearthphoenix.recovery`, spec 5.2.17): restarts with backoff
    (``max_restarts`` tries, ``cooldown_seconds`` base, unless ``recovery``
    sets ``restart_tries``), then ``quarantined``: no daemon runs except a
    trial every ``reprobe_interval`` seconds; a trial that stays up for
    ``stable_after`` seconds returns the state to ``running``. A deliberate
    change (``start()`` after ``stop()``) re-arms the ladder. No step waits
    on a human. ``crash_threshold`` and ``crash_window`` only feed the
    ``crash_count``/``restart_count`` counters in :meth:`status`.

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
        recovery: dict | None = None,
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
        self._cooldown_seconds = number_setting("DaemonWrapper cooldown_seconds",
                                                cooldown_seconds, 10.0, minimum=0.0)
        self._policy = self._build_policy(recovery, max_restarts)
        self._ladder = Ladder(self._policy)
        self._ladder_lock = threading.RLock()
        self._spawned_at = time.monotonic()
        self._monitor_thread: Any = None
        self._stop_event = threading.Event()

    @staticmethod
    def _build_policy(recovery: Any, max_restarts: Any) -> RecoveryPolicy:
        """Ladder policy: *recovery* over ``restart_tries = max_restarts``. Never raises."""
        cfg = recovery
        if cfg is None or isinstance(cfg, dict):
            cfg = dict(cfg or {})
            cfg.setdefault("restart_tries", max_restarts)
        return RecoveryPolicy.from_config(cfg, source="DaemonWrapper recovery")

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

        self._spawned_at = time.monotonic()
        with self._ladder_lock:
            events = self._ladder.on_change()  # a deliberate (re)start re-arms
        self._emit(events)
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
            "recovery": self._ladder_state(),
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
        """Update degraded/running from one health result (never leaves quarantined)."""
        with self._lock:
            if self._state == "quarantined" or not self._started:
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
        """Watch for unexpected child death, run the recovery ladder, check health."""
        tick = min(1.0, self.health_interval)
        next_health = time.monotonic() + self.health_interval
        while not self._stop_event.is_set():
            self._stop_event.wait(tick)
            if self._stop_event.is_set():
                break
            try:
                next_health = self._monitor_tick(next_health)
            except Exception:
                logger.exception("DaemonWrapper monitor tick failed; continuing")

    def _monitor_tick(self, next_health: float) -> float:
        """One observation; returns the next health-check deadline."""
        with self._lock:
            started = self._started
            proc = self._proc
            state = self._state
        if not started:
            return next_health
        if self.manage_daemon and proc is not None and proc.poll() is not None:
            self._handle_daemon_death(proc)
            return next_health
        if proc is not None:
            self._check_stable()
        if state == "quarantined":
            if proc is None:
                self._maybe_reprobe()
            return next_health
        if time.monotonic() >= next_health:
            next_health = time.monotonic() + self.health_interval
            self._apply_health(self._evaluate_health())
        return next_health

    # ── Internal: recovery ladder (spec 5.2.17) ──────────────────────

    def _ladder_state(self) -> dict:
        """Current ladder state, as status()['recovery'] reports it."""
        with self._ladder_lock:
            return self._ladder.state()

    def _emit(self, events: list[dict]) -> None:
        """Log and announce recovery events (no events file: the wrapper owns no dir)."""
        if events:
            name = self.daemon_cmd[0] if self.daemon_cmd else "daemon"
            emit(events, events_path=None, policy=self._policy, service=name, cwd=None)

    def _failure(self, proc: Any) -> Failure:
        """Describe the unexpected exit of *proc* (Popen sign convention)."""
        rc = getattr(proc, "returncode", None)
        is_int = isinstance(rc, int) and not isinstance(rc, bool)
        return Failure(at=time.time(), exit_code=rc if is_int and rc >= 0 else None,
                       signal=-rc if is_int and rc < 0 else None,
                       uptime=max(0.0, time.monotonic() - self._spawned_at),
                       alive=False, since_change=None)

    @staticmethod
    def _spawn_failure(exc: BaseException) -> Failure:
        """Describe a recovery action that could not start the daemon."""
        err = exc.errno if isinstance(exc, OSError) else None
        return Failure(at=time.time(), exit_code=None, signal=None, uptime=0.0,
                       alive=False, since_change=None, spawn_errno=err)

    def _available(self, rung: str) -> bool:
        """Only ``restart`` (and the always-available quarantine) applies here."""
        return (rung == "restart" and self.manage_daemon
                and self.lifecycle is not None and bool(self.daemon_cmd))

    def _handle_daemon_death(self, proc: Any) -> None:
        logger.error("Daemon exited unexpectedly with code %s", proc.returncode)
        self._crash_detector.record_crash()
        self._recover(self._failure(proc))

    def _recover(self, failure: Failure) -> None:
        """Feed *failure* to the ladder and act until a daemon runs or quarantine."""
        while not self._stop_event.is_set():
            with self._ladder_lock:
                decision = self._ladder.on_failure(failure, self._available)
            self._emit(decision.events)
            if decision.action == "quarantine":
                self._enter_quarantine()
                return
            if not self._backoff(decision):
                return
            failure = self._spawn_daemon(state="running")
            if failure is None:
                self._crash_detector.record_restart()
                logger.info("Daemon restarted after crash (attempt %d)", decision.attempt)
                return

    def _backoff(self, decision: Decision) -> bool:
        """Wait before a repeated restart; False if stop() interrupted the wait."""
        if decision.action != "restart" or decision.attempt < 2:
            return True
        delay = min(self._cooldown_seconds * 2 ** (decision.attempt - 2), RESTART_BACKOFF_CAP)
        return not self._stop_event.wait(max(0.0, delay))

    def _spawn_daemon(self, state: str | None) -> Failure | None:
        """Spawn and bind the daemon; set *state* unless None. Returns a Failure if it fails."""
        if self.lifecycle is None or self._stop_event.is_set():
            return None
        config = self.registry.backend.configure()
        try:
            new_proc = self.lifecycle.spawn(self.daemon_cmd, config)
        except Exception as exc:
            logger.exception("Failed to start daemon")
            return self._spawn_failure(exc)
        with self._lock:
            self._proc = new_proc
        self._spawned_at = time.monotonic()
        self._bind_backend(new_proc)
        if state is not None:
            self._set_state(state)
        return None

    def _enter_quarantine(self) -> None:
        """No daemon runs; the monitor reprobes every reprobe_interval."""
        with self._lock:
            proc, self._proc = self._proc, None
        if proc is not None and proc.poll() is None and self.lifecycle is not None:
            try:
                self.lifecycle.kill(proc, graceful_timeout=5.0)
            except Exception:
                logger.exception("Error killing daemon on quarantine")
        self._set_state("quarantined")
        logger.warning("Recovery ladder exhausted; quarantined, reprobing every %ss",
                       self._policy.reprobe_interval)

    def _maybe_reprobe(self) -> None:
        """While quarantined, start one trial daemon when a reprobe is due."""
        now = time.time()
        with self._ladder_lock:
            due = self._ladder.reprobe_due(now)
            fc = self._ladder.state()["failure_class"]
        if not due:
            return
        self._emit([{"event": "reprobe", "at": now, "rung": "quarantine",
                     "attempt": None, "failure_class": fc, "detail": None}])
        failure = self._spawn_daemon(state=None)
        if failure is not None:
            self._recover(failure)

    def _check_stable(self) -> None:
        """Reset the ladder once the daemon has run for stable_after seconds."""
        uptime = time.monotonic() - self._spawned_at
        if uptime < self._policy.stable_after:
            return
        with self._ladder_lock:
            events = self._ladder.on_stable(uptime)
        if events:
            self._emit(events)
            with self._lock:
                if self._started and self._state == "quarantined":
                    self._state = "running"
