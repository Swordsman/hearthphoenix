# Work Order: `svc.health.core`

> Generated from `fleet-integration-cycle` dag.json (spec commit `b39a342`). This file is the complete brief. You do not need the DAG, the design spec, or any other task.

## Task
**ID**: `svc.health.core`
**Name**: FleetHealthLoop core + re-enumeration + single-watcher lock + health.json
**Wave**: 2 | **Size**: L

Implement FleetHealthLoop composing FleetManager: blocking run() with stop() for tests; run() exits cleanly on SIGTERM/SIGINT (it deploys as a fleet service itself). Every tick RE-ENUMERATES services() and RE-READS each service's meta.json -- newly launched services get watched and meta edits take effect on the next tick, no loop restart needed. Per-service check with source precedence (1) programmatic register(name, check), (2) meta.json health spec, (3) default pid. interval=10.0 is a MINIMUM, not a guarantee: probes run sequentially, long probe timeouts stretch the tick (drift accepted; per-service concurrency out of scope). SINGLE-WATCHER RULE: claim watch.lock in the fleet ROOT via lockfile.py (procid-stamped, stale-claimable) -- a second loop on the same root refuses to start (two health-restart issuers would be dual command authority). Reads bootstrap state (respawn mode, generation, daemon liveness) robustly. Writes per-service health.json atomically {status, consecutive_failures, last_check, generation}; absence = not watched; missing/corrupt files read as absent + logged warning, never crash. Unit tests: precedence ordering; per-tick re-enumeration picks up a new service + meta edit; single-watcher lock refuses a second loop; SIGTERM/SIGINT clean exit; health.json round-trip; register overrides declarative; corrupt meta.json does not crash the loop.

**Scope note**: loop + re-enumeration + watch.lock + signal exit + precedence + health.json + tests

## Acceptance Criteria
- every tick re-enumerates services() and re-reads meta.json; new services watched + meta edits effective next tick, no restart (direct test)
- single-watcher: watch.lock in fleet root via lockfile.py; second loop refuses to start (direct test)
- run() exits cleanly on SIGTERM/SIGINT
- interval is a minimum (sequential probes, drift accepted); check-source precedence programmatic > declarative > default pid
- writes health.json atomically; absence = not watched; corrupt/missing files -> absent + logged warning, never crash
- reads respawn/generation/liveness from state each tick (reconcile-on-connect)

## Mode
`validated` -- contracts are statically validated, not stub-enforced. Nobody generates a stub for you: implement against the signatures below, and expect integration verification (not a stub harness) to catch a boundary mismatch. Honor the signatures exactly.

## Inputs
- spec 4.5 loop + re-enumeration + single-watcher watch.lock + clean signal exit + interval-as-minimum
- probes
- meta.json health spec (frozen)
- bootstrap state (frozen)
- lockfile.py (frozen)

## Expected Outputs
- FleetHealthLoop core + watch.lock

**Artifacts you own (write only these)**:
- hearthphoenix/fleet_health.py (core)
- tests/test_fleet_health_core.py

## Provides Contracts
These are what your work must satisfy. Downstream tasks are being built in parallel against exactly these signatures.

### `contract:svc.health.core->svc.health.policy`
**Name**: Policy decides on core results
**Type**: interface
**Scope**: internal | **Maturity**: provisional
**Consumer**: `svc.health.policy`
**Contract hash**: `9af28edf761cd561`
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
_No fixtures on this contract (internal/provisional). Derive your own cases from the invariants above and the acceptance criteria._

**Notes**: Internal to health chunk.

### `contract:svc.health.core->svc.fleet.status-views`
**Name**: Status views read health.json
**Type**: schema
**Scope**: boundary | **Maturity**: frozen
**Consumer**: `svc.fleet.status-views`
**Contract hash**: `af41287c9ea8f1df`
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
- **degraded-overrides-running**
  - given: `{'bootstrap_alive': True, 'daemon_alive': True, 'health_json': {'status': 'degraded'}}`
  - expect: `{'status_view': 'degraded'}`
  - note: happy path: degraded folds over an otherwise-running service
- **missing-health-json-not-degraded**
  - given: `{'bootstrap_alive': True, 'daemon_alive': True, 'health_json': None}`
  - expect **error**: `{'type': 'must-not-be-degraded', 'status_view': 'running', 'reason': 'absence of health.json means not-watched, must not be reported degraded'}`
  - note: error case: missing file is not a degraded signal

**Notes**: Boundary health->fleet. Frozen. Status model + health.json schema (spec 4.5, 6).

### `contract:svc.health.core->svc.fleet.shutdown-health-agg`
**Name**: health_all aggregates health.json
**Type**: schema
**Scope**: boundary | **Maturity**: frozen
**Consumer**: `svc.fleet.shutdown-health-agg`
**Contract hash**: `117a5ff6c7b0a997`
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
- **aggregate-two-services**
  - given: `{'svcA': {'status': 'healthy', 'generation': 2}, 'svcB': {'status': 'unhealthy', 'consecutive_failures': 1}}`
  - expect: `{'svcA': {'status': 'healthy'}, 'svcB': {'status': 'unhealthy'}}`
  - note: happy path: aggregate reflects each file
- **unwatched-service-not-fabricated**
  - given: `{'svcC': None}`
  - expect **error**: `{'type': 'no-fabrication', 'reason': 'svcC has no health.json; health_all must not report it as healthy'}`
  - note: error case: absence is not health

**Notes**: Boundary health->fleet. Frozen.

