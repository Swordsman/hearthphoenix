# Walkthrough companion (v1.0.0)

Structural companion to `walkthrough_v1.0.0.md`. Non-normative; validates its source. Node IDs match the source's section numbers. Format: `design_suite_companion.md` (taskdagger).

Each node carries `:corresponds-to` (the spec section it mirrors) and `:validates` (what it confirms is consistent with that section). The walkthrough's dependency structure mirrors the spec's, so the edge lists are the same. The unnumbered overview section introduces no mechanism and has no node.

## Nodes

```
(node 1
  :cat    notation
  :term   plain-key-terms
  :gloss  "defines plain-key-terms for non-specialist-programmer"
  :corresponds-to 1
  :validates "validates key terms match in meaning"
  :tags   (primitive frozen))

(node 2
  :cat    constraint
  :term   plain-dependencies
  :gloss  "maps outside-documents to precedence-order"
  :corresponds-to 2
  :validates "validates precedence and amendment count F0 to F15 match"
  :tags   (external frozen))

(node 3
  :cat    model
  :term   plain-substrate
  :gloss  "maps kept-library to wire-formats"
  :corresponds-to 3
  :validates "validates transport and adapter wire formats match, socket TCP mode included"
  :tags   (external durable))

(node 4
  :cat    model
  :term   plain-architecture
  :gloss  "maps seven-streams to dependency-order"
  :corresponds-to 4
  :validates "validates streams and cross-stream edges match"
  :tags   (derived))

(node 5
  :cat    component
  :term   plain-fleet-stream
  :gloss  "contains fleet-explanation within workstream-f"
  :corresponds-to 5
  :validates "validates fleet workstream framing matches"
  :tags   (derived))

(node 5.1
  :cat    constraint
  :term   plain-fleet-design
  :gloss  "maps fleet-mechanisms to analogies"
  :corresponds-to 5.1
  :validates "validates hold mode, proxy, superseded flag, adoption by config hash, owner token, state schema, stop versus exit, health loop match"
  :tags   (external))

(node 5.2
  :cat    model
  :term   plain-amendments
  :gloss  "maps amendments-f0-to-f15 to reasons"
  :corresponds-to 5.2
  :validates "validates every amendment F0 to F15 is explained with its rule"
  :tags   (frozen safety))

(node 6
  :cat    component
  :term   plain-worker-stream
  :gloss  "contains worker-explanation within workstream-w"
  :corresponds-to 6
  :validates "validates worker workstream framing matches"
  :tags   (derived))

(node 6.1
  :cat    model
  :term   plain-endpoints
  :gloss  "maps transport-names to endpoints"
  :corresponds-to 6.1
  :validates "validates endpoint table, request semantics and per-endpoint behavior match"
  :tags   (primitive internal))

(node 6.2
  :cat    model
  :term   plain-worker-app
  :gloss  "maps worker-app-lifecycle to shutdown-path"
  :corresponds-to 6.2
  :validates "validates health normalization, stopping override, exit codes match"
  :tags   (safety internal))

(node 6.3
  :cat    model
  :term   plain-shutdown-timeout
  :gloss  "maps forced-exit-timer to documented-promise"
  :corresponds-to 6.3
  :validates "validates timeout behavior matches"
  :tags   (optional))

(node 7
  :cat    model
  :term   plain-supervisor-fixes
  :gloss  "maps s1-to-s11 to reasons"
  :corresponds-to 7
  :validates "validates S1 to S11 plus supervisor sides of F10 and F15 match"
  :tags   (safety))

(node 8
  :cat    model
  :term   plain-wrapper-fixes
  :gloss  "maps d1-to-d8 to reasons"
  :corresponds-to 8
  :validates "validates D1 to D8 match, capacity from register queue size"
  :tags   (safety))

(node 9
  :cat    model
  :term   plain-contract-fixes
  :gloss  "maps c1-to-c4 to reasons"
  :corresponds-to 9
  :validates "validates C1 to C4 match"
  :tags   (internal))

(node 10
  :cat    component
  :term   plain-x-stream
  :gloss  "contains proof-explanation within workstream-x"
  :corresponds-to 10
  :validates "validates finishing workstream framing matches"
  :tags   (derived))

(node 10.1
  :cat    metric
  :term   plain-examples
  :gloss  "maps examples to tests"
  :corresponds-to 10.1
  :validates "validates example test rules match"
  :tags   (derived))

(node 10.2
  :cat    strategy
  :term   plain-docs
  :gloss  "maps stale-docs to rewrite-task"
  :corresponds-to 10.2
  :validates "validates docs reconciliation and doctest marker match"
  :tags   (derived))

(node 11
  :cat    form
  :term   plain-packaging
  :gloss  "maps release-artifacts to checks"
  :corresponds-to 11
  :validates "validates version, entry points, extras and packaging check match"
  :tags   (external))

(node 12
  :cat    strategy
  :term   plain-testing
  :gloss  "contains proof-layers within testing-strategy"
  :corresponds-to 12
  :validates "validates testing layers match"
  :tags   (safety))

(node 12.1
  :cat    constraint
  :term   plain-per-task
  :gloss  "maps normative-rules to direct-tests"
  :corresponds-to 12.1
  :validates "validates per-task test rule matches"
  :tags   (frozen))

(node 12.2
  :cat    model
  :term   plain-leak-guard
  :gloss  "maps environment-marker to leak-detection"
  :corresponds-to 12.2
  :validates "validates leak guard marker, scan and kill rule match"
  :tags   (safety primitive))

(node 12.3
  :cat    metric
  :term   plain-gates
  :gloss  "maps release-gates to transport-matrix"
  :corresponds-to 12.3
  :validates "validates gates and matrix fixture convention, CLI health file included, match"
  :tags   (safety))

(node 12.4
  :cat    role
  :term   plain-verification
  :gloss  "maps second-party-review to done"
  :corresponds-to 12.4
  :validates "validates independent verification rules match"
  :tags   (safety))

(node 13
  :cat    notation
  :term   plain-conventions
  :gloss  "maps conventions to everyday-terms"
  :corresponds-to 13
  :validates "validates wire, health vocabulary, time, signals, errors and free-port helper match"
  :tags   (frozen))

(node 14
  :cat    constraint
  :term   plain-scope
  :gloss  "bounds cycle-work within in-and-out-lists"
  :corresponds-to 14
  :validates "validates scope lists match"
  :tags   (frozen))

(node 15
  :cat    strategy
  :term   plain-phases
  :gloss  "maps phases to dependency-waits"
  :corresponds-to 15
  :validates "validates four phases and their waits match"
  :tags   (evolvable))

(node 15.1
  :cat    constraint
  :term   plain-ownership
  :gloss  "isolates file-edits via owner-per-wave"
  :corresponds-to 15.1
  :validates "validates file ownership rule matches"
  :tags   (frozen))

(node 16
  :cat    record
  :term   plain-decisions
  :gloss  "maps recon-items to code-or-docs-fix"
  :corresponds-to 16
  :validates "validates decision pattern and seven executor decisions match"
  :tags   (durable))

(node 17
  :cat    record
  :term   plain-open-questions
  :gloss  "surfaces executor-decisions for owner-review"
  :corresponds-to 17
  :validates "validates open questions and resolved cold-read status match"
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
;; category coverage .... 9 / 13
;; tag coverage ......... 10 / 12
```
