# Flight launch, closeout and repository audit

FlightCheck uses the existing confirmed configuration and private flight Registry.
Native clients select and manage their checkouts. Lifecycle operations reconcile
explicit flight artifacts; the audit observes the whole discoverable repository
and recommends separate actions.

## Launch and concrete authorization

From a FlightCheck source checkout, run the lightweight detector before editing
or creating competing work:

```sh
python3 -B setup/install.py lifecycle launch --checkout /path/to/project --registry /private/registry --repository owner/repo --issue 123
```

The packaged terminal entry point is `flightcheck lifecycle`; copied workflow
helpers are available under `.flightcheck/scripts/flight_lifecycle.py`. Use each
operation's `--help` for its exact private JSON inputs. A command does not install,
upgrade or reconfigure an existing project.

Use explicit repository-qualified flight, issue, PR and checkout associations.
Uncommitted/staged/untracked work belongs to a checkout. Related branch comparisons
report unmerged/unpushed indicators from their stated observations. Naming or file
overlap can suggest investigation but cannot establish ownership. Return to the
recorded flight, reconcile a paused one, wait, or record a deliberate dependent
flight; unrelated work stays informational. This launch operation is not the full
audit.

During setup, record a concrete cleanup inventory and the owner's existing scoped
cleanup grant separately from delivery. Identify exact worktree paths and Git
administrative identity, local refs, actual remote/push endpoints and refs, owning
flight/client, and preserved-existing versus disposable-temporary classification.
Only a separate standing cleanup policy or scoped owner grant can authorize
deletion. `lifecycle register` consumes recorded authority.
Unexpected artifacts require a separate decision instead of a broader inventory.

## Land and clean up

At Plan or when granting landing authority, the owner can choose **Land** or
**Land and clean up**. Record the choice with `lifecycle record-landing` from
retained control in the same clone. Keep the decision in private storage.
It contains `schema: 1`, `authority: "owner"`, the exact `choice`, the owner's
decision `reference`, the `flight` ID, the Registry `repository` identity
object, and the delivery `target`. For **Land and clean up** include the
explicit `inventory`. The command records the merge grant and the distinct
cleanup grant together with the observed artifact registration. A **Land**
decision records delivery authority only. Prior grants keep their original
scope.

Account for the exact PR topic on the local and actual remote repository and
every disposable flight checkout. Use the existing `git_managed: true` field
for a verified manually launched Git worker. Record any approved retention
separately. To include a disposable external file, use `kind: "external_output"`,
its exact absolute `identity`, and `producer: {reference, sha256}` pointing to
a private producer receipt. The receipt contains `schema: 1`, `flight`, the
exact Registry `repository`, and `files` entries with the absolute `path`,
`sha256`, numeric `mode` and `disposable: true`. Use a directory owned by the
flight operator and unwritable by other users. Producers must honor the file
lock while an output is in use. The helper binds the file and parent identity
and verifies absence after removal. It preserves changed, shared, locked,
recreated and unowned files, as well as evidence, Registry and card data,
preservation copies, and files outside the inventory.
A verified worktree preservation manifest can also protect a scoped external
path named for retention. FlightCheck records that protection before artifact
dispatch, including when the worktree is blocked, and honors it on resume.

```sh
python3 -B setup/install.py lifecycle record-landing --checkout "$control" \
  --registry "$registry" --flight "$flight" --decision "$private_decision"
python3 -B setup/install.py lifecycle prepare-landing --checkout "$control" \
  --registry "$registry" --flight "$flight" --pr "$pr" --validation "$validated_verdict"
```

Prepare from the current `handoff.py verdict` output for the clean, committed
source in the recorded worker when either independent reviewer is enabled.
When EVIDENCE review is enabled, its verdict is final. With CODE enabled and
EVIDENCE disabled, the independent final CODE verdict is required. When both
reviewers are disabled, use the current ready `handoff.py disposition` output
(same `--validation` argument). `CHECKS_PASSED` records current required checks
and obligations; it carries no independent reviewer judgment. The helper revalidates the applicable outcome before preparation. When recording a decision at the landing gate,
also pass that validation to `record-landing`. That decision's grants bind
the accepted candidate. The candidate-specific approval for
`APPROVE_WITH_OBSERVATIONS` remains part of verdict validation. If the candidate
changes while the same prepared PR is still open and unmerged, record a fresh
decision with the current validation and the original artifact scope, then
prepare again. The Registry retains the old preparation. If the merge completes
during that handoff, closeout uses the approved preparation matching the actual
merged head. Once verified, that preparation and lease stay fixed.

### Reconcile an already-recorded CODE-only Land decision

An older final CODE landing record may have the exact owner delivery grant but
lack its evidence-neutral grant projection. This changes checkout execution
identity even though the approved source and qualification inputs did not change.
For one active, unprepared CODE-only Land decision with detailed collection and
EVIDENCE review disabled, use stable same-clone control and the original private
owner decision and accepted full final CODE validation:

```sh
python3 -B setup/install.py lifecycle reconcile-landing-projection --checkout "$control" \
  --registry "$registry" --flight "$flight" --pr "$pr" --decision "$original_decision" \
  --validation "$original_validated_verdict"
```

The helper verifies the exact recorded grant and open PR, original native judgment,
the exact original clean checkout, and the original pre-grant execution identity.
It reobserves the complete final CODE decision basis through the normal verifier,
including required receipt bytes and reviewer access, before publishing the
matching evidence-grant projection. This also supports a verified complete early
CODE judgment reused by the final handoff. The owner's decision and grants stay
intact, and an exact retry is idempotent. Reconcile while the original candidate
is still current. Qualify subsequent source changes and record their authorized
landing decision before preparing the same PR. Cleanup requires its own authority.

Verify required CI and protections, then merge with the prepared head as the
exact subject. For GitHub CLI use `gh pr merge "$pr" --match-head-commit "$head"`
with the authorized merge method. Keep the helper runtime outside the worker.
Whether the merge response succeeds, fails, or is ambiguous, observe the actual
PR and continue the same landing from stable control:

```sh
python3 -B setup/install.py lifecycle finish-landing --checkout "$control" \
  --registry "$registry" --flight "$flight" --client-state "$safe_leave"
```

Pass `--preservation` when required. `finish-landing` verifies the exact merged
PR and actual target integration, drives the existing disposition helpers, and
releases execution ownership only after verified disposition. Use the existing
bound native request and `ack-native` if an owning client must perform removal.
Resume with the same flight and recorded decision. If target objects are missing,
fetch them from the verified target and retry. Incomplete historical flights use
the existing retrospective reconciliation path.

