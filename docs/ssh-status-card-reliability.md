# SSH status-card reliability and qualification

This contract governs the journey from a registered flight to an owner-visible status card. It applies to contributor and configured-adopter projects, and to the installed and source helper combinations actually exercised. The initial environment is Codex Desktop on a browser Mac connected through an authorized SSH profile to a macOS worker. Other clients and platforms require their own measured results. A local client provides a control for the renderer and publication without the SSH boundary.

## Identity and authority

The private [flight Registry](checkout-verification.md) owns the flight identity, execution checkout and lifecycle. A new candidate changes the current proof binding but does not create a new flight or authorize a second card. A browser route is associated with the exact flight and task. Verify the actual registered checkout, candidate and projection revision before attributing a response or render. Keep retained historical observations with their original identity and age.

Viewing intent, transport ownership, producer authority, Settings authorization and delivery grants have independent lifetimes. A browser endpoint, tab or opening request grants no authority to renew producer activity, edit Settings, approve evidence, land or dispose of a flight. Existing runtime generation and retention interfaces establish ownership and scope. Discovery and audit observations authorize no disposal. Only registered controller or work activity renews a producer; a paused flight must remain intelligible as paused where a view is available.

The approved recovery direction is a single opt-in browser-machine recovery owner using the existing connector infrastructure. It reconciles authorized viewing intent with the actual route, preserves a stable browser-facing loopback address across candidate changes and reconnection, and restores the correct selected card automatically when prerequisites return. The view retains a truthful last-known projection during outages, including observation age; unverified current verdicts are suppressed. Routine recovery after configured setup requires no copied paths, ports, URLs or owner-written SSH commands. The downstream connector and renderer issues own the implementation and its separately approved startup, storage and presentation decisions.

## Observations

Use a private append-only measurement record for each attempt. Bind each observation to the exact flight ID, task ID, candidate identity, Git revision, projection revision, scenario/event ID, machine role, UTC and local monotonic clock or elapsed time. Retain the original values and observations for failed or interrupted attempts. An unknown value carries a reason and a record of the attempted capability; it never becomes a passing observation by inference. A projection revision identifies a published state within its flight; a Git revision identifies source; the candidate identifies the actual proof input. Compare each on its own terms.

| Observation | Minimum witness |
| --- | --- |
| Snapshot recorded | Owner-only snapshot read and validated for the selected task/candidate, completeness and projection revision. |
| Worker page and status published | Actual worker-loopback page and status requests, transport/HTTP outcomes and the validated response identity. Record page and status separately, including incomplete status or refused connections. |
| Browser-machine endpoint verified | Browser-machine request through the actual authorized route, verified owner/process generation, page/status result and exact task/candidate/revision. Record any mismatch or unavailable route. |
| Opening requested | Actual native opener invocation and result, requested destination if returned, and attempt identity; distinguish queued, rejected, unavailable and completed requests. |
| Renderer completion | An observation from the selected browser surface that rendering for a particular revision completed. Record the available capability and actual DOM/render witness. A successful HTTP fetch or native opening response supplies no renderer witness. |
| Visible render | An independently inspected foreground view, or explicit owner observation with time, identifying the displayed task and visible revision/progress where observable. If exact revision cannot be observed, record identity/revision as unknown and retain the separate endpoint observation. |
| Current progress | A meaningful stage, work, candidate or check change originating in current authorized producer activity and independently witnessed in the foreground view. Keep publication heartbeat, activity age, owner expiry and observed progress distinct. |

An observation can establish one layer while another layer fails. Examples include a complete saved snapshot with a refused worker connection, HTTP 200 with an expired producer, and a queued open without a known browser URL. Store the failed layer and the actual diagnostic privately. When a worker publishes successfully and the client cannot inspect the browser, attempt the supported opening capability independently, record whether a browser-machine route was verified, and retain actual visibility as unknown until observed. Do not request another automatic opening merely because a prior request is unresolved.

Record the original trigger time and first qualifying observation time. On a single machine use monotonic elapsed time. Across machines correlate a common event ID and use both UTC clocks with a measured offset/uncertainty (for example, multiple timestamped read-only round trips, retaining send and receive times and the remote timestamp). Where clock uncertainty or a missing witness prevents a bound, report the measurement as unknown or a time interval; never round it into a pass. Record when awake, authorized and authenticated prerequisites have actually returned for recovery journeys.

## Targets

| Journey | Start | Completion | Target |
| --- | --- | --- | ---: |
| Configured first visible render | Authorized activation of the exact registered flight with configured prerequisites | Matching foreground render | 30 s |
| Meaningful progress visible in the foreground | Recorded meaningful producer change | Matching change visible in foreground | 15 s |
| Visible transport failure warning | Observable loss of the required browser route | Visible transport warning | 10 s |
| Visible stale producer warning | Recorded producer expiry or freshness threshold | Visible stale-producer warning | 40 s |
| Connectivity recovery | Verified return of awake, trusted, authenticated connectivity | Matching visible render | 30 s |
| Client restart or login recovery | Client can operate and all required authorized prerequisites have returned | Matching visible render | 60 s |
| Recovery following reboot | Both machines are available and authenticated prerequisites have returned | Matching visible render | 90 s |

Report endpoint restoration time separately, even when renderer or foreground proof is unavailable. For every target record the observed latency, uncertainty, outcome (`within-target`, `missed-target`, `unknown`, `not-exercised`), and any required manual action. In an initial baseline, a failed or unobserved target is an actionable measured limitation; it is carried through the downstream integrated qualification. Zero duplicate automatic openings, incorrect flight/candidate attribution, false current verdicts or unauthorized lease renewals are allowed. Record actual occurrences and evidence gaps separately. An isolated observation of no duplicate does not establish a universal guarantee.

