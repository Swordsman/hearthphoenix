"""Direction coercion (D5), CLI backend-only (D6), pipe frontend loop (D7)."""

from __future__ import annotations

import io
import json
import threading

import pytest

from hearthphoenix.wrappers.adapters import CliAdapter, HttpAdapter, PipeAdapter, SocketAdapter
from hearthphoenix.wrappers.protocol import InterfaceDirection, Message

ALL = [CliAdapter, HttpAdapter, PipeAdapter, SocketAdapter]
VALUES = {
    "frontend": InterfaceDirection.FRONTEND,
    "backend": InterfaceDirection.BACKEND,
    "bidirectional": InterfaceDirection.BIDIRECTIONAL,
}


def _make(cls, direction):
    if cls is PipeAdapter:
        return cls("t", direction=direction, in_stream=io.BytesIO(), out_stream=io.BytesIO())
    return cls("t", direction=direction)


@pytest.mark.parametrize("cls", ALL)
@pytest.mark.parametrize("value", list(VALUES) + list(VALUES.values()))
def test_direction_accepted(cls, value):
    expected = VALUES[value] if isinstance(value, str) else value
    if cls is CliAdapter and expected is not InterfaceDirection.BACKEND:
        # spec 5.2.18 (F17): warns and uses BACKEND instead of raising.
        assert _make(cls, value).direction is InterfaceDirection.BACKEND
        return
    adapter = _make(cls, value)
    assert adapter.direction is expected


@pytest.mark.parametrize("cls", ALL)
@pytest.mark.parametrize("bad", ["FRONTEND", "sideways", "", None, 1, object()])
def test_invalid_direction_raises(cls, bad, caplog):
    """spec 5.2.18 (F17): an invalid direction warns once and uses the
    adapter's default direction instead of raising."""
    import logging
    defaults = {CliAdapter: InterfaceDirection.BACKEND, PipeAdapter: InterfaceDirection.BACKEND,
                HttpAdapter: InterfaceDirection.BIDIRECTIONAL,
                SocketAdapter: InterfaceDirection.BIDIRECTIONAL}
    with caplog.at_level(logging.WARNING, logger="hearthphoenix.wrappers.adapters"):
        adapter = _make(cls, bad)
    assert adapter.direction is defaults[cls]
    warns = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warns) == 1 and repr(bad) in warns[0].getMessage()


def test_fixture_string_direction():
    assert str(SocketAdapter("s", direction="backend").direction) == "InterfaceDirection.BACKEND"


def test_fixture_cli_frontend_rejected(caplog):
    """Contract fixture cli-adapter-frontend (spec 5.2.18): direction backend,
    a warning, no raise."""
    import logging
    with caplog.at_level(logging.WARNING, logger="hearthphoenix.wrappers.adapters"):
        adapter = CliAdapter("c", direction="frontend")
    assert adapter.direction is InterfaceDirection.BACKEND
    assert any("BACKEND only" in r.getMessage() for r in caplog.records)


def test_cli_frontend_path_removed():
    assert not hasattr(CliAdapter, "_frontend_send")


def test_pipe_frontend_answers_each_line_and_ends_on_eof():
    requests = [
        {"action": "echo", "payload": {"n": 1}},
        {"action": "echo", "payload": {"n": 2}},
    ]
    inp = io.BytesIO(b"".join(json.dumps(r).encode() + b"\n" for r in requests))
    out = io.BytesIO()
    seen: list[Message] = []

    def handler(msg: Message) -> Message:
        seen.append(msg)
        return Message(action="reply", payload={"got": msg.payload["n"]})

    adapter = PipeAdapter("fe", direction="frontend", in_stream=inp, out_stream=out)
    adapter.set_request_handler(handler)
    adapter.start()
    thread = adapter._frontend_thread
    assert thread is not None and thread.daemon
    thread.join(timeout=5.0)
    assert not thread.is_alive()
    lines = out.getvalue().decode().splitlines()
    assert [json.loads(line) for line in lines] == [
        {"action": "reply", "payload": {"got": 1}},
        {"action": "reply", "payload": {"got": 2}},
    ]
    assert [m.action for m in seen] == ["echo", "echo"]
    adapter.stop()


def test_pipe_bidirectional_also_runs_frontend_loop():
    inp = io.BytesIO(b'{"action": "a", "payload": {}}\n')
    out = io.BytesIO()
    adapter = PipeAdapter("bi", direction=InterfaceDirection.BIDIRECTIONAL, in_stream=inp, out_stream=out)
    adapter.set_request_handler(lambda m: Message(action="ok", payload={}))
    adapter.start()
    adapter._frontend_thread.join(timeout=5.0)
    assert json.loads(out.getvalue()) == {"action": "ok", "payload": {}}
    adapter.stop()


def test_pipe_backend_start_runs_no_frontend_loop():
    before = threading.active_count()
    adapter = PipeAdapter("be", in_stream=io.BytesIO(b'{"action":"a"}\n'), out_stream=io.BytesIO())
    adapter.start()
    assert adapter._frontend_thread is None
    assert threading.active_count() == before
    adapter.stop()
