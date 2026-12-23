"""Integration tests — real echo daemon wrapped with multiple frontends."""

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import uuid

import pytest

from hearthphoenix.health import HealthStatus
from hearthphoenix.wrappers import DaemonWrapper, FileHealthMonitor, Message
from hearthphoenix.wrappers.adapters import CliAdapter, HttpAdapter, SocketAdapter
from hearthphoenix.wrappers.protocol import InterfaceDirection


@pytest.fixture
def echo_daemon_socket():
    """Spawn a socket-based echo daemon and yield its path."""
    socket_path = os.path.join(tempfile.gettempdir(), f"hp_test_{uuid.uuid4().hex[:8]}.sock")
    env = os.environ.copy()
    env["HEARTH_PHOENIX_SOCKET_PATH"] = socket_path
    env["HEARTH_PHOENIX_DAEMON_MODE"] = "socket"

    daemon_script = os.path.join(os.path.dirname(__file__), "echo_daemon.py")
    proc = subprocess.Popen(
        [sys.executable, daemon_script],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    for _ in range(10):
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(1.0)
            s.connect(socket_path)
            s.close()
            break
        except (socket.error, FileNotFoundError):
            time.sleep(0.3)
    else:
        proc.kill()
        pytest.fail("Echo daemon did not start")

    yield socket_path

    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
    if os.path.exists(socket_path):
        try:
            os.unlink(socket_path)
        except OSError:
            pass


def test_socket_frontend_message_roundtrip(echo_daemon_socket):
    backend = SocketAdapter(
        "socket-backend",
        socket_path=echo_daemon_socket,
        direction=InterfaceDirection.BACKEND,
    )
    frontend = SocketAdapter(
        "socket-frontend",
        socket_path=os.path.join(tempfile.gettempdir(), f"hp_fe_{uuid.uuid4().hex[:8]}.sock"),
        direction=InterfaceDirection.FRONTEND,
    )
    wrapper = DaemonWrapper(daemon_cmd=[], backend=backend, frontends=[frontend], manage_daemon=False)
    try:
        backend.start()
        wrapper.start()
        response = backend.send(Message(action="ping", payload={"data": "hello"}), timeout=5.0)
        assert response.action != "error", f"Got error: {response.payload}"
        assert response.payload == {"data": "hello"}
    finally:
        wrapper.stop()


def test_http_frontend_message_roundtrip(echo_daemon_socket):
    backend = SocketAdapter(
        "socket-backend",
        socket_path=echo_daemon_socket,
        direction=InterfaceDirection.BACKEND,
    )
    frontend = HttpAdapter(
        "http-frontend",
        port=0,
        direction=InterfaceDirection.FRONTEND,
    )
    wrapper = DaemonWrapper(daemon_cmd=[], backend=backend, frontends=[frontend], manage_daemon=False)
    try:
        backend.start()
        wrapper.start()
        response = backend.send(Message(action="ping", payload={"data": "http_hello"}), timeout=5.0)
        assert response.action != "error", f"Got error: {response.payload}"
        assert response.payload == {"data": "http_hello"}
    finally:
        wrapper.stop()


def test_health_check_all_frontends(echo_daemon_socket):
    backend = SocketAdapter(
        "socket-backend",
        socket_path=echo_daemon_socket,
        direction=InterfaceDirection.BACKEND,
    )
    socket_fe = SocketAdapter(
        "socket-frontend",
        socket_path=os.path.join(tempfile.gettempdir(), f"hp_fe_{uuid.uuid4().hex[:8]}.sock"),
        direction=InterfaceDirection.FRONTEND,
    )
    http_fe = HttpAdapter(
        "http-frontend",
        port=0,
        direction=InterfaceDirection.FRONTEND,
    )
    wrapper = DaemonWrapper(daemon_cmd=[], backend=backend, frontends=[socket_fe, http_fe], manage_daemon=False)
    try:
        backend.start()
        wrapper.start()
        assert backend.health_check(timeout=5.0).status == HealthStatus.HEALTHY
        assert socket_fe.health_check(timeout=5.0).status == HealthStatus.HEALTHY
        assert http_fe.health_check(timeout=5.0).status == HealthStatus.HEALTHY
    finally:
        wrapper.stop()


def test_toggle_frontend(echo_daemon_socket):
    backend = SocketAdapter(
        "socket-backend",
        socket_path=echo_daemon_socket,
        direction=InterfaceDirection.BACKEND,
    )
    socket_fe = SocketAdapter(
        "socket-frontend",
        socket_path=os.path.join(tempfile.gettempdir(), f"hp_fe_{uuid.uuid4().hex[:8]}.sock"),
        direction=InterfaceDirection.FRONTEND,
    )
    http_fe = HttpAdapter(
        "http-frontend",
        port=0,
        direction=InterfaceDirection.FRONTEND,
    )
    wrapper = DaemonWrapper(daemon_cmd=[], backend=backend, frontends=[socket_fe, http_fe], manage_daemon=False)
    try:
        backend.start()
        wrapper.start()
        assert socket_fe.is_connected()
        assert http_fe.is_connected()
        wrapper.toggle_frontend("http-frontend", enabled=False)
        assert not http_fe.is_connected()
        assert socket_fe.is_connected()
        response = backend.send(Message(action="ping", payload={"data": "after_toggle"}), timeout=5.0)
        assert response.action != "error"
    finally:
        wrapper.stop()


def test_passthrough_socket_to_socket(echo_daemon_socket):
    backend = SocketAdapter(
        "socket-backend",
        socket_path=echo_daemon_socket,
        direction=InterfaceDirection.BACKEND,
    )
    frontend = SocketAdapter(
        "socket-frontend",
        socket_path=os.path.join(tempfile.gettempdir(), f"hp_fe_{uuid.uuid4().hex[:8]}.sock"),
        direction=InterfaceDirection.FRONTEND,
    )
    wrapper = DaemonWrapper(daemon_cmd=[], backend=backend, frontends=[frontend], manage_daemon=False)
    try:
        backend.start()
        wrapper.start()
        assert frontend.supports_passthrough is True
        response = backend.send(Message(action="echo", payload={"passthrough": True}), timeout=5.0)
        assert response.action != "error", f"Got error: {response.payload}"
    finally:
        wrapper.stop()


def test_file_monitor_reports_health(echo_daemon_socket, tmp_path):
    heartbeat_path = tmp_path / "heartbeat.json"
    heartbeat_path.write_text(json.dumps({"status": "ok"}))
    backend = SocketAdapter(
        "socket-backend",
        socket_path=echo_daemon_socket,
        direction=InterfaceDirection.BACKEND,
    )
    monitor = FileHealthMonitor(str(heartbeat_path), stale_timeout=30.0)
    wrapper = DaemonWrapper(daemon_cmd=[], backend=backend, frontends=[], file_monitor=monitor, manage_daemon=False)
    try:
        backend.start()
        wrapper.start()
        status = wrapper.status()
        assert status["file_monitor"]["status"] == "healthy"
    finally:
        wrapper.stop()


def test_stop_cleans_up(echo_daemon_socket):
    backend = SocketAdapter(
        "socket-backend",
        socket_path=echo_daemon_socket,
        direction=InterfaceDirection.BACKEND,
    )
    socket_fe = SocketAdapter(
        "socket-frontend",
        socket_path=os.path.join(tempfile.gettempdir(), f"hp_fe_stop_{uuid.uuid4().hex[:8]}.sock"),
        direction=InterfaceDirection.FRONTEND,
    )
    http_fe = HttpAdapter(
        "http-frontend",
        port=0,
        direction=InterfaceDirection.FRONTEND,
    )
    wrapper = DaemonWrapper(daemon_cmd=[], backend=backend, frontends=[socket_fe, http_fe], manage_daemon=False)
    backend.start()
    wrapper.start()
    wrapper.stop()
    assert wrapper.state == "cold"
    assert not socket_fe.is_connected()
    assert not http_fe.is_connected()
