# HearthPhoenix Usage Guide

The common things you do with HearthPhoenix, from simplest to most involved. Each pattern
ends with the example script or test that exercises it. Deeper explanations live in
[ARCHITECTURE.md](ARCHITECTURE.md) and [API.md](API.md).

Python blocks that start with `# doctest: run` are executed by `tests/test_docs_examples.py`
exactly as written. Blocks that start with `# illustrative` show a shape and are only
compiled; the referenced example or test is what proves them.

---

## Pattern 1: Standalone worker (no supervisor)

`WorkerApp` gives a process signal handling, a health endpoint and a clean shutdown path.

```python
# illustrative: the tested version is examples/standalone_worker.py
from hearthphoenix.worker import WorkerApp

app = WorkerApp()

@app.health_check
def health():
    return {"status": "ok"}           # a dict, bool, None or HealthResult

@app.run
def main():
    while not app.stopping.wait(1.0):  # set once SIGTERM, SIGINT or a shutdown request arrives
        pass                           # business logic here

@app.shutdown
def cleanup():
    print("shutting down")             # runs at most once

if __name__ == "__main__":
    app.start()
```

```bash
HEARTH_PHOENIX_REST_PORT=18001 python examples/standalone_worker.py
curl -s localhost:18001/health      # {"action": "health", "status": "healthy", "message": "..."}
# Ctrl+C or SIGTERM: cleanup() runs once and the process exits 0
```

What `app.start()` does:

- Installs SIGTERM and SIGINT handlers.
- Starts the endpoint named by `HEARTH_PHOENIX_TRANSPORT` (default `rest` on
  `HEARTH_PHOENIX_REST_PORT`, default 9876). The endpoint serves health, shutdown and, when
  `@app.on_message` is set, message requests.
- Calls the `@app.run` function in the main thread. A normal return exits 0; an uncaught
  exception exits 1; a signal exits 0.
- Once shutdown begins, every health answer is `unhealthy` with message `stopping`.

Keep `app.start()` under `if __name__ == "__main__":`. A Supervisor runs contract discovery
on every `.py` worker at start and after each committed update, and that imports the
worker file in a subprocess.

---

## Pattern 2: Supervised worker with hotswap

`Supervisor.wrap_worker()` scans the script for capabilities and builds a Supervisor. It
always uses `FileTransport` unless you pass `transport=`; it does not pick a transport from
the worker's imports.

```python
# doctest: run
import sys
import tempfile
import textwrap
from pathlib import Path

from hearthphoenix import Supervisor

WORKER = textwrap.dedent('''
    from hearthphoenix.worker import WorkerApp

    app = WorkerApp()

    @app.health_check
    def health():
        return {"status": "ok", "version": %r}

    @app.run
    def main():
        app.stopping.wait()

    if __name__ == "__main__":
        app.start()
''')

tmp = Path(tempfile.mkdtemp())
(tmp / "worker.py").write_text(WORKER % "v1")
(tmp / "worker_v2.py").write_text(WORKER % "v2")

supervisor, report = Supervisor.wrap_worker(
    tmp / "worker.py",
    snapshot_dir=tmp / "snapshots",                       # default: ./.snapshots
    worker_cmd=[sys.executable, str(tmp / "worker.py")],  # default: ["python", script]
)
print(report.guarantee_level.name, sorted(c.value for c in report.detected))
assert type(supervisor.transport).__name__ == "FileTransport"

supervisor.start(wait_healthy=True)
try:
    result = supervisor.update(tmp / "worker_v2.py")
    assert result["success"] and result["action"] == "commit", result
    assert "v2" in (tmp / "worker.py").read_text()
    status = supervisor.status()
    assert status["state"] == "running" and status["safe_version_exists"]
finally:
    supervisor.stop()
assert supervisor.status()["state"] == "cold"
```

`update(source)` returns `{"success", "action", "state", "health"}`:

| `action` | Meaning | `health` |
|----------|---------|----------|
| `commit` | new version healthy, snapshotted and promoted to `safe` | the new version's result |
| `rollback` | new version unhealthy; `safe` restored and healthy again | the failed new version's result |
| `rollback-failed-recovered` | restored version also unhealthy; a cold restart of `worker_cmd` came up | the failed rollback result |
| `rollback-failed` | nothing came up; state `degraded`, the recovery ladder takes over | the failed rollback result |

