# Work Order: X.examples.all

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `0db6d5e47fc66bad` for `contract:X.examples.all->X.docs.reconcile`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `X.examples.all`  
**Name**: Every example runs as an automated test  
**Wave**: 6 | **Size**: M | **Chunk**: `X`

**Description**: Fix every script in examples/ to use only documented existing API and make tests/integration/test_examples.py exercise each one per spec 10.1, including the fleet self_restart_daemon.py example.

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. standalone_worker, http_worker, contract_worker pass a matching parent-side health check within 10 s and exit 0 within 5 s of SIGTERM.
2. supervised_hotswap.py exits 0 within 60 s and its output shows one commit and one rollback; daemon_wrapper_example.py exits 0 within 60 s, reads status as a dict and uses enum directions.
3. self_restart_daemon.py is exercised (starts under a bootstrap, self-restarts, is stopped cleanly).
4. No example uses HealthResult details/latency or other undocumented API; the leak guard finds nothing.

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `examples/*.py`, `examples/self_restart_daemon.py (read only; owned by valid.selfrestart.example)`

**Artifacts you own (write only these)**:
- `examples/standalone_worker.py`
- `examples/http_worker.py`
- `examples/contract_worker.py`
- `examples/supervised_hotswap.py`
- `examples/daemon_wrapper_example.py`
- `tests/integration/test_examples.py`

A parenthetical after a path says which part of a shared file is yours; earlier tasks on the same file have finished before you start and later ones start after you finish, so keep their parts working. Do not edit `hearthphoenix/__init__.py` (the packaging task owns the final export pass) unless it is listed above.

Read several files in one shell call (for example `cat a b c` or `sed -n` ranges), not one tool call per file.

## Specification
Verbatim from `design/completion/spec_v1.0.0.md` (normative for this cycle).

### 10.1 Examples

Every file in `examples/` is exercised by `tests/integration/test_examples.py`:
- Worker examples meant to run forever (`standalone_worker.py`, `http_worker.py`, `contract_worker.py`) are launched as subprocesses with an explicit transport environment, must pass a health check through the matching parent-side transport within 10 s, and must exit with code 0 within 5 s of SIGTERM.
- Self-contained demos (`supervised_hotswap.py`, `daemon_wrapper_example.py`) must exit 0 within 60 s with no stray process. `supervised_hotswap.py` must show a committed healthy update and a rolled-back unhealthy update. `daemon_wrapper_example.py` reads status as a dict (fixes R34) and uses enum directions.
- `examples/self_restart_daemon.py` is added per fleet spec §4.8.
- Examples use only documented, existing API (fixes R17: `HealthResult(status, message)`, no `details`/`latency`).

## Provides Contracts

### `contract:X.examples.all->X.docs.reconcile`
**Name**: Examples run as tests  
**Type**: behavioral | **Scope**: internal | **Maturity**: provisional | **Consumer**: `X.docs.reconcile`  
**Verification**: test_assertion

**Signature**:
```
output: Every examples/*.py is exercised by tests/integration/test_examples.py and passes
input: X.docs.reconcile (Documentation describes the code as it is) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- examples use only documented API
**Side Effects**:
- none
**Fixtures**:
- **hotswap-demo**: input `{"run": "python examples/supervised_hotswap.py"}` -> expected `{"exit_code": 0, "output_shows": ["commit", "rollback"]}`
- **worker-sigterm**: input `{"run": "examples/http_worker.py", "then": "SIGTERM"}` -> expected error `{"exit_code": 0, "within_s": 5, "error_kind": "timeout fails the test"}`

## Requires Contracts

### `contract:W.app.lifecycle->X.examples.all`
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

### `contract:S.supervisor.recovery->X.examples.all`
**Provider**: `S.supervisor.recovery` (Interrupted-update recovery, atomic directory replacement, superseded incarnations)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/supervisor.py (recovery and monitor loop)`, `hearthphoenix/snapshot.py (directory replacement, if needed)`, `tests/test_supervisor_recovery.py`

**Signature**:
```
output: update.intent marker written before the old worker stops and removed on every exit path; start() with a marker restores safe after lifecycle.reset(); monitor treats proc.superseded as rebind, not crash
```
**Invariants you may rely on**:
- the safe version is what runs after a crash mid-update
- a superseded incarnation never counts toward crash loop

### `contract:D.wrapper.lifecycle-health->X.examples.all`
**Provider**: `D.wrapper.lifecycle-health` (DaemonWrapper default lifecycle, backend-health state, pipe backend binding)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/wrappers/daemon_wrapper.py`, `tests/test_daemon_wrapper.py (existing; update)`, `tests/integration/test_daemon_wrapper_integration.py (existing; update)`, `tests/integration/test_daemon_wrapper_e2e.py`

**Signature**:
```
output: DaemonWrapper(manage_daemon=True, health_interval=5.0, unhealthy_threshold=3, ...) starts its daemon via WorkerLifecycle by default; state running/degraded follows backend health; status() includes consecutive_health_failures
```
**Invariants you may rely on**:
- unrecoverable is never left automatically
- manage_daemon=False starts and kills nothing

### `contract:valid.selfrestart.example->X.examples.all`
**Provider**: `valid.selfrestart.example` (Self-restart example daemon)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `examples/self_restart_daemon.py`, `tests/test_self_restart_example.py`

**Signature**:
```
output: examples/self_restart_daemon.py runs under a bootstrap and restarts itself through a CAS-guarded FIFO restart
```
**Invariants you may rely on**:
- generation increases by exactly 1 per self-restart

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
**Test artifact path(s)**: `tests/integration/test_examples.py` (allocated by the planner; write your tests here).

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
