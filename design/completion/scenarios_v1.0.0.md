# HearthPhoenix Completion Cycle: Scenarios (v1.0.0)

Status: non-normative. Validates `mission_v1.0.0.md` and `spec_v1.0.0.md`; introduces no mechanism. Citations: "§N.N" is the completion spec, "fleet §N.N" is `design/fleet-integration-cycle-design.md`. Where a trace could not be completed from the documents alone, the gap is marked **GAP** and recorded in `_cold_read_findings.md` with the finding number.

## 1. Common case: hotswap a WorkerApp worker over REST, commit then rollback

**Situation.** You have `svc.py`, a worker written with `WorkerApp`, and you want to ship a new version without dropping the service. A Supervisor runs it as a direct child over REST on port 18231.

**Trace.**
1. You build `Supervisor(RestTransport(port=18231), SnapshotManager(snapdir), WorkerLifecycle(), worker_cmd=[python, "svc.py"], worker_path="svc.py")` and call `start(wait_healthy=True)` (§7 S4).
2. `start()` takes the operation lock (§7 S1). No safe snapshot exists, so it snapshots `svc.py` as `svc.py.<YYYYMMDD-HHMMSS>` and points the `safe` symlink at it (§3).
3. `RestTransport.configure()` returns `HEARTH_PHOENIX_TRANSPORT=rest`, `HEARTH_PHOENIX_REST_PORT=18231`. `WorkerLifecycle.spawn` merges these over the parent environment and starts the worker; the transport is not a pipe, so stdio follows `log_mode` (§7 S5).
4. Inside the worker, `WorkerApp.start()` installs SIGTERM/SIGINT handlers, calls `endpoint_from_env()`, which reads `rest` and returns an `HttpEndpoint` on `127.0.0.1:18231` (§6.1), starts it on a daemon thread, then calls your `@run` function (§6.2 steps 1 to 4).
5. Back in the supervisor, `await_healthy` polls `RestTransport.health_check`: `GET /health` hits the endpoint, which calls your `@health_check` (normalized per §6.2), replies `{"action":"health","status":"healthy","message":...}` with HTTP 200 (§6.1). `start()` returns; the monitor thread runs.
6. **Commit.** You call `update("svc_v2.py")`. `update()` takes the operation lock, checks `worker_path` is set (§7 S3), validates the source, snapshots the current file, and stops the old worker through `lifecycle.kill`. The kill sends SIGTERM; the worker's handler sets `stopping`, runs your `@shutdown` once, stops the endpoint, and raises `SystemExit(0)` (§6.2). The new file is copied into place (temp file then `os.replace`), the new worker spawned, health polled, HTTP 200 returned. The supervisor snapshots `svc.py` as post-update, promotes it to `safe`, resets the crash detector, and returns `{"success": True, "action": "commit", "state": "running", "health": HealthResult(HEALTHY,...)}` (§7 S2).
7. **Rollback.** You call `update("svc_bad.py")`, whose health function returns `False`. The swap happens as above; each health poll gets HTTP 503 with `"status":"unhealthy"` (§6.1). After five tries `await_healthy` returns UNHEALTHY. The supervisor kills the bad worker, enters `rolling_back`, restores the `safe` snapshot (the v2 committed in step 6) over `svc.py`, spawns it, re-checks health (HTTP 200), and returns `{"success": False, "action": "rollback", "state": "running", "health": <the failed UNHEALTHY result>}`.
8. `stop()` kills the worker, joins the monitor, re-checks `_proc` for a worker spawned during the join (§7 S8). The leak guard finds no process carrying this session's marker (§12.2).

**Exercises.** §3 (REST wire protocol), §6.1, §6.2, §7 S1 to S4, S8, §12.2, §12.3 gate 3.
**Why alternatives fail.** A plain restart loop has no notion of "the last version that passed"; it would keep restarting `svc_bad.py`. Today's code (recon N-A, R37) never answers `/health`, so step 6 itself rolls back.

