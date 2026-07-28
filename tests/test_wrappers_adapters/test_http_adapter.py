"""Unit tests for HttpAdapter."""

import json
import urllib.request

import pytest

from hearthphoenix.health import HealthStatus
from hearthphoenix.wrappers.adapters import HttpAdapter
from hearthphoenix.wrappers.protocol import InterfaceDirection, Message


class TestHttpAdapter:
    def test_configure(self):
        adapter = HttpAdapter("test", port=8080, host="127.0.0.1", direction=InterfaceDirection.FRONTEND)
        cfg = adapter.configure()
        assert cfg["HEARTH_PHOENIX_TRANSPORT"] == "http_adapter"
        assert cfg["HEARTH_PHOENIX_HTTP_PORT"] == "8080"
        assert cfg["HEARTH_PHOENIX_HTTP_HOST"] == "127.0.0.1"

    def test_direction(self):
        a = HttpAdapter("a", direction=InterfaceDirection.BACKEND)
        assert a.direction == InterfaceDirection.BACKEND

    def test_supports_passthrough(self):
        a = HttpAdapter("a")
        assert a.supports_passthrough is True

    def test_frontend_start_stop(self):
        adapter = HttpAdapter("fe", port=0, direction=InterfaceDirection.FRONTEND)
        adapter.start()
        assert adapter.is_connected()
        adapter.stop()
        assert not adapter.is_connected()

    def test_backend_send_no_url(self):
        adapter = HttpAdapter("be", direction=InterfaceDirection.BACKEND)
        resp = adapter.send(Message(action="ping"), timeout=1.0)
        assert resp.action == "error"
        assert resp.payload["reason"] == "no_backend_url_configured"

    def test_backend_send_and_health(self):
        from http.server import HTTPServer, BaseHTTPRequestHandler
        import threading

        class EchoHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/health":
                    self._json(200, {"status": "healthy"})
                else:
                    self._json(404, {"error": "not_found"})

            def do_POST(self):
                if self.path == "/invoke":
                    length = int(self.headers.get("Content-Length", 0))
                    body = self.rfile.read(length) if length > 0 else b"{}"
                    data = json.loads(body.decode("utf-8"))
                    self._json(200, {"action": data.get("action", ""), "payload": data.get("payload", {})})
                else:
                    self._json(404, {"error": "not_found"})

            def _json(self, status, data):
                body = json.dumps(data).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, fmt, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), EchoHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        try:
            adapter = HttpAdapter(
                "be",
                backend_url=f"http://127.0.0.1:{port}",
                direction=InterfaceDirection.BACKEND,
            )
            resp = adapter.send(Message(action="ping", payload={"data": "hello"}), timeout=2.0)
            assert resp.action == "ping"
            assert resp.payload == {"data": "hello"}

            health = adapter.health_check(timeout=2.0)
            assert health.status == HealthStatus.HEALTHY
        finally:
            server.shutdown()
            thread.join(timeout=2.0)

    def test_frontend_request_handler(self):
        adapter = HttpAdapter("fe", port=0, direction=InterfaceDirection.FRONTEND)
        adapter.set_request_handler(lambda msg: Message(action="ok", payload={"echo": msg.action}))
        adapter.start()
        port = adapter.port
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/invoke",
                data=json.dumps({"action": "test"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                assert data["action"] == "ok"
                assert data["payload"] == {"echo": "test"}
        finally:
            adapter.stop()
