"""Bootstrap subreaper — immortal parent for self-restartable daemons.

Implements design/bootstrap-subreaper-design.md: a trivial, immortal
process that spawns the real daemon, relays commands via a named pipe,
and reaps orphaned descendants using ``PR_SET_CHILD_SUBREAPER`` so the
daemon can be killed and replaced without collapsing its process tree.

Run as: ``python -m hearthphoenix.bootstrap [--fifo PATH] [--state PATH] -- CMD...``
(a missing path defaults to a private run dir, with a WARNING; spec 5.2.18)

Commands (newline-delimited UTF-8 JSON objects, each line < 4096 bytes,
written to the FIFO; every command takes optional ``expect_generation``
and is a logged no-op when it differs from the current generation):
    {"cmd": "restart"}  running: group-kill then spawn; held-dead/stopped: spawn
    {"cmd": "stop"}     running: group-kill, record stopped; otherwise no-op
    {"cmd": "spawn", "argv": [...]?}
                        running: warn, no-op; held-dead/stopped: spawn (a
                        given argv replaces the stored daemon argv)
    {"cmd": "exit"}     group-kill the daemon if any, record stopped, and
                        exit the bootstrap with code 0
Malformed or oversized lines are discarded with a warning. SIGTERM/SIGINT
to the bootstrap act like ``exit``.

In ``auto`` mode an unrequested daemon death (not a commanded cycle) is
respawned after ``min(0.5 * 2**k, 30.0)`` s, where ``k`` counts consecutive
quick deaths (lifetime < 10.0 s) including this one; a non-quick death
resets ``k`` to 0. While waiting, status is ``backoff`` with ``respawn_at``
set and FIFO commands are still served.

Every daemon death record (``last_exit``, mirrored by ``held_exit``) carries
``cause``: ``"commanded"`` when the bootstrap killed the daemon because of a
FIFO command or SIGTERM/SIGINT, else ``"died"``. A standalone auto-mode
bootstrap stops spinning at the 30 s cap: after 10 consecutive quick deaths,
or 3 consecutive exits with code 126/127, the backoff delay becomes
``--reprobe-interval`` seconds (default 600.0) until a run survives the
quick-death threshold; both switches are logged.

The daemon environment is fixed at launch: the launch env plus
``HEARTH_PHOENIX_BOOTSTRAP_FIFO`` and ``HEARTH_PHOENIX_BOOTSTRAP_STATE``;
the daemon runs with stdin on /dev/null.
"""

from __future__ import annotations

import argparse
import ctypes
import errno
import hashlib
import json
import logging
import math
import os
import select
import signal
import sys
import time
from pathlib import Path

from .defaults import default_run_dir, number_setting
from .procid import proc_start_jiffies

logger = logging.getLogger(__name__)

PR_SET_CHILD_SUBREAPER = 36
PR_GET_CHILD_SUBREAPER = 37

#: Maximum number of reaped pids kept in the state file (most recent wins).
REAPED_CAP = 100

STATUSES = ("running", "held-dead", "stopped", "backoff")
RESPAWN_MODES = ("auto", "hold")

#: POSIX PIPE_BUF: every FIFO command line must be shorter than this.
PIPE_BUF = 4096
FIFO_ENV = "HEARTH_PHOENIX_BOOTSTRAP_FIFO"
STATE_ENV = "HEARTH_PHOENIX_BOOTSTRAP_STATE"
FIFO_COMMANDS = ("restart", "stop", "spawn", "exit")

#: A daemon that lived less than this (monotonic seconds) died quickly.
QUICK_DEATH_S = 10.0
BACKOFF_BASE_S = 0.5
BACKOFF_CAP_S = 30.0
#: Long-interval reprobe (spec 5.2.17): default interval and entry counts.
REPROBE_INTERVAL_S = 600.0
REPROBE_AFTER_QUICK_DEATHS = 10
REPROBE_AFTER_NOT_FOUND = 3
#: Exit codes meaning the command could not be found or executed.
NOT_FOUND_CODES = (126, 127)
CAUSES = ("died", "commanded")
#: Default SIGTERM grace before SIGKILL, seconds.
GRACEFUL_TIMEOUT_S = 30.0
#: File names used when --fifo / --state are not given (spec 5.2.18).
DEFAULT_FIFO_NAME = "cmd.fifo"
DEFAULT_STATE_NAME = "state.json"


