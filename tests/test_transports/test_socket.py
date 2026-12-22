"""Tests for SocketTransport."""

from __future__ import annotations

import json
import os
import socket
import tempfile
import threading
import uuid

import pytest

from hearthphoenix.health import HealthStatus
from hearthphoenix.transports import SocketTransport

pytestmark = pytest.mark.skipif(
    not hasattr(socket, "AF_UNIX"), reason="Unix domain sockets not supported"
)


def mock_worker(s: socket.socket, socket_path: str):
    """Serve health requests on an already-listening Unix socket."""
    s.settimeout(30.0)
    try:
        while True:
            try:
                conn, _ = s.accept()
            except socket.timeout:
                break
            with conn:
                data = conn.recv(4096)
                if not data:
                    continue
                req = json.loads(data.decode("utf-8").strip())
                if req.get("action") == "health":
                    resp = json.dumps({"status": "healthy"})
                    conn.sendall(resp.encode("utf-8"))
                elif req.get("action") == "shutdown":
                    break
    finally:
        s.close()
        if os.path.exists(socket_path):
            try:
                os.unlink(socket_path)
            except FileNotFoundError:
                pass


@pytest.fixture
def socket_transport():
    path = os.path.join(
        tempfile.gettempdir(), f"test_hearthphoenix_{uuid.uuid4().hex}.sock"
    )
    t = SocketTransport(socket_path=path)
    # Bind and listen before the client exists, so connect() can never race
    # the server thread's startup.
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path)
    srv.listen(8)
    thread = threading.Thread(target=mock_worker, args=(srv, path), daemon=True)
    thread.start()
    yield t
    t.on_supervisor_stop()


def test_configure(socket_transport: SocketTransport):
    cfg = socket_transport.configure()
    assert cfg["HEARTH_PHOENIX_TRANSPORT"] == "socket"


def test_health_check(socket_transport: SocketTransport):
    result = socket_transport.health_check(timeout=2.0)
    assert result.status == HealthStatus.HEALTHY


def test_is_connected(socket_transport: SocketTransport):
    socket_transport.health_check(timeout=2.0)
    assert socket_transport.is_connected() is True


def test_windows_tcp_fallback_attributes():
    """On platforms without AF_UNIX, SocketTransport falls back to TCP."""
    import socket as stdlib_socket

    t = SocketTransport(port=12345)
    if hasattr(stdlib_socket, "AF_UNIX"):
        assert t._use_unix is True
        assert t.socket_path != ""
    else:
        assert t._use_unix is False
        assert t.socket_path == ""
        assert t.port == 12345
