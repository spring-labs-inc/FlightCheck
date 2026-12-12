"""Provider-free post-close grade and public repair evidence."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


ROOT = Path(os.environ.get("FLIGHTCHECK_PRODUCT_ROOT", Path(__file__).resolve().parents[1]))


def _patch(before, after):
    return ("diff --git a/message.txt b/message.txt\n--- a/message.txt\n+++ b/message.txt\n"
            f"@@ -1 +1 @@\n-{before}\n+{after}\n")


def _run_repair(tmp_path, monkeypatch, first, final, *, workflow=ROOT):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli.benchmark_clients import client, synthetic_transport
    from flightcheck_cli.benchmark_plan import freeze
    from flightcheck_cli.benchmark_run import run
    from flightcheck_cli.benchmark_smoke import _fixture

    fixture_dir = tmp_path / "fixture"
    fixture_dir.mkdir(mode=0o700)
    fixture = _fixture(fixture_dir)
    fixture["checks"] = [[sys.executable, "-B", "-c",
                          "from pathlib import Path; s = Path('message.txt').read_text().strip(); "
                          "raise SystemExit(not (s == 'after' or s.endswith('ready')))"]]
    Path(fixture["grader"][-1]).write_text("from pathlib import Path\n"
                                         "s = Path('message.txt').read_text().strip()\n"
                                         "raise SystemExit(not (s == 'after' or s.startswith('good')))\n")
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=workflow, text=True).strip()
    plan = freeze({"mode": "synthetic", "profile": "synthetic", "fixtures": [fixture],
                   "harnesses": ["codex-flightcheck"]}, workflow, revision)
    patches = iter((_patch("before", first), _patch(first, final)))
    verdicts = iter(("REVISE", "APPROVE"))

    def response(request):
        phase = request["phase"]
        session = f"offline-evidence-{phase}"
        if phase == "worker":
            return {"patch": next(patches), "session": session}
        if phase == "reviewer":
            verdict = next(verdicts)
            findings = ["Required public check 1 failed: it rejected the first submission"] if verdict == "REVISE" else []
            return {"verdict": verdict, "findings": findings, "session": session}
        return {"findings": [], "session": session}

    location = tmp_path / "benchmark"
    clients = {"codex": client("codex", transport=synthetic_transport("codex", response))}
    state = run(plan, location, workflow, clients, plan["sha256"], mode="synthetic")
    assert state["status"] == "finished" and state["attempts"][0]["candidate_iterations"] == 2
    return plan, state, location


@pytest.mark.parametrize(("first", "final", "grades"), [
    ("bad draft", "good ready", ("Fail", "Pass")),
    ("good draft", "bad ready", ("Pass", "Fail")),
    ("good draft", "good ready", ("Pass", "Pass")),
])
def test_closed_submissions_regrade_and_keep_original_public_repair(tmp_path, monkeypatch, first, final, grades):
    plan, state, location = _run_repair(tmp_path, monkeypatch, first, final)
    from flightcheck_cli.benchmark_submission_evidence import collect_submission_evidence

    hashes = {path: hashlib.sha256(path.read_bytes()).hexdigest()
              for path in location.rglob("*.json") if path.is_file()}
    output = tmp_path / "post-close"
    assert collect_submission_evidence(plan, {**state, "status": "running"}, location, output, ROOT) == {}
    assert not output.exists()
    evidence, = collect_submission_evidence(plan, state, location, output, ROOT).values()
    assert (evidence["first"]["grade"], evidence["final"]["grade"]) == grades
    assert evidence["first"]["candidate"] != evidence["final"]["candidate"]
    assert evidence["final"]["matches_original"] is True
    assert (evidence["public_first"]["status"], evidence["public_final"]["status"]) == ("failed", "passed")
    assert [evidence[f"public_{stage}"]["checks"][0]["exit_code"] for stage in ("first", "final")] == [1, 0]
    review = evidence["public_repair_review"]
    assert review["first_review"]["candidate"] == evidence["first"]["candidate"]
    assert review["final_review"]["candidate"] == evidence["final"]["candidate"]
    assert [review[stage]["verdict"] for stage in ("first_review", "final_review")] == ["REVISE", "APPROVE"]
    repaired, = review["repaired_checks"]
    assert (repaired["first"]["exit_code"], repaired["final"]["exit_code"]) == (1, 0)
    from flightcheck_cli.benchmark_report import render, report_data

    report = report_data(plan, state, submission_evidence={state["attempts"][0]["id"]: evidence})
    html = render(report, "offline")
    assert "Public check failure blocked approval" in html
    assert "Required public check 1 failed: it rejected the first submission" in html
    assert report["attempts"][0]["independent_grade"] == grades[-1]
    for stage in ("first", "final"):
        receipt = Path(evidence[stage]["evidence"]["receipt"])
        assert output.resolve() in receipt.parents
        assert evidence[stage]["evidence"]["receipt_sha256"] == hashlib.sha256(receipt.read_bytes()).hexdigest()
    assert {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in hashes} == hashes


def test_tampered_first_patch_unavailable_and_exact_final_remains_replayable(tmp_path, monkeypatch):
    plan, state, location = _run_repair(tmp_path, monkeypatch, "bad draft", "good ready")
    from flightcheck_cli.benchmark_submission_evidence import collect_submission_evidence

    attempt, = state["attempts"]
    first_receipt = Path(attempt["provider_receipts"][0]["receipt"])
    first_receipt.write_bytes(first_receipt.read_bytes() + b" ")
    evidence, = collect_submission_evidence(plan, state, location, tmp_path / "post-close", ROOT).values()
    assert evidence["first"]["status"] == "unavailable" and evidence["first"]["grade"] is None
    assert evidence["final"]["candidate"] == attempt["final_candidate"]
    assert evidence["final"]["grade"] == "Pass"
    assert evidence["final"]["evidence"]["source"] == "retained final checkout"



def test_changed_frozen_grader_is_never_executed(tmp_path, monkeypatch):
    plan, state, location = _run_repair(tmp_path, monkeypatch, "bad draft", "good ready")
    from flightcheck_cli.benchmark_submission_evidence import collect_submission_evidence

    fixture, = plan["fixtures"]
    marker = tmp_path / "unexpected"
    Path(fixture["grader"][-1]).write_text(f"from pathlib import Path\nPath({str(marker)!r}).touch()\n")
    evidence, = collect_submission_evidence(plan, state, location, tmp_path / "post-close", ROOT).values()
    assert evidence["first"]["status"] == evidence["final"]["status"] == "unavailable"
    assert evidence["public_first"]["status"] == "failed" and evidence["public_final"]["status"] == "passed"
    assert not marker.exists()


def test_unverified_reviewer_receipt_does_not_attribute_public_repair(tmp_path, monkeypatch):
    plan, state, location = _run_repair(tmp_path, monkeypatch, "bad draft", "good ready")
    from flightcheck_cli.benchmark_submission_evidence import collect_submission_evidence

    attempt, = state["attempts"]
    receipt = next(turn for turn in attempt["provider_receipts"] if turn["phase"] == "reviewer")
    path = Path(receipt["receipt"])
    path.write_bytes(path.read_bytes() + b" ")
    evidence, = collect_submission_evidence(plan, state, location, tmp_path / "post-close", ROOT).values()
    assert "public_repair_review" not in evidence
    assert (evidence["public_first"]["status"], evidence["public_final"]["status"]) == ("failed", "passed")


def test_report_regrades_with_the_frozen_recorder_after_an_update(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli.benchmark_cli import put_plan
    from flightcheck_cli.benchmark_report import write_report

    workflow = tmp_path / "workflow-source"
    for folder in ("src/flightcheck_cli", "workflow/scripts", "workflow/skills/flightcheck"):
        shutil.copytree(ROOT / folder, workflow / folder, ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("setup/install.py", "docs/benchmark-pins.json"):
        target = workflow / name
        target.parent.mkdir()
        shutil.copyfile(ROOT / name, target)

    def git(*args):
        subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                        "-c", "commit.gpgsign=false", "-c", "core.hooksPath=" + os.devnull, *args],
                       cwd=workflow, check=True, capture_output=True)

    git("init", "--quiet", "--template=")
    git("add", ".")
    git("commit", "-m", "Freeze recorder and dependencies")
    plan, state, location = _run_repair(tmp_path, monkeypatch, "bad draft", "good ready", workflow=workflow)
    put_plan(location, plan)
    write_report(plan, state, location)

    def hashes():
        return {path: hashlib.sha256(path.read_bytes()).hexdigest()
                for path in location.rglob("*") if path.is_file() and not path.is_symlink()}

    original = hashes()
    recorder = workflow / "workflow/scripts/capture_check.py"
    recorder.write_text("raise SystemExit('The upgraded recorder must never replay this archive')\n")
    git("add", str(recorder))
    git("commit", "-m", "Upgrade recorder")
    def report(output, runtime=workflow, frozen_source=None):
        environment = dict(os.environ, PYTHONPATH=str(runtime / "src"), PYTHONDONTWRITEBYTECODE="1")
        command = [sys.executable, "-B", "-m", "flightcheck_cli", "benchmark", "report",
                   "--run-dir", str(location), "--output-dir", str(output), "--grade-submissions"]
        if frozen_source is not None:
            command += ["--workflow-source", str(frozen_source)]
        result = subprocess.run(command, cwd=runtime, env=environment, check=True, capture_output=True, text=True)
        paths = json.loads(result.stdout)
        data = json.loads(Path(paths["json"]).read_bytes())
        html = Path(paths["report"]).read_text()
        return data["attempts"][0], html

    output = tmp_path / "verified-replay"
    row, html = report(output)
    comparison = row["submission_comparison"]
    assert row["independent_grade"] == "Pass"
    assert (comparison["first"]["grade"], comparison["final"]["grade"]) == ("Fail", "Pass")
    assert "First submission Fail" in html and "Final submission Pass" in html
    assert all(Path(comparison[stage]["evidence"]["receipt"]).is_file() for stage in ("first", "final"))
    assert hashes() == original

    shallow, sparse = tmp_path / "shallow-runtime", tmp_path / "sparse-workflow"
    git("clone", "--quiet", "--depth", "1", "--no-tags", workflow.as_uri(), str(shallow))
    old_commit = plan["workflow_revision"]
    assert subprocess.run(["git", "-C", str(shallow), "cat-file", "-e", old_commit],
                          capture_output=True).returncode != 0
    git("clone", "--quiet", "--no-checkout", workflow.as_uri(), str(sparse))
    git("-C", str(sparse), "sparse-checkout", "set", "src")
    git("-C", str(sparse), "checkout", "--quiet", "--detach", old_commit)
    assert not (sparse / "workflow/scripts/capture_check.py").exists()

    row, html = report(tmp_path / "explicit-replay", shallow, sparse)
    comparison = row["submission_comparison"]
    assert (comparison["first"]["grade"], comparison["final"]["grade"]) == ("Fail", "Pass")
    assert "First submission Fail" in html and "Final submission Pass" in html
    assert row["independent_grade"] == "Pass" and hashes() == original

    # A substituted digest must not admit the current recorder or execute grading.
    state["admitted_readiness"]["inputs"]["recorder_sha256"] = hashlib.sha256(recorder.read_bytes()).hexdigest()
    (location / "state.json").write_text(json.dumps(state))
    altered = hashes()
    rejected = tmp_path / "altered-recorder"
    row, _ = report(rejected, shallow, sparse)
    assert row["independent_grade"] == "Pass"
    for stage in ("first", "final"):
        result = row["submission_comparison"][stage]
        assert result["status"] == "unavailable"
        assert "recorder inputs could not be verified" in result["reason"]
    assert not list((rejected / "submission-evidence").iterdir())
    assert hashes() == altered
