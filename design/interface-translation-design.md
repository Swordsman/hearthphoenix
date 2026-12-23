# Interface Translation & Wrapping Layer — Design Document

**Status:** Draft v2 — revised after review, ready for re-assessment
**Project:** HearthPhoenix
**Feature:** Interface translation/wrapping for external daemons
**Date:** 2025-07-16
**Revision:** 2

---

## 1. Feature Overview & Motivation

### 1.1 Problem Statement

HearthPhoenix currently manages a single worker subprocess through a single
pluggable Transport.  The supervisor ↔ worker channel is one-to-one and both
sides must agree on the transport protocol at startup.

This is insufficient when wrapping an **external daemon** (e.g., anobios) that:

* Speaks exactly one native protocol (e.g., Unix domain socket with a custom
  JSON protocol).
* Needs to be accessible to external callers using *different* protocols
  (HTTP for debugging, CLI for scripting, pipes for another supervisor, etc.).
* Should not be modified — HearthPhoenix must adapt to the daemon, not the
  other way around.

### 1.2 Solution

Add an **Interface Translation Layer** — a new `hearthphoenix.wrappers`
subpackage that:

1. **Wraps** an external daemon (spawned and lifecycle-managed by HearthPhoenix).
2. **Exposes multiple frontend interfaces** simultaneously (HTTP, socket, CLI,
   pipe).
3. **Translates** between each frontend interface and the daemon's single native
   backend interface.
4. **Supports passthrough** when frontend and backend use the same protocol
   (no structural transformation overhead).
5. **Toggles** individual frontend interfaces on/off at runtime.
6. **Monitors daemon health** via a dedicated file heartbeat monitor (separate
   from the request/response adapter stack).

### 1.3 Use Case Example

Anobios speaks a custom JSON protocol over a Unix domain socket. With the
translation layer:

```
                    ┌──────────────────────────────────┐
 HTTP caller ──────→│ :8080/health    ──┐              │
                    │                    │              │
 Socket caller ────→│ /tmp/hp.sock     ──┤              │
                    │                    ├──→ anobios   │
  CLI caller ──────→│ hearthphoenix     │   (socket)   │
                    │   health           │              │
 Pipe caller ──────→│ stdin JSON lines ──┘              │
                    │                                  │
                    │  FileHealthMonitor               │
                    │  (reads /tmp/anobios.heartbeat)  │
                    └──────────────────────────────────┘
```

All four external callers use different protocols, but HearthPhoenix translates
every request into anobios's native socket protocol and translates responses
back. A separate file monitor observes the daemon's heartbeat file for health
reporting.

---

## 2. Architecture

### 2.1 High-Level Structure

```
hearthphoenix/
├── wrappers/                    # NEW subpackage
│   ├── __init__.py
│   ├── daemon_wrapper.py        # DaemonWrapper — owns lifecycle + translation
│   ├── interface_registry.py    # InterfaceRegistry — manages frontend/backend adapters
│   ├── translation_engine.py    # TranslationEngine — routes & translates messages
│   ├── health_monitor.py        # FileHealthMonitor — polls daemon heartbeat file
│   ├── adapters/                # Interface adapters (reuse Transport pattern)
│   │   ├── __init__.py
│   │   ├── base.py              # InterfaceAdapter ABC (extends Transport concepts)
│   │   ├── http_adapter.py      # HTTP frontend/backend adapter
│   │   ├── socket_adapter.py    # Unix/TCP socket adapter
│   │   ├── cli_adapter.py       # CLI adapter (subprocess-per-request)
│   │   └── pipe_adapter.py      # stdin/stdout JSON lines adapter
│   └── protocol.py              # Message protocol types and schemas
```

**Changes from v1:**
* `file_adapter.py` removed from adapters/. Replaced by `health_monitor.py`.
* CLI adapter semantics clarified (see §3.1).

### 2.2 Key Components

#### DaemonWrapper

