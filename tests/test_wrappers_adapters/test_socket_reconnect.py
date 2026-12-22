"""Backend socket clients must survive daemons that close after each reply."""

import json
import os
import socket
import tempfile
import threading
import time
import uuid

from hearthphoenix.health import HealthStatus
from hearthphoenix.transports.socket import SocketTransport
from hearthphoenix.wrappers.adapters.socket_adapter import SocketAdapter
from hearthphoenix.wrappers.protocol import InterfaceDirection, Message


class OneShotServer:
    """Unix socket server answering one request per connection, then closing."""

    def __init__(self, delay: float = 0.0) -> None:
        self.path = os.path.join(tempfile.gettempdir(), f"hp_rc_{uuid.uuid4().hex[:8]}.sock")
        self.delay = delay
        self.count = 0
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(self.path)
        self.sock.listen(5)
        self.sock.settimeout(0.2)
        self.running = True
        self.t = threading.Thread(target=self._loop, daemon=True)
        self.t.start()

    def _loop(self) -> None:
        while self.running:
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                data = conn.recv(65536)
                if not data:
                    continue
                self.count += 1
                msg = json.loads(data.decode())
                if self.delay:
                    time.sleep(self.delay)
                if msg.get("action") == "health":
                    out = {"status": "healthy"}
                else:
                    out = {"action": "echo", "payload": msg.get("payload", {})}
                try:
                    conn.sendall(json.dumps(out).encode() + b"\n")
                except OSError:
                    pass

    def close(self) -> None:
        self.running = False
        self.sock.close()
        self.t.join(2)
        if os.path.exists(self.path):
            os.unlink(self.path)


def test_backend_reconnects_after_peer_close():
    srv = OneShotServer()
    a = SocketAdapter("b", socket_path=srv.path, direction=InterfaceDirection.BACKEND)
    try:
        for i in range(3):
            r = a.send(Message(action="echo", payload={"i": i}), timeout=2)
            assert r.action == "echo" and r.payload == {"i": i}
            if i == 1:
                assert a.health_check(2).status == HealthStatus.HEALTHY
        assert srv.count == 4
    finally:
        a.stop()
        srv.close()


def test_backend_timeout_not_retried():
    srv = OneShotServer(delay=0.6)
    a = SocketAdapter("b", socket_path=srv.path, direction=InterfaceDirection.BACKEND)
    try:
        r = a.send(Message(action="echo", payload={}), timeout=0.2)
        assert r.metadata["error_code"] == "TIMEOUT"
        time.sleep(0.8)
        assert srv.count == 1
    finally:
        a.stop()
        srv.close()


def test_transport_health_reconnects():
    srv = OneShotServer()
    t = SocketTransport(socket_path=srv.path)
    try:
        for _ in range(3):
            assert t.health_check(2).status == HealthStatus.HEALTHY
        assert srv.count == 3
    finally:
        t._drop_socket()
        srv.close()
