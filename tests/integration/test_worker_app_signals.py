"""WorkerApp subprocesses: transports answer healthy, signals and errors exit cleanly."""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from hearthphoenix.health import HealthStatus
from hearthphoenix.transports import FileTransport, PipeTransport, RestTransport, SocketTransport
from tests.helpers import free_port

ROOT = str(Path(__file__).resolve().parents[2])

WORKER = textwrap.dedent("""\
    import os, sys, time
    from hearthphoenix.worker import WorkerApp

    app = WorkerApp()
    marker = os.environ["T_MARKER"]
    mode = os.environ.get("T_MODE", "loop")

    @app.health_check
    def health():
        return {"status": "ok"}

    @app.on_message
    def msg(action, payload):
        return {"echo": action, "payload": payload}

    @app.shutdown
    def bye():
        with open(marker, "a") as fh:
            fh.write("x")

    if mode != "norun":
        @app.run
        def main():
            open(marker + ".ready", "w").close()
            if mode == "return":
                return
            if mode == "raise":
                raise RuntimeError("boom")
            while True:
                time.sleep(0.05)

    try:
        app.start()
    except RuntimeError as exc:
        print("RUNTIME:", exc, file=sys.stderr)
        sys.exit(7)
""")


def _spawn(tmp_path: Path, env_extra: dict[str, str], mode: str = "loop",
           pipe: bool = False) -> tuple[subprocess.Popen, Path]:
    script = tmp_path / "worker.py"
    script.write_text(WORKER, encoding="utf-8")
    marker = tmp_path / "marker"
    env = dict(os.environ)
    env["PYTHONPATH"] = ROOT + os.pathsep + env.get("PYTHONPATH", "")
    env.update(env_extra, T_MARKER=str(marker), T_MODE=mode)
    proc = subprocess.Popen(
        [sys.executable, str(script)], env=env,
        stdin=subprocess.PIPE if pipe else subprocess.DEVNULL,
        stdout=subprocess.PIPE if pipe else subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    return proc, marker


def _kill(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.kill()
    proc.wait(timeout=5)
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        if stream is not None:
            stream.close()


def _wait_healthy(check, deadline_s: float = 10.0):
    end = time.monotonic() + deadline_s
    result = None
    while time.monotonic() < end:
        result = check()
        if result.status is HealthStatus.HEALTHY:
            return result
        time.sleep(0.1)
    return result


def _setup(kind: str, tmp_path: Path):
    """Return (env, make_transport(proc))."""
    if kind == "rest":
        port = free_port()
        return ({"HEARTH_PHOENIX_TRANSPORT": "rest", "HEARTH_PHOENIX_REST_PORT": str(port)},
                lambda proc: RestTransport(port=port))
    if kind == "socket":
        path = str(tmp_path / "w.sock")
        return ({"HEARTH_PHOENIX_TRANSPORT": "socket", "HEARTH_PHOENIX_SOCKET_PATH": path},
                lambda proc: SocketTransport(socket_path=path))
    if kind == "file":
        path = str(tmp_path / "hb.json")
        return ({"HEARTH_PHOENIX_TRANSPORT": "file", "HEARTH_PHOENIX_HEARTBEAT_PATH": path,
                 "HEARTH_PHOENIX_HEARTBEAT_INTERVAL": "0.1"},
                lambda proc: FileTransport(heartbeat_path=path))

    def make_pipe(proc):
        t = PipeTransport()
        t.set_process(proc)
        return t
    return {"HEARTH_PHOENIX_TRANSPORT": "pipe"}, make_pipe


def _close(transport) -> None:
    if isinstance(transport, SocketTransport) and transport._sock is not None:
        transport._sock.close()
        transport._sock = None
    if isinstance(transport, PipeTransport):
        transport._stop_reader.set()


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT], ids=["SIGTERM", "SIGINT"])
@pytest.mark.parametrize("kind", ["rest", "socket", "file", "pipe"])
def test_transport_healthy_then_signal_exits_zero(tmp_path, kind, sig):
    env, make = _setup(kind, tmp_path)
    proc, marker = _spawn(tmp_path, env, pipe=(kind == "pipe"))
    transport = None
    try:
        transport = make(proc)
        result = _wait_healthy(lambda: transport.health_check(2.0))
        assert result.status is HealthStatus.HEALTHY, result
        _close(transport)
        t0 = time.monotonic()
        proc.send_signal(sig)
        code = proc.wait(timeout=5)
        assert time.monotonic() - t0 < 5
        assert code == 0, proc.stderr.read().decode()
        assert marker.read_text() == "x"
    finally:
        if transport is not None:
            _close(transport)
        _kill(proc)


