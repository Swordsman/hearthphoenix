"""Unit tests for Message dataclass and InterfaceDirection enum."""

from dataclasses import asdict

import pytest

from hearthphoenix.wrappers.protocol import InterfaceDirection, Message


class TestMessage:
    def test_defaults(self):
        m = Message(action="test")
        assert m.action == "test"
        assert m.payload == {}
        assert m.metadata == {}
        assert m.version == 1

    def test_frozen(self):
        m = Message(action="test")
        with pytest.raises(AttributeError):
            m.action = "other"

    def test_full_construction(self):
        m = Message(
            action="invoke",
            payload={"key": "value"},
            metadata={"source": "socket"},
            version=2,
        )
        assert m.payload == {"key": "value"}
        assert m.metadata == {"source": "socket"}
        assert m.version == 2

    def test_serialization_roundtrip(self):
        m = Message(action="ping", payload={"data": 42})
        d = asdict(m)
        assert d["action"] == "ping"
        assert d["payload"] == {"data": 42}
        restored = Message(**d)
        assert restored == m


class TestInterfaceDirection:
    def test_members(self):
        assert InterfaceDirection.FRONTEND.value == "frontend"
        assert InterfaceDirection.BACKEND.value == "backend"
        assert InterfaceDirection.BIDIRECTIONAL.value == "bidirectional"
