# Work Order: `mech.bootstrap.pgroup-signals`

> Generated from `fleet-integration-cycle` dag.json (spec commit `272ff8d`). This file is the complete brief. You do not need the DAG, the design spec, or any other task.

## Task
**ID**: `mech.bootstrap.pgroup-signals`
**Name**: Process-group containment + signal handling + permissions
**Wave**: 2 | **on the critical path** | **Size**: L

Spawn the daemon in its own process group (start_new_session=True / os.setsid); record pgid. Implement group-kill (SIGTERM group -> graceful_timeout -> SIGKILL group) used on stop, commanded restart, and before any auto-respawn. Create run/service dirs 0700. Bootstrap SIGTERM/SIGINT handler: gracefully stop the daemon group, write status stopped, exit 0. Enforces the at-most-one-daemon-tree invariant. Unit + integration tests: group containment (daemon spawns a grandchild; restart/stop leaves no survivors), bootstrap SIGTERM records stopped with no strays, permission bits.

**Scope note**: pgroup + group-kill + signals + perms + integration test

## Acceptance Criteria
- daemon runs in its own process group; pgid recorded in state
- group-kill leaves no survivors from the old group (grandchild test)
- SIGTERM/SIGINT stops the group, writes stopped, exits 0
- run/service dirs are 0700
- at most one daemon process-tree per bootstrap

## Mode
`validated` -- contracts are statically validated, not stub-enforced. Nobody generates a stub for you: implement against the signatures below, and expect integration verification (not a stub harness) to catch a boundary mismatch. Honor the signatures exactly.

## Inputs
- spec 3.1 group containment
- spec 4.1 signal handling + permissions
- state schema (pgid field)

## Expected Outputs
- process-group spawn + group-kill + signal handling

**Artifacts you own (write only these)**:
- hearthphoenix/bootstrap.py (pgroup/signals)
- tests/integration/test_group_containment.py
- tests/test_bootstrap_signals.py

## Provides Contracts
These are what your work must satisfy. Downstream tasks are being built in parallel against exactly these signatures.

### `contract:mech.bootstrap.pgroup-signals->mech.bootstrap.respawn-fifo-env`
**Name**: Group-kill precedes respawn
**Type**: behavioral
**Scope**: internal | **Maturity**: provisional
**Consumer**: `mech.bootstrap.respawn-fifo-env`
**Contract hash**: `40bf5de90e24bc84`
**Verification**: test_assertion

**Signature**:
```
output: kill_group(pgid): SIGTERM group -> graceful_timeout -> SIGKILL group
input: respawn/hold logic calls kill_group before any auto-respawn and on hold-mode death recording
```

**Invariants**:
- at most one daemon process-tree per bootstrap ever
- no auto-respawn without a preceding group kill

**Side Effects**:
- signals process group

**Fixtures**:
_No fixtures on this contract (internal/provisional). Derive your own cases from the invariants above and the acceptance criteria._

**Notes**: Internal; concurrency-hardening 3.1.

## Requires Contracts
Interfaces you consume. Do not redesign them; do not implement them.

### `contract:mech.bootstrap.state-generation->mech.bootstrap.pgroup-signals`
**Name**: State schema accepts pgid + generation
**Type**: schema
**Scope**: internal | **Maturity**: provisional
**Provider**: `mech.bootstrap.state-generation`
**Status**: provisional, provider is upstream inside your own chunk -- its real implementation should exist before you start.

**Signature**:
```
output: state file with daemon={pid,pgid,start_jiffies,generation}, status, respawn, restarts, reaped, held_exit; atomic temp+rename writer
input: pgroup layer records pgid and current generation into daemon{} via the writer
```

**Invariants**:
- generation is int >=1, +1 per spawn, never resets while bootstrap lives
- all writes atomic (temp+os.rename same dir)

**Notes**: Internal to bootstrap chunk; may stay provisional until chunk verification.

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
When finished, write your completion report to `.cbtdag/work-orders/mech.bootstrap.pgroup-signals.result.md` containing:

- `STATUS: done` or `STATUS: stuck`
- What you built, file by file
- Test results (the actual pytest summary line)
- Anything in the contract that was ambiguous, contradictory, or unimplementable as written. This is high-value signal -- a contract fault is more likely than a worker fault, and saying so is not a failure report.

If you get stuck, say so early with the specific blocker. Do not invent an API to get unstuck: if a dependency does not expose what you need, report that instead. A reported blocker costs one message; a fabricated API that type-checks and passes its own tests can cost an entire subsystem.
