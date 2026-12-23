# HearthPhoenix Architecture

This document explains how the pieces fit and why. For signatures and file formats see
[API.md](API.md); for walkthroughs see [USAGE.md](USAGE.md). Everything here describes the
0.3.0 code.

## 1. The problem

You run long-lived Python processes. You want to replace their code without downtime, you want
a bad release to undo itself, and you want failures at 3 a.m. handled without anyone awake.
Some of the processes are third-party daemons you cannot modify, and some must outlive the
process that supervises them.

HearthPhoenix's answer, in four parts:

- A **Supervisor** owns one **disposable worker** child process. Updates are transactional:
  snapshot, swap, health-check, then commit or roll back to the last known good version.
- **Pluggable transports** decouple the Supervisor from how health is asked: HTTP, Unix
  socket, heartbeat file, pipe, or a command. The worker side answers through an endpoint
  chosen from its environment.
- An **autonomous recovery ladder** handles runtime failures: it classifies each failure,
  escalates through different actions instead of repeating one, checkpoints every step, and
  ends in a quarantine that reprobes on a schedule and re-arms itself. No path waits for a
  person.
- **Wrapping and fleet layers**: `DaemonWrapper` fronts an external daemon with several
  protocols; a subreaper **bootstrap** owns each long-lived service's process tree, and a
  **fleet** manages a directory of them with ordered shutdown and a health loop.

---

## 2. Layers

### Layer 1: Supervisor and worker

```text
Supervisor (policy owner, injection-based)
 ├── Transport ............ parent-side health client
 ├── SnapshotManager ...... <name>.<timestamp> copies, `safe` symlink, promotion history
 ├── Lifecycle ............ WorkerLifecycle (direct child) or BootstrapLifecycle (hold-mode bootstrap)
 ├── Ladder ............... recovery state, persisted in <snapshot_dir>/recovery.json
 ├── health_check ......... optional callable or HealthCheck (default: the transport)
 └── contract verification  per-operation guarantee matrix
        │
        │ environment from transport.configure()
        ▼
Worker process (own session and process group)
 └── WorkerApp ─ WorkerEndpoint (HttpEndpoint, SocketEndpoint, FileEndpoint, PipeEndpoint, NullEndpoint)
```

The Supervisor is built from injected parts, and `reconfigure()` swaps them without restarting
the worker. The worker is always a subprocess: killed and replaced, never patched in place.

Transports are clients only. A `RestTransport` does not start a server; the worker's
`HttpEndpoint` does. The pairing is made through environment variables: the transport's
`configure()` returns `HEARTH_PHOENIX_TRANSPORT` and its address, the lifecycle adds them to the
worker's environment, and `endpoint_from_env()` in the worker builds the matching endpoint.

### Layer 2: Daemon wrapping and translation

```text
DaemonWrapper
 ├── WorkerLifecycle (default when manage_daemon=True) ── external daemon
 ├── InterfaceRegistry
 │     ├── frontends: HttpAdapter, SocketAdapter, PipeAdapter   (admission limit per frontend)
 │     └── backend:   SocketAdapter | HttpAdapter | PipeAdapter | CliAdapter
 ├── TranslationEngine (size limit, passthrough or registered transform, then backend.send)
 ├── monitor thread (backend health -> running/degraded; daemon death -> recovery ladder)
 └── FileHealthMonitor (optional, advisory)
```

External daemons have one native protocol and cannot be changed. The wrapper starts the
daemon, connects a backend adapter to it, and serves any number of frontends, routing each
request through the translation engine. Same-protocol pairs pass through untouched; other
pairs go through a transform registered for the pair (identity when none is registered). Each
adapter serializes its own wire format.

### Layer 3: Bootstrap and fleet

```text
FleetManager(root)                         FleetHealthLoop (one per root: watch.lock)
 └── <root>/<service>/ (0700)               ├── probes each service (pid, heartbeat-file, cmd)
      ├── control.fifo  <── commands         ├── writes health.json
      ├── state.json    <── bootstrap        └── auto mode: recovery ladder per service
      ├── meta.json, meta.history.json            (recovery.json, events.jsonl)
      ├── bootstrap.log
      └── Bootstrap (subreaper) ── daemon process group
```

