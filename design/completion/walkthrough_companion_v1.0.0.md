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

(node 5.2.1
  :cat    record
  :term   plain-stop-exit-state-schema
  :gloss  "defines state-json-schema via stop-versus-exit for bootstrap-handle"
  :corresponds-to 5.2.1
  :validates "validates rule 5.2.1 is explained consistently with spec 5.2.1"
  :tags   (frozen safety durable))

(node 5.2.2
  :cat    mechanism
  :term   plain-auto-respawn-backoff
  :gloss  "bounds respawn-rate via exponential-delay when unrequested-quick-death"
  :corresponds-to 5.2.2
  :validates "validates rule 5.2.2 is explained consistently with spec 5.2.2"
  :tags   (safety))

(node 5.2.3
  :cat    protocol
  :term   plain-fifo-spawn-semantics
  :gloss  "constrains fifo-spawn via command-state-matrix for argv-replacement"
  :corresponds-to 5.2.3
  :validates "validates rule 5.2.3 is explained consistently with spec 5.2.3"
  :tags   (frozen))

(node 5.2.4
  :cat    constraint
  :term   plain-bootstrap-cwd
  :gloss  "provides working-directory to daemon via launch-cwd"
  :corresponds-to 5.2.4
  :validates "validates rule 5.2.4 is explained consistently with spec 5.2.4"
  :tags   (optional))

(node 5.2.5
  :cat    constraint
  :term   plain-work-order-hygiene
  :gloss  "isolates file-edits within dag-wave"
  :corresponds-to 5.2.5
  :validates "validates rule 5.2.5 is explained consistently with spec 5.2.5"
  :tags   (internal))

(node 5.2.6
  :cat    constraint
  :term   plain-work-order-environment
  :gloss  "defines executor-environment for work-orders"
  :corresponds-to 5.2.6
  :validates "validates rule 5.2.6 is explained consistently with spec 5.2.6"
  :tags   (external))

(node 5.2.7
  :cat    invariant
  :term   plain-malformed-fifo-input
  :gloss  "bounds fifo-input via discard-with-warning unless valid-json-object"
  :corresponds-to 5.2.7
  :validates "validates rule 5.2.7 is explained consistently with spec 5.2.7"
  :tags   (safety))

(node 5.2.8
  :cat    constraint
  :term   plain-timeout-errors-folded
  :gloss  "maps stop-timeouts to bootstrap-error via stop-exit-state-schema"
  :corresponds-to 5.2.8
  :validates "validates rule 5.2.8 is explained consistently with spec 5.2.8"
  :tags   (derived))

(node 5.2.9
  :cat    form
  :term   plain-mcp-schema-details
  :gloss  "exports parameter-defaults via tool-from-callable unless not-json-serializable"
  :corresponds-to 5.2.9
  :validates "validates rule 5.2.9 is explained consistently with spec 5.2.9"
  :tags   (external))

(node 5.2.10
  :cat    invariant
  :term   plain-no-pipe-under-bootstrap
  :gloss  "gates pipe-transports at bootstrap-lifecycle-spawn"
  :corresponds-to 5.2.10
  :validates "validates rule 5.2.10 is explained consistently with spec 5.2.10"
  :tags   (safety))

(node 5.2.11
  :cat    mechanism
  :term   plain-superseded-not-crash
  :gloss  "isolates superseded-incarnation from crash-count via proxy-superseded-flag"
  :corresponds-to 5.2.11
  :validates "validates rule 5.2.11 is explained consistently with spec 5.2.11"
  :tags   (safety))

(node 5.2.12
  :cat    strategy
  :term   plain-ordered-shutdown-owners
  :gloss  "serializes fleet-shutdown via owned-hold-services-last"
  :corresponds-to 5.2.12
  :validates "validates rule 5.2.12 is explained consistently with spec 5.2.12"
  :tags   (safety))

(node 5.2.13
  :cat    mechanism
  :term   plain-adoption-config-hash
  :gloss  "gates adoption via config-hash-comparison unless hash-mismatch"
  :corresponds-to 5.2.13
  :validates "validates rule 5.2.13 is explained consistently with spec 5.2.13"
  :tags   (safety))

(node 5.2.14
  :cat    mechanism
  :term   plain-owner-lock-token
  :gloss  "isolates owner-lock-claims via per-instance-token"
  :corresponds-to 5.2.14
  :validates "validates rule 5.2.14 is explained consistently with spec 5.2.14"
  :tags   (safety))

(node 5.2.15
  :cat    mechanism
  :term   plain-health-loop-backoff
  :gloss  "gates health-loop-restarts via backoff-status-and-crash-count"
  :corresponds-to 5.2.15
  :validates "validates rule 5.2.15 is explained consistently with spec 5.2.15"
  :tags   (safety))

(node 5.2.16
  :cat    mechanism
  :term   plain-interrupted-updates
  :gloss  "journals update-intent via intent-marker for restore-on-start"
  :corresponds-to 5.2.16
  :validates "validates rule 5.2.16 is explained consistently with spec 5.2.16"
  :tags   (safety durable))

