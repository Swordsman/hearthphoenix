> Historical backup, not maintained: describes an early version; see README.md and readme-docs/ for 0.3.0 (for example `unrecoverable` is now `quarantined`, and `Supervisor.wrap()` is deprecated).

# HearthPhoenix

Supervisor/worker harness with pluggable transports and hotswap capability.

## Architecture

```
┌─────────────┐     Transport     ┌─────────────┐
│  Supervisor │  ◄──────────────► │   Worker    │
│  (parent)   │   (pluggable)     │  (child)    │
└─────┬───────┘                   └─────────────┘
      │
      ▼
┌──────────────┐    ┌─────────────┐
│ SnapshotManager│   │ WorkerLifecycle│
│  (.safe)     │    │ (spawn/kill)  │
└──────────────┘    └─────────────┘
```

- **Supervisor** — immortal parent process; monitors child via Transport
- **Worker** — disposable child subprocess containing all business logic
- **Transport** — pluggable parent↔child channel (REST, socket, file, pipe, CLI)
- **SnapshotManager** — immutable versioned backups with `.safe` pointer
- **WorkerLifecycle** — spawn, graceful kill, await health, rollback & restart

## Quick Start

### Minimal Wrap Example

The fastest way to get started is with `Supervisor.wrap()`, which auto-detects
worker capabilities and wires up a sensible default configuration:

```python
from hearthphoenix import Supervisor

supervisor, report = Supervisor.wrap("./worker.py")
print(report.guarantee_level)  # e.g. GuaranteeLevel.GRACEFUL

supervisor.start()
supervisor.update("./worker_v2.py")  # transactional hotswap
supervisor.stop()
```

### Manual Supervisor Setup

```python
from hearthphoenix import Supervisor, WorkerLifecycle, SnapshotManager
from hearthphoenix.transports import RestTransport
from hearthphoenix.health import HealthResult, HealthStatus

transport = RestTransport(port=9876)
snapshots = SnapshotManager("./snapshots")
lifecycle = WorkerLifecycle()

def health_check():
    return HealthResult(status=HealthStatus.HEALTHY)

supervisor = Supervisor(
    transport=transport,
    snapshot_manager=snapshots,
    lifecycle=lifecycle,
    health_check=health_check,
    worker_cmd=["python", "worker.py"],
    worker_path="./worker.py",
)

supervisor.start()
supervisor.update("./worker_v2.py")  # transactional hotswap
supervisor.stop()
```

### Worker

```python
from hearthphoenix.worker import WorkerApp

app = WorkerApp()

@app.health_check
def health():
    return {"status": "ok"}

@app.run
def main():
    # business logic here
    pass

if __name__ == "__main__":
    app.start()
```

## Transports

| Transport | Mechanism | Use Case |
|-----------|-----------|----------|
| `RestTransport` | HTTP localhost | Easy debugging, language agnostic |
| `SocketTransport` | Unix domain socket | Fast local-only binary protocol |
| `FileTransport` | Shared JSON heartbeat | No ports, simple polling |
| `PipeTransport` | stdin/stdout JSON lines | No filesystem, direct pipe |
| `CliTransport` | Command + exit code | One-shot or polling workers |

## Interface Translation & Wrapping Layer

HearthPhoenix can wrap external daemons (processes you do not control) and expose them through multiple frontend interfaces simultaneously. A dedicated `TranslationEngine` converts messages between each frontend's wire format and the daemon's native backend protocol.

```
                    ┌──────────────────────────────────┐
 HTTP caller ──────→│ :8080/health    ──┐              │
                    │                    │              │
 Socket caller ────→│ /tmp/hp.sock     ──┤              │
                    │                    ├──→ anobios   │
  CLI caller ──────→│ hearthphoenix     │   (socket)   │
                    │   health           │              │
 Pipe caller ──────→│ stdin JSON lines ──┘              │
                    │                                  │
                    │  FileHealthMonitor               │
                    │  (reads /tmp/anobios.heartbeat)  │
                    └──────────────────────────────────┘
```

### Quick Start — Daemon Wrapper

```python
from hearthphoenix import Supervisor
from hearthphoenix.wrappers.adapters import SocketAdapter, HttpAdapter

wrapper, report = Supervisor.wrap_daemon(
    ["./anobios"],
    backend=SocketAdapter("backend", socket_path="/tmp/anobios.sock", direction="backend"),
    frontends=[
        HttpAdapter("http", port=8080, direction="frontend"),
        SocketAdapter("socket", socket_path="/tmp/hp.sock", direction="frontend"),
    ],
)

wrapper.start()
wrapper.status()   # daemon PID, health, frontend states
wrapper.toggle_frontend("http", enabled=False)
wrapper.stop()
```

