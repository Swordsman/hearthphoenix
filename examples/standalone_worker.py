#!/usr/bin/env python3
"""Pattern 1: Standalone Worker (no supervisor).

The simplest HearthPhoenix worker. WorkerApp serves health over the
transport chosen by ``HEARTH_PHOENIX_TRANSPORT`` (default ``rest`` on
``HEARTH_PHOENIX_REST_PORT``) and exits 0 on SIGTERM or SIGINT.

Run:
    HEARTH_PHOENIX_REST_PORT=18001 python examples/standalone_worker.py
    # Press Ctrl+C to stop; the shutdown handler runs once.
"""

from __future__ import annotations

import logging
import time

from hearthphoenix.worker import WorkerApp

logger = logging.getLogger("standalone_worker")

app = WorkerApp()
start_time = time.time()


@app.health_check
def health():
    """Report healthy; returning a dict with a status key is supported."""
    return {"status": "ok", "service": "standalone_worker"}


@app.run
def main():
    """Business logic; runs until the app is asked to stop."""
    logger.info("Worker started.")
    while not app.stopping.wait(1.0):
        logger.debug("Doing work... uptime=%.1fs", time.time() - start_time)


@app.shutdown
def cleanup():
    """Called once on SIGTERM or SIGINT."""
    logger.info("Shutting down gracefully...")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    app.start()
