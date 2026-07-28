# Work Order: `mech.bootstrap.respawn-fifo-env`

> Generated from `fleet-integration-cycle` dag.json (spec commit `b39a342`). This file is the complete brief. You do not need the DAG, the design spec, or any other task.

## Task
**ID**: `mech.bootstrap.respawn-fifo-env`
**Name**: Hold/auto respawn + FIFO command x state matrix + env fixity
**Wave**: 3 | **on the critical path** | **Size**: L

Add --respawn {auto,hold} CLI flag + constructor param (default auto). In hold mode, on daemon death record status held-dead + held_exit and wait for FIFO commands (decide nothing); auto mode keeps today's behavior (group-kill then respawn). Implement the normative FIFO command x state matrix: restart -- running -> cycle (group-kill then spawn), held-dead/stopped -> spawn; stop -- running -> group-kill and record stopped, otherwise no-op; spawn -- running -> warn-and-no-op (idempotent start), held-dead/stopped -> spawn. All three honor expect_generation (mismatch -> logged no-op). spawn/restart with no argv reuse the stored daemon argv; a custom-argv spawn must fit the PIPE_BUF line limit. Discard oversized/malformed FIFO lines (< 4096 PIPE_BUF) with a log. Env fixity: the daemon env is fixed at bootstrap launch (the launch env plus injected HEARTH_PHOENIX_BOOTSTRAP_FIFO + HEARTH_PHOENIX_BOOTSTRAP_STATE, spawned with stdin=DEVNULL); FIFO respawns reuse it unchanged. Unit + integration tests: full command x state matrix; hold-mode records held-dead and does not respawn; CAS restart (stale no-ops, current restarts); malformed/oversized-line discard; stored-argv reuse; custom-argv PIPE_BUF bound; env vars present and fixed across respawns.

**Scope note**: respawn modes + command-x-state matrix + CAS + env fixity + argv + malformed handling + tests

## Acceptance Criteria
- FIFO command x state matrix implemented exactly per spec 4.1 (direct unit test per cell)
- hold mode records held-dead + held_exit and waits (no auto-respawn)
- auto mode group-kills then respawns, generation+1, restarts++
- expect_generation CAS: stale no-ops (INFO), current acts (spec 5.4)
- oversized/malformed FIFO lines discarded with a log
- spawn/restart reuse stored argv; custom-argv spawn must fit PIPE_BUF
- daemon env fixed at launch (launch env + injected HEARTH_PHOENIX_BOOTSTRAP_FIFO/_STATE, stdin=DEVNULL) and reused unchanged across FIFO respawns

## Mode
`validated` -- contracts are statically validated, not stub-enforced. Nobody generates a stub for you: implement against the signatures below, and expect integration verification (not a stub harness) to catch a boundary mismatch. Honor the signatures exactly.

## Inputs
- spec 3.2 CAS
- spec 3.4 PIPE_BUF
- spec 4.1 respawn/command-x-state matrix/env fixity/argv reuse
- state schema (launch_env_hash) + group-kill

## Expected Outputs
- respawn policy + command x state matrix + CAS FIFO + env fixity

**Artifacts you own (write only these)**:
- hearthphoenix/bootstrap.py (respawn/fifo/env)
- tests/test_bootstrap_cas.py
- tests/test_bootstrap_command_matrix.py
- tests/integration/test_hold_mode.py

## Provides Contracts
These are what your work must satisfy. Downstream tasks are being built in parallel against exactly these signatures.

### `contract:mech.bootstrap.respawn-fifo-env->mech.handle.cas-api`
**Name**: Handle emits CAS FIFO commands
**Type**: interface
**Scope**: internal | **Maturity**: provisional
**Consumer**: `mech.handle.cas-api`
**Contract hash**: `840310af613e5dc3`
**Verification**: test_assertion

**Signature**:
```
output: FIFO accepts {cmd:restart|stop|spawn, expect_generation?:int}
input: BootstrapHandle.restart(expect_generation)/stop(expect_generation) write those lines; launch(respawn) passthrough
```

**Invariants**:
- stale expect_generation no-ops (logged INFO)
- lines < 4096 bytes

**Side Effects**:
- writes FIFO

**Fixtures**:
_No fixtures on this contract (internal/provisional). Derive your own cases from the invariants above and the acceptance criteria._

**Notes**: Internal to bootstrap chunk.

### `contract:mech.bootstrap.respawn-fifo-env->mech.lifecycle.proxy`
**Name**: Proxy terminate/kill map to CAS FIFO
**Type**: interface
**Scope**: boundary | **Maturity**: frozen
**Consumer**: `mech.lifecycle.proxy`
**Contract hash**: `b4f3c35690c1d4e2`
**Verification**: test_assertion

