"""Tests for per-operation guarantee matrix, downgrade engine, and integration."""

from __future__ import annotations

import os
import tempfile

import pytest

from hearthphoenix.guarantees import (
    PerOperationGuarantee,
    GuaranteeMatrix,
    DowngradeEngine,
    DowngradeResult,
)


# =========================================================================
# PerOperationGuarantee
# =========================================================================


def test_guarantee_ordering():
    """GUARANTEED > BEST_EFFORT > UNKNOWN > NOT_SUPPORTED."""
    assert PerOperationGuarantee.GUARANTEED > PerOperationGuarantee.BEST_EFFORT
    assert PerOperationGuarantee.BEST_EFFORT > PerOperationGuarantee.UNKNOWN
    assert PerOperationGuarantee.UNKNOWN > PerOperationGuarantee.NOT_SUPPORTED


def test_guarantee_values():
    """Each level has the expected int value."""
    assert PerOperationGuarantee.NOT_SUPPORTED == 0
    assert PerOperationGuarantee.UNKNOWN == 1
    assert PerOperationGuarantee.BEST_EFFORT == 2
    assert PerOperationGuarantee.GUARANTEED == 3


def test_guarantee_repr():
    """Repr includes class, name, and value."""
    r = repr(PerOperationGuarantee.GUARANTEED)
    assert "PerOperationGuarantee" in r
    assert "GUARANTEED" in r
    assert "3" in r


# =========================================================================
# GuaranteeMatrix
# =========================================================================


def test_matrix_all_capabilities():
    """All capabilities → all GUARANTEED where applicable."""
    m = GuaranteeMatrix.compute({"SIGTERM_HANDLER", "HEALTH_CHECK", "STATE_SERIALIZATION"})
    assert m["start"] == PerOperationGuarantee.GUARANTEED
    assert m["stop"] == PerOperationGuarantee.GUARANTEED
    assert m["restart"] == PerOperationGuarantee.GUARANTEED
    assert m["health_check"] == PerOperationGuarantee.GUARANTEED
    assert m["hotswap"] == PerOperationGuarantee.GUARANTEED
    assert m["rollback"] == PerOperationGuarantee.GUARANTEED
    assert m["state_transfer"] == PerOperationGuarantee.GUARANTEED


def test_matrix_no_capabilities():
    """No capabilities → only start and rollback GUARANTEED."""
    m = GuaranteeMatrix.compute(set())
    assert m["start"] == PerOperationGuarantee.GUARANTEED
    assert m["rollback"] == PerOperationGuarantee.GUARANTEED
    assert m["stop"] == PerOperationGuarantee.BEST_EFFORT
    assert m["restart"] == PerOperationGuarantee.BEST_EFFORT
    assert m["health_check"] == PerOperationGuarantee.UNKNOWN
    assert m["hotswap"] == PerOperationGuarantee.UNKNOWN
    assert m["state_transfer"] == PerOperationGuarantee.NOT_SUPPORTED


def test_matrix_partial_sigterm():
    """SIGTERM_HANDLER only → stop/restart GUARANTEED, others not."""
    m = GuaranteeMatrix.compute({"SIGTERM_HANDLER"})
    assert m["stop"] == PerOperationGuarantee.GUARANTEED
    assert m["restart"] == PerOperationGuarantee.GUARANTEED
    assert m["health_check"] == PerOperationGuarantee.UNKNOWN
    assert m["state_transfer"] == PerOperationGuarantee.NOT_SUPPORTED


def test_matrix_partial_health_and_state():
    """HEALTH_CHECK + STATE_SERIALIZATION → correct mixed result."""
    m = GuaranteeMatrix.compute({"HEALTH_CHECK", "STATE_SERIALIZATION"})
    assert m["stop"] == PerOperationGuarantee.BEST_EFFORT
    assert m["health_check"] == PerOperationGuarantee.GUARANTEED
    assert m["hotswap"] == PerOperationGuarantee.GUARANTEED
    assert m["state_transfer"] == PerOperationGuarantee.GUARANTEED


def test_matrix_start_rollback_always_guaranteed():
    """start and rollback are always GUARANTEED regardless of capabilities."""
    for caps in [set(), {"SIGTERM_HANDLER"}, {"HEALTH_CHECK"}, {"STATE_SERIALIZATION"}]:
        m = GuaranteeMatrix.compute(caps)
        assert m["start"] == PerOperationGuarantee.GUARANTEED, f"Failed with caps={caps}"
        assert m["rollback"] == PerOperationGuarantee.GUARANTEED, f"Failed with caps={caps}"