A bootstrap is deliberately trivial: it spawns the daemon in its own process group, reaps
everything below it (`PR_SET_CHILD_SUBREAPER`), takes JSON commands from a FIFO, and writes
`state.json` atomically. Because it outlives its daemon, a daemon can be killed and replaced,
even by its own request, without its process tree collapsing or its supervisor losing track.
Every incarnation gets a generation number that never decreases, and every command can be
guarded with `expect_generation` (compare-and-swap), so two actors can never cycle the wrong
incarnation.

Respawn modes:

- `auto`: the bootstrap respawns unrequested deaths itself, with exponential backoff (and a
  long reprobe interval after many quick deaths). The fleet health loop adds the rest of the
  ladder.
- `hold`: a death stays `held-dead` until a policy owner decides. This is how a Supervisor
  runs a worker under a bootstrap (`BootstrapLifecycle`): the Supervisor remains the only
  restart authority, and its worker survives the Supervisor's own restarts.

### How the layers relate

- `DaemonWrapper` and `Supervisor` share `WorkerLifecycle`, the health types and the
  recovery engine. A wrapper is not a Supervisor: it does not hotswap the daemon's code.
- A Supervisor with `BootstrapLifecycle` sits on top of a bootstrap in `hold` mode.
- A Supervisor (or `fleet watch`, or `herd`) can itself run as an `auto` fleet service. This
  plain nesting is the meta-supervision story; there is no separate grandparent mechanism.

---

## 3. The hotswap flow

```text
update(source)
  │  op lock held for the whole call
  ├─ derive worker_path if unset (WARNING)
  ├─ write update.intent
  ├─ validate source (exists; .py compiles; directory has .py files)
  ├─ snapshot worker_path (label pre-update)
  ├─ state = updated; kill old worker (process group, 5 s grace)
  ├─ replace worker_path with source (atomic)
  ├─ spawn; health check (5 tries over 5 s)
  │
  ├─ healthy ──► contract verification; snapshot (post-update); promote to safe;
  │              re-arm the ladder; state = running; action = commit
  │
  └─ unhealthy ─► state = rolling_back; kill; restore safe; spawn; health check
                   ├─ healthy ──► state = running; action = rollback
                   └─ unhealthy ─► state = degraded; cold restart of worker_cmd
                                    ├─ up ───► action = rollback-failed-recovered
                                    └─ down ─► action = rollback-failed; the ladder takes over
  finally: remove update.intent
```

If the Supervisor process dies mid-update, `update.intent` stays behind. The next `start()`
sees it, resets the lifecycle (stopping an unvalidated incarnation under a bootstrap), restores
the safe version over `worker_path` and only then spawns. Directory replacement is a rename
dance through `<name>.hp-prev`, so a crash never leaves a half-copied worker.

---

## 4. The recovery ladder

Spec 5.2.17, owner decision 2026-12-22. Five principles:

1. Make the best choice from what is observable.
2. Never repeat the same failing action indefinitely; when an action fails, escalate to a
   different one.
3. Checkpoint, record and make reversible every recovery action.
4. Sensible behavior needs no configuration; configuration may override or reorder.
5. Emit events for whoever is watching, a person or an agent, and depend on none of them.

### Classify, then climb

```text
failure ──► classify ──► entry rung ──► rung available? ──► attempts left? ──► act
                                         │ no                │ no
                                         └──► rung_skipped ──┴──► next rung (escalate)

restart ──► rollback ──► older ──► clean ──► quarantine (always available)
```

The rungs, in default order: `restart`, `rollback`, `older`, `clean`, `quarantine`.

| Class | Rule | Entry rung | Why |
|-------|------|------------|-----|
| `not_found` | exit 126/127 or `ENOENT`/`EACCES` at spawn | `rollback` | restarting a missing binary is pointless |
| `post_change` | within `post_change_window` of a deliberate change | `rollback` | the change is the likely cause |
| `unhealthy` | alive but failing health | `restart` | |
| `quick_death` | uptime under `quick_death` | `restart` | |
| `late_death` | anything else | `restart` | |

The ladder never moves down on a failure. `restart` gets `restart_tries` attempts (the host
applies backoff), `older` one per older checkpoint up to `max_older`, the rest one each. A
healthy run of `stable_after` seconds resets it (`recovered`). A deliberate change (a committed
update, a relaunch with a new record, an operator restart) re-arms it (`rearm`), including out
of quarantine.

### Quarantine

Quarantine stops spending effort without giving up: no worker runs, `quarantined_since` is
recorded, and every `reprobe_interval` the host makes one trial from its last known good
checkpoint. For `not_found` the trial is skipped (`reprobe_skipped`) until the command
resolves again. A trial that stays healthy for `stable_after` recovers; one that fails waits for
the next reprobe.

