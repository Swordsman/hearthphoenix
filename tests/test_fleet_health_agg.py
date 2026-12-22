"""Unit tests: FleetManager ordered shutdown, emergency stop_all, health_all.

No processes are spawned: service dirs are written by hand and the
bootstrap handles are replaced by recording fakes.
"""

from __future__ import annotations

import inspect
import json
import os
import typing
from pathlib import Path

import pytest

from hearthphoenix import lockfile
from hearthphoenix.bootstrap_handle import BootstrapError
from hearthphoenix.fleet import FleetManager
from hearthphoenix.mcp_schema import generate_tools, tool_from_callable
from hearthphoenix.procid import proc_start_jiffies

ME = os.getpid()
MY_JIFFIES = proc_start_jiffies(ME)
DEAD_PID = 2**22 - 7  # above default pid_max on most systems


class FakeHandle:
    """Records stop/shutdown calls into a shared journal."""

    def __init__(self, name: str, run_dir: Path, journal: list,
                 alive: bool = True, fail: bool = False) -> None:
        self.name = name
        self.state_path = run_dir / "state.json"
        self.proc = None
        self.journal = journal
        self.alive = alive
        self.fail = fail

    def bootstrap_alive(self) -> bool:
        return self.alive

    def shutdown(self, wait: bool = True, timeout: float = 15.0) -> None:
        self.journal.append(("shutdown", self.name, timeout))
        if self.fail:
            raise BootstrapError(f"{self.name} did not exit within {timeout}s")
        self.alive = False

    def stop(self, expect_generation=None, wait: bool = True,
             timeout: float = 15.0) -> None:
        self.journal.append(("stop", self.name, timeout))


def write_service(root: Path, name: str, *, priority=0, group=None,
                  respawn: str = "auto", status: str = "running",
                  health=None, meta_raw: str | None = None) -> Path:
    d = root / name
    d.mkdir(mode=0o700, parents=True)
    (d / "state.json").write_text(json.dumps({
        "bootstrap_pid": ME, "status": status,
        "daemon": {"pid": ME, "pgid": ME, "start_jiffies": MY_JIFFIES,
                   "generation": 1},
        "generation": 1, "respawn": respawn, "restarts": 0, "argv": ["x"],
        "config_hash": None, "reaped": [], "last_exit": None,
        "held_exit": None, "respawn_at": None, "launch_env_hash": "h"}))
    if meta_raw is not None:
        (d / "meta.json").write_text(meta_raw)
    else:
        (d / "meta.json").write_text(json.dumps({
            "group": group, "priority": priority, "health": None,
            "daemon_cmd": ["x"], "graceful_timeout": 1.0,
            "respawn": respawn, "env": None, "cwd": None}))
    if isinstance(health, str):
        (d / "health.json").write_text(health)
    elif health is not None:
        (d / "health.json").write_text(json.dumps(health))
    return d


def hj(status: str, failures: int = 0, gen: int = 1) -> dict:
    return {"status": status, "consecutive_failures": failures,
            "last_check": 123.5, "generation": gen}


@pytest.fixture
def fleet(tmp_path):
    return FleetManager(tmp_path / "fleet")


def install_fakes(fleet: FleetManager, journal: list, **kw) -> dict:
    fakes = {}
    for name in fleet.services():
        opts = kw.get(name, {})
        fakes[name] = FakeHandle(name, fleet.root / name, journal, **opts)
        fleet._handles[name] = fakes[name]
    return fakes


def stop_order(journal: list) -> list[str]:
    return [name for op, name, _ in journal if op == "shutdown"]


def check_ascending(services: list[dict], order: list[str]) -> None:
    """Contract checker: raise on any order violating ascending priority."""
    prio = {s["name"]: s["priority"] for s in services}
    expected = sorted(prio, key=lambda n: (prio[n], n))
    if order != expected:
        raise AssertionError({
            "type": "order-violation", "wrong_order": order,
            "reason": "descending order violates ascending-priority "
                      "shutdown (polarity check)"})


# -- contract fixtures: ordered-shutdown / inverted-order-is-violation ------

FIXTURE_SERVICES = [{"name": "db", "priority": 10},
                    {"name": "web", "priority": 0}]


