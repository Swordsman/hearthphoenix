# Work Order: `mech.handle.cas-api`

> Generated from `fleet-integration-cycle` dag.json (spec commit `b39a342`). This file is the complete brief. You do not need the DAG, the design spec, or any other task.

## Task
**ID**: `mech.handle.cas-api`
**Name**: BootstrapHandle CAS/generation API + wait_for_generation
**Wave**: 4 | **Size**: M

Extend BootstrapHandle: launch() gains respawn='auto' passthrough; add generation() -> int (reads state); restart(...)/stop(...) gain optional expect_generation. Add wait_for_generation(n:int, timeout:float=10.0) -> int -- blocks until the state file's generation is >= n (PID-reuse-proof successor waiting); restart()/spawn() paths use it instead of the wait_for_daemon(exclude_pid=...) idiom (wait_for_daemon stays for back-compat). Expose the recorded launch env (or its hash) so lifecycle can detect an env change. attach, daemon_alive (procid-checked) unchanged. Unit tests: generation() reflects on-disk value; wait_for_generation returns on a generation bump and raises on timeout; restart/stop emit CAS lines; respawn passthrough reaches the launched bootstrap; launch-env hash readable.

**Scope note**: API extension + wait_for_generation + tests

## Acceptance Criteria
- generation() returns current on-disk generation
- wait_for_generation(n, timeout) blocks until generation >= n (PID-reuse-proof) and raises on timeout; restart/spawn paths use it (direct test)
- restart/stop accept and transmit expect_generation
- launch(respawn=...) passthrough works; recorded launch env hash readable for env-change detection
- attach/daemon_alive/wait_for_daemon behavior unchanged (back-compat)

## Mode
`validated` -- contracts are statically validated, not stub-enforced. Nobody generates a stub for you: implement against the signatures below, and expect integration verification (not a stub harness) to catch a boundary mismatch. Honor the signatures exactly.

## Inputs
- spec 4.2 (wait_for_generation, respawn passthrough)
- state schema (generation, launch_env_hash)
- CAS FIFO protocol

## Expected Outputs
- extended BootstrapHandle

**Artifacts you own (write only these)**:
- hearthphoenix/bootstrap_handle.py
- tests/test_bootstrap_handle.py

## Provides Contracts
These are what your work must satisfy. Downstream tasks are being built in parallel against exactly these signatures.

### `contract:mech.handle.cas-api->mech.lifecycle.adoption`
**Name**: BootstrapHandle API for adoption protocol
**Type**: interface
**Scope**: boundary | **Maturity**: frozen
**Consumer**: `mech.lifecycle.adoption`
**Contract hash**: `34787f5b85edb37b`
**Verification**: test_assertion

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

**Side Effects**:
- may spawn/relaunch bootstrap
- writes FIFO
- signals process groups

**Fixtures**:
- **attach-live-matching**
  - given: `{'state': {'status': 'running', 'daemon': {'pid': 5000, 'pgid': 5000, 'start_jiffies': 100, 'generation': 2}}, 'bootstrap_alive': True, 'procid_match': True}`
  - expect: `{'path': 'attach', 'spawned': False, 'proxy_generation': 2}`
  - note: happy path: adoption attaches, no process spawned
- **wait-for-generation-timeout**
  - given: `{'path': 'relaunch', 'wait_for_generation': {'n': 3, 'reached': False}, 'timeout': 10.0}`
  - expect **error**: `{'type': 'BootstrapError', 'reason': 'wait_for_generation timed out; Supervisor must never receive a proxy for a daemon that never came up'}`
  - note: error case: successor never observed -> raise, do not return proxy

**Notes**: Boundary bootstrap->lifecycle. Frozen. Adoption protocol (incl. stopped-state + env-change relaunch) + wait_for_generation + single-restart-authority (spec 2.3, 4.2, 4.3).

### `contract:mech.handle.cas-api->svc.health.policy`
**Name**: Health policy issues CAS-guarded restart via handle
**Type**: interface
**Scope**: boundary | **Maturity**: frozen
**Consumer**: `svc.health.policy`
**Contract hash**: `fd91d725d756a03d`
**Verification**: test_assertion

**Signature**:
```
output: BootstrapHandle.restart(expect_generation:int) and launch(daemon_cmd, respawn, env) for a run_dir
input: policy calls restart with the observed generation on unhealthy_threshold consecutive failures (auto-mode); for a dead bootstrap it relaunches via launch() from the meta.json resurrection record
```

