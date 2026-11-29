# Skills and reviewers

FlightCheck installs three skills for your selected coding tool. The [flightcheck skill](../workflow/skills/flightcheck/SKILL.md) coordinates planning, implementation, checks, evidence handoff, review, and delivery. Both clients' adapters render from that one canonical skill.

| Skill | Purpose | Codex | Claude Code |
| --- | --- | --- | --- |
| [flightcheck-init](../workflow/skills/flightcheck-init/SKILL.md) | Set up a repository through the existing `flightcheck init` preview/apply/recover flow. | `$flightcheck-init` | `/flightcheck-init` |
| [flightcheck](../workflow/skills/flightcheck/SKILL.md) | Start or resume a development flight. | `$flightcheck` | `/flightcheck` |
| [flightcheck-audit](../workflow/skills/flightcheck-audit/SKILL.md) | Summarize the read-only [repository audit](flight-lifecycle.md#optional-on-demand-audit). | `$flightcheck-audit` | `/flightcheck-audit` |

`flightcheck` follows the project's configured activation (explicit opt-in by default). `flightcheck-init` and `flightcheck-audit` are always explicit-only: Claude adapters set `disable-model-invocation: true`, and Codex adapters ship `agents/openai.yaml` with `policy.allow_implicit_invocation: false`. Neither starts a flight or publishes a task card.

The former `develop-change` name is retired with no alias. See [branded skills and upgrades](../setup/README.md#branded-skills-discovery-and-upgrades).

Adopting projects use explicit selection by default. The installer also supplies two reviewer roles that the workflow invokes at the applicable stage.

| Reviewer role | Purpose |
| --- | --- |
| [workflow-code-reviewer](../workflow/reviewers/workflow-code-reviewer.toml) | Early code review when the change meets the workflow's risk criteria. |
| [workflow-evidence-reviewer](../workflow/reviewers/workflow-evidence-reviewer.toml) | Independent final review of the current change, acceptance criteria, and verified evidence. |

Fresh flights follow Plan → UI Approval → Implement → Cheap Tests → Code Review → Authoritative Gates → Evidence Review → Final Verdict → PR & Merge. Make a lightweight interactive prototype and check its loading/interactions during Plan, then approve UI before full implementation. Non-UI work records explicit Not applicable; valid reuse and scoped owner waiver stay distinct. Keep historical flights on their captured order and renew approval only for affected material UI departures.

See the [setup guide](../setup/README.md#choose-your-coding-surface) for client discovery, reviewer access, and qualification checks.
