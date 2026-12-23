# HearthPhoenix Completion Cycle: Walkthrough (v1.0.0)

Status: non-normative. A plain-language blueprint of the completion spec and the fleet-integration design it pulls in. Headings line up one to one with the spec's sections so the two can be read side by side. The gaps the first cold read found (`_cold_read_findings.md`) have been resolved in the spec; this text follows the resolved version.

## Overview: what the system is, in one picture

Think of a restaurant kitchen. The **worker** is the line cook doing the actual work. The **supervisor** is the head chef: decides when a cook is replaced, tastes the first plate of a new recipe (the health check), and if it is bad, goes back to the last recipe that worked (rollback to the safe snapshot). The **bootstrap** is the building manager: it does not care about recipes, it keeps the lights on, makes sure that whoever is in the kitchen leaves with everyone they brought (process groups), and can be told "clear the kitchen" or "let the next shift in" through a slot in the door (the command FIFO). The **fleet** is a property manager for many buildings, with a night watchman (the health loop) who walks the halls and calls for restarts. The **wrapper** is a front desk that puts several entrances (HTTP, socket, pipe) in front of a back office (an external daemon) that cannot be renovated.

This cycle does not change that picture. It makes every part of it actually work when used as documented, adds the pieces the fleet design specified but nobody built, and proves all of it with tests someone other than the author re-ran.

## 1. Key terms

- **Worker**: the throwaway process that holds the business logic. Expect it to be killed and replaced.
- **Supervisor**: the policy object for one worker. It decides; it does not keep processes alive by itself.
- **Transport**: how the supervisor talks to its worker, seen from the supervisor's side. Five kinds: REST (HTTP), Unix socket, heartbeat file, stdin/stdout pipe, and CLI (the supervisor runs its own health command). A transport does two things: it tells the worker, through environment variables, how it will be contacted, and it asks the worker "are you healthy?".
- **Endpoint**: the new worker-side half of a transport. Until now only the asking half existed, which is why every health check failed. Each transport gets exactly one endpoint that speaks its wire format.
- **Transport name**: the value of the `HEARTH_PHOENIX_TRANSPORT` variable. Besides the five transport names it accepts four adapter names, because the wrapper launches daemons with those.
- **Lifecycle**: the plug between supervisor and process management: spawn, kill, wait for healthy, roll back and restart. Swapping this plug is how a supervisor's worker moves under a bootstrap without the supervisor's code changing.
- **Bootstrap**: a small long-lived process that owns one daemon's process tree. It is a "subreaper": orphaned grandchildren get re-parented to it instead of to init, so it can collect them.
- **Daemon**: whatever the bootstrap runs.
- **Generation**: a counter, one per daemon start, that never goes backward for a service. It is how every command can say "I mean this incarnation".
- **Fleet**: a directory with one run directory per service, managed as a group.
- **Recon**: the audit of every tracked file done on 2026-12-01 and re-verified on 2026-12-22. Its 47 numbered contradictions are the cycle's to-do list. The re-check confirmed 43, partly confirmed one, and left three planning items unchecked; it also found four further bugs.
- **Wrapper, frontend, backend**: the wrapper fronts an external daemon. A frontend adapter accepts client requests; a backend adapter talks to the daemon; bidirectional does both.
- **Leak guard**: a check that fails the test run if any process the tests started is still alive at the end.
- **Self-graded vs independently verified**: whether only the author checked a result, or a second agent re-ran it.

## 2. Normative dependencies

Three outside documents matter, with clear precedence. The fleet design is adopted whole, but sixteen amendments (called F0 to F15 below) override it where they speak; where they are silent, the fleet design rules. The repo's code-style rules govern new code: future annotations, `X | None` unions, docstrings, standard library only, a module-level logger, relative imports. The old fleet task graph is a parts bin, not a plan: its contracts and fixtures can be reused, but this cycle's own task graph replaces it. The recon is evidence; every one of its items gets exactly one decision in the decision log, so nothing is left hanging.

## 3. Prior art and lineage (observed substrate)

