"""Read and score an archived run without rewriting any original artifact."""

from hashlib import sha256
import json
from pathlib import Path
import re

from .benchmark_report import report_data, write_report, write_report_data
from .benchmark_score import candidate_id
from .transaction import no_links


def _checksum(path):
    path = no_links(Path(path))
    if not path.is_file():
        raise ValueError(f"Missing report evidence: {path}")
    return sha256(path.read_bytes()).hexdigest()


def _evidence(rows):
    if not isinstance(rows, list) or not rows:
        raise ValueError("A confirmed report annotation needs reproducible evidence")
    items = []
    for row in rows:
        location = Path(row["path"])
        if not location.is_absolute() or _checksum(location) != row["sha256"]:
            raise ValueError("Report annotation evidence does not match its retained digest")
        name = row.get("label")
        items.append({"path": str(location), "sha256": row["sha256"], "label": name})
    return items


def _case_witness(defect, item, original):
    witness = defect.get("witness") or {}
    path = next((Path(row["path"]) for row in item["evidence"] if row["path"] == witness.get("path")), None)
    if path is None:
        raise ValueError("A confirmed case needs a content-addressed candidate witness")
    result = json.loads(no_links(path).read_text())
    if item["kind"] == "later_confirmed_diagnostic":
        if (not all(item[key] == result.get(key) for key in ("id", "candidate", "requirement"))
                or result.get("reproduced") is not True):
            raise ValueError("The later diagnostic witness does not bind the confirmed candidate and requirement")
        return {"path": str(path), "case_id": item["id"]}
    grade = original.get("grading_record") or {}
    receipt_name = grade.get("receipt")
    if not receipt_name:
        raise ValueError("A confirmed frozen case requires the original grading receipt")
    receipt = Path(receipt_name)
    digest = grade.get("receipt_sha256")
    if (not receipt.is_absolute() or not any(row["path"] == receipt_name and row["sha256"] == digest
                                            for row in item["evidence"])
            or _checksum(receipt) != digest or receipt.parents[2] / "reports" not in path.parents):
        raise ValueError("The case result is outside the original grading receipt's report directory")
    grading = json.loads(no_links(receipt).read_text())
    case_id = witness.get("case_id")
    if (grading.get("candidate") != item["candidate"] or grading.get("exit_code") != 1
            or not isinstance(case_id, str) or not any(
                row.get("name", row.get("id")) == case_id and row.get("passed") is False
                for row in result.get("cases", []))):
        raise ValueError("The original grader did not confirm this case on the candidate")
    return {"path": str(path), "case_id": case_id}


def annotation_data(path, state):
    if path is None:
        return {}
    data = json.loads(no_links(Path(path).absolute()).read_text())
    if data.get("schema") != "flightcheck.benchmark-annotations/1" or data.get("plan_sha256") != state["plan_sha256"]:
        raise ValueError("Report annotations require the exact original plan digest")
    attempts = {row["id"]: row for row in state["attempts"]}
    result = {}
    for name, row in data["attempts"].items():
        if name not in attempts:
            raise ValueError("Report annotation has no original attempt")
        original = attempts[name]
        by_id = {}
        for defect in row.get("confirmed_defects", []):
            identity = defect["id"]
            if (not isinstance(identity, str) or not re.fullmatch(r"[a-z0-9][a-z0-9.:-]*", identity)
                    or not candidate_id(defect["candidate"]) or defect["candidate"] != original.get("final_candidate")
                    or not isinstance(defect["requirement"], str) or not defect["requirement"].strip()
                    or defect["kind"] not in ("frozen_case", "later_confirmed_diagnostic")
                    or defect["kind"] == "frozen_case" and original.get("independent_grade") != "Fail"):
                raise ValueError("A confirmed defect needs a stable ID, requirement, and exact candidate")
            item = {key: defect[key] for key in ("id", "kind", "candidate", "requirement")}
            item["evidence"] = _evidence(defect["evidence"])
            item["witness"] = _case_witness(defect, item, original)
            if by_id.setdefault(identity, item) != item:
                raise ValueError("Repeated confirmed IDs must refer to the same evidence")
        links = []
        for link in row.get("audit_links", []):
            if (link["case_id"] not in by_id or type(link["index"]) is not int or link["index"] < 0
                    or not candidate_id(link["text_sha256"])):
                raise ValueError("Audit links require a confirmed case and a bound observation digest")
            links.append({key: link[key] for key in ("case_id", "index", "text_sha256")})
        diagnostics = []
        for diagnostic in row.get("runner_diagnostics", []):
            if not diagnostic.get("id") or not diagnostic.get("description"):
                raise ValueError("A runner diagnosis needs an identity and description")
            diagnostics.append({"id": diagnostic["id"], "description": diagnostic["description"],
                                "evidence": _evidence(diagnostic["evidence"])})
        result[name] = {"confirmed_defects": list(by_id.values()), "audit_links": links,
                        "runner_diagnostics": diagnostics}
    return result


