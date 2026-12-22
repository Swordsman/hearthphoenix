"""Autonomous recovery ladder (spec 5.2.17, F16): pure decision engine.

No runtime step waits on a human. Every recovery decision is made here,
ahead of time: a failure is classified from what is observable, the ladder
picks the next action, a failing action is never repeated indefinitely but
escalated to a different one, and events are emitted for whoever watches
without depending on them.

This module holds no host integration. Hosts (the fleet health loop and the
Supervisor) build a :class:`RecoveryPolicy` with
:meth:`RecoveryPolicy.from_config`, keep one :class:`Ladder` per service,
report each failure with :meth:`Ladder.on_failure`, perform the returned
``Decision.action``, persist :meth:`Ladder.state`, and pass every event list
to :func:`emit`.

Configuration never blocks (spec 5.2.18, F17): a bad or unknown setting logs
one WARNING naming the setting and the value used instead, then the default
(or the repaired value) applies.
"""

from __future__ import annotations

import errno
import json
import logging
import math
import os
import subprocess
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)  # "hearthphoenix.recovery"

RUNGS = ("restart", "rollback", "older", "clean", "quarantine")
QUARANTINE = "quarantine"
EVENTS = (
    "failure",
    "escalate",
    "rung_skipped",
    "quarantine",
    "reprobe",
    "reprobe_skipped",
    "recovered",
    "rearm",
)
EVENT_KEYS = ("event", "at", "service", "rung", "attempt", "failure_class", "detail")
EVENTS_MAX_LINES = 1000
HOOK_WAIT_SECONDS = 10.0
STATE_VERSION = 1
_INFO_EVENTS = frozenset({"recovered", "rearm"})


class FailureClass(str, Enum):
    """What kind of failure happened; decides the ladder's entry rung."""

    NOT_FOUND = "not_found"      # exit 126/127, or spawn raised ENOENT/EACCES
    POST_CHANGE = "post_change"  # failure within post_change_window of a deliberate change
    QUICK_DEATH = "quick_death"  # died after less than quick_death seconds of uptime
    UNHEALTHY = "unhealthy"      # process alive, health checks failing
    LATE_DEATH = "late_death"    # any other death


@dataclass(frozen=True)
class Failure:
    """One observed failure of a service incarnation.

    A death the host itself commanded is never a failure and must not be
    reported.
    """

    at: float                    # epoch seconds
    exit_code: int | None
    signal: int | None
    uptime: float | None         # seconds the incarnation ran, None if unknown
    alive: bool                  # process still running (health failure)
    since_change: float | None   # seconds since the last deliberate change, None if none known
    spawn_errno: int | None = None


@dataclass(frozen=True)
class RecoveryPolicy:
    """Recovery settings. Defaults need no configuration (principle 4).

    ``ladder`` always ends with ``quarantine``. ``on_degraded`` is the hook
    argv started by :func:`emit`; ``clean_cmd`` (fleet) and ``clean_paths``
    (Supervisor) are host-specific inputs to the ``clean`` rung.
    """

    ladder: tuple[str, ...] = RUNGS
    restart_tries: int = 3
    stable_after: float = 300.0
    quick_death: float = 10.0
    post_change_window: float = 120.0
    reprobe_interval: float = 600.0
    max_older: int = 3
    on_degraded: list[str] | None = None
    clean_cmd: list[str] | None = None
    clean_paths: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        """Repair a directly constructed ladder (unknown rungs, no final
        quarantine) with one WARNING, so a Ladder always ends somewhere."""
        ladder, problem = _ladder_check(list(self.ladder) if _is_str_list(self.ladder)
                                        else self.ladder, RUNGS)
        if problem:
            logger.warning("RecoveryPolicy: ladder=%r %s; using %r",
                           self.ladder, problem, ladder)
        object.__setattr__(self, "ladder", tuple(ladder))

    @classmethod
    def from_config(cls, cfg: dict | None, *, source: str) -> "RecoveryPolicy":
        """Build a policy from a config mapping. Never raises.

        Contract: ``None`` gives the defaults silently. Each unknown key,
        wrong type, negative number, unknown rung or ladder without a final
        ``quarantine`` logs exactly one WARNING on ``hearthphoenix.recovery``
        naming *source*, the key and the value used instead. A bad scalar or
        list uses that key's default; a ladder list keeps its known rungs in
        order (duplicates and anything after ``quarantine`` dropped) and gets
        ``quarantine`` appended when missing. A ladder that is not a list of
        strings uses the default ladder. A *cfg* that is not a dict logs one
        WARNING and gives the defaults.
        """
        try:
            return cls._from_config(cfg, source)
        except Exception:  # defensive: F17 says configuration never raises
            logger.warning("%s: recovery config unusable (%r); using all defaults",
                           source, cfg, exc_info=True)
            return cls()

    @classmethod
    def _from_config(cls, cfg: Any, source: str) -> "RecoveryPolicy":
        """Validate each key of *cfg* (see :meth:`from_config`)."""
        if cfg is None:
            return cls()
        defaults = cls()
        if not isinstance(cfg, dict):
            logger.warning("%s: recovery config %r is not a mapping; using all defaults",
                           source, cfg)
            return defaults
        values: dict[str, Any] = {}
        for key, raw in cfg.items():
            check = _CHECKS.get(key) if isinstance(key, str) else None
            if check is None:
                logger.warning("%s: unknown recovery setting %r=%r ignored",
                               source, key, raw)
                continue
            default = getattr(defaults, key)
            value, problem = check(raw, default)
            if problem:
                logger.warning("%s: recovery setting %s=%r %s; using %r",
                               source, key, raw, problem, value)
            values[key] = value
        return cls(**values)