Publish the continuation's verified status in the card summary using the usual
controller card preparation. **Cleanup complete** and **closed with retained
artifacts** follow verified release. **Merged with cleanup pending** keeps
execution ownership open and includes the affected artifact, blocker and next
action in the closeout report. Issue and board changes follow their own grants.

An exact ordered two-parent merge of a dependent flight can have a unique
merge base preceding its launch pin when the predecessor's work was still
unmerged at launch. The integration verifier requires comparable ancestry and
checks the entire source delta from the actual merge base, including inherited
predecessor changes.

### Retire an undelivered superseded flight

After its explicitly recorded dependent successor has verified merged and
completed cleanup, an owner can retire a paused original Git-managed flight.
This is a separate disposition, not a merge of the original source. Record
the original exact local head, the verified successor head, and an independently
recoverable bundle of the original topic in private storage outside disposable
checkouts and Git administrative storage. Keep all historical Registry, card and qualification records.

The private decision has `schema: 1`, `authority: "owner"`, `reference`,
`flight`, `repository`, `source_head`, `successor`, `successor_head`, `bundle`
(`reference` and `sha256`), and `inventory`. Include the exact Git-managed
original worktree, local topic, and applicable registered runtime artifacts.
An undelivered remote topic must be absent. The original checkout must remain clean and have no unknown ignored files
until verified removal. Use the recorded owner-safe-leave
observation and the existing scope-bound runtime and Git disposition:

```sh
python3 -B setup/install.py lifecycle finish-superseded --checkout "$control" \
  --registry "$registry" --flight "$original" --decision "$owner_decision" \
  --client-state "$safe_leave"
```

This verifies the bundle's exact source from an empty Git repository before
registration, retains the same owner decision on retry, checks the successor's
verified integration and cleanup, and revalidates the frozen local artifact
scope before disposal. A missing or changed bundle, unresolved runtime,
unexpected remote topic or changed checkout preserves the affected artifacts.
Only verified disposition releases the original flight as **superseded cleanup
complete**.

Newly adopted flights carry required cleanup state. Missing authorization remains
pending. A helper save cannot remove that protocol to obtain legacy closeout.
Existing markerless records remain readable without reconstructing archives or
inventing historical grants.

An otherwise clean worktree can contain ignored private data. Preserve unknown
ignored files. For expressly owned generated assets, record producer provenance,
exact file hashes/modes and verified external copies within the authorized ignored
scope. A prefix alone never proves ownership or preservation. Confirm the native
client's actual recovery coverage rather than assuming archive preserves every
kind of file. Keep private evidence, task-card history and necessary helper/card
runtime assets outside every disposable worktree. The existing producer JSON may
also include a `retained_outputs` list of exact absolute paths outside the
disposable worktrees. Apply reports these paths as outside scope and identifies
paths within another active flight's recorded checkout. Those entries describe
the producer's declared paths and Registry associations. The external Registry
keeps the verified per-file digests and copy locations
in the cleanup intent, and the worktree disposition reports their source state.

## Retained closeout after a merge-only landing

After `finish-landing` records the verified merge for a Land-only flight, the owner
can approve a retention-only disposition if the flight has one recorded
Git-managed worker and its disposition has no registered inventory or prior grant.
Pass this decision as a private external JSON file with `finish-landing --decision`
from stable control. The decision has `schema: 1`, `authority: "owner"`,
`kind: "post-merge-retention"`, and the owner's `reference`. Bind it to the exact
`flight`, `repository` identity object, `pull_request`, `target`, `source_head`,
and `merge_commit` of the recorded delivery. Name `responsible` and `next_action`
for maintenance. Its `inventory` contains exactly the owned worktree, its local
topic ref, and the matching `origin` topic ref, each with `retain: true`.

Supply the existing verified external handoff through `--client-state`. The
command rechecks the merge, exact Git worktree and refs, and that handoff before
releasing execution ownership. A completed flight reports
**closed with retained artifacts** and keeps the original landing authority and
all three artifacts reserved. Release and exact retries use the recorded retention reference.
A missing or changed artifact leaves closeout pending for reconciliation.

## Setup-approved retention policy

Cleanup authority and retention approval are separate. A flight may declare an
explicit owner `grants.retention` policy during setup, using the existing Registry:

```json
{"schema": 1, "authority": "owner", "reference": "private-owner-decision.json",
 "allowed_reasons": {"native_unavailable": {
   "next_action": "Reconcile supported native cleanup when available",
   "responsible": "Flight owner"}}}
```

Registration binds the policy and its digest alongside the exact cleanup scope.
An absent policy keeps existing closeout behavior; it does not invent acceptance
for legacy records. Retain original decisions and operation history. Silent policy
widening or changing frozen authority/leases is prohibited.

For normal maintenance retention, confirm the `retain_for_maintenance` reason
during setup or Plan. Include a next action and responsible party. Mark each
exact retained worktree, local branch and covered remote topic in the
`lifecycle register` inventory with `"retain": true`. With only retained
artifacts, pass the recorded retention policy's `--reference`. With a mixed
inventory, pass the separate cleanup grant's `--reference`. The cleanup grant
must cover exactly the entries intended for removal.

The standing choice covers the primary worktree and its checked-out local
branch. Set `"include_remote_topic": true` on that policy to include the exact
corresponding topic on `origin`. A flight-specific owner decision can instead
provide an exact `grants.retention.inventory` of worktree paths and branch refs,
including the remote name where applicable. Include every artifact covered by
that decision. A separate explicit cleanup grant can override the standing
choice for its exact items before registration. Resolve a conflict with a
flight-specific decision before registering the inventory.

Maintenance closeout verifies the worktree and records its observed ignored
paths in place. It still requires the verified external handoff, private
preservation and accepted source evidence before execution ownership is
released. For a retained remote topic, the current provider delivery must
identify the exact PR head ref. The lifecycle records its observed tip and
whether it matches the merged PR head. A retained row never enters removal.
A newly registered removal also requires proof of the merged PR head ref and
uses the exact merged head as its lease. Saved registrations keep their frozen
bindings and recovery path. When a retention rule does not cover an observed
outcome, resolve that specific artifact before closeout.

An owner can approve the same policy persistently through the existing setup
configuration, under `cleanup_policy.deferred_disposition`. Its value is the
owner policy object above; `false` explicitly denies it. The default is no
approved deferred disposition. A confirmed project choice is captured as
`grants.retention` when a new flight is adopted, so a valid persistent choice
does not require another per-flight interview. Later configuration changes do
not rewrite an existing flight's frozen policy or cleanup grant.