The top-level orchestrator. It:

* Spawns the wrapped daemon using `WorkerLifecycle` (reused from existing code).
* Creates an `InterfaceRegistry` with the daemon's native backend adapter.
* Registers zero or more frontend adapters.
* Manages the translation pipeline.
* Optionally owns a `FileHealthMonitor` for heartbeat-file-based health.
* Exposes `start()`, `stop()`, `status()`, `toggle_frontend()` — mirrors
  Supervisor API. **Hot-swap `reconfigure()` is deferred to v2** (see §7).

```python
class DaemonWrapper:
    """Wraps an external daemon with multi-interface translation."""

    def __init__(
        self,
        daemon_cmd: list[str],
        backend: InterfaceAdapter,          # how the daemon natively speaks
        frontends: list[InterfaceAdapter],  # what external callers can use
        lifecycle: WorkerLifecycle | None = None,
        health_check: Callable[[], HealthResult] | None = None,
        file_monitor: FileHealthMonitor | None = None,
    ): ...

    def start(self) -> None: ...
    def stop(self) -> None: ...
    def status(self) -> dict[str, Any]: ...
    def toggle_frontend(self, name: str, enabled: bool) -> None: ...
    # reconfigure() deferred to v2 — see §7 Non-Goals
```

#### InterfaceAdapter (ABC)

Extends the Transport concept for bidirectional, multi-protocol use:

```python
class InterfaceAdapter(ABC):
    """A single protocol interface — can be frontend, backend, or both."""

    name: str                          # unique identifier e.g. "http-8080"

    @abstractmethod
    def configure(self) -> dict[str, str]: ...
        """Env vars for the daemon process (backend) or bind params (frontend)."""

    @abstractmethod
    def start(self) -> None: ...
        """Bind/listen (frontend) or connect (backend)."""

    @abstractmethod
    def stop(self) -> None: ...
        """Unbind/disconnect."""

    @abstractmethod
    def send(self, message: Message, timeout: float = 30.0) -> Message: ...
        """Send a message and return the response. Blocking call.

        Args:
            message: The canonical Message to send.
            timeout: Maximum seconds to wait for a response. Exceeding this
                raises a TimeoutError wrapped in an error Message by the
                TranslationEngine (adapters may raise directly; the engine
                is responsible for normalizing to an error Message).
        """

    @abstractmethod
    def health_check(self, timeout: float) -> HealthResult: ...

    @abstractmethod
    def is_connected(self) -> bool: ...

    @property
    @abstractmethod
    def direction(self) -> InterfaceDirection: ...
        """FRONTEND, BACKEND, or BIDIRECTIONAL."""

    @property
    def supports_passthrough(self) -> bool:
        """True if this adapter can operate without structural transformation."""
        return False
```

**Changes from v1:**
* `send()` now requires a `timeout: float = 30.0` parameter.
* `supports_passthrough` docstring updated: "structural transformation" instead
  of "translation" to clarify that serialization/deserialization still occurs.

#### TranslationEngine

Routes messages between frontends and the backend, applying protocol translation.
The engine is the **single layer** where the 1MB message-size limit is enforced.

```python
class TranslationEngine:
    """Routes messages from frontend adapters to the backend adapter."""

    def __init__(
        self,
        backend: InterfaceAdapter,
        frontends: dict[str, InterfaceAdapter],
        translator: MessageTranslator | None = None,
    ): ...

    def route(self, source: InterfaceAdapter, message: Message) -> Message: ...
        """Translate (if needed), forward to backend, translate response back.

        Message-size enforcement (1MB default) happens here before forwarding
        to the backend. Oversized messages receive an error Message response
        without reaching the backend.
        """

    def _passthrough_route(
        self, source: InterfaceAdapter, message: Message
    ) -> Message: ...
        """Fast path: skip structural transformation when protocols match.

        Passthrough still crosses the Message boundary (the adapter
        serializes/deserializes to/from Message), but the MessageTranslator
        structural mapping step is skipped. This avoids N×M complexity while
        still eliminating transform overhead for same-protocol pairs.
        """
```

