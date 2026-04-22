"""Tests for CrashLoopDetector."""

from __future__ import annotations

import time

import pytest

from hearthphoenix.health import CrashLoopDetector


def test_give_up_isolation():
    """CrashLoopDetector.give_up() returns True only after max_restarts."""
    detector = CrashLoopDetector(
        threshold=3, window_seconds=30.0, max_restarts=3, restart_window_seconds=30.0
    )
    assert detector.give_up() is False
    detector.record_restart()
    assert detector.give_up() is False
    detector.record_restart()
    assert detector.give_up() is False
    detector.record_restart()
    assert detector.give_up() is True


def test_give_up_resets_after_window():
    detector = CrashLoopDetector(
        threshold=3,
        window_seconds=1.0,
        max_restarts=2,
        restart_window_seconds=0.5,
    )
    detector.record_restart()
    detector.record_restart()
    assert detector.give_up() is True
    time.sleep(0.6)
    assert detector.give_up() is False


def test_crash_count_does_not_mutate_state():
    detector = CrashLoopDetector(threshold=3, window_seconds=30.0)
    detector.record_crash()
    detector.record_crash()
    count1 = detector.crash_count
    count2 = detector.crash_count
    assert count1 == 2
    assert count2 == 2


def test_restart_count_does_not_mutate_state():
    detector = CrashLoopDetector(
        threshold=3, window_seconds=30.0, max_restarts=10, restart_window_seconds=30.0
    )
    detector.record_restart()
    detector.record_restart()
    count1 = detector.restart_count
    count2 = detector.restart_count
    assert count1 == 2
    assert count2 == 2


def test_reset_clears_all():
    detector = CrashLoopDetector(
        threshold=3, window_seconds=30.0, max_restarts=2, restart_window_seconds=30.0
    )
    detector.record_crash()
    detector.record_restart()
    detector.record_restart()
    assert detector.give_up() is True
    detector.reset()
    assert detector.crash_count == 0
    assert detector.restart_count == 0
    assert detector.give_up() is False
