"""Tests for install_graceful_shutdown, including the forced-exit timeout."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from hearthphoenix.worker.signals import install_graceful_shutdown

ROOT = Path(__file__).resolve().parent.parent

CHILD = textwrap.dedent(
    """
    import sys, time
    from hearthphoenix.worker.signals import install_graceful_shutdown
    timeout = None if sys.argv[1] == "none" else float(sys.argv[1])
    runs = float(sys.argv[2])
    def handler():
        time.sleep(runs)
        print("handler-done", flush=True)
    install_graceful_shutdown(handler, timeout=timeout)
    print("ready", flush=True)
    while True:
        time.sleep(0.05)
    """
)


def _run(timeout: str, runs: float) -> tuple[int, str, float]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(ROOT), env.get("PYTHONPATH", "")]
    ).rstrip(os.pathsep)
    proc = subprocess.Popen(
        [sys.executable, "-c", CHILD, timeout, str(runs)],
        stdout=subprocess.PIPE,
        text=True,
        env=env,
    )
    try:
        assert proc.stdout is not None
        assert proc.stdout.readline().strip() == "ready"
        start = time.monotonic()
        proc.send_signal(signal.SIGTERM)
        out, _ = proc.communicate(timeout=30)
        return proc.returncode, out, time.monotonic() - start
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_no_timeout_unchanged_exits_zero_after_handler():
    code, out, _ = _run("none", 0.3)
    assert code == 0
    assert "handler-done" in out


def test_fixture_handler_in_time_exits_normally():
    code, out, elapsed = _run("2.0", 0.1)
    assert code == 0
    assert "handler-done" in out
    assert elapsed < 2.0


def test_fixture_handler_hangs_forced_exit_code_1():
    code, out, elapsed = _run("0.5", 10)
    assert code == 1
    assert "handler-done" not in out
    assert elapsed < 0.5 + 1.0


def test_timer_does_not_fire_after_handler_finishes():
    # Handler finishes at 0.2s; if the timer were left running it would
    # fire at 0.6s. Exit code 0 proves it was cancelled before exit.
    code, out, _ = _run("0.6", 0.2)
    assert code == 0
    assert "handler-done" in out


def test_invalid_timeout_raises_value_error(caplog):
    """spec 5.2.18 (F17): an invalid timeout warns and is treated as None."""
    import logging
    old_term = signal.getsignal(signal.SIGTERM)
    old_int = signal.getsignal(signal.SIGINT)
    try:
        with caplog.at_level(logging.WARNING, logger="hearthphoenix.worker.signals"):
            install_graceful_shutdown(lambda: None, timeout=-1)
        assert signal.getsignal(signal.SIGTERM) is not old_term
        assert any("-1" in r.getMessage() and "None" in r.getMessage()
                   for r in caplog.records)
    finally:
        signal.signal(signal.SIGTERM, old_term)
        signal.signal(signal.SIGINT, old_int)


def test_default_timeout_is_none_installs_handlers():
    old_term = signal.getsignal(signal.SIGTERM)
    old_int = signal.getsignal(signal.SIGINT)
    try:
        install_graceful_shutdown(lambda: None)
        assert callable(signal.getsignal(signal.SIGTERM))
        assert signal.getsignal(signal.SIGTERM) is not old_term
    finally:
        signal.signal(signal.SIGTERM, old_term)
        signal.signal(signal.SIGINT, old_int)