## 2. Failure case: the supervisor dies while its worker runs under BootstrapLifecycle; adoption

**Situation.** The supervisor from scenario 1 is now deployed so it can itself be restarted: it runs as an auto-mode fleet service, and its worker runs under a hold-mode bootstrap in `/srv/hp/svc-worker`. The supervisor process is OOM-killed.

**Trace.**
1. Initial start: `Supervisor(..., lifecycle=BootstrapLifecycle("/srv/hp/svc-worker"))`. `BootstrapLifecycle.spawn` first rejects pipe transports (§5.2 F9), then claims `owner.lock` with the supervisor's procid (pid plus start jiffies) (fleet §2.3). No bootstrap is alive, so it kills any orphaned group recorded in a stale `state.json`, then launches a hold-mode bootstrap. The bootstrap puts the daemon in its own process group, records `pgid`, `generation` (continuing from any prior state, else 1), and injects `HEARTH_PHOENIX_BOOTSTRAP_FIFO`/`_STATE` (fleet §3.1, §4.1, §6). `spawn` waits for the daemon (`wait_for_daemon`, 10 s) and returns a `BootstrapProcessProxy` pinned at that generation (fleet §4.3).
2. The supervisor's monitor ticks once a second, calling `proxy.poll()`, which reads `state.json` and procid-checks the daemon.
3. The supervisor dies. Nothing signals the worker: its parent is the bootstrap, not the supervisor. The worker keeps serving (death matrix row 2, fleet §2).
4. The supervisor's own auto-mode bootstrap reaps it and respawns it (with backoff only if it died within 10 s of its spawn, §5.2 F1).
5. The new supervisor calls `start()`; a safe snapshot already exists, so it takes none. `BootstrapLifecycle.spawn` reads `owner.lock`: the recorded procid is dead, so the lock is stale and claimable (reconcile-on-connect). The bootstrap is alive, the daemon is `running`, its procid matches: the **attach** path. No process is spawned; the proxy is pinned at the current generation.
6. The worker pid before and after is identical (fleet §5 test 2: zero downtime).

**GAP.** Whether step 5 compares the desired transport environment against the bootstrap's recorded launch environment, and on what keys, is not settled; if it hashes the whole parent environment, attach turns into stop-and-relaunch and the zero-downtime promise breaks (finding 7). If the old supervisor died in the middle of `update()`, the new one can adopt a stopped bootstrap and run unvalidated code (finding 2; see scenario 10).

**Exercises.** fleet §2.2, §2.3 (adoption, owner lock), death matrix rows 2 and 3, fleet §3.1, §4.3, §6 (generation continuity), §5.2 F1, F9.
**Why alternatives fail.** With the worker as a direct child, the supervisor's death orphans or kills it; a fresh supervisor would start a second copy (port clash) or restart it (downtime).

## 3. Novel case: a daemon whose exec fails; auto-respawn backoff

**Situation.** You launch `fleet launch reports -- /opt/reports/bin/run` but the path is a typo. The bootstrap is in auto mode.

**Trace.**
1. The bootstrap forks; the child's `execvp` fails and exits 127 at once. The bootstrap reaps it, measuring lifetime with `time.monotonic()` from spawn to reap: well under 10.0 s, so it is a quick death, `k = 1` (§5.2 F1).
2. Before scheduling anything it group-kills the dead daemon's process group (fleet §3.1), then writes `"status": "backoff"`, `"respawn_at": now + 0.5` (delay `min(0.5 * 2**0, 30)`).
3. The bootstrap's `select` timeout becomes the time until `respawn_at`; it keeps reading the FIFO and handling signals during the wait (never `sleep`).
4. At `respawn_at` it spawns again (generation +1); the child fails again; `k = 2`, delay 1.0 s; then 2, 4, 8, 16, 30, 30, ... seconds.
5. `fleet status reports` maps `backoff` to `error` (§5.2 F1, fleet §6).
6. You fix the command and send `spawn` with `"argv": ["/opt/reports/bin/run-reports"]` (§5.2 F2). `spawn` during backoff cancels the wait and spawns immediately; the new argv is stored in state as `"argv"` and used for every later respawn. The daemon lives past 10 s; when it next dies, `k` resets.

