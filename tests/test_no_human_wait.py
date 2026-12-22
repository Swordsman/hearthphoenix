"""No runtime step waits on a human (spec 5.2.17 principles; X.defaults.sweep added scope).

1. Supervisor.update() rollback-failed: the recovery ladder takes over.
2. DaemonWrapper: the terminal ``unrecoverable`` state is replaced by the
   recovery engine (escalate, quarantine with reprobe, re-arm on change).
3. McpWorkerServer.handle: a JSON line that is not an object gets -32600 and
   the serve loop keeps going (``hearthphoenix mcp MODULE:CLASS`` servers).
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock

from hearthphoenix.health import HealthResult, HealthStatus
from hearthphoenix.mcp_server import McpWorkerServer
from hearthphoenix.snapshot import SnapshotManager
from hearthphoenix.supervisor import Supervisor
from hearthphoenix.wrappers import DaemonWrapper
from tests.test_daemon_wrapper import PipeLikeBackend
from tests.test_supervisor_ops import FakeLifecycle, FakeTransport

REPO = Path(__file__).resolve().parents[1]


def wait_for(pred, timeout: float = 8.0, step: float = 0.02) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(step)
    return bool(pred())


# -- 1. Supervisor rollback-failed hands over to the ladder -------------------


def _supervisor(tmp_path, healthy, worker_cmd=("fake",)):
    ref: list = []
    worker = tmp_path / "worker.py"
    worker.write_text("x = 1\n")
    lc = FakeLifecycle(ref, healthy)
    sup = Supervisor(FakeTransport(ref), SnapshotManager(tmp_path / "snaps"), lc,
                     worker_cmd=list(worker_cmd), worker_path=worker,
                     cooldown_seconds=0.0, recovery={"stable_after": 3600.0})
    ref.append(sup)
    return sup, lc


def _src(tmp_path):
    p = tmp_path / "v2.py"
    p.write_text("x = 2\n")
    return p


def _events(tmp_path) -> list[dict]:
    path = tmp_path / "snaps" / "events.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def test_rollback_failed_worker_brought_back_without_any_call(tmp_path):
    sup, lc = _supervisor(tmp_path, healthy=[False, False])
    calls = {"n": 0}

    def hook():  # spawn calls: start, new version, rollback, cold restart (fails)
        calls["n"] += 1
        if calls["n"] == 4:
            raise OSError("cold restart refused")
    lc.spawn_hook = hook
    sup.start()
    try:
        r = sup.update(_src(tmp_path))
        assert r["action"] == "rollback-failed" and r["state"] == "degraded"
        assert set(r) == {"success", "action", "state", "health"}
        # No further call: the monitor's ladder brings a worker back.
        assert wait_for(lambda: sup.state == "running" and sup._proc is not None
                        and sup._proc.poll() is None)
        assert len(lc.live()) == 1
        names = [e["event"] for e in _events(tmp_path)]
        assert "failure" in names
        assert any(e["event"] == "failure" and e["failure_class"] == "post_change"
                   for e in _events(tmp_path))
        assert "unrecoverable" not in json.dumps(sup.status())
    finally:
        sup.stop()
    assert lc.live() == []


def test_rollback_failed_without_command_quarantines_with_reprobe(tmp_path):
    sup, lc = _supervisor(tmp_path, healthy=[False, False])
    sup.start()
    try:
        sup.worker_cmd = []  # cold restart and every rung impossible
        r = sup.update(_src(tmp_path))
        assert r["action"] == "rollback-failed" and r["state"] == "degraded"
        assert wait_for(lambda: sup.state == "quarantined")
        rec = sup.status()["recovery"]
        assert rec["rung"] == "quarantine" and rec["quarantined_since"] is not None
        assert "quarantine" in [e["event"] for e in _events(tmp_path)]
        assert lc.live() == []
        # The reprobe is scheduled: due once reprobe_interval has passed.
        assert sup._ladder.reprobe_due(rec["quarantined_since"]
                                       + sup._policy.reprobe_interval + 1)
    finally:
        sup.stop()


def test_stop_drops_a_queued_failure(tmp_path):
    sup, lc = _supervisor(tmp_path, healthy=[])
    sup.start()
    sup._queue_ladder_failure()
    sup.stop()
    assert sup._take_pending_failure() is None


# -- 2. DaemonWrapper uses the recovery engine --------------------------------


class Spawner:
    """Lifecycle stand-in: hands out scripted procs (dead with a code, or alive)."""

    def __init__(self, script):
        self.script = list(script)
        self.procs = []
        self.killed = []

    def spawn(self, cmd, config):
        code = self.script.pop(0) if self.script else None
        proc = MagicMock()
        proc.poll.return_value = code
        proc.returncode = code
        proc.pid = 5000 + len(self.procs)
        self.procs.append(proc)
        return proc

    def kill(self, proc, graceful_timeout=5.0):
        self.killed.append(proc)
        proc.poll.return_value = -15
        proc.returncode = -15


def _wrapper(lc, **recovery):
    cfg = {"restart_tries": 1, "reprobe_interval": 0.3, "stable_after": 0.3}
    cfg.update(recovery)
    return DaemonWrapper(daemon_cmd=["d"], backend=PipeLikeBackend(), frontends=[],
                         lifecycle=lc, health_interval=0.02, cooldown_seconds=0.0,
                         recovery=cfg,
                         health_check=lambda: HealthResult(status=HealthStatus.HEALTHY,
                                                           message="ok"))


def test_wrapper_quarantines_then_reprobe_recovers(tmp_path):
    # start dies, restart dies -> quarantine; reprobe trial lives -> running.
    lc = Spawner([1, 1, None])
    w = _wrapper(lc)
    seen = set()
    w.start()
    try:
        assert wait_for(lambda: seen.add(w.state) or w.state == "quarantined")
        assert wait_for(lambda: seen.add(w.state) or (w.state == "running" and len(lc.procs) == 3))
        assert w.status()["recovery"]["engaged"] is False  # stable trial reset the ladder
        assert "unrecoverable" not in seen
    finally:
        w.stop()


def test_wrapper_not_found_quarantines_and_keeps_reprobing(tmp_path):
    lc = Spawner([127, 127, 127, 127])
    w = _wrapper(lc, restart_tries=5)
    w.start()
    try:
        assert wait_for(lambda: w.state == "quarantined")
        # exit 127 skips the restarts (rollback-class failure, no rollback here)
        assert w.status()["restart_count"] == 0
        assert w.status()["recovery"]["failure_class"] == "not_found"
        # Reprobe trials keep coming without any call; each one fails back.
        assert wait_for(lambda: len(lc.procs) >= 3, timeout=5)
        assert w.state == "quarantined"
    finally:
        w.stop()


def test_wrapper_start_after_stop_rearms(tmp_path):
    lc = Spawner([1, 1])
    w = _wrapper(lc, reprobe_interval=3600.0)
    w.start()
    try:
        assert wait_for(lambda: w.state == "quarantined")
    finally:
        w.stop()
    assert w.status()["recovery"]["engaged"] is True
    w.start()  # a deliberate change re-arms the ladder
    try:
        assert w.state == "running"
        assert w.status()["recovery"]["engaged"] is False
        assert w.status()["recovery"]["rung"] == "restart"
    finally:
        w.stop()


# -- 3. MCP non-object request lines ------------------------------------------


class Echo:
    def echo(self, text: str) -> str:
        """Return *text*."""
        return text


def test_handle_non_object_returns_invalid_request():
    server = McpWorkerServer(Echo())
    for bad in ([1], 5, "text", None, True):
        reply = server.handle(bad)
        assert reply["error"]["code"] == -32600 and reply["id"] is None


def test_serve_keeps_going_after_non_object_lines():
    server = McpWorkerServer(Echo())
    out = io.StringIO()
    server.serve(io.StringIO('[1]\n5\n"x"\n{"jsonrpc":"2.0","id":1,"method":"ping"}\n'), out)
    replies = [json.loads(line) for line in out.getvalue().splitlines()]
    assert [r.get("error", {}).get("code") for r in replies[:3]] == [-32600] * 3
    assert replies[3] == {"jsonrpc": "2.0", "id": 1, "result": {}}


def test_herd_server_has_no_handle_override():
    from hearthphoenix.herd import HerdServer
    assert "handle" not in HerdServer.__dict__


def test_cli_mcp_module_class_server_survives_non_objects(tmp_path):
    """``hearthphoenix mcp MODULE:CLASS``: non-object lines get -32600, then
    a real tool call still works."""
    (tmp_path / "echo_worker.py").write_text(
        "class Echo:\n"
        "    def echo(self, text: str) -> str:\n"
        "        '''Return text.'''\n"
        "        return text\n")
    lines = ['[1]', '5', '"text"',
             json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                         "params": {"name": "echo", "arguments": {"text": "hi"}}})]
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(tmp_path), str(REPO)]))
    res = subprocess.run([sys.executable, "-m", "hearthphoenix", "mcp", "echo_worker:Echo"],
                         input="\n".join(lines) + "\n", capture_output=True, text=True,
                         env=env, timeout=60)
    assert res.returncode == 0, res.stderr
    replies = [json.loads(line) for line in res.stdout.splitlines()]
    assert [r["error"]["code"] for r in replies[:3]] == [-32600] * 3
    assert replies[3]["id"] == 1
    assert replies[3]["result"]["content"][0]["text"] == "hi"
