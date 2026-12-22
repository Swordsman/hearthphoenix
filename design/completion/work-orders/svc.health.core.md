# Work Order: svc.health.core

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `af41287c9ea8f1df` for `contract:svc.health.core->svc.fleet.status-views`
- `117a5ff6c7b0a997` for `contract:svc.health.core->svc.fleet.shutdown-health-agg`
- `f85f1bca86f3dd83` for `contract:svc.health.core->svc.health.policy`
- `e6212267c87e07b0` for `contract:svc.health.core->svc.cli.subcommands-fleet`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `svc.health.core`  
**Name**: FleetHealthLoop core + re-enumeration + single-watcher lock + health.json  
**Wave**: 8 | **Size**: L | **Chunk**: `health`

**Description**: Implement FleetHealthLoop composing FleetManager: blocking run() with stop() for tests; run() exits cleanly on SIGTERM/SIGINT (it deploys as a fleet service itself). Every tick RE-ENUMERATES services() and RE-READS each service's meta.json -- newly launched services get watched and meta edits take effect on the next tick, no loop restart needed. Per-service check with source precedence (1) programmatic register(name, check), (2) meta.json health spec, (3) default pid. interval=10.0 is a MINIMUM, not a guarantee: probes run sequentially, long probe timeouts stretch the tick (drift accepted; per-service concurrency out of scope). SINGLE-WATCHER RULE: claim watch.lock in the fleet ROOT via lockfile.py (procid-stamped, stale-claimable) -- a second loop on the same root refuses to start (two health-restart issuers would be dual command authority). Reads bootstrap state (respawn mode, generation, daemon liveness) robustly. Writes per-service health.json atomically {status, consecutive_failures, last_check, generation}; absence = not watched; missing/corrupt files read as absent + logged warning, never crash. Unit tests: precedence ordering; per-tick re-enumeration picks up a new service + meta edit; single-watcher lock refuses a second loop; SIGTERM/SIGINT clean exit; health.json round-trip; register overrides declarative; corrupt meta.json does not crash the loop. Amended for this cycle by spec_v1.0.0 sections 5.2.1, 5.2.14 (included below; they win on conflict).

This task is reused from the earlier fleet-integration plan (same id). Its original description and acceptance criteria are kept; the amendments in the Specification section below were added for this cycle and win wherever they conflict with older wording (for example the old state schema without `backoff`, or FIFO `stop` exiting the bootstrap).

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. every tick re-enumerates services() and re-reads meta.json; new services watched + meta edits effective next tick, no restart (direct test)
2. single-watcher: watch.lock in fleet root via lockfile.py; second loop refuses to start (direct test)
3. run() exits cleanly on SIGTERM/SIGINT
4. interval is a minimum (sequential probes, drift accepted); check-source precedence programmatic > declarative > default pid
5. writes health.json atomically; absence = not watched; corrupt/missing files -> absent + logged warning, never crash
6. reads respawn/generation/liveness from state each tick (reconcile-on-connect)
7. Reads the F0 state schema; watch.lock uses the token lock helper with a per-FleetHealthLoop token (F13).

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `hearthphoenix/fleet.py`

**Artifacts you own (write only these)**:
- `hearthphoenix/fleet_health.py (core)`
- `tests/test_fleet_health_core.py`

A parenthetical after a path says which part of a shared file is yours; earlier tasks on the same file have finished before you start and later ones start after you finish, so keep their parts working. Do not edit `hearthphoenix/__init__.py` (the packaging task owns the final export pass) unless it is listed above.

Read several files in one shell call (for example `cat a b c` or `sed -n` ranges), not one tool call per file.

## Specification
Verbatim from `design/completion/spec_v1.0.0.md` (normative for this cycle).

### 5.1 Scope

Everything in the fleet spec §§2 to 4.9, its testing strategy §5 (15 numbered scenarios plus the blanket rule), its conventions §6, and its out-of-scope list §7, as amended by §5.2.

#### 5.2.1 F0 Stop, exit and the consolidated state schema