`quarantined` replaced the old terminal `unrecoverable` state, which stopped and waited for an
operator who might never come.

### Hosts

| Host | Rungs | Checkpoints | State and events |
|------|-------|-------------|------------------|
| `Supervisor` | restart (spawn again), rollback (restore safe), older (earlier promoted snapshots), clean (empty `clean_paths`), quarantine (no worker; reprobe from safe) | snapshots and their promotion history | `<snapshot_dir>/recovery.json`, `events.jsonl` |
| `FleetHealthLoop` (auto mode) | restart (bootstrap backoff plus CAS restart when alive but unhealthy), rollback (previous `meta.json` record), older (further history), clean (`clean_cmd`, fresh bootstrap), quarantine (CAS FIFO `stop`; reprobe with `spawn`) | `meta.history.json` (newest first, 5) | `<run dir>/recovery.json`, `events.jsonl` |
| `DaemonWrapper` | restart only, then quarantine | none | in memory; events logged |
| `Bootstrap` alone | its own backoff, switching to `--reprobe-interval` after 10 quick deaths or 3 exits 126/127 | none | `state.json` (`backoff`, `respawn_at`) |

The ladder state persists, so a restarted host resumes on the same rung; a Supervisor whose
persisted ladder is quarantined starts in quarantine instead of spawning. Commanded deaths are
never failures: the bootstrap records `last_exit.cause` as `commanded` or `died`, and every
reader that counts crashes counts only `died`.

### Events and the hook

Every decision emits events (`failure`, `escalate`, `rung_skipped`, `quarantine`, `reprobe`,
`reprobe_skipped`, `recovered`, `rearm`) to `events.jsonl`, to the `hearthphoenix.recovery`
logger, and, when `on_degraded` is configured, to a hook process started detached with the
event in `HP_EVENT`. Nothing waits for the hook, and a hook that fails to start changes nothing.

---

## 5. Missing settings never block

Spec 5.2.18, owner decision 2026-12-22, for the whole codebase. A missing, unset or unusable
setting is replaced by a sensible default chosen from context, with one WARNING naming the
setting and the value chosen. `hearthphoenix/defaults.py` provides the private runtime directory
(`${XDG_RUNTIME_DIR:-/tmp}/hearthphoenix-<uid>`, 0700, with an `mkdtemp` fallback), default
socket and run-dir paths, and `number_setting()` for lenient numbers.

A hard error remains only where proceeding would itself do damage: launching a second copy of a
live service, taking over a live owner's process, acting on the wrong incarnation (CAS
mismatch), silently dropping a command the caller believes was sent (a FIFO line of 4096 bytes
or more), breaking a declared contract, `update()` with no derivable worker path, and acting on
a fleet without knowing which root.

---

## 6. Contracts and guarantees

### Per-operation guarantees

| Level | Meaning |
|-------|---------|
| `GUARANTEED` | proved: the declared method ran successfully in isolation (or the operation needs nothing, like `start` and `rollback`) |
| `BEST_EFFORT` | expected to work, not proved (declared but failed, or no SIGTERM handler for `stop`) |
| `NOT_SUPPORTED` | known not to work |
| `UNKNOWN` | not checked (undeclared, decision C3) |

Operations: `start`, `stop`, `restart`, `health_check`, `hotswap`, `rollback`,
`state_transfer`.

### Pipeline

1. **Capability scan** (`CapabilityScanner`, AST, `def` and `async def`): what the source shows,
   reported as `GuaranteeLevel` and capability lists in `status()`.
2. **Matrix from capabilities** (`GuaranteeMatrix.compute`): detection only.
3. **Verification** (`run_contract_verification`): for each operation declared with
   `@contract`, a fresh subprocess imports the worker file and calls every registered method
   with no arguments (5 s timeout). All must pass.
4. **Downgrade** (`DowngradeEngine.apply`, stateless): named failures lower named operations.
5. **Cache**: `~/.hearthphoenix/<sha256 of worker file>/verified_contracts.json`.

The Supervisor runs steps 3 to 5 at start and after each committed update, for `.py` workers,
and reports `per_operation_guarantees`. Since verification imports the worker file, workers keep
side effects under `if __name__ == "__main__":`.

