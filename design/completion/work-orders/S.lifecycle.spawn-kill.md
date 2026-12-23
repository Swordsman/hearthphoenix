# Work Order: S.lifecycle.spawn-kill

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `2e4359cf13aea2b8` for `contract:S.lifecycle.spawn-kill->S.supervisor.ops`
- `24fb768e8898d82f` for `contract:S.lifecycle.spawn-kill->S.supervisor.recovery`
- `bce215e70c425529` for `contract:S.lifecycle.spawn-kill->D.wrapper.lifecycle-health`
- `037b4c3c610ef03c` for `contract:S.lifecycle.spawn-kill->mech.lifecycle.proxy`
- `ed081654267cf41f` for `contract:S.lifecycle.spawn-kill->mech.lifecycle.adoption`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `S.lifecycle.spawn-kill`  
**Name**: WorkerLifecycle pipes, idempotent group kill, log hygiene, reset()  
**Wave**: 3 | **Size**: M | **Chunk**: `S`

**Description**: Spec S5, S6, S9, S10 and the WorkerLifecycle.reset() no-op from F15, all in hearthphoenix/lifecycle.py.

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. spawn passes stdin/stdout PIPE (bytes) only for pipe and pipe_adapter transports; otherwise unchanged (direct test).
2. spawn uses start_new_session=True; kill on a worker that started a grandchild sleeper leaves neither alive (SIGTERM to group, SIGKILL after graceful_timeout); ProcessLookupError treated as gone.
3. kill on an already-exited process returns True without signalling; no ContractViolationError precondition remains.
4. With log_mode="file" the parent closes its log handle after Popen (fd count test).
5. WorkerLifecycle.reset() exists and is a no-op.

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `hearthphoenix/lifecycle.py`

**Artifacts you own (write only these)**:
- `hearthphoenix/lifecycle.py`
- `tests/test_lifecycle.py (existing; update)`
- `tests/test_lifecycle_spawn_kill.py`

A parenthetical after a path says which part of a shared file is yours; earlier tasks on the same file have finished before you start and later ones start after you finish, so keep their parts working. Do not edit `hearthphoenix/__init__.py` (the packaging task owns the final export pass) unless it is listed above.

Read several files in one shell call (for example `cat a b c` or `sed -n` ranges), not one tool call per file.

## Specification
Verbatim from `design/completion/spec_v1.0.0.md` (normative for this cycle).

### 7.5 S5 Pipes for pipe transports

Fixes R31. `WorkerLifecycle.spawn(cmd, config)` passes `stdin=subprocess.PIPE, stdout=subprocess.PIPE` (bytes mode, default buffering) when `config.get("HEARTH_PHOENIX_TRANSPORT")` is `pipe` or `pipe_adapter`; stderr follows `log_mode`. Otherwise unchanged.

### 7.6 S6 Idempotent kill

Fixes R15. `WorkerLifecycle.kill(proc, graceful_timeout)` returns `True` without signalling when `proc.poll()` is not `None`. The precondition that raised `ContractViolationError` is removed.

### 7.9 S9 Process groups for direct workers

Resolves cold-read 20. `WorkerLifecycle.spawn` starts the worker with `start_new_session=True`; `WorkerLifecycle.kill` sends SIGTERM to the worker's process group (`os.killpg(proc.pid, ...)`), waits `graceful_timeout`, then SIGKILL to the group, and treats `ProcessLookupError` as already gone. A worker's own helper processes therefore never outlive a hotswap.

### 7.10 S10 Log handle hygiene

Resolves cold-read 24. With `log_mode="file"`, `spawn` closes its copy of the log file handle right after `Popen` returns.

#### 5.2.16 F15 Interrupted updates

