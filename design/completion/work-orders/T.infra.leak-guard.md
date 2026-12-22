# Work Order: T.infra.leak-guard

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `aef697aed4385490` for `contract:T.infra.leak-guard->W.endpoints.core`
- `d130fa2e667dab6b` for `contract:T.infra.leak-guard->W.signals.timeout`
- `b1ad988835d18203` for `contract:T.infra.leak-guard->S.transports.parser-tolerance`
- `69c564678693cd88` for `contract:T.infra.leak-guard->S.lifecycle.spawn-kill`
- `51053b7e61bcd795` for `contract:T.infra.leak-guard->D.adapters.http`
- `e43edd917dbff932` for `contract:T.infra.leak-guard->D.registry.admission`
- `34f8157d51e0756d` for `contract:T.infra.leak-guard->C.contracts.multi-method`
- `aa8e32f1d630f5c7` for `contract:T.infra.leak-guard->C.capabilities.scanner`
- `e4f110619a5b1869` for `contract:T.infra.leak-guard->mech.bootstrap.state-generation`
- `52877baafc77f45b` for `contract:T.infra.leak-guard->mech.lifecycle.lockfile`
- `93ac3403e3a5d90e` for `contract:T.infra.leak-guard->svc.fleet.launch-meta-mutex`
- `87e9c795f2db97dc` for `contract:T.infra.leak-guard->svc.health.probes`
- `c640ce6919654241` for `contract:T.infra.leak-guard->svc.cli.entry-dispatcher`
- `57cab978d3386ad0` for `contract:T.infra.leak-guard->xlate.io.registry`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `T.infra.leak-guard`  
**Name**: Repo-wide leak guard, free_port helper, pytest config  
**Wave**: 1 | **Size**: M | **Chunk**: `T`

**Description**: Create tests/conftest.py with the session leak guard (marker env var, /proc scan, kill and fail), merge the existing tests/integration/conftest.py behaviour, add tests/helpers.py::free_port(), and set the pytest section of pyproject.toml (timeout, asyncio loop scope, slow marker) plus the dev extra so pytest-timeout is installed.

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. At session start HEARTH_PHOENIX_TEST_RUN is set to a fresh uuid4 hex and is inherited by child processes, including ones started with start_new_session=True (direct test).
2. At session end any process (other than pytest itself) whose /proc/<pid>/environ carries the marker is killed (process group SIGKILL when it is a group leader, else the pid) and the session fails listing pid and command line; proven by a pytester-style or subprocess-run inner pytest session that deliberately leaks a sleeper.
3. A clean inner session passes; on non-Linux the guard is a no-op.
4. Existing tests/integration/conftest.py fixtures and behaviour still work (merged, not replaced); the full existing suite still passes under the guard.
5. tests/helpers.py::free_port() returns an int port that can be bound on 127.0.0.1 immediately after the call.
6. pyproject.toml [tool.pytest.ini_options] has timeout = 300, asyncio_default_fixture_loop_scope = "function", the existing slow marker; dev extra lists pytest>=7.0, pytest-asyncio>=0.21, pytest-timeout>=2.1, build>=1.0. No other pyproject section is changed.

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `tests/integration/conftest.py`, `pyproject.toml`

**Artifacts you own (write only these)**:
- `tests/conftest.py`
- `tests/helpers.py`
- `tests/integration/conftest.py (merge existing behaviour)`
- `pyproject.toml (pytest section and dev extra only)`
- `tests/test_leak_guard.py`

A parenthetical after a path says which part of a shared file is yours; earlier tasks on the same file have finished before you start and later ones start after you finish, so keep their parts working. Do not edit `hearthphoenix/__init__.py` (the packaging task owns the final export pass) unless it is listed above.

Read several files in one shell call (for example `cat a b c` or `sed -n` ranges), not one tool call per file.

## Specification
Verbatim from `design/completion/spec_v1.0.0.md` (normative for this cycle).

### 12.2 Leak guard (task T)
`tests/conftest.py` (new, repo-wide):
- At session start, set `os.environ["HEARTH_PHOENIX_TEST_RUN"] = <uuid4 hex>`; every process the tests start inherits it, including processes in new sessions.
- At session end, scan `/proc/*/environ` (Linux) for that marker, excluding the pytest process itself. Any match is a leak: kill it (SIGKILL to its process group when it leads one, else the pid), and fail the session with the list of leaked pids and command lines. On non-Linux the guard is a no-op.
- Merge, not replace, the existing `tests/integration/conftest.py` behavior.

