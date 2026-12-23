# Work Order: mech.handle.cas-api

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `2156f0774da75562` for `contract:mech.handle.cas-api->mech.lifecycle.adoption`
- `62e6ea82b9872481` for `contract:mech.handle.cas-api->svc.fleet.launch-meta-mutex`
- `5f747e9869e2fbbf` for `contract:mech.handle.cas-api->svc.fleet.shutdown-health-agg`
- `d1a944dd307b1cfe` for `contract:mech.handle.cas-api->svc.health.policy`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `mech.handle.cas-api`  
**Name**: BootstrapHandle CAS/generation API + wait_for_generation  
**Wave**: 6 | **Size**: M | **Chunk**: `bootstrap`

**Description**: Extend BootstrapHandle: launch() gains respawn='auto' passthrough; add generation() -> int (reads state); restart(...)/stop(...) gain optional expect_generation. Add wait_for_generation(n:int, timeout:float=10.0) -> int -- blocks until the state file's generation is >= n (PID-reuse-proof successor waiting); restart()/spawn() paths use it instead of the wait_for_daemon(exclude_pid=...) idiom (wait_for_daemon stays for back-compat). Expose the recorded launch env (or its hash) so lifecycle can detect an env change. attach, daemon_alive (procid-checked) unchanged. Unit tests: generation() reflects on-disk value; wait_for_generation returns on a generation bump and raises on timeout; restart/stop emit CAS lines; respawn passthrough reaches the launched bootstrap; launch-env hash readable. Amended for this cycle by spec_v1.0.0 sections 5.2.1, 5.2.3, 5.2.4, 5.2.13 (included below; they win on conflict).

This task is reused from the earlier fleet-integration plan (same id). Its original description and acceptance criteria are kept; the amendments in the Specification section below were added for this cycle and win wherever they conflict with older wording (for example the old state schema without `backoff`, or FIFO `stop` exiting the bootstrap).

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. generation() returns current on-disk generation
2. wait_for_generation(n, timeout) blocks until generation >= n (PID-reuse-proof) and raises on timeout; restart/spawn paths use it (direct test)
3. restart/stop accept and transmit expect_generation
4. launch(respawn=...) passthrough works; recorded launch env hash readable for env-change detection
5. attach/daemon_alive/wait_for_daemon behavior unchanged (back-compat)
6. stop(expect_generation=None, wait=True, timeout=15.0) waits for status stopped; shutdown(wait=True, timeout=15.0) sends exit and waits for the bootstrap to be gone; both raise BootstrapError on timeout for launched and attached handles (F0).
7. spawn(argv=None, expect_generation=None, wait=True, timeout=10.0) returns the new daemon pid or None (F2).
8. launch(..., cwd=None, config_hash=None) starts the bootstrap in cwd and forwards --config-hash (F3, F12).

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `hearthphoenix/bootstrap_handle.py`

**Artifacts you own (write only these)**:
- `hearthphoenix/bootstrap_handle.py`
- `tests/test_bootstrap_handle.py (existing; update)`
- `tests/test_bootstrap_handle_amend.py`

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

#### 5.2.3 F2 FIFO `spawn` semantics

Fixes R3; resolves cold-read 9. `spawn` no longer forks an extra child alongside the daemon; the extra-child behavior and the `spawned` key are removed. `spawn` follows the fleet command × state matrix. When `spawn` actually starts a daemon and carries `"argv": [...]` (list of strings, whole line under 4096 bytes), that argv replaces the stored daemon argv (`state.json` `argv`) and is used by every later respawn of that bootstrap. A `spawn` that is a no-op (daemon already running, or generation mismatch) changes nothing, argv included. `BootstrapHandle.spawn(argv: list[str] | None = None, expect_generation: int | None = None, wait: bool = True, timeout: float = 10.0) -> int | None` returns the new incarnation's daemon pid when it waits and a daemon started, else `None`. Bootstrap resurrection uses `meta.json` `daemon_cmd`, so a custom argv does not survive the bootstrap's death; the docstring says so.

#### 5.2.4 F3 Working directory

Fixes R1 part. `BootstrapHandle.launch(..., cwd: str | Path | None = None)` and `FleetManager.launch(..., cwd: str | Path | None = None)` start the bootstrap in `cwd` (default: the caller's cwd, today's behavior); the daemon inherits it. `FleetManager` records `cwd` in `meta.json` (absolute path or `null`) as part of the resurrection record. Per-child environment stays as the fleet spec has it: fixed at launch, delta via `env`.

