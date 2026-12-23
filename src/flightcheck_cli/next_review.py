"""Phase 4 local signed decision admissions and compact, candidate-bound review briefs."""
import base64
import binascii
import copy
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import tempfile
import uuid

from . import next_qualification as qualification


PROTOCOL = "flightcheck-next-decision-v1"
MAX_KEY = 8192
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:@-]{0,127}")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def text(value, limit=1000):
    return isinstance(value, str) and bool(value.strip()) and len(value) <= limit


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def openssl(args, payload):
    try:
        result = subprocess.run(["openssl", *args], input=payload, capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("Native OpenSSL signing/verification is unavailable") from None
    require(result.returncode == 0, "Native signature or public key verification failed")
    return result.stdout


def public_identity(pem):
    require(isinstance(pem, str) and len(pem) <= MAX_KEY and pem.startswith("-----BEGIN PUBLIC KEY-----"), "Use a PEM public key")
    return hashlib.sha256(openssl(["pkey", "-pubin", "-outform", "DER"], pem.encode())).hexdigest()


def sign(value, key):
    path = Path(key)
    info = path.stat()
    require(not path.is_symlink() and stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
            and not stat.S_IMODE(info.st_mode) & 0o077, "Signer key must be a private regular file")
    return base64.b64encode(openssl(["dgst", "-sha256", "-sign", str(path)], canonical(value))).decode()


def verify(value, signature, public_key):
    require(isinstance(signature, str) and 0 < len(signature) <= 8192, "Invalid signature encoding")
    try:
        native = base64.b64decode(signature, validate=True)
    except (ValueError, binascii.Error):
        raise ValueError("Invalid signature encoding") from None
    with tempfile.TemporaryDirectory(prefix="next-signature-") as directory:
        pem = Path(directory) / "public.pem"
        proof = Path(directory) / "signature"
        pem.write_text(public_key)
        proof.write_bytes(native)
        openssl(["dgst", "-sha256", "-verify", str(pem), "-signature", str(proof)], canonical(value))


def contract_payload(raw):
    unsigned = copy.deepcopy(raw)
    unsigned["authority"].pop("signature", None)
    return {"protocol": PROTOCOL, "kind": "scope-authorization", "contract": unsigned}


def authorize_contract(raw, key):
    require(isinstance(raw, dict) and isinstance(raw.get("authority"), dict), "Contract requires proposed authority")
    signed = copy.deepcopy(raw)
    signed["authority"]["signature"] = sign(contract_payload(signed), key)
    return signed


def normalize_authority(raw, normalized):
    authority = raw["authority"]
    require("qualification" in normalized, "Signed decisions require a Phase 3 qualification plan")
    require(isinstance(authority, dict) and set(authority) == {"engineer", "owner", "reviewers", "signature"}, "Invalid authority declaration")
    engineer, reviewers = authority["engineer"], authority["reviewers"]
    require(isinstance(engineer, dict) and set(engineer) == {"client", "session"} and engineer["client"] in ("codex", "claude")
            and text(engineer["session"], 128), "Capture one engineering client session")
    roles = set()
    if normalized["independent_code"]: roles.add("CODE")
    if normalized["evidence_review"]: roles.add("EVIDENCE")
    require(isinstance(reviewers, dict) and set(reviewers) == roles, "Reviewer authority must match enabled policy roles")
    identifiers = {engineer["session"]}
    fingerprints = set()
    for principal in [authority["owner"], *reviewers.values()]:
        require(isinstance(principal, dict) and set(principal) == {"id", "public_key"} and text(principal["id"], 128)
                and principal["id"] not in identifiers, "Owner and independent reviewer identities must be distinct")
        fingerprint = public_identity(principal["public_key"])
        require(fingerprint not in fingerprints, "Owner and independent reviewers must have distinct public keys")
        identifiers.add(principal["id"])
        fingerprints.add(fingerprint)
    verify(contract_payload(raw), authority["signature"], authority["owner"]["public_key"])
    return copy.deepcopy(authority)


def engineering_sessions(state):
    """The original signed scope stays immutable across engineering handovers."""
    authority = state["contract"].get("authority")
    if not authority:
        return []
    return [authority["engineer"], *(entry["body"]["to"] for entry in state.get("session_replacements", []))]


def assignment(controller):
    from .next_controller import locked
    with locked(controller.lock):
        state = controller.load()
        controller.verify(state)
        sessions = engineering_sessions(state)
        require(sessions, "No signed engineering assignment is captured")
        return {"ok": True, "flight_id": state["flight_id"], "engineering_session": sessions[-1],
                "generation": len(sessions) - 1, "revision": state["revision"]}


def replace_session(controller, previous, client, session, reason, key):
    """Owner-only compare-and-replace; native work and review authority are unchanged."""
    from .next_controller import atomic_write, event, locked
    require(client in ("codex", "claude") and text(session, 128) and text(reason), "Invalid replacement session or owner reason")
    with locked(controller.lock):
        state = controller.load()
        controller.verify(state)
        require(not state.get("lifecycle"), "Flight has a landing preparation; reconcile its lifecycle separately")
        sessions = engineering_sessions(state)
        require(sessions and sessions[-1]["session"] == previous, "Expected engineering session is no longer current")
        authority = state["contract"]["authority"]
        reserved = {item["session"] for item in sessions}
        reserved.update(item["id"] for item in [authority["owner"], *authority["reviewers"].values()])
        reserved.update(item["session"] for item in state["decision_admissions"] if item["status"] == "consumed")
        require(session not in reserved, "Replacement session must be new and independent of decision signers")
        body = {"protocol": PROTOCOL, "kind": "engineering-session-replacement", "flight_id": state["flight_id"],
                "checkout": state["checkout"], "contract_digest": digest(state["contract"]),
                "generation": len(sessions), "from": sessions[-1], "to": {"client": client, "session": session},
                "owner": authority["owner"]["id"], "reason": reason}
        signature = sign(body, key)
        verify(body, signature, authority["owner"]["public_key"])
        state.setdefault("session_replacements", []).append({"body": body, "signature": signature})
        event(state, "engineering_session_replaced", previous=body["from"], current=body["to"],
              generation=body["generation"], authorization_digest=digest({"body": body, "signature": signature}))
        atomic_write(controller.path, state)
        return {"ok": True, "flight_id": state["flight_id"], "engineering_session": body["to"],
                "generation": body["generation"], "revision": state["revision"]}


def paired_path(brief_path):
    require(brief_path.name.endswith(".brief.json"), "Use a native decision brief file")
    return brief_path.with_name(brief_path.name.removesuffix(".brief.json") + ".response.json")


def sign_response(brief_path, decision, key, session):
    from .next_controller import atomic_write, locked
    brief, _ = qualification.read_json(brief_path)
    require(brief.get("protocol") == PROTOCOL and text(session, 128), "Invalid brief or signer session")
    body = {"protocol": PROTOCOL, "admission_id": brief["admission_id"], "flight_id": brief["flight_id"],
            "brief_digest": digest(brief), "candidate": brief["candidate"], "signer": brief["signer"], "session": session,
            "decision": decision}
    response = paired_path(brief_path)
    require(not response.exists(), "A decision already exists for this admission; do not overwrite it")
    # A lost signer releases the same advisory lock; no response may be overwritten.
    with locked(response.with_suffix(".lock")):
        require(not response.exists(), "A decision already exists for this admission")
        atomic_write(response, {"body": body, "signature": sign(body, key)})
    return response


def artifact_path(directory, admission_id, suffix):
    require(isinstance(admission_id, str) and re.fullmatch(r"[a-f0-9-]{36}", admission_id), "Invalid decision admission identity")
    return directory / ("decision-" + admission_id + "." + suffix + ".json")


def finding_paths(value):
    paths = qualification.strings(value, "finding dependencies")
    for path in paths:
        relative = PurePosixPath(path)
        require(str(relative) == path and not relative.is_absolute() and ".." not in relative.parts and ".git" not in relative.parts,
                "Finding dependency must be a canonical repository-relative path")
    return paths


def dependency_digest(root, paths):
    if not paths:
        return None
    try:
        values = {}
        for name in paths:
            if name == ".":
                values[name] = qualification.git(root, "rev-parse", "HEAD^{tree}")
            else:
                path = root / name
                require(path.resolve() == path and root in path.parents, "Finding dependency traverses a link")
                values[name] = qualification.directory_digest(path)
        return digest(values)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def artifact_intact(directory, provenance, state=None):
    try:
        identity = provenance["admission_id"]
        if state is not None:
            item = next(admission for admission in state["decision_admissions"] if admission["id"] == identity)
            require(item["status"] == "consumed" and digest(item["brief"]) == provenance["brief_digest"]
                    and item["receipt_digest"] == provenance["receipt_digest"], "Decision record mismatch")
        require(qualification.file_digest(artifact_path(directory, identity, "response")) == provenance["receipt_digest"], "Decision receipt changed")
        if provenance.get("evidence_digest"):
            evidence, _ = qualification.read_json(artifact_path(directory, identity, "evidence"))
            require(digest(evidence) == provenance["evidence_digest"], "Detailed evidence changed")
        return True
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        return False


def authority_problem(state, directory):
    if "authority" not in state["contract"]:
        return None
    decisions = []
    if state.get("ui_decision"):
        decisions.append(state["ui_decision"].get("provenance"))
    candidate = state["candidate"]
    if candidate is not None:
        for review in state["reviews"]:
            if review["candidate"] == candidate:
                decisions.append(review.get("provenance"))
                if review.get("owner_decision"):
                    decisions.append(review.get("owner_provenance"))
    if any(not proof or not artifact_intact(directory, proof, state) for proof in decisions):
        return "Current signed reviewer or owner decision receipt is missing or changed"
    return None


def finding_context(controller, state, runtime_scope):
    result = []
    for item in state["findings"].values():
        assessment = "open"
        if item["status"] != "open" and artifact_intact(controller.directory, item["provenance"], state):
            if item["candidate"] == state["candidate"]:
                assessment = "current"
            elif (item["status"] == "resolved" and item["candidate"]["commit"] != state["candidate"]["commit"]
                  and item["runtime_scope"] == runtime_scope and item["dependencies_digest"] is not None
                  and item["dependencies_digest"] == dependency_digest(controller.root, item["paths"])):
                assessment = "carry"
            else:
                assessment = "reopen"
        elif item["status"] != "open":
            assessment = "reopen"
        result.append({key: item[key] for key in ("id", "role", "phase", "severity", "summary", "paths", "status")}
                      | {"assessment": assessment})
    return result


def review_context(controller, state, role, phase):
    from .next_controller import current_attempt
    cache = {}
    checks = []
    evidence = []
    runtime = {}
    for check in qualification.required_checks(state["contract"]):
        if phase == "early" and check["stage"] != "CHEAP_TESTS":
            continue
        effective = qualification.binding(check, controller.root, cache=cache)
        runtime[check["id"]] = {key: effective[key] for key in ("runtime", "environment", "semantics")}
        attempt = current_attempt(state, check["id"])
        require(attempt and attempt["outcome"] == "PASSED", "Independent review requires current applicable native qualification")
        source_id = attempt.get("source_attempt", attempt["id"])
        source = next(item for item in state["attempts"] if item["id"] == source_id)
        checks.append({"id": check["id"], "execution": attempt["execution"], "attempt": source_id,
                       "receipt_digest": source["receipt_digest"], "coverage_count": source["coverage_count"]})
        if state["contract"]["detailed_evidence"]:
            evidence.append({"requirement": check["id"], "identities": check["proof"]["identities"], "binding": source["binding"],
                             "receipt": f"check-{source_id}.receipt.json", "log": source["log"], "log_digest": source["log_digest"],
                             "report_digest": source["report_digest"], "receipt_digest": source["receipt_digest"]})
    runtime_scope = digest(runtime)
    findings = finding_context(controller, state, runtime_scope)
    previous = next((review for review in reversed(state["reviews"]) if review["role"] == role and review["phase"] == phase), None)
    baseline = previous["candidate"]["commit"] if previous else state["base"]
    changes = qualification.git(controller.root, "diff", "--name-only", "--no-renames", "-z", baseline, state["candidate"]["commit"]).split("\0")
    changes = [path for path in changes if path]
    brief = {"role": role, "phase": phase, "candidate": state["candidate"], "checkout": str(controller.root),
             "scope": state["contract"]["scope"], "acceptance": state["contract"]["acceptance"],
             "risk_reason": state["contract"]["risk_reason"], "checks": checks, "findings": findings, "runtime_scope": runtime_scope,
             "change_baseline": baseline, "changed_paths": changes[:25], "changed_path_count": len(changes),
             "previous_assessment": previous["verdict"] if previous else None}
    if state["contract"]["detailed_evidence"]:
        detailed = {"flight_id": state["flight_id"], "candidate": state["candidate"], "checks": evidence,
                    "findings": findings, "changed_paths": changes, "acceptance": brief["acceptance"]}
    else:
        detailed = None
    return brief, detailed


def decision_context(controller, state, observed):
    from .next_controller import next_action, prerequisite, current_review
    require(not any(item["outcome"] == "RUNNING" for item in state["attempts"]), "Native execution is still running")
    action = next_action(state, prerequisite(state, observed))
    require("authority" in state["contract"], "Signed decision admissions require a captured authority contract")
    if action["command"] == "review":
        role = action["role"]
        brief, evidence = review_context(controller, state, role, action["phase"])
        signer = state["contract"]["authority"]["reviewers"][role]["id"]
    else:
        require(action.get("owner_decision_required") and action["command"] == "progress", "No independent or owner decision is currently due")
        role, evidence = "OWNER", None
        signer = state["contract"]["authority"]["owner"]["id"]
        brief = {"role": role, "candidate": state["candidate"], "scope": state["contract"]["scope"], "action": action["kind"]}
        if action["kind"] == "ui-approve":
            brief.update(allowed_actions=["ui-approve", "ui-waive"], surface=state["ui_surface"], prototype=state["prototype"], plan=state["plan"])
        else:
            phase = "early" if state["stage"] == "EARLY_CODE" else "final"
            review = current_review(state, phase)
            observations = [item["id"] for item in state["findings"].values() if item["role"] == review["role"]
                            and item["phase"] == phase and item["severity"] == "observation" and item["status"] == "open"]
            brief.update(allowed_actions=["accept-observations"], review=review["provenance"], observations=observations)
    brief.update(protocol=PROTOCOL, flight_id=state["flight_id"], signer=signer, stage=state["stage"],
                 work_revision=state["work_revision"], contract_digest=digest(state["contract"]))
    if evidence is not None:
        brief["evidence_digest"] = digest(evidence)
    return brief, evidence


def prepare(controller):
    from .next_controller import atomic_write, event, locked
    with locked(controller.lock):
        state = controller.load()
        controller.ensure_engineer(state)
        observed = controller.verify(state)
        controller.reconcile(state, observed)
        context, evidence = decision_context(controller, state, observed)
        basis = digest(context)
        admission = next((item for item in reversed(state["decision_admissions"]) if item["status"] == "open" and item["basis"] == basis), None)
        if admission is None:
            for item in state["decision_admissions"]:
                if item["status"] == "open":
                    item["status"] = "stale"
                    event(state, "decision_admission_stale", admission_id=item["id"])
            identity = str(uuid.uuid4())
            brief = {**context, "admission_id": identity}
            if evidence is not None:
                brief["evidence_file"] = artifact_path(controller.directory, identity, "evidence").name
            admission = {"id": identity, "basis": basis, "brief": brief, "status": "open"}
            state["decision_admissions"].append(admission)
            event(state, "decision_admitted", admission_id=identity, role=brief["role"], candidate=brief["candidate"], basis=basis)
            atomic_write(controller.path, state)
        identity = admission["id"]
        brief_path = artifact_path(controller.directory, identity, "brief")
        if evidence is not None:
            publish_derived(artifact_path(controller.directory, identity, "evidence"), evidence, atomic_write)
        publish_derived(brief_path, admission["brief"], atomic_write)
        return {"role": context["role"], "brief": str(brief_path), "response": str(paired_path(brief_path)), "stage": state["stage"],
                "work_revision": state["work_revision"]}


def publish_derived(path, value, writer):
    try:
        retained, _ = qualification.read_json(path)
        if retained == value:
            return
    except (ValueError, OSError):
        pass
    writer(path, value)  # A projection of the same verified immutable brief, never a receipt.


def provenance(item, body, receipt_digest):
    brief = item["brief"]
    result = {"admission_id": item["id"], "brief_digest": digest(brief), "receipt_digest": receipt_digest,
              "signer": body["signer"], "session": body["session"], "role": brief["role"]}
    if "evidence_digest" in brief:
        result["evidence_digest"] = brief["evidence_digest"]
    return result


def apply_review(controller, state, brief, decision, proof):
    from .next_controller import event
    require(isinstance(decision, dict) and set(decision) == {"verdict", "summary", "findings", "resolve", "carry"}, "Invalid independent decision fields")
    verdict = decision["verdict"]
    require(verdict in ("APPROVE", "APPROVE_WITH_OBSERVATIONS", "REVISE") and text(decision["summary"]), "Invalid independent judgment")
    role, phase = brief["role"], brief["phase"]
    relevant = {item["id"]: item for item in brief["findings"] if item["role"] == role and item["phase"] == phase}
    resolve = set(qualification.strings(decision["resolve"], "finding resolutions"))
    carry = set(qualification.strings(decision["carry"], "carried findings"))
    require(not resolve & carry and resolve | carry <= relevant.keys(), "Decision references unknown or other-role findings")
    require(all(relevant[identity]["assessment"] == "carry" for identity in carry), "Affected or unverified conclusions cannot be carried")
    findings = copy.deepcopy(state["findings"])
    candidate = state["candidate"]
    for identity, item in relevant.items():
        finding = findings[identity]
        if identity in resolve or identity in carry:
            finding.update(status="resolved", candidate=candidate, provenance=proof, runtime_scope=brief["runtime_scope"],
                           dependencies_digest=dependency_digest(controller.root, finding["paths"]))
        elif item["assessment"] != "current":
            finding["status"] = "open"
    require(isinstance(decision["findings"], list) and len(decision["findings"]) <= 100, "Invalid finding inventory")
    for item in decision["findings"]:
        require(isinstance(item, dict) and set(item) == {"id", "severity", "summary", "paths"} and
                isinstance(item["id"], str) and IDENTIFIER.fullmatch(item["id"]) and item["id"] not in findings
                and item["severity"] in ("blocking", "observation") and text(item["summary"]), "Invalid or duplicate independent finding")
        paths = finding_paths(item["paths"])
        findings[item["id"]] = {**item, "paths": paths, "role": role, "phase": phase, "status": "open", "candidate": candidate,
                                "provenance": proof, "runtime_scope": brief["runtime_scope"], "dependencies_digest": dependency_digest(controller.root, paths)}
    pending = [item for item in findings.values() if item["role"] == role and item["phase"] == phase and item["status"] == "open"]
    blockers = [item for item in pending if item["severity"] == "blocking"]
    if verdict == "REVISE":
        require(blockers, "REVISE must identify an unresolved blocking finding")
    elif verdict == "APPROVE":
        require(not pending, "APPROVE requires explicit resolution or reaffirmation of outstanding findings")
    else:
        require(not blockers and pending, "APPROVE_WITH_OBSERVATIONS requires only open observation findings")
    if phase == "final" and verdict != "REVISE":
        require(not any(item["status"] == "open" and item["phase"] != phase for item in findings.values()), "Prior-phase findings require disposition")
    changes = [{"id": key, "status": value["status"]} for key, value in findings.items()
               if value != state["findings"].get(key)]
    state["findings"] = findings
    if changes:
        event(state, "findings_assessed", candidate=candidate, admission_id=proof["admission_id"], changes=changes)
    controller.record_review(state, role, verdict, decision["summary"], provenance=proof)


def apply_owner(controller, state, brief, decision, proof):
    require(isinstance(decision, dict) and set(decision) == {"action", "reference"} and decision["action"] in brief["allowed_actions"]
            and text(decision["reference"]), "Invalid signed owner decision")
    action = decision["action"]
    controller.progress(state, action, decision["reference"], brief.get("surface"), provenance=proof)
    if action == "accept-observations":
        for identity in brief["observations"]:
            state["findings"][identity].update(status="accepted", candidate=state["candidate"], provenance=proof)


def submit(controller, response_path):
    from .next_controller import Blocked, atomic_write, event, locked
    with locked(controller.lock):
        state = controller.load()
        controller.ensure_engineer(state)
        observed = controller.verify(state)
        controller.reconcile(state, observed)
        response_path = Path(response_path).resolve(strict=True)
        require(response_path.parent == controller.directory, "Use the paired private decision response")
        item = next((entry for entry in state["decision_admissions"] if artifact_path(controller.directory, entry["id"], "response") == response_path), None)
        require(item is not None, "Response has no matching local admission")
        if item["status"] == "consumed":
            require(item["receipt_digest"] == qualification.file_digest(response_path), "Consumed decision receipt was changed")
            return controller.summary(state, observed, replayed=True)
        require(item["status"] == "open", "Decision admission is stale or rejected")
        receipt_digest = None
        try:
            response, receipt_digest = qualification.read_json(response_path)
            require(item["brief"]["candidate"] == state["candidate"] and item["brief"]["work_revision"] == state["work_revision"]
                    and item["brief"]["stage"] == state["stage"], "Decision belongs to a stale candidate or workflow stage")
            context, evidence = decision_context(controller, state, observed)
            require(digest(context) == item["basis"], "Decision belongs to stale candidate or workflow observations")
            brief = item["brief"]
            if evidence is not None:
                retained, _ = qualification.read_json(artifact_path(controller.directory, item["id"], "evidence"))
                require(digest(retained) == brief["evidence_digest"], "Detailed evidence manifest changed")
            require(isinstance(response, dict) and set(response) == {"body", "signature"}, "Invalid native decision receipt")
            body = response["body"]
            require(isinstance(body, dict) and set(body) == {"protocol", "admission_id", "flight_id", "brief_digest", "candidate", "signer", "session", "decision"}
                    and body["protocol"] == PROTOCOL and body["admission_id"] == item["id"] and body["flight_id"] == state["flight_id"]
                    and body["brief_digest"] == digest(brief) and body["candidate"] == state["candidate"] and body["signer"] == brief["signer"],
                    "Native decision identity or exact brief mismatch")
            authority = state["contract"]["authority"]
            role = brief["role"]
            require(text(body["session"], 128) and body["session"] not in {item["session"] for item in engineering_sessions(state)},
                    "Decision must originate in a separate authorized session")
            require(not any(entry["status"] == "consumed" and entry.get("session") == body["session"] and entry["brief"]["role"] != role
                            for entry in state["decision_admissions"]), "Independent roles must have distinct declared sessions")
            principal = authority["owner"] if role == "OWNER" else authority["reviewers"][role]
            verify(body, response["signature"], principal["public_key"])
            proof = provenance(item, body, receipt_digest)
            if role == "OWNER":
                apply_owner(controller, state, brief, body["decision"], proof)
            else:
                apply_review(controller, state, brief, body["decision"], proof)
        except (Blocked, ValueError, OSError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
            # Re-load so a rejected receipt can never retain partially edited in-memory findings.
            state = controller.load()
            item = next(entry for entry in state["decision_admissions"] if entry["id"] == item["id"])
            item.update(status="rejected", receipt_digest=receipt_digest, reason=str(error)[:300])
            event(state, "decision_rejected", admission_id=item["id"], reason=item["reason"])
            atomic_write(controller.path, state)
            raise ValueError(item["reason"]) from None
        item.update(status="consumed", receipt_digest=receipt_digest, session=body["session"])
        event(state, "decision_consumed", **proof)
        atomic_write(controller.path, state)
        return controller.summary(state, observed)