Before touching the running worker, `update()` raises `FileNotFoundError` for a missing
source, `SyntaxError` for a `.py` source that does not compile, and `ValueError` for a source
directory with no `.py` file. Without `worker_path`,
`update()` derives it from `worker_cmd` (first argument after the interpreter that names an
existing file or directory) with a WARNING; it raises `ValueError` only when nothing can be
derived. `start()`, `update()`, `stop()` and `reconfigure()` run one at a time.

`start(wait_healthy=True, timeout=10.0)` waits for the first healthy check and, if none
comes, stops the worker, returns to `cold` and raises `RuntimeError`. The default
(`wait_healthy=False`) returns right after spawning.

### Choosing a transport

```python
# illustrative: tests/integration/test_transport_matrix.py runs commit and rollback on all five
import sys
from hearthphoenix import SnapshotManager, Supervisor, WorkerLifecycle
from hearthphoenix.transports import RestTransport

supervisor = Supervisor(
    transport=RestTransport(port=9876),
    snapshot_manager=SnapshotManager("./snapshots"),
    lifecycle=WorkerLifecycle(),
    worker_cmd=[sys.executable, "worker.py"],
    worker_path="./worker.py",
)
```

- **RestTransport**: `curl localhost:PORT/health` works. The port must be free.
- **SocketTransport**: Unix socket, no port. Give `socket_path` or get a temp path.
- **FileTransport**: the worker rewrites a heartbeat file every second (default); healthy
  while it is fresh and says `ok`.
- **PipeTransport**: JSON lines over the worker's stdin and stdout. The worker endpoint moves
  ordinary prints to stderr so they cannot corrupt the channel. Not usable under a bootstrap:
  `BootstrapLifecycle` swaps it for a socket transport with a WARNING.
- **CliTransport**: runs your health command each check; exit 0 means healthy.

Related: `examples/supervised_hotswap.py` (commit then rollback, REST transport).

---

## Pattern 3: Contracts and per-operation guarantees

A worker can declare which operations it supports. Verification calls each declared method
in a fresh subprocess that imports the worker file; a method that returns without raising
is verified.

```python
# doctest: run
import tempfile
import textwrap
from pathlib import Path

from hearthphoenix import VerifiedContractCache, run_contract_verification

tmp = Path(tempfile.mkdtemp())
worker = tmp / "worker.py"
worker.write_text(textwrap.dedent('''
    import json
    from hearthphoenix import HealthResult, HealthStatus
    from hearthphoenix.contracts import Operation, WorkerContract, contract
    from hearthphoenix.worker import WorkerApp

    app = WorkerApp()
    state = {"counter": 0}

    class MyContracts(WorkerContract):
        @contract(Operation.STOP)
        def graceful_shutdown(self, timeout: float = 5.0) -> bool:
            return True

        @contract(Operation.HEALTH_CHECK)
        def health(self) -> HealthResult:
            return HealthResult(HealthStatus.HEALTHY, "ok")

        @contract(Operation.STATE_TRANSFER)
        def serialize(self, path=None) -> str:
            return json.dumps(state)

        @contract(Operation.STATE_TRANSFER)
        def deserialize(self, path=None) -> None:
            pass

    @app.run
    def main():
        app.stopping.wait()

    if __name__ == "__main__":     # verification imports this file
        app.start()
'''))

report = run_contract_verification(worker, cache=VerifiedContractCache(tmp / "cache"))
assert report.all_verified
assert report.matrix == {
    "start": "GUARANTEED", "stop": "GUARANTEED", "restart": "UNKNOWN",
    "health_check": "GUARANTEED", "hotswap": "UNKNOWN", "rollback": "GUARANTEED",
    "state_transfer": "GUARANTEED",
}
```

What to know:

- `@contract` takes an `Operation` member; a string raises `TypeError`.
- Several methods may declare one operation (above, `serialize` and `deserialize`); the
  operation is verified only if all of them pass.
- **The verifier calls each method with no arguments.** Give every parameter a default, or
  the call raises `TypeError` and the operation is downgraded.
- Verified operations are `GUARANTEED`; a declared operation that fails is `BEST_EFFORT`,
  then downgraded by the failure's kind (a serialize or deserialize error becomes
  `NOT_SUPPORTED`). `start` and `rollback` are always `GUARANTEED`. Undeclared operations
  stay `UNKNOWN`, meaning not checked.
