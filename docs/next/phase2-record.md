# Phase 2 development record

The owner accepted Phase 0 and 1 at `5a0bdf3` and authorized Phase 2 ordinary development. The same independent clone and branch are used. The local ignored exception now includes Phase 2 with Checkpoint D for material visible work. The governing architecture Page was reread. GitHub's read-only compare still reported upstream `main` identical to the original `b1b8f378` baseline during this development slice. No other branch, unlanded implementation, live worker, installed code or provider write was used.

## Backend checkpoint (before Checkpoint D)

The following sections record the backend milestone reached at `144044c`, before the owner approved the material presentation. The subsequent section records the approved renderer implementation and observed acceptance results.

## Related issue evaluation

Evaluated the open issue contracts and available comments using read-only GitHub access. The issue flight implementations remain outside this scope.

| Issue | Relevant obligation | Phase 2 disposition |
| --- | --- | --- |
| [#258](https://github.com/spring-labs-inc/FlightCheck/issues/258) | Source/installed helper capability compatibility, verified helper and interpreter, preserved route ownership, unsupported combinations diagnosed | Introduce one versioned local endpoint protocol and exact Registry/flight route check. Refuse a responding incompatible listener without replacing it. Retain the broader pinned-artifact, installed/adopter, both-machine and pre-upgrade-supervisor matrix for Phase 5. No mixed-version implementation imported. |
| [#259](https://github.com/spring-labs-inc/FlightCheck/issues/259) | Unsupported count, malformed/missing data, concurrent replacement, rollover, preserved coherent projection, producer-only renewal and accessible pause | Strict validated shape and exact state comparison; atomic per-flight update; preserve revision and expiry on rejection; explicit updating/degraded/paused status; verified new producer observation restores validity. Listener recovery and reads cannot renew. Renderer and real SSH observations remain separate. |
| [#237](https://github.com/spring-labs-inc/FlightCheck/issues/237) | Pinned issue identity even during Plan/pause, helper and parent attribution, distinct actual stages/candidates, owner UI approval | Capture optional issue/parent context in immutable controller contract, match repository origin and exact parent UUID, project independently attributed helper summaries and preserve untracked scope. Pinned issue and related-flight presentation are proposed at Checkpoint D. Provider accessibility, legacy records and multi-host presentation remain integration work. |

The issue contracts are useful requirements for a smaller local architecture. Next retains their safety semantics without importing operational registries, supervisors, provenance files or checkout-specific route generations from the current product. Existing Work Links qualification, palette and Settings behavior remain released functionality. The new presentation will preserve the applicable visual semantics after owner approval.

## Backend decisions and changes

- Added `card_context` as an optional captured controller contract field, backwards-compatible with Phase 1 records. Reused controller validation, stage skip and candidate freshness logic. The original record remains the workflow authority.
- Added `next_card.py`: one derived private snapshot envelope per stable UUID, independently increasing publication revision, meaningful activity time, absolute producer expiry, local producer proof, strict projection validation, bounded diagnostics and current/last-coherent views. Each accepted publication is under controller and card locking. Reader verification never mutates records. No candidate identifier is part of the card route.
- Added `next_card_server.py`: foreground-owned loopback-only read endpoint, exact version/Registry/flight capability check, bounded local listener recovery on the same port, one opening-request record per connector lifetime. The card data route is independent of producer renewal. No listener is installed or left running.
- Added `flightcheck-next-card` source distribution entry point and [local card contract/tutorial](card.md). The renderer route is reserved pending the owner decision; no visible UI implementation has been made. Existing status-card and style guides cross-reference the new work.

## Verification at this checkpoint

| Verification | Result |
| --- | --- |
| `PYTHONPATH=src python3 -B -m unittest discover -s tests -p 'test_next_*.py' -q` | 23 tests passed in 35.426 s (15 Phase 1, 8 Phase 2). Final repeat of the eight Phase 2 tests after tightening canonical issue URL validation also passed in 12.422 s. Tests use synthetic local checkouts and private temporary state. |
| Phase 2 card CLI tutorial | Executed preparatory contract and card commands; 3 JSON responses confirmed stable UUID, accepted publish and current view. |
| CLI help | Source help executed; separate `publish`, `status`, `serve` operations and explicit producer credential. |
| Loopback fixture | Initial HTTP endpoint, exact flight/capability, wrong Host and route rejection, incompatible listener preservation, one synthetic open callback, auto-restoration of same route. Sandbox denied initial bind; approved narrowly scoped local socket test escalation succeeded. |
| Projection fixture | Retained last coherent approval on rejected unsupported `subtests` input, withheld its current claim, accepted valid update, detected candidate change, preserved previous envelope after interrupted replace, then projected the renewed stage and historical approval. |
| Producer fixture | Unauthorized credential/checkout rejected, repeated polling unchanged, expired producer paused while endpoint remained available, authorized new observation restored freshness. |
| Concurrent updates | Two accepted producer publications serialized at revisions 2 and 3; unchanged observations retained prior meaningful progress timestamp. |
| Renderer / foreground | Unobserved. Checkpoint D is pending. No HTTP result or synthetic callback is counted as visible rendering. |

A separate bounded end-to-end backend demonstration used native controller and publication calls, an actual loopback HTTP request and the foreground recovery path. It observed the following single-sample timings on this local machine (including native Git verification):

| Observation | Elapsed | Outcome |
| --- | ---: | --- |
| Accepted publication | 75.33 ms | Correct first coherent revision |
| Verified endpoint | 79.87 ms | HTTP returned expected protocol, Registry and flight |
| Owned listener restoration | 198.18 ms | Same route restored by native supervisor; producer remained paused after expiry |
| Opening request | Synthetic callback invoked once | Independent real opening/render/visibility unobserved |
| Visible first render, progress, transport/expiry warning, connectivity recovery, restart/login and reboot timing | Unknown or not exercised | Renderer and remote lifecycle await their applicable approvals |

The demonstration showed `APPROVE` on the initial synthetic qualified candidate, `degraded` with current result suppressed and publication revision 1 unchanged after invalid input, `current` after a valid update, `updating` on edit, and preserved snapshot bytes through interrupted publication. A fresh publication produced `IMPLEMENT`, result null and historical `APPROVE`. Producer expiry was simulated with the fixture clock rather than an actual 30-second wait. Endpoint recovery used elapsed wall time and an observed native HTTP result. These samples do not qualify any of the #257 visible timing targets.

At approximately 16:23 UTC, the same Codex session's cumulative native counters included 9,124,959 input tokens (8,844,953 cached, 280,006 uncached) and 86,759 output tokens (30,911 reasoning output included). These totals include the previous phases and subsequent session work; an exact Phase 2-only cost is unavailable from this checkpoint. No comparative benchmark, recursive review, additional agent or persistent service was used.

## Outstanding work at backend checkpoint

Obtain owner Checkpoint D approval of the [proposal](phase2-card-proposal.md). Then implement the local renderer consuming the exact validated projection, retaining the current visual system and clear issue/related-flight attribution. Add client-side transport loss/last-known behavior and producer expiry handling, run independent rendering observations with bounded synthetic fixtures, and record publication, endpoint, open, renderer and foreground facts separately. Screenshots and actual presentation observations belong to that approved work. The local backend is independently implemented and verified; the material UI and visible-render exit conditions remain open.

The current implementation assumes a private same-user local Registry, filesystem and clock; externally damaged saved projection files, suspended or restored client sessions, credential transfer and cross-process native opening ownership need later reconciliation. A status observation is valid at its checked instant; transient external writes between observations and full check input/runtime identities remain Phase 3 concerns. The local helper relationship is a direct same-repository association; tracker accessibility and broader parent graphs require later scope. Large Registry/history scaling has not been measured. Phase 3 qualification and the existing flights remain outside this approval.

## Renderer implementation after Checkpoint D

The owner approved the pinned issue, separately attributed helper, historical disclosure and Updating, Degraded, Paused and Disconnected presentations and asked for accessibility and actual local screenshots. [Epic #268](https://github.com/spring-labs-inc/FlightCheck/issues/268) and [Phase 2 #269](https://github.com/spring-labs-inc/FlightCheck/issues/269) were read as acceptance references. Their board entries and the related issue flights were left untouched.

- The local `/card/<flight UUID>/` route now serves `next-task.html`, `next-task.js` and a small `next-card.css` over the same read-only loopback server. The renderer directly uses the released `card.css`, `shared.css` and wordmark. Existing released files and visual behavior remain in their own contract. Source uses explicit static assets; the packaged route resolves designated assets from the verified source archive. Installed packaging remains unqualified here.
- Policy-disabled stages are visibly skipped at Plan and thereafter. Standard's EVIDENCE review is always marked Disabled, with captured skip reasons accessible. A current result and native qualification have distinct text. Uncertain claims move into a labelled historical disclosure with exact recorded candidate, check outcome and timestamp. The pinned issue remains visible through rollover, expiry and disconnected state. Historical workflow stages use muted styling and the last recorded label.
- The native browser receives one response at a time, checks the exact protocol, Registry, stable flight, publication revision, current/historical data and producer lease. It rejects wrong-flight, out-of-order, invalid lease and changed same-revision responses. Helper publication revisions and lease clocks are independently checked. An altered same-revision helper becomes degraded while a healthy parent's disposition remains current. A 250 ms monotonic expiry check and a 1.2-second native retry after each bounded HTTP request preserve last-known readability without AI polling or renewal from reading. Progress age derives from observed server time and monotonic elapsed time, rather than from the browser wall clock alone. The foreground-owned listener recovery path and one-opening-per-connector rule remain independent from publication.
- The actual Chromium fixture uses a fresh temporary browser profile and local Git/Registry fixtures. It captures actual PNGs from the Chromium compositor after confirming the DOM's exact displayed flight ID and publication revision, verifies the revision and state did not change during capture, and tests keyboard navigation to the issue and historical disclosure. It checks horizontal overflow at narrow (320px), card (440px) and normal (900px) widths. It invokes one actual navigation request for the card; recovery uses the existing page and same route. The [screenshots](screenshots.md) and [machine-readable observation record](screenshots/observations.json) contain the final captures and observations.

### Final verification

| Verification | Outcome |
| --- | --- |
| Focused Next controller + card tests | 23 test identities passed in the final combined discovery invocation, which recorded one browser-driver error when Chromium's hostname mapping rule rejected numeric localhost. The rule was removed from the disposable driver; there was no product failure from this test setup. |
| Actual browser fixture, final invocation | 1 test passed in 45.154 s using Chrome 159.0.8154.113, headless with an isolated local profile. Nine distinct captures and exact matching DOM revisions. Policy skips, real keyboard disclosure, malformed data, altered helper observation, wrong-flight/out-of-order responses, invalid lease, client expiry, edit rollover and same-route recovery exercised. |
| CLI and documentation | Executed the documented synthetic controller start, card publish, status and foreground serve. The actual HTML and JSON routes returned the matching identity; foreground listener stopped. CLI help and local documentation cross-references verified. |
| Independent foreground observation | Unknown. The headed Chrome attempts did not establish an actual foreground window (the page reported `hidden`; one capture waited on a background frame and the keyboard fixture failed in that context). The successful Chromium runs used real headless rendering and verified keyboard behavior. A separate bounded attempt through computer-use found the browser access host unavailable and native Chrome window lookup returned `cgWindowNotFound`. Neither a headless page reporting visible/focused nor an inaccessible headed surface establishes physical foreground visibility. |
| Native cleanup | Browser fixture closed its isolated browser and listeners; the independent foreground-observation listener was stopped explicitly. No remaining exact disposable Chrome browser executable was found by a filtered native scan; the explicitly stopped observation port refused connections. No background service, installation, source/legacy flight or tracker operation was changed. |

### Independent local observations

Elapsed times are single-fixture samples on the local machine and include the applicable native checks. Initial publication, matching HTTP availability, opening request and matched renderer are independently recorded. The renderer column denotes observation of matching visible DOM content plus the captured browser compositor output; it is not a physical foreground observation. The synthetic fixture clock advances to model lease expiry without a real 30-second wait.

| Observation | Elapsed | Basis |
| --- | ---: | --- |
| Accepted initial publication | 83.16 ms | Native producer verified and atomically published revision 1 |
| Matching endpoint availability | 85.77 ms | Local HTTP protocol, Registry and flight observation after publication |
| Initial browser opening request | 90.58 ms | Actual Chromium navigation request and acknowledgment, separate from render |
| Matched initial renderer | 484.73 ms from publication trigger | DOM revision 1 and actual screenshot completed at 527.28 ms |
| Helper activity observed on parent | 693.27 ms | Separate helper stage with parent remaining in Plan |
| Helper pause observed | 1,382.49 ms | Parent healthy after synthetic expiry, helper paused |
| Healthy approved card update | 1,230.45 ms | Exact publication revision 3 |
| Rejected update warning | 1,122.72 ms | Revision 3 unchanged, current verdict suppressed |
| Local native lease expiry | 4,120.92 ms from synthetic near-expiry trigger | Old response repeated; browser independently paused rather than allowing renewal |
| Candidate rollover observation | 1,533.64 ms | Updating with old approval historical, stable identity/route |
| Transport interruption warning | 1,334.07 ms | Existing page retained last coherent issue, stage, result and timestamp |
| Matching endpoint recovery | 375.73 ms | Native owned listener restoration, same route |
| Matched recovered renderer | 1,285.13 ms from recovery trigger | Same page, publication revision 7, renewed candidate result and previous result historical |
| Physical foreground visibility | Unknown for all nine captures | Headless screenshots plus unsuccessful independent headed observation; no #257 foreground target claimed |

These observations establish actual local render behavior, one opening request and unchanged producer record during browser transport loss/recovery. The SSH, restart/login, reboot, installed/mixed-version and other #257 end-to-end foreground targets remain pending their appropriate phases. Status and rendering use the existing on-demand Python process and browser-native timer; each card has one request in flight and helper facts are included in its response. No model participates in refresh, freshness or recovery. The fixture's measured timing is promising for ordinary local use, while repository size and number of related cards can affect native verification latency. No new benchmark comparisons were run. At the final native counter checkpoint, the cumulative same-session counts were 24,619,795 input (24,241,336 cached; 378,459 uncached) and 147,594 output (59,647 reasoning output included). They span Phases 0–2 and session work, and do not measure routine card operation or isolate the renderer implementation cost.

### Acceptance boundaries

Phase 2 implements and demonstrates the approved local renderer and backend with current-versus-historical semantics. The nine screenshots are actual browser captures of synthetic information. Native foreground visibility remains an explicit unobserved requirement, not a pass. Full-tab reload with a missing listener, long-lived persistence, native session ownership/credential transfer, broad platform qualification, accessibility audit beyond the focused keyboard/layout checks, provider accessibility, remote mixed versions and released integration remain outside this local prototype. Real independent verdict provenance and exact check-input qualification retain Phase 1 limits. Phase 3 requires separate owner authorization.

### Related-flight color refinement

The owner approved the overall presentation with a narrow color refinement. Related-flight titles, identifiers, stages and descriptions now use the existing primary white token, headings retain cyan, and timestamps retain muted grey. Routine helper progress and updating use the primary foreground. Only the concise exceptional-state label (Paused, Degraded or Disconnected) uses the attention color. The primary workflow's approved current-stage and successful-outcome styling is unchanged. The [presentation style guide](../status-card-style-guide.md#flightcheck-next-color-hierarchy) establishes this hierarchy for future Next surfaces.

The affected actual Chromium test `test_next_card_browser.NextCardBrowserTests.test_related_flight_color_hierarchy` passed in 12.029 seconds. It verified computed colors, the exact attributed helper link, underline, cyan keyboard focus, keyboard navigation and no horizontal overflow at 320 pixels; the healthy parent remained in Plan while the independently attributed helper moved from current Cheap Tests to Paused. Both [refreshed screenshots](screenshots.md#parent-and-helper) and the [separate browser observation record](screenshots/related-colors/observations.json) are retained. The fixture used headless Chrome with synthetic expiry. Physical foreground visibility remains unknown as previously documented. Historical full-scenario captures and their observations remain available from the original verification. No broader qualification or live tests were run for this presentation-only change.
