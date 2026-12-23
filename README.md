# HearthPhoenix

**Process supervisor library for Python: pluggable health transports, transactional hotswap, an autonomous recovery ladder, and a bootstrap-supervised fleet.**

HearthPhoenix runs a worker as a child process, checks its health over a transport you
choose, and swaps in a new version transactionally: snapshot, stop the old worker, start
the new one, check health, then commit or roll back to the last known good snapshot.
When a worker keeps failing at runtime, a recovery ladder escalates through restart,
rollback, older checkpoints and a clean restart, and finally quarantines it with
scheduled reprobes. No step waits for a person.

It also wraps external daemons you cannot modify behind HTTP, Unix socket and pipe
frontends, and runs long-lived services under a subreaper bootstrap so a daemon can be
replaced without its process tree collapsing.

Version 0.3.0. Python 3.10+, Linux. Zero runtime dependencies (standard library only).

---

## Install

```bash
pip install -e .
# with test and build tools:
pip install -e ".[dev]"
```

This installs the `hearthphoenix` command (`python -m hearthphoenix` is equivalent).

The optional s-expression transforms need `pisces`, which is not on PyPI: put a source
checkout on `PYTHONPATH` (tested with pisces 0.1.0, commit `928b8fe`). Without it those
features and their tests are skipped.

---

## Quick start

A supervised worker, one committed update and one rolled-back update. This block is run
by `tests/test_docs_examples.py`.

```python
# doctest: run
import sys
import tempfile
import textwrap
from pathlib import Path

from hearthphoenix import SnapshotManager, Supervisor, WorkerLifecycle
from hearthphoenix.transports import SocketTransport

WORKER = textwrap.dedent('''
    from hearthphoenix.worker import WorkerApp

    app = WorkerApp()

    @app.health_check
    def health():
        return {"status": "%s"}

    @app.run
    def main():
        app.stopping.wait()

    if __name__ == "__main__":
        app.start()
''')

tmp = Path(tempfile.mkdtemp())
worker = tmp / "worker.py"
worker.write_text(WORKER % "ok")
(tmp / "worker_v2.py").write_text(WORKER % "ok")
(tmp / "worker_bad.py").write_text(WORKER % "unhealthy")

supervisor = Supervisor(
    transport=SocketTransport(socket_path=str(tmp / "worker.sock")),
    snapshot_manager=SnapshotManager(tmp / "snapshots"),
    lifecycle=WorkerLifecycle(),
    worker_cmd=[sys.executable, str(worker)],
    worker_path=worker,
)
supervisor.start(wait_healthy=True)
try:
    assert supervisor.update(tmp / "worker_v2.py")["action"] == "commit"
    result = supervisor.update(tmp / "worker_bad.py")
    assert result["action"] == "rollback", result
    assert result["health"].status.value == "unhealthy"   # why v3 was rejected
    assert supervisor.status()["state"] == "running"      # v2 runs again
finally:
    supervisor.stop()
```

Keep the `if __name__ == "__main__":` guard around `app.start()` in every worker:
contract verification imports the worker file in a subprocess, and an unguarded
`app.start()` would start a worker during that import.

A fleet service from the command line (see [AGENTS.md](AGENTS.md#command-line) for every
subcommand and flag):

```bash
export HEARTH_PHOENIX_FLEET_ROOT=$HOME/.local/state/hp-fleet
hearthphoenix fleet launch --priority 10 myservice -- python -m myservice
hearthphoenix fleet status myservice
hearthphoenix fleet watch &          # health loop; runs the recovery ladder
hearthphoenix fleet shutdown
```

---

## Where to read next

| You want to... | Read this |
|---------------|-----------|
| Walk through the common patterns | [readme-docs/USAGE.md](readme-docs/USAGE.md) |
| Understand how it works | [readme-docs/ARCHITECTURE.md](readme-docs/ARCHITECTURE.md) |
| Look up a class, function, file format or setting | [readme-docs/API.md](readme-docs/API.md) |
| Work on the code (layout, CLI, conventions) | [AGENTS.md](AGENTS.md) |
| See runnable examples (each one is run by the test suite) | [examples/](examples/) |

---

## Core concepts

- **Supervisor**: the policy owner for one worker. Starts it, checks health, runs
  transactional `update()`, and runs the recovery ladder when the worker fails.
- **Worker**: a disposable child process holding the business logic. `WorkerApp` makes
  one in a few lines and serves health over whatever transport the parent configured.
- **Transport**: the parent-side health client (`RestTransport`, `SocketTransport`,
  `FileTransport`, `PipeTransport`, `CliTransport`). The worker-side counterpart is an
  endpoint, chosen by `HEARTH_PHOENIX_TRANSPORT`.
- **SnapshotManager**: timestamped copies of the worker plus a `safe` symlink to the last
  known good version.
- **Recovery ladder**: `restart`, `rollback`, `older`, `clean`, `quarantine`. Failures are
  classified, a failing action is never repeated forever, and quarantine reprobes on a
  schedule and re-arms by itself.
- **Contracts**: optional per-operation guarantees (`GUARANTEED`, `BEST_EFFORT`,
  `NOT_SUPPORTED`, `UNKNOWN`) proved by running declared methods in a subprocess.
- **DaemonWrapper**: wraps an external daemon with several frontend adapters.
- **Bootstrap and FleetManager**: a subreaper process per service, controlled through a
  FIFO, and a directory of such services with ordered shutdown and a health loop.
- **MCP servers**: `hearthphoenix mcp MODULE:CLASS` serves an object's methods over MCP
  stdio; `hearthphoenix herd` serves the fleet manager the same way.

Missing or unusable settings never block: the code picks a sensible default, logs one
WARNING naming the setting and the value used, and carries on. Hard errors remain only
where going on would do damage, such as launching a second copy of a running service.

---

## Transports

| Transport | Worker endpoint serves | Healthy when |
|-----------|-----------------------|--------------|
| `RestTransport` | HTTP `GET /health` on `127.0.0.1:$HEARTH_PHOENIX_REST_PORT` | HTTP 200 |
| `SocketTransport` | Unix socket at `$HEARTH_PHOENIX_SOCKET_PATH`, JSON line `{"action":"health"}` | reply status `healthy` (or `ok`) |
| `FileTransport` | JSON heartbeat file at `$HEARTH_PHOENIX_HEARTBEAT_PATH` | fresh and status `ok` (or `healthy`) |
| `PipeTransport` | JSON lines on the worker's stdin and stdout | reply status `healthy` (or `ok`) |
| `CliTransport` | nothing; the supervisor runs its own health command | command exits 0 |

---

## Run tests

```bash
python -m pytest
```

The suite fails if any test leaves a process running (`tests/conftest.py` leak guard).

---

## License

MIT
