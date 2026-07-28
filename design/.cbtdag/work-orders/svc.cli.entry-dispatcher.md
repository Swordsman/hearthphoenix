# Work Order: `svc.cli.entry-dispatcher`

> Generated from `fleet-integration-cycle` dag.json (spec commit `272ff8d`). This file is the complete brief. You do not need the DAG, the design spec, or any other task.

## Task
**ID**: `svc.cli.entry-dispatcher`
**Name**: CLI entry point + root dispatcher
**Wave**: 1 | **Size**: S

Create cli.py main(argv) argparse root and __main__.py (python -m hearthphoenix equivalent). Add [project.scripts] hearthphoenix = 'hearthphoenix.cli:main' to pyproject.toml plus a minor version bump. --root defaults to $HEARTH_PHOENIX_FLEET_ROOT when set; explicit flag wins; neither present -> usage error for fleet/herd subcommands. Exit codes: 0 success, 1 operational failure, 2 usage error. Unit tests: entry point resolves; --root resolution precedence; exit-code mapping.

**Scope note**: argparse skeleton + packaging + tests

## Acceptance Criteria
- console_scripts entry point + python -m hearthphoenix both work
- minor version bump present
- --root: explicit > env > usage error for fleet/herd
- exit codes 0/1/2 mapped

## Mode
`validated` -- contracts are statically validated, not stub-enforced. Nobody generates a stub for you: implement against the signatures below, and expect integration verification (not a stub harness) to catch a boundary mismatch. Honor the signatures exactly.

## Inputs
- spec 4.6 entry point + root default + exit codes
- pyproject.toml

## Expected Outputs
- cli entry point + dispatcher skeleton

**Artifacts you own (write only these)**:
- hearthphoenix/cli.py (dispatcher)
- hearthphoenix/__main__.py
- pyproject.toml
- tests/test_cli_entry.py

## Provides Contracts
These are what your work must satisfy. Downstream tasks are being built in parallel against exactly these signatures.

### `contract:svc.cli.entry-dispatcher->svc.cli.subcommands-fleet`
**Name**: Dispatcher routes fleet subcommands
**Type**: interface
**Scope**: internal | **Maturity**: provisional
**Consumer**: `svc.cli.subcommands-fleet`
**Contract hash**: `1a930aa4eb63c6af`
**Verification**: test_assertion

**Signature**:
```
output: main(argv) argparse root with --root default from HEARTH_PHOENIX_FLEET_ROOT; exit codes 0/1/2
input: fleet/bootstrap subcommand group registered under the root parser
```

**Invariants**:
- explicit --root wins over env; neither present -> usage error (exit 2) for fleet/herd

**Side Effects**:
- none

**Fixtures**:
_No fixtures on this contract (internal/provisional). Derive your own cases from the invariants above and the acceptance criteria._

**Notes**: Internal to cli chunk.

### `contract:svc.cli.entry-dispatcher->svc.cli.subcommands-mcp-herd`
**Name**: Dispatcher routes mcp/herd subcommands
**Type**: interface
**Scope**: internal | **Maturity**: provisional
**Consumer**: `svc.cli.subcommands-mcp-herd`
**Contract hash**: `5c6c693e6b6f06ea`
**Verification**: test_assertion

**Signature**:
```
output: main(argv) argparse root
input: mcp MODULE:CLASS and herd --root subcommands registered
```

**Invariants**:
- herd requires a resolvable --root

**Side Effects**:
- none

**Fixtures**:
_No fixtures on this contract (internal/provisional). Derive your own cases from the invariants above and the acceptance criteria._

**Notes**: Internal to cli chunk.

## Requires Contracts
Interfaces you consume. Do not redesign them; do not implement them.

_This task has no upstream dependencies._

## Semantic Conventions
Authoritative interpretations for this project. Do not guess or substitute your own -- a component can be individually correct and still be mutually anti-symmetric with its neighbours if it invents a convention.

