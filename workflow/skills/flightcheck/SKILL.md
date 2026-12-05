---
name: flightcheck
description: Act as PM/Overseer for a named issue or run the repository's staged development workflow for an explicitly bounded request.
---

## Own the flight

By default, act as PM/Overseer when the owner invokes FlightCheck. For a named
issue, resolve the exact repository, the live issue and the authoritative
project board where configured. Use the issue's scope and acceptance criteria.
Check the Registry for an active flight before creating a checkout. Resume its
verified checkout and private evidence when one exists. Honor explicit Plan-only,
read-only and bounded non-issue requests. Read-only requests stay within
inspection and Plan-only requests stop at the Plan boundary.

For a full flight, coordinate implementation workers and separate independent
reviewers where the workflow calls for them. Continue through routine handoffs,
checks and in-scope repairs. A Plan summary and a worker handoff are milestones
on a full flight. Honor opt-in repair checkpoints. When you need the owner to
decide a required approval, material scope change, missing grant or external
blocker, give the exact decision and continue authorized work that can proceed
while it is pending.

In Plan, record the delivery policy, target and actual authority. Carry out
the ordinary PR and merge flow under the recorded grant once the final verdict
and required approvals permit it. Ask only for missing authority. Update the
linked issue and authoritative board at actual transitions when authorized.
Verify integration and accepted closeout before marking the flight complete.
Use the existing card lifecycle and `flightcheck-card` for recovery.

In setup or Plan, surface the project's closeout policy. The normal choice is
to retain the flight-owned local worktree, its checked-out local branch and
private or ignored artifacts for later maintenance. Reuse a confirmed standing
retention choice. Honor applicable project overrides and frozen grants. Surface
uncovered or uncertain artifacts for an exact owner decision. In PR & Merge,
verify integration, account for each artifact, and use the existing lifecycle
to record `closed with retained artifacts` and release execution ownership once
its checks pass.

Remote topic deletion requires its own standing cleanup authority or scoped
owner grant. Apply it only to the exact flight-owned remote ref at the merged
PR head after integration and the guarded prerequisites pass. Otherwise preserve
the ref under applicable retention authority and record the observed outcome.
Closeout may proceed without deletion authority when retention covers the ref.

Use the small first-flight guide when adopting the supplied evidence helpers. Capture the reviewer’s complete native final JSON through controller-owned capture; never replace it with an abridgment or give reviewers capture/write permissions. Start implementation from the prepared stage brief and applicable repository instructions. Confirm the project setup, scope, structured acceptance proof, checkout, and delivery boundary before editing. Declare native coverage baselines and a distinct retained test/fixture spec artifact before freezing; use the guide’s bootstrap/additive recipe for a new behavior. Export `handoff.py schema --kind challenge` or `review` for response types; use `challenge-review` to discuss ungrounded proposals before registration. Registered obligations still require the audited withdrawal process. Complete `handoff.py preflight` and the actual reviewer read-only boundary/access probes; keep the frozen acceptance contract across resumes. Consult the relevant section of the [project workflow](../../../workflow/docs/development-workflow.md) if the brief is missing or leaves an applicable rule or decision open.

