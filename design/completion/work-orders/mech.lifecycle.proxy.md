# Work Order: mech.lifecycle.proxy

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `191ab1717914971d` for `contract:mech.lifecycle.proxy->mech.lifecycle.owner-lock`
- `34a1c26cc6dfdfff` for `contract:mech.lifecycle.proxy->mech.lifecycle.adoption`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `mech.lifecycle.proxy`  
**Name**: BootstrapProcessProxy (Popen + exception surface, make-it-stop, generation pinning)  
**Wave**: 5 | **Size**: L | **Chunk**: `lifecycle`

**Description**: Implement BootstrapProcessProxy in bootstrap_lifecycle.py: Popen-shaped, state-file + procid backed. poll() returns None while the daemon procid is live at the pinned generation, else the held/last exit code (Popen convention: >=0 exit, <0 -signal). pid = daemon pid; returncode cached; wait(timeout) polls. terminate()/kill() implement MAKE-IT-STOP semantics: refresh observed generation -> CAS-guarded FIFO stop -> verify, in a bounded loop until the daemon is observed stopped/held (or timeout -> BootstrapError); a single unguarded stop could race a self-restart supersession and let update() commit while an adopted pre-swap daemon still runs. kill() uses immediate SIGKILL escalation. Generation pinning: if observed generation supersedes the pinned one, poll() reports the old incarnation exited. Proxy contract test (spec 5.1): enumerate the exact Popen surface used by supervisor.py + lifecycle.py AND the EXCEPTION surface (what error paths expect spawn()/rollback_and_restart() to raise -- BootstrapLifecycle maps BootstrapError to those expectations, never leaking a type Supervisor doesn't handle) AND how the existing lifecycle/config sets worker env (transport env vars et al.); assert the proxy provides precisely the Popen surface (expected poll/pid/returncode/terminate/kill/wait; verify Supervisor never reads worker stdio pipes; if falsified, escalate to renegotiation, do not widen silently). Unit tests: poll polarity (live->None, held->exit), generation pinning, make-it-stop bounded loop (stops/held or raises BootstrapError on timeout), CAS refresh under supersession. Amended for this cycle by spec_v1.0.0 sections 5.2.1, 5.2.11 (included below; they win on conflict).

This task is reused from the earlier fleet-integration plan (same id). Its original description and acceptance criteria are kept; the amendments in the Specification section below were added for this cycle and win wherever they conflict with older wording (for example the old state schema without `backoff`, or FIFO `stop` exiting the bootstrap).

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. proxy implements exactly the enumerated Popen surface (poll/pid/returncode/terminate/kill/wait)
2. poll() returns None only when live AND generation == pinned; held-dead/superseded daemon reported as exited (Popen sign convention)
3. terminate/kill make-it-stop: refresh-generation -> CAS stop -> verify, bounded loop until stopped/held or timeout -> BootstrapError (direct test)
4. contract test enumerates Popen + exception surface (BootstrapError mapped to Supervisor's expectations) + config-env; asserts Supervisor never reads worker stdio; falsification escalates
5. BootstrapProcessProxy.terminate()/kill() use FIFO stop so the bootstrap survives (F0).
6. Read-only superseded attribute is true exactly when poll() reports exit because the observed generation moved past the pinned one while a daemon runs (F10).

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `hearthphoenix/supervisor.py (read only: the WorkerLifecycle seam; S tasks edit it, do not edit)`, `hearthphoenix/lifecycle.py`

**Artifacts you own (write only these)**:
- `hearthphoenix/bootstrap_lifecycle.py (proxy)`
- `tests/test_bootstrap_proxy.py`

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

#### 5.2.11 F10 Superseded incarnations are not crashes

Resolves cold-read 19; amends fleet §4.3 "Supervisor's code does not change". `BootstrapProcessProxy` gains a read-only attribute `superseded: bool`, true when `poll()` reports exit only because the observed generation moved past the pinned one while a daemon is running. The Supervisor's monitor loop checks `getattr(proc, "superseded", False)`: when true it logs at INFO, records no crash, does not call `rollback_and_restart`, and calls `lifecycle.spawn(cmd, config)` (which takes the adoption attach path) to bind the new incarnation. Direct-Popen workers never set the attribute, so their behavior is unchanged.

### Fleet spec excerpts
Verbatim from `design/fleet-integration-cycle-design.md` (normative except where the spec_v1.0.0 5.2 amendments above change it; the amendments win).

#### 2. Core architecture decision: policy/mechanism split ("path 3")

##### The problem

Supervisor and Bootstrap are two independent restart engines that both own a child and respawn it
on death. Supervisor's value is **policy**: crash-loop detection, rollback-to-`.safe`, transactional
hotswap (`update()`), escalation to `unrecoverable`, contract verification. Bootstrap's value is
**mechanism**: `PR_SET_CHILD_SUBREAPER` tree survival, spawn/kill/reap, stable on-disk identity,
FIFO command channel. Composing them naively creates dual restart-authority over one process
(both respawn it on death). Refactoring Supervisor to speak BootstrapHandle natively rebuilds its
transactional core as async FIFO calls — high risk, low value.

##### The decision

**Bootstrap becomes pure mechanism when asked; Supervisor stays pure policy; they meet at the
existing `WorkerLifecycle` injection seam.** Three pieces:

1. **Hold mode.** `Bootstrap` gains a respawn policy: `--respawn {auto,hold}` (default `auto`,
   today's behavior). In `hold` mode, on daemon death the bootstrap records the exit in the state
   file (`status: "held-dead"`, `held_exit: {...}`) and waits for FIFO commands. It decides
   nothing.
2. **`BootstrapLifecycle`** (new class in `hearthphoenix/bootstrap_lifecycle.py`) implements the
   `WorkerLifecycle` interface (`lifecycle.py:34` — `spawn(cmd, config) -> Popen-like`, plus
   `rollback_and_restart(...)`). Its `spawn()` launches — or **adopts** (see §2.3) — a hold-mode
   bootstrap and returns a **`BootstrapProcessProxy`**: a Popen-shaped object backed by the state
   file and `procid`. `.poll()` reports the *daemon's* liveness (returns the held exit code when
   dead), `.pid` is the daemon pid, `.terminate()`/`.kill()` map to FIFO `stop` (graceful /
   immediate), respawn maps to FIFO `spawn`. **Supervisor's code does not change.** Its 1s monitor
   tick polls the proxy exactly as it polls a Popen today.
   - The exact Popen surface Supervisor and lifecycle helpers touch must be enumerated from
     `supervisor.py`/`lifecycle.py` during implementation and captured as a contract test asserting
     the proxy implements precisely that surface (expected: `poll()`, `pid`, `returncode`,
     `terminate()`, `kill()`, `wait(timeout)`; verify, don't assume). Supervisor never reads the
     worker's stdout/stderr pipes (transports are separate channels); if that expectation is
     falsified during enumeration, escalate to renegotiation — do not widen the proxy silently.
3. **Adoption protocol.** On `BootstrapLifecycle.spawn()`:
   - state file shows bootstrap alive + daemon running + procid matches → attach
     (`BootstrapHandle.attach`), return proxy at current generation. No process is spawned.
   - bootstrap alive + daemon `held-dead` **or `stopped`** → send FIFO `spawn`, wait for a new
     generation, return proxy.
   - bootstrap dead → kill any orphaned daemon process group via the `pgid` recorded in the state
     file (SIGTERM, escalate SIGKILL), then launch a fresh bootstrap, return proxy.
   `spawn()` blocks until the daemon is observed via `wait_for_daemon` (timeout param, default
   10.0 s) and raises `BootstrapError` on timeout — Supervisor must never receive a proxy for a
   daemon that never came up. All transitions are logged at INFO.
   - **Owner lock (single-policy-authority enforcement):** the run_dir contains `owner.lock`
     holding the owning process's procid (pid + start_jiffies), written atomically. `spawn()`/
     attach claims it; a lock whose procid is dead is stale and claimable (reconcile-on-connect);
     a lock whose procid is alive and is not the caller → `BootstrapError`. Two Supervisors can
     therefore never adopt the same bootstrap. **Staleness is the release mechanism** — the owner
     procid dying makes the lock claimable; explicit deletion is a best-effort `atexit` nicety
     only, never load-bearing (the `WorkerLifecycle` seam has no shutdown hook, and `update()`
     terminates workers while the lock must persist).

##### Single-restart-authority invariant (normative)

Every process has exactly one restart-authority: the bootstrap owns its daemon **only in `auto`
mode**; in `hold` mode the attached Supervisor owns the daemon's restart decisions; a Supervisor
process running as a fleet service is owned by *its* (auto-mode) bootstrap; the fleet/health layer
owns command **issuance** only, never direct respawn. Authorities form a chain, never siblings over
the same process.

##### Reconcile-on-connect principle (normative)

Every layer, on start, on reconnect, and on every poll tick, derives decisions from **observed
current state** (state file + procid + generation), never from cached assumptions. Every mutating
FIFO command that could act on the wrong incarnation carries a CAS guard (`expect_generation`,
§4.2). This one rule yields adoption, CAS restart, and crash-transparent managers as consequences,
not special cases.

##### Death matrix (normative behavior)

| Failure | Required outcome |
|---|---|
| Worker (daemon) dies, Supervisor alive | Bootstrap (hold) records `held-dead`; Supervisor observes via proxy next tick; Supervisor's existing crash-loop/rollback policy decides; respawn happens via FIFO `spawn`. |
| Supervisor dies, worker alive | Worker unaffected (bootstrap owns it). Supervisor's own auto-mode bootstrap respawns Supervisor; new Supervisor adopts the live worker (attach path). Zero worker downtime. |
| Both die | Supervisor respawns, adoption finds `held-dead`, cold-starts per Supervisor policy. |
| Worker's bootstrap dies | Supervisor detects via `bootstrap_alive()` on tick; lifecycle relaunches bootstrap after killing the orphaned worker's process group via recorded `pgid`; Supervisor treats it as a worker crash (policy applies). |

##### Plain nesting still supported

Arbitrary daemons (no hotswap needs) keep running directly under auto-mode bootstraps as fleet
services — the pattern is documented as the official answer to PLAN.md open question 2
("grandparent hotswap"). The Supervisor refactor (option B) is explicitly rejected.

##### 4.0 Run-dir layout (one picture for all builders)

Per-service run dir (0700): `fifo` (command channel), `state.json` (bootstrap-owned),
`meta.json` (operator/launch-owned: group, priority, health spec), `health.json`
(watch-loop-owned), `owner.lock` (policy-authority claim), `bootstrap.log` (bootstrap+daemon
stdio). Fleet root additionally holds `watch.lock` (single-watcher claim). Every JSON file has
exactly one writing component; the log is the deliberate exception, shared by bootstrap and
daemon via inherited append-mode fd.

##### 4.3 BootstrapLifecycle + proxy (new `hearthphoenix/bootstrap_lifecycle.py`)

- `class BootstrapProcessProxy`: Popen-shaped per §2.2. `.poll()` reads state file; returns `None`
  while daemon procid is live, else the held/last exit code (negative signal number mimicking
  Popen convention). `.terminate()`/`.kill()` implement **make-it-stop semantics**: refresh
  observed generation → CAS-guarded FIFO stop → verify, in a bounded loop until the daemon is
  observed stopped/held (or timeout → `BootstrapError`). A single unguarded stop could race a
  self-restart supersession and let `update()` commit while an adopted pre-swap daemon still
  runs; the refresh-CAS loop keeps every command incarnation-targeted while fulfilling the
  caller's intent. `.kill()` uses immediate escalation; `.wait(timeout)` polls.
- **Generation pinning (commanded-restart collision rule):** the proxy pins the generation it was
  created at. If the observed generation supersedes the pinned one (an external `fleet restart` or
  the daemon's own self-restart cycled the worker), `.poll()` reports the old incarnation as
  exited even though a new daemon runs. Supervisor then applies its normal crash policy, and its
  next `spawn()` takes the adoption attach path — binding to the already-running new incarnation
  at its generation. Accounting stays truthful, exactly-one-worker holds, and self-restart works
  identically under hold mode. Fleet-issued restart/stop against a hold-mode service logs a
  warning (the attached Supervisor is the authority) but remains well-defined by this rule.
- `class BootstrapLifecycle(WorkerLifecycle)`: constructor takes `run_dir`, `graceful_timeout`;
  `spawn(cmd, config)` implements the adoption protocol (§2.3) with hold-mode bootstraps;
  implements `rollback_and_restart` by delegating file operations to the existing lifecycle logic
  and cycling via FIFO.
- Contract test: enumerate the exact Popen surface used by `supervisor.py`/`lifecycle.py` and
  assert the proxy provides it (§2.2). The enumeration also covers the **exception surface**:
  what Supervisor/lifecycle error paths expect `spawn()`/`rollback_and_restart()` to raise on
  failure; `BootstrapLifecycle` maps `BootstrapError` to those expectations rather than leaking a
  type Supervisor never handles. It additionally captures **how the existing lifecycle/config
  sets worker env** (transport env vars et al.).
- **Env propagation rule (normative):** the daemon's environment is fixed at bootstrap launch —
  the env `BootstrapHandle.launch()` was called with, plus the injected `HEARTH_PHOENIX_BOOTSTRAP_*`
  vars. FIFO respawns reuse it. A worker env change therefore requires cycling the bootstrap
  itself; `BootstrapLifecycle` detects that the desired config env differs from the bootstrap's
  recorded launch env and does stop + relaunch instead of FIFO spawn (rare path; the launch env
  — or a hash of it — is recorded in the state file for this comparison).
- Usable via `Supervisor(..., lifecycle=BootstrapLifecycle(run_dir))` and via `reconfigure()`.
  A reconfigured lifecycle takes effect at the next spawn; live migration of a running
  direct-Popen worker into a bootstrap is out of scope (restart the worker to migrate).

## Provides Contracts

### `contract:mech.lifecycle.proxy->mech.lifecycle.owner-lock`
**Name**: BootstrapProcessProxy Popen-like view  
**Type**: interface | **Scope**: internal | **Maturity**: provisional | **Consumer**: `mech.lifecycle.owner-lock`  
**Verification**: test_assertion

**Signature**:
```
output: BootstrapProcessProxy(run_dir, pinned_generation): pid, poll() -> int|None (Popen convention), wait(timeout), terminate()/kill() via FIFO stop, superseded: bool
input: mech.lifecycle.owner-lock (Owner lock (single-policy-authority) via lockfile.py) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- poll None only when procid live at pinned generation
- superseded true only when generation moved past pinned while a daemon runs
- BootstrapProcessProxy.superseded (F10) and terminate()/kill() via FIFO stop (F0) are part of this interface.
**Side Effects**:
- writes FIFO stop on terminate/kill
**Fixtures**:
- **live-poll-none**: input `{"state.daemon.generation": 3, "pinned": 3, "alive": true}` -> expected `{"poll": null, "superseded": false}`
- **generation-moved**: input `{"state.daemon.generation": 4, "pinned": 3, "alive": true}` -> expected error `{"poll": "not None", "superseded": true}`

### `contract:mech.lifecycle.proxy->mech.lifecycle.adoption`
**Name**: Adoption returns a proxy  
**Type**: interface | **Scope**: internal | **Maturity**: provisional | **Consumer**: `mech.lifecycle.adoption`  
**Verification**: type_check

**Signature**:
```
output: BootstrapProcessProxy(run_dir, pinned_generation) with poll/pid/returncode/terminate/kill/wait
input: spawn() constructs and returns a proxy pinned at the observed generation
```
**Invariants**:
- proxy pins the generation at creation
- poll() reports old incarnation exited if observed generation supersedes pinned
- BootstrapProcessProxy.superseded (F10) and terminate()/kill() via FIFO stop (F0) are part of this interface.
**Side Effects**:
- none
**Fixtures**:
- **live-poll-none** (auto-generated): input `{"state.daemon.generation": 3, "pinned": 3, "alive": true}` -> expected `{"poll": null, "superseded": false}`
- **generation-moved** (auto-generated): input `{"state.daemon.generation": 4, "pinned": 3, "alive": true}` -> expected error `{"poll": "not None", "superseded": true}`

## Requires Contracts

### `contract:mech.bootstrap.state-generation->mech.lifecycle.proxy`
**Provider**: `mech.bootstrap.state-generation` (Bootstrap state-file schema + service-scoped generation)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/bootstrap.py (state layer)`, `tests/test_bootstrap.py (existing; update for new schema)`, `tests/test_bootstrap_state.py`

**Signature**:
```
output: state file: {status:'running'|'held-dead'|'stopped', daemon:{pid:int,pgid:int,start_jiffies:int,generation:int}, respawn:'auto'|'hold', restarts:int, reaped:[...capped at 100], held_exit:{code:int|null,signal:int|null,at:float}|null, launch_env_hash:str}
```
**Invariants you may rely on**:
- daemon_alive is procid-checked (pid+start_jiffies); PID reuse never counts as alive
- generation is service-scoped and monotonic: a restarting bootstrap continues from prior state.json, never resets/goes backward; restarts == generation - 1
- reaped list capped at the most recent 100 entries
- poll() returns None only when live AND observed generation == pinned generation
- when status held-dead, poll returns held_exit code (or -signal)
- reconcile-on-connect: every poll re-derives from disk, never cached; a missing/corrupt state file reads as absent + logged warning, never raises
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.

### `contract:mech.bootstrap.respawn-fifo-env->mech.lifecycle.proxy`
**Provider**: `mech.bootstrap.respawn-fifo-env` (Hold/auto respawn + FIFO command x state matrix + env fixity)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/bootstrap.py (respawn/fifo/env)`, `tests/test_bootstrap_cas.py`, `tests/test_bootstrap_command_matrix.py`, `tests/integration/test_hold_mode.py`

**Signature**:
```
output: FIFO accepts newline-delimited UTF-8 JSON < 4096 bytes: {cmd:'stop'|'restart'|'spawn', expect_generation?:int}. Command x state matrix: restart -- running->cycle, held-dead/stopped->spawn; stop -- running->group-kill+record stopped, else no-op; spawn -- running->warn-and-no-op, held-dead/stopped->spawn. All honor expect_generation (mismatch->logged no-op)
```
**Invariants you may rely on**:
- every mutating command carries expect_generation (CAS)
- wrong-incarnation command silently no-ops and logs
- make-it-stop: a single unguarded stop could race a self-restart supersession; the refresh-CAS-verify loop keeps commands incarnation-targeted while fulfilling caller intent
- command x state matrix honored exactly
- line < 4096 bytes (PIPE_BUF atomic write); malformed/oversized lines discarded with a log; custom-argv spawn must fit PIPE_BUF
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.

### `contract:S.lifecycle.spawn-kill->mech.lifecycle.proxy`
**Provider**: `S.lifecycle.spawn-kill` (WorkerLifecycle pipes, idempotent group kill, log hygiene, reset())  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/lifecycle.py`, `tests/test_lifecycle.py (existing; update)`, `tests/test_lifecycle_spawn_kill.py`

**Signature**:
```
output: WorkerLifecycle.spawn(cmd, config) -> Popen (new session; PIPE stdin/stdout for pipe and pipe_adapter); kill(proc, graceful_timeout) -> True (group SIGTERM then SIGKILL; idempotent on exited proc); reset() -> None (no-op)
```
**Invariants you may rely on**:
- kill never raises for an already-exited process
- no process from the worker group survives kill
- log file handle closed in parent after Popen

## Semantic Conventions
Authoritative interpretations; do not substitute your own. Where a convention and a contract above disagree, the contract governs, and the disagreement is a defect: report `stuck` rather than resolving it yourself.

- **env-prefix**: All environment variables use the HEARTH_PHOENIX_ prefix (no TH), matching the existing quirk. New vars this cycle: HEARTH_PHOENIX_BOOTSTRAP_FIFO, HEARTH_PHOENIX_BOOTSTRAP_STATE, HEARTH_PHOENIX_FLEET_ROOT (CLI default root).
- **ownership**: owner.lock in a run_dir names the sole policy authority by procid (pid+start_jiffies), written atomically; staleness is 'procid no longer alive', checked at claim time (reconcile-on-connect). Released on clean stop; a crash leaves it stale for reclaim. Amended (spec 5.2.14): owner.lock also holds a per-instance uuid4 token; a live procid with a different token refuses the claim.
- **timeouts**: All timeouts/intervals are float seconds. Intervals/deadlines are measured with time.monotonic(); on-disk timestamps are wall-clock epoch floats (time.time()).
- **generation**: generation is int, +1 per daemon spawn, and a property of the SERVICE, not the bootstrap process: a (re)starting bootstrap reads any prior state.json and continues monotonically (first-ever spawn = 1); it never resets or goes backward for a service (a reset-to-1 after bootstrap resurrection would break every CAS guard and the proxy supersession rule). CAS guards compare equality. Invariant: restarts == generation - 1.
- **fifo-protocol**: FIFO commands are newline-delimited UTF-8 JSON, each line < 4096 bytes (POSIX PIPE_BUF); writers open write-only non-transactionally; unknown fields ignored; malformed/oversized lines discarded with a log.
- **proxy-exit-codes**: BootstrapProcessProxy.poll() uses the Popen convention: nonnegative = exit code, negative = -signal.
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
**Test artifact path(s)**: `tests/test_bootstrap_proxy.py` (allocated by the planner; write your tests here).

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
**Chunk**: `lifecycle` (F: BootstrapLifecycle)  
**Boundary contracts this chunk exposes**: `contract:mech.lifecycle.adoption->X.package.release`, `contract:mech.lifecycle.lockfile->svc.health.core`, `contract:mech.lifecycle.adoption->valid.integration.deathmatrix`, `contract:mech.lifecycle.adoption->valid.integration.invariants`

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
