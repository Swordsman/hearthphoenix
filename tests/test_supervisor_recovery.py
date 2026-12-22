"""Tests for interrupted-update recovery, atomic dir replacement, superseded procs."""

from __future__ import annotations

import errno
import json
import logging
import os
import sys
import time
import warnings
from pathlib import Path
from unittest import mock

import pytest

from hearthphoenix import snapshot as snapmod
from hearthphoenix.health import HealthResult, HealthStatus
from hearthphoenix.recovery import Failure, Ladder, RecoveryPolicy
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


# -- F16 recovery ladder (R.recovery.supervisor) ------------------------------


FAST = {"restart_tries": 1, "stable_after": 0.4, "reprobe_interval": 0.4,
        "quick_death": 10.0, "post_change_window": 120.0}


class RecordingLifecycle(FakeLifecycle):
    """FakeLifecycle that really restores files and records each restore source."""

    def __init__(self, events: list) -> None:
        super().__init__(events)
        self.sources: list[str] = []
        self.spawn_error: BaseException | None = None

    def spawn(self, cmd, config):
        if self.spawn_error is not None:
            self.events.append("spawn-error")
            raise self.spawn_error
        return super().spawn(cmd, config)

    def rollback_and_restart(self, safe, target, cmd, config):
        self.sources.append(Path(safe).read_text())
        replace_path(safe, target)
        self.rollback_calls += 1
        return self.spawn(cmd, config)


def make_ladder_sup(tmp_path: Path, worker: Path, recovery: dict | None = None,
                    **kw):
    events: list = []
    transport = mock.MagicMock()
    transport.configure.return_value = {}
    del transport.set_process
    snaps = SnapshotManager(tmp_path / "snaps")
    lc = RecordingLifecycle(events)
    sup = Supervisor(
        transport, snaps, lc, health_check=lambda: HealthResult(HealthStatus.HEALTHY, ""),
        worker_cmd=[sys.executable], worker_path=worker,
        recovery=dict(FAST if recovery is None else recovery), cooldown_seconds=0.0, **kw,
    )
    return sup, snaps, lc


def read_events(snaps: SnapshotManager) -> list[dict]:
    path = snaps.snapshot_dir / "events.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def names(snaps: SnapshotManager) -> list[str]:
    return [e["event"] for e in read_events(snaps)]


def test_promote_appends_promoted_at(tmp_path):
    f = tmp_path / "w.py"
    f.write_text("v1")
    snaps = SnapshotManager(tmp_path / "snaps")
    s1 = snaps.snapshot(f)
    before = time.time()
    snaps.promote(s1)
    snaps.promote(s1)
    meta = json.loads((snaps.snapshot_dir / "snapshots.json").read_text())[s1.name]
    assert len(meta["promoted_at"]) == 2
    assert all(before - 1 <= t <= time.time() for t in meta["promoted_at"])
    assert SnapshotManager(tmp_path / "snaps").promoted_history() == []  # only the safe one


def test_promoted_history_newest_first_excludes_safe(tmp_path):
    f = tmp_path / "w.py"
    snaps = SnapshotManager(tmp_path / "snaps")
    made = []
    for v in ("v1", "v2", "v3"):
        f.write_text(v)
        s = snaps.snapshot(f)
        snaps.promote(s)
        made.append(s)
        time.sleep(0.01)
    f.write_text("never-promoted")
    snaps.snapshot(f)
    hist = snaps.promoted_history()
    assert [s.snapshot_path.read_text() for s in hist] == ["v2", "v1"]
    assert made[2].name not in [s.name for s in hist]


def test_reserved_files_are_not_snapshots(tmp_path):
    snaps = SnapshotManager(tmp_path / "snaps")
    for n in ("recovery.json", "events.jsonl", "hook.log", "update.intent",
              ".recovery.json.1.tmp", "events.jsonl.tmp"):
        (snaps.snapshot_dir / n).write_text("{}")
    assert snaps.list_snapshots() == []
    (snaps.snapshot_dir / "snapshots.json").unlink(missing_ok=True)
    assert SnapshotManager(tmp_path / "snaps").list_snapshots() == []


