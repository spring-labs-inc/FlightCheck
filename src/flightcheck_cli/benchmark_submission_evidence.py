"""Reconstruct accepted submissions and grade them after the benchmark closes."""

from collections import Counter
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from .benchmark_cli import _native_receipt, _receipt
from .benchmark_plan import frozen_command_files
from .benchmark_run import (
    TERMINAL, _apply, _candidate, _fingerprint_file, _git, _private_dir, _program, _record_check, _setup, _validate,
)
from .transaction import no_links


def _unavailable(reason, candidate=None):
    return {"status": "unavailable", "candidate": candidate, "grade": None, "reason": reason}


def _recorded_time(value):
    return type(value) in (int, float) and abs(value) <= sys.float_info.max


@dataclass
class _Submission:
    serial: int
    candidate: str
    at: float
    dispatches: dict = field(default_factory=dict)
    receipts: dict = field(default_factory=dict)


def _submissions(events, attempt):
    """Bind accepted candidates and their native checks to the ordered journal."""
    serial = None
    submissions = []
    for event in events:
        if event.get("attempt") != attempt["id"]:
            continue
        kind = event.get("event")
        if kind == "reserved":
            operation = event.get("operation", "")
            if operation.startswith("worker:"):
                serial = int(operation.split(":", 1)[1])
            elif submissions and operation.startswith("check:"):
                submissions[-1].dispatches[operation] = event.get("at")
        elif kind == "candidate-submitted":
            if serial is None or submissions and serial <= submissions[-1].serial:
                raise ValueError("Submission has no unique ordered worker turn")
            candidate = event["candidate"]
            if not isinstance(candidate, str) or not re.fullmatch(r"[0-9a-f]{64}", candidate):
                raise ValueError("Accepted submission has no candidate digest")
            submissions.append(_Submission(serial, candidate, event.get("at")))
            serial = None
        elif kind == "public-check-recorded" and submissions:
            latest = submissions[-1]
            check = event.get("check")
            receipt, checksum = event.get("receipt"), event.get("receipt_sha256")
            if (event.get("submission") == len(submissions) and event.get("candidate") == latest.candidate
                    and type(check) is int and f"check:{check}" in latest.dispatches
                    and isinstance(receipt, str) and isinstance(checksum, str)):
                latest.receipts[Path(receipt)] = (check, checksum)
    if len(submissions) != attempt.get("candidate_iterations"):
        raise ValueError("Submission history does not match the recorded iteration count")
    if submissions and attempt.get("final_candidate") not in (None, submissions[-1].candidate):
        raise ValueError("Final candidate does not match the last accepted submission")
    return submissions


def _assert_frozen_inputs(plan, fixture, state, source):
    expected = state["admitted_readiness"]["inputs"]
    if _fingerprint_file(source / "workflow/scripts/capture_check.py") != expected["recorder_sha256"]:
        raise ValueError("Original check recorder bytes differ")
    if plan["mode"] == "live":
        frozen = fixture["command_inputs"]
        if frozen["unavailable"] or frozen_command_files(fixture) != frozen:
            raise ValueError("Frozen public check or grader command inputs differ")
    location = Path(fixture["checkout"]).resolve(strict=True)
    revision = fixture["revision"]
    files = _program(fixture["grader"], location, grader=True, revision=revision)
    for command in fixture["checks"]:
        files.update(_program(command, location, revision=revision))
    for name, checksum in fixture.get("input_files", {}).items():
        if _fingerprint_file(name) != checksum:
            raise ValueError("Frozen fixture input bytes differ")
        files[name] = checksum
    if fixture.get("manifest") and _fingerprint_file(fixture["manifest"]) != fixture["manifest_sha256"]:
        raise ValueError("Frozen manifest bytes differ")
    if expected[fixture["id"]] != {"revision": revision, "reference": fixture["reference"], "toolchain": files}:
        raise ValueError("Public check or grader inputs differ from original readiness")


