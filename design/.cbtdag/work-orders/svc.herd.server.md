# Work Order: `svc.herd.server`

> Generated from `fleet-integration-cycle` dag.json (spec commit `b39a342`). This file is the complete brief. You do not need the DAG, the design spec, or any other task.

## Task
**ID**: `svc.herd.server`
**Name**: Herd serve adapter (McpWorkerServer over FleetManager)
**Wave**: 2 | **Size**: S

Provide the serve entry the CLI herd command calls: construct McpWorkerServer(FleetManager(root)) and serve() on stdio, exposing the generated fleet tool set. Unit/integration test: server constructs with the fleet tool set and completes an MCP stdio handshake.

**Scope note**: serve wiring + handshake test

## Acceptance Criteria
- serve entry builds McpWorkerServer(FleetManager(root))
- serves the fleet tool set on stdio
- completes an MCP handshake

## Mode
`validated` -- contracts are statically validated, not stub-enforced. Nobody generates a stub for you: implement against the signatures below, and expect integration verification (not a stub harness) to catch a boundary mismatch. Honor the signatures exactly.

## Inputs
- spec 4.6 herd server
- mcp_server.McpWorkerServer
- generated tool set

## Expected Outputs
- herd serve adapter

**Artifacts you own (write only these)**:
- hearthphoenix/fleet.py or hearthphoenix/herd.py (serve entry)
- tests/test_herd_server.py

## Provides Contracts
These are what your work must satisfy. Downstream tasks are being built in parallel against exactly these signatures.

### `contract:svc.herd.server->svc.cli.subcommands-mcp-herd`
**Name**: CLI herd command launches the serve adapter
**Type**: interface
**Scope**: boundary | **Maturity**: frozen
**Consumer**: `svc.cli.subcommands-mcp-herd`
**Contract hash**: `1ce3400cc534467c`
**Verification**: test_assertion

**Signature**:
```
output: serve entry: McpWorkerServer(FleetManager(root)).serve() on stdio (blocking)
input: hearthphoenix herd --root DIR resolves root then calls the serve entry
```

**Invariants**:
- herd requires a resolvable root (explicit --root or HEARTH_PHOENIX_FLEET_ROOT), else usage error (exit 2)
- serve speaks the MCP stdio handshake

**Side Effects**:
- blocking process serving stdio

**Fixtures**:
- **herd-handshake**
  - given: `{'argv': ['herd', '--root', '/run/fleet'], 'root_exists': True}`
  - expect: `{'action': 'serve', 'transport': 'stdio', 'handshake': 'ok'}`
  - note: happy path: herd serves and handshakes
- **herd-no-root**
  - given: `{'argv': ['herd'], 'env_HEARTH_PHOENIX_FLEET_ROOT': None}`
  - expect **error**: `{'type': 'usage-error', 'exit_code': 2, 'reason': 'no --root and no HEARTH_PHOENIX_FLEET_ROOT'}`
  - note: error case: unresolved root is a usage error

**Notes**: Boundary herd->cli. Frozen (spec 4.6).

## Requires Contracts
Interfaces you consume. Do not redesign them; do not implement them.

### `contract:svc.herd.method-schemas->svc.herd.server`
**Name**: Server serves the generated tool set
**Type**: interface
**Scope**: internal | **Maturity**: provisional
**Provider**: `svc.herd.method-schemas`
**Status**: provisional, provider is upstream inside your own chunk -- its real implementation should exist before you start.

**Signature**:
```
output: generate_tools(FleetManager) -> MCP tool schemas for status_*/shutdown/health_all
input: McpWorkerServer(FleetManager(root)) exposes those tools over stdio
```

**Invariants**:
- tool set includes each new public FleetManager method exactly once

**Notes**: Internal to herd chunk.

## Semantic Conventions
Authoritative interpretations for this project. Do not guess or substitute your own -- a component can be individually correct and still be mutually anti-symmetric with its neighbours if it invents a convention.