- **env-prefix**: All environment variables use the HEARTH_PHOENIX_ prefix (no TH), matching the existing quirk. New vars this cycle: HEARTH_PHOENIX_BOOTSTRAP_FIFO, HEARTH_PHOENIX_BOOTSTRAP_STATE, HEARTH_PHOENIX_FLEET_ROOT (CLI default root).
- **timeouts**: All timeouts/intervals are float seconds. Intervals/deadlines are measured with time.monotonic(); on-disk timestamps are wall-clock epoch floats (time.time()).
- **priority**: priority is int, default 0. Shutdown order is ascending (0 stops first); higher priority = more foundational = stops last. Start order (future) would be the reverse. Group is a label only -- it filters and reports; it never affects ordering this cycle (priority does).
- **atomic-files**: state/meta/health JSON files are always written atomically (temp file + os.rename in the same directory). Reader robustness: every reader treats a missing or unparseable file -- or a missing directory, including the fleet root itself -- as 'absent' plus a logged warning, never an exception that propagates. A corrupt hand-edited meta.json must not crash the watch loop or a status call.
- **run-dir-layout**: Per-service run dir (0700) holds: fifo (command channel), state.json (bootstrap-owned), meta.json (operator/launch-owned: group, priority, health spec, resurrection record), health.json (watch-loop-owned), owner.lock (policy-authority claim), bootstrap.log (bootstrap+daemon stdio). The fleet root additionally holds watch.lock (single-watcher claim). Every JSON file has exactly one writing component; the log is the deliberate exception, shared by bootstrap and daemon via an inherited append-mode fd.
- **code-style**: AGENTS.md (Code style) is authoritative and rides into every work order: from __future__ import annotations, PEP 604 unions, docstrings on public APIs, stdlib-only, module-level logger = logging.getLogger(__name__), relative intra-package imports.
- **platform**: Linux is the supported target (subreaper, /proc jiffies); non-Linux behavior is best-effort, unchanged from existing code.

## Testing Requirements
Tests are part of this task, not a follow-up. The task is not done until its tests pass.

- Include every fixture above in the test suite -- they are the floor, not the ceiling.
- Beyond fixtures, write unit tests for internal correctness: state transitions, side effects, and semantic alignment with the conventions.
- Prefer tests that set up a realistic condition with exactly one provably correct outcome, so any deviation registers as a failure. Avoid tests that check only whether one specific thing went wrong one specific way.
- Run the suite with `python3 -m pytest` (the checked-in `.venv` has no pytest installed).
- `pisces` is an OPTIONAL dependency, installed editable from a sibling checkout at `../pisces`. Its git checkout state is therefore runtime state: a stale sibling produces ImportErrors that read like code bugs. If an optional-dependency import fails, verify the dependency's checkout is current (`git fetch && git status`) before concluding the calling code is wrong.

## Write Safety
You are modifying files that already exist and have working tests against them:
- pyproject.toml

- Write to a temp path, then rename over the original, then clean up. An interrupted write must never leave the original truncated.
- If write+swap fits in one tool call in your environment, always do it that way. If it needs separate calls, weigh the doubled token cost against your remaining budget.
- Do not reformat, reorder, or 'tidy' code you were not asked to change: another worker may be editing an adjacent region this wave.
- **Touch only the artifacts listed above.** Other tasks in this wave own other files in this repo.

## Chunk Context
**Chunk**: `cli` -- Unified CLI (cli.py + __main__.py)
**Readiness gate**: boundary contracts frozen; entry-dispatcher precedes subcommands internally

**Boundary contracts this chunk exposes to the rest of the build**:
- contract:svc.herd.server->svc.cli.subcommands-mcp-herd
- contract:svc.fleet.launch-meta-mutex->svc.cli.subcommands-fleet
- contract:svc.fleet.status-views->svc.cli.subcommands-fleet
- contract:svc.fleet.shutdown-health-agg->svc.cli.subcommands-fleet
- contract:svc.health.core->svc.cli.subcommands-fleet
- contract:svc.cli.subcommands-fleet->docs.reconcile.all

A chunk-internal failure stays inside the chunk. A boundary-contract failure propagates to every consumer, so boundary signatures are the part to be most literal about.

## Reporting
When finished, write your completion report to `.cbtdag/work-orders/svc.cli.entry-dispatcher.result.md` containing:

- `STATUS: done` or `STATUS: stuck`
- What you built, file by file
- Test results (the actual pytest summary line)
- Anything in the contract that was ambiguous, contradictory, or unimplementable as written. This is high-value signal -- a contract fault is more likely than a worker fault, and saying so is not a failure report.

If you get stuck, say so early with the specific blocker. Do not invent an API to get unstuck: if a dependency does not expose what you need, report that instead. A reported blocker costs one message; a fabricated API that type-checks and passes its own tests can cost an entire subsystem.
