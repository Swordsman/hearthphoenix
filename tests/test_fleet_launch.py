"""Unit tests for FleetManager.launch: mutex, meta.json, passthrough."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from hearthphoenix import fleet as fleet_mod
from hearthphoenix.bootstrap_handle import BootstrapError, BootstrapHandle
from hearthphoenix.fleet import FleetManager


class FakeHandle:
    def __init__(self, alive=True):
        self.alive = alive
        self.proc = None

    def bootstrap_alive(self):
        return self.alive


@pytest.fixture
def captured(monkeypatch):
    calls = []

    def fake_launch(cmd, run_dir, **kw):
        calls.append({"cmd": cmd, "run_dir": run_dir, **kw})
        return FakeHandle()
    monkeypatch.setattr(BootstrapHandle, "launch", staticmethod(fake_launch))
    return calls


def test_meta_json_full_contents(tmp_path, captured, monkeypatch):
    monkeypatch.setenv("HP_BASE", "b")
    f = FleetManager(tmp_path / "root")
    f.launch("svcA", ["sleep", "1"], graceful_timeout=2, group="web",
             priority=10, respawn="hold",
             health={"type": "heartbeat-file", "path": "/run/svc/hb",
                     "max_age": 30.0},
             env={"X": "1"}, cwd="rel")
    meta = json.loads((tmp_path / "root/svcA/meta.json").read_text())
    assert meta == {
        "group": "web", "priority": 10,
        "health": {"type": "heartbeat-file", "path": "/run/svc/hb",
                   "max_age": 30.0},
        "daemon_cmd": ["sleep", "1"], "graceful_timeout": 2.0,
        "respawn": "hold", "env": {"X": "1"},
        "cwd": str(Path("rel").absolute()),
    }
    c = captured[0]
    assert c["respawn"] == "hold"
    assert c["env"]["X"] == "1" and c["env"]["HP_BASE"] == "b"
    assert c["cwd"] == str(Path("rel").absolute())


def test_meta_defaults(tmp_path, captured):
    f = FleetManager(tmp_path / "root")
    f.launch("s", ["true"])
    meta = json.loads((tmp_path / "root/s/meta.json").read_text())
    assert meta["group"] is None and meta["priority"] == 0
    assert meta["health"] is None and meta["env"] is None
    assert meta["cwd"] is None and meta["respawn"] == "auto"
    assert captured[0]["env"] is None and captured[0]["cwd"] is None


def test_meta_written_atomically(tmp_path, captured, monkeypatch):
    renames = []
    real = os.rename
    monkeypatch.setattr(fleet_mod.os, "rename",
                        lambda a, b: (renames.append((a, b)), real(a, b)))
    FleetManager(tmp_path / "root").launch("s", ["true"])
    src, dst = renames[0]
    assert Path(dst).name == "meta.json"
    assert Path(src).parent == Path(dst).parent


def test_dirs_0700(tmp_path, captured):
    old = os.umask(0)
    try:
        FleetManager(tmp_path / "root").launch("s", ["true"])
    finally:
        os.umask(old)
    for d in (tmp_path / "root", tmp_path / "root/s"):
        assert stat.S_IMODE(d.stat().st_mode) == 0o700


def test_live_bootstrap_errors(tmp_path, captured):
    f = FleetManager(tmp_path / "root")
    f.launch("s", ["true"])
    with pytest.raises(BootstrapError,
                       match="service dir exists with a live bootstrap"):
        f.launch("s", ["true"])


def test_dead_bootstrap_reconciled(tmp_path, captured):
    root = tmp_path / "root"
    (root / "s").mkdir(parents=True)
    (root / "s/state.json").write_text(json.dumps(
        {"status": "running", "bootstrap_pid": 2 ** 22 + 7, "daemon": None}))
    (root / "s/stale").write_text("x")
    f = FleetManager(root)
    f.launch("s", ["true"])
    assert not (root / "s/stale").exists()
    assert (root / "s/meta.json").exists()
    assert [p.name for p in root.iterdir()] == ["s"]


def test_fresh_dir_without_state_is_launch_in_progress(tmp_path, captured):
    root = tmp_path / "root"
    (root / "s").mkdir(parents=True)
    with pytest.raises(BootstrapError, match="launch in progress"):
        FleetManager(root).launch("s", ["true"])


def test_invalid_args(tmp_path, captured, caplog):
    """spec 5.2.18 (F17): a bad respawn or priority warns and uses the
    default; an invalid service name is still refused (it would act outside
    the fleet root)."""
    import logging
    f = FleetManager(tmp_path / "root")
    with caplog.at_level(logging.WARNING, logger="hearthphoenix.fleet"):
        f.launch("s", ["true"], respawn="sometimes")
        f.launch("t", ["true"], priority="x")
    meta_s = json.loads((tmp_path / "root" / "s" / "meta.json").read_text())
    meta_t = json.loads((tmp_path / "root" / "t" / "meta.json").read_text())
    assert meta_s["respawn"] == "auto" and meta_t["priority"] == 0
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "'sometimes'" in text and "'x'" in text
    with pytest.raises(ValueError):
        f.launch("../x", ["true"])


def test_hold_inertness_documented():
    doc = FleetManager.launch.__doc__
    assert "hold" in doc and "INERT" in doc and "0700" in doc