**GAP.** The delay for a death after a long-lived run is not pinned (finding 5); whether `spawn` with an argv replaces the stored argv when the daemon is already running is unstated (finding 9). Resurrection after bootstrap death uses `meta.json` `daemon_cmd`, so the fixed argv is lost then (documented in F2; the operator must relaunch).

**Exercises.** §5.2 F1, F2, F6 (any malformed line during the wait is discarded), fleet §3.1, §4.1 matrix, fleet §6 status model.
**Why alternatives fail.** Today's bootstrap (R2) respawns in a tight loop, pinning a CPU and filling `bootstrap.log`.

## 4. Load case: a burst against a wrapper frontend hits the admission limit

**Situation.** A `DaemonWrapper` fronts a slow backend daemon (2 s per request) with an HTTP frontend registered with `queue_size=100`. A client fires 250 concurrent requests.

**Trace.**
1. The wrapper was built with `manage_daemon=True` and no lifecycle, so it created a `WorkerLifecycle()` and spawned the daemon (§8 D1). The backend adapter got `set_process` if it had one (§8 D7).
2. The HTTP frontend runs a `ThreadingHTTPServer` with a handler class made for this adapter instance (§8 D3), so each of the 250 connections gets a thread.
3. Each request passes through the admission counter the `InterfaceRegistry` wrapped around this frontend's handler (§8 D8). Requests 1 to 100 increment the in-flight count and go to the translation engine and backend.
4. Requests 101 to 250 arrive while 100 are in flight. Each is rejected at once with `Message(action="error", payload={"reason":"queue_overflow"}, metadata={"source": name, "error_code": "QUEUE_OVERFLOW"})`; `overflow_count(name)` reaches 150. Memory stays flat.
5. As requests complete, the count drops and new arrivals are admitted again.
6. Meanwhile the wrapper's monitor evaluates `backend.health_check(timeout=2.0)` every 5 s. If the slow backend times out three times in a row, state becomes `degraded`; the first healthy result returns it to `running` (§8 D2).

**Exercises.** §8 D1, D2, D3, D7, D8.
**Why alternatives fail.** Today's `BoundedQueue` is not on the synchronous path (R29) and the single-threaded server (R27) serializes everything; an unbounded thread-per-request server without admission grows until memory runs out.

## 5. Self-modification case: a daemon restarts itself with `expect_generation`

**Situation.** A piscesdb-shaped daemon under an auto-mode bootstrap reloads its own code when a marker file appears.

**Trace.**
1. On startup the daemon reads `HEARTH_PHOENIX_BOOTSTRAP_STATE`, retrying briefly until `state.daemon.pid == os.getpid()`, then records its generation, say 7 (fleet §4.8 startup race guard).
2. The marker file appears (stdin is `/dev/null` under the bootstrap, so a file is the trigger).
3. The daemon writes one line, under 4096 bytes, to `HEARTH_PHOENIX_BOOTSTRAP_FIFO`: `{"cmd":"restart","expect_generation":7}` (fleet §3.2, §3.4).
4. The bootstrap reads it; current generation is 7, so the guard matches. State is `running`, so the command cycles: group-kill (SIGTERM to the group, grace, SIGKILL), then spawn generation 8 (fleet §4.1 matrix). `restarts == generation - 1` stays true; the old pid is in `reaped`.
5. Had the line been delayed until after something else already restarted the daemon (generation 8), the guard would mismatch and the bootstrap would log and ignore it: no double restart.

**GAP.** Whether this commanded death counts as a quick death for backoff purposes (it happened within 10 s if the marker appeared early) is unstated (finding 6).

**Exercises.** fleet §3.2, §3.4, §4.1 (env injection, matrix), §4.8, §6 FIFO protocol; §10.1 (`examples/self_restart_daemon.py`); §5.2 F4 (its test depends on the respawn task).
**Why alternatives fail.** Without generations, "restart me" can arrive after a restart already happened and kill the fresh successor.

