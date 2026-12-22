# Work Order: S.supervisor.ops

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `cb7f52422f021704` for `contract:S.supervisor.ops->S.supervisor.recovery`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `S.supervisor.ops`  
**Name**: Supervisor operation lock, update result shape, start(wait_healthy), no orphan on stop  
**Wave**: 4 | **Size**: M | **Chunk**: `S`

**Description**: Spec S1, S2, S3, S4, S8 in hearthphoenix/supervisor.py.

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. Two threads calling update() concurrently run one after the other (op lock); lock order _op_lock then _lock; no lifecycle call or transport hook happens under _lock (instrumented fake lifecycle test).
2. Every update() return is {success, action, state, health: HealthResult} for all four actions (commit, rollback, rollback-failed-recovered, rollback-failed), state equals the actual state.
3. update() with worker_path None raises ValueError("update() requires worker_path") before touching the worker.
4. start(wait_healthy=True) on an unhealthy worker stops it, resets to cold, raises RuntimeError with the health message; default start unchanged.
5. stop() during a monitor-thread restart leaves no live worker (race test with a fake lifecycle).
6. State names remain cold, running, updated, rolling_back, degraded, unrecoverable.

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `hearthphoenix/supervisor.py`, `hearthphoenix/lifecycle.py`

**Artifacts you own (write only these)**:
- `hearthphoenix/supervisor.py`
- `tests/test_supervisor.py (existing; update)`
- `tests/test_supervisor_ops.py`

A parenthetical after a path says which part of a shared file is yours; earlier tasks on the same file have finished before you start and later ones start after you finish, so keep their parts working. Do not edit `hearthphoenix/__init__.py` (the packaging task owns the final export pass) unless it is listed above.

Read several files in one shell call (for example `cat a b c` or `sed -n` ranges), not one tool call per file.

## Specification
Verbatim from `design/completion/spec_v1.0.0.md` (normative for this cycle).

### 7.1 S1 Operation lock

Fixes R6. `Supervisor` gains `self._op_lock = threading.RLock()`. `start()`, `update()`, `stop()` and `reconfigure()` each hold it for their whole duration, so concurrent calls run one after another. The existing `self._lock` still guards state fields; lock order is always `_op_lock` then `_lock`. The monitor thread never takes `_op_lock` (it continues to skip work while state is `updated` or `rolling_back`). No lifecycle call (`spawn`, `kill`, `rollback_and_restart`, `reset`, `await_healthy`) and no transport hook is made while holding `_lock`; `_lock` is held only to read or write fields, because a `BootstrapLifecycle` call can block for seconds.

### 7.2 S2 Every update result carries a health result

Fixes N-B. `update()` always returns `{"success": bool, "action": str, "state": str, "health": HealthResult}`. Actions: `commit`; `rollback` (rollback healthy); `rollback-failed-recovered` (cold restart succeeded; `health` is the failed rollback result); `rollback-failed` (`health` is the failed rollback result). `state` is the supervisor's actual state after the call.

### 7.3 S3 `update()` requires a worker path.

`update()` raises `ValueError("update() requires worker_path")` when `worker_path` is `None`, before touching the running worker (today it would restart the unchanged command and report a misleading result).

### 7.4 S4 `start(wait_healthy: bool = False, timeout: float = 10.0)`

Fixes R5 by option. With `wait_healthy=True`, after spawning, `start()` waits through `lifecycle.await_healthy` with the configured health check (or the transport's); if unhealthy it stops the worker, resets to `cold`, and raises `RuntimeError` with the health message. Default behavior is unchanged.

### 7.8 S8 No orphan worker after stop.

`Supervisor.stop()` must leave no live worker even when called while the monitor thread is mid-restart: after joining the monitor thread, `stop()` re-checks `self._proc` and kills any worker started during the join.

### 7.7 S7 State names follow the code

Decides R7 and R8: `cold`, `running`, `updated`, `rolling_back`, `degraded`, `unrecoverable`. Docs change, code does not.

## Provides Contracts

### `contract:S.supervisor.ops->S.supervisor.recovery`
**Name**: Supervisor op lock and update result shape  
**Type**: interface | **Scope**: internal | **Maturity**: provisional | **Consumer**: `S.supervisor.recovery`  
**Verification**: test_assertion

**Signature**:
```
output: Supervisor.update(...) -> {"success": bool, "action": "commit"|"rollback"|"rollback-failed-recovered"|"rollback-failed", "state": str, "health": HealthResult}; start(wait_healthy=False, timeout=10.0); start/update/stop/reconfigure serialized by _op_lock
input: S.supervisor.recovery (Interrupted-update recovery, atomic directory replacement, superseded incarnations) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- health key always present
- state equals the actual supervisor state after the call
- update() without worker_path raises ValueError before touching the worker
**Side Effects**:
- spawns/kills workers through the lifecycle
**Fixtures**:
- **healthy-update-commits**: input `{"v1": "healthy", "v2": "healthy"}` -> expected `{"success": true, "action": "commit", "state": "running", "health.status": "healthy"}`
- **no-worker-path**: input `{"worker_path": null, "call": "update(...)"}` -> expected error `{"raises": "ValueError", "message": "update() requires worker_path"}`

## Requires Contracts

### `contract:S.lifecycle.spawn-kill->S.supervisor.ops`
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
**Test artifact path(s)**: `tests/test_supervisor.py (existing; update)`, `tests/test_supervisor_ops.py` (allocated by the planner; write your tests here).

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
