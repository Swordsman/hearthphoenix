# Resolved: PLAN.md Open Questions

These three open questions from the bottom of `PLAN.md` are now decided. The decisions are
reflected in `readme-docs/ARCHITECTURE.md` ("Key design decisions") and `AGENTS.md`.

Status note (2026-12-22, version 0.3.0): question 1 now reads `UNKNOWN` for undeclared
operations (decision C3), and question 2 is answered (see below).

---

## 1. Contract enforcement level

**Decision: runtime-only, opt-in.**

HearthPhoenix meets you where you are. The `@contract` decorator is voluntary —
if you declare contracts and play by the rules, you get stronger guarantees. If
you don't, nothing breaks; operations get guarantees from the capability scan
(`BEST_EFFORT`, `NOT_SUPPORTED` or `UNKNOWN`) instead of `GUARANTEED`, and an
undeclared operation's verified guarantee is `UNKNOWN`, meaning not checked. No mypy protocol enforcement, no forced compliance.

This is consistent with the downgrade logic: absence of a declaration is not a
failure, it's information.

---

## 2. Grandparent hotswap

**Original decision (2026-07): desirable, deferred.**

A meta-supervisor that owns the supervisor process the same way the supervisor
owns the worker is a natural extension of the existing architecture: the
supervisor is already injection-based and swappable, so the pattern repeats one
level up cleanly.

**Answered (fleet integration cycle, built in 0.3.0): hold mode plus plain nesting.**
A Supervisor using `BootstrapLifecycle` runs its worker under a hold-mode bootstrap,
stays the only restart authority, and its worker survives the Supervisor's own
restarts (adoption by config hash). The Supervisor process itself can run as an
auto-mode fleet service under its own bootstrap. No separate grandparent hotswap
mechanism is built or planned.

---

## 3. Cross-platform

**Decision: Unix-first, Windows later if needed.**

Nearly everyone running HearthPhoenix will be on Linux or WSL. The core
primitives (domain sockets, SIGTERM, inotify) are Unix-native. Python's
cross-platform nature means a port is straightforward later if there's demand,
but it's an afterthought, not a requirement. The bootstrap and fleet layers use
Linux-only features (`PR_SET_CHILD_SUBREAPER`, `/proc` start times); other
platforms are best effort.