(node 5.2.17
  :cat    mechanism
  :term   plain-recovery-ladder
  :gloss  "bounds failure-response via recovery-rungs for no-human-assumed"
  :corresponds-to 5.2.17
  :validates "validates rule 5.2.17 is explained consistently with spec 5.2.17"
  :tags   (safety durable))

(node 5.2.18
  :cat    mechanism
  :term   plain-defaults-never-block
  :gloss  "provides missing-setting via warn-and-default for no-human-assumed"
  :corresponds-to 5.2.18
  :validates "validates rule 5.2.18 is explained consistently with spec 5.2.18"
  :tags   (safety))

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

(node 7.1
  :cat    invariant
  :term   plain-operation-lock
  :gloss  "serializes supervisor-operations via reentrant-op-lock"
  :corresponds-to 7.1
  :validates "validates rule 7.1 is explained consistently with spec 7.1"
  :tags   (safety))

(node 7.2
  :cat    form
  :term   plain-update-health-result
  :gloss  "defines update-result via health-result for every-update"
  :corresponds-to 7.2
  :validates "validates rule 7.2 is explained consistently with spec 7.2"
  :tags   (frozen))

(node 7.3
  :cat    invariant
  :term   plain-update-requires-path
  :gloss  "gates update when worker-path-missing"
  :corresponds-to 7.3
  :validates "validates rule 7.3 is explained consistently with spec 7.3"
  :tags   (safety))

(node 7.4
  :cat    mechanism
  :term   plain-start-wait-healthy
  :gloss  "gates start via await-healthy when wait-healthy"
  :corresponds-to 7.4
  :validates "validates rule 7.4 is explained consistently with spec 7.4"
  :tags   (optional))

(node 7.5
  :cat    mechanism
  :term   plain-pipe-transport-pipes
  :gloss  "provides stdio-pipes to worker when pipe-transport"
  :corresponds-to 7.5
  :validates "validates rule 7.5 is explained consistently with spec 7.5"
  :tags   (internal))

(node 7.6
  :cat    invariant
  :term   plain-idempotent-kill
  :gloss  "constrains kill to no-signal when process-exited"
  :corresponds-to 7.6
  :validates "validates rule 7.6 is explained consistently with spec 7.6"
  :tags   (safety))

(node 7.7
  :cat    notation
  :term   plain-state-names
  :gloss  "defines supervisor-state-names from code"
  :corresponds-to 7.7
  :validates "validates rule 7.7 is explained consistently with spec 7.7"
  :tags   (frozen))

(node 7.8
  :cat    invariant
  :term   plain-no-orphan-after-stop
  :gloss  "enforces no-live-worker at stop via recheck-after-join"
  :corresponds-to 7.8
  :validates "validates rule 7.8 is explained consistently with spec 7.8"
  :tags   (safety))

(node 7.9
  :cat    mechanism
  :term   plain-direct-process-groups
  :gloss  "contains worker-helpers via process-group-kill"
  :corresponds-to 7.9
  :validates "validates rule 7.9 is explained consistently with spec 7.9"
  :tags   (safety))

(node 7.10
  :cat    constraint
  :term   plain-log-handle-hygiene
  :gloss  "bounds file-descriptors via close-after-popen"
  :corresponds-to 7.10
  :validates "validates rule 7.10 is explained consistently with spec 7.10"
  :tags   (internal))

(node 7.11
  :cat    protocol
  :term   plain-transport-parser-tolerance
  :gloss  "maps health-replies to health-status via tolerant-parsing"
  :corresponds-to 7.11
  :validates "validates rule 7.11 is explained consistently with spec 7.11"
  :tags   (internal))

(node 8
  :cat    model
  :term   plain-wrapper-fixes
  :gloss  "maps d1-to-d8 to reasons"
  :corresponds-to 8
  :validates "validates D1 to D8 match, capacity from register queue size"
  :tags   (safety))

(node 8.1
  :cat    mechanism
  :term   plain-default-lifecycle
  :gloss  "provides worker-lifecycle to daemon-wrapper unless attach-mode"
  :corresponds-to 8.1
  :validates "validates rule 8.1 is explained consistently with spec 8.1"
  :tags   (derived))

(node 8.2
  :cat    mechanism
  :term   plain-backend-health-state
  :gloss  "tracks wrapper-state via backend-health-checks"
  :corresponds-to 8.2
  :validates "validates rule 8.2 is explained consistently with spec 8.2"
  :tags   (safety))

(node 8.3
  :cat    component
  :term   plain-http-adapter-server
  :gloss  "isolates http-frontends via per-instance-handler"
  :corresponds-to 8.3
  :validates "validates rule 8.3 is explained consistently with spec 8.3"
  :tags   (internal))

(node 8.4
  :cat    protocol
  :term   plain-frontend-health
  :gloss  "surfaces frontend-liveness unless backend-url-set"
  :corresponds-to 8.4
  :validates "validates rule 8.4 is explained consistently with spec 8.4"
  :tags   (internal))