#### 5.2.13 F12 Adoption compares a config hash, not the environment

Resolves cold-read 7. `BootstrapLifecycle` computes `config_hash = sha256(json.dumps(config, sort_keys=True))` over the transport `config` dict it was given (not the ambient environment) and passes it at launch: `BootstrapHandle.launch(..., config_hash: str | None = None)` forwards it as bootstrap CLI flag `--config-hash H`, which the bootstrap writes to `state.json`. Every adoption path (attach, held-dead or stopped spawn) first compares the stored `config_hash` with the new one; on mismatch the lifecycle shuts the bootstrap down (F0 `exit`) and launches a fresh one. Ambient environment differences between supervisor processes therefore never break zero-downtime adoption, and a changed transport config never attaches to a worker on the old settings.

### Fleet spec excerpts
Verbatim from `design/fleet-integration-cycle-design.md` (normative except where the spec_v1.0.0 5.2 amendments above change it; the amendments win).

##### 4.0 Run-dir layout (one picture for all builders)

Per-service run dir (0700): `fifo` (command channel), `state.json` (bootstrap-owned),
`meta.json` (operator/launch-owned: group, priority, health spec), `health.json`
(watch-loop-owned), `owner.lock` (policy-authority claim), `bootstrap.log` (bootstrap+daemon
stdio). Fleet root additionally holds `watch.lock` (single-watcher claim). Every JSON file has
exactly one writing component; the log is the deliberate exception, shared by bootstrap and
daemon via inherited append-mode fd.

##### 4.2 BootstrapHandle / procid (`bootstrap_handle.py`)

- `launch()` gains `respawn="auto"` passthrough.
- New: `generation() -> int`, and `restart(...)`/`stop(...)` gain optional
  `expect_generation: int | None`.
- New: `wait_for_generation(n: int, timeout: float = 10.0) -> int` — blocks until the state
  file's generation is ≥ n; PID-reuse-proof successor waiting. `restart()`/`spawn()` paths use it
  instead of the `wait_for_daemon(exclude_pid=...)` idiom (which stays for back-compat).
- Existing `attach`, `daemon_alive` (procid-checked), `wait_for_daemon` unchanged.

## Provides Contracts

### `contract:mech.handle.cas-api->mech.lifecycle.adoption`
**Name**: BootstrapHandle API for adoption protocol  
**Type**: interface | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `mech.lifecycle.adoption`  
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
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.
**Side Effects**:
- may spawn/relaunch bootstrap
- writes FIFO
- signals process groups
**Fixtures**:
- **attach-live-matching**: input `{"state": {"status": "running", "daemon": {"pid": 5000, "pgid": 5000, "start_jiffies": 100, "generation": 2}}, "bootstrap_alive": true, "procid_match": true}` -> expected `{"path": "attach", "spawned": false, "proxy_generation": 2}`
- **wait-for-generation-timeout**: input `{"path": "relaunch", "wait_for_generation": {"n": 3, "reached": false}, "timeout": 10.0}` -> expected error `{"type": "BootstrapError", "reason": "wait_for_generation timed out; Supervisor must never receive a proxy for a daemon that never came up"}`

### `contract:mech.handle.cas-api->svc.fleet.launch-meta-mutex`
**Name**: BootstrapHandle API for adoption protocol  
**Type**: interface | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `svc.fleet.launch-meta-mutex`  
**Verification**: test_assertion

