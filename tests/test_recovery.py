"""Tests for hearthphoenix.recovery (spec 5.2.17 F16 engine, 5.2.18 F17)."""

from __future__ import annotations

import errno
import json
import logging
import os
import sys
import time

import pytest

from hearthphoenix.recovery import (
    Decision,
    Failure,
    FailureClass,
    Ladder,
    RecoveryPolicy,
    classify,
    emit,
)

LOGGER = "hearthphoenix.recovery"
ALL = lambda rung: True  # noqa: E731


def fail(exit_code=1, uptime=2.0, alive=False, since_change=None, *,
         at=1000.0, signal=None, spawn_errno=None) -> Failure:
    return Failure(at=at, exit_code=exit_code, signal=signal, uptime=uptime,
                   alive=alive, since_change=since_change, spawn_errno=spawn_errno)


def names(events):
    return [e["event"] for e in events]


def recovery_warnings(caplog):
    return [r for r in caplog.records if r.name == LOGGER and r.levelno == logging.WARNING]


# -- classify: each rule, in order --------------------------------------------

P = RecoveryPolicy()


@pytest.mark.parametrize("code", [126, 127])
def test_rule1_exit_126_127_not_found(code):
    assert classify(fail(exit_code=code), P) is FailureClass.NOT_FOUND


@pytest.mark.parametrize("err", [errno.ENOENT, errno.EACCES])
def test_rule1_spawn_errno_not_found(err):
    assert classify(fail(exit_code=None, uptime=None, spawn_errno=err), P) is FailureClass.NOT_FOUND


def test_rule1_other_errno_is_not_not_found():
    assert classify(fail(exit_code=None, uptime=None, spawn_errno=errno.ENOMEM), P) \
        is FailureClass.LATE_DEATH


def test_rule1_beats_post_change_alive_and_quick():
    f = fail(exit_code=127, uptime=0.01, alive=True, since_change=1.0)
    assert classify(f, P) is FailureClass.NOT_FOUND


def test_rule2_post_change_within_window_inclusive():
    assert classify(fail(since_change=120.0), P) is FailureClass.POST_CHANGE
    assert classify(fail(since_change=0.0), P) is FailureClass.POST_CHANGE
    assert classify(fail(since_change=120.5, uptime=500.0), P) is FailureClass.LATE_DEATH


def test_rule2_beats_alive_and_quick():
    assert classify(fail(alive=True, uptime=0.1, since_change=5.0), P) is FailureClass.POST_CHANGE


def test_rule3_alive_unhealthy_beats_quick():
    assert classify(fail(alive=True, uptime=0.1), P) is FailureClass.UNHEALTHY


def test_rule4_quick_death_strictly_below():
    assert classify(fail(uptime=9.99), P) is FailureClass.QUICK_DEATH
    assert classify(fail(uptime=10.0), P) is FailureClass.LATE_DEATH


def test_rule5_late_death_and_unknown_uptime():
    assert classify(fail(uptime=1000.0), P) is FailureClass.LATE_DEATH
    assert classify(fail(uptime=None), P) is FailureClass.LATE_DEATH


def test_classify_uses_policy_windows():
    p = RecoveryPolicy(quick_death=1.0, post_change_window=5.0)
    assert classify(fail(uptime=2.0), p) is FailureClass.LATE_DEATH
    assert classify(fail(since_change=10.0, uptime=0.5), p) is FailureClass.QUICK_DEATH


# -- contract fixtures ----------------------------------------------------------

def test_fixture_exit_127_enters_rollback():
    d = Ladder(RecoveryPolicy()).on_failure(
        fail(exit_code=127, uptime=0.01, alive=False, since_change=None), ALL)
    assert isinstance(d, Decision)
    assert d.failure_class is FailureClass.NOT_FOUND
    assert d.failure_class == "not_found"
    assert (d.rung, d.action) == ("rollback", "rollback")


def test_fixture_three_quick_deaths_escalate():
    ladder = Ladder(RecoveryPolicy())
    decisions = [ladder.on_failure(fail(exit_code=1, uptime=2.0), ALL) for _ in range(4)]
    assert [d.rung for d in decisions] == ["restart", "restart", "restart", "rollback"]
    assert [d.attempt for d in decisions] == [1, 2, 3, 1]
    assert "escalate" in names(decisions[3].events)
    assert all("escalate" not in names(d.events) for d in decisions[:3])


