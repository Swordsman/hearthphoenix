# HearthPhoenix: Guide for Coding Agents

## Project Overview

**HearthPhoenix** is a process supervisor library for Python. A Supervisor runs a worker as a
child process, checks its health over a pluggable transport, swaps in new versions
transactionally (snapshot, swap, health check, commit or roll back), and recovers from runtime
failures with an autonomous recovery ladder. Around that core sit a daemon wrapper with
protocol-translating adapters, a subreaper bootstrap per long-lived service, a fleet manager
with a health loop, and MCP servers for a worker object and for the fleet.

- **Package name:** `hearthphoenix`
- **Version:** 0.3.0 (alpha). `hearthphoenix.__version__` and `pyproject.toml` carry the same
  literal; `tests/test_package_surface.py` checks they match.
- **Python:** 3.10+. **Platform:** Linux is the supported target (subreaper, `/proc` jiffies);
  other platforms are best effort.
- **License:** MIT (declared in `pyproject.toml`; no LICENSE file yet).
- **Build system:** [hatchling](https://hatch.pypa.io/)
- **Console script:** `hearthphoenix` (`hearthphoenix.cli:main`); `python -m hearthphoenix` is
  equivalent.

## Status

The completion cycle planned in `design/completion/` (spec `spec_v1.0.0.md`, DAG
`completion-dag.json`) is implemented: worker endpoints, supervisor fixes, wrapper fixes,
multi-method contracts, the fleet integration cycle, the recovery ladder (spec 5.2.17, F16),
the missing-settings rule (spec 5.2.18, F17), tested examples and packaging. The older plans
(`PLAN.md`, `PHASE2_CHECKLIST.md`, `dag.json`) are history; their status notes say what changed.

Out of scope and not done: publishing to PyPI, a LICENSE file, CI configuration, Windows and
macOS work, `bootstrap.log` rotation (use logrotate with `copytruncate`), and updating the copy
of this package inside the sync-swords plugin repository (that copy is stale).

## Development Principles

- **Substance over performance, accuracy over speed.** Before acting on any system-state
  question, write one sentence: "The question asks X, which requires Y, and this command
  produces Z." If Z does not match Y, find a different command.
- **No runtime step waits on a human.** A person may never come. Every recovery decision is
  made ahead of time, in code: classify the failure from what is observable, never repeat the
  same failing action indefinitely (escalate to a different one), checkpoint every recovery
  action so it is reversible, and emit events for whoever watches without depending on them
  (spec 5.2.17).
- **Missing settings never block.** A missing, unset or unusable setting gets a sensible default
  from context, one WARNING naming the setting and the value used, and the code carries on. A
  hard error is kept only where proceeding would do damage: a duplicate launch over a live
  bootstrap, an owner lock held by a live foreign owner, a generation (CAS) mismatch, a FIFO
  line of 4096 bytes or more, a contract violation, `update()` with no derivable worker path
  (spec 5.2.18). New code follows the same rule; `hearthphoenix/defaults.py` holds the shared
  helpers.
- **Every example and runnable doc block is tested.** `tests/integration/test_examples.py` runs
  `examples/`; `tests/test_docs_examples.py` runs every ```python block that starts with
  `# doctest: run` in `README.md` and `readme-docs/*.md`. Other python blocks start with
  `# illustrative`.

## Core Architecture

```
Supervisor (policy owner for one worker)
  ├── Transport (parent-side health client: rest, socket, file, pipe, cli)
  ├── SnapshotManager (timestamped copies + `safe` symlink + promotion history)
  ├── WorkerLifecycle (spawn in own session, group kill, await_healthy, rollback_and_restart)
  │     └── BootstrapLifecycle (same interface, worker runs under a bootstrap in hold mode)
  ├── Ladder (recovery ladder: restart -> rollback -> older -> clean -> quarantine)
  └── Contract system (WorkerContract, @contract, ContractVerifier, GuaranteeMatrix)

Worker (disposable child process)
  └── WorkerApp + WorkerEndpoint (serves the transport's wire protocol)

DaemonWrapper (external daemon) -> InterfaceRegistry -> TranslationEngine -> adapters

Bootstrap (subreaper, one per service, FIFO commands, state.json)
  └── FleetManager (root dir of services) + FleetHealthLoop (health.json, recovery ladder)
        └── herd (FleetManager over MCP stdio)
```

`update()` sequence: syntax-check the source, snapshot the current worker, stop it, copy the new
source over `worker_path`, spawn, health-check, then commit (snapshot and promote) or roll back
(restore `safe` and respawn). An intent marker (`update.intent` in the snapshot dir) makes an
interrupted update roll back on the next `start()`.

Supervisor states: `cold`, `running`, `updated` (new version spawned, health pending),
`rolling_back`, `degraded` (rollback failed; recovery under way), `quarantined` (ladder
exhausted; no worker runs except scheduled reprobe trials).
`quarantined` replaced the old terminal `unrecoverable` state, which is no longer emitted;
quarantine reprobes on a schedule and re-arms by itself.

## Technology Stack

| Area | Technology |
|------|------------|
| Language | Python 3.10+ (`from __future__ import annotations` throughout) |
| Build | hatchling (PEP 517) |
| Testing | pytest 7.0+, pytest-asyncio 0.21+, pytest-timeout 2.1+ (`timeout = 300` per test) |
| Dependencies | **Zero runtime dependencies**: standard library only |
| Optional | `pisces` (s-expression transforms) from a source checkout on `PYTHONPATH`; tested with pisces 0.1.0 at commit `928b8fe`; not a declared extra because it is not on PyPI |
| Logging | stdlib `logging`, optional JSON formatter |

## Build and Test Commands

```bash
# Install with dev tools (pytest, pytest-asyncio, pytest-timeout, build)
pip install -e ".[dev]"

# Run all tests (the leak guard fails the session if a test leaves a process running)
python -m pytest

# Include the optional pisces tests
PYTHONPATH=$PWD:/path/to/pisces python -m pytest

# Skip slow tests (packaging build, long fleet scenarios)
python -m pytest -m "not slow"

# Build wheel and sdist
python -m build
```

No linter, formatter or type checker is configured.

## Command Line

The `hearthphoenix` console script (`python -m hearthphoenix` is equivalent) is a thin
argparse dispatcher. Exit codes: 0 success, 1 operational failure, 2 usage error.
`--root DIR` may go before or after the subcommand; it defaults to
`$HEARTH_PHOENIX_FLEET_ROOT`, and an explicit flag wins. With neither, `fleet`, `bootstrap`
(sugar form) and `herd` exit 2: the fleet root names which services a command acts on, so it is
not guessed. A malformed optional value (for example `--priority abc`, `--respawn bogus`,
`--interval -1`, invalid `--health-json`, an `--env` entry without `=`) logs one WARNING naming
the flag and the default used, then proceeds (spec 5.2.18). `hearthphoenix --help` and each
subcommand's `--help` are the source of truth.

| Command | What it does |
|---------|--------------|
| `hearthphoenix fleet launch [--group G] [--priority N] [--respawn auto\|hold] [--health-json JSON] [--env KEY=VALUE]... [--graceful-timeout S] NAME [--] CMD...` | `FleetManager.launch`; flags land in `meta.json`. With `--`, options may also follow NAME. Defaults: priority 0, respawn `auto`, pid probe, graceful timeout 30.0 |
| `hearthphoenix fleet status [NAME]` | Unified status payload of one or all services; `status` is `running`, `error`, `degraded`, `quarantined` or `stopped` |
| `hearthphoenix fleet status-running` / `status-stopped` / `status-error` / `status-degraded` | Filtered views, one per `FleetManager.status_*` method (`FleetManager.status_quarantined()` has no CLI view; use `fleet status`) |
| `hearthphoenix fleet restart NAME` | Cycle the daemon; resurrects a stopped service from `meta.json`; re-arms a quarantined one |
| `hearthphoenix fleet stop NAME [--keep-bootstrap] [--timeout S]` | Stop one service (default timeout 15.0; unknown NAME: exit 1) |
| `hearthphoenix fleet shutdown [--timeout S]` | Ordered stop: ascending priority, then name; hold-mode services with a live owner go last |
| `hearthphoenix fleet stop-all [--timeout S]` | Emergency unordered stop |
| `hearthphoenix fleet list` / `fleet health` | Known services / latest `health.json` of each |
| `hearthphoenix fleet watch [--interval S]` | `FleetHealthLoop` in the foreground (default interval 10.0); runs the recovery ladder for auto-mode services; SIGTERM ends it with exit 0; a second watcher on one root exits 1 |
| `hearthphoenix bootstrap NAME --root DIR [--respawn MODE] -- CMD...` | Sugar for `fleet launch` (the other launch flags are forwarded too) |
| `hearthphoenix bootstrap [--fifo F] [--state S] [--graceful-timeout S] [--respawn MODE] [--config-hash H] [--reprobe-interval S] -- CMD...` | Raw bootstrap in the foreground: `--fifo` or `--state` before `--` selects raw mode. Same as `python -m hearthphoenix.bootstrap`, where both paths are optional and default to a private run dir |
| `hearthphoenix mcp MODULE:CLASS` | Serve a worker class's public methods as MCP tools over stdio |
| `hearthphoenix herd --root DIR` | Serve `FleetManager(root)` over MCP stdio |

`python -m hearthphoenix.fleet --root DIR ...` accepts the same fleet subcommands. `fleet watch`
and `herd` are long-running; the supported deployment runs each as an auto-mode fleet service.
Recovery settings have no CLI flag: put a `recovery` object in the fleet root's `fleet.json` (all
services) or pass `recovery=` to `FleetManager.launch` (stored in that service's `meta.json`).

## Project Directory Structure

```
hearthphoenix/                  # Source package
├── __init__.py                 # Public names (lazy, PEP 562), __version__, __all__
├── __main__.py                 # python -m hearthphoenix -> cli.main
├── cli.py                      # hearthphoenix command: fleet, bootstrap, mcp, herd
├── defaults.py                 # F17 helpers: private runtime dir, default paths, number_setting
├── recovery.py                 # Recovery ladder engine: FailureClass, Failure, RecoveryPolicy, Ladder, emit
├── supervisor.py               # Supervisor (start, update, stop, status, reconfigure, recovery ladder host)
├── lifecycle.py                # WorkerLifecycle (spawn, kill, reset, await_healthy, rollback_and_restart)
├── snapshot.py                 # SnapshotManager, Snapshot, replace_path (atomic file/dir replacement)
├── health.py                   # HealthStatus, HealthResult, HealthCheck ABC, CrashLoopDetector
├── contracts.py                # Contract, pre/post/invariant, WorkerContract, @contract, verifier, cache
├── capabilities.py             # CapabilityScanner (AST), Capability, CapabilityReport, GuaranteeLevel
├── guarantees.py               # PerOperationGuarantee, GuaranteeMatrix, DowngradeEngine
├── logging_config.py           # configure_logging(), auto_configure(), JSONFormatter
├── bootstrap.py                # Bootstrap subreaper (FIFO commands, state.json, backoff, reprobe)
├── bootstrap_handle.py         # BootstrapHandle (launch, attach, restart, spawn, stop, shutdown), BootstrapError
├── bootstrap_lifecycle.py      # BootstrapLifecycle, BootstrapProcessProxy, OwnerLock, config_hash
├── procid.py                   # Process identity (pid + start jiffies), PID-reuse-proof liveness
├── lockfile.py                 # Token lock files (owner.lock, watch.lock)
├── fleet.py                    # FleetManager, classify_status, fleet subcommand main
├── fleet_health.py             # FleetHealthLoop, probes, checkpoints, fleet recovery host
├── mcp_schema.py               # MCP tool schemas from type hints and docstrings
├── mcp_server.py               # McpWorkerServer (JSON-RPC over stdio), serve_worker
├── herd.py                     # HerdServer: McpWorkerServer over FleetManager
├── transports/                 # Parent-side health clients
│   ├── base.py                 # Transport ABC
│   ├── rest.py, socket.py, file.py, pipe.py, cli.py
├── worker/                     # Worker SDK
│   ├── app.py                  # WorkerApp (@health_check, @run, @shutdown, @on_message, stopping)
│   ├── endpoints.py            # WorkerEndpoint, Http/Socket/File/Pipe/NullEndpoint, endpoint_from_env
│   └── signals.py              # install_graceful_shutdown(handler, timeout=None)
└── wrappers/                   # Daemon wrapping and interface translation
    ├── daemon_wrapper.py       # DaemonWrapper (lifecycle, backend health, recovery ladder)
    ├── interface_registry.py   # InterfaceRegistry (frontends, admission limit, overflow_count)
    ├── translation_engine.py   # TranslationEngine, MessageTranslator
    ├── protocol.py             # Message, InterfaceDirection
    ├── health_monitor.py       # FileHealthMonitor (advisory)
    ├── queue.py                # BoundedQueue (kept for API compatibility)
    ├── io_contracts.py         # register_io_contract: predicates on adapter I/O
    ├── sexpr_transform.py, sexpr_stdlib.py   # optional pisces s-expression transforms
    └── adapters/               # base.py (InterfaceAdapter, coerce_direction), http_adapter.py, socket_adapter.py, cli_adapter.py, pipe_adapter.py

tests/
├── conftest.py                 # Session leak guard (HEARTH_PHOENIX_TEST_RUN marker in /proc/*/environ)
├── helpers.py                  # free_port() and shared helpers
├── test_*.py                   # Unit tests, one or more files per module (bootstrap*, fleet*,
│                               #   recovery, supervisor*, worker_*, contracts*, mcp_*, herd_*, ...)
├── test_transports/            # Per-transport tests plus parser tolerance
├── test_wrappers_adapters/     # Per-adapter tests
├── test_docs_examples.py       # Runs marked doc blocks; checks doc facts against the code
└── integration/                # Real processes: supervisor, bootstrap, fleet, examples,
                                #   transport matrix, invariants, packaging (slow), CLI smoke

examples/                       # Each one is run by tests/integration/test_examples.py
├── standalone_worker.py, http_worker.py, contract_worker.py   # long-running workers
├── supervised_hotswap.py       # commit and rollback demo
├── daemon_wrapper_example.py   # DaemonWrapper demo
└── self_restart_daemon.py      # daemon that restarts itself through its bootstrap FIFO

design/                         # Design records; design/completion/ holds this cycle's spec, DAG, work orders
NOTES/                          # Decisions and the 2026-12-01 recon log
PLAN.md, PHASE2_CHECKLIST.md, dag.json   # Earlier plans, kept as history
```

## Code Style and Conventions

### General Style
- All modules use `from __future__ import annotations` for PEP 604-style unions.
- Docstrings on all public classes, methods and functions, with reStructuredText references
  (`:class:`, `:meth:`).
- Line length: flexible, generally 100 to 120 characters.
- Imports: stdlib first, then project imports, separated by a blank line. Relative imports within
  the package (`from .module import X`).
- Type annotations on all public APIs, `|` union syntax.
- Module-level `logger = logging.getLogger(__name__)`.
- Errors: invalid arguments raise `ValueError`; bootstrap and fleet operational failures raise
  `BootstrapError`; contract violations raise `ContractViolationError`. Messages name the
  offending value. Missing or unusable settings do not raise (see Development Principles).
- Times: durations are float seconds; deadlines use `time.monotonic()`; persisted timestamps are
  `time.time()` epoch floats.
- JSON state files are written atomically (temp file plus `os.replace` in the same directory);
  readers treat a missing or unparseable file as absent with a logged warning.

### Contracts Pattern

```python
class SomeComponent(Contract):
    @precondition(lambda self, arg: arg > 0)
    @postcondition(lambda result, self, arg: result is not None)
    def method(self, arg: int) -> Any:
        ...
```

- `Contract` is the base class (from `contracts.py`).
- `@precondition(check)`: `check` gets the method's arguments; checked before the call.
- `@postcondition(check)`: `check` gets the return value, then the method's arguments.
- `@invariant(check)`: `check` gets `self`; checked before and after.
- All three take a callable predicate, not a description string.
- All decorators respect `HEARTH_PHOENIX_CONTRACTS=off` (or `0`).
- Violations raise `ContractViolationError` (subclass of `AssertionError`).

### WorkerContract Pattern
```python
class MyWorker(WorkerContract):
    @contract(Operation.STOP)
    def graceful_shutdown(self, timeout: float = 5.0) -> bool: ...

    @contract(Operation.HEALTH_CHECK)
    def health(self) -> HealthResult: ...
```

- `@contract(operation)` takes an `Operation` enum value; a string raises `TypeError`.
- Several methods may declare one operation; `get_contract(op)` returns the first,
  `get_contracts(op)` all of them in definition order, and the operation verifies only if every
  method passes.
- `ContractVerifier` imports the worker file in a fresh subprocess for discovery and for each
  declared method. Workers must therefore keep side effects such as `app.start()` under
  `if __name__ == "__main__":`.
- Undeclared operations stay `UNKNOWN` ("not checked"), by decision C3.

### Dataclass Usage
- `@dataclass(frozen=True)` for value objects (`Message`, `Failure`, `RecoveryPolicy`,
  `Decision`).
- Mutable `@dataclass` for reports and results (`VerificationReport`, `HealthResult`,
  `Snapshot`).
- `field(default_factory=...)` for mutable defaults.

### Threading and Locks
- `Supervisor`: `_op_lock` (RLock) serializes `start`, `update`, `stop`, `reconfigure`; `_lock`
  guards state fields only and is never held across a lifecycle call; lock order is `_op_lock`
  then `_lock`. A daemon monitor thread runs the recovery ladder and never fights an operation
  in progress.
- `SnapshotManager`: `threading.RLock()` for metadata.
- `DaemonWrapper`: one monitor thread for daemon death, backend health and the ladder.
- `Ladder` is not thread-safe; each host keeps one per service behind its own lock.

### Environment Variables
| Variable | Purpose | Default |
|----------|---------|---------|
| `HEARTH_PHOENIX_CONTRACTS` | Runtime contract enforcement, `on`/`off` (also `1`/`0`) | `on` |
| `HEARTH_PHOENIX_TRANSPORT` | Worker endpoint selection: `rest`, `socket`, `file`, `pipe`, `cli`, `http_adapter`, `socket_adapter`, `pipe_adapter`, `cli_adapter`; anything else warns and uses `rest` | `rest` |
| `HEARTH_PHOENIX_LOG_FORMAT` | `text` or `json` (read by `auto_configure()`) | `text` |
| `HEARTH_PHOENIX_LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` | `INFO` |
| `HEARTH_PHOENIX_FLEET_ROOT` | Default fleet root for `hearthphoenix fleet`, `bootstrap` (sugar) and `herd` | unset (then `--root` is required) |
| `HEARTH_PHOENIX_BOOTSTRAP_FIFO` | Set by a bootstrap in its daemon's environment: the control FIFO path | set by the bootstrap |
| `HEARTH_PHOENIX_BOOTSTRAP_STATE` | Set by a bootstrap in its daemon's environment: the `state.json` path | set by the bootstrap |

Transport variables are written into the worker's environment by each transport's or adapter's
`configure()` and read by `endpoint_from_env()`: `HEARTH_PHOENIX_REST_PORT` (default 9876),
`HEARTH_PHOENIX_SOCKET_PATH`, `HEARTH_PHOENIX_SOCKET_HOST`, `HEARTH_PHOENIX_SOCKET_PORT`,
`HEARTH_PHOENIX_HEARTBEAT_PATH`, `HEARTH_PHOENIX_HEARTBEAT_INTERVAL` (default 1.0),
`HEARTH_PHOENIX_CLI_HEALTH_CMD`, `HEARTH_PHOENIX_HTTP_HOST`, `HEARTH_PHOENIX_HTTP_PORT`,
`HEARTH_PHOENIX_HTTP_BACKEND_URL`, `HEARTH_PHOENIX_CLI_CMD`. A socket endpoint with neither path
nor port uses `${XDG_RUNTIME_DIR:-/tmp}/hearthphoenix-<uid>/worker-<pid>.sock`; a file endpoint
without a heartbeat path uses `worker-<pid>.heartbeat.json` in that directory. The test suite
sets `HEARTH_PHOENIX_TEST_RUN` (leak guard marker).

### Where daemon output goes
A worker or daemon run under a bootstrap (`BootstrapHandle.launch`, `FleetManager.launch`,
`BootstrapLifecycle`) has stdin on `/dev/null` and stdout and stderr appended to
`<run dir>/bootstrap.log`, shared with the bootstrap's own log lines. Direct workers
(`WorkerLifecycle`) follow `log_mode`: `devnull` (default), `inherit`, or `file`
(`.hearthphoenix/logs/`). Transports are separate channels and are unaffected, except that a
pipe transport cannot reach a worker under a bootstrap: `BootstrapLifecycle` swaps it for a
socket transport in the service run dir, with one WARNING.

## Testing Instructions

### Test Organization
- **Unit tests:** `tests/test_*.py`.
- **Transport tests:** `tests/test_transports/`.
- **Adapter tests:** `tests/test_wrappers_adapters/`.
- **Integration tests:** `tests/integration/`: anything that starts real processes.
- **Docs tests:** `tests/test_docs_examples.py`.

### Test Patterns
- `tmp_path` for every file a test writes; nothing outside it.
- `tests/conftest.py` leak guard: each session sets `HEARTH_PHOENIX_TEST_RUN`; at session end any
  process carrying it is killed and the session fails with its pid and command line.
- `tests/integration/conftest.py` wraps `Supervisor.start` so every supervisor a test starts is
  stopped at teardown.
- Ports: never assume 9876 is free. Use `tests/helpers.py` `free_port()` when the port must be
  known in advance, port 0 where the API binds and reports it.
- Tests cover success and failure paths (rollback, every recovery rung, quarantine and reprobe,
  contract violations, malformed input).

### Test Execution Notes
- Integration tests spawn real Python processes and may take several seconds each; the full
  suite takes several minutes.
- `-m "not slow"` skips tests marked `slow` (the packaging build among them).
- The packaging test builds in isolated environments and skips, saying why, when the network
  blocks that.

## Key Design Decisions

1. **Contract enforcement is runtime-only and opt-in.** Workers without contracts are not
   penalized; their operations get guarantees from the capability scan (`BEST_EFFORT`,
   `NOT_SUPPORTED` or `UNKNOWN`) instead of `GUARANTEED`.
2. **Backend health is canonical in DaemonWrapper.** After `unhealthy_threshold` consecutive
   failed backend checks the wrapper state is `degraded`; the first healthy check returns it to
   `running`. Frontend adapter health and `FileHealthMonitor` are advisory.
3. **Cache invalidation by worker file hash only.** `VerifiedContractCache` keys on the SHA-256
   of the worker file; changes to imported modules do not invalidate it.
4. **Zero runtime dependencies.** Standard library only.
5. **Recovery is autonomous.** Supervisor, DaemonWrapper and FleetHealthLoop all use the same
   `Ladder`; none has a terminal state that waits for an operator.
6. **Meta-supervision is hold mode plus plain nesting.** A Supervisor using `BootstrapLifecycle`
   runs its worker under a bootstrap in `hold` mode and stays the only restart authority; the
   Supervisor itself can run as an auto-mode fleet service. There is no separate grandparent
   hotswap mechanism.
7. **`Supervisor.wrap()` is deprecated** in favor of `wrap_worker()` and `wrap_daemon()`.

## Security Considerations

- **Process isolation:** workers run as subprocesses in their own session; kills target the
  whole process group.
- **Run directories:** fleet roots, service run dirs and the private runtime dir are created
  0700, because write access to a control FIFO is control over the daemon.
- **Network transports:** `RestTransport`, endpoints and adapters bind `127.0.0.1` by default.
- **Message size limit:** `TranslationEngine` rejects messages over 1 MB.
- **Admission limit:** each frontend has a capacity (`queue_size`, default 100); requests beyond
  it are rejected at once with `queue_overflow`, not queued.
- **Recovery hook:** `on_degraded` runs an operator-supplied argv with the event in `HP_EVENT`;
  treat its config as code.
- **Environment injection:** transport configuration reaches the worker through environment
  variables; the worker trusts its parent's environment.
