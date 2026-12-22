"""Herd serve adapter (svc.herd.server): McpWorkerServer over FleetManager.

Everything runs in process over text streams (no subprocess, nothing to
leak); the real-subprocess herd stdio path is covered by
tests/integration/test_cli_smoke.py.
"""

from __future__ import annotations

import io
import json
import stat
import sys
from pathlib import Path

import pytest

from hearthphoenix import cli, herd
from hearthphoenix.fleet import FleetManager
from hearthphoenix.mcp_schema import generate_tools
from hearthphoenix.mcp_server import PROTOCOL_VERSION, McpWorkerServer

NEW_METHODS = ("status_running", "status_stopped", "status_error",
               "status_degraded", "shutdown", "health_all")

HANDSHAKE = [
    {"jsonrpc": "2.0", "id": 1, "method": "initialize",
     "params": {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                "clientInfo": {"name": "test", "version": "0"}}},
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    {"jsonrpc": "2.0", "id": 3, "method": "ping"},
]


def _lines(requests: list) -> str:
    """Encode requests (dicts, or raw strings sent verbatim) as stdio input."""
    return "".join((r if isinstance(r, str) else json.dumps(r)) + "\n"
                   for r in requests)


def _replies(text: str) -> list[dict]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _session(root: Path, requests: list) -> list[dict]:
    out = io.StringIO()
    herd.serve(root, in_stream=io.StringIO(_lines(requests)), out_stream=out)
    return _replies(out.getvalue())


def assert_handshake_ok(replies: list[dict], root: Path) -> None:
    """initialize/initialized/tools-list/ping answered as MCP requires."""
    assert [r["id"] for r in replies] == [1, 2, 3]  # notification unanswered
    init = replies[0]["result"]
    assert init["protocolVersion"] == PROTOCOL_VERSION
    assert init["capabilities"]["tools"] == {"listChanged": True}
    assert init["serverInfo"]["name"]
    assert replies[1]["result"]["tools"] == generate_tools(FleetManager(root))
    assert replies[2]["result"] == {}


@pytest.fixture
def stdio(monkeypatch):
    """Replace process stdio; returns feed(requests) -> captured stdout.

    Patched inside the test body: pytest's capture re-installs sys.stdout
    between fixture setup and the call phase.
    """
    def feed(requests: list) -> io.StringIO:
        out = io.StringIO()
        monkeypatch.setattr(sys, "stdin", io.StringIO(_lines(requests)))
        monkeypatch.setattr(sys, "stdout", out)
        return out
    return feed


# -- AC1: serve entry builds McpWorkerServer(FleetManager(root)) --------------


def test_build_server_wraps_fleet_manager_at_root(tmp_path):
    root = tmp_path / "run" / "fleet"
    server = herd.build_server(root)
    assert isinstance(server, McpWorkerServer)
    assert isinstance(server.worker, FleetManager)
    assert server.worker.root == root


def test_build_server_creates_missing_root_0700(tmp_path):
    root = tmp_path / "fleet"
    herd.build_server(str(root))  # str accepted as well as Path
    assert root.is_dir()
    assert stat.S_IMODE(root.stat().st_mode) == 0o700


# -- AC2: the fleet tool set ------------------------------------------------------


def test_server_exposes_the_generated_fleet_tool_set(tmp_path):
    tools = herd.build_server(tmp_path / "fleet").tools()
    assert tools == generate_tools(FleetManager)
    names = [t["name"] for t in tools]
    for name in NEW_METHODS + ("launch", "stop", "stop_all", "status", "status_all"):
        assert names.count(name) == 1, name
    assert not [n for n in names if n.startswith("_")]


