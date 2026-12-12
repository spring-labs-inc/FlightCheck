"""Calculate benchmark quality metrics from candidate-bound evidence."""

from collections import Counter
import re


SCORING_RULE = "flightcheck.benchmark-scoring/3"
GRADES = ("Pass", "Fail")


def candidate_id(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def grade(value):
    return value if value in GRADES else None


def scored_attempt(raw, workflow, comparison, annotations):
    final_grade = grade(raw.get("independent_grade"))
    candidate = raw.get("final_candidate")
    applicable = workflow == "FlightCheck"
    approved = (applicable and raw.get("final_verdict") == "APPROVE" and candidate_id(candidate)
                and raw.get("approved_candidate") == candidate)
    defects = {}
    for item in annotations.get("confirmed_defects", []):
        if item["candidate"] == candidate:
            defects.setdefault(item["id"], item)
    first = comparison.get("first") or {"status": "unavailable", "reason": "No retained first-submission grade"}
    final = comparison.get("final") or {"status": "unavailable", "reason": "No post-close final-submission grade"}
    public_first = comparison.get("public_first") or {"status": "unavailable"}
    public_final = comparison.get("public_final") or {"status": "unavailable"}
    before = grade(first.get("grade"))
    after = grade(final.get("grade"))
    outcomes = {("Fail", "Pass"): "failure_repaired", ("Pass", "Fail"): "regression_introduced",
                ("Fail", "Fail"): "failure_persisted", ("Pass", "Pass"): "pass_maintained"}
    transition = outcomes.get((before, after), "unavailable")
    return {
        "candidate_correctness": {"grade": final_grade, "failed_submission": final_grade == "Fail"},
        "review_effectiveness": {"applicable": applicable, "approved": approved if applicable else None,
                                 "failed_after_approval": approved and final_grade == "Fail" if applicable else None},
        "confirmed_defects": list(defects.values()),
        "submission_comparison": {
            "first": first, "final": final, "transition": transition,
            "public_repair_review": comparison.get("public_repair_review"),
            "verified_public_repairs": comparison.get("verified_public_repairs", []),
            "public_first": public_first, "public_final": public_final,
            "public_check_diagnostics": comparison.get("public_check_diagnostics", []),
            "public_repairs": comparison.get("public_repairs", []),
            "public_checks_repaired": bool(comparison.get("public_repairs")) or (
                public_first["status"] == "failed" and public_final["status"] == "passed"),
            "regrade_differs_from_frozen": after != final_grade if after and final_grade else None,
        },
    }


def score_totals(rows, scheduled, *, review_applicable=True):
    grades = Counter(row["independent_grade"] for row in rows)
    passing, failing = grades["Pass"], grades["Fail"]
    graded = passing + failing
    started = sum(row["started"] for row in rows)
    approved = sum(row["review_effectiveness"]["approved"] is True for row in rows)
    failures_after_approval = sum(row["review_effectiveness"]["failed_after_approval"] is True for row in rows)
    transitions = Counter(row["submission_comparison"]["transition"] for row in rows if row["started"])
    return {
        "scheduled": scheduled,
        "started": started,
        "completed": sum(row["status"] == "completed" for row in rows),
        "graded": graded,
        "grading_passes": passing,
        "grading_failures": failing,
        "ungraded": sum(row["started"] and row["independent_grade"] is None for row in rows),
        "pass_rate": passing / graded if graded else None,
        "review_effectiveness": {"applicable": review_applicable,
                                 "approved": approved if review_applicable else None,
                                 "failed_after_approval": failures_after_approval if review_applicable else None},
        "confirmed_defects": sum(len(row["confirmed_defects"]) for row in rows),
        "post_flight_reviews": sum(row["post_flight_review"]["status"] == "Reviewed" for row in rows),
        "audit_observations": sum(row["post_flight_review"]["observation_count"] for row in rows),
        "unavailable_audits": sum(row["started"] and row["post_flight_review"]["status"] != "Reviewed" for row in rows),
        "failures_repaired": transitions["failure_repaired"],
        "regressions_introduced": transitions["regression_introduced"],
        "first_submission_grade_unavailable": sum(
            row["started"] and grade(row["submission_comparison"]["first"].get("grade")) is None for row in rows),
        "public_checks_repaired": sum(row["submission_comparison"]["public_checks_repaired"] for row in rows),
    }


def fixture_grade_summaries(fixtures, attempts):
    results = []
    for fixture in fixtures.values():
        fixture_id = fixture["id"]
        label = fixture.get("label") or ("fmt" if fixture_id == "fmt-wrapped-value" else fixture_id)
        rows = [attempt for attempt in attempts if attempt["fixture"] == fixture_id]
        passing = sum(row["independent_grade"] == "Pass" for row in rows)
        failed = sum(row["independent_grade"] == "Fail" for row in rows)
        ungraded = sum(row["started"] and row["independent_grade"] is None for row in rows)
        graded = passing + failed
        line = f"{failed} of {graded} graded {label} submissions failed the frozen grader" if graded else f"No {label} submissions were graded"
        unit, verb = ("attempt", "was") if ungraded == 1 else ("attempts", "were")
        results.append({"fixture": fixture_id, "graded": graded, "failed_submissions": failed,
                        "passing_submissions": passing, "ungraded": ungraded,
                        "statement": f"{line}; {ungraded} {unit} {verb} ungraded."})
    return results


def flightcheck_interventions(pairs, attempts):
    outcomes = {"failed": "repaired in FlightCheck; persisted in Ordinary",
                "passed": "repaired in FlightCheck; passed in Ordinary",
                "unknown": "repaired in FlightCheck; Ordinary outcome unknown"}
    result = []
    for pair in pairs:
        arms = pair["arms"]
        flightcheck = arms.get("FlightCheck")
        if flightcheck is None:
            continue
        row = attempts[flightcheck["attempt_id"]]
        ordinary = arms.get("Ordinary")
        ordinary_row = attempts[ordinary["attempt_id"]] if ordinary else None
        ordinary_checks = {}
        if ordinary_row and ordinary_row["final_submission"]:
            ordinary_checks = {item["check"]: item for item in
                               ordinary_row["submission_comparison"]["public_final"].get("checks", [])
                               if item.get("receipt")}
        for repair in row["submission_comparison"]["verified_public_repairs"]:
            record = ordinary_checks.get(repair["check"])
            check = record if record and record["exit_code"] is not None else None
            outcome = "unknown" if check is None else ("failed" if check["exit_code"] else "passed")
            reason = None
            if check is None:
                if ordinary_row is None:
                    reason = "No matched Ordinary attempt has a recorded result."
                elif not ordinary_row["final_submission"]:
                    reason = "The matched Ordinary arm submitted no candidate."
                else:
                    reason = (record or {}).get("reason") or "The final Ordinary candidate has no verified outcome for this check."
            ordinary_result = {"attempt_id": ordinary_row["id"] if ordinary_row else None,
                               "outcome": outcome, "check": check, "reason": reason}
            if check is None and record and record.get("diagnostic_log"):
                ordinary_result["unavailable_check"] = record
            result.append({**repair, "provider": pair["provider"], "fixture": pair["fixture"],
                           "fixture_label": pair["fixture_label"], "repetition": pair["repetition"],
                           "flightcheck_attempt_id": row["id"], "comparison": outcomes[outcome],
                           "ordinary": ordinary_result,
                           "failed_after_approval": row["review_effectiveness"]["failed_after_approval"],
                           "confirmed_defects": row["confirmed_defects"]})
    return {"verified_interventions": len(result), "interventions": result}
