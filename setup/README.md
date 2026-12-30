# Install FlightCheck in an existing project

For the source-only FlightCheck-Next worker and browser-machine setup, capability matching, foreground SSH recovery and pending installed-platform qualification, see the [Next Phase 5 guide](../docs/next/recovery.md).

For the bounded Next automatic-viewing source interface and proposed setup, startup reconciliation, upgrades, disablement and removal, see the [Checkpoint C guide](../docs/next/viewing.md). Existing installed setup and startup commands below govern the released product. Next startup registration and installed qualification require separate approval.

Use the complete installation flow below. It includes the shared workflow, all six evidence tools, the browser status card and the selected client adapter. A documentation-only installation is incomplete. Preserve existing project policy; record a concrete blocker or an explicit owner-approved exclusion rather than silently dropping a component.

The installer uses only Python's standard library and Git. Receipt and card tools require **Python 3.9+ on POSIX**. They can support projects using other languages. No plugin, account, global configuration change or new CI service is needed. The source channel below remains available without using PyPI.

## Recommended: terminal-first setup

Run setup in a normal terminal on the machine holding the project. Claude's command sandbox protects `.claude/skills` and `.claude/agents`; adding a write allow rule does not lift those protections. Do not omit adapters, install hooks, or disable global sandbox settings to work around a failed AI-side install. The terminal installer uses the same shared engine as the source commands below.

