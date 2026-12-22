# HearthPhoenix API Reference

Version 0.3.0. Every name in `hearthphoenix.__all__` is documented here, plus the submodule
APIs that matter for operators (bootstrap, fleet, MCP, endpoints). Python blocks marked
`# doctest: run` are executed by `tests/test_docs_examples.py`; blocks marked
`# illustrative` are compiled only.

Conventions used throughout:

- Durations are float seconds; persisted timestamps are `time.time()` epoch floats.
- Invalid arguments raise `ValueError`; bootstrap and fleet operational failures raise
  `BootstrapError`; contract violations raise `ContractViolationError`.
- A missing or unusable **setting** (a timeout, an interval, a path, a recovery key, an env
  var) never raises: it logs one WARNING naming the setting and the value used instead, and
  the default applies (spec 5.2.18). The exceptions are listed under
  [Missing settings](#missing-settings).

Contents:

1. [Public names](#public-names)
2. [Supervisor](#supervisor)
3. [WorkerLifecycle](#workerlifecycle)
4. [SnapshotManager and Snapshot](#snapshotmanager-and-snapshot)
5. [Transports](#transports)
6. [Health](#health)
7. [Recovery ladder](#recovery-ladder)
8. [Contracts](#contracts)
9. [Capabilities and guarantees](#capabilities-and-guarantees)
10. [Worker SDK](#worker-sdk)
11. [Daemon wrapping and translation](#daemon-wrapping-and-translation)
12. [Bootstrap](#bootstrap)
13. [Fleet](#fleet)
14. [MCP servers](#mcp-servers)
15. [Logging](#logging)
16. [Environment variables](#environment-variables)
17. [Missing settings](#missing-settings)
18. [Common gotchas](#common-gotchas)

---

## Public names

`hearthphoenix.__all__` (names load lazily on first access; `import hearthphoenix` imports only
the standard library):

| Group | Names |
|-------|-------|
| Supervisor core | `Supervisor`, `WorkerLifecycle`, `SnapshotManager`, `Snapshot` |
| Health | `HealthCheck`, `HealthResult`, `HealthStatus`, `CrashLoopDetector` |
| Recovery | `Decision`, `Failure`, `FailureClass`, `Ladder`, `RecoveryPolicy` |
| Contracts | `Contract`, `WorkerContract`, `Operation`, `contract`, `precondition`, `postcondition`, `invariant`, `ContractVerifier`, `ContractViolationError`, `VerificationReport`, `VerifiedContractCache`, `run_contract_verification` |
| Capabilities and guarantees | `Capability`, `CapabilityReport`, `CapabilityScanner`, `GuaranteeLevel`, `GuaranteeMatrix`, `PerOperationGuarantee`, `DowngradeEngine`, `DowngradeResult` |
| Worker side | `WorkerEndpoint`, `endpoint_from_env` |
| Wrapping | `DaemonWrapper`, `InterfaceRegistry`, `InterfaceAdapter`, `InterfaceDirection`, `HttpAdapter`, `SocketAdapter`, `CliAdapter`, `PipeAdapter`, `TranslationEngine`, `MessageTranslator`, `Message`, `FileHealthMonitor`, `register_io_contract` |
| Bootstrap and fleet | `Bootstrap`, `BootstrapHandle`, `BootstrapError`, `set_child_subreaper`, `BootstrapLifecycle`, `BootstrapProcessProxy`, `FleetManager`, `FleetHealthLoop` |
| Logging | `configure_logging`, `auto_configure` |

`hearthphoenix.__version__` is `"0.3.0"`. Transports live in `hearthphoenix.transports`;
`WorkerApp` and `install_graceful_shutdown` in `hearthphoenix.worker`.

---

## Supervisor

`hearthphoenix.supervisor.Supervisor`: the policy owner for one worker. Owns a transport,
a snapshot manager and a lifecycle; runs transactional updates and the recovery ladder.

### Constructor

```python
# illustrative
class Supervisor:
    def __init__(
        self,
        transport: Transport,
        snapshot_manager: SnapshotManager,
        lifecycle: WorkerLifecycle,
        health_check: Callable[[], HealthResult] | HealthCheck | None = None,
        *,
        worker_cmd: list[str] | None = None,
        worker_path: str | Path | None = None,
        crash_threshold: int | None = None,      # deprecated
        crash_window: float | None = None,       # deprecated
        cooldown_seconds: float = 10.0,
        recovery: dict | None = None,
    ) -> None: ...
```

| Parameter | Description |
|-----------|-------------|
| `transport` | Parent-side health client. With a `BootstrapLifecycle`, a `PipeTransport` is replaced by a `SocketTransport` on the lifecycle's `socket_path`, with a WARNING. |
| `snapshot_manager` | Where versions are kept. Its `snapshot_dir` also holds `recovery.json`, `events.jsonl` and `update.intent`. |
| `lifecycle` | Spawns and kills the worker (`WorkerLifecycle` or `BootstrapLifecycle`). |
| `health_check` | Callable or `HealthCheck`; when `None`, `transport.health_check()` is used. |
| `worker_cmd` | Command to run the worker. When omitted it is derived from `worker_path` (a `.py` file or a directory with `__main__.py` runs under `sys.executable`; an executable file runs as itself), with a WARNING. |
| `worker_path` | The file or directory that is snapshotted, replaced on update and restored on rollback. Must be what `worker_cmd` actually runs. |
| `cooldown_seconds` | Base of the restart rung's backoff: attempt n >= 2 waits `cooldown_seconds * 2**(n-2)`, capped at 60 s. |
| `recovery` | Recovery ladder policy; see [RecoveryPolicy](#recoverypolicy). Supervisor-specific key: `clean_paths`. |
| `crash_threshold`, `crash_window` | Deprecated (`DeprecationWarning`). Mapped to `restart_tries` and to `quick_death` and `post_change_window` unless `recovery` sets those keys. |

### Methods

**`start(wait_healthy: bool = False, timeout: float = 10.0) -> None`**

1. `transport.on_supervisor_start()`.
2. If `update.intent` exists (an update was interrupted) and a safe snapshot exists: reset the
   lifecycle, restore safe over `worker_path`, delete the marker, log a WARNING.
3. If there is no safe snapshot yet, snapshot `worker_path` (label `auto-start`) and promote it.
4. If the persisted ladder (`recovery.json`) is quarantined: spawn nothing, state
   `quarantined`, start the monitor (which reprobes on schedule), return.
5. Spawn the worker with `transport.configure()` as extra environment; state `running`.
6. With `wait_healthy=True`: wait for a healthy check; if none within `timeout`, stop the
   worker, return to `cold`, raise `RuntimeError` with the health message.
7. Start the monitor thread and run contract verification for a `.py` worker (see
   [Contracts](#contracts)).

**`update(source_path: str | Path) -> dict`**

Transactional hotswap. Returns `{"success": bool, "action": str, "state": str, "health": HealthResult}`.

1. If `worker_path` is unset, derive it from `worker_cmd` (WARNING); `ValueError` only if
   nothing can be derived.
2. Write `update.intent` (`{"source", "pid", "started_at"}`), removed on every exit path.
3. Validate: `FileNotFoundError` for a missing source, `SyntaxError` if a `.py` source does
   not compile, `ValueError` for a directory with no `.py` file.
4. Snapshot `worker_path` (label `pre-update`); state `updated`; kill the old worker.
5. Replace `worker_path` with the source (atomic: `os.replace` for files; for directories a
   sibling temp copy, rename the old one to `<name>.hp-prev`, rename the copy in, delete the
   old one).
6. Spawn and health-check (5 tries over 5 s).
7. Healthy: run contract verification, snapshot (label `post-update`), promote, re-arm the
   recovery ladder, state `running`, action `commit`.
8. Unhealthy: state `rolling_back`, kill, restore safe and spawn. Healthy again: action
   `rollback`, `health` is the rejected version's result. Still unhealthy: state `degraded`
   and a cold restart of `worker_cmd`; if that comes up, action
   `rollback-failed-recovered`, otherwise `rollback-failed` and the recovery ladder takes
   over (rollback, older, clean, quarantine with reprobe). In both failure cases `health` is
   the failed rollback result.

**`stop() -> None`**

Stops the monitor, kills the worker (SIGTERM to its process group, SIGKILL after 5 s), calls
`transport.on_supervisor_stop()`, and kills any worker the monitor started meanwhile. State
`cold`.

**`status() -> dict`**

```python
# illustrative
{
    "started": bool,
    "worker_pid": int | None,
    "worker_status": "running" | "exited(<code>)" | "not_running",
    "state": "cold" | "running" | "updated" | "rolling_back" | "degraded" | "quarantined",
    "transport_connected": bool,
    "crash_count": int,                  # informational; never stops recovery
    "restart_count": int,
    "snapshots": int,
    "safe_version_exists": bool,
    "recovery": dict,                    # Ladder.state()
    "guarantee_level": str,              # GuaranteeLevel name from the capability scan
    "detected_capabilities": list[str],
    "missing_capabilities": list[str],
    "hotswap_risk": str,
    "per_operation_guarantees": dict[str, str],   # all "UNKNOWN" until verification ran
    "verification_status": "all_verified" | "partial" | "not_run",
    "contracts_verified": int,
    "contracts_unverified": int,
}
```

**`reconfigure(transport=None, snapshot_manager=None, lifecycle=None, health_check=None) -> None`**

Replaces the given dependencies without restarting the worker. A new transport is validated
with `configure()` first; the old one gets `on_supervisor_stop()`, the new one
`on_supervisor_start()`.

`start`, `update`, `stop` and `reconfigure` hold one operation lock, so concurrent calls run
one after another. The monitor thread never takes it while an operation runs.

### Classmethods

**`Supervisor.wrap_worker(script_path, **kwargs) -> tuple[Supervisor, CapabilityReport]`**

Scans the script with `CapabilityScanner` and builds a Supervisor. Uses `FileTransport()`
unless `transport=` is given, `SnapshotManager(snapshot_dir)` with `snapshot_dir` defaulting to
`.snapshots` (relative to the current directory) unless `snapshot_manager=` is given,
`WorkerLifecycle()`, `worker_cmd=["python", script]` and `worker_path=script`. Other kwargs go
to the constructor.

**`Supervisor.wrap_daemon(daemon_cmd, *, backend, frontends, **kwargs) -> tuple[DaemonWrapper, CapabilityReport]`**

Builds a `DaemonWrapper`. The report is the floor (`BRUTE_FORCE`, nothing detected) because an
external daemon is not scanned.

**`Supervisor.wrap(...)`**: deprecated alias of `wrap_worker` (`DeprecationWarning`).

### States

| State | Meaning |
|-------|---------|
| `cold` | Not started, or stopped. |
| `running` | A worker runs (it may be a recovery rung's restart). |
| `updated` | `update()` spawned the new version; health pending. |
| `rolling_back` | `update()` is restoring the safe version. |
| `degraded` | Rollback failed; the cold restart or the recovery ladder is working. |
| `quarantined` | Ladder exhausted. No worker except a reprobe trial from the safe snapshot every `reprobe_interval`; a trial that stays up for `stable_after` returns to `running`; a committed `update()` re-arms at once. |

There is no `unrecoverable` state: `quarantined` replaced it and never waits for an operator.

---

## WorkerLifecycle

`hearthphoenix.lifecycle.WorkerLifecycle(log_mode: str = "devnull")`

`log_mode`: `"devnull"` (default), `"inherit"` (the parent's stdout and stderr) or `"file"`
(log files under `.hearthphoenix/logs/`; the parent closes its copy of the handle after the
spawn).

| Method | Behavior |
|--------|----------|
| `spawn(cmd, config) -> Popen` | Starts `cmd` in a new session with `os.environ` plus `config`. For `pipe` and `pipe_adapter` transports stdin and stdout are pipes. |
| `kill(proc, graceful_timeout=5.0) -> bool` | Already exited: `True`, no signal. Otherwise SIGTERM to the process group, wait, then SIGKILL to the group regardless (helpers do not survive). `True` if the leader exited within the grace period, else `False`. |
| `reset() -> None` | No-op for direct workers (used before restoring code). |
| `await_healthy(fn, timeout=10.0, retries=5) -> HealthResult` | Calls `fn` up to `retries` times at a constant interval of `timeout / retries`; returns the first healthy result or an `UNHEALTHY` one. Never raises. |
| `rollback_and_restart(safe_path, target_path, cmd, config) -> Popen` | Replaces `target_path` with `safe_path` atomically, then spawns. |

`BootstrapLifecycle` (see [Bootstrap](#bootstraplifecycle)) has the same interface.

---

## SnapshotManager and Snapshot

`hearthphoenix.snapshot.SnapshotManager(snapshot_dir: str | Path, max_snapshots: int = 10)`

Snapshots are files or directory copies named `<basename>.<YYYYMMDD-HHMMSS>` directly in
`snapshot_dir` (a `-1`, `-2` suffix when two land in the same second). `safe` is a symlink to
the last promoted one (a copy where symlinks are unavailable). Metadata lives in
`snapshots.json`.

| Method | Behavior |
|--------|----------|
| `snapshot(source_path, label=None) -> Snapshot` | Copies the source. A missing source raises `ContractViolationError` (precondition). |
| `promote(snapshot) -> None` | Points `safe` at it and appends the time to its `promoted_at` list. |
| `promoted_history() -> list[Snapshot]` | Once-promoted snapshots other than the current safe one, newest promotion first (the `older` rung's candidates). |
| `restore(target_path) -> Path` | Replaces `target_path` with the safe version atomically. No safe snapshot raises `ContractViolationError`. |
| `prune(keep=5) -> None` | Removes the oldest snapshots beyond `keep`; never the safe target. |
| `get_safe_path() -> Path \| None` | The `safe` entry, or `None`. |
| `list_snapshots() -> list[Snapshot]` | Known snapshots. |

`Snapshot` (frozen dataclass): `name`, `timestamp` (the `YYYYMMDD-HHMMSS` string), `label`,
`source_path`, `snapshot_path`, `size`, `created_at` (epoch float), `metadata`, and the
property `is_safe`.

```python
# doctest: run
import os
import tempfile
from pathlib import Path

from hearthphoenix import SnapshotManager

tmp = Path(tempfile.mkdtemp())
source = tmp / "worker.py"
source.write_text("print('v1')\n")
manager = SnapshotManager(tmp / "snapshots")
snap = manager.snapshot(source, label="first")
assert snap.name == f"worker.py.{snap.timestamp}" and len(snap.timestamp) == 15
manager.promote(snap)
assert os.readlink(manager.get_safe_path()) == str(snap.snapshot_path)
source.write_text("print('broken')\n")
manager.restore(source)
assert source.read_text() == "print('v1')\n"
```

---

## Transports

`hearthphoenix.transports`: parent-side health clients. A transport never serves; the worker's
endpoint does (see [Worker SDK](#worker-sdk)).

### `Transport` (ABC)

| Method | Purpose |
|--------|---------|
| `configure() -> dict[str, str]` | Environment variables for the worker (abstract). |
| `health_check(timeout: float) -> HealthResult` | Ask the worker (abstract). |
| `is_connected() -> bool` | Whether the last contact succeeded (abstract). |
| `on_supervisor_start()`, `on_supervisor_stop()`, `shutdown(graceful=True)` | Optional hooks. |

### Implementations

| Class | Constructor | Sets in the worker env | Healthy when |
|-------|-------------|------------------------|--------------|
| `RestTransport` | `RestTransport(port=9876)` | `HEARTH_PHOENIX_TRANSPORT=rest`, `HEARTH_PHOENIX_REST_PORT` | `GET http://127.0.0.1:<port>/health` returns 200 |
| `SocketTransport` | `SocketTransport(socket_path=None, port=None)` | `HEARTH_PHOENIX_TRANSPORT=socket`, `HEARTH_PHOENIX_SOCKET_PATH` (TCP fallback without `AF_UNIX`: `HEARTH_PHOENIX_SOCKET_PORT`) | reply to `{"action":"health"}` has status `healthy` or `ok` |
| `FileTransport` | `FileTransport(heartbeat_path=None)` | `HEARTH_PHOENIX_TRANSPORT=file`, `HEARTH_PHOENIX_HEARTBEAT_PATH` | file modified within the check timeout and status `ok` or `healthy` |
| `PipeTransport` | `PipeTransport()` | `HEARTH_PHOENIX_TRANSPORT=pipe` | reply on the worker's stdout has status `healthy` or `ok` |
| `CliTransport` | `CliTransport(health_cmd=None)` | `HEARTH_PHOENIX_TRANSPORT=cli`, `HEARTH_PHOENIX_CLI_HEALTH_CMD` | `health_cmd` exits 0 |

Notes:

- `SocketTransport` and `FileTransport` generate a temp path when none is given.
- `RestTransport` reads the JSON body of a non-200 reply: its `status` maps to `HealthStatus`
  (unknown values become `UNHEALTHY`) and its `message` is kept; the transport stays
  connected because the worker answered.
- `PipeTransport` is bound to the process by the Supervisor (`set_process`). It cannot reach a
  worker under a bootstrap; `BootstrapLifecycle` substitutes a socket transport.

---

## Health

### `HealthStatus` (enum)

`HEALTHY = "healthy"`, `DEGRADED = "degraded"`, `UNHEALTHY = "unhealthy"`,
`CRASH_LOOP = "crash_loop"`. These are the wire values. The file heartbeat alone writes `"ok"`
for healthy, and parent-side parsers accept both `"ok"` and `"healthy"`.

### `HealthResult` (dataclass)

`HealthResult(status: HealthStatus, message: str = "", timestamp: float = time.time())`.
There are no `details` or `latency` fields.

### `HealthCheck` (ABC)

Subclass of `Contract` with one abstract method, `check() -> HealthResult`. A Supervisor
accepts a `HealthCheck` or a plain callable as `health_check`.

### `CrashLoopDetector`

`CrashLoopDetector(threshold=3, window_seconds=30.0, max_restarts=10, restart_window_seconds=300.0)`

| Member | Behavior |
|--------|----------|
| `record_crash() -> bool` | Adds a crash; `True` once `>= threshold` crashes fall inside `window_seconds` (then clears). |
| `record_restart()` | Adds a restart. |
| `give_up() -> bool` | `True` once `>= max_restarts` restarts fall inside `restart_window_seconds`. |
| `reset()`, `crash_count`, `restart_count` | Clear; counts. |

Supervisor and DaemonWrapper keep one only for the `crash_count`/`restart_count` status
fields. Neither gives up on its verdict: the recovery ladder decides.

---

## Recovery ladder

`hearthphoenix.recovery` (spec 5.2.17): the decision engine shared by `Supervisor`,
`DaemonWrapper` and `FleetHealthLoop`. Pure logic plus `emit`.

### `FailureClass` (str enum)

| Class | Rule (checked in this order) | Entry rung |
|-------|------------------------------|------------|
| `NOT_FOUND` (`"not_found"`) | exit code 126 or 127, or `spawn_errno` is `ENOENT` or `EACCES` | `rollback` |
| `POST_CHANGE` (`"post_change"`) | `since_change` is not None and at most `post_change_window` | `rollback` |
| `UNHEALTHY` (`"unhealthy"`) | `alive` (process up, health failing) | `restart` |
| `QUICK_DEATH` (`"quick_death"`) | `uptime` below `quick_death` | `restart` |
| `LATE_DEATH` (`"late_death"`) | anything else | `restart` |

`classify(failure, policy) -> FailureClass` (in `hearthphoenix.recovery`) applies these rules.

### `Failure` (frozen dataclass)

`Failure(at, exit_code, signal, uptime, alive, since_change, spawn_errno=None)`. A death the
host itself commanded is never reported as a failure.

### `RecoveryPolicy`

Frozen dataclass; build it with `RecoveryPolicy.from_config(cfg: dict | None, *, source: str)`,
which never raises.

| Key | Default | Meaning |
|-----|---------|---------|
| `ladder` | `["restart", "rollback", "older", "clean", "quarantine"]` | Rung order. Unknown rungs are dropped; `quarantine` is appended if missing. |
| `restart_tries` | 3 | Attempts on the `restart` rung. |
| `stable_after` | 300.0 | Healthy uptime that resets the ladder (`recovered`). |
| `quick_death` | 10.0 | Uptime below this is a quick death. |
| `post_change_window` | 120.0 | A failure this soon after a deliberate change is `post_change`. |
| `reprobe_interval` | 600.0 | Seconds between reprobes while quarantined. |
| `max_older` | 3 | Older checkpoints the `older` rung may try. |
| `on_degraded` | `None` | Hook argv started once per event. |
| `clean_cmd` | `None` | Fleet: command run (cwd the service's, 60 s timeout) by the `clean` rung. |
| `clean_paths` | `[]` | Supervisor: directories whose contents the `clean` rung deletes (never the paths themselves, never the snapshot dir). |

An unknown key, a wrong type, a negative number or an unknown rung logs one WARNING naming the
key and the value used instead.

Where the policy comes from:

| Host | Source |
|------|--------|
| `Supervisor` | `Supervisor(recovery={...})` |
| `DaemonWrapper` | `DaemonWrapper(recovery={...})`; `restart_tries` defaults to `max_restarts` (10) |
| `FleetHealthLoop` | service `meta.json` `recovery`, over fleet root `fleet.json` `recovery`, over defaults, key by key |

### `Ladder`

`Ladder(policy, state: dict | None = None, *, clock=time.time)`: one per service, not
thread-safe.

| Member | Behavior |
|--------|----------|
| `on_failure(failure, available) -> Decision` | Classifies, enters at the class's entry rung (never moves down), uses the rung's attempts (`restart_tries` for `restart`, `max_older` for `older`, one otherwise), skips rungs that are used up or for which `available(rung)` is false (`rung_skipped` event), and returns the action. `quarantine` is always available. |
| `on_stable(uptime) -> list[dict]` | After `stable_after` healthy seconds: reset to the bottom, event `recovered`. |
| `on_change() -> list[dict]` | Deliberate change (update, relaunch with a new record, operator restart): reset, event `rearm`. |
| `reprobe_due(now) -> bool` | While quarantined, true every `reprobe_interval`. |
| `state() -> dict` | JSON-safe: `version`, `rung`, `rung_index`, `attempts`, `engaged`, `failure_class`, `quarantined_since`, `last_reprobe`. Round-trips through the constructor; a bad state warns and starts fresh. |
| `rung`, `quarantined` | Current rung name; whether it is `quarantine`. |

`Decision` (frozen dataclass): `action`, `rung`, `attempt`, `failure_class`, `events`.

```python
# doctest: run
from hearthphoenix import Failure, FailureClass, Ladder, RecoveryPolicy
from hearthphoenix.recovery import classify

policy = RecoveryPolicy.from_config({"restart_tries": 2, "max_older": -4}, source="demo")
assert policy.restart_tries == 2 and policy.max_older == 3      # -4 warned, default used

quick = Failure(at=1000.0, exit_code=1, signal=None, uptime=0.5, alive=False,
                since_change=None)
missing = Failure(at=1000.0, exit_code=127, signal=None, uptime=0.1, alive=False,
                  since_change=None)
assert classify(quick, policy) is FailureClass.QUICK_DEATH
assert classify(missing, policy) is FailureClass.NOT_FOUND

available = {"restart", "rollback"}.__contains__                # no older, nothing to clean
ladder = Ladder(policy)
actions = [ladder.on_failure(quick, available).action for _ in range(4)]
assert actions == ["restart", "restart", "rollback", "quarantine"]
assert ladder.quarantined and ladder.state()["quarantined_since"] == 1000.0
assert not ladder.reprobe_due(1000.0 + 599) and ladder.reprobe_due(1000.0 + 601)
assert [e["event"] for e in ladder.on_change()] == ["rearm"]
assert ladder.rung == "restart"

fresh = Ladder(policy)
assert fresh.on_failure(missing, available).action == "rollback"   # NOT_FOUND skips restart
assert Ladder(policy, fresh.state()).state() == fresh.state()
```

### Events and `emit`

Event names: `failure`, `escalate`, `rung_skipped`, `quarantine`, `reprobe`,
`reprobe_skipped`, `recovered`, `rearm`. Each event is
`{"event", "at", "service", "rung", "attempt", "failure_class", "detail"}`.

`emit(events, *, events_path, policy, service, cwd)` (in `hearthphoenix.recovery`) never
raises. It appends each event as one JSON line to `events_path` (keeping the last 1000 lines),
logs it on logger `hearthphoenix.recovery` (WARNING; INFO for `recovered` and `rearm`), and,
when `policy.on_degraded` is set, starts the hook once per event: environment plus
`HP_EVENT=<event JSON>`, cwd `cwd`, own session, stdin `/dev/null`, stdout and stderr appended
to `hook.log` beside `events_path`, not waited for (a background thread reaps it). A hook
that cannot start logs a WARNING and changes nothing else.

| Host | `events.jsonl`, `recovery.json` | Hook cwd |
|------|----------------------------------|----------|
| Supervisor | in `snapshot_dir` | `worker_path`'s directory |
| FleetHealthLoop | in the service run dir | the service's `cwd` |
| DaemonWrapper | none (logged only; the wrapper owns no directory) | none |

---

## Contracts

`hearthphoenix.contracts`.

### Design by contract

```python
# illustrative
class Account(Contract):
    @invariant(lambda self: self.balance >= 0)
    @precondition(lambda self, amount: amount > 0)
    @postcondition(lambda result, self, amount: result == self.balance)
    def deposit(self, amount: int) -> int:
        self.balance += amount
        return self.balance
```

- `precondition(check)`: `check(*args)` with the method's arguments, before the call.
- `postcondition(check)`: `check(result, *args)`, after the call.
- `invariant(check)`: `check(self)`, before and after.
- Each takes a callable predicate. A false result raises `ContractViolationError`
  (subclass of `AssertionError`).
- `HEARTH_PHOENIX_CONTRACTS=off` (or `0`) disables the checks; an unrecognized value warns and
  keeps them on.

### `WorkerContract`, `@contract`, `Operation`

```python
# illustrative
class MyContracts(WorkerContract):
    @contract(Operation.STOP)
    def graceful_shutdown(self, timeout: float = 5.0) -> bool:
        return True

    @contract(Operation.STATE_TRANSFER)
    def serialize(self, path=None) -> None: ...

    @contract(Operation.STATE_TRANSFER)
    def deserialize(self, path=None) -> None: ...
```

- `contract(operation)` takes an `Operation` member; anything else raises `TypeError`.
- Several methods may declare one operation. `get_contract(op)` returns the first bound method,
  `get_contracts(op)` all of them in definition order (base class first; a subclass method with
  the same name replaces the inherited one in place).
- `Operation` members: `START`, `STOP`, `RESTART`, `HEALTH_CHECK`, `HOTSWAP`, `ROLLBACK`,
  `STATE_TRANSFER`. Each value is a `(label, required_capability)` pair; `op.label` is the
  string (`"stop"`) and `op.required_capability` the capability name (`None` for `START` and
  `ROLLBACK`).

### `ContractVerifier(timeout: float = 5.0)`

`verify(worker_path) -> VerificationReport`. Discovery and each operation's check run in a
fresh `python -c` subprocess that imports the worker file, instantiates each `WorkerContract`
subclass and **calls every method registered for the operation with no arguments**. Returning
without raising, within `timeout`, verifies the operation; all its methods must pass.
Because the worker file is imported, keep `app.start()` and other side effects under
`if __name__ == "__main__":`, and give contract method parameters defaults.

### `run_contract_verification(worker_path, *, cache=None, verifier=None, timeout=5.0) -> VerificationReport`

The pipeline the Supervisor uses: discover, reuse cached results, verify the rest, build the
matrix (`start` and `rollback` `GUARANTEED`; verified operations `GUARANTEED`; declared but
failed `BEST_EFFORT`, then downgraded by the failure's kind; undeclared stay `UNKNOWN`, by
decision C3), write the cache.

### `VerificationReport` (dataclass)

`worker_path: str`, `worker_hash: str`, `verified: dict[str, bool]`, `errors: dict[str, str]`,
`unverified_operations: list[str]`, `matrix: dict[str, str]` (operation label to guarantee
name), `downgraded: dict[str, tuple[str, str]]`, and the property `all_verified`.

### `VerifiedContractCache(base_dir=None)`

`~/.hearthphoenix/<sha256 of worker file>/verified_contracts.json` by default; `read(hash)`,
`write(hash, data)`, `check(...)`. Only the worker file's hash is the key: changes to modules it
imports do not invalidate the cache.

---

## Capabilities and guarantees

### `Capability` (enum)

`SIGTERM_HANDLER = "sigterm"`, `HEALTH_CHECK = "health_check"`,
`STATE_SERIALIZATION = "state_serialization"`, `WORKER_APP = "worker_app"`,
`KNOWN_TRANSPORT = "known_transport"`, `CONTRACT_DECLARED = "contract_declared"`.

### `CapabilityScanner`

`scan_script(path) -> CapabilityReport` parses the source (AST; `def` and `async def` alike).
`HEALTH_CHECK` comes from a function named `health`, `health_check` or `status` (or a
`/health` route); `STATE_SERIALIZATION` from `serialize_state`, `deserialize_state`,
`serialize`, `deserialize`, `checkpoint` or `restore`; `CONTRACT_DECLARED` from `@contract`
decorators. `scan_process(proc)` reports on a running process.

`CapabilityReport` (dataclass): `detected: set[Capability]`, `missing: set[Capability]`,
`guarantee_level: GuaranteeLevel`, `risks: list[str]`, `recommendations: list[str]`.

`GuaranteeLevel` (IntEnum, the older single-number summary still reported in `status()`):
`BRUTE_FORCE = 0`, `GRACEFUL = 1`, `HEALTH_VERIFIED = 2`, `STATE_PRESERVING = 3`,
`FULL_COOPERATION = 4`.

### `PerOperationGuarantee` (IntEnum)

`NOT_SUPPORTED = 0`, `UNKNOWN = 1`, `BEST_EFFORT = 2`, `GUARANTEED = 3`. `UNKNOWN` means not
checked; `NOT_SUPPORTED` means known not to work.

### `GuaranteeMatrix.compute(detected_capabilities: set[str]) -> dict[str, PerOperationGuarantee]`

Static method over capability **names** (`"SIGTERM_HANDLER"`, ...). Detection only, no
verification:

| Operation | Rule |
|-----------|------|
| `start`, `rollback` | always `GUARANTEED` |
| `stop`, `restart` | `GUARANTEED` with `SIGTERM_HANDLER`, else `BEST_EFFORT` |
| `health_check`, `hotswap` | `GUARANTEED` with `HEALTH_CHECK`, else `UNKNOWN` |
| `state_transfer` | `GUARANTEED` with `STATE_SERIALIZATION`, else `NOT_SUPPORTED` |

### `DowngradeEngine.apply(matrix, failures) -> DowngradeResult`

Static and stateless. `failures` maps an operation label to a failure name; an unknown
operation label raises `ValueError`, an unknown failure name for a known label is ignored.

| Operation | Failure name | Result |
|-----------|--------------|--------|
| `stop` | `sigterm_ignored` | `BEST_EFFORT` |
| `health_check` | `health_timeout` | `BEST_EFFORT` |
| `health_check` | `health_500` | `NOT_SUPPORTED` |
| `state_transfer` | `serialize_raises`, `deserialize_raises` | `NOT_SUPPORTED` |
| `state_transfer` | `crash_during_transfer` | `NOT_SUPPORTED` plus an alert |

`DowngradeResult` (dataclass): `matrix`, `downgraded` (label to `(old, new)`), `reasons`,
`alerts`.

```python
# doctest: run
from hearthphoenix import DowngradeEngine, GuaranteeMatrix, PerOperationGuarantee as G

matrix = GuaranteeMatrix.compute({"SIGTERM_HANDLER"})
assert matrix["stop"] is G.GUARANTEED and matrix["health_check"] is G.UNKNOWN
assert matrix["state_transfer"] is G.NOT_SUPPORTED

result = DowngradeEngine.apply(matrix, {"stop": "sigterm_ignored"})
assert result.matrix["stop"] is G.BEST_EFFORT
assert result.downgraded == {"stop": (G.GUARANTEED, G.BEST_EFFORT)}
```

---

## Worker SDK

### `WorkerApp` (`hearthphoenix.worker`)

| Member | Behavior |
|--------|----------|
| `@app.health_check` | `fn() -> HealthResult \| bool \| dict \| None`. `True`/`None` healthy, `False` unhealthy; a dict with `status` is healthy iff it is `"ok"` or `"healthy"` (the dict becomes the message); a dict without `status` is healthy; an exception is unhealthy. No function: healthy, message `ok`. |
| `@app.run` | `fn() -> None`, run in the main thread. Required: without it `start()` raises `RuntimeError`. |
| `@app.shutdown` | `fn() -> None`, called at most once; exceptions are logged. |
| `@app.on_message` | `fn(action: str, payload: dict) -> dict`, answers message requests. |
| `app.stopping` | `threading.Event` set once shutdown begins; from then on health is `unhealthy`, message `stopping`. |
| `app.health()` | Current normalized `HealthResult`. |
| `app.request_shutdown()` | Sends SIGTERM to the worker's own pid, so every shutdown takes one path. |
| `app.start()` | Installs SIGTERM and SIGINT handlers, starts `endpoint_from_env()`, calls the run function. Normal return: exit 0. Uncaught `Exception`: logged, exit 1. A signal: shutdown function, endpoint stopped, exit 0. Never returns. |

### Endpoints (`hearthphoenix.worker.endpoints`)

`WorkerEndpoint` (ABC): `start(health_fn, request_shutdown, message_fn=None)` (returns once
serving threads run) and `stop()` (idempotent).

`endpoint_from_env(env=None) -> WorkerEndpoint` reads `HEARTH_PHOENIX_TRANSPORT` (default
`rest`) from `env` (default `os.environ`):

| Transport name | Endpoint | Configuration |
|----------------|----------|---------------|
| `rest` | `HttpEndpoint` | `127.0.0.1`, `HEARTH_PHOENIX_REST_PORT` (default 9876) |
| `http_adapter` | `HttpEndpoint` | host and port from `HEARTH_PHOENIX_HTTP_BACKEND_URL` if set, else `HEARTH_PHOENIX_HTTP_HOST` (default `127.0.0.1`) and `HEARTH_PHOENIX_HTTP_PORT` (default 9876) |
| `socket`, `socket_adapter` | `SocketEndpoint` | Unix at `HEARTH_PHOENIX_SOCKET_PATH`; else TCP on `HEARTH_PHOENIX_SOCKET_HOST` and `HEARTH_PHOENIX_SOCKET_PORT`; neither: Unix socket `<runtime dir>/worker-<pid>.sock` with a WARNING |
| `file` | `FileEndpoint` | `HEARTH_PHOENIX_HEARTBEAT_PATH` (missing: `<runtime dir>/worker-<pid>.heartbeat.json`, WARNING), `HEARTH_PHOENIX_HEARTBEAT_INTERVAL` (default 1.0) |
| `pipe`, `pipe_adapter` | `PipeEndpoint` | stdin and stdout |
| `cli`, `cli_adapter` | `NullEndpoint` | nothing |
| anything else | `HttpEndpoint` as for `rest`, with a WARNING | |

`<runtime dir>` is `${XDG_RUNTIME_DIR:-/tmp}/hearthphoenix-<uid>` (created 0700).

Requests, the same on every endpoint that carries them:

- Health (`GET /health`; line `{"action":"health"}`):
  `{"action": "health", "status": <HealthStatus value>, "message": str}`; HTTP 200 when
  healthy, else 503.
- Shutdown (`POST /shutdown`; line `{"action":"shutdown"}`):
  `{"action": "shutdown", "status": "shutting_down"}`, then the worker shuts down.
- Message (`POST /invoke` with `{"action","payload"}`; any other line with an `action`):
  `{"action": "response", "payload": <handler result>}`; a raising handler gives
  `{"action": "error", "payload": {"reason": <text>}}`; no handler gives reason `no_handler`.
- Malformed JSON: reason `invalid_json`, and the stream continues. HTTP: 400 for an
  unparseable body, 404 for an unknown path.

The file endpoint writes `{"status": "ok"|"unhealthy", "pid", "ts", "message"}` atomically every
interval and once inside `start()`. The pipe endpoint moves descriptor 1 to stderr after
duplicating it for the protocol, so prints cannot corrupt the channel; EOF on stdin shuts the
worker down.

```python
# doctest: run
from hearthphoenix import endpoint_from_env

endpoint = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "socket"})   # no path, no port
assert type(endpoint).__name__ == "SocketEndpoint" and endpoint.path.endswith(".sock")

endpoint = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "carrier-pigeon"})
assert type(endpoint).__name__ == "HttpEndpoint" and endpoint.port == 9876
```

### `install_graceful_shutdown(handler, timeout: float | None = None)` (`hearthphoenix.worker`)

Installs SIGTERM and SIGINT handlers that call `handler()` and then exit 0. With `timeout`, a
daemon timer calls `os._exit(1)` if the handler has not finished in time. An unusable
`timeout` warns and is treated as `None`.

---

## Daemon wrapping and translation

`hearthphoenix.wrappers`.

### `DaemonWrapper`

```python
# illustrative
class DaemonWrapper:
    def __init__(
        self,
        daemon_cmd: list[str],
        backend: InterfaceAdapter,
        frontends: list[InterfaceAdapter],
        lifecycle: WorkerLifecycle | None = None,   # created when manage_daemon is true
        health_check: Callable[[], HealthResult] | None = None,
        file_monitor: FileHealthMonitor | None = None,
        crash_threshold: int = 3,
        crash_window: float = 30.0,
        max_restarts: int = 10,                     # the ladder's restart_tries
        cooldown_seconds: float = 10.0,             # restart backoff base
        manage_daemon: bool = True,                 # False: attach to an external daemon
        health_interval: float = 5.0,
        unhealthy_threshold: int = 3,
        recovery: dict | None = None,
    ) -> None: ...
```

- `start()`: spawns the daemon (when `manage_daemon`), binds the backend to the process when
  it has `set_process` (the pipe adapter), starts the backend and the enabled frontends, starts
  the monitor. State `running`.
- `stop()`: stops the monitor, frontends and backend, kills the daemon. State `cold`.
- `toggle_frontend(name, enabled)`: start or stop one frontend; the daemon and backend keep
  running. Unknown name: `KeyError`.
- Monitor: every `health_interval` seconds it checks the backend (or `health_check`); after
  `unhealthy_threshold` consecutive non-healthy results the state is `degraded`, and the first
  healthy one returns it to `running`. A daemon death runs the recovery ladder; only `restart`
  is available to the wrapper, so after `max_restarts` attempts it quarantines (no daemon, one
  trial restart every `reprobe_interval`; a trial that stays up `stable_after` seconds
  returns the state to `running`).
- States: `cold`, `running`, `degraded`, `quarantined`.

`status()` returns a dict:

```python
# illustrative
{
    "state": str,
    "started": bool,
    "daemon_pid": int | None,
    "daemon_status": "running" | "exited(<code>)" | "not_running",
    "frontends": {"<name>": {"enabled": bool, "connected": bool,
                             "health": {"status": str, "message": str}}},
    "backend_health": {"status": str, "message": str} | None,
    "file_monitor": {"status": str, "message": str} | None,   # advisory
    "crash_count": int,
    "restart_count": int,
    "consecutive_health_failures": int,
    "recovery": dict,                                         # Ladder.state()
}
```

### `InterfaceRegistry(backend)`

| Member | Behavior |
|--------|----------|
| `register(adapter, queue_size=100)` | Adds a frontend. Its request handler admits at most `queue_size` requests in flight; one more is rejected at once with `Message(action="error", payload={"reason": "queue_overflow"}, metadata={"source": name, "error_code": "QUEUE_OVERFLOW"})`. |
| `overflow_count(name) -> int` | Requests rejected for that frontend. |
| `unregister(name)`, `enable(name)`, `disable(name)` | Unknown name: `KeyError`. |
| `list_frontends() -> dict[str, bool]` | Name to enabled flag. |
| `start_all()`, `stop_all()` | Backend and enabled frontends. |
| `set_translation_engine(engine)` | Used by `DaemonWrapper`. |
| `get_queue(name)`, `enqueue_request(name, message)` | `BoundedQueue` access, kept for API compatibility; the live request path does not queue. |
| `backend`, `frontends` | Properties. |

### `InterfaceAdapter` (ABC) and `InterfaceDirection`

Abstract: `configure()`, `start()`, `stop()`, `send(message, timeout=30.0) -> Message`,
`health_check(timeout) -> HealthResult`, `is_connected()`, `direction` (property). Also
`name` and `supports_passthrough`.

`InterfaceDirection`: `FRONTEND = "frontend"`, `BACKEND = "backend"`,
`BIDIRECTIONAL = "bidirectional"`. Every adapter accepts a member or its string value; any
other value warns and uses that adapter's default direction.

### Adapters (`hearthphoenix.wrappers.adapters`)

| Adapter | Constructor (keyword-only after `name`) | Default direction | Notes |
|---------|-----------------------------------------|-------------------|-------|
| `HttpAdapter` | `HttpAdapter(name, *, port=8080, host="127.0.0.1", backend_url=None, direction=BIDIRECTIONAL)` | bidirectional | Frontend: `ThreadingHTTPServer`, one handler class per adapter instance; `port=0` binds a free port and updates `port`. `GET /health` reports the backend's health when `backend_url` is set, else the frontend's own liveness. Backend: `POST <backend_url>/invoke`, `GET <backend_url>/health`. |
| `SocketAdapter` | `SocketAdapter(name, *, socket_path=None, port=None, host="127.0.0.1", direction=BIDIRECTIONAL)` | bidirectional | JSON lines `{"action","payload"}` over a Unix socket (TCP fallback). |
| `CliAdapter` | `CliAdapter(name, *, cmd=None, direction=BACKEND)` | backend | Backend only: any other direction warns and uses backend. Health runs `cmd --health`. |
| `PipeAdapter` | `PipeAdapter(name, *, direction=BACKEND, in_stream=None, out_stream=None)` | backend | Backend: JSON lines on the daemon's stdin and stdout (bound with `set_process`). Frontend: a loop reading `in_stream` and writing `out_stream` (default stdin and stdout buffers); EOF ends it. |

### `TranslationEngine(backend, frontends, translator=None)`

`route(source, message) -> Message`: rejects messages over `MAX_MESSAGE_SIZE` (1 MB) with an
`action="error"` message; derives each side's protocol type from the adapter class name
(substring `socket`, `http`, `cli` or `pipe`, else the lowercased class name); forwards
directly when the types match and the source supports passthrough; otherwise applies a
registered transform for the pair (identity when none) and forwards with
`backend.send(message, timeout=30.0)`.

### `MessageTranslator`

`register(adapter_type, *, to_message, from_message)`, `to_message(adapter_type, raw)`,
`from_message(adapter_type, message)`, `register_transform(src_type, backend_type, fn)`,
`translate(message, src_type, backend_type)`. `route()` uses only the transforms; adapters
serialize their own wire formats.

### `register_io_contract(translator, adapter, direction, predicate, name=None) -> str`

Registers a predicate on messages for (`adapter` type, `"inbound"` or `"outbound"`); all
predicates for a key must pass, in registration order. Re-registering a name replaces it.
A bad direction, adapter or predicate raises `ValueError`. Enforcement is skipped when
`HEARTH_PHOENIX_CONTRACTS` is off.

### S-expression transforms (optional, needs `pisces`)

`hearthphoenix.wrappers.sexpr_transform`: `compile_transform(source, *, validator=None,
max_steps=100000, timeout=5.0) -> SExprTransform` and
`register_sexpr_transform(translator, src_type, backend_type, source, **kwargs)`. `pisces` is
imported only when these are used.

### `Message` (frozen dataclass)

`Message(action: str, payload: dict = {}, metadata: dict = {}, version: int = 1)`. There is no
`error` field: errors are `action == "error"` with a reason in `payload`.

### `FileHealthMonitor(path, stale_timeout=30.0)`

`health_check()`: `HEALTHY` if the file was modified within `stale_timeout`, `DEGRADED` if it
is older, `UNHEALTHY` if missing. `read_status()` parses it as JSON or returns `None`.
Advisory only.

---

## Bootstrap

### Run directory

One directory per bootstrap (0700):

| File | Written by | Content |
|------|------------|---------|
| `control.fifo` (or the `--fifo` path) | anyone with access | newline-terminated JSON commands, each line under 4096 bytes |
| `state.json` | the bootstrap, atomically | see below |
| `bootstrap.log` | bootstrap and daemon (shared append fd) | log lines and the daemon's stdout and stderr |
| `meta.json` | `FleetManager.launch` | `group`, `priority`, `health`, `recovery`, resurrection record (`daemon_cmd`, `graceful_timeout`, `respawn`, `env`, `cwd`), `changed_at` |
| `meta.history.json` | `FleetManager.launch`, fleet rollback | earlier resurrection records, newest first, at most 5 |
| `health.json` | `FleetHealthLoop` | `status`, `consecutive_failures`, `last_check`, `generation`, `recovery` |
| `recovery.json`, `events.jsonl`, `hook.log` | `FleetHealthLoop` | ladder state, events, hook output |
| `owner.lock` | `BootstrapLifecycle` | `{"pid", "start_jiffies", "token"}` of the policy owner |

The fleet root also holds `watch.lock` (one health loop per root) and, optionally,
`fleet.json` (`{"recovery": {...}}` for all services).

### FIFO commands

Every command takes an optional `"expect_generation": N`; a mismatch is a logged no-op.

| Command | running | held-dead or stopped | backoff |
|---------|---------|----------------------|---------|
| `{"cmd": "restart"}` | group-kill, spawn | spawn | spawn now |
| `{"cmd": "stop"}` | group-kill, status `stopped` | no-op | cancel, `stopped` |
| `{"cmd": "spawn", "argv": [...]}` | warn, no-op | spawn (a given argv replaces the stored one) | spawn now |
| `{"cmd": "exit"}` | group-kill, `stopped`, bootstrap exits 0 | `stopped`, exit 0 | cancel, exit 0 |

SIGTERM or SIGINT to the bootstrap acts like `exit`. A line that is not UTF-8 JSON, not an
object, or 4096 bytes or longer is discarded with a warning.

### `state.json`

| Field | Meaning |
|-------|---------|
| `bootstrap_pid` | pid of the bootstrap |
| `status` | `running`, `held-dead`, `stopped` or `backoff` |
| `daemon` | `{"pid", "pgid", "start_jiffies", "generation"}` of the current or last incarnation, or null |
| `generation` | incarnation number, +1 per spawn, never decreases; 0 before the first |
| `respawn` | `auto` or `hold` |
| `restarts` | `generation - 1` (0 before the first spawn) |
| `argv` | the stored daemon argv |
| `config_hash` | opaque tag from launch, compared on adoption |
| `reaped` | the last 100 reaped pids |
| `last_exit` | `{"code", "signal", "at", "generation", "cause"}` of the last daemon death; `cause` is `commanded` (a FIFO command or signal made the bootstrap kill it) or `died` |
| `held_exit` | equals `last_exit` while `held-dead`, else null |
| `respawn_at` | epoch time of the scheduled respawn while `backoff`, else null |
| `launch_env_hash` | sha256 of the launch environment (diagnostics) |

Only `died` deaths count as crashes anywhere, so operator stops, restarts and exits never do.

### Respawn and backoff (auto mode)

An unrequested death is respawned after `min(0.5 * 2**k, 30.0)` s, `k` counting consecutive
quick deaths (under 10 s) including this one; a longer-lived run resets `k`. While waiting,
status is `backoff`, `respawn_at` is set and commands are still served. After 10 consecutive
quick deaths, or 3 consecutive exits with code 126 or 127, the delay becomes
`reprobe_interval` (`--reprobe-interval`, default 600 s) until a run survives the quick-death
threshold; both switches are logged to `bootstrap.log`. Hold mode never respawns: a death
leaves `held-dead` for the policy owner.

The daemon runs in its own process group with stdin on `/dev/null`, the launch environment
fixed at launch, plus `HEARTH_PHOENIX_BOOTSTRAP_FIFO` and `HEARTH_PHOENIX_BOOTSTRAP_STATE`.
A daemon restarts itself by writing `{"cmd": "restart", "expect_generation": <its
generation>}` to that FIFO (`examples/self_restart_daemon.py`).

### `Bootstrap`, `set_child_subreaper`

`Bootstrap(daemon_cmd, fifo_path, state_path, graceful_timeout=30.0, respawn="auto",
config_hash=None, launch_env=None, clock=time.monotonic, reprobe_interval=None)`; `run()`
blocks. Normally started as `python -m hearthphoenix.bootstrap [--fifo PATH] [--state PATH]
[--graceful-timeout S] [--respawn auto|hold] [--config-hash H] [--reprobe-interval S] -- CMD...`;
a missing `--fifo` or `--state` defaults to `cmd.fifo` or `state.json` in a private run dir
`<runtime dir>/<argv0 basename>-<pid>/`, with a WARNING. `set_child_subreaper() -> bool` sets
`PR_SET_CHILD_SUBREAPER` (Linux).

### `BootstrapHandle`

| Member | Behavior |
|--------|----------|
| `BootstrapHandle.launch(daemon_cmd, run_dir, graceful_timeout=30.0, respawn="auto", env=None, cwd=None, config_hash=None, reprobe_interval=None)` | Starts a bootstrap in `run_dir` (stdout and stderr to `bootstrap.log`). |
| `BootstrapHandle.attach(run_dir)` | Handle for an existing run dir. |
| `restart(wait=True, timeout=10.0, expect_generation=None) -> int \| None` | FIFO `restart`; with `wait`, the new daemon pid. |
| `spawn(argv=None, expect_generation=None, wait=True, timeout=10.0) -> int \| None` | FIFO `spawn`; the new pid when one started. A custom argv does not survive the bootstrap's death (resurrection uses `meta.json` `daemon_cmd`). |
| `stop(expect_generation=None, wait=True, timeout=15.0)` | FIFO `stop`; the bootstrap stays. |
| `shutdown(wait=True, timeout=15.0)` | FIFO `exit`; with `wait`, returns once the bootstrap is gone. |
| `send(msg)` | Write one command. |
| `state()`, `generation()`, `daemon_pid()`, `bootstrap_alive()`, `daemon_alive()`, `config_hash()`, `launch_env_hash()` | Reads (liveness is pid plus start-time checked). |
| `wait_for_daemon(timeout=10.0, exclude_pid=None)`, `wait_for_generation(n, timeout=10.0)` | Block until a daemon runs / the generation reaches `n`. |

Timeouts raise `BootstrapError`, never `subprocess.TimeoutExpired`.

### `BootstrapLifecycle`

`BootstrapLifecycle(run_dir, graceful_timeout=5.0, spawn_timeout=10.0)`: a `WorkerLifecycle`
whose worker runs under a **hold-mode** bootstrap in `run_dir`, so the Supervisor is the only
restart authority.

- `spawn(cmd, config)` adopts: attach to a live daemon whose bootstrap's `config_hash` matches
  `sha256(json.dumps(config, sort_keys=True))`; FIFO-spawn when held-dead or stopped; otherwise
  (dead bootstrap, or a different config) shut the bootstrap down and launch a fresh one. It
  returns a `BootstrapProcessProxy`.
- Claims `owner.lock` with a per-instance token; a lock held by a different live owner raises
  `BootstrapError`.
- `kill` stops the daemon through the FIFO (the bootstrap stays for the next spawn); `reset()`
  stops a running daemon before restored code is spawned.
- `transport_for(transport)` and `socket_path` (`<run_dir>/worker.sock`): the pipe-transport
  substitution.

`BootstrapProcessProxy(run_dir, pinned_generation, ...)`: a Popen-shaped view of one
incarnation (`pid`, `poll()`, `wait()`, `terminate()`, `kill()`, `returncode`). `superseded`
is true when it reports an exit only because a newer incarnation is running; the Supervisor
then rebinds without counting a crash.

---

## Fleet

### `FleetManager(root)`

Creates `root` (0700). One run directory per service.

| Method | Behavior |
|--------|----------|
| `launch(name, daemon_cmd, graceful_timeout=30.0, group=None, priority=0, respawn="auto", health=None, env=None, cwd=None, recovery=None) -> BootstrapHandle` | Atomic `mkdir` of the run dir: a live bootstrap already there raises `BootstrapError`; a dead one's dir is reconciled first. `env` is a delta over the caller's environment. Writes `meta.json`; a changed resurrection record pushes the old one onto `meta.history.json` and sets `changed_at`. |
| `get(name)` | Handle for a known service. |
| `restart(name, timeout=10.0) -> int` | FIFO restart; a dead bootstrap is resurrected from `meta.json`. |
| `stop(name, keep_bootstrap=False, timeout=15.0)` | FIFO `exit` (or `stop` with `keep_bootstrap`). |
| `shutdown(timeout=15.0) -> dict` | Ordered: ascending priority, then name; hold-mode services with a live owner last. Returns `{"order", "stopped", "skipped"}`; failures are collected and raised at the end. |
| `stop_all(timeout=15.0)` | Emergency, unordered. |
| `services()`, `status(name)`, `status_all()` | See below. |
| `status_running()`, `status_stopped()`, `status_error()`, `status_degraded()`, `status_quarantined()` | Filtered `status_all()`. |
| `health_all() -> dict` | `health.json` of each service. |

`status(name)` keys: `name`, `bootstrap_alive`, `daemon_alive`, `daemon_pid`, `restarts`,
`reaped_children`, `generation`, `respawn`, `group`, `priority`, `health`, `status`.
`status` is computed:

| Status | When |
|--------|------|
| `quarantined` | `health.json` says quarantined (overrides the rest) |
| `stopped` | no live bootstrap, or state `stopped` or unreadable |
| `degraded` | `health.json` says degraded (the ladder is above `restart`) |
| `error` | state `held-dead` or `backoff` |
| `running` | bootstrap and daemon alive |

### Health probes (`meta.json` `health`)

| Spec | Healthy when |
|------|--------------|
| `null` or `{"type": "pid"}` (default) | the daemon is alive |
| `{"type": "heartbeat-file", "path": P, "max_age": S}` | `P` (relative to the run dir) modified within `S` s |
| `{"type": "cmd", "argv": [...], "timeout": S}` | `argv` exits 0 within `S` s (default timeout applies when omitted) |

An invalid spec makes the health loop warn and use the pid probe.

### `FleetHealthLoop`

`FleetHealthLoop(fleet, interval=10.0, unhealthy_threshold=3, grace=30.0, crash_threshold=3,
crash_window=600.0)`. `crash_threshold` and `crash_window` are kept as attributes and no longer
drive anything.

- `tick() -> dict[str, dict]` checks every service once and writes `health.json`; `run()`
  loops until `stop()` or SIGTERM/SIGINT; `acquire()`/`release()` claim `watch.lock` (a
  second loop on one root raises `WatchLockError`, exit 1 from the CLI).
- `register(name, check)` / `unregister(name)`: a programmatic check overrides the probe.
- Auto-mode services run the recovery ladder. Failures: `unhealthy_threshold` consecutive
  failed checks past `grace` after a generation change, each new daemon death recorded `died`,
  each dead bootstrap. Rungs: `restart` (the bootstrap's own respawn, plus a CAS restart for an
  alive but unhealthy daemon); `rollback` (write the newest `meta.history.json` record back as
  `meta.json`, pushing the failing one onto history, and relaunch); `older` (further history
  records); `clean` (`clean_cmd`, then a fresh bootstrap); `quarantine` (CAS FIFO `stop`,
  reprobe with FIFO `spawn`; for `not_found` the reprobe is skipped until the command
  resolves). A relaunch with a new record or an operator restart re-arms.
- `health.json` `status` is `healthy`, `unhealthy`, `degraded` (ladder above restart) or
  `quarantined`, with the ladder state under `recovery`.
- Hold-mode services are only reported; their Supervisor runs the ladder.

---

## MCP servers

- `hearthphoenix.mcp_schema`: `tool_from_callable(name, fn)` builds an MCP tool dict (name,
  docstring description, JSON schema from type hints; JSON-serializable defaults are written as
  `"default"`; an unannotated parameter gets `{}`); `generate_tools(worker, include=None)` for
  every public method; `schema_fingerprint(tools)`.
- `hearthphoenix.mcp_server.McpWorkerServer(worker, include=None)`: JSON-RPC 2.0 over stdio
  (`initialize`, `tools/list`, `tools/call`); `serve(in_stream=None, out_stream=None)`;
  `swap_worker(new_worker)` regenerates the tools and notifies the client when they changed. A
  line that is not a JSON object gets error -32600. `serverInfo.version` is
  `hearthphoenix.__version__`.
- `hearthphoenix.herd`: `build_server(root)` is `McpWorkerServer(FleetManager(root))`;
  `main()` resolves `--root` then `$HEARTH_PHOENIX_FLEET_ROOT` (neither: exit 2).

```python
# doctest: run
from hearthphoenix.mcp_schema import tool_from_callable

def launch(name: str, priority: int = 0, note=None) -> dict:
    """Start a service."""

assert tool_from_callable("launch", launch) == {
    "name": "launch",
    "description": "Start a service.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "priority": {"type": "integer", "default": 0},
            "note": {"default": None},
        },
        "required": ["name"],
    },
}
```

---

## Logging

- `configure_logging(json_format=False, level="INFO")` puts one stderr handler on the
  `hearthphoenix` logger (JSON lines with `json_format=True`). An invalid level warns and uses
  `INFO`.
- `auto_configure()` does the same from `HEARTH_PHOENIX_LOG_FORMAT` and
  `HEARTH_PHOENIX_LOG_LEVEL`; unusable values warn and use the defaults.
- Recovery events are logged on `hearthphoenix.recovery`.

---

## Environment variables

### Read by the library

| Variable | Values | Default | Read by |
|----------|--------|---------|---------|
| `HEARTH_PHOENIX_CONTRACTS` | `on`/`off` (`1`/`0`) | `on` | contract decorators, `register_io_contract` enforcement |
| `HEARTH_PHOENIX_LOG_FORMAT` | `text`, `json` | `text` | `auto_configure()` |
| `HEARTH_PHOENIX_LOG_LEVEL` | logging level name | `INFO` | `auto_configure()` |
| `HEARTH_PHOENIX_FLEET_ROOT` | directory | unset | `hearthphoenix fleet`, `bootstrap` (sugar), `herd` |
| `HEARTH_PHOENIX_TRANSPORT` | transport name | `rest` | `endpoint_from_env()` in the worker |

### Written into the worker's environment

| Variable | Written by | Meaning |
|----------|-----------|---------|
| `HEARTH_PHOENIX_TRANSPORT` | every transport and adapter | `rest`, `socket`, `file`, `pipe`, `cli`, `http_adapter`, `socket_adapter`, `pipe_adapter`, `cli_adapter` |
| `HEARTH_PHOENIX_REST_PORT` | `RestTransport` | HTTP port |
| `HEARTH_PHOENIX_SOCKET_PATH` | `SocketTransport`, `SocketAdapter` | Unix socket path |
| `HEARTH_PHOENIX_SOCKET_HOST`, `HEARTH_PHOENIX_SOCKET_PORT` | socket TCP mode | TCP address |
| `HEARTH_PHOENIX_HEARTBEAT_PATH` | `FileTransport` | heartbeat file |
| `HEARTH_PHOENIX_HEARTBEAT_INTERVAL` | you, optionally | heartbeat period (default 1.0) |
| `HEARTH_PHOENIX_CLI_HEALTH_CMD` | `CliTransport` | the health command (informational) |
| `HEARTH_PHOENIX_HTTP_HOST`, `HEARTH_PHOENIX_HTTP_PORT`, `HEARTH_PHOENIX_HTTP_BACKEND_URL` | `HttpAdapter` | HTTP address |
| `HEARTH_PHOENIX_CLI_CMD` | `CliAdapter` | the adapter command |
| `HEARTH_PHOENIX_BOOTSTRAP_FIFO`, `HEARTH_PHOENIX_BOOTSTRAP_STATE` | the bootstrap | control FIFO and state file of the daemon's bootstrap |

---

## Missing settings

Spec 5.2.18: a missing, unset or unusable setting never blocks. Decided defaults:

| Setting | Default used |
|---------|--------------|
| bootstrap `--fifo`, `--state` | `cmd.fifo`, `state.json` in `${XDG_RUNTIME_DIR:-/tmp}/hearthphoenix-<uid>/<argv0 basename>-<pid>/` (0700) |
| socket endpoint with no path or port | Unix socket `<runtime dir>/worker-<pid>.sock` |
| file endpoint with no heartbeat path | `<runtime dir>/worker-<pid>.heartbeat.json` |
| unknown `HEARTH_PHOENIX_TRANSPORT` | `rest` |
| `Supervisor` without `worker_cmd` | derived from `worker_path` |
| `update()` without `worker_path` | derived from `worker_cmd` |
| `CliAdapter` with frontend or bidirectional | backend |
| unknown adapter direction string | the adapter's default direction |
| pipe transport under a bootstrap | socket transport in the service run dir |
| bad recovery keys, timeouts, intervals, thresholds, CLI option values | their defaults |

`<runtime dir>` falls back to a fresh `mkdtemp` directory (with a WARNING) when
`${XDG_RUNTIME_DIR:-/tmp}/hearthphoenix-<uid>` cannot be made private to the user.

Kept as hard errors, because going on would do damage: a duplicate launch over a live
bootstrap, an owner lock held by a live foreign owner, a generation (CAS) mismatch, a FIFO line
of 4096 bytes or more, contract violations, `update()` when no worker path can be derived, and
a fleet command with no fleet root (the root names which services to act on).

---

## Common gotchas

1. **Guard `app.start()`.** Contract discovery imports every `.py` worker at Supervisor start
   and after each committed update; an unguarded `app.start()` would start a worker during
   that import.
2. **Contract methods are called with no arguments** during verification. Give every
   parameter a default.
3. **`worker_path` must be what `worker_cmd` runs**, or update and rollback replace the wrong
   file.
4. **`wrap_worker()` uses `FileTransport`** and `snapshot_dir=".snapshots"` relative to the
   current directory unless told otherwise.
5. **The contract cache keys on the worker file only.** Delete
   `~/.hearthphoenix/<hash>/` after changing an imported module.
6. **A pipe transport cannot reach a worker under a bootstrap**; `BootstrapLifecycle` swaps in
   a socket transport and says so.
7. **Hold mode without an owner is inert.** A hold-mode fleet service whose daemon dies stays
   `held-dead` until a Supervisor attaches.
8. **`bootstrap.log` grows without bound.** Rotate it with logrotate `copytruncate`.
9. **Port 9876 is only a default.** Tests and parallel workers should use free ports.