def _bad_number(raw: Any, *, integer: bool, positive: bool) -> str | None:
    """Return why *raw* is not an acceptable number, or None when it is."""
    if isinstance(raw, bool):
        return "is not a number"
    if integer and not isinstance(raw, int):
        return "is not an integer"
    if not isinstance(raw, (int, float)):
        return "is not a number"
    if not math.isfinite(raw):
        return "is not finite"
    if raw < 0:
        return "is negative"
    if positive and raw == 0:
        return "must be greater than zero"
    return None


def _int_check(raw: Any, default: Any) -> tuple[Any, str | None]:
    """Non-negative int, else the default."""
    problem = _bad_number(raw, integer=True, positive=False)
    return (default, problem) if problem else (raw, None)


def _float_check(raw: Any, default: Any) -> tuple[Any, str | None]:
    """Non-negative finite number as float, else the default."""
    problem = _bad_number(raw, integer=False, positive=False)
    return (default, problem) if problem else (float(raw), None)


def _positive_float_check(raw: Any, default: Any) -> tuple[Any, str | None]:
    """Positive finite number as float, else the default."""
    problem = _bad_number(raw, integer=False, positive=True)
    return (default, problem) if problem else (float(raw), None)


def _is_str_list(raw: Any) -> bool:
    """True when *raw* is a list or tuple holding only strings."""
    return isinstance(raw, (list, tuple)) and all(isinstance(x, str) for x in raw)


def _argv_check(raw: Any, default: Any) -> tuple[Any, str | None]:
    """None or a non-empty list of strings, else the default."""
    if raw is None:
        return None, None
    if not _is_str_list(raw) or not raw:
        return default, "is not a non-empty list of strings"
    return list(raw), None


def _paths_check(raw: Any, default: Any) -> tuple[Any, str | None]:
    """A list of strings (may be empty), else the default."""
    if not _is_str_list(raw):
        return list(default), "is not a list of strings"
    return list(raw), None


def _ladder_check(raw: Any, default: Any) -> tuple[Any, str | None]:
    """Repair a ladder list so it holds known rungs and ends in quarantine."""
    if not _is_str_list(raw):
        return tuple(default), "is not a list of rung names"
    kept: list[str] = []
    problems: list[str] = []
    for rung in raw:
        if rung not in RUNGS:
            problems.append(f"has unknown rung {rung!r}")
        elif rung in kept:
            problems.append(f"repeats rung {rung!r}")
        else:
            kept.append(rung)
        if rung == QUARANTINE:
            break
    if len(kept) < len(raw) and kept and kept[-1] == QUARANTINE and not problems:
        problems.append("has rungs after 'quarantine'")
    if QUARANTINE not in kept:
        kept.append(QUARANTINE)
        problems.append("does not end in 'quarantine'")
    return tuple(kept), ("; ".join(problems) or None)


