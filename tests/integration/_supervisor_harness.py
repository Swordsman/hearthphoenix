"""Shared bootstrap + Supervisor integration harness (death matrix, invariants).

``ServiceHarness`` runs one worker service under ``BootstrapLifecycle`` in a
run dir, either with an in-process ``Supervisor`` or with a Supervisor in a
child process (so "Supervisor dies" is a real SIGKILL of a real process).
Every pid/pgid it ever observes is recorded; :meth:`ServiceHarness.stop_all`
(called by the ``service`` fixture's finalizer, also on failure) shuts the
bootstrap down and SIGKILLs every recorded process group and process.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from hearthphoenix.bootstrap_handle import BootstrapError, BootstrapHandle
from hearthphoenix.bootstrap_lifecycle import BootstrapLifecycle
from hearthphoenix.health import HealthResult, HealthStatus
from hearthphoenix.procid import proc_start_jiffies, same_process
from hearthphoenix.snapshot import SnapshotManager
from hearthphoenix.supervisor import Supervisor
from hearthphoenix.transports.base import Transport

logger = logging.getLogger(__name__)

WORKER_CMD = [sys.executable, "-c", "import time; time.sleep(300)"]
CONFIG = {"HEARTH_PHOENIX_TRANSPORT": "http", "HP_DEATHMATRIX": "1"}
GRACEFUL = 2.0


class StubTransport(Transport):
    """Transport with a fixed config and no channel (Supervisor never reads it)."""

    def configure(self) -> dict[str, str]:
        return dict(CONFIG)

    def health_check(self, timeout: float) -> HealthResult:
        return HealthResult(status=HealthStatus.HEALTHY, message="stub")

    def is_connected(self) -> bool:
        return True


# Child-process Supervisor: prints one JSON line {"pid", "generation"} once
# its worker is bound, then idles until killed.
_SUP_SCRIPT = r"""
import json, sys, time
sys.path.insert(0, sys.argv[2])
from tests.integration._supervisor_harness import make_supervisor
sup = make_supervisor(sys.argv[1])
sup.start()
p = sup._proc
print(json.dumps({"pid": p.pid, "generation": p.pinned_generation}), flush=True)
while True:
    time.sleep(1)
"""


def make_supervisor(run_dir: Path | str) -> Supervisor:
    """A Supervisor over BootstrapLifecycle(run_dir) with no worker_path."""
    rd = Path(run_dir)
    return Supervisor(StubTransport(), SnapshotManager(rd.parent / (rd.name + "-snaps")),
                      BootstrapLifecycle(rd, graceful_timeout=GRACEFUL),
                      worker_cmd=list(WORKER_CMD))


def wait_for(pred, timeout: float = 15.0, what: str = "condition"):
    """Poll *pred* until truthy (returned) or raise AssertionError."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        v = pred()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


def group_members(pgid: int) -> list[int]:
    """Live (non-zombie) pids whose process group is *pgid*, from /proc."""
    out = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat") as fh:
                f = fh.read().rsplit(")", 1)[1].split()
        except OSError:
            continue
        if f[0] != "Z" and int(f[2]) == pgid:
            out.append(int(name))
    return out


def group_empty(pgid: int) -> bool:
    """True when no live process remains in process group *pgid* (zombies count as gone)."""
    return not group_members(pgid)


