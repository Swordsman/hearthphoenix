"""Unit tests for the bootstrap state layer (spec 5.2.1 F0 schema)."""

from __future__ import annotations

import json
import logging
import os
import signal

import pytest

from hearthphoenix import bootstrap as bs
from hearthphoenix.bootstrap import (REAPED_CAP, Bootstrap, env_hash,
                                     prior_generation, read_state)

F0_KEYS = {"bootstrap_pid", "status", "daemon", "generation", "respawn",
           "restarts", "argv", "config_hash", "reaped", "last_exit",
           "held_exit", "respawn_at", "launch_env_hash"}


class FakeBootstrap(Bootstrap):
    """Bootstrap whose fork/exec is faked so no process is started."""

    next_pid = 4210

    def _fork_exec(self, argv):  # noqa: D401
        FakeBootstrap.next_pid += 1
        return FakeBootstrap.next_pid


def make(tmp_path, **kw):
    kw.setdefault("launch_env", {"B": "2", "A": "1"})
    return FakeBootstrap(["daemon", "--x"], tmp_path / "fifo",
                         tmp_path / "state.json", **kw)


def load(tmp_path):
    return json.loads((tmp_path / "state.json").read_text())


def test_schema_exact_and_round_trip(tmp_path):
    b = make(tmp_path, config_hash="cfg1")
    b._spawn_daemon()
    b._write_state()
    st = load(tmp_path)
    assert set(st) == F0_KEYS
    for gone in ("daemon_pid", "daemon_start", "spawned", "stopping"):
        assert gone not in st
    assert st["status"] == "running"
    assert set(st["daemon"]) == {"pid", "pgid", "start_jiffies", "generation"}
    assert st["daemon"]["generation"] == st["generation"] == 1
    assert st["argv"] == ["daemon", "--x"]
    assert st["config_hash"] == "cfg1"
    assert st["respawn"] == "auto"
    assert st["held_exit"] is None and st["last_exit"] is None
    assert st["respawn_at"] is None
    assert st == read_state(tmp_path / "state.json") == b.state_dict() | {
        "bootstrap_pid": st["bootstrap_pid"]}


def test_before_first_spawn(tmp_path):
    st = make(tmp_path).state_dict()
    assert st["daemon"] is None and st["generation"] == 0
    assert st["restarts"] == 0


def test_atomic_write_uses_same_dir_rename(tmp_path, monkeypatch):
    b = make(tmp_path)
    b._spawn_daemon()
    calls = []
    real = os.rename
    monkeypatch.setattr(bs.os, "rename",
                        lambda a, c: (calls.append((a, c)), real(a, c)))
    b._write_state()
    assert len(calls) == 1
    src, dst = map(str, calls[0])
    assert os.path.dirname(src) == os.path.dirname(dst) == str(tmp_path)
    assert dst == str(tmp_path / "state.json")
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


def test_failed_write_keeps_old_file(tmp_path, monkeypatch):
    b = make(tmp_path)
    b._spawn_daemon()
    b._write_state()
    before = (tmp_path / "state.json").read_text()
    b.generation += 1  # in-memory change not yet persisted

    def boom(a, c):
        raise OSError("disk gone")
    monkeypatch.setattr(bs.os, "rename", boom)
    with pytest.raises(OSError):
        b._write_state()
    assert (tmp_path / "state.json").read_text() == before
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


def test_generation_continues_across_bootstrap_restart(tmp_path):
    b1 = make(tmp_path)
    for _ in range(3):
        b1._spawn_daemon()
    b1._write_state()
    assert load(tmp_path)["generation"] == 3
    b2 = make(tmp_path)  # simulated bootstrap resurrection
    assert b2.generation == 3
    b2._spawn_daemon()
    b2._write_state()
    st = load(tmp_path)
    assert st["generation"] == st["daemon"]["generation"] == 4
    assert st["restarts"] == 3


