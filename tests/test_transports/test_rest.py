"""Tests for RestTransport."""

from __future__ import annotations

import http.server
import socket
import threading
from typing import Any

import pytest

from hearthphoenix.health import HealthStatus
from hearthphoenix.transports import RestTransport


def get_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class DummyHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        pass


@pytest.fixture
def rest_transport():
    port = get_free_port()
    server = http.server.HTTPServer(("127.0.0.1", port), DummyHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    transport = RestTransport(port=port)
    transport.on_supervisor_start()
    yield transport
    server.shutdown()


def test_configure(rest_transport: RestTransport):
    cfg = rest_transport.configure()
    assert cfg["HEARTH_PHOENIX_TRANSPORT"] == "rest"


def test_health_check(rest_transport: RestTransport):
    result = rest_transport.health_check(timeout=2.0)
    assert result.status == HealthStatus.HEALTHY


def test_is_connected(rest_transport: RestTransport):
    rest_transport.health_check(timeout=2.0)
    assert rest_transport.is_connected() is True


def test_shutdown_disconnects(rest_transport: RestTransport):
    rest_transport.shutdown()
    assert rest_transport.is_connected() is False
