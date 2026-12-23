"""End-to-end DaemonWrapper tests with a real, wrapper-managed daemon (D1, D2, D7)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid

import pytest

from hearthphoenix import Supervisor
from hearthphoenix.wrappers import DaemonWrapper
from hearthphoenix.wrappers.adapters import HttpAdapter, PipeAdapter, SocketAdapter
from hearthphoenix.wrappers.protocol import InterfaceDirection
from tests.helpers import free_port

ECHO = os.path.join(os.path.dirname(__file__), "echo_daemon.py")

PIPE_DAEMON = (
    "import json, sys\n"
    "for line in sys.stdin.buffer:\n"
    "    msg = json.loads(line)\n"
    "    if msg.get('action') == 'health':\n"
    "        out = {'action': 'health', 'payload': {'status': 'healthy'}}\n"
    "    else:\n"
    "        out = {'action': msg.get('action'), 'payload': msg.get('payload', {})}\n"
    "    sys.stdout.buffer.write((json.dumps(out) + '\\n').encode())\n"
    "    sys.stdout.buffer.flush()\n"
)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        with open(f"/proc/{pid}/stat") as fh:
            return fh.read().split()[2] != "Z"
    except OSError:
        return False


def _invoke(port: int, action: str, payload: dict, deadline: float = 10.0) -> dict:
    """POST /invoke until the daemon answers without error (it may still be binding)."""
    body = json.dumps({"action": action, "payload": payload}).encode()
    end = time.monotonic() + deadline
    last: dict = {}
    while time.monotonic() < end:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/invoke", data=body,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            last = json.loads(resp.read())
        if last.get("action") != "error":
            return last
        time.sleep(0.1)
    return last


def _sock_path() -> str:
    return os.path.join(tempfile.gettempdir(), f"hp_e2e_{uuid.uuid4().hex[:8]}.sock")


def test_fixture_wrap_daemon_starts_and_roundtrips():
    backend = SocketAdapter("sock-be", socket_path=_sock_path(), direction="backend")
    frontend = HttpAdapter("http-fe", port=0, direction="frontend")
    wrapper, _report = Supervisor.wrap_daemon(
        [sys.executable, ECHO], backend=backend, frontends=[frontend], health_interval=60.0,
    )
    pid = None
    try:
        wrapper.start()
        status = wrapper.status()
        pid = status["daemon_pid"]
        assert status["daemon_status"] == "running"
        reply = _invoke(frontend.port, "ping", {"data": "hello"})
        assert reply == {"action": "ping", "payload": {"data": "hello"}}
    finally:
        wrapper.stop()
    assert pid is not None
    assert not _alive(pid)


def test_http_backend_end_to_end_no_process_left():
    port = free_port()
    backend = HttpAdapter("http-be", backend_url=f"http://127.0.0.1:{port}", direction="backend")
    frontend = HttpAdapter("http-fe", port=0, direction="frontend")
    cmd = ["env", "HEARTH_PHOENIX_DAEMON_MODE=http", f"HEARTH_PHOENIX_HTTP_PORT={port}",
           sys.executable, ECHO]
    wrapper = DaemonWrapper(daemon_cmd=cmd, backend=backend, frontends=[frontend], health_interval=60.0)
    pid = None
    try:
        wrapper.start()
        pid = wrapper.status()["daemon_pid"]
        reply = _invoke(frontend.port, "ping", {"n": 1})
        assert reply["action"] != "error", reply
        assert reply["payload"] == {"n": 1}
    finally:
        wrapper.stop()
    assert not _alive(pid)


def test_pipe_backend_roundtrip_and_rebind_after_restart():
    backend = PipeAdapter("pipe-be")
    assert backend.direction == InterfaceDirection.BACKEND
    frontend = HttpAdapter("http-fe", port=0, direction="frontend")
    wrapper = DaemonWrapper(
        daemon_cmd=[sys.executable, "-c", PIPE_DAEMON], backend=backend, frontends=[frontend],
        health_interval=60.0, cooldown_seconds=0.0,
    )
    pids = []
    try:
        wrapper.start()
        first = wrapper._proc
        pids.append(first.pid)
        assert backend._proc is first
        assert _invoke(frontend.port, "echo", {"x": 1}) == {"action": "echo", "payload": {"x": 1}}

        first.kill()
        end = time.monotonic() + 10.0
        while time.monotonic() < end and (wrapper._proc is first or backend._proc is not wrapper._proc):
            time.sleep(0.05)
        second = wrapper._proc
        assert second is not first
        assert backend._proc is second
        pids.append(second.pid)
        assert _invoke(frontend.port, "echo", {"x": 2}) == {"action": "echo", "payload": {"x": 2}}
        assert wrapper.state == "running"
    finally:
        wrapper.stop()
    assert all(not _alive(p) for p in pids)


def test_manage_false_attaches_to_external_daemon_and_leaves_it():
    path = _sock_path()
    env = dict(os.environ, HEARTH_PHOENIX_SOCKET_PATH=path)
    ext = subprocess.Popen([sys.executable, ECHO], env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        end = time.monotonic() + 10.0
        while not os.path.exists(path) and time.monotonic() < end:
            time.sleep(0.05)
        backend = SocketAdapter("sock-be", socket_path=path, direction="backend")
        frontend = HttpAdapter("http-fe", port=0, direction="frontend")
        wrapper = DaemonWrapper(daemon_cmd=["false"], backend=backend, frontends=[frontend],
                                manage_daemon=False, health_interval=60.0)
        try:
            wrapper.start()
            # Request before status(): status() health-checks over the backend socket.
            assert _invoke(frontend.port, "ping", {"a": 1})["payload"] == {"a": 1}
            assert wrapper.status()["daemon_pid"] is None
        finally:
            wrapper.stop()
        assert ext.poll() is None
    finally:
        ext.kill()
        ext.wait(timeout=5)
        if os.path.exists(path):
            os.unlink(path)


def test_backend_health_degrades_with_dead_external_backend():
    backend = SocketAdapter("sock-be", socket_path=_sock_path(), direction="backend")
    wrapper = DaemonWrapper(daemon_cmd=[], backend=backend, frontends=[], manage_daemon=False,
                            health_interval=0.05, unhealthy_threshold=3)
    try:
        wrapper.start()
        end = time.monotonic() + 5.0
        while wrapper.state != "degraded" and time.monotonic() < end:
            time.sleep(0.02)
        assert wrapper.state == "degraded"
        assert wrapper.status()["consecutive_health_failures"] >= 3
    finally:
        wrapper.stop()
