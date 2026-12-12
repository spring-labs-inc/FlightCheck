"""Acceptance witnesses for the public benchmark entry point."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]


def cli(*args, expected=0):
    result = subprocess.run(
        [sys.executable, "-B", "-m", "flightcheck_cli", "benchmark", *map(str, args)],
        cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == expected, result.stdout + result.stderr
    return json.loads(result.stdout)


def selection(path, body):
    path.write_text(json.dumps(body))
    path.chmod(0o600)
    return path


def test_plan_parity(tmp_path, monkeypatch):
    default = cli("plan", "--run-dir", tmp_path / "default")
    explicit = selection(tmp_path / "same.json", {"repetitions": 1, "profile": "builtin"})
    assert cli("plan", "--run-dir", tmp_path / "explicit", "--selections", explicit) == default
    assert len(default["fixtures"]) == 4
    assert len(default["schedule"]) == 16
    assert len({entry["id"] for entry in default["schedule"]}) == 16
    assert {entry["model"] for entry in default["harnesses"]} == {"GPT 6.2 Sol", "Opus 5"}
    assert {entry["effort"] for entry in default["harnesses"]} == {"high"}
    assert default["limits"]["attempt_seconds"] == 9000
    assert default["limits"]["campaign_seconds"] == 28800
    assert "audit_seconds" not in default["limits"]
    rerun = selection(tmp_path / "three.json", {"repetitions": 3})
    assert len(cli("plan", "--run-dir", tmp_path / "three", "--selections", rerun)["schedule"]) == 48
    replay = selection(tmp_path / "replay.json", {
        "id": "candidate", "repository": "local fixture", "revision": "a" * 40,
        "reference": "b" * 40, "checkout": str(tmp_path), "brief": "Keep example behavior correct.",
        "allowed_paths": ["example.py"], "checks": [[sys.executable, "-B", "check.py"]],
        "grader": [sys.executable, "-B", "separate-grade.py"],
    })
    replay_settings = selection(tmp_path / "replay-selections.json", {"profile": "replay", "manifest": str(replay)})
    assert len(cli("plan", "--run-dir", tmp_path / "replay", "--selections", replay_settings)["schedule"]) == 4
    body = json.loads(replay.read_bytes())
    selection(replay, {**body, "allowed_paths": ["../outside"]})
    assert cli("plan", "--run-dir", tmp_path / "unsafe", "--selections", replay_settings, expected=1)["status"] == "blocked"
    assert cli("run", "--run-dir", tmp_path / "default", "--approve", "different", expected=1)["status"] == "blocked"
    assert "qualification" in cli("run", "--run-dir", tmp_path / "default", "--approve", default["sha256"], expected=1)["reason"]
    named_model = {"id": "codex-flightcheck", "model": "Example Model 7", "model_id": "example-model-7"}
    price = {"tier": "Standard", "as_of": "2026-12-08", "rates": {"Codex": {
        "url": "https://developers.openai.com/api/docs/pricing",
        "per_million_usd": {"input": "2", "output": "10", "cache_read": "0.10", "cache_write": "2.50"},
    }}}
    selected = selection(tmp_path / "model-choice.json", {"harnesses": [named_model], "api_price_basis": price})
    catalog_plan = cli("plan", "--run-dir", tmp_path / "model-choice", "--selections", selected)
    assert catalog_plan["harnesses"][0]["model_id"] == "example-model-7"
    assert catalog_plan["api_price_basis"] == price

    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli.benchmark_plan import freeze
    from flightcheck_cli.benchmark_run import _preflight, _program
    from flightcheck_cli.benchmark_smoke import _fixture

    directory = tmp_path / "source-fixture"
    directory.mkdir()
    case = _fixture(directory)
    source_tree = Path(case["checkout"])
    fixture_grader = source_tree / "untrusted-grader"
    fixture_grader.write_text("#!/bin/sh\nexit 0\n")
    fixture_grader.chmod(0o700)
    with pytest.raises(ValueError, match="grader executable must be kept outside"):
        _program([str(fixture_grader)], source_tree, grader=True)
    manifest = selection(tmp_path / "bound-replay.json", case)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    frozen = freeze({"profile": "replay", "manifest": str(manifest)}, ROOT, revision)
    grader = Path(case["grader"][-1])
    assert str(grader) in frozen["fixtures"][0]["command_inputs"]["files"]
    grader.write_text(grader.read_text() + "\n# changed after approval\n")
    readiness, _ = _preflight(frozen, ROOT, {})
    assert any("approval-time binding" in entry.get("reason", "") for entry in readiness["failures"])


def test_offline_smoke(tmp_path):
    run = tmp_path / "smoke"
    result = cli("smoke", "--run-dir", run)
    assert result["state"]["smoke"]["status"] == "passed"
    assert result["state"]["smoke"]["provider_calls"] == 0
    attempts = result["state"]["attempts"]
    assert len(attempts) == 4 and all(item["status"] == "completed" for item in attempts)
    assert result["state"]["smoke"]["independent_grades"] == 4
    assert result["state"]["smoke"]["failing_grades"] == 1
    assert [item["harness"] for item in attempts if not item["reached_endpoint"]] == ["codex-ordinary"]
    assert len({row["starting_candidate"] for row in attempts}) == 1
    assert all(Path(row["grading_receipt"]).is_file() for row in attempts)
    assert all(row["checks"] and row["post_flight_review"]["status"] == "Reviewed" for row in attempts)
    by_arm = {row["harness"]: row for row in attempts}
    for provider in ("codex", "claude"):
        flightcheck = by_arm[provider + "-flightcheck"]
        ordinary = by_arm[provider + "-ordinary"]
        assert flightcheck["review_history"] == ["APPROVE"]
        assert ordinary["review_history"] == [] and ordinary["final_verdict"] is None
        assert ordinary["usage"]["reviewer"]["tokens"] == 0
    assert cli("status", "--run-dir", run)["status"] == "finished"
    assert Path(result["report"]).is_file() and Path(result["json"]).is_file()


def test_dispatch_and_resume(tmp_path, monkeypatch):
    run = tmp_path / "smoke"
    result = cli("smoke", "--run-dir", run)
    controls = result["state"]["smoke"]["controls"]
    for fragment in ("adapter", "grader", "dispatch", "checkpoint", "replay"):
        assert any(fragment in item for item in controls), controls
    assert len([row for row in result["state"]["attempts"] if row["interrupted"]]) == 1
    interrupt = json.loads((run / "smoke-interruption.json").read_text())
    interrupted = next(row for row in interrupt["attempts"] if row["status"] == "interrupted")
    assert interrupted["reached_endpoint"] is True
    assert interrupted["phase"] == "audit"
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli.benchmark_report import write_report

    plan = json.loads((run / "plan.json").read_text())
    report_dir = tmp_path / "interrupted-report"
    report_dir.mkdir()
    report_files = write_report(plan, interrupt, report_dir)
    rows = json.loads(Path(report_files["json"]).read_text())["attempts"]
    row = next(item for item in rows if item["id"] == interrupted["id"])
    assert row["stopped_operation"] == "audit:2"
    assert row["reason"] == "Provider reported an allowance stop."
    html = Path(report_files["report"]).read_text()
    assert row["stopped_operation"] in html and row["reason"] in html
    assert interrupted["post_flight_review"]["status"] != "Reviewed"
    assert cli("resume", "--run-dir", run)["state"]["attempts"] == result["state"]["attempts"]
    from flightcheck_cli.benchmark_plan import digest
    from flightcheck_cli.benchmark_run import run as execute
    from flightcheck_cli.benchmark_smoke import Responses, _clients

    plan = json.loads((run / "plan.json").read_bytes())
    plan.pop("sha256")
    plan["limits"].update(attempt_seconds=9000, campaign_seconds=28800)
    plan["sha256"] = digest(plan)
    clock = [1_800_000_000]

    class SimulatedElapsed(Responses):
        def __call__(self, request):
            value = super().__call__(request)
            if request["phase"] == "worker":
                clock[0] += 8700
            if request["harness"]["id"] == "codex-ordinary" and request["phase"] == "audit":
                clock[0] += 11400
            return value

    responses = SimulatedElapsed(plan["fixtures"][0]["checks"][0], interrupt_audit=False)
    location = tmp_path / "partial"
    state = execute(plan, location, ROOT, _clients(responses), plan["sha256"],
                    clock=lambda: clock[0], mode="synthetic")
    assert state["status"] == "stopped"
    order = [slot["id"] for slot in plan["schedule"]]
    assert [attempt["id"] for attempt in state["attempts"]] == order[:2]
    first, stopped = state["attempts"]
    assert first["status"] == "completed"
    assert stopped["status"] == "incomplete" and stopped["independent_grade"] == "Pass"
    assert stopped["stopped_operation"].startswith("audit:")
    assert stopped["reason"] == "Approved campaign stop time reached"
    assert state["next_matched_block"]["partial"]
    assert state["next_matched_block"]["attempted"] == order[:2]
    assert state["next_matched_block"]["pending"] == order[2:]
    assert cli("status", "--run-dir", run)["status"] == "finished"
    frozen = execute(plan, location, ROOT, _clients(responses), plan["sha256"],
                     clock=lambda: clock[0], mode="synthetic")
    assert frozen == state


def test_late_native_grade_remains_a_receipt_without_an_endpoint(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli import benchmark_run as runner
    from flightcheck_cli.benchmark_smoke import Responses, _clients, _fixture, _freeze

    fixture = _fixture(tmp_path)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    plan = _freeze(fixture, ROOT, revision)
    clock = [1_800_000_000]
    responses = Responses(fixture["checks"][0], interrupt_audit=False)
    record_check = runner._record_check

    def returns_at_cutoff(*args):
        record = record_check(*args)
        if args[4] == "common private grading fixture":
            clock[0] += plan["limits"]["campaign_seconds"]
        return record

    monkeypatch.setattr(runner, "_record_check", returns_at_cutoff)
    state = runner.run(plan, tmp_path / "grade-timeout", ROOT, _clients(responses), plan["sha256"],
                       clock=lambda: clock[0], mode="synthetic")
    assert state["status"] == "stopped"
    attempt, = state["attempts"]
    assert attempt["independent_grade"] is None and not attempt["reached_endpoint"]
    assert attempt["stopped_operation"] == "independent-grader"
    assert attempt["reason"] == "Approved campaign stop time reached"
    assert Path(attempt["grading_record"]["receipt"]).is_file()
    assert not any(phase == "audit" for _, phase in responses.seen)


def test_native_timeout_at_campaign_cutoff_preserves_last_arm(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli.benchmark_clients import NativeTurnTimeout
    from flightcheck_cli.benchmark_run import run
    from flightcheck_cli.benchmark_smoke import Responses, _clients, _fixture, _freeze

    fixture = _fixture(tmp_path)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    plan = _freeze(fixture, ROOT, revision)
    clock = [1_800_000_000]
    responses = Responses(fixture["checks"][0], interrupt_audit=False)

    def respond(request):
        if request["harness"]["id"] == "claude-ordinary" and request["phase"] == "audit":
            clock[0] += plan["limits"]["campaign_seconds"]
            raise NativeTurnTimeout("Original native process timeout")
        return responses(request)

    state = run(plan, tmp_path / "audit-timeout", ROOT, _clients(respond), plan["sha256"],
                clock=lambda: clock[0], mode="synthetic")
    assert state["status"] == "stopped"
    attempt = state["attempts"][-1]
    assert attempt["status"] == "incomplete" and attempt["independent_grade"] == "Pass"
    assert attempt["stopped_operation"].startswith("audit:")
    assert attempt["reason"] == "Approved campaign stop time reached"
    assert attempt["operation_error"] == "Original native process timeout"
    assert state["next_matched_block"]["partial"]
    assert len(state["next_matched_block"]["attempted"]) == 4
    assert state["next_matched_block"]["pending"] == []


def test_recorded_submissions_retry_in_same_worker_and_survive_quota(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli.benchmark_clients import _checkpoint_session
    from flightcheck_cli.benchmark_run import _candidate, run
    from flightcheck_cli.benchmark_smoke import Responses, _clients, _fixture, _freeze

    recorded = json.loads((ROOT / "tests/fixtures/issue177-submissions.json").read_text())
    empty_error = "Worker submitted an empty Git patch."
    fixture = _fixture(tmp_path)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    plan = _freeze(fixture, ROOT, revision)
    clock = [1_800_000_000]
    location = tmp_path / "retry"
    turns = {}

    def respond(request):
        response = responses(request)
        if request["phase"] != "worker":
            return response
        arm = request["harness"]["id"]
        provider = request["harness"]["provider"]
        observations = turns.setdefault(arm, [])
        prior_session = _checkpoint_session(request["checkpoint"], provider=provider)
        prompt = json.loads(request["prompt"])
        if request["workflow"] == "flightcheck":
            instructions = prompt["flightcheck_instructions"]
            assert "Do not start, recover, publish, or update any status card" in instructions
            assert "## Keep the current card available" not in instructions
        workspace = Path(request["workspace"])
        session = response["session"]
        candidate = _candidate(workspace)
        if observations:
            assert session == prior_session == observations[0][0]
            assert candidate == observations[0][1]
        observations.append((session, candidate, prompt.get("submission_error")))
        if len(observations) <= 2:
            response["patch"] = recorded[len(observations) - 1]
        if len(observations) == 3 and arm == "claude-ordinary":
            return {"quota": {"reason": "Claude allowance stop"}, "session": session}
        return response

    responses = Responses(fixture["checks"][0], interrupt_audit=False)
    clients = _clients(respond)
    paused = run(plan, location, ROOT, clients, plan["sha256"], clock=lambda: clock[0], mode="synthetic")
    assert paused["status"] == "paused"
    clock[0] += 180
    state = run(plan, location, ROOT, clients, plan["sha256"], clock=lambda: clock[0], mode="synthetic", resume=True)
    assert state["status"] == "finished"
    assert all(attempt["status"] == "completed" for attempt in state["attempts"])
    for attempt in state["attempts"]:
        receipts = attempt["rejected_submissions"]
        observations = turns[attempt["harness"]]
        assert [json.loads(Path(entry["receipt"]).read_text())["patch"] for entry in receipts] == recorded
        assert [entry["iteration"] for entry in receipts] == [1, 1]
        assert receipts[0]["reason"] == observations[1][2] == empty_error
        native_error = receipts[1]["reason"]
        assert "patch fragment without header at <stdin>:33:" in native_error
        assert all(turn[2] == native_error for turn in observations[2:])
        assert attempt["candidate_iterations"] == attempt["initial_submissions"] == 1
        assert attempt["repair_cycles"] == attempt["resubmissions"] == 0
        assert attempt["quota_wait_minutes"] == (3 if attempt["harness"] == "claude-ordinary" else 0)


@pytest.mark.parametrize("role", ["worker", "reviewer", "audit"])
def test_confirmed_quota_pauses_all_dispatch_until_explicit_resume(tmp_path, monkeypatch, role):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli import benchmark_run
    from flightcheck_cli.benchmark_clients import _checkpoint_session
    from flightcheck_cli.benchmark_smoke import Responses, _clients, _fixture, _freeze

    fixture = _fixture(tmp_path)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    plan = _freeze(fixture, ROOT, revision)
    location = tmp_path / "campaign"
    arm = plan["schedule"][0]["harness"]
    assert arm.endswith("flightcheck")
    provider = arm.split("-")[0] if role == "worker" else "codex"
    now = [1_800_000_000]
    reset = now[0] + 75
    calls = []
    paused_role = []
    attempts = 0
    response = Responses(fixture["checks"][0], interrupt_audit=False)

    def observe(request):
        nonlocal attempts
        phase, harness = request["phase"], request["harness"]
        calls.append((harness["id"], phase, harness["provider"]))
        if harness["id"] == arm and phase == role:
            attempts += 1
            saved = request["checkpoint"]
            session = _checkpoint_session(saved, provider=provider) or "offline-quota-witness"
            paused_role.append((session, request["workspace"], saved))
            if attempts < 3:
                return {"session": session, "quota": {
                    "reason": "Verified regression quota", "resetsAt": reset,
                }}
            if role == "reviewer":
                return {"session": session, "verdict": "APPROVE", "findings": []}
        return response(request)

    available = [True]

    def quota_snapshot(harness):
        if harness["provider"] != provider:
            return None
        return [{"provider": provider, "bucket": "primary", "window_id": "test-window",
                 "source": "synthetic account witness", "observed_at": now[0],
                 "used_percent": 50 if available[0] else 100, "reset_at": now[0] + 60}]

    observe.quota_snapshot = quota_snapshot

    def start(*, resume=False):
        # Create fresh adapters and reload persisted state at every entry.
        return benchmark_run.run(plan, location, ROOT, _clients(observe), plan["sha256"],
                                 clock=lambda: now[0], mode="synthetic", resume=resume)

    paused = start()
    checkpoint = paused["pause"]
    slot = paused["attempts"][-1]
    assert paused["status"] == "paused" and slot["status"] == "interrupted"
    assert (checkpoint["harness"], checkpoint["feature"], checkpoint["role"], checkpoint["provider"]) == (
        arm, fixture["id"], role, provider,
    )
    assert checkpoint["operation"] == slot["stopped_operation"]
    assert checkpoint["reset_at"] == reset
    assert checkpoint["submitted"] is (role != "worker")
    assert checkpoint["grade"] == ("Pass" if role == "audit" else None)
    assert Path(checkpoint["receipt"]).is_file()
    assert len(paused["attempts"]) == 1
    assert {item[0] for item in calls} == {arm}

    def assert_partial(expected):
        data = json.loads((location / "benchmark-report.json").read_text())
        html = (location / "benchmark-report.html").read_text()
        assert data["status"] == "paused" and data["pause"] == expected
        assert expected["operation"] in html and expected["reason"] in html
        assert len(data["attempts"]) == len(paused["attempts"])

    assert_partial(checkpoint)
    before = list(calls)
    assert benchmark_run.status(plan, location)["pause"] == checkpoint
    assert start()["pause"] == checkpoint
    assert start(resume=True)["pause"] == checkpoint
    now[0] = reset
    assert start()["pause"] == checkpoint
    available[0] = False
    assert start(resume=True)["pause"] == checkpoint
    assert calls == before
    assert_partial(checkpoint)

    available[0] = True

    class ControllerRestart(BaseException):
        pass

    def interrupt_before_lease(*args, **kwargs):
        raise ControllerRestart()

    with monkeypatch.context() as child:
        child.setattr(benchmark_run.Controller, "provider", interrupt_before_lease)
        with pytest.raises(ControllerRestart):
            start(resume=True)
    assert start()["pause"] == checkpoint
    assert calls == before

    def unavailable_prompt(*args, **kwargs):
        raise OSError("The paused role's candidate could not be read")

    with monkeypatch.context() as child:
        child.setattr(benchmark_run, "_prompt", unavailable_prompt)
        held = start(resume=True)
    assert held["status"] == "paused" and held["pause"] == checkpoint
    assert "candidate could not be read" in held["blocker"]
    assert calls == before
    assert_partial(checkpoint)

    still_paused = start(resume=True)
    assert still_paused["status"] == "paused"
    retained = still_paused["pause"]
    assert retained["slot"] == checkpoint["slot"]
    assert retained["candidate"] == checkpoint["candidate"] and retained["grade"] == checkpoint["grade"]
    assert calls == before + [(arm, role, provider)]
    assert_partial(retained)
    assert start()["pause"] == retained
    assert calls == before + [(arm, role, provider)]

    final = start(resume=True)
    assert final["status"] == "finished" and "pause" not in final
    assert all(item["status"] == "completed" for item in final["attempts"])
    matching = next(item for item in final["attempts"] if item["id"] == slot["id"])
    assert matching["independent_grade"] == "Pass"
    assert matching["quota_wait_minutes"] == pytest.approx(75 / 60)
    original_session, workspace, fresh = paused_role[0]
    assert fresh is None
    assert all(name == original_session and cwd == workspace
               and _checkpoint_session(saved, provider=provider) == original_session
               for name, cwd, saved in paused_role[1:])
    assert start(resume=True)["events"] == final["events"] and attempts == 3


def test_delayed_cli_pause_cannot_overwrite_resumed_report(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from types import SimpleNamespace

    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli import benchmark_cli, benchmark_clients, benchmark_run
    from flightcheck_cli.benchmark_plan import freeze
    from flightcheck_cli.benchmark_smoke import Responses, _clients, _fixture

    fixture_root = tmp_path / "fixture"
    fixture_root.mkdir(mode=0o700)
    fixture = _fixture(fixture_root)
    manifest = selection(tmp_path / "replay.json", fixture)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    plan = freeze({"profile": "replay", "manifest": str(manifest), "workflow_revision": revision,
                   "harnesses": ["codex-flightcheck", "codex-ordinary"],
                   "limits": {"max_tool_dispatches": 1}}, ROOT, revision)
    location = tmp_path / "paused"
    location.mkdir(mode=0o700)
    benchmark_cli.put_plan(location, plan)
    result = Responses(fixture["checks"][0], interrupt_audit=False)
    paused_slot = plan["schedule"][0]
    calls = []

    def respond(request):
        harness, phase = request["harness"]["id"], request["phase"]
        calls.append((harness, phase))
        if len(calls) == 1:
            assert harness == paused_slot["harness"] and phase == "worker"
            return {"quota": {"reason": "Controlled quota rejection"}, "session": "offline-publication"}
        return result(request)

    codex = _clients(respond)["codex"]
    verify = codex.verify

    def verify_offline(harness, *, mode, max_tool_dispatches):
        assert mode == "live"
        return verify(harness, mode="synthetic", max_tool_dispatches=max_tool_dispatches)

    def local_client(provider, **kwargs):
        assert provider == "codex"
        return codex

    monkeypatch.setattr(codex, "verify", verify_offline)
    monkeypatch.setattr(benchmark_clients, "client", local_client)
    monkeypatch.setattr(benchmark_cli, "live_gate", lambda *_: None)
    monkeypatch.setattr(benchmark_cli, "source_term", lambda *_: ROOT)

    def execute(command):
        args = SimpleNamespace(command=command, run_dir=location, approve=plan["sha256"],
                               qualification=None, workflow_source=None)
        return benchmark_cli.execute(args, ROOT, revision, revision)

    returned = Event()
    release = Event()
    original_run = benchmark_run.run

    def delay_earlier_invocation(*args, **kwargs):
        state = original_run(*args, **kwargs)
        if not kwargs.get("resume") and state["status"] == "paused":
            returned.set()
            assert release.wait(30)
        return state

    monkeypatch.setattr(benchmark_run, "run", delay_earlier_invocation)
    with ThreadPoolExecutor(max_workers=1) as pool:
        earlier = pool.submit(execute, "run")
        try:
            assert returned.wait(30)
            assert calls == [(paused_slot["harness"], "worker")]
            paused_html = (location / "benchmark-report.html").read_text()
            paused_json = json.loads((location / "benchmark-report.json").read_text())
            assert paused_json["status"] == "paused" and "worker:1" in paused_html
            newer = execute("resume")
            paths = [Path(newer[key]) for key in ("report", "json")]
            finished = [path.read_bytes() for path in paths]
            assert newer["state"]["status"] == "finished" and json.loads(finished[1])["status"] == "finished"
            completed_calls = list(calls)
        finally:
            release.set()
        old_state = earlier.result(timeout=30)["state"]
    assert old_state["status"] == "paused"
    assert calls == completed_calls
    assert [path.read_bytes() for path in paths] == finished


def test_codex_agent_commands_use_the_exact_frozen_live_run(tmp_path, monkeypatch):
    from argparse import Namespace

    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli import benchmark_cli, benchmark_codex_agents, benchmark_plan

    run = tmp_path / "private"
    run.mkdir(mode=0o700)
    plan = benchmark_plan.freeze({"profile": "qualification", "qualification_fixture": "django-composite-query"},
                                 ROOT, "current-revision")
    benchmark_cli.put_plan(run, plan)
    seen = []

    def call(directory, value=None):
        seen.append((directory, value))
        return {"status": "fixture"}

    monkeypatch.setattr(benchmark_codex_agents, "pending", call)
    monkeypatch.setattr(benchmark_codex_agents, "claim", call)
    monkeypatch.setattr(benchmark_codex_agents, "submit", call)
    monkeypatch.setattr(benchmark_codex_agents, "reconcile", call, raising=False)
    evidence = {"request_id": "example", "agent_id": "/root/worker", "disposition": "terminal"}
    reply = selection(tmp_path / "reply.json", evidence)

    for command in ("agent-status", "agent-claim", "agent-reply", "agent-reconcile"):
        args = Namespace(command=command, run_dir=run, request_id="example", reply=reply)
        assert benchmark_cli.execute(args, ROOT, "current-revision", "workflow") == {"status": "fixture"}
    assert seen == [(run / "codex-agents", value) for value in (None, "example", evidence, evidence)]
    with pytest.raises(ValueError, match="current frozen live plan"):
        benchmark_cli.execute(args, ROOT, "different-revision", "workflow")


def test_claude_native_treatment_is_absent_from_independent_audit(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli import benchmark_clients as adapters

    treatment = "Pinned FlightCheck workflow instructions for this native treatment."
    launches = []

    def local_subprocess(args, *, cwd, input_text, timeout, capture):
        launches.append((args, input_text))
        worker = "--append-system-prompt" in args
        assert capture
        stdout = "\n".join(json.dumps(event) for event in [
            {"type": "system", "subtype": "init", "session_id": "local-session", "model": "claude-opus-5",
             "effort": "high", "apiKeySource": "user-configured", "tools": ["Read", "Glob", "Grep"]},
            {"type": "result", "subtype": "success", "is_error": False,
             "structured_output": {"reply": {"patch": "candidate patch"} if worker else {"findings": []}}},
        ])
        return subprocess.CompletedProcess(args, 0, stdout, "")

    monkeypatch.setattr(adapters, "_native_subprocess", local_subprocess)
    monkeypatch.setattr(adapters, "_executable", lambda *_: sys.executable)
    client = adapters.client("claude")
    harness = {"id": "claude-flightcheck", "provider": "claude", "workflow": "flightcheck",
               "model": "Opus 5", "effort": "high"}
    worker = client.request("worker", json.dumps({"task": "Apply the change.", "flightcheck_instructions": treatment}),
                            harness, timeout=1, workspace=tmp_path, checkpoint=None)
    audit = client.request("audit", json.dumps({"task": "Inspect the candidate independently."}),
                           harness, timeout=1, workspace=tmp_path, checkpoint=None)
    worker_argv, worker_prompt = launches[0]
    assert worker_argv[worker_argv.index("--append-system-prompt") + 1] == treatment
    assert treatment not in worker_prompt
    assert "--append-system-prompt" not in launches[1][0]
    for (argv, _), phase, response in zip(launches, ("worker", "audit"), (worker, audit)):
        name = f"flightcheck-benchmark-{phase}"
        assert argv[argv.index("--agent") + 1] == name
        definitions = json.loads(argv[argv.index("--agents") + 1])
        assert name in definitions and definitions[name]["prompt"]
        assert response["effective"]["native_agent"] == {"kind": "claude-native-agent", "role": phase, "name": name}
    assert worker["effective"]["workflow"] == "flightcheck"
    assert audit["effective"]["workflow"] == "ordinary"


@pytest.mark.parametrize("capacity", ["unknown", "fits-only-one-arm", "short-window", "secondary-exhausted",
                                     "window-resets-before-dispatch", "slow-first-checkout",
                                     "expired-during-checkout", "ready", "telemetry-only", "codex-reservation-only"])
def test_live_block_requires_observed_quota_for_every_arm(tmp_path, monkeypatch, capacity):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli import benchmark_run as runner
    from flightcheck_cli.benchmark_plan import freeze
    from flightcheck_cli.benchmark_smoke import Responses, _clients, _fixture

    directory = tmp_path / "source-fixture"
    directory.mkdir()
    fixture = _fixture(directory)
    manifest = selection(tmp_path / "replay.json", fixture)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    campaign_seconds = 2000 if capacity == "expired-during-checkout" else 600
    quotas = {"codex": 5, "claude": 5}
    if capacity == "telemetry-only":
        quotas = None
    elif capacity == "codex-reservation-only":
        quotas.pop("claude")
    plan = freeze({"profile": "replay", "manifest": str(manifest), "workflow_revision": revision,
                   "limits": {"attempt_seconds": 120, "campaign_seconds": campaign_seconds,
                              "max_tool_dispatches": 1, "quota_points_per_attempt": quotas}},
                  ROOT, revision)
    responses = Responses(fixture["checks"][0], interrupt_audit=False)
    now = 1_800_000_000
    clock = [now]

    class LocalProviderDouble:
        """Exercise live admission with an in-memory provider and a real fixture."""

        def __init__(self, adapter):
            self.adapter = adapter

        def verify(self, harness, *, mode, max_tool_dispatches):
            assert mode == "live"
            return self.adapter.verify(harness, mode="synthetic", max_tool_dispatches=max_tool_dispatches)

        def quota_snapshot(self, harness, *, mode):
            assert mode == "live"
            provider = harness["provider"]
            if capacity in {"unknown", "telemetry-only", "codex-reservation-only"} and provider == "claude":
                return None
            used = 94 if capacity == "fits-only-one-arm" and provider == "claude" else 10
            short_window = (capacity == "short-window" and provider == "claude") or capacity == "telemetry-only"
            remaining = 60 if short_window else 900
            if capacity in {"slow-first-checkout", "expired-during-checkout"}:
                remaining = 260 if provider == "codex" else 520
            if capacity == "window-resets-before-dispatch" and provider == "claude":
                remaining = 1
            primary = {"provider": provider, "bucket": "primary", "window_id": provider + "-primary-window",
                       "reset_at": now + remaining, "observed_at": now, "used_percent": used,
                       "source": "Synthetic native account snapshot"}
            if capacity == "secondary-exhausted" and provider == "claude":
                secondary = {**primary, "bucket": "secondary", "window_id": provider + "-secondary-window",
                             "used_percent": 98}
                return [primary, secondary]
            return primary

        def request(self, *args, **kwargs):
            return self.adapter.request(*args, **kwargs)

    if capacity == "window-resets-before-dispatch":
        observe = runner._quota_readiness

        def advance_after_observation(*args):
            result = observe(*args)
            assert result["ready"] is True
            clock[0] += 1
            return result

        monkeypatch.setattr(runner, "_quota_readiness", advance_after_observation)
    if capacity in {"slow-first-checkout", "expired-during-checkout"}:
        setup = runner._setup

        def slow_first_checkout(folder, *args, **kwargs):
            checkout = setup(folder, *args, **kwargs)
            if folder.name.endswith("codex-flightcheck"):
                clock[0] += 261 if capacity == "expired-during-checkout" else 1
            return checkout

        monkeypatch.setattr(runner, "_setup", slow_first_checkout)
    clients = {provider: LocalProviderDouble(adapter) for provider, adapter in _clients(responses).items()}
    result = runner.run(plan, tmp_path / "quota-replay", ROOT, clients, plan["sha256"], clock=lambda: clock[0], mode="live")
    if capacity in {"ready", "short-window", "slow-first-checkout", "telemetry-only", "codex-reservation-only"}:
        assert result["status"] == "finished"
        assert [row["id"] for row in result["attempts"]] == [row["id"] for row in plan["schedule"]]
        assert all(row["status"] == "completed" for row in result["attempts"])
        for attempt in result["attempts"]:
            quota = attempt["quota_observation"]
            provider = attempt["provider"].lower()
            observation_available = capacity not in {"telemetry-only", "codex-reservation-only"} or provider == "codex"
            assert bool(quota["before_windows"]) is observation_available
            assert bool(quota["after_windows"]) is observation_available
            assert quota["attributable"] is False
            if provider not in (quotas or {}):
                assert attempt.get("quota_deadline") is None
        return
    blocked = result
    assert blocked["status"] == "blocked" and blocked["readiness"]["ready"]
    assert blocked["next_matched_block"]["time_ready"] is True
    assert "quota" in blocked["blocker"].lower()
    assert not responses.seen
    if capacity == "expired-during-checkout":
        prepared, = blocked["attempts"]
        assert prepared["status"] == "pending" and prepared["provider_requests"] == 0
        assert not prepared["attempt_started_at"] and prepared["prepared_candidate"]
    else:
        assert not blocked["attempts"]


def test_only_campaign_time_limits_post_flight_audit(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli.benchmark_run import Controller

    now = [1120]
    limits = {"campaign_seconds": 600, "attempt_seconds": 120}
    state = {"campaign_started_at": 1000}
    controller = Controller({"limits": limits}, ROOT, None, state, {}, "", lambda: now[0])
    attempt = {"phase": "worker", "attempt_started_at": 1000, "quota_wait_minutes": 0}
    assert controller.remaining(attempt) == 0
    attempt["quota_wait_minutes"] = 1
    assert controller.remaining(attempt) == 60
    attempt.update(phase="audit", audit_started_at=1120)
    assert controller.remaining(attempt) == 480
    now[0] = 1599
    assert controller.remaining(attempt) == 1
    now[0] = 1600
    assert controller.remaining(attempt) == 0


def test_report_keeps_approval_bound_to_the_reviewed_candidate(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli.benchmark_report import normalize_attempt

    slot = {"id": "example-r1-flightcheck", "fixture": "example", "harness": "codex-flightcheck", "repetition": 1}
    fixtures = {"example": {"id": "example"}}
    harnesses = {"codex-flightcheck": {"provider": "codex", "workflow": "flightcheck"}}
    raw = {"final_verdict": "APPROVE", "approved_candidate": "a" * 64,
           "final_candidate": "b" * 64, "independent_grade": "Fail",
           "post_flight_review": {"status": "Reviewed", "findings": ["Unverified allegation"]}}
    stale = normalize_attempt(raw, slot, fixtures, harnesses, {}, {})
    assert stale["final_verdict"] == "APPROVE" and stale["final_submission"]
    assert not stale["review_effectiveness"]["failed_after_approval"]
    assert stale["candidate_correctness"]["failed_submission"]

    exact = normalize_attempt({**raw, "final_candidate": "a" * 64}, slot, fixtures, harnesses, {}, {})
    assert exact["review_effectiveness"]["failed_after_approval"]
    assert exact["post_flight_review"]["findings"] == ["Unverified allegation"]
    assert exact["confirmed_defects"] == []


def test_quota_accounting_keeps_reset_windows_separate(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli.benchmark_quota import accounting
    from flightcheck_cli.benchmark_report import quota_delta

    primary = {"provider": "codex", "bucket": "primary", "window_id": "primary:1200", "reset_at": 1200,
               "observed_at": 1175, "used_percent": 88, "source": "Synthetic native account snapshot"}
    secondary = {**primary, "bucket": "secondary", "window_id": "secondary:2600", "reset_at": 2600,
                 "used_percent": 20}
    after_reset = {**primary, "window_id": "primary:1500", "reset_at": 1500, "observed_at": 1225,
                   "used_percent": 7}
    after_secondary = {**secondary, "observed_at": 1225, "used_percent": 25}
    before = [primary, secondary]
    after = [after_reset, after_secondary]
    observation = accounting(before, after)
    assert observation["before_windows"] == before
    assert observation["after_windows"] == after
    assert observation["attributable"] is False
    assert quota_delta(observation) is None


def test_report_controls(tmp_path):
    run = tmp_path / "smoke"
    generated = cli("smoke", "--run-dir", run)
    report = Path(generated["report"])
    export = Path(generated["json"])
    original = (report.read_bytes(), export.read_bytes())
    cli("report", "--run-dir", run)
    assert (report.read_bytes(), export.read_bytes()) == original
    html = original[0].decode()
    assert "Benchmark results" in html and "Synthetic data" in html
    for phrase in ("Independent grade", "Iterations", "Elapsed", "Tokens used", "Feature tests",
                   "What FlightCheck caught", "Independent post-flight review", "Report footnotes and metric definitions"):
        assert phrase in html, phrase
    harnesses = ("Codex FlightCheck", "Ordinary Codex", "Claude FlightCheck", "Claude Ordinary")
    markers = [f'data-harness="{name}"' for name in harnesses]
    assert all(html.count(marker) == 1 for marker in markers)
    assert [html.index(marker) for marker in markers] == sorted(html.index(marker) for marker in markers)
    assert str(run) not in html and str(run) not in original[1].decode()