def test_tools_call_reads_the_fleet_at_root(tmp_path):
    """A hand-written stopped service shows in status_stopped, not running."""
    root = tmp_path / "fleet"
    svc = root / "svc"
    svc.mkdir(parents=True, mode=0o700)
    # pid above the kernel's maximum pid_max (2**22): provably not alive
    (svc / "state.json").write_text(json.dumps(
        {"status": "running", "bootstrap_pid": 2 ** 22 + 7, "generation": 3}))

    def call(i, name, arguments=None):
        return {"jsonrpc": "2.0", "id": i, "method": "tools/call",
                "params": {"name": name, "arguments": arguments or {}}}

    replies = _session(root, [call(1, "services"), call(2, "status_stopped"),
                              call(3, "status_running"), call(4, "health_all"),
                              call(5, "status", {"name": "svc"})])
    results = [r["result"] for r in replies]
    assert all(r["isError"] is False for r in results)
    data = [json.loads(r["content"][0]["text"]) for r in results]
    assert data[0] == ["svc"]
    assert list(data[1]) == ["svc"] and data[1]["svc"]["status"] == "stopped"
    assert data[2] == {}
    assert data[3] == {"svc": None}
    assert data[4] == data[1]["svc"]  # filters filter, never reshape
    assert data[4]["generation"] == 3


def test_shutdown_tool_on_empty_fleet_is_not_an_error(tmp_path):
    replies = _session(tmp_path / "fleet", [
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
         "params": {"name": "shutdown", "arguments": {"timeout": 1.0}}}])
    assert replies[0]["result"]["isError"] is False


# -- AC3: MCP stdio handshake -------------------------------------------------------


def test_handshake_over_streams(tmp_path):
    root = tmp_path / "fleet"
    assert_handshake_ok(_session(root, HANDSHAKE), root)


def test_serve_defaults_to_process_stdio(tmp_path, stdio):
    root = tmp_path / "fleet"
    out = stdio(HANDSHAKE)
    herd.serve(root)
    assert_handshake_ok(_replies(out.getvalue()), root)


def test_fixture_herd_handshake_via_main(tmp_path, stdio):
    """herd-handshake: --root given and existing -> serve on stdio, handshake ok."""
    root = tmp_path / "run" / "fleet"
    root.mkdir(parents=True)
    out = stdio(HANDSHAKE)
    assert herd.main(["--root", str(root)], environ={}) == herd.EXIT_OK
    assert_handshake_ok(_replies(out.getvalue()), root)


def test_fixture_herd_handshake_via_cli(tmp_path, stdio, monkeypatch):
    """Same fixture through its literal argv ``herd --root DIR``."""
    monkeypatch.delenv(herd.ROOT_ENV, raising=False)
    root = tmp_path / "run" / "fleet"
    root.mkdir(parents=True)
    out = stdio(HANDSHAKE)
    assert cli.main(["herd", "--root", str(root)]) == 0
    assert_handshake_ok(_replies(out.getvalue()), root)


# -- root resolution ------------------------------------------------------------------


def test_fixture_herd_no_root_is_usage_error(stdio, capsys):
    """herd-no-root: no --root and no env -> usage error, exit 2, no serving."""
    out = stdio(HANDSHAKE)
    assert herd.main([], environ={}) == herd.EXIT_USAGE == 2
    assert herd.NO_ROOT_REASON == "no --root and no HEARTH_PHOENIX_FLEET_ROOT"
    assert herd.NO_ROOT_REASON in capsys.readouterr().err
    assert out.getvalue() == ""


def test_fixture_herd_no_root_via_cli(monkeypatch, stdio):
    monkeypatch.delenv(herd.ROOT_ENV, raising=False)
    out = stdio(HANDSHAKE)
    assert cli.main(["herd"]) == 2
    assert out.getvalue() == ""


def test_empty_root_values_count_as_unset(stdio):
    stdio(HANDSHAKE)
    assert herd.main(["--root", ""], environ={herd.ROOT_ENV: ""}) == 2


def test_env_root_used_when_no_flag(tmp_path, stdio, monkeypatch):
    root = tmp_path / "envroot"
    monkeypatch.setenv(herd.ROOT_ENV, str(root))
    out = stdio(HANDSHAKE)
    assert herd.main([]) == 0  # environ=None reads os.environ
    assert_handshake_ok(_replies(out.getvalue()), root)
    assert root.is_dir()


