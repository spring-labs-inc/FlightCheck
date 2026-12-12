"""Exercise the benchmark controller using synthetic connections and real Git/checks."""

import json
import sys
from pathlib import Path
from uuid import uuid4

from .benchmark_clients import _checkpoint_session, client, synthetic_transport
from .benchmark_plan import freeze
from .benchmark_run import _json, _private_dir, _git, run, status

PATCH = """diff --git a/message.txt b/message.txt
--- a/message.txt
+++ b/message.txt
@@ -1 +1 @@
-before
+after
"""
REPAIR = PATCH.replace("-before\n+after\n", "-after\n+repaired\n")
FAILING = PATCH.replace("@@ -1 +1 @@", "@@ -1 +1,2 @@") + "+unexpected extra line\n"
KNOWN = '"after"'
GIT_IDENTITY = ["-c", "user.name=Synthetic Benchmark", "-c", "user.email=synthetic@example.invalid"]
PRICE_BASIS = {
    "as_of": "2026-12-08", "tier": "Standard short-context API estimate",
    "rates": {
        "Codex": {"url": "https://developers.openai.com/api/docs/models/gpt-6.2-sol",
                  "per_million_usd": {"input": "2", "cache_read": "0.10", "cache_write": "2.50", "output": "10"}},
        "Claude": {"url": "https://platform.claude.com/docs/en/about-claude/pricing",
                   "per_million_usd": {"input": "5", "cache_read": "0.50", "cache_write": "6.25", "output": "25"}},
    },
}


def _assert(condition, reason):
    if not condition:
        raise RuntimeError("Benchmark smoke failed: " + reason)


def _fixture(parent):
    project = parent / "source"
    project.mkdir(mode=0o700)
    _git(project, "init", "--quiet", "--template=")
    base_file = project / "message.txt"
    base_file.write_text("before\n")
    _git(project, "add", "message.txt")
    _git(project, *GIT_IDENTITY, "commit", "--quiet", "-m", "Synthetic input")
    baseline = _git(project, "rev-parse", "HEAD").stdout.decode().strip()
    base_file.write_text("after\n")
    _git(project, "add", "message.txt")
    _git(project, *GIT_IDENTITY, "commit", "--quiet", "-m", "Synthetic correct reference")
    reference = _git(project, "rev-parse", "HEAD").stdout.decode().strip()
    grade = parent / "private-grade.py"
    grade.write_text("from pathlib import Path\nimport sys\n"
                     "sys.exit(Path('message.txt').read_text().strip() != " + KNOWN + ")\n")
    check = [sys.executable, "-B", "-c",
             "from pathlib import Path; assert Path('message.txt').read_text().splitlines()[0] in {'before', 'after'}"]
    return {"id": "smoke-source", "repository": str(project), "checkout": str(project), "revision": baseline,
            "reference": reference, "brief": "Change the example message from before to after.",
            "allowed_paths": ["message.txt"], "checks": [check], "grader": [sys.executable, "-B", str(grade)]}


def _freeze(fixture, source, revision, *, repair_control=False):
    models = {"codex": "GPT 6.2 Sol", "claude": "Opus 5"}
    harnesses = [
        {"id": f"{provider}-{workflow}", "provider": provider, "workflow": workflow,
         "model": model, "effort": "high"}
        for provider, model in models.items() for workflow in ("flightcheck", "ordinary")
    ]
    if repair_control:
        harnesses = [{"id": "codex-flightcheck", "model": models["codex"], "effort": "high"}]
    return freeze({"mode": "synthetic", "profile": "synthetic", "fixtures": [fixture],
                   "harnesses": harnesses, "workflow_revision": revision, "repetitions": 1,
                   "limits": {"attempt_seconds": 120, "campaign_seconds": 600,
                              "max_tool_dispatches": 1, "max_repairs": 1 if repair_control else None},
                   "api_price_basis": PRICE_BASIS}, source, revision)


