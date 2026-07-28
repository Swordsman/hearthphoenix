# Work Order: `svc.fleet.shutdown-health-agg`

> Generated from `fleet-integration-cycle` dag.json (spec commit `b39a342`). This file is the complete brief. You do not need the DAG, the design spec, or any other task.

## Task
**ID**: `svc.fleet.shutdown-health-agg`
**Name**: FleetManager ordered shutdown + emergency stop_all + health_all
**Wave**: 2 | **Size**: M

Add shutdown(timeout=15.0): ordered shutdown in ascending priority (0 stops first; higher = more foundational = stops last), within a tier sequential by service name (determinism over speed; parallel tiers out of scope). The existing stop_all() remains the UNORDERED emergency stop; the ordered-vs-emergency distinction is stated in BOTH docstrings, which double as the MCP tool descriptions agents read. Group is a label only -- it filters/reports, it never affects ordering (priority does). Add health_all(): aggregate the latest per-service health.json results robustly. Unit + integration tests: mixed priorities stop in ascending order (spec 5.8); group does not affect ordering; docstrings state the ordered-vs-emergency distinction; health_all reflects each file and does not fabricate health for unwatched services.

**Scope note**: ordered shutdown + emergency-stop distinction + aggregation + tests

## Acceptance Criteria
- shutdown order ascending by priority, then service name (spec 5.8); group never affects ordering (direct test)
- priority polarity: 0 stops first, highest stops last
- stop_all remains unordered emergency stop; ordered-vs-emergency distinction stated in both docstrings (MCP tool descriptions)
- health_all reflects each health.json robustly; unwatched services not fabricated healthy; timeout honored

## Mode
`validated` -- contracts are statically validated, not stub-enforced. Nobody generates a stub for you: implement against the signatures below, and expect integration verification (not a stub harness) to catch a boundary mismatch. Honor the signatures exactly.

## Inputs
- spec 4.4 shutdown/stop_all-emergency/health_all
- spec 6 priority polarity + group-is-a-label
- meta.json priority
- health.json

## Expected Outputs
- ordered shutdown + emergency stop_all docstrings + health_all

**Artifacts you own (write only these)**:
- hearthphoenix/fleet.py (shutdown/health_all)
- tests/integration/test_ordered_shutdown.py
- tests/test_fleet_health_agg.py

## Provides Contracts
These are what your work must satisfy. Downstream tasks are being built in parallel against exactly these signatures.

### `contract:svc.fleet.shutdown-health-agg->svc.herd.method-schemas`
**Name**: shutdown/health_all become MCP tools
**Type**: interface
**Scope**: boundary | **Maturity**: frozen
**Consumer**: `svc.herd.method-schemas`
**Contract hash**: `7d7f688d8d6df7ac`
**Verification**: schema_validation

**Signature**:
```
output: FleetManager.shutdown(timeout=15.0) and health_all() with introspectable signatures
input: generate_tools emits tools with correct parameter schemas (timeout:number default 15.0)
```

**Invariants**:
- default values reflected in tool schema
- float-seconds params typed as number

**Side Effects**:
- none

**Fixtures**:
- **shutdown-tool-default**
  - given: `{'method': 'shutdown', 'signature': '(timeout: float = 15.0) -> dict'}`
  - expect: `{'tool': {'name': 'shutdown', 'input_schema': {'type': 'object', 'properties': {'timeout': {'type': 'number', 'default': 15.0}}}}}`
  - note: happy path: typed default surfaced
- **missing-annotation-rejected**
  - given: `{'method': 'shutdown', 'signature': '(timeout=15.0)'}`
  - expect **error**: `{'type': 'schema-gen-error', 'reason': 'un-annotated param cannot be typed; add a float annotation so generate_tools emits a valid schema'}`
  - note: error case: generate_tools needs annotations for correct schemas

**Notes**: Boundary fleet->herd. Frozen (spec 4.4).

### `contract:svc.fleet.shutdown-health-agg->svc.cli.subcommands-fleet`
**Name**: CLI shutdown subcommand delegates to FleetManager.shutdown
**Type**: interface
**Scope**: boundary | **Maturity**: frozen
**Consumer**: `svc.cli.subcommands-fleet`
**Contract hash**: `cbe2bfb52bdf4eb2`
**Verification**: test_assertion

**Signature**:
```
output: FleetManager.shutdown(timeout=15.0) -> ordered ascending priority, then service name
input: hearthphoenix fleet shutdown [--timeout N]
```

**Invariants**:
- ascending priority order (0 first, highest last)
- within a tier, deterministic by service name

**Side Effects**:
- stops services

**Fixtures**:
- **ordered-shutdown**
  - given: `{'services': [{'name': 'db', 'priority': 10}, {'name': 'web', 'priority': 0}]}`
  - expect: `{'stop_order': ['web', 'db']}`
  - note: happy path: priority 0 (web) stops before priority 10 (db)
- **inverted-order-is-violation**
  - given: `{'services': [{'name': 'db', 'priority': 10}, {'name': 'web', 'priority': 0}]}`
  - expect **error**: `{'type': 'order-violation', 'wrong_order': ['db', 'web'], 'reason': 'descending order violates ascending-priority shutdown (polarity check)'}`
  - note: error case: guards the priority polarity convention

**Notes**: Boundary fleet->cli. Frozen. Priority polarity (spec 6).

## Requires Contracts
Interfaces you consume. Do not redesign them; do not implement them.

### `contract:svc.fleet.launch-meta-mutex->svc.fleet.shutdown-health-agg`
**Name**: Shutdown reads priority from meta.json
**Type**: schema
**Scope**: internal | **Maturity**: provisional
**Provider**: `svc.fleet.launch-meta-mutex`
**Status**: provisional, provider is upstream inside your own chunk -- its real implementation should exist before you start.

**Signature**:
```
output: meta.json.priority:int (default 0)
input: shutdown() orders services by ascending priority, then service name
```

**Invariants**:
- ascending priority: 0 stops first; higher = more foundational = stops last
- within a tier, deterministic by service name

**Notes**: Internal to fleet chunk.

### `contract:svc.health.core->svc.fleet.shutdown-health-agg`
**Name**: health_all aggregates health.json
**Type**: schema
**Scope**: boundary | **Maturity**: frozen
**Provider**: `svc.health.core`
**Status**: interface frozen -- build against the signature below. No executable stub exists (mode is `validated`, not `enforced`); the provider is being built in parallel.

**Signature**:
```
output: per-service health.json (schema as above)
input: health_all() reads each service's health.json and returns the aggregate latest results keyed by service name
```

**Invariants**:
- services without health.json are reported as not-watched (omitted or null), never fabricated healthy

**Notes**: Boundary health->fleet. Frozen.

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
When finished, write your completion report to `.cbtdag/work-orders/svc.fleet.shutdown-health-agg.result.md` containing:

- `STATUS: done` or `STATUS: stuck`
- What you built, file by file
- Test results (the actual pytest summary line)
- Anything in the contract that was ambiguous, contradictory, or unimplementable as written. This is high-value signal -- a contract fault is more likely than a worker fault, and saying so is not a failure report.

If you get stuck, say so early with the specific blocker. Do not invent an API to get unstuck: if a dependency does not expose what you need, report that instead. A reported blocker costs one message; a fabricated API that type-checks and passes its own tests can cost an entire subsystem.
