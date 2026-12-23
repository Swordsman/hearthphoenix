# Work Order: W.app.lifecycle

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `4508ab6778b06976` for `contract:W.app.lifecycle->W.matrix.transport-e2e`
- `be580b41d67b2005` for `contract:W.app.lifecycle->X.examples.all`
- `f0a60a5859246c6a` for `contract:W.app.lifecycle->X.package.release`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `W.app.lifecycle`  
**Name**: WorkerApp serves health and exits on signals  
**Wave**: 3 | **Size**: M | **Chunk**: `W`

**Description**: Rewrite WorkerApp.start() per spec 6.2: install SIGTERM/SIGINT handlers, start the endpoint from the environment, add on_message and stopping, normalize health results, and route every shutdown through one path. Export new names from hearthphoenix/worker/__init__.py.

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. Health normalization function covers every row of 6.2 (HealthResult, True, None, False, dict with ok/healthy/other status, dict without status, exception, no function) in one table-driven test; once stopping is set every result is UNHEALTHY "stopping".
2. A WorkerApp worker subprocess on each of rest, socket, file and pipe answers its parent-side transport HEALTHY, and exits with code 0 within 5 s of SIGTERM and of SIGINT, with the shutdown function run exactly once.
3. A remote shutdown request ends the worker with exit 0 through the same signal path.
4. Run function returning normally exits 0; raising Exception exits 1 after running the shutdown function; missing @run raises RuntimeError after stopping the endpoint.
5. on_message handler receives (action, payload) and its return value reaches the client; stopping is a threading.Event.

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `hearthphoenix/worker/endpoints.py`, `hearthphoenix/worker/signals.py`

**Artifacts you own (write only these)**:
- `hearthphoenix/worker/app.py`
- `hearthphoenix/worker/__init__.py`
- `tests/test_worker_app.py (existing; extend)`
- `tests/integration/test_worker_app_signals.py`

A parenthetical after a path says which part of a shared file is yours; earlier tasks on the same file have finished before you start and later ones start after you finish, so keep their parts working. Do not edit `hearthphoenix/__init__.py` (the packaging task owns the final export pass) unless it is listed above.

Read several files in one shell call (for example `cat a b c` or `sed -n` ranges), not one tool call per file.

## Specification
Verbatim from `design/completion/spec_v1.0.0.md` (normative for this cycle).

### 6.2 `WorkerApp` (`hearthphoenix/worker/app.py`)

Public API (existing decorators kept; additions marked new):

```python
class WorkerApp:
    def health_check(self, fn): ...        # fn() -> HealthResult | bool | dict | None
    def run(self, fn): ...                 # fn() -> None, runs in the main thread
    def shutdown(self, fn): ...            # fn() -> None, called at most once
    def on_message(self, fn): ...          # new: fn(action: str, payload: dict) -> dict
    @property
    def stopping(self) -> threading.Event: ...   # new: set once shutdown begins
    def start(self) -> NoReturn: ...
```

Health normalization (one function, unit-tested): `HealthResult` is used as is; `True`/`None` → HEALTHY; `False` → UNHEALTHY; a dict with key `status` → HEALTHY iff the value is `"ok"` or `"healthy"`, else UNHEALTHY, with the dict as JSON in `message`; a dict without `status` → HEALTHY; an exception → UNHEALTHY with the exception text. With no registered health function, health is HEALTHY with message `"ok"`. Regardless of any registered health function, once `stopping` is set every health result is UNHEALTHY with message `"stopping"`.

`start()` sequence:
1. Install SIGTERM and SIGINT handlers (main thread).
2. `endpoint = endpoint_from_env()`; `endpoint.start(health, request_shutdown, message_fn)`.
3. Raise `RuntimeError` if no `@run` function (after stopping the endpoint).
4. Call the run function.
5. On normal return: stop the endpoint, run the shutdown function if not yet run, `sys.exit(0)`. On an exception that is an instance of `Exception`: log it, stop the endpoint, run the shutdown function if not yet run, `sys.exit(1)`. `SystemExit` and `KeyboardInterrupt` are not caught as errors: the endpoint is stopped (in a `finally`) and the exit propagates with its own code, so a SIGTERM shutdown exits 0.

Shutdown path: the signal handler sets `stopping`, runs the shutdown function once (exceptions logged, not raised), stops the endpoint, and raises `SystemExit(0)` in the main thread, which ends the run function. A remote shutdown request (`request_shutdown`) sends SIGTERM to the worker's own pid, so every shutdown takes the same path. A cooperative run function may instead poll `app.stopping`.

The discarded-transport bug (R37, N-A) and the ignored-SIGTERM bug (R38) are fixed by this section; the adapter transport names (R32) are handled by §6.1.

## Provides Contracts

### `contract:W.app.lifecycle->W.matrix.transport-e2e`
**Name**: WorkerApp serves its configured transport and exits cleanly  
**Type**: behavioral | **Scope**: internal | **Maturity**: provisional | **Consumer**: `W.matrix.transport-e2e`  
**Verification**: test_assertion

