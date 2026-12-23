"""Unit tests for the fleet recovery ladder (spec 5.2.17 F16, fleet host).

No real processes: FIFO commands and bootstrap launches are recorded. The
tests marked "replaces" stand in for the superseded F14 (c)/(d) tests
(degraded plus a FIFO stop until an operator restarts).
"""

from __future__ import annotations

import errno
import json
import logging
import os
import sys
import time
from pathlib import Path

import pytest

from hearthphoenix import fleet_health
from hearthphoenix.bootstrap_handle import BootstrapHandle
from hearthphoenix.fleet import FleetManager, classify_status
from hearthphoenix.fleet_health import (FleetHealthLoop, read_health,
                                        read_history, record_fingerprint,
                                        write_health)

from test_fleet_health_policy import (DEAD_PID, HEALTHY, UNHEALTHY,
                                      make_service, set_gen)

GOOD = ["good"]
BAD = ["bad"]


# -- fixtures and helpers ---------------------------------------------------------

@pytest.fixture
def fleet(tmp_path):
    return FleetManager(tmp_path / "fleet")


@pytest.fixture
def cmds(monkeypatch):
    """Record FIFO commands and launches instead of performing them."""
    log: list[tuple] = []

    def restart(self, wait=True, timeout=10.0, expect_generation=None):
        log.append(("restart", expect_generation))

    def stop(self, expect_generation=None, wait=True, timeout=15.0):
        log.append(("stop", expect_generation))

    def spawn(self, argv=None, expect_generation=None, wait=True, timeout=10.0):
        log.append(("spawn", expect_generation))

    def shutdown(self, wait=True, timeout=15.0):
        log.append(("exit",))

    def launch(cls, daemon_cmd, run_dir, graceful_timeout=30.0,
               respawn="auto", env=None, cwd=None, config_hash=None,
               reprobe_interval=None):
        log.append(("launch", list(daemon_cmd)))
        return BootstrapHandle(Path(run_dir) / "control.fifo",
                               Path(run_dir) / "state.json")

    monkeypatch.setattr(BootstrapHandle, "restart", restart)
    monkeypatch.setattr(BootstrapHandle, "stop", stop)
    monkeypatch.setattr(BootstrapHandle, "spawn", spawn)
    monkeypatch.setattr(BootstrapHandle, "shutdown", shutdown)
    monkeypatch.setattr(BootstrapHandle, "launch", classmethod(launch))
    monkeypatch.setattr(fleet_health.os, "killpg", lambda pg, sig: None)
    return log


def svc_meta(cmd=GOOD, recovery=None, **kw):
    meta = {"daemon_cmd": list(cmd), "graceful_timeout": 1.0, "respawn": "auto",
            "env": None, "cwd": None}
    if recovery is not None:
        meta["recovery"] = recovery
    meta.update(kw)
    return meta


def update_state(d: Path, **kw) -> None:
    st = json.loads((d / "state.json").read_text())
    st.update(kw)
    (d / "state.json").write_text(json.dumps(st))


def died(d: Path, gen: int, code: int = 1, cause: str = "died", status=None) -> None:
    """Record a daemon death of generation *gen* in state.json."""
    kw = {"last_exit": {"code": code, "signal": None, "at": time.time(),
                        "generation": gen, "cause": cause}}
    if status:
        kw["status"] = status
    update_state(d, **kw)


def write_history(d: Path, cmds_newest_first) -> None:
    (d / "meta.history.json").write_text(json.dumps(
        [svc_meta(c) for c in cmds_newest_first]))


def events(d: Path) -> list[dict]:
    p = d / "events.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def names(d: Path) -> list[str]:
    return [e["event"] for e in events(d)]


def recovery(d: Path) -> dict:
    return json.loads((d / "recovery.json").read_text())


def loop_for(fleet, name, result, **kw):
    kw.setdefault("grace", 0.0)
    loop = FleetHealthLoop(fleet, **kw)
    loop.register(name, lambda: result[0])
    return loop


