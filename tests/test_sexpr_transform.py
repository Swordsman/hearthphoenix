"""Tests for s-expr Message transforms (wrappers/sexpr_transform.py).

Requires the optional pisces package; skipped when unavailable.
"""

from __future__ import annotations

import pytest

pytest.importorskip("pisces")

from hearthphoenix.wrappers.protocol import Message
from hearthphoenix.wrappers.sexpr_transform import (
    TransformError,
    compile_transform,
    register_sexpr_transform,
)
from hearthphoenix.wrappers.translation_engine import MessageTranslator

RENAME_ACTION = '(cons (cons "action" "v2/echo") nil)'

WRAP_PAYLOAD = """
(cons (cons "action" "v2/echo")
  (cons (cons "payload" (cons (cons "wrapped" payload) nil))
    nil))
"""


def test_rename_action_carries_rest():
    t = compile_transform(RENAME_ACTION)
    msg = Message(action="echo", payload={"x": 1}, metadata={"k": "v"})
    out = t(msg)
    assert out.action == "v2/echo"
    assert out.payload == {"x": 1}       # carried over
    assert out.metadata == {"k": "v"}    # carried over
    assert out.version == msg.version


def test_wrap_payload():
    t = compile_transform(WRAP_PAYLOAD)
    out = t(Message(action="echo", payload={"x": 1}))
    assert out.action == "v2/echo"
    assert out.payload == {"wrapped": {"x": 1}}


def test_compile_cache_by_content_hash():
    a = compile_transform(RENAME_ACTION)
    b = compile_transform(RENAME_ACTION)
    assert a is b
    c = compile_transform(RENAME_ACTION + " ")
    assert c is not a


def test_validator_gates_output():
    t = compile_transform(RENAME_ACTION,
                          validator=lambda m: m.action.startswith("v3/"))
    with pytest.raises(TransformError, match="rejected by validator"):
        t(Message(action="echo"))


def test_runaway_transform_hits_step_limit():
    looping = """
(begin
  (define loop (lambda (n) (loop (+ n 1))))
  (loop 0))
"""
    t = compile_transform(looping, max_steps=1000)
    with pytest.raises(TransformError, match="failed"):
        t(Message(action="echo"))


def test_shell_and_io_unavailable():
    for src in ['(shell "id")', '(read-file "/etc/passwd")']:
        t = compile_transform(src)
        with pytest.raises(TransformError):
            t(Message(action="echo"))


def test_registers_on_translator_seam():
    translator = MessageTranslator()
    register_sexpr_transform(translator, "http", "pipe", RENAME_ACTION)
    out = translator.translate(Message(action="echo"), "http", "pipe")
    assert out.action == "v2/echo"
    # unregistered pair stays identity
    same = translator.translate(Message(action="echo"), "pipe", "http")
    assert same.action == "echo"


def test_bad_return_type_rejected():
    t = compile_transform('(list 1 2 3)')
    with pytest.raises(TransformError, match="alist"):
        t(Message(action="echo"))