**Invariants**:
- restart always CAS-guarded with the currently observed generation
- stale generation no-ops (no double restart / no TOCTOU with auto-respawn)
- bootstrap-death resurrection (watched auto-mode, non-degraded) relaunches from the resurrection record and counts toward the SAME crash-loop detector; hold-mode stays report-only
- crash-loop (crash_threshold in crash_window) -> degraded, auto-restart stops until manual restart

**Side Effects**:
- writes FIFO restart
- may relaunch bootstrap + group-kill orphan via pgid

**Fixtures**:
- **threshold-restart**
  - given: `{'consecutive_failures': 3, 'unhealthy_threshold': 3, 'respawn': 'auto', 'observed_generation': 7}`
  - expect: `{'action': 'restart', 'command': {'cmd': 'restart', 'expect_generation': 7}}`
  - note: happy path: threshold reached, CAS-guarded restart issued
- **crash-loop-degraded**
  - given: `{'restarts_in_window': 3, 'crash_threshold': 3, 'crash_window': 600.0}`
  - expect **error**: `{'type': 'degraded', 'reason': 'crash-loop: auto-restart disabled (incl. resurrection attempts), status=degraded, only a manual restart (resets detector) re-enables', 'further_restart_issued': False}`
  - note: error case: flapping service (incl. via resurrection) must go degraded, not keep restarting

**Notes**: Boundary bootstrap->health. Frozen. CAS restart + bootstrap-death resurrection + crash-loop degraded (spec 4.5, 3.2).

## Requires Contracts
Interfaces you consume. Do not redesign them; do not implement them.

### `contract:mech.bootstrap.state-generation->mech.handle.cas-api`
**Name**: Handle reads generation from state
**Type**: schema
**Scope**: internal | **Maturity**: provisional
**Provider**: `mech.bootstrap.state-generation`
**Status**: provisional, provider is upstream inside your own chunk -- its real implementation should exist before you start.

**Signature**:
```
output: state file daemon.generation:int readable
input: BootstrapHandle.generation() -> int reads daemon.generation
```

**Invariants**:
- generation() reflects current on-disk generation (reconcile-on-connect)

**Notes**: Internal to bootstrap chunk.

### `contract:mech.bootstrap.respawn-fifo-env->mech.handle.cas-api`
**Name**: Handle emits CAS FIFO commands
**Type**: interface
**Scope**: internal | **Maturity**: provisional
**Provider**: `mech.bootstrap.respawn-fifo-env`
**Status**: provisional, provider is upstream inside your own chunk -- its real implementation should exist before you start.

**Signature**:
```
output: FIFO accepts {cmd:restart|stop|spawn, expect_generation?:int}
input: BootstrapHandle.restart(expect_generation)/stop(expect_generation) write those lines; launch(respawn) passthrough
```

**Invariants**:
- stale expect_generation no-ops (logged INFO)
- lines < 4096 bytes

**Notes**: Internal to bootstrap chunk.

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

## Write Safety
You are modifying files that already exist and have working tests against them:
- hearthphoenix/bootstrap_handle.py
- tests/test_bootstrap_handle.py

- Write to a temp path, then rename over the original, then clean up. An interrupted write must never leave the original truncated.
- If write+swap fits in one tool call in your environment, always do it that way. If it needs separate calls, weigh the doubled token cost against your remaining budget.
- Do not reformat, reorder, or 'tidy' code you were not asked to change: another worker may be editing an adjacent region this wave.
- **Touch only the artifacts listed above.** Other tasks in this wave own other files in this repo.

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
When finished, write your completion report to `.cbtdag/work-orders/mech.handle.cas-api.result.md` containing:

- `STATUS: done` or `STATUS: stuck`
- What you built, file by file
- Test results (the actual pytest summary line)
- Anything in the contract that was ambiguous, contradictory, or unimplementable as written. This is high-value signal -- a contract fault is more likely than a worker fault, and saying so is not a failure report.

If you get stuck, say so early with the specific blocker. Do not invent an API to get unstuck: if a dependency does not expose what you need, report that instead. A reported blocker costs one message; a fabricated API that type-checks and passes its own tests can cost an entire subsystem.
