"""Tests for the contract system."""

from __future__ import annotations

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