def original_run(run, plan, *, state_digest, annotations=None):
    saved = {name: _checksum(run / name) for name in (
        "plan.json", "state.json", "benchmark-report.json", "benchmark-report.html")
        if (run / name).is_file()}
    if saved.get("state.json") != state_digest:
        raise ValueError("Benchmark state changed while preparing the report. Retry with the current state.")
    record = {"path": str(run), "plan_sha256": plan["sha256"], "artifacts_sha256": saved}
    verification = run / "qualification-verification.json"
    if verification.is_file():
        content = json.loads(no_links(verification).read_text())
        if (content["plan_sha256"] != plan["sha256"]
                or any(saved.get(name) != digest for name, digest in content["sha256"].items())):
            raise ValueError("Original report artifacts do not match qualification verification")
        saved[verification.name] = _checksum(verification)
        record["qualification"] = content["qualification"]
    if annotations is not None:
        record["annotations_sha256"] = _checksum(annotations)
    return record


def write_derivative(plan, state, run, output, source, *, state_digest, annotations=None, regrade=False):
    if output == run or output in run.parents or run in output.parents:
        raise ValueError("Use a separate output directory for a versioned report")
    provenance = original_run(run, plan, state_digest=state_digest, annotations=annotations)
    facts = annotation_data(annotations, state)
    from .benchmark_submission_evidence import collect_public_evidence, collect_submission_evidence

    if regrade:
        if state["status"] not in ("finished", "stopped"):
            raise ValueError("Regrade retained submissions after the block closes")
        comparisons = collect_submission_evidence(plan, state, run, output / "submission-evidence", source)
    else:
        comparisons = collect_public_evidence(plan, state, run)
    if provenance != original_run(run, plan, state_digest=state_digest, annotations=annotations):
        raise ValueError("Original report evidence changed while scoring the derivative")
    recorded = _archive_role_records(plan, state, run)
    return write_report(plan, recorded, output, provenance=provenance,
                        annotations=facts, submission_evidence=comparisons)


def _original_provider_response(record, folder):
    receipt = record.get("receipt")
    if not receipt or Path(receipt).parent != folder:
        return None
    try:
        content = no_links(Path(receipt)).read_bytes()
        return json.loads(content) if sha256(content).hexdigest() == record.get("sha256") else None
    except (OSError, ValueError):
        return None


def _legacy_quota_usage(attempt, folder, phase):
    """Recover an observed counter from a verified historical Claude rejection."""
    from .benchmark_clients import ClientError, _claude_frames, _claude_native_events, _usage

    failure = next((item for item in attempt.get("provider_failures", []) if item.get("role") == phase), None)
    if failure is None:
        return None
    receipt = _original_provider_response(failure, folder)
    if not receipt or any(receipt.get(key) != failure.get(key) for key in ("role", "operation", "reason")):
        return None
    response = receipt.get("native_response") or {}
    try:
        events = _claude_native_events(response.get("stdout"), phase)
        _, settings, session, counters, quota = _claude_frames(events, phase)
    except ClientError:
        return None
    if quota is None or not session:
        return None
    usage = _usage("claude", counters)
    if usage["tokens"] is None:
        return None
    usage["source"] = "Verified native Claude quota rejection receipt"
    identity = {"provider": "claude", "model": settings.get("model"), "effort": settings.get("effort")}
    return identity, usage


