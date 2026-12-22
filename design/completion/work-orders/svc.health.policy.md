# Work Order: svc.health.policy

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `1e3eb9b117f44341` for `contract:svc.health.policy->X.package.release`
- `1fcd2044afdfd6ef` for `contract:svc.health.policy->svc.fleet.shutdown-health-agg`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `svc.health.policy`  
**Name**: Health restart/degraded/authority policy + bootstrap-death resurrection  
**Wave**: 9 | **Size**: L | **Chunk**: `health`

**Description**: Layer the policy over the core loop: unhealthy_threshold=3 consecutive failures -> CAS-guarded restart (expect_generation) via BootstrapHandle. The consecutive-failure counter RESETS on any healthy result AND on any observed generation change. grace=30.0s applies after any observed generation change AND from the FIRST observation of a service (including generation 1 at launch), so slow starters aren't restart-looped from birth. CrashLoopDetector crash_threshold=3, crash_window=600.0s -> degraded (auto-restart stops; only a manual restart, which resets the detector, re-enables). Authority rule: hold-mode services are report-only (write health.json, never restart). BOOTSTRAP-DEATH RESURRECTION: for a WATCHED auto-mode, non-degraded service whose bootstrap is dead, kill the orphaned daemon process group (pgid from the last state file) and relaunch the bootstrap from the meta.json resurrection record (daemon_cmd, graceful_timeout, respawn, env via BootstrapHandle.launch) -- this counts toward the SAME crash-loop detector. Hold-mode services stay report-only here too (their lifecycle owns death-matrix row 4); unwatched services are reconciled at next launch(). Degraded persists on disk across loop restarts (reconcile-on-connect honors existing degraded; in-memory detector window resets); any observed generation change while degraded re-arms (degraded clears, counters reset). Unit + slow tests: threshold->restart; counter reset on healthy + on generation change; grace from first observation (gen 1) suppresses restart; flapping->degraded after 3 restarts in window; manual restart re-arms; bootstrap-death resurrection relaunches from meta record and counts toward crash-loop; hold-mode report-only incl. bootstrap-death (spec 5.6, 5.13). Amended for this cycle by spec_v1.0.0 sections 5.2.15 (included below; they win on conflict).

This task is reused from the earlier fleet-integration plan (same id). Its original description and acceptance criteria are kept; the amendments in the Specification section below were added for this cycle and win wherever they conflict with older wording (for example the old state schema without `backoff`, or FIFO `stop` exiting the bootstrap).

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. threshold reached -> CAS-guarded restart (auto only); consecutive-failure counter resets on healthy result and on generation change (direct test)
2. grace applies from first observation incl. generation 1 at launch (direct test: slow starter not restart-looped)
3. hold-mode services report-only, never restarted, incl. bootstrap-death (spec 5.13)
4. bootstrap-death resurrection: watched auto-mode non-degraded + dead bootstrap -> pgid kill + relaunch from meta.json resurrection record; counts toward crash-loop detector (direct test)
5. crash-loop -> degraded; manual restart re-arms; degraded persists across loop restarts; generation change re-arms (spec 5.6)
6. exact default values per spec 4.5
7. F14: in backoff the loop records unhealthy and issues no restart; crashes counted as own restarts plus unrequested generation deltas; at 3 in 600 s the service is marked degraded and sent a CAS-guarded stop; re-arm only on operator restart/spawn (direct tests for a, b, c, d).

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `hearthphoenix/health.py`

**Artifacts you own (write only these)**:
- `hearthphoenix/fleet_health.py (policy)`
- `tests/test_fleet_health_policy.py`
- `tests/test_fleet_health_slow.py`
- `tests/integration/test_bootstrap_resurrection.py`

A parenthetical after a path says which part of a shared file is yours; earlier tasks on the same file have finished before you start and later ones start after you finish, so keep their parts working. Do not edit `hearthphoenix/__init__.py` (the packaging task owns the final export pass) unless it is listed above.

Read several files in one shell call (for example `cat a b c` or `sed -n` ranges), not one tool call per file.

## Specification
Verbatim from `design/completion/spec_v1.0.0.md` (normative for this cycle).

### 5.1 Scope

Everything in the fleet spec §§2 to 4.9, its testing strategy §5 (15 numbered scenarios plus the blanket rule), its conventions §6, and its out-of-scope list §7, as amended by §5.2.

#### 5.2.15 F14 Health loop and bootstrap backoff

