"""Repo-wide pytest configuration: the session leak guard.

At session start a fresh marker is placed in ``HEARTH_PHOENIX_TEST_RUN``;
every process the tests start inherits it, including processes in new
sessions. At session end any surviving process (other than pytest itself)
carrying the marker is killed and the session fails, listing each leak.
On non-Linux platforms the guard is a no-op.
"""

from __future__ import annotations

import logging
import os
import signal
import sys
import uuid

import pytest

logger = logging.getLogger(__name__)

MARKER_ENV = "HEARTH_PHOENIX_TEST_RUN"


def _guard_active() -> bool:
    return sys.platform.startswith("linux") and os.path.isdir("/proc")


def pytest_configure(config: pytest.Config) -> None:
    """Set a fresh per-session marker in the environment."""
    os.environ[MARKER_ENV] = uuid.uuid4().hex


def find_marked_processes(marker: str) -> list[tuple[int, str]]:
    """Return ``(pid, cmdline)`` for live processes whose environ holds *marker*."""
    needle = f"{MARKER_ENV}={marker}".encode()
    me = os.getpid()
    found: list[tuple[int, str]] = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        pid = int(name)
        if pid == me:
            continue
        try:
            with open(f"/proc/{pid}/environ", "rb") as fh:
                env = fh.read().split(b"\0")
            if needle not in env:
                continue
            with open(f"/proc/{pid}/cmdline", "rb") as fh:
                cmd = fh.read().replace(b"\0", b" ").decode(errors="replace").strip()
        except OSError:
            continue
        found.append((pid, cmd))
    return found


def _kill(pid: int) -> None:
    try:
        pgid = os.getpgid(pid)
    except OSError:
        return
    try:
        if pgid == pid and pgid != os.getpgrp():
            os.killpg(pgid, signal.SIGKILL)
        else:
            os.kill(pid, signal.SIGKILL)
    except OSError:
        pass


@pytest.hookimpl(tryfirst=True)
def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Kill marked survivors and fail the session if any were found."""
    marker = os.environ.get(MARKER_ENV)
    if not marker or not _guard_active():
        return
    leaks = find_marked_processes(marker)
    if not leaks:
        return
    for pid, _cmd in leaks:
        _kill(pid)
    lines = "\n".join(f"  pid={pid} cmdline={cmd!r}" for pid, cmd in leaks)
    sys.stderr.write(f"\nLEAK GUARD: {len(leaks)} leaked process(es) killed:\n{lines}\n")
    session.config.stash[_LEAKS_KEY] = lines
    session.exitstatus = pytest.ExitCode.TESTS_FAILED


_LEAKS_KEY = pytest.StashKey[str]()


def pytest_terminal_summary(terminalreporter, exitstatus, config) -> None:
    """Repeat the leak list in the terminal summary."""
    lines = config.stash.get(_LEAKS_KEY, None)
    if lines:
        terminalreporter.section("leak guard", red=True)
        terminalreporter.write_line("leaked processes (killed):\n" + lines)


TEST_TAG_ENV = "HEARTH_PHOENIX_TEST_TAG"


@pytest.fixture
def reap_test_processes(monkeypatch, request):
    """Tag every process started during one test; kill survivors at teardown.

    Survivors fail the test (pids and command lines listed) unless it is
    marked ``hard_kill``, i.e. it deliberately SIGKILLs a bootstrap so
    orphaned children are expected.
    """
    tag = uuid.uuid4().hex
    monkeypatch.setenv(TEST_TAG_ENV, tag)
    yield
    if not _guard_active():
        return
    needle = f"{TEST_TAG_ENV}={tag}".encode()
    import time
    killed: dict[int, str] = {}
    for _ in range(3):
        pids = []
        for name in os.listdir("/proc"):
            if not name.isdigit() or int(name) == os.getpid():
                continue
            try:
                with open(f"/proc/{name}/environ", "rb") as fh:
                    if needle not in fh.read().split(b"\0"):
                        continue
                with open(f"/proc/{name}/cmdline", "rb") as fh:
                    cmd = fh.read().replace(b"\0", b" ").decode(errors="replace").strip()
            except OSError:
                continue
            pids.append(int(name))
            killed.setdefault(int(name), cmd)
        if not pids:
            break
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        time.sleep(0.1)
    if killed and request.node.get_closest_marker("hard_kill") is None:
        lines = "\n".join(f"  pid={p} cmdline={c!r}" for p, c in killed.items())
        pytest.fail(f"test left {len(killed)} process(es) behind (killed):\n{lines}",
                    pytrace=False)