_CHECKS: dict[str, Callable[[Any, Any], tuple[Any, str | None]]] = {
    "ladder": _ladder_check,
    "restart_tries": _int_check,
    "stable_after": _float_check,
    "quick_death": _float_check,
    "post_change_window": _float_check,
    "reprobe_interval": _positive_float_check,
    "max_older": _int_check,
    "on_degraded": _argv_check,
    "clean_cmd": _argv_check,
    "clean_paths": _paths_check,
}


def classify(f: Failure, policy: RecoveryPolicy) -> FailureClass:
    """Classify *f*, applying the spec 5.2.17 rules in order.

    1. exit code 126 or 127, or ``spawn_errno`` ENOENT/EACCES: NOT_FOUND
    2. ``since_change`` not None and at most ``post_change_window``: POST_CHANGE
    3. ``alive``: UNHEALTHY
    4. ``uptime`` not None and below ``quick_death``: QUICK_DEATH
    5. otherwise: LATE_DEATH
    """
    if f.exit_code in (126, 127) or f.spawn_errno in (errno.ENOENT, errno.EACCES):
        return FailureClass.NOT_FOUND
    if f.since_change is not None and f.since_change <= policy.post_change_window:
        return FailureClass.POST_CHANGE
    if f.alive:
        return FailureClass.UNHEALTHY
    if f.uptime is not None and f.uptime < policy.quick_death:
        return FailureClass.QUICK_DEATH
    return FailureClass.LATE_DEATH


@dataclass(frozen=True)
class Decision:
    """What the host must do now.

    ``action`` equals ``rung`` (the rung to perform). ``attempt`` is the
    1-based attempt number within that rung; for ``older`` it says which
    older checkpoint to use (1 = newest older one). ``events`` go to
    :func:`emit`.
    """

    action: str
    rung: str
    attempt: int
    failure_class: FailureClass
    events: list[dict]


def _event(name: str, at: float, rung: str | None, attempt: int | None,
           failure_class: FailureClass | str | None, detail: Any = None) -> dict:
    """Build one JSON-safe event dict; ``service`` is filled in by :func:`emit`."""
    fc = failure_class.value if isinstance(failure_class, FailureClass) else failure_class
    return {"event": name, "at": at, "service": None, "rung": rung,
            "attempt": attempt, "failure_class": fc, "detail": detail}


