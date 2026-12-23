# Controller contract and Phase 3–4 extensions

The on-demand POSIX Python controller is implemented in [next_controller.py](../../src/flightcheck_cli/next_controller.py) and can be invoked as `flightcheck-next` through the existing distribution's entry point. During source development use `PYTHONPATH=src python3 -B -m flightcheck_cli.next_controller`. The released CLI and legacy data formats continue to work through their original entry points. No installation or provider access is required by Next.

## Boundaries and authority

An adapter supplies the exact root of a prepared, dedicated Git checkout and an explicitly chosen private Registry directory outside the checkout. The contract captures title, scope, acceptance criteria, owner reference, authorized branch, risk decision, UI applicability and required project commands. The captured policy and original scope are immutable in Phase 1. A broader scope or checkout ownership change needs a later authorized reconciliation interface. The Registry is local to this invocation context. One logical record is reserved for an exact checkout in that Registry. A distinct Registry is a separate administrative namespace and must not be used to circumvent an existing reservation.

Identity verification uses the canonical Git root, specific Git administrative directory, common directory, their filesystem identities, origin URL, branch and pinned-base ancestry. A different root cannot load another record by its flight ID. Branch-only and linked-worktree roots with named dedicated branches can use the contract. Detached checkout, restoration/move, provider protection discovery, cross-host ownership, existing-flight migration and checkout release are deferred. A local authorized branch is a Phase 1 input. Main/master are rejected and the caller must select a genuinely dedicated branch. The controller cannot enforce Git commands performed outside its managed interfaces. Future delivery must re-establish the provider policy and current owner grant.

