"""Write an owner-only benchmark report from the frozen plan and runner records."""
from collections import Counter, defaultdict

from .benchmark_score import SCORING_RULE, fixture_grade_summaries, flightcheck_interventions, score_totals, scored_attempt
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import fcntl
from hashlib import sha256
from html import escape
import json
import math
import os
from pathlib import Path
import tempfile

from .benchmark_quota import reset_epoch


WORKFLOWS = {"flightcheck": "FlightCheck", "ordinary": "Ordinary"}
PROVIDERS = {"codex": "Codex", "claude": "Claude"}
MEASURED_ROLES = ("worker", "reviewer")
USAGE_CATEGORIES = {
    "input": ("input_tokens", "Uncached input"),
    "cache_read": ("cached_input_tokens", "Cache read"),
    "cache_write": ("cache_write_tokens", "Cache write"),
    "output": ("output_tokens", "Output"),
}


HARNESS_ORDER = (
    ("Codex", "FlightCheck", "Codex FlightCheck"),
    ("Codex", "Ordinary", "Ordinary Codex"),
    ("Claude", "FlightCheck", "Claude FlightCheck"),
    ("Claude", "Ordinary", "Claude Ordinary"),
)
FEATURES = {
    "django-composite-query": "Django · Composite-key queries",
    "ripgrep-line-buffering": "ripgrep · Line-buffered search",
    "fmt-wrapped-value": "fmt · Wrapped formatting arguments",
    "jsoup-replaced-child": "jsoup · Replacing child nodes",
    "snippet-blank-edges": "Snippet · Trim blank edges",
}
REPORT_SCHEMA = "flightcheck.benchmark-report/v3"


def role_identity(identity):
    return {key: identity.get(key) for key in ("provider", "model", "effort")}


def planned_roles(harness):
    return {role: role_identity(identity) if identity else None
            for role, identity in (harness.get("roles") or {}).items()}


def recorded_roles(raw):
    roles = {role: role_identity(identity) for role, identity in (raw.get("recorded_roles") or {}).items()}
    for receipt in raw.get("provider_receipts", []):
        role = receipt.get("phase")
        if role in {"worker", "reviewer", "audit"} and receipt.get("provider"):
            roles[role] = role_identity(receipt)
    return roles


def worker_iterations(raw):
    recorded = number(raw.get("worker_iterations"))
    if recorded is not None:
        return {"count": recorded, "basis": raw.get("worker_iterations_basis", "Recorded worker invocations")}
    initial, repairs = number(raw.get("initial_submissions")), number(raw.get("resubmissions"))
    submissions = initial + repairs if initial is not None and repairs is not None else number(raw.get("candidate_iterations"))
    return {"count": submissions, "basis": "Accepted worker submissions"}


def number(value):
    return value if type(value) in (int, float) and math.isfinite(value) and value >= 0 else None


def total(values):
    observed = [value for value in values if value is not None]
    return sum(observed) if observed else None


def token_observation(value):
    if not isinstance(value, dict):
        value = {}
    tokens = value.get("tokens")
    tokens = tokens if type(tokens) is int and tokens >= 0 else None
    return {
        "tokens": tokens,
        "source": value.get("source") if tokens is not None else None,
        "unknown_reason": value.get("unknown_reason") or "Counter unavailable" if tokens is None else None,
        "partial": tokens is not None and value.get("partial") is True,
    }


def role_observation(value, *, applicable):
    record = token_observation(value if applicable else None)
    record["status"] = ("observed" if record["tokens"] is not None else "unknown") if applicable else "not_applicable"
    if not applicable:
        record["unknown_reason"] = None
    return record


def token_categories(observations):
    categories = {}
    for bucket, (key, _) in USAGE_CATEGORIES.items():
        known = [row[key] for row in observations if type(row.get(key)) is int and row[key] >= 0]
        categories[bucket] = {"tokens": sum(known) if known else None, "partial": 0 < len(known) < len(observations)}
    return categories


def minutes(seconds):
    value = number(seconds)
    return value / 60 if value is not None else None


def active_time(wall, quota):
    wall = number(wall)
    return max(0, wall - quota) if wall is not None and quota is not None else None


def normalize_attempt(raw, slot, fixtures, harnesses, comparison, annotations):
    harness = harnesses[slot["harness"]]
    fixture = fixtures[slot["fixture"]]
    post = raw.get("post_flight_review") or {}
    reviews = raw.get("review_history") or []
    quota_wait = number(raw.get("quota_wait_minutes"))
    # The runner adds resumed audit pauses to both counters. Records without
    # an audit counter retain their previously recorded measured wait.
    audit_quota_wait = number(raw.get("audit_quota_wait_minutes", 0 if quota_wait is not None else None))
    measured_quota_wait = None
    if quota_wait is not None and audit_quota_wait is not None:
        measured_quota_wait = number(quota_wait - audit_quota_wait)
    workflow = WORKFLOWS[harness["workflow"].lower()]
    roles = recorded_roles(raw)
    reviewer_applicable = workflow == "FlightCheck"
    historical_reviewer = not reviewer_applicable and "reviewer" in roles
    score = scored_attempt(raw, workflow, comparison, annotations)
    findings = post.get("findings") or []
    audit_receipt = next((entry for entry in reversed(raw.get("provider_receipts", []))
                          if entry.get("phase") == "audit"), None)
    audit_source = {"kind": "Independent post-flight audit"}
    if post.get("status") == "Reviewed" and audit_receipt:
        audit_source.update(receipt=Path(audit_receipt["receipt"]).name, sha256=audit_receipt["sha256"],
                            candidate=audit_receipt.get("candidate"))
    confirmed_ids = {row["id"] for row in score["confirmed_defects"]}
    links_by_digest = defaultdict(set)
    for link in annotations.get("audit_links", []):
        if link["case_id"] in confirmed_ids:
            links_by_digest[link["text_sha256"]].add(link["case_id"])
    case_links = [{"index": index, "case_id": case_id}
                  for index, text in enumerate(findings) if isinstance(text, str)
                  for case_id in sorted(links_by_digest.get(sha256(text.encode()).hexdigest(), ()))]
    usage = raw.get("usage") or {}
    native_usage = raw.get("provider_usage") or {}
    categories = {role: token_categories(native_usage.get(role, [])) for role in (*MEASURED_ROLES, "audit")}
    if not reviewer_applicable:
        categories.pop("reviewer")
    billable = {role: {bucket: entry["tokens"] for bucket, entry in values.items()}
                for role, values in categories.items()
                if all(entry["tokens"] is not None and not entry["partial"] for entry in values.values())}
    status = raw.get("status") or "pending"
    measurement = raw.get("measurement_stop")
    return {
        "id": slot["id"],
        "fixture": fixture["id"],
        "fixture_label": fixture.get("label") or fixture["id"],
        "feature_label": fixture.get("label") or FEATURES.get(fixture["id"], fixture["id"]),
        "roles": {"planned": planned_roles(harness), "recorded": roles},
        "iterations": worker_iterations(raw),
        "follow_up_tests": raw.get("follow_up_tests") or [],
        "recorded_public_checks": raw.get("recorded_public_checks") or [
            {"name": f"Required public check {index}", "status": check.get("status"),
             "exit_code": check.get("exit_code")} for index, check in enumerate(raw.get("checks") or [], start=1)],

        "recorded_reviews": raw.get("recorded_reviews") or [],
        "harness": slot["harness"],
        "provider": PROVIDERS[harness["provider"].lower()],
        "workflow": workflow,
        "repetition": slot["repetition"],
        "started": raw.get("started", bool(raw.get("attempt_started_at")) or raw.get("wall_minutes") is not None),
        "wall_minutes": number(raw.get("wall_minutes")),
        "active_minutes": active_time(raw.get("wall_minutes"), measured_quota_wait),
        "endpoint_minutes": active_time(raw.get("endpoint_minutes", raw.get("wall_minutes")), measured_quota_wait)
        if raw.get("reached_endpoint") is True else None,
        "first_submission_minutes": number(raw.get("first_submission_minutes")),
        "quota_wait_minutes": quota_wait,
        "quota_resets_at": reset_epoch(raw.get("quota_resets_at")),
        "measured_quota_wait_minutes": measured_quota_wait,
        "audit_quota_wait_minutes": audit_quota_wait,
        "initial_submissions": raw.get("initial_submissions"),
        "resubmissions": raw.get("resubmissions"),
        "candidate_iterations": raw.get("candidate_iterations"),
        "repair_cycles": raw.get("repair_cycles"),
        "reviewer_returns": raw.get("reviewer_returns"),
        "review_history": reviews,
        "final_verdict": raw.get("final_verdict") if workflow == "FlightCheck"
        else raw.get("historical_reviewer_verdict"),
        "workflow_approved": score["review_effectiveness"]["approved"],
        "independent_grade": score["candidate_correctness"]["grade"],
        "final_submission": bool(raw.get("candidate_iterations") or score["candidate_correctness"]["grade"]),
        **score,
        "later_diagnostic_notes": raw.get("later_diagnostics") or [],
        "runner_diagnostics": annotations.get("runner_diagnostics", []),
        "post_flight_review": {
            "status": post.get("status") or "Unavailable",
            "findings": findings,
            "source": audit_source if post.get("status") == "Reviewed" else None,
            "observation_count": len(findings),
            "case_links": case_links,
            "minutes": number(post.get("minutes")),
            "usage_tokens": token_observation({"tokens": post.get("usage_tokens")})["tokens"],
            "usage_source": post.get("usage_source"),
            "usage_partial": post.get("usage_partial") is True,
            "unavailable_reason": None if post.get("status") == "Reviewed"
            else post.get("unavailable_reason") or "No review recorded",
        },
        "reached_endpoint": raw.get("reached_endpoint") is True,
        "outcome": raw.get("outcome") or status.capitalize(),
        "interrupted": raw.get("interrupted") is True or status == "interrupted",
        "status": status,
        "stopped_operation": raw.get("stopped_operation"),
        "reason": raw.get("reason"),
        "operation_error": raw.get("operation_error"),
        "provider_failures": [
            {**{key: failure.get(key) for key in ("role", "operation", "reason", "sha256")},
             "receipt": Path(failure["receipt"]).name if failure.get("receipt") else None}
            for failure in raw.get("provider_failures") or []
        ],
        "rejected_submissions": raw.get("rejected_submissions") or [],
        "recorded_phase": raw.get("phase"),
        "measurement_stop": {key: measurement.get(key) for key in ("operation", "reason")} if measurement else None,
        "usage": {**{role: role_observation(usage.get(role), applicable=role != "reviewer" or reviewer_applicable)
                     for role in (*MEASURED_ROLES, "controller")},
                  **({"historical_reviewer": role_observation(usage.get("reviewer"), applicable=True)}
                     if historical_reviewer else {})},
        "quota_observation": raw.get("quota_observation"),
        "native_usage_categories": categories,
        "token_categories": billable,
    }