def _patches(checkout, fixture, attempt, folder, submissions, limit):
    turns = {record["serial"]: record for record in attempt["provider_receipts"]}
    if len(turns) != len(attempt["provider_receipts"]):
        raise ValueError("Duplicate worker turn receipt")
    rejected = {record["receipt"] for record in attempt.get("rejected_submissions", ())}
    evidence = []
    for submission in submissions:
        serial, candidate = submission.serial, submission.candidate
        record = turns[serial]
        path = folder / f"provider-{serial:04d}.json"
        if (record["phase"] != "worker" or record["receipt"] != str(path) or str(path) in rejected
                or record["candidate"] != _candidate(checkout)):
            raise ValueError("Worker receipt does not match the accepted submission")
        response = json.loads(_receipt(path, folder, record["sha256"]))
        _apply(checkout, response["patch"], fixture, lambda: limit)
        if _candidate(checkout) != candidate:
            raise ValueError("Reconstructed patch does not match the accepted candidate")
        evidence.append({"receipt": str(path), "sha256": record["sha256"]})
    return {"source": "retained worker patches", "patch_receipts": evidence}


def _retained_final(checkout, fixture, folder, candidate, limit):
    original = no_links(folder / "checkout")
    if not original.is_dir() or _candidate(original) != candidate:
        raise ValueError("Retained final checkout does not match the accepted candidate")
    patch = _git(original, "diff", "--cached", "--binary", "--no-ext-diff", "--no-textconv", "HEAD", "--").stdout
    _apply(checkout, patch.decode(), fixture, lambda: limit)
    if _candidate(checkout) != candidate:
        raise ValueError("Reconstructed final checkout does not match the accepted candidate")
    return {"source": "retained final checkout"}


def _grade(source, checkout, evidence_dir, fixture, limit, candidate, provenance):
    record = _record_check(source, checkout, evidence_dir, fixture["grader"], "retrospective submission grade", limit)
    if _candidate(checkout) != candidate:
        raise ValueError("Grader changed the reconstructed candidate")
    if record["status"] != "finished" or record["exit_code"] not in (0, 1):
        return _unavailable("The frozen grader did not return a determinate result", candidate)
    _native_receipt(record, evidence_dir, checkout, fixture["grader"], "retrospective submission grade",
                    candidate, record["exit_code"])
    evidence = {key: record[key] for key in ("receipt", "receipt_sha256", "exit_code")}
    return {"status": "graded", "candidate": candidate, "grade": ("Pass", "Fail")[record["exit_code"]],
            "evidence": {**evidence, **provenance}}


def _evaluate(source, output, fixture, attempt, folder, submissions, limit, *, final=False):
    candidate = submissions[-1].candidate
    stage = "final" if final else "first"
    try:
        destination = Path(tempfile.mkdtemp(prefix=f"{stage}-", dir=output))
        checkout = _setup(destination, fixture)
        if _candidate(checkout) != attempt["starting_candidate"]:
            raise ValueError("Isolated replay does not match the attempt's starting candidate")
        try:
            provenance = _patches(checkout, fixture, attempt, folder, submissions, limit)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            if not final or attempt.get("final_candidate") != candidate:
                raise
            destination = Path(tempfile.mkdtemp(prefix="retained-final-", dir=output))
            checkout = _setup(destination, fixture)
            provenance = _retained_final(checkout, fixture, folder, candidate, limit)
        return _grade(source, checkout, destination / "grading", fixture, limit, candidate, provenance)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        # Preserve private command output in the recorder evidence rather than in the report.
        reason = str(exc) if isinstance(exc, ValueError) and not isinstance(exc, UnicodeError) else exc.__class__.__name__
        return _unavailable(f"Could not reproduce the {stage} submission: {reason}", candidate)


