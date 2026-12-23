"""Tests for WorkerApp health normalization, decorators and start() guards."""

from __future__ import annotations

import json
import signal
import threading

import pytest

import hearthphoenix.worker as worker_pkg
from hearthphoenix.health import HealthResult, HealthStatus
from hearthphoenix.worker.app import WorkerApp, normalize_health
from hearthphoenix.worker.endpoints import NullEndpoint

H, U = HealthStatus.HEALTHY, HealthStatus.UNHEALTHY
_given = HealthResult(HealthStatus.DEGRADED, "given")


def _boom():
    raise RuntimeError("probe failed")


ROWS = [
    # (id, health fn or None for "no function", expected status, expected message or None)
    ("healthresult", lambda: _given, HealthStatus.DEGRADED, "given"),
    ("true", lambda: True, H, None),
    ("none", lambda: None, H, None),
    ("false", lambda: False, U, None),
    ("dict-ok", lambda: {"status": "ok"}, H, json.dumps({"status": "ok"})),
    ("dict-healthy", lambda: {"status": "healthy"}, H, json.dumps({"status": "healthy"})),
    ("dict-other", lambda: {"status": "bad", "n": 1}, U, json.dumps({"status": "bad", "n": 1})),
    ("dict-no-status", lambda: {"load": 3}, H, None),
    ("exception", _boom, U, "probe failed"),
    ("no-function", None, H, "ok"),
]


@pytest.mark.parametrize("fn,status,message", [r[1:] for r in ROWS], ids=[r[0] for r in ROWS])
def test_health_normalization_table(fn, status, message):
    app = WorkerApp()
    if fn is not None:
        app.health_check(fn)
    result = app.health()
    assert result.status is status
    if message is not None:
        assert result.message == message
    app.stopping.set()
    stopped = app.health()
    assert stopped.status is U and stopped.message == "stopping"


def test_normalize_health_passes_healthresult_through():
    assert normalize_health(_given) is _given


def test_stopping_is_threading_event():
    app = WorkerApp()
    assert isinstance(app.stopping, threading.Event)
    assert not app.stopping.is_set()


def test_decorators_register_functions():
    app = WorkerApp()

    @app.health_check
    def health():
        return {"status": "ok"}

    @app.run
    def main():
        pass

    @app.shutdown
    def shutdown():
        pass

    @app.on_message
    def msg(action, payload):
        return {}

    assert app._health_fn is health
    assert app._run_fn is main
    assert app._shutdown_fn is shutdown
    assert app._message_fn is msg


def test_start_without_run_raises_after_stopping_endpoint(monkeypatch):
    monkeypatch.setenv("HEARTH_PHOENIX_TRANSPORT", "cli")
    stopped = []
    monkeypatch.setattr(NullEndpoint, "stop", lambda self: stopped.append(self))
    old_term = signal.getsignal(signal.SIGTERM)
    old_int = signal.getsignal(signal.SIGINT)
    try:
        app = WorkerApp()
        with pytest.raises(RuntimeError, match="No @run decorated function registered"):
            app.start()
    finally:
        signal.signal(signal.SIGTERM, old_term)
        signal.signal(signal.SIGINT, old_int)
    assert stopped


def test_unknown_transport_raises_value_error(monkeypatch, caplog):
    """spec 5.2.18 (F17): an unknown transport no longer raises; it warns,
    serves the default rest endpoint and runs the worker."""
    import logging
    from tests.helpers import free_port
    monkeypatch.setenv("HEARTH_PHOENIX_TRANSPORT", "bogus")
    monkeypatch.setenv("HEARTH_PHOENIX_REST_PORT", str(free_port()))
    old_term = signal.getsignal(signal.SIGTERM)
    old_int = signal.getsignal(signal.SIGINT)
    ran = []
    app = WorkerApp()
    app.run(lambda: ran.append(True))
    try:
        with caplog.at_level(logging.WARNING, logger="hearthphoenix.worker.endpoints"):
            with pytest.raises(SystemExit) as ei:
                app.start()
        assert ei.value.code == 0 and ran == [True]
        assert any("bogus" in r.getMessage() and "'rest'" in r.getMessage()
                   for r in caplog.records)
    finally:
        signal.signal(signal.SIGTERM, old_term)
        signal.signal(signal.SIGINT, old_int)


def test_package_exports():
    for name in ("WorkerApp", "normalize_health", "endpoint_from_env",
                 "WorkerEndpoint", "install_graceful_shutdown"):
        assert name in worker_pkg.__all__
        assert hasattr(worker_pkg, name)