def report_data(plan, state, *, submission_evidence=None, annotations=None, provenance=None):
    comparisons, annotations = submission_evidence or {}, annotations or {}
    fixtures = {fixture["id"]: fixture for fixture in plan["fixtures"]}
    harnesses = {harness["id"]: harness for harness in plan["harnesses"]}
    slots = {slot["id"]: slot for slot in plan["schedule"]}
    attempts = state.get("attempts", [])
    records = {attempt["id"]: normalize_attempt(attempt, slots[attempt["id"]], fixtures, harnesses,
                                                comparisons.get(attempt["id"], {}), annotations.get(attempt["id"], {}))
               for attempt in attempts}
    if len(records) != len(attempts):
        raise ValueError("Benchmark report requires unique attempt records")
    provider_configs = defaultdict(dict)
    for harness in plan["harnesses"]:
        provider = PROVIDERS[harness["provider"].lower()]
        workflow = WORKFLOWS[harness["workflow"].lower()]
        provider_configs[provider][workflow] = {
            "model": harness["model"], "effort": harness["effort"], "roles": planned_roles(harness),
        }
    configuration = {
        "sources": {fixture.get("label") or fixture["id"]: fixture["revision"] for fixture in fixtures.values()},
        "profile": plan.get("profile"),
        "flightcheck_revision": plan["workflow_revision"],
        "runner_revision": plan["runner_revision"],
        "harnesses": dict(provider_configs),
        "attempt_limit": len(slots),
        "attempt_nonquota_limit_minutes": minutes(plan["limits"].get("attempt_seconds")),
        "campaign_stop_after_minutes": minutes(plan["limits"].get("campaign_seconds")),
        "billing": plan["billing"],
        "agent_dispatch": plan.get("agent_dispatch", {}),
        "api_price_basis": plan.get("api_price_basis"),
    }
    pairs = summarize_pairs(plan["schedule"], fixtures, harnesses, records)
    accounting = state.get("accounting") or {}
    counts = Counter(attempt["status"] for attempt in records.values())
    pause = state.get("pause")
    return {
        "schema": REPORT_SCHEMA,
        "run_label": plan.get("report_label") or report_title(plan, fixtures.values()),
        "campaign_started_at": number(state.get("campaign_started_at")),
        "scoring_rule": SCORING_RULE,
        "original_run": provenance,
        "synthetic": plan.get("mode") == "synthetic",
        "plan_sha256": plan["sha256"],
        "provider_calls": state.get("provider_calls"),
        "configuration": configuration,
        "schedule": plan["schedule"],
        "status": state.get("status"),
        "blocker": state.get("blocker"),
        "blocker_operation": state.get("blocker_operation"),
        "pause": {**pause, "reset_at": reset_epoch(pause.get("reset_at"))} if pause else None,
        "next_matched_block": state.get("next_matched_block"),
        "attempts": list(records.values()),
        "summary": {
            "counts": {
                **score_totals(list(records.values()), len(slots), review_applicable=any(
                    harness["workflow"] == "flightcheck" for harness in harnesses.values())),
                "reached_endpoint": sum(attempt["reached_endpoint"] for attempt in records.values()),
                "incomplete": counts["incomplete"],
                "blocked": counts["blocked"],
                "interrupted": sum(attempt["interrupted"] for attempt in records.values()),
                "endpoint_timing_pairs": sum(pair["both_reached_endpoint"] for pair in pairs),
            },
            "timing": {
                **{key: number(accounting.get(key)) for key in (
                    "setup_minutes", "calibration_minutes", "other_controller_minutes", "campaign_wall_minutes")},
                "attempt_wall_minutes": total(attempt["wall_minutes"] for attempt in records.values()),
                "attempt_active_minutes": total(attempt["active_minutes"] for attempt in records.values()),
                "post_flight_review_minutes": total(attempt["post_flight_review"]["minutes"] for attempt in records.values()),
                "quota_wait_minutes": total(attempt["quota_wait_minutes"] for attempt in records.values()),
                "quota_wait_minutes_included_in_wall": total(attempt["measured_quota_wait_minutes"] for attempt in records.values()),
                "audit_quota_wait_minutes": total(attempt["audit_quota_wait_minutes"] for attempt in records.values()),
            },
            "fixture_grades": fixture_grade_summaries(fixtures, records.values()),
            "what_flightcheck_caught": flightcheck_interventions(pairs, records),
            "pairs": pairs,
            "harnesses": harness_summaries(plan["schedule"], fixtures, harnesses, records),
            "provider_totals": {
                provider: {
                    mode: arm_total([row for row in records.values() if row["provider"] == provider and row["workflow"] == mode],
                                    [pair for pair in pairs if pair["provider"] == provider], mode, configuration["api_price_basis"])
                    for mode in ("FlightCheck", "Ordinary")
                }
                for provider in provider_configs
            },
        },
    }


def report_title(plan, fixtures):
    labels = [item.get("label") or FEATURES.get(item["id"], item["id"]).split(" · ")[0] for item in fixtures]
    title = labels[0] if len(labels) == 1 else f"{len(labels)} features"
    profile = plan.get("profile")
    return f"{title} {profile}" if profile and profile != "built-in" else title