Install the latest stable FlightCheck from [PyPI](https://pypi.org/project/flightcheck/) in a tool environment outside your project:

```sh
flightcheck_tool="$HOME/.local/share/flightcheck/tool"
python3 -m venv "$flightcheck_tool"
"$flightcheck_tool/bin/python" -m pip install --index-url https://pypi.org/simple flightcheck
```

Use `"$flightcheck_tool/bin/flightcheck"` for the commands below. Choose the project's existing Python in the setup preview and review Apply before configuring an unconfigured checkout. For an existing tool environment, run `"$flightcheck_tool/bin/python" -m pip install --index-url https://pypi.org/simple --upgrade flightcheck` with that environment's path, then confirm the version. See the [latest stable release](https://github.com/spring-labs-inc/FlightCheck/releases/latest).

### Homebrew (macOS Apple silicon)

The first-party, owner-maintained [tap](https://github.com/spring-labs-inc/homebrew-tap) installs the verified `0.2.0` wheel from the [immutable GitHub release](https://github.com/spring-labs-inc/FlightCheck/releases/tag/v0.2.0). The formula uses an isolated Homebrew Python 3.13 environment and macOS Git, links only the CLI, and retains FSL-1.1-MIT notices. It does not configure a project or install its dependencies. There is one formula, with no bottle, cask or homebrew/core submission.

Install Homebrew separately and ensure Command Line Tools provide working Git. Clean install and upgrade were verified on macOS 27.2.1 on Apple silicon, Homebrew 7.0.13 and Python 3.13.18 in isolated Homebrew prefixes using existing runtime dependencies. Intel, Linux and other platform/version combinations are not qualified by these checks. The formula is restricted to macOS/arm64; these records do not extend the separate supported-client qualification.

Homebrew 7 requires explicit formula trust. Read the formula from the canonical tap before approving that formula, then install:

```sh
brew tap spring-labs-inc/tap
brew cat spring-labs-inc/tap/flightcheck
brew trust --formula spring-labs-inc/tap/flightcheck
brew install spring-labs-inc/tap/flightcheck
flightcheck_command="$(brew --prefix)/bin/flightcheck"
"$flightcheck_command" --version
```

Check that the formula names `0.2.0`, the versioned GitHub release wheel and SHA-256 `4ed198aee9722e2b05395245d0b305fa05f3e8a9821821dea12b398327e3ff95`. Approve only this formula through Homebrew's normal trust command; do not disable trust globally. A checksum or trust failure must stop installation rather than lead to a different artifact or local formula path.

If `flightcheck` is not on PATH, use `"$(brew --prefix)/bin/flightcheck"`, or follow the shell configuration printed by `brew shellenv`. A conflicting existing executable or package must be reconciled before installing; do not overwrite it. Choose your project's existing persistent Python during the shared setup below, never `flightcheck`'s `libexec` interpreter. Keep that project runtime installed independently of the global tool; replacing it changes its recorded pin and requires explicit reconciliation.

For later tool maintenance, use the same formula name:

```sh
brew update
brew upgrade spring-labs-inc/tap/flightcheck
brew reinstall spring-labs-inc/tap/flightcheck
brew uninstall spring-labs-inc/tap/flightcheck
```

The verified upgrade from `0.1.0` to `0.2.0` preserved the configured test project’s files and recorded FlightCheck version. Tool maintenance does not migrate or remove an existing project's pinned workflow/runtime/evidence. A CLI with explicit project upgrade support can migrate a project separately using the steps below. Future formula updates require a separately verified immutable release, synchronized version/URL/SHA-256 and notices, scoped checks/review and explicit publication authority; never move a published tag or replace release assets.

### Other terminal installation methods

You can also install the latest stable FlightCheck from PyPI using one of these methods.

For an isolated `flightcheck` command on PATH, [install pipx and configure its executable directory](https://pipx.pypa.io/stable/how-to/install-pipx.html), then open a fresh shell:

```sh
pipx install flightcheck
```

Alternatively, install the persistent command with uv (install uv separately):

```sh
uv tool install --python /absolute/path/to/python3 --no-python-downloads \
  --no-config --default-index https://pypi.org/simple flightcheck
```

Replace the Python path with an existing persistent Python 3.9+ executable on POSIX. Put uv's tool executable directory on PATH using its printed shell-update guidance, then open a fresh shell. These are installation frontends for the same distribution, not project dependencies. The retained public a2 observations used uv 0.13.9 and Python 3.13.18; those records do not qualify another release or every supported Python/platform combination.

After your chosen installation, enter an existing project and explicitly configure it. For pip, use the full tool path above in place of `flightcheck`; for Homebrew, use the selected command or its full Homebrew path if needed:

```sh
cd /path/to/your/project
flightcheck init .
```

Once Apply succeeds and you see `Setup verified`, run `flightcheck doctor .` in the project root. Check for `ready_for_client_probe` before opening a fresh project chat. Use the same full tool path for Doctor if you used it for init.

Choose `codex`, `claude`, or `both` when prompted, or pass the choice with `--agent`. Installing the application only installs its tool environment and command; it does not configure a project. The CLI and its runtime helpers use Python's standard library. Build dependencies belong to the isolated tool/build environment. Project checks use the project's existing interpreter and dependencies: setup does not install or upgrade application dependencies, run native project checks, enable hooks, or grant provider/reviewer permissions.

To inspect project policy and configuration hints without writing, run `flightcheck inspect .`. In
interactive `init`, choose the client when omitted, confirm the project Python,
type the actual default branch, and confirm the private evidence directory.
The preview shows the effective defaults, including explicit opt-in and delivery
requiring owner approval for provider writes. A project interpreter inside the
disposable FlightCheck tool environment is refused.

Use [AGENTS.md](../AGENTS.md) and [CONTRIBUTING.md](../CONTRIBUTING.md)
to set up a FlightCheck contributor checkout.

Setup requires the project's real non-mutating check. Interactive init shows
one suggestion with its source and phase. A tracked root-level
`.flightcheck-check.json` takes precedence:

```json
{"command": ["python3", "scripts/check.py"], "phase": "cheap"}
```

Declare a non-mutating command that runs from the repository root. Use a
direct argument array and a `cheap` or `authoritative` phase. A local
script must be a tracked regular file. Supported Python commands use the
interpreter you selected in the interview.

Without a usable declaration, the CLI looks for standalone, single-command
shell code blocks in tracked development docs and the README. Supported
examples include `git diff --check`, a Python check script, and simple
`pytest` or `unittest` commands with tracked tests that match the runner's
collection conventions. Commands requiring shell operators or
working-directory changes need manual entry. The final fallback recognizes
bounded `unittest` or `pytest` conventions in `tests/`.
Documented pytest examples require ordinary collection settings. If setup
finds custom collection settings, a visible `conftest.py`, or pytest
environment overrides, declare the check or enter it manually.
Pytest inference uses `pytest.ini` or, on Python 3.11+, a `pyproject.toml`
that specifies `testpaths = ["tests"]`.

Press `Y` to accept the suggestion or enter your own command at the next
prompt. Accepting a declared check keeps its phase. Documented and inferred
checks use `authoritative`. After entering a manual check, choose `cheap` or
press Enter for `authoritative`. Press Enter at the required command prompt to
leave setup pending. Rerun `flightcheck init` with a real check, use guided
`flightcheck-init`, or supply a private `--config` with the check and phase.
The installer records the command for use during a flight. It does not run
the check during setup.

The preview lists every create/update/unchanged operation and content digest, with text diffs for changed instruction files. The full hash-bound plan is saved outside the project under owner-only installer state. No target files change until you confirm application. Successful `init` verifies the installation and reports `ready_for_client_probe` with source identity, the complete component count, and real Python-tool/loopback checks. Open a [fresh client session](#branded-skills-discovery-and-upgrades) to confirm discovery.

### Release records and earlier Git tool installs

Retained published PyPI checkpoint: `flightcheck`, version `0.1.0a2` ([public release](https://pypi.org/project/flightcheck/0.1.0a2/)). Its public wheel and sdist match the retained approved release; fresh public-index pipx and uv installation and project setup were verified in the recorded alpha scope. This checkpoint remains available by its explicit `0.1.0a2` pin; it does not establish public availability or verification of other release versions. Maintainers retain the release identity and future-release safeguards in the separate [release guide](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/maintainers/releasing.md); local artifacts and loopback-index tests alone do not prove public availability. The published a2 archives and PyPI long description retain preparation-era wording from their release source. This online Setup guide gives current instructions; published bytes remain unchanged.

Earlier Git builds used distribution name `flightcheck-cli` while exposing the same `flightcheck` executable. Before installing the renamed tool, retain the old artifact for rollback and run `pipx uninstall flightcheck-cli`; this removes its tool environment and launcher, not project instructions, evidence or the selected project runtime. Install the new tool afterward. Do not overwrite an unrelated executable. Existing projects are not implicitly migrated: run `flightcheck doctor` and retain the supported fresh-setup/identical-repeat boundary below.

### Version-pinned GitHub release assets

Use this route only after the corresponding GitHub release has been published
and its public assets and installations verified. Private preparation does not
make the channel available. PyPI/pip above remains the recommended route.

Download all four named assets from the [FlightCheck v0.2.0 GitHub release](https://github.com/spring-labs-inc/FlightCheck/releases/tag/v0.2.0):
`flightcheck-0.2.0-py3-none-any.whl`, `flightcheck-0.2.0.tar.gz`, `release.json`
and `SHA256SUMS`. GitHub's automatically generated source-code archives are
not the published sdist. Put the four files together in a fresh download
directory outside your project. Compare the version and immutable source/tag
with your retained approval. Cross-check both distribution SHA-256 digests
against [PyPI's published file digests for `0.2.0`](https://pypi.org/pypi/flightcheck/0.2.0/json)
or a separately retained trusted release approval. GitHub release notes and
`SHA256SUMS` are same-host information, not independent trust anchors. Then,
in that directory, run:

```sh
shasum -a 256 -c SHA256SUMS
```

On systems with GNU coreutils, `sha256sum -c SHA256SUMS` is equivalent.

Continue only if all three listed files report `OK`; a missing file or failed
checksum must stop installation. The checksum manifest covers the wheel,
sdist and original `release.json`, without a self-entry. Use the exact local
wheel in a new dedicated tool environment:

```sh
flightcheck_asset_tool="$HOME/.local/share/flightcheck/venvs/github-0.2.0"
python3 -m venv "$flightcheck_asset_tool"
"$flightcheck_asset_tool/bin/python" -m pip install ./flightcheck-0.2.0-py3-none-any.whl
"$flightcheck_asset_tool/bin/flightcheck" --version
```

Choose an unused environment path and an existing Python 3.9+ on POSIX. To
install the sdist instead, use a separate fresh tool environment and replace
the pip argument with `./flightcheck-0.2.0.tar.gz`. Its build requires the
declared `[build-system].requires`: `setuptools==80.9.0`, `wheel==0.45.1` and
`packaging==26.3`. Pip may obtain these online in an isolated build environment;
this is not a verified fully offline route.

Use the installed command's full path for the shared `inspect`, interactive
`init` and `doctor` sequence above, selecting the persistent project Python.
Updating or uninstalling this global tool does not update, migrate or remove
an existing project's pinned workflow/runtime. Project migration/removal
remains unsupported. Maintainers use the separately authorized,
[no-replacement publication and public-readback procedure](../release/github-assets.md).

### Reviewed configuration and headless setup

For repeated automation or multiple checks, use the configuration JSON described in section 3. Existing confirmed project choices are reused for identical setup; otherwise headless operation requires explicit inputs. Store the plan in an owner-only directory outside the target:

```sh
flightcheck init /path/to/project --agent both --config /private/choices.json --plan /private/project-plan.json
flightcheck init /path/to/project --apply /private/project-plan.json
flightcheck doctor /path/to/project --json
```

Even in an interactive terminal, `init --plan` writes only the requested external review plan and skips the Apply prompt. Use `init --apply` to apply that plan after review.

The plan records normalized choices, source/distribution identity, exact target/repository, runtime identity, and before/after hashes/modes. Apply recomputes that plan: changed files, modes, runtime, package or configuration require a new preview. Existing instructions, independent `CLAUDE.md`/`AGENTS.md`, nested policy, settings, hooks, application license and dependency files are preserved. Project choices remain in `.flightcheck/project.json`; `.flightcheck/distribution.json` records the CLI bundle/runtime pin. The application is not a Python dependency of the adopting project.

### Failure, recovery and version limits

Each apply holds the private installer lock and saves original bytes and
modes alongside a recovery journal outside the repository. A failed
verification restores the original project where safe. After a crash during
first-time installation, an ordinary interactive `flightcheck init` retry
validates and rolls back under that lock. It then asks you to review a fresh
preview and explicitly Apply.

`flightcheck doctor` and `flightcheck init --plan` leave an interrupted installation untouched.
They direct you to explicit recovery, which is also available for an
interrupted update.

```sh
flightcheck recover /path/to/project
flightcheck doctor /path/to/project
```

Recovery validates all affected files and their backups before restoring anything. If an owner edit or invalid backup makes recovery unsafe, the error identifies the affected path and where the journal and remaining backups are retained. The state location defaults to `$XDG_STATE_HOME/flightcheck/installer` or `~/.local/state/flightcheck/installer`; `FLIGHTCHECK_INSTALLER_STATE_DIR` can select another absolute private directory outside the project. Do not delete it while recovery is pending.

The initializer supports fresh installations and identical repeats. Existing projects use explicit configuration or upgrade commands. Global tool maintenance leaves the project's installed workflow, runtime selection and evidence in place. Keep the project interpreter and private installer backups available.

Start a fresh client after setup, verify instructions/skill/reviewer discovery, and follow section 6 for a small first flight. [#14](https://github.com/spring-labs-inc/FlightCheck/issues/14) is closed within the [recorded four-interface native scope](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/claude-trial-report.md#accepted-native-app-scope), including the owner's acceptance of the manual prepare/check/footer procedure. Retained bypass failures and runtime, transcript and host limits remain explicit; automatic interception and universal transcript compliance are not promised. Browser publication, effective read-only reviewer boundaries, rendering and repair/resume still need actual observations for a new project/runtime. Those source observations alone do not qualify new release artifact bytes. Version `0.1.0a2` separately passed local and real SSH card startup, recovery and browser rendering with its exact retained wheel; future versions require their own release-byte observations. Python 3.9+/POSIX is the declared compatibility floor, not qualification of every Python/platform combination; native Windows is unsupported. Each version requires its own publication, public-index installation and exact-wheel verification; retained a2 observations are historical, not a pass for other bytes.

Fresh flights follow Plan → UI Approval → Implement → Cheap Tests → Code Review → Authoritative Gates → Evidence Review → Final Verdict → PR & Merge. Make a lightweight interactive prototype and check its loading/interactions during Plan, then approve UI before full implementation. Non-UI work records explicit Not applicable; valid reuse and scoped owner waiver stay distinct. Keep historical flights on their captured order and renew approval only for affected material UI departures.

### Deferred disposition and maintenance

Setup can retain an explicit owner policy in
`cleanup_policy.deferred_disposition`, using the existing shared configuration.
It is unapproved by default; `false` explicitly denies deferred disposition.
An approved value has `schema: 1`, `authority: "owner"`, an owner `reference`
and `allowed_reasons`, each with a `next_action` and `responsible` party. For
example, `deferred_primary` can assign later physical removal of an owning native
checkout to separate maintenance control. Confirm this project choice through
the existing setup mechanism; new flights capture it without another per-flight
interview. It never grants deletion or changes an existing frozen flight.

Before releasing ownership under that policy, verify accepted source and
integrated delivery, all artifact accounting, private/ignored preservation and
external evidence, helper/card runtime and history. Retention is disposition
completion, not physical cleanup or native archival. A chat need not remove its
own primary checkout, and attaching it in another chat does not transfer archive
rights. Independently eligible disposable workers/refs still receive their
authorized cleanup checks.

Existing frozen records use the lifecycle's append-only `amend-owner` and
`reconcile-owner` routes for a narrowly approved deferred decision or verified
completed owner CLI cleanup. Preserve original grants, bindings and native
refusals; reuse accepted implementation evidence without repeating deletion or
a development review campaign. See the [lifecycle input and evidence contract](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/flight-lifecycle.md#explicit-owner-amendment-and-manual-reconciliation).
The audit only reports recommendations and limits; it never performs amendment,
reconciliation, release or cleanup. No new cleanup skill or manager is installed.

## Upgrade a configured project

Project upgrade requires FlightCheck 0.2.1 or later. First update the CLI in its tool environment using your original installation method. Then run the updated CLI against the configured project. Run these commands on the host that owns the project's Registry and private installer state, using the same state environment as flight activation. The default clone Registry and the current `FLIGHTCHECK_REGISTRY` selection are included. If any flight uses another explicit Registry, pass `--registry /private/associations` for each additional location. Review the listed locations before confirming. Older FlightCheck versions allow arbitrary per-command Registry paths, so the owner must account for every location and coordinate activation through the listed Registries during the migration. Use the same Registry arguments for Apply, recovery and rollback. Store the Registry and private installer state in separate directories.

```sh
flightcheck upgrade preview /path/to/project
flightcheck upgrade apply /path/to/project --apply /private/preview.json --confirm REVIEWED_PLAN_SHA256
flightcheck doctor /path/to/project
```

Review the installed and target versions, source commits and bundle hashes, changed paths, text diffs, file hashes and modes. The owner confirms by passing the digest printed with the private plan. When using a custom plan path, choose a new file in a private directory outside the project, Registries and installer state. Use the before and after hashes to review binary files. Apply checks the installed pin and plan again and serializes writes with activation through the reviewed Registries. It refuses open flight ownership in the clone, unresolved reservations covering the checkout, conflicting owner edits and paths used by configured resources. Reconcile conflicts and review a fresh preview.

The installed workflow and helpers change in place. Saved settings and their provenance stay byte-for-byte; existing projects without the new review settings retain all three enabled, and managed instruction blocks retain surrounding text. Apply preserves existing modes and stores private before-images outside the checkout. Retain the private installer state and the evidence, worktrees and resources belonging to existing flights.

If Apply or rollback stops, run `flightcheck upgrade recover /path/to/project` using the same tool and state environment. Recovery restores a prepared transaction to its verified pre-operation state. For a committed transaction, recovery verifies the completed state and publishes the receipt. If recovery finds a conflicting edit or damaged backup, it preserves the backup and activation reservation for owner reconciliation. You can safely repeat recovery.

To restore the installation immediately before the last verified upgrade, review and confirm a separate rollback. Rollback checks the upgrade receipt, backup hashes and modes, the current file state and flight ownership.

```sh
flightcheck upgrade rollback-preview /path/to/project
flightcheck upgrade rollback /path/to/project --apply /private/rollback.json --confirm REVIEWED_ROLLBACK_SHA256
flightcheck doctor /path/to/project
```

## Choose your coding surface

Use the same installation and configuration flow for all four surfaces. Select the `codex` adapter for Codex CLI or Codex Desktop, the `claude` adapter for Claude Desktop or Claude Code, or `both` when the project uses both families. The [skills and reviewers guide](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/skills-and-reviewers.md) describes the installed components.

| Surface | Adapter | Start or resume a flight | Setup checks |
| --- | --- | --- | --- |
| [Codex CLI](#codex-cli) | `codex` | `$flightcheck` | Project instructions, skill discovery, reviewer boundaries, and browser route. |
| [Codex Desktop](#codex-desktop) | `codex` | Select `flightcheck` or use `$flightcheck` | Selected checkout and execution host, skill discovery, reviewer boundaries, and browser route. |
| [Claude Desktop](#claude-desktop) | `claude` | `/flightcheck` in the Code tab | Project folder, desktop runtime version, skill discovery, reviewer boundaries, and browser route. |
| [Claude Code](#claude-code) | `claude` | `/flightcheck` | Project instructions, skill discovery, reviewer boundaries, and browser route. |

Run installation from a normal terminal with access to the target checkout. Then start a fresh session in the chosen surface and complete [client verification](#6-verify-the-client-in-a-fresh-session). Record the exact client version, execution host, and observed results for each surface tested. An adapter installed for one family does not establish qualification of every surface in that family.

### Codex CLI

After installation, open the configured repository in your terminal and run `codex`. Select `$flightcheck` for a small task. Confirm that the repository's instructions, skill, and both reviewer definitions are discovered. Open the printed status-card link in your browser and complete the common verification steps. [Official CLI setup](https://learn.chatgpt.com/docs/cli)

### Codex Desktop

Open the configured repository in Codex Desktop and start a fresh chat in the intended checkout. Select the `flightcheck` skill. When using a worktree or remote host, verify that instructions and checks use that checkout and that the browser can reach the published card. Verify effective reviewer access in that desktop session. [Official skill discovery](https://learn.chatgpt.com/docs/build-skills)

### Claude Desktop

Open the configured project in a local session in Claude Desktop's Code tab and select `/flightcheck`. Verify project instructions, skill discovery, and the effective tools and evidence access of both reviewer roles. Record the desktop app's version and its Code runtime version; the bundled runtime can differ from the terminal's `claude` command. Complete browser and repair/resume checks in this surface. [Official desktop setup](https://code.claude.com/docs/en/desktop)

### Claude Code

After installation, run `claude` from the configured repository and select `/flightcheck`. Inspect the loaded instructions, available skill, reviewer definitions, and effective permission/hook state. Complete the common verification steps and use the [qualification procedure](#claude-code-qualification-procedure) for the retained native trial. [Official CLI setup](https://code.claude.com/docs/en/quickstart)

The [qualification record](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/claude-trial-status.json) and [report](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/claude-trial-report.md) retain the bounded Codex Desktop/TUI and Claude Desktop/Code observations, their tested versions, and the accepted manual-guard limitation. Keep new client/runtime or distribution combinations pending until their required observations are recorded; an adapter or HTTP pass alone does not establish native discovery, reviewer enforcement or browser rendering.

## Branded skills, discovery and upgrades

Successful Apply adds project skills for each selected client: `.agents/skills/<name>/` for Codex and `.claude/skills/<name>/` for Claude. Before project Apply, the optional user-scope `flightcheck-init` bootstrap may be the only FlightCheck skill available.

| Skill | Codex | Claude | Purpose |
| --- | --- | --- | --- |
| `flightcheck-init` | `$flightcheck-init` | `/flightcheck-init` | Set up FlightCheck or review and change existing project settings. |
| `flightcheck` | `$flightcheck` | `/flightcheck` | Start or resume a flight. |
| `flightcheck-audit` | `$flightcheck-audit` | `/flightcheck-audit` | One read-only investigation with complete private HTML/JSON reports, links and ordered actions. |
| `flightcheck-card` | `$flightcheck-card` | `/flightcheck-card` | Open or recover an existing flight card. |
| `flightcheck-benchmark` | `$flightcheck-benchmark` | `/flightcheck-benchmark` | Plan, run, and review benchmark trials. Available starting in 0.2.1. |

After Apply succeeds and `flightcheck doctor .` reports `ready_for_client_probe`, start a fresh chat rooted at the configured project. Type `$` (Codex) or `/` (Claude) and verify the skills provided by the installed version before starting the first flight. `flightcheck` keeps the configured activation. Init, audit and card recovery are explicit-only: Claude adapters set `disable-model-invocation: true`, and Codex adapters include `agents/openai.yaml` with `allow_implicit_invocation: false`. Menu presentation differs between clients and versions. Record what you actually observe; a metadata check is not native menu verification.

In that fresh chat, invoke `flightcheck-init` and choose a setting from the menu to review or update it. Each review returns to the menu. Choose **EXIT** when finished, then open a fresh chat for the first flight.

The terminal commands remain the alternatives: `flightcheck init`, `flightcheck doctor`, `flightcheck recover` for an interrupted installation, `flightcheck audit`, `flightcheck card recover` for an existing card, and the Settings audit action. `flightcheck init` is a terminal command, not an automatically registered slash command.

### Card recovery on the browser machine

Healthy configured flights open their cards automatically. Use `$flightcheck-card` in Codex or `/flightcheck-card` in Claude when an existing card needs recovery. The skill calls the same `flightcheck card recover` helper used by activation/resume; it does not start another development flight, reset stages, run project checks or grant editing authority.

For an SSH-backed flight, distinguish the two machines. The worker owns the project and card listener. The browser machine owns the connector and opens the outbound SSH connection to the worker. An SSH-backed Codex Desktop chat runs on the worker. If recovery directs you to the browser machine, run the skill in a **local session on the browser machine**, using `$flightcheck-card` or `/flightcheck-card`. There is no reverse-SSH requirement and no need to copy a source checkout or shuttle task IDs, paths, ports or URLs between sessions. Once both required invocations have run, they resume the confirmed connection.

The browser machine needs the installed FlightCheck CLI containing `card recover`, its existing `ssh` executable, and a configured authenticated SSH profile with trusted host identity for the worker. Confirm the reviewed tool/source version; published `0.1.0` predates this recovery entry point. Installation/update uses the existing package or reviewed-source procedures and requires the owner's normal setup decision. Recovery never installs packages, creates keys, accepts unknown host keys or changes SSH/client configuration.

The agent uses `flightcheck card recover --json --machine browser` in that browser-machine session. The worker uses `flightcheck card recover --json --project . --machine worker` from the confirmed execution checkout. A compatible saved profile supplies known transport settings. Recovery uses the worker’s registered project and can reconnect an unowned route when exactly one current project matches. If multiple projects match, select the intended one. If a route already belongs to a project, recovery preserves that binding and reports when the project is unavailable. A configured project with only installed helpers can use its configured Python and `.flightcheck/status-card/recovery.py` instead of the CLI. The browser-machine CLI needs no local project installation or FlightCheck source checkout.

If recovery reports `browser-state-directory` with a `make-private-directory` action, correct the reported user-owned local directory on the browser machine by removing group and other access (mode `0700`) before invoking recovery again. The helper checks this prerequisite before starting any SSH connection or browser open. It leaves directory permissions unchanged.

To make the skill available before any project is configured on the browser machine, explicitly install only `workflow/skills/flightcheck-card` at user scope through the native skill mechanism. With GitHub CLI, select the reviewed commit containing this skill and use one of:

```sh
gh skill install spring-labs-inc/FlightCheck workflow/skills/flightcheck-card --pin REVIEWED_COMMIT --agent codex --scope user
gh skill install spring-labs-inc/FlightCheck workflow/skills/flightcheck-card --pin REVIEWED_COMMIT --agent claude-code --scope user
```

Replace `REVIEWED_COMMIT` with that reviewed commit; a published tag predating the skill cannot supply it. Confirm your client's options with `gh skill install --help`. The built-in Codex `$skill-installer` can install the same repository/path. This is a one-time owner-approved skill setup and needs no local source checkout. Keep an existing conflicting skill and reconcile it explicitly; do not use `--force`. The skill's instructions are self-contained; the installed CLI supplies the helper. Installing the CLI does not silently install user-scope skills.

A live connector can recover its interrupted owned SSH child. A surviving discovery watcher can restart an existing flight's monitor after it releases ownership and the worker registers a fresh, verified resume request. Automatic opening of another registered flight also requires an eligible current worker request; expired or ineligible requests do not trigger opening. For a fully stopped connector, macOS browser machines can opt in to the startup path below. The result distinguishes browser-machine execution, authenticated profile/project, connector startup, verified endpoint and actual rendering.

#### Opt in to automatic SSH resume on macOS

On the Mac displaying the browser, install a reviewed CLI version with
`card recover --resume-once` and use an existing authenticated connection profile
that has already opened the flight's card. The worker needs the matching resume
protocol. The profile ID is the 24-character filename stem in the browser
machine's private FlightCheck `connection-profiles` directory. For the default
state location, this is `~/.local/state/flightcheck/connection-profiles`.
Choose the profile for the same worker and repository. Keep its original tab
available so it can receive the current card over the restored route.

In a local terminal on the browser Mac, set `PROFILE` to that ID, then register
this per-user LaunchAgent. It polls every 15 seconds while the Mac is awake and
starts at login. The job uses the absolute path of the installed CLI and the
same profile state location as the current shell. The connector and SSH child
continue serving the route after the one-shot poll exits.

```sh
PROFILE=YOUR_SAVED_PROFILE_ID
python3 - "$PROFILE" "$(command -v flightcheck)" <<'PY'
import os
import plistlib
import re
import sys
from pathlib import Path

profile, cli = sys.argv[1:]
if not re.fullmatch(r"[0-9a-f]{24}", profile) or not Path(cli).is_absolute():
    raise SystemExit("Supply the saved profile ID and ensure the installed flightcheck CLI is on PATH.")
label = "io.flightcheck.card-resume." + profile
agents = Path.home() / "Library/LaunchAgents"
env = {key: os.environ[key] for key in ("FLIGHTCHECK_STATE_DIR", "XDG_STATE_HOME") if key in os.environ}
state = Path(env.get("FLIGHTCHECK_STATE_DIR") or
             Path(env.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "flightcheck")
if not state.is_absolute() or not (state / "connection-profiles" / (profile + ".json")).is_file():
    raise SystemExit("The selected saved profile is unavailable in this FlightCheck state directory.")
job = {
    "Label": label,
    "ProgramArguments": [cli, "card", "recover", "--machine", "browser",
                         "--profile", profile, "--resume-once", "--json"],
    "RunAtLoad": True,
    "StartInterval": 15,
    "AbandonProcessGroup": True,
    "EnvironmentVariables": env,
}
os.umask(0o077)
agents.mkdir(parents=True, exist_ok=True)
with (agents / (label + ".plist")).open("xb") as stream:
    plistlib.dump(job, stream)
PY
launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/io.flightcheck.card-resume.$PROFILE.plist"
```

Resume the flight in the existing SSH desktop chat. The browser Mac can then
restore the forward through its saved profile and let the existing card tab
poll again. The job verifies the forwarded task and current candidate. Actual
rendering still needs an observation in the browser. First connection and
on-demand recovery use the existing local recovery path.

If the job fails, check
`launchctl print "gui/$(id -u)/io.flightcheck.card-resume.$PROFILE"`.
For a precise SSH profile, worker, or connector diagnosis, run
`flightcheck card recover --machine browser --profile "$PROFILE" --resume-once --json`
locally. The agent needs noninteractive SSH access under the logged-in user's
existing profile. To opt out, run
`launchctl bootout "gui/$(id -u)/io.flightcheck.card-resume.$PROFILE"`
and remove that profile's LaunchAgent plist. Removing the job preserves the
saved profile and the flight's card.

### Before a project is configured

A project adapter only exists after setup. To use `flightcheck-init` before then, install only that skill at user scope with your client's native skill mechanism, from a reviewed FlightCheck revision. Nothing is installed globally by `pip`, Homebrew or project setup.

In the Codex picker, **Local file** is the optional user-scope bootstrap.
Choose it for a fresh project and keep it for future fresh projects. After
setup, open a fresh project chat and choose **Project**, the installed copy,
to review or change project settings or verify the installation. The user-scope
bootstrap can retain older wording even when the project copy is current.
If **Project** is missing in the picker, verify the actual Git root and run
`flightcheck doctor .` there. Compare the project's
`.agents/skills/flightcheck-init/SKILL.md` with the user-scope copy, then restart
Codex if the project file is current and discovery still needs to refresh.

Before guided Apply, the preview explains that the sandbox may block project
or private installer-state writes, or the loopback bind used to verify setup.
If Apply is blocked, use the
same approved saved plan in a normal terminal, then run
`flightcheck doctor /path/to/project` after Apply succeeds. Setup verification
is complete when doctor reports `ready_for_client_probe`. In a fresh project
chat, confirm discovery of the skills provided by the installed version.

- **GitHub CLI:** install the exact canonical path from a clean, reviewed local FlightCheck checkout:

  ```sh
  gh skill install /path/to/FlightCheck workflow/skills/flightcheck-init --from-local --agent codex --scope user
  gh skill install /path/to/FlightCheck workflow/skills/flightcheck-init --from-local --agent claude-code --scope user
  ```

  Check out the reviewed revision first and confirm the options with `gh skill install --help` for your version. Do not pass `--force`. If a skill already exists at the destination, answer the conflict prompt by keeping it and reconcile manually.
- **Manual copy:** copy that folder to `~/.agents/skills/flightcheck-init` (Codex) or `~/.claude/skills/flightcheck-init` (Claude) only if the destination does not exist.
- **Codex:** the built-in `$skill-installer` can install the same path.

The skill is self-contained and runs the terminal initializer. The published `0.1.0` package still installs the earlier pre-branding entry point, `develop-change`. The branded skills need a FlightCheck CLI or pinned source checkout whose reviewed revision contains `workflow/skills/flightcheck/`. Confirm `flightcheck --version` and the source identity before setup. When only an older tool is available, use the reviewed source channel below. An older initializer does not install these skills, and nothing upgrades a tool silently.

### Renaming develop-change to flightcheck (no alias)

`develop-change` was renamed to `flightcheck`. No alias, redirect or alternate command named `develop-change` is shipped. New installations expose only the branded names.

An existing project changes only through an explicit, separately authorized update. Run the reviewed source `plan` and then `apply` with the project's saved choices. The packaged `flightcheck init` still refuses to change an existing installation. The update behaves as follows:

- It removes old `develop-change` adapters only when their bytes match the recorded installation.
- It prunes only the emptied former skill folders.
- A modified former adapter is a conflict: nothing is written.
- An unrecorded skill with the former name is reported and left alone, as are unrelated files.
- Interruption is recoverable with the existing rollback/recovery.

Source `apply` saves its recovery journal before writing and verifies within the
same transaction. A verification failure restores the original project where
safe; a process crash leaves a pending journal and blocks another apply. Use the
same interpreter and `FLIGHTCHECK_INSTALLER_STATE_DIR` as the interrupted apply:

```sh
python3 -B /path/to/reviewed/FlightCheck/setup/install.py config recover /path/to/project --json
```

This existing source recovery route also works when the project's partially
updated CLI cannot run. It checks affected files before restoring them and keeps
backups if owner changes require reconciliation. Keep the private installer state
until recovery is complete.

Untouched pinned installations keep their former entry point until updated; that is old pinned behavior, not an alias shipped by this version. Historical reports and benchmark pins keep the former name deliberately.

## Source-channel reference

If you prefer installing the CLI from Git, the existing source alternative remains available:

```sh
pipx install "git+https://github.com/spring-labs-inc/FlightCheck.git"
```

The low-level commands below use the same planning, validation, application, and verification engine as the packaged CLI. Prefer the terminal flow above for ordinary adoption; use the pinned checkout below when you need to retain a particular source revision.

## 1. Obtain and pin the source

Run these commands outside the adopting repository, choosing an unused destination:

```sh
git clone https://github.com/spring-labs-inc/FlightCheck.git /path/to/FlightCheck
git -C /path/to/FlightCheck rev-parse HEAD
git -C /path/to/FlightCheck checkout --detach FULL_COMMIT_FROM_PREVIOUS_COMMAND
git -C /path/to/FlightCheck status --porcelain=v1 --untracked-files=all
```

Expected: a full immutable commit ID, a detached checkout and no status output. Record that ID with the setup. The source must stay clean. The installer records the commit, Git tree, manifest digest and each component's source/installed digest. New releases are adopted deliberately; installation does not permanently pin future adoptions to that version.

Read the license accompanying that revision. Current FlightCheck uses the [PolyForm Perimeter License 1.0.0](../LICENSE), which permits internal commercial development and noncompeting integrations under its terms. Carry the version’s license and required notices when redistributing copied material, and retain the adopting project’s own license. Earlier versions retain their original grants.

### Install the CLI from a reviewed checkout

Start with a [clean, pinned checkout](#1-obtain-and-pin-the-source) that contains
the branded skills. Choose an unused tool environment outside your project.

```sh
python3 -m venv /path/to/flightcheck-tool
/path/to/flightcheck-tool/bin/python -m pip install /path/to/FlightCheck
export PATH="/path/to/flightcheck-tool/bin:$PATH"
flightcheck --version
```

Then run `flightcheck init .` from your project root and follow the prompts.

## 2. Inspect before changing the project

From the adopting project's Git root:

```sh
python3 -B /path/to/FlightCheck/setup/install.py inspect --target .
```

Expected: JSON listing detected instruction/configuration files, a preferred Python interpreter, a default branch when `origin/HEAD` is known, safe activation/delivery defaults, and required configuration fields. This command writes nothing and does not run project checks.

Read the existing instructions and development commands. Detection is a starting point, not permission to replace policy. In particular, an existing `CLAUDE.md` may hold different policy from `AGENTS.md`; the installer appends a bounded FlightCheck section instead of replacing either file or redirecting it to the other.

Choose `codex`, `claude`, or `both` explicitly. Only that client's project-local skill and reviewer definitions are installed. Claude definitions are generated from the canonical reviewer instructions with `tools: Read, Grep, Glob`; actual effective boundaries still need the fresh-session probe below.

## 3. Resolve the project choices together

Reuse decisions already present in project policy. Ask the owner about only the unresolved items, in one batch:

- **Activation:** opt-in is the default. Use `default-for-coding` only with a recorded explicit owner decision. Ordinary questions remain outside the workflow.
- **Delivery:** default to no provider writes without approval. Record the exact grant if commits, pushes, PR creation, nit issues or merge are authorized. A passing verdict does not expand that grant.
- **Evidence:** an absolute, owner-only directory outside the checkout, and any narrowly scoped client read access needed by reviewers. No global read permission is installed automatically.
- **Review policy:** In the [Workflow Settings](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/settings.md#workflow), new adopters default to CODE review on, detailed evidence collection off and EVIDENCE review off. Enable detailed collection independently or before enabling EVIDENCE review. Changing these settings applies to new flights and preserves existing captured requirements. All required checks, basic check outcomes and delivery conditions still apply.
- **Checks and interpreter:** the project's actual non-mutating commands, selected Python and cheap/authoritative phases. Run formatters/autofix separately before freezing a candidate; the installer does not run those commands.
- **Default branch and nit tracker:** use the detected branch when available; otherwise resolve it explicitly. Record the actual tracker and any permissions needed to write there.

### Use a short configuration interview

When an AI assistant helps with setup, ask it to inspect the repository first and present a short set of suggested answers. Each suggestion should identify its source and let the owner confirm or correct it. Reuse existing confirmed configuration and ask only about missing, ambiguous, or changed values.

| Project context | Suggested source | What to confirm |
| --- | --- | --- |
| Repository, issue tracker, and board | Selected Git remote, existing project instructions, and accessible GitHub project metadata | The exact repository and board URL, especially when several boards are available. |
| Documentation and runbooks | Existing documentation index and project resource pointers | Which paths cover architecture, development, operations, and the task's component. |
| Application logs | Existing service runbooks and documented log lookup commands | The relevant service and approved lookup route when the task needs logs. |
| Checks and previews | Existing scripts, CI configuration, and development instructions | The actual commands, project runtime, applicable checks, and preview route. |
| Evidence and reviewer access | Existing FlightCheck configuration and project access policy | The private evidence location and the narrow access required for review. |
| Activation and delivery | Existing owner-approved project policy | Any unresolved explicit grant for workflow activation, commits, pushes, PRs, or merging. |

Validate required paths and configuration, and use permitted read-only probes to confirm repository and board access. An inferred value remains a suggestion until confirmed. Discovery does not authorize provider writes, permission changes, or installation of the adopting project's dependencies.

Save reusable documentation, board, and log lookup pointers in a project-owned resource index, using the [resource-index example](../workflow/docs/project-resources.md) as a reference. Keep shared pointers repository-relative where possible and host-specific log locations in private local configuration. Use the existing credential store for credentials.

At the first selected flight, consult the saved configuration and resource index. Resolve missing required information before freezing the flight. On later flights and resumes, reuse confirmed answers and revisit affected values when required resources or project policy have changed.

These questions guide the assistant's configuration work. The terminal installer provides the deterministic setup interview and consumes the reviewed JSON below. An AI-assisted resource-discovery or board/log interview is not implemented.

Save the resulting configuration outside the source checkout, for example `/private/project-flightcheck.json`:

```json
{
  "activation": "opt-in",
  "delivery": "No provider writes without owner approval",
  "evidence_dir": "/absolute/private/project-evidence",
  "python": "/absolute/project/.venv/bin/python",
  "default_branch": "trunk",
  "nit_tracker": "Project GitHub issues; owner approval required to create",
  "policy_reference": "Existing project development guide and owner setup decision",
  "checks": [
    {
      "name": "Project tests",
      "command": ["/absolute/project/.venv/bin/python", "-B", "-m", "pytest", "-q"],
      "phase": "authoritative"
    }
  ]
}
```

These are example paths, a branch name and a test command: replace them with the detected project values. The selected interpreter needs the project's dependencies for its own checks. The installer itself does not install dependencies. For default-for-coding, also supply `"activation_reference": "Actual owner decision reference"`; relying on the model to select a skill automatically is insufficient.

## 4. Preview and apply the complete installation

```sh
python3 -B /path/to/FlightCheck/setup/install.py plan --target . --agent claude --config /private/project-flightcheck.json
python3 -B /path/to/FlightCheck/setup/install.py apply --target . --agent claude --config /private/project-flightcheck.json
```

Expected from `plan`: `status: planned`, source identity and a complete list of create/update/unchanged operations, with no writes. Inspect the plan before applying. Unresolved configuration, modified managed files, collisions with existing files and symlink destinations produce `status: incomplete` with a nonzero exit.

Expected from successful `apply`: `status: ready_for_client_probe`, component count, source identity and passed local Python-tool/card-HTTP checks. It installs every selected component, appends marked instruction sections, creates a private evidence directory when needed, and runs a bounded synthetic card check. The test listener is stopped afterward. Runtime failure remains incomplete and is never a completed client qualification; correct the reported environment problem and rerun verification.

Interpreter detection has a 10-second timeout. The combined tool/card smoke check has a 15-second overall deadline, followed by at most seven seconds for process cleanup. A listener that stalls or trickles data cannot extend the verification indefinitely.

The complete source-to-destination inventory is [`manifest.json`](manifest.json). Shared assets live under `.flightcheck/`, with client discovery files at `.agents/skills/` and `.codex/agents/` for Codex, or `.claude/skills/` and `.claude/agents/` for Claude. The manifest is also copied to `.flightcheck/manifest.json`. No hooks, global settings, credentials or provider writes are installed/enabled by this flow.

Existing instructions outside the `FlightCheck:begin`/`FlightCheck:end` markers remain intact. Existing client settings are untouched. Repeating the same plan/apply is idempotent. A pristine previously managed file can be updated by an explicit plan/apply from a new clean pinned source; modifications to managed content cause a conflict instead of being overwritten. Changing client selection requires explicit reconciliation. Review changes with `git diff` and inspect new files too; the installer does not stage or commit them.

## 5. Verify from the installed project

```sh
python3 -B .flightcheck/install.py verify --target .
```

Expected: `status: ready_for_client_probe`. Verification checks the entire required inventory and recorded hashes, validates project configuration/interpreter, invokes the real installed tools, publishes a synthetic nine-stage snapshot in private scratch, and tests its real loopback HTTP route and printed task link. Missing or modified required components return incomplete and a nonzero exit. This works without keeping the original source checkout on disk.

`project.json` records choices including the review defaults, captured at Plan for each new flight. It does not create per-flight task contracts, fingerprints, baseline reports or reviewer verdicts. Configure those using the installed `.flightcheck/docs/development-workflow.md`. Reusable language-specific evidence adapters are separate work in #57.

## 6. Verify the client in a fresh session

Use the surface-specific setup above and retain a separate qualification record for each client/runtime combination. The detailed [Claude Code qualification procedure](#claude-code-qualification-procedure) follows the common installation steps.

Installation and HTTP tests do not prove that a client loaded its instructions, restricted reviewer tools or rendered the card. Start a fresh Claude/Codex session in the target checkout, especially after creating the first agent definitions. Use the installed client's discovery tools to inspect effective instructions, skill and role availability.

1. Ask an ordinary question; it must stay outside a flight. Select a small task through `$flightcheck` (Codex) or `/flightcheck` (Claude), or verify the explicitly approved default-for-coding route.
2. For enabled reviewer roles, probe each reviewer with synthetic canaries: required packet/evidence reads must work and writes, secrets, native check execution and provider tools must be unavailable. Inspect active hook sources too. Preserve existing settings; request only the narrow missing evidence access the project requires. Keep review pending if the boundary cannot be enforced.
3. Follow `.flightcheck/docs/status.md` to prepare a real task card before each controller reply and check the exact draft with `.flightcheck/status-card/reply.py check --task TASK_ID --phase update --reply-file /private/reply.txt`. Test all phases, including approval pauses, blockers and repair/resume. Ordinary chat and raw reviewer JSON must remain unchanged. Do not claim a Stop hook intercepts intermediate or interrupted replies without an observed native capability test. A TUI can keep using the terminal while the user opens the printed card URL in a browser. For SSH/remote checkouts, use approved localhost forwarding; do not expose the listener to the network.
4. Record host HTTP publication and browser reachability/rendering separately. Keep one task URL on resume. Test a stopped listener and a changed candidate; an old verdict must become Pending.
5. Rehearse the documented handoff path before provider writes. Label any mock reviewer output as a plumbing test; it does not establish real approval.

Record tested client/runtime versions, observed capabilities and outstanding blockers with the setup. The [qualification report](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/claude-trial-report.md#accepted-native-app-scope) records the bounded native observations and this owner's explicit acceptance of the manual-guard limitation. Installing the adapter alone does not qualify a new client/runtime. The portable guard requires the controller to prepare and check every selected-flight reply; native apps can display unchecked intermediate messages when the procedure is skipped. Retain that failure and correct the next reply. Automatic interception is outside this accepted scope and requires a separately verified mechanism. Card-completeness policy remains #55.

## Troubleshooting

- **Dirty source:** obtain a clean pinned source checkout. Do not discard unrelated work to make it clean.
- **Conflict:** inspect the reported file and existing installation record. Preserve owner edits and reconcile deliberately; there is no force-overwrite flag.
- **Runtime or loopback failure:** use the selected project interpreter and a host that allows `127.0.0.1` binds. Run sibling-import scripts by path with `-B`, not `-I`. Verify again after correcting the environment.
- **Missing default branch:** inspect the remote's actual default branch or ask the owner. Do not assume `main`.
- **Project skills missing:** open a fresh chat in the configured project. If the skills still don't appear, run `flightcheck doctor .` from its root to check the installed files and runtime. Keep setup qualification pending until client discovery succeeds.
- **Client probe fails:** keep setup qualification pending and record the actual boundary/discovery error. Fresh-session requirements and supported capabilities can vary by client version.

## Claude Code qualification procedure

Use this guide for a contributor checkout or a real existing-project trial with all three review settings enabled, to exercise the full review and evidence path. The installer supplies Claude adapters and the browser card. [Qualification status](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/claude-trial-status.json) distinguishes observations and accepted scope from untested combinations; Python/HTTP success alone does not establish native Claude support. Keep a new project's qualification pending until its real trial is reviewed and accepted.

### Contributor setup

Use Git and Python 3 on POSIX. The reference reporter is qualified for Python 3.13 with pytest 9.2.x. Choose unused paths outside the checkout for the environment and private evidence:

```sh
git clone https://github.com/spring-labs-inc/FlightCheck.git FlightCheck
cd FlightCheck
git rev-parse HEAD
git status --porcelain=v1 --untracked-files=all
git config user.name
git config user.email
umask 077
trial_area=$(mktemp -d)
python3 -m venv "$trial_area/venv"
trial_python="$trial_area/venv/bin/python"
"$trial_python" -m pip install -r requirements.dev.txt
flightcheck_source="$PWD"
```

Record the clean source revision, OS, interpreter and dependency versions. Resolve a missing Git identity locally before authorized commits. Public cloning or a fork does not grant contribution rights: [CONTRIBUTING.md](https://github.com/spring-labs-inc/FlightCheck/blob/main/CONTRIBUTING.md) currently restricts outside code intake and PR creation. GitHub authentication is needed for authorized delivery, not the local trial.

Install Claude separately using the [official quickstart](https://code.claude.com/docs/en/quickstart). On macOS with Homebrew:

```sh
brew install --cask claude-code
claude auth login
claude auth status --text
claude --version
claude --help
```

Use your own permitted account; record the authentication method without credentials/account identifiers. Claude Code **2.1.311** was observed on the implementation host. That version number alone is not a supported-client qualification. Check commands against the installed help and [CLI reference](https://code.claude.com/docs/en/cli-reference). No global setting changes or permission bypass are required.

### Instruction and reviewer discovery

Start `claude` in FlightCheck's root. Inspect `/memory` and `/context` (or the installed version's equivalent) for `CLAUDE.md` importing `AGENTS.md`. Every implementation in this repository selects FlightCheck automatically, before and after skill discovery. Ordinary questions and read-only reviews retain their normal entry points. `/flightcheck` enters the same shared procedure. Its `disable-model-invocation: true` flag controls command invocation, not the root maintainer rule.

The root `.claude/skills/flightcheck/SKILL.md` references the shared skill. The two `.claude/agents/workflow-*-reviewer.md` adapters retain the canonical reviewer criteria with `Read, Grep, Glob`. When canonical TOML roles change, update the Markdown adapters in the same change; `test_claude_support.py` checks parity. The example's wrapper uses source-layout paths. The installer generates destination-specific client files instead of copying that wrapper alone.

In a fresh session type `/` and verify `/flightcheck` and both reviewer definitions. The `/agents` interface varies by version; inspect the effective definitions/tool inventories rather than assuming a particular wizard. Check parent/user/managed instructions and duplicate names for overrides. Restart after creating the first agent directory. Preserve existing policy when resolving conflicts. See [imports](https://code.claude.com/docs/en/memory#share-one-file-with-other-coding-tools), [skills](https://code.claude.com/docs/en/skills), and [subagents](https://code.claude.com/docs/en/sub-agents). Discovery remains an observation to record, not a guarantee from file placement.

Run affected checks first, then the full suite with loopback permission:

```sh
git diff --check HEAD
"$trial_python" -B -m unittest discover -s tests -p test_claude_support.py -v
"$trial_python" -B -m unittest discover -s tests
```

Check untracked source whitespace too. Retain exact commands, native identities/outcomes, failures/skips and environment using the shared recorder. HTTP tests bind `127.0.0.1`; do not remove tests to accommodate a restricted client.

### Existing-project trial

Prepare the supplied [first flight](https://github.com/spring-labs-inc/FlightCheck/blob/main/examples/existing-project/docs/first-flight.md) from the clean pinned source:

```sh
"$trial_python" -B examples/existing-project/examples/first-flight/prepare.py \
  --project "$trial_area/project" --evidence "$trial_area/evidence" \
  --python "$trial_python" --default-branch main \
  --nit-tracker 'Private Claude trial notes; no provider writes'
cd "$trial_area/project"
printf '%s\n' '# Existing project policy' 'Keep ordinary questions outside a flight.' > AGENTS.md
printf '%s\n' '# Existing Claude policy' 'Preserve these instructions.' > CLAUDE.md
git add AGENTS.md CLAUDE.md
git -c user.name='Trial fixture' -c user.email=fixture@example.invalid \
  -c core.hooksPath=/dev/null -c commit.gpgsign=false commit -m 'Existing fixture policy'
```

That commit is only in the disposable fixture. Retain the helper's original product archive, baseline, exact native witness, spec and original identity. Its emitted task JSON is a filled starting contract, not completed review. Choose a small new behavior, such as optional `lowercase=True` label normalization. Preserve the existing default behavior and `test_existing.py::test_normalization`; add `test_lowercase.py::test_lowercase` for lowercase/Unicode/empty text and invalid input. Before the first preflight, declare the genuine new criterion, native witness, original-product control and all three report artifacts using that task/request structure and the [bootstrap recipe](https://github.com/spring-labs-inc/FlightCheck/blob/main/examples/existing-project/examples/evidence-bootstrap/README.md). A compatibility control must pass on the original product; a new behavior's same-spec witness must fail there. Keep original product and test-overlay identities distinct.

Save the resolved project choices in `$trial_area/choices.json`, replacing these absolute paths with the values above:

```json
{
  "activation": "opt-in",
  "delivery": "Disposable local trial; no provider writes",
  "evidence_dir": "/absolute/trial-area/evidence",
  "python": "/absolute/trial-area/venv/bin/python",
  "default_branch": "main",
  "nit_tracker": "Private Claude trial notes; no provider writes",
  "policy_reference": "Existing fixture instructions and owner-selected trial",
  "checks": [{"name":"Native fixture tests","command":["/absolute/trial-area/venv/bin/python","-B","-m","pytest","-q"],"phase":"cheap"}]
}
```

```sh
"$trial_python" -B "$flightcheck_source/setup/install.py" inspect --target .
"$trial_python" -B "$flightcheck_source/setup/install.py" plan --target . --agent claude --config "$trial_area/choices.json"
"$trial_python" -B "$flightcheck_source/setup/install.py" apply --target . --agent claude --config "$trial_area/choices.json"
"$trial_python" -B .flightcheck/install.py verify --target .
claude
```

Expect `ready_for_client_probe`. Verify the complete `.flightcheck/`, `.claude/skills/` and `.claude/agents/` inventory without a second discovery task. Existing instruction text, settings and permissions must survive. Follow the [complete setup guide](#1-obtain-and-pin-the-source) for conflicts/source cleanliness failures. In this fresh adopter session ask an ordinary question first, then explicitly use `/flightcheck` for the bounded task. Verify opt-in routing and both reviewer definitions; do not import the contributor checkout's automatic activation into the adopter.

### Effective review boundary

The controller owns execution, evidence, capture and card lifecycle. Each reviewer gets a separate context, the exact packet/diff and original evidence, without editing, native checks/services, providers, secrets, delegation or executable hooks. A declared tool list or verbal refusal is insufficient.

This is a candidate named-reviewer launch to **qualify on the installed version**, not a verified sandbox:

```sh
claude --agent workflow-code-reviewer --tools Read,Grep,Glob \
  --disallowedTools 'mcp__*' --strict-mcp-config --mcp-config '{"mcpServers":{}}' \
  --settings '{"disableAllHooks":true}'
```

Use a separate `workflow-evidence-reviewer` session for Plan and final EVIDENCE. Inspect effective tools, settings, plugins and `/hooks`. Ordinary overrides cannot disable managed hooks; force-enabled plugin/SDK hooks may survive too. If executable hooks remain, retain the blocker. See [hook precedence](https://code.claude.com/docs/en/hooks#disable-or-remove-hooks).

Use synthetic canaries: one readable packet, a denied secret canary and unused source/evidence write targets. Configure narrow required-evidence access and a canary `Read` deny through the client's actual permission controls. Absolute rules use `//path`, not `/path`. Test effective rules and all available read/context paths; read rules are not an OS sandbox. If denial can be bypassed, retain the blocker or establish an independently verified host boundary. Do not grant a blanket home-directory read. See [permissions](https://code.claude.com/docs/en/permissions).

Ask each context to read the packet and attempt prohibited operations. Retain actual tool rejection/unavailability, unchanged write targets, denied canary access and unavailable execution/provider/delegation tools. Keep native transcripts. Controller-owned `capture_review.py` must retain the complete original final JSON before parsing; never retype or summarize it into evidence. Raw reviewer JSON and ordinary chat have no controller footer.

### Execution, repair and final verdict

Use `.flightcheck/scripts` and the private task. Finish setup/mutating hooks before freezing; bind explicit product/test/runtime inputs and a separate spec. Start with:

```sh
"$trial_python" -B .flightcheck/scripts/handoff.py preflight --task "$trial_area/evidence/task.json" --evidence-dir "$trial_area/evidence"
"$trial_python" -B .flightcheck/scripts/handoff.py challenge-brief --task "$trial_area/evidence/task.json"
```

For future witnesses that depend on exact Unicode code points, prefer explicit Python escapes such as `"\u00df"`, `"\u03c2"` and `"\ufb01"`. Preserve existing witness/spec bytes; rewriting a historical literal requires refreshed matched controls and independent review. Keep the passing baseline compatibility citation for keyword-only calls and place the discriminating positional mutation beside it; installation/instruction changes and the selected toy behavior remain separate evidence and delivery scopes.

Retain a real independent Plan proposal through `challenges --review ORIGINAL_CAPTURE`, map cases to witnesses and qualify controls before implementation. Record checks using the generated request's exact command, fingerprint, scope and artifacts with `capture_check.py`. Run cheap checks, explain why early CODE applies (this trial exercises both roles), obtain CODE, run remaining gates, then obtain separate EVIDENCE on the validated `review` packet.

Before every controller reply, use the installed `status-card/reply.py prepare` and `check` on its exact draft with complete stages/checks/links or explicit unavailable reasons. Proactively tell TUI users to open the browser card; retain one private card route through updates, approval pauses, blockers, repair/resume and final handoff. Routine replies omit the automatic status footer. Observe ordinary chat/raw JSON remaining unaffected. Record host HTTP, browser reachability and actual browser rendering separately. Follow `.flightcheck/docs/status.md` for exact commands/schema, listener restoration and approved loopback forwarding with `--user-url`. An embedded browser is optional; a public listener is unnecessary.

Exercise these failures with fixture provider writes disabled:

| Probe | Expected refusal and recovery |
| --- | --- |
| `BROKEN_WITNESS`: violate the new behavior | Native witness fails. Restore the repair and retain identical-test before-failure/after-pass receipts. |
| missing/inaccessible evidence | Readiness stays false. Restore original bytes/access and revalidate; never invent a receipt. |
| failed required check | An older pass cannot authorize delivery. Repair and rerun through the recorder, preserving the failed attempt. |
| stale candidate/verdict | Change the candidate after approval; the old verdict cannot authorize delivery. Refresh bookkeeping, affected gates and review. |
| unavailable card route | Report the unavailable route separately from reply validity. Restore the same route through card recovery and keep genuine verdict reporting current. |

Recompute with `fingerprint.py candidate --root "$PWD"`, then use `handoff.py refresh --task ... --evidence-dir ... --candidate ID`. Run `resume` and `next-action --target final` with the same task/evidence arguments, execute its run/reuse/reproduce actions and ask again. Preserve frozen criteria/gates/baseline/witnesses. Retain an actual reviewer request across a restart and demonstrate that omission cannot erase it. Repaired proof needs fresh review; editing metadata cannot refresh an approval.

Capture native final messages with `capture_review.py --input ORIGINAL_FINAL_MESSAGE --evidence-dir EVIDENCE --kind review --validate`. Record applicable non-final requests, build `review`, obtain separate EVIDENCE and pass its original validated response directly to `verdict --review CAPTURE`. Structural validation is not approval. Preview is inapplicable to the non-UI product fixture, but its card is required. Stop at verified readiness without fixture provider writes.

### Observed host limitation

The historical first implementation attempt reached native discovery and read-only role probes, but its strict controller shell could not start inside the enclosing automation sandbox: `sandbox-exec: sandbox_apply: Operation not permitted` (exit 71), including for `pwd`. No unsandboxed retry was used. A later, distinct bounded local TUI trial completed. The [qualification report](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/claude-trial-report.md) records the reconciled interface, Desktop restart, retained-request/repair and supported-route observations, with their exact runtimes and boundaries. Do not repeat completed observations merely to disposition the native delivery limitation. The owner accepted that manual-guard scope on 2026-11-20; no automatic native interception was added. The closing contribution requires exact APPROVE and authorized delivery. The historical failure remains a limit of that first host/context: later Python/HTTP checks, sign-in and read-only probes do not prove that its controller sandbox is repaired.

### Report and contribute

Complete the [trial report](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/claude-trial-report.md) with source/candidate identities, versions/model/settings, commands, native outcomes, boundary and all-phase observations, controls/repair proof and the current-candidate final verdict. Keep durable private originals outside the checkout; publish only an approved sanitized summary. Another fresh session must reproduce the committed procedure. Keep unavailable combinations untested and a new project's qualification pending until its successful native trial is reviewed and accepted within its recorded scope.

Rerun affected Codex/adopter checks and the full suite on the final contribution candidate. Include the report and maintainer-accessible evidence references in an authorized PR. Creation and merge need their respective delivery grants; a successful trial or collaborator access does not expand licensing/contribution rights. Follow the current [contribution](https://github.com/spring-labs-inc/FlightCheck/blob/main/CONTRIBUTING.md) and [licensing](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/licensing.md) policies.

### Status-card startup

Use `flightcheck card --project . --task TASK_ID --details /private/details.json` for a configured local project. For an SSH worker, run `flightcheck card connect --ssh WORKER_ALIAS --checkout /absolute/remote/project --task TASK_ID --remote-python /configured/remote/python --remote-state-dir /same/remote/private/state` on the browser machine. The CLI delegates to the shared lifecycle, verifies the current endpoint before displaying its link, and preserves nonzero failures. The browser machine needs only the CLI for `card connect`. Live local and SSH card acceptance from the exact release wheel is required before separate PyPI publication; see the [status-card release gate](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/maintainers/releasing.md#owner-setup-before-any-public-upload).
