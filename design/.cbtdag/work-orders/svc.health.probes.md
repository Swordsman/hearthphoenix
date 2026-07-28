# Work Order: `svc.health.probes`

> Generated from `fleet-integration-cycle` dag.json (spec commit `b39a342`). This file is the complete brief. You do not need the DAG, the design spec, or any other task.

## Task
**ID**: `svc.health.probes`
**Name**: Declarative + programmatic health probes
**Wave**: 1 | **Size**: M

Implement the probe set returning hearthphoenix.health.HealthResult: {type:'pid'} (healthy iff daemon_alive() procid-checked, the default), {type:'heartbeat-file', path, max_age} (healthy iff file mtime within max_age seconds), {type:'cmd', argv, timeout} (healthy iff command exits 0 within timeout; env includes HEARTH_PHOENIX_BOOTSTRAP_STATE; cwd = the service dir). meta.json/cmd argv is trusted input (0700 fleet root; probes run with the loop's privileges). Unknown probe types rejected. Unit tests: each probe type happy + unhealthy; cmd env injection + cwd = service dir; unknown type ValueError.

**Scope note**: three probe types + cwd + tests

## Acceptance Criteria
- pid/heartbeat-file/cmd probes return correct HealthResult
- 'healthy' = probe definition only (exit 0 / fresh mtime / procid-alive)
- cmd probe receives HEARTH_PHOENIX_BOOTSTRAP_STATE and runs with cwd = service dir (direct test)
- unknown probe type rejected

## Mode
`validated` -- contracts are statically validated, not stub-enforced. Nobody generates a stub for you: implement against the signatures below, and expect integration verification (not a stub harness) to catch a boundary mismatch. Honor the signatures exactly.

## Inputs
- spec 4.5 probe types (cwd=service dir) + meta trust boundary
- health.py HealthCheck/HealthResult/HealthStatus

## Expected Outputs
- probe implementations

**Artifacts you own (write only these)**:
- hearthphoenix/fleet_health.py (probes)
- tests/test_health_probes.py

## Provides Contracts
These are what your work must satisfy. Downstream tasks are being built in parallel against exactly these signatures.

### `contract:svc.health.probes->svc.health.core`
**Name**: Probes return HealthResult
**Type**: interface
**Scope**: internal | **Maturity**: provisional
**Consumer**: `svc.health.core`
**Contract hash**: `83c035fd67735216`
**Verification**: type_check

**Signature**:
```
output: probe(service) -> HealthResult for types pid|heartbeat-file|cmd
input: core loop invokes the selected probe each tick
```

**Invariants**:
- 'healthy' = probe definition only (exit 0 / fresh mtime / procid-alive)
- cmd probes receive HEARTH_PHOENIX_BOOTSTRAP_STATE in env

**Side Effects**:
- cmd probe spawns subprocess

**Fixtures**:
_No fixtures on this contract (internal/provisional). Derive your own cases from the invariants above and the acceptance criteria._

**Notes**: Internal to health chunk; HealthStatus enum from health.py is canonical.

## Requires Contracts
Interfaces you consume. Do not redesign them; do not implement them.

_This task has no upstream dependencies._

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
When finished, write your completion report to `.cbtdag/work-orders/svc.health.probes.result.md` containing:

- `STATUS: done` or `STATUS: stuck`
- What you built, file by file
- Test results (the actual pytest summary line)
- Anything in the contract that was ambiguous, contradictory, or unimplementable as written. This is high-value signal -- a contract fault is more likely than a worker fault, and saying so is not a failure report.

If you get stuck, say so early with the specific blocker. Do not invent an API to get unstuck: if a dependency does not expose what you need, report that instead. A reported blocker costs one message; a fabricated API that type-checks and passes its own tests can cost an entire subsystem.
