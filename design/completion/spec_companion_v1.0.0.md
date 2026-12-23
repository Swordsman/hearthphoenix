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

(node 5.2.1
  :cat    record
  :term   stop-exit-state-schema
  :gloss  "defines state-json-schema via stop-versus-exit for bootstrap-handle"
  :tags   (frozen safety durable))

(node 5.2.2
  :cat    mechanism
  :term   auto-respawn-backoff
  :gloss  "bounds respawn-rate via exponential-delay when unrequested-quick-death"
  :tags   (safety))

(node 5.2.3
  :cat    protocol
  :term   fifo-spawn-semantics
  :gloss  "constrains fifo-spawn via command-state-matrix for argv-replacement"
  :tags   (frozen))

(node 5.2.4
  :cat    constraint
  :term   bootstrap-cwd
  :gloss  "provides working-directory to daemon via launch-cwd"
  :tags   (optional))

(node 5.2.5
  :cat    constraint
  :term   work-order-hygiene
  :gloss  "isolates file-edits within dag-wave"
  :tags   (internal))

(node 5.2.6
  :cat    constraint
  :term   work-order-environment
  :gloss  "defines executor-environment for work-orders"
  :tags   (external))

(node 5.2.7
  :cat    invariant
  :term   malformed-fifo-input
  :gloss  "bounds fifo-input via discard-with-warning unless valid-json-object"
  :tags   (safety))

(node 5.2.8
  :cat    constraint
  :term   timeout-errors-folded
  :gloss  "maps stop-timeouts to bootstrap-error via stop-exit-state-schema"
  :tags   (derived))

(node 5.2.9
  :cat    form
  :term   mcp-schema-details
  :gloss  "exports parameter-defaults via tool-from-callable unless not-json-serializable"
  :tags   (external))

(node 5.2.10
  :cat    invariant
  :term   no-pipe-under-bootstrap
  :gloss  "gates pipe-transports at bootstrap-lifecycle-spawn"
  :tags   (safety))

(node 5.2.11
  :cat    mechanism
  :term   superseded-not-crash
  :gloss  "isolates superseded-incarnation from crash-count via proxy-superseded-flag"
  :tags   (safety))

(node 5.2.12
  :cat    strategy
  :term   ordered-shutdown-owners
  :gloss  "serializes fleet-shutdown via owned-hold-services-last"
  :tags   (safety))

(node 5.2.13
  :cat    mechanism
  :term   adoption-config-hash
  :gloss  "gates adoption via config-hash-comparison unless hash-mismatch"
  :tags   (safety))

(node 5.2.14
  :cat    mechanism
  :term   owner-lock-token
  :gloss  "isolates owner-lock-claims via per-instance-token"
  :tags   (safety))

(node 5.2.15
  :cat    mechanism
  :term   health-loop-backoff
  :gloss  "gates health-loop-restarts via backoff-status-and-crash-count"
  :tags   (safety))

(node 5.2.16
  :cat    mechanism
  :term   interrupted-updates
  :gloss  "journals update-intent via intent-marker for restore-on-start"
  :tags   (safety durable))

(node 5.2.17
  :cat    mechanism
  :term   recovery-ladder
  :gloss  "bounds failure-response via recovery-rungs for no-human-assumed"
  :tags   (safety durable))

(node 5.2.18
  :cat    mechanism
  :term   defaults-never-block
  :gloss  "provides missing-setting via warn-and-default for no-human-assumed"
  :tags   (safety))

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

(node 7.1
  :cat    invariant
  :term   operation-lock
  :gloss  "serializes supervisor-operations via reentrant-op-lock"
  :tags   (safety))

(node 7.2
  :cat    form
  :term   update-health-result
  :gloss  "defines update-result via health-result for every-update"
  :tags   (frozen))

(node 7.3
  :cat    invariant
  :term   update-requires-path
  :gloss  "gates update when worker-path-missing"
  :tags   (safety))

(node 7.4
  :cat    mechanism
  :term   start-wait-healthy
  :gloss  "gates start via await-healthy when wait-healthy"
  :tags   (optional))

(node 7.5
  :cat    mechanism
  :term   pipe-transport-pipes
  :gloss  "provides stdio-pipes to worker when pipe-transport"
  :tags   (internal))

(node 7.6
  :cat    invariant
  :term   idempotent-kill
  :gloss  "constrains kill to no-signal when process-exited"
  :tags   (safety))

(node 7.7
  :cat    notation
  :term   state-names
  :gloss  "defines supervisor-state-names from code"
  :tags   (frozen))

(node 7.8
  :cat    invariant
  :term   no-orphan-after-stop
  :gloss  "enforces no-live-worker at stop via recheck-after-join"
  :tags   (safety))

(node 7.9
  :cat    mechanism
  :term   direct-process-groups
  :gloss  "contains worker-helpers via process-group-kill"
  :tags   (safety))

(node 7.10
  :cat    constraint
  :term   log-handle-hygiene
  :gloss  "bounds file-descriptors via close-after-popen"
  :tags   (internal))

(node 7.11
  :cat    protocol
  :term   transport-parser-tolerance
  :gloss  "maps health-replies to health-status via tolerant-parsing"
  :tags   (internal))

(node 8
  :cat    mechanism
  :term   wrapper-fixes
  :gloss  "gates daemon-wrapper-requests via admission-limit-and-backend-health"
  :tags   (safety))

(node 8.1
  :cat    mechanism
  :term   default-lifecycle
  :gloss  "provides worker-lifecycle to daemon-wrapper unless attach-mode"
  :tags   (derived))

(node 8.2
  :cat    mechanism
  :term   backend-health-state
  :gloss  "tracks wrapper-state via backend-health-checks"
  :tags   (safety))

(node 8.3
  :cat    component
  :term   http-adapter-server
  :gloss  "isolates http-frontends via per-instance-handler"
  :tags   (internal))

(node 8.4
  :cat    protocol
  :term   frontend-health
  :gloss  "surfaces frontend-liveness unless backend-url-set"
  :tags   (internal))

(node 8.5
  :cat    constraint
  :term   direction-coercion
  :gloss  "maps direction-strings to interface-direction"
  :tags   (internal))

(node 8.6
  :cat    constraint
  :term   cli-adapter-backend-only
  :gloss  "bounds cli-adapter to backend-direction"
  :tags   (frozen))

(node 8.7
  :cat    mechanism
  :term   pipe-adapter-binding
  :gloss  "enables pipe-frontend-loop via set-process-binding"
  :tags   (internal))

(node 8.8
  :cat    mechanism
  :term   request-admission-limit
  :gloss  "bounds in-flight-requests via admission-counter for each-frontend"
  :tags   (safety))

(node 9
  :cat    mechanism
  :term   contract-fixes
  :gloss  "tracks operation-contracts via method-lists-and-scanner-coverage"
  :tags   (internal))

(node 9.1
  :cat    mechanism
  :term   multi-method-operations
  :gloss  "tracks operation-methods via definition-order-lists"
  :tags   (internal))

(node 9.2
  :cat    mechanism
  :term   scanner-coverage
  :gloss  "surfaces async-methods-and-serialize-names via capability-scanner"
  :tags   (internal))

(node 9.3
  :cat    notation
  :term   undeclared-unknown
  :gloss  "maps undeclared-operations to unknown-meaning-not-checked"
  :tags   (frozen))

(node 9.4
  :cat    strategy
  :term   contract-docs-follow-code
  :gloss  "maps contract-docs to code-as-coded"
  :tags   (derived))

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