def harness_summaries(schedule, fixtures, harnesses, attempts):
    summaries = []
    for provider, workflow, name in HARNESS_ORDER:
        identifiers = [harness["id"] for harness in harnesses.values()
                       if PROVIDERS[harness["provider"].lower()] == provider
                       and WORKFLOWS[harness["workflow"].lower()] == workflow]
        slots = [slot for slot in schedule if slot["harness"] in identifiers]
        rows = [attempts[slot["id"]] for slot in slots if slot["id"] in attempts]
        grades = score_totals(rows, len(slots), review_applicable=workflow == "FlightCheck")
        observations = [measured_usage(row) for row in rows if row["started"]]
        tokens = total(observation["tokens"] for observation in observations)
        summaries.append({
            "provider": provider, "workflow": workflow, "name": name, "scheduled": len(slots),
            "started": grades["started"], "completed": grades["completed"],
            "independent_grade": {"passed": grades["grading_passes"], "failed": grades["grading_failures"],
                                  "ungraded": grades["ungraded"], "graded": grades["graded"]},
            "iterations": total(row["iterations"]["count"] for row in rows if row["started"]),
            "elapsed_minutes": total(row["wall_minutes"] for row in rows),
            "tokens_used": {"tokens": tokens, "status": "observed" if tokens is not None else "unknown",
                            "partial": tokens is not None and any(
                                obs["tokens"] is None or obs["partial"] for obs in observations)},
            "features": [{
                "id": fixture["id"],
                "label": fixture.get("label") or FEATURES.get(fixture["id"], fixture["id"]),
                "attempt_ids": [slot["id"] for slot in slots if slot["fixture"] == fixture["id"]],
            } for fixture in fixtures.values() if any(slot["fixture"] == fixture["id"] for slot in slots)],
        })
    return summaries


def summarize_pairs(schedule, fixtures, harnesses, attempts):
    groups = defaultdict(dict)
    for slot in schedule:
        harness = harnesses[slot["harness"]]
        provider = PROVIDERS[harness["provider"].lower()]
        workflow = WORKFLOWS[harness["workflow"].lower()]
        groups[(provider, slot["fixture"], slot["repetition"])][workflow] = slot["id"]
    pairs = []
    for (provider, fixture, repetition), scheduled in groups.items():
        observed = {mode: attempts[slot] for mode, slot in scheduled.items() if slot in attempts}
        paired = set(scheduled) == {"FlightCheck", "Ordinary"}
        both_started = paired and len(observed) == 2 and all(row["started"] for row in observed.values())
        both = both_started and all(row["endpoint_minutes"] is not None for row in observed.values())
        pairs.append({
            "provider": provider, "fixture": fixture, "fixture_label": fixtures[fixture].get("label") or fixture,
            "repetition": repetition,
            "scheduled_pair": paired, "scheduled_workflows": list(scheduled),
            "both_started": both_started, "eligible_for_endpoint_timing": both, "both_reached_endpoint": both,
            "flightcheck_minutes": observed["FlightCheck"]["endpoint_minutes"] if both else None,
            "ordinary_minutes": observed["Ordinary"]["endpoint_minutes"] if both else None,
            "arms": {
                mode: {"attempt_id": row["id"], "usage": measured_usage(row),
                       "audit": {"status": row["post_flight_review"]["status"],
                                 "observation_count": row["post_flight_review"]["observation_count"]},
                       **{key: row[key] for key in ("status", "outcome", "independent_grade", "stopped_operation",
                                                   "candidate_correctness", "review_effectiveness", "confirmed_defects",
                                                   "final_submission", "submission_comparison", "reached_endpoint",
                                                   "reason", "operation_error", "recorded_phase", "measurement_stop",
                                                   "quota_resets_at", "provider_failures")}}
                for mode, row in observed.items()
            },
        })
    return pairs


def time(value):
    if value is None:
        return "—"
    if 0 < value < .01:
        return "&lt;0.01m"
    return f'{value:.2f}'.rstrip("0").rstrip(".") + "m"


def participating_roles(row):
    return [role for role in (*MEASURED_ROLES, "historical_reviewer")
            if role in row["usage"] and row["usage"][role]["status"] != "not_applicable"]


def measured_usage(row):
    observations = [row["usage"][role] for role in participating_roles(row)]
    tokens = total(observation["tokens"] for observation in observations)
    return {
        "tokens": tokens,
        "status": "observed" if tokens is not None else "unknown",
        "partial": tokens is not None and any(obs["tokens"] is None or obs["partial"] for obs in observations),
    }


def quota_delta(observation):
    if not isinstance(observation, dict) or observation.get("attributable") is not True or not observation.get("source"):
        return None
    before, after = observation.get("before") or {}, observation.get("after") or {}
    initial, final = number(before.get("used_percent")), number(after.get("used_percent"))
    window = before.get("window")
    if (not window or window != after.get("window") or before.get("resets_at") != after.get("resets_at")
            or initial is None or final is None or not initial <= final <= 100):
        return None
    return (observation.get("kind"), observation["source"], window, before.get("resets_at")), final - initial


def priced_role(row, role, basis):
    if not isinstance(basis, dict) or not all(basis.get(key) for key in ("rates", "as_of", "tier")):
        return None
    identity = row["roles"]["recorded"].get(role) or row["roles"]["planned"].get(role) or {}
    provider = PROVIDERS.get(identity.get("provider"), row["provider"])
    source = basis["rates"].get(provider) or {}
    buckets = row["token_categories"].get(role)
    rates = source.get("per_million_usd") or {}
    if not isinstance(buckets, dict) or not buckets or not source.get("url") or rates.keys() != buckets.keys():
        return None
    amounts = []
    for bucket, tokens in buckets.items():
        if type(tokens) is not int or tokens < 0:
            return None
        try:
            rate = Decimal(str(rates[bucket]))
        except InvalidOperation:
            return None
        if not rate.is_finite() or rate < 0:
            return None
        amounts.append(tokens * rate)
    role_usage = row["usage"][role]
    if role_usage["tokens"] is None or role_usage["partial"] or sum(buckets.values()) != role_usage["tokens"]:
        return None
    return sum(amounts) / 1_000_000


def accounting_total(rows, basis):
    observed = [measured_usage(row) for row in rows]
    tokens = total(value["tokens"] for value in observed)
    windows = defaultdict(float)
    quota_gaps = 0
    quota_resets = False
    for row in rows:
        observation = row["quota_observation"]
        if isinstance(observation, dict):
            before = {entry["bucket"]: entry["window_id"] for entry in observation.get("before_windows", [])}
            after = {entry["bucket"]: entry["window_id"] for entry in observation.get("after_windows", [])}
            quota_resets = quota_resets or any(before[bucket] != after[bucket] for bucket in before.keys() & after.keys())
        delta = quota_delta(observation)
        if delta is None:
            quota_gaps += 1
        else:
            identity, points = delta
            windows[identity] += points
    costs = [priced_role(row, role, basis) for row in rows for role in participating_roles(row)]
    cost = total(costs)
    return {
        "usage": {"tokens": tokens, "status": "observed" if tokens is not None else "unknown",
                  "partial": tokens is not None and any(value["tokens"] is None or value["partial"] for value in observed)},
        "quota": {"windows": [{"kind": kind, "source": source, "window": window, "resets_at": resets_at,
                               "delta_pp": round(points, 4)} for (kind, source, window, resets_at), points in windows.items()],
                  "gaps": quota_gaps, "resets_observed": quota_resets},
        "estimated_api_usd": {"value": str(cost) if cost is not None else None,
                              "partial": cost is not None and any(price is None for price in costs)},
    }


def arm_total(rows, pairs, mode, basis):
    paired_field = "flightcheck_minutes" if mode == "FlightCheck" else "ordinary_minutes"
    paired_times = [pair[paired_field] for pair in pairs if pair[paired_field] is not None]
    started = [row for row in rows if row["started"]]
    scheduled = sum(mode in pair["scheduled_workflows"] for pair in pairs)
    return {
        **score_totals(rows, scheduled, review_applicable=mode == "FlightCheck"),
        **accounting_total(started, basis),
        "attempt_active_minutes": total(row["active_minutes"] for row in started),
        "timing_partial": any(row["active_minutes"] is None for row in started),
        "reached_endpoint": sum(row["reached_endpoint"] for row in started),
        "paired_endpoint_minutes": total(paired_times),
        "timed_pairs": len(paired_times),
    }


def accounting_text(accounting):
    quota, estimate = accounting["quota"], accounting["estimated_api_usd"]
    windows = quota["windows"]
    if quota.get("resets_observed"):
        quota_text = "Quota spans resets"
    elif len(windows) > 1:
        quota_text = "Quota spans multiple windows"
    elif quota["gaps"] or not windows:
        quota_text = "Quota delta unavailable"
    else:
        quota_text = f'{windows[0]["delta_pp"]:g} pp · {windows[0]["kind"] or "quota"}'
    if estimate["value"] is None:
        cost_text = "API estimate unavailable"
    else:
        cost_text = f'${Decimal(estimate["value"]):.3f} estimated API' + (" · partial" if estimate["partial"] else "")
    return escape(quota_text), cost_text