class Ladder:
    """Per-service recovery state machine (spec 5.2.17).

    Deterministic: failure times come from ``Failure.at``, reprobe times from
    the ``now`` argument, and ``on_stable``/``on_change`` event times from
    *clock* (default :func:`time.time`). Not thread-safe; one owner per
    service.

    :meth:`state` keys (JSON-safe; hosts persist it and may read it):
    ``version``, ``rung`` (name), ``rung_index``, ``attempts`` (used on the
    current rung), ``engaged`` (a failure since the last reset),
    ``failure_class`` (last one, or None), ``quarantined_since`` and
    ``last_reprobe`` (epoch floats or None).
    """

    def __init__(self, policy: RecoveryPolicy, state: dict | None = None, *,
                 clock: Callable[[], float] = time.time) -> None:
        """Start fresh, or resume from a dict returned by :meth:`state`.

        A state that cannot be used logs one WARNING and starts fresh; a
        persisted rung missing from the current ladder resumes at the same
        index, clamped to the ladder. Never raises for a bad *state*.
        """
        self.policy = policy
        self._clock = clock
        self._reset()
        if state is not None:
            self._load(state)

    # -- state ---------------------------------------------------------

    def _reset(self) -> None:
        """Back to the bottom rung with nothing used."""
        self._index = 0
        self._attempts = 0
        self._engaged = False
        self._failure_class: str | None = None
        self._quarantined_since: float | None = None
        self._last_reprobe: float | None = None

    def _load(self, state: Any) -> None:
        """Restore from *state*; on any problem warn once and stay fresh."""
        try:
            self._restore(state)
        except (TypeError, ValueError, KeyError) as exc:
            logger.warning("recovery state %r unusable (%s); using a fresh ladder",
                           state, exc)
            self._reset()

    def _restore(self, state: Any) -> None:
        """Strictly parse *state*; raise TypeError/ValueError/KeyError if bad."""
        if not isinstance(state, dict):
            raise TypeError("not a mapping")
        ladder = self.policy.ladder
        rung = state["rung"]
        if rung in ladder:
            index = ladder.index(rung)
        else:
            raw_index = state["rung_index"]
            if isinstance(raw_index, bool) or not isinstance(raw_index, int) or raw_index < 0:
                raise ValueError(f"rung {rung!r} not in ladder and bad rung_index")
            index = min(raw_index, len(ladder) - 1)
            logger.warning("recovery state rung %r not in ladder %r; resuming at %r",
                           rung, ladder, ladder[index])
        attempts = state["attempts"]
        if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 0:
            raise ValueError(f"bad attempts {attempts!r}")
        fc = state.get("failure_class")
        if fc is not None:
            fc = FailureClass(fc).value
        self._index = index
        self._attempts = attempts
        self._engaged = bool(state.get("engaged", attempts > 0 or index > 0))
        self._failure_class = fc
        self._quarantined_since = _opt_float(state.get("quarantined_since"))
        self._last_reprobe = _opt_float(state.get("last_reprobe"))
        if ladder[index] != QUARANTINE:
            self._quarantined_since = self._last_reprobe = None
        elif self._quarantined_since is None and self._engaged:
            self._quarantined_since = self._clock()

    def state(self) -> dict:
        """Return a JSON-safe dict that round-trips through ``Ladder(policy, state)``."""
        return {
            "version": STATE_VERSION,
            "rung": self.policy.ladder[self._index],
            "rung_index": self._index,
            "attempts": self._attempts,
            "engaged": self._engaged,
            "failure_class": self._failure_class,
            "quarantined_since": self._quarantined_since,
            "last_reprobe": self._last_reprobe,
        }

    @property
    def rung(self) -> str:
        """Name of the current rung."""
        return self.policy.ladder[self._index]

    @property
    def quarantined(self) -> bool:
        """True once a failure has put the ladder on ``quarantine`` (until a reset)."""
        return self.rung == QUARANTINE and self._quarantined_since is not None

    # -- transitions ---------------------------------------------------

    def _entry_index(self, fc: FailureClass) -> int:
        """Entry rung index for *fc*: rollback for NOT_FOUND/POST_CHANGE, else restart.

        When the ladder lacks ``rollback``, NOT_FOUND/POST_CHANGE enter at the
        first rung that is not ``restart``; when it lacks ``restart``, other
        classes enter at the bottom.
        """
        ladder = self.policy.ladder
        if fc in (FailureClass.NOT_FOUND, FailureClass.POST_CHANGE):
            if "rollback" in ladder:
                return ladder.index("rollback")
            return next(i for i, r in enumerate(ladder) if r != "restart")
        return ladder.index("restart") if "restart" in ladder else 0

    def _limit(self, rung: str) -> int:
        """Attempts a rung allows: restart_tries, max_older, or one."""
        if rung == "restart":
            return self.policy.restart_tries
        if rung == "older":
            return self.policy.max_older
        return 1

    def _can(self, available: Callable[[str], bool], rung: str) -> bool:
        """Ask the host; a raising callback counts as unavailable (warned)."""
        if rung == QUARANTINE:
            return True
        try:
            return bool(available(rung))
        except Exception as exc:
            logger.warning("recovery: available(%r) raised %r; treating rung as unavailable",
                           rung, exc)
            return False

    def on_failure(self, f: Failure, available: Callable[[str], bool]) -> Decision:
        """Record failure *f* and decide the next action.

        Contract: the target rung is the higher of the current rung and the
        class's entry rung (the ladder never moves down on a failure). A rung
        whose attempts are used up, or that *available* reports the host
        cannot perform, is skipped with a ``rung_skipped`` event (detail
        ``{"reason": "exhausted"|"unavailable"}``); ``quarantine`` is always
        available and unlimited. Events, in order: ``failure``, any
        ``rung_skipped``, ``escalate`` when an engaged ladder moved up, and
        ``quarantine`` on entering quarantine.
        """
        fc = classify(f, self.policy)
        ladder = self.policy.ladder
        events = [_event("failure", f.at, ladder[self._index], self._attempts or None,
                         fc, _failure_detail(f))]
        prev_index, was_engaged = self._index, self._engaged
        index = max(self._index, self._entry_index(fc))
        while True:
            rung = ladder[index]
            used = self._attempts if (index == prev_index and was_engaged) else 0
            if rung == QUARANTINE:
                break
            if used >= self._limit(rung):
                events.append(_event("rung_skipped", f.at, rung, used, fc,
                                     {"reason": "exhausted"}))
            elif not self._can(available, rung):
                events.append(_event("rung_skipped", f.at, rung, used, fc,
                                     {"reason": "unavailable"}))
            else:
                break
            index += 1
        attempt = used + 1
        if was_engaged and index > prev_index:
            events.append(_event("escalate", f.at, rung, attempt, fc,
                                 {"from": ladder[prev_index], "to": rung}))
        if rung == QUARANTINE and self._quarantined_since is None:
            self._quarantined_since = f.at
            events.append(_event("quarantine", f.at, rung, attempt, fc, None))
        self._index, self._attempts = index, attempt
        self._engaged = True
        self._failure_class = fc.value
        return Decision(action=rung, rung=rung, attempt=attempt, failure_class=fc,
                        events=events)

    def on_stable(self, uptime: float) -> list[dict]:
        """Reset after an incarnation ran healthy for ``stable_after``.

        Returns ``[recovered]`` when the ladder was engaged and *uptime* is at
        least ``stable_after``; otherwise changes nothing and returns ``[]``.
        """
        if uptime < self.policy.stable_after or not self._engaged:
            return []
        ev = _event("recovered", self._clock(), self.rung, self._attempts,
                    self._failure_class, {"uptime": uptime})
        self._reset()
        return [ev]

    def on_change(self) -> list[dict]:
        """Reset on a deliberate change; returns ``[rearm]`` when the ladder was engaged, else ``[]``."""
        if not self._engaged:
            return []
        ev = _event("rearm", self._clock(), self.rung, self._attempts,
                    self._failure_class, None)
        self._reset()
        return [ev]

    def reprobe_due(self, now: float) -> bool:
        """True once every ``reprobe_interval`` seconds while quarantined.

        A True result consumes the slot (records *now* as the last reprobe),
        so the next True comes ``reprobe_interval`` after *now*. Always False
        outside quarantine. If *now* is earlier than the last reference time
        (clock stepped back), the schedule re-anchors at *now*.
        """
        if not self.quarantined:
            return False
        last = self._last_reprobe if self._last_reprobe is not None else self._quarantined_since
        if now < last:
            self._last_reprobe = now
            return False
        if now - last < self.policy.reprobe_interval:
            return False
        self._last_reprobe = now
        return True


