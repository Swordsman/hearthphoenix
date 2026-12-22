"""Integration: the F16 recovery ladder on real bootstraps (spec 5.2.17).

Every rung runs against real bootstrap subreapers and daemons: restart
(bootstrap backoff and the loop's CAS restart), rollback to the previous
launch record, older records, clean (clean_cmd then a fresh bootstrap),
quarantine with reprobe, and re-arm by relaunch. Short timings come from
per-service ``recovery`` settings; every wait polls with a deadline.
"""

from __future__ import annotations

import json
import os
import signal
import stat
import sys
import time
from pathlib import Path

import pytest

from hearthphoenix.bootstrap_handle import BootstrapHandle
from hearthphoenix.fleet import FleetManager
from hearthphoenix.fleet_health import FleetHealthLoop, read_health
from hearthphoenix.health import HealthResult, HealthStatus

PY = sys.executable
GOOD = [PY, "-c", "import time; time.sleep(600)"]
BAD = [PY, "-c", "import sys; sys.exit(3)"]
BAD2 = [PY, "-c", "import sys; sys.exit(4)"]
FAST = {"stable_after": 0.5, "reprobe_interval": 1.0}


# -- helpers ------------------------------------------------------------------

def wait_for(pred, timeout=20.0, step=0.05):
    """Poll *pred* until true or *timeout* elapses; return its last value."""
    deadline = time.monotonic() + timeout
    while True:
        value = pred()
        if value or time.monotonic() >= deadline:
            return value
        time.sleep(step)


def tick_until(loop, pred, timeout=25.0, step=0.1):
    """Tick *loop* until *pred* holds (or the deadline passes)."""
    def once():
        loop.tick()
        return pred()
    return wait_for(once, timeout, step)


def events(fleet, name):
    """Event names recorded in the service's events.jsonl, in order."""
    path = Path(fleet.root) / name / "events.jsonl"
    if not path.exists():
        return []
    return [json.loads(line)["event"] for line in path.read_text().splitlines()]


def event_list(fleet, name):
    path = Path(fleet.root) / name / "events.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] \
        if path.exists() else []


def meta(fleet, name):
    return json.loads((Path(fleet.root) / name / "meta.json").read_text())


def history(fleet, name):
    path = Path(fleet.root) / name / "meta.history.json"
    return json.loads(path.read_text()) if path.exists() else []


def state(fleet, name):
    try:
        return BootstrapHandle.attach(Path(fleet.root) / name).state()
    except Exception:
        return {}


def health_status(fleet, name):
    rec = read_health(Path(fleet.root) / name)
    return rec and rec["status"]


def running_argv(fleet, name):
    """argv of the live daemon, or None."""
    st = state(fleet, name)
    h = BootstrapHandle.attach(Path(fleet.root) / name)
    if st.get("status") == "running" and h.daemon_alive() and h.bootstrap_alive():
        return st.get("argv")
    return None


def _pids_mentioning(text: str) -> list[int]:
    """Live pids whose cmdline or environment mentions *text* (bootstraps name
    their state path in argv; daemons carry it in HEARTH_PHOENIX_BOOTSTRAP_STATE)."""
    needle = text.encode()
    found = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit() or int(entry) == os.getpid():
            continue
        for part in ("cmdline", "environ"):
            try:
                with open(f"/proc/{entry}/{part}", "rb") as fh:
                    if needle in fh.read():
                        found.append(int(entry))
                        break
            except OSError:
                break
    return found


def _kill_everything(fleet, loops):
    """Kill every bootstrap and daemon of this fleet root, then reap the
    bootstraps this process started. Repeats until none is left, so a
    bootstrap respawning while being killed leaves no orphan."""
    root = str(fleet.root)
    for _ in range(20):
        pids = _pids_mentioning(root)
        if not pids:
            break
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        time.sleep(0.05)
    handles = list(fleet._handles.values())
    for loop in loops:
        handles += list(loop.relaunched.values())
    for h in handles:
        if h.proc is not None:
            try:
                h.proc.kill()
            except OSError:
                pass
            try:
                h.proc.wait(5)
            except Exception:
                pass