For an owning native primary checkout, the `deferred_primary` reason can name a
separate maintenance context as responsible for later removal. Before accepting
that handoff, verify accepted source/check/review evidence, authorized integrated
delivery, preserved private/ignored work, private card history and an independent
external helper/card runtime. Account for every scoped artifact and its current
existence, actual outcome, reason, next action and responsible party. Approved
retention permits execution release and **closed with retained artifacts**; it
does not claim physical removal or native archival. Never require the owning
chat to delete its own primary checkout.

The policy is not permission to skip eligible cleanup. Record each artifact's
identity, observed existence, actual operation outcome, reason, next action,
responsibility and policy reference. Unknown identity or existence stays unknown.
A failed or unknown operation may qualify only for expressly approved retention;
it never becomes successful removal. Merely emitting a native-action request is
not an attempted cleanup or evidence of an unknown native outcome.

## Runtime ownership and reconciliation

Card listeners, local publishers, browser-machine SSH supervisors and their
forwards can outlive the process that launched them. New task listeners and
publishers register a private runtime generation before readiness. The record
binds the task, owning directory, cleanup scope, host, effective UID, actual
process identity and the recorded loopback port when applicable. The connection
supervisor owns its live SSH child handle. Project Settings connections and
shared discovery watchers have separate project/connection leases and must not
be inferred to belong to a task merely because they use the same state root.

A task's private `runtime-resources` records and stop/absence receipts are
retained with its card history. Normal qualification sets a separate explicit
scope and durable runtime ledger for each collection or shard. Fixture cleanup
requests the registered generation to exit and checks process and endpoint
absence before removing its scratch. A private cooperative request addresses one
generation rather than sending a signal to a saved PID. The qualification
controller records native worker launch and terminal identities, reaps its worker children, and verifies all remaining registered resources
before disposing of the outer scratch, and retains `runtime-plan.json`,
`runtime-cleanup.json` and the original generation records in its reports.
Before any disposal the current runtime plan binds the outer scratch and each
prepared shard to their filesystem identities, as well as all three mandatory
private ledgers. The controller initializes a private generation index alongside
each external ledger before starting its worker. Each registration and launch
reservation updates that index before announcing readiness, so loss of even one
original record blocks cleanup. A generation that registers during the inventory
is unresolved until its exact disposition is observed. The controller rechecks the complete
original ledger inventory and terminal dispositions immediately before scratch
disposal, and retains that final observation. An unmatched detached launch
reservation, missing ledger, changed scratch, or live/unverified worker prevents
verified teardown. A compatibility fixture's own local ledger must also remain
an exact directory through its final scan. Local registration and launch reserve
the original owner and ledger filesystem identities in a private binding outside
the ledger before announcing readiness. The binding also records each local registration or launch reservation digest
and its task, kind and checkout before the original record is written.
A missing, replaced or linked original ledger or a missing bound generation
prevents disposal. Any newly observed ledger, registration or launch reservation
requires verified reconciliation before disposal. The enclosing qualification
and interrupted-recovery controllers apply the same local settlement before
removing the original scratch and retain its original local binding, records
and verified disposition alongside the external ledger report. Registration and
launch reservation hold shared locks on their owner-directory ancestry through
record publication. Disposable fixture and qualification cleanup hold an
exclusive lock on the original selected directory from final settlement through
removal. Late cooperative launchers cannot publish a new serving generation while
that scope is closed; an unresolved or unavailable admission lock retains the
scope for recovery. Independent qualification verification checks both the
external generation index and the local bindings against the retained records
and terminal observations. An unresolved teardown fails
qualification and retains the scratch for recovery. Older qualification receipts
retain their historical format.

Use the normal lifecycle inventory from stable same-clone control:

```sh
python3 -B setup/install.py lifecycle runtime-inventory --checkout CONTROL \
  --registry REGISTRY --flight FLIGHT
```

The inventory is read-only. Include the exact `runtime_process` artifacts and
their generation digests in the existing owner cleanup or retention inventory.
A valid grant and verified delivery remain required for normal `apply`. Stop
publishers and connector supervisors before their associated listeners or
forwards, verify disposal, and preserve the private records, snapshots and
required evidence. Selected local ownership must still match its original ledger
and generation binding before landing or cleanup. Registered connectors in shared connection state are scoped
by the recorded checkout and independently confirmed repository; a demonstrably
foreign route is excluded from the selected inventory. Conflicting ownership
still prevents cleanup. A missing, replaced or out-of-grant runtime remains
unresolved. A legacy observation is covered by a registered resource only when
the actual running generation, owner, kind and endpoint agree. A terminal
registration cannot hide a live replacement that reuses its PID. An occupied
legacy listener or attributable forward port remains unresolved even when its
PID metadata is incomplete or process observation fails. Failed observations
remain unresolved, preserving the available endpoint identity. Local cleanup
cannot claim a browser-machine SSH resource stopped without the actual local
connection identity and verified outcome. A retained final route requires an
explicit retention decision; the retained card snapshot and history require no
live listener.

### Reconcile an idle local card ledger after a reboot

For a registered active flight or a verified merged flight awaiting cleanup
whose original indexed card ledger survives a filesystem device-number change,
an explicit owner decision can reconcile the same private directory identity.
Use stable same-clone control and the exact currently verified source candidate:

```sh
python3 -B setup/install.py lifecycle reconcile-runtime-ledger --checkout CONTROL \
  --registry REGISTRY --flight FLIGHT --decision PRIVATE_OWNER_DECISION
```

The private decision contains `schema: 1`, `authority: "owner"`, `reference`,
`flight`, the Registry `repository` object, the exact clean `candidate` commit,
`owner` (the selected absolute private card owner), `original_binding_sha256`
(the canonical digest of the original local binding), and `observed_identity`
(the current `owner`, `owner_identity`, `ledger`, `ledger_identity`, and `host`).
Both directories must be the same recorded inodes at the same absolute paths
on the same host and filesystem, with only their device number changed. All
indexed generation digests and ownership claims must match. The helper closes
runtime admission, verifies absence of each registered generation and endpoint
and terminal disposition of each launch reservation, persists the original
binding, exact decision and absence observations in an immutable private
reconciliation receipt, then atomically renews the local binding. The selected
association and clean exact candidate are reobserved under the runtime locks
before each publication, followed immediately by fresh verification of the
registered runtime absence and launch dispositions. For a merged flight, the current provider delivery and
protected target integration must also match its recorded verified merge. An
exact retry verifies the complete original receipt against the current indexed
absence observations. A missing, running, changed, or ambiguous generation blocks
reconciliation. The helper does not signal processes, delete artifacts, change
flight scope, or grant landing or cleanup. Run the usual runtime inventory and
landing continuation afterward with current required proof and owner grants.

