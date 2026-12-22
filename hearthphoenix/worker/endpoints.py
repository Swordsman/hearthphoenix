"""Worker-side transport endpoints speaking each parent-side wire protocol."""

from __future__ import annotations

import json
import logging
import os
import socket
import sys
import tempfile
import threading
import time
from abc import ABC, abstractmethod
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, BinaryIO, Callable, Mapping
from urllib.parse import urlparse

from ..defaults import default_socket_path, number_setting, runtime_base
from ..health import HealthResult, HealthStatus

logger = logging.getLogger(__name__)

HealthFn = Callable[[], HealthResult]
MessageFn = Callable[[str, dict[str, Any]], dict[str, Any]]

ACCEPTED_TRANSPORTS = (
    "rest", "http_adapter", "socket", "socket_adapter", "file",
    "pipe", "pipe_adapter", "cli", "cli_adapter",
)
DEFAULT_PORT = 9876


def _encode(reply: dict[str, Any]) -> bytes:
    """Encode a reply as one newline-terminated UTF-8 JSON line."""
    return (json.dumps(reply) + "\n").encode("utf-8")


class _Dispatcher:
    """Shared request semantics for every request-carrying endpoint."""

    def __init__(self, health_fn: HealthFn, request_shutdown: Callable[[], None],
                 message_fn: MessageFn | None) -> None:
        self.health_fn = health_fn
        self.request_shutdown = request_shutdown
        self.message_fn = message_fn

    def health(self) -> tuple[dict[str, Any], bool]:
        """Return the health reply and whether the result is HEALTHY."""
        try:
            result = self.health_fn()
            status, message = result.status, result.message
        except Exception as exc:  # a failing health_fn is unhealthy
            logger.warning("health_fn raised: %s", exc)
            status, message = HealthStatus.UNHEALTHY, str(exc)
        reply = {"action": "health", "status": status.value, "message": message}
        return reply, status is HealthStatus.HEALTHY

    @staticmethod
    def shutdown_reply() -> dict[str, Any]:
        return {"action": "shutdown", "status": "shutting_down"}

    def message(self, action: str, payload: Any) -> dict[str, Any]:
        if self.message_fn is None:
            return {"action": "error", "payload": {"reason": "no_handler"}}
        try:
            return {"action": "response", "payload": self.message_fn(action, payload)}
        except Exception as exc:
            return {"action": "error", "payload": {"reason": str(exc)}}

    def handle_line(self, line: bytes, write: Callable[[bytes], None]) -> None:
        """Answer one JSON-line request through ``write``."""
        if not line.strip():
            return
        try:
            req = json.loads(line.decode("utf-8"))
            if not isinstance(req, dict):
                raise ValueError("not an object")
        except (ValueError, UnicodeDecodeError):
            write(_encode({"action": "error", "payload": {"reason": "invalid_json"}}))
            return
        action = req.get("action")
        if action == "health":
            write(_encode(self.health()[0]))
        elif action == "shutdown":
            write(_encode(self.shutdown_reply()))
            self.request_shutdown()
        elif isinstance(action, str):
            write(_encode(self.message(action, req.get("payload", {}))))
        else:
            write(_encode({"action": "error", "payload": {"reason": "invalid_json"}}))


class WorkerEndpoint(ABC):
    """Worker side of a supervisor transport."""

    @abstractmethod
    def start(self, health_fn: HealthFn, request_shutdown: Callable[[], None],
              message_fn: MessageFn | None = None) -> None:
        """Start serving; returns after serving threads have started."""

    @abstractmethod
    def stop(self) -> None:
        """Stop serving and release sockets/files; idempotent."""


class NullEndpoint(WorkerEndpoint):
    """Endpoint for the cli transport: serves nothing."""

    def start(self, health_fn: HealthFn, request_shutdown: Callable[[], None],
              message_fn: MessageFn | None = None) -> None:
        return None

    def stop(self) -> None:
        return None


