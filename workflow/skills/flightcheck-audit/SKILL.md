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

Context resolves automatically. The checkout is the current repository root. The Registry is the existing default private FlightCheck Registry for this clone, which is never created. The repository identity comes from that clone's recorded associations, otherwise from the `origin` GitHub remote. The report's `context` names each source. Pass `--registry` or `--repository` only when the user supplies them. If the report says the context is unavailable or ambiguous, relay the limitation and ask one short question, for example for the `owner/repo` identity. Do not guess, scan other private directories, create a Registry or run setup to obtain context.

## Boundary

The audit is strictly read-only: no fetch, prune, branch or worktree deletion, native archive, checkout switch, commit, stash, provider write or cleanup grant. `--offline` uses cached remote observations only. Unavailable remote, client or protection coverage is a stated limit, not permission to widen access or add credentials.

## Report

Summarize from the JSON report:

- inventory: worktrees, local branches, cached and advertised remote branches;
- cleanup candidates, each with its reason and prerequisites;
- unfinished work to preserve or resume: dirty, untracked or unintegrated work and active flights;
- retained artifacts, unknown operations and unresolved ownership;
- coverage limits from `coverage.limits`, including cached or truncated observations.

Keep every recommendation's reason and next action visible. Offer to save the complete report privately, outside the repository. Cached or unknown observations are not current verification or deletion authority. Cleanup is a separate action the user must authorize, with fresh eligibility checks; never move from this audit into cleanup or a flight.
