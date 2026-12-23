# Work Order: mech.bootstrap.respawn-fifo-env

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `48c15c36e4b274ce` for `contract:mech.bootstrap.respawn-fifo-env->mech.handle.cas-api`
- `be7fccb76d5457a2` for `contract:mech.bootstrap.respawn-fifo-env->mech.lifecycle.proxy`
- `db532c6b0cd418ec` for `contract:mech.bootstrap.respawn-fifo-env->valid.selfrestart.example`
- `0f9b64904b6cdcc2` for `contract:mech.bootstrap.respawn-fifo-env->valid.selfrestart.e2e`
- `b974ae029b489bb2` for `contract:mech.bootstrap.respawn-fifo-env->valid.integration.deathmatrix`
- `d7c1c4bddb3315ed` for `contract:mech.bootstrap.respawn-fifo-env->valid.integration.invariants`
- `7b43bf792037ad7f` for `contract:mech.bootstrap.respawn-fifo-env->mech.bootstrap.backoff-exit`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `mech.bootstrap.respawn-fifo-env`  
**Name**: Hold/auto respawn + FIFO command x state matrix + env fixity  
**Wave**: 4 | **Size**: L | **Chunk**: `bootstrap`

**Description**: Add --respawn {auto,hold} CLI flag + constructor param (default auto). In hold mode, on daemon death record status held-dead + held_exit and wait for FIFO commands (decide nothing); auto mode keeps today's behavior (group-kill then respawn). Implement the normative FIFO command x state matrix: restart -- running -> cycle (group-kill then spawn), held-dead/stopped -> spawn; stop -- running -> group-kill and record stopped, otherwise no-op; spawn -- running -> warn-and-no-op (idempotent start), held-dead/stopped -> spawn. All three honor expect_generation (mismatch -> logged no-op). spawn/restart with no argv reuse the stored daemon argv; a custom-argv spawn must fit the PIPE_BUF line limit. Discard oversized/malformed FIFO lines (< 4096 PIPE_BUF) with a log. Env fixity: the daemon env is fixed at bootstrap launch (the launch env plus injected HEARTH_PHOENIX_BOOTSTRAP_FIFO + HEARTH_PHOENIX_BOOTSTRAP_STATE, spawned with stdin=DEVNULL); FIFO respawns reuse it unchanged. Unit + integration tests: full command x state matrix; hold-mode records held-dead and does not respawn; CAS restart (stale no-ops, current restarts); malformed/oversized-line discard; stored-argv reuse; custom-argv PIPE_BUF bound; env vars present and fixed across respawns. Amended for this cycle by spec_v1.0.0 sections 5.2.3, 5.2.7, 5.2.13 (included below; they win on conflict).

This task is reused from the earlier fleet-integration plan (same id). Its original description and acceptance criteria are kept; the amendments in the Specification section below were added for this cycle and win wherever they conflict with older wording (for example the old state schema without `backoff`, or FIFO `stop` exiting the bootstrap).

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. FIFO command x state matrix implemented exactly per spec 4.1 (direct unit test per cell)
2. hold mode records held-dead + held_exit and waits (no auto-respawn)
3. auto mode group-kills then respawns, generation+1, restarts++
4. expect_generation CAS: stale no-ops (INFO), current acts (spec 5.4)
5. oversized/malformed FIFO lines discarded with a log
6. spawn/restart reuse stored argv; custom-argv spawn must fit PIPE_BUF
7. daemon env fixed at launch (launch env + injected HEARTH_PHOENIX_BOOTSTRAP_FIFO/_STATE, stdin=DEVNULL) and reused unchanged across FIFO respawns
8. FIFO spawn follows the command x state matrix with no extra child; a spawn that starts a daemon with argv replaces the stored argv for later respawns; a no-op spawn changes nothing (F2).
9. Lines that are not UTF-8, not JSON, not an object, or 4096 bytes or longer are discarded with a warning and never escape Bootstrap.run() (F6).
10. Bootstrap CLI flag --config-hash H is written to state.json config_hash (F12).

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `hearthphoenix/bootstrap.py`

**Artifacts you own (write only these)**:
- `hearthphoenix/bootstrap.py (respawn/fifo/env)`
- `tests/test_bootstrap_cas.py`
- `tests/test_bootstrap_command_matrix.py`
- `tests/integration/test_hold_mode.py`

A parenthetical after a path says which part of a shared file is yours; earlier tasks on the same file have finished before you start and later ones start after you finish, so keep their parts working. Do not edit `hearthphoenix/__init__.py` (the packaging task owns the final export pass) unless it is listed above.

Read several files in one shell call (for example `cat a b c` or `sed -n` ranges), not one tool call per file.