Resolves cold-read 1, 8, 10. Two distinct operations exist:
  - FIFO `stop` takes the daemon down and keeps the bootstrap alive (status `stopped`), exactly as the fleet command × state matrix says. A later `spawn` or `restart` starts the daemon again.
  - FIFO `exit` (new command; also triggered by SIGTERM/SIGINT to the bootstrap, fleet §4.1) group-kills the daemon if it runs, writes status `stopped`, and exits the bootstrap with code 0. `exit` honors `expect_generation` like the other commands.

  API mapping: `BootstrapHandle.stop(expect_generation=None, wait=True, timeout=15.0)` sends `stop` and, when waiting, returns once the state file shows status `stopped`. New `BootstrapHandle.shutdown(wait=True, timeout=15.0)` sends `exit` and, when waiting, returns once the bootstrap process is gone (`bootstrap_alive()` false). Both raise `BootstrapError` on timeout for launched and attached handles alike, never `subprocess.TimeoutExpired`. `FleetManager.stop(name, keep_bootstrap: bool = False)` uses `shutdown` by default and `stop` when `keep_bootstrap` is true. `FleetManager.stop_all()` (emergency, unordered) and `FleetManager.shutdown()` (ordered, F11) use `shutdown`. `FleetManager.restart(name)` on a service whose bootstrap is dead resurrects it from the `meta.json` resurrection record (the same code path the health loop uses), so stop then restart works. `BootstrapProcessProxy.terminate()/kill()` use FIFO `stop` (the bootstrap must survive for the next `spawn`).

  `state.json` schema for v0.3.0 (written only by the bootstrap, atomically; this replaces fleet §4.1's schema block and the current code's keys):

  | Field | Type | Meaning |
  |---|---|---|
  | `bootstrap_pid` | int | pid of the bootstrap |
  | `status` | `"running"`, `"held-dead"`, `"stopped"`, `"backoff"` | daemon status |
  | `daemon` | object or null | `{"pid": int, "pgid": int, "start_jiffies": int or null, "generation": int}` of the current or last incarnation; null only before the first spawn |
  | `generation` | int | same as `daemon.generation`; 0 before the first spawn (duplicated at top level for cheap reads) |
  | `respawn` | `"auto"` or `"hold"` | respawn policy |
  | `restarts` | int | always `generation - 1` once generation is at least 1, else 0 |
  | `argv` | list of strings | the stored daemon argv (F2) |
  | `config_hash` | string or null | opaque tag given at launch (F12) |
  | `reaped` | list of ints | most recent 100 reaped pids |
  | `last_exit` | object or null | `{"code": int or null, "signal": int or null, "at": float, "generation": int}` of the most recent daemon death, any mode, any cause |
  | `held_exit` | object or null | equals `last_exit` while status is `held-dead`, else null |
  | `respawn_at` | float or null | epoch time of the scheduled respawn while status is `backoff`, else null |
  | `launch_env_hash` | string | sha256 hex of the sorted launch environment as JSON (fleet §4.3 env-fixity record, for diagnostics only; adoption compares `config_hash`, F12) |

  Removed versus the current code: `daemon_pid`, `daemon_start` (moved into `daemon`), `spawned` (F2), `stopping`. Readers (`BootstrapHandle`, `FleetManager`, the proxy, the health loop) are updated in the same change; no back-compat shim (no external consumers).

#### 5.2.14 F13 Owner-lock token

Resolves cold-read 11. `owner.lock` holds `{"pid", "start_jiffies", "token"}` where `token` is a uuid4 hex generated per `BootstrapLifecycle` instance. A claim is refused when the recorded procid is alive and the token differs, even inside one process; it succeeds when the procid is dead (stale) or the token matches (re-claim by the same instance). `watch.lock` uses the same helper with a per-`FleetHealthLoop` token.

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

### `contract:svc.health.core->svc.fleet.status-views`
**Name**: Status views read health.json  
**Type**: schema | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `svc.fleet.status-views`  
**Verification**: schema_validation

**Signature**:
```
output: per-service health.json (atomic) = {status:'healthy'|'unhealthy'|'degraded', consecutive_failures:int, last_check:float, generation:int}; absence = not watched
input: status_running/stopped/error/degraded compute the service status model, folding in health.json (degraded overrides running)
```
**Invariants**:
- status model: running = bootstrap alive AND daemon alive AND not degraded; error = bootstrap alive AND daemon dead/held; degraded = health loop gave up; stopped = no live bootstrap
- health.json absent => service treated as not-watched, not degraded
**Side Effects**:
- none (read-only)
**Fixtures**:
- **degraded-overrides-running**: input `{"bootstrap_alive": true, "daemon_alive": true, "health_json": {"status": "degraded"}}` -> expected `{"status_view": "degraded"}`
- **missing-health-json-not-degraded**: input `{"bootstrap_alive": true, "daemon_alive": true, "health_json": null}` -> expected error `{"type": "must-not-be-degraded", "status_view": "running", "reason": "absence of health.json means not-watched, must not be reported degraded"}`

### `contract:svc.health.core->svc.fleet.shutdown-health-agg`
**Name**: health_all aggregates health.json  
**Type**: schema | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `svc.fleet.shutdown-health-agg`  
**Verification**: schema_validation

**Signature**:
```
output: per-service health.json (schema as above)
input: health_all() reads each service's health.json and returns the aggregate latest results keyed by service name
```
**Invariants**:
- services without health.json are reported as not-watched (omitted or null), never fabricated healthy
**Side Effects**:
- none (read-only)
**Fixtures**:
- **aggregate-two-services**: input `{"svcA": {"status": "healthy", "generation": 2}, "svcB": {"status": "unhealthy", "consecutive_failures": 1}}` -> expected `{"svcA": {"status": "healthy"}, "svcB": {"status": "unhealthy"}}`
- **unwatched-service-not-fabricated**: input `{"svcC": null}` -> expected error `{"type": "no-fabrication", "reason": "svcC has no health.json; health_all must not report it as healthy"}`

### `contract:svc.health.core->svc.health.policy`
**Name**: Policy decides on core results  
**Type**: interface | **Scope**: internal | **Maturity**: provisional | **Consumer**: `svc.health.policy`  
**Verification**: test_assertion

