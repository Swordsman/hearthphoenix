"""Tests for the contract system."""

from __future__ import annotations

import os

import pytest

from hearthphoenix.contracts import (
    Contract,
    ContractViolationError,
    invariant,
    postcondition,
    precondition,
)


def test_precondition_passes():
    class Foo(Contract):
        @precondition(lambda self, x: x > 0)
        def method(self, x: int) -> int:
            return x * 2

    assert Foo().method(5) == 10


def test_precondition_fails():
    class Foo(Contract):
        @precondition(lambda self, x: x > 0)
        def method(self, x: int) -> int:
            return x * 2

    with pytest.raises(ContractViolationError):
        Foo().method(-1)


def test_postcondition_passes():
    class Foo(Contract):
        @postcondition(lambda result, self, x: result > 0)
        def method(self, x: int) -> int:
            return x + 1

    assert Foo().method(1) == 2


def test_postcondition_fails():
    class Foo(Contract):
        @postcondition(lambda result, self, x: result > 0)
        def method(self, x: int) -> int:
            return -1

    with pytest.raises(ContractViolationError):
        Foo().method(1)


def test_invariant_passes():
    class Foo(Contract):
        def __init__(self):
            self.value = 1

        @invariant(lambda self: self.value > 0)
        def method(self) -> None:
            self.value = 2

    Foo().method()


def test_invariant_fails_before():
    class Foo(Contract):
        def __init__(self):
            self.value = -1

        @invariant(lambda self: self.value > 0)
        def method(self) -> None:
            pass

    with pytest.raises(ContractViolationError):
        Foo().method()


def test_invariant_fails_after():
    class Foo(Contract):
        def __init__(self):
            self.value = 1

        @invariant(lambda self: self.value > 0)
        def method(self) -> None:
            self.value = -1

    with pytest.raises(ContractViolationError):
        Foo().method()


def test_invariant_rejects_staticmethod():
    with pytest.raises(TypeError):
        class Foo(Contract):
            @invariant(lambda self: True)
            @staticmethod
            def method() -> None:
                pass


def test_invariant_rejects_classmethod():
    with pytest.raises(TypeError):
        class Foo(Contract):
            @invariant(lambda self: True)
            @classmethod
            def method(cls) -> None:
                pass


# Gap 1.11: Contracts can be disabled via env var


def test_contracts_disabled_via_env(monkeypatch):
    monkeypatch.setenv("HEARTH_PHOENIX_CONTRACTS", "off")

    class Foo(Contract):
        @precondition(lambda self, x: x > 0)
        def method(self, x: int) -> int:
            return x * 2

    # Should NOT raise even with invalid input
    assert Foo().method(-1) == -2


def test_contracts_disabled_zero(monkeypatch):
    monkeypatch.setenv("HEARTH_PHOENIX_CONTRACTS", "0")

    class Foo(Contract):
        @postcondition(lambda result, self, x: result > 0)
        def method(self, x: int) -> int:
            return -1

    # Should NOT raise even with invalid output
    assert Foo().method(1) == -1


def test_contracts_disabled_invariant(monkeypatch):
    monkeypatch.setenv("HEARTH_PHOENIX_CONTRACTS", "off")

    class Foo(Contract):
        def __init__(self):
            self.value = 1

        @invariant(lambda self: self.value > 0)
        def method(self) -> None:
            self.value = -1

    # Should NOT raise even though invariant is violated after
    Foo().method()


# ---------------------------------------------------------------------------
# Phase 2: WorkerContract & @contract decorator
# ---------------------------------------------------------------------------


from hearthphoenix.contracts import (
    Operation,
    WorkerContract,
    contract,
)


def test_operation_enum_all_values():
    """Operation enum has all 7 values from the checklist."""
    ops = list(Operation)
    assert len(ops) == 7
    labels = {op.label for op in ops}
    assert labels == {
        "start", "stop", "restart", "health_check",
        "hotswap", "rollback", "state_transfer",
    }


def test_operation_required_capability():
    """Each Operation carries correct required_capability."""
    assert Operation.START.required_capability is None
    assert Operation.STOP.required_capability == "SIGTERM_HANDLER"
    assert Operation.RESTART.required_capability == "SIGTERM_HANDLER"
    assert Operation.HEALTH_CHECK.required_capability == "HEALTH_CHECK"
    assert Operation.HOTSWAP.required_capability == "HEALTH_CHECK"
    assert Operation.ROLLBACK.required_capability is None
    assert Operation.STATE_TRANSFER.required_capability == "STATE_SERIALIZATION"


