# Work Order: `mech.lifecycle.adoption`

> Generated from `fleet-integration-cycle` dag.json (spec commit `b39a342`). This file is the complete brief. You do not need the DAG, the design spec, or any other task.

## Task
**ID**: `mech.lifecycle.adoption`
**Name**: BootstrapLifecycle adoption protocol
**Wave**: 3 | **Size**: L

Implement BootstrapLifecycle(WorkerLifecycle) in bootstrap_lifecycle.py: constructor takes run_dir, graceful_timeout. spawn(cmd, config) runs the adoption protocol: attach when state shows a live matching daemon; FIFO spawn when held-dead OR stopped; relaunch (launch a fresh bootstrap) after group-killing the orphaned daemon via recorded pgid when the bootstrap is dead. Claims owner.lock (via lockfile.py). Uses BootstrapHandle.wait_for_generation to block for the successor (default 10.0s) or raises BootstrapError -- never returns a proxy for a daemon that never came up. Returns a proxy pinned at the current generation; logs transitions at INFO. ENV-CHANGE PATH: if the desired config env (config sets worker env, e.g. transport vars) differs from the bootstrap's recorded launch env (launch_env_hash), do stop + relaunch the bootstrap instead of a FIFO spawn (worker env is fixed at bootstrap launch; a rare path). Implement rollback_and_restart by delegating file ops to existing lifecycle logic and cycling via FIFO. Usable via Supervisor(..., lifecycle=BootstrapLifecycle(run_dir)) and reconfigure() (takes effect at next spawn). Unit tests: each adoption path (incl. stopped-state) chosen correctly from a synthetic state; env-change triggers stop+relaunch not FIFO spawn; wait_for_generation timeout raises BootstrapError; owner-lock claimed before returning a proxy.

**Scope note**: adoption protocol (incl. stopped + env-change) + owner-lock + wait_for_generation + rollback + tests

## Acceptance Criteria
- attach path spawns no process when a live matching daemon exists
- held-dead OR stopped -> FIFO spawn -> new generation -> proxy (direct test for the stopped path)
- dead bootstrap -> group-kill orphan via pgid -> relaunch -> proxy
- env-change (config env != recorded launch env) -> stop + relaunch bootstrap, not FIFO spawn (direct test)
- spawn blocks on wait_for_generation; timeout raises BootstrapError
- owner.lock claimed before returning; transitions logged INFO; reconfigure() effective at next spawn

## Mode
`validated` -- contracts are statically validated, not stub-enforced. Nobody generates a stub for you: implement against the signatures below, and expect integration verification (not a stub harness) to catch a boundary mismatch. Honor the signatures exactly.

## Inputs
- spec 2.3, 4.3 (stopped-state adoption, env-change stop+relaunch)
- proxy
- owner-lock (lockfile)
- BootstrapHandle API incl. wait_for_generation + launch-env (frozen)

## Expected Outputs
- BootstrapLifecycle

**Artifacts you own (write only these)**:
- hearthphoenix/bootstrap_lifecycle.py (adoption)
- tests/test_bootstrap_lifecycle.py

## Provides Contracts
These are what your work must satisfy. Downstream tasks are being built in parallel against exactly these signatures.

### `contract:mech.lifecycle.adoption->valid.integration.deathmatrix`
**Name**: Death-matrix tests exercise BootstrapLifecycle
**Type**: behavioral
**Scope**: boundary | **Maturity**: frozen
**Consumer**: `valid.integration.deathmatrix`
**Contract hash**: `7e2b708bfa107a72`
**Verification**: test_assertion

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

**Side Effects**:
- spawns/kills real processes

**Fixtures**:
- **supervisor-death-zero-downtime**
  - given: `{'row': 'supervisor-dies-worker-alive', 'kill': 'supervisor'}`
  - expect: `{'worker_pid_before': 'P', 'worker_pid_after': 'P', 'downtime': 0, 'path': 'attach'}`
  - note: happy path: worker pid unchanged (spec 5.2)
- **both-die-must-cold-start**
  - given: `{'row': 'both-die'}`
  - expect **error**: `{'type': 'requires-cold-start', 'reason': 'adoption finds held-dead; must cold-start per Supervisor policy, not silently attach a dead daemon'}`
  - note: error case: both-die must not attach a corpse

**Notes**: Boundary lifecycle->integration. Frozen. Death matrix (spec 2, 5.2).

### `contract:mech.lifecycle.adoption->valid.integration.invariants`
**Name**: Invariants tests exercise adoption + generation pinning
**Type**: behavioral
**Scope**: boundary | **Maturity**: frozen
**Consumer**: `valid.integration.invariants`
**Contract hash**: `2139770ada218f45`
**Verification**: test_assertion

**Signature**:
```
output: owner.lock single-authority; proxy generation pinning; adoption attach path binds running new incarnation
input: exactly-one-worker (kill Supervisor mid-update) and generation-supersession (external restart of hold-mode) asserted
```

**Invariants**:
- exactly one worker process-group exists after recovery
- on generation supersession, proxy reports old incarnation exited; next spawn() attaches the running new incarnation at its generation
- two Supervisors can never adopt the same bootstrap (owner lock)

**Side Effects**:
- spawns/kills real processes

**Fixtures**:
- **exactly-one-after-mid-update-kill**
  - given: `{'scenario': 'kill Supervisor mid-update()'}`
  - expect: `{'worker_process_groups': 1}`
  - note: happy path (spec 5.3)
- **second-supervisor-blocked**
  - given: `{'scenario': 'second Supervisor attaches owned run_dir', 'owner_alive': True}`
  - expect **error**: `{'type': 'BootstrapError', 'reason': 'owner.lock held by live procid; second Supervisor must be refused (spec 5.12)'}`
  - note: error case: owner lock prevents dual authority

