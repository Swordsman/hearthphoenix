# Work Order: `valid.integration.deathmatrix`

> Generated from `fleet-integration-cycle` dag.json (spec commit `b39a342`). This file is the complete brief. You do not need the DAG, the design spec, or any other task.

## Task
**ID**: `valid.integration.deathmatrix`
**Name**: Death-matrix integration suite
**Wave**: 4 | **on the critical path** | **Size**: L

Implement each row of the death matrix (spec 2) as an integration test against real bootstrap + BootstrapLifecycle + Supervisor: (a) worker dies, Supervisor alive -> held-dead recorded, Supervisor observes via proxy, respawn via FIFO spawn; (b) Supervisor dies, worker alive -> worker pid unchanged across Supervisor restart (zero downtime, attach path); (c) both die -> adoption finds held-dead, cold-starts per policy; (d) worker's bootstrap dies -> lifecycle relaunches bootstrap after group-killing the orphaned worker via pgid, treated as a worker crash. Builds the shared bootstrap+Supervisor integration harness reused by the invariants task.

**Scope note**: four rows + harness; process-spawning

## Acceptance Criteria
- all four death-matrix rows pass
- supervisor-death row asserts worker pid unchanged (zero downtime)
- both-die row asserts cold start (generation continues, never resets to 1)
- bootstrap-death row leaves no orphaned worker group
- shared harness finalizer guarantees teardown of every spawned bootstrap/daemon tree even on test failure (stop_all + pgroup kill by recorded pgids); no CI process leaks

## Mode
`validated` -- contracts are statically validated, not stub-enforced. Nobody generates a stub for you: implement against the signatures below, and expect integration verification (not a stub harness) to catch a boundary mismatch. Honor the signatures exactly.

## Inputs
- spec 2 death matrix, 5.2
- BootstrapLifecycle (frozen)
- hold-mode bootstrap (frozen)
- Supervisor

## Expected Outputs
- death-matrix suite + shared harness

**Artifacts you own (write only these)**:
- tests/integration/test_death_matrix.py
- tests/integration/_supervisor_harness.py

## Provides Contracts
These are what your work must satisfy. Downstream tasks are being built in parallel against exactly these signatures.

### `contract:valid.integration.deathmatrix->valid.integration.invariants`
**Name**: Invariants reuse the death-matrix harness
**Type**: interface
**Scope**: internal | **Maturity**: provisional
**Consumer**: `valid.integration.invariants`
**Contract hash**: `f0aed1c71a6646b5`
**Verification**: test_assertion

**Signature**:
```
output: shared bootstrap+Supervisor integration harness (spawn service under BootstrapLifecycle, kill/observe helpers)
input: exactly-one-worker and generation-supersession tests reuse the harness
```

**Invariants**:
- harness observes worker pid/group and generation truthfully across restarts

**Side Effects**:
- spawns processes

**Fixtures**:
_No fixtures on this contract (internal/provisional). Derive your own cases from the invariants above and the acceptance criteria._

**Notes**: Internal to integration chunk.

## Requires Contracts
Interfaces you consume. Do not redesign them; do not implement them.

### `contract:mech.lifecycle.adoption->valid.integration.deathmatrix`
**Name**: Death-matrix tests exercise BootstrapLifecycle
**Type**: behavioral
**Scope**: boundary | **Maturity**: frozen
**Provider**: `mech.lifecycle.adoption`
**Status**: interface frozen -- build against the signature below. No executable stub exists (mode is `validated`, not `enforced`); the provider is being built in parallel.

**Signature**:
```
output: Supervisor(..., lifecycle=BootstrapLifecycle(run_dir)) usable; adoption attach/spawn/relaunch paths observable
input: each death-matrix row asserted as an integration test against real bootstrap+lifecycle+Supervisor
```

**Invariants**:
- worker-dies: bootstrap records held-dead; Supervisor observes via proxy; respawn via FIFO spawn
- supervisor-dies: worker pid unchanged across supervisor restart (zero downtime, attach path)
- both-die: adoption finds held-dead, cold-starts per policy
- bootstrap-dies: lifecycle relaunches bootstrap after group-killing the orphaned worker via pgid; treated as worker crash

**Notes**: Boundary lifecycle->integration. Frozen. Death matrix (spec 2, 5.2).

### `contract:mech.bootstrap.respawn-fifo-env->valid.integration.deathmatrix`
**Name**: Death-matrix relies on hold-mode + group-kill behavior
**Type**: behavioral
**Scope**: boundary | **Maturity**: frozen
**Provider**: `mech.bootstrap.respawn-fifo-env`
**Status**: interface frozen -- build against the signature below. No executable stub exists (mode is `validated`, not `enforced`); the provider is being built in parallel.

**Signature**:
```
output: hold-mode records held-dead on daemon death and waits for FIFO; group-kill before any respawn; pgid recorded
input: death-matrix tests drive daemon death and assert held-dead recording + no orphaned groups
```

**Invariants**:
- hold mode decides nothing (records held-dead, waits)
- at most one daemon process-tree per bootstrap ever

**Notes**: Boundary bootstrap->integration. Frozen. Hold mode + group containment (spec 2, 3.1).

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
When finished, write your completion report to `.cbtdag/work-orders/valid.integration.deathmatrix.result.md` containing:

- `STATUS: done` or `STATUS: stuck`
- What you built, file by file
- Test results (the actual pytest summary line)
- Anything in the contract that was ambiguous, contradictory, or unimplementable as written. This is high-value signal -- a contract fault is more likely than a worker fault, and saying so is not a failure report.

If you get stuck, say so early with the specific blocker. Do not invent an API to get unstuck: if a dependency does not expose what you need, report that instead. A reported blocker costs one message; a fabricated API that type-checks and passes its own tests can cost an entire subsystem.