def test_deprecated_crash_kwargs_map_with_warning(tmp_path):
    worker = tmp_path / "w.py"
    worker.write_text("x\n")
    with pytest.warns(DeprecationWarning, match="crash_threshold"):
        sup = Supervisor(mock.MagicMock(), SnapshotManager(tmp_path / "s1"),
                         FakeLifecycle([]), worker_cmd=["x"], worker_path=worker,
                         crash_threshold=5, crash_window=7.0)
    assert sup._policy.restart_tries == 5
    assert sup._policy.quick_death == 7.0 and sup._policy.post_change_window == 7.0
    with pytest.warns(DeprecationWarning):
        sup = Supervisor(mock.MagicMock(), SnapshotManager(tmp_path / "s2"),
                         FakeLifecycle([]), worker_cmd=["x"], worker_path=worker,
                         crash_threshold=5, recovery={"restart_tries": 2})
    assert sup._policy.restart_tries == 2  # recovery wins over the deprecated kwarg
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        sup = Supervisor(mock.MagicMock(), SnapshotManager(tmp_path / "s3"),
                         FakeLifecycle([]), worker_cmd=["x"], worker_path=worker)
    assert sup._policy == RecoveryPolicy()


def test_bad_recovery_config_warns_and_defaults(tmp_path, caplog):
    worker = tmp_path / "w.py"
    worker.write_text("x\n")
    with caplog.at_level(logging.WARNING, logger="hearthphoenix.recovery"):
        sup = Supervisor(mock.MagicMock(), SnapshotManager(tmp_path / "s"),
                         FakeLifecycle([]), worker_cmd=["x"], worker_path=worker,
                         recovery={"restart_tries": -1, "ladder": ["restart", "bogus"],
                                   "zzz": 1})
    assert sup._policy.restart_tries == 3
    assert sup._policy.ladder == ("restart", "quarantine")
    assert len([r for r in caplog.records if r.levelno == logging.WARNING
                and r.name == "hearthphoenix.recovery"]) == 3
    with caplog.at_level(logging.WARNING):
        Supervisor(mock.MagicMock(), SnapshotManager(tmp_path / "s2"), FakeLifecycle([]),
                   worker_cmd=["x"], worker_path=worker, recovery="nonsense")  # type: ignore[arg-type]


def test_status_reports_recovery_and_persists(tmp_path):
    worker = tmp_path / "w.py"
    worker.write_text("v\n")
    sup, snaps, lc = make_ladder_sup(tmp_path, worker)
    sup.start()
    try:
        st = sup.status()["recovery"]
        assert st["rung"] == "restart" and st["engaged"] is False
        lc.spawned[0].die(1)
        assert _wait(lambda: len(lc.spawned) == 2)
        on_disk = json.loads((snaps.snapshot_dir / "recovery.json").read_text())
        assert on_disk["rung"] == "restart" and on_disk["attempts"] == 1
        assert sup.status()["recovery"]["engaged"] is True
        assert names(snaps)[:1] == ["failure"]
        # stable for stable_after -> recovered, ladder reset
        assert _wait(lambda: "recovered" in names(snaps))
        assert sup.status()["recovery"]["engaged"] is False
    finally:
        sup.stop()


def test_ladder_resumes_same_rung_after_restart(tmp_path):
    """A new Supervisor on the same snapshot dir continues from the persisted rung."""
    worker = tmp_path / "w.py"
    worker.write_text("v\n")
    snapdir = tmp_path / "snaps"
    snapdir.mkdir()
    pol = RecoveryPolicy.from_config(FAST, source="t")
    lad = Ladder(pol)
    lad.on_failure(Failure(1.0, 1, None, 0.1, False, None), lambda r: True)
    assert lad.rung == "restart" and lad.state()["attempts"] == 1
    (snapdir / "recovery.json").write_text(json.dumps(lad.state()))
    sup, snaps, lc = make_ladder_sup(tmp_path, worker)
    assert sup.status()["recovery"] == lad.state()
    sup.start()
    try:
        lc.spawned[0].die(1)
        # restart's single try is used up -> skipped, next rung is rollback
        assert _wait(lambda: lc.rollback_calls == 1)
        ev = read_events(snaps)
        assert any(e["event"] == "rung_skipped" and e["rung"] == "restart" for e in ev)
        assert any(e["event"] == "escalate" and e["rung"] == "rollback" for e in ev)
    finally:
        sup.stop()


def test_quarantined_state_resumes_without_spawning(tmp_path):
    worker = tmp_path / "w.py"
    worker.write_text("v\n")
    snapdir = tmp_path / "snaps"
    snapdir.mkdir()
    state = {"version": 1, "rung": "quarantine", "rung_index": 4, "attempts": 1,
             "engaged": True, "failure_class": "quick_death",
             "quarantined_since": time.time(), "last_reprobe": None}
    (snapdir / "recovery.json").write_text(json.dumps(state))
    sup, snaps, lc = make_ladder_sup(tmp_path, worker,
                                     recovery={**FAST, "reprobe_interval": 60.0})
    sup.start()
    try:
        assert sup.state == "quarantined"
        assert lc.spawned == [] and lc.reset_calls == 1
        assert sup.status()["worker_status"] == "not_running"
        time.sleep(0.5)
        assert lc.spawned == []
    finally:
        sup.stop()


