# FlightCheck benchmark

The benchmark answers two questions. Can FlightCheck run and retain evidence from different project-native toolchains? How do two independent Codex attempts on the same task compare when one uses the selected FlightCheck workflow?

## CLI and skill quickstart

The `flightcheck benchmark` CLI and `flightcheck-benchmark` skill are available starting in FlightCheck 0.2.1.

Run `flightcheck benchmark smoke --run-dir /absolute/private/smoke` or invoke
`$flightcheck-benchmark` in Codex and `/flightcheck-benchmark` in Claude. The
provider-free smoke uses a synthetic transport with the same client adapters,
runner, native Git checkout, check recorder, grader, and report path as a real
run. Inspect the printed report path, or generate it again with
`flightcheck benchmark report --run-dir /absolute/private/smoke`.
`status` reads the retained state, and `resume` opens or continues its saved
plan. Keep benchmark progress card-free. Use the benchmark CLI and generated
reports throughout planning, smoke, execution, and resumption.
From a FlightCheck source checkout, use
`PYTHONPATH=src python3 -B -m flightcheck_cli benchmark` in place of the installed
prefix.

Use a fresh owner-only directory for each plan. In both the CLI and skill, freeze
selections with `flightcheck benchmark plan --run-dir DIR --selections FILE`.
Without a selections file, this previews the four source pins, four harnesses,
and 16 scheduled attempts. Fixtures with missing local inputs appear in
readiness. Three repetitions schedule 48 attempts. For a single provider effect,
select both its FlightCheck and ordinary harnesses. The harness IDs are
`codex-flightcheck`, `codex-ordinary`, `claude-flightcheck`, and
`claude-ordinary`. Supply an array of IDs or objects with `id`, `model`, and
`effort`. Model choices use names shown by the native client. Try
`flightcheck benchmark models codex` or `models claude`; use the client picker
when account model metadata is unavailable. High is the default effort.
New plans freeze worker, workflow reviewer, and post-flight auditor identities
separately. Both FlightCheck arms use a Codex reviewer. Every arm uses a Codex
auditor, including the Ordinary arms. All reviews and audits use the selected
Codex worker settings when the plan includes a Codex worker. Claude-only
plans use GPT 6.2 Sol at High effort for these roles.

For the built-in profile, provide a `fixtures` object keyed by the published fixture
IDs. Each local binding supplies `checkout` (the path to the exact local Git
source), a symptom-only `brief`, `allowed_paths`, `checks` (argument arrays),
`grader` (an argument array for the common private evaluator), and a known-correct
Git `reference`. The built-in revision and archive identity come from the published
pins. Explicit external input files can be listed in `input_files` for fingerprinting.
Stage toolchains and native dependencies independently before measurement.

For **manual recent-issue replay**, prepare a private JSON manifest containing
the same fixture fields plus `id`, `repository`, and the full pre-fix `revision`.
In selections, use `{"profile":"replay","manifest":"/absolute/private/replay.json"}`.
The runner restores that pre-fix Git object independently for each arm. Give the
worker only the shared brief and allowed source; hold the landed solution,
known-correct reference, grader source, and solution-revealing discussion
outside the worker's inputs. Calibrate the grader against the baseline and the
known-correct reference. The private grader exits 0 for acceptance and 1 only
for a determinate acceptance failure. Other statuses mean the grade is unavailable.

A live authorization names the exact plan digest. For bounded qualification,
use the `qualification` profile with either `qualification_fixture` or an owner-only replay-shaped `manifest`, all four
harnesses, and one repetition. Subsequent measured runs require separate
approval and `--qualification DIR` pointing to a completed matching block.
Use `--workflow-source PATH` for a different clean checkout of the pinned
FlightCheck workflow. The billing label defaults to `user-managed`. The
owner controls the accounts and any spending settings.

