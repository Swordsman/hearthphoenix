"""Tests for the stdio MCP worker server (hearthphoenix/mcp_server.py)."""

from __future__ import annotations

import io
import json

from hearthphoenix.mcp_server import McpWorkerServer


class Worker:
    """Demo worker."""

    def echo(self, text: str) -> str:
        """Echo text."""
        return text

    def add(self, a: int, b: int = 1) -> int:
        """Add numbers."""
        return a + b

    def boom(self) -> None:
        """Always fails."""
        raise RuntimeError("kaput")

    def _secret(self) -> str:
        return "hidden"


def rpc(server, method, params=None, req_id=1):
    req = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        req["params"] = params
    return server.handle(req)


def test_initialize():
    resp = rpc(McpWorkerServer(Worker()), "initialize")
    assert resp["result"]["capabilities"]["tools"]["listChanged"] is True
    assert resp["result"]["serverInfo"]["name"] == "hearthphoenix-worker"


def test_tools_list():
    resp = rpc(McpWorkerServer(Worker()), "tools/list")
    names = [t["name"] for t in resp["result"]["tools"]]
    assert names == ["add", "boom", "echo"]


def test_tools_call_success():
    resp = rpc(McpWorkerServer(Worker()), "tools/call",
               {"name": "add", "arguments": {"a": 2, "b": 3}})
    assert resp["result"]["isError"] is False
    assert resp["result"]["content"][0]["text"] == "5"


def test_tools_call_worker_exception_is_tool_error():
    resp = rpc(McpWorkerServer(Worker()), "tools/call", {"name": "boom"})
    assert resp["result"]["isError"] is True
    assert "kaput" in resp["result"]["content"][0]["text"]


def test_tools_call_unknown_and_private_rejected():
    server = McpWorkerServer(Worker())
    assert rpc(server, "tools/call", {"name": "ghost"})["error"]["code"] == -32602
    assert rpc(server, "tools/call", {"name": "_secret"})["error"]["code"] == -32602


def test_bad_arguments():
    resp = rpc(McpWorkerServer(Worker()), "tools/call",
               {"name": "echo", "arguments": {"wrong": 1}})
    assert resp["error"]["code"] == -32602


def test_unknown_method():
    assert rpc(McpWorkerServer(Worker()), "nope")["error"]["code"] == -32601


def test_notifications_get_no_response():
    server = McpWorkerServer(Worker())
    assert server.handle({"jsonrpc": "2.0",
                          "method": "notifications/initialized"}) is None


def test_hotswap_changes_tool_list_live():
    server = McpWorkerServer(Worker())
    fp1 = server.fingerprint()

    class Swapped(Worker):
        def extra(self) -> str:
            """New capability."""
            return "new"

    server.worker = Swapped()  # simulate transactional hotswap
    names = [t["name"] for t in rpc(server, "tools/list")["result"]["tools"]]
    assert "extra" in names
    assert server.fingerprint() != fp1


def test_stdio_loop_end_to_end():
    lines = [
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                    "params": {"name": "echo",
                               "arguments": {"text": "hi"}}}),
        "not json",
    ]
    out = io.StringIO()
    McpWorkerServer(Worker()).serve(io.StringIO("\n".join(lines) + "\n"), out)
    responses = [json.loads(l) for l in out.getvalue().splitlines()]
    assert len(responses) == 3  # notification produced no response
    assert responses[0]["id"] == 1
    assert responses[1]["result"]["content"][0]["text"] == "hi"
    assert responses[2]["error"]["code"] == -32700


def test_herd_manager_mvp(tmp_path):
    """The herd manager from the MCP design, composed from today's parts:
    FleetManager served over MCP — fleet commands as tools, driving real
    bootstrap subreapers."""
    import sys as _sys

    import pytest as _pytest

    if _sys.platform != "linux":
        _pytest.skip("subreaper is Linux-only")

    from hearthphoenix.fleet import FleetManager

    daemon_cmd = [_sys.executable, "-c",
                  ("import signal, sys, time\n"
                   "signal.signal(signal.SIGTERM, lambda s, f: sys.exit(0))\n"
                   "while True: time.sleep(0.1)\n")]
    fleet = FleetManager(tmp_path / "fleet")
    herd = McpWorkerServer(fleet)
    try:
        tool_names = [t["name"] for t in rpc(herd, "tools/list")["result"]["tools"]]
        for expected in ("launch", "restart", "status", "status_all",
                         "stop", "stop_all", "services"):
            assert expected in tool_names

        resp = rpc(herd, "tools/call",
                   {"name": "launch",
                    "arguments": {"name": "svc", "daemon_cmd": daemon_cmd,
                                  "graceful_timeout": 2.0}})
        assert resp["result"]["isError"] is False
        fleet.get("svc").wait_for_daemon(timeout=10)

        status = json.loads(rpc(herd, "tools/call",
                                {"name": "status",
                                 "arguments": {"name": "svc"}}
                                )["result"]["content"][0]["text"])
        assert status["daemon_alive"] is True

        new_pid = json.loads(rpc(herd, "tools/call",
                                 {"name": "restart",
                                  "arguments": {"name": "svc"}}
                                 )["result"]["content"][0]["text"])
        assert new_pid != status["daemon_pid"]

        resp = rpc(herd, "tools/call",
                   {"name": "stop", "arguments": {"name": "svc"}})
        assert resp["result"]["isError"] is False
        assert not fleet.get("svc").daemon_alive()
    finally:
        for name in fleet.services():
            h = fleet.get(name)
            if h.proc is not None and h.proc.poll() is None:
                h.proc.kill()
                h.proc.wait()


def test_swap_worker_notifies_only_on_interface_change():
    server = McpWorkerServer(Worker())

    class Swapped(Worker):
        def extra(self) -> str:
            """New capability."""
            return "new"

    out = io.StringIO()
    assert server.swap_worker(Swapped(), out) is True
    note = json.loads(out.getvalue())
    assert note["method"] == "notifications/tools/list_changed"

    # same-interface swap (new instance, identical surface): no notification
    out2 = io.StringIO()
    assert server.swap_worker(Swapped(), out2) is False
    assert out2.getvalue() == ""
