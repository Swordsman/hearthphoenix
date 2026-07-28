# Work Order: `svc.herd.method-schemas`

> Generated from `fleet-integration-cycle` dag.json (spec commit `b39a342`). This file is the complete brief. You do not need the DAG, the design spec, or any other task.

## Task
**ID**: `svc.herd.method-schemas`
**Name**: Expose new FleetManager methods as MCP tools
**Wave**: 1 | **Size**: S

Ensure generate_tools(FleetManager) emits valid MCP tool schemas for the new public methods (status_running/stopped/error/degraded, shutdown, health_all): add/verify type annotations + docstrings so schemas are correct (float-seconds params typed as number, defaults surfaced); private methods excluded. Unit tests: expected tool set generated; annotation-driven param schema; underscore methods excluded.

**Scope note**: annotation/docstring polish + tool-set test

## Acceptance Criteria
- generate_tools emits one tool per new public method
- param schemas correct (typed defaults, float=number)
- private methods excluded
- tool descriptions from docstrings

## Mode
`validated` -- contracts are statically validated, not stub-enforced. Nobody generates a stub for you: implement against the signatures below, and expect integration verification (not a stub harness) to catch a boundary mismatch. Honor the signatures exactly.

## Inputs
- spec 4.4 auto-exposed herd tools
- mcp_schema.generate_tools
- FleetManager method signatures (frozen)

## Expected Outputs
- MCP-ready fleet method schemas

**Artifacts you own (write only these)**:
- hearthphoenix/fleet.py (annotations/docstrings)
- tests/test_herd_tools.py

## Provides Contracts
These are what your work must satisfy. Downstream tasks are being built in parallel against exactly these signatures.

### `contract:svc.herd.method-schemas->svc.herd.server`
**Name**: Server serves the generated tool set
**Type**: interface
**Scope**: internal | **Maturity**: provisional
**Consumer**: `svc.herd.server`
**Contract hash**: `3750e2052bc58347`
**Verification**: test_assertion

**Signature**:
```
output: generate_tools(FleetManager) -> MCP tool schemas for status_*/shutdown/health_all
input: McpWorkerServer(FleetManager(root)) exposes those tools over stdio
```

**Invariants**:
- tool set includes each new public FleetManager method exactly once

**Side Effects**:
- none

**Fixtures**:
_No fixtures on this contract (internal/provisional). Derive your own cases from the invariants above and the acceptance criteria._

**Notes**: Internal to herd chunk.

## Requires Contracts
Interfaces you consume. Do not redesign them; do not implement them.

### `contract:svc.fleet.status-views->svc.herd.method-schemas`
**Name**: status_* methods become MCP tools
**Type**: interface
**Scope**: boundary | **Maturity**: frozen
**Provider**: `svc.fleet.status-views`
**Status**: interface frozen -- build against the signature below. No executable stub exists (mode is `validated`, not `enforced`); the provider is being built in parallel.

**Signature**:
```
output: FleetManager.status_running()/status_stopped()/status_error()/status_degraded() with introspectable signatures + docstrings
input: generate_tools(FleetManager) emits one MCP tool per public method with a valid schema
```

**Invariants**:
- each public status_* method yields exactly one tool
- tool description derived from the method docstring

**Notes**: Boundary fleet->herd. Frozen (spec 4.4).

### `contract:svc.fleet.shutdown-health-agg->svc.herd.method-schemas`
**Name**: shutdown/health_all become MCP tools
**Type**: interface
**Scope**: boundary | **Maturity**: frozen
**Provider**: `svc.fleet.shutdown-health-agg`
**Status**: interface frozen -- build against the signature below. No executable stub exists (mode is `validated`, not `enforced`); the provider is being built in parallel.

**Signature**:
```
output: FleetManager.shutdown(timeout=15.0) and health_all() with introspectable signatures
input: generate_tools emits tools with correct parameter schemas (timeout:number default 15.0)
```

**Invariants**:
- default values reflected in tool schema
- float-seconds params typed as number

**Notes**: Boundary fleet->herd. Frozen (spec 4.4).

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
When finished, write your completion report to `.cbtdag/work-orders/svc.herd.method-schemas.result.md` containing:

- `STATUS: done` or `STATUS: stuck`
- What you built, file by file
- Test results (the actual pytest summary line)
- Anything in the contract that was ambiguous, contradictory, or unimplementable as written. This is high-value signal -- a contract fault is more likely than a worker fault, and saying so is not a failure report.

If you get stuck, say so early with the specific blocker. Do not invent an API to get unstuck: if a dependency does not expose what you need, report that instead. A reported blocker costs one message; a fabricated API that type-checks and passes its own tests can cost an entire subsystem.
