# Work Order: `valid.selfrestart.example`

> Generated from `fleet-integration-cycle` dag.json (spec commit `b39a342`). This file is the complete brief. You do not need the DAG, the design spec, or any other task.

## Task
**ID**: `valid.selfrestart.example`
**Name**: Self-restart example daemon
**Wave**: 1 | **Size**: S

Add an examples/ daemon that, on a trigger, reads HEARTH_PHOENIX_BOOTSTRAP_FIFO and its own generation (from HEARTH_PHOENIX_BOOTSTRAP_STATE) and requests its own restart with the CAS guard {cmd:'restart', expect_generation:<own generation>}. The trigger is a MARKER FILE APPEARING ONLY -- it cannot be stdin, because the bootstrap spawns daemons with stdin=DEVNULL. STARTUP RACE GUARD: before trusting generation, the daemon verifies state.daemon.pid == os.getpid() in a brief retry loop -- the bootstrap writes the new state after fork with no ordering guarantee relative to the daemon's first read, and a stale generation would make the CAS self-restart silently no-op. The piscesdb-shaped canonical use case. Unit test: the daemon composes the correct CAS command from env + state; the startup guard rejects a stale (pid-mismatch) state and retries.

**Scope note**: example daemon + marker trigger + startup guard + unit test

## Acceptance Criteria
- trigger is a marker file appearing (NOT stdin; daemons run stdin=DEVNULL)
- startup race guard: daemon verifies state.daemon.pid == os.getpid() (brief retry) before trusting generation (direct test)
- on trigger writes CAS-guarded restart with its current generation (reconcile-on-connect before requesting)

## Mode
`validated` -- contracts are statically validated, not stub-enforced. Nobody generates a stub for you: implement against the signatures below, and expect integration verification (not a stub harness) to catch a boundary mismatch. Honor the signatures exactly.

## Inputs
- spec 4.8 example (marker-file trigger, startup race guard)
- bootstrap env injection + FIFO CAS (frozen)

## Expected Outputs
- self-restart example daemon

**Artifacts you own (write only these)**:
- examples/self_restart_daemon.py
- tests/test_self_restart_example.py

## Provides Contracts
These are what your work must satisfy. Downstream tasks are being built in parallel against exactly these signatures.

### `contract:valid.selfrestart.example->valid.selfrestart.e2e`
**Name**: E2e drives the example daemon
**Type**: behavioral
**Scope**: internal | **Maturity**: provisional
**Consumer**: `valid.selfrestart.e2e`
**Contract hash**: `7771670c5041e8b8`
**Verification**: test_assertion

**Signature**:
```
output: example daemon that on trigger reads FIFO/generation and requests CAS-guarded self-restart
input: e2e runs it under an auto-mode bootstrap and asserts the restart cycle
```

**Invariants**:
- new generation observed
- old process group fully gone
- restarts incremented; reaped recorded

**Side Effects**:
- spawns processes

**Fixtures**:
_No fixtures on this contract (internal/provisional). Derive your own cases from the invariants above and the acceptance criteria._

**Notes**: Internal to self-restart chunk.

## Requires Contracts
Interfaces you consume. Do not redesign them; do not implement them.

### `contract:mech.bootstrap.respawn-fifo-env->valid.selfrestart.example`
**Name**: Self-restart via injected FIFO + generation
**Type**: behavioral
**Scope**: boundary | **Maturity**: frozen
**Provider**: `mech.bootstrap.respawn-fifo-env`
**Status**: interface frozen -- build against the signature below. No executable stub exists (mode is `validated`, not `enforced`); the provider is being built in parallel.

**Signature**:
```
output: daemon spawned with HEARTH_PHOENIX_BOOTSTRAP_FIFO + HEARTH_PHOENIX_BOOTSTRAP_STATE and stdin=DEVNULL; generation + daemon.pid readable from state; FIFO accepts {cmd:'restart', expect_generation:N}
input: example daemon, on a MARKER-FILE trigger, verifies state.daemon.pid == os.getpid() (brief retry) then reads its generation and writes a CAS-guarded restart to the FIFO
```

**Invariants**:
- trigger is a marker file appearing, NOT stdin (daemons run stdin=DEVNULL)
- startup race guard: daemon confirms state.daemon.pid == os.getpid() before trusting generation (bootstrap writes state after fork with no ordering guarantee)
- daemon requests restart with its own current generation (self-restart never races its successor)
- under auto mode the bootstrap cycles the daemon: group-kill old, spawn new, generation+1, restarts++

**Notes**: Boundary bootstrap->self-restart. Frozen. Marker-file trigger + startup race guard + env injection (spec 4.1, 4.8).

## Semantic Conventions
Authoritative interpretations for this project. Do not guess or substitute your own -- a component can be individually correct and still be mutually anti-symmetric with its neighbours if it invents a convention.

- **env-prefix**: All environment variables use the HEARTH_PHOENIX_ prefix (no TH), matching the existing quirk. New vars this cycle: HEARTH_PHOENIX_BOOTSTRAP_FIFO, HEARTH_PHOENIX_BOOTSTRAP_STATE, HEARTH_PHOENIX_FLEET_ROOT (CLI default root).
- **timeouts**: All timeouts/intervals are float seconds. Intervals/deadlines are measured with time.monotonic(); on-disk timestamps are wall-clock epoch floats (time.time()).
- **fifo-protocol**: FIFO commands are newline-delimited UTF-8 JSON, each line < 4096 bytes (POSIX PIPE_BUF); writers open write-only non-transactionally; unknown fields ignored; malformed/oversized lines discarded with a log.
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
**Chunk**: `self-restart` -- Self-restart example + e2e (examples/ + tests/integration)
**Readiness gate**: boundary contract frozen; example precedes e2e internally

**Boundary contracts this chunk exposes to the rest of the build**:
- contract:mech.bootstrap.respawn-fifo-env->valid.selfrestart.example

A chunk-internal failure stays inside the chunk. A boundary-contract failure propagates to every consumer, so boundary signatures are the part to be most literal about.

## Reporting
When finished, write your completion report to `.cbtdag/work-orders/valid.selfrestart.example.result.md` containing:

- `STATUS: done` or `STATUS: stuck`
- What you built, file by file
- Test results (the actual pytest summary line)
- Anything in the contract that was ambiguous, contradictory, or unimplementable as written. This is high-value signal -- a contract fault is more likely than a worker fault, and saying so is not a failure report.

If you get stuck, say so early with the specific blocker. Do not invent an API to get unstuck: if a dependency does not expose what you need, report that instead. A reported blocker costs one message; a fabricated API that type-checks and passes its own tests can cost an entire subsystem.
