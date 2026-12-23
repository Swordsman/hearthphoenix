# Bootstrap Subreaper Pattern

**Status: Implemented** in `hearthphoenix/bootstrap.py` (748 lines at version 0.3.0; it grew past the 200-line target below with backoff, CAS, the state schema and reprobe), tests in `tests/test_bootstrap*.py`. CLI: `python -m hearthphoenix.bootstrap [--fifo F] [--state S] -- CMD...` or `hearthphoenix bootstrap`. See the addendum at the end for what changed since this design.

## Problem

Any supervised process that needs to self-restart (or be restarted by its children) kills its entire process tree when it dies. This affects every managed daemon in the fleet — xylem, agent terminals, MCP servers, anything that agents can trigger a restart on.

## Solution: Two-Process Split

Split every managed service into two processes:

**Bootstrap** — immortal, trivial process. Does almost nothing: spawns the daemon, relays commands via named pipe, reaps children. Too simple to ever need restarting.

**Daemon** — the actual service logic. Fully replaceable. Can be killed and restarted without affecting anything else in the process tree.

### Key mechanism: `PR_SET_CHILD_SUBREAPER`

Linux kernel feature (`prctl(PR_SET_CHILD_SUBREAPER, 1)`). Tells the kernel: "if any of my descendants become orphaned, reparent them to me instead of PID 1."

This means the bootstrap owns the entire subtree. When the daemon dies, its children (agents, sessions, workers) get reparented to the bootstrap, not to init. The bootstrap can then hand them off to the new daemon.

### Restart flow

```
1. Agent (or fleet manager) sends "restart" to bootstrap via named pipe
2. Bootstrap sends SIGTERM to daemon, waits for exit
3. If daemon doesn't exit in 30s, SIGKILL
4. Bootstrap spawns new daemon
5. New daemon reads session state from disk, resumes supervision
6. Agent processes never noticed — their parent (bootstrap) never died
```

### Communication

Bootstrap ↔ daemon communicate via a named pipe (FIFO) at a known path. Messages are newline-delimited JSON. The daemon sends spawn requests; the bootstrap does the actual fork+exec so agents are children of the bootstrap, not the daemon.

### Why not systemd?

WSL doesn't always have systemd. Even when it does, systemd can't do the subreaper trick — it reparents to PID 1, which doesn't know about xylem's session state. The bootstrap is application-aware.

## HearthPhoenix integration

HearthPhoenix fleet manager should own the bootstrap layer as a generic primitive:

- `hearthphoenix bootstrap <service>` — start a bootstrap for any managed service
- Fleet manager tracks bootstraps, not daemons — the bootstrap is the stable identity
- Restart commands go through fleet manager → bootstrap → daemon
- Health checks target the daemon; if unhealthy, fleet manager tells bootstrap to cycle it
- Bootstrap reports child deaths back to fleet manager for fleet-wide visibility

This means individual services (xylem, MCP servers, etc.) don't implement their own restart logic. They just run as daemons under a hearthphoenix bootstrap.

## Implementation notes

- Bootstrap should be <200 lines. If it's more, something is wrong.
- All FDs must be FD_CLOEXEC before fork to prevent leaking into agents
- SIGCHLD handling must be signal-safe: write PIDs to a pipe, process in main loop
- Agent identity verification needs boot_time + start_jiffies from /proc to detect PID reuse
- Session state lives on disk, not in memory — the new daemon reads it cold

## Origin

Pattern derived from adversarial refinement (adversarial-loop) of the xylem self-restart problem, 2026-06-09. Core insight: PR_SET_CHILD_SUBREAPER eliminates the need for external supervisors.

## Addendum (2026-12-22, version 0.3.0): as built

This design is kept as written above; the code differs in these ways (spec
`design/completion/spec_v1.0.0.md` sections 5.2.1 to 5.2.17, fleet spec section 4.1):

- **Commands.** The daemon does not ask the bootstrap to fork agents; the extra-child `spawn`
  was removed. FIFO commands are `restart`, `stop` (daemon down, bootstrap stays), `spawn`
  (start the daemon when held-dead or stopped; an optional `argv` replaces the stored one) and
  `exit` (daemon down, bootstrap exits 0; SIGTERM and SIGINT do the same). Every command takes
  an optional `expect_generation` and is a logged no-op on a mismatch. Malformed lines, or lines
  of 4096 bytes or more, are discarded with a warning.
- **Process groups.** The daemon runs in its own process group; stop and restart kill the whole
  group (SIGTERM, `graceful_timeout`, SIGKILL).
- **State.** `state.json` (atomic) records `status` (`running`, `held-dead`, `stopped`,
  `backoff`), the current `daemon` (`pid`, `pgid`, `start_jiffies`, `generation`), `generation`,
  `respawn`, `restarts`, `argv`, `config_hash`, `reaped` (last 100), `last_exit` (with `cause`:
  `commanded` or `died`), `held_exit`, `respawn_at`, `launch_env_hash`. Liveness checks compare
  the recorded `/proc` start time to defeat PID reuse.
- **Respawn modes.** `auto` respawns unrequested deaths after `min(0.5 * 2**k, 30.0)` s, and after
  10 consecutive quick deaths (or 3 exits 126/127) waits `--reprobe-interval` (default 600 s)
  between tries. `hold` leaves a death `held-dead` for a policy owner (a Supervisor using
  `BootstrapLifecycle`, which claims `owner.lock`).
- **Environment and output.** The daemon's environment is fixed at launch plus
  `HEARTH_PHOENIX_BOOTSTRAP_FIFO` and `HEARTH_PHOENIX_BOOTSTRAP_STATE`, so it can restart itself
  with a CAS-guarded `restart` (`examples/self_restart_daemon.py`). stdin is `/dev/null`;
  stdout and stderr go to `bootstrap.log` in the run directory.
- **Defaults.** Without `--fifo` or `--state` the bootstrap uses a private run dir under
  `${XDG_RUNTIME_DIR:-/tmp}/hearthphoenix-<uid>/` with a WARNING (spec 5.2.18).
- **Fleet integration** is built as planned in "HearthPhoenix integration" above:
  `FleetManager` tracks bootstraps by run directory, restarts go through the FIFO, and
  `FleetHealthLoop` checks daemons and runs the recovery ladder (restart, rollback to an earlier
  launch record, older records, `clean_cmd`, quarantine with reprobe) for auto-mode services.
