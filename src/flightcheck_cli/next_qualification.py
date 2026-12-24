"""Local qualification plan, explicit execution bindings and verified reuse for Next."""
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import stat
import subprocess


STAGES = ("CHEAP_TESTS", "AUTHORITATIVE_GATES")
IMPACTS = ("bounded", "broad", "uncertain", "transitive", "release")
COVERAGE_ENV = "FLIGHTCHECK_NEXT_COVERAGE"
FIXED_ENV = {"LANG": "C", "LC_ALL": "C", "TZ": "UTC", "PYTHONDONTWRITEBYTECODE": "1"}
OUTCOMES = {"PASSED", "FAILED", "INTERRUPTED", "UNAVAILABLE"}
MAX_REPORT = 16 * 1024 * 1024


def require(condition, message):
    if not condition:
        raise ValueError(message)


def text(value):
    return isinstance(value, str) and bool(value.strip())


def strings(value, label, *, empty=True):
    require(isinstance(value, list) and (empty or value) and all(text(item) for item in value)
            and len(set(value)) == len(value), "Invalid or duplicate " + label)
    return value


def identities(raw):
    require(isinstance(raw, list) and raw, "Declare exact test and assertion identities")
    values = []
    for item in raw:
        require(isinstance(item, dict) and set(item) == {"test", "assertion"}
                and all(text(item[key]) for key in ("test", "assertion")), "Invalid coverage identity")
        values.append((item["test"], item["assertion"]))
    require(len(set(values)) == len(values), "Duplicate coverage identity")
    return [{"test": test, "assertion": assertion} for test, assertion in sorted(values)]


def coverage_keys(proof):
    return {(item["test"], item["assertion"]) for item in proof["identities"]}


def normalize_proof(raw):
    fields = {"identities", "report", "inputs", "runtime_inputs", "environment", "isolation", "arrangement", "reuse", "reuse_reason"}
    require(isinstance(raw, dict) and fields <= set(raw) <= fields | {"requires"}, "Invalid qualification proof declaration")
    covered = identities(raw["identities"])
    require(raw["report"] in ("exit", "json") and (raw["report"] != "exit" or len(covered) == 1),
            "Exit-only qualification proves exactly one declared command-level identity")
    for value in strings(raw["inputs"], "repository inputs", empty=False):
        path = PurePosixPath(value)
        require(value == str(path) and not path.is_absolute() and ".." not in path.parts and ".git" not in path.parts,
                "Repository inputs must be canonical relative paths; '.' denotes the tracked tree")
    for value in strings(raw["runtime_inputs"], "runtime inputs"):
        require(Path(value).is_absolute(), "Runtime inputs must be absolute declared paths")
    for name in strings(raw["environment"], "environment names"):
        require(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) is not None and name not in ("PATH", COVERAGE_ENV)
                and name not in FIXED_ENV and not name.startswith("GIT_"), "Reserved or invalid environment name")
    dependencies = strings(raw.get("requires", []), "check prerequisites")
    require(raw["isolation"] in ("checkout-readonly", "command-managed") and text(raw["arrangement"]),
            "Declare the actual check execution arrangement")
    require(type(raw["reuse"]) is bool and text(raw["reuse_reason"]), "Declare reuse eligibility and rationale")
    require(not raw["reuse"] or (raw["isolation"] == "checkout-readonly" and not dependencies),
            "Ordering-dependent or command-managed isolation checks require separate native executions")
    return {**raw, "identities": covered, "requires": dependencies}