class Responses:
    def __init__(self, check, *, repair_control=False, interrupt_audit=True, evidence=None,
                 failing_grade=False):
        self.check = check
        self.repair_control = repair_control
        self.interrupt_audit = interrupt_audit
        self.failing_grade = failing_grade
        self.seen = []
        self.evidence = evidence
        self.sessions = (json.loads(evidence.read_text()) if evidence is not None and evidence.is_file()
                         else {"workers": [], "reviewer": []})

    def _observe(self, series, request, session):
        self.sessions[series].append({"harness": request["harness"]["id"], "session": session,
                                      "workspace": str(Path(request["workspace"]).resolve(strict=True)),
                                      "checkpoint": request["checkpoint"]})
        if self.evidence is not None:
            _json(self.evidence, self.sessions)

    def __call__(self, request):
        phase, harness = request["phase"], request["harness"]
        key = (harness["id"], phase)
        self.seen.append(key)
        checkpoint = request["checkpoint"]
        prior_session = _checkpoint_session(checkpoint, provider=harness["provider"])
        session = prior_session or f"offline-{uuid4().hex}"
        usage = ({"inputTokens": 100, "cachedInputTokens": 20, "cacheWriteInputTokens": 0,
                  "outputTokens": 30, "totalTokens": 130}
                 if harness["provider"] == "codex" else
                 {"input_tokens": 80, "cache_read_input_tokens": 20, "cache_creation_input_tokens": 0, "output_tokens": 30})
        opening = json.loads(request["prompt"])
        expected_treatment = harness["workflow"] == "flightcheck" and phase != "audit"
        _assert(("flightcheck_instructions" in opening) == expected_treatment
                and request["workflow"] == ("flightcheck" if expected_treatment else "ordinary"),
                "effective treatment must match the selected workflow and role")
        _assert(phase != "reviewer" or expected_treatment,
                "ordinary work must skip the FlightCheck reviewer")
        metadata = {"usage": usage, "session": session}
        if phase == "worker":
            if self.evidence is not None:
                self._observe("workers", request, session)
            patch = PATCH
            if self.failing_grade and harness["id"] == "codex-ordinary":
                patch = FAILING
            elif self.repair_control and self.seen.count(key) > 1:
                patch = REPAIR
            return {"patch": patch, **metadata}
        if phase == "audit":
            if self.interrupt_audit and harness["id"] == "claude-ordinary" and checkpoint is None:
                return {"quota": {"reason": "synthetic account reset"}, **metadata}
            return {"findings": [], **metadata}
        if self.repair_control:
            return {"verdict": "REVISE", "findings": ["Synthetic reviewer requires one more change"], **metadata}
        if harness["id"] == "codex-flightcheck":
            turns = self.sessions["reviewer"]
            if not turns:
                _assert(checkpoint is None, "the opening reviewer turn must start a fresh session")
                self._observe("reviewer", request, session)
                return {"tools": [{"argv": self.check}, {"argv": self.check}], **metadata}
            _assert(len(turns) == 1 and prior_session == turns[0]["session"],
                    "reviewer continuation does not match the prior session")
            _assert([row["status"] for row in opening["tool_results"]] == ["ran", "denied"],
                    "tool outcomes reach the same reviewer session")
            self._observe("reviewer", request, session)
        return {"verdict": "APPROVE", "findings": [], **metadata}


def _clients(responses):
    return {provider: client(provider, transport=synthetic_transport(provider, responses))
            for provider in ("codex", "claude")}


def _attempts(state):
    return {attempt["harness"]: attempt for attempt in state["attempts"]}


def _dispatched(state):
    return sum(event["event"] == "reserved" for event in state["events"])


def _verify_sessions(responses, attempts):
    worker_turns = responses.sessions["workers"]
    workers = {turn["harness"]: turn for turn in worker_turns}
    _assert(len(worker_turns) == len(workers) == 4 and workers.keys() == attempts.keys()
            and all(turn["checkpoint"] is None for turn in worker_turns)
            and len({turn["session"] for turn in worker_turns}) == 4
            and len({turn["workspace"] for turn in worker_turns}) == 4,
            "all four worker openings must start fresh sessions in distinct checkouts")
    for harness, turn in workers.items():
        receipt = next(entry for entry in attempts[harness]["provider_receipts"] if entry["phase"] == "worker")
        path = Path(receipt["receipt"])
        checkout = Path(turn["workspace"])
        git_root = Path(_git(checkout, "rev-parse", "--show-toplevel").stdout.decode().strip()).resolve()
        _assert(checkout == git_root == path.parent / "checkout"
                and json.loads(path.read_text())["session"] == turn["session"],
                "the worker request must match the actual checkout and returned session")

    turns = responses.sessions["reviewer"]
    receipts = [json.loads(Path(entry["receipt"]).read_text())
                for entry in attempts["codex-flightcheck"]["provider_receipts"] if entry["phase"] == "reviewer"]
    _assert(len(turns) == len(receipts) == 2, "the tool reviewer must have exactly two observed turns")
    initial, continued = turns
    prior = receipts[0]["session"]
    _assert(initial["checkpoint"] is None and prior == receipts[0]["continuation"]
            and prior == receipts[1]["session"] == initial["session"] == continued["session"]
            and prior == continued["checkpoint"]["continuation"]
            and initial["workspace"] == continued["workspace"] == workers["codex-flightcheck"]["workspace"],
            "the tool reviewer must continue the actual returned session in its original checkout")


