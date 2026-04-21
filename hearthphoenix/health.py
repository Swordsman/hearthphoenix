"""Background health monitor with failure/recovery thresholds."""

import logging
import threading
import time
from typing import Callable, Optional

logger = logging.getLogger(__name__)


class HealthMonitor:
    """Periodically run a health check and emit callbacks on state changes.

    Args:
        check_fn: Callable returning ``True`` (healthy) or ``False`` (unhealthy).
        interval: Seconds between checks.
        failure_threshold: Consecutive failures before calling ``on_unhealthy``.
        recovery_threshold: Consecutive successes before calling ``on_healthy``.
        on_unhealthy: Optional callback when service becomes unhealthy.
        on_healthy: Optional callback when service recovers.
    """

    def __init__(
        self,
        check_fn: Callable[[], bool],
        interval: float = 5.0,
        failure_threshold: int = 3,
        recovery_threshold: int = 2,
        on_unhealthy: Optional[Callable[[], None]] = None,
        on_healthy: Optional[Callable[[], None]] = None,
    ):
        self.check_fn = check_fn
        self.interval = interval
        self.failure_threshold = failure_threshold
        self.recovery_threshold = recovery_threshold
        self.on_unhealthy = on_unhealthy
        self.on_healthy = on_healthy

        self._healthy = True
        self._consecutive_failures = 0
        self._consecutive_successes = 0
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._lock = threading.Lock()

    @property
    def healthy(self) -> bool:
        with self._lock:
            return self._healthy

    def start(self) -> None:
        """Start the background monitor thread."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        logger.info("HealthMonitor started (interval=%.1fs)", self.interval)

    def stop(self) -> None:
        """Signal the monitor thread to exit and wait for it."""
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=self.interval + 1.0)
            self._thread = None
        logger.info("HealthMonitor stopped")

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                result = self.check_fn()
            except Exception as exc:
                logger.exception("Health check raised an exception: %s", exc)
                result = False

            with self._lock:
                if result:
                    self._consecutive_failures = 0
                    self._consecutive_successes += 1
                    if not self._healthy and self._consecutive_successes >= self.recovery_threshold:
                        self._healthy = True
                        logger.info("HealthMonitor: service recovered")
                        if self.on_healthy:
                            try:
                                self.on_healthy()
                            except Exception:
                                logger.exception("on_healthy callback failed")
                else:
                    self._consecutive_successes = 0
                    self._consecutive_failures += 1
                    if self._healthy and self._consecutive_failures >= self.failure_threshold:
                        self._healthy = False
                        logger.warning(
                            "HealthMonitor: service unhealthy (%d consecutive failures)",
                            self._consecutive_failures,
                        )
                        if self.on_unhealthy:
                            try:
                                self.on_unhealthy()
                            except Exception:
                                logger.exception("on_unhealthy callback failed")

            self._stop_event.wait(self.interval)
