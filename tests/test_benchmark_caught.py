"""Exercise the normal benchmark report command with a provider-free matched repair."""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]


def patch(before, after):
    return ("diff --git a/message.txt b/message.txt\n--- a/message.txt\n+++ b/message.txt\n"
            f"@@ -1 +1 @@\n-{before}\n+{after}\n")


def controlled_run(source, directory, *, intermediate=False, repeated=False, launch_error=None,
                   revise_findings=("Required public check 1 failed: it exposed an invalid message.",)):
    from flightcheck_cli.benchmark_clients import client, synthetic_transport
    from flightcheck_cli.benchmark_plan import freeze
    from flightcheck_cli import benchmark_run
    from flightcheck_cli.benchmark_smoke import _fixture

    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    fixture_dir = directory / "fixture"
    fixture_dir.mkdir(mode=0o700)
    fixture = _fixture(fixture_dir)
    fixture["id"] = "matched-repair"
    if launch_error is not None:
        check = fixture_dir / "public-check"
        check.write_text(f"#!{sys.executable}\n" + fixture["checks"][0][-1] + "\n")
        check.chmod(0o700)
        fixture["checks"] = [[str(check)]]
        target, monkeypatch = launch_error
        target_message = {"FlightCheck": "build breaks", "Ordinary": "still breaks"}[target]
        native_record = benchmark_run._record_check

        def record_check(source, checkout, evidence, argv, scope, timeout):
            if scope != "required native check 1" or (checkout / "message.txt").read_text().strip() != target_message:
                return native_record(source, checkout, evidence, argv, scope, timeout)
            assert argv == [str(check)]
            removed = check.rename(check.with_suffix(".disabled"))
            try:
                result = native_record(source, checkout, evidence, argv, scope, timeout)
                assert result["exit_code"] == 125
                return result
            finally:
                removed.rename(check)

        monkeypatch.setattr(benchmark_run, "_record_check", record_check)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source, text=True).strip()
    plan = freeze(
        {"mode": "synthetic", "profile": "synthetic", "fixtures": [fixture],
         "harnesses": ["codex-flightcheck", "codex-ordinary"], "limits": {"max_repairs": 3 if repeated else (2 if intermediate else 1)}},
        source, revision,
    )
    if repeated:
        flightcheck = (patch("before", "build breaks"), patch("build breaks", "still breaks"),
                       patch("still breaks", "build breaks"), patch("build breaks", "after"))
        ordinary = (patch("before", "ordinary breaks"), patch("ordinary breaks", "still breaks"),
                    patch("still breaks", "ordinary breaks"), patch("ordinary breaks", "broken final"))
        flightcheck_verdicts = ("REVISE", "REVISE", "REVISE", "APPROVE")
    elif intermediate:
        flightcheck = (patch("before", "after"), patch("after", "build breaks"), patch("build breaks", "after"))
        ordinary = (patch("before", "ordinary breaks"), patch("ordinary breaks", "still breaks"),
                    patch("still breaks", "ordinary breaks"))
        flightcheck_verdicts = ("REVISE", "REVISE", "APPROVE")
    else:
        flightcheck = (patch("before", "build breaks"), patch("build breaks", "after"))
        ordinary = (patch("before", "ordinary breaks"), patch("ordinary breaks", "still breaks"))
        flightcheck_verdicts = ("REVISE", "APPROVE")
    patches = {"codex-flightcheck": iter(flightcheck), "codex-ordinary": iter(ordinary)}
    verdicts = iter(flightcheck_verdicts)

    def response(request):
        role = request["phase"]
        harness = request["harness"]["id"]
        session = f"offline-matched-{harness}-{role}"
        if role == "worker":
            return {"patch": next(patches[harness]), "session": session}
        if role == "reviewer":
            assert harness == "codex-flightcheck"
            verdict = next(verdicts)
            findings = list(revise_findings) if verdict == "REVISE" else []
            return {"verdict": verdict, "findings": findings, "session": session}
        return {"findings": [], "session": session}

    run_dir = directory / "controlled-run"
    clients = {"codex": client("codex", transport=synthetic_transport("codex", response))}
    state = benchmark_run.run(plan, run_dir, source, clients, plan["sha256"], mode="synthetic")
    (run_dir / "plan.json").write_text(json.dumps(plan))
    assert state["status"] == "finished"
    flightcheck, ordinary = state["attempts"]
    assert flightcheck["status"] == "completed" and flightcheck["review_history"] == list(flightcheck_verdicts)
    assert ordinary["status"] == "incomplete" and ordinary["candidate_iterations"] == (4 if repeated else (3 if intermediate else 2))
    expected_exit = 125 if launch_error is not None and target == "Ordinary" else 1
    assert ordinary["checks"][0]["exit_code"] == expected_exit and not ordinary["review_history"]
    return run_dir, ordinary


