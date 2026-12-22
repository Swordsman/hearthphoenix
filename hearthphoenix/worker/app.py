"""WorkerApp: decorator-driven worker that serves health and exits on signals."""

from __future__ import annotations

import json
import logging
import os
import signal
import sys
import threading
from typing import Any, Callable, NoReturn

from ..health import HealthResult, HealthStatus
from .endpoints import WorkerEndpoint, endpoint_from_env

logger = logging.getLogger(__name__)

HealthValue = Any  # HealthResult | bool | dict | None


def normalize_health(value: HealthValue) -> HealthResult:
    """Map a health function's return value to a :class:`HealthResult` (spec 6.2).

    ``HealthResult`` is returned as is; ``True``/``None`` are HEALTHY;
    ``False`` is UNHEALTHY; a dict with ``status`` is HEALTHY iff the value is
    ``"ok"`` or ``"healthy"`` (else UNHEALTHY with the dict as JSON in the
    message); a dict without ``status`` is HEALTHY. Anything else is
    UNHEALTHY naming the unsupported value.
    """
    if isinstance(value, HealthResult):
        return value
    if value is True or value is None:
        return HealthResult(HealthStatus.HEALTHY, "ok")
    if value is False:
        return HealthResult(HealthStatus.UNHEALTHY, "health check returned False")
    if isinstance(value, dict):
        if "status" not in value:
            return HealthResult(HealthStatus.HEALTHY, json.dumps(value, default=str))
        ok = value["status"] in ("ok", "healthy")
        return HealthResult(HealthStatus.HEALTHY if ok else HealthStatus.UNHEALTHY,
                            json.dumps(value, default=str))
    return HealthResult(HealthStatus.UNHEALTHY,
                        f"unsupported health value {value!r}")


class WorkerApp:
    """Base class for HearthPhoenix worker applications."""

    def __init__(self) -> None:
        self._health_fn: Callable[[], HealthValue] | None = None
        self._run_fn: Callable[[], None] | None = None
        self._shutdown_fn: Callable[[], None] | None = None
        self._message_fn: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None
        self._stopping = threading.Event()
        self._shutdown_lock = threading.Lock()
        self._shutdown_ran = False
        self._endpoint: WorkerEndpoint | None = None

    def health_check(self, fn: Callable[[], HealthValue]) -> Callable[[], HealthValue]:
        """Decorator to register a health check function."""
        self._health_fn = fn
        return fn

    def run(self, fn: Callable[[], None]) -> Callable[[], None]:
        """Decorator to register the main entry point (runs in the main thread)."""
        self._run_fn = fn
        return fn

    def shutdown(self, fn: Callable[[], None]) -> Callable[[], None]:
        """Decorator to register a shutdown handler (called at most once)."""
        self._shutdown_fn = fn
        return fn

    def on_message(
        self, fn: Callable[[str, dict[str, Any]], dict[str, Any]]
    ) -> Callable[[str, dict[str, Any]], dict[str, Any]]:
        """Decorator to register a handler for ``(action, payload)`` messages."""
        self._message_fn = fn
        return fn

    @property
    def stopping(self) -> threading.Event:
        """Event set once shutdown begins."""
        return self._stopping

    def health(self) -> HealthResult:
        """Current normalized health; UNHEALTHY "stopping" once shutdown begins."""
        if self._stopping.is_set():
            return HealthResult(HealthStatus.UNHEALTHY, "stopping")
        if self._health_fn is None:
            return HealthResult(HealthStatus.HEALTHY, "ok")
        try:
            result = normalize_health(self._health_fn())
        except Exception as exc:
            return HealthResult(HealthStatus.UNHEALTHY, str(exc))
        if self._stopping.is_set():
            return HealthResult(HealthStatus.UNHEALTHY, "stopping")
        return result

    def request_shutdown(self) -> None:
        """Ask this worker to stop; takes the SIGTERM path."""
        self._stopping.set()
        os.kill(os.getpid(), signal.SIGTERM)

    def _run_shutdown_once(self) -> None:
        with self._shutdown_lock:
            if self._shutdown_ran:
                return
            self._shutdown_ran = True
        if self._shutdown_fn is not None:
            try:
                self._shutdown_fn()
            except Exception:
                logger.exception("Shutdown handler failed")

    def _stop_endpoint(self) -> None:
        endpoint = self._endpoint
        if endpoint is not None:
            try:
                endpoint.stop()
            except Exception:
                logger.exception("Endpoint stop failed")

    def _on_signal(self, signum: int, frame: Any) -> None:
        logger.info("Received signal %s, shutting down", signum)
        self._stopping.set()
        self._run_shutdown_once()
        self._stop_endpoint()
        raise SystemExit(0)

    def start(self) -> NoReturn:
        """Install signal handlers, serve the endpoint, run, and exit."""
        signal.signal(signal.SIGTERM, self._on_signal)
        signal.signal(signal.SIGINT, self._on_signal)
        self._endpoint = endpoint_from_env()
        try:
            self._endpoint.start(self.health, self.request_shutdown, self._message_fn)
            if self._run_fn is None:
                raise RuntimeError("No @run decorated function registered")
            logger.info("Worker starting with endpoint %s", type(self._endpoint).__name__)
            try:
                self._run_fn()
            except Exception:
                logger.exception("Run function failed")
                self._stopping.set()
                self._stop_endpoint()
                self._run_shutdown_once()
                sys.exit(1)
            self._stopping.set()
            self._stop_endpoint()
            self._run_shutdown_once()
            logger.info("Worker exiting")
            sys.exit(0)
        finally:
            self._stop_endpoint()
