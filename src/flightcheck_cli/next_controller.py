"""Phase 1 local controller. No installation, provider or legacy state access."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from urllib.parse import urlsplit

from . import next_qualification as qualification
from . import next_review as signed_review


SCHEMA = 1
STAGES = (
    "PLAN", "UI_APPROVAL", "IMPLEMENT", "CHEAP_TESTS", "EARLY_CODE",
    "AUTHORITATIVE_GATES", "EVIDENCE_REVIEW", "FINAL_VERDICT", "PR_MERGE",
)
POLICIES = ("essential", "standard", "high-assurance")


class Blocked(Exception):
    """An unsupported or unsafe controller operation."""


class EngineeringSessionBlocked(Blocked):
    """The caller lacks the current engineering assignment."""


def require(condition, message):
    if not condition:
        raise Blocked(message)


def now():
    return datetime.now(timezone.utc).isoformat()


def native_environment():
    return {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}


def git(root, *args):
    # Inherited Git environment must not redirect checkout verification.
    command = ["git", "--no-optional-locks", "-C", str(root), *args]
    result = subprocess.run(command, env=native_environment(), capture_output=True, text=True, timeout=5)
    require(result.returncode == 0, "Git checkout verification failed: " + result.stderr.strip())
    return result.stdout.rstrip("\n")


def checkout_identity(root):
    paths = git(root, "rev-parse", "--path-format=absolute", "--show-toplevel", "--absolute-git-dir", "--git-common-dir").split("\n")
    if len(paths) != 3:  # Preserve exact paths containing embedded newlines.
        paths = [git(root, "rev-parse", "--show-toplevel"), git(root, "rev-parse", "--absolute-git-dir"),
                 git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")]
    top, git_path, common_path = map(lambda value: Path(value).resolve(), paths)
    require(top == root, "Use the exact repository checkout root")
    git_dir, common = git_path, common_path
    branch = git(root, "symbolic-ref", "--short", "HEAD")
    admin = git_dir.stat()
    shared = common.stat()
    return {"root": str(root), "git_dir": str(git_dir), "common_dir": str(common),
            "git_identity": [admin.st_dev, admin.st_ino],
            "common_identity": [shared.st_dev, shared.st_ino], "branch": branch,
            "origin": git(root, "remote", "get-url", "origin")}


def observation(root, expected_branch=None):
    # Porcelain v2 provides the commit, branch and dirty records in one native query.
    lines = git(root, "status", "--porcelain=v2", "--branch", "--untracked-files=all").splitlines()
    commit = next((line[len("# branch.oid "):] for line in lines if line.startswith("# branch.oid ")), "")
    branch = next((line[len("# branch.head "):] for line in lines if line.startswith("# branch.head ")), "")
    require(len(commit) in (40, 64) and all(character in "0123456789abcdef" for character in commit),
            "Git checkout commit is unavailable")
    require(expected_branch is None or branch == expected_branch, "Checkout identity changed")
    return {"commit": commit, "clean": all(line.startswith("# ") for line in lines)}


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def card_context_from(value):
    require(isinstance(value, dict) and set(value) <= {"issue", "parent_flight_id"}, "Invalid card context")
    issue = value.get("issue")
    if issue is not None:
        require(nonempty(issue), "Issue destination must be a URL")
        parsed = urlsplit(issue)
        parts = parsed.path.strip("/").split("/")
        require(parsed.scheme == "https" and parsed.netloc == "github.com" and not parsed.query and not parsed.fragment
                and len(parts) == 4 and all(parts[:2]) and parts[2] == "issues" and parts[3].isascii()
                and parts[3].isdecimal() and int(parts[3]) > 0 and parts[3] == str(int(parts[3]))
                and issue == "https://github.com/" + "/".join(parts), "Use a canonical credential-free GitHub issue URL")
    parent = value.get("parent_flight_id")
    if parent is not None:
        try:
            require(isinstance(parent, str) and str(uuid.UUID(parent)) == parent, "Invalid parent flight identity")
        except (ValueError, AttributeError):
            raise Blocked("Invalid parent flight identity") from None
    return dict(value)


def contract_from(raw):
    """Validate and normalize the explicitly captured owner/project contract."""
    require(isinstance(raw, dict), "Contract must be a JSON object")
    allowed = {"title", "scope", "acceptance", "owner_reference", "policy", "independent_code", "detailed_evidence", "evidence_review",
               "ui", "material_risk", "risk_reason", "checks", "checkout_branch",
               "cheap_skip_reason", "authoritative_skip_reason", "card_context", "qualification", "authority"}
    require(not (set(raw) - allowed), "Unknown contract keys")
    policy = raw.get("policy", "standard")
    require(policy in POLICIES, "Unknown policy")
    require(nonempty(raw.get("title")), "Contract needs a title")
    require(nonempty(raw.get("scope")) and nonempty(raw.get("owner_reference")), "Record scope and owner authority reference")
    acceptance = raw.get("acceptance")
    require(isinstance(acceptance, list) and acceptance and all(nonempty(item) for item in acceptance),
            "Record project acceptance criteria")
    require(nonempty(raw.get("checkout_branch")), "Contract needs an authorized checkout_branch")
    for key in ("independent_code", "detailed_evidence", "evidence_review", "material_risk"):
        require(key not in raw or type(raw[key]) is bool, key + " must be boolean")
    code = raw.get("independent_code", policy != "essential")
    detailed = raw.get("detailed_evidence", False)
    evidence = raw.get("evidence_review", False)
    require(policy == "essential" or code, "Standard and High Assurance require CODE policy")
    require(policy == "high-assurance" or not (detailed or evidence),
            "Detailed collection and EVIDENCE review are High Assurance options")
    require(not evidence or detailed, "EVIDENCE review requires detailed collection")
    require(type(raw.get("material_risk")) is bool and nonempty(raw.get("risk_reason")),
            "Record material risk and its reason")
    ui = raw.get("ui")
    require(isinstance(ui, dict) and type(ui.get("applicable")) is bool,
            "Declare UI applicability")
    required_ui_keys = {"applicable", "surface" if ui["applicable"] else "reason"}
    require(set(ui) == required_ui_keys and all(nonempty(ui[key]) for key in required_ui_keys - {"applicable"}),
            "Declare the UI surface or explain why UI approval is inapplicable")
    checks = raw.get("checks")
    require(isinstance(checks, list) and checks, "At least one project check is required")
    normalized = []
    for check in checks:
        require(isinstance(check, dict) and set(check) <= {"id", "stage", "command", "timeout_seconds", "proof"},
                "Invalid check definition")
        require(nonempty(check.get("id")) and check["id"] not in [item["id"] for item in normalized],
                "Check IDs must be nonempty and unique")
        require(check.get("stage") in ("CHEAP_TESTS", "AUTHORITATIVE_GATES"), "Invalid check stage")
        command = check.get("command")
        require(isinstance(command, list) and command and all(nonempty(arg) for arg in command),
                "Check command must be a nonempty argument array")
        timeout = check.get("timeout_seconds", 60)
        require(type(timeout) is int and 0 < timeout <= 3600, "Invalid check timeout")
        item = dict(check, timeout_seconds=timeout)
        if "qualification" in raw:
            item["proof"] = qualification.normalize_proof(check.get("proof"))
        else:
            require("proof" not in check, "A proof declaration requires a qualification plan")
        normalized.append(item)
    normalized_contract = dict(raw, policy=policy, independent_code=code, detailed_evidence=detailed,
                               evidence_review=evidence, checks=normalized)
    if "qualification" in raw:
        normalized_contract["qualification"] = qualification.normalize_plan(raw["qualification"], normalized)
    for stage, key in (("CHEAP_TESTS", "cheap_skip_reason"),
                       ("AUTHORITATIVE_GATES", "authoritative_skip_reason")):
        if not any(check["stage"] == stage for check in qualification.required_checks(normalized_contract)):
            require(nonempty(raw.get(key)), "Explain the inapplicable " + stage + " stage")
        elif key in raw:
            raise Blocked("Cannot skip a stage with required checks")
    if "card_context" in raw:
        normalized_contract["card_context"] = card_context_from(raw["card_context"])
    if "authority" in raw:
        normalized_contract["authority"] = signed_review.normalize_authority(raw, normalized_contract)
    return normalized_contract


@contextmanager
def locked(path, nonblocking=False):
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        flags = fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0)
        try:
            fcntl.flock(fd, flags)
        except BlockingIOError:
            raise Blocked("A native check is already running; resume after it finishes") from None
        yield fd
    finally:
        os.close(fd)


def atomic_write(path, state):
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(state, output, indent=2, sort_keys=True, allow_nan=False)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)


def event(state, kind, **detail):
    state["revision"] += 1
    state["history"].append({"revision": state["revision"], "at": now(), "kind": kind, **detail})


def invalidate(state, reason):
    old = state["candidate"]
    state["candidate"] = None
    state["work_revision"] += 1
    state["implementation"] = None
    state["result"] = None
    if state["contract"]["ui"]["applicable"]:
        state["stage"] = "UI_APPROVAL"
        state["prototype"] = None
        state["ui_decision"] = None
    else:
        state["stage"] = "IMPLEMENT"
    event(state, "candidate_invalidated", candidate=old, reason=reason, stage=state["stage"])


def current_attempt(state, check_id):
    return next((attempt for attempt in reversed(state["attempts"])
                 if attempt["check_id"] == check_id and attempt["candidate"] == state["candidate"]), None)


def current_review(state, phase):
    return next((review for review in reversed(state["reviews"])
                 if review["phase"] == phase and review["candidate"] == state["candidate"]), None)


def review_role(state, phase):
    if phase == "early":
        return "CODE"
    if state["contract"]["evidence_review"]:
        return "EVIDENCE"
    return "CODE" if state["contract"]["independent_code"] else None


def stage_skips(contract):
    return {"UI_APPROVAL": None if contract["ui"]["applicable"] else contract["ui"].get("reason"),
            "CHEAP_TESTS": contract.get("cheap_skip_reason"),
            "EARLY_CODE": None if contract["independent_code"] and contract["material_risk"] else
            (contract["risk_reason"] if contract["independent_code"] else "Independent CODE optional and disabled"),
            "AUTHORITATIVE_GATES": contract.get("authoritative_skip_reason"),
            "EVIDENCE_REVIEW": None if contract["evidence_review"] else "EVIDENCE review disabled by captured policy"}


def check_block(state):
    for check in qualification.required_checks(state["contract"]):
        if check["stage"] == state["stage"]:
            attempt = current_attempt(state, check["id"])
            if not attempt or attempt["outcome"] != "PASSED":
                return "Run required check " + check["id"] + " (" + (attempt["outcome"] if attempt else "PENDING") + ")"
    return None


def review_block(state, phase):
    review = current_review(state, phase)
    if review and review["verdict"] == "REVISE":
        return "Repair required before renewing the candidate judgment"
    if not review or review["verdict"] not in ("APPROVE", "APPROVE_WITH_OBSERVATIONS"):
        return "Record current " + review_role(state, phase) + " " + phase + " judgment"
    if review["verdict"] == "APPROVE_WITH_OBSERVATIONS" and not review.get("owner_decision"):
        return "Record owner acceptance of current review observations"
    return None


def prerequisite(state, observed):
    stage = state["stage"]
    if stage == "PLAN" and not state["plan"]:
        return "Record completed Plan"
    if stage == "UI_APPROVAL" and not state["ui_decision"]:
        return "Record prototype/loading checks and owner UI approval or waiver"
    if stage == "IMPLEMENT":
        if not state["implementation"]:
            return "Record implementation completion"
        if not observed["clean"]:
            return "Commit the exact candidate on the authorized branch"
    if stage in ("CHEAP_TESTS", "AUTHORITATIVE_GATES"):
        return check_block(state)
    if stage == "EARLY_CODE":
        return review_block(state, "early")
    if stage == "EVIDENCE_REVIEW":
        return review_block(state, "final")
    if stage == "FINAL_VERDICT" and review_role(state, "final"):
        return review_block(state, "final")
    if stage == "PR_MERGE":
        return "Delivery/cleanup require separate authorization and a later-phase controller"
    return None


def next_action(state, block):
    """A small adapter-facing action contract independent of UI wording."""
    stage = state["stage"]
    if any(attempt["outcome"] == "RUNNING" for attempt in state["attempts"]):
        return {"command": "resume"}
    if block is None:
        return {"command": "next"}
    if stage == "PLAN":
        return {"command": "progress", "kind": "plan"}
    if stage == "UI_APPROVAL":
        return {"command": "progress", "kind": "ui-approve" if state["prototype"] else "prototype",
                "owner_decision_required": bool(state["prototype"]), "surface": state["ui_surface"]}
    if stage == "IMPLEMENT":
        return {"command": "progress", "kind": "implemented"} if not state["implementation"] else {"command": None, "action": "commit-candidate"}
    if stage in ("CHEAP_TESTS", "AUTHORITATIVE_GATES"):
        for check in qualification.required_checks(state["contract"]):
            attempt = current_attempt(state, check["id"])
            dependencies = [current_attempt(state, identity) for identity in check.get("proof", {}).get("requires", [])]
            if check["stage"] == stage and (not attempt or attempt["outcome"] != "PASSED") and all(
                    dependency and dependency["outcome"] == "PASSED" for dependency in dependencies):
                return {"command": "check", "id": check["id"]}
    if stage in ("EARLY_CODE", "EVIDENCE_REVIEW", "FINAL_VERDICT"):
        phase = "early" if stage == "EARLY_CODE" else "final"
        review = current_review(state, phase)
        if review and review["verdict"] == "REVISE":
            return {"command": "progress", "kind": "repair"}
        if review and review["verdict"] == "APPROVE_WITH_OBSERVATIONS":
            return {"command": "progress", "kind": "accept-observations", "owner_decision_required": True}
        return {"command": "review", "role": review_role(state, phase), "phase": phase}
    return {"command": None, "action": "await-delivery-authority", "owner_decision_required": True}


class Controller:
    def __init__(self, checkout, directory, engineer=None):
        self.root = Path(checkout).resolve(strict=True)
        self.directory = Path(directory).resolve()
        self.engineer = engineer
        require(self.directory != self.root and self.root not in self.directory.parents,
                "Use a private state directory outside the checkout")
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = self.directory.stat()
        require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) & 0o077 == 0,
                "State directory must be private and owned by the current user (mode 0700)")
        key = hashlib.sha256(os.fsencode(self.root)).hexdigest()
        self.path = self.directory / (key + ".json")
        self.lock = self.directory / (key + ".lock")
        self.run_lock = self.directory / (key + ".run.lock")

    def load(self):
        require(self.path.is_file(), "No flight registered for this checkout in the selected Registry")
        with self.path.open(encoding="utf-8") as stream:
            state = json.load(stream)
        require(isinstance(state, dict) and state.get("schema") == SCHEMA, "Unsupported flight record schema")
        require({"flight_id", "revision", "work_revision", "checkout", "base", "contract", "stage",
                 "plan", "prototype", "ui_surface", "ui_decision", "implementation", "candidate",
                 "attempts", "reviews", "result", "requests", "history"} <= state.keys()
                and state["stage"] in STAGES, "Incomplete flight record; recover the private record before proceeding")
        if "authority" in state["contract"]:
            require(isinstance(state.get("decision_admissions"), list) and isinstance(state.get("findings"), dict),
                    "Incomplete signed decision record")
        return state

    def ensure_engineer(self, state):
        if state.get("lifecycle"):
            raise EngineeringSessionBlocked("Flight has a landing preparation; reconcile its lifecycle separately")
        sessions = signed_review.engineering_sessions(state)
        if not sessions and self.engineer is not None:
            raise EngineeringSessionBlocked("Adapter requires a signed owner authority contract")
        if sessions and self.engineer != sessions[-1]:
            raise EngineeringSessionBlocked("Adapter requires the current owner-authorized engineering session")

    def verify(self, state, flight=None):
        require(flight is None or flight == state["flight_id"], "Wrong flight identity")
        require(checkout_identity(self.root) == state["checkout"], "Checkout identity changed")
        git(self.root, "merge-base", "--is-ancestor", state["base"], "HEAD")
        return observation(self.root, state["checkout"]["branch"])

    def candidate_problem(self, state, observed):
        return self._candidate_problem(state, observed, qualification.current_problem)

    def observation_problem(self, state, observed):
        """Only for passive card reads. Never use to reconcile or authorize work."""
        return self._candidate_problem(state, observed, qualification.observation_problem)

    def _candidate_problem(self, state, observed, qualification_problem):
        candidate = state["candidate"]
        if candidate and (not observed["clean"] or candidate["commit"] != observed["commit"]):
            return "Checkout differs from frozen candidate"
        problem = signed_review.authority_problem(state, self.directory)
        if problem:
            return problem
        if "qualification" in state["contract"]:
            return qualification_problem(state, self.directory, self.root)
        if candidate:
            for check in state["contract"]["checks"]:
                attempt = current_attempt(state, check["id"])
                if attempt and attempt["outcome"] == "PASSED" and not (self.directory / attempt["log"]).is_file():
                    return "Current native check log is missing: " + check["id"]
        return None

    def reconcile(self, state, observed):
        problem = self.candidate_problem(state, observed)
        if problem:
            invalidate(state, problem)
            atomic_write(self.path, state)

    def summary(self, state, observed, replayed=False, *, details=True):
        checks = []
        current_attempts = 0
        for check in qualification.required_checks(state["contract"]):
            attempt = current_attempt(state, check["id"])
            if attempt:
                current_attempts += 1
            checks.append({"id": check["id"], "stage": check["stage"],
                           "outcome": attempt["outcome"] if attempt else "PENDING"})
        block = prerequisite(state, observed)
        final = current_review(state, "final")
        early = current_review(state, "early")
        qualified = state["candidate"] is not None and all(check["outcome"] == "PASSED" for check in checks)
        result = {"ok": True, "flight_id": state["flight_id"], "title": state["contract"]["title"],
                "revision": state["revision"],
                "work_revision": state["work_revision"], "stage": state["stage"],
                "policy": state["contract"]["policy"], "candidate": state["candidate"],
                "review_policy": {key: state["contract"][key] for key in ("independent_code", "detailed_evidence", "evidence_review")},
                "checkout": observed, "ui_surface": state["ui_surface"],
                "ui_decision": state["ui_decision"], "checks": checks,
                "qualification": "CHECKS_PASSED" if qualified else "PENDING",
                "early_judgment": early["verdict"] if early else None,
                "final_judgment": final["verdict"] if final else None, "result": state["result"],
                "historical_attempts": len(state["attempts"]) - current_attempts,
                "historical_reviews": len(state["reviews"]) - int(early is not None) - int(final is not None),
                "next": "next" if block is None else "blocked", "next_action": next_action(state, block),
                "reason": block, "replayed": replayed}
        if details and "qualification" in state["contract"]:
            result["qualification_plan"] = qualification.plan_summary(state)
        if details and "authority" in state["contract"]:
            result["engineering_session"] = signed_review.engineering_sessions(state)[-1]
            result["review_provenance"] = {"early": early.get("provenance") if early else None,
                                           "final": final.get("provenance") if final else None}
            result["open_findings"] = sum(item["status"] == "open" for item in state["findings"].values())
            result["open_finding_summaries"] = [{key: item[key] for key in ("id", "severity", "summary", "paths")}
                                                 for item in state["findings"].values() if item["status"] == "open"]
        return result

    def start(self, raw):
        contract = contract_from(raw)
        with locked(self.lock):
            if self.path.exists():
                state = self.load()
                self.ensure_engineer(state)
                observed = self.verify(state)
                require(state["contract"] == contract, "Checkout already has a flight with a different contract")
                self.reconcile(state, observed)
                return self.summary(state, observed, replayed=True)
            checkout = checkout_identity(self.root)
            require(checkout["branch"] == contract["checkout_branch"], "Wrong authorized branch")
            require(checkout["branch"] not in ("main", "master"), "Use a dedicated development branch")
            observed = observation(self.root, checkout["branch"])
            require(observed["clean"], "Start requires a clean checkout")
            state = {"schema": SCHEMA, "flight_id": str(uuid.uuid4()), "revision": 0,
                     "work_revision": 0, "checkout": checkout, "base": observed["commit"],
                     "contract": contract, "stage": "PLAN", "plan": None, "prototype": None,
                     "ui_surface": contract["ui"].get("surface"), "ui_decision": None,
                     "implementation": None, "candidate": None, "attempts": [], "reviews": [],
                     "result": None, "requests": {}, "history": []}
            if "authority" in contract:
                state.update(decision_admissions=[], findings={})
            self.ensure_engineer(state)
            event(state, "started", contract=contract)
            atomic_write(self.path, state)
            return self.summary(state, observed)

    def status(self, flight=None, resume=False):
        with locked(self.lock):
            state = self.load()
            self.ensure_engineer(state)
            observed = self.verify(state, flight)
            self.reconcile(state, observed)
            if resume:
                try:
                    with locked(self.run_lock, nonblocking=True):
                        revision = state["revision"]
                        for attempt in state["attempts"]:
                            if attempt["outcome"] == "RUNNING":
                                if attempt.get("execution") == "native":
                                    self.finish_qualification_attempt(state, attempt)
                                else:
                                    attempt["outcome"] = "INTERRUPTED"
                                    event(state, "check_interrupted", attempt_id=attempt["id"])
                        if state["revision"] != revision:
                            self.reconcile(state, observed)
                            atomic_write(self.path, state)
                except Blocked:
                    pass  # A live check owns the execution lease.
                for temporary in self.directory.glob(self.path.name + ".tmp-*"):
                    temporary.unlink()
            return self.summary(state, observed)

    def prepare(self, state, request_id, expected, operation, payload):
        require(nonempty(request_id), "A request ID is required")
        request = {"operation": operation, "payload": payload, "expected": expected}
        if request_id in state["requests"]:
            require(state["requests"][request_id] == request, "Request ID was used for different input")
            return False
        require(state["revision"] == expected, "Stale state revision; query status and retry with a new request ID")
        state["requests"][request_id] = request
        return True

    def mutate(self, args, operation, payload):
        with locked(self.lock):
            state = self.load()
            self.ensure_engineer(state)
            observed = self.verify(state, args.flight)
            self.reconcile(state, observed)
            if not self.prepare(state, args.request_id, args.expected_revision, operation, payload):
                return self.summary(state, observed, replayed=True)
            require(not any(attempt["outcome"] == "RUNNING" for attempt in state["attempts"]),
                    "A native check is running or interrupted; resume before changing workflow state")
            if operation == "next":
                self.advance(state, observed)
            elif operation == "review":
                self.record_review(state, **payload)
            else:
                self.progress(state, **payload)
            atomic_write(self.path, state)
            return self.summary(state, observed)

    def progress(self, state, kind, reference, surface, provenance=None):
        require(nonempty(reference), "A decision or progress reference is required")
        stage = state["stage"]
        if "authority" in state["contract"] and kind in ("ui-approve", "ui-waive", "accept-observations"):
            require(provenance and provenance.get("role") == "OWNER", "A signed current owner decision is required")
        if kind == "plan":
            require(stage == "PLAN", "Plan can only be completed in PLAN")
            state["plan"] = reference
        elif kind == "prototype":
            require(stage == "UI_APPROVAL" and surface == state["ui_surface"], "Prototype needs current UI surface")
            state["prototype"] = {"surface": surface, "reference": reference}
            state["ui_decision"] = None
        elif kind in ("ui-approve", "ui-waive"):
            require(stage == "UI_APPROVAL" and surface == state["ui_surface"], "Decision needs current UI surface")
            require(state["prototype"] is not None, "Record working prototype and loading checks first")
            state["ui_decision"] = {"surface": surface, "kind": kind, "reference": reference}
            if provenance:
                state["ui_decision"]["provenance"] = provenance
        elif kind == "implemented":
            require(stage == "IMPLEMENT", "Implementation completion requires IMPLEMENT")
            state["implementation"] = reference
        elif kind == "surface-change":
            require(stage != "PLAN" and state["contract"]["ui"]["applicable"] and nonempty(surface)
                    and surface != state["ui_surface"], "Declare a different applicable UI surface")
            invalidate(state, reference)
            state["ui_surface"] = surface
        elif kind == "repair":
            require(stage in STAGES[3:], "Repair requires an existing qualification candidate")
            invalidate(state, reference)
        elif kind == "accept-observations":
            require(stage in ("EARLY_CODE", "EVIDENCE_REVIEW", "FINAL_VERDICT"), "No applicable review stage")
            review = current_review(state, "early" if stage == "EARLY_CODE" else "final")
            require(review and review["verdict"] == "APPROVE_WITH_OBSERVATIONS", "No current observations to accept")
            review["owner_decision"] = reference
            if provenance:
                review["owner_provenance"] = provenance
        elif kind != "note":
            raise Blocked("Unknown progress event")
        event(state, "progress", action=kind, reference=reference, surface=surface, **({"provenance": provenance} if provenance else {}))

    def record_review(self, state, role, verdict, reference, provenance=None):
        stage = state["stage"]
        require(stage in ("EARLY_CODE", "EVIDENCE_REVIEW", "FINAL_VERDICT"), "Review is out of order")
        require(state["candidate"] is not None, "Review requires a frozen candidate")
        phase = "early" if stage == "EARLY_CODE" else "final"
        require(role == review_role(state, phase), "Wrong reviewer role for captured policy")
        if "authority" in state["contract"]:
            require(provenance and provenance.get("role") == role, "A signed current independent reviewer decision is required")
        require(not (stage == "FINAL_VERDICT" and role == "EVIDENCE"), "EVIDENCE judgment belongs in EVIDENCE_REVIEW")
        require(nonempty(reference), "Retain the independent native judgment reference")
        previous = current_review(state, phase)
        require(not previous or previous["verdict"] != "REVISE", "Repair the candidate before requesting a new judgment")
        review = {"phase": phase, "role": role, "verdict": verdict, "reference": reference,
                  "candidate": state["candidate"]}
        if provenance:
            review["provenance"] = provenance
        state["reviews"].append(review)
        event(state, "review_recorded", **review)

    def advance(self, state, observed):
        block = prerequisite(state, observed)
        require(block is None, block)
        stage = state["stage"]
        if stage == "IMPLEMENT":
            state["work_revision"] += 1
            state["candidate"] = {"commit": observed["commit"], "work_revision": state["work_revision"]}
            event(state, "candidate_frozen", candidate=state["candidate"])
        if stage == "FINAL_VERDICT":
            if "qualification" in state["contract"]:
                require(qualification.plan_summary(state)["required_complete"], "Current required qualification is incomplete")
            review = current_review(state, "final")
            state["result"] = review["verdict"] if review else "CHECKS_PASSED"
        skips = stage_skips(state["contract"])
        index = STAGES.index(stage) + 1
        while skips.get(STAGES[index]):
            event(state, "stage_skipped", stage=STAGES[index], reason=skips[STAGES[index]])
            index += 1
        state["stage"] = STAGES[index]
        event(state, "advanced", previous=stage, stage=state["stage"], result=state["result"])

    def check(self, args, native_activity=None):
        if "qualification" in self.load()["contract"]:
            return self.qualification_check(args, native_activity=native_activity)
        return self.legacy_check(args)

    def finish_qualification_attempt(self, state, attempt):
        paths = qualification.artifact_paths(self.directory, attempt["id"])
        if not paths["receipt"].exists():
            attempt.update(outcome="INTERRUPTED", native_reason="Execution lease released without a terminal native receipt")
            event(state, "check_interrupted", attempt_id=attempt["id"], reason=attempt["native_reason"])
            return
        try:
            check = qualification.check_by_id(state, attempt["check_id"])
            receipt, digest = qualification.verified_receipt(self.directory, attempt, check)
            attempt.update(outcome=receipt["outcome"], exit_code=receipt["exit_code"], elapsed_seconds=receipt["elapsed_seconds"],
                           receipt_digest=digest, log_digest=receipt["log_digest"], report_digest=receipt["report_digest"],
                           coverage_count=len(receipt["coverage"]), coverage_digest=qualification.digest_json(receipt["coverage"]),
                           native_reason=receipt["reason"])
        except (ValueError, OSError, KeyError, TypeError) as error:
            attempt.update(outcome="UNAVAILABLE", native_reason="Native receipt could not be verified: " + str(error)[:240])
        event(state, "check_finished", **attempt)

    def qualification_check(self, args, native_activity=None):
        with locked(self.run_lock, nonblocking=True) as lease:
            with locked(self.lock):
                state = self.load()
                self.ensure_engineer(state)
                observed = self.verify(state, args.flight)
                self.reconcile(state, observed)
                rerun = getattr(args, "rerun", False)
                payload = {"id": args.id, **({"rerun": True} if rerun else {})}
                if not self.prepare(state, args.request_id, args.expected_revision, "check", payload):
                    return self.summary(state, observed, replayed=True)
                check = next((item for item in qualification.required_checks(state["contract"]) if item["id"] == args.id), None)
                require(check and check["stage"] == state["stage"], "Check is unknown, unselected or out of order")
                require(state["candidate"] is not None, "Check requires a frozen candidate")
                require(not any(item["outcome"] == "RUNNING" for item in state["attempts"]), "Resume to reconcile the interrupted check first")
                for dependency in check["proof"]["requires"]:
                    prior = current_attempt(state, dependency)
                    require(prior and prior["outcome"] == "PASSED", "Run prerequisite check " + dependency + " first")
                identity = str(uuid.uuid4())
                paths = qualification.artifact_paths(self.directory, identity)
                attempt = {"id": identity, "check_id": check["id"], "candidate": state["candidate"],
                           "command": check["command"], "log": paths["log"].name}
                try:
                    attempt["binding"] = qualification.binding(check, self.root)
                except (ValueError, OSError, subprocess.TimeoutExpired) as error:
                    attempt.update(execution="unavailable", outcome="UNAVAILABLE", decision="Declared inputs or runtime unavailable: " + str(error)[:240])
                    state["attempts"].append(attempt)
                    event(state, "check_unavailable", **attempt)
                    self.reconcile(state, observed)
                    atomic_write(self.path, state)
                    return self.summary(state, observed)
                source, decision = (None, "Explicit native rerun requested") if rerun else qualification.reuse_decision(
                    state, self.directory, check, attempt["binding"])
                attempt["decision"] = decision
                if source is not None:
                    attempt.update(execution="reused", outcome="PASSED", source_attempt=source["id"], log=source["log"],
                                   coverage_count=len(check["proof"]["identities"]), coverage_digest=qualification.digest_json(check["proof"]["identities"]))
                    state["attempts"].append(attempt)
                    event(state, "check_reused", **attempt)
                    atomic_write(self.path, state)
                    return self.summary(state, observed)
                attempt.update(execution="native", outcome="RUNNING")
                state["attempts"].append(attempt)
                event(state, "check_started", **attempt)
                atomic_write(self.path, state)
            # The admitted native runner and its foreground child inherit this exact lease
            # description. A controller interruption cannot admit another execution.
            command = [sys.executable, "-B", "-c",
                       "import sys; sys.path.insert(0, sys.argv.pop(1)); from flightcheck_cli.next_qualification_runner import main; main()",
                       str(Path(__file__).resolve().parents[1]), str(self.path), identity, str(lease)]
            try:
                runner = subprocess.Popen(command, env=native_environment(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                          stderr=subprocess.DEVNULL, pass_fds=(lease,), start_new_session=True)
            except OSError as error:
                with locked(self.lock):
                    state = self.load()
                    self.ensure_engineer(state)
                    recorded = next(item for item in state["attempts"] if item["id"] == identity)
                    recorded.update(execution="unavailable", outcome="UNAVAILABLE", native_reason="Native runner could not start: " + str(error)[:240])
                    event(state, "check_unavailable", **recorded)
                    atomic_write(self.path, state)
            else:
                if native_activity is None:
                    runner.wait()
                else:
                    # Only the actual admitted foreground runner authorizes these producer observations.
                    native_activity()
                    while True:
                        try:
                            runner.wait(timeout=10)
                            break
                        except subprocess.TimeoutExpired:
                            native_activity()
        # Reacquire an independent lease in resume. If a descendant still owns the
        # inherited lease, the attempt stays RUNNING even if the runner exited.
        return self.status(args.flight, resume=True)

    def legacy_check(self, args):
        with locked(self.run_lock, nonblocking=True):
            with locked(self.lock):
                state = self.load()
                self.ensure_engineer(state)
                require("qualification" not in state["contract"], "Use the captured native qualification plan")
                observed = self.verify(state, args.flight)
                self.reconcile(state, observed)
                payload = {"id": args.id}
                if not self.prepare(state, args.request_id, args.expected_revision, "check", payload):
                    return self.summary(state, observed, replayed=True)
                check = next((check for check in state["contract"]["checks"] if check["id"] == args.id), None)
                require(check and check["stage"] == state["stage"], "Check is unknown or out of order")
                require(state["candidate"] is not None, "Check requires a frozen candidate")
                require(not any(attempt["outcome"] == "RUNNING" for attempt in state["attempts"]),
                        "Resume to reconcile the interrupted check first")
                attempt_id = str(uuid.uuid4())
                log = self.directory / ("check-" + attempt_id + ".log")
                attempt = {"id": attempt_id, "check_id": check["id"], "candidate": state["candidate"],
                           "command": check["command"], "log": log.name, "outcome": "RUNNING"}
                state["attempts"].append(attempt)
                event(state, "check_started", **attempt)
                atomic_write(self.path, state)
            started = time.monotonic()
            exit_code = None
            with os.fdopen(os.open(log, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as output:
                try:
                    result = subprocess.run(check["command"], cwd=self.root, stdout=output,
                                            stderr=subprocess.STDOUT, timeout=check["timeout_seconds"],
                                            env=native_environment())
                    exit_code = result.returncode
                    outcome = "PASSED" if exit_code == 0 else "FAILED"
                except subprocess.TimeoutExpired:
                    outcome = "INTERRUPTED"
                except OSError as error:
                    output.write(str(error).encode())
                    outcome = "UNAVAILABLE"
                output.flush()
                os.fsync(output.fileno())
            with locked(self.lock):
                state = self.load()
                # Retain the actual native fact even when checkout verification fails.
                recorded = next(item for item in state["attempts"] if item["id"] == attempt_id)
                recorded.update(outcome=outcome, exit_code=exit_code, elapsed_seconds=time.monotonic() - started)
                event(state, "check_finished", **recorded)
                try:
                    observed = self.verify(state, args.flight)
                except (Blocked, OSError, subprocess.TimeoutExpired):
                    if state["candidate"] is not None:
                        invalidate(state, "Checkout verification failed after check")
                    atomic_write(self.path, state)
                    raise
                self.reconcile(state, observed)
                atomic_write(self.path, state)
                return self.summary(state, observed)


def parser():
    root = argparse.ArgumentParser(description="FlightCheck-Next local controller and qualification plan (JSON responses)")
    root.add_argument("--checkout", required=True, help="Exact root of authorized Git checkout")
    root.add_argument("--state-dir", required=True, help="Private external Registry directory (0700)")
    root.add_argument("--flight", help="Optional additional exact flight identity assertion")
    commands = root.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="Read current local state")
    commands.add_parser("resume", help="Reconcile interrupted writes and native check attempts")
    start = commands.add_parser("start", help="Capture a new flight contract; Standard is default")
    start.add_argument("--contract", required=True, type=Path, help="JSON owner/project contract")
    descriptions = {"progress": "Record a stage input, progress note or repair", "next": "Advance one eligible stage",
                    "check": "Run and retain a declared native check", "review": "Record an applicable independent judgment"}
    for name, description in descriptions.items():
        command = commands.add_parser(name, help=description)
        command.add_argument("--expected-revision", type=int, required=True)
        command.add_argument("--request-id", required=True, help="Stable ID for safe exact retries")
        if name == "progress":
            command.add_argument("--kind", required=True, choices=("plan", "prototype", "ui-approve", "ui-waive",
                                                                "implemented", "surface-change", "repair",
                                                                "accept-observations", "note"))
            command.add_argument("--reference", required=True)
            command.add_argument("--surface")
        elif name == "check":
            command.add_argument("--id", required=True, help="Declared project check ID")
            command.add_argument("--rerun", action="store_true", help="Force a native execution instead of verified reuse")
        elif name == "review":
            command.add_argument("--role", required=True, choices=("CODE", "EVIDENCE"))
            command.add_argument("--verdict", required=True, choices=("APPROVE", "APPROVE_WITH_OBSERVATIONS", "REVISE"))
            command.add_argument("--reference", required=True)
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        controller = Controller(args.checkout, args.state_dir)
        if args.command == "start":
            require(args.flight is None, "Start assigns its own stable flight ID")
            result = controller.start(json.loads(args.contract.read_text()))
        elif args.command in ("status", "resume"):
            result = controller.status(args.flight, resume=args.command == "resume")
        elif args.command == "check":
            result = controller.check(args)
        else:
            fields = {"progress": ("kind", "reference", "surface"), "review": ("role", "verdict", "reference"), "next": ()}
            result = controller.mutate(args, args.command, {key: getattr(args, key) for key in fields[args.command]})
        print(json.dumps(result, sort_keys=True))
        return 0
    except KeyboardInterrupt:
        print(json.dumps({"ok": False, "reason": "Controller interrupted; resume to reconcile admitted native work"}, sort_keys=True))
        return 130
    except (Blocked, OSError, ValueError, subprocess.TimeoutExpired) as error:
        print(json.dumps({"ok": False, "reason": str(error)}, sort_keys=True))
        return 1


if __name__ == "__main__":
    sys.exit(main())
