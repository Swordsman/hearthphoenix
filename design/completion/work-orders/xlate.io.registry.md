# Work Order: xlate.io.registry

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `cee436c4523d8923` for `contract:xlate.io.registry->xlate.io.enforcement`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `xlate.io.registry`  
**Name**: register_io_contract registry  
**Wave**: 2 | **Size**: S | **Chunk**: `io-contracts`

**Description**: Implement register_io_contract(adapter:str, direction:'inbound'|'outbound', predicate, name=None) in the wrappers/translation layer, storing (adapter, direction) -> ordered predicate list. Predicate is (message:dict) -> bool (False or raise = violation); plain Python callables through existing DbC (no new DSL). MULTIPLE predicates per (adapter, direction) are allowed; ALL must pass; they run in REGISTRATION ORDER. Re-registering an existing (adapter, direction, name) REPLACES that predicate (name-keyed). Registry scoping (global vs per-translator-instance) MIRRORS whatever scoping register_sexpr_transform already uses -- same pattern, confirmed during enumeration of the translate() hook point. Unit tests: registration + registration-order lookup; multiple predicates all-must-pass; name-keyed replacement; name defaulting; scoping matches register_sexpr_transform.

This task is reused from the earlier fleet-integration plan (same id). Its original description and acceptance criteria are kept; the amendments in the Specification section below were added for this cycle and win wherever they conflict with older wording (for example the old state schema without `backoff`, or FIFO `stop` exiting the bootstrap).

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. multiple predicates per (adapter, direction), all must pass, run in registration order (direct test)
2. re-registering (adapter, direction, name) replaces that predicate (name-keyed, direct test)
3. predicate signature (message:dict)->bool; False or raise = violation; name defaults sensibly when None
4. registry scoping mirrors register_sexpr_transform (confirmed during hook-point enumeration)

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `hearthphoenix/wrappers/sexpr_transform.py`

**Artifacts you own (write only these)**:
- `hearthphoenix/wrappers/io_contracts.py (registry)`
- `tests/test_io_contract_registry.py`

A parenthetical after a path says which part of a shared file is yours; earlier tasks on the same file have finished before you start and later ones start after you finish, so keep their parts working. Do not edit `hearthphoenix/__init__.py` (the packaging task owns the final export pass) unless it is listed above.

Read several files in one shell call (for example `cat a b c` or `sed -n` ranges), not one tool call per file.

## Specification
Verbatim from `design/completion/spec_v1.0.0.md` (normative for this cycle).

### 5.1 Scope

Everything in the fleet spec §§2 to 4.9, its testing strategy §5 (15 numbered scenarios plus the blanket rule), its conventions §6, and its out-of-scope list §7, as amended by §5.2.

### Fleet spec excerpts
Verbatim from `design/fleet-integration-cycle-design.md` (normative except where the spec_v1.0.0 5.2 amendments above change it; the amendments win).

##### 4.7 Adaptive-translation per-adapter I/O contracts (stage-3 validation half)

- **Predicate language decision (closes handoff open question 1): plain Python callables** through
  the existing DbC machinery. No new predicate DSL. S-expr-defined predicates remain future
  pisces-optional work (stage-4 territory).
- Public API (in the wrappers/translation layer, exact hook point enumerated from
  `MessageTranslator.translate()` where `register_sexpr_transform` already integrates):
  - `register_io_contract(adapter: str, direction: "inbound"|"outbound", predicate, name=None)` —
    predicate is `(message: dict) -> bool` (False or raise = violation). Multiple predicates per
    (adapter, direction) are allowed; all must pass; they run in registration order.
    Re-registering an existing (adapter, direction, name) replaces that predicate. Registry
    scoping (global vs per-translator-instance) mirrors whatever scoping
    `register_sexpr_transform` already uses — same pattern, confirmed during enumeration of the
    `translate()` hook point.
  - Enforcement: inbound contracts run before transforms, outbound after transforms, inside
    `translate()`. Violations raise the existing contract-violation error type with adapter name,
    direction, predicate name, and the offending message summary.
  - Honors `HEARTH_PHOENIX_CONTRACTS=off` (global kill switch, consistent with existing DbC).
- The `lift-http-path-to-action` / `coerce-types` stdlib entries stay **deferred** until a real
  protocol pair needs them (per handoff author's own guidance); stage 4 (suggestion engine)
  remains out of scope.

## Provides Contracts

### `contract:xlate.io.registry->xlate.io.enforcement`
**Name**: Enforcement consumes registered contracts  
**Type**: interface | **Scope**: internal | **Maturity**: provisional | **Consumer**: `xlate.io.enforcement`  
**Verification**: test_assertion

**Signature**:
```
output: register_io_contract(adapter, direction, predicate, name=None) stores (adapter,direction) -> ordered [predicates]; name-keyed replacement; scoping mirrors register_sexpr_transform
input: translate() looks up and runs ALL inbound predicates (in registration order) before transforms, ALL outbound after; all must pass
```
**Invariants**:
- predicate is (message:dict)->bool; False or raise = violation
- multiple predicates per (adapter,direction) all must pass, in registration order
- re-registering (adapter,direction,name) replaces that predicate
- HEARTH_PHOENIX_CONTRACTS=off skips all enforcement
**Side Effects**:
- none (registration is process-local state)
**Fixtures**:
- **two-predicates** (auto-generated): input `{"register": ["p1", "p2"], "lookup": ["http", "inbound"]}` -> expected `{"predicates": ["p1", "p2"]}`
- **bad-direction** (auto-generated): input `{"direction": "sideways"}` -> expected error `{"raises": "ValueError"}`

## Requires Contracts

### `contract:T.infra.leak-guard->xlate.io.registry`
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
- **errors**: Invalid arguments raise ValueError; bootstrap and fleet operational failures raise BootstrapError; contract violations raise ContractViolationError. Error messages name the offending value.
- **signals**: Graceful stop is SIGTERM, then SIGKILL after the stated grace period; a requested shutdown exits with code 0.
- **ports**: Tests never assume port 9876 is free. Use tests/helpers.py free_port() where the port must be known in advance; use port 0 where the API binds and reports it.
- **no-stray-processes**: No test, example or command leaves a process running after it finishes, including on failure; the session leak guard enforces this.

## Testing Requirements
**Test artifact path(s)**: `tests/test_io_contract_registry.py` (allocated by the planner; write your tests here).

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
**Chunk**: `io-contracts` (F: I/O contracts)  
**Boundary contracts this chunk exposes**: `contract:xlate.io.enforcement->X.package.release`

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
