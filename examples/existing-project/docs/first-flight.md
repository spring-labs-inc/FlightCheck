# A small first FlightCheck flight

Use an existing Python behavioral witness first. This full-protocol rehearsal intentionally uses all three review settings enabled. For ordinary new adopter flights, follow the captured [review policy](../../../workflow/docs/development-workflow.md#review-policy), whose defaults enable CODE only. Expect to choose setup and delivery, run preflight, obtain an independent Plan challenge, run the native check, inspect its control/spec bindings, and obtain real review. The goal is to preserve an existing contract, not to manufacture a green review or solve a large feature at the same time.

Fresh flights follow Plan → UI Approval → Implement → Cheap Tests → Code Review → Authoritative Gates → Evidence Review → Final Verdict → PR & Merge. Make a lightweight interactive prototype and check its loading/interactions during Plan, then approve UI before full implementation. Non-UI work records explicit Not applicable; valid reuse and scoped owner waiver stay distinct. Keep historical flights on their captured order and renew approval only for affected material UI departures.

## Choose the environment

Use the project's selected interpreter and dependency/lock files. The reference reporter is tested with Python 3.13 and pytest 9.2.0 and accepts pytest 9.2.x. Re-run its supplied tests when choosing another patch; qualify other versions before widening the adapter. The other shared helpers use Python's standard library on POSIX. Pin optional pytest with the supplied `requirements.dev.txt`; installing FlightCheck does not install dependencies or change global client settings.

Decide the actual default branch, nit tracker, evidence location and delivery permission. Commands below use POSIX `sh` syntax, quoted paths and argument arrays; they are not PowerShell examples. Keep evidence, reports and disposable environments outside the checkout.

For a real adopter, use the [complete setup guide](https://github.com/spring-labs-inc/FlightCheck/blob/main/setup/README.md) first. The disposable helper flight below can also run from source in a fresh controller session explicitly pointed at the shared flightcheck skill and read-only reviewer roles. It does not qualify native Claude/Codex client behavior by itself. Installed projects have this guide and example under `.flightcheck/`.

## Prepare one existing witness

From the FlightCheck checkout, choose unused disposable paths and your actual Python:

```sh
python3 -B examples/existing-project/examples/first-flight/prepare.py \
  --project /tmp/flightcheck-first --evidence /tmp/flightcheck-first-evidence \
  --python /absolute/path/to/python --default-branch main \
  --nit-tracker 'Private adoption notes'
```

From an installed project, use `.flightcheck/examples/first-flight/prepare.py`. The command prepares a small Git project, runs the existing native `test_existing.py::test_normalization` witness and captures its actual passing baseline/control. It emits a private task with coverage, spec and phase artifacts, exact native identities and explicit runtime/input configuration. It never creates a reviewer response. The original product archive, Git identity and input manifest remain private with the evidence.

Start a fresh session in the printed project. Select flightcheck for its bounded scope and local-only delivery. Follow the shared status instructions to start its browser card. Use the printed interpreter and shared scripts path for every command. Preflight the printed private task, then obtain an actual independent scope-only proposal with `challenge-brief`. Use `challenge-review` for early grounding discussion; register the actual proposal using `challenges` and bind each grounded case to a witness that really asserts it. Add missing assertions and rerun original/current controls under the same updated test overlay when necessary.

Use the shared [check admission and lifetimes policy](../../../workflow/docs/development-workflow.md#check-admission-and-lifetimes) when selecting a witness. Prefer the supplied existing native test if it proves the behavior. Add only a distinct enduring regression. For a one-off validation, the same recorded gate may invoke a private script by absolute path with the script, fixtures and runtime bound by the gate fingerprint. Retain the original outcomes and all required proof under the captured settings.

After completing Plan and its independent challenge, set the prepared non-UI task's `plan.complete` to `true`; its explicit Not applicable reason preserves all nine stages. For a UI flight, use the prototype/approval fields in the shared workflow before the implementation brief.

Use the task's exact `request.command`, `fingerprint_command`, scope and artifact list with `capture_check.py`. The supplied `pytest_report.py` and `fingerprint.py` are the glue: no custom output parser is needed. Use `--refresh` for a witness that must occur after the actual Plan proposal. Then use `checks`, `next-action` and `review` to expose remaining work. A native pass cannot substitute for independent challenges, qualified controls or real review.

CODE, when applicable, precedes the remaining authoritative checks and the separate EVIDENCE review. Each reviewer uses an enforced read-only session with hooks disabled and required source/evidence readable. Return raw JSON as the complete native final message: no fences, prose or model-authored abridgment. The controller retains the client's original final-message export with `capture_review.py --input PATH --evidence-dir EVIDENCE --kind review --validate`, then passes its returned capture path directly to `handoff.py verdict` for final EVIDENCE. Use `handoff.py requests` only for applicable non-final responses. Structural validation is not approval. Preserve the native session/transcript alongside that exact message. A mock JSON plumbing rehearsal must be labeled synthetic and can never serve as the real final review.

## Full evidence review protocol

With the merged source containing this change, the first preflight of a genuinely new flight freezes `review_protocol: "incremental-v1"` in the private `acceptance-contract.json`. Do not add an opt-in field: new CODE/final packets automatically include a compact `incremental_evidence` view with the current full/repair diff, changed proof, unresolved obligations and acceptance-to-dependency bindings. Removing mutable `task.incremental` cannot downgrade the frozen protocol. Existing markerless contracts retain legacy behavior and compatibility with explicit incremental configuration; legacy proof without accepted bindings is not invented or reconstructed.

Build the applicable packet to obtain its access manifest. The adapter must actually probe the exact required paths through that reviewer's enforced read-only session, including write rejection, and retain `reviewer-access.json` in the private evidence root. Rebuild the packet afterward; it remains pending until this report verifies current access and target bytes. Controller filesystem reads do not establish reviewer access. The report binds `manifest_sha256` and `session`, `boundary: {"read_only":true,"write_rejected":true}`, and `files` entries with `path`, `sha256` and `readable:true`. CODE needs current cheap-stage evidence and historical CODE obligations; unrelated later gates stay pending.

Return the packet's `decision_basis_sha256` in native review JSON and `phase: "code"` for CODE (`phase: "final"` or omitted for final EVIDENCE). A successful default-protocol `verdict` retains its complete validated output in `task.review_validation`. Later packets derive accepted proof automatically and check its effective dependencies and native review provenance. Assess every final criterion and acceptance/challenge case while reusing valid unchanged proof. Reopen it for a concrete reason, changed dependency, contradiction or plausible specific counterexample; inspect current changes skeptically without routinely reinspecting the whole historical archive. A covered inaccessible duplicate is not automatically missing proof when necessary decision evidence remains accessible.

A later non-approving final EVIDENCE decision without a replacement checkpoint records `task.review_superseded`. It retires older reuse in that task, including an older successful validation or claim checkpoint, and reopens those claims for independent assessment. The retained `review_sha256`, verdict and reason identify the newer decision; `checkpoint_native_review` and `validation_native_review` retain earlier native-review references as provenance, not approval. These native-review references preserve provenance; `review_superseded` does not store an earlier checkpoint or its decision basis. An existing `review_validation` keeps its own basis, but cannot supply reuse while superseded. A subsequent valid checkpoint or complete approval clears `review_superseded` and supplies the new reuse basis. This concerns the current task's superseded reuse; it does not revoke accepted implementation or unaffected evidence from a separate completed flight.

Optional `task.incremental` fields supply advanced report paths, explicit accepted-validation references, navigation and bounded source/assertion/dependency `required_evidence`; they do not activate this default. Declared necessary evidence remains access-checked and digest-bound even for accepted claims. Navigation changes preserve applicability only with the same candidate, decision content and verified target bytes plus fresh access validation. Candidate, diff, evidence, claim or obligation changes invalidate the prior basis or current verdict as applicable. Failed current checks go directly to existing repair recovery; refresh affected proof at existing gate granularity without narrowing fingerprints, preserving unrelated valid proof and every outstanding obligation. Keep conditional early CODE and one separate final skeptical code-and-evidence review, with no outer review cycle. See the [bounded review contract](../../../workflow/docs/development-workflow.md#bounded-incremental-evidence-review) for field details.

Fresh flights using this merged source, later reviewed source installs or development builds receive these defaults. Existing copied projects and the published 0.1.0 wheel, sdist and Homebrew installed source do not change. This source change performs no automatic update, backport, release or installation.

## Reporter and fingerprint boundaries

`pytest_report.py --spec TEST_OR_FIXTURE --spec HELPER -- PYTEST_ARGS` writes `coverage.json`, `spec.json` and `phases.json` inside the recorder's `FLIGHTCHECK_REPORT_DIR`. Coverage uses unique actual collected parent node IDs; parametrized IDs stay intact. Setup, call, teardown and supported native pytest/unittest subtest failures cannot be overwritten by a later pass. Subtests stay attached to their real parent ID; their context/events live in phases rather than invented child IDs. A skipped subtest does not turn an otherwise passing parent into a skipped test. See pytest's [report hook](https://docs.pytest.org/en/stable/reference/reference.html#pytest.hookspec.pytest_runtest_logreport) and [subtest behavior](https://docs.pytest.org/en/stable/how-to/subtests.html).

Support is serial, single-attempt pytest 9.2.x. Distributed workers and rerun aggregation are not qualified. Unexecuted/incomplete identities are omitted from passing coverage and recorded in phases; a native zero exit with incomplete phases or a changed spec becomes a nonzero adapter result. Native exit status remains separately recorded. Include all three artifacts in the request before freezing and declare `coverage.spec` explicitly.

`fingerprint.py gate --config PATH` binds explicit `root`, `inputs`, absolute `python`, selected distribution `dependencies`, and relevant `environment` names. Required files/trees are read regardless of Git ignores; linked inputs bind link identity and resolved target content. Missing inputs, broken/cyclic links and missing dependencies fail. Dependency versions and installed file bytes are bound; editable/external source trees and lock files still belong in `inputs` when used. Environment values are represented by digests. Keep the resulting manifest private.

`fingerprint.py candidate --root PROJECT` matches the bundled controller's Git identity, including local untracked tool files. It is a candidate label, not proof of gate equivalence. Always pair it with the configured gate fingerprint. The optional `candidate --config PATH` also binds that gate's required ignored/linked/runtime context; use that extended identity only with a project adapter/status publisher configured to use the same identity. Do not mix it with the bundled Git-candidate controller path.

Portable runtime contracts are shipped under `.flightcheck/tests`. Run them without upstream documentation or path edits:

```sh
FLIGHTCHECK_SCRIPTS_ROOT="$PWD/.flightcheck/scripts" \
  /absolute/path/to/python -B -m unittest discover -s .flightcheck/tests -v
```

## Refresh and provenance

Create local tools and finish mutating lint/format/hooks before freezing or reviewing. Git candidate identity includes nonignored local tool files; keep generated evidence outside the repository. Required ignored fixtures and linked inputs must still appear in the gate manifest. A Git ignore rule is not evidence of irrelevance.

After a change, recompute the chosen identity and use `handoff.py refresh --task EVIDENCE/task.json --evidence-dir EVIDENCE --candidate ID`. Refresh changes only `candidate`, leaving `saved_candidate`, original baseline, acceptance, expected outcomes, gates, native witness identities and retained obligations untouched. Run `resume` and `next-action` afterward; old verdicts or receipts do not become current merely because refresh succeeded. It refuses an already changed frozen contract. Genuine scope changes use the existing explicit owner-amendment process. If setup adds files after the original baseline, preflight the original valid task then refresh to the observed current identity; retain the original baseline identity and run the current witness after Plan.

For test-only/additive work, keep genuine behavioral criteria. Declare native coverage and a distinct retained test/fixture spec before freezing. If fixtures change, rerun original-product controls and current witnesses under the identical new overlay; preserve the original product definition and failed/interrupted attempts. See the [bootstrap/new-behavior recipe](../examples/evidence-bootstrap/README.md) and [workflow safeguards](../../../workflow/docs/development-workflow.md#bootstrap-and-additive-flights).

The gate pointer names a `check-*` directory. Its receipt binds actual output, input fingerprints and logical artifact digests; never glob a historical report. Spec manifests bind the tests/runner/required fixtures, while the gate fingerprint separately binds the product and runtime. Exclude vendored `.flightcheck/` and copied upstream resources from project linter/autofix paths. Check untracked source whitespace as well as `git diff --check`; formatting only tracked diffs misses new files. Run mutating hooks before the final candidate freeze and renew evidence/review after any correction.

Use your own repository's contribution/delivery policy. FlightCheck's [contribution policy](https://github.com/spring-labs-inc/FlightCheck/blob/main/CONTRIBUTING.md) and [licensing guidance](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/licensing.md) remain unchanged. Completing this helper flight neither opens outside code intake nor grants additional licensing rights.
