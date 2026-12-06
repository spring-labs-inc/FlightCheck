---
name: flightcheck-audit
description: create an audit report of branches and worktrees
disable-model-invocation: true
---

Run the complete read-only branch and worktree audit once, with or without an active flight. Leave flight stages, project configuration, cards and project checks untouched.

## Run the audit

From the project root, run:

```sh
flightcheck audit
```

See “Optional on-demand audit” in the [lifecycle guide](../../../docs/flight-lifecycle.md) for the copied-helper and source-checkout commands and the context rules. Use existing read-only provider access. Add `--offline` when explicitly requested. Preserve useful findings when access is denied or coverage is partial.

Let the helper resolve the project and Registry, including any confirmed `FLIGHTCHECK_REGISTRY` and `FLIGHTCHECK_FLIGHT` binding. If context is unavailable, report the specific gap and use only confirmed overrides as described in the guide. Use `--known-context` only for explicitly authorized retention or runtime inputs.

## Boundary

Keep Git, the provider and project state read-only. Never fetch, hydrate, prune, change refs or worktrees, widen permissions or execute recommendations. The sole write is the helper’s fresh private report output outside the audited checkouts, Git data, Registry, state and supplied inputs.

## Deliver the result

In the same invocation, return Markdown links to the actual private HTML and JSON files from `report_files.html` and `report_files.json`. If saving fails, report the concrete reason. Summarize the ordered `actions` with exact targets, reasons, responsible parties and prerequisites. Explain material evidence gaps and coverage limits.

Keep observed state, conditional recommendations and current eligibility distinct. Any later maintenance action requires separate owner authorization for its exact target and fresh execution-time checks.
