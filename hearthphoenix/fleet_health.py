"""Fleet health loop: per-service health probes and the recovery ladder.

The loop (:class:`FleetHealthLoop`) writes each service's ``health.json``
and, for auto-mode services, runs the spec 5.2.17 (F16) recovery ladder:
checkpoints in ``meta.history.json``, ladder state in ``recovery.json``,
events in ``events.jsonl``. No path stops a service and waits for an
operator.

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
from .defaults import number_setting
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

import hashlib  # noqa: E402
import shutil  # noqa: E402

from . import lockfile  # noqa: E402
from .bootstrap_handle import BootstrapError  # noqa: E402
from .health import HealthCheck  # noqa: E402
from .procid import same_process  # noqa: E402
from .recovery import (Decision, Failure, FailureClass, Ladder,  # noqa: E402
                       RecoveryPolicy, emit)

if TYPE_CHECKING:
    from .fleet import FleetManager

WATCH_LOCK = "watch.lock"
HEALTH_FILE = "health.json"
META_FILE = "meta.json"
STATE_FILE = "state.json"
FLEET_FILE = "fleet.json"
HISTORY_FILE = "meta.history.json"
RECOVERY_FILE = "recovery.json"
EVENTS_FILE = "events.jsonl"
#: Resurrection record keys (spec 5.2.17): a launch that changes any of
#: these pushes the old record onto meta.history.json.
RECORD_KEYS = ("daemon_cmd", "env", "cwd", "config_hash", "respawn")
HISTORY_MAX = 5
CLEAN_TIMEOUT = 60.0
#: Bounds on work per service per tick (deaths counted, actions chained).
MAX_DEATHS_PER_TICK = 5
MAX_ACTIONS_PER_TICK = 10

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


_HEALTH_STATUSES = ("healthy", "unhealthy", "degraded", "quarantined")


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


# -- launch history and recovery helpers (spec_v1.0.0 5.2.17 F16) ----------

def write_json_atomic(path: Path, data: Any) -> None:
    """Write *data* as JSON via temp file + fsync + os.rename in the same dir."""
    path = Path(path)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.rename(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def resurrection_record(meta: dict) -> dict:
    """The resurrection record of a meta.json dict: RECORD_KEYS plus
    graceful_timeout (needed to relaunch it)."""
    rec = {k: meta.get(k) for k in RECORD_KEYS}
    rec["graceful_timeout"] = meta.get("graceful_timeout", 30.0)
    return rec


def record_fingerprint(meta: dict) -> str:
    """sha256 over the RECORD_KEYS of *meta* (meta.json or a history entry)."""
    blob = json.dumps({k: meta.get(k) for k in RECORD_KEYS}, sort_keys=True,
                      default=repr, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()


def read_history(service_dir: Path) -> list[dict]:
    """meta.history.json records, newest first. Never raises: a missing file
    is empty; a corrupt one, or entries without a daemon_cmd list, are
    dropped with a WARNING."""
    path = Path(service_dir) / HISTORY_FILE
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        logger.warning("%s unreadable (%s); no checkpoints", path, exc)
        return []
    if not isinstance(data, list):
        logger.warning("%s is not a JSON list; no checkpoints", path)
        return []
    out = [r for r in data if isinstance(r, dict) and isinstance(r.get("daemon_cmd"), list)
           and r["daemon_cmd"]]
    if len(out) != len(data):
        logger.warning("%s: %d unusable entries ignored", path, len(data) - len(out))
    return out[:HISTORY_MAX]


def write_history(service_dir: Path, records: list[dict]) -> None:
    """Atomically write meta.history.json (at most HISTORY_MAX records)."""
    write_json_atomic(Path(service_dir) / HISTORY_FILE, list(records)[:HISTORY_MAX])


def push_history(records: list[dict], record: dict) -> list[dict]:
    """*record* first, then *records* without any entry of the same
    fingerprint, capped at HISTORY_MAX (newest first)."""
    fp = record_fingerprint(record)
    entry = {**record, "pushed_at": time.time()}
    rest = [r for r in records if record_fingerprint(r) != fp]
    return [entry, *rest][:HISTORY_MAX]


def _num(value: Any, default: float) -> float:
    """*value* as a float when it is a usable number, else *default*."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return float(value)


def _has_record(meta: dict | None) -> bool:
    """True when *meta* holds a usable resurrection record (daemon_cmd)."""
    cmd = (meta or {}).get("daemon_cmd")
    return isinstance(cmd, list) and bool(cmd)


def _service_cwd(meta: dict | None) -> str | None:
    """The service's cwd from meta.json, or None."""
    cwd = (meta or {}).get("cwd")
    return cwd if isinstance(cwd, str) and cwd else None


