# Work Order: X.defaults.sweep

> Added 2026-12-22 to `design/completion/completion-dag.json` for spec 5.2.17 (F16) and 5.2.18 (F17), owner decision: no runtime step waits on a human. This file is the complete brief.

## Task
**ID**: `X.defaults.sweep`  
**Name**: Missing settings never block (codebase sweep)  
**Size**: M  
**Depends on (already merged before you start)**: R.recovery.fleet, R.recovery.supervisor, svc.cli.subcommands-fleet

**Description**: Apply spec 5.2.18 F17 across hearthphoenix/: convert every decided site in its table, then grep the package for other raise/exit-on-missing-setting patterns (required=True, 'requires', 'must be set', ValueError on None config) and convert each under the rule unless it is a listed damage case. Report a table of every site found: file:line, before, after, or kept and why.

## Acceptance Criteria
Stay within these criteria and the contracts below: no extra features or refactors.

1. each decided site has a direct test: no raise, one WARNING naming the setting and the value used, behavior works with the default
2. kept hard errors match the listed damage cases
3. report lists every site found

## Artifacts you own (write only these)
- `hearthphoenix/** (F17 sites only)`
- `tests/test_defaults_sweep.py`

A parenthetical after a path says which part of a shared file is yours; keep other parts working. Do not edit `hearthphoenix/__init__.py`.

## Contracts

### contract:X.defaults.sweep->X.package.release
```json
{
 "id": "contract:X.defaults.sweep->X.package.release",
 "name": "Missing settings never block",
 "type": "behavioral",
 "type_signature": {
  "output": "every F17 site converted: default chosen from context, one WARNING naming setting and value, no raise; hard errors kept only for the listed damage cases",
  "input": "X.package.release builds on this exactly as stated, without inspecting the provider's internals"
 },
 "invariants": [
  "no listed site raises for a missing setting"
 ],
 "side_effects": [],
 "fixtures": [
  {
   "label": "bootstrap-without-paths",
   "input": {
    "argv": [
     "python",
     "-m",
     "hearthphoenix.bootstrap",
     "--",
     "sleep",
     "60"
    ]
   },
   "expected_output": {
    "runs": true,
    "stderr_warning_names": [
     "--fifo",
     "--state"
    ]
   }
  },
  {
   "label": "cli-adapter-frontend",
   "input": {
    "CliAdapter(direction='frontend')": true
   },
   "expected_output": {
    "direction": "backend",
    "warning": true,
    "raises": false
   }
  }
 ],
 "verification_strategy": "test_assertion",
 "notes": "Added 2026-12-22 for F16/F17 (owner decision).",
 "maturity": "frozen",
 "scope": "boundary"
}
```

### contract:R.recovery.fleet->X.defaults.sweep
```json
{
 "id": "contract:R.recovery.fleet->X.defaults.sweep",
 "name": "Fleet recovery ladder",
 "type": "behavioral",
 "type_signature": {
  "output": "FleetHealthLoop runs the F16 ladder for auto-mode services: meta.history.json checkpoints (max 5) written by FleetManager.launch on record change, rollback/older relaunch via the resurrection path, clean via clean_cmd + fresh bootstrap, quarantine via CAS FIFO stop with reprobe spawn; health.json status gains quarantined and a recovery object; recovery.json and events.jsonl per service; only last_exit.cause == died counts",
  "input": "X.defaults.sweep builds on this exactly as stated, without inspecting the provider's internals"
 },
 "invariants": [
  "no fleet path waits on an operator",
  "every rung step is recorded in events.jsonl and reversible via meta.history.json"
 ],
 "side_effects": [],
 "fixtures": [
  {
   "label": "post-change-rolls-back",
   "input": {
    "launch": "good cmd, then relaunch with failing cmd"
   },
   "expected_output": {
    "meta.daemon_cmd": "good cmd",
    "events_include": "escalate"
   }
  },
  {
   "label": "quarantine-then-rearm",
   "input": {
    "service": "always fails, no history",
    "change": "relaunch with good cmd"
   },
   "expected_output": {
    "health.status": [
     "quarantined",
     "healthy"
    ],
    "events_include": [
     "quarantine",
     "rearm"
    ]
   }
  }
 ],
 "verification_strategy": "test_assertion",
 "notes": "Added 2026-12-22 for F16/F17 (owner decision).",
 "maturity": "frozen",
 "scope": "boundary"
}
```

