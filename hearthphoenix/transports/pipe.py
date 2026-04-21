"""Stdin/stdout JSON lines transport."""

from __future__ import annotations

import logging

from ..health import HealthResult, HealthStatus
from .base import Transport

logger = logging.getLogger(__name__)


class PipeTransport(Transport):
    """Communicate via stdin/stdout JSON lines."""

    def __init__(self) -> None:
        self._connected = False

    def configure(self) -> dict[str, str]:
        return {
            "HEARTPHOENIX_TRANSPORT": "pipe",
        }

    def on_supervisor_start(self) -> None:
        self._connected = True

    def health_check(self, timeout: float) -> HealthResult:
        # In a real implementation we'd write to the child's stdin and read stdout.
        # For this transport, health checking is delegated to the child exit status.
        if not self._connected:
            return HealthResult(
                status=HealthStatus.UNHEALTHY, message="Pipe not connected"
            )
        return HealthResult(status=HealthStatus.HEALTHY, message="Pipe connected")

    def shutdown(self, graceful: bool = True) -> None:
        self._connected = False

    def is_connected(self) -> bool:
        return self._connected

    def on_supervisor_stop(self) -> None:
        self._connected = False