An interrupted qualification's original plan remains outside scratch. Inspect
it without action using `tools/qualify.py --runtime-preview REPORTS`. With the
exact authorized original plan digest, use `--resume-runtime-cleanup REPORTS
--runtime-plan-sha256 DIGEST` from the same clone after its original controller
has exited. The preview identifies surviving native workers and incomplete
ledger or directory ownership evidence. Recovery cannot stop or dispose of
scratch under those conditions. Recovery writes separate receipts and never converts the original
failed or interrupted qualification into a pass. An absent original scratch path
supports an already-absent result only with a retained verified prior removal
for that exact attempt.

For older detached fixture listeners, first collect an explicit request list
with the owning recorded flight, actual PID, task, terminal recorder `run.json`,
shard number and exact absent shard scratch root. Run
`lifecycle historical-runtime-preview --inventory REQUESTS` with the normal
controller, Registry and flight arguments. The preview requires a closed owner,
original receipt and shard/manifest/native phase/log digest bindings, an exact
listener command within the absent scratch, original call-phase and committed
fixture source establishing the task, process start within the original shard
interval, the original Registry and temporary state paths, and a verified IPv4 loopback
endpoint owned by that same process. The original recorder's execution host
must be the current observer before process or endpoint presence or absence can
be established. Incomplete ownership, unavailable receipts, active/resumable
owners and ambiguous endpoints remain unresolved. No process
name, parent PID or age is alone sufficient. Keep the preview privately.

Historical cleanup is separately authorized by the owner for the exact eligible
resource IDs and preview digest. Use `lifecycle historical-runtime-apply --plan
PLAN --decision DECISION --result RESULT` with the normal controller arguments.
The decision contains `authority: "owner"`, the actual `reference`,
`plan_sha256` (the canonical JSON digest shown by the preview), and the exact
approved `resources` IDs. The original grant and receipt persist across retry;
identity, endpoint and receipt evidence are revalidated before any signal.
Previously completed outcomes must bind the exact originally approved resource
and recorded verification; inconsistent outcomes require reconciliation. New
historical termination requires a process-generation handle, such as Linux
pidfd signaling. When that capability is unavailable, the receipt remains
unresolved and preserves the current owner. No numeric PID fallback, broad
process sweep or escalating signal is performed.

## Verified disposition inside PR & Merge

Cleanup follows the confirmed actual merge. The observer checks repository,
recorded base, delivered source head, actual target and pinned integration commit.
For merge, squash and rebase delivery, every source-changed path must have the
required blob, mode or deletion at that integration commit. The integration commit
must remain reachable from the currently observed target. Unrelated or later
legitimate target edits do not undo historical integration; new source-branch work
blocks cleanup. For a normal two-parent provider merge with the delivered source
as its second parent, FlightCheck verifies the reviewed source delta from the
unique merge base with the first parent. That base must descend from the original
flight pin, which remains recorded separately. Other merge shapes retain the
original pinned-base preservation check. An ancestry count, patch-id, pushed label or whole-tree comparison
alone cannot establish this proof. A missing upstream or deleted remote branch
must not defeat otherwise proven integration. Missing objects or uncertain proof
remain concrete blockers; the observer never fetches them automatically.

`lifecycle plan` freezes the authorized identities and delivered tips. `apply`
rechecks ownership, grant, protection, checkout/client state and source/target facts
immediately before each selected action. Preserve the repository main checkout,
protected/shared refs, other active owners, locks, dirty/staged/untracked work,
unknown ignored data, unintegrated commits and ambiguous artifacts. An owned main
temporary worktree is eligible only when those conditions pass; it is distinct
from the repository's main checkout.

Keep the PM in stable control and safely leave/release the execution worktree
before removal. Use the supported client operation for a client-managed worktree. Without that operation, the helper
returns a bound native-action request rather than deleting its directory. Retain
the actual native result and acknowledge it through `ack-native`; client identity
and observed absence of both the path and Git administrative entry are necessary.
A success flag alone cannot establish successful cleanup. A manually created worktree
can use the native route when the owning client independently confirms current
management of that exact registration. Supply the usual matching client,
availability and safe-leave observations in `--client-state`. Add
`native_management` with `managed: true`, the exact `flight`, `client`, `session`,
`path`, `git_dir` and a `reference` to the observation. The session must belong
to the flight. The owning client must establish current management independently
of the directory location or chat attachment. An affirmative client protection
flag holds the worktree while the owning client resolves the protection, including
when its reference is missing. Separately authorized Git-managed workers can use ordinary `git worktree remove` without force only
when their recorded manual provenance, explicit `git_managed` grant and all
current checks permit it. This is not a fallback for a client-managed worktree;
never manually remove a Codex-managed artifact. A retained control checkout in
the same clone and an externally preserved, verified helper runtime allow
reconciliation after the execution path is removed, without adopting another main
checkout or changing its files.

Local ref removal and actual remote branch deletion are conditional on the exact
previous OID. Recheck the endpoint and checked-out/protected state. Remote-tracking
ref removal is not actual remote deletion. A changed source or remote tip retains
the new work; repeating a plan cannot silently refresh its lease. Persist intent
before mutation and reconcile actual outcomes afterward. On interruption, resume
the same authorized inventory and distinguish removed, already absent, retained,
failed and native-action-pending artifacts. A failed remote query cannot establish
absence; a recreated artifact cannot inherit an old removal result.

Attempt every independently eligible authorized action. A blocked worktree must
not prevent safe remote-ref cleanup. A branch still checked out in a preserved
worktree remains retained. Global authority, actual merge and integration failures
still prevent unsafe mutation; all other current preservation checks remain in
force. Apply returns all scoped dispositions, including the actual remote ref,
the worktree path and its Git administrative entry. An undispatched request can
be returned again with its original operation ID and preservation proof.
Rejected acknowledgements for another client, path or operation are recorded
as audit evidence for a pending request. The caller tracks external invocation
state and supplies the actual result through `ack-native`. If that result is
lost, reconcile it with the owning client before invoking removal again.
A refusal or recorded unknown dispatch outcome remains in the record
and blocks another native attempt. After verified success, conflicting late
acknowledgements are recorded as rejected. Repeated success still checks current
absence and the external preservation proof without recording another outcome.
For a partial removal, the bound pre-action receipt keeps the original output
inventory visible. Each output's current state comes from the verified checkout
or an observation that its path is gone. An ambiguous path stays unknown.
An eligible ordinary Git retry records its refreshed preservation receipt under
the same authorized operation before dispatch. The report uses the latest proof
for changed files and still accounts for verified outputs from earlier attempts.
Older Git intents without a recorded route require the original frozen operation,
explicit ordinary Git authority, and verified management before retry.
When only the Git administration remains, resolve the exact registration from
stable control through the owning client or the separately scoped owner
reconciliation route below.

