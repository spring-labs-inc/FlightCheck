<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/flightcheck-wordmark-tm-dark.svg">
  <img src="https://raw.githubusercontent.com/spring-labs-inc/FlightCheck/5ddad56976bff3286ba8495fbc52b9db7ba69d63/assets/flightcheck-wordmark-tm.png" width="440" alt="FlightCheck™">
</picture>

```text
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

<img align="right" width="380" src="https://raw.githubusercontent.com/spring-labs-inc/FlightCheck/7ae783b1cc355f9f06e2d18186a21a7760a7a21d/docs/status-card-preview.png" alt="Example task status card at Final Verdict with an APPROVE verdict and six passing local checks">

FlightCheck is a development harness for AI coding agents, guiding changes through testing and independent review before clearing them to land.

- **See where the work stands.** A live status card shows the current stage, check results, verdict, and linked issues.
- **Follow a consistent workflow.** Each flight moves through planning with lightweight interactive prototyping, UI approval when needed, implementation and cheap checks, followed by broader testing and the configured reviews.
- **Make delivery decisions explicit.** The final disposition determines whether the change lands under the project’s delivery rules, returns for repair, or needs a user decision.
- **Carry evidence into every review.** Fingerprinted check results and original output pass between stages, helping reviewers catch defects and identify stale or incomplete evidence before approving a change.

<br clear="right">

## The workflow

- **01 PLAN:** select a bounded task, agree on acceptance criteria, define reproducible checks, and make a lightweight interactive prototype with minimal loading/interaction checks for UI work.
- **02 UI APPROVAL:** approve the intended UI before full implementation. Record explicit Not applicable for non-UI work; valid approval reuse and an explicit scoped owner waiver remain distinct. Seek approval only for affected material later UI departures.
- **03 IMPLEMENT:** make the scoped change using the approved design.
- **04 CHEAP TESTS:** run focused, inexpensive checks. Deterministic testing is always scripted and run by the agent, never delegated to the user.
- **05 CODE REVIEW:** when enabled, run an early skeptical CODE review when the change’s risk or uncertainty warrants it, helping catch defects before broader testing.
- **06 AUTHORITATIVE GATES:** run the remaining required project checks, including applicable regression, integration, and visual checks.
- **07 EVIDENCE REVIEW:** when enabled, independently review the current change, acceptance criteria, and verified detailed evidence.
- **08 FINAL VERDICT:** use the required check outcomes and applicable review findings to determine whether the change is ready to land, needs repair, or requires a user decision.
- **09 PR & MERGE:** create or update the pull request and merge under the project’s delivery rules after the required checks and approvals pass.

| Verdict | Action |
| --- | --- |
| `APPROVE` | Begin landing under the recorded delivery grant after applicable gates pass. |
| `APPROVE_WITH_NITS` | Track the nits, then begin authorized landing. |
| `APPROVE_WITH_OBSERVATIONS` | Ask the owner to approve the specific observations before landing. |
| `REVISE` | Return to the plan or implementation and renew affected checks and reviews. |
| `CHECKS_PASSED` (disposition) | Both independent reviews were disabled; current required checks and obligations passed. Begin authorized landing after verifying delivery prerequisites. |

In the Status card’s Workflow Settings, new adopters and contributor flights default to **CODE review on**, **detailed evidence collection off** and **EVIDENCE review off**. EVIDENCE review requires detailed collection, and CODE is independent. Settings distinguish future defaults from an active flight. Active policy changes require scoped owner confirmation and take effect at a verified safe boundary. EVIDENCE is the final reviewer when enabled; otherwise enabled CODE performs the independent final assessment. All required checks and basic check outcomes remain in force.

Handoffs carry check receipts and original output between stages. Fingerprints tie each result to the code, command, coverage, and environment that produced it. Before review or reuse, FlightCheck verifies those records and identifies missing, changed, or failed evidence. Repairs renew the affected checks and reviews while preserving earlier results for inspection.

## Get started

**Supported environments:** Claude Desktop, Claude Code TUI, Codex Desktop, and Codex TUI. Windows WSL use is experimental; the guide below starts with Linux CLI clients.

[Latest stable release](https://github.com/spring-labs-inc/FlightCheck/releases/latest)

**Windows.** FlightCheck requires a POSIX environment. WSL 2 is an experimental option for Windows users; see the [experimental WSL setup guide](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/wsl-setup.md).

1. **Check your GitHub connection.** In a standalone terminal, change directory to your project’s top-level folder. Run this check:

   ```sh
   git rev-parse --show-toplevel && git remote -v
   ```

   The output should show the folder you opened and the GitHub repository you expect. Keep this terminal open for the next two steps.

   If you downloaded a ZIP and Git reports not a git repository, clone the repository from GitHub and change into the folder Git creates.


2. **Install or update the FlightCheck CLI.** If it’s already installed, [update it below](#update-flightcheck). For a fresh install, choose one method.

   **PyPI (recommended).** Use Python 3.9 or later.

   ```sh
   python3 -m venv "$HOME/.local/share/flightcheck/tool"
   "$HOME/.local/share/flightcheck/tool/bin/python" -m pip install --index-url https://pypi.org/simple flightcheck
   export PATH="$HOME/.local/share/flightcheck/tool/bin:$PATH"
   ```

   **Homebrew (macOS on Apple silicon).** Use the first-party tap. [Homebrew prerequisites and setup](https://github.com/spring-labs-inc/FlightCheck/blob/main/setup/README.md#homebrew-macos-apple-silicon)

   ```sh
   brew tap spring-labs-inc/tap
   brew cat spring-labs-inc/tap/flightcheck
   brew trust --formula spring-labs-inc/tap/flightcheck
   brew install spring-labs-inc/tap/flightcheck
   ```

   Run `flightcheck --version` to confirm the command is available before continuing.

3. **Set up or upgrade your project.**

   **Already using FlightCheck in this project?** With FlightCheck 0.2.1 or later installed, run `flightcheck upgrade preview .` from the project root. Review the plan, then follow the [project upgrade steps](https://github.com/spring-labs-inc/FlightCheck/blob/main/setup/README.md#upgrade-a-configured-project) to apply it and verify with `flightcheck doctor .`.

   **New to FlightCheck in this project?** Run this from the project root.

   ```sh
   flightcheck init .
   ```

   Choose Codex, Claude, or both. Press `Y` to accept a suggested project check, or enter your project’s existing non-mutating check command. Review and approve the setup preview. Once you see `Setup verified`, run:

   ```sh
   flightcheck doctor .
   ```

   Check for `ready_for_client_probe`.

4. **Review your settings.** Open your project in Codex or Claude Code and start a fresh chat. Use `$flightcheck-init` in Codex or `/flightcheck-init` in Claude. Choose a setting to review or update, then select **EXIT** when finished.

5. **Start your first flight.** After reviewing your settings, open a fresh chat in the same project. Type `$` in Codex or `/` in Claude to check that `flightcheck` appears.

   Use `$flightcheck start #42` in Codex or `/flightcheck start #42` in Claude. Replace `#42` with your issue number.

   See [Setup](https://github.com/spring-labs-inc/FlightCheck/blob/main/setup/README.md) for additional information.

**Available skills**

| Skill | Use | Codex | Claude |
| --- | --- | --- | --- |
| `flightcheck-init` | Set up FlightCheck or review and change existing project settings. | `$flightcheck-init` | `/flightcheck-init` |
| `flightcheck` | Start or resume a development flight through checks, review, and authorized delivery. | `$flightcheck` | `/flightcheck` |
| `flightcheck-audit` | Inspect branches and worktrees and save private reports with recommendations. Read-only. | `$flightcheck-audit` | `/flightcheck-audit` |
| `flightcheck-card` | Reopen or recover an existing flight's status card. | `$flightcheck-card` | `/flightcheck-card` |
| `flightcheck-benchmark` | Plan, run, and review benchmark trials. Available starting in 0.2.1. | `$flightcheck-benchmark` | `/flightcheck-benchmark` |

If the skills are missing, see [setup troubleshooting](https://github.com/spring-labs-inc/FlightCheck/blob/main/setup/README.md#troubleshooting).

## Update FlightCheck

Update the CLI using the same method you used to install it. If your project is already configured, [upgrade it separately](https://github.com/spring-labs-inc/FlightCheck/blob/main/setup/README.md#upgrade-a-configured-project).

**PyPI** — use the Python from your FlightCheck tool environment.

```sh
"$HOME/.local/share/flightcheck/tool/bin/python" -m pip install --index-url https://pypi.org/simple --upgrade flightcheck
```

**Homebrew**

```sh
brew update
brew upgrade spring-labs-inc/tap/flightcheck
```

Run `flightcheck --version` to confirm the CLI version.

## Guides

| Guide | Use |
| --- | --- |
| [Status Card](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/status-card.md) | Publish and view task progress and the current verdict. |
| [Workflow](https://github.com/spring-labs-inc/FlightCheck/blob/main/workflow/docs/development-workflow.md) | Follow the stages, delivery rules, and [skills and reviewers](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/skills-and-reviewers.md). |
| [Verdict](https://github.com/spring-labs-inc/FlightCheck/blob/main/workflow/docs/development-workflow.md#landing) | Understand verdicts and the rules for landing a change or returning for repair. |
| [Lifecycle](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/flight-lifecycle.md) | Understand checkout retention, handoff, and authorized cleanup. |
| [Setup](https://github.com/spring-labs-inc/FlightCheck/blob/main/setup/README.md) | Configure Codex CLI, Codex Desktop, Claude Desktop, or Claude Code and verify the installation. |
| [Benchmarks](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/benchmark.md) | Read results and reproduce the pinned trials. The `flightcheck benchmark` CLI is available starting in 0.2.1. |
| [Contributing](https://github.com/spring-labs-inc/FlightCheck/blob/main/CONTRIBUTING.md) | Read the contribution policy and FlightCheck's fast, affected and comprehensive contributor checks. |

For the experimental FlightCheck-Next local controller and card development, see the [Next development guide](docs/next/README.md).

## License and commercial use

Spring Labs, Inc. offers FlightCheck Community Edition under the [PolyForm Perimeter License 1.0.0](https://github.com/spring-labs-inc/FlightCheck/blob/main/LICENSE). Copyright © 2026 Spring Labs, Inc.

Personal and educational use, internal commercial development, and consulting on client development projects are free under the license. You can modify FlightCheck for permitted purposes, make noncompeting integrations with AI coding tools, IDEs, CI/CD systems, and development platforms, and redistribute or white-label those integrations under the license terms. When redistributing, provide the license text and its required notice to recipients.

The license restricts using FlightCheck to provide a competing product, including a fork or repackaging marketed as a substitute for FlightCheck, whether paid or free. PolyForm Perimeter has no automatic MIT conversion. Earlier versions retain the grants that came with them.

Spring Labs anticipates a FlightCheck Pro upgrade path for Community Edition, including white-label integrations. A Community Edition notice and upgrade link are planned. Any requirement for integrators to preserve the upgrade capability would need separate terms. The PolyForm license governs use today.

Before copying workflow files, read the [licensing and adoption guide](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/licensing.md). Outside code contributions are currently deferred; [bug reports and feature requests are welcome](https://github.com/spring-labs-inc/FlightCheck/blob/main/CONTRIBUTING.md).
