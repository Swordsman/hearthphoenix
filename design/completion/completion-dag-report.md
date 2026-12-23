# Completion DAG: validation report

DAG: `design/completion/completion-dag.json` (mode `validated`, spec commit `602802a`). Work orders: `design/completion/work-orders/<task_id>.md` (44 files).

## Validation checks (orchestrator Phase 6)

| Check | Result |
|---|---|
| Graph integrity | No cycles (task graph is a DAG; levels computed for all 44 tasks). One root (`T.infra.leak-guard`), one terminal (`X.docs.reconcile`). All dependency ids resolve. |
| Artifact flow | Every input artifact that another task outputs is produced by an ancestor of its reader (0 violations; `mech.lifecycle.proxy` reads `supervisor.py` read-only, marked so). |
| Coverage | Every queue (T, W, S, D, C, F, X) has tasks; every numbered rule in spec 5.2 and 6 to 12 maps to tasks in `metadata.coverage_map` (0 unmapped). 12.4 is an executor gate with no task (noted). |
| Missing work | Tests: every task owns at least one test file. Docs: X.docs.reconcile. Packaging/deploy: X.package.release. Error handling and logging: in acceptance criteria per task. Security: dir-perms convention, meta trust boundary. |
| Artifact collisions | 0 unchained collisions. 27 shared-file pairs, all between tasks in a dependency chain (allowed by spec 15.1 / 5.2.5; one owner per file per wave). |
| Effort sanity | Sizes: S=14, M=21, L=9; nothing above L. |
| Contract completeness | 98 contracts, one per edge; every contract has at least one expected_output and one expected_error fixture (0 missing). No TBD in frozen contracts. |
| Boundary freeze | 62 boundary contracts, all frozen; 36 internal contracts provisional (resolve at chunk verification). |
| Cross-contract consistency | Every contract whose provider writes or reads `state.json` carries the F0 (5.2.1) schema invariant, replacing the fleet DAG's pre-amendment schema; proxy and lock contracts carry F10/F13 additions. No adjacent-pair type conflicts found. |
| Chunk connectivity | Every chunk is a connected subgraph (W, S, C needed one ordering edge each: W.signals.timeout before W.app.lifecycle, S.transports.parser-tolerance before S.lifecycle.spawn-kill, C.capabilities.scanner before C.contracts.multi-method). |
| Schema check | `taskdagger-cli.py schema-check`: 0 conflicts. |

## Waves

Tasks in the same wave may run in parallel; no two tasks in one wave own the same file.

- **Wave 1** (1): `T.infra.leak-guard`
- **Wave 2** (11): `C.capabilities.scanner`, `D.adapters.http`, `D.registry.admission`, `S.transports.parser-tolerance`, `W.endpoints.core`, `W.signals.timeout`, `mech.bootstrap.state-generation`, `mech.lifecycle.lockfile`, `svc.cli.entry-dispatcher`, `svc.health.probes`, `xlate.io.registry`
- **Wave 3** (6): `C.contracts.multi-method`, `D.adapters.direction`, `S.lifecycle.spawn-kill`, `W.app.lifecycle`, `mech.bootstrap.pgroup-signals`, `xlate.io.enforcement`
- **Wave 4** (3): `D.wrapper.lifecycle-health`, `S.supervisor.ops`, `mech.bootstrap.respawn-fifo-env`
- **Wave 5** (4): `S.supervisor.recovery`, `mech.bootstrap.backoff-exit`, `mech.lifecycle.proxy`, `valid.selfrestart.example`
- **Wave 6** (5): `W.matrix.transport-e2e`, `X.examples.all`, `mech.handle.cas-api`, `mech.lifecycle.owner-lock`, `valid.selfrestart.e2e`
- **Wave 7** (2): `mech.lifecycle.adoption`, `svc.fleet.launch-meta-mutex`
- **Wave 8** (2): `svc.health.core`, `valid.integration.deathmatrix`
- **Wave 9** (3): `svc.fleet.status-views`, `svc.health.policy`, `valid.integration.invariants`
- **Wave 10** (1): `svc.fleet.shutdown-health-agg`
- **Wave 11** (2): `svc.cli.subcommands-fleet`, `svc.herd.method-schemas`
- **Wave 12** (1): `svc.herd.server`
- **Wave 13** (1): `svc.cli.subcommands-mcp-herd`
- **Wave 14** (1): `X.package.release`
- **Wave 15** (1): `X.docs.reconcile`