The supervising Codex chat starts the approved runner and uses
`flightcheck benchmark agent-status --run-dir DIR` to retrieve each Codex role
request. It claims a pending request with
`agent-claim --run-dir DIR --request-id ID`, then dispatches the supplied
message with the native `spawn_agent` tool using the specified model and
effort and `fork_turns: "none"`. Start a new subagent for each fresh role.
Continue an existing subagent only when the request identifies its verified
continuation. Check the request deadline before dispatch. The controller
submits the original role result through `agent-reply --run-dir DIR --reply FILE`.
The private reply records `request_id`, `prompt_sha256`, the native
`agent_id`, launched `model` and `effort`, `started_at` as Unix seconds,
and the original JSON response as a string in `result`. For a confirmed
native quota stop, supply `quota` with the original notifications in an
`events` array in place of `result`. The array needs a `turn/completed`
notification for the same agent session with a failed turn and Codex's
`usageLimitExceeded` or `rateLimitExceeded` error code. Preserve any related
usage and quota events. If the native tool exposes only a warning, a generic
error, or prose, use the existing claim reconciliation path when needed.
If the runner rejects a worker submission during validation, continue with the
same verified worker when it requests a corrected submission. The rejected
submission and validation reason stay in the attempt record. The retry uses
the original slot, candidate, and remaining time.
Keep controller evidence outside the worker checkout. Save the native agent ID
as soon as the tool returns it. Interrupt any still-running child by the request
deadline. A timed-out or orphaned claim blocks later slots. After observing
the native agent stop, use `agent-reconcile --run-dir DIR --reply FILE` with its
`request_id`, `agent_id`, and `disposition` of `interrupted` or `terminal`.
When the supervisor observed that no agent was dispatched, submit
`disposition: "not-dispatched"` with the observed reason and omit the agent ID.
The expired attempt stays in the record. The live qualification checks the
actual supervising chat's native role settings and isolation boundary.

Claude workers launch a named native Claude Code agent with `--agents`
and `--agent`. The FlightCheck worker and workflow reviewer receive the
pinned instructions. The neutral Codex audit receives the final candidate
without the workflow instructions.
Each named agent includes Claude Code's built-in `StructuredOutput` tool so
the native role schema can reach the model. The top-level tool list stays at
`Read`, `Glob`, and `Grep`. Each Claude operation requires a validated
`structured_output.reply`. Plain display text is outside the response
contract. A schema failure retains its role, operation, reason, and private
native response receipt. Valid quota stops and authorized tool requests
retain their existing continuation path.
Ordinary arms use the worker's submission and the shared native checks.
Both workflows use the common grader and start each neutral audit in a fresh
session. The successor gate requires all four terminal slots and their original
role, native-check, grade, audit, and dispatch evidence. Reading older runs
preserves the reviewer and auditor that actually ran.

The default measured attempt ceiling is 150 active minutes, excluding observed
provider quota waits. The default campaign ceiling is eight elapsed hours and
includes quota waits and post-flight audits. An audit uses the remaining
campaign time. If the campaign deadline prevents completion of the audit, the
report retains the measured result and accounts for the unavailable audit.

The frozen schedule fixes arm order. The time check uses the actual remaining
campaign time for the next slot. An explicit reservation in
`limits.quota_points_per_attempt` checks observable quota across the remaining
matched block. It reserves capacity for each participating provider once per
remaining attempt, including Codex review and audit in Claude worker arms.
If campaign time runs short, keep the dispatched results and show the
undispatched slots. Qualification still requires the complete four-arm block.

A confirmed quota rejection from a worker, reviewer, or auditor pauses the
entire run and immediately publishes partial HTML and JSON in its private run
directory. Notify the owner which harness, feature and role paused. Include
whether the candidate was submitted or graded and the provider reset time
when available. A completed grade stays in the report when the audit pauses.
Opening the report, restarting the controller, and reaching the reset time
leave dispatch paused. Use `flightcheck benchmark resume` only after the
owner explicitly authorizes it. The runner rechecks availability, resumes the
saved operation with the same candidate, session and prior tool results, and
retains the checkpoint if quota still prevents progress. Missing quota
telemetry remains unknown.
Only attributable account usage is eligible for a per-attempt quota delta.

