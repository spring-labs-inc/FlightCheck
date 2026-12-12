"""Verify that a final candidate needs a check from its own submission window."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import time

from test_benchmark_caught import ROOT, assert_matched_repair, controlled_run, patch, render_normal_report


def same_candidate_cutoff(tmp_path, monkeypatch, *, clock_step=False, after_dispatch=False):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli import benchmark_run
    from flightcheck_cli.benchmark_clients import client, synthetic_transport
    from flightcheck_cli.benchmark_plan import freeze
    from flightcheck_cli.benchmark_smoke import _fixture

    fixture_dir = tmp_path / "fixture"
    fixture_dir.mkdir(mode=0o700)
    fixture = _fixture(fixture_dir)
    check = fixture_dir / "public-check"
    check.write_text(f"#!{sys.executable}\n" + fixture["checks"][0][-1] + "\n")
    check.chmod(0o700)
    fixture["checks"] = [[str(check)]]
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    plan = freeze({"mode": "synthetic", "profile": "synthetic", "fixtures": [fixture],
                   "harnesses": ["codex-flightcheck"],
                   "limits": {"max_repairs": 1, "campaign_seconds": 600}}, ROOT, revision)
    patches = iter((patch("before", "build breaks"), patch("build breaks", "build breaks")))

    def provider(request):
        role = request["phase"]
        if role == "worker":
            return {"patch": next(patches), "session": "same-candidate-worker"}
        if role == "audit":
            return {"findings": [], "session": "same-candidate-audit"}
        assert role == "reviewer"
        return {"verdict": "REVISE", "findings": ["The public check could not start."],
                "session": "same-candidate-reviewer"}

    native_record = benchmark_run._record_check
    checked_at = None
    cutoff = None

    def record_check(source, checkout, evidence, argv, scope, timeout):
        nonlocal checked_at, cutoff
        if scope != "required native check 1":
            return native_record(source, checkout, evidence, argv, scope, timeout)
        assert argv == [str(check)]
        if after_dispatch and checked_at is None:
            result = native_record(source, checkout, evidence, argv, scope, timeout)
            assert result["exit_code"] == 1
            checked_at = json.loads(Path(result["receipt"]).read_text())["started_at"]
            return result
        if after_dispatch:
            assert cutoff is not None
            cutoff = None
        disabled = check.rename(check.with_suffix(".disabled"))
        try:
            result = native_record(source, checkout, evidence, argv, scope, timeout)
            assert result["exit_code"] == 125
            checked_at = json.loads(Path(result["receipt"]).read_text())["started_at"]
            return result
        finally:
            disabled.rename(check)

    def clock():
        return cutoff if cutoff is not None else time.time()

    original_event = benchmark_run.Controller.event

    def event(controller, attempt, name, **values):
        nonlocal cutoff
        final_submission = name == "candidate-submitted" and attempt["candidate_iterations"] == 2
        if final_submission and after_dispatch:
            cutoff = time.time() + 10
        if final_submission and clock_step:
            first = next(row for row in controller.state["events"] if row["event"] == "candidate-submitted")
            cutoff = (first["at"] + checked_at) / 2
        original_event(controller, attempt, name, **values)
        if final_submission and not after_dispatch:
            cutoff = controller.campaign_stop()

    monkeypatch.setattr(benchmark_run, "_record_check", record_check)
    monkeypatch.setattr(benchmark_run.Controller, "event", event)
    directory = tmp_path / "run"
    clients = {"codex": client("codex", transport=synthetic_transport("codex", provider))}
    state = benchmark_run.run(plan, directory, ROOT, clients, plan["sha256"], mode="synthetic", clock=clock)
    (directory / "plan.json").write_text(json.dumps(plan))
    attempt, = state["attempts"]
    assert attempt["status"] == "incomplete"
    if after_dispatch:
        assert state["status"] == "finished"
    else:
        assert state["status"] == "stopped"
        assert attempt["reason"] == benchmark_run.CAMPAIGN_STOP
        assert attempt["stopped_operation"] == "frozen-public-checks"
    first, final = [row for row in state["events"] if row["event"] == "candidate-submitted"]
    assert first["candidate"] == final["candidate"]
    retained, = attempt["checks"]
    receipt = Path(retained["receipt"])
    output = receipt.with_name("output.log")
    original = receipt.read_bytes(), output.read_bytes()
    check_record = json.loads(original[0])
    assert first["at"] <= check_record["started_at"] <= check_record["finished_at"]
    assert b"Native command unavailable:" in original[1]
    return directory, first, final, receipt, original


def test_final_submission_rejects_earlier_check_receipt_at_cutoff(tmp_path, monkeypatch):
    directory, first, final, receipt, original = same_candidate_cutoff(tmp_path, monkeypatch)
    output = receipt.with_name("output.log")
    assert json.loads(original[0])["finished_at"] < final["at"]
    report, html = render_normal_report(ROOT, directory, tmp_path / "report")
    comparison = report["attempts"][0]["submission_comparison"]
    diagnostic, = comparison.get("public_check_diagnostics", [])
    assert diagnostic["submission"] == 1 and diagnostic["candidate"] == first["candidate"]
    assert diagnostic["receipt_sha256"] == sha256(original[0]).hexdigest()
    assert diagnostic["diagnostic_sha256"] == sha256(original[1]).hexdigest()
    assert comparison["public_final"]["status"] == "unavailable"
    assert comparison["public_final"]["checks"] == [{"check": 1, "status": "unavailable", "exit_code": None}]
    assert html.count(receipt.as_uri()) == 1 and html.count(output.as_uri()) == 1
    assert "Submission 1 · Required public check 1" in html
    assert "Submission 2 · Required public check 1" not in html
    assert report["summary"]["what_flightcheck_caught"] == {"verified_interventions": 0, "interventions": []}
    assert (receipt.read_bytes(), output.read_bytes()) == original

def test_repeated_submission_clock_step_does_not_claim_prior_check(tmp_path, monkeypatch):
    directory, first, final, receipt, original = same_candidate_cutoff(tmp_path, monkeypatch, clock_step=True)
    assert first["at"] <= final["at"] < json.loads(original[0])["started_at"]
    report, html = render_normal_report(ROOT, directory, tmp_path / "report")
    comparison = report["attempts"][0]["submission_comparison"]
    assert comparison["public_final"]["checks"] == [{"check": 1, "status": "unavailable", "exit_code": None}]
    diagnostics = comparison["public_check_diagnostics"]
    assert len(diagnostics) <= 1 and all(row["submission"] == 1 for row in diagnostics)
    assert "Submission 2 · Required public check 1" not in html
    assert html.count(receipt.as_uri()) == len(diagnostics)
    assert (receipt.read_bytes(), receipt.with_name("output.log").read_bytes()) == original


def test_report_isolates_malformed_receipt_timestamp(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    directory, ordinary = controlled_run(ROOT, tmp_path)
    report, html = render_normal_report(ROOT, directory, tmp_path / "intact-report")
    assert_matched_repair(report, html)
    original_state = json.loads((directory / "state.json").read_text())
    retained = original_state["attempts"][1]["checks"][0]
    receipt = Path(ordinary["checks"][0]["receipt"])
    payload = json.loads(receipt.read_text())
    payload["started_at"] = 10 ** 400
    damaged = json.dumps(payload).encode()
    receipt.write_bytes(damaged)
    checksum = sha256(damaged).hexdigest()
    retained["receipt_sha256"] = checksum
    for event in original_state["events"]:
        if event["event"] == "public-check-recorded" and event["receipt"] == str(receipt):
            event["receipt_sha256"] = checksum
    (directory / "state.json").write_text(json.dumps(original_state))
    report, html = render_normal_report(ROOT, directory, tmp_path / "damaged-report")
    caught = report["summary"]["what_flightcheck_caught"]
    assert caught["verified_interventions"] == 1
    repair, = caught["interventions"]
    assert repair["first_check"]["exit_code"] == 1 and repair["final_check"]["exit_code"] == 0
    assert repair["ordinary"]["outcome"] == "unknown" and repair["ordinary"]["check"] is None
    assert "repaired in FlightCheck; Ordinary outcome unknown" in html
    assert "persisted in Ordinary" not in html
    assert receipt.read_bytes() == damaged

def test_receipt_stays_with_dispatch_when_clock_steps_after_dispatch(tmp_path, monkeypatch):
    directory, first, final, receipt, original = same_candidate_cutoff(
        tmp_path, monkeypatch, after_dispatch=True)
    packet = json.loads(original[0])
    assert first["at"] <= packet["started_at"] <= packet["finished_at"] < final["at"]
    native = receipt.parents[3]
    (first_receipt, first_packet), = [
        (path, candidate) for path in native.glob("native-*/evidence/check-*/run.json")
        if (candidate := json.loads(path.read_text()))["exit_code"] == 1
    ]
    assert first_packet["candidate"] == packet["candidate"]
    assert first_packet["finished_at"] <= packet["started_at"]
    report, html = render_normal_report(ROOT, directory, tmp_path / "after-dispatch-report")
    comparison = report["attempts"][0]["submission_comparison"]
    assert comparison["public_first"]["status"] == "failed"
    assert comparison["public_first"]["checks"][0]["receipt"] == str(first_receipt)
    diagnosis, = comparison["public_check_diagnostics"]
    assert diagnosis["submission"] == 2 and diagnosis["receipt"] == str(receipt)
    assert diagnosis["receipt_sha256"] == sha256(original[0]).hexdigest()
    assert "Submission 2 · Required public check 1" in html
    assert "Submission 1 · Required public check 1" not in html
    assert html.count(receipt.as_uri()) == 1
    assert report["summary"]["what_flightcheck_caught"] == {"verified_interventions": 0, "interventions": []}
    assert (receipt.read_bytes(), receipt.with_name("output.log").read_bytes()) == original
