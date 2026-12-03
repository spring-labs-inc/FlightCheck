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

## Choose the Codex Init entry

In a fresh project, choose **Local file** if you installed the optional user-scope
bootstrap. It can stay installed for other fresh projects. After setup, open a
fresh chat in the configured project and choose **Project**, the copy installed
with that project. You may see both entries in the picker.
If **Project** is missing in a configured project, run
`flightcheck doctor /path/to/project` directly.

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

Show the preview with every create, update, remove and unchanged path, each
conflict, and the saved plan path and SHA-256. Before asking for approval,
explain the handoff and how to tell when setup is complete:

> The sandbox may block Apply when FlightCheck writes to its private
> installer-state directory or the project, or when it opens a loopback listener
> to verify setup. If it does, apply this same saved plan in Terminal. Once
> Apply succeeds, run doctor. Setup is verified when doctor reports
> `ready_for_client_probe`.

Provide the commands with the exact project and saved plan paths. Keep the
reviewed plan in private storage outside the project, accessible from Terminal.
Apply only after explicit approval of that exact plan.

```sh
flightcheck init /path/to/project --apply /private/flightcheck-plan.json
flightcheck doctor /path/to/project
```

Run doctor after a successful Apply. If the sandbox blocks Apply, report where
it stopped, whether Apply rolled back, and that setup is still incomplete.
Hand off the same saved plan and commands to run in a normal terminal. Keep sandbox, hook, permission and
client settings intact. If the plan is stale, show the replacement preview for
fresh approval. Confirm the verification result before reporting completion.
Then use a fresh project chat to confirm discovery of the four project skills.

If application is interrupted, run `flightcheck recover /path/to/project` before
resuming the reviewed setup. Conflicts mean owner or unknown files: report them
and stop. There is no force option.

## Reviewed source fallback

From a clean, pinned FlightCheck source checkout outside the project:

```sh
python3 -B /path/to/FlightCheck/setup/install.py plan --target /path/to/project --agent claude --config /private/choices.json
python3 -B /path/to/FlightCheck/setup/install.py apply --target /path/to/project --agent claude --config /private/choices.json
```

The source procedure uses the pinned checkout, exact target and reviewed
choices. Preview again and obtain fresh approval if any of them change. The
CLI’s saved plan handoff above uses its own `--apply PLAN` command.

This is also the supported explicit update for an installed project. It retires only pristine FlightCheck-owned adapters of the former entry point and reports modified or unrecorded ones.

## Boundaries

Setup does not install dependencies, enable hooks, grant provider or reviewer permissions, change global client configuration or write user-scope skill folders. Afterwards, tell the user to start a fresh client session in the project and use `$flightcheck` / `/flightcheck` for a flight, `$flightcheck-audit` / `/flightcheck-audit` for a read-only report, or `$flightcheck-card` / `/flightcheck-card` for existing-card recovery. Healthy configured cards still open automatically. Native client discovery still needs a fresh-session check.