def _executable_resolves(record: dict) -> bool:
    """True when the record's daemon_cmd[0] resolves: a path that exists
    (relative to the record's cwd) or a name ``shutil.which`` finds on the
    record's PATH."""
    cmd = record.get("daemon_cmd")
    if not isinstance(cmd, list) or not cmd:
        return False
    exe = str(cmd[0])
    if os.sep in exe:
        path = Path(exe)
        if not path.is_absolute() and _service_cwd(record):
            path = Path(_service_cwd(record)) / path
        return path.exists()
    env = record.get("env")
    search = (env or {}).get("PATH") if isinstance(env, dict) else None
    return shutil.which(exe, path=search or os.environ.get("PATH")) is not None


def _started_at(daemon: dict) -> float | None:
    """Wall-clock start time of a daemon record from its start_jiffies
    (Linux /proc: now minus the time since the process started), or None
    when unknown."""
    jiffies = daemon.get("start_jiffies")
    if isinstance(jiffies, bool) or not isinstance(jiffies, int):
        return None
    try:
        with open("/proc/uptime", encoding="ascii") as fh:
            since_boot = float(fh.read().split()[0])
        hz = os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError):
        return None
    return time.time() - max(since_boot - jiffies / hz, 0.0)


def _annotate(decision: Decision, target: dict | None,
              err: Exception | None) -> list[dict]:
    """The decision's events, with the step the host took recorded in the
    ``failure`` event's detail as ``decision`` (action, attempt, target
    daemon_cmd for rollback/older, error when the step failed)."""
    events = decision.events
    for ev in events:
        if ev.get("event") == "failure":
            detail = dict(ev.get("detail") or {})
            detail["decision"] = {
                "action": decision.action, "attempt": decision.attempt,
                "target": None if target is None else target.get("daemon_cmd"),
                "error": None if err is None else str(err)}
            ev["detail"] = detail
    return events


def _host_defaults() -> dict:
    """Fresh host bookkeeping persisted beside the ladder in recovery.json.

    bootstrap_pid: last bootstrap the loop observed or launched.
    last_death: [generation, at] of the last last_exit processed.
    own_kill: generation whose death the loop commanded.
    action_gen: generation the loop's last action started.
    tried: fingerprints of records rolled away from in this climb.
    last_good: fingerprint of the record that last ran stable.
    trial_gen: generation of the current reprobe trial.
    stopped_mtime: state.json mtime (ns) last seen while quarantined with the
    bootstrap alive and stopped; unchanged after the bootstrap is gone means
    it died without an exit command (not an operator stop).
    """
    return {"bootstrap_pid": None, "last_death": None, "own_kill": None,
            "action_gen": None, "tried": [], "last_good": None, "trial_gen": None,
            "stopped_mtime": None}


def _state_mtime(service_dir: Path) -> int | None:
    """state.json mtime in ns, or None when it cannot be read."""
    try:
        return (Path(service_dir) / STATE_FILE).stat().st_mtime_ns
    except OSError:
        return None


