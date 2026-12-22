#!/usr/bin/env python3
"""Pattern 4: Wrapping an External Daemon with Interface Translation.

The wrapper starts a small echo daemon (standing in for a third-party
binary that speaks JSON lines over a Unix socket) and exposes it through
an HTTP frontend. It shows reading status as a dict and toggling a
frontend at runtime. Directions use the InterfaceDirection enum.

Run:
    python examples/daemon_wrapper_example.py
"""

from __future__ import annotations

import json
import logging
import os
import sys
import shutil
import tempfile
import time
import urllib.request

from hearthphoenix import InterfaceDirection, Supervisor
from hearthphoenix.wrappers.adapters import HttpAdapter, SocketAdapter

logger = logging.getLogger("daemon_wrapper_demo")

# A pretend external daemon: JSON lines over a Unix socket, path in argv[1].
ECHO_DAEMON = r"""
import json, os, socket, sys, threading
path = sys.argv[1]
if os.path.exists(path):
    os.unlink(path)
srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
srv.bind(path)
srv.listen(8)

def serve(conn):
    with conn, conn.makefile("rb") as rf:
        for line in rf:
            msg = json.loads(line)
            if msg.get("action") == "health":
                out = {"status": "healthy"}
            else:
                out = {"action": msg.get("action"), "payload": msg.get("payload", {})}
            conn.sendall((json.dumps(out) + "\n").encode())

while True:
    c, _ = srv.accept()
    threading.Thread(target=serve, args=(c,), daemon=True).start()
"""


def main() -> int:
    sock_path = os.path.join(tempfile.mkdtemp(prefix="hp_demo_"), "daemon.sock")
    backend = SocketAdapter("backend", socket_path=sock_path,
                            direction=InterfaceDirection.BACKEND)
    http = HttpAdapter("http", port=0, direction=InterfaceDirection.FRONTEND)
    wrapper, report = Supervisor.wrap_daemon(
        [sys.executable, "-c", ECHO_DAEMON, sock_path],
        backend=backend, frontends=[http], health_interval=60.0,
    )
    print(f"Guarantee level: {report.guarantee_level.name}")
    ok = False
    try:
        wrapper.start()
        # The daemon may still be binding its socket; wait for backend health.
        deadline = time.monotonic() + 10.0
        while True:
            status = wrapper.status()
            bh = status["backend_health"]
            if (bh and bh["status"] == "healthy") or time.monotonic() > deadline:
                break
            time.sleep(0.1)
        print(f"Status: state={status['state']} daemon_status={status['daemon_status']}")
        bh = status["backend_health"]
        print(f"Backend health: {bh['status'] if bh else None}")
        for name, fstatus in status["frontends"].items():
            print(f"Frontend {name!r}: enabled={fstatus['enabled']}")

        body = json.dumps({"action": "ping", "payload": {"hello": "world"}}).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{http.port}/invoke", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            reply = json.loads(resp.read())
        print(f"Invoke via HTTP: {reply}")

        wrapper.toggle_frontend("http", enabled=False)
        disabled = wrapper.status()["frontends"]["http"]["enabled"]
        print(f"HTTP frontend enabled after toggle off: {disabled}")
        wrapper.toggle_frontend("http", enabled=True)
        enabled = wrapper.status()["frontends"]["http"]["enabled"]
        print(f"HTTP frontend enabled after toggle on: {enabled}")
        ok = (reply.get("payload") == {"hello": "world"} and disabled is False
              and enabled is True)
    finally:
        wrapper.stop()
        # The socket may already be gone; remove the whole temp dir either way.
        shutil.rmtree(os.path.dirname(sock_path), ignore_errors=True)
    print("Demo complete." if ok else "Unexpected demo outcome.")
    return 0 if ok else 1


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    sys.exit(main())
