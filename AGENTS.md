# HearthPhoenix — AI Coding Agent Guide

## Project Overview

**HearthPhoenix** is a production-grade, contract-driven **supervisor/worker harness** for Python with pluggable transports and transactional hotswap capability. Think of it as a process-level supervisor that can safely swap out a running worker with a new version, verify its health, and automatically roll back on failure — all without downtime or lost state.

- **Package name:** `hearthphoenix`
- **Version:** 0.2.0 (alpha)
- **Python:** 3.10+
- **License:** MIT
- **Build system:** [hatchling](https://hatch.pypa.io/)

## Development Principles

- **Substance > performance, accuracy > speed.** Root cause: optimizing for speed over accuracy in initial actions, and performance over substance in analysis. Preventive action: before acting on any system-state question, write one sentence: "The question asks X, which requires Y, and this command produces Z." If Z doesn't match Y, find a different command.

## Core Architecture

```
Supervisor (immortal parent)
  ├── Transport (pluggable parent↔child channel)
  ├── SnapshotManager (immutable versioned backups + `.safe` pointer)
  ├── WorkerLifecycle (spawn, kill, health-check, rollback & restart)
  ├── CrashLoopDetector (sliding-window crash counter → unrecoverable escalation)
  └── Contract System (WorkerContract, @contract declarations, runtime verification)
       └── GuaranteeMatrix (per-operation: GUARANTEED / BEST_EFFORT / NOT_SUPPORTED / UNKNOWN)

Worker (disposable child subprocess — contains all business logic)
```

The supervisor owns the transport, snapshot manager, and lifecycle. The worker is a subprocess that can be hot-swapped transactionally: validate → snapshot → stop old → start new → health-check → commit or rollback.

## Technology Stack

| Area | Technology |
|------|------------|
| Language | Python 3.10+ (uses `from __future__ import annotations` throughout) |
| Build | hatchling (PEP 517) |
| Testing | pytest (7.0+) + pytest-asyncio (0.21+) |
| Dependencies | **Zero runtime dependencies** — pure stdlib |
| Type checking | Standard library `typing` with `TYPE_CHECKING` guards |
| Logging | stdlib `logging` with optional JSON formatter |

## Build and Test Commands

```bash
# Install dev dependencies
pip install -e ".[dev]"

# Run all tests
python -m pytest

# Run tests excluding slow tests
python -m pytest -m "not slow"

# Run a specific test file
python -m pytest tests/test_contracts.py

# Run with verbose output
python -m pytest -v

# Build wheel
python -m build
```

There are no linting, formatting, or type-checking commands configured in the project yet (no ruff, mypy, black, or similar in pyproject.toml).

## Command Line

The `hearthphoenix` console script (`python -m hearthphoenix` is equivalent) is a thin
argparse dispatcher. Exit codes: 0 success, 1 operational failure, 2 usage error.
`--root DIR` may go before or after the subcommand; it defaults to
`$HEARTH_PHOENIX_FLEET_ROOT`, and an explicit flag wins. A malformed optional value
(for example `--priority abc`, `--respawn bogus`, `--interval -1`, invalid `--health-json`,
an `--env` entry without `=`) logs one WARNING naming the flag and the default used, then
proceeds (spec 5.2.18).

| Command | What it does |
|---------|--------------|
| `hearthphoenix fleet launch [--group G] [--priority N] [--respawn auto\|hold] [--health-json JSON] [--env KEY=VALUE]... [--graceful-timeout S] NAME [--] CMD...` | `FleetManager.launch`; flags land in `meta.json`. With `--`, options may also follow NAME. |
| `hearthphoenix fleet status [NAME]` | Unified status payload of one or all services |
| `hearthphoenix fleet status-running` / `status-stopped` / `status-error` / `status-degraded` | Filtered views, one per `FleetManager.status_*` method |
| `hearthphoenix fleet restart NAME` | Cycle the daemon; resurrects a stopped service from `meta.json` |
| `hearthphoenix fleet stop NAME [--keep-bootstrap] [--timeout S]` | Stop one service (unknown NAME: exit 1) |
| `hearthphoenix fleet shutdown [--timeout S]` | Ordered stop: ascending priority, then name |
| `hearthphoenix fleet stop-all [--timeout S]` | Emergency unordered stop |
| `hearthphoenix fleet list` / `fleet health` | Known services / latest `health.json` of each |
| `hearthphoenix fleet watch [--interval S]` | `FleetHealthLoop` in the foreground; SIGTERM ends it with exit 0; a second watcher on one root exits 1 |
| `hearthphoenix bootstrap NAME --root DIR [--respawn MODE] -- CMD...` | Sugar for `fleet launch` (other launch flags are forwarded too) |
| `hearthphoenix bootstrap --fifo F --state S -- CMD...` | Raw bootstrap in the foreground: `--fifo` or `--state` before `--` selects raw mode |
| `hearthphoenix mcp MODULE:CLASS` | Serve a worker class over MCP stdio |
| `hearthphoenix herd --root DIR` | Serve `FleetManager(root)` over MCP stdio |

`python -m hearthphoenix.fleet --root DIR ...` accepts the same fleet subcommands. `fleet watch`
and `herd` are long-running; the supported deployment runs each as an auto-mode fleet service.

## Project Directory Structure

```
hearthphoenix/                  # Source package
├── __init__.py                 # Public API surface — exports all public names
├── contracts.py                # Contract base class, WorkerContract, @contract, verification, caching
├── capabilities.py             # CapabilityScanner (AST introspection), Capability enum, GuaranteeLevel
├── guarantees.py               # PerOperationGuarantee enum, GuaranteeMatrix, DowngradeEngine
├── supervisor.py               # Supervisor orchestrator (start, update, stop, status, reconfigure)
├── lifecycle.py                # WorkerLifecycle (spawn, kill, await_healthy, rollback_and_restart)
├── snapshot.py                 # SnapshotManager with timestamped backups and .safe promotion
├── health.py                   # HealthResult, HealthStatus, CrashLoopDetector, HealthCheck ABC
├── logging_config.py           # configure_logging() and auto_configure()
├── transports/                 # Pluggable parent↔child communication channels
│   ├── __init__.py             # Exports all transports
│   ├── base.py                 # Transport ABC (configure, health_check, is_connected, etc.)
│   ├── rest.py                 # RestTransport — HTTP localhost health polling
│   ├── socket.py               # SocketTransport — Unix domain socket (TCP fallback on Windows)
│   ├── file.py                 # FileTransport — shared JSON heartbeat file
│   ├── pipe.py                 # PipeTransport — stdin/stdout JSON lines
│   └── cli.py                  # CliTransport — command + exit code health check
├── worker/                     # Worker SDK
│   ├── __init__.py             # Exports WorkerApp and install_graceful_shutdown
│   ├── app.py                  # WorkerApp base class (decorator-based: @health_check, @run, @shutdown)
│   └── signals.py              # install_graceful_shutdown() helper
└── wrappers/                   # Interface translation layer for external daemons
    ├── __init__.py             # Exports all wrapper types
    ├── daemon_wrapper.py       # DaemonWrapper — owns daemon lifecycle + translation engine
    ├── interface_registry.py   # InterfaceRegistry — manages frontend/backend adapters
    ├── translation_engine.py   # TranslationEngine + MessageTranslator
    ├── protocol.py             # Message dataclass + InterfaceDirection enum
    ├── health_monitor.py       # FileHealthMonitor — polls daemon heartbeat files
    ├── queue.py                # Bounded queue with FIFO overflow eviction
    └── adapters/               # InterfaceAdapter implementations
        ├── base.py             # InterfaceAdapter ABC
        ├── http_adapter.py     # HttpAdapter — HTTP/1.1 REST with JSON body
        ├── socket_adapter.py   # SocketAdapter — JSON lines over Unix socket
        ├── cli_adapter.py      # CliAdapter — subprocess invocation with JSON I/O
        └── pipe_adapter.py     # PipeAdapter — stdin/stdout JSON lines

tests/
├── test_contracts.py           # Contract base, @precondition/@postcondition/@invariant
├── test_capabilities.py        # AST-based capability scanner
├── test_guarantees.py          # Guarantee matrix, downgrade rules, integration tests
├── test_supervisor.py          # Supervisor start/stop/update/rollback/status
├── test_lifecycle.py           # WorkerLifecycle spawn/kill/await_healthy
├── test_snapshot.py            # SnapshotManager snapshot/promote/restore/prune
├── test_health.py              # Health status, CrashLoopDetector
├── test_health_monitor.py      # FileHealthMonitor
├── test_worker_app.py          # WorkerApp SDK
├── test_logging_config.py      # Logging configuration
├── test_daemon_wrapper.py      # DaemonWrapper unit tests
├── test_interface_registry.py  # InterfaceRegistry
├── test_translation_engine.py  # TranslationEngine
├── test_wrappers_protocol.py   # Message + InterfaceDirection
├── test_transports/            # Per-transport unit tests
│   ├── test_rest.py
│   ├── test_socket.py
│   ├── test_file.py
│   ├── test_pipe.py
│   └── test_cli.py
├── test_wrappers_adapters/     # Per-adapter unit tests
│   ├── test_http_adapter.py
│   ├── test_socket_adapter.py
│   ├── test_cli_adapter.py
│   └── test_pipe_adapter.py
└── integration/                # End-to-end integration tests
    ├── conftest.py             # Auto-cleanup of supervisors (prevents process leaks)
    ├── test_real_worker.py     # Real supervisor + worker end-to-end
    ├── test_crash_loop.py      # Crash loop detection and recovery
    ├── test_reconfigure.py     # Supervisor.reconfigure() hotswap
    ├── test_stress.py          # Stress testing
    ├── test_contract_integration.py  # Contract verification in supervisor flow
    ├── test_daemon_wrapper_integration.py  # DaemonWrapper end-to-end
    ├── test_daemon_wrapper_spike.py        # Spike/prototype test
    ├── test_worker_logging.py  # Worker log mode testing
    └── echo_daemon.py          # Test fixture: simple echo daemon for integration tests

examples/
└── http_worker.py              # REST transport demo using WorkerApp

design/
├── interface-translation-design.md    # Design doc for wrapper/translation layer
└── interface-translation-taskdag.md   # Task dependency graph for wrapper implementation

NOTES/
├── contract_integration_tests.md
├── dag_patch_instructions.md
└── open_questions_resolved.md   # Design decisions on contract enforcement, grandparent hotswap, cross-platform

dag.json                        # Phase 2 task dependency graph (per-operation guarantee matrix)
PHASE2_CHECKLIST.md             # Phase 2 implementation checklist
PLAN.md                         # Original rebuild plan (6 phases)
```

## Code Style and Conventions

### General Style
- All modules use `from __future__ import annotations` for PEP 604-style unions.
- Docstrings are present on all public classes, methods, and functions. Uses reStructuredText-style references (e.g., `:class:`Role``, `:meth:`Role``).
- Line length: flexible, but generally around 100-120 characters.
- Imports: stdlib first, then project imports, separated by a blank line. Relative imports within the package (`.from module import X`).
- Type annotations are comprehensive — all public APIs are annotated. Uses `|` union syntax (Python 3.10+).
- Module-level `logger = logging.getLogger(__name__)` is standard.

### Contracts Pattern
This is the most architecturally significant pattern in the codebase:

```python
class SomeComponent(Contract):
    @precondition(lambda self, arg: arg > 0)
    @postcondition(lambda result, self, arg: result is not None)
    def method(self, arg: int) -> Any:
        ...
```

- `Contract` is the base class (from `contracts.py`).
- `@precondition` — checked before the method runs. Receives the same args as the method.
- `@postcondition` — checked after the method runs. First arg is the return value, then the method's args.
- `@invariant` — checked before AND after the method. Receives `self` only.
- All decorators respect `HEARTH_PHOENIX_CONTRACTS=off` for production performance.
- Violations raise `ContractViolationError` (subclass of `AssertionError`).

### WorkerContract Pattern (Phase 2)
```python
class MyWorker(WorkerContract):
    @contract(Operation.STOP)
    def graceful_shutdown(self, timeout: float = 5.0) -> bool: ...

    @contract(Operation.HEALTH_CHECK)
    def health(self) -> HealthResult: ...
```

- `WorkerContract` inherits from `Contract`. Subclasses auto-populate a `_contracts` registry from `@contract`-decorated methods.
- `@contract(operation)` takes an `Operation` enum value (not a string).
- The `ContractVerifier` tests each declared operation in a subprocess.

### Dataclass Usage
- Use `@dataclass` with `frozen=True` for value objects (e.g., `Message`, `Snapshot`, `HealthResult`).
- Use mutable `@dataclass` for reports and results (e.g., `VerificationReport`).
- Use `field(default_factory=...)` for mutable defaults.

### Threading
- The `Supervisor` uses `threading.Lock()` for state transitions and a daemon `monitor_thread` for crash detection.
- `SnapshotManager` uses `threading.RLock()` for metadata access.
- `CrashLoopDetector` uses `threading.Lock()` and `collections.deque` for sliding-window tracking.

### Environment Variables
| Variable | Purpose | Default |
|----------|---------|---------|
| `HEARTH_PHOENIX_CONTRACTS` | Enable/disable runtime contract enforcement | `on` |
| `HEARTH_PHOENIX_TRANSPORT` | Transport selection for worker auto-discovery | `rest` |
| `HEARTH_PHOENIX_LOG_FORMAT` | `text` or `json` | `text` |
| `HEARTH_PHOENIX_LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` | `INFO` |
| `HEARTH_PHOENIX_FLEET_ROOT` | Default fleet root for `hearthphoenix fleet`, `bootstrap` (sugar) and `herd` | unset (then `--root` is required) |

Transport-specific variables (e.g., `HEARTH_PHOENIX_REST_PORT`, `HEARTH_PHOENIX_SOCKET_PATH`) are injected by each transport's `configure()` method.

## Testing Instructions

### Test Organization
- **Unit tests:** `tests/test_*.py` — test individual components in isolation.
- **Transport tests:** `tests/test_transports/` — one file per transport implementation.
- **Adapter tests:** `tests/test_wrappers_adapters/` — one file per adapter implementation.
- **Integration tests:** `tests/integration/` — full supervisor + worker end-to-end tests.

### Test Patterns
- Uses `pytest` fixtures extensively (especially `tmp_path` for isolated filesystem).
- Tests use real subprocess spawning for supervisor/worker scenarios.
- `tests/integration/conftest.py` provides an `autouse` fixture that monkey-patches `Supervisor.start` to auto-stop supervisors on test teardown, preventing process leaks.
- Health checks are often mocked with closures that track call counts.
- Tests verify both success paths and failure paths (rollback, crash loop, contract violations).

### Test Execution Notes
- Integration tests spawn real Python subprocesses and may take several seconds each.
- Use `-m "not slow"` to skip tests marked with `@pytest.mark.slow`.
- Some tests may require available ports (e.g., REST transport tests use port 9876).

## Key Design Decisions

1. **Contract enforcement is runtime-only and opt-in.** Workers that don't declare contracts aren't penalized — they just get `NOT_SUPPORTED` or `BEST_EFFORT` instead of `GUARANTEED` for their operations.

2. **Backend health is canonical in DaemonWrapper.** Frontend adapter health and `FileHealthMonitor` are advisory only.

3. **Cache invalidation by worker file hash only.** `VerifiedContractCache` uses SHA-256 of the worker file — changes to imported modules do NOT invalidate the cache. This is a documented limitation.

4. **Zero runtime dependencies.** All transports use only stdlib (`urllib`, `socket`, `subprocess`, `json`). No requests, aiohttp, or any third-party packages at runtime.

5. **Grandparent hotswap (meta-supervisor) is deferred.** The architecture supports it cleanly but it's not implemented yet.

6. **`Supervisor.wrap()` is deprecated** in favor of the explicit `wrap_worker()` and `wrap_daemon()` classmethods.

## Phase 2 (Current Work in Progress)

The project is in the middle of Phase 2, which replaces the monolithic `GuaranteeLevel` (0-4) with a **per-operation guarantee matrix**. Key components:

- `hearthphoenix/contracts.py` — `WorkerContract`, `@contract` decorator, `ContractVerifier`, `VerifiedContractCache`
- `hearthphoenix/guarantees.py` — `PerOperationGuarantee` enum, `GuaranteeMatrix`, `DowngradeEngine`
- `hearthphoenix/capabilities.py` — `CONTRACT_DECLARED` capability, AST detection of `@contract` decorators
- `hearthphoenix/supervisor.py` — Contract verification in `start()` and `update()`, per-operation guarantees in `status()`

The task dependency graph is defined in `dag.json`. The checklist is in `PHASE2_CHECKLIST.md`.

## Security Considerations

- **Process isolation:** Workers run as subprocesses — no shared memory with the supervisor.
- **Network transports:** `RestTransport` and adapters bind to `127.0.0.1` only (localhost). No external network exposure by default.
- **Socket security:** `SocketTransport` uses Unix domain sockets by default (filesystem permissions apply).
- **Message size limits:** The `TranslationEngine` enforces a 1 MB message-size limit to prevent memory exhaustion.
- **Queue overflow protection:** Frontend adapter queues are bounded (default 100 messages). Overflow triggers FIFO eviction with error response.
- **Snapshot storage:** Snapshots are stored on the local filesystem. Access is governed by filesystem permissions.
- **Environment variable injection:** Transport configuration is passed via environment variables to the worker — ensure the worker process trusts its parent environment.