**Signature**:
```
output: per-tick HealthResult + observed generation + respawn mode per service
input: policy counts consecutive failures, applies threshold/grace/crash-loop, issues CAS restart or marks degraded, writes health.json
```
**Invariants**:
- auto-mode only for restarts; hold-mode is report-only
- observed generation change re-arms a degraded service
**Side Effects**:
- writes health.json
- may issue FIFO restart
**Fixtures**:
- **degraded-overrides-running** (auto-generated): input `{"bootstrap_alive": true, "daemon_alive": true, "health_json": {"status": "degraded"}}` -> expected `{"status_view": "degraded"}`
- **missing-health-json-not-degraded** (auto-generated): input `{"bootstrap_alive": true, "daemon_alive": true, "health_json": null}` -> expected error `{"type": "must-not-be-degraded", "status_view": "running", "reason": "absence of health.json means not-watched, must not be reported degraded"}`

### `contract:svc.health.core->svc.cli.subcommands-fleet`
**Name**: CLI watch runs FleetHealthLoop in foreground  
**Type**: interface | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `svc.cli.subcommands-fleet`  
**Verification**: test_assertion

**Signature**:
```
output: FleetHealthLoop(fleet, interval=10.0, unhealthy_threshold=3, grace=30.0, crash_threshold=3, crash_window=600.0) with run()/stop()
input: hearthphoenix fleet watch [--interval N] constructs and run()s the loop in the foreground
```
**Invariants**:
- intervals are float seconds
- stop() cleanly ends run() (test seam)
**Side Effects**:
- blocking loop; writes health.json; may restart auto-mode services
**Fixtures**:
- **watch-default-interval**: input `{"argv": ["fleet", "watch"]}` -> expected `{"loop": "run", "interval": 10.0}`
- **watch-negative-interval**: input `{"argv": ["fleet", "watch", "--interval", "-5"]}` -> expected error `{"type": "usage-error", "exit_code": 2, "reason": "interval must be a positive float"}`

## Requires Contracts

### `contract:svc.health.probes->svc.health.core`
**Provider**: `svc.health.probes` (Declarative + programmatic health probes)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/fleet_health.py (probes)`, `tests/test_health_probes.py`

**Signature**:
```
output: probe(service) -> HealthResult for types pid|heartbeat-file|cmd
```
**Invariants you may rely on**:
- 'healthy' = probe definition only (exit 0 / fresh mtime / procid-alive)
- cmd probes receive HEARTH_PHOENIX_BOOTSTRAP_STATE in env

### `contract:svc.fleet.launch-meta-mutex->svc.health.core`
**Provider**: `svc.fleet.launch-meta-mutex` (FleetManager launch mutex + meta.json + resurrection record)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/fleet.py (launch)`, `tests/test_fleet_launch.py`, `tests/integration/test_launch_mutex.py`

**Signature**:
```
output: meta.json = {group, priority, health: null|{type:'pid'}|{type:'heartbeat-file',path,max_age}|{type:'cmd',argv,timeout}, daemon_cmd, graceful_timeout, respawn, env} -- the last four are the resurrection record
```
**Invariants you may rely on**:
- absent/null health spec -> default pid probe
- meta.json is re-read every tick (meta edits + new services take effect next tick)
- meta.json is trusted input (0700 root; probes run with loop privileges)
- timeouts/intervals are float seconds; cmd probe receives HEARTH_PHOENIX_BOOTSTRAP_STATE and cwd=service dir
- a corrupt/missing meta.json reads as absent + logged warning, never crashes the loop

### `contract:mech.bootstrap.state-generation->svc.health.core`
**Provider**: `mech.bootstrap.state-generation` (Bootstrap state-file schema + service-scoped generation)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/bootstrap.py (state layer)`, `tests/test_bootstrap.py (existing; update for new schema)`, `tests/test_bootstrap_state.py`

**Signature**:
```
output: state file exposing respawn:'auto'|'hold', daemon.generation:int, status, daemon liveness (procid-checked)
```
**Invariants you may rely on**:
- hold-mode services are report-only (loop writes health.json, never restarts)
- any observed generation change triggers grace window then re-arm of a degraded service
- daemon liveness is procid-checked
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.

### `contract:mech.lifecycle.lockfile->svc.health.core`
**Provider**: `mech.lifecycle.lockfile` (Shared procid-stamped lock helper (lockfile.py))  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/lockfile.py`, `tests/test_lockfile.py`

**Signature**:
```
output: lockfile.claim(path, procid) -> ok | refuse-if-live-foreign-owner; stale (dead procid) claimable; procid-stamped, written atomically
```
**Invariants you may rely on**:
- single watcher per fleet root (two health-restart issuers = dual command authority)
- staleness is the release mechanism (a crashed watcher's lock is reclaimable); a corrupt/absent lock reads as claimable
- same helper implementation as owner.lock
- Lock records carry a token; a live procid with a different token refuses the claim (F13).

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
**Test artifact path(s)**: `tests/test_fleet_health_core.py` (allocated by the planner; write your tests here).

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
