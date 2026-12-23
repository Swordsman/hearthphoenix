# Work Order: C.contracts.multi-method

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `184af83bdf4a9679` for `contract:C.contracts.multi-method->X.docs.reconcile`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `C.contracts.multi-method`  
**Name**: Several contract methods per operation  
**Wave**: 3 | **Size**: S | **Chunk**: `C`

**Description**: Spec C1 in contracts.py, and the C3 comment change in tests/integration/test_contract_integration.py.

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. _contracts is dict[Operation, list[Callable]] filled base-to-subclass in definition order; an overriding method replaces the inherited one in place (direct MRO test).
2. get_contract(op) returns the first bound method; get_contracts(op) returns all; discovery reports each operation once.
3. An operation verifies only if every registered method passes (one failing method makes it fail).
4. UNKNOWN for undeclared operations is unchanged; the integration test comment states the C3 decision.

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `hearthphoenix/contracts.py`

**Artifacts you own (write only these)**:
- `hearthphoenix/contracts.py`
- `tests/test_contracts_multi.py`
- `tests/integration/test_contract_integration.py (comment only)`

A parenthetical after a path says which part of a shared file is yours; earlier tasks on the same file have finished before you start and later ones start after you finish, so keep their parts working. Do not edit `hearthphoenix/__init__.py` (the packaging task owns the final export pass) unless it is listed above.

Read several files in one shell call (for example `cat a b c` or `sed -n` ranges), not one tool call per file.

## Specification
Verbatim from `design/completion/spec_v1.0.0.md` (normative for this cycle).

### 9.1 C1 Several methods per operation

Fixes R11. `WorkerContract._contracts` becomes `dict[Operation, list[Callable]]`, filled in definition order by walking the class MRO from base to subclass and each class's `__dict__` in order (a subclass method with the same name replaces the inherited one in place). `get_contract(op)` returns the first bound method (unchanged signature); new `get_contracts(op) -> list[Callable]` returns all bound methods. Discovery reports each operation label once. An operation is verified only if every registered method passes its existing per-method verification.

### 9.3 C3 Undeclared operations stay `UNKNOWN`

Decides R10. `UNKNOWN` means "not checked", which is the truth for an operation the worker did not declare and the verifier did not test. Docs, API.md and `NOTES/contract_integration_tests.md` change; code and `tests/integration/test_contract_integration.py` keep `UNKNOWN`, and that test's comment changes from "implementation behavior" to a statement of this decision.

## Provides Contracts

### `contract:C.contracts.multi-method->X.docs.reconcile`
**Name**: Multiple contract methods per operation  
**Type**: interface | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `X.docs.reconcile`  
**Verification**: test_assertion

**Signature**:
```
output: WorkerContract.get_contract(op) -> first bound method; get_contracts(op) -> list of bound methods in MRO definition order
input: X.docs.reconcile (Documentation describes the code as it is) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- an operation verifies only if all its methods pass
**Side Effects**:
- none
**Fixtures**:
- **two-methods**: input `{"class": "two @contract(Operation.STOP) methods"}` -> expected `{"get_contracts_len": 2}`
- **one-fails**: input `{"methods": ["passes", "fails"]}` -> expected error `{"operation_verified": false, "error_kind": "verification failure, not exception"}`

## Requires Contracts

### `contract:T.infra.leak-guard->C.contracts.multi-method`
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

### `contract:C.capabilities.scanner->C.contracts.multi-method`
**Provider**: `C.capabilities.scanner` (Capability scanner handles async defs and serialize names)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/capabilities.py`, `tests/test_capabilities_scanner.py`

**Signature**:
```
output: capability scan of async def methods equals scan of sync defs; serialize/deserialize detected as STATE_SERIALIZATION
```
**Invariants you may rely on**:
- no capability lost for async code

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
**Test artifact path(s)**: `tests/test_contracts_multi.py`, `tests/integration/test_contract_integration.py (comment only)` (allocated by the planner; write your tests here).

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
**Chunk**: `C` (Contracts and capabilities)  
**Boundary contracts this chunk exposes**: `contract:C.contracts.multi-method->X.docs.reconcile`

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
