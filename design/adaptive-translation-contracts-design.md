# Design — Adaptive Interface Translation via I/O Contracts + JIT s-expr Transforms

**Status:** 📝 Design / proposal — supersedes the wire-serialization sketch in
`interface-translation-design.md` §3.3 for the *translation* concern only. The
adapter/registry/wrapper structure in that doc still stands.

**Scope:** How protocol translation between frontend and backend adapters should
actually work, given that (a) the original `MessageTranslator` was scaffolding
that was never implemented, and (b) each adapter already self-serializes its
canonical `Message` inside `send()`. Proposes per-adapter I/O contracts plus a
JIT, s-expr-driven transform layer with a prebuilt stdlib of common adaptations.

---

## 1. Motivation

The wrapping layer exposes one daemon through multiple frontend protocols
(HTTP, socket, CLI, pipe) and translates between each frontend and the daemon's
native backend protocol. The `TranslationEngine.route()` path has two modes:

- **Passthrough** — same protocol on both sides: forward the `Message`.
- **Translated** — different protocols: adapt the `Message` for the backend.

The translated path was originally coded as a `from_message()`→`to_message()`
wire round-trip, which (1) duplicated the serialization each adapter already
does in `send()`, and (2) crashed on mismatched pairs because adapter wire
formats differ in Python type (bytes vs str vs dict). That round-trip was
removed; the engine now forwards the canonical `Message` and applies a
`Message → Message` transform at the `translate()` seam (identity until a
transform is registered). See `translation_engine.py`.

**The real translation feature is not yet built.** This doc proposes what to
build into that seam.

## 2. Core idea

Two separate concerns, kept distinct:

1. **I/O contract (validation):** each `InterfaceAdapter` declares the shape of
   the `Message` it accepts (inbound precondition) and emits (outbound
   postcondition), using the existing DbC machinery
   (`@precondition`/`@postcondition`/`@invariant`, `Contract` base). The
   contract *validates*; it does not transform.

2. **Transform (adaptation):** a `Message → Message` structural mapping for a
   `(src_protocol, backend_protocol)` pair, registered at the `translate()`
   seam. The transform *adapts*; it does not validate.

A request flows: frontend inbound-contract → transform → backend
inbound-contract → `backend.send()`. Response flows the reverse.

## 3. JIT s-expr transforms

Transforms (and optionally contract predicates) are expressed as s-expressions
drawn from a **prebuilt stdlib of common adaptations** (e.g. rename-field,
lift-http-path-to-action, coerce-types, wrap/unwrap-envelope, drop-field),
composed per protocol pair, and evaluated by **pisces** (the s-expr / regex /
Turing-complete evaluator). This makes adaptation open-ended and runtime-
customizable rather than hardcoded — and is a natural first real consumer for
pisces, aligning with the planned Hy→pisces swap.

**Two hard requirements:**

- **Compile-and-cache, never re-parse per message.** Content-address each
  transform by the hash of its s-expr source (the FHI content-addressing
  pattern). The hot path runs compiled/cached code keyed by that hash.