(node 8.5
  :cat    constraint
  :term   plain-direction-coercion
  :gloss  "maps direction-strings to interface-direction"
  :corresponds-to 8.5
  :validates "validates rule 8.5 is explained consistently with spec 8.5"
  :tags   (internal))

(node 8.6
  :cat    constraint
  :term   plain-cli-adapter-backend-only
  :gloss  "bounds cli-adapter to backend-direction"
  :corresponds-to 8.6
  :validates "validates rule 8.6 is explained consistently with spec 8.6"
  :tags   (frozen))

(node 8.7
  :cat    mechanism
  :term   plain-pipe-adapter-binding
  :gloss  "enables pipe-frontend-loop via set-process-binding"
  :corresponds-to 8.7
  :validates "validates rule 8.7 is explained consistently with spec 8.7"
  :tags   (internal))

(node 8.8
  :cat    mechanism
  :term   plain-request-admission-limit
  :gloss  "bounds in-flight-requests via admission-counter for each-frontend"
  :corresponds-to 8.8
  :validates "validates rule 8.8 is explained consistently with spec 8.8"
  :tags   (safety))

(node 9
  :cat    model
  :term   plain-contract-fixes
  :gloss  "maps c1-to-c4 to reasons"
  :corresponds-to 9
  :validates "validates C1 to C4 match"
  :tags   (internal))

(node 9.1
  :cat    mechanism
  :term   plain-multi-method-operations
  :gloss  "tracks operation-methods via definition-order-lists"
  :corresponds-to 9.1
  :validates "validates rule 9.1 is explained consistently with spec 9.1"
  :tags   (internal))

(node 9.2
  :cat    mechanism
  :term   plain-scanner-coverage
  :gloss  "surfaces async-methods-and-serialize-names via capability-scanner"
  :corresponds-to 9.2
  :validates "validates rule 9.2 is explained consistently with spec 9.2"
  :tags   (internal))

(node 9.3
  :cat    notation
  :term   plain-undeclared-unknown
  :gloss  "maps undeclared-operations to unknown-meaning-not-checked"
  :corresponds-to 9.3
  :validates "validates rule 9.3 is explained consistently with spec 9.3"
  :tags   (frozen))

(node 9.4
  :cat    strategy
  :term   plain-contract-docs-follow-code
  :gloss  "maps contract-docs to code-as-coded"
  :corresponds-to 9.4
  :validates "validates rule 9.4 is explained consistently with spec 9.4"
  :tags   (derived))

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
;; 5.2.1 ← 5.2
;; 5.2.2 ← 5.2, 5.2.1
;; 5.2.3 ← 5.2, 5.2.1
;; 5.2.4 ← 5.2
;; 5.2.5 ← 5.2
;; 5.2.6 ← 5.2
;; 5.2.7 ← 5.2
;; 5.2.8 ← 5.2, 5.2.1
;; 5.2.9 ← 5.2
;; 5.2.10 ← 5.2
;; 5.2.11 ← 5.2, 5.2.1
;; 5.2.12 ← 5.2
;; 5.2.13 ← 5.2, 5.2.1
;; 5.2.14 ← 5.2
;; 5.2.15 ← 5.2, 5.2.2
;; 5.2.16 ← 5.2
;; 5.2.17 ← 5.2, 5.2.2, 5.2.15, 5.2.16
;; 5.2.18 ← 5.2

;; section 6 edges
;; 6 ← 4
;; 6.1 ← 6, 3
;; 6.2 ← 6.1
;; 6.3 ← 6

;; section 7 edges
;; 7 ← 4, 3, 5.2
;; 7.1 ← 7
;; 7.2 ← 7
;; 7.3 ← 7
;; 7.4 ← 7
;; 7.5 ← 7
;; 7.6 ← 7
;; 7.7 ← 7
;; 7.8 ← 7, 7.1
;; 7.9 ← 7, 7.6
;; 7.10 ← 7
;; 7.11 ← 7

;; section 8 edges
;; 8 ← 4, 3, 7
;; 8.1 ← 8
;; 8.2 ← 8, 8.1
;; 8.3 ← 8
;; 8.4 ← 8, 8.3
;; 8.5 ← 8
;; 8.6 ← 8, 8.5
;; 8.7 ← 8, 8.1, 8.5
;; 8.8 ← 8

;; section 9 edges
;; 9 ← 4, 3
;; 9.1 ← 9
;; 9.2 ← 9
;; 9.3 ← 9
;; 9.4 ← 9, 9.3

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
;; 16 ← 3, 5.2, 6, 6.2, 6.3, 7, 8, 9, 10.1, 11, 5.2.1, 5.2.2, 5.2.3, 5.2.4, 5.2.5, 5.2.6, 5.2.7, 5.2.8, 5.2.9, 5.2.10, 5.2.11, 5.2.12, 5.2.13, 5.2.14, 5.2.15, 5.2.16, 5.2.17, 5.2.18, 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 7.8, 7.9, 7.10, 7.11, 8.1, 8.2, 8.3, 8.4, 8.5, 8.6, 8.7, 8.8, 9.1, 9.2, 9.3, 9.4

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
;; category coverage .... 12 / 13
;; tag coverage ......... 10 / 12
```
