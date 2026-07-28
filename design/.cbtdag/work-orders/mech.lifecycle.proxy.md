# Work Order: `mech.lifecycle.proxy`

> Generated from `fleet-integration-cycle` dag.json (spec commit `272ff8d`). This file is the complete brief. You do not need the DAG, the design spec, or any other task.

## Task
**ID**: `mech.lifecycle.proxy`
**Name**: BootstrapProcessProxy (Popen + exception surface, make-it-stop, generation pinning)
**Wave**: 1 | **Size**: L

Implement BootstrapProcessProxy in bootstrap_lifecycle.py: Popen-shaped, state-file + procid backed. poll() returns None while the daemon procid is live at the pinned generation, else the held/last exit code (Popen convention: >=0 exit, <0 -signal). pid = daemon pid; returncode cached; wait(timeout) polls. terminate()/kill() implement MAKE-IT-STOP semantics: refresh observed generation -> CAS-guarded FIFO stop -> verify, in a bounded loop until the daemon is observed stopped/held (or timeout -> BootstrapError); a single unguarded stop could race a self-restart supersession and let update() commit while an adopted pre-swap daemon still runs. kill() uses immediate SIGKILL escalation. Generation pinning: if observed generation supersedes the pinned one, poll() reports the old incarnation exited. Proxy contract test (spec 5.1): enumerate the exact Popen surface used by supervisor.py + lifecycle.py AND the EXCEPTION surface (what error paths expect spawn()/rollback_and_restart() to raise -- BootstrapLifecycle maps BootstrapError to those expectations, never leaking a type Supervisor doesn't handle) AND how the existing lifecycle/config sets worker env (transport env vars et al.); assert the proxy provides precisely the Popen surface (expected poll/pid/returncode/terminate/kill/wait; verify Supervisor never reads worker stdio pipes; if falsified, escalate to renegotiation, do not widen silently). Unit tests: poll polarity (live->None, held->exit), generation pinning, make-it-stop bounded loop (stops/held or raises BootstrapError on timeout), CAS refresh under supersession.

**Scope note**: proxy + make-it-stop loop + generation pinning + Popen/exception/config-env enumeration

## Acceptance Criteria
- proxy implements exactly the enumerated Popen surface (poll/pid/returncode/terminate/kill/wait)
- poll() returns None only when live AND generation == pinned; held-dead/superseded daemon reported as exited (Popen sign convention)
- terminate/kill make-it-stop: refresh-generation -> CAS stop -> verify, bounded loop until stopped/held or timeout -> BootstrapError (direct test)
- contract test enumerates Popen + exception surface (BootstrapError mapped to Supervisor's expectations) + config-env; asserts Supervisor never reads worker stdio; falsification escalates

## Mode
`validated` -- contracts are statically validated, not stub-enforced. Nobody generates a stub for you: implement against the signatures below, and expect integration verification (not a stub harness) to catch a boundary mismatch. Honor the signatures exactly.

## Inputs
- spec 2.2, 4.3 (make-it-stop, exception + config-env enumeration)
- state schema (via frozen contract)
- CAS FIFO (via frozen contract)
- supervisor.py/lifecycle.py Popen + exception + config-env usage

## Expected Outputs
- BootstrapProcessProxy + proxy contract test (Popen + exception + config-env)

**Artifacts you own (write only these)**:
- hearthphoenix/bootstrap_lifecycle.py (proxy)
- tests/test_bootstrap_proxy.py

## Provides Contracts
These are what your work must satisfy. Downstream tasks are being built in parallel against exactly these signatures.

### `contract:mech.lifecycle.proxy->mech.lifecycle.adoption`
**Name**: Adoption returns a proxy
**Type**: interface
**Scope**: internal | **Maturity**: provisional
**Consumer**: `mech.lifecycle.adoption`
**Contract hash**: `e3c2a9f53aaf3461`
**Verification**: type_check

**Signature**:
```
output: BootstrapProcessProxy(run_dir, pinned_generation) with poll/pid/returncode/terminate/kill/wait
input: spawn() constructs and returns a proxy pinned at the observed generation
```

**Invariants**:
- proxy pins the generation at creation
- poll() reports old incarnation exited if observed generation supersedes pinned

**Side Effects**:
- none

**Fixtures**:
_No fixtures on this contract (internal/provisional). Derive your own cases from the invariants above and the acceptance criteria._

**Notes**: Internal to lifecycle chunk.

## Requires Contracts
Interfaces you consume. Do not redesign them; do not implement them.

### `contract:mech.bootstrap.state-generation->mech.lifecycle.proxy`
**Name**: State file drives proxy.poll()
**Type**: schema
**Scope**: boundary | **Maturity**: frozen
**Provider**: `mech.bootstrap.state-generation`
**Status**: interface frozen -- build against the signature below. No executable stub exists (mode is `validated`, not `enforced`); the provider is being built in parallel.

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

**Notes**: Boundary bootstrap->lifecycle. Frozen. Encodes reconcile-on-connect and procid-checked liveness (spec 2, 6).

### `contract:mech.bootstrap.respawn-fifo-env->mech.lifecycle.proxy`
**Name**: Proxy terminate/kill map to CAS FIFO
**Type**: interface
**Scope**: boundary | **Maturity**: frozen
**Provider**: `mech.bootstrap.respawn-fifo-env`
**Status**: interface frozen -- build against the signature below. No executable stub exists (mode is `validated`, not `enforced`); the provider is being built in parallel.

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

**Notes**: Boundary bootstrap->lifecycle. Frozen. Make-it-stop + command x state matrix + CAS + PIPE_BUF (spec 3.2, 3.4, 4.1, 4.3, 6).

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
When finished, write your completion report to `.cbtdag/work-orders/mech.lifecycle.proxy.result.md` containing:

- `STATUS: done` or `STATUS: stuck`
- What you built, file by file
- Test results (the actual pytest summary line)
- Anything in the contract that was ambiguous, contradictory, or unimplementable as written. This is high-value signal -- a contract fault is more likely than a worker fault, and saying so is not a failure report.

If you get stuck, say so early with the specific blocker. Do not invent an API to get unstuck: if a dependency does not expose what you need, report that instead. A reported blocker costs one message; a fabricated API that type-checks and passes its own tests can cost an entire subsystem.