## Specification
Verbatim from `design/completion/spec_v1.0.0.md` (normative for this cycle).

### 5.1 Scope

Everything in the fleet spec §§2 to 4.9, its testing strategy §5 (15 numbered scenarios plus the blanket rule), its conventions §6, and its out-of-scope list §7, as amended by §5.2.

#### 5.2.3 F2 FIFO `spawn` semantics

Fixes R3; resolves cold-read 9. `spawn` no longer forks an extra child alongside the daemon; the extra-child behavior and the `spawned` key are removed. `spawn` follows the fleet command × state matrix. When `spawn` actually starts a daemon and carries `"argv": [...]` (list of strings, whole line under 4096 bytes), that argv replaces the stored daemon argv (`state.json` `argv`) and is used by every later respawn of that bootstrap. A `spawn` that is a no-op (daemon already running, or generation mismatch) changes nothing, argv included. `BootstrapHandle.spawn(argv: list[str] | None = None, expect_generation: int | None = None, wait: bool = True, timeout: float = 10.0) -> int | None` returns the new incarnation's daemon pid when it waits and a daemon started, else `None`. Bootstrap resurrection uses `meta.json` `daemon_cmd`, so a custom argv does not survive the bootstrap's death; the docstring says so.

#### 5.2.7 F6 Malformed FIFO input

A FIFO line that is not valid UTF-8, not valid JSON, not a JSON object, or 4096 bytes or longer is discarded with a warning; it never propagates out of `Bootstrap.run()`.

#### 5.2.13 F12 Adoption compares a config hash, not the environment

Resolves cold-read 7. `BootstrapLifecycle` computes `config_hash = sha256(json.dumps(config, sort_keys=True))` over the transport `config` dict it was given (not the ambient environment) and passes it at launch: `BootstrapHandle.launch(..., config_hash: str | None = None)` forwards it as bootstrap CLI flag `--config-hash H`, which the bootstrap writes to `state.json`. Every adoption path (attach, held-dead or stopped spawn) first compares the stored `config_hash` with the new one; on mismatch the lifecycle shuts the bootstrap down (F0 `exit`) and launches a fresh one. Ambient environment differences between supervisor processes therefore never break zero-downtime adoption, and a changed transport config never attaches to a worker on the old settings.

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

### `contract:mech.bootstrap.respawn-fifo-env->mech.handle.cas-api`
**Name**: Handle emits CAS FIFO commands  
**Type**: interface | **Scope**: internal | **Maturity**: provisional | **Consumer**: `mech.handle.cas-api`  
**Verification**: test_assertion

**Signature**:
```
output: FIFO accepts {cmd:restart|stop|spawn, expect_generation?:int}
input: BootstrapHandle.restart(expect_generation)/stop(expect_generation) write those lines; launch(respawn) passthrough
```
**Invariants**:
- stale expect_generation no-ops (logged INFO)
- lines < 4096 bytes
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.
**Side Effects**:
- writes FIFO
**Fixtures**:
- **make-it-stop-succeeds** (auto-generated): input `{"call": "terminate()", "current_generation": 3}` -> expected `{"loop": "refresh gen -> {cmd:'stop', expect_generation:3} -> verify", "status_after": "stopped"}`
- **stale-generation-noops** (auto-generated): input `{"command": {"cmd": "restart", "expect_generation": 2}, "current_generation": 3}` -> expected error `{"type": "cas-mismatch-noop", "action": "none", "logged": "INFO", "reason": "expect_generation 2 != current 3; command ignored to avoid acting on wrong incarnation; make-it-stop refreshes to gen 3 and retries"}`

### `contract:mech.bootstrap.respawn-fifo-env->mech.lifecycle.proxy`
**Name**: Proxy terminate/kill map to CAS FIFO  
**Type**: interface | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `mech.lifecycle.proxy`  
**Verification**: test_assertion

