"""Route a saved FlightCheck task or build a review packet."""

import argparse
import copy
from collections import Counter
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path

from capture_check import (digest, evidence_directory, fingerprint, latest_run, matches_pass, same_pass_checkout,
                           write_json, verify_checkout, checkout_identity, same_checkout, configuration_request, request_dependencies)
from proof import acceptance_status, contract_status, freeze, obligations_status, record_review, verdict_status
from recovery import final_readiness, plan as recovery_plan
import governing_evidence as governing
from behavior import challenge_brief, proposal_packet, record_plan, status as behavior_status
from disposition import review_packet as disposition_packet
from proof import (ledger, incremental_status, incremental_configuration, review_protocol,
                   declared_dependencies, claim_checkpoint, INCREMENTAL_PROTOCOL)
from proof import content_hash, workflow_version, CURRENT_WORKFLOW, effective_review_policy, reviewer_access, owner_decision, final_review_role, policy_revision, unresolved_process_findings, bind_process_statements, process_disposition_basis

LEGACY_STAGES = ("Plan", "Implement", "Cheap Tests", "Interactive UI Approval",
                 "Independent Code Review", "Authoritative Gates", "Skeptical Evidence Review",
                 "Final Verdict", "PR & Merge")
CURRENT_STAGES = (LEGACY_STAGES[0], LEGACY_STAGES[3], *LEGACY_STAGES[1:3], *LEGACY_STAGES[4:])
from handoff_schema import brief_fields, coverage as coverage_shape, response, schema

COVERAGE_OUTCOMES = ("passed", "skipped", "expected_failures", "failed")
EARLY_CODE_CRITERIA = (
    "Run early CODE review for material risk, such as a migration, permission or trading change, "
    "a change to a shared contract or across a boundary, or an uncertain approach where early review "
    "could avoid substantial rework. Skip when the change establishes or restores one bounded invariant, "
    "the affected paths are understood, and focused checks cover the change and relevant compatibility "
    "controls. Sharing an implementation is a reason to check affected "
    "callers. If their impact or coverage is materially uncertain, run early review. Record the "
    "reason and reassess after material changes to scope, behavior, or evidence."
)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save_checkpoint(task_path, saved_task, root, checkpoint, report):
    """Publish exact access bytes only after their checkpoint reference is saved.

    The caller checks the checkout before any staging. A process interruption
    can leave a missing copy (which blocks reuse), never an unreferenced retained
    copy. Never restore older acceptance on failure: the caller atomically
    retires an incomplete replacement through the existing supersession path.
    """
    raw = evidence_path(root, report).read_bytes()
    if hashlib.sha256(raw).hexdigest() != checkpoint["access"]["sha256"]:
        raise ValueError("Checkpoint access report changed before retention")
    retained = evidence_path(root, checkpoint["access"]["reference"])
    if retained.exists():
        if retained.read_bytes() != raw:
            raise ValueError("Retained checkpoint access report does not match its digest")
        write_json(task_path, saved_task)
        return
    pending = None
    try:
        # Save the replacement reference before staging. An abrupt interruption
        # during the write leaves missing-copy invalidation, never older reuse.
        write_json(task_path, saved_task)
        descriptor, name = tempfile.mkstemp(prefix=".access-", suffix=".tmp", dir=retained.parent)
        pending = Path(name)
        os.close(descriptor)
        pending.write_bytes(raw)
        pending.replace(retained)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def checkout_task(task, root, phase):
    """Bind a selected execution context through existing review dependencies."""
    result = copy.deepcopy(task)
    guard_phase = "review" if phase in ("review", "code-review", "final-code-review", "verdict", "requests", "disposition", "disposition-review", "review-admit", "review-interrupt") else "implementation"
    context = verify_checkout(Path.cwd(), task, task.get("_checkout_context"), guard_phase)
    result["_checkout_context"] = context
    if (checkout_identity(context) is not None and root is not None
            and effective_review_policy(result, root)["detailed_evidence"]):
        identity = checkout_identity(context)
        raw = (json.dumps(identity, sort_keys=True, indent=2) + "\n").encode()
        sha = hashlib.sha256(raw).hexdigest()
        reference = "checkout-context-" + sha + ".json"
        path = root / reference
        if not path.exists():
            path.write_bytes(raw)
        elif path.read_bytes() != raw:
            raise ValueError("Retained checkout context does not match its digest")
        if incremental_configuration(result, root) is not None:
            configuration = result.setdefault("incremental", {})
            required = configuration.setdefault("required_evidence", [])
            declaration = {"reference": reference, "sha256": sha, "phase": "both"}
            if declaration not in required:
                required.append(declaration)
    return result


def evidence_path(root, name):
    path = (root / name).resolve()
    if root not in path.parents:
        raise ValueError(f"Evidence path escapes the task evidence root: {name}")
    return path


def coverage_report(path, expected_digest):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_digest:
        raise ValueError("Coverage report digest does not match")
    report = json.loads(raw)
    return coverage_shape(report, "coverage")


def verified_coverage(root, run, receipt, request, contract):
    artifact = contract["artifact"]
    report = run / f"artifact-{request['artifacts'].index(artifact)}"
    current = coverage_report(report, receipt["artifacts"][artifact])
    baseline = evidence_path(root, contract["baseline"])
    required = coverage_report(baseline, contract["baseline_sha256"])
    missing = sorted(required.keys() - current.keys())
    changed = sorted(test for test in required.keys() & current.keys() if current[test] != required[test])
    counts = Counter(current.values())
    totals = {outcome: counts[outcome] for outcome in COVERAGE_OUTCOMES}
    return {
        "complete": bool(current) and not (missing or changed or totals["failed"]),
        "tests": len(current), **totals,
        "baseline": {"required": len(required), "matched": len(required) - len(missing) - len(changed),
                     "missing": missing, "outcome_changed": changed},
        "report": str(report),
        "passed_tests": sorted(test for test, outcome in current.items() if outcome == "passed"),
    }


_GATE_STATUS = None  # Enabled only for the duration of one command-line invocation.


def gate_status(root, gate, candidate, final, checkout_context=None):
    """Verify each gate once per invocation; callers share the point-in-time result.

    Receipt, fingerprint and checkout verification are unchanged; only repeated
    identical evaluation inside one command (packet, obligations, incremental
    access, recorded review) reuses the first observation. In-process library
    callers outside main() always get a fresh observation.
    """
    if _GATE_STATUS is None:
        return _gate_status(root, gate, candidate, final, checkout_context)
    key = json.dumps([str(root), gate, candidate, final, checkout_identity(checkout_context)],
                     sort_keys=True, default=str)
    if key not in _GATE_STATUS:
        _GATE_STATUS[key] = _gate_status(root, gate, candidate, final, checkout_context)
    return copy.deepcopy(_GATE_STATUS[key])


