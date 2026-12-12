"""Provider-free witnesses for the live qualification evidence admission gate."""

import hashlib
import json
from pathlib import Path
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]
SOURCE_CANDIDATE = "a" * 64
FINAL_CANDIDATE = "b" * 64
TREATMENT = "c" * 64


def write_json(path, body):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    data = json.dumps(body).encode()
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def native_record(path, checkout, candidate, argv, scope, code=0):
    from flightcheck_cli.benchmark_run import NATIVE_DEADLINE

    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    log = b"Preserved native output\n"
    path.with_name("output.log").write_bytes(log)
    receipt = {"status": "finished", "exit_code": code, "candidate": candidate, "cwd": str(checkout),
               "command": ["/usr/bin/python3", "-B", "-c", NATIVE_DEADLINE, "10", *argv],
               "coverage": {"requested": scope}, "output": {"status": "complete", "path": "output.log",
                   "sha256": hashlib.sha256(log).hexdigest()}}
    return {"status": "finished", "exit_code": code, "receipt": str(path),
            "receipt_sha256": write_json(path, receipt)}


def claude_evidence(phase, model, effort, session, role_reply, *, quota=None):
    from flightcheck_cli.benchmark_clients import _claude_schema

    schema = json.dumps(_claude_schema(phase), sort_keys=True, separators=(",", ":"))
    init = {"type": "system", "subtype": "init", "model": model, "effort": effort, "session_id": session,
            "tools": ["Read", "Glob", "Grep"]}
    if quota is None:
        terminal = {"type": "result", "subtype": "success", "is_error": False, "session_id": session,
                    "result": "Display prose is not the machine reply.", "structured_output": {"reply": role_reply}}
    else:
        terminal = {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": quota}}
    return {"stdout": "".join(json.dumps(frame) + "\n" for frame in (init, terminal)), "stderr": "",
            "exit_code": 0 if quota is None else 1, "schema_sha256": hashlib.sha256(schema.encode()).hexdigest()}


def native_turn(directory, harness, serial, phase, response, candidate):
    from flightcheck_cli.benchmark_clients import NATIVE_PROVIDER, model_id
    from flightcheck_cli.benchmark_plan import role_harness

    settings = role_harness(harness, phase)
    provider, effort, workflow = (settings[key] for key in ("provider", "effort", "workflow"))
    model = model_id(provider, settings)
    activation = {"codex": "codex-subagent-message", "claude": "claude-native-prompt-flag"}[provider]
    body = {**response, "session": f"{harness['id']}-{phase}",
            "effective": {"model": model, "effort": effort, "provider": NATIVE_PROVIDER[provider],
                          "workflow": workflow, "treatment": {"mode": workflow, "activation": activation,
                              "sha256": TREATMENT if workflow == "flightcheck" else None}}}
    body["effective"]["native_agent"] = agent_evidence(provider, phase, body["session"])
    if provider == "claude":
        quota = response.get("quota")
        role_reply = {key: value for key, value in response.items() if key not in {"continuation", "quota"}}
        body["native_response"] = claude_evidence(
            phase, model, effort, body["session"], role_reply,
            quota=quota["resets_at"] if quota else None)
    path = directory / f"provider-{serial:04d}.json"
    return {"phase": phase, "serial": serial, "receipt": str(path), "candidate": candidate,
            "provider": provider, "model": model, "effort": effort, "sha256": write_json(path, body)}


def agent_evidence(provider, phase, session):
    evidence = {"kind": "claude-native-agent", "role": phase, "name": f"flightcheck-benchmark-{phase}"}
    if provider == "codex":
        evidence.update(kind="codex-supervisor-subagent", name=session)
    return evidence


def stub_bridge_receipts(monkeypatch, patch="worker patch"):
    from flightcheck_cli import benchmark_codex_agents

    def verify_receipt(directory, agent, session, model, effort, phase, treatment_digest, workspace):
        assert directory.name == "codex-agents"
        assert workspace.parent.parent == directory.parent and workspace.name == "checkout"
        assert agent == agent_evidence("codex", phase, session)
        assert model == "gpt-6.2-sol" and effort == "high"
        assert treatment_digest is None or len(treatment_digest) == 64
        output = {"worker": {"patch": patch}, "reviewer": {"verdict": "APPROVE", "findings": []},
                  "audit": {"findings": []}}
        return {"result": json.dumps(output[phase])}

    monkeypatch.setattr(benchmark_codex_agents, "verify_receipt", verify_receipt)


@pytest.fixture
def completed_block(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli import benchmark_plan as plans
    from flightcheck_cli.benchmark_cli import _qualification_settings
    from flightcheck_cli.benchmark_quota import _requirements, dispatch_deadline

    stub_bridge_receipts(monkeypatch)
    directory = tmp_path / "qualification"
    directory.mkdir(mode=0o700)
    fixture_id = "django-composite-query"
    plan = plans.freeze({"profile": "qualification", "qualification_fixture": fixture_id,
                         "limits": {"attempt_seconds": 60, "campaign_seconds": 720,
                                    "quota_points_per_attempt": {"codex": 10, "claude": 10}},
                         "fixtures": {fixture_id: {"checks": [["/usr/bin/true"]],
                                                    "grader": ["/usr/bin/false"]}}},
                        ROOT, "fixture-runner")
    fixture = plan["fixtures"][0]
    inputs = {"flightcheck_workflow_sha256": TREATMENT}
    state = {"schema": 1, "mode": "live", "status": "finished", "plan_sha256": plan["sha256"],
             "campaign_started_at": 100, "quota_admissions": [], "attempts": [],
             "admitted_readiness": {"ready": True, "inputs": inputs, "harnesses": {}}}
    for slot, harness in zip(plan["schedule"], plan["harnesses"]):
        parent = directory / slot["id"]
        checkout = parent / "checkout"
        flightcheck = harness["workflow"] == "flightcheck"
        effective = _qualification_settings(harness)
        state["admitted_readiness"]["harnesses"][harness["id"]] = effective
        checks = [native_record(parent / "native-checks/native-01/evidence/check-01/run.json", checkout,
                                FINAL_CANDIDATE, fixture["checks"][0], "required native check 1")]
        grade = native_record(parent / "private-grader/native-01/evidence/check-01/run.json", checkout,
                              FINAL_CANDIDATE, fixture["grader"], "common private grading fixture")
        reviewer = {"verdict": "APPROVE", "findings": []}
        turns = [native_turn(parent, harness, 1, "worker", {"patch": "worker patch"}, SOURCE_CANDIDATE)]
        if flightcheck:
            turns.append(native_turn(parent, harness, 2, "reviewer", reviewer, FINAL_CANDIDATE))
        turns.append(native_turn(parent, harness, len(turns) + 1, "audit", {"findings": []}, FINAL_CANDIDATE))
        state["attempts"].append({**slot, "status": "completed", "phase": "audit", "reached_endpoint": True,
                                 "attempt_started_at": 110, "revision": fixture["revision"],
                                 "independent_grade": "Pass", "post_flight_review": {"status": "Reviewed", "findings": []},
                                 "final_verdict": "APPROVE" if flightcheck else None,
                                 "review_history": ["APPROVE"] if flightcheck else [],
                                 "provider": harness["provider"].capitalize(), "model": harness["model"],
                                 "effort": harness["effort"], "workflow": "FlightCheck" if flightcheck else "Ordinary",
                                 "final_candidate": FINAL_CANDIDATE, "starting_candidate": SOURCE_CANDIDATE,
                                 "roles": harness["roles"], "prior_effective": effective,
                                 "provider_requests": len(turns),
                                 "provider_receipts": turns, "checks": checks, "grading_record": grade,
                                 "grading_receipt": grade["receipt"]})
    receipts, proofs = {}, []
    for sample, code in (("baseline", 1), ("reference", 0)):
        sample_root = directory / "calibration" / "grader-original" / fixture_id / sample
        record = native_record(sample_root / "evidence/native-01/evidence/check-01/run.json",
                               sample_root / "checkout", SOURCE_CANDIDATE, fixture["grader"], "grade " + sample, code)
        receipts[record["receipt"]] = record.pop("receipt_sha256")
        proofs.append({**record, "fixture": fixture_id, "sample": sample, "passed": True})
    state["calibration"] = {"ready": True, "checks": proofs, "receipts": receipts,
                            "key": plans.digest({"fixtures": plan["fixtures"], "inputs": inputs})}
    for index, attempt in enumerate(state["attempts"]):
        remaining = plan["schedule"][index:]
        providers = {}
        for provider, requirement in _requirements(plan, remaining).items():
            providers[provider] = {
                "required_points": requirement["required_points"],
                "windows": [{"provider": provider, "bucket": "primary", "window_id": provider + "-window",
                             "reset_at": 1000, "observed_at": 104, "used_percent": 20,
                             "source": "fixture account observation"}],
            }
        quota = {"ready": True, "observed_at": 105, "providers": providers}
        state["quota_admissions"].append({"at": 105, "slots": [row["id"] for row in remaining], "quota": quota})
        attempt["first_dispatch_admission"] = {
            "at": 105, "checked_at": 110,
            "start_by": dispatch_deadline(quota, 820),
        }
    write_json(directory / "plan.json", plan)
    write_json(directory / "state.json", state)
    return directory, plan, state


def test_measured_gate_accepts_complete_exact_qualification_across_billing_metadata(completed_block):
    from flightcheck_cli.benchmark_cli import live_gate

    directory, plan, _ = completed_block
    live_gate({**plan, "profile": "builtin", "billing": "operator-configured"}, directory, ROOT)


def test_completed_qualification_can_follow_retained_failed_quota_observation(completed_block):
    from flightcheck_cli.benchmark_cli import live_gate

    directory, plan, state = completed_block
    prior = {"at": 100, "slots": [row["id"] for row in plan["schedule"]],
             "quota": {"ready": False, "providers": {}}}
    state["quota_admissions"].insert(0, prior)
    write_json(directory / "state.json", state)
    live_gate({**plan, "profile": "builtin"}, directory, ROOT)


def test_completed_qualification_accepts_claude_tool_and_quota_turns_before_final_reply(completed_block):
    from flightcheck_cli.benchmark_cli import live_gate

    directory, plan, state = completed_block
    harness = next(row for row in plan["harnesses"] if row["id"] == "claude-ordinary")
    attempt = next(row for row in state["attempts"] if row["harness"] == harness["id"])
    slot = directory / attempt["id"]
    session = f"{harness['id']}-worker"
    turns = [
        native_turn(slot, harness, 1, "worker", {
            "tools": [{"argv": plan["fixtures"][0]["checks"][0]}], "continuation": session,
        }, SOURCE_CANDIDATE),
        native_turn(slot, harness, 2, "worker", {
            "quota": {"reason": "Provider reported an allowance stop.", "resets_at": 200},
            "continuation": session,
        }, SOURCE_CANDIDATE),
        native_turn(slot, harness, 3, "worker", {"patch": "worker patch"}, SOURCE_CANDIDATE),
        native_turn(slot, harness, 4, "audit", {"findings": []}, FINAL_CANDIDATE),
    ]
    attempt.update(provider_receipts=turns, provider_requests=len(turns), interrupted=True)
    write_json(directory / "state.json", state)
    live_gate({**plan, "profile": "builtin"}, directory, ROOT)


@pytest.mark.parametrize("damage", [
    "malformed-evidence", "endpoint-flags-only", "interrupted", "duplicate-slot", "wrong-pin", "unfinished-audit",
    "wrong-reviewer-provider", "wrong-audit-provider",
    "synthetic-treatment", "non-native-agent", "tampered-codex-output", "reused-session", "failed-calibration",
    "missing-claude-original", "wrong-claude-schema", "tampered-claude-output", "claude-init-model", "claude-init-tools",
    "claude-result-session",
    "missing-check", "tampered-log",
    "wrong-grade-candidate", "no-whole-block-admission", "unknown-quota", "quota-reset-before-dispatch", "late-slot-dispatch",
])
def test_measured_gate_rejects_incomplete_or_mismatched_qualification(completed_block, damage):
    from flightcheck_cli.benchmark_cli import live_gate

    directory, plan, state = completed_block
    first, second, *_ = state["attempts"]
    if damage == "malformed-evidence":
        state["admitted_readiness"]["harnesses"] = ["missing object"]
    elif damage == "endpoint-flags-only":
        state["attempts"] = [{"reached_endpoint": True} for attempt in state["attempts"]]
    elif damage == "interrupted":
        state["status"] = "interrupted"
        first["status"] = "interrupted"
    elif damage == "duplicate-slot":
        state["attempts"][1] = first
    elif damage == "wrong-pin":
        second["revision"] = "f" * 40
    elif damage == "unfinished-audit":
        first["post_flight_review"]["status"] = "Unavailable"
    elif damage in ("synthetic-treatment", "non-native-agent", "tampered-codex-output", "reused-session"):
        entry = first["provider_receipts"][0 if damage in {"non-native-agent", "tampered-codex-output"} else -1]
        path = Path(entry["receipt"])
        payload = json.loads(path.read_text())
        if damage == "synthetic-treatment":
            payload["effective"]["treatment"]["activation"] = "synthetic"
        elif damage == "non-native-agent":
            payload["effective"]["native_agent"]["kind"] = "codex-root-thread"
        elif damage == "tampered-codex-output":
            payload["patch"] = "replacement patch"
        else:
            payload["session"] = json.loads(Path(first["provider_receipts"][0]["receipt"]).read_text())["session"]
        entry["sha256"] = write_json(path, payload)
    elif damage in {"missing-claude-original", "wrong-claude-schema", "tampered-claude-output",
                    "claude-init-model", "claude-init-tools", "claude-result-session"}:
        claude = next(attempt for attempt in state["attempts"] if attempt["provider"] == "Claude")
        entry = claude["provider_receipts"][0]
        path = Path(entry["receipt"])
        payload = json.loads(path.read_bytes())
        if damage == "missing-claude-original":
            payload.pop("native_response")
        elif damage == "wrong-claude-schema":
            payload["native_response"]["schema_sha256"] = "d" * 64
        else:
            original = payload["native_response"]
            init, terminal = map(json.loads, original["stdout"].splitlines())
            if damage == "tampered-claude-output":
                terminal["structured_output"]["reply"]["patch"] = "A different native patch"
            elif damage == "claude-init-model":
                init["model"] = "claude-other"
            elif damage == "claude-init-tools":
                init["tools"].append("Bash")
            elif damage == "claude-result-session":
                terminal["session_id"] = "claude-other-session"
            original["stdout"] = "".join(json.dumps(frame) + "\n" for frame in (init, terminal))
        # Rebind the local receipt digest to isolate the comparison against the
        # original native evidence from the ordinary file-integrity guard.
        entry["sha256"] = write_json(path, payload)
    elif damage in {"wrong-reviewer-provider", "wrong-audit-provider"}:
        claude = next(attempt for attempt in state["attempts"] if attempt["harness"] == "claude-flightcheck")
        phase = "reviewer" if damage == "wrong-reviewer-provider" else "audit"
        entry = next(row for row in claude["provider_receipts"] if row["phase"] == phase)
        path = Path(entry["receipt"])
        payload = json.loads(path.read_bytes())
        if phase == "reviewer":
            payload["effective"]["provider"] = "anthropic"
            entry["sha256"] = write_json(path, payload)
        else:
            entry["provider"] = "claude"
    elif damage == "failed-calibration":
        state["calibration"]["checks"][0]["passed"] = False
    elif damage == "missing-check":
        first["checks"] = []
    elif damage == "tampered-log":
        Path(first["checks"][0]["receipt"]).with_name("output.log").write_text("Overwritten")
    elif damage == "wrong-grade-candidate":
        record = first["grading_record"]
        path = Path(record["receipt"])
        packet = json.loads(path.read_bytes())
        packet["candidate"] = SOURCE_CANDIDATE
        record["receipt_sha256"] = write_json(path, packet)
    elif damage == "no-whole-block-admission":
        state["quota_admissions"][0]["slots"].pop()
    elif damage == "unknown-quota":
        state["quota_admissions"][0]["quota"]["providers"]["claude"]["windows"][0]["used_percent"] = None
    elif damage == "quota-reset-before-dispatch":
        state["quota_admissions"][0]["quota"]["providers"]["claude"]["windows"][0]["reset_at"] = 109
    elif damage == "late-slot-dispatch":
        second["first_dispatch_admission"]["checked_at"] = second["first_dispatch_admission"]["start_by"] + 1
    write_json(directory / "state.json", state)

    with pytest.raises(ValueError, match="has not qualified all four arms"):
        live_gate({**plan, "profile": "builtin"}, directory, ROOT)


def test_qualification_requires_the_exact_pinned_schedule(completed_block):
    from flightcheck_cli.benchmark_cli import live_gate

    directory, plan, _ = completed_block
    changed = {**plan, "schedule": list(reversed(plan["schedule"]))}
    with pytest.raises(ValueError, match="exact four scheduled harnesses"):
        live_gate(changed, directory, ROOT)


@pytest.mark.parametrize(("reservation", "failing_arm"), [
    (None, None),
    ({"codex": 5}, None),
    ({"codex": 5, "claude": 5}, None),
    pytest.param(None, "claude-ordinary", id="graded-fail-with-completed-audit"),
])
def test_actual_controller_ledger_is_accepted_with_provider_free_doubles(
        tmp_path, monkeypatch, reservation, failing_arm):
    monkeypatch.syspath_prepend(str(ROOT / "src"))
    from flightcheck_cli import benchmark_plan as plans
    from flightcheck_cli.benchmark_cli import live_gate
    from flightcheck_cli.benchmark_clients import NATIVE_PROVIDER, model_id
    from flightcheck_cli.benchmark_run import _git, run
    from flightcheck_cli.benchmark_smoke import PATCH, _fixture

    stub_bridge_receipts(monkeypatch, patch=PATCH)
    fixture_root = tmp_path / "fixture"
    fixture_root.mkdir()
    manifest = tmp_path / "toy-source.json"
    fixture = _fixture(fixture_root)
    if failing_arm:
        # The public check accepts a partial result that the private grader rejects.
        fixture["checks"][0][-1] = (
            "from pathlib import Path; "
            "assert Path('message.txt').read_text().strip() in {'before', 'after', 'partial'}"
        )
    write_json(manifest, fixture)
    manifest.chmod(0o600)
    revision = _git(ROOT, "rev-parse", "HEAD").stdout.decode().strip()
    plan = plans.freeze({"profile": "qualification", "manifest": str(manifest), "workflow_revision": revision,
                         "limits": {"attempt_seconds": 45, "campaign_seconds": 300,
                                    "quota_points_per_attempt": reservation}},
                        ROOT, "provider-free-integration")

    assert plan["fixtures"][0]["manifest_sha256"] == hashlib.sha256(manifest.read_bytes()).hexdigest()

    def verified_settings(harness):
        provider = harness["provider"]
        return {"ready": True, "connection": "native", "model": model_id(provider, harness),
                "effort": harness["effort"], "workflow": harness["workflow"]}

    dispatches = []

    class OfflineNativeDouble:
        def __init__(self, provider):
            self.provider = provider

        def verify(self, harness, *, mode, max_tool_dispatches=None):
            assert mode == "live" and max_tool_dispatches is None and harness["provider"] == self.provider
            return verified_settings(harness)

        def quota_snapshot(self, harness, *, mode):
            assert mode == "live"
            if harness["provider"] not in (reservation or {}):
                return None
            now = time.time()
            return {"provider": harness["provider"], "bucket": "primary", "window_id": "offline-window",
                    "reset_at": now + 600, "observed_at": now, "used_percent": 0,
                    "source": "provider-free native test double"}

        def request(self, phase, prompt, harness, *, timeout, workspace, checkpoint, start_by=None, deadline=None):
            assert timeout > 0 and checkpoint is None
            provider = harness["provider"]
            assert provider == self.provider
            dispatches.append((harness["id"], phase, provider))
            effective = verified_settings(harness)
            workflow = effective["workflow"] if phase != "audit" else "ordinary"
            instructions = json.loads(prompt).get("flightcheck_instructions")
            assert bool(instructions) == (workflow == "flightcheck")
            activation = {"codex": "codex-subagent-message", "claude": "claude-native-prompt-flag"}[provider]
            treatment = {"mode": workflow, "activation": activation,
                         "sha256": hashlib.sha256(instructions.encode()).hexdigest() if instructions else None}
            session = f"{harness['id']}.{phase}"
            effective.update(workflow=workflow, treatment=treatment, provider=NATIVE_PROVIDER[provider],
                             native_agent=agent_evidence(provider, phase, session))
            patch = PATCH.replace("+after\n", "+partial\n") if harness["id"] == failing_arm else PATCH
            outputs = {"worker": {"patch": patch}, "reviewer": {"verdict": "APPROVE", "findings": []},
                       "audit": {"findings": []}}
            response = {**outputs[phase], "effective": effective, "session": session}
            if provider == "claude":
                response["native_response"] = claude_evidence(
                    phase, effective["model"], effective["effort"], session, outputs[phase])
            return response

    directory = tmp_path / "live-shape-qualification"
    directory.mkdir(mode=0o700)
    write_json(directory / "plan.json", plan)
    fake_clients = {provider: OfflineNativeDouble(provider) for provider in ("codex", "claude")}
    state = run(plan, directory, ROOT, fake_clients, plan["sha256"], mode="live")
    assert state["status"] == "finished" and all(row["status"] == "completed" for row in state["attempts"]), state
    failed = [attempt for attempt in state["attempts"] if attempt["independent_grade"] == "Fail"]
    assert [attempt["harness"] for attempt in failed] == ([failing_arm] if failing_arm else [])
    assert dispatches == [
        ("codex-flightcheck", "worker", "codex"),
        ("codex-flightcheck", "reviewer", "codex"),
        ("codex-flightcheck", "audit", "codex"),
        ("codex-ordinary", "worker", "codex"),
        ("codex-ordinary", "audit", "codex"),
        ("claude-flightcheck", "worker", "claude"),
        ("claude-flightcheck", "reviewer", "codex"),
        ("claude-flightcheck", "audit", "codex"),
        ("claude-ordinary", "worker", "claude"),
        ("claude-ordinary", "audit", "codex"),
    ]
    if reservation:
        initial = state["quota_admissions"][0]["quota"]["providers"]
        assert initial["codex"]["required_points"] == 4 * reservation["codex"]
        assert initial["claude"]["required_points"] == (2 * reservation["claude"] if "claude" in reservation else None)
    measured_plan = {**plan, "profile": "builtin"}
    live_gate(measured_plan, directory, ROOT)

    if failed:
        attempt, = failed
        assert attempt["grading_record"]["exit_code"] == 1
        assert attempt["reached_endpoint"] is False
        assert attempt["post_flight_review"]["status"] == "Reviewed"
        attempt["reached_endpoint"] = True
        write_json(directory / "state.json", state)
        with pytest.raises(ValueError, match="has not qualified all four arms"):
            live_gate(measured_plan, directory, ROOT)