def review_summary(effectiveness):
    if not effectiveness["applicable"]:
        return "Workflow review not applicable"
    return f'{effectiveness["failed_after_approval"]} of {effectiveness["approved"]} approved submissions failed'


def audit_summary(audit):
    if audit["status"] != "Reviewed":
        return "Audit unavailable"
    count = audit["observation_count"]
    return f'Audit completed · {count} {"observation" if count == 1 else "observations"}'


def finding_text(finding):
    if isinstance(finding, dict):
        return str(finding.get("description") or finding.get("id") or "Finding recorded")
    return str(finding)


def display(value):
    return escape(str(value if value is not None else "Unavailable"))


def runner_label(row):
    return f'Runner {display(row["status"])}'


def grade_label(row):
    grade = row["independent_grade"]
    style = ' class="failure"' if grade == "Fail" else ""
    return f'<span{style}>Independent grade: {display(grade or "Ungraded")}</span>'


def stop_details(row, tag):
    fragments = []
    measurement = row["measurement_stop"]
    operation, reason = row["stopped_operation"], row["reason"]
    failure_roles = defaultdict(list)
    for failure in row["provider_failures"]:
        roles = failure_roles[(failure["operation"], failure["reason"])]
        if failure["role"] not in roles:
            roles.append(failure["role"])
    shown_reasons = set()

    def show_stop(label, operation, reason, roles=None):
        failure_label = ("Claude schema failure" if "schema" in (reason or "").lower()
                         or "structured" in (reason or "").lower() else "Claude provider reply rejected")
        heading = f"<strong>{label or failure_label}</strong>"
        scope = f"<code>{display(operation)}</code>"
        if roles:
            if label:
                heading += " · " + failure_label
            if roles == [operation]:
                scope = f"Role and operation {scope}"
            else:
                role_names = ", ".join(f"<code>{display(role)}</code>" for role in roles)
                scope = f"{role_names} · {scope}"
        fragments.append(f'<{tag}>{heading} · {scope} · {display(reason)}</{tag}>')
        shown_reasons.add(reason)

    if measurement:
        key = (measurement["operation"], measurement["reason"])
        show_stop("Measurement stopped", *key, failure_roles.pop(key, None))
    if operation and measurement != {"operation": operation, "reason": reason}:
        show_stop("Runner stopped", operation, reason, failure_roles.pop((operation, reason), None))
    elif not measurement and row["status"] in {"blocked", "incomplete", "interrupted"}:
        phase = row["recorded_phase"]
        historical = f' · Recorded phase: <code>{display(phase)}</code>' if phase else ""
        fragments.append(f'<{tag}><strong>Stopped operation unavailable</strong>{historical}'
                         f' · {display(reason)}</{tag}>')
        shown_reasons.add(reason)
    elif not measurement and reason:
        fragments.append(f'<{tag}><strong>Recorded reason</strong> · {display(reason)}</{tag}>')
        shown_reasons.add(reason)
    if row.get("quota_resets_at") is not None and row["status"] == "interrupted":
        try:
            reset = datetime.fromtimestamp(row["quota_resets_at"], timezone.utc).isoformat()
        except (OSError, OverflowError, TypeError, ValueError):
            reset = str(row["quota_resets_at"])
        fragments.append(f"<{tag}>Provider quota resets at {display(reset)}</{tag}>")
    for (operation, reason), roles in failure_roles.items():
        show_stop(None, operation, reason, roles)
    error = row.get("operation_error")
    if error and error not in shown_reasons:
        fragments.append(f'<{tag}>Native error · {display(error)}</{tag}>')
    return "".join(fragments)


def category_detail(categories):
    values = []
    for bucket, entry in categories.items():
        count = entry["tokens"]
        if count is not None:
            suffix = " · partial" if entry["partial"] else ""
            values.append(f'{USAGE_CATEGORIES[bucket][1]} {count:,}{suffix}')
    return f'<small>{" · ".join(values)}</small>' if values else ""


def file_link(path, label):
    if path and Path(path).is_absolute():
        return f'<a href="{display(Path(path).as_uri())}">{display(label)}</a>'
    return display(label)


def case_anchor(scope, attempt, case_id):
    return display(f"{scope}-{attempt}-{case_id}")


def case_html(case, attempt, scope):
    label = "Later confirmed diagnostic" if case["kind"] == "later_confirmed_diagnostic" else "Confirmed frozen-grader case"
    evidence = " · ".join(file_link(item["path"], item.get("label") or "Evidence") for item in case["evidence"])
    anchor = case_anchor(scope, attempt, case["id"])
    return (f'<p class="finding" id="{anchor}"><strong>{label}</strong> <code>{display(case["id"])}</code>'
            f' · {display(case["requirement"])} · {evidence}</p>')


def repair_review_html(review):
    if review is None:
        return ""
    first, final = review["first_review"], review["final_review"]
    checks = []
    for row in review["repaired_checks"]:
        failed = file_link(row["first"]["receipt"], f'failed with exit {row["first"]["exit_code"]}')
        passed = file_link(row["final"]["receipt"], "passed")
        checks.append(f'<li>Required public check {row["check"]} {failed} on the first submission and '
                      f'{passed} after revision.</li>')
    findings = "".join(f'<li>{display(item)}</li>' for item in first["findings"])
    return (f'<p><strong>Public check failure blocked approval</strong> '
            f'{file_link(first["receipt"], "REVISE")} on the first submission · '
            f'{file_link(final["receipt"], "APPROVE")} on the revised submission after the check passed.</p>'
            f'<ul>{"".join(checks)}</ul>'
            + (f'<p>First-submission reviewer findings</p><ul>{findings}</ul>' if findings else ""))


def unavailable_check_html(check):
    receipt = file_link(check["receipt"], "unavailable check receipt")
    diagnostic = file_link(check["diagnostic_log"], "diagnostic log")
    return f'{display(check["reason"])} ({receipt} · {diagnostic})'


def comparison_html(comparison):
    descriptions = {"failure_repaired": "Failure repaired", "regression_introduced": "Regression introduced during repair",
                    "failure_persisted": "Failure persisted", "pass_maintained": "Passing grade maintained",
                    "unavailable": "Comparison unavailable"}
    first, final = comparison["first"], comparison["final"]
    public_before, public_after = comparison["public_first"], comparison["public_final"]
    public_label = "Public checks repaired" if comparison["public_checks_repaired"] else "Public check results"
    detail = (f'<p><strong>Post-close grader replay</strong> First submission {display(first.get("grade"))}'
              f' · Final submission {display(final.get("grade"))} · {descriptions[comparison["transition"]]}</p>'
              f'<p><strong>{public_label}</strong> {display(public_before["status"])} → {display(public_after["status"])}</p>'
              + repair_review_html(comparison["public_repair_review"]))
    for stage, observed in (("First", public_before), ("Final", public_after)):
        entries = []
        for check in observed.get("checks", []):
            exit_code = check.get("exit_code")
            if exit_code is None:
                result = "Unavailable"
            else:
                outcome = "Passed" if exit_code == 0 else f"Failed with exit {exit_code}"
                result = file_link(check.get("receipt"), outcome)
            entries.append(f'<li>Required public check {check["check"]} · {result}</li>')
        if entries:
            detail += f'<p><strong>{stage} submission public checks</strong></p><ul>{"".join(entries)}</ul>'
    review = comparison["public_repair_review"] or {}
    credited = {(item["check"], item["first"]["receipt"]) for item in review.get("repaired_checks", [])}
    for repair in comparison["public_repairs"]:
        first_check, final_check = repair["first"], repair["final"]
        if (repair["check"], first_check["receipt"]) not in credited:
            failure = file_link(first_check["receipt"], f'failed with exit {first_check["exit_code"]}')
            success = file_link(final_check["receipt"], "passed")
            detail += (f'<p>Required public check {repair["check"]} {failure} on submission {repair["submission"]} '
                       f'and {success} on the final submission.</p>')
    for check in comparison["public_check_diagnostics"]:
        detail += (f'<p>Submission {check["submission"]} · Required public check {check["check"]} · '
                   f'{unavailable_check_html(check)}</p>')
    for label, record in (("First submission", first), ("Final submission", final)):
        evidence = record.get("evidence") or {}
        if evidence.get("receipt"):
            detail += f'<p>{file_link(evidence["receipt"], label + " grader receipt")}</p>'
        elif record.get("reason"):
            detail += f'<p>{label} grade unavailable · {display(record["reason"])}</p>'
    if comparison["regrade_differs_from_frozen"]:
        detail += '<p class="finding">Final replay differs from the recorded frozen grade.</p>'
    return detail