### contract:R.recovery.supervisor->X.defaults.sweep
```json
{
 "id": "contract:R.recovery.supervisor->X.defaults.sweep",
 "name": "Supervisor recovery ladder",
 "type": "behavioral",
 "type_signature": {
  "output": "Supervisor monitor runs the F16 ladder: restart, rollback (safe snapshot), older (once-promoted snapshots via promoted_at), clean (clean_paths contents), quarantine (state quarantined, reprobe with safe snapshot); recovery kwarg; status()['recovery']; recovery.json and events.jsonl in snapshot_dir; unrecoverable never emitted; update() commit calls on_change",
  "input": "X.defaults.sweep builds on this exactly as stated, without inspecting the provider's internals"
 },
 "invariants": [
  "state unrecoverable is never set",
  "older never restores the current safe snapshot again"
 ],
 "side_effects": [],
 "fixtures": [
  {
   "label": "bad-v2-older-v1",
   "input": {
    "promoted": [
     "v1",
     "v2"
    ],
    "v2": "dies after 1 s"
   },
   "expected_output": {
    "running": "v1",
    "events_include": [
     "escalate",
     "recovered"
    ]
   }
  },
  {
   "label": "all-bad-quarantine-reprobe",
   "input": {
    "every snapshot": "dies"
   },
   "expected_output": {
    "state": "quarantined",
    "worker_running": false,
    "reprobe_after": "reprobe_interval"
   }
  }
 ],
 "verification_strategy": "test_assertion",
 "notes": "Added 2026-12-22 for F16/F17 (owner decision).",
 "maturity": "frozen",
 "scope": "boundary"
}
```

## Specification
Verbatim from `design/completion/spec_v1.0.0.md` (normative).

#### 5.2.18 F17 Missing settings never block

