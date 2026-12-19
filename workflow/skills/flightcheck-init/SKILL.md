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

For an explicit verification-only request, run `flightcheck doctor /path/to/project` instead of reinitializing. Report the result and stop. If Doctor is blocked, give the exact command for a normal terminal using the confirmed executable and checkout, then stop. Skip the settings menu and all configuration previews in this mode.

For a settings review, start the interview below when existing settings are readable, including when setup verification is incomplete. If an interrupted transaction requires recovery or settings cannot be read, report the diagnostic and use the supported recovery path before editing.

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

Start with this settings menu. Show a short current-value or pending-status summary beside each applicable option. Use selectable choices if the client supports them, or a numbered list the user can answer by name or number. End the menu with **EXIT**.

1. Project checks
2. Workflow activation
3. Project Python and default branch
4. Tracker, project board, and resources
5. Checkout and cleanup policy
6. Private evidence location
7. Review, detailed evidence and delivery settings
8. EXIT

When the user selects an option, show its relevant saved, defaulted or pending settings. Let them select a specific setting when needed. Ask a focused question about its current value and supported choices, with a Keep option. Surface a missing required value as pending. Return to the menu after Keep, cancellation, or a completed approved update. Refresh saved values after applying changes. On EXIT, end the interview without applying anything else or asking another question.

For review settings, use the saved `review_policy` flags `code_review`, `detailed_evidence`, and `evidence_review`. Fresh adopters receive true, false, false. Existing projects without that field retain all three true. When collection is disabled, clear EVIDENCE review; enabling collection leaves EVIDENCE review off until explicitly selected. Show the complete pending `review_policy` before applying an authorized update. Active flights keep their captured requirements, and required checks and delivery gates remain effective.

Start this interview after configuration Read succeeds even if runtime verification is unavailable. If doctor is blocked, report its status separately and give the exact normal-terminal command. Continue reviewing readable settings.

Route configuration changes to `flightcheck config` or `flightcheck settings`. Use `flightcheck config` for updates in this interview. Open browser Settings only if the user requests it. Prepare only the selected changes in a private JSON file. Use the exact revision from Read and the actual owner request as the reference.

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
