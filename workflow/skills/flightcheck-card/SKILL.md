---
name: flightcheck-card
description: Open or recover an existing FlightCheck status card through its shared recovery helper. Use only when explicitly invoked; this never starts a development flight.
disable-model-invocation: true
---

Recover the existing card. Healthy configured flights still open automatically; this skill is the on-demand recovery entry point. Do not select `$flightcheck` / `/flightcheck`, start implementation, reset stages, run project checks or reopen review to repair a connection.

## Resolve the execution machine

Use the client's actual execution context. An SSH-backed Codex Desktop chat executes on the worker, even though the window is on the browser machine. In the supported example, **mac-mini is the worker** and **airJoker is the machine displaying the browser**. A forward starts on airJoker and connects outbound to mac-mini; reverse SSH is unnecessary.

On the worker, from the confirmed project or recorded execution checkout:

```sh
flightcheck card recover --json --project . --machine worker
```

On the browser machine, in an actual local Codex or Claude session:

```sh
flightcheck card recover --json --machine browser
```

The browser machine needs a reviewed FlightCheck CLI containing `card recover` and its existing authenticated SSH profile. It needs no FlightCheck source checkout or local project installation. Do not install or upgrade software, create keys, accept an unknown host identity or change SSH/client configuration silently. If the helper is unavailable, identify that failed prerequisite on the browser machine and use the [supported setup procedure](https://github.com/spring-labs-inc/FlightCheck/blob/main/setup/README.md#card-recovery-on-the-browser-machine).

For a project with installed helpers but no CLI, run `python3 -B .flightcheck/status-card/recovery.py --json --project . --machine worker` using its configured Python. A source checkout uses `status-card/recovery.py` in the same command. These call the same recovery routine as normal activation and resume; do not assemble a separate tunnel or alternate card launcher.

## Continue the recorded recovery

Let the helper resolve the confirmed project, task, execution checkout, host/session and compatible saved connection. Do not ask the owner to supply URLs, task IDs, ports, state paths or a known SSH alias. A transport profile does not authorize a different flight or candidate.

If the result requires the other machine, give only its returned host-specific next action. For example: **“In a local session on airJoker, run `$flightcheck-card` in Codex or `/flightcheck-card` in Claude.”** The mac-mini worker invocation and airJoker local invocation are a supported two-sided recovery. They are not a ritual for every flight. Repeat the same entry point to resume pending work; do not create competing forwards or listeners.

Ask one concise selection question only when the structured result identifies a genuinely ambiguous flight/connection or missing initial setup choice. Use its confirmed choices rather than searching private directories, inventing identifiers or interviewing the owner about networking. First setup may require selecting an existing browser-machine SSH profile and project once; authentication and host trust remain in the existing SSH configuration.

If `browser-host-identity` reports a different saved browser-machine name, ask once whether this is the same physical machine. After explicit confirmation, repeat the browser-machine recovery command with `--reconcile-route`. It verifies the unchanged effective SSH destination, authenticated worker and project before atomically reconciling the selected private binding. A different machine or ambiguous profile needs its own confirmed connection selection. Preserve pending opening intent; do not rename the OS, edit profile files or change SSH configuration to bypass the guard.

## Observe and report

Read the helper's structured `status`, failed layer and next action. Distinguish worker publication, native opening, browser inspection, browser-machine execution, SSH/profile verification, connector startup, browser endpoint verification and rendering. Attempt supported native opening even when inspection is unavailable. Reuse or reveal the correct existing tab; a queued request is not a rendered card, and missing inventory is not permission to open duplicates.

Report `recovered`, `already-connected` or `blocked` from the observed result, keeping its working card link when available. Verify the current task/candidate through the browser-facing endpoint, which may use a different port from the worker. Claim rendering only after supported browser observation or an explicit owner observation. If a required capability is unavailable, retain the existing state and give the exact machine-specific supported next action.

Recovery preserves flight stages, evidence, route ownership and other live flights. It is bounded and loopback-only. It grants no provider, reviewer, delivery, cleanup or Settings editing authority; disabled Settings and expired/revoked editing credentials remain governed by the existing Settings mechanism.
