# HearthPhoenix Phase 2 — Contract System Implementation Checklist

> **Status (2026-07-20): complete.** Everything below is implemented —
> guarantees.py (per-operation matrix), contracts.py (WorkerContract +
> @contract), capabilities.py (AST detection), supervisor integration,
> and the test list is covered by tests/test_contracts.py and
> tests/test_guarantees.py (see test_worker_contract_declaration,
> test_verifier_discovers_and_verifies_contracts, downgrade cases).
> Kept as the original spec record.

> Derived from the full design doc at `~/.kimi/plans/hourman-daken-blade.md`

## Core Goal
Replace monolithic `GuaranteeLevel` (0-4) with a **per-operation guarantee matrix**.

## What to Build

### 1. Per-Operation Guarantee Matrix

**Operations:**
| Operation | Needs | Guarantee if capable |
|-----------|-------|---------------------|
| `start` | Nothing | GUARANTEED |
| `stop` | SIGTERM_HANDLER | BEST_EFFORT or GUARANTEED |
| `restart` | SIGTERM_HANDLER | BEST_EFFORT or GUARANTEED |
| `health_check` | HEALTH_CHECK endpoint | GUARANTEED |
| `hotswap` | HEALTH_CHECK | GUARANTEED |
| `rollback` | None (snapshots always work) | GUARANTEED |
| `state_transfer` | STATE_SERIALIZATION hooks | GUARANTEED |

**Guarantee levels:**
- `GUARANTEED` — we can prove this will work
- `BEST_EFFORT` — we think this will work
- `NOT_SUPPORTED` — we know this won't work
- `UNKNOWN` — we haven't checked

### 2. WorkerContract Declaration API

```python
from hearthphoenix.contracts import WorkerContract

class MyWorkerContract(WorkerContract):
    @contract("stop")
    def graceful_shutdown(self, timeout: float = 5.0) -> bool: ...
    
    @contract("health_check")
    def health(self) -> HealthResult: ...
    
    @contract("state_transfer")
    def serialize(self, path: Path) -> None: ...
    
    @contract("state_transfer")
    def deserialize(self, path: Path) -> None: ...
```

### 3. Runtime Contract Verification

- On first start, supervisor tests each declared contract in isolation
- Verified contracts cached to `~/.hearthphoenix/<worker_hash>/verified_contracts.json`
- Unverified contracts = BEST_EFFORT, not GUARANTEED

### 4. Contract Downgrade Rules

| Detected Failure | Downgrade Action |
|------------------|------------------|
| SIGTERM ignored | `stop` → BEST_EFFORT, remove verified |
| Health timeout | `health_check` → BEST_EFFORT |
| Health 500 error | `health_check` → NOT_SUPPORTED |
| serialize/deserialize raises | `state_transfer` → NOT_SUPPORTED |
| Crash during state transfer | `state_transfer` → NOT_SUPPORTED + alert |

### 5. Files to Create/Modify

- `hearthphoenix/guarantees.py` — Guarantee enum, per-operation matrix
- `hearthphoenix/contracts.py` — Add `WorkerContract`, `@contract` decorator
- `hearthphoenix/supervisor.py` — Integrate contract verification into start/update
- `hearthphoenix/capabilities.py` — Detect `@contract` decorators in AST scan
- `tests/test_contracts.py` — Tests for declaration, verification, downgrade
- `tests/test_guarantees.py` — Tests for guarantee matrix computation

### 6. Tests Needed

- Contract declared + honored → GUARANTEED
- Contract declared + violated → downgraded to BEST_EFFORT
- Contract not declared → NOT_SUPPORTED
- Contract verification cached and reused
- Contract downgrade persists across restarts
- Supervisor.status() shows per-operation guarantees

## Phase 1 Lessons to Apply

- **Delegate everything** — no manual I/O, no head/tail, no peeking
- **Fix while aware** — if a bug is found, fix it immediately
- **Agent shutdown protocol** — every agent must report tool failures
- **No premature "done"** — verify against checklist before declaring complete
- **Correct over fast** — design the contract API properly, don't rush
