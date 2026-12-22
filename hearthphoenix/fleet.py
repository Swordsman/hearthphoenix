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

import json
import logging
import os
import shutil
import signal
import time
import uuid
from pathlib import Path
from typing import Dict, List

from .bootstrap_handle import BootstrapError, BootstrapHandle
from .bootstrap import read_state
from .fleet_health import META_FILE, read_health, read_json_file
from .procid import same_process

logger = logging.getLogger(__name__)

# A service dir with no state.json younger than this is a launch in
# progress by another launcher, not a dead bootstrap.
LAUNCH_GRACE = 30.0


def classify_status(state_status: str | None, bootstrap_alive: bool,
                    daemon_alive: bool, health: dict | None) -> str:
    """Fleet status model (spec 6, amended by spec_v1.0.0 5.2.2).

    stopped: no live bootstrap, or state 'stopped' / unreadable state.
    degraded: health.json says degraded (overrides running).
    error: bootstrap alive and state 'held-dead' or 'backoff'.
    running: bootstrap alive and daemon alive. Anything else (for example
    a mid-update window with no live daemon) is stopped, never error.
    """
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
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.rename(tmp, path)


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
               cwd: str | Path | None = None) -> BootstrapHandle:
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
        cwd (absolute path or null).
        """
        if respawn not in ("auto", "hold"):
            raise ValueError(f"respawn must be 'auto' or 'hold': {respawn!r}")
        if not isinstance(priority, int) or isinstance(priority, bool):
            raise ValueError(f"priority must be int: {priority!r}")
        if not name or "/" in name or name in (".", ".."):
            raise ValueError(f"invalid service name: {name!r}")
        run_dir = self.root / name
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
        try:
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

    def _acquire(self, name: str, run_dir: Path) -> None:
        """Atomic-mkdir launch mutex; reconciles a dead bootstrap's dir."""
        for _ in range(5):
            try:
                os.mkdir(run_dir, 0o700)
                return
            except FileExistsError:
                pass
            handle = self._handles.get(name) or BootstrapHandle.attach(run_dir)
            if handle.bootstrap_alive():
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
        """Cycle *name*'s daemon; returns the new daemon pid."""
        pid = self.get(name).restart(timeout=timeout)
        assert pid is not None
        return pid

    def stop(self, name: str, timeout: float = 15.0) -> None:
        """Stop *name*'s daemon and end its bootstrap."""
        self.get(name).shutdown(timeout=timeout)

    def stop_all(self, timeout: float = 15.0) -> None:
        for name in self.services():
            handle = self.get(name)
            if handle.bootstrap_alive():
                handle.shutdown(timeout=timeout)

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
        computed fleet status: running, error, degraded or stopped.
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
        """Services the health loop marked degraded. Same payload shape as
        status_all()."""
        return self._status_view("degraded")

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
    """CLI: python -m hearthphoenix.fleet --root DIR CMD ..."""
    import argparse
    import json as _json
    import sys as _sys

    parser = argparse.ArgumentParser(prog="hearthphoenix.fleet",
                                     description=__doc__)
    parser.add_argument("--root", type=Path, required=True,
                        help="fleet root directory (one run-dir per service)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_launch = sub.add_parser("launch", help="start a bootstrap for a service")
    p_launch.add_argument("name")
    p_launch.add_argument("cmd", nargs="+", help="daemon command")
    p_launch.add_argument("--graceful-timeout", type=float, default=30.0)

    p_status = sub.add_parser("status", help="status of one or all services")
    p_status.add_argument("name", nargs="?")

    p_restart = sub.add_parser("restart", help="cycle a service's daemon")
    p_restart.add_argument("name")

    p_stop = sub.add_parser("stop", help="stop a service")
    p_stop.add_argument("name")

    sub.add_parser("stop-all", help="stop every service")
    sub.add_parser("list", help="list known services")

    args = parser.parse_args(argv)
    fleet = FleetManager(args.root)

    if args.command == "launch":
        handle = fleet.launch(args.name, args.cmd,
                              graceful_timeout=args.graceful_timeout)
        pid = handle.wait_for_daemon(timeout=15)
        print(_json.dumps({"service": args.name, "daemon_pid": pid}))
    elif args.command == "status":
        out = fleet.status(args.name) if args.name else fleet.status_all()
        print(_json.dumps(out, indent=2))
    elif args.command == "restart":
        print(_json.dumps({"service": args.name,
                           "daemon_pid": fleet.restart(args.name)}))
    elif args.command == "stop":
        fleet.stop(args.name)
        print(_json.dumps({"service": args.name, "stopped": True}))
    elif args.command == "stop-all":
        fleet.stop_all()
        print(_json.dumps({"stopped": fleet.services()}))
    elif args.command == "list":
        print(_json.dumps(fleet.services()))
    return 0


if __name__ == "__main__":
    import sys as _sys
    _sys.exit(main())
