"""Unit tests for DaemonWrapper."""

import time
from unittest.mock import MagicMock

import pytest

from hearthphoenix.health import HealthResult, HealthStatus
from hearthphoenix.wrappers import DaemonWrapper
from hearthphoenix.wrappers.protocol import InterfaceDirection, Message


class FakeAdapter:
    def __init__(self, name, direction=InterfaceDirection.BIDIRECTIONAL):
        self.name = name
        self._direction = direction
        self.started = False
        self.stopped = False
        self._connected = False
        self._handler = None

    def configure(self):
        return {}

    def start(self):
        self.started = True
        self._connected = True

    def stop(self):
        self.stopped = True
        self._connected = False

    def send(self, message, timeout=30.0):
        return Message(action="echo", payload=message.payload)

    def health_check(self, timeout):
        return HealthResult(status=HealthStatus.HEALTHY, message="ok")

    def is_connected(self):
        return self._connected

    @property
    def direction(self):
        return self._direction

    @property
    def supports_passthrough(self):
        return True

    def set_request_handler(self, handler):
        self._handler = handler


class TestDaemonWrapper:
    def test_start_stop(self):
        backend = FakeAdapter("backend", InterfaceDirection.BACKEND)
        fe = FakeAdapter("fe1", InterfaceDirection.FRONTEND)
        wrapper = DaemonWrapper(daemon_cmd=["sleep", "10"], backend=backend, frontends=[fe], manage_daemon=False)
        wrapper.start()
        assert wrapper.state == "running"
        assert backend.started
        assert fe.started
        wrapper.stop()
        assert wrapper.state == "cold"
        assert backend.stopped
        assert fe.stopped

    def test_status(self):
        backend = FakeAdapter("backend", InterfaceDirection.BACKEND)
        fe = FakeAdapter("fe1", InterfaceDirection.FRONTEND)
        wrapper = DaemonWrapper(daemon_cmd=[], backend=backend, frontends=[fe], manage_daemon=False)
        wrapper.start()
        status = wrapper.status()
        assert status["state"] == "running"
        assert status["started"] is True
        assert status["backend_health"]["status"] == "healthy"
        assert "fe1" in status["frontends"]
        wrapper.stop()

    def test_toggle_frontend(self):
        backend = FakeAdapter("backend", InterfaceDirection.BACKEND)
        fe1 = FakeAdapter("fe1", InterfaceDirection.FRONTEND)
        fe2 = FakeAdapter("fe2", InterfaceDirection.FRONTEND)
        wrapper = DaemonWrapper(daemon_cmd=[], backend=backend, frontends=[fe1, fe2], manage_daemon=False)
        wrapper.start()
        assert fe1.is_connected()
        assert fe2.is_connected()
        wrapper.toggle_frontend("fe1", enabled=False)
        assert not fe1.is_connected()
        assert fe2.is_connected()
        wrapper.toggle_frontend("fe1", enabled=True)
        assert fe1.is_connected()
        wrapper.stop()

    def test_toggle_unknown_raises(self):
        backend = FakeAdapter("backend", InterfaceDirection.BACKEND)
        wrapper = DaemonWrapper(daemon_cmd=[], backend=backend, frontends=[], manage_daemon=False)
        with pytest.raises(KeyError):
            wrapper.toggle_frontend("nope", enabled=True)

    def test_custom_health_check(self):
        backend = FakeAdapter("backend", InterfaceDirection.BACKEND)
        wrapper = DaemonWrapper(
            daemon_cmd=[],
            backend=backend,
            frontends=[],
            health_check=lambda: HealthResult(status=HealthStatus.DEGRADED, message="custom"),
            manage_daemon=False,
        )
        wrapper.start()
        status = wrapper.status()
        assert status["backend_health"]["status"] == "degraded"
        assert status["backend_health"]["message"] == "custom"
        wrapper.stop()

    def test_file_monitor_in_status(self, tmp_path):
        from hearthphoenix.wrappers.health_monitor import FileHealthMonitor
        path = tmp_path / "hb.json"
        path.write_text('{"status": "ok"}')
        backend = FakeAdapter("backend", InterfaceDirection.BACKEND)
        monitor = FileHealthMonitor(str(path), stale_timeout=30.0)
        wrapper = DaemonWrapper(daemon_cmd=[], backend=backend, frontends=[], file_monitor=monitor, manage_daemon=False)
        wrapper.start()
        status = wrapper.status()
        assert status["file_monitor"]["status"] == "healthy"
        wrapper.stop()

    def test_stop_before_start(self):
        backend = FakeAdapter("backend", InterfaceDirection.BACKEND)
        fe = FakeAdapter("fe1", InterfaceDirection.FRONTEND)
        wrapper = DaemonWrapper(daemon_cmd=[], backend=backend, frontends=[fe], manage_daemon=False)
        # Should not raise
        wrapper.stop()
        assert wrapper.state == "cold"


