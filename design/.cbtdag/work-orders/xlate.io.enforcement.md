# Work Order: `xlate.io.enforcement`

> Generated from `fleet-integration-cycle` dag.json (spec commit `272ff8d`). This file is the complete brief. You do not need the DAG, the design spec, or any other task.

## Task
**ID**: `xlate.io.enforcement`
**Name**: I/O contract enforcement in translate()
**Wave**: 2 | **Size**: M

Enforce registered contracts inside MessageTranslator.translate() at the enumerated hook point (where register_sexpr_transform already integrates): inbound contracts run before transforms, outbound after. A violation raises the existing contract-violation error type carrying adapter name, direction, predicate name, and an offending-message summary. Honor HEARTH_PHOENIX_CONTRACTS=off (global kill switch). Unit tests (spec 5.10): inbound/outbound violation raises with context; off disables; sexpr-transform interplay (contracts gate transform output) when pisces present.

**Scope note**: translate() hook + kill switch + sexpr interplay + tests

## Acceptance Criteria
- inbound runs before transforms, outbound after, inside translate()
- violation raises the existing contract-violation error with adapter/direction/name/message summary
- HEARTH_PHOENIX_CONTRACTS=off disables enforcement
- sexpr-transform interplay: contracts gate transform output (pisces present)

## Mode
`validated` -- contracts are statically validated, not stub-enforced. Nobody generates a stub for you: implement against the signatures below, and expect integration verification (not a stub harness) to catch a boundary mismatch. Honor the signatures exactly.

## Inputs
- spec 4.7 enforcement + kill switch
- MessageTranslator.translate() hook
- registry (internal)

## Expected Outputs
- inbound/outbound enforcement

**Artifacts you own (write only these)**:
- hearthphoenix/wrappers/io_contracts.py (enforcement)
- tests/test_io_contract_enforcement.py

## Provides Contracts
These are what your work must satisfy. Downstream tasks are being built in parallel against exactly these signatures.

### `contract:xlate.io.enforcement->docs.reconcile.all`
**Name**: Docs record the predicate-language decision
**Type**: behavioral
**Scope**: boundary | **Maturity**: frozen
**Consumer**: `docs.reconcile.all`
**Contract hash**: `a3adfbd0e9b07e5c`
**Verification**: human_review

**Signature**:
```
output: I/O contracts use plain Python callables through existing DbC (handoff open question 1 closed); S-expr predicates deferred
input: AGENTS.md / design docs note the decision and HEARTH_PHOENIX_CONTRACTS behavior
```

**Invariants**:
- documented predicate language matches the implementation (plain callables, no new DSL)

**Side Effects**:
- none

**Fixtures**:
- **decision-documented**
  - given: `{'doc_section': 'predicate language'}`
  - expect: `{'decision': 'plain Python callables', 'sexpr_predicates': 'deferred'}`
  - note: happy path
- **wrong-decision-recorded**
  - given: `{'doc_section': 'predicate language', 'claims': 'new predicate DSL shipped'}`
  - expect **error**: `{'type': 'doc-mismatch', 'reason': 'no new predicate DSL this cycle; S-expr predicates remain future pisces-optional work'}`
  - note: error case

**Notes**: Boundary io-contracts->docs. Frozen (spec 4.7).

## Requires Contracts
Interfaces you consume. Do not redesign them; do not implement them.

### `contract:xlate.io.registry->xlate.io.enforcement`
**Name**: Enforcement consumes registered contracts
**Type**: interface
**Scope**: internal | **Maturity**: provisional
**Provider**: `xlate.io.registry`
**Status**: provisional, provider is upstream inside your own chunk -- its real implementation should exist before you start.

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

**Notes**: Internal to io-contracts chunk.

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
When finished, write your completion report to `.cbtdag/work-orders/xlate.io.enforcement.result.md` containing:

- `STATUS: done` or `STATUS: stuck`
- What you built, file by file
- Test results (the actual pytest summary line)
- Anything in the contract that was ambiguous, contradictory, or unimplementable as written. This is high-value signal -- a contract fault is more likely than a worker fault, and saying so is not a failure report.

If you get stuck, say so early with the specific blocker. Do not invent an API to get unstuck: if a dependency does not expose what you need, report that instead. A reported blocker costs one message; a fabricated API that type-checks and passes its own tests can cost an entire subsystem.
