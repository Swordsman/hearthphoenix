"""Every reaped pid, the daemon's included, lands in ``reaped`` exactly once."""

from __future__ import annotations

import json

from hearthphoenix import bootstrap as bs
from hearthphoenix.bootstrap import REAPED_CAP, Bootstrap


class FakeBootstrap(Bootstrap):
    next_pid = 7300

    def _fork_exec(self, argv):
        FakeBootstrap.next_pid += 1
        return FakeBootstrap.next_pid


def make(tmp_path, **kw):
    kw.setdefault("launch_env", {"A": "1"})
    return FakeBootstrap(["daemon"], tmp_path / "fifo",
                         tmp_path / "state.json", graceful_timeout=0.05, **kw)


def fake_os(monkeypatch, exited):
    """waitpid returns each pid in *exited* once; the group is always gone."""
    queue = list(exited)

    def waitpid(pid, flags):
        return (queue.pop(0), 0) if queue else (0, 0)
    monkeypatch.setattr(bs.os, "waitpid", waitpid)
    monkeypatch.setattr(bs.os, "killpg", lambda *a: None)
    monkeypatch.setattr(Bootstrap, "_group_alive", lambda self, pg: False)
    return queue


def reaped(tmp_path):
    return json.loads((tmp_path / "state.json").read_text())["reaped"]


def test_commanded_cycle_records_daemon_once(tmp_path, monkeypatch):
    b = make(tmp_path)
    b._spawn_daemon()
    old = b.daemon_pid
    q = fake_os(monkeypatch, [old])
    b._kill_daemon()
    b._reap_nohang()
    b._spawn_daemon()
    assert not q
    assert b.reaped.count(old) == 1 and reaped(tmp_path).count(old) == 1
    assert b.last_exit["generation"] == 1


def test_stop_records_daemon_once(tmp_path, monkeypatch):
    b = make(tmp_path)
    b._spawn_daemon()
    old = b.daemon_pid
    fake_os(monkeypatch, [old])
    b._stopping = True
    b._kill_daemon()
    b.status = "stopped"
    b._write_state()
    assert reaped(tmp_path).count(old) == 1
    assert b.last_exit is not None


def test_unrequested_death_records_daemon_once(tmp_path, monkeypatch):
    b = make(tmp_path)
    b._spawn_daemon()
    old = b.daemon_pid
    fake_os(monkeypatch, [old, 99])
    b._reap()
    assert reaped(tmp_path).count(old) == 1
    assert reaped(tmp_path).count(99) == 1
    assert b.status == "backoff" and b.last_exit is not None


def test_cap(tmp_path, monkeypatch):
    b = make(tmp_path)
    fake_os(monkeypatch, list(range(1000, 1000 + REAPED_CAP + 25)))
    b._reap_nohang()
    assert len(b.reaped) == REAPED_CAP
    assert b.reaped[-1] == 1000 + REAPED_CAP + 24
    assert b.reaped[0] == 1025
