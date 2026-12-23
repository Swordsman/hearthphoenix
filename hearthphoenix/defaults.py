"""Defaults for missing or unusable settings (spec 5.2.18, F17).

A missing, unset or unusable setting never blocks, raises or exits: the
caller picks the sensible default from context, logs one WARNING naming the
setting and the value chosen, and carries on. This module holds the shared
pieces: the private runtime directory used for default FIFO, state, socket
and heartbeat paths, and a lenient number check.
"""

from __future__ import annotations

import logging
import math
import os
import stat
import tempfile
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: Longest path an AF_UNIX socket address can hold on Linux (sun_path minus NUL).
UNIX_PATH_MAX = 107


def _private_dir_ok(path: Path) -> bool:
    """True when *path* is a real directory owned by us with mode 0700."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return (stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid()
            and stat.S_IMODE(st.st_mode) & 0o077 == 0)


def ensure_private_dir(path: Path) -> Path | None:
    """Create *path* (0700) if needed; return it when it is safe to use, else None.

    "Safe" means a real directory (not a symlink) owned by the current user
    and not readable or writable by anyone else, so no other user can plant
    or intercept a FIFO, socket or state file there.
    """
    try:
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError:
        return None
    if not _private_dir_ok(path):
        try:
            st = os.lstat(path)
            if stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid():
                os.chmod(path, 0o700)
        except OSError:
            return None
    return path if _private_dir_ok(path) else None


def runtime_base() -> Path:
    """``${XDG_RUNTIME_DIR:-/tmp}/hearthphoenix-<uid>``, created 0700.

    An empty ``XDG_RUNTIME_DIR`` counts as unset. When that directory cannot
    be made private (another user owns it, it is a symlink, it is not
    writable), a fresh ``mkdtemp`` directory is used instead, after one
    WARNING; this never raises.
    """
    root = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    base = Path(root) / f"hearthphoenix-{os.getuid()}"
    if ensure_private_dir(base) is not None:
        return base
    fresh = Path(tempfile.mkdtemp(prefix=f"hearthphoenix-{os.getuid()}-"))
    logger.warning("runtime directory %s is not private to this user; using %s",
                   base, fresh)
    return fresh


def default_run_dir(name: str) -> Path:
    """Private per-process run dir ``<runtime_base>/<name>-<pid>`` (0700)."""
    safe = (name or "hearthphoenix").replace(os.sep, "_") or "hearthphoenix"
    path = runtime_base() / f"{safe}-{os.getpid()}"
    if ensure_private_dir(path) is None:
        path = Path(tempfile.mkdtemp(prefix=f"{safe}-{os.getpid()}-"))
    return path


def default_socket_path(directory: Path | None = None) -> str:
    """``<directory or runtime_base>/worker-<pid>.sock``, kept within AF_UNIX limits.

    A path too long for a Unix socket address falls back to a short
    ``mkdtemp`` directory under ``/tmp``.
    """
    base = directory if directory is not None else runtime_base()
    path = str(Path(base) / f"worker-{os.getpid()}.sock")
    if len(os.fsencode(path)) > UNIX_PATH_MAX:
        short = tempfile.mkdtemp(prefix="hp-", dir="/tmp")
        path = os.path.join(short, f"worker-{os.getpid()}.sock")
    return path


def number_setting(name: str, value: Any, default: float, *, integer: bool = False,
                   minimum: float = 0.0, allow_equal: bool = True) -> Any:
    """Return *value* as a number, or *default* with one WARNING when unusable.

    None means the default silently. Numeric strings are parsed; booleans,
    non-finite numbers, non-integers when *integer* is set, and values below
    *minimum* (or equal to it when *allow_equal* is False) are unusable.
    *name* names the setting in the warning.
    """
    if value is None:
        return default
    number: Any = None
    if not isinstance(value, bool):
        try:
            number = float(value)
        except (TypeError, ValueError):
            number = None
    if number is not None and math.isfinite(number):
        if integer:
            number = int(number) if number == int(number) else None
        if number is not None and (number > minimum or (allow_equal and number == minimum)):
            return number if integer else float(number)
    bound = ">=" if allow_equal else ">"
    kind = "an integer" if integer else "a number"
    logger.warning("%s=%r is not %s %s %s; using %r",
                   name, value, kind, bound, minimum, default)
    return default
