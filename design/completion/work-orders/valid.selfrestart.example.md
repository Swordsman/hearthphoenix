# Work Order: valid.selfrestart.example

> Generated from `design/completion/completion-dag.json` (epic `hearthphoenix-completion`, spec commit `602802a`). This file is the complete brief: you do not need the DAG, the design spec or any other task.

## Contract Hash
- `52e9bd372a019371` for `contract:valid.selfrestart.example->X.examples.all`
- `d74b50aecb1ce5f7` for `contract:valid.selfrestart.example->valid.selfrestart.e2e`

Check the contract archive for these hashes before implementing; if a verified fulfillment exists and its fixtures pass, report it instead of rebuilding.

## Task
**ID**: `valid.selfrestart.example`  
**Name**: Self-restart example daemon  
**Wave**: 5 | **Size**: S | **Chunk**: `self-restart`

**Description**: Add an examples/ daemon that, on a trigger, reads HEARTH_PHOENIX_BOOTSTRAP_FIFO and its own generation (from HEARTH_PHOENIX_BOOTSTRAP_STATE) and requests its own restart with the CAS guard {cmd:'restart', expect_generation:<own generation>}. The trigger is a MARKER FILE APPEARING ONLY -- it cannot be stdin, because the bootstrap spawns daemons with stdin=DEVNULL. STARTUP RACE GUARD: before trusting generation, the daemon verifies state.daemon.pid == os.getpid() in a brief retry loop -- the bootstrap writes the new state after fork with no ordering guarantee relative to the daemon's first read, and a stale generation would make the CAS self-restart silently no-op. The piscesdb-shaped canonical use case. Unit test: the daemon composes the correct CAS command from env + state; the startup guard rejects a stale (pid-mismatch) state and retries.

This task is reused from the earlier fleet-integration plan (same id). Its original description and acceptance criteria are kept; the amendments in the Specification section below were added for this cycle and win wherever they conflict with older wording (for example the old state schema without `backoff`, or FIFO `stop` exiting the bootstrap).

## Acceptance Criteria
Stay within these criteria: do not add features, refactors or files beyond what they and the contracts below require.

1. trigger is a marker file appearing (NOT stdin; daemons run stdin=DEVNULL)
2. startup race guard: daemon verifies state.daemon.pid == os.getpid() (brief retry) before trusting generation (direct test)
3. on trigger writes CAS-guarded restart with its current generation (reconcile-on-connect before requesting)

## Mode
`validated`: contracts are statically validated, not stub-enforced. No stub is generated for you; implement against the signatures below exactly and expect independent verification and integration tests, not a stub harness, to catch a mismatch.

## Inputs and Outputs
**Read**: `hearthphoenix/bootstrap.py`

**Artifacts you own (write only these)**:
- `examples/self_restart_daemon.py`
- `tests/test_self_restart_example.py`

A parenthetical after a path says which part of a shared file is yours; earlier tasks on the same file have finished before you start and later ones start after you finish, so keep their parts working. Do not edit `hearthphoenix/__init__.py` (the packaging task owns the final export pass) unless it is listed above.

Read several files in one shell call (for example `cat a b c` or `sed -n` ranges), not one tool call per file.

## Specification
Verbatim from `design/completion/spec_v1.0.0.md` (normative for this cycle).

### 5.1 Scope

Everything in the fleet spec §§2 to 4.9, its testing strategy §5 (15 numbered scenarios plus the blanket rule), its conventions §6, and its out-of-scope list §7, as amended by §5.2.

### Fleet spec excerpts
Verbatim from `design/fleet-integration-cycle-design.md` (normative except where the spec_v1.0.0 5.2 amendments above change it; the amendments win).

##### 4.8 Self-restart e2e (piscesdb-shaped canonical consumer)

- Example under `examples/`: a daemon that, on a trigger, reads
  `HEARTH_PHOENIX_BOOTSTRAP_FIFO`/generation and requests its own restart with the CAS guard.
  The trigger is a **marker file appearing** — it cannot be stdin, because the bootstrap spawns
  daemons with `stdin=DEVNULL`.
- Startup race guard: the daemon verifies `state.daemon.pid == os.getpid()` (brief retry loop)
  before trusting `generation` — the bootstrap writes the new state after fork with no ordering
  guarantee relative to the daemon's first read, and a stale generation would make the CAS
  self-restart silently no-op.
- Integration test: daemon under auto-mode bootstrap requests self-restart → new generation
  observed, old process group fully gone, tree intact, `restarts` incremented, reaped recorded.

## Provides Contracts

### `contract:valid.selfrestart.example->X.examples.all`
**Name**: Self-restart example  
**Type**: behavioral | **Scope**: boundary | **Maturity**: frozen | **Consumer**: `X.examples.all`  
**Verification**: test_assertion

**Signature**:
```
output: examples/self_restart_daemon.py runs under a bootstrap and restarts itself through a CAS-guarded FIFO restart
input: X.examples.all (Every example runs as an automated test) builds on this exactly as stated, without inspecting the provider's internals
```
**Invariants**:
- generation increases by exactly 1 per self-restart
**Side Effects**:
- writes the FIFO
**Fixtures**:
- **self-restart**: input `{"trigger": "example self-restart"}` -> expected `{"generation_delta": 1}`
- **stale-generation**: input `{"expect_generation": "old"}` -> expected error `{"error_kind": "CAS no-op", "generation_delta": 0}`

### `contract:valid.selfrestart.example->valid.selfrestart.e2e`
**Name**: E2e drives the example daemon  
**Type**: behavioral | **Scope**: internal | **Maturity**: provisional | **Consumer**: `valid.selfrestart.e2e`  
**Verification**: test_assertion

