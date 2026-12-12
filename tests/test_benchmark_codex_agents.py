"""Provider-free exercise of the supervising-chat Codex subagent bridge."""

import fcntl
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

try:
    import pytest
except ModuleNotFoundError:
    pytest = None

if pytest is None:
    import unittest

    raise unittest.SkipTest("The benchmark contracts use pytest fixtures")


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli import benchmark_clients, benchmark_codex_agents

    run = tmp_path / "run"
    run.mkdir(mode=0o700)
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    agent_dir = run / "codex-agents"
    with (run / "run.lock").open("wb") as lease:
        fcntl.flock(lease, fcntl.LOCK_EX)
        yield benchmark_clients, benchmark_codex_agents, agent_dir, checkout


def wait_for_request(agents, directory, *, future=None):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if future is not None and future.done():
            future.result()
        snapshot = agents.pending(directory)
        if snapshot["status"] == "pending":
            return snapshot["request"]
        time.sleep(0.02)
    pytest.fail("A native agent request did not become pending")


def submit_meta(request, agent_id):
    return {
        "request_id": request["id"], "prompt_sha256": request["prompt_sha256"],
        "agent_id": agent_id, "model": request["model"], "effort": request["effort"],
        "started_at": time.time(),
    }


def harness(workflow):
    return {"id": "codex-" + workflow, "provider": "codex", "workflow": workflow,
            "model": "GPT 6.2 Sol", "effort": "high"}


def test_live_codex_waits_for_a_claimed_native_subagent_and_retains_its_reply(bridge):
    clients, agents, directory, checkout = bridge
    role = "worker"
    treatment = "Pinned workflow exercise"
    prompt = json.dumps({"task": "Change the fixture", "flightcheck_instructions": treatment})
    response = json.dumps({"patch": "native subagent patch"})
    agent = "/root/benchmark_worker"
    adapter = clients.client("codex", agent_dir=directory)
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(adapter.request, role, prompt, harness("flightcheck"), timeout=8,
                                 workspace=checkout, checkpoint=None)
        request = wait_for_request(agents, directory)
        assert request["workspace"] == str(checkout.resolve())
        assert treatment in request["message"] and not future.done()
        with pytest.raises(ValueError, match="claimed"):
            agents.submit(directory, {**submit_meta(request, agent), "result": response})
        agents.claim(directory, request["id"])
        with pytest.raises(ValueError, match="already claimed"):
            agents.claim(directory, request["id"])
        reply = {**submit_meta(request, agent), "result": response}
        with pytest.raises(ValueError, match="does not match"):
            agents.submit(directory, {**reply, "model": "different-model"})
        agents.submit(directory, reply)
        with pytest.raises(ValueError, match="No claimed"):
            agents.submit(directory, reply)
        result = future.result(timeout=3)

    assert result["patch"] == "native subagent patch"
    assert result["session"] == agent
    effective = result["effective"]
    assert effective["treatment"]["activation"] == "codex-subagent-message"
    original = agents.verify_receipt(directory, effective["native_agent"], agent, "gpt-6.2-sol", "high",
                                     role, hashlib.sha256(treatment.encode()).hexdigest(), checkout)
    assert original["result"] == response
    assert result["usage"]["tokens"] is None