- `Supervisor.start()` and each committed `update()` run this for `.py` workers and expose
  the result as `status()["per_operation_guarantees"]` (all `UNKNOWN` when the worker
  declares nothing).
- Results are cached in `~/.hearthphoenix/<sha256 of worker file>/verified_contracts.json`.
  Only the worker file's hash is the key: delete that directory after changing a module the
  worker imports.

Related: `examples/contract_worker.py`, `tests/integration/test_contract_integration.py`.

---

## Pattern 4: Wrapping an external daemon

`DaemonWrapper` starts a daemon you cannot modify (by default with its own `WorkerLifecycle`),
connects a backend adapter to it, and serves frontend adapters to callers. Directions are
`InterfaceDirection` members (strings such as `"frontend"` are also accepted and converted).

```python
# doctest: run
import json
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from hearthphoenix import InterfaceDirection, Supervisor
from hearthphoenix.wrappers.adapters import HttpAdapter, SocketAdapter

ECHO_DAEMON = r'''
import json, os, socket, sys, threading
path = sys.argv[1]
srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
srv.bind(path)
srv.listen(8)

def serve(conn):
    with conn, conn.makefile("rb") as rf:
        for line in rf:
            msg = json.loads(line)
            if msg.get("action") == "health":
                out = {"status": "healthy"}
            else:
                out = {"action": msg["action"], "payload": msg.get("payload", {})}
            conn.sendall((json.dumps(out) + "\n").encode())

while True:
    c, _ = srv.accept()
    threading.Thread(target=serve, args=(c,), daemon=True).start()
'''

sock = str(Path(tempfile.mkdtemp()) / "daemon.sock")
http = HttpAdapter("http", port=0, direction=InterfaceDirection.FRONTEND)
wrapper, report = Supervisor.wrap_daemon(
    [sys.executable, "-c", ECHO_DAEMON, sock],
    backend=SocketAdapter("backend", socket_path=sock, direction=InterfaceDirection.BACKEND),
    frontends=[http],
)
wrapper.start()
try:
    deadline = time.monotonic() + 10
    while (wrapper.status()["backend_health"] or {}).get("status") != "healthy":
        assert time.monotonic() < deadline, wrapper.status()
        time.sleep(0.1)
    body = json.dumps({"action": "ping", "payload": {"n": 1}}).encode()
    with urllib.request.urlopen(f"http://127.0.0.1:{http.port}/invoke", data=body,
                                timeout=5) as resp:
        reply = json.loads(resp.read())
    assert reply["payload"] == {"n": 1}, reply
    wrapper.toggle_frontend("http", enabled=False)     # daemon and backend keep running
    assert wrapper.status()["frontends"]["http"]["enabled"] is False
finally:
    wrapper.stop()
```

Behavior:

- **Backend health drives state.** Every `health_interval` seconds (default 5.0) the wrapper
  checks the backend (or your `health_check`). After `unhealthy_threshold` (default 3)
  consecutive failures the state is `degraded`; the first healthy result returns it to
  `running`.
- **Daemon death runs the recovery ladder.** The wrapper can only restart (with backoff
  starting at `cooldown_seconds`), so after `max_restarts` attempts (default 10, the ladder's
  `restart_tries`) it skips the other rungs and quarantines: state `quarantined`, no daemon,
  one trial restart every `reprobe_interval` (default 600 s). A trial that runs for
  `stable_after` seconds returns the state to `running`.
- **Frontend health and `FileHealthMonitor` are advisory**: shown in `status()`, never used
  for state.
- `manage_daemon=False` attaches to a daemon something else runs; state then follows backend
  health alone.
- Each frontend admits at most `queue_size` (default 100) requests in flight; more are
  rejected at once with `{"action": "error", "payload": {"reason": "queue_overflow"}}`.
- `CliAdapter` is backend-only. `PipeAdapter` defaults to backend; as a frontend it serves
  JSON lines on its `in_stream` and `out_stream` (default stdin and stdout).

Related: `examples/daemon_wrapper_example.py`, `tests/integration/test_daemon_wrapper_e2e.py`.

---

## Pattern 5: When things go wrong (the recovery ladder)

No failure path waits for an operator. When a worker dies unexpectedly the Supervisor's
monitor classifies the failure and climbs a ladder; a failing action is never repeated
forever.

