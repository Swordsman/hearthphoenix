"""Example self-healing service built on HearthPhoenix.

Run::

    python examples/example_service.py

Then in another terminal::

    curl http://localhost:8765/status
    curl http://localhost:8765/health

Trigger an update::

    curl -X POST http://localhost:8765/update \
         -H "Content-Type: application/json" \
         -d '{"new_code_path": "examples/v2.py"}'
"""

from __future__ import annotations

import json
import logging
import threading
import time
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from hearthphoenix import HearthPhoenixService
from hearthphoenix.health import HealthResult, HealthStatus

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("example")


class ExampleHandler(BaseHTTPRequestHandler):
    service: ExampleService | None = None

    def log_message(self, fmt: str, *args) -> None:
        logger.debug(fmt, *args)

    def _send_json(self, status: int, data: dict) -> None:
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/status":
            self._send_json(200, self.service.get_status())
        elif self.path == "/health":
            result = self.service.health_check()
            self._send_json(
                200 if result.status == HealthStatus.HEALTHY else 503,
                {"status": result.status.value, "message": result.message},
            )
        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:
        if self.path == "/update":
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length)
            payload = json.loads(body)
            result = self.service.update(payload["new_code_path"])
            self._send_json(200 if result["success"] else 500, result)
        elif self.path == "/stop":
            self.service.stop()
            self._send_json(200, {"message": "stopping"})
            threading.Thread(target=self.service._server.shutdown, daemon=True).start()
        else:
            self._send_json(404, {"error": "not found"})


class ExampleService(HearthPhoenixService):
    """A tiny HTTP service that demonstrates self-healing capabilities."""

    def __init__(self) -> None:
        super().__init__(
            name="example-http",
            code_path=__file__,
            snapshot_dir="./example_snapshots",
            health_interval=3.0,
            health_timeout=5.0,
        )
        self._healthy = True
        self._server: HTTPServer | None = None
        self._server_thread: threading.Thread | None = None

    def health_check(self) -> HealthResult:
        if not self._healthy:
            return HealthResult(
                status=HealthStatus.UNHEALTHY,
                message="Service marked unhealthy (simulated failure)",
            )
        if self._server is None:
            return HealthResult(
                status=HealthStatus.UNHEALTHY,
                message="HTTP server not started",
            )
        return HealthResult(status=HealthStatus.HEALTHY, message="ok")

    def on_rollback(self) -> None:
        super().on_rollback()
        logger.info("Rollback callback executed — caches cleared")

    def on_stop(self) -> None:
        super().on_stop()
        if self._server:
            self._server.shutdown()

    def start(self) -> None:
        super().start()
        self._server = HTTPServer(("127.0.0.1", 8765), ExampleHandler)
        ExampleHandler.service = self
        self._server_thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._server_thread.start()
        logger.info("Example HTTP server listening on http://127.0.0.1:8765")

    def simulate_failure(self) -> None:
        self._healthy = False
        logger.warning("Simulated failure enabled — health checks will now fail")

    def simulate_recovery(self) -> None:
        self._healthy = True
        logger.info("Simulated failure cleared — health checks will pass")


if __name__ == "__main__":
    svc = ExampleService()
    svc.start()
    try:
        while svc._started:
            time.sleep(1)
    except KeyboardInterrupt:
        logger.info("Interrupted")
    finally:
        svc.stop()
