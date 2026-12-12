"""Keep time-only receipts unattributed when a repeated candidate makes ownership ambiguous."""

import json
from pathlib import Path

from test_benchmark_caught import ROOT, render_normal_report
from test_benchmark_final_receipt_window import same_candidate_cutoff


def test_legacy_uncommitted_receipt_remains_unattributed(tmp_path, monkeypatch):
    directory, first, final, surviving, original = same_candidate_cutoff(
        tmp_path, monkeypatch, after_dispatch=True)
    first_receipt, = [
        path for path in surviving.parents[3].glob("native-*/evidence/check-*/run.json")
        if json.loads(path.read_text())["exit_code"] == 1
    ]
    surviving_record = json.loads(original[0])
    assert first["candidate"] == final["candidate"] == surviving_record["candidate"]
    assert first["at"] <= surviving_record["started_at"] <= surviving_record["finished_at"] < final["at"]

    state = directory / "state.json"
    state_bytes, first_bytes = state.read_bytes(), first_receipt.read_bytes()
    archived = json.loads(state_bytes)
    attempt, = archived["attempts"]
    events = [event for event in archived["events"] if event["event"] != "public-check-recorded"]
    dispatch = max(index for index, event in enumerate(events)
                   if event["event"] == "reserved" and event.get("operation") == "check:0")
    events = events[:dispatch + 1]
    assert events[-1]["at"] >= final["at"]
    reason = "A reserved operation has an uncertain outcome; no duplicate dispatch"
    events.append({"attempt": attempt["id"], "event": "terminal", "at": events[-1]["at"] + 1,
                   "operation": "check:0", "reason": reason})
    assert all(before["at"] <= after["at"] for before, after in zip(events, events[1:]))
    archived["events"] = events
    attempt.update(checks=[], status="incomplete", stopped_operation="check:0", reason=reason)

    # Only this disposable archive loses the first receipt and its final journal link.
    try:
        first_receipt.unlink()
        state.write_text(json.dumps(archived))
        report, html = render_normal_report(ROOT, directory, tmp_path / "legacy-interrupted-report")
    finally:
        first_receipt.write_bytes(first_bytes)
        state.write_bytes(state_bytes)

    comparison = report["attempts"][0]["submission_comparison"]
    assert comparison["public_first"]["status"] == comparison["public_final"]["status"] == "unavailable"
    assert comparison["public_check_diagnostics"] == []
    assert report["attempts"][0]["reason"] == reason
    assert report["summary"]["what_flightcheck_caught"] == {"verified_interventions": 0, "interventions": []}
    assert surviving.as_uri() not in html and surviving.with_name("output.log").as_uri() not in html
    assert (surviving.read_bytes(), surviving.with_name("output.log").read_bytes()) == original
    assert (state.read_bytes(), first_receipt.read_bytes()) == (state_bytes, first_bytes)
