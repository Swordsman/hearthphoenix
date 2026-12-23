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
to design spec commit `b39a342` (16 wash passes; stale: the DAG and its work orders say `272ff8d`, and `b39a342` is not in this clone). Verified this session:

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

## DECISIONS MADE 2026-07-27 — these supersede the Open Decisions below

**Dispatch is approved and unblocked. Do not re-litigate any of this; just run it.**

1. **Run continuously. No pause points, no wave-boundary stops.** Joe's words: the
   executor "hands out tasks and has no business doing any oversight on workers who
   haven't failed or completed anyway — in fact it's considered a failure mode if the
   executor DOES try to meddle in the other workers' tasks." This matches
   `worker_autonomy.md` exactly. Dispatch, collect done/stuck, verify at chunk
   boundaries, keep going. Stop only on failure.
2. **Kimi = Moonshot web UI + GitHub plugin.** Joe installed a GitHub plugin for Kimi
   on 2026-07-27, so Kimi is connected to GitHub directly. Delivery is flexible and
   low-stakes: make an aimpack and upload it, or just tell the swarm to clone the repo
   and work. The swarm can use GitHub too. Once the build starts it is essentially
   hands-free.
3. **K3 is trusted — "solid af."** No probe task needed. Reallocate upward: K3 takes
   real subtle work, not just the mechanical tier. Suggested revision (revisable):
   - **Claude (5):** `mech.bootstrap.state-generation` (9 boundaries hang off it),
     `mech.bootstrap.respawn-fifo-env` (CAS + command x state matrix),
     `mech.lifecycle.adoption`, `valid.integration.deathmatrix`,
     `valid.integration.invariants`
   - **K3 (12):** `mech.bootstrap.pgroup-signals`, `mech.lifecycle.proxy`,
     `svc.health.core`, `svc.health.policy`, `valid.selfrestart.e2e`, plus its former
     mechanical tier (all 3 `svc.cli.*`, both `svc.herd.*`,
     `valid.selfrestart.example`, `docs.reconcile.all`)
   - **ds pro (9):** unchanged — lockfile, launch-meta-mutex, health.probes,
     io.registry, owner-lock, status-views, shutdown-health-agg, io.enforcement,
     handle.cas-api
4. **Items 1-3 of Joe's todo list (Kimi comms, skill sync, tunnel/rendezvous) are
   DEFERRED, not cancelled.** The GitHub plugin sidesteps all three for now — comms
   via GitHub, skills passed around via GitHub, and more robust comm tooling can be
   bounced over GitHub if needed. Joe still wants them built properly later. Do not
   start them; hearthphoenix comes first.

**Why hearthphoenix is the priority (Joe, 2026-07-27):** he wants to register services
with daemons that manage services *and themselves* dynamically, eliminating "is this
already present at some other location? does it need upkeep before it's usable?" —
questions that currently multiply across the quite-many daemons in code-combo-home.
This cycle answers exactly that: `fleet.launch-meta-mutex` (mutex +
reconcile-on-connect + meta.json registration) and `fleet.status-views` for "already
running?", the `health` chunk for upkeep, `bootstrap`+`lifecycle` for self-management
without orphaning, `herd`+`cli` for driving it. Finishing this is a substantial
milestone, and it is nearly complete already.

## Superseded Open Decisions (kept for context; all resolved above)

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

## Context-wash yield (5 passes, 2026-07-27) — open items not covered above

The structured version of this whole session is `session-2026-07-27.wno` (winnow
delta log, same directory). Fold it with
`python3 ../winnow/fold.py session-2026-07-27.wno --snapshot` for the semantic
graph, or `--digest` for a tiered context window. **Division of authority: this
prose file is authoritative for instructions-to-next-session; the .wno is
authoritative for the semantic graph of what happened.** Neither mirrors the other.

Resolved during the wash:

- **pisces fast-forward is safe** — its own suite passes 186/1 skipped. (Run it as
  `python3 -m pytest test_*.py` from the pisces root; a bare `pytest` there hits 16
  collection errors in stale `build-phase2-output/`.)
- Only `winnow` and `dragonglass` were ever unregistered repos; the parent's other
  36 untracked entries are loose notes, not projects.
- `~/.claude` is a git repo and its doctrine edits are now committed (`dc60295`).

Still open:

- **`design/fleet-build-graph.html`** is now in-repo, but the **published artifact
  still shows the superseded 9/9/8 allocation** — republish it against the
  5-Claude / 12-K3 / 9-ds split. URL:
  claude.ai/code/artifact/4e66c78e-e3aa-4925-9fd8-7387f391a237
- **Should mode be `enforced` rather than `validated`?** Raised, never answered.
  There is no CI in this repo and 21 of 26 tasks go to workers whose only
  verification is their own self-report. The cheap mitigation is the executor
  independently running pytest after each task rather than trusting the report.
- **`pyproject.toml` declares no minimum pisces version**, so nothing records which
  pisces commit the s-expr layer needs; `_require_pisces()` reports "not installed"
  when the real condition is "too old".
- **Active crons may be mutating repos.** `freshen.sh` has committed a regenerated
  index 163 times since 2026-06-09 without pushing, and `.mimocode/` here holds a
  `.cron-lock` and `scheduled_tasks.json` that were never examined. Assume something
  may commit underneath you.
- **The vendored-clone marking is not durable.** `bitnet`, `claude-to-sqlite` and
  `kimi-cli` had `origin` renamed to `upstream`, but they are registered submodules
  and `.gitmodules` still holds the upstream URLs — a `submodule update --init` or
  fresh clone can recreate `origin`. `tools/repo_sync_audit.py` survives this via its
  owner-check backstop, but the rename alone will not.
- Parent repo: 5 drifted submodule pointers uncommitted; `f0fa82d` and `bc5da27`
  unpushed, sitting behind 163 auto-index commits.
- `adversarial-loop`: gitlink dropped (that was what broke submodule tooling
  repo-wide), now an untracked dir with no remote. **Joe explicitly deferred it —
  "undecided, I don't care about it right now." Do not register or push it.**
- ~30 stale draft PRs across repos from two fleet-wide cloud runs (2026-06-12,
  2026-07-01), all the same "curate design docs" job. Undecided.

## Do not repeat

- **DAG state is NOT INITIALIZED — initializing it is now your first step**, not
  something to avoid. Run `python3 ~/.claude/skills/cbtdag/references/cbtdag-cli.py
  -d design/fleet-integration-cycle-dag.json init --mode hybrid`, then
  `parallel-ready` to get wave 1. (The earlier version of this handoff said to hold
  off; that was superseded by the 2026-07-27 decisions above.)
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
