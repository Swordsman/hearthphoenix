# Work Order: S.supervisor.recovery

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `a917fbf849ceddb1` for `contract:S.supervisor.recovery->W.matrix.transport-e2e`
- `a892d6d0b3460e49` for `contract:S.supervisor.recovery->X.examples.all`
- `8e0373fe08bde734` for `contract:S.supervisor.recovery->valid.integration.deathmatrix`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `S.supervisor.recovery`  
**Name**: Interrupted-update recovery, atomic directory replacement, superseded incarnations  
**Wave**: 5 | **Size**: M | **Chunk**: `S`

**Description**: F15 Supervisor side (update.intent marker, restore-on-start via lifecycle.reset(), atomic directory replacement) and F10 monitor-loop handling of proxy.superseded, in supervisor.py (and snapshot.py if the restore code lives there).

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. update() writes update.intent (atomic JSON source/pid/started_at) before stopping the old worker and removes it on every exit path, including an exception raised mid-update (direct tests).
2. start() with a marker and a safe snapshot calls lifecycle.reset(), restores safe over worker_path, deletes the marker, logs WARNING, then spawns.
3. Directory worker paths are replaced via sibling temp dir, rename to <name>.hp-prev, rename temp to target, delete .hp-prev; an interruption simulated between renames never leaves the target missing and <name>.hp-prev absent at the same time.
4. A fake proc with superseded=True makes the monitor log INFO, record no crash, skip rollback_and_restart and call lifecycle.spawn(cmd, config); a proc without the attribute behaves as before.

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `hearthphoenix/supervisor.py`, `hearthphoenix/snapshot.py`

**Artifacts you own (write only these)**:
- `hearthphoenix/supervisor.py (recovery and monitor loop)`
- `hearthphoenix/snapshot.py (directory replacement, if needed)`
- `tests/test_supervisor_recovery.py`

A parenthetical after a path says which part of a shared file is yours; earlier tasks on the same file have finished before you start and later ones start after you finish, so keep their parts working. Do not edit `hearthphoenix/__init__.py` (the packaging task owns the final export pass) unless it is listed above.

Read several files in one shell call (for example `cat a b c` or `sed -n` ranges), not one tool call per file.

## Specification
Verbatim from `design/completion/spec_v1.0.0.md` (normative for this cycle).

#### 5.2.16 F15 Interrupted updates

Resolves cold-read 2, 3. `Supervisor.update()` writes an intent marker `update.intent` (JSON `{"source": str, "pid": int, "started_at": float}`, atomic) in the snapshot directory before it stops the old worker, and deletes it after the commit or rollback decision completes, on every exit path including exceptions. `Supervisor.start()` checks for the marker before spawning: if present and a safe snapshot exists, it calls `self.lifecycle.reset()`, restores the safe version over `worker_path`, deletes the marker, logs a WARNING, and then spawns. `WorkerLifecycle.reset()` is a new method, a no-op for direct workers; `BootstrapLifecycle.reset()` stops the daemon (CAS make-it-stop) if the bootstrap is alive, so the next `spawn` starts the restored code instead of attaching to an unvalidated incarnation. Worker-path replacement (update and rollback) for directories becomes atomic: copy into a sibling temp directory, rename the current target to `<name>.hp-prev`, rename the temp directory to the target, then delete `<name>.hp-prev`; files keep using `os.replace`.

#### 5.2.11 F10 Superseded incarnations are not crashes

Resolves cold-read 19; amends fleet §4.3 "Supervisor's code does not change". `BootstrapProcessProxy` gains a read-only attribute `superseded: bool`, true when `poll()` reports exit only because the observed generation moved past the pinned one while a daemon is running. The Supervisor's monitor loop checks `getattr(proc, "superseded", False)`: when true it logs at INFO, records no crash, does not call `rollback_and_restart`, and calls `lifecycle.spawn(cmd, config)` (which takes the adoption attach path) to bind the new incarnation. Direct-Popen workers never set the attribute, so their behavior is unchanged.

## Provides Contracts

### `contract:S.supervisor.recovery->W.matrix.transport-e2e`
**Name**: Interrupted updates recover; superseded incarnations rebind  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `W.matrix.transport-e2e`  
**Verification**: test_assertion

**Signature**:
```
output: update.intent marker written before the old worker stops and removed on every exit path; start() with a marker restores safe after lifecycle.reset(); monitor treats proc.superseded as rebind, not crash
input: W.matrix.transport-e2e (Supervised hotswap commit and rollback on all five transports) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- the safe version is what runs after a crash mid-update
- a superseded incarnation never counts toward crash loop
**Side Effects**:
- writes and deletes <snapshot_dir>/update.intent; replaces worker_path directories via .hp-prev rename
**Fixtures**:
- **restart-after-interrupted-update**: input `{"snapshot_dir": "has safe + update.intent", "call": "start()"}` -> expected `{"worker_path_content": "safe version", "update.intent_exists": false, "lifecycle.reset_calls": 1}`
- **superseded-not-crash**: input `{"proc.superseded": true}` -> expected error `{"crash_count_delta": 0, "rollback_and_restart_calls": 0, "spawn_calls": 1, "error_kind": "none raised"}`

### `contract:S.supervisor.recovery->X.examples.all`
**Name**: Interrupted updates recover; superseded incarnations rebind  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `X.examples.all`  
**Verification**: test_assertion

**Signature**:
```
output: update.intent marker written before the old worker stops and removed on every exit path; start() with a marker restores safe after lifecycle.reset(); monitor treats proc.superseded as rebind, not crash
input: X.examples.all (Every example runs as an automated test) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- the safe version is what runs after a crash mid-update
- a superseded incarnation never counts toward crash loop
**Side Effects**:
- writes and deletes <snapshot_dir>/update.intent; replaces worker_path directories via .hp-prev rename
**Fixtures**:
- **restart-after-interrupted-update**: input `{"snapshot_dir": "has safe + update.intent", "call": "start()"}` -> expected `{"worker_path_content": "safe version", "update.intent_exists": false, "lifecycle.reset_calls": 1}`
- **superseded-not-crash**: input `{"proc.superseded": true}` -> expected error `{"crash_count_delta": 0, "rollback_and_restart_calls": 0, "spawn_calls": 1, "error_kind": "none raised"}`

