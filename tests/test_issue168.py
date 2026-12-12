"""Focused witnesses for final review, controller guidance and reply delivery."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import signal
import subprocess
import sys

import test_card_recovery
import test_installation
import test_repair_loop
import test_reply

PRODUCT = Path(os.environ.get("FLIGHTCHECK_PRODUCT_ROOT", Path(__file__).resolve().parents[1]))
GUIDE = "workflow/docs/development-workflow.md"
SKILL = "workflow/skills/flightcheck/SKILL.md"
REVIEWER = "workflow/reviewers/workflow-evidence-reviewer.toml"


def read(path):
    return (PRODUCT / path).read_text()


@contextmanager
def fixture(case, method="runTest"):
    instance = case(method)
    instance.setUp()
    try:
        yield instance
    finally:
        instance.doCleanups()


def test_final_revise_public_handoff():
    with fixture(test_repair_loop.RepairLoopTests) as case:
        case.handoff("preflight", 0)
        case.pass_all()
        before = case.ready_packet()
        request = {
            "id": "request-c",
            "criterion": "c",
            "input": "broken input-c",
            "expected": "The affected check rejects the broken input",
            "reason": "Existing proof could miss input-c corruption",
            "dependency_ids": ["criterion-c"],
        }
        native = case.review_file(
            before, sufficient=("a", "b"), findings=[case.blocker("c", kind="functional")], requests=[request],
        )
        verdict = case.handoff("verdict", 1, native)
        assert verdict["verdict"] == "REVISE"
        assert not verdict["ready_for_approval"]
        checkpoint = case.task["review_checkpoint"]
        assert checkpoint["claims"] == ["a", "b"]
        assert "test-request:request-c" in checkpoint["unresolved_obligations"]
        retained = case.handoff("review")
        pending = retained["incremental_evidence"]["unresolved_obligations"]
        assert any(row["kind"] == "test-request" and row["id"] == "request-c" for row in pending)
        ledger = json.loads((case.evidence / "review-obligations.json").read_text())
        assert ledger["findings"]["defect-c"]["spec"]["dependency_ids"] == ["criterion-c"]
        assert ledger["requests"]["request-c"]["spec"]["dependency_ids"] == ["criterion-c"]
        assert case.states(retained) == {"a": "accepted", "b": "accepted", "c": "reopened"}


def require_direct_final_recording(skill, guide):
    assert "directly to `handoff.py verdict`" in skill
    assert "Use `handoff.py requests` for applicable non-final" in skill
    assert "directly to `handoff.py verdict` once" in guide
    assert "without a preliminary `requests` call" in guide


def test_canonical_handoff_routing():
    require_direct_final_recording(read(SKILL), read(GUIDE))


def test_approval_holds():
    for fault in (None, "basis", "obligation", "stale-proof"):
        with fixture(test_repair_loop.RepairLoopTests) as case:
            case.handoff("preflight", 0)
            case.pass_all()
            packet = case.ready_packet()
            assert "review_validation" not in case.task
            assert not current_landing_decision(case)
            if fault == "obligation":
                request = {"id": "pending", "criterion": "a", "input": "broken a",
                           "expected": "check a fails", "reason": "Identify the unknown failure"}
                case.handoff("requests", 0, case.review_file(packet, requests=[request], verdict="REVISE"))
                case.probe(case.handoff("review"))
                packet = case.handoff("review")
            if fault == "stale-proof":
                receipt = case.evidence / json.loads((case.evidence / "gate-a.json").read_text()) / "run.json"
                output = receipt.with_name("output.log")
                output.write_bytes(output.read_bytes() + b"stale proof\n")
                case.probe(case.handoff("review"))
                packet = case.handoff("review")
            native = case.review_file(packet, **({"decision_basis_sha256": "0" * 64} if fault == "basis" else {}))
            outcome = case.handoff("verdict", 0 if fault is None else (2 if fault == "basis" else 1), native)
            if fault == "basis":
                assert "review_validation" not in case.task
                assert not current_landing_decision(case)
                continue
            assert outcome["ready_for_approval"] == (fault is None)
            if fault:
                assert "review_validation" not in case.task
                assert not current_landing_decision(case)
            else:
                accepted = case.task["review_validation"]
                assert accepted["ready_for_approval"]
                assert accepted["candidate"] == case.task["candidate"]
                context = accepted["incremental_context"]
                assert context["decision_basis_sha256"] == packet["incremental_evidence"]["decision_basis_sha256"]
                case.probe(case.handoff("review"))
                assert current_landing_decision(case)
                case.task["candidate"] = "B"
                case.probe(case.handoff("review"))
                assert not current_landing_decision(case)


def current_landing_decision(case):
    # Evaluate the production helpers without recording a new verdict or
    # mutating provider state. Retained approval and its current applicability
    # are separate checks.
    program = """