def test_matrix_case_insensitive_capabilities():
    """Capability names are matched case-insensitively."""
    m = GuaranteeMatrix.compute({"sigterm_handler"})
    assert m["stop"] == PerOperationGuarantee.GUARANTEED


def test_matrix_all_operations_present():
    """Matrix contains all 7 operations."""
    m = GuaranteeMatrix.compute(set())
    assert set(m.keys()) == {
        "start", "stop", "restart", "health_check",
        "hotswap", "rollback", "state_transfer",
    }


# =========================================================================
# DowngradeEngine
# =========================================================================


def test_downgrade_sigterm_ignored():
    """SIGTERM ignored → stop downgraded to BEST_EFFORT."""
    m = GuaranteeMatrix.compute({"SIGTERM_HANDLER"})
    assert m["stop"] == PerOperationGuarantee.GUARANTEED
    r = DowngradeEngine.apply(m, {"stop": "sigterm_ignored"})
    assert r.matrix["stop"] == PerOperationGuarantee.BEST_EFFORT
    assert "stop" in r.downgraded


def test_downgrade_health_timeout():
    """Health timeout → health_check downgraded to BEST_EFFORT."""
    m = GuaranteeMatrix.compute({"HEALTH_CHECK"})
    assert m["health_check"] == PerOperationGuarantee.GUARANTEED
    r = DowngradeEngine.apply(m, {"health_check": "health_timeout"})
    assert r.matrix["health_check"] == PerOperationGuarantee.BEST_EFFORT


def test_downgrade_health_500():
    """Health 500 → health_check downgraded to NOT_SUPPORTED."""
    m = GuaranteeMatrix.compute({"HEALTH_CHECK"})
    r = DowngradeEngine.apply(m, {"health_check": "health_500"})
    assert r.matrix["health_check"] == PerOperationGuarantee.NOT_SUPPORTED


def test_downgrade_serialize_raises():
    """serialize raises → state_transfer downgraded to NOT_SUPPORTED."""
    m = GuaranteeMatrix.compute({"STATE_SERIALIZATION"})
    assert m["state_transfer"] == PerOperationGuarantee.GUARANTEED
    r = DowngradeEngine.apply(m, {"state_transfer": "serialize_raises"})
    assert r.matrix["state_transfer"] == PerOperationGuarantee.NOT_SUPPORTED


def test_downgrade_deserialize_raises():
    """deserialize raises → state_transfer downgraded to NOT_SUPPORTED."""
    m = GuaranteeMatrix.compute({"STATE_SERIALIZATION"})
    r = DowngradeEngine.apply(m, {"state_transfer": "deserialize_raises"})
    assert r.matrix["state_transfer"] == PerOperationGuarantee.NOT_SUPPORTED


def test_downgrade_crash_during_transfer():
    """Crash during state transfer → NOT_SUPPORTED + alert."""
    m = GuaranteeMatrix.compute({"STATE_SERIALIZATION"})
    r = DowngradeEngine.apply(m, {"state_transfer": "crash_during_transfer"})
    assert r.matrix["state_transfer"] == PerOperationGuarantee.NOT_SUPPORTED
    assert len(r.alerts) == 1
    assert "CRITICAL" in r.alerts[0]
    assert "state transfer" in r.alerts[0].lower()


def test_downgrade_multiple_simultaneous():
    """Multiple downgrades applied at once."""
    m = GuaranteeMatrix.compute({"SIGTERM_HANDLER", "HEALTH_CHECK", "STATE_SERIALIZATION"})
    r = DowngradeEngine.apply(m, {
        "stop": "sigterm_ignored",
        "health_check": "health_timeout",
        "state_transfer": "crash_during_transfer",
    })
    assert r.matrix["stop"] == PerOperationGuarantee.BEST_EFFORT
    assert r.matrix["health_check"] == PerOperationGuarantee.BEST_EFFORT
    assert r.matrix["state_transfer"] == PerOperationGuarantee.NOT_SUPPORTED
    assert len(r.downgraded) == 3


def test_downgrade_unknown_key_raises():
    """Unknown failure key raises ValueError."""
    m = GuaranteeMatrix.compute(set())
    with pytest.raises(ValueError):
        DowngradeEngine.apply(m, {"unknown_op": "something"})


def test_downgrade_preserves_other_operations():
    """Downgrading one operation doesn't affect others."""
    m = GuaranteeMatrix.compute({"SIGTERM_HANDLER", "HEALTH_CHECK"})
    original_state = m["state_transfer"]
    r = DowngradeEngine.apply(m, {"stop": "sigterm_ignored"})
    assert r.matrix["state_transfer"] == original_state


