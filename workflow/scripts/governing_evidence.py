"""Track dispatch and explicit collection of governing evidence."""

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re


STATE = "governing-evidence.json"
CONTRACT = "acceptance-contract.json"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(root, state):
    from capture_check import write_json
    write_json(root / STATE, state)


def request_digest(request):
    return hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()


def retained(root):
    """Retained jobs remain enforceable even after future collection is disabled."""
    state = root / STATE
    return state.exists() or state.is_symlink()


def required(root, task=None):
    contract = root / CONTRACT
    captured = read(contract) if contract.exists() else {}
    context = (task or {}).get("_checkout_context") or {}
    policy = captured.get("review_policy")
    # The immutable initial policy still governs markerless installations.
    # A verified, explicit revision can enable new optional work or stop its
    # dispatch. Existing registered work remains in snapshot() and collection.
    if contract.exists() and context.get("status") == "verified" and context.get("review_policy_revisions"):
        from proof import effective_review_policy
        effective = effective_review_policy(dict(task), root)
        return effective["detailed_evidence"]
    if policy is not None and policy.get("detailed_evidence") is False:
        if retained(root) or captured.get("governing_evidence") is True:
            raise ValueError("Review-disabled capture conflicts with retained governing evidence obligations")
        return False
    return (retained(root) or captured.get("governing_evidence") is True
            or (task is not None and task.get("governing_evidence") is True))


