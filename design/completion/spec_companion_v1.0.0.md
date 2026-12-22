# Spec companion (v1.0.0)

Structural companion to `spec_v1.0.0.md`. Non-normative; validates its source. Node IDs match the source's section numbers. Format: `design_suite_companion.md` (taskdagger).

## Nodes

```
(node 1
  :cat    notation
  :term   key-terms
  :gloss  "defines key-terms for completion-cycle"
  :tags   (primitive frozen))

(node 2
  :cat    constraint
  :term   normative-dependencies
  :gloss  "imports fleet-spec via amendment-precedence for workstream-f"
  :tags   (external frozen))

(node 3
  :cat    model
  :term   observed-substrate
  :gloss  "defines observed-substrate from verified-baseline within existing-library"
  :tags   (external durable))

(node 4
  :cat    model
  :term   cycle-architecture
  :gloss  "dispatches workstreams via dag-queues from test-infrastructure-first"
  :tags   (derived))

(node 5
  :cat    component
  :term   workstream-f
  :gloss  "contains fleet-integration-cycle within fleet-spec-plus-amendments"
  :tags   (derived))

(node 5.1
  :cat    constraint
  :term   fleet-scope
  :gloss  "bounds fleet-integration-cycle within fleet-spec-sections-two-to-seven"
  :tags   (external))

(node 5.2
  :cat    mechanism
  :term   fleet-amendments
  :gloss  "constrains bootstrap-handle-fleet-lifecycle via amendments-f0-to-f15 unless fleet-spec-silent"
  :tags   (frozen safety))

(node 6
  :cat    component
  :term   workstream-w
  :gloss  "contains worker-side within worker-sdk"
  :tags   (derived))

(node 6.1
  :cat    protocol
  :term   worker-endpoints
  :gloss  "provides worker-endpoint for each-transport-name via endpoint-from-env"
  :tags   (primitive internal))

(node 6.2
  :cat    mechanism
  :term   worker-app
  :gloss  "serializes worker-shutdown via sigterm-path for exit-code-zero"
  :tags   (safety internal))

(node 6.3
  :cat    mechanism
  :term   graceful-shutdown-timeout
  :gloss  "bounds signal-handler-duration via forced-exit-timer when timeout-given"
  :tags   (optional))

(node 7
  :cat    mechanism
  :term   supervisor-lifecycle-fixes
  :gloss  "enforces supervisor-correctness via s1-to-s11 within supervisor-and-lifecycle"
  :tags   (safety))

(node 8
  :cat    mechanism
  :term   wrapper-fixes
  :gloss  "gates daemon-wrapper-requests via admission-limit-and-backend-health"
  :tags   (safety))

(node 9
  :cat    mechanism
  :term   contract-fixes
  :gloss  "tracks operation-contracts via method-lists-and-scanner-coverage"
  :tags   (internal))

(node 10
  :cat    component
  :term   workstream-x
  :gloss  "contains examples-proof-and-docs from all-workstreams"
  :tags   (derived))

(node 10.1
  :cat    metric
  :term   example-proof
  :gloss  "enforces example-runs via test-examples for every-example"
  :tags   (derived))

(node 10.2
  :cat    strategy
  :term   docs-reconciliation
  :gloss  "maps stale-docs to code-at-cycle-end via decision-log"
  :tags   (derived))

(node 11
  :cat    form
  :term   packaging
  :gloss  "exports hearthphoenix-command via wheel-and-sdist at version-0-3-0"
  :tags   (external))

(node 12
  :cat    strategy
  :term   testing-strategy
  :gloss  "gates done via evidence-checked-by-second-party"
  :tags   (safety))

(node 12.1
  :cat    constraint
  :term   per-task-tests
  :gloss  "enforces direct-test for every-normative-rule"
  :tags   (frozen))

(node 12.2
  :cat    mechanism
  :term   leak-guard
  :gloss  "isolates test-processes via environment-marker at session-end"
  :tags   (safety primitive))

(node 12.3
  :cat    metric
  :term   suite-gates
  :gloss  "gates release via three-green-runs-and-transport-matrix"
  :tags   (safety))

(node 12.4
  :cat    role
  :term   independent-verification
  :gloss  "enforces second-party-rerun for every-work-unit"
  :tags   (safety))

(node 13
  :cat    notation
  :term   semantic-conventions
  :gloss  "defines wire-health-time-signal-error-port-conventions from fleet-spec"
  :tags   (frozen))

(node 14
  :cat    constraint
  :term   scope
  :gloss  "bounds cycle-work within sections-five-to-twelve"
  :tags   (frozen))

(node 15
  :cat    strategy
  :term   dag-phases
  :gloss  "dispatches workstreams via four-phases from completion-dag"
  :tags   (evolvable))

(node 15.1
  :cat    constraint
  :term   file-ownership
  :gloss  "isolates file-edits via one-owner-per-file-per-wave"
  :tags   (frozen))

(node 16
  :cat    record
  :term   decision-log
  :gloss  "maps recon-items to one-decision-each"
  :tags   (durable))

(node 17
  :cat    record
  :term   open-questions
  :gloss  "surfaces executor-decisions for owner-review"
  :tags   (root evolvable))

```

## Dependencies

Edge lists, read as: row depends on the listed nodes. `●` structural (the default when unmarked), `○` reference, `↗` forward reference. Each edge is stated exactly once.

```
;; section 2 edges
;; 2 ← 1

;; section 3 edges
;; 3 ← 1

;; section 4 edges
;; 4 ← 1, 3

;; section 5 edges
;; 5 ← 2, 4
;; 5.1 ← 5, ○2
;; 5.2 ← 5.1, 3

;; section 6 edges
;; 6 ← 4
;; 6.1 ← 6, 3
;; 6.2 ← 6.1
;; 6.3 ← 6

;; section 7 edges
;; 7 ← 4, 3, 5.2

;; section 8 edges
;; 8 ← 4, 3, 7

;; section 9 edges
;; 9 ← 4, 3

;; section 10 edges
;; 10 ← 4
;; 10.1 ← 10, 6.2, 8
;; 10.2 ← 10, ↗16

;; section 11 edges
;; 11 ← 10, 5.1, 6.1

;; section 12 edges
;; 12 ← 4
;; 12.1 ← 12
;; 12.2 ← 12, 1
;; 12.3 ← 12.2, 10.1, 11, 6.1, 7, ↗13
;; 12.4 ← 12, 1

;; section 13 edges
;; 13 ← 3, 6.1, 7

;; section 14 edges
;; 14 ← 5, 6, 7, 8, 9, 10, 10.2, 11, 12, 12.1, 12.3, 12.4

;; section 15 edges
;; 15 ← 14, 4, 5.2, 10.2
;; 15.1 ← 15

;; section 16 edges
;; 16 ← 3, 5.2, 6, 6.2, 6.3, 7, 8, 9, 10.1, 11

;; section 17 edges
;; 17 ← 16, 15.1
```

## Integrity

Computed by the generator and re-checked by `design_suite_check.py`.

```
;; integrity
;; unsafe references .... 0        (must be 0)
;; orphaned definitions . 0        (must be 0)
;; circular dependencies  0        (must be 0)
;; grammar violations ... 0        (must be 0)
;; forward references ... 2        resolved by:
;;   10.2 resolves at 16
;;   12.3 resolves at 13
;; category coverage .... 11 / 13
;; tag coverage ......... 10 / 12
```
