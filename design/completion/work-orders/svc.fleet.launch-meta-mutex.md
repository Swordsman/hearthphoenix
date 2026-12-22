# Work Order: svc.fleet.launch-meta-mutex

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `2de30dcc37fa019e` for `contract:svc.fleet.launch-meta-mutex->svc.fleet.status-views`
- `bb076f3b4c678967` for `contract:svc.fleet.launch-meta-mutex->svc.fleet.shutdown-health-agg`
- `72b3d43ffe6cbc23` for `contract:svc.fleet.launch-meta-mutex->svc.health.core`
- `533874ae119ae1b4` for `contract:svc.fleet.launch-meta-mutex->svc.cli.subcommands-fleet`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `svc.fleet.launch-meta-mutex`  
**Name**: FleetManager launch mutex + meta.json + resurrection record  
**Wave**: 7 | **Size**: M | **Chunk**: `fleet`

**Description**: Add the launch mutex (atomic os.mkdir on the service dir as the lock: EEXIST with a live bootstrap -> error; EEXIST with a dead bootstrap -> reconcile/cleanup path; unwatched services are also reconciled here at next launch()). launch() gains group:str|None=None, priority:int=0, respawn:str='auto', health:dict|None=None, and env:dict|None=None (explicit env DELTA applied over the launching process's environment). Writes meta.json atomically = {group, priority, health, daemon_cmd, graceful_timeout, respawn, env} -- the last four are the RESURRECTION RECORD (health-loop bootstrap-death relaunch, spec 4.5). Resurrection applies the resurrector's baseline env + the stored delta (baseline drift across resurrectors accepted within the 0700 trust domain). Docstring (= MCP tool description) notes that respawn='hold' without an attached policy owner is legal but INERT -- a crash stays held-dead until something attaches and decides. Service/run dirs 0700. Unit + integration tests: concurrent duplicate launches -> one wins, one errors (spec 5.7); meta.json full contents incl. resurrection record + env delta; respawn/env passthrough to BootstrapHandle.launch. Amended for this cycle by spec_v1.0.0 sections 5.2.4 (included below; they win on conflict).

This task is reused from the earlier fleet-integration plan (same id). Its original description and acceptance criteria are kept; the amendments in the Specification section below were added for this cycle and win wherever they conflict with older wording (for example the old state schema without `backoff`, or FIFO `stop` exiting the bootstrap).

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. atomic-mkdir mutex: concurrent duplicate launches -> exactly one succeeds (spec 5.7)
2. EEXIST with dead bootstrap reconciles/cleans up
3. meta.json written atomically with group/priority/health + resurrection record {daemon_cmd, graceful_timeout, respawn, env}
4. env delta applied over launcher baseline; respawn/env passthrough reaches BootstrapHandle.launch
5. hold-without-owner inertness stated in launch docstring; dirs 0700
6. FleetManager.launch(..., cwd=None) forwards cwd and records it in meta.json as an absolute path or null (F3).

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `hearthphoenix/fleet.py`

**Artifacts you own (write only these)**:
- `hearthphoenix/fleet.py (launch)`
- `tests/test_fleet_launch.py`
- `tests/integration/test_launch_mutex.py`

A parenthetical after a path says which part of a shared file is yours; earlier tasks on the same file have finished before you start and later ones start after you finish, so keep their parts working. Do not edit `hearthphoenix/__init__.py` (the packaging task owns the final export pass) unless it is listed above.

Read several files in one shell call (for example `cat a b c` or `sed -n` ranges), not one tool call per file.

## Specification
Verbatim from `design/completion/spec_v1.0.0.md` (normative for this cycle).

### 5.1 Scope

Everything in the fleet spec §§2 to 4.9, its testing strategy §5 (15 numbered scenarios plus the blanket rule), its conventions §6, and its out-of-scope list §7, as amended by §5.2.

#### 5.2.4 F3 Working directory

Fixes R1 part. `BootstrapHandle.launch(..., cwd: str | Path | None = None)` and `FleetManager.launch(..., cwd: str | Path | None = None)` start the bootstrap in `cwd` (default: the caller's cwd, today's behavior); the daemon inherits it. `FleetManager` records `cwd` in `meta.json` (absolute path or `null`) as part of the resurrection record. Per-child environment stays as the fleet spec has it: fixed at launch, delta via `env`.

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

### `contract:svc.fleet.launch-meta-mutex->svc.fleet.status-views`
**Name**: Status views read meta.json  
**Type**: schema | **Scope**: internal | **Maturity**: provisional | **Consumer**: `svc.fleet.status-views`  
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
- **heartbeat-spec-parsed** (auto-generated): input `{"health": {"type": "heartbeat-file", "path": "/run/svc/hb", "max_age": 30.0}}` -> expected `{"probe": "heartbeat-file", "healthy_if": "mtime within 30.0s"}`
- **unknown-probe-type-rejected** (auto-generated): input `{"health": {"type": "tcp-connect", "port": 8080}}` -> expected error `{"type": "ValueError", "reason": "unknown probe type 'tcp-connect'; only pid|heartbeat-file|cmd are supported this cycle"}`

### `contract:svc.fleet.launch-meta-mutex->svc.fleet.shutdown-health-agg`
**Name**: Shutdown reads priority from meta.json  
**Type**: schema | **Scope**: internal | **Maturity**: provisional | **Consumer**: `svc.fleet.shutdown-health-agg`  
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
- **heartbeat-spec-parsed** (auto-generated): input `{"health": {"type": "heartbeat-file", "path": "/run/svc/hb", "max_age": 30.0}}` -> expected `{"probe": "heartbeat-file", "healthy_if": "mtime within 30.0s"}`
- **unknown-probe-type-rejected** (auto-generated): input `{"health": {"type": "tcp-connect", "port": 8080}}` -> expected error `{"type": "ValueError", "reason": "unknown probe type 'tcp-connect'; only pid|heartbeat-file|cmd are supported this cycle"}`

### `contract:svc.fleet.launch-meta-mutex->svc.health.core`
**Name**: Health loop reads declarative probe spec from meta.json  
**Type**: schema | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `svc.health.core`  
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
- **heartbeat-spec-parsed**: input `{"health": {"type": "heartbeat-file", "path": "/run/svc/hb", "max_age": 30.0}}` -> expected `{"probe": "heartbeat-file", "healthy_if": "mtime within 30.0s"}`
- **unknown-probe-type-rejected**: input `{"health": {"type": "tcp-connect", "port": 8080}}` -> expected error `{"type": "ValueError", "reason": "unknown probe type 'tcp-connect'; only pid|heartbeat-file|cmd are supported this cycle"}`

### `contract:svc.fleet.launch-meta-mutex->svc.cli.subcommands-fleet`
**Name**: CLI fleet launch delegates to FleetManager.launch  
**Type**: interface | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `svc.cli.subcommands-fleet`  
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
- **launch-with-group-priority**: input `{"argv": ["fleet", "launch", "svcA", "--group", "web", "--priority", "10", "--respawn", "hold", "--", "sleep", "1"]}` -> expected `{"launched": "svcA", "meta": {"group": "web", "priority": 10, "health": null}, "respawn": "hold"}`
- **duplicate-launch-errors**: input `{"argv": ["fleet", "launch", "svcA", "--", "sleep", "1"], "existing_live_bootstrap": true}` -> expected error `{"type": "operational-failure", "exit_code": 1, "reason": "launch mutex: service dir exists with a live bootstrap"}`

## Requires Contracts

### `contract:T.infra.leak-guard->svc.fleet.launch-meta-mutex`
**Provider**: `T.infra.leak-guard` (Repo-wide leak guard, free_port helper, pytest config)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `tests/conftest.py`, `tests/helpers.py`, `tests/integration/conftest.py (merge existing behaviour)`, `pyproject.toml (pytest section and dev extra only)`, `tests/test_leak_guard.py`

**Signature**:
```
output: tests/helpers.py free_port() -> int (bindable 127.0.0.1 port); every test session sets HEARTH_PHOENIX_TEST_RUN and fails if a marked process survives; pytest-timeout active with timeout=300
```
**Invariants you may rely on**:
- free_port() never returns 9876 by assumption; it binds port 0 and returns the kernel choice
- the marker is inherited by every child, including new sessions
- a session with a surviving marked process fails and the process is killed

### `contract:mech.handle.cas-api->svc.fleet.launch-meta-mutex`
**Provider**: `mech.handle.cas-api` (BootstrapHandle CAS/generation API + wait_for_generation)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/bootstrap_handle.py`, `tests/test_bootstrap_handle.py (existing; update)`, `tests/test_bootstrap_handle_amend.py`

**Signature**:
```
output: BootstrapHandle: launch(cmd, respawn='auto', env=...), attach(run_dir), daemon_alive()->bool (procid-checked), wait_for_generation(n, timeout=10.0)->int|raise BootstrapError, wait_for_daemon(timeout=10.0) (back-compat), generation()->int, recorded launch-env/launch_env_hash readable, restart(expect_generation=None), stop(expect_generation=None), spawn(...)
```
**Invariants you may rely on**:
- spawn() blocks on wait_for_generation for the successor, else raises BootstrapError (never returns a proxy for a daemon that never came up)
- adoption never spawns when state shows live matching daemon (attach path)
- stopped state is an adoption path (FIFO spawn), same as held-dead
- env change (config env != launch_env_hash) -> stop + relaunch the bootstrap, not FIFO spawn
- relaunch kills orphaned daemon group via recorded pgid (SIGTERM->SIGKILL) before launching fresh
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
**Test artifact path(s)**: `tests/test_fleet_launch.py`, `tests/integration/test_launch_mutex.py` (allocated by the planner; write your tests here).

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
