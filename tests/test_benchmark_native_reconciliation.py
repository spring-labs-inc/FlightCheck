"""Provider-free coverage for a claimed native subagent with uncertain state."""

from pathlib import Path
import json
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
REQUEST_ID = "a" * 32


@pytest.mark.parametrize("failure", ["claimed-timeout", "controller-crash"])
@pytest.mark.parametrize("phase", ["worker", "reviewer"])
def test_unresolved_native_claim_holds_later_slots(tmp_path, monkeypatch, failure, phase):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli import benchmark_codex_agents as bridge
    from flightcheck_cli.benchmark_clients import NATIVE_PROVIDER, model_id
    from flightcheck_cli.benchmark_plan import freeze
    from flightcheck_cli.benchmark_run import run, status
    from flightcheck_cli.benchmark_smoke import PATCH, _fixture

    class AgentReconciliationRequired(ValueError):
        def __init__(self, request_id):
            super().__init__("Claimed subagent timed out")
            self.request_id = request_id

    class ControllerCrash(BaseException):
        pass

    run_dir = tmp_path / "run"
    agent_dir = run_dir / "codex-agents"
    stopped = False
    first_arm = "codex-ordinary" if phase == "worker" else "claude-flightcheck"
    before_hold = ([(first_arm, "worker", "claude")] if phase == "reviewer" else []) + [(first_arm, phase, "codex")]
    operation = "worker:1" if phase == "worker" else "reviewer:2"
    verified, dispatched = [], []

    def unresolved(directory):
        assert directory == agent_dir
        return None if stopped else REQUEST_ID

    def reconciled(directory, request_id):
        assert directory == agent_dir
        assert request_id == REQUEST_ID
        return stopped

    monkeypatch.setattr(bridge, "AgentReconciliationRequired", AgentReconciliationRequired, raising=False)
    monkeypatch.setattr(bridge, "unresolved_claim", unresolved, raising=False)
    monkeypatch.setattr(bridge, "reconciled", reconciled, raising=False)

    class OfflineNativeDouble:
        def verify(self, harness, *, mode, max_tool_dispatches):
            assert mode == "live"
            verified.append(harness["id"])
            return {"ready": True}

        def quota_snapshot(self, harness, *, mode):
            return None

        def request(self, role, prompt, harness, **kwargs):
            arm, provider = harness["id"], harness["provider"]
            dispatched.append((arm, role, provider))
            if arm == first_arm and role == phase:
                assert provider == "codex"
                assert not stopped, "Reconciliation allowed the uncertain native turn to replay"
                if failure == "controller-crash":
                    raise ControllerCrash
                raise AgentReconciliationRequired(REQUEST_ID)
            payload = {"patch": PATCH} if role == "worker" else {"findings": []}
            effective = {"provider": NATIVE_PROVIDER[provider], "model": model_id(provider, harness),
                         "effort": harness["effort"]}
            return {**payload, "effective": effective, "session": f"{arm}-{role}"}

    fixture_root = tmp_path / "fixture"
    fixture_root.mkdir()
    manifest = tmp_path / "replay.json"
    manifest.write_text(json.dumps(_fixture(fixture_root)))
    manifest.chmod(0o600)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    plan = freeze({"profile": "replay", "manifest": str(manifest), "workflow_revision": revision,
                   "harnesses": [first_arm, "claude-ordinary"],
                   "limits": {"attempt_seconds": 45, "campaign_seconds": 300}},
                  ROOT, "reconciliation-test")
    clients = {provider: OfflineNativeDouble() for provider in ("codex", "claude")}

    if failure == "controller-crash":
        with pytest.raises(ControllerCrash):
            run(plan, run_dir, ROOT, clients, plan["sha256"])
        before_resume = status(plan, run_dir)
        assert "native_agent_reconciliation" not in before_resume
        assert before_resume["attempts"][0]["inflight"] == operation
    else:
        before_resume = run(plan, run_dir, ROOT, clients, plan["sha256"])
        assert before_resume["status"] == "blocked"
        assert before_resume["native_agent_reconciliation"]["request_id"] == REQUEST_ID

    before_verified = verified.copy()
    held = run(plan, run_dir, ROOT, clients, plan["sha256"])
    assert held["status"] == "blocked"
    assert held["native_agent_reconciliation"] == {"request_id": REQUEST_ID, "slot": plan["schedule"][0]["id"]}
    assert verified == before_verified
    assert dispatched == before_hold
    assert len(held["attempts"]) == 1
    assert held["attempts"][0]["inflight"] == operation

    stopped = True
    complete = run(plan, run_dir, ROOT, clients, plan["sha256"])
    assert complete["status"] == "finished"
    assert "native_agent_reconciliation" not in complete
    first, second = complete["attempts"]
    assert first["status"] == "incomplete" and first["inflight"] is None
    assert "uncertain outcome" in first["reason"]
    assert first["candidate_iterations"] == (1 if phase == "reviewer" else 0)
    assert second["status"] == "completed"
    assert dispatched == before_hold + [("claude-ordinary", "worker", "claude"), ("claude-ordinary", "audit", "codex")]
