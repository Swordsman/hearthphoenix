"""Tests for BootstrapLifecycle's adoption protocol (real bootstraps)."""

from __future__ import annotations

import json
import logging
import os
import signal
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

from hearthphoenix.bootstrap_handle import BootstrapError, BootstrapHandle
from hearthphoenix.bootstrap_lifecycle import (
    BootstrapLifecycle, BootstrapProcessProxy, config_hash)
from hearthphoenix.procid import proc_start_jiffies, same_process

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"),
                                reason="Linux subreaper")

CMD = [sys.executable, "-c", "import time; time.sleep(120)"]
CFG = {"HEARTH_PHOENIX_TRANSPORT": "http", "HP_TEST_A": "1"}


def _st(run_dir: Path) -> dict:
    return json.loads((run_dir / "state.json").read_text())


def _wait(pred, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return
        time.sleep(0.05)
    raise AssertionError("condition not met")


@pytest.fixture
def run_dir(tmp_path):
    rd = tmp_path / "svc"
    yield rd
    # Tear down whatever bootstrap and daemon remain.
    try:
        st = _st(rd)
    except (OSError, ValueError):
        return
    bp = st.get("bootstrap_pid")
    if bp and same_process(bp, None):
        try:
            BootstrapHandle.attach(rd).shutdown(timeout=15)
        except BootstrapError:
            os.kill(bp, signal.SIGKILL)
    d = st.get("daemon") or {}
    st = _st(rd)
    d = st.get("daemon") or d
    if d.get("pid") and same_process(d["pid"], d.get("start_jiffies")):
        os.killpg(d["pgid"], signal.SIGKILL)
        _wait(lambda: not same_process(d["pid"], d.get("start_jiffies")))
    if bp:
        _wait(lambda: not same_process(bp, None))


def _lc(rd, **kw):
    return BootstrapLifecycle(rd, graceful_timeout=2.0, **kw)


def test_fresh_spawn_then_attach_spawns_nothing(run_dir, caplog):
    caplog.set_level(logging.INFO, logger="hearthphoenix.bootstrap_lifecycle")
    lc = _lc(run_dir)
    p1 = lc.spawn(CMD, CFG)
    assert isinstance(p1, BootstrapProcessProxy)
    assert p1.poll() is None and p1.pinned_generation == 1
    st = _st(run_dir)
    assert st["respawn"] == "hold" and st["config_hash"] == config_hash(CFG)
    boot = st["bootstrap_pid"]
    lc.owner.release_owner()
    lc2 = _lc(run_dir)
    with mock.patch.object(BootstrapHandle, "launch") as launch, \
            mock.patch.object(BootstrapHandle, "send") as send:
        p2 = lc2.spawn(CMD, CFG)
    launch.assert_not_called()
    send.assert_not_called()
    assert p2.pid == p1.pid and p2.pinned_generation == 1
    assert _st(run_dir)["bootstrap_pid"] == boot
    assert "attach" in caplog.text


def test_stopped_and_held_dead_take_fifo_spawn(run_dir):
    lc = _lc(run_dir)
    p1 = lc.spawn(CMD, CFG)
    boot = _st(run_dir)["bootstrap_pid"]
    assert lc.kill(p1) is True
    assert _st(run_dir)["status"] == "stopped" and p1.poll() is not None
    with mock.patch.object(BootstrapHandle, "launch") as launch:
        p2 = lc.spawn(CMD, CFG)
    launch.assert_not_called()
    assert p2.pinned_generation == 2 and p2.poll() is None
    os.kill(p2.pid, signal.SIGKILL)
    _wait(lambda: _st(run_dir)["status"] == "held-dead")
    assert p2.poll() == -signal.SIGKILL
    with mock.patch.object(BootstrapHandle, "launch") as launch:
        p3 = lc.spawn(CMD, CFG)
    launch.assert_not_called()
    assert p3.pinned_generation == 3 and p3.poll() is None
    assert _st(run_dir)["bootstrap_pid"] == boot


def test_dead_bootstrap_kills_orphan_and_relaunches(run_dir):
    lc = _lc(run_dir)
    p1 = lc.spawn(CMD, CFG)
    st = _st(run_dir)
    boot, d = st["bootstrap_pid"], st["daemon"]
    os.kill(boot, signal.SIGKILL)
    _wait(lambda: not same_process(boot, None))
    assert same_process(d["pid"], d["start_jiffies"])  # orphan survives
    p2 = lc.spawn(CMD, CFG)
    assert not same_process(d["pid"], d["start_jiffies"])
    st2 = _st(run_dir)
    assert st2["bootstrap_pid"] != boot
    assert p2.pinned_generation == 2 and p2.poll() is None
    assert p1.poll() is not None


def test_config_change_cycles_bootstrap_not_fifo(run_dir):
    lc = _lc(run_dir)
    lc.spawn(CMD, CFG)
    boot = _st(run_dir)["bootstrap_pid"]
    new = dict(CFG, HP_TEST_A="2")
    with mock.patch.object(BootstrapHandle, "spawn") as fifo_spawn:
        p2 = lc.spawn(CMD, new)
    fifo_spawn.assert_not_called()
    st = _st(run_dir)
    assert st["bootstrap_pid"] != boot and st["config_hash"] == config_hash(new)
    env = Path(f"/proc/{p2.pid}/environ").read_bytes().split(b"\0")
    assert b"HP_TEST_A=2" in env


def test_reset_stops_daemon_and_rollback_respawns(run_dir, tmp_path):
    lc = _lc(run_dir)
    lc.spawn(CMD, CFG)
    lc.reset()
    assert _st(run_dir)["status"] == "stopped"
    safe, target = tmp_path / "safe.py", tmp_path / "w.py"
    safe.write_text("good")
    target.write_text("bad")
    p = lc.rollback_and_restart(safe, target, CMD, CFG)
    assert target.read_text() == "good"
    assert p.pinned_generation == 2 and p.poll() is None


def test_second_lifecycle_refused_by_owner_lock(run_dir):
    lc = _lc(run_dir)
    lc.spawn(CMD, CFG)
    rec = json.loads((run_dir / "owner.lock").read_text())
    assert rec["pid"] == os.getpid()
    with pytest.raises(BootstrapError):
        _lc(run_dir).spawn(CMD, CFG)


@pytest.mark.parametrize("t", ["pipe", "pipe_adapter"])
def test_pipe_transports_rejected(run_dir, t, caplog):
    """spec 5.2.18 (F17): a pipe transport is no longer rejected; the worker
    is switched to the socket transport in the run dir with one WARNING."""
    with caplog.at_level(logging.WARNING, logger="hearthphoenix.bootstrap_lifecycle"):
        p = _lc(run_dir).spawn(CMD, {"HEARTH_PHOENIX_TRANSPORT": t})
    assert p.poll() is None
    env = Path(f"/proc/{p.pid}/environ").read_bytes().split(b"\0")
    assert b"HEARTH_PHOENIX_TRANSPORT=socket" in env
    assert f"HEARTH_PHOENIX_SOCKET_PATH={run_dir.absolute() / 'worker.sock'}".encode() in env
    assert any(t in r.getMessage() and "socket" in r.getMessage() for r in caplog.records)


def _synthetic(run_dir: Path, status: str, cfg: dict) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    me = os.getpid()
    (run_dir / "state.json").write_text(json.dumps({
        "bootstrap_pid": me, "status": status,
        "daemon": None if status != "running" else
        {"pid": me, "pgid": me, "start_jiffies": proc_start_jiffies(me), "generation": 4},
        "generation": 4, "respawn": "hold", "restarts": 3, "argv": CMD,
        "config_hash": config_hash(cfg), "reaped": [], "last_exit": None,
        "held_exit": None, "respawn_at": None, "launch_env_hash": "x"}))


@pytest.mark.parametrize("status", ["held-dead", "stopped"])
def test_synthetic_fifo_path_timeout_raises(tmp_path, status):
    _synthetic(tmp_path, status, CFG)
    lc = _lc(tmp_path, spawn_timeout=0.3)
    with mock.patch.object(BootstrapHandle, "send") as send, \
            mock.patch.object(BootstrapHandle, "launch") as launch:
        with pytest.raises(BootstrapError):
            lc.spawn(CMD, CFG)
    launch.assert_not_called()
    assert send.call_args[0][0]["cmd"] == "spawn"
    assert send.call_args[0][0]["expect_generation"] == 4
    assert (tmp_path / "owner.lock").exists()


def test_synthetic_running_attaches(tmp_path):
    _synthetic(tmp_path, "running", CFG)
    with mock.patch.object(BootstrapHandle, "send") as send, \
            mock.patch.object(BootstrapHandle, "launch") as launch:
        p = _lc(tmp_path).spawn(CMD, CFG)
    send.assert_not_called()
    launch.assert_not_called()
    assert p.pinned_generation == 4 and p.pid == os.getpid()


def test_reconfigure_takes_effect_at_next_spawn(tmp_path):
    from hearthphoenix.lifecycle import WorkerLifecycle
    from hearthphoenix.supervisor import Supervisor
    sup = Supervisor(mock.MagicMock(), mock.MagicMock(), WorkerLifecycle(),
                     worker_cmd=CMD)
    lc = _lc(tmp_path)
    sup.reconfigure(lifecycle=lc)
    assert sup.lifecycle is lc
