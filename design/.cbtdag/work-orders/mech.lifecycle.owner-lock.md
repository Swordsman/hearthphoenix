# Work Order: `mech.lifecycle.owner-lock`

> Generated from `fleet-integration-cycle` dag.json (spec commit `272ff8d`). This file is the complete brief. You do not need the DAG, the design spec, or any other task.

## Task
**ID**: `mech.lifecycle.owner-lock`
**Name**: Owner lock (single-policy-authority) via lockfile.py
**Wave**: 2 | **Size**: S

Claim owner.lock in the run_dir using lockfile.py: claim reconciles on connect (stale dead-procid lock claimable; live foreign owner -> BootstrapError). Staleness is the release mechanism -- the lock must PERSIST across update() (which terminates workers) and is not deleted on a WorkerLifecycle stop; explicit deletion is best-effort atexit only. Two Supervisors therefore can never adopt the same bootstrap. Unit tests: claim on empty; claim over stale (dead procid) succeeds; claim over live foreign owner fails; lock survives an update()-style worker termination (not released).

**Scope note**: thin usage of lockfile.py for owner.lock

## Acceptance Criteria
- owner.lock claimed via lockfile.py
- stale lock (dead procid) is claimable; live foreign owner blocks the claim (BootstrapError)
- lock persists across update() worker termination; not released on WorkerLifecycle stop (staleness is the release mechanism); crash leaves it stale for reclaim (spec 5.12)

## Mode
`validated` -- contracts are statically validated, not stub-enforced. Nobody generates a stub for you: implement against the signatures below, and expect integration verification (not a stub harness) to catch a boundary mismatch. Honor the signatures exactly.

## Inputs
- spec 2.3 owner lock (staleness is release)
- spec 6 ownership convention
- lockfile.py

## Expected Outputs
- owner.lock claim/reclaim

**Artifacts you own (write only these)**:
- hearthphoenix/bootstrap_lifecycle.py (owner lock)
- tests/test_owner_lock.py

## Provides Contracts
These are what your work must satisfy. Downstream tasks are being built in parallel against exactly these signatures.

### `contract:mech.lifecycle.owner-lock->mech.lifecycle.adoption`
**Name**: Adoption claims the owner lock
**Type**: interface
**Scope**: internal | **Maturity**: provisional
**Consumer**: `mech.lifecycle.adoption`
**Contract hash**: `2f0e086e119a8b0a`
**Verification**: test_assertion

**Signature**:
```
output: claim_owner(run_dir, procid) -> ok | raise BootstrapError(if live foreign owner); release_owner()
input: spawn()/attach claims owner.lock; releases on clean stop
```

**Invariants**:
- owner.lock holds owning procid (pid+start_jiffies) written atomically
- a lock whose procid is dead is stale and claimable (reconcile-on-connect)
- a live foreign owner blocks the claim

**Side Effects**:
- writes/deletes owner.lock

**Fixtures**:
_No fixtures on this contract (internal/provisional). Derive your own cases from the invariants above and the acceptance criteria._

**Notes**: Internal to lifecycle chunk; single-policy-authority enforcement.

## Requires Contracts
Interfaces you consume. Do not redesign them; do not implement them.

### `contract:mech.lifecycle.lockfile->mech.lifecycle.owner-lock`
**Name**: owner.lock uses the shared lock helper
**Type**: interface
**Scope**: internal | **Maturity**: provisional
**Provider**: `mech.lifecycle.lockfile`
**Status**: provisional, provider is upstream inside your own chunk -- its real implementation should exist before you start.

**Signature**:
```
output: lockfile.claim(path, procid) -> ok|refuse; stale (dead procid) claimable; best-effort atexit release
input: owner.lock is claimed via lockfile.claim on the run_dir; staleness is the release mechanism
```

**Invariants**:
- staleness (owner procid dead) is the release mechanism; explicit delete is best-effort atexit only
- same helper backs owner.lock and watch.lock

**Notes**: Internal to lifecycle chunk; shared lock helper.

## Semantic Conventions
Authoritative interpretations for this project. Do not guess or substitute your own -- a component can be individually correct and still be mutually anti-symmetric with its neighbours if it invents a convention.