def test_generation_never_goes_backward(tmp_path):
    seen = []
    for _ in range(4):
        b = make(tmp_path)
        b._spawn_daemon()
        b._write_state()
        seen.append(load(tmp_path)["generation"])
    assert seen == [1, 2, 3, 4]
    assert prior_generation({"generation": 2, "daemon": {"generation": 5}}) == 5
    assert prior_generation(None) == 0


def test_corrupt_prior_state_starts_fresh_without_crash(tmp_path, caplog):
    (tmp_path / "state.json").write_text("{not json")
    with caplog.at_level(logging.WARNING):
        b = make(tmp_path)
    assert b.generation == 0
    assert any("state" in r.message for r in caplog.records)


def test_restarts_is_generation_minus_one(tmp_path):
    b = make(tmp_path)
    for n in range(1, 6):
        b._spawn_daemon()
        st = b.state_dict()
        assert st["generation"] == n
        assert st["restarts"] == n - 1


def test_reaped_capped_at_100(tmp_path):
    b = make(tmp_path)
    for pid in range(1, 251):
        b._add_reaped(pid)
    b._write_state()
    st = load(tmp_path)
    assert len(st["reaped"]) == REAPED_CAP == 100
    assert st["reaped"] == list(range(151, 251))


def test_held_exit_iff_held_dead(tmp_path):
    b = make(tmp_path, respawn="hold")
    b._spawn_daemon()
    b._record_exit(signal.SIGKILL)  # raw wait status for SIGKILL
    for status in ("running", "stopped", "backoff"):
        b.status = status
        assert b.state_dict()["held_exit"] is None
    b.status = "held-dead"
    st = b.state_dict()
    assert st["held_exit"] == st["last_exit"]
    assert st["held_exit"]["signal"] == signal.SIGKILL
    assert st["held_exit"]["code"] is None
    assert st["held_exit"]["generation"] == 1
    assert set(st["held_exit"]) == {"code", "signal", "at", "generation",
                                    "cause"}


def test_respawn_at_only_in_backoff(tmp_path):
    b = make(tmp_path)
    b.respawn_at = 123.0
    b.status = "running"
    assert b.state_dict()["respawn_at"] is None
    b.status = "backoff"
    assert b.state_dict()["respawn_at"] == 123.0


def test_launch_env_hash_recorded(tmp_path):
    b = make(tmp_path)
    b._write_state()
    st = load(tmp_path)
    assert st["launch_env_hash"] == env_hash({"A": "1", "B": "2"})
    assert len(st["launch_env_hash"]) == 64
    assert env_hash({"A": "1"}) != env_hash({"A": "2"})


def test_invalid_respawn_and_status(tmp_path, caplog):
    # spec 5.2.18 (F17): a bad respawn mode warns and uses auto.
    with caplog.at_level(logging.WARNING, logger="hearthphoenix.bootstrap"):
        assert make(tmp_path, respawn="bogus").respawn == "auto"
    assert any("bogus" in r.getMessage() for r in caplog.records)
    b = make(tmp_path)
    b.status = "weird"
    with pytest.raises(ValueError, match="weird"):
        b.state_dict()


@pytest.mark.parametrize("content", [None, "", "[1,2]", "{bad"])
def test_read_state_absent_or_corrupt(tmp_path, caplog, content):
    path = tmp_path / "state.json"
    if content is not None:
        path.write_text(content)
    with caplog.at_level(logging.WARNING):
        assert read_state(path) is None
    assert caplog.records


def test_fixture_live_daemon_state_shape():
    st = {"status": "running", "daemon": {"pid": 4210, "pgid": 4210,
          "start_jiffies": 88213, "generation": 3}, "respawn": "hold",
          "held_exit": None}
    assert prior_generation(st) == 3
    assert st["held_exit"] is None


def test_fixture_health_reads_respawn_and_generation():
    st = {"status": "running", "respawn": "auto", "daemon": {"generation": 4}}
    assert (st["respawn"], prior_generation(st)) == ("auto", 4)
