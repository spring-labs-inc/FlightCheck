"""Provider-free coverage for live quota evidence acquisition."""

import hashlib
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
NOW = 10_000


@pytest.fixture
def benchmark(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli import benchmark_clients, benchmark_quota

    monkeypatch.setattr(benchmark_clients, "time", SimpleNamespace(time=lambda: NOW))
    return benchmark_clients, benchmark_quota


@pytest.fixture
def codex_quota(benchmark, monkeypatch):
    clients, quota = benchmark
    account = "private-codex-account"
    shared = {
        "limitId": "codex",
        "credits": {"hasCredits": False, "unlimited": False},
        "primary": {"usedPercent": 18, "resetsAt": NOW + 800, "windowDurationMins": 300},
        "secondary": {"usedPercent": 76, "resetsAt": NOW + 3_000, "windowDurationMins": 10_080},
    }
    specific = {
        "limitId": "sol-allowance", "normalModelSlug": "gpt-6.2-sol",
        "primary": {"usedPercent": 42, "resetsAt": NOW + 900, "windowDurationMins": 300},
    }
    allowance = {
        "accountId": account, "rateLimits": shared,
        "rateLimitsByLimitId": {
            "codex": shared, "sol-allowance": specific,
            "another-model": {"limitId": "another-model", "normalModelSlug": "gpt-6.2-astra"},
        },
    }
    requests = []

    class FakeAppServer:
        def __init__(self, executable, cwd, timeout):
            assert executable == "codex-stub"

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def initialize(self):
            pass

        def call(self, request_id, method, params):
            requests.append(method)
            if method == "model/list":
                return {"result": {"data": [{"displayName": "GPT 6.2 Sol", "model": "gpt-6.2-sol",
                                             "supportedReasoningEfforts": [{"reasoningEffort": "high"}]}]}}
            assert method == "account/rateLimits/read", "Unexpected account probe or model turn"
            return {"result": allowance}

    monkeypatch.setattr(clients, "AppServer", FakeAppServer)
    monkeypatch.setattr(clients, "_executable", lambda *_: "codex-stub")
    harness = {"provider": "codex", "model": "GPT 6.2 Sol", "effort": "high", "workflow": "ordinary"}

    def observe():
        return quota.observe(clients.client("codex"), harness, "live", lambda: NOW)

    return SimpleNamespace(observe=observe, requests=requests, account=account, allowance=allowance,
                           harness=harness, clients=clients)


def test_codex_reads_each_applicable_window_without_a_turn(codex_quota):
    rows = codex_quota.observe()
    assert {row["bucket"]: row["used_percent"] for row in rows} == {
        "codex:primary": 18, "codex:secondary": 76, "sol-allowance:primary": 42,
    }
    assert len({row["window_id"] for row in rows}) == 3
    assert {row["observed_at"] for row in rows} == {NOW}
    assert codex_quota.account not in json.dumps(rows)
    assert codex_quota.requests == ["account/rateLimits/read"]


def test_codex_paid_credit_account_is_not_a_readiness_or_telemetry_gate(codex_quota, tmp_path):
    codex_quota.allowance["rateLimits"]["credits"]["hasCredits"] = True
    ready = codex_quota.clients.client("codex", agent_dir=tmp_path).verify(
        codex_quota.harness, mode="live"
    )
    assert ready["ready"]
    assert codex_quota.observe()
    assert codex_quota.requests == ["account/rateLimits/read"]


@pytest.mark.parametrize("problem", ("unknown-bucket", "partial-window"))
def test_codex_rejects_unverified_quota_windows(codex_quota, problem):
    allowance = codex_quota.allowance
    if problem == "unknown-bucket":
        allowance["rateLimitsByLimitId"]["opaque-bucket"] = {"limitId": "opaque-bucket"}
    else:
        allowance["rateLimits"]["secondary"]["resetsAt"] = None
    assert codex_quota.observe() == []


@pytest.fixture
def claude_quota(benchmark, monkeypatch, tmp_path):
    clients, quota = benchmark
    private = tmp_path.resolve() / "owner-usage"
    private.mkdir(mode=0o700)
    executable = private / "claude-stub"
    executable.write_bytes(b"never executed")
    receipt_path = private / "usage.json"
    auth = {"loggedIn": True, "authMethod": "apiKey", "orgId": "private-org",
            "email": "private@example.test"}
    account = clients._claude_account_sha256(auth)
    identity = {
        "account_sha256": account, "client_sha256": hashlib.sha256(executable.read_bytes()).hexdigest(),
        "model_id": "claude-opus-5", "effort": "high",
    }
    harness = {"provider": "claude", "model": "Opus 5", "effort": "high", "native_observation": {
        **identity, "quota_snapshot_path": str(receipt_path),
    }}
    receipt = {
        **identity, "schema": "flightcheck.claude-usage/1", "source": "Claude account Usage",
        "complete": True, "observed_at": NOW - 2,
        "windows": [
            {"bucket": "five-hour", "reset_at": NOW + 800, "used_percent": 20},
            {"bucket": "weekly-opus", "reset_at": NOW + 3_000, "used_percent": 45},
        ],
    }
    requests = []

    def subprocess_stub(args, **kwargs):
        assert args == [str(executable), "auth", "status"], "A quota read started a model turn"
        requests.append(args)
        return json.dumps(auth)

    monkeypatch.setattr(clients, "_native_subprocess", subprocess_stub)
    monkeypatch.setattr(clients, "_executable", lambda *_: str(executable))

    def publish(**overrides):
        temporary = receipt_path.with_suffix(".new")
        temporary.write_text(json.dumps({**receipt, **overrides}))
        temporary.chmod(0o600)
        temporary.replace(receipt_path)

    def observe():
        return quota.observe(clients.client("claude"), harness, "live", lambda: NOW)

    return SimpleNamespace(
        observe=observe, publish=publish, path=receipt_path, auth=auth,
        harness=harness, requests=requests, freshness=quota.SNAPSHOT_MAX_AGE_SECONDS,
    )


def test_claude_reads_refreshed_account_bound_windows_without_a_turn(claude_quota):
    claude_quota.publish()
    first = claude_quota.observe()
    assert {row["bucket"]: row["used_percent"] for row in first} == {
        "five-hour": 20, "weekly-opus": 45,
    }
    assert {row["source"] for row in first} == {"Claude account Usage (owner observation)"}
    assert "private@example.test" not in json.dumps(first)
    claude_quota.publish(observed_at=NOW - 1)
    second = claude_quota.observe()
    assert [row["window_id"] for row in second] == [row["window_id"] for row in first]
    assert {row["observed_at"] for row in second} == {NOW - 1}
    assert len(claude_quota.requests) == 2
    claude_quota.auth["orgId"] = "different-active-organization"
    assert claude_quota.observe() == []


@pytest.mark.parametrize(
    "override",
    ({"account_sha256": "other"}, {"model_id": "claude-sonnet"}, {"effort": "medium"},
     {"client_sha256": "other"}, {"complete": False}, {"windows": []}),
)
def test_claude_rejects_partial_or_mismatched_receipts(claude_quota, override):
    claude_quota.publish(**override)
    assert claude_quota.observe() == []


def test_claude_rejects_stale_or_unsafe_receipts(claude_quota):
    claude_quota.publish(observed_at=NOW - claude_quota.freshness - 1)
    assert claude_quota.observe() == []
    claude_quota.publish()
    claude_quota.path.chmod(0o644)
    assert claude_quota.observe() == []
    claude_quota.path.chmod(0o600)
    link = claude_quota.path.with_name("linked.json")
    link.symlink_to(claude_quota.path)
    claude_quota.harness["native_observation"]["quota_snapshot_path"] = str(link)
    assert claude_quota.observe() == []


def test_claude_role_launch_uses_native_agent_without_billing_probe(benchmark, monkeypatch, tmp_path):
    clients, _ = benchmark
    directory = tmp_path.resolve()
    monkeypatch.setattr(clients, "_executable", lambda *_: "claude-stub")
    monkeypatch.setattr(clients, "_verify_claude_instruction_isolation", lambda *_: None)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "claude-credential")

    calls = []

    def subprocess_stub(args, **kwargs):
        calls.append(args)
        assert "auth" not in args
        if args[1:] == ["--help"]:
            return ("--agent <agent> --agents <json> --append-system-prompt --system-prompt-snapshot "
                    "--restricted --disable-slash-commands --setting-sources --strict-mcp-config --json-schema <schema>")
        assert kwargs["cwd"] == directory
        assert clients.user_environment(claude=True)["ANTHROPIC_API_KEY"] == "claude-credential"
        assert "ANTHROPIC_API_KEY" not in clients.user_environment()
        name = args[args.index("--agent") + 1]
        definitions = json.loads(args[args.index("--agents") + 1])
        assert name == "flightcheck-benchmark-reviewer" and list(definitions) == [name]
        assert definitions[name]["tools"] == ["Read", "Glob", "Grep", "StructuredOutput"]
        assert args[args.index("--tools") + 1] == "Read,Glob,Grep"
        assert args[args.index("--append-system-prompt") + 1] == "pinned treatment"
        assert "pinned treatment" not in kwargs["input_text"]
        assert kwargs["capture"] is True
        assert json.loads(args[args.index("--json-schema") + 1]) == clients._claude_schema("reviewer")
        stdout = "\n".join(json.dumps(event) for event in (
            {"type": "system", "subtype": "init", "session_id": "claude-review",
             "model": "claude-opus-5", "effort": "high", "apiKeySource": "ANTHROPIC_API_KEY",
             "tools": ["Read", "Glob", "Grep"]},
            {"type": "result", "subtype": "success", "is_error": False, "session_id": "claude-review",
             "structured_output": {"reply": {"verdict": "APPROVE", "findings": []}}},
        ))
        return subprocess.CompletedProcess(args, 0, stdout, "")

    monkeypatch.setattr(clients, "_native_subprocess", subprocess_stub)
    harness = {"provider": "claude", "model": "Opus 5", "effort": "high", "workflow": "flightcheck"}
    client = clients.client("claude")
    assert client.verify(harness, mode="live")["ready"]
    assert client.quota_snapshot(harness, mode="live") is None
    result = client.request(
        "reviewer", json.dumps({"flightcheck_instructions": "pinned treatment"}), harness,
        timeout=10, workspace=directory, checkpoint=None
    )
    assert result["verdict"] == "APPROVE"
    assert result["effective"]["native_agent"] == {
        "kind": "claude-native-agent", "role": "reviewer", "name": "flightcheck-benchmark-reviewer",
    }
    assert len(calls) == 2


