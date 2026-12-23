# Work Order: mech.bootstrap.state-generation

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `2fd8477f34f9c997` for `contract:mech.bootstrap.state-generation->mech.bootstrap.pgroup-signals`
- `d3402f7929749e8a` for `contract:mech.bootstrap.state-generation->mech.bootstrap.respawn-fifo-env`
- `1da1adbdc064a7ed` for `contract:mech.bootstrap.state-generation->mech.handle.cas-api`
- `f45f563416060cbe` for `contract:mech.bootstrap.state-generation->mech.lifecycle.proxy`
- `c95f31c1edc1b38b` for `contract:mech.bootstrap.state-generation->svc.fleet.status-views`
- `4ce4da629bc18465` for `contract:mech.bootstrap.state-generation->svc.health.core`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `mech.bootstrap.state-generation`  
**Name**: Bootstrap state-file schema + service-scoped generation  
**Wave**: 2 | **Size**: M | **Chunk**: `bootstrap`

**Description**: Rewrite the bootstrap state file to the new schema (status running|held-dead|stopped; daemon{pid,pgid,start_jiffies,generation}; respawn; restarts; reaped; held_exit; launch_env_hash) with the existing atomic temp+rename writer. Generation is SERVICE-SCOPED and monotonic: on start a (re)starting bootstrap reads any prior state.json and continues from it (first-ever spawn = 1, +1 per spawn), never resetting or going backward -- critical for all CAS guards and proxy supersession. Enforce restarts == generation - 1 (restarts kept for back-compat readers). Cap the reaped list at the most recent 100 entries (immortal bootstrap; state file must stay bounded). Record launch_env_hash (hash of the daemon's fixed launch env) for lifecycle env-change detection. Includes unit tests: schema round-trip, atomic-write durability, service-scoped generation continuation across a simulated bootstrap restart, generation-never-resets, restarts==generation-1, reaped-cap-at-100, held_exit set iff held-dead, launch_env_hash present. Amended for this cycle by spec_v1.0.0 sections 5.2.1 (included below; they win on conflict).

This task is reused from the earlier fleet-integration plan (same id). Its original description and acceptance criteria are kept; the amendments in the Specification section below were added for this cycle and win wherever they conflict with older wording (for example the old state schema without `backoff`, or FIFO `stop` exiting the bootstrap).

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. state file matches spec 4.1 schema exactly (incl. launch_env_hash)
2. generation is service-scoped: a restarting bootstrap continues from prior state.json, never resets/goes backward (direct test simulating bootstrap restart)
3. restarts == generation - 1 (direct test)
4. reaped list capped at most-recent 100 entries (direct test)
5. all writes atomic (temp+os.rename same dir); a corrupt/absent state file reads as absent + logged warning, never crashes
6. held_exit set iff held-dead; launch_env_hash recorded
7. state.json uses exactly the F0 (spec 5.2.1) schema table, including last_exit, held_exit, respawn_at, argv, config_hash and launch_env_hash, with status in running|held-dead|stopped|backoff; daemon_pid, daemon_start, spawned and stopping keys are gone.

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `hearthphoenix/bootstrap.py`

**Artifacts you own (write only these)**:
- `hearthphoenix/bootstrap.py (state layer)`
- `tests/test_bootstrap.py (existing; update for new schema)`
- `tests/test_bootstrap_state.py`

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

### Fleet spec excerpts
Verbatim from `design/fleet-integration-cycle-design.md` (normative except where the spec_v1.0.0 5.2 amendments above change it; the amendments win).

#### 3. Concurrency hardening (required under any path)

1. **Process-group containment.** Bootstrap spawns the daemon in its own process group
   (`os.setsid` in the child, or `start_new_session=True`). The state file records `pgid`. On
   `stop`, on commanded `restart`, and **before any auto-respawn**, the bootstrap kills the
   daemon's process group: SIGTERM to the group, `graceful_timeout` wait, SIGKILL to the group.
   Invariant: **at most one daemon process-tree per bootstrap, ever.** A cycled daemon cannot leak
   grandchildren.
2. **Generation counter + CAS restart.** The state file gains `generation` (int, starts 1,
   increments on every daemon spawn). `restart` and `stop` FIFO commands accept optional
   `"expect_generation": N`; the bootstrap silently no-ops (and logs at INFO) if the current
   generation differs. Health loop and self-restart always send the guard. Eliminates the
   health-vs-auto-respawn TOCTOU and self-restart racing its own successor.
3. **Launch mutual exclusion.** `FleetManager.launch()` creates the service directory atomically
   (`os.mkdir` on the service dir itself as the lock — EEXIST with a live bootstrap → error;
   EEXIST with a dead bootstrap → reconcile/cleanup path). Two concurrent launches of the same
   name cannot both proceed.
4. **PIPE_BUF convention.** FIFO commands are newline-delimited JSON and MUST be < 4096 bytes
   (POSIX `PIPE_BUF`) so concurrent writers (CLI, health loop, self-restarting daemon) get atomic
   writes. Bootstrap logs and discards any oversized/unparseable line.

##### 4.0 Run-dir layout (one picture for all builders)

Per-service run dir (0700): `fifo` (command channel), `state.json` (bootstrap-owned),
`meta.json` (operator/launch-owned: group, priority, health spec), `health.json`
(watch-loop-owned), `owner.lock` (policy-authority claim), `bootstrap.log` (bootstrap+daemon
stdio). Fleet root additionally holds `watch.lock` (single-watcher claim). Every JSON file has
exactly one writing component; the log is the deliberate exception, shared by bootstrap and
daemon via inherited append-mode fd.

##### 4.1 Bootstrap changes (`hearthphoenix/bootstrap.py`)

- New CLI flag `--respawn {auto,hold}` (default `auto`); constructor param `respawn: str`.
- Spawn daemon in its own process group; record `pgid`.
- Group-kill semantics per §3.1.
- State file schema (atomic write, temp+rename, unchanged mechanism) becomes:

```json
{
  "status": "running" | "held-dead" | "stopped",
  "daemon": {"pid": int, "pgid": int, "start_jiffies": int, "generation": int},
  "respawn": "auto" | "hold",
  "restarts": int,
  "reaped": [...],
  "held_exit": {"code": int|null, "signal": int|null, "at": float} | null
}
```

  The `reaped` list is capped at the most recent 100 entries — the bootstrap is immortal by
  design and the state file must stay bounded. Invariant: `restarts == generation - 1` (the
  field is kept for back-compat readers).

  Existing readers (`fleet.status`, `BootstrapHandle`) are updated in the same change; the schema
  change is internal to this repo (no external consumers yet), so no back-compat shim.
- **Env injection (self-restart enablement):** the daemon is spawned with
  `HEARTH_PHOENIX_BOOTSTRAP_FIFO` and `HEARTH_PHOENIX_BOOTSTRAP_STATE` set to the bootstrap's FIFO and
  state-file paths. A daemon requests its own restart by writing
  `{"cmd": "restart", "expect_generation": <its own generation>}` to the FIFO. Its generation is
  readable from the state file. This is the piscesdb-shaped canonical use case.
- FIFO command × state matrix (normative): `restart` — running → cycle (group-kill then spawn);
  `held-dead`/`stopped` → spawn. `stop` — running → group-kill and record `stopped`; otherwise
  no-op. `spawn` — running → warn-and-no-op (idempotent start); `held-dead`/`stopped` → spawn.
  All three honor `expect_generation` (mismatch → logged no-op).
- FIFO commands: `restart`, `stop`, `spawn` (existing), all gaining optional `expect_generation`.
  Oversized/malformed lines logged and discarded (§3.4). `spawn` and `restart` with no argv reuse
  the stored daemon argv; a custom-argv `spawn` must fit the PIPE_BUF line limit (long argv
  belongs in a wrapper script, not the FIFO).
- **Permissions:** run/service directories are created `0700` — FIFO write access is daemon
  control, so it must not be group/world writable.
- **Bootstrap signal handling:** on SIGTERM/SIGINT the bootstrap gracefully stops the daemon
  process group (SIGTERM → `graceful_timeout` → SIGKILL), writes `status: "stopped"`, and exits 0.
  System shutdown never strands a daemon tree.
- **Logging semantics note:** the daemon inherits the bootstrap's stdio, which `launch()` routes
  to `run_dir/bootstrap.log` — so a supervised worker's stdout/stderr lands there rather than
  wherever direct-Popen supervision sent it. This behavior change is documented in AGENTS.md
  (§4.9); transports are unaffected (separate channels).

## Provides Contracts

### `contract:mech.bootstrap.state-generation->mech.bootstrap.pgroup-signals`
**Name**: State schema accepts pgid + generation  
**Type**: schema | **Scope**: internal | **Maturity**: provisional | **Consumer**: `mech.bootstrap.pgroup-signals`  
**Verification**: schema_validation

**Signature**:
```
output: state file with daemon={pid,pgid,start_jiffies,generation}, status, respawn, restarts, reaped, held_exit; atomic temp+rename writer
input: pgroup layer records pgid and current generation into daemon{} via the writer
```
**Invariants**:
- generation is int >=1, +1 per spawn, never resets while bootstrap lives
- all writes atomic (temp+os.rename same dir)
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.
**Side Effects**:
- writes state file
**Fixtures**:
- **live-daemon-poll-none** (auto-generated): input `{"state": {"status": "running", "daemon": {"pid": 4210, "pgid": 4210, "start_jiffies": 88213, "generation": 3}, "respawn": "hold", "held_exit": null}, "procid_alive": true, "pinned_generation": 3}` -> expected `{"poll": null, "pid": 4210, "returncode": null}`
- **held-dead-poll-returns-exit** (auto-generated): input `{"state": {"status": "held-dead", "daemon": {"pid": 4210, "pgid": 4210, "start_jiffies": 88213, "generation": 3}, "respawn": "hold", "held_exit": {"code": null, "signal": 9, "at": 1721490000.0}}, "procid_alive": false, "pinned_generation": 3}` -> expected error `{"type": "poll-reports-exit", "poll": -9, "returncode": -9, "reason": "held-dead daemon reports held_exit as negative signal per Popen convention"}`

### `contract:mech.bootstrap.state-generation->mech.bootstrap.respawn-fifo-env`
**Name**: State schema carries respawn/status/held_exit  
**Type**: schema | **Scope**: internal | **Maturity**: provisional | **Consumer**: `mech.bootstrap.respawn-fifo-env`  
**Verification**: schema_validation

**Signature**:
```
output: status in {running,held-dead,stopped}; respawn in {auto,hold}; held_exit={code,signal,at}|null
input: respawn layer sets status/respawn/held_exit through the atomic writer
```
**Invariants**:
- status transitions only via the writer
- held_exit set iff status==held-dead
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.
**Side Effects**:
- writes state file
**Fixtures**:
- **live-daemon-poll-none** (auto-generated): input `{"state": {"status": "running", "daemon": {"pid": 4210, "pgid": 4210, "start_jiffies": 88213, "generation": 3}, "respawn": "hold", "held_exit": null}, "procid_alive": true, "pinned_generation": 3}` -> expected `{"poll": null, "pid": 4210, "returncode": null}`
- **held-dead-poll-returns-exit** (auto-generated): input `{"state": {"status": "held-dead", "daemon": {"pid": 4210, "pgid": 4210, "start_jiffies": 88213, "generation": 3}, "respawn": "hold", "held_exit": {"code": null, "signal": 9, "at": 1721490000.0}}, "procid_alive": false, "pinned_generation": 3}` -> expected error `{"type": "poll-reports-exit", "poll": -9, "returncode": -9, "reason": "held-dead daemon reports held_exit as negative signal per Popen convention"}`

### `contract:mech.bootstrap.state-generation->mech.handle.cas-api`
**Name**: Handle reads generation from state  
**Type**: schema | **Scope**: internal | **Maturity**: provisional | **Consumer**: `mech.handle.cas-api`  
**Verification**: schema_validation

**Signature**:
```
output: state file daemon.generation:int readable
input: BootstrapHandle.generation() -> int reads daemon.generation
```
**Invariants**:
- generation() reflects current on-disk generation (reconcile-on-connect)
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.
**Side Effects**:
- none
**Fixtures**:
- **live-daemon-poll-none** (auto-generated): input `{"state": {"status": "running", "daemon": {"pid": 4210, "pgid": 4210, "start_jiffies": 88213, "generation": 3}, "respawn": "hold", "held_exit": null}, "procid_alive": true, "pinned_generation": 3}` -> expected `{"poll": null, "pid": 4210, "returncode": null}`
- **held-dead-poll-returns-exit** (auto-generated): input `{"state": {"status": "held-dead", "daemon": {"pid": 4210, "pgid": 4210, "start_jiffies": 88213, "generation": 3}, "respawn": "hold", "held_exit": {"code": null, "signal": 9, "at": 1721490000.0}}, "procid_alive": false, "pinned_generation": 3}` -> expected error `{"type": "poll-reports-exit", "poll": -9, "returncode": -9, "reason": "held-dead daemon reports held_exit as negative signal per Popen convention"}`

### `contract:mech.bootstrap.state-generation->mech.lifecycle.proxy`
**Name**: State file drives proxy.poll()  
**Type**: schema | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `mech.lifecycle.proxy`  
**Verification**: schema_validation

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
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.
**Side Effects**:
- none (read-only)
**Fixtures**:
- **live-daemon-poll-none**: input `{"state": {"status": "running", "daemon": {"pid": 4210, "pgid": 4210, "start_jiffies": 88213, "generation": 3}, "respawn": "hold", "held_exit": null}, "procid_alive": true, "pinned_generation": 3}` -> expected `{"poll": null, "pid": 4210, "returncode": null}`
- **held-dead-poll-returns-exit**: input `{"state": {"status": "held-dead", "daemon": {"pid": 4210, "pgid": 4210, "start_jiffies": 88213, "generation": 3}, "respawn": "hold", "held_exit": {"code": null, "signal": 9, "at": 1721490000.0}}, "procid_alive": false, "pinned_generation": 3}` -> expected error `{"type": "poll-reports-exit", "poll": -9, "returncode": -9, "reason": "held-dead daemon reports held_exit as negative signal per Popen convention"}`

### `contract:mech.bootstrap.state-generation->svc.fleet.status-views`
**Name**: Fleet status reads bootstrap state file  
**Type**: schema | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `svc.fleet.status-views`  
**Verification**: schema_validation

**Signature**:
```
output: state file with status/daemon/reaped/generation per the new schema
input: FleetManager.status()/status_* read status, daemon liveness (procid-checked), reaped children, and generation into the unified status payload (generation, respawn, group, priority, health, computed status)
```
**Invariants**:
- daemon_alive is procid-checked
- error = bootstrap alive AND daemon held-dead (unhandled crash) ONLY; an intentional stop (state 'stopped') or a mid-update() window is 'stopped', never 'error'
- reaped child deaths surfaced in status
- all views return the unified payload shape; filters never reshape
- missing/corrupt state file reads as absent + logged warning, never raises
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.
**Side Effects**:
- none (read-only)
**Fixtures**:
- **held-dead-is-error**: input `{"state": {"status": "held-dead", "daemon": {"pid": 10, "start_jiffies": 5}}, "bootstrap_alive": true}` -> expected `{"status_view": "error"}`
- **stopped-not-error**: input `{"state": {"status": "stopped", "daemon": {"pid": 10, "start_jiffies": 5}}, "bootstrap_alive": true}` -> expected error `{"type": "must-be-stopped-not-error", "status_view": "stopped", "reason": "intentional stop / mid-update window with a live bootstrap is 'stopped', never 'error'; only held-dead is error"}`

### `contract:mech.bootstrap.state-generation->svc.health.core`
**Name**: Health loop reads state for mode/generation/status  
**Type**: schema | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `svc.health.core`  
**Verification**: schema_validation

**Signature**:
```
output: state file exposing respawn:'auto'|'hold', daemon.generation:int, status, daemon liveness (procid-checked)
input: FleetHealthLoop reads respawn (authority routing), generation (grace/re-arm), and daemon liveness (default pid probe)
```
**Invariants**:
- hold-mode services are report-only (loop writes health.json, never restarts)
- any observed generation change triggers grace window then re-arm of a degraded service
- daemon liveness is procid-checked
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.
**Side Effects**:
- none (read-only)
**Fixtures**:
- **auto-mode-generation-read**: input `{"state": {"status": "running", "respawn": "auto", "daemon": {"generation": 4}}}` -> expected `{"respawn": "auto", "generation": 4, "restart_authority": "health-loop"}`
- **hold-mode-report-only**: input `{"state": {"status": "running", "respawn": "hold", "daemon": {"generation": 4}}}` -> expected error `{"type": "restart-forbidden", "reason": "hold-mode service: loop is report-only, restart authority is the attached Supervisor; issuing restart would recreate dual authority"}`

## Requires Contracts

### `contract:T.infra.leak-guard->mech.bootstrap.state-generation`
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
**Test artifact path(s)**: `tests/test_bootstrap.py (existing; update for new schema)`, `tests/test_bootstrap_state.py` (allocated by the planner; write your tests here).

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