def render_normal_report(source, run_dir, output):
    command = [
        sys.executable, "-B", "-m", "flightcheck_cli", "benchmark", "report",
        "--run-dir", str(run_dir), "--output-dir", str(output),
    ]
    result = subprocess.run(
        command, cwd=source, env={**os.environ, "PYTHONPATH": str(source / "src")},
        check=True, capture_output=True, text=True,
    )
    paths = json.loads(result.stdout)
    return json.loads(Path(paths["json"]).read_text()), Path(paths["report"]).read_text()


def assert_matched_repair(report, html):
    caught = report["summary"]["what_flightcheck_caught"]
    assert caught["verified_interventions"] == 1
    intervention, = caught["interventions"]
    assert intervention["check"] == 1
    assert intervention["comparison"] == "repaired in FlightCheck; persisted in Ordinary"
    assert intervention["first_review"]["verdict"] == "REVISE"
    statement = intervention["first_review"]["findings"][intervention["review_finding_index"]]
    assert statement.startswith("Required public check 1 failed:")
    assert intervention["final_review"]["verdict"] == "APPROVE"
    assert intervention["first_check"]["exit_code"] == 1
    assert intervention["final_check"]["exit_code"] == 0
    assert intervention["ordinary"]["outcome"] == "failed"
    assert intervention["ordinary"]["check"]["exit_code"] == 1
    revision = intervention["revision"]
    assert revision["candidate"] == intervention["final_review"]["candidate"]
    assert sha256(Path(revision["receipt"]).read_bytes()).hexdigest() == revision["sha256"]
    assert "What FlightCheck caught" in html
    harness = html.split('<details class="harness" data-harness="Codex FlightCheck">', 1)[1]
    feature = harness.split('<article class="feature"', 1)[1].split("</article>", 1)[0]
    heading = re.search(r"<h4[^>]*>What FlightCheck caught</h4>", feature)
    assert heading is not None
    section = feature[heading.start():]
    assert "repaired in FlightCheck; persisted in Ordinary" in section
    assert "REVISE" in section and "APPROVE" in section
    checks = [intervention[key] for key in ("first_check", "final_check")]
    checks.append(intervention["ordinary"]["check"])
    for check in checks:
        receipt = Path(check["receipt"])
        assert sha256(receipt.read_bytes()).hexdigest() == check["receipt_sha256"]
        assert receipt.as_uri() in section
    return caught


