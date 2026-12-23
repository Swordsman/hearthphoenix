# Work Order: valid.integration.deathmatrix

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `06a064283d13cafa` for `contract:valid.integration.deathmatrix->valid.integration.invariants`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `valid.integration.deathmatrix`  
**Name**: Death-matrix integration suite  
**Wave**: 8 | **Size**: L | **Chunk**: `integration`

**Description**: Implement each row of the death matrix (spec 2) as an integration test against real bootstrap + BootstrapLifecycle + Supervisor: (a) worker dies, Supervisor alive -> held-dead recorded, Supervisor observes via proxy, respawn via FIFO spawn; (b) Supervisor dies, worker alive -> worker pid unchanged across Supervisor restart (zero downtime, attach path); (c) both die -> adoption finds held-dead, cold-starts per policy; (d) worker's bootstrap dies -> lifecycle relaunches bootstrap after group-killing the orphaned worker via pgid, treated as a worker crash. Builds the shared bootstrap+Supervisor integration harness reused by the invariants task. Amended for this cycle by spec_v1.0.0 sections 5.2.2, 5.2.11 (included below; they win on conflict).

This task is reused from the earlier fleet-integration plan (same id). Its original description and acceptance criteria are kept; the amendments in the Specification section below were added for this cycle and win wherever they conflict with older wording (for example the old state schema without `backoff`, or FIFO `stop` exiting the bootstrap).

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. all four death-matrix rows pass
2. supervisor-death row asserts worker pid unchanged (zero downtime)
3. both-die row asserts cold start (generation continues, never resets to 1)
4. bootstrap-death row leaves no orphaned worker group
5. shared harness finalizer guarantees teardown of every spawned bootstrap/daemon tree even on test failure (stop_all + pgroup kill by recorded pgids); no CI process leaks

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `hearthphoenix/supervisor.py`, `hearthphoenix/bootstrap_lifecycle.py`

**Artifacts you own (write only these)**:
- `tests/integration/test_death_matrix.py`
- `tests/integration/_supervisor_harness.py`

A parenthetical after a path says which part of a shared file is yours; earlier tasks on the same file have finished before you start and later ones start after you finish, so keep their parts working. Do not edit `hearthphoenix/__init__.py` (the packaging task owns the final export pass) unless it is listed above.

Read several files in one shell call (for example `cat a b c` or `sed -n` ranges), not one tool call per file.

## Specification
Verbatim from `design/completion/spec_v1.0.0.md` (normative for this cycle).

### 5.1 Scope

Everything in the fleet spec §§2 to 4.9, its testing strategy §5 (15 numbered scenarios plus the blanket rule), its conventions §6, and its out-of-scope list §7, as amended by §5.2.

#### 5.2.2 F1 Auto-respawn backoff

Fixes R2; resolves cold-read 5, 6. Only an unrequested daemon death counts: a death reaped while status is `running` and no commanded cycle (`restart`, `stop`, `exit`, or a CAS-guarded command from the daemon itself) is in progress. Commanded cycles respawn immediately and leave the counter unchanged. For an unrequested death in `auto` mode: the bootstrap group-kills the dead daemon's process group (fleet §3.1), then schedules the respawn after `delay = min(0.5 * 2**k, 30.0)` seconds, where `k` is the number of consecutive quick deaths including this one (a quick death means the daemon lived less than 10.0 s by `time.monotonic()`); a death that is not quick sets `k = 0`, so its delay is 0.5 s. While waiting, the bootstrap keeps serving FIFO commands and signals (the wait is the `select` timeout, never `sleep`), and the state file shows status `backoff` with `respawn_at` set. During backoff, `restart` and `spawn` spawn at once and cancel the wait; `stop` cancels the wait and records `stopped`; `exit` cancels and exits. An `execvp` failure (child exits 127) is an unrequested quick death like any other. The fleet status model (fleet §6) maps `backoff` to `error`.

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

## Provides Contracts

### `contract:valid.integration.deathmatrix->valid.integration.invariants`
**Name**: Invariants reuse the death-matrix harness  
**Type**: interface | **Scope**: internal | **Maturity**: provisional | **Consumer**: `valid.integration.invariants`  
**Verification**: test_assertion

**Signature**:
```
output: shared bootstrap+Supervisor integration harness (spawn service under BootstrapLifecycle, kill/observe helpers)
input: exactly-one-worker and generation-supersession tests reuse the harness
```
**Invariants**:
- harness observes worker pid/group and generation truthfully across restarts
**Side Effects**:
- spawns processes
**Fixtures**:
- **kill-supervisor-adopt** (auto-generated): input `{"kill": "supervisor"}` -> expected `{"worker_downtime": 0, "adopted": true}`
- **kill-worker** (auto-generated): input `{"kill": "worker in hold mode"}` -> expected error `{"supervisor_decides_restart": true, "error_kind": "crash recorded, not raised"}`

## Requires Contracts

