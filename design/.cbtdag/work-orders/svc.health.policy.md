# Work Order: `svc.health.policy`

> Generated from `fleet-integration-cycle` dag.json (spec commit `b39a342`). This file is the complete brief. You do not need the DAG, the design spec, or any other task.

## Task
**ID**: `svc.health.policy`
**Name**: Health restart/degraded/authority policy + bootstrap-death resurrection
**Wave**: 3 | **Size**: L

Layer the policy over the core loop: unhealthy_threshold=3 consecutive failures -> CAS-guarded restart (expect_generation) via BootstrapHandle. The consecutive-failure counter RESETS on any healthy result AND on any observed generation change. grace=30.0s applies after any observed generation change AND from the FIRST observation of a service (including generation 1 at launch), so slow starters aren't restart-looped from birth. CrashLoopDetector crash_threshold=3, crash_window=600.0s -> degraded (auto-restart stops; only a manual restart, which resets the detector, re-enables). Authority rule: hold-mode services are report-only (write health.json, never restart). BOOTSTRAP-DEATH RESURRECTION: for a WATCHED auto-mode, non-degraded service whose bootstrap is dead, kill the orphaned daemon process group (pgid from the last state file) and relaunch the bootstrap from the meta.json resurrection record (daemon_cmd, graceful_timeout, respawn, env via BootstrapHandle.launch) -- this counts toward the SAME crash-loop detector. Hold-mode services stay report-only here too (their lifecycle owns death-matrix row 4); unwatched services are reconciled at next launch(). Degraded persists on disk across loop restarts (reconcile-on-connect honors existing degraded; in-memory detector window resets); any observed generation change while degraded re-arms (degraded clears, counters reset). Unit + slow tests: threshold->restart; counter reset on healthy + on generation change; grace from first observation (gen 1) suppresses restart; flapping->degraded after 3 restarts in window; manual restart re-arms; bootstrap-death resurrection relaunches from meta record and counts toward crash-loop; hold-mode report-only incl. bootstrap-death (spec 5.6, 5.13).

**Scope note**: thresholds + CAS + grace-from-first-obs + counter resets + degraded persistence + authority + resurrection + tests

## Acceptance Criteria
- threshold reached -> CAS-guarded restart (auto only); consecutive-failure counter resets on healthy result and on generation change (direct test)
- grace applies from first observation incl. generation 1 at launch (direct test: slow starter not restart-looped)
- hold-mode services report-only, never restarted, incl. bootstrap-death (spec 5.13)
- bootstrap-death resurrection: watched auto-mode non-degraded + dead bootstrap -> pgid kill + relaunch from meta.json resurrection record; counts toward crash-loop detector (direct test)
- crash-loop -> degraded; manual restart re-arms; degraded persists across loop restarts; generation change re-arms (spec 5.6)
- exact default values per spec 4.5

## Mode
`validated` -- contracts are statically validated, not stub-enforced. Nobody generates a stub for you: implement against the signatures below, and expect integration verification (not a stub harness) to catch a boundary mismatch. Honor the signatures exactly.

## Inputs
- spec 4.5 policy defaults + authority + degraded persistence + grace-from-first-observation + counter resets + bootstrap-death resurrection
- health.py CrashLoopDetector
- BootstrapHandle CAS + launch (frozen)
- core loop results + meta.json resurrection record

## Expected Outputs
- health policy layer + bootstrap-death resurrection

**Artifacts you own (write only these)**:
- hearthphoenix/fleet_health.py (policy)
- tests/test_fleet_health_policy.py
- tests/test_fleet_health_slow.py
- tests/integration/test_bootstrap_resurrection.py

## Provides Contracts
These are what your work must satisfy. Downstream tasks are being built in parallel against exactly these signatures.

_This task provides no outgoing contracts (terminal task)._

## Requires Contracts
Interfaces you consume. Do not redesign them; do not implement them.

### `contract:svc.health.core->svc.health.policy`
**Name**: Policy decides on core results
**Type**: interface
**Scope**: internal | **Maturity**: provisional
**Provider**: `svc.health.core`
**Status**: provisional, provider is upstream inside your own chunk -- its real implementation should exist before you start.

**Signature**:
```
output: per-tick HealthResult + observed generation + respawn mode per service
input: policy counts consecutive failures, applies threshold/grace/crash-loop, issues CAS restart or marks degraded, writes health.json
```

**Invariants**:
- auto-mode only for restarts; hold-mode is report-only
- observed generation change re-arms a degraded service

**Notes**: Internal to health chunk.

### `contract:mech.handle.cas-api->svc.health.policy`
**Name**: Health policy issues CAS-guarded restart via handle
**Type**: interface
**Scope**: boundary | **Maturity**: frozen
**Provider**: `mech.handle.cas-api`
**Status**: interface frozen -- build against the signature below. No executable stub exists (mode is `validated`, not `enforced`); the provider is being built in parallel.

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

