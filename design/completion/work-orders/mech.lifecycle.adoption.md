# Work Order: mech.lifecycle.adoption

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `4991950764faccfd` for `contract:mech.lifecycle.adoption->X.package.release`
- `7e2b708bfa107a72` for `contract:mech.lifecycle.adoption->valid.integration.deathmatrix`
- `2139770ada218f45` for `contract:mech.lifecycle.adoption->valid.integration.invariants`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `mech.lifecycle.adoption`  
**Name**: BootstrapLifecycle adoption protocol  
**Wave**: 7 | **Size**: L | **Chunk**: `lifecycle`

**Description**: Implement BootstrapLifecycle(WorkerLifecycle) in bootstrap_lifecycle.py: constructor takes run_dir, graceful_timeout. spawn(cmd, config) runs the adoption protocol: attach when state shows a live matching daemon; FIFO spawn when held-dead OR stopped; relaunch (launch a fresh bootstrap) after group-killing the orphaned daemon via recorded pgid when the bootstrap is dead. Claims owner.lock (via lockfile.py). Uses BootstrapHandle.wait_for_generation to block for the successor (default 10.0s) or raises BootstrapError -- never returns a proxy for a daemon that never came up. Returns a proxy pinned at the current generation; logs transitions at INFO. ENV-CHANGE PATH: if the desired config env (config sets worker env, e.g. transport vars) differs from the bootstrap's recorded launch env (launch_env_hash), do stop + relaunch the bootstrap instead of a FIFO spawn (worker env is fixed at bootstrap launch; a rare path). Implement rollback_and_restart by delegating file ops to existing lifecycle logic and cycling via FIFO. Usable via Supervisor(..., lifecycle=BootstrapLifecycle(run_dir)) and reconfigure() (takes effect at next spawn). Unit tests: each adoption path (incl. stopped-state) chosen correctly from a synthetic state; env-change triggers stop+relaunch not FIFO spawn; wait_for_generation timeout raises BootstrapError; owner-lock claimed before returning a proxy. Amended for this cycle by spec_v1.0.0 sections 5.2.10, 5.2.13, 5.2.16 (included below; they win on conflict).

This task is reused from the earlier fleet-integration plan (same id). Its original description and acceptance criteria are kept; the amendments in the Specification section below were added for this cycle and win wherever they conflict with older wording (for example the old state schema without `backoff`, or FIFO `stop` exiting the bootstrap).

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. attach path spawns no process when a live matching daemon exists
2. held-dead OR stopped -> FIFO spawn -> new generation -> proxy (direct test for the stopped path)
3. dead bootstrap -> group-kill orphan via pgid -> relaunch -> proxy
4. env-change (config env != recorded launch env) -> stop + relaunch bootstrap, not FIFO spawn (direct test)
5. spawn blocks on wait_for_generation; timeout raises BootstrapError
6. owner.lock claimed before returning; transitions logged INFO; reconfigure() effective at next spawn
7. spawn raises ValueError("pipe transports cannot run under a bootstrap") for pipe and pipe_adapter (F9).
8. config_hash = sha256(json.dumps(config, sort_keys=True)) is passed at launch; every adoption path compares it and on mismatch shuts the bootstrap down (exit) and launches fresh (F12).
9. BootstrapLifecycle.reset() CAS-stops the daemon when the bootstrap is alive (F15).

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `hearthphoenix/lifecycle.py`

**Artifacts you own (write only these)**:
- `hearthphoenix/bootstrap_lifecycle.py (adoption)`
- `tests/test_bootstrap_lifecycle.py`

A parenthetical after a path says which part of a shared file is yours; earlier tasks on the same file have finished before you start and later ones start after you finish, so keep their parts working. Do not edit `hearthphoenix/__init__.py` (the packaging task owns the final export pass) unless it is listed above.

Read several files in one shell call (for example `cat a b c` or `sed -n` ranges), not one tool call per file.

## Specification
Verbatim from `design/completion/spec_v1.0.0.md` (normative for this cycle).

### 5.1 Scope

