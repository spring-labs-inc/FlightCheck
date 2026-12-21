"""Private, observational flight measurements, independent of acceptance evidence.

The recorder and reviewer records remain authoritative. This module reads their
small metadata files and records native usage observations without running a
check, reviewer, provider request or evidence collection job.
"""

import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import socket
import stat
import sys
import tempfile
import time
import uuid

EVENTS = "flight-metrics-events.jsonl"
SUMMARY = "flight-metrics.json"
ROLES = ("controller", "worker", "CODE", "EVIDENCE")
COUNTERS = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens",
            "output_tokens", "reasoning_output_tokens")
CATEGORIES = ("implementation", "required_check", "requested_check", "optional_collection",
              "review", "access_probe", "review_processing", "repair_requalification",
              "wait", "controller")


def read_json(path):
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise ValueError("Metrics may not follow linked metadata")
    return json.loads(path.read_bytes())


def private_root(path):
    # Match the shared evidence-directory contract for explicit paths (for
    # example the standard /tmp alias on macOS). Internal metadata reads
    # beneath the resolved directory still reject linked files.
    root = Path(path).resolve(strict=True)
    info = root.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("Metrics require an owner-only evidence directory")
    return root


def append_event(root, event):
    flags = os.O_CREAT | os.O_APPEND | os.O_RDWR | os.O_NOFOLLOW
    descriptor = os.open(root / EVENTS, flags, 0o600)
    with os.fdopen(descriptor, "a+") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("Metrics event history must be private")
        fcntl.flock(stream, fcntl.LOCK_EX)
        end = os.fstat(stream.fileno()).st_size
        if end and os.pread(stream.fileno(), 1, end - 1) != b"\n":
            # An interrupted append remains in the history. Keep the next
            # complete event distinct without rewriting the partial bytes.
            stream.write("\n")
        stream.write(json.dumps(event, sort_keys=True, allow_nan=False) + "\n")
        stream.flush()


def events(root, failures):
    path = root / EVENTS
    if not path.exists():
        return []
    if path.is_symlink():
        raise ValueError("Metrics event history may not be a link")
    with path.open() as stream:
        fcntl.flock(stream, fcntl.LOCK_SH)
        rows = []
        for ordinal, line in enumerate(stream, 1):
            if line.strip():
                try:
                    row = json.loads(line)
                    if not isinstance(row, dict):
                        raise ValueError("Expected metrics event object")
                    rows.append(row)
                except ValueError:
                    failures.append(f"{EVENTS}:{ordinal}")
        return rows