Resolves cold-read 4; amends fleet §4.5. For an `auto`-mode service: (a) while `state.json` status is `backoff`, the loop records `unhealthy` in `health.json` and issues no restart (the bootstrap is already handling it); (b) the loop counts crashes into its `CrashLoopDetector` as: each restart it issues, plus each generation increase it observes that it did not cause (an unrequested respawn), counting the generation delta; (c) on reaching the crash-loop threshold (3 in 600 s) the loop marks the service `degraded` and sends a CAS-guarded FIFO `stop`, so the bootstrap stops respawning; (d) the existing re-arm rule (any observed generation change while degraded clears it) then fires only on an operator `restart`/`spawn`, because a stopped daemon has no unrequested respawns. Grace after generation changes and counter resets stay as the fleet spec says.

### Fleet spec excerpts
Verbatim from `design/fleet-integration-cycle-design.md` (normative except where the spec_v1.0.0 5.2 amendments above change it; the amendments win).

##### 4.0 Run-dir layout (one picture for all builders)

Per-service run dir (0700): `fifo` (command channel), `state.json` (bootstrap-owned),
`meta.json` (operator/launch-owned: group, priority, health spec), `health.json`
(watch-loop-owned), `owner.lock` (policy-authority claim), `bootstrap.log` (bootstrap+daemon
stdio). Fleet root additionally holds `watch.lock` (single-watcher claim). Every JSON file has
exactly one writing component; the log is the deliberate exception, shared by bootstrap and
daemon via inherited append-mode fd.

##### 4.5 Fleet health loop (new `hearthphoenix/fleet_health.py`)

- `class FleetHealthLoop`: composes `FleetManager` with per-service checks. Runs as a blocking
  loop (`run()`) with a `stop()` for tests; the CLI runs it in the foreground
  (`hearthphoenix fleet watch`). `run()` exits cleanly on SIGTERM/SIGINT (it deploys as a fleet
  service itself).
- **Single-watcher rule:** the loop claims `watch.lock` in the fleet root (procid-stamped,
  stale-claimable — the same lock helper as `owner.lock`); a second loop on the same root refuses
  to start. Two issuers of health restarts would be dual command authority.
- The shared lock machinery lives in a new small module `hearthphoenix/lockfile.py`
  (claim/release/stale-reclaim of a procid-stamped lock file) — one implementation for
  `owner.lock` and `watch.lock`, not two.
- **Check sources, in precedence order:** (1) programmatic — `register(name, check)` where
  `check` is a `hearthphoenix.health.HealthCheck` or any `() -> HealthResult` callable;
  (2) declarative — the `health` spec in the service's `meta.json`; (3) default — pid-alive.
- **Declarative probe types** (the full set for this cycle):
  - `{"type": "pid"}` — healthy iff `daemon_alive()` (procid-checked). Default when no spec.
  - `{"type": "heartbeat-file", "path": str, "max_age": float}` — healthy iff file mtime is
    within `max_age` seconds.
  - `{"type": "cmd", "argv": [str, ...], "timeout": float}` — healthy iff the command exits 0
    within timeout. Probe commands also receive `HEARTH_PHOENIX_BOOTSTRAP_STATE` in env and run
    with cwd = the service dir.
  - Trust boundary: `meta.json` (including `cmd` probe argv) is trusted input — it lives inside
    the `0700` fleet root and probes run with the watch loop's privileges. Nothing outside the
    fleet root's owner can define probes.
- The loop re-enumerates `services()` and re-reads each service's `meta.json` every tick —
  newly launched services get watched and meta edits take effect on the next tick, no loop
  restart needed. (A `set-meta` CLI verb is out of scope; meta.json is directly editable trusted
  input.)
- **Policy defaults** (constructor params, these exact values): `interval=10.0` s — a minimum,
  not a guarantee: probes run sequentially and long probe timeouts stretch the tick (per-service
  probe concurrency is out of scope);
  `unhealthy_threshold=3` consecutive failures → restart (CAS-guarded, `expect_generation`;
  the consecutive-failure counter resets on any healthy result and on generation change);
  `grace=30.0` s after any observed generation change — including the **first observation** of a
  service (generation 1 at launch), so slow starters aren't restart-looped from birth —
  crash-loop protection reuses `CrashLoopDetector` with `crash_threshold=3`,
  `crash_window=600.0` s → the service is marked **degraded**: auto-restart stops, status shows
  `degraded`, and only a manual restart (which resets the detector) re-enables it.
