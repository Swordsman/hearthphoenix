# Work Order: W.endpoints.core

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `1d3dfd66e45fcd20` for `contract:W.endpoints.core->W.app.lifecycle`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `W.endpoints.core`  
**Name**: Worker-side transport endpoints  
**Wave**: 2 | **Size**: L | **Chunk**: `W`

**Description**: New module hearthphoenix/worker/endpoints.py: WorkerEndpoint ABC, HttpEndpoint, SocketEndpoint (Unix and TCP), FileEndpoint, PipeEndpoint, NullEndpoint and endpoint_from_env(), speaking the observed wire protocol of each parent-side transport (spec section 3 table) with identical request semantics.

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. endpoint_from_env maps every transport name in the 6.1 table to the stated endpoint and configuration, defaults to rest, and raises ValueError naming the value and the accepted list for anything else; socket with neither path nor port raises ValueError (direct tests per row).
2. Health, shutdown, message and malformed-JSON requests produce exactly the replies in 6.1 on every request-carrying endpoint; HTTP codes 200/503/400/404 as stated.
3. Each endpoint is checked by the matching existing parent-side transport client (RestTransport, SocketTransport, FileTransport, PipeTransport) reporting HEALTHY against a healthy health_fn and not HEALTHY against an unhealthy one.
4. shutdown request writes its reply before request_shutdown() is called (ordering test).
5. FileEndpoint writes once synchronously in start(), refreshes every interval atomically, and removes the file on stop(); SocketEndpoint removes a stale socket file before bind and unlinks on stop(); stop() is idempotent for every endpoint.
6. PipeEndpoint: print() inside the worker after start() goes to stderr and never corrupts the protocol channel; stdin EOF calls request_shutdown().
7. HttpEndpoint logs through the module logger, not stderr per request; no test uses port 9876.

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `hearthphoenix/health.py`, `hearthphoenix/transports/*.py (read only)`

**Artifacts you own (write only these)**:
- `hearthphoenix/worker/endpoints.py`
- `tests/test_worker_endpoints.py`

A parenthetical after a path says which part of a shared file is yours; earlier tasks on the same file have finished before you start and later ones start after you finish, so keep their parts working. Do not edit `hearthphoenix/__init__.py` (the packaging task owns the final export pass) unless it is listed above.

Read several files in one shell call (for example `cat a b c` or `sed -n` ranges), not one tool call per file.

## Specification
Verbatim from `design/completion/spec_v1.0.0.md` (normative for this cycle).

### 6.1 Endpoints (new module `hearthphoenix/worker/endpoints.py`)

```python
HealthFn = Callable[[], HealthResult]
MessageFn = Callable[[str, dict[str, Any]], dict[str, Any]]

class WorkerEndpoint(ABC):
    def start(self, health_fn: HealthFn, request_shutdown: Callable[[], None],
              message_fn: MessageFn | None = None) -> None: ...   # returns after serving threads start
    def stop(self) -> None: ...                                    # idempotent; releases sockets/files

def endpoint_from_env(env: Mapping[str, str] | None = None) -> WorkerEndpoint: ...
```

`endpoint_from_env` reads `HEARTH_PHOENIX_TRANSPORT` (default `rest`) from `env` (default `os.environ`) and returns:

| Transport name | Endpoint | Configuration read |
|---|---|---|
| `rest` | `HttpEndpoint` | host `127.0.0.1`, port `HEARTH_PHOENIX_REST_PORT` (default 9876) |
| `http_adapter` | `HttpEndpoint` | host and port from the URL in `HEARTH_PHOENIX_HTTP_BACKEND_URL` when set, else host `HEARTH_PHOENIX_HTTP_HOST` (default `127.0.0.1`) and port `HEARTH_PHOENIX_HTTP_PORT` (default 9876) |
| `socket`, `socket_adapter` | `SocketEndpoint` | Unix mode when `HEARTH_PHOENIX_SOCKET_PATH` is set; else TCP mode on `HEARTH_PHOENIX_SOCKET_HOST` (default `127.0.0.1`) and `HEARTH_PHOENIX_SOCKET_PORT`; neither set: `ValueError` |
| `file` | `FileEndpoint` | `HEARTH_PHOENIX_HEARTBEAT_PATH` (required), `HEARTH_PHOENIX_HEARTBEAT_INTERVAL` (float s, default 1.0) |
| `pipe`, `pipe_adapter` | `PipeEndpoint` | process stdin/stdout |
| `cli`, `cli_adapter` | `NullEndpoint` | nothing |
| anything else | `ValueError` naming the value and the accepted list | |

