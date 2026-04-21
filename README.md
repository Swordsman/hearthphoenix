# HearthPhoenix 🔥🐦

> *"A service that crashes in flames and rises from its own ashes."*

**HearthPhoenix** is a minimal, framework-agnostic Python library that abstracts
self-healing service patterns found in production systems. It gives any Python
service:

- **Versioned snapshots** — timestamped backups with a promoted *safe* slot
- **Crash-loop detection** — sliding-window threshold (e.g. 3 crashes in 30 s)
- **Self-updating** with **automatic rollback** on health-check failure
- **Graceful shutdown** with state-preservation hooks
- **Health monitoring** — background thread with configurable interval / timeout

---

## Install

```bash
pip install -e .
```

Or copy the `hearthphoenix/` package into your project.

---

## Quick Start

```python
from hearthphoenix import HearthPhoenixService
from hearthphoenix.health import HealthResult, HealthStatus

class MyService(HearthPhoenixService):
    def health_check(self) -> HealthResult:
        # Your probe here (ping DB, check queue, hit an endpoint, ...)
        if self._db.ping():
            return HealthResult(status=HealthStatus.HEALTHY, message="ok")
        return HealthResult(status=HealthStatus.UNHEALTHY, message="db down")

    def on_rollback(self) -> None:
        # Clear caches, notify pager, etc.
        self._cache.clear()

    def on_stop(self) -> None:
        # Flush buffers, close sockets, persist ephemeral state
        self._db.close()

service = MyService(
    name="my-api",
    code_path="./src",          # what gets snapshotted & rolled back
    snapshot_dir="./snapshots",
)

service.start()

# Later ... push new code and hot-reload with auto-rollback on failure
result = service.update("./src-v2")
print(result)  # {"success": True/False, "rolled_back": True/False, ...}

service.stop()
```

---

## Architecture

```
┌─────────────────────────────────────────┐
│         HearthPhoenixService            │
│  (abstract base — you implement health) │
├─────────────────────────────────────────┤
│  ┌─────────────┐   ┌─────────────────┐  │
│  │  Snapshot   │   │  HealthMonitor  │  │
│  │  Manager    │   │  (bg thread)    │  │
│  └──────┬──────┘   └─────────────────┘  │
│         │                               │
│  ┌──────┴──────┐   ┌─────────────────┐  │
│  │ SelfUpdater │   │ CrashLoopDetector│  │
│  │ (swap+roll) │   │ (sliding window) │  │
│  └─────────────┘   └─────────────────┘  │
└─────────────────────────────────────────┘
```

### Patterns Extracted

| Pattern | Source File | HearthPhoenix Abstraction |
|---------|-------------|---------------------------|
| Snapshot before update | `bridge_supervisor.ps1` `Backup-CurrentServer` | `SnapshotManager.create_snapshot()` |
| Promoted safe version | `bridge_supervisor.ps1` `.safe` fallback | `SnapshotManager.promote_to_safe()` |
| Crash-loop detection | `bridge_supervisor.ps1` `Test-CrashLoop` | `CrashLoopDetector` |
| Health monitoring | `bridge_supervisor.ps1` monitor loop | `HealthMonitor` (bg thread) |
| Hot reload + rollback | `bridge_update.py` + supervisor fallback | `SelfUpdater.update()` |
| Graceful shutdown | `restart.flag` / `shutdown.flag` | `stop()` + `on_stop()` hooks |
| Timestamped backups | `claude_bridge_server.py` `/backup` | `SnapshotManager` metadata |

---

## API Reference

### `HearthPhoenixService`

| Method | Purpose |
|--------|---------|
| `start()` | Begin service + health monitor; auto-snapshot if needed |
| `stop()` | Graceful shutdown; calls `on_stop()` |
| `snapshot(label)` | Save current `code_path` as a known-good backup |
| `update(new_code_path)` | Atomic swap + health check + auto-rollback |
| `get_version()` | Current version (auto-detected or user-set) |
| `get_status()` | Full observability dict |
| `health_check()` | **Abstract** — implement your probe |
| `on_rollback()` | **Override** — callback after rollback |
| `on_stop()` | **Override** — cleanup / state persistence |

### `SnapshotManager`

| Method | Purpose |
|--------|---------|
| `create_snapshot(source, label)` | Timestamped copy |
| `promote_to_safe(name)` | Make snapshot the rollback target |
| `restore_snapshot(name, dest)` | Restore to arbitrary path |
| `get_safe_version()` | Path to known-good backup |
| `list_snapshots()` | Newest-first list with metadata |

### `HealthMonitor`

| Method | Purpose |
|--------|---------|
| `start()` | Background thread begins polling |
| `stop()` | Stop polling |
| `get_status()` | Latest `HealthStatus` |
| `is_healthy()` | Boolean convenience |

### `CrashLoopDetector`

| Method | Purpose |
|--------|---------|
| `record_crash()` | Returns `True` when threshold crossed |
| `reset()` | Clear crash history |
| `crash_count` | Current crashes inside the window |

### `SelfUpdater`

| Method | Purpose |
|--------|---------|
| `update(new, current, ...)` | Full update flow with rollback |
| `rollback(current)` | Manual rollback to safe version |

---

## Example

See `examples/example_service.py` for a runnable HTTP service that exposes
`/status`, `/health`, `/update`, and `/stop` endpoints. You can curl it to
trigger updates and watch automatic rollback in action.

---

## License

MIT