# ── D1 / D2 / D7 ─────────────────────────────────────────────────────


class PipeLikeBackend(FakeAdapter):
    def __init__(self):
        super().__init__("pipe-backend", InterfaceDirection.BACKEND)
        self.bound = []

    def set_process(self, proc):
        self.bound.append(proc)


def _proc(alive=True, code=None):
    proc = MagicMock()
    proc.poll.return_value = None if alive else code
    proc.returncode = code
    proc.pid = 4242
    return proc


def _wait_for(pred, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


class Scripted:
    """Health check returning scripted statuses, then the last one forever."""

    def __init__(self, statuses):
        self.statuses = list(statuses)
        self.calls = 0

    def __call__(self):
        idx = min(self.calls, len(self.statuses) - 1)
        self.calls += 1
        return HealthResult(status=self.statuses[idx], message=f"scripted {idx}")


class TestDefaultLifecycle:
    def test_manage_true_creates_worker_lifecycle(self):
        from hearthphoenix.lifecycle import WorkerLifecycle
        w = DaemonWrapper(daemon_cmd=["x"], backend=FakeAdapter("b"), frontends=[])
        assert w.manage_daemon is True
        assert isinstance(w.lifecycle, WorkerLifecycle)

    def test_manage_true_spawns_and_kills(self):
        lc = MagicMock()
        proc = _proc()
        lc.spawn.return_value = proc
        w = DaemonWrapper(daemon_cmd=["d"], backend=FakeAdapter("b"), frontends=[], lifecycle=lc)
        w.start()
        lc.spawn.assert_called_once_with(["d"], {})
        assert w.status()["daemon_pid"] == 4242
        w.stop()
        lc.kill.assert_called_once()
        assert lc.kill.call_args[0][0] is proc

    def test_manage_false_starts_and_kills_nothing(self):
        lc = MagicMock()
        w = DaemonWrapper(
            daemon_cmd=["d"], backend=FakeAdapter("b"), frontends=[], lifecycle=lc,
            manage_daemon=False,
        )
        w.start()
        assert w.state == "running"
        w.stop()
        lc.spawn.assert_not_called()
        lc.kill.assert_not_called()

    def test_manage_false_without_lifecycle_creates_none(self):
        w = DaemonWrapper(daemon_cmd=["d"], backend=FakeAdapter("b"), frontends=[], manage_daemon=False)
        assert w.lifecycle is None

    @pytest.mark.parametrize("kw", [{"health_interval": 0}, {"unhealthy_threshold": 0}])
    def test_invalid_params(self, kw, caplog):
        """spec 5.2.18 (F17): bad values warn and use the defaults (5.0, 3)."""
        import logging
        with caplog.at_level(logging.WARNING, logger="hearthphoenix"):
            w = DaemonWrapper(daemon_cmd=[], backend=FakeAdapter("b"), frontends=[],
                              manage_daemon=False, **kw)
        assert (w.health_interval, w.unhealthy_threshold) == (5.0, 3)
        assert any(next(iter(kw)) in r.getMessage() for r in caplog.records)


class TestBackendHealthState:
    def _wrapper(self, check, threshold=3, **kw):
        return DaemonWrapper(
            daemon_cmd=[], backend=FakeAdapter("b", InterfaceDirection.BACKEND), frontends=[],
            manage_daemon=False, health_check=check, health_interval=0.02,
            unhealthy_threshold=threshold, **kw,
        )

    def test_fixture_backend_unhealthy_degrades(self):
        U = HealthStatus.UNHEALTHY
        check = Scripted([U, U, U])
        w = self._wrapper(check, threshold=3)
        w.start()
        try:
            assert _wait_for(lambda: w.state == "degraded")
            assert check.calls >= 3
            assert w.status()["consecutive_health_failures"] >= 3
        finally:
            w.stop()

    def test_below_threshold_stays_running(self):
        U, H = HealthStatus.UNHEALTHY, HealthStatus.HEALTHY
        check = Scripted([U, U, H])
        w = self._wrapper(check, threshold=3)
        states = []
        w.start()
        try:
            assert _wait_for(lambda: (states.append(w.state) or check.calls >= 6))
            assert "degraded" not in states
            assert w.status()["consecutive_health_failures"] == 0
        finally:
            w.stop()

    def test_degraded_status_counts_as_failure_and_healthy_recovers(self):
        D, H = HealthStatus.DEGRADED, HealthStatus.HEALTHY
        check = Scripted([D, D, H])
        w = self._wrapper(check, threshold=2)
        seen = []
        w.start()
        try:
            assert _wait_for(lambda: (seen.append(w.state) or check.calls >= 5))
            assert "degraded" in seen
            assert w.state == "running"
            assert w.status()["consecutive_health_failures"] == 0
        finally:
            w.stop()

    def test_exception_counts_as_unhealthy(self):
        def boom():
            raise RuntimeError("down")
        w = self._wrapper(boom, threshold=1)
        w.start()
        try:
            assert _wait_for(lambda: w.state == "degraded")
        finally:
            w.stop()

    def test_backend_health_used_without_custom_check(self):
        backend = FakeAdapter("b", InterfaceDirection.BACKEND)
        backend.health_check = MagicMock(
            return_value=HealthResult(status=HealthStatus.UNHEALTHY, message="x")
        )
        w = DaemonWrapper(
            daemon_cmd=[], backend=backend, frontends=[], manage_daemon=False,
            health_interval=0.02, unhealthy_threshold=2,
        )
        w.start()
        try:
            assert _wait_for(lambda: w.state == "degraded")
            assert backend.health_check.call_args.kwargs.get("timeout") == 2.0
        finally:
            w.stop()

    def test_unrecoverable_never_left_by_health(self):
        # spec 5.2.17: "unrecoverable" became "quarantined"; health still
        # never leaves it (only a stable reprobe trial does).
        check = Scripted([HealthStatus.HEALTHY])
        w = self._wrapper(check)
        w.start()
        try:
            w._set_state("quarantined")
            calls = check.calls
            time.sleep(0.2)
            assert w.state == "quarantined"
            assert check.calls == calls
        finally:
            w.stop()

    def test_status_keeps_keys_and_adds_failures(self):
        w = self._wrapper(Scripted([HealthStatus.HEALTHY]))
        status = w.status()
        for key in ("state", "started", "daemon_pid", "daemon_status", "frontends",
                    "backend_health", "file_monitor", "crash_count", "restart_count",
                    "consecutive_health_failures"):
            assert key in status
        assert status["consecutive_health_failures"] == 0


class TestPipeBinding:
    def test_set_process_after_spawn_and_restart(self):
        backend = PipeLikeBackend()
        first, second = _proc(), _proc()
        lc = MagicMock()
        lc.spawn.side_effect = [first, second]
        w = DaemonWrapper(
            daemon_cmd=["d"], backend=backend, frontends=[], lifecycle=lc,
            health_interval=60.0, cooldown_seconds=0.0,
        )
        w.start()
        try:
            assert backend.bound == [first]
            first.poll.return_value = 1
            first.returncode = 1
            assert _wait_for(lambda: backend.bound == [first, second])
            assert w.state == "running"
        finally:
            w.stop()

    def test_max_restarts_unrecoverable(self):
        # spec 5.2.17: exhausting max_restarts now quarantines (with a
        # reprobe scheduled) instead of the terminal "unrecoverable".
        backend = PipeLikeBackend()
        lc = MagicMock()
        lc.spawn.side_effect = lambda cmd, cfg: _proc(alive=False, code=1)
        w = DaemonWrapper(
            daemon_cmd=["d"], backend=backend, frontends=[], lifecycle=lc,
            health_interval=0.02, max_restarts=1, crash_threshold=100, cooldown_seconds=0.0,
            health_check=lambda: HealthResult(status=HealthStatus.HEALTHY, message="ok"),
        )
        w.start()
        try:
            assert _wait_for(lambda: w.state == "quarantined", timeout=8.0)
            time.sleep(0.2)
            assert w.state == "quarantined"
            assert w.status()["recovery"]["quarantined_since"] is not None
        finally:
            w.stop()
