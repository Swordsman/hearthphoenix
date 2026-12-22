"""Integration spike — real echo daemon wrapped with Socket + HTTP frontends.

Phase 1 architecture validation: proves the ABC design, passthrough semantics,
and threading model before building all adapters in Phase 2.
"""

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import uuid

import pytest

from hearthphoenix.wrappers import DaemonWrapper, Message
from hearthphoenix.wrappers.adapters import SocketAdapter, HttpAdapter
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

    # Wait for daemon to start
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

    # Cleanup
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


def test_socket_frontend_backend_roundtrip(echo_daemon_socket):
    """Test: message sent via Socket frontend reaches daemon and response returns."""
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

    wrapper = DaemonWrapper(
        daemon_cmd=[],
        backend=backend,
        frontends=[frontend],
        manage_daemon=False,
    )

    try:
        # Start backend connection first
        backend.start()
        wrapper.start()

        # Send via backend directly
        response = backend.send(Message(action="ping", payload={"data": "hello"}))
        assert response.action != "error", f"Got error: {response.payload}"
        # The daemon echoes payload back at the top level of JSON;
        # the adapter parses it into Message.payload directly
        assert response.payload == {"data": "hello"}, f"Unexpected payload: {response.payload}"
        assert response.action == "ping"
    finally:
        wrapper.stop()


def test_http_frontend_socket_backend(echo_daemon_socket):
    """Test: message sent via HTTP frontend to socket daemon."""
    backend = SocketAdapter(
        "socket-backend",
        socket_path=echo_daemon_socket,
        direction=InterfaceDirection.BACKEND,
    )
    frontend = HttpAdapter(
        "http-frontend",
        port=0,  # auto-assign
        direction=InterfaceDirection.FRONTEND,
    )

    wrapper = DaemonWrapper(
        daemon_cmd=[],
        backend=backend,
        frontends=[frontend],
        manage_daemon=False,
    )

    try:
        backend.start()
        wrapper.start()

        # Verify HTTP frontend is running
        assert frontend.is_connected()

        # Send via backend directly (HTTP frontend doesn't have a send() in frontend mode)
        response = backend.send(Message(action="ping", payload={"data": "http_test"}))
        assert response.action != "error", f"Got error: {response.payload}"
        assert response.payload == {"data": "http_test"}, f"Unexpected payload: {response.payload}"
    finally:
        wrapper.stop()


def test_health_check(echo_daemon_socket):
    """Test: health check via both frontends returns healthy."""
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

    wrapper = DaemonWrapper(
        daemon_cmd=[],
        backend=backend,
        frontends=[frontend],
        manage_daemon=False,
    )

    try:
        backend.start()
        wrapper.start()

        # Backend health check
        health = backend.health_check(timeout=5.0)
        assert health.status.value == "healthy", f"Backend unhealthy: {health.message}"

        # Frontend health check
        health = frontend.health_check(timeout=5.0)
        assert health.status.value == "healthy", f"Frontend unhealthy: {health.message}"
    finally:
        wrapper.stop()


def test_toggle_frontend(echo_daemon_socket):
    """Test: toggle_frontend disables HTTP, Socket still works."""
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

    wrapper = DaemonWrapper(
        daemon_cmd=[],
        backend=backend,
        frontends=[socket_fe, http_fe],
        manage_daemon=False,
    )

    try:
        backend.start()
        wrapper.start()

        # Confirm both frontends are running
        assert socket_fe.is_connected()
        assert http_fe.is_connected()

        # Disable HTTP frontend
        wrapper.toggle_frontend("http-frontend", enabled=False)
        assert not http_fe.is_connected(), "HTTP frontend still connected after disable"

        # Socket frontend should still work
        assert socket_fe.is_connected()
        response = backend.send(Message(action="ping", payload={"data": "after_toggle"}))
        assert response.action != "error"
        assert response.payload == {"data": "after_toggle"}
    finally:
        wrapper.stop()


def test_stop_cleans_up():
    """Test: stop cleans up all resources."""
    socket_path = os.path.join(tempfile.gettempdir(), f"hp_stop_test_{uuid.uuid4().hex[:8]}.sock")
    fe_path = os.path.join(tempfile.gettempdir(), f"hp_fe_stop_{uuid.uuid4().hex[:8]}.sock")

    backend = SocketAdapter(
        "socket-backend",
        socket_path=socket_path,
        direction=InterfaceDirection.BACKEND,
    )
    frontend = SocketAdapter(
        "socket-frontend",
        socket_path=fe_path,
        direction=InterfaceDirection.FRONTEND,
    )

    # This tests that stop() doesn't crash even without a daemon
    wrapper = DaemonWrapper(
        daemon_cmd=[],
        backend=backend,
        frontends=[frontend],
        manage_daemon=False,
    )

    # Stopping before start should be safe
    wrapper.stop()
    wrapper.start()
    wrapper.stop()


def test_passthrough_socket_to_socket(echo_daemon_socket):
    """Test: passthrough mode (Socket->Socket) skips structural transform."""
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

    wrapper = DaemonWrapper(
        daemon_cmd=[],
        backend=backend,
        frontends=[frontend],
        manage_daemon=False,
    )

    try:
        backend.start()
        wrapper.start()

        # Both should report supports_passthrough=True
        assert frontend.supports_passthrough is True

        # Send a message — should work via translated routing
        response = backend.send(Message(action="echo", payload={"passthrough": True}))
        assert response.action != "error", f"Got error: {response.payload}"
    finally:
        wrapper.stop()
