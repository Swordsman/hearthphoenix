"""Tests for the unified CLI entry point and root dispatcher."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    tomllib = None

from hearthphoenix import cli

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _no_env(monkeypatch):
    monkeypatch.delenv(cli.ROOT_ENV, raising=False)


def _pyproject():
    if tomllib is None:
        pytest.skip("tomllib needs Python 3.11+")
    with open(REPO / "pyproject.toml", "rb") as f:
        return tomllib.load(f)


def test_console_script_declared():
    assert _pyproject()["project"]["scripts"]["hearthphoenix"] == "hearthphoenix.cli:main"


def test_minor_version_bump():
    major, minor, patch = map(int, _pyproject()["project"]["version"].split("."))
    assert (major, minor, patch) == (0, 3, 0)


def test_entry_point_resolves():
    from importlib.metadata import EntryPoint
    ep = EntryPoint("hearthphoenix", "hearthphoenix.cli:main", "console_scripts")
    assert ep.load() is cli.main


def test_python_dash_m_help():
    env = dict(os.environ, PYTHONPATH=str(REPO))
    r = subprocess.run([sys.executable, "-m", "hearthphoenix", "--help"],
                       capture_output=True, text=True, env=env, timeout=60)
    assert r.returncode == 0 and "fleet" in r.stdout and "herd" in r.stdout


def test_python_dash_m_unknown_is_usage_error():
    env = dict(os.environ, PYTHONPATH=str(REPO))
    r = subprocess.run([sys.executable, "-m", "hearthphoenix", "frobnicate"],
                       capture_output=True, text=True, env=env, timeout=60)
    assert r.returncode == 2


@pytest.mark.parametrize("argv,code", [(["--help"], 0), (["frobnicate"], 2), ([], 2)])
def test_fixtures_exit_codes(argv, code, capsys):
    assert cli.main(argv) == code


def test_resolve_root_precedence():
    assert cli.resolve_root("/a", {cli.ROOT_ENV: "/b"}) == Path("/a")
    assert cli.resolve_root(None, {cli.ROOT_ENV: "/b"}) == Path("/b")
    assert cli.resolve_root(None, {}) is None
    assert cli.resolve_root(None, {cli.ROOT_ENV: ""}) is None


@pytest.fixture
def fake_fleet(monkeypatch):
    calls = []
    from hearthphoenix import fleet
    monkeypatch.setattr(fleet, "main", lambda argv: calls.append(argv) or 0)
    return calls


@pytest.mark.parametrize("cmd", [["fleet", "list"], ["herd"]])
def test_missing_root_is_usage_error(cmd, capsys):
    assert cli.main(cmd) == 2
    assert cli.ROOT_ENV in capsys.readouterr().err


def test_bootstrap_sugar_missing_root_is_usage_error(capsys):
    assert cli.main(["bootstrap", "svc", "--", "sleep", "1"]) == 2


def test_env_root_used(monkeypatch, fake_fleet):
    monkeypatch.setenv(cli.ROOT_ENV, "/envroot")
    assert cli.main(["fleet", "list"]) == 0
    assert fake_fleet == [["--root", "/envroot", "list"]]


@pytest.mark.parametrize("argv", [["--root", "/flag", "fleet", "list"],
                                  ["fleet", "--root", "/flag", "list"]])
def test_explicit_root_wins(monkeypatch, fake_fleet, argv):
    monkeypatch.setenv(cli.ROOT_ENV, "/envroot")
    assert cli.main(argv) == 0
    assert fake_fleet == [["--root", "/flag", "list"]]


def test_bootstrap_sugar_routes_to_fleet_launch(fake_fleet):
    assert cli.main(["--root", "/r", "bootstrap", "svc", "--", "sleep", "5"]) == 0
    assert fake_fleet == [["--root", "/r", "launch", "svc", "sleep", "5"]]


def test_bootstrap_raw_mode(monkeypatch):
    from hearthphoenix import bootstrap
    seen = []
    monkeypatch.setattr(bootstrap, "main", lambda argv: seen.append(argv) or 0)
    argv = ["--fifo", "/f", "--state", "/s", "--", "sleep", "1"]
    assert cli.main(["bootstrap", *argv]) == 0
    assert seen == [argv]


def test_mcp_routes(monkeypatch):
    from hearthphoenix import mcp_server
    seen = []
    monkeypatch.setattr(mcp_server, "main", lambda argv: seen.append(argv) or 0)
    assert cli.main(["mcp", "pkg.mod:Cls"]) == 0
    assert seen == [["pkg.mod:Cls"]]


def test_herd_serves_fleet_manager(monkeypatch, tmp_path):
    # cli herd delegates to herd.main, whose server is herd.HerdServer
    # (an McpWorkerServer); stub its blocking loop and record the worker.
    from hearthphoenix import herd
    served = []
    monkeypatch.setattr(herd.HerdServer, "serve",
                        lambda self, **kw: served.append(self.worker))
    assert cli.main(["herd", "--root", str(tmp_path)]) == 0
    assert type(served[0]).__name__ == "FleetManager"
    assert Path(served[0].root) == tmp_path


def test_operational_failure_is_exit_1(monkeypatch, capsys):
    from hearthphoenix import fleet

    def boom(argv):
        raise RuntimeError("bad thing")

    monkeypatch.setattr(fleet, "main", boom)
    assert cli.main(["--root", "/r", "fleet", "list"]) == 1
    assert "bad thing" in capsys.readouterr().err


def test_delegate_usage_error_is_exit_2(tmp_path, capsys):
    assert cli.main(["--root", str(tmp_path), "fleet", "nosuchcmd"]) == 2