The required close gate belongs to **PR & Merge**, not a tenth stage. Its outcomes
are **closed—cleanup complete** or **closed with retained artifacts**. Every scoped
artifact needs verified cleanup or policy-accepted retention; missing accounting,
an uncovered reason or absent next action keeps disposition pending. A merged PR
alone is insufficient, and retention does not waive implementation acceptance,
required tests/reviews or delivery. Cleanup completeness and disposition
completeness are separate; retained, failed and unknown outcomes are not cleanup
success.

Closeout releases execution sessions from stable control while preserving relevant
artifact ownership reservations and unresolved obligations. Closed retained flights
remain visible to related-work detection and audit. Unknown operations prohibit
conflicting or duplicate mutations until reconciled, including when no physical
path or native administrative identity was observed. Record the known request and
exact target reservations without inventing an artifact. Unrelated safe work is
not blocked. A next action confers no new deletion grant; deferred cleanup must
revalidate authority, identity, current state and exact original OID conditions.

Preserve evidence and accurate historical identity on the closed card. After
actual removal of the execution checkout, use the existing portable publisher and
retained assets without substituting the control checkout for the historical
execution location. Native capability/archival coverage must be reported
separately: deterministic outcome tests or accepted retention do not establish
successful live native archival.

## Explicit owner amendment and manual reconciliation

An existing frozen record can receive a narrowly scoped owner decision through
`lifecycle amend-owner`. This appends an amendment rather than replacing its
original grants, inventory, registration, frozen binding or source/ref leases.
Use the same Registry and flight; historical snapshots are evidence, not a new
live record. The decision must bind the original binding digest, accepted source
head and exact artifact IDs, identities, Git administrative identity or remote
endpoint, plus the accountable external handoff evidence. Supported kinds are
`deferred-disposition` with an explicit `retention` policy, and `manual-removal`
for an expressly approved owner action. An amendment grants no new deletion.

From stable control in the same clone, the manual route is:

```sh
python3 -B setup/install.py lifecycle amend-owner --checkout /path/to/control --registry /private/registry --flight FLIGHT --decision /private/owner-decision.json
python3 -B setup/install.py lifecycle reconcile-owner --checkout /path/to/control --registry /private/registry --flight FLIGHT --amendment OWNER_AMENDMENT_ID --result /private/owner-result.json
```

The first command returns the content-bound amendment ID. Both inputs are
private JSON. The decision includes `schema: 1`, `authority: "owner"`, `flight`,
`reference`, `kind`, `original_binding_sha256`, `source_head`, exact `artifacts`
and `handoff`. Each artifact binds `id`, `identity`, `expected_oid` and, where
applicable, `git_dir` or `endpoint`. Handoff binds this flight/source to
`source_acceptance`, `helper_runtime`, `card_history` and `private_preservation`
receipts. Evidence pointers have an absolute `reference` and SHA-256 digest;
they must resolve to verified private files outside disposable worktrees.

For an unregistered, verified Land-only merge with one recorded Git-managed
worker, prepare the existing owner route from stable same-clone control.

```sh
python3 -B setup/install.py lifecycle prepare-owner --checkout "$control" --registry "$registry" --flight "$flight" --decision "$approval" --client-state "$safe_leave" --preservation "$private_copies" --result "$preparation_proof"
```

The private approval has `schema: 1`, `authority: "owner"`, `reference`, and
the exact approved `scope`. It binds the original flight, repository, verified
delivery, worker and Git administrative path with their device and inode
identities, topic, actual origin endpoint, and ignored-file paths, hashes and
modes. Supply the current safely-left client state and its external observation
of the worker with no remaining processes. The preparation proof contains
`handoff` and `recovery`, using the evidence pointer formats above and below.
FlightCheck verifies the complete source archive, bundle and private copies
while the artifacts still exist. It then records the frozen scope and owner
intent together and returns the amendment ID for `reconcile-owner`. Preparation
performs no removal. Registry release requires the actual owner result, fresh
absence of the approved artifacts, and the original owner decision reference.

### Owner closeout of a synthetic test-only baseline

An explicitly test-only, normally launched, Git-managed synthetic baseline may
have an unregistered cleanup obligation without a PR delivery. Its original
source must still be the exact launch pin, contained by the current protected
default target. The baseline must have no linked issues, PRs, delivery authority,
or children. Any existing remote topic is observed and preserved outside the local
cleanup grant. The original private launch proposal, client observation
and verified receipt must bind the original Registry, Git launch and test-only
purpose using the explicit canonical test-only launch disposition and client purpose,
or the verified original historical SSH Desktop baseline wording. The canonical
disposition is `Isolated synthetic test baseline only; retain evidence, no cleanup authority`
and the client purpose is `synthetic-test-only baseline`. A separate owner approval is
required for its exact local artifacts.

Use `lifecycle prepare-synthetic` from the recorded stable control with the same
private input options as `prepare-owner`. Its approval scope includes `flight`,
`repository`, `purpose: "synthetic-test-only"`, `source_base` (original pin),
`original_disposition` (the original test-only registration wording),
`worktree` (recorded checkout plus `git_dir`), `topic` (full local ref), `target`
(protected default branch name), `endpoint`, `directories`, `ignored_files`, and
`launch`. The latter contains evidence pointers for `proposal`,
`client_observation` and `receipt`. Supply the external safe-leave observation,
complete recovery and private-file preservation as for the owner removal route.
For the handoff, supply `test_baseline` in place of `source_acceptance`, a private
receipt with `schema: 1`, `kind: "test_baseline"`, the exact `flight`,
`source_head`, `purpose: "synthetic-test-only"`, `verified: true` and `files`
(evidence pointers). Retain the same `helper_runtime`, `card_history` and
`private_preservation` receipts.