def test_codex_continues_tool_turn_with_the_same_supervisor_agent(bridge):
    from flightcheck_cli.benchmark_run import _git, _prompt

    clients, agents, directory, checkout = bridge
    _git(checkout, "init", "-q")
    adapter = clients.client("codex", agent_dir=directory)
    agent = "/root/benchmark/worker_1"
    argv = ["git", "diff", "--check"]
    tool_request = {"tools": [{"argv": argv}]}
    fixture = {"id": "offline-source", "brief": "Change the fixture.", "allowed_paths": [], "checks": [argv]}
    attempt = {"workflow": "Ordinary", "checks": []}
    opening = _prompt("worker", fixture, attempt, checkout, "")

    with ThreadPoolExecutor(max_workers=1) as executor:
        first = executor.submit(adapter.request, "worker", opening, harness("ordinary"),
                                timeout=8, workspace=checkout, checkpoint=None)
        request = wait_for_request(agents, directory)
        assert 'patch-only object {"patch":"<unified Git patch>"}' in request["message"]
        assert 'tool-only object {"tools":[{"argv":["executable","argument"]}]}' in request["message"]
        assert "copy its complete argument array verbatim from authorized_tools" in request["message"]
        assert opening in request["message"]
        assert json.loads(opening)["opening"].startswith("Use only the permitted scope. When submitting a change,")
        agents.claim(directory, request["id"])
        agents.submit(directory, {**submit_meta(request, agent), "result": json.dumps(tool_request)})
        outcome = first.result(timeout=3)
        assert outcome["tools"] == tool_request["tools"]
        assert outcome["continuation"] == agent

        tool_result = {"status": "ran", "exit_code": 0, "output": "Public check passed"}
        checkpoint = {"continuation": outcome["continuation"], "results": [tool_result]}
        prompt = _prompt("worker", fixture, {**attempt, "checkpoint": checkpoint}, checkout, "")
        assert json.loads(prompt)["tool_results"] == [tool_result]
        second = executor.submit(adapter.request, "worker", prompt, harness("ordinary"),
                                 timeout=8, workspace=checkout, checkpoint=checkpoint)
        continued = wait_for_request(agents, directory, future=second)
        assert continued["id"] != request["id"]
        assert continued["continuation"] == agent
        assert prompt in continued["message"]
        assert "Use tool_results to prepare your separate patch reply." in continued["message"]
        agents.claim(directory, continued["id"])
        patch = json.dumps({"patch": "continued worker patch"})
        with pytest.raises(ValueError, match="reuse"):
            agents.submit(directory, {**submit_meta(continued, "/root/other_worker"), "result": patch})
        agents.submit(directory, {**submit_meta(continued, agent), "result": patch})
        result = second.result(timeout=3)

    assert result["patch"] == "continued worker patch"
    assert result["session"] == agent
    original = agents.verify_receipt(directory, result["effective"]["native_agent"], agent, "gpt-6.2-sol",
                                     "high", "worker", None, checkout)
    assert original["result"] == patch


def quota_terminal(agent, code="usageLimitExceeded", *, turn_id="native-quota-turn"):
    return {"method": "turn/completed", "params": {"threadId": agent, "turn": {
        "id": turn_id, "status": "failed",
        "error": {"codexErrorInfo": code, "message": "Native allowance exhausted"},
    }}}


def test_codex_quota_stop_is_returned_with_the_same_resumable_agent(bridge):
    clients, agents, directory, checkout = bridge
    adapter = clients.client("codex", agent_dir=directory)
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(adapter.request, "audit", json.dumps({"task": "Check the candidate"}),
                                 harness("flightcheck"), timeout=8, workspace=checkout,
                                 checkpoint="original-audit-child")
        request = wait_for_request(agents, directory)
        assert request["continuation"] == "original-audit-child"
        assert 'Return only {"findings":[]}' in request["message"]
        assert "authorized_tools" not in request["message"]
        assert request["workflow"] == "ordinary" and request["treatment_sha256"] is None
        agents.claim(directory, request["id"])
        quota = {"events": [quota_terminal("original-audit-child")]}
        with pytest.raises(ValueError, match="reuse"):
            agents.submit(directory, {**submit_meta(request, "replacement"), "quota": quota})
        agents.submit(directory, {**submit_meta(request, "original-audit-child"), "quota": quota})
        result = future.result(timeout=3)

    assert result["quota"] == {"reason": "Native allowance exhausted", "code": "usageLimitExceeded"}
    assert result["continuation"] == "original-audit-child"
    original = agents.verify_receipt(directory, result["effective"]["native_agent"], result["session"],
                                     "gpt-6.2-sol", "high", "audit", None, checkout)
    assert original["quota"] == quota
    assert agents.replayed_quota(original) == result["quota"]


