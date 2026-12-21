# Selected development workflow

Use this workflow for an explicitly selected task or its resume. The project owns the commands, acceptance criteria, execution boundaries, and delivery grant. Ordinary requests use their normal entry points.

## Project setup

Fill in the entries below during adoption. Record the exact commands, prerequisites, applicable paths, and inputs for each gate. Unconfigured required checks remain pending. Record a reason for each gate that is genuinely inapplicable.

Use the optional [project resource index](project-resources.md) only when the task needs a resource whose location is unknown. Search its headings and read only the matching entry, then open the smallest useful section, issue, or log excerpt. Use a pointer supplied with the task directly.

| Setting | What to record |
| --- | --- |
| Cheap checks | Configure fast, reliable commands for the affected behavior, such as focused regression tests, schema validation, lint, documentation, or policy checks. Use observed runtime and setup cost to choose commands that can run on each relevant repair. `git diff --check HEAD` is a starting whitespace check for tracked changes. Cover new candidate files with the applicable project checks. |
| Review and evidence settings | Capture the project's [review policy](#review-policy). When CODE is enabled, use the [standard criteria](#decide-on-early-code-review) and record any project-specific risk triggers. |
| Authoritative checks | Exact required test commands and their coverage. Classify each check by when it should run. A required check can run in the cheap stage when its full declared scope is fast. Schedule the remaining focused, broad, and visual checks after CODE review when it applies. |
| Check ownership | Assign one owner per required gate. The worker can own configured checks it can run through the trusted recorder at the applicable stage. The controller owns private, unavailable, and fallback checks. Use one gate identifier and evidence root across the handoff. |
| UI verification | How to serve interactive HTML using synthetic data, identify the approved surface, run any automated visual checks, and validate the producing run's report. |
| Test isolation | Disposable data or databases, service ports, scratch, caches, reports, and teardown. Use distinct worktrees for concurrent runs and serialize any suite that still shares mutable resources. |
| Evidence | An approved private location that survives checkout removal, with the evidence retention and access rules. Keep output free of credentials and sensitive data. |
| Interactive task status | Optional path to the task publisher and loopback server, private snapshot location, and port allocation. Record the task's stable route on activation and reuse it on resume. |
| Delivery | Target repository and branch, permitted provider writes, the tracker for nits, required checks, and the owner's grant and holds. Recheck current provider policy before delivery. |

## Review policy