## Critical path (15 tasks, about 24200 estimated tokens)

`T.infra.leak-guard` -> `mech.bootstrap.state-generation` -> `mech.bootstrap.pgroup-signals` -> `mech.bootstrap.respawn-fifo-env` -> `mech.bootstrap.backoff-exit` -> `mech.handle.cas-api` -> `svc.fleet.launch-meta-mutex` -> `svc.health.core` -> `svc.health.policy` -> `svc.fleet.shutdown-health-agg` -> `svc.herd.method-schemas` -> `svc.herd.server` -> `svc.cli.subcommands-mcp-herd` -> `X.package.release` -> `X.docs.reconcile`

The fleet bootstrap chain (four tasks on `bootstrap.py`) then the handle, fleet and health layers dominate; W, S, D and C finish well inside it.

## Contracts

- Total: 98 (62 frozen, 36 provisional)
- Boundary: 62 (all frozen); internal: 36
- Reused from the fleet DAG: 40; new: 49; derived from a fleet contract for a new edge: 9
- Fixtures marked auto_generated (copied from the provider's interface spec to fill a missing happy or error case): 54

## Chunks

| Chunk | Tasks | Internal | Boundary | Quality |
|---|---|---|---|---|
| T | 1 | 0 | 14 | 0.0 (override) |
| W | 4 | 3 | 7 | 0.3 (override) |
| S | 4 | 4 | 9 | 0.308 (override) |
| D | 4 | 3 | 4 | 0.429 (override) |
| C | 2 | 1 | 3 | 0.25 (override) |
| X | 3 | 2 | 14 | 0.125 (override) |
| bootstrap | 5 | 7 | 15 | 0.318 (override) |
| lifecycle | 4 | 4 | 10 | 0.286 (override) |
| fleet | 3 | 3 | 13 | 0.188 (override) |
| health | 3 | 2 | 10 | 0.167 (override) |
| cli | 3 | 3 | 7 | 0.3 (override) |
| herd | 2 | 1 | 4 | 0.2 (override) |
| io-contracts | 2 | 1 | 2 | 0.333 (override) |
| self-restart | 2 | 1 | 4 | 0.2 (override) |
| integration | 2 | 1 | 8 | 0.111 (override) |

## Open issues

1. **Chunk quality below 0.5 everywhere (override).** The cause is structural: `T.infra.leak-guard` feeds every root and `X.docs.reconcile` consumes every sink, so most chunks have two or more boundary edges per internal edge. The chunks follow the spec's workstreams and file ownership; re-chunking would not reduce real coupling. Flagged, not re-chunked (orchestrator 5.5 says do not re-chunk unilaterally).
2. **Boundary contracts frozen at assembly without a both-parties review.** In validated mode this is allowed but the freeze rests on the planner's consistency pass. The first consumer of each F0-amended contract should report `stuck` on any schema mismatch.
3. **Fleet task scope grew.** `mech.bootstrap.respawn-fifo-env` (L) gained F2, F6, F12; F0 exit and F1 backoff were split into the new `mech.bootstrap.backoff-exit` to keep tasks at L or below. `svc.fleet.shutdown-health-agg` now depends on `svc.health.policy` (resurrection path for `FleetManager.restart`), which puts both on the critical path.
4. **`svc.fleet.launch-meta-mutex` now depends on `mech.handle.cas-api`** (F3 cwd is forwarded through `BootstrapHandle.launch`), lengthening the critical path by the handle task.
5. **12.3 gates 1 and 2 and 12.4 independent verification are executor duties**, not tasks; the executor must run three full-suite passes plus a pisces pass after wave 15.
6. **Existing tests that the amendments break** (for example `tests/test_bootstrap.py` keys `daemon_pid`, `spawned`) are assigned to the first chain task that changes the behaviour; other breakages must be reported, not silently edited.
7. **`mech.lifecycle.proxy` reads `supervisor.py` while S tasks edit it** (read-only, to understand the seam). Low risk; the F10 binding is tested in `S.supervisor.recovery` with a fake proxy and end to end in `valid.integration.deathmatrix`, which depends on both.