The preparation freezes only the worktree and exact local topic lease. Leave
the worker safely, then repeat the same preparation with the frozen evidence
and verify a current safely-left observation immediately before removing the worktree.
Check the original directory and ref lease before removal. After the worktree has
been removed, use the frozen expected OID for a Git compare-and-delete of the local
branch. If that lease fails or the worktree is still present, stop and reconcile the
actual result. Repeating preparation after removal requires the removed directory
identities and therefore cannot reauthorize the branch action. Report the
actual result using `reconcile-owner`. `checkout release` requires the original
synthetic owner decision reference, current verified artifact absence and
preserved evidence. A synthetic disposition has no PR merge or accepted source
delivery and confers no remote operation authority.

For manual removal, the result names `schema: 1`, `flight`, the returned
`amendment`, `method: "owner_cli"`, `native_archive_performed: false`, an
independent `observation` pointer and `recovery` pointers for `bundle`, `archive`
and `manifest`. The source-bound observation must match the exact decision's
artifacts, identify the owner action, and establish removal and preservation.
The recovery bundle must retain the accepted source OID. If it advertises a
scoped source branch, that ref must also equal the accepted OID; an unrelated
accepted tag cannot excuse a changed source branch. The archive's baseline
files, modes and symlink targets must match the independent manifest. Current
filesystem/Git/provider observations must establish the exact disposition.
Missing paths/refs alone cannot establish owner cleanup. A moved/recreated
artifact, changed source/ref, invalid backup or genuinely unknown native outcome
blocks reconciliation and retains its relevant reservations.

An approved retention rule can defer ordinary uncertainty. It cannot waive
required manual or private-preservation evidence, including saved copies bound
to a known cleanup intent whose native result is unknown. Restore and verify
that evidence before ownership release. A standalone unknown creation keeps its
recorded namespace; it does not acquire invented pre-action preservation proof.

A previously approved deferred closeout can later admit verified owner cleanup
without a native attempt. Its frozen closure must contain the exact retained
artifact, accepted delivery, accountable handoff and verified external private
copies. Reconciliation revalidates those copies and the owner recovery evidence;
it preserves the original closure and creates no native intent or success.
When a native intent exists, its original preservation proof remains required.

`reconcile-owner` observes an already completed owner action; it contains no
deletion path. It records the manual method separately and preserves original
native refusals and failed/unknown operation history. It never fabricates a
successful `native_ack`, transfers native task ownership by attaching a link,
or claims manual removal as native archive success. Repeated matching inputs
are idempotent; conflicting replays fail. Use the normal disposition/status and
execution-release path afterward, then verify accepted issue completion before
archiving its board item.

This is operational maintenance of accepted work, not another implementation
flight or routine CODE/EVIDENCE campaign. Reuse accepted source/check/review and
integration evidence at its actual scope; refresh the current authorization,
identity, protection, activity, preservation and old-OID checks needed for the
selected action. A real new implementation change still uses the normal nine
stages. No new cleanup skill, Registry or worktree manager is introduced.

### Retrospective closeout when cleanup history is incomplete

Use `lifecycle retrospective` when a flight has an existing registered cleanup
inventory but an original removal intent or result is missing. Run it from a
stable checkout in the same clone. The preview and decision route both read
current artifacts and perform no deletion. The decision records the owner's
acceptance of the exact observed disposition in the existing Registry. Original
cleanup grants, leases, and operation history stay in the record.


For a verified Land-only merge with one recorded manually managed worker and
empty cleanup history, `retrospective --result` also supports an already-absent
scope. Use retained same-clone control. Supply `pre_removal` as an external
evidence pointer to a JSON object with `flight`, `repository`, `remote_name`,
`remote_ref`, `endpoint`, `head`, `merge`, `local`, `remote`, `worktree`,
`git_admin`, and `remote_readback`. The remote readback receipt binds the
repository, endpoint, exact ref, OID, successful `git ls-remote --refs` command,
working directory and archived output. For both a named remote and an explicit
endpoint, `command_log` points to a schema-1 `git-ls-remote-capture` receipt.
The receipt carries the captured `argv`, `cwd`, `exit_code` and exact `stdout`
attachment. Retain the original completed command event as the receipt's
`source` evidence pointer. For new shell captures, use `/usr/bin/env -i
PATH=/usr/bin:/bin /bin/bash --noprofile --norc -c` and supply the complete
readback sequence. Make a fresh output directory, run the exact `/usr/bin/git`
command from the recorded checkout, and derive the JSON OIDs from that same
redirected file. The original issue-177 compound capture is identified by the
digest of its complete archived native event. FlightCheck checks the redirected
path and every Git output row against the recorded topic OID and any requested
delivery target OID. Supply the original same-clone merge preparation for either
form of command. The preview identifies whether the command used `origin` or a
literal URL. Both forms carry a historical endpoint-resolution gap because
Git can rewrite the URL and the archived command does not establish where
Git connected.

Supply the accountable `handoff` and an `original_worktree` pointer to a
verified original-worktree archive and manifest that cover the original Git
pointer and source. The preview rechecks both the original path and Git
administrative entry, the exact local ref, and the ref at the actual remote
endpoint. The fresh Git reads use the verified push URL without applying a
second URL rewrite. A matching GitHub PR deletion event establishes the
provider's event time, ref, and actor when available. The removed OID, removal
command and use of a lease remain historical gaps. Pass the preview's exact `decision_scope`
and ordered `acknowledgeable_gaps` in the owner decision. Release preserves the
accepted historical reservations and records the observed absence.
If a provider observation changes before release, obtain another preview and
owner decision with a new reference. The new decision keeps the original scope
and records which earlier decision it supersedes.

```sh
python3 -B setup/install.py lifecycle retrospective --checkout "$control" \
  --registry "$registry" --flight "$flight" --result "$evidence"
```

Use a private JSON object for `--result`. Include `handoff` with the existing
accountable source acceptance, helper runtime, card history, and private
preservation receipts described above. Give each reference an absolute path to
its actual private external location and its SHA-256 digest. Optionally set
`tracked_source_archive` to such a pointer for a tar archive whose member bytes,
Git types, and executable modes match the accepted tracked tree. This evidence
covers tracked source. Worktree state and private files need worktree evidence.

To reference an independent original-worktree snapshot, set
`worktree_preservation` to a map from the registered worktree artifact ID to an
external receipt pointer. The receipt names `schema: 1`, `kind:
"original-worktree"`, `flight`, `artifact_id`, `source_head`, `path`, `git_dir`,
`observed_before_removal: true`, the `capture_reference`, and external `archive`
and `manifest` pointers. The source-bound manifest must account for the original
files, modes, symlinks, and `.git` pointer. The command checks it against the
archive and independently verifies the accepted tracked source. Give only
records that actually establish the original worktree before its removal.

