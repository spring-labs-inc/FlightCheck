"""Exercise Claude's native output-schema boundary without launching Claude."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures/issue177-claude-structured"
SESSION = {
    "worker": "4fef328e-634d-4ba5-ac56-6678dba11111",
    "reviewer": "4fef328e-634d-4ba5-ac56-6678dba22222",
    "audit": "4fef328e-634d-4ba5-ac56-6678dba33333",
}
REPLAYS = {
    # Exact first-worker display text retained by the original fmt qualification.
    # The source checkout does not contain the private launch transcript.
    "flightcheck": "fcfd1a2771094d5f576fc044b7f73fe951feea09278a92dde8c0ba0bdbb6255b",
    "ordinary": "3b70c525d5004eaf2c783252802c484e154d42dbf14dcbe4c29403e5f5da77a3",
}
HELP = (
    "--agent <agent> --agents <json> --append-system-prompt --system-prompt-snapshot "
    "--restricted --disable-slash-commands --setting-sources --strict-mcp-config --json-schema <schema>"
)
_MISSING = object()


def _init(role):
    return {"type": "system", "subtype": "init", "session_id": SESSION[role],
            "model": "claude-opus-5", "effort": "high", "tools": ["Read", "Glob", "Grep", "StructuredOutput"]}


def _success(role, *, display, structured=_MISSING):
    result = {"type": "result", "subtype": "success", "is_error": False, "session_id": SESSION[role],
              "result": display, "usage": {"input_tokens": 11, "output_tokens": 7}}
    if structured is not _MISSING:
        result["structured_output"] = structured
    return result


def _schema_text(args, role):
    serialized = args[args.index("--json-schema") + 1]
    schema = json.loads(serialized)
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {"reply"}
    assert set(schema["properties"]) == {"reply"}
    reply = schema["properties"]["reply"]
    branches = reply.get("anyOf", [reply])
    expected = {
        "worker": {frozenset({"patch"}), frozenset({"tools"})},
        "reviewer": {frozenset({"verdict", "findings"}), frozenset({"tools"})},
        "audit": {frozenset({"findings"})},
    }
    assert {frozenset(branch["properties"]) for branch in branches} == expected[role]
    for branch in branches:
        assert branch["additionalProperties"] is False
        assert set(branch["required"]) == set(branch["properties"])
        if "tools" in branch["properties"]:
            tool = branch["properties"]["tools"]["items"]
            assert tool["additionalProperties"] is False
            assert set(tool["required"]) == {"argv"}
            assert tool["properties"]["argv"]["items"]["type"] == "string"
    return serialized


class OfflineClaude:
    """Record the real native argv and prompt at the subprocess boundary."""

    def __init__(self, response):
        self.response = response
        self.calls = []
        self.help_requests = 0

    def __call__(self, args, *, input_text="", capture=False, **kwargs):
        if args[1:] == ["--help"]:
            self.help_requests += 1
            return HELP
        assert args[0].endswith("never-launch-claude")
        assert "--print" in args and "--restricted" in args
        assert capture is True
        name = args[args.index("--agent") + 1]
        role = name.removeprefix("flightcheck-benchmark-")
        assert role in SESSION
        assert args[args.index("--tools") + 1] == "Read,Glob,Grep"
        definition = json.loads(args[args.index("--agents") + 1])[name]
        assert definition["tools"] == ["Read", "Glob", "Grep", "StructuredOutput"]
        schema = _schema_text(args, role)
        resumed = args[args.index("--resume") + 1] if "--resume" in args else None
        call = {"role": role, "resume": resumed, "prompt": json.JSONDecoder().raw_decode(input_text)[0],
                "schema_sha256": sha256(schema.encode()).hexdigest(),
                "treatment": "--append-system-prompt" in args}
        self.calls.append(call)
        response = self.response(call)
        if isinstance(response, dict):
            assert response["schema_sha256"] == call["schema_sha256"]
            call["native_response"] = response
            return subprocess.CompletedProcess(args, response["exit_code"],
                                               stdout=response["stdout"], stderr=response["stderr"])
        events, stderr, code = response
        stdout = "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in [_init(role), *events])
        call["native_response"] = {"stdout": stdout, "stderr": stderr, "exit_code": code,
                                   "schema_sha256": call["schema_sha256"]}
        return subprocess.CompletedProcess(args, code, stdout=stdout, stderr=stderr)


@pytest.fixture
def native(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli import benchmark_clients as clients, benchmark_run as runner
    from flightcheck_cli.benchmark_plan import digest, freeze
    from flightcheck_cli.benchmark_smoke import PATCH, _fixture

    directory = tmp_path.resolve()
    fixture_dir = directory / "fixture"
    fixture_dir.mkdir(mode=0o700)
    specimen = _fixture(fixture_dir)
    manifest = directory / "manifest.json"
    manifest.write_text(json.dumps(specimen))
    manifest.chmod(0o600)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(directory / "claude-home"))
    monkeypatch.setattr(clients, "_executable", lambda *_: str(directory / "never-launch-claude"))
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()

    def open_run(harness, response, *, clock=None, campaign_seconds=120, with_plan=False):
        transport = OfflineClaude(response)
        monkeypatch.setattr(clients, "_native_subprocess", transport)
        if clock is not None:
            monkeypatch.setattr(clients, "time", SimpleNamespace(time=clock))
        plan = freeze({"profile": "replay", "manifest": str(manifest), "workflow_revision": revision,
                       "harnesses": [f"claude-{harness}"],
                       "limits": {"attempt_seconds": 30, "campaign_seconds": campaign_seconds}},
                      ROOT, "claude-structured-offline-control")
        # Replay historical all-Claude role receipts under the original routing.
        for harness_row in plan["harnesses"]:
            harness_row.pop("roles")
        plan.pop("sha256")
        plan["sha256"] = digest(plan)
        adapter = {"claude": clients.client("claude")}

        def execute(*, resume=False):
            return runner.run(plan, directory / "run", ROOT, adapter, plan["sha256"], resume=resume,
                              **({"clock": clock} if clock is not None else {}))

        context = (execute, directory / "run", transport)
        return (*context, plan, adapter) if with_plan else context

    return open_run, specimen, PATCH


def _failed_attempt(execute, directory, transport, reason_fragment):
    state = execute()
    assert state["status"] == "finished"
    attempt, = state["attempts"]
    assert attempt["status"] == "incomplete"
    assert attempt["stopped_operation"] == "worker:1"
    assert reason_fragment in attempt["reason"]
    assert attempt["candidate_iterations"] == 0
    assert attempt["initial_submissions"] == 0
    assert not attempt.get("rejected_submissions")
    assert attempt["independent_grade"] is None
    assert not attempt["tool_receipts"]
    assert [call["role"] for call in transport.calls] == ["worker"]
    slot = directory / attempt["id"]
    assert (slot / "checkout/message.txt").read_text() == "before\n"
    assert not (slot / "provider-0001.json").exists()
    receipt = slot / "provider-error-0001.json"
    saved = json.loads(receipt.read_bytes())
    assert saved["role"] == "worker"
    assert saved["operation"] == "worker:1"
    assert reason_fragment in saved["reason"]
    assert saved["candidate"] == attempt["starting_candidate"]
    assert saved["native_response"] == transport.calls[0]["native_response"]
    failure, = attempt["provider_failures"]
    assert failure["receipt"] == str(receipt)
    assert failure["sha256"] == sha256(receipt.read_bytes()).hexdigest()
    return saved


@pytest.mark.parametrize("harness", ("flightcheck", "ordinary"))
def test_exact_fmt_display_text_cannot_supply_a_worker_patch(native, harness):
    open_run, _, _ = native
    original = (FIXTURES / f"claude-{harness}-worker-1.assistant-text.txt").read_bytes()
    assert sha256(original).hexdigest() == REPLAYS[harness]
    display = original.decode("utf-8")
    execute, directory, transport = open_run(harness, lambda call: ([
        {"type": "assistant", "message": {"model": "claude-opus-5", "content": [{"type": "text", "text": display}]}},
        _success(call["role"], display=display),
    ], "offline fmt display replay\n", 0))
    saved = _failed_attempt(execute, directory, transport, "structured_output is missing")
    frame = json.loads(saved["native_response"]["stdout"].splitlines()[-1])
    assert frame["result"].encode("utf-8") == original
    assert transport.calls[0]["treatment"] is (harness == "flightcheck")


@pytest.mark.parametrize("malformed,reason", (
    ({"reply": {"patch": ["not", "a", "patch"]}}, "patch must be a string"),
    ({"patch": "legacy unwrapped field"}, "structured_output"),
    ({"reply": {"patch": "not submitted", "tools": [{"argv": ["echo", "must not execute"]}]}}, "structured_output"),
))
def test_invalid_structured_worker_reply_fails_before_candidate_changes(native, malformed, reason):
    open_run, _, patch = native
    execute, directory, transport = open_run("ordinary", lambda call: ([
        _success(call["role"], display=json.dumps({"patch": patch}), structured=malformed),
    ], "offline invalid schema reply\n", 0))
    _failed_attempt(execute, directory, transport, reason)


def test_structured_tool_results_survive_native_quota_stop_and_uuid_resume(native):
    open_run, fixture, patch = native
    submitted = []
    command = fixture["checks"][0]

    def response(call):
        role = call["role"]
        submitted.append(role)
        if role == "worker":
            step = submitted.count("worker")
            if step == 1:
                assert call["resume"] is None
                payload = {"tools": [{"argv": command}, {"argv": ["not-an-approved-tool"]}]}
            else:
                assert call["resume"] == SESSION["worker"]
                results = call["prompt"]["tool_results"]
                assert [row["status"] for row in results] == ["ran", "denied"]
                assert results[0]["exit_code"] == 0
                if step == 2:
                    return ([{"type": "rate_limit_event", "rate_limit_info": {"status": "rejected"}}],
                            "offline rate limit\n", 1)
                assert step == 3
                payload = {"patch": patch}
        elif role == "reviewer":
            assert call["resume"] is None and call["treatment"]
            payload = {"verdict": "APPROVE", "findings": []}
        else:
            assert call["resume"] is None and not call["treatment"]
            payload = {"findings": ["independent audit fixture finding"]}
        return [_success(role, display="Display prose is not the machine reply.", structured={"reply": payload})], "", 0

    execute, directory, transport = open_run("flightcheck", response)
    interrupted = execute()
    assert interrupted["status"] == "paused"
    interrupted_slot, = interrupted["attempts"]
    assert interrupted_slot["checkpoint"]["continuation"] == SESSION["worker"]
    assert [row["status"] for row in interrupted_slot["checkpoint"]["results"]] == ["ran", "denied"]
    assert [call["role"] for call in transport.calls] == ["worker", "worker"]
    assert interrupted_slot["candidate_iterations"] == 0
    quota_receipt = directory / interrupted_slot["id"] / "provider-0002.json"
    assert json.loads(quota_receipt.read_bytes())["native_response"] == transport.calls[1]["native_response"]

    finished = execute(resume=True)
    assert finished["status"] == "finished"
    attempt, = finished["attempts"]
    assert attempt["id"] == interrupted_slot["id"] and attempt["attempt_started_at"] == interrupted_slot["attempt_started_at"]
    assert attempt["tool_dispatches"] == 1 and len(attempt["tool_receipts"]) == 1
    assert attempt["candidate_iterations"] == 1
    assert attempt["reached_endpoint"] and attempt["independent_grade"] == "Pass"
    assert attempt["review_history"] == ["APPROVE"]
    assert attempt["post_flight_review"]["findings"] == ["independent audit fixture finding"]
    assert [(call["role"], call["resume"]) for call in transport.calls] == [
        ("worker", None), ("worker", SESSION["worker"]), ("worker", SESSION["worker"]),
        ("reviewer", None), ("audit", None),
    ]
    assert not attempt.get("provider_failures")
    for index, call in enumerate(transport.calls, 1):
        receipt = directory / attempt["id"] / f"provider-{index:04d}.json"
        assert json.loads(receipt.read_bytes())["native_response"] == call["native_response"]

def _assistant(model):
    return {"type": "assistant", "message": {"model": model, "content": [{"type": "text", "text": "display"}]}}


def _notice(session):
    return dict(_assistant("<synthetic>"), session_id=session, error="rate_limit", is_api_error_message=True)


def _quota(session, *, status="rejected", reset=1796885400):
    return {"type": "rate_limit_event", "session_id": session,
            "rate_limit_info": {"status": status, "resetsAt": reset}}


@pytest.mark.parametrize("events,reason", (
    (lambda s: [_assistant("claude-other"), _quota(s), _notice(s)], "different from the initialized session"),
    (lambda s: [_assistant("claude-opus-5"), _assistant("claude-other"), _quota(s), _notice(s)], "changed model"),
    (lambda s: [_assistant("claude-opus-5"), _quota(s), _notice(s), _assistant("claude-other")], "changed model"),
    (lambda s: [_quota(s), _notice(s), _assistant("claude-other")], "different from the initialized session"),
    (lambda s: [_quota(s, status="allowed_warning"), _notice(s)], "without a matching quota rejection"),
    (lambda s: [_notice(s), _quota(s)], "without a matching quota rejection"),
    (lambda s: [_quota(s), _notice(SESSION["audit"])], "without a matching quota rejection"),
    (lambda s: [_quota(SESSION["audit"]), _notice(s)], "different session"),
))
def test_quota_stream_cannot_hide_a_model_change_or_forge_a_checkpoint(native, events, reason):
    open_run, _, patch = native

    def response(call):
        return [*events(SESSION["worker"]), _success(call["role"], display="display",
                    structured={"reply": {"patch": patch}})], "", 0

    execute, directory, transport = open_run("ordinary", response)
    _failed_attempt(execute, directory, transport, reason)


def test_warning_only_stream_still_accepts_the_structured_reply(native):
    open_run, _, patch = native

    def response(call):
        role = call["role"]
        reply = {"patch": patch} if role == "worker" else {"findings": []}
        return [_quota(SESSION[role], status="allowed_warning"), _assistant("claude-opus-5"),
                _success(role, display="Display prose", structured={"reply": reply})], "", 0

    execute, _, _ = open_run("ordinary", response)
    state = execute()
    attempt, = state["attempts"]
    assert attempt["status"] == "completed" and attempt["independent_grade"] == "Pass"
    assert not any(event["event"] == "quota" for event in state["events"])


@pytest.mark.parametrize("replay", ("minimal", "exact"))
def test_worker_quota_notice_checkpoints_and_resumes_original_session(native, replay):
    from datetime import datetime, timezone
    from flightcheck_cli.benchmark_cli import _qualification_attempt
    from flightcheck_cli.benchmark_clients import verify_claude_reply
    from flightcheck_cli.benchmark_report import write_report
    from flightcheck_cli.benchmark_run import Controller

    open_run, _, patch = native
    reset = 1796885400
    now = [reset - 90]
    session = SESSION["worker"]
    exact = None
    if replay == "exact":
        path = os.environ.get("FLIGHTCHECK_CLAUDE_QUOTA_REPLAY")
        if not path:
            pytest.skip("The original Claude quota transcript is retained outside source control.")
        source = Path(path).read_bytes()
        assert sha256(source).hexdigest() == "324e80d3b7a898872fe0e6b78ad2d0b10ad211ba277d3c20f7d8ffb87bfc8f46"
        exact = json.loads(source)["native_response"]
        frames = [json.loads(line) for line in exact["stdout"].splitlines()]
        session = frames[0]["session_id"]
        assert any(frame.get("type") == "user" and isinstance(frame.get("message"), dict)
                   and isinstance(frame["message"].get("content"), list)
                   and any(item["type"] == "tool_result" for item in frame["message"]["content"])
                   for frame in frames)

    def response(call):
        role = call["role"]
        if role == "worker" and call["resume"] is None:
            now[0] += 3
            if exact is not None:
                return exact
            return ([_assistant("claude-opus-5"), _quota(session, reset=reset), _notice(session)], "", 1)
        if role == "worker":
            assert call["resume"] == session
            now[0] += 2
            result = _success(role, display="Display prose", structured={"reply": {"patch": patch}})
            result["session_id"] = session
            raw = [_init(role) | {"session_id": session}, result]
            return {"stdout": "".join(json.dumps(event) + "\n" for event in raw), "stderr": "", "exit_code": 0,
                    "schema_sha256": call["schema_sha256"]}
        return [_success(role, display="Display prose", structured={"reply": {"findings": []}})], "", 0

    execute, directory, transport, plan, adapter = open_run("ordinary", response, clock=lambda: now[0],
                                                           campaign_seconds=600, with_plan=True)
    original = execute()
    attempt, = original["attempts"]
    assert original["status"] == "paused" and attempt["status"] == "interrupted"
    assert attempt["phase"] == "worker" and attempt["stopped_operation"] == "worker:1"
    assert attempt["reason"] == "Provider reported an allowance stop."
    assert attempt["checkpoint"] == session and attempt["quota_resets_at"] == reset
    assert attempt["checkpoint_candidate"] == attempt["starting_candidate"]
    assert attempt["candidate_iterations"] == attempt["initial_submissions"] == 0
    assert attempt["independent_grade"] is None
    assert (directory / attempt["id"] / "checkout/message.txt").read_text() == "before\n"
    turn, = attempt["provider_receipts"]
    receipt = Path(turn["receipt"]).read_bytes()
    assert sha256(receipt).hexdigest() == turn["sha256"]
    decoded = json.loads(receipt)
    verify_claude_reply("worker", decoded)
    assert decoded["session"] == decoded["continuation"] == session
    assert decoded["native_response"] == transport.calls[0]["native_response"]
    expected_tokens = 983_538 if exact is not None else None
    assert decoded["usage"]["tokens"] == expected_tokens
    assert attempt["usage"]["worker"]["tokens"] == expected_tokens
    if exact is not None:
        assert decoded["native_response"] == exact
        corrupt = {**decoded, "usage": {**decoded["usage"], "tokens": expected_tokens + 1}}
        with pytest.raises(ValueError, match="differs from the original native counter"):
            verify_claude_reply("worker", corrupt)

    with pytest.raises(ValueError, match="must complete their native checks, grade and audit"):
        _qualification_attempt(attempt, plan["schedule"][0], plan["fixtures"][0], plan["harnesses"][0],
                               directory, original["admitted_readiness"], {})

    report = json.loads((directory / "benchmark-report.json").read_text())
    row, = report["attempts"]
    assert all(row[key] == attempt[key] for key in ("status", "reason", "stopped_operation", "quota_resets_at"))
    assert report["pause"]["slot"] == attempt["id"]
    assert report["pause"]["candidate"] == attempt["checkpoint_candidate"]
    assert report["pause"]["role"] == "worker" and report["pause"]["provider"] == "claude"
    assert report["pause"]["grade"] is None and report["pause"]["submitted"] is False
    assert report["pause"]["reset_at"] == reset
    assert row["usage"]["worker"]["tokens"] == expected_tokens
    assert row["usage"]["worker"]["partial"] is False
    html = (directory / "benchmark-report.html").read_text()
    for value in (row["stopped_operation"], row["reason"], datetime.fromtimestamp(reset, timezone.utc).isoformat(),
                  attempt["id"], attempt["checkpoint_candidate"], "Worker", "Ungraded"):
        assert value.lower() in html.lower()
    assert ("983,538" if exact is not None else "unknown") in html

    before_reset = execute(resume=True)
    assert before_reset["status"] == "paused" and before_reset["attempts"] == [attempt]
    assert before_reset["events"] == original["events"] and len(transport.calls) == 1
    now[0] = reset
    restart = execute()
    assert restart["status"] == "paused" and restart["attempts"] == [attempt]
    assert restart["pause"] == original["pause"] and len(transport.calls) == 1
    finished = execute(resume=True)
    resumed, = finished["attempts"]
    assert finished["status"] == "finished" and resumed["status"] == "completed"
    assert resumed["id"] == attempt["id"] and resumed["attempt_started_at"] == attempt["attempt_started_at"]
    assert resumed["initial_submissions"] == 1 and resumed["independent_grade"] == "Pass"
    assert [(call["role"], call["resume"]) for call in transport.calls] == [
        ("worker", None), ("worker", session), ("audit", None),
    ]
    assert sum(event["event"] == "resumed" for event in finished["events"]) == 1
    repeated = execute()
    assert repeated["status"] == "finished" and repeated["attempts"] == [resumed]
    assert repeated["events"] == finished["events"] and len(transport.calls) == 3
    assert Path(turn["receipt"]).read_bytes() == receipt
    for entry in resumed["provider_receipts"]:
        verify_claude_reply(entry["phase"], json.loads(Path(entry["receipt"]).read_bytes()))
    controller = Controller(plan, ROOT, directory, finished, adapter, "", lambda: now[0])
    meter = dict(resumed, phase="worker")
    assert resumed["quota_wait_minutes"] == pytest.approx(87 / 60)
    assert controller.remaining(meter) == pytest.approx(25)
    paths = write_report(plan, finished, directory)
    row, = json.loads(Path(paths["json"]).read_text())["attempts"]
    assert row["quota_wait_minutes"] == resumed["quota_wait_minutes"]
    assert row["wall_minutes"] - row["quota_wait_minutes"] == pytest.approx(5 / 60)
    assert [receipt["tokens"] for receipt in resumed["provider_usage"]["worker"]] == [expected_tokens, None]
    assert row["usage"]["worker"]["tokens"] == expected_tokens
    assert row["usage"]["worker"]["partial"] is (exact is not None)
    html = Path(paths["report"]).read_text()
    assert ("983,538 known tokens" if exact is not None else "unknown") in html