def test_fixture_no_checkpoint_skips_to_clean_then_quarantine():
    unavailable = {"rollback", "older", "clean"}
    d = Ladder(RecoveryPolicy()).on_failure(fail(exit_code=127),
                                            lambda r: r not in unavailable)
    assert d.rung == "quarantine"
    ev = names(d.events)
    assert "rung_skipped" in ev and "quarantine" in ev
    skipped = [e["rung"] for e in d.events if e["event"] == "rung_skipped"]
    assert skipped == ["rollback", "older", "clean"]
    assert all(e["detail"] == {"reason": "unavailable"}
               for e in d.events if e["event"] == "rung_skipped")


def test_fixture_bad_config_warns_and_defaults(caplog):
    caplog.set_level(logging.WARNING, logger=LOGGER)
    p = RecoveryPolicy.from_config(
        {"restart_tries": -1, "ladder": ["restart", "bogus"], "zzz": 1}, source="fleet.json")
    assert p.restart_tries == 3
    assert list(p.ladder) == ["restart", "quarantine"]
    assert len(recovery_warnings(caplog)) == 3


# -- ladder: entry, escalation, skips, quarantine last -------------------------

@pytest.mark.parametrize("f,cls", [
    (fail(exit_code=127), FailureClass.NOT_FOUND),
    (fail(since_change=3.0), FailureClass.POST_CHANGE),
])
def test_entry_at_rollback(f, cls):
    d = Ladder(RecoveryPolicy()).on_failure(f, ALL)
    assert (d.rung, d.failure_class, d.attempt) == ("rollback", cls, 1)
    assert names(d.events) == ["failure"]


@pytest.mark.parametrize("f,cls", [
    (fail(uptime=1.0), FailureClass.QUICK_DEATH),
    (fail(alive=True), FailureClass.UNHEALTHY),
    (fail(uptime=999.0), FailureClass.LATE_DEATH),
])
def test_entry_at_restart(f, cls):
    d = Ladder(RecoveryPolicy()).on_failure(f, ALL)
    assert (d.rung, d.failure_class, d.attempt) == ("restart", cls, 1)


def test_never_moves_down_on_failure():
    ladder = Ladder(RecoveryPolicy())
    assert ladder.on_failure(fail(exit_code=127), ALL).rung == "rollback"
    d = ladder.on_failure(fail(uptime=1.0), ALL)  # restart-class failure
    assert d.rung == "older"  # rollback used its one attempt; never back to restart
    assert names(d.events) == ["failure", "rung_skipped", "escalate"]


def test_higher_entry_rung_jumps_up_with_escalate():
    ladder = Ladder(RecoveryPolicy())
    ladder.on_failure(fail(uptime=1.0), ALL)
    d = ladder.on_failure(fail(exit_code=127), ALL)
    assert (d.rung, d.attempt) == ("rollback", 1)
    esc = [e for e in d.events if e["event"] == "escalate"]
    assert esc and esc[0]["detail"] == {"from": "restart", "to": "rollback"}
    assert "rung_skipped" not in names(d.events)


def test_full_climb_and_attempt_limits():
    ladder = Ladder(RecoveryPolicy(restart_tries=2, max_older=2))
    rungs = [ladder.on_failure(fail(uptime=1.0), ALL) for _ in range(8)]
    assert [(d.rung, d.attempt) for d in rungs] == [
        ("restart", 1), ("restart", 2), ("rollback", 1), ("older", 1), ("older", 2),
        ("clean", 1), ("quarantine", 1), ("quarantine", 2)]
    assert [d.action for d in rungs] == [d.rung for d in rungs]


def test_exhausted_rung_skipped_event():
    ladder = Ladder(RecoveryPolicy(restart_tries=1))
    ladder.on_failure(fail(uptime=1.0), ALL)
    d = ladder.on_failure(fail(uptime=1.0), ALL)
    skip = [e for e in d.events if e["event"] == "rung_skipped"]
    assert [(e["rung"], e["detail"]["reason"]) for e in skip] == [("restart", "exhausted")]


