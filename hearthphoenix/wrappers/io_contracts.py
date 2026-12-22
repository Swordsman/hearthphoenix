"""Per-adapter I/O contract registry (adaptive translation, stage-3 validation).

Predicates are plain Python callables ``(message: dict) -> bool``; returning
False or raising counts as a violation. Registrations are stored per
``MessageTranslator`` instance, mirroring :func:`register_sexpr_transform`,
which registers on the translator passed to it.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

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