## 13. Semantic conventions

All of fleet spec §6, plus:
- **Wire formats**: as in §3 and §6.1; replies are single-line JSON objects terminated by `\n`, UTF-8.
- **Health vocabulary**: `HealthStatus` values `healthy`, `degraded`, `unhealthy`, `crash_loop` on the wire; the file heartbeat alone uses `"ok"` for healthy (observed protocol); parsers on the parent side accept both `"ok"` and `"healthy"` as healthy (S-chunk change to `FileTransport`, `SocketTransport`, `PipeTransport` parsing; small and backward compatible).
- **Times**: durations are float seconds; deadlines use `time.monotonic()`; persisted timestamps are `time.time()` epoch floats.
- **Signals**: graceful stop is SIGTERM, then SIGKILL after the stated grace period; exit code 0 for a requested shutdown.
- **Errors**: invalid arguments raise `ValueError`; bootstrap and fleet operational failures raise `BootstrapError`; contract violations raise `ContractViolationError`. Error messages name the offending value.
- **Ports**: tests never assume 9876 is free. Where the API takes a port the supervisor must know in advance (REST, `http_adapter`), tests get one from a shared helper `tests/helpers.py::free_port()` that binds a probe socket to port 0, reads the port and closes it (the small reuse race is accepted); where an API can bind port 0 itself and report the result (adapter frontends), tests use 0.

## 11. Workstream X (cont.): packaging and release

- Version `0.3.0` (minor bump required by fleet spec §4.6).
- `[project.scripts] hearthphoenix = "hearthphoenix.cli:main"`; `hearthphoenix/__main__.py`.
- `dev` extra: `pytest>=7.0`, `pytest-asyncio>=0.21`, `pytest-timeout>=2.1`, `build>=1.0`.
- `[tool.pytest.ini_options]`: `timeout = 300`, `asyncio_default_fixture_loop_scope = "function"`, existing `slow` marker.
- `[tool.hatch.build.targets.sdist] include = ["hearthphoenix", "tests", "examples", "readme-docs", "README.md", "AGENTS.md", "pyproject.toml"]`, so the sdist never touches the dangling `agent-residents/` symlinks.
- No `pisces` extra (it is not on PyPI); docs state how to use it from a source checkout and that the tested commit is `928b8fe` (pisces 0.1.0).
- Release check (`tests/integration/test_packaging.py`, marked `slow`): build wheel and sdist into a temp dir with `python -m build`, install the wheel into a fresh venv created with `--system-site-packages` off, run `hearthphoenix --help`, `python -m hearthphoenix --help`, and import every name in `hearthphoenix.__all__`. Skips (not fails) when the network blocks building isolated environments, and says so in the skip reason; the executor then runs the same check with `--no-isolation`.
- `tests/test_package_surface.py` asserts the new public names (fleet §4.9a plus `WorkerEndpoint`, `endpoint_from_env`) are exported.

## Provides Contracts

### `contract:T.infra.leak-guard->W.endpoints.core`
**Name**: Leak guard and free_port helper  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `W.endpoints.core`  
**Verification**: test_assertion

**Signature**:
```
output: tests/helpers.py free_port() -> int (bindable 127.0.0.1 port); every test session sets HEARTH_PHOENIX_TEST_RUN and fails if a marked process survives; pytest-timeout active with timeout=300
input: W.endpoints.core (Worker-side transport endpoints) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- free_port() never returns 9876 by assumption; it binds port 0 and returns the kernel choice
- the marker is inherited by every child, including new sessions
- a session with a surviving marked process fails and the process is killed
**Side Effects**:
- sets HEARTH_PHOENIX_TEST_RUN in os.environ for the session
- kills leaked processes at session end
**Fixtures**:
- **free-port-bindable**: input `{"call": "free_port()"}` -> expected `{"type": "int", "range": [1024, 65535], "bind_127.0.0.1_succeeds": true}`
- **leaked-sleeper-fails-session**: input `{"inner_test": "subprocess.Popen(['sleep','60'], start_new_session=True) without cleanup"}` -> expected error `{"session_outcome": "failed", "report_lists": ["pid", "cmdline"], "sleeper_alive_after": false}`

### `contract:T.infra.leak-guard->W.signals.timeout`
**Name**: Leak guard and free_port helper  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `W.signals.timeout`  
**Verification**: test_assertion

**Signature**:
```
output: tests/helpers.py free_port() -> int (bindable 127.0.0.1 port); every test session sets HEARTH_PHOENIX_TEST_RUN and fails if a marked process survives; pytest-timeout active with timeout=300
input: W.signals.timeout (install_graceful_shutdown forced-exit timeout) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- free_port() never returns 9876 by assumption; it binds port 0 and returns the kernel choice
- the marker is inherited by every child, including new sessions
- a session with a surviving marked process fails and the process is killed
**Side Effects**:
- sets HEARTH_PHOENIX_TEST_RUN in os.environ for the session
- kills leaked processes at session end
**Fixtures**:
- **free-port-bindable**: input `{"call": "free_port()"}` -> expected `{"type": "int", "range": [1024, 65535], "bind_127.0.0.1_succeeds": true}`
- **leaked-sleeper-fails-session**: input `{"inner_test": "subprocess.Popen(['sleep','60'], start_new_session=True) without cleanup"}` -> expected error `{"session_outcome": "failed", "report_lists": ["pid", "cmdline"], "sleeper_alive_after": false}`