def tick_until(loop, pred, timeout=5.0):
    """Tick *loop* until *pred()* holds or *timeout* passes; return pred()."""
    deadline = time.monotonic() + timeout
    while True:
        loop.tick()
        if pred() or time.monotonic() >= deadline:
            return pred()
        time.sleep(0.02)


def quarantined_state(at: float) -> dict:
    return {"version": 1, "rung": "quarantine", "rung_index": 4, "attempts": 1,
            "engaged": True, "failure_class": "quick_death",
            "quarantined_since": at, "last_reprobe": None}


# -- replaced F14 (c)/(d) tests -------------------------------------------------------

def test_crash_loop_climbs_ladder_no_terminal_stop(fleet, cmds):
    """Replaces test_crash_loop_degraded_and_stop: three restarts no longer
    end in degraded + stop; the ladder climbs (clean relaunch), quarantines,
    and reprobes on schedule."""
    d = make_service(fleet.root, "a", meta=svc_meta(recovery={"reprobe_interval": 0.2}))
    loop = loop_for(fleet, "a", [UNHEALTHY], unhealthy_threshold=1)
    statuses = []
    for gen in (1, 2, 3, 4):
        set_gen(d, gen)
        statuses.append(loop.tick()["a"]["status"])
    assert cmds == [("restart", 1), ("restart", 2), ("restart", 3),
                    ("exit",), ("launch", GOOD)]  # clean: fresh bootstrap
    assert statuses == ["unhealthy", "unhealthy", "unhealthy", "degraded"]
    set_gen(d, 5)
    assert loop.tick()["a"]["status"] == "quarantined"
    assert cmds[-1] == ("stop", 5)
    update_state(d, status="stopped")  # what the bootstrap does on stop
    n = len(cmds)
    assert loop.tick()["a"]["status"] == "quarantined" and len(cmds) == n
    assert tick_until(loop, lambda: cmds[-1] == ("spawn", 5))  # reprobe trial
    assert "reprobe" in names(d)
    ev = names(d)
    assert ev.count("escalate") == 2 and "quarantine" in ev


def test_died_generation_deltas_count(fleet, cmds):
    """Replaces test_unrequested_generation_deltas_count: unrequested
    generation increases count when last_exit.cause is died (delta counted)."""
    d = make_service(fleet.root, "a", meta=svc_meta())
    loop = loop_for(fleet, "a", [HEALTHY])
    loop.tick()
    died(d, 1)
    set_gen(d, 2)
    loop.tick()
    assert recovery(d)["attempts"] == 1
    died(d, 3)  # generation 2 and 3 both died between ticks
    set_gen(d, 4)
    rec = loop.tick()["a"]
    assert recovery(d)["attempts"] == 3 and recovery(d)["rung"] == "restart"
    assert rec["status"] == "healthy" and cmds == []  # the bootstrap respawns
    died(d, 4)
    set_gen(d, 5)
    assert loop.tick()["a"]["status"] == "degraded"
    assert "escalate" in names(d)


def test_own_restart_not_counted_again(fleet, cmds):
    """Replaces test_own_restart_not_double_counted: the loop's own CAS
    restart is one failure; the commanded death it causes is not another."""
    d = make_service(fleet.root, "a", meta=svc_meta())
    r = [UNHEALTHY]
    loop = loop_for(fleet, "a", r, unhealthy_threshold=1)
    loop.tick()
    assert cmds == [("restart", 1)]
    died(d, 1, cause="commanded")
    set_gen(d, 2)
    r[0] = HEALTHY
    assert loop.tick()["a"]["status"] == "healthy"
    st = recovery(d)
    assert (st["rung"], st["attempts"], st["engaged"]) == ("restart", 1, True)
    assert names(d) == ["failure"]  # no rearm, no second failure