## 6. Nobody anticipated: the fleet health loop races auto-respawn backoff

**Situation.** Service `ingest` (auto mode, `{"type":"pid"}` probe, watched by `hearthphoenix fleet watch`) starts crashing within seconds of every start because its database is down.

**Trace through the documents.**
1. Each crash puts the bootstrap into backoff with growing delays (§5.2 F1); every respawn bumps the generation.
2. The health loop ticks every 10 s. Every observed generation change starts a 30 s grace period and resets the consecutive-failure counter (fleet §4.5), so while backoff delays are below 30 s the loop never reaches its threshold of 3.
3. Once delays reach 30 s, grace can expire while the daemon is dead and in backoff. Three failed pid probes trigger a CAS-guarded `restart`. `restart` during backoff spawns immediately and cancels the backoff (§5.2 F1). The loop has just defeated the backoff.
4. The loop's crash-loop detector counts its own restarts; three within 600 s marks `ingest` degraded. But the next backoff respawn changes the generation, and "any observed generation change while degraded re-arms the service" (fleet §4.5). Degraded clears itself.

**Outcome.** The documents do not define a stable end state: degraded is effectively unreachable for a service that crashes on its own, and the loop and the backoff interfere. **GAP**, finding 4. The trace is still useful: it shows the seam where the fleet spec (written before backoff existed) and amendment F1 meet without a rule.

**Exercises.** §5.2 F1, fleet §4.5 (grace, threshold, crash loop, re-arm), fleet §3.2 (CAS).

## 7. Nobody anticipated (2): SIGTERM reaches the supervisor during `update()`

**Situation.** The supervisor of scenario 2 is itself a fleet service. The operator runs `hearthphoenix fleet restart svc-supervisor` while an `update()` is copying a new worker directory into place.

**Trace.**
1. The supervisor's auto-mode bootstrap group-kills it (SIGTERM, grace, SIGKILL; fleet §3.1). The completion spec gives the Supervisor no signal handling, so the process dies wherever it is.
2. Worker side: if `update()` had already called `lifecycle.kill`, the proxy sent a CAS-guarded FIFO `stop`, so the worker bootstrap shows `stopped` (fleet §4.3 make-it-stop). If the worker path is a directory, `update()` replaces it with `rmtree` then `copytree` (observed in `supervisor.py`), so the tree on disk may be half new.
3. The new supervisor starts, claims the stale `owner.lock`, finds bootstrap alive and daemon `stopped`, sends FIFO `spawn`, and returns a proxy. The worker now runs the half-copied or unvalidated new code, with no health gate and `safe` still pointing at the old version.

**Outcome.** The mission invariant "a supervised update either commits a healthy new version or leaves the safe version running" is not upheld by any mechanism here. **GAP**, findings 2 and 3.

**Exercises.** fleet §2.3 (stopped row), fleet §4.3, death matrix row 3, §7 S1.

## 8. Pipe transport, direct and refused under a bootstrap

**Situation.** A worker that speaks JSON lines on stdio, supervised over the pipe transport.

**Trace.**
1. `PipeTransport.configure()` gives `HEARTH_PHOENIX_TRANSPORT=pipe`. `WorkerLifecycle.spawn` sees `pipe` and passes `stdin=PIPE, stdout=PIPE` in bytes mode (§7 S5); the supervisor binds the process to the transport with `set_process`.
2. In the worker, `PipeEndpoint.start()` duplicates fd 1 for the protocol and points fd 1 and `sys.stdout` at fd 2 so stray `print` calls go to stderr (§6.1).
3. Health: the supervisor writes `{"action":"health"}\n`; the endpoint replies with one line `{"action":"health","status":"healthy","message":"ok"}` on the duplicated descriptor (§6.1, §13 wire formats). Parent-side parsing accepts `healthy` (and `ok`) (§13).
4. Stop: the supervisor closes the pipe; EOF on stdin calls `request_shutdown()`, which sends SIGTERM to the worker itself, taking the one shutdown path (§6.2).
5. Under a bootstrap: `Supervisor(PipeTransport(), ..., lifecycle=BootstrapLifecycle(d)).start()` raises `ValueError("pipe transports cannot run under a bootstrap")` before any process exists, because the bootstrap routes daemon stdio to `bootstrap.log` (§5.2 F9).