### `contract:T.infra.leak-guard->S.transports.parser-tolerance`
**Name**: Leak guard and free_port helper  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `S.transports.parser-tolerance`  
**Verification**: test_assertion

**Signature**:
```
output: tests/helpers.py free_port() -> int (bindable 127.0.0.1 port); every test session sets HEARTH_PHOENIX_TEST_RUN and fails if a marked process survives; pytest-timeout active with timeout=300
input: S.transports.parser-tolerance (Transport parsers accept ok and healthy; REST HTTPError parsing) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- free_port() never returns 9876 by assumption; it binds port 0 and returns the kernel choice
- the marker is inherited by every child, including new sessions
- a session with a surviving marked process fails and the process is killed
**Side Effects**:
- sets HEARTH_PHOENIX_TEST_RUN in os.environ for the session
- kills leaked processes at session end
**Fixtures**:
- **free-port-bindable**: input `{"call": "free_port()"}` -> expected `{"type": "int", "range": [1024, 65535], "bind_127.0.0.1_succeeds": true}`
- **leaked-sleeper-fails-session**: input `{"inner_test": "subprocess.Popen(['sleep','60'], start_new_session=True) without cleanup"}` -> expected error `{"session_outcome": "failed", "report_lists": ["pid", "cmdline"], "sleeper_alive_after": false}`

### `contract:T.infra.leak-guard->S.lifecycle.spawn-kill`
**Name**: Leak guard and free_port helper  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `S.lifecycle.spawn-kill`  
**Verification**: test_assertion

**Signature**:
```
output: tests/helpers.py free_port() -> int (bindable 127.0.0.1 port); every test session sets HEARTH_PHOENIX_TEST_RUN and fails if a marked process survives; pytest-timeout active with timeout=300
input: S.lifecycle.spawn-kill (WorkerLifecycle pipes, idempotent group kill, log hygiene, reset()) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- free_port() never returns 9876 by assumption; it binds port 0 and returns the kernel choice
- the marker is inherited by every child, including new sessions
- a session with a surviving marked process fails and the process is killed
**Side Effects**:
- sets HEARTH_PHOENIX_TEST_RUN in os.environ for the session
- kills leaked processes at session end
**Fixtures**:
- **free-port-bindable**: input `{"call": "free_port()"}` -> expected `{"type": "int", "range": [1024, 65535], "bind_127.0.0.1_succeeds": true}`
- **leaked-sleeper-fails-session**: input `{"inner_test": "subprocess.Popen(['sleep','60'], start_new_session=True) without cleanup"}` -> expected error `{"session_outcome": "failed", "report_lists": ["pid", "cmdline"], "sleeper_alive_after": false}`

### `contract:T.infra.leak-guard->D.adapters.http`
**Name**: Leak guard and free_port helper  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `D.adapters.http`  
**Verification**: test_assertion