class HttpEndpoint(WorkerEndpoint):
    """HTTP endpoint: GET /health, POST /shutdown, POST /invoke."""

    def __init__(self, host: str = "127.0.0.1", port: int = DEFAULT_PORT) -> None:
        self.host = host
        self.port = port
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self, health_fn: HealthFn, request_shutdown: Callable[[], None],
              message_fn: MessageFn | None = None) -> None:
        disp = _Dispatcher(health_fn, request_shutdown, message_fn)

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: Any) -> None:
                logger.debug("http %s - " + fmt, self.address_string(), *args)

            def _send(self, code: int, reply: dict[str, Any]) -> None:
                body = _encode(reply)
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()

            def _not_found(self) -> None:
                self._send(404, {"action": "error", "payload": {"reason": "not_found"}})

            def do_GET(self) -> None:
                if self.path.split("?", 1)[0] != "/health":
                    self._not_found()
                    return
                reply, ok = disp.health()
                self._send(200 if ok else 503, reply)

            def do_POST(self) -> None:
                path = self.path.split("?", 1)[0]
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                if path == "/shutdown":
                    self._send(200, disp.shutdown_reply())
                    self.close_connection = True
                    disp.request_shutdown()
                elif path == "/invoke":
                    try:
                        req = json.loads(raw.decode("utf-8"))
                        if not isinstance(req, dict) or not isinstance(req.get("action"), str):
                            raise ValueError("bad request")
                    except (ValueError, UnicodeDecodeError):
                        self._send(400, {"action": "error",
                                         "payload": {"reason": "invalid_json"}})
                        return
                    self._send(200, disp.message(req["action"], req.get("payload", {})))
                else:
                    self._not_found()

        class Server(ThreadingHTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        self._server = Server((self.host, self.port), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever,
                                        name="hearthphoenix-http", daemon=True)
        self._thread.start()
        logger.info("HttpEndpoint serving on %s:%d", self.host, self.port)

    def stop(self) -> None:
        server, self._server = self._server, None
        if server is None:
            return
        server.shutdown()
        server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None


class SocketEndpoint(WorkerEndpoint):
    """Newline-delimited JSON over a Unix or TCP stream socket."""

    def __init__(self, path: str | None = None, host: str = "127.0.0.1",
                 port: int | None = None) -> None:
        if path is None and port is None:  # spec 5.2.18: default, never raise
            path = default_socket_path()
            logger.warning("SocketEndpoint: no path or port given; using Unix socket %s",
                           path)
        self.path = path
        self.host = host
        self.port = port
        self._listener: socket.socket | None = None
        self._stopping = threading.Event()

    def start(self, health_fn: HealthFn, request_shutdown: Callable[[], None],
              message_fn: MessageFn | None = None) -> None:
        disp = _Dispatcher(health_fn, request_shutdown, message_fn)
        if self.path is not None:
            if os.path.exists(self.path) or os.path.islink(self.path):
                os.unlink(self.path)
            lst = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            lst.bind(self.path)
        else:
            lst = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            lst.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            lst.bind((self.host, self.port or 0))
            self.port = lst.getsockname()[1]
        lst.listen(16)
        self._listener = lst
        self._stopping.clear()
        threading.Thread(target=self._accept_loop, args=(lst, disp),
                         name="hearthphoenix-socket", daemon=True).start()

    def _accept_loop(self, lst: socket.socket, disp: _Dispatcher) -> None:
        while not self._stopping.is_set():
            try:
                conn, _ = lst.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn, disp), daemon=True).start()

    @staticmethod
    def _serve(conn: socket.socket, disp: _Dispatcher) -> None:
        try:
            with conn, conn.makefile("rb") as reader:
                for line in reader:
                    disp.handle_line(line, conn.sendall)
        except OSError as exc:
            logger.debug("socket connection ended: %s", exc)

    def stop(self) -> None:
        lst, self._listener = self._listener, None
        if lst is None:
            return
        self._stopping.set()
        try:
            lst.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        lst.close()
        if self.path is not None:
            try:
                os.unlink(self.path)
            except FileNotFoundError:
                pass


