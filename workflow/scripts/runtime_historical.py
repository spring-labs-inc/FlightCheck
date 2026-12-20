"""Read-only historical qualification-listener reconciliation with exact grants.

Historical resources predate cooperative runtime registration. A selected closed
flight, original terminal recorder receipt, exact shard scratch and verified
loopback endpoint are required. No process census by name grants cleanup.
"""

import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import time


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


def receipt(registry, owner, request):
    if owner["lifecycle"]["state"] != "closed":
        raise ValueError("Historical owning flight remains active or resumable")
    evidence = Path(owner["configuration"]["values"]["evidence_dir"]).resolve()
    run_path = Path(request["run"])
    if run_path != run_path.resolve() or not run_path.is_relative_to(evidence):
        raise ValueError("Terminal recorder receipt is outside the exact owning flight evidence")
    run = read(run_path)
    binding = run.get("checkout_context", {}).get("checkout_binding", {})
    if (binding != {"flight": owner["flight"], "registry": str(registry.directory)}
            or run.get("status") != "finished" or type(run.get("exit_code")) is not int
            or run.get("finished_at") is None):
        raise ValueError("Original recorder does not establish a terminal attempt for this flight")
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
    if not all(Path(path).parent == scratch for path in shard.get("state_directories", {}).values()):
        raise ValueError("Historical shard state paths differ")
    return proof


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
                command = process["command"]
                start, separator, snapshot = command.partition(" --task-status ")
                interpreter, marker, tail = start.partition(" -B ")
                server, port_marker, argument = tail.rpartition(" --port ")
                scratch = Path(request["scratch"])
                snapshot, server = Path(snapshot), Path(server)
                if (not separator or not marker or not port_marker or not Path(interpreter).is_absolute()
                        or argument not in ("0", str(port)) or not server.is_relative_to(scratch)
                        or not snapshot.is_relative_to(scratch) or not str(server).endswith("/status-card/serve.py")
                        or snapshot.name != "status.json" or snapshot.parent.name != request["task"]
                        or snapshot.parent.parent.name != "tasks"):
                    raise ValueError("Historical listener command, task and shard scratch do not match")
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
    for identifier in allowed:
        if report["results"].get(identifier, {}).get("state") in ("stopped", "absent"):
            continue
        original = rows[identifier]
        observed, = preview(registry, [original["request"]], runtime)["resources"]
        if observed["state"] == "absent" and observed.get("proof") == original["proof"]:
            result = dict(state="unresolved" if runtime.endpoint_open(original["port"]) else "absent",
                          reason="Original process absent; current endpoint preserved and checked")
        elif observed != original:
            result = dict(state="unresolved", reason="Historical identity, authority evidence or endpoint changed")
        else:
            # Save intent before acting. Linux uses a process-specific handle;
            # other POSIX hosts reobserve exact identity immediately before TERM.
            report["results"][identifier] = {"state": "started", "resource": original}
            runtime.write_record(results_path, report)
            pid = original["process"]["pid"]
            fd = None
            try:
                if hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal"):
                    fd = os.pidfd_open(pid)
                current, = preview(registry, [original["request"]], runtime)["resources"]
                if current != original or runtime.process_identity(pid) != original["process"]:
                    raise ValueError("Historical process changed immediately before termination")
                if fd is not None:
                    signal.pidfd_send_signal(fd, signal.SIGTERM)
                else:
                    os.kill(pid, signal.SIGTERM)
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
        report["results"][identifier] = dict(result, resource=original)
        runtime.write_record(results_path, report)
    return report