import json
from pathlib import Path
import sys
from handoff import build_packet
from proof import accepted_context, incremental_configuration, verdict_status

root = Path(sys.argv[1])
task = json.loads((root / "task.json").read_text())
accepted = accepted_context(root, incremental_configuration(task, root))
if accepted is None:
    print("false")
else:
    native = accepted["native_review"]
    review = json.loads((root / native["reference"]).read_text())
    packet = build_packet(task, root, final=True)
    result = verdict_status(task, root, packet, review, native["sha256"])
    print(json.dumps(result["ready_for_approval"]))
"""
    command = [sys.executable, "-B", "-c", program, str(case.evidence)]
    env = dict(case.env, PYTHONPATH=str(PRODUCT / "workflow/scripts"))
    return json.loads(subprocess.check_output(command, cwd=case.checkout, env=env, text=True, timeout=30))


def test_prelaunch_assertion_walkthrough():
    guide = read(GUIDE).split("### Before expensive qualification", 1)[1].split("\n## ", 1)[0]
    assert "observable and expected result" in guide and "actual assertion" in guide
    assert "Run the focused checks before broad launch" in guide
    assert "which cases genuinely require the broad run and why" in guide
    assert "Resolve known material scope or proof decisions before launch" in guide
    assert "selected gate and its existing readiness probe" in guide


def test_blocking_request_precision():
    role = read(REVIEWER)
    for requirement in ("material acceptance claim", "concrete failure the current proof would miss",
                        "smallest check that can resolve it", "both blocking findings and test requests when known",
                        "unknown or global effects", "routine suggestions advisory"):
        assert requirement.casefold() in role.casefold()


def test_independent_review_routing():
    skill = read(SKILL)
    guide = read(GUIDE)
    assert "conditional early CODE and one independent final skeptical code-and-evidence review" in skill
    assert "material risk" in skill
    assert "ask one independent final reviewer to inspect the current diff and evidence" in guide.lower()


def test_default_repair_guidance():
    guide = read(GUIDE)
    assert "no default cycle count or timed continuation limit" in guide
    assert "A second REVISE alone does not require a pause" in guide
    assert "A failed authoritative gate returns to applicable Plan or Implement recovery" in guide
    assert "Unresolved blockers hold landing" in guide


def test_explicit_repair_boundary_guidance():
    guide = read(GUIDE)
    assert "At an explicit owner checkpoint or cap" in guide
    assert "before an action exceeds authorized scope or spending" in guide
    assert "preserve the current verdict, valid evidence and outstanding obligations" in guide
    assert "ask the owner whether to continue" in guide


def test_gate_wait_guidance():
    guide = read(GUIDE)
    assert (
        "one controller registers the due gate before launching it in the background through the existing recorder"
        in guide
    )
    assert "Park the implementation worker" in guide
    assert "existing recorder completion and card heartbeat" in guide
    assert "completion, failure, stale heartbeat or owner input" in guide
    assert "one bounded observer only when the client needs one" in guide
    assert "Reconcile the current attempt before retrying" in guide


def test_routine_footer_replies():
    for execution, expected_status in (("local", "published"), ("remote", "unavailable")):
        with fixture(test_reply.ReplyTests) as case:
            route = case.api("prepare", "--execution", execution, expected=int(execution == "remote"))
            assert route["publication"] == "verified"
            assert bool(route["user_url"]) == (execution == "local")
            checked = case.check("Controller update for the current candidate.", "update", 0, "--execution", execution)
            assert checked["reply_valid"] and checked["status"] == expected_status
            assert case.draft.read_text() == "Controller update for the current candidate."


def stop_hook(case, env, event, message=""):
    entry = case.checkout / "status-card/maintainer.py"
    payload = {"hook_event_name": event, "cwd": str(case.checkout),
               "session_id": env["CODEX_THREAD_ID"], "turn_id": "guard-format",
               "last_assistant_message": message}
    result = subprocess.check_output([sys.executable, "-B", str(entry), "hook"],
                                     input=json.dumps(payload), text=True,
                                     cwd=case.checkout, env=env, timeout=20)
    return json.loads(result)


def guarded_reply(case, env, draft, expected):
    case.draft.write_text(draft)
    result = case.api("check", "--reply-file", str(case.draft), env=env, expected=expected)
    native = stop_hook(case, env, "Stop", draft)
    assert result["reply_valid"] == (expected == 0)
    assert native.get("decision") == ("block" if expected else None)
    return result


def test_guard_rejects_indented_wrong_task_footer():
    for execution in ("local", "remote"):
        with fixture(test_reply.ReplyTests) as case:
            env = dict(case.env, CODEX_THREAD_ID="guard-format")
            if execution == "remote":
                env["SSH_CONNECTION"] = "synthetic worker"
            stop_hook(case, env, "UserPromptSubmit")
            route = case.api("prepare", env=env, expected=int(execution == "remote"))
            outcome = guarded_reply(case, env, "Controller update.", 0)
            if execution == "local":
                guarded_reply(case, env, "Controller update.\n\n" + route["footer"], 0)
            else:
                assert outcome["status"] == "unavailable" and outcome["user_url"] is None
            wrong_url = route["host_url"].replace("/test-change/", "/wrong-task/")
            wrong = "Controller update.\n\n  FlightCheck: [&lt; status /&gt;](" + wrong_url + ")"
            guarded_reply(case, env, wrong, 1)


def test_guard_rejects_contradictory_formatted_verdict():
    for execution in ("local", "remote"):
        with fixture(test_reply.ReplyTests) as case:
            env = dict(case.env, CODEX_THREAD_ID="guard-format")
            if execution == "remote":
                env["SSH_CONNECTION"] = "synthetic worker"
            stop_hook(case, env, "UserPromptSubmit")
            case.api("prepare", env=env, expected=int(execution == "remote"))
            for label in ("Verdict:", "**Verdict:**", "**Verdict**:", "- **Verdict:**", "  > __Verdict:__"):
                guarded_reply(case, env, f"{label} Pending", 0)
                guarded_reply(case, env, f"{label} APPROVE", 1)


def test_guard_rejects_single_emphasis_verdict():
    for execution in ("local", "remote"):
        with fixture(test_reply.ReplyTests) as case:
            env = dict(case.env, CODEX_THREAD_ID="guard-format")
            if execution == "remote":
                env["SSH_CONNECTION"] = "synthetic worker"
            stop_hook(case, env, "UserPromptSubmit")
            case.api("prepare", env=env, expected=int(execution == "remote"))
            for label in ("_Verdict:_", "*Verdict:*", "_Verdict_:", "*Verdict*:", "***Verdict:***"):
                guarded_reply(case, env, f"{label} Pending", 0)
                guarded_reply(case, env, f"{label} APPROVE", 1)
            guarded_reply(case, env, "**Verdict:** **Pending**", 0)
            guarded_reply(case, env, "**Verdict:** **APPROVE**", 1)


def test_guard_scans_ordinary_markdown_independently_of_labels():
    draft = ">   -   Routine progress on the selected task."
    program = """
