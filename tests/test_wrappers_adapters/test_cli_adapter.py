"""Unit tests for CliAdapter."""

import json
import sys

import pytest

from hearthphoenix.health import HealthStatus
from hearthphoenix.wrappers.adapters import CliAdapter
from hearthphoenix.wrappers.protocol import InterfaceDirection, Message


class TestCliAdapter:
    def test_configure(self):
        adapter = CliAdapter("test", cmd=[sys.executable, "-c", "pass"])
        cfg = adapter.configure()
        assert cfg["HEARTH_PHOENIX_TRANSPORT"] == "cli_adapter"

    def test_direction(self):
        a = CliAdapter("a", direction=InterfaceDirection.BACKEND)
        assert a.direction == InterfaceDirection.BACKEND

    def test_supports_passthrough(self):
        a = CliAdapter("a")
        assert a.supports_passthrough is True

    def test_backend_send_echo(self):
        script = (
            "import json, sys; "
            "data = json.load(sys.stdin); "
            "json.dump({'action': data['action'], 'payload': data['payload']}, sys.stdout)"
        )
        adapter = CliAdapter("be", cmd=[sys.executable, "-c", script], direction=InterfaceDirection.BACKEND)
        resp = adapter.send(Message(action="ping", payload={"data": "hello"}), timeout=5.0)
        assert resp.action == "ping"
        assert resp.payload == {"data": "hello"}

    def test_backend_send_invalid_json(self):
        adapter = CliAdapter("be", cmd=[sys.executable, "-c", "print('not json')"], direction=InterfaceDirection.BACKEND)
        resp = adapter.send(Message(action="ping"), timeout=5.0)
        assert resp.action == "error"
        assert resp.payload["reason"] == "invalid_json_response"

    def test_backend_send_timeout(self):
        adapter = CliAdapter("be", cmd=[sys.executable, "-c", "import time; time.sleep(10)"], direction=InterfaceDirection.BACKEND)
        resp = adapter.send(Message(action="ping"), timeout=0.5)
        assert resp.action == "error"
        assert resp.payload["reason"] == "timeout"

    def test_health_check(self):
        script = "import sys; sys.exit(0)"
        adapter = CliAdapter("be", cmd=[sys.executable, "-c", script], direction=InterfaceDirection.BACKEND)
        health = adapter.health_check(timeout=5.0)
        assert health.status == HealthStatus.HEALTHY

    def test_health_check_fails(self):
        script = "import sys; sys.exit(1)"
        adapter = CliAdapter("be", cmd=[sys.executable, "-c", script], direction=InterfaceDirection.BACKEND)
        health = adapter.health_check(timeout=5.0)
        assert health.status == HealthStatus.UNHEALTHY

    def test_is_connected(self):
        adapter = CliAdapter("a")
        assert adapter.is_connected() is True
        adapter.stop()
        assert adapter.is_connected() is False

    def test_default_is_backend(self):
        assert CliAdapter("a").direction == InterfaceDirection.BACKEND

    @pytest.mark.parametrize("d", [InterfaceDirection.FRONTEND, InterfaceDirection.BIDIRECTIONAL, "frontend", "bidirectional"])
    def test_non_backend_rejected(self, d):
        # spec 5.2.18 (F17): warns and uses BACKEND instead of raising.
        assert CliAdapter("fe", direction=d).direction == InterfaceDirection.BACKEND
