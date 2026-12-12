"""Check reporting of native launch diagnostics on intermediate submissions."""

from hashlib import sha256
import json
from pathlib import Path

from test_benchmark_caught import ROOT, controlled_run, render_normal_report


def test_intermediate_launch_error_is_reported_without_intervention_credit(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    run, _ = controlled_run(ROOT, tmp_path, intermediate=True, launch_error=("FlightCheck", monkeypatch))
    state = json.loads((run / "state.json").read_text())
    flightcheck, _ = state["attempts"]
    submitted = [event["candidate"] for event in state["events"]
                 if event["attempt"] == flightcheck["id"] and event["event"] == "candidate-submitted"]
    assert len(submitted) == 3 and submitted[0] == submitted[2] != submitted[1]
    folder = run / flightcheck["id"] / "native-checks"
    receipts = [(path, json.loads(path.read_text())) for path in folder.glob("native-*/evidence/check-*/run.json")]
    (receipt, record), = [(path, packet) for path, packet in receipts if packet["exit_code"] == 125]
    assert record["candidate"] == submitted[1]
    output = receipt.with_name("output.log")
    originals = receipt.read_bytes(), output.read_bytes()
    assert b"Native command unavailable:" in originals[1]

    report, html = render_normal_report(ROOT, run, tmp_path / "report")
    before, after = report["attempts"][0]["submission_comparison"], report["summary"]["what_flightcheck_caught"]
    assert before["public_first"]["status"] == before["public_final"]["status"] == "passed"
    assert after == {"verified_interventions": 0, "interventions": []}
    diagnostic, = before.get("public_check_diagnostics", [])
    assert diagnostic["submission"] == 2 and diagnostic["candidate"] == submitted[1]
    assert diagnostic["status"] == "unavailable" and diagnostic["exit_code"] is None
    assert diagnostic["native_exit_code"] == 125 and Path(diagnostic["receipt"]) == receipt
    assert Path(diagnostic["diagnostic_log"]) == output
    assert diagnostic["receipt_sha256"] == sha256(originals[0]).hexdigest()
    assert diagnostic["diagnostic_sha256"] == sha256(originals[1]).hexdigest()
    assert "Submission 2 · Required public check 1" in html
    assert "Zero verified interventions." in html
    assert html.count(receipt.as_uri()) == 1 and html.count(output.as_uri()) == 1
    assert (receipt.read_bytes(), output.read_bytes()) == originals