def smoke(run_dir, source, *, runner_revision):
    directory = _private_dir(Path(run_dir))
    if (directory / "plan.json").exists() or (directory / "fixture").exists():
        raise ValueError("Use a new private directory for a provider-free smoke")
    fixture_dir = directory / "fixture"
    fixture_dir.mkdir(mode=0o700)
    fixture = _fixture(fixture_dir)
    plan = _freeze(fixture, source, runner_revision)
    _json(directory / "plan.json", plan)

    # Before any attempt timer starts, missing adapters and grader files independently fail closed.
    response = Responses(fixture["checks"][0], evidence=directory / "smoke-sessions.json", failing_grade=True)
    clients = _clients(response)
    no_adapter = run(plan, directory / "missing-adapter-control", source, {"codex": clients["codex"]},
                     plan["sha256"], mode="synthetic")
    _assert(no_adapter["status"] == "blocked" and not no_adapter["attempts"] and not response.seen,
            "missing adapter must be rejected by preflight")
    absent = dict(fixture, grader=[sys.executable, str(fixture_dir / "absent.py")])
    absent_plan = _freeze(absent, source, runner_revision)
    no_grader = run(absent_plan, directory / "missing-grader-control", source, clients, absent_plan["sha256"],
                    mode="synthetic")
    _assert(no_grader["status"] == "blocked" and not no_grader["attempts"] and not response.seen,
            "missing grader must be rejected by preflight")
    repair_plan = _freeze(fixture, source, runner_revision, repair_control=True)
    repair = run(repair_plan, directory / "repair-limit-control", source,
                 _clients(Responses(fixture["checks"][0], repair_control=True)), repair_plan["sha256"], mode="synthetic")
    repairs = repair["attempts"]
    _assert(len(repairs) == 1 and repairs[0]["status"] == "incomplete"
            and repairs[0]["review_history"] == ["REVISE", "REVISE"]
            and repairs[0]["candidate_iterations"] == 2 and repairs[0]["independent_grade"] is None
            and repairs[0]["post_flight_review"]["status"] == "Reviewed",
            "two REVISE verdicts must remain incomplete without grading after the repair cap")
    _json(directory / "smoke-preflight.json", {"no_adapter": True, "no_grader": True, "repair_limit": True})
    return _finish(plan, directory, source, clients, response)


def resume(run_dir, source, *, runner_revision):
    directory = _private_dir(Path(run_dir))
    plan = json.loads((directory / "plan.json").read_text())
    if plan.get("mode") != "synthetic" or plan.get("profile") != "synthetic" or plan.get("runner_revision") != runner_revision:
        raise ValueError("Saved smoke does not match the current benchmark runner")
    if json.loads((directory / "smoke-preflight.json").read_text()) != {"no_adapter": True, "no_grader": True, "repair_limit": True}:
        raise ValueError("Saved smoke has no validated preflight controls")
    response = Responses(plan["fixtures"][0]["checks"][0], evidence=directory / "smoke-sessions.json", failing_grade=True)
    return _finish(plan, directory, source, _clients(response), response)


