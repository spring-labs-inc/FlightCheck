# Next ordinary client workflow

Phase 4 is a source prototype shared by Codex and Claude Code. The [controller](controller.md), [qualification plan](qualification.md) and [local card](card.md) remain authoritative. The released client adapters and registered flights retain their existing contracts. No automatic installation or client launch is part of this prototype. See [first use, authority assessment and replacement recovery](authority-and-experience.md) for the current user experience and the approved conditional native trust direction, awaiting equivalent authority verification.

## Capture policy and authority once

| Policy | Native checks | CODE | Detailed collection | EVIDENCE review |
| --- | --- | --- | --- | --- |
| Essential | Required | Explicit opt-in | Disabled | Disabled |
| Standard (default) | Required | Early on material risk, final required | Disabled | Disabled |
| High Assurance | Required | Applicable CODE retained | Explicit opt-in | Explicit opt-in, requires collection |

When EVIDENCE review is enabled, the final independent assessment is EVIDENCE, following the applicable early CODE judgment. Owner UI approval or waiver and observations acceptance remain explicit in every mode where applicable.

The owner and the applicable independent reviewers provision distinct public/private signing identities. Use public PEM keys and keep each private key outside the checkout and inaccessible to other roles. Local OpenSSL and Python 3.9+ are required. The source prototype signs and verifies SHA-256 decision payloads using the native OpenSSL executable. It expects an owner-controlled local Registry and a trusted Git checkout and executable environment. The owner signs the exact proposed contract before starting; any policy or scope edit invalidates the signature. See the [adopter example](../../examples/next-project/README.md) for the authority fields and how to sign. A reviewer key must never be given to the engineering client.

