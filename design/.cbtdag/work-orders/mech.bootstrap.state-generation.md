# Work Order: `mech.bootstrap.state-generation`

> Generated from `fleet-integration-cycle` dag.json (spec commit `272ff8d`). This file is the complete brief. You do not need the DAG, the design spec, or any other task.

## Task
**ID**: `mech.bootstrap.state-generation`
**Name**: Bootstrap state-file schema + service-scoped generation
**Wave**: 1 | **on the critical path** | **Size**: M

Rewrite the bootstrap state file to the new schema (status running|held-dead|stopped; daemon{pid,pgid,start_jiffies,generation}; respawn; restarts; reaped; held_exit; launch_env_hash) with the existing atomic temp+rename writer. Generation is SERVICE-SCOPED and monotonic: on start a (re)starting bootstrap reads any prior state.json and continues from it (first-ever spawn = 1, +1 per spawn), never resetting or going backward -- critical for all CAS guards and proxy supersession. Enforce restarts == generation - 1 (restarts kept for back-compat readers). Cap the reaped list at the most recent 100 entries (immortal bootstrap; state file must stay bounded). Record launch_env_hash (hash of the daemon's fixed launch env) for lifecycle env-change detection. Includes unit tests: schema round-trip, atomic-write durability, service-scoped generation continuation across a simulated bootstrap restart, generation-never-resets, restarts==generation-1, reaped-cap-at-100, held_exit set iff held-dead, launch_env_hash present.

**Scope note**: schema + service-scoped generation + reaped cap + env hash + atomic writer + tests

## Acceptance Criteria
- state file matches spec 4.1 schema exactly (incl. launch_env_hash)
- generation is service-scoped: a restarting bootstrap continues from prior state.json, never resets/goes backward (direct test simulating bootstrap restart)
- restarts == generation - 1 (direct test)
- reaped list capped at most-recent 100 entries (direct test)
- all writes atomic (temp+os.rename same dir); a corrupt/absent state file reads as absent + logged warning, never crashes
- held_exit set iff held-dead; launch_env_hash recorded

## Mode
`validated` -- contracts are statically validated, not stub-enforced. Nobody generates a stub for you: implement against the signatures below, and expect integration verification (not a stub harness) to catch a boundary mismatch. Honor the signatures exactly.

## Inputs
- bootstrap.py state writer
- spec 4.1 schema + reaped cap + restarts==generation-1
- spec 6 generation (service-scoped)/atomic-file conventions
- spec 4.3 launch_env_hash

## Expected Outputs
- new state schema + service-scoped generation + reaped cap + launch_env_hash

**Artifacts you own (write only these)**:
- hearthphoenix/bootstrap.py (state layer)
- tests/test_bootstrap_state.py

## Provides Contracts
These are what your work must satisfy. Downstream tasks are being built in parallel against exactly these signatures.

### `contract:mech.bootstrap.state-generation->mech.bootstrap.pgroup-signals`
**Name**: State schema accepts pgid + generation
**Type**: schema
**Scope**: internal | **Maturity**: provisional
**Consumer**: `mech.bootstrap.pgroup-signals`
**Contract hash**: `eb7e1ad43d82db5b`
**Verification**: schema_validation

**Signature**:
```
output: state file with daemon={pid,pgid,start_jiffies,generation}, status, respawn, restarts, reaped, held_exit; atomic temp+rename writer
input: pgroup layer records pgid and current generation into daemon{} via the writer
```

**Invariants**:
- generation is int >=1, +1 per spawn, never resets while bootstrap lives
- all writes atomic (temp+os.rename same dir)

**Side Effects**:
- writes state file

**Fixtures**:
_No fixtures on this contract (internal/provisional). Derive your own cases from the invariants above and the acceptance criteria._

**Notes**: Internal to bootstrap chunk; may stay provisional until chunk verification.

### `contract:mech.bootstrap.state-generation->mech.bootstrap.respawn-fifo-env`
**Name**: State schema carries respawn/status/held_exit
**Type**: schema
**Scope**: internal | **Maturity**: provisional
**Consumer**: `mech.bootstrap.respawn-fifo-env`
**Contract hash**: `a3ad0e5d9bc6b628`
**Verification**: schema_validation

**Signature**:
```
output: status in {running,held-dead,stopped}; respawn in {auto,hold}; held_exit={code,signal,at}|null
input: respawn layer sets status/respawn/held_exit through the atomic writer
```

**Invariants**:
- status transitions only via the writer
- held_exit set iff status==held-dead

**Side Effects**:
- writes state file

**Fixtures**:
_No fixtures on this contract (internal/provisional). Derive your own cases from the invariants above and the acceptance criteria._

**Notes**: Internal to bootstrap chunk.

### `contract:mech.bootstrap.state-generation->mech.handle.cas-api`
**Name**: Handle reads generation from state
**Type**: schema
**Scope**: internal | **Maturity**: provisional
**Consumer**: `mech.handle.cas-api`
**Contract hash**: `47270a5eab57e386`
**Verification**: schema_validation

**Signature**:
```
output: state file daemon.generation:int readable
input: BootstrapHandle.generation() -> int reads daemon.generation
```

**Invariants**:
- generation() reflects current on-disk generation (reconcile-on-connect)

**Side Effects**:
- none

**Fixtures**:
_No fixtures on this contract (internal/provisional). Derive your own cases from the invariants above and the acceptance criteria._

**Notes**: Internal to bootstrap chunk.

### `contract:mech.bootstrap.state-generation->mech.lifecycle.proxy`
**Name**: State file drives proxy.poll()
**Type**: schema
**Scope**: boundary | **Maturity**: frozen
**Consumer**: `mech.lifecycle.proxy`
**Contract hash**: `04bd426527ae4687`
**Verification**: schema_validation

**Signature**:
```
output: state file: {status:'running'|'held-dead'|'stopped', daemon:{pid:int,pgid:int,start_jiffies:int,generation:int}, respawn:'auto'|'hold', restarts:int, reaped:[...capped at 100], held_exit:{code:int|null,signal:int|null,at:float}|null, launch_env_hash:str}
input: BootstrapProcessProxy.poll() reads state+procid: returns None while daemon procid live at pinned generation, else exit code (Popen convention: >=0 exit, <0 -signal)
```

**Invariants**:
- daemon_alive is procid-checked (pid+start_jiffies); PID reuse never counts as alive
- generation is service-scoped and monotonic: a restarting bootstrap continues from prior state.json, never resets/goes backward; restarts == generation - 1
- reaped list capped at the most recent 100 entries
- poll() returns None only when live AND observed generation == pinned generation
- when status held-dead, poll returns held_exit code (or -signal)
- reconcile-on-connect: every poll re-derives from disk, never cached; a missing/corrupt state file reads as absent + logged warning, never raises

**Side Effects**:
- none (read-only)

**Fixtures**:
- **live-daemon-poll-none**
  - given: `{'state': {'status': 'running', 'daemon': {'pid': 4210, 'pgid': 4210, 'start_jiffies': 88213, 'generation': 3}, 'respawn': 'hold', 'held_exit': None}, 'procid_alive': True, 'pinned_generation': 3}`
  - expect: `{'poll': None, 'pid': 4210, 'returncode': None}`
  - note: happy path: live daemon at pinned generation reports running
- **held-dead-poll-returns-exit**
  - given: `{'state': {'status': 'held-dead', 'daemon': {'pid': 4210, 'pgid': 4210, 'start_jiffies': 88213, 'generation': 3}, 'respawn': 'hold', 'held_exit': {'code': None, 'signal': 9, 'at': 1721490000.0}}, 'procid_alive': False, 'pinned_generation': 3}`
  - expect **error**: `{'type': 'poll-reports-exit', 'poll': -9, 'returncode': -9, 'reason': 'held-dead daemon reports held_exit as negative signal per Popen convention'}`
  - note: error case: dead daemon; poll must not return None

**Notes**: Boundary bootstrap->lifecycle. Frozen. Encodes reconcile-on-connect and procid-checked liveness (spec 2, 6).

### `contract:mech.bootstrap.state-generation->svc.health.core`
**Name**: Health loop reads state for mode/generation/status
**Type**: schema
**Scope**: boundary | **Maturity**: frozen
**Consumer**: `svc.health.core`
**Contract hash**: `c7cdc0060d041aee`
**Verification**: schema_validation

**Signature**:
```
output: state file exposing respawn:'auto'|'hold', daemon.generation:int, status, daemon liveness (procid-checked)
input: FleetHealthLoop reads respawn (authority routing), generation (grace/re-arm), and daemon liveness (default pid probe)
```

**Invariants**:
- hold-mode services are report-only (loop writes health.json, never restarts)
- any observed generation change triggers grace window then re-arm of a degraded service
- daemon liveness is procid-checked

**Side Effects**:
- none (read-only)

**Fixtures**:
- **auto-mode-generation-read**
  - given: `{'state': {'status': 'running', 'respawn': 'auto', 'daemon': {'generation': 4}}}`
  - expect: `{'respawn': 'auto', 'generation': 4, 'restart_authority': 'health-loop'}`
  - note: happy path: auto-mode service is loop-restartable
- **hold-mode-report-only**
  - given: `{'state': {'status': 'running', 'respawn': 'hold', 'daemon': {'generation': 4}}}`
  - expect **error**: `{'type': 'restart-forbidden', 'reason': 'hold-mode service: loop is report-only, restart authority is the attached Supervisor; issuing restart would recreate dual authority'}`
  - note: error case: loop must not restart a hold-mode service

**Notes**: Boundary bootstrap->health. Frozen. Authority rule + reconcile-on-connect (spec 4.5, 2).

### `contract:mech.bootstrap.state-generation->svc.fleet.status-views`
**Name**: Fleet status reads bootstrap state file
**Type**: schema
**Scope**: boundary | **Maturity**: frozen
**Consumer**: `svc.fleet.status-views`
**Contract hash**: `7fcccf2c2a1210db`
**Verification**: schema_validation

**Signature**:
```
output: state file with status/daemon/reaped/generation per the new schema
input: FleetManager.status()/status_* read status, daemon liveness (procid-checked), reaped children, and generation into the unified status payload (generation, respawn, group, priority, health, computed status)
```

**Invariants**:
- daemon_alive is procid-checked
- error = bootstrap alive AND daemon held-dead (unhandled crash) ONLY; an intentional stop (state 'stopped') or a mid-update() window is 'stopped', never 'error'
- reaped child deaths surfaced in status
- all views return the unified payload shape; filters never reshape
- missing/corrupt state file reads as absent + logged warning, never raises

**Side Effects**:
- none (read-only)

**Fixtures**:
- **held-dead-is-error**
  - given: `{'state': {'status': 'held-dead', 'daemon': {'pid': 10, 'start_jiffies': 5}}, 'bootstrap_alive': True}`
  - expect: `{'status_view': 'error'}`
  - note: happy path: bootstrap alive + daemon held-dead => error
- **stopped-not-error**
  - given: `{'state': {'status': 'stopped', 'daemon': {'pid': 10, 'start_jiffies': 5}}, 'bootstrap_alive': True}`
  - expect **error**: `{'type': 'must-be-stopped-not-error', 'status_view': 'stopped', 'reason': "intentional stop / mid-update window with a live bootstrap is 'stopped', never 'error'; only held-dead is error"}`
  - note: error case: the stopped-vs-error boundary (spec 6 fix)

**Notes**: Boundary bootstrap->fleet. Frozen. Status model fix (error=held-dead only) + unified payload + procid liveness (spec 4.4, 6). Existing fleet.status reader updated for new schema.

## Requires Contracts
Interfaces you consume. Do not redesign them; do not implement them.

_This task has no upstream dependencies._

## Semantic Conventions
Authoritative interpretations for this project. Do not guess or substitute your own -- a component can be individually correct and still be mutually anti-symmetric with its neighbours if it invents a convention.

- **env-prefix**: All environment variables use the HEARTH_PHOENIX_ prefix (no TH), matching the existing quirk. New vars this cycle: HEARTH_PHOENIX_BOOTSTRAP_FIFO, HEARTH_PHOENIX_BOOTSTRAP_STATE, HEARTH_PHOENIX_FLEET_ROOT (CLI default root).
- **ownership**: owner.lock in a run_dir names the sole policy authority by procid (pid+start_jiffies), written atomically; staleness is 'procid no longer alive', checked at claim time (reconcile-on-connect). Released on clean stop; a crash leaves it stale for reclaim.
- **dir-perms**: run/service directories are created 0700; FIFO write access is daemon control, so directories must not be group/world writable.
- **timeouts**: All timeouts/intervals are float seconds. Intervals/deadlines are measured with time.monotonic(); on-disk timestamps are wall-clock epoch floats (time.time()).
- **generation**: generation is int, +1 per daemon spawn, and a property of the SERVICE, not the bootstrap process: a (re)starting bootstrap reads any prior state.json and continues monotonically (first-ever spawn = 1); it never resets or goes backward for a service (a reset-to-1 after bootstrap resurrection would break every CAS guard and the proxy supersession rule). CAS guards compare equality. Invariant: restarts == generation - 1.
- **fifo-protocol**: FIFO commands are newline-delimited UTF-8 JSON, each line < 4096 bytes (POSIX PIPE_BUF); writers open write-only non-transactionally; unknown fields ignored; malformed/oversized lines discarded with a log.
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
**Chunk**: `bootstrap` -- Bootstrap mechanism (bootstrap.py + bootstrap_handle.py)
**Readiness gate**: boundary contracts frozen; internal contracts sequence tasks within chunk

**Boundary contracts this chunk exposes to the rest of the build**:
- contract:mech.bootstrap.state-generation->mech.lifecycle.proxy
- contract:mech.bootstrap.respawn-fifo-env->mech.lifecycle.proxy
- contract:mech.handle.cas-api->mech.lifecycle.adoption
- contract:mech.bootstrap.state-generation->svc.health.core
- contract:mech.handle.cas-api->svc.health.policy
- contract:mech.bootstrap.state-generation->svc.fleet.status-views
- contract:mech.bootstrap.respawn-fifo-env->valid.integration.deathmatrix
- contract:mech.bootstrap.respawn-fifo-env->valid.integration.invariants
- contract:mech.bootstrap.respawn-fifo-env->valid.selfrestart.example

A chunk-internal failure stays inside the chunk. A boundary-contract failure propagates to every consumer, so boundary signatures are the part to be most literal about.

## Reporting
When finished, write your completion report to `.cbtdag/work-orders/mech.bootstrap.state-generation.result.md` containing:

- `STATUS: done` or `STATUS: stuck`
- What you built, file by file
- Test results (the actual pytest summary line)
- Anything in the contract that was ambiguous, contradictory, or unimplementable as written. This is high-value signal -- a contract fault is more likely than a worker fault, and saying so is not a failure report.

If you get stuck, say so early with the specific blocker. Do not invent an API to get unstuck: if a dependency does not expose what you need, report that instead. A reported blocker costs one message; a fabricated API that type-checks and passes its own tests can cost an entire subsystem.
