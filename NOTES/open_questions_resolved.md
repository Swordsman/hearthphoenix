# Resolved: PLAN.md Open Questions

These three open questions from the bottom of `PLAN.md` are now decided.
Incorporate into README under a "Design Decisions" or "Philosophy" section.

---

## 1. Contract enforcement level

**Decision: runtime-only, opt-in.**

HearthPhoenix meets you where you are. The `@contract` decorator is voluntary —
if you declare contracts and play by the rules, you get stronger guarantees. If
you don't, nothing breaks; operations just get `NOT_SUPPORTED` or `BEST_EFFORT`
instead of `GUARANTEED`. No mypy protocol enforcement, no forced compliance.

This is consistent with the downgrade logic: absence of a declaration is not a
failure, it's information.

---

## 2. Grandparent hotswap

**Decision: desirable, deferred.**

A meta-supervisor that owns the supervisor process the same way the supervisor
owns the worker is a natural extension of the existing architecture — the
supervisor is already injection-based and swappable, so the pattern repeats one
level up cleanly. Worth building eventually, out of scope for current phases.

---

## 3. Cross-platform

**Decision: Unix-first, Windows later if needed.**

Nearly everyone running HearthPhoenix will be on Linux or WSL. The core
primitives (domain sockets, SIGTERM, inotify) are Unix-native. Python's
cross-platform nature means a port is straightforward later if there's demand,
but it's an afterthought, not a requirement. No Windows-compatibility shims in
current implementation.
