"""Phase 2 local card projection, derived from the authoritative Next record."""
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import time
import uuid
from urllib.parse import urlsplit

from .next_controller import (Blocked, Controller, EngineeringSessionBlocked, POLICIES, STAGES, atomic_write,
                              card_context_from, locked, require, stage_skips)


PROTOCOL = "flightcheck-next-card-v1"
LEASE_SECONDS = 30
OUTCOMES = {"PENDING", "RUNNING", "PASSED", "FAILED", "INTERRUPTED", "UNAVAILABLE"}
JUDGMENTS = {None, "APPROVE", "APPROVE_WITH_OBSERVATIONS", "REVISE"}
RESULTS = JUDGMENTS - {"REVISE"} | {"CHECKS_PASSED"}


def flight_id(value):
    try:
        require(isinstance(value, str) and str(uuid.UUID(value)) == value, "Invalid flight identity")
    except (ValueError, AttributeError):
        raise Blocked("Invalid flight identity") from None
    return value


def private_directory(path):
    path = Path(path).resolve(strict=True)
    info = path.stat()
    require(path.is_dir() and info.st_uid == os.getuid() and not stat.S_IMODE(info.st_mode) & 0o077,
            "Use a private owner-controlled Registry directory")
    return path


def credential(path):
    path = Path(path)
    info = path.stat()
    require(path.is_file() and not path.is_symlink() and info.st_uid == os.getuid()
            and not stat.S_IMODE(info.st_mode) & 0o077, "Producer credential must be a private regular file")
    token = path.read_bytes()
    require(32 <= len(token) <= 256, "Use a producer credential of 32 to 256 bytes")
    return token


def repository_key(origin):
    """A local comparison of captured GitHub coordinates, without provider access."""
    if origin.startswith("https://") or origin.startswith("ssh://"):
        parsed = urlsplit(origin)
        require(parsed.hostname == "github.com", "Issue association requires a GitHub repository identity")
        path = parsed.path
    else:
        match = re.fullmatch(r"git@github\.com:(.+)", origin)
        require(match is not None, "Issue association requires a GitHub repository identity")
        path = match.group(1)
    parts = path.strip("/").removesuffix(".git").split("/")
    require(len(parts) == 2 and all(parts), "Invalid captured repository identity")
    return tuple(part.lower() for part in parts)


def issue_for_repository(issue, origin):
    if issue is None:
        return None
    card_context_from({"issue": issue})
    parts = urlsplit(issue).path.strip("/").split("/")
    require(tuple(part.lower() for part in parts[:2]) == repository_key(origin),
            "Issue association differs from the captured repository")
    return {"url": issue, "number": int(parts[3])}


def previous_candidate(state):
    """The latest invalidated qualification, using only original controller events."""
    candidate = None
    result = None
    prior_candidate = prior_result = ended_at = None
    for event in state["history"]:
        if event["kind"] == "candidate_frozen":
            candidate, result = event["candidate"], None
        elif event["kind"] == "advanced" and event.get("stage") == "PR_MERGE":
            result = event.get("result")
        elif event["kind"] == "candidate_invalidated" and event.get("candidate") is not None:
            if event["candidate"] == candidate:
                prior_candidate, prior_result, ended_at = candidate, result, event["at"]
            candidate, result = None, None
    if prior_candidate is not None:
        attempts = {attempt["check_id"]: attempt["outcome"] for attempt in state["attempts"]
                    if attempt["candidate"] == prior_candidate}
        return {"candidate": prior_candidate, "result": prior_result, "checks": attempts, "ended_at": ended_at}
    return None


def status_projection(controller, state, observed, context):
    summary = controller.summary(state, observed)
    index = STAGES.index(summary["stage"])
    skips = stage_skips(state["contract"])
    stages = []
    for offset, stage in enumerate(STAGES):
        outcome = "current" if offset == index else "pending"
        if skips.get(stage):
            stages.append({"id": stage, "state": "skipped", "reason": skips[stage]})
        else:
            stages.append({"id": stage, "state": "complete" if offset < index else outcome})
    return {"flight_id": state["flight_id"], "title": summary["title"], "scope": state["contract"]["scope"],
            "state_revision": summary["revision"], "work_revision": summary["work_revision"],
            "policy": summary["policy"], "stage": summary["stage"], "stages": stages,
            "candidate": summary["candidate"], "checkout": {**observed, "name": controller.root.name,
                "branch": state["checkout"]["branch"], "path": str(controller.root)},
            "qualification": summary["qualification"], "early_judgment": summary["early_judgment"],
            "final_judgment": summary["final_judgment"], "result": summary["result"], "checks": summary["checks"],
            "reason": summary["reason"], "context": context, "historical": previous_candidate(state)}


