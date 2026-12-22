"""Signal handling utilities for workers."""

from __future__ import annotations

import logging
import os
import signal
import sys
import threading
from typing import Any, Callable

logger = logging.getLogger(__name__)


def install_graceful_shutdown(
    handler: Callable[[], None], timeout: float | None = None
) -> None:
    """Install SIGTERM/SIGINT handlers that call *handler* before exiting.

    With ``timeout`` set (float seconds), a daemon ``threading.Timer`` is
    started when the signal arrives; if *handler* has not finished within
    ``timeout`` seconds the process is terminated with ``os._exit(1)``.
    With ``timeout`` None the behaviour is unchanged: the handler runs to
    completion and the process exits with code 0.
    """
    if timeout is not None and timeout <= 0:
        raise ValueError(f"timeout must be positive, got {timeout!r}")

    def _force_exit() -> None:
        logger.error("Graceful shutdown exceeded %ss; forcing exit", timeout)
        os._exit(1)

    def _on_signal(signum: int, frame: Any) -> None:
        logger.info("Caught signal %s", signum)
        timer: threading.Timer | None = None
        if timeout is not None:
            timer = threading.Timer(timeout, _force_exit)
            timer.daemon = True
            timer.start()
        try:
            handler()
        except Exception:
            logger.exception("Graceful shutdown handler failed")
        finally:
            if timer is not None:
                timer.cancel()
        sys.exit(0)

    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)