During Plan, follow the [proportional check selection rule](../../../workflow/docs/development-workflow.md#select-proportional-checks): discover the adopting project's native commands, relevant callers/dependencies and mandatory policy, then record the commands, selected scope and reason in existing gate definitions. Apply this guidance to ordinary requests; the owner need not name a check tier. Keep mandatory checks and frozen gates in force, and use the same rule's comprehensive fallback and supported evidence boundaries during repair.

Before expensive qualification, use the existing Plan or repair decision and the guide's [readiness and triage instructions](../../../workflow/docs/development-workflow.md#before-expensive-qualification). Compare each retained acceptance or challenge case's observable and expected result with what its mapped check actually asserts. Run focused checks that close known gaps before broad qualification. Record the cases that need the broad gate and why. Use the exact gate's supported `readiness_command` or existing readiness checks to verify its fixture, interpreter, environment, and permissions. For each already-raised observation, record its acceptance claim, evidence, and disposition as material, non-blocking, or needs a decision. Batch in-scope material fixes and take unresolved materiality or repair authority to the owner before launch.

Before selected-flight edits, run the delivered related-work detector and verify
native checkout selection through the shared Registry/configuration and
[checkout contract](../../../docs/checkout-verification.md). Record one actual main
checkout, explicit editing children, pinned base, authoritative default/protected
policy and observed client/session capabilities. Native choice accepts safe
branch-only or worktree execution; explicit worktree-required never silently
weakens. Isolated native detached work may remain detached until delivery needs a
branch. Retain `task.checkout_binding` for controlled checks/review and verify the
actual execution context on resume and delivery. Reconcile legitimate moves and
client handoffs explicitly without losing unfinished work or unrelated valid
proof. Release execution ownership with the #81 handoff inside PR & Merge; no
separate cleanup manager or universal command-interception claim.

At setup, consume the [lifecycle contract](../../../docs/flight-lifecycle.md):
record exact authorized flight-owned worktree/local-ref/actual-remote-ref inventory
and private/ignored preservation obligations separately from delivery. Bind any
explicit setup-approved retention policy with permitted reasons, next actions and
responsibility. Historical handoffs and names confer no cleanup authority. After confirmed merge, reconcile
actual integration and perform eligible disposition within PR & Merge before
closing. Prefer native cleanup, safely leave the execution path, retain a verified
external helper/card runtime and private history, and acknowledge actual removal.
Preserve active/locked/dirty/untracked/unknown-private, protected/shared/main and
unintegrated artifacts. Attempt independently eligible authorized cleanup despite
other blocked artifacts; preserve checked-out branches. Close with retained
artifacts only under the explicit policy and complete per-artifact accounting;
retain actual failed/unknown outcomes and reservations, never relabel success.
Unknown operations block conflicting mutations after closure and remain visible
to launch/audit. Retention does not waive implementation, tests, reviews or merge.
Explicit Git-managed worker authority is not permission to manually remove
client-managed artifacts. Report unavailable native coverage without more probes.
Interrupted/repeated operations keep the same scope and old-OID conditions. The full
optional on-demand audit remains strictly read-only, including no fetch/prune;
report actionable recommendations and unavailable coverage without executing them.
This adds no outer review cycle or worktree/retention manager.

Reuse a confirmed persistent `cleanup_policy.deferred_disposition` choice at new
adoption; absent/denied policy grants no deferred closure. An explicitly approved
`deferred_primary` handoff lets an owning native checkout remain for later
maintenance without requiring its chat to remove itself. Before release, verify
accepted source/check/review evidence and authorized integration, all artifact
accounting, preserved private work/history, and an independent external
helper/card runtime. Keep disposition completion, physical cleanup and native
archival coverage distinct, with exact reservations and responsible next actions.

For an existing frozen record, use the supported append-only `lifecycle
amend-owner` and `reconcile-owner` path with exact owner scope and verified
recovery/provenance evidence. Preserve original grants, inventory, frozen binding,
failed native operations and old-OID conditions. An already completed owner CLI
action is a separate manual outcome, never successful native archival; do not
repeat deletion or fabricate `native_ack`. A different chat or attached worktree
link does not transfer native task ownership. Unknown operations retain their
reservations until independently reconciled. Operational disposition reuses
accepted implementation evidence without a new development flight or routine
CODE/EVIDENCE cycle, while refreshing current execution eligibility and authority.
Audit never performs amendments, reconciliation, release or cleanup, and its
recommendations grant none of that authority. See the lifecycle contract for the
private decision/result inputs and supported stable-control sequence.

Invoke the existing `status-sync` lifecycle operation once after actual scoped
work starts/resumes, when the scoped full work is ready for its applicable review,
on a real return to repair, and after accepted full-issue completion. Use the
same confirmed configuration and Registry, explicit owned work scopes and a
separate exact tracker-status grant. Follow the [lifecycle event contract](../../../docs/status-synchronization.md).
Honor a required-policy unsynchronized blocker; report advisory limitations
plainly. Planning, early CODE, card refreshes and messages are not status events.
Partial delivery or a merge never implies Done/closure. Completion reconciles
actual accepted issue closure only after verified delivery/integration/disposition,
from retained control after release when needed; never re-adopt a removed worker.

During Plan, give a separate read-only reviewer `handoff.py challenge-brief` before the implementation narrative. Retain its actual proposal with `handoff.py challenges`. Map each behavioral acceptance case and independent challenge to exact native witnesses and qualify its expected outcome using the guide's baseline or mutation controls. Include public observations, representation variants, and lifecycle timing where relevant to the project's contract. A green suite alone is insufficient.

During Plan, make and promptly present a lightweight interactive prototype with minimal loading/interaction checks before substantial implementation or backend completion. Route to UI Approval immediately after Plan, then Implement and Cheap Tests. Non-UI work records explicit Not applicable with a reason; valid approval reuse and an explicit scoped owner waiver remain distinct. Preserve unaffected approval/evidence and seek approval only for an affected material later UI departure. Follow the captured workflow version on resume, including legacy flights. Run configured cheap checks after implementation and resolve failures before conditional early CODE review. Use the trusted recorder for gates assigned to the worker. At handoff, use `handoff.py checks` to carry verified receipts and identify the checks still due. Follow the guide for final code and evidence review and verdict routing. On resume, reconcile the current candidate, original results, owner decisions, and provider state before repeating work.

Give one controller ownership of the running qualification gate. Park the implementation worker after handoff until repair or another assigned action is needed. Use the existing recorder and card heartbeat, updating on completion, failure, stale heartbeat, or owner input. Reconcile an active attempt through the controller before retrying it.

Record the early CODE decision and its reason for the current candidate using the brief's criteria or the [guide's criteria](../../../workflow/docs/development-workflow.md#decide-on-early-code-review). Reassess after material changes to scope, behavior, or evidence.

Use the guide's shared `handoff.py resume` summary before reopening saved evidence. Route an eligible clean resume directly to final review. For an applicable early CODE re-review, use `handoff.py code-review` to route an in-scope repair to the prior read-only reviewer. Build and validate the `handoff.py review` packet before launching the separate final reviewer. Resolve any blocked prerequisites and preserve the original outputs. Pass the original validated final EVIDENCE response directly to `handoff.py verdict`. One call records the decision and its obligations and can retain unaffected proof on a bound REVISE. Use `handoff.py requests` for applicable non-final responses. Execute requested checks as controller-owned gates after the request. For functional repairs, retain identical-test before-failure/after-pass evidence. Land only after the actual final verdict passes validation. See the guide for native review schema and explicit owner exceptions; never clear an obligation by omission.

For genuinely new flights, preflight freezes `review_protocol: "incremental-v1"`; use the guide's [bounded incremental evidence review](../../../workflow/docs/development-workflow.md#bounded-incremental-evidence-review) packet: current full and repair diffs, changed evidence, unresolved obligations, and acceptance claims mapped to effective dependency bindings and retained originals. No opt-in field is needed, and removing mutable `task.incremental` cannot downgrade that frozen protocol. Successful `verdict` retains the complete result in `task.review_validation`, from which later packets derive accepted proof automatically. Markerless existing contracts retain their legacy behavior and explicit incremental compatibility; records without bindings cannot establish automatic semantic reuse and need no archive reconstruction. Assess every final criterion and acceptance/challenge case, reusing valid accepted proof unless a concrete reason, changed dependency, contradiction or plausible specific counterexample warrants reopening it. Keep new defects discoverable without routine inspection of the entire historical archive.

Before incremental review, obtain the actual current reviewer read-only boundary/access report for the packet's manifest in the default private `reviewer-access.json`; access stays pending until the adapter actually probes the session. Optional `task.incremental` configures advanced report paths, explicit accepted-validation references, navigation and bounded `required_evidence` rather than activating fresh flights. Required evidence remains access-checked and digest-bound even for accepted claims. Controller filesystem reads cannot establish reviewer access. Necessary inaccessible evidence blocks review, but a covered inaccessible duplicate does not automatically do so. CODE leaves unrelated later gates pending. Bind native review to `decision_basis_sha256` and use `phase: "code"` for CODE; optional finding/request `dependency_ids` identify affected existing ledger obligations. Navigation-only changes preserve applicability only with unchanged candidate, decision content and verified target bytes plus fresh access validation. Candidate, diff, evidence, claim or obligation changes invalidate the prior basis or current verdict as applicable. Preserve conditional early CODE and one independent final skeptical code-and-evidence review, with no outer review cycle.

After every repair and restart, use `handoff.py next-action --target code` (or `final`) before review. Execute its run/reuse/reproduce/configure actions through the trusted controller and ask again. Send current failed checks directly to repair before review. Use the planner to renew affected proof at the existing gate granularity and carry forward verified unaffected proof. Preserve required coverage, original outcomes, frozen fingerprints, current-candidate binding, every outstanding obligation, and saved-flight semantics. Earlier APPROVE results with empty findings never erase retained obligations. Reconcile waiting attempts and damaged evidence; do not terminate a repair merely because its prior proofs became stale. A disputed oracle needs retained original-product counterevidence and explicit independent acknowledgment through the bounded disposition review, followed by full review. Follow the final target's `review_route` and finite `remaining_blockers`: after a final REVISE, return an in-scope repair to the same final reviewer unless the recorded `repair_assessment` applies the early CODE criteria. When eligible, return the current full diff, repair delta, changed claims, and open obligations to the same final reviewer. Ask reviewers to name affected dependency IDs where they can substantiate the links. Leave unsubstantiated links unresolved and preserve independent final judgment and separate early CODE for material risk. A bound final REVISE leaves a `review_checkpoint` of sufficient unaffected claims for reuse; it is never approval. Declare gate `readiness_command` probes so an unavailable environment routes to `restore_environment` before a long run.

For every selected flight in Codex, Claude or another supported client, follow the [controller status instructions](references/task-status.md). Start or restore the standard browser card on activation and resume. Before every user-facing controller reply, including progress, approval pauses, blockers, repairs and final handoff, prepare the current card and check the exact reply. Keep routine replies free of the automatic status footer. Report any verified current verdict. Proactively tell terminal/TUI users they can open the card in their regular browser. Ordinary chat and raw reviewer JSON stay outside this rule; reviewers never run controller lifecycle commands or hooks.

Use the shared `reply.py prepare` lifecycle for startup in every client; maintainer cards use that guard too. Ordinary activation/resume registers the same existing-card recovery routine used by `flightcheck card recover`. Consume its structured recovery/layer result and host-specific next action. Healthy configured launch remains automatic; do not require a manual skill invocation first. Never present worker-local HTTP success as browser reachability. Keep unavailable status plain until publication and the browser-facing route are verified.

Evaluate supported native opening independently of browser inventory/inspection. Use actual fresh inventory/endpoint observations with `--browser-observation` when available, reuse/reveal the correct tab, and retain actual queued activation responses without submitting duplicate opens. A queued request, including one with no returned browser URL, proves neither an endpoint nor rendering. The shared controller status instructions define observation freshness, context binding and route reconciliation.

For on-demand recovery, use `$flightcheck-card` in Codex or `/flightcheck-card` in Claude. On the confirmed worker checkout its agent entry point is `flightcheck card recover --json --project . --machine worker`; a configured project without the CLI uses its configured Python and `.flightcheck/status-card/recovery.py` with the same options. If the structured result names browser-machine cooperation, direct the user to the same skill in an actual local session on that named machine, whose installed helper runs `flightcheck card recover --json --machine browser`. An SSH-backed desktop chat still executes on the worker. The browser-side helper needs no source checkout, resolves saved compatible profile/confirmed flight context and preserves the current task/candidate. Ask only for genuine missing setup/ambiguity, rather than routinely requesting URLs, ports, task/state paths or a known SSH alias. Missing local execution/helper/authentication yields the exact failed layer and supported setup/skill action; do not replace normal recovery with owner-written networking commands. Operational recovery starts no development flight, resets no stages, runs no project checks, reopens no reviews and grants no Settings editing authority. Preserve all mandatory gates and separate changed-UI approval.