@pytest.fixture
def env(tmp_path):
    fleet = FleetManager(tmp_path / "fleet")
    loops: list[FleetHealthLoop] = []

    def new_loop(**kw):
        kw.setdefault("grace", 0.0)
        loop = FleetHealthLoop(fleet, **kw)
        loops.append(loop)
        return loop
    try:
        yield fleet, new_loop, tmp_path
    finally:
        _kill_everything(fleet, loops)


def launch(fleet, name, cmd, **kw):
    kw.setdefault("graceful_timeout", 1.0)
    kw.setdefault("cwd", str(Path(fleet.root).parent))
    return fleet.launch(name, cmd, **kw)


def launch_good(fleet, name, **kw):
    h = launch(fleet, name, GOOD, **kw)
    assert wait_for(lambda: h.generation() >= 1 and h.daemon_alive())
    return h


def relaunch(fleet, name, cmd, **kw):
    """Operator relaunch: FIFO exit, then launch with *cmd* (a deliberate change)."""
    assert wait_for(lambda: state(fleet, name).get("generation", 0) >= 1
                    and (fleet.root / name / "control.fifo").exists())
    fleet.stop(name, timeout=10)
    return launch(fleet, name, cmd, **kw)


# -- rungs ----------------------------------------------------------------------

def test_restart_rung_cas_restart_and_bootstrap_backoff(env):
    """restart: the loop CAS-restarts an unhealthy-but-alive daemon; its own
    commanded kill is not counted again; died deaths stay on restart while the
    bootstrap respawns them."""
    fleet, new_loop, _ = env
    h = launch_good(fleet, "a", recovery={**FAST, "restart_tries": 5})
    loop = new_loop(unhealthy_threshold=1)
    sick = [True]
    loop.register("a", lambda: HealthResult(
        status=HealthStatus.UNHEALTHY if sick[0] else HealthStatus.HEALTHY))
    loop.tick()
    assert wait_for(lambda: h.generation() == 2 and h.daemon_alive())
    sick[0] = False
    tick_until(loop, lambda: health_status(fleet, "a") == "healthy")
    rec = json.loads((fleet.root / "a" / "recovery.json").read_text())
    assert (rec["rung"], rec["attempts"]) == ("restart", 1)
    evs = event_list(fleet, "a")
    assert [(e["event"], e["rung"], e["failure_class"]) for e in evs] == [
        ("failure", "restart", "unhealthy")]
    assert state(fleet, "a")["last_exit"]["cause"] == "commanded"
    # stays healthy for stable_after: recovered, ladder reset
    assert tick_until(loop, lambda: "recovered" in events(fleet, "a"))
    assert read_health(fleet.root / "a")["recovery"]["engaged"] is False


def test_restart_rung_counts_only_died_deaths(env, tmp_path):
    """A daemon that keeps dying climbs restart via the bootstrap's backoff
    (no loop command), then escalates."""
    fleet, new_loop, _ = env
    launch(fleet, "a", BAD, recovery={**FAST, "restart_tries": 2,
                                      "post_change_window": 0.0})
    loop = new_loop()
    assert tick_until(loop, lambda: "escalate" in events(fleet, "a"))
    evs = event_list(fleet, "a")
    fails = [e for e in evs if e["event"] == "failure"]
    assert fails[0]["failure_class"] == "quick_death"
    assert fails[0]["detail"]["exit_code"] == 3
    assert [e["attempt"] for e in evs if e["event"] == "failure"][:2] == [None, 1]


