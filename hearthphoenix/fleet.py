"""Fleet manager — tracks bootstraps, not daemons.

The design (design/bootstrap-subreaper-design.md) makes the bootstrap the
stable identity of every managed service: daemons are disposable, the
bootstrap survives. The fleet manager owns a directory of services, one
run-dir per service, each holding a bootstrap's control FIFO and state
file:

    fleet = FleetManager(Path("~/.hearthphoenix/fleet").expanduser())
    fleet.launch("xylem", ["python3", "xylem_server.py"])
    fleet.status_all()          # {"xylem": {"daemon_alive": True, ...}}
    fleet.restart("xylem")      # via the bootstrap; process tree survives
    fleet.stop_all()

This is the seed of the herd manager in
design/mcp-transport-and-herd-manager.md — its fleet commands
(list-all, status filters, bulk lifecycle) build directly on this class.
"""

from __future__ import annotations

import logging
import math
import os
import shutil
import signal
import time
import uuid
from pathlib import Path
from typing import Dict, List

from . import lockfile
from .bootstrap_handle import BootstrapError, BootstrapHandle
from .bootstrap import read_state
from .defaults import number_setting
from .bootstrap_lifecycle import OWNER_LOCK_NAME
from .fleet_health import (EVENTS_FILE, HISTORY_FILE, META_FILE,
                           RECOVERY_FILE, FleetHealthLoop, Observation,
                           push_history, read_health, read_history,
                           read_json_file, record_fingerprint,
                           resurrection_record, write_history,
                           write_json_atomic)
from .health import HealthResult, HealthStatus
from .procid import same_process

logger = logging.getLogger(__name__)

# A service dir with no state.json younger than this is a launch in
# progress by another launcher, not a dead bootstrap.
LAUNCH_GRACE = 30.0


def classify_status(state_status: str | None, bootstrap_alive: bool,
                    daemon_alive: bool, health: dict | None) -> str:
    """Fleet status model (spec 6, amended by spec_v1.0.0 5.2.2, 5.2.17).

    quarantined: health.json says quarantined (the recovery ladder stopped
    respawning and reprobes on schedule); overrides everything else.
    stopped: no live bootstrap, or state 'stopped' / unreadable state.
    degraded: health.json says degraded, i.e. the recovery ladder is above
    its restart rung (overrides running).
    error: bootstrap alive and state 'held-dead' or 'backoff'.
    running: bootstrap alive and daemon alive. Anything else (for example
    a mid-update window with no live daemon) is stopped, never error.
    """
    if health is not None and health.get("status") == "quarantined":
        return "quarantined"
    if not bootstrap_alive or state_status in (None, "stopped"):
        return "stopped"
    if health is not None and health.get("status") == "degraded":
        return "degraded"
    if state_status in ("held-dead", "backoff"):
        return "error"
    if daemon_alive:
        return "running"
    return "stopped"


def _write_json_atomic(path: Path, data: dict) -> None:
    """Write *data* as JSON via temp file + os.rename in the same dir."""
    write_json_atomic(path, data)


#: Files a relaunch over a dead bootstrap's dir carries into the new dir,
#: so checkpoints, ladder state and the event record survive (spec 5.2.17).
CARRIED_FILES = (HISTORY_FILE, RECOVERY_FILE, EVENTS_FILE)


def _read_carried(run_dir: Path) -> tuple[dict | None, dict[str, bytes]]:
    """The old meta.json and the bytes of each CARRIED_FILES entry present
    in *run_dir* (empty when the dir does not exist). Never raises."""
    if not run_dir.is_dir():
        return None, {}
    meta = read_json_file(run_dir / META_FILE)
    carried: dict[str, bytes] = {}
    for fname in CARRIED_FILES:
        try:
            carried[fname] = (run_dir / fname).read_bytes()
        except OSError:
            pass
    return meta, carried