Request semantics, identical across endpoints that carry requests:
- **Health request** (`GET /health`; JSON line `{"action":"health"}`): call `health_fn()`. Reply body (JSON object): `{"action": "health", "status": "healthy"|"unhealthy"|"degraded"|"crash_loop", "message": str}` where `status` is `HealthStatus.value`. HTTP status 200 when HEALTHY, else 503.
- **Shutdown request** (`POST /shutdown`; JSON line `{"action":"shutdown"}`): reply `{"action": "shutdown", "status": "shutting_down"}`, then call `request_shutdown()` after the reply is written.
- **Message request** (`POST /invoke` with body `{"action","payload"}`; any other JSON line with an `action`): when `message_fn` is set, reply `{"action": "response", "payload": message_fn(action, payload)}`; when it raises, reply `{"action": "error", "payload": {"reason": str(exc)}}`; when unset, reply `{"action": "error", "payload": {"reason": "no_handler"}}`. HTTP status is 200 for every reply that is valid JSON, 400 for an unparseable body, 404 for an unknown path.
- Malformed JSON lines get `{"action": "error", "payload": {"reason": "invalid_json"}}` and the connection or stream continues.

Per endpoint:
- `HttpEndpoint`: `http.server.ThreadingHTTPServer` with `daemon_threads = True` and `allow_reuse_address = True`, served from a daemon thread; logs through `logger`, never to stderr per request. `stop()` calls `shutdown()` and `server_close()`.
- `SocketEndpoint`: in Unix mode removes a stale socket file before bind (TCP mode sets `SO_REUSEADDR`); accepts connections on a daemon thread; each connection handled on its own daemon thread, reading newline-delimited requests until EOF; `stop()` closes the listener and, in Unix mode, unlinks the path.
- `FileEndpoint`: a daemon thread writes `{"status": "ok"|"unhealthy", "pid": int, "ts": float, "message": str}` atomically (temp file in the same directory, then `os.replace`) every interval; `"ok"` iff `health_fn()` is HEALTHY. Writes once synchronously inside `start()` so the first check after start can pass. `stop()` stops the thread and removes the file.
- `PipeEndpoint`: on `start()`, duplicates file descriptor 1 for the protocol channel and then points descriptor 1 (and `sys.stdout`) at descriptor 2, so ordinary prints from the worker go to stderr and cannot corrupt the protocol. Reads `sys.stdin.buffer` line by line on a daemon thread; writes each reply as one line plus flush on the duplicated descriptor; EOF on stdin calls `request_shutdown()` (the supervisor closed the pipe).
- `NullEndpoint`: does nothing.

## 3. Prior art and lineage (observed substrate)

What exists and is kept (verified by reading and by the 276-test baseline, 2 skipped without `pisces`; both skipped files pass, 16 tests, with the `Swordsman/pisces` checkout at commit `928b8fe` on `PYTHONPATH`):

- Contract machinery (`contracts.py`): `Contract`, `precondition`/`postcondition`/`invariant` taking callables, `ContractViolationError`, `WorkerContract`, `@contract(Operation)`, `ContractVerifier`, `VerifiedContractCache`, `run_contract_verification`.
- `capabilities.py` (AST scanner), `guarantees.py` (per-operation matrix, stateless `DowngradeEngine.apply`).
- `snapshot.py` (entries named `<basename>.<YYYYMMDD-HHMMSS>` plus a `safe` symlink), `lifecycle.py`, `health.py` (`HealthStatus` with four values including `CRASH_LOOP`; `HealthResult(status, message, timestamp)`), `supervisor.py`.
- Five parent-side transports with these observed wire protocols (kept unchanged; endpoints in §6 must speak them):

| Transport | Worker must provide | Healthy when |
|---|---|---|
| `rest` | HTTP on `127.0.0.1:$HEARTH_PHOENIX_REST_PORT`; `GET /health`; `POST /shutdown` | HTTP status 200 |
| `socket` | Unix stream socket at `$HEARTH_PHOENIX_SOCKET_PATH`; request line `{"action":"health"}` | reply JSON has `"status": "healthy"` |
| `file` | JSON file at `$HEARTH_PHOENIX_HEARTBEAT_PATH` refreshed more often than the check timeout | mtime fresher than timeout and `"status": "ok"` |
| `pipe` | JSON lines on stdin/stdout; request `{"action":"health"}` | reply JSON has `"status": "healthy"` |
| `cli` | nothing (the supervisor runs its own health command) | command exits 0 |