def normalize_plan(raw, inventory):
    require(isinstance(raw, dict) and set(raw) == {"impact", "reason", "affected", "mandatory"}, "Invalid qualification plan")
    require(raw["impact"] in IMPACTS and text(raw["reason"]), "Declare the impact classification and reason")
    affected = strings(raw["affected"], "affected check IDs")
    mandatory = strings(raw["mandatory"], "mandatory check IDs")
    by_id = {check["id"]: check for check in inventory}
    require(set(affected + mandatory) <= by_id.keys(), "Selected check is outside the required inventory")
    positions = {check["id"]: index for index, check in enumerate(inventory)}
    for check in inventory:
        for dependency in check["proof"]["requires"]:
            require(dependency in positions and positions[dependency] < positions[check["id"]]
                    and STAGES.index(by_id[dependency]["stage"]) <= STAGES.index(check["stage"]),
                    "Check prerequisites must precede their dependent check in the inventory and workflow")
    selected = list(dict.fromkeys(affected + mandatory + (list(by_id) if raw["impact"] != "bounded" else [])))
    for identity in selected:
        for dependency in by_id[identity]["proof"]["requires"]:
            if dependency not in selected:
                selected.append(dependency)
    require(selected, "Qualification plan must select at least one required check")
    return {**raw, "selected": selected}


def required_checks(contract):
    if "qualification" not in contract:
        return contract["checks"]
    inventory = {check["id"]: check for check in contract["checks"]}
    return [inventory[identity] for identity in contract["qualification"]["selected"]]


def digest_json(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()


def file_digest(path):
    result = hashlib.sha256()
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), "Missing or non-regular native artifact")
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def directory_digest(path):
    require(path.exists() and not path.is_symlink(), "Declared input is missing or symbolic")
    if path.is_file():
        return digest_json(["file", stat.S_IMODE(path.stat().st_mode), file_digest(path)])
    require(path.is_dir(), "Unsupported declared input type")
    entries = []
    for item in sorted(path.rglob("*")):
        require(not item.is_symlink() and (item.is_file() or item.is_dir()), "Declared input contains symbolic or special files")
        entries.append([item.relative_to(path).as_posix(), stat.S_IMODE(item.stat().st_mode),
                        file_digest(item) if item.is_file() else None])
    return digest_json(["directory", stat.S_IMODE(path.stat().st_mode), entries])


def git(root, *args):
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    result = subprocess.run(["git", "--no-optional-locks", "-C", str(root), *args], env=env,
                            capture_output=True, text=True, timeout=5)
    require(result.returncode == 0, "Qualification Git observation unavailable")
    return result.stdout.rstrip("\n")


def candidate_observation(root):
    return {"commit": git(root, "rev-parse", "HEAD"),
            "clean": not bool(git(root, "status", "--porcelain=v1", "--untracked-files=all"))}


def execution_environment(check):
    env = {"PATH": os.environ.get("PATH", os.defpath), **FIXED_ENV}
    for name in check["proof"]["environment"]:
        if name in os.environ:
            env[name] = os.environ[name]
    return env


def binding(check, root, *, env=None, cache=None):
    """Hash only declared effective inputs; the verified clean checkout is a separate guard."""
    env = execution_environment(check) if env is None else env
    command = check["command"]
    executable = command[0]
    if "/" in executable:
        executable = os.path.abspath(root / executable)
    else:
        search_path = os.pathsep.join(str(root / entry) for entry in env["PATH"].split(os.pathsep))
        executable = shutil.which(executable, path=search_path)
    require(executable is not None, "Declared native executable is unavailable")
    return _binding(check, root, str(executable), digest_json(env), cache)


def recorded_executable(check, root, recorded):
    """Check invocation identity without searching the observer's command path."""
    invoked = recorded["executable"]
    command = check["command"][0]
    require(text(invoked) and os.path.isabs(invoked), "Missing absolute native invocation")
    if "/" in command:
        require(invoked == os.path.abspath(root / command), "Native invocation differs from the declared path")
    else:
        require(os.path.basename(invoked) == command, "Native invocation differs from the declared command")
    return invoked