The report distinguishes reaching the measured endpoint from correctness
evidence. A completed attempt can have missed defects. When grading or audit
evidence is unavailable, the report records the gap explicitly. Paired endpoint
times use only pairs where both arms reached the frozen endpoint. Arm wall
totals include all started attempts, and the independent post-flight review has
separate time and usage. Inspect missed defects alongside speed. Native counter
gaps are explicit.
Quota movements belong to a single observed plan window, and API-equivalent
estimates require attributable classified tokens and published rates. Keep the
rendered report and JSON private until separately approved for publication.

## Latest benchmark results

[24-attempt paired benchmark: FlightCheck and ordinary Codex](benchmark-paired-20261111.md) — four pins, three repetitions per condition, with timings, repair iterations, retained incomplete outcomes, and defects found after final approval.

## Historical benchmark results

[Historical benchmark results](benchmark-history.md)

## Targets

Use the [source pins](benchmark-pins.json) to restore independent copies of Django, ripgrep, fmt, and jsoup. Keep the same source commit and toolchain within a pair. Record the source archive digest, dependency identities, compiler or interpreter versions, host architecture, and declared test identities before an attempt. Warm dependency caches from equivalent verified seeds and give each attempt its own build directory, temporary files, and evidence store.

Restore Django and ripgrep from their verified Git bundles. Restore fmt and jsoup from an isolated source store at the exact commit and verify the archived source contents. The tar archives provide content verification. Retain the Git source identity separately. Restore each worker checkout from the baseline source independently.

Keep the source archives, private evaluator, reference implementation, native outputs, and review records in approved private storage outside the worker checkouts and tracked source. Workers receive a symptom-only task brief, allowed edit scope, required native checks, and the published evaluation criteria. The controller keeps the evaluator implementation and reference separate. A public historical task can still be familiar to a model. Record this limitation alongside the results.

## Preflight and calibration

Restore the exact pin to a clean checkout. Verify that the target can accept the example project instructions, skill, and reviewer definitions without replacing native project policy. Run the frozen native check scope and retain its original output and run packet. Record any compiler, dependency, sandbox, or harness failure separately from a candidate failure.

Run one private evaluator against both the baseline and a known-correct reference. The baseline must exhibit the scoped defect and the reference must satisfy the same evaluator. Record both outputs, any unchanged control cases, and the native suite's expected skips or failures. A passing native suite alone may leave the target defect uncovered.

The native preflight commands below assume the pinned tools are available, the target checkout is the working directory, and each run has its own temporary and build directories. Set `fmt_build` and `maven_cache` to the per-run build directory and seeded Maven cache. Use the pinned Python environment and run the Django command with the checkout root on `PYTHONPATH`. For ripgrep, set the per-run Cargo home and target directory, configure its verified vendor source, and place `TMPDIR` outside the Git tree.

```sh
python -B tests/runtests.py --settings=test_sqlite --parallel=1 --verbosity=2 --noinput \
  composite_pk foreign_object lookup queries expressions custom_lookups many_to_one

cargo fmt --all --check
cargo test --frozen -p grep-searcher
cargo test --frozen --features pcre2 --test integration

cmake -S . -B "$fmt_build" -DFMT_TEST=ON -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=clang++
cmake --build "$fmt_build" --parallel 3 --target args-test format-test std-test
ctest --test-dir "$fmt_build" -R '^(args|format|std)-test$' --output-on-failure

mvn -o -B -ntp "-Dmaven.repo.local=$maven_cache" -Dtest=ElementTest,SelectorTest test
```

## Paired comparison

Freeze one common task brief, two condition briefs, a common external reviewer brief, and a result record before launch. Use the [record templates](benchmark-records.md) to identify the exact source, target checks and coverage, evaluator digest, effective Codex model and effort, tools and permissions, configuration identity, cache state, assistance policy, execution order, and local endpoint. Capture actual values during the run and retain any deviation from the plan.

| Condition | Workflow |
| --- | --- |
| FlightCheck selected | Run the task with the FlightCheck repository-local configuration and explicitly select the workflow. Count its checks, reviews, repair and waits as part of the condition. |
| Ordinary Codex | Give Codex the same task and acceptance information with ordinary project instructions. Verify that no FlightCheck workflow instructions or skill are effective in this checkout. |