The shared project configuration, `review_policy`, is controlled by the three
checkboxes in the status-card [Workflow Settings](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/settings.md#workflow).
Fresh adopters receive the following defaults:

| Setting | Default | Effect when disabled |
| --- | --- | --- |
| `code_review` | On | Skip independent CODE review and its review-only preparation and repair loop. |
| `detailed_evidence` | Off | Omit optional detailed collection, Plan challenge and control/report preparation, and incremental final review packets. Retain basic native check results and all explicitly required proof. |
| `evidence_review` | Off | Skip independent EVIDENCE review and its review-only preparation and repair loop. |

EVIDENCE review requires detailed evidence collection. Collection can be enabled
without EVIDENCE review; CODE is independent. The three flags are captured at
Plan and retained across handoff, candidate changes and resume. Existing configured
projects and historical or active markerless flights keep all three enabled, as
before. A settings change affects future flights; never replace a captured policy
or erase obligations to make the current candidate pass. Reconcile any conflicting
explicit project-mandated review or required detailed collection before starting the flight. Mandatory project
checks, UI approval, agreed acceptance criteria, basic check outcomes, checkout
identity, and delivery authority apply to every configuration.

Use `handoff.py policy --task "$task_json" --evidence-dir "$evidence_dir"` to
read the effective policy. Follow it before preparing optional review inputs or
starting a reviewer. Complete the supported preflight and retain the contract in
all configurations. When detailed collection is enabled, retain configured detailed
acceptance witnesses, reports and controls and register governing evidence when
applicable. If a separate Plan challenge is used, give its scope-only brief to an
enabled reviewer role. Never launch a disabled role to conduct a Plan challenge.
When detailed collection is off, omit optional collection and review-only proof
preparation; use the existing check recorder to retain exact required native
commands, actual exit status, original logs and current candidate binding. Preserve
any specifically required report, control, check or other configured artifact.

When CODE is enabled, apply the ordinary material-risk decision. Without detailed
collection, a required CODE review uses the compact `code_evidence` packet, its
current decision-basis digest and read-only access manifest, with the same native
CODE response and `requests` capture path. Do not assemble the incremental final
review packet just to obtain CODE review. With EVIDENCE disabled, provide sufficient assessments for the required criterion and case IDs in `code_assessment_scope`. Later-only assessments may remain deferred while their required gates still need to pass. Changed required proof or unavailable reviewer access makes the earlier CODE judgment stale. Execute all required authoritative gates.
`code-review` and `review` return `review_skipped: true` with action `skip` for
the respective disabled review. Mark that stage skipped; do not launch a reviewer
or assemble its packet when disabled.

Final judgment follows the effective policy. When EVIDENCE is enabled, the
independent final EVIDENCE reviewer assesses the complete candidate. When CODE
is enabled and EVIDENCE is disabled, run `handoff.py final-code-review --task
"$task_json" --evidence-dir "$evidence_dir"` after the required gates and recorded
conditional early CODE decision. Prepare the manifest with `--prepare`, verify
actual read-only access, and give the independent CODE reviewer all applicable
acceptance criteria and completed checks. Capture a response with role CODE,
phase final and the current decision basis. Submit either final role's complete
native response directly to `handoff.py verdict` once, without a preliminary
`requests` call. Outstanding findings and owner
approval for `APPROVE_WITH_OBSERVATIONS` apply to both roles. New process
blockers and restatements bind their exact retained native provenance into the
review basis, so an earlier approval cannot resolve a later finding. A fresh
assessment records its resolution against the retained statement. Reconciliation
binds the exact original native evidence; repeated finding IDs, including a
later NIT, cannot remove an earlier blocker. Incomplete historical resolution
metadata stays outstanding until a current authorized reviewer renews the exact
statement or the owner explicitly disposes it. Retain the original resolution
and its replacement. A private `process_dispositions` entry references an
authorized owner decision containing the current candidate, finding ID,
`authority: "owner"`, `accepted: true`, source, reason and `statement_sha256`
(the canonical immutable statement digest, including its native review SHA).
A materially restated finding requires a new decision for the new statement.

Register an actual reviewer dispatch with `handoff.py review-admit --target code`
for early CODE or `--target final` for the applicable final role, using the same
task and evidence arguments. Supply the returned `admission_id` to that actual
reviewer and retain it verbatim in the native response through `requests` or
`verdict`. If it is interrupted, retain that outcome using `review-interrupt
--admission-id ID --interrupted "ACTUAL INTERRUPTION"`. Reconciliation must
match the exact dispatch even when repeated reviews share a candidate and
proof basis. A running registered reviewer keeps its original policy; a pending
change becomes eligible at the next safe boundary.

Only when both independent reviewers are disabled, run `handoff.py disposition`
after all required gates and obligations. A ready result reports `CHECKS_PASSED`.
Continue collection when detailed evidence is enabled. The disposition carries
no independent final verdict. Retain the exact current verdict validation or
check disposition for delivery under the existing grant.

Normal handoff operations automatically retain private `flight-metrics.json`
and measurement events independently of detailed evidence collection. When
available, the controller can ingest existing native usage logs using
`flight_metrics.py observe --task ... --evidence-dir ... --role ... --client ...
--category ... --native-log ... --session ...`; `summarize --read-only` supports
historical comparison. See the [Settings evidence reference](../../docs/settings.md#workflow)
for measurement scope and limitations. This is optional telemetry from work
already performed and adds no required gate or reviewer session.

## Check admission and lifetimes

At Plan, decide the lifetime of each new scripted acceptance check. Make the same decision for review-requested checks and new or changed witnesses during implementation or repair. Record the check or related group, intended lifetime and concise rationale in the existing Plan, evidence or review record. Name the applicable gate or case IDs and refer to their recorded command and applicability. Identify the behavior and risk, any sufficient existing witness, distinct coverage and sensitivity, expected future relevance, runtime, reliability and maintenance cost.

| Lifetime | Admission decision |
| --- | --- |
| Durable regression | A distinct, repeatable witness for a supported behavior or material failure likely to recur. Prefer reusing, extending or parameterizing an existing native test. Admit the smallest sensitive permanent addition that closes a genuine coverage gap. |
| Reusable targeted/integration | Maintain a check with explicit applicability and a supported invocation, for example an expensive, platform-specific or environment-sensitive integration check. Schedule it when the affected behavior, caller or project policy warrants it. |
| Disposable flight validation | Execute and machine-evaluate a deterministic one-off repro, smoke, migration or environment check for the current flight. Retain its script and result privately. When it exposes a durable gap, promote only the smallest sensitive regression and retain the original validation separately. |

Each permanent addition needs a distinct enduring contribution to coverage. An existing witness that already proves the behavior is sufficient. Reject duplicate permanent witnesses. For any new regression, identify the defect or boundary its assertion would catch and the applicable controls that establish sensitivity. This prospective policy preserves existing regression coverage, required CI, comprehensive qualification and frozen benchmark inventories. Retrospective consolidation or removal of existing tests requires separate reviewed scope, justification and proof that meaningful regressions stay covered.

Lifetime and requiredness are independent. Use the existing acceptance criteria, gate definitions and reviewer obligations to establish required checks, even when their scripts are disposable. A failed, interrupted, unavailable or missing required check blocks acceptance until resolved through the existing workflow. A retained targeted or disposable result does not establish an always-run requirement for a future flight. Existing project-mandated and frozen checks continue to apply.

### Record disposable proof

Keep the executable script or exact immutable source reference and necessary fixtures in private storage outside the checkout. Record its expected outcome and exact invocation in the existing acceptance or gate record. The check must evaluate the expectation and return a meaningful exit status. Include the actual script/source and fixture content, product inputs, runtime and configuration in the gate's fingerprint. Retain the candidate and native identity, actual exit status or observed interruption, original logs, explicitly required artifacts and every attempt, including failed or unavailable attempts. Preserve enough private inputs and references to replay the check subject to the project's evidence retention policy.

For a required disposable script, use the same [native recorder and handoff](#evidence-and-reuse) as for a maintained test. The native `request.command` can invoke a private script by absolute path outside the repository. For example, use `["/absolute/python", "-B", "/private/flight/check.py"]` and include `/private/flight/check.py` plus its dependencies in the `inputs` of the configuration used by `fingerprint.py gate --config /private/flight/inputs.json`. Declare any required reports or native coverage and their exact identities before freezing. Run the gate through the recorder, register governing work when applicable and collect its actual receipt. Apply the existing freshness, controls, repair and reuse rules. A review-requested check uses the existing review obligation route.

Follow the flight's captured [review policy](#review-policy) for optional detailed reports, governing collection and independent reviews. Basic native outcomes, candidate binding and explicitly required proof remain retained under every setting. Enabled CODE and EVIDENCE roles inspect applicable admission decisions, actual distinct coverage and sensitivity, and whether required evidence stays enforced. Use the existing records and gates for admission.

## Select proportional checks

During Plan, discover this project's native check commands, relevant callers and dependencies, and mandatory testing policy. Inspect the changed contract and its consumers; an edited path alone does not establish the affected scope. Record exact commands, scope and rationale in existing gate definitions, with their prerequisites and effective inputs. Apply this default when an owner asks for an ordinary change; the owner need not name a check tier.

| Coverage | When it fits the known impact |
| --- | --- |
| Fast | For an isolated change with a native focused check that proves its behavior, where project policy and existing obligations permit. |
| Affected integration | For known callers or integrations affected by the change; include the native checks for each relevant consumer. |
| Comprehensive | The complete required coverage when impact or project policy demands it. |

Require comprehensive coverage for broad, shared, transitive or uncertain impact, release qualification, or an explicit project requirement. Honor mandatory project checks and already-frozen gates at every level; selection never relaxes those obligations. A selected subset is not a full-suite pass: report only the scope and outcomes actually established.

During repair, use the existing planner and recorder to renew affected proof. A changed shared dependency requires fresh evidence for the checks that consume it. Retain genuinely unaffected valid proof only after verifying unchanged effective inputs and applicability through the supported reuse path. Preserve material failures and their original output; an earlier pass does not resolve a current failure. Preserve current-candidate binding and independent final review when enabled by the captured review requirements. Do not narrow effective inputs or fingerprints to obtain reuse. See [evidence and reuse](#evidence-and-reuse) and [recovering proof after repairs](#recovering-proof-after-repairs) for the existing commands and guards.

Use the adopting project's own commands. FlightCheck contributor paths are examples, not commands imposed on an adopter. Fresh installations from an updated source receive this default Plan guidance. Existing pinned installations retain their current instructions until their supported update; this guidance does not update an installation or change activation.

### Before expensive qualification

As part of Plan or the current repair decision, verify the exact gate's fixture, interpreter, environment, and permission prerequisites before starting it. Use its existing `readiness_command` or the project's supported readiness checks against the same execution context the gate will use. A missing prerequisite calls for restoring readiness. Keep any earlier attempt and its original outcome.

For each retained acceptance and challenge case, compare the observable and expected result with the actual assertion in its mapped check. Record any assertion gap, the focused check that closes it, and which cases genuinely require the broad run and why. Run the focused checks before broad launch and retain their results. Resolve known material scope or proof decisions before launch. Use the selected gate and its existing readiness probe.

For each already-raised observation, record the affected acceptance claim, evidence, and disposition as material, non-blocking, or needs a decision. Record why a non-blocking observation can proceed. Batch in-scope material fixes within the current grant. Take unresolved materiality or repair authority to the owner before launching the gate. Apply this triage to observations already on the table and leave independent final review free to find further issues.

## Verified execution checkout

Before editing a selected flight, run the existing related-work detector. Start
new FlightCheck contributor flights with the [normal Git launch](../../docs/checkout-verification.md#flightcheck-source-execution).
Adopting projects follow their confirmed checkout policy and available native
capabilities. Bind one actual main checkout and explicit editing children
through the shared Registry and confirmed configuration. Native choice accepts
safe branch-only or worktree execution. Explicit worktree-required policy
requires a linked checkout. Discover actual default and protected branches and
pin the intended base. Isolated native detached work remains permitted until
delivery needs a branch.

Use the [checkout contract](../../docs/checkout-verification.md) and source
`setup/install.py checkout` entry point. Retain the registry/flight locator as
`task.checkout_binding`; selected recorder operations also resolve the recorded
owner automatically or receive explicit controller context. Verify the actual
execution directory before checks, review and delivery, preserving identity and
required access in the normal evidence packet. Missing/broken selected ownership
is a blocker; legacy unbound helpers remain compatible. Record native enforcement
limits rather than claiming interception of arbitrary commands.

Resume the recorded checkout; reconcile legitimate moves, branch changes,
restores and client handoffs explicitly, retaining unfinished work and valid
unaffected proof. Pass verified ownership/disposition to #81 in PR & Merge and
release execution ownership safely. Do not delete existing checkouts or implement
another cleanup/retention system. #83 consumes the identity contract and owns its
presentation; #111 consumes the same associations.

## Run and resume

At actual scoped start/resume, review readiness and repair, invoke the shared
`status-sync` operation using the existing confirmed configuration and Registry.
This is a required lifecycle step, not an optional card action. Disabled policy
does no provider work. Required policy's explicit unsynchronized outcome blocks
the applicable transition; advisory policy proceeds while reporting the limit.
Use the exact event/ownership/authority contract in
[status synchronization](../../docs/status-synchronization.md). The schema/early
CODE checkpoint is not full-work review readiness. Card polling, planning and
ordinary replies never write tracker status. Keep explicit scopes rather than
promoting associated parent or roadmap links.

Fresh captures use exactly nine stages: **Plan → UI Approval → Implement → Cheap Tests → Code Review → Authoritative Gates → Evidence Review → Final Verdict → PR & Merge**. The existing long stage identifiers remain stable in saved records; only their fresh-flight display labels and order change.

1. **Plan:** record bounded scope, acceptance, checkout/base and delivery. Capture the [review policy](#review-policy) on each new flight. Set `governing_evidence: true` when detailed collection applies, and complete its applicable Plan challenge. Complete preflight before full implementation. For UI work, create a lightweight interactive prototype using representative synthetic data; minimal loading and interaction checks belong in Plan. Present it promptly, before substantial implementation, backend completion or review-packet preparation. Temporary backend stubs must be identified.
2. **UI Approval → Implement → Cheap Tests:** obtain the owner's decision on that prototype before full implementation. Record explicit Not applicable with a reason for non-UI work; valid prior approval reuse and an explicit owner waiver scoped to the affected surface remain distinct. Preserve unaffected approval and accepted evidence; seek approval only for an affected material later UI departure. Then implement and run the applicable cheap checks, repair failures and refresh affected checks. Show rendered images only on request.
3. When enabled, [decide whether to run early CODE review](#decide-on-early-code-review). If triggered, ask the reviewer to inspect the candidate and scripted acceptance after the cheap checks pass. Repair blocking findings and refresh affected cheap checks before any CODE re-review. Apply the [readiness and triage instructions](#before-expensive-qualification) before expensive qualification. Run the remaining required gates and retain any earlier receipts that cover the required command, scope, and current inputs. Bind any visual findings and freshness check to the report from that run. Execute deterministic checks within the project tool boundary and record live-only checks separately.
4. When detailed collection applies, [collect and confirm governing evidence](#collect-governing-evidence-before-final-review). If EVIDENCE is enabled, validate the final packet with the shared handoff command. Ask one independent final reviewer to inspect the current diff and evidence. Give them a compact packet with the candidate, acceptance criteria, required gates and pass or reuse receipts, original outputs, applicable owner decisions and delivery limits, and any early findings and repairs. Capture and structurally validate the original final EVIDENCE response, then pass it directly to `handoff.py verdict` once. That call records the decision and obligations together and can retain an eligible unaffected checkpoint on REVISE. Only successful current verdict validation permits authorized landing when EVIDENCE is enabled. When EVIDENCE is disabled and CODE is enabled, obtain the independent final CODE assessment through `final-code-review` and `verdict`; when both reviewers are disabled, require a ready `CHECKS_PASSED` disposition before authorized landing.

On resume, reconcile open work and registered evidence jobs with the current checkout, active processes and applicable provider state. Use the shared resume summary to route the task. When it reports `final_review`, validate the final packet and send it directly to the enabled independent final reviewer. When only CODE is enabled, validate the final CODE assessment or reuse of a complete current earlier CODE judgment. With both independent reviewers disabled, obtain the current check-only disposition. If the candidate or evidence changes during preparation, or the final packet is blocked, return to the normal resume path. Keep failures and interrupted results. Repair in scope and run the cheapest affected check first. Reassess the need for early CODE review after material changes to scope, behavior, risk, or acceptance assertions. Renew final review when its candidate or evidence changes. Record elapsed time, reruns, and review returns. Continue authorized repairs with no default cycle count or timed continuation limit. A second REVISE alone does not require a pause. At an explicit owner checkpoint or cap, or before an action exceeds authorized scope or spending, preserve the current verdict, valid evidence and outstanding obligations and ask the owner whether to continue. A failed authoritative gate returns to applicable Plan or Implement recovery. Unresolved blockers hold landing.

## Captured workflow and early UI routing

New preflight contracts capture `workflow_version: "ui-after-plan-v1"`. Before issuing an implementation brief, set `plan.complete: true`; UI work also records `plan.prototype_ready: true` and `plan.loading_checks_passed: true` after the minimal prototype actually loads and its interactions work. The existing `preview` binds `surface`, `approved_surface` and `decision_reference`. `approval_reused: true` records valid reuse. An explicit waiver uses a nonempty `waiver` reference and `waived_surface` matching the current surface. Non-UI work records `preview: {"applicable": false, "reason": "No UI change"}`. The public `brief`, `checks`, `resume`, `next-action` and review routes block full work while the fresh Plan/UI prerequisite is unresolved. This is workflow routing, not interception of arbitrary commands. Every public route (`brief`, `checks`, `resume`, `next-action`, `code-review`, `review` and `verdict`) reports the same `workflow_prerequisite` object, computed once from the captured version; captured legacy flights report their unchanged legacy preview semantics through it.

For independently approved UI parts, optional `preview.components` maps stable component names to the same surface/approval bindings; retain the overall `decision_reference`. Only `affected_components` with missing or changed approvals return for a decision. A surface fingerprint change is not automatically material: identify the affected intended behavior and reuse valid approval for unchanged behavior rather than reopening the whole UI.

A frozen contract's workflow version wins on resume. Existing markerless contracts, saved snapshots and missing-version historical flights retain `legacy-v1` semantics and order; no receipt, reviewer binding, historical result or accepted evidence is migrated. New task-card publications capture the new version, while existing cards keep their captured order. Do not change versions mid-flight. When implementing workflow changes, record the bootstrap explicitly before edits: retain the flight's captured controller/card order and reuse any owner-authorized early Plan design decision at its captured UI gate. #133 follows that bootstrap; it does not reorder itself when its code changes.

### Decide on early CODE review

When CODE review is enabled, run it for material risk, such as a migration, permission or trading change, a change to a shared contract or across a boundary, or uncertainty about the approach or acceptance where early review could avoid substantial rework. A small diff can change behavior for many callers.

Skip early review when the change establishes or restores one bounded invariant, the affected paths are understood, and focused checks cover the change and relevant compatibility controls. A shared implementation is a reason to trace affected callers. Run early review if their impact or coverage remains materially uncertain. Record the decision and its reason for the current candidate after the cheap checks. Set `early_code_decision` on the task with the current `candidate`, a boolean `required` and the decision `reason`. If required, obtain and record the independent CODE response through `handoff.py requests` before authoritative qualification and final review. Reassess the decision after material changes to scope, behavior, or evidence. When early CODE is required, its recorded review must match the current CODE decision basis. If a changed cheap receipt changes that basis, obtain a current CODE review. Authoritative-only receipts belong to the later evidence stage and leave the CODE basis intact.

### Prepare each session

Use the project instructions and the relevant stage input. For a fresh implementer, the adapter can run `python3 scripts/handoff.py brief --task "$task_json" --evidence-dir "$evidence_dir"` with the task scope, acceptance, delivery boundary, and required gates. Use the retained preflight evidence root when the task JSON is stored elsewhere. A bare brief can resolve an explicit captured version or a contract beside the task; otherwise it blocks with an actionable request for `--evidence-dir`, rather than inferring legacy routing from a missing contract. The brief supplies the standard early CODE criteria. Set `early_code` to the full applicable criteria when the project adds its own risk triggers. Include `preview` for UI work. Set `invocation` on worker-owned gates to the worker-facing command or command arguments. The brief lists gate ownership and scope and includes only worker-facing invocations. Give a resumed worker its current blockers and affected checks.

Give the CODE reviewer the validated CODE packet, including the task scope and acceptance criteria, with original evidence available when needed. Give the final reviewer the validated final packet. Open the applicable guide section when a stage input leaves a decision or requirement unresolved. Load status-card instructions for interactive tasks with a configured card.

See the [small first-flight guide](../../examples/existing-project/docs/first-flight.md) for supplied pytest reports/fingerprints, portable runtime tests, controller capture and safe candidate refresh. Complete setup and mutating hooks before freezing. Run applicable CODE review first, then authoritative checks, then the separate EVIDENCE review if enabled. Otherwise obtain the applicable terminal CODE verdict or, with both independent reviewers disabled, the no-review disposition.

## Evidence and reuse

For each check, record the run and candidate identity, exact command, coverage and skips, environment identity, relevant inputs before and after, exit status, and path and digest of original output. Include dependencies, linked files, test data, and report-producing runtimes where the check uses them.

### Capture native check output

Use your project's existing artifact recorder or copy the optional [capture script](../scripts/capture_check.py). The example needs Python 3 on a POSIX host and uses the standard library. Run it from the project root with an owner-only evidence directory outside the checkout. Use `--create-evidence-dir` to create a missing directory with mode 0700; an existing public directory is rejected. Set `evidence_dir` to that approved location and `candidate` to the current frozen candidate identity. The examples below show the standalone recorder. For governing runs, [register the job before dispatch](#collect-governing-evidence-before-final-review) and pass its `--job` ID.

```sh
python3 scripts/capture_check.py --evidence-dir "$evidence_dir" --candidate "$candidate" \
  --scope "Full offline pytest suite" --summary pytest -- .venv/bin/python -m pytest -q

python3 scripts/capture_check.py --evidence-dir "$evidence_dir" --candidate "$candidate" \
  --scope "Clippy for all targets" -- cargo clippy --all-targets
```

Add `--readiness-command` (a JSON argument array) to check a gate's required runtime, dependencies and sandbox capabilities before a long run; record it as the gate request's `readiness_command`. It runs first, under the same environment. A failing probe never starts the native command: the receipt has status `unavailable`, no native exit status and a retained `readiness.log`. `checks` and `next-action` route it to `restore_environment`, distinct from a product failure (`repair`) or a pass. A missing probe never weakens other gate requirements.

Each invocation creates a fresh private run directory for evidence and runs the command without a shell. The check runs in the project checkout with noninteractive stdin and must wait for its workers. The recorder writes combined stdout and stderr to `output.log`, then replays that file after the check ends. Display truncation or a closed display pipe leaves the original file available. `run.json` records the exact command, requested scope, actual exit status, and the output's relative path and SHA-256. The project still owns test isolation, access policy, and verification of the candidate and actual coverage.

The optional pytest summary mode records recognizable final totals and distinguishes a captured warning summary, a completed run with no reported warnings, an incomplete run, and an unavailable summary. Suppressed or unrecognized summaries leave the original log available. Without the optional parser, warnings are marked unclassified and can be inspected in the native output. Retain separate report files under the project's existing evidence rules. A killed recorder can leave an incomplete packet with no observed exit status.

### Reuse a result

Use the recorder with a stable `--gate` and a project-owned `--fingerprint-command` (a JSON argument array) for checks whose receipts are verified or reused. Run this same invocation for a fresh attempt or on resume. Cheap checks outside the receipt-based handoff can run directly.

```sh
python3 scripts/capture_check.py --evidence-dir "$evidence_dir" --candidate "$candidate" \
  --gate offline-pytest --scope "Full offline pytest suite" --summary pytest \
  --fingerprint-command '["python3", "scripts/fingerprint_check.py", "offline-pytest"]' \
  -- .venv/bin/python -m pytest -q
```

The project implements the fingerprint command. Its stable, nonsecret output must cover every gate input and the relevant runtime, including dependencies, fixtures and configuration. Exit unsuccessfully if any required input is unavailable. For a visual gate, use a command that validates a freshly produced, current report. Supply each report to retain with `--artifact` using stable paths relative to the invocation report directory. When retaining reports, add `--isolated-reports`. The recorder creates a fresh private directory and supplies it to the native runner as `FLIGHTCHECK_REPORT_DIR`. The producer must write its reports there during that invocation; checkout reports, old globs, symlinks, and missing reports cannot supply proof. Include the producer and all its inputs in the fingerprint.

Keep one private evidence root per task and use the same gate identifier for all attempts of a given check. The recorder serializes those attempts, marks the newest one before executing, and compares the current fingerprint to both fingerprints from that run. It checks the saved command, scope and original output and report digests before recording reuse. A failed, interrupted or incomplete newer attempt prevents reuse of an older pass. Use `--refresh` to force a new attempt under that gate identifier, including after an explicit invalidation. Send every governing attempt through the recorder when reuse is enabled. The recorder retains the native exit status if a check ran, and missing artifacts or fingerprints make the receipt ineligible for reuse.

Include link-target existence in docs fingerprints. For visual checks, bind the producer and findings reader to the same run and inputs.

### Verify native test coverage

A project can produce a fresh JSON coverage report from each governing native run and retain it using `--artifact`. Use the trusted check runner to translate native reports into four arrays of unique test identities named `passed`, `skipped`, `expected_failures`, and `failed`. Generate the report from that run inside `FLIGHTCHECK_REPORT_DIR`, using `--isolated-reports`; never glob historical reports to calculate current coverage. Keep required baseline identities and their outcomes in a separate file with the same schema. Freeze its digest independently of the worker.

Set the gate's optional `coverage` object with `artifact` equal to the report path in `request.artifacts`, `baseline` equal to the baseline file path under the evidence root, and `baseline_sha256` equal to its frozen digest. The handoff verifies both digests, compares identities and outcomes, and includes verified totals and the baseline comparison. A reported failure, missing required identity, changed baseline outcome, or damaged evidence blocks the gate.

### Carry checks across the handoff

Give the worker the exact configured invocation for each gate it owns, including the stable gate ID and task evidence root. Add `--owner worker` to its recorder invocation. For gates owned or taken over by the controller, use `--owner controller`. Execute the canonical command through a trusted recorder under the project's tool boundary. The task adapter owns the evidence store and establishes which recorder can write governing receipts. A manually assembled pass or an ad hoc test run does not establish governing evidence. The worker hands off the candidate identity and any unresolved failures. The recorder supplies the evidence.

```sh
python3 scripts/handoff.py checks --task "$task_json" --evidence-dir "$evidence_dir"
```

Use the resulting plan at the applicable stage. Carry a current verified receipt directly into the next stage. For `reuse`, use the recorder to bind the matching older pass to the current candidate and retain its reuse decision. For `run`, the controller takes over and records a fresh result with `--refresh`. For `repair`, return the current failure to the implementer. For `wait`, reconcile the in-progress attempt before continuing. If the process has stopped without a result, resolve the incomplete attempt and record a fresh run. Validate the final packet against the same gate definitions. Keep check commands, coverage, phase, and independent review requirements in force when the owner changes.

After handoff, for governing collection, one controller registers the due gate before launching it in the background through the existing recorder. Park the implementation worker until repair or another assigned action is needed. Wait on the existing recorder completion and card heartbeat. Report completion, failure, stale heartbeat or owner input from the observed state. Use one bounded observer only when the client needs one. Reconcile the current attempt before retrying.

### Collect governing evidence before final review

When detailed collection applies, set `"governing_evidence": true` on a new task before `preflight` so the contract requires collection. Do not register optional detailed evidence jobs when collection is disabled. A saved flight without this requirement or registered jobs retains its captured behavior. Start using the collection procedure on that flight by registering its next governing job.

The governing chat registers each check or evidence job against the current candidate before dispatch, including work it hands to an implementation worker, subagent or background process. Use a fresh job ID for each attempt and pass it with the exact recorder invocation. For example, register a worker's refresh of the `offline-pytest` gate, then give the worker the command with the matching candidate and job ID.

```sh
python3 scripts/handoff.py evidence-register --task "$task_json" --evidence-dir "$evidence_dir" \
  --job offline-pytest-refresh --gate offline-pytest --owner worker

python3 scripts/capture_check.py --evidence-dir "$evidence_dir" --candidate "$candidate" \
  --job offline-pytest-refresh --gate offline-pytest --owner worker --refresh \
  --scope "Full offline pytest suite" --summary pytest \
  --fingerprint-command '["python3", "scripts/fingerprint_check.py", "offline-pytest"]' \
  -- .venv/bin/python -m pytest -q
```

Register an evidence-producing command outside the gate list with `--evidence-name NAME` in place of `--gate`. Give the recorder the same job ID and use the project's normal evidence requirements for the result.

Use the job's recorder path to inspect the exact outcome and collect it from the governing chat. Pass the exact attempt's `run.json`, or the recorder's `reuse.json` when it verified reuse for this job. Wait for receipts from queued and running jobs. A finished, failed or interrupted attempt still needs collection. A completion message or process exit is only a signal to inspect the original receipt.

```sh
python3 scripts/handoff.py evidence-collect --task "$task_json" --evidence-dir "$evidence_dir" \
  --job offline-pytest-refresh --receipt "$receipt"
python3 scripts/handoff.py evidence-confirm --task "$task_json" --evidence-dir "$evidence_dir"
```

If an attempt stops before writing a terminal receipt, verify that the process has stopped and use `evidence-collect --job ID --interrupted REASON` with the observed outcome. Keep the interrupted attempt and renew any required proof it left unresolved. A genuine current check failure returns to repair. When all governing jobs are reconciled, the governing chat explicitly confirms the collected evidence. Confirmation binds the candidate, registered jobs, latest verified receipts and required proof. A new dispatch or change to governing evidence requires fresh confirmation, including when the candidate is unchanged.

## Resume summary and final packet

Keep the adjacent Python files from [`scripts/`](../scripts) together. The project adapter writes a task JSON file for the current checkout before either command. Use the same required gate definitions for recording and validation.

```sh
python3 scripts/handoff.py resume --task "$task_json" --evidence-dir "$evidence_dir"
python3 scripts/handoff.py review --task "$task_json" --evidence-dir "$evidence_dir"
```

| Task field | Value |
| --- | --- |
| `candidate`, `saved_candidate` | Current frozen candidate identity from the checkout and the identity saved in the handoff. |
| `review_policy` | Captured effective review settings (CODE, detailed evidence and EVIDENCE review) from Plan. The verified checkout and frozen contract retain the policy across candidates and resume. |
| `preview` | Fresh non-UI work uses `{"applicable": false, "reason": "No UI change"}`. Fresh UI work records the current `surface`, matching `approved_surface` and owner `decision_reference`; `approval_reused: true` records valid reuse. An explicit scoped waiver uses `{"surface": "CURRENT", "waiver": "OWNER_REFERENCE", "waived_surface": "CURRENT"}` with the actual current surface and granted reference. Captured legacy flights retain their prior `null` non-UI and preview/waiver semantics. |
| `gates` | All required checks. Each entry has an `id` matching the recorder's gate identifier and a `request` with the exact `command`, `scope`, `summary`, `fingerprint_command` and `artifacts` used by the recorder. Set `phase` to `cheap` for checks that must pass before CODE review. The default is `authoritative`. Set `owner` to `worker` for an assigned worker gate. The default is `controller`, including for older receipts without an owner. Final review validates both phases. For an explicitly reused pass, include `reuse` with its receipt path relative to the evidence root. |
| `resume_state` | State verified by the task adapter. Flights using collection require this state for final readiness. Set `phase` to `awaiting_final_review` (or `awaiting_disposition` when EVIDENCE is disabled) and `pending_work`, `pending_decisions`, and `active_processes` to `false` once reconciled. Leave uncertain state unset. |
| `review_checkpoint` | Written by `verdict` after a properly bound final REVISE; never set it by hand. |
| `reviewer_access` | Optional `{"session": ..., "boundary": {...}}` declaring the actual current reviewer session and effective boundary for access reuse. |
| `final_review`, `repair_assessment` | After a final REVISE, the prior final reviewer's `session`, `candidate` and `verdict`, and the recorded early-CODE decision for the repair (`early_code` boolean and `reason`). |
| `diff`, `acceptance`, `delivery` | For final review, the current diff's path inside the evidence root, the acceptance criteria and delivery boundaries. Supply `decisions` and `findings` when there are owner decisions or early review findings to carry forward. |

The resume summary reports the current and saved candidate, preview applicability, and which gates are reusable, stale, failed, missing or unverified. It runs the configured fingerprint probes and validates retained evidence. Fresh flights require completed Plan. UI work also requires the loaded prototype and current referenced approval, valid approval reuse, or an explicit waiver matching the current `surface` through `waived_surface`. Fresh non-UI work uses the explicit not-applicable object above. On a saved flight with legacy resume routing, `final_review` requires explicit clean resume state, an unchanged candidate, reusable required checks, and the captured workflow's resolved prerequisite. The legacy fallback is `resume_work`. Run the applicable recorder invocations to establish current pass or reuse receipts.

When EVIDENCE is disabled, use `disposition` in place of the final review packet and retain its exact current output if ready. When EVIDENCE is enabled, the final command binds the diff digest and verifies the latest required attempts, current fingerprints, original output and artifact digests, configured test coverage, reuse decisions, and preview applicability. Exit status 1 means there are unresolved prerequisites. Repair them before starting final review. Exit status 0 means the packet is ready for a reviewer to judge correctness and coverage. Refresh the packet when the candidate, gate results or decisions change. Reviewers can follow the evidence paths for exceptions and ambiguous results.

For flights using collection with EVIDENCE enabled, `review`, `resume` and `next-action --target final` report the same readiness decision. All three require `saved_candidate` to match the current `candidate`, `resume_state.phase` to be `awaiting_final_review`, and all three resume flags above to be `false`. Reconcile the saved candidate and resume state against actual work, decisions, and active processes before recording them. The decision identifies any unresolved resume state, outstanding job, receipt or missing confirmation. Keep required early CODE before authoritative qualification and final review. Use `review --prepare` to build the packet for the actual reviewer-access probe while collection is pending. Open final review only when ordinary `review` reports readiness. Move the tracker to Review at that point under the existing status grant. If governing evidence changes after review opens, collect and confirm the updated evidence and obtain assessment on the current decision basis. `verdict` checks that basis again before authorizing landing, and the existing verified reuse path can carry forward unaffected accepted proof.

## Bounded incremental evidence review

The first preflight of a genuinely new flight freezes `review_protocol: "incremental-v1"` in `acceptance-contract.json`. With detailed evidence enabled, bounded incremental review is the default: no `task.incremental` activation is needed, and removing that mutable task field cannot downgrade the frozen protocol. Existing markerless contracts retain legacy behavior, including compatibility with their explicit incremental configuration. Preflight reports the selected protocol, a declared `dependency_map` and canonical access-report path without rewriting the task; initial declarations are not accepted proof. The validated CODE or final packet carries the current full diff and repair diff when applicable. Its `incremental_evidence` includes new or changed evidence (`delta`), all `unresolved_obligations`, and `dependencies` mapping acceptance claims to accepted proof, effective input bindings, invalidation status, and original evidence references. `decision_basis` and `decision_basis_sha256` bind the current review decision; `access_manifest` and `access_manifest_sha256` identify the evidence needed at this phase. `navigation` provides optional labels and aliases, not proof. This is a compact entry point to retained originals, not a replacement archive or a new evidence ledger.

A successful default-protocol `verdict` stores its complete validated output in the existing private `task.review_validation`. Its `incremental_context` contains the decision basis and digest, and `native_review` with the actual `reviews/<sha256>.json` reference and digest. A final REVISE that is bound to the current decision basis and verified reviewer access leaves a claim checkpoint in `task.review_checkpoint`: the criteria and their cases that the reviewer assessed sufficient, that have verified governing gates, and that no blocking finding or request links through `dependency_ids`. A blocking item without `dependency_ids` could affect any claim, so it prevents a checkpoint. The checkpoint retains the original native review, a copy of the actual access report and its session, the decision basis and the unresolved obligations. It is never an approval: `verdict` still requires every criterion and case assessed sufficient in a current review, and a later successful verdict supersedes it. Later packets reuse only unchanged checkpointed claims; other criteria are `reopened`. A damaged, wrong-session, wrong-basis or missing-original checkpoint blocks with `incremental claim checkpoint` and reopens every claim. Changed dependencies (`changed`) and new findings linked through `dependency_ids` (`reopened`) still invalidate claims.

A later non-approving final EVIDENCE decision without a replacement checkpoint records `task.review_superseded`. It retires older reuse in that task, including an older successful validation or claim checkpoint, and reopens those claims for independent assessment. The retained `review_sha256`, verdict and reason identify the newer decision; `checkpoint_native_review` and `validation_native_review` retain earlier native-review references as provenance, not approval. These native-review references preserve provenance; `review_superseded` does not store an earlier checkpoint or its decision basis. An existing `review_validation` keeps its own basis, but cannot supply reuse while superseded. A subsequent valid checkpoint or complete approval clears `review_superseded` and supplies the new reuse basis. This concerns the current task's superseded reuse; it does not revoke accepted implementation or unaffected evidence from a separate completed flight.

Later packets automatically derive accepted bindings from that retained validation, verifying the native review, accepted claim assessments and effective dependencies before offering reuse; `incremental_evidence.accepted_context` exposes the verified prior snapshot. Missing accepted metadata means no accepted bindings. No parallel ledger or historical acceptance is created. Legacy records without these bindings remain usable through the existing workflow but cannot establish automatic semantic reuse; do not reconstruct their archives or migrate ledgers to qualify them.

Assess every final acceptance criterion and every acceptance/challenge case. Reuse valid accepted proof for unchanged claims after checking its bindings and applicability. Require a concrete reason, changed dependency or contradiction before reopening that proof; a plausible specific counterexample is enough to investigate and request a targeted check. Review the current diff and changed evidence skeptically so new defects remain discoverable. Do not routinely reinspect the entire historical archive or recursively qualify an accepted archive. Consult original evidence when a claim is unsupported, inconsistent, changed, invalidated or specifically challenged. A covered inaccessible duplicate is not automatically missing proof when the evidence necessary for the current decision remains accessible.

The adapter must perform actual read-only boundary and access probes for the current reviewer session, not infer access from the controller's filesystem. Build the packet's manifest, probe the exact absolute required paths through that boundary, save the actual report as `reviewer-access.json` under the private evidence root, and rebuild the validated packet before review. The default protocol supplies this report path when `task.incremental` is absent; access remains pending until the actual adapter probe succeeds. The report has `manifest_sha256`, `session`, `boundary: {"read_only":true,"write_rejected":true}`, and `files` entries with `path`, `sha256`, and `readable:true`. It must bind the current manifest and verified target bytes. When a later packet changes only its decision content, an earlier report can be reused (`access_status: "reused"`) only if `task.reviewer_access` declares the same actual session and identical boundary, and every current manifest path has an entry with identical bytes. A new session or a changed, unknown or undeclared boundary needs a fresh probe of the full manifest. New or changed files are listed in `access_delta` for a fresh probe. Within one invocation each gate is verified once and shared by the packet, obligation, access and review-recording steps; repeated preparation with unchanged inputs produces the same packet and writes no new state. Failed access to necessary decision evidence leaves review pending; repair the harness or access before launch. CODE access covers cheap-stage evidence and historical CODE obligations; unrelated later gates remain pending until their phase.

Optional `task.incremental` fields configure advanced inputs rather than activate new flights. Use `access_report` for a different evidence-root-relative report path, `navigation` for labels or aliases, or `accepted_validation: {"reference":"final-verdict.json","sha256":"ACTUAL_SHA256_OF_VALIDATION_BYTES"}` for an explicit retained successful validation reference. Declare bounded source/assertion/dependency excerpts needed for the decision in `required_evidence`, for example `[{"reference":"decoder-excerpt.txt","sha256":"ACTUAL_SHA256_OF_EXCERPT_BYTES","phase":"both","criteria":["behavior"]}]`. `phase` accepts `code`, `final` or `both` (default); omitted `criteria` applies to all acceptance criteria. Relevant declared evidence remains required in actual reviewer access even for accepted claims, and its bytes bind the decision basis and dependency digest. Missing or damaged required evidence blocks review; moving it into navigation cannot retain acceptance.

The native review must return the packet's `decision_basis_sha256` in incremental mode; the field remains optional for legacy reviews. CODE returns `phase: "code"` to bind the CODE basis; final review uses `phase: "final"` or omits it. Findings and test requests may include `dependency_ids` from the packet (stable IDs of the form `criterion-<criterion-id>`) to identify affected claims in the existing obligation ledger. They do not replace concrete references or clear any outstanding obligation. Candidate, diff, evidence, claim or obligation changes invalidate the prior basis or current verdict as applicable. Navigation labels, ordering, or alias relocation preserve applicability only when the current candidate, decision content, and verified target bytes are unchanged and fresh boundary/access validation succeeds. Navigation alone never authorizes reuse.

Send a failed current check directly to implementation through the existing `next-action` recovery path before review. Refresh only affected proof at the existing gate granularity, preserving unrelated valid proof and all outstanding obligations. Do not narrow fingerprints to obtain reuse. Retain conditional early CODE review and one independent final skeptical code-and-evidence review when each is enabled; incremental mode adds no outer review cycle. Measured review-time savings alone do not establish savings for the whole flight.

These protocol defaults for applicable detailed reviews apply to fresh flights using the merged source containing this change, including later reviewed source installs and development builds. Existing copied adopter projects and the published 0.1.0 wheel, sdist and Homebrew installed source remain unchanged. This source change performs no automatic update, backport, release or installation.

## Launch, required disposition and optional audit

Use the [lifecycle contract](../../docs/flight-lifecycle.md) alongside checkout
verification. At launch, run association-first lightweight detection and record
concrete flight-owned local/remote refs and temporary worktrees with explicit
cleanup authorization. Keep it separate from delivery; preserve historical and
unexpected artifacts without inventing grants. Include external preservation of
expressly owned ignored/private assets and durable evidence/card/helper runtime.

After actual merge, complete required safe disposition inside PR & Merge. Verify
all relevant source changes at the pinned integration commit and its reachability
from the actual target, including squash/rebase delivery. Recheck exact identities,
source heads, ownership, protection, locks and checkout/private-data state before
each authorized action. Prefer native cleanup, capture its real result, and verify
actual path/admin/ref outcomes. Attempt independently eligible actions even when
another artifact is blocked. Setup-approved retention may close the flight with
retained artifacts, recording actual failed/unknown outcomes, policy, reasons,
next actions and relevant ownership reservations. Uncovered/missing disposition
remains pending; no unresolved operation is a cleanup success. Unknown operations
block conflicting mutations after closure and remain visible to launch/audit.
Retention never waives implementation, checks, reviews or verified delivery.
A merged PR alone is insufficient. Resume with the same inventory and leases.
Release execution ownership only after the current verified-disposition gate
passes; use a same-clone retained control root and verified external helpers when
the main temporary checkout has been removed.

Reuse a confirmed persistent `cleanup_policy.deferred_disposition` policy at
new adoption; missing or explicitly denied approval never creates retention
acceptance. A scoped `deferred_primary` handoff may release the owning execution
session while retaining its native primary checkout for separate maintenance.
Before release, verify accepted source/check/review evidence, authorized
integration, complete artifact accounting, private-work/history preservation and
an independent external helper/card runtime. Never require a chat to remove its
own primary checkout. Attaching the checkout elsewhere grants no native rights.

For an existing frozen record, append the explicit owner decision through the
lifecycle's `amend-owner`; admit an already completed owner CLI action through
`reconcile-owner` with exact source/artifact identities and verified recovery,
preservation and independent observations. Keep original grants, frozen binding,
failed native operations and genuine unresolved reservations. Manual removal is
its own method, not native archive success. Do not repeat deletion or replay
accepted implementation tests/reviews solely to finish operational disposition.
Reuse unaffected accepted evidence, refreshing current execution eligibility and
authority; a real implementation change still follows the nine stages. This
adds no cleanup skill, replacement Registry or outer review campaign.

After full issue acceptance, authorized delivery and complete disposition,
perform separately authorized accepted issue closure and invoke
`status-sync` with `accepted_completion`. It verifies actual completed closure
and provider status, using closed Registry/delivery bindings from stable control
even after worker removal. A status-only grant never grants closure through
unverified native automation. Partial delivery, blocked disposition and cancelled
closure remain distinct; do not add auto-close PR keywords for partial work.

The full on-demand repository audit is separate from launch and execution. It
reports all discoverable branches/worktrees, including manual artifacts, with
recommendations and honest remote/client/protection/integration limits. Never
fetch/prune or run mutation/client-cleanup commands during audit. Recommendations
require a separate scoped authorization and fresh revalidation before action.
Audit also performs no owner amendment, manual reconciliation, execution release
or Registry/configuration write, and never silently transitions into execution.
Report deferred/manual/unknown outcomes with their reason, responsibility,
reservations and next action; keep native archival coverage explicit.

## Independent review

Launch `workflow-evidence-reviewer` for the final code and evidence verdict only when enabled. Launch `workflow-code-reviewer` only when enabled and the early review criteria apply. Give each applicable reviewer a separate read-only session in the selected client with the tools and evidence needed for their review. Check the effective sandbox and available tools before using the role. A role's instructions do not set its sandbox. Reviewers must have no provider write tools or access to secrets, and no executable hooks should run in the review session. If the client cannot provide that boundary or the reviewer cannot inspect required evidence, keep the review pending. [Codex custom agents](https://learn.chatgpt.com/docs/agent-configuration/subagents)

Retain the early review session handle and its candidate, verdict and findings when the harness supports secure continuation. After an in-scope repair, write the current full `diff` and the diff from the reviewed candidate to the repair into the task evidence root. Include an `early_review` object with the prior `session`, `candidate`, `verdict`, relative `findings` and `repair_diff` paths, and `scope_unchanged: true` only after confirming that the repair stays within the reviewed scope and risk boundaries.

```sh
python3 scripts/handoff.py code-review --task "$task_json" --evidence-dir "$evidence_dir"
```

Exit status 1 with `action: blocked` means a required cheap check has no verified pass for the current candidate. Resolve the listed blockers before launching or resuming CODE review. For `action: resume`, continue the named early reviewer under the same read-only boundary. Give them the current candidate, cheap-check results, repair diff, prior findings and affected call paths, with the full diff available. Ask for a new verdict on the current candidate. Expand review if the repair exposes new risks or changes affected behavior. For `action: start`, an unavailable session, or a changed boundary, start a fresh read-only CODE review if early review still applies. Use a separate final reviewer with the full candidate and current evidence when EVIDENCE is enabled.

Retain each review's actual role, candidate, coverage, findings, and disposition. A complete review explicitly reports zero findings when clear. The implementer routes the verdict using those findings and does not submit a review on the reviewer's behalf.

## Landing

| Highest current finding | Verdict | Action |
| --- | --- | --- |
| None, with complete review | `APPROVE` | Begin authorized landing automatically. |
| `NIT` | `APPROVE_WITH_NITS` | Update or add tracker items, then begin authorized landing automatically. |
| `CONCERN` | `APPROVE_WITH_OBSERVATIONS` | Present the actual observations and get separate owner approval to land the current candidate. |
| `BLOCKER` | `REVISE` | Return to scope or implementation and renew affected verification. |
| Required review missing or incomplete | Pending | Wait for the missing evidence or review. |
| Both reviewers disabled and all required checks and obligations current | `CHECKS_PASSED` (disposition) | Begin authorized landing after verifying delivery prerequisites. No independent final approval is asserted. |

Before any provider write, verify the actual head, target, branch protections, required CI, and current grant. If the provider requires no CI, record it as inapplicable. A required check with no result stays pending. After an ambiguous provider response, inspect the actual remote state before retrying. Record the verified result.

Offer the explicit [Land and clean up](../../docs/flight-lifecycle.md)
choice at Plan or when the owner grants landing authority. Use `lifecycle
record-landing` to bind that one decision to separate delivery and cleanup
grants. Use `prepare-landing` with the current validated verdict or check-only disposition before the
ordinary provider merge. For flights using collection, `prepare-landing`
revalidates the governing evidence and holds the governing evidence lock until
it publishes the landing preparation. Continue with `finish-landing` from stable control
as part of the same landing. It checks the actual merged PR and integration
before using the recorded cleanup grant. Carry the verified closeout status
to the card and keep exact blockers and next actions with the flight. Existing
merge-only authority keeps its recorded scope.


## Acceptance proof and handoff preflight

The adapter records human scope and delivery first, then writes structured `acceptance` entries in the private task file. Each entry has an `id`, `description`, and nonempty `proofs`. A check proof uses `{"kind":"check","gate":"behavior","assertion":"tests/test_api.py::test_rejects_invalid checks the returned error","tests":["test_api.test_rejects_invalid"]}`. `tests` names exact identities in that gate's verified coverage report. Omit identities only for a check with no native test identities, such as a diff policy check, and describe its actual assertion. Every configured gate remains required. Suite success and counts alone do not prove the assertion's adequacy.

An owner decision proof uses `{"kind":"owner","reference":"owner-decision.json"}`. The referenced private file needs `authority: "owner"`, `accepted: true`, the current `candidate`, `criterion` ID, and a nonempty `source` and `reason` taken from the actual owner instruction. For a nonautomatable criterion, set `automatable: false`, explain `reason`, and use `{"kind":"review","assertion":"What the independent reviewer must inspect"}`. Do not reclassify an automatable requirement to bypass a failed test.

```sh
python3 scripts/handoff.py preflight --task "$task_json" --evidence-dir "$evidence_dir"
```

Preflight creates the private directory when missing, freezes the acceptance criteria and complete required gate definitions (command, scope, fingerprint probe, reports, coverage baseline/digest, and phase) in `acceptance-contract.json`, and executes and validates a small real recorder probe. For enabled reviews, the adapter must additionally verify its actual reviewer sandbox: reviewers can read the entire packet and needed source but cannot write source or evidence, execute native checks, access secrets or provider write tools, or run executable hooks. A failed read or write-boundary probe is a harness failure to repair before launch. Instruction text alone is not a sandbox. Limit native check write access to its invocation report directory, necessary build/cache/scratch paths, and disposable fixtures; keep the acceptance contract, ledger, baselines, and controller receipts protected by the tool boundary.

On resume, run preflight with the same task root. Missing, legacy prose-only, changed, or dropped acceptance/gates block review. To implement an actual owner scope change, record a private owner decision containing the current candidate, `authority`, `accepted`, `source`, `reason`, and `previous_contract_sha256` for the existing contract; pass its relative path with `--amend-contract`. This archives the old contract. An already authorized instruction can supply the decision without asking the owner again. Keeping a gate ID does not authorize changing its definition or removing coverage. Added gates strengthen the contract and need no waiver. Ownership may move to the controller and per-run reuse references may change without weakening the frozen definitions. Migrate older tasks explicitly rather than silently treating old prose as verified proof.

## Adoption configuration before freezing

Preflight validates configured inputs before writing a new acceptance contract. For each gate with `coverage`, its `baseline` must resolve to an existing file inside the private evidence root, including through symlinks; `baseline_sha256` must be its actual 64-character lowercase SHA-256. The baseline must contain exactly the four outcome arrays (`passed`, `skipped`, `expected_failures`, `failed`) with unique nonempty native IDs across all outcomes. An empty four-array baseline is valid for a new project. A bootstrap label never exempts an invalid supplied baseline. Gates without native coverage do not need a coverage baseline.

Native behavior cases need an existing gate ID, exact `tests` identities, isolated reports and a distinct retained test/fixture specification artifact. Declare it alongside the coverage artifact:

```json
"coverage": {
  "artifact": "coverage.json", "spec": "spec.json",
  "baseline": "baseline.json", "baseline_sha256": "ACTUAL_SHA256_OF_BASELINE_BYTES"
}
```

Both names must appear in `request.artifacts`; `isolated_reports` must be true. For compatibility, an existing gate with exactly one artifact besides its native coverage report may keep that unambiguous artifact as its implicit spec. With several possible spec artifacts, set `coverage.spec` explicitly. Report-only policy callers remain supported; genuine behavior still needs cases and spec controls. Legacy malformed configurations now fail with a named field and guide pointer; repair configuration before freezing, retaining any established contract and using the owner amendment procedure when its definitions actually change.

Configuration validation does not require future runs, challenge bindings not yet proposed, or omitted qualification controls to exist. Those remain pending evidence obligations. An explicitly supplied binding must be structurally valid; it is not a passing native result. A failed new configuration does not leave an invalid newly frozen contract or overwrite an earlier contract.

## Native response schemas

Export the machine-readable JSON Schema without a task or evidence directory:

```sh
python3 -B scripts/handoff.py schema --kind challenge
python3 -B scripts/handoff.py schema --kind review
python3 -B scripts/handoff.py schema --kind coverage
```

Implementation and scope-only challenge briefs include these field types and illustrative response examples. Replace placeholders with actual scope/candidate IDs, inspected evidence and assessments; example JSON is not a reviewer verdict. The stdlib validator implements the schema keywords used by these exports. It validates structure, not whether the expectation or assertion is true. Existing optional review fields remain compatible; final verdict validation still requires all applicable semantic assessments, phase and evidence. Empty assessment arrays or challenge explanations cannot authorize final approval.

Choose expectation kind before registering a case. `compatibility` preserves behavior that the original product already passes; `regression` requires a genuine failing original-product witness; `specification` needs a justified failing original or contract-violating mutation. Calling a check a regression test in ordinary prose does not make its schema kind `regression`. Preserve already-correct safeguards as compatibility cases. Registered claims remain obligations until resolved through the existing audited process; do not change labels to fit results.

Malformed challenge/review input reports a path such as `challenge.cases[0].expected` or `review.test_requests[0].expected` and the relevant workflow guide. Exact original bytes, including invalid JSON, are retained under private `responses/<sha256>.json` before parsing. Accepted responses also keep their established `challenges/` or `reviews/` provenance and append-only obligation ledgers. A schema error cannot silently rewrite the response or clear an obligation.

A challenge is a proposed counterexample, not automatically an established product requirement. Before registration, request early semantic grounding review with:

```sh
python3 -B scripts/handoff.py challenge-review --task "$task_json" \
  --evidence-dir "$evidence_dir" --review "$proposal"
```

The read-only packet includes the exact proposal hash, owner scope/criteria, registered case IDs and instructions to judge each expectation against its cited requirement. It requires no product runs and makes no semantic decision automatically. Revise ungrounded unregistered proposals with the independent reviewer before registering the actual proposal via `challenges`. Preserve the originals. Once registered, a case is a binding evidence obligation; relabeling it as proposed, omitting it or producing an optimistic review cannot remove it. Use qualified original-product counterevidence and the existing audited disposition/withdrawal process. Owner acceptance cannot be withdrawn through that process.

## Bootstrap and additive flights

The executable [adoption example](../../examples/existing-project/examples/evidence-bootstrap/README.md) prepares a small new behavior, empty native baseline and explicit report/spec bindings before the first freeze. It records a real failing original-product control and a passing proposed implementation under unchanged test fixtures; it does not invent independent reviews. Installation includes the example under `.flightcheck/examples/evidence-bootstrap/`.

For an existing project, retain a coverage baseline for existing IDs and outcomes; new expected IDs belong to the witness, not a fabricated historical baseline. Keep original product identity separate from a new test overlay and fingerprint both. Use the same tests/fixtures/spec artifact for control and current native runs. Compatibility requires the original product to pass; regression requires it to fail; a specification control may use a documented original product or deliberate mutation that fails the stated contract. No count-only report establishes sensitivity.

Record actual additive behavior acceptance and gate/spec declarations before freezing whenever the scope is already known. A new required gate can be added without weakening the frozen gates; preflight retains the prior contract and leaves the added run pending. A genuine scope change uses the owner's actual instruction and explicit amendment, preserving prior contracts, challenges and obligations. Never relabel behavior as policy or erase native safeguards to bypass bootstrap setup.

The recorder's gate pointer `gate-ID.json` contains the active `check-*` directory name. That directory contains `run.json`, `output.log`, positional retained `artifact-N` files and a fresh invocation-local `reports/` directory. Logical artifact names and SHA-256 digests live in `run.json`; never assume `gate-ID.json` is the receipt or glob an older report. Failed controls and interrupted attempts remain retained. Full layout and replay commands appear in the example.

## Reviewer-requested tests and functional repairs

A read-only reviewer challenges the proposed evidence against boundaries, invalid inputs, alternate callers, and compatibility controls relevant to this project. A blocking evidence request names the material acceptance claim, a concrete failure the current proof would miss, and the smallest check that can resolve it. Provide known affected `dependency_ids` on blocking findings and test requests. Unknown or global effects keep the existing conservative disposition. Routine suggestions stay advisory. Request the check from the controller without running it in the read-only reviewer session. Native review JSON must contain `candidate`, `role` (`CODE` or `EVIDENCE`), `verdict`, `coverage` inspected, `criteria` assessments, `challenge`, `findings`, and `test_requests`. Each criterion assessment is `{"id":"behavior","sufficient":true,"reason":"Why the actual assertions prove this requirement"}`. `challenge` explains independently considered counterexamples and adequacy; it is not a test-count summary. Each finding has `id`, `kind` (`functional`, `process`, or `nit`), `severity`, `reference`, and `impact`. Each request has `id`, `criterion`, `input`, `expected`, and `reason`. Empty arrays explicitly mean zero findings/requests. Keep incomplete reviews pending.

```sh
python3 scripts/handoff.py requests --task "$task_json" --evidence-dir "$evidence_dir" --review "$native_review"
```

Use `requests` for applicable non-final responses, such as early CODE. It records the actual native output and appends obligations to a private ledger. Send the original validated final CODE or EVIDENCE response directly to `verdict` without a preliminary `requests` call. Omitting an earlier obligation from a later review cannot clear it. The controller adds a required gate with verified coverage and `request_checks[request_id]` containing `gate`, `assertion`, and exact `tests`. Execute it through the recorder **after** the request, owned by `controller`. Relabeling an old pass, worker self-certification, or removing the request cannot unblock approval. Return original output to the reviewer; repair in scope and obtain a fresh review of the current candidate. This adds evidence within existing stages, not new workflow stages.

A confirmed functional finding also requires `regressions[finding_id]` with a failing `before` receipt relative to the evidence root, current `after_gate`, a four-outcome coverage `report`, a retained test/fixture manifest `spec`, and identical `tests` identities. The controller reproduces the failure against the finding's original source candidate in a disposable snapshot, then runs the identical test and fixtures against the repair. Retain both artifacts (including failed-run artifacts) with `--isolated-reports`; their spec digests must match, before must fail those tests with nonzero status, and after must pass them under a current controller receipt. Bind the fingerprint to both product and test inputs. When adding tests to the historical snapshot, record product identity and the separate test overlay; never mislabel the instrumented source as the original product. Retain every governing attempt. Process findings and nits do not automatically require a behavioral regression.

If a regression genuinely cannot be automated, use `regressions[finding_id] = {"exception":"owner-exception.json"}` only with an actual current owner decision including `finding`, source, and reason. This forces observations, not plain APPROVE. The final reviewer must explain the remaining risk. There is no automatic exception for inconvenience or a benchmark deadline.

```sh
python3 scripts/handoff.py review --task "$task_json" --evidence-dir "$evidence_dir"
# Launch the separate read-only EVIDENCE reviewer on that validated packet.
python3 scripts/handoff.py verdict --task "$task_json" --evidence-dir "$evidence_dir" --review "$native_review"
```

The final command records the actual verdict and obligations together, checks every criterion's independent assessment, outstanding requests/regressions, current candidate and prerequisites, and severity/verdict consistency. Exit 1 keeps approval pending. Observations additionally require a current owner decision referenced by `observation_approval`, bound to the returned `observations_sha256`. Existing authorized decisions may be recorded; never manufacture acceptance. Metadata validation cannot decide whether an assertion is meaningful: the separate reviewer must judge the actual tests, source, and original evidence and reject incomplete or circular proof. In incremental mode, valid accepted dependency bindings can support unchanged claims; inspect originals for the concrete reopening reasons above.

## Observable cases and independent challenges

For each check-backed behavioral criterion, supply `kind: "behavior"` and a nonempty `cases` matrix. Native-coverage criteria default to behavior. Existing assertion-only checks without native coverage retain policy semantics; explicitly declare behavior for product requirements and configure their native witnesses. Use `kind: "policy"` only for requirements such as whitespace or metadata validation, never to reclassify a product behavior. Independent review must reject misclassification. Every proof attached to a gate with native coverage must name exact `tests`, including policy proofs. Give each behavior case this shape:

```json
{"id":"invalid-input","dimension":"invalid boundary","input":"A caller submits an invalid value","observable":"Public return value and caller state","expected":"An error without changing caller state","expectation":{"kind":"regression","reference":"Owner's invalid-input requirement"},"gate":"behavior","tests":["test_api.ApiTests.test_invalid_input"]}
```

Choose dimensions from the contract: alternate callers, empty and invalid values, equivalent representations, repeated operations, partial failure, and observation while an operation remains open. A check that observes only the completed result cannot prove a requirement about progress during execution. The reviewer judges those assertions, not just their labels or counts.

During Plan, give a separate read-only reviewer only the scope and descriptions from `handoff.py challenge-brief --task "$task_json"`, before the implementer's narrative or proposed test choices. Retain its actual proposal using `handoff.py challenges --task "$task_json" --evidence-dir "$evidence_dir" --review "$proposal"`. The proposal contains `role`, exact `scope_sha256`, `coverage` inspected, and `cases`; each case has the fields above except `gate`/`tests`, plus its `criterion` ID. The controller binds `challenge_checks[case_id] = {"gate":"behavior","tests":["exact.native.identity"]}` and executes the witnesses after the proposal. Discussion alone does not satisfy a challenge.

Proposal originals remain retained. Appending same-scope cases is allowed; omission never removes them and replacing an ID's specification is rejected. A changed scope needs an explicitly prepared new flight retaining the old flight's evidence, rather than rewriting its challenge history. Final native review JSON additionally needs `case_assessments` with `{id, sufficient, reason}` for every acceptance and challenge case. Missing, duplicate, insufficient, or unknown assessments block approval. CODE may assess cases while later controls remain pending; final review requires complete verified evidence.

## Qualifying expected outcomes

Freeze the original product identity as `baseline_candidate` during preflight (defaults to the initial candidate). Later task edits cannot relabel a repaired source as the baseline. Explicitly migrate older contracts using the owner amendment procedure and the actual original product identity; retain the old contract. For each case, supply `case_controls[case_id]`:

```json
{"receipt":"check-original/run.json","candidate":"original-product-identity","source":"baseline","report":"coverage.json","spec":"test-fixture-manifest.json"}
```

Both control and current witness must be actual controller receipts, with the identical retained test/fixture `spec` digest and exact test identities. Fingerprints must bind the actual product and test overlay, runtime, and relevant configuration. Use a disposable original-product snapshot with the same newly added tests when needed; preserve separate product and overlay identities. An assertion or a synthesized outcome report is not a control run.

| Expectation kind | Required control | Current witness |
| --- | --- | --- |
| `regression` | Frozen baseline fails the exact tests with a nonzero exit | Passes those tests |
| `compatibility` | Frozen baseline passes those tests with a zero exit | Passes those tests |
| `specification` | A documented baseline or mutation fails those tests with a nonzero exit | Passes those tests |

Use specification controls to establish sensitivity when no old product embodies the intended feature. Record why the mutation violates the public contract. Do not weaken compatibility expectations to make a failing old implementation count as a valid control. The independent reviewer must reject circular or incorrect expected outcomes even when mechanically valid metadata exists.

## Recovering proof after repairs

```sh
python3 scripts/handoff.py next-action --task "$task_json" --evidence-dir "$evidence_dir" --target code
python3 scripts/handoff.py next-action --task "$task_json" --evidence-dir "$evidence_dir" --target final
```

Run this shared planner after every repair and process restart, before the applicable review. It reads the entire persisted obligation ledger and verifies current receipts. An earlier APPROVE with empty requests never discards earlier obligations. The CODE target requires cheap gates and historical CODE obligations, leaving unrelated later gates pending; the final target includes all required gates, cases, and obligations.

Execute `run` and `reuse` actions through the trusted recorder; `configure_proof` maps a retained obligation to exact checks, `reproduce` refreshes original-product proof with the same current fixtures, `qualify_control` supplies the required control, and `repair_proof` fixes inadequate assertions or identities. `repair` returns a real current failure to implementation. `wait` reconciles the newest active attempt. `repair_evidence` restores damaged provenance without erasing the original attempt. Ask the planner again after each action. `restore_environment` means a declared readiness probe found the environment unavailable. For the final target the plan also returns `review_route` and a finite `remaining_blockers` list. Each blocker names its requirement, actual failure or impact, and closing evidence; non-blocking observations are not added. A current failed check routes to `repair` before any review. After a final REVISE (`task.final_review`), an in-scope repair returns to the same final reviewer session unless `task.repair_assessment` records that the standard early-CODE criteria apply, which routes to CODE with that reason. Until the assessment is recorded, the route is `assess_early_code`. Both reviews are not repeated merely because the source changed. Before launching expensive qualification again, apply the [readiness and triage instructions](#before-expensive-qualification) within the current repair decision.

Use the planner to renew affected proof and carry forward verified unaffected proof at the existing gate granularity. Preserve required coverage, original outcomes, frozen fingerprints, current-candidate binding, and saved-flight semantics. When eligible to return to the same final reviewer, send the current full diff, repair delta, changed claims, and open obligations. Ask reviewers to name affected dependency IDs where they can substantiate the links. Leave unknown links unresolved so reuse depends on established bindings. Preserve independent final judgment and separate early CODE when the existing material-risk criteria apply.

These states guide recovery within the existing nine stages; they do not relax review guards or define new stages. The adapter owns execution and continuation; planner output alone does not run checks or guarantee that a controller will resume them.

## Audited claim withdrawals

A false expectation needs a refutation, not a fabricated failing test or silently deleted request. Add `withdrawal_proposals["functional-finding:ID"]` (or `test-request:ID` / `challenge-case:ID`) containing the original review or plan's `original_sha256`, current brief's `scope_sha256`, concrete `assertion` and documentary `reference`, plus `receipt`, `report`, `spec`, and exact `tests`. Counterevidence must be an actual passing controller run on the claim's original product, executed after the claim. An independent challenge uses the frozen original baseline. Owner acceptance cases cannot be withdrawn through this mechanism.

`handoff.py disposition-review` creates a bounded review packet once cheap checks and counterevidence are qualified. The independent reviewer returns `phase: "disposition"` and explicit `withdrawals: [{"kind":"functional-finding","id":"ID","proposal_sha256":"exact-proposal-hash","reason":"Why the original claim is false"}]`; record that actual output with `requests`. Each related request must be acknowledged separately. Omission or a later APPROVE cannot withdraw anything. A bounded disposition approval never replaces full final review.

The ledger preserves original specifications, raw reviewer output, counterevidence, and acknowledgment. Replaying an identical acknowledgment is idempotent. A changed refutation needs a new acknowledgment with `supersedes` equal to the canonical SHA-256 of the previous withdrawal record; history retains that record. Damaged or wrong-source evidence reopens the blocker. Repairs, withdrawals, and genuine owner exceptions remain distinguishable.