def test_operator_restart_rearms(fleet, cmds):
    """Replaces test_manual_restart_rearms: an operator restart (generation
    increase the loop did not cause, death commanded) re-arms the ladder."""
    d = make_service(fleet.root, "a", status="backoff",
                     meta=svc_meta(BAD, changed_at=time.time()))
    write_history(d, [GOOD])
    loop = loop_for(fleet, "a", [UNHEALTHY])
    died(d, 1, status="backoff")
    assert loop.tick()["a"]["status"] == "degraded"  # post-change: rollback
    assert cmds == [("exit",), ("launch", GOOD)]
    update_state(d, status="running")
    set_gen(d, 2)
    loop.tick()
    assert recovery(d)["rung"] == "rollback"
    died(d, 2, cause="commanded")  # the operator's FIFO restart
    set_gen(d, 3)
    rec = loop.tick()["a"]
    assert rec["recovery"]["engaged"] is False and rec["status"] == "unhealthy"
    assert names(d)[-1] == "rearm"


def test_operator_restart_of_quarantined_service_rearms(fleet, cmds):
    """An operator FIFO restart of a quarantined (stopped) bootstrap re-arms
    even when the last death was died: a stopped bootstrap never respawns
    by itself."""
    d = make_service(fleet.root, "a", status="stopped", generation=5,
                     meta=svc_meta())
    died(d, 5)
    (d / "recovery.json").write_text(json.dumps(
        {**quarantined_state(time.time()),
         "host": {"bootstrap_pid": os.getpid(),
                  "last_death": [5, json.loads((d / "state.json").read_text())
                                 ["last_exit"]["at"]]}}))
    loop = loop_for(fleet, "a", [HEALTHY])
    assert loop.tick()["a"]["status"] == "quarantined"
    update_state(d, status="running")
    set_gen(d, 6)  # FleetManager.restart -> FIFO restart spawns
    rec = loop.tick()["a"]
    assert rec["status"] == "healthy" and names(d) == ["rearm"]
    assert cmds == []  # the operator's daemon is not stopped again


def test_ladder_persists_across_loop_restart(fleet, cmds):
    """Replaces test_degraded_persists_across_loop_restart: recovery.json
    carries the ladder; a new loop keeps the service quarantined and issues
    nothing until the reprobe."""
    d = make_service(fleet.root, "a", status="stopped", generation=5,
                     meta=svc_meta())
    state = {**quarantined_state(time.time()),
             "host": {"bootstrap_pid": os.getpid()}}
    (d / "recovery.json").write_text(json.dumps(state))
    loop = loop_for(fleet, "a", [UNHEALTHY], unhealthy_threshold=1)
    for _ in range(3):
        rec = loop.tick()["a"]
        assert rec["status"] == "quarantined"
    assert cmds == []
    assert rec["recovery"]["quarantined_since"] == state["quarantined_since"]


def test_new_bootstrap_while_unwatched_rearms(fleet, cmds):
    """Replaces test_degraded_rearms_if_generation_moved_while_unwatched: a
    bootstrap the loop did not start (operator relaunch while no loop ran)
    re-arms a persisted quarantine."""
    d = make_service(fleet.root, "a", generation=7, meta=svc_meta())
    (d / "recovery.json").write_text(json.dumps(
        {**quarantined_state(time.time()), "host": {"bootstrap_pid": DEAD_PID}}))
    rec = loop_for(fleet, "a", [HEALTHY]).tick()["a"]
    assert rec["status"] == "healthy" and rec["recovery"]["engaged"] is False
    assert names(d) == ["rearm"]
    assert events(d)[0]["detail"] == {"reason": "new bootstrap"}


