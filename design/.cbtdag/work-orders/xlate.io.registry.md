# Work Order: `xlate.io.registry`

> Generated from `fleet-integration-cycle` dag.json (spec commit `272ff8d`). This file is the complete brief. You do not need the DAG, the design spec, or any other task.

## Task
**ID**: `xlate.io.registry`
**Name**: register_io_contract registry
**Wave**: 1 | **Size**: S

Implement register_io_contract(adapter:str, direction:'inbound'|'outbound', predicate, name=None) in the wrappers/translation layer, storing (adapter, direction) -> ordered predicate list. Predicate is (message:dict) -> bool (False or raise = violation); plain Python callables through existing DbC (no new DSL). MULTIPLE predicates per (adapter, direction) are allowed; ALL must pass; they run in REGISTRATION ORDER. Re-registering an existing (adapter, direction, name) REPLACES that predicate (name-keyed). Registry scoping (global vs per-translator-instance) MIRRORS whatever scoping register_sexpr_transform already uses -- same pattern, confirmed during enumeration of the translate() hook point. Unit tests: registration + registration-order lookup; multiple predicates all-must-pass; name-keyed replacement; name defaulting; scoping matches register_sexpr_transform.

**Scope note**: registry + multi-predicate/name-keyed/scoping + tests

## Acceptance Criteria
- multiple predicates per (adapter, direction), all must pass, run in registration order (direct test)
- re-registering (adapter, direction, name) replaces that predicate (name-keyed, direct test)
- predicate signature (message:dict)->bool; False or raise = violation; name defaults sensibly when None
- registry scoping mirrors register_sexpr_transform (confirmed during hook-point enumeration)

## Mode
`validated` -- contracts are statically validated, not stub-enforced. Nobody generates a stub for you: implement against the signatures below, and expect integration verification (not a stub harness) to catch a boundary mismatch. Honor the signatures exactly.

## Inputs
- spec 4.7 register_io_contract API (multi-predicate, name-keyed replacement, scoping mirrors register_sexpr_transform)
- existing DbC machinery
- register_sexpr_transform scoping

## Expected Outputs
- I/O contract registry

**Artifacts you own (write only these)**:
- hearthphoenix/wrappers/io_contracts.py (registry)
- tests/test_io_contract_registry.py

## Provides Contracts
These are what your work must satisfy. Downstream tasks are being built in parallel against exactly these signatures.

### `contract:xlate.io.registry->xlate.io.enforcement`
**Name**: Enforcement consumes registered contracts
**Type**: interface
**Scope**: internal | **Maturity**: provisional
**Consumer**: `xlate.io.enforcement`
**Contract hash**: `d990ddbd1fa570fa`
**Verification**: test_assertion

**Signature**:
```
output: register_io_contract(adapter, direction, predicate, name=None) stores (adapter,direction) -> ordered [predicates]; name-keyed replacement; scoping mirrors register_sexpr_transform
input: translate() looks up and runs ALL inbound predicates (in registration order) before transforms, ALL outbound after; all must pass
```

**Invariants**:
- predicate is (message:dict)->bool; False or raise = violation
- multiple predicates per (adapter,direction) all must pass, in registration order
- re-registering (adapter,direction,name) replaces that predicate
- HEARTH_PHOENIX_CONTRACTS=off skips all enforcement

**Side Effects**:
- none (registration is process-local state)

**Fixtures**:
_No fixtures on this contract (internal/provisional). Derive your own cases from the invariants above and the acceptance criteria._

**Notes**: Internal to io-contracts chunk.

## Requires Contracts
Interfaces you consume. Do not redesign them; do not implement them.

_This task has no upstream dependencies._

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
**Chunk**: `io-contracts` -- Adaptive-translation I/O contracts (wrappers/translation layer)
**Readiness gate**: no upstream boundaries; registry precedes enforcement internally

**Boundary contracts this chunk exposes to the rest of the build**:
- contract:xlate.io.enforcement->docs.reconcile.all

A chunk-internal failure stays inside the chunk. A boundary-contract failure propagates to every consumer, so boundary signatures are the part to be most literal about.

## Reporting
When finished, write your completion report to `.cbtdag/work-orders/xlate.io.registry.result.md` containing:

- `STATUS: done` or `STATUS: stuck`
- What you built, file by file
- Test results (the actual pytest summary line)
- Anything in the contract that was ambiguous, contradictory, or unimplementable as written. This is high-value signal -- a contract fault is more likely than a worker fault, and saying so is not a failure report.

If you get stuck, say so early with the specific blocker. Do not invent an API to get unstuck: if a dependency does not expose what you need, report that instead. A reported blocker costs one message; a fabricated API that type-checks and passes its own tests can cost an entire subsystem.