An existing worktree intent's known output obligations still require their
producer receipt and copied bytes and modes. To use an equivalent copy at a
different location, set `output_copies` to a map from the registered worktree
artifact ID to an object mapping the recorded output's relative path to its
absolute private external copy path. When multiple recorded attempts bind the
same output path, use an object keyed by the reported output `binding_id`, with
each value giving that binding's absolute private copy path. Each binding keeps
its original producer, bytes, and mode. The latest binding includes the current
path observation. The disposition report identifies each unverified historical
copy and the proof needed to retry.

Read `artifacts`, `gaps`, and `global_blockers` in the preview. It verifies the
worktree path and Git administrative entry independently, observes the actual
remote endpoint, and identifies current output states where observable. A prior
verified operation plus fresh readback can establish removal. Absence without
that history is reported as `currently_absent`. Unavailable observations remain
unknown. Changed and reappearing identities block the decision and need their
own resolution. A recycled administrative entry is occupied by its current
checkout and must be handled by that checkout's owner through its authorized
lifecycle. Leave it in place while that different flight is active.

Once the only open facts are the preview's `acknowledgeable_gaps`, get the
owner's explicit decision in a private JSON object:

```json
{
  "schema": 1,
  "authority": "owner",
  "reference": "Exact owner decision reference",
  "scope": "Copy the complete decision_scope object from the preview here",
  "acknowledge": ["Copy the exact acknowledgeable_gaps IDs in their reported order"]
}
```

Submit the decision and same evidence, then use the usual execution release
from stable control after the result reports complete disposition:

```sh
python3 -B setup/install.py lifecycle retrospective --checkout "$control" \
  --registry "$registry" --flight "$flight" --result "$evidence" --decision "$decision"
python3 -B setup/install.py lifecycle status --checkout "$control" \
  --registry "$registry" --flight "$flight"
python3 -B setup/install.py checkout release --control-checkout "$control" \
  --registry "$registry" --flight "$flight" --reference "$release_reference"
```

The saved decision binds the accepted source, registered inventory, current
observations, and evidence references. `status` and `checkout release` recheck
those facts. Repeat the same decision under the same reference for an idempotent
retry. If facts have changed, preview again and obtain a fresh scoped decision
before execution release. Closeout with acknowledged historical gaps keeps the
corresponding reservations and records retained disposition. It grants no cleanup
authority and records no new removal, preservation, or native archive success.

For the historical WSL setup guide flight, use `wsl-guide-20261208` in its
original private Registry from same-clone stable control. Use the retained
post-removal tracked-source archive as `tracked_source_archive` for the accepted
PR #190 head, alongside an accountable handoff grounded in the surviving source,
review, card, runtime, and private preservation evidence. The archive does not
substitute for the original worktree snapshot. Preview the missing worktree
intent and the local-ref intent without a result as separate gaps. A prior
remote-ref outcome can count as verified removal only with current endpoint
readback. Resolve any occupied Git administrative entry or unavailable provider
observation before obtaining retrospective owner approval and releasing the
flight. A WSL reconciliation requires its own owner decision.

## Optional on-demand audit

The full audit is an explicit user/agent trigger, separate from lightweight launch.
From a FlightCheck source checkout:

```sh
python3 -B setup/install.py audit --checkout /path/to/project --registry /private/registry --repository owner/repo
```

The packaged entry point is `flightcheck audit`; the copied helper is
`.flightcheck/scripts/repository_audit.py`. One command emits the existing
schema-1 model to stdout and automatically saves complete private HTML and JSON.
`report_files.html` and `report_files.json` give absolute paths to `report.html`
and `report.json` in a fresh owner-only directory under standard temporary storage
(`TMPDIR` when supplied). The files are owner-readable/writable only. Unsafe,
missing or overlapping destinations fail without overwriting an existing target.
Outputs stay outside audited current/historical checkouts, common Git,
Registry/state, recorded runtime/evidence roots and explicitly supplied inputs.
The audit reads bounded original qualification plans before optional runtime
observation so that registered scratch stays excluded even when the observer is
unavailable. If qualification containment metadata is partial, including
unavailable, malformed or unqualified explicit inputs that could conceal a
retained scratch root, report parents inside separately located potential
`fc-q-` scratch directories are also refused. A scratch-named ancestor containing the inspected Git clone alone does
not establish a subject scratch root; exact recorded roots remain excluded.
This destination restriction supplies no runtime ownership or cleanup authority.
Pure in-process `audit()` callers, including Settings, return the model without writing reports. No selected flight,
Registry creation or project installation is required merely to inspect a repository.

`--registry` and `--repository` are optional. An explicit `--registry` overrides
all automatic Registry selection, including an environment binding; an explicit
`--repository` overrides automatic repository identity. Without `--registry`,
consult the confirmed `FLIGHTCHECK_REGISTRY` / `FLIGHTCHECK_FLIGHT` pair first.
Both values must be present and name an existing flight record for this clone.
If neither is set, read the clone's existing default private Registry, but never
create it. Take repository identity from that clone's recorded associations, or
from the `origin` GitHub remote. The report's `context` records each source.

A partial binding, missing bound record or binding for another clone returns
`status: unavailable` without falling back to the default Registry or `origin`.
Relay its actionable limitation: clarify or reconcile the existing Registry/flight
binding, or use a user-supplied explicit `--registry`; an identity-only problem may
need `--repository`. Supplying only `--repository` cannot repair an invalid
Registry binding. Do not search other private locations or create context. The
explicit-only `$flightcheck-audit` / `/flightcheck-audit` skill completes this same
bounded investigation and returns private report links and ordered actions without
starting a flight or asking a second discovery/save question. Normal execution
uses already permitted read-only provider access; `--offline` explicitly disables
provider queries. Denied, unavailable and partial sources preserve useful independent
facts and report pagination, omitted coverage and concrete missing evidence.

An optional repeated `--known-context /exact/authorized/metadata.json` names
explicit owner-authorized retention/runtime metadata. Existing public flight records
and owner-retention decisions can be read directly, without creating a wrapper or
another store. If an owner decision omits repository fields, uniquely match its
flight and exact paths/refs/commit identities to the selected Registry's clone.
Unqualified, ambiguous and foreign decisions remain source-qualified limitations;
never attach them by branch name alone. Keep post-setup retention, withdrawn
deletion authority, unknown native results and installation dependencies distinct
from setup retention approval, automatic closure or native archive success.