**Signature**:
```
output: tests/helpers.py free_port() -> int (bindable 127.0.0.1 port); every test session sets HEARTH_PHOENIX_TEST_RUN and fails if a marked process survives; pytest-timeout active with timeout=300
input: D.adapters.http (HTTP adapter threading server, per-instance handler, frontend health) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- free_port() never returns 9876 by assumption; it binds port 0 and returns the kernel choice
- the marker is inherited by every child, including new sessions
- a session with a surviving marked process fails and the process is killed
**Side Effects**:
- sets HEARTH_PHOENIX_TEST_RUN in os.environ for the session
- kills leaked processes at session end
**Fixtures**:
- **free-port-bindable**: input `{"call": "free_port()"}` -> expected `{"type": "int", "range": [1024, 65535], "bind_127.0.0.1_succeeds": true}`
- **leaked-sleeper-fails-session**: input `{"inner_test": "subprocess.Popen(['sleep','60'], start_new_session=True) without cleanup"}` -> expected error `{"session_outcome": "failed", "report_lists": ["pid", "cmdline"], "sleeper_alive_after": false}`

### `contract:T.infra.leak-guard->D.registry.admission`
**Name**: Leak guard and free_port helper  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `D.registry.admission`  
**Verification**: test_assertion

**Signature**:
```
output: tests/helpers.py free_port() -> int (bindable 127.0.0.1 port); every test session sets HEARTH_PHOENIX_TEST_RUN and fails if a marked process survives; pytest-timeout active with timeout=300
input: D.registry.admission (InterfaceRegistry in-flight admission limit) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- free_port() never returns 9876 by assumption; it binds port 0 and returns the kernel choice
- the marker is inherited by every child, including new sessions
- a session with a surviving marked process fails and the process is killed
**Side Effects**:
- sets HEARTH_PHOENIX_TEST_RUN in os.environ for the session
- kills leaked processes at session end
**Fixtures**:
- **free-port-bindable**: input `{"call": "free_port()"}` -> expected `{"type": "int", "range": [1024, 65535], "bind_127.0.0.1_succeeds": true}`
- **leaked-sleeper-fails-session**: input `{"inner_test": "subprocess.Popen(['sleep','60'], start_new_session=True) without cleanup"}` -> expected error `{"session_outcome": "failed", "report_lists": ["pid", "cmdline"], "sleeper_alive_after": false}`

### `contract:T.infra.leak-guard->C.contracts.multi-method`
**Name**: Leak guard and free_port helper  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `C.contracts.multi-method`  
**Verification**: test_assertion

**Signature**:
```
output: tests/helpers.py free_port() -> int (bindable 127.0.0.1 port); every test session sets HEARTH_PHOENIX_TEST_RUN and fails if a marked process survives; pytest-timeout active with timeout=300
input: C.contracts.multi-method (Several contract methods per operation) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- free_port() never returns 9876 by assumption; it binds port 0 and returns the kernel choice
- the marker is inherited by every child, including new sessions
- a session with a surviving marked process fails and the process is killed
**Side Effects**:
- sets HEARTH_PHOENIX_TEST_RUN in os.environ for the session
- kills leaked processes at session end
**Fixtures**:
- **free-port-bindable**: input `{"call": "free_port()"}` -> expected `{"type": "int", "range": [1024, 65535], "bind_127.0.0.1_succeeds": true}`
- **leaked-sleeper-fails-session**: input `{"inner_test": "subprocess.Popen(['sleep','60'], start_new_session=True) without cleanup"}` -> expected error `{"session_outcome": "failed", "report_lists": ["pid", "cmdline"], "sleeper_alive_after": false}`

### `contract:T.infra.leak-guard->C.capabilities.scanner`
**Name**: Leak guard and free_port helper  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `C.capabilities.scanner`  
**Verification**: test_assertion

**Signature**:
```
output: tests/helpers.py free_port() -> int (bindable 127.0.0.1 port); every test session sets HEARTH_PHOENIX_TEST_RUN and fails if a marked process survives; pytest-timeout active with timeout=300
input: C.capabilities.scanner (Capability scanner handles async defs and serialize names) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- free_port() never returns 9876 by assumption; it binds port 0 and returns the kernel choice
- the marker is inherited by every child, including new sessions
- a session with a surviving marked process fails and the process is killed
**Side Effects**:
- sets HEARTH_PHOENIX_TEST_RUN in os.environ for the session
- kills leaked processes at session end
**Fixtures**:
- **free-port-bindable**: input `{"call": "free_port()"}` -> expected `{"type": "int", "range": [1024, 65535], "bind_127.0.0.1_succeeds": true}`
- **leaked-sleeper-fails-session**: input `{"inner_test": "subprocess.Popen(['sleep','60'], start_new_session=True) without cleanup"}` -> expected error `{"session_outcome": "failed", "report_lists": ["pid", "cmdline"], "sleeper_alive_after": false}`