def test_fixture_post_change_rolls_back(env):
    """Fixture post-change-rolls-back: good cmd, then relaunch with a failing
    cmd -> meta.daemon_cmd is the good cmd again. A POST_CHANGE failure enters
    the ladder at rollback directly."""
    fleet, new_loop, _ = env
    launch_good(fleet, "svc", recovery=FAST)
    relaunch(fleet, "svc", BAD, recovery=FAST)
    assert meta(fleet, "svc")["daemon_cmd"] == BAD
    assert history(fleet, "svc")[0]["daemon_cmd"] == GOOD
    loop = new_loop()
    assert tick_until(loop, lambda: running_argv(fleet, "svc") == GOOD)
    assert meta(fleet, "svc")["daemon_cmd"] == GOOD
    # reversible: the failing record is a checkpoint now
    assert [r["daemon_cmd"] for r in history(fleet, "svc")] == [BAD]
    evs = event_list(fleet, "svc")
    assert evs[0]["event"] == "failure" and evs[0]["failure_class"] == "post_change"
    assert evs[0]["detail"]["exit_code"] == 3
    assert health_status(fleet, "svc") == "degraded"  # above the restart rung
    assert tick_until(loop, lambda: health_status(fleet, "svc") == "healthy")
    assert "recovered" in events(fleet, "svc")


def test_fixture_post_change_rolls_back_escalate(env):
    """Fixture post-change-rolls-back, escalate: the same relaunch whose
    failures fall outside post_change_window climb restart, then escalate to
    rollback, and meta.daemon_cmd is the good cmd."""
    fleet, new_loop, _ = env
    cfg = {**FAST, "post_change_window": 0.0, "restart_tries": 1}
    launch_good(fleet, "svc", recovery=cfg)
    relaunch(fleet, "svc", BAD, recovery=cfg)
    loop = new_loop()
    assert tick_until(loop, lambda: running_argv(fleet, "svc") == GOOD)
    assert meta(fleet, "svc")["daemon_cmd"] == GOOD
    names = events(fleet, "svc")
    assert "escalate" in names
    esc = [e for e in event_list(fleet, "svc") if e["event"] == "escalate"][0]
    assert esc["detail"] == {"from": "restart", "to": "rollback"}


def test_older_rung_walks_history(env):
    """older: rollback to the newest record fails too, so the next older
    record is relaunched."""
    fleet, new_loop, _ = env
    launch_good(fleet, "svc", recovery=FAST)
    relaunch(fleet, "svc", BAD, recovery=FAST)
    relaunch(fleet, "svc", BAD2, recovery=FAST)
    assert [r["daemon_cmd"] for r in history(fleet, "svc")] == [BAD, GOOD]
    loop = new_loop()
    assert tick_until(loop, lambda: running_argv(fleet, "svc") == GOOD, timeout=40)
    rungs = [(e["event"], e["rung"]) for e in event_list(fleet, "svc")
             if e["event"] in ("failure", "escalate")]
    assert ("escalate", "older") in rungs
    assert meta(fleet, "svc")["daemon_cmd"] == GOOD
    assert sorted(map(tuple, (r["daemon_cmd"] for r in history(fleet, "svc")))) \
        == sorted([tuple(BAD), tuple(BAD2)])


def test_clean_rung_runs_clean_cmd_then_fresh_bootstrap(env, tmp_path):
    """clean: with no checkpoint, clean_cmd runs in the service cwd and a
    fresh bootstrap relaunches the current record."""
    fleet, new_loop, _ = env
    work = tmp_path / "work"
    work.mkdir()
    (work / "dirty").write_text("x")
    daemon = [PY, "-c", "import os, sys, time\n"
              "sys.exit(5) if os.path.exists('dirty') else time.sleep(600)"]
    clean = [PY, "-c", "import os; os.remove('dirty'); open('cleaned', 'w').close()"]
    h = launch(fleet, "svc", daemon, cwd=str(work),
               recovery={**FAST, "restart_tries": 1, "post_change_window": 0.0,
                         "clean_cmd": clean})
    first_bootstrap = h.proc.pid
    loop = new_loop()
    assert tick_until(loop, lambda: (work / "cleaned").exists(), timeout=30)
    assert not (work / "dirty").exists()
    assert tick_until(loop, lambda: health_status(fleet, "svc") == "degraded"
                      and running_argv(fleet, "svc") == daemon)
    assert state(fleet, "svc")["bootstrap_pid"] != first_bootstrap
    names = events(fleet, "svc")
    skipped = [(e["rung"], e["detail"]["reason"]) for e in event_list(fleet, "svc")
               if e["event"] == "rung_skipped"]
    assert skipped == [("restart", "exhausted"), ("rollback", "unavailable"),
                       ("older", "unavailable")]
    assert "escalate" in names
    assert tick_until(loop, lambda: health_status(fleet, "svc") == "healthy")