### Adapters

| Adapter | Direction | Wire Format | Passthrough |
|---------|-----------|-------------|-------------|
| `SocketAdapter` | frontend / backend / bidirectional | JSON lines over Unix socket (TCP fallback) | Yes |
| `HttpAdapter` | frontend / backend / bidirectional | HTTP/1.1 REST, JSON body | Yes |
| `CliAdapter` | frontend / backend / bidirectional | Subprocess invocation, stdin/stdout JSON | Yes |
| `PipeAdapter` | frontend / backend / bidirectional | stdin/stdout JSON lines | Yes |

All adapters implement `InterfaceAdapter` and support:

- `start()` / `stop()` — bind/listen or connect/disconnect
- `send(message, timeout=30.0) -> Message` — request/response with canonical `Message` type
- `health_check(timeout) -> HealthResult`
- `supports_passthrough` — skip structural translation when frontend and backend share the same protocol

### `DaemonWrapper`

Top-level orchestrator that owns the daemon lifecycle, `InterfaceRegistry`, `TranslationEngine`, and optional `FileHealthMonitor`.

**Constructor:**

```python
DaemonWrapper(
    daemon_cmd: list[str],
    backend: InterfaceAdapter,
    frontends: list[InterfaceAdapter],
    lifecycle: WorkerLifecycle | None = None,
    health_check: Callable[[], HealthResult] | None = None,
    file_monitor: FileHealthMonitor | None = None,
)
```

**Methods:**

- `start()` — spawn daemon, start backend adapter, start all enabled frontends
- `stop()` — stop frontends, backend, and kill daemon gracefully
- `status()` — report daemon PID, state, frontend statuses, backend health, file monitor health
- `toggle_frontend(name, enabled)` — enable or disable a frontend at runtime

### `TranslationEngine`

Routes messages from any frontend adapter to the backend adapter. Automatically detects passthrough compatibility (same protocol type + `supports_passthrough=True`) to skip unnecessary structural transformation.

- Enforces a 1 MB message-size limit
- Returns error `Message` on backend timeout (never raises)
- Propagates backend errors to the frontend with metadata

### `FileHealthMonitor`

Non-adapter component that polls a heartbeat file written by the daemon.

```python
from hearthphoenix.wrappers import FileHealthMonitor

monitor = FileHealthMonitor("/tmp/anobios.heartbeat", stale_timeout=30.0)
result = monitor.health_check()   # HEALTHY | DEGRADED | UNHEALTHY
status = monitor.read_status()    # parsed JSON dict or None
```

Results appear in `DaemonWrapper.status()["file_monitor"]` but do **not** affect the wrapper state machine (backend health is canonical).

### Health Aggregation Policy

When multiple adapters are present, health is aggregated as follows:

1. **Backend health is canonical.** It drives the `DaemonWrapper` state machine (`running`, `degraded`, `unrecoverable`; in 0.3.0 the states are `cold`, `running`, `degraded`, `quarantined`).
2. **Frontend health is advisory.** Reported in `status()["frontends"]` but does not affect state.
3. **FileHealthMonitor is advisory.** Reported in `status()["file_monitor"]` but does not affect state.
4. **Custom health callable overrides backend health.** If provided to `DaemonWrapper`, it is used for state-machine decisions.

### Queue Overflow Policy

Each frontend adapter has a bounded queue (default 100 messages). When full:

1. The oldest message is dropped (FIFO eviction).
2. The new message is enqueued.
3. An error `Message` is returned to the caller:
   ```python
   Message(action="error", payload={"reason": "queue_overflow", "dropped": 1})
   ```

### Entry Points

`Supervisor.wrap()` is deprecated and replaced by two explicit classmethods:

- `Supervisor.wrap_worker(script_path, **kwargs)` — existing worker wrapping behavior
- `Supervisor.wrap_daemon(daemon_cmd, backend=..., frontends=[...], **kwargs)` — daemon wrapping mode

Both return a `(instance, CapabilityReport)` tuple.

## Update Flow

1. **Validate** new source (syntax check)
2. **Snapshot** current version
3. **Stop** old worker (graceful → forceful)
4. **Start** new worker
5. **Health-check** via transport
6. **Commit** (promote to `.safe`) or **Rollback** (restore `.safe`)

## API Reference

### `Supervisor`

Owns transport, snapshot manager, and worker lifecycle.

