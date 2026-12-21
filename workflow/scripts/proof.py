"""Project-independent acceptance and review obligations for a selected flight.

The adapter owns the private evidence root and records actual reviewer output.
These checks validate provenance and completeness, not the meaning of a test.
The independent reviewer must still judge whether its assertions prove acceptance.
"""

import hashlib
import fcntl
import json
import re
import time
from pathlib import Path

from capture_check import digest, write_json

IDENTIFIER = re.compile(r"[a-zA-Z0-9_-]+")
PASS = {"passed", "reused", "reusable"}
OUTCOMES = {"passed", "skipped", "expected_failures", "failed"}
INCREMENTAL_PROTOCOL = "incremental-v1"
LEGACY_WORKFLOW = "legacy-v1"
CURRENT_WORKFLOW = "ui-after-plan-v1"


def effective_review_policy(task, root=None):
    """Read the flight policy from its verified checkout or retained contract.

    Markerless contracts and standalone callers preserve the historical policy.
    A mutable task cannot override either the original selected checkout or the
    policy already frozen at preflight.
    """
    from project_config import normalize_review_policy
    path = root / "acceptance-contract.json" if root is not None else None
    captured = read(path) if path is not None and path.exists() else None
    context = task.get("_checkout_context") or {}
    selected = (normalize_review_policy(context.get("original_review_policy", context.get("review_policy")))
                if context.get("status") == "verified" else None)
    if captured is not None:
        original = normalize_review_policy(captured.get("review_policy"))
        if selected is not None and selected != original:
            raise ValueError("Captured review policy differs from the verified flight checkout")
    elif selected is not None:
        original = selected
    else:
        original = normalize_review_policy(task.get("review_policy"))
    if "review_policy" in task and normalize_review_policy(task["review_policy"]) != original:
        raise ValueError("The captured original review policy cannot change during a flight; revise through owner approval")
    if context.get("status") == "verified":
        return normalize_review_policy(context.get("review_policy"))
    return original


def final_review_role(policy):
    if policy["evidence_review"]:
        return "EVIDENCE"
    if policy["code_review"]:
        return "CODE"
    return None


def policy_revision(task):
    return (task.get("_checkout_context") or {}).get("review_policy_revision")


def workflow_version(task, root=None, *, fresh=False):
    """A captured contract wins over mutable task defaults, including old flights."""
    path = root / "acceptance-contract.json" if root is not None else None
    captured = read(path) if path is not None and path.exists() else None
    version = (captured.get("workflow_version", LEGACY_WORKFLOW) if captured is not None
               else task.get("workflow_version", CURRENT_WORKFLOW if fresh else LEGACY_WORKFLOW))
    if version not in (LEGACY_WORKFLOW, CURRENT_WORKFLOW):
        raise ValueError("Unknown captured workflow_version")
    if task.get("workflow_version", version) != version:
        raise ValueError("Captured workflow order cannot change during a flight; retain it on resume")
    return version


def identifier(value):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError("Expected a nonempty identifier containing letters, digits, _ or -")
    return value