### `contract:T.infra.leak-guard->mech.bootstrap.state-generation`
**Name**: Leak guard and free_port helper  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `mech.bootstrap.state-generation`  
**Verification**: test_assertion

**Signature**:
```
output: tests/helpers.py free_port() -> int (bindable 127.0.0.1 port); every test session sets HEARTH_PHOENIX_TEST_RUN and fails if a marked process survives; pytest-timeout active with timeout=300
input: mech.bootstrap.state-generation (Bootstrap state-file schema + service-scoped generation) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- free_port() never returns 9876 by assumption; it binds port 0 and returns the kernel choice
- the marker is inherited by every child, including new sessions
- a session with a surviving marked process fails and the process is killed
**Side Effects**:
- sets HEARTH_PHOENIX_TEST_RUN in os.environ for the session
- kills leaked processes at session end
**Fixtures**:
- **free-port-bindable**: input `{"call": "free_port()"}` -> expected `{"type": "int", "range": [1024, 65535], "bind_127.0.0.1_succeeds": true}`
- **leaked-sleeper-fails-session**: input `{"inner_test": "subprocess.Popen(['sleep','60'], start_new_session=True) without cleanup"}` -> expected error `{"session_outcome": "failed", "report_lists": ["pid", "cmdline"], "sleeper_alive_after": false}`

### `contract:T.infra.leak-guard->mech.lifecycle.lockfile`
**Name**: Leak guard and free_port helper  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `mech.lifecycle.lockfile`  
**Verification**: test_assertion

**Signature**:
```
output: tests/helpers.py free_port() -> int (bindable 127.0.0.1 port); every test session sets HEARTH_PHOENIX_TEST_RUN and fails if a marked process survives; pytest-timeout active with timeout=300
input: mech.lifecycle.lockfile (Shared procid-stamped lock helper (lockfile.py)) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- free_port() never returns 9876 by assumption; it binds port 0 and returns the kernel choice
- the marker is inherited by every child, including new sessions
- a session with a surviving marked process fails and the process is killed
**Side Effects**:
- sets HEARTH_PHOENIX_TEST_RUN in os.environ for the session
- kills leaked processes at session end
**Fixtures**:
- **free-port-bindable**: input `{"call": "free_port()"}` -> expected `{"type": "int", "range": [1024, 65535], "bind_127.0.0.1_succeeds": true}`
- **leaked-sleeper-fails-session**: input `{"inner_test": "subprocess.Popen(['sleep','60'], start_new_session=True) without cleanup"}` -> expected error `{"session_outcome": "failed", "report_lists": ["pid", "cmdline"], "sleeper_alive_after": false}`

### `contract:T.infra.leak-guard->svc.fleet.launch-meta-mutex`
**Name**: Leak guard and free_port helper  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `svc.fleet.launch-meta-mutex`  
**Verification**: test_assertion

**Signature**:
```
output: tests/helpers.py free_port() -> int (bindable 127.0.0.1 port); every test session sets HEARTH_PHOENIX_TEST_RUN and fails if a marked process survives; pytest-timeout active with timeout=300
input: svc.fleet.launch-meta-mutex (FleetManager launch mutex + meta.json + resurrection record) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- free_port() never returns 9876 by assumption; it binds port 0 and returns the kernel choice
- the marker is inherited by every child, including new sessions
- a session with a surviving marked process fails and the process is killed
**Side Effects**:
- sets HEARTH_PHOENIX_TEST_RUN in os.environ for the session
- kills leaked processes at session end
**Fixtures**:
- **free-port-bindable**: input `{"call": "free_port()"}` -> expected `{"type": "int", "range": [1024, 65535], "bind_127.0.0.1_succeeds": true}`
- **leaked-sleeper-fails-session**: input `{"inner_test": "subprocess.Popen(['sleep','60'], start_new_session=True) without cleanup"}` -> expected error `{"session_outcome": "failed", "report_lists": ["pid", "cmdline"], "sleeper_alive_after": false}`

### `contract:T.infra.leak-guard->svc.health.probes`
**Name**: Leak guard and free_port helper  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `svc.health.probes`  
**Verification**: test_assertion

**Signature**:
```
output: tests/helpers.py free_port() -> int (bindable 127.0.0.1 port); every test session sets HEARTH_PHOENIX_TEST_RUN and fails if a marked process survives; pytest-timeout active with timeout=300
input: svc.health.probes (Declarative + programmatic health probes) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- free_port() never returns 9876 by assumption; it binds port 0 and returns the kernel choice
- the marker is inherited by every child, including new sessions
- a session with a surviving marked process fails and the process is killed
**Side Effects**:
- sets HEARTH_PHOENIX_TEST_RUN in os.environ for the session
- kills leaked processes at session end
**Fixtures**:
- **free-port-bindable**: input `{"call": "free_port()"}` -> expected `{"type": "int", "range": [1024, 65535], "bind_127.0.0.1_succeeds": true}`
- **leaked-sleeper-fails-session**: input `{"inner_test": "subprocess.Popen(['sleep','60'], start_new_session=True) without cleanup"}` -> expected error `{"session_outcome": "failed", "report_lists": ["pid", "cmdline"], "sleeper_alive_after": false}`