def test_fixture_ordered_shutdown(fleet):
    for s in FIXTURE_SERVICES:
        write_service(fleet.root, s["name"], priority=s["priority"])
    journal: list = []
    install_fakes(fleet, journal)
    result = fleet.shutdown()
    assert stop_order(journal) == ["web", "db"]
    assert result["order"] == ["web", "db"]
    assert result["stopped"] == ["web", "db"]
    check_ascending(FIXTURE_SERVICES, stop_order(journal))


def test_fixture_inverted_order_is_violation():
    with pytest.raises(AssertionError) as ei:
        check_ascending(FIXTURE_SERVICES, ["db", "web"])
    err = ei.value.args[0]
    assert err["type"] == "order-violation"
    assert err["wrong_order"] == ["db", "web"]
    assert "polarity" in err["reason"]


# -- ordering -----------------------------------------------------------------

def test_mixed_priorities_ascending_then_name(fleet):
    for name, prio in [("zeta", 0), ("alpha", 5), ("mid", 5), ("base", 100),
                       ("beta", 0), ("neg", -3)]:
        write_service(fleet.root, name, priority=prio)
    journal: list = []
    install_fakes(fleet, journal)
    fleet.shutdown()
    assert stop_order(journal) == ["neg", "beta", "zeta", "alpha", "mid", "base"]


def test_polarity_zero_first_highest_last(fleet):
    for name, prio in [("a", 7), ("b", 0), ("c", 3)]:
        write_service(fleet.root, name, priority=prio)
    journal: list = []
    install_fakes(fleet, journal)
    fleet.shutdown()
    order = stop_order(journal)
    assert order[0] == "b"
    assert order[-1] == "a"


def test_group_never_affects_order(fleet):
    # Groups chosen so that sorting by group would give the opposite order.
    write_service(fleet.root, "web", priority=0, group="zzz-frontend")
    write_service(fleet.root, "api", priority=1, group="mmm")
    write_service(fleet.root, "db", priority=2, group="aaa-storage")
    journal: list = []
    install_fakes(fleet, journal)
    fleet.shutdown()
    assert stop_order(journal) == ["web", "api", "db"]


def test_group_label_does_not_break_name_ties(fleet):
    write_service(fleet.root, "b", priority=0, group="a")
    write_service(fleet.root, "a", priority=0, group="b")
    journal: list = []
    install_fakes(fleet, journal)
    fleet.shutdown()
    assert stop_order(journal) == ["a", "b"]


def test_missing_or_invalid_priority_reads_as_zero(fleet):
    write_service(fleet.root, "corrupt", meta_raw="{not json")
    write_service(fleet.root, "strprio", meta_raw=json.dumps({"priority": "9"}))
    write_service(fleet.root, "boolprio", meta_raw=json.dumps({"priority": True}))
    write_service(fleet.root, "high", priority=1)
    write_service(fleet.root, "neg", priority=-1)
    journal: list = []
    install_fakes(fleet, journal)
    fleet.shutdown()
    assert stop_order(journal) == ["neg", "boolprio", "corrupt", "strprio", "high"]


def claim_owner(run_dir: Path, pid: int = ME, jiffies=MY_JIFFIES) -> None:
    lockfile._write_atomic(str(run_dir / "owner.lock"),
                           {"pid": pid, "start_jiffies": jiffies,
                            "token": lockfile.new_token()})


def test_owned_hold_services_stop_last(fleet):
    sup = write_service(fleet.root, "sup", priority=5)
    w0 = write_service(fleet.root, "worker", priority=0, respawn="hold")
    w9 = write_service(fleet.root, "aworker", priority=9, respawn="hold")
    write_service(fleet.root, "db", priority=10)
    for d in (w0, w9):
        claim_owner(d)
    claim_owner(sup)  # an auto service with an owner lock is not moved
    journal: list = []
    install_fakes(fleet, journal)
    result = fleet.shutdown()
    # Non-owned first (ascending), then owned hold services (ascending).
    assert stop_order(journal) == ["sup", "db", "worker", "aworker"]
    assert result["order"] == ["sup", "db", "worker", "aworker"]


def test_hold_without_live_owner_is_not_moved(fleet):
    stale = write_service(fleet.root, "stale", priority=0, respawn="hold")
    claim_owner(stale, pid=DEAD_PID, jiffies=12345)
    write_service(fleet.root, "unowned", priority=1, respawn="hold")
    write_service(fleet.root, "corruptlock", priority=2, respawn="hold")
    (fleet.root / "corruptlock" / "owner.lock").write_text("{garbage")
    write_service(fleet.root, "db", priority=3)
    journal: list = []
    install_fakes(fleet, journal)
    fleet.shutdown()
    assert stop_order(journal) == ["stale", "unowned", "corruptlock", "db"]