**Changes from v1:**
* Removed the public `passthrough()` method; passthrough is now an internal
  fast-path within `route()`, activated when `source` and `backend` share the
  same protocol type AND the adapter reports `supports_passthrough=True`.
* Added explicit 1MB message-size enforcement in `route()`.
* Clarified that passthrough does NOT bypass serialization — it skips only
  the `MessageTranslator` structural-transform step.

#### InterfaceRegistry

Owns all adapters and the translation engine; provides the toggle mechanism:

```python
class InterfaceRegistry:
    """Manages all frontend/backend adapters and their enabled/disabled state."""

    def __init__(self, backend: InterfaceAdapter): ...

    def register(self, adapter: InterfaceAdapter) -> None: ...
    def unregister(self, name: str) -> None: ...
    def enable(self, name: str) -> None: ...
    def disable(self, name: str) -> None: ...
    def list_frontends(self) -> dict[str, bool]: ...  # name → enabled
```

#### FileHealthMonitor

A **non-adapter** component that polls a heartbeat file written by the daemon.
It is NOT part of the request/response adapter stack and does NOT implement
`InterfaceAdapter`.

```python
class FileHealthMonitor:
    """Polls a heartbeat file written by the wrapped daemon."""

    def __init__(self, path: str, stale_timeout: float = 30.0): ...

    def health_check(self) -> HealthResult: ...
        """Return HEALTHY if file exists and mtime is within stale_timeout.
        Return DEGRADED if file exists but stale. Return UNHEALTHY if missing.
        """

    def read_status(self) -> dict[str, Any] | None: ...
        """Read and parse the heartbeat file contents (JSON)."""
```

**Rationale for removal from adapters:** A heartbeat file is a one-way,
polling-based observability mechanism. It cannot carry requests, so it cannot
participate in the frontend→backend→response data flow. Treating it as an
adapter created an incoherent "frontend that doesn't accept requests" concept.

### 2.3 Integration with Existing HearthPhoenix

The wrapping layer **reuses** (does not replace):

| Existing Module | Reused For |
|-----------------|------------|
| `WorkerLifecycle` | Spawning, killing, health-checking the wrapped daemon |
| `HealthCheck` / `HealthResult` | Health status across all adapters and monitor |
| `SnapshotManager` | Versioned backup of daemon binaries/configs |
| `CrashLoopDetector` | Crash detection on the wrapped daemon |
| `Transport` | Adapters extend the Transport contract concepts |
| `logging_config` | Structured logging for the wrapper |

The wrapping layer **sits beside** the supervisor, not inside it.
Separate entry points are provided (see §5.3).

### 2.4 Data Flow Diagram

```
┌──────────────────────────────────────────────────────────┐
│                    DaemonWrapper                          │
│                                                          │
│  ┌──────────┐   ┌──────────┐   ┌──────────┐              │
│  │ HTTP     │   │ Socket   │   │ CLI      │  FRONTENDS   │
│  │ Adapter  │   │ Adapter  │   │ Adapter  │  (listening) │
│  └────┬─────┘   └────┬─────┘   └────┬─────┘              │
│       │              │              │                    │
│       └──────────────┼──────────────┘                    │
│                      │                                   │
│              ┌───────▼────────┐                          │
│              │ Translation    │                          │
│              │ Engine         │                          │
│              └───────┬────────┘                          │
│                      │                                   │
│              ┌───────▼────────┐                          │
│              │ Socket         │  BACKEND                 │
│              │ Adapter        │  (connected to daemon)   │
│              └───────┬────────┘                          │
│                      │                                   │
│  ┌───────────────────┼──────────────────────────────┐   │
│  │ FileHealthMonitor │ (reads heartbeat file)       │   │
│  └───────────────────┘                              │   │
└──────────────────────┼──────────────────────────────┼───┘
                       │                              │
               ┌───────▼────────┐          ┌─────────▼──────┐
               │ Wrapped Daemon │          │ heartbeat.json │
               │ (e.g. anobios) │          │ (daemon writes)│
               └────────────────┘          └────────────────┘
```