def audit_html(audit, attempt, provenance, scope):
    links = defaultdict(list)
    for link in audit["case_links"]:
        links[link["index"]].append(link["case_id"])
    source = audit["source"]
    if not source:
        return ""
    receipt = source.get("receipt")
    path = str(Path(provenance["path"]) / attempt / receipt) if provenance and receipt else None
    source_label = file_link(path, receipt) if receipt else display(source["kind"])
    entries = []
    for index, observation in enumerate(audit["findings"]):
        case_links = [f'<a href="#{case_anchor(scope, attempt, case)}">{display(case)}</a>'
                      for case in dict.fromkeys(links[index])]
        linked = " · " + ", ".join(case_links) if case_links else ""
        entries.append(f'<li>{display(finding_text(observation))}{linked}</li>')
    return f'<p><strong>Audit source</strong> {source_label}</p><ul>{"".join(entries)}</ul>'


def attempt_evidence(row, basis, provenance, scope):
    usage = []
    for role, value in row["usage"].items():
        count = value["tokens"]
        if value["status"] == "not_applicable":
            description = "Not applicable"
        elif count is None:
            description = f'Unknown · {value["unknown_reason"]}'
        else:
            description = f'{count:,} tokens · {value["source"] or "Source unavailable"}'
        if value["partial"]:
            description += " · partial"
        breakdown = category_detail(row["native_usage_categories"].get(role, {}))
        usage.append(f'<li><strong>{escape(role.replace("_", " ").capitalize())}</strong> {escape(description)}{breakdown}</li>')
    confirmed_html = "".join(case_html(case, row["id"], scope) for case in row["confirmed_defects"])
    diagnostics = "".join(f'<p class="finding"><strong>Later runner diagnosis</strong> {display(item["description"])}'
                          f' · {file_link(item["evidence"][0]["path"], "Evidence")}</p>'
                          for item in row["runner_diagnostics"])
    diagnostics += "".join(f'<p><strong>Later diagnostic note</strong> {display(finding_text(item))}</p>'
                           for item in row["later_diagnostic_notes"])
    quota, cost = accounting_text(accounting_total([row], basis))
    audit = row["post_flight_review"]
    if audit["status"] == "Reviewed":
        audit_text = f' · {time(audit["minutes"])}'
    elif any(failure["reason"] == audit["unavailable_reason"] for failure in row["provider_failures"]):
        audit_text = ""
    else:
        audit_text = f' · {display(audit["unavailable_reason"])}'
    if audit["status"] == "Reviewed" or audit["usage_tokens"] is not None:
        audit_usage = (f'{audit["usage_tokens"]:,} tokens ({display(audit["usage_source"])})'
                       if audit["usage_tokens"] is not None else "Usage unknown")
        if audit["usage_partial"]:
            audit_usage += " · partial"
        audit_text += f" · {audit_usage}, outside attempt totals"
    review_history = " → ".join(display(value) for value in row["review_history"])
    checks = []
    for check in row["recorded_public_checks"]:
        exit_code = check.get("exit_code")
        outcome = ("Passed" if exit_code == 0 else "Failed") if exit_code is not None else check.get("status") or "Unknown"
        receipt = file_link(check["receipt"], "Check receipt") if check.get("receipt") else ""
        checks.append(f'<li>{display(check["name"])} · {display(outcome)}{(" · " + receipt) if receipt else ""}</li>')
    reviews = []
    for review in row["recorded_reviews"]:
        findings = " · ".join(display(item.get("impact") or finding_text(item)) if isinstance(item, dict) else display(item) for item in review["findings"])
        reviews.append(f'<li>{file_link(review["receipt"], review["decision"])}{(" · " + findings) if findings else ""}</li>')
    history = f'<p><strong>Review history</strong> {review_history}</p>' if review_history else ""
    public = f'<p><strong>Recorded public checks</strong></p><ul>{"".join(checks)}</ul>' if checks else ""
    review = f'<p><strong>Recorded review decisions</strong></p><ul>{"".join(reviews)}</ul>' if reviews else ""
    follow_up = follow_up_evidence(row["follow_up_tests"])
    no_submission = ""
    if row["status"] in {"incomplete", "interrupted"} and not row["final_submission"]:
        no_submission = '<p><strong>Public check outcome unknown</strong> The arm stopped before submitting a patch.</p>'
    return f"""<div class="evidence">
<p>{runner_label(row)} · {grade_label(row)} · <strong>Common endpoint</strong> {'Reached' if row['reached_endpoint'] else 'Not reached'}</p>
{stop_details(row, "p")}{history}{review}{public}
<p><strong>Recorded worker</strong> {recorded_role_label(row, "worker")}</p>
<p><strong>Iteration basis</strong> {display(row['iterations']['basis'])}</p>
<p><strong>First submission</strong> {time(row['first_submission_minutes'])} · {display(row['initial_submissions'])} initial · {display(row['resubmissions'])} resubmissions · {display(row['repair_cycles'])} repair cycles · {display(row['reviewer_returns'])} reviewer returns</p>
<p><strong>Quota wait</strong> {time(row['measured_quota_wait_minutes'])} included in attempt wall time</p>
{comparison_html(row['submission_comparison'])}{no_submission}{follow_up}
<p><strong>Plan quota and API estimate</strong> {quota} · {cost}</p>
<p><strong>Independent post-flight review</strong> {recorded_role_label(row, "audit")} · {audit_summary(audit)}{audit_text}{category_detail(row['native_usage_categories']['audit'])}</p>
<p><strong>Post-flight review quota wait</strong> {time(row['audit_quota_wait_minutes'])}</p>
{audit_html(audit, row['id'], provenance, scope)}{confirmed_html}{diagnostics}<ul>{''.join(usage)}</ul></div>"""


def campaign_progress(data):
    parts = []
    if data["status"] and data["status"] not in {"finished", "paused"}:
        parts.append(f'<p class="lede muted"><strong>Campaign status</strong> · {display(data["status"])}</p>')
    if data["blocker"]:
        operation = f' · <code>{display(data["blocker_operation"])}</code>' if data["blocker_operation"] else ""
        parts.append(f'<p class="lede"><strong>Campaign blocker</strong>{operation} · {display(data["blocker"])}</p>')
    block = data["next_matched_block"]
    if block:
        labels = [f'Rep {display(block["repetition"])}'] if block.get("repetition") is not None else []
        for key in ("attempted", "pending"):
            value = block.get(key)
            if isinstance(value, list):
                value = len(value)
            if type(value) is int:
                labels.append(f'{display(value)} {key}')
        if block.get("time_ready") is False:
            labels.append("Insufficient campaign time")
        heading = "Partial matched block" if block.get("partial") is True else "Next matched block"
        parts.append(f'<p class="lede muted"><strong>{heading}</strong> · {display(block.get("fixture"))}'
                     f'{(" · " + " · ".join(labels)) if labels else ""}</p>')
    return "".join(parts)