def test_worker_contract_declaration():
    """WorkerContract subclass can declare @contract methods."""

    class MyWorker(WorkerContract):
        @contract(Operation.STOP)
        def stop(self):
            return "stopped"

        @contract(Operation.HEALTH_CHECK)
        def health(self):
            return "ok"

    w = MyWorker()
    stop_fn = w.get_contract(Operation.STOP)
    health_fn = w.get_contract(Operation.HEALTH_CHECK)

    assert stop_fn is not None
    assert health_fn is not None
    assert w.get_contract(Operation.START) is None
    assert stop_fn() == "stopped"
    assert health_fn() == "ok"


def test_contract_registry_is_isolated_per_subclass():
    """Each WorkerContract subclass has its own isolated registry."""

    class WorkerA(WorkerContract):
        @contract(Operation.STOP)
        def stop(self):
            return "A"

    class WorkerB(WorkerContract):
        @contract(Operation.STOP)
        def stop(self):
            return "B"

    wa = WorkerA()
    wb = WorkerB()
    assert wa.get_contract(Operation.STOP)() == "A"
    assert wb.get_contract(Operation.STOP)() == "B"
    # Sibling should not have each other's contracts
    assert wa.get_contract(Operation.HEALTH_CHECK) is None
    assert wb.get_contract(Operation.HEALTH_CHECK) is None


def test_contract_decorator_rejects_non_operation():
    """@contract() raises TypeError if arg is not an Operation."""
    with pytest.raises(TypeError):
        @contract("not_a_validation_op")
        def bad():
            pass


def test_contract_multiple_operations():
    """Multiple @contract decorators on different methods work correctly."""

    class MultiWorker(WorkerContract):
        @contract(Operation.STOP)
        def stop(self):
            return True

        @contract(Operation.HEALTH_CHECK)
        def health(self):
            return "healthy"

        @contract(Operation.STATE_TRANSFER)
        def serialize(self):
            return "data"

    w = MultiWorker()
    assert w.get_contract(Operation.STOP)() is True
    assert w.get_contract(Operation.HEALTH_CHECK)() == "healthy"
    assert w.get_contract(Operation.STATE_TRANSFER)() == "data"


def test_operation_label_property():
    """Operation.label returns the string label for the operation."""
    assert Operation.START.label == "start"
    assert Operation.STOP.label == "stop"
    assert Operation.ROLLBACK.label == "rollback"


# ---------------------------------------------------------------------------
# Phase 2: ContractVerifier (subprocess isolation)
# ---------------------------------------------------------------------------


from hearthphoenix.contracts import ContractVerifier, VerificationReport
import tempfile


def test_verifier_discovers_and_verifies_contracts():
    """ContractVerifier discovers declared ops and verifies them."""
    worker_src = """from hearthphoenix.contracts import WorkerContract, contract, Operation

class GoodWorker(WorkerContract):
    @contract(Operation.STOP)
    def stop(self):
        return True

    @contract(Operation.HEALTH_CHECK)
    def health(self):
        return 'ok'
"""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False) as f:
        f.write(worker_src)
        tmp = f.name

    try:
        v = ContractVerifier(timeout=10.0)
        report = v.verify(tmp)
        assert report.verified["stop"] is True
        assert report.verified["health_check"] is True
        assert report.all_verified
    finally:
        os.unlink(tmp)


def test_verifier_detects_failed_contracts():
    """ContractVerifier marks failing contracts as unverified."""
    worker_src = """from hearthphoenix.contracts import WorkerContract, contract, Operation

class BadWorker(WorkerContract):
    @contract(Operation.STOP)
    def stop(self):
        return True

    @contract(Operation.HEALTH_CHECK)
    def health(self):
        raise RuntimeError('health endpoint broken')
"""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False) as f:
        f.write(worker_src)
        tmp = f.name

    try:
        v = ContractVerifier(timeout=10.0)
        report = v.verify(tmp)
        assert report.verified["stop"] is True
        assert report.verified["health_check"] is False
        assert not report.all_verified
        assert "health_check" in report.unverified_operations
    finally:
        os.unlink(tmp)


def test_verifier_no_worker_contract():
    """ContractVerifier returns empty report for non-WorkerContract files."""
    worker_src = "x = 1\n"
    with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False) as f:
        f.write(worker_src)
        tmp = f.name

    try:
        v = ContractVerifier(timeout=5.0)
        report = v.verify(tmp)
        assert report.verified == {}
        assert report.unverified_operations == []
    finally:
        os.unlink(tmp)


def test_verifier_custom_timeout():
    """ContractVerifier accepts configurable timeout."""
    v = ContractVerifier(timeout=0.001)
    assert v.timeout == 0.001


# ---------------------------------------------------------------------------
# Phase 2: VerifiedContractCache
# ---------------------------------------------------------------------------


from hearthphoenix.contracts import VerifiedContractCache


