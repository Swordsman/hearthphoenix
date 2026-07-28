# Work Order: `svc.fleet.status-views`

> Generated from `fleet-integration-cycle` dag.json (spec commit `272ff8d`). This file is the complete brief. You do not need the DAG, the design spec, or any other task.

## Task
**ID**: `svc.fleet.status-views`
**Name**: FleetManager unified status payload + status_* filtered views
**Wave**: 2 | **Size**: M

Unify status(name) to return the existing fields PLUS generation, respawn, group, priority, health (contents of health.json or null), and the computed status string per the spec 6 status model. status_all() and every status_running()/status_stopped()/status_error()/status_degraded() filter view return this SAME shape -- filters filter, they never reshape. Status model (spec 6 fix): running = bootstrap alive AND daemon alive AND not degraded; error = bootstrap alive AND daemon held-dead (unhandled crash) ONLY; degraded = health.json degraded; stopped = intentionally down (state 'stopped', bootstrap alive or not) OR no live bootstrap -- a mid-update() window or intentional stop is 'stopped', never 'error'. daemon_alive always procid-checked. Reads the new bootstrap state schema and per-service health.json robustly (missing/corrupt -> absent + logged warning, never crash). Unit tests: unified payload shape identical across status_all and all filters (filters never reshape); each classification incl. held-dead=error, stopped-vs-error boundary (intentional stop / mid-update = stopped), procid-reuse-not-alive, degraded-overrides-running, missing-health-json-not-degraded, corrupt-file-does-not-crash.

**Scope note**: unified payload + status model fix + reader robustness + tests

## Acceptance Criteria
- status(name)/status_all()/all filter views return the same unified payload shape (generation, respawn, group, priority, health, computed status); filters never reshape (direct test)
- status model exactly per spec 6: error = held-dead ONLY; intentional stop or mid-update() = stopped, never error (direct test for the boundary)
- daemon_alive procid-checked (PID reuse != alive); degraded overrides running; missing health.json != degraded
- corrupt/missing state or health file -> absent + logged warning, never crash

## Mode
`validated` -- contracts are statically validated, not stub-enforced. Nobody generates a stub for you: implement against the signatures below, and expect integration verification (not a stub harness) to catch a boundary mismatch. Honor the signatures exactly.

## Inputs
- spec 4.4 unified status payload
- spec 6 status model fix (error=held-dead only, stopped=intentional/mid-update) + reader robustness
- bootstrap state schema (frozen)
- health.json schema (frozen)

## Expected Outputs
- unified status payload + status_* views

**Artifacts you own (write only these)**:
- hearthphoenix/fleet.py (status views)
- tests/test_fleet_status.py

## Provides Contracts
These are what your work must satisfy. Downstream tasks are being built in parallel against exactly these signatures.

### `contract:svc.fleet.status-views->svc.herd.method-schemas`
**Name**: status_* methods become MCP tools
**Type**: interface
**Scope**: boundary | **Maturity**: frozen
**Consumer**: `svc.herd.method-schemas`
**Contract hash**: `d083f19cd66aa347`
**Verification**: schema_validation

**Signature**:
```
output: FleetManager.status_running()/status_stopped()/status_error()/status_degraded() with introspectable signatures + docstrings
input: generate_tools(FleetManager) emits one MCP tool per public method with a valid schema
```

**Invariants**:
- each public status_* method yields exactly one tool
- tool description derived from the method docstring

**Side Effects**:
- none

**Fixtures**:
- **status-running-tool**
  - given: `{'method': 'status_running', 'signature': '() -> dict'}`
  - expect: `{'tool': {'name': 'status_running', 'input_schema': {'type': 'object', 'properties': {}}}}`
  - note: happy path: zero-arg method -> empty-properties tool
- **private-method-excluded**
  - given: `{'method': '_read_state', 'signature': '(name) -> dict'}`
  - expect **error**: `{'type': 'excluded', 'reason': 'underscore-prefixed methods are not exposed as tools'}`
  - note: error case: only public methods become tools

**Notes**: Boundary fleet->herd. Frozen (spec 4.4).

