# Fleet Integration Cycle — Design Spec

Date: 2026-07-20
Status: DESIGN COMPLETE — source of truth for this cycle's DAG (`design/fleet-integration-cycle-dag.json`).
The DAG's metadata MUST record the git commit hash of this spec it was assembled/validated
against (drift detection between spec and DAG).
Predecessors: `design/fable-session-handoff-2026-07-20.md`, `design/bootstrap-subreaper-design.md`, `design/mcp-transport-and-herd-manager.md`, `design/adaptive-translation-contracts-design.md`

## 1. Overview and goals

This cycle completes the integration of the bootstrap/fleet stack (built last cycle) with the
Supervisor (built in Phase 4), adds health-check-driven restart, packages a unified CLI, finishes
the herd-manager polish items, and implements the per-adapter I/O contract layer for adaptive
translation (stage-3 validation half). It resolves the handoff's central open question — how
Supervisor relates to bootstrap — with a **policy/mechanism split** rather than a refactor or a
plain nesting.

Everything here targets Linux, pure stdlib, zero runtime dependencies (pisces remains a lazy
optional import for s-expr features only).

### Corrections to the handoff's remaining-work list (verified against code)

- A fleet CLI already exists: `python -m hearthphoenix.fleet --root DIR {launch|status|restart|stop|stop-all|list}` (`fleet.py:112`). What is missing is packaging (no `console_scripts`, no `__main__.py`) and the unified `hearthphoenix` command.
- Reaped-child reporting to fleet status is already done (`fleet.py:92` reads `reaped` from the bootstrap state file).
- Health-check-driven restart is genuinely net-new: `health.py` has `HealthCheck`/`HealthResult`/`HealthStatus`/`CrashLoopDetector`, but nothing composes a health loop with `fleet.restart()`.

## 2. Core architecture decision: policy/mechanism split ("path 3")

### The problem

Supervisor and Bootstrap are two independent restart engines that both own a child and respawn it
on death. Supervisor's value is **policy**: crash-loop detection, rollback-to-`.safe`, transactional
hotswap (`update()`), escalation to `unrecoverable` (since replaced by the recovery ladder ending in `quarantined`, spec_v1.0.0 5.2.17), contract verification. Bootstrap's value is
**mechanism**: `PR_SET_CHILD_SUBREAPER` tree survival, spawn/kill/reap, stable on-disk identity,
FIFO command channel. Composing them naively creates dual restart-authority over one process
(both respawn it on death). Refactoring Supervisor to speak BootstrapHandle natively rebuilds its
transactional core as async FIFO calls — high risk, low value.

### The decision

**Bootstrap becomes pure mechanism when asked; Supervisor stays pure policy; they meet at the
existing `WorkerLifecycle` injection seam.** Three pieces:

