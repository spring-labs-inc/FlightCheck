"""Read-only historical qualification-listener reconciliation with exact grants.

Historical resources predate cooperative runtime registration. A selected closed
flight, original terminal recorder receipt, exact shard scratch and verified
loopback endpoint are required. No process census by name grants cleanup.
"""

import ast
import hashlib
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import time
import re


def checksum(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("Historical receipt is unavailable or linked: " + str(path))
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    checksum(path)
    return json.loads(Path(path).read_bytes())


def endpoint(pid):
    result = subprocess.run(["lsof", "-n", "-P", "-a", "-p", str(pid), "-iTCP", "-sTCP:LISTEN", "-Fn"],
                            capture_output=True, text=True, timeout=3)
    if result.returncode == 1 and not result.stdout.strip() and not result.stderr.strip():
        return None
    result.check_returncode()
    names = [line[1:] for line in result.stdout.splitlines() if line.startswith("n")]
    owners = [line[1:] for line in result.stdout.splitlines() if line.startswith("p")]
    if owners != [str(pid)] or len(names) != 1 or not names[0].startswith("127.0.0.1:"):
        raise ValueError("Historical listener does not have one verified IPv4 loopback endpoint")
    port = int(names[0].rsplit(":", 1)[1])
    if not 0 < port <= 65535:
        raise ValueError("Invalid historical listener port")
    return port


LEGACY_FIXTURE = "tests/test_card_cli.py::CardCliTests::test_installed_local_cli_verifies_before_link_and_rejects_tampering"


def fixture_provenance(owner, request, candidate, phases):
    """Bind the known inherited-Registry leak to the actual original fixture."""
    if request.get("task") != "test-change" or LEGACY_FIXTURE not in phases.get("collected", []):
        raise ValueError("No independently identified legacy installed-card fixture and task")
    events = phases.get("events", {}).get(LEGACY_FIXTURE, [])
    if not any(event.get("when") == "call" and not event.get("subtest") for event in events):
        raise ValueError("Original native fixture has no observed call phase")
    if not isinstance(candidate, str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", candidate):
        raise ValueError("Historical candidate identity is not an exact Git object")
    common = owner.get("repository", {}).get("git_common_dir")
    if not isinstance(common, str) or not Path(common).is_absolute():
        raise ValueError("Original fixture source repository is unavailable")
    source = subprocess.check_output(["git", "--no-optional-locks", "--git-dir", common,
                                      "show", candidate + ":tests/test_card_cli.py"], timeout=5)
    module = ast.parse(source)
    fixture = next((node for node in module.body if isinstance(node, ast.ClassDef) and node.name == "CardCliTests"), None)
    method = next((node for node in (fixture.body if fixture else []) if isinstance(node, ast.FunctionDef)
                   and node.name == LEGACY_FIXTURE.rsplit("::", 1)[1]), None)
    if not method or not any(isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute) and node.func.attr == "cli"
            and {"card", "--task", "test-change"} <= {arg.value for arg in node.args if isinstance(arg, ast.Constant) and isinstance(arg.value, str)}
            for node in ast.walk(method)):
        raise ValueError("Original fixture source does not establish the recorded task")
    return {"fixture": LEGACY_FIXTURE, "candidate": candidate,
            "fixture_source_sha256": hashlib.sha256(source).hexdigest()}


def receipt(registry, owner, request):
    if owner["lifecycle"]["state"] != "closed":
        raise ValueError("Historical owning flight remains active or resumable")
    evidence = Path(owner["configuration"]["values"]["evidence_dir"]).resolve()
    run_path = Path(request["run"])
    if run_path != run_path.resolve() or not run_path.is_relative_to(evidence):
        raise ValueError("Terminal recorder receipt is outside the exact owning flight evidence")
    run = read(run_path)
    checkout_context = run.get("checkout_context", {})
    binding = checkout_context.get("checkout_binding", {})
    if (binding != {"flight": owner["flight"], "registry": str(registry.directory)}
            or run.get("status") != "finished" or type(run.get("exit_code")) is not int
            or run.get("finished_at") is None):
        raise ValueError("Original recorder does not establish a terminal attempt for this flight")
    host = checkout_context.get("checkout", {}).get("execution_host")
    after_host = (run.get("checkout_context_after") or {}).get("checkout", {}).get("execution_host")
    if (not isinstance(host, str) or not host.strip() or host != socket.gethostname()
            or (after_host is not None and after_host != host)):
        raise ValueError("Original historical execution host is unavailable or differs from the current observer")
    reports = Path(run["report_directory"])
    if reports != run_path.parent / "reports" or reports != reports.resolve():
        raise ValueError("Original reports directory is not bound to the terminal receipt")
    number = request["shard"]
    if type(number) is not int or number < 1:
        raise ValueError("Historical shard number must be explicit")
    stem = "shard-" + str(number)
    artifacts = run.get("artifacts", {})
    paths = {label: reports / name for label, name in (("manifest", "manifest.json"),
             ("shard", stem + ".json"), ("phases", stem + "-phases.json"), ("log", stem + ".log"))}
    proof = {"run": str(run_path), "run_sha256": checksum(run_path)}
    for label, path in paths.items():
        actual = checksum(path)
        if artifacts.get(path.name) != actual:
            raise ValueError("Original recorder artifact digest differs: " + path.name)
        proof[label] = str(path)
        proof[label + "_sha256"] = actual
    manifest, shard, phases = (read(paths[name]) for name in ("manifest", "shard", "phases"))
    if (manifest.get("attempt") != shard.get("attempt") or phases.get("attempt") != shard.get("attempt")
            or manifest.get("inputs", {}).get("candidate") != run.get("candidate")
            or shard.get("shard") != number or phases.get("shard") != number
            or shard.get("manifest_sha256") != proof["manifest_sha256"]
            or shard.get("phases_sha256") != proof["phases_sha256"] or shard.get("log_sha256") != proof["log_sha256"]
            or shard.get("status") not in ("finished", "interrupted") or type(shard.get("exit_code")) is not int):
        raise ValueError("Historical shard, manifest and native phase identities differ")
    scratch = Path(shard["worktree"]).parent
    if (not scratch.is_absolute() or Path(shard["worktree"]).name != "source"
            or str(scratch) != request["scratch"]):
        raise ValueError("Exact terminal shard scratch must be absent")
    try:
        scratch.lstat()
    except FileNotFoundError:
        pass
    else:
        raise ValueError("Exact terminal shard scratch must be absent")
    state = shard.get("state_directories", {})
    if (not all(Path(path).parent == scratch for path in state.values())
            or not state.get("FLIGHTCHECK_STATE_DIR") or not state.get("TMPDIR")):
        raise ValueError("Historical shard state paths differ or the original Registry/temporary scope is unavailable")
    started, finished = shard.get("started_at"), shard.get("finished_at")
    if type(started) not in (int, float) or type(finished) not in (int, float) or not 0 < started < finished:
        raise ValueError("Original historical shard execution interval unavailable")
    proof.update(fixture_provenance(owner, request, run["candidate"], phases),
                 state_directories=state, started_at=started, finished_at=finished)
    return proof



def listener_provenance(request, process, port, proof):
    """Bind a live or previously retained process observation to original fixture proof."""
    if process["uid"] != os.geteuid():
        raise ValueError("Historical process belongs to another user")
    command = process["command"]
    start, separator, snapshot = command.partition(" --task-status ")
    interpreter, marker, tail = start.partition(" -B ")
    server, port_marker, argument = tail.rpartition(" --port ")
    scratch = Path(request["scratch"])
    snapshot, server = Path(snapshot), Path(server)
    started = time.mktime(time.strptime(process["started"], "%a %b %d %H:%M:%S %Y"))
    if not proof["started_at"] - 1 <= started <= proof["finished_at"]:
        raise ValueError("Listener start lies outside the original native shard execution interval")
    registry_scope = Path(proof["state_directories"]["FLIGHTCHECK_STATE_DIR"])
    temp_scope = Path(proof["state_directories"]["TMPDIR"])
    snapshot_parts = snapshot.relative_to(registry_scope).parts if snapshot.is_relative_to(registry_scope) else ()
    server_parts = server.relative_to(temp_scope).parts if server.is_relative_to(temp_scope) else ()
    if (len(snapshot_parts) != 4 or not re.fullmatch(r"[0-9a-f]{24}", snapshot_parts[0])
            or snapshot_parts[1:] != ("tasks", request["task"], "status.json")
            or len(server_parts) != 5 or not server_parts[0].startswith("terminal-project-")
            or server_parts[1:] != ("project", ".flightcheck", "status-card", "serve.py")):
        raise ValueError("Historical listener paths do not match the original installed fixture and recorded shard state directories")
    if (not separator or not marker or not port_marker or not Path(interpreter).is_absolute()
            or argument not in ("0", str(port)) or not server.is_relative_to(scratch)
            or not snapshot.is_relative_to(scratch) or not str(server).endswith("/status-card/serve.py")
            or snapshot.name != "status.json" or snapshot.parent.name != request["task"]
            or snapshot.parent.parent.name != "tasks"):
        raise ValueError("Historical listener command, task and shard scratch do not match")
    return {"process_started_at": started, "fixture": proof["fixture"], "startup_interval_verified": True,
            "recorded_registry": str(registry_scope), "recorded_tmp": str(temp_scope)}

def preview(registry, requests, runtime):
    records = {row["flight"]: row for row in registry.read()["records"]}
    resources = []
    for request in requests:
        item = {"request": request, "state": "unresolved"}
        try:
            owner = records.get(request["flight"])
            if owner is None:
                raise ValueError("No exact owning flight association")
            proof = receipt(registry, owner, request)
            process = runtime.process_identity(request["pid"])
            if process is None:
                item.update(state="absent", reason="Recorded PID is absent", proof=proof)
            else:
                if process["uid"] != os.geteuid():
                    raise ValueError("Historical process belongs to another user")
                port = endpoint(process["pid"])
                if port is None:
                    raise ValueError("Historical process endpoint is unverified")
                listener_provenance(request, process, port, proof)
                item.update(state="eligible", reason="Closed flight and exact completed qualification listener verified",
                            proof=proof, process=process, port=port)
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            item["reason"] = str(error)
        item["id"] = runtime.digest(request)[:32]
        resources.append(item)
    plan = {"schema": 1, "resources": resources, "authority": "read-only preview; explicit owner approval required"}
    return dict(plan, plan_sha256=runtime.digest(plan))


def apply(registry, plan, decision, results_path, runtime):
    """Resume only the exact owner-approved historical generations in a plan."""
    plan_digest = runtime.digest({key: value for key, value in plan.items() if key != "plan_sha256"})
    if plan.get("plan_sha256", plan_digest) != plan_digest:
        raise ValueError("Historical preview digest differs from the approved contents")
    if (decision.get("authority") != "owner" or decision.get("plan_sha256") != plan_digest
            or not isinstance(decision.get("reference"), str) or not decision["reference"].strip()):
        raise ValueError("Historical reconciliation requires a separate exact owner decision")
    allowed = decision.get("resources")
    rows = {row["id"]: row for row in plan["resources"] if row["state"] == "eligible"}
    if (not isinstance(allowed, list) or not allowed or len(set(allowed)) != len(allowed)
            or not set(allowed) <= set(rows)):
        raise ValueError("Historical owner decision exceeds the eligible exact inventory")
    results_path = Path(results_path)
    runtime.private_directory(results_path.parent)
    try:
        report = runtime.read_record(results_path)
    except FileNotFoundError:
        report = {"schema": 1, "plan_sha256": plan_digest, "decision_sha256": runtime.digest(decision), "results": {}}
    if report["plan_sha256"] != plan_digest or report["decision_sha256"] != runtime.digest(decision):
        raise ValueError("Historical recovery must use the original scope and grant")
    if not set(report["results"]) <= set(allowed):
        raise ValueError("Historical results contain resources outside the frozen approval")
    for identifier in allowed:
        original = rows[identifier]
        previous = report["results"].get(identifier, {})
        if previous.get("resolution_required"):
            continue
        terminal_reasons = {"stopped": "Verified original process and endpoint absence",
                            "absent": "Original process absent; current endpoint preserved and checked",
                            "started": "Exact historical cleanup intent"}
        if previous.get("state") in terminal_reasons:
            valid = (set(previous) == {"state", "resource", "resource_sha256", "observed_at", "reason"}
                     and previous.get("resource") == original and previous.get("resource_sha256") == runtime.digest(original)
                     and type(previous.get("observed_at")) in (int, float)
                     and original["proof"]["started_at"] <= previous["observed_at"] <= time.time() + 1
                     and previous.get("reason") == terminal_reasons[previous["state"]])
            if not valid:
                report["results"][identifier] = {"state": "unresolved", "resolution_required": True,
                    "reason": "Saved historical outcome does not bind the exact original resource and verification",
                    "previous": previous, "resource": original}
                runtime.write_record(results_path, report)
                continue
            if previous["state"] in ("stopped", "absent"):
                continue
        observed, = preview(registry, [original["request"]], runtime)["resources"]
        if observed["state"] == "absent" and observed.get("proof") == original["proof"]:
            result = dict(state="unresolved" if runtime.endpoint_open(original["port"]) else "absent",
                          reason="Original process absent; current endpoint preserved and checked")
        elif observed != original:
            reason = (observed["reason"] if observed["state"] == "unresolved"
                      else "Historical identity, authority evidence or endpoint changed")
            result = dict(state="unresolved", reason=reason)
        elif not (callable(getattr(os, "pidfd_open", None)) and callable(getattr(signal, "pidfd_send_signal", None))):
            result = dict(state="unresolved", reason="Generation-bound historical signaling is unavailable; preserve current owner")
        else:
            # Save intent before obtaining a process-specific handle. A numeric
            # PID cannot safely identify the original generation after preview.
            report["results"][identifier] = {"state": "started", "resource": original,
                 "resource_sha256": runtime.digest(original), "observed_at": time.time(), "reason": "Exact historical cleanup intent"}
            runtime.write_record(results_path, report)
            pid = original["process"]["pid"]
            fd = None
            try:
                fd = os.pidfd_open(pid)
                current, = preview(registry, [original["request"]], runtime)["resources"]
                if current != original or runtime.process_identity(pid) != original["process"]:
                    raise ValueError("Historical process changed immediately before termination")
                signal.pidfd_send_signal(fd, signal.SIGTERM)
                deadline = time.monotonic() + 5
                while runtime.process_identity(pid) == original["process"] and time.monotonic() < deadline:
                    time.sleep(.05)
                if runtime.process_identity(pid) is None and not runtime.endpoint_open(original["port"]):
                    result = dict(state="stopped", reason="Verified original process and endpoint absence")
                else:
                    result = dict(state="unresolved", reason="Process or endpoint absence could not be verified; preserve current owner")
            except (OSError, ValueError, TypeError, subprocess.SubprocessError) as error:
                result = dict(state="unresolved", reason=str(error))
            finally:
                if fd is not None:
                    os.close(fd)
        report["results"][identifier] = dict(result, resource=original, resource_sha256=runtime.digest(original), observed_at=time.time())
        runtime.write_record(results_path, report)
    return report
