"""Benchmark command line. The companion skill uses the same plan command."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager, nullcontext
from pathlib import Path

from . import benchmark_plan as plans
from .source import encoded, extract_source, installer
from .transaction import atomic, no_links


@contextmanager
def source_runtime():
    source = Path(__file__).resolve().parents[2]
    if (source / "setup/install.py").is_file() and (source / "docs/benchmark-pins.json").is_file():
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source, text=True, timeout=10).strip()
        dirty = subprocess.check_output(["git", "status", "--porcelain"], cwd=source, text=True, timeout=10)
        if dirty:
            inputs = [*sorted(Path(__file__).parent.glob("benchmark_*.py")),
                      source / "workflow/scripts/capture_check.py"]
            manifest = {str(path.relative_to(source)): hashlib.sha256(path.read_bytes()).hexdigest() for path in inputs}
            runner = plans.digest({"base": revision, "inputs": manifest})
        else:
            runner = revision
        yield source, runner, revision
    else:
        with installer() as (_, runtime, manifest, _):
            yield runtime, manifest["source_revision"], manifest["source_revision"]


def read_json(path):
    return json.loads(no_links(path.expanduser().absolute()).read_bytes())


def private_run(path, source, *, create=False):
    path = no_links(path.expanduser().absolute())
    if source == path or source in path.parents:
        raise ValueError("Use private benchmark storage outside the FlightCheck source")
    if create:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    stat_result = path.stat()
    if not stat.S_ISDIR(stat_result.st_mode) or stat_result.st_uid != os.getuid() or stat_result.st_mode & 0o077:
        raise ValueError("Run directory must be private to the current user")
    return path


def put_plan(run, plan):
    path = no_links(run / "plan.json")
    lock = os.open(run / "plan.lock", os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lock, "w") as stream:
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        if path.exists() and read_json(path) != plan:
            raise ValueError("Run directory already contains a different frozen plan")
        if not path.exists():
            atomic(path, encoded(plan))


def qualification_matches(measured, qualified):
    for key in ("runner_revision", "workflow_revision"):
        if measured[key] != qualified[key]:
            raise ValueError(f"Live qualification no longer matches {key}")
    settings = {row["id"]: row for row in qualified["harnesses"]}
    if any(row != settings.get(row["id"]) for row in measured["harnesses"]):
        raise ValueError("Live qualification no longer matches the frozen worker, reviewer, or audit settings")


def _qualification_schedule(plan):
    if (plan["profile"] != "qualification" or plan["mode"] != "live"
            or plan["repetitions"] != 1
            or len(plan["fixtures"]) != 1):
        raise ValueError("Live qualification is limited to one four-arm source block")
    fixture = plan["fixtures"][0]
    fixture_id = plans.identifier(fixture["id"], "qualification fixture ID")
    harnesses = plans.harnesses_for({"harnesses": plan["harnesses"]},
                                    include_roles=any("roles" in row for row in plan["harnesses"]))
    schedule = [
        {"id": f"{fixture_id}-r1-{arm}", "fixture": fixture_id, "harness": arm, "repetition": 1}
        for arm in plans.HARNESS
    ]
    if (harnesses != plan["harnesses"] or [row["id"] for row in harnesses] != list(plans.HARNESS)
            or plan["schedule"] != schedule):
        raise ValueError("Qualification must contain the exact four scheduled harnesses and source pin")
    return schedule


def _receipt(path, parent, checksum):
    path = Path(path)
    if not path.is_absolute() or parent not in path.parents or ".." in path.parts:
        raise ValueError("Qualification evidence is outside its recorded run or slot")
    path = no_links(path)
    if not path.is_file():
        raise ValueError("Missing original qualification evidence")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != checksum:
        raise ValueError("Qualification evidence digest does not match the original")
    return data


def _native_receipt(record, parent, checkout, argv, scope, candidate, exit_code):
    from .benchmark_run import NATIVE_DEADLINE

    location = Path(record["receipt"])
    if (record["status"] != "finished" or record["exit_code"] != exit_code
            or location.name != "run.json"):
        raise ValueError("Qualification requires a finished native receipt with the expected result")
    packet = json.loads(_receipt(location, parent, record["receipt_sha256"]))
    command = packet["command"]
    if (packet["status"] != "finished" or packet["exit_code"] != exit_code
            or packet["candidate"] != candidate or packet["cwd"] != str(checkout)
            or packet["coverage"]["requested"] != scope
            or command[1:4] != ["-B", "-c", NATIVE_DEADLINE] or command[5:] != argv
            or packet["output"]["status"] != "complete" or packet["output"]["path"] != "output.log"):
        raise ValueError("Original native receipt does not match the qualified phase and candidate")
    _receipt(location.with_name("output.log"), parent, packet["output"]["sha256"])


def _qualification_calibration(plan, state, location):
    calibration = state["calibration"]
    fixture = plan["fixtures"][0]
    key = plans.digest({"fixtures": plan["fixtures"], "inputs": state["admitted_readiness"]["inputs"]})
    checks = calibration["checks"]
    if (calibration["ready"] is not True or calibration["key"] != key
            or [item["sample"] for item in checks] != ["baseline", "reference"]
            or set(calibration["receipts"]) != {item["receipt"] for item in checks}):
        raise ValueError("Qualification requires matching baseline and reference calibration")
    for record, expected in zip(checks, (1, 0)):
        loc = Path(record["receipt"])
        parent = location / "calibration"
        relative = loc.relative_to(parent)
        if (record["passed"] is not True or record["fixture"] != fixture["id"]
                or len(relative.parts) < 5 or relative.parts[1:3] != (fixture["id"], record["sample"])):
            raise ValueError("Calibration receipt does not match the qualified fixture")
        candidate = json.loads(_receipt(loc, parent, calibration["receipts"][str(loc)]))["candidate"]
        _native_receipt({**record, "receipt_sha256": calibration["receipts"][str(loc)]},
                        parent, parent.joinpath(*relative.parts[:3], "checkout"),
                        fixture["grader"], "grade " + record["sample"], candidate, expected)


def _qualification_admission(plan, state, schedule):
    from .benchmark_quota import _requirements, assess, dispatch_deadline, finite

    start = state["campaign_started_at"]
    stop = start + plan["limits"]["campaign_seconds"]
    for index, attempt in enumerate(state["attempts"]):
        remaining = schedule[index:]
        slots = [row["id"] for row in remaining]
        used = attempt["first_dispatch_admission"]
        entry = next((row for row in state["quota_admissions"]
                      if row["slots"] == slots and row["at"] == used["at"] and row["quota"]["ready"] is True), None)
        if entry is None:
            raise ValueError("Qualification slot has no verified matched-block admission")
        quota = entry["quota"]
        at, checked, started = entry["at"], used["checked_at"], attempt["attempt_started_at"]
        if (not all(finite(value) for value in (at, start, checked, started))
                or quota["observed_at"] != at or not start <= at <= started <= checked):
            raise ValueError("Admission is not bound to the qualified slot dispatch")
        requirements = _requirements(plan, remaining)
        if set(quota["providers"]) != set(requirements):
            raise ValueError("Quota admission does not cover the remaining matched block")
        for provider, reservation in quota["providers"].items():
            if reservation["required_points"] != requirements[provider]["required_points"]:
                raise ValueError("Quota reservation does not cover the remaining harnesses for the provider")
        reason = assess(quota["providers"], checked)
        if reason:
            raise ValueError(reason)
        latest = dispatch_deadline(quota, stop)
        if used["start_by"] != latest or checked >= latest:
            raise ValueError("Qualified slot started after its matched-block admission expired")


def _qualification_turns(attempt, harness, directory, workflow_sha256, sessions):
    from .benchmark_clients import NATIVE_PROVIDER, model_id, verify_claude_reply

    receipts = attempt["provider_receipts"]
    if not receipts or len(receipts) != attempt["provider_requests"]:
        raise ValueError("Qualification needs each original provider turn")
    finals = {}
    for serial, entry in enumerate(receipts, 1):
        phase = entry["phase"]
        settings = plans.role_harness(harness, phase) if phase in plans.ROLE_NAMES else None
        if settings is None:
            raise ValueError("Qualification received a turn for an unassigned role")
        provider = settings["provider"]
        model = model_id(provider, settings)
        effort = settings["effort"]
        activation = {"codex": "codex-subagent-message", "claude": "claude-native-prompt-flag"}[provider]
        path = directory / f"provider-{serial:04d}.json"
        if entry["serial"] != serial or entry["receipt"] != str(path):
            raise ValueError("Qualification provider turn order or ownership differs from the slot")
        response = json.loads(_receipt(path, directory, entry["sha256"]))
        effective = response["effective"]
        workflow = settings["workflow"]
        treatment = {"mode": workflow, "activation": activation,
                     "sha256": workflow_sha256 if workflow == "flightcheck" else None}
        session = response["session"]
        if "roles" in harness and (effective.get("provider") != NATIVE_PROVIDER[provider]
                or any(entry.get(key) != expected for key, expected in
                       {"provider": provider, "model": model, "effort": effort}.items())):
            raise ValueError("Original provider turn does not match the frozen role identity")
        if (effective["model"] != model or effective["effort"] != effort
                or effective["workflow"] != workflow or effective["treatment"] != treatment
                or not isinstance(session, str) or not session):
            raise ValueError("Original provider turn did not prove the frozen native role and treatment")
        agent = {"kind": "codex-supervisor-subagent" if provider == "codex" else "claude-native-agent",
                 "role": phase, "name": session if provider == "codex" else f"flightcheck-benchmark-{phase}"}
        observed_agent = effective.get("native_agent")
        if not isinstance(observed_agent, dict) or any(observed_agent.get(key) != value for key, value in agent.items()):
            raise ValueError("Qualification requires the provider-native agent for this exact role")
        if provider == "codex":
            from .benchmark_clients import _json, _result
            from .benchmark_codex_agents import replayed_quota, verify_receipt

            original = verify_receipt(directory.parent / "codex-agents", observed_agent, session,
                                      model, effort, phase, treatment["sha256"],
                                      directory / "checkout")
            if original.get("quota") is not None:
                output = {"quota": replayed_quota(original), "continuation": session}
            else:
                output = _result(phase, _json(original["result"]))
                if "tools" in output:
                    output["continuation"] = session
            if output != {key: value for key, value in response.items() if key not in {"effective", "session", "usage"}}:
                raise ValueError("Recorded Codex role output differs from the original native subagent reply")
        else:
            verify_claude_reply(phase, response)
        owner = (attempt["id"], phase)
        if sessions.setdefault((provider, session), owner) != owner:
            raise ValueError("A provider session was reused across qualification slots or roles")
        if response.get("quota") is None and response.get("tools") is None:
            finals[phase] = (entry, response)
    if (receipts[0]["phase"] != "worker" or receipts[0]["candidate"] != attempt["starting_candidate"]
            or receipts[-1]["phase"] != "audit" or "worker" not in finals
            or not isinstance(finals["worker"][1]["patch"], str) or not finals["worker"][1]["patch"]):
        raise ValueError("Qualification needs the worker submission and final independent audit turn")
    entry, audit = finals["audit"]
    findings = audit["findings"]
    if (entry["serial"] != len(receipts) or entry["candidate"] != attempt["final_candidate"]
            or not isinstance(findings, list)
            or any(not isinstance(item, str) for item in findings)
            or findings != attempt["post_flight_review"]["findings"]):
        raise ValueError("Independent audit receipt does not match the qualified final candidate")
    if harness["workflow"] == "flightcheck":
        entry, reviewer = finals["reviewer"]
        if entry["candidate"] != attempt["final_candidate"] or reviewer["verdict"] != "APPROVE":
            raise ValueError("FlightCheck requires workflow approval of the qualified final candidate")


def _qualification_settings(harness):
    from .benchmark_clients import model_id

    roles = {}
    for phase in plans.ROLE_NAMES if "roles" in harness else ("worker",):
        settings = plans.role_harness(harness, phase)
        if settings is not None:
            roles[phase] = {"ready": True, "connection": "native",
                            "model": model_id(settings["provider"], settings),
                            "effort": settings["effort"], "workflow": settings["workflow"]}
    return {**roles["worker"], **({"roles": roles} if "roles" in harness else {})}


def _qualification_attempt(attempt, slot, fixture, harness, location, readiness, sessions):
    candidate = attempt.get("final_candidate")
    expected_settings = _qualification_settings(harness)
    flightcheck = harness["workflow"] == "flightcheck"
    grade = attempt["independent_grade"]
    if (any(attempt.get(key) != value for key, value in slot.items())
            or attempt["status"] != "completed" or grade not in ("Pass", "Fail")
            or attempt["reached_endpoint"] is not (grade == "Pass")
            or attempt["phase"] != "audit" or attempt.get("inflight") is not None
            or attempt.get("checkpoint") is not None or attempt.get("reason") is not None
            or attempt.get("stopped_operation") is not None or attempt["revision"] != fixture["revision"]
            or not isinstance(candidate, str) or not re.fullmatch(r"[a-f0-9]{64}", candidate)
            or not re.fullmatch(r"[a-f0-9]{64}", attempt["starting_candidate"])
            or readiness["harnesses"][harness["id"]] != expected_settings
            or attempt["prior_effective"] != expected_settings or attempt.get("roles") != harness.get("roles")
            or attempt["provider"] != harness["provider"].capitalize() or attempt["model"] != harness["model"]
            or attempt["effort"] != harness["effort"] or attempt["workflow"] != ("FlightCheck" if flightcheck else "Ordinary")
            or attempt["post_flight_review"]["status"] != "Reviewed"
            or attempt["post_flight_review"].get("unavailable_reason") is not None):
        raise ValueError("All four exact qualification slots must complete their native checks, grade and audit")
    if (flightcheck and (attempt["final_verdict"] != "APPROVE" or attempt["review_history"][-1:] != ["APPROVE"])
            or not flightcheck and (attempt["final_verdict"] is not None or attempt["review_history"])):
        raise ValueError("Qualification evidence does not match the workflow of the slot")
    directory = location / slot["id"]
    _qualification_turns(attempt, harness, directory, readiness["inputs"]["flightcheck_workflow_sha256"], sessions)
    checks = attempt["checks"]
    if len(checks) != len(fixture["checks"]) or len({row["receipt"] for row in checks}) != len(checks):
        raise ValueError("Qualification is missing distinct required native checks")
    for index, (record, command) in enumerate(zip(checks, fixture["checks"]), 1):
        _native_receipt(record, directory / "native-checks", directory / "checkout",
                        command, f"required native check {index}", candidate, 0)
    record = attempt["grading_record"]
    if record["receipt"] != attempt["grading_receipt"]:
        raise ValueError("Qualification grade receipt differs from the recorded grade")
    _native_receipt(record, directory / "private-grader", directory / "checkout",
                    fixture["grader"], "common private grading fixture", candidate, 0 if grade == "Pass" else 1)


def _verify_completed_qualification(approved, state, location):
    schedule = _qualification_schedule(approved)
    attempts = state["attempts"]
    readiness = state["admitted_readiness"]
    if (state["schema"] != 1 or state["mode"] != "live" or state["status"] != "finished"
            or state["plan_sha256"] != approved["sha256"] or len(attempts) != len(schedule)
            or readiness["ready"] is not True
            or not re.fullmatch(r"[a-f0-9]{64}", readiness["inputs"]["flightcheck_workflow_sha256"])):
        raise ValueError("The recorded live block has not qualified all four arms")
    _qualification_admission(approved, state, schedule)
    _qualification_calibration(approved, state, location)
    sessions = {}
    for slot, attempt, harness in zip(schedule, attempts, approved["harnesses"]):
        _qualification_attempt(attempt, slot, approved["fixtures"][0], harness, location, readiness, sessions)
    if len({row["starting_candidate"] for row in attempts}) != 1:
        raise ValueError("The four qualified slots must share the same starting candidate")


def live_gate(plan, qualification, source):
    if plan["profile"] == "qualification":
        _qualification_schedule(plan)
        return
    if qualification is None:
        raise ValueError("Supply a separately approved and completed four-arm live qualification run")
    try:
        location = private_run(qualification, source)
        approved = plans.verified_plan(read_json(location / "plan.json"))
        _verify_completed_qualification(approved, read_json(location / "state.json"), location)
        qualification_matches(plan, approved)
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, OverflowError) as error:
        raise ValueError(f"The recorded live block has not qualified all four arms. {error}") from None


def source_term(plan, source, chosen):
    path = chosen.expanduser().resolve(strict=True) if chosen is not None else source
    actual = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=path, text=True, timeout=10).strip()
    if actual != plan["workflow_revision"]:
        raise ValueError("Use the exact frozen FlightCheck workflow revision for execution")
    if subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=normal"], cwd=path, text=True, timeout=10).strip():
        raise ValueError("Use a clean checkout of the frozen FlightCheck workflow")
    return path


def derivative_output(path, run, source):
    destination = path.expanduser().resolve()
    if destination == run or destination in run.parents or run in destination.parents:
        raise ValueError("Use a separate output directory for archived-run evidence")
    return private_run(path, source, create=True)


def live_report(plan, state, run, workflow):
    from .benchmark_report import SCORING_RULE, write_report

    if state["status"] not in ("finished", "stopped"):
        return write_report(plan, state, run)
    lock = os.open(run / ".post-close-report.lock", os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lock, "w") as lease:
        fcntl.flock(lease, fcntl.LOCK_EX)
        html_path, json_path = (no_links(run / ("benchmark-report." + ext)) for ext in ("html", "json"))
        if html_path.is_file() and json_path.is_file():
            original = json_path.read_bytes()
            report = json.loads(original)
            if (report["status"] == state["status"] and report["plan_sha256"] == plan["sha256"]
                    and report.get("scoring_rule") == SCORING_RULE
                    and hashlib.sha256(original).hexdigest().encode() in html_path.read_bytes()):
                return {"report": str(html_path), "json": str(json_path)}
        from .benchmark_submission_evidence import collect_submission_evidence

        evidence = Path(tempfile.mkdtemp(prefix=run.name + "-post-close-", dir=run.parent))
        comparisons = collect_submission_evidence(plan, state, run, evidence, workflow)
        return write_report(plan, state, run, submission_evidence=comparisons)


def execute(args, source, revision, workflow_revision):
    from . import benchmark_clients, benchmark_report, benchmark_run, benchmark_smoke

    if args.command == "models":
        return benchmark_clients.catalog(args.provider, args.executable)
    run = private_run(args.run_dir, source, create=args.command in ("plan", "smoke"))
    if args.command == "plan":
        selections = read_json(args.selections) if args.selections else {}
        if not isinstance(selections, dict):
            raise ValueError("Benchmark selections must be a JSON object")
        if selections.get("mode") == "synthetic" or selections.get("profile") == "synthetic":
            raise ValueError("Use the smoke command for synthetic benchmark runs")
        plan = plans.freeze({"workflow_revision": workflow_revision, **selections}, source, revision)
        put_plan(run, plan)
        return plan
    if args.command == "smoke":
        state = benchmark_smoke.smoke(run, source, runner_revision=revision)
        plan = plans.verified_plan(read_json(run / "plan.json"))
        return {"plan_sha256": plan["sha256"], "state": state, **benchmark_report.write_report(plan, state, run)}
    if args.command == "report":
        return archived_report(args, source, run)
    plan = plans.verified_plan(read_json(run / "plan.json"))
    if args.command == "verify-fixture":
        from .benchmark_fixture_proof import verify_fixture

        output = derivative_output(args.output_dir, run, source)
        return verify_fixture(plan, args.fixture, args.partial_patch, output, source)
    if args.command in ("agent-status", "agent-claim", "agent-reply", "agent-reconcile"):
        from . import benchmark_codex_agents

        if (plan["mode"] != "live" or plan["runner_revision"] != revision
                or "codex" not in plans.providers_for(plan)):
            raise ValueError("Use the current frozen live plan with a Codex role for agent dispatch")
        agent_dir = run / "codex-agents"
        if args.command == "agent-status":
            return benchmark_codex_agents.pending(agent_dir)
        if args.command == "agent-claim":
            return benchmark_codex_agents.claim(agent_dir, args.request_id)
        reply = read_json(args.reply)
        if args.command == "agent-reconcile":
            return benchmark_codex_agents.reconcile(agent_dir, reply)
        return benchmark_codex_agents.submit(agent_dir, reply)
    if args.command in ("run", "resume") and plan["mode"] == "live":
        if plan["runner_revision"] != revision:
            raise ValueError("Use the exact runner revision in the approved plan")
        if not args.approve or args.approve != plan["sha256"]:
            raise ValueError("Supply the digest of the separately approved benchmark plan")
        live_gate(plan, args.qualification, source)
        workflow = source_term(plan, source, args.workflow_source)
        clients = {name: benchmark_clients.client(name, agent_dir=run / "codex-agents" if name == "codex" else None)
                   for name in plans.providers_for(plan)}
        result = {}

        def publish(current_state):
            result.update(live_report(plan, current_state, run, workflow))

        state = benchmark_run.run(plan, run, workflow, clients, args.approve, mode="live",
                                  resume=args.command == "resume", publish=publish)
        result["state"] = state
        if state["status"] == "paused":
            result["quota_pause"] = state["pause"]
        return result
    if args.command == "run":
        raise ValueError("Start a provider-free run with the smoke command")
    if args.command == "resume":
        state = benchmark_smoke.resume(run, source, runner_revision=revision)
        return {"state": state, **benchmark_report.write_report(plan, state, run)}
    return benchmark_run.status(plan, run)



@contextmanager
def _archived_workflow(plan, source, chosen):
    if chosen is not None:
        yield source_term(plan, source, chosen)
        return
    from .benchmark_run import _environment

    # Materialize the pinned recorder together with its imported helpers.
    # A missing local pin leaves replay unavailable without a provider call.
    revision = plan["workflow_revision"]
    with tempfile.TemporaryDirectory(prefix="flightcheck-benchmark-recorder-") as folder:
        frozen = Path(folder)
        if re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", revision):
            env = dict(_environment(), GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1")
            archive = subprocess.run(
                ["git", "--no-optional-locks", "-C", str(source), "archive", "--format=tar",
                 revision, "--", "workflow/scripts"],
                capture_output=True, env=env, timeout=15,
            )
            if archive.returncode == 0:
                extract_source(archive.stdout, frozen)
        yield frozen


def archived_report(args, source, run):
    from . import benchmark_report, benchmark_run
    from .benchmark_report_archive import write_derivative, write_historical_report

    output = derivative_output(args.output_dir or run.with_name(run.name + "-report-v3"), run, source)
    included = getattr(args, "include_report", ()) or ()
    primary = derivative_output(output / "primary", run, source) if included else output
    historical = getattr(args, "historical_results", None)
    if args.workflow_source is not None and not args.grade_submissions:
        raise ValueError("Report --workflow-source requires --grade-submissions")
    if historical is not None:
        if args.annotations or args.grade_submissions:
            raise ValueError("Historical result exports cannot be regraded or annotated by this command")
        result = write_historical_report(run, historical, primary)
    else:
        plan = plans.verified_plan(read_json(run / "plan.json"))
        state_path = no_links(run / "state.json")
        snapshot = state_path.read_bytes() if state_path.is_file() else None
        state = benchmark_run.status(plan, run)
        if snapshot != (state_path.read_bytes() if state_path.is_file() else None):
            raise ValueError("Benchmark state changed while preparing the report. Retry with the current state.")
        state_digest = hashlib.sha256(snapshot).hexdigest() if snapshot is not None else None
        workflow = (_archived_workflow(plan, source, args.workflow_source)
                    if args.grade_submissions else nullcontext(source))
        with workflow as replay_source:
            result = write_derivative(plan, state, run, primary, replay_source, state_digest=state_digest,
                                      annotations=args.annotations, regrade=args.grade_submissions)
    if included:
        return benchmark_report.write_report_collection([Path(result["json"]), *included], output)
    return result

def main(argv):
    parser = argparse.ArgumentParser(prog="flightcheck benchmark", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan", help="Freeze and show an unapproved benchmark plan")
    plan.add_argument("--selections", type=Path)
    models = commands.add_parser("models", help="Show model names and effort offered by a client when available")
    models.add_argument("provider", choices=tuple(plans.DEFAULT_MODELS))
    models.add_argument("--executable")
    fixture = commands.add_parser("verify-fixture", help="Calibrate a fixture and known partial patch offline")
    fixture.add_argument("--run-dir", type=Path, required=True)
    fixture.add_argument("--output-dir", type=Path, required=True)
    fixture.add_argument("--fixture", required=True)
    fixture.add_argument("--partial-patch", type=Path, required=True)
    for name in ("smoke", "run", "resume", "status", "report", "agent-status", "agent-claim", "agent-reply", "agent-reconcile"):
        subparser = commands.add_parser(name)
        subparser.add_argument("--run-dir", type=Path, required=True)
        if name == "report":
            subparser.add_argument("--output-dir", type=Path, help="Separate private derivative output directory")
            subparser.add_argument("--annotations", type=Path, help="Candidate-bound private findings and diagnostic evidence")
            subparser.add_argument("--grade-submissions", action="store_true", help="Replay retained patches and grade after closure")
            subparser.add_argument("--workflow-source", type=Path, help="Clean checkout of the frozen workflow revision")
            subparser.add_argument("--historical-results", type=Path, help="Paired source results accompanying a retained archive")
            subparser.add_argument("--include-report", action="append", type=Path,
                                   help="Another versioned benchmark JSON to display in the run selector")
        if name == "agent-claim":
            subparser.add_argument("--request-id", required=True, help="Pending request to claim before dispatch")
        if name in ("agent-reply", "agent-reconcile"):
            subparser.add_argument("--reply", type=Path, required=True, help="Private receipt from the Codex subagent")
        if name in ("run", "resume"):
            subparser.add_argument("--approve", help="Exact digest of an owner-approved live plan")
            subparser.add_argument("--qualification", type=Path, help="Separately approved live qualification results")
            subparser.add_argument("--workflow-source", type=Path, help="Clean checkout of the frozen workflow revision")
    plan.add_argument("--run-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        with source_runtime() as (source, revision, workflow_revision):
            result = execute(args, source, revision, workflow_revision)
        print(encoded(result).decode(), end="")
        if args.command in ("run", "resume") and result.get("state", {}).get("status") == "blocked":
            return 1
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        print(encoded({"status": "blocked", "reason": str(error)}).decode(), end="")
        return 1
    return 0