def _binding(check, root, invoked, environment_digest, cache):
    """Shared measurement of checkout inputs, runtime and execution semantics."""
    proof = check["proof"]
    cache = {} if cache is None else cache
    inputs = {}
    for declared in proof["inputs"]:
        path = root / declared
        if declared == ".":
            if ("tree", root) not in cache:
                cache[("tree", root)] = git(root, "rev-parse", "HEAD^{tree}")
            inputs[declared] = cache[("tree", root)]
        else:
            require(path.resolve() == path and root in path.parents, "Repository input traverses a symbolic link")
            if path not in cache:
                cache[path] = directory_digest(path)
            inputs[declared] = cache[path]
    require(os.access(invoked, os.X_OK), "Declared native executable is unavailable")
    resolved = Path(invoked).resolve(strict=True)
    runtime_inputs = {}
    for declared in [str(resolved), *proof["runtime_inputs"]]:
        path = Path(declared).resolve(strict=True)
        if path not in cache:
            cache[path] = directory_digest(path)
        runtime_inputs[declared] = {"resolved": str(path), "digest": cache[path]}
    semantics = {"command": check["command"], "timeout_seconds": check["timeout_seconds"], "proof": proof, "checkout": str(root)}
    facts = {"semantics": digest_json(semantics), "inputs": inputs,
             "runtime": digest_json({"system": platform.system(), "release": platform.release(), "machine": platform.machine(),
                                     "executable": invoked, "files": runtime_inputs}),
             "environment": environment_digest, "executable": invoked}
    return {**facts, "key": digest_json(facts)}


def artifact_paths(directory, identity):
    require(isinstance(identity, str) and re.fullmatch(r"[a-f0-9-]{36}", identity) is not None, "Invalid native attempt identity")
    base = directory / ("check-" + identity)
    return {"log": base.with_suffix(".log"), "report": base.with_suffix(".coverage.json"), "receipt": base.with_suffix(".receipt.json")}


def read_json(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), "Native report is not a regular file")
        raw = stream.read(MAX_REPORT + 1)
    require(len(raw) <= MAX_REPORT, "Native report is oversized")
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def report_coverage(path, proof):
    value, digest = read_json(path)
    require(isinstance(value, dict) and set(value) == {"schema", "results"} and value["schema"] == 1
            and isinstance(value["results"], list), "Malformed native coverage report")
    raw = []
    for result in value["results"]:
        require(isinstance(result, dict) and set(result) == {"test", "assertion", "outcome"}
                and result["outcome"] == "PASSED", "Native report contains an unavailable or failed assertion")
        raw.append({"test": result["test"], "assertion": result["assertion"]})
    observed = identities(raw)
    require(observed == proof["identities"], "Native report does not cover the exact declared assertions")
    return observed, digest


def verified_receipt(directory, attempt, check):
    paths = artifact_paths(directory, attempt["id"])
    receipt, receipt_hash = read_json(paths["receipt"])
    fields = {"schema", "attempt_id", "binding", "before", "after", "checkout_before", "checkout_after", "exit_code",
              "outcome", "coverage", "reason", "report_digest", "log_digest", "elapsed_seconds"}
    require(isinstance(receipt, dict) and set(receipt) == fields and receipt["schema"] == 1 and receipt["attempt_id"] == attempt["id"]
            and receipt["outcome"] in OUTCOMES and receipt["binding"] == attempt["binding"], "Native receipt identity or binding mismatch")
    require(type(receipt["elapsed_seconds"]) in (int, float) and math.isfinite(receipt["elapsed_seconds"]) and receipt["elapsed_seconds"] >= 0
            and (receipt["exit_code"] is None or type(receipt["exit_code"]) is int) and isinstance(receipt["coverage"], list)
            and (receipt["reason"] is None or isinstance(receipt["reason"], str)), "Malformed native result metadata")
    if attempt.get("receipt_digest") is not None:
        require(receipt_hash == attempt["receipt_digest"], "Native receipt was modified")
        require(receipt["outcome"] == attempt["outcome"] and receipt["exit_code"] == attempt["exit_code"],
                "Recorded outcome differs from the native receipt")
        require(attempt.get("coverage_count") == len(receipt["coverage"]) and attempt.get("coverage_digest") == digest_json(receipt["coverage"]),
                "Native coverage record changed")
    require(receipt.get("log_digest") == file_digest(paths["log"]), "Native log is missing or damaged")
    report_hash = receipt.get("report_digest")
    if report_hash is not None and receipt["outcome"] != "PASSED":
        require(report_hash == file_digest(paths["report"]), "Native coverage artifact is damaged")
    if receipt["outcome"] == "PASSED":
        observed = {"commit": attempt["candidate"]["commit"], "clean": True}
        require(receipt.get("exit_code") == 0 and receipt.get("before") == attempt["binding"] and receipt.get("after") == attempt["binding"]
                and receipt.get("checkout_before") == observed and receipt.get("checkout_after") == observed,
                "Native pass lacks exact execution and candidate binding")
        coverage = check["proof"]["identities"]
        if check["proof"]["report"] == "json":
            actual_coverage, actual_digest = report_coverage(paths["report"], check["proof"])
            require(report_hash == actual_digest and actual_coverage == coverage, "Native coverage is incomplete or damaged")
        require(receipt.get("coverage") == coverage, "Native coverage does not match the captured requirement")
    return receipt, receipt_hash