def test_dead_bootstrap_climbs_to_quarantine_not_stop(fleet, cmds):
    """Replaces test_bootstrap_death_counts_toward_crash_loop: each dead
    bootstrap is a failure; three resurrections, then (no checkpoint, nothing
    to clean) quarantine, then a reprobe relaunch with nobody acting."""
    d = make_service(fleet.root, "a", bootstrap_alive=False,
                     meta=svc_meta(recovery={"reprobe_interval": 0.2}))
    loop = loop_for(fleet, "a", [HEALTHY])
    loop.tick()
    set_gen(d, 2); loop.tick()
    set_gen(d, 3); loop.tick()
    assert cmds == [("launch", GOOD)] * 3
    set_gen(d, 4)
    assert loop.tick()["a"]["status"] == "quarantined"
    skipped = [(e["rung"], e["detail"]["reason"]) for e in events(d)
               if e["event"] == "rung_skipped"]
    assert skipped == [("restart", "exhausted"), ("rollback", "unavailable"),
                       ("older", "unavailable"), ("clean", "unavailable")]
    assert len(cmds) == 3
    assert tick_until(loop, lambda: len(cmds) > 3)
    assert cmds[-1] == ("launch", GOOD) and names(d)[-1] == "reprobe"


def test_stable_run_resets_ladder_real_time(fleet, cmds):
    """Replaces test_crash_window_expiry_prevents_degraded (test_fleet_health_slow):
    the counter reset is now a healthy run of stable_after (recovered)."""
    d = make_service(fleet.root, "a", meta=svc_meta(recovery={"stable_after": 0.3}))
    loop = loop_for(fleet, "a", [HEALTHY])
    loop.tick()
    died(d, 1)
    set_gen(d, 2)
    loop.tick()
    assert recovery(d)["engaged"] is True
    # healthy needs a live daemon: point the record at this process
    from hearthphoenix.procid import proc_start_jiffies
    update_state(d, daemon={"pid": os.getpid(), "pgid": DEAD_PID,
                            "start_jiffies": proc_start_jiffies(os.getpid()),
                            "generation": 2})
    loop.tick()
    assert recovery(d)["engaged"] is True
    assert tick_until(loop, lambda: recovery(d)["engaged"] is False)
    assert names(d)[-1] == "recovered"
    assert recovery(d)["host"]["last_good"] == record_fingerprint(svc_meta())


# -- counting ---------------------------------------------------------------------

def test_commanded_death_never_counted(fleet, cmds):
    """Only last_exit.cause == died counts; an operator stop/restart is a
    deliberate change, never a crash."""
    d = make_service(fleet.root, "a", meta=svc_meta())
    loop = loop_for(fleet, "a", [HEALTHY])
    loop.tick()
    for gen in range(1, 6):
        died(d, gen, cause="commanded")
        set_gen(d, gen + 1)
        loop.tick()
    assert "failure" not in names(d)
    assert recovery(d)["engaged"] is False


def test_first_sight_counts_only_a_current_death(fleet, cmds):
    """With no recovery.json, an old death is a baseline; a death the
    bootstrap is backing off from right now counts."""
    d = make_service(fleet.root, "old", meta=svc_meta())
    died(d, 1)
    loop_for(fleet, "old", [HEALTHY]).tick()
    assert "failure" not in names(d)
    d2 = make_service(fleet.root, "cur", status="backoff", meta=svc_meta())
    died(d2, 1)
    loop_for(fleet, "cur", [HEALTHY]).tick()
    assert names(d2) == ["failure"]


def test_death_before_loop_action_not_counted(fleet, cmds):
    """A death recorded for a generation before the loop's last relaunch is
    stale and not counted."""
    d = make_service(fleet.root, "a", bootstrap_alive=False, meta=svc_meta())
    loop = loop_for(fleet, "a", [HEALTHY])
    loop.tick()  # dead bootstrap: resurrect (action_gen 2)
    assert recovery(d)["host"]["action_gen"] == 2
    update_state(d, bootstrap_pid=os.getpid())
    died(d, 1)
    loop.tick()
    assert names(d).count("failure") == 1


# -- rungs ------------------------------------------------------------------------

