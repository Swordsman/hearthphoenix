"""Tests for hearthphoenix.worker.endpoints."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

from hearthphoenix.health import HealthResult, HealthStatus
from hearthphoenix.transports import FileTransport, PipeTransport, RestTransport, SocketTransport
from hearthphoenix.worker.endpoints import (
    FileEndpoint, HttpEndpoint, NullEndpoint, PipeEndpoint, SocketEndpoint,
    WorkerEndpoint, endpoint_from_env,
)
from tests.helpers import free_port

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def healthy() -> HealthResult:
    return HealthResult(HealthStatus.HEALTHY, "")


def unhealthy() -> HealthResult:
    return HealthResult(HealthStatus.UNHEALTHY, "bad")


def wait_for(pred, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not pred():
        assert time.monotonic() < deadline, "condition not met in time"
        time.sleep(0.01)


def echo(action, payload):
    if action == "boom":
        raise RuntimeError("kaput")
    return {"got": action, "payload": payload}


# ---------------------------------------------------------------- factory

def test_default_is_rest():
    ep = endpoint_from_env({})
    assert isinstance(ep, HttpEndpoint) and ep.host == "127.0.0.1" and ep.port == 9876


def test_rest_port():
    ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "rest", "HEARTH_PHOENIX_REST_PORT": "1234"})
    assert isinstance(ep, HttpEndpoint) and ep.port == 1234


def test_reads_os_environ(monkeypatch):
    monkeypatch.setenv("HEARTH_PHOENIX_TRANSPORT", "cli")
    assert isinstance(endpoint_from_env(), NullEndpoint)


def test_http_adapter_url():
    ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "http_adapter",
                            "HEARTH_PHOENIX_HTTP_BACKEND_URL": "http://10.1.2.3:5555/x"})
    assert (ep.host, ep.port) == ("10.1.2.3", 5555)


def test_http_adapter_host_port_and_defaults():
    ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "http_adapter",
                            "HEARTH_PHOENIX_HTTP_HOST": "0.0.0.0", "HEARTH_PHOENIX_HTTP_PORT": "77"})
    assert (ep.host, ep.port) == ("0.0.0.0", 77)
    ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "http_adapter"})
    assert (ep.host, ep.port) == ("127.0.0.1", 9876)


@pytest.mark.parametrize("name", ["socket", "socket_adapter"])
def test_socket_modes(name):
    ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": name, "HEARTH_PHOENIX_SOCKET_PATH": "/x/s"})
    assert isinstance(ep, SocketEndpoint) and ep.path == "/x/s"
    ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": name, "HEARTH_PHOENIX_SOCKET_PORT": "4000"})
    assert ep.path is None and (ep.host, ep.port) == ("127.0.0.1", 4000)
    ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": name, "HEARTH_PHOENIX_SOCKET_PORT": "4000",
                            "HEARTH_PHOENIX_SOCKET_HOST": "0.0.0.0"})
    assert ep.host == "0.0.0.0"
    # spec 5.2.18 (F17): neither path nor port gives a default Unix socket.
    ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": name})
    assert ep.path is not None and ep.path.endswith(".sock")


def test_file():
    ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "file", "HEARTH_PHOENIX_HEARTBEAT_PATH": "/x/h",
                            "HEARTH_PHOENIX_HEARTBEAT_INTERVAL": "0.25"})
    assert isinstance(ep, FileEndpoint) and ep.path == "/x/h" and ep.interval == 0.25
    ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "file", "HEARTH_PHOENIX_HEARTBEAT_PATH": "/x/h"})
    assert ep.interval == 1.0
    # spec 5.2.18 (F17): a missing heartbeat path gets a default path.
    ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "file"})
    assert ep.path.endswith(".heartbeat.json")


@pytest.mark.parametrize("name,cls", [("pipe", PipeEndpoint), ("pipe_adapter", PipeEndpoint),
                                      ("cli", NullEndpoint), ("cli_adapter", NullEndpoint)])
def test_simple_names(name, cls):
    assert type(endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": name})) is cls


def test_unknown_transport_fixture(caplog):
    # spec 5.2.18 (F17): unknown name warns and uses the default (rest).
    import logging
    with caplog.at_level(logging.WARNING, logger="hearthphoenix.worker.endpoints"):
        ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "carrier-pigeon"})
    assert isinstance(ep, HttpEndpoint) and ep.port == 9876
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "carrier-pigeon" in text and "rest" in text and "pipe_adapter" in text


def test_null_endpoint():
    ep = NullEndpoint()
    assert isinstance(ep, WorkerEndpoint)
    ep.start(healthy, lambda: None)
    ep.stop()
    ep.stop()


# ---------------------------------------------------------------- socket

class LineClient:
    def __init__(self, sock):
        self.sock = sock
        self.reader = sock.makefile("rb")

    def ask(self, raw: bytes):
        self.sock.sendall(raw)
        line = self.reader.readline()
        assert line.endswith(b"\n") and line.count(b"\n") == 1
        return json.loads(line.decode("utf-8"))

    def close(self):
        self.reader.close()
        self.sock.close()


@pytest.fixture
def unix_ep(tmp_path):
    eps = []

    def make(health_fn=healthy, shutdown=lambda: None, message_fn=None):
        ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "socket",
                                "HEARTH_PHOENIX_SOCKET_PATH": str(tmp_path / "w.sock")})
        ep.start(health_fn, shutdown, message_fn)
        eps.append(ep)
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(5)
        s.connect(ep.path)
        return ep, LineClient(s)

    yield make
    for ep in eps:
        ep.stop()


def test_socket_health_fixture(unix_ep):
    _, c = unix_ep()
    assert c.ask(b'{"action":"health"}\n') == {"action": "health", "status": "healthy", "message": ""}
    c.close()


def test_socket_semantics(unix_ep):
    calls = []
    _, c = unix_ep(health_fn=lambda: HealthResult(HealthStatus.DEGRADED, "meh"),
                   shutdown=lambda: calls.append(1), message_fn=echo)
    assert c.ask(b'{"action":"health"}\n') == {"action": "health", "status": "degraded", "message": "meh"}
    assert c.ask(b"not json\n") == {"action": "error", "payload": {"reason": "invalid_json"}}
    assert c.ask(b'{"action":"ping","payload":{"a":1}}\n') == {
        "action": "response", "payload": {"got": "ping", "payload": {"a": 1}}}
    assert c.ask(b'{"action":"boom","payload":{}}\n') == {"action": "error", "payload": {"reason": "kaput"}}
    assert c.ask(b'{"action":"shutdown"}\n') == {"action": "shutdown", "status": "shutting_down"}
    wait_for(lambda: calls == [1])
    c.close()


def test_socket_no_handler(unix_ep):
    _, c = unix_ep()
    assert c.ask(b'{"action":"ping","payload":{}}\n') == {"action": "error", "payload": {"reason": "no_handler"}}
    c.close()


def test_socket_shutdown_ordering(unix_ep):
    got = threading.Event()
    order = []

    def shutdown():
        order.append(got.wait(5))  # only True if the client got the reply first

    _, c = unix_ep(shutdown=shutdown)
    assert c.ask(b'{"action":"shutdown"}\n')["status"] == "shutting_down"
    got.set()
    wait_for(lambda: order)
    assert order == [True]
    c.close()


def test_socket_stale_file_and_unlink(tmp_path):
    path = tmp_path / "w.sock"
    path.write_text("stale")
    ep = SocketEndpoint(path=str(path))
    ep.start(healthy, lambda: None)
    assert path.exists()
    ep.stop()
    assert not path.exists()
    ep.stop()


@pytest.mark.parametrize("fn,expect", [(healthy, HealthStatus.HEALTHY), (unhealthy, HealthStatus.UNHEALTHY)])
def test_socket_transport_unix(tmp_path, fn, expect):
    path = str(tmp_path / "w.sock")
    ep = SocketEndpoint(path=path)
    ep.start(fn, lambda: None)
    t = SocketTransport(socket_path=path)
    try:
        assert t.health_check(2.0).status is expect
        assert t.health_check(2.0).status is expect  # persistent connection
    finally:
        t.on_supervisor_stop()
        ep.stop()


@pytest.mark.parametrize("fn,expect", [(healthy, HealthStatus.HEALTHY), (unhealthy, HealthStatus.UNHEALTHY)])
def test_socket_transport_tcp(fn, expect):
    port = free_port()
    ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "socket", "HEARTH_PHOENIX_SOCKET_PORT": str(port)})
    ep.start(fn, lambda: None)
    t = SocketTransport(port=port)
    t._use_unix = False  # the client picks Unix whenever AF_UNIX exists; force its TCP path
    try:
        assert t.health_check(2.0).status is expect
    finally:
        t.on_supervisor_stop()
        ep.stop()
        ep.stop()


# ---------------------------------------------------------------- http

def _req(port, method, path, data=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, data=data)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        body = e.read()
        e.close()
        return e.code, json.loads(body)


@pytest.fixture
def http_ep():
    eps = []

    def make(health_fn=healthy, shutdown=lambda: None, message_fn=None):
        ep = HttpEndpoint("127.0.0.1", free_port())
        ep.start(health_fn, shutdown, message_fn)
        eps.append(ep)
        return ep

    yield make
    for ep in eps:
        ep.stop()


def test_http_semantics(http_ep):
    calls = []
    ep = http_ep(shutdown=lambda: calls.append(1), message_fn=echo)
    assert ep.port != 9876
    assert _req(ep.port, "GET", "/health") == (200, {"action": "health", "status": "healthy", "message": ""})
    assert _req(ep.port, "POST", "/invoke", b'{"action":"ping","payload":{"x":2}}') == (
        200, {"action": "response", "payload": {"got": "ping", "payload": {"x": 2}}})
    assert _req(ep.port, "POST", "/invoke", b'{"action":"boom","payload":{}}') == (
        200, {"action": "error", "payload": {"reason": "kaput"}})
    assert _req(ep.port, "POST", "/invoke", b"{nope")[0] == 400
    assert _req(ep.port, "POST", "/invoke", b"{nope")[1]["payload"] == {"reason": "invalid_json"}
    assert _req(ep.port, "GET", "/nope")[0] == 404
    assert _req(ep.port, "POST", "/nope", b"")[0] == 404
    assert _req(ep.port, "POST", "/shutdown", b"") == (200, {"action": "shutdown", "status": "shutting_down"})
    wait_for(lambda: calls == [1])


def test_http_unhealthy_and_no_handler(http_ep):
    ep = http_ep(health_fn=lambda: HealthResult(HealthStatus.CRASH_LOOP, "loop"))
    assert _req(ep.port, "GET", "/health") == (503, {"action": "health", "status": "crash_loop", "message": "loop"})
    assert _req(ep.port, "POST", "/invoke", b'{"action":"a","payload":{}}') == (
        200, {"action": "error", "payload": {"reason": "no_handler"}})


def test_http_shutdown_ordering(http_ep):
    got = threading.Event()
    order = []

    def shutdown():
        order.append(got.wait(5))  # only True if the client got the reply first

    ep = http_ep(shutdown=shutdown)
    assert _req(ep.port, "POST", "/shutdown", b"")[0] == 200
    got.set()
    deadline = time.monotonic() + 5
    while not order and time.monotonic() < deadline:
        time.sleep(0.01)
    assert order == [True]


def test_http_logs_not_stderr(http_ep, capfd, caplog):
    ep = http_ep()
    caplog.set_level("DEBUG", logger="hearthphoenix.worker.endpoints")
    _req(ep.port, "GET", "/health")
    assert "GET /health" not in capfd.readouterr().err
    assert any("GET /health" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("fn,expect", [(healthy, HealthStatus.HEALTHY), (unhealthy, HealthStatus.UNHEALTHY)])
def test_rest_transport(fn, expect):
    port = free_port()
    ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "rest", "HEARTH_PHOENIX_REST_PORT": str(port)})
    calls = []
    ep.start(fn, lambda: calls.append(1))
    try:
        t = RestTransport(port=port)
        assert t.health_check(2.0).status is expect
        t.shutdown()
        wait_for(lambda: calls == [1])
    finally:
        ep.stop()
        ep.stop()


# ---------------------------------------------------------------- file

def test_file_endpoint(tmp_path):
    path = tmp_path / "hb.json"
    state = {"fn": healthy}
    ep = FileEndpoint(str(path), interval=0.05)
    ep.start(lambda: state["fn"](), lambda: None)
    try:
        data = json.loads(path.read_text())  # written synchronously in start()
        assert data["status"] == "ok" and data["pid"] == os.getpid() and data["message"] == ""
        assert isinstance(data["ts"], float)
        assert FileTransport(str(path)).health_check(2.0).status is HealthStatus.HEALTHY
        state["fn"] = unhealthy
        deadline = time.monotonic() + 5
        while json.loads(path.read_text())["status"] != "unhealthy":
            assert time.monotonic() < deadline
            time.sleep(0.02)
        assert json.loads(path.read_text())["ts"] > data["ts"]
        assert FileTransport(str(path)).health_check(2.0).status is HealthStatus.UNHEALTHY
        assert [p.name for p in tmp_path.iterdir()] == ["hb.json"]  # no temp leftovers
    finally:
        ep.stop()
    assert not path.exists()
    ep.stop()


def test_file_atomic_replace(tmp_path, monkeypatch):
    import hearthphoenix.worker.endpoints as mod
    replaced = []
    real = os.replace
    monkeypatch.setattr(mod.os, "replace", lambda a, b: (replaced.append((a, b)), real(a, b)))
    path = tmp_path / "hb.json"
    ep = FileEndpoint(str(path), interval=10)
    ep.start(healthy, lambda: None)
    ep.stop()
    assert replaced and os.path.dirname(replaced[0][0]) == str(tmp_path) and replaced[0][1] == str(path)


# ---------------------------------------------------------------- pipe

WORKER = r"""
import sys, threading, time
from hearthphoenix.health import HealthResult, HealthStatus
from hearthphoenix.worker.endpoints import PipeEndpoint
st = HealthStatus.HEALTHY if sys.argv[1] == "ok" else HealthStatus.UNHEALTHY
done = threading.Event()
ep = PipeEndpoint()
ep.start(lambda: HealthResult(st, "m"), done.set, lambda a, p: {"echo": p})
print("noise from worker")
done.wait(20)
ep.stop()
sys.exit(0 if done.is_set() else 3)
"""


def _spawn(arg):
    env = dict(os.environ, PYTHONPATH=ROOT)
    return subprocess.Popen([sys.executable, "-c", WORKER, arg], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)


def _reap(p):
    if p.poll() is None:
        p.kill()
    p.wait(10)
    for f in (p.stdin, p.stdout, p.stderr):
        if f and not f.closed:
            try:
                f.close()
            except OSError:
                pass


@pytest.mark.parametrize("arg,expect", [("ok", HealthStatus.HEALTHY), ("bad", HealthStatus.UNHEALTHY)])
def test_pipe_transport(arg, expect):
    p = _spawn(arg)
    try:
        t = PipeTransport()
        t.set_process(p)
        assert t.health_check(10.0).status is expect
    finally:
        _reap(p)


def test_pipe_protocol_and_eof():
    p = _spawn("ok")
    try:
        p.stdin.write(b'{"action":"health"}\nbroken\n{"action":"x","payload":{"k":1}}\n')
        p.stdin.flush()
        lines = [json.loads(p.stdout.readline()) for _ in range(3)]
        assert lines == [{"action": "health", "status": "healthy", "message": "m"},
                         {"action": "error", "payload": {"reason": "invalid_json"}},
                         {"action": "response", "payload": {"echo": {"k": 1}}}]
        p.stdin.close()  # EOF -> request_shutdown -> exit 0
        assert p.wait(10) == 0
        assert p.stdout.read() == b""  # print() never reached the protocol channel
        assert b"noise from worker" in p.stderr.read()
    finally:
        _reap(p)


def test_pipe_shutdown_request():
    p = _spawn("ok")
    try:
        p.stdin.write(b'{"action":"shutdown"}\n')
        p.stdin.flush()
        assert json.loads(p.stdout.readline()) == {"action": "shutdown", "status": "shutting_down"}
        assert p.wait(10) == 0
    finally:
        _reap(p)
