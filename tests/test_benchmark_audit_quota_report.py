"""Provider-free witness for measured and post-flight quota accounting."""

import json
from pathlib import Path
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_report_separates_audit_wait_from_measured_wall(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli.benchmark_clients import client, synthetic_transport
    from flightcheck_cli.benchmark_plan import freeze
    from flightcheck_cli.benchmark_report import write_report
    from flightcheck_cli.benchmark_run import run
    from flightcheck_cli.benchmark_smoke import PATCH, _fixture

    fixture_dir = tmp_path / "fixture"
    fixture_dir.mkdir(mode=0o700)
    fixture = _fixture(fixture_dir)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    measured_wait_seconds = 120
    audit_wait_seconds = 180
    plan = freeze({
        "mode": "synthetic", "profile": "synthetic", "fixtures": [fixture],
        "harnesses": ["codex-flightcheck", "codex-ordinary"],
        "limits": {"attempt_seconds": 120, "campaign_seconds": 900},
    }, ROOT, revision)
    now = 1000

    def response(request):
        nonlocal now
        arm, phase = request["harness"]["id"], request["phase"]
        session = f"offline-{arm}-{phase}"
        if arm == "codex-ordinary" and phase in ("worker", "audit"):
            if request["checkpoint"] is None:
                return {"quota": {"reason": "Controlled quota pause"}, "session": session}
            assert request["checkpoint"] == session
        if phase == "worker":
            now += 60
            return {"patch": PATCH, "session": session}
        if phase == "reviewer":
            return {"verdict": "APPROVE", "findings": [], "session": session}
        now += 15
        return {"findings": [], "session": session}

    clients = {"codex": client("codex", transport=synthetic_transport("codex", response))}
    directory = tmp_path / "run"
    approval = plan["sha256"]
    measured_stop = run(plan, directory, ROOT, clients, approval, clock=lambda: now, mode="synthetic")
    ordinary = measured_stop["attempts"][-1]
    assert measured_stop["status"] == "paused"
    assert ordinary["harness"] == "codex-ordinary" and ordinary["phase"] == "worker"
    assert ordinary["wall_minutes"] is None

    now += measured_wait_seconds
    audit_stop = run(plan, directory, ROOT, clients, approval, clock=lambda: now, mode="synthetic", resume=True)
    ordinary = audit_stop["attempts"][-1]
    assert audit_stop["status"] == "paused"
    assert ordinary["phase"] == "audit" and ordinary["independent_grade"] == "Pass"
    assert ordinary["wall_minutes"] == ordinary["endpoint_minutes"] == 3
    assert ordinary["quota_wait_minutes"] == 2 and "audit_quota_wait_minutes" not in ordinary
    files = write_report(plan, audit_stop, directory)
    before = json.loads(Path(files["json"]).read_text())

    now += audit_wait_seconds
    finished = run(plan, directory, ROOT, clients, approval, clock=lambda: now, mode="synthetic", resume=True)
    assert finished["status"] == "finished"
    ordinary = finished["attempts"][-1]
    assert ordinary["wall_minutes"] == ordinary["endpoint_minutes"] == 3
    assert ordinary["quota_wait_minutes"] == 5
    assert ordinary["audit_quota_wait_minutes"] == 3
    assert ordinary["post_flight_review"]["minutes"] == 0.25
    files = write_report(plan, finished, directory)
    after = json.loads(Path(files["json"]).read_text())

    before_timing = before["summary"]["timing"]
    after_timing = after["summary"]["timing"]
    assert after_timing["quota_wait_minutes_included_in_wall"] == before_timing["quota_wait_minutes_included_in_wall"] == 2
    assert after_timing["attempt_wall_minutes"] == before_timing["attempt_wall_minutes"] == 4
    assert after_timing["attempt_active_minutes"] == before_timing["attempt_active_minutes"] == 2
    for report in (before, after):
        pair, = report["summary"]["pairs"]
        assert pair["both_reached_endpoint"]
        assert (pair["flightcheck_minutes"], pair["ordinary_minutes"]) == (1, 1)
    assert before_timing["audit_quota_wait_minutes"] == 0
    assert after_timing["audit_quota_wait_minutes"] == 3
    assert after_timing["quota_wait_minutes"] == 5
    assert after_timing["post_flight_review_minutes"] == 0.5
    assert after_timing["campaign_wall_minutes"] - before_timing["campaign_wall_minutes"] == 3.25

    measured_attempt = before["attempts"][-1]
    audited_attempt = after["attempts"][-1]
    assert measured_attempt["measured_quota_wait_minutes"] == audited_attempt["measured_quota_wait_minutes"] == 2
    assert measured_attempt["audit_quota_wait_minutes"] == 0
    assert audited_attempt["quota_wait_minutes"] == 5
    assert audited_attempt["audit_quota_wait_minutes"] == 3

    html = Path(files["report"]).read_text()
    assert "<strong>Quota wait</strong> 2m included in attempt wall time" in html
    assert "<strong>Post-flight review quota wait</strong> 3m" in html
    assert "<strong>2m</strong><span>Attempt quota wait</span>" in html
    assert "<strong>3m</strong><span>Post-flight review quota wait</span>" in html


@pytest.mark.parametrize("continuation_tokens", [None, 23], ids=["unknown", "known"])
def test_audit_quota_usage_survives_resume(tmp_path, monkeypatch, continuation_tokens):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli.benchmark_clients import client, synthetic_transport
    from flightcheck_cli.benchmark_plan import freeze
    from flightcheck_cli.benchmark_report import write_report
    from flightcheck_cli.benchmark_run import run
    from flightcheck_cli.benchmark_smoke import PATCH, _fixture

    fixture = _fixture(tmp_path)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    plan = freeze({"mode": "synthetic", "profile": "synthetic", "fixtures": [fixture],
                   "harnesses": ["codex-ordinary"], "workflow_revision": revision}, ROOT, revision)
    directory = tmp_path / "audit"
    first_audit = "offline-audit-same-session"
    recorded = 412
    now = [1_800_000_000]

    def respond(request):
        if request["phase"] == "worker":
            return {"session": "offline-worker", "patch": PATCH, "usage": {"tokens": 13}}
        assert request["phase"] == "audit"
        if request["checkpoint"] is None:
            return {"session": first_audit, "quota": {"reason": "Verified audit quota stop"}}
        assert request["checkpoint"] == first_audit
        result = {"session": first_audit, "findings": []}
        if continuation_tokens is not None:
            result["usage"] = {"tokens": continuation_tokens}
        return result

    transport = synthetic_transport("codex", respond)

    def with_observed_quota_usage(request):
        events = transport(request)
        if request["phase"] == "audit" and request["checkpoint"] is None:
            events.insert(-1, {"method": "thread/tokenUsage/updated", "params": {
                "threadId": first_audit, "tokenUsage": {"last": {"totalTokens": recorded}},
            }})
        return events

    with_observed_quota_usage.synthetic = True
    clients = {"codex": client("codex", transport=with_observed_quota_usage)}
    paused = run(plan, directory, ROOT, clients, plan["sha256"], mode="synthetic", clock=lambda: now[0])
    assert paused["status"] == "paused" and paused["pause"]["grade"] == "Pass"
    before = json.loads((directory / "benchmark-report.json").read_text())
    before_html = (directory / "benchmark-report.html").read_text()
    assert before["attempts"][0]["post_flight_review"]["usage_tokens"] == recorded
    assert str(recorded) + " tokens" in before_html
    now[0] += 60
    final = run(plan, directory, ROOT, clients, plan["sha256"], mode="synthetic", clock=lambda: now[0], resume=True)
    paths = write_report(plan, final, directory)
    after = json.loads(Path(paths["json"]).read_text())
    after_html = Path(paths["report"]).read_text()
    expected = recorded + (continuation_tokens or 0)
    audit = after["attempts"][0]["post_flight_review"]
    assert final["status"] == "finished" and after["attempts"][0]["independent_grade"] == "Pass"
    assert audit["usage_tokens"] == expected and audit["usage_partial"] is (continuation_tokens is None)
    assert f"{expected} tokens" in after_html
    assert ("· partial, outside attempt totals" in after_html) is (continuation_tokens is None)
    for report in (before, after):
        ordinary = next(row for row in report["summary"]["harnesses"] if row["scheduled"])
        assert ordinary["tokens_used"]["tokens"] == 13


def test_report_distinguishes_valid_grade_fail_from_stops(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli.benchmark_report import write_report

    arms = ("codex-flightcheck", "codex-ordinary", "claude-flightcheck", "claude-ordinary")
    plan = {
        "mode": "synthetic", "sha256": "a" * 64, "workflow_revision": "b" * 40,
        "runner_revision": "c" * 40, "billing": "subscription-only",
        "fixtures": [{"id": "example", "revision": "d" * 40}],
        "harnesses": [
            {"id": arm, "provider": arm.split("-")[0], "workflow": arm.split("-")[1],
             "model": "Example model", "effort": "high"}
            for arm in arms
        ],
        "schedule": [{"id": arm, "fixture": "example", "harness": arm, "repetition": 1}
                     for arm in arms],
        "limits": {"attempt_seconds": 9000, "campaign_seconds": 28800},
    }
    measured = {"operation": "submission-validation", "reason": "Rejected an out-of-scope edit"}
    state = {
        "status": "blocked", "blocker": "Campaign stop time reached", "blocker_operation": "campaign-deadline",
        "next_matched_block": {"fixture": "example", "repetition": 1, "partial": True,
                               "attempted": 3, "pending": 1, "time_ready": False},
        "attempts": [
            {"id": arms[0], "status": "completed", "started": True, "wall_minutes": 6,
             "reached_endpoint": False, "final_verdict": "APPROVE", "independent_grade": "Fail",
             "frozen_grader_escapes": ["Missed invariant"], "usage": {"worker": {"tokens": 40}}},
            {"id": arms[1], "status": "incomplete", "started": True, "wall_minutes": 3,
             "phase": "audit", "measurement_stop": measured, "stopped_operation": "post-flight-audit",
             "reason": "Audit evidence <missing>"},
            {"id": arms[2], "status": "incomplete", "started": True, "wall_minutes": 2,
             "phase": "grading", "reason": "Old record omitted operation"},
        ],
    }
    paths = write_report(plan, state, tmp_path)
    data = json.loads(Path(paths["json"]).read_text())
    counts = data["summary"]["counts"]
    assert (counts["completed"], counts["reached_endpoint"], counts["grading_failures"]) == (1, 0, 1)
    assert data["summary"]["provider_totals"]["Codex"]["FlightCheck"]["completed"] == 1
    passed_runner, audit_stopped, legacy = data["attempts"]
    assert passed_runner["status"] == "completed" and passed_runner["stopped_operation"] is None
    assert audit_stopped["measurement_stop"] == measured
    assert audit_stopped["stopped_operation"] == "post-flight-audit"
    assert legacy["stopped_operation"] is None and legacy["recorded_phase"] == "grading"
    pair = next(item for item in data["summary"]["pairs"] if item["provider"] == "Codex")
    assert pair["arms"]["Ordinary"]["measurement_stop"] == measured
    assert pair["arms"]["Ordinary"]["reason"] == "Audit evidence <missing>"
    assert pair["flightcheck_minutes"] is None and pair["ordinary_minutes"] is None
    assert data["next_matched_block"]["partial"] is True

    html = Path(paths["report"]).read_text()
    assert "Runner completed · <span class=\"failure\">Independent grade: Fail" in html
    assert "40 known tokens · partial" in html
    assert "1 failed" in html and "Missed invariant" not in html
    assert html.count("<code>submission-validation</code> · Rejected an out-of-scope edit") == 1
    assert html.count("<code>post-flight-audit</code> · Audit evidence &lt;missing&gt;") == 1
    assert "<strong>Stopped operation unavailable</strong> · Recorded phase: <code>grading</code>" in html
    assert "Not run" in html
    assert "<strong>Campaign blocker</strong> · <code>campaign-deadline</code> · Campaign stop time reached" in html
    assert "Partial matched block</strong> · example · Rep 1 · 3 attempted · 1 pending" in html
    assert "per post-flight audit" not in html


def test_report_retains_claude_schema_failure_beside_stop(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli.benchmark_report import write_report

    plan = {
        "mode": "synthetic", "sha256": "a" * 64, "workflow_revision": "b" * 40,
        "runner_revision": "c" * 40, "billing": "subscription-only",
        "fixtures": [{"id": "example", "revision": "d" * 40}],
        "harnesses": [
            {"id": workflow, "provider": "claude", "workflow": workflow, "model": "Example", "effort": "high"}
            for workflow in ("flightcheck", "ordinary")
        ],
        "schedule": [{"id": workflow, "fixture": "example", "harness": workflow, "repetition": 1}
                     for workflow in ("flightcheck", "ordinary")],
        "limits": {"attempt_seconds": 9000, "campaign_seconds": 28800},
    }
    audit_reason = "Claude structured output omitted <reply>"
    audit_failure = {
        "role": "audit", "operation": "post-flight-audit", "reason": audit_reason,
        "receipt": str(tmp_path / "flightcheck" / "provider-failure-0001.json"),
        "sha256": "e" * 64, "native_output": "Private raw provider reply",
    }
    worker_failure = {
        "role": "worker", "operation": "worker", "reason": "Claude reply did not match the worker schema",
        "receipt": str(tmp_path / "ordinary" / "provider-failure-0002.json"), "sha256": "f" * 64,
    }
    state = {"status": "stopped", "attempts": [
        {"id": "flightcheck", "status": "incomplete", "phase": "audit", "started": True,
         "stopped_operation": "post-flight-audit", "reason": audit_reason, "operation_error": audit_reason,
         "post_flight_review": {"status": "Unavailable", "unavailable_reason": audit_reason},
         "provider_failures": [audit_failure]},
        {"id": "ordinary", "status": "incomplete", "phase": "worker", "started": True,
         "stopped_operation": "worker", "reason": "Approved campaign stop time reached",
         "operation_error": worker_failure["reason"], "provider_failures": [worker_failure]},
    ]}
    files = write_report(plan, state, tmp_path)
    serialized = Path(files["json"]).read_text()
    report = json.loads(serialized)
    expected_audit = {"role": "audit", "operation": "post-flight-audit", "reason": audit_reason,
                      "receipt": "provider-failure-0001.json", "sha256": "e" * 64}
    expected_worker = {**worker_failure, "receipt": "provider-failure-0002.json"}
    assert [row["provider_failures"] for row in report["attempts"]] == [[expected_audit], [expected_worker]]
    arms = report["summary"]["pairs"][0]["arms"]
    assert arms["FlightCheck"]["provider_failures"] == [expected_audit]
    assert arms["Ordinary"]["provider_failures"] == [expected_worker]
    assert "Private raw provider reply" not in serialized and str(tmp_path) not in serialized
    html = Path(files["report"]).read_text()
    assert html.count("Claude schema failure · <code>audit</code> · <code>post-flight-audit</code>") == 1
    assert html.count("Claude structured output omitted &lt;reply&gt;") == 1
    assert html.count("Approved campaign stop time reached") == 1
    assert html.count("<strong>Claude schema failure</strong> · Role and operation <code>worker</code>") == 1
    assert html.count(worker_failure["reason"]) == 1
    assert "Private raw provider reply" not in html and str(tmp_path) not in html