### `contract:T.infra.leak-guard->svc.cli.entry-dispatcher`
**Name**: Leak guard and free_port helper  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `svc.cli.entry-dispatcher`  
**Verification**: test_assertion

**Signature**:
```
output: tests/helpers.py free_port() -> int (bindable 127.0.0.1 port); every test session sets HEARTH_PHOENIX_TEST_RUN and fails if a marked process survives; pytest-timeout active with timeout=300
input: svc.cli.entry-dispatcher (CLI entry point + root dispatcher) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- free_port() never returns 9876 by assumption; it binds port 0 and returns the kernel choice
- the marker is inherited by every child, including new sessions
- a session with a surviving marked process fails and the process is killed
**Side Effects**:
- sets HEARTH_PHOENIX_TEST_RUN in os.environ for the session
- kills leaked processes at session end
**Fixtures**:
- **free-port-bindable**: input `{"call": "free_port()"}` -> expected `{"type": "int", "range": [1024, 65535], "bind_127.0.0.1_succeeds": true}`
- **leaked-sleeper-fails-session**: input `{"inner_test": "subprocess.Popen(['sleep','60'], start_new_session=True) without cleanup"}` -> expected error `{"session_outcome": "failed", "report_lists": ["pid", "cmdline"], "sleeper_alive_after": false}`

### `contract:T.infra.leak-guard->xlate.io.registry`
**Name**: Leak guard and free_port helper  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `xlate.io.registry`  
**Verification**: test_assertion

**Signature**:
```
output: tests/helpers.py free_port() -> int (bindable 127.0.0.1 port); every test session sets HEARTH_PHOENIX_TEST_RUN and fails if a marked process survives; pytest-timeout active with timeout=300
input: xlate.io.registry (register_io_contract registry) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- free_port() never returns 9876 by assumption; it binds port 0 and returns the kernel choice
- the marker is inherited by every child, including new sessions
- a session with a surviving marked process fails and the process is killed
**Side Effects**:
- sets HEARTH_PHOENIX_TEST_RUN in os.environ for the session
- kills leaked processes at session end
**Fixtures**:
- **free-port-bindable**: input `{"call": "free_port()"}` -> expected `{"type": "int", "range": [1024, 65535], "bind_127.0.0.1_succeeds": true}`
- **leaked-sleeper-fails-session**: input `{"inner_test": "subprocess.Popen(['sleep','60'], start_new_session=True) without cleanup"}` -> expected error `{"session_outcome": "failed", "report_lists": ["pid", "cmdline"], "sleeper_alive_after": false}`

## Requires Contracts
None.

## Semantic Conventions
Authoritative interpretations; do not substitute your own. Where a convention and a contract above disagree, the contract governs, and the disagreement is a defect: report `stuck` rather than resolving it yourself.

