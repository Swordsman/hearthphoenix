"""Tests for the per-adapter I/O contract registry."""
from __future__ import annotations

import pytest

from hearthphoenix.wrappers.io_contracts import get_io_contracts, register_io_contract
from hearthphoenix.wrappers.translation_engine import MessageTranslator


def p1(m): return True
def p2(m): return True


def test_fixture_two_predicates_registration_order():
    t = MessageTranslator()
    register_io_contract(t, "http", "inbound", p1)
    register_io_contract(t, "http", "inbound", p2)
    assert [n for n, _ in get_io_contracts(t, "http", "inbound")] == ["p1", "p2"]
    assert get_io_contracts(t, "http", "outbound") == []


def test_fixture_bad_direction():
    with pytest.raises(ValueError, match="sideways"):
        register_io_contract(MessageTranslator(), "http", "sideways", p1)
    with pytest.raises(ValueError):
        get_io_contracts(MessageTranslator(), "http", "sideways")


def test_multiple_all_must_pass_in_order():
    t = MessageTranslator()
    calls = []
    register_io_contract(t, "a", "outbound", lambda m: calls.append(1) or True)
    register_io_contract(t, "a", "outbound", lambda m: calls.append(2) or "x" in m)
    preds = get_io_contracts(t, "a", "outbound")
    assert len(preds) == 2
    assert all(p({"x": 1}) for _, p in preds) and calls == [1, 2]
    assert not all(p({}) for _, p in preds)


def test_name_keyed_replacement_keeps_slot():
    t = MessageTranslator()
    register_io_contract(t, "a", "inbound", p1, name="first")
    register_io_contract(t, "a", "inbound", p2, name="second")
    register_io_contract(t, "a", "inbound", p2, name="first")
    got = get_io_contracts(t, "a", "inbound")
    assert [n for n, _ in got] == ["first", "second"]
    assert got[0][1] is p2


def test_name_defaults():
    t = MessageTranslator()
    assert register_io_contract(t, "a", "inbound", p1) == "p1"
    n1 = register_io_contract(t, "a", "inbound", lambda m: True)
    n2 = register_io_contract(t, "a", "inbound", lambda m: True)
    assert n1 != n2 and n1.startswith("<lambda>")
    assert len(get_io_contracts(t, "a", "inbound")) == 3


def test_invalid_args():
    t = MessageTranslator()
    with pytest.raises(ValueError):
        register_io_contract(t, "", "inbound", p1)
    with pytest.raises(ValueError):
        register_io_contract(t, "a", "inbound", "notcallable")


def test_scoping_per_translator_like_sexpr_transform():
    # register_sexpr_transform registers on the translator instance passed in.
    t1, t2 = MessageTranslator(), MessageTranslator()
    register_io_contract(t1, "http", "inbound", p1)
    assert get_io_contracts(t2, "http", "inbound") == []
    assert len(get_io_contracts(t1, "http", "inbound")) == 1