def timestamp(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < 1e12:
        return float(value)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is not None:
                return parsed.timestamp()
        except ValueError:
            pass
    return None


def interval(start, end):
    start, end = timestamp(start), timestamp(end)
    return (start, end) if start is not None and end is not None and end >= start else None


def union_seconds(spans):
    total = 0.0
    previous = None
    for start, end in sorted(spans):
        if previous is not None and start <= previous:
            total += max(0, end - previous)
            previous = max(previous, end)
        else:
            total += end - start
            previous = end
    return round(total, 3)


def native_counter(value):
    return value if type(value) is int and value >= 0 else None


def usage_values(value, client):
    fields = {"input_tokens": "input_tokens", "output_tokens": "output_tokens",
              "reasoning_output_tokens": "reasoning_output_tokens",
              "cached_input_tokens": ("cache_read_input_tokens" if client == "claude"
                                      else "cached_input_tokens"),
              "cache_write_input_tokens": ("cache_creation_input_tokens" if client == "claude"
                                           else "cache_write_input_tokens")}
    return {key: native_counter(value.get(native)) for key, native in fields.items()}


def sum_counters(samples):
    return {key: (sum(sample[key] for sample in samples)
                  if samples and all(sample.get(key) is not None for sample in samples) else None)
            for key in COUNTERS}


def native_usage(path, client, expected_session=None):
    """Extract only usage and native identity metadata from the supplied transcript."""
    source = hashlib.sha256()
    cumulative, incremental, incremental_signatures = [], [], []
    sessions, models, efforts = set(), set(), set()
    invalid_lines = 0
    fork_parent = fork_started = None
    with Path(path).open("rb") as stream:
        for raw in stream:
            source.update(raw)
            try:
                row = json.loads(raw)
            except (ValueError, UnicodeError):
                invalid_lines += 1
                continue
            if not isinstance(row, dict):
                continue
            payload = row.get("payload") or {}
            if not isinstance(payload, dict):
                payload = {}
            kind = row.get("type")
            if client == "codex":
                if kind == "thread.started":
                    sessions.add(row.get("thread_id"))
                elif kind == "session_meta":
                    identity = payload.get("id")
                    if (not sessions and identity and identity == expected_session
                            and payload.get("forked_from_id") == payload.get("parent_thread_id")
                            and payload.get("forked_from_id") and
                            isinstance(payload.get("subagent_history_start_ordinal"), int)
                            and timestamp(row.get("timestamp")) is not None):
                        fork_parent = payload["forked_from_id"]
                        fork_started = timestamp(row.get("timestamp"))
                    # Codex fork rollouts embed the parent's history metadata.
                    # Only its explicitly identified parent can be excluded.
                    if identity != fork_parent or not fork_parent:
                        sessions.add(identity)
                elif kind == "turn_context":
                    observed = timestamp(row.get("timestamp"))
                    if fork_started is None or observed is not None and observed > fork_started:
                        models.add(payload.get("model"))
                        collaboration = payload.get("collaboration_mode")
                        settings = collaboration.get("settings") if isinstance(collaboration, dict) else None
                        efforts.add(payload.get("effort") or payload.get("reasoning_effort") or
                                    (settings.get("reasoning_effort") if isinstance(settings, dict) else None))
                elif kind == "turn.completed" and isinstance(row.get("usage"), dict):
                    observed = timestamp(row.get("timestamp"))
                    if fork_started is None or observed is not None and observed > fork_started:
                        incremental.append(usage_values(row["usage"], client))
                        incremental_signatures.append(hashlib.sha256(raw).hexdigest())
                elif kind == "event_msg" and payload.get("type") == "token_count":
                    info = payload.get("info")
                    total = info.get("total_token_usage") if isinstance(info, dict) else None
                    observed = timestamp(row.get("timestamp"))
                    if isinstance(total, dict) and (fork_started is None or observed is not None and observed > fork_started):
                        cumulative.append(usage_values(total, client))
            elif client == "claude":
                if kind in ("system", "result"):
                    sessions.add(row.get("session_id"))
                    models.add(row.get("model"))
                    efforts.add(row.get("effort"))
                if kind == "result" and isinstance(row.get("usage"), dict):
                    incremental.append(usage_values(row["usage"], client))
                    incremental_signatures.append(hashlib.sha256(raw).hexdigest())
    sessions.discard(None)
    if len(sessions) > 1 or (expected_session and sessions and expected_session not in sessions):
        raise ValueError("Native usage source belongs to a different or mixed session")
    session = next(iter(sessions), expected_session)
    # One cumulative rollout may expose both per-turn and cumulative counters.
    # Use its cumulative counter once and do not add per-turn counts to it.
    model = sorted(value for value in models if isinstance(value, str) and value)
    effort = sorted(value for value in efforts if isinstance(value, str) and value)
    noncomparable = any(
        current[key] is not None and prior[key] is not None and current[key] < prior[key]
        for prior, current in zip(cumulative, cumulative[1:]) for key in COUNTERS
    )
    # A Claude stream represents one invocation; multiple terminal records
    # without separate invocation identities are ambiguous.
    noncomparable = noncomparable or (client == "claude" and len(incremental) > 1)
    mode = "cumulative" if cumulative else "incremental" if incremental else "unavailable"
    counters = cumulative[-1] if cumulative else sum_counters(incremental)
    if noncomparable:
        counters = dict.fromkeys(COUNTERS)
    return {"session": session, "session_verified": bool(sessions), "model": model,
            "effort": effort, "counter_mode": mode, "counters": counters,
            "noncomparable": noncomparable, "unparsed_lines": invalid_lines,
            "inherited_context": bool(fork_parent),
            "incremental_signatures": incremental_signatures,
            "source_sha256": source.hexdigest()}


def incremental_usage(rows):
    """Use the newest append-only snapshot of each observed native log.

    Distinct logs with overlapping turn signatures may be overlapping copies.
    Without an independent turn identity, do not report their sum as observed.
    """
    by_source = defaultdict(list)
    for row in rows:
        by_source[row.get("source") or row.get("id") or row["source_sha256"]].append(row)
    latest = []
    uncertain = False
    for snapshots in by_source.values():
        snapshots.sort(key=lambda row: row["observed_at"])
        for old, new in zip(snapshots, snapshots[1:]):
            previous = old.get("incremental_signatures")
            current = new.get("incremental_signatures")
            if not previous or not current or current[:len(previous)] != previous:
                uncertain = True
        latest.append(snapshots[-1])
    seen = set()
    for row in latest:
        signatures = set(row.get("incremental_signatures") or [])
        if len(latest) > 1 and (not signatures or signatures & seen):
            uncertain = True
        seen.update(signatures)
    return sum_counters([row["counters"] for row in latest]), uncertain


def session_usage(observations):
    """Return per-role usage without counting cumulative resumes or copies twice."""
    groups = defaultdict(list)
    for row in observations:
        if row.get("session") and row.get("session_verified"):
            groups[(row["client"], row["session"])].append(row)
    by_role = {role: {"sessions": [], "counters": dict.fromkeys(COUNTERS),
                      "partial": True} for role in ROLES}
    for (client, session), rows in groups.items():
        roles = {row["role"] for row in rows}
        if len(roles) != 1:
            # Shared session counters cannot be apportioned between roles.
            for role in roles:
                by_role[role]["sessions"].append({"client": client, "session": session,
                    "counters": dict.fromkeys(COUNTERS), "status": "shared-role-unattributed"})
            continue
        role = next(iter(roles))
        unique = {row["source_sha256"]: row for row in rows}
        rows = list(unique.values())
        cumulative = [row for row in rows if row["counter_mode"] == "cumulative"]
        unsuitable = any(row.get("noncomparable") for row in rows)
        if cumulative:
            # Native cumulative counters describe the same session across resumed
            # snapshots. Select the newest observation, check monotonicity.
            consecutive = sorted(cumulative, key=lambda row: row["observed_at"])
            values = consecutive[-1]["counters"]
            unsuitable = unsuitable or any(
                old["counters"][key] is not None and new["counters"][key] is not None
                and old["counters"][key] > new["counters"][key]
                for old, new in zip(consecutive, consecutive[1:]) for key in COUNTERS)
            # A cumulative snapshot may already include incremental logs.
            unsuitable = unsuitable or len(cumulative) != len(rows)
        else:
            values, overlap_uncertain = incremental_usage(rows)
            unsuitable = unsuitable or overlap_uncertain
        if unsuitable:
            values = dict.fromkeys(COUNTERS)
        status = ("noncomparable" if unsuitable else "observed"
                  if any(value is not None for value in values.values()) else "unavailable")
        by_role[role]["sessions"].append({"client": client, "session": session,
            "counter_mode": "cumulative" if cumulative else "incremental",
            "cumulative_scope_uncertain": bool(cumulative),
            "counters": values, "status": status})
    for role, summary in by_role.items():
        summaries = summary["sessions"]
        summary["counters"] = sum_counters([row["counters"] for row in summaries])
        summary["partial"] = (not summaries or any(event["role"] == role and not
                              event.get("session_verified") for event in observations)
                              or any(value is None for value in summary["counters"].values()))
    return by_role


def association(task):
    binding = task.get("checkout_binding")
    if not isinstance(binding, dict):
        return {}
    try:
        from flight_associations import Registry
        return Registry(binding["registry"]).get(binding["flight"]) or {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def policy_history(task, record):
    from project_config import normalize_review_policy, original_review_policy, review_policy_state
    original = original_review_policy(record) if record else normalize_review_policy(task.get("review_policy"))
    revisions = record.get("review_policy_revisions", [])
    effective = review_policy_state(record)["policy"] if record else original
    return {"original": original, "effective": effective,
            "revisions": [{key: item.get(key) for key in
                           ("revision", "from_revision", "before", "policy", "effective_at", "boundary")}
                          for item in revisions],
            "pending": bool(record.get("pending_review_policy"))}


def check_attempts(root, task, failures):
    required = {gate["request"]["scope"]: gate["id"] for gate in task.get("gates", [])}
    requested = {item.get("gate") for item in task.get("request_checks", {}).values()}
    jobs_path = root / "governing-evidence.json"
    jobs = read_json(jobs_path).get("jobs", {}) if jobs_path.is_file() else {}
    rows = []
    # Never recurse into reports, artifacts or an arbitrary project directory.
    paths = sorted(root.glob("check-*/run.json")) + sorted(root.glob("preflight/check-*/run.json"))
    for path in paths:
        try:
            receipt = read_json(path)
            scope = receipt.get("coverage", {}).get("requested")
            gate = required.get(scope)
            job = jobs.get(receipt.get("governing_job"), {})
            category = ("preflight" if path.parent.parent.name == "preflight" else
                        "requested_check" if gate and gate in requested else
                        "required_check" if gate else
                        "optional_collection" if job and not job.get("gate") else "unclassified_check")
            status = receipt.get("status", "unknown")
            if status == "finished":
                status = "passed" if receipt.get("exit_code") == 0 else "failed"
            rows.append({"receipt": str(path.relative_to(root)), "candidate": receipt.get("candidate"),
                         "scope": scope, "gate": gate, "category": category, "status": status,
                         "owner": receipt.get("owner"), "exit_code": receipt.get("exit_code"),
                         "started_at": receipt.get("started_at"), "finished_at": receipt.get("finished_at"),
                         "reported": receipt.get("coverage", {}).get("reported", {}),
                         "policy": receipt.get("checkout_context", {}).get("review_policy")})
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            failures.append(str(path.relative_to(root)))
    for path in sorted(root.glob("reuse-*/reuse.json")):
        try:
            receipt = read_json(path)
            rows.append({"receipt": str(path.relative_to(root)), "candidate": receipt.get("candidate"),
                         "gate": receipt.get("gate"), "category": "reuse", "status": "reused",
                         "source_run_id": receipt.get("source_run_id")})
        except (OSError, ValueError, TypeError, AttributeError):
            failures.append(str(path.relative_to(root)))
    return rows


def review_measurements(root, failures):
    reviews, findings, requests = [], {}, {}
    paths = sorted((root / "reviews").glob("*.json"), key=lambda path: path.lstat().st_mtime)
    for path in paths:
        try:
            review = read_json(path)
            role, verdict = review["role"], review["verdict"]
            reviews.append({"record": str(path.relative_to(root)), "role": role, "verdict": verdict,
                            "candidate": review.get("candidate"), "phase": review.get("phase")})
            for item in review.get("findings", []):
                key = (item["kind"], item["id"])
                findings.setdefault(key, {"kind": item["kind"], "id": item["id"], "role": role})
            for request in review.get("test_requests", []):
                requests.setdefault(request["id"], {"id": request["id"], "role": role})
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            failures.append(str(path.relative_to(root)))
    return reviews, list(findings.values()), list(requests.values())


def admissions(root, failures):
    """Read the native-dispatch reservation history, including interruptions."""
    records = {}
    paths = sorted((root / "review-admissions").glob("*.json"))
    current = root / "review-admission.json"
    if current.exists():
        paths.append(current)
    for path in paths:
        try:
            row = read_json(path)
            key = tuple(row[name] for name in
                        ("candidate", "role", "phase", "started_at", "decision_basis_sha256"))
            records[key] = {**{name: row.get(name) for name in ("role", "phase", "candidate", "state",
                "started_at", "finished_at", "review_policy_revision")},
                "record": str(path.relative_to(root)), "category": "review"}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            failures.append(str(path.relative_to(root)))
    return list(records.values())


def measurements(root, task):
    failures = []
    retained = events(root, failures)
    record = association(task)
    policy = policy_history(task, record)
    attempts = check_attempts(root, task, failures)
    reviews, findings, requests = review_measurements(root, failures)
    dispatched = admissions(root, failures)
    native_by_source = {}
    for event in retained:
        if event.get("kind") == "native":
            identity = (event.get("source_sha256") or event["id"], event["role"], event["category"])
            native_by_source[identity] = event
    native = list(native_by_source.values())
    operations = [event for event in retained if event.get("kind") == "handoff"]
    native_reviews = [row for row in native if row["category"] == "review"]
    # When the original native timing is available, prefer it to the dispatch
    # interval (which also includes controller processing or waiting).
    admission_intervals = []
    for row in dispatched:
        span = interval(row["started_at"], row["finished_at"])
        observed = [interval(item.get("started_at"), item.get("finished_at")) for item in native_reviews
                    if (item["role"], item["candidate"]) == (row["role"], row["candidate"])]
        if span and not any(value and span[0] <= value[0] <= value[1] <= span[1] for value in observed):
            admission_intervals.append(row)
    spans = defaultdict(list)
    unattributed = []
    for row in operations + native + attempts + admission_intervals:
        category = row.get("category")
        timing = interval(row.get("started_at"), row.get("finished_at"))
        if timing and category == "preflight" and not any(
                event.get("operation") == "preflight" for event in operations):
            spans["controller"].append(timing)
        elif timing and category not in ("preflight", "reuse"):
            if category in CATEGORIES:
                spans[category].append(timing)
            else:
                unattributed.append(timing)
    all_spans = [span for entries in spans.values() for span in entries] + unattributed
    start = min((span[0] for span in all_spans), default=None)
    end = max((span[1] for span in all_spans), default=None)
    # An observation can establish elapsed wall time even when its work
    # interval is unknown; do not attribute that time to a work category.
    for row in native:
        observed = timestamp(row.get("observed_at"))
        if observed is not None:
            end = observed if end is None else max(end, observed)
    # The verified start event is a better elapsed-time anchor when available.
    work = record.get("status_sync", {}).get("card_work", {})
    for row in work.values():
        if isinstance(row, dict):
            observed = timestamp(row.get("observed_at")) if row.get("state") == "started" else None
            if observed is not None:
                start = observed if start is None else min(start, observed)
    busy = union_seconds(all_spans)
    elapsed = None if start is None or end is None else round(end - start, 3)
    role_usage = session_usage(native)
    for role in ("CODE", "EVIDENCE"):
        flag = "code_review" if role == "CODE" else "evidence_review"
        role_usage[role]["currently_enabled"] = policy["effective"][flag]
        ever_enabled = policy["original"][flag] or any(event["policy"][flag] for event in policy["revisions"])
        if not ever_enabled and not role_usage[role]["sessions"]:
            role_usage[role]["status"] = "skipped"
    distinct_reviews = Counter(row["role"] for row in reviews)
    return {"schema": 1, "scope": task.get("scope"), "candidate": task.get("candidate"),
            "flight": record.get("flight"), "host": socket.gethostname(), "native_client": record.get("client", {}).get("name"),
            "policy": policy, "native_workload": [{"id": gate["id"], "scope": gate["request"]["scope"]}
                                                   for gate in task.get("gates", [])],
            "time": {"observed_start": start, "observed_end": end, "elapsed_seconds": elapsed,
                     "observed_work_union_seconds": busy,
                     "summed_work_seconds": {category: round(sum(b-a for a,b in spans[category]), 3)
                                             for category in CATEGORIES},
                     "unclassified_work_seconds": union_seconds(unattributed),
                     "unattributed_elapsed_seconds": None if elapsed is None else max(0, round(elapsed-busy, 3)),
                     "attribution": "Observed intervals; overlapping work is unioned for wall time. Missing intervals are unknown."},
            "usage": role_usage,
            "usage_records": native,
            "operations": {"handoff": dict(Counter(row["operation"] for row in operations)),
                           "failed_handoff_attempts": sum(row["outcome"] != "completed" for row in operations),
                           "optional_evidence_commands": sum(row["category"] == "optional_collection" for row in operations),
                           "required_check_attempts": sum(row["category"] == "required_check" for row in attempts),
                           "requested_check_attempts": sum(row["category"] == "requested_check" for row in attempts),
                           "check_attempt_outcomes": dict(Counter(row["status"] for row in attempts)),
                           "review_judgments": dict(distinct_reviews),
                           "review_dispatches": dict(Counter(row["role"] for row in dispatched)),
                           "review_dispatch_outcomes": dict(Counter(row["state"] for row in dispatched)),
                           "observed_review_invocations": dict(Counter(row["role"] for row in native_reviews)),
                           "revise_judgments": sum(row["verdict"] == "REVISE" for row in reviews),
                           "observed_repair_iterations": len({row.get("cycle") or row["id"] for row in native
                                                             if row["category"] == "repair_requalification"}),
                           "candidate_renewals": sum(row["operation"] == "refresh" and
                               row.get("prior_candidate") != row.get("candidate") for row in operations),
                           "native_attempt_outcomes": dict(Counter(row.get("outcome", "unknown") for row in native)),
                           "noncomparable_native_attempts": sum(bool(row.get("noncomparable")) for row in native)},
            "checks": attempts, "review_admissions": dispatched, "reviews": reviews,
            "findings": findings, "additional_requests": requests,
            "unreadable_metadata": failures,
            "limits": ["Native counters are reported as supplied; Codex input may include cache traffic and reasoning may be a subset of output.",
                       "Cumulative session counters can include other work; no billed cost is inferred.",
                       "Counts of retained judgments are distinct from invocation observations; absent counters and time attribution are unknown.",
                       "When native review timing is absent the dispatch-to-reconciliation interval may include wait and controller work.",
                       "Measurements are informational and never acceptance or governing proof."]}


def write_summary(root, task):
    value = measurements(root, task)
    descriptor, name = tempfile.mkstemp(prefix=".metrics-", dir=root)
    try:
        with os.fdopen(descriptor, "w") as stream:
            json.dump(value, stream, indent=2, allow_nan=False)
            stream.write("\n")
        os.replace(name, root / SUMMARY)
    finally:
        if os.path.exists(name):
            os.unlink(name)
    return value


def handoff_category(operation, policy):
    if operation in ("evidence-register", "evidence-collect", "evidence-confirm") and policy["detailed_evidence"]:
        return "optional_collection"
    if operation in ("code-review", "final-code-review", "review", "verdict", "requests",
                     "disposition-review", "review-admit", "review-interrupt"):
        return "review_processing"
    return "controller"


def option(argv, name):
    for index in range(len(argv) - 1, -1, -1):
        argument = argv[index]
        if argument.startswith(name + "="):
            return argument.split("=", 1)[1]
        if argument == name:
            return argv[index + 1] if index + 1 < len(argv) else None
    return None


@contextmanager
def track_handoff(argv):
    """One inexpensive event per selected handoff; no impact on its exit status."""
    root = task_path = prior_candidate = None
    try:
        if option(argv, "--task"):
            task_path = Path(option(argv, "--task")).resolve(strict=True)
            task = read_json(task_path)
            if task.get("checkout_binding"):
                from capture_check import evidence_directory
                root = evidence_directory(Path(option(argv, "--evidence-dir") or task_path.parent), Path.cwd())
                prior_candidate = task.get("candidate")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    started = time.time()
    outcome = "completed"
    try:
        yield
    except SystemExit as error:
        outcome = "completed" if error.code in (None, 0) else "failed"
        raise
    except BaseException:
        outcome = "interrupted"
        raise
    finally:
        if root is not None:
            try:
                task = read_json(task_path)
                record = association(task)
                policy = policy_history(task, record)["effective"]
                operation = argv[0] if argv else "unknown"
                append_event(root, {"kind": "handoff", "id": uuid.uuid4().hex, "operation": operation,
                    "category": handoff_category(operation, policy), "candidate": task.get("candidate"),
                    "prior_candidate": prior_candidate,
                    "policy": policy, "started_at": started, "finished_at": time.time(), "outcome": outcome})
                # Avoid re-scanning growing histories for every collection operation.
                if operation in ("preflight", "refresh", "requests", "verdict", "disposition",
                                 "disposition-review", "review-admit", "review-interrupt"):
                    write_summary(root, task)
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
                print("Flight measurements unavailable: " + type(error).__name__, file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("summarize", "observe"))
    parser.add_argument("--evidence-dir", type=Path, required=True)
    parser.add_argument("--task", type=Path, required=True)
    parser.add_argument("--read-only", action="store_true", help="Print measurements without changing historical records")
    parser.add_argument("--role", choices=ROLES)
    parser.add_argument("--client", choices=("codex", "claude"))
    parser.add_argument("--session")
    parser.add_argument("--native-log", type=Path)
    parser.add_argument("--model", help="Model observed in the actual native dispatch, when the log omits it")
    parser.add_argument("--effort", help="Effort observed in the actual native dispatch, when the log omits it")
    parser.add_argument("--host", help="Observed native execution host, when available")
    parser.add_argument("--cycle", help="Stable observed repair cycle identity, shared by its work intervals")
    parser.add_argument("--category", choices=CATEGORIES)
    parser.add_argument("--started-at")
    parser.add_argument("--finished-at")
    parser.add_argument("--outcome", choices=("completed", "failed", "interrupted", "unavailable"), default="completed")
    args = parser.parse_args()
    try:
        if args.read_only:
            root = private_root(args.evidence_dir)
        else:
            from capture_check import evidence_directory
            root = evidence_directory(args.evidence_dir, Path.cwd())
        task = read_json(args.task.resolve(strict=True))
        if args.action == "observe":
            if args.read_only or not args.role or not args.client or not args.category:
                raise ValueError("Observation requires role, client and category in the private flight")
            usage = (native_usage(args.native_log, args.client, args.session) if args.native_log else
                    {"session": args.session, "session_verified": False, "model": [], "effort": [],
                     "counter_mode": "unavailable", "counters": dict.fromkeys(COUNTERS), "noncomparable": False})
            for key in ("model", "effort"):
                observed = getattr(args, key)
                if observed and not usage[key]:
                    usage[key] = [observed]
                    usage[key + "_source"] = "observed-dispatch"
            timing = interval(args.started_at, args.finished_at)
            if (args.started_at or args.finished_at) and timing is None:
                raise ValueError("Provide a valid observed start and end, or leave both unknown")
            append_event(root, {"kind": "native", "id": uuid.uuid4().hex, "role": args.role,
                "client": args.client, "category": args.category, "candidate": task.get("candidate"), **usage,
                "source": str(args.native_log.absolute()) if args.native_log else None,
                "execution_host": args.host, "cycle": args.cycle,
                "started_at": timing[0] if timing else None, "finished_at": timing[1] if timing else None,
                "observed_at": time.time(), "outcome": args.outcome})
        value = measurements(root, task) if args.read_only else write_summary(root, task)
        print(json.dumps(value, indent=2, allow_nan=False))
        return 0
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        parser.exit(2, "Cannot observe flight measurements: " + str(error) + "\n")


if __name__ == "__main__":
    raise SystemExit(main())