def _finish(plan, directory, source, clients, response):
    first = status(plan, directory)
    if first.get("smoke", {}).get("status") == "passed":
        return first
    checkpoint_path = directory / "smoke-interruption.json"
    if first["status"] == "finished" and checkpoint_path.is_file():
        first = json.loads(checkpoint_path.read_text())
    elif first["status"] != "paused":
        first = run(plan, directory, source, clients, plan["sha256"], mode="synthetic")
    if first["status"] != "paused":
        reasons = [row.get("reason") for row in first["attempts"]]
        raise RuntimeError(f"Benchmark smoke failed: quota checkpoint was not reached: {first['status']} {reasons}")
    interrupted = _attempts(first)["claude-ordinary"]
    _assert(interrupted["status"] == "interrupted" and interrupted["candidate_iterations"] == 1
            and interrupted["reached_endpoint"] and interrupted["phase"] == "audit"
            and interrupted["post_flight_review"]["status"] != "Reviewed",
            "quota checkpoint must retain the graded candidate and unfinished independent audit")
    reserved = _attempts(first)["codex-flightcheck"]["tool_receipts"]
    _assert(len(reserved) == 1 and reserved[0]["exit_code"] == 0 and Path(reserved[0]["receipt"]).is_file()
            and any(event.get("results") == ["ran", "denied"] for event in first["events"]),
            "only the authorized queued tool may reach the actual native executor")
    _json(checkpoint_path, first)
    before_reopen = status(plan, directory)
    held = run(plan, directory, source, clients, plan["sha256"], mode="synthetic")
    _assert(held["status"] == before_reopen["status"] and _dispatched(held) == _dispatched(before_reopen),
            "reopening a quota checkpoint must not dispatch")
    finished = run(plan, directory, source, clients, plan["sha256"], mode="synthetic", resume=True)
    attempts = _attempts(finished)
    _assert(finished["status"] == "finished" and len(attempts) == 4
            and all(row["status"] == "completed" for row in attempts.values())
            and {arm: row["independent_grade"] for arm, row in attempts.items()}
            == {"codex-flightcheck": "Pass", "codex-ordinary": "Fail",
                "claude-flightcheck": "Pass", "claude-ordinary": "Pass"}
            and attempts["codex-ordinary"]["reached_endpoint"] is False,
            "all four harnesses must complete, including the controlled failing grade")
    _verify_sessions(response, attempts)
    expected_roles = {arm["id"]: arm["roles"] for arm in plan["harnesses"]}
    for arm, attempt in attempts.items():
        observed = {}
        for receipt in attempt["provider_receipts"]:
            observed.setdefault(receipt["phase"], set()).add(receipt["provider"])
        _assert(observed == {phase: {identity["provider"]} for phase, identity in expected_roles[arm].items()
                            if identity is not None}, "provider receipts must match all and only scheduled roles")
        _assert(observed["audit"] == {"codex"} and observed.get("reviewer", {"codex"}) == {"codex"},
                "every workflow reviewer and post-flight audit must use Codex")
    _assert(all(attempts[f"{provider}-flightcheck"]["review_history"] == ["APPROVE"]
                and attempts[f"{provider}-ordinary"]["review_history"] == []
                and attempts[f"{provider}-ordinary"]["final_verdict"] is None
                for provider in ("codex", "claude")),
            "only the selected FlightCheck arms may receive workflow reviewer verdicts")
    resumed = attempts["claude-ordinary"]
    _assert(resumed["attempt_started_at"] == interrupted["attempt_started_at"]
            and resumed["candidate_iterations"] == 1
            and sum(event["attempt"] == resumed["id"] and event["event"] == "candidate-submitted"
                    for event in finished["events"]) == 1,
            "resume must reuse the original candidate, slot and start time")
    _assert(len({row["starting_candidate"] for row in attempts.values()}) == 1
            and len({row["grading_receipt"] for row in attempts.values()}) == 4
            and all(Path(attempt["grading_receipt"]).is_file()
                    and attempt["post_flight_review"]["status"] == "Reviewed" for attempt in attempts.values()),
            "the common input, distinct native grading receipts and independent audit must survive")
    _assert(finished["calibration"]["reused"] and len(finished["calibration"]["checks"]) == 2
            and all(row["passed"] for row in finished["calibration"]["checks"]),
            "graded baseline/reference observations must be captured and reused on resume")
    _assert(_dispatched(run(plan, directory, source, clients, plan["sha256"], mode="synthetic")) == _dispatched(finished)
            and status(plan, directory)["status"] == "finished", "finished attempts must never replay")
    finished["smoke"] = {"status": "passed", "provider_calls": 0, "completed_harnesses": len(attempts),
                         "native_checks": sum(len(row["checks"]) for row in attempts.values()),
                         "independent_grades": sum(row["independent_grade"] in ("Pass", "Fail") for row in attempts.values()),
                         "failing_grades": sum(row["independent_grade"] == "Fail" for row in attempts.values()),
                         "independent_audits": sum(row["post_flight_review"]["status"] == "Reviewed" for row in attempts.values()),
                         "controls": ["missing adapter blocks before clock", "missing grader blocks before clock",
                                      "queued reviewer tool denied at dispatch", "quota checkpoint requires explicit resume and reuses the original slot",
                                      "frozen Codex review and audit routing across both worker providers",
                                      "four fresh worker sessions in distinct checkouts",
                                      "reviewer tool follow-up reuses the actual returned session",
                                      "common frozen source and real Git/check/grading receipts", "finished attempts cannot replay",
                                      "a failing independent grade still completes a runner attempt",
                                      "two REVISE verdicts retained incomplete at repair limit without independent grade",
                                      "real calibration rejects the source and accepts the known-correct reference",
                                      "FlightCheck reviewer only where selected; independent audits are neutral"]}
    finished["provider_calls"] = 0
    _json(directory / "state.json", finished)
    return finished
