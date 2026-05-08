"""Minimal DaemonWrapper for Phase 1 integration spike."""

from __future__ import annotations

import logging
from typing import Any

from ..health import HealthResult, HealthStatus
from .translation_engine import TranslationEngine

logger = logging.getLogger(__name__)


class DaemonWrapper:
    """Minimal wrapper for Phase 1 spike — validates architecture.

    Full implementation (with InterfaceRegistry, policies, etc.) in Phase 2.
    """

    def __init__(
        self,
        daemon_cmd: list[str],
        backend: Any,
        frontends: list[Any],
        lifecycle: Any | None = None,
        health_check: Any | None = None,
        file_monitor: Any | None = None,
    ) -> None:
        self.daemon_cmd = daemon_cmd
        self.backend = backend
        self.frontends: dict[str, Any] = {f.name: f for f in frontends}
        self._enabled: dict[str, bool] = {f.name: True for f in frontends}
        self.lifecycle = lifecycle
        self._custom_health_check = health_check
        self.file_monitor = file_monitor
        self._proc: Any = None
        self._started = False
        self._state = "cold"

        # Build translation engine
        self.translation_engine = TranslationEngine(
            backend=backend,
            frontends=self.frontends,
        )

    def start(self) -> None:
        """Start the wrapped daemon and all enabled adapters."""
        logger.info("DaemonWrapper starting: %s", " ".join(self.daemon_cmd))

        # Start backend (connect to daemon)
        self.backend.start()

        # Spawn daemon
        if self.lifecycle:
            config = self.backend.configure()
            self._proc = self.lifecycle.spawn(self.daemon_cmd, config)

        # Start enabled frontends with routing handler
        for name, adapter in self.frontends.items():
            if self._enabled.get(name, True):
                if hasattr(adapter, "set_request_handler"):
                    adapter.set_request_handler(
                        lambda msg, src=adapter: self.translation_engine.route(src, msg)
                    )
                adapter.start()

        self._started = True
        self._state = "running"
        logger.info("DaemonWrapper started")

    def stop(self) -> None:
        """Stop all adapters and kill the daemon."""
        logger.info("DaemonWrapper stopping")

        # Stop frontends
        for adapter in self.frontends.values():
            try:
                adapter.stop()
            except Exception:
                logger.exception("Error stopping adapter %s", adapter.name)

        # Stop backend
        try:
            self.backend.stop()
        except Exception:
            pass

        # Kill daemon
        if self.lifecycle and self._proc is not None:
            try:
                self.lifecycle.kill(self._proc)
            except Exception:
                logger.exception("Error killing daemon")

        self._started = False
        self._state = "cold"
        logger.info("DaemonWrapper stopped")

    def status(self) -> dict[str, Any]:
        """Return wrapper status."""
        return {
            "state": self._state,
            "started": self._started,
            "backend_connected": self.backend.is_connected(),
            "frontends": {
                name: {
                    "enabled": self._enabled.get(name, True),
                    "connected": adapter.is_connected(),
                }
                for name, adapter in self.frontends.items()
            },
        }

    def toggle_frontend(self, name: str, enabled: bool) -> None:
        """Enable or disable a frontend at runtime."""
        if name not in self.frontends:
            raise KeyError(f"Unknown frontend: {name}")
        adapter = self.frontends[name]
        if enabled and not self._enabled.get(name, False):
            if hasattr(adapter, "set_request_handler"):
                adapter.set_request_handler(
                    lambda msg, src=adapter: self.translation_engine.route(src, msg)
                )
            adapter.start()
            self._enabled[name] = True
        elif not enabled and self._enabled.get(name, False):
            adapter.stop()
            self._enabled[name] = False
