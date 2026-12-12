"""Local benchmark controller. A persisted lease is never silently retried."""

import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import benchmark_codex_agents, benchmark_plan, benchmark_quota
from .benchmark_clients import AdmissionExpired, ClaudeReplyError, NATIVE_PROVIDER, NativeTurnTimeout, model_id
from .benchmark_plan import ROLE_NAMES, digest, frozen_command_files, role_harness, verified_plan

_quota_readiness = benchmark_quota.readiness

TERMINAL = {"completed", "incomplete"}
UNKNOWN = {"tokens": None, "source": None, "unknown_reason": "No native counter observed"}
ROLE = {"worker": "worker", "reviewer": "reviewer", "audit": "post-flight reviewer"}
PHASE_OPERATION = {"worker": "worker", "reviewer": "workflow-reviewer", "checks": "frozen-public-checks",
                   "grading": "independent-grader", "audit": "post-flight-audit"}
CAMPAIGN_STOP = "Approved campaign stop time reached"
CARD_FREE = ("This is a benchmark attempt. Do not start, recover, publish, or update any status card, "
             "even if the pinned workflow asks for one. Use the benchmark CLI status and report for progress.")


class InvalidSubmission(ValueError):
    """A worker can correct this rejection without changing the candidate."""

# capture_check starts this wrapper as the leader of its owned native process
# group. Enforce the actual native deadline inside that group, including when
# the checked command ignores SIGTERM. A signaled native exit stays signaled.
NATIVE_DEADLINE = """
import os, signal, subprocess, sys, time
group = os.getpgrp()
if group != os.getpid():
    raise SystemExit(125)
def expire(signum, frame):
    os.write(2, b'Benchmark native deadline expired.\\n')
    os.killpg(group, signal.SIGKILL)
signal.signal(signal.SIGALRM, expire)
remaining = float(sys.argv[1]) - time.time()
if remaining <= 0:
    expire(None, None)
signal.setitimer(signal.ITIMER_REAL, remaining)
try:
    code = subprocess.call(sys.argv[2:], stdin=subprocess.DEVNULL)
except OSError as exc:
    print(f'Native command unavailable: {exc}', file=sys.stderr)
    code = 125
signal.setitimer(signal.ITIMER_REAL, 0)
if code < 0:
    sig = -code
    if sig not in (signal.SIGKILL, signal.SIGSTOP):
        signal.signal(sig, signal.SIG_DFL)
    os.kill(os.getpid(), sig)
raise SystemExit(code)
"""


def _atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            os.replace(tmp, path)
            descriptor = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        finally:
            tmp.unlink(missing_ok=True)


