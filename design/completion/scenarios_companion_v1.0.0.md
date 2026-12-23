# Scenarios companion (v1.0.0)

Structural companion to `scenarios_v1.0.0.md`. Non-normative; validates its source. Node IDs match the source's section numbers. Format: `design_suite_companion.md` (taskdagger).

Scenarios introduce no mechanism: every node is a thesis or metric, and every mechanism named in a gloss operand is a spec term (`worker-endpoints`, `supervisor-lifecycle-fixes`, `fleet-amendments`, `wrapper-fixes`, `fleet-scope`, `leak-guard`). Structural edges are the scenarios that reuse an earlier scenario's setup (2 extends 1's supervisor, 7 and 9 extend 2's deployment, 6 extends 3's backoff). Scenario 11 is the apex: the leak guard runs over the test of every other scenario (12 and 13 included), so it holds reference edges to all of them, and scenario 3 references 1 for the supervisor-free baseline it contrasts with.

## Nodes

```
(node 1
  :cat    thesis
  :term   rest-hotswap-commit-rollback
  :gloss  "enables commit-then-rollback via worker-endpoints-and-supervisor-lifecycle-fixes"
  :tags   (derived))

(node 2
  :cat    thesis
  :term   adoption-after-supervisor-death
  :gloss  "enables zero-downtime-adoption via fleet-amendments when supervisor-dies"
  :tags   (derived safety))

(node 3
  :cat    thesis
  :term   exec-failure-backoff
  :gloss  "bounds respawn-rate via fleet-amendments when exec-fails"
  :tags   (derived))

(node 4
  :cat    metric
  :term   burst-admission-limit
  :gloss  "bounds in-flight-requests via wrapper-fixes when burst-exceeds-capacity"
  :tags   (derived))

(node 5
  :cat    thesis
  :term   guarded-self-restart
  :gloss  "gates self-restart via fleet-amendments for current-generation-only"
  :tags   (derived safety))

(node 6
  :cat    thesis
  :term   health-loop-backoff-settles
  :gloss  "constrains health-loop via fleet-amendments when service-self-crashes"
  :tags   (derived))

(node 7
  :cat    thesis
  :term   interrupted-update-restored
  :gloss  "enforces safe-version-running via fleet-amendments when update-interrupted"
  :tags   (derived safety))

(node 8
  :cat    thesis
  :term   pipe-direct-and-refused
  :gloss  "gates pipe-transport via worker-endpoints unless bootstrap-lifecycle"
  :tags   (derived))

(node 9
  :cat    thesis
  :term   owner-last-shutdown
  :gloss  "serializes fleet-shutdown via fleet-amendments for owner-before-owned"
  :tags   (derived))

(node 10
  :cat    thesis
  :term   io-contract-blocks-message
  :gloss  "gates outbound-message via fleet-scope when predicate-fails"
  :tags   (derived))

(node 11
  :cat    thesis
  :term   leak-guard-catches-stray
  :gloss  "surfaces stray-processes via leak-guard for every-scenario-test"
  :tags   (root safety))

(node 12
  :cat    thesis
  :term   nobody-is-coming
  :gloss  "bounds crash-loop via fleet-amendments for no-human-assumed"
  :tags   (derived safety))

(node 13
  :cat    thesis
  :term   unset-setting-defaults
  :gloss  "provides missing-setting via fleet-amendments for no-human-assumed"
  :tags   (derived))

```

## Dependencies

Edge lists, read as: row depends on the listed nodes. `●` structural (the default when unmarked), `○` reference, `↗` forward reference. Each edge is stated exactly once.

```
;; section 2 edges
;; 2 ← 1

;; section 3 edges
;; 3 ← ○1

;; section 6 edges
;; 6 ← 3

;; section 7 edges
;; 7 ← 2

;; section 9 edges
;; 9 ← 2

;; section 11 edges
;; 11 ← ○1, ○2, ○3, ○4, ○5, ○6, ○7, ○8, ○9, ○10, ↗12, ↗13

;; section 12 edges
;; 12 ← 1, ○3

;; section 13 edges
;; 13 ← ○3
```

## Integrity

Computed by the generator and re-checked by `design_suite_check.py`.

```
;; integrity
;; unsafe references .... 0        (must be 0)
;; orphaned definitions . 0        (must be 0)
;; circular dependencies  0        (must be 0)
;; grammar violations ... 0        (must be 0)
;; forward references ... 0
;; category coverage .... 2 / 13
;; tag coverage ......... 3 / 12
```