def test_exit_127_enters_at_rollback(tmp_path):
    worker = tmp_path / "w.py"
    worker.write_text("v\n")
    sup, snaps, lc = make_ladder_sup(tmp_path, worker)
    sup.start()
    try:
        lc.spawned[0].die(127)
        assert _wait(lambda: lc.rollback_calls == 1)
        assert len(lc.spawned) == 2  # no plain restart came first
        fail = read_events(snaps)[0]
        assert fail["event"] == "failure" and fail["failure_class"] == "not_found"
    finally:
        sup.stop()


def test_spawn_enoent_escalates_to_quarantine_then_reprobe_skipped(tmp_path):
    """Spawn failures are failures; NOT_FOUND reprobes are skipped while the executable is missing."""
    worker = tmp_path / "w.py"
    worker.write_text("v\n")
    sup, snaps, lc = make_ladder_sup(tmp_path, worker)
    sup.start()
    try:
        sup.worker_cmd = [str(tmp_path / "missing-binary")]
        lc.spawn_error = FileNotFoundError(errno.ENOENT, "nope")
        lc.spawned[0].die(1)
        assert _wait(lambda: sup.state == "quarantined")
        assert _wait(lambda: "reprobe_skipped" in names(snaps), timeout=5.0)
        assert sup.status()["recovery"]["failure_class"] == "not_found"
        assert "unrecoverable" not in json.dumps(read_events(snaps))
        # executable appears: next reprobe makes a trial
        lc.spawn_error = None
        exe = tmp_path / "missing-binary"
        exe.write_text("#!/bin/sh\n")
        assert _wait(lambda: "reprobe" in names(snaps), timeout=5.0)
        assert _wait(lambda: "recovered" in names(snaps), timeout=5.0)
        assert sup.state == "running"
    finally:
        sup.stop()


def test_older_never_restores_current_safe(tmp_path):
    worker = tmp_path / "w.py"
    worker.write_text("v1")
    sup, snaps, lc = make_ladder_sup(tmp_path, worker, recovery={**FAST, "stable_after": 60.0})
    sup.start()  # auto-start promotes v1
    try:
        new = tmp_path / "v2.py"
        new.write_text("v2")
        assert sup.update(new)["action"] == "commit"  # promotes v2
        for _ in range(3):  # rollback (v2 again), older #1 (v1), then quarantine
            n = len(lc.spawned)
            lc.spawned[-1].die(1)
            assert _wait(lambda: len(lc.spawned) > n or sup.state == "quarantined")
        assert _wait(lambda: sup.state == "quarantined")
        assert lc.sources == ["v2", "v1"]  # older used v1 only, never the safe v2 again
        ev = read_events(snaps)
        assert any(e["event"] == "rung_skipped" and e["rung"] == "older"
                   and e["detail"] == {"reason": "unavailable"} for e in ev)
    finally:
        sup.stop()


def test_update_commit_rearms(tmp_path):
    worker = tmp_path / "w.py"
    worker.write_text("v1")
    sup, snaps, lc = make_ladder_sup(tmp_path, worker, recovery={**FAST, "stable_after": 60.0})
    sup.start()
    try:
        lc.spawned[0].die(1)
        assert _wait(lambda: len(lc.spawned) == 2)
        assert sup.status()["recovery"]["engaged"] is True
        new = tmp_path / "v2.py"
        new.write_text("v2")
        assert sup.update(new)["action"] == "commit"
        assert sup.status()["recovery"]["engaged"] is False
        assert names(snaps)[-1] == "rearm"
        on_disk = json.loads((snaps.snapshot_dir / "recovery.json").read_text())
        assert on_disk["engaged"] is False and on_disk["last_change_at"] is not None
        # a failure right after the change is post_change and enters at rollback
        lc.spawned[-1].die(1)
        assert _wait(lambda: lc.rollback_calls >= 1)
        fails = [e for e in read_events(snaps) if e["event"] == "failure"]
        assert fails[-1]["failure_class"] == "post_change"
    finally:
        sup.stop()


def _clean_setup(tmp_path: Path):
    worker = tmp_path / "app" / "w.py"
    worker.parent.mkdir()
    worker.write_text("v")
    state = tmp_path / "app" / "state"
    (state / "sub").mkdir(parents=True)
    (state / "sub" / "x").write_text("x")
    (state / "f").write_text("f")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("keep")
    (state / "link").symlink_to(outside, target_is_directory=True)
    (state / "flink").symlink_to(outside / "keep")
    return worker, state, outside


