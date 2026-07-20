"""Tests for the s-expr adaptation stdlib (wrappers/sexpr_stdlib.py)."""

from __future__ import annotations

import pytest

pytest.importorskip("pisces")

from hearthphoenix.wrappers import sexpr_stdlib as std
from hearthphoenix.wrappers.protocol import Message
from hearthphoenix.wrappers.sexpr_transform import compile_transform
from hearthphoenix.wrappers.translation_engine import MessageTranslator


def _apply(source, message):
    return compile_transform(source)(message)


def test_set_action():
    out = _apply(std.set_action("v2/run"), Message(action="run", payload={"a": 1}))
    assert out.action == "v2/run"
    assert out.payload == {"a": 1}


def test_set_metadata():
    out = _apply(std.set_metadata("proto", "pipe"),
                 Message(action="x", metadata={"keep": "me"}))
    assert out.metadata["proto"] == "pipe"
    assert out.metadata["keep"] == "me"


def test_rename_payload_field():
    out = _apply(std.rename_payload_field("msg", "message"),
                 Message(action="x", payload={"msg": "hi", "other": 2}))
    assert out.payload == {"message": "hi", "other": 2}


def test_rename_absent_field_is_identity():
    out = _apply(std.rename_payload_field("missing", "new"),
                 Message(action="x", payload={"a": 1}))
    assert out.payload == {"a": 1}


def test_drop_payload_field():
    out = _apply(std.drop_payload_field("secret"),
                 Message(action="x", payload={"secret": 1, "keep": 2}))
    assert out.payload == {"keep": 2}


def test_wrap_then_unwrap_roundtrip():
    msg = Message(action="x", payload={"a": 1, "b": 2})
    wrapped = _apply(std.wrap_payload("data"), msg)
    assert wrapped.payload == {"data": {"a": 1, "b": 2}}
    unwrapped = _apply(std.unwrap_payload("data"), wrapped)
    assert unwrapped.payload == {"a": 1, "b": 2}


def test_quoting_special_characters():
    out = _apply(std.set_action('say "hi" \\ there'), Message(action="x"))
    assert out.action == 'say "hi" \\ there'


def test_composed_chain_on_translator():
    translator = MessageTranslator()
    chain = std.compose_transforms(
        std.set_action("v2/echo"),
        std.rename_payload_field("msg", "message"),
        std.wrap_payload("data"),
    )
    translator.register_transform("http", "pipe", chain)
    out = translator.translate(
        Message(action="echo", payload={"msg": "hello"}), "http", "pipe")
    assert out.action == "v2/echo"
    assert out.payload == {"data": {"message": "hello"}}
