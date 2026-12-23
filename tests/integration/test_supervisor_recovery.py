"""Supervisor recovery ladder with real workers (spec 5.2.17 F16, R.recovery.supervisor).

Each rung is exercised with real worker processes: restart, rollback (safe
snapshot), older (a once-promoted snapshot), clean (clean_paths contents),
quarantine with a scheduled reprobe and then recovery, resume on the same
rung after a Supervisor restart, and the same ladder under a hold-mode
BootstrapLifecycle. Timings are shortened through the recovery config.
"""

from __future__ import annotations

import json
import sys
import textwrap
import time
from pathlib import Path

import pytest

from hearthphoenix.bootstrap_handle import BootstrapHandle
from hearthphoenix.bootstrap_lifecycle import BootstrapLifecycle
from hearthphoenix.health import HealthResult, HealthStatus
from hearthphoenix.lifecycle import WorkerLifecycle
from hearthphoenix.snapshot import SnapshotManager
from hearthphoenix.supervisor import Supervisor
from hearthphoenix.transports import FileTransport

from ._supervisor_harness import GRACEFUL, ServiceHarness, StubTransport

FAST = {"restart_tries": 1, "stable_after": 1.5, "reprobe_interval": 1.5}


def worker_src(version: str, base: Path, *, die_after: float | None = None,
               blocker: bool = False, corrupt: bool = False, fail_first: bool = False,
               lifetime: float = 0.0) -> str:
    """Source of a worker that logs its start and dies under the given conditions."""
    return textwrap.dedent(f"""\
        import pathlib, sys, time

        def main():
            VERSION = {version!r}
            base = pathlib.Path({str(base)!r})
            with open(base / "started.log", "a") as fh:
                fh.write(VERSION + "\\n")
            time.sleep({lifetime!r})
            if {blocker!r} and (base / "blocker").exists():
                sys.exit(3)
            if {corrupt!r} and (base / "app" / "state" / "corrupt").exists():
                sys.exit(4)
            if {fail_first!r} and not (base / "failed-once").exists():
                (base / "failed-once").write_text("1")
                sys.exit(1)
            DIE_AFTER = {die_after!r}
            if DIE_AFTER is not None:
                time.sleep(DIE_AFTER)
                sys.exit(1)
            (base / "running.txt").write_text(VERSION)
            while True:
                time.sleep(0.2)

        if __name__ == "__main__":  # contract verification imports the file
            main()
    """)