Most of the library exists and is kept as is: contract machinery (preconditions and postconditions as Python callables, a verifier and a cache), the capability scanner (reads a worker's source with the AST module to see what it can do), the guarantee matrix (per operation: guaranteed, best effort, unknown, not supported), snapshots (files named `name.YYYYMMDD-HHMMSS` plus a `safe` symlink), health types (four statuses: healthy, degraded, unhealthy, crash loop), the lifecycle, and the supervisor. The baseline is 276 tests green, two files skipped unless the optional `pisces` package is importable.

The five parent-side transports keep their exact wire formats; the new endpoints must match them:
- REST: the worker serves HTTP on localhost at the given port; `GET /health` with status 200 means healthy; `POST /shutdown` asks it to stop.
- Socket: a Unix socket at the given path (or, in TCP mode, a host and port); the supervisor sends the line `{"action":"health"}` and wants `"status": "healthy"` back.
- File: the worker keeps rewriting a JSON heartbeat file; healthy means the file is fresher than the check timeout and says `"status": "ok"`.
- Pipe: JSON lines over stdin and stdout, same request and reply as the socket.
- CLI: the worker does nothing; the supervisor runs a health command and looks at the exit code.

The wrapper's backend adapters keep theirs too (HTTP `/invoke` and `/health`; socket and pipe JSON lines; CLI runs `cmd --health`).

## 4. Architecture of the cycle

The work is split into seven streams, each a queue of tasks: test infrastructure (T), worker side (W), supervisor and lifecycle (S), daemon wrapper (D), contracts (C), fleet integration (F), and the finishing stream (X: examples, end-to-end proof, packaging, docs). T comes first because every later test must run under the leak guard. The middle five run in parallel except for two real dependencies: the fleet's lifecycle adoption needs the supervisor stream's lifecycle changes, and the wrapper's pipe backend needs the supervisor stream's pipe spawning. X comes last because it proves and documents everything else; docs are the very last task so they describe the finished code, not a snapshot of it.

## 5. Workstream F: fleet integration cycle

### 5.1 Scope, and the fleet design explained

The fleet design solves one problem: the supervisor and the bootstrap were two restart engines that would both try to restart the same process. The answer is a **policy/mechanism split**. The bootstrap can be told to be pure mechanism; the supervisor stays pure policy; they meet at the lifecycle plug.

**Hold mode.** A bootstrap normally runs in `auto` mode: daemon dies, it respawns it. In `hold` mode it only writes down the death (`status: "held-dead"`, with exit code, signal and time) and waits for a command. It decides nothing. This is what lets a supervisor be the single decider.

**BootstrapLifecycle and the proxy.** A lifecycle whose `spawn` launches (or adopts) a hold-mode bootstrap and hands the supervisor a stand-in object that looks like a `subprocess.Popen`: `poll()`, `pid`, `returncode`, `terminate()`, `kill()`, `wait()`. Behind the stand-in, `poll()` reads the bootstrap's state file and checks the daemon's identity; `terminate()` and `kill()` become FIFO `stop` commands (stop, not exit, because the bootstrap must survive for the next `spawn`). The supervisor's monitor ticks once a second and polls this stand-in exactly as it polls a real child, so the supervisor's code does not change. A contract test lists exactly which `Popen` features the supervisor touches and asserts the proxy has precisely those, so nobody widens it silently. After any death, deliberate or not, the bootstrap records the last exit (code or signal, time, generation) in the state file, so `poll()` always has an exit to report.

The proxy's stop is "make it stop", not "send one stop": read the current generation, send `stop` guarded by that generation, check, repeat until the daemon is observed down or a timeout raises. One unguarded stop could hit a successor that a self-restart just started, and let an update commit while an old daemon still runs.

**Generation pinning.** The proxy remembers the generation it was created at. If someone else restarts the worker (an operator's fleet restart, or the daemon restarting itself), the generation moves on and the proxy reports its incarnation as exited, even though a new daemon runs. The proxy also says why: a read-only `superseded` flag is true when the exit is only "someone moved the generation on while a daemon runs". The supervisor's monitor checks that flag; when set it logs, records no crash, does not roll back, and simply calls `spawn` again, which attaches to the new incarnation. Exactly one worker, honest accounting, and an operator restart never counts as a crash or rewrites the code from the safe snapshot. Plain child processes never set the flag, so direct supervision behaves as before.

**Adoption.** Every `spawn` first looks at what is actually there:
- bootstrap alive, daemon running, identity matches: attach, spawn nothing;
- bootstrap alive, daemon held-dead or stopped: send `spawn`, wait for the new generation;
- bootstrap dead: kill any orphaned daemon group using the recorded group id, then launch a fresh bootstrap.
It always waits until the daemon is observed (default 10 s) and raises otherwise, so the supervisor never holds a stand-in for a daemon that never came up.

**Owner lock.** The run directory holds `owner.lock` naming the owning process by procid. Procid means pid plus the process start time in clock ticks from `/proc`, so a recycled pid never looks like the old owner. The lock also holds a random token made per lifecycle object. Claiming: a dead owner's lock is stale and may be taken; a live owner with a different token means refusal, even inside one process (tests often build two supervisors in one process); the same token is a harmless re-claim. Two supervisors can never adopt the same bootstrap. Release is by staleness, not deletion, because the lifecycle plug has no shutdown hook and `update()` stops workers while the lock must stay. It is like a hotel key card that stops working when the guest checks out of life, not when they hand it in.

**The rules behind all of it.** Single restart authority: every process has exactly one decider; in auto mode the bootstrap, in hold mode the attached supervisor; the fleet and health loop only issue commands. Authorities form a chain, never siblings. Reconcile on connect: every layer, on every start, reconnect and tick, decides from what it observes now (state file, procid, generation), never from what it remembers. Adoption, safe concurrent commands and managers that survive crashes all fall out of that one habit.

**The death matrix.** Worker dies: bootstrap records held-dead, supervisor sees it next tick, its policy decides, respawn goes through the FIFO. Supervisor dies: the worker does not notice; the supervisor's own bootstrap restarts it and it adopts the live worker with zero downtime. Both die: the new supervisor finds held-dead and cold-starts. The worker's bootstrap dies: the supervisor notices on its tick, the lifecycle kills the orphaned worker group and relaunches, and the supervisor treats it as a worker crash.

**Process groups.** The bootstrap starts each daemon in its own process group and records the group id. On stop, on commanded restart and before any respawn it signals the whole group: SIGTERM, wait the grace period, SIGKILL. So a cycled daemon cannot leave grandchildren behind: at most one daemon tree per bootstrap, ever.

**Generation and compare-and-swap (CAS).** The state file carries the generation, starting at 1 and rising by one per spawn, continuing across bootstrap restarts by reading the old state file. `restart`, `stop` and `spawn` may carry `expect_generation`; if it does not equal the current one, the bootstrap logs and does nothing. This is the same idea as a database "update where version = N": a command can only hit the incarnation it was aimed at. The health loop and self-restart always send it.

**Launch mutual exclusion.** `FleetManager.launch` creates the service directory with `mkdir` as the lock. If it already exists and its bootstrap is alive, that is an error; if dead, cleanup and proceed. Two launches of the same name cannot both win.

**FIFO line size.** Commands are single JSON lines under 4096 bytes, the size POSIX guarantees a pipe write is atomic, so several writers (CLI, health loop, a daemon restarting itself) never interleave halves of lines.

**Run-directory layout.** Per service, mode 0700: `fifo`, `state.json` (written only by the bootstrap), `meta.json` (written at launch: group, priority, health probe, and the resurrection record), `health.json` (written only by the health loop), `owner.lock`, and `bootstrap.log` (bootstrap and daemon output, the one shared file). The fleet root also holds `watch.lock`. One writer per JSON file, always written to a temp file then renamed, and every reader treats a missing or broken file as absent with a warning, never a crash.

**Bootstrap state file.** One consolidated schema, written only by the bootstrap: its own pid; status (`running`, `held-dead`, `stopped`, `backoff`); a `daemon` record with pid, group id, start ticks and generation (empty only before the first spawn); the generation again at top level for cheap reads; the respawn mode; a restart count kept equal to generation minus one; the stored daemon argv; the config hash the launcher gave (see adoption below); the reaped list (capped at the last 100 because the bootstrap is meant to live forever); the last exit of any death; the held exit (the same as the last exit while held-dead, else empty); the scheduled respawn time while in backoff; and a hash of the launch environment, kept for diagnostics only. The old flat daemon pid and start keys, the extra-child marker key and the stopping flag are gone, and every reader changes in the same step, because nothing outside the package reads the file.

**Command by state.** `restart`: running means cycle; held-dead or stopped means spawn. `stop`: running means group-kill and record stopped; otherwise nothing; the bootstrap stays up so a later `spawn` or `restart` works. `spawn`: running means warn and do nothing; otherwise spawn. A separate `exit` command (also what SIGTERM or SIGINT to the bootstrap does) group-kills the daemon if it runs, records stopped, and ends the bootstrap with code 0. Think of `stop` as sending the shift home and `exit` as locking up the building.

**Environment injection.** The daemon gets `HEARTH_PHOENIX_BOOTSTRAP_FIFO` and `HEARTH_PHOENIX_BOOTSTRAP_STATE`, so it can find its own generation and ask for its own restart.

**Bootstrap signals.** On SIGTERM or SIGINT the bootstrap stops the daemon group gracefully, writes `stopped`, and exits 0, so a host shutdown never strands a daemon tree. Note that under a bootstrap a worker's output lands in `bootstrap.log`, not where direct supervision sent it.

**Environment fixity.** A daemon's environment is fixed when its bootstrap is launched; respawns reuse it. What adoption compares is not the whole environment but a fingerprint of the transport settings: the lifecycle hashes the transport `config` dictionary it was given and passes the hash at launch; the bootstrap stores it. Every adoption path (attach included) compares the stored hash with the new one; on mismatch the lifecycle ends the old bootstrap with `exit` and launches a fresh one. So a new supervisor whose shell happens to have different unrelated variables still attaches with zero downtime, and a supervisor with a changed port never talks to a worker on the old one.

**Fleet manager additions.** `launch` gains a working directory (recorded for resurrection), group (a label only), priority (an integer; shutdown goes from low to high, so higher means more foundational and stops last), respawn mode, a declarative health probe, and an environment delta. These go into `meta.json` as the resurrection record. Filter views (`status_running`, `_stopped`, `_error`, `_degraded`) return the same shape as `status_all`, just fewer entries. `shutdown` stops in priority order, one service at a time within a tier, sorted by name, except that a hold-mode service whose owner lock names a live process goes to the very end, so a supervisor always stops before the worker it owns and cannot respawn it mid-shutdown; `stop_all` stays the unordered emergency stop. Both end each bootstrap (`exit`); `stop` for one service does too, unless asked to keep the bootstrap, and `restart` of a service whose bootstrap is dead resurrects it, so stop then restart works. `health_all` gathers each service's `health.json`. Every public method is automatically an MCP tool, and its docstring is the description an agent reads. Status values: running (bootstrap and daemon alive, not degraded), error (bootstrap alive, daemon held-dead or in backoff), degraded (the health loop gave up), stopped (deliberately down, or no bootstrap).

**Health loop.** A watchman process (`hearthphoenix fleet watch`) that claims `watch.lock` so there is only ever one. Every tick (10 s minimum) it re-lists services and re-reads each `meta.json`, so new services and edits take effect without a restart. Check sources in order: a check registered in Python, the `meta.json` probe, or pid-alive by default. Probe types: pid, heartbeat file (fresh within `max_age`), and command (exits 0 within its timeout, run in the service directory). Probes are trusted input because only the owner of the 0700 root can write them. Three consecutive failures trigger a CAS-guarded restart; any healthy result or generation change resets the count; 30 s of grace follows every generation change, including first sight of a service, so slow starters are not killed at birth. Repeated failures climb the recovery ladder described under F16 below instead of stopping to wait for an operator. Ladder state survives a watchman restart because it is on disk. For hold-mode services the loop only reports, because the supervisor is the decider. If an auto-mode service's bootstrap is dead, the loop kills the orphaned group and relaunches from the resurrection record. For an auto-mode service in backoff the loop stands back: it records unhealthy and issues no restart, because the bootstrap is already handling it. It counts its own failed restarts and respawns it observes but did not cause, and only deaths the bootstrap records as `died`: an operator's stop or restart is recorded as `commanded` and never counts as a crash.

**Unified CLI.** One `hearthphoenix` command (also `python -m hearthphoenix`), a thin dispatcher over existing entry points: `fleet` (launch with group, priority, respawn and health; status, filters, shutdown, watch), `bootstrap` (sugar for fleet launch, or raw mode when `--fifo`/`--state` are given), `mcp MODULE:CLASS` (serve any object as MCP tools), and `herd` (serve the fleet manager as an MCP server on stdio). `--root` falls back to `HEARTH_PHOENIX_FLEET_ROOT`. Exit codes: 0 success, 1 operational failure, 2 usage error. `watch` and `herd` are meant to run as fleet services themselves.

**Per-adapter I/O contracts.** On the translation layer you can register plain Python predicates per adapter and direction (inbound or outbound). Inbound ones run before transforms, outbound ones after, all inside `translate()`, in registration order; re-registering the same name replaces it. Any False or exception raises the existing contract-violation error with adapter, direction, predicate name and a message summary. `HEARTH_PHOENIX_CONTRACTS=off` turns them all off. A predicate language was considered and rejected in favour of plain callables.

**Self-restart example.** A daemon watching for a marker file (stdin is `/dev/null` under a bootstrap), checking that the state file already names its own pid before trusting the generation, then writing a guarded restart.

### 5.2 The amendments

#### 5.2.1 Stop, exit and one state schema (F0)

Two operations, kept apart. FIFO `stop` takes the daemon down and leaves the bootstrap running (status stopped); FIFO `exit`, or SIGTERM to the bootstrap, takes the daemon down and ends the bootstrap. On the handle, `stop` waits until the state file says stopped, and a new `shutdown` waits until the bootstrap process is gone; both raise `BootstrapError` on timeout, whether the handle launched or attached, never a `subprocess` exception. The fleet's `stop` ends the bootstrap unless told to keep it; `stop_all` and the ordered `shutdown` always end it; `restart` on a dead bootstrap resurrects it. The proxy's stop keeps the bootstrap. The state file gets one consolidated schema (described above). Why: the old code made `stop` end the bootstrap while the command table assumed it survived, and half the system depended on one reading and half on the other.

#### 5.2.2 Backoff on auto respawn (F1)

Only a death nobody asked for counts: one reaped while running, with no commanded restart, stop, exit or guarded self-restart in progress. Commanded cycles respawn at once and leave the counter alone. For a death that counts, the bootstrap first group-kills the dead daemon's group, then waits `min(0.5 x 2^k, 30)` seconds, where k is the number of consecutive quick deaths including this one (quick means alive under 10 s by the monotonic clock). A death that is not quick sets k to 0, so its wait is half a second; the first quick death waits one second, then two, four, and so on up to thirty. The wait is the `select` timeout, never `sleep`, so commands and signals keep working. State shows `backoff` and the epoch time of the respawn. `restart` and `spawn` during backoff spawn now; `stop` cancels and records stopped; `exit` cancels and exits. A failed exec (exit 127) is just another quick death. Fleet status shows backoff as error. Analogy: a doorbell that rings again after a longer pause each time nobody answers. Why: today's tight loop burns CPU and floods the log.

#### 5.2.3 `spawn` semantics (F2)

`spawn` stops forking an extra child next to the daemon. It follows the command table. When it actually starts a daemon and carries an argv, that argv replaces the stored one and is used for every later respawn; a `spawn` that does nothing (daemon already running, or the wrong generation) changes nothing, argv included. The handle's `spawn` returns the new daemon's pid when it waited and a daemon started. Resurrection after bootstrap death still uses `meta.json`, so a custom argv does not survive bootstrap death.

#### 5.2.4 Working directory (F3)

Launch takes a `cwd` (default: the caller's); the daemon inherits it, and the fleet records it in `meta.json` for resurrection.

#### 5.2.5 Task hygiene (F4)

No two tasks in one wave edit the same file; the self-restart test waits for the respawn task.

#### 5.2.6 Environment facts in work orders (F5)

Who makes the virtualenv and where `pisces` comes from are written down, because the old work orders described a `.venv` that does not exist.

#### 5.2.7 Malformed FIFO input (F6)

Anything that is not valid UTF-8, JSON, an object, or under 4096 bytes is logged and dropped; it can never crash the bootstrap.

#### 5.2.8 Timeout errors (F7)

Folded into F0: stop and shutdown timeouts raise `BootstrapError`.

#### 5.2.9 MCP schema details (F8)

Defaults that can be JSON-encoded appear in the tool schema; unannotated parameters get an empty schema rather than an error, because `hearthphoenix mcp` must be able to serve arbitrary objects.

#### 5.2.10 No pipe transport under a bootstrap (F9)

The bootstrap sends daemon output to its log, so there is no pipe to talk over; the lifecycle refuses up front with a clear error. (Superseded by F17: it now warns and switches that worker to a Unix socket in the service run dir.)

#### 5.2.11 Superseded is not a crash (F10)

The proxy's `superseded` flag, and the supervisor's reaction to it, described under generation pinning above.

#### 5.2.12 Ordered shutdown and policy owners (F11)

Live-owned hold-mode services stop last, described under fleet manager additions above; the docs also tell operators to give a supervisor service a lower priority number than its worker.

#### 5.2.13 Adoption by config hash (F12)

The transport-config fingerprint, described under environment fixity above; the launch call and the bootstrap's command line both gain a way to pass it.

#### 5.2.14 Owner-lock token (F13)

The per-object token, described under owner lock above; the health loop's `watch.lock` uses the same helper with its own token.

#### 5.2.15 Health loop and backoff (F14)

The loop stands back during backoff, described under health loop above. What it does when failures keep coming is now F16.

#### 5.2.16 Interrupted updates (F15)

An update writes an intent marker before it stops the old worker and removes it once commit or rollback is decided, on every exit path. A supervisor that starts and finds the marker resets the lifecycle (under a bootstrap: stops the daemon, so the next spawn cannot attach to unvalidated code), restores the safe snapshot, removes the marker and warns, then starts normally. Replacing a directory worker becomes atomic: copy into a temporary sibling, rename the old one aside, rename the new one in, delete the old one. Like a pilot's checklist left open on the seat: whoever sits down next sees the job was not finished and starts from the last known good state.

#### 5.2.17 The recovery ladder (F16)

The owner's rule: never assume a person is there to step in. A crash-looping service used to be marked degraded and stopped until someone restarted it by hand; if nobody came, it stayed down. Now every failure goes up a ladder that was decided in advance, the way a climber's protection is placed before the hard move, not during the fall.

First the failure is classified from what can be observed: exit code 126 or 127 (the command is not there or not runnable), a failure shortly after a deliberate change (an update, a new launch record), a quick death, a live process failing health checks, or a death after a long run. Then the host picks the next rung, and never repeats a rung once it has used it up:

1. Restart, with backoff, up to three times.
2. Roll back to the last checkpoint: the safe snapshot for a supervised worker, the previous launch record for a fleet service.
3. Older checkpoints, newest first, up to three.
4. Clean restart: clear the configured scratch paths or run the configured clean command, then a fresh start.
5. Quarantine: stop respawning, but try again on a long interval (10 minutes by default) with the last known good checkpoint, and re-arm on its own when a trial stays healthy or a deliberate change arrives.

A missing command, or a failure that began right after a change, starts at rollback, because restarting the same broken thing is the head-against-the-wall move. Rungs the host cannot do (no checkpoint, nothing to clean) are skipped and recorded. An incarnation that runs healthy for five minutes drops the ladder back to the bottom. Every step writes an event line to `events.jsonl`, logs a warning and, if the service names an `on_degraded` command, runs it with the event as JSON, so a person or an agent who is watching can act. Nothing waits for them.

A bootstrap with nothing above it gets the same idea in small: after ten quick deaths in a row (or three "command not found" exits) its backoff stretches from 30 seconds to the reprobe interval, so it stops burning CPU on a hopeless loop but still notices when the problem is fixed.

To make the counting honest, the bootstrap now records why each daemon died: `died` or `commanded`. Only `died` counts, so an operator's restart is never mistaken for a crash.

#### 5.2.18 Missing settings never block (F17)

A setting that is missing, unset or unusable never stops anything. The code picks the sensible default from context, logs one warning naming the setting and the value it chose, and carries on. Hard errors remain only where carrying on would cause damage: running two copies of one service, acting on the wrong incarnation, taking over a live owner's process, silently dropping a command the caller thinks was sent, or breaking a declared contract. The spec lists the sites converted, for example the bootstrap's FIFO and state paths (now defaulting to a private run directory) and the pipe transport under a bootstrap (now switching to a Unix socket instead of refusing).

## 6. Workstream W: worker side

### 6.1 Endpoints

`endpoint_from_env` is a small factory: read the transport name (default `rest`), return the matching endpoint, or raise an error that lists what is accepted. REST and the HTTP adapter get an HTTP endpoint (the adapter variant takes host and port from the backend URL if set); socket names get a socket endpoint, on a Unix socket when a path is given, else on TCP using the given host (default localhost) and port, and an error when neither is given (amended by F17: a default Unix socket and a warning; an unknown transport name likewise falls back to `rest`, and a missing heartbeat path to a default file); file gets a heartbeat writer; pipe names get a stdio endpoint; CLI names get an endpoint that does nothing.

All request-carrying endpoints answer three kinds of request identically, like branch offices with one rulebook:
- **health**: call the health function, reply with action, status (one of the four health values) and message; over HTTP, 200 only when healthy, else 503;
- **shutdown**: reply "shutting down" first, then trigger shutdown, so the caller is not left hanging;
- **message**: pass action and payload to the registered handler and wrap the result; a handler error or a missing handler becomes an error reply. Malformed JSON gets an `invalid_json` error and the connection keeps going. HTTP replies 200 for any valid reply, 400 for bad bodies, 404 for unknown paths.

Per endpoint: the HTTP one uses a threading server whose threads die with the process, logging through the module logger rather than printing a line per request. The socket one deletes a stale socket file before binding (in TCP mode it allows quick address reuse instead) and handles each connection on its own thread. The file one writes the heartbeat atomically on a timer thread, and once synchronously at start so the very first check can pass. The pipe one does a neat trick: it keeps a private copy of the real stdout for the protocol and points ordinary stdout at stderr, so a stray `print` cannot corrupt the protocol stream; end of input means the supervisor hung up, so it shuts down.

### 6.2 `WorkerApp`

The decorator API stays (`health_check`, `run`, `shutdown`) and gains `on_message` and a `stopping` event. A single normalizing function turns whatever your health function returns into a proper result: a result passes through; True or None is healthy; False is unhealthy; a dict is healthy if its `status` is `ok` or `healthy`; an exception is unhealthy. With no health function, the app reports healthy ("ok"). Once shutdown begins, every health answer is unhealthy ("stopping"), whatever your health function would say, so a supervisor never routes work to a worker on its way out.

Start-up: install signal handlers, start the endpoint, refuse to run without a `run` function, then run it. Normal return exits 0; an ordinary unhandled exception is logged and exits 1; both stop the endpoint and run your shutdown function once. The exits Python uses for "please stop" (`SystemExit`, and Ctrl-C's `KeyboardInterrupt`) are not treated as errors: the endpoint is still stopped, and the exit goes through with its own code.

Every shutdown takes one path. The signal handler sets `stopping`, runs your shutdown function once (logging its errors), stops the endpoint, and raises `SystemExit(0)` in the main thread, which unwinds the run function. A remote shutdown request sends SIGTERM to the worker's own pid, so it takes the same road. A cooperative run loop can just watch `app.stopping`. This fixes the two headline bugs: the worker that never answered health checks, and the worker that ignored SIGTERM. Because `SystemExit` is not caught as an error, that SIGTERM shutdown exits 0.

### 6.3 Graceful-shutdown helper timeout

`install_graceful_shutdown` keeps its behavior, and with a timeout it arms a background timer when the signal arrives: if the handler has not finished in time, the process exits hard with code 1. This implements the forced termination the docs already promised.

## 7. Workstream S: supervisor and lifecycle

Besides the numbered rules, this stream carries its side of two amendments (F15 and F10):

- **Interrupted-update marker, supervisor side.** `update` writes and removes the intent marker, and `start` checks for it and restores the safe version, as described in the amendments; the lifecycle plug gains a `reset` step for that (it does nothing for direct workers).
- **Superseded incarnations, supervisor side.** The monitor loop's reaction to the proxy's `superseded` flag (log, no crash, no rollback, `spawn` to attach) is made in this stream, against the proxy's promised attribute.

### 7.1 Operation lock

`start`, `update`, `stop` and `reconfigure` each hold one re-entrant lock for their whole run, so two threads calling `update` at once queue up rather than interleave. The existing state lock still guards fields; always take the operation lock first to avoid deadlock. The monitor never takes it. The state lock is held only to read or write fields, never across a lifecycle call or a transport hook, because under a bootstrap a `spawn` can block for seconds.

### 7.2 Every update result has a health result

Four outcomes: commit, rollback, rollback failed but cold restart worked, rollback failed. The health field is always a real result (in the last two, the failed rollback check), and the state field is the supervisor's actual state.

### 7.3 `update` needs a worker path

Without one there is nothing to swap, and today it would quietly restart the same command and report a misleading result; now it raises before touching anything. (Amended by F17: it first derives the path from the worker command, with a warning, and raises only when nothing can be derived.)

### 7.4 `start(wait_healthy=True)`

Optionally wait for the first worker to be healthy; if not, stop it, reset to `cold`, and raise with the health message. Default unchanged.

### 7.5 Pipes for pipe transports

When the transport name is a pipe name, spawn with stdin and stdout as pipes. Previously the pipe transport had nothing to talk to.

### 7.6 Idempotent kill

Killing an already-dead worker returns True instead of tripping a contract check.

### 7.7 State names follow the code

cold, running, updated, rolling_back, degraded, unrecoverable. The docs change. (F16 supersedes `unrecoverable`: the terminal state is now `quarantined`, which reprobes and re-arms by itself.)

### 7.8 No orphan after stop

`stop` joins the monitor and then checks again for a worker the monitor started during the join, killing it.

### 7.9 Own process group for direct workers

A directly supervised worker starts in a new session, and a kill signals its whole group: SIGTERM, wait, SIGKILL, treating "no such process" as already gone. Helpers a worker forks die with it on every hotswap, just as under a bootstrap. Executor decision, flagged.

### 7.10 Log handle hygiene

When logging to a file, `spawn` closes its own copy of the log handle right after starting the worker, so a long-lived supervisor does not run out of file descriptors over many hotswaps.

### 7.11 Tolerant health parsing

The file, socket and pipe transports accept both `ok` and `healthy`. The REST transport treats an HTTP error reply (like 503) as an answer, not a lost connection: it reads the JSON body, maps its status (unknown values count as unhealthy), keeps the message, and stays marked connected, because the worker did answer.

## 8. Workstream D: daemon wrapper and adapters

### 8.1 Default lifecycle

A wrapper now starts the daemon it wraps unless told it is attaching to an external one (`manage_daemon=False`). Before, without an explicit lifecycle, it started nothing.

### 8.2 Backend health drives state

A monitor checks backend health every 5 s; three failures in a row make it `degraded`, the first success makes it `running`. Daemon death handling still wins, and `unrecoverable` is never left automatically. (Superseded by F16: a daemon death climbs the recovery ladder, ending in `quarantined`, which a stable reprobe trial leaves automatically.) Status gains the failure count. This was decided by the executor with the owner away and is flagged for review.

### 8.3 HTTP adapter server

A threading server, and a handler class created per adapter instance. Before, two HTTP frontends in one process shared a class attribute and answered for each other, like two shops sharing one phone line.

### 8.4 Frontend health

A frontend without a backend URL reports its own liveness, not someone else's.

### 8.5 Direction coercion

Adapters accept the enum or its string (`"frontend"`, ...); anything else is an error. (Superseded by F17: anything else warns and uses the adapter's default direction.)

### 8.6 CLI adapter is backend only

The placeholder frontend path is removed; asking for it is an error. Executor decision, flagged. (Superseded by F17: asking for it warns and uses backend.)

### 8.7 Pipe adapter

Defaults to backend (executor decision, flagged). As a frontend it reads JSON-line requests from an input stream on a thread and writes replies. The wrapper hands the daemon process to the pipe backend after spawning and after each restart, so it has pipes to talk through.

### 8.8 Admission limit

Each frontend gets an in-flight counter sized by the queue size given when the frontend is registered (default 100). A request beyond capacity is turned away at once with a `queue_overflow` error and counted. Think of a club with a capacity sign: when it is full, the bouncer says no at the door; nobody already inside gets thrown out, because a request already being served cannot be evicted. That is why the docs say "rejects at capacity", not "evicts the oldest".

## 9. Workstream C: contracts and capabilities

### 9.1 Several methods per operation

A worker class may mark more than one method for the same operation; all are kept, in definition order, base class first, with an override replacing its parent in place. The operation counts as verified only if all pass.

### 9.2 Scanner coverage

The capability scanner sees `async def` methods too, and recognizes `serialize`/`deserialize` as state serialization.

### 9.3 Undeclared stays UNKNOWN

"Unknown" honestly means "not checked"; an operation the worker never declared and the verifier never tested is exactly that. The docs that said "not supported" change. Executor decision, flagged.

### 9.4 Docs follow code

for several smaller items (missing health or hotswap gives UNKNOWN, the downgrade engine's real method and failure names, crash loop at greater-or-equal to threshold, predicates are callables, the real report fields).

## 10. Workstream X: examples, end-to-end proof, docs

### 10.1 Examples

Every example becomes a test. Long-running worker examples are started with an explicit transport, must pass a real health check within 10 s, and must exit 0 within 5 s of SIGTERM. Self-contained demos must exit 0 within 60 s with nothing left running; the hotswap demo must show one commit and one rollback. A self-restart example is added. Examples use only real API, so the docs cannot drift from them unnoticed.

### 10.2 Documentation reconciliation

One task, run last, rewrites every stale statement the recon found across the repo's docs so they describe the finished code. Code blocks in the README and API docs marked `# doctest: run` are extracted and executed by a test; other blocks say they are illustrative. The old docs backup gets a one-line "not maintained" header.

## 11. Workstream X (cont.): packaging and release

Version 0.3.0. A `hearthphoenix` console script and a `__main__` module. A `dev` extra with pytest and friends plus `build`. Pytest gets a 300 s timeout per test. The sdist lists exactly what to include, so it never trips over dangling symlinks in the owner's records folder. `pisces` is not an extra (it is not on PyPI); the docs explain using it from a checkout. A slow test builds wheel and sdist, installs into a clean virtualenv, runs both entry points' `--help`, and imports every exported name; if the network blocks building, it skips with that reason and the executor runs the same check without isolation. Another test checks the new public names are exported.

## 12. Testing strategy and verification gates

Four layers of proof, from each task's own tests up to a second agent re-running everything.

### 12.1 Per task

Each task ships its own tests; anything that spawns processes goes under the integration folder; every normative rule gets at least one direct test.

### 12.2 Leak guard

At session start, a random marker goes into the environment, which every child inherits, even ones that start new sessions. At session end, the guard reads every process's initial environment from `/proc` and treats any match (other than pytest itself) as a leak: it kills it (its group if it leads one) and fails the run, listing the culprits. Like stamping every guest's hand at the door and checking at closing time that no stamped hand is still inside. On non-Linux it does nothing.

### 12.3 Whole-suite gates

Three green full runs in a row (to flush out flaky tests) plus one with `pisces` available; all examples and the packaging check; and the hotswap commit-and-rollback proven over each of the five transports. In that matrix test, each worker version is a small `WorkerApp` script whose health function reports its own health (versions 1 and 2 healthy, version 3 unhealthy). The CLI transport needs a trick because its health command runs in the supervisor and cannot ask the worker: each worker version writes `ok` or `bad` to a file named by an environment variable at start-up, and the health command reads that file and exits 0 only on `ok`. The same test checks nothing is left running per transport.

### 12.4 Independent verification

A second agent re-runs each task's tests and reviews its diff; disagreements go back to the author rather than being patched by the reviewer. For the risky parts (bootstrap, adoption, endpoints, wrapper admission and health), an adversarial tester writes extra tests from the contract alone, without reading the code. A final whole-diff review precedes the pull request, and the final report labels what was independently checked versus self-graded.

## 13. Semantic conventions

Everything the fleet design fixed, plus: replies are one JSON object per line, UTF-8. Health vocabulary on the wire is the four status values, except the heartbeat file, which says `ok`; parent-side parsers accept both. Durations are float seconds; deadlines use the monotonic clock (immune to wall-clock jumps); saved timestamps are epoch floats. Graceful stop is SIGTERM, then SIGKILL after the grace period; a requested shutdown exits 0. Bad arguments raise `ValueError`, bootstrap and fleet failures raise `BootstrapError`, contract violations raise `ContractViolationError`, and every message names the offending value. Tests never assume port 9876 is free. Where the supervisor must know the port in advance (REST and the HTTP adapter), tests ask a shared helper for a free port: it binds a probe socket to port 0, reads the port it got, and closes it, accepting the small chance that something grabs it in between. Where an API can bind port 0 itself and report the port (adapter frontends), tests use 0. From the fleet design: the env prefix is `HEARTH_PHOENIX_` (no TH), run directories are 0700, generation is per service and only rises, CAS compares for equality, group is a label only, and `daemon_alive` is always identity-checked so a recycled pid never counts as alive.

## 14. Scope

In: everything above. Out: the fleet design's own out-of-scope list (no supervisor rewrite, no parallel shutdown within a tier, no log rotation, and others), CI configuration (it would spend the owner's CI minutes), adding a LICENSE file (legal text is the owner's call), touching the owner's agent records folder, updating the plugin repo's copy of this package (separate repository; the report will say it is stale), and Windows or macOS work.

## 15. Implementation phases and DAG

Phase 1 builds the test infrastructure. Phase 2 runs the worker, supervisor, wrapper and contracts streams and the first two fleet waves in parallel, then fleet waves 3 and 4; adoption waits for the lifecycle changes, and the wrapper's pipe binding waits for pipe spawning. Phase 3 is the transport matrix, the examples and packaging. Phase 4 is the docs.

### 15.1 File ownership by workstream

File ownership is listed per stream so that no two tasks in one wave edit the same file; the package's `__init__.py` has one owner per wave and the packaging task does the final export pass.

## 16. Decision log for audited items

Every recon item maps to exactly one decision. The pattern is the mission's rule: fix the code when it breaks a sensible intent, fix the docs when the code is the better design. Code changes: backoff, `spawn` semantics, working directory, operation lock, idempotent kill, multi-method contracts, scanner coverage, default wrapper lifecycle, backend-driven health, threading HTTP servers, admission limits, adapter directions, pipe spawning and binding, worker endpoints, SIGTERM handling, the optional forced-exit timeout, MCP defaults, task hygiene. Docs changes: state names, UNKNOWN for missing capabilities, the downgrade engine's real names, crash-loop threshold, health statuses, snapshot naming, which transport `wrap_worker` uses, env var names, and the distinction between transports (clients) and endpoints (servers). The four bugs the 2026-12-22 verification added (the discarded transport, the missing health result, the wrapper that never started its daemon, and the frontend reporting someone else's health) each get their own fix.

**Provenance.** The recon was written 2026-12-01 and re-checked against the code on 2026-12-22, which confirmed most items and found the four new bugs. Seven decisions were made by the executor while the owner was away and are flagged for the owner's review: keeping UNKNOWN for undeclared operations, letting backend health drive wrapper state, making the pipe and CLI adapters default to backend, keeping the bootstrap alive on `stop` with a separate `exit`, having the health loop stop a crash-looping auto service, the interrupted-update marker with restore on start, and starting direct workers in their own process group. The cold-read findings each map to one of the amendments or supervisor, endpoint, admission, testing or convention changes.

## 17. Open questions

All decisions needed to start building are made; the first test run will raise new questions, as it always does. The seven executor decisions above await the owner's review. The gaps the first cold read found are resolved in the spec.
