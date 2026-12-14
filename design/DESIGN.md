# HearthPhoenix — Current-State Design

**Status:** ✅ Active
**Last verified against code:** 2026-06-12
**Full reference:** `readme-docs/ARCHITECTURE.md` (detailed), `readme-docs/API.md`,
`readme-docs/USAGE.md`. This document is the design-folder summary of what exists today.

## Problem

Update a long-running Python process without downtime, with automatic rollback if the
new version is unhealthy — and apply the same supervision to external daemons you
cannot modify, exposing them through whatever protocol callers prefer.

## Two composable layers

### Layer 1 — Supervisor/Worker (hotswap)

- **Supervisor** (`hearthphoenix/supervisor.py`): immortal parent, injection-based —
  constructed with a Transport, SnapshotManager, WorkerLifecycle, and health-check
  callable; all swappable at runtime via `reconfigure()`.
- **Worker**: disposable child subprocess containing all business logic. Updates are
  transactional: snapshot old → start new → health-check → promote, or roll back to the
  last-known-good snapshot on failure (`snapshot.py`, versioned backups, `.safe` pointer).
- **Transports** (`transports/`): five implementations of one ABC — `RestTransport`
  (HTTP localhost), `SocketTransport` (Unix socket), `FileTransport` (JSON heartbeat),
  `PipeTransport` (stdin/stdout JSONL), `CliTransport` (command + exit code).
- **Capabilities & guarantees** (`capabilities.py`, `guarantees.py`):
  `Supervisor.wrap_worker(path)` auto-detects worker capabilities, picks a transport,
  and returns a `CapabilityReport` with a guarantee level (e.g. HEALTH_VERIFIED,
  BRUTE_FORCE). The GuaranteeMatrix reports per-operation safety from GUARANTEED down
  to NOT_SUPPORTED before you act.
- **Contracts** (`contracts.py`): optional design-by-contract layer —
  `@precondition` / `@postcondition` / `@invariant`, `Contract` base; violations raise
  fail-fast errors.
- Supporting pieces: `lifecycle.py` (spawn/kill/await + crash-loop detection),
  `health.py`, `logging_config.py`, `worker/` (optional WorkerApp SDK).

### Layer 2 — Interface translation / wrapping (`hearthphoenix/wrappers/`)

Wraps an **external daemon** (one native protocol, unmodifiable) and exposes it through
multiple frontends simultaneously:

- `DaemonWrapper` — top-level orchestrator: daemon lifecycle + registry + engine +
  optional `FileHealthMonitor` (heartbeat-file health, advisory, separate from the
  request path). Created via `supervisor.wrap_daemon()`.
- `InterfaceRegistry` — directory of frontend adapters (HTTP, socket, CLI, pipe) and
  the single backend adapter; individual frontends toggleable at runtime.
- `protocol.py` — canonical frozen `Message` dataclass (action, payload, metadata,
  version) + `InterfaceAdapter` ABC.
- `TranslationEngine` (`translation_engine.py`) — routes requests. Passthrough when
  frontend and backend protocols match. Otherwise it forwards the canonical `Message`
  and applies a transform registered at the `translate(message, src, backend)` seam
  (identity until one is registered; `register_transform()` exists). Real translation —
  pisces s-expr transforms, content-address-cached, contract-gated — is designed but
  not yet built: see `adaptive-translation-contracts-design.md`.

## State of play

- Both layers implemented; test suite green (`python -m pytest`, unit suite ~206 tests).
- Translation seam is callable-based (stage 1 of the staging plan in
  adaptive-translation-contracts-design.md §5); pisces evaluation, transform stdlib,
  and I/O contract gates are the next stages.
- MCP transport and herd manager (`mcp-transport-and-herd-manager.md`) are design-only.

## Role in the larger architecture

HearthPhoenix is the **membrane** in the nucleus architecture (see
`~/file-hash-indexer/design/DESIGN_NUCLEUS_ARCHITECTURE.md`): it wraps organisms,
translates I/O modalities, keeps them alive across sessions, and revives them to
last-known-good on failure.