def _archive_role_records(plan, state, run):
    harnesses = {item["id"]: item for item in plan["harnesses"]}
    slots = {item["id"]: item for item in plan["schedule"]}
    attempts = []
    for attempt in state["attempts"]:
        harness = harnesses[slots[attempt["id"]]["harness"]]
        if harness.get("roles"):
            attempts.append(attempt)
            continue
        roles, usage = {}, dict(attempt.get("usage") or {})
        folder = run / attempt["id"]
        for record in attempt.get("provider_receipts", []):
            receipt = _original_provider_response(record, folder)
            if receipt:
                effective = receipt.get("effective") or {}
                provider = effective.get("provider")
                if provider not in {"codex", "claude"}:
                    provider = harness["provider"]
                roles[record["phase"]] = {"provider": provider, "model": effective.get("model"),
                                          "effort": effective.get("effort")}
        if harness["provider"] == "claude" and (usage.get("worker") or {}).get("tokens") is None:
            recovered = _legacy_quota_usage(attempt, folder, "worker")
            if recovered:
                roles["worker"], usage["worker"] = recovered
        attempts.append({**attempt, "recorded_roles": roles, "usage": usage})
    return {**state, "attempts": attempts}


HISTORICAL_FEATURES = {"django": "django-composite-query", "ripgrep": "ripgrep-line-buffering",
                       "fmt": "fmt-wrapped-value", "jsoup": "jsoup-replaced-child"}


def _archived_bytes(path, expected):
    content = no_links(path).read_bytes()
    if sha256(content).hexdigest() != expected:
        raise ValueError(f"Historical benchmark evidence checksum mismatch: {path.name}")
    return content


def _read_rollout(content):
    session, tokens = None, None
    for line in content.splitlines():
        try:
            event = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        payload = event.get("payload") or {}
        if event.get("type") == "session_meta":
            session = payload.get("id")
        elif payload.get("type") == "token_count":
            count = (((payload.get("info") or {}).get("total_token_usage") or {}).get("total_tokens"))
            if type(count) is int and count >= 0:
                tokens = count
    return session, tokens


def _historical_usage(run, entries, count):
    by_role = {"worker": {}, "reviewer": {}}
    by_session = {}
    invocations = set()
    for path, evidence in entries.items():
        if len(path.parts) != 5 or path.parts[2] != "native-rollouts" or path.suffix != ".jsonl":
            continue
        role = "worker" if path.parts[3].startswith("worker-") else "reviewer"
        invocations.add(path.parent)
        session, tokens = _read_rollout(_archived_bytes(run / path, evidence["sha256"]))
        if not session:
            continue
        earlier = by_session.setdefault(session, role)
        if earlier != role:
            raise ValueError("Historical native session is bound to multiple roles")
        if tokens is not None:
            known = by_role[role].get(session, 0)
            by_role[role][session] = max(known, tokens)
    return {role: {"tokens": sum(sessions.values()), "source": "Cumulative native Codex rollout per session",
                   "partial": len(invocations) < count or any(
                       owner == role and name not in sessions for name, owner in by_session.items())}
            for role, sessions in by_role.items() if sessions}


def _historical_attempt(run, record, diagnostic, entries):
    identifier = record["id"]
    folder = run / "runs" / identifier
    raw = json.loads(_archived_bytes(folder / "result.json", record["result_sha256"]))
    review_rows = []
    for path, evidence in entries.items():
        if len(path.parts) == 4 and path.parts[2] == "reviews" and path.suffix == ".json":
            review = json.loads(_archived_bytes(run / path, evidence["sha256"]))
            review_rows.append({"decision": review.get("verdict"), "candidate": review.get("candidate"),
                                "findings": review.get("findings", []), "receipt": str(run / path)})
    checks = []
    for check in raw.get("native_gate_history", []):
        receipt = Path(check["receipt"])
        if folder not in receipt.parents:
            continue
        relative = receipt.relative_to(run)
        evidence = entries.get(relative)
        if evidence:
            _archived_bytes(receipt, evidence["sha256"])
            checks.append({"name": check["id"], "status": check.get("status"),
                           "exit_code": check.get("exit_code"), "receipt": str(receipt)})
    grade = {True: "Pass", False: "Fail", None: None}[record["hidden_passed"]]
    verdict, candidate = record["final_skeptical_verdict"], record["final_candidate"]
    roles = {}
    configurations = record["observed_configurations"]
    if len(configurations) == 1:
        model, effort = configurations[0]
        roles["worker"] = {"provider": "codex", "model": model, "effort": effort}
        if review_rows:
            roles["reviewer"] = dict(roles["worker"])
    follow_up = []
    if diagnostic and (diagnostic["candidate"] == candidate
                       or diagnostic["candidate"] is None and diagnostic["status"] == "unavailable"):
        outcome = {True: "Pass", False: "Fail", None: "Unavailable"}[diagnostic["passed"]]
        follow_up.append({"outcome": outcome, "reason": diagnostic["reason"], "candidate": candidate,
                          "failed_cases": diagnostic["failed_cases"] or [], "evidence_sha256": diagnostic["report_sha256"]})
    return {
        "id": identifier, "status": record["status"], "reason": record["reason"], "started": True,
        "wall_minutes": record["elapsed_seconds"] / 60, "quota_wait_minutes": 0,
        "independent_grade": grade, "candidate_iterations": None, "final_candidate": candidate,
        "historical_reviewer_verdict": verdict, "final_verdict": verdict,
        "approved_candidate": candidate if verdict == "APPROVE" else None,
        "reached_endpoint": record["endpoint_reached"], "interrupted": record["interrupted"],
        "worker_iterations": record["iterations"], "repair_cycles": record["repair_iterations"],
        "worker_iterations_basis": "Historical worker invocations", "reviewer_returns": record["review_returns"],
        "recorded_roles": roles, "usage": _historical_usage(run, entries, raw["sessions"]),
        "follow_up_tests": follow_up, "recorded_public_checks": checks, "recorded_reviews": review_rows,
    }