@pytest.mark.parametrize("setup_seconds,allowed", ((4, 1), (5, None)))
def test_claude_continuation_uses_remaining_absolute_deadline(
    benchmark, monkeypatch, tmp_path, setup_seconds, allowed,
):
    clients, _ = benchmark
    now = [NOW]
    session = "claude-original-worker"
    calls = []

    def verify_workspace(workspace):
        assert workspace == tmp_path.resolve()
        now[0] += setup_seconds

    def subprocess_stub(args, *, timeout, **kwargs):
        assert allowed is not None, "An expired continuation reached native dispatch"
        assert args[args.index("--resume") + 1] == session
        assert timeout == allowed
        calls.append(timeout)
        stdout = "\n".join(json.dumps(event) for event in (
            {"type": "system", "subtype": "init", "session_id": session, "model": "claude-opus-5",
             "effort": "high", "tools": ["Read", "Glob", "Grep"]},
            {"type": "result", "subtype": "success", "is_error": False, "session_id": session,
             "structured_output": {"reply": {"patch": "corrected patch"}}},
        ))
        return subprocess.CompletedProcess(args, 0, stdout, "")

    monkeypatch.setattr(clients, "time", SimpleNamespace(time=lambda: now[0]))
    monkeypatch.setattr(clients, "_executable", lambda *_: "claude-stub")
    monkeypatch.setattr(clients, "_verify_claude_instruction_isolation", verify_workspace)
    monkeypatch.setattr(clients, "_native_subprocess", subprocess_stub)
    adapter = clients.client("claude")
    harness = {"provider": "claude", "model": "Opus 5", "effort": "high", "workflow": "ordinary"}

    def continue_worker():
        return adapter.request("worker", "{}", harness, timeout=10, workspace=tmp_path,
                               checkpoint={"continuation": session}, deadline=NOW + 5)

    if allowed is None:
        with pytest.raises((clients.AdmissionExpired, clients.ClientError), match="deadline|time"):
            continue_worker()
        assert not calls
    else:
        result = continue_worker()
        assert result["session"] == session
        assert result["patch"] == "corrected patch"
        assert calls == [allowed]


