"""Cross-layer invariants (fleet spec 5 scenarios 3, 12, 14; spec_v1.0.0 5.2.11, 5.2.14, 5.2.16).

Real bootstrap + BootstrapLifecycle + Supervisor, driven through the shared
harness (``_supervisor_harness.ServiceHarness``), whose finalizer tears down
every observed process tree even when a test fails. Proven here:

* exactly one worker process group after a Supervisor process is SIGKILLed
  mid-``update()`` and a new Supervisor recovers (scenario 3, F15);
* generation supersession: an external fleet restart of a hold-mode service
  makes the proxy report the old incarnation exited, and the Supervisor
  binds the running new incarnation at its generation with no crash
  recorded (scenario 14, F10); generation never decreases;
* a second Supervisor is refused by ``owner.lock`` before it touches the
  worker, the worker file or the update marker; a stale lock is claimable
  (scenario 12, F13).

Every worker in this file carries a per-test tag in its environment and
spawns one grandchild in its own process group, so "exactly one worker
process group" is counted from ``/proc``, not from what any layer claims.
"""

from __future__ import annotations

import json
import os
import selectors
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import pytest

from hearthphoenix import lockfile
from hearthphoenix.bootstrap_handle import BootstrapError
from hearthphoenix.bootstrap_lifecycle import BootstrapLifecycle, BootstrapProcessProxy
from hearthphoenix.fleet import FleetManager
from hearthphoenix.health import HealthResult, HealthStatus
from hearthphoenix.procid import same_process
from hearthphoenix.snapshot import SnapshotManager
from hearthphoenix.supervisor import Supervisor
from hearthphoenix.transports.base import Transport

from ._supervisor_harness import GRACEFUL, ServiceHarness, group_empty, group_members, wait_for

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"),
                                reason="Linux subreaper and /proc")

TAG_ENV = "HP_INVARIANTS_TAG"

# Worker source: one grandchild in the same process group, then a log line
# "<version> <pid> <grandchild pid>" so tests can tell which code runs. The
# __main__ guard keeps Supervisor contract discovery (which imports the
# worker file) from running it.
WORKER_SRC = '''\
import os, subprocess, sys, time
VERSION = "{version}"
if __name__ == "__main__":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
    with open(sys.argv[1], "a") as fh:
        fh.write(f"{{VERSION}} {{os.getpid()}} {{child.pid}}\\n")
    time.sleep(300)
'''


# -- Supervisor factory (used in-process and by the child script) -----------

class BlockingTransport(Transport):
    """Tagged config; can block inside ``update()`` at a chosen point.

    ``block_at`` is None, ``"configure"`` (after the old worker is stopped
    and the new code is in place, before the new spawn) or ``"health"``
    (new worker spawned, health check pending). Reaching the point prints
    ``{"event": "reached"}`` and blocks until the process is killed.
    """

    def __init__(self, tag: str) -> None:
        super().__init__()
        self.tag = tag
        self.block_at: str | None = None

    def configure(self) -> dict[str, str]:
        if self.block_at == "configure":
            _block_here("configure")
        return {"HEARTH_PHOENIX_TRANSPORT": "http", TAG_ENV: self.tag}

    def health(self) -> HealthResult:
        """Supervisor health_check callable."""
        if self.block_at == "health":
            _block_here("health")
        return HealthResult(status=HealthStatus.HEALTHY, message="ok")

    def health_check(self, timeout: float) -> HealthResult:
        return self.health()

    def is_connected(self) -> bool:
        return True


def _emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def _block_here(point: str) -> None:
    _emit({"event": "reached", "point": point})
    while True:
        time.sleep(1)


def make_supervisor(run_dir: Path | str, tag: str, worker_path: Path | str,
                    log_path: Path | str) -> tuple[Supervisor, BlockingTransport]:
    """Supervisor with worker_path over BootstrapLifecycle(run_dir)."""
    rd = Path(run_dir)
    transport = BlockingTransport(tag)
    sup = Supervisor(transport, SnapshotManager(rd.parent / (rd.name + "-snaps")),
                     BootstrapLifecycle(rd, graceful_timeout=GRACEFUL),
                     health_check=transport.health,
                     worker_cmd=[sys.executable, str(worker_path), str(log_path)],
                     worker_path=worker_path)
    return sup, transport