**Signature**:
```
output: BootstrapHandle: launch(cmd, respawn='auto', env=...), attach(run_dir), daemon_alive()->bool (procid-checked), wait_for_generation(n, timeout=10.0)->int|raise BootstrapError, wait_for_daemon(timeout=10.0) (back-compat), generation()->int, recorded launch-env/launch_env_hash readable, restart(expect_generation=None), stop(expect_generation=None), spawn(...)
input: svc.fleet.launch-meta-mutex (FleetManager launch mutex + meta.json + resurrection record) consumes this output
```
**Invariants**:
- spawn() blocks on wait_for_generation for the successor, else raises BootstrapError (never returns a proxy for a daemon that never came up)
- adoption never spawns when state shows live matching daemon (attach path)
- stopped state is an adoption path (FIFO spawn), same as held-dead
- env change (config env != launch_env_hash) -> stop + relaunch the bootstrap, not FIFO spawn
- relaunch kills orphaned daemon group via recorded pgid (SIGTERM->SIGKILL) before launching fresh
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.
**Side Effects**:
- may spawn/relaunch bootstrap
- writes FIFO
- signals process groups
**Fixtures**:
- **attach-live-matching** (auto-generated): input `{"state": {"status": "running", "daemon": {"pid": 5000, "pgid": 5000, "start_jiffies": 100, "generation": 2}}, "bootstrap_alive": true, "procid_match": true}` -> expected `{"path": "attach", "spawned": false, "proxy_generation": 2}`
- **wait-for-generation-timeout** (auto-generated): input `{"path": "relaunch", "wait_for_generation": {"n": 3, "reached": false}, "timeout": 10.0}` -> expected error `{"type": "BootstrapError", "reason": "wait_for_generation timed out; Supervisor must never receive a proxy for a daemon that never came up"}`

### `contract:mech.handle.cas-api->svc.fleet.shutdown-health-agg`
**Name**: BootstrapHandle API for adoption protocol  
**Type**: interface | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `svc.fleet.shutdown-health-agg`  
**Verification**: test_assertion

**Signature**:
```
output: BootstrapHandle: launch(cmd, respawn='auto', env=...), attach(run_dir), daemon_alive()->bool (procid-checked), wait_for_generation(n, timeout=10.0)->int|raise BootstrapError, wait_for_daemon(timeout=10.0) (back-compat), generation()->int, recorded launch-env/launch_env_hash readable, restart(expect_generation=None), stop(expect_generation=None), spawn(...)
input: svc.fleet.shutdown-health-agg (FleetManager ordered shutdown + emergency stop_all + health_all) consumes this output
```
**Invariants**:
- spawn() blocks on wait_for_generation for the successor, else raises BootstrapError (never returns a proxy for a daemon that never came up)
- adoption never spawns when state shows live matching daemon (attach path)
- stopped state is an adoption path (FIFO spawn), same as held-dead
- env change (config env != launch_env_hash) -> stop + relaunch the bootstrap, not FIFO spawn
- relaunch kills orphaned daemon group via recorded pgid (SIGTERM->SIGKILL) before launching fresh
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.
**Side Effects**:
- may spawn/relaunch bootstrap
- writes FIFO
- signals process groups
**Fixtures**:
- **attach-live-matching** (auto-generated): input `{"state": {"status": "running", "daemon": {"pid": 5000, "pgid": 5000, "start_jiffies": 100, "generation": 2}}, "bootstrap_alive": true, "procid_match": true}` -> expected `{"path": "attach", "spawned": false, "proxy_generation": 2}`
- **wait-for-generation-timeout** (auto-generated): input `{"path": "relaunch", "wait_for_generation": {"n": 3, "reached": false}, "timeout": 10.0}` -> expected error `{"type": "BootstrapError", "reason": "wait_for_generation timed out; Supervisor must never receive a proxy for a daemon that never came up"}`

### `contract:mech.handle.cas-api->svc.health.policy`
**Name**: Health policy issues CAS-guarded restart via handle  
**Type**: interface | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `svc.health.policy`  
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
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.
**Side Effects**:
- writes FIFO restart
- may relaunch bootstrap + group-kill orphan via pgid
**Fixtures**:
- **threshold-restart**: input `{"consecutive_failures": 3, "unhealthy_threshold": 3, "respawn": "auto", "observed_generation": 7}` -> expected `{"action": "restart", "command": {"cmd": "restart", "expect_generation": 7}}`
- **crash-loop-degraded**: input `{"restarts_in_window": 3, "crash_threshold": 3, "crash_window": 600.0}` -> expected error `{"type": "degraded", "reason": "crash-loop: auto-restart disabled (incl. resurrection attempts), status=degraded, only a manual restart (resets detector) re-enables", "further_restart_issued": false}`

## Requires Contracts

### `contract:mech.bootstrap.state-generation->mech.handle.cas-api`
**Provider**: `mech.bootstrap.state-generation` (Bootstrap state-file schema + service-scoped generation)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/bootstrap.py (state layer)`, `tests/test_bootstrap.py (existing; update for new schema)`, `tests/test_bootstrap_state.py`

**Signature**:
```
output: state file daemon.generation:int readable
```
**Invariants you may rely on**:
- generation() reflects current on-disk generation (reconcile-on-connect)
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.

### `contract:mech.bootstrap.respawn-fifo-env->mech.handle.cas-api`
**Provider**: `mech.bootstrap.respawn-fifo-env` (Hold/auto respawn + FIFO command x state matrix + env fixity)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/bootstrap.py (respawn/fifo/env)`, `tests/test_bootstrap_cas.py`, `tests/test_bootstrap_command_matrix.py`, `tests/integration/test_hold_mode.py`

