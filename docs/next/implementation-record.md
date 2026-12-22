# Phase 0 and Phase 1 implementation record

**Date:** 22 December 2026. **Scope:** owner-approved architecture Phases 0 and 1 only.

## Baseline and isolation

- Approved design: [FlightCheck-Next architecture and phased implementation plan](https://chatgpt.com/space/page_2ef0f888b8b08191b7df13c4a47758dc). The full Page was read before the implementation.
- Approved source: `spring-labs-inc/FlightCheck`, baseline `b1b8f3785ff6436f2b193914cc8c4d490e1b1248` (PR #267 merge, 22 Dec 2026 at 10:49:50 −06:00).
- GitHub compare of the baseline to `main` at the start and again near the checkpoint reported `identical`, 0 ahead, 0 behind. The original clone's cached `refs/remotes/origin/main` and the independent clone's initial `origin/main` both agreed; no subsequent upstream change was found during these observations. No source or provider writes used the upstream repository.
- `/Volumes/exdsk/FlightCheck-Next` was initially empty and owned by root; the owner corrected its permissions. A no-hardlink independent clone was established directly there, with the canonical origin and `codex/flightcheck-next` checked out at the exact baseline. One worktree, no object alternates. Clone-local ignored overrides and the owner's current-session authorization support ordinary Codex for these phases. `git check-ignore` verified both exceptions; tracked source contributor instructions were not edited. No `.agents` discovery directory was present in the clone. The Codex session's available skill catalog had no FlightCheck skill loaded; locally visible `.claude` FlightCheck skills were not invoked. Verification is limited to this active ordinary session and its source operations. Fresh-client discovery and Claude behavior need Phase 4 verification.
- No FlightCheck flight, controlling status card, managed worker, legacy evidence, review session or recursive handoff was created. Only synthetic repositories and private temporary Next Registry fixtures were exercised. Existing installations, services, flights #250/#258, paused #259, and original checkout were left alone. No legacy comprehensive qualification, controlled comparative benchmark or external publication was run.

## Significant decisions

| Decision | Rationale and consequence |
| --- | --- |
| Separate `flightcheck-next` source/console entry point inside the Python package | Reuses the distribution machinery without changing the released `flightcheck` behavior. Python standard library only on POSIX. One controller module; no mandatory daemon or database. |
| Explicit private Registry and one record per verified checkout | Avoids global registration changes, retains stable UUID and local resumption. Integration with the existing association directory, legacy reads and cross-host ownership waits for Phases 5 and 7. |
| Lock, state revision, exact replay request IDs, atomic JSON replacement and append-only event history | Handles concurrent updates and lost acknowledgments with a small deterministic contract. Large native logs are stored separately. No separate event store or service. |
| Exact clean Git commit and work revision as the Phase 1 qualification candidate | Candidate rollover is conservative. Changes invalidate current results, and UI work reopens its approval as uncertain. Qualification of dirty inputs, ignored dependencies, full runtime lineage, equivalence or verified reuse are deliberately deferred to Phase 3. |
| Three policy modes and explicit skipped stages | Standard defaults to CODE on, optional detailed collection and EVIDENCE off. Essential check-only produces `CHECKS_PASSED`. High Assurance allows optional collection and optional EVIDENCE under the agreed dependency. Independent-review and owner provenance are reference inputs during Phase 1; native reviewer admission and collection are Phase 4. |
| Local check execution releases the state lock and retains actual native results | A readable status query is independent of ordinary native check execution. The separate execution lease prevents duplicate active check dispatch. A lost controller attempt requires explicit recovery and never becomes a passing receipt. |
| PR_MERGE is a held terminal stage in this phase | The current disposition is queryable. Provider policy, delivery authority and cleanup are distinct later-phase concerns. |

These are Phase 1 limits and integration choices under the approved proposal. No alternate canonical order or policy default was introduced. The current Registry is an isolated implementation of the proposed logical state with its own schema rather than a migration of the legacy Registry. The state assumes a dedicated prepared checkout and clean committed candidate, and accepts explicit references to independent judgments and owner decisions. These choices are for the local demonstration; the later provenance and checkout authority contracts must be established before production reliance.

## Native verification

| Verification | Observed result |
| --- | --- |
| `PYTHONPATH=src python3 -B -m unittest discover -s tests -p test_next_controller.py -q` | Final run: 15 tests, 24.158 seconds, all passed. Synthetic fixture coverage includes policy combinations, mandatory order, UI prerequisites and changed surface, early/final CODE and optional EVIDENCE role, Essential disposition, failures and interrupted attempts, stable ID, stale approval, wrong checkout, concurrent revision updates and check lease, exact retries both before/after replace, and missing current log. |
| `python3 -B tools/next_controller_demo.py` | Live CLI demonstration in a synthetic repository, Standard with UI and material risk. Premature Plan/UI/early CODE transitions rejected, cheap and authoritative native checks recorded, final CODE judgment recorded, delivery held, and editing invalidated both prior checks and both judgments while keeping identity. All review and owner references were synthetic inputs. |
| [Tutorial](first-flight.md) shell blocks | Executed sequentially inside a disposable fixture. 14 JSON responses; Essential check-only result and stale resume confirmed. |
| CLI help and defaults | Executed the source module's `--help`. Contract validation tests enumerated all 24 policy/flag combinations; documentation and CLI default are Standard. Existing Settings remains the released interface. |
| Documentation | New guide pages cross-reference the pinned workflow, controller, tutorial, inventory and record. Relative links and changed-source whitespace checked before local commit. Fresh installed client, actual visual approvals, release packaging and existing Settings UI are outside this verification. |

The initial compile-only command attempted to use the macOS Python cache outside the sandbox; the module was subsequently imported and executed by the actual CLI and focused test suite. No cached files or installation were needed.

## Measured local performance

macOS, Python 3.9.6, Git 2.54.0; nearest-rank empirical p95 over short-lived Python CLI subprocesses on a tiny synthetic Git repository. Timing includes process startup, checkout verification, state lock/update and JSON output. The final demonstration ran concurrently with the focused tests and tutorial. It sampled 20 ordinary status reads and one status which invalidated a changed candidate. Accepted progress/next/review commands comprise transition samples; native checks are listed separately.

| Operation | n | Median | p95 | Maximum | Approved target |
| --- | ---: | ---: | ---: | ---: | --- |
| Status | 21 | 118.14 ms | 123.20 ms | 130.32 ms | < 500 ms |
| Accepted transitions | 13 | 123.46 ms | 141.24 ms | 141.24 ms | < 5 s |
| Native fixture check | 2 | 234.24 ms | 234.86 ms | 234.86 ms | Project-specific |

An earlier demonstration before the last small response-contract changes gave 118.50 ms p95 status and 119.62 ms p95 transitions. These observed local values support the local latency goal. They do not establish end-to-end cost targets for real repositories, SSH, cards or real independent reviews. The fixture is disposable and the latency probe is not a matched comparative benchmark.

At a recorded checkpoint near the end of this engineering session (22:52 UTC), the current Codex native cumulative counters were 2,934,415 input tokens inclusive of 2,834,842 cached input, 99,573 uncached input, and 40,641 output tokens inclusive of 10,709 reasoning output. This is this Phase 0/1 development session's latest available counter snapshot, including design/source reading, coding, tests and documentation, and excludes later messages after the snapshot. It is not the cost of a routine Next flight. The owner-corrected directory blocker was resolved in the same session. No AI polling or worker agent time was consumed by a running controller. The native probe can be repeated with [the measurement command](README.md#source-checks-and-measurement).

## Operating complexity (projection)

The approved plan cites the historical paired cohort (median elapsed ratio 1.62; 9 of 11 completed pairs slower under FlightCheck) and 139 contributor handoff commands totaling 111 minutes across sessions with optional evidence and EVIDENCE off. PMs produced approximately 52% of observed output tokens in that contributor sample. These are historical data, not directly comparable with the tiny local controller demonstrations.

The new controller has one on-demand runtime module (approximately 600 lines), one authoritative JSON record, one state lock and one native-check execution lease per checkout, and separate output logs. No continuously active PM/session, daemon, database, recursive workflow or manual candidate-ID transfer is needed for this Phase 1 contract. On the measured fixture, 13 successful transition commands cost approximately 1.6 seconds in aggregate at the median measured command latency, excluding planning, implementing, real checks, owner decisions and reviews. Routine administration in Next is expected to be native local calls rather than repeated model reasoning and packet construction. Real work still requires engineering, applicable independent review and mandatory project checks. Future reuse and card recovery also add work. Actual relative token, runtime and quality savings and the +25%/+20% efficiency targets remain unmeasured; Phase 6 needs approved matched tasks and agreed counter metrics.

## Remaining risks and Phase 2/3 boundaries

- **Phase 2:** consume the stable local flight identity, state revision and current-versus-historical facts. Add a separate validated projection revision, last-coherent fallback, producer authority, stable route and independently observed renderer/visibility. Evaluate #258/#259 and #237 against their own acceptance contracts before incorporating them. Obtain Checkpoint D for material UI work. Do not tie card availability to candidate qualification.
- **Phase 3:** evolve the declared check list and attempts into one qualification plan with exact input/runtime binding, coverage, reuse only when equivalence is proved, intact original results and superseding failures. Native check child-process lifecycle and recovery after controller termination, durable log integrity, and failure/retry triage need stronger treatment. Checkpoints with complex or shared inputs and arbitrary changes that occur and revert between observations are not proven by the Phase 1 clean-commit pre/post checks. Preserve #250's accepted scope and test coverage at this boundary. Unknown evidence must block reuse.
- Later independent review needs authenticated native admissions and results, finding disposition, owner provenance and explicit authority. Phase 1 demonstrates the stage and receipt interfaces using caller-supplied references. They must not be interpreted as verified real independent approval in production. The local filesystem namespace, owner/checkout reconciliation, provider protection, remote recovery, legacy compatibility, retained history, release and cleanup need their later phase controls. Actual GUI route, startup and lease reliability are untested here.
- POSIX atomic-write and lock primitives were exercised with simulated interruption and concurrent local fixture updates. Physical power loss, shared/network filesystems, other platforms and very large repositories/history are unqualified. Bounded history and a readable projection may be useful once actual workload demonstrates a need.

Phases 2 and 3 may proceed on independent boundaries after owner acceptance of the Phase 1 controller contract, with heavy check windows coordinated. No implementation of either phase has begun. Existing #250/#258/#259 work and legacy flights remain independently governed.
