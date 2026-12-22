# Work Order: svc.herd.method-schemas

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `71beb08e9a33b30a` for `contract:svc.herd.method-schemas->svc.herd.server`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `svc.herd.method-schemas`  
**Name**: Expose new FleetManager methods as MCP tools  
**Wave**: 11 | **Size**: S | **Chunk**: `herd`

**Description**: Ensure generate_tools(FleetManager) emits valid MCP tool schemas for the new public methods (status_running/stopped/error/degraded, shutdown, health_all): add/verify type annotations + docstrings so schemas are correct (float-seconds params typed as number, defaults surfaced); private methods excluded. Unit tests: expected tool set generated; annotation-driven param schema; underscore methods excluded. Amended for this cycle by spec_v1.0.0 sections 5.2.9 (included below; they win on conflict).

This task is reused from the earlier fleet-integration plan (same id). Its original description and acceptance criteria are kept; the amendments in the Specification section below were added for this cycle and win wherever they conflict with older wording (for example the old state schema without `backoff`, or FIFO `stop` exiting the bootstrap).

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. generate_tools emits one tool per new public method
2. param schemas correct (typed defaults, float=number)
3. private methods excluded
4. tool descriptions from docstrings
5. tool_from_callable writes "default" for every JSON-serializable default and omits non-serializable ones; unannotated parameters keep {} and are not an error (F8).

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `hearthphoenix/mcp_schema.py`

**Artifacts you own (write only these)**:
- `hearthphoenix/fleet.py (annotations/docstrings)`
- `hearthphoenix/mcp_schema.py (defaults)`
- `tests/test_herd_tools.py`
- `tests/test_mcp_schema_defaults.py`

A parenthetical after a path says which part of a shared file is yours; earlier tasks on the same file have finished before you start and later ones start after you finish, so keep their parts working. Do not edit `hearthphoenix/__init__.py` (the packaging task owns the final export pass) unless it is listed above.

Read several files in one shell call (for example `cat a b c` or `sed -n` ranges), not one tool call per file.

## Specification
Verbatim from `design/completion/spec_v1.0.0.md` (normative for this cycle).

### 5.1 Scope

Everything in the fleet spec §§2 to 4.9, its testing strategy §5 (15 numbered scenarios plus the blanket rule), its conventions §6, and its out-of-scope list §7, as amended by §5.2.

#### 5.2.9 F8 MCP schema details

Fixes R41. `tool_from_callable` writes `"default": <value>` for every parameter whose default is JSON-serializable (`json.dumps` succeeds); non-serializable defaults are omitted. An unannotated parameter keeps the empty schema `{}` and is not an error: `hearthphoenix mcp MODULE:CLASS` must wrap arbitrary objects, and a schema-generation error would make unannotated code unservable. This rejects the work order's "schema-gen error" expectation.

### Fleet spec excerpts
Verbatim from `design/fleet-integration-cycle-design.md` (normative except where the spec_v1.0.0 5.2 amendments above change it; the amendments win).

##### 4.4 FleetManager (`fleet.py`)

- Launch mutex (§3.3).
- `launch()` gains `group: str | None = None`, `priority: int = 0`, `respawn: str = "auto"`,
  `health: dict | None = None` (declarative probe spec, §4.5), and `env: dict | None = None`
  (explicit env **delta** applied over the launching process's environment); writes `meta.json`
  in the service dir: `{"group": ..., "priority": ..., "health": ..., "daemon_cmd": [...],
  "graceful_timeout": ..., "respawn": ..., "env": ...}` — the last four are the **resurrection
  record** (see bootstrap-death handling, §4.5). Resurrection applies the resurrector's baseline
  env + the stored delta; without the stored delta, resurrection would silently drop custom env
  (baseline drift across resurrectors is accepted within the 0700 trust domain). The docstring notes that `respawn="hold"` without an
  attached policy owner (Supervisor) is legal but inert — a crash stays `held-dead` until
  something attaches and decides.
- New public methods (auto-exposed as MCP herd tools via `mcp_schema.generate_tools`):
  - `status_running()`, `status_stopped()`, `status_error()`, `status_degraded()` — filtered
    `status_all()` views per the status model (§6 conventions).
  - `shutdown(timeout=15.0)` — ordered shutdown: ascending priority order (priority 0 stops
    first; higher = more foundational = stops last); within a tier, sequential by service name
    (determinism over speed; parallel tiers out of scope). The existing `stop_all()` remains the
    **unordered emergency stop**; the ordered-vs-emergency distinction is stated in both
    docstrings, which double as the MCP tool descriptions agents read.
  - `health_all()` — aggregate latest health results (reads per-service `health.json`, §4.5).
- **Unified status payload:** `status(name)` returns the existing fields plus `generation`,
  `respawn`, `group`, `priority`, `health` (contents of `health.json`, or null), and the computed
  `status` string per the §6 status model. `status_all()` and every filter view return this same
  shape — filters filter, they never reshape.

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

### `contract:svc.herd.method-schemas->svc.herd.server`
**Name**: Server serves the generated tool set  
**Type**: interface | **Scope**: internal | **Maturity**: provisional | **Consumer**: `svc.herd.server`  
**Verification**: test_assertion

**Signature**:
```
output: generate_tools(FleetManager) -> MCP tool schemas for status_*/shutdown/health_all
input: McpWorkerServer(FleetManager(root)) exposes those tools over stdio
```
**Invariants**:
- tool set includes each new public FleetManager method exactly once
**Side Effects**:
- none
**Fixtures**:
- **default-emitted** (auto-generated): input `{"fn": "def f(x: int = 3)"}` -> expected `{"inputSchema.properties.x": {"type": "integer", "default": 3}}`
- **unserializable-default** (auto-generated): input `{"fn": "def f(x=object())"}` -> expected error `{"inputSchema.properties.x": {}, "error_kind": "omitted, no exception"}`

## Requires Contracts

### `contract:svc.fleet.status-views->svc.herd.method-schemas`
**Provider**: `svc.fleet.status-views` (FleetManager unified status payload + status_* filtered views)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/fleet.py (status views)`, `tests/test_fleet_status.py`

**Signature**:
```
output: FleetManager.status_running()/status_stopped()/status_error()/status_degraded() with introspectable signatures + docstrings
```
**Invariants you may rely on**:
- each public status_* method yields exactly one tool
- tool description derived from the method docstring

### `contract:svc.fleet.shutdown-health-agg->svc.herd.method-schemas`
**Provider**: `svc.fleet.shutdown-health-agg` (FleetManager ordered shutdown + emergency stop_all + health_all)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/fleet.py (shutdown/health_all)`, `tests/integration/test_ordered_shutdown.py`, `tests/test_fleet_health_agg.py`

**Signature**:
```
output: FleetManager.shutdown(timeout=15.0) and health_all() with introspectable signatures
```
**Invariants you may rely on**:
- default values reflected in tool schema
- float-seconds params typed as number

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
**Test artifact path(s)**: `tests/test_herd_tools.py`, `tests/test_mcp_schema_defaults.py` (allocated by the planner; write your tests here).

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
**Chunk**: `herd` (F: herd MCP server)  
**Boundary contracts this chunk exposes**: `contract:svc.herd.server->X.package.release`, `contract:svc.herd.server->svc.cli.subcommands-mcp-herd`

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