---

## 3. Supported Interfaces & Translation Matrix

### 3.1 Interface Types

| Interface | Protocol | Direction | Frontend Semantics | Backend Semantics |
|-----------|----------|-----------|-------------------|-------------------|
| **Socket** | Unix domain / TCP, JSON lines | BIDIRECTIONAL | Listen + accept connections | Connect to daemon socket |
| **HTTP** | HTTP/1.1 REST, JSON body | BIDIRECTIONAL | `ThreadingHTTPServer` on localhost | `urllib.request` to daemon endpoint |
| **CLI** | Subprocess invocation, exit code + stdout | BIDIRECTIONAL | **One-shot:** argv→action, stdin→payload, stdout→response | **One-shot:** spawn daemon cmd per request |
| **Pipe** | stdin/stdout JSON lines | BIDIRECTIONAL | Read stdin / write stdout | Connect to daemon stdin/stdout |

**CLI adapter clarification:**
* As **BACKEND**: Each `send()` spawns the daemon command as a subprocess,
  passes the Message as JSON via stdin or serialized args, and captures stdout
  as the response. This is a "CGI-like" model — stateless, one subprocess per
  request.
* As **FRONTEND**: The DaemonWrapper itself is invoked as a CLI subprocess by
  an external caller. argv[1] maps to `Message.action`, stdin maps to
  `Message.payload`, and stdout carries the serialized response. This is
  **stateless/one-shot** — there is no long-lived listener. A disabled CLI
  frontend raises `SystemExit(1)` with an error message.

### 3.2 Translation Matrix

Every frontend → backend combination is supported.

| Frontend ↓ / Backend → | Socket | HTTP | CLI | Pipe |
|------------------------|--------|------|-----|------|
| **Socket** | ⚡ passthrough | translate | translate | translate |
| **HTTP** | translate | ⚡ passthrough | translate | translate |
| **CLI** | translate | translate | ⚡ passthrough | translate |
| **Pipe** | translate | translate | translate | ⚡ passthrough |

### 3.3 Translation Semantics

When a frontend and backend use different protocols, the `TranslationEngine`:

1. **Deserializes** the incoming request from the frontend's wire format into
   a canonical `Message` object.
2. **Transforms** the `Message` to match the backend's expected request format
   (structural mapping, not just serialization — e.g., HTTP method + path →
   socket `action` field).
3. **Serializes** the transformed message into the backend's wire format.
4. **Sends** via the backend adapter, awaits response (with timeout).
5. **Reverses** steps 1-3 for the response.

The `Message` type is a simple dataclass:

```python
@dataclass
class Message:
    action: str                          # "health", "shutdown", "invoke", etc.
    payload: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, str] = field(default_factory=dict)
    version: int = 1                     # protocol version for future evolution
    # metadata includes: source interface name, correlation ID, timestamp
```

**Changes from v1:**
* Added `version: int = 1` field for forward compatibility.
* Removed File from the matrix (no longer an adapter).

### 3.4 Passthrough Optimisation

When frontend and backend share the same protocol type (e.g., both are Socket
adapters), the translation layer detects this and enters **passthrough mode**:

* The `MessageTranslator` **structural-transform step is skipped**.
* The adapter still serializes/deserializes to/from `Message` — there is no
  "raw bytes" path that bypasses the type boundary.
* Response follows the same fast path in reverse.
* Toggleable per-interface via the adapter's `supports_passthrough` property.

**Why not raw bytes?** The `send(message: Message, timeout: float) -> Message`
ABC has no raw-bytes path. Adding one would complicate every adapter
implementation for marginal gain. Passthrough as "skip structural transform"
is honest, simpler, and still eliminates the expensive mapping logic.

