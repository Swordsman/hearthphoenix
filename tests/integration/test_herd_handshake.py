"""CLI ``mcp`` and ``herd`` subcommands (work order svc.cli.subcommands-mcp-herd).

Real subprocesses run ``python -m hearthphoenix ...`` and speak MCP stdio
(spec 5.9 scenario 9: herd handshake over stdio). Covers the contract
fixtures herd-handshake and bad-target, the invariant that stdout carries
only protocol frames, the side effect "no background process beyond the
server", and root resolution (flag, env, neither -> exit 2).
"""
from __future__ import annotations

import json
import os
import select
import subprocess
import sys
import time
from pathlib import Path

import pytest

from hearthphoenix import cli, herd
from hearthphoenix.fleet import FleetManager
from hearthphoenix.mcp_server import PROTOCOL_VERSION, McpWorkerServer

pytestmark = pytest.mark.usefixtures("reap_test_processes")

REPO = Path(__file__).resolve().parents[2]
REPLY_TIMEOUT = 30.0

INITIALIZE = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                         "clientInfo": {"name": "test", "version": "0"}}}
INITIALIZED = {"jsonrpc": "2.0", "method": "notifications/initialized"}

WORKER_SOURCE = '''
class EchoWorker:
    """Test worker served by ``hearthphoenix mcp``."""

    def echo(self, text: str) -> str:
        """Return *text* unchanged."""
        return text
'''


