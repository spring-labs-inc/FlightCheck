---
name: flightcheck-init
description: Configure FlightCheck in a repository through the existing reviewed terminal setup. Use only when explicitly invoked; this never starts a development flight.
disable-model-invocation: true
---

Set up FlightCheck in one repository with the existing initializer. Setup is not a development flight: do not start, resume or select `$flightcheck` / `/flightcheck`, publish a task card or run project checks.

## Prerequisites

1. Confirm the intended project: the root of an existing Git checkout, named by the user. Do not guess between checkouts.
2. Confirm the tool identity. Run `flightcheck --version` (or the full path from the [setup guide](https://github.com/spring-labs-inc/FlightCheck/blob/main/setup/README.md)). Python 3.9+ on POSIX is required.
3. The published `0.1.0` package installs the earlier pre-branding entry point, not these branded skills. Use a FlightCheck CLI or a clean pinned source checkout whose reviewed revision contains `workflow/skills/flightcheck/`. If only an older tool is available, say so and stop, or use the reviewed source fallback below. Never run an older initializer and report that it installed the branded skills. Do not install or upgrade packages yourself.

## Inspect before planning

```sh
flightcheck inspect /path/to/project
```

`inspect` writes nothing. If the project is already configured, run `flightcheck doctor /path/to/project` instead of reinitializing. `init` refuses to change an existing installation. Route configuration changes to `flightcheck config` or `flightcheck settings`; a skill upgrade of an installed project uses the reviewed source plan/apply below.

## Plan, authorize, apply

Collect the choices the installer asks for and confirm them with the user: client (`codex`, `claude` or `both`), the project's existing Python, the actual default branch, a private evidence directory outside the project, tracker, policy reference, reviewer-access decision and a real non-mutating check command. Write the reviewed choices to a private JSON file outside the project.

```sh
flightcheck init /path/to/project --agent claude --config /private/choices.json --plan /private/flightcheck-plan.json
```

Show the user the preview: every create, update, remove and unchanged path, and each conflict. Apply only after the user explicitly approves that exact plan:

```sh
flightcheck init /path/to/project --apply /private/flightcheck-plan.json
flightcheck doctor /path/to/project
```

If application is interrupted, run `flightcheck recover /path/to/project` and then `flightcheck doctor` again. Conflicts mean owner or unknown files: report them and stop. There is no force option.

If the agent sandbox blocks writes to the project or installer state, give the user these exact commands to run in a normal terminal. Do not change sandbox, hook, permission or client settings.

## Reviewed source fallback

From a clean, pinned FlightCheck source checkout outside the project:

```sh
python3 -B /path/to/FlightCheck/setup/install.py plan --target /path/to/project --agent claude --config /private/choices.json
python3 -B /path/to/FlightCheck/setup/install.py apply --target /path/to/project --agent claude --config /private/choices.json
```

This is also the supported explicit update for an installed project. It retires only pristine FlightCheck-owned adapters of the former entry point and reports modified or unrecorded ones.

## Boundaries

Setup does not install dependencies, enable hooks, grant provider or reviewer permissions, change global client configuration or write user-scope skill folders. Afterwards, tell the user to start a fresh client session in the project and use `$flightcheck` / `/flightcheck` for a flight, `$flightcheck-audit` / `/flightcheck-audit` for a read-only report, or `$flightcheck-card` / `/flightcheck-card` for existing-card recovery. Healthy configured cards still open automatically. Native client discovery still needs a fresh-session check.
