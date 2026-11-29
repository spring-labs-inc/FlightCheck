# Browser status throughout a selected flight

Use the standard browser card in every selected workflow, including Codex desktop/CLI and Claude TUI. On activation, allocate a task ID, private snapshot and available loopback port. Record them, start the listener and reuse the same task URL on resume. Publish the current candidate and only its actual verdict. On a candidate change or unresolved review, publish `Pending` immediately.

Before the first TUI reply, proactively tell the user: "Open the live FlightCheck card in your regular browser using the status link below; you can continue working in the terminal." Do not wait for a request to install or render it. Browser controls are optional; a text/ASCII replacement is unnecessary.

## Prepare and check every controller reply

Use the installed `.flightcheck/docs/status.md` for the configured interpreter, state directory and command paths. In the FlightCheck source checkout, the portable commands are:

```sh
python3 -B status-card/reply.py prepare --task TASK_ID --title "Task title" --details /private/flight-details.json
python3 -B status-card/reply.py check --task TASK_ID --phase update --reply-file /private/reply.txt
```

Initialize the private details file before the first reply. Declare all nine stages, one honest current stage, `check_plan`, and one current pending observation per applicable check (empty counts until real results exist). Include known issue/PR links or explicit `links_unavailable` reasons; do not invent work links. An empty check plan requires a `checks_unavailable` reason. Publishing a new nonempty `check_plan` removes the previous no-checks reason unless the update explicitly supplies a reason too; that contradictory combination remains incomplete. A planned unavailable check needs its own `reason`. See the complete [details schema](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/status-card.md#publish-work-links-and-evidence) in the upstream repository; installed projects use the schema below.

```json
{
  "stages": {
    "Plan": "current", "Interactive UI Approval": "pending",
    "Implement": "pending", "Cheap Tests": "pending", "Independent Code Review": "pending",
    "Authoritative Gates": "pending", "Skeptical Evidence Review": "pending",
    "Final Verdict": "pending", "PR & Merge": "pending"
  },
  "check_plan": ["Project checks"],
  "checks": [{"name": "Project checks", "state": "pending", "candidate": "CURRENT_CANDIDATE",
              "observed_at": "2026-01-01T00:00:00Z", "counts": {}}],
  "links": [],
  "links_unavailable": {"issue": "No tracked issue for this task.", "pr": "No PR yet."}
}
```

Use the actual current candidate and observation time, agreed gate names and known links. Later updates may omit unchanged sections. On candidate changes refresh the stage map and check observations explicitly. A title-only card is incomplete: active-flight HTTP returns 503, the existing browser view shows Snapshot unavailable, and prepare/check fail with actionable completeness diagnostics while retaining the URL. An observed listener is not readiness. Same-candidate changed check/CI observations clear old verdicts too. Low-level `--mode minimal` is only a labeled transport fixture and never active-flight readiness.

`prepare` publishes and verifies the checkout-host task page and current task/candidate snapshot, restoring a stopped listener on the recorded port. It returns JSON with `footer`, browser `guidance`, publication state and separate unobserved browser reachability/rendering. The maintainer `card` command now uses this same guard. It must not bypass SSH routing. A missing route or failed publication returns a plain status label and nonzero exit; retain host/user URL metadata privately for recovery, rather than presenting the host endpoint as a working card. Put the exact planned controller reply in a private file; `check` verifies its footer and current publication before sending. A zero exit means this explicit check passed, not that the client intercepted a message.

Use this sequence for **every user-facing controller reply**: start, progress/update, approval pause, blocker, repair, resume and final handoff. The `--phase` names are `start`, `update`, `approval`, `blocker`, `repair`, `resume`, and `end`; they share the same final-footer requirement. Put any actual current verdict above the link. Keep the footer in its own last paragraph, outside code fences. `--chat-phase start`, `update`, and `end` on the low-level publisher also keep the link last; only `end` adds a current verdict above it.

If publication or routing fails, report the concrete unavailable state and repair guidance with the known task link; if no URL was established, use the returned plain status label. A nonzero guard result never means live/ready. Keep the same route in private metadata; do not silently allocate another port, omit the status label, or broaden the bind address. A clickable footer is withheld until publication and a browser route are available.

Ordinary chat and raw reviewer JSON are excluded. `reply.py --context ordinary` and `--context reviewer` bypass before reading a draft, invoking Git/services or writing state. These commands return a separate diagnostic; they never rewrite the caller's reply. Do not append the diagnostic or a footer to native reviewer JSON. Reviewers must not run the controller commands or hooks at all; establish the enforced read-only and hook-disabled boundary separately.

## Local and remote browser routes

`--execution auto` uses common SSH/container markers as hints; use `--execution local` or `remote` when the environment is ambiguous. On a remote checkout, host HTTP success alone leaves the browser route unavailable. Arrange an approved loopback forward or use the client's supported preview forwarding, then pass its exact browser-facing loopback task URL with `--user-url http://127.0.0.1:LOCAL_PORT/task/TASK_ID/`. The listener remains on `127.0.0.1`; never bind it to a public interface. Preserve the prepared browser URL on every reply and resume. A changed execution context needs preparation again; a conflicting established URL needs explicit reconciliation.

For an SSH worker, initialize its private details first, then run `.flightcheck/status-card/connect.py` on the browser machine with `--ssh WORKER_ALIAS --checkout /absolute/remote/project --task TASK_ID --remote-python /configured/remote/python --remote-state-dir /same/remote/private/state`. In a source checkout use `status-card/connect.py --card-dir status-card`. The connector starts/restores the worker card, establishes a loopback-only forward with existing SSH authentication, and checks the task/candidate through the local endpoint before emitting its link. Reuse its recorded local port on resume. Failure must report a plain status label and actionable diagnostics; do not offer the worker's own loopback address as the user link. A remote worker cannot create or verify a forward on the browser machine by itself. Use the supported desktop forwarding route when available, or give this connector command for the browser machine. Do not launch a browser on the worker.

`--execution auto` is a hint, not proof of locality: use the client's observed SSH-worker context with `--execution remote` when markers are missing. Use `--execution local` only for execution on the browser machine. Record host HTTP, client forwarding/reachability, and browser rendering as distinct observations. Only report rendering after desktop inspection or an owner observation.

Before any URL question, inspect supported native browser/preview APIs and saved compatible connector metadata. A queued preview request is only a request: it may render for the owner while its API returns no browser URL. Do not ask the owner to paste that URL as the normal bridge. When browser inventory and browser-machine endpoint reads are supported, retain their actual private observations and pass `--browser-observation /private/browser.json` to `prepare` or maintainer `card`. The helper discovers the exact task/candidate route, returns a `browser_action` (`keep`, `reveal` plus `tab_id`, or `fallback`) and leaves rendering unobserved without an actual render observation. Perform a returned reveal through the supported client; a reveal request does not establish visibility. Refresh observations after candidate changes, on resume, and when transport fails; never synthesize capability or endpoint fields from worker HTTP.

See the [source route-observation contract](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/status-card.md#automatic-route-discovery-and-connection-reuse) for the private observation fields. The observation must be owner-only, at most thirty seconds old, and match the `context` returned by current preparation (host, repository and session). The shared `task_tab.py --task TASK --candidate CANDIDATE --publication-port PORT` consumes the same inventory on stdin without opening a tab or creating a transport. Existing `task_tab.py --task TASK` remains compatible for tab-choice-only callers.

The existing browser-machine connector remembers successful connection configuration privately, separately from per-task route/forward state. After one successful `connect --ssh EXISTING_ALIAS --checkout /remote/project ...`, subsequent calls can omit `--ssh` and reuse a unique compatible profile. Supply the new checkout/task for a new flight; the remote host/repository and NEW endpoint/candidate are verified before adopting its route. Multiple compatible profiles require one `--profile ID` selection, not a URL. A missing profile needs one existing SSH alias/configuration selection on the browser machine. Do not edit SSH configuration, request credentials, scan ports or stop an unrelated listener. A conflicting saved port remains unavailable; explicit `--reconcile-route` with a verified replacement route/`--local-port` records a deliberate reconciliation without silently changing the established route.

If inventory, browser-machine execution or authentication is unavailable, retain the concrete limitation and use the connector command as the minimal once-per-connection fallback. Keep mandatory publication/delivery blockers intact. An owner-observed render can confirm the observed title/task, but cannot supply an unobserved forwarded origin or exact candidate. Changed-product-UI approval remains separate; route setup and opening the status card do not approve a changed UI.

## Client capabilities and hooks

The portable guard is an explicit controller pre-send check, usable without modifying client permissions or settings. It does not intercept streaming, intermediate or interrupted messages automatically. The controller remains responsible for the prepare/check procedure on every selected-flight reply; native apps can emit unchecked messages if that procedure is skipped. Record this limitation with the project's qualified client scope. Preserve any skipped check as a failure and correct the next reply with current preparation, an exact-draft check and the same task footer. A correction does not retroactively validate the earlier message.

The existing Codex Stop guard checks only the event it receives. A Stop hook alone is not proof of coverage for progress, permission pauses, interruptions or reviewer isolation. Do not enable new hooks by default or translate client hook schemas mechanically. If a client offers a message adapter, probe its actual event coverage and keep executable hooks disabled in read-only reviewers before claiming enforcement. A requirement for automatic pre-delivery interception needs a separately supported, verified mechanism. The [native qualification report](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/claude-trial-report.md#accepted-native-app-scope) records the current owner's acceptance of the manual-guard scope, without extending that decision to other projects or untested runtimes.

## Publish work links and evidence

Use the publisher's `--details` option for curated JSON updates. At activation publish the agreed issue and epic links, and add the verified PR link when it exists. On each check start and outcome, publish the latest check summaries from recorded native evidence, including counts only when reported. When the project uses CI and the workflow observes a provider result, publish its PR or post-merge status with the checked commit, candidate, observation time, and run URL when known.

Give each work link a short reference such as `#12`. Include the title, a brief description, and the tracker's `updated_at` and `created_at` times when available. The card shows the title and description when the user selects the item. Links, local checks, CI observations, and history appear newest first across their section. Use original observation and modification times when available so the order reflects the latest activity.

Publish the checkout's short display name as `worktree`. Keep the filesystem path in the private workflow record. Update the name if the task moves to another checkout.

Publish a `stages` map using the captured FlightCheck stage identifiers and order (fresh flights follow the README). Mark stages completed after their requirements are met, skipped when they do not apply, and current at the actual active stage. Stages after the current stage cannot remain completed. The publisher records state-change times in `stage_updated_at` while preserving the defined sequence. Supply original stage times in that map when available. On a repair return, update the map to show the current stage and reset later completions to pending. On a candidate change, provide the newly verified map alongside the candidate or leave stages unpublished until verified.

For a linked issue with a recorded flight association, include that flight's task ID as `flight`. For other flights, publish candidate-bound stages in `tracked_flights` using the actual workflow records. Refresh those observations on stage or candidate changes. If the new candidate has no recorded stage, clear the previous stage for that flight.

Append iteration events for actual repair returns, check reruns, and independent review outcomes. Reuse IDs from the underlying records so a resume or retry cannot duplicate history. Keep earlier events and record new attempts separately. The active workflow publishes updates from parallel checks through the same task snapshot. Keep raw evidence and secrets private. Treat all card content as informational.

New cards capture `workflow_version: "ui-after-plan-v1"` and display Plan → UI Approval → Implement → Cheap Tests → Code Review → Authoritative Gates → Evidence Review → Final Verdict → PR & Merge, using the existing two-column layout and symbols. Saved missing-version cards retain legacy order and labels. Stage IDs remain `Interactive UI Approval`, `Independent Code Review` and `Skeptical Evidence Review`; never rename saved keys or silently reorder a flight. Lightweight interactive prototyping/loading checks belong in Plan; obtain approval before full implementation. Non-UI routing is explicit Not applicable; reuse and scoped waiver remain separate decisions.

## Optional embedded-browser integration

On activation and resume, check publication on the checkout host. Verify that the task page and its `status.json` respond with the expected task. Restore a stopped listener using the recorded local URL and port if available and permitted. A successful host request verifies publication.

When desktop controls are available, selected-flight activation MUST use the exact current candidate: `task_tab.py --task TASK --candidate CANDIDATE --publication-port PORT`, or `prepare --browser-observation`. This is the authoritative action decision. The task-only helper is a legacy navigation interface and MUST NOT override selected-flight discovery or authorize keeping/revealing a stale-candidate tab. The forwarded origin can differ from the worker origin. Inventory actual tabs and browser-side endpoint snapshots using supported APIs, matching the full loopback task path and current candidate. Set capabilities true only when the client exposes them; use `tabs: null` when inventory is unavailable.

| Browser state | Action |
| --- | --- |
| Exact current endpoint and matching visible tab are verified | Keep the existing tab. |
| Exact current endpoint and hidden matching tab are verified | Reveal the returned tab ID through supported controls; do not activate a wrong-candidate tab. |
| Exact current endpoint is verified and no matching tab exists | Open that verified route once through supported controls. |
| An open request is queued but no tab is observed yet | Record requested activation; re-inventory without opening duplicates. Visibility/rendering remain unobserved. |
| Inventory, route identity or controls are unavailable | Use the existing connector fallback; retain a plain unavailable footer until the route is verified. |

Unknown visibility uses the fallback and never establishes rendering. Recheck inventory before opening a new tab while navigation settles. Use observed `endpoints` for a verified route before a tab exists and `activation: {"status":"queued","url":"EXACT_VERIFIED_URL"}` for an actual queued native response. A queued response without an independently verified endpoint supplies no working route.

Private native/connector observation verification binds the actual candidate, session and observation time. It expires after thirty seconds and cannot be renewed by worker publication or an ordinary reply check. Refresh native observations or rerun the compatible browser-machine connector; neither needs a URL question. The connector preserves the selected controller's session binding and performs a read-only host/repository identity check before mutating preparation on a reused profile. A changed observation session requires fresh evidence; connector calls are alternate route callers, not controller ownership transfers.

Retain an owner-supplied manual destination as separate per-task connection configuration, with exact host/repository/recorded-checkout identity and original declaration provenance. An authorized PM/worker route handoff uses `--reconcile-route` once without a URL; subsequent no-URL preparations/checks reuse only those recorded callers. Explicit declarations also record their actual caller. This grants no editing or owned transport/process authority, never imports another session's fresh browser observation, and always leaves manual browser reachability/rendering unobserved. Unknown callers or scope changes remain unavailable while preserving the known URL. Do not ask the owner to paste it again for the same recoverable connection; retain observed failures and reconcile them. Actual negative endpoint observations continue to block a working footer.

Check the displayed task, route diagnostic, and `Snapshot rendered` separately. On a forwarded connection reset, restore the checkout-host listener first, then reload the existing tab. If the client needs a fresh forward, use its supported navigation or direct the owner to the opening link. Avoid creating duplicate tabs when the original tab still exists. Report browser verification only from the desktop view or an owner's observation.

The portable reply rule above applies whether embedded controls are available or not. A desktop tab is an optional presentation of the same task snapshot.

## Automatic progress and honest observation

Preparation registers the selected task and current private details source for bounded automatic publication. Keep meaningful progress, producer heartbeat/publication and browser receipt clocks separate; heartbeat or successful polling never renews evidence, verdict or stage times. Register controller-owned worker/reviewer lifecycle observations through the status helper while retaining enforced read-only reviewer access. Native checks project actual start/heartbeat/outcome without changing their original receipts or exit status. Do not infer review progress, a verdict or stage completion from a live process.

Use the [status-card freshness contract](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/status-card.md#progress-freshness-and-bounded-recovery) for five-second event publication, ten-second heartbeat, thirty-second staleness, five-second polling with 4.5-second request deadline, 120-second ownership leases, three bounded recovery attempts and eight-hour monitor lifetime. A suspended host has no active-execution latency guarantee; resume must disclose the observation gap. Stop unnecessary monitoring on closeout, retain skipped/pending stages honestly and never treat healthy HTTP serving old producer data as live work. Preserve last-known Work Links during transport failures with a warning; actual reference invalidity is a separate decision.
