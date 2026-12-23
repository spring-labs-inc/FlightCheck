# Next · Phase 3 qualification and verified reuse

The owner accepted Phase 2 at `0274aca` and approved Phase 3 under the independent development exception. The [architecture plan](https://chatgpt.com/space/page_2ef0f888b8b08191b7df13c4a47758dc) and [Phase 3 issue #270](https://github.com/spring-labs-inc/FlightCheck/issues/270), part of [epic #268](https://github.com/spring-labs-inc/FlightCheck/issues/268), define the local qualification contract. The controller continues to enforce the accepted [canonical workflow](controller.md). Existing Phase 1/2 prototype records with their captured coarse check contracts remain readable and have no Phase 3 verified reuse or comprehensive-coverage claim. This is an experimental source contract before client integration and release migration.

## Plan and affected selection

Capture the full inventory in `checks` and the Phase 3 `qualification` object when starting a flight. Inventory entries are native execution units with exact acceptance identities. A cheap check and an authoritative gate can overlap. The same check ID represents one obligation; selecting it in several reasons creates one obligation. Separate IDs can share an actual execution only through the verified equivalence rule below.

| Qualification field | Meaning |
| --- | --- |
| `impact` | `bounded`, `broad`, `uncertain`, `transitive` or `release`. |
| `reason` | Recorded scope and decision basis for the impact classification. |
| `affected` | IDs in the full inventory needed for the known affected behavior. |
| `mandatory` | Project-mandated IDs in the inventory, independent of affected selection. |
| `selected` | Computed required obligation IDs; the controller stores this derived plan on capture. |

Bounded impact selects the affected and mandatory obligations plus their declared prerequisites. Broad, uncertain, transitive and release impact require the entire declared comprehensive inventory. Affected checks receive priority among their permitted stage and dependency boundaries. Cheap Tests precede applicable early CODE; Authoritative Gates follow. An empty captured stage requires a recorded skip reason. A check with ordering prerequisites cannot run before they have current verified passes. No arbitrary destination stage is accepted. A required check may be skipped only when the captured stage is explicitly inapplicable and contains no selected obligation.

The project and owner establish the complete inventory, affected selection, coverage and impact classification. For unknown callers or uncertain dependencies choose comprehensive scope and separate native execution. Required assertions, test identities and explicit gates are the coverage unit, independently of optional independent review or EVIDENCE settings.

A subset of the inventory can supply a `required_complete` result for its captured scope. `comprehensive_complete` becomes true only when every full-inventory obligation was selected and has current passing proof. `CHECKS_PASSED` in Essential still denotes current declared checks; the separate scope/comprehensive field must accompany any comprehensive claim. The private plan records unique required and covered assertion identities, current obligation outcomes, native receipt references, reuse decisions and execution counts. A blank or incomplete report cannot confer comprehensive coverage.

## Binding declaration and native coverage

Every Phase 3 check retains its ordinary `id`, `stage`, `command` argument array and optional `timeout_seconds` and must declare `proof`:

| Proof field | Contract |
| --- | --- |
| `identities` | Exact `{ "test": "native-test-id", "assertion": "assertion-or-subtest-id" }` objects; unique and order-normalized. The native witness must actually evaluate these identities. |
| `report` | `json` requires a machine-readable native outcome for every declared identity. `exit` is an explicit single command-level assertion; it proves no larger test inventory. |
| `inputs` | Canonical repository-relative files or directories supplying product, test code/assertions, dependency/configuration and fixtures. `.` binds the whole clean tracked Git tree, and explicit additional paths are required for relevant ignored/generated inputs. Missing inputs and repository symlinks block the observation. Directory declarations include their contained file names, modes and bytes. |
| `runtime_inputs` | Explicit absolute external dependency, runtime or configuration files/directories. The actual resolved command executable, its bytes, invoked path, platform and architecture/release are also bound. Capture all relevant transitive runtime inputs, including toolchain libraries/configuration where they can affect the result. |
| `environment` | Explicit names the check needs from the invoking environment. The runner uses only those values plus its PATH and fixed C locale, UTC timezone and no-bytecode setting. Effective values are bound by a private digest; the controller does not persist their plaintext. The actual executable lookup uses the checkout-relative PATH arrangement. |
| `isolation` | `checkout-readonly` for a foreground, read-only check under this verified checkout; `command-managed` for a declared external isolation arrangement which must execute separately. |
| `arrangement` | Explicit meaningful command execution arrangement. Packaging versus source, ordered/isolated execution and different runtime arrangements remain distinct. |
| `reuse` and `reuse_reason` | `true` only for a locally declared and reviewed complete dependency/semantics closure for `checkout-readonly` units. Use `false` whenever dependency closure, isolation, effect equivalence or check semantics is uncertain. |
| `requires` | Optional earlier check IDs with ordering requirements; such units require separate executions (`reuse: false`). |

The binding contains distinct declared-input, runtime, effective-environment and execution-semantics facts. The exact candidate and verified checkout identity remain separate from the equivalence key. Native execution observes the clean, frozen Git candidate and bindings before and after the process. The controller verifies retained receipt, log, coverage and effective bindings again before treating a native pass as current. A matching clean Git commit alone cannot preserve qualification when declared dependencies or runtime change. A fresh work revision can reuse an intact earlier pass for unaffected, equivalently bound inputs; the earlier approval remains historical and a new applicable review is required.

The `json` runner writes to the private per-attempt path supplied as `FLIGHTCHECK_NEXT_COVERAGE`. Example actual report after the native assertions execute:

```json
{"schema": 1, "results": [
  {"test": "suite::case", "assertion": "observable-invariant", "outcome": "PASSED"},
  {"test": "suite::case", "assertion": "compatibility-control", "outcome": "PASSED"}
]}
```

An exact, unique set of passed native identities plus exit zero is required. A missing, malformed, incomplete, unexpected or nonpassing identity report produces no qualifying result. For nonzero native exits or interrupted execution the original log and any supplied report remain available. The per-attempt receipt, original log and report are kept separately in the private Registry (`check-<attempt UUID>.*`). The controller keeps compact durable attempts, coverage count/digest and receipt/log/report integrity references. Native test adapters can translate their genuine test/phase/subtest outcomes to this format. A bare count, exit-only suite claim, or adapter that merely copies planned identities cannot establish native test coverage. The released pytest reporter and comprehensive qualification continue to use their own native contracts; full source/installed integration and actual independent review admission are later work.

The local runner observes declared input bytes and actual execution boundaries; it is not a hermetic sandbox or an automatic dependency discovery engine. Omitted dependencies, external nondeterminism and arbitrary changes that revert between observations cannot be established by the digest comparison. Such uncertain checks must be non-reusable, and the project must define adequate isolation and complete input declarations. Do not presume a broad shared change is bounded from a path list. Retain separate execution for order, packaging and command-managed fixtures.

## Reuse and decision examples

Use `flightcheck-next … status` for the selected plan, pending obligations and coverage scope. `flightcheck-next … check --id ID --expected-revision REV --request-id REQUEST` verifies the next current binding. It either records a new native attempt or records a reuse event with the exact original native receipt ID and reason. `--rerun` forces a fresh native execution. New request IDs are for new attempts; replay an uncertain acknowledgment with the original ID and original inputs. A reused result refers directly to its native source and never fabricates another native receipt.

- **Safe reuse:** A cheap native unit and a separately named authoritative obligation have identical command, exact test/assertion inventory, declared source/dependencies, runtime, environment and isolation arrangement. The original successful native receipt, report and log are intact. The later obligation records `execution: reused` instead of a duplicate process. A subsequent candidate change in a genuinely unrelated tracked file can also retain the result when every declared effective input is unchanged and there is no unresolved or newer contradictory result.
- **Mandatory rerun:** A declared dependency changes, even when source paths or candidate commit alone appear unchanged. The effective binding differs. The previous result becomes historical, and the affected unit executes natively again. An altered command, distinct package/runtime arrangement, changed environment, damaged receipt/log/report, incomplete actual coverage, more recent overlapping failure/interruption or unresolved review judgment also blocks reuse. A newer failure of the same native test is conservatively considered relevant even when assertion subsets differ. An unresolved REVISE or unaccepted observations block reuse because Phase 3 does not yet have independently verified structured finding scope.
- **Distinguish overlap from aggregation:** One indivisible comprehensive command has different semantics and coverage from an affected subset, even if it contains similar test names. Decompose only genuinely independent equivalent units. Keep the two executions if order, package, isolation or effective input equivalence cannot be established. Project-required gates, exact declared inventory and original failed attempts are retained.

The controller summarises `observed_equivalent_native_seconds` using the actual original durations of directly reused native passes, a comparison quantity rather than measured counterfactual savings. Each current reused obligation avoids a duplicate native invocation; status also reports how many native attempts were actually admitted and which unique required identities are covered. The [Phase 3 record](phase3-record.md) gives synthetic measured outcomes and limits.

## Native interruption and resumption

The existing POSIX per-flight execution lock is inherited by the bounded native receipt process and its direct foreground child. A verified attempt is durably `RUNNING` before the runner starts. The native runner persists the actual terminal receipt, log and report independently of the controller's lifetime. A controller interruption can leave that admitted native process running. `resume` checks the same execution lease and does not launch a duplicate while the native owner still holds it. Once released, resume imports an intact committed terminal receipt or records an interrupted/missing terminal result, then returns the next outstanding obligation. Explicit new retries use a new request ID. A native process signal or timeout preserves the attempt and cannot qualify the work.

Checks must be bounded foreground commands that retain their native execution lease; an ordered packaging/fixture arrangement must supervise its own subprocess and cleanup requirements. Deliberately disowned, escaped or unmanaged background children and cross-host processes are outside this local proof. If execution ownership is uncertain, stop before retrying or touching retained artifacts. This controller never authorizes cleanup. Native proof from a previous checkout identity remains historical; resume verifies the selected checkout and its lineage.

## Verification with disposable fixtures

From FlightCheck-Next source, without a legacy comprehensive qualification or installation:

```sh
PYTHONPATH=src:tests python3 -B -m unittest test_next_qualification -q
python3 -B tools/next_qualification_demo.py
```

The demo uses the actual `flightcheck-next` source CLI with a disposable Git fixture and the JSON native-outcome protocol. It selects the full synthetic inventory, runs affected work first and observes equivalent gate reuse, then commits a changed declared dependency and verifies mandatory rerun with a stable flight ID. The planned inventory and each source attempt/receipt reference are included in the emitted JSON. The phase's focused tests model #250's reported overlap with 146 synthetic parent identities and 492 actual synthetic subtest assertions plus a distinct required unit. They also exercise changed source/runtime/environment, damaged or missing receipts/logs/reports, differing execution arrangements, bounded subset coverage, unresolved review, interrupted child and controller receipt recovery. These are bounded synthetic local fixtures, not a run of the current FlightCheck comprehensive qualification or an import of unaccepted #250 work. Use the ordinary project's own required inventory and native commands for adopters. The FlightCheck contributor-only suite remains its released contract.

## Reviewer guidance

A current review must examine the current candidate, complete selected/mandatory scope, exact identity coverage, ordering conditions, receipt integrity and the stated dependency closure. Examine a reuse's original native source receipt and exact binding, and any subsequent adverse attempts. A result that proves one command-level assertion cannot be upgraded to test-suite coverage. A historical pass or prior approval is a separate observation even when a fresh candidate has equivalent required inputs. Capture fresh applicable CODE/final judgments using the current controller contract. The [Phase 4 client contract](client.md#independent-decisions) provides native signed decision admission, receipt provenance and incremental repair findings. Distinct provisioned signer identities and actual independent review access still require owner-controlled client setup. Delivery, cleanup and release remain separately governed.

The [pre-Phase 5 performance refinement](performance-refinement.md) reduces recurring card-only verification by reusing a recent fully validated observation subject to metadata change hints and a bounded full-read interval. It does not change declaration, content digest, receipt, coverage or verified reuse semantics at any authoritative controller gate.