**Signature**:
```
output: FIFO accepts newline-delimited UTF-8 JSON < 4096 bytes: {cmd:'stop'|'restart'|'spawn', expect_generation?:int}. Command x state matrix: restart -- running->cycle, held-dead/stopped->spawn; stop -- running->group-kill+record stopped, else no-op; spawn -- running->warn-and-no-op, held-dead/stopped->spawn. All honor expect_generation (mismatch->logged no-op)
input: proxy.terminate()/kill() implement make-it-stop: refresh observed generation -> CAS-guarded {cmd:'stop', expect_generation} -> verify, bounded loop until stopped/held or timeout->BootstrapError; kill() escalates SIGKILL; proxy.wait(timeout) polls
```
**Invariants**:
- every mutating command carries expect_generation (CAS)
- wrong-incarnation command silently no-ops and logs
- make-it-stop: a single unguarded stop could race a self-restart supersession; the refresh-CAS-verify loop keeps commands incarnation-targeted while fulfilling caller intent
- command x state matrix honored exactly
- line < 4096 bytes (PIPE_BUF atomic write); malformed/oversized lines discarded with a log; custom-argv spawn must fit PIPE_BUF
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.
**Side Effects**:
- writes FIFO
- signals daemon process group
**Fixtures**:
- **make-it-stop-succeeds**: input `{"call": "terminate()", "current_generation": 3}` -> expected `{"loop": "refresh gen -> {cmd:'stop', expect_generation:3} -> verify", "status_after": "stopped"}`
- **stale-generation-noops**: input `{"command": {"cmd": "restart", "expect_generation": 2}, "current_generation": 3}` -> expected error `{"type": "cas-mismatch-noop", "action": "none", "logged": "INFO", "reason": "expect_generation 2 != current 3; command ignored to avoid acting on wrong incarnation; make-it-stop refreshes to gen 3 and retries"}`

### `contract:mech.bootstrap.respawn-fifo-env->valid.selfrestart.example`
**Name**: Self-restart via injected FIFO + generation  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `valid.selfrestart.example`  
**Verification**: test_assertion

**Signature**:
```
output: daemon spawned with HEARTH_PHOENIX_BOOTSTRAP_FIFO + HEARTH_PHOENIX_BOOTSTRAP_STATE and stdin=DEVNULL; generation + daemon.pid readable from state; FIFO accepts {cmd:'restart', expect_generation:N}
input: example daemon, on a MARKER-FILE trigger, verifies state.daemon.pid == os.getpid() (brief retry) then reads its generation and writes a CAS-guarded restart to the FIFO
```
**Invariants**:
- trigger is a marker file appearing, NOT stdin (daemons run stdin=DEVNULL)
- startup race guard: daemon confirms state.daemon.pid == os.getpid() before trusting generation (bootstrap writes state after fork with no ordering guarantee)
- daemon requests restart with its own current generation (self-restart never races its successor)
- under auto mode the bootstrap cycles the daemon: group-kill old, spawn new, generation+1, restarts++
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.
**Side Effects**:
- daemon writes its own FIFO; bootstrap cycles the daemon
**Fixtures**:
- **self-restart-cycles**: input `{"env": {"HEARTH_PHOENIX_BOOTSTRAP_FIFO": "/run/svc/cmd", "HEARTH_PHOENIX_BOOTSTRAP_STATE": "/run/svc/state.json"}, "state_daemon_pid": "os.getpid()", "own_generation": 2, "trigger": "marker-file"}` -> expected `{"command": {"cmd": "restart", "expect_generation": 2}, "new_generation": 3, "old_group_gone": true, "restarts_incremented": true}`
- **startup-race-stale-state**: input `{"state_daemon_pid": 9999, "os_getpid": 10001, "own_generation_read": 1, "current_generation": 2}` -> expected error `{"type": "stale-state-must-retry", "reason": "state.daemon.pid != os.getpid(): the daemon must NOT trust generation yet (brief retry); trusting a stale generation 1 would make the CAS self-restart silently no-op"}`

### `contract:mech.bootstrap.respawn-fifo-env->valid.selfrestart.e2e`
**Name**: Handle emits CAS FIFO commands  
**Type**: interface | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `valid.selfrestart.e2e`  
**Verification**: test_assertion

**Signature**:
```
output: FIFO accepts {cmd:restart|stop|spawn, expect_generation?:int}
input: valid.selfrestart.e2e (Self-restart e2e integration test) consumes this output
```
**Invariants**:
- stale expect_generation no-ops (logged INFO)
- lines < 4096 bytes
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.
**Side Effects**:
- writes FIFO
**Fixtures**:
- **make-it-stop-succeeds** (auto-generated): input `{"call": "terminate()", "current_generation": 3}` -> expected `{"loop": "refresh gen -> {cmd:'stop', expect_generation:3} -> verify", "status_after": "stopped"}`
- **stale-generation-noops** (auto-generated): input `{"command": {"cmd": "restart", "expect_generation": 2}, "current_generation": 3}` -> expected error `{"type": "cas-mismatch-noop", "action": "none", "logged": "INFO", "reason": "expect_generation 2 != current 3; command ignored to avoid acting on wrong incarnation; make-it-stop refreshes to gen 3 and retries"}`

### `contract:mech.bootstrap.respawn-fifo-env->valid.integration.deathmatrix`
**Name**: Death-matrix relies on hold-mode + group-kill behavior  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `valid.integration.deathmatrix`  
**Verification**: test_assertion