An optional typed bounded JSON input contains `schema: 1`, the exact `repository` identity (`id` and `git_common_dir`),
`authority: "owner"`, a provenance `reference`, and `dependencies`. Each dependency
names an absolute `target`, `kind`, `responsible` party and `next_action`; an optional
absolute `path` identifies a known installed-link/runtime location for metadata
observation. Optional `input_roots` identify additional report-write exclusions.
Inputs for another clone remain a stated limitation and confer no local dependency.
This supplements the selected Registry; it never replaces it, discovers unrelated
private directories, changes defaults or grants cleanup authority.

The inventory covers discoverable worktrees, local branches, actual advertised
remote branches, cached remote-tracking refs and recorded missing paths, including
manual/non-FlightCheck artifacts. Each row identifies its ref/OID or path, known
explicit owner/client/flight/PR, checkout dirty/untracked/ignored state where
applicable, checked-out/locked/protected or active state, target/integration
indicators and an actionable recommendation with reasons and prerequisites.
Worktree existence and a closed Registry record do not prove native inactivity.
Include closed retained obligations and known unresolved operations, even when
physical identity is unavailable. Report their policy, actual outcome, retention
reason, next action, responsibility and exact reservations. Keep missing identity
and native coverage limits explicit; recommendations remain read-only.

The additive `runtime` report uses the same selected Registry and lifecycle
`runtime-inventory` observations for each matching flight. It reports locally
observable card listeners, publisher/monitor generations, and connector supervisors
and forwards. Registered generation identity and digest, recorded flight, kind,
host, current observation and reason remain distinct from earlier verified absence
or retained history. A process or endpoint observation alone proves neither
creation-time ownership nor disposal eligibility. A legacy positive observation
without verified generation ownership is an orphan candidate with ownership
unverified. Missing or unavailable Registry, browser-machine, runtime, or history
observations remain explicit gaps. No broad process census, remote browser probe,
SSH connection or discovery of unrelated private directories is part of the audit.
The audit does not replace a separately observed browser-machine inventory or prove
that missing browser-side resources are absent. A same-path ledger identity
discrepancy, including a reboot-related device change, remains unresolved until the
existing owner-authorized reconciliation path verifies it.

Recorded card snapshots and runtime/history artifacts remain useful after their
listeners stop or the worker checkout disappears. The report surfaces retained
metadata with its original evidence basis and recovery obligation, including the
recorded candidate, stages, review policy, verdict and observation clocks when
available. A shared card location across active and closed flights requires
independent ownership evidence before attributing its snapshot to either flight.
Independently bound reconciliation receipts remain reportable. The audit does
not renew an old card's progress, restore a listener or reopen the flight. Existing
Registry retention and cleanup decisions remain authoritative in their scoped
lifecycle operations.

The audit observes bounded qualification runtime plans in the recorded flight
evidence directory, including its direct `runtime-plan.json` or the existing
`check-*/reports/runtime-plan.json` or `collect-*/runtime-plan.json` layout.
An explicitly authorized `--known-context` may also name an original
`runtime-plan.json` or retained `runtime-cleanup.json` / `runtime-recovery-*.json`
receipt. Existing owner decisions and dependency documents retain their
qualification by validated content regardless of these filenames. An explicit
native file selects that exact input. Sibling plans or receipts require their
own authorized input or a recorded flight evidence root. Missing inputs remain
explicit gaps. Historical resource details come from retained bytes, and an
unresolved record pathname supplies no current generation identity. Preview
requires unambiguous original flight and filesystem identities; a replaced
scratch or symlinked/replaced shard prevents dispatch. Supported absent-scratch
observations retain their original limits. The report identifies the exact
recorded attempt, checkout/host identity, scratch existence, retained cleanup
history and unresolved blockers. When the trusted source qualification helper is available, the audit uses
its read-only runtime preview. Installed or copied helpers without that source
producer retain metadata and report unavailable current preview. A missing plan,
ledger or scratch does not prove completed teardown. Conflicting identities remain
unverified. The responsible flight/qualification owner can use the existing
`tools/qualify.py --runtime-preview REPORTS` and separately authorized recovery
operation described above. The audit neither executes recovery nor converts an
interrupted qualification into a passing check.

The report separates conservative classification from enriched recommendation,
confidence, present eligibility and authorization. Missing issue/Registry links
alone need not prevent a conditional delivered retirement recommendation with
independent exact delivery proof. Explain actual ownership/retention and checkout
prerequisites, who resolves them, and the supported next action. Metadata-only,
non-following remnant observations distinguish absence, empty directories,
directory skeletons, remaining files/links, unreadable and truncated inspection.
Keep historical Registry and evidence records even when a physical registration
is obsolete. Assess proposed ref retirements together: delivered squash/rebase
content does not preserve original commit identities. List preservation prerequisites
before a batch that would lose the last observed anchors. The audit creates none.

Audit is strictly read-only: no fetch, even without prune; no prune, delete,
archive, checkout switch, commit, stash, configured-check execution or client-state
write, process termination, runtime stop or ledger reconciliation, scratch disposal,
owner amendment, manual reconciliation, execution release or Registry mutation.
Its sole write allowance is the fresh private report output above.
It cannot silently transition into maintenance execution. Use bounded
read commands with optional locks and filesystem monitoring
disabled. Unsafe/custom remote helpers, unavailable authorization or policy,
unknown client activity, remote-only OIDs absent locally and truncated observations
remain explicit coverage limits. Distinguish fetch and push endpoints and cached
observations from actual remote facts. Never hydrate missing objects to make the
audit appear complete.

A report may recommend preserving or investigating many artifacts. That is a
valid result. Recommendations describe what to remove, retain, resume or
investigate and why; they provide neither cleanup authority nor a reusable promise
of future safety. A later separately authorized action must revalidate its exact
current state. This feature adds no worktree-count manager, snapshot system,
retention scheduler, Settings UI or provider-status synchronization.

Deferred dispositions and owner/manual reconciliations remain reportable with
their actual method/outcome, evidence, reason, responsibility, prerequisites and
next action. Physical cleanup, disposition completion and native archival
coverage are separate facts. A stable maintenance chat may first request this
report and later execute separately approved selected lifecycle actions; the
report itself grants no authority and performs none of them.

These are merged-source capabilities. Existing copied projects and immutable
published packages keep their pinned code until a separately authorized update.