# Child-process Supervisor. argv: run_dir repo tag worker_path log_path mode [v2].
# Prints {"event": "started", "pid", "generation"} once bound; for a block
# mode it then waits for a line on stdin (the test's go signal), runs
# update(v2) and blocks at that point until killed.
_SUP_SCRIPT = r"""
import sys, time
sys.path.insert(0, sys.argv[2])
from tests.integration.test_invariants import make_supervisor, _emit
sup, transport = make_supervisor(sys.argv[1], sys.argv[3], sys.argv[4], sys.argv[5])
sup.start()
p = sup._proc
_emit({"event": "started", "pid": p.pid, "generation": p.pinned_generation})
if sys.argv[6] != "idle":
    sys.stdin.readline()
    transport.block_at = sys.argv[6]
    sup.update(sys.argv[7])
    _emit({"event": "update-returned"})
while True:
    time.sleep(1)
"""


# -- test-side helpers ------------------------------------------------------

class SupProcess:
    """A child-process Supervisor with a line reader that honours timeouts."""

    def __init__(self, h: ServiceHarness, env: "Env", mode: str) -> None:
        repo = str(Path(__file__).resolve().parents[2])
        args = [sys.executable, "-c", _SUP_SCRIPT, str(h.run_dir), repo, env.tag,
                str(env.worker), str(env.log), mode, str(env.v2)]
        stdin = subprocess.DEVNULL if mode == "idle" else subprocess.PIPE
        self.p = subprocess.Popen(args, stdin=stdin, stdout=subprocess.PIPE, bufsize=0,
                                  cwd=str(env.base), start_new_session=True)
        h.sup_procs.append(self.p)
        h.pids.add(self.p.pid)
        h.pgids.add(self.p.pid)
        self._buf = b""

    def go(self) -> None:
        """Let a block-mode child start its update()."""
        self.p.stdin.write(b"\n")
        self.p.stdin.close()

    @property
    def pid(self) -> int:
        return self.p.pid

    def event(self, timeout: float = 30.0) -> dict:
        """Next JSON line from the child, or AssertionError on timeout/exit."""
        deadline = time.monotonic() + timeout
        fd = self.p.stdout.fileno()
        with selectors.DefaultSelector() as sel:
            sel.register(fd, selectors.EVENT_READ)
            while b"\n" not in self._buf:
                left = deadline - time.monotonic()
                if left <= 0 or not sel.select(left):
                    raise AssertionError("supervisor process sent no event in time")
                chunk = os.read(fd, 4096)
                if not chunk:
                    raise AssertionError(f"supervisor process exited rc={self.p.wait()}")
                self._buf += chunk
        line, self._buf = self._buf.split(b"\n", 1)
        return json.loads(line)


class Env:
    """Per-test paths and tag: worker file (v1), v2 source, worker log."""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.tag = uuid.uuid4().hex
        self.worker = base / "worker.py"
        self.v2 = base / "worker_v2.py"
        self.log = base / "worker.log"
        self.worker.write_text(WORKER_SRC.format(version="v1"))
        self.v2.write_text(WORKER_SRC.format(version="v2"))

    def log_entry(self, pid: int) -> str | None:
        """Version string the worker with *pid* logged, if any."""
        try:
            lines = self.log.read_text().splitlines()
        except FileNotFoundError:
            return None
        for line in lines:
            parts = line.split()
            if len(parts) == 3 and parts[1] == str(pid):  # skip a half-written line
                return parts[0]
        return None


def worker_groups(tag: str, bootstrap_pid: int | None) -> dict[int, set[int]]:
    """{pgid: live pids} of tagged processes, excluding the bootstrap itself."""
    needle = f"{TAG_ENV}={tag}".encode()
    groups: dict[int, set[int]] = {}
    for name in os.listdir("/proc"):
        if not name.isdigit() or int(name) == bootstrap_pid:
            continue
        try:
            with open(f"/proc/{name}/environ", "rb") as fh:
                if needle not in fh.read().split(b"\0"):
                    continue
            with open(f"/proc/{name}/stat") as fh:
                f = fh.read().rsplit(")", 1)[1].split()
        except OSError:
            continue
        if f[0] != "Z":
            groups.setdefault(int(f[2]), set()).add(int(name))
    return groups


