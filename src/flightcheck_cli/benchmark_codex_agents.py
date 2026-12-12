"""Private handoff between the benchmark runner and a supervising Codex chat."""

import fcntl
import hashlib
import json
import math
import os
import re
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .transaction import atomic, no_links

SCHEMA = "flightcheck.codex-agent/1"
NATIVE_KIND = "codex-supervisor-subagent"
ACTIVATION = "codex-subagent-message"
TOOL_REPLY = (
    'To request checks, return the tool-only object {"tools":[{"argv":["executable","argument"]}]}. '
    "Use one argv object per check and copy its complete argument array verbatim from authorized_tools."
)
ROLE_OUTPUT = {
    "worker": (
        'Choose one reply format per turn. To submit a change, return the patch-only object '
        '{"patch":"<unified Git patch>"}. '
        f"{TOOL_REPLY} Use tool_results to prepare your separate patch reply."
    ),
    "reviewer": (
        'Choose one reply format per turn. To give a verdict, return {"verdict":"APPROVE","findings":[]}. '
        "Use APPROVE or REVISE and put concrete findings in the array. "
        f"{TOOL_REPLY} Use tool_results to prepare your separate verdict reply."
    ),
    "audit": 'Return only {"findings":[]} with concrete findings as strings in the array.',
}


class AgentReconciliationRequired(ValueError):
    """The supervisor must reconcile an already claimed native agent."""

    def __init__(self, request_id):
        super().__init__("A claimed Codex subagent has no verified terminal result. Reconcile the agent before continuing.")
        self.request_id = request_id


def _read(path):
    return json.loads(no_links(path).read_bytes())