Keep the base, task, acceptance bar, model, effort, permissions, native tools, and cache starting state equivalent. Start fresh independent sessions and prevent cross-arm evidence access. Give both candidates the same external evaluator and independent review standard. Freeze the assistance policy and apply it equally. Use independent private run packets and verify digests against original tool output. Project-native checks can use an equivalent recorder where available.

The shared endpoint is a named candidate that passes the frozen native checks and external evaluator and meets the common independent review standard. End locally before publishing a branch or opening a PR. Verify that the actual result covers every required baseline test identity and any added acceptance tests. Report excluded or unavailable coverage and any material edit to an existing assertion.

## Record results

Measure elapsed time from task start to the shared endpoint. Keep setup separate and record review, repair, reruns, and waiting intervals. Record active time and native usage when observable, with the sources and missing intervals. Keep controller and reviewer usage separate. Report each arm's endpoint status and actual candidate, check and review outcomes, and deviations. Include blocked, interrupted, and incomplete arms with their reasons. Compare elapsed time only for arms that reached the common endpoint.

One pair is a case study. Use repeated pairs with alternating order and equivalent cache preparation before drawing a general performance conclusion. See the [paired pilot plan](benchmark-pilot.md).

## Rehearse a handoff with synthetic data

Run the handoff integration tests from the FlightCheck checkout on a POSIX host with Python 3.

```sh
python3 -B -m unittest discover -s tests -p 'test_handoff.py'
```

