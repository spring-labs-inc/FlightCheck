# Contributing to FlightCheck

Outside code contributions are currently deferred while the project establishes contribution terms suitable for FSL-1.1-MIT, its future MIT license, and any additional commercial licensing.

Bug reports, feature requests, and questions are welcome in [GitHub issues](https://github.com/spring-labs-inc/FlightCheck/issues). Describe the problem, expected behavior, reproduction steps, and relevant environment. Please keep reports free of credentials and private or customer information.

Please wait to submit outside code contributions, patches, diffs, or replacement implementations, including code offered through issues or email. Pull request creation is restricted to repository collaborators so maintainers can continue their normal PR workflow.

Collaborator access is a repository permission, not a transfer of copyright or an additional contribution license. Maintainers must have the necessary rights for material they include. Before accepting collaborator contributions, confirm the necessary rights, including a separate agreement when broader commercial licensing rights are needed. Collaborators may retain copyright while granting those rights. Before opening outside code intake, the project will establish and publish its contribution terms.

For licensing questions and commercial inquiries, contact [jeff@springfinance.io](mailto:jeff@springfinance.io). See the [licensing and adoption guide](docs/licensing.md). Subscriptions remain deferred.

Fresh flights follow Plan → UI Approval → Implement → Cheap Tests → Code Review → Authoritative Gates → Evidence Review → Final Verdict → PR & Merge. Make a lightweight interactive prototype and check its loading/interactions during Plan, then approve UI before full implementation. Non-UI work records explicit Not applicable; valid reuse and scoped owner waiver stay distinct. Keep historical flights on their captured order and renew approval only for affected material UI departures.

## Local non-editable installation

Use a clean contributor checkout and a fresh Python 3.11+ build environment with the pinned development tools. The importable package uses a `src/` layout and generated provenance resources. Editable installation (`pip install -e .`) is unsupported because the custom backend does not implement the PEP 660 editable build hooks. See the [maintainer backend and source identity decision](docs/maintainers/releasing.md#backend-and-source-identity).

These commands build the direct wheel and sdist locally, then build a separate wheel from the unpacked sdist. Run them from the contributor checkout in a dedicated shell, choosing an existing Python 3.11+ executable and a private writable scratch location outside the source. The example uses `python3.13` and `/tmp`. No publication is involved.

```sh
set -eu
umask 077
source_dir=$(git rev-parse --show-toplevel)
scratch=$(mktemp -d /tmp/flightcheck-build.XXXXXX)
build_python=$(command -v python3.13)
unset PYTHONPATH PYTHONHOME VIRTUAL_ENV
cd "$source_dir"
"$build_python" -m venv "$scratch/build-tools"
"$scratch/build-tools/bin/python" -m pip install -r requirements.dev.txt
version=$("$scratch/build-tools/bin/python" -B -c 'import tomllib; from pathlib import Path; print(tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"])')
"$scratch/build-tools/bin/python" -B -m build --no-isolation --wheel --sdist --outdir "$scratch/dist"
mkdir "$scratch/unpacked"
cd "$scratch"
tar -xf "$scratch/dist/flightcheck-$version.tar.gz" -C "$scratch/unpacked"
PIP_NO_INDEX=1 "$scratch/build-tools/bin/python" -B -m build --no-isolation --wheel --outdir "$scratch/rebuilt" "$scratch/unpacked/flightcheck-$version"
```

Unpack only the sdist just produced by this local build. Install the two resulting wheels in separate fresh tool environments. The current working directory is the scratch directory, outside both the checkout and unpacked sdist, with `PYTHONPATH` excluded. Use each tool's full path to verify its installed package origin and CLI version.

```sh
for route in dist rebuilt; do
    tool="$scratch/tool-$route"
    wheel="$scratch/$route/flightcheck-$version-py3-none-any.whl"
    "$build_python" -m venv "$tool"
    "$tool/bin/python" -B -m pip install --no-index --no-deps "$wheel"
    "$tool/bin/python" -I -B -c 'import flightcheck_cli, sys; from pathlib import Path; origin = Path(flightcheck_cli.__file__).resolve(); assert Path(sys.prefix).resolve() in origin.parents; print(origin)'
    "$tool/bin/flightcheck" --version
done
```

Repeat the isolated build and installation after changes to the packaged source. Preserve the exact wheel and sdist identities when recording a qualification run. Contributor installation and package inspection leave adopting projects unconfigured. To exercise a project, use the [explicit setup preview, apply and Doctor](setup/README.md#recommended-terminal-first-setup) in a disposable adopter with a separately selected project Python. The [Python and platform evidence](docs/maintainers/releasing.md#python-and-platform-evidence) distinguishes installed runtime compatibility from contributor tool requirements.

## Qualify a FlightCheck change

For work on FlightCheck itself, follow AGENTS.md and use an isolated Python 3.11+ development environment with the pinned tools in requirements.dev.txt. These checks verify FlightCheck; adopting projects keep their own configured commands. Recorder tests invoke pytest, and HTTP/card checks need permission to bind an ephemeral port on 127.0.0.1. Build and installer checks create actual wheel/sdist artifacts and disposable offline installations. Keep their output, scratch state and mutable targets isolated from the source checkout and other flights.

Use fast checks while editing and affected qualification for the changed behavior and its callers. Record the exact selected tests, relevant inputs and selection reasons in the existing flight gate. Require comprehensive qualification for broad, shared, transitive, unknown or release impact. The broad #155 fixture/evidence-policy change requires a current comprehensive run; a routine bounded repair can carry verified unchanged required proof through supported reuse. There is no new automatic selector: when affected coverage is uncertain, choose comprehensive coverage. Do not treat a short path list as proof that a shared contract has no other callers. Explicitly required gates, reviewer requests and retained regression controls still apply.

A fast pass is not an affected or comprehensive pass. An affected pass is not a comprehensive pass. Report the exact command, candidate, runtime, selected native identities, outcomes and coverage limits. Retain original output and every governing attempt. If a comprehensive run fails or stops, report that outcome with any passing subset separately; a later subset cannot replace the failed comprehensive receipt. Restore an unavailable runtime or permission before a required run, rather than classifying an unstarted check as a product pass or failure.

Freeze source, tests, configuration and required setup before governing captures. Use the existing recorder and configured fingerprints to bind runs to the actual product, test overlay, runtime and effective policy. Reuse an unchanged valid pass only through supported verification and a retained reuse decision. Changed dependencies, an altered command or scope, damaged proof, current failure, or unresolved obligations require affected renewal at existing gate granularity. Do not narrow fingerprints, discard failed attempts, or relabel a historical pass to manufacture freshness.

## Experimental FlightCheck-Next Phase 4 client workflow

For the owner-authorized independent Next clone, the [Phase 4 client guide](docs/next/client.md) describes the proposed shared ordinary Codex and Claude Code adapter, signed role decisions, native continuation and repair. The source-only [adopter example](examples/next-project/README.md) includes concise client instructions and points to the independent reviewer definitions. Use `PYTHONPATH=src:tests python3 -B -m unittest test_next_client -q` for the focused synthetic client and decision contract. Released contributor activation and installed discovery remain governed by their own instructions.

## Experimental FlightCheck-Next Phase 3 qualification

In the owner-authorized independent Next development clone, use the [Phase 3 qualification contract](docs/next/qualification.md). Capture the full inventory, affected and project-mandatory checks, exact native test/assertion identities, declared dependencies and runtime, and isolation/ordering semantics. Broad, uncertain, transitive and release impact selects the full inventory. The controller runs required fast checks first and can satisfy an overlapping requirement from the intact, equivalently bound native receipt. Use an explicit native rerun when equivalence is unavailable, proof is damaged, scope differs or review/failure conditions remain unresolved. The private status plan reports complete required and comprehensive coverage separately.

For this local prototype, the supported source checks are `PYTHONPATH=src:tests python3 -B -m unittest test_next_qualification -q` and `python3 -B tools/next_qualification_demo.py`. They exercise synthetic Next qualification and recovery. Existing FlightCheck contributor-only checks remain applicable to the released contributor workflow. Adopting projects supply their own required inventory, native commands, dependency declarations and actual coverage reporters. This source-development entry point has no provider or installation authority. See the linked guide for the safe reuse, mandatory rerun, interruption recovery and reviewer examples.

## Admit new checks deliberately

Use the shared [check admission and lifetimes policy](workflow/docs/development-workflow.md#check-admission-and-lifetimes) when planning, implementing or responding to review. Prefer reusing, extending or parameterizing an existing native test. Add a durable regression only when it supplies distinct enduring coverage with a sensitive assertion. Maintain applicable reusable targeted and integration checks with recorded invocations. Execute disposable validation scripts through the applicable recorder and keep their replayable evidence privately, including failed and interrupted attempts. Required gates, original controls and comprehensive qualification remain enforceable independently of script lifetime or optional review and evidence settings. Changes to existing regression coverage require separately reviewed justification and coverage proof.

## Preserve the behavior a check proves

Keep exact native test identities and meaningful positive controls when optimizing fixtures or moving inexpensive combinations out of costly integration setup. Preserve real boundaries that prove source integration, Git old-OID/endpoint conditions, filesystem/private preservation, installed fresh-process configuration, durable ownership release, unknown reservations and read-only audit behavior. Immutable fixture or build seeds may be reused only when their complete relevant inputs remain bound; each mutable repository, configuration, Registry, evidence directory and installation target stays isolated.

Choose the expectation kind from the public behavior, before interpreting the control result:

| Kind | Required original/control outcome | Current outcome |
| --- | --- | --- |
| compatibility | The frozen original passes the exact witness. | Passes. |
| regression | The frozen original fails the exact witness with a nonzero exit. | Passes. |
| specification | A documented original or justified contract-violating mutation fails the exact witness with a nonzero exit. | Passes. |

Keep identical test/fixture overlays and exact native identities for control/current comparisons, with separate original-product and overlay identities. A passing original is compatibility evidence, not a before-failure regression. A failing original is not a passing compatibility control. Explain why a specification mutation violates the public contract; do not change an assertion or its label merely to fit an observed outcome. Preserve registered obligations and use the existing audited disposition path if an original oracle is disputed. Independent review judges sensitivity and coverage, not counts alone.

## Evidence, review and publication

The shared workflow still requires applicable conditional CODE review and one independent final code-and-evidence review. Reuse accepted evidence only while its effective bindings and applicability remain verified. Review the current diff, changed dependencies, every applicable criterion/case and all outstanding obligations. Reopen accepted proof for a concrete changed dependency, contradiction or plausible specific counterexample; do not routinely re-review whole historical archives. A retained claim checkpoint from REVISE supports only its verified unaffected claims and never grants approval. Candidate or decision changes require a current final verdict.

Contributor qualification does not authorize publication. Honor current delivery grants and release holds. Ordinary flight timings and a selected matched sample cannot replace a separately authorized benchmark, setup smoke test or client/host/platform qualification. A contributor pass, merge or fixture optimization clears none of those holds.

### Native invocations

Start with whitespace and the fast contributor checks:

```sh
git diff --check
python3 -B -m pytest -q -p no:cacheprovider tests/test_contributor_efficiency.py::ContributorEfficiencyTests::test_native_timing_and_identity_reporting tests/test_contributor_docs.py
```

Unknown impact requires comprehensive coverage. Select affected native tests from the changed contract and its callers; record the exact selection in the flight. For a broad change, run comprehensive qualification on the committed, clean candidate after required CODE review. Replace the example evidence path with a writable private directory outside the checkout.

```sh
python3 -B tools/qualify.py --evidence-dir /private/flightcheck-qualification
```

The fast pass covers native reporting and contributor documentation. Include real cleanup, read-only audit, and release scenarios in affected qualification when their contracts or callers change. Contributors and the release prepare job use the same pinned pytest entry point. It collects the full native inventory before execution, including parameterized cases and relocated adopter contracts, and freezes two timing-balanced assignments. The two shards run concurrently in isolated checkouts. Each runs its assigned tests serially. The aggregate verifies the exact assignments and native outcomes and records a governing result through the existing recorder and handoff.

The comprehensive command prints a bounded summary and the retained run directory. The runtime plan, per-shard private runtime ledgers and verified cleanup report are retained alongside the original native evidence. An unresolved registered runtime blocks qualification and keeps scratch available for verified recovery. Use that directory for complete collection and shard logs, manifests, native phase and subtest outcomes, and receipt digests. Recompute the aggregate independently with `python3 -B tools/qualify.py --verify /private/flightcheck-qualification/check-RUN/reports`. On retry use the same evidence directory so prior attempts stay available. For other recorder checks, redirect the replay to a private file, retain its exit status, and summarize the reported run with `python3 -B tools/qualification_summary.py /private/evidence/check-RUN --recorder-exit STATUS`.

For a flight that uses governing evidence collection, register a `contributor-suite` job through handoff and pass `--job JOB_ID` with the flight's `--evidence-dir`. Collect the exact recorder attempt through handoff before review.

Append `--collect-only` to inspect the inventory without executing the shards. For explicit serial diagnosis, use the pinned pytest runner directly. Diagnostic runs do not satisfy the governing comprehensive gate.

```sh
python3 -B -m pytest -v -p no:cacheprovider --durations=0 tests
```

For an uncommitted review build, use `FLIGHTCHECK_BUILD_DEVELOPMENT=1 python3 -m build --no-isolation --outdir /private/flightcheck-artifacts`. The backend records a separately labeled immutable development snapshot and its actual tree, retaining the base revision; it does not claim those bytes are a published upstream commit. Clean builds retain their actual Git commit. Build outputs stay outside the checkout. PyPI publication remains a separately authorized release under #67.
