# Phase 2 development record · Checkpoint D pending

The owner accepted Phase 0 and 1 at `5a0bdf3` and authorized Phase 2 ordinary development. The same independent clone and branch are used. The local ignored exception now includes Phase 2 with Checkpoint D for material visible work. The governing architecture Page was reread. GitHub's read-only compare still reported upstream `main` identical to the original `b1b8f378` baseline during this development slice. No other branch, unlanded implementation, live worker, installed code or provider write was used.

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

## Remaining Phase 2 work

Obtain owner Checkpoint D approval of the [proposal](phase2-card-proposal.md). Then implement the local renderer consuming the exact validated projection, retaining the current visual system and clear issue/related-flight attribution. Add client-side transport loss/last-known behavior and producer expiry handling, run independent rendering observations with bounded synthetic fixtures, and record publication, endpoint, open, renderer and foreground facts separately. Screenshots and actual presentation observations belong to that approved work. The local backend is independently implemented and verified; the material UI and visible-render exit conditions remain open.

The current implementation assumes a private same-user local Registry, filesystem and clock; externally damaged saved projection files, suspended or restored client sessions, credential transfer and cross-process native opening ownership need later reconciliation. A status observation is valid at its checked instant; transient external writes between observations and full check input/runtime identities remain Phase 3 concerns. The local helper relationship is a direct same-repository association; tracker accessibility and broader parent graphs require later scope. Large Registry/history scaling has not been measured. Phase 3 qualification and the existing flights remain outside this approval.