### `contract:svc.fleet.status-views->svc.cli.subcommands-fleet`
**Name**: CLI status-* subcommands delegate to status_* views
**Type**: interface
**Scope**: boundary | **Maturity**: frozen
**Consumer**: `svc.cli.subcommands-fleet`
**Contract hash**: `5761a8299e199d17`
**Verification**: test_assertion

**Signature**:
```
output: FleetManager.status_running()/status_stopped()/status_error()/status_degraded() -> dict of the unified status payload (generation, respawn, group, priority, health, computed status); filters filter, never reshape
input: hearthphoenix fleet status-running|status-stopped|status-error|status-degraded render the corresponding view
```

**Invariants**:
- exit 0 on success; each subcommand maps 1:1 to a status_* method
- every view returns the same unified payload shape

**Side Effects**:
- none

**Fixtures**:
- **status-degraded-render**
  - given: `{'argv': ['fleet', 'status-degraded'], 'degraded': ['svcB']}`
  - expect: `{'exit_code': 0, 'listed': ['svcB']}`
  - note: happy path
- **unknown-status-subcommand**
  - given: `{'argv': ['fleet', 'status-frobnicate']}`
  - expect **error**: `{'type': 'usage-error', 'exit_code': 2, 'reason': 'argparse rejects unknown subcommand'}`
  - note: error case: usage error exit code 2

**Notes**: Boundary fleet->cli. Frozen (spec 4.6, 6 status model).

## Requires Contracts
Interfaces you consume. Do not redesign them; do not implement them.

### `contract:svc.fleet.launch-meta-mutex->svc.fleet.status-views`
**Name**: Status views read meta.json
**Type**: schema
**Scope**: internal | **Maturity**: provisional
**Provider**: `svc.fleet.launch-meta-mutex`
**Status**: provisional, provider is upstream inside your own chunk -- its real implementation should exist before you start.

**Signature**:
```
output: meta.json = {group:str|null, priority:int, health:dict|null}
input: status_* views read meta.json for grouping/priority
```

**Invariants**:
- meta.json written atomically

**Notes**: Internal to fleet chunk.

### `contract:svc.health.core->svc.fleet.status-views`
**Name**: Status views read health.json
**Type**: schema
**Scope**: boundary | **Maturity**: frozen
**Provider**: `svc.health.core`
**Status**: interface frozen -- build against the signature below. No executable stub exists (mode is `validated`, not `enforced`); the provider is being built in parallel.

**Signature**:
```
output: per-service health.json (atomic) = {status:'healthy'|'unhealthy'|'degraded', consecutive_failures:int, last_check:float, generation:int}; absence = not watched
input: status_running/stopped/error/degraded compute the service status model, folding in health.json (degraded overrides running)
```

**Invariants**:
- status model: running = bootstrap alive AND daemon alive AND not degraded; error = bootstrap alive AND daemon dead/held; degraded = health loop gave up; stopped = no live bootstrap
- health.json absent => service treated as not-watched, not degraded

**Notes**: Boundary health->fleet. Frozen. Status model + health.json schema (spec 4.5, 6).

### `contract:mech.bootstrap.state-generation->svc.fleet.status-views`
**Name**: Fleet status reads bootstrap state file
**Type**: schema
**Scope**: boundary | **Maturity**: frozen
**Provider**: `mech.bootstrap.state-generation`
**Status**: interface frozen -- build against the signature below. No executable stub exists (mode is `validated`, not `enforced`); the provider is being built in parallel.

**Signature**:
```
output: state file with status/daemon/reaped/generation per the new schema
input: FleetManager.status()/status_* read status, daemon liveness (procid-checked), reaped children, and generation into the unified status payload (generation, respawn, group, priority, health, computed status)
```

**Invariants**:
- daemon_alive is procid-checked
- error = bootstrap alive AND daemon held-dead (unhandled crash) ONLY; an intentional stop (state 'stopped') or a mid-update() window is 'stopped', never 'error'
- reaped child deaths surfaced in status
- all views return the unified payload shape; filters never reshape
- missing/corrupt state file reads as absent + logged warning, never raises

**Notes**: Boundary bootstrap->fleet. Frozen. Status model fix (error=held-dead only) + unified payload + procid liveness (spec 4.4, 6). Existing fleet.status reader updated for new schema.