**Signature**:
```
output: hold-mode records held-dead on daemon death and waits for FIFO; group-kill before any respawn; pgid recorded
input: death-matrix tests drive daemon death and assert held-dead recording + no orphaned groups
```
**Invariants**:
- hold mode decides nothing (records held-dead, waits)
- at most one daemon process-tree per bootstrap ever
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.
**Side Effects**:
- spawns/kills real processes
**Fixtures**:
- **worker-death-records-held-dead**: input `{"row": "worker-dies-supervisor-alive"}` -> expected `{"status": "held-dead", "held_exit_recorded": true, "auto_respawn": false}`
- **no-orphan-group-after-cycle**: input `{"row": "bootstrap-dies", "daemon_had_grandchild": true}` -> expected error `{"type": "orphan-survivor", "reason": "old process group must be fully killed via pgid before relaunch; any survivor is a violation"}`

### `contract:mech.bootstrap.respawn-fifo-env->valid.integration.invariants`
**Name**: Invariants rely on generation counter + CAS  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `valid.integration.invariants`  
**Verification**: test_assertion

**Signature**:
```
output: generation +1 per spawn; CAS restart/stop; group containment
input: generation-supersession test drives an external fleet restart of a hold-mode service and asserts truthful accounting
```
**Invariants**:
- generation increments per spawn, never resets
- external restart of a hold-mode service logs a warning but is well-defined by the generation-pinning rule
- exactly-one-worker holds throughout
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.
**Side Effects**:
- spawns/kills real processes
**Fixtures**:
- **supersession-accounting-truthful**: input `{"pinned_generation": 5, "external_restart_to_generation": 6}` -> expected `{"proxy_poll": "old-exited", "next_spawn_path": "attach", "attached_generation": 6, "worker_groups": 1}`
- **generation-must-not-reset**: input `{"observed_generation_after_restart": 1, "prior": 5}` -> expected error `{"type": "generation-reset", "reason": "generation must never reset while the bootstrap lives; a reset breaks CAS and accounting"}`

### `contract:mech.bootstrap.respawn-fifo-env->mech.bootstrap.backoff-exit`
**Name**: Handle emits CAS FIFO commands  
**Type**: interface | **Scope**: internal | **Maturity**: provisional | **Consumer**: `mech.bootstrap.backoff-exit`  
**Verification**: test_assertion

**Signature**:
```
output: FIFO accepts {cmd:restart|stop|spawn, expect_generation?:int}
input: mech.bootstrap.backoff-exit (Bootstrap auto-respawn backoff and FIFO exit command) consumes this output
```
**Invariants**:
- stale expect_generation no-ops (logged INFO)
- lines < 4096 bytes
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.
**Side Effects**:
- writes FIFO
**Fixtures**:
- **make-it-stop-succeeds** (auto-generated): input `{"call": "terminate()", "current_generation": 3}` -> expected `{"loop": "refresh gen -> {cmd:'stop', expect_generation:3} -> verify", "status_after": "stopped"}`
- **stale-generation-noops** (auto-generated): input `{"command": {"cmd": "restart", "expect_generation": 2}, "current_generation": 3}` -> expected error `{"type": "cas-mismatch-noop", "action": "none", "logged": "INFO", "reason": "expect_generation 2 != current 3; command ignored to avoid acting on wrong incarnation; make-it-stop refreshes to gen 3 and retries"}`

## Requires Contracts

### `contract:mech.bootstrap.state-generation->mech.bootstrap.respawn-fifo-env`
**Provider**: `mech.bootstrap.state-generation` (Bootstrap state-file schema + service-scoped generation)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/bootstrap.py (state layer)`, `tests/test_bootstrap.py (existing; update for new schema)`, `tests/test_bootstrap_state.py`

**Signature**:
```
output: status in {running,held-dead,stopped}; respawn in {auto,hold}; held_exit={code,signal,at}|null
```
**Invariants you may rely on**:
- status transitions only via the writer
- held_exit set iff status==held-dead
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.

### `contract:mech.bootstrap.pgroup-signals->mech.bootstrap.respawn-fifo-env`
**Provider**: `mech.bootstrap.pgroup-signals` (Process-group containment + signal handling + permissions)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/bootstrap.py (pgroup/signals)`, `tests/integration/test_group_containment.py`, `tests/test_bootstrap_signals.py`

**Signature**:
```
output: kill_group(pgid): SIGTERM group -> graceful_timeout -> SIGKILL group
```
**Invariants you may rely on**:
- at most one daemon process-tree per bootstrap ever
- no auto-respawn without a preceding group kill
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
**Test artifact path(s)**: `tests/test_bootstrap_cas.py`, `tests/test_bootstrap_command_matrix.py`, `tests/integration/test_hold_mode.py` (allocated by the planner; write your tests here).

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