@pytest.mark.parametrize(
    "phase,final_fields,expected",
    [
        pytest.param("worker", {"result": '```json\n{"patch":"candidate patch"}\n```'},
                     "structured_output is missing", id="fenced-worker-patch-is-display"),
        pytest.param("audit", {"result": '{"findings":[]}'},
                     "structured_output is missing", id="plain-audit-json-is-display"),
        pytest.param("audit", {"result": "Unstructured display text",
                               "structured_output": {"reply": {"findings": ["Missed edge case"]}}},
                     {"findings": ["Missed edge case"]}, id="structured-output-takes-precedence"),
        pytest.param("audit", {"structured_output": {"reply": {"tools": [{"argv": ["check"]}]}}},
                     "must contain only findings", id="audit-cannot-request-tools"),
        pytest.param("worker", {"structured_output": {"reply": {"patch": 123}}},
                     "patch must be a string", id="malformed-patch"),
        pytest.param("reviewer", {"structured_output": {"reply": {"verdict": ["APPROVE"], "findings": []}}},
                     "must contain APPROVE or REVISE", id="invalid-verdict-type"),
        pytest.param("reviewer", {"structured_output": {"reply": {"verdict": "PASS", "findings": []}}},
                     "must contain APPROVE or REVISE", id="invalid-verdict"),
        pytest.param("reviewer", {"structured_output": {"reply": {"verdict": "APPROVE", "findings": [], "extra": 1}}},
                     "must contain only", id="unknown-review-field"),
        pytest.param("worker", {"is_error": True, "subtype": "error_max_structured_output_retries",
                                "errors": ["The provider rejected the schema response."]},
                     "The provider rejected the schema response", id="native-schema-rejection"),
    ],
)
def test_claude_native_role_json_response(benchmark, monkeypatch, tmp_path, phase, final_fields, expected):
    clients, _ = benchmark
    monkeypatch.setattr(clients, "_executable", lambda *_: "claude-stub")
    monkeypatch.setattr(clients, "_verify_claude_instruction_isolation", lambda *_: None)

    def subprocess_stub(args, **kwargs):
        assert args[args.index("--agent") + 1] == f"flightcheck-benchmark-{phase}"
        stdout = "\n".join(json.dumps(event) for event in (
            {"type": "system", "subtype": "init", "session_id": "claude-test-session",
             "model": "claude-opus-5", "effort": "high", "tools": ["Read", "Glob", "Grep"]},
            {"type": "result", "subtype": "success", "is_error": False, "session_id": "claude-test-session",
             "usage": {"input_tokens": 17, "output_tokens": 3, "cache_read_input_tokens": 30,
                       "cache_creation_input_tokens": 0}, **final_fields},
        ))
        return subprocess.CompletedProcess(args, int(final_fields.get("is_error", False)), stdout, "")

    monkeypatch.setattr(clients, "_native_subprocess", subprocess_stub)
    harness = {"provider": "claude", "model": "Opus 5", "effort": "high", "workflow": "ordinary"}
    request = clients.client("claude").request
    if isinstance(expected, str):
        with pytest.raises(clients.ClaudeReplyError, match=expected) as rejected:
            request(phase, "{}", harness, timeout=10, workspace=tmp_path, checkpoint=None)
        raw = rejected.value.native_response
        assert all(json.loads(raw["stdout"].splitlines()[-1])[key] == value for key, value in final_fields.items())
    else:
        result = request(phase, "{}", harness, timeout=10, workspace=tmp_path, checkpoint=None)
        assert {key: result[key] for key in expected} == expected
        assert result["usage"]["tokens"] == 50