- Writes per-service `health.json` (atomic) in the service dir:
  `{"status": "healthy"|"unhealthy"|"degraded", "consecutive_failures": int, "last_check": float,
  "generation": int}`. `status_*`/`health_all` read it; absence = not watched.
- **Authority rule:** the loop reads `respawn` from the state file; for `hold`-mode services it is
  **report-only** — it writes `health.json` but never issues restarts (the attached Supervisor is
  the restart authority; commanding a restart from the loop would recreate dual authority).
  Auto-restart applies to `auto`-mode services only.
- **Bootstrap-death handling (the otherwise-unowned failure mode):** for a watched auto-mode,
  non-degraded service whose bootstrap is dead, the loop kills the orphaned daemon process group
  (pgid from the last state file) and relaunches the bootstrap from the `meta.json` resurrection
  record (`daemon_cmd`, `graceful_timeout`, `respawn`). This counts toward the same crash-loop
  detector. Hold-mode services stay report-only here too (their lifecycle owns row 4 of the
  death matrix); unwatched services are reconciled at next `launch()`.
- **Degraded persistence and re-arm:** `degraded` persists on disk in `health.json` across health-
  loop restarts (reconcile-on-connect: the loop honors an existing `degraded` on startup, though
  the in-memory `CrashLoopDetector` window resets). Any **observed generation change** while
  degraded re-arms the service: degraded clears, counters reset. This is the concrete mechanism
  by which a manual `fleet restart` re-enables a degraded service.

## Provides Contracts

### `contract:svc.health.policy->X.package.release`
**Name**: Fleet health loop restart policy  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `X.package.release`  
**Verification**: test_assertion

**Signature**:
```
output: FleetHealthLoop restarts unhealthy auto services with grace and crash-loop protection, resurrects dead bootstraps from meta.json, and follows F14 for bootstrap backoff
input: X.package.release (Version 0.3.0, entry points, exports, sdist include, packaging test) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- restarts are CAS-guarded by generation
- degraded re-arms only on an observed generation change
**Side Effects**:
- writes health.json; issues FIFO commands; may relaunch bootstraps
**Fixtures**:
- **unhealthy-restarted**: input `{"probe": "unhealthy beyond grace", "respawn": "auto"}` -> expected `{"fifo_restart_sent": true, "generation_delta": 1}`
- **crash-loop-degraded**: input `{"restarts_in_600s": 3}` -> expected error `{"health.json.status": "degraded", "fifo_stop_sent": true, "error_kind": "state, not exception"}`

### `contract:svc.health.policy->svc.fleet.shutdown-health-agg`
**Name**: Fleet health loop restart policy  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `svc.fleet.shutdown-health-agg`  
**Verification**: test_assertion

**Signature**:
```
output: FleetHealthLoop restarts unhealthy auto services with grace and crash-loop protection, resurrects dead bootstraps from meta.json, and follows F14 for bootstrap backoff
input: svc.fleet.shutdown-health-agg (FleetManager ordered shutdown + emergency stop_all + health_all) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- restarts are CAS-guarded by generation
- degraded re-arms only on an observed generation change
**Side Effects**:
- writes health.json; issues FIFO commands; may relaunch bootstraps
**Fixtures**:
- **unhealthy-restarted**: input `{"probe": "unhealthy beyond grace", "respawn": "auto"}` -> expected `{"fifo_restart_sent": true, "generation_delta": 1}`
- **crash-loop-degraded**: input `{"restarts_in_600s": 3}` -> expected error `{"health.json.status": "degraded", "fifo_stop_sent": true, "error_kind": "state, not exception"}`

## Requires Contracts

### `contract:svc.health.core->svc.health.policy`
**Provider**: `svc.health.core` (FleetHealthLoop core + re-enumeration + single-watcher lock + health.json)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/fleet_health.py (core)`, `tests/test_fleet_health_core.py`

**Signature**:
```
output: per-tick HealthResult + observed generation + respawn mode per service
```
**Invariants you may rely on**:
- auto-mode only for restarts; hold-mode is report-only
- observed generation change re-arms a degraded service

### `contract:mech.handle.cas-api->svc.health.policy`
**Provider**: `mech.handle.cas-api` (BootstrapHandle CAS/generation API + wait_for_generation)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/bootstrap_handle.py`, `tests/test_bootstrap_handle.py (existing; update)`, `tests/test_bootstrap_handle_amend.py`

