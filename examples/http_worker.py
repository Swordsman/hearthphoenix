#!/usr/bin/env python3
"""HTTP worker: WorkerApp's REST endpoint serves GET /health.

Run:
    HEARTH_PHOENIX_TRANSPORT=rest HEARTH_PHOENIX_REST_PORT=18002 \\
        python examples/http_worker.py
    curl http://127.0.0.1:18002/health

The endpoint is created by WorkerApp from the environment; this script
does not run its own HTTP server.
"""

from __future__ import annotations

import logging

from hearthphoenix.worker import WorkerApp

logger = logging.getLogger("http_worker")

app = WorkerApp()


@app.health_check
def health():
    return {"status": "ok", "service": "http_worker"}


@app.run
def main():
    logger.info("HTTP worker running.")
    app.stopping.wait()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    app.start()