def _opt_float(raw: Any) -> float | None:
    """None, or *raw* as a finite float; raise ValueError otherwise."""
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw):
        raise ValueError(f"bad time {raw!r}")
    return float(raw)


def _failure_detail(f: Failure) -> dict:
    """JSON-safe description of *f* for the ``failure`` event."""
    return {"exit_code": f.exit_code, "signal": f.signal, "uptime": f.uptime,
            "alive": f.alive, "since_change": f.since_change,
            "spawn_errno": f.spawn_errno}


# -- emit ----------------------------------------------------------------

def emit(events: Iterable[dict], *, events_path: str | os.PathLike | None,
         policy: RecoveryPolicy, service: str | None,
         cwd: str | os.PathLike | None) -> None:
    """Record, log and announce *events*. Never raises.

    Contract: each event is normalised to the keys ``event, at, service,
    rung, attempt, failure_class, detail`` (``service`` filled from
    *service* when missing, ``at`` from :func:`time.time`), appended as one
    JSON line to *events_path* (parents created; file kept to its last 1000
    lines), logged on ``hearthphoenix.recovery`` at WARNING (INFO for
    ``recovered``/``rearm``), and, when ``policy.on_degraded`` is set, the
    hook is started once per event with env ``HP_EVENT=<json>`` and cwd
    *cwd*, in its own session, stdio to ``hook.log`` beside *events_path*,
    without waiting. A step that fails logs a WARNING and the rest go on.
    """
    try:
        _emit(events, events_path, policy, service, cwd)
    except Exception as exc:  # defensive: emit must never raise
        logger.warning("recovery: emit failed (%r); events not fully recorded", exc)


