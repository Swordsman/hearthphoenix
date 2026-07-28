# Work Order: `docs.reconcile.all`

> Generated from `fleet-integration-cycle` dag.json (spec commit `b39a342`). This file is the complete brief. You do not need the DAG, the design spec, or any other task.

## Task
**ID**: `docs.reconcile.all`
**Name**: Docs reconciliation + package surface (AGENTS.md, PLAN.md, readme-docs, __init__.py)
**Wave**: 4 | **on the critical path** | **Size**: M

Reconcile docs with this cycle AND export the cycle's public API. AGENTS.md - fix stale phase status (phases 1-3 done + this cycle), regenerate the module inventory (add bootstrap.py, bootstrap_handle.py, fleet.py, procid.py, mcp_schema.py, mcp_server.py, and this cycle's new modules bootstrap_lifecycle.py, lockfile.py, fleet_health.py, cli.py, wrappers/io_contracts.py), regenerate the design/ doc list, document new env vars (HEARTH_PHOENIX_BOOTSTRAP_FIFO/STATE, HEARTH_PHOENIX_FLEET_ROOT), document the unified CLI, document the run-dir layout + single-restart-authority + reconcile-on-connect principles + the bootstrap.log stdio-routing behavior change (spec 4.1). PLAN.md - mark open question 2 closed by hold-mode/adoption. design/bootstrap-subreaper-design.md - short addendum pointing here for hold mode, pgroup containment, generation/CAS, env injection. readme-docs/ - user-facing section for the unified hearthphoenix CLI (fleet, bootstrap, watch, herd) and the supervised-worker-under-bootstrap pattern; a deployment example running herd and watch as fleet services at HIGH priority (foundational -- stop last); bootstrap.log rotation as an operator concern (logrotate with copytruncate). PACKAGE SURFACE (spec 4.9a): export the new public API (BootstrapLifecycle, BootstrapProcessProxy, FleetHealthLoop, register_io_contract, ...) from hearthphoenix/__init__.py per the existing export convention (its transitive dependencies -- adoption, cli-subcommands, io-enforcement -- guarantee every exported class already exists). Verify documented interfaces match the shipped implementation.

**Scope note**: multi-doc reconciliation + readme-docs + __init__.py exports + import test

## Acceptance Criteria
- module inventory current (all new modules incl. lockfile.py listed)
- new env vars, run-dir layout, unified CLI, and stdio-routing change documented
- single-restart-authority + reconcile-on-connect principles documented and match implementation
- readme-docs CLI section + deployment example (herd/watch as high-priority fleet services) + bootstrap.log logrotate note present
- package surface: new public API exported from __init__.py per existing convention (import test asserts the exports)
- PLAN.md open question 2 marked closed; bootstrap-subreaper addendum added

## Mode
`validated` -- contracts are statically validated, not stub-enforced. Nobody generates a stub for you: implement against the signatures below, and expect integration verification (not a stub harness) to catch a boundary mismatch. Honor the signatures exactly.

## Inputs
- spec 4.0 run-dir layout
- spec 4.9 docs + readme-docs + logrotate
- spec 4.9a package surface
- shipped implementations
- authority + reconcile principles (frozen)
- CLI surface (frozen)
- predicate decision (frozen)

## Expected Outputs
- reconciled docs + exported package surface

**Artifacts you own (write only these)**:
- AGENTS.md
- PLAN.md
- design/bootstrap-subreaper-design.md
- readme-docs/
- hearthphoenix/__init__.py
- tests/test_package_surface.py

## Provides Contracts
These are what your work must satisfy. Downstream tasks are being built in parallel against exactly these signatures.

_This task provides no outgoing contracts (terminal task)._

## Requires Contracts
Interfaces you consume. Do not redesign them; do not implement them.

### `contract:mech.lifecycle.adoption->docs.reconcile.all`
**Name**: Docs describe authority + reconcile principles + owner lock
**Type**: behavioral
**Scope**: boundary | **Maturity**: frozen
**Provider**: `mech.lifecycle.adoption`
**Status**: interface frozen -- build against the signature below. No executable stub exists (mode is `validated`, not `enforced`); the provider is being built in parallel.

