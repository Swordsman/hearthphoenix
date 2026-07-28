"""Unit tests for SocketAdapter."""

import json
import os
import socket
import tempfile
import threading
import time
import uuid

import pytest

from hearthphoenix.health import HealthStatus
from hearthphoenix.wrappers.adapters import SocketAdapter
from hearthphoenix.wrappers.protocol import InterfaceDirection, Message


class TestSocketAdapter:
    def test_configure_unix(self):
        path = os.path.join(tempfile.gettempdir(), f"test_{uuid.uuid4().hex[:8]}.sock")
        adapter = SocketAdapter("test", socket_path=path, direction=InterfaceDirection.BACKEND)
        cfg = adapter.configure()
        assert cfg["HEARTH_PHOENIX_TRANSPORT"] == "socket_adapter"
        assert cfg["HEARTH_PHOENIX_SOCKET_PATH"] == path

    def test_configure_tcp(self):
        adapter = SocketAdapter("test", port=12345, host="0.0.0.0", direction=InterfaceDirection.BACKEND)
        if not adapter._use_unix:
            cfg = adapter.configure()
            assert cfg["HEARTH_PHOENIX_SOCKET_PORT"] == "12345"
            assert cfg["HEARTH_PHOENIX_SOCKET_HOST"] == "0.0.0.0"

    def test_direction(self):
        a = SocketAdapter("a", direction=InterfaceDirection.FRONTEND)
        assert a.direction == InterfaceDirection.FRONTEND

    def test_supports_passthrough(self):
        a = SocketAdapter("a")
        assert a.supports_passthrough is True

    def test_frontend_start_stop(self):
        path = os.path.join(tempfile.gettempdir(), f"fe_{uuid.uuid4().hex[:8]}.sock")
        adapter = SocketAdapter("fe", socket_path=path, direction=InterfaceDirection.FRONTEND)
        adapter.start()
        assert adapter.is_connected()
        adapter.stop()
        assert not adapter.is_connected()
        if adapter._use_unix:
            assert not os.path.exists(path)

    def test_backend_send_and_health(self):
        # Start a local echo server
        path = os.path.join(tempfile.gettempdir(), f"srv_{uuid.uuid4().hex[:8]}.sock")
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if os.path.exists(path):
            os.unlink(path)
        srv.bind(path)
        srv.listen(1)
        srv.settimeout(2.0)
        stop_event = threading.Event()

        def server_loop():
            while not stop_event.is_set():
                try:
                    conn, _ = srv.accept()
                except socket.timeout:
                    continue
                except Exception:
                    break
                try:
                    while not stop_event.is_set():
                        data = conn.recv(65536)
                        if not data:
                            break
                        msg = json.loads(data.decode("utf-8"))
                        action = msg.get("action", "")
                        if action == "health":
                            conn.sendall(json.dumps({"status": "healthy"}).encode("utf-8") + b"\n")
                        else:
                            conn.sendall(json.dumps({"action": action, "payload": msg.get("payload", {})}).encode("utf-8") + b"\n")
                except Exception:
                    pass
                finally:
                    try:
                        conn.close()
                    except Exception:
                        pass

        t = threading.Thread(target=server_loop, daemon=True)
        t.start()

        try:
            adapter = SocketAdapter("be", socket_path=path, direction=InterfaceDirection.BACKEND)
            adapter.start()
            resp = adapter.send(Message(action="ping", payload={"data": "hello"}), timeout=2.0)
            assert resp.action == "ping"
            assert resp.payload == {"data": "hello"}

            health = adapter.health_check(timeout=2.0)
            assert health.status == HealthStatus.HEALTHY
        finally:
            adapter.stop()
            stop_event.set()
            srv.close()
            try:
                os.unlink(path)
            except OSError:
                pass

    def test_backend_send_timeout(self):
        path = os.path.join(tempfile.gettempdir(), f"srv_{uuid.uuid4().hex[:8]}.sock")
        # No server listening — should get connection error
        adapter = SocketAdapter("be", socket_path=path, direction=InterfaceDirection.BACKEND)
        resp = adapter.send(Message(action="ping"), timeout=0.5)
        assert resp.action == "error"
