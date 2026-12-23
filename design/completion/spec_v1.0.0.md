# HearthPhoenix Completion Cycle: Design Spec (v1.0.0)

Status: normative for mechanism. Intent is governed by `mission_v1.0.0.md`; if the two conflict, question the mission first, then fix this spec.
Date: 2026-12-22. Base commit: `9c7344c` on `master`. Delivery branch: `claude/hearthphoenix-completion`.

## 1. Key terms

- **Worker**: a disposable child process run by a Supervisor; holds business logic.
- **Supervisor**: `hearthphoenix.supervisor.Supervisor`; the policy authority for one worker (crash-loop limits, transactional update, rollback).
- **Transport**: a parent-side client in `hearthphoenix/transports/` (`RestTransport`, `SocketTransport`, `FileTransport`, `PipeTransport`, `CliTransport`). `configure()` returns environment variables for the worker; `health_check(timeout)` asks the worker.
- **Endpoint**: the worker-side counterpart of a transport, new in this cycle (§6.1). It answers the transport's wire protocol inside the worker process.
- **Transport name**: the value of `HEARTH_PHOENIX_TRANSPORT` in a worker's environment. Values: `rest`, `socket`, `file`, `pipe`, `cli`, and the adapter names `http_adapter`, `socket_adapter`, `pipe_adapter`, `cli_adapter`.
- **Lifecycle**: an object with the `WorkerLifecycle` interface (`spawn`, `kill`, `await_healthy`, `rollback_and_restart`); the seam where Supervisor meets process management.
- **Bootstrap**: `hearthphoenix.bootstrap.Bootstrap`, a subreaper process that owns one daemon's process tree, reads commands from a FIFO and writes a state file.
- **Daemon**: the process a Bootstrap runs (a worker, when a Supervisor uses `BootstrapLifecycle`).
- **Generation**: integer number of a daemon incarnation for a service; +1 per daemon spawn; never decreases (fleet spec §6).
- **Fleet**: `hearthphoenix.fleet.FleetManager` over a root directory with one run directory per service.
- **Fleet spec**: `design/fleet-integration-cycle-design.md` at commit `272ff8d` (unchanged since; later commits touched other files only).
- **Recon**: `NOTES/recon-log-2026-12-01.md`, whose "Contradictions" items are numbered 1 to 47 and cited here as R1 to R47. The 2026-12-22 verification found 43 confirmed, 1 partly confirmed (R9), 3 planning items unchecked (R42 to R44), and four further bugs, cited as N-A to N-D (§16).
- **Wrapper**: `hearthphoenix.wrappers.DaemonWrapper` plus its `InterfaceRegistry`, `TranslationEngine` and adapters.
- **Frontend / backend adapter**: an adapter instance whose `direction` is `FRONTEND` (accepts requests from clients) or `BACKEND` (talks to the wrapped daemon); `BIDIRECTIONAL` means both roles.
- **Leak guard**: the test-session check in §12.2 that fails the run if any process started by the tests is still alive at the end.
- **Self-graded / independently verified**: a result checked only by its author, versus re-run and reviewed by a second agent that did not write it (§12.4).

## 2. Normative dependencies

1. **Fleet spec** (`design/fleet-integration-cycle-design.md`, all sections) is incorporated by reference and is normative for Workstream F, except where §5.2 of this document amends it. On conflict, §5.2 wins; anything §5.2 does not mention stays as the fleet spec says.
2. **AGENTS.md "Code Style and Conventions"** is normative for all new code (`from __future__ import annotations`, PEP 604 unions, docstrings on public APIs, stdlib only, module `logger`, relative intra-package imports).
3. **Fleet DAG** (`design/fleet-integration-cycle-dag.json`) and its 26 work orders are prior art: their contracts and fixtures may be reused, but the DAG for this cycle (`design/completion/completion-dag.json`, §15) supersedes them.
4. The recon is evidence, not normative. Every recon item has exactly one decision in §16.

## 3. Prior art and lineage (observed substrate)

What exists and is kept (verified by reading and by the 276-test baseline, 2 skipped without `pisces`; both skipped files pass, 16 tests, with the `Swordsman/pisces` checkout at commit `928b8fe` on `PYTHONPATH`):

- Contract machinery (`contracts.py`): `Contract`, `precondition`/`postcondition`/`invariant` taking callables, `ContractViolationError`, `WorkerContract`, `@contract(Operation)`, `ContractVerifier`, `VerifiedContractCache`, `run_contract_verification`.
- `capabilities.py` (AST scanner), `guarantees.py` (per-operation matrix, stateless `DowngradeEngine.apply`).
- `snapshot.py` (entries named `<basename>.<YYYYMMDD-HHMMSS>` plus a `safe` symlink), `lifecycle.py`, `health.py` (`HealthStatus` with four values including `CRASH_LOOP`; `HealthResult(status, message, timestamp)`), `supervisor.py`.
- Five parent-side transports with these observed wire protocols (kept unchanged; endpoints in §6 must speak them):

| Transport | Worker must provide | Healthy when |
|---|---|---|
| `rest` | HTTP on `127.0.0.1:$HEARTH_PHOENIX_REST_PORT`; `GET /health`; `POST /shutdown` | HTTP status 200 |
| `socket` | Unix stream socket at `$HEARTH_PHOENIX_SOCKET_PATH`; request line `{"action":"health"}` | reply JSON has `"status": "healthy"` |
| `file` | JSON file at `$HEARTH_PHOENIX_HEARTBEAT_PATH` refreshed more often than the check timeout | mtime fresher than timeout and `"status": "ok"` |
| `pipe` | JSON lines on stdin/stdout; request `{"action":"health"}` | reply JSON has `"status": "healthy"` |
| `cli` | nothing (the supervisor runs its own health command) | command exits 0 |

- Adapters' backend wire protocols (kept): HTTP `POST <backend_url>/invoke` with `{"action","payload"}` and `GET <backend_url>/health`; socket JSON line `{"action","payload"}` answered by `{"action","payload"}`, health line `{"action":"health"}` answered with `"status":"healthy"`; pipe JSON lines `{"action","payload"}`, health = any reply whose `action` is not `"error"`; CLI runs `cmd --health`.
- Bootstrap, BootstrapHandle, FleetManager, procid, MCP schema/server as described in recon "The bootstrap interface, as coded"; the fleet spec changes them (§5).
- Optional `pisces` (s-expression transforms), imported lazily; its tests run when importable.

## 4. Architecture of the cycle

Seven workstreams, each a queue in the DAG:

| Id | Workstream | Section |
|---|---|---|
| T | Test infrastructure (leak guard, pytest config) | §12.2 |
| W | Worker side: endpoints, `WorkerApp`, signals | §6 |
| S | Supervisor and lifecycle fixes | §7 |
| D | Daemon wrapper and adapters | §8 |
| C | Contracts and capabilities | §9 |
| F | Fleet integration cycle (fleet spec + amendments) | §5 |
| X | Examples, end-to-end proof, docs reconciliation, packaging | §10, §11 |