def test_clean_deletes_only_contents(tmp_path):
    worker, state, outside = _clean_setup(tmp_path)
    sup, snaps, lc = make_ladder_sup(tmp_path, worker,
                                     recovery={**FAST, "clean_paths": ["state"]})
    assert sup._available("clean") is True
    sup._clean_contents()
    assert state.is_dir() and list(state.iterdir()) == []
    assert (outside / "keep").read_text() == "keep"
    assert worker.exists()


def test_clean_skips_unsafe_entries(tmp_path, caplog):
    worker, state, outside = _clean_setup(tmp_path)
    (tmp_path / "symdir").symlink_to(outside, target_is_directory=True)
    cfg = {**FAST, "clean_paths": [str(tmp_path / "symdir"), str(tmp_path / "app"),
                                   "/", str(tmp_path / "missing"),
                                   str(tmp_path / "snaps" / "..")]}
    with caplog.at_level(logging.WARNING, logger="hearthphoenix.supervisor"):
        sup, snaps, lc = make_ladder_sup(tmp_path, worker, recovery=cfg)
        assert sup._clean_targets() == []
        assert sup._available("clean") is False
        sup._clean_contents()
    assert (outside / "keep").exists() and worker.exists() and (state / "f").exists()
    msgs = " ".join(r.message for r in caplog.records)
    assert "symlink" in msgs and "filesystem root" in msgs and "contains the worker" in msgs


def test_clean_unavailable_without_clean_paths(tmp_path):
    worker = tmp_path / "w.py"
    worker.write_text("v")
    sup, snaps, lc = make_ladder_sup(tmp_path, worker)
    assert sup._available("clean") is False


def test_superseded_records_no_ladder_failure(tmp_path):
    worker = tmp_path / "w.py"
    worker.write_text("v\n")
    sup, snaps, lc = make_ladder_sup(tmp_path, worker)
    sup.start()
    try:
        proc = lc.spawned[0]
        proc.superseded = True
        proc.die(0)
        assert _wait(lambda: len(lc.spawned) == 2)
        time.sleep(0.2)
        assert sup.status()["recovery"]["engaged"] is False
        assert read_events(snaps) == []
    finally:
        sup.stop()


def test_bad_cooldown_warns_and_defaults(tmp_path, caplog):
    worker = tmp_path / "w.py"
    worker.write_text("x\n")
    with caplog.at_level(logging.WARNING, logger="hearthphoenix.supervisor"):
        sup = Supervisor(mock.MagicMock(), SnapshotManager(tmp_path / "s"), FakeLifecycle([]),
                         worker_cmd=["x"], worker_path=worker, cooldown_seconds=-1)
    assert sup._cooldown_seconds == 10.0
    assert any("cooldown_seconds=-1" in r.message for r in caplog.records)


def test_clean_skips_entry_inside_snapshot_dir(tmp_path, caplog):
    """A clean_paths entry inside the snapshot dir would delete checkpoints: skipped with a WARNING."""
    worker = tmp_path / "app" / "w.py"
    worker.parent.mkdir()
    worker.write_text("v")
    inner = tmp_path / "snaps" / "inner"
    inner.mkdir(parents=True)
    (inner / "keep").write_text("keep")
    with caplog.at_level(logging.WARNING, logger="hearthphoenix.supervisor"):
        sup, snaps, lc = make_ladder_sup(tmp_path, worker,
                                         recovery={**FAST, "clean_paths": [str(inner)]})
        assert sup._clean_targets() == []
        assert sup._available("clean") is False
    assert (inner / "keep").read_text() == "keep"
    assert any("inside the snapshot directory" in r.message for r in caplog.records)


def test_snapshot_manager_without_snapshot_dir_keeps_ladder_in_memory(tmp_path, caplog):
    """A duck-typed snapshot manager without snapshot_dir warns once; the ladder still runs (F17)."""
    class BareSnapshots:
        def get_safe_path(self):
            return None

        def list_snapshots(self):
            return []

    with caplog.at_level(logging.WARNING, logger="hearthphoenix.supervisor"):
        sup = Supervisor(mock.MagicMock(), BareSnapshots(), FakeLifecycle([]),
                         worker_cmd=["x"], recovery=FAST)
        assert sup.status()["recovery"]["rung"] == "restart"
        sup._decide(Failure(time.time(), 1, None, 0.1, False, None))
        assert sup.status()["recovery"]["engaged"] is True
    warned = [r for r in caplog.records if "no snapshot_dir" in r.message]
    assert len(warned) == 1
    assert list(tmp_path.iterdir()) == []
