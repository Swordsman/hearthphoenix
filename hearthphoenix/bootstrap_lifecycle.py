"""Bootstrap-backed worker lifecycle: the Popen-shaped proxy.

``BootstrapProcessProxy`` lets the Supervisor treat a daemon owned by a
hold-mode bootstrap exactly like a ``subprocess.Popen`` worker. It holds
no process handle: every call re-derives the answer from the bootstrap's
``state.json`` plus a procid check (reconcile-on-connect), and every
mutating command it sends is generation-guarded (CAS).

Popen surface provided (and only this): ``pid``, ``returncode``,
``poll()``, ``wait(timeout)``, ``terminate()``, ``kill()``, plus the
read-only ``superseded`` flag (spec 5.2.11, F10). There are no stdio
pipes: the daemon's stdio goes to ``bootstrap.log``.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import hashlib
import time
from pathlib import Path

from . import lockfile
from .bootstrap_handle import BootstrapError, BootstrapHandle
from .defaults import UNIX_PATH_MAX, ensure_private_dir, number_setting
from .lifecycle import WorkerLifecycle
from .procid import same_process
from .snapshot import replace_path

logger = logging.getLogger(__name__)

# Exit code reported when no recorded exit matches the pinned incarnation.
_UNKNOWN_EXIT = -signal.SIGKILL


class BootstrapProcessProxy:
    """Popen-shaped view of one daemon incarnation of a bootstrap.

    The proxy pins *pinned_generation*. ``poll()`` returns None only while
    the bootstrap is alive, status is ``running``, the observed generation
    equals the pinned one, and the recorded daemon procid is live. Any
    other observation reports the pinned incarnation as exited, using the
    Popen sign convention (nonnegative exit code, negative signal).
    """

    def __init__(self, run_dir: Path | str, pinned_generation: int,
                 stop_timeout: float = 15.0, poll_interval: float = 0.05,
                 resend_interval: float = 1.0) -> None:
        if not isinstance(pinned_generation, int) or isinstance(pinned_generation, bool):
            raise ValueError(f"pinned_generation must be int: {pinned_generation!r}")
        self.run_dir = Path(run_dir)
        self.pinned_generation = pinned_generation
        # spec 5.2.18 (F17): an unusable setting warns once and uses its default.
        self.stop_timeout = number_setting("BootstrapProcessProxy stop_timeout",
                                           stop_timeout, 15.0, minimum=0.0)
        self.poll_interval = number_setting("BootstrapProcessProxy poll_interval",
                                            poll_interval, 0.05, minimum=0.0,
                                            allow_equal=False)
        self.resend_interval = number_setting("BootstrapProcessProxy resend_interval",
                                              resend_interval, 1.0, minimum=0.0,
                                              allow_equal=False)
        self._handle = BootstrapHandle.attach(self.run_dir)
        self.returncode: int | None = None
        self._superseded = False
        st = self._read_state()
        d = (st or {}).get("daemon") or {}
        self.pid: int | None = d.get("pid") if d.get("generation") == pinned_generation else None

    # -- observation ------------------------------------------------------

    @property
    def superseded(self) -> bool:
        """True iff poll() reported exit because a newer incarnation runs."""
        return self._superseded

    def _read_state(self) -> dict | None:
        """state.json as a dict; missing or corrupt reads as None (logged)."""
        path = self._handle.state_path
        try:
            data = json.loads(path.read_text())
        except FileNotFoundError:
            logger.warning("state file absent: %s", path)
            return None
        except (OSError, ValueError) as e:
            logger.warning("state file unreadable: %s (%s)", path, e)
            return None
        if not isinstance(data, dict):
            logger.warning("state file not an object: %s", path)
            return None
        return data

    @staticmethod
    def _bootstrap_alive(st: dict) -> bool:
        pid = st.get("bootstrap_pid")
        return isinstance(pid, int) and pid > 0 and same_process(pid, None)

    @staticmethod
    def _daemon_running(st: dict) -> bool:
        """Status running and the recorded daemon procid is live."""
        d = st.get("daemon") or {}
        pid = d.get("pid")
        return (st.get("status") == "running" and isinstance(pid, int)
                and same_process(pid, d.get("start_jiffies")))

    def _exit_code_for_pinned(self, st: dict) -> int:
        """The recorded exit of the pinned incarnation, Popen convention."""
        for key in ("held_exit", "last_exit"):
            rec = st.get(key)
            if isinstance(rec, dict) and rec.get("generation") == self.pinned_generation:
                if isinstance(rec.get("code"), int):
                    return rec["code"]
                if isinstance(rec.get("signal"), int):
                    return -rec["signal"]
        return _UNKNOWN_EXIT

    def poll(self) -> int | None:
        """None while the pinned incarnation lives, else its exit code."""
        if self.returncode is not None:
            return self.returncode  # a dead incarnation never comes back
        st = self._read_state()
        if st is None:
            self.returncode = _UNKNOWN_EXIT
            return self.returncode
        gen = st.get("generation")
        alive = self._bootstrap_alive(st)
        running = self._daemon_running(st)
        if alive and running and gen == self.pinned_generation:
            return None
        if alive and running and isinstance(gen, int) and gen > self.pinned_generation:
            self._superseded = True
            logger.info("incarnation %d superseded by generation %d in %s",
                        self.pinned_generation, gen, self.run_dir)
        self.returncode = self._exit_code_for_pinned(st)
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        """Poll until exit; raise ``subprocess.TimeoutExpired`` on timeout."""
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            rc = self.poll()
            if rc is not None:
                return rc
            if deadline is not None and time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(
                    f"bootstrap daemon in {self.run_dir}", timeout)
            time.sleep(self.poll_interval)

    # -- make-it-stop -----------------------------------------------------

    def terminate(self) -> None:
        """Stop the daemon via CAS-guarded FIFO ``stop``; bootstrap survives."""
        self._make_it_stop(immediate=False)

    def kill(self) -> None:
        """Like terminate(), escalating to SIGKILL of the daemon group at once."""
        self._make_it_stop(immediate=True)

    def _send(self, msg: dict) -> None:
        self._handle.send(msg)

    @staticmethod
    def _signal_group(st: dict, sig: int) -> None:
        """Signal the recorded daemon group, only if its procid still matches."""
        d = st.get("daemon") or {}
        pid, pgid = d.get("pid"), d.get("pgid")
        if not (isinstance(pid, int) and isinstance(pgid, int) and pgid > 0):
            return
        if not same_process(pid, d.get("start_jiffies")):
            return
        try:
            os.killpg(pgid, sig)
        except (ProcessLookupError, PermissionError):
            pass

    def _make_it_stop(self, immediate: bool) -> None:
        """Refresh generation -> CAS stop -> verify, until stopped or timeout.

        Targets whatever incarnation is currently observed, so a stop that
        loses a race to a supersession is re-issued against the new
        generation instead of silently missing it. Raises BootstrapError
        if the daemon is still running when ``stop_timeout`` expires.
        """
        start = time.monotonic()
        deadline = start + self.stop_timeout
        last_gen: int | None = None
        last_sent = 0.0
        while True:
            st = self._read_state()
            if st is None or not self._daemon_running(st):
                logger.info("daemon in %s observed stopped (%s)", self.run_dir,
                            (st or {}).get("status", "no state"))
                return
            now = time.monotonic()
            if now >= deadline:
                raise BootstrapError(
                    f"daemon in {self.run_dir} still running after "
                    f"{self.stop_timeout}s of stop attempts")
            gen = st.get("generation")
            if self._bootstrap_alive(st):
                if gen != last_gen or now - last_sent >= self.resend_interval:
                    try:
                        self._send({"cmd": "stop", "expect_generation": gen})
                    except BootstrapError as e:
                        logger.warning("stop not delivered to %s: %s", self.run_dir, e)
                    last_gen, last_sent = gen, now
                    if immediate:
                        self._signal_group(st, signal.SIGKILL)
            else:
                # Orphaned daemon: no bootstrap to command, signal its group.
                late = immediate or now - start >= self.stop_timeout / 2
                self._signal_group(st, signal.SIGKILL if late else signal.SIGTERM)
            time.sleep(self.poll_interval)


OWNER_LOCK_NAME = "owner.lock"


class OwnerLock:
    """Single-policy-authority claim on a run_dir's ``owner.lock``.

    Each instance carries its own uuid4 hex token (spec 5.2.14, F13), so a
    second instance is refused while the first's procid is alive, even in the
    same process. Staleness (owner procid dead) is the release mechanism: the
    lock persists across worker termination and WorkerLifecycle stops;
    :meth:`release_owner` and the registered atexit hook are best-effort only.
    """

    def __init__(self) -> None:
        self.token: str = lockfile.new_token()
        self.path: Path | None = None
        self._atexit_registered = False

    def claim_owner(self, run_dir: Path | str,
                    procid: lockfile.Procid | None = None) -> None:
        """Claim ``run_dir/owner.lock`` for *procid* (default: this process).

        Raises:
            BootstrapError: a live foreign owner (different token) holds it.
        """
        path = Path(run_dir) / OWNER_LOCK_NAME
        pid_id = procid if procid is not None else lockfile.current_procid()
        if not lockfile.claim(path, pid_id, self.token):
            rec = lockfile.read_lock(path) or {}
            raise BootstrapError(
                f"{path} is owned by live pid {rec.get('pid')!r} "
                f"(another policy authority holds this bootstrap)")
        logger.info("claimed owner lock %s", path)
        self.path = path
        if not self._atexit_registered:
            lockfile.release_at_exit(path, self.token)
            self._atexit_registered = True

    def release_owner(self) -> None:
        """Best-effort delete of the lock if it still carries our token."""
        if self.path is not None:
            lockfile.release(self.path, self.token)


PIPE_TRANSPORTS = ("pipe", "pipe_adapter")


def default_socket_path_in(run_dir: Path) -> str:
    """``<run_dir>/worker.sock``; when that is too long for a socket address,
    a stable short path ``/tmp/hearthphoenix-<uid>/w-<hash of run_dir>.sock``
    (stable so the config hash does not change between spawns)."""
    run_dir = Path(run_dir).absolute()
    path = str(run_dir / "worker.sock")
    if len(os.fsencode(path)) <= UNIX_PATH_MAX:
        return path
    digest = hashlib.sha256(os.fsencode(str(run_dir))).hexdigest()[:16]
    base = ensure_private_dir(Path("/tmp") / f"hearthphoenix-{os.getuid()}")
    return str((base or run_dir) / f"w-{digest}.sock")


def config_hash(config: dict[str, str]) -> str:
    """sha256 hex of *config* as sorted-key JSON (spec 5.2.13, F12)."""
    return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()


class BootstrapLifecycle(WorkerLifecycle):
    """WorkerLifecycle whose worker runs under a hold-mode bootstrap.

    ``spawn`` runs the adoption protocol against ``run_dir``: attach a live
    matching daemon, FIFO-spawn when held-dead or stopped, or relaunch the
    bootstrap (after group-killing any orphaned daemon) when it is dead or
    its recorded ``config_hash`` differs from the requested config's.
    The worker env is ``os.environ`` plus *config*, fixed at bootstrap
    launch; a config change therefore always cycles the bootstrap.
    """

    def __init__(self, run_dir: Path | str, graceful_timeout: float = 5.0,
                 spawn_timeout: float = 10.0) -> None:
        super().__init__()
        self.run_dir = Path(run_dir)
        # spec 5.2.18 (F17): an unusable setting warns once and uses its default.
        self.graceful_timeout = number_setting("BootstrapLifecycle graceful_timeout",
                                               graceful_timeout, 5.0, minimum=0.0)
        self.spawn_timeout = number_setting("BootstrapLifecycle spawn_timeout",
                                            spawn_timeout, 10.0, minimum=0.0,
                                            allow_equal=False)
        self.owner = OwnerLock()

    # -- observation ------------------------------------------------------

    def _handle(self) -> BootstrapHandle:
        return BootstrapHandle.attach(self.run_dir)

    def _state(self) -> dict | None:
        try:
            st = json.loads((self.run_dir / "state.json").read_text())
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as e:
            logger.warning("state file unreadable in %s: %s", self.run_dir, e)
            return None
        return st if isinstance(st, dict) else None

    @staticmethod
    def _gen(st: dict | None) -> int:
        g = (st or {}).get("generation", 0)
        return g if isinstance(g, int) and not isinstance(g, bool) else 0

    def _make_proxy(self, gen: int) -> BootstrapProcessProxy:
        return BootstrapProcessProxy(self.run_dir, gen,
                                     stop_timeout=self.graceful_timeout + 10.0)

    # -- adoption protocol ------------------------------------------------

    # -- pipe transports (F9, spec 5.2.18) ---------------------------------

    @property
    def socket_path(self) -> str:
        """Unix socket used instead of a pipe transport: ``<run_dir>/worker.sock``
        (a short temp path when that is too long for a socket address)."""
        return default_socket_path_in(self.run_dir)

    def _without_pipe(self, config: dict[str, str]) -> dict[str, str]:
        """Return *config*, or a socket-transport copy when it selects a pipe."""
        name = config.get("HEARTH_PHOENIX_TRANSPORT")
        if name not in PIPE_TRANSPORTS:
            return config
        path = self.socket_path
        logger.warning("transport %r cannot run under a bootstrap; using the socket "
                       "transport on %s", name, path)
        out = dict(config)
        out["HEARTH_PHOENIX_TRANSPORT"] = "socket"
        out["HEARTH_PHOENIX_SOCKET_PATH"] = path
        return out

    def transport_for(self, transport):
        """Parent-side transport to use with this lifecycle.

        A :class:`~hearthphoenix.transports.PipeTransport` cannot reach a
        daemon under a bootstrap, so it is replaced by a
        :class:`~hearthphoenix.transports.SocketTransport` on
        :meth:`socket_path` with one WARNING (spec 5.2.18); any other
        transport is returned unchanged.
        """
        from .transports.pipe import PipeTransport
        from .transports.socket import SocketTransport
        if not isinstance(transport, PipeTransport):
            return transport
        path = self.socket_path
        logger.warning("PipeTransport cannot reach a worker under a bootstrap; using "
                       "SocketTransport on %s", path)
        return SocketTransport(socket_path=path)

    def spawn(self, cmd: list[str], config: dict[str, str]) -> BootstrapProcessProxy:
        """Attach, FIFO-spawn or relaunch; return a proxy pinned at the new generation.

        A pipe transport cannot run under a bootstrap (F9): the config is
        switched to the socket transport on :meth:`socket_path` with one
        WARNING (spec 5.2.18) instead of raising.

        Raises:
            BootstrapError: owner lock held by a live foreign owner, or the
                daemon was not observed within ``spawn_timeout``.
        """
        config = self._without_pipe(config)
        self.run_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.owner.claim_owner(self.run_dir)
        want = config_hash(config)
        st = self._state()
        alive = st is not None and BootstrapProcessProxy._bootstrap_alive(st)
        if alive and st.get("config_hash") != want:
            logger.info("config hash changed in %s; shutting bootstrap down", self.run_dir)
            self._handle().shutdown(timeout=self.graceful_timeout + 10.0)
            alive = False
        elif alive and BootstrapProcessProxy._daemon_running(st):
            gen = self._gen(st)
            logger.info("adopting live daemon in %s at generation %d (attach)",
                        self.run_dir, gen)
            return self._make_proxy(gen)
        if alive:
            gen = self._gen(st)
            logger.info("daemon %s in %s; FIFO spawn after generation %d",
                        st.get("status"), self.run_dir, gen)
            self._handle().spawn(argv=list(cmd), expect_generation=gen, wait=False)
            return self._await(self._handle(), gen)
        return self._relaunch(cmd, config, want)

    def _relaunch(self, cmd: list[str], config: dict[str, str],
                  want: str) -> BootstrapProcessProxy:
        st = self._state()
        self._kill_orphan(st)
        prior = self._gen(self._state())
        env = os.environ.copy()
        env.update(config)
        logger.info("launching fresh hold-mode bootstrap in %s", self.run_dir)
        h = BootstrapHandle.launch(list(cmd), self.run_dir,
                                   graceful_timeout=self.graceful_timeout,
                                   respawn="hold", env=env, config_hash=want)
        try:
            return self._await(h, prior)
        except BootstrapError:
            if h.proc is not None and h.proc.poll() is None:
                try:
                    h.shutdown(timeout=self.graceful_timeout + 5.0)
                except BootstrapError:
                    h.proc.kill()
                    h.proc.wait()
            raise

    def _await(self, h: BootstrapHandle, prior: int) -> BootstrapProcessProxy:
        """Block until generation > *prior* with a live daemon, else BootstrapError."""
        deadline = time.monotonic() + self.spawn_timeout
        gen = h.wait_for_generation(prior + 1, timeout=self.spawn_timeout)
        while True:
            st = self._state()
            if st is not None and BootstrapProcessProxy._daemon_running(st):
                gen = self._gen(st)
                break
            if time.monotonic() >= deadline:
                raise BootstrapError(
                    f"daemon in {self.run_dir} not running within {self.spawn_timeout}s")
            time.sleep(0.05)
        logger.info("daemon up in %s at generation %d", self.run_dir, gen)
        return self._make_proxy(gen)

    def _kill_orphan(self, st: dict | None) -> None:
        """SIGTERM then SIGKILL the recorded daemon group if its procid lives."""
        if st is None:
            return
        d = st.get("daemon") or {}
        pid = d.get("pid")
        if not (isinstance(pid, int) and same_process(pid, d.get("start_jiffies"))):
            return
        logger.info("killing orphaned daemon group %s in %s", d.get("pgid"), self.run_dir)
        BootstrapProcessProxy._signal_group(st, signal.SIGTERM)
        deadline = time.monotonic() + self.graceful_timeout
        while time.monotonic() < deadline:
            if not same_process(pid, d.get("start_jiffies")):
                return
            time.sleep(0.05)
        BootstrapProcessProxy._signal_group(st, signal.SIGKILL)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and same_process(pid, d.get("start_jiffies")):
            time.sleep(0.05)

    # -- WorkerLifecycle overrides ------------------------------------------

    def kill(self, proc, graceful_timeout: float = 5.0) -> bool:
        """Stop a proxy's daemon via make-it-stop; plain Popens use the base kill."""
        if not isinstance(proc, BootstrapProcessProxy):
            return super().kill(proc, graceful_timeout)
        if proc.poll() is not None:
            return True
        try:
            proc.terminate()
            return True
        except BootstrapError as e:
            logger.warning("graceful stop failed in %s (%s); killing", self.run_dir, e)
            proc.kill()
            return False

    def reset(self) -> None:
        """CAS-stop the daemon if the bootstrap is alive (F15).

        Claims ``owner.lock`` first, so a Supervisor refused by a live
        foreign owner fails here, before it stops that owner's worker or its
        caller restores files over the owner's worker path.

        Raises:
            BootstrapError: a live foreign owner holds the lock.
        """
        if self.run_dir.is_dir():
            self.owner.claim_owner(self.run_dir)
        st = self._state()
        if st is None or not BootstrapProcessProxy._bootstrap_alive(st):
            return
        if BootstrapProcessProxy._daemon_running(st):
            logger.info("reset: stopping daemon in %s", self.run_dir)
            self._make_proxy(self._gen(st)).terminate()

    def rollback_and_restart(self, safe_path: Path, target_path: Path,
                             cmd: list[str], config: dict[str, str]) -> BootstrapProcessProxy:
        """Restore the safe version, stop any running daemon, then spawn."""
        logger.info("Rolling back to safe version: %s -> %s", safe_path, target_path)
        replace_path(safe_path, target_path)
        self.reset()
        return self.spawn(cmd, config)