def _public_receipts(folder, attempt, fixture, submission, *, linked, window_end=None,
                     final=False, excluded=()):
    candidate = submission.candidate
    directory = folder / "native-checks"
    retained = {Path(record["receipt"]): (index, record["receipt_sha256"])
                for index, record in enumerate(attempt.get("checks", ()))
                if record.get("receipt") and record.get("receipt_sha256")}
    indexed = submission.receipts if linked else retained
    if linked or final:
        paths = indexed
    else:
        paths = directory.glob("native-*/evidence/check-*/run.json") if window_end is not None else ()
    observations = {}
    for path in paths:
        if path in excluded:
            continue
        try:
            binding = indexed.get(path)
            checksum = binding[1] if binding else _fingerprint_file(no_links(path))
            packet = json.loads(_receipt(path, directory, checksum))
            if packet["candidate"] != candidate or packet["status"] != "finished":
                continue
            scope = packet["coverage"]["requested"]
            code = packet["exit_code"]
            index = int(scope.removeprefix("required native check ")) - 1
            if (not 0 <= index < len(fixture["checks"]) or type(code) is not int or code < 0
                    or (linked or final) and index != binding[0]):
                continue
            started_at, finished_at = packet.get("started_at"), packet.get("finished_at")
            if not (all(map(_recorded_time, (started_at, finished_at))) and started_at <= finished_at):
                continue
            if not linked:
                dispatched_at = submission.dispatches.get(f"check:{index}")
                if not (all(map(_recorded_time, (submission.at, dispatched_at)))
                        and submission.at <= dispatched_at <= started_at):
                    continue
                if not final and (not _recorded_time(window_end) or finished_at > window_end):
                    continue
            record = {"check": index + 1, "receipt": str(path), "receipt_sha256": checksum,
                      "status": "finished", "exit_code": code}
            _native_receipt(record, directory, folder / "checkout", fixture["checks"][index],
                            f"required native check {index + 1}", candidate, code)
            # The native wrapper uses 125 when it cannot launch the command.
            # A receipt alone cannot distinguish that from the command returning 125.
            if code == 125:
                record.update(status="unavailable", exit_code=None, native_exit_code=code,
                              reason="The native wrapper returned reserved exit 125. The check outcome is unknown.",
                              diagnostic_log=str(path.with_name("output.log")),
                              diagnostic_sha256=packet["output"]["sha256"])
            observations.setdefault(index, []).append(record)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    # A legacy time window cannot establish ownership of competing receipts.
    if not (linked or final):
        observations = {index: records for index, records in observations.items() if len(records) == 1}
    checks = []
    for index in range(len(fixture["checks"])):
        records = observations.get(index, [])
        outcomes = [record for record in records if record["exit_code"] is not None]
        exits = {record["exit_code"] for record in outcomes}
        if len(exits) == 1 or (not exits and records):
            checks.append(min(outcomes or records, key=lambda record: record["receipt"]))
        else:
            checks.append({"check": index + 1, "status": "unavailable", "exit_code": None})
    status = "unavailable"
    if any(check["exit_code"] not in (0, None) for check in checks):
        status = "failed"
    elif checks and all(check["exit_code"] == 0 for check in checks):
        status = "passed"
    diagnostics = [record for records in observations.values() for record in records
                   if record.get("diagnostic_log")]
    result = {"status": status, "candidate": candidate, "checks": checks,
              "diagnostics": sorted(diagnostics, key=lambda record: (record["check"], record["receipt"]))}
    if status == "unavailable":
        result["reason"] = "Candidate-bound public check evidence is missing or inconsistent"
    return result


def _review_decision(attempt, folder, candidate, verdict, *, after, before=None):
    for turn in attempt.get("provider_receipts", []):
        serial = turn["serial"]
        if (turn["phase"] != "reviewer" or turn["candidate"] != candidate
                or serial <= after or before is not None and serial >= before):
            continue
        try:
            path = folder / f"provider-{serial:04d}.json"
            if path != Path(turn["receipt"]):
                continue
            reply = json.loads(_receipt(path, folder, turn["sha256"]))
        except (OSError, ValueError, KeyError):
            continue
        findings = reply.get("findings")
        if (reply.get("verdict") == verdict and isinstance(findings, list)
                and all(isinstance(item, str) for item in findings)):
            return {"candidate": candidate, "verdict": verdict, "findings": findings,
                    "receipt": str(path), "sha256": turn["sha256"], "serial": serial}
    return None


def _check_citation(findings, check):
    """Identify findings that explicitly cite this failed, candidate-bound check."""
    number = check["check"]
    receipt = "/".join(Path(check["receipt"]).parts[-5:])
    exact = re.compile(rf"^\s*(?:blocking:\s*)?required public check {number} failed:\s*\S", re.IGNORECASE)
    # Older replies did not have a numbered citation contract. The verified
    # fmt receipt was identified by its report path and specific failure code.
    legacy = re.compile(rf"^\s*(?:blocking:\s*)?required native check\b[^\n]*\bexits? {check['exit_code']}\b",
                        re.IGNORECASE)
    return next((index for index, text in enumerate(findings)
                 if exact.search(text) or (receipt in text and legacy.search(text))), None)


