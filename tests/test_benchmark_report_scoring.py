"""Offline checks for versioned quality scoring and original-run preservation."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def records(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli.benchmark_report import write_report

    arms = ("codex-flightcheck", "codex-ordinary")
    plan = {"sha256": "a" * 64, "mode": "live", "profile": "qualification",
            "fixtures": [{"id": "fixture", "revision": "b" * 40}],
            "workflow_revision": "c" * 40, "runner_revision": "d" * 64, "billing": "user-managed",
            "harnesses": [{"id": arm, "provider": "codex", "workflow": arm.split("-")[1],
                           "model": "Example", "effort": "high"} for arm in arms],
            "schedule": [{"id": arm, "fixture": "fixture", "harness": arm, "repetition": 1} for arm in arms],
            "limits": {"attempt_seconds": 9000, "campaign_seconds": 28800}}
    state = {"status": "finished", "plan_sha256": plan["sha256"], "attempts": [
        {"id": arms[0], "status": "completed", "started": True, "independent_grade": "Fail",
         "final_verdict": "APPROVE", "final_candidate": "e" * 64, "approved_candidate": "f" * 64,
         "post_flight_review": {"status": "Reviewed", "findings": ["An unverified allegation"]}},
        {"id": arms[1], "status": "completed", "started": True, "independent_grade": "Pass",
         "final_candidate": "1" * 64, "reached_endpoint": True,
         "usage": {"reviewer": {"tokens": 0}}, "post_flight_review": {"status": "Reviewed", "findings": []}},
    ]}
    run = tmp_path / "run"
    run.mkdir(mode=0o700)
    (run / "plan.json").write_text(json.dumps(plan))
    (run / "state.json").write_text(json.dumps(state))
    original = write_report(plan, state, run)
    return plan, state, run, original


def test_observations_never_change_candidate_correctness_or_review_scores(records):
    from flightcheck_cli.benchmark_report import render, report_data

    plan, state, _, _ = records
    base = report_data(plan, state)
    changed = deepcopy(state)
    changed["attempts"][0]["post_flight_review"]["findings"] += ["A passing observation",
                                                               "An unverified allegation",
                                                               "The allegation reworded"]
    result = report_data(plan, changed)
    base_counts = base["summary"]["counts"]
    scores = result["summary"]["counts"]
    assert scores == {**base_counts, "audit_observations": 4}
    assert scores["grading_failures"] == 1 and scores["pass_rate"] == .5
    assert scores["review_effectiveness"] == {"applicable": True, "approved": 0, "failed_after_approval": 0}
    pair, = result["summary"]["pairs"]
    assert pair["arms"]["Ordinary"]["usage"]["tokens"] is None
    assert pair["arms"]["Ordinary"]["review_effectiveness"]["failed_after_approval"] is None
    html = render(result, "digest")
    assert "Missed defects" not in html
    assert "Audit completed · 4 observations" in html
    assert "Usage unknown" in html

    changed["attempts"][0]["approved_candidate"] = changed["attempts"][0]["final_candidate"]
    assert report_data(plan, changed)["summary"]["counts"]["review_effectiveness"] == {
        "applicable": True, "approved": 1, "failed_after_approval": 1,
    }


def test_terminal_report_and_archive_outputs_preserve_original_bytes(records, tmp_path, monkeypatch):
    from flightcheck_cli.benchmark_cli import derivative_output, live_report
    from flightcheck_cli.benchmark_report_archive import write_derivative
    from flightcheck_cli import benchmark_submission_evidence

    plan, state, run, report = records

    def unexpected_replay(*_args):
        pytest.fail("A retained terminal report does not replay grading")

    monkeypatch.setattr(benchmark_submission_evidence, "collect_submission_evidence", unexpected_replay)
    originals = {path.name: path.read_bytes() for path in run.iterdir()}
    assert live_report(plan, state, run, ROOT) == report
    with pytest.raises(ValueError, match="separate output"):
        derivative_output(run / "children", run, ROOT)
    assert not (run / "children").exists()
    output = derivative_output(tmp_path / "report-v2", run, ROOT)
    with pytest.raises(ValueError, match="state changed"):
        write_derivative(plan, state, run, output, ROOT, state_digest="0" * 64)
    received = write_derivative(plan, state, run, output, ROOT,
                                state_digest=sha256(originals["state.json"]).hexdigest())
    revised = json.loads(Path(received["json"]).read_text())
    assert revised["original_run"]["artifacts_sha256"]["benchmark-report.json"] == sha256(
        originals["benchmark-report.json"]).hexdigest()
    assert {name: (run / name).read_bytes() for name in originals} == originals


def test_later_confirmed_defect_requires_bound_witness_and_preserves_grade(records, tmp_path):
    from flightcheck_cli.benchmark_report import report_data
    from flightcheck_cli.benchmark_report_archive import annotation_data

    plan, state, _, _ = records
    candidate = state["attempts"][1]["final_candidate"]
    witness = tmp_path / "witness.json"
    requirements = {"id": "fixture:confirmed", "requirement": "A retained line is unchanged", "candidate": candidate}
    witness.write_text(json.dumps({**requirements, "candidate": "0" * 64, "reproduced": True}))
    manifest = tmp_path / "annotations.json"

    def annotations():
        entry = {**requirements, "kind": "later_confirmed_diagnostic", "witness": {"path": str(witness)},
                 "evidence": [{"path": str(witness), "sha256": sha256(witness.read_bytes()).hexdigest()}]}
        manifest.write_text(json.dumps({"schema": "flightcheck.benchmark-annotations/1", "plan_sha256": plan["sha256"],
                                        "attempts": {"codex-ordinary": {"confirmed_defects": [entry, entry]}}}))
        return annotation_data(manifest, state)

    with pytest.raises(ValueError, match="does not bind"):
        annotations()
    witness.write_text(json.dumps({**requirements, "reproduced": True}))
    output = report_data(plan, state, annotations=annotations())
    assert output["summary"]["counts"]["confirmed_defects"] == 1
    assert output["attempts"][1]["independent_grade"] == "Pass"


def test_fixture_proof_accepts_valid_partial_and_rejects_broken_partial(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli.benchmark_fixture_proof import verify_fixture
    from flightcheck_cli.benchmark_plan import freeze
    from flightcheck_cli.benchmark_smoke import PATCH, _fixture

    fixture_root = tmp_path / "fixture"
    fixture_root.mkdir(mode=0o700)
    fixture = _fixture(fixture_root)
    fixture["checks"][0][-1] = fixture["checks"][0][-1].replace("'after'", "'after', 'partial'")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(fixture))
    manifest.chmod(0o600)
    plan = freeze({"profile": "replay", "manifest": str(manifest)}, ROOT, "offline")
    patch = tmp_path / "partial.patch"
    output = tmp_path / "proof"
    output.mkdir(mode=0o700)
    patch.write_text(PATCH.replace("+after", "+partial"))
    result = verify_fixture(plan, fixture["id"], patch, output, ROOT)
    proof = json.loads(Path(result["proof"]).read_text())
    assert proof["records"]["known_partial"]["checks"]["private-grader"]["exit_code"] == 1
    patch.write_text(PATCH.replace("+after", "+broken"))
    with pytest.raises(ValueError, match="did not distinguish"):
        verify_fixture(plan, fixture["id"], patch, output, ROOT)