def test_explicit_root_beats_env():
    assert herd.resolve_root("/a", {herd.ROOT_ENV: "/b"}) == Path("/a")
    assert herd.resolve_root(None, {herd.ROOT_ENV: "/b"}) == Path("/b")
    assert herd.resolve_root(None, {}) is None


def test_unknown_flag_is_usage_error(tmp_path, stdio):
    stdio(HANDSHAKE)
    assert herd.main(["--root", str(tmp_path), "--bogus"], environ={}) == 2


def test_uncreatable_root_is_operational_failure(tmp_path, stdio, capsys):
    blocker = tmp_path / "file"
    blocker.write_text("not a dir")
    stdio(HANDSHAKE)
    assert herd.main(["--root", str(blocker)], environ={}) == herd.EXIT_FAILURE
    assert str(blocker) in capsys.readouterr().err


def test_client_gone_exits_cleanly(tmp_path, monkeypatch):
    class Closed(io.StringIO):
        def write(self, s):
            raise BrokenPipeError(32, "Broken pipe")

    monkeypatch.setattr(sys, "stdin", io.StringIO(_lines(HANDSHAKE)))
    monkeypatch.setattr(sys, "stdout", Closed())
    assert herd.main(["--root", str(tmp_path / "fleet")], environ={}) == 0


# -- bad input never crashes the server ------------------------------------------------


def _call(i, params):
    return {"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": params}


BAD_REQUESTS = [
    (_call(1, {"name": "no_such_tool"}), -32602),
    (_call(2, {"name": "_reconcile"}), -32602),
    (_call(3, {"name": "status"}), -32602),                      # missing arg
    (_call(4, {"name": "status_all", "arguments": {"x": 1}}), -32602),
    (_call(5, {"name": "services", "arguments": [1, 2]}), -32602),
    (_call(6, {"name": "services", "arguments": "oops"}), -32602),
    (_call(7, {}), -32602),
    (_call(8, [1, 2]), -32603),                                   # params not object
    ({"jsonrpc": "2.0", "id": 9, "method": "no/such/method"}, -32601),
    ("{not json", -32700),
    ("[1, 2]", -32600),
    ("5", -32600),
    ('"text"', -32600),
]


@pytest.mark.parametrize("request_, code", BAD_REQUESTS,
                         ids=[str(i) for i in range(len(BAD_REQUESTS))])
def test_bad_request_gets_jsonrpc_error_and_server_keeps_serving(tmp_path, request_, code):
    replies = _session(tmp_path / "fleet",
                       [request_, {"jsonrpc": "2.0", "id": 99, "method": "ping"}])
    assert len(replies) == 2
    err = replies[0]["error"]
    assert err["code"] == code and err["message"]
    if isinstance(request_, dict):
        assert replies[0]["id"] == request_["id"]
    assert replies[1] == {"jsonrpc": "2.0", "id": 99, "result": {}}


def test_failing_tool_reports_is_error_and_keeps_serving(tmp_path):
    replies = _session(tmp_path / "fleet", [
        _call(1, {"name": "status", "arguments": {"name": "ghost"}}),
        {"jsonrpc": "2.0", "id": 2, "method": "ping"}])
    result = replies[0]["result"]
    assert result["isError"] is True
    assert "ghost" in result["content"][0]["text"]
    assert replies[1]["result"] == {}


def test_all_bad_input_in_one_session(tmp_path):
    """One long-lived session survives every bad line, then still handshakes."""
    root = tmp_path / "fleet"
    replies = _session(root, [r for r, _ in BAD_REQUESTS] + HANDSHAKE)
    assert [r["error"]["code"] for r in replies[:len(BAD_REQUESTS)]] == \
        [c for _, c in BAD_REQUESTS]
    assert_handshake_ok(replies[len(BAD_REQUESTS):], root)