Everything in the fleet spec §§2 to 4.9, its testing strategy §5 (15 numbered scenarios plus the blanket rule), its conventions §6, and its out-of-scope list §7, as amended by §5.2.

#### 5.2.10 F9 Pipe transport under a bootstrap.

`BootstrapLifecycle.spawn(cmd, config)` raises `ValueError("pipe transports cannot run under a bootstrap")` when `config["HEARTH_PHOENIX_TRANSPORT"]` is `pipe` or `pipe_adapter`, because the bootstrap routes daemon stdio to `bootstrap.log`.

#### 5.2.13 F12 Adoption compares a config hash, not the environment

Resolves cold-read 7. `BootstrapLifecycle` computes `config_hash = sha256(json.dumps(config, sort_keys=True))` over the transport `config` dict it was given (not the ambient environment) and passes it at launch: `BootstrapHandle.launch(..., config_hash: str | None = None)` forwards it as bootstrap CLI flag `--config-hash H`, which the bootstrap writes to `state.json`. Every adoption path (attach, held-dead or stopped spawn) first compares the stored `config_hash` with the new one; on mismatch the lifecycle shuts the bootstrap down (F0 `exit`) and launches a fresh one. Ambient environment differences between supervisor processes therefore never break zero-downtime adoption, and a changed transport config never attaches to a worker on the old settings.

#### 5.2.16 F15 Interrupted updates

Resolves cold-read 2, 3. `Supervisor.update()` writes an intent marker `update.intent` (JSON `{"source": str, "pid": int, "started_at": float}`, atomic) in the snapshot directory before it stops the old worker, and deletes it after the commit or rollback decision completes, on every exit path including exceptions. `Supervisor.start()` checks for the marker before spawning: if present and a safe snapshot exists, it calls `self.lifecycle.reset()`, restores the safe version over `worker_path`, deletes the marker, logs a WARNING, and then spawns. `WorkerLifecycle.reset()` is a new method, a no-op for direct workers; `BootstrapLifecycle.reset()` stops the daemon (CAS make-it-stop) if the bootstrap is alive, so the next `spawn` starts the restored code instead of attaching to an unvalidated incarnation. Worker-path replacement (update and rollback) for directories becomes atomic: copy into a sibling temp directory, rename the current target to `<name>.hp-prev`, rename the temp directory to the target, then delete `<name>.hp-prev`; files keep using `os.replace`.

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

### `contract:mech.lifecycle.adoption->X.package.release`
**Name**: Death-matrix tests exercise BootstrapLifecycle  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `X.package.release`  
**Verification**: test_assertion

**Signature**:
```
output: Supervisor(..., lifecycle=BootstrapLifecycle(run_dir)) usable; adoption attach/spawn/relaunch paths observable
input: X.package.release (Version 0.3.0, entry points, exports, sdist include, packaging test) consumes this output
```
**Invariants**:
- worker-dies: bootstrap records held-dead; Supervisor observes via proxy; respawn via FIFO spawn
- supervisor-dies: worker pid unchanged across supervisor restart (zero downtime, attach path)
- both-die: adoption finds held-dead, cold-starts per policy
- bootstrap-dies: lifecycle relaunches bootstrap after group-killing the orphaned worker via pgid; treated as worker crash
**Side Effects**:
- spawns/kills real processes
**Fixtures**:
- **supervisor-death-zero-downtime** (auto-generated): input `{"row": "supervisor-dies-worker-alive", "kill": "supervisor"}` -> expected `{"worker_pid_before": "P", "worker_pid_after": "P", "downtime": 0, "path": "attach"}`
- **both-die-must-cold-start** (auto-generated): input `{"row": "both-die"}` -> expected error `{"type": "requires-cold-start", "reason": "adoption finds held-dead; must cold-start per Supervisor policy, not silently attach a dead daemon"}`

### `contract:mech.lifecycle.adoption->valid.integration.deathmatrix`
**Name**: Death-matrix tests exercise BootstrapLifecycle  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `valid.integration.deathmatrix`  
**Verification**: test_assertion

