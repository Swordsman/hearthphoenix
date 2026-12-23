# Work Order: svc.fleet.status-views

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `1d5e29c0c2b07bfa` for `contract:svc.fleet.status-views->svc.fleet.shutdown-health-agg`
- `5761a8299e199d17` for `contract:svc.fleet.status-views->svc.cli.subcommands-fleet`
- `d083f19cd66aa347` for `contract:svc.fleet.status-views->svc.herd.method-schemas`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `svc.fleet.status-views`  
**Name**: FleetManager unified status payload + status_* filtered views  
**Wave**: 9 | **Size**: M | **Chunk**: `fleet`

**Description**: Unify status(name) to return the existing fields PLUS generation, respawn, group, priority, health (contents of health.json or null), and the computed status string per the spec 6 status model. status_all() and every status_running()/status_stopped()/status_error()/status_degraded() filter view return this SAME shape -- filters filter, they never reshape. Status model (spec 6 fix): running = bootstrap alive AND daemon alive AND not degraded; error = bootstrap alive AND daemon held-dead (unhandled crash) ONLY; degraded = health.json degraded; stopped = intentionally down (state 'stopped', bootstrap alive or not) OR no live bootstrap -- a mid-update() window or intentional stop is 'stopped', never 'error'. daemon_alive always procid-checked. Reads the new bootstrap state schema and per-service health.json robustly (missing/corrupt -> absent + logged warning, never crash). Unit tests: unified payload shape identical across status_all and all filters (filters never reshape); each classification incl. held-dead=error, stopped-vs-error boundary (intentional stop / mid-update = stopped), procid-reuse-not-alive, degraded-overrides-running, missing-health-json-not-degraded, corrupt-file-does-not-crash. Amended for this cycle by spec_v1.0.0 sections 5.2.1, 5.2.2 (included below; they win on conflict).

This task is reused from the earlier fleet-integration plan (same id). Its original description and acceptance criteria are kept; the amendments in the Specification section below were added for this cycle and win wherever they conflict with older wording (for example the old state schema without `backoff`, or FIFO `stop` exiting the bootstrap).

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. status(name)/status_all()/all filter views return the same unified payload shape (generation, respawn, group, priority, health, computed status); filters never reshape (direct test)
2. status model exactly per spec 6: error = held-dead ONLY; intentional stop or mid-update() = stopped, never error (direct test for the boundary)
3. daemon_alive procid-checked (PID reuse != alive); degraded overrides running; missing health.json != degraded
4. corrupt/missing state or health file -> absent + logged warning, never crash
5. Reads the F0 state schema; status backoff maps to fleet status error.

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `hearthphoenix/fleet.py`

**Artifacts you own (write only these)**:
- `hearthphoenix/fleet.py (status views)`
- `tests/test_fleet_status.py`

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

#### 5.2.2 F1 Auto-respawn backoff

Fixes R2; resolves cold-read 5, 6. Only an unrequested daemon death counts: a death reaped while status is `running` and no commanded cycle (`restart`, `stop`, `exit`, or a CAS-guarded command from the daemon itself) is in progress. Commanded cycles respawn immediately and leave the counter unchanged. For an unrequested death in `auto` mode: the bootstrap group-kills the dead daemon's process group (fleet §3.1), then schedules the respawn after `delay = min(0.5 * 2**k, 30.0)` seconds, where `k` is the number of consecutive quick deaths including this one (a quick death means the daemon lived less than 10.0 s by `time.monotonic()`); a death that is not quick sets `k = 0`, so its delay is 0.5 s. While waiting, the bootstrap keeps serving FIFO commands and signals (the wait is the `select` timeout, never `sleep`), and the state file shows status `backoff` with `respawn_at` set. During backoff, `restart` and `spawn` spawn at once and cancel the wait; `stop` cancels the wait and records `stopped`; `exit` cancels and exits. An `execvp` failure (child exits 127) is an unrequested quick death like any other. The fleet status model (fleet §6) maps `backoff` to `error`.

### Fleet spec excerpts
Verbatim from `design/fleet-integration-cycle-design.md` (normative except where the spec_v1.0.0 5.2 amendments above change it; the amendments win).

