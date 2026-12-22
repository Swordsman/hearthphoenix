"""generate_tools(FleetManager): the herd MCP tool set (svc.herd.method-schemas).

The MCP tool key is ``inputSchema`` (MCP standard spelling).
"""

from __future__ import annotations

import inspect
import io
import json

import pytest

from hearthphoenix.fleet import FleetManager
from hearthphoenix.mcp_schema import generate_tools, schema_fingerprint
from hearthphoenix.mcp_server import McpWorkerServer

NEW_METHODS = ("status_running", "status_stopped", "status_error",
               "status_degraded", "shutdown", "health_all")


def _public_methods(cls) -> set[str]:
    return {n for n, m in inspect.getmembers(cls, inspect.isfunction)
            if not n.startswith("_")}


@pytest.fixture(scope="module")
def tools() -> dict:
    listed = generate_tools(FleetManager)
    names = [t["name"] for t in listed]
    assert len(names) == len(set(names))
    return {t["name"]: t for t in listed}


def test_each_new_method_exactly_once():
    names = [t["name"] for t in generate_tools(FleetManager)]
    for m in NEW_METHODS:
        assert names.count(m) == 1, m


def test_tool_set_is_exactly_the_public_methods(tools):
    assert set(tools) == _public_methods(FleetManager)


def test_private_methods_excluded(tools):
    privates = {n for n, _ in inspect.getmembers(FleetManager, callable)
                if n.startswith("_")}
    assert privates  # the class does have private helpers
    assert not privates & set(tools)
    for name in ("_shutdown_order", "_shutdown_key", "_owned_hold",
                 "_live_handle", "_resurrect", "_status_view",
                 "_bootstrap_alive", "_maybe_handle", "_acquire",
                 "_reconcile"):
        assert name not in tools


def test_instance_and_class_give_same_tools(tmp_path):
    fleet = FleetManager(tmp_path / "fleet")
    assert generate_tools(fleet) == generate_tools(FleetManager)


def test_shutdown_schema(tools):
    schema = tools["shutdown"]["inputSchema"]
    assert schema == {"type": "object",
                      "properties": {"timeout": {"type": "number",
                                                 "default": 15.0}}}


def test_stop_all_schema(tools):
    assert tools["stop_all"]["inputSchema"]["properties"] == {
        "timeout": {"type": "number", "default": 15.0}}


def test_stop_and_restart_schemas(tools):
    stop = tools["stop"]["inputSchema"]
    assert stop["properties"] == {
        "name": {"type": "string"},
        "keep_bootstrap": {"type": "boolean", "default": False},
        "timeout": {"type": "number", "default": 15.0}}
    assert stop["required"] == ["name"]
    restart = tools["restart"]["inputSchema"]
    assert restart["properties"]["timeout"] == {"type": "number",
                                                "default": 10.0}
    assert restart["required"] == ["name"]


@pytest.mark.parametrize("name", ["status_running", "status_stopped",
                                  "status_error", "status_degraded",
                                  "health_all"])
def test_no_arg_views_have_empty_schema(tools, name):
    assert tools[name]["inputSchema"] == {"type": "object", "properties": {}}


def test_launch_schema_annotation_driven(tools):
    props = tools["launch"]["inputSchema"]["properties"]
    assert props["graceful_timeout"] == {"type": "number", "default": 30.0}
    assert props["priority"] == {"type": "integer", "default": 0}
    assert props["respawn"] == {"type": "string", "default": "auto"}
    assert props["group"] == {"type": "string", "default": None}
    assert props["health"] == {"type": "object", "default": None}
    assert props["env"] == {"type": "object", "default": None}
    assert props["daemon_cmd"] == {"type": "array",
                                   "items": {"type": "string"}}
    assert tools["launch"]["inputSchema"]["required"] == ["name",
                                                          "daemon_cmd"]


def test_every_timeout_param_is_number_with_default(tools):
    seen = 0
    for tool in tools.values():
        for pname, prop in tool["inputSchema"]["properties"].items():
            if "timeout" in pname:
                seen += 1
                assert prop["type"] == "number", (tool["name"], pname)
                assert isinstance(prop["default"], float)
    assert seen >= 5


def test_signature_defaults_match_schema_defaults(tools):
    for name, tool in tools.items():
        sig = inspect.signature(getattr(FleetManager, name))
        for pname, prop in tool["inputSchema"]["properties"].items():
            default = sig.parameters[pname].default
            if default is inspect.Parameter.empty:
                assert "default" not in prop
            else:
                assert prop["default"] == default, (name, pname)


def test_descriptions_from_docstrings(tools):
    for name, tool in tools.items():
        doc = inspect.getdoc(getattr(FleetManager, name))
        assert doc, f"{name} has no docstring"
        first = " ".join(doc.split("\n\n")[0].split())
        assert tool["description"] == first
        assert "\n" not in tool["description"]
    assert tools["shutdown"]["description"].startswith("ORDERED")
    assert tools["stop_all"]["description"].startswith("EMERGENCY")


def test_tool_list_strict_json_and_stable(tools):
    listed = generate_tools(FleetManager)
    json.dumps(listed, allow_nan=False)
    assert schema_fingerprint(listed) == schema_fingerprint(
        generate_tools(FleetManager))


def test_server_lists_generated_tools_over_stdio(tmp_path):
    server = McpWorkerServer(FleetManager(tmp_path / "fleet"))
    req = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    out = io.StringIO()
    server.serve(io.StringIO(req + "\n"), out)
    listed = json.loads(out.getvalue())["result"]["tools"]
    assert listed == generate_tools(FleetManager)
    names = [t["name"] for t in listed]
    for m in NEW_METHODS:
        assert names.count(m) == 1
