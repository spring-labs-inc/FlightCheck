# Skills and reviewers

FlightCheck installs the [develop-change skill](../workflow/skills/develop-change/SKILL.md) for your selected coding tool. It coordinates planning, implementation, checks, evidence handoff, review, and delivery.

| Coding tool | Start or resume a flight |
| --- | --- |
| Codex | `$develop-change` |
| Claude Code | `/develop-change` |

Adopting projects use explicit selection by default. The installer also supplies two reviewer roles that the workflow invokes at the applicable stage.

| Reviewer role | Purpose |
| --- | --- |
| [workflow-code-reviewer](../workflow/reviewers/workflow-code-reviewer.toml) | Early code review when the change meets the workflow's risk criteria. |
| [workflow-evidence-reviewer](../workflow/reviewers/workflow-evidence-reviewer.toml) | Independent final review of the current change, acceptance criteria, and verified evidence. |

Fresh flights follow Plan → UI Approval → Implement → Cheap Tests → Code Review → Authoritative Gates → Evidence Review → Final Verdict → PR & Merge. Make a lightweight interactive prototype and check its loading/interactions during Plan, then approve UI before full implementation. Non-UI work records explicit Not applicable; valid reuse and scoped owner waiver stay distinct. Keep historical flights on their captured order and renew approval only for affected material UI departures.

See the [setup guide](../setup/README.md#choose-your-coding-surface) for client discovery, reviewer access, and qualification checks.
