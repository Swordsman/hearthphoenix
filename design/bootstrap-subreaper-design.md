# Bootstrap Subreaper Pattern

**Status: Implemented** — `hearthphoenix/bootstrap.py` (195 lines), tests in `tests/test_bootstrap.py`. CLI: `python -m hearthphoenix.bootstrap --fifo F --state S -- CMD...`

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
