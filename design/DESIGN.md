# HearthPhoenix — Consolidated Design Overview

**Status:** Current (consolidates the design folder as of 2026-06)
**Audience:** Engineers new to the project. Read this first; follow links for depth.

---

## 1. Purpose

HearthPhoenix is a **supervisor/worker harness with pluggable transports and
transactional hotswap**. It lets you update a running Python process without
downtime: the supervisor swaps in a new worker version, health-checks it, and
automatically rolls back to the last-known-good snapshot on failure. It also
**wraps external daemons you cannot modify**, exposing them simultaneously
through HTTP, socket, CLI, and pipe frontends with protocol translation to the
daemon's single native backend protocol.

Core pattern:

- **Supervisor** — immortal parent process; no business logic.
- **Worker** — disposable child subprocess; all business logic.
- **Transport** — pluggable supervisor↔worker channel (REST, Unix socket,
  file heartbeat, pipe, CLI).
- **SnapshotManager** — immutable versioned backups with a `.safe` pointer;
  rollback always works.
- **Contracts** — opt-in runtime guarantees (`GUARANTEED` vs `BEST_EFFORT` vs
  `NOT_SUPPORTED`) per operation.
- **DaemonWrapper** — the wrapping/translation layer for external daemons
  (the `hearthphoenix/wrappers/` subpackage).

Zero runtime dependencies: everything is stdlib (`urllib`, `socket`,
`subprocess`, `json`).

## 2. Architecture

Two sibling subsystems share the same lifecycle/health/snapshot core:

```
Supervisor path (own workers):            Wrapper path (external daemons):
  Supervisor.wrap_worker("./worker.py")     Supervisor.wrap_daemon(cmd, backend=, frontends=)
  Supervisor ── Transport ── Worker         DaemonWrapper
                                              ├── InterfaceRegistry (toggle frontends)
                                              ├── TranslationEngine (route + translate)
                                              │     frontends ──► backend adapter ──► daemon
                                              └── FileHealthMonitor (heartbeat file, advisory)
```

Shared core modules: `lifecycle.py` (spawn/kill/health-check),
`snapshot.py`, `health.py`, `contracts.py`, `guarantees.py`,
`capabilities.py`, `logging_config.py`.

### Wrapping layer (implemented — `hearthphoenix/wrappers/`)

Designed in `interface-translation-design.md` (Draft v2, the authoritative
structural design) and built via `interface-translation-taskdag.md`:

- **Canonical `Message`** dataclass (`action`, `payload`, `metadata`,
  `version`) — every adapter converts to/from `Message`, avoiding N×M
  protocol-pair translation code. Errors are signaled via `action == "error"`
  (there is no `error` field).
- **`InterfaceAdapter` ABC** — bidirectional protocol endpoints
  (FRONTEND / BACKEND / BIDIRECTIONAL) with `send(message, timeout)`.
  Implementations: HTTP, socket, CLI, pipe.
- **`TranslationEngine.route(source_adapter, message)`** — single enforcement
  point for the 1 MB message-size limit; passthrough fast path when frontend
  and backend share a protocol (skips the structural transform, never a
  raw-bytes bypass).
- **`InterfaceRegistry`** — register/enable/disable frontends at runtime.
- **`FileHealthMonitor`** — deliberately *not* an adapter: a heartbeat file is
  one-way observability, not a request channel.
- **Health aggregation policy:** backend health is canonical for the state
  machine; frontend and file-monitor health are advisory only.

## 3. Key Design Decisions and Rationale

| Decision | Rationale |
|----------|-----------|
| Canonical `Message` between all adapters | N+N conversions instead of N×M translation pairs |
| Passthrough = "skip structural transform" | Honest fit with `send(Message) -> Message`; no raw-bytes special path |
| Heartbeat file is a monitor, not an adapter | It cannot carry requests; modeling it as a frontend was incoherent |
| Backend health canonical, frontends advisory | A flaky frontend must not falsely degrade the whole wrapper |
| Backpressure as a contract precondition, not a queue | The synchronous adapter path has no response correlation; an over-capacity adapter rejects via failed precondition (supersedes the §6.5 drop-oldest `BoundedQueue` policy on the sync path) |
| Translation transforms gated by contracts | A Turing-complete transform evaluator on the message path is arbitrary code; a DbC postcondition + timeout rejects bad output |
| Compile-and-cache transforms by content hash | Never re-parse s-exprs per message; FHI-style content addressing |
| Separate `wrap_worker()` / `wrap_daemon()` | Unambiguous return types; `Supervisor.wrap()` deprecated |
| Contracts opt-in, runtime-only | Undeclared workers still work, just at `BEST_EFFORT`/`NOT_SUPPORTED` |
| Zero runtime dependencies | Stdlib-only transports keep the harness embeddable anywhere |

