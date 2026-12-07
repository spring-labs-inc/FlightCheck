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

1. **Open your project.** In Codex Desktop or the Code tab in Claude Desktop, select your project’s top-level folder. Desktop users should open the built-in terminal; TUI users should cd to their project folder. Run this check:

   ```sh
   git rev-parse --show-toplevel && git remote -v
   ```

   The output should show the folder you opened and the GitHub repository you expect. Keep this terminal open for the next two steps.

   If you downloaded a ZIP and Git reports not a git repository, clone the repository from GitHub and open the folder Git creates.


2. **Install FlightCheck.** Use Python 3.9 or later to install the CLI in a dedicated Python environment outside your project so you can use it across checkouts.

   ```sh
   python3 -m venv "$HOME/.local/share/flightcheck/tool"
   "$HOME/.local/share/flightcheck/tool/bin/python" -m pip install flightcheck
   ```

   To try the release candidate, wait until [0.2.0rc1 is listed on PyPI](https://pypi.org/project/flightcheck/0.2.0rc1/).
   Then use this exact pin in a fresh tool environment:

   ```sh
   python3 -m venv "$HOME/.local/share/flightcheck/venvs/0.2.0rc1"
   "$HOME/.local/share/flightcheck/venvs/0.2.0rc1/bin/python" -m pip install --index-url https://pypi.org/simple flightcheck==0.2.0rc1
   ```

   Add the tool environment you chose to PATH. For the stable install above:
   ```sh
   export PATH="$HOME/.local/share/flightcheck/tool/bin:$PATH"
   ```

   For the release candidate:

   ```sh
   export PATH="$HOME/.local/share/flightcheck/venvs/0.2.0rc1/bin:$PATH"
   ```


3. **Set up your project.** In the same terminal, you should still be at your project's top-level folder. Run:

   ```sh
   flightcheck init .
   ```

   Choose Codex, Claude, or both. If setup suggests a project check, review the command and press `Y` to use it. You can also enter your project’s existing non-mutating check command. Review and approve the complete setup preview.

   You can also use the optional user-scope `flightcheck-init` skill to guide setup in chat. Before project setup, this bootstrap is the only FlightCheck skill you may see. See [how to install the setup skill](https://github.com/spring-labs-inc/FlightCheck/blob/main/setup/README.md#before-a-project-is-configured).

4. **Verify setup.** After terminal or guided Apply succeeds, run `flightcheck doctor .` from the project root. Continue when it reports `ready_for_client_probe`.

5. **Start your first flight in a fresh chat.** Open a new chat rooted in the configured project. Type `$` in Codex or `/` in Claude to verify that the four project skills below appear. In Codex, the optional bootstrap may also appear as **Local file**. Use the **Project** entry for the project's `flightcheck-init`.

   Replace `#42` with your issue number. Use `$flightcheck start #42` in Codex or `/flightcheck start #42` in Claude to start a flight.

   See [Setup](https://github.com/spring-labs-inc/FlightCheck/blob/main/setup/README.md) for additional information.

**Available skills**

These names apply to `0.2.0rc1` and current source. The stable `0.1.0` package uses the former `develop-change` entry point.

| Skill | Use | Codex | Claude |
| --- | --- | --- | --- |
| `flightcheck-init` | Set up FlightCheck or review and change existing project settings. | `$flightcheck-init` | `/flightcheck-init` |
| `flightcheck` | Start or resume a development flight through checks, review, and authorized delivery. | `$flightcheck` | `/flightcheck` |
| `flightcheck-audit` | Inspect branches and worktrees and save private reports with recommendations. Read-only. | `$flightcheck-audit` | `/flightcheck-audit` |
| `flightcheck-card` | Reopen or recover an existing flight's status card. | `$flightcheck-card` | `/flightcheck-card` |

If the skills are missing, see [setup troubleshooting](https://github.com/spring-labs-inc/FlightCheck/blob/main/setup/README.md#troubleshooting).

## Guides

| Guide | Use |
| --- | --- |
| [Status Card](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/status-card.md) | Publish and view task progress and the current verdict. |
| [Workflow](https://github.com/spring-labs-inc/FlightCheck/blob/main/workflow/docs/development-workflow.md) | Follow the stages, delivery rules, and [skills and reviewers](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/skills-and-reviewers.md). |
| [Verdict](https://github.com/spring-labs-inc/FlightCheck/blob/main/workflow/docs/development-workflow.md#landing) | Understand verdicts and the rules for landing a change or returning for repair. |
| [Lifecycle](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/flight-lifecycle.md) | Understand checkout retention, handoff, and authorized cleanup. |
| [Setup](https://github.com/spring-labs-inc/FlightCheck/blob/main/setup/README.md) | Configure Codex CLI, Codex Desktop, Claude Desktop, or Claude Code and verify the installation. |
| [Benchmarks](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/benchmark.md) | Read results and reproduce the pinned trials. |
| [Contributing](https://github.com/spring-labs-inc/FlightCheck/blob/main/CONTRIBUTING.md) | Read the contribution policy and FlightCheck's fast, affected and comprehensive contributor checks. |

## License and commercial use

FlightCheck is available under the [Functional Source License 1.1, with MIT as its future license (FSL-1.1-MIT)](https://github.com/spring-labs-inc/FlightCheck/blob/main/LICENSE). Personal and internal organizational use—including commercial work—is free. No account, subscription, or license key is required. Competing commercial offerings require separate permission during the applicable two-year period. Each version becomes available under MIT two years after publication. For additional permissions, contact [jeff@springfinance.io](mailto:jeff@springfinance.io). Subscriptions remain deferred.

Before copying workflow files, read the [licensing and adoption guide](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/licensing.md). Outside code contributions are currently deferred; [bug reports and feature requests are welcome](https://github.com/spring-labs-inc/FlightCheck/blob/main/CONTRIBUTING.md).
