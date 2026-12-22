"""Integration: launch mutex with real bootstraps (spec 5.7)."""

from __future__ import annotations

import json
import sys
import threading
import time

import pytest

from hearthphoenix.bootstrap_handle import BootstrapError
from hearthphoenix.fleet import FleetManager

pytestmark = pytest.mark.skipif(sys.platform != "linux",
                                reason="subreaper is Linux-only")

DAEMON = [sys.executable, "-c",
          "import os,time\nopen('out.txt','w').write(f\"{os.getcwd()} {os.environ.get('HP_D')}\")\n"
          "while True: time.sleep(0.1)\n"]


@pytest.fixture(autouse=True)
def _reap(reap_test_processes, tmp_path, monkeypatch):
    # Daemons launched without cwd inherit ours; keep their out.txt in tmp.
    monkeypatch.chdir(tmp_path)
    yield


def _cleanup(f):
    for name in f.services():
        try:
            f.stop(name, timeout=10)
        except (BootstrapError, KeyError):
            pass


def test_concurrent_duplicate_launches_one_wins(tmp_path):
    root = tmp_path / "fleet"
    results = []
    barrier = threading.Barrier(2)

    def go():
        f = FleetManager(root)
        barrier.wait()
        try:
            results.append(("ok", f.launch("svc", DAEMON, graceful_timeout=2)))
        except BootstrapError as e:
            results.append(("err", e))
    threads = [threading.Thread(target=go) for _ in range(2)]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        kinds = sorted(k for k, _ in results)
        assert kinds == ["err", "ok"]
    finally:
        for k, h in results:
            if k == "ok":
                h.wait_for_daemon(timeout=15)
                h.shutdown(timeout=10)


def test_env_cwd_reach_daemon_and_dead_reconcile(tmp_path):
    root = tmp_path / "fleet"
    work = tmp_path / "work"
    work.mkdir()
    f = FleetManager(root)
    try:
        h = f.launch("svc", DAEMON, graceful_timeout=2, env={"HP_D": "yes"},
                     cwd=work)
        h.wait_for_daemon(timeout=15)
        out = work / "out.txt"
        deadline = time.monotonic() + 15
        while not (out.exists() and out.read_text()) and time.monotonic() < deadline:
            time.sleep(0.05)
        with pytest.raises(BootstrapError, match="live bootstrap"):
            FleetManager(root).launch("svc", DAEMON)
        f.stop("svc", timeout=10)
        assert not h.bootstrap_alive()
        assert out.read_text() == f"{work} yes"
        # Dead bootstrap: a fresh manager reconciles and relaunches.
        g = FleetManager(root)
        h2 = g.launch("svc", DAEMON, graceful_timeout=2)
        h2.wait_for_daemon(timeout=15)
        meta = json.loads((root / "svc/meta.json").read_text())
        assert meta["env"] is None and meta["cwd"] is None
        g.stop("svc", timeout=10)
    finally:
        _cleanup(f)