## 4. The Translation Seam (current frontier)

The original v2 design's `MessageTranslator` wire round-trip
(`from_message()` → `to_message()`) was scaffolding that duplicated adapter
serialization and crashed on mismatched pairs. It was removed.
`adaptive-translation-contracts-design.md` **supersedes design §3.3 for the
translation concern only** (the adapter/registry/wrapper structure stands)
and proposes:

1. **I/O contracts (validation):** each adapter declares the `Message` shape
   it accepts/emits via the existing DbC machinery. Contracts validate, never
   transform.
2. **Transforms (adaptation):** `Message → Message` mappings per
   `(src_protocol, backend_protocol)` pair, expressed as **s-expressions
   evaluated by pisces**, drawn from a prebuilt stdlib (rename-field,
   coerce-types, wrap/unwrap-envelope, ...), compiled once and cached by
   content hash, and **contract-gated**: transform output must satisfy the
   backend's inbound contract or it is rejected.

Staged build order (do not build all at once):

1. ✅ Callable seam — `translate()` applies a registered Python callable,
   identity otherwise (in code).
2. pisces eval + content-addressed cache.
3. Transform stdlib + per-adapter I/O contracts + output gating.
4. Suggestion/inference of transform compositions (last; needs the stdlib
   and real mismatches to exist first).

## 5. Current Status per Subsystem

| Subsystem | Status |
|-----------|--------|
| Supervisor / worker / transports / snapshots | ✅ Implemented, tested |
| Contract system (per-operation guarantee matrix, Phase 2) | ✅ Implemented (`contracts.py`, `guarantees.py`, `capabilities.py`); see `PHASE2_CHECKLIST.md`, `dag.json` |
| Wrappers subpackage (adapters, registry, engine, monitor) | ✅ Implemented; 206 unit tests pass |
| Translation seam stage 1 (callable transform registry) | ✅ In code |
| Translation stages 2–4 (pisces transforms, stdlib, contracts, inference) | 📝 Design only |
| MCP transport + herd manager | 📝 Design only |
| `CliAdapter` frontend mode | ❌ `NOT_IMPLEMENTED` placeholder (backend mode works) |
| `HttpAdapter` threading | ⚠️ Uses `HTTPServer`, not `ThreadingHTTPServer` per design — serializes concurrent HTTP requests |
| `tests/integration/test_stress.py::test_stress_rapid_updates` | ❌ Known hang (unbounded worker-restart loop) — needs a focused fix |
| `readme-docs/` API docs | ⚠️ Several documented signatures diverge from code (code is source of truth); itemized in `adaptive-translation-contracts-design.md` §10 |

## 6. Future Direction: MCP Transport + Herd Manager (exploratory)

`mcp-transport-and-herd-manager.md` sketches MCP as a sixth transport: every
supervised daemon exposes an MCP server whose tool list regenerates from the
worker's actual interface on every hotswap (self-extending tool surface), and
a **herd manager** — a hearthphoenix instance supervising other hearthphoenix
instances — provides fleet-level MCP operations (bulk lifecycle, filtered
status, routed tool calls) and recurses (clusters of clusters). Integrates
with Xylem (`xylem-dm --supervised`). Design only; nothing implemented.

## 7. Document Map

| Document | Role | Status |
|----------|------|--------|
| `interface-translation-design.md` | Structural design of the wrappers subpackage (Draft v2) | Current for structure; §3.3 translation semantics superseded |
| `interface-translation-taskdag.md` | Machine-executable build DAG for the wrappers subpackage | Historical build artifact; build executed with noted deviations |
| `adaptive-translation-contracts-design.md` | Contracts + JIT s-expr transforms for the translation seam | Current proposal; stage 1 in code, stages 2–4 pending |
| `mcp-transport-and-herd-manager.md` | MCP transport, live schema regen, herd manager | Exploratory |
| Repo root: `PLAN.md`, `PHASE2_CHECKLIST.md`, `dag.json`, `AGENTS.md`, `NOTES/` | Rebuild plan, Phase 2 contract work, agent guide | Reference |
