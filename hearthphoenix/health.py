"""Health-check utilities and crash-loop detection.

Extracted from ``bridge_supervisor.ps1`` which tracks crashes in a
sliding time-window and falls back to a safe version when a threshold
is crossed.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable

logger = logging.getLogger(__name__)


class HealthStatus(Enum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"
    CRASH_LOOP = "crash_loop"


@dataclass
class HealthResult:
    """Outcome of a single health-check invocation."""

    status: HealthStatus
    message: str = ""
    timestamp: float = field(default_factory=time.time)


class CrashLoopDetector:
    """Sliding-window crash counter.

    Mirrors the PowerShell logic in ``bridge_supervisor.ps1``:

    - Track crash timestamps in a deque.
    - If ``threshold`` crashes occur within ``window_seconds``,
      declare a crash loop.
    - Reset the window when the condition is met so the caller
      can take action (e.g. rollback + cooldown).
    """

    def __init__(self, threshold: int = 3, window_seconds: float = 30.0) -> None:
        self.threshold = threshold
        self.window_seconds = window_seconds
        self._crashes: deque[float] = deque()
        self._lock = threading.Lock()

    def record_crash(self) -> bool:
        """Record a crash and return *True* if a crash loop is detected."""
        now = time.time()
        with self._lock:
            while self._crashes and (now - self._crashes[0]) > self.window_seconds:
                self._crashes.popleft()
            self._crashes.append(now)
            in_loop = len(self._crashes) >= self.threshold
            if in_loop:
                self._crashes.clear()
            return in_loop

    def reset(self) -> None:
        """Clear all recorded crashes (e.g. after successful recovery)."""
        with self._lock:
            self._crashes.clear()

    @property
    def crash_count(self) -> int:
        """Current number of crashes inside the window."""
        now = time.time()
        with self._lock:
            while self._crashes and (now - self._crashes[0]) > self.window_seconds:
                self._crashes.popleft()
            return len(self._crashes)


class HealthMonitor:
    """Background health monitoring with configurable interval and timeout.

    Pattern extracted from the supervisor loop in
    ``bridge_supervisor.ps1``: start the service, poll periodically,
    and react quickly when the process (or health endpoint) dies.
    """

    def __init__(
        self,
        check_fn: Callable[[], HealthResult],
        interval: float = 5.0,
        timeout: float = 10.0,
        on_unhealthy: Callable[[HealthResult], None] | None = None,
    ) -> None:
        self.check_fn = check_fn
        self.interval = interval
        self.timeout = timeout
        self.on_unhealthy = on_unhealthy
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._latest: HealthResult = HealthResult(status=HealthStatus.HEALTHY)
        self._history: deque[HealthResult] = deque(maxlen=100)
        self._lock = threading.Lock()

    def start(self) -> None:
        """Begin the background monitoring thread."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        logger.info("Health monitor started (interval=%.1fs, timeout=%.1fs)",
                    self.interval, self.timeout)

    def stop(self) -> None:
        """Signal the monitor thread to exit and wait for it."""
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=self.interval + 2)
            self._thread = None
        logger.info("Health monitor stopped")

    def get_status(self) -> HealthStatus:
        """Return the most recent known status."""
        with self._lock:
            return self._latest.status

    def is_healthy(self) -> bool:
        return self.get_status() == HealthStatus.HEALTHY

    def history(self) -> list[HealthResult]:
        with self._lock:
            return list(self._history)

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            result = self._run_check()
            with self._lock:
                self._latest = result
                self._history.append(result)

            if result.status != HealthStatus.HEALTHY and self.on_unhealthy:
                try:
                    self.on_unhealthy(result)
                except Exception:
                    logger.exception("on_unhealthy callback failed")

            self._stop_event.wait(self.interval)

    def _run_check(self) -> HealthResult:
        """Execute the user-supplied check with a hard timeout."""
        result_container: list[HealthResult] = []
        exception_container: list[BaseException] = []

        def _target() -> None:
            try:
                result_container.append(self.check_fn())
            except BaseException as exc:
                exception_container.append(exc)

        t = threading.Thread(target=_target)
        t.start()
        t.join(timeout=self.timeout)

        if t.is_alive():
            logger.error("Health check timed out after %.1fs", self.timeout)
            return HealthResult(
                status=HealthStatus.UNHEALTHY,
                message=f"Health check timed out after {self.timeout}s",
            )

        if exception_container:
            exc = exception_container[0]
            logger.error("Health check raised: %s", exc)
            return HealthResult(
                status=HealthStatus.UNHEALTHY,
                message=f"Health check exception: {exc}",
            )

        if result_container:
            return result_container[0]

        return HealthResult(
            status=HealthStatus.UNHEALTHY,
            message="Health check returned no result",
        )
