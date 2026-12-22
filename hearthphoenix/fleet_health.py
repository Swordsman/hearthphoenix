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
