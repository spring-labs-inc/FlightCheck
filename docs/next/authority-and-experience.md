# Phase 4 refinement · authority and first use

The local source prototype uses signed decisions. The approved architecture prioritizes an ordinary engineering session with deterministic administration. The following distinguishes the executable source experience from a proposed lower-friction authority model. The owner accepted the direction at the a0ed9f7 checkpoint, conditional on later observed equivalent client authority. It cannot replace the current mechanism until that verification succeeds.

## Minimum authority

All policies need a trusted source of explicit owner scope, applicable UI approvals/waivers, observations acceptance, and engineering-session replacement. Essential with CODE disabled needs no reviewer authority. Standard needs an independently originated CODE judgment (early when material risk applies, and final); optional High Assurance adds the distinct EVIDENCE role only when configured. Native checks always come from the captured execution plan and current verified receipts.

Each authority decision needs the immutable scope/policy, flight, candidate or UI/work revision as applicable, precise admission and action, actual owner or independent reviewer identity, and a durable outcome. The controller must admit and consume these decisions atomically once; reject mismatches and stale responses; and prevent the engineer, including retired engineering sessions, from originating both sides of an approval. A terminal review must be genuine independent work. A check execution receipt, tool permission, claimed identity or model-authored approval text alone cannot supply that authority.

Cryptographic signatures are one transport for these requirements. A trusted host delivering authentic, independently originated events directly to a protected controller can satisfy the same requirements without exposing private signing keys or file-copy chores to the owner and reviewers.

## Native authority assessment

| Source | Available capability | Remaining condition |
| --- | --- | --- |
| Codex App Server | A host can initiate review of a specific commit in a fresh thread, observe review lifecycle and receive native results. | An owner-controlled integration must bind the exact candidate and admitted brief, capture the genuine terminal result, and prove the engineer cannot supply or modify that event. Review must cover the captured acceptance and applicable check receipts. |
| Codex hooks | User-prompt and subagent event context, including separately attributed agent lifecycle information. | A protected host/hook receiver must distinguish an actual owner decision and independent review from agent-executed commands or locally supplied JSON. A separate review thread or admitted independently attributed reviewer must be verified in the real client surface. |
| Claude Code hooks and native agents | Owner prompt submit, distinct agent identifiers and completed subagent results are documented. | A trusted receiver must bind the actual prompt/action to the current decision and capture the completed admitted reviewer output, including the correct delivery event for the installed client version. An engineer must be unable to invoke that receiver with fabricated data. |
| Released FlightCheck native capture | Captures exact final reply bytes, validates structure and correlates review admission, role, policy, candidate and basis. | Those are valuable mechanical controls, but a caller-selected local file or claimed session ID by itself does not authenticate a separate reviewer or owner. Retain the concepts, avoid restoring the legacy handoff machinery. |
| Current Next local signatures | Verifies signer key, exact brief, candidate, role and declared session using native OpenSSL. | Keys, trusted controller state and actual distinct sessions must be independently provisioned and protected. Same-user access to all keys or the whole Registry defeats the trust boundary. |

Sources (read during this refinement):

