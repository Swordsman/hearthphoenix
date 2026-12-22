"""HearthPhoenix: supervisor/worker harness with hotswap capability.

Importing this package loads only the standard library. Public names are
loaded lazily (PEP 562) from their defining submodules on first access, so
``python -m hearthphoenix.bootstrap`` runs the bootstrap module once instead
of importing it twice, and ``import hearthphoenix`` stays cheap. The optional
``pisces`` dependency (s-expression transforms) is imported lazily by
``hearthphoenix.wrappers.sexpr_transform`` when first used.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

# Single source of the package version inside the code: pyproject.toml carries
# the same literal for packaging, and tests/test_package_surface.py asserts the
# two match. Submodules (mcp_server's serverInfo) read it from here.
__version__ = "0.3.0"

# Public name -> defining submodule (relative to this package).
_EXPORTS: dict[str, str] = {
    "Capability": ".capabilities",
    "CapabilityReport": ".capabilities",
    "CapabilityScanner": ".capabilities",
    "GuaranteeLevel": ".capabilities",
    "CliAdapter": ".wrappers",
    "Contract": ".contracts",
    "ContractVerifier": ".contracts",
    "ContractViolationError": ".contracts",
    "DaemonWrapper": ".wrappers",
    "DowngradeEngine": ".guarantees",
    "DowngradeResult": ".guarantees",
    "FileHealthMonitor": ".wrappers",
    "GuaranteeMatrix": ".guarantees",
    "HttpAdapter": ".wrappers",
    "InterfaceAdapter": ".wrappers",
    "InterfaceDirection": ".wrappers",
    "InterfaceRegistry": ".wrappers",
    "Message": ".wrappers",
    "MessageTranslator": ".wrappers",
    "Operation": ".contracts",
    "PerOperationGuarantee": ".guarantees",
    "PipeAdapter": ".wrappers",
    "SocketAdapter": ".wrappers",
    "Supervisor": ".supervisor",
    "TranslationEngine": ".wrappers",
    "VerificationReport": ".contracts",
    "VerifiedContractCache": ".contracts",
    "WorkerContract": ".contracts",
    "WorkerLifecycle": ".lifecycle",
    "SnapshotManager": ".snapshot",
    "Snapshot": ".snapshot",
    "HealthCheck": ".health",
    "HealthResult": ".health",
    "HealthStatus": ".health",
    "CrashLoopDetector": ".health",
    "configure_logging": ".logging_config",
    "auto_configure": ".logging_config",
    "contract": ".contracts",
    "precondition": ".contracts",
    "postcondition": ".contracts",
    "invariant": ".contracts",
    "run_contract_verification": ".contracts",
    "Bootstrap": ".bootstrap",
    "BootstrapHandle": ".bootstrap_handle",
    "BootstrapError": ".bootstrap_handle",
    "set_child_subreaper": ".bootstrap",
    "FleetManager": ".fleet",
    "BootstrapLifecycle": ".bootstrap_lifecycle",
    "BootstrapProcessProxy": ".bootstrap_lifecycle",
    "FleetHealthLoop": ".fleet_health",
    "register_io_contract": ".wrappers.io_contracts",
    "WorkerEndpoint": ".worker",
    "endpoint_from_env": ".worker",
    "Decision": ".recovery",
    "Failure": ".recovery",
    "FailureClass": ".recovery",
    "Ladder": ".recovery",
    "RecoveryPolicy": ".recovery",
}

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


def __getattr__(name: str) -> Any:
    """Load a public name from its submodule on first access (PEP 562)."""
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(module, __name__), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))


if TYPE_CHECKING:  # static analyzers and IDEs see the eager form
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