def wait(cond, timeout: float = 30.0, what: str = "condition"):
    """Poll *cond* until truthy (returned) or fail with *what*."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        v = cond()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


def events(snap_dir: Path) -> list[dict]:
    path = snap_dir / "events.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def names(snap_dir: Path) -> list[str]:
    return [e["event"] for e in events(snap_dir)]


def starts(base: Path) -> list[str]:
    path = base / "started.log"
    return path.read_text().split() if path.exists() else []


_LIVE: list[Supervisor] = []


def make(base: Path, recovery: dict, **kw) -> tuple[Supervisor, Path]:
    """A direct-worker Supervisor over base/app/worker.py (written by the caller).

    Every Supervisor made here is stopped by the ``base`` fixture's teardown,
    also when a test fails, so no worker outlives its test.
    """
    worker = base / "app" / "worker.py"
    snap_dir = base / "snaps"
    sup = Supervisor(
        transport=FileTransport(heartbeat_path=str(base / "hb.json")),
        snapshot_manager=SnapshotManager(snap_dir),
        lifecycle=WorkerLifecycle(),
        health_check=lambda: HealthResult(HealthStatus.HEALTHY, "ok"),
        worker_cmd=[sys.executable, str(worker)],
        worker_path=worker,
        cooldown_seconds=0.1,
        recovery=dict(recovery),
        **kw,
    )
    _LIVE.append(sup)
    return sup, snap_dir


@pytest.fixture
def base(tmp_path: Path):
    """tmp_path with an app/ dir; stops every Supervisor made during the test."""
    (tmp_path / "app").mkdir()
    yield tmp_path
    while _LIVE:
        _LIVE.pop().stop()


def test_restart_rung_recovers(base):
    (base / "app" / "worker.py").write_text(worker_src("v1", base, fail_first=True))
    sup, snap_dir = make(base, FAST)
    sup.start()
    wait(lambda: "recovered" in names(snap_dir), what="recovered")
    assert names(snap_dir) == ["failure", "recovered"]
    assert events(snap_dir)[0]["failure_class"] == "quick_death"
    assert starts(base) == ["v1", "v1"]
    assert sup.state == "running" and sup.status()["worker_status"] == "running"
    assert sup.status()["recovery"]["engaged"] is False


def test_rollback_rung_restores_safe(base):
    worker = base / "app" / "worker.py"
    worker.write_text(worker_src("v1", base))
    sup, snap_dir = make(base, FAST)
    sup.start()  # auto-start snapshot of v1 is the safe one
    wait(lambda: (base / "running.txt").exists(), what="v1 up")
    worker.write_text(worker_src("bad", base, die_after=0.0))  # broken in place
    sup._proc.kill()
    wait(lambda: "recovered" in names(snap_dir), what="recovered")
    assert starts(base) == ["v1", "bad", "v1"]
    assert "escalate" in names(snap_dir)
    assert worker.read_text() == worker_src("v1", base)
    assert sup.state == "running"


def test_bad_v2_older_v1(base):
    """Contract fixture bad-v2-older-v1: v2 promoted then dies after 1 s; older restores v1."""
    worker = base / "app" / "worker.py"
    worker.write_text(worker_src("v1", base))
    sup, snap_dir = make(base, FAST)
    sup.start()  # promotes v1
    wait(lambda: (base / "running.txt").exists(), what="v1 up")
    v2 = base / "v2.py"
    v2.write_text(worker_src("v2", base, die_after=1.0))
    assert sup.update(v2)["action"] == "commit"  # promotes v2
    wait(lambda: "recovered" in names(snap_dir), what="recovered")
    ev = events(snap_dir)
    got = [e["event"] for e in ev]
    assert "escalate" in got and "recovered" in got
    first_fail = next(e for e in ev if e["event"] == "failure")
    assert first_fail["failure_class"] == "post_change"
    assert any(e["event"] == "escalate" and e["rung"] == "older" for e in ev)
    assert starts(base) == ["v1", "v2", "v2", "v1"]  # update, rollback (safe v2), older v1
    assert (base / "running.txt").read_text() == "v1"
    assert worker.read_text() == worker_src("v1", base)
    assert sup.state == "running"


def test_clean_rung_empties_clean_paths(base):
    state = base / "app" / "state"
    (state / "sub").mkdir(parents=True)
    (state / "corrupt").write_text("x")
    (state / "sub" / "junk").write_text("x")
    outside = base / "outside"
    outside.mkdir()
    (outside / "keep").write_text("keep")
    (state / "link").symlink_to(outside, target_is_directory=True)
    (base / "app" / "worker.py").write_text(worker_src("v1", base, corrupt=True))
    sup, snap_dir = make(base, {**FAST, "clean_paths": ["state"]})
    sup.start()
    wait(lambda: "recovered" in names(snap_dir), what="recovered")
    ev = events(snap_dir)
    skipped = [e["rung"] for e in ev if e["event"] == "rung_skipped"]
    assert "older" in skipped  # no once-promoted snapshot besides the safe one
    assert any(e["event"] == "escalate" and e["rung"] == "clean" for e in ev)
    assert starts(base) == ["v1", "v1", "v1", "v1"]  # start, restart, rollback, clean
    assert state.is_dir() and list(state.iterdir()) == []
    assert (outside / "keep").read_text() == "keep"
    assert sup.state == "running"


def test_all_bad_quarantine_reprobe_then_recovery(base):
    """Contract fixture all-bad-quarantine-reprobe, then recovery once the cause is gone."""
    (base / "blocker").write_text("x")
    worker = base / "app" / "worker.py"
    worker.write_text(worker_src("v1", base, blocker=True))
    sup, snap_dir = make(base, {**FAST, "reprobe_interval": 2.0})
    sup.start()
    wait(lambda: sup.state == "quarantined", what="quarantined")
    st = sup.status()
    assert st["worker_status"] == "not_running" and st["worker_pid"] is None
    assert st["recovery"]["rung"] == "quarantine"
    q_at = next(e["at"] for e in events(snap_dir) if e["event"] == "quarantine")
    n = len(starts(base))
    time.sleep(1.0)
    assert len(starts(base)) == n  # nothing respawns between reprobes
    first = wait(lambda: next((e for e in events(snap_dir) if e["event"] == "reprobe"), None),
                 what="first reprobe")
    assert first["at"] - q_at >= 2.0 - 0.05  # reprobe_after = reprobe_interval
    wait(lambda: len(starts(base)) == n + 1, what="reprobe trial started")
    wait(lambda: sup.state == "quarantined" and sup.status()["worker_pid"] is None,
         what="failed trial back in quarantine")
    assert "unrecoverable" not in json.dumps(events(snap_dir))
    (base / "blocker").unlink()
    wait(lambda: "recovered" in names(snap_dir), what="recovered")
    assert sup.state == "running" and sup.status()["worker_status"] == "running"
    assert names(snap_dir).count("reprobe") >= 2
    assert sup.status()["recovery"]["engaged"] is False


def test_resume_on_same_rung_after_supervisor_restart(base):
    (base / "blocker").write_text("x")
    (base / "app" / "worker.py").write_text(worker_src("v1", base, blocker=True))
    cfg = {**FAST, "restart_tries": 2, "reprobe_interval": 60.0}
    sup, snap_dir = make(base, cfg)
    sup._cooldown_seconds = 30.0  # park in the second restart's backoff
    sup.start()
    wait(lambda: sup.status()["recovery"]["attempts"] == 2, what="second restart decided")
    sup.stop()
    saved = json.loads((snap_dir / "recovery.json").read_text())
    assert saved["rung"] == "restart" and saved["attempts"] == 2

    sup2, _ = make(base, cfg)
    assert sup2.status()["recovery"]["rung"] == "restart"
    assert sup2.status()["recovery"]["attempts"] == 2
    before = len(events(snap_dir))
    sup2.start()
    wait(lambda: sup2.state == "quarantined", what="quarantined")
    new = events(snap_dir)[before:]
    # the restart rung is already used up: the next failure escalates, it does not restart again
    assert new[0]["event"] == "failure"
    assert (new[1]["event"], new[1]["rung"]) == ("rung_skipped", "restart")
    assert new[1]["detail"] == {"reason": "exhausted"}
    sup2.stop()

    sup3, _ = make(base, cfg)
    sup3.start()
    assert sup3.state == "quarantined"  # resumes quarantined, no worker
    assert sup3.status()["worker_pid"] is None
    sup3.stop()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux subreaper and /proc")
def test_hold_mode_ladder_quarantine_reprobe_recovery(tmp_path):
    """BootstrapLifecycle: restart via FIFO spawn, quarantine leaves no daemon, reprobe recovers."""
    h = ServiceHarness(tmp_path)
    app = tmp_path / "app"
    app.mkdir()
    worker = app / "worker.py"
    (tmp_path / "blocker").write_text("x")
    worker.write_text(worker_src("v1", tmp_path, blocker=True, lifetime=0.5))
    snap_dir = tmp_path / "snaps"
    sup = Supervisor(
        StubTransport(), SnapshotManager(snap_dir),
        BootstrapLifecycle(h.run_dir, graceful_timeout=GRACEFUL, spawn_timeout=5.0),
        worker_cmd=[sys.executable, str(worker)], worker_path=worker,
        cooldown_seconds=0.1, recovery={**FAST, "reprobe_interval": 2.0},
    )
    h.supervisors.append(sup)
    try:
        sup.start()
        boot = h.bootstrap_pid()
        assert boot
        wait(lambda: sup.state == "quarantined", what="quarantined")
        assert h.daemon() == {}  # no worker running under the bootstrap
        assert h.bootstrap_pid() == boot  # restarts went through FIFO spawn
        assert h.state()["generation"] >= 3  # start, restart, rollback
        (tmp_path / "blocker").unlink()
        wait(lambda: "recovered" in names(snap_dir), what="recovered")
        assert sup.state == "running"
        d = h.daemon()
        assert d and sup._proc.pid == d["pid"]
        assert "reprobe" in names(snap_dir)
    finally:
        h.stop_all()


def test_committed_update_rearms_quarantine(base):
    """A committed update is a deliberate change: it re-arms a quarantined ladder at once."""
    (base / "blocker").write_text("x")
    worker = base / "app" / "worker.py"
    worker.write_text(worker_src("v1", base, blocker=True))
    sup, snap_dir = make(base, {**FAST, "reprobe_interval": 60.0})
    sup.start()
    wait(lambda: sup.state == "quarantined", what="quarantined")
    v2 = base / "v2.py"
    v2.write_text(worker_src("v2", base))
    assert sup.update(v2)["action"] == "commit"
    assert names(snap_dir)[-1] == "rearm"
    assert sup.state == "running" and sup.status()["worker_status"] == "running"
    rec = sup.status()["recovery"]
    assert rec["engaged"] is False and rec["rung"] == "restart"
    assert rec["quarantined_since"] is None
    wait(lambda: (base / "running.txt").exists(), what="v2 up")
    assert (base / "running.txt").read_text() == "v2"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux subreaper and /proc")
def test_hold_mode_superseded_incarnation_records_no_failure(tmp_path):
    """An operator restart through the FIFO supersedes the incarnation: rebind, no ladder failure (F10)."""
    h = ServiceHarness(tmp_path)
    app = tmp_path / "app"
    app.mkdir()
    worker = app / "worker.py"
    worker.write_text(worker_src("v1", tmp_path))
    snap_dir = tmp_path / "snaps"
    sup = Supervisor(
        StubTransport(), SnapshotManager(snap_dir),
        BootstrapLifecycle(h.run_dir, graceful_timeout=GRACEFUL, spawn_timeout=5.0),
        worker_cmd=[sys.executable, str(worker)], worker_path=worker,
        cooldown_seconds=0.1, recovery=dict(FAST),
    )
    h.supervisors.append(sup)
    try:
        sup.start()
        old = sup._proc
        gen = old.pinned_generation
        new_pid = BootstrapHandle.attach(h.run_dir).restart(expect_generation=gen)
        assert new_pid
        wait(lambda: sup._proc is not old and sup._proc is not None, what="rebind")
        assert old.superseded is True
        assert sup._proc.pid == new_pid
        time.sleep(1.0)  # several monitor ticks
        assert events(snap_dir) == []
        assert sup.status()["recovery"]["engaged"] is False
        assert sup.status()["crash_count"] == 0 and sup.state == "running"
    finally:
        h.stop_all()
