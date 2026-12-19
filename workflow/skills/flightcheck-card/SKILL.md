---
name: flightcheck-card
description: open or recover the status card
disable-model-invocation: true
---

Recover an existing FlightCheck card on demand. Healthy configured cards open automatically. Recovery is loopback-only and preserves flight stages, evidence, the recorded route, other flights and Settings authority. Keep flight activation, project checks and reviews out of recovery.

## Run on the right machine

An SSH-backed desktop chat runs on the worker. The machine displaying the browser connects to the worker over outbound SSH using its authenticated profile.

From the confirmed worker checkout, run:

```sh
flightcheck card recover --json --project . --machine worker
```

When the helper requests browser-side recovery, run `$flightcheck-card` in Codex or `/flightcheck-card` in Claude in an actual local session on the machine displaying the browser. That session runs:

```sh
flightcheck card recover --json --machine browser
```

On a worker without the CLI, use the configured Python with `.flightcheck/status-card/recovery.py` or the source checkout’s `status-card/recovery.py`, passing the same worker arguments. The browser command uses the installed CLI and existing profile without a local project or source checkout. Report missing prerequisites and follow the [browser-machine setup guide](https://github.com/spring-labs-inc/FlightCheck/blob/main/setup/README.md#card-recovery-on-the-browser-machine). Setup changes require separate authorization.

## Continue the existing recovery

When the worker handoff includes a confirmed `next_action.selection`, pass its `--checkout` and `--task` to browser recovery. Otherwise let the helper resolve the registered project and compatible connection. Follow its machine-specific next action. Ask only for a missing setup choice or genuine ambiguity. Repeat the same entry point to resume pending work and preserve existing forwards and listeners.

If `browser-state-directory` returns a `make-private-directory` action, report its corrective instruction and local directory to the user on the browser machine. Resume recovery after the directory is made private.

If `project-selection` reports registered choices, use the checkout and task already confirmed by the worker handoff if exactly one choice matches. Otherwise ask the user to choose from the reported projects. Run the same browser recovery command with the returned SSH alias and selected `--checkout` and `--task`. Carry forward `--reconcile-route` only for an already confirmed same-machine reconciliation. Use the returned values directly. If no project matches, resume the existing worker flight to refresh its registration.

If `browser-host-identity` blocks recovery, confirm it is the same physical machine before repeating the local browser command with `--reconcile-route`. A different machine needs its own confirmed connection. See the [route reconciliation guide](https://github.com/spring-labs-inc/FlightCheck/blob/main/docs/status-card.md#automatic-route-discovery-and-connection-reuse).

## Report the result

Report `recovered`, `already-connected` or `blocked` from the helper, with any failed layer and next action. Attempt supported native opening even when inspection is unavailable. Reuse the correct tab when known and keep queued opens pending without duplicate requests.

Verify the current task and candidate at the browser-facing endpoint before returning its link. Report rendering only when observed, separately from worker publication and queued opening.
