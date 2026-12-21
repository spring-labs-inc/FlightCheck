import itertools
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workflow/scripts"))
import flight_metrics as metrics


def store(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


def native_log(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


def counters(total):
    return {"input_tokens": total, "cached_input_tokens": total // 2,
            "cache_write_input_tokens": 0, "output_tokens": 5, "reasoning_output_tokens": 2}


def codex_snapshot(session, total):
    return [{"type": "session_meta", "payload": {"id": session}},
            {"type": "event_msg", "payload": {"type": "token_count",
                "info": {"total_token_usage": counters(total)}}}]


def observation(path, role, client, at):
    return {"kind": "native", "id": path.name, "role": role, "client": client,
            "category": "review" if role in ("CODE", "EVIDENCE") else "implementation",
            "outcome": "completed", "observed_at": at, "source": str(path),
            **metrics.native_usage(path, client)}


def test_native_metrics_deduplicate_cumulative_resume_and_distinguish_client_counters(tmp_path):
    first, resumed, claude = (tmp_path / name for name in ("first.jsonl", "resume.jsonl", "claude.jsonl"))
    native_log(first, codex_snapshot("c1", 20))
    native_log(resumed, codex_snapshot("c1", 40))
    native_log(claude, [{"type": "result", "session_id": "a1",
                        "usage": {"input_tokens": 9, "cache_read_input_tokens": 7,
                                  "cache_creation_input_tokens": 3, "output_tokens": 4}}])
    a = observation(first, "controller", "codex", 1)
    b = observation(resumed, "controller", "codex", 2)
    c = observation(claude, "CODE", "claude", 3)
    usage = metrics.session_usage([a, b, b, c])
    assert usage["controller"]["counters"]["input_tokens"] == 40
    assert usage["controller"]["counters"]["cached_input_tokens"] == 20
    assert usage["controller"]["sessions"][0]["cumulative_scope_uncertain"]
    assert usage["CODE"]["counters"]["input_tokens"] == 9
    assert usage["CODE"]["counters"]["cached_input_tokens"] == 7
    assert usage["CODE"]["counters"]["reasoning_output_tokens"] is None
    assert usage["EVIDENCE"]["partial"]
    assert usage["worker"]["counters"]["input_tokens"] is None
    with pytest.raises(ValueError, match="different or mixed session"):
        metrics.native_usage(first, "codex", "wrong")


def test_noncomparable_reset_and_shared_role_counters_not_double_counted(tmp_path):
    path = tmp_path / "reset.jsonl"
    native_log(path, codex_snapshot("s", 30) + codex_snapshot("s", 15))
    row = observation(path, "worker", "codex", 1)
    assert row["noncomparable"]
    assert metrics.session_usage([row])["worker"]["counters"]["input_tokens"] is None
    native_log(path, codex_snapshot("s", 30))
    row = observation(path, "worker", "codex", 2)
    usage = metrics.session_usage([row, dict(row, role="controller")])
    assert usage["worker"]["sessions"][0]["status"] == "shared-role-unattributed"
    assert usage["controller"]["counters"]["input_tokens"] is None


def test_incremental_log_append_does_not_double_count_prior_turns(tmp_path):
    growing, separate = tmp_path / "growing.jsonl", tmp_path / "invocation.jsonl"
    thread = {"type": "thread.started", "thread_id": "s"}
    turn = lambda total: {"type": "turn.completed", "usage": counters(total)}
    native_log(growing, [thread, turn(10)])
    first = observation(growing, "CODE", "codex", 1)
    native_log(growing, [thread, turn(10), turn(7)])
    extended = observation(growing, "CODE", "codex", 2)
    assert metrics.session_usage([first, extended, extended])["CODE"]["counters"]["input_tokens"] in (17, None)
    native_log(separate, [thread, turn(3)])
    independent = observation(separate, "CODE", "codex", 3)
    # Two independent native invocation logs with disjoint observations count
    # each turn once. An ambiguous overlap must never be reported as observed.
    assert metrics.session_usage([extended, independent])["CODE"]["counters"]["input_tokens"] == 20


def test_forked_codex_worker_excludes_inherited_parent_metadata_and_tokens(tmp_path):
    path = tmp_path / "fork.jsonl"
    child_start = "2026-01-01T00:00:02Z"
    native_log(path, [
        {"type": "session_meta", "timestamp": child_start, "payload": {
            "id": "child", "forked_from_id": "parent", "parent_thread_id": "parent",
            "subagent_history_start_ordinal": 2}},
        {"type": "session_meta", "timestamp": child_start, "payload": {"id": "parent"}},
        {**codex_snapshot("parent", 500)[1], "timestamp": "2026-01-01T00:00:01Z"},
        {**codex_snapshot("child", 40)[1], "timestamp": "2026-01-01T00:00:03Z"},
    ])
    observed = metrics.native_usage(path, "codex", "child")
    assert observed["session_verified"]
    assert observed["inherited_context"]
    assert observed["counters"]["input_tokens"] == 40
    assert not observed["noncomparable"]


def test_metrics_use_captured_contributor_preference_and_preserve_interrupted_append(tmp_path):
    root = tmp_path / "private"
    root.mkdir(mode=0o700)
    fallback = {"code_review": True, "detailed_evidence": False, "evidence_review": False}
    selected = {"code_review": False, "detailed_evidence": True, "evidence_review": True}
    record = {"repository": {"id": "fixture", "git_common_dir": "/fixture/.git"},
              "flight": "fixture", "configuration": {"revision": "r", "values": {"review_policy": fallback}},
              "contributor_review_policy": {"policy": selected}}
    assert metrics.policy_history({"review_policy": fallback}, record)["effective"] == selected
    path = root / metrics.EVENTS
    path.write_text('{"interrupted":')
    path.chmod(0o600)
    metrics.append_event(root, {"kind": "test"})
    failures = []
    assert metrics.events(root, failures) == [{"kind": "test"}]
    assert failures == [metrics.EVENTS + ":1"]
    assert path.read_text().startswith('{"interrupted":\n')


@pytest.mark.parametrize("code,detail,evidence", [
    combination for combination in itertools.product((False, True), repeat=3)
    if combination[1] or not combination[2]
])
def test_measurements_independent_of_optional_review_and_collection(tmp_path, monkeypatch, code, detail, evidence):
    root = tmp_path / "private"
    root.mkdir(mode=0o700)
    policy = {"code_review": code, "detailed_evidence": detail, "evidence_review": evidence}
    task = {"scope": "bounded scope", "candidate": "current", "review_policy": policy,
            "checkout_binding": {"registry": "explicit", "flight": "fixture"},
            "gates": [{"id": "required", "request": {"scope": "native"}}]}
    task_path = root / "task.json"
    store(task_path, task)
    monkeypatch.setattr(metrics, "association", lambda task: {})
    with metrics.track_handoff(["preflight", "--task", str(task_path), "--evidence-dir", str(root)]):
        pass
    for index, (start, end, result) in enumerate(((1, 6, 1), (3, 7, 0))):
        store(root / f"check-{index}" / "run.json", {"candidate": "current",
            "coverage": {"requested": "native", "reported": {"passed": index}},
            "status": "finished", "exit_code": result, "started_at": start, "finished_at": end,
            "checkout_context": {"review_policy": policy}})
    store(root / "reuse-1" / "reuse.json", {"candidate": "current", "gate": "required", "source_run_id": "check-1"})
    if code or evidence:
        role = "EVIDENCE" if evidence else "CODE"
        finding = {"kind": "functional", "id": "f"}
        process = {"kind": "process", "id": "p"}
        for index, verdict in enumerate(("REVISE", "APPROVE")):
            store(root / "reviews" / f"r{index}.json", {"role": role, "verdict": verdict,
                "candidate": "current", "findings": [finding, process],
                "test_requests": [{"id": "request"}]})
        admission = {"role": role, "phase": "final", "candidate": "current", "state": "interrupted",
                     "decision_basis_sha256": "basis", "started_at": 7, "finished_at": 10}
        store(root / "review-admissions" / "one.json", admission)
        store(root / "review-admission.json", admission)
    summary = metrics.write_summary(root, task)
    assert summary["policy"]["effective"] == policy
    assert summary["operations"]["required_check_attempts"] == 2
    assert summary["operations"]["check_attempt_outcomes"] == {"failed": 1, "passed": 1, "reused": 1}
    assert summary["time"]["summed_work_seconds"]["required_check"] == 9
    assert metrics.union_seconds([(1, 6), (3, 7)]) == 6
    assert summary["operations"]["optional_evidence_commands"] == 0
    assert summary["operations"]["revise_judgments"] == int(code or evidence)
    assert len(summary["findings"]) == (2 if code or evidence else 0)
    assert sum(summary["operations"]["review_dispatches"].values()) == int(code or evidence)
    assert summary["time"]["summed_work_seconds"]["review"] == (3 if code or evidence else 0)
    assert not (root / "governing-evidence.json").exists()
    assert not (root / "review-obligations.json").exists()
    assert (root / metrics.SUMMARY).is_file()
    assert summary["usage"]["worker"]["partial"]
