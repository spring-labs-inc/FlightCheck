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

## Producer qualification and passive observation

A producer answers whether its current execution can use a pass. It resolves the command in the actual execution context, hashes the entire effective environment (including the exact `PATH`), and verifies the declared inputs, runtime, arrangement and coverage. The runner checks the binding and clean candidate on both sides of execution. Reuse, reconciliation, publication, review admission and consumption, landing preparation and the pre-delivery check keep this requirement. A change to a declared variable or even a duplicate final search entry changes execution equivalence. A host performing an authoritative operation must establish the required environment or requalify.

A passive card answers whether the exact published result still has intact proof for the observed candidate. It checks the native source receipt, including its matching before/after binding and candidate, before using the existing absolute invocation and private environment digest. A path command must match the declared absolute or checkout-relative invocation. A bare command must match the recorded executable name. The observer never searches its own `PATH` for the check or asks for the producer's variables. It verifies the actual recorded executable, its resolved location and file contents, declared repository and external inputs, execution semantics, platform, coverage, native log and report, later overlapping failures or interruptions and applicable decision provenance. A reused result must still lead directly to an intact native pass.

The two paths share input measurement and proof validation. The existing key and receipt schema are sufficient. The system, release and machine remain part of the same runtime digest. A different platform or unavailable verification suppresses a current result. A passive observation grants no authority to reuse a pass, consume a review, renew the lease or land a candidate. [Card observation](card.md#qualification-in-a-shared-listener) · [#279 record](phase5-record.md#c1-r2-retry-and-passive-card-observation)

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

## Git admission in an ordinary restricted session

[#278](https://github.com/spring-labs-inc/FlightCheck/issues/278) tracks the staging failure that stopped the [C1-R1 installed run](phase5-record.md#checkpoint-c-installed-observations-at-bddde14). The application published Plan and Implement before the fixture driver wrote `product.txt` and invoked `git add` as a Python child. Both actual worker sessions denied creation of the ordinary `.git/index.lock`; neither invoked commit. The earlier restricted rehearsal established Registry/worktree access in nested temporary projects. The selected project root and its protected Git directory are a separate capability boundary.

### Disposable controls

On mac-mini, two fresh standalone project roots with standard Git indexes exercised the Codex CLI 0.167.0 `:workspace` project-root sandbox and the existing managed Codex one-command approval path. The controls were local and model-free. They established equivalent protected-path behavior and one-command approval, before the actual Desktop SSH capability exercise in C1-R2.

| Operation | Contributor control | Adopter control |
| --- | --- | --- |
| Protected staging | Direct Git exited 128 at `.git/index.lock` | Python child Git exited 128 at the same lock |
| One-time approved staging | Only `product.txt` staged | Only `product.txt` staged |
| Protected commit with an already staged file | Direct Git exited 128 at `.git/index.lock` | Python child Git exited 128 at the same lock |
| One-time approved commit | Exact change committed | Exact change committed |
| Controller's read-only Git observation inside the project sandbox | Clean HEAD, expected parent and tree | Clean HEAD, expected parent and tree |

Both denied commits left HEAD and the staged diff unchanged. Both approved commits captured only the intended content, with no remaining index lock. The two Git administrative directories were distinct even though intentionally identical content, history and metadata produced the same commit. Git SHA, checkout identity and engineering assignment remain separate bindings. Four Git-write approvals were used, one per exact add or commit across two controls. The six inner-sandbox launches needed their own one-time approval because nested Seatbelt application was denied in the outer shell. The existing automatic reviewer handled the control approvals without a manual owner step or a saved permission rule. The retained C1-R1 arm and claims bound two distinct session digests to their original exact projects and starting commits; both checkouts still have the recorded HEAD and only the unstaged fixture change. OpenAI documents protected Git directories inside writable roots, inherited child-process restrictions and policy-controlled per-command approval. [OpenAI Docs on protected paths and approvals](https://learn.chatgpt.com/docs/agent-approvals-security#protected-paths-in-writable-roots) · [OpenAI Docs on command rules](https://learn.chatgpt.com/docs/agent-configuration/rules)

### C1-R2 qualification-only handoff

Keep tracked edits and the ordinary Next client in the existing restricted context. At the implementation and repair handoffs, surface exact Git staging and commit as separate ordinary client tool calls in the authorized project. Inspect the diff and staged scope, request each narrowly scoped approval if the effective policy requires it, and verify the clean exact HEAD before calling `progress --kind implemented`. The Git approval controls a local operation; the signed assignment, candidate freeze, check obligations and independent decisions still govern the workflow. A blocked Git command leaves an engineering blocker, with the coherent card and retained history available through existing viewing behavior.

The private C1-R2 kit pauses at an explicit Git handoff. The ordinary session stages and commits separately. Read-only staged and continuation checks bind the exact checkout and branch, native session, role, expected parent, tree, changed file and clean HEAD. The continuation checks the existing controller state, consumes the handoff once and invokes the ordinary client with its usual workflow gates. A refused admission leaves the retained publication and pending handoff available. An interruption after consumption is held for reconciliation. The product wheel, controller and earlier evidence remain preserved.

The added untimed capability exercise changes only fresh disposable setup content in each actual project. It records the two Git outcomes, approval classifications, manual interventions, elapsed seconds and any redacted denial separately. The verified clean setup commit becomes the bound starting HEAD. The owner accepted successful actual Desktop SSH receipts for both roles, independently checked by AirJoker. Both operations in both roles received automatic approval with zero manual intervention. [C1-R2 installed disposition](phase5-record.md#c1-r2-installed-preflight-and-startup-disposition)

The private retry keeps the capability receipts as historical records and uses a fresh 600-second readiness record for arming. In the same native session and original checkout, the verifier reads the exact project identity, branch, parent, tree, clean HEAD and candidate wheel and checks the new disposable Registry is empty. No Git mutation is part of the readiness check. An expired readiness record requires a fresh check of those facts. A changed session, checkout or candidate blocks reuse. A failed or missing original capability receipt blocks readiness. The original attempt stays closed. [Retry verification record](phase5-record.md#c1-r2-retry-harness-prepared-offline)

### Candidate architecture

Keep the clean committed candidate as the qualification boundary. A signed brief and native receipts already bind the frozen commit and work revision, exact checkout and effective inputs. Dirty or changed checkout observations invalidate the current candidate, and delivery must independently reverify the identified commit, current authorization and provider head. Normal Git approvals address creating that object. [Controller contract](controller.md) · [Decision admission](client.md#independent-decisions) · [Landing and retention](recovery.md#lifecycle-and-retained-history)

| Alternative | Consequences |
| --- | --- |
| Preliminary checks on a mutable working tree | Engineering may use quick checks as feedback. Results stay advisory until the committed-candidate path verifies current obligations. Concurrent edits, untracked inputs and index/tree differences can otherwise change what was checked or reviewed. |
| Canonical qualification of a frozen working-tree snapshot | Requires an immutable reproducible snapshot, base/branch lineage, tracked and admitted untracked bytes, deletions, modes, link/submodule policy, declared runtime inputs and explicit invalidation when they change. Test and independent-review access must use that exact snapshot. Delivery still requires a commit and an explicit verified promotion that binds equivalent content and applicable receipts to that commit and its authorized history. A changed commit or work revision cannot silently inherit approval. |
| Qualify the clean commit | Uses the existing Git object and ancestry, preserves current signed review and invalidation semantics, and gives the future delivery host an exact candidate to verify. Add and commit retain normal client approval. |

Replacing committed-candidate admission with snapshot qualification and explicit promotion would be a separate architecture and owner decision. The accepted #278 change keeps the ordinary Git approval path and the existing qualification boundary.

### Fresh sessions and pending Git handoffs

Apply this procedure to the engineering role that owns the edit. The normal project policy decides whether each exact command receives automatic or interactive approval. A clean preflight, worktree write access and earlier Git receipts establish different facts. A new session may need approval for its first protected index write.

1. **Establish identity.** Verify the assigned native session, role, project root, Git directory, branch, expected parent and authorized change. Inspect `git rev-parse --show-toplevel --absolute-git-dir --abbrev-ref HEAD`, `git rev-parse HEAD`, `git --no-optional-locks status --porcelain=v1 --untracked-files=all`, `git diff --` and `git diff --cached --`. Compare the reported identity and complete diff with the assignment. Check for active Git operations, lock contention and unexpected paths or modes. Stop on uncertainty.
2. **Handle a pending action in place.** Keep the original session and pending phase. Check whether the command already staged the exact change or produced the expected clean commit. Verify any completed step and skip it. For a sandbox index-write failure with unchanged state, report the failed operation, elapsed time and redacted diagnostic. After authorization to continue, recheck the unchanged parent and exact edit. Request one-time approval for just the outstanding Git action in that checkout. A rejected approval, changed assignment, unexpected edit, unknown outcome or consumed continuation requires reconciliation. Never remove locks, redirect the index, widen policy or restart a role to bypass a refusal.
3. **Stage once.** For the single-file fixture use `git add -- product.txt` as its own tool action. In ordinary work name only the authorized paths. Verify the complete staged diff, modes, content and intended tree against the change, and check the remaining worktree and untracked files. Keep the controller and any private driver restricted.
4. **Commit separately.** Request a separate one-time approval for the exact commit command and message against the verified index. A fixture example is `git commit -m "Implement the reviewed fixture change"`. Verify the resulting branch, sole expected parent, committed paths, tree, content and clean HEAD, including after an interrupted reply. A commit that already matches needs no second commit.
5. **Continue once.** Recheck checkout identity, native session, role, expected workflow revision and candidate. Submit `progress --kind implemented --reference "Implementation and current commit ready"` only after admission. In a pending private fixture use its matching continuation once. Reconcile an uncertain acknowledgment before further action. A changed session requires normal authorized replacement and fresh admission. Git approval grants no review, publication renewal or delivery authority.

Record protected-path failures separately from actual approval refusals. Preserve automatic approvals, manual assistance and elapsed wait per command. During [C1-R3](phase5-record.md#c1-r3-installed-acceptance-at-44060c6) both first staging calls failed despite historical capability evidence. Scoped continuations succeeded in place. A blocked handoff preserves the clean-commit requirement. A dirty candidate loses current approval before staging. A blocked role can show Updating and then Paused when its lease expires. A forward, reader or Git approval cannot renew the lease.

### Reading installed approval evidence

The [C1-R2 retry](phase5-record.md#c1-r2-retry-and-passive-card-observation) established a producer approval that a differently configured listener could hide. The accepted repair shares proof validation while keeping authoritative execution under its real environment. During C1-R3 a listener-only search path change exercised that boundary. Separate worker-local full checks, forwarded full responses, metadata timestamps, matching browser frames and owner visibility in the [installed results](phase5-record.md#what-established-current-approval). A historical decision alone cannot satisfy a current verdict.
