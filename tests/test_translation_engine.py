"""Unit tests for TranslationEngine and MessageTranslator."""

import json

import pytest

from hearthphoenix.wrappers.protocol import Message
from hearthphoenix.wrappers.translation_engine import (
    MAX_MESSAGE_SIZE,
    MessageTranslator,
    TranslationEngine,
    _build_default_translator,
    _estimate_message_size,
)


class FakeAdapter:
    def __init__(self, name, protocol):
        self.name = name
        self._protocol = protocol
        self.supports_passthrough = True

    def send(self, message, timeout=30.0):
        # Echo back
        return Message(action=message.action, payload=message.payload)

    @property
    def direction(self):
        from hearthphoenix.wrappers.protocol import InterfaceDirection
        return InterfaceDirection.BIDIRECTIONAL


class TestMessageTranslator:
    def test_socket_roundtrip(self):
        t = _build_default_translator()
        m = Message(action="ping", payload={"data": 1})
        raw = t.from_message("socket", m)
        assert isinstance(raw, bytes)
        restored = t.to_message("socket", raw)
        assert restored.action == "ping"
        assert restored.payload == {"data": 1}

    def test_http_roundtrip(self):
        t = _build_default_translator()
        m = Message(action="invoke", payload={"key": "val"})
        raw = t.from_message("http", m)
        assert raw == {"action": "invoke", "payload": {"key": "val"}}
        restored = t.to_message("http", raw)
        assert restored.action == "invoke"

    def test_cli_roundtrip(self):
        t = _build_default_translator()
        m = Message(action="run", payload={"args": ["a"]})
        raw = t.from_message("cli", m)
        assert isinstance(raw, str)
        restored = t.to_message("cli", raw)
        assert restored.action == "run"

    def test_pipe_roundtrip(self):
        t = _build_default_translator()
        m = Message(action="exec", payload={"cmd": "ls"})
        raw = t.from_message("pipe", m)
        assert isinstance(raw, bytes)
        restored = t.to_message("pipe", raw)
        assert restored.action == "exec"

    def test_unsupported_type_raises(self):
        t = MessageTranslator()
        with pytest.raises(ValueError):
            t.to_message("socket", Message(action="x"))


class TestTranslationEngine:
    def test_passthrough_same_protocol(self):
        backend = FakeAdapter("backend", "socket")
        frontend = FakeAdapter("frontend", "socket")
        engine = TranslationEngine(backend=backend, frontends={"fe": frontend})
        msg = Message(action="ping", payload={"data": "hello"})
        resp = engine.route(frontend, msg)
        assert resp.action == "ping"
        assert resp.payload == {"data": "hello"}

    def test_translation_socket_to_http(self):
        backend = FakeAdapter("backend", "http")
        frontend = FakeAdapter("frontend", "socket")
        engine = TranslationEngine(backend=backend, frontends={"fe": frontend})
        msg = Message(action="invoke", payload={"key": "val"})
        resp = engine.route(frontend, msg)
        assert resp.action == "invoke"
        assert resp.payload == {"key": "val"}

    def test_message_too_large_rejected(self):
        backend = FakeAdapter("backend", "socket")
        frontend = FakeAdapter("frontend", "socket")
        engine = TranslationEngine(backend=backend, frontends={"fe": frontend})
        big_payload = {"x": "a" * (MAX_MESSAGE_SIZE + 100)}
        msg = Message(action="big", payload=big_payload)
        resp = engine.route(frontend, msg)
        assert resp.action == "error"
        assert resp.payload["reason"] == "message_too_large"

    def test_backend_error_propagated(self):
        class ErrorSocketBackend(FakeAdapter):
            def send(self, message, timeout=30.0):
                return Message(action="error", payload={"reason": "boom"})

        class HttpFakeAdapter(FakeAdapter):
            pass

        backend = ErrorSocketBackend("backend", "socket")
        frontend = HttpFakeAdapter("frontend", "http")
        engine = TranslationEngine(backend=backend, frontends={"fe": frontend})
        msg = Message(action="ping", payload={})
        resp = engine.route(frontend, msg)
        assert resp.action == "error"
        assert resp.payload["reason"] == "boom"

    def test_unregistered_pair_forwards_canonical_message(self):
        # Structural protocol translation is proposed-but-unimplemented. Until a
        # transform is registered for a (src, backend) pair, the canonical
        # Message is forwarded unchanged — not treated as an error.
        class UnknownAdapter(FakeAdapter):
            pass

        backend = UnknownAdapter("backend", "other")
        frontend = UnknownAdapter("frontend", "other")
        # Disable passthrough so the translated path (not passthrough) is taken.
        frontend.supports_passthrough = False
        engine = TranslationEngine(backend=backend, frontends={"fe": frontend})
        msg = Message(action="ping", payload={"x": 1})
        resp = engine.route(frontend, msg)
        # FakeAdapter.send echoes; identity translation means the request reaches
        # the backend unchanged.
        assert resp.action == "ping"
        assert resp.payload == {"x": 1}

    def test_registered_transform_is_applied(self):
        # When a structural transform IS registered for the (src, backend) pair,
        # route() applies it before forwarding to the backend. Adapter type is
        # derived from the class name, so these names map to "http"/"socket".
        class HttpFrontend(FakeAdapter):
            pass

        class SocketBackend(FakeAdapter):
            pass

        backend = SocketBackend("backend", "socket")
        frontend = HttpFrontend("frontend", "http")
        translator = MessageTranslator()
        translator.register_transform(
            "http", "socket",
            lambda m: Message(action="mapped", payload=m.payload),
        )
        engine = TranslationEngine(
            backend=backend, frontends={"fe": frontend}, translator=translator
        )
        resp = engine.route(frontend, Message(action="ping", payload={"x": 1}))
        assert resp.action == "mapped"
        assert resp.payload == {"x": 1}

    def test_estimate_message_size(self):
        m = Message(action="a", payload={"b": "c"})
        size = _estimate_message_size(m)
        assert size == len(json.dumps({"action": m.action, "payload": m.payload}).encode("utf-8"))