### `contract:mech.lifecycle.adoption->valid.integration.deathmatrix`
**Provider**: `mech.lifecycle.adoption` (BootstrapLifecycle adoption protocol)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/bootstrap_lifecycle.py (adoption)`, `tests/test_bootstrap_lifecycle.py`

**Signature**:
```
output: Supervisor(..., lifecycle=BootstrapLifecycle(run_dir)) usable; adoption attach/spawn/relaunch paths observable
```
**Invariants you may rely on**:
- worker-dies: bootstrap records held-dead; Supervisor observes via proxy; respawn via FIFO spawn
- supervisor-dies: worker pid unchanged across supervisor restart (zero downtime, attach path)
- both-die: adoption finds held-dead, cold-starts per policy
- bootstrap-dies: lifecycle relaunches bootstrap after group-killing the orphaned worker via pgid; treated as worker crash

### `contract:mech.bootstrap.respawn-fifo-env->valid.integration.deathmatrix`
**Provider**: `mech.bootstrap.respawn-fifo-env` (Hold/auto respawn + FIFO command x state matrix + env fixity)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/bootstrap.py (respawn/fifo/env)`, `tests/test_bootstrap_cas.py`, `tests/test_bootstrap_command_matrix.py`, `tests/integration/test_hold_mode.py`

**Signature**:
```
output: hold-mode records held-dead on daemon death and waits for FIFO; group-kill before any respawn; pgid recorded
```
**Invariants you may rely on**:
- hold mode decides nothing (records held-dead, waits)
- at most one daemon process-tree per bootstrap ever
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.

### `contract:mech.bootstrap.backoff-exit->valid.integration.deathmatrix`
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

### `contract:S.supervisor.recovery->valid.integration.deathmatrix`
**Provider**: `S.supervisor.recovery` (Interrupted-update recovery, atomic directory replacement, superseded incarnations)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/supervisor.py (recovery and monitor loop)`, `hearthphoenix/snapshot.py (directory replacement, if needed)`, `tests/test_supervisor_recovery.py`

**Signature**:
```
output: update.intent marker written before the old worker stops and removed on every exit path; start() with a marker restores safe after lifecycle.reset(); monitor treats proc.superseded as rebind, not crash
```
**Invariants you may rely on**:
- the safe version is what runs after a crash mid-update
- a superseded incarnation never counts toward crash loop

## Semantic Conventions
Authoritative interpretations; do not substitute your own. Where a convention and a contract above disagree, the contract governs, and the disagreement is a defect: report `stuck` rather than resolving it yourself.

- **env-prefix**: All environment variables use the HEARTH_PHOENIX_ prefix (no TH), matching the existing quirk. New vars this cycle: HEARTH_PHOENIX_BOOTSTRAP_FIFO, HEARTH_PHOENIX_BOOTSTRAP_STATE, HEARTH_PHOENIX_FLEET_ROOT (CLI default root).
- **timeouts**: All timeouts/intervals are float seconds. Intervals/deadlines are measured with time.monotonic(); on-disk timestamps are wall-clock epoch floats (time.time()).
- **atomic-files**: state/meta/health JSON files are always written atomically (temp file + os.rename in the same directory). Reader robustness: every reader treats a missing or unparseable file -- or a missing directory, including the fleet root itself -- as 'absent' plus a logged warning, never an exception that propagates. A corrupt hand-edited meta.json must not crash the watch loop or a status call.
- **run-dir-layout**: Per-service run dir (0700) holds: fifo (command channel), state.json (bootstrap-owned), meta.json (operator/launch-owned: group, priority, health spec, resurrection record), health.json (watch-loop-owned), owner.lock (policy-authority claim), bootstrap.log (bootstrap+daemon stdio). The fleet root additionally holds watch.lock (single-watcher claim). Every JSON file has exactly one writing component; the log is the deliberate exception, shared by bootstrap and daemon via an inherited append-mode fd.
- **code-style**: AGENTS.md (Code style) is authoritative and rides into every work order: from __future__ import annotations, PEP 604 unions, docstrings on public APIs, stdlib-only, module-level logger = logging.getLogger(__name__), relative intra-package imports.
- **platform**: Linux is the supported target (subreaper, /proc jiffies); non-Linux behavior is best-effort, unchanged from existing code.
- **state-schema-v030**: State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist. Only the bootstrap writes state.json.
- **errors**: Invalid arguments raise ValueError; bootstrap and fleet operational failures raise BootstrapError; contract violations raise ContractViolationError. Error messages name the offending value.
- **signals**: Graceful stop is SIGTERM, then SIGKILL after the stated grace period; a requested shutdown exits with code 0.
- **ports**: Tests never assume port 9876 is free. Use tests/helpers.py free_port() where the port must be known in advance; use port 0 where the API binds and reports it.
- **no-stray-processes**: No test, example or command leaves a process running after it finishes, including on failure; the session leak guard enforces this.

## Testing Requirements
**Test artifact path(s)**: `tests/integration/test_death_matrix.py`, `tests/integration/_supervisor_harness.py` (allocated by the planner; write your tests here).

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
**Chunk**: `integration` (F: integration validation)  
**Boundary contracts this chunk exposes**: `contract:valid.integration.invariants->X.docs.reconcile`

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