import sys
from maintainer import STATUS_FOOTER, VERDICT_LINE, includes_status_footer, verdict_matches

# Unbounded repetition belongs in a single-pass scan of Markdown markers.
# Label expressions must not reparse an arbitrarily nested prefix.
for label in (STATUS_FOOTER, VERDICT_LINE):
    assert ")*" not in label.pattern and ")+" not in label.pattern, label.pattern
draft = sys.argv[1]
assert not includes_status_footer(draft)
assert verdict_matches(draft, "Pending")
"""
    env = dict(os.environ, PYTHONPATH=str(PRODUCT / "status-card"))
    subprocess.run([sys.executable, "-B", "-c", program, draft], cwd=PRODUCT, env=env, check=True, timeout=8)
    with fixture(test_reply.ReplyTests) as case:
        env = dict(case.env, CODEX_THREAD_ID="guard-format")
        stop_hook(case, env, "UserPromptSubmit")
        case.api("prepare", env=env)
        guarded_reply(case, env, draft, 0)


def test_reuse_for_local_unknown_and_global_effects():
    local = ["criterion-c"]
    global_links = ["criterion-a", "criterion-b", "criterion-c"]
    for finding_links, request_links in (
        (local, local), (None, local), (global_links, local),
        (local, None), (local, global_links),
    ):
        with fixture(test_repair_loop.RepairLoopTests) as case:
            case.handoff("preflight", 0)
            case.pass_all()
            packet = case.ready_packet()
            finding = case.blocker(kind="functional")
            request = {"id": "request-c", "criterion": "c", "input": "shared invalid state",
                       "expected": "invalid state is rejected", "reason": "exercise retained dependency scope"}
            if finding_links is not None:
                finding["dependency_ids"] = finding_links
            if request_links is not None:
                request["dependency_ids"] = request_links
            native = case.review_file(packet, sufficient=("a", "b"), findings=[finding], requests=[request])
            case.handoff("verdict", 1, native)
            checkpoint = case.task.get("review_checkpoint", {})
            assert checkpoint.get("claims", []) == (["a", "b"] if finding_links == request_links == local else [])
            ledger = json.loads((case.evidence / "review-obligations.json").read_text())
            assert ledger["findings"]["defect-c"]["spec"].get("dependency_ids") == finding_links
            assert ledger["requests"]["request-c"]["spec"].get("dependency_ids") == request_links


def test_footer_guidance_distribution():
    for path in ("AGENTS.md", "examples/existing-project/AGENTS.md", "setup/install.py",
                 "workflow/skills/flightcheck/references/task-status.md"):
        wording = read(path)
        assert "Keep routine replies free of the automatic status footer" in wording
        assert "Put the same task link last" not in wording
        assert "Put the returned footer last" not in wording


def test_card_and_verdict_lifecycle():
    with fixture(test_reply.ReplyTests) as case:
        prepared = case.api("prepare")
        case.api("prepare", "--verdict", "APPROVE", "--verdict-candidate", prepared["candidate"])
        operational_link = prepared["footer"]
        assert case.check("Verdict: APPROVE\n\n" + operational_link, "end")["verdict"] == "APPROVE"
        assert case.check("Verdict: REVISE\n\n" + operational_link, "end", 1)["status"] == "blocked"
        assert case.snapshot()["candidate"] == prepared["candidate"]
    with fixture(test_card_recovery.CardRecoveryTests,
                 "test_healthy_connector_starts_new_isolated_flight_without_skill") as case:
        case.test_healthy_connector_starts_new_isolated_flight_without_skill()


def test_explicit_card_recovery():
    for method in ("test_exact_flight", "test_browser_handoff"):
        with fixture(test_card_recovery.CardRecoveryTests, method) as case:
            getattr(case, method)()
    reference = read("workflow/skills/flightcheck/references/task-status.md")
    assert "to open or recover the existing card on demand" in reference


def test_installed_handoff_guidance():
    with fixture(test_installation.InstallationTests) as case:
        case.cli("apply")
        guide = (case.target / ".flightcheck/docs/development-workflow.md").read_text()
        for client in (".agents", ".claude"):
            skill = (case.target / client / "skills/flightcheck/SKILL.md").read_text()
            require_direct_final_recording(skill, guide)
            assert (case.target / client / "skills/flightcheck-card/SKILL.md").is_file()
        status = (case.target / ".flightcheck/docs/status.md").read_text()
        assert "Keep routine replies free of the automatic status footer" in status


def test_receipt_fidelity_and_landing():
    guide = read(GUIDE)
    assert "Only successful current verdict validation permits authorized landing" in guide
    assert "Keep failures and interrupted results" in guide
    with fixture(test_repair_loop.RepairLoopTests) as case:
        case.test_repair_reopens_only_affected_claim()
    with fixture(test_repair_loop.RepairLoopTests) as case:
        case.gates[2]["request"]["command"] = [sys.executable, "-B", "-c",
            "import os, signal; from pathlib import Path; "
            "Path('input-c').read_text() == 'interrupt' and os.kill(os.getpid(), signal.SIGTERM)"]
        case.handoff("preflight", 0)
        (case.checkout / "input-b").write_text("broken")
        (case.checkout / "input-c").write_text("interrupt")
        originals = {}
        for gate, exit_code, status in (("a", 0, "finished"), ("b", 1, "finished"),
                                        ("c", -signal.SIGTERM, "interrupted")):
            result = case.record(gate)
            assert result.returncode == (128 + signal.SIGTERM if exit_code < 0 else exit_code)
            folder = json.loads((case.evidence / f"gate-{gate}.json").read_text())
            path = case.evidence / folder / "run.json"
            original = json.loads(path.read_bytes())
            assert (original["status"], original["exit_code"]) == (status, exit_code)
            originals[path] = path.read_bytes()
        assert not case.handoff("review")["ready_for_review"]
        assert "review_validation" not in case.task
        for gate in ("b", "c"):
            (case.checkout / f"input-{gate}").write_text("repaired")
            assert case.record(gate).returncode == 0
        review = case.ready_packet()
        assert "review_validation" not in case.task
        assert not current_landing_decision(case)
        ruling = case.handoff("verdict", 0, case.review_file(review))
        assert ruling["ready_for_approval"] and case.task["review_validation"]["ready_for_approval"]
        case.probe(case.handoff("review"))
        assert current_landing_decision(case)
        assert all(path.read_bytes() == content for path, content in originals.items())