def caught_summary(summary, scope):
    heading = f'<div class="caught" aria-labelledby="{scope}-caught"><h4 id="{scope}-caught">What FlightCheck caught</h4>'
    count = summary["verified_interventions"]
    if not count:
        return heading + "<p>Zero verified interventions.</p></div>"
    entries = []
    for row in summary["interventions"]:
        failed, passed = row["first_check"], row["final_check"]
        revise = file_link(row["first_review"]["receipt"], "REVISE")
        approve = file_link(row["final_review"]["receipt"], "APPROVE")
        check = row["ordinary"]["check"]
        ordinary = display(row["ordinary"]["reason"])
        if check:
            ordinary = file_link(check["receipt"], f'{row["ordinary"]["outcome"]} with exit {check["exit_code"]}')
        elif row["ordinary"].get("unavailable_check"):
            ordinary = unavailable_check_html(row["ordinary"]["unavailable_check"])
        findings = row["first_review"]["findings"]
        index = row["review_finding_index"]
        first_finding = f"<p>Reviewer cited: {display(findings[index])}</p>"
        remaining_findings = "".join(f"<li>{display(item)}</li>" for offset, item in enumerate(findings) if offset != index)
        revision = row["revision"]
        revised_label = file_link(revision["receipt"], "revised submission") if revision else "revised submission"
        residual = ""
        if row["failed_after_approval"]:
            cases = row["confirmed_defects"]
            links = ", ".join(f'<a href="#{case_anchor(scope, row["flightcheck_attempt_id"], case["id"])}">{display(case["id"])}</a>'
                              for case in cases)
            residual = "<p>Separate frozen-grader failure survived approval" + (f" · {links}" if links else "") + ".</p>"
        entry = (f'<li><strong>{display(row["provider"])} · {display(row["fixture_label"])} · Rep {row["repetition"]}</strong>'
                 f'<p>{display(row["comparison"])}</p>'
                 f'<p>Required public check {row["check"]} exposed an exit {failed["exit_code"]} failure '
                 f'({file_link(failed["receipt"], "failed check receipt")}). The reviewer returned {revise}.</p>'
                 f'{first_finding}<p>The {revised_label} passed that check '
                 f'({file_link(passed["receipt"], "passing check receipt")}) before {approve}.</p>'
                 f'<p>Matched Ordinary · {ordinary}</p>{residual}')
        if remaining_findings:
            entry += f"<details><summary>More reviewer findings</summary><ul>{remaining_findings}</ul></details>"
        entries.append(entry + "</li>")
    return heading + f'<p>{count} verified {"intervention" if count == 1 else "interventions"}</p><ol>{"".join(entries)}</ol></div>'


def elapsed(value):
    if value is None:
        return "Unknown"
    seconds = round(value * 60)
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    fields = [f"{seconds}s"]
    if minutes or hours:
        fields.insert(0, f"{minutes}m")
    if hours:
        fields.insert(0, f"{hours}h")
    return " ".join(fields)


def count_phrase(passed, failed, ungraded):
    return f"{passed} passed · {failed} failed · {ungraded} ungraded"


def grade_style(grade, failed):
    return "negative" if failed else "positive" if grade else "caution"


def token_display(usage):
    count = usage["tokens"]
    if count is None:
        return "Unknown"
    return f'{count:,}{" known tokens · partial" if usage["partial"] else ""}'


def recorded_role_label(row, role):
    identity = row["roles"]["recorded"].get(role)
    if not identity:
        if role == "reviewer" and row["workflow"] == "Ordinary":
            return "Not assigned"
        return "Identity unavailable"
    name = display(PROVIDERS.get(identity["provider"].lower(), identity["provider"]))
    settings = " · ".join(display(identity[key]) for key in ("model", "effort") if identity.get(key))
    return f"{name} · {settings}" if settings else name


def reviewer_decision(row):
    return {
        "APPROVE": "Approved", "APPROVE_WITH_NITS": "Approved with nits", "REVISE": "Revision requested",
    }.get(row["final_verdict"], "Not assigned" if row["workflow"] == "Ordinary"
          and "reviewer" not in row["roles"]["recorded"] else "No final verdict")


def follow_up_evidence(tests):
    if not tests:
        return ""
    entries = []
    for test in tests:
        outcome = test["outcome"]
        detail = test.get("reason")
        cases = ", ".join(display(case) for case in (test.get("failed_cases") or []))
        entries.append(f'<li>{display(outcome)}{(" · " + display(detail)) if detail else ""}'
                       f'{(" · " + cases) if cases else ""}</li>')
    return '<p><strong>Follow-up tests (unscored)</strong></p><ul>' + "".join(entries) + "</ul>"


def attempt_detail(row, feature, config, provenance, follow_up, scope):
    grade = row["independent_grade"] or ("Ungraded" if row["started"] else "Not run")
    identity = recorded_role_label(row, "reviewer")
    reviewer = reviewer_decision(row)
    suffix = f"<small>{identity}</small>" if identity != "Not assigned" else ""
    extra = ""
    if follow_up:
        tests = ", ".join(display(test["outcome"]) for test in row["follow_up_tests"])
        extra = f'<span class="value" data-label="Follow-up tests (unscored)">{tests or "—"}</span>'
    repetition = f'Rep {row["repetition"]}' if len(feature["attempt_ids"]) > 1 else f'Attempt {row["repetition"]}'
    return f"""<details class="attempt" data-attempt="{display(row['id'])}">
<summary class="trial-grid{' followup-grid' if follow_up else ''}">
<span class="hname"><span class="caret" aria-hidden="true">›</span>{repetition}</span>
<span class="value" data-label="Reviewer verdict">{reviewer}{suffix}</span>
<span class="value" data-label="Iterations">{row['iterations']['count'] if row['iterations']['count'] is not None else 'Unknown'}</span>
<span class="value {grade_style(row['independent_grade'] == 'Pass', row['independent_grade'] == 'Fail')}" data-label="Independent grade">{grade}</span>{extra}
<span class="value" data-label="Elapsed">{elapsed(row['wall_minutes'])}</span>
<span class="value" data-label="Tokens">{token_display(measured_usage(row))}</span></summary>
{attempt_evidence(row, config["api_price_basis"], provenance, scope)}</details>"""


def feature_details(feature, harness, data, records, scope):
    rows = [records.get(attempt) for attempt in feature["attempt_ids"]]
    follow_up = any(row and row["follow_up_tests"] for row in rows)
    header = '<span>Follow-up tests (unscored)</span>' if follow_up else ""
    detail = []
    for attempt, row in zip(feature["attempt_ids"], rows):
        if row:
            detail.append(attempt_detail(row, feature, data["configuration"], data["original_run"], follow_up, scope))
        else:
            detail.append(f'<p class="muted">Scheduled attempt · <code>{display(attempt)}</code> · Not run</p>')
    caught = ""
    if harness["workflow"] == "FlightCheck":
        ids = set(feature["attempt_ids"])
        interventions = [item for item in data["summary"]["what_flightcheck_caught"]["interventions"]
                         if item["flightcheck_attempt_id"] in ids]
        caught = caught_summary({"verified_interventions": len(interventions), "interventions": interventions}, scope)
    return f"""<article class="feature" data-feature="{display(feature["id"])}">
<h4>{display(feature["label"])}</h4>
<div class="trial-grid head{' followup-grid' if follow_up else ''}" aria-hidden="true"><span>Trial</span><span>Reviewer verdict</span>
<span>Iterations</span><span>Independent grade</span>{header}<span>Elapsed</span><span>Tokens</span></div>
{"".join(detail)}{caught}</article>"""


def harness_details(harness, data, records, scope):
    label = display(harness["name"])
    if not harness["scheduled"]:
        return (f'<div class="grid empty" data-harness="{label}"><span class="hname"><span aria-hidden="true">–</span>'
                f'<span><strong>{label}</strong><small>Outside this run</small></span></span>'
                '<span class="value" data-label="Independent grade">Not scheduled</span>'
                '<span class="value" data-label="Iterations">—</span><span class="value" data-label="Elapsed">—</span>'
                '<span class="value" data-label="Tokens used">—</span></div>')
    grade = harness["independent_grade"]
    iterations = harness["iterations"] if harness["iterations"] is not None else "Unknown"
    summary = count_phrase(grade["passed"], grade["failed"], grade["ungraded"])
    count = harness["scheduled"]
    feature_html = "".join(feature_details(feature, harness, data, records, f"{scope}-{index}")
                           for index, feature in enumerate(harness["features"]))
    return f"""<details class="harness" data-harness="{label}">
<summary class="grid"><span class="hname"><span class="caret" aria-hidden="true">›</span><span><strong>{label}</strong>
<small>{count} {"attempt" if count == 1 else "attempts"}</small></span></span>
<span class="value {grade_style(grade['passed'], grade['failed'])}" data-label="Independent grade">{summary}</span>
<strong class="value" data-label="Iterations">{iterations}</strong>
<strong class="value" data-label="Elapsed">{elapsed(harness['elapsed_minutes'])}</strong>
<strong class="value" data-label="Tokens used">{token_display(harness['tokens_used'])}</strong></summary>
<div class="drill"><h3>Feature tests</h3>{feature_html}</div></details>"""