def _socket_request(path: str, req: dict) -> dict:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(3.0)
        s.connect(path)
        s.sendall((json.dumps(req) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(4096)
            if not chunk:
                break
            buf += chunk
    return json.loads(buf)


def _wait_ready(marker: Path, proc: subprocess.Popen) -> None:
    end = time.monotonic() + 10
    while not Path(str(marker) + ".ready").exists():
        assert proc.poll() is None and time.monotonic() < end
        time.sleep(0.05)


def test_remote_shutdown_exits_zero_via_signal_path(tmp_path):
    env, _ = _setup("socket", tmp_path)
    path = env["HEARTH_PHOENIX_SOCKET_PATH"]
    proc, marker = _spawn(tmp_path, env)
    try:
        _wait_ready(marker, proc)
        reply = _socket_request(path, {"action": "shutdown"})
        assert reply == {"action": "shutdown", "status": "shutting_down"}
        assert proc.wait(timeout=5) == 0
        assert marker.read_text() == "x"
    finally:
        _kill(proc)


def test_on_message_reply_reaches_client(tmp_path):
    env, _ = _setup("socket", tmp_path)
    path = env["HEARTH_PHOENIX_SOCKET_PATH"]
    proc, marker = _spawn(tmp_path, env)
    try:
        _wait_ready(marker, proc)
        reply = _socket_request(path, {"action": "ping", "payload": {"k": 1}})
        assert reply == {"action": "response",
                         "payload": {"echo": "ping", "payload": {"k": 1}}}
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=5) == 0
    finally:
        _kill(proc)


def test_socket_health_healthy_while_running(tmp_path):
    """Socket health reply is healthy while the worker runs."""
    env, _ = _setup("socket", tmp_path)
    path = env["HEARTH_PHOENIX_SOCKET_PATH"]
    proc, marker = _spawn(tmp_path, env)
    try:
        _wait_ready(marker, proc)
        assert _socket_request(path, {"action": "health"})["status"] == "healthy"
    finally:
        proc.send_signal(signal.SIGTERM)
        _kill(proc)


@pytest.mark.parametrize("mode,code,calls", [("return", 0, "x"), ("raise", 1, "x")])
def test_run_function_exit_codes(tmp_path, mode, code, calls):
    proc, marker = _spawn(tmp_path, {"HEARTH_PHOENIX_TRANSPORT": "cli"}, mode=mode)
    try:
        assert proc.wait(timeout=10) == code
        assert marker.read_text() == calls
        if mode == "raise":
            assert b"boom" in proc.stderr.read()
    finally:
        _kill(proc)


def test_missing_run_raises_runtime_error_and_stops_endpoint(tmp_path):
    port = free_port()
    proc, marker = _spawn(tmp_path, {"HEARTH_PHOENIX_TRANSPORT": "rest",
                                     "HEARTH_PHOENIX_REST_PORT": str(port)}, mode="norun")
    try:
        assert proc.wait(timeout=10) == 7
        assert b"No @run decorated function registered" in proc.stderr.read()
        with socket.socket() as s:
            s.bind(("127.0.0.1", port))  # endpoint released the port
    finally:
        _kill(proc)