@contextmanager
def transaction(root):
    """Serialize governing transitions, confirmation and verdict publication."""
    descriptor = os.open(root / "governing-evidence.lock",
                         os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def load(root):
    path = root / STATE
    if path.is_file() and not path.is_symlink():
        state = read(path)
        if state.get("schema") != 1 or not isinstance(state.get("jobs"), dict):
            raise ValueError("Unsupported governing evidence record")
        return state
    if path.exists() or path.is_symlink():
        raise ValueError("Invalid governing evidence record")
    return {"schema": 1, "jobs": {}, "confirmation": None}


def register(root, task, job_id, gate, name, owner):
    if not job_id or not re.fullmatch(r"[a-zA-Z0-9_-]+", job_id):
        raise ValueError("Provide a unique governing --job identifier")
    if (gate is None) == (name is None) or (name is not None and not name.strip()):
        raise ValueError("Register exactly one --gate or --evidence-name")
    configured = next((check for check in task["gates"] if check["id"] == gate), None)
    if gate is not None and configured is None:
        raise ValueError("Unknown governing gate " + gate)
    state = load(root)
    candidate = task["candidate"]
    if not isinstance(candidate, str) or not candidate.strip():
        raise ValueError("Governing work needs a current candidate")
    job = {"id": job_id, "candidate": candidate, "gate": gate, "name": name, "owner": owner}
    if configured:
        job["request_sha256"] = request_digest(configured["request"])
    if job_id in state["jobs"]:
        old = state["jobs"][job_id]
        if any(old[key] != value for key, value in job.items()) or "receipt" in old or "collection" in old:
            raise ValueError("Governing job already registered or dispatched: " + job_id)
        return old
    job["sequence"] = len(state["jobs"])
    state["jobs"][job_id] = job
    save(root, state)
    return job


def recording_job(root, args, request, checkout_context=None):
    task = {"_checkout_context": checkout_context} if checkout_context is not None else None
    active = required(root, task)
    if args.job is None:
        if active:
            raise ValueError("Register governing work before dispatch and pass its --job to capture_check")
        return None, None
    if checkout_context and checkout_context.get("review_policy_revisions") and not active:
        raise ValueError("Detailed collection is disabled at this execution boundary; reconcile the previously registered job without new optional dispatch")
    state = load(root)
    job = state["jobs"].get(args.job)
    if job is None:
        raise ValueError("Register governing job before dispatch: " + args.job)
    if "receipt" in job or "collection" in job:
        raise ValueError("Governing job already dispatched or reconciled: " + args.job)
    if (job["candidate"], job["gate"], job["owner"]) != (args.candidate, args.gate, args.owner or "controller"):
        raise ValueError("Recorder candidate, gate or owner differs from governing job " + args.job)
    if job.get("request_sha256") not in (None, request_digest(request)):
        raise ValueError("Recorder request differs from the configured gate for governing job " + args.job)
    return state, job


def attach(root, args, receipt, request, checkout_context=None):
    """Reserve the exact recorder output before exposing a running attempt."""
    with transaction(root):
        state, job = recording_job(root, args, request, checkout_context)
        if job is not None:
            job["receipt"] = str(receipt.relative_to(root))
            save(root, state)


def receipt_path(root, value):
    path = (root / value).resolve()
    if root not in path.parents or path.name not in ("run.json", "reuse.json"):
        raise ValueError("Governing receipt must be a recorder receipt inside the evidence directory")
    return path


def recorder_result(root, job, path):
    from capture_check import digest
    result = read(path)
    if (result.get("governing_job"), result.get("candidate")) != (job["id"], job["candidate"]):
        raise ValueError("Receipt belongs to different governing work than job " + job["id"])
    status = result.get("status")
    if path.name == "reuse.json":
        source = receipt_path(root, str(Path(result["source_run_id"]) / "run.json"))
        if digest(source) != result["source_receipt_sha256"]:
            raise ValueError("Recorder reuse source changed for job " + job["id"])
        return "reused"
    if status not in ("finished", "interrupted", "unavailable", "checkout-drift"):
        return None
    output = result.get("output", {})
    if output.get("sha256") and (output.get("path") != "output.log"
                                or digest(path.parent / "output.log") != output["sha256"]):
        raise ValueError("Recorder output changed for job " + job["id"])
    if status == "finished":
        if output.get("status") != "complete" or not output.get("sha256") or type(result.get("exit_code")) is not int:
            raise ValueError("Incomplete terminal recorder output for job " + job["id"])
        return "passed" if result["exit_code"] == 0 else "failed"
    return status


def collect(root, job_id, receipt, interrupted):
    from capture_check import digest
    state = load(root)
    job = state["jobs"].get(job_id)
    if job is None:
        raise ValueError("Unknown governing job " + str(job_id))
    if bool(receipt) == bool(interrupted and interrupted.strip()):
        raise ValueError("Reconcile the exact --receipt or document --interrupted work")
    path = receipt_path(root, job["receipt"]) if "receipt" in job else None
    if receipt:
        if path is None or receipt_path(root, receipt) != path:
            raise ValueError("Receipt does not match the registered attempt for job " + job_id)
        outcome = recorder_result(root, job, path)
        if outcome is None:
            raise ValueError("Recorder has no terminal receipt for job " + job_id)
        collection = {"outcome": outcome, "sha256": digest(path)}
    else:
        if path is not None and path.exists() and recorder_result(root, job, path) is not None:
            raise ValueError("Collect the existing terminal receipt for job " + job_id)
        collection = {"outcome": "interrupted", "reason": interrupted,
                      "sha256": digest(path) if path and path.exists() else None}
    old = job.get("collection")
    if old is not None and old != collection:
        raise ValueError("Governing collection changed for job " + job_id + "; keep the original and register a new attempt")
    if old is None:
        job["collection"] = collection
        save(root, state)
    return job


def snapshot(root, task):
    """Observe each registered attempt; finishing and collecting are distinct."""
    from capture_check import digest
    tracked = required(root, task)
    state = load(root) if tracked or retained(root) else {"jobs": {}, "confirmation": None}
    rows, outstanding, latest = [], [], {}
    for job in sorted(state["jobs"].values(), key=lambda row: row["sequence"]):
        row = dict(job)
        path = receipt_path(root, job["receipt"]) if "receipt" in job else None
        collection = job.get("collection")
        try:
            observed = digest(path) if path and path.exists() else None
            row["observed_sha256"] = observed
            if collection:
                if observed != collection["sha256"]:
                    raise ValueError("Collected receipt changed")
                if "reason" not in collection and recorder_result(root, job, path) != collection["outcome"]:
                    raise ValueError("Collected receipt no longer verifies")
                row["state"] = "collected"
            elif path is None:
                row.update(state="queued", reason="Wait for dispatch or reconcile the undispatched job")
            else:
                outcome = recorder_result(root, job, path) if observed else None
                row.update(state="uncollected" if outcome else "running",
                           reason="Collect the exact terminal receipt" if outcome else "Wait for the terminal recorder receipt")
                if outcome:
                    row["outcome"] = outcome
        except (OSError, KeyError, ValueError, TypeError) as error:
            row.update(state="unverified", reason=str(error))
        rows.append(row)
        if row["candidate"] == task["candidate"]:
            latest[row["gate"], row["name"]] = row
        if row["state"] != "collected":
            outstanding.append({"job": row["id"], "gate": row["gate"], "receipt": row.get("receipt"),
                                "state": row["state"], "reason": row["reason"]})
    return {"required": tracked, "jobs": rows, "outstanding": outstanding,
            "confirmation": state["confirmation"],
            "latest": [row for row in latest.values() if row["state"] == "collected"]}


def confirm(root, candidate, basis, collection):
    if collection["outstanding"]:
        raise ValueError("Reconcile governing work before confirmation: " +
                         ", ".join(row["job"] for row in collection["outstanding"]))
    state = load(root)
    confirmation = {"candidate": candidate, "basis_sha256": basis}
    if state["confirmation"] != confirmation:
        state["confirmation"] = confirmation
        save(root, state)
    return confirmation