def test_rollback_writes_checkpoint_back_and_is_reversible(fleet, cmds):
    d = make_service(fleet.root, "a", status="backoff",
                     meta=svc_meta(BAD, changed_at=time.time(), group="g"))
    write_history(d, [GOOD])
    died(d, 1, code=3, status="backoff")
    rec = loop_for(fleet, "a", [UNHEALTHY]).tick()["a"]
    meta = json.loads((d / "meta.json").read_text())
    assert meta["daemon_cmd"] == GOOD and meta["group"] == "g"
    assert [h["daemon_cmd"] for h in read_history(d)] == [BAD]
    assert cmds == [("exit",), ("launch", GOOD)]
    assert rec["status"] == "degraded" and rec["recovery"]["rung"] == "rollback"
    ev = events(d)
    assert (ev[0]["event"], ev[0]["failure_class"]) == ("failure", "post_change")
    assert ev[0]["detail"]["decision"] == {"action": "rollback", "attempt": 1,
                                           "target": GOOD, "error": None}
    assert "escalate" not in names(d)  # entered at rollback, not climbed
    assert recovery(d)["host"]["tried"] == [record_fingerprint(svc_meta(BAD))]


def test_older_walks_untried_history(fleet, cmds):
    d = make_service(fleet.root, "a", status="backoff",
                     meta=svc_meta(["b2"], changed_at=time.time()))
    write_history(d, [["b1"], GOOD])
    died(d, 1, status="backoff")
    loop = loop_for(fleet, "a", [UNHEALTHY])
    loop.tick()
    assert cmds[-1] == ("launch", ["b1"])
    update_state(d, status="backoff")
    set_gen(d, 2)
    died(d, 2, status="backoff")
    loop.tick()
    assert cmds[-1] == ("launch", GOOD)
    assert json.loads((d / "meta.json").read_text())["daemon_cmd"] == GOOD
    assert ("escalate", "older") in [(e["event"], e["rung"]) for e in events(d)]
    assert sorted(h["daemon_cmd"][0] for h in read_history(d)) == ["b1", "b2"]