def _emit(events: Iterable[dict], events_path: str | os.PathLike | None,
          policy: RecoveryPolicy, service: str | None,
          cwd: str | os.PathLike | None) -> None:
    """Body of :func:`emit`; each step guards its own failures."""
    normal: list[dict] = []
    try:
        for ev in events:
            if isinstance(ev, dict):
                normal.append(_normalise(ev, service))
            else:
                logger.warning("recovery: event %r is not a dict; skipped", ev)
    except Exception as exc:
        logger.warning("recovery: events %r unusable (%r)", events, exc)
    lines = [_dumps(ev) for ev in normal]
    if events_path is not None:
        _append_capped(Path(events_path), lines)
    hook = getattr(policy, "on_degraded", None)
    for ev, line in zip(normal, lines):
        _log_event(ev)
        if hook:
            _start_hook(hook, line, cwd, events_path)


def _normalise(ev: dict, service: str | None) -> dict:
    """Return *ev* with exactly the standard keys, defaults filled in."""
    out = {key: ev.get(key) for key in EVENT_KEYS}
    if out["service"] is None:
        out["service"] = service
    if out["at"] is None:
        out["at"] = time.time()
    if isinstance(out["failure_class"], FailureClass):
        out["failure_class"] = out["failure_class"].value
    return out


def _dumps(ev: dict) -> str:
    """One-line strict JSON. Never raises: values json cannot encode become
    strings, and a value that still fails (NaN, a reference cycle) is replaced
    by its repr."""
    try:
        return json.dumps(ev, default=str, separators=(",", ":"), allow_nan=False)
    except (ValueError, TypeError):
        safe = {k: (v if isinstance(v, (str, int, bool, type(None))) else repr(v))
                for k, v in ev.items()}
        return json.dumps(safe, separators=(",", ":"))


def _append_capped(path: Path, lines: list[str]) -> None:
    """Append *lines* to *path*, then keep only its last EVENTS_MAX_LINES lines."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("".join(line + "\n" for line in lines))
        with open(path, encoding="utf-8", errors="replace") as fh:
            existing = fh.readlines()
        if len(existing) > EVENTS_MAX_LINES:
            tmp = path.with_name(path.name + ".tmp")
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.writelines(existing[-EVENTS_MAX_LINES:])
            os.replace(tmp, path)
    except OSError as exc:
        logger.warning("recovery: cannot write events file %s: %s", path, exc)


def _log_event(ev: dict) -> None:
    """Log one event at WARNING, or INFO for recovered/rearm."""
    level = logging.INFO if ev["event"] in _INFO_EVENTS else logging.WARNING
    logger.log(level, "recovery %s service=%s rung=%s attempt=%s class=%s detail=%s",
               ev["event"], ev["service"], ev["rung"], ev["attempt"],
               ev["failure_class"], ev["detail"])


def _start_hook(argv: list[str], payload: str, cwd: str | os.PathLike | None,
                events_path: str | os.PathLike | None) -> None:
    """Start the on_degraded hook detached in its own session; warn instead of raising.

    stdout/stderr go to ``hook.log`` beside *events_path* (DEVNULL when there
    is no events path or the log cannot be opened). A 10 s daemon thread reaps
    a quick hook; emit never waits for it."""
    log_fh = None
    if events_path is not None:
        log_path = Path(events_path).parent / "hook.log"
        try:
            log_fh = open(log_path, "ab")
        except OSError as exc:
            logger.warning("recovery: cannot open hook log %s (%s); hook output "
                           "discarded", log_path, exc)
    try:
        out = log_fh if log_fh is not None else subprocess.DEVNULL
        env = dict(os.environ)
        env["HP_EVENT"] = payload
        proc = subprocess.Popen(
            list(argv), cwd=cwd, env=env, start_new_session=True,
            stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
            close_fds=True,
        )
    except Exception as exc:
        logger.warning("recovery: on_degraded hook %r could not start: %s", argv, exc)
        return
    finally:
        if log_fh is not None:
            log_fh.close()
    threading.Thread(target=_reap, args=(proc,), name="hp-recovery-hook-reaper",
                     daemon=True).start()


def _reap(proc: subprocess.Popen) -> None:
    """Wait up to HOOK_WAIT_SECONDS for the hook; a slower hook is left running
    and is reaped later by subprocess's own cleanup or the host's subreaper."""
    try:
        proc.wait(timeout=HOOK_WAIT_SECONDS)
    except Exception:
        pass
