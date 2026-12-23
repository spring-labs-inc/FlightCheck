# Status card presentation

The owner approved the [FlightCheck-Next Checkpoint D presentation](next/phase2-card-proposal.md). The local Next renderer uses this guide's shared visual assets and retains the hero, nine-stage two-column layout, local check rows, execution identity group and Details surface. Its pinned scoped issue is a distinct link near the task heading. Its separately attributed helper rows carry a separate stage, publication and progress timestamp. Routine helper progress uses the primary foreground; a stale helper shows its last recorded stage with a concise exceptional-state label. Skipped stages are explicitly labelled and optional EVIDENCE is disabled in Standard from the first display. Updating, Degraded, Paused and Disconnected use the attention color and labelled historical information on the governing card, with current approval suppressed. Pending, historical and unavailable are distinct text states. Narrow widths allow longer stage and identity labels to wrap in the existing columns. See [actual local screenshots](next/screenshots.md). This guide continues to describe the released interface as well.

The task card is the canonical reference. It uses the existing CSS variables in
`card.css`, with semantic aliases and shared component rules in `shared.css`.
Other palettes can map these roles without changing state meanings or adding a
second configuration system.

| Role / token | Default appearance | Use |
| --- | --- | --- |
| `--heading` → `--cyan` | Cyan | Branding and section headings |
| `--primary` → `--ink` | White | Task title, check names and primary content outside Work Links |
| `--support` → `--muted` | Muted grey | Metadata, counts and explanatory text |
| `--active` → `--warn` | Orange | Active Work Links, current stages and running indicators |
| `--success` → `--good` | Green | Completed Work Links and passed/completed indicators |
| `--attention` → `--warn` | Orange | Freshness/availability warnings, independently of running work |
| `--danger` → `--failed` | Red | Failed results |
| `--selection` → `--ink` | Contrasting foreground | Selected item border |
| `--focus` → `--cyan` | Cyan | Keyboard focus outline |

### FlightCheck-Next color hierarchy

Reserve yellow/amber (`--attention`) for exceptional conditions and actionable warnings. Use it sparingly and limit it to the affected status or warning text. The approved primary workflow current-stage treatment (`--active`) and green successful outcomes (`--success`) retain their existing semantic colors.

Related flights use cyan section headings, primary white (`--primary`) for the helper title, identifier, stage and descriptive text, and muted grey (`--support`) for publication and progress timestamps. Routine helper activity, including an ordinary updating state, uses the primary foreground. For an exceptional Paused, Degraded or Disconnected helper, highlight only the concise status label with the attention color; preserve the white link and last recorded stage. Links retain their underline, cyan keyboard focus outline and verified accessible destination. Apply this hierarchy to future secondary progress surfaces so they support the governing workflow without introducing competing attention colors.

Active, running and current item labels and status indicators use **700** weight.
Every other displayed item state uses **400**, including completed, failed,
unavailable, interrupted, stale, cancelled, skipped and pending. Headings and
Settings editing controls retain their existing typography.

Active items use orange `[ item ]` without a leading status arrow. This applies
to Work Links, current Workflow Stages, running Local Checks and applicable CI.
Accepted Work Link completion uses green `✓ item`, including completed Epics and
PRs. The reference shares its indicator's color. Navigation, disclosure and
separate external-destination arrows retain their existing purposes. Selection adds only a contrasting border; moving focus changes
only the focus outline. It never changes an item's status color or weight.

Task cards use the fixed dark Default or a selected/supported palette. Other
surfaces, including Settings, keep the existing browser light-appearance rules.
Palette consumers, including Omarchy, can override semantic roles with suitable
accessible colors. Symbols,
recorded status text and accessible names carry the same meaning without color.

## Work qualification and grouping

Only qualifying active/completed references appear. An explicit `work_status`
observation records `state`, `basis`, `candidate`, `observed_at`, and optional
`stale`. `started` establishes active work; `accepted` establishes accepted issue
or Epic completion; `merged` establishes confirmed PR completion. Pending,
unknown, stale or wrong-candidate observations do not qualify. Tracker OPEN or
CLOSED alone does not establish work underway or accepted completion. A current
issue explicitly associated with the displayed active flight can use that flight's
current stage. A current prepared PR observation can establish confirmed merge.
Parent Epics remain active until their required work has accepted completion;
controllers publish the agreed Epic classification and actual parent observation.

Each nonempty kind has its own row, with a blue Epic, Issue or PR label. Epics
retain their number and concise title; Issue and PR buttons display only their
numbers, with comma-separated references within each kind and no group separator.
Full titles remain in accessible names and selected details. Existing activity
ordering, underlying counts and eligibility remain; no count annotation is shown. A newly hidden/removed item loses
selection, details and its actionable destination; an outage retains last-known
qualifying data with a warning. An old activity timestamp alone is not invalidity.

## Checks, stages and destinations

Pending Local Checks are suppressed without changing their gate requirements.
When no check qualifies, the whole Local Checks section is hidden. Running,
finished and exceptional results remain visible. CI keeps its existing pending visibility and provenance.

