"""HearthPhoenix — Supervisor/worker harness with hotswap capability."""

from .contracts import (
    Contract,
    ContractViolationError,
    invariant,
    postcondition,
    precondition,
)
from .health import CrashLoopDetector, HealthCheck, HealthResult, HealthStatus
from .lifecycle import WorkerLifecycle
from .snapshot import Snapshot, SnapshotManager
from .supervisor import Supervisor

__version__ = "0.2.0"

__all__ = [
    "Contract",
    "ContractViolationError",
    "precondition",
    "postcondition",
    "invariant",
    "Supervisor",
    "WorkerLifecycle",
    "SnapshotManager",
    "Snapshot",
    "HealthCheck",
    "HealthResult",
    "HealthStatus",
    "CrashLoopDetector",
]
