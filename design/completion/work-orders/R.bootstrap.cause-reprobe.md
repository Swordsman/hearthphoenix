# Work Order: R.bootstrap.cause-reprobe

> Added 2026-12-22 to `design/completion/completion-dag.json` for spec 5.2.17 (F16) and 5.2.18 (F17), owner decision: no runtime step waits on a human. This file is the complete brief.

## Task
**ID**: `R.bootstrap.cause-reprobe`  
**Name**: Bootstrap death cause and long-interval reprobe  
**Size**: M  
**Depends on (already merged before you start)**: mech.bootstrap.backoff-exit

**Description**: Amend the bootstrap per spec 5.2.17: last_exit.cause (died|commanded) on every death record; after 10 consecutive quick deaths or 3 consecutive exit 126/127 the backoff delay becomes --reprobe-interval (default 600.0, also accepted by BootstrapHandle.launch(reprobe_interval=None) and forwarded only when set) until a run survives the quick-death threshold; log the switch to bootstrap.log. Update readers that count crashes (fleet_health) only if they break; the fleet ladder task does the full reader change.

## Acceptance Criteria
Stay within these criteria and the contracts below: no extra features or refactors.

1. cause commanded for stop/restart/exit/spawn-kill/SIGTERM, died otherwise: direct tests
2. long interval after 10 quick deaths and after 3 exit 127, reset after a surviving run: direct tests with a short reprobe interval
3. existing bootstrap tests still pass

## Artifacts you own (write only these)
- `hearthphoenix/bootstrap.py (death records, backoff)`
- `hearthphoenix/bootstrap_handle.py (launch reprobe_interval)`
- `tests/test_bootstrap_reprobe.py`

A parenthetical after a path says which part of a shared file is yours; keep other parts working. Do not edit `hearthphoenix/__init__.py`.

## Contracts

### contract:R.bootstrap.cause-reprobe->R.recovery.fleet
```json
{
 "id": "contract:R.bootstrap.cause-reprobe->R.recovery.fleet",
 "name": "Death cause and long-interval reprobe",
 "type": "behavioral",
 "type_signature": {
  "output": "bootstrap state.json last_exit.cause in {died, commanded}; after 10 consecutive quick deaths or 3 consecutive exit 126/127 the backoff delay becomes --reprobe-interval (default 600.0) until a run survives quick_death; logged to bootstrap.log",
  "input": "R.recovery.fleet builds on this exactly as stated, without inspecting the provider's internals"
 },
 "invariants": [
  "a death caused by a FIFO command or SIGTERM is recorded commanded; every other death died",
  "the reprobe interval applies only after the stated counts and resets after a run survives quick_death"
 ],
 "side_effects": [],
 "fixtures": [
  {
   "label": "restart-is-commanded",
   "input": {
    "fifo": {
     "cmd": "restart"
    }
   },
   "expected_output": {
    "last_exit.cause": "commanded"
   }
  },
  {
   "label": "crash-is-died",
   "input": {
    "daemon": "exit 3 after 0.1 s"
   },
   "expected_output": {
    "last_exit.cause": "died"
   }
  },
  {
   "label": "exit-127-thrice-long-interval",
   "input": {
    "argv": [
     "/nonexistent"
    ],
    "reprobe_interval": 5.0
   },
   "expected_output": {
    "status": "backoff",
    "respawn_at_minus_now_ge": 4.0,
    "after_deaths": 3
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
