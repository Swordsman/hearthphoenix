# HearthPhoenix

Supervisor/worker harness with pluggable transports and hotswap capability.

## Architecture

```
┌─────────────┐     Transport     ┌─────────────┐
│  Supervisor │  ◄──────────────► │   Worker    │
│  (parent)   │   (pluggable)     │  (child)    │
└──────┬──────┘                   └─────────────┘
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

### Supervisor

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

## Update Flow

1. **Validate** new source (syntax check)
2. **Snapshot** current version
3. **Stop** old worker (graceful → forceful)
4. **Start** new worker
5. **Health-check** via transport
6. **Commit** (promote to `.safe`) or **Rollback** (restore `.safe`)

## Testing

```bash
python -m pytest
```

## License

MIT