**Exercises.** §3, §6.1 `PipeEndpoint`, §6.2, §7 S5, §5.2 F9, §13.

## 9. Fleet ordered shutdown with a supervised worker

**Situation.** A fleet root holds `herd` (priority 100), `watch` (priority 100), `svc-supervisor` (priority 10, auto) and `svc-worker` (priority 0, hold, attached by the supervisor). The host is going down; systemd runs `hearthphoenix fleet shutdown`.

**Trace.**
1. `FleetManager.shutdown(timeout=15.0)` sorts services by ascending priority, then by name within a tier, and stops them one at a time (fleet §4.4). `svc-worker` (priority 0) goes first.
2. The worker bootstrap group-kills the worker and records `stopped`.
3. The supervisor, still alive (priority 10), sees `proxy.poll()` report the worker as exited on its next tick and applies its crash policy: it calls `lifecycle.spawn`, which finds `stopped` and sends FIFO `spawn`. The worker comes back.
4. Then `svc-supervisor` stops; then `herd` and `watch`.

**Outcome.** With priorities chosen this way the worker outlives the shutdown it was meant to be part of. Nothing in the documents tells the operator that a policy owner must stop before what it owns, and the fleet only logs a warning when it commands a hold-mode service (fleet §4.3). **GAP**, finding 21. The emergency `stop_all()` has the same race. In addition, whether `stop` leaves bootstraps alive (fleet matrix) or makes them exit (today's code) decides whether `shutdown` leaves processes behind (finding 1).

**Exercises.** fleet §4.4 (shutdown, stop_all), §6 (priority), §4.3 (fleet command against hold mode), fleet §2 authority chain.

## 10. Per-adapter I/O contracts block a malformed outbound message

**Situation.** A wrapper translates HTTP frontend requests to a socket backend. You require every outbound message to the backend to carry `payload.id`.

**Trace.**
1. `register_io_contract("socket_backend", "outbound", lambda m: "id" in m.get("payload", {}), name="has-id")` (fleet §4.7).
2. A request arrives without `id`. Inside `translate()`, inbound contracts (none) run, then transforms, then outbound contracts in registration order. `has-id` returns False.
3. `translate()` raises the existing `ContractViolationError` naming adapter `socket_backend`, direction `outbound`, predicate `has-id`, and a summary of the message (fleet §4.7, §13 errors). The frontend returns an error to the client; the backend never sees the bad message.
4. With `HEARTH_PHOENIX_CONTRACTS=off` in the environment, the predicate is skipped and the message passes.

**Exercises.** fleet §4.7, §13 (error types), fleet §5 test 10.

## 11. The leak guard catches a stray grandchild

**Situation.** An integration test launches a fleet service whose daemon forks a helper, then the test fails on an assertion before its teardown stops the fleet.

**Trace.**
1. At session start `tests/conftest.py` set `HEARTH_PHOENIX_TEST_RUN=<uuid hex>` in `os.environ` (§12.2). The bootstrap, the daemon and the helper all inherit it, including across `setsid`.
2. The fixture finalizer should call `stop_all` and group-kill recorded pgids (fleet §5); suppose it was skipped by a bug.
3. At session end the guard scans `/proc/*/environ`, skipping the pytest process, and finds three matches. It SIGKILLs the process group of each match that leads one (the daemon leads its own group per fleet §3.1) and the bare pid of the rest, then fails the session listing pids and command lines.
4. The failure turns a silent leak into a red build, enforcing the mission invariant "no test leaves a stray process".

**Exercises.** §12.2, fleet §5 teardown rule, fleet §3.1 (process groups).
