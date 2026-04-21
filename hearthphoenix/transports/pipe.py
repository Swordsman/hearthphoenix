"""Stdin/stdout JSON lines transport."""

from __future__ import annotations

import json
import logging
import os
import select
import subprocess
import time
from typing import Any

from ..health import HealthResult, HealthStatus
from .base import Transport

logger = logging.getLogger(__name__)


class PipeTransport(Transport):
    """Communicate via stdin/stdout JSON lines with a worker subprocess."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen | None = None
        self._connected = False

    def set_process(self, proc: subprocess.Popen) -> None:
        """Bind this transport to a worker subprocess."""
        self._proc = proc
        self._connected = proc.poll() is None

    def configure(self) -> dict[str, str]:
        return {
            "HEARTPHOENIX_TRANSPORT": "pipe",
        }

    def on_supervisor_start(self) -> None:
        self._connected = self._proc is not None and self._proc.poll() is None

    def health_check(self, timeout: float) -> HealthResult:
        if not self.is_connected():
            return HealthResult(
                status=HealthStatus.UNHEALTHY, message="Pipe not connected"
            )
        return self._send_recv({"action": "health"}, timeout)

    def shutdown(self, graceful: bool = True) -> None:
        if self.is_connected():
            try:
                self._send({"action": "shutdown"})
            except Exception:
                pass
        self._connected = False

    def is_connected(self) -> bool:
        if self._proc is None:
            return False
        if self._proc.poll() is not None:
            self._connected = False
            return False
        # Check if stdin/stdout pipes are still open
        if self._proc.stdin is None or self._proc.stdout is None:
            self._connected = False
            return False
        return self._connected

    def on_supervisor_stop(self) -> None:
        self.shutdown()
        self._proc = None

    def _send(self, msg: dict[str, Any]) -> None:
        if self._proc is None or self._proc.stdin is None:
            raise IOError("Pipe is not open for writing")
        line = json.dumps(msg) + "\n"
        self._proc.stdin.write(line.encode("utf-8"))
        self._proc.stdin.flush()

    def _send_recv(self, msg: dict[str, Any], timeout: float) -> HealthResult:
        """Send a message and wait for a JSON-line response on stdout."""
        if self._proc is None or self._proc.stdout is None:
            return HealthResult(
                status=HealthStatus.UNHEALTHY, message="Pipe is not open for reading"
            )

        try:
            self._send(msg)
        except Exception as exc:
            self._connected = False
            return HealthResult(
                status=HealthStatus.UNHEALTHY, message=f"Send error: {exc}"
            )

        # Non-blocking read with timeout using os.read on the fileno
        stdout = self._proc.stdout
        fd = stdout.fileno()
        end_time = time.time() + timeout
        buf = b""
        while time.time() < end_time:
            if hasattr(select, "select"):
                readable, _, _ = select.select([fd], [], [], 0.1)
                if not readable:
                    if self._proc.poll() is not None:
                        # Process died while waiting
                        break
                    continue
            try:
                chunk = os.read(fd, 4096)
            except (OSError, BlockingIOError):
                chunk = b""
            if not chunk:
                if self._proc.poll() is not None:
                    break
                time.sleep(0.05)
                continue
            buf += chunk
            if b"\n" in buf:
                line, _, _ = buf.partition(b"\n")
                try:
                    data = json.loads(line.decode("utf-8"))
                except json.JSONDecodeError as exc:
                    return HealthResult(
                        status=HealthStatus.UNHEALTHY,
                        message=f"Invalid JSON response: {exc}",
                    )
                status = (
                    HealthStatus.HEALTHY
                    if data.get("status") == "healthy"
                    else HealthStatus.UNHEALTHY
                )
                return HealthResult(status=status, message=str(data))

        return HealthResult(
            status=HealthStatus.UNHEALTHY,
            message="Timeout waiting for pipe response",
        )
