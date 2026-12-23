"""Tests for MCP tool-schema generation (hearthphoenix/mcp_schema.py)."""

from __future__ import annotations

from typing import List, Optional

from hearthphoenix.mcp_schema import (
    generate_tools,
    schema_fingerprint,
    tool_from_callable,
)


class EchoWorker:
    """Example worker with a small public interface."""

    def echo(self, text: str) -> str:
        """Echo text back to the caller."""
        return text

    def add(self, a: int, b: int = 0) -> int:
        """Add two integers.

        Long extended description that should not appear in the summary.
        """
        return a + b

    def tags(self, values: List[str]) -> None:
        """Store tags."""

    def maybe(self, hint: Optional[str] = None) -> None:
        """Optionally hint."""

    def _private(self) -> None:
        """Not exposed."""


def test_generates_public_tools_only():
    tools = generate_tools(EchoWorker())
    names = [t["name"] for t in tools]
    assert names == ["add", "echo", "maybe", "tags"]  # sorted, no _private


def test_tool_shape():
    tools = {t["name"]: t for t in generate_tools(EchoWorker())}
    echo = tools["echo"]
    assert echo["description"] == "Echo text back to the caller."
    assert echo["inputSchema"]["properties"]["text"] == {"type": "string"}
    assert echo["inputSchema"]["required"] == ["text"]


def test_defaults_not_required():
    tools = {t["name"]: t for t in generate_tools(EchoWorker())}
    add = tools["add"]
    assert add["inputSchema"]["required"] == ["a"]
    assert add["inputSchema"]["properties"]["b"] == {"type": "integer",
                                                    "default": 0}  # F8
    assert add["description"] == "Add two integers."


def test_container_and_optional_types():
    tools = {t["name"]: t for t in generate_tools(EchoWorker())}
    assert tools["tags"]["inputSchema"]["properties"]["values"] == {
        "type": "array", "items": {"type": "string"}}
    assert tools["maybe"]["inputSchema"]["properties"]["hint"] == {
        "type": "string", "default": None}  # F8


def test_include_filter():
    tools = generate_tools(EchoWorker(), include=lambda n, f: n == "echo")
    assert [t["name"] for t in tools] == ["echo"]


def test_fingerprint_tracks_interface_changes():
    worker = EchoWorker()
    fp1 = schema_fingerprint(generate_tools(worker))
    assert fp1 == schema_fingerprint(generate_tools(EchoWorker()))

    class Hotswapped(EchoWorker):
        def new_capability(self, x: int) -> int:
            """Added by hotswap."""
            return x

    fp2 = schema_fingerprint(generate_tools(Hotswapped()))
    assert fp2 != fp1


def test_plain_function():
    def run(cmd: str, timeout: float = 5.0) -> dict:
        """Run a command."""
        return {}

    tool = tool_from_callable("run", run)
    assert tool["inputSchema"]["properties"]["timeout"] == {"type": "number",
                                                           "default": 5.0}  # F8
    assert tool["inputSchema"]["required"] == ["cmd"]