def test_zero_restart_tries_skips_restart():
    d = Ladder(RecoveryPolicy(restart_tries=0)).on_failure(fail(uptime=1.0), ALL)
    assert d.rung == "rollback"
    assert d.events[1]["event"] == "rung_skipped"


def test_older_asks_available_each_attempt():
    asked = []
    older_left = [2]

    def available(rung):
        asked.append(rung)
        if rung == "older":
            return older_left[0] > 0
        return True

    ladder = Ladder(RecoveryPolicy(restart_tries=0))
    assert ladder.on_failure(fail(), available).rung == "rollback"
    for expected in [1, 2]:
        d = ladder.on_failure(fail(), available)
        assert (d.rung, d.attempt) == ("older", expected)
        older_left[0] -= 1
    d = ladder.on_failure(fail(), available)  # no more older checkpoints
    assert d.rung == "clean"
    assert any(e["rung"] == "older" and e["detail"]["reason"] == "unavailable"
               for e in d.events if e["event"] == "rung_skipped")


def test_quarantine_never_asks_available_and_is_last():
    asked = []
    d = Ladder(RecoveryPolicy()).on_failure(fail(uptime=1.0),
                                            lambda r: asked.append(r) or False)
    assert d.rung == "quarantine"
    assert "quarantine" not in asked
    assert asked == ["restart", "rollback", "older", "clean"]


def test_quarantine_event_once_then_stays():
    ladder = Ladder(RecoveryPolicy(ladder=("quarantine",)))
    d1 = ladder.on_failure(fail(at=10.0), ALL)
    d2 = ladder.on_failure(fail(at=20.0, exit_code=127), ALL)
    assert names(d1.events) == ["failure", "quarantine"]
    assert names(d2.events) == ["failure"]
    assert (d2.rung, d2.attempt) == ("quarantine", 2)
    assert ladder.state()["quarantined_since"] == 10.0


def test_available_raising_counts_unavailable(caplog):
    def boom(rung):
        raise RuntimeError("host bug")
    d = Ladder(RecoveryPolicy()).on_failure(fail(), boom)
    assert d.rung == "quarantine"
    assert recovery_warnings(caplog)


def test_reordered_ladder_entry_rules():
    p = RecoveryPolicy.from_config({"ladder": ["restart", "clean", "quarantine"]}, source="t")
    assert Ladder(p).on_failure(fail(exit_code=127), ALL).rung == "clean"
    assert Ladder(p).on_failure(fail(uptime=1.0), ALL).rung == "restart"


def test_events_shape_and_json_safe():
    d = Ladder(RecoveryPolicy()).on_failure(fail(uptime=1.0), lambda r: False)
    for ev in d.events:
        assert set(ev) == {"event", "at", "service", "rung", "attempt",
                           "failure_class", "detail"}
        assert ev["at"] == 1000.0
        assert ev["failure_class"] == "quick_death"
        json.dumps(ev)
    assert d.events[0]["detail"]["uptime"] == 1.0


# -- on_stable / on_change -----------------------------------------------------

def test_on_stable_resets_and_emits_recovered():
    ladder = Ladder(RecoveryPolicy(), clock=lambda: 42.0)
    for _ in range(4):
        ladder.on_failure(fail(uptime=1.0), ALL)
    assert ladder.rung == "rollback"
    assert ladder.on_stable(299.0) == []  # not stable yet
    assert ladder.rung == "rollback"
    ev = ladder.on_stable(300.0)
    assert names(ev) == ["recovered"] and ev[0]["at"] == 42.0 and ev[0]["rung"] == "rollback"
    assert ladder.rung == "restart"
    assert ladder.on_failure(fail(uptime=1.0), ALL).attempt == 1


def test_on_stable_from_quarantine_clears_it():
    ladder = Ladder(RecoveryPolicy(ladder=("quarantine",)))
    ladder.on_failure(fail(), ALL)
    assert names(ladder.on_stable(1e6)) == ["recovered"]
    st = ladder.state()
    assert st["quarantined_since"] is None and not ladder.quarantined