@pytest.mark.parametrize("defect,reason", [
    ("model", "Observed provider model or effort"),
    ("session", "session identity is unavailable"),
    ("tools", "outside the read-only harness"),
    ("unexpected-tool", "outside the read-only harness"),
    ("effort", "changed the frozen effort"),
    ("assistant-metadata", "invalid assistant metadata"),
    ("quota-metadata", "invalid quota metadata"),
    ("quota-model", "different from the initialized session"),
])
def test_claude_rejected_native_metadata_retains_original_response(benchmark, monkeypatch, tmp_path, defect, reason):
    clients, _ = benchmark
    monkeypatch.setattr(clients, "_executable", lambda *_: "claude-stub")
    monkeypatch.setattr(clients, "_verify_claude_instruction_isolation", lambda *_: None)
    init = {"type": "system", "subtype": "init", "model": "claude-opus-5", "session_id": "claude-original",
            "tools": ["Read", "Glob", "Grep"]}
    result = {"type": "result", "subtype": "success", "is_error": False,
              "structured_output": {"reply": {"patch": "candidate patch"}}}
    events = [init, result]
    if defect == "model":
        init["model"] = "claude-sonnet-5"
    elif defect == "session":
        init["session_id"] = None
    elif defect == "tools":
        init["tools"] = [{}]
    elif defect == "unexpected-tool":
        init["tools"].extend(("StructuredOutput", "Bash"))
    elif defect == "effort":
        init["effort"] = ["high"]
    elif defect == "assistant-metadata":
        events.insert(1, {"type": "assistant", "message": [1]})
    elif defect == "quota-metadata":
        events.insert(1, {"type": "rate_limit_event", "rate_limit_info": [1]})
    elif defect == "quota-model":
        events[1:] = [
            {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected"}},
            {"type": "assistant", "message": {"model": "claude-sonnet-5"}},
        ]
    stdout = "\n".join(json.dumps(event) for event in events)
    monkeypatch.setattr(clients, "_native_subprocess",
                        lambda args, **kwargs: subprocess.CompletedProcess(args, 0, stdout, ""))
    harness = {"provider": "claude", "model": "Opus 5", "effort": "high", "workflow": "ordinary"}
    with pytest.raises(clients.ClaudeReplyError, match=reason) as rejected:
        clients.client("claude").request("worker", "{}", harness, timeout=10, workspace=tmp_path, checkpoint=None)
    assert rejected.value.native_response["stdout"] == stdout


@pytest.mark.parametrize("session", ("/root/benchmark_worker", "/root/bench/pass_2", "native:worker-2"))
def test_codex_accepts_supervisor_session_and_role_receipt_metadata(benchmark, monkeypatch, tmp_path, session):
    import flightcheck_cli

    clients, _ = benchmark

    def exchange(agent_dir, request):
        assert agent_dir == tmp_path
        assert request["checkpoint"] == {"continuation": session}
        return [
            {"id": 10, "result": {
                "model": "gpt-6.2-sol", "reasoningEffort": "high", "workflow": "ordinary",
                "modelProvider": "openai",
                "thread": {"id": session},
                "treatment": {"mode": "ordinary", "activation": "codex-subagent-message", "sha256": None},
                "native_agent": {"kind": "codex-supervisor-subagent", "role": "worker", "name": session,
                                 "request_id": "request-1", "prompt_sha256": "a" * 64},
            }},
            {"method": "item/completed", "params": {"threadId": session, "item": {
                "type": "agentMessage", "text": json.dumps({"patch": "test patch"}),
            }}},
            {"method": "turn/completed", "params": {"threadId": session, "turn": {"status": "completed"}}},
        ]

    monkeypatch.setattr(flightcheck_cli, "benchmark_codex_agents", SimpleNamespace(exchange=exchange), raising=False)
    harness = {"workflow": "ordinary", "model": "GPT 6.2 Sol", "effort": "high"}
    result = clients.client("codex", agent_dir=tmp_path).request(
        "worker", "{}", harness, timeout=10, workspace=tmp_path, checkpoint={"continuation": session}
    )
    assert result["session"] == session
    assert result["effective"]["native_agent"]["request_id"] == "request-1"


def test_codex_rejects_a_mismatched_model_provider_before_returning_patch(benchmark, tmp_path):
    clients, _ = benchmark
    harness = {"provider": "codex", "model": "GPT 6.2 Sol", "effort": "high", "workflow": "ordinary"}
    synthetic = clients.synthetic_transport("codex", lambda _: {
        "patch": "test patch", "effective": {"provider": "anthropic"},
    })
    with pytest.raises(clients.ClientError, match="provider does not match the frozen worker role"):
        clients.client("codex", synthetic).request(
            "worker", "{}", harness, timeout=10, workspace=tmp_path, checkpoint=None
        )


@pytest.mark.parametrize(
    "provider,session",
    (("claude", "/root/worker"), ("codex", "/root/../worker"), ("codex", "/outside/worker"),
     ("codex", "/root/--flag"), ("claude", "--flag")),
)
def test_invalid_checkpoint_is_rejected_before_provider_launch(benchmark, tmp_path, provider, session):
    clients, _ = benchmark

    def unexpected_dispatch(request):
        pytest.fail("An invalid checkpoint reached provider dispatch")

    harness = {"workflow": "ordinary", "model": "GPT 6.2 Sol", "effort": "high"}
    with pytest.raises(clients.ClientError, match="safe native session identity"):
        clients.client(provider, unexpected_dispatch).request(
            "worker", "{}", harness, timeout=10, workspace=tmp_path, checkpoint={"continuation": session}
        )


@pytest.mark.parametrize("scope", ["top-level", "exhausted-window"])
def test_invalid_native_reset_publishes_and_preserves_quota_pause(benchmark, tmp_path, scope):
    clients_module, _ = benchmark
    from flightcheck_cli.benchmark_plan import freeze
    from flightcheck_cli.benchmark_run import run, status
    from flightcheck_cli.benchmark_smoke import PATCH, _fixture

    fixture = _fixture(tmp_path)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    plan = freeze({"mode": "synthetic", "profile": "synthetic", "fixtures": [fixture],
                   "harnesses": ["codex-ordinary"], "workflow_revision": revision}, ROOT, revision)
    directory = tmp_path / "run"
    invalid = 1_796_885_400_000
    quota = ({"resetsAt": invalid} if scope == "top-level"
             else {"primary": {"usedPercent": 100, "resetsAt": invalid}})
    calls = []
    session = "offline-audit-invalid-reset"

    def respond(request):
        phase, checkpoint = request["phase"], request["checkpoint"]
        calls.append((phase, checkpoint))
        if phase == "worker":
            return {"session": "offline-worker", "patch": PATCH}
        if checkpoint is None:
            return {"session": session, "quota": quota}
        assert checkpoint == session
        return {"session": session, "findings": []}

    def execute(*, resume=False):
        transport = clients_module.synthetic_transport("codex", respond)
        clients = {"codex": clients_module.client("codex", transport=transport)}
        return run(plan, directory, ROOT, clients, plan["sha256"], clock=lambda: NOW,
                   mode="synthetic", resume=resume)

    paused = execute()
    assert paused["status"] == "paused"
    pause = paused["pause"]
    original = json.loads(Path(pause["receipt"]).read_text())
    assert original["session"] == session and original["quota"].get("resets_at") is None
    assert pause["reset_at"] is None and pause["submitted"] and pause["grade"] == "Pass"
    assert pause["provider"] == "codex" and pause["role"] == "audit"
    assert pause["candidate"] == paused["attempts"][0]["final_candidate"]
    html = (directory / "benchmark-report.html").read_text()
    data = json.loads((directory / "benchmark-report.json").read_text())
    assert data["pause"] == pause
    assert all(value in html for value in (pause["slot"], pause["candidate"], "Provider reset unavailable", "Pass"))
    assert status(plan, directory)["pause"] == execute()["pause"] == pause
    assert calls == [("worker", None), ("audit", None)]
    final = execute(resume=True)
    assert final["status"] == "finished" and final["attempts"][0]["independent_grade"] == "Pass"
    assert calls == [("worker", None), ("audit", None), ("audit", session)]
    assert execute(resume=True)["events"] == final["events"]