def _revision_receipt(attempt, folder, serial, candidate):
    turn = next((row for row in attempt.get("provider_receipts", [])
                 if row["serial"] == serial and row["phase"] == "worker"), None)
    if turn is None:
        return None
    try:
        path = folder / f"provider-{serial:04d}.json"
        if path != Path(turn["receipt"]):
            return None
        reply = json.loads(_receipt(path, folder, turn["sha256"]))
        if isinstance(reply.get("patch"), str) and reply["patch"]:
            return {"candidate": candidate, "receipt": str(path), "sha256": turn["sha256"]}
    except (OSError, ValueError, KeyError):
        pass
    return None


def _public_evidence(attempt, fixture, folder, submissions, events):
    last = submissions[-1]
    attempt_events = [event for event in events if event.get("attempt") == attempt["id"]]
    linked = any(event.get("event") == "public-check-recorded" for event in attempt_events)
    timestamps = [event.get("at") for event in attempt_events]
    history_ordered = linked or (all(map(_recorded_time, timestamps)) and all(
        before <= after for before, after in zip(timestamps, timestamps[1:])))
    counts = Counter(submission.candidate for submission in submissions)
    # A time-only archive with repeated candidate bytes cannot distinguish an
    # earlier check from a later receipt written before the ledger was saved.
    history_candidates = {candidate for candidate, count in counts.items()
                          if history_ordered and (linked or count == 1)}
    # Legacy ledgers clear their check list before the first dispatch on a new
    # submission. With a final dispatch, those slots cannot belong to history.
    final_receipts = {Path(record["receipt"]) for index, record in enumerate(attempt.get("checks", ()))
                      if not linked and f"check:{index}" in last.dispatches and record.get("receipt")}
    observations = []
    diagnostics = []
    for number, submission in enumerate(submissions, start=1):
        is_final = number == len(submissions)
        window_end = submissions[number].at if not is_final and submission.candidate in history_candidates else None
        observed = _public_receipts(folder, attempt, fixture, submission, linked=linked,
                                    final=is_final, window_end=window_end, excluded=() if is_final else final_receipts)
        observations.append(observed)
        diagnostics.extend({**record, "submission": number, "candidate": submission.candidate}
                           for record in observed.pop("diagnostics"))
    final = observations[-1]
    passed = {row["check"]: row for row in final["checks"] if row["exit_code"] == 0}
    repairs = [{"submission": index, "check": row["check"], "first": row, "final": passed[row["check"]]}
               for index, observation in enumerate(observations[:-1], start=1)
               for row in observation["checks"] if row["exit_code"] not in (0, None) and row["check"] in passed]
    result = {"public_first": observations[0], "public_final": final, "public_check_diagnostics": diagnostics,
              "public_repairs": repairs}
    if (not history_ordered or attempt.get("workflow") != "FlightCheck" or len(submissions) == 1
            or final["status"] != "passed" or attempt.get("approved_candidate") != last.candidate
            or attempt.get("final_verdict") != "APPROVE"):
        return result
    approval = _review_decision(attempt, folder, last.candidate, "APPROVE", after=last.serial)
    if approval is None:
        return result
    revision = _revision_receipt(attempt, folder, last.serial, last.candidate)
    reserved = {event["operation"]: event.get("at") for event in attempt_events
                if event.get("event") == "reserved"}
    interventions = {}
    for index, submission in enumerate(submissions[:-1]):
        if submission.candidate == last.candidate or submission.candidate not in history_candidates:
            continue
        revise = _review_decision(attempt, folder, submission.candidate, "REVISE", after=submission.serial,
                                  before=submissions[index + 1].serial)
        if revise is None:
            continue
        review_at = reserved.get(f'reviewer:{revise["serial"]}')
        before = _public_receipts(folder, attempt, fixture, submission, linked=linked, window_end=review_at,
                                  excluded=final_receipts)
        cited = []
        for check in before["checks"]:
            number = check["check"]
            if check["exit_code"] in (0, None) or number not in passed:
                continue
            finding = _check_citation(revise["findings"], check)
            if finding is None:
                continue
            evidence = {"check": number, "first": check, "final": passed[number], "review_finding_index": finding}
            cited.append(evidence)
            interventions.setdefault(number, {"check": number, "first_check": check, "final_check": passed[number],
                                              "first_review": revise, "review_finding_index": finding,
                                              "final_review": approval, "revision": revision})
        if cited and index == 0:
            result["public_repair_review"] = {"first_review": revise, "final_review": approval, "repaired_checks": cited}
    if interventions:
        result["verified_public_repairs"] = list(interventions.values())
    return result