Owner decision, 2026-12-22, applies to the whole codebase. A missing, unset or unusable setting never blocks, raises or exits. The code picks the sensible default from context, logs one WARNING that names the setting and the value chosen, and carries on. A hard error remains only where proceeding would itself do damage (run two copies of one service, act on the wrong incarnation, take over a live owner's process, silently drop a command the caller believes was sent, break a contract the caller declared). Decided conversions:

| Site | Today | Becomes |
|---|---|---|
| bootstrap CLI `--fifo`, `--state` | required | default run dir `${XDG_RUNTIME_DIR:-/tmp}/hearthphoenix-<uid>/<basename of argv[0]>-<pid>/` holding `cmd.fifo` and `state.json` (0700), path logged |
| socket transport with neither `HEARTH_PHOENIX_SOCKET_PATH` nor port | `ValueError` | Unix socket `${XDG_RUNTIME_DIR:-/tmp}/hearthphoenix-<uid>/worker-<pid>.sock`, path logged (the Supervisor always passes explicit config, so this only affects standalone workers) |
| unknown `HEARTH_PHOENIX_TRANSPORT` value | `ValueError` | WARNING, use the default transport the code uses when the variable is unset |
| `update()` with `worker_path` None | `ValueError` | derive it from the worker command (the first argument after the interpreter that names an existing file or directory), WARNING; `ValueError` only when nothing can be derived |
| `CliAdapter` given FRONTEND or BIDIRECTIONAL | `ValueError` | WARNING, use BACKEND |
| adapter direction string not a direction | `ValueError` | WARNING, use that adapter's default direction |
| pipe transport under a bootstrap (F9) | `ValueError` | WARNING, switch that worker to the socket transport with a Unix socket in the service run dir |
| any other "required" or "must be set" setting found by the sweep | raise | same rule; each site listed in the sweep task's report |

Kept as hard errors because proceeding would do damage: duplicate launch over a live bootstrap, owner-lock held by a live foreign owner, generation (CAS) mismatch, FIFO line of 4096 bytes or more (the bootstrap would discard it), contract violations, `update()` when no worker path can be derived.

## 13. Semantic conventions

All of fleet spec §6, plus:
- **Wire formats**: as in §3 and §6.1; replies are single-line JSON objects terminated by `\n`, UTF-8.
- **Health vocabulary**: `HealthStatus` values `healthy`, `degraded`, `unhealthy`, `crash_loop` on the wire; the file heartbeat alone uses `"ok"` for healthy (observed protocol); parsers on the parent side accept both `"ok"` and `"healthy"` as healthy (S-chunk change to `FileTransport`, `SocketTransport`, `PipeTransport` parsing; small and backward compatible).
- **Times**: durations are float seconds; deadlines use `time.monotonic()`; persisted timestamps are `time.time()` epoch floats.
- **Signals**: graceful stop is SIGTERM, then SIGKILL after the stated grace period; exit code 0 for a requested shutdown.
- **Errors**: invalid arguments raise `ValueError`; bootstrap and fleet operational failures raise `BootstrapError`; contract violations raise `ContractViolationError`. Error messages name the offending value.
- **Ports**: tests never assume 9876 is free. Where the API takes a port the supervisor must know in advance (REST, `http_adapter`), tests get one from a shared helper `tests/helpers.py::free_port()` that binds a probe socket to port 0, reads the port and closes it (the small reuse race is accepted); where an API can bind port 0 itself and report the result (adapter frontends), tests use 0.

### Testing rules
## 12. Testing strategy and verification gates

### 12.1 Per task
Each implementation task ships its own tests (unit tests, plus integration tests under `tests/integration/` for anything that spawns processes). Contract fixtures in the DAG are run as tests. Every normative rule in §§5 to 11 has at least one direct test in its owning task (the fleet spec's blanket rule extended to this spec).

### 12.2 Leak guard (task T)
`tests/conftest.py` (new, repo-wide):
- At session start, set `os.environ["HEARTH_PHOENIX_TEST_RUN"] = <uuid4 hex>`; every process the tests start inherits it, including processes in new sessions.
- At session end, scan `/proc/*/environ` (Linux) for that marker, excluding the pytest process itself. Any match is a leak: kill it (SIGKILL to its process group when it leads one, else the pid), and fail the session with the list of leaked pids and command lines. On non-Linux the guard is a no-op.
- Merge, not replace, the existing `tests/integration/conftest.py` behavior.

### 12.3 Whole-suite gates (executor)
1. `python -m pytest` green with the leak guard active, three consecutive full runs (flake check), plus one run with `PYTHONPATH` including the pisces checkout so the s-expression tests run.
2. All examples pass (§10.1); packaging check passes (§11).
3. The supervised hotswap scenario (commit and rollback) runs through each of the five transports in `tests/integration/test_transport_matrix.py` (new, owned by the W chunk's integration task): one healthy update commits, one unhealthy update rolls back, per transport. Fixture convention: each worker version is a `WorkerApp` script whose health function returns its version's health (v1 and v2 healthy, v3 unhealthy). For `cli`, the supervisor's `CliTransport` health command is `[sys.executable, "-c", <read the file the worker writes at $HP_TEST_HEALTH_FILE and exit 0 iff it says ok>]`, and each worker version writes `ok` or `bad` to that file at startup. The same test also proves no stray process remains per transport (leak guard).

### 12.4 Independent verification
- After each worker reports done, a verifier agent that did not write the code re-runs that task's tests and reviews the diff against its work order; it reports pass/fail with evidence. Disagreement goes back to the worker, never fixed by the verifier.
- For the high-risk chunks (bootstrap mechanism, lifecycle adoption, worker endpoints, wrapper admission/health), an adversarial tester writes extra tests from the work order's contract alone, without reading the implementation.
- A final code review of the whole diff (correctness focus) runs before the PR is opened.
- The final report states which results are independently verified and which are self-graded only.

## Added scope (executor decision 2026-12-22, logged for owner review)

The same audit applies to places that still stop and wait for a person (spec 5.2.17 principles, mission invariant "No runtime step waits on a human"). Found while building the ladders; fix each here:

1. `Supervisor.update()` rollback-failed path: when the rollback and the cold restart both fail it sets started False and state degraded, and nothing retries. Hand that outcome to the Supervisor's recovery ladder (record a failure and let the monitor's ladder continue: rollback, older, clean, quarantine with reprobe). The update result keeps its documented shape (`tests/test_supervisor_ops.py::test_rollback_failed_shape`); only what happens afterwards changes. Add a test that the worker is brought back (or quarantined with a reprobe scheduled) without any further call.
2. `hearthphoenix/wrappers/daemon_wrapper.py` has its own terminal `unrecoverable` state. Replace the terminal stop with the recovery engine (`hearthphoenix/recovery.py`) in the same spirit: escalate, quarantine with reprobe, re-arm on a deliberate change. Keep the wrapper's public state names documented; `unrecoverable` is no longer emitted (use `quarantined`).
3. `hearthphoenix/mcp_server.py` `McpWorkerServer.handle`: a line that parses as JSON but is not an object (for example `[1]` or `5`) raises and ends the serve loop. Answer it with JSON-RPC error -32600 and keep serving, then remove the now-redundant override in `hearthphoenix/herd.py` `HerdServer`. Add tests for `hearthphoenix mcp MODULE:CLASS` servers.

Owned artifacts for the added scope: `hearthphoenix/supervisor.py (rollback-failed path)`, `hearthphoenix/wrappers/daemon_wrapper.py`, `hearthphoenix/mcp_server.py (handle)`, `hearthphoenix/herd.py (remove override)`, `tests/test_no_human_wait.py`.