- **env-prefix**: All environment variables use the HEARTH_PHOENIX_ prefix (no TH), matching the existing quirk. New vars this cycle: HEARTH_PHOENIX_BOOTSTRAP_FIFO, HEARTH_PHOENIX_BOOTSTRAP_STATE, HEARTH_PHOENIX_FLEET_ROOT (CLI default root).
- **timeouts**: All timeouts/intervals are float seconds. Intervals/deadlines are measured with time.monotonic(); on-disk timestamps are wall-clock epoch floats (time.time()).
- **atomic-files**: state/meta/health JSON files are always written atomically (temp file + os.rename in the same directory). Reader robustness: every reader treats a missing or unparseable file -- or a missing directory, including the fleet root itself -- as 'absent' plus a logged warning, never an exception that propagates. A corrupt hand-edited meta.json must not crash the watch loop or a status call.
- **run-dir-layout**: Per-service run dir (0700) holds: fifo (command channel), state.json (bootstrap-owned), meta.json (operator/launch-owned: group, priority, health spec, resurrection record), health.json (watch-loop-owned), owner.lock (policy-authority claim), bootstrap.log (bootstrap+daemon stdio). The fleet root additionally holds watch.lock (single-watcher claim). Every JSON file has exactly one writing component; the log is the deliberate exception, shared by bootstrap and daemon via an inherited append-mode fd.
- **code-style**: AGENTS.md (Code style) is authoritative and rides into every work order: from __future__ import annotations, PEP 604 unions, docstrings on public APIs, stdlib-only, module-level logger = logging.getLogger(__name__), relative intra-package imports.
- **platform**: Linux is the supported target (subreaper, /proc jiffies); non-Linux behavior is best-effort, unchanged from existing code.

## Testing Requirements
Tests are part of this task, not a follow-up. The task is not done until its tests pass.

- Include every fixture above in the test suite -- they are the floor, not the ceiling.
- Beyond fixtures, write unit tests for internal correctness: state transitions, side effects, and semantic alignment with the conventions.
- Prefer tests that set up a realistic condition with exactly one provably correct outcome, so any deviation registers as a failure. Avoid tests that check only whether one specific thing went wrong one specific way.
- Run the suite with `python3 -m pytest` (the checked-in `.venv` has no pytest installed).
- `pisces` is an OPTIONAL dependency, installed editable from a sibling checkout at `../pisces`. Its git checkout state is therefore runtime state: a stale sibling produces ImportErrors that read like code bugs. If an optional-dependency import fails, verify the dependency's checkout is current (`git fetch && git status`) before concluding the calling code is wrong.

## Chunk Context
**Chunk**: `herd` -- Herd MCP additions (mcp_schema/mcp_server wiring)
**Readiness gate**: boundary contracts frozen; method-schemas precedes server internally

**Boundary contracts this chunk exposes to the rest of the build**:
- contract:svc.fleet.status-views->svc.herd.method-schemas
- contract:svc.fleet.shutdown-health-agg->svc.herd.method-schemas
- contract:svc.herd.server->svc.cli.subcommands-mcp-herd

A chunk-internal failure stays inside the chunk. A boundary-contract failure propagates to every consumer, so boundary signatures are the part to be most literal about.

## Reporting
When finished, write your completion report to `.cbtdag/work-orders/svc.herd.server.result.md` containing:

- `STATUS: done` or `STATUS: stuck`
- What you built, file by file
- Test results (the actual pytest summary line)
- Anything in the contract that was ambiguous, contradictory, or unimplementable as written. This is high-value signal -- a contract fault is more likely than a worker fault, and saying so is not a failure report.

If you get stuck, say so early with the specific blocker. Do not invent an API to get unstuck: if a dependency does not expose what you need, report that instead. A reported blocker costs one message; a fabricated API that type-checks and passes its own tests can cost an entire subsystem.
