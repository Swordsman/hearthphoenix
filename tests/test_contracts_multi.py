"""Tests for several @contract methods per operation (spec C1) and C3."""

from __future__ import annotations

import textwrap
from pathlib import Path

from hearthphoenix.contracts import (
    ContractVerifier,
    Operation,
    VerifiedContractCache,
    WorkerContract,
    contract,
    run_contract_verification,
)


class Base(WorkerContract):
    @contract(Operation.STOP)
    def a(self) -> str:
        return "base-a"

    @contract(Operation.STOP)
    def b(self) -> str:
        return "base-b"

    @contract(Operation.HEALTH_CHECK)
    def h(self) -> str:
        return "h"


class Child(Base):
    @contract(Operation.STOP)
    def c(self) -> str:
        return "child-c"

    @contract(Operation.STOP)
    def a(self) -> str:  # overrides in place
        return "child-a"


class Plain(Base):
    def b(self) -> str:  # non-contract override drops the entry
        return "plain"


def test_two_methods_fixture() -> None:
    class W(WorkerContract):
        @contract(Operation.STOP)
        def s1(self) -> None: ...

        @contract(Operation.STOP)
        def s2(self) -> None: ...

    assert len(W().get_contracts(Operation.STOP)) == 2
    assert isinstance(W._contracts[Operation.STOP], list)


def test_definition_order_and_first() -> None:
    b = Base()
    assert [m() for m in b.get_contracts(Operation.STOP)] == ["base-a", "base-b"]
    assert b.get_contract(Operation.STOP)() == "base-a"


def test_override_replaces_in_place_mro() -> None:
    c = Child()
    assert [m() for m in c.get_contracts(Operation.STOP)] == [
        "child-a", "base-b", "child-c"
    ]
    assert c.get_contract(Operation.STOP)() == "child-a"
    # Base registry untouched
    assert [m() for m in Base().get_contracts(Operation.STOP)] == ["base-a", "base-b"]


def test_non_contract_override_drops() -> None:
    assert [m() for m in Plain().get_contracts(Operation.STOP)] == ["base-a"]


def test_bound_and_undeclared() -> None:
    c = Child()
    assert c.get_contract(Operation.STOP).__self__ is c
    assert c.get_contracts(Operation.ROLLBACK) == []
    assert c.get_contract(Operation.ROLLBACK) is None


def _write(tmp_path: Path, body: str) -> Path:
    p = tmp_path / "worker.py"
    p.write_text(textwrap.dedent(body))
    return p


def test_discovery_reports_once(tmp_path: Path) -> None:
    p = _write(tmp_path, """
        from hearthphoenix.contracts import WorkerContract, contract, Operation
        class W(WorkerContract):
            @contract(Operation.STOP)
            def a(self): pass
            @contract(Operation.STOP)
            def b(self): pass
    """)
    assert ContractVerifier()._discover_operations(p) == ["stop"]


def test_one_fails_fixture(tmp_path: Path) -> None:
    p = _write(tmp_path, """
        from hearthphoenix.contracts import WorkerContract, contract, Operation
        class W(WorkerContract):
            @contract(Operation.STOP)
            def passes(self): pass
            @contract(Operation.STOP)
            def fails(self): raise RuntimeError("boom")
    """)
    report = ContractVerifier(timeout=20).verify(p)
    assert report.verified == {"stop": False}
    assert "boom" in report.errors["stop"]


def test_all_pass_verifies_and_undeclared_unknown(tmp_path: Path) -> None:
    p = _write(tmp_path, """
        from hearthphoenix.contracts import WorkerContract, contract, Operation
        class W(WorkerContract):
            @contract(Operation.STOP)
            def a(self): pass
            @contract(Operation.STOP)
            def b(self): pass
    """)
    report = run_contract_verification(
        p, cache=VerifiedContractCache(tmp_path / "c"), timeout=20
    )
    assert report.verified == {"stop": True}
    assert report.matrix["stop"] == "GUARANTEED"
    assert report.matrix["health_check"] == "UNKNOWN"