##### 4.0 Run-dir layout (one picture for all builders)

Per-service run dir (0700): `fifo` (command channel), `state.json` (bootstrap-owned),
`meta.json` (operator/launch-owned: group, priority, health spec), `health.json`
(watch-loop-owned), `owner.lock` (policy-authority claim), `bootstrap.log` (bootstrap+daemon
stdio). Fleet root additionally holds `watch.lock` (single-watcher claim). Every JSON file has
exactly one writing component; the log is the deliberate exception, shared by bootstrap and
daemon via inherited append-mode fd.

##### 4.4 FleetManager (`fleet.py`)

- Launch mutex (§3.3).
- `launch()` gains `group: str | None = None`, `priority: int = 0`, `respawn: str = "auto"`,
  `health: dict | None = None` (declarative probe spec, §4.5), and `env: dict | None = None`
  (explicit env **delta** applied over the launching process's environment); writes `meta.json`
  in the service dir: `{"group": ..., "priority": ..., "health": ..., "daemon_cmd": [...],
  "graceful_timeout": ..., "respawn": ..., "env": ...}` — the last four are the **resurrection
  record** (see bootstrap-death handling, §4.5). Resurrection applies the resurrector's baseline
  env + the stored delta; without the stored delta, resurrection would silently drop custom env
  (baseline drift across resurrectors is accepted within the 0700 trust domain). The docstring notes that `respawn="hold"` without an
  attached policy owner (Supervisor) is legal but inert — a crash stays `held-dead` until
  something attaches and decides.
- New public methods (auto-exposed as MCP herd tools via `mcp_schema.generate_tools`):
  - `status_running()`, `status_stopped()`, `status_error()`, `status_degraded()` — filtered
    `status_all()` views per the status model (§6 conventions).
  - `shutdown(timeout=15.0)` — ordered shutdown: ascending priority order (priority 0 stops
    first; higher = more foundational = stops last); within a tier, sequential by service name
    (determinism over speed; parallel tiers out of scope). The existing `stop_all()` remains the
    **unordered emergency stop**; the ordered-vs-emergency distinction is stated in both
    docstrings, which double as the MCP tool descriptions agents read.
  - `health_all()` — aggregate latest health results (reads per-service `health.json`, §4.5).
- **Unified status payload:** `status(name)` returns the existing fields plus `generation`,
  `respawn`, `group`, `priority`, `health` (contents of `health.json`, or null), and the computed
  `status` string per the §6 status model. `status_all()` and every filter view return this same
  shape — filters filter, they never reshape.

## Provides Contracts

### `contract:svc.fleet.status-views->svc.fleet.shutdown-health-agg`
**Name**: status_* methods become MCP tools  
**Type**: interface | **Scope**: internal | **Maturity**: provisional | **Consumer**: `svc.fleet.shutdown-health-agg`  
**Verification**: schema_validation

**Signature**:
```
output: FleetManager.status_running()/status_stopped()/status_error()/status_degraded() with introspectable signatures + docstrings
input: svc.fleet.shutdown-health-agg (FleetManager ordered shutdown + emergency stop_all + health_all) consumes this output
```
**Invariants**:
- each public status_* method yields exactly one tool
- tool description derived from the method docstring
**Side Effects**:
- none
**Fixtures**:
- **status-running-tool** (auto-generated): input `{"method": "status_running", "signature": "() -> dict"}` -> expected `{"tool": {"name": "status_running", "input_schema": {"type": "object", "properties": {}}}}`
- **private-method-excluded** (auto-generated): input `{"method": "_read_state", "signature": "(name) -> dict"}` -> expected error `{"type": "excluded", "reason": "underscore-prefixed methods are not exposed as tools"}`

### `contract:svc.fleet.status-views->svc.cli.subcommands-fleet`
**Name**: CLI status-* subcommands delegate to status_* views  
**Type**: interface | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `svc.cli.subcommands-fleet`  
**Verification**: test_assertion

**Signature**:
```
output: FleetManager.status_running()/status_stopped()/status_error()/status_degraded() -> dict of the unified status payload (generation, respawn, group, priority, health, computed status); filters filter, never reshape
input: hearthphoenix fleet status-running|status-stopped|status-error|status-degraded render the corresponding view
```
**Invariants**:
- exit 0 on success; each subcommand maps 1:1 to a status_* method
- every view returns the same unified payload shape
**Side Effects**:
- none
**Fixtures**:
- **status-degraded-render**: input `{"argv": ["fleet", "status-degraded"], "degraded": ["svcB"]}` -> expected `{"exit_code": 0, "listed": ["svcB"]}`
- **unknown-status-subcommand**: input `{"argv": ["fleet", "status-frobnicate"]}` -> expected error `{"type": "usage-error", "exit_code": 2, "reason": "argparse rejects unknown subcommand"}`

### `contract:svc.fleet.status-views->svc.herd.method-schemas`
**Name**: status_* methods become MCP tools  
**Type**: interface | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `svc.herd.method-schemas`  
**Verification**: schema_validation

**Signature**:
```
output: FleetManager.status_running()/status_stopped()/status_error()/status_degraded() with introspectable signatures + docstrings
input: generate_tools(FleetManager) emits one MCP tool per public method with a valid schema
```
**Invariants**:
- each public status_* method yields exactly one tool
- tool description derived from the method docstring
**Side Effects**:
- none
**Fixtures**:
- **status-running-tool**: input `{"method": "status_running", "signature": "() -> dict"}` -> expected `{"tool": {"name": "status_running", "input_schema": {"type": "object", "properties": {}}}}`
- **private-method-excluded**: input `{"method": "_read_state", "signature": "(name) -> dict"}` -> expected error `{"type": "excluded", "reason": "underscore-prefixed methods are not exposed as tools"}`

## Requires Contracts

### `contract:svc.fleet.launch-meta-mutex->svc.fleet.status-views`
**Provider**: `svc.fleet.launch-meta-mutex` (FleetManager launch mutex + meta.json + resurrection record)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/fleet.py (launch)`, `tests/test_fleet_launch.py`, `tests/integration/test_launch_mutex.py`

**Signature**:
```
output: meta.json = {group:str|null, priority:int, health:dict|null}
```
**Invariants you may rely on**:
- meta.json written atomically

### `contract:svc.health.core->svc.fleet.status-views`
**Provider**: `svc.health.core` (FleetHealthLoop core + re-enumeration + single-watcher lock + health.json)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/fleet_health.py (core)`, `tests/test_fleet_health_core.py`

**Signature**:
```
output: per-service health.json (atomic) = {status:'healthy'|'unhealthy'|'degraded', consecutive_failures:int, last_check:float, generation:int}; absence = not watched
```
**Invariants you may rely on**:
- status model: running = bootstrap alive AND daemon alive AND not degraded; error = bootstrap alive AND daemon dead/held; degraded = health loop gave up; stopped = no live bootstrap
- health.json absent => service treated as not-watched, not degraded

### `contract:mech.bootstrap.state-generation->svc.fleet.status-views`
**Provider**: `mech.bootstrap.state-generation` (Bootstrap state-file schema + service-scoped generation)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/bootstrap.py (state layer)`, `tests/test_bootstrap.py (existing; update for new schema)`, `tests/test_bootstrap_state.py`

**Signature**:
```
output: state file with status/daemon/reaped/generation per the new schema
```
**Invariants you may rely on**:
- daemon_alive is procid-checked
- error = bootstrap alive AND daemon held-dead (unhandled crash) ONLY; an intentional stop (state 'stopped') or a mid-update() window is 'stopped', never 'error'
- reaped child deaths surfaced in status
- all views return the unified payload shape; filters never reshape
- missing/corrupt state file reads as absent + logged warning, never raises
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.

## Semantic Conventions
Authoritative interpretations; do not substitute your own. Where a convention and a contract above disagree, the contract governs, and the disagreement is a defect: report `stuck` rather than resolving it yourself.

- **env-prefix**: All environment variables use the HEARTH_PHOENIX_ prefix (no TH), matching the existing quirk. New vars this cycle: HEARTH_PHOENIX_BOOTSTRAP_FIFO, HEARTH_PHOENIX_BOOTSTRAP_STATE, HEARTH_PHOENIX_FLEET_ROOT (CLI default root).
- **dir-perms**: run/service directories are created 0700; FIFO write access is daemon control, so directories must not be group/world writable.
- **timeouts**: All timeouts/intervals are float seconds. Intervals/deadlines are measured with time.monotonic(); on-disk timestamps are wall-clock epoch floats (time.time()).
- **priority**: priority is int, default 0. Shutdown order is ascending (0 stops first); higher priority = more foundational = stops last. Start order (future) would be the reverse. Group is a label only -- it filters and reports; it never affects ordering this cycle (priority does).
- **status-model**: Service status: running = bootstrap alive AND daemon alive AND not degraded; error = bootstrap alive AND daemon held-dead (unhandled crash) ONLY; degraded = health loop gave up (crash-loop); stopped = intentionally down -- state 'stopped' (bootstrap alive or not) OR no live bootstrap. An intentional stop or a mid-update() window is 'stopped', never 'error'. daemon_alive is always procid-checked (PID reuse never counts as alive). Amended (spec 5.2.2): bootstrap status backoff maps to fleet status error.
- **atomic-files**: state/meta/health JSON files are always written atomically (temp file + os.rename in the same directory). Reader robustness: every reader treats a missing or unparseable file -- or a missing directory, including the fleet root itself -- as 'absent' plus a logged warning, never an exception that propagates. A corrupt hand-edited meta.json must not crash the watch loop or a status call.
- **run-dir-layout**: Per-service run dir (0700) holds: fifo (command channel), state.json (bootstrap-owned), meta.json (operator/launch-owned: group, priority, health spec, resurrection record), health.json (watch-loop-owned), owner.lock (policy-authority claim), bootstrap.log (bootstrap+daemon stdio). The fleet root additionally holds watch.lock (single-watcher claim). Every JSON file has exactly one writing component; the log is the deliberate exception, shared by bootstrap and daemon via an inherited append-mode fd.
- **meta-trust-boundary**: meta.json (including cmd-probe argv) is trusted input: it lives inside the 0700 fleet root and probes run with the watch loop's privileges. Nothing outside the fleet root's owner can define probes. meta.json is directly editable trusted input (no set-meta verb this cycle).
- **code-style**: AGENTS.md (Code style) is authoritative and rides into every work order: from __future__ import annotations, PEP 604 unions, docstrings on public APIs, stdlib-only, module-level logger = logging.getLogger(__name__), relative intra-package imports.
- **platform**: Linux is the supported target (subreaper, /proc jiffies); non-Linux behavior is best-effort, unchanged from existing code.
- **state-schema-v030**: State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist. Only the bootstrap writes state.json.
- **errors**: Invalid arguments raise ValueError; bootstrap and fleet operational failures raise BootstrapError; contract violations raise ContractViolationError. Error messages name the offending value.
- **signals**: Graceful stop is SIGTERM, then SIGKILL after the stated grace period; a requested shutdown exits with code 0.
- **ports**: Tests never assume port 9876 is free. Use tests/helpers.py free_port() where the port must be known in advance; use port 0 where the API binds and reports it.
- **no-stray-processes**: No test, example or command leaves a process running after it finishes, including on failure; the session leak guard enforces this.

## Testing Requirements
**Test artifact path(s)**: `tests/test_fleet_status.py` (allocated by the planner; write your tests here).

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
**Chunk**: `fleet` (F: FleetManager)  
**Boundary contracts this chunk exposes**: `contract:svc.fleet.launch-meta-mutex->svc.health.core`, `contract:svc.fleet.launch-meta-mutex->svc.cli.subcommands-fleet`, `contract:svc.fleet.status-views->svc.cli.subcommands-fleet`, `contract:svc.fleet.shutdown-health-agg->svc.cli.subcommands-fleet`, `contract:svc.fleet.status-views->svc.herd.method-schemas`, `contract:svc.fleet.shutdown-health-agg->svc.herd.method-schemas`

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
