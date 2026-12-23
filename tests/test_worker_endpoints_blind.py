"""Blind tests for worker endpoints, written from spec_v1.0.0 section 6.1 and section 3 only."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import textwrap
import threading
import time
import urllib.error
import urllib.request

import pytest

from hearthphoenix.health import HealthResult, HealthStatus
from hearthphoenix.transports import FileTransport, PipeTransport, RestTransport, SocketTransport
from hearthphoenix.worker.endpoints import WorkerEndpoint, endpoint_from_env
from tests.helpers import free_port


def healthy():
    return HealthResult(HealthStatus.HEALTHY, "")


def unhealthy():
    return HealthResult(HealthStatus.UNHEALTHY, "bad")


class Recorder:
    def __init__(self):
        self.event = threading.Event()
        self.calls = 0

    def __call__(self):
        self.calls += 1
        self.event.set()


def echo(action, payload):
    if action == "boom":
        raise RuntimeError("kaboom")
    return {"got": action, "p": payload}


@pytest.fixture
def started():
    eps = []

    def _start(env, health_fn=healthy, message_fn=None):
        ep = endpoint_from_env(env)
        rec = Recorder()
        ep.start(health_fn, rec, message_fn)
        eps.append(ep)
        return ep, rec

    yield _start
    for ep in eps:
        ep.stop()


# ---- endpoint_from_env ----

# spec 5.2.18 (F17): these used to raise ValueError; now each warns once,
# naming the setting and the value used, and returns a working default.

def test_unknown_transport_names_value_and_list(caplog):
    import logging
    with caplog.at_level(logging.WARNING, logger="hearthphoenix.worker.endpoints"):
        ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "carrier-pigeon"})
    assert type(ep).__name__ == "HttpEndpoint"
    msg = " ".join(r.getMessage() for r in caplog.records)
    assert "carrier-pigeon" in msg and "rest" in msg and "socket" in msg


def test_socket_without_path_or_port_raises(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "socket"})
    assert ep.path.startswith(str(tmp_path)) and ep.path.endswith(".sock")


def test_file_without_path_raises(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "file"})
    assert ep.path.startswith(str(tmp_path))


@pytest.mark.parametrize("name", ["rest", "http_adapter", "socket", "socket_adapter", "file",
                                  "pipe", "pipe_adapter", "cli", "cli_adapter"])
def test_every_name_maps_to_endpoint(name, tmp_path):
    env = {"HEARTH_PHOENIX_TRANSPORT": name, "HEARTH_PHOENIX_SOCKET_PATH": str(tmp_path / "s"),
           "HEARTH_PHOENIX_HEARTBEAT_PATH": str(tmp_path / "h")}
    ep = endpoint_from_env(env)
    assert isinstance(ep, WorkerEndpoint)
    expected = {"rest": "HttpEndpoint", "http_adapter": "HttpEndpoint", "socket": "SocketEndpoint",
                "socket_adapter": "SocketEndpoint", "file": "FileEndpoint", "pipe": "PipeEndpoint",
                "pipe_adapter": "PipeEndpoint", "cli": "NullEndpoint", "cli_adapter": "NullEndpoint"}
    assert type(ep).__name__ == expected[name]


def test_default_is_rest_http():
    assert type(endpoint_from_env({})).__name__ == "HttpEndpoint"


def test_null_endpoint_start_stop():
    ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "cli"})
    ep.start(healthy, Recorder())
    ep.stop()
    ep.stop()


# ---- HTTP ----

def http(port, method, path, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, data=body)
    try:
        with urllib.request.urlopen(req, timeout=3) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_rest_transport_healthy_and_unhealthy(started):
    p1, p2 = free_port(), free_port()
    started({"HEARTH_PHOENIX_TRANSPORT": "rest", "HEARTH_PHOENIX_REST_PORT": str(p1)})
    started({"HEARTH_PHOENIX_TRANSPORT": "rest", "HEARTH_PHOENIX_REST_PORT": str(p2)}, unhealthy)
    assert RestTransport(p1).health_check(2.0).status is HealthStatus.HEALTHY
    assert RestTransport(p2).health_check(2.0).status is not HealthStatus.HEALTHY


def test_http_adapter_url_port(started):
    p = free_port()
    started({"HEARTH_PHOENIX_TRANSPORT": "http_adapter",
             "HEARTH_PHOENIX_HTTP_BACKEND_URL": f"http://127.0.0.1:{p}"})
    code, body = http(p, "GET", "/health")
    assert code == 200 and json.loads(body)["status"] == "healthy"


def test_http_adapter_host_port_vars(started):
    p = free_port()
    started({"HEARTH_PHOENIX_TRANSPORT": "http_adapter", "HEARTH_PHOENIX_HTTP_PORT": str(p)})
    assert http(p, "GET", "/health")[0] == 200


def test_http_codes_and_bodies(started):
    p = free_port()
    started({"HEARTH_PHOENIX_TRANSPORT": "rest", "HEARTH_PHOENIX_REST_PORT": str(p)}, unhealthy, echo)
    code, body = http(p, "GET", "/health")
    assert code == 503
    assert json.loads(body) == {"action": "health", "status": "unhealthy", "message": "bad"}
    code, body = http(p, "POST", "/invoke", json.dumps({"action": "x", "payload": {"a": 1}}).encode())
    assert code == 200 and json.loads(body) == {"action": "response", "payload": {"got": "x", "p": {"a": 1}}}
    code, body = http(p, "POST", "/invoke", json.dumps({"action": "boom", "payload": {}}).encode())
    assert code == 200 and json.loads(body) == {"action": "error", "payload": {"reason": "kaboom"}}
    code, body = http(p, "POST", "/invoke", b"{nope")
    assert code == 400
    assert http(p, "GET", "/nowhere")[0] == 404
    # still serving
    assert http(p, "GET", "/health")[0] == 503


def test_http_invoke_without_handler(started):
    p = free_port()
    started({"HEARTH_PHOENIX_TRANSPORT": "rest", "HEARTH_PHOENIX_REST_PORT": str(p)})
    code, body = http(p, "POST", "/invoke", json.dumps({"action": "x", "payload": {}}).encode())
    assert code == 200 and json.loads(body) == {"action": "error", "payload": {"reason": "no_handler"}}


def test_http_shutdown_via_transport(started):
    p = free_port()
    _, rec = started({"HEARTH_PHOENIX_TRANSPORT": "rest", "HEARTH_PHOENIX_REST_PORT": str(p)})
    code, body = http(p, "POST", "/shutdown", b"")
    assert code == 200 and json.loads(body) == {"action": "shutdown", "status": "shutting_down"}
    assert rec.event.wait(3)
    rec.event.clear()
    RestTransport(p).shutdown()
    assert rec.event.wait(3)


def test_http_stop_releases_port_idempotent():
    p = free_port()
    ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "rest", "HEARTH_PHOENIX_REST_PORT": str(p)})
    ep.start(healthy, Recorder())
    ep.stop()
    ep.stop()
    assert RestTransport(p).health_check(1.0).status is HealthStatus.UNHEALTHY
    ep2 = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "rest", "HEARTH_PHOENIX_REST_PORT": str(p)})
    ep2.start(healthy, Recorder())
    try:
        assert RestTransport(p).health_check(2.0).status is HealthStatus.HEALTHY
    finally:
        ep2.stop()


def test_http_no_stderr_per_request(started, capfd):
    p = free_port()
    started({"HEARTH_PHOENIX_TRANSPORT": "rest", "HEARTH_PHOENIX_REST_PORT": str(p)})
    capfd.readouterr()
    for _ in range(3):
        http(p, "GET", "/health")
    assert "GET /health" not in capfd.readouterr().err


# ---- Socket ----

def sock_conn(env):
    if "HEARTH_PHOENIX_SOCKET_PATH" in env:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(env["HEARTH_PHOENIX_SOCKET_PATH"])
    else:
        s = socket.create_connection(("127.0.0.1", int(env["HEARTH_PHOENIX_SOCKET_PORT"])))
    s.settimeout(3)
    return s, s.makefile("rb")


def ask(s, f, raw):
    s.sendall(raw + b"\n")
    line = f.readline()
    assert line.endswith(b"\n")
    return json.loads(line)


def unix_env(tmp_path, n="w.sock"):
    return {"HEARTH_PHOENIX_TRANSPORT": "socket", "HEARTH_PHOENIX_SOCKET_PATH": str(tmp_path / n)}


def tcp_env():
    return {"HEARTH_PHOENIX_TRANSPORT": "socket", "HEARTH_PHOENIX_SOCKET_PORT": str(free_port())}


def test_socket_fixture_healthy(started, tmp_path):
    env = unix_env(tmp_path)
    started(env)
    s, f = sock_conn(env)
    with s:
        assert ask(s, f, b'{"action":"health"}') == {"action": "health", "status": "healthy", "message": ""}


def test_socket_transport_unix(started, tmp_path):
    e1, e2 = unix_env(tmp_path, "a.sock"), unix_env(tmp_path, "b.sock")
    started(e1)
    started(e2, unhealthy)
    t1 = SocketTransport(socket_path=e1["HEARTH_PHOENIX_SOCKET_PATH"])
    t2 = SocketTransport(socket_path=e2["HEARTH_PHOENIX_SOCKET_PATH"])
    assert t1.health_check(2.0).status is HealthStatus.HEALTHY
    assert t1.health_check(2.0).status is HealthStatus.HEALTHY  # same connection reused
    assert t2.health_check(2.0).status is not HealthStatus.HEALTHY
    for t in (t1, t2):
        t._sock and t._sock.close()


def test_socket_transport_tcp(started):
    e1 = tcp_env()
    started(e1)
    t = SocketTransport(port=int(e1["HEARTH_PHOENIX_SOCKET_PORT"]))
    t._use_unix = False  # force the transport's TCP branch
    assert t.health_check(2.0).status is HealthStatus.HEALTHY
    t._sock and t._sock.close()


@pytest.mark.parametrize("mode", ["unix", "tcp"])
def test_socket_requests(started, tmp_path, mode):
    env = unix_env(tmp_path) if mode == "unix" else tcp_env()
    _, rec = started(env, healthy, echo)
    s, f = sock_conn(env)
    with s:
        assert ask(s, f, b"{bad json") == {"action": "error", "payload": {"reason": "invalid_json"}}
        assert ask(s, f, b'{"action":"x","payload":{"k":2}}') == {"action": "response", "payload": {"got": "x", "p": {"k": 2}}}
        assert ask(s, f, b'{"action":"boom","payload":{}}') == {"action": "error", "payload": {"reason": "kaboom"}}
        assert ask(s, f, b'{"action":"health"}')["status"] == "healthy"
        assert ask(s, f, b'{"action":"shutdown"}') == {"action": "shutdown", "status": "shutting_down"}
    assert rec.event.wait(3)


def test_socket_no_handler(started, tmp_path):
    env = unix_env(tmp_path)
    started(env)
    s, f = sock_conn(env)
    with s:
        assert ask(s, f, b'{"action":"x","payload":{}}') == {"action": "error", "payload": {"reason": "no_handler"}}


def test_socket_shutdown_reply_before_request_shutdown(tmp_path):
    env = unix_env(tmp_path)
    ep = endpoint_from_env(env)
    seen = {}
    s_holder = {}

    def req():
        # reply must already be readable when this runs
        s = s_holder["s"]
        s.settimeout(1)
        try:
            seen["data"] = s.recv(4096)
        except Exception as exc:
            seen["data"] = exc
    ep.start(healthy, req)
    try:
        s, _ = sock_conn(env)
        s_holder["s"] = s
        s.sendall(b'{"action":"shutdown"}\n')
        for _ in range(50):
            if "data" in seen:
                break
            time.sleep(0.05)
        s.close()
        assert isinstance(seen.get("data"), bytes) and b"shutting_down" in seen["data"]
    finally:
        ep.stop()


def test_socket_stale_file_and_unlink(tmp_path):
    env = unix_env(tmp_path)
    path = env["HEARTH_PHOENIX_SOCKET_PATH"]
    open(path, "w").close()
    ep = endpoint_from_env(env)
    ep.start(healthy, Recorder())
    t = SocketTransport(socket_path=path)
    assert t.health_check(2.0).status is HealthStatus.HEALTHY
    t._sock.close()
    ep.stop()
    assert not os.path.exists(path)
    ep.stop()


def test_socket_tcp_stop_releases_port():
    env = tcp_env()
    ep = endpoint_from_env(env)
    ep.start(healthy, Recorder())
    ep.stop()
    ep.stop()
    ep2 = endpoint_from_env(env)
    ep2.start(healthy, Recorder())
    ep2.stop()


# ---- File ----

def test_file_endpoint(tmp_path):
    path = str(tmp_path / "hb.json")
    ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "file", "HEARTH_PHOENIX_HEARTBEAT_PATH": path,
                            "HEARTH_PHOENIX_HEARTBEAT_INTERVAL": "0.1"})
    ep.start(healthy, Recorder())
    try:
        assert os.path.exists(path)  # synchronous first write
        d = json.load(open(path))
        assert d["status"] == "ok" and d["pid"] == os.getpid() and isinstance(d["ts"], float)
        assert FileTransport(path).health_check(1.0).status is HealthStatus.HEALTHY
        m1 = os.path.getmtime(path)
        time.sleep(0.5)
        assert os.path.getmtime(path) > m1
        assert FileTransport(path).health_check(0.4).status is HealthStatus.HEALTHY
    finally:
        ep.stop()
    assert not os.path.exists(path)
    ep.stop()
    assert os.listdir(tmp_path) == []  # no stray temp files either


def test_file_endpoint_unhealthy(tmp_path):
    path = str(tmp_path / "hb.json")
    ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "file", "HEARTH_PHOENIX_HEARTBEAT_PATH": path})
    ep.start(unhealthy, Recorder())
    try:
        d = json.load(open(path))
        assert d["status"] == "unhealthy" and d["message"] == "bad"
        assert FileTransport(path).health_check(2.0).status is not HealthStatus.HEALTHY
    finally:
        ep.stop()


# ---- Pipe (subprocess) ----

WORKER = textwrap.dedent("""
    import sys, threading
    from hearthphoenix.health import HealthResult, HealthStatus
    from hearthphoenix.worker.endpoints import endpoint_from_env
    st = HealthStatus.HEALTHY if sys.argv[1] == "h" else HealthStatus.UNHEALTHY
    done = threading.Event()
    def shut():
        print("SHUTDOWN-CALLED", file=sys.stderr, flush=True)
        done.set()
    mfn = (lambda a, p: {"echo": a}) if sys.argv[2] == "m" else None
    ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "pipe"})
    ep.start(lambda: HealthResult(st, ""), shut, mfn)
    print("noise from print")
    sys.stdout.write("more noise\\n"); sys.stdout.flush()
    done.wait(10)
    ep.stop(); ep.stop()