- **env-prefix**: All environment variables use the HEARTH_PHOENIX_ prefix (no TH), matching the existing quirk. New vars this cycle: HEARTH_PHOENIX_BOOTSTRAP_FIFO, HEARTH_PHOENIX_BOOTSTRAP_STATE, HEARTH_PHOENIX_FLEET_ROOT (CLI default root).
- **timeouts**: All timeouts/intervals are float seconds. Intervals/deadlines are measured with time.monotonic(); on-disk timestamps are wall-clock epoch floats (time.time()).
- **atomic-files**: state/meta/health JSON files are always written atomically (temp file + os.rename in the same directory). Reader robustness: every reader treats a missing or unparseable file -- or a missing directory, including the fleet root itself -- as 'absent' plus a logged warning, never an exception that propagates. A corrupt hand-edited meta.json must not crash the watch loop or a status call.
- **run-dir-layout**: Per-service run dir (0700) holds: fifo (command channel), state.json (bootstrap-owned), meta.json (operator/launch-owned: group, priority, health spec, resurrection record), health.json (watch-loop-owned), owner.lock (policy-authority claim), bootstrap.log (bootstrap+daemon stdio). The fleet root additionally holds watch.lock (single-watcher claim). Every JSON file has exactly one writing component; the log is the deliberate exception, shared by bootstrap and daemon via an inherited append-mode fd.
- **code-style**: AGENTS.md (Code style) is authoritative and rides into every work order: from __future__ import annotations, PEP 604 unions, docstrings on public APIs, stdlib-only, module-level logger = logging.getLogger(__name__), relative intra-package imports.
- **platform**: Linux is the supported target (subreaper, /proc jiffies); non-Linux behavior is best-effort, unchanged from existing code.
- **errors**: Invalid arguments raise ValueError; bootstrap and fleet operational failures raise BootstrapError; contract violations raise ContractViolationError. Error messages name the offending value.
- **signals**: Graceful stop is SIGTERM, then SIGKILL after the stated grace period; a requested shutdown exits with code 0.
- **ports**: Tests never assume port 9876 is free. Use tests/helpers.py free_port() where the port must be known in advance; use port 0 where the API binds and reports it.
- **no-stray-processes**: No test, example or command leaves a process running after it finishes, including on failure; the session leak guard enforces this.

## Testing Requirements
**Test artifact path(s)**: `tests/conftest.py`, `tests/helpers.py`, `tests/integration/conftest.py (merge existing behaviour)`, `tests/test_leak_guard.py` (allocated by the planner; write your tests here).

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
**Chunk**: `T` (Test infrastructure)  
**Boundary contracts this chunk exposes**: `contract:T.infra.leak-guard->W.endpoints.core`, `contract:T.infra.leak-guard->W.signals.timeout`, `contract:T.infra.leak-guard->S.transports.parser-tolerance`, `contract:T.infra.leak-guard->S.lifecycle.spawn-kill`, `contract:T.infra.leak-guard->D.adapters.http`, `contract:T.infra.leak-guard->D.registry.admission`, `contract:T.infra.leak-guard->C.contracts.multi-method`, `contract:T.infra.leak-guard->C.capabilities.scanner`, `contract:T.infra.leak-guard->mech.bootstrap.state-generation`, `contract:T.infra.leak-guard->mech.lifecycle.lockfile`, `contract:T.infra.leak-guard->svc.fleet.launch-meta-mutex`, `contract:T.infra.leak-guard->svc.health.probes`, `contract:T.infra.leak-guard->svc.cli.entry-dispatcher`, `contract:T.infra.leak-guard->xlate.io.registry`

**Cross-chunk stubs consumed**: none (validated mode; upstream tasks are complete before this one starts).

## Environment
- Work in the git worktree at `{WORKTREE}` (the executor substitutes the path). Do not touch other checkouts, and do not push.
- Python venv: `/home/claude/venv` (package installed editable with the `dev` extra; no `.venv` is tracked). Activate it or call `/home/claude/venv/bin/python`.
- Run tests from `{WORKTREE}`: `PYTHONPATH={WORKTREE} python -m pytest <paths>`; finish with the full suite `PYTHONPATH={WORKTREE} python -m pytest`.
- Optional `pisces` (s-expression features): add `/home/claude/pisces` to `PYTHONPATH` when present (`PYTHONPATH={WORKTREE}:/home/claude/pisces`); its tests skip without it.
- New tests get ports from `tests/helpers.py` `free_port()` (or bind port 0 where the API reports the bound port); never assume port 9876.
- Tests must not leave child processes running, including on failure; the session leak guard in `tests/conftest.py` fails the run if they do (you are creating that guard in this task).
- Linux, Python 3.10+, standard library only for package code.

## How to report
**done**: a short summary of what changed; the list of files created or modified; the exact test command(s) run and their pass/fail/skip counts, for your own tests and for the full suite; any existing test you had to change, with the reason.

**stuck**: the blocker stated in one or two sentences (for example a contract that cannot be met, a convention that conflicts with a contract, an upstream artifact that does not behave as its contract says); what you tried, with the commands and their results; what decision or change would unblock you.

An independent verifier will re-run your tests and review your diff against this work order; self-graded results are labeled as such.