---

## 4. Toggle/Passthrough Mechanism

### 4.1 Interface Toggle

Each frontend adapter has an `enabled` flag. When disabled:

* The adapter does not bind/listen (releases the port/socket).
* Incoming connection attempts get connection-refused (or equivalent).
* The adapter still exists in the registry and can be re-enabled at runtime.
* For the **CLI frontend** (stateless), a disabled frontend raises an error
  response instead of invoking the backend.

```python
wrapper.toggle_frontend("http-8080", enabled=False)  # stop listening on :8080
wrapper.toggle_frontend("http-8080", enabled=True)   # re-bind and listen
```

### 4.2 Passthrough Toggle

Per-adapter passthrough flag:

```python
# Disable structural transform for socket frontend
wrapper.registry.get("socket-main").supports_passthrough = True

# Re-enable structural transform
wrapper.registry.get("socket-main").supports_passthrough = False
```

Passthrough is only effective when the frontend and backend share the same
protocol type. Setting `supports_passthrough=True` on a mismatched protocol
pair is a no-op with a warning log.

### 4.3 Runtime Toggle Only (Reconfigure Deferred)

v1 supports **toggle** (enable/disable) at runtime. **Hot-swapping adapters
without restarting the daemon (`reconfigure()`) is deferred to v2** (see §7).

In v1, changing adapters requires:
1. `stop()` the DaemonWrapper.
2. Construct a new DaemonWrapper with the desired adapters.
3. `start()` again.

This matches the existing Supervisor update model and avoids the drain/drop
complexity of in-flight request handling during adapter swaps.

---

## 5. Backward Compatibility

### 5.1 Existing Supervisor API Unchanged

* `Supervisor`, `WorkerLifecycle`, `SnapshotManager`, and all Transport
  implementations remain untouched.
* The `wrappers` subpackage is purely additive.
* Existing users who only need single-transport supervisor ↔ worker remain
  on the exact same code path with zero changes.

### 5.2 Transport → Adapter Compatibility

Interface adapters implement a superset of the Transport interface. Every
existing Transport could be wrapped in an adapter shim if needed. The reverse
is not required — existing code that expects a `Transport` will not receive an
`InterfaceAdapter`.

### 5.3 Separate Entry Points

`Supervisor.wrap()` is **deprecated** (preserved for backward compatibility
with a deprecation warning) and replaced by two explicit entry points:

```python
# Worker mode — existing behavior, unchanged return type
supervisor, report = Supervisor.wrap_worker("./worker.py")

# Daemon-wrapping mode — separate classmethod, separate return type
wrapper, report = Supervisor.wrap_daemon(
    "./anobios",
    backend=SocketAdapter(socket_path="/tmp/anobios.sock"),
    frontends=[HttpAdapter(port=8080), CliAdapter()],
)
```

**Changes from v1:**
* Removed `mode="daemon"` parameter from `Supervisor.wrap()`.
* Added `Supervisor.wrap_worker()` as the explicit worker path.
* Added `Supervisor.wrap_daemon()` as the explicit daemon path.
* `Supervisor.wrap()` is kept with a `DeprecationWarning` redirecting to
  `wrap_worker()`.

### 5.4 Environment Variables

No existing environment variables are renamed or removed. New variables are
namespaced under `HEARTH_PHOENIX_WRAPPER_*` to avoid collisions.

---

## 6. Security, Health, and Backpressure

### 6.1 Surface Area

Multiple frontend interfaces increase the attack surface. Mitigations:

* **Bind to localhost by default.** HTTP and socket adapters bind to
  `127.0.0.1` only. Remote binding requires explicit opt-in via constructor
  parameters and a warning is logged.
* **Toggle off unused interfaces.** Frontends are disabled by default; the
  user must explicitly enable each one.
