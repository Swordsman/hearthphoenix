"""Fleet health loop: per-service health probes.

This module currently provides the declarative probe set used by the
fleet health loop (fleet spec 4.5). A probe spec comes from a service's
``meta.json`` ``health`` entry; ``run_probe`` evaluates it against the
service run dir and returns a :class:`~hearthphoenix.health.HealthResult`.

Probe types:

* ``{"type": "pid"}`` -- healthy iff the daemon is alive (procid-checked).
  The default when no spec is given.
* ``{"type": "heartbeat-file", "path": str, "max_age": float}`` -- healthy
  iff the file's mtime is within ``max_age`` seconds.
* ``{"type": "cmd", "argv": [str, ...], "timeout": float}`` -- healthy iff
  the command exits 0 within ``timeout``. Runs with cwd = the service dir
  and ``HEARTH_PHOENIX_BOOTSTRAP_STATE`` in its environment.

``meta.json`` (including cmd argv) is trusted input: it lives in the 0700
fleet root and probes run with the watch loop's privileges.
"""

from __future__ import annotations

import logging
import os
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

from .bootstrap_handle import BootstrapHandle
from .health import HealthResult, HealthStatus

logger = logging.getLogger(__name__)

PROBE_TYPES = ("pid", "heartbeat-file", "cmd")
DEFAULT_CMD_TIMEOUT = 10.0

Probe = Callable[[Path], HealthResult]


def _result(healthy: bool, message: str) -> HealthResult:
    status = HealthStatus.HEALTHY if healthy else HealthStatus.UNHEALTHY
    return HealthResult(status=status, message=message)


def probe_pid(service_dir: Path) -> HealthResult:
    """Healthy iff the service's daemon is alive (procid-checked)."""
    alive = BootstrapHandle.attach(Path(service_dir)).daemon_alive()
    return _result(alive, "daemon alive" if alive else "daemon not alive")


def probe_heartbeat_file(service_dir: Path, path: str, max_age: float) -> HealthResult:
    """Healthy iff *path* (relative paths resolve against the service dir)
    was modified within *max_age* seconds."""
    p = Path(path)
    if not p.is_absolute():
        p = Path(service_dir) / p
    try:
        age = time.time() - p.stat().st_mtime
    except OSError as e:
        return _result(False, f"heartbeat file {p} unreadable: {e}")
    if age <= max_age:
        return _result(True, f"heartbeat {age:.1f}s old")
    return _result(False, f"heartbeat {age:.1f}s old exceeds max_age {max_age}")