Resolves cold-read 2, 3. `Supervisor.update()` writes an intent marker `update.intent` (JSON `{"source": str, "pid": int, "started_at": float}`, atomic) in the snapshot directory before it stops the old worker, and deletes it after the commit or rollback decision completes, on every exit path including exceptions. `Supervisor.start()` checks for the marker before spawning: if present and a safe snapshot exists, it calls `self.lifecycle.reset()`, restores the safe version over `worker_path`, deletes the marker, logs a WARNING, and then spawns. `WorkerLifecycle.reset()` is a new method, a no-op for direct workers; `BootstrapLifecycle.reset()` stops the daemon (CAS make-it-stop) if the bootstrap is alive, so the next `spawn` starts the restored code instead of attaching to an unvalidated incarnation. Worker-path replacement (update and rollback) for directories becomes atomic: copy into a sibling temp directory, rename the current target to `<name>.hp-prev`, rename the temp directory to the target, then delete `<name>.hp-prev`; files keep using `os.replace`.

## Provides Contracts

### `contract:S.lifecycle.spawn-kill->S.supervisor.ops`
**Name**: WorkerLifecycle spawn/kill/reset semantics  
**Type**: interface | **Scope**: internal | **Maturity**: provisional | **Consumer**: `S.supervisor.ops`  
**Verification**: test_assertion

**Signature**:
```
output: WorkerLifecycle.spawn(cmd, config) -> Popen (new session; PIPE stdin/stdout for pipe and pipe_adapter); kill(proc, graceful_timeout) -> True (group SIGTERM then SIGKILL; idempotent on exited proc); reset() -> None (no-op)
input: S.supervisor.ops (Supervisor operation lock, update result shape, start(wait_healthy), no orphan on stop) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- kill never raises for an already-exited process
- no process from the worker group survives kill
- log file handle closed in parent after Popen
**Side Effects**:
- starts and signals process groups
**Fixtures**:
- **pipe-transport-gets-pipes**: input `{"config": {"HEARTH_PHOENIX_TRANSPORT": "pipe"}}` -> expected `{"proc.stdin": "not None", "proc.stdout": "not None"}`
- **kill-exited**: input `{"proc": "already exited (poll() == 0)"}` -> expected error `{"returns": true, "signals_sent": 0, "error_kind": "no ContractViolationError"}`

### `contract:S.lifecycle.spawn-kill->S.supervisor.recovery`
**Name**: WorkerLifecycle spawn/kill/reset semantics  
**Type**: interface | **Scope**: internal | **Maturity**: provisional | **Consumer**: `S.supervisor.recovery`  
**Verification**: test_assertion

**Signature**:
```
output: WorkerLifecycle.spawn(cmd, config) -> Popen (new session; PIPE stdin/stdout for pipe and pipe_adapter); kill(proc, graceful_timeout) -> True (group SIGTERM then SIGKILL; idempotent on exited proc); reset() -> None (no-op)
input: S.supervisor.recovery (Interrupted-update recovery, atomic directory replacement, superseded incarnations) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- kill never raises for an already-exited process
- no process from the worker group survives kill
- log file handle closed in parent after Popen
**Side Effects**:
- starts and signals process groups
**Fixtures**:
- **pipe-transport-gets-pipes**: input `{"config": {"HEARTH_PHOENIX_TRANSPORT": "pipe"}}` -> expected `{"proc.stdin": "not None", "proc.stdout": "not None"}`
- **kill-exited**: input `{"proc": "already exited (poll() == 0)"}` -> expected error `{"returns": true, "signals_sent": 0, "error_kind": "no ContractViolationError"}`

### `contract:S.lifecycle.spawn-kill->D.wrapper.lifecycle-health`
**Name**: WorkerLifecycle spawn/kill/reset semantics  
**Type**: interface | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `D.wrapper.lifecycle-health`  
**Verification**: test_assertion