```python
# illustrative
class MyContracts(WorkerContract):
    @contract(Operation.STOP)
    def graceful_shutdown(self, timeout: float = 5.0) -> bool:
        return True

    @contract(Operation.STATE_TRANSFER)
    def serialize(self, path=None): ...

    @contract(Operation.STATE_TRANSFER)
    def deserialize(self, path=None): ...
```

Design-by-contract decorators (`precondition`, `postcondition`, `invariant`, each taking a
callable) guard the library's own invariants and are available to users;
`HEARTH_PHOENIX_CONTRACTS=off` disables them.

---

## 7. Data flow

### Supervisor and worker

| Transport | Request | Healthy when |
|-----------|---------|--------------|
| rest | `GET /health` on `127.0.0.1:$HEARTH_PHOENIX_REST_PORT` | HTTP 200 |
| socket | line `{"action":"health"}` on `$HEARTH_PHOENIX_SOCKET_PATH` | `"status": "healthy"` (or `ok`) |
| file | read `$HEARTH_PHOENIX_HEARTBEAT_PATH` | mtime fresh and `"status": "ok"` (or `healthy`) |
| pipe | line `{"action":"health"}` on the worker's stdin | `"status": "healthy"` (or `ok`) |
| cli | run the health command | exit 0 |

Endpoint replies are single-line UTF-8 JSON objects. Health replies carry the `HealthStatus`
value (`healthy`, `degraded`, `unhealthy`, `crash_loop`); only the file heartbeat writes `ok`.

### Wrapper

```text
caller ─► frontend adapter ─► admission (queue_size in flight, else queue_overflow)
       ─► TranslationEngine.route: size check ─► passthrough or transform ─► backend.send ─► daemon
       ◄─ reply Message (errors are action == "error")
```

### Fleet

```text
operator / agent / daemon itself ─► FIFO line {"cmd": ..., "expect_generation": N}
bootstrap ─► state.json (atomic) ─► FleetManager.status, BootstrapHandle, health loop, proxy
health loop ─► health.json, recovery.json, events.jsonl ─► fleet status (degraded, quarantined)
```

Each JSON file has exactly one writer. Readers treat a missing or corrupt file as absent, with a
warning, and never crash on it.

---

## 8. Threading and processes

- **Supervisor.** `_op_lock` (RLock) serializes `start`, `update`, `stop` and `reconfigure`.
  `_lock` guards state fields only and is never held across a lifecycle call (a bootstrap call
  can block for seconds); order is `_op_lock` then `_lock`. The daemon monitor thread polls the
  worker (at a quarter of the shortest ladder timing, between 0.05 and 1 s), runs ladder
  decisions under the op lock, and gives way while an update or stop is running. `stop()` joins
  the monitor and then kills any worker it started meanwhile.
- **Workers** run in their own session; kills go to the process group (SIGTERM, grace, then
  SIGKILL to the group), so helpers never outlive a swap.
- **DaemonWrapper.** One monitor thread; HTTP frontends use `ThreadingHTTPServer` with one
  handler class per adapter; the socket frontend handles each connection on its own thread.
- **Bootstrap.** Single-threaded `select` loop: FIFO commands, signals and backoff timers in one
  place, never `sleep`.
- **FleetHealthLoop.** Sequential probes per tick; one loop per root through `watch.lock`.
- **Ladder** is not thread-safe; each host guards its own.

---

## 9. Sequences

### Start

```text
start(wait_healthy, timeout)
  transport.on_supervisor_start()
  update.intent present? ─► reset lifecycle, restore safe, delete marker
  no safe snapshot? ─► snapshot worker_path, promote
  persisted ladder quarantined? ─► state quarantined, monitor only, return
  spawn ─► state running
  wait_healthy and not healthy? ─► kill, state cold, RuntimeError
  start monitor; contract verification
```

### Runtime death (Supervisor)

```text
monitor sees exit code rc
  superseded proxy (newer incarnation)? ─► rebind, no failure
  Failure(rc, uptime, since_change) ─► Ladder.on_failure ─► persist, emit
  restart  ─► backoff (attempt >= 2), spawn current code
  rollback ─► restore safe, spawn
  older    ─► restore an earlier promoted snapshot, spawn
  clean    ─► empty clean_paths, restore safe, spawn
  quarantine ─► no worker; state quarantined
  a rung that cannot start a worker is itself a failure ─► next decision
```

### Quarantine and reprobe

