# Work Order: `valid.integration.invariants`

> Generated from `fleet-integration-cycle` dag.json (spec commit `b39a342`). This file is the complete brief. You do not need the DAG, the design spec, or any other task.

## Task
**ID**: `valid.integration.invariants`
**Name**: Exactly-one-worker + generation-supersession suite
**Wave**: 5 | **on the critical path** | **Size**: M

Implement the invariant scenarios (spec 5.3, 5.14) using the shared harness: (a) kill the Supervisor process mid-update() under a bootstrap and assert exactly one worker process-group exists after recovery; (b) generation supersession: an external fleet restart of a hold-mode service -> the proxy reports the old incarnation exited, the Supervisor applies crash policy and its next spawn() attaches the running new incarnation at its generation, exactly-one-worker holds and accounting stays truthful. Also asserts the owner-lock refusal of a second Supervisor (spec 5.12).

**Scope note**: exactly-one + supersession + owner-lock; process-spawning

## Acceptance Criteria
- exactly one worker process-group after mid-update kill (spec 5.3)
- generation supersession: proxy reports old exited, Supervisor adopts running new incarnation; generation is service-scoped and never resets (spec 5.14)
- second Supervisor refused by owner lock (spec 5.12)
- accounting stays truthful; exactly-one holds
- harness finalizer guarantees process-tree teardown even on test failure; no CI leaks

## Mode
`validated` -- contracts are statically validated, not stub-enforced. Nobody generates a stub for you: implement against the signatures below, and expect integration verification (not a stub harness) to catch a boundary mismatch. Honor the signatures exactly.

## Inputs
- spec 5.3, 5.12, 5.14
- shared harness
- BootstrapLifecycle (frozen)
- hold-mode bootstrap (frozen)

## Expected Outputs
- invariants suite

**Artifacts you own (write only these)**:
- tests/integration/test_invariants.py

## Provides Contracts
These are what your work must satisfy. Downstream tasks are being built in parallel against exactly these signatures.

_This task provides no outgoing contracts (terminal task)._

## Requires Contracts
Interfaces you consume. Do not redesign them; do not implement them.

### `contract:valid.integration.deathmatrix->valid.integration.invariants`
**Name**: Invariants reuse the death-matrix harness
**Type**: interface
**Scope**: internal | **Maturity**: provisional
**Provider**: `valid.integration.deathmatrix`
**Status**: provisional, provider is upstream inside your own chunk -- its real implementation should exist before you start.

**Signature**:
```
output: shared bootstrap+Supervisor integration harness (spawn service under BootstrapLifecycle, kill/observe helpers)
input: exactly-one-worker and generation-supersession tests reuse the harness
```

**Invariants**:
- harness observes worker pid/group and generation truthfully across restarts

**Notes**: Internal to integration chunk.

### `contract:mech.lifecycle.adoption->valid.integration.invariants`
**Name**: Invariants tests exercise adoption + generation pinning
**Type**: behavioral
**Scope**: boundary | **Maturity**: frozen
**Provider**: `mech.lifecycle.adoption`
**Status**: interface frozen -- build against the signature below. No executable stub exists (mode is `validated`, not `enforced`); the provider is being built in parallel.

**Signature**:
```
output: owner.lock single-authority; proxy generation pinning; adoption attach path binds running new incarnation
input: exactly-one-worker (kill Supervisor mid-update) and generation-supersession (external restart of hold-mode) asserted
```

**Invariants**:
- exactly one worker process-group exists after recovery
- on generation supersession, proxy reports old incarnation exited; next spawn() attaches the running new incarnation at its generation
- two Supervisors can never adopt the same bootstrap (owner lock)

**Notes**: Boundary lifecycle->integration. Frozen. Exactly-one + generation supersession + owner lock (spec 5.3, 5.12, 5.14).

### `contract:mech.bootstrap.respawn-fifo-env->valid.integration.invariants`
**Name**: Invariants rely on generation counter + CAS
**Type**: behavioral
**Scope**: boundary | **Maturity**: frozen
**Provider**: `mech.bootstrap.respawn-fifo-env`
**Status**: interface frozen -- build against the signature below. No executable stub exists (mode is `validated`, not `enforced`); the provider is being built in parallel.

**Signature**:
```
output: generation +1 per spawn; CAS restart/stop; group containment
input: generation-supersession test drives an external fleet restart of a hold-mode service and asserts truthful accounting
```

**Invariants**:
- generation increments per spawn, never resets
- external restart of a hold-mode service logs a warning but is well-defined by the generation-pinning rule
- exactly-one-worker holds throughout

**Notes**: Boundary bootstrap->integration. Frozen. Generation/CAS (spec 3.2, 6).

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
**Chunk**: `integration` -- Cross-cutting integration suite (tests/integration)
**Readiness gate**: sequential_ready: requires real composed bootstrap + lifecycle (not stubs)

**Boundary contracts this chunk exposes to the rest of the build**:
- contract:mech.lifecycle.adoption->valid.integration.deathmatrix
- contract:mech.bootstrap.respawn-fifo-env->valid.integration.deathmatrix
- contract:mech.lifecycle.adoption->valid.integration.invariants
- contract:mech.bootstrap.respawn-fifo-env->valid.integration.invariants

A chunk-internal failure stays inside the chunk. A boundary-contract failure propagates to every consumer, so boundary signatures are the part to be most literal about.

## Reporting
When finished, write your completion report to `.cbtdag/work-orders/valid.integration.invariants.result.md` containing:

- `STATUS: done` or `STATUS: stuck`
- What you built, file by file
- Test results (the actual pytest summary line)
- Anything in the contract that was ambiguous, contradictory, or unimplementable as written. This is high-value signal -- a contract fault is more likely than a worker fault, and saying so is not a failure report.

If you get stuck, say so early with the specific blocker. Do not invent an API to get unstuck: if a dependency does not expose what you need, report that instead. A reported blocker costs one message; a fabricated API that type-checks and passes its own tests can cost an entire subsystem.