**Signature**:
```
output: BootstrapHandle.restart(expect_generation:int) and launch(daemon_cmd, respawn, env) for a run_dir
```
**Invariants you may rely on**:
- restart always CAS-guarded with the currently observed generation
- stale generation no-ops (no double restart / no TOCTOU with auto-respawn)
- bootstrap-death resurrection (watched auto-mode, non-degraded) relaunches from the resurrection record and counts toward the SAME crash-loop detector; hold-mode stays report-only
- crash-loop (crash_threshold in crash_window) -> degraded, auto-restart stops until manual restart
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.

## Semantic Conventions
Authoritative interpretations; do not substitute your own. Where a convention and a contract above disagree, the contract governs, and the disagreement is a defect: report `stuck` rather than resolving it yourself.

- **env-prefix**: All environment variables use the HEARTH_PHOENIX_ prefix (no TH), matching the existing quirk. New vars this cycle: HEARTH_PHOENIX_BOOTSTRAP_FIFO, HEARTH_PHOENIX_BOOTSTRAP_STATE, HEARTH_PHOENIX_FLEET_ROOT (CLI default root).
- **timeouts**: All timeouts/intervals are float seconds. Intervals/deadlines are measured with time.monotonic(); on-disk timestamps are wall-clock epoch floats (time.time()).
- **generation**: generation is int, +1 per daemon spawn, and a property of the SERVICE, not the bootstrap process: a (re)starting bootstrap reads any prior state.json and continues monotonically (first-ever spawn = 1); it never resets or goes backward for a service (a reset-to-1 after bootstrap resurrection would break every CAS guard and the proxy supersession rule). CAS guards compare equality. Invariant: restarts == generation - 1.
- **status-model**: Service status: running = bootstrap alive AND daemon alive AND not degraded; error = bootstrap alive AND daemon held-dead (unhandled crash) ONLY; degraded = health loop gave up (crash-loop); stopped = intentionally down -- state 'stopped' (bootstrap alive or not) OR no live bootstrap. An intentional stop or a mid-update() window is 'stopped', never 'error'. daemon_alive is always procid-checked (PID reuse never counts as alive). Amended (spec 5.2.2): bootstrap status backoff maps to fleet status error.
- **fifo-protocol**: FIFO commands are newline-delimited UTF-8 JSON, each line < 4096 bytes (POSIX PIPE_BUF); writers open write-only non-transactionally; unknown fields ignored; malformed/oversized lines discarded with a log.
- **atomic-files**: state/meta/health JSON files are always written atomically (temp file + os.rename in the same directory). Reader robustness: every reader treats a missing or unparseable file -- or a missing directory, including the fleet root itself -- as 'absent' plus a logged warning, never an exception that propagates. A corrupt hand-edited meta.json must not crash the watch loop or a status call.
- **run-dir-layout**: Per-service run dir (0700) holds: fifo (command channel), state.json (bootstrap-owned), meta.json (operator/launch-owned: group, priority, health spec, resurrection record), health.json (watch-loop-owned), owner.lock (policy-authority claim), bootstrap.log (bootstrap+daemon stdio). The fleet root additionally holds watch.lock (single-watcher claim). Every JSON file has exactly one writing component; the log is the deliberate exception, shared by bootstrap and daemon via an inherited append-mode fd.
- **meta-trust-boundary**: meta.json (including cmd-probe argv) is trusted input: it lives inside the 0700 fleet root and probes run with the watch loop's privileges. Nothing outside the fleet root's owner can define probes. meta.json is directly editable trusted input (no set-meta verb this cycle).
- **code-style**: AGENTS.md (Code style) is authoritative and rides into every work order: from __future__ import annotations, PEP 604 unions, docstrings on public APIs, stdlib-only, module-level logger = logging.getLogger(__name__), relative intra-package imports.
- **healthy-def**: 'healthy' is the probe's definition only (exit 0 / fresh mtime / procid-alive); the HealthStatus enum from health.py is the canonical vocabulary.
- **platform**: Linux is the supported target (subreaper, /proc jiffies); non-Linux behavior is best-effort, unchanged from existing code.
- **single-restart-authority**: Every process has exactly one restart-authority, and authorities form a chain, never siblings over the same process: bootstrap owns its daemon only in auto mode; in hold mode the attached Supervisor owns the daemon's restart decisions; a Supervisor running as a fleet service is owned by its own auto-mode bootstrap; the fleet/health layer owns command issuance only, never direct respawn.
- **reconcile-on-connect**: Every layer, on start, on reconnect, and on every poll tick, derives decisions from observed current state (state file + procid + generation), never from cached assumptions. Every mutating FIFO command that could act on the wrong incarnation carries a CAS guard (expect_generation).
- **state-schema-v030**: State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist. Only the bootstrap writes state.json.
- **health-vocabulary**: HealthStatus values healthy, degraded, unhealthy, crash_loop on the wire; the file heartbeat alone writes "ok" for healthy; parent-side parsers accept "ok" and "healthy" as healthy.
- **errors**: Invalid arguments raise ValueError; bootstrap and fleet operational failures raise BootstrapError; contract violations raise ContractViolationError. Error messages name the offending value.
- **signals**: Graceful stop is SIGTERM, then SIGKILL after the stated grace period; a requested shutdown exits with code 0.
- **ports**: Tests never assume port 9876 is free. Use tests/helpers.py free_port() where the port must be known in advance; use port 0 where the API binds and reports it.
- **no-stray-processes**: No test, example or command leaves a process running after it finishes, including on failure; the session leak guard enforces this.