**Signature**:
```
output: implemented single-restart-authority chain, reconcile-on-connect, owner.lock semantics
input: AGENTS.md documents these principles and the new bootstrap_lifecycle.py module
```

**Invariants**:
- documented authority chain matches the implementation (auto: bootstrap owns; hold: attached Supervisor owns; fleet/health issue commands only)
- reconcile-on-connect documented as normative

**Notes**: Boundary lifecycle->docs. Frozen. Orders docs after the normative principles land.

### `contract:svc.cli.subcommands-fleet->docs.reconcile.all`
**Name**: Docs describe the unified CLI
**Type**: behavioral
**Scope**: boundary | **Maturity**: frozen
**Provider**: `svc.cli.subcommands-fleet`
**Status**: interface frozen -- build against the signature below. No executable stub exists (mode is `validated`, not `enforced`); the provider is being built in parallel.

**Signature**:
```
output: hearthphoenix CLI surface (fleet/bootstrap/mcp/herd subcommands, entry point, env-var default root)
input: AGENTS.md documents the unified CLI and new env vars
```

**Invariants**:
- documented subcommands/flags match the shipped argparse
- HEARTH_PHOENIX_FLEET_ROOT documented

**Notes**: Boundary cli->docs. Frozen. Transitively orders docs after fleet+health via the CLI surface.

### `contract:xlate.io.enforcement->docs.reconcile.all`
**Name**: Docs record the predicate-language decision
**Type**: behavioral
**Scope**: boundary | **Maturity**: frozen
**Provider**: `xlate.io.enforcement`
**Status**: interface frozen -- build against the signature below. No executable stub exists (mode is `validated`, not `enforced`); the provider is being built in parallel.

**Signature**:
```
output: I/O contracts use plain Python callables through existing DbC (handoff open question 1 closed); S-expr predicates deferred
input: AGENTS.md / design docs note the decision and HEARTH_PHOENIX_CONTRACTS behavior
```

**Invariants**:
- documented predicate language matches the implementation (plain callables, no new DSL)

**Notes**: Boundary io-contracts->docs. Frozen (spec 4.7).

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

## Write Safety
You are modifying files that already exist and have working tests against them:
- AGENTS.md
- PLAN.md
- design/bootstrap-subreaper-design.md
- readme-docs/
- hearthphoenix/__init__.py

- Write to a temp path, then rename over the original, then clean up. An interrupted write must never leave the original truncated.
- If write+swap fits in one tool call in your environment, always do it that way. If it needs separate calls, weigh the doubled token cost against your remaining budget.
- Do not reformat, reorder, or 'tidy' code you were not asked to change: another worker may be editing an adjacent region this wave.
- **Touch only the artifacts listed above.** Other tasks in this wave own other files in this repo.

## Chunk Context
**Chunk**: `docs` -- Docs reconciliation (AGENTS.md, PLAN.md, design addendum)
**Readiness gate**: sequential_ready: terminal; ordered after the normative-content providers

**Boundary contracts this chunk exposes to the rest of the build**:
- contract:mech.lifecycle.adoption->docs.reconcile.all
- contract:svc.cli.subcommands-fleet->docs.reconcile.all
- contract:xlate.io.enforcement->docs.reconcile.all

A chunk-internal failure stays inside the chunk. A boundary-contract failure propagates to every consumer, so boundary signatures are the part to be most literal about.

## Reporting
When finished, write your completion report to `.cbtdag/work-orders/docs.reconcile.all.result.md` containing:

- `STATUS: done` or `STATUS: stuck`
- What you built, file by file
- Test results (the actual pytest summary line)
- Anything in the contract that was ambiguous, contradictory, or unimplementable as written. This is high-value signal -- a contract fault is more likely than a worker fault, and saying so is not a failure report.

If you get stuck, say so early with the specific blocker. Do not invent an API to get unstuck: if a dependency does not expose what you need, report that instead. A reported blocker costs one message; a fabricated API that type-checks and passes its own tests can cost an entire subsystem.
