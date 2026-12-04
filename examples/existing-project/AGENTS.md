# Project instructions

Preserve this repository's architecture, development commands, and execution boundaries. Use project-owned tooling for reproducible checks.

In a project that adopts this example, use the [selected development workflow](../../workflow/docs/development-workflow.md) when the owner explicitly selects it for a bounded task or resumes selected work. In Codex, the entry point is `$flightcheck`. Routine questions, edits, and reviews use their normal entry points. When editing this example in the FlightCheck source repository, follow that repository's root instructions.

Start a selected stage from its prepared brief or review packet when available. Consult the relevant workflow guide section for any applicable decision or constraint the stage input leaves open.

Use `$flightcheck-card` in Codex or `/flightcheck-card` in Claude to recover an existing card without starting a development flight. Follow its [shared recovery procedure](../../workflow/skills/flightcheck-card/SKILL.md), using the actual worker or browser-machine execution context. Healthy configured cards still launch automatically. Recovery preserves stages, evidence, route ownership and Settings authorization.

In every selected flight, start or restore the browser status card and follow the [controller status instructions](../../workflow/skills/flightcheck/references/task-status.md). Keep routine replies free of the automatic status footer and report only the verified current verdict. Proactively offer terminal users the regular browser for card recovery. Ordinary chat and raw reviewer JSON remain outside this rule.

For fresh selected UI work, make a lightweight interactive prototype and run only its minimal loading/interaction checks during Plan. Present it promptly, then obtain UI Approval before full implementation and Cheap Tests. Record explicit Not applicable for non-UI work; valid approval reuse and an explicit scoped waiver are distinct. Only affected material later UI departures need approval; preserve unaffected accepted evidence. Keep saved flights on their captured workflow version. Run deterministic checks automatically within the project's permissions. Keep review findings, owner decisions, and landing authority tied to the current candidate.
