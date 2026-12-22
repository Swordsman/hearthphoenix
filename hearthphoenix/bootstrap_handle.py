"""Supervisor-side client for a bootstrap subreaper (bootstrap.py).

The fleet layer tracks bootstraps, not daemons — the bootstrap is the
stable identity (see design/bootstrap-subreaper-design.md). This module
gives the supervisor a typed handle over the bootstrap's FIFO command
channel and JSON state file:

    handle = BootstrapHandle.launch(["python", "my_daemon.py"], run_dir)
    pid = handle.wait_for_daemon(timeout=10)
    handle.restart()          # cycle the daemon; tree survives
    handle.stop()             # stop daemon, bootstrap stays (stopped)
    handle.spawn()            # start the daemon again
    handle.shutdown()         # stop daemon, bootstrap exits
"""

from __future__ import annotations

import errno
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path

from .procid import same_process

logger = logging.getLogger(__name__)


class BootstrapError(RuntimeError):
    """The bootstrap process is gone or refusing commands."""


class BootstrapHandle:
    """Client for one bootstrap subreaper instance."""

    def __init__(self, fifo_path: Path, state_path: Path,
                 proc: subprocess.Popen | None = None) -> None:
        self.fifo_path = Path(fifo_path)
        self.state_path = Path(state_path)
        self.proc = proc  # set when this handle launched the bootstrap
        # Environment given at launch (None for attached handles; read
        # launch_env_hash() for the bootstrap's own record).
        self.launch_env: dict[str, str] | None = None

    # -- lifecycle -------------------------------------------------------

    @classmethod
    def launch(cls, daemon_cmd: list[str], run_dir: Path,
               graceful_timeout: float = 30.0, respawn: str = "auto",
               env: dict[str, str] | None = None,
               cwd: str | Path | None = None,
               config_hash: str | None = None,
               reprobe_interval: float | None = None) -> "BootstrapHandle":
        """Start a bootstrap subreaper for *daemon_cmd*.

        *run_dir* holds the control FIFO and state file; one directory
        per managed service. *respawn* (``"auto"`` or ``"hold"``) and
        *config_hash* are forwarded to the bootstrap CLI. *env* is the
        complete launch environment (default: the caller's), fixed for
        every respawn; its sha256 is recorded as ``launch_env_hash``.
        *cwd* is the bootstrap's (and daemon's) working directory
        (default: the caller's). *reprobe_interval*, when set, is
        forwarded as ``--reprobe-interval`` (the bootstrap validates it and
        falls back to its default 600.0 with a warning).
        """
        if respawn not in ("auto", "hold"):  # spec 5.2.18: warn, never raise
            logger.warning("BootstrapHandle.launch respawn=%r is not 'auto' or "
                           "'hold'; using 'auto'", respawn)
            respawn = "auto"
        run_dir = Path(run_dir)
        run_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        fifo = run_dir / "control.fifo"
        state = run_dir / "state.json"
        argv = [sys.executable, "-m", "hearthphoenix.bootstrap",
                "--fifo", str(fifo.absolute()),
                "--state", str(state.absolute()),
                "--graceful-timeout", str(graceful_timeout),
                "--respawn", respawn]
        if config_hash is not None:
            argv += ["--config-hash", str(config_hash)]
        if reprobe_interval is not None:
            argv += ["--reprobe-interval", str(reprobe_interval)]
        argv += ["--", *daemon_cmd]
        launch_env = dict(os.environ if env is None else env)
        # Detach: the bootstrap (and its daemon) must not hold the
        # launcher's stdio pipes or die with the launcher's session.
        with open(run_dir / "bootstrap.log", "ab") as log:
            proc = subprocess.Popen(
                argv, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                start_new_session=True, env=launch_env,
                cwd=None if cwd is None else str(cwd),
            )
        h = cls(fifo, state, proc)
        h.launch_env = launch_env
        return h

    @classmethod
    def attach(cls, run_dir: Path) -> "BootstrapHandle":
        """Attach to an already-running bootstrap by its run directory."""
        run_dir = Path(run_dir)
        return cls(run_dir / "control.fifo", run_dir / "state.json")

    # -- state -----------------------------------------------------------

    def state(self) -> dict:
        """Latest bootstrap state (raises if never written)."""
        try:
            return json.loads(self.state_path.read_text())
        except FileNotFoundError:
            raise BootstrapError(f"no state file at {self.state_path}") from None

    @property
    def daemon_pid(self) -> int | None:
        try:
            return (self.state().get("daemon") or {}).get("pid")
        except BootstrapError:
            return None

    def bootstrap_alive(self) -> bool:
        if self.proc is not None:
            return self.proc.poll() is None
        try:
            pid = self.state().get("bootstrap_pid")
        except BootstrapError:
            return False
        if not pid:
            return False
        return same_process(pid, None)

    def daemon_alive(self) -> bool:
        """Liveness with PID-reuse detection: the pid must exist AND match
        the start-time identity the bootstrap recorded at spawn."""
        try:
            st = self.state()
        except BootstrapError:
            return False
        d = st.get("daemon") or {}
        pid = d.get("pid")
        if not pid:
            return False
        return same_process(pid, d.get("start_jiffies"))

    def wait_for_daemon(self, timeout: float = 10.0,
                        exclude_pid: int | None = None) -> int:
        """Block until a daemon pid (different from *exclude_pid*) appears."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            pid = self.daemon_pid
            if pid and pid != exclude_pid:
                return pid
            time.sleep(0.05)
        raise BootstrapError(f"daemon not up within {timeout}s")

    def generation(self) -> int:
        """Current on-disk generation (0 when absent or before first spawn)."""
        try:
            g = self.state().get("generation", 0)
        except (BootstrapError, ValueError):
            return 0
        return g if isinstance(g, int) else 0

    def launch_env_hash(self) -> str | None:
        """sha256 hex of the bootstrap's recorded launch env, or None."""
        try:
            return self.state().get("launch_env_hash")
        except (BootstrapError, ValueError):
            return None

    @staticmethod
    def env_hash(env: dict[str, str]) -> str:
        """Hash *env* the way the bootstrap records ``launch_env_hash``."""
        from .bootstrap import env_hash
        return env_hash(env)

    def config_hash(self) -> str | None:
        """The config_hash tag recorded at launch, or None."""
        try:
            return self.state().get("config_hash")
        except (BootstrapError, ValueError):
            return None

    def wait_for_generation(self, n: int, timeout: float = 10.0) -> int:
        """Block until the on-disk generation is >= *n*; return it.

        PID-reuse-proof successor waiting. Raises BootstrapError on timeout.
        """
        deadline = time.monotonic() + timeout
        while True:
            g = self.generation()
            if g >= n:
                return g
            if time.monotonic() >= deadline:
                raise BootstrapError(
                    f"wait_for_generation({n}) timed out after {timeout}s "
                    f"(generation {g})")
            time.sleep(0.05)

    def _wait_status(self, status: str, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while True:
            try:
                if self.state().get("status") == status:
                    return
            except (BootstrapError, ValueError):
                pass
            if time.monotonic() >= deadline:
                raise BootstrapError(
                    f"status {status!r} not reached within {timeout}s")
            time.sleep(0.05)

    def _wait_successor(self, prior: int, timeout: float) -> int | None:
        """Wait for generation > *prior* with a live daemon; return its pid."""
        self.wait_for_generation(prior + 1, timeout)
        st = self.state()
        return (st.get("daemon") or {}).get("pid")

    # -- commands --------------------------------------------------------

    def send(self, msg: dict) -> None:
        """Write one command to the bootstrap's FIFO.

        Raises ValueError when the encoded line, newline included, is not
        shorter than PIPE_BUF (4096 bytes): the bootstrap would discard it.
        """
        line = (json.dumps(msg) + "\n").encode()
        if len(line) >= 4096:
            raise ValueError(
                f"command line is {len(line)} bytes; must be under 4096")
        try:
            fd = os.open(self.fifo_path, os.O_WRONLY | os.O_NONBLOCK)
        except OSError as e:
            if e.errno in (errno.ENXIO, errno.ENOENT):
                raise BootstrapError("bootstrap is not listening") from e
            raise
        try:
            os.write(fd, line)
        finally:
            os.close(fd)

    @staticmethod
    def _cmd(cmd: str, expect_generation: int | None) -> dict:
        msg: dict = {"cmd": cmd}
        if expect_generation is not None:
            msg["expect_generation"] = int(expect_generation)
        return msg

    def restart(self, wait: bool = True, timeout: float = 10.0,
                expect_generation: int | None = None) -> int | None:
        """Cycle the daemon (CAS-guarded when *expect_generation* is set).

        Returns the new daemon pid when *wait* is True; None when not
        waiting or when the CAS guard made the command a no-op.
        """
        prior = self.generation()
        self.send(self._cmd("restart", expect_generation))
        if not wait:
            return None
        if expect_generation is not None and expect_generation != prior:
            return None  # stale guard: bootstrap no-ops
        return self._wait_successor(prior, timeout)

    def spawn(self, argv: list[str] | None = None,
              expect_generation: int | None = None, wait: bool = True,
              timeout: float = 10.0) -> int | None:
        """Start the daemon if it is not running (FIFO ``spawn``).

        *argv*, when given and a daemon actually starts, replaces the
        stored daemon argv for every later respawn of this bootstrap. It
        does not survive the bootstrap's death: resurrection uses the
        ``meta.json`` ``daemon_cmd``. Returns the new daemon pid when
        waiting and a daemon started, else None.
        """
        prior = self.generation()
        try:
            status = self.state().get("status")
        except (BootstrapError, ValueError):
            status = None
        msg = self._cmd("spawn", expect_generation)
        if argv is not None:
            msg["argv"] = [str(a) for a in argv]
        self.send(msg)
        if not wait:
            return None
        if status == "running" or (expect_generation is not None
                                   and expect_generation != prior):
            return None  # no-op per command matrix
        try:
            return self._wait_successor(prior, timeout)
        except BootstrapError:
            if self.state().get("status") == "running" and \
                    self.generation() == prior:
                return None  # a daemon was already running
            raise

    def stop(self, expect_generation: int | None = None, wait: bool = True,
             timeout: float = 15.0) -> None:
        """Stop the daemon; the bootstrap stays alive (status ``stopped``).

        Raises BootstrapError if *wait* and the status is not ``stopped``
        within *timeout*.
        """
        self.send(self._cmd("stop", expect_generation))
        if wait:
            self._wait_status("stopped", timeout)

    def shutdown(self, wait: bool = True, timeout: float = 15.0) -> None:
        """Send ``exit``: stop the daemon and exit the bootstrap (code 0).

        Raises BootstrapError if *wait* and the bootstrap is still alive
        after *timeout*.
        """
        self.send({"cmd": "exit"})
        if not wait:
            return
        if self.proc is not None:
            try:
                self.proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                raise BootstrapError(
                    f"bootstrap did not exit within {timeout}s") from None
            return
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.bootstrap_alive():
                return
            time.sleep(0.05)
        raise BootstrapError(f"bootstrap did not exit within {timeout}s")