**Notes**: Boundary bootstrap->health. Frozen. CAS restart + bootstrap-death resurrection + crash-loop degraded (spec 4.5, 3.2).

## Semantic Conventions
Authoritative interpretations for this project. Do not guess or substitute your own -- a component can be individually correct and still be mutually anti-symmetric with its neighbours if it invents a convention.

- **env-prefix**: All environment variables use the HEARTH_PHOENIX_ prefix (no TH), matching the existing quirk. New vars this cycle: HEARTH_PHOENIX_BOOTSTRAP_FIFO, HEARTH_PHOENIX_BOOTSTRAP_STATE, HEARTH_PHOENIX_FLEET_ROOT (CLI default root).
- **timeouts**: All timeouts/intervals are float seconds. Intervals/deadlines are measured with time.monotonic(); on-disk timestamps are wall-clock epoch floats (time.time()).
- **generation**: generation is int, +1 per daemon spawn, and a property of the SERVICE, not the bootstrap process: a (re)starting bootstrap reads any prior state.json and continues monotonically (first-ever spawn = 1); it never resets or goes backward for a service (a reset-to-1 after bootstrap resurrection would break every CAS guard and the proxy supersession rule). CAS guards compare equality. Invariant: restarts == generation - 1.
- **status-model**: Service status: running = bootstrap alive AND daemon alive AND not degraded; error = bootstrap alive AND daemon held-dead (unhandled crash) ONLY; degraded = health loop gave up (crash-loop); stopped = intentionally down -- state 'stopped' (bootstrap alive or not) OR no live bootstrap. An intentional stop or a mid-update() window is 'stopped', never 'error'. daemon_alive is always procid-checked (PID reuse never counts as alive).
- **fifo-protocol**: FIFO commands are newline-delimited UTF-8 JSON, each line < 4096 bytes (POSIX PIPE_BUF); writers open write-only non-transactionally; unknown fields ignored; malformed/oversized lines discarded with a log.
- **atomic-files**: state/meta/health JSON files are always written atomically (temp file + os.rename in the same directory). Reader robustness: every reader treats a missing or unparseable file -- or a missing directory, including the fleet root itself -- as 'absent' plus a logged warning, never an exception that propagates. A corrupt hand-edited meta.json must not crash the watch loop or a status call.
- **run-dir-layout**: Per-service run dir (0700) holds: fifo (command channel), state.json (bootstrap-owned), meta.json (operator/launch-owned: group, priority, health spec, resurrection record), health.json (watch-loop-owned), owner.lock (policy-authority claim), bootstrap.log (bootstrap+daemon stdio). The fleet root additionally holds watch.lock (single-watcher claim). Every JSON file has exactly one writing component; the log is the deliberate exception, shared by bootstrap and daemon via an inherited append-mode fd.
- **meta-trust-boundary**: meta.json (including cmd-probe argv) is trusted input: it lives inside the 0700 fleet root and probes run with the watch loop's privileges. Nothing outside the fleet root's owner can define probes. meta.json is directly editable trusted input (no set-meta verb this cycle).
- **code-style**: AGENTS.md (Code style) is authoritative and rides into every work order: from __future__ import annotations, PEP 604 unions, docstrings on public APIs, stdlib-only, module-level logger = logging.getLogger(__name__), relative intra-package imports.
- **healthy-def**: 'healthy' is the probe's definition only (exit 0 / fresh mtime / procid-alive); the HealthStatus enum from health.py is the canonical vocabulary.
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
**Chunk**: `health` -- Fleet health loop (fleet_health.py)
**Readiness gate**: boundary contracts frozen; probes -> core -> policy internally

**Boundary contracts this chunk exposes to the rest of the build**:
- contract:mech.bootstrap.state-generation->svc.health.core
- contract:mech.handle.cas-api->svc.health.policy
- contract:svc.fleet.launch-meta-mutex->svc.health.core
- contract:mech.lifecycle.lockfile->svc.health.core
- contract:svc.health.core->svc.fleet.status-views
- contract:svc.health.core->svc.fleet.shutdown-health-agg
- contract:svc.health.core->svc.cli.subcommands-fleet

A chunk-internal failure stays inside the chunk. A boundary-contract failure propagates to every consumer, so boundary signatures are the part to be most literal about.

## Reporting
When finished, write your completion report to `.cbtdag/work-orders/svc.health.policy.result.md` containing:

- `STATUS: done` or `STATUS: stuck`
- What you built, file by file
- Test results (the actual pytest summary line)
- Anything in the contract that was ambiguous, contradictory, or unimplementable as written. This is high-value signal -- a contract fault is more likely than a worker fault, and saying so is not a failure report.

If you get stuck, say so early with the specific blocker. Do not invent an API to get unstuck: if a dependency does not expose what you need, report that instead. A reported blocker costs one message; a fabricated API that type-checks and passes its own tests can cost an entire subsystem.
