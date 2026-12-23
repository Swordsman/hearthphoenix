"""Owner lock (single-policy-authority) tests (spec 5.2.14, F13)."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from hearthphoenix import lockfile
from hearthphoenix.bootstrap_handle import BootstrapError
from hearthphoenix.bootstrap_lifecycle import OWNER_LOCK_NAME, OwnerLock


def _write(run_dir, pid, start, token):
    (run_dir / OWNER_LOCK_NAME).write_text(
        json.dumps({"pid": pid, "start_jiffies": start, "token": token}))


def _dead_procid():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid, 12345


def test_claim_on_empty(tmp_path):
    lock = OwnerLock()
    lock.claim_owner(tmp_path)
    rec = json.loads((tmp_path / OWNER_LOCK_NAME).read_text())
    assert set(rec) == {"pid", "start_jiffies", "token"}
    assert (rec["pid"], rec["start_jiffies"]) == lockfile.current_procid()
    assert rec["token"] == lock.token and len(lock.token) == 32
    int(lock.token, 16)


def test_claim_over_stale(tmp_path):
    pid, start = _dead_procid()
    _write(tmp_path, pid, start, "aa")
    lock = OwnerLock()
    lock.claim_owner(tmp_path)
    assert json.loads((tmp_path / OWNER_LOCK_NAME).read_text())["token"] == lock.token


def test_reclaim_same_token(tmp_path):
    lock = OwnerLock()
    lock.token = "aa"
    pid, start = lockfile.current_procid()
    _write(tmp_path, pid, start, "aa")
    lock.claim_owner(tmp_path)  # claimed: no raise


def test_live_other_token_refused(tmp_path):
    pid, start = lockfile.current_procid()
    _write(tmp_path, pid, start, "aa")
    lock = OwnerLock()
    lock.token = "bb"
    with pytest.raises(BootstrapError):
        lock.claim_owner(tmp_path)
    assert json.loads((tmp_path / OWNER_LOCK_NAME).read_text())["token"] == "aa"


def test_second_instance_same_process_refused(tmp_path):
    a, b = OwnerLock(), OwnerLock()
    assert a.token != b.token
    a.claim_owner(tmp_path)
    with pytest.raises(BootstrapError):
        b.claim_owner(tmp_path)
    a.claim_owner(tmp_path)  # owner re-claims fine


def test_lock_survives_worker_termination(tmp_path):
    lock = OwnerLock()
    lock.claim_owner(tmp_path)
    worker = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        worker.terminate()
        worker.wait(5)
    finally:
        if worker.poll() is None:
            worker.kill()
            worker.wait()
    rec = json.loads((tmp_path / OWNER_LOCK_NAME).read_text())
    assert rec["token"] == lock.token
    with pytest.raises(BootstrapError):
        OwnerLock().claim_owner(tmp_path)


def test_release_owner_best_effort(tmp_path):
    lock = OwnerLock()
    lock.release_owner()  # nothing claimed: no-op
    lock.claim_owner(tmp_path)
    lock.release_owner()
    assert not (tmp_path / OWNER_LOCK_NAME).exists()