**Notes**: Boundary lifecycle->integration. Frozen. Exactly-one + generation supersession + owner lock (spec 5.3, 5.12, 5.14).

### `contract:mech.lifecycle.adoption->docs.reconcile.all`
**Name**: Docs describe authority + reconcile principles + owner lock
**Type**: behavioral
**Scope**: boundary | **Maturity**: frozen
**Consumer**: `docs.reconcile.all`
**Contract hash**: `3f3ee7ff41262621`
**Verification**: human_review

**Signature**:
```
output: implemented single-restart-authority chain, reconcile-on-connect, owner.lock semantics
input: AGENTS.md documents these principles and the new bootstrap_lifecycle.py module
```

**Invariants**:
- documented authority chain matches the implementation (auto: bootstrap owns; hold: attached Supervisor owns; fleet/health issue commands only)
- reconcile-on-connect documented as normative

**Side Effects**:
- none

**Fixtures**:
- **principles-documented**
  - given: `{'doc_section': 'AGENTS.md single-restart-authority'}`
  - expect: `{'present': True, 'matches_implementation': True}`
  - note: happy path
- **stale-authority-claim**
  - given: `{'doc_section': 'AGENTS.md', 'claims': 'fleet layer respawns workers directly'}`
  - expect **error**: `{'type': 'doc-mismatch', 'reason': 'fleet/health issue commands only, never direct respawn; doc must not claim otherwise'}`
  - note: error case: doc must not contradict the authority invariant

**Notes**: Boundary lifecycle->docs. Frozen. Orders docs after the normative principles land.

## Requires Contracts
Interfaces you consume. Do not redesign them; do not implement them.

### `contract:mech.lifecycle.proxy->mech.lifecycle.adoption`
**Name**: Adoption returns a proxy
**Type**: interface
**Scope**: internal | **Maturity**: provisional
**Provider**: `mech.lifecycle.proxy`
**Status**: provisional, provider is upstream inside your own chunk -- its real implementation should exist before you start.

**Signature**:
```
output: BootstrapProcessProxy(run_dir, pinned_generation) with poll/pid/returncode/terminate/kill/wait
input: spawn() constructs and returns a proxy pinned at the observed generation
```

**Invariants**:
- proxy pins the generation at creation
- poll() reports old incarnation exited if observed generation supersedes pinned

**Notes**: Internal to lifecycle chunk.

### `contract:mech.lifecycle.owner-lock->mech.lifecycle.adoption`
**Name**: Adoption claims the owner lock
**Type**: interface
**Scope**: internal | **Maturity**: provisional
**Provider**: `mech.lifecycle.owner-lock`
**Status**: provisional, provider is upstream inside your own chunk -- its real implementation should exist before you start.

**Signature**:
```
output: claim_owner(run_dir, procid) -> ok | raise BootstrapError(if live foreign owner); release_owner()
input: spawn()/attach claims owner.lock; releases on clean stop
```

**Invariants**:
- owner.lock holds owning procid (pid+start_jiffies) written atomically
- a lock whose procid is dead is stale and claimable (reconcile-on-connect)
- a live foreign owner blocks the claim

**Notes**: Internal to lifecycle chunk; single-policy-authority enforcement.

### `contract:mech.handle.cas-api->mech.lifecycle.adoption`
**Name**: BootstrapHandle API for adoption protocol
**Type**: interface
**Scope**: boundary | **Maturity**: frozen
**Provider**: `mech.handle.cas-api`
**Status**: interface frozen -- build against the signature below. No executable stub exists (mode is `validated`, not `enforced`); the provider is being built in parallel.

**Signature**:
```
output: BootstrapHandle: launch(cmd, respawn='auto', env=...), attach(run_dir), daemon_alive()->bool (procid-checked), wait_for_generation(n, timeout=10.0)->int|raise BootstrapError, wait_for_daemon(timeout=10.0) (back-compat), generation()->int, recorded launch-env/launch_env_hash readable, restart(expect_generation=None), stop(expect_generation=None), spawn(...)
input: BootstrapLifecycle.spawn() drives the adoption protocol: attach live+matching / FIFO-spawn on held-dead OR stopped / relaunch (after pgid group-kill) on dead bootstrap / stop+relaunch when config env != recorded launch env
```

**Invariants**:
- spawn() blocks on wait_for_generation for the successor, else raises BootstrapError (never returns a proxy for a daemon that never came up)
- adoption never spawns when state shows live matching daemon (attach path)
- stopped state is an adoption path (FIFO spawn), same as held-dead
- env change (config env != launch_env_hash) -> stop + relaunch the bootstrap, not FIFO spawn
- relaunch kills orphaned daemon group via recorded pgid (SIGTERM->SIGKILL) before launching fresh

**Notes**: Boundary bootstrap->lifecycle. Frozen. Adoption protocol (incl. stopped-state + env-change relaunch) + wait_for_generation + single-restart-authority (spec 2.3, 4.2, 4.3).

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
When finished, write your completion report to `.cbtdag/work-orders/mech.lifecycle.adoption.result.md` containing:

- `STATUS: done` or `STATUS: stuck`
- What you built, file by file
- Test results (the actual pytest summary line)
- Anything in the contract that was ambiguous, contradictory, or unimplementable as written. This is high-value signal -- a contract fault is more likely than a worker fault, and saying so is not a failure report.

If you get stuck, say so early with the specific blocker. Do not invent an API to get unstuck: if a dependency does not expose what you need, report that instead. A reported blocker costs one message; a fabricated API that type-checks and passes its own tests can cost an entire subsystem.