**Signature**:
```
output: example daemon that on trigger reads FIFO/generation and requests CAS-guarded self-restart
input: e2e runs it under an auto-mode bootstrap and asserts the restart cycle
```
**Invariants**:
- new generation observed
- old process group fully gone
- restarts incremented; reaped recorded
**Side Effects**:
- spawns processes
**Fixtures**:
- **self-restart** (auto-generated): input `{"trigger": "example self-restart"}` -> expected `{"generation_delta": 1}`
- **stale-generation** (auto-generated): input `{"expect_generation": "old"}` -> expected error `{"error_kind": "CAS no-op", "generation_delta": 0}`

## Requires Contracts

### `contract:mech.bootstrap.respawn-fifo-env->valid.selfrestart.example`
**Provider**: `mech.bootstrap.respawn-fifo-env` (Hold/auto respawn + FIFO command x state matrix + env fixity)  
**Status**: complete before you start (it is an upstream dependency); no stub in validated mode  
**Path**: `hearthphoenix/bootstrap.py (respawn/fifo/env)`, `tests/test_bootstrap_cas.py`, `tests/test_bootstrap_command_matrix.py`, `tests/integration/test_hold_mode.py`

**Signature**:
```
output: daemon spawned with HEARTH_PHOENIX_BOOTSTRAP_FIFO + HEARTH_PHOENIX_BOOTSTRAP_STATE and stdin=DEVNULL; generation + daemon.pid readable from state; FIFO accepts {cmd:'restart', expect_generation:N}
```
**Invariants you may rely on**:
- trigger is a marker file appearing, NOT stdin (daemons run stdin=DEVNULL)
- startup race guard: daemon confirms state.daemon.pid == os.getpid() before trusting generation (bootstrap writes state after fork with no ordering guarantee)
- daemon requests restart with its own current generation (self-restart never races its successor)
- under auto mode the bootstrap cycles the daemon: group-kill old, spawn new, generation+1, restarts++
- State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist.

## Semantic Conventions
Authoritative interpretations; do not substitute your own. Where a convention and a contract above disagree, the contract governs, and the disagreement is a defect: report `stuck` rather than resolving it yourself.

- **env-prefix**: All environment variables use the HEARTH_PHOENIX_ prefix (no TH), matching the existing quirk. New vars this cycle: HEARTH_PHOENIX_BOOTSTRAP_FIFO, HEARTH_PHOENIX_BOOTSTRAP_STATE, HEARTH_PHOENIX_FLEET_ROOT (CLI default root).
- **timeouts**: All timeouts/intervals are float seconds. Intervals/deadlines are measured with time.monotonic(); on-disk timestamps are wall-clock epoch floats (time.time()).
- **fifo-protocol**: FIFO commands are newline-delimited UTF-8 JSON, each line < 4096 bytes (POSIX PIPE_BUF); writers open write-only non-transactionally; unknown fields ignored; malformed/oversized lines discarded with a log.
- **atomic-files**: state/meta/health JSON files are always written atomically (temp file + os.rename in the same directory). Reader robustness: every reader treats a missing or unparseable file -- or a missing directory, including the fleet root itself -- as 'absent' plus a logged warning, never an exception that propagates. A corrupt hand-edited meta.json must not crash the watch loop or a status call.
- **run-dir-layout**: Per-service run dir (0700) holds: fifo (command channel), state.json (bootstrap-owned), meta.json (operator/launch-owned: group, priority, health spec, resurrection record), health.json (watch-loop-owned), owner.lock (policy-authority claim), bootstrap.log (bootstrap+daemon stdio). The fleet root additionally holds watch.lock (single-watcher claim). Every JSON file has exactly one writing component; the log is the deliberate exception, shared by bootstrap and daemon via an inherited append-mode fd.
- **code-style**: AGENTS.md (Code style) is authoritative and rides into every work order: from __future__ import annotations, PEP 604 unions, docstrings on public APIs, stdlib-only, module-level logger = logging.getLogger(__name__), relative intra-package imports.
- **platform**: Linux is the supported target (subreaper, /proc jiffies); non-Linux behavior is best-effort, unchanged from existing code.
- **state-schema-v030**: State file schema is spec_v1.0.0 5.2.1 (F0): status running|held-dead|stopped|backoff; daemon {pid,pgid,start_jiffies,generation} or null; generation; respawn; restarts; argv; config_hash; reaped (<=100); last_exit and held_exit {code,signal,at,generation}; respawn_at; launch_env_hash. Keys daemon_pid, daemon_start, spawned, stopping no longer exist. Only the bootstrap writes state.json.
- **errors**: Invalid arguments raise ValueError; bootstrap and fleet operational failures raise BootstrapError; contract violations raise ContractViolationError. Error messages name the offending value.
- **signals**: Graceful stop is SIGTERM, then SIGKILL after the stated grace period; a requested shutdown exits with code 0.
- **ports**: Tests never assume port 9876 is free. Use tests/helpers.py free_port() where the port must be known in advance; use port 0 where the API binds and reports it.
- **no-stray-processes**: No test, example or command leaves a process running after it finishes, including on failure; the session leak guard enforces this.

## Testing Requirements
**Test artifact path(s)**: `tests/test_self_restart_example.py` (allocated by the planner; write your tests here).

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
**Chunk**: `self-restart` (F: self-restart)  
**Boundary contracts this chunk exposes**: `contract:valid.selfrestart.example->X.examples.all`, `contract:valid.selfrestart.e2e->X.docs.reconcile`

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
