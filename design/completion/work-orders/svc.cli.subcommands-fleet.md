# Work Order: svc.cli.subcommands-fleet

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `7bf5affe8971d4a7` for `contract:svc.cli.subcommands-fleet->svc.cli.subcommands-mcp-herd`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `svc.cli.subcommands-fleet`  
**Name**: CLI fleet + bootstrap subcommands  
**Wave**: 11 | **Size**: M | **Chunk**: `cli`

**Description**: Wire the fleet subcommand surface (delegating to FleetManager + FleetHealthLoop): fleet launch --group --priority --respawn --health-json (and --env); new subcommands shutdown, status-running|status-stopped|status-error|status-degraded, watch [--interval N] -> FleetHealthLoop foreground. hearthphoenix bootstrap <name> --root DIR [--respawn M] -- CMD as sugar for fleet launch (the design's bootstrap <service> spelling). RAW-VS-SUGAR DISAMBIGUATION: presence of --fifo/--state selects RAW mode (delegates to bootstrap.main); otherwise the fleet sugar applies and <name> + a root (flag or $HEARTH_PHOENIX_FLEET_ROOT) are required. Integration smoke tests (spec 5.9): fleet launch/status/watch subprocess-driven, AND assert the generated MCP tool schemas for new/changed FleetManager signatures (list/dict params, filter methods).

This task is reused from the earlier fleet-integration plan (same id). Its original description and acceptance criteria are kept; the amendments in the Specification section below were added for this cycle and win wherever they conflict with older wording (for example the old state schema without `backoff`, or FIFO `stop` exiting the bootstrap).

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. fleet launch flags (incl. --env) flow into FleetManager.launch + meta.json
2. shutdown/status-*/watch subcommands work end-to-end
3. raw-vs-sugar disambiguation: --fifo/--state -> raw (bootstrap.main); else fleet sugar requiring <name> + root (direct test)
4. CLI smoke (launch/status/watch) passes and asserts generated MCP tool schemas for new/changed FleetManager signatures (spec 5.9)

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `hearthphoenix/fleet.py`, `hearthphoenix/bootstrap.py`

**Artifacts you own (write only these)**:
- `hearthphoenix/cli.py (fleet subcommands)`
- `tests/integration/test_cli_smoke.py`

A parenthetical after a path says which part of a shared file is yours; earlier tasks on the same file have finished before you start and later ones start after you finish, so keep their parts working. Do not edit `hearthphoenix/__init__.py` (the packaging task owns the final export pass) unless it is listed above.

Read several files in one shell call (for example `cat a b c` or `sed -n` ranges), not one tool call per file.

## Specification
Verbatim from `design/completion/spec_v1.0.0.md` (normative for this cycle).

### 5.1 Scope

Everything in the fleet spec §§2 to 4.9, its testing strategy §5 (15 numbered scenarios plus the blanket rule), its conventions §6, and its out-of-scope list §7, as amended by §5.2.

### Fleet spec excerpts
Verbatim from `design/fleet-integration-cycle-design.md` (normative except where the spec_v1.0.0 5.2 amendments above change it; the amendments win).

##### 4.6 Unified CLI (new `hearthphoenix/cli.py`, `hearthphoenix/__main__.py`)

- `pyproject.toml` gains `[project.scripts] hearthphoenix = "hearthphoenix.cli:main"`;
  `__main__.py` makes `python -m hearthphoenix` equivalent.
- Thin argparse dispatcher; zero new logic, delegates to existing `main()`s:
  - `hearthphoenix fleet ...` → `fleet.main` (extended with `launch --group --priority --respawn
    --health-json`, plus new subcommands `shutdown`, `status-running|stopped|error|degraded`,
    and `watch [--interval N]` → `FleetHealthLoop`).
  - `hearthphoenix bootstrap <name> --root DIR [--respawn M] -- CMD...` → sugar for
    `fleet launch` (realizes the design doc's `hearthphoenix bootstrap <service>` spelling); raw
    mode (`--fifo/--state -- CMD`) still available and delegates to `bootstrap.main`.
    Disambiguation rule: presence of `--fifo`/`--state` selects raw mode; otherwise the fleet
    sugar applies and `<name>` + a root (flag or env) are required.
  - `hearthphoenix mcp MODULE:CLASS` → `mcp_server.main`.
  - `hearthphoenix herd --root DIR` → `McpWorkerServer(FleetManager(root)).serve()` on stdio —
    the herd manager becomes launchable as a real MCP server.
- Exit codes: 0 success, 1 operational failure, 2 usage error (argparse default).
- `--root` defaults to `$HEARTH_PHOENIX_FLEET_ROOT` when set; explicit flag wins; neither present →
  usage error for fleet/herd subcommands.
- `pyproject.toml` project version gets a **minor** bump alongside the new entry point.
- **Deployment note:** `fleet watch` and `herd` are themselves long-running processes; the
  supported deployment is running each as an auto-mode fleet service (the herd-manager recursion
  already envisioned in `design/mcp-transport-and-herd-manager.md`).

## Provides Contracts

### `contract:svc.cli.subcommands-fleet->svc.cli.subcommands-mcp-herd`
**Name**: Docs describe the unified CLI  
**Type**: behavioral | **Scope**: internal | **Maturity**: provisional | **Consumer**: `svc.cli.subcommands-mcp-herd`  
**Verification**: human_review

**Signature**:
```
output: hearthphoenix CLI surface (fleet/bootstrap/mcp/herd subcommands, entry point, env-var default root)
input: svc.cli.subcommands-mcp-herd (CLI mcp + herd subcommands) consumes this output
```
**Invariants**:
- documented subcommands/flags match the shipped argparse
- HEARTH_PHOENIX_FLEET_ROOT documented
**Side Effects**:
- none
**Fixtures**:
- **cli-documented** (auto-generated): input `{"doc_section": "AGENTS.md CLI"}` -> expected `{"subcommands_listed": ["fleet", "bootstrap", "mcp", "herd"], "matches_shipped": true}`
- **missing-envvar-doc** (auto-generated): input `{"doc_section": "AGENTS.md env vars", "omits": "HEARTH_PHOENIX_FLEET_ROOT"}` -> expected error `{"type": "doc-incomplete", "reason": "new env vars must be documented (spec 4.9, 6)"}`

## Requires Contracts

### `contract:svc.cli.entry-dispatcher->svc.cli.subcommands-fleet`
**Provider**: `svc.cli.entry-dispatcher` (CLI entry point + root dispatcher)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/cli.py (dispatcher)`, `hearthphoenix/__main__.py`, `pyproject.toml ([project.scripts] only)`, `tests/test_cli_entry.py`

**Signature**:
```
output: main(argv) argparse root with --root default from HEARTH_PHOENIX_FLEET_ROOT; exit codes 0/1/2
```
**Invariants you may rely on**:
- explicit --root wins over env; neither present -> usage error (exit 2) for fleet/herd

### `contract:svc.fleet.launch-meta-mutex->svc.cli.subcommands-fleet`
**Provider**: `svc.fleet.launch-meta-mutex` (FleetManager launch mutex + meta.json + resurrection record)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/fleet.py (launch)`, `tests/test_fleet_launch.py`, `tests/integration/test_launch_mutex.py`

**Signature**:
```
output: FleetManager.launch(name, daemon_cmd, group=None, priority=0, respawn='auto', health=None) -> service; atomic-mkdir mutex
```
**Invariants you may rely on**:
- launch mutex: EEXIST with live bootstrap -> error; EEXIST with dead bootstrap -> reconcile/cleanup
- service/run dirs created 0700
- explicit --root wins over HEARTH_PHOENIX_FLEET_ROOT

### `contract:svc.fleet.status-views->svc.cli.subcommands-fleet`
**Provider**: `svc.fleet.status-views` (FleetManager unified status payload + status_* filtered views)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/fleet.py (status views)`, `tests/test_fleet_status.py`

**Signature**:
```
output: FleetManager.status_running()/status_stopped()/status_error()/status_degraded() -> dict of the unified status payload (generation, respawn, group, priority, health, computed status); filters filter, never reshape
```
**Invariants you may rely on**:
- exit 0 on success; each subcommand maps 1:1 to a status_* method
- every view returns the same unified payload shape

### `contract:svc.fleet.shutdown-health-agg->svc.cli.subcommands-fleet`
**Provider**: `svc.fleet.shutdown-health-agg` (FleetManager ordered shutdown + emergency stop_all + health_all)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/fleet.py (shutdown/health_all)`, `tests/integration/test_ordered_shutdown.py`, `tests/test_fleet_health_agg.py`

**Signature**:
```
output: FleetManager.shutdown(timeout=15.0) -> ordered ascending priority, then service name
```
**Invariants you may rely on**:
- ascending priority order (0 first, highest last)
- within a tier, deterministic by service name

### `contract:svc.health.core->svc.cli.subcommands-fleet`
**Provider**: `svc.health.core` (FleetHealthLoop core + re-enumeration + single-watcher lock + health.json)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/fleet_health.py (core)`, `tests/test_fleet_health_core.py`

**Signature**:
```
output: FleetHealthLoop(fleet, interval=10.0, unhealthy_threshold=3, grace=30.0, crash_threshold=3, crash_window=600.0) with run()/stop()
```
**Invariants you may rely on**:
- intervals are float seconds
- stop() cleanly ends run() (test seam)

## Semantic Conventions
Authoritative interpretations; do not substitute your own. Where a convention and a contract above disagree, the contract governs, and the disagreement is a defect: report `stuck` rather than resolving it yourself.

- **env-prefix**: All environment variables use the HEARTH_PHOENIX_ prefix (no TH), matching the existing quirk. New vars this cycle: HEARTH_PHOENIX_BOOTSTRAP_FIFO, HEARTH_PHOENIX_BOOTSTRAP_STATE, HEARTH_PHOENIX_FLEET_ROOT (CLI default root).
- **timeouts**: All timeouts/intervals are float seconds. Intervals/deadlines are measured with time.monotonic(); on-disk timestamps are wall-clock epoch floats (time.time()).
- **priority**: priority is int, default 0. Shutdown order is ascending (0 stops first); higher priority = more foundational = stops last. Start order (future) would be the reverse. Group is a label only -- it filters and reports; it never affects ordering this cycle (priority does).
- **atomic-files**: state/meta/health JSON files are always written atomically (temp file + os.rename in the same directory). Reader robustness: every reader treats a missing or unparseable file -- or a missing directory, including the fleet root itself -- as 'absent' plus a logged warning, never an exception that propagates. A corrupt hand-edited meta.json must not crash the watch loop or a status call.
- **run-dir-layout**: Per-service run dir (0700) holds: fifo (command channel), state.json (bootstrap-owned), meta.json (operator/launch-owned: group, priority, health spec, resurrection record), health.json (watch-loop-owned), owner.lock (policy-authority claim), bootstrap.log (bootstrap+daemon stdio). The fleet root additionally holds watch.lock (single-watcher claim). Every JSON file has exactly one writing component; the log is the deliberate exception, shared by bootstrap and daemon via an inherited append-mode fd.
- **code-style**: AGENTS.md (Code style) is authoritative and rides into every work order: from __future__ import annotations, PEP 604 unions, docstrings on public APIs, stdlib-only, module-level logger = logging.getLogger(__name__), relative intra-package imports.
- **platform**: Linux is the supported target (subreaper, /proc jiffies); non-Linux behavior is best-effort, unchanged from existing code.
- **errors**: Invalid arguments raise ValueError; bootstrap and fleet operational failures raise BootstrapError; contract violations raise ContractViolationError. Error messages name the offending value.
- **signals**: Graceful stop is SIGTERM, then SIGKILL after the stated grace period; a requested shutdown exits with code 0.
- **ports**: Tests never assume port 9876 is free. Use tests/helpers.py free_port() where the port must be known in advance; use port 0 where the API binds and reports it.
- **no-stray-processes**: No test, example or command leaves a process running after it finishes, including on failure; the session leak guard enforces this.

## Testing Requirements
**Test artifact path(s)**: `tests/integration/test_cli_smoke.py` (allocated by the planner; write your tests here).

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
**Chunk**: `cli` (F: unified CLI)  
**Boundary contracts this chunk exposes**: `contract:svc.cli.subcommands-mcp-herd->X.package.release`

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
