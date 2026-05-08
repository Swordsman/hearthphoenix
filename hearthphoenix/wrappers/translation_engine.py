"""TranslationEngine and MessageTranslator — route & translate messages."""

from __future__ import annotations

import json
import logging
from typing import Any

from ..health import HealthResult, HealthStatus
from .protocol import InterfaceDirection, Message

logger = logging.getLogger(__name__)

# Default maximum message size (1 MB)
MAX_MESSAGE_SIZE = 1_048_576


# ── MessageTranslator ─────────────────────────────────────────────────


class MessageTranslator:
    """Converts between canonical Message objects and wire formats.

    Each adapter type registers its serialization/deserialization functions.
    The translator is used by TranslationEngine when the frontend and backend
    use different protocols (i.e., not in passthrough mode).
    """

    def __init__(self) -> None:
        self._to_message_registry: dict[str, Any] = {}
        self._from_message_registry: dict[str, Any] = {}

    def register(
        self,
        adapter_type: str,
        *,
        to_message: Any,
        from_message: Any,
    ) -> None:
        """Register conversion functions for an adapter type.

        Args:
            adapter_type: e.g. "socket", "http", "cli", "pipe".
            to_message: Callable(raw_bytes) -> Message.
            from_message: Callable(Message) -> raw_bytes.
        """
        self._to_message_registry[adapter_type] = to_message
        self._from_message_registry[adapter_type] = from_message

    def to_message(self, adapter_type: str, raw_data: Any) -> Message:
        """Convert wire-format data to a canonical Message."""
        converter = self._to_message_registry.get(adapter_type)
        if converter is None:
            raise ValueError(f"No converter registered for adapter type: {adapter_type}")
        return converter(raw_data)

    def from_message(self, adapter_type: str, message: Message) -> Any:
        """Convert a canonical Message to wire-format data."""
        converter = self._from_message_registry.get(adapter_type)
        if converter is None:
            raise ValueError(f"No converter registered for adapter type: {adapter_type}")
        return converter(message)


def _detect_adapter_type(adapter: Any) -> str:
    """Return a short type string for an adapter instance."""
    class_name = type(adapter).__name__.lower()
    if "socket" in class_name:
        return "socket"
    if "http" in class_name:
        return "http"
    if "cli" in class_name:
        return "cli"
    if "pipe" in class_name:
        return "pipe"
    return class_name


# ── Default conversion functions ──────────────────────────────────────


def _socket_to_message(raw: bytes | dict[str, Any]) -> Message:
    if isinstance(raw, dict):
        return Message(
            action=raw.get("action", ""),
            payload=raw.get("payload", {}),
            metadata=raw.get("metadata", {}),
        )
    data = json.loads(raw.decode("utf-8"))
    return Message(
        action=data.get("action", ""),
        payload=data.get("payload", {}),
        metadata=data.get("metadata", {}),
    )


def _socket_from_message(message: Message) -> bytes:
    return json.dumps({"action": message.action, "payload": message.payload}).encode("utf-8")


def _http_to_message(raw: dict[str, Any]) -> Message:
    """Convert an HTTP request/response dict to a Message.

    Expected format: {"action": "...", "payload": {...}}
    """
    return Message(
        action=raw.get("action", raw.get("method", "invoke")),
        payload=raw.get("payload", {}),
        metadata=raw.get("metadata", {}),
    )


def _http_from_message(message: Message) -> dict[str, Any]:
    """Convert a Message to an HTTP request/response dict."""
    return {"action": message.action, "payload": message.payload}


# ── TranslationEngine ─────────────────────────────────────────────────


class TranslationEngine:
    """Routes messages from frontend adapters to the backend adapter.

    Detects passthrough compatibility (skip structural transform, NOT raw bytes).
    Enforces 1 MB message-size limit. Handles timeouts and error propagation.
    """

    def __init__(
        self,
        backend: Any,
        frontends: dict[str, Any],
        translator: MessageTranslator | None = None,
    ) -> None:
        self._backend = backend
        self._frontends = frontends
        self._translator = translator or _build_default_translator()

    def route(self, source: Any, message: Message) -> Message:
        """Translate (if needed), forward to backend, translate response back.

        Args:
            source: The frontend adapter that received the message.
            message: The canonical Message from the frontend.

        Returns:
            The response Message from the backend, translated back to the
            frontend's format if needed.
        """
        # Message-size enforcement (1 MB default)
        payload_size = _estimate_message_size(message)
        if payload_size > MAX_MESSAGE_SIZE:
            logger.warning(
                "Message too large: %d bytes (max %d)", payload_size, MAX_MESSAGE_SIZE
            )
            return Message(
                action="error",
                payload={
                    "reason": "message_too_large",
                    "size_bytes": payload_size,
                    "max_bytes": MAX_MESSAGE_SIZE,
                },
                metadata={"source": "translation_engine", "error_code": "MESSAGE_TOO_LARGE"},
            )

        # Determine adapter types
        src_type = _detect_adapter_type(source)
        backend_type = _detect_adapter_type(self._backend)

        # Passthrough detection: same protocol type AND supports_passthrough
        if src_type == backend_type and getattr(source, "supports_passthrough", False):
            return self._passthrough_route(source, message)

        # Translation path
        return self._translated_route(source, message, src_type, backend_type)

    def _passthrough_route(self, source: Any, message: Message) -> Message:
        """Fast path: skip structural transform when protocols match.

        Passthrough still crosses the Message boundary (the adapter
        serializes/deserializes to/from Message), but the MessageTranslator
        structural mapping step is skipped.
        """
        logger.debug("Passthrough route: %s -> %s", source.name, self._backend.name)
        return self._backend.send(message)

    def _translated_route(
        self, source: Any, message: Message, src_type: str, backend_type: str
    ) -> Message:
        """Full translation path: transform, forward, reverse-transform."""
        logger.debug("Translated route: %s -> %s", source.name, self._backend.name)
        try:
            # Transform the message for the backend protocol
            backend_msg = self._translator.from_message(src_type, message)
            # Convert to Message for the backend adapter
            backend_request = self._translator.to_message(backend_type, backend_msg)
        except ValueError as exc:
            return Message(
                action="error",
                payload={"reason": f"translation_error: {exc}"},
                metadata={"source": "translation_engine", "error_code": "TRANSLATION_ERROR"},
            )

        # Forward to backend
        raw_response = self._backend.send(backend_request)

        # Transform response back to frontend format
        try:
            response_raw = self._translator.from_message(backend_type, raw_response)
            response_msg = self._translator.to_message(src_type, response_raw)
        except ValueError as exc:
            return Message(
                action="error",
                payload={"reason": f"response_translation_error: {exc}"},
                metadata={"source": "translation_engine", "error_code": "TRANSLATION_ERROR"},
            )

        return response_msg


def _build_default_translator() -> MessageTranslator:
    """Build a MessageTranslator pre-registered with Socket and HTTP converters."""
    translator = MessageTranslator()

    # Socket
    translator.register("socket", to_message=_socket_to_message, from_message=_socket_from_message)

    # HTTP
    translator.register("http", to_message=_http_to_message, from_message=_http_from_message)

    return translator


def _estimate_message_size(message: Message) -> int:
    """Estimate the byte size of a serialised Message."""
    return len(json.dumps({"action": message.action, "payload": message.payload}).encode("utf-8"))
