"""Tests for I/O contract enforcement inside MessageTranslator.translate() (spec 5.10)."""

from __future__ import annotations

import importlib.util

import pytest

from hearthphoenix.contracts import ContractViolationError
from hearthphoenix.wrappers import io_contracts
from hearthphoenix.wrappers.io_contracts import register_io_contract
from hearthphoenix.wrappers.protocol import Message
from hearthphoenix.wrappers.translation_engine import MessageTranslator

HAS_PISCES = importlib.util.find_spec("pisces") is not None


@pytest.fixture(autouse=True)
def _contracts_on(monkeypatch):
    monkeypatch.delenv("HEARTH_PHOENIX_CONTRACTS", raising=False)


def _rename(msg: Message) -> Message:
    return Message(action="v2/" + msg.action, payload=msg.payload)


def test_inbound_violation_raises_with_context():
    t = MessageTranslator()
    register_io_contract(t, "http", "inbound", lambda m: "id" in m["payload"], name="has-id")
    with pytest.raises(ContractViolationError) as ei:
        t.translate(Message(action="echo", payload={"x": 1}), "http", "socket")
    e = ei.value
    assert (e.adapter, e.direction, e.predicate_name) == ("http", "inbound", "has-id")
    s = str(e)
    for part in ("'http'", "'inbound'", "'has-id'", "'echo'"):
        assert part in s


def test_inbound_runs_before_transform():
    t = MessageTranslator()
    seen = []
    register_io_contract(t, "http", "inbound", lambda m: seen.append(m["action"]) or True)
    t.register_transform("http", "socket", _rename)
    t.translate(Message(action="echo"), "http", "socket")
    assert seen == ["echo"]  # saw pre-transform message


def test_inbound_violation_stops_transform():
    t = MessageTranslator()
    calls = []
    t.register_transform("http", "socket", lambda m: calls.append(m) or m)
    register_io_contract(t, "http", "inbound", lambda m: False, name="never")
    with pytest.raises(ContractViolationError):
        t.translate(Message(action="echo"), "http", "socket")
    assert calls == []


def test_outbound_runs_after_transform_and_raises():
    t = MessageTranslator()
    seen = []
    register_io_contract(t, "socket", "outbound", lambda m: seen.append(m["action"]) or True)
    register_io_contract(t, "socket", "outbound",
                         lambda m: not m["action"].startswith("v2/"), name="no-v2")
    t.register_transform("http", "socket", _rename)
    with pytest.raises(ContractViolationError) as ei:
        t.translate(Message(action="echo"), "http", "socket")
    assert seen == ["v2/echo"]
    assert (ei.value.adapter, ei.value.direction, ei.value.predicate_name) == (
        "socket", "outbound", "no-v2")
    assert "v2/echo" in ei.value.message_summary


def test_raising_predicate_is_violation():
    t = MessageTranslator()
    def boom(m):
        raise KeyError("missing")
    register_io_contract(t, "socket", "outbound", boom)
    with pytest.raises(ContractViolationError, match="boom") as ei:
        t.translate(Message(action="a"), "http", "socket")
    assert isinstance(ei.value.__cause__, KeyError)


def test_order_and_direction_keying():
    t = MessageTranslator()
    order = []
    register_io_contract(t, "http", "inbound", lambda m: order.append(1) or True, name="a")
    register_io_contract(t, "http", "inbound", lambda m: order.append(2) or True, name="b")
    # outbound for src adapter and inbound for backend adapter must not run
    register_io_contract(t, "http", "outbound", lambda m: False, name="x")
    register_io_contract(t, "socket", "inbound", lambda m: False, name="y")
    out = t.translate(Message(action="a"), "http", "socket")
    assert out == Message(action="a") and order == [1, 2]


def test_passing_contracts_return_transform_output():
    t = MessageTranslator()
    register_io_contract(t, "socket", "outbound", lambda m: m["action"] == "v2/a")
    t.register_transform("http", "socket", _rename)
    assert t.translate(Message(action="a"), "http", "socket").action == "v2/a"


@pytest.mark.parametrize("val", ["off", "OFF", "0"])
def test_kill_switch_disables(monkeypatch, val):
    monkeypatch.setenv("HEARTH_PHOENIX_CONTRACTS", val)
    t = MessageTranslator()
    calls = []
    register_io_contract(t, "http", "inbound", lambda m: calls.append(1) or False)
    register_io_contract(t, "socket", "outbound", lambda m: False)
    assert t.translate(Message(action="a"), "http", "socket") == Message(action="a")
    assert calls == []


def test_per_translator_scope():
    a, b = MessageTranslator(), MessageTranslator()
    register_io_contract(a, "http", "inbound", lambda m: False)
    b.translate(Message(action="x"), "http", "socket")  # no raise
    with pytest.raises(ContractViolationError):
        a.translate(Message(action="x"), "http", "socket")


@pytest.mark.skipif(not HAS_PISCES, reason="pisces not installed")
def test_contracts_gate_sexpr_transform_output():
    from hearthphoenix.wrappers.sexpr_transform import register_sexpr_transform
    t = MessageTranslator()
    register_sexpr_transform(t, "http", "socket", '(cons (cons "action" "v2/echo") nil)')
    register_io_contract(t, "socket", "outbound",
                         lambda m: m["action"] == "echo", name="v1-only")
    with pytest.raises(ContractViolationError, match="v1-only") as ei:
        t.translate(Message(action="echo"), "http", "socket")
    assert "v2/echo" in ei.value.message_summary
    t2 = MessageTranslator()
    register_sexpr_transform(t2, "http", "socket", '(cons (cons "action" "v2/echo") nil)')
    register_io_contract(t2, "socket", "outbound", lambda m: m["action"] == "v2/echo")
    assert t2.translate(Message(action="echo"), "http", "socket").action == "v2/echo"


# Contract fixtures: contract:xlate.io.enforcement->X.package.release
def _documented_decision() -> dict:
    doc = io_contracts.__doc__
    assert "Predicate-language decision" in doc
    return {
        "decision": "plain Python callables" if "plain Python callables" in doc else None,
        "sexpr_predicates": "deferred" if "S-expr\npredicates are deferred" in doc
        or "S-expr predicates are deferred" in doc.replace("\n", " ") else None,
    }


def test_fixture_decision_documented():
    assert _documented_decision() == {"decision": "plain Python callables",
                                      "sexpr_predicates": "deferred"}


def test_fixture_wrong_decision_recorded():
    doc = io_contracts.__doc__.replace("\n", " ")
    assert "No new predicate DSL" in doc
    # implementation matches: predicates are plain callables, non-callables rejected
    with pytest.raises(ValueError):
        register_io_contract(MessageTranslator(), "http", "inbound", "(eq? action \"x\")")