def test_normal_report_proves_matched_public_repair_and_rejects_tampered_receipt(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    run_dir, ordinary = controlled_run(ROOT, tmp_path)
    originals = {path: path.read_bytes() for path in run_dir.rglob("*.json")}
    report, html = render_normal_report(ROOT, run_dir, tmp_path / "matched-report")
    assert_matched_repair(report, html)
    assert {path: path.read_bytes() for path in originals} == originals

    # A damaged Ordinary check cannot support an assertion that the failure persisted.
    # All changes here are confined to the synthetic test's disposable fixture.
    receipt = Path(ordinary["checks"][0]["receipt"])
    receipt.write_bytes(receipt.read_bytes() + b" ")
    report, html = render_normal_report(ROOT, run_dir, tmp_path / "unverified-report")
    caught = report["summary"]["what_flightcheck_caught"]
    assert caught["verified_interventions"] == 1
    intervention, = caught["interventions"]
    assert intervention["ordinary"]["outcome"] == "unknown"
    assert intervention["ordinary"]["check"] is None
    assert "persisted in ordinary" not in html.lower()


@pytest.mark.parametrize("findings", [
    pytest.param(("Rename a helper for clarity.",), id="unrelated"),
    pytest.param((), id="empty"),
    pytest.param(("Required public check 2 failed: a different validation is broken.",), id="wrong-check"),
])
def test_normal_report_does_not_credit_review_without_check_citation(tmp_path, monkeypatch, findings):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    run_dir, _ = controlled_run(ROOT, tmp_path, revise_findings=findings)
    report, html = render_normal_report(ROOT, run_dir, tmp_path / "report-without-citation")
    flightcheck = next(row for row in report["attempts"] if row["workflow"] == "FlightCheck")
    comparison = flightcheck["submission_comparison"]
    assert comparison["public_checks_repaired"]
    assert comparison["public_repair_review"] is None
    repair, = comparison["public_repairs"]
    assert repair["check"] == 1
    assert repair["first"]["exit_code"] == 1 and repair["final"]["exit_code"] == 0
    assert report["summary"]["what_flightcheck_caught"] == {"verified_interventions": 0, "interventions": []}
    assert "Zero verified interventions." in html
    assert "Public checks repaired" in html
    assert "persisted in Ordinary" not in html
    assert "Public check failure blocked approval" not in html
    for stage in ("first", "final"):
        assert Path(repair[stage]["receipt"]).as_uri() in html


def test_normal_report_counts_failure_exposed_on_an_intermediate_candidate(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    run_dir, ordinary = controlled_run(ROOT, tmp_path, intermediate=True)
    report, html = render_normal_report(ROOT, run_dir, tmp_path / "matched-report")
    caught = assert_matched_repair(report, html)
    intervention, = caught["interventions"]
    first = report["attempts"][0]["submission_comparison"]["public_first"]
    assert first["status"] == "passed"
    assert intervention["first_review"]["candidate"] != first["candidate"]
    receipt = Path(ordinary["checks"][0]["receipt"])
    receipt.write_bytes(receipt.read_bytes() + b" ")
    report, _ = render_normal_report(ROOT, run_dir, tmp_path / "tampered-repeat-report")
    ordinary = report["summary"]["what_flightcheck_caught"]["interventions"][0]["ordinary"]
    assert ordinary["outcome"] == "unknown" and ordinary["check"] is None



def test_missing_earlier_receipt_cannot_credit_later_occurrence_to_earlier_review(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    run_dir, _ = controlled_run(ROOT, tmp_path, repeated=True)
    state = json.loads((run_dir / "state.json").read_text())
    attempt = state["attempts"][0]
    reviews = [turn for turn in attempt["provider_receipts"] if turn["phase"] == "reviewer"]
    first, other, later, _ = reviews
    assert first["candidate"] == later["candidate"]
    folder = run_dir / attempt["id"] / "native-checks"
    matching = []
    for path in folder.glob("native-*/evidence/check-*/run.json"):
        packet = json.loads(path.read_text())
        if packet["candidate"] == first["candidate"]:
            matching.append((packet["started_at"], path))
        if packet["candidate"] == other["candidate"]:
            path.write_bytes(b"{}")
    (_, first_check), (_, later_check) = sorted(matching)
    first_check.write_bytes(b"{}")
    report, html = render_normal_report(ROOT, run_dir, tmp_path / "matched-report")
    result, = assert_matched_repair(report, html)["interventions"]
    assert result["first_review"]["serial"] != first["serial"]
    assert report["attempts"][0]["submission_comparison"]["public_first"]["status"] == "unavailable"
    assert result["first_check"]["receipt"] != str(first_check)
    assert result["first_review"]["serial"] == later["serial"]
    assert result["first_check"]["receipt"] == str(later_check)


@pytest.mark.parametrize("target", ["Ordinary", "FlightCheck"])
def test_native_launch_error_does_not_count_as_public_check_failure(tmp_path, monkeypatch, target):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    run_dir, _ = controlled_run(ROOT, tmp_path, launch_error=(target, monkeypatch))
    original_receipts = []
    for path in run_dir.glob("*/native-checks/native-*/evidence/check-*/run.json"):
        payload = path.read_bytes()
        packet = json.loads(payload)
        if packet["exit_code"] == 125:
            output = path.with_name("output.log")
            original_receipts.append((path, payload, output, output.read_bytes()))
    (receipt, original, output, diagnostic), = original_receipts
    assert b"Native command unavailable:" in diagnostic
    report, html = render_normal_report(ROOT, run_dir, tmp_path / "launch-error-report")
    caught = report["summary"]["what_flightcheck_caught"]
    ordinary = target == "Ordinary"
    assert caught["verified_interventions"] == int(ordinary)
    attempt = next(item for item in report["attempts"] if item["id"] == receipt.relative_to(run_dir).parts[0])
    comparison = attempt["submission_comparison"]
    stage = "public_final" if ordinary else "public_first"
    check, = comparison[stage]["checks"]
    assert check["status"] == "unavailable" and check["exit_code"] is None
    assert check["native_exit_code"] == 125 and check["receipt"] == str(receipt)
    assert check["receipt_sha256"] == sha256(original).hexdigest()
    assert check["diagnostic_log"] == str(output)
    assert receipt.as_uri() in html and output.as_uri() in html
    assert "persisted in Ordinary" not in html
    if ordinary:
        repair, = caught["interventions"]
        assert repair["ordinary"]["outcome"] == "unknown" and repair["ordinary"]["check"] is None
        assert repair["ordinary"]["unavailable_check"] == check
        assert "repaired in FlightCheck; Ordinary outcome unknown" in html
    else:
        assert "Zero verified interventions." in html
    assert receipt.read_bytes() == original and output.read_bytes() == diagnostic


if __name__ == "__main__":
    source, directory = (Path(name).resolve() for name in sys.argv[1:])
    sys.path.insert(0, str(source / "src"))
    run_dir, _ = controlled_run(source, directory)
    output = directory / "matched-report"
    report, html = render_normal_report(source, run_dir, output)
    assert_matched_repair(report, html)
    print(output)