**Signature**:
```
output: FIFO accepts newline-delimited UTF-8 JSON < 4096 bytes: {cmd:'stop'|'restart'|'spawn', expect_generation?:int}. Command x state matrix: restart -- running->cycle, held-dead/stopped->spawn; stop -- running->group-kill+record stopped, else no-op; spawn -- running->warn-and-no-op, held-dead/stopped->spawn. All honor expect_generation (mismatch->logged no-op)
input: proxy.terminate()/kill() implement make-it-stop: refresh observed generation -> CAS-guarded {cmd:'stop', expect_generation} -> verify, bounded loop until stopped/held or timeout->BootstrapError; kill() escalates SIGKILL; proxy.wait(timeout) polls
```

**Invariants**:
- every mutating command carries expect_generation (CAS)
- wrong-incarnation command silently no-ops and logs
- make-it-stop: a single unguarded stop could race a self-restart supersession; the refresh-CAS-verify loop keeps commands incarnation-targeted while fulfilling caller intent
- command x state matrix honored exactly
- line < 4096 bytes (PIPE_BUF atomic write); malformed/oversized lines discarded with a log; custom-argv spawn must fit PIPE_BUF

**Side Effects**:
- writes FIFO
- signals daemon process group

**Fixtures**:
- **make-it-stop-succeeds**
  - given: `{'call': 'terminate()', 'current_generation': 3}`
  - expect: `{'loop': "refresh gen -> {cmd:'stop', expect_generation:3} -> verify", 'status_after': 'stopped'}`
  - note: happy path: bounded loop drives the daemon to stopped
- **stale-generation-noops**
  - given: `{'command': {'cmd': 'restart', 'expect_generation': 2}, 'current_generation': 3}`
  - expect **error**: `{'type': 'cas-mismatch-noop', 'action': 'none', 'logged': 'INFO', 'reason': 'expect_generation 2 != current 3; command ignored to avoid acting on wrong incarnation; make-it-stop refreshes to gen 3 and retries'}`
  - note: error case: stale CAS guard must no-op, not act on the new incarnation

**Notes**: Boundary bootstrap->lifecycle. Frozen. Make-it-stop + command x state matrix + CAS + PIPE_BUF (spec 3.2, 3.4, 4.1, 4.3, 6).

### `contract:mech.bootstrap.respawn-fifo-env->valid.integration.deathmatrix`
**Name**: Death-matrix relies on hold-mode + group-kill behavior
**Type**: behavioral
**Scope**: boundary | **Maturity**: frozen
**Consumer**: `valid.integration.deathmatrix`
**Contract hash**: `987fcedb50fce327`
**Verification**: test_assertion

**Signature**:
```
output: hold-mode records held-dead on daemon death and waits for FIFO; group-kill before any respawn; pgid recorded
input: death-matrix tests drive daemon death and assert held-dead recording + no orphaned groups
```

**Invariants**:
- hold mode decides nothing (records held-dead, waits)
- at most one daemon process-tree per bootstrap ever

**Side Effects**:
- spawns/kills real processes

**Fixtures**:
- **worker-death-records-held-dead**
  - given: `{'row': 'worker-dies-supervisor-alive'}`
  - expect: `{'status': 'held-dead', 'held_exit_recorded': True, 'auto_respawn': False}`
  - note: happy path: hold mode records, does not respawn
- **no-orphan-group-after-cycle**
  - given: `{'row': 'bootstrap-dies', 'daemon_had_grandchild': True}`
  - expect **error**: `{'type': 'orphan-survivor', 'reason': 'old process group must be fully killed via pgid before relaunch; any survivor is a violation'}`
  - note: error case: group containment invariant

**Notes**: Boundary bootstrap->integration. Frozen. Hold mode + group containment (spec 2, 3.1).

### `contract:mech.bootstrap.respawn-fifo-env->valid.integration.invariants`
**Name**: Invariants rely on generation counter + CAS
**Type**: behavioral
**Scope**: boundary | **Maturity**: frozen
**Consumer**: `valid.integration.invariants`
**Contract hash**: `55dc3624a02117c9`
**Verification**: test_assertion

**Signature**:
```
output: generation +1 per spawn; CAS restart/stop; group containment
input: generation-supersession test drives an external fleet restart of a hold-mode service and asserts truthful accounting
```

**Invariants**:
- generation increments per spawn, never resets
- external restart of a hold-mode service logs a warning but is well-defined by the generation-pinning rule
- exactly-one-worker holds throughout

**Side Effects**:
- spawns/kills real processes

