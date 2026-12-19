---
name: flightcheck
description: "start a flight — e.g. flightcheck issue #42"
---

## Own the flight

On invocation, act as PM/Overseer. For a named issue, resolve the exact repository, the live issue and the authoritative project board where configured. Use the issue's scope and acceptance criteria. Check the Registry for an active flight before creating a checkout. Resume its verified checkout and private evidence. Honor explicit Plan-only, read-only and bounded non-issue requests. Read-only requests stay within inspection, and Plan-only requests stop at the Plan boundary.

For a full flight, coordinate implementation workers and separate independent reviewers as the workflow requires. Continue through routine handoffs, checks and in-scope repairs. A Plan summary and a worker handoff are milestones on a full flight. Honor opt-in repair checkpoints. When approval, scope, authority or an external blocker needs the owner, give the exact decision and continue authorized work that can proceed while it is pending.

In Plan, record the delivery policy, target and actual authority. Follow the ordinary PR and merge flow under the recorded grant once the current final disposition and required approvals permit it. Ask only for missing authority. When work actually starts, run status-sync for the linked issue using the project’s mapped in_progress status and the existing tracker-status grant. Update the linked GitHub issue when authorized. Verify integration and accepted closeout before marking the flight complete.

Offer **Land and clean up** at Plan or when the owner grants landing authority. Use the [landing continuation](../../../docs/flight-lifecycle.md) to record separate delivery and exact cleanup grants from that decision. Prepare with the current validated review verdict or configured no-EVIDENCE disposition, including any candidate-specific approval for observations. After the provider merge, continue through `lifecycle finish-landing` from retained same-clone control under the recorded scope. Report the verified disposition on the card and resume pending cleanup with its original leases. Existing merge-only grants keep their scope.

## Plan and implement

Use the small first-flight guide linked from the [project workflow](../../../workflow/docs/development-workflow.md) when adopting the evidence helpers. Before editing, record scope, acceptance proof and delivery authority. Run the related-work detector and bind the actual native checkout and pinned base using the [checkout contract](../../../docs/checkout-verification.md). Follow its protection and isolation rules, and reconcile checkout changes before resuming work or delivering.

Read the project's three [review settings](../../../workflow/docs/development-workflow.md#review-policy), and capture the effective `review_policy` for this flight at Plan. Consult `handoff.py policy --task TASK --evidence-dir EVIDENCE` before preparing any reviewer or optional detailed evidence. The saved flight policy governs every later candidate and resume. Fresh adopters default to CODE on, detailed collection off, EVIDENCE off. Legacy projects and flights retain all three enabled. EVIDENCE review needs detailed collection; CODE is independent. Mandatory project checks, acceptance and delivery remain in force. Reconcile a captured project-mandated review or detailed collection conflict before proceeding.

With detailed evidence enabled, record applicable acceptance cases, native proof, and control witnesses; set `governing_evidence: true` on new tasks before [handoff preflight](../../../workflow/docs/development-workflow.md#acceptance-proof-and-handoff-preflight). When an independent reviewer is enabled and the detailed Plan challenge applies, give that role the scope-only brief before the implementation narrative. Retain its actual proposal and map cases to exact witnesses and controls. When collection is disabled, omit the optional detailed Plan challenge, controls and report preparation; still preserve any explicitly required cases, controls and artifacts. With both reviewers disabled, do not launch a Plan reviewer. Record the bounded acceptance criteria and exact project checks in all configurations. Complete preflight, preserve the frozen contract and implement from the prepared brief.

Use the [proportional check selection rule](../../../workflow/docs/development-workflow.md#select-proportional-checks) to record the project's native check commands, scope and reason. Keep mandatory gates and frozen requirements in force.

For UI work, present a lightweight interactive prototype during Plan, after minimal loading and interaction checks. Route to UI Approval before full implementation. Record why UI Approval is inapplicable for non-UI work. Follow the captured workflow version on resume and revisit approval only for affected material UI changes, applying the guide's rules for reuse and scoped waiver.

## Qualify, review, and repair

Run cheap checks after implementation and repair failures before review. If CODE is enabled, record the [early CODE decision](../../../workflow/docs/development-workflow.md#decide-on-early-code-review) for the current candidate and reassess it when material risk changes. Use [readiness and triage](../../../workflow/docs/development-workflow.md#before-expensive-qualification) before expensive checks and [handoff checks](../../../workflow/docs/development-workflow.md#carry-checks-across-the-handoff) to transfer verified receipts and put one controller in charge of each remaining gate.

When detailed collection is enabled, follow [governing evidence collection](../../../workflow/docs/development-workflow.md#collect-governing-evidence-before-final-review) in the governing chat. Register each governing check or evidence job against the current candidate before dispatch, including delegated jobs. Reconcile exact receipts, failures and interruptions, then explicitly confirm the collected evidence before the applicable final review or no-EVIDENCE disposition. Repeat confirmation when any governing evidence changes. With collection disabled, retain the basic recorder outcomes and required artifacts without optional detailed collection jobs.

Follow the captured reviewer settings. If `code-review` or `review` reports `review_skipped: true`, mark the corresponding stage skipped and do not prepare that review packet, probe access, invoke the reviewer, or enter its repair loop. Applicable CODE still uses the compact `code_evidence` packet when detailed collection is off, with the actual read-only access probe and original native response recorded through `handoff.py requests`. When EVIDENCE is enabled, prepare the validated [evidence packet](../../../workflow/docs/development-workflow.md#bounded-incremental-evidence-review), probe the actual read-only boundary, and pass the independent reviewer's complete native response directly to `handoff.py verdict`. If EVIDENCE is disabled, preserve the configured collection work (when enabled), then obtain `handoff.py disposition --task TASK --evidence-dir EVIDENCE`. A ready `CHECKS_PASSED` result means the required checks and applicable CODE obligations passed and EVIDENCE was skipped. It carries no independent final approval. Address its actual blockers. Run required/requested checks through the controller and land only with a current validated disposition and recorded authority.

On resume, use the guide's shared `handoff.py resume` summary with the current checkout, candidate, attempts, owner decisions and provider state. Use `handoff.py next-action` after repairs and restarts. Follow its [repair routing](../../../workflow/docs/development-workflow.md#recovering-proof-after-repairs) to resolve failures before review, renew affected proof, carry forward verified unaffected proof and preserve unresolved obligations. Return an in-scope repair to the same applicable reviewer when the planner allows it. Disabled reviews stay skipped.

## Deliver and close

At setup or Plan, confirm the project's [lifecycle policy](../../../docs/flight-lifecycle.md) and scope each flight-owned artifact. Reuse confirmed maintenance retention for the worktree, branch and private or ignored work when applicable. Record delivery, cleanup and retention authority separately. Delete a remote topic only under separate cleanup authority for the exact flight-owned ref at the verified merged head. In PR & Merge, account for artifacts, verify integration and complete authorized disposition before releasing execution ownership or closing the flight.

Run [status sync](../../../docs/status-synchronization.md) under the separate tracker grant at actual work start or resume, full review readiness, return to repair and accepted completion. Honor required-policy blockers and report advisory limits. Done requires verified full-issue closeout.

## Keep the current card available

Start or restore the card automatically on activation and resume. Follow the [controller status instructions](references/task-status.md) to prepare and check each controller reply. Keep routine replies free of the automatic status footer and report only the verified current verdict or no-EVIDENCE disposition. Ordinary chat and raw reviewer JSON stay outside this rule.

Use the existing card lifecycle and `flightcheck-card` for recovery. Report browser availability from the verified browser-facing route and follow the helper's machine-specific action when needed. Operational recovery starts no development flight.