def test_on_change_resets_and_emits_rearm():
    ladder = Ladder(RecoveryPolicy(), clock=lambda: 7.0)
    ladder.on_failure(fail(exit_code=127), ALL)
    ev = ladder.on_change()
    assert names(ev) == ["rearm"] and ev[0]["at"] == 7.0
    assert ladder.state()["rung"] == "restart" and ladder.state()["attempts"] == 0


def test_reset_on_fresh_ladder_is_silent():
    ladder = Ladder(RecoveryPolicy())
    assert ladder.on_stable(1e6) == []
    assert ladder.on_change() == []


# -- state round trip ----------------------------------------------------------

def test_state_round_trip_resumes_same_rung():
    p = RecoveryPolicy()
    a = Ladder(p)
    for _ in range(2):
        a.on_failure(fail(uptime=1.0), ALL)
    st = json.loads(json.dumps(a.state()))
    b = Ladder(p, st)
    assert b.state() == a.state()
    d = b.on_failure(fail(uptime=1.0), ALL)
    assert (d.rung, d.attempt) == ("restart", 3)
    assert b.on_failure(fail(uptime=1.0), ALL).rung == "rollback"


def test_state_round_trip_in_quarantine_keeps_reprobe_schedule():
    p = RecoveryPolicy(ladder=("quarantine",), reprobe_interval=100.0)
    a = Ladder(p)
    a.on_failure(fail(at=0.0), ALL)
    assert a.reprobe_due(150.0)
    b = Ladder(p, json.loads(json.dumps(a.state())))
    assert b.quarantined and b.state() == a.state()
    assert not b.reprobe_due(200.0)
    assert b.reprobe_due(250.0)
    assert names(b.on_failure(fail(at=260.0), ALL).events) == ["failure"]


def test_fresh_quarantine_only_ladder_round_trips_unquarantined():
    p = RecoveryPolicy(ladder=("quarantine",))
    a = Ladder(p)
    b = Ladder(p, a.state())
    assert b.state() == a.state() and not b.quarantined and not b.reprobe_due(1e12)


@pytest.mark.parametrize("bad", ["junk", {"rung": "restart"}, {"rung": "restart", "attempts": -1},
                                 {"rung": "nope", "rung_index": "x", "attempts": 0},
                                 {"rung": "restart", "attempts": 0, "failure_class": "zz"}])
def test_bad_state_warns_and_starts_fresh(bad, caplog):
    ladder = Ladder(RecoveryPolicy(), bad)
    assert ladder.state()["rung"] == "restart" and ladder.state()["attempts"] == 0
    assert len(recovery_warnings(caplog)) == 1


def test_state_rung_missing_from_new_ladder_clamps(caplog):
    st = Ladder(RecoveryPolicy()).state() | {"rung": "older", "rung_index": 2, "attempts": 1}
    ladder = Ladder(RecoveryPolicy(ladder=("restart", "quarantine")), st)
    assert ladder.rung == "quarantine"
    assert len(recovery_warnings(caplog)) == 1


# -- reprobe -------------------------------------------------------------------

def test_reprobe_due_every_interval_only_in_quarantine():
    ladder = Ladder(RecoveryPolicy(ladder=("restart", "quarantine"), restart_tries=0,
                                   reprobe_interval=600.0))
    assert not ladder.reprobe_due(1e9)
    ladder.on_failure(fail(at=1000.0), ALL)
    assert ladder.quarantined
    assert not ladder.reprobe_due(1599.0)
    assert ladder.reprobe_due(1600.0)
    assert not ladder.reprobe_due(1600.0)  # consumed
    assert not ladder.reprobe_due(2199.0)
    assert ladder.reprobe_due(2200.0)


def test_reprobe_clock_step_back_reanchors():
    ladder = Ladder(RecoveryPolicy(ladder=("quarantine",), reprobe_interval=10.0))
    ladder.on_failure(fail(at=1000.0), ALL)
    assert not ladder.reprobe_due(500.0)
    assert ladder.reprobe_due(510.0)


def test_on_change_rearms_from_quarantine():
    ladder = Ladder(RecoveryPolicy(ladder=("quarantine",)))
    ladder.on_failure(fail(), ALL)
    assert names(ladder.on_change()) == ["rearm"]
    assert not ladder.reprobe_due(1e12)