**Signature**:
```
output: FIFO accepts {cmd:restart|stop|spawn, expect_generation?:int}
```
**Invariants you may rely on**:
- stale expect_generation no-ops (logged INFO)
- lines < 4096 bytes
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.

### `contract:mech.bootstrap.backoff-exit->mech.handle.cas-api`
**Provider**: `mech.bootstrap.backoff-exit` (Bootstrap auto-respawn backoff and FIFO exit command)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/bootstrap.py (backoff/exit)`, `tests/test_bootstrap_backoff.py`, `tests/integration/test_bootstrap_exit.py`

**Signature**:
```
output: state.status backoff with respawn_at while waiting min(0.5*2**k, 30.0) s; FIFO stop keeps bootstrap alive (stopped); FIFO exit stops daemon and exits 0
```
**Invariants you may rely on**:
- commanded cycles never count toward k
- FIFO served during backoff
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.

## Semantic Conventions
Authoritative interpretations; do not substitute your own. Where a convention and a contract above disagree, the contract governs, and the disagreement is a defect: report `stuck` rather than resolving it yourself.

- **env-prefix**: All environment variables use the HEARTH_PHOENIX_ prefix (no TH), matching the existing quirk. New vars this cycle: HEARTH_PHOENIX_BOOTSTRAP_FIFO, HEARTH_PHOENIX_BOOTSTRAP_STATE, HEARTH_PHOENIX_FLEET_ROOT (CLI default root).
- **ownership**: owner.lock in a run_dir names the sole policy authority by procid (pid+start_jiffies), written atomically; staleness is 'procid no longer alive', checked at claim time (reconcile-on-connect). Released on clean stop; a crash leaves it stale for reclaim. Amended (spec 5.2.14): owner.lock also holds a per-instance uuid4 token; a live procid with a different token refuses the claim.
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
- **state-schema-v030**: State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist. Only the bootstrap writes state.json.
- **errors**: Invalid arguments raise ValueError; bootstrap and fleet operational failures raise BootstrapError; contract violations raise ContractViolationError. Error messages name the offending value.
- **signals**: Graceful stop is SIGTERM, then SIGKILL after the stated grace period; a requested shutdown exits with code 0.
- **ports**: Tests never assume port 9876 is free. Use tests/helpers.py free_port() where the port must be known in advance; use port 0 where the API binds and reports it.
- **no-stray-processes**: No test, example or command leaves a process running after it finishes, including on failure; the session leak guard enforces this.

## Testing Requirements
**Test artifact path(s)**: `tests/test_bootstrap_handle.py (existing; update)`, `tests/test_bootstrap_handle_amend.py` (allocated by the planner; write your tests here).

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
**Chunk**: `bootstrap` (F: bootstrap mechanism)  
**Boundary contracts this chunk exposes**: `contract:mech.bootstrap.state-generation->mech.lifecycle.proxy`, `contract:mech.bootstrap.respawn-fifo-env->mech.lifecycle.proxy`, `contract:mech.handle.cas-api->mech.lifecycle.adoption`, `contract:mech.handle.cas-api->svc.fleet.launch-meta-mutex`, `contract:mech.bootstrap.state-generation->svc.fleet.status-views`, `contract:mech.handle.cas-api->svc.fleet.shutdown-health-agg`, `contract:mech.bootstrap.state-generation->svc.health.core`, `contract:mech.handle.cas-api->svc.health.policy`, `contract:mech.bootstrap.respawn-fifo-env->valid.selfrestart.example`, `contract:mech.bootstrap.respawn-fifo-env->valid.selfrestart.e2e`, `contract:mech.bootstrap.respawn-fifo-env->valid.integration.deathmatrix`, `contract:mech.bootstrap.backoff-exit->valid.integration.deathmatrix`, `contract:mech.bootstrap.respawn-fifo-env->valid.integration.invariants`, `contract:mech.bootstrap.backoff-exit->valid.integration.invariants`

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