**Signature**:
```
output: Supervisor(..., lifecycle=BootstrapLifecycle(run_dir)) usable; adoption attach/spawn/relaunch paths observable
input: each death-matrix row asserted as an integration test against real bootstrap+lifecycle+Supervisor
```
**Invariants**:
- worker-dies: bootstrap records held-dead; Supervisor observes via proxy; respawn via FIFO spawn
- supervisor-dies: worker pid unchanged across supervisor restart (zero downtime, attach path)
- both-die: adoption finds held-dead, cold-starts per policy
- bootstrap-dies: lifecycle relaunches bootstrap after group-killing the orphaned worker via pgid; treated as worker crash
**Side Effects**:
- spawns/kills real processes
**Fixtures**:
- **supervisor-death-zero-downtime**: input `{"row": "supervisor-dies-worker-alive", "kill": "supervisor"}` -> expected `{"worker_pid_before": "P", "worker_pid_after": "P", "downtime": 0, "path": "attach"}`
- **both-die-must-cold-start**: input `{"row": "both-die"}` -> expected error `{"type": "requires-cold-start", "reason": "adoption finds held-dead; must cold-start per Supervisor policy, not silently attach a dead daemon"}`

### `contract:mech.lifecycle.adoption->valid.integration.invariants`
**Name**: Invariants tests exercise adoption + generation pinning  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `valid.integration.invariants`  
**Verification**: test_assertion

**Signature**:
```
output: owner.lock single-authority; proxy generation pinning; adoption attach path binds running new incarnation
input: exactly-one-worker (kill Supervisor mid-update) and generation-supersession (external restart of hold-mode) asserted
```
**Invariants**:
- exactly one worker process-group exists after recovery
- on generation supersession, proxy reports old incarnation exited; next spawn() attaches the running new incarnation at its generation
- two Supervisors can never adopt the same bootstrap (owner lock)
**Side Effects**:
- spawns/kills real processes
**Fixtures**:
- **exactly-one-after-mid-update-kill**: input `{"scenario": "kill Supervisor mid-update()"}` -> expected `{"worker_process_groups": 1}`
- **second-supervisor-blocked**: input `{"scenario": "second Supervisor attaches owned run_dir", "owner_alive": true}` -> expected error `{"type": "BootstrapError", "reason": "owner.lock held by live procid; second Supervisor must be refused (spec 5.12)"}`

## Requires Contracts

### `contract:mech.lifecycle.proxy->mech.lifecycle.adoption`
**Provider**: `mech.lifecycle.proxy` (BootstrapProcessProxy (Popen + exception surface, make-it-stop, generation pinning))  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/bootstrap_lifecycle.py (proxy)`, `tests/test_bootstrap_proxy.py`

**Signature**:
```
output: BootstrapProcessProxy(run_dir, pinned_generation) with poll/pid/returncode/terminate/kill/wait
```
**Invariants you may rely on**:
- proxy pins the generation at creation
- poll() reports old incarnation exited if observed generation supersedes pinned
- BootstrapProcessProxy.superseded (F10) and terminate()/kill() via FIFO stop (F0) are part of this interface.

### `contract:mech.lifecycle.owner-lock->mech.lifecycle.adoption`
**Provider**: `mech.lifecycle.owner-lock` (Owner lock (single-policy-authority) via lockfile.py)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/bootstrap_lifecycle.py (owner lock)`, `tests/test_owner_lock.py`

**Signature**:
```
output: claim_owner(run_dir, procid) -> ok | raise BootstrapError(if live foreign owner); release_owner()
```
**Invariants you may rely on**:
- owner.lock holds owning procid (pid+start_jiffies) written atomically
- a lock whose procid is dead is stale and claimable (reconcile-on-connect)
- a live foreign owner blocks the claim
- Lock records carry a token; a live procid with a different token refuses the claim (F13).

### `contract:mech.handle.cas-api->mech.lifecycle.adoption`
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

### `contract:S.lifecycle.spawn-kill->mech.lifecycle.adoption`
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
**Test artifact path(s)**: `tests/test_bootstrap_lifecycle.py` (allocated by the planner; write your tests here).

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
