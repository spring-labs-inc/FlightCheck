"""Validate and project optional details for the live task card."""

import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

TASK_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
LINK_KINDS = ("epic", "issue", "pr")
CHECK_STATES = ("pending", "running", "passed", "failed", "interrupted", "unavailable")
CI_STATES = ("pending", "running", "passed", "failed", "cancelled", "skipped", "unavailable")
COUNT_NAMES = ("passed", "failed", "errors", "skipped", "warnings")
EVENT_KINDS = ("repair", "rerun", "review")
STAGE_NAMES = (
    "Plan", "Implement", "Cheap Tests", "Interactive UI Approval",
    "Independent Code Review", "Authoritative Gates", "Skeptical Evidence Review",
    "Final Verdict", "PR & Merge",
)
LEGACY_WORKFLOW = "legacy-v1"
CURRENT_WORKFLOW = "ui-after-plan-v1"
CURRENT_STAGE_NAMES = (STAGE_NAMES[0], STAGE_NAMES[3], *STAGE_NAMES[1:3], *STAGE_NAMES[4:])
STAGE_LABELS = {"Interactive UI Approval": "UI Approval", "Independent Code Review": "Code Review",
                "Skeptical Evidence Review": "Evidence Review"}
STAGE_STATES = ("completed", "current", "skipped", "pending")
REVIEW_STAGES = {"code_review": "Independent Code Review", "evidence_review": "Skeptical Evidence Review"}


def review_policy(value):
    names = {"code_review", "detailed_evidence", "evidence_review"}
    if not isinstance(value, dict) or value.keys() != names or any(type(flag) is not bool for flag in value.values()):
        raise ValueError("Expected the three captured review policy flags")
    if value["evidence_review"] and not value["detailed_evidence"]:
        raise ValueError("EVIDENCE review requires detailed evidence collection")
    return dict(value)


def task_id(value):
    if not isinstance(value, str) or not TASK_ID.fullmatch(value):
        raise ValueError("Invalid task ID")
    return value


def short_text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 500:
        raise ValueError("Expected a short, nonempty status field")
    return value


def choice(value, options):
    if value not in options:
        raise ValueError(f"Expected one of: {', '.join(options)}")
    return value


def https_url(value):
    value = short_text(value)
    if any(char.isspace() or ord(char) < 32 or char == "\\" for char in value):
        raise ValueError("Invalid status link")
    url = urlsplit(value)
    if url.scheme != "https" or not url.hostname or url.username is not None or url.query:
        raise ValueError("Status links must use HTTPS without credentials or query parameters")
    # Accessing port also rejects invalid and out-of-range ports.
    if url.port == 0:
        raise ValueError("Invalid status link port")
    return value


def timestamp(value):
    observed = datetime.fromisoformat(short_text(value).replace("Z", "+00:00"))
    if observed.tzinfo is None:
        raise ValueError("Status observation times require a timezone")
    try:
        return observed.astimezone(timezone.utc).isoformat(timespec="milliseconds")
    except OverflowError as error:
        raise ValueError("Invalid status observation time") from error


def work_status(value):
    """A curated work observation, independent of tracker OPEN/CLOSED metadata."""
    if not isinstance(value, dict):
        raise ValueError("Expected a recorded Work Link status")
    state = choice(value.get("state"), ("active", "completed", "pending", "unknown"))
    basis = choice(value.get("basis"), ("started", "accepted", "merged", "not_started", "unknown"))
    return {"state": state, "basis": basis, "candidate": short_text(value.get("candidate")),
            "observed_at": timestamp(value.get("observed_at")), "stale": bool(value.get("stale", False))}


def execution_identity(value):
    if not isinstance(value, dict):
        raise ValueError("Expected recorded execution identity")
    result = {"state": choice(value.get("state"), ("verified", "unverified", "unknown", "mismatch", "stale")),
              "candidate": short_text(value.get("candidate"))}
    for key in ("path", "branch", "commit", "host", "reason"):
        if value.get(key) is not None:
            text = value[key]
            if not isinstance(text, str) or not text or len(text) > (4096 if key == "path" else 500) or any(ord(c) < 32 for c in text):
                raise ValueError("Invalid execution identity field")
            result[key] = text
    if "path" in result and not result["path"].startswith("/"):
        raise ValueError("Execution identity needs its authorized absolute path")
    if "kind" in value:
        result["kind"] = choice(value["kind"], ("worktree", "checkout"))
    result["historical"] = value.get("historical") is True
    return result