def _env(extra_path: Path | None = None, root_env: str | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env.pop(cli.ROOT_ENV, None)
    if root_env is not None:
        env[cli.ROOT_ENV] = root_env
    paths = [str(REPO)] + ([str(extra_path)] if extra_path else [])
    env["PYTHONPATH"] = os.pathsep.join(
        p for p in (*paths, env.get("PYTHONPATH", "")) if p)
    return env


def _encode(requests: list) -> str:
    return "".join((r if isinstance(r, str) else json.dumps(r)) + "\n"
                   for r in requests)


def run_session(tmp_path: Path, args: list[str], requests: list,
                env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    """Run ``python -m hearthphoenix ARGS`` feeding *requests*, to EOF."""
    return subprocess.run([sys.executable, "-m", "hearthphoenix", *args],
                          input=_encode(requests), capture_output=True, text=True,
                          env=env or _env(), cwd=tmp_path, timeout=60)


def frames(stdout: str) -> list[dict]:
    """Parse stdout; every non-empty line must be one JSON-RPC 2.0 frame."""
    out = []
    for line in stdout.splitlines():
        if not line.strip():
            continue
        frame = json.loads(line)  # a non-JSON line fails the test here
        assert isinstance(frame, dict) and frame.get("jsonrpc") == "2.0", line
        out.append(frame)
    return out


class Live:
    """A running ``hearthphoenix`` server driven one request at a time."""

    def __init__(self, tmp_path: Path, args: list[str], env: dict[str, str]):
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "hearthphoenix", *args],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, env=env, cwd=tmp_path)

    def request(self, req: dict) -> dict:
        self.proc.stdin.write(json.dumps(req) + "\n")
        self.proc.stdin.flush()
        ready, _, _ = select.select([self.proc.stdout], [], [], REPLY_TIMEOUT)
        assert ready, f"no reply to {req.get('method')} within {REPLY_TIMEOUT}s"
        line = self.proc.stdout.readline()
        assert line, f"server closed stdout; stderr: {self.proc.stderr.read()}"
        return json.loads(line)

    def children(self) -> list[int]:
        """Direct children of the server process, from /proc."""
        kids: list[int] = []
        for task in Path(f"/proc/{self.proc.pid}/task").iterdir():
            text = (task / "children").read_text().split()
            kids += [int(k) for k in text]
        return kids

    def finish(self) -> tuple[int, str, str]:
        """Close stdin (end of session) and collect exit code and output."""
        out, err = self.proc.communicate(timeout=30)
        return self.proc.returncode, out, err

    def kill(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.communicate(timeout=30)


@pytest.fixture
def live(tmp_path):
    servers: list[Live] = []

    def start(args: list[str], env: dict[str, str] | None = None) -> Live:
        server = Live(tmp_path, args, env or _env())
        servers.append(server)
        return server
    yield start
    for server in servers:  # cleanup on failure too
        server.kill()


def assert_initialize_reply(reply: dict) -> None:
    assert reply["id"] == 1 and "error" not in reply
    result = reply["result"]
    assert result["serverInfo"]["name"]          # fixture: serverInfo present
    assert result["protocolVersion"] == PROTOCOL_VERSION
    assert result["capabilities"]["tools"] == {"listChanged": True}


# -- herd: contract fixture herd-handshake (AC2, AC4) ---------------------------


@pytest.mark.skipif(not os.path.isdir("/proc"), reason="needs /proc")
def test_fixture_herd_handshake_live(tmp_path, live):
    """initialize answered with serverInfo; the server spawns no children;
    end of input exits 0 with nothing else on stdout."""
    root = tmp_path / "fleet"
    server = live(["herd", "--root", str(root)])
    assert_initialize_reply(server.request(INITIALIZE))
    tools = server.request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert tools["result"]["tools"] == McpWorkerServer(FleetManager(root)).tools()
    assert server.children() == []               # no background process
    code, rest, _err = server.finish()
    assert code == 0
    assert rest == ""                            # nothing beyond the replies


@pytest.mark.parametrize("argv_form", ["after", "before"])
def test_herd_root_flag_either_side_of_subcommand(tmp_path, argv_form):
    root = tmp_path / "fleet"
    args = (["herd", "--root", str(root)] if argv_form == "after"
            else ["--root", str(root), "herd"])
    r = run_session(tmp_path, args, [INITIALIZE])
    assert r.returncode == 0, r.stderr
    replies = frames(r.stdout)
    assert len(replies) == 1
    assert_initialize_reply(replies[0])
    assert root.is_dir()  # served FleetManager(root) created it


def test_herd_stdout_carries_only_protocol_frames(tmp_path):
    """A whole session, bad lines included, yields one frame per request.

    The non-object line answered with -32600 proves the CLI serves through
    herd's server (one implementation), not a second copy of the loop.
    """
    requests = [INITIALIZE, INITIALIZED,
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                "{not json", "[1, 2]",
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                 "params": {"name": "services", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 4, "method": "ping"}]
    r = run_session(tmp_path, ["herd", "--root", str(tmp_path / "fleet")], requests)
    assert r.returncode == 0, r.stderr
    replies = frames(r.stdout)
    assert [x.get("id") for x in replies] == [1, 2, None, None, 3, 4]
    assert [x["error"]["code"] for x in replies[2:4]] == [-32700, -32600]
    assert json.loads(replies[4]["result"]["content"][0]["text"]) == []
    assert replies[5]["result"] == {}


# -- herd: root resolution (AC3) -------------------------------------------------


def test_herd_without_root_is_usage_error(tmp_path):
    r = run_session(tmp_path, ["herd"], [INITIALIZE])
    assert r.returncode == 2
    assert r.stdout == ""                        # no frame, nothing served
    assert cli.ROOT_ENV in r.stderr


def test_herd_empty_root_flag_and_env_count_as_unset(tmp_path):
    r = run_session(tmp_path, ["herd", "--root", ""], [INITIALIZE],
                    env=_env(root_env=""))
    assert r.returncode == 2 and r.stdout == ""


def test_herd_env_root_used_when_no_flag(tmp_path):
    env_root = tmp_path / "from-env"
    r = run_session(tmp_path, ["herd"], [INITIALIZE], env=_env(root_env=str(env_root)))
    assert r.returncode == 0, r.stderr
    assert_initialize_reply(frames(r.stdout)[0])
    assert env_root.is_dir()


def test_herd_flag_root_beats_env_root(tmp_path):
    env_root, flag_root = tmp_path / "from-env", tmp_path / "from-flag"
    r = run_session(tmp_path, ["herd", "--root", str(flag_root)], [INITIALIZE],
                    env=_env(root_env=str(env_root)))
    assert r.returncode == 0, r.stderr
    assert flag_root.is_dir() and not env_root.exists()


def test_herd_uncreatable_root_is_operational_failure(tmp_path):
    blocker = tmp_path / "a-file"
    blocker.write_text("not a directory")
    r = run_session(tmp_path, ["herd", "--root", str(blocker)], [INITIALIZE])
    assert r.returncode == 1
    assert r.stdout == "" and str(blocker) in r.stderr


# -- herd: one implementation, one root helper (in process) ----------------------


@pytest.mark.parametrize("argv,expected", [
    (["herd"], []),
    (["herd", "--root", "/r"], ["--root", "/r"]),
    (["--root", "/r", "herd"], ["--root", "/r"]),
])
def test_cli_herd_delegates_to_herd_main(monkeypatch, argv, expected):
    seen = []
    monkeypatch.setattr(herd, "main", lambda a: seen.append(a) or 7)
    assert cli.main(argv) == 7                   # herd.main's code passes through
    assert seen == [expected]


def test_single_root_resolution_helper():
    assert cli.resolve_root is herd.resolve_root
    assert cli.ROOT_ENV == herd.ROOT_ENV == "HEARTH_PHOENIX_FLEET_ROOT"


# -- mcp MODULE:CLASS (AC1) ---------------------------------------------------------


def _worker_module(tmp_path: Path) -> tuple[Path, str]:
    pkg_dir = tmp_path / "workers"
    pkg_dir.mkdir()
    name = f"hp_test_worker_{os.getpid()}_{time.monotonic_ns()}"
    (pkg_dir / f"{name}.py").write_text(WORKER_SOURCE)
    return pkg_dir, name


def test_mcp_serves_worker_class_over_stdio(tmp_path, live):
    pkg_dir, module = _worker_module(tmp_path)
    server = live(["mcp", f"{module}:EchoWorker"], env=_env(extra_path=pkg_dir))
    assert_initialize_reply(server.request(INITIALIZE))
    tools = server.request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert [t["name"] for t in tools["result"]["tools"]] == ["echo"]
    call = server.request({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                           "params": {"name": "echo", "arguments": {"text": "hi"}}})
    assert call["result"] == {"content": [{"type": "text", "text": "hi"}],
                              "isError": False}
    code, rest, _err = server.finish()
    assert code == 0 and rest == ""


def test_fixture_bad_target(tmp_path):
    """bad-target: mcp nosuch:Thing -> nonzero exit, stderr names nosuch."""
    r = run_session(tmp_path, ["mcp", "nosuch:Thing"], [INITIALIZE])
    assert r.returncode != 0
    assert "nosuch" in r.stderr
    assert r.stdout == ""


def test_mcp_missing_class_names_it(tmp_path):
    pkg_dir, module = _worker_module(tmp_path)
    r = run_session(tmp_path, ["mcp", f"{module}:NoSuchClass"], [INITIALIZE],
                    env=_env(extra_path=pkg_dir))
    assert r.returncode == 1
    assert "NoSuchClass" in r.stderr and r.stdout == ""


@pytest.mark.parametrize("argv", [["mcp"], ["mcp", "no_colon_here"],
                                  ["mcp", "a:B", "extra"]])
def test_mcp_malformed_target_is_usage_error(argv, capsys):
    assert cli.main(argv) == 2
    assert capsys.readouterr().out == ""


def test_mcp_delegates_to_mcp_server_main(monkeypatch):
    from hearthphoenix import mcp_server
    seen = []
    monkeypatch.setattr(mcp_server, "main", lambda a: seen.append(a) or 0)
    assert cli.main(["mcp", "pkg.mod:Cls"]) == 0
    assert seen == [["pkg.mod:Cls"]]
