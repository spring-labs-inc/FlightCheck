"""Phase 2 local card projection, derived from the authoritative Next record."""
import hashlib
import hmac
import json
import math
import os
from collections import OrderedDict
import copy
from pathlib import Path
import re
import stat
import subprocess
import threading
import time
import uuid
from urllib.parse import urlsplit

from .next_controller import (Blocked, Controller, EngineeringSessionBlocked, POLICIES, STAGES, atomic_write,
                              card_context_from, locked, require, stage_skips)
from . import next_card_observation as observation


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
    summary = controller.summary(state, observed, details=False)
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
    def __init__(self, registry, clock=time.time, monotonic=time.monotonic):
        self.registry = private_directory(registry)
        self.directory = self.registry / "cards"
        self.directory.mkdir(mode=0o700, exist_ok=True)
        private_directory(self.directory)
        require(not self.directory.is_symlink(), "Card directory must be local to the Registry")
        self.clock = clock
        self.monotonic = monotonic
        self._records = OrderedDict()
        self._observations = OrderedDict()
        self._cache_lock = threading.RLock()
        # Bounded single-flight synchronization, without serializing every card.
        self._observation_locks = tuple(threading.Lock() for _ in range(16))
        self._related = {}
        self._directory_stamp = None
        self._index_checked = None

    def path(self, identity):
        return self.directory / (flight_id(identity) + ".json")

    def _remember(self, cache, key, value):
        with self._cache_lock:
            cache[key] = value
            cache.move_to_end(key)
            if len(cache) > observation.CACHE_LIMIT:
                cache.popitem(last=False)

    def _cached(self, cache, key):
        with self._cache_lock:
            value = cache.get(key)
            if value is not None:
                cache.move_to_end(key)
            return value

    def _read_record(self, identity):
        path = self.path(identity)
        before = observation.stamp(path)
        cached = self._cached(self._records, identity)
        if before is not None and cached and cached[0] == before:
            return cached
        record = self.load(identity)
        if before is not None and observation.stamp(path) == before:
            pair = (before, record)
            self._remember(self._records, identity, pair)
            return pair
        return None, record

    def _related_to(self, identity):
        with self._cache_lock:
            marker = observation.stamp(self.directory)
            now = self.monotonic()
            if marker != self._directory_stamp or self._index_checked is None or now - self._index_checked >= 30:
                children = {}
                for path in sorted(self.directory.glob("*.json")):
                    try:
                        _, record = self._read_record(path.stem)
                        parent = record["snapshot"]["data"]["context"]["parent_flight_id"]
                        if parent:
                            children.setdefault(parent, []).append(path.stem)
                    except (Blocked, OSError, ValueError, TypeError, KeyError):
                        continue
                self._related = children
                self._directory_stamp = marker
                self._index_checked = now
            return tuple(self._related.get(identity, ()))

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
            parent_record = self.load(parent_id)
            try:
                _, parent, _ = self.source(parent_record)
            except (Blocked, OSError):
                from .next_lifecycle import retained_state
                parent, _ = retained_state(self, parent_record)
                require(parent["lifecycle"]["confirmation"], "Parent checkout is unavailable before confirmed landing")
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

    def _watch_source(self, record, source, state, expired):
        watch = observation.Watch()
        watch.add(self.path(record["flight_id"]))
        observation.watch_checkout(watch, source, state, worktree=not expired)
        if not expired:
            observation.watch_qualification(watch, source, state)
        parent = state["contract"].get("card_context", {}).get("parent_flight_id")
        if parent:
            watch.add(self.path(parent))
            _, parent_record = self._read_record(parent)
            parent_source = Controller(parent_record["checkout_root"], self.registry)
            watch.add(parent_source.path)
            parent_state = parent_source.load()
            observation.watch_checkout(watch, parent_source, parent_state, worktree=False)
        return watch

    def _inspect(self, identity, record_stamp, record, expired):
        cached = self._cached(self._observations, identity)
        interval = observation.PAUSED_VERIFY_INTERVAL if expired else observation.VERIFY_INTERVAL
        watch = None
        if cached and record_stamp is not None and cached["record_stamp"] == record_stamp and cached["expired"] == expired:
            if cached["watch"].matches():
                watch = cached["watch"]
                if self.monotonic() - cached["checked"] < interval and self.clock() >= cached["verified_at"]:
                    return cached, "association-only" if expired or cached.get("retained") else "metadata"
        data = record["snapshot"]["data"]
        warning = record["diagnostic"]
        status = "degraded" if warning else "current"
        associated = False
        verified_at = None
        try:
            # The normal observation path keeps its existing inexpensive hints.
            # A landed flight may no longer have a disposable checkout.
            from .next_lifecycle import retained_state
            try:
                source = Controller(record["checkout_root"], self.registry)
                state_stamp = observation.stamp(source.path)
                state = source.load()
            except FileNotFoundError:
                state, path = retained_state(self, record)
                require(state["lifecycle"]["confirmation"], "Checkout unavailable before confirmed landing")
                source = None
                state_stamp = observation.stamp(path)
            if state.get("lifecycle"):
                state, path = retained_state(self, record)
                lifecycle = state["lifecycle"]
                status = "paused"
                warning = ("Landing confirmed; retained historical status" if lifecycle["confirmation"] else
                           "Landing prepared; awaiting confirmed delivery")
                watch = observation.Watch()
                watch.add(path)
                watch.add(self.path(identity))
                require(state_stamp == observation.stamp(path) and watch.matches()
                        and record_stamp == observation.stamp(self.path(identity)), "Landing record changed during observation")
                result = {"record_stamp": record_stamp, "expired": expired, "watch": watch,
                          "checked": self.monotonic(), "verified_at": self.clock(), "state": status,
                          "warning": warning, "associated": True, "retained": True}
                self._remember(self._observations, identity, result)
                return result, "association-only"
            if watch is None:
                try:
                    watch = self._watch_source(record, source, state, expired)
                except (observation.WatchUnavailable, Blocked, OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
                    # A large/uncertain inventory permits a full observation, never a cache hit.
                    watch = None
            observed = source.verify(state, identity)
            context = self.context(state)
            associated = (context == data["context"] and state["contract"]["title"] == data["title"]
                          and state["contract"]["scope"] == data["scope"])
            if not expired:
                problem = source.observation_problem(state, observed)
                actual = status_projection(source, state, observed, context)
                if problem or actual != data:
                    status = "updating" if not warning else "degraded"
                    warning = warning or "Controller changed; awaiting a current projection"
            if (observation.stamp(source.path) != state_stamp or
                    record_stamp is None or observation.stamp(self.path(identity)) != record_stamp or
                    watch is not None and not watch.matches()):
                status = "updating" if not warning else "degraded"
                warning = warning or "Controller changed during observation; awaiting a current projection"
                associated = False
                watch = None
            else:
                verified_at = self.clock()
        except (Blocked, OSError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired):
            status = "degraded"
            warning = warning or "Current controller or checkout could not be verified"
            watch = None
        checked = self.monotonic()
        result = {"record_stamp": record_stamp, "expired": expired, "watch": watch,
                  "checked": checked, "verified_at": verified_at, "state": status,
                  "warning": warning, "associated": associated}
        if watch is not None and verified_at is not None:
            self._remember(self._observations, identity, result)
        else:
            with self._cache_lock:
                self._observations.pop(identity, None)
        return result, ("unavailable" if verified_at is None else "association-only" if expired else "full")

    def view(self, identity, related=True):
        identity = flight_id(identity)
        # The lock covers only this observation. Related views run after release.
        with self._observation_locks[int(identity[:8], 16) % len(self._observation_locks)]:
            record_stamp, record = self._read_record(identity)
            snapshot = record["snapshot"]
            data = snapshot["data"]
            now = self.clock()
            expired = not snapshot["published_at"] <= now < record["expires_at"]
            result, mode = self._inspect(identity, record_stamp, record, expired)
            status, warning, associated = result["state"], result["warning"], result["associated"]
            now = self.clock()
            verified_at = result["verified_at"]
            if verified_at is not None and verified_at > now:
                status, warning, mode = "degraded", "Source observation clock moved backwards", "unavailable"
                verified_at = None
            if now < snapshot["published_at"] or now >= record["expires_at"]:
                status = "paused"
                warning = "Producer observation expired" if not warning else "Producer observation expired; " + warning
            view = {"protocol": PROTOCOL, "flight_id": identity, "state": status, "warning": warning,
                    "publication_revision": snapshot["publication_revision"], "published_at": snapshot["published_at"],
                    "activity_at": snapshot["activity_at"], "producer_expires_at": record["expires_at"], "server_time": now,
                    "source_verified_at": verified_at, "source_observation": mode,
                    "current": data if status == "current" else None, "last_coherent": data if status != "current" else None,
                    "related": []}
        if related:
            for child_id in self._related_to(identity):
                try:
                    child_view, verified = self.view(child_id, related=False)
                    value = child_view["current"] or child_view["last_coherent"]
                    if not verified or value["context"]["parent_flight_id"] != identity:
                        continue
                    view["related"].append({"flight_id": child_id, "title": value["title"], "stage": value["stage"],
                                            "state": child_view["state"], "publication_revision": child_view["publication_revision"],
                                            "published_at": child_view["published_at"], "activity_at": child_view["activity_at"],
                                            "producer_expires_at": child_view["producer_expires_at"], "server_time": child_view["server_time"]})
                except (Blocked, OSError, ValueError, TypeError, KeyError):
                    continue
        # Returned observations must never allow a caller to mutate the cached projection.
        return copy.deepcopy(view) if related else (copy.deepcopy(view), associated)
