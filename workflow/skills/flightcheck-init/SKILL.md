---
name: flightcheck-init
description: initialize or update FlightCheck
disable-model-invocation: true
---

Configure FlightCheck in one confirmed Git checkout. Keep development flights, task cards and project checks outside setup.

## Inspect the project

Confirm the project root, tool identity and compatible runtime. Run `flightcheck --version` and check that the reviewed tool supports the current skills. If it cannot, use the reviewed source fallback in the [setup guide](https://github.com/spring-labs-inc/FlightCheck/blob/main/setup/README.md) or stop. Installing or upgrading the tool requires separate owner approval.

In Codex, **Local file** is the optional bootstrap for a fresh project and **Project** is the installed copy. If **Project** is missing in a configured project, run `flightcheck doctor /path/to/project` directly.

```sh
flightcheck inspect /path/to/project
```

If setup already exists, go to **Review or change an existing setup**. If the user only wants verification, run `flightcheck doctor /path/to/project` instead of reinitializing. Route configuration changes to `flightcheck config` or `flightcheck settings`; use the guided configuration path below.

## Finish fresh setup

Reuse confirmed answers and ask only for missing basics or requested changes. Confirm the client, existing project Python, actual default branch, private evidence directory and a real non-mutating project check. Help find that check when terminal setup left it pending. Leave setup pending until a real check is confirmed.

Show the CLI’s effective defaults and let the user choose whether to customize them. Use the [project choices guide](https://github.com/spring-labs-inc/FlightCheck/blob/main/setup/README.md#3-resolve-the-project-choices-together) for optional details. Save the choices in private storage outside the project. Replace `CLIENT` with the confirmed `codex`, `claude` or `both`.

```sh
flightcheck init /path/to/project --agent CLIENT --config /private/choices.json --plan /private/install-plan.json
```

## Review or change an existing setup

```sh
flightcheck config read /path/to/project --json
```

Show which relevant values are saved, defaulted or pending. Ask about the changes the user wants, such as check phases, tracker or board, checkout policy or activation. Prepare only those changes in a private JSON file so the user can stay in the conversation. Use the exact revision from Read and the actual owner request as the reference.

```sh
flightcheck config preview /path/to/project --changes /private/changes.json \
  --expected-revision REVISION_FROM_READ --reference OWNER_REQUEST --plan /private/config-plan.json
```

Use the [Settings guide](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/settings.md) for supported fields and separate runtime or adapter changes. Project settings leave provider, reviewer and cleanup authority governed by their own grants.

## Approve, apply and verify

Show the complete preview, including the exact target, planned and unchanged paths, conflicts, and the saved plan path and SHA-256. Before asking for approval, explain that the sandbox may block writes to the private installer-state directory or project, or the loopback listener used for verification. If blocked, report the observed outcome and keep setup incomplete. Hand off the same saved plan in Terminal with the exact target and Apply command.

Apply only after explicit approval of that exact plan. For fresh setup, use:

```sh
flightcheck init /path/to/project --apply /private/install-plan.json
```

For an existing configuration change, use:

```sh
flightcheck config apply /path/to/project --apply /private/config-plan.json
```

Run doctor after a successful Apply. A `ready_for_client_probe` result verifies local setup. Confirm discovery of the four skills in a fresh project session. After a configuration change, read back the effective values.

A stale plan needs a fresh preview and approval. Before retrying an interrupted Apply, use `flightcheck recover /path/to/project` for setup or `flightcheck config recover /path/to/project` for a configuration update. Stop on conflicts and preserve owner files. Use the [reviewed source procedure](https://github.com/spring-labs-inc/FlightCheck/blob/main/setup/README.md#source-channel-reference) for source setup or separately approved adapter upgrades. Keep setup project-local and preserve existing hooks, permissions, global client settings and user-scope skills.