def _gate_status(root, gate, candidate, final, checkout_context=None):
    context_task = ({"checkout_binding": checkout_context["checkout_binding"]}
                    if checkout_identity(checkout_context) is not None else None)
    checkout_context = verify_checkout(Path.cwd(), context_task, checkout_context)
    gate_id = gate["id"]
    if not isinstance(gate_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", gate_id):
        raise ValueError("Invalid gate identifier")
    latest = root / f"gate-{gate_id}.json"
    request = gate["request"]
    result = {"id": gate_id, "scope": request["scope"]}
    try:
        try:
            configuration_request(checkout_context, request, gate.get("phase"))
        except ValueError as error:
            return dict(result, status="unverified", reason=str(error))
        if request["artifacts"] and request.get("isolated_reports") is not True:
            return dict(result, status="unverified", reason="reports require invocation-specific isolation")
        run, receipt = latest_run(root, latest)
        owner = receipt.get("owner", "controller")
        result.update(receipt=str(run / "run.json"), exit_code=receipt["exit_code"], owner=owner,
                      started_at=receipt.get("started_at"), finished_at=receipt.get("finished_at"))
        if owner not in (gate.get("owner", "controller"), "controller"):
            return dict(result, status="unverified", reason="receipt owner does not match the gate assignment")
        if receipt["status"] != "finished":
            return dict(result, status="pending", reason=receipt["status"])
        if (not same_pass_checkout(receipt.get("checkout_context"), checkout_context, request_dependencies(request))
                or not same_pass_checkout(receipt.get("checkout_context_after"), checkout_context, request_dependencies(request))):
            return dict(result, status="stale", reason="receipt checkout execution identity changed")
        if receipt["exit_code"] != 0:
            output = receipt["output"]
            result["effective_inputs"] = fingerprint(request["fingerprint_command"])
            verify_checkout(Path.cwd(), context_task, checkout_context)
            current_failure = (receipt["candidate"] == candidate and receipt.get("request") == request
                               and receipt.get("inputs_before") is not None
                               and result["effective_inputs"] == receipt["inputs_before"]
                               and output["path"] == "output.log" and output["status"] == "complete"
                               and digest(run / "output.log") == output["sha256"])
            if read_json(latest) != run.name:
                return dict(result, status="pending", reason="latest attempt changed during validation")
            return dict(result, status="failed", reason="latest attempt failed", current_failure=current_failure)
        current = fingerprint(request["fingerprint_command"])
        result["effective_inputs"] = current
        if current is None:
            return dict(result, status="unverified", reason="current fingerprint unavailable")
        if receipt["inputs_before"] != current or receipt["inputs_after"] != current:
            return dict(result, status="stale", reason="gate inputs or runtime changed")
        verify_checkout(Path.cwd(), context_task, checkout_context)
        if not matches_pass(run, receipt, request, current, checkout_context):
            return dict(result, status="unverified", reason="request or retained output does not match")

        result.update(output=str(run / "output.log"), coverage=receipt["coverage"],
                      artifacts={name: str(run / f"artifact-{index}")
                                 for index, name in enumerate(request["artifacts"])})
        if "coverage" in gate:
            verified = verified_coverage(root, run, receipt, request, gate["coverage"])
            result["coverage"]["verified"] = verified
            if not verified["complete"]:
                return dict(result, status="unverified", reason="required test coverage did not pass")
        status = "reusable"
        if final:
            if gate.get("reuse"):
                reuse_path = evidence_path(root, gate["reuse"])
                reuse = read_json(reuse_path)
                expected = {"gate": gate_id, "candidate": candidate, "source_run_id": run.name,
                            "source_receipt_sha256": digest(run / "run.json"), "inputs": current}
                if any(reuse[key] != value for key, value in expected.items()):
                    return dict(result, status="unverified", reason="reuse decision does not match the latest pass")
                if (not same_checkout(reuse.get("checkout_context"), checkout_context)
                        or not same_pass_checkout(reuse.get("checkout_context"), checkout_context, request_dependencies(request))):
                    return dict(result, status="stale", reason="reuse checkout execution identity or declared policy inputs changed")
                result["reuse"] = str(reuse_path)
                status = "reused"
            elif receipt["candidate"] == candidate:
                status = "passed"
        if read_json(latest) != run.name:
            return dict(result, status="pending", reason="latest attempt changed during validation")
        verify_checkout(Path.cwd(), context_task, checkout_context)
        return dict(result, status=status)
    except FileNotFoundError:
        if not latest.exists():
            return dict(result, status="missing", reason="no recorded attempt")
        return dict(result, status="unverified", reason="receipt or original output missing")
    except (OSError, KeyError, TypeError, ValueError):
        return dict(result, status="unverified", reason="invalid receipt or unavailable evidence")


def preview_status(preview):
    if preview is None:
        return {"status": "not-applicable"}
    if preview.get("applicable") is False:
        if not isinstance(preview.get("reason"), str) or not preview["reason"].strip():
            raise ValueError("Not-applicable UI routing needs an explicit reason")
        return {"status": "not-applicable", "reason": preview["reason"]}
    if "components" in preview:
        components = preview["components"]
        if not isinstance(components, dict) or not components:
            raise ValueError("UI components need explicit surface bindings")
        states = {name: preview_status(value) for name, value in components.items()}
        affected = [name for name, value in states.items()
                    if value["status"] != "current" or not value.get("decision_reference")]
        return {"status": "stale" if affected else "current", "components": states,
                "affected_components": affected, "decision_reference": preview.get("decision_reference"),
                "waiver": None}
    surface = preview["surface"]
    approved = preview.get("approved_surface")
    if not isinstance(surface, str) or not surface.strip():
        raise ValueError("A UI handoff needs a current surface fingerprint")
    status = "current" if approved == surface else "stale" if approved else "missing"
    return {"status": status, "surface": surface, "approved_surface": approved,
            "waiver": preview.get("waiver"), "decision_reference": preview.get("decision_reference")}


def implementation_route(task, root=None):
    """Fresh captures approve the Plan prototype before handing off full work."""
    version = workflow_version(task, root)
    if version != CURRENT_WORKFLOW:
        return {"workflow_version": version, "stages": list(LEGACY_STAGES),
                "implementation_allowed": True, "action": "implement", "stage": "Implement"}
    plan = task.get("plan", {})
    result = {"workflow_version": version, "stages": list(CURRENT_STAGES),
              "implementation_allowed": False, "stage": "Plan", "action": "plan"}
    if plan.get("complete") is not True:
        return dict(result, reason="Complete bounded Plan and its lightweight prototype first")
    preview = task.get("preview")
    if preview is None:
        return dict(result, stage="Interactive UI Approval", action="ui_approval",
                    reason="Record UI applicability explicitly; non-UI work needs a reason")
    approval = preview_status(preview)
    if approval["status"] == "not-applicable":
        return dict(result, stage="Implement", action="implement", implementation_allowed=True,
                    ui_approval=approval)
    if plan.get("prototype_ready") is not True or plan.get("loading_checks_passed") is not True:
        return dict(result, reason="Load the minimal interactive prototype and check its interactions during Plan")
    approved = approval["status"] == "current" and approval.get("decision_reference")
    waived = (isinstance(preview.get("waiver"), str) and preview["waiver"].strip()
              and preview.get("waived_surface") == preview.get("surface") and preview.get("surface"))
    if approved or waived:
        outcome = "waived" if waived and not approved else "reused" if preview.get("approval_reused") else "approved"
        return dict(result, stage="Implement", action="implement", implementation_allowed=True,
                    ui_approval=dict(approval, outcome=outcome))
    return dict(result, stage="Interactive UI Approval", action="ui_approval", ui_approval=approval,
                reason="Await owner approval for the affected UI change before full implementation")


def workflow_prerequisite(task, root=None):
    """The one Plan/UI prerequisite decision consumed by every public route.

    Fresh captures use the nine-stage implementation route. Captured legacy
    flights keep their prior preview semantics: implementation is not gated,
    a stale/missing unwaived preview blocks review, and clean resume requires a
    current referenced approval or explicit inapplicability.
    """
    decision = implementation_route(task, root)
    if decision["workflow_version"] == CURRENT_WORKFLOW:
        allowed = decision["implementation_allowed"]
        decision.update(review_blockers=[] if allowed else ["workflow prerequisite"], resume_allowed=allowed)
    else:
        try:
            preview = preview_status(task.get("preview"))
        except (KeyError, TypeError, ValueError) as error:
            # Legacy routes never validated previews before review; the review
            # packet itself still rejects the malformed record as before.
            return dict(decision, review_blockers=["preview approval"], resume_allowed=False,
                        preview_error=str(error))
        decision.update(review_blockers=(["preview approval"] if preview["status"] in ("stale", "missing")
                                         and not preview["waiver"] else []),
                        resume_allowed=bool(preview["status"] == "not-applicable" or
                                            (preview["status"] == "current" and preview["decision_reference"])))
    return decision


def resume_route(task, packet):
    state = task.get("resume_state")
    preview_current = packet["workflow_prerequisite"]["resume_allowed"]
    if (isinstance(state, dict) and state.get("phase") == "awaiting_final_review"
            and all(state.get(key) is False for key in ("pending_work", "pending_decisions", "active_processes"))
            and not packet["candidate_changed"] and not packet["blockers"] and preview_current):
        return "final_review"
    return "resume_work"


def resume_blockers(task):
    state = task.get("resume_state")
    blockers = []
    if task.get("saved_candidate") != task["candidate"]:
        blockers.append("Reconcile the saved candidate with the current candidate")
    if not isinstance(state, dict) or state.get("phase") != "awaiting_final_review":
        blockers.append("Record the reconciled resume phase awaiting_final_review")
    for flag in ("pending_work", "pending_decisions", "active_processes"):
        if not isinstance(state, dict) or state.get(flag) is not False:
            blockers.append("Reconcile resume state: " + flag + " must be false")
    return blockers


def configured_gates(gates):
    if not isinstance(gates, list):
        raise ValueError("The handoff needs a required gate list")
    if len({gate["id"] for gate in gates}) != len(gates):
        raise ValueError("Required gate identifiers must be unique")
    if any(gate.get("phase", "authoritative") not in ("cheap", "authoritative") for gate in gates):
        raise ValueError("Gate phase must be cheap or authoritative")
    if any(gate.get("owner", "controller") not in ("worker", "controller") for gate in gates):
        raise ValueError("Gate owner must be worker or controller")
    return gates


def check_plan(task, root):
    candidate = task["candidate"]
    if not isinstance(candidate, str) or not candidate.strip():
        raise ValueError("The check plan needs a candidate identity")
    checks = []
    for gate in configured_gates(task["gates"]):
        check = gate_status(root, gate, candidate, final=True, checkout_context=task.get("_checkout_context"))
        action = {"passed": "carry", "reused": "carry", "reusable": "reuse"}.get(check["status"], "run")
        if check.get("current_failure"):
            action = "repair"
        elif check["status"] == "pending" and check["reason"] == "unavailable":
            action = "restore_environment"
        elif check["status"] == "pending" and check["reason"] != "interrupted":
            action = "wait"
        checks.append(dict(check, action=action, assigned_owner=gate.get("owner", "controller")))
    return {"candidate": candidate, "checks": checks, "workflow_prerequisite": workflow_prerequisite(task, root)}


def implementation_brief(task, root=None):
    if "workflow_version" not in task and (root is None or not (root / "acceptance-contract.json").is_file()):
        reason = "Captured workflow is unresolved; pass --evidence-dir for the retained preflight evidence root"
        return {"action": "blocked", "next_action": "resolve_evidence", "implementation_allowed": False,
                "reason": reason, "blockers": [reason]}
    brief = {"scope": task["scope"], "acceptance": task["acceptance"], "delivery": task["delivery"]}
    decision = workflow_prerequisite(task, root)
    brief.update({key: value for key, value in decision.items() if key not in ("review_blockers", "resume_allowed")})
    brief["workflow_prerequisite"] = decision
    checks = []
    for gate in configured_gates(task["gates"]):
        owner = gate.get("owner", "controller")
        check = {"id": gate["id"], "phase": gate.get("phase", "authoritative"),
                 "owner": owner, "scope": gate["request"]["scope"]}
        if owner == "worker" and "invocation" in gate:
            check["invocation"] = gate["invocation"]
        checks.append(check)
    brief["checks"] = checks
    brief.update(brief_fields())
    brief["early_code"] = EARLY_CODE_CRITERIA if task.get("early_code") is None else task["early_code"]
    if task.get("preview") is not None:
        brief["preview"] = task["preview"]
    brief["review_protocol"] = review_protocol(root)
    brief.update(policy_packet(task, root))
    if incremental_configuration(task, root) is not None:
        brief["dependency_map"] = declared_dependencies(task)
    return brief


def code_gate_ids(task, state):
    """The cheap stage plus gates explicitly mapped to historical CODE obligations."""
    relevant = {gate["id"] for gate in task["gates"] if gate.get("phase") == "cheap"}
    for group, mapping, gate_key in (("requests", "request_checks", "gate"),
                                     ("findings", "regressions", "after_gate")):
        for key, row in state[group].items():
            if row["role"] == "CODE":
                gate = task.get(mapping, {}).get(key, {}).get(gate_key)
                if gate:
                    relevant.add(gate)
    return relevant


def code_assessment_scope(task, root, behavior):
    """Identify claims that the current CODE stage is in a position to judge.

    Authoritative-only native proofs retain their later gate. They do not
    retroactively enlarge the early CODE scope when those checks complete.
    """
    relevant = code_gate_ids(task, ledger(root))
    required_cases, deferred_cases = [], []
    case_criteria = set()
    for case in behavior["cases"]:
        applicable = case.get("gate") in relevant
        (required_cases if applicable else deferred_cases).append(case["id"])
        if applicable:
            case_criteria.add(case["criterion"])
    required, deferred = [], []
    for criterion in task["acceptance"]:
        applicable = criterion["id"] in case_criteria or any(
            proof["kind"] != "check" or proof.get("gate") in relevant for proof in criterion["proofs"])
        (required if applicable else deferred).append(criterion["id"])
    return {"required_criteria": sorted(required), "deferred_criteria": sorted(deferred),
            "required_cases": sorted(required_cases), "deferred_cases": sorted(deferred_cases)}


def code_assessment_blockers(scope, review):
    """A sole CODE judgment must sufficiently assess every applicable claim."""
    blockers = []
    for field, required_key, deferred_key, label in (
            ("criteria", "required_criteria", "deferred_criteria", "criterion"),
            ("case_assessments", "required_cases", "deferred_cases", "case")):
        required = set(scope[required_key])
        known = required | set(scope[deferred_key])
        rows = review.get(field, [])
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            blockers.append("CODE assessment:invalid " + label + " assessments")
            continue
        by_id = {row.get("id"): row for row in rows}
        if len(by_id) != len(rows) or set(by_id) - known:
            blockers.append("CODE assessment:duplicate or unknown " + label)
        for name in sorted(required):
            row = by_id.get(name, {})
            if (row.get("sufficient") is not True or not isinstance(row.get("reason"), str)
                    or not row["reason"].strip()):
                blockers.append("CODE assessment:" + label + ":" + name)
    return blockers


def _code_review_packet(task, root):
    candidate = task["candidate"]
    if not isinstance(candidate, str) or not candidate.strip():
        raise ValueError("The CODE review needs a candidate identity")
    diff = evidence_path(root, task["diff"])
    packet = {"action": "start", "candidate": candidate, "diff": {"path": str(diff), "sha256": digest(diff)}}
    _, contract_error = contract_status(task, root)
    if contract_error:
        return dict(packet, action="blocked", blockers=["acceptance contract"], reason=contract_error)
    packet.update({key: task[key] for key in ("scope", "acceptance") if key in task})
    all_checks = [gate_status(root, gate, candidate, final=True, checkout_context=task.get("_checkout_context"))
                  for gate in configured_gates(task.get("gates", []))]
    by_gate = {check["id"]: check for check in all_checks}
    cheap = [by_gate[gate["id"]] for gate in task.get("gates", []) if gate.get("phase") == "cheap"]
    recovery = recovery_plan(task, root, all_checks, "code")
    packet["recovery"] = recovery
    packet["behavior_evidence"] = recovery["behavior_evidence"]
    packet["process_findings"] = [item for item in unresolved_process_findings(task, root) if item["role"] == "CODE"]
    if not effective_review_policy(task, root)["evidence_review"]:
        scope = code_assessment_scope(task, root, packet["behavior_evidence"])
        packet["code_assessment_scope"] = scope
        case_blockers = ["CODE proof:case:" + row["id"] for row in packet["behavior_evidence"]["cases"]
                         if row["id"] in scope["required_cases"] and not row["verified"]]
        acceptance = acceptance_status(task, root, all_checks)
        owner_blockers = ["CODE proof:owner:" + row["id"] for row in acceptance["criteria"]
                          if any(proof["kind"] == "owner" and proof["status"] != "verified"
                                 for proof in row["proofs"])]
        if case_blockers or owner_blockers:
            return dict(packet, action="blocked", blockers=case_blockers + owner_blockers)
    if recovery["state"] == "infrastructure_error":
        return dict(packet, action="blocked", blockers=recovery["blockers"])
    if cheap:
        packet["cheap_checks"] = cheap
        blockers = [check["id"] for check in cheap if check["status"] not in ("passed", "reused")]
        if blockers:
            return dict(packet, action="blocked", blockers=blockers)
    obligations = obligations_status(task, root, all_checks, code=True)
    packet["review_obligations"] = obligations
    if obligations["blockers"]:
        return dict(packet, action="blocked", blockers=obligations["blockers"])
    if recovery["state"] != "ready":
        return dict(packet, action="blocked", blockers=recovery["blockers"] or ["recovery prerequisites"])
    prior = task.get("early_review")
    if (not isinstance(prior, dict) or prior.get("scope_unchanged") is not True
            or prior.get("verdict") != "REVISE"):
        return packet
    session = prior.get("session")
    reviewed = prior.get("candidate")
    if (not all(isinstance(value, str) and value.strip() for value in (session, reviewed))
            or reviewed == candidate):
        return packet
    try:
        findings = evidence_path(root, prior["findings"])
        repair = evidence_path(root, prior["repair_diff"])
        if not findings.stat().st_size or not repair.stat().st_size:
            return packet
        repair_sha = digest(repair)
        findings_sha = digest(findings)
    except (OSError, KeyError, TypeError, ValueError):
        return packet
    packet.update(action="resume", session=session, reviewed_candidate=reviewed,
                  findings={"path": str(findings), "sha256": findings_sha},
                  repair_diff={"path": str(repair), "sha256": repair_sha})
    return packet


def policy_packet(task, root):
    policy = effective_review_policy(task, root)
    return {"candidate": task["candidate"], "review_policy": policy,
            "routing": {"code_review": "conditional" if policy["code_review"] else "skipped",
                        "detailed_evidence": "collect" if policy["detailed_evidence"] else "skipped",
                        "evidence_review": "review" if policy["evidence_review"] else "skipped",
                        "final": final_review_role(policy) or "disposition"}}


def skipped_review(task, root, role):
    return {**policy_packet(task, root), "action": "skip", "review_skipped": True,
            "role": role, "reason": f"Independent {role} review is disabled for this flight"}


def compact_code_evidence(task, root, packet, target="code"):
    """Bind a CODE-only review to the current diff and basic required receipts.

    No final evidence packet, claim checkpoints, or optional behavior-control
    manifests are assembled. Explicitly configured checks/artifacts and retained
    reviewer obligations still govern the review.
    """
    files, blockers = {}, []

    def require(reference):
        path = evidence_path(root, str(reference))
        try:
            sha = digest(path)
        except OSError:
            sha = None
            blockers.append("CODE access:" + str(path))
        files[str(path)] = {"path": str(path), "sha256": sha}
        return sha

    def require_receipt(reference):
        path = evidence_path(root, reference)
        require(path)
        require(path.parent / "output.log")
        try:
            for index, _ in enumerate(read_json(path)["request"]["artifacts"]):
                require(path.parent / f"artifact-{index}")
        except (OSError, KeyError, TypeError, ValueError):
            blockers.append("CODE receipt:" + str(path))

    require(task["diff"])
    require("acceptance-contract.json")
    process_statements, process_blockers = bind_process_statements(task, root, target, require)
    blockers.extend(process_blockers)
    state = ledger(root)
    relevant = ({gate["id"] for gate in task["gates"]} if target == "final" else code_gate_ids(task, state))
    for group, mapping, gate_key in (("requests", "request_checks", "gate"),
                                     ("findings", "regressions", "after_gate")):
        for key, row in state[group].items():
            if target == "code" and row["role"] != "CODE":
                continue
            proof = task.get(mapping, {}).get(key, {})
            require("reviews/" + row["review_sha256"] + ".json")
            if proof.get("before"):
                require_receipt(proof["before"])
            if proof.get("exception"):
                require(proof["exception"])
    checks = []
    for gate in configured_gates(task["gates"]):
        if gate["id"] not in relevant:
            continue
        check = gate_status(root, gate, task["candidate"], final=True, checkout_context=task.get("_checkout_context"))
        binding = {key: check.get(key) for key in ("id", "status", "effective_inputs", "exit_code")}
        if check.get("receipt"):
            binding["receipt_sha256"] = require(check["receipt"])
        if check.get("output"):
            require(check["output"])
        if check.get("reuse"):
            binding["reuse_sha256"] = require(check["reuse"])
        for path in check.get("artifacts", {}).values():
            require(path)
        if "coverage" in gate:
            require(gate["coverage"]["baseline"])
        checks.append(binding)
    for criterion in task["acceptance"]:
        for proof in criterion["proofs"]:
            if proof["kind"] == "owner":
                require(proof["reference"])
    scope = packet["code_assessment_scope"]
    required_cases = [row for row in packet["behavior_evidence"]["cases"] if row["id"] in scope["required_cases"]]
    controls = {row["id"]: task.get("case_controls", {}).get(row["id"], {}) for row in required_cases}
    for control in controls.values():
        if control.get("receipt"):
            require_receipt(control["receipt"])
    if any(row["origin"] == "challenge" for row in required_cases):
        from behavior import challenge_ledger
        require("challenge-plan.json")
        plan = challenge_ledger(root)
        for row in required_cases:
            if row["origin"] == "challenge":
                require("challenges/" + plan["cases"][row["id"]]["plan_sha256"] + ".json")
    required_files = [files[key] for key in sorted(files)]
    basis = {"candidate": task["candidate"], "review_policy": effective_review_policy(task, root),
             "target": target, "diff": packet["diff"], "checks": checks, "required_files": required_files,
             "code_assessment_scope": scope, "required_cases": required_cases, "case_controls": controls,
             "acceptance_contract_sha256": files[str(evidence_path(root, "acceptance-contract.json"))]["sha256"],
             "obligations": state, "request_checks": task.get("request_checks", {}),
             "regressions": task.get("regressions", {}), "decisions": task.get("decisions", []),
             "preview": task.get("preview"), "delivery": task["delivery"]}
    if process_statements:
        basis["process_findings"] = process_statements
    if (task.get("_checkout_context") or {}).get("review_policy_revisions"):
        basis["review_policy_revision"] = policy_revision(task)
    manifest = {"candidate": task["candidate"], "target": target, "decision_basis_sha256": content_hash(basis),
                "files": required_files}
    report_name = task.get("_early_access_report", "reviewer-access.json") if target == "code" else "reviewer-code-final-access.json"
    manifest_sha, access_status, delta = reviewer_access(task, root, manifest, report_name)
    if access_status == "pending":
        blockers.append("CODE reviewer access")
    return {"decision_basis": basis, "decision_basis_sha256": manifest["decision_basis_sha256"], "access_manifest": manifest,
            "access_manifest_sha256": manifest_sha, "access_report": report_name,
            "access_status": access_status, "access_delta": delta, "blockers": blockers}


def code_decision_basis(packet):
    evidence = packet.get("code_evidence") or packet.get("incremental_evidence")
    return evidence.get("decision_basis_sha256") if evidence else None


def code_review_packet(task, root):
    task = checkout_task(task, root, "code-review")
    policy = effective_review_policy(task, root)
    if not policy["code_review"]:
        return skipped_review(task, root, "CODE")
    packet = _code_review_packet(task, root)
    packet["review_policy"] = policy
    packet["checkout_context"] = task["_checkout_context"]
    packet["review_protocol"] = review_protocol(root)
    packet["workflow_prerequisite"] = workflow_prerequisite(task, root)
    if incremental_configuration(task, root) is not None:
        checks = [gate_status(root, gate, task["candidate"], final=True, checkout_context=task.get("_checkout_context"))
                  for gate in configured_gates(task["gates"])]
        context = dict(packet, checks=checks,
                       review_obligations=obligations_status(task, root, checks, code=True))
        incremental = incremental_status(task, root, context, target="code")
        packet["incremental_evidence"] = incremental
        if incremental["blockers"]:
            packet["action"] = "blocked"
            packet["blockers"] = packet.get("blockers", []) + incremental["blockers"]
    elif not policy["detailed_evidence"] and not contract_status(task, root)[1]:
        compact = compact_code_evidence(task, root, packet)
        packet["code_evidence"] = compact
        if compact["blockers"]:
            packet["action"] = "blocked"
            packet["blockers"] = packet.get("blockers", []) + compact["blockers"]
    return packet


def early_code_status(task, root):
    policy = effective_review_policy(task, root)
    if not policy["code_review"]:
        return None, None
    decision = task.get("early_code_decision")
    if not policy["evidence_review"] and (not isinstance(decision, dict)
            or decision.get("candidate") != task["candidate"]
            or type(decision.get("required")) is not bool
            or not isinstance(decision.get("reason"), str) or not decision["reason"].strip()):
        return None, "Record the current early CODE decision and reason"
    repair_requires_code = ((task.get("final_review") or {}).get("verdict") == "REVISE"
                            and (task.get("repair_assessment") or {}).get("early_code") is True)
    explicitly_required = isinstance(decision, dict) and decision.get("required") is True
    if not explicitly_required and not repair_requires_code:
        if policy["evidence_review"]:
            return None, None
        try:
            retained = read_json(root / "early-code-current.json")
            recorded = read_json(evidence_path(root, retained["reference"]))
            if recorded["candidate"] != task["candidate"]:
                return None, None
            # A current review actually performed cannot be erased by changing
            # the conditional decision to 'not required'. Verify it below.
        except FileNotFoundError:
            if not (root / "early-code-current.json").exists():
                return None, None
            return None, "Retained current CODE judgment cannot be verified"
        except (OSError, KeyError, TypeError, ValueError):
            return None, "Retained current CODE judgment cannot be verified"
    if explicitly_required and decision.get("candidate") != task["candidate"]:
        return None, "Reassess the need for early CODE for the current candidate"
    try:
        receipt = read_json(root / "early-code-current.json")
        native = evidence_path(root, receipt["reference"])
        review = read_json(native)
        if (digest(native) == receipt["sha256"] and review["candidate"] == task["candidate"]
                and review["role"] == "CODE" and review["phase"] == "code"
                and review["verdict"] in ("APPROVE", "APPROVE_WITH_NITS", "APPROVE_WITH_OBSERVATIONS")
                and not any(finding["severity"] == "BLOCKER" for finding in review["findings"])
                and receipt["diff_sha256"] == digest(evidence_path(root, task["diff"]))
                and receipt["contract_sha256"] == digest(root / "acceptance-contract.json")):
            early_task = dict(task)
            if receipt.get("access_report"):
                if digest(evidence_path(root, receipt["access_report"])) != receipt.get("access_sha256"):
                    return None, "Retained early CODE access observation changed"
                early_task["_early_access_report"] = receipt["access_report"]
                if receipt.get("reviewer_access") is not None:
                    early_task["reviewer_access"] = receipt["reviewer_access"]
            packet = code_review_packet(early_task, root)
            current = code_decision_basis(packet)
            if current and current == review["decision_basis_sha256"]:
                if not policy["evidence_review"]:
                    if packet.get("action") == "blocked":
                        return None, "Current CODE proof or reviewer access is not verified"
                    if code_assessment_blockers(packet["code_assessment_scope"], review):
                        return None, "Current CODE judgment lacks sufficient applicable assessments"
                return receipt, None
            return None, "The early CODE decision basis changed; obtain a current CODE review"
    except (OSError, KeyError, TypeError, ValueError):
        pass
    return None, "Run required independent early CODE before final disposition or review"


def code_observation_status(task, root, receipt, obligations):
    """A final disposition retains the existing owner observation gate for CODE."""
    if not receipt:
        return None, None
    review = read_json(evidence_path(root, receipt["reference"]))
    findings = review.get("findings", [])
    exceptions = obligations.get("owner_exceptions", [])
    severities = {finding["severity"] for finding in findings}
    if exceptions:
        severities.add("CONCERN")
    routed = ("REVISE" if "BLOCKER" in severities else "APPROVE_WITH_OBSERVATIONS" if "CONCERN" in severities
              else "APPROVE_WITH_NITS" if "NIT" in severities else "APPROVE")
    if review["verdict"] != routed:
        return None, "CODE decision does not match its findings"
    if routed != "APPROVE_WITH_OBSERVATIONS":
        return None, None
    observations = {"findings": [finding for finding in findings if finding["severity"] == "CONCERN"],
                    "regression_exceptions": exceptions}
    sha = hashlib.sha256(json.dumps(observations, sort_keys=True).encode()).hexdigest()
    report = {"observations": observations, "observations_sha256": sha, "owner_approval": None}
    try:
        report["owner_approval"] = owner_decision(root, task["observation_approval"], task["candidate"],
                                                  "observations_sha256", sha)
    except (OSError, KeyError, TypeError, ValueError):
        return report, "explicit owner approval of CODE observations"
    return report, None


def reusable_early_code(task, root, packet):
    """An early judgment can be final only with identical complete proof."""
    receipt = packet.get("early_code_receipt")
    if not receipt:
        return None
    scope = packet["code_assessment_scope"]
    early_task = dict(task)
    if receipt.get("access_report"):
        early_task["_early_access_report"] = receipt["access_report"]
        if receipt.get("reviewer_access") is not None:
            early_task["reviewer_access"] = receipt["reviewer_access"]
    early = code_review_packet(early_task, root)
    earlier = early.get("code_evidence") or early.get("incremental_evidence") or {}
    terminal = packet.get("code_evidence") or packet.get("incremental_evidence") or {}
    if early.get("action") == "blocked" or early.get("code_assessment_scope") != scope:
        return None
    if earlier.get("access_status") not in ("verified", "reused"):
        return None
    if not earlier.get("decision_basis") or not terminal.get("decision_basis"):
        return None
    # These fields route the assessment. Every proof, applicable claim, receipt,
    # absence of deferred claims, current obligations and scope must match.
    def comparable(evidence):
        return {key: value for key, value in evidence["decision_basis"].items()
                if key not in ("target", "review_role", "code_assessment_scope")}
    if comparable(earlier) != comparable(terminal):
        return None
    native = read_json(evidence_path(root, receipt["reference"]))
    if code_assessment_blockers(scope, native):
        return None
    return {"reference": receipt["reference"], "sha256": receipt["sha256"],
            "decision_basis_sha256": earlier["decision_basis_sha256"]}


def collection_basis(task, root, packet):
    if "incremental_evidence" in packet:
        return packet["incremental_evidence"]["decision_basis_sha256"]
    return content_hash({"candidate": task["candidate"], "jobs": packet["governing_jobs"],
                         "gates": packet["checks"], "contract": digest(root / "acceptance-contract.json"),
                         "proof": packet["acceptance_evidence"], "behavior": packet["behavior_evidence"],
                         "obligations": packet["review_obligations"], "diff": packet["diff"]})


def build_packet(task, root, final, final_code=False):
    task = checkout_task(task, root, "review" if final else "resume")
    policy = effective_review_policy(task, root)
    role = final_review_role(policy)
    if final_code and role != "CODE":
        raise ValueError("Final CODE assessment requires CODE enabled and EVIDENCE disabled")
    if final and not policy["evidence_review"] and not final_code:
        return skipped_review(task, root, "EVIDENCE")
    if not final and not policy["evidence_review"]:
        return terminal_packet(task, root)
    candidate = task["candidate"]
    saved = task.get("saved_candidate")
    preview = preview_status(task["preview"])
    gates = configured_gates(task["gates"])
    if not isinstance(candidate, str) or not candidate.strip():
        raise ValueError("The handoff needs a candidate identity")
    checks = [gate_status(root, gate, candidate, final, checkout_context=task.get("_checkout_context")) for gate in gates]
    accepted = {"passed", "reused"} if final else {"reusable"}
    blockers = [check["id"] for check in checks if check["status"] not in accepted]
    prerequisite = workflow_prerequisite(task, root)
    blockers.extend(prerequisite["review_blockers"])
    packet = {
        "candidate": candidate, "saved_candidate": saved, "candidate_changed": saved != candidate,
        "preview": preview, "checks": checks, "blockers": blockers,
        "review_protocol": review_protocol(root), "review_policy": policy,
        "checkout_context": task["_checkout_context"], "workflow_prerequisite": prerequisite,
    }
    acceptance = acceptance_status(task, root, checks)
    obligations = obligations_status(task, root, checks)
    blockers.extend(acceptance["blockers"] + obligations["blockers"])
    packet.update(acceptance_evidence=acceptance, review_obligations=obligations,
                  process_findings=unresolved_process_findings(task, root))
    behavior = ({"cases": [], "blockers": []} if acceptance.get("reason")
                else behavior_status(task, root, checks))
    packet["behavior_evidence"] = behavior
    blockers.extend(behavior["blockers"])
    if final:
        diff = evidence_path(root, task["diff"])
        packet.update(diff={"path": str(diff), "sha256": digest(diff)},
                      acceptance=task["acceptance"], decisions=task.get("decisions", []),
                      findings=task.get("findings", []), delivery=task["delivery"],
                      ready_for_review=not blockers)
        if "scope" in task:
            packet["scope"] = task["scope"]
        collection = governing.snapshot(root, task)
        if not collection["required"]:
            blockers.extend("governing job " + row["job"] + ": " + row["reason"] for row in collection["outstanding"])
        code_receipt, code_blocker = early_code_status(task, root)
        packet["early_code_receipt"] = code_receipt
        packet["final_reviewer"] = role
        if code_blocker and not collection["required"]:
            blockers.append(code_blocker)
        if final_code:
            packet["code_assessment_scope"] = {"required_criteria": sorted(row["id"] for row in acceptance["criteria"]),
                "required_cases": sorted(row["id"] for row in behavior["cases"]),
                "deferred_criteria": [], "deferred_cases": []}
            if code_blocker and code_blocker not in blockers:
                blockers.append(code_blocker)
            resume_state = task.get("resume_state") or {}
            resume_task = (dict(task, resume_state=dict(resume_state, phase="awaiting_final_review"))
                           if resume_state.get("phase") == "awaiting_disposition" else task)
            blockers.extend(resume_blockers(resume_task))
        if collection["required"]:
            packet["governing_jobs"] = collection["jobs"]
    if incremental_configuration(task, root) is not None:
        incremental = incremental_status(task, root, packet)
        packet["incremental_evidence"] = incremental
        blockers.extend(incremental["blockers"])
        if final:
            packet["ready_for_review"] = not blockers
    if final_code and not policy["detailed_evidence"] and not acceptance.get("reason"):
        compact = compact_code_evidence(task, root, packet, target="final")
        packet["code_evidence"] = compact
        blockers.extend(compact["blockers"])
    if not final:
        packet["route"] = resume_route(task, packet)
    elif collection["required"]:
        if not final_code:
            blockers.extend(resume_blockers(task))
        basis = collection_basis(task, root, packet)
        confirmed = collection["confirmation"] == {"candidate": candidate, "basis_sha256": basis}
        packet["evidence_collection"] = {"basis_sha256": basis, "confirmed": confirmed,
                                         "outstanding": collection["outstanding"]}
        plan = recovery_plan(task, root, checks, "final")
        readiness = final_readiness(packet, plan, collection, confirmed, code_blocker)
        packet.update(final_readiness=readiness, ready_for_review=readiness["ready"])
        for row in readiness["blockers"]:
            if row.get("job"):
                packet["blockers"].append("governing job " + row["job"] + ": " + row["reason"])
            elif row.get("state") in ("confirmation_required", "code_required"):
                packet["blockers"].append(row["reason"])
    if final and not final_code and not collection["required"]:
        packet["ready_for_review"] = not blockers
    if final_code:
        reusable = reusable_early_code(task, root, packet)
        if reusable:
            packet["reusable_early_code"] = reusable
            evidence = packet.get("code_evidence") or packet.get("incremental_evidence")
            evidence["access_status"] = "reused"
            evidence["access_delta"] = []
            access_blocker = "CODE reviewer access" if "code_evidence" in packet else "incremental reviewer access"
            evidence["blockers"] = [blocker for blocker in evidence["blockers"] if blocker != access_blocker]
            packet["blockers"] = [blocker for blocker in packet["blockers"] if blocker != access_blocker]
            blockers = packet["blockers"]
        packet["ready_for_review"] = not packet["blockers"]
        if "final_readiness" not in packet:
            packet["route"] = ("repair" if any(check.get("current_failure") for check in checks)
                               else "code_review" if code_blocker else "final_review" if not blockers else "resume_work")
        else:
            packet["route"] = packet["final_readiness"]["route"]
            packet["ready_for_review"] = packet["final_readiness"]["ready"]
    return packet


def terminal_packet(task, root):
    policy = effective_review_policy(task, root)
    if final_review_role(policy) == "CODE":
        return build_packet(task, root, final=True, final_code=True)
    return workflow_disposition(task, root)


def workflow_disposition(task, root):
    """Verify a current flight with no independent EVIDENCE judgment.

    This result reports check readiness only. It deliberately contains no
    reviewer verdict and cannot create or substitute an accepted review context.
    """
    task = checkout_task(task, root, "disposition")
    policy = effective_review_policy(task, root)
    if final_review_role(policy):
        raise ValueError("An independent final reviewer is enabled; use the normal verdict gate")
    candidate = task["candidate"]
    checks = [gate_status(root, gate, candidate, final=True, checkout_context=task.get("_checkout_context"))
              for gate in configured_gates(task["gates"])]
    blockers = [check["id"] for check in checks if check["status"] not in ("passed", "reused")]
    prerequisite = workflow_prerequisite(task, root)
    blockers.extend(prerequisite["review_blockers"])
    acceptance = acceptance_status(task, root, checks)
    obligations = obligations_status(task, root, checks)
    behavior = ({"cases": [], "blockers": []} if acceptance.get("reason")
                else behavior_status(task, root, checks))
    blockers.extend(acceptance["blockers"] + obligations["blockers"] + behavior["blockers"])
    blockers.extend("unresolved process finding:" + item["spec"]["id"] for item in unresolved_process_findings(task, root))
    # An explicitly configured review-only proof cannot be treated as satisfied
    # just because its independent final reviewer was disabled. Use a verified
    # owner or native check proof when such a requirement remains applicable.
    for criterion in acceptance["criteria"]:
        if any(proof["status"] == "review-required" for proof in criterion["proofs"]):
            blockers.append("explicit review proof:" + criterion["id"])
    if task.get("resume_state", {}).get("phase") == "awaiting_disposition":
        resume_task = dict(task, resume_state=dict(task["resume_state"], phase="awaiting_final_review"))
    else:
        resume_task = task
    blockers.extend(resume_blockers(resume_task))
    code_receipt, code_blocker = early_code_status(task, root)
    if code_blocker:
        blockers.append(code_blocker)
    code_status = ("skipped" if not policy["code_review"] else "current" if code_receipt
                   else "required" if code_blocker else "not-required")
    observations, observation_blocker = code_observation_status(task, root, code_receipt, obligations)
    if observation_blocker:
        blockers.append(observation_blocker)
    packet = {**policy_packet(task, root), "review_skipped": True, "checks": checks,
              "code_review": code_status, "checkout_context": task["_checkout_context"],
              "workflow_prerequisite": prerequisite, "acceptance_evidence": acceptance,
              "review_obligations": obligations, "behavior_evidence": behavior,
              "early_code_receipt": code_receipt, "code_observations": observations}
    collection = governing.snapshot(root, task)
    if not collection["required"]:
        blockers.extend("governing job " + row["job"] + ": " + row["reason"] for row in collection["outstanding"])
    if collection["required"]:
        diff = evidence_path(root, task["diff"])
        packet.update(governing_jobs=collection["jobs"], diff={"path": str(diff), "sha256": digest(diff)})
        basis = collection_basis(task, root, packet)
        confirmed = collection["confirmation"] == {"candidate": candidate, "basis_sha256": basis}
        packet["evidence_collection"] = {"basis_sha256": basis, "confirmed": confirmed,
                                         "outstanding": collection["outstanding"]}
        blockers.extend("governing job " + row["job"] + ": " + row["reason"]
                        for row in collection["outstanding"])
        blockers.extend("governing job " + job["id"] + ": refresh unsuccessful work"
                        for job in collection["latest"] if job["collection"]["outcome"] not in ("passed", "reused"))
        if not confirmed:
            blockers.append("Explicitly confirm the current governing evidence")
    packet["blockers"] = sorted(set(blockers))
    packet["ready"] = not blockers
    packet["disposition"] = "CHECKS_PASSED" if packet["ready"] else "PENDING"
    cheap = {gate["id"] for gate in task["gates"] if gate.get("phase") == "cheap"}
    cheap_passed = all(check["status"] in ("passed", "reused") for check in checks if check["id"] in cheap)
    packet["route"] = ("disposition" if packet["ready"] else "repair" if any(check.get("current_failure") for check in checks)
                       else "code_review" if code_blocker and cheap_passed and not prerequisite["review_blockers"]
                       else "collect_evidence" if collection["required"] and not packet["evidence_collection"]["confirmed"]
                       and all(check["status"] in ("passed", "reused") for check in checks)
                       else "resume_work")
    # Bind an exact current observation for the separate owner landing gate.
    # File/digest integrity is reverified in the recorded checkout at landing.
    disposition_basis = {"candidate": candidate, "policy": policy,
        "policy_revision": policy_revision(task),
        "contract": digest(evidence_path(root, "acceptance-contract.json")), "checks": checks,
        "acceptance": acceptance, "obligations": obligations, "behavior": behavior,
        "code": code_receipt, "code_decision": task.get("early_code_decision"), "code_observations": observations,
        "collection": packet.get("evidence_collection"), "delivery": task["delivery"],
        "preview": task.get("preview"), "resume": task.get("resume_state"), "blockers": packet["blockers"]}
    process = process_disposition_basis(task, root)
    if process:
        disposition_basis["process_findings"] = process
    packet["disposition_basis_sha256"] = content_hash(disposition_basis)
    return packet


def landing_disposition(task_path, evidence_dir):
    """Reobserve the disposition while the landing controller owns its lock."""
    global _GATE_STATUS
    _GATE_STATUS = {}
    root = evidence_directory(evidence_dir, Path.cwd())
    result = workflow_disposition(read_json(task_path), root)
    return {key: result[key] for key in ("candidate", "review_policy", "ready", "disposition_basis_sha256")}


def landing_final_code(task_path, evidence_dir):
    """Reobserve the exact native CODE judgment while the landing lock is held."""
    global _GATE_STATUS
    _GATE_STATUS = {}
    root = evidence_directory(evidence_dir, Path.cwd())
    task = read_json(task_path)
    saved = task.get("final_code_validation") or {}
    binding = saved["final_code_binding"]
    native = evidence_path(root, binding["review"])
    if digest(native) != binding["review_sha256"]:
        raise ValueError("Retained native final CODE judgment changed")
    task = checkout_task(task, root, "final-code-review")
    packet = build_packet(task, root, final=True, final_code=True)
    review = read_json(native)
    current = verdict_status(task, root, packet, review, binding["review_sha256"])
    return {"candidate": packet["candidate"], "review_policy": packet["review_policy"],
            "basis_sha256": code_decision_basis(packet), "binding": binding,
            "role": current["role"], "verdict": current["verdict"],
            "observations_sha256": current["observations_sha256"],
            "ready_for_approval": current["ready_for_approval"]}


def landing_collection(task_path, evidence_dir):
    """Observe the final basis while the landing controller owns the lock."""
    global _GATE_STATUS
    _GATE_STATUS = {}
    root = evidence_directory(evidence_dir, Path.cwd())
    task = read_json(task_path)
    packet = build_packet(task, root, final=True)
    return {"candidate": packet["candidate"], "evidence_collection": packet["evidence_collection"],
            "resume_reconciled": not resume_blockers(task)}


def preflight(task, root, amendment=None):
    """Exercise the actual recorder and verifier without running project tests."""
    task = checkout_task(task, root, "preflight")
    from configuration import validate_config
    validate_config(task, root)
    configured_gates(task["gates"])
    contract = freeze(task, root, amendment)
    probe = root / "preflight"
    probe.mkdir(mode=0o700, exist_ok=True)
    command = [sys.executable, "-c", "print('FlightCheck evidence round trip')"]
    fingerprint_command = [sys.executable, "-c", "print('FlightCheck preflight v1')"]
    request = {"command": command, "scope": "Evidence handoff preflight", "summary": None,
               "fingerprint_command": fingerprint_command, "artifacts": [], "configuration_dependencies": []}
    invocation = [sys.executable, "-B", str(Path(__file__).with_name("capture_check.py")),
                  "--evidence-dir", str(probe), "--candidate", task["candidate"],
                  "--scope", request["scope"], "--gate", "preflight", "--owner", "controller",
                  "--configuration-dependencies", "[]",
                  "--fingerprint-command", json.dumps(fingerprint_command), "--refresh"]
    if checkout_identity(task["_checkout_context"]) is not None:
        invocation += ["--checkout-binding", json.dumps(task["_checkout_context"]["checkout_binding"])]
    invocation += ["--", *command]
    result = subprocess.run(invocation, capture_output=True, text=True)
    if result.returncode:
        raise ValueError("Evidence preflight failed: " + result.stdout + result.stderr)
    check = gate_status(probe, {"id": "preflight", "request": request}, task["candidate"], final=True,
                        checkout_context=task.get("_checkout_context"))
    if check["status"] != "passed":
        raise ValueError("Evidence preflight receipt could not be verified")
    result = {**policy_packet(task, root), "contract": contract, "evidence": str(root),
              "checkout_context": task["_checkout_context"],
              "probe": check, "ready": True, "review_protocol": review_protocol(root),
              "reviewer_access": "The adapter must separately verify read access and write rejection in the actual reviewer client."}
    if incremental_configuration(task, root) is not None:
        result["dependency_map"] = declared_dependencies(task)
        result["access_report"] = "reviewer-access.json"
    return result


def supersede_acceptance(task_path, task, root, review_path, context, guard_phase, reason, validated=None):
    """A recorded or attempted final EVIDENCE judgment that neither approves nor
    leaves a checkpoint is the newest final decision: retire older reuse."""
    if validated is None:
        try:
            review = json.loads(review_path.read_bytes())
        except (OSError, ValueError):
            return False
    else:
        review, source = validated
    if (not isinstance(review, dict) or review.get("role") != "EVIDENCE" or review.get("candidate") != task["candidate"]
            or review.get("phase") in ("code", "disposition")):
        return False
    verify_checkout(Path.cwd(), task, context, guard_phase)
    saved_task = read_json(task_path)
    previous = saved_task.pop("review_checkpoint", None)
    # A failed copy may have saved an incomplete replacement already. Retain
    # the earlier native provenance without ever restoring its reusable state.
    previous = task.get("review_checkpoint") or previous
    saved_task["review_superseded"] = {
        "review_sha256": digest(review_path) if validated is None else source,
        "verdict": review.get("verdict"), "reason": reason,
        "checkpoint_native_review": (previous or {}).get("incremental_context", {}).get("native_review"),
        "validation_native_review": (saved_task.get("review_validation") or {}).get("incremental_context", {}).get("native_review")}
    write_json(task_path, saved_task)
    return True


def write_private_admission(path, value):
    descriptor, name = tempfile.mkstemp(prefix=".review-admission-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def review_admission(root):
    path = root / "review-admission.json"
    return read_json(path) if path.exists() else None


def admit_review(task, root, target):
    if (review_admission(root) or {}).get("state") == "running":
        raise ValueError("The prior dispatched review is still running; reconcile its response or interruption")
    policy = effective_review_policy(task, root)
    role = "CODE" if target == "code" and policy["code_review"] else final_review_role(policy) if target == "final" else None
    if role is None:
        raise ValueError("The selected independent reviewer is disabled")
    packet = (code_review_packet(task, root) if target == "code"
              else build_packet(task, root, final=True, final_code=role == "CODE"))
    if packet.get("action") == "blocked" or target == "final" and not packet.get("ready_for_review"):
        raise ValueError("Resolve reviewer admission prerequisites before dispatch")
    if packet.get("reusable_early_code"):
        raise ValueError("Reuse the full current early CODE judgment via verdict; no new reviewer dispatch is necessary")
    from checkout_guard import bind_review_evidence_root
    bind_review_evidence_root(task, root)
    result = {"admission_id": secrets.token_hex(16), "state": "running", "role": role,
              "phase": target, "candidate": task["candidate"],
              "review_policy_revision": policy_revision(task), "policy": policy,
              "decision_basis_sha256": code_decision_basis(packet), "started_at": time.time()}
    write_private_admission(root / "review-admission.json", result)
    return result


def admission_identity(admission):
    # An earlier in-flight marker can only be explicitly reconciled against
    # its exact retained bytes; new admissions always carry a random ID.
    return admission.get("admission_id") or content_hash(admission)[:32]


def finish_review_admission(root, task, review=None, review_sha=None, interrupted=None, admission_id=None):
    previous = review_admission(root)
    if not previous or previous.get("state") != "running":
        if interrupted:
            raise ValueError("No actual dispatched reviewer is outstanding")
        return None
    identity = admission_identity(previous)
    if review is not None:
        if not matches_review_admission(previous, task, review):
            raise ValueError("The native response differs from the admitted reviewer, review policy or candidate")
        result = dict(previous, admission_id=identity, state="completed", native_review_sha256=review_sha, finished_at=time.time())
    else:
        if admission_id != identity:
            raise ValueError("Stale review interruption; identify the exact currently dispatched reviewer")
        result = dict(previous, admission_id=identity, state="interrupted", interruption=interrupted, finished_at=time.time())
    history = root / "review-admissions"
    history.mkdir(mode=0o700, exist_ok=True)
    write_private_admission(history / (identity + ".json"), result)
    write_private_admission(root / "review-admission.json", result)
    return result


def matches_review_admission(admission, task, review):
    return (admission_identity(admission) == review.get("admission_id")
            and admission["candidate"] == task["candidate"] == review.get("candidate")
            and admission["review_policy_revision"] == policy_revision(task)
            and admission["role"] == review.get("role")
            and admission["phase"] == (review.get("phase") or "final")
            and admission["decision_basis_sha256"] == review.get("decision_basis_sha256"))


def validate_review_admission(admission, task, review, native_sha):
    if admission and admission["state"] == "running":
        if not matches_review_admission(admission, task, review):
            raise ValueError("Native response does not match the currently admitted review identity")
    elif admission and admission.get("admission_id"):
        # Exact revalidation of the latest completed native response (for
        # example after candidate-specific observations are accepted) is valid.
        # No older or interrupted dispatch can replace that actual response.
        if (admission["state"] != "completed" or review.get("admission_id") != admission["admission_id"]
                or native_sha != admission.get("native_review_sha256")):
            raise ValueError("Native response belongs to a stale or incomplete review admission")
    elif review.get("admission_id") is not None:
        raise ValueError("Native response names an unknown review admission")


def main():
    global _GATE_STATUS
    _GATE_STATUS = {}
    parser = argparse.ArgumentParser(description=__doc__)
    evidence_modes = ("evidence-register", "evidence-collect", "evidence-confirm")
    parser.add_argument("mode", choices=("policy", "preflight", "resume", "review", "code-review", "final-code-review", "checks", "brief", "requests", "verdict", "next-action", "challenge-brief", "challenges", "challenge-review", "disposition", "disposition-review", "schema", "refresh", "review-admit", "review-interrupt", *evidence_modes))
    parser.add_argument("--task", type=Path)
    parser.add_argument("--kind", choices=("challenge", "review", "coverage"), help="Machine-readable JSON Schema to export")
    parser.add_argument("--candidate", help="New candidate identity for refresh only; frozen requirements stay unchanged")
    parser.add_argument("--evidence-dir", type=Path)
    parser.add_argument("--review", type=Path, help="Actual native reviewer output for requests/verdict")
    parser.add_argument("--amend-contract", help="Evidence-root-relative owner scope decision; preflight only")
    parser.add_argument("--target", choices=("code", "final"), default="code",
                        help="Review whose dependencies next-action should reconcile")
    parser.add_argument("--prepare", action="store_true", help="Prepare the final packet for access probes")
    parser.add_argument("--job", help="Exact governing evidence job identifier")
    parser.add_argument("--gate", help="Configured gate for a governing check")
    parser.add_argument("--evidence-name", help="Name for a governing job outside a configured gate")
    parser.add_argument("--owner", choices=("controller", "worker"), default="controller")
    parser.add_argument("--receipt", help="Exact terminal native recorder receipt to collect")
    parser.add_argument("--interrupted", help="Reconcile an observed interruption with no terminal receipt")
    parser.add_argument("--admission-id", help="Exact dispatched reviewer ID for review-interrupt")
    args = parser.parse_args()
    if args.candidate is not None and args.mode != "refresh":
        parser.error("--candidate is only available during refresh")
    if args.mode != "schema" and args.task is None:
        parser.error("--task is required except for schema export")
    if args.mode not in ("brief", "challenge-brief", "schema", "policy") and args.evidence_dir is None:
        parser.error("--evidence-dir is required for receipt and review commands")
    final = args.mode in ("review", "final-code-review")
    if args.mode in ("requests", "verdict", "challenges", "challenge-review") and args.review is None:
        parser.error("--review is required for requests/verdict/challenges")
    if args.admission_id is not None and args.mode != "review-interrupt":
        parser.error("--admission-id is only available with review-interrupt")
    if args.mode == "review-interrupt" and not args.admission_id:
        parser.error("review-interrupt requires the exact --admission-id")
    if args.amend_contract and args.mode != "preflight":
        parser.error("--amend-contract is only available during preflight")
    if args.prepare and not final:
        parser.error("--prepare is only available with review")
    boundary = ExitStack()
    try:
        if args.mode == "schema":
            if args.kind is None:
                parser.error("schema requires --kind challenge, review or coverage")
            print(json.dumps(schema(args.kind), indent=2))
            return 0
        task = read_json(args.task)
        if args.mode in ("checks", "brief", "code-review", "final-code-review", "review", "resume", "next-action", "evidence-register", "review-admit"):
            from checkout_guard import activate_review_policy
            activate_review_policy(Path.cwd(), task)
        if args.mode in ("review-admit", "review-interrupt", "requests", "verdict"):
            from checkout_guard import review_policy_execution
            boundary.enter_context(review_policy_execution(Path.cwd(), task))
        # Guard before probes, contract writes, reviewer recording or approval.
        # Schema export above remains independent of a checkout/selected flight.
        guard_phase = "review" if args.mode in ("review", "code-review", "final-code-review", "verdict", "requests", "disposition", "disposition-review", "review-admit", "review-interrupt") else "implementation"
        context = verify_checkout(Path.cwd(), task, phase=guard_phase)
        task["_checkout_context"] = context
        route_root = args.evidence_dir.resolve() if args.evidence_dir else args.task.resolve().parent
        if args.mode in ("brief", "checks", "code-review", "final-code-review", "review", "resume", "next-action"):
            route = workflow_prerequisite(task, route_root)
            if not route["implementation_allowed"]:
                print(json.dumps(dict(route, action="blocked", next_action=route["action"],
                                      blockers=[route["reason"]], workflow_prerequisite=route,
                                      checkout_context=context), indent=2))
                return 1
        policy = effective_review_policy(task, route_root)
        if args.mode == "policy":
            packet = policy_packet(task, route_root)
        elif args.mode == "code-review" and not policy["code_review"]:
            packet = skipped_review(task, route_root, "CODE")
        elif args.mode == "review" and not policy["evidence_review"]:
            packet = skipped_review(task, route_root, "EVIDENCE")
        elif args.mode == "brief":
            packet = implementation_brief(task, route_root)
        elif args.mode == "challenge-brief":
            packet = (challenge_brief(task) if policy["detailed_evidence"] and (policy["code_review"] or policy["evidence_review"])
                      else {**policy_packet(task, route_root), "action": "skip", "review_skipped": True,
                            "reason": "Independent Plan challenge is not enabled for this flight"})
        else:
            root = evidence_directory(args.evidence_dir, Path.cwd(), create=args.mode == "preflight")
            if args.mode in (*evidence_modes, "review", "final-code-review", "resume", "verdict", "requests", "refresh", "preflight", "challenges", "disposition", "review-admit", "review-interrupt") or (
                    args.mode == "next-action" and args.target == "final"):
                boundary.enter_context(governing.transaction(root))
                task = read_json(args.task)
                task["_checkout_context"] = context
            task = checkout_task(task, root, args.mode)
            policy = effective_review_policy(task, root)
            if args.mode in ("evidence-register", "evidence-confirm") and not policy["detailed_evidence"]:
                raise ValueError("Detailed evidence collection is disabled for this flight")
            if args.mode == "verdict" and not final_review_role(policy):
                raise ValueError("Both independent reviewers are disabled; use disposition")
            if args.mode in ("challenges", "challenge-review") and (not policy["detailed_evidence"]
                    or not (policy["code_review"] or policy["evidence_review"])):
                raise ValueError("Independent Plan challenge is not enabled for this flight")
            if args.mode == "preflight":
                packet = preflight(task, root, args.amend_contract)
            elif args.mode == "review-admit":
                packet = admit_review(task, root, args.target)
            elif args.mode == "review-interrupt":
                if not args.interrupted or not args.interrupted.strip():
                    raise ValueError("Record the actual interruption before releasing the reviewer admission")
                packet = finish_review_admission(root, task, interrupted=args.interrupted, admission_id=args.admission_id)
            elif args.mode == "evidence-register":
                _, error = contract_status(task, root)
                if error:
                    raise ValueError(error)
                packet = governing.register(root, task, args.job, args.gate, args.evidence_name, args.owner)
            elif args.mode == "evidence-collect":
                packet = governing.collect(root, args.job, args.receipt, args.interrupted)
            elif args.mode == "evidence-confirm":
                if not governing.required(root, task):
                    raise ValueError("Register governing evidence before confirming its collection")
                current = (build_packet(task, root, final=True) if policy["evidence_review"]
                           else terminal_packet(task, root))
                collection = current["evidence_collection"]
                packet = governing.confirm(root, task["candidate"], collection["basis_sha256"], collection)
            elif args.mode == "refresh":
                _, error = contract_status(task, root)
                if error:
                    raise ValueError(error)
                if not args.candidate or not args.candidate.strip():
                    raise ValueError("refresh requires --candidate with the newly observed identity")
                if root not in args.task.resolve().parents or args.task.is_symlink():
                    raise ValueError("refresh requires the task file inside its private evidence root")
                before = task["candidate"]
                task["candidate"] = args.candidate
                # Keep saved_candidate, baselines, acceptance, gates, witnesses,
                # expected outcomes and every retained obligation untouched.
                saved_task = read_json(args.task)
                saved_task["candidate"] = args.candidate
                write_json(args.task, saved_task)
                packet = {"candidate": args.candidate, "previous_candidate": before,
                          "status": "refreshed", "next": "Run resume and next-action; old proofs/verdicts are not refreshed by this command"}
            elif args.mode == "challenges":
                _, error = contract_status(task, root)
                if error:
                    raise ValueError(error)
                packet = record_plan(task, root, args.review)
            elif args.mode == "challenge-review":
                packet = proposal_packet(task, root, args.review)
            elif args.mode in ("requests", "verdict"):
                # The packet this native review is bound to, before its own
                # obligations are appended; a claim checkpoint uses exactly it.
                admission = review_admission(root)
                if admission and (admission.get("state") == "running" or admission.get("admission_id")):
                    _, observed_review, native_sha = response(root, args.review, "review")
                    validate_review_admission(admission, task, observed_review, native_sha)
                else:
                    # Preserve the existing legacy response-validation and
                    # checkpoint-retirement route. An identified native response
                    # still cannot claim an unknown modern admission.
                    try:
                        observed_review = read_json(args.review)
                    except (OSError, TypeError, ValueError):
                        observed_review = None
                    if isinstance(observed_review, dict) and "admission_id" in observed_review:
                        _, observed_review, native_sha = response(root, args.review, "review")
                        validate_review_admission(admission, task, observed_review, native_sha)
                tracked = governing.required(root, task)
                final_code = final_review_role(policy) == "CODE"
                reviewed_packet = (build_packet(task, root, final=True, final_code=final_code) if args.mode == "verdict"
                                   and (final_code or tracked or review_protocol(root) == INCREMENTAL_PROTOCOL) else None)
                reuse_early = False
                if args.mode == "verdict" and (tracked or final_code):
                    _, incoming, _ = response(root, args.review, "review")
                    blockers = list(reviewed_packet["blockers"])
                    reuse = reviewed_packet.get("reusable_early_code") or {}
                    reuse_early = (final_code and incoming.get("phase") == "code" and incoming.get("role") == "CODE"
                                   and reuse.get("sha256") == digest(args.review))
                    if incoming.get("role") != final_review_role(policy) or (final_code and incoming.get("phase") != "final" and not reuse_early):
                        blockers.append("current authorized final reviewer role and phase")
                    basis = (reuse["decision_basis_sha256"] if reuse_early else code_decision_basis(reviewed_packet)
                             if final_code else reviewed_packet["evidence_collection"]["basis_sha256"])
                    if incoming.get("decision_basis_sha256") != basis:
                        blockers.append("current incremental decision basis")
                    if blockers or not reviewed_packet["ready_for_review"]:
                        packet = {"candidate": task["candidate"], "ready_for_approval": False,
                                  "blockers": sorted(set(blockers)), "checkout_context": context,
                                  "final_readiness": reviewed_packet.get("final_readiness")}
                        print(json.dumps(packet, indent=2))
                        return 1
                try:
                    def retire_prior(review, source):
                        if review_protocol(root) == INCREMENTAL_PROTOCOL and review["verdict"] == "REVISE":
                            # Retire from the validated incoming judgment, never
                            # an unchecked cached representation. Keep task in
                            # memory unchanged for basis/checkpoint use.
                            supersede_acceptance(args.task, task, root, args.review, context, guard_phase,
                                                 "Final REVISE review is being recorded", validated=(review, source))
                    review = incoming if reuse_early else record_review(task, root, args.review, before_record=retire_prior)
                except (OSError, KeyError, TypeError, ValueError) as error:
                    if (not tracked and reviewed_packet is not None and supersede_acceptance(
                            args.task, task, root, args.review, context, guard_phase,
                            "Final review was not recorded: " + str(error))):
                        raise ValueError(str(error) + "; claim checkpoint not recorded and prior reuse superseded") from error
                    raise
                finish_review_admission(root, task, review=review, review_sha=digest(args.review))
                assessment_blockers = []
                if args.mode == "requests" and review.get("phase") == "code" and review["role"] == "CODE":
                    code = code_review_packet(task, root)
                    basis = code_decision_basis(code)
                    approving = review["verdict"] in ("APPROVE", "APPROVE_WITH_NITS", "APPROVE_WITH_OBSERVATIONS")
                    terminal = not policy["evidence_review"]
                    if terminal and approving:
                        assessment_blockers = code_assessment_blockers(code["code_assessment_scope"], review)
                    if terminal or (approving and code["action"] != "blocked" and basis
                                    and basis == review.get("decision_basis_sha256")):
                        # The latest actual native CODE judgment is retained for
                        # a terminal disposition, including incomplete judgments
                        # and REVISE; neither can leave a stale prior pass current.
                        sha = digest(args.review)
                        receipt = {"reference": "reviews/" + sha + ".json", "sha256": sha,
                                   "diff_sha256": code["diff"]["sha256"],
                                   "contract_sha256": digest(root / "acceptance-contract.json")}
                        evidence = code.get("code_evidence") or code.get("incremental_evidence")
                        if evidence and evidence.get("access_status") in ("verified", "reused"):
                            report = evidence_path(root, evidence["access_report"])
                            access_sha = digest(report)
                            retained = "reviews/access-" + access_sha + ".json"
                            target = evidence_path(root, retained)
                            if not target.exists():
                                target.write_bytes(report.read_bytes())
                            receipt.update(access_report=retained, access_sha256=access_sha,
                                           reviewer_access=task.get("reviewer_access"))
                        write_json(root / "early-code-current.json", receipt)
                if args.mode == "requests" and final_code:
                    checks = [gate_status(root, gate, task["candidate"], final=True, checkout_context=task.get("_checkout_context"))
                              for gate in configured_gates(task["gates"])]
                    final_packet = {"review_obligations": obligations_status(task, root, checks)}
                else:
                    final_packet = (build_packet(task, root, final=True) if policy["evidence_review"]
                                    else terminal_packet(task, root))
                packet = (verdict_status(task, root, final_packet, review, digest(args.review)) if args.mode == "verdict"
                          else {"candidate": task["candidate"], **final_packet["review_obligations"]})
                packet["checkout_context"] = context
                packet["review_policy"] = policy
                if assessment_blockers:
                    packet["code_assessment_blockers"] = assessment_blockers
                if args.mode == "verdict":
                    packet["workflow_prerequisite"] = final_packet["workflow_prerequisite"]
                    if tracked and packet["ready_for_approval"]:
                        task_file = args.task.resolve()
                        if root not in task_file.parents or args.task.is_symlink():
                            raise ValueError("Governing verdict needs its task file inside the private evidence directory")
                        packet["evidence_collection"] = {
                            "task": str(task_file.relative_to(root)),
                            "basis_sha256": final_packet["evidence_collection"]["basis_sha256"],
                        }
                    if review_protocol(root) != INCREMENTAL_PROTOCOL and not packet["ready_for_approval"]:
                        packet["claim_checkpoint"] = {"status": "not-recorded",
                            "reason": "Legacy review protocol records lack the bindings for claim checkpoints"}
                if args.mode == "verdict" and final_code:
                    if packet["ready_for_approval"]:
                        task_file = args.task.resolve()
                        if root not in task_file.parents or args.task.is_symlink():
                            raise ValueError("Final CODE verdict needs its task inside private evidence directory")
                        packet["final_code_binding"] = {"task": str(task_file.relative_to(root)),
                            "review": "reviews/" + digest(args.review) + ".json",
                            "review_sha256": digest(args.review), "basis_sha256": code_decision_basis(final_packet)}
                    saved_task = read_json(args.task)
                    saved_task["final_code_validation"] = packet
                    write_json(args.task, saved_task)
                if args.mode == "verdict" and not final_code and review_protocol(root) == INCREMENTAL_PROTOCOL:
                    checkpoint = None
                    if not packet["ready_for_approval"]:
                        checkpoint, reason = claim_checkpoint(
                            task, root, reviewed_packet, review, digest(args.review),
                            obligations=final_packet["incremental_evidence"]["unresolved_obligations"])
                        packet["claim_checkpoint"] = ({"status": "recorded", "claims": checkpoint["claims"],
                                                       "cases": checkpoint["cases"]} if checkpoint
                                                      else {"status": "not-recorded", "reason": reason})
                    if packet["ready_for_approval"] or checkpoint:
                        verify_checkout(Path.cwd(), task, context, guard_phase)
                        saved_task = read_json(args.task)
                        if packet["ready_for_approval"]:
                            # A later complete approval supersedes any REVISE checkpoint.
                            task["review_validation"] = saved_task["review_validation"] = packet
                            saved_task.pop("review_checkpoint", None)
                        else:
                            # Never APPROVE: retains only independently sufficient,
                            # finding-unlinked claims for dependency-aware reuse.
                            saved_task["review_checkpoint"] = checkpoint
                        saved_task.pop("review_superseded", None)
                        if checkpoint:
                            try:
                                save_checkpoint(args.task, saved_task, root, checkpoint,
                                                reviewed_packet["incremental_evidence"]["access_report"])
                            except BaseException:
                                retained = evidence_path(root, checkpoint["access"]["reference"])
                                complete = (read_json(args.task).get("review_checkpoint") == checkpoint
                                            and retained.is_file()
                                            and digest(retained) == checkpoint["access"]["sha256"])
                                # A complete replacement survives late interruption.
                                # Otherwise retire incomplete state in one write,
                                # retaining the original task's native provenance.
                                if not complete:
                                    supersede_acceptance(args.task, task, root, args.review, context, guard_phase,
                                        "Checkpoint access report retention failed; replacement not recorded")
                                raise
                        else:
                            write_json(args.task, saved_task)
                    elif supersede_acceptance(args.task, task, root, args.review, context, guard_phase,
                                              packet["claim_checkpoint"]["reason"]):
                        packet["review_superseded"] = read_json(args.task)["review_superseded"]
            elif args.mode == "checks":
                packet = check_plan(task, root)
            elif args.mode == "disposition" or (args.mode == "resume" and not policy["evidence_review"]):
                packet = workflow_disposition(task, root) if args.mode == "disposition" else terminal_packet(task, root)
                if args.mode == "disposition" and packet["ready"]:
                    task_file = args.task.resolve()
                    if root not in task_file.parents or args.task.is_symlink():
                        raise ValueError("Disposition needs its task file inside the private evidence directory")
                    packet["disposition_binding"] = {"task": str(task_file.relative_to(root)),
                                                     "basis_sha256": packet["disposition_basis_sha256"]}
            elif args.mode == "resume" and governing.required(root, task):
                packet = build_packet(task, root, final=True)
                packet["route"] = packet["final_readiness"]["route"]
            elif args.mode == "next-action":
                checks = [gate_status(root, gate, task["candidate"], final=True, checkout_context=task.get("_checkout_context"))
                          for gate in configured_gates(task["gates"])]
                target = "final" if args.target == "code" and not policy["code_review"] else args.target
                packet = recovery_plan(task, root, checks, target)
                if target == "final" and final_review_role(policy) == "CODE":
                    terminal = terminal_packet(task, root)
                    packet.update(route=terminal["route"], ready_for_review=terminal["ready_for_review"], blockers=terminal["blockers"])
                    if terminal["ready_for_review"]:
                        packet.update(state="ready", action="review", review_route={"next": "final", "role": "CODE"})
                    elif terminal["route"] == "code_review":
                        packet.update(state="needs_review", action="code_review")
                    elif terminal["route"] == "repair":
                        packet.update(state="needs_repair", action="repair")
                    elif packet["action"] == "review":
                        packet.update(state="waiting", action="wait")
                elif target == "final" and not policy["evidence_review"]:
                    disposition = workflow_disposition(task, root)
                    packet.update(route=disposition["route"], ready_for_review=False,
                                  ready_for_disposition=disposition["ready"], blockers=disposition["blockers"])
                    if disposition["ready"]:
                        packet.update(state="ready", action="disposition")
                    elif disposition["route"] == "code_review":
                        packet.update(state="needs_review", action="code_review")
                    elif disposition["route"] == "collect_evidence":
                        packet.update(state="waiting", action="wait")
                    elif packet["action"] == "review":
                        packet.update(state="waiting", action="wait")
                packet["workflow_prerequisite"] = workflow_prerequisite(task, root)
                if target == "final" and policy["evidence_review"] and governing.required(root, task):
                    final_packet = build_packet(task, root, final=True)
                    readiness = final_packet["final_readiness"]
                    packet.update(final_readiness=readiness, ready_for_review=readiness["ready"],
                                  route=readiness["route"], blockers=final_packet["blockers"])
                    if readiness["route"] == "collect_evidence":
                        packet.update(state="waiting", action="wait")
                        packet["review_route"] = {"next": "collect_evidence", "reason": "Reconcile governing evidence"}
                    elif readiness["route"] == "code_review":
                        packet.update(state="needs_review", action="code_review")
                        if packet["review_route"]["next"] == "final":
                            packet["review_route"] = {"next": "code", "reason": "Required early CODE review"}
                    elif readiness["route"] == "repair":
                        packet.update(state="needs_repair", action="repair")
                    elif not readiness["ready"] and packet["action"] == "review":
                        packet.update(state="waiting", action="wait")
            elif args.mode == "disposition-review":
                _, error = contract_status(task, root)
                if error:
                    raise ValueError(error)
                checks = [gate_status(root, gate, task["candidate"], final=True, checkout_context=task.get("_checkout_context"))
                          for gate in configured_gates(task["gates"])]
                packet = disposition_packet(task, root, checks, ledger(root))
            elif args.mode == "code-review":
                packet = code_review_packet(task, root)
            else:
                packet = build_packet(task, root, final, final_code=args.mode == "final-code-review")
                if args.prepare:
                    packet["action"] = "prepare"
        verify_checkout(Path.cwd(), task, context, guard_phase)
        if args.mode not in ("challenge-brief", "review-admit", "review-interrupt"):
            packet.setdefault("checkout_context", context)
            packet.setdefault("review_policy", policy)
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(2, f"Cannot build handoff packet: {error}\n")
    finally:
        boundary.close()
    print(json.dumps(packet, indent=2))
    return int(packet.get("action") == "blocked"
               or (final and not args.prepare and not packet.get("review_skipped") and not packet["ready_for_review"])
               or (args.mode == "verdict" and not packet["ready_for_approval"])
               or (args.mode == "disposition" and not packet["ready"]))


if __name__ == "__main__":
    # proof.py imports packet builders from "handoff"; share this module so a
    # single invocation keeps one gate-status observation.
    sys.modules.setdefault("handoff", sys.modules[__name__])
    from flight_metrics import track_handoff
    with track_handoff(sys.argv[1:]):
        raise SystemExit(main())