```text
every tick while quarantined and no worker:
  reprobe_due? ─► event reprobe ─► spawn from safe
    stays up stable_after ─► on_stable ─► recovered, state running
    dies ─► back to quarantine until the next reprobe
committed update ─► on_change ─► rearm
```

### Adoption under a bootstrap (`BootstrapLifecycle.spawn`)

```text
claim owner.lock (token)
read state.json
  bootstrap alive, config_hash matches, daemon running ─► attach (no restart)
  bootstrap alive, config_hash matches, held-dead/stopped ─► FIFO spawn
  otherwise ─► FIFO exit (or kill the orphaned group), launch a fresh hold-mode bootstrap
return a proxy pinned at the new generation
```

### Fleet health tick (auto-mode service)

```text
observe: meta.json, state.json, liveness, probe
backoff in progress ─► unhealthy, no action (the bootstrap is handling it)
new generation not caused by the loop with last_exit.cause == died ─► failure
unhealthy_threshold failures past grace ─► failure
dead bootstrap ─► failure
failure ─► ladder ─► restart | rollback | older | clean | quarantine
quarantined ─► reprobe on schedule (skip if the command still does not resolve)
write health.json (healthy | unhealthy | degraded | quarantined, plus recovery)
```

### Shutdown

```text
Supervisor.stop(): stop monitor ─► kill worker (group) ─► transport.on_supervisor_stop()
                   ─► join monitor ─► kill any worker started meanwhile ─► state cold
FleetManager.shutdown(): ascending priority, then name; hold-mode services with a live owner
                   last ─► FIFO exit each ─► wait for the bootstrap to go
```

---

## 10. Key design decisions

1. **Runtime-only, opt-in contracts.** Undeclared operations are `UNKNOWN`, never penalized.
2. **Injection-based Supervisor.** Every part can be replaced with `reconfigure()`.
3. **Worker as disposable subprocess.** Replace, never patch in place.
4. **Autonomous recovery** (F16). One shared ladder; no state waits for an operator.
5. **Missing settings never block** (F17). Default, warn, proceed; hard errors only to prevent
   damage.
6. **Meta-supervision through hold mode and nesting.** A Supervisor owns a hold-mode bootstrap;
   the Supervisor can run as an auto-mode fleet service. No grandparent hotswap mechanism.
7. **Generations and CAS.** Every incarnation is numbered; commands can require the expected
   generation, so concurrent actors cannot act on the wrong one. Adoption compares a hash of the
   transport config, not the ambient environment.
8. **Linux first.** Subreaper and `/proc` start times; other platforms are best effort.
9. **Cache key is the worker file hash only.** A documented limitation.
10. **Backend health is canonical in the wrapper.** Frontend and file-monitor health are
    advisory.
11. **Zero runtime dependencies.** `pisces` is optional and imported lazily.

---

## 11. Environment variables

See [API.md, Environment variables](API.md#environment-variables) for the full table. In short:
`HEARTH_PHOENIX_CONTRACTS`, `HEARTH_PHOENIX_LOG_FORMAT`, `HEARTH_PHOENIX_LOG_LEVEL` and
`HEARTH_PHOENIX_FLEET_ROOT` are read by the library; transports and adapters write
`HEARTH_PHOENIX_TRANSPORT` and their address variables into the worker's environment; a
bootstrap gives its daemon `HEARTH_PHOENIX_BOOTSTRAP_FIFO` and `HEARTH_PHOENIX_BOOTSTRAP_STATE`.

---

## 12. File layout

See [AGENTS.md, Project Directory Structure](../AGENTS.md#project-directory-structure) for the
module inventory. Runtime files:

```text
<snapshot_dir>/                      Supervisor
  <name>.<YYYYMMDD-HHMMSS>           snapshots (files or directories)
  safe -> <name>.<...>               rollback target
  snapshots.json                     metadata, promotion times
  recovery.json, events.jsonl        recovery ladder
  hook.log                           on_degraded hook output
  update.intent                      only while an update is in flight

<fleet root>/                        FleetManager
  fleet.json                         optional {"recovery": {...}}
  watch.lock                         the one health loop
  <service>/                         0700
    control.fifo, state.json, bootstrap.log
    meta.json, meta.history.json
    health.json, recovery.json, events.jsonl, hook.log
    owner.lock                       hold mode with a policy owner

~/.hearthphoenix/<sha256>/verified_contracts.json    contract cache
${XDG_RUNTIME_DIR:-/tmp}/hearthphoenix-<uid>/          default run dirs, sockets, heartbeats
```