def link(row, task=None, candidate=None):
    result = {
        "kind": choice(row.get("kind"), LINK_KINDS),
        "label": short_text(row.get("label")),
        "url": https_url(row.get("url")),
    }
    for field in ("created_at", "updated_at"):
        if row.get(field) is not None:
            result[field] = timestamp(row[field])
    for field in ("title", "description"):
        if row.get(field) not in (None, ""):
            result[field] = short_text(row[field])
    if result["kind"] == "issue" and row.get("flight") is not None:
        result["flight"] = task_id(row["flight"])
    if result["kind"] == "epic" and row.get("epic_role") is not None:
        result["epic_role"] = choice(row["epic_role"], ("implementation_parent", "implementation_context", "roadmap_context", "implementation_epic"))
    if "work_status" in row:
        result["work_status"] = work_status(row["work_status"])
    if 'metadata' in row:
        from link_metadata import normalize
        result['metadata'] = row['metadata']
        return normalize(result, task, candidate)
    # Legacy/minimal records retain their shape. Normal flight publication
    # prepares explicit metadata before reaching this pure projection.
    return result


def tracked_flight(value):
    if not isinstance(value, dict):
        raise ValueError("Expected a tracked flight observation")
    candidate = short_text(value.get("candidate"))
    result = {"candidate": candidate}
    if value.get("stage") is not None:
        stage = choice(value["stage"], STAGE_NAMES)
        if value.get("stage_candidate") == candidate:
            result.update(stage=stage, stage_candidate=candidate)
    return result


def issue_stages(snapshot):
    """Project current stages for flights explicitly linked to issues."""
    current = {flight: record.get("stage") for flight, record in snapshot.get("tracked_flights", {}).items()}
    main_stages = snapshot.get("stages", {}) if snapshot["candidate"] else {}
    current[snapshot["task"]] = next((name for name, state in main_stages.items() if state == "current"), None)

    issues = {}
    for row in snapshot.get("links", []):
        flight = row.get("flight")
        if current.get(flight):
            issues.setdefault(flight, set()).add(row["url"])
    return {flight: {"stage": current[flight], "shared": len(urls) > 1} for flight, urls in issues.items()}


def observation(row, states):
    stale = row.get("stale", False)
    if type(stale) is not bool:
        raise ValueError("Expected a boolean for stale status")
    result = {
        "name": short_text(row.get("name")),
        "state": choice(row.get("state"), states),
        "candidate": short_text(row.get("candidate")),
        "observed_at": timestamp(row.get("observed_at")),
        "stale": stale,
    }
    if row.get("updated_at") is not None:
        result["updated_at"] = timestamp(row["updated_at"])
    return result


def check(row):
    result = observation(row, CHECK_STATES)
    if row.get("reason") is not None:
        result["reason"] = short_text(row["reason"])
    counts = row.get("counts", {})
    if not isinstance(counts, dict) or any(
        key not in COUNT_NAMES or type(value) is not int or value < 0
        for key, value in counts.items()
    ):
        raise ValueError("Check counts must be known, nonnegative integers")
    return {**result, "counts": counts}


def ci_run(row):
    result = observation(row, CI_STATES)
    attempt = row.get("attempt")
    if attempt is not None and (type(attempt) is not int or attempt < 1):
        raise ValueError("CI attempt must be a positive integer")
    return {
        **result,
        "kind": choice(row.get("kind"), ("pr", "post-merge")),
        "commit": short_text(row.get("commit")),
        "url": https_url(row["url"]) if row.get("url") is not None else None,
        "attempt": attempt,
    }


def event(row):
    return {
        "id": short_text(row.get("id")),
        "kind": choice(row.get("kind"), EVENT_KINDS),
        "candidate": short_text(row.get("candidate")),
        "observed_at": timestamp(row.get("observed_at")),
        "summary": short_text(row.get("summary")),
    }


def rows(value, convert):
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise ValueError("Expected a list of status objects")
    return [convert(row) for row in value]


def stage_order(version=LEGACY_WORKFLOW):
    if version not in (LEGACY_WORKFLOW, CURRENT_WORKFLOW):
        raise ValueError("Unknown captured workflow_version")
    return CURRENT_STAGE_NAMES if version == CURRENT_WORKFLOW else STAGE_NAMES


