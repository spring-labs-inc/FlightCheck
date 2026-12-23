# Phase 5 foreground SSH recovery and lifecycle

The source-only implementation under [#272](https://github.com/spring-labs-inc/FlightCheck/issues/272) extends the accepted Python controller, published projection and client at `38e7142`. The [approved architecture](https://chatgpt.com/space/page_2ef0f888b8b08191b7df13c4a47758dc) and [#257 observation contract](../ssh-status-card-reliability.md#observations) govern recovery. The implementation is qualified with disposable local fixtures, including synthetic worker and browser-machine roles. Real SSH and installed client compatibility require their own qualification.

## Authority and identity

The controller Registry remains the flight authority. The existing `cards/<flight_id>.json` is the exact card lookup, independent of checkout path enumeration, candidate or engineering session. A stale checkout locator or malformed neighboring workflow record cannot select a different flight. A valid record remains readable when current source observations are missing, malformed, updating or expired. Parent and helper identity and historical outcomes remain separately attributed. The current renderer, worker-side observation cache, producer expiry and independent review rules continue to apply.

The worker selects a loopback listener port and the authorized browser-machine port explicitly. The browser machine captures the worker Registry route fingerprint, stable flight UUID, worker loopback port and card/recovery protocol capability from a verified worker observation. It combines these with the authorized existing SSH profile alias and browser loopback port. The resulting viewing route is independent of candidate, owner/reviewer decisions and engineering assignment. The same route is used for every foreground retry. The browser machine needs the matching Next Python helper and renderer access through the worker; it needs no project checkout or producer key.

`flightcheck-next-recover` owns one foreground viewing context. The explicitly selected private browser runtime directory holds one atomic route/opening journal and advisory flight and port locks. All cooperating recovery invocations for that context use the same directory. A second owner, a changed route binding or conflicting port is refused. A released owner cannot run another recovery step. Each foreground owner and forward attempt has a separate observation generation. The journal records an opening request before calling the native opener, and survives a replacement recovery process within that disposable context. Uncertain, queued or failed requests require explicit reconciliation; automatic retries keep the existing address and never repeat the opening. Native matching-tab inspection and confirmed discarded-tab reopening are pending client qualification and presentation/retention decisions.

The source forward uses existing authenticated outbound OpenSSH, strict host-key checking, batch authentication, bounded connection and liveness options, an exact loopback-to-loopback forward and an owned subprocess handle. The browser port must be free before starting that process. A route with a foreign listener is held; the helper never terminates it. A working owned forward is kept through worker observation failure. On a failed forward or endpoint, retry after 1, 2, 4 and then at most 8 seconds plus the bounded request time. While healthy, observe JSON every three seconds and independently recheck the page every 15 seconds or after transport loss; the renderer continues its own inexpensive refreshes. Native opening is observed for at most two seconds and an unresolved request remains journaled. Stopping the foreground owner closes its own child. No background startup or OS service is registered. Use the same verified profile, host trust, exact ports and capability; changes call for owner reconciliation. The source connector fingerprints the private effective profile configuration on first selection and rechecks it before each forward launch, and refuses profiles containing additional configured forwards. Real profile resolution, host trust, pinned installed helper bytes, connection ownership and cross-machine clocks remain requirements for Checkpoint B.

## Worker and browser-machine setup

The source entry points use Python 3.9+ on POSIX; existing source or packaged Python modules and matching renderer resources are required. The qualified local control is macOS with a disposable synthetic forward and headless Chromium. macOS-to-macOS SSH, installed helpers, Linux worker, Linux browser startup, Claude clients and WSL have no Phase 5 real-session result yet. Existing released [setup](../../setup/README.md) and [WSL instructions](../wsl-setup.md) remain the applicable installation instructions for legacy flights.

The following commands describe the proposed foreground real-SSH journey for Checkpoint B. They require an approved disposable worker Registry, a verified Next publication, a matching Python helper on each machine, and a previously authorized SSH profile. Use the actual selected values supplied by the trusted host. Only the local simulation is currently qualified.

Worker machine, using the existing selected Registry and flight from the client:

```sh
PYTHONPATH="$next_source" python3 -B -m flightcheck_cli.next_card_server \
  --state-dir "$worker_registry" --flight "$flight_id" \
  serve --port "$worker_port" --browser-port "$browser_port"
```

The worker prints a verified status endpoint observation with the stable route fingerprint, flight UUID, protocol, recovery capability, publication revision, candidate and port. The browser port is admitted as an exact loopback Host value for forwarded HTTP. Worker page and JSON availability can be probed separately by the authorized host. Pass the observation intact to the selected browser context using an approved private channel. There is no provider lookup.

Browser machine, with an existing private **disposable** runtime directory and the worker observation:

```sh
PYTHONPATH="$browser_next_source" python3 -B -m flightcheck_cli.next_recovery \
  --runtime-dir "$browser_runtime" --worker-observation "$worker_observation" \
  --profile "$approved_profile" --browser-port "$browser_port" --open
```

Use `--route` with the exact versioned viewing route object when the trusted host already holds that descriptor. `--open` authorizes one opening request for this viewing context. Omitting it permits read-only endpoint recovery without opening a browser. The owner consumes the verified observation directly rather than reconstructing task or candidate identity. Lost transport does not require a new opening request or new URL. The foreground helper prints observations when the route, revision or error changes. A native opener result is uncertain as to rendering and foreground visibility until independently observed.

On a normal stop, let the foreground helper exit and release its exact forward. On a later approved foreground invocation use the same runtime and route; it remembers an unresolved opening. A new viewing context, a confirmed missing browser tab or revocation requires an explicit operator decision. A surviving forward after abrupt loss of its parent is treated as an occupied port until existing runtime provenance can reconcile it. Normal replacement when the prior forward is released is covered locally; automatic orphan adoption awaits real runtime integration. Do not remove the journal to force automatic reopening. If the worker listener is unavailable, the worker's foreground `serve` reconciles an interrupted owned listener; a valid retained publication can be served even if workflow data is incomplete. A conflicting listener or incompatible capability remains held for diagnosis.

## Diagnosing observations independently

| Layer | Witness and action |
| --- | --- |
| Publication | `flightcheck-next-card status` or the saved validated snapshot. Missing fresh workflow facts may produce Updating, Degraded or Paused; valid last coherent data remains accessible. |
| Worker page and status | Separate loopback HTTP requests to the exact selected route. A worker listener or page alone cannot establish a usable status response. |
| Transport | Browser owner and owned forward generation, subprocess liveness and the actual selected endpoint. A running process can coexist with a failed endpoint. |
| Browser endpoint and page | Verify flight ID, Registry route, compatible protocol, revision, candidate and timestamps; separately verify matching HTML. |
| Opening | Journaled one-time native request and return status. An unresolved result remains unknown and automatic opening is suppressed. |
| Rendering | Browser DOM acknowledgment of the matching flight/revision and state. In the source fixture this is a headless browser observation. |
| Foreground | Independently observed visible active native window/task or an explicit owner observation. Unknown when unavailable. |

For a naturally expired publication, the current authorized engineering session can explicitly `resume` through the [source client](client.md#ordinary-engineering). The producer revalidates current source facts and refreshes an unchanged expired publication on the original route. An unchanged valid publication is reused, and idle waits, old sessions and read-only browser or recovery operations cannot supply the expired producer renewal.

The existing renderer retains the last coherent view in memory and retries the original status URL. Transport loss suppresses current verdicts; recovery accepts only a compatible response for that flight. A producer's activity and expiry are never renewed by opening, polling, forwarding, reaching an endpoint or reading retained history. No periodic model activity is needed. An offline reload or new browser process cannot obtain a private worker snapshot without an available route; browser-side persistent history, opt-in startup, disablement and retention changes are reserved for Checkpoint C. A new material presentation or recovery UI requires D.

## Lifecycle and retained history

At the PR & Merge boundary the trusted owner can record exact candidate-bound authorization with the existing owner public identity and separately held signing key. The source lifecycle never writes to a provider. The native host is responsible for verifying current delivery policy and the exact authorized remote target. Its `verify_delivery_basis` call rechecks the clean committed candidate, intact qualification/review decisions and matching retained final publication under lock. No transport capability, successful opening or card result alone supplies delivery authority.

```sh
PYTHONPATH="$next_source" python3 -B -m flightcheck_cli.next_lifecycle \
  --state-dir "$worker_registry" --flight "$flight_id" status
```

The `prepare --checkout PATH --target TARGET --key KEY` source operation takes separate explicit owner authorization for the exact target and records the signed preparation. A fresh, matching final publication is required. Once prepared, managed engineering mutations, review admissions and producer renewal are fenced. The coherent card shows a historical Paused observation with the pending landing diagnostic. On interruption, the trusted host reads the original preparation and independently reconciles actual delivery through `reconcile_landing`, using the existing owner key to sign the observed receipt; unavailable authority or a missing observation leaves it prepared. Conflicting delivery is rejected. Reconciliation never performs another merge. A confirmed non-delivery plus a separately signed owner cancellation can restore ordinary engineering with `cancel_preparation`; the prior preparation remains historical. The signed mechanism remains the portable fallback while equivalent native host authority is established.

Confirmed landing and cleanup have separate results. The existing card snapshot and signed landing preparation are retained in the original private Registry. The card continues to expose the original flight, candidate, issue, checks and recorded judgment as historical, even when its checkout disappears. The ordinary `status` card command can read that history without a listener; an authorized foreground listener can serve the same retained route later. The UI uses the existing approved Paused/historical presentation with an explicit landing diagnostic. Full browser-only offline history and restart retention require C; no new browser cache is written here.

`authorize-cleanup --inventory FILE --key KEY` records a separately signed exact inventory only after confirmed landing. Inventory entries identify the owning flight, machine, kind, locator, generation and disposable classification. A trusted runtime adapter is responsible for observing exact ownership and revalidating it at release. It may report owned, absent, foreign or unknown. The trusted owner context uses the existing key to sign resource observations and the controller journals a release request before dispatch. Verified absence is recorded only after reobservation. Interrupted cleanup retries reconcile the same inventory, skip already released generations, and preserve foreign, replaced and unverified resources as unresolved. No name, age, PID, port, expired lease or absent checkout record grants release. State and card history are outside this inventory. The source fixture implements synthetic runtime observations; actual installed runtime-ledger integration and native provider delivery are unqualified. The CLI exposes status, preparation and inventory-grant operations, never an arbitrary deletion or provider action.

The [Phase 5 record](phase5-record.md) lists the focused checks and unresolved qualification surfaces. The [released lifecycle](../flight-lifecycle.md) continues to govern legacy exact ownership, provider grants, audit and retention. No historical legacy Registry or workers are modified.