# =========================================================================
# Supervisor Integration Tests
# =========================================================================


from hearthphoenix.contracts import (
    Contract,
    VerificationReport,
    precondition,
    run_contract_verification,
)


class _MockTransport:
    """Minimal transport mock for supervisor tests."""
    def on_supervisor_start(self): pass
    def on_supervisor_stop(self): pass
    def configure(self): return {}
    def health_check(self, timeout):
        from hearthphoenix.health import HealthResult, HealthStatus
        return HealthResult(status=HealthStatus.HEALTHY)
    def is_connected(self): return True
    def set_process(self, p): pass


class _MockSnapshots:
    def snapshot(self, path, label): return None
    def promote(self, snap): pass
    def get_safe_path(self): return None
    def list_snapshots(self): return []


class _MockLifecycle:
    def spawn(self, cmd, config):
        import subprocess
        return subprocess.Popen(["sleep", "0.1"])
    def kill(self, proc, graceful_timeout):
        if proc.poll() is None:
            proc.kill()
    def await_healthy(self, check, timeout, retries):
        from hearthphoenix.health import HealthResult, HealthStatus
        return HealthResult(status=HealthStatus.HEALTHY)
    def rollback_and_restart(self, safe, path, cmd, config):
        import subprocess
        return subprocess.Popen(["sleep", "0.1"])


def test_supervisor_status_without_verification():
    """supervisor.status() shows UNKNOWN and not_run when no verification."""
    from hearthphoenix.supervisor import Supervisor

    s = Supervisor(
        transport=_MockTransport(),
        snapshot_manager=_MockSnapshots(),
        lifecycle=_MockLifecycle(),
    )
    st = s.status()
    assert st["verification_status"] == "not_run"
    assert st["per_operation_guarantees"]["start"] == "UNKNOWN"
    assert st["per_operation_guarantees"]["stop"] == "UNKNOWN"


def test_supervisor_status_with_verification_report():
    """supervisor.status() includes per-operation guarantees from report."""
    from hearthphoenix.supervisor import Supervisor

    s = Supervisor(
        transport=_MockTransport(),
        snapshot_manager=_MockSnapshots(),
        lifecycle=_MockLifecycle(),
    )
    s._verification_report = VerificationReport(
        worker_path="/tmp/test.py",
        worker_hash="abc123",
        verified={"stop": True, "health_check": False},
        errors={"health_check": "test error"},
        unverified_operations=["health_check"],
        matrix={
            "start": "GUARANTEED", "stop": "GUARANTEED",
            "restart": "UNKNOWN", "health_check": "BEST_EFFORT",
            "hotswap": "UNKNOWN", "rollback": "GUARANTEED",
            "state_transfer": "UNKNOWN",
        },
        downgraded={},
    )
    st = s.status()
    assert st["verification_status"] == "partial"
    assert st["per_operation_guarantees"]["stop"] == "GUARANTEED"
    assert st["per_operation_guarantees"]["health_check"] == "BEST_EFFORT"
    assert st["contracts_verified"] == 1
    assert st["contracts_unverified"] == 1


def test_supervisor_status_all_verified():
    """supervisor.status() shows all_verified when all contracts pass."""
    from hearthphoenix.supervisor import Supervisor

    s = Supervisor(
        transport=_MockTransport(),
        snapshot_manager=_MockSnapshots(),
        lifecycle=_MockLifecycle(),
    )
    s._verification_report = VerificationReport(
        worker_path="/tmp/test.py",
        worker_hash="abc123",
        verified={"stop": True, "health_check": True},
        errors={},
        unverified_operations=[],
        matrix={
            "start": "GUARANTEED", "stop": "GUARANTEED",
            "restart": "UNKNOWN", "health_check": "GUARANTEED",
            "hotswap": "UNKNOWN", "rollback": "GUARANTEED",
            "state_transfer": "UNKNOWN",
        },
        downgraded={},
    )
    st = s.status()
    assert st["verification_status"] == "all_verified"


def test_supervisor_backward_compatible_non_worker_contract():
    """Non-WorkerContract workers are unaffected — verification skipped."""
    from hearthphoenix.supervisor import Supervisor

    s = Supervisor(
        transport=_MockTransport(),
        snapshot_manager=_MockSnapshots(),
        lifecycle=_MockLifecycle(),
        worker_cmd=["echo", "test"],
        worker_path=None,
    )
    # Should not raise — no worker_path means verification is skipped
    st = s.status()
    assert st["verification_status"] == "not_run"
    assert st["contracts_verified"] == 0