def stages(value, version=LEGACY_WORKFLOW, policy=None, historical=()):
    if not isinstance(value, dict) or value.keys() - set(STAGE_NAMES):
        raise ValueError("Expected FlightCheck workflow stage names")
    result = {name: choice(value.get(name, "pending"), STAGE_STATES) for name in stage_order(version)}
    for flag, stage in REVIEW_STAGES.items():
        if policy is not None and not policy[flag] and not (stage in historical and result[stage] == "completed"):
            result[stage] = "skipped"
    if sum(state == "current" for state in result.values()) > 1:
        raise ValueError("Only one workflow stage can be current")
    active = False
    for name, state in result.items():
        if active and state == "completed":
            result[name] = "pending"
        active = active or state == "current"
    return result


def latest_activity(row):
    clocks = [row.get(field, "") for field in ("observed_at", "updated_at", "created_at")]
    clocks.append((row.get("work_status") or {}).get("observed_at") or "")
    return max(clocks)


def newest_first(items):
    return sorted(items, key=latest_activity, reverse=True)


def normalize_details(data):
    result = {}
    if "workflow_version" in data:
        stage_order(data["workflow_version"])
        result["workflow_version"] = data["workflow_version"]
    if "review_policy" in data:
        result["review_policy"] = review_policy(data["review_policy"])
    if "review_policy_revision" in data:
        token = data["review_policy_revision"]
        if not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{64}", token):
            raise ValueError("Invalid effective review policy revision")
        result["review_policy_revision"] = token
    if "check_plan" in data:
        plan = data["check_plan"]
        if not isinstance(plan, list) or any(not isinstance(name, str) for name in plan):
            raise ValueError("check_plan must list applicable check names")
        result["check_plan"] = [short_text(name) for name in plan]
        if len(set(plan)) != len(plan):
            raise ValueError("check_plan names must be unique")
    if "checks_unavailable" in data:
        result["checks_unavailable"] = short_text(data["checks_unavailable"])
    if "work_links_notice" in data:
        reason = data["work_links_notice"]
        result["work_links_notice"] = short_text(reason) if reason is not None else None
    if "links_unavailable" in data:
        missing = data["links_unavailable"]
        if not isinstance(missing, dict) or missing.keys() - {"issue", "pr"}:
            raise ValueError("links_unavailable must explain missing issue/PR links")
        result["links_unavailable"] = {kind: short_text(reason) for kind, reason in missing.items()}
    if "execution" in data:
        result["execution"] = execution_identity(data["execution"])
    for key in ("branch", "worktree"):
        if data.get(key) is not None:
            result[key] = short_text(data[key])
    historical = data.get("historical_review_stages", [])
    if not isinstance(historical, list) or not set(historical) <= set(REVIEW_STAGES.values()):
        raise ValueError("Invalid historical review stage record")
    if historical:
        result["historical_review_stages"] = list(historical)
    if "stages" in data:
        result["stages"] = stages(data["stages"], data.get("workflow_version", LEGACY_WORKFLOW), result.get("review_policy"), historical)
        declared = data.get("stages_declared", list(data["stages"]))
        if not isinstance(declared, list) or any(name not in STAGE_NAMES for name in declared):
            raise ValueError("Expected declared FlightCheck stages")
        # A retained declaration cannot fill a stage removed from the snapshot.
        result["stages_declared"] = [name for name in declared if name in data["stages"]]
    if "stage_updated_at" in data:
        times = data["stage_updated_at"]
        if not isinstance(times, dict) or times.keys() - set(STAGE_NAMES):
            raise ValueError("Expected timestamps for FlightCheck workflow stages")
        result["stage_updated_at"] = {name: timestamp(value) for name, value in times.items()}
    if "tracked_flights" in data:
        flights = data["tracked_flights"]
        if not isinstance(flights, dict):
            raise ValueError("Expected a map of tracked flight observations")
        result["tracked_flights"] = {task_id(flight): tracked_flight(record) for flight, record in flights.items()}
    if "links" in data:
        result["links"] = newest_first(rows(data["links"], lambda row: link(row, data.get("task"), data.get("candidate"))))
    for key, convert in (("checks", check), ("ci", ci_run), ("history", event)):
        if key in data:
            result[key] = newest_first(rows(data[key], convert))
    return result