One local session is captured by client and session identifier. The adapter reads `CODEX_THREAD_ID` or `CLAUDE_CODE_SESSION_ID` if provided by the client. An explicitly provisioned `FLIGHTCHECK_NEXT_SESSION_ID` works when native identity is unavailable. A conflicting identity is rejected. There is no session re-registration on ordinary resume. An unavailable engineering session can be replaced by the owner through the [signed replacement procedure](authority-and-experience.md#replacement-session-recovery) without changing the captured contract or candidate. Provisioning and actual independent access to keys remain the owner's responsibility; this prototype does not authenticate the client process or launch a distinct reviewer.

## Ordinary engineering

Run from the authorized checkout. For source development, use `PYTHONPATH=src python3 -B -m flightcheck_cli.next_client` with the same arguments as the proposed `flightcheck-next-client` entry point. Set `FLIGHTCHECK_NEXT_STATE_DIR` to the private Registry. In these examples substitute `claude` for `codex` in a Claude Code session.

```sh
flightcheck-next-client --client codex start --contract signed-contract.json --plan-reference "Reviewed plan"
flightcheck-next-client --client codex progress --kind prototype --surface "Captured UI surface" --reference "Prototype and interactions"
flightcheck-next-client --client codex resume
flightcheck-next-client --client codex progress --kind implemented --reference "Implementation and current commit ready"
flightcheck-next-client --client codex resume
```

The prototype step applies only to material UI work. At each response follow `state.next_action`. The adapter advances permitted stages, executes the next selected native checks, prepares the currently due signed decision brief, consumes its response, and returns at the next engineering, owner, review or failure boundary. References describe substantive work. In the ordinary path the only model-mediated administrative actions are calls at those boundaries. No flight, candidate, request or admission IDs are entered by the model.

When a project protects Git metadata, submit the exact staging and commit as separate ordinary client tool actions with the applicable one-time approvals. Verify the intended staged scope and clean committed HEAD before the implemented call. The adapter verifies Git state and advances the captured workflow; the engineering client owns Git writes. If a required approval is unavailable, retain the work and report the Git blocker. See the [#278 controls and preflight proposal](qualification.md#git-admission-in-an-ordinary-restricted-session).

The adapter updates the accepted local projection when the controller revision changes. An explicit authorized `resume` also renews an expired unchanged publication after the producer and current source facts are reverified. The publication revision and lease advance while the candidate, qualification and meaningful activity timestamp remain intact when the underlying facts are unchanged. An active owned native run can publish producer activity without a model turn. Idle status and passive waiting on an unchanged decision request do not renew the producer lease. Publication, endpoint availability and observed card rendering remain distinct. For an explicitly opted-in Registry, ordinary `start` also registers an independent local viewing intent; replay and authorized resume retain the same intent. These engineering operations need no network permission. The separately authorized viewing connector establishes the on-demand Registry listener and verifies endpoints. See [card](card.md) and [configured viewing](viewing.md).

When a native check fails, inspect the retained result and repair, or explicitly request `resume --retry` for a legitimate retry. After an independent REVISE, the controller records the repair obligation and returns to Implement. Report the repaired committed candidate using the same implemented call. When interrupted, call `resume` once. If the engineering session itself is unavailable, the owner can run `assignment` to inspect the existing assignment and `replace-session` to authorize a fresh session. See the [replacement walkthrough](authority-and-experience.md#replacement-session-recovery). If native execution is still leased or a signed decision is pending, `wait --seconds 30` waits natively and continues once, returning the next action or a still-pending result. Explicit resume when the independent decision becomes available also works. Native completion is reported by the CLI exit and structured response; client-specific notification delivery has not been verified. There is no recurring AI polling, PM, or mandatory background service. Delivery stops at PR & Merge and is outside this prototype.

## Independent decisions

At a decision boundary the adapter returns an opaque private brief file and paired response path. Supply the brief to the authorized owner or an independent reviewer in their own session. The reviewer reads the exact candidate, acceptance criteria, changed paths, compact native check receipt references, open findings and any carry candidates; they inspect source and receipts directly. The private brief identifies the candidate, work revision, policy, stage, role and signing principal. Failed or stale decisions cannot qualify current work. See the [CODE role](../../workflow/next/reviewers/CODE.md) and [EVIDENCE role](../../workflow/next/reviewers/EVIDENCE.md).

The independent signer writes a decision JSON and runs a single command in their own environment.

```sh
flightcheck-next-client reply --brief /private/path/decision.brief.json --decision decision.json --key /private/signer.pem --session "$INDEPENDENT_SESSION"
```

A native identity may be used via `--client codex` or `--client claude` before the reply subcommand. The response is written atomically to the paired path; it cannot be overwritten. The engineering adapter verifies the signature using the captured public key, exact brief and candidate, distinct session (including every former engineering session), stage, and earlier current proof before consuming it. The resulting admission and native receipt digest are retained with the current judgment. Repair invalidates old qualification or approval as appropriate. Previous assessments can identify unaffected resolved findings only when their named dependencies and check runtime scope still match; current signed reviewer reaffirmation is required. Unresolved or reopened blocking findings preclude approval.

Example CODE decision:

```json
{"verdict":"REVISE","summary":"The candidate misses a material acceptance case.","findings":[{"id":"F-1","severity":"blocking","summary":"Missing validation","paths":["src/example.py"]}],"resolve":[],"carry":[]}
```

Example approval after repair:

```json
{"verdict":"APPROVE","summary":"Rechecked F-1 in the current candidate.","findings":[],"resolve":["F-1"],"carry":[]}
```

Use `APPROVE_WITH_OBSERVATIONS` with observation findings for non-blocking matters that require actual owner acceptance. The owner response is one of `{"action":"ui-approve","reference":"Actual owner decision"}`, `ui-waive` or `accept-observations` with the corresponding explicit reference. The owner signs the current brief using their own key. The source CLI also accepts the explicit decision directly, without a JSON file: `reply --brief PATH --action ui-approve --reference "Actual owner decision" --key OWNER_KEY --session OWNER_SESSION`. The same form accepts an expressly authorized waiver or observations acceptance. The engineer cannot advance these signed gates by supplying free-text references through the lower-level prototype commands. Signed contracts now require the current assignment for workflow commands and card publication; the lower-level unsigned prototype remains separately usable. The read-only assignment query works during owner recovery even when the old session is unavailable.

High Assurance collection, when explicitly enabled, retains additional candidate-bound native check bindings, identities, report/log/receipt references and finding context alongside the brief. Standard and Essential do not produce this detailed manifest. The native receipts and applicable signed CODE/owner decisions remain retained in all policies. Independent EVIDENCE review requires the detailed manifest and current applicable check coverage.

## Verification boundary

The [Phase 4 record](phase4-record.md) describes source-level synthetic verification. Neither installed client discovery, fresh contributor sessions, actual separate reviewer work nor provider delivery is demonstrated by these fixtures. Distinct test signing keys and declared session IDs exercise provenance but do not prove real human or client independence. Installation, persistent client configuration, session/role isolation and end-to-end client qualification remain separately gated.

For the Phase 5 foreground browser route and the separately authorized landing and cleanup boundaries, see [recovery and lifecycle](recovery.md). The initial adapter publishes before driving later workflow observations so the status route can become available independently.