- Adapters' backend wire protocols (kept): HTTP `POST <backend_url>/invoke` with `{"action","payload"}` and `GET <backend_url>/health`; socket JSON line `{"action","payload"}` answered by `{"action","payload"}`, health line `{"action":"health"}` answered with `"status":"healthy"`; pipe JSON lines `{"action","payload"}`, health = any reply whose `action` is not `"error"`; CLI runs `cmd --health`.
- Bootstrap, BootstrapHandle, FleetManager, procid, MCP schema/server as described in recon "The bootstrap interface, as coded"; the fleet spec changes them (§5).
- Optional `pisces` (s-expression transforms), imported lazily; its tests run when importable.

## 13. Semantic conventions

All of fleet spec §6, plus:
- **Wire formats**: as in §3 and §6.1; replies are single-line JSON objects terminated by `\n`, UTF-8.
- **Health vocabulary**: `HealthStatus` values `healthy`, `degraded`, `unhealthy`, `crash_loop` on the wire; the file heartbeat alone uses `"ok"` for healthy (observed protocol); parsers on the parent side accept both `"ok"` and `"healthy"` as healthy (S-chunk change to `FileTransport`, `SocketTransport`, `PipeTransport` parsing; small and backward compatible).
- **Times**: durations are float seconds; deadlines use `time.monotonic()`; persisted timestamps are `time.time()` epoch floats.
- **Signals**: graceful stop is SIGTERM, then SIGKILL after the stated grace period; exit code 0 for a requested shutdown.
- **Errors**: invalid arguments raise `ValueError`; bootstrap and fleet operational failures raise `BootstrapError`; contract violations raise `ContractViolationError`. Error messages name the offending value.
- **Ports**: tests never assume 9876 is free. Where the API takes a port the supervisor must know in advance (REST, `http_adapter`), tests get one from a shared helper `tests/helpers.py::free_port()` that binds a probe socket to port 0, reads the port and closes it (the small reuse race is accepted); where an API can bind port 0 itself and report the result (adapter frontends), tests use 0.

## Provides Contracts

### `contract:W.endpoints.core->W.app.lifecycle`
**Name**: Worker endpoints speak the transport wire protocols  
**Type**: interface | **Scope**: internal | **Maturity**: provisional | **Consumer**: `W.app.lifecycle`  
**Verification**: test_assertion

**Signature**:
```
output: endpoint_from_env(env=None) -> WorkerEndpoint; WorkerEndpoint.start(health_fn, request_shutdown, message_fn=None) -> None; stop() -> None (idempotent). Replies: {"action":"health","status":<HealthStatus.value>,"message":str}; {"action":"shutdown","status":"shutting_down"}; {"action":"response","payload":...}; {"action":"error","payload":{"reason":...}}
input: W.app.lifecycle (WorkerApp serves health and exits on signals) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- one single-line UTF-8 JSON object per reply, newline terminated
- HTTP 200 iff HEALTHY on GET /health, else 503
- shutdown reply is written before request_shutdown() is called
- unknown transport name raises ValueError naming the value and accepted list
**Side Effects**:
- binds sockets or writes the heartbeat file while started; PipeEndpoint redirects fd 1 to fd 2 and keeps a duplicate for protocol output
**Fixtures**:
- **socket-health-healthy**: input `{"env": {"HEARTH_PHOENIX_TRANSPORT": "socket", "HEARTH_PHOENIX_SOCKET_PATH": "<tmp>/w.sock"}, "health_fn": "HEALTHY", "request": "{\"action\":\"health\"}"}` -> expected `{"reply": {"action": "health", "status": "healthy", "message": ""}}`
- **unknown-transport**: input `{"env": {"HEARTH_PHOENIX_TRANSPORT": "carrier-pigeon"}}` -> expected error `{"raises": "ValueError", "message_contains": ["carrier-pigeon", "rest"]}`

## Requires Contracts

### `contract:T.infra.leak-guard->W.endpoints.core`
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
**Test artifact path(s)**: `tests/test_worker_endpoints.py` (allocated by the planner; write your tests here).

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
