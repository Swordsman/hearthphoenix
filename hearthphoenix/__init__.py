"""HearthPhoenix: supervisor/worker harness with hotswap capability.

Importing this package loads only the standard library. The optional
``pisces`` dependency (s-expression transforms) is imported lazily by
``hearthphoenix.wrappers.sexpr_transform`` when first used.
"""

# Single source of the package version inside the code: pyproject.toml carries
# the same literal for packaging, and tests/test_package_surface.py asserts the
# two match. Defined before the submodule imports so any submodule may read it.
__version__ = "0.3.0"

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
from .bootstrap import Bootstrap, set_child_subreaper
from .bootstrap_handle import BootstrapError, BootstrapHandle
from .bootstrap_lifecycle import BootstrapLifecycle, BootstrapProcessProxy
from .fleet import FleetManager
from .fleet_health import FleetHealthLoop
from .lifecycle import WorkerLifecycle
from .logging_config import auto_configure, configure_logging
from .recovery import Decision, Failure, FailureClass, Ladder, RecoveryPolicy
from .snapshot import Snapshot, SnapshotManager
from .supervisor import Supervisor
from .worker import WorkerEndpoint, endpoint_from_env
from .wrappers import (
    CliAdapter,
    DaemonWrapper,
    FileHealthMonitor,
    HttpAdapter,
    InterfaceAdapter,
    InterfaceDirection,
    InterfaceRegistry,
    Message,
    MessageTranslator,
    PipeAdapter,
    SocketAdapter,
    TranslationEngine,
)
from .wrappers.io_contracts import register_io_contract

__all__ = [
    "Capability",
    "CapabilityReport",
    "CapabilityScanner",
    "GuaranteeLevel",
    "CliAdapter",
    "Contract",
    "ContractVerifier",
    "ContractViolationError",
    "DaemonWrapper",
    "DowngradeEngine",
    "DowngradeResult",
    "FileHealthMonitor",
    "GuaranteeMatrix",
    "HttpAdapter",
    "InterfaceAdapter",
    "InterfaceDirection",
    "InterfaceRegistry",
    "Message",
    "MessageTranslator",
    "Operation",
    "PerOperationGuarantee",
    "PipeAdapter",
    "SocketAdapter",
    "Supervisor",
    "TranslationEngine",
    "VerificationReport",
    "VerifiedContractCache",
    "WorkerContract",
    "WorkerLifecycle",
    "SnapshotManager",
    "Snapshot",
    "HealthCheck",
    "HealthResult",
    "HealthStatus",
    "CrashLoopDetector",
    "configure_logging",
    "auto_configure",
    "contract",
    "precondition",
    "postcondition",
    "invariant",
    "run_contract_verification",
    "Bootstrap",
    "BootstrapHandle",
    "BootstrapError",
    "set_child_subreaper",
    "FleetManager",
    # fleet integration cycle (fleet spec 4.9a)
    "BootstrapLifecycle",
    "BootstrapProcessProxy",
    "FleetHealthLoop",
    "register_io_contract",
    # completion cycle: worker endpoints (spec 6.1)
    "WorkerEndpoint",
    "endpoint_from_env",
    # completion cycle: autonomous recovery ladder (spec 5.2.17)
    "Decision",
    "Failure",
    "FailureClass",
    "Ladder",
    "RecoveryPolicy",
]