## Testing Requirements
**Test artifact path(s)**: `tests/test_fleet_health_policy.py`, `tests/test_fleet_health_slow.py`, `tests/integration/test_bootstrap_resurrection.py` (allocated by the planner; write your tests here).

Tests are part of this task, not a follow-up. The task is not done until its tests pass, and every acceptance criterion and every spec rule in the Specification section has at least one direct test.

Test scope: assert over this task's own artifacts. Do not assert an exact manifest of a directory other tasks write into.

- Include the contract fixtures above in the test suite: they are the floor, not the ceiling.
- Beyond fixtures, test internal correctness: state transitions, side effects, sub-component interaction, and semantic alignment with the conventions above (for example that "healthy" and "ok" are read with the right polarity).
- Prefer tests that set up a realistic condition with exactly one provably correct outcome, so any deviation registers as a failure.
- Anything that spawns processes goes under `tests/integration/` and must clean up in a `finally` or fixture teardown, including on failure.

## Write Safety
- Edit existing files atomically where an interrupted write could leave them broken: write a temp file in the same directory, then rename over the original, in one tool call where possible.
- Existing tests outside your owned artifacts that your change breaks: report them in your result rather than editing files you do not own, unless the breakage is a direct, intended consequence of a spec rule above, in which case name each edited test in your report.

## Chunk Context
**Chunk**: `health` (F: fleet health loop)  
**Boundary contracts this chunk exposes**: `contract:svc.health.policy->X.package.release`, `contract:svc.health.core->svc.fleet.status-views`, `contract:svc.health.core->svc.fleet.shutdown-health-agg`, `contract:svc.health.policy->svc.fleet.shutdown-health-agg`, `contract:svc.health.core->svc.cli.subcommands-fleet`

**Cross-chunk stubs consumed**: none (validated mode; upstream tasks are complete before this one starts).

## Environment
- Work in the git worktree at `{WORKTREE}` (the executor substitutes the path). Do not touch other checkouts, and do not push.
- Python venv: `/home/claude/venv` (package installed editable with the `dev` extra; no `.venv` is tracked). Activate it or call `/home/claude/venv/bin/python`.
- Run tests from `{WORKTREE}`: `PYTHONPATH={WORKTREE} python -m pytest <paths>`; finish with the full suite `PYTHONPATH={WORKTREE} python -m pytest`.
- Optional `pisces` (s-expression features): add `/home/claude/pisces` to `PYTHONPATH` when present (`PYTHONPATH={WORKTREE}:/home/claude/pisces`); its tests skip without it.
- New tests get ports from `tests/helpers.py` `free_port()` (or bind port 0 where the API reports the bound port); never assume port 9876.
- Tests must not leave child processes running, including on failure; the session leak guard in `tests/conftest.py` fails the run if they do.
- Linux, Python 3.10+, standard library only for package code.

## How to report
**done**: a short summary of what changed; the list of files created or modified; the exact test command(s) run and their pass/fail/skip counts, for your own tests and for the full suite; any existing test you had to change, with the reason.

**stuck**: the blocker stated in one or two sentences (for example a contract that cannot be met, a convention that conflicts with a contract, an upstream artifact that does not behave as its contract says); what you tried, with the commands and their results; what decision or change would unblock you.

An independent verifier will re-run your tests and review your diff against this work order; self-graded results are labeled as such.
