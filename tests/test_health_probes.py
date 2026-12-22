"""Tests for the declarative health probes in hearthphoenix.fleet_health."""

from __future__ import annotations

import json
import os
import sys
import time

import pytest

from hearthphoenix.fleet_health import make_probe, run_probe
from hearthphoenix.health import HealthResult, HealthStatus
from hearthphoenix.procid import proc_start_jiffies

H, U = HealthStatus.HEALTHY, HealthStatus.UNHEALTHY


def _write_state(d, pid, start):
    # Both the current keys and the F0 schema shape, so the pid probe is
    # exercised whichever schema the bootstrap handle reads.
    st = {"status": "running", "daemon_pid": pid, "daemon_start": start,
          "daemon": {"pid": pid, "pgid": pid, "start_jiffies": start, "generation": 1},
          "generation": 1}
    (d / "state.json").write_text(json.dumps(st))


# -- contract fixtures -----------------------------------------------------

def test_fixture_cmd_exit_0(tmp_path):
    r = run_probe({"kind": "cmd", "argv": ["true"]}, tmp_path)
    assert isinstance(r, HealthResult) and r.status is H


def test_fixture_cmd_exit_1(tmp_path):
    r = run_probe({"kind": "cmd", "argv": ["false"]}, tmp_path)
    assert r.status is U  # a status, not an exception


# -- pid ---------------------------------------------------------------------

def test_pid_default_when_no_spec_healthy(tmp_path):
    _write_state(tmp_path, os.getpid(), proc_start_jiffies(os.getpid()))
    assert run_probe(None, tmp_path).status is H
    assert run_probe({"type": "pid"}, tmp_path).status is H


def test_pid_reused_identity_is_unhealthy(tmp_path):
    _write_state(tmp_path, os.getpid(), proc_start_jiffies(os.getpid()) + 1)
    assert run_probe({"type": "pid"}, tmp_path).status is U


def test_pid_no_state_is_unhealthy(tmp_path):
    assert run_probe({"type": "pid"}, tmp_path).status is U


# -- heartbeat-file --------------------------------------------------------

def test_heartbeat_fresh_and_stale(tmp_path):
    hb = tmp_path / "hb"
    hb.write_text("ok")
    spec = {"type": "heartbeat-file", "path": str(hb), "max_age": 5.0}
    assert run_probe(spec, tmp_path).status is H
    old = time.time() - 60
    os.utime(hb, (old, old))
    assert run_probe(spec, tmp_path).status is U


def test_heartbeat_missing_and_relative(tmp_path):
    spec = {"type": "heartbeat-file", "path": "hb", "max_age": 5.0}
    assert run_probe(spec, tmp_path).status is U
    (tmp_path / "hb").write_text("")
    assert run_probe(spec, tmp_path).status is H


def test_heartbeat_contents_irrelevant(tmp_path):
    # healthy = fresh mtime only, regardless of the file saying "unhealthy"
    (tmp_path / "hb").write_text("unhealthy")
    spec = {"type": "heartbeat-file", "path": "hb", "max_age": 5.0}
    assert run_probe(spec, tmp_path).status is H


# -- cmd -----------------------------------------------------------------------

def test_cmd_env_and_cwd(tmp_path):
    out = tmp_path / "out.json"
    code = ("import json,os,sys; json.dump({'cwd': os.getcwd(), "
            "'state': os.environ.get('HEARTH_PHOENIX_BOOTSTRAP_STATE')}, "
            f"open({str(out)!r}, 'w'))")
    r = run_probe({"type": "cmd", "argv": [sys.executable, "-c", code], "timeout": 10.0},
                  tmp_path)
    assert r.status is H
    got = json.loads(out.read_text())
    assert os.path.realpath(got["cwd"]) == os.path.realpath(tmp_path)
    assert got["state"] == str(tmp_path / "state.json")


def test_cmd_nonzero_and_timeout_and_missing(tmp_path):
    exit3 = [sys.executable, "-c", "raise SystemExit(3)"]
    assert run_probe({"type": "cmd", "argv": exit3}, tmp_path).status is U
    slow = [sys.executable, "-c", "import time; time.sleep(30)"]
    t0 = time.monotonic()
    assert run_probe({"type": "cmd", "argv": slow, "timeout": 0.5}, tmp_path).status is U
    assert time.monotonic() - t0 < 10
    missing = {"type": "cmd", "argv": [str(tmp_path / "nope")]}
    assert run_probe(missing, tmp_path).status is U


# -- validation --------------------------------------------------------------

@pytest.mark.parametrize("spec", [
    {"type": "http"},
    {"type": "cmd", "argv": []},
    {"type": "cmd", "argv": "true"},
    {"type": "cmd", "argv": ["true"], "timeout": 0},
    {"type": "heartbeat-file", "max_age": 1.0},
    {"type": "heartbeat-file", "path": "hb", "max_age": "1"},
    "pid",
])
def test_invalid_specs_rejected(spec):
    with pytest.raises(ValueError):
        make_probe(spec)
