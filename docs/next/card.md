# Phase 2 local status-card contract

Phase 2 builds on the accepted Phase 1 controller (`5a0bdf3`). The [architecture plan](https://chatgpt.com/space/page_2ef0f888b8b08191b7df13c4a47758dc) separates card publication from qualification. The local projection and endpoint work under the owner-approved independent-development exception. The owner approved the [Checkpoint D presentation](phase2-card-proposal.md) and the local renderer implements that presentation. [Epic #268](https://github.com/spring-labs-inc/FlightCheck/issues/268) and [Phase 2 #269](https://github.com/spring-labs-inc/FlightCheck/issues/269) track the acceptance criteria. The published legacy card remains its own captured implementation.

## Data and identity

`flight_id` is the controller UUID. It survives candidate, work revision, state revision, publication revision and listener changes. Use the same explicitly selected private Registry as the controller. A derived `cards/<flight_id>.json` record contains one last coherent snapshot, a bounded update diagnostic, publication sequence and producer expiry. Its private envelope stores the controller's verified checkout locator and a producer credential digest. Its per-card lock and atomic replacement reuse the controller primitives. Raw log text, commands, credentials, owner references and privileged actions are outside the projected payload. Paths displayed by the card are private local execution identity, as in the released presentation.

The producer supplies the exact controller checkout and stable flight UUID, plus a distinct locally held secret credential of 32–256 bytes in a private regular file. Its first verified publication binds that credential. Only the matching producer can publish again. Every publication verifies the controller association, candidate and check facts while holding the controller lock. Policy-disabled or inapplicable stages are projected as skipped from the beginning, including optional EVIDENCE when disabled under Standard. A supplied projection must match the actual derived observation. A rejected update does not advance the publication revision, mark meaningful progress or renew the producer. After a valid publication, the diagnostic clears automatically. Unchanged valid producer observations renew the 30-second lease and increment publication revision while preserving the meaningful activity timestamp. Clock reversal fails closed. This local credential and same-user Registry are Phase 2 authority boundaries; authenticated native session ownership, transfer, cross-machine renewal and persistent producer supervision need their later phases.

Each snapshot carries the controller state revision, work revision, stage, exact candidate (when frozen), current check outcomes, qualification and distinct recorded result. Its publication revision advances independently. On rollover, the reader immediately treats a changed authoritative record or uncertain clean checkout as updating, using the last coherent information with historical attribution. The next producer publication reconciles the controller and projects its new current stage. The previous candidate's recorded disposition and check outcomes remain separately historical. A reader never changes the controller record or card record. A malformed, missing or changed controller record does not prevent serving the valid saved snapshot. A malformed incoming projection is rejected before replacing that snapshot. A damaged projection file itself requires producer/operator reconciliation; the atomic replacement protocol prevents a partial snapshot from an interrupted normal write.

## Snapshot response / glossary

| Field or state | Meaning |
| --- | --- |
| `protocol`, `flight_id`, `publication_revision` | Versioned local read contract and exact snapshot identity. |
| `current` | Only available if the producer lease is valid and the stored facts match the current verified controller observation. |
| `last_coherent` | The previously verified facts when current data cannot be established. Display as historical, including the original publication time. |
| `updating` | Controller/candidate observation changed; awaiting a matching valid producer update. |
| `degraded` | An invalid update or unavailable controller verification. Current claims are suppressed. |
| `paused` | Producer observation expired or clock authority is uncertain. Current claims are suppressed even if the endpoint still serves. |
| `historical` | Prior invalidated candidate and its recorded checks/result derived from controller history. |
| `published_at`, `activity_at`, `producer_expires_at`, `server_time` | Separate UTC epoch-second observations. A receipt time, listener, open request or renderer cannot renew activity or the lease. |
| `related` | Independently attributed verified local helper summaries; each has its own flight ID, stage, state and publication time. |
| `disconnected` | Browser-side transport/receipt loss. The loaded renderer keeps a clearly dated in-memory last-known view, suppresses current verdict and current checks, and retries the exact route. |

Current recorded CODE/EVIDENCE judgments and check-only dispositions retain Phase 1's caller-supplied provenance limitations. `result` remains distinct from native `qualification`. Card observations do not authorize workflow advancement, delivery, cleanup or publication outside the owner-approved scope.

## Scope and Work Links

On new controller contracts, the optional `card_context` object captures `issue` (a canonical credential-free GitHub issue URL) and/or `parent_flight_id` (a direct local parent UUID). The issue repository must match the verified origin coordinates. This is verification of the captured local association, without a network lookup of tracker state. An untracked task has recorded title and scope. A helper without its own issue inherits the verified parent's issue from the parent's captured contract, with its own unique flight identity. The parent must have a verified local card in the same Registry. Cross-repository and recursive parent associations are blocked at this checkpoint. A parent view includes only helpers with verified source association and their own card facts; a helper's phase can never advance the parent. These pinned associations are distinct from the released Work Links activity filtering. The local card pins the issue in its hero, even when its governing data is historical. Related rows link to individual local card routes and identify their separate UUID, stage, publication time and freshness. For example, [the parent/helper fixture](screenshots/related-colors/parent-helper.png) keeps its parent in Plan while its helper reaches Cheap Tests. [The stale-helper fixture](screenshots/related-colors/parent-helper-paused.png) shows that helper paused while its parent stays healthy. Next uses primary white for the helper link and stage, muted grey timestamps and a cyan heading and focus treatment. Reserve the attention color for a concise exceptional-state label. The governing parent current stage and successful outcome styling retain their approved color roles. Other Work Links, Epic, PR and CI behavior remains in the released implementation until compatible integration is approved.

## Use the local card from source

Use only a disposable synthetic fixture in this phase. Set `next_source`, `next_area`, and `fc` as in the first section of [First-flight tutorial](first-flight.md), which starts that isolated controller. Then run the following from that same shell. It captures the actual stable flight ID, makes a private producer credential, and publishes the first projection.

```sh
card_id=$(fc status | python3 -c 'import json,sys; print(json.load(sys.stdin)["flight_id"])')
(umask 077; python3 -B -c 'import secrets,sys; sys.stdout.buffer.write(secrets.token_bytes(32))' > "$next_area/producer.key")
card() {
  PYTHONPATH="$next_source" python3 -B -m flightcheck_cli.next_card_server \
    --state-dir "$next_area/registry" --flight "$card_id" "$@"
}
card publish --checkout "$next_area/work" --producer-key "$next_area/producer.key"
card status
```

Run `card publish` again after the authorized implementation producer has a new verified observation. The projection command reports only the accepted publication revision/time and lease. The `status` command reads the view without publication, Git changes or lease renewal. In the existing Python distribution the equivalent entry point is `flightcheck-next-card`. The code is importable without installation.

An owner-authorized disposable foreground local listener can be started from the same shell with `card serve --port 0`. It prints the independently observable `endpoint_url` and the rendered `card_url`, and serves only the `127.0.0.1` route. Use the same explicit selected port on restart to preserve the route. The protocol and Registry route identity must match before the connector reuses a listener. A conflicting response is held for correction, never terminated or replaced. The foreground owner supervises its listener and recovers an interrupted owned listener on the same port; no persistent service or operating-system startup changes are needed. Stop the foreground process to release its listener. Open `card_url` in an authorized local browser; `endpoint_url` serves the separately observable JSON. The renderer is served from the same loopback origin and has no provider or mutation operations. The source renderer directly uses the released `card.css`, `shared.css` and wordmark with small Next-specific rules. It can also read the designated assets from the verified distribution archive; installed qualification remains Phase 7.

`LocalCardHost.request_open` records a single opening request in the lifetime of its connector context and never automatically repeats an uncertain request. The browser fixture exercises a real Chrome navigation as the opening request, and records opening separately from actual rendered revision and foreground visibility. Cross-process browser ownership and recovery belong to later integration.

## Recovery walkthrough

Keep the card open while the authorized implementation producer changes the source. A changed candidate or controller revision yields Updating and dated historical observations while the new publication is pending. The previous approval is removed from the current verdict. After `card publish`, the same open card refreshes to the new stage and displays historical candidate results separately. A malformed producer update preserves the last coherent publication with a Degraded warning. A legitimate update clears the warning. An expired producer shows Paused, including when the endpoint remains reachable. A listener outage shows Disconnected with the last coherent issue, stage and timestamp. After listener restoration, the same page automatically fetches a matching publication and removes the warning without another opening request.

The browser validates the expected protocol, Registry route identity, flight ID, publication sequence and current/historical binding before applying the observation. It rejects wrong-flight, out-of-order and changed same-revision facts. A single bounded request runs at a time (2.5-second timeout, retry 1.2 seconds after completion); a local 250 ms monotonic deadline check suppresses expired current claims even when a response is delayed or repeated. Helper publication and expiry are tracked separately in the same response; the parent's activity cannot renew any helper. The page's browser-native in-memory copy remains for the lifetime of the loaded document. Reopening a tab when the listener and data are unavailable has no persistent cached card at this phase.

The rendered DOM carries the exact flight and publication revision after applying the data, separate from transport receipt. The existing Details surface distinguishes current progress, update state and the last received publication. Historical disclosure and normal anchor/button keyboard affordances follow the same style system. The [actual fixture screenshots](screenshots.md) illustrate the current, degraded, updating, paused, disconnected and recovered states.

## Verification and timing obligations

```sh
PYTHONPATH=src python3 -B -m unittest discover -s tests -p 'test_next_*.py' -q
```

The focused card tests create disposable local repositories, Registry directories and loopback listeners and stop them within the fixture. They cover rollover, invalid count and forged input, interrupted atomic writes, malformed source, stale producer, wrong association, concurrent producers, related-flight attribution, protocol mismatch and automatic listener recovery. The actual browser fixture (`test_next_card_browser.py` with `next_card_chrome.cjs`) uses the existing local Chromium executable and Node WebSocket support; it requires no packaging or browser library installation. Set `NEXT_CARD_SCREENSHOTS` to a disposable artifact directory for PNG and observation output, and `NEXT_CARD_HEADED=1` for an explicitly authorized headed fixture. Native loopback binding requires the environment's permitted local socket facility. A restricted environment may require approval for this fixture.

Use the [#257 contract](../ssh-status-card-reliability.md#targets) for future observations. Distinguish accepted publication, correct endpoint availability, opening request, actual renderer acknowledgment of an exact flight and publication revision, and foreground visibility. The endpoint's HTTP status or the presence of matching JSON cannot establish rendering. An unobserved target stays unknown. The Phase 2 fixture exercises the approved renderer against those local cases, including client-side transport loss and lease expiry while a server repeats the old publication. See the [Phase 2 record](phase2-record.md) and [browser observations](screenshots/observations.json) for measured local results and unobserved targets. Phase 5 owns remote and mixed-version recovery; The [Phase 3 local qualification contract](qualification.md) adds verified native receipt, coverage and declared-input freshness to the controller facts used by this projection; an invalidated qualification suppresses current result. Production provenance and later integration retain their approval boundaries.

## Phase 4 producer integration

The shared [client adapter](client.md#ordinary-engineering) publishes revision changes and native running check activity using the established producer credential. An unchanged decision request or idle status read does not refresh the lease. A local listener remains independently available; its publication, endpoint availability and exact rendered/foreground observations retain their existing distinctions. No renderer or visual-system change was made in Phase 4.

An owner-authorized Phase 4 session replacement retains the same flight route and producer credential. The old assignment is rejected under the controller lock even when it retains a producer credential. The replacement resumes publication on the same route; listener availability and coherent fallback remain independent of producer assignment. See [replacement recovery](authority-and-experience.md#replacement-session-recovery).