All nine Workflow Stages remain visible, including grey pending placeholders.
Each saved flight keeps its captured order. Fresh flights use Plan → UI Approval
→ Implement → Cheap Tests → Code Review → Authoritative Gates → Evidence Review
→ Final Verdict → PR & Merge. The existing two-column layout, legacy identifiers,
symbols and state semantics are unchanged. Display labels are short, single-line
and clipped with ellipsis; the skipped suffix remains accessible but is not visible.

Work Link and CI labels select useful recorded details inside the card. A separate
`>` anchor opens the validated destination in a new tab with `noopener noreferrer`.
CI details retain status, commit, candidate, observation time and attempt when
known. Selection performs no provider refresh and does not verify evidence.
Settings read-only resource and audit destinations use the same disclosure plus
separate arrow pattern. Editable Tracker arrows, resource Browse controls, direct
Save/Cancel return to Status, bottom-right navigation, and the existing single
configuration/permission model retain their accepted purposes.

## Execution identity and freshness

An accessible group with no visible section heading appears below CI/task
details and above Card Status, even when those details are absent. Its four blue
labels are Candidate, Worktree, Branch and Checkout. The verdict stays in the
hero. A distinct Worktree path suffix disambiguates repeated repository basenames;
the Checkout field displays the authorized full local path. Host data remains
in the recorded identity and API without appearing in this group. Private paths stay on the
local/private card. The publisher consumes the existing checkout association and
actual Git observation; it does not select, adopt or recover a checkout. Missing,
mismatched and unbound identity is explicit, without a primary-checkout fallback.
A retained closed snapshot records historical execution rather than current
worktree existence. Concise historical or last-recorded qualifiers appear only
when needed. Browser localhost/forwarding ports are not execution hosts.

Each value is a keyboard-accessible copy control with a normal pointer and hover
underline. Candidate copies its full identifier even when visually shortened;
Worktree copies the displayed name, Branch its actual branch (or full detached
commit), and Checkout the full path. Missing or unrelated identity cannot be
copied. After a successful current write, a noninteractive `Copied` popup appears
25px right of the click at the same vertical position. At the right edge it flips
left with cursor clearance; keyboard activation uses the focused control's
position. It fades after two seconds and is then removed. Pending or failed writes
never show success; unavailable or denied access gives concise feedback. There
is no inline or bottom success message, and hover alone never writes the clipboard.

One expandable bottom Details surface carries the concise attention warning in
its collapsed summary and exactly two expanded operational lines. It consumes the existing progress/publication/connection observations.
Healthy polling or a heartbeat never renews meaningful progress, checks or verdicts.
Long-running work remains distinct from stale producer state; reconnect/resume
reports gaps and retains only still-qualifying selection. No refresh loop or
transport is added by this presentation layer.

## Canonical image and distribution

`docs/status-card-preview.png` uses synthetic task, checkout, host and branch data.
It depicts the shipped task card rather than a second visual implementation.
README wordart retains its accepted design. GitHub and first-party Homebrew
README links lead to the canonical repository documentation.

Published PyPI 0.1.0 metadata pins the earlier image at immutable commit
`08e7e15fca019ff6d00307fbaf31ebefebccc86b`. A repository image change cannot update
that published reference. Its affected rendering and a separately authorized
publication remain an explicit delivery obligation; source work alone does not
satisfy that public-image acceptance. This change authorizes no release or install.

View the shipped synthetic task with the existing loopback server:

```sh
python3 -B status-card/serve.py --port 0 --task-status status-card/example-task.json
```

Use the automatically printed route. Its static observations do not claim live
producer freshness or real tracker work. The example has no Settings capability
or provider-write grant.

In an installed reviewed runtime, use `.flightcheck/status-card/serve.py` and
`.flightcheck/status-card/example-task.json` instead of the source checkout paths.

### External destination inventory

| Surface | Interaction | Validation / boundary |
| --- | --- | --- |
| Epic, Issue and PR references | Select recorded details, then separate `>` | Existing credential-free HTTPS/query restrictions; protected new tab |
| CI observations | Select status/commit/candidate/time/attempt, then `>` | Same task-card URL validation; current/stale attribution is preserved |
| Settings read-only audit destinations | Native disclosure containing recorded destination and `>` | Existing Settings HTTP/HTTPS validation; no audit/cleanup permission added |
| Editable Tracker, Board and other URL fields | Existing adjacent direct arrow | Accepted Settings editing controls and validation, not a display-only item |
| Style guide, Documentation, Runbooks and Logs fields | Existing Browse control | Internal project picker; not an external webpage action |
| Bottom-right Settings / Status | Existing same-tab internal navigation | Existing project capability and safe Save/Cancel boundaries |

Current Settings resource fields are editing controls. No separate read-only
resource page is invented; the existing displayed-destination helper covers audit
reports and any recorded resource destination it renders. Branding, stylesheets,
picker breadcrumbs and history rows add no external webpage destinations.
