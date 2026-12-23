"""Tests for HttpAdapter threaded per-instance server and frontend health (spec D3, D4)."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
from http.server import ThreadingHTTPServer
from urllib.request import Request, urlopen

import pytest

from hearthphoenix.wrappers.adapters.http_adapter import HttpAdapter, _RequestHandler
from hearthphoenix.wrappers.protocol import InterfaceDirection, Message


def _frontend(name: str, handler=None, backend_url: str | None = None) -> HttpAdapter:
    a = HttpAdapter(name, port=0, backend_url=backend_url, direction=InterfaceDirection.FRONTEND)
    if handler is not None:
        a.set_request_handler(handler)
    a.start()
    return a


def _post(port: int, data: dict, timeout: float = 5.0) -> dict:
    req = Request(f"http://127.0.0.1:{port}/invoke", data=json.dumps(data).encode(), method="POST")
    req.add_header("Content-Type", "application/json")
    with urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def _get(port: int, path: str, timeout: float = 5.0) -> tuple[int, dict]:
    try:
        with urlopen(f"http://127.0.0.1:{port}{path}", timeout=timeout) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def _echo(tag: str):
    return lambda m: Message(action="response", payload={"handled_by": tag})


def test_two_frontends_isolated():
    a = _frontend("A", _echo("A"))
    b = _frontend("B", _echo("B"))
    try:
        assert a.port != b.port and a.port != 0
        assert _post(a.port, {"payload": {}})["payload"] == {"handled_by": "A"}
        assert _post(b.port, {"payload": {}})["payload"] == {"handled_by": "B"}
        assert _post(a.port, {"payload": {}})["payload"] == {"handled_by": "A"}
    finally:
        a.stop()
        b.stop()


def test_handler_class_per_instance_and_daemon_threads():
    a = _frontend("A")
    b = _frontend("B")
    try:
        assert isinstance(a._server, ThreadingHTTPServer)
        assert a._server.daemon_threads is True
        ha, hb = a._server.RequestHandlerClass, b._server.RequestHandlerClass
        assert ha is not hb
        assert issubclass(ha, _RequestHandler) and ha.adapter is a and hb.adapter is b
        assert not hasattr(_RequestHandler, "adapter") or getattr(_RequestHandler, "adapter", None) is None
    finally:
        a.stop()
        b.stop()


def test_slow_request_does_not_block_concurrent():
    release = threading.Event()

    def handler(m: Message) -> Message:
        if m.payload.get("slow"):
            release.wait(10)
        return Message(action="response", payload={"slow": bool(m.payload.get("slow"))})

    a = _frontend("A", handler)
    result: dict = {}
    t = threading.Thread(target=lambda: result.update(_post(a.port, {"payload": {"slow": True}}, 15)))
    try:
        t.start()
        time.sleep(0.2)
        start = time.monotonic()
        fast = _post(a.port, {"payload": {}}, 3)
        assert fast["payload"] == {"slow": False}
        assert time.monotonic() - start < 2.0
        assert t.is_alive()
    finally:
        release.set()
        t.join(15)
        a.stop()
    assert result["payload"] == {"slow": True}


def test_health_without_backend_url():
    a = _frontend("A")
    try:
        assert _get(a.port, "/health") == (200, {"status": "healthy", "message": "frontend running"})
    finally:
        a.stop()


def test_health_with_backend_url_reports_backend():
    backend = _frontend("back")
    front = _frontend("front", backend_url=f"http://127.0.0.1:{backend.port}")
    try:
        status, body = _get(front.port, "/health")
        assert status == 200 and body["status"] == "healthy"
        assert body["message"] == "HTTP backend healthy"
        backend.stop()
        status, body = _get(front.port, "/health")
        assert status == 503 and body["status"] == "unhealthy"
    finally:
        backend.stop()
        front.stop()


def test_unknown_path_404():
    a = _frontend("A")
    try:
        assert _get(a.port, "/nope")[0] == 404
    finally:
        a.stop()


def test_stop_releases_port():
    a = _frontend("A")
    port = a.port
    a.stop()
    b = HttpAdapter("B", port=port, direction=InterfaceDirection.FRONTEND)
    b.start()
    b.stop()