# -- from_config (F17) ---------------------------------------------------------

def test_from_config_none_is_defaults_silent(caplog):
    assert RecoveryPolicy.from_config(None, source="x") == RecoveryPolicy()
    assert RecoveryPolicy.from_config({}, source="x") == RecoveryPolicy()
    assert recovery_warnings(caplog) == []
    p = RecoveryPolicy()
    assert p.ladder == ("restart", "rollback", "older", "clean", "quarantine")
    assert (p.restart_tries, p.stable_after, p.quick_death, p.post_change_window,
            p.reprobe_interval, p.max_older) == (3, 300.0, 10.0, 120.0, 600.0, 3)
    assert (p.on_degraded, p.clean_cmd, p.clean_paths) == (None, None, [])


def test_from_config_valid_values_no_warnings(caplog):
    p = RecoveryPolicy.from_config({
        "ladder": ["rollback", "quarantine"], "restart_tries": 0, "stable_after": 5,
        "quick_death": 1.5, "post_change_window": 0, "reprobe_interval": 2,
        "max_older": 1, "on_degraded": ["notify"], "clean_cmd": ["make", "clean"],
        "clean_paths": ["cache"]}, source="x")
    assert recovery_warnings(caplog) == []
    assert p.ladder == ("rollback", "quarantine") and p.stable_after == 5.0
    assert isinstance(p.stable_after, float)
    assert p.on_degraded == ["notify"] and p.clean_cmd == ["make", "clean"]
    assert p.clean_paths == ["cache"]


@pytest.mark.parametrize("key,raw,used", [
    ("restart_tries", "3", 3), ("restart_tries", 2.5, 3), ("restart_tries", True, 3),
    ("stable_after", -1, 300.0), ("quick_death", "x", 10.0),
    ("post_change_window", float("nan"), 120.0), ("reprobe_interval", 0, 600.0),
    ("max_older", -2, 3), ("on_degraded", "notify.sh", None), ("on_degraded", [], None),
    ("clean_cmd", [1], None), ("clean_paths", "cache", []),
])
def test_from_config_bad_key_one_warning_naming_value_used(key, raw, used, caplog):
    p = RecoveryPolicy.from_config({key: raw}, source="meta.json")
    assert getattr(p, key) == used
    warns = recovery_warnings(caplog)
    assert len(warns) == 1
    msg = warns[0].getMessage()
    assert key in msg and repr(used) in msg and "meta.json" in msg


@pytest.mark.parametrize("raw,used", [
    (["restart"], ("restart", "quarantine")),
    ([], ("quarantine",)),
    (["restart", "quarantine", "rollback"], ("restart", "quarantine")),
    (["restart", "restart", "quarantine"], ("restart", "quarantine")),
    ("restart", ("restart", "rollback", "older", "clean", "quarantine")),
    ([1, 2], ("restart", "rollback", "older", "clean", "quarantine")),
])
def test_from_config_ladder_repairs(raw, used, caplog):
    p = RecoveryPolicy.from_config({"ladder": raw}, source="x")
    assert p.ladder == used
    assert len(recovery_warnings(caplog)) == 1
    assert repr(used) in recovery_warnings(caplog)[0].getMessage()


@pytest.mark.parametrize("cfg", ["nope", 5, ["a"], {1: 2}])
def test_from_config_never_raises_on_garbage(cfg, caplog):
    p = RecoveryPolicy.from_config(cfg, source="x")
    assert p == RecoveryPolicy()
    assert len(recovery_warnings(caplog)) == 1


def test_direct_policy_without_quarantine_is_repaired(caplog):
    p = RecoveryPolicy(ladder=("restart",))
    assert p.ladder == ("restart", "quarantine")
    assert len(recovery_warnings(caplog)) == 1
    assert Ladder(p).on_failure(fail(exit_code=127), ALL).rung == "quarantine"


# -- emit ----------------------------------------------------------------------

def _events(n=1, name="failure"):
    return [{"event": name, "at": float(i), "service": None, "rung": "restart",
             "attempt": 1, "failure_class": FailureClass.QUICK_DEATH, "detail": {"i": i}}
            for i in range(n)]