@pytest.fixture
def codex_campaign(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli import benchmark_clients as clients, benchmark_codex_agents as agents
    from flightcheck_cli.benchmark_plan import freeze
    from flightcheck_cli.benchmark_run import _git, run, status
    from flightcheck_cli.benchmark_smoke import PATCH, _fixture

    fixture_dir = tmp_path / "fixture"
    fixture_dir.mkdir()
    manifest = tmp_path / "replay.json"
    manifest.write_text(json.dumps(_fixture(fixture_dir)))
    manifest.chmod(0o600)
    revision = _git(ROOT, "rev-parse", "HEAD").stdout.decode().strip()
    plan = freeze({"profile": "replay", "manifest": str(manifest), "workflow_revision": revision,
                   "harnesses": ["codex-ordinary"], "limits": {"attempt_seconds": 30, "campaign_seconds": 60}},
                  ROOT, "codex-quota-bridge-test")
    directory = tmp_path / "run"
    agent_dir = directory / "codex-agents"
    adapter = clients.client("codex", agent_dir=agent_dir)
    monkeypatch.setattr(adapter, "quota_snapshot", lambda *_args, **_kwargs: None)
    clock = [time.time()]

    def execute(*, resume=False):
        return run(plan, directory, ROOT, {"codex": adapter}, plan["sha256"],
                   clock=lambda: clock[0], resume=resume)

    def read_state():
        return status(plan, directory)

    return SimpleNamespace(agents=agents, directory=directory, agent_dir=agent_dir, adapter=adapter,
                           clock=clock, execute=execute, state=read_state, patch=PATCH)


def test_only_verified_native_codex_quota_pauses_campaign(codex_campaign):
    campaign = codex_campaign
    agents, agent_dir = campaign.agents, campaign.agent_dir
    agent = "/root/codex_worker"
    terminal = quota_terminal(agent, "rateLimitExceeded")
    warning = {"method": "account/rateLimits/updated", "params": {
        "rateLimits": {"rateLimitReachedType": None, "primary": {"usedPercent": 93, "resetsAt": 1796885400}},
    }}
    rerouted = {"method": "model/rerouted", "params": {
        "threadId": agent, "turnId": "native-quota-turn",
        "fromModel": "gpt-6.2-sol", "toModel": "different-model",
    }}
    controls = (
        {"reason": "quota warning"},
        {"events": [warning]},
        {"events": [warning, quota_terminal(agent, "modelNotFound")]},
        {"events": [quota_terminal("/root/foreign_worker")]},
        {"events": [rerouted, terminal]},
        {"events": [terminal, rerouted]},
    )
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(campaign.execute)
        request = wait_for_request(agents, agent_dir, future=future)
        agents.claim(agent_dir, request["id"])
        reply = submit_meta(request, agent)
        for quota in controls:
            with pytest.raises(ValueError, match="native rejection|did not complete|rerouted"):
                agents.submit(agent_dir, {**reply, "quota": quota})
            assert agents.pending(agent_dir)["status"] == "claimed"
            assert campaign.state()["status"] == "running"
        agents.submit(agent_dir, {**reply, "quota": {"events": [warning, terminal]}})
        paused = future.result(timeout=5)

    assert paused["status"] == "paused"
    assert paused["pause"]["role"] == "worker" and paused["pause"]["provider"] == "codex"
    assert paused["pause"]["reason"] == "Native allowance exhausted"
    attempt, = paused["attempts"]
    assert attempt["checkpoint"] == agent and attempt["candidate_iterations"] == 0
    assert attempt["independent_grade"] is None
    assert paused["pause"]["reset_at"] is None
    assert json.loads((campaign.directory / "benchmark-report.json").read_text())["status"] == "paused"


@pytest.mark.parametrize("bucket", ["primary", "secondary"])
def test_codex_native_window_reset_blocks_early_resume(codex_campaign, monkeypatch, bucket):
    campaign = codex_campaign
    agents, agent_dir = campaign.agents, campaign.agent_dir
    session = "/root/codex_worker"
    reset_at = int(campaign.clock[0]) + 15
    observed = {"method": "account/rateLimits/updated", "params": {"rateLimits": {
        "rateLimitReachedType": "rate_limit_reached", bucket: {"usedPercent": 100, "resetsAt": reset_at},
    }}}
    with ThreadPoolExecutor(max_workers=1) as executor:
        first = executor.submit(campaign.execute)
        initial = wait_for_request(agents, agent_dir, future=first)
        agents.claim(agent_dir, initial["id"])
        agents.submit(agent_dir, {**submit_meta(initial, session),
                                  "quota": {"events": [observed, quota_terminal(session)]}})
        paused = first.result(timeout=8)
        assert paused["status"] == "paused" and paused["pause"]["reset_at"] == reset_at
        partial_json = json.loads((campaign.directory / "benchmark-report.json").read_text())
        assert partial_json["pause"]["reset_at"] == reset_at
        partial_html = (campaign.directory / "benchmark-report.html").read_text()
        assert datetime.fromtimestamp(reset_at, timezone.utc).isoformat() in partial_html

        def premature_dispatch(*args, **kwargs):
            pytest.fail("Explicit resume dispatched before the frozen native reset")

        campaign.clock[0] = reset_at - 1
        with monkeypatch.context() as guard:
            guard.setattr(campaign.adapter, "request", premature_dispatch)
            early = campaign.execute(resume=True)
        assert early["status"] == "paused" and early["pause"] == paused["pause"]
        assert agents.pending(agent_dir)["request"]["id"] == initial["id"]

        campaign.clock[0] = reset_at
        resumed = executor.submit(campaign.execute, resume=True)
        worker = wait_for_request(agents, agent_dir, future=resumed)
        assert worker["id"] != initial["id"] and worker["phase"] == "worker"
        assert worker["continuation"] == session
        agents.claim(agent_dir, worker["id"])
        agents.submit(agent_dir, {**submit_meta(worker, session), "result": json.dumps({"patch": campaign.patch})})
        audit = wait_for_request(agents, agent_dir, future=resumed)
        assert audit["phase"] == "audit" and audit["continuation"] is None
        agents.claim(agent_dir, audit["id"])
        agents.submit(agent_dir, {**submit_meta(audit, "/root/codex_auditor"), "result": '{"findings":[]}'})
        finished = resumed.result(timeout=8)

    assert finished["status"] == "finished"
    assert finished["attempts"][0]["id"] == paused["pause"]["slot"]
    assert finished["attempts"][0]["independent_grade"] == "Pass"


def test_consumed_codex_quota_turn_cannot_answer_later_claim(codex_campaign):
    campaign = codex_campaign
    agents, agent_dir = campaign.agents, campaign.agent_dir
    session = "/root/codex_worker"
    original = {"events": [quota_terminal(session, turn_id="first-native-turn")]}
    with ThreadPoolExecutor(max_workers=1) as executor:
        first = executor.submit(campaign.execute)
        initial = wait_for_request(agents, agent_dir, future=first)
        agents.claim(agent_dir, initial["id"])
        agents.submit(agent_dir, {**submit_meta(initial, session), "quota": original})
        paused = first.result(timeout=8)
        assert paused["pause"]["operation"] == "worker:1"

        resumed = executor.submit(campaign.execute, resume=True)
        worker = wait_for_request(agents, agent_dir, future=resumed)
        assert worker["id"] != initial["id"] and worker["continuation"] == session
        agents.claim(agent_dir, worker["id"])
        current = submit_meta(worker, session)
        with pytest.raises(ValueError, match="native Codex quota turn already answered an earlier claim"):
            agents.submit(agent_dir, {**current, "quota": original})
        assert agents.pending(agent_dir)["status"] == "claimed"
        assert campaign.state()["status"] == "running"

        second = {"events": [quota_terminal(session, turn_id="second-native-turn")]}
        agents.submit(agent_dir, {**current, "quota": second})
        paused_again = resumed.result(timeout=8)

    assert paused_again["status"] == "paused"
    assert paused_again["pause"]["slot"] == paused["pause"]["slot"]
    assert paused_again["pause"]["operation"] == "worker:2"
    assert paused_again["attempts"][0]["checkpoint"] == session
    assert sum(event["event"] == "quota" for event in paused_again["events"]) == 2


def test_codex_rejects_expired_launch_before_releasing_a_native_request(bridge):
    clients, agents, directory, checkout = bridge
    with pytest.raises(clients.AdmissionExpired):
        clients.client("codex", agent_dir=directory).request(
            "worker", json.dumps({"task": "Apply the change"}), harness("ordinary"),
            timeout=8, workspace=checkout, checkpoint=None, start_by=time.time() - 1
        )
    assert agents.pending(directory)["status"] == "idle"


def test_codex_continuation_cannot_extend_absolute_response_deadline(bridge, monkeypatch):
    clients, agents, directory, checkout = bridge
    now = [time.time()]
    deadline = now[0] + 20
    now_fixture = SimpleNamespace(time=lambda: now[0], sleep=time.sleep)
    monkeypatch.setattr(agents, "time", now_fixture)
    monkeypatch.setattr(clients, "time", now_fixture)
    native_worker = "/root/original_benchmark_worker"
    adapter = clients.client("codex", agent_dir=directory)

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(adapter.request, "worker", "{}", harness("ordinary"), timeout=60,
                                 workspace=checkout, checkpoint={"continuation": native_worker},
                                 start_by=now[0] + 40, deadline=deadline)
        try:
            request = wait_for_request(agents, directory, future=future)
            assert request["continuation"] == native_worker
            assert request["start_by"] == request["response_deadline"] == deadline
            agents.claim(directory, request["id"])
            reply = {**submit_meta(request, native_worker), "started_at": now[0],
                     "result": json.dumps({"patch": "late worker reply"})}
            now[0] = deadline + 1
            with pytest.raises(ValueError, match="No claimed"):
                agents.submit(directory, reply)
            with pytest.raises(agents.AgentReconciliationRequired) as expired:
                future.result(timeout=3)
        finally:
            now[0] = deadline + 60

    assert expired.value.request_id == request["id"]
    assert agents.pending(directory)["status"] == "stop-required"



@pytest.mark.parametrize("disposition", ["interrupted", "not-dispatched"])
def test_claimed_timeout_requires_reconciliation_before_later_dispatch(bridge, disposition):
    clients, agents, directory, checkout = bridge
    adapter = clients.client("codex", agent_dir=directory)
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(adapter.request, "worker", json.dumps({"task": "Apply the change"}),
                                 harness("ordinary"), timeout=0.6, workspace=checkout, checkpoint=None)
        request = wait_for_request(agents, directory)
        agents.claim(directory, request["id"])
        with pytest.raises(agents.AgentReconciliationRequired) as expired:
            future.result(timeout=2)
    assert expired.value.request_id == request["id"]
    assert agents.pending(directory)["status"] == "stop-required"
    assert agents.unresolved_claim(directory) == request["id"]
    with pytest.raises(ValueError, match="terminal disposition"):
        agents.reconcile(directory, {"request_id": request["id"], "agent_id": "/root/blocked", "disposition": "running"})
    observation = {"request_id": request["id"], "disposition": disposition}
    if disposition == "not-dispatched":
        observation["reason"] = "The native tool refused to dispatch"
    else:
        observation["agent_id"] = "/root/blocked"
    agents.reconcile(directory, observation)
    assert agents.reconciled(directory, request["id"])
    assert agents.unresolved_claim(directory) is None
    assert agents.pending(directory)["status"] == "reconciled"
