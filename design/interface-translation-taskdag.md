{
  "epic": {
    "id": "hearthphoenix-interface-translation",
    "title": "HearthPhoenix — Interface Translation & Wrapping Layer",
    "description": "Add a wrappers subpackage that wraps external daemons and exposes multiple frontend interfaces (HTTP, socket, CLI, pipe) with translation to/from the daemon's native backend protocol. Includes toggleable interfaces, passthrough optimisation, FileHealthMonitor, and explicit health aggregation / queue overflow policies.",
    "phases": [
      {
        "id": "phase-1-spike",
        "name": "Phase 1 — Spike",
        "description": "Build protocol core, two representative adapters (Socket + HTTP), and a spike of the TranslationEngine. Run an integration test with a real daemon to validate the architecture before building the remaining adapters.",
        "goal": "Validate ABC design, passthrough semantics, and threading model before committing to all adapters."
      },
      {
        "id": "phase-2-complete",
        "name": "Phase 2 — Complete",
        "description": "Build remaining adapters (CLI, Pipe), FileHealthMonitor, InterfaceRegistry, DaemonWrapper, supervisor integration, and full test suite.",
        "goal": "Ship the complete wrappers subpackage with full test coverage."
      }
    ]
  },
  "queues": [
    {
      "id": "protocol-core",
      "name": "Protocol Core — Message types & adapter ABC",
      "phase": "phase-1-spike",
      "purpose": "Define the canonical Message dataclass (with version field), InterfaceDirection enum, and the InterfaceAdapter abstract base class with send(timeout) signature.",
      "inputs": ["Existing Transport ABC (transports/base.py)"],
      "outputs": ["Message dataclass", "InterfaceAdapter ABC", "InterfaceDirection enum"],
      "success_criteria": [
        "Message is a frozen dataclass with action, payload, metadata, and version fields",
        "InterfaceAdapter ABC defines start/stop/send/health_check/is_connected/configure/direction",
        "send() signature includes timeout: float = 30.0",
        "InterfaceDirection enum has FRONTEND, BACKEND, BIDIRECTIONAL values"
      ]
    },
    {
      "id": "adapters-phase-1",
      "name": "Interface Adapters — Phase 1 (Socket + HTTP)",
      "phase": "phase-1-spike",
      "purpose": "Build SocketAdapter and HttpAdapter as representative adapters to validate the ABC before building the rest.",
      "inputs": ["InterfaceAdapter ABC", "Existing Transport implementations"],
      "outputs": ["SocketAdapter", "HttpAdapter"],
      "success_criteria": [
        "SocketAdapter works as frontend (listen+accept) and backend (connect+send)",
        "HttpAdapter uses ThreadingHTTPServer for frontend, urllib for backend",
        "Both adapters implement send(timeout) correctly",
        "Both adapters support passthrough flag"
      ]
    },
    {
      "id": "translation-spike",
      "name": "Translation Engine — Spike",
      "phase": "phase-1-spike",
      "purpose": "Build TranslationEngine and MessageTranslator with Socket and HTTP support only. Validate passthrough semantics (skip structural transform, not raw bytes).",
      "inputs": ["Message type", "SocketAdapter", "HttpAdapter"],
      "outputs": ["TranslationEngine class (spike)", "MessageTranslator class (spike)"],
      "success_criteria": [
        "TranslationEngine.route() forwards Socket frontend → Socket backend via passthrough (no structural transform)",
        "TranslationEngine.route() translates HTTP frontend → Socket backend",
        "Message-size enforcement (1MB) rejects oversized messages with error Message",
        "Backend timeout returns error Message (not exception)"
      ]
    },
    {
      "id": "integration-spike",
      "name": "Integration — Spike with real daemon",
      "phase": "phase-1-spike",
      "purpose": "End-to-end integration test using a real echo daemon, Socket + HTTP frontends, and the spike TranslationEngine. Prove the architecture before Phase 2.",
      "inputs": ["DaemonWrapper (minimal)", "SocketAdapter", "HttpAdapter", "TranslationEngine spike"],
      "outputs": ["Integration test proving the spike"],
      "success_criteria": [
        "Real echo daemon wrapped with HTTP + Socket frontends",
        "Messages flow correctly through both frontends",
        "Passthrough mode (Socket→Socket) skips structural transform",
        "toggle_frontend disables HTTP without affecting Socket",
        "stop() cleans up all ports and processes"
      ]
    },
    {
      "id": "policies",
      "name": "Policies — Health aggregation & queue overflow",
      "phase": "phase-2-complete",
      "purpose": "Document and implement the health aggregation policy and queue overflow policy before building the remaining components.",
      "inputs": ["Design doc §6.4 and §6.5"],
      "outputs": ["Health aggregation policy implementation", "Queue overflow policy implementation"],
      "success_criteria": [
        "Backend health is canonical for DaemonWrapper state machine",
        "Frontend health is advisory (reported in status, does not affect state)",
        "Queue overflow drops oldest message and returns error Message",
        "Default queue size is 100 per frontend, configurable per adapter"
      ]
    },
    {
      "id": "adapters-phase-2",
      "name": "Interface Adapters — Phase 2 (CLI + Pipe + FileHealthMonitor)",
      "phase": "phase-2-complete",
      "purpose": "Build remaining adapters and the file health monitor. CLI adapter uses subprocess-per-request semantics. Pipe adapter uses stdin/stdout JSON lines.",
      "inputs": ["InterfaceAdapter ABC", "Validated Phase 1 adapter patterns"],
      "outputs": ["CliAdapter", "PipeAdapter", "FileHealthMonitor"],
      "success_criteria": [
        "CliAdapter implements subprocess-per-request for backend and one-shot argv/stdin for frontend",
        "PipeAdapter works as frontend (reads stdin/writes stdout) and backend (connects to daemon stdin/stdout)",
        "FileHealthMonitor polls heartbeat file mtime and returns HealthResult",
        "FileHealthMonitor is NOT an InterfaceAdapter"
      ]
    },
    {
      "id": "translation-engine",
      "name": "Translation Engine — Final",
      "phase": "phase-2-complete",
      "purpose": "Extend the spike TranslationEngine to support all adapter types. Finalise MessageTranslator with all conversion functions.",
      "inputs": ["TranslationEngine spike", "All concrete adapters", "FileHealthMonitor"],
      "outputs": ["TranslationEngine class (final)", "MessageTranslator class (final)"],
      "success_criteria": [
        "TranslationEngine.route() supports all frontend→backend combinations from the matrix",
        "Passthrough detected when frontend and backend share the same protocol type",
        "Passthrough mode skips structural transform (still serializes/deserializes Message)",
        "Backend timeouts return error Message",
        "Backend errors propagated to frontend with error metadata"
      ]
    },
    {
      "id": "registry",
      "name": "Interface Registry — Adapter lifecycle & toggle management",
      "phase": "phase-2-complete",
      "purpose": "Build the InterfaceRegistry that manages all adapters (register, unregister, enable, disable) and coordinates start/stop lifecycle.",
      "inputs": ["InterfaceAdapter ABC", "TranslationEngine final", "Policies"],
      "outputs": ["InterfaceRegistry class"],
      "success_criteria": [
        "register() adds an adapter to the registry",
        "enable()/disable() toggle an adapter without removing it from the registry",
        "Disabled adapters release their bound ports/sockets",
        "Re-enabled adapters re-bind and resume listening",
        "start_all()/stop_all() manages all enabled adapters",
        "Queue overflow policy wired into frontend adapters"
      ]
    },
    {
      "id": "daemon-wrapper",
      "name": "DaemonWrapper — Top-level orchestrator",
      "phase": "phase-2-complete",
      "purpose": "Build the DaemonWrapper class that owns the lifecycle, registry, and translation engine. Provides start/stop/status/toggle_frontend API. No reconfigure() hot-swap in v1.",
      "inputs": ["InterfaceRegistry", "TranslationEngine final", "WorkerLifecycle", "CrashLoopDetector", "FileHealthMonitor"],
      "outputs": ["DaemonWrapper class"],
      "success_criteria": [
        "start() spawns the daemon, starts backend adapter, starts all enabled frontends",
        "stop() stops frontends, backend, and kills daemon gracefully",
        "status() reports daemon PID, state, frontend statuses, backend health, file monitor health",
        "toggle_frontend(name, enabled) enables/disables a frontend at runtime",
        "Crash loop detection and recovery works for the wrapped daemon",
        "Health aggregation policy applied (backend canonical, frontends advisory)"
      ]
    },
    {
      "id": "supervisor-integration",
      "name": "Supervisor Integration — wrap_worker / wrap_daemon",
      "phase": "phase-2-complete",
      "purpose": "Add Supervisor.wrap_worker() and Supervisor.wrap_daemon() as separate entry points. Deprecate Supervisor.wrap(). Update hearthphoenix/__init__.py exports.",
      "inputs": ["DaemonWrapper", "Supervisor class"],
      "outputs": ["Updated supervisor.py", "Updated __init__.py"],
      "success_criteria": [
        "Supervisor.wrap_worker('./worker.py') returns (Supervisor, CapabilityReport) — existing behavior",
        "Supervisor.wrap_daemon('./daemon', backend=..., frontends=[...]) returns (DaemonWrapper, CapabilityReport)",
        "Supervisor.wrap() emits DeprecationWarning and delegates to wrap_worker()",
        "hearthphoenix.__init__ exports DaemonWrapper, InterfaceAdapter, FileHealthMonitor, and key types",
        "All existing tests pass without modification"
      ]
    },
    {
      "id": "testing",
      "name": "Testing — Unit & integration tests for the wrapping layer",
      "phase": "phase-2-complete",
      "purpose": "Comprehensive tests: unit tests for each component, adapter tests, translation engine tests, integration tests with a real daemon process.",
      "inputs": ["All implementation modules from other queues"],
      "outputs": ["Unit tests", "Adapter tests", "Integration tests"],
      "success_criteria": [
        "Each adapter has unit tests (pattern from tests/test_transports/)",
        "TranslationEngine tested with all frontend→backend combinations",
        "InterfaceRegistry toggle/enable/disable tested",
        "DaemonWrapper start/stop/status/toggle tested (no reconfigure tests in v1)",
        "FileHealthMonitor tested: healthy, stale, missing file",
        "Integration test: real echo daemon wrapped with HTTP+Socket+CLI frontends",
        "Integration test: passthrough mode verified (skip structural transform)",
        "Integration test: crash loop detection on wrapped daemon",
        "Integration test: queue overflow returns error Message",
        "All existing tests continue to pass (CI gate, not a discrete task)"
      ]
    }
  ],
  "tasks": [
    {
      "id": "(protocol-core).(message).(define-message)",
      "queue_id": "protocol-core",
      "phase": "phase-1-spike",
      "subsystem": "message",
      "component": "define-message",
      "name": "Define Message dataclass & InterfaceDirection enum",
      "description": "Create hearthphoenix/wrappers/protocol.py with the Message dataclass (action, payload, metadata, version fields) and InterfaceDirection enum (FRONTEND, BACKEND, BIDIRECTIONAL). Message is frozen (immutable).",
      "inputs": ["Design doc section 3.3 (Message type)"],
      "input_artifacts": [],
      "outputs": ["Message dataclass", "InterfaceDirection enum", "protocol.py"],
      "output_artifacts": ["hearthphoenix/wrappers/protocol.py"],
      "dependencies": [],
      "estimated_effort": {
        "relative_size": "S",
        "token_estimate": 250,
        "notes": "Simple dataclass + enum, no dependencies"
      },
      "acceptance_criteria": [
        "Message is a frozen dataclass with action: str, payload: dict, metadata: dict, version: int = 1",
        "InterfaceDirection has FRONTEND, BACKEND, BIDIRECTIONAL members",
        "Module imports cleanly with no dependencies on other hearthphoenix modules"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": true,
        "blocked_by_external_dependency": false,
        "notes": "Foundation for all adapters. Can run immediately."
      }
    },
    {
      "id": "(protocol-core).(adapter-abc).(define-adapter)",
      "queue_id": "protocol-core",
      "phase": "phase-1-spike",
      "subsystem": "adapter-abc",
      "component": "define-adapter",
      "name": "Define InterfaceAdapter abstract base class",
      "description": "Create hearthphoenix/wrappers/adapters/base.py with the InterfaceAdapter ABC. Extends concepts from Transport ABC. send() includes timeout parameter. supports_passthrough means 'skip structural transform', not 'raw bytes'.",
      "inputs": ["Message type", "InterfaceDirection enum", "Existing Transport ABC for reference"],
      "input_artifacts": ["hearthphoenix/wrappers/protocol.py", "hearthphoenix/transports/base.py"],
      "outputs": ["InterfaceAdapter ABC"],
      "output_artifacts": ["hearthphoenix/wrappers/adapters/base.py"],
      "dependencies": ["(protocol-core).(message).(define-message)"],
      "estimated_effort": {
        "relative_size": "M",
        "token_estimate": 500,
        "notes": "ABC with 7 abstract methods + properties. send(timeout) is the key addition."
      },
      "acceptance_criteria": [
        "ABC defines: configure(), start(), stop(), send(message, timeout), health_check(), is_connected()",
        "send() signature: send(self, message: Message, timeout: float = 30.0) -> Message",
        "ABC has abstract property: direction",
        "ABC has concrete property: supports_passthrough (default False)",
        "ABC has concrete name property (set in __init__)"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": false,
        "blocked_by_external_dependency": false,
        "notes": "Depends on Message type for send() signature. Must be stable before any adapter is built."
      }
    },
    {
      "id": "(adapters-phase-1).(socket).(build-socket-adapter)",
      "queue_id": "adapters-phase-1",
      "phase": "phase-1-spike",
      "subsystem": "socket",
      "component": "build-socket-adapter",
      "name": "Build Socket adapter",
      "description": "Implement SocketAdapter in hearthphoenix/wrappers/adapters/socket_adapter.py. Supports Unix domain socket (Linux/macOS) and TCP fallback (Windows). Can operate as FRONTEND (listen + accept) or BACKEND (connect to daemon). Reuses patterns from existing SocketTransport.",
      "inputs": ["InterfaceAdapter ABC", "Message type", "Existing SocketTransport for reference"],
      "input_artifacts": ["hearthphoenix/wrappers/adapters/base.py", "hearthphoenix/transports/socket.py"],
      "outputs": ["SocketAdapter class"],
      "output_artifacts": ["hearthphoenix/wrappers/adapters/socket_adapter.py"],
      "dependencies": ["(protocol-core).(adapter-abc).(define-adapter)"],
      "estimated_effort": {
        "relative_size": "M",
        "token_estimate": 1050,
        "notes": "Phase 1 spike adapter. 50% overrun buffer for clean shutdown, accept-loop teardown, draining. Most complex adapter."
      },
      "acceptance_criteria": [
        "Works as frontend (listens, accepts connections, reads JSON lines, responds)",
        "Works as backend (connects to daemon, sends JSON lines, reads responses)",
        "Unix domain socket on Linux/macOS, TCP on Windows",
        "Thread-per-connection model for frontend mode",
        "send() respects timeout parameter",
        "Health check via {\"action\":\"health\"} message",
        "Supports passthrough (skip structural transform) when both sides are socket"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": true,
        "blocked_by_external_dependency": false,
        "notes": "Phase 1 spike — build this before committing to other adapters."
      }
    },
    {
      "id": "(adapters-phase-1).(http).(build-http-adapter)",
      "queue_id": "adapters-phase-1",
      "phase": "phase-1-spike",
      "subsystem": "http",
      "component": "build-http-adapter",
      "name": "Build HTTP adapter",
      "description": "Implement HttpAdapter in hearthphoenix/wrappers/adapters/http_adapter.py. Uses http.server.ThreadingHTTPServer (stdlib only). Frontend mode: binds a port and serves GET /health, POST /invoke. Backend mode: sends HTTP requests to daemon's health/invoke endpoints.",
      "inputs": ["InterfaceAdapter ABC", "Message type", "Existing RestTransport for reference"],
      "input_artifacts": ["hearthphoenix/wrappers/adapters/base.py", "hearthphoenix/transports/rest.py"],
      "outputs": ["HttpAdapter class"],
      "output_artifacts": ["hearthphoenix/wrappers/adapters/http_adapter.py"],
      "dependencies": ["(protocol-core).(adapter-abc).(define-adapter)"],
      "estimated_effort": {
        "relative_size": "M",
        "token_estimate": 900,
        "notes": "Phase 1 spike adapter. 50% overrun buffer. ThreadingHTTPServer in daemon thread; stdlib only."
      },
      "acceptance_criteria": [
        "Frontend: binds to 127.0.0.1:<port>, serves GET /health and POST /invoke using ThreadingHTTPServer",
        "Backend: sends GET /health and POST /invoke to daemon's HTTP endpoint",
        "POST /invoke accepts JSON body and returns JSON response",
        "send() respects timeout parameter",
        "Health endpoint returns {\"status\": \"healthy\"} or delegates to daemon",
        "Bind address configurable (default 127.0.0.1 for security)"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": true,
        "blocked_by_external_dependency": false,
        "notes": "Phase 1 spike — build alongside Socket adapter."
      }
    },
    {
      "id": "(translation-spike).(translator).(build-translator-spike)",
      "queue_id": "translation-spike",
      "phase": "phase-1-spike",
      "subsystem": "translator",
      "component": "build-translator-spike",
      "name": "Build MessageTranslator spike — Socket + HTTP only",
      "description": "Implement MessageTranslator that converts between canonical Message objects and Socket/HTTP wire formats. Each adapter registers its serialization/deserialization functions. Only Socket and HTTP conversions needed for the spike.",
      "inputs": ["Message type", "SocketAdapter", "HttpAdapter"],
      "input_artifacts": ["hearthphoenix/wrappers/protocol.py", "hearthphoenix/wrappers/adapters/socket_adapter.py", "hearthphoenix/wrappers/adapters/http_adapter.py"],
      "outputs": ["MessageTranslator class (Socket + HTTP support)"],
      "output_artifacts": ["hearthphoenix/wrappers/translation_engine.py"],
      "dependencies": ["(adapters-phase-1).(socket).(build-socket-adapter)", "(adapters-phase-1).(http).(build-http-adapter)"],
      "estimated_effort": {
        "relative_size": "M",
        "token_estimate": 600,
        "notes": "Registry pattern + conversion functions for 2 adapter types"
      },
      "acceptance_criteria": [
        "to_message(adapter_type, raw_data) -> Message for Socket and HTTP",
        "from_message(adapter_type, message) -> raw_data for Socket and HTTP",
        "HTTP: maps GET /health -> Message(action='health'), POST /invoke body -> Message.payload",
        "Socket: maps {\"action\":\"...\", ...} <-> Message",
        "Unsupported conversion raises ValueError with clear message"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": false,
        "blocked_by_external_dependency": false,
        "notes": "Spike — only 2 adapter types. Will be extended in Phase 2."
      }
    },
    {
      "id": "(translation-spike).(engine).(build-engine-spike)",
      "queue_id": "translation-spike",
      "phase": "phase-1-spike",
      "subsystem": "engine",
      "component": "build-engine-spike",
      "name": "Build TranslationEngine spike — routing & passthrough",
      "description": "Implement TranslationEngine that routes messages from frontend adapters to the backend adapter. Detects passthrough compatibility (skip structural transform, NOT raw bytes). Handles timeouts and error propagation. Enforces 1MB message size limit.",
      "inputs": ["MessageTranslator spike", "InterfaceAdapter ABC"],
      "input_artifacts": ["hearthphoenix/wrappers/translation_engine.py"],
      "outputs": ["TranslationEngine class (spike)"],
      "output_artifacts": ["hearthphoenix/wrappers/translation_engine.py (modified)"],
      "dependencies": ["(translation-spike).(translator).(build-translator-spike)"],
      "estimated_effort": {
        "relative_size": "M",
        "token_estimate": 600,
        "notes": "Routing logic + passthrough detection + error handling + message size enforcement"
      },
      "acceptance_criteria": [
        "route(source_adapter, message) forwards to backend and returns response",
        "Passthrough detected when source and backend share the same protocol type",
        "Passthrough mode: skips structural transform (still serializes/deserializes Message)",
        "Translation mode: message converted to canonical form, structurally transformed, then to backend wire format",
        "Message > 1MB returns error Message without reaching backend",
        "Backend timeouts return error Message (not exception)",
        "Backend errors propagated to frontend with error metadata"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": false,
        "blocked_by_external_dependency": false,
        "notes": "Spike — validates the passthrough semantics before building all adapters."
      }
    },
    {
      "id": "(integration-spike).(test-real-daemon-spike)",
      "queue_id": "integration-spike",
      "phase": "phase-1-spike",
      "subsystem": "integration",
      "component": "test-real-daemon-spike",
      "name": "Integration spike with real echo daemon",
      "description": "Write an end-to-end integration test that spawns a real daemon process (simple echo server), wraps it with a minimal DaemonWrapper using Socket + HTTP frontends, and verifies messages flow correctly. Validates the architecture before Phase 2.",
      "inputs": ["SocketAdapter", "HttpAdapter", "TranslationEngine spike", "Minimal DaemonWrapper"],
      "input_artifacts": ["hearthphoenix/wrappers/daemon_wrapper.py (minimal)", "tests/integration/conftest.py"],
      "outputs": ["tests/integration/test_daemon_wrapper_spike.py"],
      "output_artifacts": ["tests/integration/test_daemon_wrapper_spike.py"],
      "dependencies": ["(translation-spike).(engine).(build-engine-spike)"],
      "estimated_effort": {
        "relative_size": "L",
        "token_estimate": 1000,
        "notes": "Real processes, real ports, real message flow. Architecture validation gate."
      },
      "acceptance_criteria": [
        "Test: echo daemon wrapped with HTTP + Socket frontends",
        "Test: health check via both frontends returns healthy",
        "Test: message sent via HTTP frontend reaches daemon and response returns",
        "Test: message sent via Socket frontend reaches daemon and response returns",
        "Test: passthrough mode (Socket->Socket) skips structural transform",
        "Test: toggle_frontend disables HTTP, HTTP calls fail, Socket still works",
        "Test: stop cleans up all ports and processes",
        "All integration tests clean up properly (use conftest fixture pattern)"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": false,
        "blocked_by_external_dependency": false,
        "notes": "Architecture validation gate. Must pass before Phase 2 begins."
      }
    },
    {
      "id": "(policies).(health-aggregation).(define-policy)",
      "queue_id": "policies",
      "phase": "phase-2-complete",
      "subsystem": "health-aggregation",
      "component": "define-policy",
      "name": "Define and implement health aggregation policy",
      "description": "Implement the health aggregation policy: backend health is canonical for DaemonWrapper state machine; frontend health is advisory (reported in status but does not affect state); FileHealthMonitor contributes to status but not state.",
      "inputs": ["Design doc §6.4"],
      "input_artifacts": [],
      "outputs": ["Health aggregation policy implementation"],
      "output_artifacts": [],
      "dependencies": ["(integration-spike).(test-real-daemon-spike)"],
      "estimated_effort": {
        "relative_size": "S",
        "token_estimate": 300,
        "notes": "Policy logic in DaemonWrapper.status() and state machine"
      },
      "acceptance_criteria": [
        "DaemonWrapper.state determined by backend adapter health (or custom health_check if provided)",
        "status()['frontends'] reports per-frontend health without affecting state",
        "status()['file_monitor'] reports FileHealthMonitor health without affecting state"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": true,
        "blocked_by_external_dependency": false,
        "notes": "Must be defined before DaemonWrapper final build."
      }
    },
    {
      "id": "(policies).(queue-overflow).(define-policy)",
      "queue_id": "policies",
      "phase": "phase-2-complete",
      "subsystem": "queue-overflow",
      "component": "define-policy",
      "name": "Define and implement queue overflow policy",
      "description": "Implement the queue overflow policy: bounded queues per frontend (default 100), drop oldest on overflow, return error Message to caller. Queue size configurable per adapter constructor.",
      "inputs": ["Design doc §6.5"],
      "input_artifacts": [],
      "outputs": ["Queue overflow policy implementation"],
      "output_artifacts": [],
      "dependencies": ["(integration-spike).(test-real-daemon-spike)"],
      "estimated_effort": {
        "relative_size": "S",
        "token_estimate": 300,
        "notes": "Queue implementation in frontend adapters"
      },
      "acceptance_criteria": [
        "Default queue size is 100 messages per frontend",
        "Queue overflow drops oldest message (FIFO eviction)",
        "Error Message returned with action='error', payload={'reason': 'queue_overflow'}",
        "Queue size configurable per adapter via constructor parameter"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": true,
        "blocked_by_external_dependency": false,
        "notes": "Must be defined before remaining frontend adapters are built."
      }
    },
    {
      "id": "(adapters-phase-2).(cli).(build-cli-adapter)",
      "queue_id": "adapters-phase-2",
      "phase": "phase-2-complete",
      "subsystem": "cli",
      "component": "build-cli-adapter",
      "name": "Build CLI adapter",
      "description": "Implement CliAdapter in hearthphoenix/wrappers/adapters/cli_adapter.py. BACKEND: each send() spawns the daemon command as a subprocess, passes Message via stdin/args, captures stdout as response (CGI-like). FRONTEND: one-shot argv->action, stdin->payload, stdout->response. Stateless — no long-lived listener.",
      "inputs": ["InterfaceAdapter ABC", "Message type", "Existing CliTransport for reference"],
      "input_artifacts": ["hearthphoenix/wrappers/adapters/base.py", "hearthphoenix/transports/cli.py"],
      "outputs": ["CliAdapter class"],
      "output_artifacts": ["hearthphoenix/wrappers/adapters/cli_adapter.py"],
      "dependencies": ["(protocol-core).(adapter-abc).(define-adapter)", "(integration-spike).(test-real-daemon-spike)"],
      "estimated_effort": {
        "relative_size": "S",
        "token_estimate": 525,
        "notes": "50% overrun buffer. Subprocess-per-request model. Simpler than Socket/HTTP but needs careful timeout handling."
      },
      "acceptance_criteria": [
        "Backend: send() spawns daemon command, passes Message as JSON stdin, captures stdout as response",
        "Frontend: one-shot invocation where argv[1] maps to Message.action and stdin maps to Message.payload",
        "send() respects timeout parameter (kills subprocess if exceeded)",
        "Health check via subprocess exit code",
        "Disabled CLI frontend raises error response (SystemExit(1) for one-shot)"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": true,
        "blocked_by_external_dependency": false,
        "notes": "Phase 2 — build after spike validates ABC."
      }
    },
    {
      "id": "(adapters-phase-2).(pipe).(build-pipe-adapter)",
      "queue_id": "adapters-phase-2",
      "phase": "phase-2-complete",
      "subsystem": "pipe",
      "component": "build-pipe-adapter",
      "name": "Build Pipe adapter",
      "description": "Implement PipeAdapter in hearthphoenix/wrappers/adapters/pipe_adapter.py. Uses stdin/stdout JSON lines protocol. Frontend mode: reads from stdin, writes to stdout (for use by parent processes). Backend mode: connects to daemon's stdin/stdout. Reuses patterns from existing PipeTransport.",
      "inputs": ["InterfaceAdapter ABC", "Message type", "Existing PipeTransport for reference"],
      "input_artifacts": ["hearthphoenix/wrappers/adapters/base.py", "hearthphoenix/transports/pipe.py"],
      "outputs": ["PipeAdapter class"],
      "output_artifacts": ["hearthphoenix/wrappers/adapters/pipe_adapter.py"],
      "dependencies": ["(protocol-core).(adapter-abc).(define-adapter)", "(integration-spike).(test-real-daemon-spike)"],
      "estimated_effort": {
        "relative_size": "M",
        "token_estimate": 750,
        "notes": "50% overrun buffer. Threaded reader loop for backend mode."
      },
      "acceptance_criteria": [
        "Frontend: reads JSON lines from stdin, writes responses to stdout",
        "Backend: writes JSON lines to daemon stdin, reads from daemon stdout",
        "Threaded reader loop for non-blocking backend reads",
        "send() respects timeout parameter",
        "Health check via {\"action\":\"health\"} message"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": true,
        "blocked_by_external_dependency": false,
        "notes": "Phase 2 — build after spike validates ABC."
      }
    },
    {
      "id": "(adapters-phase-2).(file-monitor).(build-file-health-monitor)",
      "queue_id": "adapters-phase-2",
      "phase": "phase-2-complete",
      "subsystem": "file-monitor",
      "component": "build-file-health-monitor",
      "name": "Build FileHealthMonitor",
      "description": "Implement FileHealthMonitor in hearthphoenix/wrappers/health_monitor.py. Polls a heartbeat file written by the daemon. NOT an InterfaceAdapter. Returns HealthResult based on file mtime and contents.",
      "inputs": ["HealthResult type", "Existing FileTransport for reference"],
      "input_artifacts": ["hearthphoenix/health.py", "hearthphoenix/transports/file.py"],
      "outputs": ["FileHealthMonitor class"],
      "output_artifacts": ["hearthphoenix/wrappers/health_monitor.py"],
      "dependencies": ["(integration-spike).(test-real-daemon-spike)"],
      "estimated_effort": {
        "relative_size": "S",
        "token_estimate": 300,
        "notes": "Simplest component — file polling only, no adapter interface."
      },
      "acceptance_criteria": [
        "Polls heartbeat file mtime against stale_timeout",
        "Returns HEALTHY if file exists and fresh, DEGRADED if stale, UNHEALTHY if missing",
        "read_status() parses file contents as JSON",
        "Does NOT implement InterfaceAdapter"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": true,
        "blocked_by_external_dependency": false,
        "notes": "Phase 2 — replaces the incoherent FileAdapter from v1."
      }
    },
    {
      "id": "(adapters-phase-2).(package).(adapters-init)",
      "queue_id": "adapters-phase-2",
      "phase": "phase-2-complete",
      "subsystem": "package",
      "component": "adapters-init",
      "name": "Create adapters __init__.py with exports",
      "description": "Create hearthphoenix/wrappers/adapters/__init__.py exporting all adapter classes.",
      "inputs": ["All adapter implementations"],
      "input_artifacts": [
        "hearthphoenix/wrappers/adapters/socket_adapter.py",
        "hearthphoenix/wrappers/adapters/http_adapter.py",
        "hearthphoenix/wrappers/adapters/cli_adapter.py",
        "hearthphoenix/wrappers/adapters/pipe_adapter.py"
      ],
      "outputs": ["adapters/__init__.py with exports"],
      "output_artifacts": ["hearthphoenix/wrappers/adapters/__init__.py"],
      "dependencies": [
        "(adapters-phase-1).(socket).(build-socket-adapter)",
        "(adapters-phase-1).(http).(build-http-adapter)",
        "(adapters-phase-2).(cli).(build-cli-adapter)",
        "(adapters-phase-2).(pipe).(build-pipe-adapter)"
      ],
      "estimated_effort": {
        "relative_size": "S",
        "token_estimate": 150,
        "notes": "Simple __init__.py with imports and __all__"
      },
      "acceptance_criteria": [
        "Exports all 4 adapter classes + InterfaceAdapter ABC + InterfaceDirection",
        "Clean import: from hearthphoenix.wrappers.adapters import HttpAdapter"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": false,
        "blocked_by_external_dependency": false,
        "notes": "Must run after all adapters are built."
      }
    },
    {
      "id": "(translation-engine).(translator).(extend-translator)",
      "queue_id": "translation-engine",
      "phase": "phase-2-complete",
      "subsystem": "translator",
      "component": "extend-translator",
      "name": "Extend MessageTranslator to all adapter types",
      "description": "Extend the spike MessageTranslator to support CLI and Pipe adapters. Each adapter registers its serialization/deserialization functions.",
      "inputs": ["MessageTranslator spike", "CliAdapter", "PipeAdapter"],
      "input_artifacts": ["hearthphoenix/wrappers/translation_engine.py"],
      "outputs": ["MessageTranslator class (final)"],
      "output_artifacts": ["hearthphoenix/wrappers/translation_engine.py (modified)"],
      "dependencies": [
        "(adapters-phase-2).(package).(adapters-init)"
      ],
      "estimated_effort": {
        "relative_size": "M",
        "token_estimate": 450,
        "notes": "Extend spike with 2 more adapter types"
      },
      "acceptance_criteria": [
        "to_message() and from_message() work for all 4 adapter types",
        "CLI: maps command args + stdin <-> Message",
        "Pipe: maps {\"action\":\"...\", ...} <-> Message",
        "Unsupported conversion raises ValueError with clear message"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": false,
        "blocked_by_external_dependency": false,
        "notes": "Extends the spike translator."
      }
    },
    {
      "id": "(translation-engine).(engine).(finalise-engine)",
      "queue_id": "translation-engine",
      "phase": "phase-2-complete",
      "subsystem": "engine",
      "component": "finalise-engine",
      "name": "Finalise TranslationEngine — all adapter support",
      "description": "Extend the spike TranslationEngine to support all frontend->backend combinations. Finalise passthrough detection, error handling, and message size enforcement.",
      "inputs": ["TranslationEngine spike", "Extended MessageTranslator"],
      "input_artifacts": ["hearthphoenix/wrappers/translation_engine.py"],
      "outputs": ["TranslationEngine class (final)"],
      "output_artifacts": ["hearthphoenix/wrappers/translation_engine.py (final)"],
      "dependencies": ["(translation-engine).(translator).(extend-translator)"],
      "estimated_effort": {
        "relative_size": "M",
        "token_estimate": 450,
        "notes": "Extend spike routing to all 4x4 matrix combinations"
      },
      "acceptance_criteria": [
        "route() supports all frontend->backend combinations from the matrix",
        "Passthrough detected when frontend and backend share the same protocol type",
        "Passthrough mode: skips structural transform (still serializes/deserializes Message)",
        "Message > 1MB returns error Message without reaching backend",
        "Backend timeouts return error Message",
        "Backend errors propagated to frontend with error metadata"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": false,
        "blocked_by_external_dependency": false,
        "notes": "Final translation engine."
      }
    },
    {
      "id": "(registry).(build-registry)",
      "queue_id": "registry",
      "phase": "phase-2-complete",
      "subsystem": "registry",
      "component": "build-registry",
      "name": "Build InterfaceRegistry",
      "description": "Implement InterfaceRegistry that manages all adapters: register, unregister, enable, disable, start_all, stop_all. Maintains enabled/disabled state per adapter. Coordinates with TranslationEngine for message routing. Wires queue overflow policy into frontend adapters.",
      "inputs": ["InterfaceAdapter ABC", "TranslationEngine final", "Queue overflow policy"],
      "input_artifacts": [
        "hearthphoenix/wrappers/adapters/base.py",
        "hearthphoenix/wrappers/translation_engine.py"
      ],
      "outputs": ["InterfaceRegistry class"],
      "output_artifacts": ["hearthphoenix/wrappers/interface_registry.py"],
      "dependencies": [
        "(translation-engine).(engine).(finalise-engine)",
        "(policies).(queue-overflow).(define-policy)"
      ],
      "estimated_effort": {
        "relative_size": "M",
        "token_estimate": 500,
        "notes": "State management + lifecycle coordination + queue policy wiring"
      },
      "acceptance_criteria": [
        "register(adapter) adds to registry with enabled=True by default",
        "enable(name) calls adapter.start() if not already started",
        "disable(name) calls adapter.stop() and sets enabled=False",
        "Disabled adapter in registry: is_connected() returns False, no messages routed to it",
        "start_all() starts backend first, then all enabled frontends",
        "stop_all() stops frontends first, then backend",
        "list_frontends() returns {name: enabled} dict"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": false,
        "blocked_by_external_dependency": false,
        "notes": "Depends on TranslationEngine and queue policy."
      }
    },
    {
      "id": "(daemon-wrapper).(build-wrapper)",
      "queue_id": "daemon-wrapper",
      "phase": "phase-2-complete",
      "subsystem": "wrapper",
      "component": "build-wrapper",
      "name": "Build DaemonWrapper orchestrator",
      "description": "Implement DaemonWrapper — the top-level class that owns the daemon lifecycle (via WorkerLifecycle), the InterfaceRegistry, the TranslationEngine, and optionally a FileHealthMonitor. Provides start/stop/status/toggle_frontend API. No reconfigure() hot-swap in v1.",
      "inputs": ["InterfaceRegistry", "TranslationEngine final", "WorkerLifecycle", "CrashLoopDetector", "FileHealthMonitor", "Health aggregation policy"],
      "input_artifacts": [
        "hearthphoenix/wrappers/interface_registry.py",
        "hearthphoenix/wrappers/translation_engine.py",
        "hearthphoenix/wrappers/health_monitor.py",
        "hearthphoenix/lifecycle.py",
        "hearthphoenix/health.py"
      ],
      "outputs": ["DaemonWrapper class"],
      "output_artifacts": ["hearthphoenix/wrappers/daemon_wrapper.py"],
      "dependencies": [
        "(registry).(build-registry)",
        "(adapters-phase-2).(file-monitor).(build-file-health-monitor)",
        "(policies).(health-aggregation).(define-policy)"
      ],
      "estimated_effort": {
        "relative_size": "L",
        "token_estimate": 900,
        "notes": "Orchestrator — ties everything together with lifecycle, crash detection, health aggregation, and API"
      },
      "acceptance_criteria": [
        "start() spawns daemon, starts backend, starts all enabled frontends",
        "stop() gracefully stops frontends, backend, kills daemon",
        "status() returns: daemon_pid, daemon_status, state, frontends (name->enabled->connected), backend_health, file_monitor_health",
        "toggle_frontend(name, enabled) enables/disables at runtime",
        "Crash loop detection: after N crashes, enters unrecoverable state [0.3.0: unrecoverable replaced by quarantined, which reprobes; spec_v1.0.0 5.2.17]",
        "States: cold, running, degraded, unrecoverable (mirrors Supervisor) [0.3.0: unrecoverable replaced by quarantined, which reprobes; spec_v1.0.0 5.2.17]",
        "Health aggregation: backend health is canonical for state machine"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": false,
        "blocked_by_external_dependency": false,
        "notes": "Final integration piece — depends on registry, monitor, and policies."
      }
    },
    {
      "id": "(daemon-wrapper).(package).(wrappers-init)",
      "queue_id": "daemon-wrapper",
      "phase": "phase-2-complete",
      "subsystem": "package",
      "component": "wrappers-init",
      "name": "Create wrappers __init__.py with public API exports",
      "description": "Create hearthphoenix/wrappers/__init__.py exporting DaemonWrapper, InterfaceRegistry, TranslationEngine, MessageTranslator, InterfaceAdapter, InterfaceDirection, Message, FileHealthMonitor, and all adapter classes.",
      "inputs": ["All wrappers modules"],
      "input_artifacts": [
        "hearthphoenix/wrappers/daemon_wrapper.py",
        "hearthphoenix/wrappers/interface_registry.py",
        "hearthphoenix/wrappers/translation_engine.py",
        "hearthphoenix/wrappers/health_monitor.py",
        "hearthphoenix/wrappers/protocol.py",
        "hearthphoenix/wrappers/adapters/__init__.py"
      ],
      "outputs": ["wrappers/__init__.py with public API"],
      "output_artifacts": ["hearthphoenix/wrappers/__init__.py"],
      "dependencies": ["(daemon-wrapper).(build-wrapper)"],
      "estimated_effort": {
        "relative_size": "S",
        "token_estimate": 150,
        "notes": "Simple exports file"
      },
      "acceptance_criteria": [
        "from hearthphoenix.wrappers import DaemonWrapper works",
        "All public types accessible via wrappers package",
        "Clean __all__ list"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": false,
        "blocked_by_external_dependency": false,
        "notes": "Must run after DaemonWrapper is complete."
      }
    },
    {
      "id": "(supervisor-integration).(wrap-extension).(extend-wrap)",
      "queue_id": "supervisor-integration",
      "phase": "phase-2-complete",
      "subsystem": "wrap-extension",
      "component": "extend-wrap",
      "name": "Add wrap_worker() and wrap_daemon() entry points",
      "description": "Modify Supervisor to add wrap_worker() (existing behavior) and wrap_daemon() (returns DaemonWrapper) as separate classmethods. Deprecate wrap() with a warning. Update hearthphoenix/__init__.py to export new types.",
      "inputs": ["DaemonWrapper", "Supervisor class", "Existing __init__.py"],
      "input_artifacts": [
        "hearthphoenix/supervisor.py",
        "hearthphoenix/__init__.py",
        "hearthphoenix/wrappers/__init__.py"
      ],
      "outputs": ["Updated supervisor.py", "Updated __init__.py"],
      "output_artifacts": [
        "hearthphoenix/supervisor.py (modified)",
        "hearthphoenix/__init__.py (modified)"
      ],
      "dependencies": ["(daemon-wrapper).(package).(wrappers-init)"],
      "estimated_effort": {
        "relative_size": "M",
        "token_estimate": 500,
        "notes": "Separate entry points + deprecation warning + export expansion"
      },
      "acceptance_criteria": [
        "Supervisor.wrap_worker('./worker.py') — existing behavior, returns (Supervisor, CapabilityReport)",
        "Supervisor.wrap_daemon('./daemon', backend=..., frontends=[...]) — returns (DaemonWrapper, CapabilityReport)",
        "Supervisor.wrap() emits DeprecationWarning and delegates to wrap_worker()",
        "hearthphoenix/__init__.py exports DaemonWrapper, InterfaceAdapter, FileHealthMonitor, InterfaceDirection, Message",
        "All existing tests pass without modification"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": false,
        "blocked_by_external_dependency": false,
        "notes": "Critical: must not break existing behavior. Run all existing tests after this task."
      }
    },
    {
      "id": "(testing).(unit).(test-protocol)",
      "queue_id": "testing",
      "phase": "phase-2-complete",
      "subsystem": "unit",
      "component": "test-protocol",
      "name": "Test Message type & InterfaceDirection",
      "description": "Write unit tests for the Message dataclass and InterfaceDirection enum. Verify immutability, default values, version field, serialization round-trip.",
      "inputs": ["protocol.py"],
      "input_artifacts": ["hearthphoenix/wrappers/protocol.py"],
      "outputs": ["tests/test_wrappers_protocol.py"],
      "output_artifacts": ["tests/test_wrappers_protocol.py"],
      "dependencies": ["(protocol-core).(message).(define-message)"],
      "estimated_effort": {
        "relative_size": "S",
        "token_estimate": 250,
        "notes": "Simple dataclass + enum tests"
      },
      "acceptance_criteria": [
        "Message(action='test') has empty payload and metadata dicts, version=1",
        "Message is frozen (cannot mutate fields)",
        "InterfaceDirection enum has correct members",
        "Message can be serialized to/from JSON (via dataclasses.asdict)"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": true,
        "blocked_by_external_dependency": false,
        "notes": "Can run immediately after protocol.py exists"
      }
    },
    {
      "id": "(testing).(unit).(test-adapters)",
      "queue_id": "testing",
      "phase": "phase-2-complete",
      "subsystem": "unit",
      "component": "test-adapters",
      "name": "Test each adapter implementation",
      "description": "Write unit tests for all 4 adapters. Pattern: follow existing tests/test_transports/ structure. Test: configure output, health check, send/receive with timeout, start/stop lifecycle, direction property, passthrough flag, queue overflow.",
      "inputs": ["All adapter implementations"],
      "input_artifacts": [
        "hearthphoenix/wrappers/adapters/socket_adapter.py",
        "hearthphoenix/wrappers/adapters/http_adapter.py",
        "hearthphoenix/wrappers/adapters/cli_adapter.py",
        "hearthphoenix/wrappers/adapters/pipe_adapter.py"
      ],
      "outputs": ["Per-adapter test files"],
      "output_artifacts": [
        "tests/test_wrappers_adapters/__init__.py",
        "tests/test_wrappers_adapters/test_socket_adapter.py",
        "tests/test_wrappers_adapters/test_http_adapter.py",
        "tests/test_wrappers_adapters/test_cli_adapter.py",
        "tests/test_wrappers_adapters/test_pipe_adapter.py"
      ],
      "dependencies": ["(adapters-phase-2).(package).(adapters-init)"],
      "estimated_effort": {
        "relative_size": "L",
        "token_estimate": 1200,
        "notes": "4 adapter test files, each with multiple test cases. Includes queue overflow tests."
      },
      "acceptance_criteria": [
        "Socket adapter: test frontend listen+accept, backend connect+send, health check, timeout",
        "HTTP adapter: test GET /health, POST /invoke, error responses, ThreadingHTTPServer",
        "CLI adapter: test subprocess invocation, exit code handling, timeout kills subprocess",
        "Pipe adapter: test stdin->stdout round-trip, reader thread, timeout",
        "Each adapter tested in both frontend and backend modes where applicable",
        "Queue overflow returns error Message with reason='queue_overflow'",
        "All adapter tests pass with pytest"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": false,
        "blocked_by_external_dependency": false,
        "notes": "Can start once all adapters exist."
      }
    },
    {
      "id": "(testing).(unit).(test-translation)",
      "queue_id": "testing",
      "phase": "phase-2-complete",
      "subsystem": "unit",
      "component": "test-translation",
      "name": "Test TranslationEngine and MessageTranslator",
      "description": "Write unit tests for MessageTranslator (all adapter->Message conversions) and TranslationEngine (routing, passthrough, error handling). Test all frontend->backend combinations from the translation matrix.",
      "inputs": ["TranslationEngine final", "MessageTranslator final", "All adapters"],
      "input_artifacts": [
        "hearthphoenix/wrappers/translation_engine.py",
        "hearthphoenix/wrappers/adapters/ (all)"
      ],
      "outputs": ["tests/test_translation_engine.py"],
      "output_artifacts": ["tests/test_translation_engine.py"],
      "dependencies": [
        "(translation-engine).(engine).(finalise-engine)",
        "(testing).(unit).(test-adapters)"
      ],
      "estimated_effort": {
        "relative_size": "M",
        "token_estimate": 800,
        "notes": "Translation matrix tests + passthrough tests + error handling tests + message size tests"
      },
      "acceptance_criteria": [
        "Test: HTTP frontend -> Socket backend translation",
        "Test: Socket frontend -> HTTP backend translation",
        "Test: CLI frontend -> Pipe backend translation",
        "Test: Passthrough mode: Socket->Socket (skip structural transform)",
        "Test: Passthrough mode: HTTP->HTTP (skip structural transform)",
        "Test: Message > 1MB rejected with error Message",
        "Test: Backend timeout returns error Message",
        "Test: Invalid frontend message returns error, not forwarded to backend",
        "All matrix combinations from design doc section 3.2 tested"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": false,
        "blocked_by_external_dependency": false,
        "notes": "Core translation tests — needs adapters for test setup."
      }
    },
    {
      "id": "(testing).(unit).(test-registry)",
      "queue_id": "testing",
      "phase": "phase-2-complete",
      "subsystem": "unit",
      "component": "test-registry",
      "name": "Test InterfaceRegistry",
      "description": "Write unit tests for InterfaceRegistry: register, unregister, enable, disable, start_all, stop_all. Test toggle behavior: disabled adapters release ports, re-enable re-binds.",
      "inputs": ["InterfaceRegistry", "Mock adapters"],
      "input_artifacts": ["hearthphoenix/wrappers/interface_registry.py"],
      "outputs": ["tests/test_interface_registry.py"],
      "output_artifacts": ["tests/test_interface_registry.py"],
      "dependencies": ["(registry).(build-registry)"],
      "estimated_effort": {
        "relative_size": "M",
        "token_estimate": 500,
        "notes": "State machine tests + lifecycle coordination"
      },
      "acceptance_criteria": [
        "Test: register, enable, disable, unregister lifecycle",
        "Test: disabled adapter not in list_frontends or shows enabled=False",
        "Test: start_all starts backend first, then frontends",
        "Test: stop_all stops frontends first, then backend",
        "Test: re-enable calls adapter.start() again",
        "Test: duplicate register raises error"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": true,
        "blocked_by_external_dependency": false,
        "notes": "Can run in parallel with other unit tests."
      }
    },
    {
      "id": "(testing).(unit).(test-health-monitor)",
      "queue_id": "testing",
      "phase": "phase-2-complete",
      "subsystem": "unit",
      "component": "test-health-monitor",
      "name": "Test FileHealthMonitor",
      "description": "Write unit tests for FileHealthMonitor: healthy file, stale file, missing file, JSON parsing.",
      "inputs": ["FileHealthMonitor"],
      "input_artifacts": ["hearthphoenix/wrappers/health_monitor.py"],
      "outputs": ["tests/test_health_monitor.py"],
      "output_artifacts": ["tests/test_health_monitor.py"],
      "dependencies": ["(adapters-phase-2).(file-monitor).(build-file-health-monitor)"],
      "estimated_effort": {
        "relative_size": "S",
        "token_estimate": 250,
        "notes": "Simple file polling tests"
      },
      "acceptance_criteria": [
        "Test: healthy file returns HEALTHY",
        "Test: stale file (mtime > timeout) returns DEGRADED",
        "Test: missing file returns UNHEALTHY",
        "Test: JSON parsing of file contents",
        "Test: stale_timeout configurable"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": true,
        "blocked_by_external_dependency": false,
        "notes": "Can run in parallel with other unit tests."
      }
    },
    {
      "id": "(testing).(unit).(test-daemon-wrapper)",
      "queue_id": "testing",
      "phase": "phase-2-complete",
      "subsystem": "unit",
      "component": "test-daemon-wrapper",
      "name": "Test DaemonWrapper orchestrator",
      "description": "Write unit tests for DaemonWrapper: start/stop lifecycle, status output, toggle_frontend, crash loop detection, health aggregation. Use mock adapters and mock lifecycle. No reconfigure tests in v1.",
      "inputs": ["DaemonWrapper", "Mock WorkerLifecycle", "Mock adapters"],
      "input_artifacts": ["hearthphoenix/wrappers/daemon_wrapper.py"],
      "outputs": ["tests/test_daemon_wrapper.py"],
      "output_artifacts": ["tests/test_daemon_wrapper.py"],
      "dependencies": ["(daemon-wrapper).(build-wrapper)"],
      "estimated_effort": {
        "relative_size": "M",
        "token_estimate": 700,
        "notes": "Orchestrator tests with mocked dependencies"
      },
      "acceptance_criteria": [
        "Test: start spawns daemon, starts backend, starts frontends",
        "Test: stop kills daemon, stops all adapters",
        "Test: status includes daemon PID, state, frontend states, backend health, file monitor health",
        "Test: toggle_frontend disables/enables individual frontend",
        "Test: crash loop detection escalates to unrecoverable [0.3.0: unrecoverable replaced by quarantined, which reprobes; spec_v1.0.0 5.2.17]",
        "Test: state transitions: cold -> running -> degraded -> unrecoverable [0.3.0: unrecoverable replaced by quarantined, which reprobes; spec_v1.0.0 5.2.17]",
        "Test: health aggregation — backend health drives state, frontend health is advisory"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": true,
        "blocked_by_external_dependency": false,
        "notes": "Can run in parallel with registry and translation tests."
      }
    },
    {
      "id": "(testing).(integration).(test-real-daemon)",
      "queue_id": "testing",
      "phase": "phase-2-complete",
      "subsystem": "integration",
      "component": "test-real-daemon",
      "name": "Integration test with real echo daemon",
      "description": "Write an end-to-end integration test that spawns a real daemon process (simple echo server), wraps it with DaemonWrapper using multiple frontends (HTTP + Socket + CLI), and verifies messages flow correctly through all frontends. Also test passthrough mode, queue overflow, and file monitor.",
      "inputs": ["DaemonWrapper", "All adapters", "FileHealthMonitor", "conftest fixtures"],
      "input_artifacts": [
        "hearthphoenix/wrappers/daemon_wrapper.py",
        "tests/integration/conftest.py"
      ],
      "outputs": ["tests/integration/test_daemon_wrapper_integration.py"],
      "output_artifacts": ["tests/integration/test_daemon_wrapper_integration.py"],
      "dependencies": [
        "(daemon-wrapper).(build-wrapper)",
        "(testing).(unit).(test-adapters)"
      ],
      "estimated_effort": {
        "relative_size": "L",
        "token_estimate": 1000,
        "notes": "Real processes, real ports, real message flow"
      },
      "acceptance_criteria": [
        "Test: echo daemon wrapped with HTTP+Socket+CLI frontends",
        "Test: health check via all 3 frontends returns healthy",
        "Test: message sent via HTTP frontend reaches daemon and response returns",
        "Test: message sent via Socket frontend reaches daemon and response returns",
        "Test: message sent via CLI frontend reaches daemon and response returns",
        "Test: passthrough mode (Socket->Socket) skips structural transform",
        "Test: toggle_frontend disables HTTP, HTTP calls fail, Socket still works",
        "Test: queue overflow returns error Message",
        "Test: file monitor reports correct health based on heartbeat file",
        "Test: daemon crash triggers crash loop detection and recovery",
        "Test: stop cleans up all ports and processes",
        "All integration tests clean up properly (use conftest fixture pattern)"
      ],
      "metadata": {
        "requires_human_input": false,
        "can_run_in_parallel": false,
        "blocked_by_external_dependency": false,
        "notes": "Final validation — must pass before declaring feature complete."
      }
    }
  ],
  "edges": [
    {
      "from": "(protocol-core).(message).(define-message)",
      "to": "(protocol-core).(adapter-abc).(define-adapter)",
      "reason": "InterfaceAdapter.send() uses Message type in signature"
    },
    {
      "from": "(protocol-core).(adapter-abc).(define-adapter)",
      "to": "(adapters-phase-1).(socket).(build-socket-adapter)",
      "reason": "SocketAdapter implements InterfaceAdapter ABC"
    },
    {
      "from": "(protocol-core).(adapter-abc).(define-adapter)",
      "to": "(adapters-phase-1).(http).(build-http-adapter)",
      "reason": "HttpAdapter implements InterfaceAdapter ABC"
    },
    {
      "from": "(adapters-phase-1).(socket).(build-socket-adapter)",
      "to": "(translation-spike).(translator).(build-translator-spike)",
      "reason": "MessageTranslator needs SocketAdapter for conversion registry"
    },
    {
      "from": "(adapters-phase-1).(http).(build-http-adapter)",
      "to": "(translation-spike).(translator).(build-translator-spike)",
      "reason": "MessageTranslator needs HttpAdapter for conversion registry"
    },
    {
      "from": "(translation-spike).(translator).(build-translator-spike)",
      "to": "(translation-spike).(engine).(build-engine-spike)",
      "reason": "TranslationEngine uses MessageTranslator for conversions"
    },
    {
      "from": "(translation-spike).(engine).(build-engine-spike)",
      "to": "(integration-spike).(test-real-daemon-spike)",
      "reason": "Integration test needs TranslationEngine to route messages"
    },
    {
      "from": "(integration-spike).(test-real-daemon-spike)",
      "to": "(policies).(health-aggregation).(define-policy)",
      "reason": "Policies defined after spike validates architecture"
    },
    {
      "from": "(integration-spike).(test-real-daemon-spike)",
      "to": "(policies).(queue-overflow).(define-policy)",
      "reason": "Policies defined after spike validates architecture"
    },
    {
      "from": "(integration-spike).(test-real-daemon-spike)",
      "to": "(adapters-phase-2).(cli).(build-cli-adapter)",
      "reason": "Remaining adapters built after spike validates ABC"
    },
    {
      "from": "(integration-spike).(test-real-daemon-spike)",
      "to": "(adapters-phase-2).(pipe).(build-pipe-adapter)",
      "reason": "Remaining adapters built after spike validates ABC"
    },
    {
      "from": "(integration-spike).(test-real-daemon-spike)",
      "to": "(adapters-phase-2).(file-monitor).(build-file-health-monitor)",
      "reason": "FileHealthMonitor built after spike validates architecture"
    },
    {
      "from": "(protocol-core).(adapter-abc).(define-adapter)",
      "to": "(adapters-phase-2).(cli).(build-cli-adapter)",
      "reason": "CliAdapter implements InterfaceAdapter ABC"
    },
    {
      "from": "(protocol-core).(adapter-abc).(define-adapter)",
      "to": "(adapters-phase-2).(pipe).(build-pipe-adapter)",
      "reason": "PipeAdapter implements InterfaceAdapter ABC"
    },
    {
      "from": "(adapters-phase-1).(socket).(build-socket-adapter)",
      "to": "(adapters-phase-2).(package).(adapters-init)",
      "reason": "All adapters must exist before package init"
    },
    {
      "from": "(adapters-phase-1).(http).(build-http-adapter)",
      "to": "(adapters-phase-2).(package).(adapters-init)",
      "reason": "All adapters must exist before package init"
    },
    {
      "from": "(adapters-phase-2).(cli).(build-cli-adapter)",
      "to": "(adapters-phase-2).(package).(adapters-init)",
      "reason": "All adapters must exist before package init"
    },
    {
      "from": "(adapters-phase-2).(pipe).(build-pipe-adapter)",
      "to": "(adapters-phase-2).(package).(adapters-init)",
      "reason": "All adapters must exist before package init"
    },
    {
      "from": "(adapters-phase-2).(package).(adapters-init)",
      "to": "(translation-engine).(translator).(extend-translator)",
      "reason": "MessageTranslator needs all adapter types for conversion registry"
    },
    {
      "from": "(translation-engine).(translator).(extend-translator)",
      "to": "(translation-engine).(engine).(finalise-engine)",
      "reason": "TranslationEngine uses MessageTranslator for conversions"
    },
    {
      "from": "(translation-engine).(engine).(finalise-engine)",
      "to": "(registry).(build-registry)",
      "reason": "InterfaceRegistry uses TranslationEngine for message routing"
    },
    {
      "from": "(policies).(queue-overflow).(define-policy)",
      "to": "(registry).(build-registry)",
      "reason": "InterfaceRegistry wires queue overflow policy into frontends"
    },
    {
      "from": "(registry).(build-registry)",
      "to": "(daemon-wrapper).(build-wrapper)",
      "reason": "DaemonWrapper owns an InterfaceRegistry"
    },
    {
      "from": "(adapters-phase-2).(file-monitor).(build-file-health-monitor)",
      "to": "(daemon-wrapper).(build-wrapper)",
      "reason": "DaemonWrapper optionally owns a FileHealthMonitor"
    },
    {
      "from": "(policies).(health-aggregation).(define-policy)",
      "to": "(daemon-wrapper).(build-wrapper)",
      "reason": "DaemonWrapper applies health aggregation policy"
    },
    {
      "from": "(daemon-wrapper).(build-wrapper)",
      "to": "(daemon-wrapper).(package).(wrappers-init)",
      "reason": "Package init exports DaemonWrapper"
    },
    {
      "from": "(daemon-wrapper).(package).(wrappers-init)",
      "to": "(supervisor-integration).(wrap-extension).(extend-wrap)",
      "reason": "Supervisor.wrap_daemon() needs DaemonWrapper importable"
    },
    {
      "from": "(protocol-core).(message).(define-message)",
      "to": "(testing).(unit).(test-protocol)",
      "reason": "Test the Message type after it's defined"
    },
    {
      "from": "(adapters-phase-2).(package).(adapters-init)",
      "to": "(testing).(unit).(test-adapters)",
      "reason": "All adapters must exist before testing them"
    },
    {
      "from": "(translation-engine).(engine).(finalise-engine)",
      "to": "(testing).(unit).(test-translation)",
      "reason": "TranslationEngine must exist before testing"
    },
    {
      "from": "(testing).(unit).(test-adapters)",
      "to": "(testing).(unit).(test-translation)",
      "reason": "Translation tests need working adapter fixtures from adapter tests"
    },
    {
      "from": "(registry).(build-registry)",
      "to": "(testing).(unit).(test-registry)",
      "reason": "InterfaceRegistry must exist before testing"
    },
    {
      "from": "(adapters-phase-2).(file-monitor).(build-file-health-monitor)",
      "to": "(testing).(unit).(test-health-monitor)",
      "reason": "FileHealthMonitor must exist before testing"
    },
    {
      "from": "(daemon-wrapper).(build-wrapper)",
      "to": "(testing).(unit).(test-daemon-wrapper)",
      "reason": "DaemonWrapper must exist before testing"
    },
    {
      "from": "(daemon-wrapper).(build-wrapper)",
      "to": "(testing).(integration).(test-real-daemon)",
      "reason": "Integration tests need DaemonWrapper"
    },
    {
      "from": "(testing).(unit).(test-adapters)",
      "to": "(testing).(integration).(test-real-daemon)",
      "reason": "Integration tests reuse adapter test patterns"
    }
  ],
  "artifacts": [
    {
      "id": "wrappers-protocol",
      "path": "hearthphoenix/wrappers/protocol.py",
      "description": "Message dataclass (with version), InterfaceDirection enum",
      "type": "code",
      "produced_by": ["(protocol-core).(message).(define-message)"],
      "consumed_by": [
        "(protocol-core).(adapter-abc).(define-adapter)",
        "(translation-spike).(translator).(build-translator-spike)",
        "(testing).(unit).(test-protocol)"
      ]
    },
    {
      "id": "wrappers-adapters-base",
      "path": "hearthphoenix/wrappers/adapters/base.py",
      "description": "InterfaceAdapter ABC with send(timeout)",
      "type": "code",
      "produced_by": ["(protocol-core).(adapter-abc).(define-adapter)"],
      "consumed_by": [
        "(adapters-phase-1).(socket).(build-socket-adapter)",
        "(adapters-phase-1).(http).(build-http-adapter)",
        "(adapters-phase-2).(cli).(build-cli-adapter)",
        "(adapters-phase-2).(pipe).(build-pipe-adapter)",
        "(registry).(build-registry)"
      ]
    },
    {
      "id": "wrappers-translation-engine",
      "path": "hearthphoenix/wrappers/translation_engine.py",
      "description": "TranslationEngine + MessageTranslator (final)",
      "type": "code",
      "produced_by": [
        "(translation-spike).(translator).(build-translator-spike)",
        "(translation-spike).(engine).(build-engine-spike)",
        "(translation-engine).(translator).(extend-translator)",
        "(translation-engine).(engine).(finalise-engine)"
      ],
      "consumed_by": [
        "(registry).(build-registry)",
        "(daemon-wrapper).(build-wrapper)",
        "(testing).(unit).(test-translation)"
      ]
    },
    {
      "id": "wrappers-interface-registry",
      "path": "hearthphoenix/wrappers/interface_registry.py",
      "description": "InterfaceRegistry class",
      "type": "code",
      "produced_by": ["(registry).(build-registry)"],
      "consumed_by": [
        "(daemon-wrapper).(build-wrapper)",
        "(testing).(unit).(test-registry)"
      ]
    },
    {
      "id": "wrappers-daemon-wrapper",
      "path": "hearthphoenix/wrappers/daemon_wrapper.py",
      "description": "DaemonWrapper orchestrator",
      "type": "code",
      "produced_by": ["(daemon-wrapper).(build-wrapper)"],
      "consumed_by": [
        "(daemon-wrapper).(package).(wrappers-init)",
        "(supervisor-integration).(wrap-extension).(extend-wrap)",
        "(testing).(unit).(test-daemon-wrapper)",
        "(testing).(integration).(test-real-daemon)"
      ]
    },
    {
      "id": "wrappers-health-monitor",
      "path": "hearthphoenix/wrappers/health_monitor.py",
      "description": "FileHealthMonitor class",
      "type": "code",
      "produced_by": ["(adapters-phase-2).(file-monitor).(build-file-health-monitor)"],
      "consumed_by": [
        "(daemon-wrapper).(build-wrapper)",
        "(testing).(unit).(test-health-monitor)"
      ]
    },
    {
      "id": "hearthphoenix-supervisor-modified",
      "path": "hearthphoenix/supervisor.py",
      "description": "Supervisor with wrap_worker() and wrap_daemon()",
      "type": "code",
      "produced_by": ["(supervisor-integration).(wrap-extension).(extend-wrap)"]
    },
    {
      "id": "test-wrappers-protocol",
      "path": "tests/test_wrappers_protocol.py",
      "description": "Unit tests for Message and InterfaceDirection",
      "type": "test",
      "produced_by": ["(testing).(unit).(test-protocol)"]
    },
    {
      "id": "test-wrappers-adapters",
      "path": "tests/test_wrappers_adapters/",
      "description": "Unit tests for all 4 adapters",
      "type": "test",
      "produced_by": ["(testing).(unit).(test-adapters)"],
      "consumed_by": ["(testing).(unit).(test-translation)", "(testing).(integration).(test-real-daemon)"]
    },
    {
      "id": "test-translation-engine",
      "path": "tests/test_translation_engine.py",
      "description": "Unit tests for TranslationEngine and MessageTranslator",
      "type": "test",
      "produced_by": ["(testing).(unit).(test-translation)"]
    },
    {
      "id": "test-interface-registry",
      "path": "tests/test_interface_registry.py",
      "description": "Unit tests for InterfaceRegistry",
      "type": "test",
      "produced_by": ["(testing).(unit).(test-registry)"]
    },
    {
      "id": "test-health-monitor",
      "path": "tests/test_health_monitor.py",
      "description": "Unit tests for FileHealthMonitor",
      "type": "test",
      "produced_by": ["(testing).(unit).(test-health-monitor)"]
    },
    {
      "id": "test-daemon-wrapper",
      "path": "tests/test_daemon_wrapper.py",
      "description": "Unit tests for DaemonWrapper",
      "type": "test",
      "produced_by": ["(testing).(unit).(test-daemon-wrapper)"]
    },
    {
      "id": "test-daemon-wrapper-integration",
      "path": "tests/integration/test_daemon_wrapper_integration.py",
      "description": "Integration tests with real echo daemon",
      "type": "test",
      "produced_by": ["(testing).(integration).(test-real-daemon)"]
    }
  ],
  "metadata": {
    "total_tasks": 25,
    "total_relative_size_distribution": { "S": 9, "M": 13, "L": 3 },
    "total_estimated_tokens": 13400,
    "phases": {
      "phase-1-spike": {
        "tasks": 6,
        "estimated_tokens": 4000,
        "goal": "Validate ABC, passthrough semantics, and threading model"
      },
      "phase-2-complete": {
        "tasks": 19,
        "estimated_tokens": 9400,
        "goal": "Ship complete wrappers subpackage with full test coverage"
      }
    },
    "critical_path_task_ids": [
      "(protocol-core).(message).(define-message)",
      "(protocol-core).(adapter-abc).(define-adapter)",
      "(adapters-phase-1).(socket).(build-socket-adapter)",
      "(adapters-phase-1).(http).(build-http-adapter)",
      "(translation-spike).(translator).(build-translator-spike)",
      "(translation-spike).(engine).(build-engine-spike)",
      "(integration-spike).(test-real-daemon-spike)",
      "(adapters-phase-2).(cli).(build-cli-adapter)",
      "(adapters-phase-2).(pipe).(build-pipe-adapter)",
      "(adapters-phase-2).(package).(adapters-init)",
      "(translation-engine).(translator).(extend-translator)",
      "(translation-engine).(engine).(finalise-engine)",
      "(registry).(build-registry)",
      "(daemon-wrapper).(build-wrapper)",
      "(daemon-wrapper).(package).(wrappers-init)",
      "(supervisor-integration).(wrap-extension).(extend-wrap)"
    ],
    "critical_path_task_count": 16,
    "parallelizable_task_groups": [
      {
        "group_id": "adapters-phase-1-parallel",
        "description": "Socket and HTTP adapters can be built simultaneously once the ABC is defined",
        "task_ids": [
          "(adapters-phase-1).(socket).(build-socket-adapter)",
          "(adapters-phase-1).(http).(build-http-adapter)"
        ]
      },
      {
        "group_id": "adapters-phase-2-parallel",
        "description": "CLI, Pipe, and FileHealthMonitor can be built simultaneously after spike",
        "task_ids": [
          "(adapters-phase-2).(cli).(build-cli-adapter)",
          "(adapters-phase-2).(pipe).(build-pipe-adapter)",
          "(adapters-phase-2).(file-monitor).(build-file-health-monitor)"
        ]
      },
      {
        "group_id": "policies-parallel",
        "description": "Health aggregation and queue overflow policies can be defined in parallel",
        "task_ids": [
          "(policies).(health-aggregation).(define-policy)",
          "(policies).(queue-overflow).(define-policy)"
        ]
      },
      {
        "group_id": "unit-tests-parallel",
        "description": "Unit tests for protocol, registry, health monitor, and daemon-wrapper can run in parallel",
        "task_ids": [
          "(testing).(unit).(test-protocol)",
          "(testing).(unit).(test-registry)",
          "(testing).(unit).(test-health-monitor)",
          "(testing).(unit).(test-daemon-wrapper)"
        ]
      }
    ],
    "assumptions": [
      "Python 3.10+ stdlib only for HTTP adapter (http.server.ThreadingHTTPServer)",
      "Existing WorkerLifecycle, CrashLoopDetector, and SnapshotManager remain stable",
      "Existing Transport implementations can be referenced for adapter patterns but are not modified",
      "All tests use pytest with existing conftest fixtures",
      "Unix domain sockets available on test runners (Linux/macOS CI)",
      "No new external dependencies (stdlib only for adapters)"
    ],
    "notes": "Phase 1 (spike) has 6 tasks / ~4K tokens. Phase 2 (complete) has 19 tasks / ~9.4K tokens. Total ~13.4K tokens. Adapter tasks include 50% overrun buffer for shutdown/teardown/draining complexity. The design is purely additive — no existing files are modified except supervisor.py (new entry points) and __init__.py (exports). 'All existing tests pass' is a CI gate, not a discrete task."
  }
}
