# FlightCheck-Next · development

This is the experimental local controller for the [approved architecture and phased implementation plan](https://chatgpt.com/space/page_2ef0f888b8b08191b7df13c4a47758dc), dated 22 December 2026. The existing `flightcheck` command, contributor workflow, installed clients and legacy flights continue under their captured contracts. Next is a separate source-development entry point until the migration and release phase.

- [Controller contract and state](controller.md)
- [First flight and interruption recovery](first-flight.md)
- [Documentation and component inventory](inventory.md)
- [Implementation and measurement record](implementation-record.md)
- [Phase 2 local status-card contract](card.md)
- [Phase 2 presentation · Checkpoint D approved](phase2-card-proposal.md)
- [Phase 2 implementation and verification record](phase2-record.md)
- [Actual local card screenshots](screenshots.md)
- [Phase 3 qualification and reuse contract](qualification.md)
- [Phase 3 implementation and verification record](phase3-record.md)
- [Phase 4 ordinary client and signed decisions](client.md)
- [Phase 4 authority assessment, first use and session replacement](authority-and-experience.md)
- [Phase 4 implementation and verification record](phase4-record.md)
- [Pre-Phase 5 local observation performance refinement](performance-refinement.md)
- [Phase 5 foreground recovery and lifecycle](recovery.md)
- [Phase 5 implementation and verification record](phase5-record.md)
- [Checkpoint C automatic configured SSH viewing](viewing.md)

## Isolated development

The approved source is `spring-labs-inc/FlightCheck` at `b1b8f3785ff6436f2b193914cc8c4d490e1b1248` (merge PR #267). Work takes place at `/Volumes/exdsk/FlightCheck-Next` on `codex/flightcheck-next`. The owner granted ordinary Codex development for Phases 0, 1, 2, 3, 4 and 5 in this clone, with Checkpoint D approved for the Phase 2 renderer. Phase 2 was accepted at `0274aca` and Phase 3 at `3f848f5`. Phase 4 was accepted at `a0ed9f7`; the Python freshness refinement at `38e7142` is accepted, and the owner authorized Phase 5 source implementation and disposable local simulations. The Phase 5 local implementation was accepted at `be59c27`, followed by the expired-publication resume repair and bounded owner-assisted macOS source SSH qualification accepted at `29a238e` under Checkpoint B. Persistent startup/installation/retention changes, additional material UI changes and disruptive experiments require their respective separate checkpoints. Phase 6 requires separate approval. The original checkout, active flights, installation and services are separate. Do not use the source contributor activation route to develop this phase under that exception.

The working directory was empty before cloning. It uses separate Git objects and configuration (`git clone --no-hardlinks --no-checkout` from the original clone, then set the canonical upstream URL and create the branch at the pinned commit). The clone has no alternates or linked workers. GitHub's compare endpoint initially reported `main` identical to the full baseline SHA. The original checkout's cached `origin/main` agreed. See the implementation record for the final observation.

To verify the development checkout, use the following read-only commands from its root.

```sh
git rev-parse --show-toplevel --git-common-dir
git branch --show-current
git merge-base --is-ancestor b1b8f3785ff6436f2b193914cc8c4d490e1b1248 HEAD
git remote -v
git status --short
git check-ignore AGENTS.override.md CLAUDE.local.md
```

The local exception is recorded in ignored `AGENTS.override.md` and `CLAUDE.local.md`, with exclusions in this clone's `.git/info/exclude`. The tracked contributor instructions and project skills retain their released behavior. This arrangement is reversible by removing those two local files and their two local exclude lines, after owner approval to end the exception. The current ordinary Codex session also has the direct owner authorization. A fresh client invocation must receive the scope and honor its local instruction discovery rules. Fresh Claude and Codex sessions have not been launched or qualified under this checkpoint. No FlightCheck skill invocation, FlightCheck Registry enrollment, managed worker, governing card, evidence workflow or recursive review is needed for the approved development.

## Phase 5 qualification and next decision

[Checkpoint B](phase5-record.md#checkpoint-b-acceptance-at-29a238e) is accepted for the bounded owner-assisted macOS source-mode scope. The recorded first and subsequent pairs verified stable routes, independent publication/forwarding/opening/rendering observations, meaningful progress, natural expiry, ordinary producer resume and normal resource disposition. The original B3 coordination failure and B3-R1 timed DOM sampling gap remain recorded. Owner-confirmed visible progress is separate from the unverified precise adopter approval withdrawal, simultaneous neighboring-card DOM and foreground timing carried into [#264](https://github.com/spring-labs-inc/FlightCheck/issues/264). No further B live runs are authorized.

[#277](https://github.com/spring-labs-inc/FlightCheck/issues/277) covers automatic configured SSH card opening. C1 at `e7fa1fb` failed before armed readiness. The repaired `bddde14` candidate established bounded installed automatic discovery, forwarding, native opening, matching rendering and live progress in [C1-R1](phase5-record.md#checkpoint-c-installed-observations-at-bddde14). The overall run remains failed at Git staging. [#278](qualification.md#git-admission-in-an-ordinary-restricted-session) records the supported Git approval controls and the offline-verified private C1-R2 handoff. The reduced follow-up keeps the committed-candidate boundary. Both actual-session Git preflights passed with automatic approvals. C1-R2 then stopped before arming on a Chrome inventory timeout. The owner accepted the retry’s Git capability, worker lifecycle, automatic opening, early rendering and normal resource cleanup. Checkpoint C remains open for the [passive approval observation repair and reduced installed proposal](phase5-record.md#c1-r2-retry-and-passive-card-observation). D/E, integrated qualification, Phase 6 and delivery remain separately gated. The [component inventory](inventory.md) records the qualified and deferred surfaces.

## Source checks and measurement

Run these commands from the Next checkout using Python 3.9 or newer on POSIX.

```sh
PYTHONPATH=src python3 -B -m flightcheck_cli.next_controller --help
PYTHONPATH=src python3 -B -m unittest discover -s tests -p test_next_controller.py -q
python3 -B tools/next_controller_demo.py
PYTHONPATH=src python3 -B -m unittest discover -s tests -p test_next_recovery.py -q
```

The demo creates a disposable synthetic Git checkout and a private Registry in a temporary directory, runs the actual CLI, reports the walked stages and latency samples, and removes only its own fixture when finished. Its recorded review and owner references are synthetic. It never contacts a provider or invokes the released controller. The focused tests need the native Git executable and no network, service or extra Python dependency. This scope is distinct from release qualification and the comparative benchmark.

For native token accounting, pass the current Codex session's explicitly selected native JSONL file to `tools/next_controller_demo.py --counters-only --codex-log PATH`. The command emits only the most recent cumulative counters, including uncached input (total input less cached input when both are available), cached input, output and reasoning output. Reasoning output belongs to output and should not be added again. No other session is required. Record the measurement time and scope. Native counters can lag and include the entire session up to the latest event. No token or timing target is inferred from unobserved work.