def exactly_one_worker(h: ServiceHarness, env: Env) -> dict | None:
    """The daemon record iff exactly one tagged group exists and it is the daemon's.

    The group must hold the daemon and its grandchild (two live processes).
    """
    d = h.daemon()
    if not d:
        return None
    groups = worker_groups(env.tag, h.state().get("bootstrap_pid"))
    if set(groups) != {d["pgid"]} or d["pid"] not in groups[d["pgid"]]:
        return None
    return d if len(groups[d["pgid"]]) == 2 else None


def assert_exactly_one_stable(h: ServiceHarness, env: Env, seconds: float = 2.5) -> dict:
    """Wait for exactly-one-worker, then require it to hold unchanged for *seconds*."""
    d = wait_for(lambda: exactly_one_worker(h, env), timeout=15.0, what="exactly one worker")
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        now = exactly_one_worker(h, env)
        assert now is not None and now["pid"] == d["pid"], (d, now)
        time.sleep(0.1)
    return d


class GenerationRecorder:
    """Samples state.json generation in a thread; checks it never decreases."""

    def __init__(self, h: ServiceHarness) -> None:
        self.h = h
        self.seen: list[int] = []
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                g = json.loads((self.h.run_dir / "state.json").read_text()).get("generation")
            except (OSError, ValueError):
                g = None
            if isinstance(g, int) and (not self.seen or self.seen[-1] != g):
                self.seen.append(g)
            time.sleep(0.01)

    def __enter__(self) -> "GenerationRecorder":
        self._t.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._t.join(timeout=5.0)

    def assert_monotonic(self) -> None:
        assert self.seen, "no generation observed"
        assert self.seen == sorted(self.seen), f"generation decreased: {self.seen}"


@pytest.fixture
def service(tmp_path, monkeypatch, reap_test_processes):
    """Harness over tmp_path/svc; finalizer tears every observed tree down."""
    monkeypatch.chdir(tmp_path)
    h = ServiceHarness(tmp_path)
    try:
        yield h
    finally:
        h.stop_all()


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def _intent(h: ServiceHarness) -> Path:
    return h.run_dir.parent / (h.run_dir.name + "-snaps") / Supervisor.INTENT_NAME


def _owner(h: ServiceHarness) -> dict | None:
    return lockfile.read_lock(h.run_dir / "owner.lock")


# -- scenario 3: exactly one worker after a mid-update Supervisor kill ------

@pytest.mark.parametrize("point", ["configure", "health"])
def test_exactly_one_worker_after_mid_update_kill(service, env, point):
    """SIGKILL the Supervisor process mid-update(); recovery leaves one worker group.

    ``configure``: old worker stopped, v2 in place, no worker running.
    ``health``: unvalidated v2 worker running at generation 2.
    The recovering Supervisor must stop any unvalidated incarnation, restore
    the safe (v1) code and run exactly one fresh worker from it.
    """
    with GenerationRecorder(service) as rec:
        sup1 = SupProcess(service, env, point)
        started = sup1.event()
        assert started["event"] == "started" and started["generation"] == 1
        d1 = wait_for(lambda: exactly_one_worker(service, env), what="v1 worker")
        assert wait_for(lambda: env.log_entry(d1["pid"]), what="v1 log line") == "v1"
        boot = service.bootstrap_pid()
        sup1.go()
        assert sup1.event() == {"event": "reached", "point": point}

        # Mid-update state, observed before the kill.
        assert _intent(service).exists()
        assert env.worker.read_text() == env.v2.read_text()
        assert group_empty(d1["pgid"])  # the old worker was stopped by update()
        st = service.state()
        if point == "configure":
            assert st["status"] == "stopped" and st["generation"] == 1
            assert worker_groups(env.tag, boot) == {}
            unvalidated = None
        else:
            unvalidated = wait_for(lambda: exactly_one_worker(service, env),
                                   what="unvalidated v2 worker")
            assert unvalidated["generation"] == 2
            wait_for(lambda: env.log_entry(unvalidated["pid"]), what="v2 log line")
            assert env.log_entry(unvalidated["pid"]) == "v2"

        service.kill_supervisor_process(sup1.p)
        if unvalidated:  # the bootstrap owns it: Supervisor death does not touch it
            assert same_process(unvalidated["pid"], unvalidated["start_jiffies"])

        sup2 = SupProcess(service, env, "idle")
        rec_ev = sup2.event()
        want_gen = 2 if point == "configure" else 3
        assert rec_ev == {"event": "started", "pid": rec_ev["pid"], "generation": want_gen}
        d2 = assert_exactly_one_stable(service, env)

    assert d2["pid"] == rec_ev["pid"] and d2["generation"] == want_gen
    wait_for(lambda: env.log_entry(d2["pid"]), what="recovered worker log line")
    assert env.log_entry(d2["pid"]) == "v1"  # restored safe code, not attached to v2
    assert env.worker.read_text() == WORKER_SRC.format(version="v1")
    assert not _intent(service).exists()
    if unvalidated:
        assert not same_process(unvalidated["pid"], unvalidated["start_jiffies"])
        assert group_empty(unvalidated["pgid"])
    st = service.state()
    assert st["bootstrap_pid"] == boot  # FIFO cycles only, never a relaunch
    assert st["status"] == "running" and st["generation"] == want_gen
    assert st["restarts"] == want_gen - 1
    assert _owner(service)["pid"] == sup2.pid
    rec.assert_monotonic()
    assert rec.seen[0] == 1 and rec.seen[-1] == want_gen


