# Work Order: S.transports.parser-tolerance

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `00175e366939cab0` for `contract:S.transports.parser-tolerance->W.matrix.transport-e2e`
- `4713d297d87b98f6` for `contract:S.transports.parser-tolerance->S.lifecycle.spawn-kill`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `S.transports.parser-tolerance`  
**Name**: Transport parsers accept ok and healthy; REST HTTPError parsing  
**Wave**: 2 | **Size**: S | **Chunk**: `S`

**Description**: Spec S11: FileTransport, SocketTransport and PipeTransport treat "ok" and "healthy" as healthy; RestTransport.health_check parses an HTTPError body.

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. file/socket/pipe report HEALTHY for status "ok" and "healthy", not HEALTHY otherwise (table test per transport).
2. RestTransport against a server answering 503 {"status":"degraded","message":"m"} returns DEGRADED with message "m" and stays connected; unknown status maps to UNHEALTHY; unparseable body maps to UNHEALTHY; connection refused still behaves as before.
3. Existing tests/test_transports/* still pass.

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `hearthphoenix/transports/*.py`

**Artifacts you own (write only these)**:
- `hearthphoenix/transports/file.py`
- `hearthphoenix/transports/socket.py`
- `hearthphoenix/transports/pipe.py`
- `hearthphoenix/transports/rest.py`
- `tests/test_transports/test_parser_tolerance.py`

A parenthetical after a path says which part of a shared file is yours; earlier tasks on the same file have finished before you start and later ones start after you finish, so keep their parts working. Do not edit `hearthphoenix/__init__.py` (the packaging task owns the final export pass) unless it is listed above.

Read several files in one shell call (for example `cat a b c` or `sed -n` ranges), not one tool call per file.

## Specification
Verbatim from `design/completion/spec_v1.0.0.md` (normative for this cycle).

### 7.11 S11 Transport parser tolerance

Part of §13. `FileTransport`, `SocketTransport` and `PipeTransport` treat `"ok"` and `"healthy"` as healthy. `RestTransport.health_check` catches `urllib.error.HTTPError` before `URLError`: it parses the JSON body when possible, maps its `status` to `HealthStatus` (unknown values map to UNHEALTHY), keeps `message` from the body, and leaves the transport marked connected, because the worker answered.

## 13. Semantic conventions

All of fleet spec §6, plus:
- **Wire formats**: as in §3 and §6.1; replies are single-line JSON objects terminated by `\n`, UTF-8.
- **Health vocabulary**: `HealthStatus` values `healthy`, `degraded`, `unhealthy`, `crash_loop` on the wire; the file heartbeat alone uses `"ok"` for healthy (observed protocol); parsers on the parent side accept both `"ok"` and `"healthy"` as healthy (S-chunk change to `FileTransport`, `SocketTransport`, `PipeTransport` parsing; small and backward compatible).
- **Times**: durations are float seconds; deadlines use `time.monotonic()`; persisted timestamps are `time.time()` epoch floats.
- **Signals**: graceful stop is SIGTERM, then SIGKILL after the stated grace period; exit code 0 for a requested shutdown.
- **Errors**: invalid arguments raise `ValueError`; bootstrap and fleet operational failures raise `BootstrapError`; contract violations raise `ContractViolationError`. Error messages name the offending value.
- **Ports**: tests never assume 9876 is free. Where the API takes a port the supervisor must know in advance (REST, `http_adapter`), tests get one from a shared helper `tests/helpers.py::free_port()` that binds a probe socket to port 0, reads the port and closes it (the small reuse race is accepted); where an API can bind port 0 itself and report the result (adapter frontends), tests use 0.

## Provides Contracts

### `contract:S.transports.parser-tolerance->W.matrix.transport-e2e`
**Name**: Parent-side transports accept ok and healthy  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `W.matrix.transport-e2e`  
**Verification**: test_assertion

**Signature**:
```
output: FileTransport/SocketTransport/PipeTransport.health_check -> HealthResult HEALTHY for status "ok" or "healthy"; RestTransport maps HTTPError JSON body status to HealthStatus
input: W.matrix.transport-e2e (Supervised hotswap commit and rollback on all five transports) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- unknown status maps to UNHEALTHY
- RestTransport stays connected after an HTTPError reply
**Side Effects**:
- none
**Fixtures**:
- **socket-ok-is-healthy**: input `{"transport": "socket", "reply": "{\"status\":\"ok\"}"}` -> expected `{"status": "healthy"}`
- **rest-503-degraded**: input `{"transport": "rest", "http_status": 503, "body": "{\"status\":\"bogus\",\"message\":\"m\"}"}` -> expected error `{"status": "unhealthy", "message": "m", "error_kind": "unknown status maps to UNHEALTHY, not an exception"}`

### `contract:S.transports.parser-tolerance->S.lifecycle.spawn-kill`
**Name**: Parent-side transports accept ok and healthy  
**Type**: behavioral | **Scope**: internal | **Maturity**: provisional | **Consumer**: `S.lifecycle.spawn-kill`  
**Verification**: test_assertion

**Signature**:
```
output: FileTransport/SocketTransport/PipeTransport.health_check -> HealthResult HEALTHY for status "ok" or "healthy"; RestTransport maps HTTPError JSON body status to HealthStatus
input: S.lifecycle.spawn-kill (WorkerLifecycle pipes, idempotent group kill, log hygiene, reset()) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- unknown status maps to UNHEALTHY
- RestTransport stays connected after an HTTPError reply
**Side Effects**:
- none
**Fixtures**:
- **socket-ok-is-healthy**: input `{"transport": "socket", "reply": "{\"status\":\"ok\"}"}` -> expected `{"status": "healthy"}`
- **rest-503-degraded**: input `{"transport": "rest", "http_status": 503, "body": "{\"status\":\"bogus\",\"message\":\"m\"}"}` -> expected error `{"status": "unhealthy", "message": "m", "error_kind": "unknown status maps to UNHEALTHY, not an exception"}`

## Requires Contracts

### `contract:T.infra.leak-guard->S.transports.parser-tolerance`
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
**Test artifact path(s)**: `tests/test_transports/test_parser_tolerance.py` (allocated by the planner; write your tests here).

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