# -- shutdown behavior --------------------------------------------------------

def test_shutdown_skips_dead_bootstraps(fleet):
    write_service(fleet.root, "up", priority=0)
    write_service(fleet.root, "down", priority=1)
    journal: list = []
    install_fakes(fleet, journal, down={"alive": False})
    result = fleet.shutdown()
    assert result == {"order": ["up", "down"], "stopped": ["up"],
                      "skipped": ["down"]}
    assert stop_order(journal) == ["up"]


def test_shutdown_timeout_passed_to_each_service(fleet):
    write_service(fleet.root, "a", priority=0)
    write_service(fleet.root, "b", priority=1)
    journal: list = []
    install_fakes(fleet, journal)
    fleet.shutdown(timeout=2.5)
    assert [t for _, _, t in journal] == [2.5, 2.5]


def test_shutdown_continues_past_failure_then_raises(fleet):
    write_service(fleet.root, "a", priority=0)
    write_service(fleet.root, "b", priority=1)
    write_service(fleet.root, "c", priority=2)
    journal: list = []
    fakes = install_fakes(fleet, journal, b={"fail": True})
    with pytest.raises(BootstrapError, match="'b'"):
        fleet.shutdown(timeout=1.0)
    assert stop_order(journal) == ["a", "b", "c"]
    assert not fakes["a"].alive and not fakes["c"].alive


def test_shutdown_empty_fleet(fleet):
    assert fleet.shutdown() == {"order": [], "stopped": [], "skipped": []}


def test_stop_all_stops_every_live_service_and_continues_on_failure(fleet):
    write_service(fleet.root, "a", priority=9)
    write_service(fleet.root, "b", priority=0)
    write_service(fleet.root, "c", priority=0)
    journal: list = []
    fakes = install_fakes(fleet, journal, b={"fail": True},
                          c={"alive": False})
    with pytest.raises(BootstrapError, match="'b'"):
        fleet.stop_all(timeout=3.0)
    assert sorted(stop_order(journal)) == ["a", "b"]
    assert all(t == 3.0 for _, _, t in journal)
    assert not fakes["a"].alive


def test_stop_default_uses_shutdown_keep_bootstrap_uses_stop(fleet):
    write_service(fleet.root, "svc")
    journal: list = []
    install_fakes(fleet, journal)
    fleet.stop("svc", keep_bootstrap=True, timeout=4.0)
    assert journal == [("stop", "svc", 4.0)]
    fleet.stop("svc", timeout=4.0)
    assert journal[-1] == ("shutdown", "svc", 4.0)


def test_stop_keep_bootstrap_on_already_stopped_is_noop(fleet):
    write_service(fleet.root, "svc", status="stopped")
    journal: list = []
    install_fakes(fleet, journal)
    fleet.stop("svc", keep_bootstrap=True)
    assert journal == []


def test_stop_unknown_service_raises_keyerror(fleet):
    with pytest.raises(KeyError):
        fleet.stop("ghost")


def test_restart_dead_bootstrap_without_meta_raises(fleet):
    d = write_service(fleet.root, "svc", status="stopped")
    (d / "meta.json").unlink()
    journal: list = []
    install_fakes(fleet, journal, svc={"alive": False})
    with pytest.raises(BootstrapError, match="svc"):
        fleet.restart("svc", timeout=1.0)
    assert journal == []


# -- docstrings / MCP tool descriptions --------------------------------------

def test_docstrings_state_ordered_vs_emergency():
    sd = inspect.getdoc(FleetManager.shutdown)
    ad = inspect.getdoc(FleetManager.stop_all)
    assert "ORDERED" in sd and "stop_all()" in sd and "emergency" in sd.lower()
    assert "EMERGENCY" in ad and "shutdown()" in ad and "ordered" in ad.lower()
    tools = {t["name"]: t for t in generate_tools(FleetManager)}
    # The MCP description is the docstring's first paragraph: the
    # distinction must be there, not only deeper in the docstring.
    assert "ORDERED" in tools["shutdown"]["description"]
    assert "EMERGENCY" in tools["stop_all"]["description"]
    assert "no particular order" in tools["stop_all"]["description"]


