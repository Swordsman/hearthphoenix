# Fable Session Handoff — 2026-07-20

> Historical handoff, not maintained. Items marked done here predate the 2026-12-22 completion
> cycle; for the current state see AGENTS.md (Status) and readme-docs/. For example,
> `hearthphoenix/bootstrap.py` is no longer 195 lines and its FIFO protocol has changed.

**Branch:** `claude/repo-assessment-fable-zdyqxt` (pushed). Unit suite green:
212 passed (integration/slow not run this session — run
`python -m pytest tests/` fully before merging).

## Completed this session

**Bootstrap subreaper implemented** per `design/bootstrap-subreaper-design.md`
(now marked Implemented):

- `hearthphoenix/bootstrap.py` (195 lines): `PR_SET_CHILD_SUBREAPER` via
  ctypes prctl; FIFO control channel (newline JSON: `restart`, `stop`,
  `spawn`); signal-safe SIGCHLD via self-pipe; auto-respawn on daemon crash;
  SIGTERM → graceful wait → SIGKILL restart; atomic JSON state file.
- CLI: `python -m hearthphoenix.bootstrap --fifo F --state S -- CMD...`
- `tests/test_bootstrap.py`: 6 tests (subreaper flag, start, restart cycle,
  crash-respawn, clean stop, spawn+reap).

## Remaining work, in priority order

1. **Wire bootstrap into Supervisor/fleet layer** — PARTIALLY DONE.
   `hearthphoenix/bootstrap_handle.py` now provides the supervisor-side
   client: `BootstrapHandle.launch()/attach()`, `restart()` (returns new
   daemon pid), `stop()`, `spawn()`, `daemon_alive()`, `wait_for_daemon()`.
   Exported from the package root; 8 tests in
   tests/test_bootstrap_handle.py.
   `hearthphoenix/fleet.py` (FleetManager) now provides the fleet layer:
   launch/get/restart/stop/stop_all per service, run-dir discovery,
   status_all with reaped-child reporting. 6 tests in tests/test_fleet.py.
   Remaining for this item:
   - Supervisor itself still owns workers as direct Popen children
     throughout (_monitor_loop, lifecycle.spawn). Rewiring Supervisor to
     optionally sit behind a bootstrap is a real refactor — assess whether
     it is even wanted, or whether FleetManager+BootstrapHandle is the
     intended surface and Supervisor stays as-is for directly-owned
     workers. Health-check-driven restart via bootstrap can be composed
     externally today: run a health check loop and call fleet.restart().
   - `hearthphoenix bootstrap <service>` / fleet CLI entry point.
   - Health checks still target the daemon (existing transports); on
     unhealthy, send `{"cmd": "restart"}` to the bootstrap.
   - Report `reaped` child deaths from the state file up to fleet status.
   - PID-reuse detection: DONE — `hearthphoenix/procid.py`
     (start_jiffies identity from /proc/<pid>/stat); bootstrap records
     `daemon_start` in state, `BootstrapHandle.daemon_alive()` verifies it.

2. **Adaptive translation contracts** — STAGE 2 DONE
   (`design/adaptive-translation-contracts-design.md` §5).
   `wrappers/sexpr_transform.py`: transforms as pisces s-exprs, parsed
   once and cached by sha256 content hash, evaluated least-privilege
   (builtin allowlist, shell backend "none", file I/O disabled, step +
   time limits), optional output validator gate, registered on the
   `MessageTranslator.translate()` seam via `register_sexpr_transform`.
   pisces is a lazy OPTIONAL import — core hearthphoenix stays
   zero-dependency; tests skip when pisces is absent. 8 tests in
   tests/test_sexpr_transform.py.
   Stage 3 stdlib DONE: `wrappers/sexpr_stdlib.py` — set_action,
   set_metadata, rename/drop_payload_field, wrap/unwrap_payload as
   parametrized s-expr source generators over a pure-pisces alist
   prelude, plus compose_transforms for chained registration. 8 tests.
   Remaining: per-adapter inbound/outbound I/O contracts using the DbC
   machinery (the validation half of stage 3); lift-http-path-to-action
   and coerce-types stdlib entries when a real protocol pair needs
   them; stage 4 (suggestion engine) LAST.
   Open question 1 (contract predicate language) still open.

3. **MCP transport + herd manager**
   (`design/mcp-transport-and-herd-manager.md`).
   Schema-generation core DONE: `hearthphoenix/mcp_schema.py` —
   generate_tools(worker) walks the public callable interface into MCP
   tool-definition dicts (name/docstring/type hints, get_type_hints so
   `from __future__ import annotations` workers resolve), plus
   schema_fingerprint() to detect interface changes across hotswaps.
   No MCP SDK dependency. 7 tests in tests/test_mcp_schema.py.
   Single-daemon MCP server DONE: `hearthphoenix/mcp_server.py` —
   stdio MCP server (newline-delimited JSON-RPC 2.0, pure stdlib):
   initialize (listChanged capability), tools/list regenerated per
   request from the live worker object (hotswap a new worker onto
   .worker and the next tools/list reflects it), tools/call with worker
   exceptions as isError tool results, private/unknown tool rejection.
   CLI: `python -m hearthphoenix.mcp_server MODULE:CLASS`. 10 tests.
   Herd manager MVP VERIFIED: test_herd_manager_mvp proves
   McpWorkerServer(FleetManager(root)) end-to-end — launch/status/
   restart/stop of real bootstrap subreapers via MCP tools/call.
   swap_worker(new_worker) DONE: hotswap seam on McpWorkerServer that
   emits notifications/tools/list_changed only when the fingerprint
   actually changed. Remaining polish: status-filter convenience
   methods (status-running/-error etc.) if wanted; ordered shutdown
   respecting group priorities; call swap_worker from the
   Supervisor.update() hotswap path once a worker runs under an MCP
   transport in production.

4. **Housekeeping:** PLAN.md phases 1-3 largely exist in code; reconcile
   PLAN.md / PHASE2_CHECKLIST.md against reality (checklist's contract
   system items appear implemented — verify against tests/test_contracts.py
   and test_guarantees.py, then mark).

## Cross-repo context (stated by Joe, 2026-07-20)

Pisces/PiscesDB aim to be a self-rewriting agent harness. HearthPhoenix is
the process substrate that makes self-rewriting survivable: the bootstrap
subreaper lets a supervised runtime (e.g. a piscesdb eval-loop daemon)
request its own restart without orphaning its process tree. When wiring
item 1, keep the piscesdb daemon as the canonical first consumer.