def _launch_settings(name: str, respawn: object, priority: object,
                     graceful_timeout: object) -> tuple[str, int, float]:
    """Repair launch settings (spec 5.2.18, F17): never raises.

    An unknown *respawn* uses ``"auto"``, a *priority* that is not an int
    (numeric strings are parsed) uses 0, and an unusable *graceful_timeout*
    uses 30.0; each repair logs one WARNING naming the setting and value.
    """
    if respawn not in ("auto", "hold"):
        logger.warning("launch %s: respawn=%r is not 'auto' or 'hold'; using 'auto'",
                       name, respawn)
        respawn = "auto"
    if not isinstance(priority, int) or isinstance(priority, bool):
        priority = number_setting(f"launch {name}: priority", priority, 0,
                                  integer=True, minimum=-math.inf)
    timeout = number_setting(f"launch {name}: graceful_timeout", graceful_timeout,
                             30.0, minimum=0.0)
    return str(respawn), int(priority), float(timeout)


class FleetManager:
    """Manage a directory of bootstrap-supervised services."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._handles: Dict[str, BootstrapHandle] = {}

    # -- service lifecycle ----------------------------------------------

    def launch(self, name: str, daemon_cmd: list[str],
               graceful_timeout: float = 30.0, group: str | None = None,
               priority: int = 0, respawn: str = "auto",
               health: dict | None = None, env: dict | None = None,
               cwd: str | Path | None = None,
               recovery: dict | None = None) -> BootstrapHandle:
        """Start a bootstrap for service *name* running *daemon_cmd*.

        Launch mutex: the service dir is created with an atomic
        ``os.mkdir`` (0700). If it already exists with a live bootstrap
        this raises BootstrapError; with a dead bootstrap the stale dir
        is reconciled (orphaned daemon group killed, dir removed) and the
        launch proceeds. Of concurrent duplicate launches exactly one wins.

        *group* is a label, *priority* (int, default 0) orders
        ``shutdown()`` ascending. *respawn* is ``"auto"`` or ``"hold"``;
        ``"hold"`` without an attached policy owner (Supervisor) is legal
        but INERT: a crash stays held-dead until something attaches and
        decides. *health* is a declarative probe spec read by the health
        loop. *env* is an environment DELTA applied over the launching
        process's environment. *cwd* is the bootstrap's (and daemon's)
        working directory (default: the caller's).

        Writes ``meta.json`` atomically: group, priority, health, plus the
        resurrection record daemon_cmd, graceful_timeout, respawn, env and
        cwd (absolute path or null). *recovery*, when given, is stored as
        ``meta.json`` ``recovery``: this service's recovery-ladder settings,
        which override fleet.json ``recovery`` key by key (spec 5.2.17).

        Checkpoints (spec 5.2.17): when the dir of a dead bootstrap holds a
        meta.json whose resurrection record (daemon_cmd, env, cwd,
        config_hash, respawn) differs from the new one, that old record is
        pushed onto ``meta.history.json`` (newest first, at most 5) and the
        change time is stored as ``meta.json`` ``changed_at``; an unchanged
        record keeps its ``changed_at``. meta.history.json, recovery.json
        and events.jsonl are carried into the new dir.
        """
        respawn, priority, graceful_timeout = _launch_settings(
            name, respawn, priority, graceful_timeout)
        if not name or "/" in name or name in (".", ".."):
            raise ValueError(f"invalid service name: {name!r}")
        run_dir = self.root / name
        old_meta, carried = _read_carried(run_dir)
        self._acquire(name, run_dir)
        os.chmod(run_dir, 0o700)
        abs_cwd = None if cwd is None else str(Path(cwd).absolute())
        delta = None if env is None else {str(k): str(v) for k, v in env.items()}
        meta = {
            "group": group, "priority": priority, "health": health,
            "daemon_cmd": list(daemon_cmd),
            "graceful_timeout": float(graceful_timeout),
            "respawn": respawn, "env": delta, "cwd": abs_cwd,
        }
        if recovery is not None:
            meta["recovery"] = recovery
        try:
            self._carry_over(run_dir, meta, old_meta, carried)
            _write_json_atomic(run_dir / "meta.json", meta)
            launch_env = None if delta is None else {**os.environ, **delta}
            handle = BootstrapHandle.launch(
                daemon_cmd, run_dir, graceful_timeout=graceful_timeout,
                respawn=respawn, env=launch_env, cwd=abs_cwd)
        except BaseException:
            shutil.rmtree(run_dir, ignore_errors=True)
            raise
        self._handles[name] = handle
        return handle

    @staticmethod
    def _carry_over(run_dir: Path, meta: dict, old_meta: dict | None,
                    carried: dict[str, bytes]) -> None:
        """Restore carried files into the new *run_dir* and checkpoint the old
        resurrection record when it differs from *meta* (sets changed_at)."""
        for fname, data in carried.items():
            (run_dir / fname).write_bytes(data)
        old_cmd = (old_meta or {}).get("daemon_cmd")
        if not isinstance(old_cmd, list) or not old_cmd:
            return
        if record_fingerprint(old_meta) != record_fingerprint(meta):
            history = push_history(read_history(run_dir),
                                   resurrection_record(old_meta))
            write_history(run_dir, history)
            meta["changed_at"] = time.time()
        elif "changed_at" in old_meta:
            meta["changed_at"] = old_meta["changed_at"]

    def _acquire(self, name: str, run_dir: Path) -> None:
        """Atomic-mkdir launch mutex; reconciles a dead bootstrap's dir."""
        for _ in range(5):
            try:
                os.mkdir(run_dir, 0o700)
                return
            except FileExistsError:
                pass
            cached = self._handles.get(name)
            handle = BootstrapHandle.attach(run_dir)
            # A cached handle's process may have been replaced by a
            # bootstrap the health loop relaunched: check both.
            if handle.bootstrap_alive() or (cached is not None
                                            and cached.bootstrap_alive()):
                raise BootstrapError(
                    f"launch mutex: service dir exists with a live bootstrap "
                    f"({name!r})")
            state = run_dir / "state.json"
            if not state.exists():
                try:
                    age = time.time() - run_dir.stat().st_mtime
                except FileNotFoundError:
                    continue
                if age < LAUNCH_GRACE:
                    raise BootstrapError(
                        f"launch mutex: service {name!r} launch in progress")
            self._reconcile(name, run_dir, handle)
        raise BootstrapError(f"launch mutex: could not acquire {run_dir}")

    def _reconcile(self, name: str, run_dir: Path,
                   handle: BootstrapHandle) -> None:
        """Clean up a dead bootstrap's dir: kill orphan daemon, remove dir."""
        try:
            d = handle.state().get("daemon") or {}
        except (BootstrapError, ValueError):
            d = {}
        pid, pgid = d.get("pid"), d.get("pgid")
        if pid and pgid and same_process(pid, d.get("start_jiffies")):
            logger.warning("reconcile %s: killing orphaned daemon group %s",
                           name, pgid)
            try:
                os.killpg(pgid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        self._handles.pop(name, None)
        tomb = run_dir.with_name(f".{name}.dead.{uuid.uuid4().hex}")
        try:
            os.rename(run_dir, tomb)  # atomic: one reconciler wins
        except FileNotFoundError:
            return
        logger.warning("reconcile %s: removed dead service dir", name)
        shutil.rmtree(tomb, ignore_errors=True)

    def get(self, name: str) -> BootstrapHandle:
        """Handle for *name* (cached from launch, or attached by run-dir)."""
        handle = self._maybe_handle(name)
        if handle is None:
            raise KeyError(f"unknown service: {name!r}")
        return handle

    def restart(self, name: str, timeout: float = 10.0) -> int:
        """Cycle *name*'s daemon; returns the new daemon pid.

        With a live bootstrap this is a FIFO ``restart`` (a stopped daemon
        is spawned). With a dead bootstrap (for example after ``stop()``)
        the service is resurrected from its ``meta.json`` resurrection
        record through the health loop's resurrection path, so stop then
        restart works. Raises BootstrapError when there is no usable
        resurrection record or no daemon comes up within *timeout*.
        """
        handle = self._live_handle(name)
        if handle is not None:
            pid = handle.restart(timeout=timeout)
        else:
            pid = self._resurrect(name, timeout)
        if pid is None:
            raise BootstrapError(f"restart of {name!r} produced no daemon pid")
        return pid

    def stop(self, name: str, keep_bootstrap: bool = False,
             timeout: float = 15.0) -> None:
        """Stop one service.

        Default: FIFO ``exit``, which stops the daemon and ends the
        bootstrap (returns once the bootstrap is gone). With
        *keep_bootstrap* true: FIFO ``stop``, which stops the daemon and
        keeps the bootstrap alive with status ``stopped`` (a later
        ``restart`` spawns the daemon again). Either way ``restart(name)``
        brings the service back. Raises BootstrapError on timeout or when
        the bootstrap is not listening.
        """
        handle = self._live_handle(name) or self.get(name)
        if keep_bootstrap:
            st = read_state(handle.state_path) or {}
            if st.get("status") == "stopped":
                return
            handle.stop(timeout=timeout)
        else:
            handle.shutdown(timeout=timeout)

    def stop_all(self, timeout: float = 15.0) -> None:
        """EMERGENCY stop: end every service in no particular order.

        Unordered: priority, group and policy owners are ignored. For a
        normal ordered shutdown (ascending priority, supervisors before
        the workers they own) use ``shutdown()``. Sends FIFO ``exit`` to
        every live bootstrap and waits up to *timeout* seconds for each;
        a failure does not stop the sweep, and BootstrapError naming the
        failed services is raised at the end.
        """
        failed: Dict[str, str] = {}
        for name in self.services():
            try:
                handle = self._live_handle(name)
                if handle is not None:
                    handle.shutdown(timeout=timeout)
            except (BootstrapError, OSError) as exc:
                logger.warning("stop_all: %s failed: %s", name, exc)
                failed[name] = str(exc)
        if failed:
            raise BootstrapError(f"stop_all: services failed to stop: {failed}")

    def shutdown(self, timeout: float = 15.0) -> dict:
        """ORDERED shutdown: stop every service one at a time, in order.

        Order: ascending priority (priority 0 stops first; higher means
        more foundational and stops last), ties broken by service name.
        Group never affects the order. Hold-mode services whose
        ``owner.lock`` names a live process (a policy owner such as a
        Supervisor is attached) go after all other services, again by
        ascending priority then name, so the owner stops before the worker
        it owns. Each live bootstrap gets FIFO ``exit`` and up to *timeout*
        seconds to exit. For an immediate unordered emergency stop use
        ``stop_all()``.

        Returns ``{"order": [...], "stopped": [...], "skipped": [...]}``:
        every known service in stop order, those actually stopped, and
        those with no live bootstrap. A failure does not stop the sweep;
        BootstrapError naming the failed services is raised at the end.
        """
        order = self._shutdown_order()
        stopped: List[str] = []
        skipped: List[str] = []
        failed: Dict[str, str] = {}
        for name in order:
            try:
                handle = self._live_handle(name)
                if handle is None:
                    skipped.append(name)
                    continue
                handle.shutdown(timeout=timeout)
                stopped.append(name)
            except (BootstrapError, OSError) as exc:
                logger.warning("shutdown: %s failed: %s", name, exc)
                failed[name] = str(exc)
        if failed:
            raise BootstrapError(f"shutdown: services failed to stop: {failed}")
        return {"order": order, "stopped": stopped, "skipped": skipped}

    def health_all(self) -> Dict[str, dict | None]:
        """Latest health result of every known service, keyed by name.

        Each value is that service's ``health.json`` as written by the
        health loop (status: healthy, unhealthy, degraded or quarantined;
        consecutive_failures, last_check, generation; recovery, the ladder
        state, for auto-mode services),
        or None when the service is not watched (no health.json) or the
        file is missing, corrupt or invalid. Health is never fabricated:
        an unwatched service is None, not healthy. Never raises.
        """
        out: Dict[str, dict | None] = {}
        try:
            names = self.services()
        except OSError as exc:
            logger.warning("health_all: cannot enumerate %s: %s", self.root, exc)
            return out
        for name in names:
            out[name] = read_health(self.root / name)
        return out

    # -- shutdown ordering and resurrection --------------------------------

    def _shutdown_order(self) -> List[str]:
        """Known services sorted by (owned hold-mode last, priority, name)."""
        return sorted(self.services(), key=self._shutdown_key)

    def _shutdown_key(self, name: str) -> tuple[bool, int, str]:
        run_dir = self.root / name
        meta = read_json_file(run_dir / META_FILE) or {}
        priority = meta.get("priority", 0)
        if isinstance(priority, bool) or not isinstance(priority, int):
            logger.warning("service %s: invalid priority %r; using 0",
                           name, priority)
            priority = 0
        return (self._owned_hold(name, meta), priority, name)

    def _owned_hold(self, name: str, meta: dict) -> bool:
        """True for a hold-mode service whose owner.lock names a live procid."""
        st = read_state(self.root / name / "state.json") or {}
        respawn = st.get("respawn") or meta.get("respawn")
        if respawn != "hold":
            return False
        record = lockfile.read_lock(self.root / name / OWNER_LOCK_NAME)
        return record is not None and not lockfile.is_stale(record)

    def _live_handle(self, name: str) -> BootstrapHandle | None:
        """A handle whose bootstrap is alive, or None (KeyError if unknown).

        A cached launched handle whose process exited may have been
        replaced by a resurrected bootstrap; the run dir is re-attached.
        """
        handle = self.get(name)
        if handle.bootstrap_alive():
            return handle
        if handle.proc is not None:
            fresh = BootstrapHandle.attach(handle.state_path.parent)
            if fresh.bootstrap_alive():
                self._handles[name] = fresh
                return fresh
        return None

    def _resurrect(self, name: str, timeout: float) -> int | None:
        """Relaunch a dead bootstrap from meta.json (health-loop code path)."""
        run_dir = self.root / name
        meta = read_json_file(run_dir / META_FILE)
        state = read_state(run_dir / "state.json")
        gen = (state or {}).get("generation", 0)
        if isinstance(gen, bool) or not isinstance(gen, int):
            gen = 0
        if state is not None and state.get("status") == "stopped":
            # The bootstrap group-killed its daemon before recording
            # 'stopped'; do not signal a pgid that may have been reused.
            state = {k: v for k, v in state.items() if k != "daemon"}
        obs = Observation(
            name, run_dir, meta, state, (state or {}).get("respawn"), gen,
            False, False, "default",
            HealthResult(status=HealthStatus.UNHEALTHY,
                         message="bootstrap dead; restart requested"))
        loop = FleetHealthLoop(self)  # never run: watch.lock is not claimed
        loop._resurrect(obs)
        handle = loop.relaunched.get(name)
        if handle is None:
            raise BootstrapError(
                f"cannot restart {name!r}: bootstrap dead and resurrection "
                f"from {run_dir / META_FILE} failed")
        self._handles[name] = handle
        handle.wait_for_generation(gen + 1, timeout=timeout)
        return handle.daemon_pid

    # -- discovery & status ----------------------------------------------

    def services(self) -> List[str]:
        """All known services: launched here or found under the root."""
        found = {p.parent.name for p in self.root.glob("*/state.json")}
        return sorted(found | set(self._handles))

    def status(self, name: str) -> dict:
        """Unified fleet-level status payload for one service.

        Keys: name, bootstrap_alive, daemon_alive (procid-checked),
        daemon_pid, restarts, reaped_children, generation, respawn, group,
        priority, health (health.json contents or None) and status, the
        computed fleet status: running, error, degraded, quarantined or
        stopped.
        Missing or corrupt state/meta/health files read as absent with a
        logged warning; this never raises for a known service.
        """
        handle = self.get(name)
        run_dir = handle.state_path.parent
        st = read_state(handle.state_path)
        meta = read_json_file(run_dir / META_FILE) or {}
        health = read_health(run_dir)
        st_ok = st is not None
        st = st or {}
        daemon = st.get("daemon")
        if not isinstance(daemon, dict):
            daemon = {}
        bootstrap_alive = self._bootstrap_alive(handle, st)
        pid = daemon.get("pid")
        daemon_alive = bool(
            st_ok and isinstance(pid, int) and pid > 0
            and same_process(pid, daemon.get("start_jiffies")))
        priority = meta.get("priority", 0)
        payload = {
            "name": name,
            "bootstrap_alive": bootstrap_alive,
            "daemon_alive": daemon_alive,
            "daemon_pid": pid,
            "restarts": st.get("restarts", 0),
            "reaped_children": st.get("reaped", []),
            "generation": st.get("generation", 0),
            "respawn": st.get("respawn"),
            "group": meta.get("group"),
            "priority": priority if isinstance(priority, int) else 0,
            "health": health,
            "status": classify_status(st.get("status") if st_ok else None,
                                      bootstrap_alive, daemon_alive, health),
        }
        return payload

    def status_all(self) -> Dict[str, dict]:
        """Unified status payload of every known service, keyed by name."""
        return {name: self.status(name) for name in self.services()}

    def _status_view(self, wanted: str) -> Dict[str, dict]:
        return {n: p for n, p in self.status_all().items()
                if p["status"] == wanted}

    def status_running(self) -> Dict[str, dict]:
        """Services whose computed status is running (bootstrap and daemon
        alive, not degraded). Same payload shape as status_all()."""
        return self._status_view("running")

    def status_stopped(self) -> Dict[str, dict]:
        """Services intentionally down or with no live bootstrap. Same
        payload shape as status_all()."""
        return self._status_view("stopped")

    def status_error(self) -> Dict[str, dict]:
        """Services whose daemon is held dead after a crash or in respawn
        backoff. Same payload shape as status_all()."""
        return self._status_view("error")

    def status_degraded(self) -> Dict[str, dict]:
        """Services whose recovery ladder is above its restart rung (marked
        degraded by the health loop). Same payload shape as status_all()."""
        return self._status_view("degraded")

    def status_quarantined(self) -> Dict[str, dict]:
        """Services the recovery ladder quarantined: respawning is stopped and
        the health loop reprobes on schedule; a relaunch or restart re-arms
        them. Same payload shape as status_all()."""
        return self._status_view("quarantined")

    @staticmethod
    def _bootstrap_alive(handle: BootstrapHandle, st: dict) -> bool:
        if handle.proc is not None:
            return handle.proc.poll() is None
        pid = st.get("bootstrap_pid")
        if not isinstance(pid, int) or pid <= 0:
            return False
        return same_process(pid, None)

    # -- internal ---------------------------------------------------------

    def _maybe_handle(self, name: str) -> BootstrapHandle | None:
        if name in self._handles:
            return self._handles[name]
        run_dir = self.root / name
        if (run_dir / "state.json").exists() or (run_dir / "control.fifo").exists():
            handle = BootstrapHandle.attach(run_dir)
            self._handles[name] = handle
            return handle
        return None


def main(argv: list[str] | None = None) -> int:
    """CLI: python -m hearthphoenix.fleet --root DIR CMD ...

    The same surface as ``hearthphoenix fleet``; the subcommands live in
    :func:`hearthphoenix.cli.fleet_main`.
    """
    from .cli import fleet_main
    return fleet_main(argv)


if __name__ == "__main__":
    import sys as _sys
    _sys.exit(main())
