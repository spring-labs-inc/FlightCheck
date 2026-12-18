---
name: flightcheck-onboarding
description: Explicitly inspect, set up, or upgrade FlightCheck in a local Git project using the reviewed FlightCheck CLI.
---

# FlightCheck onboarding

Run only when the user explicitly selects this onboarding skill or the plugin setup workflow. Installing or enabling the plugin grants no project access or activation. Keep ordinary requests and development flights with the project's existing instructions.

## Check local prerequisites

1. Confirm the user's intended project and its actual Git root on the execution host. Confirm that a local POSIX terminal, Git, and persistent project Python 3.9+ are available. If this session cannot access the local checkout or run the necessary commands, stop and describe the actual access limitation, state that FlightCheck CLI 0.2.2 is required, give the exact [pinned terminal installation guide](https://github.com/spring-labs-inc/FlightCheck/blob/v0.2.2/setup/README.md), and ask the user to verify `flightcheck --version` and re-invoke onboarding in a local session with the intended checkout. Confirm that inspect, Doctor, CLI installation or upgrade, and project writes did not run. Do not attempt setup in a cloud, remote-only, or unverified checkout or change sandbox settings.
2. Locate the user's FlightCheck executable and run `flightcheck --version` (or the confirmed absolute executable). This plugin accepts exactly **FlightCheck CLI 0.2.2**. If the CLI reports a version newer than 0.2.2, stop and report the actual version and the supported plugin/CLI pairing. Preserve the newer CLI; do not downgrade it or direct the owner to install an older CLI. Ask the owner to select a compatible reviewed plugin update or use their newer canonical project workflow. Do not run inspect, Doctor, installation, upgrade, or write commands with the incompatible CLI. If it is missing, older, or has uncertain provenance, report that result. Treat unrecognized version output as uncertain provenance. Guide the user to install the exact reviewed release in a separate tool environment through the [terminal setup guide](https://github.com/spring-labs-inc/FlightCheck/blob/v0.2.2/setup/README.md) or [release](https://github.com/spring-labs-inc/FlightCheck/releases/tag/v0.2.2). Installing or changing a CLI requires the user's separate explicit approval. Do not install or update anything automatically or bypass the version check. Keep the project's Python, dependencies, and existing installation intact.

   If the CLI prerequisite is missing, older, or of uncertain provenance, stop before step 3. Even for a readiness-only request, the final response must include all four details:
   - State the actual CLI result (missing, observed incompatible version, or uncertain provenance) and that **FlightCheck CLI 0.2.2** is required.
   - Give the exact pinned [FlightCheck 0.2.2 terminal installation guide](https://github.com/spring-labs-inc/FlightCheck/blob/v0.2.2/setup/README.md). Direct the user to the reviewed 0.2.2 release in a separate tool environment.
   - Tell the user to verify their chosen executable with `flightcheck --version` and explicitly invoke this onboarding skill again after resolving the prerequisite.
   - Confirm that inspect, Doctor, CLI installation or upgrade, and project writes did not run.

3. Before running inspect or Doctor with the compatible CLI, check the confirmed project’s existing installed distribution pin at `.flightcheck/distribution.json`, when present, by reading its version field as data only. If the installed project is pinned to a FlightCheck version newer than 0.2.2, stop and report the actual project version and required compatible plugin/CLI pairing. Preserve the newer project pin and do not downgrade the project or run inspect, Doctor, initialization, upgrade, or project writes against it. Ask the owner to use the matching reviewed newer CLI and canonical installed project workflow or choose a compatible plugin update. If the installed distribution pin is absent or unreadable but installed workflow state exists, report the uncertain installed source and use its reviewed source guidance for reconciliation before applying any changes. Once the verified CLI and existing project pin are compatible, run `flightcheck inspect /path/to/project` and use its actual result. Substitute the confirmed local absolute project and executable paths for all commands. If the user explicitly requested only inspection of configuration metadata, report the inspection result and stop. If inspection identifies an existing installation and the user requests readiness, verification or setup, run `flightcheck doctor /path/to/project` using that project's retained runtime and state environment. Report the exact diagnostic if blocked, including the equivalent normal-terminal command. A readiness or verification request stops after reporting `doctor` for a configured project, or the inspection result for an unconfigured project. Do not reinitialize an existing configuration.

## Configure a fresh project

If the owner requests setup, use the existing FlightCheck terminal setup flow. Reuse confirmed answers and help the user choose the client (`codex` or `both`), project Python, confirmed default branch, private external evidence directory, actual non-mutating project check, and project policy using the release's [project choices](https://github.com/spring-labs-inc/FlightCheck/blob/v0.2.2/setup/README.md#3-resolve-the-project-choices-together). Use `codex` for Codex CLI and Desktop. Use `both` only for a project that explicitly needs both adapters. Leave setup pending if required choices or runtime access are unavailable.

Store the reviewed configuration and plan in a private directory outside the checkout. Prepare the existing preview command with the selected agent value:

```sh
flightcheck init /path/to/project --agent codex --config /private/choices.json --plan /private/init-plan.json
```

Review the preview's exact target, changed and unchanged paths, conflicts, saved private plan path, and SHA-256 with the owner. Apply only after explicit approval of that exact plan:

```sh
flightcheck init /path/to/project --apply /private/init-plan.json
flightcheck doctor /path/to/project
```

If an execution sandbox prevents writes to project or private installer state, or the local runtime/loopback readiness probe, use the normal terminal with the same plan and approval. Report the blocked or interrupted outcome without claiming success. Use `flightcheck recover /path/to/project` for an interrupted initialization; a stale or conflicting plan needs fresh preview and approval.

## Review or upgrade a configured project

For project settings, delegate to the canonical installed `$flightcheck-init` skill in a fresh project session. Preserve the installed release and its effective policy. If the canonical skill is unavailable, use the `doctor` diagnostic and the terminal guide. Do not install duplicate global or plugin-scoped workflow skills.

An owner explicitly requesting a project version upgrade can use the existing preview/apply/doctor flow. Use the same private state, registry selections and checkout that the configured project uses. Resolve all active Registry reservations, conflicting edits and missing runtime separately. Ask the owner to confirm the exact target version, changed paths, before/after hashes, and saved preview digest. Apply only with explicit approval of that preview:

```sh
flightcheck upgrade preview /path/to/project --plan /private/upgrade-plan.json
flightcheck upgrade apply /path/to/project --apply /private/upgrade-plan.json --confirm REVIEWED_PLAN_SHA256
flightcheck doctor /path/to/project
```

If an upgrade was interrupted, report the diagnostic and use the documented `flightcheck upgrade recover /path/to/project` path in the same state environment. Keep the pinned installation, private before-images, evidence and configured resources until the canonical tool verifies recovery. See the [explicit project upgrade guide](https://github.com/spring-labs-inc/FlightCheck/blob/v0.2.2/setup/README.md#upgrade-a-configured-project) for Registry arguments and separately authorized rollback.

## Continue with the project's workflow

A `ready_for_client_probe` result establishes local setup, with native client qualification still pending. Open a fresh project session and verify the canonical skills and reviewer configuration are discovered. The project's installed `$flightcheck`, `$flightcheck-init`, `$flightcheck-card`, `$flightcheck-audit`, and `$flightcheck-benchmark` skills own development activation, settings, card recovery, audit, and explicit benchmark work. Follow the installed `AGENTS.md` and its configured policy. Do not start or resume a development flight merely by installing the plugin, opening onboarding or completing setup.

Never bypass the configured reviewer read-only boundary, required evidence, checkout ownership, delivery or cleanup grants. Do not upload local project/private evidence, credentials, or full status logs as part of setup. Keep ordinary plugin updates, disabling and removal separate from the project's installed workflow, runtime and private state. Escalate missing prerequisites and actual blockers to the owner without weakening project policy.
