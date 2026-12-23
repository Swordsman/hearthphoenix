# Task: Contract Integration Tests

> Status note (2026-12-22, version 0.3.0): done; `tests/integration/test_contract_integration.py`
> holds these six tests. Test 3 is named `test_undeclared_operation_is_unknown`: undeclared
> operations are `UNKNOWN` ("not checked"), not `NOT_SUPPORTED`, by decision C3 (spec 9.3).
> The grandparent meta-supervisor mentioned at the end was answered by hold-mode bootstraps
> plus nesting (see `NOTES/open_questions_resolved.md`).

## File to create
`tests/integration/test_contract_integration.py`

## Context
The existing integration tests (`test_real_worker.py`, `test_reconfigure.py`,
`test_crash_loop.py`) cover the core supervisor behavior but have zero coverage
of the Phase 2 contract/guarantee system. This file closes that gap.

## Tests to write (5-6 tests)

### 1. `test_contract_verification_on_start`
Spin up a real supervisor with a WorkerContract worker. Assert that:
- `supervisor.status()` includes `per_operation_guarantees`
- At least one operation shows `GUARANTEED` (whichever the worker declares)
- The verified_contracts cache file exists at `~/.hearthphoenix/<worker_hash>/verified_contracts.json`

### 2. `test_unverified_contract_is_best_effort`
Use a WorkerContract worker that declares a contract but whose implementation
raises on verification. Assert that:
- The operation in question shows `BEST_EFFORT` in `status()`
- Not `GUARANTEED` and not `NOT_SUPPORTED`

### 3. `test_undeclared_operation_is_unknown`
Use a WorkerContract worker that declares only some operations. Assert that:
- Declared + verified operations show `GUARANTEED`
- Operations not declared show `UNKNOWN` (decision C3: not checked; originally planned as
  `NOT_SUPPORTED`)

### 4. `test_hotswap_reverifies_contracts`
Start with WorkerContract worker A. Hotswap to WorkerContract worker B (different
implementation, different hash). Assert that:
- Contract verification runs again on the new worker
- `per_operation_guarantees` in `status()` reflects the new worker's contracts
- The cache entry for the old worker hash is not deleted (preserved)
- The cache entry for the new worker hash is created

### 5. `test_runtime_downgrade`
Start a WorkerContract worker that declares `stop`. Then simulate a SIGTERM-ignored
failure (or use whatever the downgrade engine's trigger mechanism is). Assert that:
- `stop` downgrades from `GUARANTEED` to `BEST_EFFORT` in `status()`
- The downgrade persists (survives a status() call after the event)

### 6. `test_non_workercontract_worker_unaffected`
Start a plain (non-WorkerContract) worker. Assert that:
- Supervisor starts normally
- `status()` still works (backward compatible)
- No `per_operation_guarantees` key, or all show `UNKNOWN` — whichever the
  implementation does; just assert it doesn't crash and is consistent

## Notes
- Follow the fixture patterns in `conftest.py` and `test_real_worker.py` for
  spinning up real supervisor + worker processes
- Worker fixtures for these tests will need to be small inline scripts or
  fixtures in conftest — look at how existing integration tests create worker
  scripts to follow the same pattern
- These tests may be slower than unit tests (real processes, real verification
  subprocesses) — mark with `@pytest.mark.integration` if that marker is already
  in use
- Once these pass, hearthphoenix Phase 2 is fully complete and the project can
  be considered done (modulo the deferred grandparent meta-supervisor)
