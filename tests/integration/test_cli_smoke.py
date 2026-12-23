"""CLI fleet + bootstrap subcommands (work order svc.cli.subcommands-fleet).

Covers: launch flags (incl. --env) flowing into FleetManager.launch and
meta.json; shutdown, status-* and watch end to end; raw-vs-sugar bootstrap
disambiguation; spec 5.2.18 lenient defaults; and the spec 5.9 CLI smoke
(subprocess-driven launch/status/watch plus the generated MCP tool schemas
of the FleetManager signatures, in process and through ``herd`` stdio).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from hearthphoenix import cli, lockfile
from hearthphoenix.fleet import FleetManager

REPO = Path(__file__).resolve().parents[2]

DAEMON = [sys.executable, "-c",
          ("import signal, sys, time\n"
           "signal.signal(signal.SIGTERM, lambda s, f: sys.exit(0))\n"
           "while True: time.sleep(0.1)\n")]


@pytest.fixture(autouse=True)
def _no_env_root(monkeypatch):
    monkeypatch.delenv(cli.ROOT_ENV, raising=False)


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop(cli.ROOT_ENV, None)
    env["PYTHONPATH"] = os.pathsep.join(
        p for p in (str(REPO), env.get("PYTHONPATH", "")) if p)
    return env


def hp(tmp_path: Path, *args: str, check: bool = True,
       timeout: float = 60) -> subprocess.CompletedProcess:
    """Run ``python -m hearthphoenix ARGS`` with cwd inside tmp_path."""
    r = subprocess.run([sys.executable, "-m", "hearthphoenix", *args],
                       capture_output=True, text=True, env=_env(),
                       cwd=tmp_path, timeout=timeout)
    if check:
        assert r.returncode == 0, (args, r.returncode, r.stderr)
    return r


def hp_json(tmp_path: Path, *args: str):
    return json.loads(hp(tmp_path, *args).stdout)


def _wait(predicate, timeout: float = 15.0, step: float = 0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(step)
    raise AssertionError(f"condition not met within {timeout}s")


def _proc_env(pid: int) -> dict[str, str]:
    with open(f"/proc/{pid}/environ", "rb") as fh:
        items = fh.read().split(b"\0")
    return dict(i.decode().partition("=")[::2] for i in items if i)


# -- argument parsing ---------------------------------------------------------


@pytest.mark.parametrize("argv,name,cmd,group", [
    (["launch", "svc", "sleep", "5"], "svc", ["sleep", "5"], None),
    (["launch", "--group", "g", "svc", "python", "-c", "x --group"],
     "svc", ["python", "-c", "x --group"], "g"),
    (["launch", "svc", "--group", "g", "--", "python", "-c", "x"],
     "svc", ["python", "-c", "x"], "g"),
    (["launch", "svc", "--", "python", "--", "--group", "q"],
     "svc", ["python", "--", "--group", "q"], None),
])
def test_launch_parsing_forms(argv, name, cmd, group):
    args = cli.parse_fleet_args(argv)
    assert (args.command, args.name, args.cmd, args.group) == ("launch", name, cmd, group)


@pytest.mark.parametrize("argv", [["launch", "svc"], ["launch", "svc", "--"],
                                  ["launch", "svc", "x", "--", "y"],
                                  ["list", "--", "x"]])
def test_launch_without_meaningful_command_is_usage_error(argv, tmp_path, capsys):
    assert cli.main(["--root", str(tmp_path), "fleet", *argv]) == 2


def test_fleet_help_lists_new_subcommands(capsys):
    assert cli.main(["fleet", "--help"]) == 0
    out = capsys.readouterr().out
    for sub in ("shutdown", "status-running", "status-stopped", "status-error",
                "status-degraded", "watch", "launch"):
        assert sub in out


# -- launch flags flow into FleetManager.launch -------------------------------


@pytest.fixture
def captured_launch(monkeypatch):
    calls = []

    class FakeHandle:
        def wait_for_daemon(self, timeout):
            return 4242

    def fake_launch(self, name, daemon_cmd, **kw):
        calls.append((name, daemon_cmd, kw))
        return FakeHandle()

    monkeypatch.setattr(FleetManager, "launch", fake_launch)
    return calls


def test_launch_flags_flow_to_fleet_manager(captured_launch, tmp_path, capsys):
    rc = cli.main(["--root", str(tmp_path), "fleet", "launch", "--group", "web",
                   "--priority", "7", "--respawn", "hold",
                   "--health-json", '{"type": "pid"}', "--env", "A=1",
                   "--env", "B=x=y", "--graceful-timeout", "2.5",
                   "svc", "--", "prog", "-v"])
    assert rc == 0
    assert captured_launch == [("svc", ["prog", "-v"], {
        "group": "web", "priority": 7, "respawn": "hold",
        "health": {"type": "pid"}, "env": {"A": "1", "B": "x=y"},
        "graceful_timeout": 2.5})]
    assert json.loads(capsys.readouterr().out) == {"service": "svc", "daemon_pid": 4242}


def test_launch_defaults_without_flags(captured_launch, tmp_path, caplog, capsys):
    caplog.set_level(logging.WARNING)
    assert cli.main(["--root", str(tmp_path), "fleet", "launch", "svc", "sleep", "1"]) == 0
    assert captured_launch[0][2] == {
        "group": None, "priority": 0, "respawn": "auto", "health": None,
        "env": None, "graceful_timeout": 30.0}
    assert not caplog.records  # omitted optional flags are not "missing"


# -- spec 5.2.18: unusable values warn once and use the default ----------------


@pytest.mark.parametrize("flag,value,key,default", [
    ("--priority", "abc", "priority", 0),
    ("--respawn", "bogus", "respawn", "auto"),
    ("--health-json", "{not json", "health", None),
    ("--health-json", '{"type": "nope"}', "health", None),
    ("--graceful-timeout", "-3", "graceful_timeout", 30.0),
    ("--graceful-timeout", "soon", "graceful_timeout", 30.0),
])
def test_unusable_launch_value_warns_and_defaults(captured_launch, tmp_path, caplog,
                                                  capsys, flag, value, key, default):
    caplog.set_level(logging.WARNING, logger="hearthphoenix.cli")
    rc = cli.main(["--root", str(tmp_path), "fleet", "launch", flag, value,
                   "svc", "--", "prog"])
    assert rc == 0
    assert captured_launch[0][2][key] == default
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and flag in warnings[0] and repr(value) in warnings[0]


def test_malformed_env_entry_is_skipped_with_warning(captured_launch, tmp_path,
                                                     caplog, capsys):
    caplog.set_level(logging.WARNING, logger="hearthphoenix.cli")
    assert cli.main(["--root", str(tmp_path), "fleet", "launch", "--env", "NOEQ",
                     "--env", "=v", "--env", "K=V", "svc", "--", "prog"]) == 0
    assert captured_launch[0][2]["env"] == {"K": "V"}
    msgs = [r.getMessage() for r in caplog.records]
    assert len(msgs) == 2 and "'NOEQ'" in msgs[0] and "'=v'" in msgs[1]


def test_watch_interval_fallback(monkeypatch, tmp_path, caplog):
    seen = []

    class FakeLoop:
        def __init__(self, fleet, interval):
            seen.append(interval)

        def run(self):
            pass

    import hearthphoenix.fleet_health as fh
    monkeypatch.setattr(fh, "FleetHealthLoop", FakeLoop)
    caplog.set_level(logging.WARNING, logger="hearthphoenix.cli")
    assert cli.main(["--root", str(tmp_path), "fleet", "watch", "--interval", "-1"]) == 0
    assert cli.main(["--root", str(tmp_path), "fleet", "watch"]) == 0
    assert cli.main(["--root", str(tmp_path), "fleet", "watch", "--interval", "0.5"]) == 0
    assert seen == [10.0, 10.0, 0.5]
    assert ["--interval" in r.getMessage() for r in caplog.records] == [True]


# -- operational failures exit 1 ----------------------------------------------


def test_stop_unknown_service_exits_1(tmp_path, capsys):
    assert cli.main(["--root", str(tmp_path), "fleet", "stop", "ghost"]) == 1
    assert "ghost" in capsys.readouterr().err


def test_status_unknown_service_exits_1(tmp_path, capsys):
    assert cli.main(["--root", str(tmp_path), "fleet", "status", "ghost"]) == 1
    assert "ghost" in capsys.readouterr().err


def test_second_watcher_exits_1(tmp_path, capsys):
    """Two watchers on one root would double-restart services: refuse."""
    root = tmp_path / "fleet"
    root.mkdir()
    token = lockfile.new_token()
    assert lockfile.claim(root / "watch.lock", lockfile.current_procid(), token)
    try:
        assert cli.main(["--root", str(root), "fleet", "watch", "--interval", "0.1"]) == 1
        assert "watch.lock" in capsys.readouterr().err
    finally:
        lockfile.release(root / "watch.lock", token)


@pytest.mark.parametrize("view", cli.STATUS_VIEWS)
def test_status_views_map_one_to_one(monkeypatch, tmp_path, capsys, view):
    sentinel = {"svc": {"status": view}}
    for v in cli.STATUS_VIEWS:
        monkeypatch.setattr(FleetManager, f"status_{v}",
                            (lambda self, v=v: sentinel if v == view else {"wrong": v}))
    assert cli.main(["--root", str(tmp_path), "fleet", f"status-{view}"]) == 0
    assert json.loads(capsys.readouterr().out) == sentinel


# -- bootstrap raw vs sugar ---------------------------------------------------


@pytest.fixture
def routes(monkeypatch):
    from hearthphoenix import bootstrap, fleet
    seen = {"raw": [], "fleet": []}
    monkeypatch.setattr(bootstrap, "main", lambda argv: seen["raw"].append(argv) or 0)
    monkeypatch.setattr(fleet, "main", lambda argv: seen["fleet"].append(argv) or 0)
    return seen


@pytest.mark.parametrize("argv", [
    ["--fifo", "/f", "--", "sleep", "1"],
    ["--state=/s", "--", "sleep", "1"],
    ["--fifo", "/f", "--state", "/s", "sleep", "1"],
])
def test_fifo_or_state_selects_raw(routes, argv):
    assert cli.main(["bootstrap", *argv]) == 0
    assert routes == {"raw": [argv], "fleet": []}


def test_state_inside_daemon_command_stays_sugar(routes):
    argv = ["svc", "--root", "/r", "--", "daemon", "--state", "x"]
    assert cli.main(["bootstrap", *argv]) == 0
    assert routes["raw"] == []
    assert routes["fleet"] == [["--root", "/r", "launch", "svc", "daemon", "--state", "x"]]


def test_sugar_forwards_root_and_respawn(routes):
    assert cli.main(["bootstrap", "svc", "--root", "/r", "--respawn", "hold",
                     "--", "sleep", "5"]) == 0
    assert routes["fleet"] == [["--root", "/r", "launch", "--respawn", "hold",
                                "svc", "--", "sleep", "5"]]


def test_sugar_root_from_env(routes, monkeypatch):
    monkeypatch.setenv(cli.ROOT_ENV, "/envroot")
    assert cli.main(["bootstrap", "svc", "--", "sleep", "5"]) == 0
    assert routes["fleet"] == [["--root", "/envroot", "launch", "svc", "sleep", "5"]]


def test_sugar_flag_root_beats_env(routes, monkeypatch):
    monkeypatch.setenv(cli.ROOT_ENV, "/envroot")
    assert cli.main(["bootstrap", "svc", "--root", "/flag", "--", "sleep", "5"]) == 0
    assert routes["fleet"][0][:2] == ["--root", "/flag"]


@pytest.mark.parametrize("argv", [["svc", "--", "sleep", "1"],   # no root
                                  ["--root", "/r", "svc"],        # no command
                                  ["--root", "/r", "--", "x"]])   # no name
def test_sugar_usage_errors(routes, argv, capsys):
    assert cli.main(["bootstrap", *argv]) == 2
    assert routes == {"raw": [], "fleet": []}


def test_sugar_leading_dash_command_keeps_separator(routes):
    assert cli.main(["--root", "/r", "bootstrap", "svc", "--", "-weird"]) == 0
    assert routes["fleet"] == [["--root", "/r", "launch", "svc", "--", "-weird"]]


def test_sugar_argv_round_trips_through_fleet_parser():
    argv = cli.bootstrap_sugar_argv(
        ["svc", "--root", "/r", "--respawn", "hold", "--priority", "3",
         "--env", "A=1", "--", "python", "-c", "pass"], None)
    args = cli.parse_fleet_args(argv[2:])
    assert (args.name, args.cmd, args.respawn, args.priority, args.env) == (
        "svc", ["python", "-c", "pass"], "hold", "3", ["A=1"])


# -- MCP tool schemas for the FleetManager signatures (spec 5.9) ----------------


def _tools_by_name(tools: list[dict]) -> dict[str, dict]:
    return {t["name"]: t for t in tools}


def _type_ok(fragment: dict, expected: str) -> bool:
    """A nullable param may be untyped or typed as *expected* (alone or with null)."""
    t = fragment.get("type")
    return t is None or t == expected or (isinstance(t, list) and expected in t)


def assert_fleet_schemas(tools: list[dict]) -> None:
    by = _tools_by_name(tools)
    for name in ("launch", "stop", "restart", "shutdown", "stop_all", "health_all",
                 "status", "status_all", "services",
                 *(f"status_{v}" for v in cli.STATUS_VIEWS)):
        assert name in by, name
        assert by[name]["inputSchema"]["type"] == "object"

    launch = by["launch"]["inputSchema"]
    props = launch["properties"]
    assert set(launch["required"]) == {"name", "daemon_cmd"}
    assert props["daemon_cmd"]["type"] == "array"
    assert props["daemon_cmd"]["items"] == {"type": "string"}
    assert props["priority"]["type"] == "integer"
    assert props["respawn"]["type"] == "string"
    assert props["graceful_timeout"]["type"] == "number"
    for opt, typ in (("group", "string"), ("health", "object"), ("env", "object")):
        assert opt in props and _type_ok(props[opt], typ), (opt, props[opt])

    for view in cli.STATUS_VIEWS:
        schema = by[f"status_{view}"]["inputSchema"]
        assert schema["properties"] == {} and "required" not in schema

    stop = by["stop"]["inputSchema"]
    assert stop["required"] == ["name"]
    assert stop["properties"]["keep_bootstrap"]["type"] == "boolean"
    assert stop["properties"]["timeout"]["type"] == "number"
    shutdown = by["shutdown"]["inputSchema"]
    assert shutdown["properties"]["timeout"]["type"] == "number"
    assert "required" not in shutdown


def test_generated_fleet_tool_schemas(tmp_path):
    from hearthphoenix.mcp_server import McpWorkerServer
    assert_fleet_schemas(McpWorkerServer(FleetManager(tmp_path / "fleet")).tools())


def test_herd_stdio_serves_same_schemas(tmp_path):
    from hearthphoenix.mcp_server import McpWorkerServer
    root = tmp_path / "fleet"
    requests = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
    r = subprocess.run([sys.executable, "-m", "hearthphoenix", "--root", str(root), "herd"],
                       input="".join(json.dumps(q) + "\n" for q in requests),
                       capture_output=True, text=True, env=_env(), cwd=tmp_path,
                       timeout=60)
    assert r.returncode == 0, r.stderr
    replies = [json.loads(line) for line in r.stdout.splitlines() if line.strip()]
    assert [x["id"] for x in replies] == [1, 2]
    tools = replies[1]["result"]["tools"]
    assert_fleet_schemas(tools)
    assert tools == McpWorkerServer(FleetManager(root)).tools()


# -- subprocess-driven smoke: launch / status / watch / shutdown ----------------


def _status_names(tmp_path: Path, root: str, view: str) -> list[str]:
    return sorted(hp_json(tmp_path, "--root", root, "fleet", f"status-{view}"))


def test_cli_smoke_launch_status_watch_shutdown(tmp_path):
    root = str(tmp_path / "fleet")
    watch = None
    try:
        # fleet launch with every flag, including --env
        out = hp_json(tmp_path, "--root", root, "fleet", "launch", "--group", "web",
                      "--priority", "2", "--respawn", "auto",
                      "--health-json", '{"type": "pid"}', "--env", "HP_SMOKE=yes",
                      "--graceful-timeout", "2", "svc", "--", *DAEMON)
        assert out["service"] == "svc" and out["daemon_pid"] > 0
        meta = json.loads((Path(root) / "svc" / "meta.json").read_text())
        assert {k: meta[k] for k in ("group", "priority", "respawn", "health", "env",
                                     "daemon_cmd", "graceful_timeout")} == {
            "group": "web", "priority": 2, "respawn": "auto",
            "health": {"type": "pid"}, "env": {"HP_SMOKE": "yes"},
            "daemon_cmd": DAEMON, "graceful_timeout": 2.0}
        assert _proc_env(out["daemon_pid"]).get("HP_SMOKE") == "yes"

        # bootstrap sugar (design spelling) with the flag root after NAME
        base = hp_json(tmp_path, "bootstrap", "base", "--root", root, "--respawn", "hold",
                       "--priority", "5", "--graceful-timeout", "2", "--", *DAEMON)
        assert base["service"] == "base" and base["daemon_pid"] > 0
        bmeta = json.loads((Path(root) / "base" / "meta.json").read_text())
        assert (bmeta["respawn"], bmeta["priority"]) == ("hold", 5)

        # status and filtered views
        status = hp_json(tmp_path, "--root", root, "fleet", "status")
        assert {n: (p["status"], p["group"], p["priority"]) for n, p in status.items()} == {
            "svc": ("running", "web", 2), "base": ("running", None, 5)}
        assert _status_names(tmp_path, root, "running") == ["base", "svc"]
        for view in ("stopped", "error", "degraded"):
            assert _status_names(tmp_path, root, view) == []

        # stop keeping the bootstrap -> stopped view; restart -> running again
        hp(tmp_path, "--root", root, "fleet", "stop", "svc", "--keep-bootstrap")
        assert _status_names(tmp_path, root, "stopped") == ["svc"]
        assert _status_names(tmp_path, root, "running") == ["base"]
        hp(tmp_path, "--root", root, "fleet", "restart", "svc")
        assert _status_names(tmp_path, root, "running") == ["base", "svc"]

        # watch: foreground health loop writes health.json, single watcher, SIGTERM -> 0
        watch = subprocess.Popen(
            [sys.executable, "-m", "hearthphoenix", "--root", root, "fleet", "watch",
             "--interval", "0.2"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env=_env(), cwd=tmp_path)
        def all_healthy():
            h = hp_json(tmp_path, "--root", root, "fleet", "health")
            ok = all((h.get(n) or {}).get("status") == "healthy" for n in ("svc", "base"))
            return h if ok else None

        health = _wait(all_healthy, timeout=30, step=0.2)
        assert set(health) == {"svc", "base"}
        second = hp(tmp_path, "--root", root, "fleet", "watch", "--interval", "0.2",
                    check=False)
        assert second.returncode == 1 and "watch.lock" in second.stderr
        watch.send_signal(signal.SIGTERM)
        assert watch.wait(timeout=30) == 0, watch.communicate()[1]
        watch = None
        assert not (Path(root) / "watch.lock").exists()

        # ordered shutdown: ascending priority (svc=2 before base=5)
        result = hp_json(tmp_path, "--root", root, "fleet", "shutdown", "--timeout", "10")
        assert result == {"order": ["svc", "base"], "stopped": ["svc", "base"],
                          "skipped": []}
        assert _status_names(tmp_path, root, "stopped") == ["base", "svc"]
        assert _status_names(tmp_path, root, "running") == []
    finally:
        if watch is not None:
            watch.terminate()
            try:
                watch.wait(timeout=10)
            except subprocess.TimeoutExpired:
                watch.kill()
                watch.wait()
        if Path(root).exists():
            hp(tmp_path, "--root", root, "fleet", "stop-all", check=False)


def test_python_dash_m_fleet_module_has_same_surface(tmp_path):
    root = str(tmp_path / "fleet")
    r = subprocess.run([sys.executable, "-m", "hearthphoenix.fleet", "--root", root,
                        "status-running"], capture_output=True, text=True,
                       env=_env(), cwd=tmp_path, timeout=60)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == {}


# -- contract: docs describe the unified CLI ------------------------------------


def _agents_section(title: str, text: str | None = None) -> str:
    """Body of the AGENTS.md section headed exactly *title* (any heading level)."""
    text = (REPO / "AGENTS.md").read_text() if text is None else text
    lines = text.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if line.startswith("#") and line.lstrip("#").strip() == title:
            level = len(line) - len(line.lstrip("#"))
            out = [line]
            for nxt in lines[i + 1:]:
                if nxt.startswith("#") and len(nxt) - len(nxt.lstrip("#")) <= level:
                    break
                out.append(nxt)
            return "".join(out)
    raise AssertionError(f"AGENTS.md has no section {title!r}")


def _choices(parser: argparse.ArgumentParser) -> list[str]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return list(action.choices)
    raise AssertionError("no subcommands")


def doc_check(cli_section: str, env_section: str) -> dict:
    """Contract fixture checker: lists the documented top-level subcommands and
    whether the CLI section matches the shipped argparse; an env-var section
    that omits the fleet root variable is a ``doc-incomplete`` error."""
    if f"`{cli.ROOT_ENV}`" not in env_section:
        return {"error": {"type": "doc-incomplete",
                          "reason": "new env vars must be documented (spec 4.9, 6)"}}
    top = _choices(cli.build_parser())
    listed = [sub for sub in top if f"hearthphoenix {sub}" in cli_section]
    fleet_subs = _choices(cli.build_fleet_parser())
    flags = [flag for flag, _dest, _append in cli.LAUNCH_FLAGS]
    flags += ["--interval", "--keep-bootstrap", "--timeout", "--fifo", "--state"]
    matches = (listed == top
               and all(f"fleet {sub}" in cli_section or f"`{sub}`" in cli_section
                       for sub in fleet_subs)
               and all(flag in cli_section for flag in flags)
               and cli.ROOT_ENV in cli_section)
    return {"subcommands_listed": listed, "matches_shipped": matches}


def test_fixture_cli_documented():
    result = doc_check(_agents_section("Command Line"),
                       _agents_section("Environment Variables"))
    assert result == {"subcommands_listed": ["fleet", "bootstrap", "mcp", "herd"],
                      "matches_shipped": True}


def test_fixture_missing_envvar_doc():
    env = _agents_section("Environment Variables")
    stripped = "".join(line for line in env.splitlines(keepends=True)
                       if cli.ROOT_ENV not in line)
    assert doc_check(_agents_section("Command Line"), stripped) == {
        "error": {"type": "doc-incomplete",
                  "reason": "new env vars must be documented (spec 4.9, 6)"}}


def test_doc_check_notices_undocumented_subcommand(monkeypatch):
    """The checker really compares against argparse: a new, undocumented
    fleet subcommand makes it report a mismatch."""
    real = cli.build_fleet_parser

    def with_extra(*a, **kw):
        parser = real(*a, **kw)
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                action.add_parser("frobnicate")
        return parser

    monkeypatch.setattr(cli, "build_fleet_parser", with_extra)
    result = doc_check(_agents_section("Command Line"),
                       _agents_section("Environment Variables"))
    assert result["matches_shipped"] is False
