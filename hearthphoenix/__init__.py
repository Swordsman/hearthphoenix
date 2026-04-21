"""HearthPhoenix — Supervisor/worker harness with hotswap capability."""

from .capabilities import (
    Capability,
    CapabilityReport,
    CapabilityScanner,
    GuaranteeLevel,
)
from .contracts import (
    Contract,
    ContractViolationError,
    invariant,
    postcondition,
    precondition,
)
from .health import CrashLoopDetector, HealthCheck, HealthResult, HealthStatus
from .lifecycle import WorkerLifecycle
from .logging_config import auto_configure, configure_logging
from .snapshot import Snapshot, SnapshotManager
from .supervisor import Supervisor

__version__ = "0.2.0"

__all__ = [
    "Capability",
    "CapabilityReport",
    "CapabilityScanner",
    "GuaranteeLevel",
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
    "configure_logging",
    "auto_configure",
]