## Semantic Conventions
Authoritative interpretations for this project. Do not guess or substitute your own -- a component can be individually correct and still be mutually anti-symmetric with its neighbours if it invents a convention.

- **env-prefix**: All environment variables use the HEARTH_PHOENIX_ prefix (no TH), matching the existing quirk. New vars this cycle: HEARTH_PHOENIX_BOOTSTRAP_FIFO, HEARTH_PHOENIX_BOOTSTRAP_STATE, HEARTH_PHOENIX_FLEET_ROOT (CLI default root).
- **dir-perms**: run/service directories are created 0700; FIFO write access is daemon control, so directories must not be group/world writable.
- **timeouts**: All timeouts/intervals are float seconds. Intervals/deadlines are measured with time.monotonic(); on-disk timestamps are wall-clock epoch floats (time.time()).
- **priority**: priority is int, default 0. Shutdown order is ascending (0 stops first); higher priority = more foundational = stops last. Start order (future) would be the reverse. Group is a label only -- it filters and reports; it never affects ordering this cycle (priority does).
- **status-model**: Service status: running = bootstrap alive AND daemon alive AND not degraded; error = bootstrap alive AND daemon held-dead (unhandled crash) ONLY; degraded = health loop gave up (crash-loop); stopped = intentionally down -- state 'stopped' (bootstrap alive or not) OR no live bootstrap. An intentional stop or a mid-update() window is 'stopped', never 'error'. daemon_alive is always procid-checked (PID reuse never counts as alive).
- **atomic-files**: state/meta/health JSON files are always written atomically (temp file + os.rename in the same directory). Reader robustness: every reader treats a missing or unparseable file -- or a missing directory, including the fleet root itself -- as 'absent' plus a logged warning, never an exception that propagates. A corrupt hand-edited meta.json must not crash the watch loop or a status call.
- **run-dir-layout**: Per-service run dir (0700) holds: fifo (command channel), state.json (bootstrap-owned), meta.json (operator/launch-owned: group, priority, health spec, resurrection record), health.json (watch-loop-owned), owner.lock (policy-authority claim), bootstrap.log (bootstrap+daemon stdio). The fleet root additionally holds watch.lock (single-watcher claim). Every JSON file has exactly one writing component; the log is the deliberate exception, shared by bootstrap and daemon via an inherited append-mode fd.
- **meta-trust-boundary**: meta.json (including cmd-probe argv) is trusted input: it lives inside the 0700 fleet root and probes run with the watch loop's privileges. Nothing outside the fleet root's owner can define probes. meta.json is directly editable trusted input (no set-meta verb this cycle).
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
**Chunk**: `fleet` -- FleetManager extensions (fleet.py)
**Readiness gate**: boundary contracts frozen; launch-meta-mutex precedes status/shutdown internally

**Boundary contracts this chunk exposes to the rest of the build**:
- contract:svc.fleet.launch-meta-mutex->svc.health.core
- contract:svc.health.core->svc.fleet.status-views
- contract:svc.health.core->svc.fleet.shutdown-health-agg
- contract:mech.bootstrap.state-generation->svc.fleet.status-views
- contract:svc.fleet.status-views->svc.herd.method-schemas
- contract:svc.fleet.shutdown-health-agg->svc.herd.method-schemas
- contract:svc.fleet.launch-meta-mutex->svc.cli.subcommands-fleet
- contract:svc.fleet.status-views->svc.cli.subcommands-fleet
- contract:svc.fleet.shutdown-health-agg->svc.cli.subcommands-fleet

A chunk-internal failure stays inside the chunk. A boundary-contract failure propagates to every consumer, so boundary signatures are the part to be most literal about.

## Reporting
When finished, write your completion report to `.cbtdag/work-orders/svc.fleet.status-views.result.md` containing:

- `STATUS: done` or `STATUS: stuck`
- What you built, file by file
- Test results (the actual pytest summary line)
- Anything in the contract that was ambiguous, contradictory, or unimplementable as written. This is high-value signal -- a contract fault is more likely than a worker fault, and saying so is not a failure report.

If you get stuck, say so early with the specific blocker. Do not invent an API to get unstuck: if a dependency does not expose what you need, report that instead. A reported blocker costs one message; a fabricated API that type-checks and passes its own tests can cost an entire subsystem.