def test_emit_appends_json_lines_and_fills_service(tmp_path):
    path = tmp_path / "svc" / "events.jsonl"
    emit(_events(2), events_path=path, policy=RecoveryPolicy(), service="web", cwd=None)
    emit([{"event": "rearm"}], events_path=path, policy=RecoveryPolicy(), service="web",
         cwd=None)
    lines = [json.loads(x) for x in path.read_text().splitlines()]
    assert [x["event"] for x in lines] == ["failure", "failure", "rearm"]
    assert all(x["service"] == "web" for x in lines)
    assert lines[0]["failure_class"] == "quick_death"
    assert set(lines[2]) == {"event", "at", "service", "rung", "attempt",
                             "failure_class", "detail"}
    assert isinstance(lines[2]["at"], float)


def test_emit_caps_file_at_1000_lines(tmp_path):
    path = tmp_path / "events.jsonl"
    path.write_text("".join(json.dumps({"old": i}) + "\n" for i in range(995)))
    emit(_events(10), events_path=path, policy=RecoveryPolicy(), service="s", cwd=None)
    lines = path.read_text().splitlines()
    assert len(lines) == 1000
    assert json.loads(lines[-1])["detail"] == {"i": 9}
    assert json.loads(lines[0]) == {"old": 5}
    assert not (tmp_path / "events.jsonl.tmp").exists()


def test_emit_log_levels(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger=LOGGER)
    evs = [{"event": n} for n in ("failure", "escalate", "rung_skipped", "quarantine",
                                  "reprobe", "reprobe_skipped", "recovered", "rearm")]
    emit(evs, events_path=tmp_path / "e.jsonl", policy=RecoveryPolicy(), service="s",
         cwd=None)
    levels = {r.getMessage().split()[1]: r.levelno
              for r in caplog.records if r.name == LOGGER}
    assert levels["recovered"] == logging.INFO and levels["rearm"] == logging.INFO
    for n in ("failure", "escalate", "rung_skipped", "quarantine", "reprobe",
              "reprobe_skipped"):
        assert levels[n] == logging.WARNING


def test_emit_never_raises_on_unwritable_path(tmp_path, caplog):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    emit(_events(1) + ["not a dict"], events_path=blocker / "sub" / "events.jsonl",
         policy=RecoveryPolicy(), service="s", cwd=None)
    msgs = [r.getMessage() for r in recovery_warnings(caplog)]
    assert any("cannot write events file" in m for m in msgs)
    assert any("not a dict" in m for m in msgs)


HOOK = ("import os, sys, json\n"
        "ev = json.loads(os.environ['HP_EVENT'])\n"
        "rec = {'event': ev['event'], 'cwd': os.getcwd(), 'sid': os.getsid(0), 'pid': os.getpid()}\n"
        "open(sys.argv[1], 'a').write(json.dumps(rec) + '\\n')\n"
        "print('hook-ran', ev['event'])\n")


def _wait_lines(path, n, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists() and len(path.read_text().splitlines()) >= n:
            return [json.loads(x) for x in path.read_text().splitlines()]
        time.sleep(0.05)
    raise AssertionError(f"hook output {path} did not reach {n} lines")


def _wait_gone(pids, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        alive = []
        for pid in pids:
            try:
                with open(f"/proc/{pid}/stat") as fh:
                    if fh.read().rsplit(")", 1)[1].split()[0] != "Z":
                        alive.append(pid)
            except OSError:
                pass
        if not alive:
            return
        time.sleep(0.05)
    raise AssertionError(f"hook processes still running: {pids}")


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="uses /proc")
def test_emit_starts_detached_hook_once_per_event(tmp_path, reap_test_processes):
    out = tmp_path / "hook-out.jsonl"
    workdir = tmp_path / "work"
    workdir.mkdir()
    policy = RecoveryPolicy(on_degraded=[sys.executable, "-c", HOOK, str(out)])
    evdir = tmp_path / "svc"
    emit(_events(1) + [{"event": "recovered"}], events_path=evdir / "events.jsonl",
         policy=policy, service="web", cwd=workdir)
    recs = _wait_lines(out, 2)
    _wait_gone([r["pid"] for r in recs])
    assert sorted(r["event"] for r in recs) == ["failure", "recovered"]
    for r in recs:
        assert r["cwd"] == str(workdir)
        assert r["sid"] == r["pid"]  # own session
        assert r["sid"] != os.getsid(0)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and (evdir / "hook.log").read_text().count("hook-ran") < 2:
        time.sleep(0.05)
    assert (evdir / "hook.log").read_text().count("hook-ran") == 2


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="uses /proc")
def test_emit_does_not_wait_for_hook(tmp_path, reap_test_processes):
    out = tmp_path / "slow.txt"
    slow = ("import sys, time\ntime.sleep(1.0)\nopen(sys.argv[1], 'w').write('done')\n")
    policy = RecoveryPolicy(on_degraded=[sys.executable, "-c", slow, str(out)])
    t0 = time.monotonic()
    emit(_events(1), events_path=tmp_path / "events.jsonl", policy=policy, service="s",
         cwd=tmp_path)
    assert time.monotonic() - t0 < 0.9
    assert not out.exists()
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and not out.exists():
        time.sleep(0.05)
    assert out.read_text() == "done"
    time.sleep(0.2)  # let the hook exit and be reaped before the leak check