- [OpenAI Codex App Server, review lifecycle](https://developers.openai.com/codex/app-server/#review)
- [OpenAI Codex hooks](https://developers.openai.com/codex/hooks/)
- [Claude Code hooks, user prompts and subagent results](https://code.claude.com/docs/en/hooks)
- [Released native byte capture](../../workflow/scripts/capture_review.py), [review admission](../../workflow/scripts/handoff.py), [owner decision record](../../workflow/scripts/proof.py)

The native review and prompt events make a simpler design plausible. Native tool permission dialogs concern granting a tool capability; the owner must explicitly approve the product decision and its exact basis. A locally executable hook, environment variable or transcript file that the engineer controls cannot establish provenance by itself. The actual installed Codex and Claude Code contexts, their access boundaries, and delivery of owner and reviewer events into the controller have not been observed in this prototype.

## Default authority model — approved direction, conditional verification

Use a trusted native client integration, if qualification demonstrates that it can preserve the same authority guarantees. The trusted component owns the decision channel and retained receipts; ordinary Codex or Claude Code continues doing engineering. It can capture the owner's explicit request/approval, initiate one applicable independent review using a native client facility, and receive that review's exact outcome directly. Retain the existing candidate-bound admission and native result validation. No per-flight handoff assembly or user-managed signing ceremony is needed when the trusted channel supplies both role provenance and immutable receipt integrity.

One-time setup would authorize the integration and establish its owner-only configuration and protected receipt boundary. It should use existing platform identity and native review where available, start or connect only at decision boundaries, and keep a local controller authoritative without mandating a PM or continuously active service. Qualification must show separate reviewer access, correct committed target and complete brief, authentic owner input, correct UI and observation decisions, lost replies, stale candidate/session rejection, and no bypass by the engineering client. A tool-approval prompt or auto-approved shell command must never be substituted for a workflow decision.

If native integration cannot supply this boundary on an ordinary installed client, the smallest practical fallback is the current scoped signer mechanism with one durable owner identity and, where required, one durable independent CODE identity (plus EVIDENCE only when enabled). Reuse these provisioned identities across local flights. An owner-approved, role-separated signer or platform credential store could eventually manage the keys and generate the retained artifacts automatically, but that is a change to how the trust boundary is established and needs its own qualification. Do not introduce a fresh key per flight. The controller must never hold another role's private key in the engineering context.

**Approved direction:** native host authority is the intended default for Essential and Standard, retaining signed receipts as the portable fallback until an end-to-end client implementation proves equivalent guarantees. No material change to the approved signing model has been implemented in this refinement. The direct owner response and replacement commands merely express the existing signed decisions without hand-written decision JSON.

## Executable first-use experience

The following is the present source experience. It does require provisioning and manual boundary interactions; these are source commands, not an observed installed UX.

1. The owner selects the authorized project, dedicated clean work branch, scope, acceptance and policy. Standard is the default. Ordinary engineering specifies the required native check inventory with the owner; see [qualification](qualification.md). Select a private Registry outside the checkout and an actual engineering session identity.
2. Establish a trusted signer context for the owner and a genuine separate reviewer context if CODE is enabled. In each context, create a private key once with an appropriate local key tool; a PEM public key and private file are supported by the current CLI. For example, in each role's own trusted terminal (outside the checkout), after making a private directory, run:

   ```sh
   umask 077
   openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out role.pem
   openssl pkey -in role.pem -pubout -out role.pub.pem
   ```

   Keep the private file inaccessible to other roles; only share its public PEM. Select distinct owner and reviewer session identifiers. The source signer accepts native identity where available or an explicitly provisioned distinct identifier; the actual role context must hold the key and originate the decision. Essential check-only needs the owner pair alone, Standard uses the owner and CODE pairs. This is one-time setup per trust domain, followed by reuse. Two files under the same unrestricted OS account do not establish role isolation.
3. The engineering side prepares the complete proposed contract with the owner scope and public identities, using the [adopter example](../../examples/next-project/README.md). The owner examines it and authorizes it from their trusted context using `flightcheck-next-client authorize --contract proposed.json --key /private/owner.pem --output signed-contract.json`. Supply the signed contract to the engineering session. With separated accounts or hosts, the source CLI needs the files transferred between authorized contexts; no provider channel is built in.
4. Start the ordinary Codex/Claude session with the signed contract, captured native session ID (or an owner-provisioned `FLIGHTCHECK_NEXT_SESSION_ID` if unavailable) and explicit Registry path. In source development the command is `PYTHONPATH=src python3 -B -m flightcheck_cli.next_client`. The [ordinary client guide](client.md#ordinary-engineering) gives exact commands. No installation, service or new PM is required by the source adapter. For a visible card, a separately authorized local listener and initial browser opening are required as described in the [card guide](card.md#use-the-local-card-from-source). Publication by the adapter does not itself open a browser.
5. The engineer reports Plan and implementation at the usual substantive work boundaries. If UI applies, the engineer reports the working prototype. The owner reviews that surface and issues the single signed command below. Scope or policy changes remain separately governed.

   ```sh
   flightcheck-next-client reply --brief /private/path/decision.brief.json \
     --action ui-approve --reference "Explicit approval of the shown prototype" \
     --key /private/owner.pem --session "$OWNER_SESSION"
   ```

   Use `ui-waive` where expressly authorized or `accept-observations` for a current observation disposition. A separate owner decision JSON is unnecessary. The signature still covers the exact native admission and decision.
6. At a CODE review boundary, someone must launch/assign the independent review in its authorized separate context and give it the native brief. The source adapter emits the brief and paired response paths but cannot yet dispatch the genuine review. The independent reviewer inspects the actual committed candidate and required receipts, generates its structured judgment and signs it using its own key. The reviewer (or its trusted workflow adapter) performs the [single reply command](client.md#independent-decisions). If using isolated accounts, distribute the brief and return the signed response bytes to the expected paired Registry path. The engineering session resumes once on completion, or waits with one bounded native command. Reviewers must not receive engineering write authority to the checkout.
7. The native controller advances through the applicable gates and holds at PR & Merge. If independent CODE asks for repair, the same ordinary engineering session repairs and reports the committed candidate again; the next brief contains prior findings for explicit disposition. The source controller retains check and review results; current qualifications are separate from their history.

### Routine manual actions

| Situation | Engineering adapter boundary calls | Owner signing actions | Independent review invocations and signing | Other manual actions in the present source prototype |
| --- | ---: | ---: | ---: | --- |
| Essential, no CODE, non-UI | 2 (start and implemented) | 1 scope | 0 | Prepare/provide signed scope; no reviewer dispatch. |
| Standard, non-UI and no material risk | 3 (start, implemented, resume) | 1 scope | 1 invocation + 1 signing | Supply independent brief and return signed receipt, unless transfer is automated in the provisioned role context. |
| Standard with UI and material risk | 6 (adds prototype, UI resume, early-review resume) | 2 (scope and UI decision) | 2 invocations + 2 signings | Show prototype and obtain owner decision; transfer each applicable brief/response if isolation requires it. |
| CODE requests repair | Add implemented and resume for each new review/repair boundary | Additional owner action only if an applicable gate calls for it | Fresh applicable independent assessments | Repair and commit affected work; review changed findings. |
| Ordinary interruption, same session | One resume, or one bounded wait | 0 | 0 additional if existing decision remains valid | Reconnect the existing session. |
| Unavailable engineering session with replacement | One new-session resume or bounded wait | 1 owner-authorized replacement | 0 additional if prior independent decisions remain valid | Open/select replacement session; optionally read current assignment; supply the new native identity. |

The Standard rows are measured synthetic adapter call counts from the Phase 4 fixtures. Essential and exceptional-path counts describe the command model and vary when checks fail, additional owner prerequisites arise or several reviews are required. In all policies the native fixture counts exclude actual engineering and reviewing model turns, the owner's substantive intent, initial key/Registry setup, separate reviewer launch and any file copies. The user must undertake or arrange those source UX steps today. A real independent client could generate decision JSON and invoke signing without manual typing by the owner; that integration remains unverified.

## Replacement-session recovery

The owner first selects a fresh ordinary engineering session. Deactivate the unavailable previous session when possible. The current native assignment can be read without a transition or publication using the existing checkout and Registry:

```sh
flightcheck-next-client assignment
```

In an owner-controlled terminal, use the current and new identities shown by the clients or provisioned session contexts. Sign and apply the replacement in one command:

```sh
flightcheck-next-client replace-session --from-session CURRENT_SESSION \
  --new-client codex --new-session NEW_SESSION \
  --reason "Previous engineering session cannot execute tools" --key /private/owner.pem
```

The owner signs the specific flight, checkout, immutable contract, prior assignment and new assignment. Under the record lock the controller checks the expected prior session, verifies the owner key, retains the signed transfer, and changes only the engineering assignment and revision history. The same stable flight and card route, work revision, candidate, attempts, current decisions, pending decision brief and producer credential remain captured. No duplicate flight registration, candidate rollover or review renewal is necessary solely for replacement. Parallel replacement using the same previous assignment is rejected once one transfer succeeds. A retired identifier cannot be reassigned, used to submit further engineering updates or used for independent approval. Native execution already admitted under the original lease can finish and report its result; the replacement can wait for it without duplicate execution.

If the transfer command loses its reply, read `assignment` before retrying; the former expected session cannot authorize a second transfer. The new captured client uses normal `resume` or bounded `wait`. Existing applicable proofs are verified normally; actual changes to checkout, candidate, bindings or receipt integrity still invalidate qualification when relevant. Superseded adapters cannot mutate the controller or publish/renew the card through managed interfaces, including when a call was waiting for the record lock. The independent listener can still read the previous projection and the replacement publishes to the same route.

The scope is controller-managed interfaces and the trusted local state boundary. Ordinary Git edits and raw filesystem access outside the controller cannot be fenced by an identifier comparison; if an old session retains such access, the owner must revoke that access or stop it. The native controller detects altered candidate observations and holds qualification. A client capable of spoofing the new session environment or rewriting protected state is outside the verified local trust model. Actual session authentication and access fencing across installed clients remain required before production use.

See the [Phase 4 record](phase4-record.md) for bounded synthetic verification and the authority limitations.
