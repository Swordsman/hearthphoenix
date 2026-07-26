# Session Handoff — 2026-07-26 (cbtdag pre-dispatch checkpoint)

Deliberate breakpoint: all 26 work orders are generated and committed, **no worker
has been dispatched**, and the remaining decisions are Joe's. Resume by reading this
file, then the Open Decisions section, then ask Joe which direction.

## Repo state

- `hearthphoenix` @ `master`. Was **35 commits behind** origin at session start —
  pulled. Then +3 local commits (AGENTS.md principle, prior handoff, this work).
- `pisces` @ `master` was **16 commits behind** origin — fast-forwarded to `928b8fe`.
  This was load-bearing; see The pisces Correction below.
- **No CI exists** in hearthphoenix (`.github/workflows/` absent). The only
  verification is whoever runs pytest locally.
- Baseline: `python3 -m pytest tests/` → **292 passed** after the pisces pull.
  Use `python3`, NOT `.venv/bin/python` — the checked-in `.venv` has no pytest.

## What is ready to build

`design/fleet-integration-cycle-dag.json` — cbtdag v2.0, `validated` mode, reconciled
to design spec commit `b39a342` (16 wash passes). Verified this session:

- 26 tasks / 10 chunks / 5 queues / 43 contracts
- 25 boundary contracts, **all frozen**, **all with ≥2 fixtures** (25 happy-path +
  25 error-case, exactly the skill's floor) → Phase 1 contract verification passes
- 18 internal contracts, provisional (they sequence tasks inside chunks)
- 17 semantic conventions in `metadata.conventions` with `applies_to` scoping —
  substantive ones (service-scoped monotonic generation, status model,
  single-restart-authority, reconcile-on-connect)
- Contract archive: empty. **0/43 replay hits** — nothing is free, but this build
  seeds the archive for every future project.

### Work orders: generated, not hand-written

`tools/gen_work_orders.py` → `design/.cbtdag/work-orders/{task_id}.md` (26 files,
~310KB). **Regenerate freely and for free:**

```bash
python3 tools/gen_work_orders.py design/fleet-integration-cycle-dag.json
```

This was the right call and should stay the pattern: work orders are deterministic
assembly from dag.json, not authorship. It cost zero context to produce them, and
when a false claim got baked into all 26 (see below), the fix was one edit plus a
regenerate instead of 26 rewrites. Contract hashes are imported from
`cbtdag-cli.py`'s `compute_contract_hash` so they match what `archive-lookup` will
search for.

Each work order is self-contained per `work_order_template.md`: task + acceptance
criteria + provides/requires contracts with full signatures, invariants,
side-effects and fixtures + applicable conventions + testing requirements + write
safety (3 tasks touch existing files) + chunk context + reporting protocol. A worker
needs nothing else — not the DAG, not the design spec.

### Waves (derived, not stored in the DAG)

An edge blocks only if its contract is `internal`, or the consumer sits in a chunk
whose `readiness_gate` is `sequential_ready` (`integration`, `docs`). Frozen
boundary contracts never block — that is what freezing buys.

W1: 9 tasks · W2: 10 · W3: 3 (the hard core) · W4: 3 · W5: 1

Critical path (6): `bootstrap.state-generation` → `pgroup-signals` →
`respawn-fifo-env` → `integration.deathmatrix` → `integration.invariants` →
`docs.reconcile.all`.

`bootstrap.state-generation` (W1) is the highest-leverage single task: 9 boundary
contracts reconcile against its state-file schema. `docs.reconcile.all` computes to
W4 but should run **last**, after integration verification, so it reconciles against
reality.

Visual (graph + wave/allocation table):
https://claude.ai/code/artifact/4e66c78e-e3aa-4925-9fd8-7387f391a237
(Note: its "Read before dispatch" panel still states the retracted pisces
diagnosis — republish from the same file path to fix.)

### Proposed allocation (Joe approved, but see Open Decisions #2)

- **Claude (9):** state-generation, lifecycle.proxy, pgroup-signals, selfrestart.e2e,
  health.core, all 3 of W3, deathmatrix, invariants
- **ds pro (9):** lockfile, launch-meta-mutex, health.probes, io.registry,
  owner-lock, status-views, shutdown-health-agg, io.enforcement, handle.cas-api
- **kimi (8):** cli.entry-dispatcher, herd.method-schemas, selfrestart.example,
  cli.subcommands-fleet, cli.subcommands-mcp-herd, herd.server, reconcile.all

Principle: Claude takes anything where plausible-looking wrong code still passes
tests — races, CAS, signals, process groups.

## The pisces correction (read this before re-diagnosing anything)

I reported that hearthphoenix's s-expr layer was written against a **hallucinated**
pisces API, and that 16 tests had never executed. **That was wrong.** Root cause was
a stale local pisces checkout, 16 commits behind, missing `IOConfig` and
`builtin_allowlist`. Fast-forwarding pisces made all 16 tests pass with zero changes
to hearthphoenix. Fable's code was correct; it was written in a cloud session whose
pisces clone was current.

Two memories were written for this (see the project memory dir):
`fetch-before-any-git-history-claim`, `editable-install-checkout-is-runtime-state`.

Retracted along with it: the claim that the least-privilege story was fiction.
`IOConfig(sandbox_root=None)` and `builtin_allowlist=` are both real pisces APIs and
pisces even has a GOTCHAS commit (`a166a86`) documenting them. Stages 2/3 of adaptive
translation appear sound.

**Genuine residue** (small, still open): `pyproject.toml` records no minimum pisces
version, so nothing declares which pisces commit the s-expr layer requires. The
`_require_pisces()` error message says "not installed" when the real condition is
often "too old."

## Open Decisions — all four are Joe's, none are blocking-blocked

1. **Comm channel to Kimi swarm.** Joe wants work orders shipped as aimpack
   containers to Kimi on Moonshot (Linux cloud containers, real network egress), plus
   a paired skill on each side so kimi can reach the build manager over
   socket/REST/websocket/MCP. **CastleHeck webserver exists** and is Joe's
   public-facing host — he was working on a skill sync hub there on 2026-07-25. There
   is a `mcp__claude_ai_CastleHeck__*` MCP server available in-session (shell_exec,
   python_exec, remote_shell, peers, route, job, inference). My recommendation was to
   run W1 through the local `kimi-code` subscription (filesystem, no channel needed)
   and design the swarm channel as its own cycle once a work order has round-tripped
   once. Joe said he has "a few ideas, a few potential directions" and wants to weigh
   options — **this is the conversation to have on resume.**
2. **Kimi K3 changes the allocation.** K3 released, reportedly Fable-class. My split
   assumed K2-class kimi = mechanical tier only. If K3 is that good, it can take real
   W3 work and cut the expensive tier substantially. Two dispatch paths exist and are
   different: Joe's `kimi-code` subscription (local, regular K3) vs Moonshot swarm
   (web UI, needs the aimpack/network setup). Suggested probe: give K3 one W1 job with
   real subtlety (`mech.lifecycle.lockfile` — procid staleness, atexit best-effort)
   and judge the output before committing.
3. **Pause points — never actually answered.** Default I proposed: stop at every wave
   boundary, report, commit, wait. Not confirmed.
4. **Optional chunks.** Joe said build everything, so `io-contracts` (2) and `herd`
   (2) are in. Noted only because they are the droppable ones if scope needs cutting.

## Dispatch mechanics (decided, not yet exercised)

Load the **cbtdag** skill and follow Phase 2 (`executor.md`) on resume; re-brief via
`build_briefing.md` since this counts as resuming after a pause.

Worker observability — never fire-and-forget, one worker per work order:

- Every worker writes `design/.cbtdag/work-orders/{task_id}.result.md` with
  `STATUS: done|stuck`, per-file summary, the real pytest summary line, and any
  contract ambiguity found. The work orders already instruct this.
- `ds` workers get the output pipes so reasoning and spend stay visible:
  `ds --session S.jsonl -m flash --persist off --max-turns 200 --out O --think-out T
  --usage-out U --raw R --context <work-order>.md "<task>"`. Never `capture_output`.
- The work-order folder doubles as the comm channel: a `NOTES.md` a worker checks
  lets the executor say "stop, we need to talk" with no infrastructure.
- 9 concurrent W1 workers share one working tree. Every work order declares
  **Artifacts you own (write only these)** and the chunking is near file-disjoint
  (bootstrap.py / lockfile.py / bootstrap_lifecycle.py / fleet.py / fleet_health.py /
  cli.py / mcp_schema.py / wrappers/ / examples/). Chosen over 9 git worktrees
  deliberately — disjoint files beat a 9-way merge. Commit at each wave boundary.
- Worker failure → load `worker_autonomy.md` FIRST. Ask the worker what happened
  before re-dispatching; suspect the contract before the worker. Never fix a
  worker's job yourself.

## Do not repeat

- Do not `init` the DAG state yet (`cbtdag-cli.py init`) — no worker has run, and
  Open Decisions 1–3 may change dispatch. State is currently NOT INITIALIZED.
- The cbtdag CLI is **missing** commands `executor.md` assumes: `task-contracts`,
  `task-stubs`, `chunk-status`, and any stub generation. Working: `contract-hash`,
  `replay-report`, `contracts`, `contract`, `chunks`, `chunk`, `chunk-ready`,
  `parallel-ready` (post-init), plus tdag inherited. `gen_work_orders.py` reads
  dag.json directly and needs none of the missing ones.
- Mode is `validated`, not `enforced`: **no stubs are generated for anyone.** Workers
  implement against contract signatures, and a boundary mismatch surfaces at
  integration verification rather than against a stub harness. Worth reconsidering
  given 17 of 26 tasks go to non-Claude workers whose only verification is their own
  self-report, and there is no CI to catch a bad one.
- Bash working directory persists between calls in this harness. A `cd` into
  `design/.cbtdag/work-orders` made a later `git status` report nonsense paths.
