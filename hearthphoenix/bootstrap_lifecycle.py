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
import time
from pathlib import Path

from . import lockfile
from .bootstrap_handle import BootstrapError, BootstrapHandle
from .procid import same_process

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
        self.stop_timeout = float(stop_timeout)
        self.poll_interval = float(poll_interval)
        self.resend_interval = float(resend_interval)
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