**Signature**:
```
output: WorkerLifecycle.spawn(cmd, config) -> Popen (new session; PIPE stdin/stdout for pipe and pipe_adapter); kill(proc, graceful_timeout) -> True (group SIGTERM then SIGKILL; idempotent on exited proc); reset() -> None (no-op)
input: D.wrapper.lifecycle-health (DaemonWrapper default lifecycle, backend-health state, pipe backend binding) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- kill never raises for an already-exited process
- no process from the worker group survives kill
- log file handle closed in parent after Popen
**Side Effects**:
- starts and signals process groups
**Fixtures**:
- **pipe-transport-gets-pipes**: input `{"config": {"HEARTH_PHOENIX_TRANSPORT": "pipe"}}` -> expected `{"proc.stdin": "not None", "proc.stdout": "not None"}`
- **kill-exited**: input `{"proc": "already exited (poll() == 0)"}` -> expected error `{"returns": true, "signals_sent": 0, "error_kind": "no ContractViolationError"}`

### `contract:S.lifecycle.spawn-kill->mech.lifecycle.proxy`
**Name**: WorkerLifecycle spawn/kill/reset semantics  
**Type**: interface | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `mech.lifecycle.proxy`  
**Verification**: test_assertion

**Signature**:
```
output: WorkerLifecycle.spawn(cmd, config) -> Popen (new session; PIPE stdin/stdout for pipe and pipe_adapter); kill(proc, graceful_timeout) -> True (group SIGTERM then SIGKILL; idempotent on exited proc); reset() -> None (no-op)
input: mech.lifecycle.proxy (BootstrapProcessProxy (Popen + exception surface, make-it-stop, generation pinning)) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- kill never raises for an already-exited process
- no process from the worker group survives kill
- log file handle closed in parent after Popen
**Side Effects**:
- starts and signals process groups
**Fixtures**:
- **pipe-transport-gets-pipes**: input `{"config": {"HEARTH_PHOENIX_TRANSPORT": "pipe"}}` -> expected `{"proc.stdin": "not None", "proc.stdout": "not None"}`
- **kill-exited**: input `{"proc": "already exited (poll() == 0)"}` -> expected error `{"returns": true, "signals_sent": 0, "error_kind": "no ContractViolationError"}`

### `contract:S.lifecycle.spawn-kill->mech.lifecycle.adoption`
**Name**: WorkerLifecycle spawn/kill/reset semantics  
**Type**: interface | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `mech.lifecycle.adoption`  
**Verification**: test_assertion

**Signature**:
```
output: WorkerLifecycle.spawn(cmd, config) -> Popen (new session; PIPE stdin/stdout for pipe and pipe_adapter); kill(proc, graceful_timeout) -> True (group SIGTERM then SIGKILL; idempotent on exited proc); reset() -> None (no-op)
input: mech.lifecycle.adoption (BootstrapLifecycle adoption protocol) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- kill never raises for an already-exited process
- no process from the worker group survives kill
- log file handle closed in parent after Popen
**Side Effects**:
- starts and signals process groups
**Fixtures**:
- **pipe-transport-gets-pipes**: input `{"config": {"HEARTH_PHOENIX_TRANSPORT": "pipe"}}` -> expected `{"proc.stdin": "not None", "proc.stdout": "not None"}`
- **kill-exited**: input `{"proc": "already exited (poll() == 0)"}` -> expected error `{"returns": true, "signals_sent": 0, "error_kind": "no ContractViolationError"}`

## Requires Contracts

### `contract:T.infra.leak-guard->S.lifecycle.spawn-kill`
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

### `contract:S.transports.parser-tolerance->S.lifecycle.spawn-kill`
**Provider**: `S.transports.parser-tolerance` (Transport parsers accept ok and healthy; REST HTTPError parsing)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/transports/file.py`, `hearthphoenix/transports/socket.py`, `hearthphoenix/transports/pipe.py`, `hearthphoenix/transports/rest.py`, `tests/test_transports/test_parser_tolerance.py`

**Signature**:
```
output: FileTransport/SocketTransport/PipeTransport.health_check -> HealthResult HEALTHY for status "ok" or "healthy"; RestTransport maps HTTPError JSON body status to HealthStatus
```
**Invariants you may rely on**:
- unknown status maps to UNHEALTHY
- RestTransport stays connected after an HTTPError reply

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
**Test artifact path(s)**: `tests/test_lifecycle.py (existing; update)`, `tests/test_lifecycle_spawn_kill.py` (allocated by the planner; write your tests here).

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