def test_fixture_quarantine_then_rearm(env):
    """Fixture quarantine-then-rearm: a service that always fails, with no
    history, is quarantined (respawning stopped), reprobed on schedule, and
    re-armed by a relaunch with a good cmd."""
    fleet, new_loop, _ = env
    cfg = {**FAST, "restart_tries": 1}
    launch(fleet, "svc", BAD, recovery=cfg)
    loop = new_loop()
    seen = []

    def quarantined():
        seen.append(health_status(fleet, "svc"))
        return seen[-1] == "quarantined"
    assert tick_until(loop, quarantined, timeout=30)
    assert wait_for(lambda: state(fleet, "svc").get("status") == "stopped")
    assert BootstrapHandle.attach(fleet.root / "svc").bootstrap_alive()
    assert fleet.status("svc")["status"] == "quarantined"
    assert list(fleet.status_quarantined()) == ["svc"]
    assert fleet.health_all()["svc"]["status"] == "quarantined"
    gen = state(fleet, "svc")["generation"]
    # reprobe: one trial spawn per reprobe_interval, back to stopped after it fails
    assert tick_until(loop, lambda: "reprobe" in events(fleet, "svc"), timeout=10)
    assert wait_for(lambda: state(fleet, "svc")["generation"] > gen)
    assert tick_until(loop, lambda: state(fleet, "svc").get("status") == "stopped"
                      and health_status(fleet, "svc") == "quarantined")
    # re-arm by relaunch with a good cmd
    relaunch(fleet, "svc", GOOD, recovery=cfg)
    assert tick_until(loop, lambda: health_status(fleet, "svc") == "healthy")
    statuses = [s for s in seen + [health_status(fleet, "svc")] if s]
    assert "quarantined" in statuses and statuses[-1] == "healthy"
    names = events(fleet, "svc")
    assert "quarantine" in names and "rearm" in names, event_list(fleet, "svc")
    assert names.index("rearm") > names.index("quarantine")
    assert running_argv(fleet, "svc") == GOOD


def test_quarantined_bootstrap_killed_is_still_reprobed(env):
    """A quarantined service whose bootstrap is SIGKILLed (no exit command,
    state.json still says stopped) is not left down for an operator: the
    next reprobe relaunches it from meta.json."""
    fleet, new_loop, _ = env
    launch(fleet, "svc", BAD, recovery={**FAST, "restart_tries": 1})
    loop = new_loop()
    assert tick_until(loop, lambda: health_status(fleet, "svc") == "quarantined",
                      timeout=30)
    assert wait_for(lambda: state(fleet, "svc").get("status") == "stopped")
    loop.tick()  # observes the quarantine-stopped bootstrap
    old = state(fleet, "svc")["bootstrap_pid"]
    os.kill(old, signal.SIGKILL)
    assert wait_for(lambda: not BootstrapHandle.attach(fleet.root / "svc")
                    .bootstrap_alive())
    reprobes = events(fleet, "svc").count("reprobe")
    assert tick_until(loop, lambda: events(fleet, "svc").count("reprobe") > reprobes,
                      timeout=10)
    assert wait_for(lambda: state(fleet, "svc").get("bootstrap_pid") not in (None, old))
    assert tick_until(loop, lambda: state(fleet, "svc").get("status") == "stopped"
                      and health_status(fleet, "svc") == "quarantined")