def write_historical_report(run, results_path, output):
    if output == run or output in run.parents or run in output.parents:
        raise ValueError("Use a separate output directory for a versioned historical report")
    results_path = no_links(results_path.expanduser().absolute())
    if results_path in {output / "benchmark-report.json", output / "benchmark-report.html"}:
        raise ValueError("Use a separate output directory for the historical source results")
    encoded = results_path.read_bytes()
    source = json.loads(encoded)
    if source.get("schema") != "flightcheck.paired-benchmark-results/1":
        raise ValueError("Expected retained paired benchmark results")
    inventory = json.loads(_archived_bytes(run / "cohort-evidence-inventory.json", source["evidence_inventory_sha256"]))
    manifest = json.loads(_archived_bytes(run / "manifest.json", source["manifest_sha256"]))
    history = {record["id"]: record for record in source["attempts"]}
    by_attempt = {name: {} for name in history}
    for row in inventory:
        path = Path(row["path"])
        if len(path.parts) > 2 and path.parts[0] == "runs" and path.parts[1] in history and ".." not in path.parts:
            by_attempt[path.parts[1]][path] = row
    diagnostics = {row["id"]: row for row in source["additional_diagnostics"]["observations"]
                   if row["kind"] == "measured-candidate"}
    attempts = [_historical_attempt(run, row, diagnostics.get(name), by_attempt[name]) for name, row in history.items()]
    fixtures = [{**target, "revision": target["commit"]} for target in source["source_pins"]["targets"]]
    harnesses = [{"id": f'codex-{mode}', "provider": "codex", "workflow": mode,
                  "model": source["requested_model"], "effort": source["requested_effort"]}
                 for mode in ("flightcheck", "ordinary")]
    schedule = [{"id": name, "harness": f'codex-{row["arm"]}', "fixture": HISTORICAL_FEATURES[row["target"]],
                 "repetition": row["repetition"]} for name, row in history.items()]
    plan = {"fixtures": fixtures, "harnesses": harnesses, "schedule": schedule,
            "sha256": source["manifest_sha256"], "workflow_revision": source["workflow_commit"],
            "runner_revision": manifest.get("protocol_sha256"), "limits": {}, "report_label": "Four features (Codex only)",
            "billing": None}
    start = min(row["started_at"] for row in history.values())
    finish = max(row["finished_at"] for row in history.values())
    state = {"attempts": attempts, "status": "finished", "campaign_started_at": start,
             "accounting": {"campaign_wall_minutes": (finish - start) / 60}}
    origin = {"path": str(run), "results_path": str(results_path), "plan_sha256": plan["sha256"],
              "artifacts_sha256": {results_path.name: sha256(encoded).hexdigest(),
                                   "manifest.json": plan["sha256"], "cohort-evidence-inventory.json": source["evidence_inventory_sha256"]}}
    data = report_data(plan, state, provenance=origin)
    return write_report_data(data, output)
