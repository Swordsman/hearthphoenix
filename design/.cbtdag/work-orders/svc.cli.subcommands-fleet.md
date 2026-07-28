# Work Order: `svc.cli.subcommands-fleet`

> Generated from `fleet-integration-cycle` dag.json (spec commit `b39a342`). This file is the complete brief. You do not need the DAG, the design spec, or any other task.

## Task
**ID**: `svc.cli.subcommands-fleet`
**Name**: CLI fleet + bootstrap subcommands
**Wave**: 2 | **Size**: M

Wire the fleet subcommand surface (delegating to FleetManager + FleetHealthLoop): fleet launch --group --priority --respawn --health-json (and --env); new subcommands shutdown, status-running|status-stopped|status-error|status-degraded, watch [--interval N] -> FleetHealthLoop foreground. hearthphoenix bootstrap <name> --root DIR [--respawn M] -- CMD as sugar for fleet launch (the design's bootstrap <service> spelling). RAW-VS-SUGAR DISAMBIGUATION: presence of --fifo/--state selects RAW mode (delegates to bootstrap.main); otherwise the fleet sugar applies and <name> + a root (flag or $HEARTH_PHOENIX_FLEET_ROOT) are required. Integration smoke tests (spec 5.9): fleet launch/status/watch subprocess-driven, AND assert the generated MCP tool schemas for new/changed FleetManager signatures (list/dict params, filter methods).

**Scope note**: argparse wiring + raw/sugar disambiguation + bootstrap sugar + smoke tests + MCP schema assertion

## Acceptance Criteria
- fleet launch flags (incl. --env) flow into FleetManager.launch + meta.json
- shutdown/status-*/watch subcommands work end-to-end
- raw-vs-sugar disambiguation: --fifo/--state -> raw (bootstrap.main); else fleet sugar requiring <name> + root (direct test)
- CLI smoke (launch/status/watch) passes and asserts generated MCP tool schemas for new/changed FleetManager signatures (spec 5.9)

## Mode
`validated` -- contracts are statically validated, not stub-enforced. Nobody generates a stub for you: implement against the signatures below, and expect integration verification (not a stub harness) to catch a boundary mismatch. Honor the signatures exactly.

## Inputs
- spec 4.6 fleet/bootstrap subcommands + raw-vs-sugar disambiguation
- spec 5.9 CLI smoke incl. MCP tool schema assertions
- FleetManager methods (frozen)
- FleetHealthLoop (frozen)
- bootstrap.main

## Expected Outputs
- fleet + bootstrap subcommands

**Artifacts you own (write only these)**:
- hearthphoenix/cli.py (fleet subcommands)
- tests/integration/test_cli_smoke.py

## Provides Contracts
These are what your work must satisfy. Downstream tasks are being built in parallel against exactly these signatures.

### `contract:svc.cli.subcommands-fleet->docs.reconcile.all`
**Name**: Docs describe the unified CLI
**Type**: behavioral
**Scope**: boundary | **Maturity**: frozen
**Consumer**: `docs.reconcile.all`
**Contract hash**: `8143c0afeae57847`
**Verification**: human_review

**Signature**:
```
output: hearthphoenix CLI surface (fleet/bootstrap/mcp/herd subcommands, entry point, env-var default root)
input: AGENTS.md documents the unified CLI and new env vars
```

**Invariants**:
- documented subcommands/flags match the shipped argparse
- HEARTH_PHOENIX_FLEET_ROOT documented

**Side Effects**:
- none

**Fixtures**:
- **cli-documented**
  - given: `{'doc_section': 'AGENTS.md CLI'}`
  - expect: `{'subcommands_listed': ['fleet', 'bootstrap', 'mcp', 'herd'], 'matches_shipped': True}`
  - note: happy path
- **missing-envvar-doc**
  - given: `{'doc_section': 'AGENTS.md env vars', 'omits': 'HEARTH_PHOENIX_FLEET_ROOT'}`
  - expect **error**: `{'type': 'doc-incomplete', 'reason': 'new env vars must be documented (spec 4.9, 6)'}`
  - note: error case

**Notes**: Boundary cli->docs. Frozen. Transitively orders docs after fleet+health via the CLI surface.

## Requires Contracts
Interfaces you consume. Do not redesign them; do not implement them.

### `contract:svc.cli.entry-dispatcher->svc.cli.subcommands-fleet`
**Name**: Dispatcher routes fleet subcommands
**Type**: interface
**Scope**: internal | **Maturity**: provisional
**Provider**: `svc.cli.entry-dispatcher`
**Status**: provisional, provider is upstream inside your own chunk -- its real implementation should exist before you start.

**Signature**:
```
output: main(argv) argparse root with --root default from HEARTH_PHOENIX_FLEET_ROOT; exit codes 0/1/2
input: fleet/bootstrap subcommand group registered under the root parser
```

**Invariants**:
- explicit --root wins over env; neither present -> usage error (exit 2) for fleet/herd

**Notes**: Internal to cli chunk.

### `contract:svc.fleet.launch-meta-mutex->svc.cli.subcommands-fleet`
**Name**: CLI fleet launch delegates to FleetManager.launch
**Type**: interface
**Scope**: boundary | **Maturity**: frozen
**Provider**: `svc.fleet.launch-meta-mutex`
**Status**: interface frozen -- build against the signature below. No executable stub exists (mode is `validated`, not `enforced`); the provider is being built in parallel.

**Signature**:
```
output: FleetManager.launch(name, daemon_cmd, group=None, priority=0, respawn='auto', health=None) -> service; atomic-mkdir mutex
input: hearthphoenix fleet launch --group --priority --respawn --health-json ...; and bootstrap sugar (hearthphoenix bootstrap NAME --root DIR --respawn M -- CMD) mapping to launch
```

**Invariants**:
- launch mutex: EEXIST with live bootstrap -> error; EEXIST with dead bootstrap -> reconcile/cleanup
- service/run dirs created 0700
- explicit --root wins over HEARTH_PHOENIX_FLEET_ROOT

**Notes**: Boundary fleet->cli. Frozen. CLI surface owns argparse; delegates to FleetManager (spec 4.6, 3.3).

### `contract:svc.fleet.status-views->svc.cli.subcommands-fleet`
**Name**: CLI status-* subcommands delegate to status_* views
**Type**: interface
**Scope**: boundary | **Maturity**: frozen
**Provider**: `svc.fleet.status-views`
**Status**: interface frozen -- build against the signature below. No executable stub exists (mode is `validated`, not `enforced`); the provider is being built in parallel.

**Signature**:
```
output: FleetManager.status_running()/status_stopped()/status_error()/status_degraded() -> dict of the unified status payload (generation, respawn, group, priority, health, computed status); filters filter, never reshape
input: hearthphoenix fleet status-running|status-stopped|status-error|status-degraded render the corresponding view
```

**Invariants**:
- exit 0 on success; each subcommand maps 1:1 to a status_* method
- every view returns the same unified payload shape

**Notes**: Boundary fleet->cli. Frozen (spec 4.6, 6 status model).

### `contract:svc.fleet.shutdown-health-agg->svc.cli.subcommands-fleet`
**Name**: CLI shutdown subcommand delegates to FleetManager.shutdown
**Type**: interface
**Scope**: boundary | **Maturity**: frozen
**Provider**: `svc.fleet.shutdown-health-agg`
**Status**: interface frozen -- build against the signature below. No executable stub exists (mode is `validated`, not `enforced`); the provider is being built in parallel.

**Signature**:
```
output: FleetManager.shutdown(timeout=15.0) -> ordered ascending priority, then service name
input: hearthphoenix fleet shutdown [--timeout N]
```

**Invariants**:
- ascending priority order (0 first, highest last)
- within a tier, deterministic by service name

**Notes**: Boundary fleet->cli. Frozen. Priority polarity (spec 6).

### `contract:svc.health.core->svc.cli.subcommands-fleet`
**Name**: CLI watch runs FleetHealthLoop in foreground
**Type**: interface
**Scope**: boundary | **Maturity**: frozen
**Provider**: `svc.health.core`
**Status**: interface frozen -- build against the signature below. No executable stub exists (mode is `validated`, not `enforced`); the provider is being built in parallel.

**Signature**:
```
output: FleetHealthLoop(fleet, interval=10.0, unhealthy_threshold=3, grace=30.0, crash_threshold=3, crash_window=600.0) with run()/stop()
input: hearthphoenix fleet watch [--interval N] constructs and run()s the loop in the foreground
```

**Invariants**:
- intervals are float seconds
- stop() cleanly ends run() (test seam)

**Notes**: Boundary health->cli. Frozen (spec 4.5, 4.6).

## Semantic Conventions
Authoritative interpretations for this project. Do not guess or substitute your own -- a component can be individually correct and still be mutually anti-symmetric with its neighbours if it invents a convention.

- **env-prefix**: All environment variables use the HEARTH_PHOENIX_ prefix (no TH), matching the existing quirk. New vars this cycle: HEARTH_PHOENIX_BOOTSTRAP_FIFO, HEARTH_PHOENIX_BOOTSTRAP_STATE, HEARTH_PHOENIX_FLEET_ROOT (CLI default root).
- **timeouts**: All timeouts/intervals are float seconds. Intervals/deadlines are measured with time.monotonic(); on-disk timestamps are wall-clock epoch floats (time.time()).
- **priority**: priority is int, default 0. Shutdown order is ascending (0 stops first); higher priority = more foundational = stops last. Start order (future) would be the reverse. Group is a label only -- it filters and reports; it never affects ordering this cycle (priority does).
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
**Chunk**: `cli` -- Unified CLI (cli.py + __main__.py)
**Readiness gate**: boundary contracts frozen; entry-dispatcher precedes subcommands internally

**Boundary contracts this chunk exposes to the rest of the build**:
- contract:svc.herd.server->svc.cli.subcommands-mcp-herd
- contract:svc.fleet.launch-meta-mutex->svc.cli.subcommands-fleet
- contract:svc.fleet.status-views->svc.cli.subcommands-fleet
- contract:svc.fleet.shutdown-health-agg->svc.cli.subcommands-fleet
- contract:svc.health.core->svc.cli.subcommands-fleet
- contract:svc.cli.subcommands-fleet->docs.reconcile.all

A chunk-internal failure stays inside the chunk. A boundary-contract failure propagates to every consumer, so boundary signatures are the part to be most literal about.

## Reporting
When finished, write your completion report to `.cbtdag/work-orders/svc.cli.subcommands-fleet.result.md` containing:

- `STATUS: done` or `STATUS: stuck`
- What you built, file by file
- Test results (the actual pytest summary line)
- Anything in the contract that was ambiguous, contradictory, or unimplementable as written. This is high-value signal -- a contract fault is more likely than a worker fault, and saying so is not a failure report.

If you get stuck, say so early with the specific blocker. Do not invent an API to get unstuck: if a dependency does not expose what you need, report that instead. A reported blocker costs one message; a fabricated API that type-checks and passes its own tests can cost an entire subsystem.
