# HearthPhoenix

**Supervisor/worker harness with pluggable transports and transactional hotswap.**

HearthPhoenix lets you update a running Python process without downtime. If the
new version fails its health check, the supervisor rolls back to the
last-known-good snapshot automatically. No manual intervention, no lost state.

It also wraps external daemons you can't modify — exposing them through HTTP,
socket, CLI, and pipe interfaces simultaneously with protocol translation.

---

## Install

```bash
pip install -e .
# or for dev tools:
pip install -e ".[dev]"
```

Requires Python 3.10+.

---

## Quick Start

```python
from hearthphoenix import Supervisor

# Auto-detect capabilities, pick a transport, wire everything up
supervisor, report = Supervisor.wrap_worker("./worker.py")
print(report.guarantee_level)  # e.g., "HEALTH_VERIFIED"

supervisor.start()
supervisor.update("./worker_v2.py")  # transactional hotswap
supervisor.stop()
```

---

## What's Inside

| You want to... | Read this |
|---------------|-----------|
| Get started immediately | [readme-docs/USAGE.md](readme-docs/USAGE.md) |
| Understand how it works | [readme-docs/ARCHITECTURE.md](readme-docs/ARCHITECTURE.md) |
| Look up a specific class or method | [readme-docs/API.md](readme-docs/API.md) |
| See runnable examples | [examples/](examples/) |

---

## Core Concepts

- **Supervisor** — immortal parent process; monitors and hotswaps a worker.
- **Worker** — disposable child subprocess containing business logic.
- **Transport** — pluggable channel: REST, Unix socket, file, pipe, or CLI.
- **SnapshotManager** — versioned backups with automatic rollback.
- **Contracts** — optional system for proving operations work (GUARANTEED vs BEST_EFFORT).
- **DaemonWrapper** — wraps external daemons with multiple frontend interfaces.

---

## Transports (Pick One)

| Transport | Mechanism | Use Case |
|-----------|-----------|----------|
| `RestTransport` | HTTP localhost | Easy debugging, language-agnostic |
| `SocketTransport` | Unix domain socket | Fast, local-only |
| `FileTransport` | Shared JSON heartbeat | No ports, simple polling |
| `PipeTransport` | stdin/stdout JSON lines | No filesystem, direct pipe |
| `CliTransport` | Command + exit code | One-shot or polling |

---

## Run Tests

```bash
python -m pytest
```

---

## License

MIT
