"""Unit tests for PipeAdapter."""

import json
import subprocess
import sys
import time

import pytest

from hearthphoenix.health import HealthStatus
from hearthphoenix.wrappers.adapters import PipeAdapter
from hearthphoenix.wrappers.protocol import InterfaceDirection, Message


class TestPipeAdapter:
    def test_configure(self):
        adapter = PipeAdapter("test")
        cfg = adapter.configure()
        assert cfg["HEARTH_PHOENIX_TRANSPORT"] == "pipe_adapter"

    def test_direction(self):
        a = PipeAdapter("a", direction=InterfaceDirection.BACKEND)
        assert a.direction == InterfaceDirection.BACKEND

    def test_supports_passthrough(self):
        a = PipeAdapter("a")
        assert a.supports_passthrough is True

    def test_backend_send_echo(self):
        script = (
            "import sys, json\n"
            "for line in sys.stdin:\n"
            "    data = json.loads(line)\n"
            "    sys.stdout.write(json.dumps({'action': data['action'], 'payload': data['payload']}) + '\\n')\n"
            "    sys.stdout.flush()\n"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", script],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        adapter = PipeAdapter("be", direction=InterfaceDirection.BACKEND)
        adapter.set_process(proc)
        try:
            resp = adapter.send(Message(action="ping", payload={"data": "hello"}), timeout=5.0)
            assert resp.action == "ping"
            assert resp.payload == {"data": "hello"}
        finally:
            adapter.stop()
            proc.kill()
            proc.wait()

    def test_backend_health_check(self):
        script = (
            "import sys, json\n"
            "for line in sys.stdin:\n"
            "    data = json.loads(line)\n"
            "    if data['action'] == 'health':\n"
            "        sys.stdout.write(json.dumps({'status': 'healthy'}) + '\\n')\n"
            "    else:\n"
            "        sys.stdout.write(json.dumps({'action': data['action'], 'payload': data['payload']}) + '\\n')\n"
            "    sys.stdout.flush()\n"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", script],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        adapter = PipeAdapter("be", direction=InterfaceDirection.BACKEND)
        adapter.set_process(proc)
        try:
            health = adapter.health_check(timeout=5.0)
            # health_check returns the result of _send_recv, which parses the JSON response as a Message
            assert health.status == HealthStatus.HEALTHY
        finally:
            adapter.stop()
            proc.kill()
            proc.wait()

    def test_send_without_proc(self):
        adapter = PipeAdapter("be", direction=InterfaceDirection.BACKEND)
        resp = adapter.send(Message(action="ping"), timeout=1.0)
        assert resp.action == "error"
        assert resp.payload["reason"] == "pipe_not_open"

    def test_frontend_start_stop(self):
        import io
        adapter = PipeAdapter("fe", direction=InterfaceDirection.FRONTEND,
                              in_stream=io.BytesIO(b""), out_stream=io.BytesIO())
        adapter.start()
        assert adapter.is_connected()
        adapter.stop()
        assert not adapter.is_connected()

    def test_default_is_backend(self):
        assert PipeAdapter("a").direction == InterfaceDirection.BACKEND
