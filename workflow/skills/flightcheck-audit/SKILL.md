---
name: flightcheck-audit
description: create a read-only audit report of branches, worktrees and retained runtime obligations
disable-model-invocation: true
---

Run the complete read-only repository, runtime and retained-obligation audit once, with or without an active flight. Leave flight stages, project configuration, cards and project checks untouched.

## Run the audit

From the project root, run:

```sh
flightcheck audit
```

See “Optional on-demand audit” in the [lifecycle guide](../../../docs/flight-lifecycle.md) for the copied-helper and source-checkout commands and the context rules. Use existing read-only provider access. Add `--offline` when explicitly requested. Preserve useful findings when access is denied or coverage is partial.

Let the helper resolve the project and Registry, including any confirmed `FLIGHTCHECK_REGISTRY` and `FLIGHTCHECK_FLIGHT` binding. If context is unavailable, report the specific gap and use only confirmed overrides as described in the guide. Use `--known-context` only for explicitly authorized retention or runtime inputs.

## Boundary

Keep Git, the provider, project state, cards, flights, runtime generations, qualification ledgers and scratch read-only. Never fetch, hydrate, prune, change refs or worktrees, terminate processes, reconcile ledgers, widen permissions or execute recommendations. The sole write is the helper’s fresh private report output outside the audited checkouts, Git data, Registry, state and supplied inputs.

## Deliver the result

In the same invocation, return Markdown links to the actual private HTML and JSON files from `report_files.html` and `report_files.json`. If saving fails, report the concrete reason. Summarize the ordered `actions` with exact targets, reasons, responsible parties and prerequisites. Explain material evidence gaps and coverage limits.

Include the `runtime` observations alongside the branch/worktree actions. Summarize the flight-associated generation identity, host, state and retained history; explain interrupted qualification attempts, their scratch/ledger obligations and recovery prerequisites. For legacy or orphan candidates identify unverified ownership explicitly. Missing browser-machine observations or unavailable source qualification preview are gaps; record only the observed or retained facts. Keep observed existence, verified ownership, conditional recommendations and current eligibility distinct. Any later maintenance action requires separate owner authorization for its exact target and fresh execution-time checks.
