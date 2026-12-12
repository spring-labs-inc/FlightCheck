"""Verify the report hierarchy, observation provenance, and run selection."""

import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


class ReportElements(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.elements = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))


def report_record(name, started_at, *, historical=False):
    from flightcheck_cli.benchmark_report import report_data

    reviewer = {"provider": "codex", "model": "Codex reviewer", "effort": "high"}
    audit = {"provider": "codex", "model": "Codex audit", "effort": "high"}
    worker = {"provider": "claude", "model": "Claude worker", "effort": "high", "native_observation": "private"}
    provider, grade = ("codex", "Pass") if historical else ("claude", "Fail")
    harness = f"{provider}-flightcheck"
    plan = {
        "sha256": name, "workflow_revision": "frozen-workflow", "runner_revision": "frozen-runner", "billing": None,
        "report_label": name, "fixtures": [{"id": "feature", "label": "Feature detail", "revision": "frozen-source"}],
        "harnesses": [{"id": harness, "provider": provider, "model": worker["model"], "effort": worker["effort"],
                       "workflow": "flightcheck", "roles": {"worker": worker, "reviewer": reviewer, "audit": audit}}],
        "schedule": [{"id": "attempt", "harness": harness, "fixture": "feature", "repetition": 1}],
        "limits": {"attempt_seconds": 9000, "campaign_seconds": 28800},
    }
    state = {
        "status": "finished", "campaign_started_at": started_at, "accounting": {"campaign_wall_minutes": 10},
        "attempts": [{
            "id": "attempt", "started": True, "status": "completed", "independent_grade": grade, "final_verdict": "APPROVE",
            "wall_minutes": 4.5, "initial_submissions": 1, "resubmissions": 1,
            "usage": {"worker": {"tokens": 41}}, "recorded_roles": {"worker": worker, "reviewer": reviewer, "audit": audit},
            "post_flight_review": {"status": "Reviewed", "findings": ["unscored observation"]},
            "follow_up_tests": [{"outcome": "Fail", "failed_cases": ["additional-test"]}] if historical else [],
        }],
    }
    return report_data(plan, state)


def test_report_collection_filters_runs_and_renders_the_same_metrics(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli.benchmark_report import write_report_collection, write_report_data

    old = report_record("Earlier run", 100, historical=True)
    latest = report_record("Newest run", 200)
    recorded = latest["attempts"][0]["roles"]
    assert recorded["planned"]["worker"] == {"provider": "claude", "model": "Claude worker", "effort": "high"}
    assert recorded["recorded"]["worker"] == recorded["planned"]["worker"]
    first, second, combined = [tmp_path / name for name in ("first", "second", "combined")]
    for directory in (first, second, combined):
        directory.mkdir()
    old_files = write_report_data(old, first)
    latest_files = write_report_data(latest, second)
    paths = write_report_collection([Path(old_files["json"]), Path(latest_files["json"])], combined)
    data = json.loads(Path(paths["json"]).read_text())
    assert data["latest_plan_sha256"] == "Newest run"
    assert [row["plan_sha256"] for row in data["runs"]] == ["Newest run", "Earlier run"]
    assert data["runs"][0]["summary"]["counts"]["confirmed_defects"] == 0
    rows = data["runs"][0]["summary"]["harnesses"]
    names = ["Codex FlightCheck", "Ordinary Codex", "Claude FlightCheck", "Claude Ordinary"]
    assert [row["name"] for row in rows] == names
    claude = rows[2]
    assert claude["independent_grade"] == {"failed": 1, "graded": 1, "passed": 0, "ungraded": 0}
    assert (claude["iterations"], claude["elapsed_minutes"], claude["tokens_used"]) == (
        2, 4.5, {"partial": True, "status": "observed", "tokens": 41})

    html = Path(paths["report"]).read_text()
    elements = ReportElements(html).elements
    run_sections = [attributes for tag, attributes in elements if tag == "section" and attributes.get("class") == "run"]
    assert [item["aria-label"] for item in run_sections] == ["Newest run", "Earlier run"]
    assert "hidden" not in run_sections[0] and "hidden" in run_sections[1]
    harness_rows = [attributes for _, attributes in elements if "data-harness" in attributes]
    assert [item["data-harness"] for item in harness_rows] == names * 2
    assert all("open" not in item for item in harness_rows)
    latest_html, old_html = html.split('<section id="run-1"')
    for label in ("0 passed · 1 failed · 0 ungraded", "4m 30s", "41 known tokens · partial",
                  "Codex reviewer", "Feature detail", "Not scheduled", "What FlightCheck caught"):
        assert label in latest_html
    assert "Follow-up tests (unscored)" not in latest_html
    assert "Follow-up tests (unscored)" in old_html
    obsolete = tmp_path / "obsolete"
    obsolete.mkdir()
    obsolete_paths = write_report_data({**old, "scoring_rule": "flightcheck.benchmark-scoring/2"}, obsolete)
    with pytest.raises(ValueError, match="current scoring rule"):
        write_report_collection([Path(obsolete_paths["json"]), Path(latest_files["json"])], combined)
    assert json.loads(Path(paths["json"]).read_bytes()) == data


def test_historical_usage_counts_cumulative_resume_once(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli.benchmark_report_archive import _historical_usage

    entries = {}
    for role, invocation, session, samples in (
        ("worker", 1, "same worker", [10, 21]),
        ("worker", 2, "same worker", [21, 50]),
        ("code", 1, "separate reviewer", [30]),
    ):
        path = Path(f"runs/attempt/native-rollouts/{role}-{invocation}/rollout.jsonl")
        full = tmp_path / path
        full.parent.mkdir(parents=True)
        frames = [{"type": "session_meta", "payload": {"id": session}}]
        frames.extend({"type": "event_msg", "payload": {"type": "token_count",
                       "info": {"total_token_usage": {"total_tokens": total}}}} for total in samples)
        content = ("\n".join(map(json.dumps, frames)) + "\n").encode()
        full.write_bytes(content)
        entries[path] = {"sha256": hashlib.sha256(content).hexdigest()}
    usage = _historical_usage(tmp_path, entries, 3)
    assert {role: data["tokens"] for role, data in usage.items()} == {"worker": 50, "reviewer": 30}
    assert not any(data["partial"] for data in usage.values())