def backoff_delay(k: int) -> float:
    """Respawn delay after *k* consecutive quick deaths: min(0.5*2**k, 30.0)."""
    if k < 0:
        raise ValueError(f"k must be >= 0: {k!r}")
    return min(BACKOFF_BASE_S * 2 ** min(k, 64), BACKOFF_CAP_S)


def reprobe_interval_setting(value) -> float:
    """Validate a reprobe interval (spec 5.2.18: never raises).

    None means the default silently. Anything that is not a finite number
    greater than 0 (strings are parsed as floats) logs one WARNING naming
    the setting and the default used instead.
    """
    if value is None:
        return REPROBE_INTERVAL_S
    try:
        if isinstance(value, bool):
            raise TypeError("bool")
        v = float(value)
    except (TypeError, ValueError):
        v = None
    if v is None or not math.isfinite(v) or v <= 0:
        logger.warning("reprobe_interval %r is not a positive finite number; "
                       "using default %.1f", value, REPROBE_INTERVAL_S)
        return REPROBE_INTERVAL_S
    return v


def respawn_setting(value) -> str:
    """Validate a respawn mode (spec 5.2.18: never raises).

    None means ``auto`` silently; any other value outside
    :data:`RESPAWN_MODES` logs one WARNING naming it and uses ``auto``.
    """
    if value is None:
        return "auto"
    if value not in RESPAWN_MODES:
        logger.warning("respawn %r is not one of %s; using 'auto'", value, RESPAWN_MODES)
        return "auto"
    return value


def default_control_paths(daemon_cmd: list[str], fifo: Path | None,
                          state: Path | None) -> tuple[Path, Path]:
    """Fill in a missing ``--fifo`` or ``--state`` (spec 5.2.18, F17).

    A missing path is placed beside the given one (``cmd.fifo`` or
    ``state.json`` in its directory); with neither given both go in the
    private run dir ``${XDG_RUNTIME_DIR:-/tmp}/hearthphoenix-<uid>/<basename
    of the daemon argv[0]>-<pid>/`` (0700). Each defaulted path logs one
    WARNING naming the flag and the path chosen.
    """
    if fifo is not None and state is not None:
        return fifo, state
    given = fifo if fifo is not None else state
    if given is not None and given.name not in (DEFAULT_FIFO_NAME, DEFAULT_STATE_NAME):
        run_dir = given.absolute().parent
    else:
        name = os.path.basename(daemon_cmd[0]) if daemon_cmd else "daemon"
        run_dir = default_run_dir(name)
    if fifo is None:
        fifo = run_dir / DEFAULT_FIFO_NAME
        logger.warning("--fifo not given; using %s", fifo)
    if state is None:
        state = run_dir / DEFAULT_STATE_NAME
        logger.warning("--state not given; using %s", state)
    return fifo, state


