---
name: flightcheck-audit
description: Produce FlightCheck's complete private read-only branch/worktree HTML and JSON reports with actionable recommendations in one invocation. Use only when explicitly invoked; it never starts a flight or cleans anything up.
disable-model-invocation: true
---

Complete the existing shared read-only repository audit in one invocation. Save the full HTML and JSON automatically and return their usable private links plus a concise ordered action summary. No active flight is needed. Do not start or resume the development workflow, change stages/configuration, publish a card or run project checks.

## Run once

From the project root:

```sh
python3 -B .flightcheck/install.py audit
```

With the packaged tool, use `flightcheck audit`. From a FlightCheck source checkout, use `python3 -B setup/install.py audit --checkout /path/to/project`.

Normal execution performs bounded permitted local and fresh provider metadata investigation through the same backend. For an explicitly offline invocation, append `--offline`; no provider requests are made. Denied/unavailable/partial sources leave useful independent observations intact and report exact limits. Never widen permissions, request credentials, fetch missing objects or retry an unrelated discovery campaign to improve the report.

Context resolves from the current repository root. Explicit `--registry` overrides automatic selection and any environment binding; explicit `--repository` overrides inferred identity. Supply these only from the user's confirmed context. Otherwise the complete `FLIGHTCHECK_REGISTRY` / `FLIGHTCHECK_FLIGHT` pair is validated for this clone before repository identity selection. An incomplete/invalid binding remains a limitation even with `--repository`. With neither value set, read the clone's existing default Registry without creating it. Identity comes from its unique clone-qualified association, otherwise a single supported GitHub `origin`; conflicts/ambiguity remain explicit.

Use `--known-context /exact/authorized/metadata.json` only for explicitly known authorized retention/runtime inputs. Existing public records and owner-retention decisions are accepted directly; no new typed wrapper is required. A decision without repository fields needs a unique selected Registry flight/clone/path/artifact binding. Unqualified, conflicting or foreign inputs remain source-qualified limitations. Preserve post-setup decisions as such: they grant no setup approval, protocol closure, execution release or native success. Preserve each source and repository/common-Git identity; never scan unrelated private directories or silently replace the selected Registry. This optional metadata input is an observation, not a new configuration store or cleanup grant. Installed skill/runtime links can be observed from that exact supplied context.

If context is genuinely unavailable, relay its concrete limitation and missing fact. Routine known-context investigation and report saving must not become a second discovery or save question.

## Read-only boundary

No fetch, prune, lazy hydration, branch/worktree deletion, native archive, checkout switch, commit, stash, provider write, permission widening or cleanup grant. Do not invoke lifecycle amendment, reconciliation, execution release or Registry/configuration mutation. Attaching another chat does not transfer native archival rights. Do not silently transition from audit into execution.

The public command's sole write is a fresh private report directory under standard temporary storage (`TMPDIR` when supplied), outside every audited current/historical checkout, common Git, Registry/state and supplied input root. Unsafe/missing/symlink-escaped or clobbering output destinations fail truthfully. Pure in-process `audit()` callers remain read-only and return the shared model without writing reports.

## Deliver the result

The existing schema-1 JSON/model fields remain; the public command adds `report_files.html` and `report_files.json`, absolute paths to `report.html` and `report.json` in a new owner-only directory. Always return Markdown links to these actual files. Do not offer to save them later.

Summarize the complete model's ordered `actions` and explain the relevant exact targets, reasons, responsibility and prerequisites:

- Local/live/cached tip relationships and observed main, with PR/issue links and their association basis; naming hints never establish ownership or delivery.
- Conditional delivered retirement candidates, stale registration/remnant reconciliation and stale cached refs, with exact missing facts and concrete next actions.
- Active/protected/unfinished/private work, explicit owner/runtime/history retention and installed-link dependencies; resolve actual checkout dependencies before dependent ref retirement.
- Historical Registry records and unknown native requests/reservations; keep disposition completion, physical cleanup and native archival coverage distinct. Manual owner outcomes never become native archive success.
- Combined original-history preservation prerequisites before a proposed batch, separate from delivered content. Audit creates no anchors or archives.
- Offline/denied/unavailable/truncated coverage, omitted observations and concurrent drift actually exposed by the bounded observations. This is not an atomic snapshot or proof of unobserved activity.

Keep conservative classification, enriched recommendation confidence, current eligibility and separate authorization visible. Missing issue/Registry links alone need not block a conditional retirement recommendation supported by exact delivery/identity proof. Candidates grant no deletion authority: every follow-up requires a separate exact owner grant and fresh execution-time checks.