def nonempty(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected a nonempty explanation or reference")
    return value


def inside(root, name):
    path = (root / nonempty(name)).resolve()
    if root not in path.parents:
        raise ValueError("Evidence reference escapes the task evidence root")
    return path


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def criteria(task, root=None):
    items = task["acceptance"]
    if not isinstance(items, list) or not items:
        raise ValueError("Acceptance needs structured criteria with IDs, descriptions, and proofs")
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Acceptance needs structured criteria, not unverified prose")
        key = identifier(item["id"])
        if key in seen:
            raise ValueError("Acceptance criterion IDs must be unique")
        seen.add(key)
        nonempty(item["description"])
        if not isinstance(item["proofs"], list) or not item["proofs"]:
            raise ValueError("Every acceptance criterion needs a verification method")
        for proof in item["proofs"]:
            kind = proof["kind"]
            if kind == "check":
                identifier(proof["gate"])
                nonempty(proof["assertion"])
                if "tests" in proof:
                    test_names(proof["tests"])
            elif kind == "owner":
                nonempty(proof["reference"])
            elif kind == "review":
                if item.get("automatable") is not False:
                    raise ValueError("Review-only proof needs an explicitly non-automatable criterion")
                nonempty(item["reason"])
                nonempty(proof["assertion"])
            else:
                raise ValueError("Unknown acceptance verification method")
    from behavior import acceptance_cases
    acceptance_cases(task, root)
    return items


def test_names(names):
    if (not isinstance(names, list) or not names or any(not isinstance(n, str) or not n.strip() for n in names)
            or len(set(names)) != len(names)):
        raise ValueError("Expected unique nonempty test identities")
    return set(names)


def owner_decision(root, reference, candidate, key, value, *, bindings=None):
    path = inside(root, reference)
    raw = path.read_bytes()
    decision = json.loads(raw)
    if (decision.get("candidate") != candidate or decision.get(key) != value
            or any(decision.get(name) != expected for name, expected in (bindings or {}).items())
            or decision.get("accepted") is not True or decision.get("authority") != "owner"):
        raise ValueError("Current explicit owner decision required")
    nonempty(decision["source"])
    nonempty(decision["reason"])
    return {"reference": reference, "sha256": hashlib.sha256(raw).hexdigest(), "reason": decision["reason"]}


def gate_contracts(task):
    # Ownership can move to the controller and reuse receipts change per run;
    # neither is permission to change what a required gate proves or when it runs.
    return {g["id"]: {"request": g["request"], "coverage": g.get("coverage"),
                      "phase": g.get("phase", "authoritative")} for g in task["gates"]}


def preserves_gates(previous, current):
    frozen = previous.get("gates")
    return isinstance(frozen, dict) and all(current.get(key) == value for key, value in frozen.items())


def review_protocol(root):
    """Only a retained pre-marker contract selects the legacy default."""
    path = root / "acceptance-contract.json" if root is not None else None
    if path is None or not path.exists():
        return INCREMENTAL_PROTOCOL
    contract = read(path)
    if "review_protocol" not in contract:
        return "legacy"
    if contract["review_protocol"] != INCREMENTAL_PROTOCOL:
        raise ValueError("Unknown frozen review_protocol")
    return INCREMENTAL_PROTOCOL


def incremental_configuration(task, root):
    if not effective_review_policy(task, root)["detailed_evidence"]:
        return None
    protocol = review_protocol(root)
    if protocol == "legacy" and "incremental" not in task:
        from governing_evidence import required
        if root is None or not required(root, task):
            return None
    configured = task.get("incremental", {})
    if not isinstance(configured, dict):
        raise ValueError("incremental must be an object")
    result = {"access_report": "reviewer-access.json", **configured}
    if (protocol == INCREMENTAL_PROTOCOL and root is not None
            and (root / "acceptance-contract.json").exists()
            and "accepted_validation" not in configured and "review_validation" in task
            and "review_superseded" not in task):
        result["accepted_validation"] = {"record": task["review_validation"]}
    return result


def declared_dependencies(task):
    """Initial claim bindings are declarations, never accepted proof."""
    return [{"id": "criterion-" + item["id"], "criterion": item["id"],
             "gates": sorted({proof["gate"] for proof in item["proofs"] if proof["kind"] == "check"}),
             "claim_sha256": content_hash(item), "state": "new"} for item in criteria(task)]


def freeze(task, root, amendment=None):
    """Do not silently erase or weaken an earlier task contract on resume."""
    from configuration import validate_config
    validate_config(task, root)
    path = root / "acceptance-contract.json"
    previous = read(path) if path.exists() else None
    from project_config import normalize_review_policy
    policy = effective_review_policy(task, root)
    incremental_configuration(task, root)
    if previous is None and not policy["detailed_evidence"] and task.get("governing_evidence") is True:
        raise ValueError("Detailed evidence is disabled; do not request optional governing evidence collection")
    baseline = task.get("baseline_candidate", (previous or {}).get("baseline_candidate", task["candidate"]))
    nonempty(baseline)
    if previous is not None and "baseline_candidate" not in previous and "baseline_candidate" not in task:
        raise ValueError("Legacy flight needs its retained original baseline_candidate for explicit contract migration")
    contract = {"acceptance": criteria(task, root), "required_gates": sorted(g["id"] for g in task["gates"]),
                "gates": gate_contracts(task), "baseline_candidate": baseline}
    if previous is None or "review_policy" in previous:
        contract["review_policy"] = (normalize_review_policy(previous.get("review_policy")) if previous is not None
                                     else normalize_review_policy((task.get("_checkout_context") or {}).get("original_review_policy", policy)))
    version = workflow_version(task, root, fresh=True)
    if previous is None or "workflow_version" in previous:
        contract["workflow_version"] = version
    if previous is None:
        contract["review_protocol"] = INCREMENTAL_PROTOCOL
    elif "review_protocol" in previous:
        contract["review_protocol"] = previous["review_protocol"]
    if (previous or {}).get("governing_evidence") is True or task.get("governing_evidence") is True:
        contract["governing_evidence"] = True
    for item in contract["acceptance"]:
        for proof in item["proofs"]:
            if proof["kind"] == "check" and proof["gate"] not in contract["required_gates"]:
                raise ValueError("Acceptance proof names an unconfigured required gate")
    if previous is not None:
        changed = (previous["acceptance"] != contract["acceptance"]
                   or not preserves_gates(previous, contract["gates"])
                   or previous.get("baseline_candidate") != baseline)
        if changed:
            if amendment is None:
                raise ValueError("Frozen scope changed; record the owner's scope instruction with --amend-contract")
            decision = owner_decision(root, amendment, task["candidate"], "previous_contract_sha256", digest(path))
            contract["amendment"] = decision
        if (changed or set(previous["required_gates"]) != set(contract["required_gates"])
                or previous.get("governing_evidence") != contract.get("governing_evidence")):
            history = root / "contracts"
            history.mkdir(mode=0o700, exist_ok=True)
            (history / (digest(path) + ".json")).write_bytes(path.read_bytes())
            write_json(path, contract)
    else:
        write_json(path, contract)
    return {"path": str(path), "sha256": digest(path)}


def contract_status(task, root):
    try:
        items = criteria(task, root)
        contract = read(root / "acceptance-contract.json")
        review_protocol(root)
        workflow_version(task, root)
        effective_review_policy(task, root)
        valid = (contract["acceptance"] == items
                 and preserves_gates(contract, gate_contracts(task))
                 and isinstance(contract.get("baseline_candidate"), str)
                 and bool(contract["baseline_candidate"].strip())
                 and task.get("baseline_candidate", contract["baseline_candidate"]) == contract["baseline_candidate"])
        if not valid:
            raise ValueError("Frozen acceptance or required gates changed")
        return items, None
    except (OSError, KeyError, TypeError, ValueError) as error:
        return [], str(error)


def passed_tests(check, names):
    required = test_names(names)
    verified = check.get("coverage", {}).get("verified", {})
    return required <= set(verified.get("passed_tests", []))


def acceptance_status(task, root, checks):
    items, error = contract_status(task, root)
    if error:
        return {"criteria": [], "blockers": ["acceptance contract"], "reason": error}
    by_gate = {g["id"]: g for g in checks}
    rows, blockers = [], []
    for item in items:
        proofs = []
        for proof in item["proofs"]:
            state = "unverified"
            row = dict(proof)
            try:
                if proof["kind"] == "check":
                    gate = by_gate[proof["gate"]]
                    if gate["status"] in PASS and ("tests" not in proof or passed_tests(gate, proof["tests"])):
                        state = "verified"
                    row["receipt"] = gate.get("receipt")
                elif proof["kind"] == "owner":
                    path = inside(root, proof["reference"])
                    decision = read(path)
                    if (decision["candidate"] == task["candidate"] and decision["criterion"] == item["id"]
                            and decision["accepted"] is True and decision["authority"] == "owner"
                            and nonempty(decision["source"]) and nonempty(decision["reason"])):
                        state = "verified"
                    row["sha256"] = digest(path)
                else:
                    state = "review-required"
            except (OSError, KeyError, TypeError, ValueError):
                pass
            proofs.append(dict(row, status=state))
        ready = all(p["status"] in ("verified", "review-required") for p in proofs)
        # A failed required gate already blocks the enclosing packet. Reserve a
        # separate acceptance blocker for missing mappings, decisions, or assertions.
        extra = any(p["status"] == "unverified" and
                    (p["kind"] != "check" or by_gate.get(p.get("gate"), {}).get("status") in PASS
                     or p.get("gate") not in by_gate) for p in proofs)
        if not ready and extra:
            blockers.append("acceptance:" + item["id"])
        rows.append({"id": item["id"], "description": item["description"], "proofs": proofs,
                     "ready_for_review": ready})
    return {"criteria": rows, "blockers": blockers}


def ledger(root):
    path = root / "review-obligations.json"
    return read(path) if path.exists() else {"requests": {}, "findings": {}}


def record_review(task, root, path, before_record=None):
    with (root / "review-obligations.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _record_review(task, root, path, before_record)


def _record_review(task, root, path, before_record=None):
    """Retain native reviewer output and append obligations; omission cannot clear them."""
    from handoff_schema import response
    raw, review, _ = response(root, path, "review")
    _, contract_error = contract_status(task, root)
    if contract_error:
        raise ValueError(contract_error)
    # Missing arrays are an incomplete review, never an implicit zero finding.
    if not isinstance(review, dict):
        raise ValueError("Native reviewer output must be a complete object")
    nonempty(review["coverage"])
    if not isinstance(review["findings"], list) or not isinstance(review["test_requests"], list):
        raise ValueError("Native review requires explicit findings and test_requests arrays")
    if review["verdict"] not in ("APPROVE", "APPROVE_WITH_NITS", "APPROVE_WITH_OBSERVATIONS", "REVISE"):
        raise ValueError("Native review needs a recognized verdict")
    for field in ("criteria", "challenge"):
        if field not in review:
            raise ValueError("Native review is incomplete")
    if review["candidate"] != task["candidate"] or review["role"] not in ("CODE", "EVIDENCE"):
        raise ValueError("Reviewer role or candidate does not match")
    policy = effective_review_policy(task, root)
    if not policy["code_review" if review["role"] == "CODE" else "evidence_review"]:
        raise ValueError("Native reviewer role is disabled by the captured review policy")
    if review.get("phase") not in (None, "code", "final", "disposition"):
        raise ValueError("Unknown native review phase")
    known = {c["id"] for c in criteria(task, root)}
    packet = None
    final_code = review["role"] == "CODE" and review.get("phase") == "final"
    if final_code and final_review_role(policy) != "CODE":
        raise ValueError("CODE is not the authorized final reviewer for this policy")
    if incremental_configuration(task, root) is not None or (not policy["detailed_evidence"] and review["role"] == "CODE"):
        from handoff import build_packet, code_review_packet, code_decision_basis
        packet = (code_review_packet(task, root) if review.get("phase") == "code"
                  or (not policy["evidence_review"] and review["role"] == "CODE" and not final_code)
                  else build_packet(task, root, final=True, final_code=final_code))
        if review.get("decision_basis_sha256") != code_decision_basis(packet):
            raise ValueError("Native incremental review needs the current decision_basis_sha256" if "incremental_evidence" in packet
                             else "Native CODE review needs the current compact decision_basis_sha256")
        if (not policy["evidence_review"] and review["role"] == "CODE"
                and (review.get("phase") == "code" and packet.get("action") == "blocked"
                     or final_code and not packet.get("ready_for_review"))):
            raise ValueError("Native CODE review needs verified current proof and reviewer access")
    if not policy["detailed_evidence"] and review.get("phase") not in ("code", "final", "disposition"):
        raise ValueError("Native CODE review requires the explicit review phase")
    dependencies = {"criterion-" + key for key in known}
    for item in review["findings"] + review["test_requests"]:
        if any(key not in dependencies for key in item.get("dependency_ids", [])):
            raise ValueError("Review dependency_ids names an unknown accepted dependency")
    state = ledger(root)
    source = hashlib.sha256(raw).hexdigest()
    additions = {"requests": [], "findings": []}
    for request in review["test_requests"]:
        identifier(request["id"])
        if request["criterion"] not in known:
            raise ValueError("Reviewer test request names an unknown criterion")
        for field in ("input", "expected", "reason"):
            nonempty(request[field])
        additions["requests"].append(request)
    for finding in review["findings"]:
        identifier(finding["id"])
        if finding["kind"] not in ("functional", "process", "nit"):
            raise ValueError("Every finding needs its actual kind")
        if finding["severity"] not in ("BLOCKER", "CONCERN", "NIT"):
            raise ValueError("Unknown finding severity")
        nonempty(finding["reference"])
        nonempty(finding["impact"])
        if finding["kind"] == "functional":
            additions["findings"].append(finding)
    for group, items in additions.items():
        for item in items:
            old = state[group].get(item["id"])
            kind = "test-request" if group == "requests" else "functional-finding"
            if kind + ":" + item["id"] in state.get("withdrawals", {}):
                raise ValueError("A recurrent claim needs a new identity; withdrawn history cannot be silently reopened")
            if old and old["spec"] != item:
                raise ValueError("An earlier review obligation cannot be overwritten")
            if not old:
                state[group][item["id"]] = {"spec": item, "candidate": review["candidate"],
                                             "role": review["role"], "review_sha256": source,
                                             "recorded_at": time.time()}
    # Process findings do not require a functional before/after test, but a
    # policy revision cannot silently dismiss an unresolved reviewer judgment.
    process_path = root / "process-findings.json"
    process = retained_process_findings(task, root)
    reported_process = {item["id"]: item for item in review["findings"] if item["kind"] == "process"}
    current_process = {key: item for key, item in reported_process.items() if item["severity"] in ("BLOCKER", "CONCERN")}
    resolved = {item["id"]: item for item in review.get("resolved_process_findings", [])}
    if len(resolved) != len(review.get("resolved_process_findings", [])) or not set(resolved) <= set(process):
        raise ValueError("Unknown or duplicate process finding resolution")
    evidence = ((packet or {}).get("code_evidence") or (packet or {}).get("incremental_evidence") or {})
    bound_statements = evidence.get("decision_basis", {}).get("process_findings", [])
    complete = False
    if packet is None and review["verdict"] != "REVISE":
        # Legacy exact-source acknowledgment retains its original review
        # protocol. It still requires an explicit finding digest, since no
        # decision-basis packet can establish an implicit resolution.
        complete = (len(review["criteria"]) == len(known)
                    and {row["id"] for row in review["criteria"]} == known
                    and all(row.get("sufficient") is True for row in review["criteria"]))
    if (evidence.get("access_status") in ("verified", "reused") and review["verdict"] != "REVISE"
            and packet.get("action") != "blocked" and packet.get("ready_for_review", True)):
        if "code_assessment_scope" in packet:
            from handoff import code_assessment_blockers
            complete = not code_assessment_blockers(packet["code_assessment_scope"], review)
        else:
            from behavior import assessment_blockers
            complete = (len(review["criteria"]) == len(known)
                        and {row["id"] for row in review["criteria"]} == known
                        and all(row.get("sufficient") is True for row in review["criteria"])
                        and not assessment_blockers(review, packet["behavior_evidence"]))
    for key, previous in process.items():
        if key in current_process or valid_process_resolution(root, previous):
            continue
        if not valid_process_origin(root, previous):
            continue
        statement = process_statement(previous)
        bound = statement in bound_statements
        same_review_scope = (previous["role"] == review["role"] and previous.get("phase") == review.get("phase")
                             and previous.get("review_policy_revision") == policy_revision(task))
        authorized_final = review.get("phase") not in ("code", "disposition") and review["role"] == final_review_role(policy)
        explicit = resolved.get(key)
        explicit_digest = explicit.get("finding_review_sha256") if explicit else None
        explicit_current = explicit and (explicit_digest == statement["review_sha256"] or bound and explicit_digest is None)
        # A repeated finding ID (even a NIT) is not a resolution. A current
        # approval can implicitly resolve a bound statement only within the
        # original review scope when it does not report that finding again.
        implicit_current = bound and same_review_scope and key not in reported_process and explicit is None
        if complete and (implicit_current or explicit_current and (same_review_scope or authorized_final)):
            if previous.get("resolved_by"):
                previous.setdefault("resolution_history", []).append(previous["resolved_by"])
            previous["resolved_by"] = {"review_sha256": source,
                "reason": explicit["reason"] if explicit else "Current independent assessment resolved this process finding",
                "statement_sha256": content_hash(statement), "decision_basis_sha256": review.get("decision_basis_sha256"),
                "review_scope": {"candidate": review["candidate"], "role": review["role"], "phase": review.get("phase"),
                                 "policy_revision": policy_revision(task), "policy": policy}}
    for key, item in current_process.items():
        previous = process.get(key)
        history = list(previous.get("history", [])) if previous else []
        # Exact native replay cannot issue a new statement. Keep the latest
        # provenance, including when a historical legacy response is replayed.
        if previous and (previous["review_sha256"] == source or any(row["review_sha256"] == source for row in history)):
            continue
        if (previous and previous["spec"]["severity"] == "BLOCKER" and item["severity"] == "CONCERN"
                and not process_finding_disposition(task, root, key, previous)):
            raise ValueError("Resolve the exact retained process blocker before restating it as an observation; use a new ID for a separate concern")
        # A fresh native judgment is a new statement even when its finding
        # text is unchanged. The native SHA binds its actual scope and dispatch.
        if previous:
            history.append({name: value for name, value in previous.items() if name != "history"})
        process[key] = {"spec": item, "role": review["role"], "phase": review.get("phase"),
                        "candidate": review["candidate"], "review_sha256": source,
                        "review_policy_revision": policy_revision(task), "review_verdict": review["verdict"], "history": history}
    from disposition import acknowledge
    withdrawals, revisions = acknowledge(task, root, state, review, source)
    if withdrawals:
        state.setdefault("withdrawals", {}).update(withdrawals)
    if revisions:
        state.setdefault("withdrawal_history", []).extend(revisions)
    # Exact rejected originals have already been retained, and every binding
    # and obligation has been validated. Retire prior reuse before publishing
    # this bound judgment, never in response to an invalid submission.
    if before_record is not None:
        before_record(review, source)
    directory = root / "reviews"
    directory.mkdir(mode=0o700, exist_ok=True)
    retained = directory / (source + ".json")
    if not retained.exists():
        retained.write_bytes(raw)
    write_json(root / "review-obligations.json", state)
    if process:
        write_json(process_path, process)
    return review


def retained_artifact(root, receipt_path, artifact):
    path = inside(root, receipt_path)
    receipt = read(path)
    run = path.parent
    request = receipt["request"]
    # Validate every retained output and input binding, including a deliberately failing reproduction.
    if (receipt["status"] != "finished" or receipt.get("owner") != "controller"
            or not receipt.get("inputs_before") or receipt["inputs_before"] != receipt["inputs_after"]
            or receipt["output"]["path"] != "output.log"
            or receipt["output"]["status"] != "complete"
            or digest(run / "output.log") != receipt["output"]["sha256"]):
        raise ValueError("Regression receipt is incomplete or not controller verified")
    for index, name in enumerate(request["artifacts"]):
        if digest(run / f"artifact-{index}") != receipt["artifacts"][name]:
            raise ValueError("Regression artifact was changed")
    index = request["artifacts"].index(artifact)
    return receipt, run / f"artifact-{index}"


def report_tests(path, outcome):
    report = read(path)
    if set(report) != OUTCOMES:
        raise ValueError("Behavior report needs the four coverage outcome lists")
    seen = set()
    for names in report.values():
        if not isinstance(names, list) or any(not isinstance(n, str) or not n.strip() or n in seen for n in names):
            raise ValueError("Behavior test identities must be unique")
        if len(set(names)) != len(names):
            raise ValueError("Duplicate behavior test identity")
        seen.update(names)
    return set(report[outcome])


def obligations_status(task, root, checks, code=False):
    from disposition import verified as withdrawn, pending as refutation, key as withdrawal_key
    state = ledger(root)
    by_gate = {g["id"]: g for g in checks}
    blockers, rows, exceptions = [], [], []
    for key, request in state["requests"].items():
        if code and request["role"] != "CODE":
            continue
        if withdrawal_key("test-request", key) in state.get("withdrawals", {}):
            valid = withdrawn(task, root, state, "test-request", key)
            rows.append({"id": key, "kind": "test-request", "spec": request["spec"],
                         "verified": valid, "withdrawn": valid, "withdrawal_invalid": not valid})
            if not valid:
                blockers.append("withdrawal-evidence:test-request:" + key)
            continue
        valid = False
        try:
            proof = task["request_checks"][key]
            check = by_gate[proof["gate"]]
            valid = (check["status"] in PASS and check.get("owner") == "controller"
                     and check.get("started_at", 0) >= request["recorded_at"]
                     and nonempty(proof["assertion"]) and passed_tests(check, proof["tests"]))
        except (OSError, KeyError, TypeError, ValueError):
            pass
        rows.append({"id": key, "kind": "test-request", "spec": request["spec"], "verified": bool(valid),
                     "refutation": refutation(task, root, state, "test-request", key)})
        if not valid:
            blockers.append("test-request:" + key)
    for key, finding in state["findings"].items():
        if code and finding["role"] != "CODE":
            continue
        if withdrawal_key("functional-finding", key) in state.get("withdrawals", {}):
            valid = withdrawn(task, root, state, "functional-finding", key)
            rows.append({"id": key, "kind": "functional-finding", "verified": valid,
                         "withdrawn": valid, "withdrawal_invalid": not valid})
            if not valid:
                blockers.append("withdrawal-evidence:functional-finding:" + key)
            continue
        valid = False
        try:
            proof = task["regressions"][key]
            if "exception" in proof:
                decision = owner_decision(root, proof["exception"], task["candidate"], "finding", key)
                exceptions.append(dict(decision, finding=key))
                rows.append({"id": key, "kind": "functional-finding", "verified": True,
                             "owner_exception": decision})
                continue
            before, before_report = retained_artifact(root, proof["before"], proof["report"])
            check = by_gate[proof["after_gate"]]
            after_path = str(Path(check["receipt"]).relative_to(root))
            after, after_report = retained_artifact(root, after_path, proof["report"])
            tests = test_names(proof["tests"])
            # Identical retained test specification/fixture manifests must govern both runs.
            spec = proof["spec"]
            valid = (before["candidate"] == finding["candidate"] and before["exit_code"] != 0
                     and after["candidate"] == task["candidate"] and check["status"] in PASS
                     and before["artifacts"][spec] == after["artifacts"][spec]
                     and tests <= report_tests(before_report, "failed")
                     and tests <= report_tests(after_report, "passed"))
        except (OSError, KeyError, TypeError, ValueError):
            pass
        rows.append({"id": key, "kind": "functional-finding", "spec": finding["spec"], "verified": bool(valid),
                     "refutation": refutation(task, root, state, "functional-finding", key)})
        if not valid:
            blockers.append("regression:" + key)
    return {"obligations": rows, "blockers": blockers, "owner_exceptions": exceptions}


def retained_process_findings(task, root):
    path = root / "process-findings.json"
    process = read(path) if path.exists() else {}
    if not (task.get("_checkout_context") or {}).get("review_policy_revisions"):
        return process
    # Pre-revision flights may have a current process REVISE from the legacy
    # reviewer protocol. Preserve exact current native references without
    # rescanning or reclassifying historical approval archives.
    known = []
    early_file = root / "early-code-current.json"
    if early_file.exists():
        known.append(read(early_file)["sha256"])
    superseded = task.get("review_superseded") or {}
    if superseded.get("verdict") == "REVISE" and superseded.get("review_sha256"):
        known.append(superseded["review_sha256"])
    checkpoint = (task.get("review_checkpoint") or {}).get("incremental_context", {}).get("native_review", {})
    if checkpoint.get("sha256"):
        known.append(checkpoint["sha256"])
    for sha in known:
        native = inside(root, "reviews/" + sha + ".json")
        if digest(native) != sha:
            raise ValueError("Current retained reviewer provenance changed before policy revision")
        judgment = read(native)
        if judgment.get("verdict") not in ("REVISE", "APPROVE_WITH_OBSERVATIONS"):
            continue
        for finding in judgment.get("findings", []):
            if finding.get("kind") == "process" and finding.get("severity") in ("BLOCKER", "CONCERN"):
                process.setdefault(finding["id"], {"spec": finding, "role": judgment["role"],
                    "phase": judgment.get("phase"), "candidate": judgment["candidate"],
                    "review_sha256": sha, "review_verdict": judgment["verdict"]})
    return process


def process_statement(item):
    """Preserve the immutable statement separately from its resolution."""
    return {key: item.get(key) for key in ("spec", "role", "phase", "candidate", "review_sha256",
                                           "review_policy_revision", "review_verdict")}


def process_decision_statements(task, root, target):
    """Bind governing process judgments and earlier restatements in order.

    A REVISE finding changes the decision basis even when the candidate and all
    native check receipts are unchanged. Resolving it leaves the reviewed
    statement and its provenance intact. Ordinary approving observations are
    governed by candidate-specific owner approval; they cannot be omitted to
    silently resolve an outstanding concern from an older assessment.
    """
    result = []
    for key, item in sorted(retained_process_findings(task, root).items()):
        for row in [*item.get("history", []), item]:
            if target != "final" and row["role"] != "CODE":
                continue
            if row["spec"]["severity"] != "BLOCKER":
                verdict = row.get("review_verdict")
                if verdict is None:
                    try:
                        if valid_process_origin(root, row):
                            verdict = native_process_review(root, row["review_sha256"])["verdict"]
                    except (OSError, KeyError, TypeError, ValueError):
                        pass
                # Classify each immutable statement separately. An approving
                # restatement must not add its own native SHA to its premises
                # merely because an earlier statement belonged to a REVISE.
                # Unknown legacy origins remain subject to provenance checks.
                if verdict in ("APPROVE", "APPROVE_WITH_NITS", "APPROVE_WITH_OBSERVATIONS"):
                    continue
            result.append(process_statement(row))
    return result


def native_process_review(root, sha):
    raw = inside(root, "reviews/" + sha + ".json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != sha:
        raise ValueError("Retained native review changed")
    return json.loads(raw)


def valid_process_origin(root, item):
    try:
        native = native_process_review(root, item["review_sha256"])
        return (item["spec"] in native["findings"] and item["role"] == native["role"]
                and item["candidate"] == native["candidate"] and item.get("phase") == native.get("phase")
                and native["verdict"] in ("APPROVE", "APPROVE_WITH_NITS", "APPROVE_WITH_OBSERVATIONS", "REVISE")
                and item.get("review_verdict") in (None, native["verdict"]))
    except (OSError, KeyError, TypeError, ValueError):
        return False


def bind_process_statements(task, root, target, require):
    statements = process_decision_statements(task, root, target)
    blockers = []
    for statement in statements:
        sha = statement["review_sha256"]
        if require("reviews/" + sha + ".json") != sha or not valid_process_origin(root, statement):
            blockers.append("process finding provenance:" + statement["spec"]["id"])
    return statements, blockers


def valid_process_resolution(root, item):
    """Verify the same exact reconciliation for recording and projection."""
    try:
        resolution = item["resolved_by"]
        if not valid_process_origin(root, item) or resolution["statement_sha256"] != content_hash(process_statement(item)):
            return False
        judgment = native_process_review(root, resolution["review_sha256"])
        if (judgment["verdict"] not in ("APPROVE", "APPROVE_WITH_NITS", "APPROVE_WITH_OBSERVATIONS")
                or resolution["decision_basis_sha256"] != judgment.get("decision_basis_sha256")
                or not nonempty_text(resolution["reason"])):
            return False
        basis = judgment.get("decision_basis_sha256")
        basis_bound = isinstance(basis, str) and bool(re.fullmatch(r"[a-f0-9]{64}", basis))
        explicit = next((row for row in judgment.get("resolved_process_findings", [])
                         if row["id"] == item["spec"]["id"]), None)
        explicit_digest = explicit.get("finding_review_sha256") if explicit else None
        exact_explicit = bool(explicit and explicit_digest == item["review_sha256"])
        bound_explicit = bool(explicit and explicit_digest is None and basis_bound)
        scope = resolution.get("review_scope")
        revision = item.get("review_policy_revision")
        resolving_policy = None
        if scope is not None:
            if (scope["candidate"] != judgment["candidate"] or scope["role"] != judgment["role"]
                    or scope["phase"] != judgment.get("phase")):
                return False
            revision = scope["policy_revision"]
            resolving_policy = scope.get("policy")
        if judgment.get("admission_id"):
            # New admitted judgments retain an exact native attempt and its
            # policy revision, not merely matching role and phase labels.
            admission_id = judgment["admission_id"]
            admitted = read(inside(root, "review-admissions/" + admission_id + ".json"))
            if (admitted["admission_id"] != admission_id or admitted["state"] != "completed"
                    or admitted["native_review_sha256"] != resolution["review_sha256"]
                    or admitted["candidate"] != judgment["candidate"] or admitted["role"] != judgment["role"]
                    or admitted["phase"] != (judgment.get("phase") or "final")
                    or admitted["decision_basis_sha256"] != basis
                    or scope is not None and admitted["review_policy_revision"] != revision
                    or resolving_policy is not None and admitted["policy"] != resolving_policy):
                return False
            revision = admitted["review_policy_revision"]
            resolving_policy = admitted["policy"]
        same_scope = (judgment["role"] == item["role"] and judgment.get("phase") == item.get("phase")
                      and revision == item.get("review_policy_revision"))
        repeated = any(finding["kind"] == "process" and finding["id"] == item["spec"]["id"]
                       for finding in judgment.get("findings", []))
        if explicit is not None:
            # A different reviewer scope can resolve the latest exact
            # statement only as the authorized complete final reviewer.
            final_scope = judgment.get("phase") not in ("code", "disposition") and (
                resolving_policy is None or final_review_role(resolving_policy) == judgment["role"])
            return (same_scope or final_scope) and (exact_explicit or bound_explicit)
        return basis_bound and same_scope and not repeated
    except (OSError, KeyError, TypeError, ValueError):
        return False


def process_finding_disposition(task, root, key, item):
    """Current governing proof of resolution, if the original is intact."""
    if not valid_process_origin(root, item):
        return None
    if valid_process_resolution(root, item):
        return {"kind": "reviewer", "resolution": item["resolved_by"]}
    if item["spec"]["severity"] == "CONCERN":
        # A prior successful candidate-specific observation approval may
        # already have explicitly disposed this exact native observation.
        validation = task.get("final_code_validation") if item["role"] == "CODE" else task.get("review_validation")
        if (validation and validation.get("candidate") == task["candidate"] == item["candidate"]
                and validation.get("ready_for_approval") is True and validation.get("verdict") == "APPROVE_WITH_OBSERVATIONS"):
            native_sha = ((validation.get("final_code_binding") or {}).get("review_sha256")
                          or ((validation.get("incremental_context") or {}).get("native_review") or {}).get("sha256"))
            if native_sha == item["review_sha256"]:
                try:
                    decision = owner_decision(root, task["observation_approval"], task["candidate"],
                                              "observations_sha256", validation["observations_sha256"])
                    return {"kind": "owner-observation", "decision": decision}
                except (OSError, KeyError, TypeError, ValueError):
                    pass
    try:
        decision = owner_decision(root, task["process_dispositions"][key], task["candidate"], "finding", key,
                                  bindings={"statement_sha256": content_hash(process_statement(item))})
        return {"kind": "owner-statement", "decision": decision}
    except (OSError, KeyError, TypeError, ValueError):
        return None


def process_disposition_basis(task, root):
    return [{"statement_sha256": content_hash(process_statement(item)),
             "previous_statements": [content_hash(process_statement(row)) for row in item.get("history", [])],
             "disposition": process_finding_disposition(task, root, key, item)}
            for key, item in sorted(retained_process_findings(task, root).items())]


def current_process_observation(task, root, item, review, native_sha):
    # Only this exact native CONCERN is evaluated by the current response's
    # candidate-specific owner-observation gate. Neither an unrelated or
    # downgraded same-ID finding nor a previous assessment qualifies.
    return (review is not None and review.get("verdict") == "APPROVE_WITH_OBSERVATIONS"
            and item["spec"]["severity"] == "CONCERN" and item["review_sha256"] == native_sha
            and item["candidate"] == task["candidate"] == review.get("candidate")
            and item["role"] == review.get("role") and item.get("phase") == review.get("phase")
            and item.get("review_policy_revision") == policy_revision(task)
            and item["spec"] in review.get("findings", []) and valid_process_origin(root, item))


def unresolved_process_findings(task, root, review=None, native_sha=None):
    """Retained process findings must be resolved by review or explicit owner disposition."""
    return [item for key, item in retained_process_findings(task, root).items()
            if not process_finding_disposition(task, root, key, item)
            and not current_process_observation(task, root, item, review, native_sha)]


def verdict_status(task, root, packet, review, native_review_sha256=None):
    blockers = list(packet["blockers"])
    blockers.extend("unresolved process finding:" + item["spec"]["id"]
                    for item in unresolved_process_findings(task, root, review, native_review_sha256))
    role = final_review_role(effective_review_policy(task, root))
    if role is None or review.get("role") != role or review.get("candidate") != task["candidate"]:
        blockers.append("current independent final reviewer")
    reuse = packet.get("reusable_early_code") or {}
    reusing_early = (role == "CODE" and review.get("phase") == "code" and native_review_sha256
                     and reuse.get("sha256") == native_review_sha256)
    if role == "CODE" and review.get("phase") != "final" and not reusing_early:
        blockers.append("full independent final CODE assessment")
    if review.get("phase") in ("code", "disposition") and not reusing_early:
        blockers.append("full independent final review")
    evidence = packet.get("incremental_evidence") or packet.get("code_evidence")
    expected_basis = (reuse["decision_basis_sha256"] if reusing_early else evidence["decision_basis_sha256"] if evidence else None)
    if expected_basis is not None and review.get("decision_basis_sha256") != expected_basis:
        blockers.append("current review decision basis")
    expected_ids = {c["id"] for c in criteria(task, root)}
    assessments = review.get("criteria", [])
    if (not isinstance(assessments, list) or len(assessments) != len(expected_ids)
            or any(not isinstance(c, dict) for c in assessments)
            or {c.get("id") for c in assessments} != expected_ids
            or any(c.get("sufficient") is not True or not isinstance(c.get("reason"), str)
                   or not c["reason"].strip() for c in assessments)):
        blockers.append("reviewer acceptance assessment")
    if not isinstance(review.get("challenge"), str) or not review["challenge"].strip():
        blockers.append("independent boundary challenge assessment")
    from behavior import assessment_blockers
    blockers.extend(assessment_blockers(review, packet["behavior_evidence"]))
    severities = {f["severity"] for f in review.get("findings", [])}
    exceptions = packet["review_obligations"].get("owner_exceptions", [])
    if exceptions:
        severities.add("CONCERN")
    routed = ("REVISE" if "BLOCKER" in severities else "APPROVE_WITH_OBSERVATIONS" if "CONCERN" in severities
              else "APPROVE_WITH_NITS" if "NIT" in severities else "APPROVE")
    if review.get("verdict") != routed:
        blockers.append("verdict does not match findings")
    observations = {"findings": [f for f in review.get("findings", []) if f["severity"] == "CONCERN"],
                    "regression_exceptions": exceptions}
    observation_hash = hashlib.sha256(json.dumps(observations, sort_keys=True).encode()).hexdigest()
    if routed == "REVISE":
        blockers.append("blocking finding")
    elif routed == "APPROVE_WITH_OBSERVATIONS":
        try:
            owner_decision(root, task["observation_approval"], task["candidate"], "observations_sha256", observation_hash)
        except (OSError, KeyError, TypeError, ValueError):
            blockers.append("explicit owner approval of observations")
    result = {"candidate": task["candidate"], "role": role, "verdict": routed, "blockers": sorted(set(blockers)),
            "ready_for_approval": not blockers, "owner_approval_required": routed == "APPROVE_WITH_OBSERVATIONS",
            "observations_sha256": observation_hash if routed == "APPROVE_WITH_OBSERVATIONS" else None}
    if incremental_configuration(task, root) is not None and not blockers:
        if not native_review_sha256:
            raise ValueError("Incremental acceptance needs the retained native review digest")
        result["incremental_context"] = {
            "decision_basis": packet["incremental_evidence"]["decision_basis"],
            "decision_basis_sha256": packet["incremental_evidence"]["decision_basis_sha256"],
            "native_review": {"reference": "reviews/" + native_review_sha256 + ".json",
                              "sha256": native_review_sha256}}
    return result


def content_hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def accepted_context(root, configuration):
    """Read a controller-retained successful verdict; never reconstruct an archive."""
    reference = configuration.get("accepted_validation")
    if reference is None:
        return None
    if "record" in reference:
        result = reference["record"]
    else:
        path = inside(root, reference["reference"])
        if digest(path) != reference["sha256"]:
            raise ValueError("Accepted validation digest does not match")
        result = read(path)
    context = result["incremental_context"]
    basis = context["decision_basis"]
    native = context["native_review"]
    original = inside(root, native["reference"])
    review = read(original)
    if (result.get("ready_for_approval") is not True
            or result["candidate"] != basis["candidate"]
            or basis["target"] != "final" or basis.get("prerequisite_blockers")
            or content_hash(basis) != context["decision_basis_sha256"]
            or native["reference"] != "reviews/" + native["sha256"] + ".json"
            or digest(original) != native["sha256"]
            or review.get("decision_basis_sha256") != context["decision_basis_sha256"]
            or review["candidate"] != basis["candidate"] or review["role"] != basis.get("review_role", "EVIDENCE")
            or review["verdict"] != result["verdict"] or review["verdict"] == "REVISE"
            or review.get("phase") in ("code", "disposition")):
        raise ValueError("Accepted validation is not bound to a successful native final review")
    for field, expected in (("criteria", {item["id"] for item in basis["acceptance"]}),
                            ("case_assessments", {item["id"] for item in basis["cases"]})):
        assessments = review.get(field, [])
        if (len(assessments) != len(expected) or {row["id"] for row in assessments} != expected
                or any(row["sufficient"] is not True or not nonempty(row["reason"]) for row in assessments)):
            raise ValueError("Accepted validation lacks independent acceptance assessments")
    return context


BLOCKING = ("BLOCKER", "CONCERN")


def checkpoint_claims(review, basis):
    """Independently sufficient claims a bound final REVISE leaves unaffected.

    Conservative by construction: every criterion needs an explicit assessment,
    a blocking finding or request without dependency_ids could affect any claim
    and therefore prevents a checkpoint, and each claim needs all of its cases
    assessed sufficient and every governing gate verified in the bound basis.
    """
    ids = [item["id"] for item in basis["acceptance"]]
    assessments = review.get("criteria")
    if (not isinstance(assessments, list) or len(assessments) != len(ids)
            or any(not isinstance(row, dict) or not isinstance(row.get("sufficient"), bool)
                   or not nonempty_text(row.get("reason")) for row in assessments)
            or {row["id"] for row in assessments} != set(ids)):
        return None, "Every criterion needs an explicit independent assessment"
    linked = set()
    for item in [f for f in review.get("findings", []) if f.get("severity") in BLOCKING] + review.get("test_requests", []):
        dependencies = item.get("dependency_ids") or []
        if not dependencies:
            return None, "A blocking finding or request is not linked to specific claims"
        linked.update(dependencies)
        if item.get("criterion"):
            linked.add("criterion-" + item["criterion"])
    cases = {row["id"]: row for row in review.get("case_assessments", []) if isinstance(row, dict)}
    verified = {row["id"]: row["verified"] for row in basis["governing_checks"]}
    rows = {row["criterion"]: row for row in basis["dependencies"]}
    claims, claimed_cases = [], []
    for row in assessments:
        criterion = row["id"]
        own = [case["id"] for case in basis["cases"] if case.get("criterion") == criterion]
        if (row["sufficient"] is not True or "criterion-" + criterion in linked
                or any(cases.get(case, {}).get("sufficient") is not True for case in own)
                or any(verified.get(gate) is not True for gate in rows[criterion]["gates"])):
            continue
        claims.append(criterion)
        claimed_cases.extend(own)
    if not claims:
        return None, "No independently sufficient unaffected claim"
    return {"claims": sorted(claims), "cases": sorted(claimed_cases)}, None


def nonempty_text(value):
    return isinstance(value, str) and bool(value.strip())


def claim_checkpoint(task, root, packet, review, native_review_sha256, obligations=None):
    """Record sufficient claims from a properly bound final REVISE; never an approval.

    ``packet`` is the one the review was bound to; ``obligations`` are the
    unresolved ledger obligations after this review's own items were recorded.
    """
    evidence = packet.get("incremental_evidence") or {}
    if (review.get("role") != final_review_role(effective_review_policy(task, root)) or review.get("verdict") != "REVISE"
            or review.get("candidate") != task["candidate"] or review.get("phase") in ("code", "disposition")):
        return None, "Only a current independent final REVISE can leave a claim checkpoint"
    if review.get("decision_basis_sha256") != evidence.get("decision_basis_sha256"):
        return None, "Review is not bound to the current decision basis"
    if evidence.get("access_status") not in ("verified", "reused"):
        return None, "Actual reviewer access for this packet is unverified"
    selected, reason = checkpoint_claims(review, evidence["decision_basis"])
    if selected is None:
        return None, reason
    report = inside(root, evidence["access_report"])
    raw = report.read_bytes()
    access_sha = hashlib.sha256(raw).hexdigest()
    return {"kind": "claim-checkpoint", "candidate": task["candidate"], "verdict": "REVISE",
            "ready_for_approval": False, **selected,
            "unresolved_obligations": sorted(row["kind"] + ":" + row["id"] for row in
                                             (evidence["unresolved_obligations"] if obligations is None else obligations)),
            "access": {"reference": "reviews/access-" + access_sha + ".json", "sha256": access_sha,
                       "session": json.loads(raw)["session"]},
            "incremental_context": {"decision_basis": evidence["decision_basis"],
                                    "decision_basis_sha256": evidence["decision_basis_sha256"],
                                    "native_review": {"reference": "reviews/" + native_review_sha256 + ".json",
                                                      "sha256": native_review_sha256}}}, None


def checkpoint_context(root, record):
    """Validate a retained claim checkpoint against its original native review."""
    if record.get("kind") != "claim-checkpoint" or record.get("verdict") != "REVISE" or record.get("ready_for_approval") is not False:
        raise ValueError("Claim checkpoint is not a recorded final REVISE checkpoint")
    context = record["incremental_context"]
    basis = context["decision_basis"]
    native = context["native_review"]
    original = inside(root, native["reference"])
    review = read(original)
    access = inside(root, record["access"]["reference"])
    report = read(access)
    if (record["candidate"] != basis["candidate"] or basis["target"] != "final"
            or content_hash(basis) != context["decision_basis_sha256"]
            or native["reference"] != "reviews/" + native["sha256"] + ".json" or digest(original) != native["sha256"]
            or review.get("decision_basis_sha256") != context["decision_basis_sha256"]
            or review.get("candidate") != basis["candidate"] or review.get("role") != "EVIDENCE"
            or review.get("verdict") != "REVISE" or review.get("phase") in ("code", "disposition")
            or record["access"]["reference"] != "reviews/access-" + record["access"]["sha256"] + ".json"
            or digest(access) != record["access"]["sha256"] or report.get("session") != record["access"]["session"]
            or not nonempty_text(report.get("session"))
            or report.get("boundary", {}).get("read_only") is not True
            or report.get("boundary", {}).get("write_rejected") is not True):
        raise ValueError("Claim checkpoint is not bound to its original native final review, session and basis")
    selected, _ = checkpoint_claims(review, basis)
    if selected is None or selected != {"claims": record["claims"], "cases": record["cases"]}:
        raise ValueError("Claim checkpoint claims do not match the original independent assessments")
    return dict(context, claims=record["claims"], cases=record["cases"], session=record["access"]["session"],
                verdict="REVISE")



def reviewer_access(task, root, manifest, report_name):
    """Verify the actual reviewer boundary against current manifest bytes."""
    manifest_sha = content_hash(manifest)
    access_status = "pending"
    access_delta = [row["path"] for row in manifest["files"]]
    try:
        report = read(inside(root, report_name))
        entries = report["files"]
        access = {entry["path"]: entry for entry in entries}
        if (not nonempty(report["session"]) or report["boundary"]["read_only"] is not True
                or report["boundary"]["write_rejected"] is not True or len(access) != len(entries)):
            raise ValueError("Actual reviewer access report is incomplete")
        access_delta = [row["path"] for row in manifest["files"]
                        if not row["sha256"] or access.get(row["path"], {}).get("readable") is not True
                        or access.get(row["path"], {}).get("sha256") != row["sha256"]]
        manifest_changed = report["manifest_sha256"] != manifest_sha
        declared = task.get("reviewer_access")
        # An explicit declaration binds even an exact manifest match. Saved
        # flights without a declaration can only use an exact report.
        if (manifest_changed or "reviewer_access" in task) and (
                not isinstance(declared, dict) or declared.get("session") != report["session"]
                or declared.get("boundary") != report["boundary"]):
            access_delta = [row["path"] for row in manifest["files"]]
            raise ValueError("Reviewer session or boundary changed or is undeclared")
        if manifest_changed:
            if access_delta:
                raise ValueError("Changed or new required files need a fresh actual probe")
            access_status = "reused"
        elif access_delta:
            raise ValueError("Actual reviewer access does not cover the current manifest")
        else:
            access_status = "verified"
    except (OSError, KeyError, TypeError, ValueError):
        access_status = "pending"
    return manifest_sha, access_status, access_delta if access_status == "pending" else []


def incremental_status(task, root, packet, target="final"):
    """Derive current proof dependencies and a bounded actual-client access contract.

    This is additive to receipt, case and obligation validation. An accepted
    dependency summarizes previously judged proof; it cannot turn a stale gate
    or an unresolved obligation into a pass.
    """
    configuration = incremental_configuration(task, root)
    if configuration is not None and target == "code" and task.get("_early_access_report"):
        configuration = dict(configuration, access_report=task["_early_access_report"])
    if configuration is not None and target == "final" and final_review_role(effective_review_policy(task, root)) == "CODE":
        configuration = dict(configuration, access_report="reviewer-code-final-access.json")
    if configuration is None:
        raise ValueError("Incremental evidence is not selected by the retained contract")
    blockers, files = [], {}

    def require(reference):
        path = inside(root, str(reference))
        name = str(path)
        try:
            sha = digest(path)
        except OSError:
            sha = None
            blockers.append("incremental access:" + name)
        files[name] = {"path": name, "sha256": sha}
        return sha

    def receipt(reference, expand=True):
        sha = require(reference)
        path = inside(root, str(reference))
        try:
            value = read(path)
            if expand:
                require(str(path.parent / "output.log"))
                for index, _ in enumerate(value["request"]["artifacts"]):
                    require(str(path.parent / f"artifact-{index}"))
            return sha
        except (OSError, KeyError, TypeError, ValueError):
            blockers.append("incremental evidence:" + str(reference))
            return sha

    prior = None
    checkpoint = task.get("review_checkpoint")
    superseded = task.get("review_superseded")
    try:
        if superseded is not None:
            # The newest recorded final judgment neither approved nor left a
            # checkpoint; no older acceptance may be reused against it.
            checkpoint = None
        elif contract_status(task, root)[1] is None:
            if checkpoint is not None:
                # The newest independent final judgment is a REVISE checkpoint.
                prior = checkpoint_context(root, checkpoint)
            else:
                prior = accepted_context(root, configuration)
    except (OSError, KeyError, TypeError, ValueError, AttributeError) as error:
        prior = None
        blockers.append(("incremental claim checkpoint:" if checkpoint is not None
                         else "incremental accepted validation:") + str(error))
    damaged_checkpoint = (checkpoint is not None and prior is None) or superseded is not None
    accepted = configuration.get("accepted_validation")
    if accepted and checkpoint is None and superseded is None:
        if "reference" in accepted:
            require(accepted["reference"])
        if prior:
            require(prior["native_review"]["reference"])
    if checkpoint is not None and prior:
        require(prior["native_review"]["reference"])
        require(checkpoint["access"]["reference"])
    previous = {row["id"]: row for row in (prior or {}).get("decision_basis", {}).get("dependencies", [])}
    reopened_by_checkpoint = set()
    if prior and "claims" in prior:
        reopened_by_checkpoint = {key for key, row in previous.items() if row["criterion"] not in prior["claims"]}
        previous = {key: row for key, row in previous.items() if key not in reopened_by_checkpoint}
    all_checks = {row["id"]: row for row in packet.get("checks", [])}
    state = ledger(root)
    process_statements, process_blockers = bind_process_statements(task, root, target, require)
    blockers.extend(process_blockers)
    obligations = packet.get("review_obligations", {}).get("obligations", [])
    unresolved = [row for row in obligations if not row["verified"]]
    relevant = {gate["id"] for gate in task["gates"]
                if target == "final" or gate.get("phase") == "cheap"}
    for group, mapping, gate_key in (("requests", "request_checks", "gate"),
                                     ("findings", "regressions", "after_gate")):
        for key, item in state[group].items():
            if target == "code" and item["role"] != "CODE":
                continue
            gate = task.get(mapping, {}).get(key, {}).get(gate_key)
            if gate:
                relevant.add(gate)
    checks = {key: value for key, value in all_checks.items() if key in relevant}
    from governing_evidence import required
    terminal_code = target == "code" and not effective_review_policy(task, root)["evidence_review"]
    code_scope = target == "code" and (required(root, task) or terminal_code)
    scoped_cases = [row for row in packet.get("behavior_evidence", {}).get("cases", [])
                    if not code_scope or row.get("gate") is None or row["gate"] in relevant]
    required_evidence = []
    known_criteria = {item["id"] for item in criteria(task, root)}
    declarations = configuration.get("required_evidence", [])
    if not isinstance(declarations, list):
        raise ValueError("incremental.required_evidence must be an array")
    for declaration in declarations:
        phase = declaration.get("phase", "both")
        selected = declaration.get("criteria", sorted(known_criteria))
        if (phase not in ("code", "final", "both") or not isinstance(selected, list) or not selected
                or len(set(selected)) != len(selected) or not set(selected) <= known_criteria
                or not isinstance(declaration.get("sha256"), str)
                or not re.fullmatch(r"[a-f0-9]{64}", declaration["sha256"])):
            raise ValueError("Invalid incremental required evidence phase, criteria or digest")
        if phase not in ("both", target):
            continue
        observed = require(declaration["reference"])
        if observed != declaration["sha256"]:
            blockers.append("incremental required evidence:" + declaration["reference"])
        required_evidence.append({"sha256": declaration["sha256"], "observed_sha256": observed,
                                  "criteria": sorted(selected), "phase": phase})
    required_evidence.sort(key=content_hash)
    current = []
    for item in criteria(task, root):
        gate_ids = sorted({proof["gate"] for proof in item["proofs"] if proof["kind"] == "check"})
        evidence = []
        for gate_id in gate_ids:
            check = checks.get(gate_id, {})
            binding = {"gate": gate_id, "inputs": check.get("effective_inputs"),
                       "verified": check.get("status") in PASS}
            if check.get("receipt"):
                binding["receipt_sha256"] = digest(inside(root, check["receipt"]))
            evidence.append(binding)
        for proof in item["proofs"]:
            if proof["kind"] == "owner":
                try:
                    evidence.append({"owner_sha256": digest(inside(root, proof["reference"]))})
                except OSError:
                    evidence.append({"owner_sha256": None})
        cases = [row for row in scoped_cases if row["criterion"] == item["id"]]
        case_bindings = []
        for case in cases:
            control = task.get("case_controls", {}).get(case["id"], {})
            binding = {key: value for key, value in case.items()
                       if key not in ("receipt", "control", "recorded_at", "reason")}
            if control.get("receipt"):
                try:
                    binding["control_sha256"] = digest(inside(root, control["receipt"]))
                except OSError:
                    binding["control_sha256"] = None
            case_bindings.append(binding)
        row = {"id": "criterion-" + item["id"], "criterion": item["id"], "gates": gate_ids,
               "claim_sha256": content_hash(item), "evidence_sha256": content_hash([evidence, case_bindings,
                   [source for source in required_evidence if item["id"] in source["criteria"]]])}
        old = previous.get(row["id"])
        unchanged = old is not None and all(old.get(key) == value for key, value in row.items())
        linked = [obligation for obligation in unresolved
                  if row["id"] in obligation.get("spec", {}).get("dependency_ids", [])]
        status = ("reopened" if linked or damaged_checkpoint or row["id"] in reopened_by_checkpoint
                  else "accepted" if unchanged else "changed" if old else "new")
        current.append(dict(row, state=status))
        for gate_id in gate_ids:
            if gate_id not in relevant:
                continue
            check = checks.get(gate_id, {})
            if check.get("receipt"):
                receipt(check["receipt"], expand=status != "accepted")
                if check.get("reuse"):
                    require(check["reuse"])
                gate = next(gate for gate in task["gates"] if gate["id"] == gate_id)
                if "coverage" in gate and status != "accepted":
                    require(gate["coverage"]["baseline"])
            if status != "accepted":
                for case in cases:
                    control = task.get("case_controls", {}).get(case["id"], {})
                    if control.get("receipt"):
                        receipt(control["receipt"])
        for proof in item["proofs"]:
            if proof["kind"] == "owner":
                require(proof["reference"])
    governing_checks = []
    for gate_id, check in sorted(checks.items()):
        binding = {"id": gate_id, "inputs": check.get("effective_inputs"),
                   "verified": check.get("status") in PASS}
        if check.get("receipt"):
            accepted_gate = any(row["state"] == "accepted" and gate_id in row["gates"] for row in current)
            changed_gate = any(row["state"] != "accepted" and gate_id in row["gates"] for row in current)
            binding["receipt_sha256"] = receipt(check["receipt"], expand=not accepted_gate or changed_gate)
        if check.get("reuse"):
            reuse_sha = require(check["reuse"])
            if "governing_jobs" in packet:
                binding["reuse_sha256"] = reuse_sha
        governing_checks.append(binding)
    require(task["diff"])
    require("acceptance-contract.json")
    for name in ("review-obligations.json", "challenge-plan.json"):
        if (root / name).exists() and (name != "review-obligations.json" or any(state.values())):
            require(name)
    for obligation in unresolved:
        group = "requests" if obligation["kind"] == "test-request" else "findings"
        original = state[group][obligation["id"]]
        require("reviews/" + original["review_sha256"] + ".json")
        proof = task.get("regressions", {}).get(obligation["id"], {})
        if proof.get("before"):
            receipt(proof["before"])
        if proof.get("exception"):
            require(proof["exception"])
    dependencies = [{key: value for key, value in row.items() if key != "state"} for row in current]
    cases = [{key: value for key, value in row.items() if key not in ("receipt", "control", "recorded_at")}
             for row in scoped_cases]
    basis = {"candidate": task["candidate"], "target": target, "review_protocol": review_protocol(root),
             "diff_sha256": digest(inside(root, task["diff"])), "scope": task.get("scope"),
             "acceptance": criteria(task, root), "gates": gate_contracts(task), "dependencies": dependencies,
             "governing_checks": governing_checks, "required_evidence": required_evidence,
             "cases": cases, "obligations": state, "request_checks": task.get("request_checks", {}),
             "regressions": task.get("regressions", {}), "case_controls": task.get("case_controls", {}),
             "decisions": task.get("decisions", []), "preview": task.get("preview"),
             "delivery": task["delivery"], "prerequisite_blockers": list(packet.get("blockers", []))}
    if process_statements:
        basis["process_findings"] = process_statements
    if (task.get("_checkout_context") or {}).get("review_policy_revisions"):
        basis["review_policy_revision"] = policy_revision(task)
    if target == "final" and final_review_role(effective_review_policy(task, root)) == "CODE":
        basis["review_role"] = "CODE"
    if terminal_code:
        basis["code_assessment_scope"] = packet["code_assessment_scope"]
        # Proof from an authoritative-only case belongs to its later gate. Do
        # not force CODE to rerun when that deferred case completes.
        basis["case_controls"] = {case["id"]: task.get("case_controls", {}).get(case["id"], {})
                                  for case in scoped_cases if case["id"] in task.get("case_controls", {})}
    if "governing_jobs" in packet:
        basis["governing_jobs"] = packet["governing_jobs"]
        basis["acceptance_contract_sha256"] = digest(inside(root, "acceptance-contract.json"))
        basis["early_code"] = packet.get("early_code_receipt")
        basis["early_code_decision"] = task.get("early_code_decision")
        if basis["early_code"]:
            require(basis["early_code"]["reference"])
    manifest = {"candidate": task["candidate"], "target": target,
                "decision_basis_sha256": content_hash(basis),
                "accepted_validation_sha256": content_hash(accepted["record"]) if accepted and "record" in accepted else None,
                "files": [files[key] for key in sorted(files)]}
    manifest_sha, access_status, access_delta = reviewer_access(task, root, manifest, configuration["access_report"])
    if access_status == "pending":
        blockers.append("incremental reviewer access")
    return {"accepted_context": prior, "access_report": configuration["access_report"],
            "dependencies": current, "delta": [row for row in current if row["state"] != "accepted"],
            "unresolved_obligations": unresolved, "decision_basis": basis,
            "decision_basis_sha256": content_hash(basis), "access_manifest": manifest,
            "access_manifest_sha256": manifest_sha, "access_status": access_status,
            "access_delta": access_delta if access_status == "pending" else [],
            "blockers": sorted(set(blockers)), "navigation": configuration.get("navigation", []),
            "review_superseded": superseded}
