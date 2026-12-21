# Verified flight checkouts

FlightCheck verifies the checkout selected by the coding client or created by the
explicit Git launch. The shared configuration, private Registry and related-work
detector establish policy and ownership.

## Select and bind before editing

Run the lightweight related-work detector before choosing competing work. Resolve
its resume, reuse, wait or deliberate dependent-flight decision. Unrelated work is
informational; a matching directory name or branch prefix proves no ownership.
Prefer a suitable recorded checkout, including one created by another client.
Use the client's native creation, adoption or recovery mechanism when available.

`native-choice` is the default confirmed checkout policy. A safe dedicated branch
in an existing checkout and a suitable linked worktree are both valid. No special
branch-only opt-in is needed. Explicit `worktree-required` policy requires a
separate flight worktree and must not silently degrade. For adopting projects,
standard Git creation is a fallback only when native mechanisms are unavailable
and the confirmed policy and recorded decision permit it. FlightCheck
contributors use the [source execution policy](#flightcheck-source-execution).

The controller records the actual repository, pinned base, confirmed configuration
snapshot, native operation/capability observation and one main execution checkout
through the existing `flight_associations.Registry`. Editing children belong to
that flight; read-only reviewers do not need their own worktrees. The source and
matching packaged CLI route to the same helper:

```sh
python3 -B setup/install.py checkout --help
python3 -B workflow/scripts/checkout_guard.py --help
```

Use the helper's `launch`, `adopt`, `verify`, `reconcile` and `release` operations
with the private flight record. The confirmed configuration comes from the common
model. Source development may supply its controller's explicit private
configuration snapshot without installing into the repository. This snapshot
retains the flight's confirmed configuration.

## FlightCheck source execution

For a new FlightCheck contributor flight, run `checkout launch` from a retained
control checkout. The command creates a dedicated linked worker in the same
clone using `git worktree add` at the pinned base, even when a client offers
native worktree creation. Choose an unused path outside client-managed
directories, including Codex's `~/.codex/worktrees`. An operator-owned sibling
directory can hold the worker. Keep the Registry and evidence in private storage
outside the worker.

Use the existing private association record format. Supply one new, active
checkout with an absolute path, a dedicated unused branch, the pinned commit,
`disposable-temporary` kind and `manual` management. In the confirmed checkout
policy, use `worktree-required`, set `git_fallback` to `true` and give
`fallback_reference` the recorded, scoped decision to use ordinary Git. Supply
the actual client, session and observed capabilities in the observation JSON.
The command records the actual manual selection and the verified Git
administrative identity in the Registry.

```sh
python3 -B setup/install.py checkout launch --checkout "$control" --registry "$registry" \
  --record "$proposal" --base "$pinned_oid" --client-observation "$observation"
```

New contributor launches obtain missing review preferences from the private clone
Settings context. The initial defaults enable CODE and leave detailed evidence
and EVIDENCE review disabled. Codex and Claude consume the same captured policy.
An explicitly selected policy in the proposal overrides those preferences for
that flight. Read the contributor defaults from either verified source checkout:

```sh
python3 -B setup/install.py checkout contributor-policy --checkout "$control"
```

The owner may save future-flight preferences in Settings or use
`checkout set-contributor-policy` with `--expected-revision`, `--review-policy`
(the path to a private JSON file containing the three booleans), and an explicit
`--reference`. The clone's private preference is not an adopter installation.
The launch operation captures it automatically when no policy is selected; an
existing flight never recaptures preferences, including on exact launch retry.

For a current registered active flight, `checkout review-policy` with the exact
`--checkout`, `--registry`, and `--flight` returns its effective revision and
any authorized pending change. The equivalent explicit owner confirmation in
Settings or `checkout revise-review-policy` adds an exact expected revision,
policy file, and decision reference. The original policy and previous revisions
remain in private Registry history. Already-running recorder or admitted reviewer
work keeps its original context. A confirmed change is applied at the next safe
execution boundary and never grants delivery or cleanup authority.

An exact retry verifies and returns the already-recorded worker. If Git creates
the path and ref but adoption fails, preserve them and inspect the Registry.
After verifying the exact worker and resolving the blocker, use the existing
`checkout adopt` path with its actual manual observation or explicitly reconcile
an existing binding. If the environment only permits client-managed placement,
record that ordinary Git placement is unavailable.

Existing flights resume through `checkout verify` in their recorded checkout,
with explicit reconciliation for identity or management changes. Preserve their
ownership and verify the supported native route for any later native cleanup.

After verified landing, safely leave the worker and run [lifecycle disposition](flight-lifecycle.md#verified-disposition-inside-pr--merge)
from stable control. The owner must separately authorize the exact worktree with
`git_managed: true`, each branch ref and any ignored output covered by the
request. Follow the worktree, administrative entry, local ref and actual remote
ref checks before releasing execution ownership. Keep the closeout and required
preservation evidence outside the worker.

## What verification establishes

Verify actual root and common Git directory, provider repository identity,
authoritative default and protected branches, intended base ancestry, ownership,
main/child role and effective checkout policy. Cached `origin/HEAD` or a displayed
worktree label alone does not establish the actual policy. Unavailable required
facts produce a specific blocker. Provider policy support and its observation
limits are reported rather than generalized to untested hosts.

An isolated native detached checkout can remain detached during implementation,
checks and review, with its commits tracked. Delivery requires an appropriate
dedicated, unprotected branch. Neither policy permits edits on actual default or
protected branches. Unknown ownership, a conflicting unfinished owner, unsafe
base/repository identity or unavailable required isolation prevents execution.

Selected context uses `task.checkout_binding` with `registry` and `flight`, explicit
controller context, or the actual checkout's owner in the default Registry. The
default private location is the existing FlightCheck state root, clone namespace
and `flight-associations` directory. This lookup does not create a registry.
Explicit conflicting or broken context fails closed. Standalone legacy evidence
helpers without selected ownership remain usable; this compatibility is not a
fallback for a selected flight.

Controlled checks verify before fingerprint/reuse or native command execution and
retain the actual before/after execution binding. Review preparation and approval
verify the same context, using existing dependency/access bindings. A receipt from
another checkout or unreconciled generation cannot become current by copying its
files. No guard grants provider-write or cleanup authority. Native write boundaries
and capabilities are recorded honestly; these checks do not intercept arbitrary
commands outside FlightCheck-controlled operations.

## Resume and explicit reconciliation

Resume returns to the recorded checkout and verifies repository, client/session,
branch or detached commit, configuration binding and unfinished work. Ordinary
commits on the recorded lineage do not require another worktree. A missing,
locked, restored, moved or conflicting checkout needs the available native recovery
operation and explicit reconciliation where identity is uncertain. Do not allocate
a new worktree merely because the client changed.

Reconciliation retains prior identity, commits/provenance, task/card and private
external evidence, records the decision and affected revalidation, and verifies the
actual destination. A restored path or a client's name alone does not establish
identity. Uncertain preservation is a blocker, not permission to discard work.
Project-default changes do not silently rewrite active flight snapshots or grants;
explicit reconfiguration and affected revalidation use the shared model.

## Downstream handoff and close

Private records supply #83 the actual execution location, host and branch or
verified detached commit; the publisher/listener directory is not a substitute.
#83 owns presentation. #111 consumes the same repository-qualified associations.
#81 receives main/children, native/manual management, preserved-existing versus
disposable-temporary classification, commits, delivery targets and disposition.

Release execution ownership only after the recorded closeout/handoff decision
and the required [lifecycle disposition gate](flight-lifecycle.md) pass inside
PR & Merge. Retain records, outstanding obligations and all preservation proof.
Eligible authorized cleanup must be attempted. An explicit setup-approved
retention policy may permit **closed with retained artifacts**, with actual
outcomes, reasons and next actions recorded. This does not waive required tests,
review, implementation or merge. Retained ownership reservations and unknown
operations survive closure and block conflicting adoption/reconciliation while
unrelated work remains permitted. Missing/uncovered disposition stays pending.
Existing markerless and no-policy records remain compatible without invented
retention acceptance or deletion grants.
#81 owns cleanup authorization, integration/preservation proof and native
cleanup/reconciliation; #82 supplies no deletion, retention or snapshot system.
Preserve an existing repository checkout used for branch-only work. Keep the PM
in stable same-clone control and bind a delegated implementation worker as the
actual main source checkout. Separately authorized ordinary Git-managed workers
outside client-managed directories retain explicit manual provenance and cleanup
authority. For a manually created worktree subsequently managed by the owning
client, follow the exact native management observation contract in
[Verified disposition](flight-lifecycle.md#verified-disposition-inside-pr--merge).
The owning client must establish current management of the exact registration.
Temporary worktrees are merely eligible for later verified disposition. A merged PR alone
does not prove required disposition complete. Closed cards can retain historical
identity without claiming the checkout still exists.

An explicitly approved deferred-primary policy permits an accountable handoff
from an owning native checkout to stable maintenance control. Verify accepted
source and integrated delivery, external helper/card runtime, evidence/history
and private-work preservation before release. Keep exact retained artifact and
operation reservations visible; disposition complete does not mean physical
cleanup complete or successful native archival. The owning chat need not remove
its own primary checkout, and a different chat or attached link does not transfer
native archive rights.

For a frozen record, use the lifecycle's append-only `amend-owner` and
`reconcile-owner` operations to admit a separately approved, independently
verified owner CLI action. Preserve original grants, bindings and native failure
history. Reuse accepted implementation evidence; do not repeat deletion or
source reviews/tests merely to record disposition. This reconciliation does not
turn ordinary Git-managed worker authority into permission to remove a
client-managed checkout.

## Costs and shared resources

Branch-only work shares that checkout's files, index and editor selection. A
worktree adds checkout/bootstrap and disk costs while sharing Git objects and some
configuration. Select the actual execution checkout in the client/editor; private
or ignored configuration is not automatically copied between worktrees. Keep
private evidence outside disposable locations. Worktrees do not isolate ports,
services, databases, caches or other external mutable resources; coordinate those
resources separately. Neither mode authorizes overwriting unrelated edits.

These commands are source capabilities. Existing installed projects and immutable
packages remain pinned until separately authorized delivery; running the source
helper does not install or upgrade them.