@dataclass
class _ServiceRecovery:
    """One service's ladder, host bookkeeping and policy (loop-internal)."""

    ladder: Ladder
    host: dict
    policy: RecoveryPolicy
    baseline_pending: bool = False
    saved: dict | None = None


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

    Auto-mode services run the spec 5.2.17 (F16) recovery ladder; its
    policy comes from meta.json ``recovery`` over fleet.json ``recovery``
    over defaults. *crash_threshold* and *crash_window* (the superseded F14
    crash-loop detector) are still accepted and kept as attributes but no
    longer drive any decision.
    """

    def __init__(self, fleet: FleetManager, interval: float = 10.0,
                 unhealthy_threshold: int = 3, grace: float = 30.0,
                 crash_threshold: int = 3, crash_window: float = 600.0) -> None:
        self.fleet = fleet
        # spec 5.2.18 (F17): an unusable setting warns once and uses its default.
        self.interval = number_setting("FleetHealthLoop interval", interval, 10.0,
                                       minimum=0.0, allow_equal=False)
        self.unhealthy_threshold = number_setting(
            "FleetHealthLoop unhealthy_threshold", unhealthy_threshold, 3,
            integer=True, minimum=1)
        self.grace = number_setting("FleetHealthLoop grace", grace, 30.0, minimum=0.0)
        self.crash_threshold = crash_threshold
        self.crash_window = number_setting("FleetHealthLoop crash_window", crash_window,
                                           600.0, minimum=0.0)
        self.token = lockfile.new_token()
        self._checks: dict[str, Check] = {}
        self._stop = threading.Event()
        self._failures: dict[str, int] = {}
        self._generations: dict[str, int] = {}
        self._grace_until: dict[str, float] = {}
        self._caused: dict[str, int] = {}
        self._recoveries: dict[str, _ServiceRecovery] = {}
        self._policies: dict[str, tuple[str, RecoveryPolicy]] = {}
        self._starts: dict[str, tuple[int, float]] = {}
        self._healthy_since: dict[str, tuple[int, float]] = {}
        self._statuses: dict[str, str | None] = {}
        self._fleet_cfg_cache: tuple[Any, Any] | None = None
        self.relaunched: dict[str, BootstrapHandle] = {}
        self._lock_held = False

    # -- configuration ----------------------------------------------------

    @property
    def lock_path(self) -> Path:
        return Path(self.fleet.root) / WATCH_LOCK

    def register(self, name: str, check: Check) -> None:
        """Programmatic check for *name*; overrides meta.json and default."""
        if not (isinstance(check, HealthCheck) or callable(check)):
            # spec 5.2.18: an unusable check is ignored with one WARNING; the
            # meta.json or default pid probe keeps applying.
            logger.warning("FleetHealthLoop.register(%r): check %r is not a HealthCheck "
                           "or callable; ignored, using the meta.json or default probe",
                           name, check)
            return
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

    # -- recovery ladder (spec_v1.0.0 5.2.17 F16, fleet host) --------------

    def _fleet_recovery_cfg(self) -> Any:
        """The fleet root ``fleet.json`` ``recovery`` value (None when absent).

        Cached by the file's mtime and size so a corrupt file warns once.
        """
        path = Path(self.fleet.root) / FLEET_FILE
        try:
            st = path.stat()
            key: Any = (st.st_mtime_ns, st.st_size)
        except OSError:
            key = None
        if self._fleet_cfg_cache is None or self._fleet_cfg_cache[0] != key:
            data = read_json_file(path) if key is not None else None
            self._fleet_cfg_cache = (key, (data or {}).get("recovery"))
        return self._fleet_cfg_cache[1]

    def _policy_for(self, obs: Observation) -> RecoveryPolicy:
        """Policy for *obs*: meta.json ``recovery`` over fleet.json ``recovery``
        over defaults, merged key by key. Never raises (spec 5.2.18): a value
        that is not a mapping logs one WARNING and is ignored. Rebuilt only
        when the merged configuration changes, so warnings are not repeated.
        """
        fleet_cfg = self._fleet_recovery_cfg()
        meta_cfg = (obs.meta or {}).get("recovery")
        key = json.dumps([fleet_cfg, meta_cfg], sort_keys=True, default=repr)
        cached = self._policies.get(obs.name)
        if cached is not None and cached[0] == key:
            return cached[1]
        merged: dict | None = None
        for label, cfg in ((FLEET_FILE, fleet_cfg), (META_FILE, meta_cfg)):
            if cfg is None:
                continue
            if not isinstance(cfg, dict):
                logger.warning("service %s: %s recovery=%r is not a mapping; "
                               "ignored", obs.name, label, cfg)
                continue
            merged = {**(merged or {}), **cfg}
        policy = RecoveryPolicy.from_config(
            merged, source=f"service {obs.name} (meta.json over fleet.json)")
        self._policies[obs.name] = (key, policy)
        return policy

    def _recovery(self, obs: Observation) -> _ServiceRecovery:
        """This service's ladder and host bookkeeping, loaded from
        ``recovery.json`` on first use; the ladder is rebuilt (keeping its
        state) when the policy changes."""
        policy = self._policy_for(obs)
        r = self._recoveries.get(obs.name)
        if r is None:
            saved = read_json_file(obs.service_dir / RECOVERY_FILE)
            host = _host_defaults()
            if saved is not None and isinstance(saved.get("host"), dict):
                host.update({k: v for k, v in saved["host"].items()
                             if k in host})
            r = _ServiceRecovery(Ladder(policy, saved), host, policy,
                                 baseline_pending=saved is None, saved=saved)
            self._recoveries[obs.name] = r
        elif r.policy is not policy:
            r.ladder = Ladder(policy, r.ladder.state())
            r.policy = policy
        return r

    def _emit(self, obs: Observation, r: _ServiceRecovery,
              events: list[dict]) -> None:
        """Record *events* in the service's events.jsonl (never raises)."""
        if events:
            emit(events, events_path=obs.service_dir / EVENTS_FILE,
                 policy=r.policy, service=obs.name,
                 cwd=_service_cwd(obs.meta))

    def _rearm(self, obs: Observation, r: _ServiceRecovery, why: str) -> None:
        """Deliberate change: reset the ladder (``rearm`` when it was engaged)."""
        events = r.ladder.on_change()
        if events:
            logger.info("service %s: re-armed (%s)", obs.name, why)
            for ev in events:
                ev["detail"] = {"reason": why}
        r.host["tried"] = []
        r.host["trial_gen"] = None
        self._emit(obs, r, events)

    def _since_change(self, meta: dict | None, at: float) -> float | None:
        """Seconds from meta.json ``changed_at`` to *at*, or None."""
        changed = (meta or {}).get("changed_at")
        if isinstance(changed, bool) or not isinstance(changed, (int, float)):
            return None
        return max(at - float(changed), 0.0)

    def _note_bootstrap(self, obs: Observation, r: _ServiceRecovery) -> None:
        """A live bootstrap this loop did not start (an operator launch or
        restart) is a deliberate change."""
        if not obs.bootstrap_alive:
            return
        pid = (obs.state or {}).get("bootstrap_pid")
        if not isinstance(pid, int) or isinstance(pid, bool):
            return
        known = r.host.get("bootstrap_pid")
        r.host["bootstrap_pid"] = pid
        if known is not None and known != pid:
            # Generations may restart (a fresh launch); forget loop actions.
            r.host["own_kill"] = r.host["action_gen"] = None
            self._rearm(obs, r, "new bootstrap")

    def _note_generation(self, obs: Observation, r: _ServiceRecovery,
                         prev: int | None) -> None:
        """A generation increase the loop did not cause whose last death is
        not ``died`` (an operator restart or spawn) is a deliberate change."""
        gen = obs.generation
        if prev is None or gen <= prev:
            return
        action = r.host.get("action_gen")
        if isinstance(action, int) and prev < action <= gen:
            return
        le = (obs.state or {}).get("last_exit")
        was_stopped = self._statuses.get(obs.name) == "stopped"
        if isinstance(le, dict) and le.get("cause") == "died" and not was_stopped:
            return  # a bootstrap respawn; the death is counted by _note_deaths
        # A stopped bootstrap never respawns by itself: someone asked it to.
        self._rearm(obs, r, "operator restart")

    def _uptime(self, obs: Observation, le: dict) -> float | None:
        """Seconds the incarnation that recorded *le* ran, or None if unknown."""
        gen, at = le.get("generation"), le.get("at")
        if not isinstance(at, (int, float)) or isinstance(at, bool):
            return None
        daemon = (obs.state or {}).get("daemon")
        started = None
        if isinstance(daemon, dict) and daemon.get("generation") == gen:
            started = _started_at(daemon)
        if started is None:
            seen = self._starts.get(obs.name)
            if seen is not None and seen[0] == gen:
                started = seen[1]
        return None if started is None else max(float(at) - started, 0.0)

    def _note_deaths(self, obs: Observation, r: _ServiceRecovery) -> bool:
        """Count daemon deaths recorded ``died`` that are new since the last
        tick (F16: only ``died`` counts). A ``commanded`` death this loop did
        not command is an operator action (re-arm). Returns True when a host
        action was performed."""
        state = obs.state or {}
        le = state.get("last_exit")
        if not isinstance(le, dict):
            r.baseline_pending = False
            return False
        ident = [le.get("generation"), le.get("at")]
        last = r.host.get("last_death")
        if last == ident:
            r.baseline_pending = False
            return False
        r.host["last_death"] = ident
        if r.baseline_pending:
            # First sight with no saved recovery.json: only a death the
            # bootstrap is handling right now is current.
            r.baseline_pending = False
            if state.get("status") != "backoff":
                return False
        gen = le.get("generation")
        if le.get("cause") == "commanded":
            if gen != r.host.get("own_kill"):
                self._rearm(obs, r, "operator command")
            return False
        if le.get("cause") != "died":
            return False
        action = r.host.get("action_gen")
        if isinstance(action, int) and isinstance(gen, int) and gen < action:
            return False  # died before the loop's last action took effect
        deaths = 1
        if isinstance(last, list) and isinstance(last[0], int) and isinstance(gen, int):
            floor = max(last[0], (action or 1) - 1)
            deaths = min(max(gen - floor, 1), MAX_DEATHS_PER_TICK)
        at = float(le["at"]) if isinstance(le.get("at"), (int, float)) else time.time()
        failure = Failure(at=at, exit_code=le.get("code"), signal=le.get("signal"),
                          uptime=self._uptime(obs, le), alive=False,
                          since_change=self._since_change(obs.meta, at))
        for _ in range(deaths):
            decision = self._fail_and_act(obs, r, failure, "died")
            if decision.action != "restart":
                return True
        return False

    # -- rungs --------------------------------------------------------------

    def _next_checkpoint(self, obs: Observation, r: _ServiceRecovery) -> dict | None:
        """Newest meta.history.json record not yet tried in this climb and not
        the current record, or None."""
        current = record_fingerprint(obs.meta or {})
        tried = set(r.host.get("tried") or []) | {current}
        for rec in read_history(obs.service_dir):
            if record_fingerprint(rec) not in tried:
                return rec
        return None

    def _available(self, obs: Observation, r: _ServiceRecovery, rung: str) -> bool:
        """Whether this host can perform *rung* for *obs* now."""
        if rung in ("rollback", "older"):
            return self._next_checkpoint(obs, r) is not None
        if rung == "clean":
            return bool(r.policy.clean_cmd) or \
                BootstrapHandle.attach(obs.service_dir).bootstrap_alive()
        return True

    def _fail_and_act(self, obs: Observation, r: _ServiceRecovery,
                      failure: Failure, ctx: str) -> Decision:
        """Report *failure* to the ladder, emit its events and perform the
        decision. An action that fails counts as a further failure (spawn
        errno kept) and climbs on, a bounded number of times."""
        decision = None
        for _ in range(MAX_ACTIONS_PER_TICK):
            decision = r.ladder.on_failure(
                failure, lambda rung: self._available(obs, r, rung))
            target = (self._next_checkpoint(obs, r)
                      if decision.action in ("rollback", "older") else None)
            err = self._act(obs, r, decision, ctx, target)
            self._emit(obs, r, _annotate(decision, target, err))
            if err is None:
                return decision
            logger.warning("service %s: recovery %s failed: %s",
                           obs.name, decision.action, err)
            at = time.time()
            failure = Failure(at=at, exit_code=None, signal=None, uptime=None,
                              alive=False, since_change=self._since_change(obs.meta, at),
                              spawn_errno=getattr(err, "errno", None))
            if not BootstrapHandle.attach(obs.service_dir).bootstrap_alive():
                ctx = "dead"
        return decision

    def _act(self, obs: Observation, r: _ServiceRecovery, decision: Decision,
             ctx: str, target: dict | None = None) -> Exception | None:
        """Perform one ladder action (*target*: the checkpoint for
        rollback/older); return the error when it failed."""
        try:
            if decision.action == "restart":
                if ctx == "unhealthy":
                    self._cas_restart(obs, r)
                elif ctx == "dead":
                    self._relaunch(obs, r, obs.meta or {})
                # ctx "died": the bootstrap's own F1 backoff respawn is the restart
            elif decision.action in ("rollback", "older"):
                self._roll_to(obs, r, target)
            elif decision.action == "clean":
                self._clean(obs, r)
                self._relaunch(obs, r, obs.meta or {})
            elif decision.action == "quarantine":
                self._quarantine_stop(obs, r)
        except (BootstrapError, OSError, ValueError) as exc:
            return exc
        return None

    def _mark_action(self, obs: Observation, r: _ServiceRecovery,
                     kills: bool = True) -> None:
        """Record that the loop is about to move the service to the next
        generation (so its effects are not mistaken for failures or for an
        operator change)."""
        gen = obs.generation
        if kills:
            r.host["own_kill"] = gen
        r.host["action_gen"] = gen + 1
        self._caused[obs.name] = gen + 1

    def _cas_restart(self, obs: Observation, r: _ServiceRecovery) -> None:
        """Restart rung for an unhealthy-but-alive daemon: CAS FIFO restart."""
        self._mark_action(obs, r)
        BootstrapHandle(obs.service_dir / "control.fifo",
                        obs.service_dir / STATE_FILE).restart(
            wait=False, expect_generation=obs.generation)
        logger.info("service %s: restart issued (gen %d)", obs.name, obs.generation)

    def _quarantine_stop(self, obs: Observation, r: _ServiceRecovery) -> None:
        """Quarantine: CAS-guarded FIFO stop of a live bootstrap (a dead one
        is simply not resurrected while quarantined)."""
        handle = self.relaunched.get(obs.name) or BootstrapHandle.attach(obs.service_dir)
        if not handle.bootstrap_alive():
            return
        gen = BootstrapHandle.attach(obs.service_dir).generation() or obs.generation
        r.host["own_kill"] = gen
        r.host["trial_gen"] = None
        handle.stop(expect_generation=gen, wait=False)
        logger.warning("service %s: quarantined; respawning stopped (gen %d)",
                       obs.name, gen)

    def _roll_to(self, obs: Observation, r: _ServiceRecovery,
                 target: dict | None) -> None:
        """Rollback/older: write *target* back as meta.json, push the failing
        record onto meta.history.json (reversible), relaunch."""
        if target is None:
            raise ValueError("no checkpoint to roll back to")
        meta = dict(obs.meta or {})
        current = resurrection_record(meta)
        r.host["tried"] = list(r.host.get("tried") or []) + [record_fingerprint(current)]
        target_fp = record_fingerprint(target)
        history = [h for h in read_history(obs.service_dir)
                   if record_fingerprint(h) != target_fp]
        write_history(obs.service_dir, push_history(history, current))
        meta.update({k: target.get(k) for k in RECORD_KEYS + ("graceful_timeout",)
                     if k in target})
        write_json_atomic(obs.service_dir / META_FILE, meta)
        logger.warning("service %s: rolled back to %r", obs.name, meta.get("daemon_cmd"))
        obs.meta = meta
        self._relaunch(obs, r, meta)

    def _clean(self, obs: Observation, r: _ServiceRecovery) -> None:
        """Clean rung: run ``clean_cmd`` (cwd the service's cwd, 60 s timeout).
        A failing clean_cmd is logged; the fresh relaunch still follows."""
        argv = r.policy.clean_cmd
        if not argv:
            return
        meta = obs.meta or {}
        env = dict(os.environ)
        if isinstance(meta.get("env"), dict):
            env.update({str(k): str(v) for k, v in meta["env"].items()})
        cwd = _service_cwd(meta) or str(obs.service_dir)
        try:
            proc = subprocess.run(list(argv), cwd=cwd, env=env, timeout=CLEAN_TIMEOUT,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL)
            if proc.returncode != 0:
                logger.warning("service %s: clean_cmd %r exited %d",
                               obs.name, argv, proc.returncode)
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.warning("service %s: clean_cmd %r failed: %s", obs.name, argv, exc)

    def _end_bootstrap(self, obs: Observation, r: _ServiceRecovery) -> bool:
        """Resurrection path, first half (F0 ``exit``): end a live bootstrap.

        Returns True when the daemon group was ended by the bootstrap itself
        (no orphan to kill). A bootstrap that ignores ``exit`` is SIGKILLed
        (never this process)."""
        handle = self.relaunched.get(obs.name)
        if handle is None or not handle.bootstrap_alive():
            handle = BootstrapHandle.attach(obs.service_dir)
        if not handle.bootstrap_alive():
            return False
        r.host["own_kill"] = obs.generation
        meta = obs.meta or {}
        wait = _num(meta.get("graceful_timeout"), 30.0) + 5.0
        try:
            handle.shutdown(wait=True, timeout=wait)
            return True
        except (BootstrapError, OSError) as exc:
            logger.warning("service %s: bootstrap did not exit (%s); killing it",
                           obs.name, exc)
        pid = (obs.state or {}).get("bootstrap_pid")
        if isinstance(pid, int) and not isinstance(pid, bool) and pid > 1 \
                and pid != os.getpid() and same_process(pid, None):
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        if handle.proc is not None:
            try:
                handle.proc.wait(5)
            except subprocess.TimeoutExpired:
                pass
        return False

    def _relaunch(self, obs: Observation, r: _ServiceRecovery, meta: dict) -> None:
        """Resurrection path: end the bootstrap (F0 ``exit``), then launch a
        fresh one from *meta*. Raises on a failed launch."""
        clean_exit = self._end_bootstrap(obs, r)
        self._mark_action(obs, r, kills=False)
        handle = self._launch_from(obs, meta, kill_orphan=not clean_exit)
        if handle.proc is not None:
            r.host["bootstrap_pid"] = handle.proc.pid

    def _launch_from(self, obs: Observation, meta: dict,
                     kill_orphan: bool = True) -> BootstrapHandle:
        """Kill an orphaned daemon group, then launch a bootstrap from the
        resurrection record in *meta*. Raises on failure."""
        cmd = meta.get("daemon_cmd")
        if not isinstance(cmd, list) or not cmd:
            raise ValueError(f"service {obs.name}: no resurrection record")
        pgid = ((obs.state or {}).get("daemon") or {}).get("pgid")
        if (obs.state or {}).get("status") == "stopped":
            # The bootstrap group-killed its daemon before recording
            # 'stopped'; do not signal a pgid that may have been reused.
            pgid = None
        if kill_orphan and isinstance(pgid, int) and not isinstance(pgid, bool) \
                and pgid > 1 and pgid != os.getpgrp():
            try:
                os.killpg(pgid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        env = meta.get("env")
        launch_env = {**os.environ, **env} if isinstance(env, dict) else None
        handle = BootstrapHandle.launch(
            [str(a) for a in cmd], obs.service_dir,
            graceful_timeout=_num(meta.get("graceful_timeout"), 30.0),
            respawn=meta.get("respawn", "auto"), env=launch_env,
            cwd=meta.get("cwd"))
        logger.warning("service %s: bootstrap relaunched from meta.json", obs.name)
        self.relaunched[obs.name] = handle
        return handle

    def _resurrect(self, obs: Observation) -> None:
        """Kill the orphaned daemon group and relaunch from meta.json.

        Used by ``FleetManager.restart`` for a dead bootstrap. Logs instead
        of raising; on success the handle is in ``relaunched``."""
        meta = obs.meta or {}
        cmd = meta.get("daemon_cmd")
        if not isinstance(cmd, list) or not cmd:
            logger.warning("service %s: bootstrap dead, no resurrection record", obs.name)
            return
        try:
            self._launch_from(obs, meta)
        except (BootstrapError, OSError, ValueError) as exc:
            logger.warning("service %s: resurrection failed: %s", obs.name, exc)
            return
        self._caused[obs.name] = obs.generation + 1

    # -- quarantine, reprobe, stability ---------------------------------------

    def _enforce_quarantine(self, obs: Observation, r: _ServiceRecovery) -> None:
        """While quarantined, a daemon running or about to respawn that is not
        the loop's reprobe trial is stopped again (CAS-guarded)."""
        st = (obs.state or {}).get("status")
        if not (r.ladder.quarantined and obs.bootstrap_alive
                and st in ("running", "backoff")
                and obs.generation != r.host.get("trial_gen")):
            return
        try:
            self._quarantine_stop(obs, r)
        except (BootstrapError, OSError) as exc:
            logger.warning("service %s: quarantine stop not sent: %s", obs.name, exc)

    def _maybe_reprobe(self, obs: Observation, r: _ServiceRecovery) -> bool:
        """On a due reprobe make one trial with the last known good record
        (else the current one). For NOT_FOUND the trial is skipped while the
        executable still does not resolve. A bootstrap that ended with status
        stopped is left down when an operator ended it (state.json rewritten
        since the quarantine stop); one that died silently is relaunched.
        Returns True when a trial started."""
        st = (obs.state or {}).get("status")
        if not obs.bootstrap_alive and st == "stopped" \
                and r.host.get("stopped_mtime") != _state_mtime(obs.service_dir):
            return False  # an operator ended the bootstrap: leave it down
        now = time.time()
        if not r.ladder.reprobe_due(now):
            return False
        meta = obs.meta or {}
        target = self._last_good(obs, r)
        record = target or meta
        base = {"event": "reprobe", "at": now, "rung": "quarantine",
                "failure_class": r.ladder.state().get("failure_class"),
                "detail": {"daemon_cmd": record.get("daemon_cmd")}}
        if base["failure_class"] == FailureClass.NOT_FOUND.value \
                and not _executable_resolves(record):
            self._emit(obs, r, [{**base, "event": "reprobe_skipped",
                                 "detail": {**base["detail"],
                                            "reason": "executable not found"}}])
            return False
        self._emit(obs, r, [base])
        try:
            if target is not None:
                r.host["trial_gen"] = obs.generation + 1
                self._roll_to(obs, r, target)
            elif obs.bootstrap_alive:
                self._mark_action(obs, r, kills=False)
                r.host["trial_gen"] = obs.generation + 1
                BootstrapHandle.attach(obs.service_dir).spawn(
                    expect_generation=obs.generation, wait=False)
            else:
                r.host["trial_gen"] = obs.generation + 1
                self._relaunch(obs, r, meta)
        except (BootstrapError, OSError, ValueError) as exc:
            logger.warning("service %s: reprobe trial failed to start: %s",
                           obs.name, exc)
            r.host["trial_gen"] = None
            return False
        return True

    def _last_good(self, obs: Observation, r: _ServiceRecovery) -> dict | None:
        """The history record that last ran stable, when it is not current."""
        good = r.host.get("last_good")
        if not good or good == record_fingerprint(obs.meta or {}):
            return None
        for rec in read_history(obs.service_dir):
            if record_fingerprint(rec) == good:
                return rec
        return None

    def _check_stable(self, obs: Observation, r: _ServiceRecovery,
                      healthy: bool) -> None:
        """An incarnation healthy for ``stable_after`` marks its record good
        and resets an engaged ladder (``recovered``)."""
        name = obs.name
        st = (obs.state or {}).get("status")
        if not (healthy and obs.daemon_alive and st == "running"):
            self._healthy_since.pop(name, None)
            return
        since = self._healthy_since.get(name)
        now = time.time()
        if since is None or since[0] != obs.generation:
            since = (obs.generation, now)
            self._healthy_since[name] = since
        uptime = now - since[1]
        if uptime < r.policy.stable_after:
            return
        r.host["last_good"] = record_fingerprint(obs.meta or {})
        events = r.ladder.on_stable(uptime)
        if events:
            r.host["tried"] = []
            r.host["trial_gen"] = None
            self._emit(obs, r, events)

    def _save(self, obs: Observation, r: _ServiceRecovery) -> dict:
        """Persist ladder state plus host bookkeeping to recovery.json when it
        changed; returns the ladder state for health.json."""
        state = r.ladder.state()
        record = {**state, "host": dict(r.host)}
        if record != r.saved:
            try:
                write_json_atomic(obs.service_dir / RECOVERY_FILE, record)
                r.saved = record
            except OSError as exc:
                logger.warning("service %s: cannot write %s: %s",
                               obs.name, RECOVERY_FILE, exc)
        return state

    def _recover(self, obs: Observation, healthy: bool, prev: int | None,
                 mono_now: float) -> tuple[str, dict]:
        """Run the F16 ladder for an auto-mode service; returns the health
        status and the ladder state for health.json."""
        name = obs.name
        gen = obs.generation
        r = self._recovery(obs)
        daemon = (obs.state or {}).get("daemon")
        if isinstance(daemon, dict) and daemon.get("generation") == gen:
            started = _started_at(daemon)
            if started is not None:
                self._starts[name] = (gen, started)
        self._note_bootstrap(obs, r)
        self._note_generation(obs, r, prev)
        acted = self._note_deaths(obs, r)
        st_status = (obs.state or {}).get("status")
        now = time.time()
        if acted:
            pass
        elif obs.state is not None and not obs.bootstrap_alive \
                and st_status != "stopped":
            if not _has_record(obs.meta):
                logger.warning("service %s: bootstrap dead, no resurrection "
                               "record; nothing to relaunch", name)
            elif not r.ladder.quarantined and not self._relaunch_pending(name):
                self._fail_and_act(obs, r, Failure(
                    at=now, exit_code=None, signal=None, uptime=None, alive=False,
                    since_change=self._since_change(obs.meta, now)), "dead")
                acted = True
        elif (st_status not in ("backoff", "stopped") and not healthy
              and not r.ladder.quarantined
              and self._failures[name] >= self.unhealthy_threshold
              and mono_now >= self._grace_until.get(name, 0.0)
              and self._caused.get(name) != gen + 1):
            seen = self._starts.get(name)
            uptime = now - seen[1] if seen and seen[0] == gen else None
            self._fail_and_act(obs, r, Failure(
                at=now, exit_code=None, signal=None, uptime=uptime,
                alive=obs.daemon_alive,
                since_change=self._since_change(obs.meta, now)), "unhealthy")
            acted = True
        if r.ladder.quarantined and obs.bootstrap_alive and st_status == "stopped":
            r.host["stopped_mtime"] = _state_mtime(obs.service_dir)
        if not acted:
            if not self._maybe_reprobe(obs, r):
                self._enforce_quarantine(obs, r)
            self._check_stable(obs, r, healthy)
        state = self._save(obs, r)
        self._statuses[name] = st_status
        if r.ladder.quarantined:
            status = "quarantined"
        elif state.get("engaged") and r.ladder.rung != "restart":
            status = "degraded"
        elif healthy and st_status != "backoff":
            status = "healthy"  # F14 a: backoff is unhealthy, bootstrap handles it
        else:
            status = "unhealthy"
        return status, state

    def _relaunch_pending(self, name: str) -> bool:
        h = self.relaunched.get(name)
        return h is not None and h.proc is not None and h.proc.poll() is None

    def handle(self, obs: Observation) -> dict:
        """Fold *obs* into counters, run the recovery ladder, write health.json.

        auto mode (spec 5.2.17 F16): ``unhealthy_threshold`` consecutive
        failures past grace, each new daemon death recorded ``died`` and each
        dead bootstrap are failures fed to the service's :class:`Ladder`; the
        loop performs its decision (restart, rollback, older, clean,
        quarantine), reprobes a quarantined service and re-arms on a
        deliberate change. No path stops a service and waits for an
        operator. hold mode is report-only. Returns the written record.
        """
        name = obs.name
        now = time.monotonic()
        gen = obs.generation
        prev = self._generations.get(name)
        if prev is None or prev != gen:
            self._grace_until[name] = now + self.grace
            self._failures[name] = 0
            if prev is not None:
                self._caused.pop(name, None)  # the pending action took effect
        self._generations[name] = gen
        healthy = obs.result.status == HealthStatus.HEALTHY
        self._failures[name] = 0 if healthy else self._failures.get(name, 0) + 1
        status = "healthy" if healthy else "unhealthy"
        recovery = None
        if obs.respawn == "auto":
            status, recovery = self._recover(obs, healthy, prev, now)
        record = {
            "status": status,
            "consecutive_failures": self._failures[name],
            "last_check": time.time(),
            "generation": gen,
        }
        if recovery is not None:
            record["recovery"] = recovery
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
