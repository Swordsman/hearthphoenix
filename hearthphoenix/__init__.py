"""HearthPhoenix — Supervisor/worker harness with hotswap capability."""

from .capabilities import (
    Capability,
    CapabilityReport,
    CapabilityScanner,
    GuaranteeLevel,
)
from .contracts import (
    Contract,
    ContractVerifier,
    ContractViolationError,
    Operation,
    VerificationReport,
    VerifiedContractCache,
    WorkerContract,
    contract,
    invariant,
    postcondition,
    precondition,
    run_contract_verification,
)
from .guarantees import (
    DowngradeEngine,
    DowngradeResult,
    GuaranteeMatrix,
    PerOperationGuarantee,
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
    "ContractVerifier",
    "ContractViolationError",
    "Operation",
    "VerificationReport",
    "VerifiedContractCache",
    "WorkerContract",
    "contract",
    "precondition",
    "postcondition",
    "invariant",
    "run_contract_verification",
    "DowngradeEngine",
    "DowngradeResult",
    "GuaranteeMatrix",
    "PerOperationGuarantee",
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
