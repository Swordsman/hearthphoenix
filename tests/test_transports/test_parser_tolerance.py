"""S11: parent-side transport parser tolerance."""

from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

import pytest

from hearthphoenix.health import HealthStatus
from hearthphoenix.transports.file import FileTransport
from hearthphoenix.transports.pipe import PipeTransport
from hearthphoenix.transports.rest import RestTransport
from hearthphoenix.transports.socket import SocketTransport
from tests.helpers import free_port

TABLE = [
    ("ok", HealthStatus.HEALTHY),
    ("healthy", HealthStatus.HEALTHY),
    ("degraded", HealthStatus.UNHEALTHY),
    ("bogus", HealthStatus.UNHEALTHY),
    (None, HealthStatus.UNHEALTHY),
]


@pytest.mark.parametrize("value,expected", TABLE)
def test_file_status_table(tmp_path, value, expected):
    path = tmp_path / "hb.json"
    path.write_text(json.dumps({"status": value}))
    assert FileTransport(str(path)).health_check(5.0).status is expected


@pytest.mark.parametrize("value,expected", TABLE)
def test_socket_status_table(tmp_path, value, expected):
    sock_path = str(tmp_path / "s.sock")
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(sock_path)
    srv.listen(1)

    def serve():
        conn, _ = srv.accept()
        with conn:
            conn.recv(4096)
            conn.sendall(json.dumps({"status": value}).encode() + b"\n")

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    tr = SocketTransport(socket_path=sock_path)
    try:
        assert tr.health_check(2.0).status is expected
    finally:
        tr._sock and tr._sock.close()
        t.join(2.0)
        srv.close()


def test_socket_ok_fixture(tmp_path):
    """Fixture socket-ok-is-healthy."""
    test_socket_status_table(tmp_path, "ok", HealthStatus.HEALTHY)


@pytest.mark.parametrize("value,expected", TABLE)
def test_pipe_status_table(value, expected):
    tr = PipeTransport()
    proc = mock.Mock()
    proc.poll.return_value = None
    tr._proc = proc
    tr._connected = True
    tr._queue.put(json.dumps({"status": value}).encode() + b"\n")
    assert tr.health_check(1.0).status is expected


def _serve(code, body):
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            data = body.encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, t


@pytest.mark.parametrize(
    "code,body,status,message",
    [
        (503, '{"status":"degraded","message":"m"}', HealthStatus.DEGRADED, "m"),
        (503, '{"status":"bogus","message":"m"}', HealthStatus.UNHEALTHY, "m"),
        (500, "not json", HealthStatus.UNHEALTHY, None),
        (503, '["list"]', HealthStatus.UNHEALTHY, None),
    ],
)
def test_rest_http_error(code, body, status, message):
    srv, t = _serve(code, body)
    try:
        tr = RestTransport(port=srv.server_address[1])
        res = tr.health_check(2.0)
        assert res.status is status
        if message is not None:
            assert res.message == message
        assert tr.is_connected() is True
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(2.0)


def test_rest_connection_refused():
    tr = RestTransport(port=free_port())
    tr.on_supervisor_start()
    res = tr.health_check(1.0)
    assert res.status is HealthStatus.UNHEALTHY
    assert res.message.startswith("Connection error")
    assert tr.is_connected() is False
