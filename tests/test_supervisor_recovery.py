"""Tests for interrupted-update recovery, atomic dir replacement, superseded procs."""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from unittest import mock

import pytest

from hearthphoenix import snapshot as snapmod
from hearthphoenix.health import HealthResult, HealthStatus
from hearthphoenix.snapshot import SnapshotManager, replace_path
from hearthphoenix.supervisor import Supervisor


class FakeProc:
    def __init__(self, pid: int = 4242, alive: bool = True) -> None:
        self.pid = pid
        self.returncode = None if alive else 1
        self._alive = alive

    def poll(self):
        return None if self._alive else self.returncode

    def die(self, code: int = 1) -> None:
        self._alive = False
        self.returncode = code


class FakeLifecycle:
    def __init__(self, events: list) -> None:
        self.events = events
        self.spawned: list[FakeProc] = []
        self.reset_calls = 0
        self.rollback_calls = 0
        self.healthy = True

    def spawn(self, cmd, config):
        self.events.append("spawn")
        p = FakeProc(pid=1000 + len(self.spawned))
        self.spawned.append(p)
        return p

    def kill(self, proc, graceful_timeout=5.0):
        self.events.append("kill")
        proc.die(-15)
        return True

    def reset(self):
        self.events.append("reset")
        self.reset_calls += 1

    def await_healthy(self, fn, timeout=10.0, retries=5):
        st = HealthStatus.HEALTHY if self.healthy else HealthStatus.UNHEALTHY
        return HealthResult(status=st, message="")

    def rollback_and_restart(self, safe, target, cmd, config):
        self.rollback_calls += 1
        return self.spawn(cmd, config)


def make_sup(tmp_path: Path, worker: Path, events: list | None = None):
    events = events if events is not None else []
    transport = mock.MagicMock()
    transport.configure.return_value = {}
    del transport.set_process
    snaps = SnapshotManager(tmp_path / "snaps")
    lc = FakeLifecycle(events)
    sup = Supervisor(
        transport, snaps, lc, health_check=lambda: HealthResult(HealthStatus.HEALTHY, ""),
        worker_cmd=["x"], worker_path=worker,
    )
    return sup, snaps, lc


def intent(snaps: SnapshotManager) -> Path:
    return snaps.snapshot_dir / "update.intent"


def test_update_writes_intent_before_stopping_old_worker(tmp_path):
    worker = tmp_path / "w.py"
    worker.write_text("x = 1\n")
    new = tmp_path / "new.py"
    new.write_text("x = 2\n")
    events: list = []
    sup, snaps, lc = make_sup(tmp_path, worker, events)
    sup.start()
    try:
        seen = {}
        orig_kill = lc.kill

        def kill(proc, graceful_timeout=5.0):
            if "data" not in seen and intent(snaps).exists():
                seen["data"] = json.loads(intent(snaps).read_text())
            return orig_kill(proc, graceful_timeout)

        lc.kill = kill
        before = time.time()
        res = sup.update(new)
        assert res["action"] == "commit"
        d = seen["data"]
        assert d["source"].endswith("new.py") and d["pid"] == os.getpid()
        assert before - 1 <= d["started_at"] <= time.time()
        assert not intent(snaps).exists()
        assert worker.read_text() == "x = 2\n"
    finally:
        sup.stop()


def test_update_rollback_removes_intent(tmp_path):
    worker = tmp_path / "w.py"
    worker.write_text("x = 1\n")
    new = tmp_path / "new.py"
    new.write_text("x = 2\n")
    sup, snaps, lc = make_sup(tmp_path, worker)
    sup.start()
    try:
        lc.healthy = False
        sup.health_check = None
        res = sup.update(new)
        assert res["success"] is False
        assert not intent(snaps).exists()
    finally:
        sup.stop()


def test_update_exception_midway_removes_intent(tmp_path):
    worker = tmp_path / "w.py"
    worker.write_text("x = 1\n")
    new = tmp_path / "new.py"
    new.write_text("x = 2\n")
    sup, snaps, lc = make_sup(tmp_path, worker)
    sup.start()
    try:
        def boom(cmd, config):
            assert intent(snaps).exists()
            raise RuntimeError("boom")
        lc.spawn = boom
        with pytest.raises(RuntimeError):
            sup.update(new)
        assert not intent(snaps).exists()
    finally:
        sup.stop()


