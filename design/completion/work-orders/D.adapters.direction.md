# Work Order: D.adapters.direction

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `dca5ad891d84df27` for `contract:D.adapters.direction->D.wrapper.lifecycle-health`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `D.adapters.direction`  
**Name**: Adapter direction coercion, CLI backend-only, pipe frontend loop  
**Wave**: 3 | **Size**: M | **Chunk**: `D`

**Description**: Spec D5 (all adapter constructors), D6 (CliAdapter backend only) and D7 adapter side (PipeAdapter frontend loop, default BACKEND).

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. Every adapter accepts InterfaceDirection or "frontend"/"backend"/"bidirectional" and raises ValueError otherwise (table test over all four adapters).
2. CliAdapter defaults to BACKEND; FRONTEND or BIDIRECTIONAL raises ValueError("CliAdapter supports BACKEND only"); the NOT_IMPLEMENTED path is gone.
3. PipeAdapter defaults to BACKEND; as FRONTEND over in-memory byte streams it answers each request line via the registered handler and ends on EOF.

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `hearthphoenix/wrappers/adapters/*.py`

**Artifacts you own (write only these)**:
- `hearthphoenix/wrappers/adapters/base.py`
- `hearthphoenix/wrappers/adapters/cli_adapter.py`
- `hearthphoenix/wrappers/adapters/pipe_adapter.py`
- `hearthphoenix/wrappers/adapters/socket_adapter.py`
- `hearthphoenix/wrappers/adapters/http_adapter.py (constructor coercion only)`
- `tests/test_wrappers_adapters/test_direction_and_pipe_frontend.py`
- `tests/test_wrappers_adapters/test_cli_adapter.py (existing; update)`
- `tests/test_wrappers_adapters/test_pipe_adapter.py (existing; update)`

A parenthetical after a path says which part of a shared file is yours; earlier tasks on the same file have finished before you start and later ones start after you finish, so keep their parts working. Do not edit `hearthphoenix/__init__.py` (the packaging task owns the final export pass) unless it is listed above.

Read several files in one shell call (for example `cat a b c` or `sed -n` ranges), not one tool call per file.

## Specification
Verbatim from `design/completion/spec_v1.0.0.md` (normative for this cycle).

### 8.5 D5 Direction coercion

Fixes R33 in code as well as docs. Every adapter constructor accepts `InterfaceDirection` or its string value (`"frontend"`, `"backend"`, `"bidirectional"`); strings are converted with `InterfaceDirection(value)`; any other value raises `ValueError`.

### 8.6 D6 CLI adapter is backend-only

Fixes R30 part. `CliAdapter`'s default direction becomes `BACKEND`; constructing it with `FRONTEND` or `BIDIRECTIONAL` raises `ValueError("CliAdapter supports BACKEND only")`. The `NOT_IMPLEMENTED` frontend path is removed.

### 8.7 D7 Pipe adapter frontend and backend binding

Fixes R30 part, R31 part. `PipeAdapter`'s default direction becomes `BACKEND`. With `FRONTEND` or `BIDIRECTIONAL`, `start()` begins a frontend loop on a daemon thread that reads JSON lines `{"action","payload"}` from `in_stream` and writes `{"action","payload"}` reply lines to `out_stream` (constructor params, defaults `sys.stdin.buffer` and `sys.stdout.buffer`), calling the registered request handler; EOF ends the loop. `DaemonWrapper.start()` calls `backend.set_process(proc)` after spawning when the backend has `set_process`, and does the same after each restart.

## Provides Contracts

### `contract:D.adapters.direction->D.wrapper.lifecycle-health`
**Name**: Adapter direction rules and pipe frontend  
**Type**: interface | **Scope**: internal | **Maturity**: provisional | **Consumer**: `D.wrapper.lifecycle-health`  
**Verification**: test_assertion

**Signature**:
```
output: Adapter(direction: InterfaceDirection | str); CliAdapter BACKEND only; PipeAdapter default BACKEND with FRONTEND loop over in_stream/out_stream; set_process(proc) on PipeAdapter backend
input: D.wrapper.lifecycle-health (DaemonWrapper default lifecycle, backend-health state, pipe backend binding) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- invalid direction raises ValueError
- string directions convert via InterfaceDirection(value)
**Side Effects**:
- PipeAdapter FRONTEND starts a daemon reader thread
**Fixtures**:
- **string-direction**: input `{"cls": "SocketAdapter", "direction": "backend"}` -> expected `{"adapter.direction": "InterfaceDirection.BACKEND"}`
- **cli-frontend-rejected**: input `{"cls": "CliAdapter", "direction": "frontend"}` -> expected error `{"raises": "ValueError", "message": "CliAdapter supports BACKEND only"}`

## Requires Contracts

### `contract:D.adapters.http->D.adapters.direction`
**Provider**: `D.adapters.http` (HTTP adapter threading server, per-instance handler, frontend health)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/wrappers/adapters/http_adapter.py`, `tests/test_wrappers_adapters/test_http_adapter_server.py`

**Signature**:
```
output: Each HttpAdapter frontend answers only its own requests on a ThreadingHTTPServer; GET /health without backend_url returns 200 {"status":"healthy","message":"frontend running"}
```
**Invariants you may rely on**:
- handler class is created per adapter instance
- daemon_threads true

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
**Test artifact path(s)**: `tests/test_wrappers_adapters/test_direction_and_pipe_frontend.py`, `tests/test_wrappers_adapters/test_cli_adapter.py (existing; update)`, `tests/test_wrappers_adapters/test_pipe_adapter.py (existing; update)` (allocated by the planner; write your tests here).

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
