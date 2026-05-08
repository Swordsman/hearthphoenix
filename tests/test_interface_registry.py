"""Unit tests for InterfaceRegistry."""

import pytest

from hearthphoenix.wrappers.interface_registry import InterfaceRegistry
from hearthphoenix.wrappers.protocol import InterfaceDirection, Message


class FakeAdapter:
    def __init__(self, name, direction=InterfaceDirection.BIDIRECTIONAL):
        self.name = name
        self._direction = direction
        self.started = False
        self.stopped = False
        self._handler = None

    def configure(self):
        return {}

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def send(self, message, timeout=30.0):
        return Message(action="echo", payload=message.payload)

    def health_check(self, timeout):
        from hearthphoenix.health import HealthResult, HealthStatus
        return HealthResult(status=HealthStatus.HEALTHY, message="ok")

    def is_connected(self):
        return self.started

    @property
    def direction(self):
        return self._direction


class TestInterfaceRegistry:
    def test_register_and_list(self):
        backend = FakeAdapter("backend", InterfaceDirection.BACKEND)
        reg = InterfaceRegistry(backend)
        fe = FakeAdapter("fe1", InterfaceDirection.FRONTEND)
        reg.register(fe)
        assert reg.list_frontends() == {"fe1": True}

    def test_register_duplicate_raises(self):
        backend = FakeAdapter("backend", InterfaceDirection.BACKEND)
        reg = InterfaceRegistry(backend)
        fe = FakeAdapter("fe1", InterfaceDirection.FRONTEND)
        reg.register(fe)
        with pytest.raises(KeyError):
            reg.register(fe)

    def test_enable_disable(self):
        backend = FakeAdapter("backend", InterfaceDirection.BACKEND)
        reg = InterfaceRegistry(backend)
        fe = FakeAdapter("fe1", InterfaceDirection.FRONTEND)
        reg.register(fe)
        reg.disable("fe1")
        assert reg.list_frontends()["fe1"] is False
        assert fe.stopped is True
        reg.enable("fe1")
        assert reg.list_frontends()["fe1"] is True
        assert fe.started is True

    def test_unregister(self):
        backend = FakeAdapter("backend", InterfaceDirection.BACKEND)
        reg = InterfaceRegistry(backend)
        fe = FakeAdapter("fe1", InterfaceDirection.FRONTEND)
        reg.register(fe)
        reg.unregister("fe1")
        assert "fe1" not in reg.list_frontends()
        assert fe.stopped is True

    def test_start_all_starts_backend_then_frontends(self):
        backend = FakeAdapter("backend", InterfaceDirection.BACKEND)
        reg = InterfaceRegistry(backend)
        fe = FakeAdapter("fe1", InterfaceDirection.FRONTEND)
        reg.register(fe)
        reg.start_all()
        assert backend.started is True
        assert fe.started is True

    def test_stop_all_stops_frontends_then_backend(self):
        backend = FakeAdapter("backend", InterfaceDirection.BACKEND)
        reg = InterfaceRegistry(backend)
        fe = FakeAdapter("fe1", InterfaceDirection.FRONTEND)
        reg.register(fe)
        reg.start_all()
        reg.stop_all()
        assert fe.stopped is True
        assert backend.stopped is True

    def test_queue_overflow(self):
        backend = FakeAdapter("backend", InterfaceDirection.BACKEND)
        reg = InterfaceRegistry(backend)
        fe = FakeAdapter("fe1", InterfaceDirection.FRONTEND)
        reg.register(fe, queue_size=2)
        msg = Message(action="test", payload={})
        assert reg.enqueue_request("fe1", msg) is None
        assert reg.enqueue_request("fe1", msg) is None
        err = reg.enqueue_request("fe1", msg)
        assert err is not None
        assert err.action == "error"
        assert err.payload["reason"] == "queue_overflow"

    def test_queue_clear_on_disable(self):
        backend = FakeAdapter("backend", InterfaceDirection.BACKEND)
        reg = InterfaceRegistry(backend)
        fe = FakeAdapter("fe1", InterfaceDirection.FRONTEND)
        reg.register(fe, queue_size=2)
        msg = Message(action="test", payload={})
        reg.enqueue_request("fe1", msg)
        reg.disable("fe1")
        assert reg.get_queue("fe1").size == 0