### `contract:svc.health.core->svc.cli.subcommands-fleet`
**Name**: CLI watch runs FleetHealthLoop in foreground
**Type**: interface
**Scope**: boundary | **Maturity**: frozen
**Consumer**: `svc.cli.subcommands-fleet`
**Contract hash**: `e6212267c87e07b0`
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
- **watch-default-interval**
  - given: `{'argv': ['fleet', 'watch']}`
  - expect: `{'loop': 'run', 'interval': 10.0}`
  - note: happy path: default policy values
- **watch-negative-interval**
  - given: `{'argv': ['fleet', 'watch', '--interval', '-5']}`
  - expect **error**: `{'type': 'usage-error', 'exit_code': 2, 'reason': 'interval must be a positive float'}`
  - note: error case: invalid interval rejected

**Notes**: Boundary health->cli. Frozen (spec 4.5, 4.6).

## Requires Contracts
Interfaces you consume. Do not redesign them; do not implement them.

### `contract:svc.health.probes->svc.health.core`
**Name**: Probes return HealthResult
**Type**: interface
**Scope**: internal | **Maturity**: provisional
**Provider**: `svc.health.probes`
**Status**: provisional, provider is upstream inside your own chunk -- its real implementation should exist before you start.

**Signature**:
```
output: probe(service) -> HealthResult for types pid|heartbeat-file|cmd
input: core loop invokes the selected probe each tick
```

**Invariants**:
- 'healthy' = probe definition only (exit 0 / fresh mtime / procid-alive)
- cmd probes receive HEARTH_PHOENIX_BOOTSTRAP_STATE in env

**Notes**: Internal to health chunk; HealthStatus enum from health.py is canonical.

### `contract:mech.lifecycle.lockfile->svc.health.core`
**Name**: watch.lock uses the shared lock helper
**Type**: interface
**Scope**: boundary | **Maturity**: frozen
**Provider**: `mech.lifecycle.lockfile`
**Status**: interface frozen -- build against the signature below. No executable stub exists (mode is `validated`, not `enforced`); the provider is being built in parallel.

**Signature**:
```
output: lockfile.claim(path, procid) -> ok | refuse-if-live-foreign-owner; stale (dead procid) claimable; procid-stamped, written atomically
input: FleetHealthLoop.run() claims watch.lock in the fleet ROOT via lockfile.claim; a second loop on the same root refuses to start
```

**Invariants**:
- single watcher per fleet root (two health-restart issuers = dual command authority)
- staleness is the release mechanism (a crashed watcher's lock is reclaimable); a corrupt/absent lock reads as claimable
- same helper implementation as owner.lock

**Notes**: Boundary lifecycle->health. Frozen. Single-watcher rule via shared lockfile.py (spec 4.5).

### `contract:mech.bootstrap.state-generation->svc.health.core`
**Name**: Health loop reads state for mode/generation/status
**Type**: schema
**Scope**: boundary | **Maturity**: frozen
**Provider**: `mech.bootstrap.state-generation`
**Status**: interface frozen -- build against the signature below. No executable stub exists (mode is `validated`, not `enforced`); the provider is being built in parallel.

**Signature**:
```
output: state file exposing respawn:'auto'|'hold', daemon.generation:int, status, daemon liveness (procid-checked)
input: FleetHealthLoop reads respawn (authority routing), generation (grace/re-arm), and daemon liveness (default pid probe)
```

**Invariants**:
- hold-mode services are report-only (loop writes health.json, never restarts)
- any observed generation change triggers grace window then re-arm of a degraded service
- daemon liveness is procid-checked

**Notes**: Boundary bootstrap->health. Frozen. Authority rule + reconcile-on-connect (spec 4.5, 2).

### `contract:svc.fleet.launch-meta-mutex->svc.health.core`
**Name**: Health loop reads declarative probe spec from meta.json
**Type**: schema
**Scope**: boundary | **Maturity**: frozen
**Provider**: `svc.fleet.launch-meta-mutex`
**Status**: interface frozen -- build against the signature below. No executable stub exists (mode is `validated`, not `enforced`); the provider is being built in parallel.

**Signature**:
```
output: meta.json = {group, priority, health: null|{type:'pid'}|{type:'heartbeat-file',path,max_age}|{type:'cmd',argv,timeout}, daemon_cmd, graceful_timeout, respawn, env} -- the last four are the resurrection record
input: FleetHealthLoop re-reads meta.json every tick: check-source precedence (1) programmatic register(name,check), (2) meta.json health spec, (3) default pid; the resurrection record drives bootstrap-death relaunch
```

**Invariants**:
- absent/null health spec -> default pid probe
- meta.json is re-read every tick (meta edits + new services take effect next tick)
- meta.json is trusted input (0700 root; probes run with loop privileges)
- timeouts/intervals are float seconds; cmd probe receives HEARTH_PHOENIX_BOOTSTRAP_STATE and cwd=service dir
- a corrupt/missing meta.json reads as absent + logged warning, never crashes the loop

**Notes**: Boundary fleet->health. Frozen. Probe types + precedence (spec 4.5).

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
When finished, write your completion report to `.cbtdag/work-orders/svc.health.core.result.md` containing:

- `STATUS: done` or `STATUS: stuck`
- What you built, file by file
- Test results (the actual pytest summary line)
- Anything in the contract that was ambiguous, contradictory, or unimplementable as written. This is high-value signal -- a contract fault is more likely than a worker fault, and saying so is not a failure report.

If you get stuck, say so early with the specific blocker. Do not invent an API to get unstuck: if a dependency does not expose what you need, report that instead. A reported blocker costs one message; a fabricated API that type-checks and passes its own tests can cost an entire subsystem.