## Baseline protocol

Record both machines' roles, OS/architecture and actual native client/runtime versions, installed CLI and helper source revision/digests, invoked interpreter and entry point, authorized SSH profile/trust binding, route owner, registered runtime identities/generations and clock references. Use a separately authorized disposable state root and isolated project/checkouts, never an active flight. Use actual authenticated SSH and the native browser surface; offline fixtures and real source tests are separate controls. Keep provider writes disabled, listeners loopback-only and evidence private. Preserve the originally installed bytes and identify any source/installed protocol difference. Product installation, persistent startup operation, changed visual design, disruptive trials and delivery each require their applicable owner decisions.

Create two disposable contributor flights on a pinned project and two disposable flights on a freshly configured adopter of that pinned source, with a local control. Register each flight with verified ownership and independently compute its candidate. Run the first and subsequent flight against the same authorized connection profile where compatible. A changed checkout, helper or authority must be deliberately recorded. Record actual automatic behavior before any supported recovery action; when a manual action is necessary, retain its layer, rationale, time and exact result. Never conceal initial failures by restarting the timer after intervention.

For each applicable flight, use the following correlated event sequence. Every transition has a worker record followed by an independent browser-machine observation or explicit observation limit.

1. **P0, activation.** Record the verified initial task/candidate and complete Plan projection, worker publication, authenticated browser route, opening action and first visible render. A route is accepted only from actual endpoint/task identity, never from a copied worker URL. For a later flight record whether the existing profile was reused automatically, with any ambiguity or intervention.
2. **P1 and P2, meaningful progress.** Run a named fixture-native check with a controlled execution window that permits sampling while it is running. Witness actual start and recorded completion, and compare foreground progress times. Keep outcome proof and exact invocation. Never report a pass from a synthetic count or a guessed result.
3. **Candidate rollover.** Make a harmless change committed exclusively in the disposable checkout. Record before/after candidate and Git identity, gaps or incomplete status responses, retained task identity, invalidation of old check/stage/verdict claims and the first current projection/visible result. A deliberate incomplete projection may expose HTTP 503 independently of route loss.
4. **P3, long unchanged work.** Run at least five minutes of actual fixture work with registered producer heartbeat, but no fabricated meaningful progress. Sample the worker and browser endpoints, foreground status, producer expiry and activity age. Verify that heartbeat updates are distinguishable from meaningful progress.
5. **P4, pause.** End legitimate work/renewal, record the last valid producer lease and observe natural expiry. Sample endpoint and publisher/producer states through the stale-warning target. If transport or a connector renews the producer without authorized work, retain the observed lease changes and exact caller. Verify last-known status and its visible warning independently from HTTP success.
6. **P5, resume.** Resume the same flight through the supported controller path. Measure current endpoint restoration and independently observed foreground freshness, keep the same flight identity and established route where valid, and record all intervention.
7. **P6, isolated listener interruption.** With separate explicit scoped authority, observe the exact registered listener generation, request its cooperative stop, and sample worker/browser results through recovery. Preserve actual old/new generation, any transport failure and warning timing, and actual rendered recovery. Never signal an unrelated process, stop an unverified port owner, or suppress retries by modifying an existing profile. If the recovered worker endpoint precedes a visible outage, report the observed duration and the warning target's applicability. Check neighboring fixture resources and retained observations before and after.

Keep the local control logically equivalent where capabilities allow. An absent capability is a recorded qualification limit. Do not exercise client restart, sleep, reboot, network change or persistent startup without their separate authorizations. Capture all fixture resources and their exact identities and final ownership state; preserve evidence and obtain any separate cleanup grant before disposal.

## Replayable controls and routing

Retain native commands, original output, exit status, exact candidate and test identity through the contributor recorder. These controls are useful replay bounds for later repairs and do not simulate a real client render:

| Discrepancy | Existing native control | Primary follow-up |
| --- | --- | --- |
| Stale producer with verified transport | `tests/test_card_monitor.py::CardMonitorTests::test_stale_producer_is_distinct_from_disconnected_route`; real paused fixture status and browser samples; renderer freshness control below | #259 |
| Unavailable native inspection and a queued, unobserved open | `tests/test_card_recovery.py::CardRecoveryTests::test_capability_layers` (opening capability independent of inventory; no verified URL/render for queued request) | #262 |
| Wrong task/candidate or route | `tests/test_card_recovery.py::CardRecoveryTests::test_exact_flight` and `tests/test_progress.py::ProgressTests::test_task_candidate_route_boundaries` | #260, #237, #262 |
| Foreground rendering semantics under freshness, disconnect and recovery | `tests/test_progress_browser.py::ProgressBrowserTests::test_freshness_disconnect_resume_identity` (deterministic browser harness) | #259, #262 |

For each observed failure, report the first layer for which proof fails, its actual evidence, affected interfaces, and a hypothesis or known cause. A native client or environment capability limitation may coexist with a FlightCheck exposure. Never generalize an installed result to untested source or other versions. Ownership of follow-up implementation remains with #258 (mixed-version protocol), #259 (publication/producer authority), #260 (exact discovery), #261 (one opt-in recovery owner), #262 (stable view and renderer observation), #263 (history/cleanup), #237 (issue/flight attribution), #264 (integrated real-session qualification), and #265 (Linux browser startup/WSL). Runtime inventory and read-only ledger validation belong to #242/#250 interfaces. The qualification owner consumes them without writing audit or cleanup behavior into the measurement harness.