""")


def spawn(tmp_path, health, msg):
    script = tmp_path / "w.py"
    script.write_text(WORKER)
    env = dict(os.environ, PYTHONPATH=os.getcwd())
    return subprocess.Popen([sys.executable, str(script), health, msg], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)


def reap(proc):
    if proc.poll() is None:
        proc.kill()
    proc.wait(timeout=10)
    for f in (proc.stdin, proc.stdout, proc.stderr):
        try:
            f and f.close()
        except Exception:
            pass


@pytest.mark.parametrize("health,expect", [("h", True), ("u", False)])
def test_pipe_transport(tmp_path, health, expect):
    proc = spawn(tmp_path, health, "n")
    t = PipeTransport()
    try:
        t.set_process(proc)
        t.on_supervisor_start()
        time.sleep(0.5)  # let the noise prints happen
        r = t.health_check(5.0)
        assert (r.status is HealthStatus.HEALTHY) is expect, r.message
    finally:
        t.on_supervisor_stop()
        reap(proc)


def test_pipe_raw_protocol(tmp_path):
    proc = spawn(tmp_path, "h", "m")
    try:
        time.sleep(0.5)
        proc.stdin.write(b"{garbage\n" b'{"action":"x","payload":{}}\n' b'{"action":"health"}\n'
                         b'{"action":"shutdown"}\n')
        proc.stdin.flush()
        out, err = proc.communicate(timeout=10)
    finally:
        reap(proc)
    lines = [json.loads(l) for l in out.splitlines()]
    assert lines == [
        {"action": "error", "payload": {"reason": "invalid_json"}},
        {"action": "response", "payload": {"echo": "x"}},
        {"action": "health", "status": "healthy", "message": ""},
        {"action": "shutdown", "status": "shutting_down"},
    ]
    assert b"noise from print" in err and b"more noise" in err
    assert b"SHUTDOWN-CALLED" in err
    assert proc.returncode == 0


def test_pipe_no_handler_and_eof(tmp_path):
    proc = spawn(tmp_path, "h", "n")
    try:
        proc.stdin.write(b'{"action":"x","payload":{}}\n')
        proc.stdin.flush()
        line = proc.stdout.readline()
        assert json.loads(line) == {"action": "error", "payload": {"reason": "no_handler"}}
        proc.stdin.close()  # EOF -> request_shutdown
        proc.wait(timeout=10)
        assert b"SHUTDOWN-CALLED" in proc.stderr.read()
        assert proc.returncode == 0
    finally:
        reap(proc)