class FileEndpoint(WorkerEndpoint):
    """Heartbeat file refreshed atomically every ``interval`` seconds."""

    def __init__(self, path: str, interval: float = 1.0) -> None:
        self.path = path
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._health_fn: HealthFn | None = None

    def _write(self) -> None:
        assert self._health_fn is not None
        try:
            result = self._health_fn()
            ok, message = result.status is HealthStatus.HEALTHY, result.message
        except Exception as exc:
            ok, message = False, str(exc)
        data = {"status": "ok" if ok else "unhealthy", "pid": os.getpid(),
                "ts": time.time(), "message": message}
        directory = os.path.dirname(os.path.abspath(self.path))
        fd, tmp = tempfile.mkstemp(dir=directory, prefix=".hb-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass
            raise

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self._write()
            except OSError as exc:
                logger.warning("heartbeat write failed: %s", exc)

    def start(self, health_fn: HealthFn, request_shutdown: Callable[[], None],
              message_fn: MessageFn | None = None) -> None:
        self._health_fn = health_fn
        self._stop.clear()
        self._write()
        self._thread = threading.Thread(target=self._loop, name="hearthphoenix-heartbeat",
                                        daemon=True)
        self._thread.start()

    def stop(self) -> None:
        thread, self._thread = self._thread, None
        if thread is None:
            return
        self._stop.set()
        thread.join(timeout=max(5.0, self.interval * 2))
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass


class PipeEndpoint(WorkerEndpoint):
    """JSON lines on stdin/stdout; worker prints are moved to stderr."""

    def __init__(self) -> None:
        self._out: BinaryIO | None = None
        self._lock = threading.Lock()
        self._saved_stdout: Any = None
        self._stopped = threading.Event()

    def start(self, health_fn: HealthFn, request_shutdown: Callable[[], None],
              message_fn: MessageFn | None = None) -> None:
        disp = _Dispatcher(health_fn, request_shutdown, message_fn)
        try:
            sys.stdout.flush()
        except (OSError, ValueError):
            pass
        proto_fd = os.dup(1)
        os.dup2(2, 1)
        self._saved_stdout = sys.stdout
        sys.stdout = sys.stderr
        self._out = os.fdopen(proto_fd, "wb", buffering=0)
        self._stopped.clear()
        # Read the fd behind sys.stdin.buffer directly: a daemon thread blocked
        # inside BufferedReader holds its lock and aborts interpreter shutdown.
        stdin_fd = sys.stdin.buffer.fileno()

        def write(data: bytes) -> None:
            with self._lock:
                if self._out is not None:
                    self._out.write(data)
                    self._out.flush()

        def loop() -> None:
            pending = b""
            try:
                while True:
                    chunk = os.read(stdin_fd, 65536)
                    if not chunk:
                        break
                    pending += chunk
                    while b"\n" in pending:
                        line, pending = pending.split(b"\n", 1)
                        disp.handle_line(line + b"\n", write)
                if pending:
                    disp.handle_line(pending, write)
            except (OSError, ValueError) as exc:
                logger.debug("pipe read ended: %s", exc)
            if not self._stopped.is_set():
                request_shutdown()

        threading.Thread(target=loop, name="hearthphoenix-pipe", daemon=True).start()

    def stop(self) -> None:
        with self._lock:
            out, self._out = self._out, None
        if out is None:
            return
        self._stopped.set()
        out.close()
        if self._saved_stdout is not None:
            sys.stdout = self._saved_stdout
            self._saved_stdout = None


DEFAULT_TRANSPORT = "rest"
DEFAULT_HEARTBEAT_INTERVAL = 1.0


def _port_setting(env: Mapping[str, str], key: str, default: int | None) -> int | None:
    """Port from *env[key]*; unset gives *default*; unusable warns and gives *default*."""
    raw = env.get(key)
    if raw is None or raw == "":
        return default
    try:
        port = int(raw)
    except (TypeError, ValueError):
        port = -1
    if 0 <= port <= 65535:
        return port
    logger.warning("%s=%r is not a port number; using %s", key, raw,
                   default if default is not None else "a Unix socket")
    return default


def _url_endpoint(url: str) -> "HttpEndpoint":
    """HttpEndpoint for HEARTH_PHOENIX_HTTP_BACKEND_URL; a bad port warns."""
    parsed = urlparse(url)
    try:
        port = parsed.port
    except ValueError:
        logger.warning("HEARTH_PHOENIX_HTTP_BACKEND_URL=%r has no usable port; "
                       "using %d", url, DEFAULT_PORT)
        port = None
    return HttpEndpoint(parsed.hostname or "127.0.0.1", port or DEFAULT_PORT)


def _socket_endpoint(env: Mapping[str, str], name: str) -> "SocketEndpoint":
    """Socket endpoint from env; with no usable path or port, a default Unix socket."""
    path = env.get("HEARTH_PHOENIX_SOCKET_PATH")
    if path:
        return SocketEndpoint(path=path)
    port = _port_setting(env, "HEARTH_PHOENIX_SOCKET_PORT", None)
    if port is not None:
        return SocketEndpoint(host=env.get("HEARTH_PHOENIX_SOCKET_HOST", "127.0.0.1"),
                              port=port)
    path = default_socket_path()
    logger.warning("transport %r: HEARTH_PHOENIX_SOCKET_PATH and "
                   "HEARTH_PHOENIX_SOCKET_PORT are not set; using Unix socket %s",
                   name, path)
    return SocketEndpoint(path=path)


def _file_endpoint(env: Mapping[str, str]) -> "FileEndpoint":
    """File endpoint from env; a missing heartbeat path or bad interval warns and defaults."""
    path = env.get("HEARTH_PHOENIX_HEARTBEAT_PATH")
    if not path:
        path = str(runtime_base() / f"worker-{os.getpid()}.heartbeat.json")
        logger.warning("transport 'file': HEARTH_PHOENIX_HEARTBEAT_PATH is not set; "
                       "using %s", path)
    interval = number_setting("HEARTH_PHOENIX_HEARTBEAT_INTERVAL",
                              env.get("HEARTH_PHOENIX_HEARTBEAT_INTERVAL") or None,
                              DEFAULT_HEARTBEAT_INTERVAL, minimum=0.0, allow_equal=False)
    return FileEndpoint(path, interval)


def endpoint_from_env(env: Mapping[str, str] | None = None) -> WorkerEndpoint:
    """Build the endpoint selected by ``HEARTH_PHOENIX_TRANSPORT`` (default rest).

    Never raises for configuration (spec 5.2.18, F17): an unknown transport
    name uses rest; a socket transport with neither path nor port uses the
    Unix socket ``${XDG_RUNTIME_DIR:-/tmp}/hearthphoenix-<uid>/worker-<pid>.sock``;
    the file transport without a heartbeat path uses
    ``worker-<pid>.heartbeat.json`` in that directory; an unusable port or
    interval uses its default. Each repair logs one WARNING naming the
    setting and the value used.
    """
    env = os.environ if env is None else env
    name = env.get("HEARTH_PHOENIX_TRANSPORT") or DEFAULT_TRANSPORT
    if name not in ACCEPTED_TRANSPORTS:
        logger.warning("HEARTH_PHOENIX_TRANSPORT=%r is not one of %s; using %r",
                       name, ", ".join(ACCEPTED_TRANSPORTS), DEFAULT_TRANSPORT)
        name = DEFAULT_TRANSPORT
    if name == "rest":
        return HttpEndpoint("127.0.0.1",
                            _port_setting(env, "HEARTH_PHOENIX_REST_PORT", DEFAULT_PORT))
    if name == "http_adapter":
        url = env.get("HEARTH_PHOENIX_HTTP_BACKEND_URL")
        if url:
            return _url_endpoint(url)
        return HttpEndpoint(env.get("HEARTH_PHOENIX_HTTP_HOST", "127.0.0.1"),
                            _port_setting(env, "HEARTH_PHOENIX_HTTP_PORT", DEFAULT_PORT))
    if name in ("socket", "socket_adapter"):
        return _socket_endpoint(env, name)
    if name == "file":
        return _file_endpoint(env)
    if name in ("pipe", "pipe_adapter"):
        return PipeEndpoint()
    return NullEndpoint()  # cli, cli_adapter
