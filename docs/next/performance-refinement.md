# Pre-Phase 5 local card performance refinement

23 December 2026. The owner accepted Phase 4 at `a0ed9f7` and approved native host-mediated authority as the intended default direction for Essential and Standard, conditional on verified equivalent owner and independent-review authority. Signed receipts remain the portable fallback. This checkpoint implements only the separately authorized Python performance refinement in the independent clone. No new authority mechanism, later phase, persistent service, installation, provider write or real SSH experiment was initiated.

## Architectural change

The [#279 observation boundary](qualification.md#producer-qualification-and-passive-observation) retains the producer's environment digest and executable identity for passive reads. The hints cover the recorded tool and its target, declared files, proof and decision artifacts, and Git observation settings. Reader-only check variables and alternate command search directories have no bearing on recorded proof. The three-second verification interval, cache limits, bounded fallback, observation timestamps and browser request cadence remain as measured. The original measurements below describe the earlier implementation.

Separate three operations.

1. **Authoritative workflow verification and producer publication.** The controller still verifies exact checkout identity, candidate, current declared inputs/runtime/environment, native coverage and receipt integrity, and applicable signed owner/reviewer decisions. The controller lock and producer credential/active session remain mandatory for publication. No observer cache participates in these checks, permits workflow advancement, or renews a producer.
2. **Full read-only source observation.** The local observer validates the retained projection against the actual source and current facts without mutating the records. A cold observation, a changed source/projection or a changed dependency hint triggers a full observation. Git path discovery groups three rev-parse operations. Porcelain v2 yields the commit, branch and dirty records in one native query, and the branch is checked against the expected identity. Card projection skips the detailed qualification-plan summary, using the same controller stage and judgment logic.
3. **Inexpensive observation.** Within a three-second monotonic window after the most recent full observation, the thread-safe, process-local listener can reuse only the already-validated view when the card and source file identities and change hints still match. The browser receives the exact same published facts and original producer timestamps. The response includes `source_verified_at` and `source_observation` (full, metadata, association-only or unavailable); Details shows when the source was actually checked and whether the latest receipt reused unchanged metadata. The visible qualification line shows Last verified alongside a current qualification or judgment. A cached observation cannot represent a new verification or approval. The browser's 1.2-second request interval remains unchanged. Its native rendering timer is driven by displayed age and exact monotonic parent/helper expiry deadlines in place of four periodic redraws per second.

[The change-hint implementation](../../src/flightcheck_cli/next_card_observation.py) watches metadata (device/inode, mode, length, mtime and ctime) for the atomic card/source records; Git root, index, head/ref, config and captured administrative paths; tracked worktree files and existing worktree directories, including empty and ignored directories within a bounded inventory; Git configuration origins, conventional and configured exclusion files and worktree ignore files; and current declared proof inputs, runtime locations, the recorded invocation, Git observation settings and current native/decision artifacts, including original source receipts for reuse. Directory inputs are enumerated with a bounded metadata inventory. This is a local read-only optimization rather than a new identity or content-fingerprint scheme. It does not substitute a metadata match for native input digests, coverage, receipt validation or owner authority at a controller operation.

Known paths, directory membership changes and relevant declared proof changes revoke a cached current view on the next request. An in-place input/receipt alteration with the same size and restored mtime was exercised; ctime triggered the full check. The freshness refinement below closes the previously reproduced gap for untracked additions in existing empty directories. The observer also watches conventional and configured ignore inputs, including effective Git configuration file origins and include paths. Changes outside the observable metadata boundary (for example unusual external Git/filter inputs or filesystem events invisible to metadata) remain subject to the bounded full read, normally within three seconds plus the next browser request and verification time. Every managed workflow gate and producer publication still requires full authoritative verification. No cached success is a delivery grant. Changes and reversions entirely between observations, and hostile raw writes to the trusted same-user Registry, remain outside the guarantee. The source timestamp in a cached response remains the actual last full observation time; it does not record a new independent judgment or new qualification.

The existing coherent publication stays on disk. The listener caches at most 64 parsed card envelopes and 64 observations in memory, with at most 2,048 watched paths per observation and at most 16,384 entries traversed when discovering ordinary worktree directories. Oversized/uncertain inventories, including embedded Git checkouts and unsupported configuration path forms, fall back to full observation instead of a cache hit. A fixed set of striped locks coalesces simultaneous observers of the same card while allowing differing cards to verify in parallel. A derived related-flight lookup is maintained in memory, refreshed when the card-directory metadata changes (atomic publication/deletion) and periodically within 30 seconds for atypical in-place edits. Changed records are reparsed; unchanged ones reuse their validated envelope. Each related observation is still checked for the exact parent, and an old relation that has changed is excluded even if the derived index has not been rebuilt. The index is never used for registration or workflow authority.

An expired producer yields Paused regardless of cache state. Observations continue to serve the coherent historical snapshot without recurring candidate/receipt hashing while paused; association/checkout identity is checked as needed and a 30-second maximum cached association interval on incoming requests. A read never extends the lease. Cache loss (including listener restart) simply triggers a new full observation. No cache files, new database, registration or daemon exist. Browser visibility and transport behavior remain separate from publication and qualification.

## Before and after measurements

Same Mac, same focused disposable Python harness, actual HTTP status route on a foreground-lifetime loopback server; no external clients or legacy system. The native harness creates real small Git checkouts, two native qualification attempts per candidate, and a synthetic Standard final CODE reference. A parent plus one helper and two unrelated flights exercise related attribution and concurrent requests. The history fixture replicates 300 obsolete attempt records into the synthetic state after a real candidate rollover; the current pass receipts are genuine fixture outputs. Resulting state size was approximately 0.55 MB in both executions. This evaluates history parsing cost without claiming those synthetic historical records were actually executed.

```sh
python3 -B tools/next_card_performance.py
```

The default runs six waves at the browser's nominal 1.2-second cadence, four concurrent threads for the multi-card scenarios (and four observers of the same parent route), a cold request/wave, actual candidate rollover and a two-second no-request listener interval. HTTP latency includes request, serialized response and parsing; p95 is nearest rank. A one-request row has identical p50/p95. The measured calls include instrumented Python-native Git subprocesses from the actual observer. Fixture setup and publication time are outside the timed requests. The fixture required permission for the bounded loopback socket and shut down its own listener. There was no controlled comparative model benchmark. Baseline was collected before changes from `a0ed9f7`; the after run includes the final Python Git grouping and cache.

| Scenario (requests) | p50 before → after (ms) | p95 before → after (ms) | Git subprocesses before → after |
| --- | ---: | ---: | ---: |
| Single card cold (1) | 80.08 → 62.48 | 80.08 → 62.48 | 8 → 6 |
| Single unchanged (6) | 78.56 → 0.87 | 82.08 → 51.95 | 48 → 5 |
| Candidate rollover before publication (1) | 79.16 → 60.23 | 79.16 → 60.23 | 8 → 6 |
| Requalified candidate (1) | 79.09 → 61.32 | 79.09 → 61.32 | 8 → 6 |
| History cold (1) | 82.38 → 61.76 | 82.38 → 61.76 | 8 → 6 |
| History unchanged (6) | 82.32 → 0.91 | 87.67 → 57.56 | 48 → 5 |
| Four concurrent distinct cards cold (4) | 147.24 → 110.20 | 261.69 → 136.46 | 56 → 29 |
| Four concurrent distinct cards unchanged (24) | 153.20 → 2.11 | 274.16 → 122.73 | 336 → 25 |
| Four concurrent observers of parent route (24) | 313.89 → 2.59 | 363.66 → 157.24 | 576 → 30 |

Every unchanged, cold and requalified response was Current in both runs; the actual pre-publication rollover response was Updating in both. The single unchanged run reduced p50 by about 99%, and periodic full verification remains visible in p95. The four-card and repeated parent-route rows include the helper: the same parent/child observations can be coalesced and reused instead of repeatedly checking both repositories. Full authoritative check cycles and cache misses remain more expensive than metadata observations.

### CPU, memory and filesystem activity

CPU is process plus reaped child CPU seconds (including Git), divided by the scenario wall time for aggregate CPU utilization. Memory is the listener/harness Python process high-water RSS in decimal MB, a cumulative peak rather than allocator-specific cache size or browser RSS. The two-second no-request listener consumed 0.0004 CPU seconds in each run. These are bounded local fixture observations, not machine-wide utilization.

| Unchanged scenario | Aggregate CPU seconds before → after | Wall seconds before → after | Peak RSS MB before → after |
| --- | ---: | ---: | ---: |
| Single (6) | 0.4316 → 0.0523 | 6.089 → 6.011 | 30.92 → 30.92 |
| History (6) | 0.4547 → 0.0582 | 6.089 → 6.011 | 35.13 → 34.05 |
| Four distinct (24) | 3.5258 → 0.2994 | 6.281 → 6.013 | 38.31 → 36.14 |
| Four same-route (24) | 6.6547 → 0.3051 | 6.352 → 6.013 | 46.33 → 36.14 |

The single unchanged polling workload used approximately 7.1% of one CPU before and 0.87% after. Four distinct cards used 56.1% before and 5.0% after; four same-route observers used about 104.8% aggregate before and 5.1% after (parallel child processes can exceed one core).

| Unchanged scenario | Native content digests before → after | Content bytes presented to digest reads before → after | Instrumented Python file opens (fd + io) before → after |
| --- | ---: | ---: | ---: |
| Single | 42 → 7 | 553,428 → 92,238 | 222 → 29 |
| History | 42 → 7 | 553,476 → 92,246 | 222 → 29 |
| Four distinct | 210 → 28 | 2,767,188 → 368,960 | 1,398 → 128 |
| Four same-route | 336 → 28 | 4,427,616 → 368,968 | 2,280 → 140 |

The after runs instrumented 211, 211, 1,187 and 1,878 explicit lstat calls respectively. These replace recurring content/checkout reads with small metadata checks. File opens, digest bytes and lstat are instrumented Python call counts and lower-bound filesystem activity; they do not capture Git's internal calls, every Python Path operation or OS cache behavior. Native resource block read/write counters were zero throughout the measured warm intervals. No physical disk throughput or actual browser CPU/RSS comparison was established. The browser timer reduction is architectural and locally exercised for expiry correctness.

## Verification and limitations

Focused native cases check the no-Git/no-authoritative-record-parse fast path, no recurring digest work, concurrent observation coalescing, bounded full verification, immediate tracked-source and current proof-artifact/runtime invalidation, restored identical bytes, stale proof disclosure, preserved authoritative files, and oversized-inventory fallback. The existing direct controller/card/client regressions were run selectively, including wrong checkout, signed proof, candidate rollover, invalid projection, source failure, independent producer expiry, related attribution and atomic concurrent publication. A linked checkout case exercises the grouped Git path/branch observation. The actual headless local renderer fixture checks publication/endpoint/DOM verification, same-route recovery, helper isolation, malformed/replayed data rejection and monotonic browser expiry during frozen responses. 14 distinct focused test identities passed, including the three new metadata cases, the selected controller/qualification and direct projection regressions, linked checkout, and the final headless Chromium renderer case (39.331 s). The latter recorded nine actual rendered observations, one opening request, same-route recovery, frozen-response expiry, helper lease rejection, and narrow-width readability. Physical foreground visibility remains unobserved (zero foreground observations); the existing Phase 2 limitation is preserved.

This is bounded local fixture evidence. The tracked inventory here is small; a large checkout or declared directory beyond the guard limit can fall back to full verification and may require further profiling. The unchanged metadata path still scales with the number of watched paths; receipt byte length, very large history, cold starts and simultaneous unrelated full observations affect p95. Device/inode/timestamp behavior, filesystem reliability and remote transport assumptions require verification on targeted platforms. No live SSH or networked filesystem qualification has been attempted.

## Language boundary and Phase 5 recommendation

The measured dominant cost was repeated process startup, checkout observation and re-verification of unchanged content, not Python compute. Moving those same operations to Rust would not remove their subprocess or file I/O cost. The optimized local listener now consumes very little CPU under the measured workload; periodic full passes explain its remaining tail latency. There is no measured need for a Rust component from these fixtures. Continue with the Python controller and observation implementation.

For a later SSH/browser-machine companion, preserve the language-independent [card protocol](card.md):

- Stable flight UUID, registry/route identity and exact publication revision.
- Validated coherent JSON snapshot and explicit source-observation/publication/lease timestamps; last-coherent fallback, independent helper observations and no lease renewal by the listener.
- Read-only endpoint availability, browser opening request, renderer acknowledgment and actual foreground observation as distinct facts.
- A bounded transport/reconnection interface that carries verified snapshots, detects disconnect or expired producers and restores the same route, without performing qualification or accepting owner/reviewer decisions on the browser machine.

That companion is a possible isolated implementation boundary if approved later. Profile real SSH connection lifetime, recovery, cross-platform event or socket wait overhead, memory and latency under realistic concurrent cards first. Consider another language only if the transport-only component shows a persistent measured bottleneck, or native packaging/OS integration needs it. Do not duplicate checkout identity, candidate fingerprinting, workflow policy, owner authority or independent-review validation in another runtime. Python remains authoritative; no Rust implementation or rewrite has been undertaken.

The owner accepted the Python-first architecture, grouped Git operations, independent authoritative verification and bounded process-local cache at `92b85d9`, determined that no Rust implementation is warranted, and authorized the freshness refinement below before final acceptance. Native host-mediated authority is an approved intended direction, awaiting its separate end-to-end verification; the signed fallback remains active. Remote recovery, real client integration, installed qualification, foreground visibility, large-worktree profiling and controlled model comparison retain their earlier authorization boundaries.


## Final bounded freshness refinement

The owner's independent oversight reproduced an approval remaining Current at 1.2 s and 2.4 s after an untracked file appeared inside a pre-existing empty worktree directory. The earlier guard watched tracked files and their ancestor directories, leaving such a directory outside its hints. The authoritative controller still rejected the candidate. A focused test reproducing both intermediate refreshes failed at `92b85d9`.

### Selected change and guarantee

The reader now enumerates existing worktree directory membership on a guard miss, including nested empty directories, excluding the root Git administrative path and without following symlinks. It adds inode/mode/mtime/ctime hints for those directories, so creating, deleting or renaming an entry in a known directory invalidates only the affected observation. A new directory changes its existing parent's metadata. The ordinary hot path still performs metadata checks and makes no additional Git or content-digest calls. A full read-only observation after a hint change applies the native checkout and qualification checks before returning a current conclusion.

Ignore rules matter to whether untracked files affect a clean checkout. The bounded inventory includes worktree ignore files, local/default global excludes, native Git's effective configuration file origins, include targets and configured exclusion paths. A changed external ignore input invalidates cached cleanliness even if the worktree itself did not change. A nested/embedded Git checkout, unsupported configuration origin/path or traversal limit renders the metadata inventory insufficient and uses the existing full-observation fallback. Thus an incomplete inventory cannot qualify a cache hit. The guard never provides independent authority or extends the producer lease.

All ordinary additions within the bounded directory inventory are detected on the first subsequent observation. The specific empty-directory case now has no three-second stale-current window. Both intermediate requests return Updating and suppress `current`, retaining the last-coherent approval and original publication only as history. A fresh uncached observer agrees, and the authoritative controller independently invalidates when called. When metadata is unchanged, the response's original `source_verified_at` remains unchanged; the card visibly labels the last verification time, and Details identifies reuse of unchanged metadata. This is distinct from new publication, native qualification or independent CODE approval. Independent helpers retain their own observation and expiry; a changed helper directory cannot invalidate or advance its parent.

The periodic full read remains as defense in depth for unobserved external Git/filter behavior and changes invisible to ordinary metadata. It does not authorize known invalidated or uncertain data as current: a detected change, incomplete guard, failed full verification or expired producer suppresses or rechecks current claims as applicable. There is still no instantaneous sensor for writes and reversions between observations, unusual filesystem metadata behavior or changes to external components beyond the captured input model. The displayed last-verification time and full/metadata response mode remain explicit. Cross-host and arbitrary same-user filesystem tampering remain outside the verified local boundary. Large ignored trees may exhaust the scan budget and use full observations; no correctness relies on silently pruning unknown directories.

### Repeated native measurements

Same Mac and unchanged harness cadence, with an existing nested empty directory in each fixture and two extra requests 1.2 and 2.4 seconds after dirtying that directory. Baseline is the accepted `92b85d9` implementation, measured before the fix; refined uses the same updated [harness](../../tools/next_card_performance.py), six ordinary waves and identical fixture scale. The affected source state remained approximately 0.55 MB with the amplified historical attempts. These are small synthetic measurements with nearest-rank p95 and normal host timing variability.

| Scenario (requests) | p50 baseline → refined (ms) | p95 baseline → refined (ms) | Git subprocesses baseline → refined |
| --- | ---: | ---: | ---: |
| Single cold (1) | 65.04 → 76.66 | 65.04 → 76.66 | 6 → 7 |
| Single unchanged (6) | 0.88 → 0.93 | 54.39 → 52.86 | 5 → 5 |
| Empty-directory intermediate (2) | 0.90 → 45.07 | 0.94 → 89.23 | 0 → 7 |
| Candidate rollover (1) | 63.67 → 75.88 | 63.67 → 75.88 | 6 → 7 |
| Requalified candidate (1) | 63.45 → 80.12 | 63.45 → 80.12 | 6 → 7 |
| History unchanged (6) | 0.93 → 0.89 | 54.18 → 76.52 | 5 → 5 |
| Four concurrent distinct cards unchanged (24) | 2.51 → 2.88 | 131.53 → 141.35 | 25 → 25 |
| Four concurrent observers of parent route (24) | 3.09 → 3.84 | 166.65 → 174.03 | 30 → 30 |

Both baseline intermediate requests incorrectly reported Current. Both refined intermediate requests correctly reported Updating. The first performs full verification and rebuilds its change inventory; the second reuses the invalidated observation. Other current/rollover states matched in both runs. The added Git configuration-origin query runs only when a watch inventory is rebuilt; ordinary steady-state Git and content digest counts remained unchanged.

| Unchanged scenario | CPU seconds baseline → refined | Peak Python RSS MB baseline → refined | Explicit lstat calls baseline → refined |
| --- | ---: | ---: | ---: |
| Single (6) | 0.0558 → 0.0546 | 31.06 → 30.92 | 211 → 246 |
| History (6) | 0.0559 → 0.0772 | 34.19 → 35.11 | 211 → 246 |
| Four distinct (24) | 0.3413 → 0.3381 | 37.39 → 36.93 | 1,187 → 1,370 |
| Four same-route (24) | 0.3258 → 0.3515 | 37.39 → 36.93 | 1,878 → 2,164 |

The two-second no-request listener consumed 0.0005 → 0.0004 CPU seconds. Single unchanged workload retained seven digests (92,238 bytes), 29 instrumented Python file opens and five Git subprocesses over six requests. Four-card unchanged retained 28 digests (368,960 bytes), 128 instrumented opens and 25 Git subprocesses. Native block I/O counters were zero in the warm intervals. Extra lstat calls are the intended directory and configuration metadata work. The original full-verification baseline for routine single refreshes was about 79 ms p50; the refined median remains below 1 ms. The dirty-file detection intentionally incurs a full read once, and the cold/periodic tail is more expensive than the metadata return.

Focused native tests exercise the two intermediate observations, nested empty-directory additions, ignore input and included configuration changes, authoritative invalidation, no reader writes, same-route coalescing, bounded fallback, direct tracked edits, proof damage, candidate rollover, independent helper invalidation and producer expiry. Seven focused native test identities passed in 11.852 seconds. The final renderer case passed in 41.562 seconds and verifies that a metadata-only response displays the last verification time and that Updating/Paused suppress the current approval without losing history. It observed nine actual rendered revisions/states, one opening request and zero physical foreground observations. Physical foreground visibility remains unobserved; no additional runtime is needed for the observed improvements. Phase 5 remains separately gated.
