# Phase 4 implementation and acceptance record

23 December 2026 · Phase 3 accepted at `3f848f5`. The owner authorized Phase 4 in the same independent checkout under the ordinary development exception. The [approved architecture](https://chatgpt.com/space/page_2ef0f888b8b08191b7df13c4a47758dc), [epic #268](https://github.com/spring-labs-inc/FlightCheck/issues/268) and [issue #271](https://github.com/spring-labs-inc/FlightCheck/issues/271) were consulted before implementation. The local cached `origin/main` remains `b1b8f3785ff6436f2b193914cc8c4d490e1b1248`. The development branch remains `codex/flightcheck-next`; the clone-local ignored exception was extended through Phase 4. No released instructions were weakened, and there were no provider writes, additional agents, legacy FlightCheck orchestration, installation or service changes, real SSH experiments or comprehensive/comparative qualification.

## Architecture and scope decisions

- [next_client.py](../../src/flightcheck_cli/next_client.py) is one proposed source CLI for both clients. It captures the owner-authorized engineering session, automatically walks supported controller transitions, runs required native checks, prepares and consumes due decision receipts and returns at meaningful engineering, owner, review or failure boundaries. Native bounded wait and explicit resume handle interrupted checks and paired decision responses. The CLI completion JSON is the available completion notification. It does not launch independent clients or services.
- [next_review.py](../../src/flightcheck_cli/next_review.py) captures one signed owner scope and distinct owner/reviewer public keys. Each decision binds an admission, exact brief, stable flight, current candidate/work revision, role, signer and declared signer session. It verifies signatures with local OpenSSL (observed version 4.1.0) and records retained receipt digests. Duplicate consumed responses are idempotent; stale, wrong-flight, wrong-key, altered and same-session responses are blocked. Signed contract gates reject the Phase 1 free-text approval interface. Phase 1/3 unsigned synthetic source contracts retain their existing prototype behavior.
- Reviewer briefs are derived from the authoritative local record. They include scope, acceptance, changed paths since the previous comparison, current native receipt references and prior findings. Re-review retains previous findings and requires explicit resolution or current reviewer reaffirmation of eligible unchanged dependencies and runtime scope. No prior approval automatically qualifies a new candidate. Owner observation acceptance requires its own signed receipt. Private admission artifacts are created atomically. Missing/tampered current decision receipts or applicable detailed manifests revoke current qualification.
- Standard is the captured default; Essential CODE is explicit and optional. High Assurance alone permits detailed manifests and optional EVIDENCE review; EVIDENCE requires collection. Native check receipts and applicable CODE/owner judgments remain retained. The final EVIDENCE role applies when explicitly enabled under the accepted stage contract.
- The adapter publishes changes and live native check activity using the existing Phase 2 private producer credential. Unchanged reviewer lookups, bounded decision waiting and idle reads do not extend producer freshness. Stable identity, independently available local endpoint, last-coherent state and existing visual behavior are retained. Phase 2 physical foreground visibility remains unverified.
- A private, owner-controlled local Registry and native signing trust are prerequisites. Separate provisioning and actual protection of signing keys, binding declared sessions to real clients, and dispatch of a genuine independent reviewer are required for deployment. This is the main boundary of the source prototype. OpenSSL adds a native dependency for signed contracts; the adapter adds no mandatory daemon, database, PM, registration hierarchy or AI polling.

## Focused synthetic verification

The actual source CLI was exercised under both declared client selections in disposable Git repositories and private Registries. No real owner/reviewer model or client was launched. Separate synthetic signing keys and sessions exercise the same admission contract.

| Verification | Observed outcome |
| --- | --- |
| Client normal, policy, incremental repair, owner decision, adversarial receipt and interruption tests | 6 tests passed in 50.399 s. Subcases include both clients, UI approval and waiver, all supported policy combinations, unsigned bypass, wrong-flight/key/session, changed signature, stale candidate and exact replay. |
| Additional routine Standard non-UI test | 1 test passed in 2.403 s. Three engineering adapter calls, final CODE, two native check attempts. |
| High Assurance manifest integrity (focused policy recheck) | 1 existing test identity passed in 13.565 s, including corruption of the admitted detailed manifest revoking the current approval. |
| Controller and qualification regression selection | 7 tests passed in 23.487 s. Canonical stage and UI gates, repair, verified reuse, damaged receipts and resumed native execution. |
| Phase 2 direct projection selection | 3 tests passed in 5.827 s. Candidate rollover, last-coherent invalid projection and producer expiry/authority. |

The final set comprises 17 distinct focused test identities, plus the targeted policy recheck. The [client tests](../../tests/test_next_client.py) include an actual interrupted CLI process, native lease recovery, a single recovered native completion, stable brief reuse and unchanged publication during bounded waiting. The two native check attempts were retained exactly once; final independent review then returned to PR & Merge. Delivery advancement is blocked. The optional EVIDENCE manifest and signature integrity are checked along with final current provenance.

Reproduce the seven focused client identities from the Next source checkout.

```sh
PYTHONPATH=src:tests python3 -B -m unittest test_next_client -q
```

## Operating-cost observations

Counts are native fixture observations, not measured live model behavior or elapsed reviewer work. Each engineering adapter invocation is a prospective model-mediated administrative action at a work/decision boundary. Owner and reviewer signing commands represent the corresponding independent decisions. Completed CLI commands include the visible adapter, owner and reviewer calls; internal native operations count instrumented controller, publication, brief, consume and wait calls inside the engineering adapter. They are not OS subprocess counts and do not imply independent model turns.

| Scenario | Engineering adapter calls | Owner signing actions | Independent reviewer signing actions | Completed CLI commands | Internal native operations |
| --- | ---: | ---: | ---: | ---: | ---: |
| Standard, routine non-UI, final CODE (Codex) | 3 | 1 | 1 | 5 | 24 |
| Standard, material risk and UI approval (Codex) | 6 | 2 | 2 | 10 | 44 |
| Standard, material risk and UI waiver (Claude) | 6 | 2 | 2 | 10 | 44 |
| Standard, two CODE repair cycles (Codex) | 9 | 1 | 5 | 15 | 75 |
| Standard, interrupted check and bounded waits (Codex) | 4 | 1 | 1 | 6 | 31 |

The interruption row additionally incurred one interrupted engineering CLI invocation (seven total). The interrupted operation's partial internal trace is unavailable and excluded. It includes an intentional repeated pending review lookup via a bounded native wait to verify no idle lease renewal. Owner actions include initial scope authorization and the applicable UI decision. Key setup, actual plan/implementation/reviewer work, client startup, actual delivery, and any owner policy change are outside those counts. Every fixture measured zero manual flight, candidate or admission ID transfers. The routine path requires the initial signed scope and one final reviewer response, with no PM work. No recurring model polls were required by the native driver.

The operating model eliminates routine repeated handoff construction and native stage bookkeeping from prospective model actions. It does introduce one-time key provisioning, and signature checking and private receipt retention at each applicable decision. The actual comparative savings in latency, uncached model tokens, owner effort or reliability remain unmeasured. Phase 6 requires the separately authorized matched benchmark; these fixtures do not establish a relative percentage improvement.

## Documentation and remaining qualification

- [Client guide](client.md), [source-only adopter example](../../examples/next-project/README.md), [Codex](../../examples/next-project/AGENTS.md) and [Claude Code](../../examples/next-project/CLAUDE.md) instructions, [shared skill](../../workflow/next/skills/flightcheck-next/SKILL.md), [CODE](../../workflow/next/reviewers/CODE.md) and [EVIDENCE](../../workflow/next/reviewers/EVIDENCE.md) role definitions.
- [Controller](controller.md), [qualification](qualification.md), [card](card.md), [first flight](first-flight.md), [inventory](inventory.md), and released documentation cross-references to the proposed Next source interfaces were updated. Released activation, skills, reviewer definitions and installations retain their captured treatment.
- Real fresh contributor instructions, installed client discovery, native client identity availability, separate independent review, actual role access isolation, notification delivery into clients and owner key provisioning have not been independently observed. A same-user synthetic key holder and declared session are not proof of human or model independence. The trust boundary is a locally controlled Registry and provisioned keys; an actor able to rewrite the whole private Registry or access other roles' keys is outside the guarantee.
- Phase 5 should integrate provider authority, lifecycle, cross-client identity/key provisioning and access boundaries as authorized, retaining stable status-card routes, current signed provenance and one-session native continuation. Legacy compatibility, actual installed verification, physical foreground visibility and comparative measurement require their approved later qualification. No delivery authority follows from a local approval. Stop for owner acceptance before Phase 5.

## Bounded Phase 4 acceptance refinement

The owner directionally approved `6047d31` and authorized a focused Phase 4 refinement after a real legacy unavailable-session incident. This remains local source development in the independent clone. No later phase, installed client or provider action was undertaken.

The original signed scope now remains the durable authority contract. The active engineer is derived from the last owner-signed assignment replacement, using the initial captured session for existing Phase 4 records. `assignment` reads the current assignment and `replace-session` atomically compares the expected prior identity, validates the existing owner key, and records the specific flight/checkout/contract, prior and fresh session, owner reason and signature. It advances only record revision/history. Existing candidate, work revision, native check attempts and lease, current UI approval, review admissions/findings/receipts and card identity remain unchanged. Reusing a retired engineering identifier or a consumed decision signer's session is rejected.

The controller checks the active assignment under its record lock before managed mutation, native check admission, resume, signed decision admission/consumption and publication. The previously admitted independent native runner can complete its retained receipt. The prior adapter cannot publish/renew the projection or admit further workflow work after replacement. A new session resumes existing native execution and consumes still-current signed responses. The fresh candidate and proof checks themselves remain unchanged. The fallback trust boundary remains owner-protected signer keys and local state; it does not prove that an unrestricted same-user process cannot impersonate a client environment or edit the checkout directly.

The executable owner `reply --action … --reference …` shortcut removes hand-written owner decision JSON while preserving the current signed payload. Reviewer decisions still use the compact structured judgment. The full [first-use and routine experience, manual effort, authority assessment and proposed native default](authority-and-experience.md) distinguishes existing source behavior from the material future change. Documented native client facilities may enable trusted host-observed owner input and separate review completion without user-managed keys, but the installed trust and isolation have not been established. The proposal awaits the owner's decision. Current signatures remain in use.

| Focused synthetic refinement | Result |
| --- | --- |
| Qualification and decisions across two replacements | UI approval, early CODE, passing native attempts, a pending signed final response and then final approval retained. Actual changed candidate subsequently reopened required gates. |
| Owner authority and competing replacements | Wrong owner key and takeover declined; only one of two simultaneous owner-signed replacement requests succeeds; retired engineering identities cannot submit review responses, mutate, resume or publish. |
| Native lease across active-session replacement | Two native attempts completed exactly once. Previous adapter's completion rejected after handover; replacement waited and completed the routine path using the original attempt. |
| Final client suite | 10 focused Phase 4 identities passed in 80.092 s, including both client selectors, owner direct reply, policy, prior review/repair, interrupted execution and the three replacement identities. |
| Direct controller, qualification and card affected regression | 5 focused identities passed in 13.224 s, including unchanged legacy prototype path, interrupted native execution, rollover, last coherent source-failure and producer expiry. |
| Targeted replacement publication recheck | 1 existing test identity passed in 6.580 s, including stale check admission rejection and readable last-coherent candidate and early judgment before the new session republishes. |

The routine fixture boundary counts remained three engineering calls, one owner scope signature and one independent CODE signature for non-UI Standard. Replacement adds one owner-signed exceptional action, one newly authorized session resume or bounded wait and an optional read-only assignment query. Reviewed fixtures used one stable flight and two native attempts during replacement; no renewal of still-valid independent judgments or additional key provisioning was needed. Owner and reviewer role setup, transfer of briefs/responses when isolated, reviewer invocation and actual client integration are additional present source UX obligations documented in the linked guide. No live client or independent reviewer was started; physical foreground visibility remains unverified. Phase 5 awaits separate authorization.

The owner subsequently accepted the refinement at `a0ed9f7` and approved native host-mediated authority as the intended default, conditional on verified equivalent owner and independent-review authority. Signed receipts remain the portable fallback. See the separately authorized [Python performance refinement](performance-refinement.md); Phase 5 has not been authorized.
