# Project Settings reference

The [Next Phase 5 foreground recovery](next/recovery.md) uses separate viewing authorization with no Settings or persistent startup changes.

The [Checkpoint C Next source viewing preference](next/viewing.md#settings-troubleshooting-and-upgrade) is an independent owner-controlled opt-in. Installed setup and any material Settings presentation changes require their respective approvals.

For the proposed Next policy options and immutable signed scope, see the [Phase 4 policy table](next/client.md#capture-policy-and-authority-once). The Settings surface below describes the released product.

Settings configures persistent FlightCheck behavior for this project, for current
and future flights. Configured projects use the same private
`.flightcheck/project.json` as setup and `flightcheck config`. FlightCheck
contributors have owner-controlled review preferences in the private maintainer
state for their source clone. Contributor Settings exposes those preferences
and the selected flight's review policy without installing adopter configuration.

Edit the form and select **Save Changes** once. FlightCheck validates the draft,
prepares the revision-checked common update and applies it behind that button.
Success returns to Status. Validation, conflict or recovery errors stay inline and
keep the draft. **Cancel changes** returns to Status without saving. **[ STATUS ]**
also returns without saving. The matching **[ SETTINGS ]** link sits below and
outside the whole Last progress section, including when Details is closed.

Running checks finish under their captured settings. Eligible active work adopts
saved changes at its next safe execution boundary. Incompatible checkout policy,
frozen work or work on another host waits for reconciliation. Settings never moves
a running worker, rewrites historical results or expands its permissions. Only
affected checks and assumptions need revalidation; unaffected accepted evidence
remains available under the existing incremental review rules. Review defaults
are captured when a flight starts. The owner can explicitly revise the selected
active flight's policy through Workflow Settings.

## Open, enable and renew editing

Browser Settings is enabled by default for new and compatible configured projects.
Open **[ SETTINGS ]** from Status, choose **Enable editing**, then **Confirm**.
Use **Renew editing session** when prompted. The normal flow needs no terminal
command, owner-reference record, manually constructed URL, token or flight ID.
There is no approval inbox or request to another assistant.

Settings navigation requires a verified serving context and enabled browser
policy. An unavailable connection presents recovery guidance. Use the trusted
project or maintainer connection to restore editing. An older direct URL also
reports unavailability or recovery guidance. For a configured project whose
browser policy is disabled, use the documented configuration-file administration
procedure. For a contributor flight whose captured browser policy is disabled,
the owner reconciles that configuration through verified maintainer control
before reopening Settings.

The existing trusted project connection supplies a private browser binding. The
Settings service verifies the exact project and execution host, configuration
integrity, current browser policy and actual configuration-write permission.
Local opening happens on the browser machine; SSH opening uses the existing
authenticated connector and its verified browser-facing origin. A one-use private
handoff is removed from the address bar immediately. It never belongs in a shared
card link, snapshot or ordinary log. Merely opening a shared URL or pressing an
arbitrary Confirm does not confer editing authority.

The project browser context lasts at most eight hours. An editor session lasts
at most thirty minutes and cannot exceed that context's deadline. The server
checks expiry, revocation, project, host, origin and policy generation on every
operation. Same-profile/origin navigation and fresh tabs can reuse valid project
context; a legacy task capability stays limited to its exact original task.
Settings remains a project surface between flights, independent of a task card.

**Reconnect editing** restores lost or expired browser context through the
running Settings-only opener. The connector opens a fresh private handoff in the
selected browser; confirm to continue on the original page. The existing form,
revision and draft stay intact, including an unsaved policy change. Another
profile or origin receives neither authority nor the draft. Generic system
opening cannot promise to target an arbitrary embedded-browser profile.

If the opener is running but its SSH transport is interrupted, **Reconnect
Settings connection** makes a bounded attempt using the existing saved connection
and credentials. It does not edit SSH configuration or recover unrelated cards.
If the opener process itself is stopped, **Check connection** only checks
reachability: no supported browser-to-native start handler is currently exposed
for starting that process. The page reports this limitation and keeps the draft;
it does not claim successful reconnection or redirect the user to an approval
conversation. Connection probes and navigation do not extend authorization leases.

Renewal and reconnect never save the draft or replay an uncertain Save. When the
last Save result is unknown, reconcile it before another submission. Validation,
conflict and recovery feedback remains inline. Successful Save and Cancel keep
their approved return to Status.

## Enable browser Settings

One project policy, `browser_settings_enabled`, lives in the existing private
`.flightcheck/project.json`; an absent value means `true`. The authorized form
shows one **Enable browser Settings** checkbox. Turning it off takes effect only
through **Save Changes** and this confirmation:

> Settings will be disabled for all users. Re-enable it in the project configuration file.

A successful disable returns to Status and removes Settings navigation. Every
Settings page, asset and API is denied across applicable listeners, including
entry, renewal, browsing, preview/apply, interrupted-update recovery and existing
editing sessions. A stale tab, saved capability or Settings launcher's authorization
flag cannot bypass the policy. Status, flight execution and evidence remain
available. There is no browser-only administrator exception.

The common configuration metadata advances its internal policy generation on
each enabled/disabled transition. File-based re-enabling does not resurrect old
browser/editor sessions, even if no listener observed the disabled interval.
A fresh trusted browser binding is still required.

## Configuration-file administration while Settings is disabled

An administrator is someone with actual permission to modify the project's
configuration and transaction files on the execution host. OS root/admin group
membership is not required. People sharing the same OS account and configuration
write access have equivalent authority; this interface does not distinguish them.
Changing the policy adds no filesystem, client, network or provider permission.

The canonical policy location is `.flightcheck/project.json` →
`browser_settings_enabled`. Preserve the existing integrity contract: edit a
JSON **changes file**, then use the common configuration preview/apply transaction
to update that canonical file and its recorded integrity together. Do not raw-edit
hash-managed `project.json` or its installation hashes and expect reload to accept
it. This file-based path also permits other configuration changes while browser
Settings is disabled.

For example, in a private file outside the project, save:

```json
{"browser_settings_enabled": true}
```

From the configured project, use the existing configuration commands:

```sh
flightcheck config read . --json
flightcheck config preview . --changes /private/settings-change.json \
  --expected-revision REVISION_FROM_READ --reference local-file-administration \
  --plan /private/settings-plan.json
flightcheck config apply . --apply /private/settings-plan.json
```

Inspect the preview before applying it. `REVISION_FROM_READ` is the exact byte
revision returned by Read, not a policy generation or flight identifier. The
source entry point `python3 -B setup/install.py config ...` and installed
`python3 -B .flightcheck/install.py config ...` use the same operations. Invalid
values, stale plans, changed reviewed inputs, insufficient write access or modified
managed components are rejected without silently weakening integrity. Use the
existing common configuration recovery operation for an interrupted file update.

Listeners read the committed common policy on subsequent requests; no separate
browser defaults or manual reload of an integrity file is needed. After re-enable,
return to Status and establish fresh editing context. Old sessions remain invalid.
Existing pinned projects receive new helpers only through their separately
reviewed supported adapter/update path; live installations are never upgraded by
opening Settings.

## Advanced launcher

The explicit `flightcheck settings PROJECT --authorize-local-settings REFERENCE`
launcher remains an optional advanced entry point for a trusted host context. It
is not required for ordinary enabled-mode editing and cannot override a disabled
browser policy. Internal project/task identifiers and private handoffs are supplied
by the existing project connection, not entered into the page by the user.

## Defaults, saved values and scope

The form starts with the project's saved values, including preserved custom
values. A default below describes an unset/new configuration, not a replacement
for an existing owner decision. Setup may have confirmed project-specific values
or proposed detected resources; Settings does not invent discovered identities.

Project resource paths should normally be repository-relative. Absolute local,
`file:` and `ssh:` resource pointers are host-specific. Browsing always uses the
configured project's folder on the checkout host. Evidence, check commands,
reviewer-access instructions, delivery instructions, workflow references and
explicit minor-follow-up overrides are private host-scoped values in the common
model. Project identity and the host are not machine-wide configuration stores.

Every save requires the existing project capability and revision/conflict checks.
Changing a preference does not grant tracker, provider, reviewer, delivery or
cleanup authority. Mandatory ownership, protected-branch, checkout verification,
accepted-completion and preservation rules cannot be switched off.

## Project

Optional blank resources show **Not configured**. A known unavailable resource is
a different state: its saved reason appears inline. Blank input during an unrelated
save preserves that reason. **Clear saved problem** deliberately removes the note
on Save, leaving the resource unconfigured; choosing a replacement path replaces
it. No access failure is inferred merely because a field is empty.

| Control | Purpose and default | Choices, scope and effect |
| --- | --- | --- |
| Tracker | Main issue/follow-up destination; optional, otherwise Not configured. | One `resources.issue_tracker` pointer. Its adjacent arrow opens a credential-free HTTP(S) URL in a new tab. Saving changes where future tracker work looks; actual writes still need scoped authority. Inherited minor follow-ups follow this value automatically. |
| Style guide | Coding-convention file; optional or confirmed/detected existing pointer. | `resources.style_guide`. Browse selects a project file; a saved URL remains editable and Browse still selects host-project files. Distinct from Workflow instructions, which govern the flight process. |
| Documentation | Documentation folder; optional. | `resources.documentation`. Browse selects a directory on the project host. A pointer locates reference material; Save does not read its contents or run a documentation check. |
| Runbooks | Runbook file; optional. | `resources.runbook`, one file pointer despite the plural label. Browse selects a project file. Save never executes its commands. |
| Logs | Log destination; optional. | `resources.logs`. Browse can select a file or folder. Outside-project/private host destinations remain direct-entry pointers; browsing does not expose private evidence. |
| Other configured resource fields | Preserve additional project-specific `resources` keys; there is no second alias for a standard field. | Existing names become familiar labels. File/folder Browse is available where supported; URL arrows open supported destinations. The same missing/unavailable and path-scope rules apply. |
| URL arrow | Open the single URL textbox value without a redundant destination flyout. | Enabled for credential-free HTTP(S); opens separately with `noopener noreferrer`. It does not validate provider access or save edits. |
| Browse | Choose a host-project resource path without uploading a browser-local file. | See the chooser controls below. Selection edits the draft; Save is the only persistence action. |
| Clear saved problem | Remove a known unavailable-resource note deliberately. | Appears only for an actual saved problem. It changes the draft, and Cancel leaves the original record intact. |

## Project board and synchronization

The board is configured once. Its destination is dependent metadata for the one
canonical `status_sync` connection, never a second independently editable board.
Friendly names come from confirmed configuration or an authorized bounded read.
Settings never claims manual IDs were discovered or access-verified.

| Control | Purpose and default | Choices, scope and effect |
| --- | --- | --- |
| Board | Project-board destination; optional until synchronization is enabled. | `resources.project_board`. One URL field and adjacent arrow. A confirmed structured destination must match the canonical provider/project ID. An older string pointer is retained; enabling a new/unbound destination requires reading or explicitly confirming that board's connection. |
| Read board details | Resolve the entered board's friendly name, status field and options. | Explicit read-only use of the existing GitHub Projects v2 transport and credentials. It neither saves nor adds membership/grants; unavailable, ambiguous or incomplete results are reported honestly. |
| Synchronize status | Enable lifecycle status synchronization; default off (`disabled`). | Enabling uses advisory mode unless Required is chosen. Requires the selected board, field and five distinct existing option IDs. Turning it off hides mappings and preserves connection/option values. Exact issue-scoped, revision-bound write authority remains separate. |
| To do mapping | Existing board status for `todo`. | No invented default option. Select an observed status name; the common model stores its exact option ID. |
| Ready mapping | Existing board status for `ready`. | Same project/field and exact-option rules. Must differ from the other four mappings. |
| In progress mapping | Existing board status for `in_progress`. | Same rules; only synchronization behavior changes at a safe boundary. Sequence/Priority and manual/concurrent board decisions remain protected. |
| In review mapping | Existing board status for `review`. | Same rules. A mapping preference does not authorize broader board writes. |
| Done mapping | Existing board status for `done`. | Same rules. Done still requires accepted completion; saving this mapping cannot mark a flight complete. |

Advanced contains the following connection/policy controls once, rather than a
second editable copy of the board URL or ordinary mapping dropdowns:

| Control | Purpose and default | Choices, scope and effect |
| --- | --- | --- |
| When synchronization fails | Behavior when an enabled synchronization transition cannot be verified. | **Report and continue** (`advisory`, the enable default) or **Block the transition** (`required`). Disabled stores `disabled`; connection/options remain saved. Required blocks only the scoped lifecycle transition, not unrelated projects. |
| Manual board connection · fallback | Supply a known existing connection when the bounded read is unavailable. | Collapsed by default. Supported provider is GitHub Projects v2, explained as text; membership is always existing-only. There is no provider or membership selector offering unsupported choices. |
| Project ID | Exact existing project identity for the same Board field. | No fabricated default; reuse confirmed configuration. Private Advanced fallback, not a second project decision. |
| Status field ID | Exact existing status-field identity within that project. | No default or inferred field; reuse confirmed configuration or supply the known ID. |
| To do / Ready / In progress / In review / Done status IDs | Manual equivalents of the five mapping dropdowns when names cannot be read. | Each maps its corresponding logical state to one exact, distinct existing option. They feed the same canonical `status_sync.options`, not another mapping model. |
| Use this connection | Explicitly confirm this board and the supplied IDs. | Requires the URL, project, field and all five distinct IDs. Editing them invalidates the unsaved confirmation. This records an owner decision on Save and makes no discovery, membership or write-permission claim. |

Any adopted configuration revision change with synchronization enabled requires
reconciliation of the accepted exact-revision status authority, even if only a
resource changed. Save preserves the old grant, retry state and history; it cannot
silently bind authority to the new revision or reset retries.

## Workflow

FlightCheck evidence is recorded proof that a particular candidate meets the
agreed acceptance criteria. For example, a required test receipt records the
actual command, result, candidate and original output log. A screenshot of an
approved interaction or a report containing the results for an acceptance case
can demonstrate behavior in more detail. An independent reviewer assesses
whether the recorded results and witnesses support the claims.

The three checkboxes share the canonical `review_policy`. New contributors and
new adopters default to CODE review enabled, detailed evidence collection
disabled, and EVIDENCE review disabled. Existing configured projects without the
field and historical flights retain their previous policy. The owner may select
different defaults or explicitly authorize a flight-specific override.

Choose **Future flights** to view or change the defaults for new flights.
Select the identified **Active flight** to view its effective policy. Change the
same checkboxes and select **Apply to active flight**. Confirm the identified
flight, current revision and proposed changes. The revision becomes effective
at the next safe execution boundary. Running work keeps its original context;
the page shows a pending revision until the boundary is reached.

Required project checks, basic results, explicitly required proof, previously
collected evidence, and outstanding findings survive every policy combination
and active-flight revision. Enabling optional work schedules newly applicable
review or collection and missing proof. Previously verified required checks
can be reused when their actual bindings and inputs are still current. Reducing
review rigor does not dismiss findings or create an approval. Delivery and
cleanup still require their separately recorded authority.
If a required check declares a dependency on an effective review setting whose
value changes, its result needs renewal. A check with unchanged or unrelated
declared dependencies can retain verified proof when its other bindings and
inputs match.

| Control | Purpose and default | Choices, scope and effect |
| --- | --- | --- |
| Use FlightCheck by default for coding work | Activation policy; default unchecked (`opt-in`). | Checked means `default-for-coding`; the authorized Save records the activation decision internally. Only managed activation instructions change; surrounding project instructions survive. |
| Enable CODE review | Independent code assessment; default checked. | `review_policy.code_review`. Enables early CODE review for material risk and a final CODE verdict when EVIDENCE review is disabled. Turning it off skips CODE review preparation and invocation; EVIDENCE remains independent. |
| Enable detailed evidence collection | Collect detailed acceptance evidence, controls and applicable review inputs; default unchecked. | `review_policy.detailed_evidence`. Turning it off clears and disables EVIDENCE review; re-enabling collection leaves EVIDENCE review unchecked until selected. Required checks, basic outcomes and explicitly required proof remain. |
| Enable EVIDENCE review | Independent review of the code and collected evidence; default unchecked. | `review_policy.evidence_review`. Only available when detailed collection is enabled. Collection can remain enabled without EVIDENCE review. |
| Check name | Human label for one required check. | Setup requires actual project checks; a newly added row starts blank and must be completed. Host-specific check declaration, not a command execution. |
| Command | Existing non-mutating check's argument list. | Quote arguments containing spaces; shell expansion is not evaluated. Preserve existing command arguments unless changed. Save does not run the command. A changed check requires affected validation at adoption. |
| Classification | When that check is authoritative. | **Cheap check** (`cheap`, new-row default) or **Authoritative check** (`authoritative`). This labels evidence expectations; a cheap check cannot substitute for a required authoritative gate. |
| Add check | Add one draft check row. | New row has empty name/command and Cheap classification. Complete it before Save; it is not silently a runnable default. |
| Remove | Remove that check from the draft list. | No persistence until Save; the common model still requires a nonempty valid check list. Required native and delivery gates and checkout guards remain effective. |
| UI preview instructions | Project-specific instructions for the existing preview capability. | May initially be unset; if configured, use nonempty instructions. This records data, never starts a preview or forwarding framework. A change invalidates only affected preview assumptions. |

A configuration-file update uses the existing revision-checked operation, for
example with the new adopter defaults represented as:

```json
{"review_policy":{"code_review":true,"detailed_evidence":false,"evidence_review":false}}
```

An inconsistent combination (`evidence_review: true` with `detailed_evidence: false`)
is rejected before persistence. See the [workflow routing contract](https://github.com/spring-labs-inc/FlightCheck/blob/main/workflow/docs/development-workflow.md#review-policy).

The Recorded Verdict on Status comes from the applicable final assessment.

| CODE review | EVIDENCE review | Final outcome |
| --- | --- | --- |
| Enabled | Enabled | Independent EVIDENCE reviewer verdict |
| Disabled | Enabled | Independent EVIDENCE reviewer verdict |
| Enabled | Disabled | Independent final CODE reviewer verdict |
| Disabled | Disabled | CHECKS PASSED only when current required checks and obligations pass |

Each reviewer can issue approval, approval with nits, approval with observations
requiring the applicable owner decision, or REVISE. Pending or failed required
work prevents a successful final outcome.

### Lightweight efficiency measurements

FlightCheck retains a private `flight-metrics.json` measurement summary and
concise event records for selected flights, including when all optional evidence
collection and review are disabled. Measurements use existing check receipt and
review records, observed elapsed work intervals, and native client token counters
when available. They capture review-policy revisions, check attempts and reuse,
review outcomes, additional requests and distinct functional and process
findings. Work intervals are summed by activity and unioned for observed wall
time; concurrent work can overlap. Missing counters and uncertain attribution
are explicit. FlightCheck does not infer billed cost.

Native chat or client event transcripts can provide usage telemetry.
They do not on their own demonstrate acceptance behavior, which requires the
applicable recorded result or witness. The shared metrics helper automatically
records handoff commands and can retain an observed client session's counters
and timing from its native log. It uses the same private flight evidence
location and can summarize retained historical records read-only.

For maintainers, the shared helper is
`workflow/scripts/flight_metrics.py` (`.flightcheck/scripts/flight_metrics.py`
in an installed project). Its `summarize` operation takes the existing
`--task` and `--evidence-dir`; add `--read-only` when comparing an earlier
flight. The `observe` operation also takes the actual `--role`, `--client`,
`--category` and, where available, the `--native-log`, `--session` and
observed ISO start/end timestamps (`--started-at` and `--finished-at`).
For work during the same observed repair cycle, use the same `--cycle` identity.
Omitted counters or time attribution remain unknown. Cumulative native session
counters are counted once across resumed observations.

These measurements add no governing evidence gate. Required checks and
reviewer-requested proof are distinguished from optional collection overhead.
FlightCheck uses the measurements to compare ordinary contributor flights under
the owner's selected policy. [#249](https://github.com/spring-labs-inc/FlightCheck/issues/249)
uses the same measurements to evaluate improvements to the enabled detailed
collection path. Optional collection optimization and changes to the default
policy remain separate owner decisions.

## Checkout & Cleanup

| Control | Purpose and default | Choices, scope and effect |
| --- | --- | --- |
| Checkout choice | Required checkout isolation policy. | **Native choice (default)** (`native-choice`) or **Require a separate worktree** (`worktree-required`). Native capability may honestly be unavailable; the requirement never silently weakens. An incompatible existing worker stays in place and adoption waits for a compatible verified boundary. |
| Allow Git fallback when native checkout creation is unavailable | Permit the ordinary Git fallback within the flight's authorized scope. | Default unchecked. An authorized Save records its confirmation reference internally; it does not create a worktree or grant deletion authority. |
| Branch prefix | Prefix for owned implementation branches; default unset unless configured. | Use a prefix such as `codex/`; the combined prefix and branch suffix must form a valid Git branch. A changed prefix is enforced against actual worker branches at adoption; no branch is silently renamed or worker moved. |
| Additional protected branches | Add protections beyond the actual default branch. | Comma-separated literal branch names; default none beyond the default branch. The default branch is always protected and shown as explanatory text, not an optional checkbox. Authoritative repository protection still applies. |
| Automatic cleanup · Verified merged local branches | Preference to clean eligible owned local refs after verified integration. | Default unchecked. Requires current exact inventory/grants and ownership/preservation safeguards; Save deletes nothing and does not expand an existing flight's grants. |
| Automatic cleanup · Verified merged actual remote branches | Independent preference for actual remote refs. | Default unchecked. Distinct from local refs and remote-tracking observations; same exact authorization and verification restrictions. |
| Automatic cleanup · Verified merged temporary worktrees | Independent preference for disposable owned checkouts. | Default unchecked. Existing retained artifacts, protected checkouts, unknown native operations and reservations remain preserved. Per-flight retained items appear only in the read-only audit. |

Client worktree count, native retention and archive preferences remain in the
native client. Mandatory safe closeout and preservation are not Settings toggles.

At the normal lifecycle planning boundary, the confirmed effective preferences
select concrete `next_actions` for review from the existing verified, eligible,
explicitly granted inventory. Turning a preference off removes only its automatic
proposal. The artifact still requires the independent disposition and closeout
accounting. Save and proposal generation delete nothing, create no cleanup grants
and change no frozen decisions, retention obligations or reservations.

## Evidence & Delivery and remaining Advanced controls

| Control | Purpose and default | Choices, scope and effect |
| --- | --- | --- |
| Private evidence location | Private host directory for check/review receipts. | Required absolute, nonsymlink path outside the checkout; an existing directory must be owner-only (0700). Setup confirms it. Direct entry, not project Browse. Existing flight evidence is preserved; active adoption revalidates affected assumptions instead of relocating old results. |
| Review client | Intended independent review client. | **Codex** or **Claude**; an unset value prompts a choice, and an existing custom value remains selectable. A preference grants no access and does not establish a read-only reviewer boundary. |
| Delivery policy | Instructions for authorized delivery. | Schema default forbids provider writes without owner approval. Selector offers **Pull request and approved merge** or **Prepare review only**, retaining any saved custom policy. Host-scoped instructions never grant provider/merge rights; changed delivery assumptions need validation. |
| Use a separate minor-follow-up location | Enable a deliberate exception to the main tracker. | Default unchecked: `nit_tracker: null` inherits the current Tracker dynamically. Enabling reveals one nonempty Advanced override; disabling resumes inheritance without copying a tracker URL. |
| Minor-follow-up override | Explicit alternate notes/tracker destination. | Required only while its override checkbox is checked. Existing explicit strings are retained. Host-scoped; adjacent URL/Browse actions follow the same supported location rules and never grant writes. |
| Reviewer access | Required access/boundary instructions or reference. | Setup may record a pending probe rather than pretend access exists. Nonempty when configured. Host-scoped data; actual independent read-only access/write-rejection probes remain required. |
| Workflow instructions | Reference to project development/delivery rules (`policy_reference`). | Required nonempty setup/owner reference; use an existing path or instructions. Host-scoped private reference, with project-file Browse where applicable. Distinct from coding conventions in Style guide; Save never executes the referenced material. |
| Required runtimes | Recorded tools/versions the project needs. | Default empty list. One nonempty requirement per line; removing all rows clears the list. Host-recorded requirements for this project, not an environment manager: Save installs or executes no runtime. Changes require affected validation. |
| Details: validation and provenance | Inspect configuration source, scope, confirmation and structural validation. | Collapsed by default; metadata is read-only and not duplicated as ordinary input. Structural validity is not a claim of runtime/resource/provider access. |
| Confirm displayed suggestions | Deliberately confirm currently unconfirmed values. | Initially unchecked; appears only when applicable. Save records these exact displayed values through the common updater. Unchanged, unconfirmed suggestions are not silently elevated by an unrelated Save. |
| Runtime validation | Read-only status of the pinned executable and observation. | Uses the existing runtime identity; it is not a runtime selector or execution button. An unavailable/changed pin must be reconciled through the explicitly authorized terminal operation below. |
| Clear Settings navigation session | Forget this browser's retained editing context. | Clears retained context and locks the editing surface without changing configuration. Use the page's Settings-only recovery action to establish a fresh context. |
| Recover interrupted update | Restore the previous complete configuration after an interrupted transaction. | Shown only when recovery is actually needed. Uses the existing common recovery journal/backups; it does not discard unknown concurrent bytes or rewrite evidence. |
| Include permitted read-only remote observations | Add current remote observations to an explicit repository audit. | Unchecked by default; action-specific, not another persistent configuration setting. Uses existing permissions; no fetch/prune/provider mutation. |
| Run read-only audit | Inspect branches/worktrees, exact ownership, retained items and limitations. | Separate explicit action. No delete/archive/stash/commit/switch/native mutation, and no cleanup authority is granted. Individual retention records remain here rather than editable Settings inputs. |

## Resource chooser and page actions

The chooser is one compact scrollable folder tree with indented children, folder
and file icons, disclosure buttons and a single selection. It tries the current
draft location first, then the saved value. For example, `docs/style.md` opens
`docs/` with `style.md` selected. An actual missing/unbrowsable path or an outside
project/URL pointer produces an explanation before using the saved location or
project folder. No nonexistent selection is invented.

| Control | Effect |
| --- | --- |
| Folder disclosure | Expand/collapse one folder in the same pane using bounded host-project name/type reads. Hidden/private paths, symlinks and private evidence remain excluded. |
| File/folder row | Select exactly one item. File-only fields cannot confirm a folder; Documentation selects folders; Logs accepts either. No contents are uploaded or read. |
| Path/breadcrumb | Show the current directory and navigate to a project ancestor. Relative and absolute-inside-project current values are supported; outside-project host paths stay direct-entry. |
| Up | Navigate to the parent directory; disabled at the project root. It is in the navigation row, not the confirmation footer. |
| Clear selection | Remove the current picker selection, disabling confirmation; shown only when useful. It does not clear the configuration textbox. |
| Select file / Select folder | Confirm a compatible selected item into the draft textbox and close the dialog. This does not save project settings. |
| Chooser Cancel | Close the dialog and leave the textbox draft unchanged. Distinct from page-level Cancel changes. |
| Save Changes | One action validates, internally prepares and applies the existing authorized transaction. Success returns to Status; failure keeps the draft with an inline error. There is no second review screen. |
| Cancel changes | Discard unsaved page edits by returning to Status in the same tab/context. No configuration API write occurs. |
| [ STATUS ] / [ SETTINGS ] | Matching bottom-right navigation reuses valid project context. Disabled policy hides Settings; a public context still needs private project binding. |

## Transaction, adoption and evidence details

The common document revision is the SHA-256 of its stored bytes. Save recomputes
the internally prepared plan under the existing project transaction lock. Stale
revisions, changed preimages or component drift fail closed; concurrent owner
choices survive. Recovery retains the journal and original backups.

Within that lock, Save records eligible adoption intents before publishing the
canonical configuration. Intents contain only project/transaction locators, target
revision and decision reference, not another values store. A failed or interrupted
Save cannot adopt unpublished values; superseded intents remain recoverable.

The existing recorder holds a shared execution lease from initial context capture
through final receipt publication, inherited by its foreground child. Overlapping
checks finish with their old bindings; the last exclusive safe boundary consumes a
published intent. Worker captures participate automatically; a controller execution
capture explicitly opts in with `--adopt-project-settings`. Read-only verify,
audit, status and review admission never adopt; external commands are not universally
intercepted. Existing grants, captured snapshots, synchronization retry/history and
physical workers remain intact. Frozen delivery/disposition leases, unknown native
reservations and other-host work are honestly deferred.
An eligible verified paused flight also retains the Save intent. Its captured
settings stay unchanged until normal resume and the first safe execution boundary;
Save does not resume or relocate it.

Pass reuse stays strict about source, request, full input fingerprint, grants,
physical checkout/session, runtime and policy. A frozen
`--configuration-dependencies` JSON list may declare supported common setting
paths, including configured custom resources. Complete paths are validated: an
unknown child or child of a scalar cannot declare independence. Omitted/unknown declarations are conservative. Only valid same-
execution adoption history with unaffected dependencies permits reuse; mid-check
identity remains strict. Exact child dependencies distinguish siblings: a
documentation-only edit preserves unchanged style-guide-only proof, while a
resources-wide dependency remains affected. Historical adoption entries without
precise key-segment identity retain their conservative root-level meaning.
New adoption facts preserve key segments, so a literal custom name such as
`style_guide.notes` is separate from `style_guide`. Precise declarations use the
existing advertised paths; dotted custom keys require a broader dependency.
After check commands or classifications change, affected
frozen requests are blocked until the controller reconciles the exact command
and phase against the common model. The recorder's `--configuration-check NAME`
binds that selected check; handoff also verifies its current classification.
Settings never rewrites a frozen gate. A named check's current command and
classification are validated exactly without treating an edit to a different
check as an implicit dependency. Explicit catalog dependencies and unknown
assumptions remain conservative. The fixed internal preflight round trip declares
its own independence; it does not execute a project check. New generic checkout
contexts and handoff packets do not copy unrelated check argv: lookup stays
inside the private Registry and returns only the requested name/classification.
Historical receipts keep their original private bytes and authority; they are not
rewritten or retagged. Explicitly independent unaffected requests
may retain their original receipt and complete fingerprint. Accepted evidence is reused through normal incremental
review without retagging old receipts or historical results.

The terminal common interface still exposes explicit `config read`, `config
preview --changes FILE --expected-revision SHA --reference OWNER_REFERENCE` and
`config apply --apply PLAN`; these are the same functions the one-button UI uses.

### Runtime reconciliation

The configured project's existing Python is selected and confirmed in the
shared [#80 configuration model](https://github.com/spring-labs-inc/FlightCheck/issues/80),
`.flightcheck/project.json`. For a packaged installation, `.flightcheck/distribution.json`
records the requested absolute path, resolved executable path, SHA-256 of that
file, and observed platform, Python version, `sys.prefix`, `sys.base_prefix`
and `sys.executable`. The selected interpreter stays independent of the global
FlightCheck tool environment. Global tool replacement or removal leaves the
configured project runtime, project dependencies and installed project files in
place. Setup does not install project dependencies, activate an environment or
alter the project's PATH.

Structural Settings operations never execute a configured interpreter, including
an unavailable pin. A changed executable blocks ordinary configuration updates
and package upgrades. Packaged Doctor and local card commands require the
existing distribution pin and compare the recorded executable identity before
probing or launching the project interpreter. Repeated packaged setup has the
same requirement. A missing
`.flightcheck/distribution.json` blocks these packaged runtime paths, including
when the installed project was originally configured from source. Preserve the
project and restore its actual recorded pin for a packaged installation. A
missing or physically changed executable with a retained pin fails with recovery
guidance, without selecting another interpreter from PATH. Doctor additionally verifies the installed
helpers and card HTTP smoke check. A successful card operation establishes the
observed helper execution and card result for that invocation.

The identity observation is deliberately limited: the executable hash does not
authenticate the full standard library, dependencies, virtual-environment
configuration, environment variables such as `PYTHONHOME` or `PYTHONPATH`, or
operating system behavior. A launcher or wrapper can also depend on other files. The checks do not provide an
atomic guarantee against simultaneous external replacement of an executable.
A project must record relevant environment inputs and dependencies in its own
check configuration and evidence fingerprints where they affect the result.

For a missing or drifted interpreter with the distribution pin intact, obtain
the saved revision without probing the interpreter using `flightcheck inspect /path/to/project` (the configuration
revision). Use the separate existing terminal operation to select an existing
Python. Runtime preview checks that revision and owner reference before probing
the proposed interpreter. Review the external plan and explicitly authorize
Apply. A stale preview, inconsistent persisted configuration, or unauthorized
application fails without publishing new configuration or installing anything:

```sh
flightcheck config runtime-preview /path/to/project \
  --python /approved/existing/python --execute-approved-runtime \
  --expected-revision CURRENT_SHA256 --reference /private/runtime-decision.json \
  --plan /private/runtime-plan.json
flightcheck config apply /path/to/project \
  --apply /private/runtime-plan.json --execute-approved-runtime
flightcheck doctor /path/to/project
```

Direct-source setup also records a chosen path and observed Python version in
`project.json` and the installed verifier uses that path. A source-only
installation has no packaged distribution executable-hash pin, so this packaged
pin reconciliation operation requires an existing distribution pin. Genuine
direct-source projects retain their installed verifier (`python3 -B
.flightcheck/install.py verify --target .` using the existing project Python)
and project-local card helpers. They also retain explicit reviewed source
plan/apply from a pinned checkout. This runtime contract does not introduce a
migration or recreate a missing distribution pin.

Plugin installation adapters (#226 Claude Code and #227 Codex) retain ownership
of client discovery, installation and integration. They consume the existing
#80 shared project configuration and explicit setup and runtime reconciliation
flow for the packaged runtime; the adapter does not maintain its own independent
project interpreter selection or modify project dependencies.

### Existing pinned installations

Reads use the integrity-checked installed common model. A prior incompatible
adapter is read-only until an explicit bounded update from current reviewed source:

```sh
python3 -B setup/install.py config adapter-preview /path/to/project \
  --expected-revision CURRENT_SHA256 --reference /private/adapter-decision.json \
  --plan /private/adapter-plan.json
python3 -B setup/install.py config apply /path/to/project --apply /private/adapter-plan.json
```

The plan enumerates common model/updater/dispatch, required adoption helpers,
Settings assets and manifest components. It preserves the original workflow source,
distribution/runtime pins and untouched helpers, and records exact adapter source
and owner reference. Adapter reconciliation is never a side effect of opening,
reading or saving Settings. Unconfigured projects remain honestly Unconfigured.

The [destination inventory](settings-external-links.json) records existing Settings
and audit link families for later #83 work without publishing private destinations.
