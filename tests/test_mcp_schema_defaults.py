"""F8 schema details for mcp_schema.tool_from_callable (spec_v1.0.0 5.2.9).

Defaults that json.dumps accepts are written as "default"; others are
omitted without an exception; unannotated parameters keep {}.
The MCP tool key is ``inputSchema`` (MCP standard spelling).
"""

from __future__ import annotations

import json
import logging
import math
from typing import Optional

import pytest

from hearthphoenix.mcp_schema import (generate_tools, schema_fingerprint,
                                      tool_from_callable)


def _props(fn):
    return tool_from_callable(fn.__name__, fn)["inputSchema"]["properties"]


# -- contract fixtures ---------------------------------------------------------

def test_fixture_default_emitted():
    def f(x: int = 3):
        """F."""

    assert _props(f)["x"] == {"type": "integer", "default": 3}


def test_fixture_unserializable_default_omitted_no_exception():
    def f(x=object()):
        """F."""

    tool = tool_from_callable("f", f)  # must not raise
    assert tool["inputSchema"]["properties"]["x"] == {}
    assert "required" not in tool["inputSchema"]


# -- defaults ------------------------------------------------------------------

def test_float_default_is_number_with_value():
    def f(timeout: float = 15.0):
        """F."""

    prop = _props(f)["timeout"]
    assert prop == {"type": "number", "default": 15.0}
    assert isinstance(prop["default"], float)


@pytest.mark.parametrize("default, expected", [
    ("auto", "auto"), (False, False), (True, True), (0, 0),
    (None, None), ({"a": [1, 2]}, {"a": [1, 2]}), ([], []),
])
def test_every_json_default_written(default, expected):
    def f(x=default):
        """F."""

    assert _props(f)["x"] == {"default": expected}


def test_none_default_on_optional_keeps_type():
    def f(hint: Optional[str] = None, group: str | None = None):
        """F."""

    props = _props(f)
    assert props["hint"] == {"type": "string", "default": None}
    assert props["group"] == {"type": "string", "default": None}


def test_tuple_default_normalized_to_json_list():
    def f(xs=(1, 2)):
        """F."""

    assert _props(f)["xs"] == {"default": [1, 2]}


@pytest.mark.parametrize("default", [math.nan, math.inf, -math.inf,
                                     {1, 2}, b"raw", object, len])
def test_non_json_defaults_omitted(default):
    def f(x: float = default):
        """F."""

    assert _props(f)["x"] == {"type": "number"}


def test_partially_unserializable_container_omitted():
    def f(x: dict = {"ok": 1, "bad": object()}):  # noqa: B006
        """F."""

    assert _props(f)["x"] == {"type": "object"}


def test_circular_default_omitted():
    loop: list = []
    loop.append(loop)

    def f(x: list = loop):
        """F."""

    assert _props(f)["x"] == {"type": "array"}


def test_default_is_a_copy_not_the_callables_object():
    shared = {"k": [1]}

    def f(x: dict = shared):
        """F."""

    prop = _props(f)["x"]
    prop["default"]["k"].append(2)
    assert shared == {"k": [1]}


def test_omitted_default_is_logged_at_debug_only(caplog):
    def f(x=object()):
        """F."""

    with caplog.at_level(logging.DEBUG, logger="hearthphoenix.mcp_schema"):
        tool_from_callable("f", f)
    assert [r.levelno for r in caplog.records] == [logging.DEBUG]
    assert "'x'" in caplog.records[0].getMessage()


def test_required_unaffected_by_defaults():
    def f(a: int, b: int = 1, c=object()):
        """F."""

    schema = tool_from_callable("f", f)["inputSchema"]
    assert schema["required"] == ["a"]
    assert "default" not in schema["properties"]["a"]


# -- unannotated parameters ---------------------------------------------------

def test_unannotated_without_default_is_empty_schema_not_error():
    def f(x, y=2):
        """F."""

    schema = tool_from_callable("f", f)["inputSchema"]
    assert schema["properties"] == {"x": {}, "y": {"default": 2}}
    assert schema["required"] == ["x"]


def test_unannotated_object_is_servable():
    class Legacy:
        def go(self, target, retries=3, mode=None):
            return target

    tools = {t["name"]: t for t in generate_tools(Legacy())}
    props = tools["go"]["inputSchema"]["properties"]
    assert props == {"target": {}, "retries": {"default": 3},
                     "mode": {"default": None}}
    assert tools["go"]["description"] == "go"


# -- whole-tool properties -----------------------------------------------------

def test_tool_is_strict_json_and_fingerprint_stable():
    def f(a: int, t: float = 1.5, opt: Optional[dict] = None, z=object()):
        """F."""

    tools = [tool_from_callable("f", f)]
    text = json.dumps(tools, allow_nan=False)
    assert json.loads(text) == tools
    assert schema_fingerprint(tools) == schema_fingerprint(
        [tool_from_callable("f", f)])


def test_default_change_changes_fingerprint():
    def f(t: float = 1.0):
        """F."""

    def g(t: float = 2.0):
        """F."""

    assert schema_fingerprint([tool_from_callable("x", f)]) != \
        schema_fingerprint([tool_from_callable("x", g)])


def test_description_first_paragraph_unwrapped():
    def f():
        """First line wrapped
        onto a second line.

        Detail that is not part of the description.
        """

    tool = tool_from_callable("f", f)
    assert tool["description"] == "First line wrapped onto a second line."