- **env-prefix**: All environment variables use the HEARTH_PHOENIX_ prefix (no TH), matching the existing quirk. New vars this cycle: HEARTH_PHOENIX_BOOTSTRAP_FIFO, HEARTH_PHOENIX_BOOTSTRAP_STATE, HEARTH_PHOENIX_FLEET_ROOT (CLI default root).
- **ownership**: owner.lock in a run_dir names the sole policy authority by procid (pid+start_jiffies), written atomically; staleness is 'procid no longer alive', checked at claim time (reconcile-on-connect). Released on clean stop; a crash leaves it stale for reclaim.
- **timeouts**: All timeouts/intervals are float seconds. Intervals/deadlines are measured with time.monotonic(); on-disk timestamps are wall-clock epoch floats (time.time()).
- **generation**: generation is int, +1 per daemon spawn, and a property of the SERVICE, not the bootstrap process: a (re)starting bootstrap reads any prior state.json and continues monotonically (first-ever spawn = 1); it never resets or goes backward for a service (a reset-to-1 after bootstrap resurrection would break every CAS guard and the proxy supersession rule). CAS guards compare equality. Invariant: restarts == generation - 1.
- **fifo-protocol**: FIFO commands are newline-delimited UTF-8 JSON, each line < 4096 bytes (POSIX PIPE_BUF); writers open write-only non-transactionally; unknown fields ignored; malformed/oversized lines discarded with a log.
- **proxy-exit-codes**: BootstrapProcessProxy.poll() uses the Popen convention: nonnegative = exit code, negative = -signal.
- **atomic-files**: state/meta/health JSON files are always written atomically (temp file + os.rename in the same directory). Reader robustness: every reader treats a missing or unparseable file -- or a missing directory, including the fleet root itself -- as 'absent' plus a logged warning, never an exception that propagates. A corrupt hand-edited meta.json must not crash the watch loop or a status call.
- **run-dir-layout**: Per-service run dir (0700) holds: fifo (command channel), state.json (bootstrap-owned), meta.json (operator/launch-owned: group, priority, health spec, resurrection record), health.json (watch-loop-owned), owner.lock (policy-authority claim), bootstrap.log (bootstrap+daemon stdio). The fleet root additionally holds watch.lock (single-watcher claim). Every JSON file has exactly one writing component; the log is the deliberate exception, shared by bootstrap and daemon via an inherited append-mode fd.
- **code-style**: AGENTS.md (Code style) is authoritative and rides into every work order: from __future__ import annotations, PEP 604 unions, docstrings on public APIs, stdlib-only, module-level logger = logging.getLogger(__name__), relative intra-package imports.
- **platform**: Linux is the supported target (subreaper, /proc jiffies); non-Linux behavior is best-effort, unchanged from existing code.
- **single-restart-authority**: Every process has exactly one restart-authority, and authorities form a chain, never siblings over the same process: bootstrap owns its daemon only in auto mode; in hold mode the attached Supervisor owns the daemon's restart decisions; a Supervisor running as a fleet service is owned by its own auto-mode bootstrap; the fleet/health layer owns command issuance only, never direct respawn.
- **reconcile-on-connect**: Every layer, on start, on reconnect, and on every poll tick, derives decisions from observed current state (state file + procid + generation), never from cached assumptions. Every mutating FIFO command that could act on the wrong incarnation carries a CAS guard (expect_generation).

## Testing Requirements
Tests are part of this task, not a follow-up. The task is not done until its tests pass.

- Include every fixture above in the test suite -- they are the floor, not the ceiling.
- Beyond fixtures, write unit tests for internal correctness: state transitions, side effects, and semantic alignment with the conventions.
- Prefer tests that set up a realistic condition with exactly one provably correct outcome, so any deviation registers as a failure. Avoid tests that check only whether one specific thing went wrong one specific way.
- Run the suite with `python3 -m pytest` (the checked-in `.venv` has no pytest installed).
- `pisces` is an OPTIONAL dependency, installed editable from a sibling checkout at `../pisces`. Its git checkout state is therefore runtime state: a stale sibling produces ImportErrors that read like code bugs. If an optional-dependency import fails, verify the dependency's checkout is current (`git fetch && git status`) before concluding the calling code is wrong.

## Chunk Context
**Chunk**: `lifecycle` -- BootstrapLifecycle + proxy + lockfile (bootstrap_lifecycle.py, lockfile.py)
**Readiness gate**: boundary contracts frozen; lockfile -> owner-lock, proxy + owner-lock -> adoption internally

**Boundary contracts this chunk exposes to the rest of the build**:
- contract:mech.bootstrap.state-generation->mech.lifecycle.proxy
- contract:mech.bootstrap.respawn-fifo-env->mech.lifecycle.proxy
- contract:mech.handle.cas-api->mech.lifecycle.adoption
- contract:mech.lifecycle.lockfile->svc.health.core
- contract:mech.lifecycle.adoption->valid.integration.deathmatrix
- contract:mech.lifecycle.adoption->valid.integration.invariants
- contract:mech.lifecycle.adoption->docs.reconcile.all

A chunk-internal failure stays inside the chunk. A boundary-contract failure propagates to every consumer, so boundary signatures are the part to be most literal about.

## Reporting
When finished, write your completion report to `.cbtdag/work-orders/mech.lifecycle.owner-lock.result.md` containing:

- `STATUS: done` or `STATUS: stuck`
- What you built, file by file
- Test results (the actual pytest summary line)
- Anything in the contract that was ambiguous, contradictory, or unimplementable as written. This is high-value signal -- a contract fault is more likely than a worker fault, and saying so is not a failure report.

If you get stuck, say so early with the specific blocker. Do not invent an API to get unstuck: if a dependency does not expose what you need, report that instead. A reported blocker costs one message; a fabricated API that type-checks and passes its own tests can cost an entire subsystem.