def check_by_id(state, identity):
    check = next((item for item in state["contract"]["checks"] if item["id"] == identity), None)
    require(check is not None, "Unknown check identity in qualification record")
    return check


def unresolved_findings(state):
    latest = {review["phase"]: review for review in state["reviews"]}
    return any(review["verdict"] == "REVISE" or (review["verdict"] == "APPROVE_WITH_OBSERVATIONS" and not review.get("owner_decision"))
               for review in latest.values())


def superseded(state, source, check):
    attempts = state["attempts"]
    start = next(index for index, attempt in enumerate(attempts) if attempt["id"] == source["id"])
    tests = {test for test, _ in coverage_keys(check["proof"])}
    return any(attempt["outcome"] in ("FAILED", "INTERRUPTED", "UNAVAILABLE") and
               tests & {test for test, _ in coverage_keys(check_by_id(state, attempt["check_id"])["proof"])}
               for attempt in attempts[start + 1:])


def reuse_decision(state, directory, check, current):
    if not check["proof"]["reuse"]:
        return None, "Separate native execution required by the captured declaration"
    if unresolved_findings(state):
        return None, "Unresolved independent review judgment prevents reuse"
    attempts = [attempt for attempt in state["attempts"] if attempt.get("execution") == "native"
                and attempt.get("binding") == current
                and check_by_id(state, attempt["check_id"])["proof"]["reuse"]]
    if attempts:
        source = attempts[-1]
        if source["outcome"] != "PASSED" or superseded(state, source, check):
            return None, "A more recent overlapping failure or interruption prevents reuse"
        try:
            require(source.get("receipt_digest"), "Original native receipt digest is missing")
            verified_receipt(directory, source, check)
        except (ValueError, OSError, TypeError, KeyError):
            return None, "Equivalent native result is missing, damaged or incomplete; rerun required"
        return source, "Verified intact pass has identical declared coverage, inputs, runtime and execution semantics"
    previous = next((attempt for attempt in reversed(state["attempts"]) if attempt.get("execution") == "native"
                     and attempt["check_id"] == check["id"]), None)
    if previous and previous.get("binding"):
        changed = [field for field in ("inputs", "runtime", "environment", "semantics") if previous["binding"].get(field) != current[field]]
        return None, "Effective " + ", ".join(changed) + " changed; rerun required" if changed else "No eligible intact native result for reuse"
    return None, "No equivalent verified native execution exists"


def current_problem(state, directory, root):
    """Authoritative operations require an equivalent effective execution environment."""
    return _pass_problem(state, directory, root, observing=False)


def observation_problem(state, directory, root):
    """Check the producer's evidence without qualifying an execution in the reader."""
    return _pass_problem(state, directory, root, observing=True)