| Rung | Supervisor action | Available when |
|------|-------------------|----------------|
| `restart` | spawn the current code again; attempt n >= 2 waits `cooldown_seconds * 2**(n-2)` (cap 60 s) | always, `restart_tries` attempts (default 3) |
| `rollback` | restore the `safe` snapshot over `worker_path`, spawn | a safe snapshot exists |
| `older` | restore an earlier once-promoted snapshot, newest first | up to `max_older` (default 3) |
| `clean` | delete the contents of each `clean_paths` entry, then restore safe and spawn | `clean_paths` is set |
| `quarantine` | no worker runs; one trial from the safe snapshot every `reprobe_interval` | always |

Failure classes decide where the climb starts: `not_found` (exit 126 or 127, or the command
cannot be executed) and `post_change` (failure within `post_change_window`, default 120 s, of
a committed update) start at `rollback`; `quick_death` (uptime under `quick_death`, default
10 s), `unhealthy` and `late_death` start at `restart`. An incarnation that stays up for
`stable_after` (default 300 s) resets the ladder (`recovered`); a committed update re-arms it
(`rearm`), including out of quarantine.

```python
# doctest: run
import json
import sys
import tempfile
import time
from pathlib import Path

from hearthphoenix import SnapshotManager, Supervisor, WorkerLifecycle
from hearthphoenix.transports import SocketTransport

tmp = Path(tempfile.mkdtemp())
worker = tmp / "worker.py"
worker.write_text("import sys\nsys.exit(3)\n")      # dies at once, every time
snapshots = tmp / "snapshots"
hook = [sys.executable, "-c",
        "import os; open('hook.out', 'a').write(os.environ['HP_EVENT'] + '\\n')"]

supervisor = Supervisor(
    transport=SocketTransport(socket_path=str(tmp / "worker.sock")),
    snapshot_manager=SnapshotManager(snapshots),
    lifecycle=WorkerLifecycle(),
    worker_cmd=[sys.executable, str(worker)],
    worker_path=worker,
    cooldown_seconds=0.1,
    recovery={"restart_tries": 2, "reprobe_interval": 3600, "on_degraded": hook},
)
supervisor.start()
try:
    deadline = time.monotonic() + 30
    while supervisor.state != "quarantined":
        assert time.monotonic() < deadline, supervisor.status()
        time.sleep(0.1)
    assert supervisor.status()["recovery"]["rung"] == "quarantine"
    assert supervisor.status()["worker_pid"] is None
finally:
    supervisor.stop()

events = [json.loads(line) for line in (snapshots / "events.jsonl").read_text().splitlines()]
assert events[0]["event"] == "failure" and events[0]["failure_class"] == "quick_death"
assert events[-1]["event"] == "quarantine"
assert json.loads((snapshots / "recovery.json").read_text())["rung"] == "quarantine"
deadline = time.monotonic() + 10                     # the hook runs detached; give it a moment
while not (tmp / "hook.out").exists() or "quarantine" not in (tmp / "hook.out").read_text():
    assert time.monotonic() < deadline
    time.sleep(0.1)
```

Where to look:

- `status()["state"]`: `running`; `degraded` while recovery is under way after a failed
  rollback; `quarantined` when the ladder is exhausted.
- `status()["recovery"]`: the ladder state (`rung`, `attempts`, `failure_class`,
  `quarantined_since`, `last_reprobe`).
- `<snapshot_dir>/events.jsonl`: one JSON object per event (`failure`, `escalate`,
  `rung_skipped`, `quarantine`, `reprobe`, `reprobe_skipped`, `recovered`, `rearm`), last
  1000 kept.
- `<snapshot_dir>/recovery.json`: the persisted ladder; a restarted Supervisor resumes on
  the same rung, and starts in quarantine without spawning if that is where it was.
- `on_degraded`: an argv started once per event, detached, with the event JSON in `HP_EVENT`,
  cwd the worker's directory and output appended to `hook.log` beside `events.jsonl`.

Every recovery setting is optional, and an unknown key, wrong type or negative number logs
one WARNING and uses the default. `crash_threshold` and `crash_window` are still accepted
with a `DeprecationWarning` and map to `restart_tries` and to `quick_death` and
`post_change_window`.

Related: `tests/integration/test_supervisor_recovery.py`, `tests/test_supervisor_recovery.py`.

---

