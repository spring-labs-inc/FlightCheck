---
name: flightcheck-onboarding
description: Inspect a local FlightCheck project and guide explicit setup, readiness verification, or a reviewed upgrade when the user invokes this skill.
disable-model-invocation: true
---

Help the user with one confirmed local Git checkout. This onboarding entry point does not start a flight, run project checks, or authorize delivery or cleanup. Use the existing FlightCheck CLI and the project's own policy. The supported CLI for this plugin release is precisely FlightCheck 0.2.2.

## Confirm prerequisites

Ask which checkout and action the user intends if unclear. Require a POSIX terminal on the machine holding that checkout, its project runtime, and its private FlightCheck state. If this session cannot access that terminal or checkout, give the user the plugin README's normal-terminal route and stop. Never run setup in a chat-only or unrelated cloud workspace.

Resolve the local `flightcheck` executable with `command -v flightcheck` or ask the user for its installed location if it is outside PATH. Confirm its absolute executable path and that it belongs to the user's reviewed FlightCheck installation. If provenance is unclear, stop and request confirmation. Substitute that exact absolute executable path for `/path/to/flightcheck` and the confirmed checkout for `/path/to/project` throughout. Run these read-only checks:

```sh
/path/to/flightcheck --version
git -C /path/to/project rev-parse --show-toplevel
```

Use that same confirmed executable path for every subsequent FlightCheck operation. Do not resolve it from PATH again at Apply time. If the CLI is missing, cannot run, or reports any version other than 0.2.2, direct the user to the normal-terminal installation or version reconciliation instructions in this plugin's README. Stop before inspecting or changing the project through FlightCheck. Do not download code, change the tool environment, or fetch instructions for execution.

## Inspect or verify

For a verification-only request, run `/path/to/flightcheck doctor /path/to/project --json` and report the actual status or error. Keep the project unchanged and stop.

Otherwise run:

```sh
/path/to/flightcheck inspect /path/to/project --json
```

Use the returned configuration status and existing policy as the source of truth. Preserve any existing configuration. If the project is configured, run `/path/to/flightcheck doctor /path/to/project --json`, report the result, and leave setup unchanged by default. If inspection or Doctor fails, report the diagnostic and give the exact command for the owner's normal terminal when sandbox, host, or permission limits prevent it. Use the locally installed `flightcheck-init` skill for explicit settings review or repair. Never treat an unreadable configuration or interrupted installation as a fresh checkout.

## Explicit fresh setup

For an unconfigured checkout, continue only if the user asks to configure it. Confirm the client (`claude`, or `both` if the owner requests both), persistent project Python, actual default branch, private evidence directory, policy reference, and one real non-mutating project check. Preserve existing owner instructions. Leave setup pending if these choices are unresolved. Do not run the project check during onboarding.

The supported guided setup runs in the owner's normal terminal. Help the owner prepare reviewed choices and a private plan outside the checkout, or direct the owner to the interactive terminal command `/path/to/flightcheck init /path/to/project`. The interactive initializer presents its own approval prompt. For a saved explicit preview, use the actual confirmed private paths and client. `/path/to/private-dir` is a symbolic placeholder for an owner-controlled writable directory outside the checkout, Registries, and installer state:

```sh
/path/to/flightcheck init /path/to/project --agent claude --config /path/to/private-dir/choices.json --plan /path/to/private-dir/install-preview.json
```

Show the exact preview, planned and unchanged paths, conflicts, the saved plan location, and both the CLI-reported plan SHA-256 and a SHA-256 of the complete saved file. The persistent project Python was confirmed above; use its exact path for `/path/to/project-python`. Compute the file digest and read the plan digest without changing the plan:

```sh
/path/to/project-python -B -c 'import hashlib,json,sys; data=open(sys.argv[1],"rb").read(); print("file_sha256:",hashlib.sha256(data).hexdigest()); print("plan_sha256:",json.loads(data)["plan_sha256"])' /path/to/private-dir/install-preview.json
```

Apply only after the owner approves that exact plan path and both digests. Immediately before Apply, recheck the confirmed executable with `/path/to/flightcheck --version` and rerun the read-only digest command above. If the executable or either digest differs from the approved values, stop; prepare a fresh preview and obtain new approval. Never substitute another executable or plan. With the same path and digests verified, run:

```sh
/path/to/flightcheck init /path/to/project --apply /path/to/private-dir/install-preview.json
/path/to/flightcheck doctor /path/to/project --json
```

If a sandbox blocks the private installer or project writes or loopback verification, leave setup incomplete. Give the exact normal-terminal Apply command for the same reviewed plan. Re-preview to a new private file after a stale plan and obtain new approval. A refused first Apply can leave FlightCheck's empty private cooperating transaction lock; it does not apply project setup. For an interrupted installation, report that `/path/to/flightcheck recover /path/to/project` is the supported recovery route in the same state environment; await the owner's authorization before recovery. Do not use alternate paths to circumvent permissions.

## Explicit configured-project upgrade

An upgrade is separate from inspection, settings changes, and plugin updates. Proceed only on explicit owner request with the confirmed project and the CLI version above. Confirm outstanding flights, the target pin, and all Registry and installer-state locations with the owner. Use the same state environment and the same `--registry` arguments, if applicable, on every operation. Keep private plans outside the project, Registries, and installer state.

```sh
/path/to/flightcheck upgrade preview /path/to/project --plan /path/to/private-dir/upgrade-preview.json
```

Show the installed and target versions, complete source and bundle identities, proposed file changes and conflicts, the saved plan path and CLI-reported digest. Also record the SHA-256 of the complete saved plan file (use the confirmed project Python and the read-only file digest calculation above). Stop if ownership or other prerequisites block the preview. After explicit owner approval of the exact plan path and both digests, immediately recheck the same confirmed absolute executable path and version, then rerun the read-only digest command on the exact approved plan path. If the executable path, plan path, or either digest differs from the approved values, stop and re-preview to a new private file with new approval. Never substitute another executable or plan. Use the reviewed CLI-reported digest as `REVIEWED_PLAN_SHA256`:

```sh
/path/to/flightcheck upgrade apply /path/to/project --apply /path/to/private-dir/upgrade-preview.json --confirm REVIEWED_PLAN_SHA256
/path/to/flightcheck doctor /path/to/project --json
```

Use `/path/to/flightcheck upgrade recover /path/to/project` only with separate authorization if interrupted. Preserve owner instructions, configured runtime, Registries, evidence and active flights. Never bypass upgrade conflicts or release ownership automatically.

## Continue in the configured project

After a successful Apply, Doctor's `ready_for_client_probe` means local installation checks succeeded. Ask the owner to start a fresh project session and verify discovery of the installed `flightcheck`, `flightcheck-init`, `flightcheck-card`, `flightcheck-audit`, and `flightcheck-benchmark` skills and the two separate reviewer roles. Verify the benchmark skill’s availability without running a benchmark. Report any missing discovery as pending. For subsequent work, the owner can explicitly invoke the project-local skills. The installed project-local workflow governs activation, reviewer permissions, evidence, checkout ownership and delivery grants. Plugin installation, update, disable and removal do not grant any change to the project, its tool, or its private state.