def env_hash(env: dict[str, str]) -> str:
    """Return the sha256 hex of *env* serialized as sorted-key JSON."""
    blob = json.dumps(dict(env), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()


def read_state(state_path: Path) -> dict | None:
    """Read a bootstrap state file; missing or corrupt reads as None.

    Never raises: a missing, unreadable or unparseable file (or one whose
    top level is not an object) is logged as a warning and reported absent.
    """
    try:
        data = json.loads(Path(state_path).read_text())
    except FileNotFoundError:
        logger.warning("state file absent: %s", state_path)
        return None
    except (OSError, ValueError) as e:
        logger.warning("state file unreadable %s: %s", state_path, e)
        return None
    if not isinstance(data, dict):
        logger.warning("state file not an object: %s", state_path)
        return None
    return data


def prior_generation(state: dict | None) -> int:
    """Return the service generation recorded in *state* (0 if none)."""
    if not state:
        return 0
    gens = [state.get("generation")]
    daemon = state.get("daemon")
    if isinstance(daemon, dict):
        gens.append(daemon.get("generation"))
    vals = [g for g in gens if isinstance(g, int) and not isinstance(g, bool)
            and g >= 0]
    return max(vals, default=0)


def set_child_subreaper() -> bool:
    """Mark this process as a child subreaper. Returns True on success."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) != 0:
            return False
        flag = ctypes.c_int(0)
        libc.prctl(PR_GET_CHILD_SUBREAPER, ctypes.byref(flag), 0, 0, 0)
        return flag.value == 1
    except (OSError, AttributeError):
        return False


class Bootstrap:
    """Immortal parent: spawn daemon, relay commands, reap descendants."""

    def __init__(self, daemon_cmd: list[str], fifo_path: Path, state_path: Path,
                 graceful_timeout: float = 30.0, respawn: str = "auto",
                 config_hash: str | None = None,
                 launch_env: dict[str, str] | None = None,
                 clock=time.monotonic,
                 reprobe_interval: float | None = None) -> None:
        respawn = respawn_setting(respawn)
        self.daemon_cmd = list(daemon_cmd)
        self.fifo_path = Path(fifo_path)
        self.state_path = Path(state_path)
        self.graceful_timeout = number_setting(
            "graceful_timeout", graceful_timeout, GRACEFUL_TIMEOUT_S, minimum=0.0)
        self.respawn = respawn
        self.config_hash = config_hash
        self.launch_env = dict(os.environ if launch_env is None else launch_env)
        self.launch_env_hash = env_hash(self.launch_env)
        # Fixed daemon env: reused unchanged by every respawn.
        self.daemon_env = dict(self.launch_env)
        self.daemon_env[FIFO_ENV] = str(self.fifo_path.absolute())
        self.daemon_env[STATE_ENV] = str(self.state_path.absolute())
        self.daemon_pid: int | None = None
        self.daemon: dict | None = None
        self.status = "stopped"
        self.last_exit: dict | None = None
        self.respawn_at: float | None = None
        self.reaped: list[int] = []
        # Generation is service-scoped: continue from any prior state file.
        prior = read_state(self.state_path) if self.state_path.exists() else None
        self.generation = prior_generation(prior)
        if prior:
            if isinstance(prior.get("daemon"), dict):
                self.daemon = dict(prior["daemon"])
            if isinstance(prior.get("last_exit"), dict):
                self.last_exit = dict(prior["last_exit"])
            rp = prior.get("reaped")
            if isinstance(rp, list):
                self.reaped = [p for p in rp if isinstance(p, int)][-REAPED_CAP:]
        self._stopping = False
        self._clock = clock
        self._spawned_mono: float | None = None
        self._quick_deaths = 0
        self.reprobe_interval = reprobe_interval_setting(reprobe_interval)
        self._not_found = 0        # consecutive exits with code 126/127
        self._reprobing = False    # backoff delay is the reprobe interval
        self._commanding = False   # deaths recorded now are "commanded"
        self._respawn_due: float | None = None
        self._live_pgid: int | None = None
        self._new_session = False
        self._sig_r, self._sig_w = os.pipe()
        for fd in (self._sig_r, self._sig_w):
            os.set_blocking(fd, False)
            os.set_inheritable(fd, False)

    # -- state ----------------------------------------------------------

    @property
    def restarts(self) -> int:
        """Back-compat counter: always ``generation - 1`` (0 before spawn)."""
        return max(self.generation - 1, 0)

    def state_dict(self) -> dict:
        """Return the v0.3.0 (spec 5.2.1) state-file payload."""
        if self.status not in STATUSES:
            raise ValueError(f"invalid status: {self.status!r}")
        held = self.status == "held-dead"
        return {
            "bootstrap_pid": os.getpid(),
            "status": self.status,
            "daemon": dict(self.daemon) if self.daemon else None,
            "generation": self.generation,
            "respawn": self.respawn,
            "restarts": self.restarts,
            "argv": list(self.daemon_cmd),
            "config_hash": self.config_hash,
            "reaped": self.reaped[-REAPED_CAP:],
            "last_exit": dict(self.last_exit) if self.last_exit else None,
            "held_exit": (dict(self.last_exit)
                          if held and self.last_exit else None),
            "respawn_at": self.respawn_at if self.status == "backoff" else None,
            "launch_env_hash": self.launch_env_hash,
        }

    def _write_state(self) -> None:
        """Atomically write the state file (temp file + rename, same dir)."""
        data = json.dumps(self.state_dict())
        tmp = self.state_path.with_name(
            f".{self.state_path.name}.{os.getpid()}.tmp")
        try:
            with open(tmp, "w") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.rename(tmp, self.state_path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

    def _add_reaped(self, pid: int) -> None:
        self.reaped.append(pid)
        del self.reaped[:-REAPED_CAP]

    def _record_exit(self, wstatus: int | None) -> None:
        """Record the current daemon's death into ``last_exit``."""
        code = sig = None
        if wstatus is not None:
            if os.WIFSIGNALED(wstatus):
                sig = os.WTERMSIG(wstatus)
            elif os.WIFEXITED(wstatus):
                code = os.WEXITSTATUS(wstatus)
        self.last_exit = {"code": code, "signal": sig, "at": time.time(),
                          "generation": self.generation,
                          "cause": ("commanded" if self._commanding
                                    else "died")}

    # -- process management ---------------------------------------------

    def _fork_exec(self, argv: list[str]) -> int:
        """Fork+exec *argv*; in a new session when ``_new_session`` is set.

        The daemon (``_new_session`` set) execs with exactly the fixed
        ``daemon_env`` and stdin on /dev/null.
        """
        new_session = self._new_session
        env = self.daemon_env if new_session else None
        pid = os.fork()
        if pid == 0:  # child
            try:
                if new_session:
                    os.setsid()
                if env is not None:
                    devnull = os.open(os.devnull, os.O_RDONLY)
                    os.dup2(devnull, 0)
                    if devnull != 0:
                        os.close(devnull)
                    os.execvpe(argv[0], argv, env)
                os.execvp(argv[0], argv)
            except OSError:
                os._exit(127)
        return pid

    def _spawn_daemon(self) -> None:
        self._new_session = True
        try:
            self.daemon_pid = self._fork_exec(self.daemon_cmd)
        finally:
            self._new_session = False
        self.generation += 1
        # The child calls setsid(), so its pgid equals its pid; recording the
        # pid avoids racing the child before setsid() runs.
        pgid = self.daemon_pid
        self._live_pgid = pgid
        self.daemon = {"pid": self.daemon_pid, "pgid": pgid,
                       "start_jiffies": proc_start_jiffies(self.daemon_pid),
                       "generation": self.generation}
        self._spawned_mono = self._clock()
        self.status = "running"
        self.respawn_at = None
        self._respawn_due = None
        logger.info("daemon spawned: pid=%d generation=%d",
                    self.daemon_pid, self.generation)
        self._write_state()

    def _group_alive(self, pgid: int) -> bool:
        """Return True while any process (zombies excluded once reaped) is in *pgid*."""
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True

    def _reap_nohang(self) -> None:
        """Reap every exited child without blocking; track the daemon's exit."""
        while True:
            try:
                pid, wst = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                return
            if pid == 0:
                return
            self._add_reaped(pid)
            if pid == self.daemon_pid:
                self.daemon_pid = None
                self._record_exit(wst)

    def kill_group(self, pgid: int | None) -> None:
        """Group-kill *pgid*: SIGTERM group, wait ``graceful_timeout``, SIGKILL group.

        A group that is already gone (``ProcessLookupError``) is not an
        error. Returns once no member of the group survives (all reaped,
        since the bootstrap is the subreaper for orphaned grandchildren).
        """
        if pgid is None or pgid <= 1 or pgid == os.getpgrp():
            return
        had_daemon = self.daemon_pid is not None
        for sig, wait in ((signal.SIGTERM, self.graceful_timeout),
                          (signal.SIGKILL, 5.0)):
            try:
                os.killpg(pgid, sig)
            except ProcessLookupError:
                pass
            deadline = time.monotonic() + wait
            while True:
                self._reap_nohang()
                if not self._group_alive(pgid):
                    break
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.02)
            if not self._group_alive(pgid):
                break
        self._reap_nohang()
        if had_daemon and self.daemon_pid is not None:
            # Not our child any more or never reaped: forget it.
            self.daemon_pid = None
            self._record_exit(None)

    def _daemon_pgid(self) -> int | None:
        """pgid of the daemon tree this bootstrap spawned (None if none yet)."""
        return self._live_pgid

    def _kill_daemon(self) -> None:
        """Group-kill the current daemon's process tree."""
        if self._live_pgid is None:
            return
        self.kill_group(self._daemon_pgid())

    def _commanded_kill(self) -> None:
        """Group-kill the daemon for a FIFO command or SIGTERM/SIGINT.

        A death that already happened before this kill is reaped first and
        recorded ``died``; the death this kill causes is ``commanded``.
        Only the daemon pid is polled here, never other children.
        """
        if self.daemon_pid is not None:
            try:
                pid, wst = os.waitpid(self.daemon_pid, os.WNOHANG)
            except ChildProcessError:
                pid = 0
            if pid:
                self._add_reaped(pid)
                self.daemon_pid = None
                self._record_exit(wst)
        self._commanding = True
        try:
            self._kill_daemon()
        finally:
            self._commanding = False

    def _reap(self) -> None:
        """Reap all exited children; respawn the daemon if it died on us."""
        while True:
            try:
                pid, wstatus = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                return
            if pid == 0:
                return
            self._add_reaped(pid)
            if pid == self.daemon_pid:
                self.daemon_pid = None
                self._record_exit(wstatus)
                # Leftover grandchildren of the dead daemon die with it.
                self.kill_group(self._daemon_pgid())
                if self._stopping:
                    self.status = "stopped"
                elif self.respawn == "hold":
                    logger.warning("daemon died; holding (respawn=hold)")
                    self.status = "held-dead"
                else:
                    self._schedule_respawn()
            self._write_state()

    def _schedule_respawn(self) -> float:
        """Enter ``backoff`` after an unrequested death; return the delay."""
        lifetime = (self._clock() - self._spawned_mono
                    if self._spawned_mono is not None else 0.0)
        if lifetime < QUICK_DEATH_S:
            self._quick_deaths += 1
        else:
            self._reset_reprobe(lifetime)
        code = (self.last_exit or {}).get("code")
        self._not_found = self._not_found + 1 if code in NOT_FOUND_CODES else 0
        if not self._reprobing and (
                self._quick_deaths >= REPROBE_AFTER_QUICK_DEATHS
                or self._not_found >= REPROBE_AFTER_NOT_FOUND):
            self._reprobing = True
            logger.warning(
                "reprobe: %d consecutive quick deaths, %d consecutive "
                "not-found exits; backoff interval is now the reprobe "
                "interval %.1fs until a run survives %.1fs",
                self._quick_deaths, self._not_found, self.reprobe_interval,
                QUICK_DEATH_S)
        delay = (self.reprobe_interval if self._reprobing
                 else backoff_delay(self._quick_deaths))
        self._respawn_due = self._clock() + delay
        self.respawn_at = time.time() + delay
        self.status = "backoff"
        logger.warning("daemon died after %.2fs; respawning in %.2fs (k=%d)",
                       lifetime, delay, self._quick_deaths)
        self._write_state()
        return delay

    def _reset_reprobe(self, lifetime: float) -> None:
        """A run survived the quick-death threshold: normal schedule again."""
        if self._reprobing:
            logger.warning("reprobe: run survived %.2fs; normal backoff "
                           "schedule restored", lifetime)
        self._reprobing = False
        self._quick_deaths = 0
        self._not_found = 0

    def _check_survival(self) -> None:
        """Reset the backoff state once the running daemon passes quick_death."""
        if (self.status == "running" and self._spawned_mono is not None
                and (self._reprobing or self._quick_deaths or self._not_found)):
            lifetime = self._clock() - self._spawned_mono
            if lifetime >= QUICK_DEATH_S:
                self._reset_reprobe(lifetime)

    def _select_timeout(self) -> float:
        """Loop wait: 1.0 s, or less when a backoff respawn falls due sooner."""
        if self.status == "backoff" and self._respawn_due is not None:
            return max(0.0, min(1.0, self._respawn_due - self._clock()))
        return 1.0

    def _maybe_respawn(self) -> None:
        """Spawn the daemon once a scheduled backoff respawn is due."""
        if (self.status == "backoff" and self._respawn_due is not None
                and self._clock() >= self._respawn_due):
            self._spawn_daemon()

    # -- command handling ------------------------------------------------

    def _running(self) -> bool:
        return self.status == "running" and self.daemon_pid is not None

    def _handle(self, raw: bytes | str) -> None:
        """Apply one FIFO line per the command x state matrix.

        Malformed lines (not UTF-8, not JSON, not an object, unknown
        command, bad fields) and lines of PIPE_BUF bytes or more are
        discarded with a warning; nothing here raises.
        """
        if isinstance(raw, str):
            raw = raw.encode("utf-8", "surrogateescape")
        # The limit counts the terminating newline, which _feed strips.
        if len(raw) + (0 if raw.endswith(b"\n") else 1) >= PIPE_BUF:
            logger.warning("discarding oversized FIFO line (%d bytes)", len(raw))
            return
        try:
            msg = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            logger.warning("discarding malformed FIFO line: %r", raw[:200])
            return
        if not isinstance(msg, dict):
            logger.warning("discarding non-object FIFO line: %r", raw[:200])
            return
        cmd = msg.get("cmd")
        if cmd not in FIFO_COMMANDS:
            logger.warning("discarding unknown FIFO command: %r", cmd)
            return
        expect = msg.get("expect_generation")
        if expect is not None:
            if not isinstance(expect, int) or isinstance(expect, bool):
                logger.warning("discarding %s: bad expect_generation %r",
                               cmd, expect)
                return
            if expect != self.generation:
                logger.info("%s ignored: expect_generation %d != current %d",
                            cmd, expect, self.generation)
                return
        argv = msg.get("argv")
        if cmd == "spawn" and argv is not None and not (
                isinstance(argv, list) and argv
                and all(isinstance(a, str) for a in argv)):
            logger.warning("discarding spawn: argv must be a non-empty list "
                           "of strings: %r", argv)
            return
        if cmd == "restart":
            if self._running():
                self._commanded_kill()
            self._spawn_daemon()
        elif cmd == "exit":
            self._commanded_kill()
            self._respawn_due = None
            self.status = "stopped"
            self._stopping = True
            self._write_state()
        elif cmd == "stop":
            if self.status == "backoff":
                self._respawn_due = None
                self.status = "stopped"
                self._write_state()
                return
            if not self._running():
                logger.info("stop ignored: daemon not running (%s)", self.status)
                return
            self._commanded_kill()
            self.status = "stopped"
            self._write_state()
        else:  # spawn
            if self._running():
                logger.warning("spawn ignored: daemon already running")
                return
            if argv is not None:
                self.daemon_cmd = list(argv)
            self._spawn_daemon()

    def _feed(self, buf: bytes, data: bytes, discarding: bool
              ) -> tuple[bytes, bool]:
        """Split FIFO bytes into lines; drop any line reaching PIPE_BUF."""
        buf += data
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            if discarding:
                discarding = False
                logger.warning("discarded tail of oversized FIFO line")
                continue
            if line.strip():
                try:
                    self._handle(line)
                except Exception:  # never escape run()
                    logger.exception("FIFO command failed: %r", line[:200])
        # An unterminated buffer of PIPE_BUF - 1 bytes is already too long:
        # with its newline the line would reach PIPE_BUF.
        if len(buf) >= PIPE_BUF - 1:
            logger.warning("discarding oversized FIFO line (>= %d bytes)",
                           PIPE_BUF)
            buf, discarding = b"", True
        return buf, discarding

    # -- main loop --------------------------------------------------------

    def _make_dirs(self) -> None:
        """Create missing run/service dirs for the FIFO and state file as 0700."""
        for d in {self.fifo_path.parent, self.state_path.parent}:
            missing = []
            cur = d
            while not cur.exists():
                missing.append(cur)
                cur = cur.parent
            for m in reversed(missing):
                try:
                    os.mkdir(m, 0o700)
                except FileExistsError:
                    continue
                os.chmod(m, 0o700)

    def run(self) -> None:
        self._make_dirs()
        set_child_subreaper()
        signal.signal(signal.SIGCHLD, lambda s, f: os.write(self._sig_w, b"c"))
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda s, f: setattr(self, "_stopping", True))
        if not self.fifo_path.exists():
            os.mkfifo(self.fifo_path)
        # O_RDWR keeps the FIFO open even with no writers (no EOF spin).
        fifo_fd = os.open(self.fifo_path, os.O_RDWR | os.O_NONBLOCK)
        os.set_inheritable(fifo_fd, False)
        self._spawn_daemon()
        buf = b""
        discarding = False
        while not self._stopping:
            try:
                ready, _, _ = select.select([fifo_fd, self._sig_r], [], [],
                                            self._select_timeout())
            except InterruptedError:
                ready = []
            for fd in ready:
                try:
                    data = os.read(fd, 4096)
                except OSError as e:
                    if e.errno != errno.EAGAIN:
                        raise
                    continue
                if fd == self._sig_r:
                    self._reap()
                else:
                    buf, discarding = self._feed(buf, data, discarding)
                if self._stopping:
                    break
            if self._stopping:
                break
            self._reap()
            self._check_survival()
            self._maybe_respawn()
        self._commanded_kill()
        self.status = "stopped"
        self._write_state()
        os.close(fifo_fd)