def _write(path, value):
    atomic(no_links(path), (json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n").encode())


def _directory(path, *, create=False):
    path = no_links(Path(path).absolute())
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    info = path.stat()
    if not path.is_dir() or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("The Codex agent handoff requires owner-only storage")
    return path


def _request_dir(directory, request_id):
    if not isinstance(request_id, str) or not re.fullmatch(r"[a-f0-9]{32}", request_id):
        raise ValueError("Invalid Codex agent request ID")
    return _directory(directory / request_id)


@contextmanager
def _lock(directory):
    descriptor = os.open(directory / "handoff.lock", os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600)
    with os.fdopen(descriptor, "rb+") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def _require_controller(directory, request):
    """A crashed runner must never leave an actionable native role request."""
    pid = request.get("controller_pid")
    if type(pid) is not int or pid <= 1:
        raise ValueError("Codex agent request has no original controller process")
    try:
        os.kill(pid, 0)
    except OSError:
        raise ValueError("The original Codex agent controller has stopped") from None
    lease = no_links(directory.parent / "run.lock")
    try:
        descriptor = os.open(lease, os.O_RDWR | os.O_NOFOLLOW)
    except FileNotFoundError:
        raise ValueError("No benchmark controller has claimed this run") from None
    with os.fdopen(descriptor, "rb") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        raise ValueError("No benchmark controller is running for this request")


def _current(directory):
    pointer = directory / "current.json"
    if not pointer.exists() and not pointer.is_symlink():
        return None, None
    folder = _request_dir(directory, _read(pointer)["id"])
    return folder, _read(folder / "request.json")


def _state(folder, request, now):
    if (folder / "reply.json").exists():
        return "answered"
    if (folder / "reconciliation.json").exists():
        return "reconciled"
    if (folder / "claim.json").exists():
        return "claimed" if now <= request["response_deadline"] else "stop-required"
    return "pending" if now <= request["start_by"] else "expired"


def pending(agent_dir):
    path = no_links(Path(agent_dir).absolute())
    if not path.exists():
        return {"status": "idle", "request": None}
    directory = _directory(path)
    with _lock(directory):
        folder, request = _current(directory)
        if request is None:
            return {"status": "idle", "request": None}
        return {"status": _state(folder, request, time.time()), "request": request}


def claim(agent_dir, request_id):
    directory = _directory(agent_dir)
    with _lock(directory):
        folder, request = _current(directory)
        now = time.time()
        if request is None or request["id"] != request_id or _state(folder, request, now) != "pending":
            raise ValueError("The Codex agent request is no longer pending or is already claimed")
        _require_controller(directory, request)
        record = {"request_id": request_id, "prompt_sha256": request["prompt_sha256"], "claimed_at": now}
        _write(folder / "claim.json", record)
        return {"status": "claimed", "request": request, "claimed_at": now}


def _replay_quota(reply):
    """Derive a quota pause and turn ID from the original native events."""
    from .benchmark_clients import _codex_frames

    receipt = reply["quota"]
    events = receipt.get("events") if isinstance(receipt, dict) else None
    session = reply["agent_id"]
    invalid = "Codex quota requires an original native rejection for the claimed session"
    if (not isinstance(events, list) or not events or len(events) > 64
            or len(json.dumps(events, allow_nan=False).encode()) > 65536
            or any(not isinstance(event, dict) or "id" in event or not isinstance(event.get("method"), str)
                   or not isinstance(event.get("params"), dict) for event in events)):
        raise ValueError(invalid)
    terminals = [event["params"] for event in events if event["method"] == "turn/completed"]
    if len(terminals) != 1 or terminals[0].get("threadId") != session:
        raise ValueError(invalid)
    turn = terminals[0].get("turn")
    if (not isinstance(turn, dict) or not isinstance(turn.get("id"), str) or not turn["id"]
            or not isinstance(turn.get("error"), dict)):
        raise ValueError(invalid)
    for frame in events:
        metadata = frame["params"]
        if metadata.get("threadId") not in (None, session) or metadata.get("turnId") not in (None, turn["id"]):
            raise ValueError(invalid)
        if frame["method"] in {"error", "model/rerouted", "thread/tokenUsage/updated"} and (
            metadata.get("threadId") != session or metadata.get("turnId") != turn["id"]
        ):
            raise ValueError(invalid)
    _, _, _, _, quota = _codex_frames(events, session=session)
    if quota is None:
        raise ValueError(invalid)
    return quota, turn["id"]


def replayed_quota(reply):
    return _replay_quota(reply)[0]


def _remember_quota_turn(directory, request_id, session, turn_id):
    fingerprint = hashlib.sha256(json.dumps([session, turn_id]).encode()).hexdigest()
    path = no_links(directory / f"quota-turn-{fingerprint}.json")
    record = {"request_id": request_id, "session": session, "turn_id": turn_id}
    if path.exists():
        if _read(path) != record:
            raise ValueError("This native Codex quota turn already answered an earlier claim")
    else:
        # The reservation is durable before publishing the reply. If writing
        # that reply is interrupted, the same request can complete it.
        _write(path, record)


def _reply_matches(reply, request, claim_data, now):
    required = {key: request[key] for key in ("prompt_sha256", "model", "effort")}
    required["request_id"] = request["id"]
    if not isinstance(reply, dict) or any(reply.get(key) != value for key, value in required.items()):
        raise ValueError("The Codex reply does not match the claimed role and launch settings")
    session = reply.get("agent_id")
    if not isinstance(session, str) or not re.fullmatch(
            r"(?:[A-Za-z0-9._:-]{1,180}|/root(?:/[A-Za-z0-9_-]{1,80}){1,8})", session):
        raise ValueError("The Codex reply requires the native subagent identity")
    if request["continuation"] and session != request["continuation"]:
        raise ValueError("Codex resume must reuse the retained native subagent")
    started = reply.get("started_at")
    if (type(started) not in (int, float) or not math.isfinite(started)
            or not claim_data["claimed_at"] <= started <= min(now, request["start_by"])
            or now > request["response_deadline"]):
        raise ValueError("The Codex subagent reply is outside the reserved launch or response deadline")
    raw, quota = reply.get("result"), reply.get("quota")
    if (raw is None) == (quota is None):
        raise ValueError("Supply the raw native Codex response or its observed quota stop")
    if raw is not None and (not isinstance(raw, str) or len(raw.encode()) > 4 * 1024 * 1024):
        raise ValueError("The original Codex subagent response must be bounded JSON text")
    if quota is not None:
        return _replay_quota(reply)[1]
    return None


def submit(agent_dir, reply):
    directory = _directory(agent_dir)
    with _lock(directory):
        folder, request = _current(directory)
        now = time.time()
        if not request or _state(folder, request, now) != "claimed":
            raise ValueError("No claimed Codex agent request can receive a response")
        _require_controller(directory, request)
        claim_data = _read(folder / "claim.json")
        quota_turn = _reply_matches(reply, request, claim_data, now)
        if quota_turn is not None:
            _remember_quota_turn(directory, request["id"], reply["agent_id"], quota_turn)
        _write(folder / "reply.json", {"submitted_at": now, "reply": reply})
        return {"status": "answered", "request_id": request["id"]}


def unresolved_claim(agent_dir):
    directory = no_links(Path(agent_dir).absolute())
    if not directory.exists():
        return None
    with _lock(_directory(directory)):
        folder, request = _current(directory)
        if request and _state(folder, request, time.time()) in {"claimed", "stop-required"}:
            return request["id"]
    return None


def reconciled(agent_dir, request_id):
    directory = no_links(Path(agent_dir).absolute())
    if not directory.exists():
        return False
    try:
        folder = _request_dir(_directory(directory), request_id)
        record = _read(folder / "reconciliation.json")
    except FileNotFoundError:
        return False
    return record["request_id"] == request_id and record["disposition"] in {"interrupted", "terminal", "not-dispatched"}


def reconcile(agent_dir, observation):
    directory = _directory(agent_dir)
    with _lock(directory):
        folder, request = _current(directory)
        if (request is None or request["id"] != observation.get("request_id")
                or _state(folder, request, time.time()) not in {"claimed", "stop-required"}):
            raise ValueError("There is no unresolved Codex agent claim to reconcile")
        agent = observation.get("agent_id")
        disposition = observation.get("disposition")
        reason = observation.get("reason")
        if disposition == "not-dispatched":
            if agent is not None or not isinstance(reason, str) or not 0 < len(reason.strip()) <= 1000:
                raise ValueError("Record the observed reason the role was never dispatched, without an agent ID")
        else:
            if (not isinstance(agent, str) or not re.fullmatch(
                    r"(?:[A-Za-z0-9._:-]{1,180}|/root(?:/[A-Za-z0-9_-]{1,80}){1,8})", agent)
                    or disposition not in {"interrupted", "terminal"}):
                raise ValueError("Reconciliation requires the observed terminal disposition and native agent identity")
            if request["continuation"] and request["continuation"] != agent:
                raise ValueError("Reconciliation must name the retained native subagent")
        record = {"request_id": request["id"], "agent_id": agent, "disposition": disposition, "observed_at": time.time()}
        if disposition == "not-dispatched":
            record["reason"] = reason.strip()
        _write(folder / "reconciliation.json", record)
        return {"status": "reconciled", **record}


def _request(request, now):
    from .benchmark_clients import _checkpoint_session

    phase = request["phase"]
    workspace = str(Path(request["workspace"]).resolve(strict=True))
    message = (
        f"Act as the benchmark {phase} for the isolated checkout {workspace}. "
        "Use only this checkout and the inputs in this message. Do not write files, launch tools that "
        "change state, access other checkouts or evidence, or start agents. "
        f"{ROLE_OUTPUT[phase]} Return only the JSON response.\n\n{request['prompt']}"
    )
    deadline = now + request["timeout"]
    if request.get("deadline") is not None:
        deadline = min(deadline, request["deadline"])
    start_by = request.get("start_by")
    treatment = request["treatment_instructions"]
    return {
        "schema": SCHEMA, "id": uuid.uuid4().hex, "phase": phase, "workspace": workspace,
        "controller_pid": os.getpid(),
        "model": request["model"], "effort": request["harness"]["effort"], "workflow": request["workflow"],
        "message": message, "prompt_sha256": hashlib.sha256(message.encode()).hexdigest(),
        "treatment_sha256": hashlib.sha256(treatment.encode()).hexdigest() if treatment is not None else None,
        "continuation": _checkpoint_session(request["checkpoint"], provider="codex"),
        "start_by": deadline if start_by is None else min(start_by, deadline), "response_deadline": deadline,
    }


def _frames(request, reply):
    session = reply["agent_id"]
    evidence = {"kind": NATIVE_KIND, "role": request["phase"], "name": session,
                "request_id": request["id"], "prompt_sha256": request["prompt_sha256"]}
    effective = {"thread": {"id": session}, "model": request["model"], "reasoningEffort": request["effort"],
                 "workflow": request["workflow"], "modelProvider": "openai", "native_agent": evidence,
                 "treatment": {"mode": request["workflow"], "activation": ACTIVATION,
                               "sha256": request["treatment_sha256"]}}
    events = [{"id": 10, "result": effective}]
    if reply.get("quota") is not None:
        return [*events, *reply["quota"]["events"]]
    events.append({"method": "item/completed", "params": {
        "threadId": session, "item": {"type": "agentMessage", "text": reply["result"]},
    }})
    events.append({"method": "turn/completed", "params": {"threadId": session, "turn": {"status": "completed"}}})
    return events


def exchange(agent_dir, request):
    from .benchmark_clients import AdmissionExpired, ClientError

    if agent_dir is None:
        raise ClientError("A supervising Codex chat is required for native subagent dispatch")
    directory = _directory(agent_dir, create=True)
    with _lock(directory):
        payload = _request(request, time.time())
        if time.time() >= payload["start_by"]:
            raise AdmissionExpired("Matched-block admission expired before Codex subagent dispatch")
        folder = directory / payload["id"]
        folder.mkdir(mode=0o700)
        _write(folder / "request.json", payload)
        _write(directory / "current.json", {"id": payload["id"]})
    while True:
        with _lock(directory):
            now = time.time()
            if (folder / "reply.json").exists():
                reply = _read(folder / "reply.json")["reply"]
                return _frames(payload, reply)
            if now > payload["start_by"] and not (folder / "claim.json").exists():
                raise AdmissionExpired("The supervisor did not claim the Codex subagent before its start deadline")
            if (folder / "reconciliation.json").exists() or now > payload["response_deadline"]:
                raise AgentReconciliationRequired(payload["id"])
        time.sleep(min(0.2, max(0, payload["response_deadline"] - time.time())))


def verify_receipt(agent_dir, native_agent, session, model, effort, phase, treatment_digest, workspace):
    directory = _directory(agent_dir)
    folder = _request_dir(directory, native_agent["request_id"])
    request = _read(folder / "request.json")
    claim_data = _read(folder / "claim.json")
    original = _read(folder / "reply.json")
    reply = original["reply"]
    prompt = json.loads(request["message"].split("Return only the JSON response.\n\n", 1)[1])
    instructions = prompt.get("flightcheck_instructions")
    instructions_sha = hashlib.sha256(instructions.encode()).hexdigest() if instructions is not None else None
    if (request["workspace"] != str(Path(workspace).resolve())
            or instructions_sha != treatment_digest or request.get("schema") != SCHEMA or request["id"] != folder.name or
            native_agent != {"kind": NATIVE_KIND, "role": phase, "name": session,
                             "request_id": request["id"], "prompt_sha256": request["prompt_sha256"]} or
            (request["model"], request["effort"], request["phase"], request["treatment_sha256"]) !=
            (model, effort, phase, treatment_digest) or
            hashlib.sha256(request["message"].encode()).hexdigest() != request["prompt_sha256"] or
            (claim_data["request_id"], claim_data["prompt_sha256"]) != (request["id"], request["prompt_sha256"]) or
            reply["agent_id"] != session):
        raise ValueError("The original supervising-chat subagent receipt does not match the qualified role")
    _reply_matches(reply, request, claim_data, original["submitted_at"])
    return reply
