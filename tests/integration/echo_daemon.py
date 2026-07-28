"""Echo daemon script for integration tests.

Listens on a Unix socket (or TCP) and echoes back JSON-line messages.
"""

import json
import os
import socket
import sys
import tempfile
import time
import uuid


def _run_socket_daemon() -> None:
    """Run a simple echo daemon over a Unix socket or TCP."""
    use_unix = hasattr(socket, "AF_UNIX")
    socket_path = os.environ.get("HEARTH_PHOENIX_SOCKET_PATH", "")
    port_str = os.environ.get("HEARTH_PHOENIX_SOCKET_PORT", "")

    if use_unix and socket_path:
        if os.path.exists(socket_path):
            os.unlink(socket_path)
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.bind(socket_path)
    else:
        host = os.environ.get("HEARTH_PHOENIX_SOCKET_HOST", "127.0.0.1")
        port = int(port_str) if port_str else 9877
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((host, port))

    s.listen(5)
    s.settimeout(1.0)

    # Write a heartbeat file if configured
    heartbeat_path = os.environ.get("HEARTH_PHOENIX_HEARTBEAT_PATH", "")
    if heartbeat_path:
        _write_heartbeat(heartbeat_path)

    running = True
    while running:
        try:
            conn, addr = s.accept()
        except socket.timeout:
            if heartbeat_path:
                _write_heartbeat(heartbeat_path)
            continue
        except Exception:
            break

        try:
            data = conn.recv(65536)
            if data:
                msg = json.loads(data.decode("utf-8"))
                action = msg.get("action", "")
                if action == "shutdown":
                    running = False
                    conn.sendall(json.dumps({"status": "shutting_down"}).encode("utf-8") + b"\n")
                elif action == "health":
                    conn.sendall(json.dumps({"status": "healthy"}).encode("utf-8") + b"\n")
                else:
                    # Echo the message back
                    response = {"action": action, "payload": msg.get("payload", {}), "status": "echoed"}
                    conn.sendall(json.dumps(response).encode("utf-8") + b"\n")
        except Exception:
            pass
        finally:
            try:
                conn.close()
            except Exception:
                pass

    s.close()
    if use_unix and socket_path and os.path.exists(socket_path):
        os.unlink(socket_path)


def _write_heartbeat(path: str) -> None:
    try:
        with open(path, "w") as f:
            json.dump({"status": "healthy", "pid": os.getpid(), "timestamp": time.time()}, f)
    except Exception:
        pass


def _run_http_daemon() -> None:
    """Run an HTTP echo daemon for HTTP backend tests."""
    from http.server import HTTPServer, BaseHTTPRequestHandler
    import json

    class EchoHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/health":
                self._json(200, {"status": "healthy"})
            else:
                self._json(404, {"error": "not_found"})

        def do_POST(self):
            if self.path == "/invoke":
                length = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(length) if length > 0 else b"{}"
                data = json.loads(body.decode("utf-8"))
                self._json(200, {"action": data.get("action", "invoke"), "payload": data.get("payload", {}), "status": "echoed"})
            else:
                self._json(404, {"error": "not_found"})

        def _json(self, status: int, data: dict) -> None:
            body = json.dumps(data).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            pass

    port = int(os.environ.get("HEARTH_PHOENIX_HTTP_PORT", "9878"))
    server = HTTPServer(("127.0.0.1", port), EchoHandler)
    server.serve_forever()


if __name__ == "__main__":
    mode = os.environ.get("HEARTH_PHOENIX_DAEMON_MODE", "socket")
    if mode == "http":
        _run_http_daemon()
    else:
        _run_socket_daemon()