1. **Hold mode.** `Bootstrap` gains a respawn policy: `--respawn {auto,hold}` (default `auto`,
   today's behavior). In `hold` mode, on daemon death the bootstrap records the exit in the state
   file (`status: "held-dead"`, `held_exit: {...}`) and waits for FIFO commands. It decides
   nothing.
2. **`BootstrapLifecycle`** (new class in `hearthphoenix/bootstrap_lifecycle.py`) implements the
   `WorkerLifecycle` interface (`lifecycle.py:34` — `spawn(cmd, config) -> Popen-like`, plus
   `rollback_and_restart(...)`). Its `spawn()` launches — or **adopts** (see §2.3) — a hold-mode
   bootstrap and returns a **`BootstrapProcessProxy`**: a Popen-shaped object backed by the state
   file and `procid`. `.poll()` reports the *daemon's* liveness (returns the held exit code when
   dead), `.pid` is the daemon pid, `.terminate()`/`.kill()` map to FIFO `stop` (graceful /
   immediate), respawn maps to FIFO `spawn`. **Supervisor's code does not change.** Its 1s monitor
   tick polls the proxy exactly as it polls a Popen today.
   - The exact Popen surface Supervisor and lifecycle helpers touch must be enumerated from
     `supervisor.py`/`lifecycle.py` during implementation and captured as a contract test asserting
     the proxy implements precisely that surface (expected: `poll()`, `pid`, `returncode`,
     `terminate()`, `kill()`, `wait(timeout)`; verify, don't assume). Supervisor never reads the
     worker's stdout/stderr pipes (transports are separate channels); if that expectation is
     falsified during enumeration, escalate to renegotiation — do not widen the proxy silently.
3. **Adoption protocol.** On `BootstrapLifecycle.spawn()`:
   - state file shows bootstrap alive + daemon running + procid matches → attach
     (`BootstrapHandle.attach`), return proxy at current generation. No process is spawned.
   - bootstrap alive + daemon `held-dead` **or `stopped`** → send FIFO `spawn`, wait for a new
     generation, return proxy.
   - bootstrap dead → kill any orphaned daemon process group via the `pgid` recorded in the state
     file (SIGTERM, escalate SIGKILL), then launch a fresh bootstrap, return proxy.
   `spawn()` blocks until the daemon is observed via `wait_for_daemon` (timeout param, default
   10.0 s) and raises `BootstrapError` on timeout — Supervisor must never receive a proxy for a
   daemon that never came up. All transitions are logged at INFO.
   - **Owner lock (single-policy-authority enforcement):** the run_dir contains `owner.lock`
     holding the owning process's procid (pid + start_jiffies), written atomically. `spawn()`/
     attach claims it; a lock whose procid is dead is stale and claimable (reconcile-on-connect);
     a lock whose procid is alive and is not the caller → `BootstrapError`. Two Supervisors can
     therefore never adopt the same bootstrap. **Staleness is the release mechanism** — the owner
     procid dying makes the lock claimable; explicit deletion is a best-effort `atexit` nicety
     only, never load-bearing (the `WorkerLifecycle` seam has no shutdown hook, and `update()`
     terminates workers while the lock must persist).

### Single-restart-authority invariant (normative)

Every process has exactly one restart-authority: the bootstrap owns its daemon **only in `auto`
mode**; in `hold` mode the attached Supervisor owns the daemon's restart decisions; a Supervisor
process running as a fleet service is owned by *its* (auto-mode) bootstrap; the fleet/health layer
owns command **issuance** only, never direct respawn. Authorities form a chain, never siblings over
the same process.

### Reconcile-on-connect principle (normative)

Every layer, on start, on reconnect, and on every poll tick, derives decisions from **observed
current state** (state file + procid + generation), never from cached assumptions. Every mutating
FIFO command that could act on the wrong incarnation carries a CAS guard (`expect_generation`,
§4.2). This one rule yields adoption, CAS restart, and crash-transparent managers as consequences,
not special cases.

### Death matrix (normative behavior)

| Failure | Required outcome |
|---|---|
| Worker (daemon) dies, Supervisor alive | Bootstrap (hold) records `held-dead`; Supervisor observes via proxy next tick; Supervisor's existing crash-loop/rollback policy decides; respawn happens via FIFO `spawn`. |
| Supervisor dies, worker alive | Worker unaffected (bootstrap owns it). Supervisor's own auto-mode bootstrap respawns Supervisor; new Supervisor adopts the live worker (attach path). Zero worker downtime. |
| Both die | Supervisor respawns, adoption finds `held-dead`, cold-starts per Supervisor policy. |
| Worker's bootstrap dies | Supervisor detects via `bootstrap_alive()` on tick; lifecycle relaunches bootstrap after killing the orphaned worker's process group via recorded `pgid`; Supervisor treats it as a worker crash (policy applies). |

### Plain nesting still supported

Arbitrary daemons (no hotswap needs) keep running directly under auto-mode bootstraps as fleet
services — the pattern is documented as the official answer to PLAN.md open question 2
("grandparent hotswap"). The Supervisor refactor (option B) is explicitly rejected.

## 3. Concurrency hardening (required under any path)

1. **Process-group containment.** Bootstrap spawns the daemon in its own process group
   (`os.setsid` in the child, or `start_new_session=True`). The state file records `pgid`. On
   `stop`, on commanded `restart`, and **before any auto-respawn**, the bootstrap kills the
   daemon's process group: SIGTERM to the group, `graceful_timeout` wait, SIGKILL to the group.
   Invariant: **at most one daemon process-tree per bootstrap, ever.** A cycled daemon cannot leak
   grandchildren.
2. **Generation counter + CAS restart.** The state file gains `generation` (int, starts 1,
   increments on every daemon spawn). `restart` and `stop` FIFO commands accept optional
   `"expect_generation": N`; the bootstrap silently no-ops (and logs at INFO) if the current
   generation differs. Health loop and self-restart always send the guard. Eliminates the
   health-vs-auto-respawn TOCTOU and self-restart racing its own successor.
3. **Launch mutual exclusion.** `FleetManager.launch()` creates the service directory atomically
   (`os.mkdir` on the service dir itself as the lock — EEXIST with a live bootstrap → error;
   EEXIST with a dead bootstrap → reconcile/cleanup path). Two concurrent launches of the same
   name cannot both proceed.
4. **PIPE_BUF convention.** FIFO commands are newline-delimited JSON and MUST be < 4096 bytes
   (POSIX `PIPE_BUF`) so concurrent writers (CLI, health loop, self-restarting daemon) get atomic
   writes. Bootstrap logs and discards any oversized/unparseable line.

## 4. Component specifications

### 4.0 Run-dir layout (one picture for all builders)

Per-service run dir (0700): `fifo` (command channel), `state.json` (bootstrap-owned),
`meta.json` (operator/launch-owned: group, priority, health spec), `health.json`
(watch-loop-owned), `owner.lock` (policy-authority claim), `bootstrap.log` (bootstrap+daemon
stdio). Fleet root additionally holds `watch.lock` (single-watcher claim). Every JSON file has
exactly one writing component; the log is the deliberate exception, shared by bootstrap and
daemon via inherited append-mode fd.

### 4.1 Bootstrap changes (`hearthphoenix/bootstrap.py`)

- New CLI flag `--respawn {auto,hold}` (default `auto`); constructor param `respawn: str`.
- Spawn daemon in its own process group; record `pgid`.
- Group-kill semantics per §3.1.
- State file schema (atomic write, temp+rename, unchanged mechanism) becomes:

```json
{
  "status": "running" | "held-dead" | "stopped",
  "daemon": {"pid": int, "pgid": int, "start_jiffies": int, "generation": int},
  "respawn": "auto" | "hold",
  "restarts": int,
  "reaped": [...],
  "held_exit": {"code": int|null, "signal": int|null, "at": float} | null
}
```

  The `reaped` list is capped at the most recent 100 entries — the bootstrap is immortal by
  design and the state file must stay bounded. Invariant: `restarts == generation - 1` (the
  field is kept for back-compat readers).

  Existing readers (`fleet.status`, `BootstrapHandle`) are updated in the same change; the schema
  change is internal to this repo (no external consumers yet), so no back-compat shim.
- **Env injection (self-restart enablement):** the daemon is spawned with
  `HEARTH_PHOENIX_BOOTSTRAP_FIFO` and `HEARTH_PHOENIX_BOOTSTRAP_STATE` set to the bootstrap's FIFO and
  state-file paths. A daemon requests its own restart by writing
  `{"cmd": "restart", "expect_generation": <its own generation>}` to the FIFO. Its generation is
  readable from the state file. This is the piscesdb-shaped canonical use case.
- FIFO command × state matrix (normative): `restart` — running → cycle (group-kill then spawn);
  `held-dead`/`stopped` → spawn. `stop` — running → group-kill and record `stopped`; otherwise
  no-op. `spawn` — running → warn-and-no-op (idempotent start); `held-dead`/`stopped` → spawn.
  All three honor `expect_generation` (mismatch → logged no-op).
- FIFO commands: `restart`, `stop`, `spawn` (existing), all gaining optional `expect_generation`.
  Oversized/malformed lines logged and discarded (§3.4). `spawn` and `restart` with no argv reuse
  the stored daemon argv; a custom-argv `spawn` must fit the PIPE_BUF line limit (long argv
  belongs in a wrapper script, not the FIFO).
- **Permissions:** run/service directories are created `0700` — FIFO write access is daemon
  control, so it must not be group/world writable.
- **Bootstrap signal handling:** on SIGTERM/SIGINT the bootstrap gracefully stops the daemon
  process group (SIGTERM → `graceful_timeout` → SIGKILL), writes `status: "stopped"`, and exits 0.
  System shutdown never strands a daemon tree.
- **Logging semantics note:** the daemon inherits the bootstrap's stdio, which `launch()` routes
  to `run_dir/bootstrap.log` — so a supervised worker's stdout/stderr lands there rather than
  wherever direct-Popen supervision sent it. This behavior change is documented in AGENTS.md
  (§4.9); transports are unaffected (separate channels).

### 4.2 BootstrapHandle / procid (`bootstrap_handle.py`)

- `launch()` gains `respawn="auto"` passthrough.
- New: `generation() -> int`, and `restart(...)`/`stop(...)` gain optional
  `expect_generation: int | None`.
- New: `wait_for_generation(n: int, timeout: float = 10.0) -> int` — blocks until the state
  file's generation is ≥ n; PID-reuse-proof successor waiting. `restart()`/`spawn()` paths use it
  instead of the `wait_for_daemon(exclude_pid=...)` idiom (which stays for back-compat).
- Existing `attach`, `daemon_alive` (procid-checked), `wait_for_daemon` unchanged.

### 4.3 BootstrapLifecycle + proxy (new `hearthphoenix/bootstrap_lifecycle.py`)

- `class BootstrapProcessProxy`: Popen-shaped per §2.2. `.poll()` reads state file; returns `None`
  while daemon procid is live, else the held/last exit code (negative signal number mimicking
  Popen convention). `.terminate()`/`.kill()` implement **make-it-stop semantics**: refresh
  observed generation → CAS-guarded FIFO stop → verify, in a bounded loop until the daemon is
  observed stopped/held (or timeout → `BootstrapError`). A single unguarded stop could race a
  self-restart supersession and let `update()` commit while an adopted pre-swap daemon still
  runs; the refresh-CAS loop keeps every command incarnation-targeted while fulfilling the
  caller's intent. `.kill()` uses immediate escalation; `.wait(timeout)` polls.
- **Generation pinning (commanded-restart collision rule):** the proxy pins the generation it was
  created at. If the observed generation supersedes the pinned one (an external `fleet restart` or
  the daemon's own self-restart cycled the worker), `.poll()` reports the old incarnation as
  exited even though a new daemon runs. Supervisor then applies its normal crash policy, and its
  next `spawn()` takes the adoption attach path — binding to the already-running new incarnation
  at its generation. Accounting stays truthful, exactly-one-worker holds, and self-restart works
  identically under hold mode. Fleet-issued restart/stop against a hold-mode service logs a
  warning (the attached Supervisor is the authority) but remains well-defined by this rule.
- `class BootstrapLifecycle(WorkerLifecycle)`: constructor takes `run_dir`, `graceful_timeout`;
  `spawn(cmd, config)` implements the adoption protocol (§2.3) with hold-mode bootstraps;
  implements `rollback_and_restart` by delegating file operations to the existing lifecycle logic
  and cycling via FIFO.
- Contract test: enumerate the exact Popen surface used by `supervisor.py`/`lifecycle.py` and
  assert the proxy provides it (§2.2). The enumeration also covers the **exception surface**:
  what Supervisor/lifecycle error paths expect `spawn()`/`rollback_and_restart()` to raise on
  failure; `BootstrapLifecycle` maps `BootstrapError` to those expectations rather than leaking a
  type Supervisor never handles. It additionally captures **how the existing lifecycle/config
  sets worker env** (transport env vars et al.).
- **Env propagation rule (normative):** the daemon's environment is fixed at bootstrap launch —
  the env `BootstrapHandle.launch()` was called with, plus the injected `HEARTH_PHOENIX_BOOTSTRAP_*`
  vars. FIFO respawns reuse it. A worker env change therefore requires cycling the bootstrap
  itself; `BootstrapLifecycle` detects that the desired config env differs from the bootstrap's
  recorded launch env and does stop + relaunch instead of FIFO spawn (rare path; the launch env
  — or a hash of it — is recorded in the state file for this comparison).
- Usable via `Supervisor(..., lifecycle=BootstrapLifecycle(run_dir))` and via `reconfigure()`.
  A reconfigured lifecycle takes effect at the next spawn; live migration of a running
  direct-Popen worker into a bootstrap is out of scope (restart the worker to migrate).

### 4.4 FleetManager (`fleet.py`)

- Launch mutex (§3.3).
- `launch()` gains `group: str | None = None`, `priority: int = 0`, `respawn: str = "auto"`,
  `health: dict | None = None` (declarative probe spec, §4.5), and `env: dict | None = None`
  (explicit env **delta** applied over the launching process's environment); writes `meta.json`
  in the service dir: `{"group": ..., "priority": ..., "health": ..., "daemon_cmd": [...],
  "graceful_timeout": ..., "respawn": ..., "env": ...}` — the last four are the **resurrection
  record** (see bootstrap-death handling, §4.5). Resurrection applies the resurrector's baseline
  env + the stored delta; without the stored delta, resurrection would silently drop custom env
  (baseline drift across resurrectors is accepted within the 0700 trust domain). The docstring notes that `respawn="hold"` without an
  attached policy owner (Supervisor) is legal but inert — a crash stays `held-dead` until
  something attaches and decides.
- New public methods (auto-exposed as MCP herd tools via `mcp_schema.generate_tools`):
  - `status_running()`, `status_stopped()`, `status_error()`, `status_degraded()` — filtered
    `status_all()` views per the status model (§6 conventions).
  - `shutdown(timeout=15.0)` — ordered shutdown: ascending priority order (priority 0 stops
    first; higher = more foundational = stops last); within a tier, sequential by service name
    (determinism over speed; parallel tiers out of scope). The existing `stop_all()` remains the
    **unordered emergency stop**; the ordered-vs-emergency distinction is stated in both
    docstrings, which double as the MCP tool descriptions agents read.
  - `health_all()` — aggregate latest health results (reads per-service `health.json`, §4.5).
- **Unified status payload:** `status(name)` returns the existing fields plus `generation`,
  `respawn`, `group`, `priority`, `health` (contents of `health.json`, or null), and the computed
  `status` string per the §6 status model. `status_all()` and every filter view return this same
  shape — filters filter, they never reshape.

### 4.5 Fleet health loop (new `hearthphoenix/fleet_health.py`)

- `class FleetHealthLoop`: composes `FleetManager` with per-service checks. Runs as a blocking
  loop (`run()`) with a `stop()` for tests; the CLI runs it in the foreground
  (`hearthphoenix fleet watch`). `run()` exits cleanly on SIGTERM/SIGINT (it deploys as a fleet
  service itself).
- **Single-watcher rule:** the loop claims `watch.lock` in the fleet root (procid-stamped,
  stale-claimable — the same lock helper as `owner.lock`); a second loop on the same root refuses
  to start. Two issuers of health restarts would be dual command authority.
- The shared lock machinery lives in a new small module `hearthphoenix/lockfile.py`
  (claim/release/stale-reclaim of a procid-stamped lock file) — one implementation for
  `owner.lock` and `watch.lock`, not two.
- **Check sources, in precedence order:** (1) programmatic — `register(name, check)` where
  `check` is a `hearthphoenix.health.HealthCheck` or any `() -> HealthResult` callable;
  (2) declarative — the `health` spec in the service's `meta.json`; (3) default — pid-alive.
- **Declarative probe types** (the full set for this cycle):
  - `{"type": "pid"}` — healthy iff `daemon_alive()` (procid-checked). Default when no spec.
  - `{"type": "heartbeat-file", "path": str, "max_age": float}` — healthy iff file mtime is
    within `max_age` seconds.
  - `{"type": "cmd", "argv": [str, ...], "timeout": float}` — healthy iff the command exits 0
    within timeout. Probe commands also receive `HEARTH_PHOENIX_BOOTSTRAP_STATE` in env and run
    with cwd = the service dir.
  - Trust boundary: `meta.json` (including `cmd` probe argv) is trusted input — it lives inside
    the `0700` fleet root and probes run with the watch loop's privileges. Nothing outside the
    fleet root's owner can define probes.
- The loop re-enumerates `services()` and re-reads each service's `meta.json` every tick —
  newly launched services get watched and meta edits take effect on the next tick, no loop
  restart needed. (A `set-meta` CLI verb is out of scope; meta.json is directly editable trusted
  input.)
- **Policy defaults** (constructor params, these exact values): `interval=10.0` s — a minimum,
  not a guarantee: probes run sequentially and long probe timeouts stretch the tick (per-service
  probe concurrency is out of scope);
  `unhealthy_threshold=3` consecutive failures → restart (CAS-guarded, `expect_generation`;
  the consecutive-failure counter resets on any healthy result and on generation change);
  `grace=30.0` s after any observed generation change — including the **first observation** of a
  service (generation 1 at launch), so slow starters aren't restart-looped from birth —
  crash-loop protection reuses `CrashLoopDetector` with `crash_threshold=3`,
  `crash_window=600.0` s → the service is marked **degraded**: auto-restart stops, status shows
  `degraded`, and only a manual restart (which resets the detector) re-enables it.
- Writes per-service `health.json` (atomic) in the service dir:
  `{"status": "healthy"|"unhealthy"|"degraded", "consecutive_failures": int, "last_check": float,
  "generation": int}`. `status_*`/`health_all` read it; absence = not watched.
- **Authority rule:** the loop reads `respawn` from the state file; for `hold`-mode services it is
  **report-only** — it writes `health.json` but never issues restarts (the attached Supervisor is
  the restart authority; commanding a restart from the loop would recreate dual authority).
  Auto-restart applies to `auto`-mode services only.
- **Bootstrap-death handling (the otherwise-unowned failure mode):** for a watched auto-mode,
  non-degraded service whose bootstrap is dead, the loop kills the orphaned daemon process group
  (pgid from the last state file) and relaunches the bootstrap from the `meta.json` resurrection
  record (`daemon_cmd`, `graceful_timeout`, `respawn`). This counts toward the same crash-loop
  detector. Hold-mode services stay report-only here too (their lifecycle owns row 4 of the
  death matrix); unwatched services are reconciled at next `launch()`.
- **Degraded persistence and re-arm:** `degraded` persists on disk in `health.json` across health-
  loop restarts (reconcile-on-connect: the loop honors an existing `degraded` on startup, though
  the in-memory `CrashLoopDetector` window resets). Any **observed generation change** while
  degraded re-arms the service: degraded clears, counters reset. This is the concrete mechanism
  by which a manual `fleet restart` re-enables a degraded service.

### 4.6 Unified CLI (new `hearthphoenix/cli.py`, `hearthphoenix/__main__.py`)

- `pyproject.toml` gains `[project.scripts] hearthphoenix = "hearthphoenix.cli:main"`;
  `__main__.py` makes `python -m hearthphoenix` equivalent.
- Thin argparse dispatcher; zero new logic, delegates to existing `main()`s:
  - `hearthphoenix fleet ...` → `fleet.main` (extended with `launch --group --priority --respawn
    --health-json`, plus new subcommands `shutdown`, `status-running|stopped|error|degraded`,
    and `watch [--interval N]` → `FleetHealthLoop`).
  - `hearthphoenix bootstrap <name> --root DIR [--respawn M] -- CMD...` → sugar for
    `fleet launch` (realizes the design doc's `hearthphoenix bootstrap <service>` spelling); raw
    mode (`--fifo/--state -- CMD`) still available and delegates to `bootstrap.main`.
    Disambiguation rule: presence of `--fifo`/`--state` selects raw mode; otherwise the fleet
    sugar applies and `<name>` + a root (flag or env) are required.
  - `hearthphoenix mcp MODULE:CLASS` → `mcp_server.main`.
  - `hearthphoenix herd --root DIR` → `McpWorkerServer(FleetManager(root)).serve()` on stdio —
    the herd manager becomes launchable as a real MCP server.
- Exit codes: 0 success, 1 operational failure, 2 usage error (argparse default).
- `--root` defaults to `$HEARTH_PHOENIX_FLEET_ROOT` when set; explicit flag wins; neither present →
  usage error for fleet/herd subcommands.
- `pyproject.toml` project version gets a **minor** bump alongside the new entry point.
- **Deployment note:** `fleet watch` and `herd` are themselves long-running processes; the
  supported deployment is running each as an auto-mode fleet service (the herd-manager recursion
  already envisioned in `design/mcp-transport-and-herd-manager.md`).

### 4.7 Adaptive-translation per-adapter I/O contracts (stage-3 validation half)

- **Predicate language decision (closes handoff open question 1): plain Python callables** through
  the existing DbC machinery. No new predicate DSL. S-expr-defined predicates remain future
  pisces-optional work (stage-4 territory).
- Public API (in the wrappers/translation layer, exact hook point enumerated from
  `MessageTranslator.translate()` where `register_sexpr_transform` already integrates):
  - `register_io_contract(adapter: str, direction: "inbound"|"outbound", predicate, name=None)` —
    predicate is `(message: dict) -> bool` (False or raise = violation). Multiple predicates per
    (adapter, direction) are allowed; all must pass; they run in registration order.
    Re-registering an existing (adapter, direction, name) replaces that predicate. Registry
    scoping (global vs per-translator-instance) mirrors whatever scoping
    `register_sexpr_transform` already uses — same pattern, confirmed during enumeration of the
    `translate()` hook point.
  - Enforcement: inbound contracts run before transforms, outbound after transforms, inside
    `translate()`. Violations raise the existing contract-violation error type with adapter name,
    direction, predicate name, and the offending message summary.
  - Honors `HEARTH_PHOENIX_CONTRACTS=off` (global kill switch, consistent with existing DbC).
- The `lift-http-path-to-action` / `coerce-types` stdlib entries stay **deferred** until a real
  protocol pair needs them (per handoff author's own guidance); stage 4 (suggestion engine)
  remains out of scope.

### 4.8 Self-restart e2e (piscesdb-shaped canonical consumer)

- Example under `examples/`: a daemon that, on a trigger, reads
  `HEARTH_PHOENIX_BOOTSTRAP_FIFO`/generation and requests its own restart with the CAS guard.
  The trigger is a **marker file appearing** — it cannot be stdin, because the bootstrap spawns
  daemons with `stdin=DEVNULL`.
- Startup race guard: the daemon verifies `state.daemon.pid == os.getpid()` (brief retry loop)
  before trusting `generation` — the bootstrap writes the new state after fork with no ordering
  guarantee relative to the daemon's first read, and a stale generation would make the CAS
  self-restart silently no-op.
- Integration test: daemon under auto-mode bootstrap requests self-restart → new generation
  observed, old process group fully gone, tree intact, `restarts` incremented, reaped recorded.

### 4.9a Package surface

New public API (`BootstrapLifecycle`, `BootstrapProcessProxy`, `FleetHealthLoop`,
`register_io_contract`, …) is exported from `hearthphoenix/__init__.py` per the existing export
convention.

### 4.9 Docs reconciliation

(This chunk depends on all implementation chunks — it writes the final inventory and must run
last; it must not be parallelized into documenting a stale snapshot.)

- `AGENTS.md`: fix stale phase status ("middle of Phase 2" → phases 1–3 done + this cycle),
  regenerate the module inventory (add `bootstrap.py`, `bootstrap_handle.py`, `fleet.py`,
  `procid.py`, `mcp_schema.py`, `mcp_server.py`, and this cycle's new modules), regenerate the
  `design/` doc list, document new env vars (§6) and the unified CLI, document the
  single-restart-authority and reconcile-on-connect principles.
- `PLAN.md`: note open question 2 as closed by hold-mode/adoption (this spec).
- `design/bootstrap-subreaper-design.md`: short addendum pointing here for hold mode, pgroup
  containment, generation/CAS, env injection.
- `readme-docs/`: user-facing section for the unified `hearthphoenix` CLI (fleet, bootstrap,
  watch, herd) and the supervised-worker-under-bootstrap pattern; the deployment example runs
  `herd` and `watch` as fleet services at high priority (foundational — stop last).

## 5. Testing strategy

Conventions: pytest; fast unit tests by default; `slow` marker for timing-dependent tests;
process-spawning end-to-end tests under `tests/integration/`. No new markers. Integration
fixtures MUST guarantee teardown kills every spawned bootstrap/daemon process tree even when the
test fails (finalizers: `stop_all` + pgroup kill by recorded pgids) — no process leaks in CI.

Required coverage (beyond per-module unit tests):
1. **Proxy contract test** — enumerated Popen surface (§4.3).
2. **Adoption matrix** — each row of the death matrix (§2) as an integration test; the
   supervisor-death row asserts zero worker downtime (worker pid unchanged across supervisor
   restart) and the both-die row asserts cold start.
3. **Exactly-one-worker** — kill the Supervisor process mid-`update()` under a bootstrap; assert
   exactly one worker process (group) exists after recovery.
4. **CAS restart** — stale `expect_generation` no-ops; current generation restarts.
5. **Group containment** — daemon spawns a grandchild; restart/stop leaves no survivors from the
   old group.
6. **Health loop** — probe types (pid/heartbeat-file/cmd); threshold → restart; flapping service
   → degraded after 3 restarts in window; manual restart re-arms; grace period respected
   (unit-testable with short intervals + `slow` marker where real sleeps are unavoidable).
7. **Launch mutex** — concurrent duplicate launches: one wins, one errors.
8. **Ordered shutdown** — mixed priorities stop in ascending order.
9. **CLI smoke** — `hearthphoenix fleet launch/status/watch`, `herd` handshake over stdio
   (subprocess-driven, integration). Includes asserting the generated MCP tool schemas for
   new/changed FleetManager signatures (list/dict params, filter methods).
10. **I/O contracts** — inbound/outbound violation raises with context; `HEARTH_PHOENIX_CONTRACTS=off`
    disables; sexpr-transform interplay (contracts gate transform output) when pisces present.
11. **Self-restart e2e** (§4.8).
12. **Owner lock** — second Supervisor attaching to an owned run_dir fails; stale lock (dead
    owner procid) is claimable.
13. **Hold-mode report-only** — health loop never issues restarts for a `hold`-mode service; it
    still records `health.json`.
14. **Generation supersession** — external restart of a hold-mode service: proxy reports old
    incarnation exited, Supervisor adopts the running new incarnation, exactly-one-worker holds.
15. **Bootstrap SIGTERM** — TERM-ing the bootstrap stops the daemon group cleanly and records
    `stopped`; no strays.

Blanket rule: **every normative rule in this spec** (command × state matrix, PIPE_BUF discard,
reader robustness, reaped cap, stopped-vs-error status boundary, single-watcher lock, env
fixity across respawns, grace-from-first-observation, generation pinning) **gets at least one
direct unit test in its owning chunk**, in addition to the numbered scenarios above.

Full suite (`python -m pytest tests/`) must be green at cycle end, including integration.

## 6. Semantic conventions (authoritative; all work orders reference this section)

- **Env-var prefix is `HEARTH_PHOENIX_`** — no TH; matches the existing quirk
  (`HEARTH_PHOENIX_CONTRACTS` etc.). New: `HEARTH_PHOENIX_BOOTSTRAP_FIFO`,
  `HEARTH_PHOENIX_BOOTSTRAP_STATE`, `HEARTH_PHOENIX_FLEET_ROOT` (CLI default root).
- **Ownership**: `owner.lock` in a run_dir names the sole policy authority by procid; staleness is
  defined as "procid no longer alive", checked at claim time (reconcile-on-connect).
- **Directory permissions**: run/service dirs `0700`.
- **Timeouts/intervals**: float seconds, everywhere. Intervals/deadlines are measured with
  `time.monotonic()`; on-disk timestamps are wall-clock epoch floats (`time.time()`).
- **Generation**: int, +1 per daemon spawn, and a property of the **service, not the bootstrap
  process**: a (re)starting bootstrap reads any prior `state.json` and continues monotonically
  (first-ever spawn = 1). Generation never goes backward for a service — a reset-to-1 after
  bootstrap resurrection would break every CAS guard and the proxy supersession rule. CAS guards
  compare equality.
- **Priority**: int, default 0. Shutdown order is **ascending** (0 stops first); **higher priority
  = more foundational = stops last**. Start order (future) would be the reverse. **Group is a
  label only** — it filters and reports; it never affects ordering this cycle (priority does).
- **Service status model**: `running` = bootstrap alive ∧ daemon alive ∧ not degraded; `error` =
  bootstrap alive ∧ daemon `held-dead` (unhandled crash); `degraded` = health loop gave up
  (crash-loop); `stopped` = intentionally down — state `stopped` (bootstrap alive or not) or no
  live bootstrap. An intentional stop or a mid-`update()` window is `stopped`, never `error`.
  `daemon_alive` is always procid-checked (PID reuse never counts as alive).
- **FIFO protocol**: newline-delimited JSON objects, UTF-8, each line < 4096 bytes (`PIPE_BUF`);
  writers open write-only, non-transactionally; unknown fields ignored; malformed lines discarded
  with a log.
- **Exit codes in proxy `.poll()`**: Popen convention — nonnegative = exit code, negative =
  -signal.
- **State/meta/health JSON files**: always written atomically (temp file + `os.rename` in the same
  directory). **Reader robustness**: every reader treats a missing or unparseable file — or a
  missing directory, including the fleet root itself — as "absent" plus a logged warning — never
  an exception that propagates. A corrupt hand-edited meta.json must not crash the watch loop or
  a status call.
- **"Healthy"**: the probe's definition only (exit 0 / fresh mtime / procid-alive);
  `HealthStatus` enum from `health.py` is the canonical vocabulary.
- Platform: Linux is the supported target (subreaper, `/proc` jiffies); non-Linux behavior is
  best-effort, unchanged from existing code.
- **Code style**: AGENTS.md (§"Code style") is authoritative and rides into every work order —
  `from __future__ import annotations`, PEP 604 unions, docstrings on public APIs, stdlib-only,
  module-level `logger = logging.getLogger(__name__)`, relative intra-package imports.

## 7. Out of scope (explicit)

- Supervisor internal refactor (option B) — rejected, not deferred.
- Stage 4 suggestion engine; `lift-http-path-to-action`/`coerce-types` stdlib entries.
- Multi-daemon MCP routing/namespacing; xylem integration; cross-repo piscesdb changes.
- `Supervisor.update()` → `McpWorkerServer.swap_worker` wiring (needs a production MCP-transport
  worker first).
- Parallel-within-tier shutdown; service start-ordering.
- `wrap_worker(bootstrap_run_dir=...)` convenience sugar (construct `BootstrapLifecycle`
  explicitly this cycle).
- Windows/macOS support beyond existing best-effort.
- `bootstrap.log` rotation — the log grows unbounded under an immortal bootstrap; documented in
  readme-docs as an operator concern (logrotate with copytruncate).

## 8. Open questions

None. All handoff open questions relevant to this cycle are closed by this spec (Supervisor×
bootstrap relationship → §2; contract predicate language → §4.7; grandparent hotswap → §2 plain
nesting + hold mode).