## Pattern 6: A fleet of services under bootstraps

A bootstrap is a small subreaper process that owns one daemon's process tree, takes commands
on a FIFO and writes `state.json`. `FleetManager` keeps a root directory of such services;
`FleetHealthLoop` (`hearthphoenix fleet watch`) checks them and runs the recovery ladder for
auto-mode services.

```python
# doctest: run
import json
import sys
import tempfile
from pathlib import Path

from hearthphoenix import FleetHealthLoop, FleetManager

root = Path(tempfile.mkdtemp()) / "fleet"
fleet = FleetManager(root)                                  # creates root (0700)
(root / "fleet.json").write_text(json.dumps({"recovery": {"restart_tries": 5}}))
try:
    handle = fleet.launch(
        "sleeper", [sys.executable, "-c", "import time; time.sleep(600)"],
        priority=10,                                        # shutdown order, ascending
        recovery={"reprobe_interval": 120},                 # meta.json, over fleet.json
    )
    handle.wait_for_daemon(timeout=10)
    status = fleet.status("sleeper")
    assert status["status"] == "running" and status["generation"] == 1

    loop = FleetHealthLoop(fleet, interval=1.0)
    record = loop.tick()["sleeper"]                         # one pass; `fleet watch` loops
    assert record["status"] == "healthy" and record["recovery"]["rung"] == "restart"

    fleet.restart("sleeper")                                # commanded: never counted as a crash
    assert fleet.status("sleeper")["generation"] == 2
    state = json.loads((root / "sleeper" / "state.json").read_text())
    assert state["last_exit"]["cause"] == "commanded"
finally:
    print(fleet.shutdown())                                 # ordered stop
assert fleet.status("sleeper")["status"] == "stopped"
```

The same from a shell:

```bash
export HEARTH_PHOENIX_FLEET_ROOT=/var/lib/hp-fleet
hearthphoenix fleet launch --priority 10 --env LOG_LEVEL=debug sleeper -- python -m sleeper
hearthphoenix fleet launch --priority 0 --respawn auto watcher -- hearthphoenix fleet watch
hearthphoenix fleet status
hearthphoenix fleet shutdown
```

Key points:

- `respawn="auto"`: the bootstrap respawns an unrequested death after
  `min(0.5 * 2**k, 30.0)` s (`k` counts consecutive deaths under 10 s); after 10 such deaths,
  or 3 exits with code 126 or 127, it waits `--reprobe-interval` (default 600 s) between
  tries. The health loop adds the rest of the ladder: rollback to the previous `meta.json`
  record (kept in `meta.history.json`), older records, `clean_cmd`, quarantine with reprobe.
- `respawn="hold"`: a death stays `held-dead` until a policy owner (a Supervisor with
  `BootstrapLifecycle`) decides. The health loop only reports hold-mode services.
- Fleet `status` is `running`, `error` (held-dead or in backoff), `degraded` (ladder above
  restart), `quarantined` or `stopped`.
- Give a supervisor service a lower priority number than the worker service it owns, so
  `shutdown` stops the owner first (hold-mode services with a live owner go last anyway).
- Daemon stdout and stderr go to `<root>/<name>/bootstrap.log` (no rotation; use logrotate
  with `copytruncate`).
- A daemon can restart itself: write `{"cmd": "restart", "expect_generation": N}` to the FIFO
  in `$HEARTH_PHOENIX_BOOTSTRAP_FIFO`, with `N` read from `$HEARTH_PHOENIX_BOOTSTRAP_STATE`.
  See `examples/self_restart_daemon.py`.

Related: `tests/integration/test_fleet_recovery.py`, `tests/integration/test_ordered_shutdown.py`,
`tests/integration/test_self_restart_e2e.py`.

---

## Pattern 7: A Supervisor whose worker survives the Supervisor

With `BootstrapLifecycle`, the worker runs under a hold-mode bootstrap in `run_dir`. A new
Supervisor process with the same transport config attaches to the running worker instead of
restarting it; a changed config cycles the bootstrap.