def test_not_found_reprobe_skipped_until_executable_exists(env, tmp_path):
    """NOT_FOUND: reprobes are skipped while the executable does not resolve;
    once it exists a reprobe trial runs it and a stable trial recovers."""
    fleet, new_loop, _ = env
    exe = tmp_path / "later.sh"
    launch(fleet, "svc", [str(exe)], recovery={**FAST, "stable_after": 0.3})
    loop = new_loop()
    assert tick_until(loop, lambda: health_status(fleet, "svc") == "quarantined",
                      timeout=30)
    fails = [e for e in event_list(fleet, "svc") if e["event"] == "failure"]
    assert fails[0]["failure_class"] == "not_found"
    assert tick_until(loop, lambda: "reprobe_skipped" in events(fleet, "svc"), timeout=10)
    assert "reprobe" not in events(fleet, "svc")
    exe.write_text("#!/bin/sh\nexec sleep 600\n")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    assert tick_until(loop, lambda: "recovered" in events(fleet, "svc"), timeout=15)
    assert "reprobe" in events(fleet, "svc")
    assert health_status(fleet, "svc") == "healthy"
    assert running_argv(fleet, "svc") == [str(exe)]


def test_unhealthy_alive_climbs_to_quarantine_then_reprobes(env):
    """An alive daemon that never passes its health check is restarted,
    relaunched clean, quarantined, then reprobed: never stopped for good."""
    fleet, new_loop, _ = env
    launch_good(fleet, "svc", recovery={**FAST, "restart_tries": 1})
    loop = new_loop(unhealthy_threshold=1)
    loop.register("svc", lambda: HealthResult(status=HealthStatus.UNHEALTHY))
    assert tick_until(loop, lambda: health_status(fleet, "svc") == "quarantined",
                      timeout=30)
    names = events(fleet, "svc")
    assert names.count("failure") >= 3 and "quarantine" in names
    assert wait_for(lambda: state(fleet, "svc").get("status") == "stopped")
    assert tick_until(loop, lambda: "reprobe" in events(fleet, "svc"), timeout=10)


# -- cross-cutting criteria ------------------------------------------------------

def test_operator_restart_never_counted(env):
    """Operator restarts (cause commanded) are never failures."""
    fleet, new_loop, _ = env
    launch_good(fleet, "svc", recovery=FAST)
    loop = new_loop()
    loop.tick()
    for _ in range(4):
        fleet.restart("svc", timeout=10)
        loop.tick()
    assert state(fleet, "svc")["last_exit"]["cause"] == "commanded"
    assert "failure" not in events(fleet, "svc")
    assert read_health(fleet.root / "svc")["recovery"]["engaged"] is False
    assert health_status(fleet, "svc") == "healthy"


def test_ladder_state_survives_loop_restart(env):
    """A restarted loop resumes on the same rung from recovery.json and keeps
    the service quarantined (no relaunch), reprobing on schedule."""
    fleet, new_loop, _ = env
    launch(fleet, "svc", BAD, recovery={**FAST, "restart_tries": 1})
    loop = new_loop()
    assert tick_until(loop, lambda: health_status(fleet, "svc") == "quarantined",
                      timeout=30)
    assert wait_for(lambda: state(fleet, "svc").get("status") == "stopped")
    before = json.loads((fleet.root / "svc" / "recovery.json").read_text())
    loop2 = new_loop()
    rec = loop2.tick()["svc"]
    assert rec["status"] == "quarantined"
    assert rec["recovery"]["rung"] == before["rung"] == "quarantine"
    assert rec["recovery"]["quarantined_since"] == before["quarantined_since"]
    assert loop2.relaunched == {}
    assert tick_until(loop2, lambda: "reprobe" in events(fleet, "svc"), timeout=10)


def test_dead_bootstrap_resurrected_then_counted(env):
    """Each dead bootstrap is a failure; the restart rung resurrects it."""
    fleet, new_loop, _ = env
    h = launch_good(fleet, "svc", recovery=FAST)
    loop = new_loop()
    loop.tick()
    h.proc.send_signal(signal.SIGKILL)
    h.proc.wait(5)
    assert tick_until(loop, lambda: running_argv(fleet, "svc") == GOOD)
    fails = [e for e in event_list(fleet, "svc") if e["event"] == "failure"]
    assert len(fails) == 1 and fails[0]["rung"] == "restart"
    assert fails[0]["detail"]["alive"] is False
