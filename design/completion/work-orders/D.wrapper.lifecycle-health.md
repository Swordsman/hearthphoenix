# Work Order: D.wrapper.lifecycle-health

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `f8e8e47ddebdd856` for `contract:D.wrapper.lifecycle-health->X.examples.all`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `D.wrapper.lifecycle-health`  
**Name**: DaemonWrapper default lifecycle, backend-health state, pipe backend binding  
**Wave**: 4 | **Size**: M | **Chunk**: `D`

**Description**: Spec D1, D2 and D7 wrapper side (set_process after spawn and each restart) in hearthphoenix/wrappers/daemon_wrapper.py.

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. manage_daemon=True with lifecycle None creates WorkerLifecycle and starts the daemon; Supervisor.wrap_daemon(...) yields a wrapper that starts its daemon (integration test with echo_daemon).
2. manage_daemon=False starts and kills nothing; state follows backend health only.
3. After unhealthy_threshold consecutive non-HEALTHY checks state is degraded; first HEALTHY returns running; unrecoverable is never left automatically; status() adds consecutive_health_failures.
4. With a pipe backend, backend.set_process(proc) is called after spawn and after each restart; a request round-trips through a pipe daemon.
5. A wrapper with an HTTP frontend on port 0 and a socket or HTTP backend serves end to end and leaves no process after stop().

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `hearthphoenix/wrappers/daemon_wrapper.py`, `hearthphoenix/lifecycle.py`, `tests/integration/echo_daemon.py`

**Artifacts you own (write only these)**:
- `hearthphoenix/wrappers/daemon_wrapper.py`
- `tests/test_daemon_wrapper.py (existing; update)`
- `tests/integration/test_daemon_wrapper_integration.py (existing; update)`
- `tests/integration/test_daemon_wrapper_e2e.py`

A parenthetical after a path says which part of a shared file is yours; earlier tasks on the same file have finished before you start and later ones start after you finish, so keep their parts working. Do not edit `hearthphoenix/__init__.py` (the packaging task owns the final export pass) unless it is listed above.

Read several files in one shell call (for example `cat a b c` or `sed -n` ranges), not one tool call per file.

## Specification
Verbatim from `design/completion/spec_v1.0.0.md` (normative for this cycle).

### 8.1 D1 Default lifecycle

Fixes R23, N-C. `DaemonWrapper.__init__` gains `manage_daemon: bool = True`. When `manage_daemon` is true and `lifecycle` is `None`, the wrapper creates `WorkerLifecycle()`. When false, no daemon is started or killed (attach to an external daemon) and state is driven by backend health alone (D2). `Supervisor.wrap_daemon(...)` therefore produces a wrapper that starts its daemon.

### 8.2 D2 Backend health drives state

Fixes R24, R25; matches AGENTS key decision 2. The monitor thread runs whenever the wrapper is started (also with `manage_daemon=False`). Every `health_interval` seconds (constructor param, default 5.0) it evaluates backend health: the custom `health_check` if given, else `backend.health_check(timeout=2.0)`. After `unhealthy_threshold` (default 3) consecutive non-HEALTHY results the state becomes `degraded`; the first HEALTHY result returns it to `running`. Daemon death handling (restart, crash loop, `unrecoverable`) is unchanged and takes precedence; `unrecoverable` is never left automatically. `status()` keeps its current keys and adds `consecutive_health_failures`.

### 8.7 D7 Pipe adapter frontend and backend binding

Fixes R30 part, R31 part. `PipeAdapter`'s default direction becomes `BACKEND`. With `FRONTEND` or `BIDIRECTIONAL`, `start()` begins a frontend loop on a daemon thread that reads JSON lines `{"action","payload"}` from `in_stream` and writes `{"action","payload"}` reply lines to `out_stream` (constructor params, defaults `sys.stdin.buffer` and `sys.stdout.buffer`), calling the registered request handler; EOF ends the loop. `DaemonWrapper.start()` calls `backend.set_process(proc)` after spawning when the backend has `set_process`, and does the same after each restart.

## Provides Contracts

### `contract:D.wrapper.lifecycle-health->X.examples.all`
**Name**: DaemonWrapper manages its daemon and reports backend health  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `X.examples.all`  
**Verification**: test_assertion

**Signature**:
```
output: DaemonWrapper(manage_daemon=True, health_interval=5.0, unhealthy_threshold=3, ...) starts its daemon via WorkerLifecycle by default; state running/degraded follows backend health; status() includes consecutive_health_failures
input: X.examples.all (Every example runs as an automated test) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- unrecoverable is never left automatically
- manage_daemon=False starts and kills nothing
**Side Effects**:
- spawns and kills the wrapped daemon when managing it
**Fixtures**:
- **wrap-daemon-starts**: input `{"call": "Supervisor.wrap_daemon(echo_daemon cmd, frontends=[http port 0], backend=socket)"}` -> expected `{"daemon_running": true, "request_roundtrip": "ok"}`
- **backend-unhealthy-degrades**: input `{"backend_health": ["unhealthy", "unhealthy", "unhealthy"], "unhealthy_threshold": 3}` -> expected error `{"state": "degraded", "error_kind": "state transition, no exception"}`

## Requires Contracts

### `contract:S.lifecycle.spawn-kill->D.wrapper.lifecycle-health`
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

### `contract:D.adapters.direction->D.wrapper.lifecycle-health`
**Provider**: `D.adapters.direction` (Adapter direction coercion, CLI backend-only, pipe frontend loop)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/wrappers/adapters/base.py`, `hearthphoenix/wrappers/adapters/cli_adapter.py`, `hearthphoenix/wrappers/adapters/pipe_adapter.py`, `hearthphoenix/wrappers/adapters/socket_adapter.py`, `hearthphoenix/wrappers/adapters/http_adapter.py (constructor coercion only)`, `tests/test_wrappers_adapters/test_direction_and_pipe_frontend.py`, `tests/test_wrappers_adapters/test_cli_adapter.py (existing; update)`, `tests/test_wrappers_adapters/test_pipe_adapter.py (existing; update)`

**Signature**:
```
output: Adapter(direction: InterfaceDirection | str); CliAdapter BACKEND only; PipeAdapter default BACKEND with FRONTEND loop over in_stream/out_stream; set_process(proc) on PipeAdapter backend
```
**Invariants you may rely on**:
- invalid direction raises ValueError
- string directions convert via InterfaceDirection(value)

### `contract:D.registry.admission->D.wrapper.lifecycle-health`
**Provider**: `D.registry.admission` (InterfaceRegistry in-flight admission limit)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/wrappers/interface_registry.py`, `tests/test_interface_registry_admission.py`

**Signature**:
```
output: InterfaceRegistry.register(adapter, queue_size=100); excess in-flight requests rejected with Message(action="error", payload={"reason":"queue_overflow"}, metadata={"source": name, "error_code": "QUEUE_OVERFLOW"}); overflow_count(name) -> int
```
**Invariants you may rely on**:
- rejection is immediate, never blocking
- admitted requests are never evicted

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
**Test artifact path(s)**: `tests/test_daemon_wrapper.py (existing; update)`, `tests/integration/test_daemon_wrapper_integration.py (existing; update)`, `tests/integration/test_daemon_wrapper_e2e.py` (allocated by the planner; write your tests here).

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
**Chunk**: `D` (Daemon wrapper and adapters)  
**Boundary contracts this chunk exposes**: `contract:D.wrapper.lifecycle-health->X.examples.all`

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