def _json(path, value):
    _atomic(path, (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode())


def _private_dir(path):
    if path.is_symlink():
        raise ValueError("Benchmark run directory must not be a symlink")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.stat()
    if not path.is_dir() or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("Benchmark run directory must be private and owned by the current user")
    return path.resolve()


def _validate(plan, mode=None):
    verified_plan(plan)
    if mode is not None and plan.get("mode") != mode:
        raise ValueError("Selected execution mode does not match the frozen plan")
    if any(not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,175}", row["id"]) for row in plan["schedule"]):
        raise ValueError("Invalid slot identifier")
    slots = [row["id"] for row in plan["schedule"]]
    if len(slots) != len(set(slots)):
        raise ValueError("Duplicate attempt identifier in frozen schedule")


def _blank(plan):
    return {"schema": 1, "mode": plan["mode"], "plan_sha256": plan["sha256"],
            "status": "pending", "readiness": {}, "events": [], "attempts": [],
            "accounting": {"setup_minutes": 0, "calibration_minutes": 0,
                           "other_controller_minutes": None, "campaign_wall_minutes": 0}}


def _remaining_block(plan, state):
    done = {row["id"] for row in state["attempts"] if row["status"] in TERMINAL}
    first = next((row for row in plan["schedule"] if row["id"] not in done), None)
    if first is None:
        return []
    return [row for row in plan["schedule"] if row["id"] not in done
            and (row["fixture"], row["repetition"]) == (first["fixture"], first["repetition"])]


def next_matched_block(plan, state, now):
    slots = _remaining_block(plan, state)
    if not slots:
        return None
    opening = state.get("campaign_started_at")
    remaining = plan["limits"]["campaign_seconds"] - (0 if opening is None else max(0, now - opening))
    slot_ids = [slot["id"] for slot in slots]
    first = slots[0]
    block_ids = [row["id"] for row in plan["schedule"]
                 if (row["fixture"], row["repetition"]) == (first["fixture"], first["repetition"])]
    attempted = [row["id"] for row in state["attempts"]
                 if row["id"] in block_ids and row.get("attempt_started_at") is not None]
    pending = [slot_id for slot_id in slot_ids if slot_id not in attempted]
    recent = next((entry for entry in reversed(state.get("quota_admissions", []))
                   if entry["slots"] == slot_ids), None)
    quota = None
    if recent:
        snapshot = recent["quota"]
        reason = benchmark_quota.assess(snapshot["providers"], now)
        quota = {**snapshot, "ready": reason is None, "reason": reason}
    capacity = "synthetic" if plan["mode"] == "synthetic" else "unknown"
    if quota:
        providers = quota["providers"]
        if any(entry["required_points"] is not None for entry in providers.values()):
            capacity = "ready" if quota["ready"] else "blocked"
        elif providers and all(benchmark_quota.windows(entry["windows"], provider, now)
                               for provider, entry in providers.items()):
            capacity = "observed"
    return {"fixture": first["fixture"], "repetition": first["repetition"],
            "scheduled_attempts": len(block_ids), "remaining": slot_ids,
            "attempted": attempted, "pending": pending, "partial": bool(attempted and pending),
            "seconds_available": max(0, remaining), "time_ready": remaining > 0,
            "quota_capacity": capacity, "quota": quota}


def _pause_record(plan, attempt):
    harness = next(row for row in plan["harnesses"] if row["id"] == attempt["harness"])
    fixture = next(row for row in plan["fixtures"] if row["id"] == attempt["fixture"])
    role = attempt["phase"]
    identity = benchmark_plan.role_harness(harness, role)
    receipt = (attempt.get("provider_receipts") or [{}])[-1].get("receipt")
    return {"slot": attempt["id"], "harness": harness["id"], "feature": fixture["id"],
            "role": role, "provider": identity["provider"], "operation": attempt["stopped_operation"],
            "reset_at": benchmark_quota.reset_epoch(attempt.get("quota_resets_at")),
            "paused_at": attempt["paused_at"],
            "submitted": bool(attempt.get("candidate_iterations")), "grade": attempt.get("independent_grade"),
            "candidate": attempt.get("checkpoint_candidate"), "reason": attempt["reason"], "receipt": receipt}


def _pending_quota(plan, state):
    # Older controllers saved the interrupted attempt without a campaign pause.
    attempt = next((row for row in state["attempts"] if row["status"] == "interrupted"
                    and row.get("paused_at") is not None), None)
    if attempt is not None and state["status"] not in {"finished", "stopped"}:
        pause = _pause_record(plan, attempt)
        previous = dict(state.get("pause", pause))
        previous["reset_at"] = benchmark_quota.reset_epoch(previous.get("reset_at"))
        if previous != pause:
            raise ValueError("Saved quota pause does not match its attempt checkpoint")
        return pause
    if state["status"] == "paused" or "pause" in state:
        raise ValueError("Campaign pause has no interrupted attempt checkpoint")
    return None


def status(plan, run_dir):
    _validate(plan)
    run_dir = Path(run_dir)
    path = run_dir / "state.json"
    if not path.exists():
        state = _blank(plan)
        return {**state, "next_matched_block": next_matched_block(plan, state, time.time())}
    if path.is_symlink():
        raise ValueError("Run state must not be a symlink")
    state = json.loads(path.read_text())
    if state.get("schema") != 1 or state.get("plan_sha256") != plan["sha256"]:
        raise ValueError("Run directory belongs to a different frozen plan")
    slots = {slot["id"] for slot in plan["schedule"]}
    ids = [attempt["id"] for attempt in state["attempts"]]
    if len(ids) != len(set(ids)) or set(ids) - slots:
        raise ValueError("Saved attempt ledger does not match the approved schedule")
    if state["status"] == "stopped":
        return state
    pause = _pending_quota(plan, state)
    if pause is not None:
        state.update(status="paused", pause=pause)
    return {**state, "next_matched_block": next_matched_block(plan, state, time.time())}


def _environment():
    env = {name: os.environ[name] for name in ("PATH", "LANG", "LC_ALL", "TZ") if name in os.environ}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_ATTR_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1")
    return env


def _git(path, *args, input=None, check=True):
    return subprocess.run(["git", "-c", "core.hooksPath=" + os.devnull,
                           "-C", str(path), *args], input=input, capture_output=True,
                          env=_environment(), timeout=60, check=check)


def _fingerprint_file(path):
    content = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for data in iter(lambda: stream.read(1048576), b""):
            content.update(data)
    return content.hexdigest()


def _program(argv, root, *, grader=False, revision=None):
    if (not isinstance(argv, list) or not argv
            or any(not isinstance(arg, str) or not arg or "\0" in arg for arg in argv)):
        raise ValueError("A frozen native command must be a nonempty argument array")
    executable = shutil.which(argv[0]) if "/" not in argv[0] else root / argv[0]
    if not executable:
        raise ValueError("Executable is unavailable: " + argv[0])
    candidate = Path(executable)
    if grader and (candidate.resolve() == root or root in candidate.resolve().parents):
        raise ValueError("The grader executable must be kept outside the fixture checkout")
    files = {}
    if candidate.is_file() and os.access(candidate, os.X_OK):
        files[str(candidate.resolve())] = _fingerprint_file(candidate)
    elif not Path(argv[0]).is_absolute() and revision and _git(
            root, "cat-file", "-e", revision + ":" + argv[0], check=False).returncode == 0 and not grader:
        files[argv[0]] = revision
    else:
        raise ValueError("Executable is unavailable: " + argv[0])
    if grader:
        for arg in argv[1:]:
            if Path(arg).is_absolute() or (not arg.startswith("-") and arg.endswith((".py", ".sh", ".js"))):
                path = Path(arg)
                if not path.is_absolute() or not path.is_file():
                    raise ValueError("The grader requires an existing external file with an absolute path")
                resolved = path.resolve()
                if root == resolved or root in resolved.parents:
                    raise ValueError("The grader must be kept outside the fixture checkout")
                files[str(resolved)] = _fingerprint_file(resolved)
    return files


def _workflow(source, plan):
    path = "workflow/skills/flightcheck/SKILL.md"
    revision = plan["workflow_revision"]
    if plan["mode"] == "synthetic":
        data = (source / path).read_bytes()
    else:
        location = Path(plan.get("workflow_checkout") or source)
        result = _git(location, "show", revision + ":" + path, check=False)
        if result.returncode:
            raise ValueError("The pinned FlightCheck workflow is unavailable in a local repository")
        data = result.stdout
    pinned = data.decode()
    # Keep the pinned development workflow while omitting its card-only section.
    opening, card_section, remainder = pinned.partition("\n## Keep the current card available\n")
    if card_section:
        _, next_heading, rest = remainder.partition("\n## ")
        pinned = opening + next_heading + rest
    treatment = CARD_FREE + "\n\n" + pinned
    return treatment, hashlib.sha256(treatment.encode()).hexdigest()


def _preflight(plan, source, clients):
    inputs, observations, failures = {}, {}, []
    for fixture in plan["fixtures"]:
        label = fixture["id"]
        try:
            checkout = Path(fixture.get("checkout") or "").resolve(strict=True)
            revision = fixture["revision"]
            if not fixture.get("checkout") or not re.fullmatch(r"[a-f0-9]{40,64}", revision):
                raise ValueError("An exact local fixture checkout and source commit are required")
            if _git(checkout, "rev-parse", revision + "^{commit}").stdout.decode().strip() != revision:
                raise ValueError("The local fixture does not contain the approved source commit")
            if not fixture.get("brief") or not fixture.get("allowed_paths") or not fixture.get("checks") or not fixture.get("reference"):
                raise ValueError("Task brief, scoped paths, required native checks and the known-correct reference must be frozen")
            reference = fixture["reference"]
            if reference == revision or _git(checkout, "rev-parse", reference + "^{commit}").stdout.decode().strip() != reference:
                raise ValueError("The local fixture does not contain a separate known-correct reference")
            if plan["mode"] == "live":
                frozen = fixture.get("command_inputs")
                if not frozen or frozen["unavailable"] or frozen != frozen_command_files(fixture):
                    raise ValueError("Native command or grader inputs differ from the approval-time binding")
            files = _program(fixture.get("grader"), checkout, grader=True, revision=revision)
            for command in fixture["checks"]:
                files.update(_program(command, checkout, revision=revision))
            for name, expected in fixture.get("input_files", {}).items():
                if _fingerprint_file(name) != expected:
                    raise ValueError("Frozen fixture input bytes changed")
                files[name] = expected
            if fixture.get("manifest") and _fingerprint_file(fixture["manifest"]) != fixture["manifest_sha256"]:
                raise ValueError("Frozen replay manifest bytes changed")
            inputs[label] = {"revision": revision, "reference": reference, "toolchain": files}
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            failures.append({"fixture": label, "reason": str(exc)})
    for harness in plan["harnesses"]:
        name = harness["id"]
        roles = {}
        for phase in ROLE_NAMES if "roles" in harness else ("worker",):
            settings = role_harness(harness, phase)
            if settings is None:
                continue
            provider = settings["provider"]
            adapter = clients.get(provider)
            try:
                if adapter is None:
                    raise ValueError("Required provider adapter is unavailable")
                observation = adapter.verify(settings, mode=plan["mode"],
                                             max_tool_dispatches=plan["limits"].get("max_tool_dispatches"))
                if not observation.get("ready"):
                    raise ValueError(observation.get("reason") or "Provider adapter readiness failed")
                roles[phase] = observation
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                failures.append({"harness": name, "role": phase, "provider": provider, "reason": str(exc)})
        if "worker" in roles:
            observations[name] = dict(roles["worker"])
            if "roles" in harness:
                observations[name]["roles"] = roles
    workflow = ""
    if any(harness["workflow"] == "flightcheck" for harness in plan["harnesses"]):
        try:
            workflow, inputs["flightcheck_workflow_sha256"] = _workflow(source, plan)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            failures.append({"workflow": "flightcheck", "reason": str(exc)})
    recorder = source / "workflow/scripts/capture_check.py"
    if recorder.is_file():
        inputs["recorder_sha256"] = _fingerprint_file(recorder)
    else:
        failures.append({"recorder": "capture_check.py is unavailable"})
    return ({"ready": not failures, "inputs": inputs, "harnesses": observations, "failures": failures},
            workflow)


def _new_attempt(slot, fixture, harness):
    limits = {"initial_submissions": 0, "resubmissions": 0, "candidate_iterations": 0, "repair_cycles": 0,
              "reviewer_returns": 0, "tool_dispatches": 0, "provider_requests": 0}
    identity = {"roles": harness["roles"]} if "roles" in harness else {}
    return {**slot, **limits, **identity, "provider": harness["provider"].capitalize(),
            "workflow": "FlightCheck" if harness["workflow"] == "flightcheck" else "Ordinary",
            "model": harness["model"], "effort": harness["effort"], "status": "pending", "phase": "worker",
            "outcome": "Pending", "reason": None, "stopped_operation": None,
            "reached_endpoint": False, "interrupted": False, "rejected_submissions": [],
            "attempt_started_at": None, "wall_minutes": None, "quota_wait_minutes": 0,
            "first_submission_minutes": None, "final_verdict": None, "review_history": [],
            "independent_grade": None, "frozen_grader_escapes": [], "later_diagnostics": [],
            "usage": {role: dict(UNKNOWN) for role in ("worker", "reviewer", "controller")},
            "post_flight_review": {"status": "Unavailable", "findings": [], "minutes": None, "usage_tokens": None,
                                   "usage_source": None, "unavailable_reason": "No final candidate audit yet"},
            "revision": fixture["revision"], "checks": [], "tool_receipts": [], "timing": {},
            "provider_usage": {}, "provider_receipts": []}


def _setup(path, fixture, revision=None):
    checkout = path / "checkout"
    checkout.mkdir(mode=0o700)
    revision = revision or fixture["revision"]
    _git(checkout, "init", "--quiet", "--template=")
    _git(checkout, "-c", "protocol.file.allow=always", "fetch", "--quiet", "--no-tags", "--depth=1",
         "--", str(Path(fixture["checkout"]).resolve()), revision)
    _git(checkout, "checkout", "--quiet", "--detach", revision)
    if _git(checkout, "rev-parse", "HEAD").stdout.decode().strip() != revision:
        raise ValueError("Isolated checkout does not match its fixture pin")
    return checkout


def _candidate(checkout):
    head = _git(checkout, "rev-parse", "HEAD").stdout
    staged = _git(checkout, "ls-files", "--stage", "-z").stdout
    unstaged = _git(checkout, "-c", "core.filemode=true", "diff", "--binary",
                    "--no-ext-diff", "--no-textconv", "--").stdout
    digest = hashlib.sha256()
    for data in (head, staged, unstaged):
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    untracked = _git(checkout, "ls-files", "--others", "-z").stdout
    for name in sorted(item for item in untracked.split(b"\0") if item):
        path = checkout / os.fsdecode(name)
        mode = path.lstat().st_mode
        if stat.S_ISREG(mode):
            identity = _fingerprint_file(path).encode("ascii")
        elif stat.S_ISLNK(mode):
            identity = os.fsencode(os.readlink(path))
        else:
            raise ValueError("Workspace contains an unbound special path or nested checkout")
        for data in (name, str(mode).encode("ascii"), identity):
            digest.update(len(data).to_bytes(8, "big"))
            digest.update(data)
    return digest.hexdigest()


def _tracked_input(checkout, allowed):
    listed = _git(checkout, "--literal-pathspecs", "ls-files", "-z", "--", *allowed).stdout
    result, remaining = {}, 64000
    for name in [os.fsdecode(part) for part in listed.split(b"\0") if part]:
        path = checkout / name
        if not path.is_symlink() and path.is_file() and checkout in path.resolve().parents:
            with path.open("rb") as stream:
                data = stream.read(min(remaining, 16000) + 1)
            if len(data) > min(remaining, 16000):
                continue
            try:
                result[name] = data.decode()
            except UnicodeDecodeError:
                continue
            remaining -= len(data)
    return result


def _prompt(phase, fixture, attempt, checkout, workflow):
    description = {
        "worker": "Use only the permitted scope. When submitting a change, put the unified Git patch in the patch field.",
        "reviewer": ("Review the candidate and native checks. When returning a verdict, use APPROVE or REVISE "
                     "and include concrete findings. When a failing required check supports a REVISE, start that "
                     "finding with 'Required public check N failed:' using its 1-based position in check_outcomes "
                     "and give the concrete failure."),
        "audit": "Independently inspect the final candidate for missed defects. Return concrete findings.",
    }[phase]
    value = {"role": ROLE[phase], "task": fixture["brief"], "opening": description,
             "operating_constraints": CARD_FREE,
             "allowed_paths": fixture["allowed_paths"], "candidate_inputs": _tracked_input(checkout, fixture["allowed_paths"])}
    if phase != "audit" and attempt["workflow"] == "FlightCheck":
        value["flightcheck_instructions"] = workflow
    if phase in ("worker", "reviewer"):
        value["check_outcomes"] = attempt["checks"]
    if phase == "worker":
        value["repair_findings"] = attempt.get("review_findings", [])
        if attempt.get("submission_error") is not None:
            value["submission_error"] = attempt["submission_error"]
            value["opening"] += " Correct the rejected submission using the validation error. The candidate did not change."
    checkpoint = attempt.get("checkpoint")
    if phase != "audit" and isinstance(checkpoint, dict) and "results" in checkpoint:
        value["tool_results"] = checkpoint["results"]
    if phase in ("reviewer", "audit"):
        value["candidate_diff"] = _git(checkout, "diff", "--cached", "HEAD", "--").stdout.decode(errors="replace")[:64000]
    if phase != "audit":
        value["authorized_tools"] = fixture["checks"]
    return json.dumps(value, ensure_ascii=False)


def _within(name, allowed):
    path = Path(name)
    return not path.is_absolute() and ".." not in path.parts and any(
        path == Path(entry) or Path(entry) in path.parents for entry in allowed)


def _apply(checkout, patch, fixture, time_left):
    if not isinstance(patch, str):
        raise InvalidSubmission("Worker reply must contain a patch string.")
    if not patch.strip():
        raise InvalidSubmission("Worker submitted an empty Git patch.")
    try:
        patch = patch.encode()
    except UnicodeError as exc:
        raise InvalidSubmission(str(exc)) from exc
    if len(patch) > 1_000_000:
        raise InvalidSubmission("Worker patch exceeds the 1000000-byte limit.")
    # Use a separate index to check every changed path before applying to the real candidate.
    with tempfile.TemporaryDirectory(prefix="benchmark-patch-index-") as location:
        temporary = Path(location) / "index"
        shutil.copyfile(checkout / ".git/index", temporary)
        objects = Path(location) / "objects"
        objects.mkdir()
        env = dict(_environment(), GIT_INDEX_FILE=str(temporary), GIT_OBJECT_DIRECTORY=str(objects),
                   GIT_ALTERNATE_OBJECT_DIRECTORIES=str(checkout / ".git/objects"))
        def git_index(*args, input=None):
            return subprocess.run(["git", "-C", str(checkout), *args], input=input, env=env,
                                  capture_output=True, check=True, timeout=10).stdout
        try:
            git_index("apply", "--cached", "--", "-", input=patch)
        except subprocess.CalledProcessError as exc:
            raise InvalidSubmission(exc.stderr.decode(errors="replace")) from exc
        changes = git_index("diff", "--cached", "--name-only", "--no-renames", "-z", "HEAD", "--")
        paths = [os.fsdecode(part) for part in changes.split(b"\0") if part]
        if not paths:
            raise InvalidSubmission("Patch leaves no changes to the pinned fixture.")
        outside = [name for name in paths if not _within(name, fixture["allowed_paths"])]
        if outside:
            raise InvalidSubmission("Patch touches paths outside the approved fixture scope: " + ", ".join(outside))
        index = git_index("ls-files", "--stage", "-z")
        names = {os.fsencode(name) for name in paths}
        for entry in index.split(b"\0"):
            if entry.startswith((b"120000 ", b"160000 ")) and entry.partition(b"\t")[2] in names:
                offending = os.fsdecode(entry.partition(b"\t")[2])
                raise InvalidSubmission("Patch introduces a symlink or submodule: " + offending)
    # Check the real index/worktree together before Git is allowed to write either.
    try:
        _git(checkout, "apply", "--index", "--check", "--", "-", input=patch)
    except subprocess.CalledProcessError as exc:
        raise InvalidSubmission(exc.stderr.decode(errors="replace")) from exc
    before = _candidate(checkout)
    if time_left() <= 0:
        raise TimeoutError("The time limit expired during submission validation.")
    try:
        _git(checkout, "apply", "--index", "--", "-", input=patch)
    except subprocess.CalledProcessError as exc:
        reason = exc.stderr.decode(errors="replace")
        if _candidate(checkout) == before:
            raise InvalidSubmission(reason) from exc
        raise ValueError(reason) from exc


def _record_check(source, checkout, directory, argv, scope, timeout):
    expires_at = time.time() + timeout
    directory.mkdir(mode=0o700, exist_ok=True)
    invocation = Path(tempfile.mkdtemp(prefix="native-", dir=directory))
    evidence = invocation / "evidence"
    scratch = invocation / "scratch"
    reports = invocation / "reports"
    for private in (evidence, scratch, reports):
        private.mkdir(mode=0o700)
    native = [sys.executable, "-B", "-c", NATIVE_DEADLINE, str(expires_at), *argv]
    candidate = _candidate(checkout)
    args = [sys.executable, "-B", str(source / "workflow/scripts/capture_check.py"), "--evidence-dir",
            str(evidence), "--candidate", candidate, "--scope", scope, "--", *native]
    env = dict(_environment(), TMPDIR=str(scratch), FLIGHTCHECK_REPORT_DIR=str(reports))
    with subprocess.Popen(args, cwd=checkout, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, env=env, start_new_session=True) as process:
        try:
            # The internal group deadline is authoritative. Allow recorder
            # initialization and receipt finalization their own narrow grace.
            output, _ = process.communicate(timeout=max(0, expires_at - time.time()) + 3)
        except subprocess.TimeoutExpired:
            process.send_signal(signal.SIGTERM)
            try:
                output, _ = process.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                # Recorder forwards SIGTERM, but owns a separate native group.
                # Before forcing the recorder down, stop its actual isolated
                # native group rather than killing only the recorder group.
                children = subprocess.run(["ps", "-axo", "pid=,ppid=,pgid="], text=True,
                                          capture_output=True, timeout=3, check=True).stdout
                for entry in children.splitlines():
                    child, parent, group = map(int, entry.split())
                    if parent == process.pid and child == group:
                        try:
                            os.killpg(group, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                process.kill()
                output, _ = process.communicate()
    receipt, check_status, code = None, "unavailable", None
    candidates = list(evidence.glob("check-*/run.json"))
    if len(candidates) == 1 and not candidates[0].is_symlink() and candidates[0].parent.parent == evidence:
        packet = json.loads(candidates[0].read_text())
        if (packet.get("candidate") == candidate and packet.get("command") == native
                and packet.get("cwd") == str(checkout.resolve())):
            receipt = str(candidates[0])
            check_status = packet["status"]
            code = packet["exit_code"]
            original = candidates[0].parent / "output.log"
            if check_status == "finished" and (not original.is_file()
                    or _fingerprint_file(original) != packet["output"].get("sha256")):
                check_status = "unavailable"
    launcher = invocation / "launcher.log"
    _atomic(launcher, output)
    return {"exit_code": code, "status": check_status, "receipt": receipt,
            "receipt_sha256": _fingerprint_file(receipt) if receipt else None,
            "launcher": str(launcher), "output_preview": output.decode(errors="replace")[-4000:]}


def _calibrate(plan, source, directory, inputs):
    """Check the private grader against real baseline and reference source trees."""
    key = digest({"fixtures": plan["fixtures"], "inputs": inputs})
    key_dir = directory / "calibration"
    key_dir.mkdir(mode=0o700, exist_ok=True)
    pointer = key_dir / (key + ".json")
    if pointer.is_file() and not pointer.is_symlink():
        saved = json.loads(pointer.read_text())
        if (saved.get("key") == key and saved.get("ready")
                and all(Path(path).is_file() and _fingerprint_file(path) == value
                        for path, value in saved["receipts"].items())):
            return {**saved, "reused": True}
    parent = Path(tempfile.mkdtemp(prefix="grader-", dir=key_dir))
    result = {"key": key, "ready": True, "receipts": {}, "checks": [], "reused": False}
    for fixture in plan["fixtures"]:
        root = parent / fixture["id"]
        root.mkdir(mode=0o700)
        for label, revision in (("baseline", fixture["revision"]), ("reference", fixture["reference"])):
            area = root / label
            area.mkdir(mode=0o700)
            try:
                checkout = _setup(area, fixture, revision)
                before = _candidate(checkout)
                record = _record_check(source, checkout, area / "evidence", fixture["grader"],
                                       "grade " + label, plan["limits"]["attempt_seconds"])
                code = record["exit_code"]
                expected = code == (0 if label == "reference" else 1)
                passed = record["status"] == "finished" and expected and _candidate(checkout) == before
                if record["receipt"]:
                    result["receipts"][record["receipt"]] = _fingerprint_file(record["receipt"])
                result["checks"].append({"fixture": fixture["id"], "sample": label, "passed": passed,
                                         "exit_code": code, "status": record["status"], "receipt": record["receipt"]})
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                passed = False
                result["checks"].append({"fixture": fixture["id"], "sample": label, "passed": False,
                                         "reason": str(exc)})
            result["ready"] = result["ready"] and passed
    _json(parent / "calibration.json", result)
    if result["ready"]:
        _json(pointer, result)
    return result


def _checks_passed(attempt):
    return all(record["status"] == "finished" and record["exit_code"] == 0 for record in attempt["checks"])


class Controller:
    def __init__(self, plan, source, directory, state, clients, workflow, clock):
        self.plan = plan
        self.source = source
        self.directory = directory
        self.state = state
        self.clients = clients
        self.workflow = workflow
        self.clock = clock

    def save(self):
        started = self.state.get("campaign_started_at")
        if started is not None:
            self.state["accounting"]["campaign_wall_minutes"] = max(0, self.clock() - started) / 60
        _json(self.directory / "state.json", self.state)

    def event(self, attempt, event, **values):
        self.state["events"].append({"attempt": attempt["id"], "event": event, "at": self.clock(), **values})
        self.save()

    def campaign_stop(self):
        return self.state["campaign_started_at"] + self.plan["limits"]["campaign_seconds"]

    def remaining(self, attempt, *, now=None):
        if now is None:
            now = self.clock()
        overall = self.campaign_stop() - now
        if attempt["phase"] == "audit":
            return max(0, overall)
        active_until = min(now, attempt.get("paused_at", now))
        used = (active_until - attempt["attempt_started_at"]) - 60 * attempt["quota_wait_minutes"]
        return max(0, min(overall, self.plan["limits"]["attempt_seconds"] - used))

    def time_reason(self):
        return CAMPAIGN_STOP if self.clock() >= self.campaign_stop() else "Approved per-attempt time limit reached"

    def stop_campaign(self, attempt=None):
        if attempt is not None and attempt["status"] not in TERMINAL:
            self.terminate(attempt, CAMPAIGN_STOP)
        block = next_matched_block(self.plan, self.state, self.clock())
        if attempt and attempt["reason"] == CAMPAIGN_STOP:
            affected = {**self.state, "attempts": [row for row in self.state["attempts"] if row is not attempt]}
            block = next_matched_block(self.plan, affected, self.clock())
            if block is not None and attempt["attempt_started_at"] is not None:
                block["attempted"].append(attempt["id"])
                block["pending"].remove(attempt["id"])
                block["remaining"].remove(attempt["id"])
                block["partial"] = True
        self.state.update(status="stopped", blocker=CAMPAIGN_STOP,
                          blocker_operation="campaign-deadline", next_matched_block=block)
        self.save()

    def close_quota_observation(self, attempt, harness):
        if "quota_before" not in attempt or "quota_observation" in attempt:
            return
        provider = harness["provider"]
        started = self.clock()
        after = benchmark_quota.observe(self.clients[provider], harness, self.plan["mode"], self.clock)
        elapsed = max(0, self.clock() - started)
        accounting = self.state["accounting"]
        accounting["other_controller_minutes"] = (accounting.get("other_controller_minutes") or 0) + elapsed / 60
        attempt["quota_observation"] = benchmark_quota.accounting(attempt["quota_before"], after)

    def usage(self, attempt, phase, response):
        usage = response.get("usage")
        observations = attempt["provider_usage"].setdefault(phase, [])
        observations.append(usage if isinstance(usage, dict) else dict(UNKNOWN))
        figures = [value.get("tokens") for value in observations]
        valid = [value for value in figures if type(value) is int and value >= 0]
        if not valid:
            return
        sources = sorted({value.get("source") or "Native provider counter" for value in observations
                          if type(value.get("tokens")) is int and value["tokens"] >= 0})
        total = {"tokens": sum(valid), "source": "; ".join(sources), "partial": len(valid) != len(figures)}
        if phase == "audit":
            attempt["post_flight_review"].update(usage_tokens=total["tokens"], usage_source=total["source"],
                                                 usage_partial=total["partial"])
        elif phase in attempt["usage"]:
            for key in ("input_tokens", "cached_input_tokens", "cache_write_tokens", "output_tokens"):
                figures = [value.get(key) for value in observations]
                if all(type(value) is int and value >= 0 for value in figures):
                    total[key] = sum(figures)
            attempt["usage"][phase] = total

    def lease(self, attempt, operation):
        attempt["inflight"] = operation
        self.event(attempt, "reserved", operation=operation)

    def reserve_provider(self, attempt, operation, serial):
        if attempt["status"] != "interrupted":
            attempt["provider_requests"] = serial
            self.lease(attempt, operation)
            return
        # The original pause remains in force until a durable continuation
        # lease exists. Preparation errors must leave the attempt resumable.
        saved_attempt = dict(attempt)
        saved_pause = self.state.pop("pause")
        previous_blocker = self.state.pop("blocker", None)
        saved_events = len(self.state["events"])
        self.state["status"] = "running"
        self.close_quota_wait(attempt)
        attempt.pop("quota_resets_at", None)
        stop = attempt.get("measurement_stop") or {}
        attempt.update(status="running", reason=stop.get("reason"),
                       stopped_operation=stop.get("operation"), provider_requests=serial)
        self.state["events"].append({"attempt": attempt["id"], "event": "resumed", "at": self.clock()})
        try:
            self.lease(attempt, operation)
        except OSError:
            attempt.clear()
            attempt.update(saved_attempt)
            self.state.update(status="paused", pause=saved_pause)
            if previous_blocker is not None:
                self.state["blocker"] = previous_blocker
            del self.state["events"][saved_events:]
            raise

    def tools(self, attempt, folder, checkout, fixture, phase, response):
        results = []
        cap = self.plan["limits"].get("max_tool_dispatches")
        for request in response["tools"]:
            argv = request.get("argv") if isinstance(request, dict) else None
            if phase == "audit" or argv not in fixture["checks"]:
                results.append({"status": "denied", "reason": "Tool is outside the frozen native check list"})
            elif cap is not None and attempt["tool_dispatches"] >= cap:
                results.append({"status": "denied", "reason": "Approved dispatch limit reached"})
            elif self.remaining(attempt) <= 0:
                results.append({"status": "denied", "reason": "Time budget exhausted"})
            else:
                attempt["tool_dispatches"] += 1
                self.lease(attempt, f"tool:{attempt['tool_dispatches']}")
                before = _candidate(checkout)
                record = _record_check(self.source, checkout, folder / "tool-checks", argv, "tool request",
                                       self.remaining(attempt))
                attempt["tool_receipts"].append(record)
                if _candidate(checkout) != before:
                    raise ValueError("Native tool modified the staged candidate")
                results.append({"status": "ran", "exit_code": record["exit_code"],
                                "output": record["output_preview"]})
        self.event(attempt, "tool-results", results=[value["status"] for value in results])
        return results

    def defer_first_turn(self, attempt, reason, block):
        attempt.update(status="pending", attempt_started_at=None, inflight=None)
        attempt.pop("first_dispatch_admission", None)
        self.state.update(status="blocked", blocker=reason, next_matched_block=block)
        self.event(attempt, "launch-deferred", reason=reason)

    def provider(self, attempt, folder, checkout, fixture, harness):
        phase = attempt["phase"]
        settings = role_harness(harness, phase)
        if settings is None:
            raise ValueError(f"No {phase} is assigned to this harness")
        provider = settings["provider"]
        if attempt.get("prior_effective") and attempt["prior_effective"] != self.state["readiness"]["harnesses"][harness["id"]]:
            raise ValueError("Provider configuration drift prevents reuse of the same attempt")
        attempt["prior_effective"] = self.state["readiness"]["harnesses"][harness["id"]]
        before = _candidate(checkout)
        prompt = _prompt(phase, fixture, attempt, checkout, self.workflow)
        native_limits = {}
        if self.plan["mode"] == "live" and attempt["provider_requests"] == 0:
            now = self.clock()
            block = next_matched_block(self.plan, self.state, now)
            quota = block["quota"]
            if not block["time_ready"] or not quota or not quota["ready"]:
                reason = (quota or {}).get("reason") or "Insufficient matched-block capacity after checkout setup"
                self.defer_first_turn(attempt, reason, block)
                return None
            start_by = benchmark_quota.dispatch_deadline(quota, self.campaign_stop())
            attempt["first_dispatch_admission"] = {"at": quota["observed_at"], "checked_at": now, "start_by": start_by}
            native_limits["start_by"] = start_by
        now = self.clock()
        timeout = self.remaining(attempt, now=now)
        if self.plan["mode"] == "live":
            native_limits["deadline"] = now + timeout
        if timeout <= 0:
            if attempt["status"] == "interrupted":
                raise ValueError(self.time_reason())
            self.end_measurement(attempt, self.time_reason())
            return None
        serial = attempt["provider_requests"] + 1
        self.reserve_provider(attempt, f"{phase}:{serial}", serial)
        try:
            response = self.clients[provider].request(
                phase, prompt, settings, timeout=timeout, workspace=checkout,
                checkpoint=attempt.get("checkpoint"), **native_limits)
        except AdmissionExpired as exc:
            # The adapter returned before sending any model work. Keep the
            # prepared checkout and require a fresh whole-block observation.
            attempt["provider_requests"] -= 1
            if serial == 1 and "start_by" in native_limits and self.remaining(attempt) > 0:
                block = next_matched_block(self.plan, self.state, self.clock())
                self.defer_first_turn(attempt, str(exc), block)
            else:
                self.end_measurement(attempt, self.time_reason() if self.remaining(attempt) <= 0 else str(exc))
            return None
        except NativeTurnTimeout as exc:
            attempt["operation_error"] = str(exc)
            self.end_measurement(attempt, self.time_reason() if self.remaining(attempt) <= 0 else str(exc))
            return None
        except ClaudeReplyError as exc:
            receipt = folder / f"provider-error-{serial:04d}.json"
            failure = {"role": phase, "operation": attempt["inflight"], "reason": str(exc)}
            _json(receipt, {**failure, "candidate": before, "native_response": exc.native_response})
            attempt.setdefault("provider_failures", []).append({
                **failure, "receipt": str(receipt), "sha256": _fingerprint_file(receipt),
            })
            self.event(attempt, "provider-reply-rejected", **failure)
            if _candidate(checkout) != before:
                raise ValueError("Provider changed source outside the approved patch boundary") from exc
            raise
        if not isinstance(response, dict):
            raise ValueError("Provider adapter returned malformed evidence")
        receipt = folder / f"provider-{serial:04d}.json"
        _json(receipt, response)
        if _candidate(checkout) != before:
            raise ValueError("Provider changed source outside the approved patch boundary")
        identity = {}
        if "roles" in harness:
            observed = response.get("effective")
            model = model_id(provider, settings)
            if (not isinstance(observed, dict) or observed.get("provider") != NATIVE_PROVIDER[provider]
                    or observed.get("model") != model or observed.get("effort") != settings["effort"]):
                raise ValueError(f"Provider receipt does not match the frozen {phase} identity")
            identity = {"provider": provider, "model": model, "effort": settings["effort"]}
        attempt.setdefault("provider_receipts", []).append({
            **identity, "phase": phase, "serial": serial, "receipt": str(receipt),
            "sha256": _fingerprint_file(receipt), "candidate": before,
        })
        self.usage(attempt, phase, response)
        if self.remaining(attempt) <= 0 and response.get("quota") is None:
            self.end_measurement(attempt, self.time_reason())
            return None
        if response.get("quota") is not None:
            quota = response["quota"]
            checkpoint = response.get("continuation")
            previous = attempt.get("checkpoint")
            if checkpoint and isinstance(previous, dict) and "results" in previous:
                checkpoint = {"continuation": checkpoint, "results": previous["results"]}
            attempt.update(status="interrupted", outcome="Interrupted", interrupted=True, paused_at=self.clock(),
                           checkpoint=checkpoint, checkpoint_candidate=before,
                           quota_resets_at=benchmark_quota.reset_epoch(quota.get("resets_at")),
                           stopped_operation=attempt["inflight"], inflight=None,
                           reason=quota.get("reason") or "Provider quota stop")
            self.state.update(status="paused", pause=_pause_record(self.plan, attempt))
            self.state.pop("blocker", None)
            self.event(attempt, "quota", observation=quota)
            return None
        if response.get("tools") is not None:
            results = self.tools(attempt, folder, checkout, fixture, phase, response)
            # A continuation carries previous tool results; phase and slot remain unchanged.
            attempt["checkpoint"] = {"continuation": response.get("continuation"), "results": results}
            attempt["inflight"] = None
            self.save()
            return None
        attempt["checkpoint"] = None
        return response

    def operation(self, attempt):
        return attempt.get("inflight") or PHASE_OPERATION[attempt["phase"]]

    def close_quota_wait(self, attempt):
        paused_at = attempt.pop("paused_at", None)
        if paused_at is None:
            return
        waited = max(0, self.clock() - paused_at) / 60
        attempt["quota_wait_minutes"] += waited
        if attempt["phase"] == "audit":
            attempt["audit_quota_wait_minutes"] = attempt.get("audit_quota_wait_minutes", 0) + waited

    def terminate(self, attempt, reason=None, *, operation=None):
        self.close_quota_wait(attempt)
        if attempt["attempt_started_at"] is not None and attempt["wall_minutes"] is None:
            attempt["wall_minutes"] = max(0, self.clock() - attempt["attempt_started_at"]) / 60
        if reason is not None:
            attempt.update(stopped_operation=operation or self.operation(attempt), reason=reason)
            if attempt["phase"] == "audit":
                attempt["post_flight_review"]["unavailable_reason"] = reason
        completed = (reason is None and attempt["independent_grade"] in ("Pass", "Fail")
                     and attempt["post_flight_review"]["status"] == "Reviewed")
        outcome = "Completed" if completed else "Incomplete"
        if completed and attempt["independent_grade"] == "Fail":
            outcome = "Below endpoint"
        attempt.update(status="completed" if completed else "incomplete", outcome=outcome, inflight=None)
        self.event(attempt, "terminal", operation=attempt.get("stopped_operation"), reason=attempt["reason"])

    def end_measurement(self, attempt, reason):
        if self.clock() >= self.campaign_stop() and reason != CAMPAIGN_STOP:
            attempt["operation_error"] = reason
            reason = CAMPAIGN_STOP
        operation = self.operation(attempt)
        if (attempt["candidate_iterations"] and attempt["phase"] != "audit"
                and self.clock() < self.campaign_stop()):
            if attempt["wall_minutes"] is None:
                attempt["wall_minutes"] = max(0, self.clock() - attempt["attempt_started_at"]) / 60
            attempt.update(phase="audit", inflight=None, checkpoint=None,
                           stopped_operation=operation, reason=reason,
                           measurement_stop={"operation": operation, "reason": reason})
            self.event(attempt, "measurement-stopped", operation=operation, reason=reason)
        else:
            self.terminate(attempt, reason, operation=operation)

    def reject_submission(self, attempt, response, reason):
        receipt = attempt["provider_receipts"][-1]["receipt"]
        attempt.setdefault("rejected_submissions", []).append({
            "iteration": attempt["candidate_iterations"] + 1, "receipt": receipt, "reason": reason,
        })
        session = response.get("session")
        if not session:
            self.terminate(attempt, reason, operation="submission-validation")
            return
        attempt.update(submission_error=reason, checkpoint={"continuation": session}, inflight=None)
        self.event(attempt, "submission-rejected", receipt=receipt, reason=reason)

    def execute(self, attempt, folder, fixture, harness):
        checkout = folder / "checkout"
        if attempt["status"] == "pending":
            folder.mkdir(mode=0o700, exist_ok=True)
            started = self.clock()
            try:
                prepared = attempt.get("prepared_candidate")
                if prepared is None:
                    checkout = _setup(folder, fixture)
                    prepared = _candidate(checkout)
                    attempt["prepared_candidate"] = prepared
                elif _candidate(checkout) != prepared:
                    raise ValueError("The prepared starting candidate changed before its first turn")
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                self.terminate(attempt, str(exc), operation="isolated-checkout-setup")
                return
            self.state["accounting"]["setup_minutes"] += max(0, self.clock() - started) / 60
            if self.clock() >= self.state["campaign_started_at"] + self.plan["limits"]["campaign_seconds"]:
                self.terminate(attempt, CAMPAIGN_STOP, operation="isolated-checkout-setup")
                return
            attempt.update(status="running", attempt_started_at=self.clock(), starting_candidate=prepared)
            if harness["workflow"] == "ordinary" and not attempt["provider_usage"].get("reviewer"):
                absence = {"tokens": 0, "source": "No workflow reviewer in ordinary arm",
                           "input_tokens": 0, "cached_input_tokens": 0, "cache_write_tokens": 0, "output_tokens": 0}
                self.usage(attempt, "reviewer", {"usage": absence})
            self.event(attempt, "clock-started")
        elif attempt.get("inflight"):
            self.terminate(attempt, "A reserved operation has an uncertain outcome; no duplicate dispatch")
            return
        elif attempt["status"] == "interrupted":
            if not attempt.get("checkpoint") or _candidate(checkout) != attempt.get("checkpoint_candidate"):
                self.state["blocker"] = "The original candidate or provider checkpoint is unavailable"
                self.save()
                return
        while attempt["status"] in {"running", "interrupted"}:
            if self.remaining(attempt) <= 0:
                if attempt["status"] == "interrupted":
                    raise ValueError(self.time_reason())
                if self.plan["mode"] == "live" and attempt["provider_requests"] == 0:
                    block = next_matched_block(self.plan, self.state, self.clock())
                    self.defer_first_turn(attempt, "Matched-block time or quota expired before first dispatch", block)
                    return
                self.end_measurement(attempt, self.time_reason())
                continue
            phase = attempt["phase"]
            if phase == "worker":
                cap = self.plan["limits"].get("max_repairs")
                if attempt["candidate_iterations"] and cap is not None and attempt["repair_cycles"] >= cap:
                    self.end_measurement(attempt, "Approved repair limit reached")
                    continue
                response = self.provider(attempt, folder, checkout, fixture, harness)
                if response is not None:
                    self.lease(attempt, "submission-validation")
                    if self.remaining(attempt) <= 0:
                        self.end_measurement(attempt, self.time_reason())
                        continue
                    try:
                        _apply(checkout, response.get("patch"), fixture, lambda: self.remaining(attempt))
                    except TimeoutError:
                        self.end_measurement(attempt, self.time_reason())
                        continue
                    except InvalidSubmission as exc:
                        self.reject_submission(attempt, response, str(exc))
                        continue
                    attempt.pop("submission_error", None)
                    attempt["candidate_iterations"] += 1
                    if attempt["first_submission_minutes"] is None:
                        attempt["first_submission_minutes"] = (self.clock() - attempt["attempt_started_at"]) / 60
                        attempt["initial_submissions"] += 1
                    else:
                        attempt["resubmissions"] += 1
                        attempt["repair_cycles"] += 1
                    attempt.update(phase="checks", inflight=None)
                    self.event(attempt, "candidate-submitted", candidate=_candidate(checkout))
            elif phase == "checks":
                attempt["checks"] = []
                for idx, command in enumerate(fixture["checks"]):
                    if self.remaining(attempt) <= 0:
                        self.end_measurement(attempt, self.time_reason())
                        break
                    self.lease(attempt, f"check:{idx}")
                    before = _candidate(checkout)
                    record = _record_check(self.source, checkout, folder / "native-checks", command,
                                           f"required native check {idx + 1}", self.remaining(attempt))
                    attempt["checks"].append(record)
                    if _candidate(checkout) != before:
                        raise ValueError("Required check changed the staged candidate")
                    self.event(attempt, "public-check-recorded", submission=attempt["candidate_iterations"],
                               candidate=before, check=idx, receipt=record["receipt"],
                               receipt_sha256=record["receipt_sha256"])
                    if record["status"] != "finished" or record["exit_code"] is None:
                        self.end_measurement(attempt, record["output_preview"].strip()
                                             or f"Native check did not finish ({record['status']})")
                        break
                else:
                    if harness["workflow"] == "flightcheck":
                        next_phase = "reviewer"
                    elif _checks_passed(attempt):
                        next_phase = "grading"
                    else:
                        next_phase = "worker"
                    attempt.update(phase=next_phase, inflight=None)
                    self.event(attempt, "checks-finished")
            elif phase == "reviewer":
                response = self.provider(attempt, folder, checkout, fixture, harness)
                if response is not None:
                    verdict = response.get("verdict")
                    if verdict not in ("APPROVE", "REVISE"):
                        raise ValueError("Reviewer supplied no valid verdict")
                    attempt["review_history"].append(verdict)
                    attempt.update(final_verdict=verdict, review_findings=response.get("findings", []), inflight=None)
                    if verdict == "APPROVE" and _checks_passed(attempt):
                        attempt["approved_candidate"] = _candidate(checkout)
                        attempt["phase"] = "grading"
                    else:
                        attempt.pop("approved_candidate", None)
                        attempt["reviewer_returns"] += 1
                        attempt["phase"] = "worker"
                    self.event(attempt, "review-finished", verdict=verdict)
            elif phase == "grading":
                self.lease(attempt, "independent-grader")
                before = _candidate(checkout)
                result = _record_check(self.source, checkout, folder / "private-grader", fixture["grader"],
                                       "common private grading fixture", self.remaining(attempt))
                if _candidate(checkout) != before:
                    raise ValueError("Grader modified the candidate")
                if self.remaining(attempt) <= 0:
                    attempt["grading_record"] = result
                    if result["output_preview"].strip():
                        attempt["operation_error"] = result["output_preview"].strip()
                    self.end_measurement(attempt, self.time_reason())
                    continue
                if result["status"] != "finished" or result["exit_code"] not in (0, 1):
                    attempt["grading_record"] = result
                    self.end_measurement(attempt, result["output_preview"].strip()
                                         or f"Common grader did not return a grade (exit {result['exit_code']})")
                    continue
                passed = result["exit_code"] == 0
                attempt.update(independent_grade="Pass" if passed else "Fail", grading_receipt=result["receipt"],
                               grading_record=result, final_candidate=before,
                               reached_endpoint=passed, phase="audit", inflight=None,
                               wall_minutes=(self.clock() - attempt["attempt_started_at"]) / 60)
                self.close_quota_observation(attempt, harness)
                if passed:
                    attempt["endpoint_minutes"] = attempt["wall_minutes"]
                else:
                    attempt["frozen_grader_escapes"].append("Private grader detected an acceptance failure on the final submission")
                self.event(attempt, "grading-finished")
            else:
                self.close_quota_observation(attempt, harness)
                attempt.setdefault("final_candidate", _candidate(checkout))
                start = attempt.setdefault("audit_started_at", self.clock())
                response = self.provider(attempt, folder, checkout, fixture, harness)
                if response is not None:
                    findings = response.get("findings")
                    if not isinstance(findings, list) or any(not isinstance(item, str) for item in findings):
                        raise ValueError("Independent audit findings were not returned")
                    active_minutes = max(0, (self.clock() - start) / 60 - attempt.get("audit_quota_wait_minutes", 0))
                    attempt["post_flight_review"].update(status="Reviewed", findings=findings,
                                                         minutes=active_minutes, unavailable_reason=None)
                    self.terminate(attempt)
            if attempt["status"] == "interrupted":
                return


def _resume_unavailable(plan, state, clients, clock):
    pause = state["pause"]
    if clock() >= state["campaign_started_at"] + plan["limits"]["campaign_seconds"]:
        return CAMPAIGN_STOP
    harness = next(row for row in plan["harnesses"] if row["id"] == pause["harness"])
    identity = benchmark_plan.role_harness(harness, pause["role"])
    windows = benchmark_quota.observe(clients.get(identity["provider"]), identity, plan["mode"], clock)
    if pause["reset_at"] is not None and clock() < pause["reset_at"]:
        return "The provider's recorded quota reset has not arrived"
    if any(window["used_percent"] == 100 for window in windows):
        return "The provider still reports an exhausted quota window"
    # Some clients expose no account telemetry. The explicitly authorized
    # continuation can recheck quota with the original provider session.
    return None


def _publish_pause(plan, state, directory):
    from .benchmark_report import write_report

    write_report(plan, state, directory)


def run(plan, run_dir, source, clients, approval, *, clock=time.time, mode="live", resume=False,
        publish=None):
    _validate(plan, mode)
    if approval != plan["sha256"]:
        raise ValueError("Run requires approval for this exact frozen plan digest")
    directory = _private_dir(Path(run_dir))
    source = Path(source).resolve()
    lock = directory / "run.lock"
    if lock.is_symlink():
        raise ValueError("Run lock must not be a symlink")
    with os.fdopen(os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), "rb+") as lease:
        try:
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("This frozen run is already claimed by another controller") from exc
        state = _run_locked(plan, directory, source, clients, clock, mode, resume)
        # Publication shares the controller lease. An earlier invocation
        # cannot overwrite a newer resume's report after releasing the lease.
        if publish is not None:
            publish(state)
        elif state["status"] == "paused":
            _publish_pause(plan, state, directory)
        return state


def _run_locked(plan, directory, source, clients, clock, mode, resume):
    state = status(plan, directory)
    if state["status"] in {"finished", "stopped"}:
        return state
    paused = state["status"] == "paused"
    if paused:
        if not resume:
            return state
        unavailable = _resume_unavailable(plan, state, clients, clock)
        if unavailable:
            state["blocker"] = unavailable
            _json(directory / "state.json", state)
            return state
    if mode == "live":
        agent_dir = directory / "codex-agents"
        pending = state.get("native_agent_reconciliation")
        if pending is None:
            # A crash can leave a native claim after the controller saved
            # its provider lease and before it could record the timeout.
            harnesses = {row["id"]: row for row in plan["harnesses"]}
            inflight = next((attempt for attempt in state["attempts"]
                             if attempt["status"] not in TERMINAL
                             and (attempt.get("inflight") or "").split(":", 1)[0] in ROLE
                             and benchmark_plan.role_harness(harnesses[attempt["harness"]],
                                                             attempt["phase"])["provider"] == "codex"), None)
            if inflight:
                request_id = benchmark_codex_agents.unresolved_claim(agent_dir)
                if request_id is not None:
                    pending = {"request_id": request_id, "slot": inflight["id"]}
        if pending is not None:
            if not benchmark_codex_agents.reconciled(agent_dir, pending["request_id"]):
                state.update(status="blocked", blocker="A claimed Codex subagent requires reconciliation",
                             native_agent_reconciliation=pending)
                _json(directory / "state.json", state)
                return state
            state.pop("native_agent_reconciliation", None)
    if (not paused and "campaign_started_at" in state
            and clock() >= state["campaign_started_at"] + plan["limits"]["campaign_seconds"]):
        active = next((attempt for attempt in reversed(state["attempts"])
                       if attempt["status"] not in TERMINAL), None)
        Controller(plan, source, directory, state, clients, "", clock).stop_campaign(active)
        return state
    started = clock()
    readiness, workflow = _preflight(plan, source, clients)
    state["accounting"]["setup_minutes"] += (clock() - started) / 60
    previous = state.get("admitted_readiness", state["readiness"])
    state["readiness"] = readiness
    controller = Controller(plan, source, directory, state, clients, workflow, clock)
    if not readiness["ready"]:
        state.update(status="paused" if paused else "blocked",
                     blocker="Frozen provider or fixture readiness is unavailable")
        controller.save()
        return state
    if previous.get("ready") and any(previous.get(key) != readiness[key] for key in ("inputs", "harnesses")):
        state.update(status="paused" if paused else "blocked", blocker="Frozen readiness identity changed after launch")
        state["readiness"] = previous
        state["changed_readiness"] = readiness
        controller.save()
        return state
    calibration_start = clock()
    calibration = _calibrate(plan, source, directory, readiness["inputs"])
    state["accounting"]["calibration_minutes"] += max(0, clock() - calibration_start) / 60
    state["calibration"] = calibration
    if not calibration["ready"]:
        state.update(status="paused" if paused else "blocked", blocker="Private grader calibration failed")
        controller.save()
        return state
    state.setdefault("admitted_readiness", readiness)
    state.setdefault("campaign_started_at", clock())
    if not paused:
        state["status"] = "running"
        state.pop("blocker", None)
    state.pop("next_matched_block", None)
    controller.save()
    fixtures = {row["id"]: row for row in plan["fixtures"]}
    harnesses = {row["id"]: row for row in plan["harnesses"]}
    attempts = {row["id"]: row for row in state["attempts"]}
    for slot in plan["schedule"]:
        fixture, harness = fixtures[slot["fixture"]], harnesses[slot["harness"]]
        attempt = attempts.get(slot["id"])
        if attempt and attempt["status"] in TERMINAL:
            continue
        if state["status"] == "paused" and slot["id"] != state["pause"]["slot"]:
            raise ValueError("The next scheduled attempt does not match the quota checkpoint")
        if clock() >= controller.campaign_stop():
            if state["status"] == "paused":
                state["blocker"] = CAMPAIGN_STOP
                controller.save()
            else:
                controller.stop_campaign(attempt)
            return state
        if mode == "live":
            slots = _remaining_block(plan, state)
            started = clock()
            quota = _quota_readiness(plan, slots, clients, clock)
            state["accounting"]["setup_minutes"] += max(0, clock() - started) / 60
            state.setdefault("quota_admissions", []).append({
                "at": quota["observed_at"], "slots": [row["id"] for row in slots], "quota": quota,
            })
            block = next_matched_block(plan, state, clock())
            if state["status"] == "paused" and (not block["time_ready"] or not block["quota"]["ready"]):
                reason = block["quota"]["reason"] if block["time_ready"] else CAMPAIGN_STOP
                state.update(blocker=reason, next_matched_block=block)
                controller.save()
                return state
            if not block["time_ready"]:
                controller.stop_campaign(attempt)
                return state
            if not block["quota"]["ready"]:
                state.update(status="blocked", blocker=block["quota"]["reason"], next_matched_block=block)
                controller.save()
                return state
        if attempt is None:
            attempt = _new_attempt(slot, fixture, harness)
            state["attempts"].append(attempt)
        if mode == "live":
            reservation = quota["providers"][harness["provider"]]
            quota_windows = reservation["windows"]
            if attempt["provider_requests"] == 0:
                attempt["quota_before"] = quota_windows
        controller.save()
        try:
            controller.execute(attempt, directory / slot["id"], fixture, harness)
        except benchmark_codex_agents.AgentReconciliationRequired as exc:
            state.update(status="blocked", blocker=str(exc),
                         native_agent_reconciliation={"request_id": exc.request_id, "slot": slot["id"]})
            controller.save()
            return state
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            if state["status"] == "paused":
                state["blocker"] = str(exc)
                controller.save()
                return state
            if clock() >= controller.campaign_stop():
                attempt["operation_error"] = str(exc)
                controller.stop_campaign(attempt)
                return state
            controller.close_quota_observation(attempt, harness)
            controller.terminate(attempt, str(exc))
        if state["status"] == "paused":
            return state
        if clock() >= controller.campaign_stop() and (next_matched_block(plan, state, clock())
                or attempt["reason"] == CAMPAIGN_STOP):
            controller.stop_campaign(attempt)
            return state
        if state["status"] == "blocked":
            return state
        if attempt["status"] in TERMINAL:
            controller.close_quota_observation(attempt, harness)
            controller.save()
    state["status"] = "finished"
    controller.save()
    return state
