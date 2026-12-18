# FlightCheck for Claude Code

FlightCheck helps teams adopt a consistent development workflow with explicit planning, independent review, candidate-bound evidence and owner-controlled delivery. This plugin provides one optional, explicitly invoked onboarding skill for local Claude Code. It can help you inspect a Git checkout, plan setup with your existing policy, check readiness, and prepare a reviewed workflow upgrade. Your existing project-local FlightCheck installation owns the development workflow, reviewer roles, evidence and status card.

## Requirements and installation

Use Claude Code on a POSIX host with terminal access to your Git checkout, the project's Python 3.9 or later, and its private state. The plugin is paired with the released FlightCheck CLI **0.2.2**. Use a normal terminal to install that exact version from the reviewed [FlightCheck release](https://github.com/spring-labs-inc/FlightCheck/releases/tag/v0.2.2). A dedicated tool environment is recommended. Follow the [terminal setup guide](https://github.com/spring-labs-inc/FlightCheck/blob/v0.2.2/setup/README.md) with the version pinned to `0.2.2`. For example, you can explicitly run the following normal-terminal commands in a new dedicated tool directory:

```sh
python3 -m venv /path/to/flightcheck-tool
/path/to/flightcheck-tool/bin/python -m pip install 'flightcheck==0.2.2'
/path/to/flightcheck-tool/bin/flightcheck --version
```

Make that executable available to the intended local Claude Code session or use its confirmed absolute path. Take care to preserve an existing installation in use by other projects. A missing or different CLI version needs terminal reconciliation before this plugin can help with setup. The CLI can be used independently of the plugin.

After obtaining a reviewed marketplace checkout containing this version, register its root and install the plugin using Claude Code:

```sh
claude plugin marketplace add /path/to/FlightCheck
claude plugin install springlabs-flightcheck@flightcheck
```

The catalog is named `flightcheck` and the plugin identifier is `springlabs-flightcheck` (displayed as FlightCheck). A native local-path marketplace is loaded in place. Use a dedicated, immutable checkout for an exact version trial. Once the owner has published an approved repository revision, the corresponding Git-backed marketplace can be registered with `claude plugin marketplace add spring-labs-inc/FlightCheck@REVIEWED_TAG`, replacing `REVIEWED_TAG` with the approved plugin marketplace tag. Check the version and source identity that you install. Restart Claude Code in the intended project and invoke `/springlabs-flightcheck:flightcheck-onboarding` explicitly.

The skill needs access to a terminal at the actual project host. Claude chat and Cowork sessions without the local project shell cannot perform these actions. The native support claim for this package depends on observed qualification in each client surface; consult its release evidence before relying on another client or host.

## Three use cases

1. **Prepare a new project.** Invoke `/springlabs-flightcheck:flightcheck-onboarding` and ask: “Inspect this Git checkout and prepare a setup preview for Claude Code.” Review the suggested policy, project runtime, private evidence location and check before approving a saved CLI plan. Run Doctor and verify fresh-session discovery.
2. **Verify an existing project.** Invoke `/springlabs-flightcheck:flightcheck-onboarding` and ask: “Check my configured FlightCheck project; report readiness only.” The skill checks CLI compatibility, runs Doctor, and reports the observed status without changing project files.
3. **Review a project upgrade.** Invoke `/springlabs-flightcheck:flightcheck-onboarding` and ask: “Prepare a reviewed upgrade of the workflow to FlightCheck 0.2.2.” Confirm the existing pin and all applicable Registries, review the proposed file changes and exact plan digest, and explicitly approve before applying. An active flight or conflict holds the upgrade. Run Doctor and verify the project-local skills afterward.

## Project setup, use and troubleshooting

The CLI's inspect, preview, Apply and Doctor operations are the authoritative installation route. Setup requires an approved project configuration and a saved plan for any noninteractive Apply. Confirm the absolute CLI executable and its version, retain the plan digest and complete file SHA-256, and recheck these immediately before using the exact approved plan. The CLI supports a separate, approved upgrade and checks its digest. The plugin's skill provides normal-terminal guidance if a host restriction prevents the operation. Never change global permissions or bypass a sandbox to complete installation. See the [pinned setup guide](https://github.com/spring-labs-inc/FlightCheck/blob/v0.2.2/setup/README.md) for the explicit commands and recovery procedures.

After configuring a project, start a new project-local session and verify discovery of its installed `/flightcheck`, `/flightcheck-init`, `/flightcheck-card`, `/flightcheck-audit` and `/flightcheck-benchmark` skills. Verify benchmark discovery without starting a benchmark. The plugin provides only `flightcheck-onboarding`; the CLI installs the canonical skills and separate reviewer definitions into the chosen project. A normal request does not activate the plugin or start a flight. The project retains its own activation policy, review boundaries, ownership, runtime and delivery grants.

Disable or remove this onboarding plugin from Claude Code with `claude plugin disable springlabs-flightcheck@flightcheck` or `claude plugin uninstall springlabs-flightcheck@flightcheck`. Remove the marketplace separately if you no longer need it. These operations remove the client integration or registration. The CLI, project configuration, installed project-local workflow and all private evidence stay in their existing locations. The maintainer's versioning and submission procedure is in [MAINTAINERS.md](MAINTAINERS.md).

## Data handling and support

This plugin contains a human-readable skill which directs the existing local CLI. It has no service, hook, telemetry collector, bundled executable or marketplace install command. It may inspect the confirmed project's existing configuration and create a private preview when requested. Approved CLI Apply operations can write project-local files and private installer state. Separate FlightCheck workflows may use tools configured by the owner, including independently authorized providers. The local workflow and the Claude session retain their normal data-handling and permission settings. See [PRIVACY.md](PRIVACY.md) for details.

FlightCheck is published by [Spring Labs, Inc.](https://springlabs.io). For non-sensitive support, use the public [FlightCheck issue tracker](https://github.com/spring-labs-inc/FlightCheck/issues). Email `jeff@springfinance.io` for private support, security concerns, privacy questions or requests to access, correct or delete personal support information. For a sensitive security concern, a private vulnerability report on the repository may also be used if enabled. The code is licensed under [FSL-1.1-MIT](LICENSE).