def update_details(previous, details, candidate, verified_policy_revision=None):
    """Apply explicit section updates and append only new, recorded events."""
    if not isinstance(details, dict) or details.keys() - {
        "branch", "worktree", "execution", "links", "checks", "ci", "events", "stages", "stage_updated_at", "tracked_flights",
        "check_plan", "checks_unavailable", "links_unavailable", "work_links_notice",
        "workflow_version", "review_policy", "review_policy_revision",
    }:
        raise ValueError("Expected a details object with supported task status fields")
    version = previous.get("workflow_version", LEGACY_WORKFLOW) if previous else details.get("workflow_version", CURRENT_WORKFLOW)
    if previous and details.get("workflow_version", version) != version:
        raise ValueError("Captured workflow order cannot change during a flight")
    policy_changed = "review_policy" in previous and "review_policy" in details and details["review_policy"] != previous["review_policy"]
    revised = (details.get("review_policy_revision") is not None
               and details.get("review_policy_revision") != previous.get("review_policy_revision"))
    if policy_changed or revised:
        if verified_policy_revision is None or details.get("review_policy_revision") != verified_policy_revision:
            raise ValueError("Changing card policy requires the verified flight policy revision")
    # Missing-version saved snapshots retain their exact legacy representation.
    selected = dict(details)
    if "review_policy" in previous:
        selected.setdefault("review_policy", previous["review_policy"])
    if not previous or "workflow_version" in previous:
        selected["workflow_version"] = version
    historical = set(previous.get("historical_review_stages", []))
    if revised:
        for flag, stage in REVIEW_STAGES.items():
            if not details.get("review_policy", previous.get("review_policy", {})).get(flag, True) and previous.get("stages", {}).get(stage) == "completed":
                historical.add(stage)
    if historical:
        selected["historical_review_stages"] = sorted(historical)
    update = normalize_details(selected)
    result = normalize_details(previous)
    if "branch" in details or "worktree" in details:
        result.pop("branch", None)
        result.pop("worktree", None)
    result.update(update)
    if revised and "stages" not in update and "stages" in result:
        # Preserve completed stages as observed. An enabled previously skipped
        # reviewer is pending again; subsequent publication routes the next stage.
        updated_stages = dict(result["stages"])
        for flag, stage in REVIEW_STAGES.items():
            if not result["review_policy"][flag] and updated_stages[stage] != "completed":
                updated_stages[stage] = "skipped"
            elif result["review_policy"][flag] and not previous.get("review_policy", {}).get(flag, True) and updated_stages[stage] == "skipped":
                updated_stages[stage] = "pending"
        if updated_stages.get("Final Verdict") == "completed" and updated_stages.get("PR & Merge") != "completed":
            for stage in stage_order(version):
                if updated_stages[stage] == "current":
                    updated_stages[stage] = "pending"
            updated_stages["Final Verdict"] = "current"
            updated_stages["PR & Merge"] = "pending"
        result["stages"] = stages(updated_stages, version, result["review_policy"], historical)
    if update.get("check_plan") and "checks_unavailable" not in update:
        result.pop("checks_unavailable", None)
    now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    if "stages" in update or "stage_updated_at" in update:
        times = {**previous.get("stage_updated_at", {}), **update.get("stage_updated_at", {})}
        for name, state in update.get("stages", {}).items():
            before = previous.get("stages", {}).get(name, "pending")
            if state != before and name not in update.get("stage_updated_at", {}):
                times[name] = now
        result["stage_updated_at"] = times
    if previous.get("candidate") != candidate and "stages" not in update:
        result.pop("stages", None)
        result.pop("stages_declared", None)
        result.pop("stage_updated_at", None)
    identities = {"links": ("kind", "url"), "checks": ("name", "candidate"),
                  "ci": ("kind", "name", "candidate", "commit", "attempt")}
    for key, fields in identities.items():
        prior = {tuple(row.get(field) for field in fields): row for row in previous.get(key, [])}
        for row in update.get(key, []):
            before = prior.get(tuple(row.get(field) for field in fields))
            if not before or "updated_at" in row:
                continue
            ignored = {"created_at", "updated_at", "observed_at"}
            content = {name: value for name, value in row.items() if name not in ignored}
            old_content = {name: value for name, value in before.items() if name not in ignored}
            if content != old_content and row.get("observed_at", "") <= before.get("observed_at", ""):
                row["updated_at"] = now
            elif "updated_at" in before:
                row["updated_at"] = before["updated_at"]
    for key in ("checks", "ci"):
        if key in result:
            for row in result[key]:
                if row["candidate"] != candidate or (key not in update and previous.get("candidate") != candidate):
                    row["stale"] = True
    if "events" in details:
        history = {row["id"]: row for row in result.get("history", [])}
        for row in rows(details["events"], event):
            if row["id"] in history and history[row["id"]] != row:
                raise ValueError("An existing history event cannot change")
            history[row["id"]] = row
        result["history"] = list(history.values())
    return normalize_details(result)
