# Work Order: X.package.release

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `085610a752848b1c` for `contract:X.package.release->X.docs.reconcile`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `X.package.release`  
**Name**: Version 0.3.0, entry points, exports, sdist include, packaging test  
**Wave**: 14 | **Size**: M | **Chunk**: `X`

**Description**: Spec section 11 packaging, plus the final hearthphoenix/__init__.py export pass (fleet 4.9a names plus WorkerEndpoint and endpoint_from_env).

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. Version is 0.3.0 in pyproject and hearthphoenix.__version__.
2. [project.scripts] hearthphoenix = "hearthphoenix.cli:main" is present (keep the dispatcher task's entry); sdist include list is exactly as 11 states.
3. test_package_surface asserts every new public name is in __all__ and importable.
4. test_packaging (slow) builds wheel and sdist, installs the wheel into a fresh venv, runs hearthphoenix --help and python -m hearthphoenix --help, imports every __all__ name; skips with a stated reason when isolated builds are blocked by the network.
5. Installed package imports only the standard library (pisces optional, lazy).

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `pyproject.toml`, `hearthphoenix/__init__.py`, `hearthphoenix/cli.py`, `hearthphoenix/__main__.py`

**Artifacts you own (write only these)**:
- `pyproject.toml (project/build sections)`
- `hearthphoenix/__init__.py`
- `tests/integration/test_packaging.py`
- `tests/test_package_surface.py`

A parenthetical after a path says which part of a shared file is yours; earlier tasks on the same file have finished before you start and later ones start after you finish, so keep their parts working. Do not edit `hearthphoenix/__init__.py` (the packaging task owns the final export pass) unless it is listed above.

Read several files in one shell call (for example `cat a b c` or `sed -n` ranges), not one tool call per file.

## Specification
Verbatim from `design/completion/spec_v1.0.0.md` (normative for this cycle).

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

### `contract:X.package.release->X.docs.reconcile`
**Name**: Installable 0.3.0 package  
**Type**: behavioral | **Scope**: internal | **Maturity**: provisional | **Consumer**: `X.docs.reconcile`  
**Verification**: test_assertion

**Signature**:
```
output: wheel and sdist build; installed package provides hearthphoenix and python -m hearthphoenix; __all__ names import
input: X.docs.reconcile (Documentation describes the code as it is) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- stdlib-only imports
**Side Effects**:
- none
**Fixtures**:
- **help-runs**: input `{"run": "hearthphoenix --help (fresh venv)"}` -> expected `{"exit_code": 0}`
- **missing-export**: input `{"name": "WorkerEndpoint not in __all__"}` -> expected error `{"test_package_surface": "fails"}`

## Requires Contracts

### `contract:svc.cli.subcommands-mcp-herd->X.package.release`
**Provider**: `svc.cli.subcommands-mcp-herd` (CLI mcp + herd subcommands)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/cli.py (mcp/herd)`, `tests/integration/test_herd_handshake.py`

**Signature**:
```
output: hearthphoenix mcp MODULE:CLASS and hearthphoenix herd serve MCP over stdio (initialize handshake answered)
```
**Invariants you may rely on**:
- stdout carries only protocol frames

### `contract:svc.health.policy->X.package.release`
**Provider**: `svc.health.policy` (Health restart/degraded/authority policy + bootstrap-death resurrection)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/fleet_health.py (policy)`, `tests/test_fleet_health_policy.py`, `tests/test_fleet_health_slow.py`, `tests/integration/test_bootstrap_resurrection.py`

**Signature**:
```
output: FleetHealthLoop restarts unhealthy auto services with grace and crash-loop protection, resurrects dead bootstraps from meta.json, and follows F14 for bootstrap backoff
```
**Invariants you may rely on**:
- restarts are CAS-guarded by generation
- degraded re-arms only on an observed generation change

### `contract:mech.lifecycle.adoption->X.package.release`
**Provider**: `mech.lifecycle.adoption` (BootstrapLifecycle adoption protocol)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/bootstrap_lifecycle.py (adoption)`, `tests/test_bootstrap_lifecycle.py`

**Signature**:
```
output: Supervisor(..., lifecycle=BootstrapLifecycle(run_dir)) usable; adoption attach/spawn/relaunch paths observable
```
**Invariants you may rely on**:
- worker-dies: bootstrap records held-dead; Supervisor observes via proxy; respawn via FIFO spawn
- supervisor-dies: worker pid unchanged across supervisor restart (zero downtime, attach path)
- both-die: adoption finds held-dead, cold-starts per policy
- bootstrap-dies: lifecycle relaunches bootstrap after group-killing the orphaned worker via pgid; treated as worker crash

### `contract:xlate.io.enforcement->X.package.release`
**Provider**: `xlate.io.enforcement` (I/O contract enforcement in translate())  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/wrappers/io_contracts.py (enforcement)`, `hearthphoenix/wrappers/translation_engine.py (translate hook)`, `tests/test_io_contract_enforcement.py`

**Signature**:
```
output: I/O contracts use plain Python callables through existing DbC (handoff open question 1 closed); S-expr predicates deferred
```
**Invariants you may rely on**:
- documented predicate language matches the implementation (plain callables, no new DSL)

### `contract:W.app.lifecycle->X.package.release`
**Provider**: `W.app.lifecycle` (WorkerApp serves health and exits on signals)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/worker/app.py`, `hearthphoenix/worker/__init__.py`, `tests/test_worker_app.py (existing; extend)`, `tests/integration/test_worker_app_signals.py`

**Signature**:
```
output: A WorkerApp script started with a transport environment answers that transport healthy while its health function says healthy and exits 0 within 5 s of SIGTERM or SIGINT, running its shutdown function once
```
**Invariants you may rely on**:
- health is UNHEALTHY "stopping" once shutdown begins
- remote shutdown takes the SIGTERM path
- exit code 0 for requested shutdown, 1 for an Exception from the run function

### `contract:svc.herd.server->X.package.release`
**Provider**: `svc.herd.server` (Herd serve adapter (McpWorkerServer over FleetManager))  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/herd.py`, `tests/test_herd_server.py`

**Signature**:
```
output: serve entry: McpWorkerServer(FleetManager(root)).serve() on stdio (blocking)
```
**Invariants you may rely on**:
- herd requires a resolvable root (explicit --root or HEARTH_PHOENIX_FLEET_ROOT), else usage error (exit 2)
- serve speaks the MCP stdio handshake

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
**Test artifact path(s)**: `tests/integration/test_packaging.py`, `tests/test_package_surface.py` (allocated by the planner; write your tests here).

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
**Chunk**: `X` (Examples, packaging, docs)  
**Boundary contracts this chunk exposes**: none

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