- **Contract-gate every transform output.** A Turing-complete evaluator on the
  message path is arbitrary code at the I/O boundary. Guard it with a DbC
  postcondition (transform output MUST satisfy the backend's inbound contract)
  plus a per-transform timeout. The contract is the safety net: a bad or
  hostile s-expr cannot corrupt the path because its output is rejected. This
  is the nucleus "absorption policy" idea made concrete.

## 4. How this resolves the queue/backpressure question (old "Finding B")

The bounded-queue drop-oldest overflow policy (`interface-translation-design.md`
§6.5) cannot be wired into the *synchronous* adapter handler
(`adapter.send()` / `_handle_connection` return a response on the same thread)
without inventing response correlation. Under the contract model, **backpressure
becomes a precondition**: an adapter rejects a request when it is over capacity
(precondition fails → error `Message`), with a per-call timeout. The drop-oldest
`BoundedQueue` is not used on the synchronous request path; admission control is
a contract concern. (If a future async/streaming adapter is added, the queue can
return there with correlation IDs.)

## 5. Staging (build order — do NOT build all at once)

1. **Callable seam (DONE in code):** `translate(message, src, backend)` applies
   a registered `Message → Message` Python callable, identity otherwise.
   `register_transform(src, backend, fn)` exists.
2. **pisces eval + cache:** transforms are s-exprs evaluated by pisces; compiled
   once, cached by content hash. Replace the Python callable with the evaluator.
3. **Stdlib + contract gates:** ship the prebuilt s-expr stdlib of common
   transforms; add inbound/outbound I/O contracts to each adapter; gate
   transform output with a postcondition + timeout.
4. **Suggestion / inference (LAST):** given a mismatch between a source contract
   and a backend contract, *propose* a composition of stdlib transforms. Build
   this only after the stdlib it draws from exists and there are real mismatches
   to learn from.

## 6. Integration points

- `TranslationEngine.translate()` — the seam (already in code).
- **pisces** — s-expr evaluator/substrate for transforms.
- **FHI** — content-addressing for the compile-and-cache requirement.
- **hy-proxy eval socket + inotify (HGT)** — runtime injection of new transforms
  into a running wrapper.
- hearthphoenix `Contract` / `@precondition` / `@postcondition` — the I/O
  contract + transform-output gate.

## 7. Open questions

1. Contract predicate language — also s-expr (pisces), or plain Python callables?
2. Where do adapter I/O contracts live — on the adapter class, or registered in
   the registry alongside the adapter?
3. Transform composition order and conflict resolution when multiple stdlib
   transforms apply.
4. Suggestion engine: heuristic matching vs. inference-gated (ask a model)?
5. Cache invalidation for injected transforms (hash of s-expr source is the key;
   what about stdlib version drift?).

---

## 8. Current implementation state (resume point)

Uncommitted changes in the working tree (see `git diff`):

- **`supervisor.py`** — `wrap_daemon()` fixed. It previously referenced
  nonexistent `Capability` members (`SOFT_RESTART`, `STATE_TRANSFER`,
  `GRACEFUL_SHUTDOWN`) and omitted the required `recommendations` field, so it
  raised on every call. Now builds a valid `CapabilityReport(detected=set(),
  missing=set(Capability), guarantee_level=BRUTE_FORCE, risks=[...],
  recommendations=[...])`. Verified it constructs a `DaemonWrapper`.
- **`wrappers/daemon_wrapper.py`** — replaced inline `__import__("threading")`
  (×3) and an inline `import time` with module-level `import threading` /
  `import time`. Style only.
- **`wrappers/translation_engine.py`** — `_translated_route` no longer does the
  crashing `from_message`→`to_message` wire round-trip; it calls
  `translate(message, src, backend)` then `backend.send()`. Added
  `MessageTranslator.translate()` (identity unless a transform is registered)
  and `register_transform()`. The old `to_message`/`from_message` conversion
  functions are KEPT as scaffolding (not dead code — see §1).
- **`tests/test_translation_engine.py`** — replaced
  `test_invalid_translation_returns_error` (asserted the removed crash path)
  with `test_unregistered_pair_forwards_canonical_message` and
  `test_registered_transform_is_applied`.

**Verification:** `pytest tests/ --ignore=tests/integration` → **206 passed**.

## 9. Next steps

1. Review/greenlight this design, then TDAG it (per `PROJECT_STANDARDS.md` build
   process) before implementing stage 2+.
2. Build stage 2 (pisces eval + content-addressed cache) on the existing seam.

## 10. Known issues (captured, not yet fixed)

> Status note (2026-12-22, version 0.3.0): the `readme-docs/` divergences listed below are fixed;
> `readme-docs/API.md` was rewritten against the code and `tests/test_docs_examples.py` checks it.

- **`tests/integration/test_stress.py::test_stress_rapid_updates` hangs.** It
  enters an unbounded worker-restart loop (continuously respawns `worker.py` +
  contract-probe subprocesses) and never terminates; running two suites at once
  made it worse. Hypothesis: the supervisor monitor thread keeps restarting
  under rapid `update()` churn with no terminating bound in the test. Needs a
  focused look — likely a test bug or a missing restart bound. Unrelated to the
  changes in §8.
- **Doc/code divergences in `readme-docs/`** (code is source of truth per
  `PROJECT_STANDARDS.md`):
  - `API.md` / `ARCHITECTURE.md` document a `Message.error: str | None` field;
    actual `protocol.py` `Message` has `action, payload, metadata, version` (no
    `error`). Error is signaled via `action == "error"`.
  - `API.md` documents `TranslationEngine.route(frontend_name: str, message,
    timeout)` and `message_size_limit` ctor param; code is `route(source_adapter,
    message)` with a module-level `MAX_MESSAGE_SIZE`.
  - `API.md` documents `MessageTranslator.translate(message, source_adapter,
    target_adapter)`; the implemented signature is `translate(message, src_type,
    backend_type)` (string protocol types, derived from class name).
  - `API.md` documents `InterfaceRegistry()` no-arg + `get/list_enabled/
    list_all`; code is `InterfaceRegistry(backend)` + `register/enable/disable/
    list_frontends`.
  - `Capability` enum: API.md lists 5 members; code has 6 (adds
    `CONTRACT_DECLARED`).
- **`HttpAdapter` uses `HTTPServer`, not `ThreadingHTTPServer`** as the design
  doc/taskdag specify — serializes concurrent HTTP frontend requests.
- **`CliAdapter` frontend mode** (`_frontend_send`) is a `NOT_IMPLEMENTED`
  placeholder; backend mode works.