def pause_panel(pause):
    if not pause:
        return ""
    reset_at = reset_epoch(pause.get("reset_at"))
    reset = "unavailable" if reset_at is None else datetime.fromtimestamp(reset_at, timezone.utc).isoformat()
    grade = pause.get("grade") or "Ungraded"
    submission = "Candidate submitted" if pause["submitted"] else "No candidate submitted"
    harnesses = {f"{provider.lower()}-{workflow.lower()}": name for provider, workflow, name in HARNESS_ORDER}
    harness = harnesses.get(pause["harness"], pause["harness"])
    feature = FEATURES.get(pause["feature"], pause["feature"])
    where = " · ".join(map(display, (harness, feature, pause["role"])))
    provider = display(PROVIDERS.get(pause["provider"], pause["provider"]))
    receipt = file_link(pause.get("receipt"), "Quota receipt") if pause.get("receipt") else ""
    return (f'<aside class="quota"><strong>Benchmark paused · {provider}</strong>'
            f'<p>{where} · <code>{display(pause["operation"])}</code> · {display(pause["reason"])}{(" · " + receipt) if receipt else ""}</p>'
            f'<p><strong>Slot</strong> <code>{display(pause.get("slot"))}</code> · '
            f'<strong>Checkpoint candidate</strong> <code>{display(pause.get("candidate"))}</code></p>'
            f'<p>{submission} · {display(grade)} · Provider reset {display(reset)}</p>'
            '<p>Dispatch waits for an explicit owner resume through <code>flightcheck benchmark resume</code>.</p></aside>')


def limits_display(config):
    attempt = config["attempt_nonquota_limit_minutes"]
    campaign = config["campaign_stop_after_minutes"]
    if attempt is None and campaign is None:
        return "No fixed elapsed limits recorded"
    return f"{time(attempt)} per attempt excluding quota waits · campaign stop after {time(campaign)}"


def run_configuration(data):
    config = data["configuration"]
    provenance = data["original_run"]
    origin = ""
    if provenance:
        path = provenance.get("results_path") or str(Path(provenance["path"]) / "benchmark-report.html")
        origin = f'<p>{file_link(path, "Original run evidence")} · {display(data["scoring_rule"])}</p>'
    pins = "".join(f'<li><strong>{display(name)}</strong> <code>{display(pin)}</code></li>'
                   for name, pin in config["sources"].items())
    models = "".join(
        f'<li><strong>{display(name)} · {display(mode)}</strong> {display(settings["model"])} · {display(settings["effort"])} effort</li>'
        for name, modes in config["harnesses"].items() for mode, settings in modes.items())
    clock = data["summary"]["timing"]
    metrics = [(time(clock[key]), label) for key, label in (
        ("setup_minutes", "Setup"), ("calibration_minutes", "Calibration"),
        ("other_controller_minutes", "Other controller work"), ("post_flight_review_minutes", "Independent post-flight review"),
        ("quota_wait_minutes_included_in_wall", "Attempt quota wait"), ("audit_quota_wait_minutes", "Post-flight review quota wait"))]
    times = "".join(f'<li><strong>{value}</strong><span>{label}</span></li>' for value, label in metrics)
    counts = data["summary"]["counts"]
    endpoint = counts["endpoint_timing_pairs"]
    verified = data["summary"]["what_flightcheck_caught"]["verified_interventions"]
    pass_rate = f'{counts["pass_rate"]:.1%}' if counts["pass_rate"] is not None else "Unavailable"
    pair_lines = "".join(
        f'<li>{display(pair["provider"])} · {display(pair["fixture_label"])} · Rep {pair["repetition"]} · '
        f'FlightCheck {elapsed(pair["flightcheck_minutes"])} · Ordinary {elapsed(pair["ordinary_minutes"])}</li>'
        for pair in data["summary"]["pairs"] if pair["eligible_for_endpoint_timing"])
    paired = f'<p><strong>Matched endpoint time</strong></p><ul>{pair_lines}</ul>' if pair_lines else ""
    return f"""<details class="configuration"><summary>Run accounting and configuration</summary>
{origin}<p>{counts['scheduled']} scheduled · {counts['completed']} runner completions · {counts['graded']} graded ·
{endpoint} {"pair" if endpoint == 1 else "pairs"} eligible for endpoint timing · {verified} verified interventions</p>
<p>Pass rate over graded submissions {pass_rate}</p>{paired}
<p>{review_summary(counts["review_effectiveness"])} · {counts['post_flight_reviews']} completed audits ·
{counts['audit_observations']} audit observations · {counts['unavailable_audits']} audits unavailable ·
{counts['confirmed_defects']} confirmed candidate defects</p><ul class="timing">{times}</ul><ul>{pins}
<li><strong>FlightCheck workflow revision</strong> <code>{display(config['flightcheck_revision'])}</code></li>
<li><strong>Runner revision</strong> <code>{display(config['runner_revision'])}</code></li>
<li><strong>Plan SHA-256</strong> <code>{display(data['plan_sha256'])}</code></li>{models}
<li><strong>Limits</strong> {config['attempt_limit']} attempts · {limits_display(config)}</li>
<li><strong>Billing</strong> {display(config['billing'])}</li></ul></details>"""


def render_run(data, index):
    records = {row["id"]: row for row in data["attempts"]}
    counts = data["summary"]["counts"]
    grade = count_phrase(counts["grading_passes"], counts["grading_failures"], counts["ungraded"])
    synthetic = '<small class="caution">Synthetic data · Provider-free smoke</small>' if data["synthetic"] else ""
    shown = "".join(harness_details(harness, data, records, f"run-{index}-harness-{item}")
                    for item, harness in enumerate(data["summary"]["harnesses"]))
    statement = "".join(f'<p>{display(fixture["statement"])}</p>' for fixture in data["summary"]["fixture_grades"]
                        if fixture["failed_submissions"] or (fixture["ungraded"] and len(data["summary"]["fixture_grades"]) == 1))
    hidden = " hidden" if index else ""
    return f"""<section id="run-{index}" class="run" aria-label="{display(data["run_label"])}"{hidden}>
{synthetic}<p class="meta">{counts["scheduled"]} scheduled · {counts["completed"]} completed · {counts["graded"]} graded</p>
<div class="titleline"><h2>{grade}</h2><p><small>Run elapsed</small><strong>{elapsed(data["summary"]["timing"]["campaign_wall_minutes"])}</strong></p></div>
{statement}{pause_panel(data["pause"])}{campaign_progress(data)}
<div class="grid head" aria-hidden="true"><span>Coding agent / harness</span><span>Independent grade</span>
<span>Iterations</span><span>Elapsed</span><span>Tokens used</span></div>{shown}{run_configuration(data)}</section>"""


FOOTNOTES = {
    "Frozen grader": "The acceptance checks pinned before a run. Workers and workflow reviewers cannot see private cases.",
    "Independent grade": "Pass or Fail on the final submitted patch. Each graded candidate counts once. Ungraded marks a started attempt with no determinate grade. A scheduled attempt awaiting dispatch remains pending. Pass rate uses graded candidates.",
    "Reviewer verdict": "The recorded workflow reviewer’s last decision. The independent grade remains authoritative for correctness. Historical runs identify the role that actually ran. Current plans route candidate reviews and audits to Codex.",
    "Iterations": "Accepted worker submissions count the initial patch and each new candidate after repair. The historical four-feature run counts its recorded worker invocations. Tool turns, reviewer messages, and quota continuation alone add no iteration.",
    "Follow-up tests (unscored)": "Later diagnostic checks on retained candidates leave the frozen grade intact. Audit observations are separate from defect totals.",
    "Elapsed": "Harness elapsed sums measured wall time across started attempts, including incomplete attempts. Run elapsed includes campaign gaps and audit time. Audit time and provider quota waits also appear separately. Endpoint time applies only when both matched arms reached the endpoint.",
    "Tokens used": "Measured worker and workflow reviewer usage, including cache traffic where recorded. The historical four-feature run includes its measured skeptical review in both harnesses. Distinct turns from incremental counters and the last cumulative counter per native session are counted once. Audit and controller usage appear outside these totals. Unknown marks missing counters.",
}