**Signature**:
```
output: A WorkerApp script started with a transport environment answers that transport healthy while its health function says healthy and exits 0 within 5 s of SIGTERM or SIGINT, running its shutdown function once
input: W.matrix.transport-e2e (Supervised hotswap commit and rollback on all five transports) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- health is UNHEALTHY "stopping" once shutdown begins
- remote shutdown takes the SIGTERM path
- exit code 0 for requested shutdown, 1 for an Exception from the run function
**Side Effects**:
- starts the endpoint (sockets/files) for its lifetime; installs SIGTERM/SIGINT handlers in the main thread
**Fixtures**:
- **rest-worker-healthy-then-sigterm**: input `{"env": {"HEARTH_PHOENIX_TRANSPORT": "rest", "HEARTH_PHOENIX_REST_PORT": "<free_port>"}, "action": ["RestTransport.health_check(2.0)", "SIGTERM"]}` -> expected `{"health": "healthy", "exit_code": 0, "exit_within_s": 5}`
- **run-raises**: input `{"run_fn": "raise RuntimeError('boom')"}` -> expected error `{"exit_code": 1, "shutdown_fn_calls": 1}`

### `contract:W.app.lifecycle->X.examples.all`
**Name**: WorkerApp serves its configured transport and exits cleanly  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `X.examples.all`  
**Verification**: test_assertion

**Signature**:
```
output: A WorkerApp script started with a transport environment answers that transport healthy while its health function says healthy and exits 0 within 5 s of SIGTERM or SIGINT, running its shutdown function once
input: X.examples.all (Every example runs as an automated test) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- health is UNHEALTHY "stopping" once shutdown begins
- remote shutdown takes the SIGTERM path
- exit code 0 for requested shutdown, 1 for an Exception from the run function
**Side Effects**:
- starts the endpoint (sockets/files) for its lifetime; installs SIGTERM/SIGINT handlers in the main thread
**Fixtures**:
- **rest-worker-healthy-then-sigterm**: input `{"env": {"HEARTH_PHOENIX_TRANSPORT": "rest", "HEARTH_PHOENIX_REST_PORT": "<free_port>"}, "action": ["RestTransport.health_check(2.0)", "SIGTERM"]}` -> expected `{"health": "healthy", "exit_code": 0, "exit_within_s": 5}`
- **run-raises**: input `{"run_fn": "raise RuntimeError('boom')"}` -> expected error `{"exit_code": 1, "shutdown_fn_calls": 1}`

### `contract:W.app.lifecycle->X.package.release`
**Name**: WorkerApp serves its configured transport and exits cleanly  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `X.package.release`  
**Verification**: test_assertion

**Signature**:
```
output: A WorkerApp script started with a transport environment answers that transport healthy while its health function says healthy and exits 0 within 5 s of SIGTERM or SIGINT, running its shutdown function once
input: X.package.release (Version 0.3.0, entry points, exports, sdist include, packaging test) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- health is UNHEALTHY "stopping" once shutdown begins
- remote shutdown takes the SIGTERM path
- exit code 0 for requested shutdown, 1 for an Exception from the run function
**Side Effects**:
- starts the endpoint (sockets/files) for its lifetime; installs SIGTERM/SIGINT handlers in the main thread
**Fixtures**:
- **rest-worker-healthy-then-sigterm**: input `{"env": {"HEARTH_PHOENIX_TRANSPORT": "rest", "HEARTH_PHOENIX_REST_PORT": "<free_port>"}, "action": ["RestTransport.health_check(2.0)", "SIGTERM"]}` -> expected `{"health": "healthy", "exit_code": 0, "exit_within_s": 5}`
- **run-raises**: input `{"run_fn": "raise RuntimeError('boom')"}` -> expected error `{"exit_code": 1, "shutdown_fn_calls": 1}`

## Requires Contracts

### `contract:W.endpoints.core->W.app.lifecycle`
**Provider**: `W.endpoints.core` (Worker-side transport endpoints)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/worker/endpoints.py`, `tests/test_worker_endpoints.py`

**Signature**:
```
output: endpoint_from_env(env=None) -> WorkerEndpoint; WorkerEndpoint.start(health_fn, request_shutdown, message_fn=None) -> None; stop() -> None (idempotent). Replies: {"action":"health","status":<HealthStatus.value>,"message":str}; {"action":"shutdown","status":"shutting_down"}; {"action":"response","payload":...}; {"action":"error","payload":{"reason":...}}
```
**Invariants you may rely on**:
- one single-line UTF-8 JSON object per reply, newline terminated
- HTTP 200 iff HEALTHY on GET /health, else 503
- shutdown reply is written before request_shutdown() is called
- unknown transport name raises ValueError naming the value and accepted list

### `contract:W.signals.timeout->W.app.lifecycle`
**Provider**: `W.signals.timeout` (install_graceful_shutdown forced-exit timeout)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/worker/signals.py`, `tests/test_worker_signals.py`

**Signature**:
```
output: install_graceful_shutdown(handler, timeout: float | None = None)
```
**Invariants you may rely on**:
- timeout None leaves behaviour unchanged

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
**Test artifact path(s)**: `tests/test_worker_app.py (existing; extend)`, `tests/integration/test_worker_app_signals.py` (allocated by the planner; write your tests here).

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
**Chunk**: `W` (Worker side)  
**Boundary contracts this chunk exposes**: `contract:W.app.lifecycle->X.examples.all`, `contract:W.app.lifecycle->X.package.release`, `contract:W.matrix.transport-e2e->X.docs.reconcile`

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
