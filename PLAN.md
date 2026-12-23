# HearthPhoenix Rebuild Plan

> **Status (2026-07-20): implemented.** Phases 1-3 exist in code with a
> green unit suite at the time (contracts, guarantees, snapshot/lifecycle,
> all five transports, supervisor, wrappers). This file is kept as the
> original design record.
>
> **Status note (2026-12-22, completion cycle, version 0.3.0).** The plan
> below is history; the code, AGENTS.md and readme-docs/ describe what is
> built. Differences worth knowing: snapshots are named
> `<basename>.<YYYYMMDD-HHMMSS>` with a `safe` symlink (not
> `snapshot-...` directories and a `.safe` pointer); supervisor states are
> `cold`, `running`, `updated`, `rolling_back`, `degraded`, `quarantined`;
> a crash loop no longer escalates to a terminal state but climbs the
> autonomous recovery ladder (restart, rollback, older, clean, quarantine
> with reprobe; spec 5.2.17); missing settings never block (spec 5.2.18).
> Open question 2 (meta-supervisor / self-hotswap) is answered by hold-mode
> bootstraps plus plain nesting: a Supervisor using `BootstrapLifecycle`
> owns its worker's bootstrap in hold mode, and the Supervisor itself can
> run as an auto-mode fleet service. There is no separate grandparent
> hotswap mechanism.

## Goal
Rebuild HearthPhoenix as a production-grade, contract-driven **supervisor/worker harness** with pluggable transports and full hotswap capability.

## Core Pattern
- **Supervisor** (parent process): immortal, lightweight, no business logic
- **Worker** (child subprocess): disposable, contains all business logic
- **Transport** (pluggable): parent↔child communication channel
- **SnapshotManager**: immutable versioned backups with `.safe` pointer
- **Lifecycle**: start → health-check → update (kill old → start new → validate → promote/revert)

---

## Phase 1: Contracts & Core Abstractions

### Contract System
- `Contract` base class with pre/post/invariant validation hooks
- `assert_precondition()`, `assert_postcondition()`, `assert_invariant()` decorators
- Runtime contract violations raise `ContractViolationError` (fail-fast)
- Contracts on: Transport, Worker, Supervisor public APIs

### Core Interfaces

```python
class Transport(Contract):
    def configure(self) -> RuntimeConfig: ...        # env vars / CLI args for child
    def on_supervisor_start(self) -> None: ...       # parent-side init
    def health_check(self, timeout: float) -> HealthResult: ...
    def shutdown(self, graceful: bool = True) -> None: ...
    def is_connected(self) -> bool: ...
    def on_supervisor_stop(self) -> None: ...        # cleanup

class Worker(Contract):
    def run(self, config: RuntimeConfig) -> None: ... # blocking entry point
    def on_shutdown_signal(self) -> None: ...         # SIGTERM handler

class SnapshotManager(Contract):
    def snapshot(self, source_path: Path, label: str) -> Snapshot: ...
    def promote(self, snapshot: Snapshot) -> None: ... # mark as .safe
    def restore(self, target_path: Path) -> None: ...  # restore .safe to path
    def prune(self, keep: int = 5) -> None: ...        # delete old snapshots

class HealthCheck(Contract):
    def check(self, transport: Transport) -> HealthResult: ...
```

---

## Phase 2: SnapshotManager & WorkerLifecycle

### SnapshotManager
- Timestamped directories in `.hearthphoenix/snapshots/`
- `.hearthphoenix/safe` → symlink to last known good snapshot
- Atomic copy-on-write semantics where possible
- Prune policy: keep N snapshots + .safe

### WorkerLifecycle
- `spawn(cmd: list[str], config: RuntimeConfig) -> Popen`
- `kill(proc: Popen, graceful_timeout: float) → bool` (returns True if graceful, False if SIGKILL)
- `await_healthy(transport, timeout, retries) -> HealthResult`
- `rollback_and_restart()` on failure

---

## Phase 3: Transport Implementations

All transports implement the `Transport` contract.