### `contract:S.supervisor.recovery->valid.integration.deathmatrix`
**Name**: Interrupted updates recover; superseded incarnations rebind  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `valid.integration.deathmatrix`  
**Verification**: test_assertion

**Signature**:
```
output: update.intent marker written before the old worker stops and removed on every exit path; start() with a marker restores safe after lifecycle.reset(); monitor treats proc.superseded as rebind, not crash
input: valid.integration.deathmatrix (Death-matrix integration suite) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- the safe version is what runs after a crash mid-update
- a superseded incarnation never counts toward crash loop
**Side Effects**:
- writes and deletes <snapshot_dir>/update.intent; replaces worker_path directories via .hp-prev rename
**Fixtures**:
- **restart-after-interrupted-update**: input `{"snapshot_dir": "has safe + update.intent", "call": "start()"}` -> expected `{"worker_path_content": "safe version", "update.intent_exists": false, "lifecycle.reset_calls": 1}`
- **superseded-not-crash**: input `{"proc.superseded": true}` -> expected error `{"crash_count_delta": 0, "rollback_and_restart_calls": 0, "spawn_calls": 1, "error_kind": "none raised"}`

## Requires Contracts

### `contract:S.supervisor.ops->S.supervisor.recovery`
**Provider**: `S.supervisor.ops` (Supervisor operation lock, update result shape, start(wait_healthy), no orphan on stop)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/supervisor.py`, `tests/test_supervisor.py (existing; update)`, `tests/test_supervisor_ops.py`

**Signature**:
```
output: Supervisor.update(...) -> {"success": bool, "action": "commit"|"rollback"|"rollback-failed-recovered"|"rollback-failed", "state": str, "health": HealthResult}; start(wait_healthy=False, timeout=10.0); start/update/stop/reconfigure serialized by _op_lock
```
**Invariants you may rely on**:
- health key always present
- state equals the actual supervisor state after the call
- update() without worker_path raises ValueError before touching the worker

### `contract:S.lifecycle.spawn-kill->S.supervisor.recovery`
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
- **timeouts**: All timeouts/intervals are float seconds. Intervals/deadlines are measured with time.monotonic(); on-disk timestamps are wall-clock epoch floats (time.time()).
- **atomic-files**: state/meta/health JSON files are always written atomically (temp file + os.rename in the same directory). Reader robustness: every reader treats a missing or unparseable file -- or a missing directory, including the fleet root itself -- as 'absent' plus a logged warning, never an exception that propagates. A corrupt hand-edited meta.json must not crash the watch loop or a status call.
- **run-dir-layout**: Per-service run dir (0700) holds: fifo (command channel), state.json (bootstrap-owned), meta.json (operator/launch-owned: group, priority, health spec, resurrection record), health.json (watch-loop-owned), owner.lock (policy-authority claim), bootstrap.log (bootstrap+daemon stdio). The fleet root additionally holds watch.lock (single-watcher claim). Every JSON file has exactly one writing component; the log is the deliberate exception, shared by bootstrap and daemon via an inherited append-mode fd.
- **code-style**: AGENTS.md (Code style) is authoritative and rides into every work order: from __future__ import annotations, PEP 604 unions, docstrings on public APIs, stdlib-only, module-level logger = logging.getLogger(__name__), relative intra-package imports.
- **platform**: Linux is the supported target (subreaper, /proc jiffies); non-Linux behavior is best-effort, unchanged from existing code.
- **wire-formats**: Wire formats are those of spec_v1.0.0 section 3 and 6.1; replies are single-line UTF-8 JSON objects terminated by \n.
- **health-vocabulary**: HealthStatus values healthy, degraded, unhealthy, crash_loop on the wire; the file heartbeat alone writes "ok" for healthy; parent-side parsers accept "ok" and "healthy" as healthy.
- **errors**: Invalid arguments raise ValueError; bootstrap and fleet operational failures raise BootstrapError; contract violations raise ContractViolationError. Error messages name the offending value.
- **signals**: Graceful stop is SIGTERM, then SIGKILL after the stated grace period; a requested shutdown exits with code 0.
- **ports**: Tests never assume port 9876 is free. Use tests/helpers.py free_port() where the port must be known in advance; use port 0 where the API binds and reports it.
- **no-stray-processes**: No test, example or command leaves a process running after it finishes, including on failure; the session leak guard enforces this.

## Testing Requirements
**Test artifact path(s)**: `tests/test_supervisor_recovery.py` (allocated by the planner; write your tests here).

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
**Chunk**: `S` (Supervisor and lifecycle)  
**Boundary contracts this chunk exposes**: `contract:S.supervisor.recovery->W.matrix.transport-e2e`, `contract:S.transports.parser-tolerance->W.matrix.transport-e2e`, `contract:S.lifecycle.spawn-kill->D.wrapper.lifecycle-health`, `contract:S.supervisor.recovery->X.examples.all`, `contract:S.lifecycle.spawn-kill->mech.lifecycle.proxy`, `contract:S.lifecycle.spawn-kill->mech.lifecycle.adoption`, `contract:S.supervisor.recovery->valid.integration.deathmatrix`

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