def _pass_problem(state, directory, root, *, observing):
    if not state["candidate"]:
        return None
    native = {attempt["id"]: attempt for attempt in state["attempts"] if attempt.get("execution") == "native"}
    latest = {attempt["check_id"]: attempt for attempt in state["attempts"] if attempt["candidate"] == state["candidate"]}
    cache = {}
    verified_sources = set()
    for check in required_checks(state["contract"]):
        attempt = latest.get(check["id"])
        if not attempt or attempt["outcome"] != "PASSED":
            continue
        try:
            expected = check["proof"]["identities"]
            require(attempt.get("coverage_count") == len(expected) and attempt.get("coverage_digest") == digest_json(expected),
                    "Current qualification identities are incomplete")
            source = native[attempt.get("source_attempt", attempt["id"])]
            require(source["outcome"] == "PASSED" and source.get("receipt_digest") and source["binding"] == attempt["binding"],
                    "Current result lacks a matching native pass")
            if source["id"] not in verified_sources:
                require(not superseded(state, source, check), "A later failure or interruption supersedes the native pass")
                verified_receipt(directory, source, check)
                verified_sources.add(source["id"])
            if observing:
                # The receipt anchors the actual invocation and opaque environment
                # digest. All observable inputs, including the platform, remain live.
                recorded = source["binding"]
                invoked = recorded_executable(check, root, recorded)
                environment = recorded["environment"]
                require(isinstance(environment, str) and re.fullmatch(r"[0-9a-f]{64}", environment),
                        "Invalid recorded execution environment digest")
                effective = _binding(check, root, invoked, environment, cache)
            else:
                effective = binding(check, root, cache=cache)
            require(attempt["binding"] == effective, "Effective qualification inputs or runtime changed")
        except (ValueError, OSError, TypeError, KeyError, subprocess.TimeoutExpired) as error:
            return "Current qualification requires renewal for " + check["id"] + ": " + str(error)
    return None


def plan_summary(state):
    contract = state["contract"]
    plan = contract["qualification"]
    latest = {attempt["check_id"]: attempt for attempt in state["attempts"] if attempt["candidate"] == state["candidate"]}
    native = {attempt["id"]: attempt for attempt in state["attempts"] if attempt.get("execution") == "native"}
    rows = []
    required_identities = set()
    covered_identities = set()
    equivalent_seconds = 0
    for check in required_checks(contract):
        attempt = latest.get(check["id"], {})
        keys = coverage_keys(check["proof"])
        required_identities.update(keys)
        if attempt.get("outcome") == "PASSED":
            covered_identities.update(keys)
        if attempt.get("execution") == "reused":
            equivalent_seconds += native[attempt["source_attempt"]]["elapsed_seconds"]
        receipt_id = attempt.get("source_attempt")
        if attempt.get("receipt_digest"):
            receipt_id = attempt["id"]
        rows.append({"id": check["id"], "stage": check["stage"], "identities": len(check["proof"]["identities"]),
                     "outcome": attempt.get("outcome", "PENDING"), "execution": attempt.get("execution"),
                     "attempt_id": attempt.get("id"), "source_attempt": attempt.get("source_attempt"),
                     "native_receipt": "check-" + receipt_id + ".receipt.json" if receipt_id else None,
                     "reason": attempt.get("decision"),
                     "native_reason": attempt.get("native_reason")})
    complete = bool(state["candidate"]) and all(row["outcome"] == "PASSED" for row in rows)
    full = len(rows) == len(contract["checks"])
    return {"impact": plan["impact"], "reason": plan["reason"], "affected": plan["affected"], "mandatory": plan["mandatory"],
            "inventory": [item["id"] for item in contract["checks"]], "obligations": rows, "required_complete": complete,
            "comprehensive_complete": full and complete, "reused_obligations": sum(row["execution"] == "reused" for row in rows),
            "required_identities": len(required_identities), "covered_identities": len(covered_identities),
            "observed_equivalent_native_seconds": equivalent_seconds,
            "native_attempts": sum(item.get("execution") == "native" for item in state["attempts"])}
