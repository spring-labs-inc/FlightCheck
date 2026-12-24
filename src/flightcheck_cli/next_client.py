"""Thin common local adapter for ordinary Codex and Claude Code sessions."""
import argparse
from http.client import HTTPException
import json
import os
from pathlib import Path
import secrets
import subprocess
import time
from types import SimpleNamespace
import uuid

from . import next_review as decisions
from . import next_qualification as qualification
from .next_card import CardStore, credential
from .next_controller import Blocked, Controller, atomic_write, locked


CLIENTS = {"codex": "CODEX_THREAD_ID", "claude": "CLAUDE_CODE_SESSION_ID"}


def session_identity(client, explicit=None):
    native = os.environ.get(CLIENTS[client]) if client in CLIENTS else None
    declared = explicit or os.environ.get("FLIGHTCHECK_NEXT_SESSION_ID")
    if native and declared and native != declared:
        raise Blocked("Declared session differs from the available native client identity")
    identity = native or declared
    if not decisions.text(identity, 128):
        raise Blocked("Use the native or explicitly provisioned local session identity")
    return identity


class Adapter:
    def __init__(self, controller, client, session, producer_key=None):
        self.controller = Controller(controller.root, controller.directory, engineer={"client": client, "session": session})
        self.client = client
        self.session = session
        self.producer_key = producer_key
        self.operations = []
        self.card = None
        self.viewing = None

    def authorize_session(self, authority):
        if not authority or authority.get("engineer") != {"client": self.client, "session": self.session}:
            raise Blocked("Adapter requires the captured owner-authorized engineering session")

    def request(self, state, **fields):
        return SimpleNamespace(flight=state["flight_id"], expected_revision=state["revision"], request_id=str(uuid.uuid4()), **fields)

    def publish(self):
        """An explicit adapter/owned native producer observation; never a listener renewal."""
        self.operations.append("card.publish")
        try:
            state = self.controller.load()
            self.controller.ensure_engineer(state)
            identity = state["flight_id"]
            store = CardStore(self.controller.directory)
            path = self.producer_key or self.controller.directory / ("adapter-" + identity + ".producer-key")
            if not path.exists() and self.producer_key is None:
                if store.path(identity).exists():
                    raise Blocked("Existing card requires its originally authorized producer credential")
                try:
                    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600), "wb") as stream:
                        stream.write(secrets.token_bytes(32))
                        stream.flush()
                        os.fsync(stream.fileno())
                except FileExistsError:
                    pass
            self.card = store.publish(self.controller, identity, credential(path))
        except (Blocked, ValueError, OSError, TypeError, KeyError, subprocess.TimeoutExpired) as error:
            self.card = {"warning": str(error)[:180]}

    def status(self, resume=False):
        self.operations.append("resume" if resume else "status")
        return self.controller.status(resume=resume)

    def publish_if_needed(self, state, *, renew_expired=False):
        if state["next_action"]["command"] != "resume":
            try:
                store = CardStore(self.controller.directory)
                record = store.load(state["flight_id"])
                snapshot = record["snapshot"]
                # Only explicit authorized resume can refresh an unchanged expired projection.
                expired_resume = renew_expired and store.clock() >= record["expires_at"]
                if snapshot["data"]["state_revision"] == state["revision"] and not expired_resume:
                    self.card = {"flight_id": state["flight_id"], "publication_revision": snapshot["publication_revision"],
                                 "published_at": snapshot["published_at"], "producer_expires_at": record["expires_at"],
                                 "observation_only": True}
                    return
            except (Blocked, OSError, ValueError, KeyError, TypeError):
                pass
        self.publish()

    def mutate(self, state, operation, **payload):
        self.operations.append(operation + ("." + payload["kind"] if operation == "progress" else ""))
        return self.controller.mutate(self.request(state), operation, payload)

    def result(self, state, *, pending=None, error=None):
        summary = {key: state[key] for key in ("flight_id", "engineering_session", "revision", "work_revision", "stage", "policy", "candidate", "qualification",
                                              "early_judgment", "final_judgment", "result", "next_action", "reason", "open_findings", "review_provenance", "open_finding_summaries")}
        plan = state["qualification_plan"]
        summary["qualification_plan"] = {key: plan[key] for key in ("required_identities", "covered_identities", "required_complete", "comprehensive_complete", "reused_obligations", "native_attempts")}
        result = {"ok": error is None, "client": self.client, "state": summary, "decision_request": pending, "decision_error": error,
                  "card": self.card, "native_operations": self.operations, "native_operation_count": len(self.operations)}
        if self.viewing is not None:
            result["viewing"] = self.viewing
        return result

    def reconcile_viewing_intent(self, state, *, initial=False):
        # Engineering commands register local intent. The configured connector owns network activity.
        from .next_viewing import activate_view, resume_view
        try:
            self.viewing = (activate_view if initial else resume_view)(self.controller, state["flight_id"])
        except (Blocked, OSError, HTTPException, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
            self.viewing = {"warning": str(error)[:180]}

    def start(self, raw, plan_reference=None):
        self.authorize_session(raw.get("authority"))
        self.operations.append("start")
        state = self.controller.start(raw)
        if not state["replayed"]:
            self.publish()  # Establish independent availability before driving workflow observations.
        self.reconcile_viewing_intent(state, initial=True)
        if plan_reference and state["stage"] == "PLAN":
            state = self.mutate(state, "progress", kind="plan", reference=plan_reference, surface=None)
        result = self.drive(state)
        if self.viewing is not None and self.viewing.get("warning") and self.card and not self.card.get("warning"):
            self.reconcile_viewing_intent(state, initial=True)
            result["viewing"] = self.viewing
        return result

    def progress(self, kind, reference, surface=None):
        state = self.status(resume=True)
        state = self.mutate(state, "progress", kind=kind, reference=reference, surface=surface)
        return self.drive(state)

    def drive(self, state, retry=False, *, renew_expired=False):
        """Mechanically advance only supported actions; return at work, signed decisions or native failures."""
        max_actions = len(state["qualification_plan"]["obligations"]) + 36
        for _ in range(max_actions):
            action = state["next_action"]
            command, kind = action["command"], action.get("kind")
            if command == "next":
                state = self.mutate(state, "next")
                continue
            if command == "check":
                check = next(item for item in state["checks"] if item["id"] == action["id"])
                if check["outcome"] != "PENDING" and not retry:
                    break
                self.operations.append("check")
                state = self.controller.check(self.request(state, id=action["id"], rerun=retry), native_activity=self.publish)
                retry = False
                # A newly failed check is returned to engineering; nothing automatically reruns failures.
                current = next(item for item in state["checks"] if item["id"] == action["id"])
                if current["outcome"] != "PASSED":
                    break
                continue
            if command == "review" or action.get("owner_decision_required") and command == "progress":
                self.operations.append("decision.prepare")
                pending = decisions.prepare(self.controller)
                if not Path(pending["response"]).exists():
                    state = self.status()
                    if state["stage"] != pending["stage"] or state["work_revision"] != pending["work_revision"]:
                        continue
                    self.publish_if_needed(state, renew_expired=renew_expired)
                    return self.result(self.status(), pending=pending)
                self.operations.append("decision.consume")
                try:
                    state = decisions.submit(self.controller, pending["response"])
                except (Blocked, ValueError, OSError) as error:
                    state = self.status()
                    self.publish_if_needed(state)
                    return self.result(state, error=str(error)[:300])
                continue
            if command == "progress" and kind == "repair":
                state = self.mutate(state, "progress", kind="repair", reference="Current independent review requires repair", surface=None)
                continue
            break
        self.publish_if_needed(state, renew_expired=renew_expired)
        return self.result(self.status())

    def resume(self, retry=False):
        state = self.status(resume=True)
        self.reconcile_viewing_intent(state)
        return self.drive(state, retry=retry, renew_expired=True)

    def wait(self, seconds):
        """One bounded native wait for an admitted check or paired decision response."""
        if not 0 < seconds <= 3600:
            raise Blocked("Native wait must be between 1 and 3600 seconds")
        state = self.status(resume=True)
        if state["next_action"]["command"] != "resume":
            result = self.drive(state)
            pending = result["decision_request"]
            if not pending:
                return result
            self.operations.append("decision.wait")
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                if Path(pending["response"]).exists():
                    break
                time.sleep(0.25)
            # Reconcile a decision or timeout without granting idle waiting producer authority.
            return self.drive(self.status(resume=True))
        self.operations.append("native.wait")
        end = time.monotonic() + seconds
        next_heartbeat = time.monotonic() + 10
        while time.monotonic() < end:
            try:
                with locked(self.controller.run_lock, nonblocking=True):
                    break
            except Blocked:
                if time.monotonic() >= next_heartbeat:
                    self.publish()
                    next_heartbeat += 10
                time.sleep(0.25)
        return self.drive(self.status(resume=True))


def parser():
    root = argparse.ArgumentParser(description="FlightCheck-Next common local client adapter and native decision signer")
    root.add_argument("--client", choices=tuple(CLIENTS), help="Captured local engineering or signer client")
    root.add_argument("--state-dir", help="Explicit private local Registry (or FLIGHTCHECK_NEXT_STATE_DIR)")
    root.add_argument("--checkout", default=".", help="Exact source checkout (default current directory)")
    root.add_argument("--producer-key", type=Path, help="Optional already-authorized private producer key")
    commands = root.add_subparsers(dest="command", required=True)
    start = commands.add_parser("start", help="Capture a signed scope and optionally complete Plan")
    start.add_argument("--contract", required=True, type=Path)
    start.add_argument("--plan-reference")
    progress = commands.add_parser("progress", help="Report ordinary engineering activity and advance natively")
    progress.add_argument("--kind", required=True, choices=("plan", "prototype", "implemented", "surface-change", "note"))
    progress.add_argument("--reference", required=True)
    progress.add_argument("--surface")
    resume = commands.add_parser("resume", help="Reconcile native work and consume matching signed decision responses")
    resume.add_argument("--retry", action="store_true", help="Explicit retry of the next failed or pending native check")
    wait = commands.add_parser("wait", help="Wait natively for admitted execution or a signed response and continue once")
    wait.add_argument("--seconds", type=int, default=30)
    commands.add_parser("status", help="Read the current local controller without renewed publication")
    authorize = commands.add_parser("authorize", help="Owner-only local signing of the exact prospective scope and policy")
    authorize.add_argument("--contract", required=True, type=Path)
    authorize.add_argument("--key", required=True, type=Path)
    authorize.add_argument("--output", required=True, type=Path)
    commands.add_parser("assignment", help="Read the current engineering assignment for owner recovery")
    replace = commands.add_parser("replace-session", help="Owner-only replacement of the current engineering session")
    replace.add_argument("--from-session", required=True, help="Expected current engineering session")
    replace.add_argument("--new-client", choices=tuple(CLIENTS), required=True)
    replace.add_argument("--new-session", required=True)
    replace.add_argument("--reason", required=True)
    replace.add_argument("--key", required=True, type=Path)
    reply = commands.add_parser("reply", help="Sign the decision against the exact private brief without manual IDs")
    reply.add_argument("--brief", required=True, type=Path)
    response = reply.add_mutually_exclusive_group(required=True)
    response.add_argument("--decision", type=Path)
    response.add_argument("--action", choices=("ui-approve", "ui-waive", "accept-observations"), help="Explicit owner decision without a JSON file")
    reply.add_argument("--reference", help="Actual owner decision reference (required with --action)")
    reply.add_argument("--key", required=True, type=Path)
    reply.add_argument("--session", help="Explicit signer session when no native client identity is available")
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "authorize":
            raw = json.loads(args.contract.read_text())
            with locked(args.output.with_suffix(".lock")):
                if args.output.exists():
                    raise Blocked("Signed contract already exists; do not replace it")
                atomic_write(args.output, decisions.authorize_contract(raw, args.key))
            result = {"ok": True, "signed_contract": str(args.output)}
        elif args.command in ("assignment", "replace-session"):
            directory = args.state_dir or os.environ.get("FLIGHTCHECK_NEXT_STATE_DIR")
            if not directory:
                raise Blocked("Select the existing private Registry")
            controller = Controller(args.checkout, directory)
            if args.command == "assignment":
                result = decisions.assignment(controller)
            else:
                result = decisions.replace_session(controller, args.from_session, args.new_client,
                                                   args.new_session, args.reason, args.key)
        elif args.command == "reply":
            session = session_identity(args.client, args.session)
            if args.action:
                if not decisions.text(args.reference):
                    raise Blocked("An explicit owner decision reference is required")
                decision = {"action": args.action, "reference": args.reference}
            else:
                if args.reference is not None:
                    raise Blocked("Use --reference with an owner --action")
                decision = json.loads(args.decision.read_text())
            path = decisions.sign_response(args.brief, decision, args.key, session)
            result = {"ok": True, "response": str(path)}
        else:
            directory = args.state_dir or os.environ.get("FLIGHTCHECK_NEXT_STATE_DIR")
            if not directory or args.client not in CLIENTS:
                raise Blocked("Select the captured client and private Registry")
            adapter = Adapter(Controller(args.checkout, directory), args.client, session_identity(args.client), args.producer_key)
            if args.command == "start":
                result = adapter.start(json.loads(args.contract.read_text()), args.plan_reference)
            elif args.command == "progress":
                result = adapter.progress(args.kind, args.reference, args.surface)
            elif args.command == "resume":
                result = adapter.resume(args.retry)
            elif args.command == "wait":
                result = adapter.wait(args.seconds)
            else:
                result = adapter.result(adapter.status())
        print(json.dumps(result, sort_keys=True))
        return 0 if result.get("ok") else 1
    except KeyboardInterrupt:
        print(json.dumps({"ok": False, "reason": "Interrupted; use the same local client context to resume"}))
        return 130
    except (Blocked, ValueError, OSError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        print(json.dumps({"ok": False, "reason": str(error)[:300]}, sort_keys=True))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