# -- scenario 14: generation supersession (F10) -----------------------------

def test_generation_supersession_binds_new_incarnation(service, env):
    """External fleet restarts of a hold-mode service: no crash, attach at the new generation."""
    sup, _transport = make_supervisor(service.run_dir, env.tag, env.worker, env.log)
    service.supervisors.append(sup)
    fleet = FleetManager(service.run_dir.parent)
    with GenerationRecorder(service) as rec:
        sup.start()
        d1 = wait_for(lambda: exactly_one_worker(service, env), what="first worker")
        boot = service.bootstrap_pid()
        assert service.state()["respawn"] == "hold"
        prev = d1
        for gen in (2, 3):
            old_proxy = sup._proc
            assert isinstance(old_proxy, BootstrapProcessProxy)
            assert old_proxy.pinned_generation == gen - 1 and old_proxy.poll() is None
            new_pid = fleet.restart(service.run_dir.name)
            # The proxy reports the pinned (old) incarnation exited, as superseded.
            assert old_proxy.poll() is not None
            assert old_proxy.superseded is True
            last = service.state()["last_exit"]
            assert last["generation"] == gen - 1
            assert old_proxy.returncode == (last["code"] if last["code"] is not None
                                            else -last["signal"])
            # The Supervisor rebinds to the running new incarnation (attach).
            wait_for(lambda: sup._proc is not old_proxy and sup._proc is not None,
                     what="Supervisor rebind")
            assert sup._proc.pid == new_pid and sup._proc.pinned_generation == gen
            d = assert_exactly_one_stable(service, env)  # >2 monitor ticks
            assert d["pid"] == new_pid and d["generation"] == gen
            assert group_empty(prev["pgid"])
            prev = d
            # Accounting stays truthful: a supersession is not a crash (F10).
            status = sup.status()
            assert status["crash_count"] == 0 and status["restart_count"] == 0
            assert status["state"] == "running" and status["worker_pid"] == new_pid
            st = service.state()
            assert st["generation"] == gen and st["restarts"] == gen - 1
            assert st["bootstrap_pid"] == boot
    lock = _owner(service)
    assert lock["pid"] == os.getpid() and lock["token"] == sup.lifecycle.owner.token
    rec.assert_monotonic()
    assert rec.seen == [1, 2, 3]


# -- scenario 12: owner lock (F13) ------------------------------------------

