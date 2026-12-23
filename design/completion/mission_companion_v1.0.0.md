# Mission companion (v1.0.0)

Structural companion to `mission_v1.0.0.md`. Non-normative; validates its source. Node IDs match the source's section numbers. Format: `design_suite_companion.md` (taskdagger).

Node IDs follow the mission's numbered headings 1 to 7.

## Nodes

```
(node 1
  :cat    thesis
  :term   project-identity
  :gloss  "defines project-identity for keeping-processes-alive-and-replaceable"
  :tags   (primitive frozen))

(node 2
  :cat    thesis
  :term   problem
  :gloss  "surfaces documented-features-broken from verified-audit"
  :tags   (external))

(node 3
  :cat    metric
  :term   cycle-end-facts
  :gloss  "enforces cycle-end-facts via test-per-fact"
  :tags   (frozen))

(node 4
  :cat    strategy
  :term   architecture-rationale
  :gloss  "constrains design via policy-mechanism-split-and-observed-state"
  :tags   (frozen))

(node 5
  :cat    thesis
  :term   competitive-position
  :gloss  "maps version-aware-updates to process-manager-gap"
  :tags   (external))

(node 6
  :cat    thesis
  :term   cooperative-position
  :gloss  "enables coexistence for existing-tooling"
  :tags   (external))

(node 7
  :cat    invariant
  :term   mission-invariants
  :gloss  "enforces mission-invariants within every-layer"
  :tags   (root safety frozen))

```

## Dependencies

Edge lists, read as: row depends on the listed nodes. `●` structural (the default when unmarked), `○` reference, `↗` forward reference. Each edge is stated exactly once.

```
;; section 2 edges
;; 2 ← 1

;; section 3 edges
;; 3 ← 2

;; section 4 edges
;; 4 ← 1, 3

;; section 5 edges
;; 5 ← 4

;; section 6 edges
;; 6 ← 4

;; section 7 edges
;; 7 ← 3, 4, ○5, ○6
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
;; category coverage .... 4 / 13
;; tag coverage ......... 5 / 12
```
