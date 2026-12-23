# Skills and reviewers

For the experimental FlightCheck-Next source contract, see the [Phase 4 client and reviewer protocol](next/client.md), [proposed skill](../workflow/next/skills/flightcheck-next/SKILL.md), and [reviewer qualification guidance](next/qualification.md#reviewer-guidance). These source prototypes document signed admissions, native receipts and incremental findings. The released reviewer and skill contracts described below retain their captured behavior.

FlightCheck installs five skills for your selected coding tool starting in version 0.2.1. The [flightcheck skill](../workflow/skills/flightcheck/SKILL.md) coordinates planning, implementation, checks, evidence handoff, review, and delivery. Both clients' adapters render from that one canonical skill.

| Skill | Purpose | Codex | Claude Code |
| --- | --- | --- | --- |
| [flightcheck-init](../workflow/skills/flightcheck-init/SKILL.md) | Set up a repository through the existing `flightcheck init` preview/apply/recover flow. | `$flightcheck-init` | `/flightcheck-init` |
| [flightcheck](../workflow/skills/flightcheck/SKILL.md) | Start or resume a development flight. | `$flightcheck` | `/flightcheck` |
| [flightcheck-audit](../workflow/skills/flightcheck-audit/SKILL.md) | Complete the read-only [repository audit](flight-lifecycle.md#optional-on-demand-audit), save private HTML/JSON and return ordered actions and links in one invocation. | `$flightcheck-audit` | `/flightcheck-audit` |
| [flightcheck-card](../workflow/skills/flightcheck-card/SKILL.md) | Open or recover an existing flight card using its recorded connection. | `$flightcheck-card` | `/flightcheck-card` |
| [flightcheck-benchmark](../workflow/skills/flightcheck-benchmark/SKILL.md) | Plan, run, and review benchmark trials. Available starting in 0.2.1. | `$flightcheck-benchmark` | `/flightcheck-benchmark` |

`flightcheck` follows the project's configured activation (explicit opt-in by default). `flightcheck-init`, `flightcheck-audit` and `flightcheck-card` are always explicit-only: Claude adapters set `disable-model-invocation: true`, and Codex adapters ship `agents/openai.yaml` with `policy.allow_implicit_invocation: false`. These operational skills start no development flight. Init and audit do not publish a card; card recovery restores the existing one without changing its stages or evidence.

Healthy configured cards launch automatically. Card recovery may need the same skill in two execution contexts: the worker's project session and an actual local session on the machine displaying the browser. An SSH-backed desktop chat is still a worker session. The [browser-machine setup](../setup/README.md#card-recovery-on-the-browser-machine) uses the installed CLI and existing outbound SSH profile; it needs no browser-side source checkout and grants no Settings editing authority.

The former `develop-change` name is retired with no alias. See [branded skills and upgrades](../setup/README.md#branded-skills-discovery-and-upgrades).

Adopting projects use explicit selection by default. The installer also supplies two reviewer roles that the [captured review policy](../workflow/docs/development-workflow.md#review-policy) invokes at the applicable stage.

| Reviewer role | Purpose |
| --- | --- |
| [workflow-code-reviewer](../workflow/reviewers/workflow-code-reviewer.toml) | Early code review when enabled and the change meets the workflow's risk criteria. |
| [workflow-evidence-reviewer](../workflow/reviewers/workflow-evidence-reviewer.toml) | Independent final review of the current change, acceptance criteria, and verified detailed evidence when enabled. |

Fresh flights follow Plan → UI Approval → Implement → Cheap Tests → Code Review → Authoritative Gates → Evidence Review → Final Verdict → PR & Merge. Make a lightweight interactive prototype and check its loading/interactions during Plan, then approve UI before full implementation. Non-UI work records explicit Not applicable; valid reuse and scoped owner waiver stay distinct. Keep historical flights on their captured order and renew approval only for affected material UI departures.

See the [setup guide](../setup/README.md#choose-your-coding-surface) for client discovery, reviewer access, and qualification checks.
