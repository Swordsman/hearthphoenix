"""Tests for the shared procid-stamped lock helper."""

from __future__ import annotations

import json
import os

import pytest

from hearthphoenix import lockfile
from hearthphoenix.lockfile import claim, current_procid, new_token, read_lock, release


def _dead_procid() -> tuple[int, int]:
    # Our own pid with a start time that cannot match: provably not alive as
    # that identity (simulates PID reuse / dead owner).
    pid, start = current_procid()
    return (pid, (start or 0) + 12345)


def _write(path, pid, start, token):
    path.write_text(json.dumps({"pid": pid, "start_jiffies": start, "token": token}))


def test_claim_on_empty(tmp_path):
    p = tmp_path / "owner.lock"
    tok = new_token()
    assert claim(p, current_procid(), tok) is True
    rec = read_lock(p)
    pid, start = current_procid()
    assert rec == {"pid": pid, "start_jiffies": start, "token": tok}


def test_claim_over_stale_succeeds(tmp_path):
    p = tmp_path / "watch.lock"
    pid, start = _dead_procid()
    _write(p, pid, start, "oldtoken")
    tok = new_token()
    assert claim(p, current_procid(), tok) is True
    assert read_lock(p)["token"] == tok


def test_fixture_stale_watch_lock_reclaimed(tmp_path):
    # pid 900 start 40: owner_alive false (start time can't be 40 for any live pid 900
    # unless by coincidence; verify the precondition rather than assume it).
    p = tmp_path / "watch.lock"
    _write(p, 900, 40, "loop-a")
    if lockfile.proc_start_jiffies(900) == 40:
        pytest.skip("pid 900 coincidentally alive with start 40")
    assert claim(p, current_procid(), new_token()) is True


def test_fixture_second_watcher_refused(tmp_path, monkeypatch):
    p = tmp_path / "watch.lock"
    _write(p, 900, 40, "loop-a")
    monkeypatch.setattr(lockfile, "same_process", lambda pid, start: (pid, start) == (900, 40))
    assert claim(p, current_procid(), new_token()) is False
    assert read_lock(p)["token"] == "loop-a"


def test_live_foreign_owner_refused_even_same_process(tmp_path):
    p = tmp_path / "owner.lock"
    me = current_procid()
    assert claim(p, me, "token-a") is True
    assert claim(p, me, "token-b") is False
    assert read_lock(p)["token"] == "token-a"


def test_reclaim_same_token_idempotent(tmp_path):
    p = tmp_path / "owner.lock"
    me = current_procid()
    assert claim(p, me, "tok") is True
    assert claim(p, me, "tok") is True
    assert read_lock(p)["token"] == "tok"


@pytest.mark.parametrize("content", [None, "", "{not json", "[]", '{"pid": "x"}'])
def test_corrupt_or_absent_is_claimable(tmp_path, content):
    p = tmp_path / "owner.lock"
    if content is not None:
        p.write_text(content)
    assert read_lock(p) is None
    assert claim(p, current_procid(), "t") is True


def test_lock_persists_across_simulated_crash_and_is_reclaimed(tmp_path):
    p = tmp_path / "owner.lock"
    crashed = _dead_procid()
    assert claim(p, crashed, "crashed-instance") is True  # owner claims ...
    # ... then "crashes": no release is called; the file must persist.
    assert p.exists() and read_lock(p)["token"] == "crashed-instance"
    assert claim(p, current_procid(), "successor") is True
    assert read_lock(p)["token"] == "successor"


def test_atomic_write_leaves_no_temp_files(tmp_path):
    p = tmp_path / "owner.lock"
    claim(p, current_procid(), "t")
    assert sorted(os.listdir(tmp_path)) == ["owner.lock"]


def test_release_best_effort(tmp_path):
    p = tmp_path / "owner.lock"
    claim(p, current_procid(), "mine")
    release(p, "other")  # wrong token: kept
    assert p.exists()
    release(p, "mine")
    assert not p.exists()
    release(p, "mine")  # absent: no raise
    release(tmp_path / "nodir" / "x.lock", "mine")  # no raise


def test_release_at_exit_registers_and_does_not_raise(tmp_path, monkeypatch):
    registered = []
    monkeypatch.setattr(lockfile.atexit, "register", lambda f, *a: registered.append((f, a)))
    p = tmp_path / "owner.lock"
    claim(p, current_procid(), "mine")
    lockfile.release_at_exit(p, "mine")
    (f, args), = registered
    os.chmod(tmp_path, 0o500)
    try:
        f(*args)  # unlink fails (read-only dir) -> must not raise
    finally:
        os.chmod(tmp_path, 0o700)
    f(*args)
    assert not p.exists()


def test_invalid_arguments(tmp_path):
    with pytest.raises(ValueError):
        claim(tmp_path / "l", current_procid(), "")
    with pytest.raises(ValueError):
        claim(tmp_path / "l", (0, 1), "t")