class ServiceHarness:
    """One service run dir plus the processes observed in it."""

    def __init__(self, base: Path) -> None:
        self.run_dir = Path(base) / "svc"
        self.supervisors: list[Supervisor] = []
        self.sup_procs: list[subprocess.Popen] = []
        self.pids: set[int] = set()
        self.pgids: set[int] = set()

    # -- observation ------------------------------------------------------

    def state(self) -> dict:
        """Current state.json (empty dict if absent/corrupt); records pids/pgids."""
        try:
            st = json.loads((self.run_dir / "state.json").read_text())
        except (OSError, ValueError):
            return {}
        bp = st.get("bootstrap_pid")
        if isinstance(bp, int):
            self.pids.add(bp)
            self.pgids.add(bp)  # launched with start_new_session
        d = st.get("daemon") or {}
        if isinstance(d.get("pid"), int):
            self.pids.add(d["pid"])
        if isinstance(d.get("pgid"), int):
            self.pgids.add(d["pgid"])
        return st

    def daemon(self) -> dict:
        """The live daemon record {pid,pgid,start_jiffies,generation} or {}."""
        st = self.state()
        d = st.get("daemon") or {}
        if st.get("status") == "running" and d.get("pid") and \
                same_process(d["pid"], d.get("start_jiffies")):
            return d
        return {}

    def bootstrap_pid(self) -> int | None:
        bp = self.state().get("bootstrap_pid")
        return bp if isinstance(bp, int) and same_process(bp, None) else None

    # -- supervisors --------------------------------------------------------

    def start_supervisor(self) -> Supervisor:
        """Start an in-process Supervisor over this run dir."""
        sup = make_supervisor(self.run_dir)
        self.supervisors.append(sup)
        sup.start()
        self.state()
        return sup

    def start_supervisor_process(self, timeout: float = 20.0) -> tuple[subprocess.Popen, dict]:
        """Start a Supervisor in a child process; return (popen, {pid, generation})."""
        repo = str(Path(__file__).resolve().parents[2])
        p = subprocess.Popen([sys.executable, "-c", _SUP_SCRIPT, str(self.run_dir), repo],
                             stdout=subprocess.PIPE, start_new_session=True, text=True)
        self.sup_procs.append(p)
        self.pids.add(p.pid)
        self.pgids.add(p.pid)
        import selectors
        sel = selectors.DefaultSelector()
        sel.register(p.stdout, selectors.EVENT_READ)
        if not sel.select(timeout):
            raise AssertionError("supervisor process did not report its worker")
        line = p.stdout.readline()
        if not line:
            raise AssertionError(f"supervisor process exited rc={p.wait()}")
        self.state()
        return p, json.loads(line)

    # -- kills --------------------------------------------------------------

    def kill_supervisor_process(self, p: subprocess.Popen) -> None:
        """SIGKILL a child-process Supervisor (no atexit, no cleanup)."""
        p.kill()
        p.wait()
        if p.stdout:
            p.stdout.close()

    def kill_worker(self) -> dict:
        """SIGKILL the live daemon; return its record."""
        d = self.daemon()
        assert d, "no live daemon to kill"
        os.kill(d["pid"], signal.SIGKILL)
        return d

    def kill_bootstrap(self) -> int:
        """SIGKILL the bootstrap only (its daemon is left orphaned)."""
        bp = self.bootstrap_pid()
        assert bp, "no live bootstrap to kill"
        os.kill(bp, signal.SIGKILL)
        wait_for(lambda: not same_process(bp, None), what="bootstrap death")
        return bp

    # -- teardown -----------------------------------------------------------

    def stop_all(self) -> None:
        """Tear down every supervisor, bootstrap and daemon tree ever observed."""
        for sup in self.supervisors:
            try:
                if getattr(sup, "_started", False):
                    sup.stop()
            except Exception:
                logger.exception("supervisor stop failed")
        for p in self.sup_procs:
            if p.poll() is None:
                p.kill()
                p.wait()
            if p.stdout:
                p.stdout.close()
        self.state()
        if self.bootstrap_pid():
            try:
                BootstrapHandle.attach(self.run_dir).shutdown(timeout=GRACEFUL + 10.0)
            except (BootstrapError, OSError):
                logger.exception("bootstrap shutdown failed")
        self.state()
        for pg in self.pgids:
            try:
                os.killpg(pg, signal.SIGKILL)
            except OSError:
                pass
        for pid in self.pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        for pid in self.pids:
            try:
                wait_for(lambda: proc_start_jiffies(pid) is None or _zombie(pid),
                         timeout=5.0, what=f"pid {pid} gone")
            except AssertionError:
                logger.warning("pid %d still present after teardown", pid)


def _zombie(pid: int) -> bool:
    try:
        with open(f"/proc/{pid}/stat") as fh:
            return fh.read().rsplit(")", 1)[1].split()[0] == "Z"
    except OSError:
        return True
