"""Shared integration test fixtures."""

from __future__ import annotations

import pytest

from hearthphoenix.supervisor import Supervisor


@pytest.fixture(autouse=True)
def cleanup_supervisors():
    """Automatically stop any supervisors started during an integration test.

    This prevents worker processes from leaking when a test fails or
    raises an exception before it reaches the manual ``sup.stop()`` call.
    """
    original_start = Supervisor.start
    instances: list[Supervisor] = []

    def _patched_start(self, *args, **kwargs):
        instances.append(self)
        return original_start(self, *args, **kwargs)

    Supervisor.start = _patched_start
    yield
    Supervisor.start = original_start
    for sup in instances:
        try:
            if getattr(sup, "_started", False):
                sup.stop()
        except Exception:
            pass
