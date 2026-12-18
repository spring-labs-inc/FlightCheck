# FlightCheck for Codex

This skills-only plugin discovers and prepares the existing FlightCheck workflow in a local Git checkout. Plugin version 0.2.2 targets the separately installed FlightCheck CLI 0.2.2, whose [published release](https://github.com/spring-labs-inc/FlightCheck/releases/tag/v0.2.2) identifies its reviewed source and artifacts. The plugin contains one explicit onboarding skill. The project-local installed instructions, skills, reviewer definitions and configuration govern development flights.

## Install locally

Use a local Codex CLI or ChatGPT desktop Codex session with access to the actual project host, Git and a persistent POSIX Python 3.9+ runtime. Obtain a reviewed checkout of the FlightCheck marketplace repository. From a normal terminal with Codex installed:

```sh
codex plugin marketplace add /path/to/reviewed/FlightCheck
codex plugin marketplace list
```

Codex resolves the marketplace entry from `.agents/plugins/marketplace.json`. In the ChatGPT desktop app, restart if necessary, open Plugins, choose the FlightCheck marketplace, and install FlightCheck. Choose its setup action when ready. A local CLI that offers the `plugin add` and `plugin list` commands can install and inspect the same entry as follows:

```sh
codex plugin add flightcheck@flightcheck
codex plugin list --marketplace flightcheck --json
```

For the CLI, open a fresh session rooted at the intended project and explicitly invoke the plugin's onboarding skill (select `flightcheck:flightcheck-onboarding` from the native skill list). Do not assume that installation proves native discovery, reviewer access, or successful setup.

The plugin never installs the FlightCheck CLI automatically. Follow the terminal-first [setup guide for this release](https://github.com/spring-labs-inc/FlightCheck/blob/v0.2.2/setup/README.md) in the terminal on the project host. For example, a new dedicated tool environment can use the exact published distribution:

```sh
python3 -m venv /path/to/flightcheck-tool
printf '%s\n' 'flightcheck==0.2.2 --hash=sha256:7a2ca7d999662158080c634f464d37ed60903b08376ba3ec409cf57d3257c797' > /path/to/flightcheck-tool/requirements.txt
/path/to/flightcheck-tool/bin/python -m pip install --require-hashes --only-binary=:all: --index-url https://pypi.org/simple -r /path/to/flightcheck-tool/requirements.txt
/path/to/flightcheck-tool/bin/flightcheck --version
```

Choose a new tool location outside every project. Inspect the [release source and artifact hashes](https://github.com/spring-labs-inc/FlightCheck/releases/tag/v0.2.2) using the project's trusted installation route. Use the confirmed absolute executable if it is absent from PATH. Resolve a missing or older CLI through the terminal with explicit owner authorization. A newer CLI or newer installed project must remain at its newer version; use a compatible reviewed plugin update or the matching canonical workflow rather than downgrading. Do not substitute the tool environment's Python for the project's existing runtime or change existing projects when updating the tool.

## Three use cases

1. **Readiness only.** Ask the onboarding skill to inspect a local Git checkout. The compatible CLI runs `inspect` and, for an installed project, `doctor`; the response reports actual setup status, conflicts, or blocked execution and stops. On a missing or incompatible executable or unsupported execution host, obtain specific terminal guidance without project changes. A compatible CLI and native project access are the prerequisites for actual inspection.
2. **Prepare a new project.** In an unconfigured Git checkout, ask the onboarding skill for setup. Select the real project Python, existing check command, private evidence location, client adapter and policy. Review the canonical `init` preview, exact target and plan SHA-256 before approving Apply. Run Doctor, open a fresh project chat and check the canonical installed discovery. A refused or stale plan leaves setup pending.
3. **Review or upgrade an existing project.** Ask to inspect settings or explicitly preview a project version upgrade. Existing project configuration remains authoritative. For settings, use the installed `flightcheck-init`. For a version upgrade, use the canonical `upgrade preview` followed by separately confirmed `upgrade apply` and Doctor. Preserve the private Registry, active-flight reservations, evidence, resources, installed runtime, and unrelated project instructions.

## Native workflows and supported surface

FlightCheck's [canonical skills and reviewers](https://github.com/spring-labs-inc/FlightCheck/blob/v0.2.2/docs/skills-and-reviewers.md) and the project's installed `AGENTS.md` own the development workflow. Confirm the installed Codex skills `flightcheck`, `flightcheck-init`, `flightcheck-card`, `flightcheck-audit`, and `flightcheck-benchmark` appear once in a fresh project session. Invoke `flightcheck` alone on a small requested project change after a successful setup. That workflow must use the independent CODE and EVIDENCE reviewer roles with verified native permission boundaries and the required check receipts for the current candidate. Observe the status-card browser rendering, resume with the same checkout and evidence, and follow the configured delivery and retention grants. The onboarding plugin never initiates this flight implicitly and installation alone proves none of those native behaviors.

The intended public directory route is Desktop only. Local marketplace CLI support must be qualified separately for the actual installed CLI version. A web or cloud session, unavailable local executor, SSH-only project without verified execution access, unsupported host, or client unable to discover the plugin must produce a blocker or terminal handoff. There is no web service, MCP server, lifecycle hook, or automatic plugin update of the installed project workflow.

## Disable, remove and update

Use the client's plugin manager to disable or remove the plugin. Where a repo-specific setting is appropriate for a trusted repository, the native Codex setting is:

```toml
[plugins."flightcheck@flightcheck"]
enabled = false
```

Owner approval governs changes to project/client settings. A Codex CLI with native plugin commands can uninstall and remove its marketplace registration separately:

```sh
codex plugin remove flightcheck@flightcheck
codex plugin marketplace remove flightcheck
```

The installed project-local `AGENTS.md`, `.agents/skills/`, `.flightcheck/`, reviewer definitions, private evidence, Registry, installer state, and selected project Python are separate from the plugin cache. Preserve them across plugin maintenance. The plugin has no removal hook and does not invoke package/project removal. A marketplace update changes the plugin distribution only; CLI updates and pinned project upgrades each require their own explicit actions. Where a configured Git marketplace is updated, use the native `codex plugin marketplace upgrade flightcheck` with the desired reviewed version/ref; inspect owner decisions and the installed package before using it.

## Maintenance, license and support

Use the [maintainer release procedure](MAINTAINERS.md) and verify both package and native behavior whenever the plugin version or its reviewed CLI integration changes. The package is separately versioned using the matching first-party CLI version for this release. Any change to plugin bytes after release requires a new plugin version and new qualification; do not reuse a published identity with changed contents.

FlightCheck is published by [Spring Labs, Inc.](https://springlabs.io) and is source available under [FSL-1.1-MIT](LICENSE). This release includes the same license and copyright notice as the repository. Personal and internal organizational use is governed by FSL, with future availability under MIT as stated in the license. Support: [FlightCheck issues](https://github.com/spring-labs-inc/FlightCheck/issues). For licensing or privacy inquiries, contact `jeff@springfinance.io`. See the [privacy notice](PRIVACY.md).