def probe_cmd(service_dir: Path, argv: list[str],
              timeout: float = DEFAULT_CMD_TIMEOUT) -> HealthResult:
    """Healthy iff *argv* exits 0 within *timeout* seconds.

    Runs with cwd = *service_dir* and ``HEARTH_PHOENIX_BOOTSTRAP_STATE``
    set to the service's state file path.
    """
    service_dir = Path(service_dir)
    env = dict(os.environ)
    env["HEARTH_PHOENIX_BOOTSTRAP_STATE"] = str(service_dir / "state.json")
    try:
        proc = subprocess.run(
            list(argv), cwd=service_dir, env=env, timeout=timeout,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return _result(False, f"probe {argv!r} timed out after {timeout}s")
    except OSError as e:
        return _result(False, f"probe {argv!r} failed to start: {e}")
    if proc.returncode == 0:
        return _result(True, "probe exited 0")
    return _result(False, f"probe exited {proc.returncode}")


def make_probe(spec: dict | None) -> Probe:
    """Validate *spec* and return a ``probe(service_dir) -> HealthResult``.

    ``None`` or an empty spec selects the default pid probe. Unknown types
    or malformed fields raise ValueError naming the offending value.
    """
    if not spec:
        return probe_pid
    if not isinstance(spec, dict):
        raise ValueError(f"health spec must be a dict, got {spec!r}")
    kind = spec.get("type", spec.get("kind"))
    if kind == "pid":
        return probe_pid
    if kind == "heartbeat-file":
        path = spec.get("path")
        max_age = spec.get("max_age")
        if not isinstance(path, str) or not path:
            raise ValueError(f"heartbeat-file probe needs a str path, got {path!r}")
        if isinstance(max_age, bool) or not isinstance(max_age, (int, float)) or max_age < 0:
            raise ValueError(f"heartbeat-file probe needs max_age >= 0, got {max_age!r}")
        return lambda d: probe_heartbeat_file(d, path, float(max_age))
    if kind == "cmd":
        argv = spec.get("argv")
        timeout = spec.get("timeout", DEFAULT_CMD_TIMEOUT)
        if (not isinstance(argv, list) or not argv
                or not all(isinstance(a, str) for a in argv)):
            raise ValueError(f"cmd probe needs a non-empty list of str argv, got {argv!r}")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            raise ValueError(f"cmd probe needs timeout > 0, got {timeout!r}")
        return lambda d: probe_cmd(d, argv, float(timeout))
    raise ValueError(f"unknown probe type {kind!r} (expected one of {PROBE_TYPES})")


def run_probe(spec: dict | None, service_dir: Path) -> HealthResult:
    """Evaluate *spec* against *service_dir* (see :func:`make_probe`)."""
    return make_probe(spec)(Path(service_dir))


# ---------------------------------------------------------------------------
# FleetHealthLoop core (fleet spec 4.5, spec_v1.0.0 5.2.1 / 5.2.14)
# ---------------------------------------------------------------------------

import json  # noqa: E402
import signal  # noqa: E402
import threading  # noqa: E402
import uuid  # noqa: E402
from dataclasses import dataclass  # noqa: E402
from typing import TYPE_CHECKING, Any  # noqa: E402

from . import lockfile  # noqa: E402
from .bootstrap_handle import BootstrapError  # noqa: E402
from .health import CrashLoopDetector, HealthCheck  # noqa: E402

if TYPE_CHECKING:
    from .fleet import FleetManager

WATCH_LOCK = "watch.lock"
HEALTH_FILE = "health.json"
META_FILE = "meta.json"
STATE_FILE = "state.json"

Check = HealthCheck | Callable[[], HealthResult]


class WatchLockError(RuntimeError):
    """Another live FleetHealthLoop holds this fleet root's watch.lock."""


def read_json_file(path: Path) -> dict | None:
    """Parse *path* as a JSON object; missing/corrupt reads as None + warning."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        logger.warning("%s unreadable (%s); treating as absent", path, exc)
        return None
    if not isinstance(data, dict):
        logger.warning("%s is not a JSON object; treating as absent", path)
        return None
    return data


def write_health(service_dir: Path, record: dict) -> None:
    """Atomically write *record* to ``service_dir/health.json``."""
    service_dir = Path(service_dir)
    path = service_dir / HEALTH_FILE
    tmp = service_dir / f".{HEALTH_FILE}.{uuid.uuid4().hex}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(record, fh, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.rename(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


_HEALTH_STATUSES = ("healthy", "unhealthy", "degraded")


def read_health(service_dir: Path) -> dict | None:
    """The service's health.json, or None (not watched) if absent/corrupt."""
    data = read_json_file(Path(service_dir) / HEALTH_FILE)
    if data is None:
        return None
    if data.get("status") not in _HEALTH_STATUSES:
        logger.warning("%s/%s has invalid status %r; treating as absent",
                       service_dir, HEALTH_FILE, data.get("status"))
        return None
    return data


@dataclass
class Observation:
    """What one tick observed for one service (reconcile-on-connect)."""

    name: str
    service_dir: Path
    meta: dict | None
    state: dict | None
    respawn: str | None
    generation: int
    bootstrap_alive: bool
    daemon_alive: bool
    source: str  # "programmatic" | "declarative" | "default"
    result: HealthResult


class FleetHealthLoop:
    """Watch every service of a :class:`FleetManager` and write health.json.

    ``run()`` blocks, ticking at most every *interval* seconds (a minimum:
    probes run sequentially, so slow probes stretch the tick). Each tick
    re-enumerates ``fleet.services()`` and re-reads each ``meta.json`` and
    ``state.json``. ``stop()`` (or SIGTERM/SIGINT in the main thread) ends
    ``run()`` cleanly. Only one loop per fleet root runs: ``watch.lock`` in
    the root is claimed with a per-instance token.
    """

    def __init__(self, fleet: FleetManager, interval: float = 10.0,
                 unhealthy_threshold: int = 3, grace: float = 30.0,
                 crash_threshold: int = 3, crash_window: float = 600.0) -> None:
        if isinstance(interval, bool) or not isinstance(interval, (int, float)) or interval <= 0:
            raise ValueError(f"interval must be a positive float, got {interval!r}")
        self.fleet = fleet
        self.interval = float(interval)
        self.unhealthy_threshold = unhealthy_threshold
        self.grace = float(grace)
        self.crash_threshold = crash_threshold
        self.crash_window = float(crash_window)
        self.token = lockfile.new_token()
        self._checks: dict[str, Check] = {}
        self._stop = threading.Event()
        self._failures: dict[str, int] = {}
        self._generations: dict[str, int] = {}
        self._grace_until: dict[str, float] = {}
        self._detectors: dict[str, CrashLoopDetector] = {}
        self._degraded: set[str] = set()
        self._caused: dict[str, int] = {}
        self.relaunched: dict[str, BootstrapHandle] = {}
        self._lock_held = False

    # -- configuration ----------------------------------------------------

    @property
    def lock_path(self) -> Path:
        return Path(self.fleet.root) / WATCH_LOCK

    def register(self, name: str, check: Check) -> None:
        """Programmatic check for *name*; overrides meta.json and default."""
        if not (isinstance(check, HealthCheck) or callable(check)):
            raise ValueError(f"check for {name!r} must be a HealthCheck or callable, got {check!r}")
        self._checks[name] = check

    def unregister(self, name: str) -> None:
        self._checks.pop(name, None)

    # -- lock -------------------------------------------------------------

    def acquire(self) -> None:
        """Claim watch.lock; raise WatchLockError if another loop holds it."""
        if not lockfile.claim(self.lock_path, lockfile.current_procid(), self.token):
            raise WatchLockError(f"another health loop holds {self.lock_path}")
        self._lock_held = True

    def release(self) -> None:
        if self._lock_held:
            lockfile.release(self.lock_path, self.token)
            self._lock_held = False

    # -- per-service evaluation ------------------------------------------

    def _select_check(self, name: str, service_dir: Path,
                      meta: dict | None) -> tuple[str, Callable[[], HealthResult]]:
        prog = self._checks.get(name)
        if prog is not None:
            fn = prog.check if isinstance(prog, HealthCheck) else prog
            return "programmatic", fn
        spec = meta.get("health") if meta else None
        if spec:
            try:
                probe = make_probe(spec)
            except ValueError as exc:
                logger.warning("service %s: invalid health spec (%s); using pid probe",
                               name, exc)
                return "default", lambda: probe_pid(service_dir)
            return "declarative", lambda: probe(service_dir)
        return "default", lambda: probe_pid(service_dir)

    def observe(self, name: str) -> Observation:
        """Read meta/state afresh and run *name*'s check (never raises)."""
        service_dir = Path(self.fleet.root) / name
        meta = read_json_file(service_dir / META_FILE)
        state = read_json_file(service_dir / STATE_FILE)
        gen = state.get("generation", 0) if state else 0
        if isinstance(gen, bool) or not isinstance(gen, int):
            gen = 0
        respawn = state.get("respawn") if state else None
        try:
            handle = BootstrapHandle.attach(service_dir)
            b_alive = handle.bootstrap_alive()
            d_alive = handle.daemon_alive()
        except Exception as exc:  # noqa: BLE001 - robust read
            logger.warning("service %s: liveness read failed: %s", name, exc)
            b_alive = d_alive = False
        source, fn = self._select_check(name, service_dir, meta)
        try:
            result = fn()
            if not isinstance(result, HealthResult):
                raise TypeError(f"check returned {result!r}, not HealthResult")
        except Exception as exc:  # noqa: BLE001 - a failing check is unhealthy
            logger.warning("service %s: %s check raised %s", name, source, exc)
            result = HealthResult(status=HealthStatus.UNHEALTHY,
                                  message=f"check raised: {exc}")
        return Observation(name, service_dir, meta, state, respawn, gen,
                           b_alive, d_alive, source, result)

    # -- policy (fleet spec 4.5, spec_v1.0.0 5.2.15 F14) -------------------

    def _detector(self, name: str) -> CrashLoopDetector:
        det = self._detectors.get(name)
        if det is None:
            det = CrashLoopDetector(threshold=self.crash_threshold,
                                    window_seconds=self.crash_window)
            self._detectors[name] = det
        return det

    def _rearm(self, name: str) -> None:
        self._degraded.discard(name)
        self._detector(name).reset()
        self._failures[name] = 0

    def _record_crashes(self, name: str, n: int) -> bool:
        """Count *n* crashes; True when the crash-loop threshold is reached."""
        looped = False
        for _ in range(max(n, 0)):
            looped = self._detector(name).record_crash() or looped
        return looped

    def _degrade(self, obs: Observation, expect_generation: int,
                 handle: BootstrapHandle | None = None) -> None:
        """Mark degraded and send a CAS-guarded FIFO stop (F14 c)."""
        name = obs.name
        self._degraded.add(name)
        logger.warning("service %s: crash loop; marking degraded", name)
        h = handle or BootstrapHandle(obs.service_dir / "control.fifo",
                                      obs.service_dir / STATE_FILE)
        try:
            h.stop(expect_generation=expect_generation, wait=False)
        except (BootstrapError, OSError) as exc:
            logger.warning("service %s: degraded stop not sent: %s", name, exc)

    def _restart(self, obs: Observation) -> None:
        name = obs.name
        try:
            BootstrapHandle(obs.service_dir / "control.fifo",
                            obs.service_dir / STATE_FILE).restart(
                wait=False, expect_generation=obs.generation)
        except (BootstrapError, OSError) as exc:
            logger.warning("service %s: restart not sent: %s", name, exc)
            return
        logger.info("service %s: restart issued (gen %d)", name, obs.generation)
        self._caused[name] = obs.generation + 1
        if self._record_crashes(name, 1):
            self._degrade(obs, obs.generation + 1)

    def _resurrect(self, obs: Observation) -> None:
        """Kill the orphaned daemon group and relaunch from meta.json."""
        name = obs.name
        meta = obs.meta or {}
        cmd = meta.get("daemon_cmd")
        if not isinstance(cmd, list) or not cmd:
            logger.warning("service %s: bootstrap dead, no resurrection record", name)
            return
        pgid = ((obs.state or {}).get("daemon") or {}).get("pgid")
        if isinstance(pgid, int) and not isinstance(pgid, bool) and pgid > 1 \
                and pgid != os.getpgrp():
            try:
                os.killpg(pgid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        env = meta.get("env")
        launch_env = {**os.environ, **env} if isinstance(env, dict) else None
        try:
            handle = BootstrapHandle.launch(
                [str(a) for a in cmd], obs.service_dir,
                graceful_timeout=float(meta.get("graceful_timeout", 30.0)),
                respawn=meta.get("respawn", "auto"), env=launch_env,
                cwd=meta.get("cwd"))
        except (BootstrapError, OSError, ValueError) as exc:
            logger.warning("service %s: resurrection failed: %s", name, exc)
            return
        logger.warning("service %s: bootstrap dead; relaunched from meta.json", name)
        self.relaunched[name] = handle
        self._caused[name] = obs.generation + 1
        if self._record_crashes(name, 1):
            self._degrade(obs, obs.generation + 1, handle)

    def _relaunch_pending(self, name: str) -> bool:
        h = self.relaunched.get(name)
        return h is not None and h.proc is not None and h.proc.poll() is None

    def handle(self, obs: Observation) -> dict:
        """Fold *obs* into counters, apply restart policy, write health.json.

        auto mode: ``unhealthy_threshold`` consecutive failures past grace
        -> CAS-guarded restart; dead bootstrap -> resurrection; both, plus
        unrequested generation increases, feed the crash-loop detector,
        which marks the service degraded and sends a CAS-guarded stop.
        hold mode is report-only. Returns the written record.
        """
        name = obs.name
        now = time.monotonic()
        gen = obs.generation
        prev = self._generations.get(name)
        if prev is None:
            # First observation: grace from birth; honor a persisted degraded.
            self._grace_until[name] = now + self.grace
            self._failures[name] = 0
            old = read_health(obs.service_dir)
            if old and old.get("status") == "degraded":
                if old.get("generation") == gen:
                    self._degraded.add(name)
        elif prev != gen:
            self._grace_until[name] = now + self.grace
            self._failures[name] = 0
            if name in self._degraded:
                self._rearm(name)
            elif gen > prev and obs.respawn == "auto":
                delta = gen - prev
                caused = self._caused.pop(name, None)
                if caused is not None and prev < caused <= gen:
                    delta -= 1
                if self._record_crashes(name, delta):
                    self._degrade(obs, gen)
        self._generations[name] = gen
        healthy = obs.result.status == HealthStatus.HEALTHY
        self._failures[name] = 0 if healthy else self._failures.get(name, 0) + 1
        st_status = (obs.state or {}).get("status")
        status = "healthy" if healthy else "unhealthy"
        if name in self._degraded:
            status = "degraded"
        elif obs.respawn == "auto":
            if obs.state is not None and not obs.bootstrap_alive \
                    and st_status != "stopped":
                if not self._relaunch_pending(name):
                    self._resurrect(obs)
            elif st_status == "backoff":
                status = "unhealthy"  # F14 a: the bootstrap is handling it
            elif (not healthy and self._failures[name] >= self.unhealthy_threshold
                  and now >= self._grace_until.get(name, 0.0)
                  and self._caused.get(name) != gen + 1):
                self._restart(obs)
            if name in self._degraded:
                status = "degraded"
        record = {
            "status": status,
            "consecutive_failures": self._failures[name],
            "last_check": time.time(),
            "generation": gen,
        }
        write_health(obs.service_dir, record)
        return record

    def tick(self) -> dict[str, dict]:
        """One pass over the current services; returns written records."""
        out: dict[str, dict] = {}
        try:
            names = self.fleet.services()
        except Exception as exc:  # noqa: BLE001 - missing root etc.
            logger.warning("service enumeration failed: %s", exc)
            return out
        for name in names:
            if self._stop.is_set():
                break
            try:
                out[name] = self.handle(self.observe(name))
            except Exception as exc:  # noqa: BLE001 - never crash the loop
                logger.warning("service %s: tick failed: %s", name, exc)
        return out

    # -- run loop ----------------------------------------------------------

    def stop(self) -> None:
        """Ask ``run()`` to return after the current probe."""
        self._stop.set()

    def run(self) -> None:
        """Claim watch.lock and tick until stop() or SIGTERM/SIGINT."""
        self.acquire()
        previous: dict[int, Any] = {}
        if threading.current_thread() is threading.main_thread():
            for sig in (signal.SIGTERM, signal.SIGINT):
                previous[sig] = signal.signal(sig, lambda *_: self._stop.set())
        try:
            while not self._stop.is_set():
                started = time.monotonic()
                self.tick()
                remaining = self.interval - (time.monotonic() - started)
                if remaining > 0:
                    self._stop.wait(remaining)
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)
            self.release()
            logger.info("health loop on %s stopped", self.fleet.root)