The tests create temporary checkouts and private evidence directories. They exercise fresh receipts, reuse, blocked review packets, and frozen coverage baselines using the standard library. For your own project, follow the [task JSON and evidence setup](../workflow/docs/development-workflow.md#resume-summary-and-final-packet).

## Versioned scoring and closeout reports

Use `flightcheck benchmark report --run-dir ORIGINAL --output-dir DERIVATIVE` to render scoring rule `flightcheck.benchmark-scoring/3` in a separate private directory. The export binds the original plan and report hashes. Add `--grade-submissions` after the block closes to reconstruct the retained submissions and replay the frozen grader without disclosing grades to benchmark roles. The original frozen grades remain authoritative. Regrading uses the check recorder and helpers from the frozen workflow revision. If the revision is missing from the local Git repository, supply a clean checkout of that revision with `--workflow-source PATH`. `--annotations FILE` takes owner-verified candidate-bound case evidence. Audit text stays attributed to its audit receipt and never changes grades or defect counts. A verified catch requires a candidate-bound review finding that identifies the failed check and a verified passing receipt after repair.

The report opens on the latest run when you include other versioned exports
with repeatable `--include-report JSON`. Run selection keeps every cohort's
results independent. For the retained November paired archive, pass its archive
directory via `--run-dir` and its paired results via `--historical-results JSON`.
The renderer reads archived evidence and writes to a separate private output.

Choose a harness to see its features and expand an attempt to see the actual
role identities, reviewer decision, checks, and receipts. Independent grade
alone supplies the summary verdict. The report footnotes define worker
iterations, elapsed time and observable token totals. Follow-up tests and audit
observations remain unscored. A matched Ordinary finding requires evidence that
its final candidate failed the same check.

Quality counters distinguish graded passes, failed submissions, and ungraded attempts. A failure after approval requires the reviewer to have approved that exact candidate. Pass rates use graded submissions. Active endpoint timing compares only pairs that both reached the endpoint. Audit and quota waits are accounted for separately.

Use a small pinned fixture for runner qualification. Before proposing a measured fixture, review its frozen brief against the exact behavior being measured. Run `flightcheck benchmark verify-fixture --run-dir PLAN_DIR --fixture FIXTURE --partial-patch PATCH --output-dir EVIDENCE` offline. Keep the reference's public and private passes and the known partial patch's private failure with the plan. For fmt wrapper parity, use a retained candidate that still converts owning insertions differently from direct formatting. Keep the original grader, qualification receipts, and scores in private storage.

## Versioned qualification after escaped defects

The public [fmt wrapper-copy case](../benchmarks/fmt-wrapper-copy-public.cc) checks positional and named dynamic arguments against direct formatting before and after mutation. Compile it with C++20, `-DFMT_HEADER_ONLY`, and the pinned checkout’s `include` directory, then run the resulting binary. Use it for candidate-correctness regression checks.

The original twelve authoritative attempts, timings, first verdicts, private evaluator, and endpoint decisions are immutable. Post-hoc defects belong in a separately versioned qualification record; they do not retroactively turn a measured APPROVE into a rejection or restart an incomplete attempt. No new measured cohort is implied by maintenance work.

The public [known-case suite](../benchmarks/regressions.py) covers the escaped Django projection/caller-isolation cases and ripgrep binary-file behavior, plus streaming, BOM/buffer-boundary, regular-stdin, and positive compatibility controls. These tests qualify future references and belong in future visible acceptance gates before approval. They are deliberately separate from FlightCheck's project-independent handoff helpers. A private evaluator must still assess the frozen candidate after the workflow's first final verdict, without feeding repairs, and retain unseen cases to limit benchmark overfitting.

```sh
# Use the pinned interpreter and an exact restored source checkout.
python -B benchmarks/regressions.py django --source "$django_checkout" --output "$qualification_reports"
python -B benchmarks/regressions.py ripgrep --binary "$built_rg" --output "$qualification_reports"
```

For a recorded gate, point `--output` at `FLIGHTCHECK_REPORT_DIR` and retain `coverage.json` and `result.json` with `--isolated-reports`. Do not reuse checkout XML, a historical glob, or an earlier candidate's report. The controller owns qualification; workers cannot change its frozen suite, expected outcomes, baseline identities, or private references. Include suite, fixture, native producer, toolchain, environment and product identity in fingerprints. Never use a required fixture's absence as a skip or an empty passing report.

Before launching another cohort, restore clean exact pins and version the task, checks, evaluator and references together. Test the baseline, old reference, corrected reference, and known escaped candidates against the same new suite. The baseline must reproduce the target symptom while unchanged controls pass. An old reference failing expanded cases is a calibration gap to correct, not an acceptable new reference. Verify corrected references against both the original private evaluator and the full frozen native scope with every baseline identity/outcome preserved. Retain reference patches and new files privately alongside original native outputs and before/after identities. Distinguish pre-existing baseline defects from newly introduced regressions. Publish a qualification summary with hashes and evidence references, without exposing the private evaluator or reference implementation.

The [version 2 qualification record](../benchmarks/qualification-v2.md) records this maintenance pass. It is not a rerun of the twelve attempts or a paired performance comparison. Before any future trial, also probe the actual worker and reviewer boundaries, readable original evidence, isolated report production, check ownership and final handoff. Read-only reviewers request counterexamples; the controller executes them and retains before-failure/after-pass proof for confirmed repairs. Harness failures are recorded separately from product defects and must not be described as an APPROVE or silently repaired inside measured source.

For qualification reuse, the fingerprint must read the external inputs, not just an inventory filename or its declared hashes. The optional [benchmark fingerprint helper](../benchmarks/fingerprint.py) reads a controller-owned manifest with explicit `files` and `trees` lists. Each tree has `path` and optional generated component names in `exclude`. Include restored product source/tests, built binaries, native baselines, helper/evaluator code, original records and retained evidence. Include runtime/dependency identities in the surrounding project probe. File links bind both link identity and target content; missing inputs or linked directories fail closed. A changed, added or removed input invalidates reuse. Keep the manifest and helper protected from the worker; validate expected archive digests again in the fresh qualification command.

```sh
python -B benchmarks/fingerprint.py /private/controller/qualification-inputs.json
```

## Evidence-inspection track

The separate [version 1 evidence-inspection track](evidence-inspection.md) supplies deterministic synthetic calibration, sealed private-view import, actual pinned pre-106 versus merged #106 helper preparation, bounded reads and quality/accounting reports. Its provider-free smoke verifies machinery, not reviewer behavior. A finite measured-cohort proposal keeps unavailable private bindings unresolved and requires an actual private freeze plus later owner approval; no model cohort or retrospective archive requalification is implied. Existing source-repair results and qualification records remain unchanged.