def test_cache_write_and_read(tmp_path):
    """Cache persists and retrieves verification data."""
    cache = VerifiedContractCache(base_dir=tmp_path)
    wh = "abc123def456"
    data = {
        "worker_hash": wh,
        "verified": {"stop": True, "health_check": False},
        "errors": {"health_check": "test error"},
    }
    cache.write(wh, data)
    result = cache.read(wh)
    assert result is not None
    assert result["verified"]["stop"] is True
    assert result["verified"]["health_check"] is False


def test_cache_miss_on_unknown_hash(tmp_path):
    """Cache returns None for unknown worker hash."""
    cache = VerifiedContractCache(base_dir=tmp_path)
    assert cache.read("nonexistent_hash") is None


def test_cache_check_verified(tmp_path):
    """Cache.check returns (True, data) for verified contracts."""
    cache = VerifiedContractCache(base_dir=tmp_path)
    wh = "abc123"
    cache.write(wh, {"worker_hash": wh, "verified": {"stop": True}})
    ok, data = cache.check(wh, "stop")
    assert ok is True
    assert data is not None


def test_cache_check_unverified(tmp_path):
    """Cache.check returns (False, None) for unverified contracts."""
    cache = VerifiedContractCache(base_dir=tmp_path)
    wh = "abc123"
    cache.write(wh, {"worker_hash": wh, "verified": {"stop": False}})
    ok, data = cache.check(wh, "stop")
    assert ok is False


def test_cache_check_missing_op(tmp_path):
    """Cache.check returns (False, None) for missing operation."""
    cache = VerifiedContractCache(base_dir=tmp_path)
    wh = "abc123"
    cache.write(wh, {"worker_hash": wh, "verified": {}})
    ok, data = cache.check(wh, "stop")
    assert ok is False


# ---------------------------------------------------------------------------
# Phase 2: Verification pipeline (run_contract_verification)
# ---------------------------------------------------------------------------


from hearthphoenix.contracts import run_contract_verification


def test_pipeline_verifies_and_returns_guaranteed():
    """run_contract_verification returns GUARANTEED for verified contracts."""
    worker_src = """from hearthphoenix.contracts import WorkerContract, contract, Operation

class GoodWorker(WorkerContract):
    @contract(Operation.STOP)
    def stop(self):
        return True
"""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False) as f:
        f.write(worker_src)
        tmp = f.name

    try:
        report = run_contract_verification(tmp)
        assert report.verified["stop"] is True
        assert report.matrix["stop"] == "GUARANTEED"
        assert report.all_verified
    finally:
        os.unlink(tmp)


def test_pipeline_unverified_becomes_best_effort():
    """Unverified contracts are set to BEST_EFFORT."""
    worker_src = """from hearthphoenix.contracts import WorkerContract, contract, Operation

class BadWorker(WorkerContract):
    @contract(Operation.HEALTH_CHECK)
    def health(self):
        raise RuntimeError('broken')
"""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False) as f:
        f.write(worker_src)
        tmp = f.name

    try:
        report = run_contract_verification(tmp)
        assert report.verified["health_check"] is False
        # Failed verification → BEST_EFFORT initially; if error contains '500',
        # it may be downgraded further to NOT_SUPPORTED by the downgrade engine.
        assert report.matrix["health_check"] in ("BEST_EFFORT", "NOT_SUPPORTED")
    finally:
        os.unlink(tmp)


def test_pipeline_not_declared_not_in_matrix():
    """Operations not declared are not in verified dict."""
    worker_src = """from hearthphoenix.contracts import WorkerContract, contract, Operation

class MinimalWorker(WorkerContract):
    @contract(Operation.STOP)
    def stop(self):
        return True
"""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False) as f:
        f.write(worker_src)
        tmp = f.name

    try:
        report = run_contract_verification(tmp)
        assert report.verified["stop"] is True
        # state_transfer was not declared — verified dict shouldn't have it
        assert "state_transfer" not in report.verified
        # But matrix includes it as UNKNOWN
        assert report.matrix["state_transfer"] == "UNKNOWN"
    finally:
        os.unlink(tmp)


def test_pipeline_cache_reused(tmp_path):
    """Cached verification results are reused across pipeline calls."""
    worker_src = """from hearthphoenix.contracts import WorkerContract, contract, Operation

class CachedWorker(WorkerContract):
    @contract(Operation.STOP)
    def stop(self):
        return True
"""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False) as f:
        f.write(worker_src)
        tmp = f.name

    try:
        cache = VerifiedContractCache(base_dir=tmp_path)
        report1 = run_contract_verification(tmp, cache=cache)
        assert report1.verified["stop"] is True

        # Second run with same hash should use cache
        cached = cache.read(report1.worker_hash)
        assert cached is not None
        assert cached["verified"]["stop"] is True
    finally:
        os.unlink(tmp)