def shape(value, keys, message):
    require(isinstance(value, dict) and set(value) == set(keys), message)


def is_revision(value):
    return type(value) is int and value >= 0


def is_commit(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", value) is not None


def validate_projection(data):
    shape(data, ("flight_id", "title", "scope", "state_revision", "work_revision", "policy", "stage", "stages",
                 "candidate", "checkout", "qualification", "early_judgment", "final_judgment", "result", "checks",
                 "reason", "context", "historical"), "Unsupported projection fields")
    flight_id(data["flight_id"])
    require(all(isinstance(data[key], str) and data[key].strip() for key in ("title", "scope")), "Invalid task identity")
    require(is_revision(data["state_revision"]) and data["state_revision"] > 0 and is_revision(data["work_revision"]),
            "Invalid controller revision")
    require(data["policy"] in POLICIES and data["stage"] in STAGES, "Invalid workflow stage or policy")
    require(isinstance(data["stages"], list) and len(data["stages"]) == len(STAGES), "Invalid stage inventory")
    for stage, item in zip(STAGES, data["stages"]):
        require(isinstance(item, dict) and set(item) in ({"id", "state"}, {"id", "state", "reason"}), "Invalid stage fields")
        require(item["id"] == stage and item["state"] in ("pending", "current", "complete", "skipped"), "Invalid stage observation")
        if "reason" in item:
            require(item["state"] == "skipped" and isinstance(item["reason"], str) and item["reason"].strip(), "Invalid stage skip reason")
    require([item["id"] for item in data["stages"] if item["state"] == "current"] == [data["stage"]],
            "Stage attribution is inconsistent")
    candidate = data["candidate"]
    if candidate is not None:
        shape(candidate, ("commit", "work_revision"), "Invalid candidate fields")
        require(is_commit(candidate["commit"]) and candidate["work_revision"] == data["work_revision"], "Invalid candidate identity")
    checkout = data["checkout"]
    shape(checkout, ("commit", "clean", "name", "branch", "path"), "Invalid checkout fields")
    require(is_commit(checkout["commit"]) and type(checkout["clean"]) is bool and
            all(isinstance(checkout[key], str) for key in ("name", "branch", "path")), "Invalid checkout observation")
    if candidate:
        require(checkout["clean"] and checkout["commit"] == candidate["commit"], "Candidate does not match observed checkout")
    require(isinstance(data["checks"], list) and data["checks"], "Invalid check inventory")
    identifiers = set()
    for check in data["checks"]:
        shape(check, ("id", "stage", "outcome"), "Unsupported check observation fields")
        require(isinstance(check["id"], str) and check["id"] and check["id"] not in identifiers
                and check["stage"] in ("CHEAP_TESTS", "AUTHORITATIVE_GATES") and check["outcome"] in OUTCOMES,
                "Invalid check observation")
        identifiers.add(check["id"])
    require(data["early_judgment"] in JUDGMENTS and data["final_judgment"] in JUDGMENTS and data["result"] in RESULTS,
            "Invalid recorded judgment")
    qualified = candidate is not None and all(check["outcome"] == "PASSED" for check in data["checks"])
    require(data["qualification"] == ("CHECKS_PASSED" if qualified else "PENDING"), "Qualification is inconsistent")
    if candidate is None:
        require(all(check["outcome"] == "PENDING" for check in data["checks"]) and
                all(data[key] is None for key in ("result", "early_judgment", "final_judgment")), "Unbound current result")
    if data["result"] is not None:
        require(qualified and data["stage"] == "PR_MERGE" and
                (data["result"] == data["final_judgment"] or
                 (data["policy"] == "essential" and data["result"] == "CHECKS_PASSED" and data["final_judgment"] is None)),
                "Result lacks current qualification or judgment")
    require(data["reason"] is None or isinstance(data["reason"], str), "Invalid workflow reason")
    context = data["context"]
    shape(context, ("issue", "parent_flight_id", "parent_issue"), "Invalid association fields")
    if context["parent_flight_id"] is not None:
        require(flight_id(context["parent_flight_id"]) != data["flight_id"], "A flight cannot parent itself")
    for key in ("issue", "parent_issue"):
        if context[key] is not None:
            shape(context[key], ("url", "number"), "Invalid issue fields")
            card_context_from({"issue": context[key]["url"]})
            require(context[key]["number"] == int(urlsplit(context[key]["url"]).path.strip("/").split("/")[-1]), "Issue number mismatch")
    prior = data["historical"]
    if prior is not None:
        shape(prior, ("candidate", "result", "checks", "ended_at"), "Invalid historical observation")
        shape(prior["candidate"], ("commit", "work_revision"), "Invalid historical candidate")
        require(is_commit(prior["candidate"]["commit"]) and is_revision(prior["candidate"]["work_revision"])
                and prior["candidate"]["work_revision"] < data["work_revision"] and prior["result"] in RESULTS
                and isinstance(prior["checks"], dict) and all(value in OUTCOMES for value in prior["checks"].values())
                and isinstance(prior["ended_at"], str), "Invalid historical result")
    return data


def meaningful(data):
    return {key: value for key, value in data.items() if key != "state_revision"}


def valid_time(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


class CardStore:
    def __init__(self, registry, clock=time.time):
        self.registry = private_directory(registry)
        self.directory = self.registry / "cards"
        self.directory.mkdir(mode=0o700, exist_ok=True)
        private_directory(self.directory)
        require(not self.directory.is_symlink(), "Card directory must be local to the Registry")
        self.clock = clock

    def path(self, identity):
        return self.directory / (flight_id(identity) + ".json")

    def load(self, identity):
        with self.path(identity).open(encoding="utf-8") as stream:
            record = json.load(stream)
        shape(record, ("protocol", "flight_id", "checkout_root", "producer_digest", "snapshot", "expires_at", "diagnostic"),
              "Invalid saved card record")
        require(record["protocol"] == PROTOCOL and record["flight_id"] == identity, "Card protocol or identity mismatch")
        snapshot = record["snapshot"]
        shape(snapshot, ("publication_revision", "published_at", "activity_at", "data"), "Invalid publication envelope")
        require(is_revision(snapshot["publication_revision"]) and snapshot["publication_revision"] > 0 and
                all(valid_time(value) for value in (snapshot["published_at"], snapshot["activity_at"], record["expires_at"]))
                and snapshot["activity_at"] <= snapshot["published_at"] <= record["expires_at"]
                and record["expires_at"] == snapshot["published_at"] + LEASE_SECONDS, "Invalid publication revision or time")
        validate_projection(snapshot["data"])
        require(snapshot["data"]["flight_id"] == identity and snapshot["data"]["checkout"]["path"] == record["checkout_root"],
                "Saved projection belongs to a different flight or checkout")
        require(isinstance(record["producer_digest"], str) and re.fullmatch(r"[a-f0-9]{64}", record["producer_digest"]) is not None,
                "Invalid producer binding")
        require(record["diagnostic"] is None or isinstance(record["diagnostic"], str) and len(record["diagnostic"]) <= 180,
                "Invalid update diagnostic")
        return record

    def source(self, record):
        controller = Controller(record["checkout_root"], self.registry)
        state = controller.load()
        observed = controller.verify(state, record["flight_id"])
        return controller, state, observed

    def context(self, state):
        context = state["contract"].get("card_context", {})
        issue = issue_for_repository(context.get("issue"), state["checkout"]["origin"])
        parent_id = context.get("parent_flight_id")
        parent_issue = None
        if parent_id:
            require(parent_id != state["flight_id"], "A flight cannot parent itself")
            _, parent, _ = self.source(self.load(parent_id))
            require(repository_key(parent["checkout"]["origin"]) == repository_key(state["checkout"]["origin"]),
                    "Parent and helper repository identities differ")
            parent_context = parent["contract"].get("card_context", {})
            require(not parent_context.get("parent_flight_id"), "Use a direct parent for a local helper")
            parent_issue = issue_for_repository(parent_context.get("issue"), parent["checkout"]["origin"])
        return {"issue": issue or parent_issue, "parent_flight_id": parent_id, "parent_issue": parent_issue}

    def publish(self, controller, identity, token, proposed=None):
        """Only an explicit, bound producer operation may write/renew a projection."""
        require(controller.directory == self.registry, "Producer Registry differs from the card Registry")
        require(isinstance(token, bytes) and 32 <= len(token) <= 256, "Invalid producer credential")
        digest = hashlib.sha256(token).hexdigest()
        path = self.path(identity)
        with locked(path.with_suffix(".lock")):
            previous = self.load(identity) if path.exists() else None
            if previous:
                require(previous["checkout_root"] == str(controller.root) and hmac.compare_digest(previous["producer_digest"], digest),
                        "Wrong checkout or producer authority for this card")
            with locked(controller.lock):
                try:
                    state = controller.load()
                    controller.ensure_engineer(state)
                    observed = controller.verify(state, identity)
                    controller.reconcile(state, observed)
                    data = validate_projection(status_projection(controller, state, observed, self.context(state)))
                    if proposed is not None:
                        validate_projection(proposed)
                        require(proposed == data, "Projection differs from verified controller observation")
                    now = self.clock()
                    old = previous["snapshot"] if previous else None
                    require(valid_time(now) and (not old or now >= old["published_at"]), "Publication clock moved backwards")
                    if old:
                        require(data["state_revision"] >= old["data"]["state_revision"] and
                                data["work_revision"] >= old["data"]["work_revision"], "Controller revision moved backwards")
                    activity = old["activity_at"] if old and meaningful(data) == meaningful(old["data"]) else now
                    revision = old["publication_revision"] + 1 if old else 1
                    snapshot = {"publication_revision": revision, "published_at": now, "activity_at": activity, "data": data}
                    record = {"protocol": PROTOCOL, "flight_id": identity, "checkout_root": str(controller.root),
                              "producer_digest": digest, "snapshot": snapshot, "expires_at": now + LEASE_SECONDS, "diagnostic": None}
                except EngineeringSessionBlocked:
                    raise  # An outdated producer cannot even update the card diagnostic.
                except (Blocked, OSError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired) as error:
                    # Keep the coherent snapshot, revision and lease. Never persist raw process errors.
                    reason = str(error)[:180] if isinstance(error, Blocked) else "Producer observation could not be validated"
                    if reason.startswith("Git checkout verification failed"):
                        reason = "Producer checkout could not be verified"
                    if previous:
                        previous["diagnostic"] = reason
                        atomic_write(path, previous)
                    raise Blocked(reason) from None
                atomic_write(path, record)
                return {"flight_id": identity, "publication_revision": revision, "published_at": now,
                        "producer_expires_at": record["expires_at"]}

    def view(self, identity, related=True):
        record = self.load(identity)
        snapshot = record["snapshot"]
        data = snapshot["data"]
        warning = record["diagnostic"]
        status = "degraded" if warning else "current"
        associated = False
        try:
            controller, state, observed = self.source(record)
            context = self.context(state)
            associated = (context == data["context"] and state["contract"]["title"] == data["title"]
                          and state["contract"]["scope"] == data["scope"])
            problem = controller.candidate_problem(state, observed)
            actual = status_projection(controller, state, observed, context)
            if problem or actual != data or controller.load()["revision"] != state["revision"]:
                status = "updating" if not warning else "degraded"
                warning = warning or "Controller changed; awaiting a current projection"
        except (Blocked, OSError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired):
            status = "degraded"
            warning = warning or "Current controller or checkout could not be verified"
        now = self.clock()
        if now < snapshot["published_at"] or now >= record["expires_at"]:
            status = "paused"
            warning = "Producer observation expired" if not warning else "Producer observation expired; " + warning
        view = {"protocol": PROTOCOL, "flight_id": identity, "state": status, "warning": warning,
                "publication_revision": snapshot["publication_revision"], "published_at": snapshot["published_at"],
                "activity_at": snapshot["activity_at"], "producer_expires_at": record["expires_at"], "server_time": now,
                "current": data if status == "current" else None, "last_coherent": data if status != "current" else None,
                "related": []}
        if related:
            for path in sorted(self.directory.glob("*.json")):
                if path.stem == identity:
                    continue
                try:
                    child = self.load(path.stem)
                    if child["snapshot"]["data"]["context"]["parent_flight_id"] != identity:
                        continue
                    child_view, verified = self.view(path.stem, related=False)
                    if not verified:
                        continue
                    value = child_view["current"] or child_view["last_coherent"]
                    view["related"].append({"flight_id": path.stem, "title": value["title"], "stage": value["stage"],
                                            "state": child_view["state"], "publication_revision": child_view["publication_revision"],
                                            "published_at": child_view["published_at"], "activity_at": child_view["activity_at"],
                                            "producer_expires_at": child_view["producer_expires_at"], "server_time": child_view["server_time"]})
                except (Blocked, OSError, ValueError, TypeError, KeyError):
                    continue
        return view if related else (view, associated)