def _retained_submissions(state, attempt):
    submissions = _submissions(state.get("events", ()), attempt)
    if not submissions:
        raise ValueError("No accepted submission is retained")
    return submissions


def collect_public_evidence(plan, state, run):
    """Read candidate-bound check and review evidence without executing checks or grading."""
    fixtures = {fixture["id"]: fixture for fixture in plan["fixtures"]}
    slots = {slot["id"]: slot["fixture"] for slot in plan["schedule"]}
    result = {}
    for attempt in state["attempts"]:
        name = attempt["id"]
        if attempt["status"] not in TERMINAL or not attempt.get("candidate_iterations"):
            continue
        try:
            fixture = fixtures[slots[name]]
            if attempt["fixture"] == fixture["id"]:
                result[name] = _public_evidence(
                    attempt, fixture, run / name, _retained_submissions(state, attempt), state["events"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return result


def _attempt_evidence(plan, state, attempt, fixture, run, output, source):
    folder = run / attempt["id"]
    submissions = _retained_submissions(state, attempt)
    first_candidate, final_candidate = submissions[0].candidate, submissions[-1].candidate
    try:
        _assert_frozen_inputs(plan, fixture, state, source)
        output = _private_dir(output / attempt["id"])
        limit = plan["limits"]["attempt_seconds"]
        first = _evaluate(source, output, fixture, attempt, folder, submissions[:1], limit)
        final = first if first["status"] == "graded" and first_candidate == final_candidate else _evaluate(
            source, output, fixture, attempt, folder, submissions, limit, final=True)
        _assert_frozen_inputs(plan, fixture, state, source)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        reason = "Original frozen grader and recorder inputs could not be verified"
        first, final = _unavailable(reason, first_candidate), _unavailable(reason, final_candidate)
    if final["status"] == "graded" and attempt.get("independent_grade") in ("Pass", "Fail"):
        final = {**final, "matches_original": final["grade"] == attempt["independent_grade"]}
    return {"first": first, "final": final, **_public_evidence(attempt, fixture, folder, submissions, state["events"])}


def collect_submission_evidence(plan, state, run, output, source):
    """Collect local replay evidence separately from the original frozen grades."""
    _validate(plan, state.get("mode"))
    if state.get("plan_sha256") != plan["sha256"]:
        raise ValueError("Saved attempt ledger belongs to a different plan")
    # Do not touch the grader or reveal its later result while a run can still dispatch work.
    if state.get("status") not in {"finished", "stopped"}:
        return {}
    run = no_links(Path(run).absolute()).resolve(strict=True)
    output = no_links(Path(output).absolute()).resolve()
    if run == output or run in output.parents or output in run.parents:
        raise ValueError("Post-close evidence must be outside the original benchmark run")
    output = _private_dir(output)
    source = Path(source).resolve(strict=True)
    fixtures = {fixture["id"]: fixture for fixture in plan["fixtures"]}
    slots = {slot["id"]: slot for slot in plan["schedule"]}
    result = {}
    for attempt in state["attempts"]:
        if attempt["status"] not in TERMINAL:
            continue
        slot = slots[attempt["id"]]
        if attempt["fixture"] != slot["fixture"]:
            raise ValueError("Attempt fixture differs from the frozen slot")
        try:
            result[slot["id"]] = _attempt_evidence(plan, state, attempt, fixtures[slot["fixture"]], run, output, source)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
            reason = str(exc) if type(exc) is ValueError else "Accepted submission evidence is unavailable"
            result[slot["id"]] = {key: _unavailable(reason) for key in ("first", "final")}
            result[slot["id"]].update({key: {"status": "unavailable", "candidate": None, "checks": [], "reason": reason}
                                       for key in ("public_first", "public_final")})
    return result
