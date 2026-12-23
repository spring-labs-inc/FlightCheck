# Phase 2 · actual local renderer screenshots

These are browser-rendered PNG captures of disposable synthetic FlightCheck-Next fixtures, using the approved shared card styling. They contain synthetic issue #184, flight IDs, timestamps and execution paths. The [original observation record](screenshots/observations.json) identifies the exact publication revision, browser viewport and independent visibility observation for the initial Phase 2 captures. The two parent/helper screenshots below are refreshed for the subsequent color-hierarchy refinement and have a [separate observation record](screenshots/related-colors/observations.json). The other images retain the original full-scenario observations. No real tracker work or real approval is represented.

## Healthy card

Current native checks and final recorded disposition. Policy-disabled EVIDENCE is explicitly labelled and muted.

![Healthy current card](screenshots/healthy.png)

## Parent and helper

The parent remains in Plan while the separately attributed helper is in Cheap Tests. The title, flight identifier and helper progress use the primary white foreground; the timestamps remain muted grey and the section heading is cyan.

![Parent and helper](screenshots/related-colors/parent-helper.png)

### Expired helper with healthy parent

The helper's last recorded stage remains white and readable. Its own producer lease has expired. Only the exceptional Paused label uses the attention color while the parent remains healthy.

![Healthy parent and paused helper](screenshots/related-colors/parent-helper-paused.png)

## Updating

During a candidate rollover, the existing route and issue remain; the prior verdict is historical and current qualification is unavailable pending a matching observation.

![Candidate updating](screenshots/updating.png)

## Degraded

An invalid update is rejected while the last coherent publication and historical result remain readable.

![Invalid projection, degraded card](screenshots/degraded.png)

## Paused

The native renderer detects producer expiry even when the endpoint is still responding. Old approval is historical.

![Paused producer](screenshots/paused.png)

## Disconnected

The browser retains the dated last coherent identity and stage even though the local status endpoint is unavailable. The current verdict is pending.

![Disconnected browser](screenshots/disconnected.png)

## Recovered

After listener recovery, the existing browser page shows the verified matching publication on the same route. No additional opening request was made.

![Recovered card](screenshots/recovered.png)

[Initial publication screenshot](screenshots/initial.png) · [Phase 2 contract](card.md) · [Verification and limitations](phase2-record.md)
