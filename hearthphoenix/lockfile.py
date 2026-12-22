"""Shared procid-stamped lock helper backing ``owner.lock`` and ``watch.lock``.

A lock file holds ``{"pid", "start_jiffies", "token"}``, written atomically
(temp file + ``os.rename`` in the same directory). Claiming reconciles on
connect: a lock whose recorded procid is dead is stale and claimable; a lock
whose procid is alive is claimable only by the same token (re-claim by the same
instance). Staleness is the release mechanism; :func:`release` and
:func:`release_at_exit` are best-effort niceties and never load-bearing.
"""

from __future__ import annotations

import atexit
import json
import logging
import os
import tempfile
import uuid

from .procid import proc_start_jiffies, same_process

logger = logging.getLogger(__name__)

Procid = tuple[int, int | None]


def current_procid() -> Procid:
    """The calling process's procid ``(pid, start_jiffies)``."""
    pid = os.getpid()
    return (pid, proc_start_jiffies(pid))


def new_token() -> str:
    """A fresh per-instance token (uuid4 hex)."""
    return uuid.uuid4().hex


def read_lock(path: str | os.PathLike[str]) -> dict | None:
    """The lock record at *path*, or None if absent or corrupt (claimable)."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        logger.warning("lock file %s unreadable (%s); treating as absent", path, exc)
        return None
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("pid"), int)
        or not isinstance(data.get("start_jiffies"), (int, type(None)))
        or not isinstance(data.get("token"), str)
    ):
        logger.warning("lock file %s malformed; treating as absent", path)
        return None
    return data


def is_stale(record: dict | None) -> bool:
    """True when *record* is absent/corrupt or its procid is no longer alive."""
    if record is None:
        return True
    start = record["start_jiffies"]
    if start is None:
        # No identity recorded: cannot rule out PID reuse, treat as alive only
        # if the pid exists.
        return proc_start_jiffies(record["pid"]) is None
    return not same_process(record["pid"], start)


def _write_atomic(path: str, record: dict) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".lock-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(record, fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.rename(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def claim(path: str | os.PathLike[str], procid: Procid, token: str) -> bool:
    """Claim the lock at *path* for *procid* with *token*.

    Returns True (claimed) when the lock is absent, corrupt, stale (recorded
    procid dead) or already held by the same token; returns False (refused)
    when the recorded procid is alive and the token differs, even if the
    procid is the caller's own.
    """
    if not isinstance(token, str) or not token:
        raise ValueError(f"lock token must be a non-empty str, got {token!r}")
    pid, start = procid
    if not isinstance(pid, int) or pid <= 0:
        raise ValueError(f"invalid procid pid {pid!r}")
    path = os.fspath(path)
    record = read_lock(path)
    if record is not None and not is_stale(record):
        if record["token"] != token:
            logger.info(
                "lock %s refused: held by live pid %s (token differs)", path, record["pid"]
            )
            return False
    elif record is not None:
        logger.info("lock %s stale (pid %s dead); reclaiming", path, record["pid"])
    _write_atomic(path, {"pid": pid, "start_jiffies": start, "token": token})
    return True


def release(path: str | os.PathLike[str], token: str) -> None:
    """Best-effort delete of the lock at *path* if it still carries *token*.

    Never raises: staleness, not deletion, is the release mechanism.
    """
    try:
        record = read_lock(path)
        if record is not None and record["token"] == token:
            os.unlink(path)
    except Exception as exc:  # noqa: BLE001 - best effort by design
        logger.debug("best-effort release of %s failed: %s", path, exc)


def release_at_exit(path: str | os.PathLike[str], token: str) -> None:
    """Register a best-effort :func:`release` of *path* at interpreter exit."""
    atexit.register(release, os.fspath(path), token)