```python
Supervisor(
    transport: Transport,
    snapshot_manager: SnapshotManager,
    lifecycle: WorkerLifecycle,
    health_check: Callable[[], HealthResult] | HealthCheck | None = None,
    *,
    worker_cmd: list[str] | None = None,
    worker_path: str | Path | None = None,
    crash_threshold: int = 3,
    crash_window: float = 30.0,
    cooldown_seconds: float = 10.0,
)
```

**Methods:**

- `start()` — Start the supervisor and the initial worker.
- `stop()` — Stop the supervisor and worker.
- `update(source_path)` — Transactional update: validate, snapshot, swap, health-check, commit/rollback. Returns a dict with keys `"success"`, `"action"`, and `"health"`.
- `status()` — Return supervisor status dict including `started`, `worker_pid`, `state`, `transport_connected`, `crash_count`, `snapshots`, `guarantee_level`, etc.
- `reconfigure(transport=None, snapshot_manager=None, lifecycle=None, health_check=None)` — Swap injected dependencies without restarting the supervisor process.
- `classmethod wrap(script_path, **kwargs)` — Auto-configure a Supervisor based on detected capabilities. Returns `(supervisor, CapabilityReport)`.

### `WorkerLifecycle`

Manages the lifecycle of a worker subprocess.

```python
WorkerLifecycle(log_mode: str = "devnull")
```

`log_mode` options: `"devnull"` (default), `"inherit"`, `"file"`.

**Methods:**

- `spawn(cmd, config)` — Spawn a worker subprocess with config as environment variables. Returns `subprocess.Popen`.
- `kill(proc, graceful_timeout=5.0)` — Send SIGTERM, then SIGKILL if needed. Returns `True` if graceful, `False` if SIGKILL was required.
- `await_healthy(health_check_fn, timeout=10.0, retries=5)` — Poll until healthy or exhausted. Returns `HealthResult`.
- `rollback_and_restart(safe_path, target_path, cmd, config)` — Restore safe version and spawn a new worker.

### `SnapshotManager`

Immutable versioned backups with `.safe` promotion.

```python
SnapshotManager(snapshot_dir: str | Path, max_snapshots: int = 10)
```

**Methods:**

- `snapshot(source_path, label=None)` — Create a timestamped backup. Returns `Snapshot`.
- `promote(snapshot)` — Promote a snapshot to the `.safe` slot.
- `restore(target_path)` — Restore the safe snapshot to `target_path`. Returns the restored `Path`.
- `prune(keep=5)` — Remove old snapshots, keeping the most recent.
- `get_safe_path()` — Return the path to the current safe snapshot, or `None`.
- `list_snapshots()` — Return a list of `Snapshot` objects, newest first.

### `Transport` (ABC)

Pluggable parent↔child communication channel.

**Abstract methods:**

- `configure() -> dict[str, str]` — Return environment variables for the child.
- `health_check(timeout: float) -> HealthResult`
- `is_connected() -> bool`

**Optional hooks:**

- `on_supervisor_start()`
- `on_supervisor_stop()`
- `shutdown(graceful=True)`

**Implementations:**

- `RestTransport(port=9876)` — HTTP health endpoint.
- `SocketTransport(socket_path=None, port=None)` — Unix domain socket (TCP fallback on Windows).
- `FileTransport(heartbeat_path=None)` — Shared JSON heartbeat file.
- `PipeTransport()` — stdin/stdout JSON lines.
- `CliTransport(health_cmd=None)` — Command + exit code health check.

### `WorkerApp` SDK

Base class for HearthPhoenix worker applications.

```python
from hearthphoenix.worker import WorkerApp

app = WorkerApp()

@app.health_check
def health():
    return {"status": "ok"}

@app.run
def main():
    pass

@app.shutdown
def cleanup():
    pass

app.start()
```

Decorators:

- `@app.health_check` — Register a health check function.
- `@app.run` — Register the main entry point (required).
- `@app.shutdown` — Register a shutdown handler.

### `CrashLoopDetector`

Sliding-window crash counter with escalation to unrecoverable (in 0.3.0 it only counts; the recovery ladder decides and `unrecoverable` no longer exists).

```python
CrashLoopDetector(
    threshold=3,
    window_seconds=30.0,
    max_restarts=10,
    restart_window_seconds=300.0,
)
```

**Methods:**

- `record_crash() -> bool` — Record a crash. Returns `True` if a crash loop is detected.
- `record_restart()` — Record a restart attempt.
- `give_up() -> bool` — Returns `True` when max restarts within the restart window have been exceeded.
- `reset()` — Clear all recorded crashes and restarts.

