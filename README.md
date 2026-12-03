```text
██████  ██      ██████   █████  ██  ██  ██████   █████  ██  ██  ██████   █████  ██  ██
██      ██        ██    ██      ██  ██    ██    ██      ██  ██  ██      ██      ██ ██
██      ██        ██    ██      ██  ██    ██    ██      ██  ██  ██      ██      ████
█████   ██        ██    ██ ███  ██████    ██    ██      ██████  █████   ██      ███
██      ██        ██    ██  ██  ██  ██    ██    ██      ██  ██  ██      ██      ████
██      ██        ██    ██  ██  ██  ██    ██    ██      ██  ██  ██      ██      ██ ██
██      ██████  ██████   █████  ██  ██    ██     █████  ██  ██  ██████   █████  ██  ██


    01 PLAN
    02 UI APPROVAL
    03 IMPLEMENT
    04 CHEAP TESTS
    05 CODE REVIEW
    06 AUTHORITATIVE GATES
    07 EVIDENCE REVIEW
    08 FINAL VERDICT
    09 PR & MERGE
```

# FlightCheck

<img align="right" width="380" src="https://raw.githubusercontent.com/spring-labs-inc/FlightCheck/3af087f7891a3fca1651f1fa1730b5d6e864d9ba/docs/status-card-preview.png" alt="Synthetic FlightCheck task status card with Work Links, workflow stages, local checks, CI observations and checkout identity">

FlightCheck is a development harness for AI coding agents, guiding changes through testing and independent review before clearing them to land.

- **See where the work stands.** A live status card shows the current stage, check results, verdict, and linked issues.
- **Follow a consistent workflow.** Each flight moves through planning with lightweight interactive prototyping, UI approval when needed, implementation and cheap checks, followed by broader testing and skeptical review.
- **Make delivery decisions explicit.** The final verdict determines whether the change lands under the project’s delivery rules, returns for repair, or needs a user decision.
- **Carry evidence into every review.** Fingerprinted check results and original output pass between stages, helping reviewers catch defects and identify stale or incomplete evidence before approving a change.

<br clear="right">

## The workflow

- **01 PLAN:** select a bounded task, agree on acceptance criteria, define reproducible checks, and make a lightweight interactive prototype with minimal loading/interaction checks for UI work.
- **02 UI APPROVAL:** approve the intended UI before full implementation. Record explicit Not applicable for non-UI work; valid approval reuse and an explicit scoped owner waiver remain distinct. Seek approval only for affected material later UI departures.
- **03 IMPLEMENT:** make the scoped change using the approved design.
- **04 CHEAP TESTS:** run focused, inexpensive checks. Deterministic testing is always scripted and run by the agent, never delegated to the user.
- **05 CODE REVIEW:** run an early skeptical CODE review when the change’s risk or uncertainty warrants it, helping catch defects before broader testing.
- **06 AUTHORITATIVE GATES:** run the remaining required project checks, including applicable regression, integration, and visual checks.
- **07 EVIDENCE REVIEW:** independently review the current change, acceptance criteria, and verified evidence. Every flight receives this final code and evidence review.
- **08 FINAL VERDICT:** use the review findings to determine whether the change is ready to land, needs repair, or requires a user decision.
- **09 PR & MERGE:** create or update the pull request and merge under the project’s delivery rules after the required checks and approvals pass.

| Verdict | Action |
| --- | --- |
| `APPROVE` | Begin landing under the recorded delivery grant after applicable gates pass. |
| `APPROVE_WITH_NITS` | Track the nits, then begin authorized landing. |
| `APPROVE_WITH_OBSERVATIONS` | Ask the owner to approve the specific observations before landing. |
| `REVISE` | Return to the plan or implementation and renew affected checks and reviews. |

Handoffs carry check receipts and original output between stages. Fingerprints tie each result to the code, command, coverage, and environment that produced it. Before review or reuse, FlightCheck verifies those records and identifies missing, changed, or failed evidence. Repairs renew the affected checks and reviews while preserving earlier results for inspection.

## Get started

**Supported environments:** Claude Desktop, Claude Code TUI, Codex Desktop, and Codex TUI.

1. **Install FlightCheck.** Use pip (recommended):

   ```sh
   pip install flightcheck
   flightcheck --version
   ```

   Or Homebrew (macOS Apple silicon):

   ```sh
   brew tap spring-labs-inc/tap
   brew cat spring-labs-inc/tap/flightcheck
   brew trust --formula spring-labs-inc/tap/flightcheck
   brew install spring-labs-inc/tap/flightcheck
   flightcheck_command="$(brew --prefix)/bin/flightcheck"
   "$flightcheck_command" --version
   ```