def test_second_supervisor_refused_by_owner_lock(service, env):
    """Fixture second-authority: a live foreign owner refuses claims; staleness releases."""
    owner = SupProcess(service, env, "idle")
    assert owner.event()["generation"] == 1
    d1 = wait_for(lambda: exactly_one_worker(service, env), what="worker")
    assert _owner(service)["pid"] == owner.pid

    cfg = {"HEARTH_PHOENIX_TRANSPORT": "http", TAG_ENV: env.tag}
    with pytest.raises(BootstrapError, match=f"owned by live pid {owner.pid}"):
        BootstrapLifecycle(service.run_dir).spawn([sys.executable, str(env.worker)], cfg)
    sup2, _t = make_supervisor(service.run_dir, env.tag, env.worker, env.log)
    with pytest.raises(BootstrapError, match="claim refused|owned by live pid"):
        sup2.start()
    assert sup2.state == "cold" and sup2._proc is None
    # Nothing moved: same incarnation, generation, owner.
    assert exactly_one_worker(service, env)["pid"] == d1["pid"]
    assert same_process(d1["pid"], d1["start_jiffies"])
    assert service.state()["generation"] == 1
    assert _owner(service)["pid"] == owner.pid

    # Staleness is the release mechanism: kill the owner, a new one adopts.
    service.kill_supervisor_process(owner.p)
    sup3, _t3 = make_supervisor(service.run_dir, env.tag, env.worker, env.log)
    service.supervisors.append(sup3)
    sup3.start()
    assert sup3._proc.pid == d1["pid"] and sup3._proc.pinned_generation == 1  # attach
    rec = _owner(service)
    assert rec["pid"] == os.getpid() and rec["token"] == sup3.lifecycle.owner.token
    assert assert_exactly_one_stable(service, env, seconds=1.5)["pid"] == d1["pid"]


def test_second_lifecycle_in_same_process_refused(service, env):
    """F13: a second BootstrapLifecycle instance is refused even inside one process."""
    sup, _t = make_supervisor(service.run_dir, env.tag, env.worker, env.log)
    service.supervisors.append(sup)
    sup.start()
    d = wait_for(lambda: exactly_one_worker(service, env), what="worker")
    cfg = {"HEARTH_PHOENIX_TRANSPORT": "http", TAG_ENV: env.tag}
    with pytest.raises(BootstrapError):
        BootstrapLifecycle(service.run_dir).spawn([sys.executable, str(env.worker)], cfg)
    assert _owner(service)["token"] == sup.lifecycle.owner.token
    # The owning instance itself may re-claim (attach at the same generation).
    again = sup.lifecycle.spawn(sup.worker_cmd, cfg)
    assert again.pid == d["pid"] and again.pinned_generation == 1
    assert service.state()["generation"] == 1


def test_refused_supervisor_does_not_touch_live_update(service, env):
    """A second Supervisor refused by the owner lock changes nothing, even with an intent marker.

    The live owner is mid-update (unvalidated v2 worker under health check,
    ``update.intent`` present). The newcomer's interrupted-update recovery
    must not stop that worker or restore files: it is refused first.
    """
    owner = SupProcess(service, env, "health")
    assert owner.event()["generation"] == 1
    owner.go()
    assert owner.event()["event"] == "reached"
    v2 = wait_for(lambda: exactly_one_worker(service, env), what="v2 worker")
    assert v2["generation"] == 2 and _intent(service).exists()

    intruder, _t = make_supervisor(service.run_dir, env.tag, env.worker, env.log)
    with pytest.raises(BootstrapError):
        intruder.start()
    assert intruder.state == "cold"
    assert same_process(v2["pid"], v2["start_jiffies"])
    assert exactly_one_worker(service, env)["pid"] == v2["pid"]
    st = service.state()
    assert st["status"] == "running" and st["generation"] == 2
    assert env.worker.read_text() == env.v2.read_text()  # owner's v2 not clobbered
    assert _intent(service).exists()  # owner's marker left for the owner
    assert _owner(service)["pid"] == owner.pid


# -- harness finalizer (acceptance 5) ---------------------------------------

def test_finalizer_tears_down_on_failure(tmp_path, monkeypatch, reap_test_processes):
    """A test body that fails mid-scenario still leaves no process behind."""
    monkeypatch.chdir(tmp_path)
    h = ServiceHarness(tmp_path)
    e = Env(tmp_path)
    seen: dict = {}
    with pytest.raises(RuntimeError, match="simulated failure"):
        try:
            sp = SupProcess(h, e, "health")
            sp.event()
            sp.go()
            sp.event()
            seen["d"] = wait_for(lambda: exactly_one_worker(h, e), what="worker")
            seen["boot"] = h.bootstrap_pid()
            seen["sup"] = sp.p
            raise RuntimeError("simulated failure")
        finally:
            h.stop_all()
    d = seen["d"]
    assert seen["sup"].poll() is not None
    assert not same_process(seen["boot"], None)
    assert group_empty(d["pgid"]) and not group_members(d["pgid"])
    assert worker_groups(e.tag, None) == {}
