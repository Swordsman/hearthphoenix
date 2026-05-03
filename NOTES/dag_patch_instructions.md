# DAG Patch Instructions — Phase 2

Claude reviewed `dag.json` and found four issues. Patch these before executing.

---

## 1. `@contract` decorator API mismatch — BLOCKING

The checklist examples use string arguments:
```python
@contract("stop")
@contract("health_check")
```

The DAG specifies enum arguments throughout:
```python
@contract(Operation.STOP)
@contract(Operation.HEALTH_CHECK)
```

**The enum version wins.** It's typo-proof and aligns with the Operation enum being a first-class type in this design. Update all acceptance criteria, descriptions, and test cases that reference the string form to use the enum form. Also update the `contract-decorator` task's acceptance criteria — the TypeError check should read "Raises TypeError if argument is not an Operation enum value" (already correct there, just make sure the test fixtures use enum values throughout).

---

## 2. Subprocess verifier timeout unspecified — BLOCKING

`(runtime-verification).(verifier).(contract-verifier)` says "Verifier handles timeouts on hung contracts" but doesn't specify the timeout value or whether it's configurable.

Add to that task's acceptance criteria:
- Default timeout is `5.0` seconds per contract
- Timeout is configurable via `ContractVerifier(timeout: float = 5.0)`
- A contract that exceeds the timeout is marked unverified with `error="timeout"`

Without this, Kimi will pick an arbitrary value that will be wrong in practice.

---

## 3. Cache invalidation limitation — non-blocking, needs a note

`(runtime-verification).(cache).(verified-cache)` uses SHA256 of the worker file as the cache key. This is correct but shallow: if the worker imports other modules, changes to those modules won't invalidate the cache.

Add to that task's metadata notes:
> "Cache key is worker file hash only — imported module changes do not invalidate. This is a known limitation; document it in a comment in the implementation."

No behavior change needed now. Just make sure it's documented in the code so it's not a surprise later.

---

## 4. `test-declaration` dependency is tighter than necessary — minor

`(testing).(contracts).(test-declaration)` lists `(runtime-verification).(downgrade).(downgrade-integration)` as a dependency, but the tests in that task only need the WorkerContract/decorator/verifier stack — not the full downgrade wiring.

The correct minimal dependency is `(runtime-verification).(verifier).(contract-verifier)`.

This doesn't block anything in practice since tests run last anyway, but it's inaccurate and could cause confusion if the DAG executor tries to parallelize. Update the dependency list for that task.

---

## After patching

Bring the updated `dag.json` back to Claude for a final look before execution.