Dependencies: T first (every later test runs under the leak guard). W, S, D, C and F are independent of each other except where §15 lists an edge (F's lifecycle adoption needs S's lifecycle changes merged; D's pipe backend needs S5). X depends on all.

```
            T
   ┌──┬────┼────┬──────┐
   W  S    D    C      F(waves 1-4)
   └──┴──┬─┴────┴──────┘
         X: examples+e2e -> packaging -> docs (last)
```

## 5. Workstream F: fleet integration cycle

### 5.1 Scope

Everything in the fleet spec §§2 to 4.9, its testing strategy §5 (15 numbered scenarios plus the blanket rule), its conventions §6, and its out-of-scope list §7, as amended by §5.2.

### 5.2 Amendments to the fleet spec

#### 5.2.1 F0 Stop, exit and the consolidated state schema

Resolves cold-read 1, 8, 10. Two distinct operations exist:
  - FIFO `stop` takes the daemon down and keeps the bootstrap alive (status `stopped`), exactly as the fleet command × state matrix says. A later `spawn` or `restart` starts the daemon again.
  - FIFO `exit` (new command; also triggered by SIGTERM/SIGINT to the bootstrap, fleet §4.1) group-kills the daemon if it runs, writes status `stopped`, and exits the bootstrap with code 0. `exit` honors `expect_generation` like the other commands.

  API mapping: `BootstrapHandle.stop(expect_generation=None, wait=True, timeout=15.0)` sends `stop` and, when waiting, returns once the state file shows status `stopped`. New `BootstrapHandle.shutdown(wait=True, timeout=15.0)` sends `exit` and, when waiting, returns once the bootstrap process is gone (`bootstrap_alive()` false). Both raise `BootstrapError` on timeout for launched and attached handles alike, never `subprocess.TimeoutExpired`. `FleetManager.stop(name, keep_bootstrap: bool = False)` uses `shutdown` by default and `stop` when `keep_bootstrap` is true. `FleetManager.stop_all()` (emergency, unordered) and `FleetManager.shutdown()` (ordered, F11) use `shutdown`. `FleetManager.restart(name)` on a service whose bootstrap is dead resurrects it from the `meta.json` resurrection record (the same code path the health loop uses), so stop then restart works. `BootstrapProcessProxy.terminate()/kill()` use FIFO `stop` (the bootstrap must survive for the next `spawn`).

  `state.json` schema for v0.3.0 (written only by the bootstrap, atomically; this replaces fleet §4.1's schema block and the current code's keys):

  | Field | Type | Meaning |
  |---|---|---|
  | `bootstrap_pid` | int | pid of the bootstrap |
  | `status` | `"running"`, `"held-dead"`, `"stopped"`, `"backoff"` | daemon status |
  | `daemon` | object or null | `{"pid": int, "pgid": int, "start_jiffies": int or null, "generation": int}` of the current or last incarnation; null only before the first spawn |
  | `generation` | int | same as `daemon.generation`; 0 before the first spawn (duplicated at top level for cheap reads) |
  | `respawn` | `"auto"` or `"hold"` | respawn policy |
  | `restarts` | int | always `generation - 1` once generation is at least 1, else 0 |
  | `argv` | list of strings | the stored daemon argv (F2) |
  | `config_hash` | string or null | opaque tag given at launch (F12) |
  | `reaped` | list of ints | most recent 100 reaped pids |
  | `last_exit` | object or null | `{"code": int or null, "signal": int or null, "at": float, "generation": int}` of the most recent daemon death, any mode, any cause |
  | `held_exit` | object or null | equals `last_exit` while status is `held-dead`, else null |
  | `respawn_at` | float or null | epoch time of the scheduled respawn while status is `backoff`, else null |
  | `launch_env_hash` | string | sha256 hex of the sorted launch environment as JSON (fleet §4.3 env-fixity record, for diagnostics only; adoption compares `config_hash`, F12) |

  Removed versus the current code: `daemon_pid`, `daemon_start` (moved into `daemon`), `spawned` (F2), `stopping`. Readers (`BootstrapHandle`, `FleetManager`, the proxy, the health loop) are updated in the same change; no back-compat shim (no external consumers).
#### 5.2.2 F1 Auto-respawn backoff

Fixes R2; resolves cold-read 5, 6. Only an unrequested daemon death counts: a death reaped while status is `running` and no commanded cycle (`restart`, `stop`, `exit`, or a CAS-guarded command from the daemon itself) is in progress. Commanded cycles respawn immediately and leave the counter unchanged. For an unrequested death in `auto` mode: the bootstrap group-kills the dead daemon's process group (fleet §3.1), then schedules the respawn after `delay = min(0.5 * 2**k, 30.0)` seconds, where `k` is the number of consecutive quick deaths including this one (a quick death means the daemon lived less than 10.0 s by `time.monotonic()`); a death that is not quick sets `k = 0`, so its delay is 0.5 s. While waiting, the bootstrap keeps serving FIFO commands and signals (the wait is the `select` timeout, never `sleep`), and the state file shows status `backoff` with `respawn_at` set. During backoff, `restart` and `spawn` spawn at once and cancel the wait; `stop` cancels the wait and records `stopped`; `exit` cancels and exits. An `execvp` failure (child exits 127) is an unrequested quick death like any other. The fleet status model (fleet §6) maps `backoff` to `error`.
#### 5.2.3 F2 FIFO `spawn` semantics

Fixes R3; resolves cold-read 9. `spawn` no longer forks an extra child alongside the daemon; the extra-child behavior and the `spawned` key are removed. `spawn` follows the fleet command × state matrix. When `spawn` actually starts a daemon and carries `"argv": [...]` (list of strings, whole line under 4096 bytes), that argv replaces the stored daemon argv (`state.json` `argv`) and is used by every later respawn of that bootstrap. A `spawn` that is a no-op (daemon already running, or generation mismatch) changes nothing, argv included. `BootstrapHandle.spawn(argv: list[str] | None = None, expect_generation: int | None = None, wait: bool = True, timeout: float = 10.0) -> int | None` returns the new incarnation's daemon pid when it waits and a daemon started, else `None`. Bootstrap resurrection uses `meta.json` `daemon_cmd`, so a custom argv does not survive the bootstrap's death; the docstring says so.
#### 5.2.4 F3 Working directory

Fixes R1 part. `BootstrapHandle.launch(..., cwd: str | Path | None = None)` and `FleetManager.launch(..., cwd: str | Path | None = None)` start the bootstrap in `cwd` (default: the caller's cwd, today's behavior); the daemon inherits it. `FleetManager` records `cwd` in `meta.json` (absolute path or `null`) as part of the resurrection record. Per-child environment stays as the fleet spec has it: fixed at launch, delta via `env`.
#### 5.2.5 F4 Work-order hygiene

Fixes R42, R44. In this cycle's DAG no two tasks in the same wave own the same file; tasks that edit one file are chained. `valid.selfrestart.e2e` depends on `mech.bootstrap.respawn-fifo-env`.
#### 5.2.6 F5 Environment facts in work orders

Fixes R45. Work orders state: the executor provides a venv at a stated path with the package installed editable and the `dev` extra; no `.venv` is tracked; optional `pisces` is used via `PYTHONPATH=/home/claude/pisces` when present.
#### 5.2.7 F6 Malformed FIFO input

A FIFO line that is not valid UTF-8, not valid JSON, not a JSON object, or 4096 bytes or longer is discarded with a warning; it never propagates out of `Bootstrap.run()`.
#### 5.2.8 F7 Folded into F0

F7 is folded into F0 (stop and shutdown timeouts raise `BootstrapError`).
#### 5.2.9 F8 MCP schema details

Fixes R41. `tool_from_callable` writes `"default": <value>` for every parameter whose default is JSON-serializable (`json.dumps` succeeds); non-serializable defaults are omitted. An unannotated parameter keeps the empty schema `{}` and is not an error: `hearthphoenix mcp MODULE:CLASS` must wrap arbitrary objects, and a schema-generation error would make unannotated code unservable. This rejects the work order's "schema-gen error" expectation.
#### 5.2.10 F9 Pipe transport under a bootstrap.

(Superseded by F17, owner decision 2026-12-22: instead of raising, the lifecycle warns and switches that worker to the socket transport on a Unix socket in the service run dir. The original rule follows.) `BootstrapLifecycle.spawn(cmd, config)` raises `ValueError("pipe transports cannot run under a bootstrap")` when `config["HEARTH_PHOENIX_TRANSPORT"]` is `pipe` or `pipe_adapter`, because the bootstrap routes daemon stdio to `bootstrap.log`.
#### 5.2.11 F10 Superseded incarnations are not crashes

Resolves cold-read 19; amends fleet §4.3 "Supervisor's code does not change". `BootstrapProcessProxy` gains a read-only attribute `superseded: bool`, true when `poll()` reports exit only because the observed generation moved past the pinned one while a daemon is running. The Supervisor's monitor loop checks `getattr(proc, "superseded", False)`: when true it logs at INFO, records no crash, does not call `rollback_and_restart`, and calls `lifecycle.spawn(cmd, config)` (which takes the adoption attach path) to bind the new incarnation. Direct-Popen workers never set the attribute, so their behavior is unchanged.
#### 5.2.12 F11 Ordered shutdown and policy owners

Resolves cold-read 21. `FleetManager.shutdown()` moves every `hold`-mode service whose `owner.lock` names a live procid to the end of the order (after all other services, ascending priority among themselves), so a supervisor service stops before the worker it owns and never respawns it mid-shutdown. Docs also tell operators to give a supervisor service a lower priority number than its worker service.
#### 5.2.13 F12 Adoption compares a config hash, not the environment

Resolves cold-read 7. `BootstrapLifecycle` computes `config_hash = sha256(json.dumps(config, sort_keys=True))` over the transport `config` dict it was given (not the ambient environment) and passes it at launch: `BootstrapHandle.launch(..., config_hash: str | None = None)` forwards it as bootstrap CLI flag `--config-hash H`, which the bootstrap writes to `state.json`. Every adoption path (attach, held-dead or stopped spawn) first compares the stored `config_hash` with the new one; on mismatch the lifecycle shuts the bootstrap down (F0 `exit`) and launches a fresh one. Ambient environment differences between supervisor processes therefore never break zero-downtime adoption, and a changed transport config never attaches to a worker on the old settings.
#### 5.2.14 F13 Owner-lock token

Resolves cold-read 11. `owner.lock` holds `{"pid", "start_jiffies", "token"}` where `token` is a uuid4 hex generated per `BootstrapLifecycle` instance. A claim is refused when the recorded procid is alive and the token differs, even inside one process; it succeeds when the procid is dead (stale) or the token matches (re-claim by the same instance). `watch.lock` uses the same helper with a per-`FleetHealthLoop` token.
#### 5.2.15 F14 Health loop and bootstrap backoff

(Items (c) and (d) are superseded by F16, owner decision 2026-12-22: crash loops climb the recovery ladder instead of stopping until an operator acts. (a) and (b) stand, with (b) counting only deaths recorded as `died`.) Resolves cold-read 4; amends fleet §4.5. For an `auto`-mode service: (a) while `state.json` status is `backoff`, the loop records `unhealthy` in `health.json` and issues no restart (the bootstrap is already handling it); (b) the loop counts crashes into its `CrashLoopDetector` as: each restart it issues, plus each generation increase it observes that it did not cause (an unrequested respawn), counting the generation delta; (c) on reaching the crash-loop threshold (3 in 600 s) the loop marks the service `degraded` and sends a CAS-guarded FIFO `stop`, so the bootstrap stops respawning; (d) the existing re-arm rule (any observed generation change while degraded clears it) then fires only on an operator `restart`/`spawn`, because a stopped daemon has no unrequested respawns. Grace after generation changes and counter resets stay as the fleet spec says.
#### 5.2.16 F15 Interrupted updates

Resolves cold-read 2, 3. `Supervisor.update()` writes an intent marker `update.intent` (JSON `{"source": str, "pid": int, "started_at": float}`, atomic) in the snapshot directory before it stops the old worker, and deletes it after the commit or rollback decision completes, on every exit path including exceptions. `Supervisor.start()` checks for the marker before spawning: if present and a safe snapshot exists, it calls `self.lifecycle.reset()`, restores the safe version over `worker_path`, deletes the marker, logs a WARNING, and then spawns. `WorkerLifecycle.reset()` is a new method, a no-op for direct workers; `BootstrapLifecycle.reset()` stops the daemon (CAS make-it-stop) if the bootstrap is alive, so the next `spawn` starts the restored code instead of attaching to an unvalidated incarnation. Worker-path replacement (update and rollback) for directories becomes atomic: copy into a sibling temp directory, rename the current target to `<name>.hp-prev`, rename the temp directory to the target, then delete `<name>.hp-prev`; files keep using `os.replace`.

#### 5.2.17 F16 Autonomous recovery ladder

Owner decision, 2026-12-22. No step at runtime waits on a human: a person may never come, so every recovery decision is made ahead of time, here. Five principles govern it. (1) Make the best choice from what is observable. (2) Never repeat the same failing action indefinitely; when an action fails, escalate to a different one. (3) Every recovery action is checkpointed, recorded and reversible. (4) Sensible behavior needs no configuration; configuration may override or reorder. (5) Emit events for whoever is watching, a person or an agent, and depend on none of them. F16 supersedes F14 (c) and (d) (degraded plus a FIFO `stop` until an operator restarts) and the Supervisor's terminal `unrecoverable` state.

**Engine (new module `hearthphoenix/recovery.py`, pure logic plus two small I/O helpers).**

```python
class FailureClass(str, Enum):
    NOT_FOUND = "not_found"      # exit 126/127, or spawn raised ENOENT/EACCES
    POST_CHANGE = "post_change"  # failure within post_change_window of a deliberate change
    QUICK_DEATH = "quick_death"  # died after less than quick_death seconds of uptime
    UNHEALTHY = "unhealthy"      # process alive, health checks failing
    LATE_DEATH = "late_death"    # any other death

@dataclass(frozen=True)
class Failure:
    at: float                    # epoch seconds
    exit_code: int | None
    signal: int | None
    uptime: float | None         # seconds the incarnation ran, None if unknown
    alive: bool                  # process still running (health failure)
    since_change: float | None   # seconds since the last deliberate change, None if none known
    spawn_errno: int | None = None

def classify(f: Failure, policy: RecoveryPolicy) -> FailureClass
```

`classify` applies these rules in order: exit code 126 or 127, or `spawn_errno` in (ENOENT, EACCES), gives NOT_FOUND; `since_change` not None and at most `post_change_window` gives POST_CHANGE; `alive` gives UNHEALTHY; `uptime` not None and below `quick_death` gives QUICK_DEATH; otherwise LATE_DEATH. A deliberate change is an update (Supervisor), a launch or relaunch with a different resurrection record (fleet), or an operator restart; a death the host itself commanded is never a failure.

`RecoveryPolicy` (frozen dataclass, built by `RecoveryPolicy.from_config(dict | None, *, source: str)`) holds, with defaults: `ladder = ("restart", "rollback", "older", "clean", "quarantine")`, `restart_tries = 3`, `stable_after = 300.0`, `quick_death = 10.0`, `post_change_window = 120.0`, `reprobe_interval = 600.0`, `max_older = 3`, `on_degraded: list[str] | None = None` (hook argv), plus host-specific `clean_cmd: list[str] | None` (fleet) and `clean_paths: list[str]` (Supervisor). `from_config` never raises: an unknown key, a wrong type, a negative number, an unknown rung or a ladder without `quarantine` logs one WARNING naming the key and the value used instead and uses the default for that key (`quarantine` is appended when missing so the ladder always ends somewhere that stops spending effort).

`Ladder(policy, state: dict | None = None)` is a state machine. `ladder.on_failure(f: Failure, available: Callable[[str], bool]) -> Decision` returns `Decision(action: str, rung: str, attempt: int, failure_class: FailureClass, events: list[dict])`. Entry rung by class: NOT_FOUND and POST_CHANGE enter at `rollback` (repeating the same missing binary or the same new change is pointless); the other classes enter at `restart`. The ladder never moves down on a failure. Within a rung, `restart` allows `restart_tries` attempts (the host applies its backoff), `older` allows one attempt per older checkpoint up to `max_older`, and every other rung allows one attempt. A rung whose attempts are used up, or that `available(rung)` reports the host cannot perform (no checkpoint for `rollback`/`older`, nothing to clean for `clean`), is skipped with a `rung_skipped` event and the next rung is tried. `quarantine` is always available. `ladder.on_stable(uptime)` called by the host once an incarnation has run healthy for `stable_after` resets the ladder to the bottom and emits `recovered`. `ladder.on_change()` (deliberate change) resets it and emits `rearm`. `ladder.state()` returns a JSON-safe dict that round-trips through the constructor; hosts persist it so a restarted host resumes on the same rung.

Quarantine: the host stops respawning and records `quarantined_since`. `ladder.reprobe_due(now) -> bool` is true every `reprobe_interval` seconds. On a due reprobe the host makes one trial with its last known good checkpoint; for NOT_FOUND it first checks that the command's executable now resolves (`shutil.which` or path exists) and skips the trial (event `reprobe_skipped`) when it does not. A trial that stays healthy for `stable_after` calls `on_stable` (recovered); a trial that fails stays in quarantine until the next reprobe. A deliberate change re-arms at once.

Events: `failure`, `escalate`, `rung_skipped`, `quarantine`, `reprobe`, `reprobe_skipped`, `recovered`, `rearm`. Each event is a dict `{"event", "at", "service", "rung", "attempt", "failure_class", "detail"}`. `emit(events, *, events_path, policy, service, cwd)` appends each as one JSON line to `events_path` (kept to the last 1000 lines), logs it at WARNING (INFO for `recovered`/`rearm`) on logger `hearthphoenix.recovery`, and, when `policy.on_degraded` is set, starts the hook once per event with env `HP_EVENT=<json>` and cwd `cwd`, detached in its own session, stdio to the events file's directory `hook.log`, without waiting; a hook that cannot start logs a WARNING and changes nothing else. The hook is reaped by the host's existing reaping (bootstrap subreaper) or by a 10 s background waiter thread.

**Fleet host (FleetHealthLoop, auto mode).** Checkpoints: whenever `FleetManager.launch` writes a `meta.json` whose resurrection record (`daemon_cmd`, `env`, `cwd`, `config_hash`, `respawn`) differs from the current one, the current record is pushed onto `meta.history.json` (newest first, at most 5) and the change time is stored as `meta.json` `changed_at`. Rungs: `restart` is the bootstrap's own F1 backoff respawn plus the loop's CAS restart for unhealthy-but-alive daemons; `rollback` writes the newest history record back as `meta.json` (pushing the failing record onto history so the step is reversible) and relaunches the service through the resurrection path (F0 `exit`, then launch); `older` walks further history records; `clean` runs `clean_cmd` (cwd the service's cwd, 60 s timeout) when set, then does a fresh bootstrap relaunch from the current record, and is unavailable only when there is neither a `clean_cmd` nor a live bootstrap to replace; `quarantine` sends a CAS-guarded FIFO `stop` and the loop reprobes with a FIFO `spawn`. Failures counted: each generation increase the loop did not cause whose `last_exit.cause` is `died`, each failed restart, each dead bootstrap. `health.json` gains `status` value `quarantined` and a `recovery` object (the ladder state); `degraded` now means "above the restart rung". Ladder state lives in `<service>/recovery.json`; events in `<service>/events.jsonl`. Policy source: `meta.json` `recovery` over fleet root `fleet.json` `recovery` over defaults. Hold-mode services: the loop only reports; the Supervisor runs the ladder.

`state.json` `last_exit` gains `"cause": "died" | "commanded"` (amends F0): `commanded` when the bootstrap killed the daemon because of a FIFO command or SIGTERM, `died` otherwise. Every reader that counts crashes counts only `died`, so an operator stop, restart or exit is never a crash (closes the gap where an operator restart counted toward the limit).

**Supervisor host.** The monitor loop replaces the crash detector's give-up path with a `Ladder`. Rungs: `restart` spawns the current code again; `rollback` restores the safe snapshot over `worker_path` and spawns; `older` restores, newest first, snapshots that were once promoted (snapshot metadata gains `promoted_at: list[float]`; promotion appends) other than the current safe one, up to `max_older`; `clean` deletes the contents of each `clean_paths` entry (never the paths themselves, never outside the paths) and spawns, unavailable when `clean_paths` is empty; `quarantine` sets state `quarantined` (replaces `unrecoverable`, which is no longer emitted), leaves no worker running, and reprobes by spawning the safe snapshot on schedule. A successful `update()` is a deliberate change (`on_change`). `Supervisor(..., recovery: dict | None = None)` takes the policy; `crash_threshold`/`crash_window` stay accepted and map onto `restart_tries` and the class windows with a DeprecationWarning. `status()` gains `"recovery": ladder.state()`. Ladder state persists to `<snapshot_dir>/recovery.json`; events to `<snapshot_dir>/events.jsonl`. Under `BootstrapLifecycle` (hold mode) the Supervisor is the only ladder owner; quarantine uses the lifecycle's CAS stop.

**Bootstrap alone (auto mode, nothing above it).** F1 backoff stays the restart rung. Amends F1: after 10 consecutive quick deaths (or 3 consecutive NOT_FOUND exits), the bootstrap's backoff interval becomes `--reprobe-interval` seconds (default 600) instead of the 30 s cap; status stays `backoff`, `respawn_at` shows the next try, and the switch is logged to `bootstrap.log`. A run that survives `quick_death` resets to the normal schedule. This keeps a standalone bootstrap from spinning forever at 30 s without needing a health loop.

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

## 6. Workstream W: worker side

### 6.1 Endpoints (new module `hearthphoenix/worker/endpoints.py`)

```python
HealthFn = Callable[[], HealthResult]
MessageFn = Callable[[str, dict[str, Any]], dict[str, Any]]

class WorkerEndpoint(ABC):
    def start(self, health_fn: HealthFn, request_shutdown: Callable[[], None],
              message_fn: MessageFn | None = None) -> None: ...   # returns after serving threads start
    def stop(self) -> None: ...                                    # idempotent; releases sockets/files

def endpoint_from_env(env: Mapping[str, str] | None = None) -> WorkerEndpoint: ...
```

`endpoint_from_env` reads `HEARTH_PHOENIX_TRANSPORT` (default `rest`) from `env` (default `os.environ`) and returns the endpoints below. (Amended by F17: the three `ValueError` cases in this table, a socket with neither path nor port, a file endpoint without a heartbeat path, and an unknown name, instead warn and use a default Unix socket, a default heartbeat file in the private runtime dir, and `rest`.)

| Transport name | Endpoint | Configuration read |
|---|---|---|
| `rest` | `HttpEndpoint` | host `127.0.0.1`, port `HEARTH_PHOENIX_REST_PORT` (default 9876) |
| `http_adapter` | `HttpEndpoint` | host and port from the URL in `HEARTH_PHOENIX_HTTP_BACKEND_URL` when set, else host `HEARTH_PHOENIX_HTTP_HOST` (default `127.0.0.1`) and port `HEARTH_PHOENIX_HTTP_PORT` (default 9876) |
| `socket`, `socket_adapter` | `SocketEndpoint` | Unix mode when `HEARTH_PHOENIX_SOCKET_PATH` is set; else TCP mode on `HEARTH_PHOENIX_SOCKET_HOST` (default `127.0.0.1`) and `HEARTH_PHOENIX_SOCKET_PORT`; neither set: `ValueError` |
| `file` | `FileEndpoint` | `HEARTH_PHOENIX_HEARTBEAT_PATH` (required), `HEARTH_PHOENIX_HEARTBEAT_INTERVAL` (float s, default 1.0) |
| `pipe`, `pipe_adapter` | `PipeEndpoint` | process stdin/stdout |
| `cli`, `cli_adapter` | `NullEndpoint` | nothing |
| anything else | `ValueError` naming the value and the accepted list | |

Request semantics, identical across endpoints that carry requests:
- **Health request** (`GET /health`; JSON line `{"action":"health"}`): call `health_fn()`. Reply body (JSON object): `{"action": "health", "status": "healthy"|"unhealthy"|"degraded"|"crash_loop", "message": str}` where `status` is `HealthStatus.value`. HTTP status 200 when HEALTHY, else 503.
- **Shutdown request** (`POST /shutdown`; JSON line `{"action":"shutdown"}`): reply `{"action": "shutdown", "status": "shutting_down"}`, then call `request_shutdown()` after the reply is written.
- **Message request** (`POST /invoke` with body `{"action","payload"}`; any other JSON line with an `action`): when `message_fn` is set, reply `{"action": "response", "payload": message_fn(action, payload)}`; when it raises, reply `{"action": "error", "payload": {"reason": str(exc)}}`; when unset, reply `{"action": "error", "payload": {"reason": "no_handler"}}`. HTTP status is 200 for every reply that is valid JSON, 400 for an unparseable body, 404 for an unknown path.
- Malformed JSON lines get `{"action": "error", "payload": {"reason": "invalid_json"}}` and the connection or stream continues.

Per endpoint:
- `HttpEndpoint`: `http.server.ThreadingHTTPServer` with `daemon_threads = True` and `allow_reuse_address = True`, served from a daemon thread; logs through `logger`, never to stderr per request. `stop()` calls `shutdown()` and `server_close()`.
- `SocketEndpoint`: in Unix mode removes a stale socket file before bind (TCP mode sets `SO_REUSEADDR`); accepts connections on a daemon thread; each connection handled on its own daemon thread, reading newline-delimited requests until EOF; `stop()` closes the listener and, in Unix mode, unlinks the path.
- `FileEndpoint`: a daemon thread writes `{"status": "ok"|"unhealthy", "pid": int, "ts": float, "message": str}` atomically (temp file in the same directory, then `os.replace`) every interval; `"ok"` iff `health_fn()` is HEALTHY. Writes once synchronously inside `start()` so the first check after start can pass. `stop()` stops the thread and removes the file.
- `PipeEndpoint`: on `start()`, duplicates file descriptor 1 for the protocol channel and then points descriptor 1 (and `sys.stdout`) at descriptor 2, so ordinary prints from the worker go to stderr and cannot corrupt the protocol. Reads `sys.stdin.buffer` line by line on a daemon thread; writes each reply as one line plus flush on the duplicated descriptor; EOF on stdin calls `request_shutdown()` (the supervisor closed the pipe).
- `NullEndpoint`: does nothing.

### 6.2 `WorkerApp` (`hearthphoenix/worker/app.py`)

Public API (existing decorators kept; additions marked new):

```python
class WorkerApp:
    def health_check(self, fn): ...        # fn() -> HealthResult | bool | dict | None
    def run(self, fn): ...                 # fn() -> None, runs in the main thread
    def shutdown(self, fn): ...            # fn() -> None, called at most once
    def on_message(self, fn): ...          # new: fn(action: str, payload: dict) -> dict
    @property
    def stopping(self) -> threading.Event: ...   # new: set once shutdown begins
    def start(self) -> NoReturn: ...
```

Health normalization (one function, unit-tested): `HealthResult` is used as is; `True`/`None` → HEALTHY; `False` → UNHEALTHY; a dict with key `status` → HEALTHY iff the value is `"ok"` or `"healthy"`, else UNHEALTHY, with the dict as JSON in `message`; a dict without `status` → HEALTHY; an exception → UNHEALTHY with the exception text. With no registered health function, health is HEALTHY with message `"ok"`. Regardless of any registered health function, once `stopping` is set every health result is UNHEALTHY with message `"stopping"`.

`start()` sequence:
1. Install SIGTERM and SIGINT handlers (main thread).
2. `endpoint = endpoint_from_env()`; `endpoint.start(health, request_shutdown, message_fn)`.
3. Raise `RuntimeError` if no `@run` function (after stopping the endpoint).
4. Call the run function.
5. On normal return: stop the endpoint, run the shutdown function if not yet run, `sys.exit(0)`. On an exception that is an instance of `Exception`: log it, stop the endpoint, run the shutdown function if not yet run, `sys.exit(1)`. `SystemExit` and `KeyboardInterrupt` are not caught as errors: the endpoint is stopped (in a `finally`) and the exit propagates with its own code, so a SIGTERM shutdown exits 0.

Shutdown path: the signal handler sets `stopping`, runs the shutdown function once (exceptions logged, not raised), stops the endpoint, and raises `SystemExit(0)` in the main thread, which ends the run function. A remote shutdown request (`request_shutdown`) sends SIGTERM to the worker's own pid, so every shutdown takes the same path. A cooperative run function may instead poll `app.stopping`.

The discarded-transport bug (R37, N-A) and the ignored-SIGTERM bug (R38) are fixed by this section; the adapter transport names (R32) are handled by §6.1.

### 6.3 `install_graceful_shutdown(handler, timeout: float | None = None)` (`worker/signals.py`)

Unchanged behavior when `timeout` is `None`. With a timeout, a daemon `threading.Timer` started in the signal handler calls `os._exit(1)` if the handler has not finished within `timeout` seconds (fixes R39 by implementing the documented forced termination as an option).

## 7. Workstream S: supervisor and lifecycle

### 7.1 S1 Operation lock

Fixes R6. `Supervisor` gains `self._op_lock = threading.RLock()`. `start()`, `update()`, `stop()` and `reconfigure()` each hold it for their whole duration, so concurrent calls run one after another. The existing `self._lock` still guards state fields; lock order is always `_op_lock` then `_lock`. The monitor thread never takes `_op_lock` (it continues to skip work while state is `updated` or `rolling_back`). No lifecycle call (`spawn`, `kill`, `rollback_and_restart`, `reset`, `await_healthy`) and no transport hook is made while holding `_lock`; `_lock` is held only to read or write fields, because a `BootstrapLifecycle` call can block for seconds.
### 7.2 S2 Every update result carries a health result

Fixes N-B. `update()` always returns `{"success": bool, "action": str, "state": str, "health": HealthResult}`. Actions: `commit`; `rollback` (rollback healthy); `rollback-failed-recovered` (cold restart succeeded; `health` is the failed rollback result); `rollback-failed` (`health` is the failed rollback result). `state` is the supervisor's actual state after the call.
### 7.3 S3 `update()` requires a worker path.

(Amended by F17: `update()` first derives `worker_path` from the worker command with a WARNING, and raises only when nothing can be derived.) `update()` raises `ValueError("update() requires worker_path")` when `worker_path` is `None`, before touching the running worker (today it would restart the unchanged command and report a misleading result).
### 7.4 S4 `start(wait_healthy: bool = False, timeout: float = 10.0)`

Fixes R5 by option. With `wait_healthy=True`, after spawning, `start()` waits through `lifecycle.await_healthy` with the configured health check (or the transport's); if unhealthy it stops the worker, resets to `cold`, and raises `RuntimeError` with the health message. Default behavior is unchanged.
### 7.5 S5 Pipes for pipe transports

Fixes R31. `WorkerLifecycle.spawn(cmd, config)` passes `stdin=subprocess.PIPE, stdout=subprocess.PIPE` (bytes mode, default buffering) when `config.get("HEARTH_PHOENIX_TRANSPORT")` is `pipe` or `pipe_adapter`; stderr follows `log_mode`. Otherwise unchanged.
### 7.6 S6 Idempotent kill

Fixes R15. `WorkerLifecycle.kill(proc, graceful_timeout)` returns `True` without signalling when `proc.poll()` is not `None`. The precondition that raised `ContractViolationError` is removed.
### 7.7 S7 State names follow the code

Decides R7 and R8: `cold`, `running`, `updated`, `rolling_back`, `degraded`, `unrecoverable`. Docs change, code does not. (`unrecoverable` is superseded by F16: the ladder's terminal state is `quarantined`, which reprobes and re-arms, and `unrecoverable` is no longer emitted.)
### 7.8 S8 No orphan worker after stop.

`Supervisor.stop()` must leave no live worker even when called while the monitor thread is mid-restart: after joining the monitor thread, `stop()` re-checks `self._proc` and kills any worker started during the join.

### 7.9 S9 Process groups for direct workers

Resolves cold-read 20. `WorkerLifecycle.spawn` starts the worker with `start_new_session=True`; `WorkerLifecycle.kill` sends SIGTERM to the worker's process group (`os.killpg(proc.pid, ...)`), waits `graceful_timeout`, then SIGKILL to the group, and treats `ProcessLookupError` as already gone. A worker's own helper processes therefore never outlive a hotswap.
### 7.10 S10 Log handle hygiene

Resolves cold-read 24. With `log_mode="file"`, `spawn` closes its copy of the log file handle right after `Popen` returns.
### 7.11 S11 Transport parser tolerance

Part of §13. `FileTransport`, `SocketTransport` and `PipeTransport` treat `"ok"` and `"healthy"` as healthy. `RestTransport.health_check` catches `urllib.error.HTTPError` before `URLError`: it parses the JSON body when possible, maps its `status` to `HealthStatus` (unknown values map to UNHEALTHY), keeps `message` from the body, and leaves the transport marked connected, because the worker answered.
## 8. Workstream D: daemon wrapper and adapters

### 8.1 D1 Default lifecycle

Fixes R23, N-C. `DaemonWrapper.__init__` gains `manage_daemon: bool = True`. When `manage_daemon` is true and `lifecycle` is `None`, the wrapper creates `WorkerLifecycle()`. When false, no daemon is started or killed (attach to an external daemon) and state is driven by backend health alone (D2). `Supervisor.wrap_daemon(...)` therefore produces a wrapper that starts its daemon.
### 8.2 D2 Backend health drives state

Fixes R24, R25; matches AGENTS key decision 2. The monitor thread runs whenever the wrapper is started (also with `manage_daemon=False`). Every `health_interval` seconds (constructor param, default 5.0) it evaluates backend health: the custom `health_check` if given, else `backend.health_check(timeout=2.0)`. After `unhealthy_threshold` (default 3) consecutive non-HEALTHY results the state becomes `degraded`; the first HEALTHY result returns it to `running`. Daemon death handling (restart, crash loop, `unrecoverable`) is unchanged and takes precedence; `unrecoverable` is never left automatically. (Superseded by F16: daemon death runs the recovery ladder, whose terminal state `quarantined` reprobes and is left automatically by a stable trial.) `status()` keeps its current keys and adds `consecutive_health_failures`.
### 8.3 D3 HTTP adapter server

Fixes R27, R28. `HttpAdapter` frontends use `ThreadingHTTPServer` (`daemon_threads = True`) and a handler subclass created per adapter instance (`type(f"_Handler_{id(self)}", (_RequestHandler,), {"adapter": self})`), so two frontends in one process each answer only their own requests.
### 8.4 D4 Frontend health

Fixes N-D. `GET /health` on an HTTP frontend reports backend health only when that adapter has a `backend_url`; otherwise it reports the frontend's own liveness: 200 with `{"status": "healthy", "message": "frontend running"}`.
### 8.5 D5 Direction coercion

Fixes R33 in code as well as docs. Every adapter constructor accepts `InterfaceDirection` or its string value (`"frontend"`, `"backend"`, `"bidirectional"`); strings are converted with `InterfaceDirection(value)`; any other value raises `ValueError` (superseded by F17: it warns and uses that adapter's default direction).
### 8.6 D6 CLI adapter is backend-only

Fixes R30 part. `CliAdapter`'s default direction becomes `BACKEND`; constructing it with `FRONTEND` or `BIDIRECTIONAL` raises `ValueError("CliAdapter supports BACKEND only")` (superseded by F17: it warns and uses `BACKEND`). The `NOT_IMPLEMENTED` frontend path is removed.
### 8.7 D7 Pipe adapter frontend and backend binding

Fixes R30 part, R31 part. `PipeAdapter`'s default direction becomes `BACKEND`. With `FRONTEND` or `BIDIRECTIONAL`, `start()` begins a frontend loop on a daemon thread that reads JSON lines `{"action","payload"}` from `in_stream` and writes `{"action","payload"}` reply lines to `out_stream` (constructor params, defaults `sys.stdin.buffer` and `sys.stdout.buffer`), calling the registered request handler; EOF ends the loop. `DaemonWrapper.start()` calls `backend.set_process(proc)` after spawning when the backend has `set_process`, and does the same after each restart.
### 8.8 D8 Request admission limit

Fixes R29. `InterfaceRegistry` wraps each frontend's request handler with an in-flight counter whose capacity is the `queue_size` passed to `InterfaceRegistry.register(adapter, queue_size=100)` for that frontend. A request arriving while `capacity` requests are in flight is rejected at once with `Message(action="error", payload={"reason": "queue_overflow"}, metadata={"source": name, "error_code": "QUEUE_OVERFLOW"})` and counted; `InterfaceRegistry.overflow_count(name) -> int` reports the count. `BoundedQueue` and `enqueue_request` stay for API compatibility. Docs describe the behavior as "rejects new requests at capacity", not FIFO eviction, because in-flight synchronous requests cannot be evicted.

## 9. Workstream C: contracts and capabilities

### 9.1 C1 Several methods per operation

Fixes R11. `WorkerContract._contracts` becomes `dict[Operation, list[Callable]]`, filled in definition order by walking the class MRO from base to subclass and each class's `__dict__` in order (a subclass method with the same name replaces the inherited one in place). `get_contract(op)` returns the first bound method (unchanged signature); new `get_contracts(op) -> list[Callable]` returns all bound methods. Discovery reports each operation label once. An operation is verified only if every registered method passes its existing per-method verification.
### 9.2 C2 Scanner coverage

Fixes R13. Everywhere the capability scanner accepts `ast.FunctionDef` it also accepts `ast.AsyncFunctionDef`. `serialize`/`deserialize` are recognized as `STATE_SERIALIZATION` method names in addition to the existing names.
### 9.3 C3 Undeclared operations stay `UNKNOWN`

Decides R10. `UNKNOWN` means "not checked", which is the truth for an operation the worker did not declare and the verifier did not test. Docs, API.md and `NOTES/contract_integration_tests.md` change; code and `tests/integration/test_contract_integration.py` keep `UNKNOWN`, and that test's comment changes from "implementation behavior" to a statement of this decision.
### 9.4 C4 Docs follow code

for R9 (missing health/hotswap capability gives `UNKNOWN`), R12 (`DowngradeEngine.apply`, failure names `health_500` and `crash_during_transfer` as coded), R14 (crash loop at `>= threshold`), R19 (predicates are callables), R20 (`VerificationReport` fields as coded).

## 10. Workstream X: examples, end-to-end proof, docs

### 10.1 Examples

Every file in `examples/` is exercised by `tests/integration/test_examples.py`:
- Worker examples meant to run forever (`standalone_worker.py`, `http_worker.py`, `contract_worker.py`) are launched as subprocesses with an explicit transport environment, must pass a health check through the matching parent-side transport within 10 s, and must exit with code 0 within 5 s of SIGTERM.
- Self-contained demos (`supervised_hotswap.py`, `daemon_wrapper_example.py`) must exit 0 within 60 s with no stray process. `supervised_hotswap.py` must show a committed healthy update and a rolled-back unhealthy update. `daemon_wrapper_example.py` reads status as a dict (fixes R34) and uses enum directions.
- `examples/self_restart_daemon.py` is added per fleet spec §4.8.
- Examples use only documented, existing API (fixes R17: `HealthResult(status, message)`, no `details`/`latency`).

### 10.2 Documentation reconciliation

One task, run last, rewrites every stale statement found by the recon so the docs describe the code at cycle end: `AGENTS.md` (module inventory, status, env vars, CLI, principles, the logging-location change of fleet §4.1), `README.md`, `readme-docs/API.md`, `USAGE.md`, `ARCHITECTURE.md`, `PLAN.md` and `PHASE2_CHECKLIST.md` status notes (the checklist's string `@contract("stop")` example is corrected to `@contract(Operation.STOP)`), `design/bootstrap-subreaper-design.md` addendum, `NOTES/open_questions_resolved.md`, and a one-line "historical backup, not maintained" header on `readme-docs-backup/README.md`. Every docs row of §16 is covered. Every code sample in `README.md` and `readme-docs/*.md` that is marked runnable is extracted and executed by `tests/test_docs_examples.py` (blocks fenced as ```python that start with the comment `# doctest: run`); other blocks are illustrative and say so.

## 11. Workstream X (cont.): packaging and release

- Version `0.3.0` (minor bump required by fleet spec §4.6).
- `[project.scripts] hearthphoenix = "hearthphoenix.cli:main"`; `hearthphoenix/__main__.py`.
- `dev` extra: `pytest>=7.0`, `pytest-asyncio>=0.21`, `pytest-timeout>=2.1`, `build>=1.0`.
- `[tool.pytest.ini_options]`: `timeout = 300`, `asyncio_default_fixture_loop_scope = "function"`, existing `slow` marker.
- `[tool.hatch.build.targets.sdist] include = ["hearthphoenix", "tests", "examples", "readme-docs", "README.md", "AGENTS.md", "pyproject.toml"]`, so the sdist never touches the dangling `agent-residents/` symlinks.
- No `pisces` extra (it is not on PyPI); docs state how to use it from a source checkout and that the tested commit is `928b8fe` (pisces 0.1.0).
- Release check (`tests/integration/test_packaging.py`, marked `slow`): build wheel and sdist into a temp dir with `python -m build`, install the wheel into a fresh venv created with `--system-site-packages` off, run `hearthphoenix --help`, `python -m hearthphoenix --help`, and import every name in `hearthphoenix.__all__`. Skips (not fails) when the network blocks building isolated environments, and says so in the skip reason; the executor then runs the same check with `--no-isolation`.
- `tests/test_package_surface.py` asserts the new public names (fleet §4.9a plus `WorkerEndpoint`, `endpoint_from_env`) are exported.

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

## 13. Semantic conventions

All of fleet spec §6, plus:
- **Wire formats**: as in §3 and §6.1; replies are single-line JSON objects terminated by `\n`, UTF-8.
- **Health vocabulary**: `HealthStatus` values `healthy`, `degraded`, `unhealthy`, `crash_loop` on the wire; the file heartbeat alone uses `"ok"` for healthy (observed protocol); parsers on the parent side accept both `"ok"` and `"healthy"` as healthy (S-chunk change to `FileTransport`, `SocketTransport`, `PipeTransport` parsing; small and backward compatible).
- **Times**: durations are float seconds; deadlines use `time.monotonic()`; persisted timestamps are `time.time()` epoch floats.
- **Signals**: graceful stop is SIGTERM, then SIGKILL after the stated grace period; exit code 0 for a requested shutdown.
- **Errors**: invalid arguments raise `ValueError`; bootstrap and fleet operational failures raise `BootstrapError`; contract violations raise `ContractViolationError`. Error messages name the offending value.
- **Ports**: tests never assume 9876 is free. Where the API takes a port the supervisor must know in advance (REST, `http_adapter`), tests get one from a shared helper `tests/helpers.py::free_port()` that binds a probe socket to port 0, reads the port and closes it (the small reuse race is accepted); where an API can bind port 0 itself and report the result (adapter frontends), tests use 0.

## 14. Scope

IS: everything in §§5 to 12.
IS NOT: fleet spec §7 out-of-scope items; continuous-integration configuration (would spend the owner's CI minutes; offered separately); adding a LICENSE file (legal text is the owner's call; `pyproject.toml` already declares MIT); changing `agent-residents/` (owner's records); updating the copy of this package inside the sync-swords plugin repo (separate repository; the report says the copy will be stale); Windows/macOS work.

## 15. Implementation phases and DAG

DAG file: `design/completion/completion-dag.json`, mode `validated`, assembled from this spec and the fleet DAG (fleet task ids, contracts and fixtures reused where unchanged). Work orders in `design/completion/work-orders/`.

Order:
1. **Phase 1**: T.
2. **Phase 2** (parallel): W, S, D, C, and fleet waves 1 to 2; then fleet waves 3 to 4. Edges: fleet `mech.lifecycle.proxy` and `mech.lifecycle.adoption` depend on S5 and S6 (lifecycle.py); D7's DaemonWrapper binding depends on S5; F9 lives in `mech.lifecycle.adoption`; F0's bootstrap side, F1, F2, F6 and F12's `--config-hash` flag live in the `mech.bootstrap.*` chain on `bootstrap.py`; F0's handle side, F3 and F12's `launch(config_hash=)` in `mech.handle.cas-api`; F0's fleet side, F3's `meta.json` field and F11 in the `svc.fleet.*` chain on `fleet.py`; F8 in `svc.herd.method-schemas`; F10, F12's comparison, F13 and F15's `BootstrapLifecycle.reset()` in the `mech.lifecycle.*` chain; F15's Supervisor side and `WorkerLifecycle.reset()` in the S chunk (S owns `supervisor.py` and `lifecycle.py`; F10's monitor-loop change is made by S as well, against the proxy attribute contract); F14 in `svc.health.policy`.
3. **Phase 3**: transport matrix test (needs W and S), examples (needs W, S, D, F), packaging (needs F's CLI).
4. **Phase 4**: docs reconciliation (needs everything).

### 15.1 File ownership by workstream (for assembly; one owner per file per wave)
- W: `hearthphoenix/worker/*`, `tests/test_worker_*.py`, `tests/integration/test_transport_matrix.py`.
- S: `hearthphoenix/supervisor.py`, `hearthphoenix/lifecycle.py`, `hearthphoenix/transports/*` (parser tolerance only), `tests/test_supervisor*.py`, `tests/test_lifecycle*.py`, `tests/test_transports/*`.
- D: `hearthphoenix/wrappers/daemon_wrapper.py`, `interface_registry.py`, `adapters/*`, their tests.
- C: `hearthphoenix/contracts.py`, `capabilities.py`, `tests/test_contracts*.py`, `tests/test_capabilities*.py`, `tests/integration/test_contract_integration.py` (comment only).
- F: the files named in the fleet work orders, re-split per F4.
- T: `tests/conftest.py`, `pyproject.toml` pytest section.
- X: `examples/*`, `tests/integration/test_examples.py`, `tests/integration/test_packaging.py`, `tests/test_docs_examples.py`, docs files, `pyproject.toml` project/build sections (after T's edit).
- `hearthphoenix/__init__.py`: one owner per wave; the packaging task does the final export pass.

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
| Crash loop: stop and wait for an operator | Replaced by the recovery ladder, owner decision | F16 |
| Missing or unset settings | Default, warn, proceed; hard error only to prevent damage | F17 |
| Cold-read findings 1 to 24 (`_cold_read_findings.md`) | F0, F1, F2, F10 to F15, S1, S9 to S11, §6.1, §6.2, D8, §12.3, §13 | §5.2, §6 to §13 |

## 17. Open questions

All decisions required to begin implementation have been resolved. Open questions will emerge from the first test run. They always do.

Resolved by the owner on 2026-12-22: crash-loop handling (formerly F14 c/d, degraded plus stop until an operator acts) is replaced by the autonomous recovery ladder (F16), and missing settings never block (F17).

Decisions made by the executor in the owner's absence, flagged for the owner's review in the final report: keeping `UNKNOWN` for undeclared operations (C3); backend health driving wrapper state (D2); the default directions of `PipeAdapter` and `CliAdapter` becoming `BACKEND` (D6, D7); FIFO `stop` keeping the bootstrap alive with a separate `exit` command (F0); the update intent marker and restore-on-start (F15); direct workers in their own process group (S9).