def main(argv: list[str] | None = None) -> int:
    """Run a bootstrap from the command line; returns the exit code.

    Missing ``--fifo``/``--state`` and unusable ``--graceful-timeout`` or
    ``--respawn`` values never stop it (spec 5.2.18): each logs one WARNING
    naming the flag and the value used. Only a missing daemon command is a
    usage error.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fifo", default=None, type=Path,
                        help="control FIFO (default: cmd.fifo in a private run dir)")
    parser.add_argument("--state", default=None, type=Path,
                        help="state file (default: state.json in a private run dir)")
    parser.add_argument("--graceful-timeout", default=None,
                        help=f"seconds of SIGTERM grace (default {GRACEFUL_TIMEOUT_S})")
    parser.add_argument("--respawn", default=None,
                        help=f"one of {', '.join(RESPAWN_MODES)} (default auto)")
    parser.add_argument("--config-hash", default=None)
    parser.add_argument("--reprobe-interval", default=None,
                        help="seconds between respawn tries after 10 quick "
                             "deaths or 3 exits 126/127 (default 600.0)")
    parser.add_argument("cmd", nargs="+", help="daemon command")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    fifo, state = default_control_paths(args.cmd, args.fifo, args.state)
    Bootstrap(args.cmd, fifo, state, args.graceful_timeout,
              respawn=args.respawn, config_hash=args.config_hash,
              reprobe_interval=args.reprobe_interval).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