**Properties:**

- `crash_count` — Current number of crashes inside the window.
- `restart_count` — Current number of restarts inside the restart window.

### `configure_logging()`

```python
from hearthphoenix import configure_logging

configure_logging(json_format=False, level="INFO")
```

Configure root logging for HearthPhoenix. `json_format=True` emits structured JSON logs.

## Configuration

HearthPhoenix respects the following environment variables:

| Variable | Description | Default |
|----------|-------------|---------|
| `HEARTH_PHOENIX_CONTRACTS` | Enable/disable runtime contract checking (`1` or `0`) | `1` |
| `HEARTH_PHOENIX_LOG_FORMAT` | Log format: `text` or `json` | `text` |
| `HEARTH_PHOENIX_LOG_LEVEL` | Logging level: `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` | `INFO` |

Transport-specific variables are injected into the worker environment by each transport's `configure()` method.

## Capability Detection & Guarantee Levels

HearthPhoenix can introspect a worker script to determine how safely it can be hotswapped.

### Guarantee Levels

| Level | Name | Meaning |
|-------|------|---------|
| 0 | `BRUTE_FORCE` | SIGKILL, cold start, no verification |
| 1 | `GRACEFUL` | SIGTERM handler detected |
| 2 | `HEALTH_VERIFIED` | Health endpoint detected |
| 3 | `STATE_PRESERVING` | State serialization hooks detected |
| 4 | `FULL_COOPERATION` | Full WorkerApp with contracts |

### Detected Capabilities

- `SIGTERM_HANDLER` — script handles `SIGTERM` or `SIGINT`
- `HEALTH_CHECK` — script defines `health()`, `health_check()`, `status()`, or a `/health` route
- `STATE_SERIALIZATION` — script defines `serialize_state` / `deserialize_state` or `checkpoint` / `restore`
- `WORKER_APP` — script subclasses `WorkerApp` from `hearthphoenix.worker`
- `KNOWN_TRANSPORT` — script references `HEARTH_PHOENIX_TRANSPORT` or imports from `hearthphoenix.transports`

### Auto-Configuration with `Supervisor.wrap()`

```python
from hearthphoenix import Supervisor

supervisor, report = Supervisor.wrap("./worker.py")
print(report.guarantee_level)  # GuaranteeLevel.GRACEFUL
supervisor.start()
```

`wrap()` returns a `(supervisor, report)` tuple. The supervisor is pre-configured with a default transport, and the report tells you what hotswap guarantees are available.

### Interpreting `CapabilityReport`

```python
report.detected          # set of Capability enums found
report.missing           # set of Capability enums not found
report.guarantee_level   # highest GuaranteeLevel achievable
report.risks             # human-readable warnings
report.recommendations   # suggestions to improve cooperation
```

`supervisor.status()` also includes:
- `guarantee_level` — current guarantee level name
- `detected_capabilities` — list of detected capability values
- `missing_capabilities` — list of missing capability values
- `hotswap_risk` — consolidated risk warning string

## Troubleshooting

### Process leaks

If workers are not shutting down cleanly, ensure your worker handles `SIGTERM`:

```python
import signal

def handler(signum, frame):
    # cleanup and exit
    pass

signal.signal(signal.SIGTERM, handler)
```

Or use the WorkerApp SDK which installs a graceful shutdown handler automatically.

### Health check timeouts

- Increase `timeout` and `retries` in `WorkerLifecycle.await_healthy()`.
- Ensure the worker's health endpoint is responsive before the supervisor starts checking.
- For `PipeTransport`, verify the worker is actually writing JSON lines to stdout.

### Transport misconfiguration

- Check `supervisor.status()["transport_connected"]` — if `False`, the worker may not be using the expected transport.
- Verify environment variables: `HEARTH_PHOENIX_TRANSPORT` must match the transport class used by the supervisor.
- For `SocketTransport` on Windows, ensure the port is available and not blocked by a firewall.

## Testing

```bash
python -m pytest
```

The test suite includes:

- **Unit tests** for core components (`test_supervisor.py`, `test_health.py`, `test_lifecycle.py`, etc.)
- **Transport tests** (`tests/test_transports/`)
- **Wrapper tests** (`tests/test_wrappers_*.py`, `tests/test_translation_engine.py`, `tests/test_interface_registry.py`, `tests/test_health_monitor.py`, `tests/test_daemon_wrapper.py`)
- **Adapter tests** (`tests/test_wrappers_adapters/`)
- **Integration tests** (`tests/integration/`) including spike and full daemon-wrapper integration tests

## License

MIT