2. **Configure your project or worktree.**

   ```sh
   cd /path/to/your/project
   flightcheck init . --agent claude
   flightcheck doctor .
   ```

   Installing the CLI does not configure a project. Setup confirms your choices, previews changes, and asks before applying them, preserving existing instructions, permissions, dependencies, and delivery policy. It also installs the project’s agent skills; no separate skill installation is needed afterward.

   Use `--agent codex` or `--agent both` for those clients.

3. **Start your first flight.** Open a fresh client session in the configured project. Use your client’s command below and request a small first flight. Open the printed status-card URL in your browser.

**Available skills**

These names are available in current source. Published `0.1.0` uses the former development entry point; see [source setup and skill upgrades](https://github.com/spring-labs-inc/FlightCheck/blob/main/setup/README.md#branded-skills-discovery-and-upgrades).

| Skill | Use | Codex | Claude |
| --- | --- | --- | --- |
| `flightcheck-init` | Optional guided project setup through the same initializer. Never starts a flight. | `$flightcheck-init` | `/flightcheck-init` |
| `flightcheck` | Start or resume a bounded development flight through checks, reviews and authorized delivery. | `$flightcheck` | `/flightcheck` |
| `flightcheck-audit` | Save complete private HTML/JSON branch and worktree reports with ordered recommendations and coverage limits in one invocation. Read-only; it starts no flight and cleans nothing up. | `$flightcheck-audit` | `/flightcheck-audit` |
| `flightcheck-card` | Open or recover an existing flight's status card. Starts no development flight. | `$flightcheck-card` | `/flightcheck-card` |

Healthy configured cards open automatically. For on-demand recovery, invoke `flightcheck-card` in the worker session; if it names the browser machine as the next step, invoke the same skill in an actual local session on that machine. See [card recovery setup](https://github.com/spring-labs-inc/FlightCheck/blob/main/setup/README.md#card-recovery-on-the-browser-machine) for the installed helper and optional browser-machine skill.

The [Setup guide](https://github.com/spring-labs-inc/FlightCheck/blob/main/setup/README.md) covers installation prerequisites, additional options, and configuration limits.

The [optional user-scope `flightcheck-init` bootstrap](https://github.com/spring-labs-inc/FlightCheck/blob/main/setup/README.md#before-a-project-is-configured) appears as **Local file** in the Codex picker for fresh projects. After setup, use **Project** Init in a fresh chat to run doctor. If **Project** is missing, run `flightcheck doctor .` from the configured project. Use FlightCheck Settings or `flightcheck config` for edits.

## Guides

| Guide | Use |
| --- | --- |
| [Status Card](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/status-card.md) | Publish and view task progress and the current verdict. |
| [Workflow](https://github.com/spring-labs-inc/FlightCheck/blob/main/workflow/docs/development-workflow.md) | Follow the stages, delivery rules, and [skills and reviewers](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/skills-and-reviewers.md). |
| [Verdict](https://github.com/spring-labs-inc/FlightCheck/blob/main/workflow/docs/development-workflow.md#landing) | Understand verdicts and the rules for landing a change or returning for repair. |
| [Lifecycle](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/flight-lifecycle.md) | Approve deferred primary-checkout handoff, reconcile verified owner cleanup and keep audit recommendations read-only. |
| [Setup](https://github.com/spring-labs-inc/FlightCheck/blob/main/setup/README.md) | Configure Codex CLI, Codex Desktop, Claude Desktop, or Claude Code and verify the installation. |
| [Benchmarks](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/benchmark.md) | Read results and reproduce the pinned trials. |
| [Contributing](https://github.com/spring-labs-inc/FlightCheck/blob/main/CONTRIBUTING.md) | Read the contribution policy and FlightCheck's fast, affected and comprehensive contributor checks. |

## License and commercial use

FlightCheck is available under the [Functional Source License 1.1, with MIT as its future license (FSL-1.1-MIT)](https://github.com/spring-labs-inc/FlightCheck/blob/main/LICENSE). Personal and internal organizational use—including commercial work—is free. No account, subscription, or license key is required. Competing commercial offerings require separate permission during the applicable two-year period. Each version becomes available under MIT two years after publication. For additional permissions, contact [jeff@springfinance.io](mailto:jeff@springfinance.io). Subscriptions remain deferred.

Before copying workflow files, read the [licensing and adoption guide](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/licensing.md). Outside code contributions are currently deferred; [bug reports and feature requests are welcome](https://github.com/spring-labs-inc/FlightCheck/blob/main/CONTRIBUTING.md).