def test_emit_hook_cannot_start_warns(tmp_path, caplog):
    path = tmp_path / "events.jsonl"
    policy = RecoveryPolicy(on_degraded=[str(tmp_path / "no-such-hook")])
    emit(_events(1), events_path=path, policy=policy, service="s", cwd=tmp_path)
    policy2 = RecoveryPolicy(on_degraded=[sys.executable, "-c", "pass"])
    emit(_events(1), events_path=path, policy=policy2, service="s",
         cwd=tmp_path / "missing-cwd")
    hook_warns = [r for r in recovery_warnings(caplog) if "could not start" in r.getMessage()]
    assert len(hook_warns) == 2
    assert len(path.read_text().splitlines()) == 2  # events still recorded


def test_emit_never_raises_on_unencodable_detail_or_bad_policy(tmp_path, caplog):
    path = tmp_path / "events.jsonl"
    cyc: dict = {}
    cyc["self"] = cyc
    emit([{"event": "failure", "detail": cyc}, {"event": "failure", "at": float("nan")}],
         events_path=path, policy=RecoveryPolicy(), service="s", cwd=None)
    lines = path.read_text().splitlines()
    assert len(lines) == 2
    for line in lines:
        json.loads(line, parse_constant=lambda c: pytest.fail(f"non-strict JSON {c}"))
    emit(_events(1), events_path=path, policy=None, service="s", cwd=None)  # type: ignore[arg-type]
    emit(None, events_path=path, policy=RecoveryPolicy(), service="s", cwd=None)  # type: ignore[arg-type]
    assert len(path.read_text().splitlines()) == 3


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="uses /proc")
def test_emit_hook_still_starts_when_hook_log_unopenable(tmp_path, caplog,
                                                         reap_test_processes):
    evdir = tmp_path / "svc"
    (evdir / "hook.log").mkdir(parents=True)  # a directory: cannot be opened as a log
    out = tmp_path / "hook-out.jsonl"
    policy = RecoveryPolicy(on_degraded=[sys.executable, "-c", HOOK, str(out)])
    emit(_events(1), events_path=evdir / "events.jsonl", policy=policy, service="s",
         cwd=tmp_path)
    recs = _wait_lines(out, 1)
    _wait_gone([r["pid"] for r in recs])
    assert any("cannot open hook log" in r.getMessage() for r in recovery_warnings(caplog))
    assert not any("could not start" in r.getMessage() for r in recovery_warnings(caplog))


def test_state_is_strict_json_in_every_phase():
    ladder = Ladder(RecoveryPolicy(restart_tries=1, max_older=1), clock=lambda: 5.0)
    states = [ladder.state()]
    for _ in range(6):
        ladder.on_failure(fail(uptime=1.0), ALL)
        states.append(ladder.state())
    ladder.reprobe_due(1e9)
    states.append(ladder.state())
    ladder.on_change()
    states.append(ladder.state())
    for st in states:
        assert json.loads(json.dumps(st, allow_nan=False)) == st
        assert Ladder(ladder.policy, st).state() == st
