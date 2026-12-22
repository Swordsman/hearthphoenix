"""Tests for WorkerLifecycle pipes, group kill, log hygiene and reset (S5, S6, S9, S10, F15)."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

from hearthphoenix.contracts import ContractViolationError
from hearthphoenix.lifecycle import WorkerLifecycle


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().split(")")[-1].split()[0] != "Z"
    except OSError:
        return False


def _wait_dead(pid: int, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _alive(pid):
            return True
        time.sleep(0.05)
    return False


def _cleanup(proc: subprocess.Popen, extra: list[int] = ()) -> None:
    for pid in extra:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    if proc.poll() is None:
        proc.kill()
    proc.wait()
    for stream in (proc.stdin, proc.stdout):
        if stream is not None:
            stream.close()


@pytest.mark.parametrize("transport", ["pipe", "pipe_adapter"])
def test_pipe_transport_gets_pipes(transport: str) -> None:
    lc = WorkerLifecycle()
    cmd = [sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.readline())"]
    proc = lc.spawn(cmd, {"HEARTH_PHOENIX_TRANSPORT": transport})
    try:
        assert proc.stdin is not None
        assert proc.stdout is not None
        out, _ = proc.communicate(b"ping\n", timeout=5.0)
        assert out == b"ping\n"  # bytes mode
    finally:
        _cleanup(proc)


@pytest.mark.parametrize("config", [{}, {"HEARTH_PHOENIX_TRANSPORT": "socket"}])
def test_non_pipe_transport_no_pipes(config: dict[str, str]) -> None:
    lc = WorkerLifecycle()
    with mock.patch("hearthphoenix.lifecycle.subprocess.Popen") as popen:
        lc.spawn(["true"], config)
    kw = popen.call_args.kwargs
    assert kw["stdin"] is None
    assert kw["stdout"] is subprocess.DEVNULL
    assert kw["stderr"] is subprocess.DEVNULL
    assert kw["start_new_session"] is True


def test_pipe_stderr_follows_log_mode() -> None:
    lc = WorkerLifecycle(log_mode="inherit")
    with mock.patch("hearthphoenix.lifecycle.subprocess.Popen") as popen:
        lc.spawn(["true"], {"HEARTH_PHOENIX_TRANSPORT": "pipe"})
    kw = popen.call_args.kwargs
    assert kw["stdin"] is subprocess.PIPE
    assert kw["stdout"] is subprocess.PIPE
    assert kw["stderr"] is None


def test_spawn_new_session() -> None:
    lc = WorkerLifecycle()
    proc = lc.spawn([sys.executable, "-c", "import time; time.sleep(30)"], {})
    try:
        assert os.getpgid(proc.pid) == proc.pid
        assert os.getsid(proc.pid) == proc.pid
    finally:
        _cleanup(proc)


def test_kill_exited_returns_true_without_signal() -> None:
    lc = WorkerLifecycle()
    proc = lc.spawn([sys.executable, "-c", "pass"], {})
    proc.wait(timeout=5.0)
    assert proc.poll() == 0
    with mock.patch("hearthphoenix.lifecycle.os.killpg") as killpg, mock.patch.object(
        proc, "send_signal"
    ) as send:
        try:
            assert lc.kill(proc, graceful_timeout=0.1) is True
        except ContractViolationError:  # pragma: no cover
            pytest.fail("precondition still present")
    assert killpg.call_count == 0
    assert send.call_count == 0


def test_kill_process_lookup_error_treated_as_gone() -> None:
    lc = WorkerLifecycle()
    proc = lc.spawn([sys.executable, "-c", "import time; time.sleep(30)"], {})
    try:
        with mock.patch(
            "hearthphoenix.lifecycle.os.killpg", side_effect=ProcessLookupError
        ):
            # Simulate a race: the process is already gone when we signal.
            os.kill(proc.pid, signal.SIGKILL)
            proc.wait()
            with mock.patch.object(proc, "poll", return_value=None):
                assert lc.kill(proc, graceful_timeout=0.1) is True
    finally:
        _cleanup(proc)


_GRANDCHILD = (
    "import subprocess, sys, time, signal\n"
    "{ignore}"
    "g = subprocess.Popen([sys.executable, '-c', "
    "'import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)'])\n"
    "print(g.pid, flush=True)\n"
    "time.sleep(60)\n"
)


@pytest.mark.parametrize("leader_ignores", [False, True])
def test_kill_takes_down_grandchild(leader_ignores: bool) -> None:
    lc = WorkerLifecycle()
    ignore = "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n" if leader_ignores else ""
    code = _GRANDCHILD.format(ignore=ignore)
    proc = lc.spawn([sys.executable, "-c", code], {"HEARTH_PHOENIX_TRANSPORT": "pipe"})
    gpid = 0
    try:
        gpid = int(proc.stdout.readline())
        assert _alive(gpid)
        result = lc.kill(proc, graceful_timeout=0.5)
        assert result is (not leader_ignores)
        assert proc.poll() is not None
        assert _wait_dead(gpid)
    finally:
        _cleanup(proc, [gpid] if gpid else [])


def test_log_file_handle_closed_in_parent(tmp_path: Path) -> None:
    lc = WorkerLifecycle(log_mode="file")
    log = tmp_path / "w.log"
    lc._ensure_log_file = lambda: log  # type: ignore[method-assign]
    before = len(os.listdir("/proc/self/fd"))
    proc = lc.spawn([sys.executable, "-c", "print('hi')"], {})
    try:
        after = len(os.listdir("/proc/self/fd"))
        assert after == before
        proc.wait(timeout=5.0)
        assert "hi" in log.read_text()
    finally:
        _cleanup(proc)


def test_reset_is_noop() -> None:
    lc = WorkerLifecycle(log_mode="devnull")
    assert lc.reset() is None
    assert lc.log_mode == "devnull"