```python
# doctest: run
import sys
import tempfile
import textwrap
from pathlib import Path

from hearthphoenix import BootstrapHandle, BootstrapLifecycle, SnapshotManager, Supervisor
from hearthphoenix.transports import PipeTransport

tmp = Path(tempfile.mkdtemp())
worker = tmp / "worker.py"
worker.write_text(textwrap.dedent('''
    from hearthphoenix.worker import WorkerApp

    app = WorkerApp()

    @app.run
    def main():
        app.stopping.wait()

    if __name__ == "__main__":
        app.start()
'''))
run_dir = tmp / "run"
supervisor = Supervisor(
    transport=PipeTransport(),            # swapped for a socket transport, with a WARNING
    snapshot_manager=SnapshotManager(tmp / "snapshots"),
    lifecycle=BootstrapLifecycle(run_dir),
    worker_cmd=[sys.executable, str(worker)],
    worker_path=worker,
)
assert type(supervisor.transport).__name__ == "SocketTransport"
try:
    supervisor.start(wait_healthy=True)
    assert supervisor.status()["state"] == "running"
    assert BootstrapHandle.attach(run_dir).state()["respawn"] == "hold"
finally:
    supervisor.stop()                     # stops the worker; the bootstrap stays for reuse
    handle = BootstrapHandle.attach(run_dir)
    if handle.bootstrap_alive():
        handle.shutdown()                 # FIFO exit: the bootstrap goes too
```

Related: `tests/integration/test_hold_mode.py`, `tests/integration/test_invariants.py`.

---

## Pattern 8: MCP servers

```bash
# Serve the public methods of mypkg.service:Service as MCP tools over stdio
hearthphoenix mcp mypkg.service:Service

# Serve the fleet manager (launch, status, restart, stop, shutdown, ...) over stdio
hearthphoenix herd --root /var/lib/hp-fleet
```

Tool names come from method names, descriptions from docstrings and input schemas from type
hints (unannotated parameters get an empty schema; JSON-serializable defaults are listed).
A request line that is not a JSON object gets JSON-RPC error -32600 and the server keeps
running. Run `herd` as an auto-mode fleet service for a long-lived deployment.

Related: `tests/integration/test_herd_handshake.py`, `tests/test_mcp_server.py`.

---

## Common configuration

### Environment variables

```bash
export HEARTH_PHOENIX_CONTRACTS=off      # disable runtime contract checks (default on)
export HEARTH_PHOENIX_LOG_FORMAT=json    # used by auto_configure(); default text
export HEARTH_PHOENIX_LOG_LEVEL=DEBUG    # default INFO
export HEARTH_PHOENIX_FLEET_ROOT=/var/lib/hp-fleet   # default --root for fleet, bootstrap, herd
```

Transport variables (`HEARTH_PHOENIX_REST_PORT`, `HEARTH_PHOENIX_SOCKET_PATH`,
`HEARTH_PHOENIX_HEARTBEAT_PATH` and the rest) are set by the parent's transport for the worker;
the full table is in [API.md](API.md#environment-variables).

### Programmatic logging

```python
# doctest: run
import logging

from hearthphoenix import configure_logging

configure_logging(json_format=True, level="DEBUG")
assert logging.getLogger("hearthphoenix").level == logging.DEBUG   # the package logger
```

### Missing settings

A missing or unusable setting never stops anything: the code logs one WARNING naming the
setting and the value it chose, then carries on. Examples: a bootstrap started without
`--fifo`/`--state` uses a private run dir under `${XDG_RUNTIME_DIR:-/tmp}/hearthphoenix-<uid>/`;
a socket endpoint with no path or port uses `worker-<pid>.sock` there; an unknown
`HEARTH_PHOENIX_TRANSPORT` uses `rest`; a bad recovery value uses its default.

### Snapshot directory

```
snapshots/
├── worker.py.20261222-101500      # <basename>.<YYYYMMDD-HHMMSS>, a file or a directory copy
├── worker.py.20261222-103012
├── safe -> worker.py.20261222-103012
├── snapshots.json                 # metadata (labels, promotion times)
├── recovery.json                  # recovery ladder state (Supervisor)
├── events.jsonl                   # recovery events (Supervisor)
└── update.intent                  # present only while an update is in flight
```

The `safe` symlink is the rollback target; `prune()` never removes it.

### Contract cache

```
~/.hearthphoenix/<sha256 of worker file>/verified_contracts.json
```

---

## Next steps

- [ARCHITECTURE.md](ARCHITECTURE.md): design, data flow, threading, sequences.
- [API.md](API.md): every public class and function, file formats, settings.
- [examples/](../examples/): runnable scripts, each run by the test suite.
