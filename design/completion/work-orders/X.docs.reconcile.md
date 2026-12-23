# Work Order: X.docs.reconcile

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
This task provides no contracts (it is a sink). No replay lookup applies.

## Task
**ID**: `X.docs.reconcile`  
**Name**: Documentation describes the code as it is  
**Wave**: 15 | **Size**: L | **Chunk**: `X`

**Description**: Spec 10.2: rewrite every stale statement found by the recon and every docs row of the 16 decision log, including C3/C4 docs decisions, S7 state names, and the fleet 4.1 logging-location change; add tests/test_docs_examples.py executing runnable blocks.

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. Every docs row of spec 16 (R5, R7-R10, R12, R14, R16-R22, R26, R33, R35, R36, stale list) has a corresponding edit; a checklist in the task report maps each item to file and line.
2. Every ```python block starting with "# doctest: run" in README.md and readme-docs/*.md runs green in tests/test_docs_examples.py; other code blocks are marked illustrative.
3. PHASE2_CHECKLIST.md uses @contract(Operation.STOP); readme-docs-backup/README.md has the one-line historical header.
4. No code file is changed.

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `NOTES/recon-log-2026-12-01.md`, `design/completion/spec_v1.0.0.md`

**Artifacts you own (write only these)**:
- `AGENTS.md`
- `README.md`
- `readme-docs/API.md`
- `readme-docs/USAGE.md`
- `readme-docs/ARCHITECTURE.md`
- `PLAN.md`
- `PHASE2_CHECKLIST.md`
- `design/bootstrap-subreaper-design.md`
- `NOTES/open_questions_resolved.md`
- `NOTES/contract_integration_tests.md`
- `readme-docs-backup/README.md`
- `tests/test_docs_examples.py`

A parenthetical after a path says which part of a shared file is yours; earlier tasks on the same file have finished before you start and later ones start after you finish, so keep their parts working. Do not edit `hearthphoenix/__init__.py` (the packaging task owns the final export pass) unless it is listed above.

Read several files in one shell call (for example `cat a b c` or `sed -n` ranges), not one tool call per file.

## Specification
Verbatim from `design/completion/spec_v1.0.0.md` (normative for this cycle).

### 10.2 Documentation reconciliation

One task, run last, rewrites every stale statement found by the recon so the docs describe the code at cycle end: `AGENTS.md` (module inventory, status, env vars, CLI, principles, the logging-location change of fleet §4.1), `README.md`, `readme-docs/API.md`, `USAGE.md`, `ARCHITECTURE.md`, `PLAN.md` and `PHASE2_CHECKLIST.md` status notes (the checklist's string `@contract("stop")` example is corrected to `@contract(Operation.STOP)`), `design/bootstrap-subreaper-design.md` addendum, `NOTES/open_questions_resolved.md`, and a one-line "historical backup, not maintained" header on `readme-docs-backup/README.md`. Every docs row of §16 is covered. Every code sample in `README.md` and `readme-docs/*.md` that is marked runnable is extracted and executed by `tests/test_docs_examples.py` (blocks fenced as ```python that start with the comment `# doctest: run`); other blocks are illustrative and say so.

### 9.3 C3 Undeclared operations stay `UNKNOWN`

Decides R10. `UNKNOWN` means "not checked", which is the truth for an operation the worker did not declare and the verifier did not test. Docs, API.md and `NOTES/contract_integration_tests.md` change; code and `tests/integration/test_contract_integration.py` keep `UNKNOWN`, and that test's comment changes from "implementation behavior" to a statement of this decision.

### 9.4 C4 Docs follow code

for R9 (missing health/hotswap capability gives `UNKNOWN`), R12 (`DowngradeEngine.apply`, failure names `health_500` and `crash_during_transfer` as coded), R14 (crash loop at `>= threshold`), R19 (predicates are callables), R20 (`VerificationReport` fields as coded).

### 7.7 S7 State names follow the code

Decides R7 and R8: `cold`, `running`, `updated`, `rolling_back`, `degraded`, `unrecoverable`. Docs change, code does not.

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
| Handle stop exception type | `BootstrapError` | F0 |
| Stale docs (recon "Stale" list) | Rewritten | §10.2 |
| Cold-read findings 1 to 24 (`_cold_read_findings.md`) | F0, F1, F2, F10 to F15, S1, S9 to S11, §6.1, §6.2, D8, §12.3, §13 | §5.2, §6 to §13 |

## Provides Contracts
None.

## Requires Contracts

### `contract:C.contracts.multi-method->X.docs.reconcile`
**Provider**: `C.contracts.multi-method` (Several contract methods per operation)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/contracts.py`, `tests/test_contracts_multi.py`, `tests/integration/test_contract_integration.py (comment only)`

**Signature**:
```
output: WorkerContract.get_contract(op) -> first bound method; get_contracts(op) -> list of bound methods in MRO definition order
```
**Invariants you may rely on**:
- an operation verifies only if all its methods pass

### `contract:W.matrix.transport-e2e->X.docs.reconcile`
**Provider**: `W.matrix.transport-e2e` (Supervised hotswap commit and rollback on all five transports)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `tests/integration/test_transport_matrix.py`

**Signature**:
```
output: tests/integration/test_transport_matrix.py: commit and rollback through each of five transports
```
**Invariants you may rely on**:
- no stray process

### `contract:X.examples.all->X.docs.reconcile`
**Provider**: `X.examples.all` (Every example runs as an automated test)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `examples/standalone_worker.py`, `examples/http_worker.py`, `examples/contract_worker.py`, `examples/supervised_hotswap.py`, `examples/daemon_wrapper_example.py`, `tests/integration/test_examples.py`

**Signature**:
```
output: Every examples/*.py is exercised by tests/integration/test_examples.py and passes
```
**Invariants you may rely on**:
- examples use only documented API

### `contract:X.package.release->X.docs.reconcile`
**Provider**: `X.package.release` (Version 0.3.0, entry points, exports, sdist include, packaging test)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `pyproject.toml (project/build sections)`, `hearthphoenix/__init__.py`, `tests/integration/test_packaging.py`, `tests/test_package_surface.py`

**Signature**:
```
output: wheel and sdist build; installed package provides hearthphoenix and python -m hearthphoenix; __all__ names import
```
**Invariants you may rely on**:
- stdlib-only imports

### `contract:valid.integration.invariants->X.docs.reconcile`
**Provider**: `valid.integration.invariants` (Exactly-one-worker + generation-supersession suite)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `tests/integration/test_invariants.py`

**Signature**:
```
output: tests/integration/test_invariants.py proves single restart authority, generation monotonicity and no survivors across the stack
```
**Invariants you may rely on**:
- generation never decreases

### `contract:valid.selfrestart.e2e->X.docs.reconcile`
**Provider**: `valid.selfrestart.e2e` (Self-restart e2e integration test)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `tests/integration/test_self_restart_e2e.py`

**Signature**:
```
output: tests/integration/test_self_restart_e2e.py proves the self-restart flow through a real bootstrap
```
**Invariants you may rely on**:
- no stray process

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
**Test artifact path(s)**: `tests/test_docs_examples.py` (allocated by the planner; write your tests here).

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