# -- contract fixtures: shutdown-tool-default / missing-annotation-rejected ---

def test_fixture_shutdown_tool_default():
    tools = {t["name"]: t for t in generate_tools(FleetManager)}
    schema = tools["shutdown"]["inputSchema"]
    assert schema["type"] == "object"
    assert set(schema["properties"]) == {"timeout"}
    assert schema["properties"]["timeout"]["type"] == "number"
    assert "required" not in schema
    # The default is introspectable; emitting it into the schema is the
    # schema generator's job (svc.herd.method-schemas, F8). When emitted
    # it must be 15.0.
    param = inspect.signature(FleetManager.shutdown).parameters["timeout"]
    assert param.default == 15.0
    if "default" in schema["properties"]["timeout"]:
        assert schema["properties"]["timeout"]["default"] == 15.0


def test_fixture_missing_annotation_rejected():
    hints = typing.get_type_hints(FleetManager.shutdown)
    assert hints["timeout"] is float
    assert hints["return"] is dict

    def shutdown(timeout=15.0):  # the rejected, un-annotated shape
        return {}

    untyped = tool_from_callable("shutdown", shutdown)
    assert "type" not in untyped["inputSchema"]["properties"]["timeout"]


def test_health_all_tool_has_no_params():
    tools = {t["name"]: t for t in generate_tools(FleetManager)}
    assert tools["health_all"]["inputSchema"]["properties"] == {}
    assert tools["health_all"]["description"]
    for private in ("_shutdown_order", "_shutdown_key", "_owned_hold",
                    "_live_handle", "_resurrect"):
        assert private not in tools


def test_stop_tool_exposes_keep_bootstrap():
    tools = {t["name"]: t for t in generate_tools(FleetManager)}
    props = tools["stop"]["inputSchema"]["properties"]
    assert props["keep_bootstrap"]["type"] == "boolean"
    assert props["timeout"]["type"] == "number"
    assert tools["stop"]["inputSchema"]["required"] == ["name"]


# -- health_all -----------------------------------------------------------------

def test_health_all_reflects_each_file(fleet):
    write_service(fleet.root, "ok", health=hj("healthy", 0, 4))
    write_service(fleet.root, "bad", health=hj("unhealthy", 3, 2))
    write_service(fleet.root, "loop", health=hj("degraded", 5, 7))
    out = fleet.health_all()
    assert out == {"bad": hj("unhealthy", 3, 2), "loop": hj("degraded", 5, 7),
                   "ok": hj("healthy", 0, 4)}


def test_health_all_polarity_not_inverted(fleet):
    write_service(fleet.root, "up", health=hj("healthy"))
    write_service(fleet.root, "down", health=hj("unhealthy"))
    out = fleet.health_all()
    assert out["up"]["status"] == "healthy"
    assert out["down"]["status"] == "unhealthy"


def test_health_all_unwatched_is_none_not_healthy(fleet):
    write_service(fleet.root, "watched", health=hj("healthy"))
    write_service(fleet.root, "unwatched")
    out = fleet.health_all()
    assert set(out) == {"watched", "unwatched"}
    assert out["unwatched"] is None


def test_health_all_corrupt_or_invalid_reads_as_none(fleet, caplog):
    write_service(fleet.root, "garbage", health="{nope")
    write_service(fleet.root, "array", health="[1, 2]")
    write_service(fleet.root, "badstatus", health=hj("ok"))
    write_service(fleet.root, "fine", health=hj("healthy"))
    write_service(fleet.root, "badmeta", meta_raw="{{{",
                  health=hj("unhealthy"))
    out = fleet.health_all()
    assert out["garbage"] is None
    assert out["array"] is None
    assert out["badstatus"] is None
    assert out["fine"]["status"] == "healthy"
    assert out["badmeta"]["status"] == "unhealthy"
    assert any("treating as absent" in r.getMessage() for r in caplog.records)


def test_health_all_missing_root_is_empty(tmp_path):
    root = tmp_path / "fleet"
    fleet = FleetManager(root)
    root.rmdir()
    assert fleet.health_all() == {}


def test_health_all_discovers_services_from_run_dirs(fleet):
    write_service(fleet.root, "svc", health=hj("healthy"))
    other = FleetManager(fleet.root)
    assert other.health_all() == {"svc": hj("healthy")}