def test_clean_runs_clean_cmd_then_fresh_bootstrap(fleet, cmds, tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    clean = [sys.executable, "-c", "open('cleaned', 'w').write('1')"]
    d = make_service(fleet.root, "a", meta=svc_meta(
        cwd=str(work), recovery={"ladder": ["clean", "quarantine"],
                                 "clean_cmd": clean}))
    died(d, 1, status="backoff")
    update_state(d, status="backoff")
    rec = loop_for(fleet, "a", [UNHEALTHY]).tick()["a"]
    assert (work / "cleaned").read_text() == "1"
    assert cmds == [("exit",), ("launch", GOOD)]
    assert rec["status"] == "degraded"


def test_failing_clean_cmd_still_relaunches(fleet, cmds, caplog):
    d = make_service(fleet.root, "a", meta=svc_meta(recovery={
        "ladder": ["clean"], "clean_cmd": ["/nonexistent/hp-clean"]}))
    died(d, 1, status="backoff")
    update_state(d, status="backoff")
    loop_for(fleet, "a", [UNHEALTHY]).tick()
    assert cmds == [("exit",), ("launch", GOOD)]
    assert any("clean_cmd" in r.getMessage() for r in caplog.records)


def test_failed_relaunch_climbs_instead_of_repeating(fleet, cmds, monkeypatch):
    """A relaunch that cannot start is itself a failure (spawn errno kept):
    the ladder climbs to quarantine instead of retrying the same launch."""
    def boom(cls, *a, **kw):
        cmds.append(("launch-failed",))
        raise FileNotFoundError(errno.ENOENT, "no such cwd")
    monkeypatch.setattr(BootstrapHandle, "launch", classmethod(boom))
    d = make_service(fleet.root, "a", bootstrap_alive=False, meta=svc_meta())
    rec = loop_for(fleet, "a", [HEALTHY]).tick()["a"]
    assert rec["status"] == "quarantined"
    assert cmds == [("launch-failed",)]
    fails = [e for e in events(d) if e["event"] == "failure"]
    assert fails[0]["detail"]["decision"]["action"] == "restart"
    assert "no such cwd" in fails[0]["detail"]["decision"]["error"]
    assert fails[1]["failure_class"] == "not_found"
    assert fails[1]["detail"]["decision"]["action"] == "quarantine"
    assert fails[1]["detail"]["spawn_errno"] == errno.ENOENT


def test_quarantine_enforced_against_respawns(fleet, cmds):
    """While quarantined, a daemon the loop did not start as a trial is
    stopped again (CAS-guarded)."""
    d = make_service(fleet.root, "a", generation=5, meta=svc_meta())
    (d / "recovery.json").write_text(json.dumps(
        {**quarantined_state(time.time()), "host": {"bootstrap_pid": os.getpid()}}))
    loop_for(fleet, "a", [UNHEALTHY]).tick()
    assert cmds == [("stop", 5)]


def test_reprobe_skipped_while_executable_missing(fleet, cmds, tmp_path):
    d = make_service(fleet.root, "a", status="stopped", meta=svc_meta(
        [str(tmp_path / "missing")], recovery={"reprobe_interval": 0.1}))
    st = {**quarantined_state(time.time() - 1), "failure_class": "not_found",
          "host": {"bootstrap_pid": os.getpid()}}
    (d / "recovery.json").write_text(json.dumps(st))
    loop_for(fleet, "a", [UNHEALTHY]).tick()
    assert names(d) == ["reprobe_skipped"] and cmds == []
    (tmp_path / "missing").write_text("")
    assert tick_until(loop_for(fleet, "a", [UNHEALTHY]), lambda: cmds != [])
    assert names(d)[-1] == "reprobe" and cmds == [("spawn", 1)]


def test_executable_resolves():
    resolves = fleet_health._executable_resolves
    assert resolves({"daemon_cmd": [sys.executable]})
    assert resolves({"daemon_cmd": ["sh"]})
    assert not resolves({"daemon_cmd": ["/nonexistent/x"]})
    assert not resolves({"daemon_cmd": ["hp-no-such-command-xyz"]})
    assert not resolves({"daemon_cmd": []})


def test_hold_mode_report_only_no_ladder(fleet, cmds):
    d = make_service(fleet.root, "h", respawn="hold", meta=svc_meta(respawn="hold"))
    died(d, 1, status="held-dead")
    loop = loop_for(fleet, "h", [UNHEALTHY], unhealthy_threshold=1)
    for _ in range(4):
        rec = loop.tick()["h"]
    assert cmds == [] and "recovery" not in rec and not (d / "events.jsonl").exists()


def test_no_resurrection_record_reports_only(fleet, cmds):
    d = make_service(fleet.root, "a", bootstrap_alive=False, meta={"health": None})
    rec = loop_for(fleet, "a", [UNHEALTHY]).tick()["a"]
    assert cmds == [] and rec["status"] == "unhealthy" and names(d) == []


# -- policy -------------------------------------------------------------------------

def test_policy_meta_over_fleet_json_over_defaults(fleet, cmds):
    (fleet.root / "fleet.json").write_text(json.dumps(
        {"recovery": {"restart_tries": 7, "max_older": 1}}))
    make_service(fleet.root, "a", meta=svc_meta(recovery={"restart_tries": 2}))
    make_service(fleet.root, "b", meta=svc_meta())
    loop = FleetHealthLoop(fleet, grace=0.0)
    loop.tick()
    pa = loop._recoveries["a"].policy
    pb = loop._recoveries["b"].policy
    assert (pa.restart_tries, pa.max_older, pa.stable_after) == (2, 1, 300.0)
    assert (pb.restart_tries, pb.max_older) == (7, 1)


def test_bad_policy_warns_once_and_defaults(fleet, cmds, caplog):
    caplog.set_level(logging.WARNING)
    (fleet.root / "fleet.json").write_text("{not json")
    make_service(fleet.root, "a", meta=svc_meta(recovery={"restart_tries": -4}))
    make_service(fleet.root, "b", meta=svc_meta(recovery=["not", "a", "dict"]))
    loop = FleetHealthLoop(fleet, grace=0.0)
    for _ in range(3):
        loop.tick()
    assert loop._recoveries["a"].policy.restart_tries == 3
    assert loop._recoveries["b"].policy.restart_tries == 3
    msgs = [r.getMessage() for r in caplog.records]
    assert sum("restart_tries=-4" in m for m in msgs) == 1
    assert sum("not a mapping" in m for m in msgs) == 1
    assert sum("fleet.json" in m and "unreadable" in m for m in msgs) == 1


# -- health.json, status views --------------------------------------------------------

def test_health_status_quarantined_accepted_everywhere(fleet):
    d = make_service(fleet.root, "q", status="stopped", meta=svc_meta())
    write_health(d, {"status": "quarantined", "consecutive_failures": 0,
                     "last_check": 1.0, "generation": 1, "recovery": {}})
    assert read_health(d)["status"] == "quarantined"
    assert fleet.health_all()["q"]["status"] == "quarantined"
    assert fleet.status("q")["status"] == "quarantined"
    assert list(fleet.status_quarantined()) == ["q"]
    assert fleet.status_stopped() == {}
    hq = {"status": "quarantined"}
    assert classify_status("stopped", True, False, hq) == "quarantined"
    assert classify_status(None, False, False, hq) == "quarantined"
    assert classify_status("running", True, True, {"status": "degraded"}) == "degraded"


def test_health_json_carries_recovery_object(fleet, cmds):
    d = make_service(fleet.root, "a", meta=svc_meta())
    rec = loop_for(fleet, "a", [HEALTHY]).tick()["a"]
    assert rec["recovery"]["rung"] == "restart"
    assert {k: v for k, v in recovery(d).items() if k != "host"} == rec["recovery"]


# -- launch checkpoints -------------------------------------------------------------

class _FakeHandle:
    proc = None

    def bootstrap_alive(self):
        return False


@pytest.fixture
def fake_launch(monkeypatch):
    calls = []

    def launch(cmd, run_dir, **kw):
        calls.append(list(cmd))
        return _FakeHandle()
    monkeypatch.setattr(BootstrapHandle, "launch", staticmethod(launch))
    return calls


def _dead(root: Path, name: str) -> None:
    (root / name / "state.json").write_text(json.dumps(
        {"status": "stopped", "bootstrap_pid": 2 ** 22 + 7, "daemon": None}))


def test_launch_checkpoints_changed_record(tmp_path, fake_launch):
    root = tmp_path / "root"
    f = FleetManager(root)
    f.launch("s", GOOD, recovery={"restart_tries": 1})
    meta = json.loads((root / "s/meta.json").read_text())
    assert "changed_at" not in meta and meta["recovery"] == {"restart_tries": 1}
    assert not (root / "s/meta.history.json").exists()
    (root / "s/recovery.json").write_text('{"rung": "restart"}')
    (root / "s/events.jsonl").write_text('{"event": "failure"}\n')
    _dead(root, "s")
    before = time.time()
    FleetManager(root).launch("s", BAD)
    meta = json.loads((root / "s/meta.json").read_text())
    assert meta["daemon_cmd"] == BAD and meta["changed_at"] >= before
    hist = read_history(root / "s")
    assert [h["daemon_cmd"] for h in hist] == [GOOD]
    assert set(hist[0]) >= {"daemon_cmd", "env", "cwd", "config_hash", "respawn",
                            "graceful_timeout"}
    # carried across the relaunch
    assert (root / "s/recovery.json").read_text() == '{"rung": "restart"}'
    assert (root / "s/events.jsonl").read_text() == '{"event": "failure"}\n'


def test_launch_same_record_keeps_changed_at_and_history(tmp_path, fake_launch):
    root = tmp_path / "root"
    FleetManager(root).launch("s", GOOD)
    _dead(root, "s")
    FleetManager(root).launch("s", BAD)
    changed = json.loads((root / "s/meta.json").read_text())["changed_at"]
    _dead(root, "s")
    FleetManager(root).launch("s", BAD, group="other")  # group is not in the record
    meta = json.loads((root / "s/meta.json").read_text())
    assert meta["changed_at"] == changed
    assert [h["daemon_cmd"] for h in read_history(root / "s")] == [GOOD]


def test_launch_history_newest_first_capped_at_five(tmp_path, fake_launch):
    root = tmp_path / "root"
    FleetManager(root).launch("s", ["c0"])
    for i in range(1, 8):
        _dead(root, "s")
        FleetManager(root).launch("s", [f"c{i}"], env={"I": str(i)} if i == 3 else None)
    hist = [h["daemon_cmd"][0] for h in read_history(root / "s")]
    assert hist == ["c6", "c5", "c4", "c3", "c2"]


def test_launch_env_change_is_a_record_change(tmp_path, fake_launch):
    root = tmp_path / "root"
    FleetManager(root).launch("s", GOOD, env={"A": "1"})
    _dead(root, "s")
    FleetManager(root).launch("s", GOOD, env={"A": "2"})
    assert read_history(root / "s")[0]["env"] == {"A": "1"}


def test_corrupt_history_reads_empty(tmp_path, caplog):
    d = tmp_path / "s"
    d.mkdir()
    (d / "meta.history.json").write_text("{bad")
    assert read_history(d) == []
    (d / "meta.history.json").write_text(json.dumps([{"x": 1}, svc_meta(GOOD)]))
    assert [h["daemon_cmd"] for h in read_history(d)] == [GOOD]


def test_quarantined_bootstrap_dying_silently_is_reprobed(fleet, cmds):
    """A quarantined (stopped) bootstrap killed without an exit command
    (state.json untouched) is relaunched by the next reprobe: no path waits
    for an operator. One ended by an operator exit (state.json rewritten)
    stays down."""
    d = make_service(fleet.root, "a", status="stopped", meta=svc_meta(
        recovery={"reprobe_interval": 0.2}))
    (d / "recovery.json").write_text(json.dumps(
        {**quarantined_state(time.time()), "host": {"bootstrap_pid": os.getpid()}}))
    loop = loop_for(fleet, "a", [UNHEALTHY])
    assert loop.tick()["a"]["status"] == "quarantined" and cmds == []
    update_state(d, bootstrap_pid=DEAD_PID)  # stand-in for a silent death
    st = d / "state.json"
    os.utime(st, ns=(st.stat().st_atime_ns, recovery(d)["host"]["stopped_mtime"]))
    assert tick_until(loop, lambda: cmds != [])
    assert cmds == [("launch", GOOD)] and names(d)[-1] == "reprobe"


def test_quarantined_bootstrap_exited_by_operator_stays_down(fleet, cmds):
    d = make_service(fleet.root, "a", status="stopped", meta=svc_meta(
        recovery={"reprobe_interval": 0.05}))
    (d / "recovery.json").write_text(json.dumps(
        {**quarantined_state(time.time() - 1), "host": {"bootstrap_pid": os.getpid()}}))
    loop = loop_for(fleet, "a", [UNHEALTHY])
    loop.tick()  # records the quarantine-stopped state.json (and reprobes)
    cmds.clear()
    before = names(d).count("reprobe")
    update_state(d, bootstrap_pid=DEAD_PID)  # FIFO exit rewrites state.json
    st = d / "state.json"
    os.utime(st, ns=(st.stat().st_atime_ns,
                     recovery(d)["host"]["stopped_mtime"] + 10**9))
    deadline = time.monotonic() + 0.3
    while time.monotonic() < deadline:
        assert loop.tick()["a"]["status"] == "quarantined"
    assert cmds == [] and names(d).count("reprobe") == before
