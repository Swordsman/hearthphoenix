# Work Order: `svc.fleet.launch-meta-mutex`

> Generated from `fleet-integration-cycle` dag.json (spec commit `272ff8d`). This file is the complete brief. You do not need the DAG, the design spec, or any other task.

## Task
**ID**: `svc.fleet.launch-meta-mutex`
**Name**: FleetManager launch mutex + meta.json + resurrection record
**Wave**: 1 | **Size**: M

Add the launch mutex (atomic os.mkdir on the service dir as the lock: EEXIST with a live bootstrap -> error; EEXIST with a dead bootstrap -> reconcile/cleanup path; unwatched services are also reconciled here at next launch()). launch() gains group:str|None=None, priority:int=0, respawn:str='auto', health:dict|None=None, and env:dict|None=None (explicit env DELTA applied over the launching process's environment). Writes meta.json atomically = {group, priority, health, daemon_cmd, graceful_timeout, respawn, env} -- the last four are the RESURRECTION RECORD (health-loop bootstrap-death relaunch, spec 4.5). Resurrection applies the resurrector's baseline env + the stored delta (baseline drift across resurrectors accepted within the 0700 trust domain). Docstring (= MCP tool description) notes that respawn='hold' without an attached policy owner is legal but INERT -- a crash stays held-dead until something attaches and decides. Service/run dirs 0700. Unit + integration tests: concurrent duplicate launches -> one wins, one errors (spec 5.7); meta.json full contents incl. resurrection record + env delta; respawn/env passthrough to BootstrapHandle.launch.

**Scope note**: mutex + meta + resurrection record + env delta + concurrency test

## Acceptance Criteria
- atomic-mkdir mutex: concurrent duplicate launches -> exactly one succeeds (spec 5.7)
- EEXIST with dead bootstrap reconciles/cleans up
- meta.json written atomically with group/priority/health + resurrection record {daemon_cmd, graceful_timeout, respawn, env}
- env delta applied over launcher baseline; respawn/env passthrough reaches BootstrapHandle.launch
- hold-without-owner inertness stated in launch docstring; dirs 0700

## Mode
`validated` -- contracts are statically validated, not stub-enforced. Nobody generates a stub for you: implement against the signatures below, and expect integration verification (not a stub harness) to catch a boundary mismatch. Honor the signatures exactly.

## Inputs
- spec 3.3 launch mutex
- spec 4.4 launch params + meta.json resurrection record + env delta + hold-inertness

## Expected Outputs
- launch mutex + meta.json (resurrection record) + env delta

**Artifacts you own (write only these)**:
- hearthphoenix/fleet.py (launch)
- tests/test_fleet_launch.py
- tests/integration/test_launch_mutex.py

## Provides Contracts
These are what your work must satisfy. Downstream tasks are being built in parallel against exactly these signatures.

### `contract:svc.fleet.launch-meta-mutex->svc.fleet.status-views`
**Name**: Status views read meta.json
**Type**: schema
**Scope**: internal | **Maturity**: provisional
**Consumer**: `svc.fleet.status-views`
**Contract hash**: `72d2e40f9d89f99b`
**Verification**: schema_validation

**Signature**:
```
output: meta.json = {group:str|null, priority:int, health:dict|null}
input: status_* views read meta.json for grouping/priority
```

**Invariants**:
- meta.json written atomically

**Side Effects**:
- none

**Fixtures**:
_No fixtures on this contract (internal/provisional). Derive your own cases from the invariants above and the acceptance criteria._

**Notes**: Internal to fleet chunk.

### `contract:svc.fleet.launch-meta-mutex->svc.fleet.shutdown-health-agg`
**Name**: Shutdown reads priority from meta.json
**Type**: schema
**Scope**: internal | **Maturity**: provisional
**Consumer**: `svc.fleet.shutdown-health-agg`
**Contract hash**: `8c0a7b58d0e4a2dc`
**Verification**: test_assertion

**Signature**:
```
output: meta.json.priority:int (default 0)
input: shutdown() orders services by ascending priority, then service name
```

**Invariants**:
- ascending priority: 0 stops first; higher = more foundational = stops last
- within a tier, deterministic by service name

**Side Effects**:
- none

**Fixtures**:
_No fixtures on this contract (internal/provisional). Derive your own cases from the invariants above and the acceptance criteria._

**Notes**: Internal to fleet chunk.

### `contract:svc.fleet.launch-meta-mutex->svc.health.core`
**Name**: Health loop reads declarative probe spec from meta.json
**Type**: schema
**Scope**: boundary | **Maturity**: frozen
**Consumer**: `svc.health.core`
**Contract hash**: `72b3d43ffe6cbc23`
**Verification**: schema_validation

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

**Side Effects**:
- none (read-only)

**Fixtures**:
- **heartbeat-spec-parsed**
  - given: `{'health': {'type': 'heartbeat-file', 'path': '/run/svc/hb', 'max_age': 30.0}}`
  - expect: `{'probe': 'heartbeat-file', 'healthy_if': 'mtime within 30.0s'}`
  - note: happy path: declarative probe parsed
- **unknown-probe-type-rejected**
  - given: `{'health': {'type': 'tcp-connect', 'port': 8080}}`
  - expect **error**: `{'type': 'ValueError', 'reason': "unknown probe type 'tcp-connect'; only pid|heartbeat-file|cmd are supported this cycle"}`
  - note: error case: probe types are a closed set

**Notes**: Boundary fleet->health. Frozen. Probe types + precedence (spec 4.5).

### `contract:svc.fleet.launch-meta-mutex->svc.cli.subcommands-fleet`
**Name**: CLI fleet launch delegates to FleetManager.launch
**Type**: interface
**Scope**: boundary | **Maturity**: frozen
**Consumer**: `svc.cli.subcommands-fleet`
**Contract hash**: `533874ae119ae1b4`
**Verification**: test_assertion

**Signature**:
```
output: FleetManager.launch(name, daemon_cmd, group=None, priority=0, respawn='auto', health=None) -> service; atomic-mkdir mutex
input: hearthphoenix fleet launch --group --priority --respawn --health-json ...; and bootstrap sugar (hearthphoenix bootstrap NAME --root DIR --respawn M -- CMD) mapping to launch
```

**Invariants**:
- launch mutex: EEXIST with live bootstrap -> error; EEXIST with dead bootstrap -> reconcile/cleanup
- service/run dirs created 0700
- explicit --root wins over HEARTH_PHOENIX_FLEET_ROOT

**Side Effects**:
- creates service directory
- spawns bootstrap

**Fixtures**:
- **launch-with-group-priority**
  - given: `{'argv': ['fleet', 'launch', 'svcA', '--group', 'web', '--priority', '10', '--respawn', 'hold', '--', 'sleep', '1']}`
  - expect: `{'launched': 'svcA', 'meta': {'group': 'web', 'priority': 10, 'health': None}, 'respawn': 'hold'}`
  - note: happy path: flags flow into launch + meta.json
- **duplicate-launch-errors**
  - given: `{'argv': ['fleet', 'launch', 'svcA', '--', 'sleep', '1'], 'existing_live_bootstrap': True}`
  - expect **error**: `{'type': 'operational-failure', 'exit_code': 1, 'reason': 'launch mutex: service dir exists with a live bootstrap'}`
  - note: error case: launch mutex rejects duplicate

**Notes**: Boundary fleet->cli. Frozen. CLI surface owns argparse; delegates to FleetManager (spec 4.6, 3.3).

## Requires Contracts
Interfaces you consume. Do not redesign them; do not implement them.

_This task has no upstream dependencies._

## Semantic Conventions
Authoritative interpretations for this project. Do not guess or substitute your own -- a component can be individually correct and still be mutually anti-symmetric with its neighbours if it invents a convention.

- **env-prefix**: All environment variables use the HEARTH_PHOENIX_ prefix (no TH), matching the existing quirk. New vars this cycle: HEARTH_PHOENIX_BOOTSTRAP_FIFO, HEARTH_PHOENIX_BOOTSTRAP_STATE, HEARTH_PHOENIX_FLEET_ROOT (CLI default root).
- **dir-perms**: run/service directories are created 0700; FIFO write access is daemon control, so directories must not be group/world writable.
- **timeouts**: All timeouts/intervals are float seconds. Intervals/deadlines are measured with time.monotonic(); on-disk timestamps are wall-clock epoch floats (time.time()).
- **priority**: priority is int, default 0. Shutdown order is ascending (0 stops first); higher priority = more foundational = stops last. Start order (future) would be the reverse. Group is a label only -- it filters and reports; it never affects ordering this cycle (priority does).
- **status-model**: Service status: running = bootstrap alive AND daemon alive AND not degraded; error = bootstrap alive AND daemon held-dead (unhandled crash) ONLY; degraded = health loop gave up (crash-loop); stopped = intentionally down -- state 'stopped' (bootstrap alive or not) OR no live bootstrap. An intentional stop or a mid-update() window is 'stopped', never 'error'. daemon_alive is always procid-checked (PID reuse never counts as alive).
- **atomic-files**: state/meta/health JSON files are always written atomically (temp file + os.rename in the same directory). Reader robustness: every reader treats a missing or unparseable file -- or a missing directory, including the fleet root itself -- as 'absent' plus a logged warning, never an exception that propagates. A corrupt hand-edited meta.json must not crash the watch loop or a status call.
- **run-dir-layout**: Per-service run dir (0700) holds: fifo (command channel), state.json (bootstrap-owned), meta.json (operator/launch-owned: group, priority, health spec, resurrection record), health.json (watch-loop-owned), owner.lock (policy-authority claim), bootstrap.log (bootstrap+daemon stdio). The fleet root additionally holds watch.lock (single-watcher claim). Every JSON file has exactly one writing component; the log is the deliberate exception, shared by bootstrap and daemon via an inherited append-mode fd.
- **meta-trust-boundary**: meta.json (including cmd-probe argv) is trusted input: it lives inside the 0700 fleet root and probes run with the watch loop's privileges. Nothing outside the fleet root's owner can define probes. meta.json is directly editable trusted input (no set-meta verb this cycle).
- **code-style**: AGENTS.md (Code style) is authoritative and rides into every work order: from __future__ import annotations, PEP 604 unions, docstrings on public APIs, stdlib-only, module-level logger = logging.getLogger(__name__), relative intra-package imports.
- **platform**: Linux is the supported target (subreaper, /proc jiffies); non-Linux behavior is best-effort, unchanged from existing code.

## Testing Requirements
Tests are part of this task, not a follow-up. The task is not done until its tests pass.

- Include every fixture above in the test suite -- they are the floor, not the ceiling.
- Beyond fixtures, write unit tests for internal correctness: state transitions, side effects, and semantic alignment with the conventions.
- Prefer tests that set up a realistic condition with exactly one provably correct outcome, so any deviation registers as a failure. Avoid tests that check only whether one specific thing went wrong one specific way.
- Run the suite with `python3 -m pytest` (the checked-in `.venv` has no pytest installed).
- `pisces` is an OPTIONAL dependency, installed editable from a sibling checkout at `../pisces`. Its git checkout state is therefore runtime state: a stale sibling produces ImportErrors that read like code bugs. If an optional-dependency import fails, verify the dependency's checkout is current (`git fetch && git status`) before concluding the calling code is wrong.

## Chunk Context
**Chunk**: `fleet` -- FleetManager extensions (fleet.py)
**Readiness gate**: boundary contracts frozen; launch-meta-mutex precedes status/shutdown internally

**Boundary contracts this chunk exposes to the rest of the build**:
- contract:svc.fleet.launch-meta-mutex->svc.health.core
- contract:svc.health.core->svc.fleet.status-views
- contract:svc.health.core->svc.fleet.shutdown-health-agg
- contract:mech.bootstrap.state-generation->svc.fleet.status-views
- contract:svc.fleet.status-views->svc.herd.method-schemas
- contract:svc.fleet.shutdown-health-agg->svc.herd.method-schemas
- contract:svc.fleet.launch-meta-mutex->svc.cli.subcommands-fleet
- contract:svc.fleet.status-views->svc.cli.subcommands-fleet
- contract:svc.fleet.shutdown-health-agg->svc.cli.subcommands-fleet

A chunk-internal failure stays inside the chunk. A boundary-contract failure propagates to every consumer, so boundary signatures are the part to be most literal about.

## Reporting
When finished, write your completion report to `.cbtdag/work-orders/svc.fleet.launch-meta-mutex.result.md` containing:

- `STATUS: done` or `STATUS: stuck`
- What you built, file by file
- Test results (the actual pytest summary line)
- Anything in the contract that was ambiguous, contradictory, or unimplementable as written. This is high-value signal -- a contract fault is more likely than a worker fault, and saying so is not a failure report.

If you get stuck, say so early with the specific blocker. Do not invent an API to get unstuck: if a dependency does not expose what you need, report that instead. A reported blocker costs one message; a fabricated API that type-checks and passes its own tests can cost an entire subsystem.