REPORT_STYLE = """
:root{color-scheme:light dark;--page:#e7efea;--paper:#fff;--tint:#edf5ef;--ink:#192e27;--muted:#4c6256;--edge:#d4ded7;--good:#16653e;--bad:#993522;--warn:#77521a}
@media(prefers-color-scheme:dark){:root{--page:#14201c;--paper:#162320;--tint:#21332c;--ink:#e2efe7;--muted:#b0c5b9;--edge:#394e42;--good:#97dcb0;--bad:#f4ae9a;--warn:#edc381}}
*{box-sizing:border-box}body{margin:0;background:var(--page);color:var(--ink);font:14px/1.45 Inter,system-ui,sans-serif}
main{width:min(1100px,calc(100% - 2rem));margin:1.4rem auto;background:var(--paper);border:1px solid var(--edge);border-radius:14px;overflow:hidden}
[hidden]{display:none!important}p,h1,h2,h3,h4,dl,dd{margin:0}
header{background:var(--tint);border-bottom:1px solid var(--edge);padding:18px 22px;display:flex;gap:14px;align-items:center;justify-content:space-between;flex-wrap:wrap}
header a{font-size:12px}h1{font-size:24px;letter-spacing:-.04em}header label{display:flex;align-items:center;gap:8px;color:var(--muted)}
select,option{font:inherit;color:var(--ink);background:var(--paper)}select{border:1px solid var(--edge);border-radius:6px;padding:6px 9px;max-width:100%}
section{padding:16px 22px 22px}.meta,small,.head,.muted{color:var(--muted);font-size:12px}
.titleline{display:flex;align-items:baseline;gap:8px 20px;justify-content:space-between;flex-wrap:wrap;margin:4px 0}
.titleline + p,.lede{margin-bottom:.55rem}h2{font-size:20px;letter-spacing:-.025em}
.grid{display:grid;grid-template-columns:minmax(146px,1.6fr) minmax(112px,1.2fr) minmax(50px,.52fr) minmax(76px,.85fr) minmax(76px,.85fr);gap:8px;align-items:center;padding:9px 5px}
.grid>:nth-last-child(-n+3){text-align:right;font-variant-numeric:tabular-nums}.hname{display:flex;align-items:center;gap:7px}
small{display:block}.grid.head{margin-top:18px}.harness,.empty{border-top:1px solid var(--edge)}
summary{cursor:pointer;list-style:none}summary::-webkit-details-marker{display:none}summary:hover,details[open]>summary{background:var(--tint)}
:focus-visible{outline:2px solid var(--good);outline-offset:2px}a{color:var(--good);overflow-wrap:anywhere}
.caret{display:inline-block;font-size:20px;line-height:1}.harness[open]>summary .caret,.attempt[open]>summary .caret{transform:rotate(90deg)}
.empty{color:var(--muted)}.drill{border-left:3px solid var(--edge);margin:5px 0 15px 9px;padding:4px 10px 2px 14px}
h3{font-size:16px}.feature{margin-top:15px}.feature p{margin:4px 0 7px}
.trial-grid{display:grid;grid-template-columns:minmax(60px,.75fr) minmax(130px,1.45fr) minmax(56px,.55fr) minmax(95px,1fr) minmax(52px,.6fr) minmax(75px,.8fr);gap:8px;align-items:center;padding:6px 5px;font-size:12px;font-variant-numeric:tabular-nums}
.trial-grid.followup-grid{grid-template-columns:minmax(60px,.75fr) minmax(100px,1.3fr) minmax(56px,.55fr) minmax(95px,.95fr) minmax(100px,1fr) minmax(52px,.55fr) minmax(75px,.8fr)}
.trial-grid.head,.attempt{border-bottom:1px solid var(--edge)}.attempt .caret{font-size:16px}
.evidence,.caught{padding:8px 12px}.caught{margin:10px 0;background:var(--tint);border-radius:6px}
.positive{color:var(--good)}.negative,.failure{color:var(--bad)}.caution,.finding{color:var(--warn)}
.quota{border-left:3px solid var(--warn);background:var(--tint);padding:12px;margin:10px 0 18px}
.configuration{margin-top:14px}.configuration summary,footer summary{font-weight:600;padding:3px}
.timing{display:flex;flex-wrap:wrap;gap:6px 24px;padding:0;list-style:none}.timing strong{margin-right:5px}
footer{border-top:1px solid var(--edge);padding:12px 22px}footer summary::after{content:" ＋"}footer details[open] summary::after{content:" −"}
dl{display:grid;grid-template-columns:minmax(100px,.5fr) 2fr;gap:8px 16px;padding:10px 0}dt{font-weight:600}code{overflow-wrap:anywhere}
@media(max-width:785px){.head{display:none}.grid,.trial-grid,.trial-grid.followup-grid{grid-template-columns:repeat(3,minmax(0,1fr));gap:7px 10px;padding:9px 5px}.hname{grid-column:1/-1}.grid>:nth-last-child(-n+3){text-align:left}.value::before{content:attr(data-label);display:block;color:var(--muted);font-size:11px}}
@media(max-width:470px){main{width:calc(100% - 1rem);margin:.5rem auto}section,header,footer{padding-inline:12px}.grid,.trial-grid,.trial-grid.followup-grid{grid-template-columns:repeat(2,minmax(0,1fr))}header label{flex-wrap:wrap}dl{grid-template-columns:1fr;gap:4px}dd{margin-bottom:5px}}
"""


def render(data, digest):
    runs = data.get("runs", [data])
    options = "".join(f'<option value="run-{index}"{" selected" if index == 0 else ""}>'
                      f'{("Latest · " if index == 0 and len(runs) > 1 else "")}{display(run["run_label"])}</option>'
                      for index, run in enumerate(runs))
    picker = f'<label for="run-picker">Run <select id="run-picker" autocomplete="off">{options}</select></label>' if len(runs) > 1 else ""
    sections = "".join(render_run(run, index) for index, run in enumerate(runs))
    footnotes = "".join(f'<dt>{label}</dt><dd>{meaning}</dd>' for label, meaning in FOOTNOTES.items())
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>FlightCheck benchmark results</title>
<style>{REPORT_STYLE}</style></head><body><main>
<header><h1>Benchmark results</h1>{picker}<a download href="benchmark-report.json">Download report JSON</a></header>
{sections}
<footer><details><summary>Report footnotes and metric definitions</summary><dl>{footnotes}</dl>
<p class="muted">Report JSON SHA-256 <code>{digest}</code></p></details></footer></main>
<script>
const picker = document.querySelector('#run-picker');
if (picker) {{
    function selectRun() {{
        for (const run of document.querySelectorAll('.run')) {{
            run.hidden = run.id !== picker.value;
        }}
    }}
    picker.addEventListener('change', selectRun);
    selectRun();
}}
</script></body></html>"""


def replace_private(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as temporary:
        staging = Path(temporary.name)
        try:
            temporary.write(data)
            temporary.flush()
            os.fsync(temporary.fileno())
            temporary.close()
            staging.replace(path)
        finally:
            staging.unlink(missing_ok=True)


def write_report_data(data, destination):
    output = Path(destination)
    encoded = (json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()
    html = render(data, sha256(encoded).hexdigest()).encode()
    json_path = output / "benchmark-report.json"
    report_path = output / "benchmark-report.html"
    lock = os.open(output / ".benchmark-report.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lock, "rb+") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        replace_private(json_path, encoded)
        replace_private(report_path, html)
    return {"report": str(report_path), "json": str(json_path)}


def write_report(plan, state, run_dir, **evidence):
    return write_report_data(report_data(plan, state, **evidence), run_dir)


def write_report_collection(paths, output):
    from .transaction import no_links

    paths = [no_links(Path(path).expanduser().absolute()) for path in paths]
    if (Path(output).absolute() / "benchmark-report.json") in paths:
        raise ValueError("Use a separate output directory for the benchmark report collection")
    records = [json.loads(path.read_bytes()) for path in paths]
    if not records or any(record.get("schema") != REPORT_SCHEMA or record.get("scoring_rule") != SCORING_RULE
                          for record in records):
        raise ValueError("Use single-run benchmark JSON reports generated with the current scoring rule")
    identifiers = {(record["plan_sha256"], record["campaign_started_at"]) for record in records}
    if len(identifiers) != len(records):
        raise ValueError("Each benchmark report in a collection must describe a different run")
    records.sort(key=lambda record: record["campaign_started_at"] or 0, reverse=True)
    collection = {"schema": "flightcheck.benchmark-report-collection/v1",
                  "latest_plan_sha256": records[0]["plan_sha256"],
                  "latest_campaign_started_at": records[0]["campaign_started_at"], "runs": records}
    return write_report_data(collection, output)