| Transport | Mechanism | Use Case |
|-----------|-----------|----------|
| `RestTransport` | HTTP localhost | Claude Bridge style, easy to debug |
| `SocketTransport` | Unix domain socket / TCP | Fast, local-only, binary protocol |
| `FileTransport` | Shared file + inotify/watch | No ports, simple polling |
| `PipeTransport` | stdin/stdout JSON lines | No filesystem, direct pipe |
| `CliTransport` | Command invocation + exit codes | One-shot or polling workers |

**Transport discovery:** Worker receives transport type + config via env vars (`HEARTH_PHOENIX_TRANSPORT=rest`, `HEARTH_PHOENIX_REST_PORT=...`). Worker imports the matching transport and binds to it.

---

## Phase 4: Supervisor

### Responsibilities
- Owns Transport, SnapshotManager, WorkerLifecycle
- Exposes control API: `start()`, `update(source_path)`, `stop()`, `status()`
- Main loop: monitor child PID + transport connectivity
- On unexpected child death: check crash-loop window → restart `.safe` or escalate

### Update Flow (transactional)
1. Validate new source (syntax check, schema if applicable)
2. Snapshot current → `snapshot-YYYYMMDD-HHMMSS`
3. Stop old worker (graceful → forceful)
4. Start new worker with new source
5. Poll health via transport
6. **Commit:** promote snapshot to `.safe`, done
7. **Rollback:** kill new worker, restore `.safe` source, restart old worker

### Hotswap of Supervisor Internals
- Transport, HealthCheck, SnapshotManager injected via constructor
- Can be swapped at runtime via `supervisor.reconfigure(...)` without restarting the supervisor process itself
- Supervisor code updates: out of scope (would require a grandparent process)

---

## Phase 5: Worker SDK

### `hearthphoenix.worker` module
- `WorkerApp` base class: handles transport bootstrap, signal handling, health response
- `@health_endpoint` decorator for custom health checks
- `@shutdown_endpoint` decorator for graceful cleanup
- Auto-discovery of transport from env vars

### Example
```python
from hearthphoenix.worker import WorkerApp

app = WorkerApp()

@app.health_check
def check():
    return {"status": "ok", "load": 0.3}

@app.run
def main():
    # business logic here
    pass
```

---

## Phase 6: Testing & Validation

- Unit tests for each transport (mock child process)
- Integration tests: real supervisor + real worker, verify hotswap and rollback
- Contract violation tests: ensure bad implementations fail fast
- Crash-loop detection test: verify supervisor gives up after N rapid crashes
- Transport swap test: verify supervisor can change transports without restart

---

## File Structure

```
code-combo/hearthphoenix/
├── hearthphoenix/
│   ├── __init__.py
│   ├── contracts.py          # Contract, pre/post/invariant decorators
│   ├── supervisor.py         # Supervisor orchestrator
│   ├── lifecycle.py          # WorkerLifecycle (spawn, kill, await, rollback)
│   ├── snapshot.py           # SnapshotManager
│   ├── health.py             # HealthCheck, HealthResult, CrashLoopDetector
│   ├── worker/               # Worker SDK
│   │   ├── __init__.py
│   │   ├── app.py
│   │   └── signals.py
│   └── transports/           # All transport implementations
│       ├── __init__.py
│       ├── base.py           # Transport ABC
│       ├── rest.py
│       ├── socket.py
│       ├── file.py
│       ├── pipe.py
│       └── cli.py
├── examples/
│   └── http_worker.py        # REST transport demo
├── tests/
│   ├── test_contracts.py
│   ├── test_supervisor.py
│   ├── test_lifecycle.py
│   ├── test_snapshot.py
│   └── test_transports/
│       ├── test_rest.py
│       ├── test_socket.py
│       └── test_file.py
├── pyproject.toml
└── README.md
```

---

## Open Questions

1. **Contract enforcement level:** Compile-time (mypy protocols) + runtime (decorators), or runtime only?
2. **Grandparent hotswap:** Do we want a meta-supervisor that can hotswap the supervisor itself?
3. **Cross-platform:** Unix only (signals, domain sockets) or Windows-compatible (TCP sockets, temp files)?