**Fixtures**:
- **supersession-accounting-truthful**
  - given: `{'pinned_generation': 5, 'external_restart_to_generation': 6}`
  - expect: `{'proxy_poll': 'old-exited', 'next_spawn_path': 'attach', 'attached_generation': 6, 'worker_groups': 1}`
  - note: happy path (spec 4.3, 5.14)
- **generation-must-not-reset**
  - given: `{'observed_generation_after_restart': 1, 'prior': 5}`
  - expect **error**: `{'type': 'generation-reset', 'reason': 'generation must never reset while the bootstrap lives; a reset breaks CAS and accounting'}`
  - note: error case: monotonic-generation invariant

**Notes**: Boundary bootstrap->integration. Frozen. Generation/CAS (spec 3.2, 6).

### `contract:mech.bootstrap.respawn-fifo-env->valid.selfrestart.example`
**Name**: Self-restart via injected FIFO + generation
**Type**: behavioral
**Scope**: boundary | **Maturity**: frozen
**Consumer**: `valid.selfrestart.example`
**Contract hash**: `5a06f725eb910b7a`
**Verification**: test_assertion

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

**Side Effects**:
- daemon writes its own FIFO; bootstrap cycles the daemon

**Fixtures**:
- **self-restart-cycles**
  - given: `{'env': {'HEARTH_PHOENIX_BOOTSTRAP_FIFO': '/run/svc/cmd', 'HEARTH_PHOENIX_BOOTSTRAP_STATE': '/run/svc/state.json'}, 'state_daemon_pid': 'os.getpid()', 'own_generation': 2, 'trigger': 'marker-file'}`
  - expect: `{'command': {'cmd': 'restart', 'expect_generation': 2}, 'new_generation': 3, 'old_group_gone': True, 'restarts_incremented': True}`
  - note: happy path (spec 4.8): marker trigger, pid-verified generation
- **startup-race-stale-state**
  - given: `{'state_daemon_pid': 9999, 'os_getpid': 10001, 'own_generation_read': 1, 'current_generation': 2}`
  - expect **error**: `{'type': 'stale-state-must-retry', 'reason': 'state.daemon.pid != os.getpid(): the daemon must NOT trust generation yet (brief retry); trusting a stale generation 1 would make the CAS self-restart silently no-op'}`
  - note: error case: startup race guard rejects pre-fork-write state

**Notes**: Boundary bootstrap->self-restart. Frozen. Marker-file trigger + startup race guard + env injection (spec 4.1, 4.8).

## Requires Contracts
Interfaces you consume. Do not redesign them; do not implement them.

### `contract:mech.bootstrap.state-generation->mech.bootstrap.respawn-fifo-env`
**Name**: State schema carries respawn/status/held_exit
**Type**: schema
**Scope**: internal | **Maturity**: provisional
**Provider**: `mech.bootstrap.state-generation`
**Status**: provisional, provider is upstream inside your own chunk -- its real implementation should exist before you start.

**Signature**:
```
output: status in {running,held-dead,stopped}; respawn in {auto,hold}; held_exit={code,signal,at}|null
input: respawn layer sets status/respawn/held_exit through the atomic writer
```

**Invariants**:
- status transitions only via the writer
- held_exit set iff status==held-dead

**Notes**: Internal to bootstrap chunk.

### `contract:mech.bootstrap.pgroup-signals->mech.bootstrap.respawn-fifo-env`
**Name**: Group-kill precedes respawn
**Type**: behavioral
**Scope**: internal | **Maturity**: provisional
**Provider**: `mech.bootstrap.pgroup-signals`
**Status**: provisional, provider is upstream inside your own chunk -- its real implementation should exist before you start.

**Signature**:
```
output: kill_group(pgid): SIGTERM group -> graceful_timeout -> SIGKILL group
input: respawn/hold logic calls kill_group before any auto-respawn and on hold-mode death recording
```

**Invariants**:
- at most one daemon process-tree per bootstrap ever
- no auto-respawn without a preceding group kill

**Notes**: Internal; concurrency-hardening 3.1.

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
When finished, write your completion report to `.cbtdag/work-orders/mech.bootstrap.respawn-fifo-env.result.md` containing:

- `STATUS: done` or `STATUS: stuck`
- What you built, file by file
- Test results (the actual pytest summary line)
- Anything in the contract that was ambiguous, contradictory, or unimplementable as written. This is high-value signal -- a contract fault is more likely than a worker fault, and saying so is not a failure report.

If you get stuck, say so early with the specific blocker. Do not invent an API to get unstuck: if a dependency does not expose what you need, report that instead. A reported blocker costs one message; a fabricated API that type-checks and passes its own tests can cost an entire subsystem.
