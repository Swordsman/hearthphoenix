# HearthPhoenix Completion Cycle: Design Spec (v1.0.0)

Status: normative for mechanism. Intent is governed by `mission_v1.0.0.md`; if the two conflict, question the mission first, then fix this spec.
Date: 2026-12-22. Base commit: `9c7344c` on `master`. Delivery branch: `claude/hearthphoenix-completion`.

## 1. Key terms

- **Worker**: a disposable child process run by a Supervisor; holds business logic.
- **Supervisor**: `hearthphoenix.supervisor.Supervisor`; the policy authority for one worker (crash-loop limits, transactional update, rollback).
- **Transport**: a parent-side client in `hearthphoenix/transports/` (`RestTransport`, `SocketTransport`, `FileTransport`, `PipeTransport`, `CliTransport`). `configure()` returns environment variables for the worker; `health_check(timeout)` asks the worker.
- **Endpoint**: the worker-side counterpart of a transport, new in this cycle (§6.1). It answers the transport's wire protocol inside the worker process.
- **Transport name**: the value of `HEARTH_PHOENIX_TRANSPORT` in a worker's environment. Values: `rest`, `socket`, `file`, `pipe`, `cli`, and the adapter names `http_adapter`, `socket_adapter`, `pipe_adapter`, `cli_adapter`.
- **Lifecycle**: an object with the `WorkerLifecycle` interface (`spawn`, `kill`, `await_healthy`, `rollback_and_restart`); the seam where Supervisor meets process management.
- **Bootstrap**: `hearthphoenix.bootstrap.Bootstrap`, a subreaper process that owns one daemon's process tree, reads commands from a FIFO and writes a state file.
- **Daemon**: the process a Bootstrap runs (a worker, when a Supervisor uses `BootstrapLifecycle`).
- **Generation**: integer number of a daemon incarnation for a service; +1 per daemon spawn; never decreases (fleet spec §6).
- **Fleet**: `hearthphoenix.fleet.FleetManager` over a root directory with one run directory per service.
- **Fleet spec**: `design/fleet-integration-cycle-design.md` at commit `272ff8d` (unchanged since; later commits touched other files only).
- **Recon**: `NOTES/recon-log-2026-12-01.md`, whose "Contradictions" items are numbered 1 to 47 and cited here as R1 to R47. The 2026-12-22 verification found 44 confirmed, 1 partly confirmed (R9), 3 planning items unchecked, and four further bugs, cited as N-A to N-D (§16).
- **Wrapper**: `hearthphoenix.wrappers.DaemonWrapper` plus its `InterfaceRegistry`, `TranslationEngine` and adapters.
- **Frontend / backend adapter**: an adapter instance whose `direction` is `FRONTEND` (accepts requests from clients) or `BACKEND` (talks to the wrapped daemon); `BIDIRECTIONAL` means both roles.
- **Leak guard**: the test-session check in §12.2 that fails the run if any process started by the tests is still alive at the end.
- **Self-graded / independently verified**: a result checked only by its author, versus re-run and reviewed by a second agent that did not write it (§12.4).

## 2. Normative dependencies

1. **Fleet spec** (`design/fleet-integration-cycle-design.md`, all sections) is incorporated by reference and is normative for Workstream F, except where §5.2 of this document amends it. On conflict, §5.2 wins; anything §5.2 does not mention stays as the fleet spec says.
2. **AGENTS.md "Code Style and Conventions"** is normative for all new code (`from __future__ import annotations`, PEP 604 unions, docstrings on public APIs, stdlib only, module `logger`, relative intra-package imports).
3. **Fleet DAG** (`design/fleet-integration-cycle-dag.json`) and its 26 work orders are prior art: their contracts and fixtures may be reused, but the DAG for this cycle (`design/completion/completion-dag.json`, §15) supersedes them.
4. The recon is evidence, not normative. Every recon item has exactly one decision in §16.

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

## 4. Architecture of the cycle

Seven workstreams, each a queue in the DAG:

| Id | Workstream | Section |
|---|---|---|
| T | Test infrastructure (leak guard, pytest config) | §12.2 |
| W | Worker side: endpoints, `WorkerApp`, signals | §6 |
| S | Supervisor and lifecycle fixes | §7 |
| D | Daemon wrapper and adapters | §8 |
| C | Contracts and capabilities | §9 |
| F | Fleet integration cycle (fleet spec + amendments) | §5 |
| X | Examples, end-to-end proof, docs reconciliation, packaging | §10, §11 |

Dependencies: T first (every later test runs under the leak guard). W, S, D, C and F are independent of each other except where §15 lists an edge (F's lifecycle adoption needs S's lifecycle changes merged; D's pipe backend needs S5). X depends on all.

```
            T
   ┌──┬────┼────┬──────┐
   W  S    D    C      F(waves 1-4)
   └──┴──┬─┴────┴──────┘
         X: examples+e2e -> packaging -> docs (last)
```

## 5. Workstream F: fleet integration cycle

### 5.1 Scope

Everything in the fleet spec §§2 to 4.9, its testing strategy §5 (15 numbered scenarios plus the blanket rule), its conventions §6, and its out-of-scope list §7, as amended by §5.2.

### 5.2 Amendments to the fleet spec

- **F1 Auto-respawn backoff** (fixes R2). In `auto` mode, a daemon death schedules the respawn instead of performing it at once. Delay = `min(0.5 * 2**(k-1), 30.0)` seconds, where `k` counts consecutive quick deaths (a quick death is one where the daemon lived less than `10.0` seconds, measured with `time.monotonic()` from spawn to reap); `k` resets to 1 after a daemon that lived 10.0 s or more. While waiting, the bootstrap keeps serving FIFO commands and signals (the wait is the `select` timeout, never `sleep`). The state file shows `"status": "backoff"` and `"respawn_at": <epoch float>` during the wait; `respawn_at` is `null` in every other status. Commands during backoff: `restart` and `spawn` spawn immediately and cancel the backoff; `stop` cancels it and records `stopped`. An `execvp` failure (child exit code 127 within the quick-death window) is a quick death like any other. The group kill before respawn (fleet §3.1) still happens at the moment of death handling. Fleet status model (fleet §6) maps `backoff` to `error`.
- **F2 FIFO `spawn` semantics** (fixes R3). `spawn` no longer forks an extra child alongside the daemon; the state key `spawned` and the extra-child behavior are removed. `spawn` follows the fleet command × state matrix. A `spawn` carrying `"argv": [...]` (list of strings, whole line under 4096 bytes) replaces the stored daemon argv; the new argv is recorded in the state file as `"argv"` and used by every later respawn of that bootstrap. `BootstrapHandle.spawn(argv: list[str] | None = None, expect_generation: int | None = None, wait: bool = True, timeout: float = 10.0) -> int | None` returns the new generation's daemon pid when it waits. Bootstrap resurrection by the fleet health loop uses `meta.json` `daemon_cmd` and therefore does not carry a custom argv; this is documented in the docstring.
- **F3 Working directory** (fixes R1 part). `BootstrapHandle.launch(..., cwd: str | Path | None = None)` and `FleetManager.launch(..., cwd: str | Path | None = None)` start the bootstrap in `cwd` (default: the caller's cwd, today's behavior); the daemon inherits it. `FleetManager` records `cwd` in `meta.json` (absolute path or `null`) as part of the resurrection record. Per-child environment stays as the fleet spec has it: fixed at launch, delta via `env`.
- **F4 Work-order hygiene** (fixes R42, R44). In this cycle's DAG no two tasks in the same wave own the same file; tasks that edit one file are chained. `valid.selfrestart.e2e` depends on `mech.bootstrap.respawn-fifo-env`.
- **F5 Environment facts in work orders** (fixes R45). Work orders state: the venv is created by the worker (`python3 -m venv` then `pip install -e ".[dev]"`) or provided by the executor at a stated path; no `.venv` is tracked; optional `pisces` is used via `PYTHONPATH=/home/claude/pisces` when present.
- **F6 Malformed FIFO input** (fixes recon bootstrap note). A FIFO line that is not valid UTF-8, not valid JSON, not a JSON object, or 4096 bytes or longer is discarded with a warning; it never propagates out of `Bootstrap.run()`.
- **F7 Stop timeout type** (fixes recon handle note). `BootstrapHandle.stop(wait=True, timeout=...)` raises `BootstrapError` on timeout for both launched and attached handles (never `subprocess.TimeoutExpired`).
- **F8 MCP schema details** (fixes R41). `tool_from_callable` writes `"default": <value>` for every parameter whose default is JSON-serializable (`json.dumps` succeeds); non-serializable defaults are omitted. An unannotated parameter keeps the empty schema `{}` and is not an error: `hearthphoenix mcp MODULE:CLASS` must wrap arbitrary objects, and a schema-generation error would make unannotated code unservable. This rejects the work order's "schema-gen error" expectation.
- **F9 Pipe transport under a bootstrap.** `BootstrapLifecycle.spawn(cmd, config)` raises `ValueError("pipe transports cannot run under a bootstrap")` when `config["HEARTH_PHOENIX_TRANSPORT"]` is `pipe` or `pipe_adapter`, because the bootstrap routes daemon stdio to `bootstrap.log`.

## 6. Workstream W: worker side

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
| `socket`, `socket_adapter` | `SocketEndpoint` | `HEARTH_PHOENIX_SOCKET_PATH` (required on Linux; `ValueError` if missing) |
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
- `SocketEndpoint`: removes a stale socket file before bind; accepts connections on a daemon thread; each connection handled on its own daemon thread, reading newline-delimited requests until EOF; `stop()` closes the listener and unlinks the path.
- `FileEndpoint`: a daemon thread writes `{"status": "ok"|"unhealthy", "pid": int, "ts": float, "message": str}` atomically (temp file in the same directory, then `os.replace`) every interval; `"ok"` iff `health_fn()` is HEALTHY. Writes once synchronously inside `start()` so the first check after start can pass. `stop()` stops the thread and removes the file.
- `PipeEndpoint`: on `start()`, duplicates file descriptor 1 for the protocol channel and then points descriptor 1 (and `sys.stdout`) at descriptor 2, so ordinary prints from the worker go to stderr and cannot corrupt the protocol. Reads `sys.stdin.buffer` line by line on a daemon thread; writes each reply as one line plus flush on the duplicated descriptor; EOF on stdin calls `request_shutdown()` (the supervisor closed the pipe).
- `NullEndpoint`: does nothing.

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

Health normalization (one function, unit-tested): `HealthResult` is used as is; `True`/`None` → HEALTHY; `False` → UNHEALTHY; a dict with key `status` → HEALTHY iff the value is `"ok"` or `"healthy"`, else UNHEALTHY, with the dict as JSON in `message`; a dict without `status` → HEALTHY; an exception → UNHEALTHY with the exception text. With no registered health function, health is HEALTHY with message `"ok"` while the app is running and not stopping; once `stopping` is set, every health result is UNHEALTHY with message `"stopping"`.

`start()` sequence:
1. Install SIGTERM and SIGINT handlers (main thread).
2. `endpoint = endpoint_from_env()`; `endpoint.start(health, request_shutdown, message_fn)`.
3. Raise `RuntimeError` if no `@run` function (after stopping the endpoint).
4. Call the run function.
5. On normal return: stop the endpoint, run the shutdown function if not yet run, `sys.exit(0)`. On an unhandled exception: log it, stop the endpoint, run the shutdown function if not yet run, `sys.exit(1)`.

Shutdown path: the signal handler sets `stopping`, runs the shutdown function once (exceptions logged, not raised), stops the endpoint, and raises `SystemExit(0)` in the main thread, which ends the run function. A remote shutdown request (`request_shutdown`) sends SIGTERM to the worker's own pid, so every shutdown takes the same path. A cooperative run function may instead poll `app.stopping`.

The discarded-transport bug (R37, N-A) and the ignored-SIGTERM bug (R38) are fixed by this section; the adapter transport names (R32) are handled by §6.1.

### 6.3 `install_graceful_shutdown(handler, timeout: float | None = None)` (`worker/signals.py`)

Unchanged behavior when `timeout` is `None`. With a timeout, a daemon `threading.Timer` started in the signal handler calls `os._exit(1)` if the handler has not finished within `timeout` seconds (fixes R39 by implementing the documented forced termination as an option).

## 7. Workstream S: supervisor and lifecycle

- **S1 Operation lock** (fixes R6). `Supervisor` gains `self._op_lock = threading.RLock()`. `start()`, `update()`, `stop()` and `reconfigure()` each hold it for their whole duration, so concurrent calls run one after another. The existing `self._lock` still guards state fields; lock order is always `_op_lock` then `_lock`. The monitor thread never takes `_op_lock` (it continues to skip work while state is `updated` or `rolling_back`).
- **S2 Every update result carries a health result** (fixes N-B). `update()` always returns `{"success": bool, "action": str, "state": str, "health": HealthResult}`. Actions: `commit`; `rollback` (rollback healthy); `rollback-failed-recovered` (cold restart succeeded; `health` is the failed rollback result); `rollback-failed` (`health` is the failed rollback result). `state` is the supervisor's actual state after the call.
- **S3 `update()` requires a worker path.** `update()` raises `ValueError("update() requires worker_path")` when `worker_path` is `None`, before touching the running worker (today it would restart the unchanged command and report a misleading result).
- **S4 `start(wait_healthy: bool = False, timeout: float = 10.0)`** (fixes R5 by option). With `wait_healthy=True`, after spawning, `start()` waits through `lifecycle.await_healthy` with the configured health check (or the transport's); if unhealthy it stops the worker, resets to `cold`, and raises `RuntimeError` with the health message. Default behavior is unchanged.
- **S5 Pipes for pipe transports** (fixes R31). `WorkerLifecycle.spawn(cmd, config)` passes `stdin=subprocess.PIPE, stdout=subprocess.PIPE` (bytes mode, default buffering) when `config.get("HEARTH_PHOENIX_TRANSPORT")` is `pipe` or `pipe_adapter`; stderr follows `log_mode`. Otherwise unchanged.
- **S6 Idempotent kill** (fixes R15). `WorkerLifecycle.kill(proc, graceful_timeout)` returns `True` without signalling when `proc.poll()` is not `None`. The precondition that raised `ContractViolationError` is removed.
- **S7 State names follow the code** (R7, R8): `cold`, `running`, `updated`, `rolling_back`, `degraded`, `unrecoverable`. Docs change, code does not.
- **S8 No orphan worker after stop.** `Supervisor.stop()` must leave no live worker even when called while the monitor thread is mid-restart: after joining the monitor thread, `stop()` re-checks `self._proc` and kills any worker spawned during the join.

## 8. Workstream D: daemon wrapper and adapters

- **D1 Default lifecycle** (fixes R23, N-C). `DaemonWrapper.__init__` gains `manage_daemon: bool = True`. When `manage_daemon` is true and `lifecycle` is `None`, the wrapper creates `WorkerLifecycle()`. When false, no daemon is spawned or killed (attach to an external daemon) and state is driven by backend health alone (D2). `Supervisor.wrap_daemon(...)` therefore produces a wrapper that starts its daemon.
- **D2 Backend health drives state** (fixes R24, R25; matches AGENTS key decision 2). The monitor thread runs whenever the wrapper is started (also with `manage_daemon=False`). Every `health_interval` seconds (constructor param, default 5.0) it evaluates backend health: the custom `health_check` if given, else `backend.health_check(timeout=2.0)`. After `unhealthy_threshold` (default 3) consecutive non-HEALTHY results the state becomes `degraded`; the first HEALTHY result returns it to `running`. Daemon death handling (restart, crash loop, `unrecoverable`) is unchanged and takes precedence; `unrecoverable` is never left automatically. `status()` keeps its current keys and adds `consecutive_health_failures`.
- **D3 HTTP adapter server** (fixes R27, R28). `HttpAdapter` frontends use `ThreadingHTTPServer` (`daemon_threads = True`) and a handler subclass created per adapter instance (`type(f"_Handler_{id(self)}", (_RequestHandler,), {"adapter": self})`), so two frontends in one process each answer only their own requests.
- **D4 Frontend health** (fixes N-D). `GET /health` on an HTTP frontend reports backend health only when that adapter has a `backend_url`; otherwise it reports the frontend's own liveness: 200 with `{"status": "healthy", "message": "frontend running"}`.
- **D5 Direction coercion** (fixes R33 in code as well as docs). Every adapter constructor accepts `InterfaceDirection` or its string value (`"frontend"`, `"backend"`, `"bidirectional"`); strings are converted with `InterfaceDirection(value)`; any other value raises `ValueError`.
- **D6 CLI adapter is backend-only** (fixes R30 part). `CliAdapter`'s default direction becomes `BACKEND`; constructing it with `FRONTEND` or `BIDIRECTIONAL` raises `ValueError("CliAdapter supports BACKEND only")`. The `NOT_IMPLEMENTED` frontend path is removed.
- **D7 Pipe adapter frontend and backend binding** (fixes R30 part, R31 part). `PipeAdapter`'s default direction becomes `BACKEND`. With `FRONTEND` or `BIDIRECTIONAL`, `start()` begins a frontend loop on a daemon thread that reads JSON lines `{"action","payload"}` from `in_stream` and writes `{"action","payload"}` reply lines to `out_stream` (constructor params, defaults `sys.stdin.buffer` and `sys.stdout.buffer`), calling the registered request handler; EOF ends the loop. `DaemonWrapper.start()` calls `backend.set_process(proc)` after spawning when the backend has `set_process`, and does the same after each restart.
- **D8 Request admission limit** (fixes R29). `InterfaceRegistry` wraps each frontend's request handler with an in-flight counter whose capacity is the frontend's `queue_size` (default 100). A request arriving while `capacity` requests are in flight is rejected at once with `Message(action="error", payload={"reason": "queue_overflow"}, metadata={"source": name, "error_code": "QUEUE_OVERFLOW"})` and counted; `InterfaceRegistry.overflow_count(name) -> int` reports the count. `BoundedQueue` and `enqueue_request` stay for API compatibility. Docs describe the behavior as "rejects new requests at capacity", not FIFO eviction, because in-flight synchronous requests cannot be evicted.

## 9. Workstream C: contracts and capabilities

- **C1 Several methods per operation** (fixes R11). `WorkerContract._contracts` becomes `dict[Operation, list[Callable]]`, filled in definition order by walking the class MRO from base to subclass and each class's `__dict__` in order (a subclass method with the same name replaces the inherited one in place). `get_contract(op)` returns the first bound method (unchanged signature); new `get_contracts(op) -> list[Callable]` returns all bound methods. Discovery reports each operation label once. An operation is verified only if every registered method passes its existing per-method verification.
- **C2 Scanner coverage** (fixes R13). Everywhere the capability scanner accepts `ast.FunctionDef` it also accepts `ast.AsyncFunctionDef`. `serialize`/`deserialize` are recognized as `STATE_SERIALIZATION` method names in addition to the existing names.
- **C3 Undeclared operations stay `UNKNOWN`** (decides R10). `UNKNOWN` means "not checked", which is the truth for an operation the worker did not declare and the verifier did not test. Docs, API.md and `NOTES/contract_integration_tests.md` change; code and `tests/integration/test_contract_integration.py` keep `UNKNOWN`, and that test's comment changes from "implementation behavior" to a statement of this decision.
- **C4 Docs follow code** for R9 (missing health/hotswap capability gives `UNKNOWN`), R12 (`DowngradeEngine.apply`, failure names `health_500` and `crash_during_transfer` as coded), R14 (crash loop at `>= threshold`), R19 (predicates are callables), R20 (`VerificationReport` fields as coded).

## 10. Workstream X: examples, end-to-end proof, docs

### 10.1 Examples

Every file in `examples/` is exercised by `tests/integration/test_examples.py`:
- Worker examples meant to run forever (`standalone_worker.py`, `http_worker.py`, `contract_worker.py`) are launched as subprocesses with an explicit transport environment, must pass a health check through the matching parent-side transport within 10 s, and must exit with code 0 within 5 s of SIGTERM.
- Self-contained demos (`supervised_hotswap.py`, `daemon_wrapper_example.py`) must exit 0 within 60 s with no stray process. `supervised_hotswap.py` must show a committed healthy update and a rolled-back unhealthy update. `daemon_wrapper_example.py` reads status as a dict (fixes R34) and uses enum directions.
- `examples/self_restart_daemon.py` is added per fleet spec §4.8.
- Examples use only documented, existing API (fixes R17: `HealthResult(status, message)`, no `details`/`latency`).

### 10.2 Documentation reconciliation

One task, run last, rewrites every stale statement found by the recon so the docs describe the code at cycle end: `AGENTS.md` (module inventory, status, env vars, CLI, principles, the logging-location change of fleet §4.1), `README.md`, `readme-docs/API.md`, `USAGE.md`, `ARCHITECTURE.md`, `PLAN.md` and `PHASE2_CHECKLIST.md` status notes (the checklist's string `@contract("stop")` example is corrected to `@contract(Operation.STOP)`), `design/bootstrap-subreaper-design.md` addendum, `NOTES/open_questions_resolved.md`, and a one-line "historical backup, not maintained" header on `readme-docs-backup/README.md`. Every docs row of §16 is covered. Every code sample in `README.md` and `readme-docs/*.md` that is marked runnable is extracted and executed by `tests/test_docs_examples.py` (blocks fenced as ```python that start with the comment `# doctest: run`); other blocks are illustrative and say so.

## 11. Workstream X (cont.): packaging and release

- Version `0.3.0` (minor bump required by fleet spec §4.6).
- `[project.scripts] hearthphoenix = "hearthphoenix.cli:main"`; `hearthphoenix/__main__.py`.
- `dev` extra: `pytest>=7.0`, `pytest-asyncio>=0.21`, `pytest-timeout>=2.1`, `build>=1.0`.
- `[tool.pytest.ini_options]`: `timeout = 300`, `asyncio_default_fixture_loop_scope = "function"`, existing `slow` marker.
- `[tool.hatch.build.targets.sdist] include = ["hearthphoenix", "tests", "examples", "readme-docs", "README.md", "AGENTS.md", "pyproject.toml"]`, so the sdist never touches the dangling `agent-residents/` symlinks.
- No `pisces` extra (it is not on PyPI); docs state how to use it from a source checkout and that the tested commit is `928b8fe` (pisces 0.1.0).
- Release check (`tests/integration/test_packaging.py`, marked `slow`): build wheel and sdist into a temp dir with `python -m build`, install the wheel into a fresh venv created with `--system-site-packages` off, run `hearthphoenix --help`, `python -m hearthphoenix --help`, and import every name in `hearthphoenix.__all__`. Skips (not fails) when the network blocks building isolated environments, and says so in the skip reason; the executor then runs the same check with `--no-isolation`.
- `tests/test_package_surface.py` asserts the new public names (fleet §4.9a plus `WorkerEndpoint`, `endpoint_from_env`) are exported.

## 12. Testing strategy and verification gates

### 12.1 Per task
Each implementation task ships its own tests (unit tests, plus integration tests under `tests/integration/` for anything that spawns processes). Contract fixtures in the DAG are run as tests. Every normative rule in §§5 to 11 has at least one direct test in its owning task (the fleet spec's blanket rule extended to this spec).

### 12.2 Leak guard (task T)
`tests/conftest.py` (new, repo-wide):
- At session start, set `os.environ["HEARTH_PHOENIX_TEST_RUN"] = <uuid4 hex>`; every process the tests start inherits it, including processes in new sessions.
- At session end, scan `/proc/*/environ` (Linux) for that marker, excluding the pytest process itself. Any match is a leak: kill it (SIGKILL to its process group when it leads one, else the pid), and fail the session with the list of leaked pids and command lines. On non-Linux the guard is a no-op.
- Merge, not replace, the existing `tests/integration/conftest.py` behavior.

### 12.3 Whole-suite gates (executor)
1. `python -m pytest` green with the leak guard active, three consecutive full runs (flake check), plus one run with `PYTHONPATH` including the pisces checkout so the s-expression tests run.
2. All examples pass (§10.1); packaging check passes (§11).
3. The supervised hotswap scenario (commit and rollback) runs through each of the five transports in `tests/integration/test_transport_matrix.py` (new, owned by the W chunk's integration task): one healthy update commits, one unhealthy update rolls back, per transport.

### 12.4 Independent verification
- After each worker reports done, a verifier agent that did not write the code re-runs that task's tests and reviews the diff against its work order; it reports pass/fail with evidence. Disagreement goes back to the worker, never fixed by the verifier.
- For the high-risk chunks (bootstrap mechanism, lifecycle adoption, worker endpoints, wrapper admission/health), an adversarial tester writes extra tests from the work order's contract alone, without reading the implementation.
- A final code review of the whole diff (correctness focus) runs before the PR is opened.
- The final report states which results are independently verified and which are self-graded only.

## 13. Semantic conventions

All of fleet spec §6, plus:
- **Wire formats**: as in §3 and §6.1; replies are single-line JSON objects terminated by `\n`, UTF-8.
- **Health vocabulary**: `HealthStatus` values `healthy`, `degraded`, `unhealthy`, `crash_loop` on the wire; the file heartbeat alone uses `"ok"` for healthy (observed protocol); parsers on the parent side accept both `"ok"` and `"healthy"` as healthy (S-chunk change to `FileTransport`, `SocketTransport`, `PipeTransport` parsing; small and backward compatible).
- **Times**: durations are float seconds; deadlines use `time.monotonic()`; persisted timestamps are `time.time()` epoch floats.
- **Signals**: graceful stop is SIGTERM, then SIGKILL after the stated grace period; exit code 0 for a requested shutdown.
- **Errors**: invalid arguments raise `ValueError`; bootstrap and fleet operational failures raise `BootstrapError`; contract violations raise `ContractViolationError`. Error messages name the offending value.
- **Ports**: tests bind port 0 (ephemeral) wherever the API allows, and never assume 9876 is free.

## 14. Scope

IS: everything in §§5 to 12.
IS NOT: fleet spec §7 out-of-scope items; continuous-integration configuration (would spend the owner's CI minutes; offered separately); adding a LICENSE file (legal text is the owner's call; `pyproject.toml` already declares MIT); changing `agent-residents/` (owner's records); updating the copy of this package inside the sync-swords plugin repo (separate repository; the report says the copy will be stale); Windows/macOS work.

## 15. Implementation phases and DAG

DAG file: `design/completion/completion-dag.json`, mode `validated`, assembled from this spec and the fleet DAG (fleet task ids, contracts and fixtures reused where unchanged). Work orders in `design/completion/work-orders/`.

Order:
1. **Phase 1**: T.
2. **Phase 2** (parallel): W, S, D, C, and fleet waves 1 to 2; then fleet waves 3 to 4. Edges: fleet `mech.lifecycle.proxy` and `mech.lifecycle.adoption` depend on S5 and S6 (lifecycle.py); D7's DaemonWrapper binding depends on S5; F9 lives in `mech.lifecycle.adoption`; F1, F2, F6 live in `mech.bootstrap.respawn-fifo-env` (or a successor task chained after it on `bootstrap.py`); F3 and F7 in `mech.handle.cas-api` and `svc.fleet.launch-meta-mutex`; F8 in `svc.herd.method-schemas`.
3. **Phase 3**: transport matrix test (needs W and S), examples (needs W, S, D, F), packaging (needs F's CLI).
4. **Phase 4**: docs reconciliation (needs everything).

### 15.1 File ownership by workstream (for assembly; one owner per file per wave)
- W: `hearthphoenix/worker/*`, `tests/test_worker_*.py`, `tests/integration/test_transport_matrix.py`.
- S: `hearthphoenix/supervisor.py`, `hearthphoenix/lifecycle.py`, `hearthphoenix/transports/*` (parser tolerance only), `tests/test_supervisor*.py`, `tests/test_lifecycle*.py`, `tests/test_transports/*`.
- D: `hearthphoenix/wrappers/daemon_wrapper.py`, `interface_registry.py`, `adapters/*`, their tests.
- C: `hearthphoenix/contracts.py`, `capabilities.py`, `tests/test_contracts*.py`, `tests/test_capabilities*.py`, `tests/integration/test_contract_integration.py` (comment only).
- F: the files named in the fleet work orders, re-split per F4.
- T: `tests/conftest.py`, `pyproject.toml` pytest section.
- X: `examples/*`, `tests/integration/test_examples.py`, `tests/integration/test_packaging.py`, `tests/test_docs_examples.py`, docs files, `pyproject.toml` project/build sections (after T's edit).
- `hearthphoenix/__init__.py`: one owner per wave; the packaging task does the final export pass.

## 16. Decision log for audited items

| Item | Decision | Where |
|---|---|---|
| R1 | Env fixed at launch with `env` delta (fleet); add `cwd` | F3 |
| R2 | Backoff on auto respawn | F1 |
| R3 | Extra-child spawn removed | F2 |
| R4 | Group kill and signal handling per fleet | fleet §3.1, §4.1 |
| R5 | Optional `wait_healthy`; docs | S4, §10.2 |
| R6 | Operation lock | S1 |
| R7, R8 | Docs follow code state names | S7 |
| R9 | Docs: UNKNOWN for missing health/hotswap | C4 |
| R10 | Keep UNKNOWN | C3 |
| R11 | List of methods per operation | C1 |
| R12 | Docs follow code | C4 |
| R13 | Async defs, extra names | C2 |
| R14 | Docs: `>=` | C4 |
| R15 | Idempotent kill | S6 |
| R16 | Docs: constant interval | §10.2 |
| R17 | Docs and examples use real fields | §10.1 |
| R18 | Docs: four statuses | §10.2 |
| R19, R20 | Docs follow code | C4 |
| R21 | Docs: snapshot naming and errors as coded | §10.2 |
| R22 | Docs: `wrap_worker` uses `FileTransport` unless given one | §10.2 |
| R23 | Default lifecycle | D1 |
| R24, R25 | Backend health drives state | D2 |
| R26 | Docs: `cold` | §10.2 |
| R27, R28 | Threading server, per-instance handler | D3 |
| R29 | Admission limit | D8 |
| R30 | CLI backend-only; pipe frontend implemented | D6, D7 |
| R31 | Pipes in spawn; wrapper binds pipe backend | S5, D7 |
| R32 | Adapter names mapped to endpoints | §6.1 |
| R33 | Coerce strings; docs use enums | D5 |
| R34 | Example fixed | §10.1 |
| R35 | Docs: real env names | §10.2 |
| R36 | Docs: transports are clients; worker endpoints serve | §6.1, §10.2 |
| R37, N-A | Worker serves health | §6 |
| R38 | Worker exits on SIGTERM | §6.2 |
| R39 | Optional timeout | §6.3 |
| R40 | Fleet extensions | fleet §4.4 |
| R41 | Defaults emitted; unannotated allowed | F8 |
| R42, R44 | Ownership and wave fixes | F4 |
| R43 | Old allocations are history; this cycle executes with its own workers | §15 |
| R45 | Work-order environment facts | F5 |
| R46 | No pisces extra; documented | §11 |
| R47 | Every example tested | §10.1 |
| N-B | Health always present | S2 |
| N-C | Default lifecycle | D1 |
| N-D | Frontend own liveness | D4 |
| Bootstrap malformed input | Discard | F6 |
| Handle stop exception type | `BootstrapError` | F7 |
| Stale docs (recon "Stale" list) | Rewritten | §10.2 |

## 17. Open questions

All decisions required to begin implementation have been resolved. Open questions will emerge from the first test run. They always do. Three decisions above were made by the executor in the owner's absence and are flagged for the owner's review in the final report: keeping `UNKNOWN` for undeclared operations (C3), backend health driving wrapper state (D2), and the default directions of `PipeAdapter` and `CliAdapter` becoming `BACKEND` (D6, D7).
