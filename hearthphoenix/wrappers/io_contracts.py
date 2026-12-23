"""Per-adapter I/O contract registry (adaptive translation, stage-3 validation).

Predicates are plain Python callables ``(message: dict) -> bool``; returning
False or raising counts as a violation. Registrations are stored per
``MessageTranslator`` instance, mirroring :func:`register_sexpr_transform`,
which registers on the translator passed to it.

Predicate-language decision (fleet spec 4.7, handoff open question 1): I/O
contracts use plain Python callables through the existing DbC machinery
(:class:`~hearthphoenix.contracts.ContractViolationError`, the
``HEARTH_PHOENIX_CONTRACTS`` kill switch). No new predicate DSL ships; S-expr
predicates are deferred to future pisces-optional work.

Enforcement (:func:`enforce_io_contracts`) is called from
``MessageTranslator.translate()``: inbound contracts for the source adapter
run before the transform, outbound contracts for the backend adapter after.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, is_dataclass
from typing import Any, Callable

from ..contracts import ContractViolationError, _contracts_enabled

logger = logging.getLogger(__name__)

Predicate = Callable[[dict], bool]

DIRECTIONS = ("inbound", "outbound")

_ATTR = "_io_contracts"


def _registry(translator: Any) -> dict[tuple[str, str], dict[str, Predicate]]:
    reg = getattr(translator, _ATTR, None)
    if reg is None:
        reg = {}
        setattr(translator, _ATTR, reg)
    return reg


def _default_name(predicate: Predicate, existing: dict[str, Predicate]) -> str:
    base = getattr(predicate, "__name__", None) or type(predicate).__name__
    if base == "<lambda>" or base in existing:
        base = f"{base}#{len(existing)}"
        while base in existing:
            base += "_"
    return base


def register_io_contract(translator: Any, adapter: str, direction: str,
                         predicate: Predicate, name: str | None = None) -> str:
    """Register *predicate* for (*adapter*, *direction*) on *translator*.

    All predicates for a key must pass and run in registration order.
    Re-registering an existing *name* replaces that predicate in place.
    When *name* is None it defaults to the callable's ``__name__`` (made
    unique with a ``#index`` suffix for lambdas or collisions). Returns the
    name used. Raises ValueError on a bad direction, adapter or predicate.
    """
    if direction not in DIRECTIONS:
        raise ValueError(f"direction must be 'inbound' or 'outbound', got {direction!r}")
    if not isinstance(adapter, str) or not adapter:
        raise ValueError(f"adapter must be a non-empty str, got {adapter!r}")
    if not callable(predicate):
        raise ValueError(f"predicate must be callable, got {predicate!r}")
    preds = _registry(translator).setdefault((adapter, direction), {})
    if name is None:
        name = _default_name(predicate, preds)
    preds[name] = predicate  # dict keeps original slot on replacement
    logger.debug("io contract %s registered for %s/%s", name, adapter, direction)
    return name


def get_io_contracts(translator: Any, adapter: str,
                     direction: str) -> list[tuple[str, Predicate]]:
    """Return ``[(name, predicate), ...]`` in registration order (empty if none)."""
    if direction not in DIRECTIONS:
        raise ValueError(f"direction must be 'inbound' or 'outbound', got {direction!r}")
    reg = getattr(translator, _ATTR, None) or {}
    return list(reg.get((adapter, direction), {}).items())


def _as_dict(message: Any) -> dict:
    if isinstance(message, dict):
        return message
    if is_dataclass(message) and not isinstance(message, type):
        return asdict(message)
    raise ValueError(f"message must be a dict or Message dataclass, got {message!r}")


def _summary(message: dict, limit: int = 200) -> str:
    text = repr(message)
    return text if len(text) <= limit else text[:limit - 3] + "..."


def enforce_io_contracts(translator: Any, adapter: str, direction: str,
                         message: Any) -> None:
    """Run every contract for (*adapter*, *direction*) against *message*.

    *message* is a ``Message`` (converted to a dict) or a dict. Predicates run
    in registration order; the first that returns a falsy value or raises
    triggers ContractViolationError naming the adapter, direction, predicate
    and a message summary. A no-op when HEARTH_PHOENIX_CONTRACTS is off.
    """
    if not _contracts_enabled():
        return
    contracts = get_io_contracts(translator, adapter, direction)
    if not contracts:
        return
    data = _as_dict(message)
    for name, predicate in contracts:
        try:
            ok = predicate(data)
            cause: BaseException | None = None
        except Exception as e:  # raising counts as a violation
            ok, cause = False, e
        if not ok:
            detail = f" ({type(cause).__name__}: {cause})" if cause else ""
            err = ContractViolationError(
                f"I/O contract violated: adapter={adapter!r} direction={direction!r} "
                f"predicate={name!r}{detail}; message={_summary(data)}")
            err.adapter, err.direction, err.predicate_name = adapter, direction, name
            err.message_summary = _summary(data)
            raise err from cause
