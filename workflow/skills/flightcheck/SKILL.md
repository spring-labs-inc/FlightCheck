---
name: flightcheck
description: "start a flight — e.g. flightcheck issue #42"
---

## Own the flight

On invocation, act as PM/Overseer. For a named issue, resolve the exact repository, the live issue and the authoritative project board where configured. Use the issue's scope and acceptance criteria. Check the Registry for an active flight before creating a checkout. Resume its verified checkout and private evidence. Honor explicit Plan-only, read-only and bounded non-issue requests. Read-only requests stay within inspection, and Plan-only requests stop at the Plan boundary.

For a full flight, coordinate implementation workers and separate independent reviewers as the workflow requires. Continue through routine handoffs, checks and in-scope repairs. A Plan summary and a worker handoff are milestones on a full flight. Honor opt-in repair checkpoints. When approval, scope, authority or an external blocker needs the owner, give the exact decision and continue authorized work that can proceed while it is pending.

In Plan, record the delivery policy, target and actual authority. Follow the ordinary PR and merge flow under the recorded grant once the final verdict and required approvals permit it. Ask only for missing authority. When work actually starts, run status-sync for the linked issue using the project’s mapped in_progress status and the existing tracker-status grant. Update the linked GitHub issue when authorized. Verify integration and accepted closeout before marking the flight complete.

Offer **Land and clean up** at Plan or when the owner grants landing authority. Use the [landing continuation](../../../docs/flight-lifecycle.md) to record separate delivery and exact cleanup grants from that decision. Prepare with the current validated verdict, including any candidate-specific approval for observations. After the provider merge, continue through `lifecycle finish-landing` from retained same-clone control under the recorded scope. Report the verified disposition on the card and resume pending cleanup with its original leases. Existing merge-only grants keep their scope.

## Plan and implement

Use the small first-flight guide linked from the [project workflow](../../../workflow/docs/development-workflow.md) when adopting the evidence helpers. Before editing, record scope, acceptance proof and delivery authority. Run the related-work detector and bind the actual native checkout and pinned base using the [checkout contract](../../../docs/checkout-verification.md). Follow its protection and isolation rules, and reconcile checkout changes before resuming work or delivering.

Give a separate read-only reviewer the Plan challenge brief before the implementation narrative. Retain the actual proposal. Map each acceptance and challenge case to exact native witnesses and qualify it with baseline or mutation controls. Set `governing_evidence: true` on new tasks before [handoff preflight](../../../workflow/docs/development-workflow.md#acceptance-proof-and-handoff-preflight). Complete preflight, preserve the frozen acceptance contract and implement from the prepared brief under the project's instructions.

Use the [proportional check selection rule](../../../workflow/docs/development-workflow.md#select-proportional-checks) to record the project's native check commands, scope and reason. Keep mandatory gates and frozen requirements in force.

For UI work, present a lightweight interactive prototype during Plan, after minimal loading and interaction checks. Route to UI Approval before full implementation. Record why UI Approval is inapplicable for non-UI work. Follow the captured workflow version on resume and revisit approval only for affected material UI changes, applying the guide's rules for reuse and scoped waiver.

## Qualify, review, and repair

Run cheap checks after implementation and repair failures before review. Record the [early CODE decision](../../../workflow/docs/development-workflow.md#decide-on-early-code-review) for the current candidate and reassess it when material risk changes. Use [readiness and triage](../../../workflow/docs/development-workflow.md#before-expensive-qualification) before expensive checks and [handoff checks](../../../workflow/docs/development-workflow.md#carry-checks-across-the-handoff) to transfer verified receipts and put one controller in charge of each remaining gate.

Follow [governing evidence collection](../../../workflow/docs/development-workflow.md#collect-governing-evidence-before-final-review) in the governing chat. Register each governing check or evidence job against the current candidate before dispatch, including delegated jobs. Reconcile exact receipts, failures and interruptions, then explicitly confirm the collected evidence before opening final review. Repeat confirmation when any governing evidence changes.

Preserve conditional early CODE and one independent final skeptical code-and-evidence review. Prepare the validated [evidence packet](../../../workflow/docs/development-workflow.md#bounded-incremental-evidence-review) and probe the actual reviewer's read-only boundary and access before review. The controller captures the reviewer's complete original native JSON and passes the validated final EVIDENCE response directly to `handoff.py verdict`. Use `handoff.py requests` for applicable non-final responses. Run requested checks through the controller and land only with a validated current verdict and recorded authority.

On resume, use the guide's shared `handoff.py resume` summary with the current checkout, candidate, attempts, owner decisions and provider state. Use `handoff.py next-action` after repairs and restarts. Follow its [repair routing](../../../workflow/docs/development-workflow.md#recovering-proof-after-repairs) to resolve failures before review, renew affected proof, carry forward verified unaffected proof and preserve unresolved obligations. Return an in-scope repair to the same final reviewer when the planner allows it.

## Deliver and close

At setup or Plan, confirm the project's [lifecycle policy](../../../docs/flight-lifecycle.md) and scope each flight-owned artifact. Reuse confirmed maintenance retention for the worktree, branch and private or ignored work when applicable. Record delivery, cleanup and retention authority separately. Delete a remote topic only under separate cleanup authority for the exact flight-owned ref at the verified merged head. In PR & Merge, account for artifacts, verify integration and complete authorized disposition before releasing execution ownership or closing the flight.

Run [status sync](../../../docs/status-synchronization.md) under the separate tracker grant at actual work start or resume, full review readiness, return to repair and accepted completion. Honor required-policy blockers and report advisory limits. Done requires verified full-issue closeout.

## Keep the current card available

Start or restore the card automatically on activation and resume. Follow the [controller status instructions](references/task-status.md) to prepare and check each controller reply. Keep routine replies free of the automatic status footer and report only the verified current verdict. Ordinary chat and raw reviewer JSON stay outside this rule.

Use the existing card lifecycle and `flightcheck-card` for recovery. Report browser availability from the verified browser-facing route and follow the helper's machine-specific action when needed. Operational recovery starts no development flight.
