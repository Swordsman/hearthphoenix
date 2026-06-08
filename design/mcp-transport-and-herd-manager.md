# MCP Transport + Herd Manager

## Status: Design

## Core Idea

HearthPhoenix already speaks multiple transports (REST, socket, pipe, CLI, file).
MCP is another transport — but one that makes every managed daemon natively
accessible to any AI agent.

## Per-Daemon MCP

Each hearthphoenix-supervised daemon exposes an MCP server with tools derived
from its current capabilities:

- `status` — health, uptime, PID, transport info
- `pause` / `unpause` — suspend without killing
- `stop` / `start` / `restart` — lifecycle
- `health` — run health checks, return structured result
- `logs` — tail stdout/stderr
- **Worker-specific tools** — generated from the worker's actual interface

The tool schema is **not static**. When a worker is hotswapped (new version,
new capabilities), the MCP tool list regenerates from the new worker's interface.
No restart, no manual schema update. Agents discover new tools the moment
they exist.

## Live Schema Updates via Pisces/Hy

Since workers can be scripted in Pisces, Hy, or Python:

1. Agent writes a new capability (a function, a handler, a tool)
2. Pushes it to the daemon via hearthphoenix hotswap (transactional, with rollback)
3. MCP schema regenerates to include the new tool
4. Agent (or any other agent) can immediately call it via MCP

This makes the infrastructure **self-extending at runtime**. An agent can
grow its own tool surface without any human deployment step.

The schema generation should walk the worker's public interface (functions,
methods, exposed endpoints) and produce MCP tool definitions with:
- Name from function name
- Description from docstring
- Input schema from type hints or Pisces type contracts
- Output format from return type

## Herd Manager

A hearthphoenix instance that supervises *other hearthphoenix instances*.
Itself also an MCP server, providing fleet-level operations:

### Fleet Commands

- `list-all` — all managed daemons with status
- `start-all` / `stop-all` / `pause-all` / `unpause-all` — bulk lifecycle
- `status-running` / `status-paused` / `status-stopped` / `status-error` / `status-good` — filtered views
- `shutdown` — ordered shutdown respecting group priorities
- `health-all` — aggregate health check

### Routing

The herd manager can route MCP tool calls to the correct daemon:
- `herd.daemon-name.tool-name` namespacing, or
- Flat namespace with daemon prefix, or
- Discovery-based (agent asks "who can do X?")

### Recursion

Since the herd manager is itself a hearthphoenix instance, it can be:
- Supervised by a higher-level herd manager (clusters of clusters)
- Hotswapped (update fleet management logic without dropping daemons)
- Extended at runtime (add new fleet-level tools via Pisces/Hy)

## Integration with Xylem

Xylem's `xylem-dm` serves as the lightweight fallback (zero dependencies,
always works). When hearthphoenix is available:

- `xylem-dm start --supervised` uses hearthphoenix under the hood
- Xylem server itself becomes a hearthphoenix-managed daemon
- Agents in xylem get MCP access to all managed daemons
- The herd manager can live inside xylem's xonsh session

## Transport Extensibility

MCP joins the existing transport matrix:

| Transport | Mechanism | Added by |
|-----------|-----------|----------|
| RestTransport | HTTP | Core |
| SocketTransport | Unix socket | Core |
| FileTransport | JSON heartbeat | Core |
| PipeTransport | stdin/stdout JSONL | Core |
| CliTransport | Command + exit code | Core |
| **McpTransport** | **MCP protocol** | **This design** |
| *Custom* | *Pisces/Hy eval* | *Runtime* |

Any new transport added via Pisces/Hy at runtime automatically becomes
available to all managed daemons — the herd manager propagates it.
