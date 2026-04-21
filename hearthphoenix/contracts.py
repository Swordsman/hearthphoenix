"""Contract system with precondition, postcondition, and invariant decorators."""

from __future__ import annotations

import functools
import inspect
import os
from typing import Any, Callable, TypeVar

F = TypeVar("F", bound=Callable[..., Any])


def _contracts_enabled() -> bool:
    """Check if runtime contract enforcement is enabled.

    Set HEARTPHOENIX_CONTRACTS=off or 0 to disable for production performance.
    """
    val = os.environ.get("HEARTPHOENIX_CONTRACTS", "on").lower()
    return val not in ("off", "0", "false", "no")


class ContractViolationError(AssertionError):
    """Raised when a runtime contract is violated."""


class Contract:
    """Base class for contract-enforced components.

    Subclasses may use @precondition, @postcondition, and @invariant
    to declare runtime checks on their methods.
    """


def precondition(check: Callable[..., bool]) -> Callable[[F], F]:
    """Decorator that enforces a precondition before the wrapped function runs."""

    def decorator(func: F) -> F:
        sig = inspect.signature(func)

        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            if not _contracts_enabled():
                return func(*args, **kwargs)
            bound = sig.bind(*args, **kwargs)
            bound.apply_defaults()
            if not check(*bound.args, **bound.kwargs):
                raise ContractViolationError(
                    f"Precondition violated for {func.__qualname__}"
                )
            return func(*args, **kwargs)

        return wrapper  # type: ignore[return-value]

    return decorator


def postcondition(check: Callable[..., bool]) -> Callable[[F], F]:
    """Decorator that enforces a postcondition after the wrapped function runs."""

    def decorator(func: F) -> F:
        sig = inspect.signature(func)

        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            if not _contracts_enabled():
                return func(*args, **kwargs)
            bound = sig.bind(*args, **kwargs)
            bound.apply_defaults()
            result = func(*args, **kwargs)
            if not check(result, *bound.args, **bound.kwargs):
                raise ContractViolationError(
                    f"Postcondition violated for {func.__qualname__}"
                )
            return result

        return wrapper  # type: ignore[return-value]

    return decorator


def invariant(check: Callable[..., bool]) -> Callable[[F], F]:
    """Decorator that enforces an invariant before and after the wrapped method.

    Expects the first positional argument to be ``self``.
    Cannot be used on staticmethods or classmethods.
    """

    def decorator(func: F) -> F:
        if isinstance(func, (staticmethod, classmethod)):
            raise TypeError(
                f"@invariant cannot be applied to staticmethod or classmethod ({func.__qualname__})"
            )

        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            if not _contracts_enabled():
                return func(*args, **kwargs)
            if not args:
                raise ContractViolationError(
                    f"Invariant requires at least one positional argument for {func.__qualname__}"
                )
            self = args[0]
            if not check(self):
                raise ContractViolationError(
                    f"Invariant violated before {func.__qualname__}"
                )
            result = func(*args, **kwargs)
            if not check(self):
                raise ContractViolationError(
                    f"Invariant violated after {func.__qualname__}"
                )
            return result

        return wrapper  # type: ignore[return-value]

    return decorator