* **No authentication layer (deferred).** The initial implementation does not
  include auth. This is a known limitation documented in the adapter interface.
  A future `AuthMiddleware` adapter could wrap any frontend.

### 6.2 Message Validation

* All incoming messages are validated against a schema before translation.
  Malformed messages are rejected with an error response (not forwarded to the
  daemon).
* Message size limits prevent memory exhaustion (default: 1MB per message,
  enforced in `TranslationEngine.route()`).
* Timeouts on all backend calls prevent hanging adapters from blocking all
  frontends (default: 30s, overridable per `send()` call).

### 6.3 Process Isolation

* The wrapped daemon runs as a child process with the same isolation guarantees
  as existing workers (separate process, can be SIGKILL'd).
* Frontend adapters run in threads within the DaemonWrapper process. A
  thread-per-adapter model with bounded queues prevents any one frontend from
  starving others.

### 6.4 Health Aggregation Policy

With multiple adapters, health is aggregated according to the following policy:

1. **Backend health is canonical.** The backend adapter's `health_check()`
   result determines the DaemonWrapper's overall state (running, degraded,
   unrecoverable). [Note, version 0.3.0: `unrecoverable` no longer exists. Daemon
   death runs the recovery ladder (spec_v1.0.0 5.2.17), whose terminal state is
   `quarantined`, which reprobes and is left automatically; backend health moves the
   state between `running` and `degraded`.]
2. **Frontend adapter health is advisory.** Each frontend's `health_check()`
   is reported in `status()["frontends"]` but does NOT affect the state
   machine. A frontend can be unhealthy (e.g., failed to bind) while the
   DaemonWrapper remains `running` if the backend is healthy.
3. **FileHealthMonitor contributes to health reporting.** Its result appears
   in `status()["file_monitor"]` but does NOT affect the state machine.
4. **Custom `health_check` callable (if provided) overrides backend health.**
   If the user supplies a custom health check to `DaemonWrapper`, it is used
   in place of the backend adapter's health check for state-machine decisions.

### 6.5 Queue Overflow Policy

Each frontend adapter maintains a bounded queue for incoming requests.
When a queue is full:

1. **Drop the oldest queued message** (FIFO eviction).
2. **Enqueue the new message** (the one that caused overflow).
3. **Return an error Message** to the caller (or client connection) with:
   ```python
   Message(
       action="error",
       payload={"reason": "queue_overflow", "dropped": 1},
       metadata={"source": "daemon_wrapper", "error_code": "QUEUE_OVERFLOW"},
   )
   ```

Default queue size: 100 messages per frontend. Configurable per adapter.

### 6.6 Audit Logging

* All message routing (frontend → backend → response) is logged at DEBUG level
  in structured JSON format.
* Connection attempts, disconnections, and toggle events are logged at INFO
  level.
* Queue overflow events are logged at WARNING level.

---

## 7. Non-Goals (Out of Scope for Initial Implementation)

* **Authentication / authorization** on frontend interfaces.
* **TLS/encryption** on HTTP or socket adapters.
* **WebSocket** support (bidirectional streaming frontend).
* **gRPC** adapter.
* **Load balancing** across multiple daemon instances.
* **Message queue / async** backend (only synchronous request/response in v1).
* **`reconfigure()` hot-swap** — defer adapter hot-swapping without daemon
  restart to v2. v1 requires stop/start for adapter changes.
* **Grandparent meta-supervisor** for hot-swapping the DaemonWrapper itself
  (this is the same "deferred" decision as in NOTES/open_questions_resolved.md).

---

## 8. Files to Create/Modify

### New Files

