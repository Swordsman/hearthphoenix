# HearthPhoenix Completion Cycle: Mission Statement (v1.0.0)

Status: normative for intent. Companion documents in this directory: `spec_v1.0.0.md` (mechanism), `scenarios_v1.0.0.md`, `walkthrough_v1.0.0.md`, and the four structural companions.

## 1. What the project is

HearthPhoenix is a zero-dependency Python library and command-line tool for keeping long-running processes alive and replaceable. A supervisor owns a disposable worker process and can swap in a new version of it transactionally: snapshot the current code, start the new one, prove it healthy, and commit, or restore the last known good version on failure. A bootstrap process holds a daemon's process tree together across the daemon's own restarts, and a fleet layer manages many bootstrapped services from one directory, with health-driven restarts and an MCP interface so agents can operate the fleet. A wrapper layer puts several network interfaces in front of an external daemon that cannot be modified.

This cycle takes the library from "most parts exist and the unit suite is green" to "every documented feature works end to end, is tested by evidence a second party checked, and is installable as a package with a `hearthphoenix` command."

## 2. The problem it solves

Today the unit suite passes (276 tests), yet the library's headline feature does not work when used as documented. A verified audit (`NOTES/recon-log-2026-12-01.md`, re-checked on 2026-12-22) found:

- The worker SDK never answers health checks on any transport, so every supervised hotswap of a `WorkerApp` worker fails its health check and rolls back. Workers built on the SDK ignore SIGTERM and must be killed.
- Several transports and adapters cannot work through the stock spawn path (pipes are never connected; adapter transport names are rejected by the worker; two HTTP frontends in one process answer for each other).
- The bootstrap restarts a dead daemon in a tight loop with no delay, and kills only the daemon's PID, leaking grandchildren.
- The planned fleet-integration cycle (hold mode, adoption by the supervisor, process-group containment, CAS restarts, health loop, unified CLI, I/O contracts) is fully designed but unbuilt.
- Every example script either crashes or cannot be stopped, and roughly twenty documentation claims contradict the code.

A user who follows the docs gets a supervisor that rolls back healthy code, a CLI that does not exist, and examples that fail. That is the gap this cycle closes.

## 3. What the system does (at cycle end)

Facts the cycle must make true, each proven by a test:

- A worker built on the SDK serves health and shutdown on whichever transport its supervisor configured (REST, Unix socket, heartbeat file, pipe, CLI), and exits promptly and cleanly on SIGTERM or SIGINT.
- A supervisor started on such a worker hotswaps a healthy new version (commit) and restores the safe version when the new one is unhealthy (rollback), with no stray processes left behind.
- A supervisor can run its worker under a bootstrap instead of as a direct child, and a new supervisor adopts a still-running worker after the old supervisor dies, with zero worker downtime.
- A bootstrap contains its daemon's whole process group, numbers each daemon incarnation with a generation, accepts compare-and-swap commands, backs off when a daemon dies repeatedly, and stops its daemon tree cleanly on SIGTERM.
- A fleet of services can be launched, listed, filtered by status, health-checked with restart and crash-loop protection, and shut down in priority order, from Python, from the `hearthphoenix` command, or from an MCP client.
- A daemon wrapper starts the daemon it wraps, exposes it on every configured frontend, rejects excess concurrent requests instead of growing without bound, and reports state driven by backend health.
- Per-adapter input/output contracts can be registered on the translation layer and are enforced.
- Every example under `examples/` runs to completion as an automated test.
- The package builds as a wheel and an sdist, installs into a clean environment, and provides `hearthphoenix` and `python -m hearthphoenix`.
- The documentation describes the code as it is.

Aspirational and explicitly not promised by this cycle: Windows and macOS support beyond the existing best effort, a continuous-integration service, and anything listed as out of scope in the fleet spec.

## 4. Why this architecture

- **Policy and mechanism stay separate.** The supervisor decides (crash-loop limits, rollback, hotswap); the bootstrap does (spawn, kill, reap, survive). They meet at the existing lifecycle seam, so the supervisor's transactional core is not rewritten. This was decided in the fleet spec and is kept.
- **Observed state over cached state.** Every layer re-derives its decisions from the state file, process identity and generation each time it acts. That one rule gives adoption, crash-transparent managers and safe concurrent commands without special cases.
- **The worker side mirrors the transport side.** Each parent-side transport client gets exactly one worker-side endpoint that speaks the same wire format. The worker SDK picks the endpoint from the environment the supervisor provides, so a worker never hard-codes its transport.
- **Pure standard library.** Zero runtime dependencies keeps the library deployable anywhere Python runs, including inside the processes it supervises. The s-expression features stay an optional import of the separate `pisces` package.
- **Fix the code when it breaks a sensible intent; fix the docs when the code is the better design.** Each audited contradiction gets one recorded decision, so no contradiction survives in either direction.

## 5. Competitive position

HearthPhoenix replaces hand-rolled restart loops, `systemd` units written per script, and ad hoc "kill and relaunch" scripts for Python services that need to be updated without losing state or uptime. Unlike general process managers (supervisord, systemd, PM2) it understands code versions: it snapshots, health-gates and rolls back an update as one transaction, and it states per operation what it can guarantee about a given worker.

## 6. Cooperative position

It runs alongside existing tooling rather than replacing it. A fleet root can itself be started by systemd or a container entrypoint. Workers can be any executable; the SDK is optional sugar for Python workers. The MCP herd server lets agent frameworks operate the fleet through a standard protocol. Logs are plain files that work with logrotate.

## 7. Invariants

- Zero runtime dependencies: the installed package imports only the Python standard library; `pisces` is optional and imported lazily.
- Every process has exactly one restart authority at any moment; authorities form a chain, never siblings over the same process.
- Every layer derives decisions from observed current state, never from cached assumptions, and every command that could act on the wrong incarnation carries a generation guard.
- A bootstrap has at most one daemon process tree at any time; stopping or cycling a daemon leaves no survivor from its process group.
- A generation number for a service never goes backward.
- No runtime step waits on a human. Every recovery decision is made ahead of time: failures are classified from what is observable, a failing action is never repeated indefinitely but escalated to a different one, every recovery step is checkpointed and reversible, and events are emitted for watchers without depending on them.
- A missing or unset setting never blocks: the code picks a sensible default, warns naming the setting and the value, and proceeds; it raises only where proceeding would do damage.
- A supervised update either commits a healthy new version or leaves the safe version running (or reports, without hiding it, that it could not); every update result carries a health result object.
- No test, example or command leaves a stray process running after it finishes, including when it fails.
- Each JSON state file has exactly one writing component and is written atomically; every reader treats a missing or corrupt file as absent, never as a crash.
- Run and service directories are private to their owner (mode 0700).
- Python 3.10 or newer; Linux is the supported platform.
- The documentation, the examples and the code agree; where they disagreed, one recorded decision settled which one changes.
- "Done" means independently checked: every work unit's tests are re-run by someone other than its author, and anything only self-graded is labeled as such.
- Changes land on a branch and a pull request, never directly on `master`.