For signed contracts, the original engineering session remains in the signed scope. An owner-authorized [assignment replacement](authority-and-experience.md#replacement-session-recovery) appends the signed transfer in the existing flight record and fences the former assignment at all managed mutation and publication boundaries. Native execution leases and candidate-bound review authority remain independent.

## Registry and state

Use a user-owned directory with mode `0700`. The directory contains a record named by the SHA-256 of the canonical checkout path, a persistent lock file and a check execution lease. These are local lookup keys, so clients need only the checkout and Registry location on resume. `flight_id` is an independently generated UUID, stable over candidate changes and exact startup retries. An optional `--flight` additionally asserts the expected UUID.

The schema-1 JSON record is authoritative for the controller. It includes:

| Field | Meaning |
| --- | --- |
| `flight_id`, `checkout`, `base` | Stable logical identity, verified checkout binding and initial commit. |
| `contract` | Immutable declared scope, owner reference, captured workflow policy and check commands. |
| `revision` | Monotonic revision of each recorded event. A single command may record several events. |
| `work_revision`, `candidate` | Candidate lifecycle counter and an exact clean Git commit with its work revision. Candidate is absent while editing. |
| `stage`, `plan`, `prototype`, `ui_surface`, `ui_decision`, `implementation` | Current workflow prerequisites. |
| `attempts`, `reviews`, `result` | Retained native check attempts and recorded judgments, plus current terminal disposition when reached. |
| `requests`, `history` | Exact mutation request identities and append-only logical event history, including transitions, skipped stages, invalidations, attempts and decisions. |

Writes hold a per-record POSIX `flock`, use a private temporary file, flush and fsync the file, atomically replace the record, then fsync the directory. A pre-replace interruption leaves the prior record. A lost reply after replacement can be retried with the original request. Concurrent writes use `--expected-revision` and `--request-id`; an exact replay returns the current status with `replayed: true` and never repeats the action. A reused ID with different inputs or a stale revision is rejected. A fresh accepted request uses a new ID. The controller expects the Registry filesystem to provide POSIX local advisory locks and atomic replacement.

Native checks obtain a separate execution lease, record `RUNNING` before execution and release the state lock during the process. Status remains readable. `resume` reconciles a recorded running attempt as `INTERRUPTED` only when no check process owns the controller lease, and discards abandoned record temporary files. It never retries a check automatically. A check's command is an argument array from the captured contract, with a timeout and no shell expansion by the controller. The process executes in the checked-out root. The actual exit code, duration and original combined output are retained. A failed, interrupted or unavailable latest attempt cannot qualify. A missing current passing log invalidates the candidate. The Phase 1 contract expects read-only, isolated project checks. Full process supervision and recovery of subprocesses that outlive a terminated controller belong to Phase 3. Before retrying an interrupted native process, establish that any orphaned child is gone.

The frozen candidate is a clean Git commit. Every managed operation verifies its binding and observes tracked/index and ordinary untracked changes. A changed commit or dirty checkout moves the previous checks and judgments into history, clears the disposition and returns to implementation (UI approval is reopened conservatively for applicable UI). The same commit after a repair can still have a new work revision. The latest attempt per check and latest judgment per role phase supply the current facts. Status exposes their result separately from historical counts. Qualification reports `CHECKS_PASSED` only when every declared current check passed. That field alone carries no independent judgment. `result` is populated at Final Verdict, and can be `CHECKS_PASSED`, `APPROVE`, or `APPROVE_WITH_OBSERVATIONS`. The partial Phase 1 candidate binding does not measure ignored inputs, toolchain, dependencies, transient external changes or receipt equivalence. Phase 3 must prove those claims before verified reuse or production qualification.

## Policies

| Policy | Independent CODE | Early CODE | Final assessment | Detailed collection | EVIDENCE review |
| --- | --- | --- | --- | --- | --- |
| Essential | Optional, default off | Required for material risk if CODE chosen | CODE if chosen, otherwise `CHECKS_PASSED` | Off | Off |
| Standard (default) | On | Required for declared material risk | CODE | Off | Off |
| High Assurance | On | Required for declared material risk | CODE, or EVIDENCE when enabled | Optional, default off | Optional, default off; requires collection |

Each mode retains declared native checks, applicable UI decisions, the recorded CODE judgments, and explicit owner decisions. `detailed_evidence` and `evidence_review` are captured policy options. Phase 1 does not dispatch reviewers or collect detailed evidence. A High Assurance EVIDENCE judgment is recordable only at its designated stage. The controller does not authenticate the external source of a review or owner reference in this phase. An adapter must submit the actual independent judgment or owner decision, including a durable reference. Synthetic fixtures exercise that boundary without conducting a review. For Phase 4 signed contracts, the [shared client](client.md) requires owner authorization and validates signed current independent/owner receipts, unresolved findings and the optional High Assurance manifest. The unsigned Phase 1/3 source prototype remains available for its existing fixture callers.

## Deterministic workflow order

`next` walks the captured order and records every optional stage skipped with its reason. It accepts no destination argument. The following table defines the stage input and transition condition.

| Stage | Applicable input / gate |
| --- | --- |
| `PLAN` | Record completion with `progress --kind plan`, referring to the agreed plan and acceptance criteria. |
| `UI_APPROVAL` | Skip only with documented non-UI reason. Record the actual working minimal prototype and loading checks with `prototype` and an exact named surface. Record the owner approval or waiver for that same surface before full implementation. `surface-change` resets the approval and prototype. |
| `IMPLEMENT` | Record completion with `implemented` and refer to the actual implementation summary. `next` requires a clean committed candidate and freezes its work revision. |
| `CHEAP_TESTS` | Every declared cheap check must have a current native pass. An empty stage requires a captured skip reason. |
| `EARLY_CODE` | Require applicable material-risk CODE judgment. `REVISE` requires repair. `APPROVE_WITH_OBSERVATIONS` needs a current owner acceptance reference. Skip with the recorded risk or disabled-policy reason. |
| `AUTHORITATIVE_GATES` | All remaining declared native gate results must pass; a genuinely empty stage needs a captured skip reason. |
| `EVIDENCE_REVIEW` | Require current recorded EVIDENCE final judgment when enabled. Otherwise skip with the policy reason. |
| `FINAL_VERDICT` | Require final CODE judgment or the preceding EVIDENCE judgment as applicable; Essential check-only mode yields `CHECKS_PASSED`. Observation acceptance and `REVISE` handling still apply. |
| `PR_MERGE` | The disposition is available for later integration. All attempts to advance or deliver are blocked in Phase 1. |

`progress --kind repair` returns a frozen candidate to editing with its prior results retained as historical. A new candidate must pass the required stages in order. Phase 1 contracts do not implement input-aware reuse; the explicit Phase 3 plan described below supports verified reuse. A `REVISE` cannot be overwritten by a new judgment on the same work revision. `accept-observations` records the current review's owner decision without treating it as a different review. A review or decision for a previous candidate cannot be recorded with a stale state revision.

Machine-readable responses include `flight_id`, `revision`, `work_revision`, `stage`, `policy`, `review_policy`, current check outcomes, candidate and observation, UI decision, qualification, early and final judgment, result, historical counts, `next_action`, and a plain-language blocking reason. `next_action` identifies the next local action and whether an owner decision is needed. `ok: false` and process exit 1 mean the operation was blocked. A successful `check` command means the execution result was recorded even if the native result failed. Read the reported check outcome. Command-line syntax errors use normal `argparse` behavior.

## Phase 3 qualification extension

New qualification contracts can explicitly capture a Phase 3 plan with required inventory, exact coverage and dependency declarations. The controller verifies each native attempt or reused source receipt on managed operations and reports a scoped `qualification_plan` with aggregate current obligations. A native execution lease survives controller interruption; resume imports a verified terminal receipt when available. The existing captured Phase 1 behavior remains supported by its original contract. See [Phase 3 qualification and verified reuse](qualification.md) for check selection, proof declaration, result integrity, review and recovery.

## Integration boundaries

- Phase 2 projects a validated small snapshot from these facts with stable `flight_id` and its own monotonically increasing publication revision. The controller never opens a browser, renews a producer lease or starts a listener. The separate [Phase 2 projection](card.md) consumes the record and optional captured card context. Adopt #258/#259 and #237 only after their design and acceptance review.
- Phase 3 provides an opt-in exact local qualification plan, input declarations, native attempts, equivalence checks, coverage, log integrity and process recovery. Consume #250 at that interface. Keep historical attempts distinct and require current qualification.
- Phase 4 implements the [common client adapter](client.md) and candidate-bound signed decision admission, incremental findings and optional detailed manifests. The private Registry remains the authority; brief files are derived, and signed receipts are retained and validated.
- Phase 5 introduces the [foreground recovery and lifecycle contract](recovery.md), signed candidate-bound landing preparation, trusted host observation and exact cleanup reconciliation. Native provider delivery, existing legacy Registry interoperability and production retention remain separately qualified. No local approval implies PR, merge, cleanup, lease renewal or external write permission. Legacy data remains under its captured policy. Phase 7 will supply compatibility readers and migration.

## Read-only observation boundary

The [performance refinement](performance-refinement.md) separates the card listener's bounded metadata-based read cache from authoritative operations. Checkout identity and clean-candidate observation use grouped native Git queries. Workflow mutations, check and review admission, resume reconciliation and producer publication always use current authoritative facts; the read-only card cache cannot authorize or advance them. The card projection omits the detailed qualification summary while still deriving stages and verdicts from the same controller.
