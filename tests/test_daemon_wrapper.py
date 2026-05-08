"""Unit tests for DaemonWrapper."""

import time
from unittest.mock import MagicMock

import pytest

from hearthphoenix.health import HealthResult, HealthStatus
from hearthphoenix.wrappers import DaemonWrapper
from hearthphoenix.wrappers.protocol import InterfaceDirection, Message


class FakeAdapter:
    def __init__(self, name, direction=InterfaceDirection.BIDIRECTIONAL):
        self.name = name
        self._direction = direction
        self.started = False
        self.stopped = False
        self._connected = False
        self._handler = None

    def configure(self):
        return {}

    def start(self):
        self.started = True
        self._connected = True

    def stop(self):
        self.stopped = True
        self._connected = False

    def send(self, message, timeout=30.0):
        return Message(action="echo", payload=message.payload)

    def health_check(self, timeout):
        return HealthResult(status=HealthStatus.HEALTHY, message="ok")

    def is_connected(self):
        return self._connected

    @property
    def direction(self):
        return self._direction

    @property
    def supports_passthrough(self):
        return True

    def set_request_handler(self, handler):
        self._handler = handler


class TestDaemonWrapper:
    def test_start_stop(self):
        backend = FakeAdapter("backend", InterfaceDirection.BACKEND)
        fe = FakeAdapter("fe1", InterfaceDirection.FRONTEND)
        wrapper = DaemonWrapper(daemon_cmd=["sleep", "10"], backend=backend, frontends=[fe])
        wrapper.start()
        assert wrapper.state == "running"
        assert backend.started
        assert fe.started
        wrapper.stop()
        assert wrapper.state == "cold"
        assert backend.stopped
        assert fe.stopped

    def test_status(self):
        backend = FakeAdapter("backend", InterfaceDirection.BACKEND)
        fe = FakeAdapter("fe1", InterfaceDirection.FRONTEND)
        wrapper = DaemonWrapper(daemon_cmd=[], backend=backend, frontends=[fe])
        wrapper.start()
        status = wrapper.status()
        assert status["state"] == "running"
        assert status["started"] is True
        assert status["backend_health"]["status"] == "healthy"
        assert "fe1" in status["frontends"]
        wrapper.stop()

    def test_toggle_frontend(self):
        backend = FakeAdapter("backend", InterfaceDirection.BACKEND)
        fe1 = FakeAdapter("fe1", InterfaceDirection.FRONTEND)
        fe2 = FakeAdapter("fe2", InterfaceDirection.FRONTEND)
        wrapper = DaemonWrapper(daemon_cmd=[], backend=backend, frontends=[fe1, fe2])
        wrapper.start()
        assert fe1.is_connected()
        assert fe2.is_connected()
        wrapper.toggle_frontend("fe1", enabled=False)
        assert not fe1.is_connected()
        assert fe2.is_connected()
        wrapper.toggle_frontend("fe1", enabled=True)
        assert fe1.is_connected()
        wrapper.stop()

    def test_toggle_unknown_raises(self):
        backend = FakeAdapter("backend", InterfaceDirection.BACKEND)
        wrapper = DaemonWrapper(daemon_cmd=[], backend=backend, frontends=[])
        with pytest.raises(KeyError):
            wrapper.toggle_frontend("nope", enabled=True)

    def test_custom_health_check(self):
        backend = FakeAdapter("backend", InterfaceDirection.BACKEND)
        wrapper = DaemonWrapper(
            daemon_cmd=[],
            backend=backend,
            frontends=[],
            health_check=lambda: HealthResult(status=HealthStatus.DEGRADED, message="custom"),
        )
        wrapper.start()
        status = wrapper.status()
        assert status["backend_health"]["status"] == "degraded"
        assert status["backend_health"]["message"] == "custom"
        wrapper.stop()

    def test_file_monitor_in_status(self, tmp_path):
        from hearthphoenix.wrappers.health_monitor import FileHealthMonitor
        path = tmp_path / "hb.json"
        path.write_text('{"status": "ok"}')
        backend = FakeAdapter("backend", InterfaceDirection.BACKEND)
        monitor = FileHealthMonitor(str(path), stale_timeout=30.0)
        wrapper = DaemonWrapper(daemon_cmd=[], backend=backend, frontends=[], file_monitor=monitor)
        wrapper.start()
        status = wrapper.status()
        assert status["file_monitor"]["status"] == "healthy"
        wrapper.stop()

    def test_stop_before_start(self):
        backend = FakeAdapter("backend", InterfaceDirection.BACKEND)
        fe = FakeAdapter("fe1", InterfaceDirection.FRONTEND)
        wrapper = DaemonWrapper(daemon_cmd=[], backend=backend, frontends=[fe])
        # Should not raise
        wrapper.stop()
        assert wrapper.state == "cold"