def test_restart_after_interrupted_update(tmp_path, caplog):
    """Fixture restart-after-interrupted-update."""
    worker = tmp_path / "w.py"
    worker.write_text("safe\n")
    events: list = []
    sup, snaps, lc = make_sup(tmp_path, worker, events)
    snaps.promote(snaps.snapshot(worker))
    worker.write_text("half-applied\n")
    intent(snaps).write_text(json.dumps({"source": "s", "pid": 1, "started_at": 0.0}))
    with caplog.at_level(logging.WARNING, logger="hearthphoenix.supervisor"):
        sup.start()
    try:
        assert worker.read_text() == "safe\n"
        assert not intent(snaps).exists()
        assert lc.reset_calls == 1
        assert events.index("reset") < events.index("spawn")
        assert any(r.levelno == logging.WARNING and "Interrupted update" in r.message
                   for r in caplog.records)
    finally:
        sup.stop()


def test_start_without_marker_does_not_reset(tmp_path):
    worker = tmp_path / "w.py"
    worker.write_text("v\n")
    sup, snaps, lc = make_sup(tmp_path, worker)
    sup.start()
    try:
        assert lc.reset_calls == 0
    finally:
        sup.stop()


def test_replace_path_directory(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.py").write_text("new")
    tgt = tmp_path / "app"
    tgt.mkdir()
    (tgt / "a.py").write_text("old")
    (tgt / "stale.py").write_text("x")
    replace_path(src, tgt)
    assert (tgt / "a.py").read_text() == "new"
    assert not (tgt / "stale.py").exists()
    assert not (tmp_path / "app.hp-prev").exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["app", "src"]


def test_replace_path_interrupted_between_renames(tmp_path, monkeypatch):
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.py").write_text("new")
    tgt = tmp_path / "app"
    tgt.mkdir()
    (tgt / "a.py").write_text("old")
    prev = tmp_path / "app.hp-prev"
    real_rename = os.rename
    calls = []

    def rename(a, b):
        calls.append((a, b))
        # invariant at every step: target or .hp-prev exists
        assert tgt.exists() or prev.exists()
        if len(calls) == 2:
            raise OSError("interrupted")
        return real_rename(a, b)

    monkeypatch.setattr(snapmod.os, "rename", rename)
    with pytest.raises(OSError):
        replace_path(src, tgt)
    assert tgt.exists() or prev.exists()
    assert (prev / "a.py").read_text() == "old"


def test_replace_path_file(tmp_path):
    src = tmp_path / "s.py"
    src.write_text("new")
    tgt = tmp_path / "t.py"
    tgt.write_text("old")
    with mock.patch.object(snapmod.os, "replace", wraps=os.replace) as rep:
        replace_path(src, tgt)
    assert rep.called
    assert tgt.read_text() == "new"


def test_restore_directory_uses_atomic_replace(tmp_path):
    d = tmp_path / "app"
    d.mkdir()
    (d / "m.py").write_text("safe")
    snaps = SnapshotManager(tmp_path / "snaps")
    snaps.promote(snaps.snapshot(d))
    (d / "m.py").write_text("bad")
    snaps.restore(d)
    assert (d / "m.py").read_text() == "safe"
    assert not (tmp_path / "app.hp-prev").exists()


def _wait(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_superseded_not_crash(tmp_path, caplog):
    """Fixture superseded-not-crash."""
    worker = tmp_path / "w.py"
    worker.write_text("v\n")
    sup, snaps, lc = make_sup(tmp_path, worker)
    sup.start()
    try:
        crashes = sup._crash_detector.crash_count
        proc = lc.spawned[0]
        proc.superseded = True
        with caplog.at_level(logging.INFO, logger="hearthphoenix.supervisor"):
            proc.die(0)
            assert _wait(lambda: len(lc.spawned) == 2)
        assert sup._crash_detector.crash_count - crashes == 0
        assert lc.rollback_calls == 0
        assert sup._proc is lc.spawned[1]
        assert any(r.levelno == logging.INFO and "superseded" in r.message
                   for r in caplog.records)
    finally:
        sup.stop()


def test_plain_exit_still_crash(tmp_path):
    """A plain exit is a failure: the ladder's restart rung respawns the current code (F16)."""
    worker = tmp_path / "w.py"
    worker.write_text("v\n")
    sup, snaps, lc = make_sup(tmp_path, worker)
    sup.start()
    try:
        lc.spawned[0].die(1)
        assert _wait(lambda: len(lc.spawned) == 2)
        assert lc.rollback_calls == 0
        assert sup._crash_detector.crash_count >= 1
        assert sup.status()["recovery"]["rung"] == "restart"
        assert sup.status()["recovery"]["engaged"] is True
    finally:
        sup.stop()
