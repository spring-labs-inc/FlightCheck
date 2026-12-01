---
name: flightcheck-audit
description: Produce FlightCheck's read-only branch and worktree audit report with recommendations and coverage limits. Use only when explicitly invoked; it never starts a flight or cleans anything up.
disable-model-invocation: true
---

Run the existing read-only repository audit and summarize it. No active flight is needed. Do not start, resume or invoke `$flightcheck` / `/flightcheck`, change stages or configuration, publish a card or run project checks.

## Run

From the project root:

```sh
python3 -B .flightcheck/install.py audit --offline
```

With the packaged tool, use `flightcheck audit --offline`. From a FlightCheck source checkout, use `python3 -B setup/install.py audit --checkout /path/to/project --offline`.

Context resolves automatically from the current repository root. An explicit `--registry` overrides automatic Registry selection, including the environment binding; an explicit `--repository` overrides automatic repository identity. Pass these arguments only when the user supplies them. Without `--registry`, the confirmed `FLIGHTCHECK_REGISTRY` / `FLIGHTCHECK_FLIGHT` pair is consulted first: both values must be present, and the named flight must be recorded for this clone. If neither value is set, the clone's existing default private Registry is read, but never created. Repository identity comes from that clone's recorded associations, otherwise from the `origin` GitHub remote. The report's `context` names each source.

A partial binding, missing bound record or binding for another clone returns a limitation instead of falling back to the default Registry or `origin`. Relay the reported limitation and ask one short question suited to it: clarify the existing Registry/flight binding for a binding problem, or the `owner/repo` identity for an identity problem. Supplying only `--repository` does not repair an invalid Registry binding. Do not guess, scan other private directories, create a Registry or run setup to obtain context.

## Boundary

The audit is strictly read-only: no fetch, prune, branch or worktree deletion, native archive, checkout switch, commit, stash, provider write or cleanup grant. `--offline` uses cached remote observations only. Unavailable remote, client or protection coverage is a stated limit, not permission to widen access or add credentials.

Do not invoke lifecycle amendment, manual reconciliation, execution release or
Registry/configuration mutation from this skill. A maintenance chat can later
perform separately approved selected lifecycle actions, but the audit must never
silently transition into their execution. Attaching a worktree in another chat
does not transfer native archival rights; report the actual capability limit.

## Report

Summarize from the JSON report:

- inventory: worktrees, local branches, cached and advertised remote branches;
- cleanup candidates, each with its reason and prerequisites;
- unfinished work to preserve or resume: dirty, untracked or unintegrated work and active flights;
- retained artifacts, unknown operations and unresolved ownership;
- deferred handoffs and owner manual outcomes, with actual method, reason,
  responsibility, reservations, prerequisites and next action; distinguish
  disposition completion, physical cleanup and native archival coverage;
- coverage limits from `coverage.limits`, including cached or truncated observations.

Keep every recommendation's reason and next action visible. Offer to save the complete report privately, outside the repository. Cached or unknown observations are not current verification or deletion authority. Cleanup is a separate action the user must authorize, with fresh eligibility checks; never move from this audit into cleanup or a flight.