| File | Purpose |
|------|---------|
| `hearthphoenix/wrappers/__init__.py` | Public API exports |
| `hearthphoenix/wrappers/daemon_wrapper.py` | `DaemonWrapper` orchestrator |
| `hearthphoenix/wrappers/interface_registry.py` | `InterfaceRegistry` + toggle logic |
| `hearthphoenix/wrappers/translation_engine.py` | `TranslationEngine` + `MessageTranslator` |
| `hearthphoenix/wrappers/health_monitor.py` | `FileHealthMonitor` — polls daemon heartbeat |
| `hearthphoenix/wrappers/protocol.py` | `Message` dataclass, `InterfaceDirection` enum |
| `hearthphoenix/wrappers/adapters/__init__.py` | Adapter exports |
| `hearthphoenix/wrappers/adapters/base.py` | `InterfaceAdapter` ABC |
| `hearthphoenix/wrappers/adapters/http_adapter.py` | HTTP frontend/backend adapter |
| `hearthphoenix/wrappers/adapters/socket_adapter.py` | Socket frontend/backend adapter |
| `hearthphoenix/wrappers/adapters/cli_adapter.py` | CLI adapter (subprocess-per-request) |
| `hearthphoenix/wrappers/adapters/pipe_adapter.py` | Pipe frontend/backend adapter |

### Modified Files

| File | Change |
|------|--------|
| `hearthphoenix/__init__.py` | Export `DaemonWrapper`, `InterfaceAdapter`, `FileHealthMonitor`, etc. |
| `hearthphoenix/supervisor.py` | Add `wrap_worker()` and `wrap_daemon()`; deprecate `wrap()` |

### Test Files

| File | Purpose |
|------|---------|
| `tests/test_wrappers_protocol.py` | Unit tests for Message and InterfaceDirection |
| `tests/test_translation_engine.py` | Unit tests for routing, passthrough, error handling |
| `tests/test_interface_registry.py` | Unit tests for toggle/enable/disable |
| `tests/test_health_monitor.py` | Unit tests for FileHealthMonitor |
| `tests/test_daemon_wrapper.py` | Unit tests for DaemonWrapper orchestration |
| `tests/test_wrappers_adapters/` | Per-adapter unit tests (pattern from `tests/test_transports/`) |
| `tests/integration/test_daemon_wrapper_integration.py` | End-to-end with real daemon |

---

## 9. Design Decisions Summary

| Decision | Rationale |
|----------|-----------|
| New `wrappers` subpackage, not inside `transports` | Transports are supervisor↔worker; adapters are a distinct concept with different semantics (bidirectional, multi-instance, toggleable) |
| Reuse `WorkerLifecycle` for daemon management | Same spawn/kill/health-check logic; don't duplicate |
| `InterfaceAdapter` extends Transport concepts | Familiar API, but Transport is single-direction "configure for child" while adapters are bidirectional "bind + connect" |
| Thread-per-adapter model | Simple, sufficient for the expected concurrency (dozens of frontends, not thousands) |
| Passthrough = "skip structural transform", not "raw bytes" | Honest fit with the `send(Message) -> Message` ABC; avoids complicating every adapter with a raw-bytes path |
| Canonical `Message` type for translation | Avoids N×M adapter-to-adapter translation code; each adapter only needs to convert to/from `Message` |
| `send(timeout=30.0)` on ABC | Prevents hung backends from blocking all frontend threads |
| File heartbeat as `FileHealthMonitor`, not adapter | Heartbeat file is one-way observability, not a request channel; separating it removes conceptual incoherence |
| CLI as subprocess-per-request | Stateless model matches how CLI tools are actually invoked; avoids the "long-lived listener" fiction |
| Health aggregation: backend canonical, frontends advisory | Prevents a flaky frontend from falsely degrading the entire wrapper |
| Queue overflow = drop oldest, return error | Bounded memory, predictable behavior, caller gets explicit feedback |
| `reconfigure()` hot-swap deferred to v2 | Complex drain/drop semantics with no concrete v1 use case; stop/start is sufficient |
| Separate `wrap_worker()` / `wrap_daemon()` entry points | No union return types; static typing is unambiguous |
| `Message.version = 1` | Cheap forward-compatibility insurance |
