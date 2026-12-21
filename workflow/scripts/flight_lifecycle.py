"""Bounded flight disposition through existing ownership and explicit grants.

Native clients remove their own worktrees. This module records a request and
observes its result; it is neither a worktree manager nor a retention scheduler.
Read-only planning/integration helpers never fetch or prune repository state.
"""

import argparse
from contextlib import ExitStack, contextmanager
import copy
from datetime import datetime
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import socket
import stat
import subprocess
import sys
import tempfile
import time
import tarfile

import launch_detection
from flight_associations import (AssociationError, Registry, encoded, no_links, repository_identity,
                                 reservation_conflicts)

PROTOCOL = "required-v1"
KINDS = {"worktree": "worktree", "temporary worktree": "worktree",
         "local_branch": "local_branch", "local branch": "local_branch",
         "remote_branch": "remote_branch", "actual remote branch": "remote_branch",
         "external_output": "external_output", "runtime_process": "runtime_process",
         "native_operation": "native_operation", "unresolved_native_operation": "native_operation"}
MAX_FILES = 10000
from project_config import DISPOSITION_REASONS

RETENTION_REASONS = DISPOSITION_REASONS


class LifecycleError(ValueError):
    pass


class _Preserve(LifecycleError):
    def __init__(self, code, message, operation_state="blocked"):
        super().__init__(message)
        self.code, self.operation_state = code, operation_state


class _RequiredVerification(_Preserve):
    def __init__(self, message, operation_state="blocked", reason_code="required_verification"):
        super().__init__(reason_code, message, operation_state)


def _required_verification(verify, *args, operation_state="blocked", **kwargs):
    """Retention cannot waive evidence required to rely on a removal outcome."""
    try:
        return verify(*args, **kwargs)
    except _RequiredVerification:
        raise
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, tarfile.TarError) as error:
        raise _RequiredVerification("Required disposition evidence could not be verified: " + str(error),
                                    operation_state) from error


def _lexists(path):
    """Only an actual missing entry establishes absence; unreadable is unknown."""
    try:
        os.lstat(path)
    except FileNotFoundError:
        return False
    return True


def _text(value, name):
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise LifecycleError(name + " must be explicit nonempty text")
    return value


def _hash(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def _oid(value, name="commit"):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", value):
        raise LifecycleError(name + " must be an exact object id")
    return value


def _registry(value):
    return value if isinstance(value, Registry) else Registry(Path(value).expanduser().resolve())


def _git(root, *args, required=True, timeout=10, settings=()):
    try:
        options = [argument for setting in settings for argument in ("-c", setting)]
        result = subprocess.run(["git", "--no-optional-locks", "-c", "core.fsmonitor=false", *options, "-C", str(root), *args],
                                stdin=subprocess.DEVNULL, capture_output=True,
                                env=dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1"), timeout=timeout)
    except (OSError, subprocess.SubprocessError) as error:
        raise LifecycleError("Git observation/action unavailable: " + str(error)) from error
    if required and result.returncode:
        raise LifecycleError("Git " + args[0] + " failed: " + os.fsdecode(result.stderr).strip())
    return result


def _out(root, *args):
    return os.fsdecode(_git(root, *args).stdout).strip()


def _resolve(root, reference):
    result = _git(root, "rev-parse", "--verify", "--end-of-options", reference + "^{commit}", required=False)
    return os.fsdecode(result.stdout).strip() if result.returncode == 0 else None


def _local_ref(root, reference):
    probe = _git(root, "show-ref", "--verify", "--quiet", reference, required=False)
    if probe.returncode == 1:
        return None
    if probe.returncode:
        raise LifecycleError("Local ref state is unavailable; absence is not established")
    symbolic = _git(root, "symbolic-ref", "--quiet", reference, required=False)
    if symbolic.returncode == 0:
        raise LifecycleError("Symbolic branch ownership is ambiguous; preserve it")
    return _oid(_out(root, "show-ref", "--verify", "--hash", reference))


def _ancestor(root, previous, current):
    return _git(root, "merge-base", "--is-ancestor", previous, current, required=False).returncode == 0


def _root(checkout, record):
    root = Path(checkout).resolve(strict=True)
    if _out(root, "rev-parse", "--show-toplevel") != str(root):
        raise LifecycleError("Control checkout must be the actual repository root")
    if repository_identity(root, record["repository"]["id"]) != record["repository"]:
        raise LifecycleError("Control checkout belongs to another repository/common Git directory")
    return root


def _read(registry, flight):
    registry = _registry(registry)
    state = registry.read()
    record = next((row for row in state["records"] if row["flight"] == flight), None)
    if record is None:
        raise LifecycleError("Flight ownership record is unavailable")
    return registry, state, copy.deepcopy(record)


def initialize(record):
    """Mark genuinely new adoption; no cleanup authority is created."""
    value = copy.deepcopy(record)
    # Reuse an explicit confirmed setup choice only at genuinely new adoption.
    # Existing frozen records require the append-only owner amendment route.
    if "cleanup" not in value and "retention" not in value.get("grants", {}):
        config = value.get("configuration", {}).get("values", {})
        approved = config.get("cleanup_policy", {}).get("deferred_disposition")
        field = config.get("_flightcheck", {}).get("fields", {}).get("cleanup_policy", {})
        if isinstance(approved, dict) and field.get("confirmed") is True:
            value["grants"]["retention"] = copy.deepcopy(approved)
    value.setdefault("cleanup", {"protocol": PROTOCOL, "state": "pending_authorization", "inventory": [], "operations": []})
    if not isinstance(value["cleanup"], dict) or value["cleanup"].get("protocol") != PROTOCOL:
        raise LifecycleError("New adoption cannot downgrade required cleanup")
    return value


def launch(checkout, registry, repository_id, *, issues=(), pull_requests=(), current_flight=None):
    return launch_detection.detect(checkout, registry, repository_id, issues=issues,
                                   pull_requests=pull_requests, current_flight=current_flight)


def _ref(value):
    _text(value, "branch ref")
    if not value.startswith("refs/heads/"):
        raise LifecycleError("Cleanup branch must name an actual refs/heads/ ref, not a tracking ref")
    result = subprocess.run(["git", "check-ref-format", value], capture_output=True)
    if result.returncode:
        raise LifecycleError("Invalid branch ref")
    return value


def _relative(value):
    _text(value, "relative file")
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or str(path) != value or value == ".":
        raise LifecycleError("Preservation paths must be normalized relative files")
    return value


def _prefixes(values):
    if not isinstance(values, list):
        raise LifecycleError("owned_ignored_prefixes must be an explicit list")
    result = []
    for value in values:
        _relative(value.rstrip("/"))
        if any(char in value for char in "*?[\\"):
            raise LifecycleError("Ignored ownership prefixes cannot be globs")
        result.append(value)
    return sorted(set(result))


def _artifact(value):
    if not isinstance(value, dict) or value.get("kind") not in KINDS:
        raise LifecycleError("Cleanup inventory requires explicit artifact kinds")
    kind = KINDS[value["kind"]]
    identity = value.get("identity") or value.get("path" if kind in ("worktree", "external_output", "runtime_process") else "ref")
    if kind == "worktree":
        _text(identity, "worktree path")
        if not Path(identity).is_absolute():
            raise LifecycleError("Worktree identity must be absolute")
        identity = str(Path(identity).resolve())
    elif kind in ("external_output", "runtime_process"):
        path = Path(_text(identity, "private artifact path"))
        if not path.is_absolute() or str(path) != identity or ".." in path.parts:
            raise LifecycleError("External output requires an exact absolute path")
    elif kind != "native_operation":
        identity = _ref(identity)
    else:
        _text(identity, "native operation identity")
    remote = _text(value.get("remote"), "remote") if kind == "remote_branch" else None
    key = {"kind": kind, "identity": identity, "remote": remote}
    identifier = value.get("id") or "artifact-" + _hash(key)[:16]
    if not isinstance(identifier, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", identifier):
        raise LifecycleError("Artifact id is invalid")
    result = dict(key, id=identifier, owned_ignored_prefixes=_prefixes(value.get("owned_ignored_prefixes", [])))
    if kind == "runtime_process":
        runtime_digest = value.get("runtime_sha256")
        if (not isinstance(runtime_digest, str) or not re.fullmatch("[a-f0-9]{64}", runtime_digest)
                or value.get("runtime_kind") not in ("monitor", "listener", "supervisor", "forward")
                or result["owned_ignored_prefixes"]):
            raise LifecycleError("Runtime cleanup needs the exact registered generation and kind")
        result.update(runtime_sha256=runtime_digest, runtime_kind=value["runtime_kind"])
    if kind == "external_output":
        producer = value.get("producer")
        if (not isinstance(producer, dict) or set(producer) != {"reference", "sha256"}
                or not isinstance(producer["sha256"], str) or not re.fullmatch("[a-f0-9]{64}", producer["sha256"])
                or not Path(_text(producer["reference"], "output producer receipt")).is_absolute()
                or result["owned_ignored_prefixes"] or value.get("retain")):
            raise LifecycleError("External output requires exact private producer evidence and removal scope")
        result["producer"] = copy.deepcopy(producer)
    if "retain" in value:
        if type(value["retain"]) is not bool:
            raise LifecycleError("Retention intent must be a boolean")
        if value["retain"]:
            if kind == "native_operation" or result["owned_ignored_prefixes"] or "git_managed" in value:
                raise LifecycleError("Maintenance retention requires an observed artifact with no removal claims")
            result["retain"] = True
    if "git_managed" in value:
        if kind != "worktree" or type(value["git_managed"]) is not bool:
            raise LifecycleError("git_managed must explicitly classify a worktree")
        result["git_managed"] = value["git_managed"]
    if kind == "native_operation":
        if value.get("outcome") not in ("unknown", "failed"):
            raise LifecycleError("Unresolved native operations must retain failed or unknown outcomes")
        result.update(client=_text(value.get("client"), "native client"),
                      requested_name=_text(value.get("requested_name"), "requested native name"),
                      outcome=value["outcome"],
                      observation_reference=_text(value.get("observation_reference"), "native observation reference"))
        reservations = value.get("reservations")
        if not isinstance(reservations, dict) or set(reservations) - {"paths", "refs", "names"}:
            raise LifecycleError("Native operations require explicit known reservations")
        result["reservations"] = {}
        for field in ("paths", "refs", "names"):
            entries = reservations.get(field, [])
            if not isinstance(entries, list) or any(not isinstance(x, str) or not x or "\0" in x for x in entries):
                raise LifecycleError("Malformed native reservation " + field)
            if field == "paths":
                if any(not Path(x).is_absolute() for x in entries):
                    raise LifecycleError("Reserved paths must be absolute known targets")
                entries = [str(Path(x).resolve()) for x in entries]
            elif field == "refs":
                entries = [_ref(x) for x in entries]
            result["reservations"][field] = sorted(set(entries))
        if result["requested_name"] not in result["reservations"]["names"]:
            raise LifecycleError("The unresolved native request name must remain reserved")
    return result


def _approved_retention(record):
    value = record["grants"].get("retention")
    if value is None:
        return None
    if (not isinstance(value, dict) or value.get("schema") != 1 or value.get("authority") != "owner"
            or not isinstance(value.get("allowed_reasons"), dict) or not value["allowed_reasons"]
            or set(value["allowed_reasons"]) - RETENTION_REASONS):
        raise LifecycleError("Retention needs an explicit scoped owner policy with supported reasons")
    _text(value.get("reference"), "owner retention reference")
    for rule in value["allowed_reasons"].values():
        if not isinstance(rule, dict):
            raise LifecycleError("Each retention reason needs next-action responsibility")
        _text(rule.get("next_action"), "retention next action")
        _text(rule.get("responsible"), "retention responsible party")
    return copy.deepcopy(value)


def _retention_policy(record):
    registration = record["cleanup"].get("registration", {})
    frozen = registration.get("retention_policy")
    if frozen is not None and (registration.get("retention_policy_sha256") != _hash(frozen)
                               or _approved_retention(record) != frozen):
        raise LifecycleError("Registered retention policy changed; preserve its setup decision")
    result = copy.deepcopy(frozen)
    for amendment in record["cleanup"].get("owner_amendments", []):
        decision = amendment.get("decision", {})
        if decision.get("kind") != "deferred-disposition":
            continue
        _amendment_scope(record, decision)
        check = copy.deepcopy(record)
        check["grants"]["retention"] = decision.get("retention")
        policy = _approved_retention(check)
        if result is None:
            result = {"schema": 1, "authority": "owner", "reference": "Explicit scoped owner amendments", "allowed_reasons": {}}
        for item in decision["artifacts"]:
            result.setdefault("artifact_policies", {})[item["id"]] = policy
    return result


def _artifact_policy(retention, identifier):
    return retention.get("artifact_policies", {}).get(identifier, retention) if retention else None


def _key(value):
    return value["kind"], value["identity"], value.get("remote")


def _grant(record, reference):
    matches = [grant for grant in record["grants"].get("cleanup", [])
               if isinstance(grant, dict) and grant.get("authority") == "owner" and grant.get("reference") == reference]
    if len(matches) != 1 or not isinstance(matches[0].get("inventory"), list) or not matches[0]["inventory"]:
        raise LifecycleError("Concrete cleanup inventory is not covered by an explicit current owner grant")
    grant = matches[0]
    if "landing_choice" in grant and (grant["landing_choice"] != "Land and clean up"
            or grant.get("flight") != record["flight"] or grant.get("repository") != record["repository"]
            or grant.get("target") != _target_branch(record["delivery"].get("target"))):
        raise LifecycleError("Combined cleanup grant does not match this flight, repository and target")
    return grant


def _manual_grant(record):
    registration = record.get("cleanup", {}).get("registration", {})
    return registration.get("post_merge_manual") or registration.get("synthetic_manual")


def _disposition_grant(record, reference, requested):
    manual = _manual_grant(record)
    if manual is not None:
        if reference != manual["reference"]:
            raise LifecycleError("Owner-performed cleanup requires its exact recorded authorization")
        return manual
    if all(row.get("retain") for row in requested):
        retention = _approved_retention(record)
        if retention is None or retention["reference"] != reference:
            raise LifecycleError("Retention-only inventory requires its recorded owner policy reference")
        return None
    return _grant(record, reference)


def _maintenance_scope(record, retention, authorized):
    if retention is None or "retain_for_maintenance" not in retention["allowed_reasons"]:
        return set()
    if "inventory" in retention:
        rows = retention["inventory"]
        if not isinstance(rows, list) or not rows:
            raise LifecycleError("Scoped maintenance retention requires a concrete owner inventory")
        expected = {_key(_artifact(row)) for row in rows}
        if len(expected) != len(rows) or expected & authorized:
            raise LifecycleError("Exact owner retention inventory has duplicate or conflicting artifact authority")
        return expected
    checkout = record["checkout"]
    expected = {("worktree", checkout["path"], None)}
    branch = checkout["branch"]
    retain_remote = retention.get("include_remote_topic", False)
    if type(retain_remote) is not bool or (retain_remote and not branch):
        raise LifecycleError("Standing remote retention requires an explicit choice and an exact named topic")
    if branch:
        ref = _ref("refs/heads/" + branch)
        expected.add(("local_branch", ref, None))
        if retain_remote:
            expected.add(("remote_branch", ref, "origin"))
    return expected - authorized


def _endpoint_repository(endpoint):
    """Canonical provider identity, never a branch prefix or fetch alias."""
    from urllib.parse import urlparse
    match = re.fullmatch(r"git@github\.com:([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?", endpoint)
    if match:
        return match.group(1)
    parsed = urlparse(endpoint)
    try:
        port = parsed.port
    except ValueError as error:
        raise LifecycleError("Invalid remote endpoint port") from error
    if (parsed.hostname != "github.com" or parsed.scheme not in ("https", "ssh")
            or parsed.password is not None or parsed.query or parsed.fragment
            or parsed.username not in ((None,) if parsed.scheme == "https" else (None, "git"))
            or port not in (None, 443 if parsed.scheme == "https" else 22)):
        raise LifecycleError("Cleanup requires a canonical, credential-free supported push endpoint")
    name = parsed.path.lstrip("/")
    if name.endswith(".git"):
        name = name[:-4]
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", name) or any(p in (".", "..") for p in name.split("/")):
        raise LifecycleError("Remote endpoint repository is invalid")
    return name


def _push_endpoint(root, remote, repository):
    urls = _out(root, "remote", "get-url", "--push", "--all", remote).splitlines()
    if len(urls) != 1 or _endpoint_repository(urls[0]).lower() != repository.lower():
        raise LifecycleError("Actual push endpoint does not uniquely match the authorized repository")
    return urls[0]


def _required_remote_endpoint(root, record, item):
    endpoint = _required_verification(_push_endpoint, root, item["remote"], record["repository"]["id"])
    if endpoint != item["endpoint"]:
        raise _RequiredVerification("Current push endpoint differs from the registered remote binding")
    return endpoint


def _advertised(root, endpoint, ref, *, pin_endpoint=False):
    settings = ()
    remote = endpoint
    if pin_endpoint:
        # Git applies one longest-prefix rewrite to ls-remote's input. Resolve
        # a fresh, fully matched alias directly to the already verified URL.
        # Passing that URL as input would let Git rewrite it a second time.
        remote = "flightcheck-" + os.urandom(16).hex() + ":"
        settings = (f"url.{endpoint}.insteadOf={remote}", f"http.{endpoint}.followRedirects=false")
    result = _git(root, "ls-remote", "--refs", remote, ref, settings=settings)
    rows = [row.split("\t") for row in os.fsdecode(result.stdout).splitlines()]
    if any(len(row) != 2 or row[1] != ref for row in rows) or len(rows) > 1:
        raise LifecycleError("Ambiguous actual remote ref observation")
    return _oid(rows[0][0]) if rows else None


def _runtime_module():
    base = Path(__file__).resolve().parents[1]
    source = (base if base.name == ".flightcheck" else base.parent) / "status-card" / "runtime_resources.py"
    spec = importlib.util.spec_from_file_location("flight_runtime_resources", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _runtime_card_roots(registry, record):
    namespace = hashlib.sha256(os.fsencode(record["repository"]["git_common_dir"])).hexdigest()[:24]
    configured = Path(record["configuration"]["values"]["evidence_dir"]) / "status-card" / namespace
    roots = {registry.directory.parent / "tasks" / record["card"], configured / "tasks" / record["card"]}
    if os.environ.get("FLIGHTCHECK_STATE_DIR"):
        roots.add(Path(os.environ["FLIGHTCHECK_STATE_DIR"]).resolve() / namespace / "tasks" / record["card"])
    return roots


def _runtime_scope(registry, record, item):
    runtime = _runtime_module()
    path = Path(item["identity"])
    resource = runtime.read_record(path)
    owner = Path(resource["owner"])
    owned_checkouts = {row["path"] for row in (record["checkout"], *record["children"])}
    if (resource.get("task") != record["card"] or resource.get("scope") != str(owner)
            or path.parent != owner / "runtime-resources" or resource.get("kind") != item["runtime_kind"]
            or runtime.digest(resource) != item["runtime_sha256"]):
        raise LifecycleError("Runtime generation does not match the selected flight and frozen grant")
    binding = owner / runtime.LOCAL_LEDGER_BINDING
    if resource.get("local_binding") or binding.exists() or binding.is_symlink():
        runtime.verify_local_ledger(owner)
    if resource["kind"] in ("listener", "monitor"):
        if owner not in _runtime_card_roots(registry, record) or (resource.get("checkout") is not None
                and resource["checkout"] not in owned_checkouts):
            raise LifecycleError("Runtime card owner does not match the registered flight")
    else:
        # A route on another browser machine is never targeted by worker-local
        # cleanup. On the same host verify the actual private connector binding.
        bases = {registry.directory.parent.parent, Path(record["configuration"]["values"]["evidence_dir"]) / "status-card"}
        if os.environ.get("FLIGHTCHECK_STATE_DIR"):
            bases.add(Path(os.environ["FLIGHTCHECK_STATE_DIR"]).resolve())
        if owner.parent not in {base / "connections" for base in bases} or resource.get("checkout") not in owned_checkouts:
            raise LifecycleError("Connector runtime does not match the flight checkout and local connection state")
        # An already verified absent generation remains historical evidence
        # even after a newer connection takes its place. Current ownership is
        # required before requesting any running generation to stop.
        if runtime.reconcile(path, scope=owner)["state"] != "absent":
            connection = runtime.read_record(owner / "connection.json")
            context = connection.get("confirmation", {}).get("context", {})
            field = "pid" if resource["kind"] == "forward" else "supervisor_pid"
            checkout = next(row for row in (record["checkout"], *record["children"]) if row["path"] == resource["checkout"])
            if (connection.get("task") != record["card"] or context.get("repository") != record["repository"]["git_common_dir"]
                    or context.get("host") != checkout.get("execution_host")
                    or connection.get(field) != resource["process"]["pid"]
                    or (resource["kind"] == "forward" and connection.get("local_port") != resource["port"])):
                raise LifecycleError("Connector ownership, endpoint or verified project identity changed")
    return runtime, path, owner



def reconcile_runtime_ledger(control_checkout, registry, flight, decision, *, policy=None):
    """Apply a narrowly scoped owner reconciliation to an active or verified merged flight's card."""
    import checkout_guard
    registry, state, record = _read(registry, flight)
    root = _landing_control(control_checkout, record)
    required = {"schema", "authority", "reference", "flight", "repository", "candidate", "owner",
                "original_binding_sha256", "observed_identity"}
    if (not isinstance(decision, dict) or set(decision) != required or decision["schema"] != 1
            or decision["authority"] != "owner" or decision["flight"] != flight
            or decision["repository"] != record["repository"]):
        raise LifecycleError("Exact owner runtime ledger reconciliation decision required")
    _text(decision["reference"], "owner runtime reconciliation reference")
    owner = Path(_text(decision["owner"], "card owner path"))
    if owner not in _runtime_card_roots(registry, record):
        raise LifecycleError("Runtime ledger owner does not match the selected flight card")
    candidate = _oid(decision["candidate"], "owner-approved source candidate")

    def validate_current():
        phase = "review"
        if record["lifecycle"]["state"] == "merged":
            landing = record.get("landing") or {}
            delivery = landing.get("verified_delivery") or {}
            prepared = landing.get("merged_preparation") or {}
            if (delivery.get("head") != candidate or prepared.get("head") != candidate
                    or prepared.get("pull_request") != delivery.get("pull_request")
                    or prepared.get("target") != delivery.get("target")):
                raise LifecycleError("Post-merge reconciliation requires the exact verified merged candidate")
            provider = _landing_pr(root, record, prepared["pull_request"], prepared["target"])
            if _normalize_delivery(provider, prepared["source_base"]) != delivery:
                raise LifecycleError("Actual provider no longer confirms the verified delivery")
            endpoint = _push_endpoint(root, "origin", record["repository"]["id"])
            if endpoint != prepared["endpoint"]:
                raise LifecycleError("Actual target endpoint changed since verified delivery")
            tip = _advertised(root, endpoint, "refs/heads/" + prepared["target"])
            integration = integration_status(root, candidate, prepared["target"], delivery=delivery,
                                             remote_observation={"available": True, "target_tip": tip})
            if not integration["verified"]:
                raise LifecycleError("Current merged candidate integration is unverified")
            phase = "runtime-reconciliation"
        context = checkout_guard.verify(record["checkout"]["path"], registry, flight, phase=phase, policy=policy)
        actual = context["checkout"]
        if (actual["commit"] != candidate or actual["dirty"] or actual["untracked"]
                or context["registry_revision"] != state["revision"]):
            raise LifecycleError("Current registered flight candidate or association changed")

    with _landing_execution(registry, flight):
        validate_current()
        checkouts = {row["path"] for row in (record["checkout"], *record["children"])}
        return _runtime_module().reconcile_local_ledger(owner, decision, task=record["card"], checkouts=checkouts,
                                                        validate_current=validate_current)


def runtime_inventory(control_checkout, registry, flight):
    """Read-only inventory of verifiably associated local task runtime records."""
    registry, state, record = _read(registry, flight)
    _root(control_checkout, record)
    if not record.get("card"):
        return {"flight": flight, "resources": [], "authority": "no associated card"}
    card_roots = _runtime_card_roots(registry, record)
    ledgers = {root / "runtime-resources" for root in card_roots}
    connection_roots = set()
    bases = {registry.directory.parent.parent, Path(record["configuration"]["values"]["evidence_dir"]) / "status-card"}
    if os.environ.get("FLIGHTCHECK_STATE_DIR"):
        bases.add(Path(os.environ["FLIGHTCHECK_STATE_DIR"]).resolve())
    runtime = _runtime_module()
    for base in bases:
        connections = base / "connections"
        connection_roots.update(path.parent for path in connections.glob("*/connection.json"))
        # A durable binding can survive the loss of both the mutable route
        # metadata and its runtime ledger. Discover it independently.
        connection_roots.update(path.parent for path in connections.glob("*/" + runtime.LOCAL_LEDGER_BINDING))
        ledgers.update(connections.glob("*/runtime-resources"))
    ledgers.update(owner / "runtime-resources" for owner in connection_roots)
    if not any(ledger.exists() for ledger in ledgers) and not any(root.exists() for root in card_roots) and not connection_roots:
        return {"flight": flight, "resources": [], "authority": "no registered local card runtime"}
    if any(other["flight"] != flight and other.get("card") == record["card"]
           and other["repository"] == record["repository"] and other["lifecycle"]["state"] != "closed"
           for other in state["records"]):
        return {"flight": flight, "resources": [{"state": "unresolved", "reason": "Another unfinished flight shares the card identity"}],
                "authority": "read-only inventory"}
    rows = []
    registered_running = {}
    owned_checkouts = {row["path"] for row in (record["checkout"], *record["children"])}

    def foreign_connector(ledger, resource):
        # Connection state is shared across repositories. Both independent
        # ownership observations must identify an unrelated route before its
        # generation can be excluded. A conflicting selected checkout blocks.
        if (ledger.parent in card_roots or resource.get("kind") not in ("supervisor", "forward")
                or resource.get("owner") != str(ledger.parent) or resource.get("scope") != str(ledger.parent)):
            return False
        checkout = resource.get("checkout")
        if not isinstance(checkout, str) or not Path(checkout).is_absolute() or checkout in owned_checkouts:
            return False
        try:
            connection = runtime.read_record(ledger.parent / "connection.json")
            context = connection.get("confirmation", {}).get("context", {})
            repository = context.get("repository")
            host = context.get("host")
            if (connection.get("task") != record["card"] or not isinstance(repository, str)
                    or not Path(repository).is_absolute() or repository == record["repository"]["git_common_dir"]
                    or not isinstance(host, str) or not host):
                return False
            if host == socket.gethostname():
                common = _out(checkout, "rev-parse", "--path-format=absolute", "--git-common-dir")
                if str(Path(common).resolve(strict=True)) != repository:
                    return False
            # Match a live registration to the independently confirmed route;
            # a verified absent generation remains historical evidence there.
            result = runtime.reconcile(ledger / (resource["id"] + ".json"), scope=ledger.parent)
            if result["resource"] != resource:
                return False
            if result["state"] == "absent":
                return True
            field = "pid" if resource["kind"] == "forward" else "supervisor_pid"
            return (result["state"] == "running" and connection.get(field) == resource["process"]["pid"]
                    and (resource["kind"] != "forward" or connection.get("local_port") == resource["port"]))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
            return False

    def selected_ledger(ledger, binding):
        if ledger.parent in card_roots:
            return True
        # A missing record cannot establish a foreign checkout through its
        # mutable connection metadata. An independently bound same-card claim
        # or an attributable connection therefore requires full ledger proof.
        try:
            claims = runtime.read_record(binding).get("ownership", {})
            if any(claim.get("task") == record["card"] for claim in claims.values()):
                return True
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        try:
            return runtime.read_record(ledger.parent / "connection.json").get("task") == record["card"]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return False  # Per-generation ownership checks still apply below.

    for ledger in sorted(ledgers):
        binding = ledger.parent / runtime.LOCAL_LEDGER_BINDING
        if (binding.exists() or binding.is_symlink()) and selected_ledger(ledger, binding):
            try:
                runtime.verify_local_ledger(ledger.parent)
            except (OSError, ValueError, KeyError, TypeError) as error:
                rows.append({"record": str(binding), "state": "unresolved", "reason": str(error)})
                continue
        observed = set()
        for path in runtime.entries(ledger):
            observed.add(path)
            try:
                resource = runtime.read_record(path)
                if resource.get("task") != record["card"] or foreign_connector(ledger, resource):
                    continue
                item = _artifact({"kind": "runtime_process", "identity": str(path),
                                  "runtime_sha256": runtime.digest(resource), "runtime_kind": resource["kind"]})
                runtime, path, owner = _runtime_scope(registry, record, item)
                result = runtime.reconcile(path, scope=owner)
                if result["resource"] != resource:
                    rows.append({"artifact": item, "state": "unresolved", "reason": "Runtime registration changed during inventory"})
                    continue
                if result["state"] == "running":
                    key = (str(owner), resource["kind"], resource["process"]["pid"], resource.get("port"))
                    registered_running[key] = resource["process"]
                rows.append({"artifact": item, "state": result["state"], "reason": result["reason"]})
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
                rows.append({"record": str(path), "state": "unresolved", "reason": str(error)})
        for generation in runtime.launch_dispositions(ledger, ledger.parent, None, observed):
            resource = generation.get("intent") or generation.get("resource")
            if resource is not None and resource.get("task") == record["card"]:
                if not foreign_connector(ledger, resource):
                    rows.append(generation)
            elif resource is None and ledger.parent in card_roots:
                rows.append(generation)
    # Pre-registration cards and forwards still need disposition. A legacy PID
    # or endpoint is discovery evidence only, never an automatic kill grant.
    def legacy(path, field, kind, port_field=None):
        try:
            observation = runtime.read_record(path)
            if not isinstance(observation, dict):
                raise ValueError("Legacy runtime metadata must be an object")
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError) as error:
            rows.append({"record": str(path), "state": "unresolved", "reason": str(error)})
            return
        pid = observation.get(field)
        port = observation.get(port_field) if port_field else None
        current = None
        errors = []
        try:
            if type(pid) is int:
                current = runtime.process_identity(pid)
            if current is not None and (port is None or type(port) is int):
                key = (str(path.parent.resolve()), kind, pid, port)
                if registered_running.get(key) == current:
                    return
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            errors.append(f"Process identity observation failed: {error}")
        endpoint_present = False
        try:
            if port is not None:
                endpoint_present = runtime.endpoint_open(port)
        except (OSError, ValueError, TypeError) as error:
            errors.append(f"Endpoint observation failed: {error}")
        if current is not None or endpoint_present or errors:
            reason = "Legacy runtime has no verified creation-time generation; reconcile exact owner and scope"
            if errors:
                reason += ". " + ". ".join(errors)
            rows.append({"record": str(path), "state": "unresolved", "pid": pid, "port": port, "reason": reason})

    for owner in card_roots:
        legacy(owner / "endpoint.json", "pid", "listener", "port")
        legacy(owner / "monitor.json", "pid", "monitor")
    for owner in connection_roots:
        try:
            connection = runtime.read_record(owner / "connection.json")
            if (connection.get("task") == record["card"] and connection.get("confirmation", {}).get("context", {}).get("repository")
                    == record["repository"]["git_common_dir"]):
                legacy(owner / "connection.json", "supervisor_pid", "supervisor")
                legacy(owner / "connection.json", "pid", "forward", "local_port")
        except (OSError, ValueError, KeyError, TypeError):
            continue  # Unattributable connector data cannot select another flight's runtime.
    return {"flight": flight, "resources": rows, "authority": "read-only inventory; exact owner grant required"}


def register_cleanup(checkout, registry, flight, *, inventory, reference):
    registry, state, record = _read(registry, flight)
    root = _root(checkout, record)
    record, idempotent = _register_cleanup(root, registry, state, record, inventory, reference)
    if idempotent:
        return {"schema": 1, "status": "registered", "flight": flight, "record": record, "idempotent": True}
    saved = registry.save(record, expected_revision=state["revision"])
    return {"schema": 1, "status": "registered", "flight": flight, "record": saved["record"], "registry_revision": saved["revision"]}


def _register_cleanup(root, registry, state, record, inventory, reference, *, after_merge=False, manual_grant=None,
                      synthetic=False, superseded=False):
    flight = record["flight"]
    lifecycle = record["lifecycle"]["state"]
    if (lifecycle not in ("active", "review") and not (after_merge and lifecycle == "merged")
            and not (superseded and lifecycle == "paused")):
        raise LifecycleError("Only this active flight may register its cleanup contract")
    _text(reference, "owner disposition reference")
    if not isinstance(inventory, list) or not inventory:
        raise LifecycleError("Cleanup inventory must be concrete and nonempty")
    requested = [_artifact(row) for row in inventory]
    if after_merge and manual_grant is None and not all(row.get("retain") for row in requested):
        raise LifecycleError("Post-merge registration is retention-only")
    existing = record.get("cleanup", {})
    if existing.get("inventory") and (existing.get("registration", {}).get("requested") != requested
                                      or existing["reference"] != reference):
        raise LifecycleError("Registered cleanup scope is frozen; a later inventory requires an explicit separate decision")
    grant = manual_grant if manual_grant is not None else _disposition_grant(record, reference, requested)
    authorized = [_artifact(row) for row in grant["inventory"]] if grant else []
    if (len({_key(row) for row in requested}) != len(requested)
            or len({row["id"] for row in requested}) != len(requested)
            or {_key(row) for row in requested if not row.get("retain")} != {_key(row) for row in authorized}):
        raise LifecycleError("Registration cannot add or omit the owner's concrete cleanup artifacts")
    by_key = {_key(row): row for row in authorized}
    record = initialize(record)
    retention = _approved_retention(record)
    if {_key(row) for row in requested if row.get("retain")} != _maintenance_scope(record, retention, set(by_key)):
        raise LifecycleError("Registration must account for exactly the artifacts in the owner maintenance scope")
    owned_refs = {"refs/heads/" + row["branch"] for row in [record["checkout"], *record["children"]] if row["branch"]}
    for item in requested:
        if item.get("retain"):
            if retention is None or "retain_for_maintenance" not in retention["allowed_reasons"]:
                raise LifecycleError("Maintenance retention needs the recorded owner policy")
            if item["kind"] in ("local_branch", "remote_branch") and item["identity"] not in owned_refs:
                raise LifecycleError("Maintenance retention requires an exact flight-owned branch")
            continue
        if not set(item["owned_ignored_prefixes"]) <= set(by_key[_key(item)]["owned_ignored_prefixes"]):
            raise LifecycleError("Ignored-file ownership exceeds the explicit cleanup grant")
        if item.get("git_managed") != by_key[_key(item)].get("git_managed"):
            raise LifecycleError("Ordinary Git removal requires the exact explicit owner classification")
        if item["kind"] in ("native_operation", "external_output", "runtime_process") and item != by_key[_key(item)]:
            raise LifecycleError("Native reservations and external outputs must match the exact owner inventory")
    if existing.get("inventory"):
        return record, True
    runtime_rows = runtime_inventory(root, registry, record["flight"])["resources"]
    runtime_grants = {item["identity"] for item in requested if item["kind"] == "runtime_process"}
    if any(row["state"] != "absent" and row.get("artifact", {}).get("identity") not in runtime_grants
           for row in runtime_rows):
        raise LifecycleError("Registered flight runtime resources require exact cleanup or retention inventory")
    for item in requested:
        if item["kind"] == "worktree":
            owned = next((row for row in [record["checkout"], *record["children"]] if row["path"] == item["identity"]), None)
            if owned is None:
                raise LifecycleError("Worktree lacks an explicit owning-flight association")
            actual = launch_detection._state(item["identity"], record["repository"]["git_common_dir"])
            if not actual.get("available"):
                raise LifecycleError(actual["reason"])
            item.update(git_dir=_out(item["identity"], "rev-parse", "--path-format=absolute", "--git-dir"),
                        management=owned["management"], classification=owned["kind"], initial_oid=owned["commit"],
                        branch=owned["branch"], client=record["client"]["name"])
            if item.get("git_managed"):
                known_native = any(other["flight"] != flight and any(
                    entry["path"] == item["identity"] and entry["management"] == "native"
                    for entry in [other["checkout"], *other["children"]]) for other in state["records"])
                if not _ordinary_git_authorized(record, item) or known_native:
                    raise LifecycleError("Git-managed removal requires scoped manual provenance outside Codex-managed directories")
        elif item["kind"] == "local_branch":
            item["initial_oid"] = _local_ref(root, item["identity"])
        elif item["kind"] == "remote_branch":
            endpoint = _push_endpoint(root, item["remote"], record["repository"]["id"])
            item.update(endpoint=endpoint, initial_oid=_advertised(root, endpoint, item["identity"]))
        elif item["kind"] == "runtime_process":
            _runtime_scope(registry, record, item)
        elif item["kind"] == "external_output":
            if grant.get("landing_choice") != "Land and clean up":
                raise LifecycleError("External output requires the combined flight-scoped cleanup grant")
            _external_scope(root, registry, state["records"], record, item, inventory=requested)
            item["output_binding"] = _register_external_output(record, item)
    # Save the input shape separately from enriched observed facts for exact,
    # idempotent registration; neither prefixes nor discovery expand this list.
    record["cleanup"].update(state="registered", inventory=requested, reference=reference,
                             grant_sha256=_hash(grant), registration={"requested": [_artifact(row) for row in inventory],
                                                                    "repository": record["repository"]})
    if manual_grant is not None:
        key = "synthetic_manual" if synthetic else "post_merge_manual"
        record["cleanup"]["registration"][key] = copy.deepcopy(manual_grant)
    if any(row["kind"] == "remote_branch" for row in requested):
        record["cleanup"]["registration"]["require_remote_head_ref"] = True
    if retention is not None:
        record["cleanup"]["registration"].update(retention_policy=retention,
                                                  retention_policy_sha256=_hash(retention))
    return record, False


def _target_branch(reference):
    _text(reference, "target ref")
    if reference.startswith("refs/heads/"):
        return reference[len("refs/heads/"):]
    if reference.startswith("refs/remotes/"):
        parts = reference.split("/", 3)
        if len(parts) == 4:
            return parts[3]
    if reference.startswith("origin/"):
        return reference[len("origin/"):]
    if reference.startswith("refs/"):
        raise LifecycleError("Unsupported delivery target ref")
    return reference


def _landing_control(checkout, record):
    root = _root(checkout, record)
    if any(str(root) == item["path"] and item["kind"] == "disposable-temporary"
           for item in [record["checkout"], *record["children"]]):
        raise LifecycleError("Use retained same-clone control outside the disposable execution checkout")
    return root


@contextmanager
def _landing_collection_boundary(record):
    from governing_evidence import transaction

    evidence_dir = record["configuration"]["values"].get("evidence_dir")
    if evidence_dir and Path(evidence_dir).is_dir():
        with transaction(Path(evidence_dir).resolve()):
            yield
    else:
        yield


def _verify_landing_collection(record, validation, worker):
    """An older approval cannot authorize landing after governing work changes."""
    from governing_evidence import required

    binding = validation.get("evidence_collection")
    evidence_dir = record["configuration"]["values"].get("evidence_dir")
    if binding is None and (not evidence_dir or not required(Path(evidence_dir))):
        return
    try:
        root = Path(evidence_dir).resolve(strict=True)
        task = (root / binding["task"]).resolve(strict=True)
        if root not in task.parents:
            raise ValueError("Task path is outside the configured evidence directory")
        # The parent owns the lock through authorization publication. The
        # child verifies in the execution checkout without acquiring it again.
        script = ("import json, sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); "
                  "from handoff import landing_collection; "
                  "print(json.dumps(landing_collection(Path(sys.argv[2]), Path(sys.argv[3]))))")
        command = [sys.executable, "-B", "-c", script, str(Path(__file__).resolve().parent), str(task), str(root)]
        result = subprocess.run(command, cwd=worker["path"], capture_output=True, text=True, timeout=180)
        if result.returncode:
            raise ValueError(result.stderr.strip() or "Current collection could not be read")
        packet = json.loads(result.stdout)
        collection = packet["evidence_collection"]
        if packet["resume_reconciled"] is not True:
            raise ValueError("Reconcile the current candidate and resume state before landing")
        if (packet["candidate"] == validation["candidate"] and collection["confirmed"] is True
                and collection["basis_sha256"] == binding["basis_sha256"]):
            return
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
        raise LifecycleError("Cannot verify the verdict's governing evidence: " + str(error)) from error
    raise LifecycleError("Governing evidence changed since the verdict; collect it and obtain a current review")


def _verify_landing_disposition(record, validation, worker, policy):
    """Require a fresh verified check disposition when the final review is off."""
    try:
        binding = validation["disposition_binding"]
        root = Path(record["configuration"]["values"]["evidence_dir"]).resolve(strict=True)
        task = (root / binding["task"]).resolve(strict=True)
        if root not in task.parents:
            raise ValueError("Task path is outside the configured evidence directory")
        script = ("import json, sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); "
                  "from handoff import landing_disposition; "
                  "print(json.dumps(landing_disposition(Path(sys.argv[2]), Path(sys.argv[3]))))")
        command = [sys.executable, "-B", "-c", script, str(Path(__file__).resolve().parent), str(task), str(root)]
        result = subprocess.run(command, cwd=worker["path"], capture_output=True, text=True, timeout=180)
        if result.returncode:
            raise ValueError(result.stderr.strip() or "Current disposition could not be read")
        packet = json.loads(result.stdout)
        if (packet["candidate"] == validation["candidate"] and packet["review_policy"] == policy
                and packet["ready"] is True
                and packet["disposition_basis_sha256"] == binding["basis_sha256"]):
            return
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
        raise LifecycleError("Cannot verify the flight's current check disposition: " + str(error)) from error
    raise LifecycleError("Check disposition changed; obtain the current verified disposition before landing")


def _verify_landing_final_code(record, validation, worker, policy, *, projection_preview=None):
    try:
        binding = validation["final_code_binding"]
        root = Path(record["configuration"]["values"]["evidence_dir"]).resolve(strict=True)
        task = (root / binding["task"]).resolve(strict=True)
        if root not in task.parents:
            raise ValueError("Task path is outside configured evidence directory")
        script = ("import json, sys; from pathlib import Path; from contextlib import nullcontext; "
                  "sys.path.insert(0, sys.argv[1]); from checkout_guard import preview_landing_projection; "
                  "from handoff import landing_final_code; preview = json.loads(sys.argv[4]); \n"
                  "with preview_landing_projection(**preview) if preview else nullcontext():\n"
                  "    print(json.dumps(landing_final_code(Path(sys.argv[2]), Path(sys.argv[3]))))")
        result = subprocess.run([sys.executable, "-B", "-c", script, str(Path(__file__).resolve().parent),
                                 str(task), str(root), json.dumps(projection_preview)], cwd=worker["path"],
                                capture_output=True, text=True, timeout=180)
        if result.returncode:
            raise ValueError(result.stderr.strip() or "Current final CODE judgment could not be read")
        packet = json.loads(result.stdout)
        if (packet["candidate"] == validation["candidate"] and packet["review_policy"] == policy
                and packet["role"] == "CODE" and packet["verdict"] == validation["verdict"]
                and packet["observations_sha256"] == validation.get("observations_sha256")
                and packet["ready_for_approval"] is True and packet["binding"] == binding
                and packet["basis_sha256"] == binding["basis_sha256"]):
            return
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
        raise LifecycleError("Cannot verify the current final CODE verdict: " + str(error)) from error
    raise LifecycleError("Final CODE verdict changed; obtain a current authorized reviewer judgment")


def _landing_validation(registry, record, validation, current=None):
    if not isinstance(validation, dict):
        raise LifecycleError("Supply the current handoff verdict validation")
    from project_config import captured_review_policy, review_policy_state
    policy = captured_review_policy(record)
    verdict = validation.get("verdict")
    if policy["evidence_review"] or policy["code_review"]:
        role = "EVIDENCE" if policy["evidence_review"] else "CODE"
        if (role == "CODE" and (validation.get("role") != role or not validation.get("final_code_binding"))
                or validation.get("role", role) != role):
            raise LifecycleError("Landing requires the current authorized final reviewer judgment")
        if (verdict not in ("APPROVE", "APPROVE_WITH_NITS", "APPROVE_WITH_OBSERVATIONS")
                or validation.get("ready_for_approval") is not True or validation.get("blockers") != []):
            raise LifecycleError("Landing requires the current verified verdict and any candidate-specific owner approval")
        if verdict == "APPROVE_WITH_OBSERVATIONS" and (
                validation.get("owner_approval_required") is not True
                or not isinstance(validation.get("observations_sha256"), str)
                or not re.fullmatch("[a-f0-9]{64}", validation["observations_sha256"])):
            raise LifecycleError("Landing requires the handoff validation for the current candidate's observations")
    elif (verdict is not None or validation.get("review_policy") != policy
          or validation.get("disposition") != "CHECKS_PASSED" or validation.get("ready") is not True
          or validation.get("blockers") != [] or not isinstance(validation.get("disposition_binding"), dict)):
        raise LifecycleError("Landing requires the current verified check disposition for the review-disabled flight")
    context = validation.get("checkout_context")
    worker = context.get("checkout") if isinstance(context, dict) else None
    if (not isinstance(worker, dict) or context.get("status") != "verified" or context.get("role") != "main"
            or context.get("flight") != record["flight"] or context.get("registry") != str(registry.directory)
            or context.get("repository") != record["repository"]
            or context.get("configuration_revision") != record["configuration"]["revision"]
            or worker.get("path") != record["checkout"]["path"] or worker.get("branch") != record["checkout"]["branch"]
            or worker.get("dirty") is not False or worker.get("untracked") != []):
        raise LifecycleError("Landing validation must bind this flight's clean execution checkout and configuration")
    if record.get("review_policy_revisions") and (
            context.get("review_policy_revision") != review_policy_state(record)["revision"]
            or validation.get("review_policy") != policy):
        raise LifecycleError("Landing requires validation bound to the current review policy revision")
    _text(validation.get("candidate"), "validated candidate")
    head = _oid(worker.get("commit"), "validated source head")
    if current is None:
        from checkout_guard import observe
        current = observe(worker["path"])
    if (current["commit"] != head or current["branch"] != worker["branch"]
            or current["git_dir"] != worker.get("git_dir") or current["dirty"] or current["untracked"]):
        raise LifecycleError("Flight worker changed since review; obtain a verdict for its current source")
    if policy["evidence_review"]:
        _verify_landing_collection(record, validation, worker)
    elif policy["code_review"]:
        _verify_landing_final_code(record, validation, worker, policy)
    else:
        _verify_landing_disposition(record, validation, worker, policy)
    return {"head": head, "candidate": validation["candidate"],
            "observations_sha256": validation.get("observations_sha256")}


def _landing_inventory(record, inventory):
    if not isinstance(inventory, list):
        raise LifecycleError("Combined landing requires an explicit artifact inventory")
    rows = [_artifact(item) for item in inventory]
    branch = _ref("refs/heads/" + _text(record["checkout"]["branch"], "flight topic branch"))
    required = {(kind, branch) for kind in ("local_branch", "remote_branch")}
    required.update(("worktree", item["path"]) for item in [record["checkout"], *record["children"]]
                    if item["kind"] == "disposable-temporary")
    if (not required <= {(row["kind"], row["identity"]) for row in rows}
            or [(row["identity"]) for row in rows if row["kind"] == "remote_branch"] != [branch]):
        raise LifecycleError("Account for each disposable checkout and the exact local and GitHub PR topic refs")
    return rows


def _landing_grant_scope(decision):
    scopes = {key: decision[key] for key in ("schema", "authority", "reference", "flight", "repository", "target")}
    if "candidate_binding" in decision:
        scopes["candidate_binding"] = decision["candidate_binding"]
    return dict(scopes, landing_choice=decision["choice"])


def _open_landing_pr(root, record, number, binding, target):
    provider = _landing_pr(root, record, number, target)
    if provider.get("state") != "open" or provider.get("merged") is not False:
        raise LifecycleError("The exact PR is not open and unmerged; reconcile the actual delivery")
    if provider["head"].get("sha") != binding["head"]:
        raise LifecycleError("Actual PR head differs from the approved landing candidate")


def record_landing(checkout, registry, flight, decision, *, validation=None):
    """Record an explicit owner choice and its independently scoped grants."""
    registry, state, record = _read(registry, flight)
    root = _landing_control(checkout, record)
    if not isinstance(decision, dict):
        raise LifecycleError("An explicit owner landing decision is required")
    choice = decision.get("choice")
    target = _target_branch(record["delivery"].get("target"))
    reference = _text(decision.get("reference"), "owner landing decision reference")
    combined = choice == "Land and clean up"
    if (decision.get("schema") != 1 or decision.get("authority") != "owner"
            or choice not in ("Land", "Land and clean up") or decision.get("flight") != flight
            or decision.get("repository") != record["repository"] or _target_branch(decision.get("target")) != target
            or set(decision) != {"schema", "authority", "choice", "reference", "flight", "repository", "target"}
            | ({"inventory"} if combined else set())):
        raise LifecycleError("Owner choice must bind this flight, repository, target and exact cleanup scope")
    with _landing_collection_boundary(record):
        candidate_binding = _landing_validation(registry, record, validation) if validation is not None else None
    decision = dict(decision, target=target)
    if candidate_binding is not None:
        decision["candidate_binding"] = candidate_binding
    if combined:
        decision["inventory"] = _landing_inventory(record, decision["inventory"])
    landing = record.setdefault("landing", {"decisions": []})
    history = landing["decisions"]
    if history and history[-1] == decision:
        return {"status": "recorded", "choice": choice, "flight": flight, "idempotent": True}
    if (record["lifecycle"]["state"] not in ("active", "review") or landing.get("verified_delivery")
            or (record.get("cleanup") or {}).get("frozen_binding")
            or any(old["reference"] == reference for old in history)):
        raise LifecycleError("Recorded landing or cleanup scope cannot be replaced; reconcile the original decision")
    existing = (record.get("cleanup") or {}).get("registration", {}).get("requested")
    if existing is not None and (not combined or decision["inventory"] != existing):
        raise LifecycleError("Renewed landing authority must preserve the exact registered cleanup inventory")
    if history and candidate_binding is None:
        raise LifecycleError("Renewed landing authority needs the current approved candidate")
    if landing.get("prepared"):
        prepared = landing["prepared"]
        _open_landing_pr(root, record, prepared["pull_request"], candidate_binding, target)
    scopes = _landing_grant_scope(decision)
    grants = record["grants"]
    if validation is not None and (validation.get("evidence_collection") or validation.get("disposition_binding")
                                   or (validation.get("role") == "CODE" and validation.get("final_code_binding"))):
        # A separately validated provider grant does not change the execution
        # proof that was already collected for this exact source candidate.
        projection = landing.setdefault("evidence_grant_projection", {
            "references": [], "keep_empty": [kind for kind in ("delivery", "cleanup") if kind in grants],
        })
        projection["references"].append(reference)
    if not isinstance(grants.setdefault("delivery", []), list):
        raise LifecycleError("Preserve the existing delivery grant; reconcile its recorded format")
    grants["delivery"].append(dict(scopes, operation="merge"))
    landing["decisions"].append(decision)
    record["grant_reference"] = reference
    if combined:
        if not isinstance(grants.setdefault("cleanup", []), list):
            raise LifecycleError("Preserve the existing cleanup grant; reconcile its recorded format")
        grants["cleanup"].append(dict(scopes, inventory=[item for item in decision["inventory"] if not item.get("retain")]))
        if existing is None:
            record, _ = _register_cleanup(root, registry, state, record, decision["inventory"], reference)
    registry.save(record, expected_revision=state["revision"])
    return {"status": "recorded", "choice": choice, "flight": flight}


def _landing_pr(root, record, number, target):
    import checkout_guard
    repository = record["repository"]["id"]
    if checkout_guard._remote_repository(root).lower() != repository.lower():
        raise LifecycleError("Actual GitHub origin differs from the authorized repository")
    value = checkout_guard._gh(f"repos/{repository}/pulls/{number}", time.monotonic() + 30)
    if not isinstance(value, dict) or value.get("number") != number:
        raise LifecycleError("Actual provider response does not identify the exact PR")
    for side, branch in (("base", target), ("head", record["checkout"]["branch"])):
        ref = value.get(side)
        repo = ref.get("repo") if isinstance(ref, dict) else None
        name = repo.get("full_name") if isinstance(repo, dict) else None
        if not isinstance(name, str) or name.lower() != repository.lower() or ref.get("ref") != branch:
            raise LifecycleError("Actual PR repository, target or topic differs from the prepared landing")
    return value


def _retained_final_code_projection_proof(record, validation):
    """Bind the original accepted handoff and completed native review admission."""
    from capture_check import digest
    from handoff import review_admission, validate_review_admission
    from proof import inside

    root = Path(record["configuration"]["values"]["evidence_dir"]).resolve(strict=True)
    binding = validation["final_code_binding"]
    task = json.loads(inside(root, binding["task"]).read_text())
    if task.get("final_code_validation") != validation or task.get("candidate") != validation["candidate"]:
        raise LifecycleError("Original accepted final CODE validation is missing or changed")
    native = inside(root, binding["review"])
    sha = digest(native)
    review = json.loads(native.read_text())
    if sha != binding["review_sha256"]:
        raise LifecycleError("Original native CODE judgment changed")
    admission = review_admission(root)
    validate_review_admission(admission, task, review, sha)
    if review.get("admission_id"):
        archived = inside(root, "review-admissions/" + review["admission_id"] + ".json")
        if (admission is None or admission.get("state") != "completed"
                or json.loads(archived.read_text()) != admission):
            raise LifecycleError("Original completed CODE admission changed")


def reconcile_landing_projection(checkout, registry, flight, decision, validation, *, pull_request, policy=None):
    """Reconcile the exact prior CODE-only Land grant missing its evidence projection.

    Preserve the recorded decision and grants, and require the pre-grant execution
    identity and full live final CODE verification to match the retained validation.
    """
    import checkout_guard
    from project_config import captured_review_policy, review_policy_state

    registry, _, initial = _read(registry, flight)
    root = _landing_control(checkout, initial)
    with _landing_execution(registry, flight):
        _, state, record = _read(registry, flight)
        landing = record.get("landing") or {}
        history = landing.get("decisions", [])
        if (record["lifecycle"]["state"] not in ("active", "review") or len(history) != 1
                or landing.get("prepared") or landing.get("verified_delivery")
                or captured_review_policy(record) != {"code_review": True, "detailed_evidence": False, "evidence_review": False}):
            raise LifecycleError("Reconcile only the active, unprepared CODE-only Land decision")
        original = history[0]
        if (not isinstance(decision, dict) or decision.get("choice") != "Land"
                or dict(decision, target=_target_branch(decision.get("target"))) !=
                {key: value for key, value in original.items() if key != "candidate_binding"}
                or original.get("authority") != "owner" or original.get("repository") != record["repository"]
                or original.get("flight") != flight or not original.get("candidate_binding")):
            raise LifecycleError("Exact recorded candidate-bound owner Land decision required")
        reference = original["reference"]
        scope = dict(_landing_grant_scope(original), operation="merge")
        grants = record["grants"].get("delivery")
        if not isinstance(grants, list) or grants.count(scope) != 1:
            raise LifecycleError("Exact original delivery grant is missing or ambiguous")
        if type(pull_request) is not int or record["pull_requests"] not in ([], [pull_request]):
            raise LifecycleError("Reconciliation needs the exact open pull request")
        prior = validation.get("checkout_context", {}) if isinstance(validation, dict) else {}
        worker = prior.get("checkout", {}) if isinstance(prior, dict) else {}
        accepted = original["candidate_binding"]
        if (not isinstance(validation, dict) or not isinstance(prior, dict) or not isinstance(worker, dict)
                or validation.get("role") != "CODE"
                or validation.get("verdict") not in ("APPROVE", "APPROVE_WITH_NITS", "APPROVE_WITH_OBSERVATIONS")
                or validation.get("ready_for_approval") is not True or validation.get("blockers") != []
                or validation.get("review_policy") != captured_review_policy(record)
                or prior.get("review_policy_revision") != review_policy_state(record)["revision"]
                or prior.get("status") != "verified" or prior.get("role") != "main"
                or prior.get("flight") != flight or prior.get("registry") != str(registry.directory)
                or prior.get("repository") != record["repository"] or worker.get("dirty") is not False or worker.get("untracked") != []
                or accepted != {"head": worker.get("commit"), "candidate": validation.get("candidate"),
                                "observations_sha256": validation.get("observations_sha256")}):
            raise LifecycleError("Original current final CODE validation does not match the recorded Land grant")
        with _landing_collection_boundary(record):
            try:
                _retained_final_code_projection_proof(record, validation)
            except (OSError, KeyError, TypeError, ValueError) as error:
                raise LifecycleError("Cannot verify the retained final CODE projection proof: " + str(error)) from error
            context = checkout_guard.verify(record["checkout"]["path"], registry, flight, phase="review", policy=policy)
            actual = context["checkout"]
            if actual["dirty"] or actual["untracked"] or actual["commit"] != accepted["head"]:
                raise LifecycleError("Reconciliation requires the original exact clean approved checkout")
            _open_landing_pr(root, record, pull_request, accepted, original["target"])
            # An older record did not preserve whether the original delivery list
            # existed but was empty. Only the exact pre-grant identity can select
            # the correct projection. Other grants are never removed.
            # Land does not add cleanup grants, so any existing cleanup key also
            # belonged to the pre-landing identity (including an empty list).
            other_keys = ["cleanup"] if "cleanup" in record["grants"] else []
            empty_choices = [["delivery", *other_keys]] if len(grants) > 1 else [other_keys, ["delivery", *other_keys]]
            matches = []
            for keep_empty in empty_choices:
                projected = copy.deepcopy(record)
                projection = {"references": [reference], "keep_empty": keep_empty}
                projected["landing"]["evidence_grant_projection"] = projection
                observed = checkout_guard._report(registry, state["revision"], projected, actual, "review", context["policy"])
                keys = ("scoped_binding_digest", "scoped_execution_digest")
                if all(prior.get(key) and observed.get(key) == prior[key] for key in keys):
                    matches.append(projection)
            if len(matches) != 1:
                raise LifecycleError("No unique projection restores the verified pre-landing execution identity")
            projection = matches[0]
            preview = {"registry_path": str(registry.directory), "revision": state["revision"],
                       "flight": flight, "candidate": accepted["head"], "projection": projection}
            _verify_landing_final_code(record, validation, actual, captured_review_policy(record),
                                       projection_preview=preview)
            receipt = {"reference": reference, "pull_request": pull_request, "head": accepted["head"],
                       "validation_sha256": _hash(validation), "projection": projection}
            if landing.get("evidence_grant_projection") is not None:
                if landing["evidence_grant_projection"] != projection or landing.get("projection_reconciliation") != receipt:
                    raise LifecycleError("Existing evidence grant projection belongs to a different reconciliation")
                return {"status": "already_reconciled", "flight": flight, "pull_request": pull_request}
            if registry.read()["revision"] != state["revision"] or context["registry_revision"] != state["revision"]:
                raise LifecycleError("Flight association changed during projection reconciliation")
            latest = checkout_guard.observe(record["checkout"]["path"])
            if any(latest[key] != actual[key] for key in ("commit", "branch", "git_dir", "dirty", "untracked")):
                raise LifecycleError("Checkout changed during projection reconciliation")
            _open_landing_pr(root, record, pull_request, accepted, original["target"])
            landing["evidence_grant_projection"] = projection
            landing["projection_reconciliation"] = receipt
            record["pull_requests"] = [pull_request]
            registry.save(record, expected_revision=state["revision"])
            return {"status": "reconciled", "flight": flight, "pull_request": pull_request}



def prepare_landing(checkout, registry, flight, *, pull_request, validation, policy=None):
    """Bind the existing provider merge step to its exact accepted candidate."""
    import checkout_guard
    registry, state, record = _read(registry, flight)
    root = _landing_control(checkout, record)
    landing = record.get("landing") or {}
    decisions = landing.get("decisions", [])
    if not decisions or record["lifecycle"]["state"] not in ("active", "review"):
        raise LifecycleError("Record the owner's landing choice before preparing the merge")
    previous = decisions[-1]
    grants = record["grants"].get("delivery", [])
    if dict(_landing_grant_scope(previous), operation="merge") not in grants:
        raise LifecycleError("The recorded landing decision has no matching scoped delivery grant")
    if type(pull_request) is not int or pull_request <= 0 or record["pull_requests"] not in ([], [pull_request]):
        raise LifecycleError("Landing requires its exact repository-qualified PR")
    current = checkout_guard.verify(record["checkout"]["path"], registry, flight, phase="delivery", policy=policy)["checkout"]
    with _landing_collection_boundary(record):
        candidate_binding = _landing_validation(registry, record, validation, current)
        if previous.get("candidate_binding", candidate_binding) != candidate_binding:
            raise LifecycleError("The landing decision approved a different candidate; record the current owner's decision")
        head = candidate_binding["head"]
        target = previous["target"]
        _open_landing_pr(root, record, pull_request, candidate_binding, target)
        endpoint = _push_endpoint(root, "origin", record["repository"]["id"])
        prepared = {"pull_request": pull_request, "candidate": validation["candidate"], "head": head,
                    "source_base": record["checkout_guard"]["base"]["commit"], "target": target,
                    "reference": previous["reference"], "validation_sha256": _hash(validation),
                    "endpoint": endpoint, "candidate_binding": candidate_binding}
        if previous["choice"] == "Land and clean up":
            grant = _grant(record, previous["reference"])
            if (grant.get("candidate_binding", candidate_binding) != candidate_binding
                    or grant.get("inventory") != [row for row in previous["inventory"] if not row.get("retain")]):
                raise LifecycleError("Cleanup grant does not match the prepared candidate and recorded inventory")
            prepared["cleanup_grant_sha256"] = _hash(grant)
        prior = landing.get("prepared")
        if prior and all(prior.get(key) == value for key, value in prepared.items() if key != "validation_sha256"):
            prepared = prior
        if prior and prior != prepared:
            if (prior["reference"] == prepared["reference"] or landing.get("verified_delivery")
                    or any(prior[key] != prepared[key] for key in ("pull_request", "target", "endpoint", "source_base"))):
                raise LifecycleError("Changed preparation needs a new decision for the same open PR and target")
            landing.setdefault("preparation_history", []).append(prior)
        if prior != prepared:
            landing["prepared"] = prepared
            record["pull_requests"] = [pull_request]
            registry.save(record, expected_revision=state["revision"])
        return {"status": "prepared", "flight": flight, "head": head, "target": target, "pull_request": pull_request,
                "next_action": "Verify required CI and protection, merge this exact PR head, then run finish-landing from stable control"}


@contextmanager
def _landing_execution(registry, flight):
    registry._private(create=False)
    fd = os.open(registry.directory / ("landing-" + _hash(flight)[:24] + ".lock"),
                 os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise LifecycleError("Another landing continuation owns this flight; inspect its recorded outcome before retrying") from error
        yield
    finally:
        os.close(fd)


def _record_landing_retention(root, registry, flight, decision):
    """Register a retention-only decision against the already verified merge."""
    import checkout_guard

    _, state, record = _read(registry, flight)
    cleanup = record["cleanup"]
    registration = cleanup.get("registration", {})
    saved = registration.get("post_merge_retention")
    if saved is not None:
        if decision is not None and decision != saved:
            raise LifecycleError("A different post-merge retention decision is already registered")
        return saved["reference"]
    if decision is None:
        return None
    if (record["lifecycle"]["state"] != "merged" or cleanup.get("inventory") or registration
            or cleanup.get("frozen_binding") or cleanup.get("operations")
            or record["grants"].get("cleanup") or record["grants"].get("retention") is not None):
        raise LifecycleError("Post-merge retention requires a merged flight with unregistered disposition")
    landing = record["landing"]
    delivery = landing["verified_delivery"]
    expected = {"schema": 1, "authority": "owner", "kind": "post-merge-retention", "flight": flight,
                "repository": record["repository"], "pull_request": delivery["pull_request"],
                "target": delivery["target"], "source_head": delivery["head"],
                "merge_commit": delivery["merge_commit"]}
    if (not isinstance(decision, dict)
            or set(decision) != expected.keys() | {"reference", "responsible", "next_action", "inventory"}
            or any(decision[key] != value for key, value in expected.items())):
        raise LifecycleError("Owner retention decision must bind the exact verified merge")
    reference = _text(decision["reference"], "owner retention reference")
    worker = record["checkout"]
    guard = record["checkout_guard"]
    if (record["children"] or worker["kind"] != "disposable-temporary" or worker["management"] != "manual"
            or not guard.get("git_launch") or not worker["branch"]):
        raise LifecycleError("Post-merge retention requires one recorded Git-managed worker")
    topic = "refs/heads/" + worker["branch"]
    inventory = decision["inventory"]
    expected_artifacts = {("worktree", worker["path"], None), ("local_branch", topic, None),
                          ("remote_branch", topic, "origin")}
    if not isinstance(inventory, list) or len(inventory) != len(expected_artifacts):
        raise LifecycleError("Owner decision must name the exact retained inventory")
    requested = [_artifact(row) for row in inventory]
    if ({_key(row) for row in requested} != expected_artifacts or not all(row.get("retain") for row in requested)
            or delivery.get("head_ref") != topic):
        raise LifecycleError("Owner decision must name the exact retained inventory")
    recorded_admin = guard.get("anchors", {}).get(worker["path"], {}).get("git_dir")
    observed = checkout_guard.observe(worker["path"])
    if (not recorded_admin or observed["git_dir"] != recorded_admin
            or observed["git_common_dir"] != record["repository"]["git_common_dir"]
            or observed["commit"] != delivery["head"] or observed["branch"] != worker["branch"]):
        raise LifecycleError("Retained worktree does not match its verified Git identity and merged head")

    record["grants"]["retention"] = {
        "schema": 1, "authority": "owner", "reference": reference, "inventory": inventory,
        "allowed_reasons": {"retain_for_maintenance": {
            "responsible": _text(decision["responsible"], "retention responsible party"),
            "next_action": _text(decision["next_action"], "retention next action"),
        }},
    }
    record["grant_reference"] = reference
    record, _ = _register_cleanup(root, registry, state, record, inventory, reference, after_merge=True)
    for row in record["cleanup"]["inventory"]:
        if (row["kind"] == "worktree" and row["git_dir"] != recorded_admin
                or row["kind"] != "worktree" and row["initial_oid"] != delivery["head"]
                or row["kind"] == "remote_branch" and row["endpoint"] != landing["merged_preparation"]["endpoint"]):
            raise LifecycleError("Register only after observing all approved retained artifacts at the verified merged head")
    record["cleanup"]["registration"]["post_merge_retention"] = copy.deepcopy(decision)
    registry.save(record, expected_revision=state["revision"])
    return reference


def finish_landing(checkout, registry, flight, *, policy=None, client_state=None, preservation=None,
                   native_cleanup=None, decision=None):
    """Continue the ordinary landing from verified provider merge through disposition."""
    registry = _registry(registry)
    with _landing_execution(registry, flight):
        return _finish_landing(checkout, registry, flight, policy, client_state, preservation, native_cleanup, decision)


def _finish_landing(checkout, registry, flight, policy, client_state, preservation, native_cleanup, decision):
    from checkout_guard import release
    _, state, record = _read(registry, flight)
    root = _landing_control(checkout, record)
    landing = record.get("landing") or {}
    latest = landing.get("prepared")
    if not latest:
        raise LifecycleError("Landing is not prepared; use retrospective for incomplete historical cleanup")
    pending = {"flight": flight, "status": "merged with cleanup pending", "ready": False, "complete": False}
    try:
        provider = _landing_pr(root, record, latest["pull_request"], latest["target"])
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        if not landing.get("verified_delivery"):
            raise
        return dict(pending, blockers=[str(error)],
                    next_action="Restore observation of the original merged PR, then resume its recorded cleanup")
    if provider.get("merged") is not True:
        same_head = provider["head"].get("sha") == latest["head"]
        return {"flight": flight, "status": "landing pending", "ready": False, "complete": False,
                "blockers": ["The prepared PR is not verified merged" if same_head
                             else "The current PR head differs from its recorded preparation"],
                "next_action": "Observe the exact PR merge, then rerun finish-landing" if same_head
                else "Verify the open PR and record a current approved decision before preparing again"}
    # A renewed owner decision can coexist with an in-flight exact-head merge.
    # Match the actual delivery to an approved preparation, never to the latest
    # decision alone. Once selected, resume only the original matched preparation.
    pinned = landing.get("merged_preparation")
    preparations = [pinned] if pinned else [latest, *reversed(landing.get("preparation_history", []))]
    merged_head = provider["head"].get("sha")
    prepared = next((value for value in preparations if value["head"] == merged_head), None)
    if prepared is None:
        return dict(pending, blockers=["The actual merged PR head does not match any eligible recorded preparation"],
                    merged_head=merged_head,
                    next_action="Reconcile the actual merge and original approved preparation from stable control")
    choice = next(grant["choice"] for grant in landing["decisions"] if grant["reference"] == prepared["reference"])
    if decision is not None and (choice != "Land" or not landing.get("verified_delivery")):
        raise LifecycleError("A separate retention decision requires a recorded verified Land-only merge")
    try:
        actual = _normalize_delivery(provider, prepared["source_base"])
        endpoint = _push_endpoint(root, "origin", record["repository"]["id"])
        if endpoint != prepared["endpoint"]:
            raise LifecycleError("Actual push endpoint changed since landing preparation")
        tip = _advertised(root, endpoint, "refs/heads/" + prepared["target"])
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return dict(pending, blockers=[str(error)],
                    next_action="Verify the original merged PR and its exact target endpoint from stable control")
    integration = integration_status(root, prepared["head"], prepared["target"], delivery=actual,
                                     remote_observation={"available": True, "target_tip": tip})
    if not integration["verified"]:
        return dict(pending, blockers=integration["blockers"], integration=integration,
                    next_action="Verify the prepared source at the actual target and fetch missing objects from stable control")
    if landing.get("verified_delivery", actual) != actual:
        return dict(pending, blockers=["Verified delivery differs from the already recorded merge"],
                    next_action="Reconcile the original merged PR observation without changing the cleanup lease")
    if "verified_delivery" not in landing:
        landing["merged_preparation"] = prepared
        landing["verified_delivery"] = actual
        record["lifecycle"].update(state="merged", disposition=pending["status"])
        registry.save(record, expected_revision=state["revision"])
    options = dict(policy=policy, client_state=client_state, preservation=preservation)
    result = integration
    try:
        retention_reference = None
        if choice == "Land":
            retention_reference = _record_landing_retention(root, registry, flight, decision)
            if retention_reference is None:
                return dict(pending, blockers=["The owner granted merge only"], integration=integration,
                            next_action="Supply a separate retention decision or use the existing owner reconciliation route")
        if record["lifecycle"]["state"] != "closed":
            planned = plan(root, registry, flight, **options)
            result = planned if retention_reference else apply(root, registry, flight, planned,
                                                               native_cleanup=native_cleanup, **options)
            if not result.get("disposition_complete"):
                return dict(result, **pending, next_action="Resolve the reported artifact blockers, then rerun finish-landing with the recorded scope")
        closed = release(registry, flight, retention_reference or prepared["reference"], control_checkout=root, **options)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return dict(result, **pending, blockers=[*result.get("blockers", []), str(error)],
                    next_action="Re-observe the recorded artifact outcomes and retry finish-landing from stable control")
    disposition = closed["record"]["cleanup"]["closure"]
    return dict(disposition, status=("cleanup complete" if disposition["cleanup_complete"]
                                    else "closed with retained artifacts"),
                ready=True, complete=True, release="verified")


def _normalize_delivery(value, source_base=None):
    if not isinstance(value, dict):
        raise LifecycleError("Actual merged delivery metadata is unavailable")
    base = value.get("base")
    head = value.get("head")
    repository = value.get("repository")
    if isinstance(base, dict):
        repository = base.get("repo", {}).get("full_name")
        target = base.get("ref")
    else:
        target = value.get("target")
    head_repository = head.get("repo", {}).get("full_name") if isinstance(head, dict) else repository
    result = {"repository": repository, "merged": value.get("merged") is True,
              "source_base": value.get("source_base") or source_base or (base if isinstance(base, str) else None),
              "head": head.get("sha") if isinstance(head, dict) else head,
              "merge_commit": value.get("merge_commit") or value.get("merge_commit_sha"),
              "target": target, "method": value.get("method", "provider-preservation"),
              "pull_request": value.get("pull_request") or value.get("number")}
    head_ref = head.get("ref") if isinstance(head, dict) else value.get("head_ref")
    if head_ref is not None:
        _text(head_ref, "merged PR head ref")
        # GitHub supplies a branch name, while a saved observation may use a full ref.
        # Cleanup compares the result with the validated ref in its registered inventory.
        if isinstance(head, dict) or not head_ref.startswith("refs/heads/"):
            head_ref = "refs/heads/" + head_ref
        result["head_ref"] = head_ref
    if not result["merged"] or not repository or head_repository != repository:
        raise LifecycleError("PR is not actually merged in the authorized head/base repository")
    for name in ["source_base", "head", "merge_commit"]:
        _oid(result[name], name)
    _text(result["target"], "actual target")
    return result


def _discover_delivery(root, record, source_tip):
    import checkout_guard
    repository = record["repository"]["id"] if record else checkout_guard._remote_repository(root)
    if checkout_guard._remote_repository(root).lower() != repository.lower():
        raise LifecycleError("Actual provider repository does not match the flight")
    deadline = time.monotonic() + 30
    numbers = record.get("pull_requests", []) if record else []
    if numbers:
        if len(numbers) != 1:
            raise LifecycleError("Multiple PRs require explicit delivery reconciliation")
        value = checkout_guard._gh("repos/" + repository + "/pulls/" + str(numbers[0]), deadline)
    else:
        rows = checkout_guard._gh("repos/" + repository + "/commits/" + source_tip + "/pulls?per_page=100", deadline)
        if not isinstance(rows, list) or len(rows) >= 100:
            raise LifecycleError("Delivery lookup exceeds bounded or available provider coverage")
        candidates = [row for row in rows if row.get("merged_at") and row.get("head", {}).get("sha") == source_tip]
        if len(candidates) != 1:
            raise LifecycleError("No unique actual merged PR identifies this source head")
        value = checkout_guard._gh("repos/" + repository + "/pulls/" + str(candidates[0]["number"]), deadline)
    base = record.get("checkout_guard", {}).get("base", {}).get("commit") if record else None
    return _normalize_delivery(value, base)


def _tree_entries(root, commit):
    entries = {}
    result = _git(root, "ls-tree", "-r", "-z", commit)
    for raw in result.stdout.split(b"\0"):
        if not raw:
            continue
        header, path = raw.split(b"\t", 1)
        mode, kind, oid = header.split()
        entries[os.fsdecode(path)] = {"mode": mode.decode(), "oid": oid.decode(), "type": kind.decode()}
    return entries


def integration_status(checkout, source_tip, target_ref, *, delivery=None, remote_observation=None):
    """Read-only exact preservation at the pinned integration commit.

    An injected delivery is a trusted provider boundary for adapters/tests; public
    CLI paths always discover provider facts. This helper never fetches objects.
    """
    report = {"schema": 1, "status": "unavailable", "verified": False, "source_head": source_tip,
              "source_base": None, "target_tip": None, "merge_commit": None, "method": None,
              "changed_paths": [], "blockers": [],
              "coverage": {"objects": "Local objects only; no fetch/prune", "provider": "Unavailable until observed"}}
    try:
        root = Path(checkout).resolve(strict=True)
        source_tip = _oid(source_tip, "source head")
        value = _normalize_delivery(delivery) if delivery is not None else _discover_delivery(root, None, source_tip)
        report.update(source_base=value["source_base"], merge_commit=value["merge_commit"], method=value["method"])
        report["delivery"] = value
        report["coverage"]["provider"] = "Explicit provider observation" if delivery is not None else "Bounded current GitHub GET"
        if value["head"] != source_tip:
            raise LifecycleError("Source branch advanced or differs from the frozen merged PR head")
        if _target_branch(target_ref) != _target_branch(value["target"]):
            raise LifecycleError("Actual merged target differs from the authorized target")
        if remote_observation is not None:
            if remote_observation.get("available") is not True:
                raise LifecycleError("Actual remote target state is unavailable")
            target = remote_observation.get("target_tip")
            report["coverage"]["target"] = "Actual advertised target observation"
        else:
            target = _resolve(root, target_ref)
            report["coverage"]["target"] = "Locally available target ref; remote freshness not established"
        report["target_tip"] = target
        for name, oid in [("source base", value["source_base"]), ("source head", source_tip),
                          ("integration commit", value["merge_commit"]), ("target tip", target)]:
            if oid is None or _resolve(root, oid) != oid:
                raise LifecycleError(name + " objects are unavailable locally; fetch is not performed")
        if not _ancestor(root, value["source_base"], source_tip):
            raise LifecycleError("Source base does not establish the frozen source history")
        if not _ancestor(root, value["merge_commit"], target):
            raise LifecycleError("Actual target no longer contains the pinned integration commit")
        # A normal provider merge records both the target immediately before
        # integration and the exact reviewed head. The original flight pin can
        # predate upstream changes already included in the reviewed branch.
        # Only an exact ordered two-parent merge proves that narrower delta.
        # A dependent flight may have launched from an unmerged descendant of
        # the provider merge base; verify inherited changes from that base too.
        parents = _out(root, "rev-list", "--parents", "-n", "1", value["merge_commit"]).split()[1:]
        reviewed_base = value["source_base"]
        if len(parents) == 2 and parents[1] == source_tip:
            bases = _out(root, "merge-base", "--all", parents[0], source_tip).splitlines()
            if len(bases) != 1 or not (_ancestor(root, value["source_base"], bases[0])
                                       or _ancestor(root, bases[0], value["source_base"])):
                raise LifecycleError("Exact provider merge lacks a unique merge base comparable to the original source pin")
            if bases[0] != source_tip:
                reviewed_base = bases[0]
        elif len(parents) > 2 and source_tip in parents:
            raise LifecycleError("Provider integration has ambiguous source parent history")
        report["reviewed_source_base"] = reviewed_base
        base, source, merged = [_tree_entries(root, x) for x in [reviewed_base, source_tip, value["merge_commit"]]]
        paths = sorted(path for path in base.keys() | source.keys() if base.get(path) != source.get(path))
        for path in paths:
            expected, observed = source.get(path), merged.get(path)
            same = expected == observed
            row = {"path": path, "mode": expected.get("mode") if expected else None,
                   "oid": expected.get("oid") if expected else None,
                   "observed_mode": observed.get("mode") if observed else None,
                   "observed_oid": observed.get("oid") if observed else None, "verified": same}
            report["changed_paths"].append(row)
            if not same:
                report["blockers"].append("Source bytes/mode/deletion not preserved at integration: " + path)
        if report["blockers"]:
            report["status"] = "blocked"
        else:
            report.update(status="verified", verified=True)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        report["blockers"].append(str(error))
    return report


def _private_file(path, roots):
    raw = Path(path).expanduser()
    if raw.is_symlink():
        raise LifecycleError("Preservation evidence cannot be a symlink")
    path = raw.resolve(strict=True)
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
        raise LifecycleError("Preservation evidence must be an owned regular file")
    if any(path == root or root in path.parents for root in roots):
        raise LifecycleError("Preservation proof and copies must be outside disposable worktrees")
    if not any(parent.stat().st_uid == os.geteuid() and not stat.S_IMODE(parent.stat().st_mode) & 0o077
               for parent in path.parents):
        raise LifecycleError("Preservation evidence requires private external storage")
    return path


def _file_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _producer_document(path, sha256, mismatch):
    # The digest must authenticate the facts this invocation actually uses,
    # even if the producer replaces the pathname while publishing a receipt.
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != sha256:
        raise LifecycleError(mismatch)
    return json.loads(raw)


def _external_scope(root, registry, records, record, item, *, inventory=None, output_preservation=()):
    path = no_links(item["identity"])
    protected = [root, registry.directory, Path(record["repository"]["git_common_dir"]),
                 Path(os.environ.get("FLIGHTCHECK_STATE_DIR") or
                      Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "flightcheck"),
                 Path(item["producer"]["reference"])]
    protected.extend(Path(entry["path"]) for entry in launch_detection._worktrees(root))
    items = (record.get("cleanup") or {}).get("inventory", []) if inventory is None else inventory
    protected.extend(Path(row["producer"]["reference"]) for row in items if row["kind"] == "external_output")
    for owner in records:
        protected.extend(Path(entry["path"]) for entry in [owner["checkout"], *owner["children"]])
        evidence = owner["configuration"]["values"].get("evidence_dir")
        if evidence:
            protected.append(Path(evidence))
        cleanup = owner.get("cleanup") or {}
        protected.extend(Path(row["producer"]["reference"]) for row in cleanup.get("inventory", [])
                         if row["kind"] == "external_output")
        for event in cleanup.get("operations", []):
            proof = event.get("preservation") or {}
            protected.extend(Path(row["copy"]) for row in proof.get("files", []) if row.get("copy"))
            protected.extend(Path(value) for value in proof.get("retained_outputs", []))
            if event.get("event") == "external_preservation":
                protected.extend(Path(path) for raw in event["receipts"] for path in raw["paths"])
        if owner["flight"] != record["flight"] and owner["lifecycle"]["state"] != "closed":
            protected.extend(Path(row["identity"]) for row in cleanup.get("inventory", [])
                             if row["kind"] == "external_output")
    protected.extend(Path(path) for raw in output_preservation for path in raw["paths"])
    candidates = {str(parent).casefold() for parent in (path, *path.parents)}
    if any(str(value.resolve()).casefold() in candidates for value in protected):
        raise _Preserve("protected", "External output overlaps a checkout, private evidence, producer receipt, preservation copy or another owner")
    return path


@contextmanager
def _external_file(path):
    """Observe and lock an exact single-link file in an owner-controlled directory."""
    with ExitStack() as resources:
        parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        resources.callback(os.close, parent)
        directory = os.fstat(parent)
        if directory.st_uid != os.geteuid() or directory.st_mode & 0o022:
            raise _Preserve("protected", "External output directory is writable by other users")
        parent_identity = [directory.st_dev, directory.st_ino]
        try:
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        except FileNotFoundError:
            yield parent, parent_identity, None
            return
        with os.fdopen(fd, "rb") as stream:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or before.st_uid != os.geteuid() or before.st_nlink != 1:
                raise _Preserve("protected", "Output is shared or is not an owned, single-link regular file")
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise _Preserve("active", "The output is locked by an active producer") from error
            digest = hashlib.sha256()
            for chunk in iter(lambda: stream.read(65536), b""):
                digest.update(chunk)
            after = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            if _file_identity(before) != _file_identity(after) or not os.path.samestat(directory, path.parent.stat()):
                raise _Preserve("unfinished_work", "External output changed during observation")
            yield parent, parent_identity, {"file": _file_identity(after), "sha256": digest.hexdigest()}


def _file_identity(info):
    return [info.st_dev, info.st_ino, info.st_nlink, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def _register_external_output(record, item):
    # The receipt is part of the frozen scope, not a glob or caller-supplied
    # claim that an arbitrary external path is disposable.
    raw = item["producer"]
    receipt = _private_file(raw["reference"], [Path(record["checkout"]["path"]),
                                                  *(Path(entry["path"]) for entry in record["children"])])
    facts = _producer_document(receipt, raw["sha256"], "External output producer receipt digest differs")
    if (not isinstance(facts, dict) or facts.get("schema") != 1 or facts.get("flight") != record["flight"]
            or facts.get("repository") != record["repository"] or not isinstance(facts.get("files"), list)):
        raise LifecycleError("Producer receipt does not establish this flight's output ownership")
    rows = [row for row in facts["files"] if isinstance(row, dict) and row.get("path") == item["identity"]]
    if len(rows) != 1 or rows[0].get("disposable") is not True:
        raise LifecycleError("Producer receipt does not identify the exact disposable output")
    with _external_file(no_links(item["identity"])) as (_, parent, output):
        if (not output or rows[0].get("sha256") != output["sha256"]
                or rows[0].get("mode") != stat.S_IMODE(output["file"][3])):
            raise LifecycleError("External output identity differs from the producer receipt")
        return {"parent": parent, **output}


def _external_state(path, item, *, remove=False):
    expected = item["output_binding"]
    with _external_file(path) as (parent_fd, parent, output):
        if parent != expected["parent"]:
            raise _Preserve("unfinished_work", "External output parent identity changed")
        if output is None:
            return "already_absent"
        if output != {key: expected[key] for key in ("file", "sha256")}:
            raise _Preserve("unfinished_work", "External output was replaced or changed")
        if not remove:
            return "eligible"
        # Keep the producer lock and verified directory descriptor through the
        # mutation. Repeat the identity comparison immediately before unlink.
        live = os.stat(path.name, dir_fd=parent_fd, follow_symlinks=False)
        if _file_identity(live) != expected["file"] or not os.path.samestat(os.fstat(parent_fd), path.parent.stat()):
            raise _Preserve("unfinished_work", "External output changed before removal")
        os.unlink(path.name, dir_fd=parent_fd)
        return "removed"


def _ignored(root):
    raw = _git(root, "ls-files", "--others", "--ignored", "--exclude-standard", "-z").stdout
    files = [os.fsdecode(name) for name in raw.split(b"\0") if name]
    if len(files) > MAX_FILES or len(raw) > 2 * 1024 * 1024:
        raise LifecycleError("Ignored-file inventory exceeds bounded coverage; preserve the worktree")
    return files


def _preservation_producer(record, checkout, receipt, roots):
    if receipt.get("flight") != record["flight"]:
        raise LifecycleError("Preservation receipt belongs to another flight")
    producer = receipt.get("producer")
    if not isinstance(producer, dict) or not isinstance(producer.get("reference"), str):
        raise LifecycleError("Ignored/private files need an exact producer reference")
    producer_path = _private_file(producer.get("reference", ""), roots)
    original = _producer_document(producer_path, producer.get("sha256"), "Producer provenance digest differs")
    if (not isinstance(original, dict) or original.get("schema") != 1 or original.get("kind") != "generated-private-assets"
            or original.get("flight") != record["flight"] or original.get("checkout") != checkout
            or not original.get("source") or not original.get("reference")):
        raise LifecycleError("Producer provenance does not establish this flight's generated assets")
    return producer, original


def _retained_output_paths(original, roots):
    external = original.get("retained_outputs", [])
    if not isinstance(external, list) or len(external) > MAX_FILES:
        raise LifecycleError("Retained output inventory must be a bounded list")
    for name in external:
        path = Path(_text(name, "retained output path"))
        # This manifest is accounting only. Never inspect the named outputs.
        if (not path.is_absolute() or ".." in path.parts
                or any(path == root or root in path.parents for root in roots)):
            raise LifecycleError("Retained output must name an exact path outside disposable worktrees")
    return sorted(set(external))


def _current_output_preservation(record, preservation):
    """Collect exact paths to protect even if the worktree cannot start removal."""
    roots = [Path(row["identity"]) for row in record["cleanup"]["inventory"] if row["kind"] == "worktree"]
    checkout_paths = {str(root) for root in roots}
    outputs = [Path(row["identity"]) for row in record["cleanup"]["inventory"] if row["kind"] == "external_output"]
    scope = {str(parent).casefold() for path in outputs for parent in (path, *path.parents)}
    supplied = preservation if isinstance(preservation, list) else [preservation]
    protected = []
    for receipt in supplied:
        if not isinstance(receipt, dict) or receipt.get("checkout") not in checkout_paths:
            continue
        producer, original = _preservation_producer(record, receipt["checkout"], receipt, roots)
        paths = [producer["reference"], *_retained_output_paths(original, roots)]
        files = receipt.get("files")
        if not isinstance(files, list) or len(files) > MAX_FILES:
            raise LifecycleError("Preservation copy inventory is unavailable or unbounded")
        for row in files:
            name = _text(row.get("copy") if isinstance(row, dict) else None, "preservation copy")
            if not Path(name).is_absolute():
                raise LifecycleError("Preservation copy must name an exact external path")
            paths.append(name)
        resolved = {str(Path(path).resolve()) for path in paths}
        conflicts = sorted(path for path in resolved if path.casefold() in scope)
        if conflicts:
            protected.append({"checkout": receipt["checkout"], "producer": producer, "paths": conflicts})
    return protected


def _preserved(record, item, files, preservation):
    if not files:
        return {"verified": True, "files": []}
    roots = [Path(row["identity"]) for row in record["cleanup"]["inventory"] if row["kind"] == "worktree"]
    receipts = preservation if isinstance(preservation, list) else [preservation]
    receipts = [row for row in receipts if isinstance(row, dict) and row.get("checkout") == item["identity"]]
    if len(receipts) != 1:
        raise LifecycleError("Ignored/private files require one exact external preservation receipt")
    receipt = receipts[0]
    producer, original = _preservation_producer(record, item["identity"], receipt, roots)
    rows = receipt.get("files")
    if (not isinstance(rows, list) or len(rows) != len(files)
            or any(not isinstance(row, dict) or not isinstance(row.get("path"), str)
                   or not isinstance(row.get("copy"), str) for row in rows)
            or {row["path"] for row in rows} != set(files)):
        raise LifecycleError("Unknown ignored/private files are not covered by producer preservation")
    expected = [{key: row.get(key) for key in ("path", "sha256", "mode")} for row in rows]
    if original.get("files") != expected:
        raise LifecycleError("Preservation cannot invent ownership for files absent from producer provenance")
    observed = []
    for row in rows:
        name = _relative(row["path"])
        if not any(name == prefix.rstrip("/") or prefix.endswith("/") and name.startswith(prefix)
                   for prefix in item.get("owned_ignored_prefixes", [])):
            raise LifecycleError("Ignored file is outside the launch-authorized owned scope: " + name)
        source = Path(item["identity"]) / name
        if source.is_symlink() or not source.is_file():
            raise LifecycleError("Ignored source type is uncertain: " + name)
        target = _private_file(row.get("copy", ""), roots)
        if (_file_hash(source) != row.get("sha256") or _file_hash(target) != row.get("sha256")
                or stat.S_IMODE(source.stat().st_mode) != row.get("mode")
                or stat.S_IMODE(target.stat().st_mode) != row.get("mode")):
            raise LifecycleError("Generated private source/copy bytes or modes changed: " + name)
        observed.append({"path": name, "sha256": row["sha256"], "mode": row["mode"], "copy": str(target)})
    proof = {"verified": True, "producer": producer, "files": observed, "receipt_sha256": _hash(receipt)}
    external = _retained_output_paths(original, roots)
    if external:
        proof["retained_outputs"] = external
    return proof


def _verify_saved_copies(proof, files, roots):
    if not (files or proof.get("retained_outputs")):
        return
    producer = proof["producer"]
    path = _private_file(producer["reference"], roots)
    if _file_hash(path) != producer["sha256"]:
        raise LifecycleError("Retained producer proof changed after removal")
    for row in files:
        target = _private_file(row["copy"], roots)
        if _file_hash(target) != row["sha256"] or stat.S_IMODE(target.stat().st_mode) != row["mode"]:
            raise LifecycleError("Retained private copy changed after removal: " + row["path"])


def _saved_preservation(record, item, *, allow_retained=False):
    """Verify external copies bound before native action or approved retention."""
    intent = next((row for row in reversed(_events(record, item["id"])) if row.get("event") == "intent"), None)
    proof = intent.get("preservation") if intent else None
    if intent is None and allow_retained:
        cleanup = record["cleanup"]
        closure = cleanup.get("closure", {})
        row = next((x for x in closure.get("artifacts", []) if x.get("id") == item["id"]), {})
        if (record["lifecycle"]["state"] == "closed" and closure.get("disposition_complete") is True
                and closure.get("binding") == cleanup.get("frozen_binding")
                and row.get("identity") == item["identity"]
                and row.get("expected_oid") == cleanup["frozen_binding"]["source_head"]
                and row.get("disposition") == "retained_accepted"):
            verify_handoff(record, closure.get("accountable_handoff"), cleanup["frozen_binding"]["source_head"])
            proof = row.get("preservation")
    if not isinstance(proof, dict):
        raise LifecycleError("Native removal lacks its pre-action preservation observation")
    if not proof.get("verified"):
        raise LifecycleError("Private preservation was not verified before native removal")
    roots = [Path(row["identity"]) for row in record["cleanup"]["inventory"] if row["kind"] == "worktree"]
    _verify_saved_copies(proof, proof.get("files", []), roots)
    return proof


def _saved_output_inventory(record, item, latest):
    """Account for earlier Git outputs separately from the exact retry receipt."""
    files = list(latest.get("files", []))
    retained = set(latest.get("retained_outputs", []))
    intents = [event for event in _events(record, item["id"]) if event.get("event") == "intent"]
    if len(intents) > 1 and _git_cleanup_intent(record, item, intents[-1]):
        operation = intents[-1]["operation_id"]
        known_paths = {entry["path"] for entry in files}
        roots = [Path(row["identity"]) for row in record["cleanup"]["inventory"] if row["kind"] == "worktree"]
        for attempt in reversed(intents[:-1]):
            if attempt.get("operation_id") != operation or not _git_cleanup_intent(record, item, attempt):
                continue
            proof = attempt["preservation"]
            older_files = [entry for entry in proof.get("files", []) if entry["path"] not in known_paths]
            older_retained = set(proof.get("retained_outputs", [])) - retained
            if older_files or older_retained:
                _verify_saved_copies(proof, older_files, roots)
                files.extend(older_files)
                known_paths.update(entry["path"] for entry in older_files)
                retained.update(older_retained)
    return files, sorted(retained)


def _output_state(path, checkout_stat, name):
    """Observe a bound output without traversing links or a replaced checkout."""
    parts = PurePosixPath(_relative(name)).parts
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        with ExitStack() as opened:
            directory = os.open(path, flags)
            opened.callback(os.close, directory)
            if not os.path.samestat(checkout_stat, os.fstat(directory)):
                return "unknown"
            try:
                for component in parts[:-1]:
                    directory = os.open(component, flags, dir_fd=directory)
                    opened.callback(os.close, directory)
                entry = os.stat(parts[-1], dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                return "absent"
            return "retained" if stat.S_ISREG(entry.st_mode) else "unknown"
    except OSError:
        return "unknown"


def _current_policy(root, record, supplied):
    import checkout_guard
    if supplied is None:
        names = {row.get("branch") for row in record["cleanup"]["inventory"] if row["kind"] == "worktree"}
        names |= {row["identity"][len("refs/heads/"):] for row in record["cleanup"]["inventory"]
                  if row["kind"] in ("local_branch", "remote_branch")}
        names.discard(None)
        return checkout_guard.resolve_policy(root, record["repository"]["id"], branch_names=sorted(names))
    return checkout_guard._policy(root, record["repository"]["id"], supplied)


def _frozen_delivery(root, record, source_tip, supplied):
    if supplied is not None:
        value = supplied(root, record, source_tip) if callable(supplied) else supplied
        return _normalize_delivery(value, record.get("checkout_guard", {}).get("base", {}).get("commit"))
    frozen = record.get("cleanup", {}).get("frozen_delivery")
    if frozen:
        return _normalize_delivery(frozen)
    return _discover_delivery(root, record, source_tip)


def _record_head(root, record):
    cleanup = record["cleanup"]
    frozen = cleanup.get("frozen_binding", {})
    if frozen.get("source_head"):
        return frozen["source_head"]
    branch = record["checkout"].get("branch")
    tip = _local_ref(root, "refs/heads/" + branch) if branch else None
    return tip or record.get("delivery", {}).get("head") or record["checkout"]["commit"]


def _events(record, artifact_id):
    return [row for row in record.get("cleanup", {}).get("operations", []) if row.get("artifact_id") == artifact_id]


def _native_done(events, operation_id=None):
    return next((row for row in reversed(events)
                 if row.get("event") == "native_ack" and row.get("state") in ("removed", "already_absent")
                 and (operation_id is None or row.get("operation_id") == operation_id)), None)


def _effective_outcome(outcomes):
    last = outcomes[-1] if outcomes else None
    if (last and last.get("event") in ("native_ack", "outcome")
            and last.get("state") in ("failed", "unknown") and last.get("operation_id")):
        # A refusal or lost response can be recorded after verified success.
        return _native_done(outcomes, last["operation_id"]) or last
    return last


def _conflicting_reservations(records, record, item):
    conflicts = []
    for other in records:
        if item["kind"] in ("local_branch", "remote_branch"):
            if other["repository"]["id"].lower() != record["repository"]["id"].lower():
                continue
            if (item["kind"] == "local_branch" and
                    other["repository"]["git_common_dir"] != record["repository"]["git_common_dir"]):
                continue
            matching = reservation_conflicts(other, ref=item["identity"])
        elif item["kind"] in ("worktree", "external_output", "runtime_process"):
            matching = reservation_conflicts(other, path=item["identity"])
        else:
            continue
        for reserved in matching:
            if item["kind"] == "remote_branch" and reserved.get("kind") in ("worktree", "local_branch"):
                continue
            if item["kind"] == "local_branch" and reserved.get("kind") == "remote_branch":
                continue
            if other["flight"] == record["flight"] and reserved.get("kind") != "native_operation":
                continue  # Later same-plan cleanup may resolve its own ordinary retention.
            conflicts.append(reserved)
    return conflicts


def _native_management(record, item, observation):
    if (isinstance(observation, dict) and observation.get("managed") is True
            and isinstance(observation.get("reference"), str) and observation["reference"].strip()
            and observation.get("flight") == record["flight"] and observation.get("client") == item["client"]
            and observation.get("path") == item["identity"] and observation.get("git_dir") == item["git_dir"]
            and observation.get("session") in record["client"]["sessions"]):
        return {key: observation[key] for key in ("managed", "flight", "client", "path", "git_dir", "session", "reference")}
    return None


def _has_native_route(record, item):
    return item.get("management") == "native" or any(
        event.get("event") == "intent" and event.get("route") == "native"
        for event in _events(record, item["id"]))


def _ordinary_git_authorized(record, item):
    fallback = record["configuration"]["values"].get("checkout_policy", {})
    path = Path(item["identity"])
    managed_root = Path.home() / ".codex/worktrees"
    return (item.get("management") == "manual" and item.get("git_managed") is True
            and fallback.get("git_fallback") is True and bool(fallback.get("fallback_reference"))
            and path != managed_root and managed_root not in path.parents)


def _git_cleanup_intent(record, item, intent):
    if intent.get("route") == "git":
        return True
    # Earlier clients omitted the route and marked an authorized Git attempt.
    if ("route" in intent or intent.get("attempted") is not True
            or not _ordinary_git_authorized(record, item) or _has_native_route(record, item)):
        return False
    if any(event.get("event") in ("dispatch", "native_ack", "native_ack_rejected")
           or "native_management" in event for event in _events(record, item["id"])):
        return False
    binding = record["cleanup"].get("frozen_binding")
    if not binding or intent.get("expected_oid") != binding.get("source_head"):
        return False
    operation = "cleanup-" + _hash({"plan": _hash(binding), "artifact": item["id"]})[:24]
    return intent.get("operation_id") == operation


def _native_dispatched(events, intent):
    return intent.get("attempted") is True or any(
        event.get("event") == "dispatch" and event.get("operation_id") == intent["operation_id"]
        for event in events)


def _operation_problem(record, item, retention):
    native = _has_native_route(record, item)
    if retention is None and not native:
        return None  # Preserve existing Git/ref interruption recovery.
    events = _events(record, item["id"])
    outcomes = [x for x in events if x.get("event") in ("outcome", "native_ack", "owner_manual")]
    last = _effective_outcome(outcomes)
    if last and last.get("state") in ("failed", "unknown"):
        actual = last.get("operation_state", last["state"])
        if actual not in ("failed", "unknown"):
            actual = "unknown"
        code = ("native_" if native else "operation_") + actual
        if not native and actual == "failed":
            code = "cleanup_failed"
        return _Preserve(code, "Prior cleanup outcome remains " + actual + "; reconcile before a new attempt", actual)
    intents = [x for x in events if x.get("event") == "intent"]
    if intents:
        intent = intents[-1]
        resolved = last and events.index(last) > events.index(intent)
        if not resolved:
            if native and not _native_dispatched(events, intent):
                return _Preserve("native_pending", "Native cleanup request awaits an actual invocation/result", "pending")
            return _Preserve("native_unknown" if native else "operation_unknown",
                             "Prior operation has no reconciled outcome; conflicting mutation is prohibited", "unknown")
    return None


def _dispositions(report, retention):
    """Describe accounting separately from actual mutation outcomes."""
    report["retained_artifacts"] = []
    for row in report["artifacts"]:
        reservations = copy.deepcopy(row.get("reservations", {"paths": [], "refs": [], "names": []}))
        if row["kind"] in ("worktree", "external_output", "runtime_process"):
            reservations["paths"] = sorted(set(reservations.get("paths", []) + [row["identity"]]))
        elif row["kind"] in ("local_branch", "remote_branch"):
            reservations["refs"] = sorted(set(reservations.get("refs", []) + [row["identity"]]))
        row["reservations"] = reservations
        if row["state"] in ("removed", "already_absent"):
            row.update(disposition="cleanup_complete", operation_state=row["state"])
        else:
            row.setdefault("operation_state", "pending" if row["state"] == "eligible" else "blocked")
            policy = _artifact_policy(retention, row["id"])
            rule = policy and policy["allowed_reasons"].get(row.get("reason_code"))
            if row["state"] != "eligible" and rule and not row.get("verification_blocked"):
                row.update(disposition="retained_accepted", policy_reference=policy["reference"],
                           next_action=rule["next_action"] + " [" + row["identity"] + "]",
                           responsible=rule["responsible"], reason="; ".join(row["blockers"]))
                report["retained_artifacts"].append(copy.deepcopy(row))
            else:
                row["disposition"] = "pending"
    blockers = list(report["global_blockers"])
    for row in report["artifacts"]:
        if row["disposition"] == "pending":
            blockers.extend(row["id"] + ": " + reason for reason in row["blockers"])
            if row["blockers"] and "next_action" not in row:
                row["next_action"] = {
                    "unfinished_work": "Preserve the changed artifact; reconcile its ownership before retrying the original lease.",
                    "checked_out": "Resolve the checkout using this branch before retrying local ref removal.",
                    "reappeared": "Keep the new artifact and reconcile its ownership without reusing the former removal.",
                    "active": "Have the current owner verify the artifact is idle before resuming the recorded cleanup.",
                }.get(row.get("reason_code"), "Re-observe the exact artifact and resolve the reported blocker before retrying.")
    report["blockers"] = blockers
    report["cleanup_complete"] = (not report["global_blockers"] and
                                  all(row["disposition"] == "cleanup_complete" for row in report["artifacts"]))
    report["disposition_complete"] = (not report["global_blockers"] and
                                      all(row["disposition"] != "pending" for row in report["artifacts"]))
    report["complete"] = report["disposition_complete"]
    report["ready"] = not blockers
    report["actionable"] = not report["global_blockers"] and any(row["state"] == "eligible" for row in report["artifacts"])
    report["status"] = ("closed_with_retained_artifacts" if report["complete"] and report["retained_artifacts"]
                        else "complete" if report["complete"] else "ready" if report["ready"] else "blocked")
    return report


def _synthetic_source(root, registry, record, scope, policy):
    """Re-establish the original test-only launch and protected source, without a delivery."""
    import checkout_guard
    worker = record["checkout"]
    guard = record["checkout_guard"]
    history = guard["history"]
    base = guard.get("base", {})
    launch = guard.get("git_launch", {})
    original = history[0]
    closed = record["lifecycle"]["state"] == "closed"
    manual = record["cleanup"].get("registration", {}).get("synthetic_manual")
    if (record["lifecycle"]["state"] not in ("active", "closed") or record["children"] or record["issues"]
            or record["pull_requests"] or record.get("landing") or record["grants"]
            or worker["kind"] != "disposable-temporary" or worker["management"] != "manual" or not worker["branch"]
            or not base.get("commit") or worker["commit"] != base["commit"] or scope.get("source_base") != base["commit"]
            or launch.get("control_checkout") != str(root) or original.get("action") != "adopt"
            or original.get("checkout") != worker or original.get("children") != []
            or guard["generation"] != (2 if closed else 1) or len(history) != (2 if closed else 1)
            or closed and (not manual or history[1].get("action") != "release"
                           or history[1].get("reference") != manual["reference"])
            or scope.get("purpose") != "synthetic-test-only"):
        raise LifecycleError("Synthetic closure requires the unchanged original test-only Git launch without issue or delivery ownership")
    anchor = guard["anchors"].get(worker["path"], {})
    admin = anchor.get("git_dir")
    if (not admin or Path(admin).parent != Path(record["repository"]["git_common_dir"]) / "worktrees"
            or any(anchor.get(key) != worker[key] for key in ("branch", "commit", "kind", "management", "execution_host"))
            or scope.get("worktree") != dict(worker, git_dir=admin) or scope.get("flight") != record["flight"]
            or scope.get("repository") != record["repository"]):
        raise LifecycleError("Synthetic closure scope differs from the original registry and Git-managed checkout")
    pointers = scope.get("launch")
    if not isinstance(pointers, dict) or set(pointers) != {"proposal", "client_observation", "receipt"}:
        raise LifecycleError("Synthetic closure needs the original private launch proposal, client observation and receipt")
    proposal = checkout_guard.validate_record(_evidence_object(record, pointers["proposal"]))
    client = checkout_guard._client(_evidence_object(record, pointers["client_observation"]), proposal["client"])
    receipt = _evidence_object(record, pointers["receipt"])
    disposition = proposal["lifecycle"].get("disposition")
    # Admit only explicit canonical test-only wording and the exact historical
    # SSH Desktop baseline wording. Other prose cannot establish test-only use.
    purposes = {
        "Isolated synthetic test baseline only; retain evidence, no cleanup authority": "synthetic-test-only baseline",
        "Isolated synthetic SSH Desktop baseline only; retain evidence, no cleanup authority":
            "Actual separate remote SSH Desktop baseline; Git worktree placement under owner-scoped source policy",
    }
    if (not isinstance(disposition, str) or disposition not in purposes
            or client.get("provenance", {}).get("purpose") != purposes[disposition]
            or scope.get("original_disposition") != disposition
            or not closed and record["lifecycle"] != proposal["lifecycle"]
            or proposal["lifecycle"]["state"] != "active" or proposal["issues"] or proposal["pull_requests"]
            or proposal["grants"] or proposal["children"] or proposal.get("landing")
            or any(proposal[key] != record[key] for key in ("flight", "task", "card", "repository", "configuration", "client", "delivery"))
            or any(worker.get(key) != value for key, value in proposal["checkout"].items())
            or client != guard["client_observation"] or client != original.get("client")
            or checkout_guard._digest({"record": proposal, "base": base, "client": client,
                                       "decision": original["decision"]}) != launch.get("request_sha256")):
        raise LifecycleError("Original launch preimage does not establish the explicitly scoped test-only baseline")
    observed = receipt.get("checkout", {})
    if (receipt.get("status") != "verified" or receipt.get("flight") != record["flight"]
            or receipt.get("repository") != record["repository"] or receipt.get("base") != base
            or receipt.get("registry") != str(registry.directory)
            or receipt.get("checkout_binding") != {"registry": str(registry.directory), "flight": record["flight"]}
            or receipt.get("generation") != 1 or receipt.get("configuration_revision") != guard["configuration_revision"]
            or receipt.get("launch") != {"route": "git", "created": True, "control_checkout": str(root)}
            or any(observed.get(key) != worker[key] for key in ("path", "branch", "commit", "execution_host"))
            or observed.get("git_dir") != admin or observed.get("git_common_dir") != record["repository"]["git_common_dir"]
            or observed.get("isolated") is not True or observed.get("dirty") is not False
            or observed.get("untracked") != [] or observed.get("tracked_changes") != []
            or observed.get("unfinished_identity") != anchor.get("unfinished_identity")):
        raise LifecycleError("Original verified Git launch receipt does not bind this clean baseline and Registry")
    topic = _ref("refs/heads/" + worker["branch"])
    target = _target_branch(record["delivery"].get("target"))
    protected = policy.get("observed_protected_branches", policy["protected_branches"])
    if (record["delivery"].keys() != {"target"} or target != policy["default_branch"] or target not in protected
            or worker["branch"] in policy["protected_branches"] or scope.get("topic") != topic or scope.get("target") != target):
        raise LifecycleError("Synthetic source must remain unchanged in the actual protected default target and its topic must be disposable")
    endpoint = _push_endpoint(root, "origin", record["repository"]["id"])
    if endpoint != scope.get("endpoint"):
        raise LifecycleError("Actual synthetic baseline endpoint differs from the exact owner scope")
    tip = _advertised(root, endpoint, "refs/heads/" + target, pin_endpoint=True)
    if not tip or _resolve(root, tip) != tip or not _ancestor(root, base["commit"], tip):
        raise LifecycleError("Actual protected target does not contain the unchanged original synthetic source")
    # The original owner decision covers local artifacts only. Observe any
    # remote topic without treating its presence as local cleanup authority or
    # a local closure blocker. An unavailable remote observation still blocks.
    remote_topic = _advertised(root, endpoint, topic, pin_endpoint=True)
    return {"source_head": base["commit"], "target": target, "target_tip": tip, "endpoint": endpoint,
            "remote_topic_absent": remote_topic is None, "remote_topic_oid": remote_topic,
            "remote_cleanup_authorized": False, "verified": True}


def _superseded_source(root, registry, record, decision, *, registering=False):
    """Verify an explicitly retired source independently of a merged PR for it."""
    worker = record["checkout"]
    if (not isinstance(decision, dict) or set(decision) != {
            "schema", "authority", "reference", "flight", "repository", "source_head",
            "successor", "successor_head", "bundle", "inventory"}
            or decision["schema"] != 1 or decision["authority"] != "owner"
            or decision["flight"] != record["flight"] or decision["repository"] != record["repository"]
            or record["lifecycle"]["state"] not in ("paused", "closed")
            or record["children"] or record["pull_requests"] or record.get("landing")
            or record["grants"].get("delivery") or worker["management"] != "manual"
            or worker["kind"] != "disposable-temporary" or not worker["branch"]):
        raise LifecycleError("Superseded closeout requires an explicitly authorized paused, undelivered Git flight")
    _text(decision["reference"], "owner supersession reference")
    head = _oid(decision["source_head"])
    successor_head = _oid(decision["successor_head"])
    successor = registry.get(decision["successor"])
    if (not successor or successor["flight"] == record["flight"]
            or successor["repository"] != record["repository"]
            or not set(record["issues"]) & set(successor["issues"])
            or successor["lifecycle"]["state"] != "closed"
            or successor.get("landing", {}).get("verified_delivery", {}).get("head") != successor_head):
        raise LifecycleError("Superseded closeout requires the exact verified closed successor in this repository")
    history = successor.get("checkout_guard", {}).get("history", [])
    dependency = history[0].get("decision", {}) if history else {}
    if dependency.get("dependent_flight") is not True or dependency.get("depends_on") != record["flight"]:
        raise LifecycleError("The successor's recorded launch does not identify this original flight")
    closed = closure_status(root, registry, successor["flight"])
    if not closed.get("disposition_complete") or not closed.get("cleanup_complete"):
        raise LifecycleError("The dependent successor must have verified integration and cleanup")
    topic = _ref("refs/heads/" + worker["branch"])
    inventory = decision["inventory"]
    if (not isinstance(inventory, list) or any(_artifact(item) != item for item in inventory)
            or any(item.get("retain") or item["owned_ignored_prefixes"]
                   or item["kind"] not in ("worktree", "local_branch", "runtime_process") for item in inventory)
            or {(item["kind"], item["identity"]) for item in inventory if item["kind"] != "runtime_process"}
               != {("worktree", worker["path"]), ("local_branch", topic)}
            or not all(item.get("git_managed") is True for item in inventory if item["kind"] == "worktree")):
        raise LifecycleError("Superseded cleanup must name only the exact Git worker, local topic and scoped runtime")
    endpoint = _push_endpoint(root, "origin", record["repository"]["id"])
    if _advertised(root, endpoint, topic, pin_endpoint=True) is not None:
        raise LifecycleError("An undelivered superseded remote topic must remain absent")
    bundle = _evidence_file(record, decision["bundle"])
    roots = [Path(item["path"]) for row in registry.read()["records"]
             for item in [row["checkout"], *row["children"]] if item["kind"] == "disposable-temporary"]
    # Linked worktree administration lives outside the checkout but Git removes
    # it with the worktree. Keep recovery material outside repository internals.
    roots.append(Path(record["repository"]["git_common_dir"]))
    _private_file(bundle, roots)
    _git(root, "bundle", "verify", str(bundle))
    heads = {ref: oid for oid, ref in
             (line.split() for line in _out(root, "bundle", "list-heads", str(bundle)).splitlines())}
    if heads.get(topic) != head:
        raise LifecycleError("The recovery bundle must preserve the original exact topic and source head")
    if registering or _lexists(worker["path"]):
        import checkout_guard
        observed = checkout_guard.observe(worker["path"])
        anchor = record["checkout_guard"]["anchors"][worker["path"]]
        pin = successor["checkout_guard"]["base"]["commit"]
        if (observed["commit"] != head or observed["branch"] != worker["branch"]
                or observed["git_dir"] != anchor["git_dir"] or observed["git_common_dir"] != record["repository"]["git_common_dir"]
                or observed["execution_host"] != anchor["execution_host"] or observed["dirty"] or observed["untracked"]
                or _ignored(worker["path"]) or not _ancestor(root, worker["commit"], head)
                or not _ancestor(root, pin, head) or not _ancestor(root, pin, successor_head)):
            raise LifecycleError("The original clean Git checkout and dependent source lineage must match the authorized head")
    if registering:
        # Recover into an empty repository so a thin bundle or missing parent
        # cannot rely on objects that disappear with the superseded ref.
        with tempfile.TemporaryDirectory(prefix="flightcheck-superseded-bundle-") as directory:
            _git(root, "init", "--bare", "--template=", directory)
            _git(directory, "bundle", "unbundle", str(bundle), timeout=60)
            _git(directory, "fsck", "--full", "--no-reflogs", head, timeout=60)
        if _file_hash(bundle) != decision["bundle"]["sha256"]:
            raise LifecycleError("The recovery bundle changed during independent verification")
    return {"source_head": head, "successor": successor["flight"], "successor_head": successor_head,
            "bundle": copy.deepcopy(decision["bundle"]), "remote_topic_absent": True, "verified": True}


def finish_superseded(checkout, registry, flight, decision, *, client_state, policy=None):
    """Record and resume owner-authorized disposition without fabricating delivery."""
    from checkout_guard import release
    registry = _registry(registry)
    with _landing_execution(registry, flight):
        _, state, record = _read(registry, flight)
        root = _landing_control(checkout, record)
        if (not isinstance(client_state, dict) or client_state.get("client") != record["client"]["name"]
                or client_state.get("safely_left") is not True):
            raise LifecycleError("Superseded cleanup requires the owning client's safe-leave observation")
        if not isinstance(decision, dict) or not isinstance(decision.get("inventory"), list):
            raise LifecycleError("Supply the exact owner supersession decision and cleanup inventory")
        decision = dict(decision, inventory=[_artifact(item) for item in decision["inventory"]])
        cleanup = record["cleanup"]
        prior = cleanup.get("registration", {}).get("superseded")
        if prior is None:
            if cleanup.get("inventory") or record["grants"].get("cleanup") or record["lifecycle"]["state"] != "paused":
                raise LifecycleError("Superseded closeout cannot replace a registered disposition or active flight")
            _superseded_source(root, registry, record, decision, registering=True)
            reference = decision["reference"]
            record["grant_reference"] = reference
            record["grants"].setdefault("cleanup", []).append({"authority": "owner", "reference": reference,
                "inventory": decision["inventory"], "superseded_sha256": _hash(decision)})
            record, _ = _register_cleanup(root, registry, state, record, decision["inventory"], reference,
                                          superseded=True)
            record["cleanup"]["registration"]["superseded"] = decision
            registry.save(record, expected_revision=state["revision"])
        elif prior != decision:
            raise LifecycleError("Resume the original exact superseded cleanup decision")
        options = {"policy": policy, "client_state": client_state}
        planned = plan(root, registry, flight, **options)
        result = planned if planned.get("disposition_complete") else apply(root, registry, flight, planned, **options)
        if not result.get("disposition_complete"):
            return dict(result, status="superseded cleanup pending", complete=False)
        closed = release(registry, flight, decision["reference"], control_checkout=root, **options)
        return dict(closed["record"]["cleanup"]["closure"], status="superseded cleanup complete", complete=True)


def _build_plan(checkout, registry, flight, *, delivery=None, policy=None, client_state=None,
                preservation=None, after_apply=False, preparing_owner=None):
    if preparing_owner is None:
        registry, state, record = _read(registry, flight)
    else:
        state, record = preparing_owner
    root = _root(checkout, record)
    cleanup = record.get("cleanup")
    report = {"schema": 1, "flight": flight, "status": "blocked", "ready": False, "complete": False,
              "blockers": [], "global_blockers": [], "artifacts": [], "registry_revision": state["revision"]}
    if not isinstance(cleanup, dict) or cleanup.get("protocol") != PROTOCOL:
        report["blockers"].append("Required cleanup protocol is not registered; historical ownership is not a cleanup grant")
        return report
    if not cleanup.get("inventory") or not cleanup.get("reference"):
        report["blockers"].append("Concrete cleanup inventory/authorization is pending")
        return report
    grant = _disposition_grant(record, cleanup["reference"], cleanup["inventory"])
    if _hash(grant) != cleanup["grant_sha256"]:
        report["blockers"].append("Cleanup grant changed after registration; do not expand the existing plan")
        return report
    accepted = None
    post_merge_retention = cleanup.get("registration", {}).get("post_merge_retention")
    post_merge_manual = cleanup.get("registration", {}).get("post_merge_manual")
    synthetic = cleanup.get("registration", {}).get("synthetic_manual")
    superseded = cleanup.get("registration", {}).get("superseded")
    owner_manual = post_merge_manual or synthetic
    if superseded and (owner_manual or post_merge_retention or not grant
                       or grant.get("superseded_sha256") != _hash(superseded)
                       or cleanup["reference"] != superseded.get("reference")):
        report["blockers"].append("Superseded cleanup authority differs from the frozen decision")
        return report
    if superseded and record["lifecycle"]["state"] != "closed" and (
            not isinstance(client_state, dict) or client_state.get("client") != record["client"]["name"]
            or client_state.get("safely_left") is not True
            or Path.cwd().resolve().is_relative_to(Path(record["checkout"]["path"]))):
        report["blockers"].append("Superseded cleanup requires a current safely-left owning client")
        return report
    if owner_manual:
        report["owner_manual_only"] = True
    if post_merge_retention or post_merge_manual:
        landing = record["landing"]
        prepared = landing["merged_preparation"]
        accepted = landing["verified_delivery"]
    elif grant and "landing_choice" in grant:
        landing = record.get("landing") or {}
        prepared = landing.get("merged_preparation") or landing.get("prepared") or {}
        accepted = landing.get("verified_delivery")
        if not accepted or not prepared.get("cleanup_grant_sha256"):
            report["blockers"].append("Combined cleanup awaits the prepared landing's verified merge and integration")
            return report
        current_grant = _grant(record, prepared["reference"])
        if (_hash(current_grant) != prepared["cleanup_grant_sha256"]
                or current_grant.get("inventory") != grant["inventory"]):
            report["blockers"].append("Prepared cleanup authority no longer matches the exact registered inventory")
            return report
    try:
        retention = None if owner_manual else _retention_policy(record)
        current_policy = _current_policy(root, record, policy)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        report["blockers"].append(str(error))
        return report
    protected = set(current_policy["protected_branches"]) | {current_policy["default_branch"]}
    protected |= set(record["configuration"]["values"].get("protected_branches", []))
    # Frozen cleanup authority does not survive a contradictory ownership edit.
    # A supported checkout handoff keeps the old owned checkout among children;
    # ordinary commit advances need only protect their affected artifacts.
    owned_checkouts = [record["checkout"], *record["children"]]
    for item in cleanup["inventory"]:
        if item["kind"] == "worktree":
            owned = next((entry for entry in owned_checkouts if entry["path"] == item["identity"]), None)
            if owned is None or any(owned.get(key) != item.get(field) for key, field in
                                    (("branch", "branch"), ("management", "management"), ("kind", "classification"))):
                report["blockers"].append("Registered worktree ownership changed; reconcile the flight association before cleanup")
    source_tip = (superseded["source_head"] if superseded else synthetic["scope"]["source_base"] if synthetic else
                  accepted["head"] if accepted else _record_head(root, record))
    try:
        if superseded:
            if delivery is not None:
                raise LifecycleError("An undelivered superseded flight cannot substitute PR delivery")
            report["superseded_source"] = _superseded_source(root, registry, record, superseded)
            actual_delivery = None
        elif synthetic:
            if delivery is not None:
                raise LifecycleError("Synthetic closure cannot substitute a PR delivery")
            report["synthetic_source"] = _synthetic_source(root, registry, record, synthetic["scope"], current_policy)
            actual_delivery = None
        else:
            actual_delivery = _frozen_delivery(root, record, source_tip, accepted if delivery is None and accepted else delivery)
            if accepted and actual_delivery != accepted:
                raise LifecycleError("Cleanup must use the recorded actual merge and accepted source head")
            if actual_delivery["repository"].lower() != record["repository"]["id"].lower():
                raise LifecycleError("Merged provider repository differs from the authorized flight")
            target_ref = record["delivery"].get("target") or "refs/heads/" + current_policy["default_branch"]
            if _target_branch(actual_delivery["target"]) != _target_branch(target_ref):
                raise LifecycleError("Merged target differs from the recorded flight target")
            remote_items = [row for row in cleanup["inventory"] if row["kind"] == "remote_branch"]
            remote_observation = None
            if accepted:
                endpoint = _push_endpoint(root, "origin", record["repository"]["id"])
                if endpoint != prepared["endpoint"]:
                    raise LifecycleError("Actual target endpoint changed after landing preparation")
                target_tip = _advertised(root, endpoint, "refs/heads/" + _target_branch(target_ref))
                remote_observation = {"available": True, "target_tip": target_tip}
            elif remote_items:
                endpoint = _push_endpoint(root, remote_items[0]["remote"], record["repository"]["id"])
                if endpoint != remote_items[0]["endpoint"]:
                    raise LifecycleError("Actual push endpoint changed after launch registration")
                target_tip = _advertised(root, endpoint, "refs/heads/" + _target_branch(target_ref))
                remote_observation = {"available": True, "target_tip": target_tip}
            integration = integration_status(root, actual_delivery["head"], target_ref, delivery=actual_delivery,
                                             remote_observation=remote_observation)
            report["integration"] = integration
            if not integration["verified"]:
                report["blockers"].extend(integration["blockers"])
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        actual_delivery = None
        report["blockers"].append(str(error))
    head = actual_delivery["head"] if actual_delivery else source_tip
    # A later source/ref advance protects that artifact. It cannot prevent
    # independent cleanup of a different ref still equal to verified merged H.
    worktrees = launch_detection._worktrees(root)
    worktree_by_path = {row["path"]: row for row in worktrees}
    planned_paths = {row["identity"] for row in cleanup["inventory"] if row["kind"] == "worktree"}
    output_protection_error = None
    if preservation is not None and any(item["kind"] == "external_output" for item in cleanup["inventory"]):
        try:
            report["output_preservation"] = _current_output_preservation(record, preservation)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            output_protection_error = str(error)
    for item in cleanup["inventory"]:
        row = {key: copy.deepcopy(item.get(key)) for key in ["id", "kind", "identity", "remote"]}
        row.update(state="eligible", expected_oid=head, observed_oid=None, blockers=[],
                   owner={"flight": flight, "client": record["client"]["name"]})
        previous_outcomes = [event for event in _events(record, item["id"])
                             if event.get("event") in ("outcome", "native_ack", "owner_manual")]
        last_operation = _effective_outcome(previous_outcomes)
        if last_operation:
            row["last_operation"] = copy.deepcopy(last_operation)
            if last_operation.get("event") == "owner_manual":
                row.update(method="owner_cli", native_archive_success=False,
                           native_archive_coverage="Not established by owner manual removal")
        if item["kind"] == "worktree":
            row.update({key: copy.deepcopy(item.get(key)) for key in ("management", "git_dir", "client", "branch")})
        saved_preservation = None
        saved_outputs = None
        output_root = None
        try:
            # Finish required recorded proof before any per-artifact observer or
            # retention route. Reuse the verified manual absence below instead
            # of introducing a second target lookup that could bypass it.
            manual = _manual_done(root, record, item, head)
            if manual is None and any(event.get("event") == "owner_manual" for event in previous_outcomes):
                raise _RequiredVerification("Recorded owner manual cleanup requires its exact current verification evidence")
            if owner_manual and preparing_owner is None and manual is None:
                raise _Preserve("owner_pending", "Await independently verified owner action and current absence", "pending")
            # The manual verifier includes fresh named endpoint identity. Keep
            # its result internal and reuse it instead of observing it again
            # through a later, retainable uncertainty path.
            manual_endpoints = manual.pop("_remote_endpoints", {}) if manual else {}
            if item["kind"] == "remote_branch":
                if manual:
                    if item["id"] not in manual_endpoints:
                        raise _RequiredVerification("Manual cleanup lacks its verified current remote binding")
                    row["endpoint"] = manual_endpoints[item["id"]]
                else:
                    row["endpoint"] = _required_remote_endpoint(root, record, item)
            if (item["kind"] == "worktree" and manual is None
                    and any(event.get("event") == "intent" for event in _events(record, item["id"]))):
                unknown = last_operation and last_operation.get("operation_state", last_operation.get("state")) == "unknown"
                saved_preservation = _required_verification(_saved_preservation, record, item,
                    operation_state="unknown" if unknown else "blocked")
                saved_outputs = _required_verification(_saved_output_inventory, record, item, saved_preservation,
                    operation_state="unknown" if unknown else "blocked")
            if item["kind"] == "native_operation":
                row.update(reservations=copy.deepcopy(item["reservations"]), existence="unknown",
                           observation_reference=item["observation_reference"], client=item["client"],
                           requested_name=item["requested_name"])
                raise _Preserve("native_" + item["outcome"],
                                "Native operation " + item["identity"] + " remains " + item["outcome"] +
                                "; no physical target or successful cleanup is inferred", item["outcome"])
            conflicts = _conflicting_reservations(state["records"], record, item)
            if conflicts:
                row["reservation_conflicts"] = conflicts
                raise _Preserve("native_unknown" if any(x.get("kind") == "native_operation" for x in conflicts) else "active",
                                "Retained ownership or an unresolved operation prohibits this conflicting mutation", "unknown")
            completed = any(event.get("state") in ("removed", "already_absent") and event.get("event") in ("outcome", "native_ack", "owner_manual")
                            for event in _events(record, item["id"]))
            for other in state["records"]:
                if other["flight"] == flight or other["lifecycle"]["state"] == "closed":
                    continue
                if item["kind"] == "worktree" and any(x["path"] == item["identity"] for x in [other["checkout"], *other["children"]]):
                    raise _Preserve("active", "Another unfinished flight owns this worktree")
                if item["kind"] not in ("local_branch", "remote_branch") or other["repository"]["id"] != record["repository"]["id"]:
                    continue
                if item["kind"] == "local_branch" and other["repository"]["git_common_dir"] != record["repository"]["git_common_dir"]:
                    continue
                if any(x.get("branch") == item["identity"][len("refs/heads/"):] for x in [other["checkout"], *other["children"]]):
                    raise _Preserve("active", "Branch is shared with another unfinished flight")
            if item["kind"] == "worktree":
                path = Path(item["identity"])
                admin = worktree_by_path.get(item["identity"])
                row["git_worktree_registered"] = False if manual else admin is not None
                row["path_exists"] = False if manual else _lexists(path)
                row["git_admin_exists"] = False if manual else _lexists(item["git_dir"])
                if not any(row[key] for key in ("path_exists", "git_admin_exists", "git_worktree_registered")):
                    row["existence"] = "absent"
                    if _has_native_route(record, item) and not _native_done(previous_outcomes) and not manual:
                        if saved_preservation is not None:
                            row["preservation"] = saved_preservation
                        row["next_action"] = "From stable control, reconcile the exact native result with ack-native."
                        # A prior refusal cannot explain a later disappearance.
                        raise _Preserve("native_unknown", "Missing native worktree needs observed native request/ack reconciliation", "unknown")
                    row["preservation"] = (manual["preservation"] if manual else saved_preservation
                                           if saved_preservation is not None else _required_verification(_saved_preservation, record, item))
                    if manual:
                        row.update(method="owner_cli", manual_reconciliation=manual, native_archive_coverage="Not established by owner manual removal")
                    row["state"] = "already_absent"
                else:
                    row["existence"] = "present" if row["path_exists"] else "unknown"
                    if not row["path_exists"]:
                        row["next_action"] = ("From stable control, ask the owning client to reconcile the exact stale Git "
                                              "registration. Resolve any native request before recording a separately "
                                              "authorized and independently verified owner removal.")
                        if saved_preservation is not None:
                            row["preservation"] = saved_preservation
                        raise _RequiredVerification("Worktree path is absent but its Git administration remains",
                                                    "unknown", reason_code="uncertain")
                    if completed:
                        raise _Preserve("reappeared", "Worktree reappeared after completed cleanup; a separate decision is required")
                    checkout_stat = path.lstat()
                    if not stat.S_ISDIR(checkout_stat.st_mode) or not admin:
                        raise _Preserve("uncertain", "Worktree path/administrative state is ambiguous")
                    if admin.get("locked") or admin.get("prunable"):
                        row["next_action"] = ("Ask the lock or checkout owner to verify the exact worktree is inactive "
                                              "and resolve its lock or registration before reapplying.")
                        raise _Preserve("locked", "Locked or prunable worktree must be preserved")
                    if item["classification"] != "disposable-temporary":
                        raise _Preserve("protected", "Preserved-existing checkout is never a disposable worktree")
                    git_dir = _out(path, "rev-parse", "--path-format=absolute", "--git-dir")
                    common = _out(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
                    if git_dir != item["git_dir"] or common != record["repository"]["git_common_dir"]:
                        raise _Preserve("uncertain", "Worktree administrative/repository identity changed")
                    if git_dir == common:
                        raise _Preserve("protected", "Repository main checkout must be preserved")
                    observed = launch_detection._state(path, common)
                    if not observed.get("available"):
                        raise LifecycleError(observed.get("reason", "Checkout unavailable"))
                    row["observed_oid"] = observed["commit"]
                    if observed["commit"] != head or observed["branch"] != item["branch"]:
                        raise _Preserve("unfinished_work", "Worktree branch/head advanced or changed after the merged head")
                    output_root = (path, checkout_stat)
                    if observed["branch"] in protected:
                        raise _Preserve("protected", "Protected/shared working branch must be preserved")
                    if any(entry["path"] != item["identity"] and entry.get("branch") == observed["branch"]
                           for entry in worktrees):
                        raise _Preserve("active", "Working branch is also checked out in another worktree")
                    if observed["dirty"] or observed["untracked"]:
                        raise _Preserve("unfinished_work", "Dirty/staged/untracked work must be preserved")
                    if item.get("retain"):
                        problem = _operation_problem(record, item, retention)
                        if problem:
                            raise problem
                        row["retained_private_paths"] = _required_verification(_ignored, path)
                        raise _Preserve("retain_for_maintenance", "Verified worktree and observed ignored paths retained in place")
                    try:
                        row["preservation"] = _preserved(record, item, _ignored(path), preservation)
                    except (OSError, ValueError, subprocess.SubprocessError) as error:
                        raise _Preserve("private_preservation", str(error)) from error
                    claim = client_state.get("native_management") if isinstance(client_state, dict) else None
                    native_observed = _native_management(record, item, claim) if item["management"] == "manual" else None
                    native_route = _has_native_route(record, item) or native_observed is not None
                    if (native_route and isinstance(client_state, dict)
                            and client_state.get("client") == item["client"]
                            and client_state.get("primary_checkout") == item["identity"]
                            and client_state.get("reference") and retention
                            and "deferred_primary" in _artifact_policy(retention, item["id"])["allowed_reasons"]):
                        row["handoff"] = verify_handoff(record, client_state.get("handoff"), head)
                        problem = _operation_problem(record, item, retention)
                        if problem:
                            raise problem
                        raise _Preserve("deferred_primary", "Owning primary checkout retained under explicit setup policy; separate maintenance context owns later physical cleanup")
                    if registry.directory.resolve().is_relative_to(path):
                        raise _Preserve("private_preservation", "Use a verified external Registry before worktree removal")
                    if root == path or path in root.parents or Path.cwd().resolve() == path or path in Path.cwd().resolve().parents:
                        raise _Preserve("active", "Safely leave the disposable execution checkout before cleanup")
                    if not isinstance(client_state, dict) or client_state.get("client") != item["client"]:
                        raise _Preserve("uncertain", "Actual matching client and safe-leave observation are required")
                    if client_state.get("protected") is True:
                        reference = client_state.get("reference")
                        detail = (reference.strip() if isinstance(reference, str) and reference.strip()
                                  else "protection reference is missing")
                        raise _Preserve("client_protection", "Native client protection prevents cleanup: " + detail)
                    if (item["management"] == "manual" and native_observed is None
                            and isinstance(claim, dict) and claim.get("managed") is True
                            and (claim.get("path") == item["identity"] or claim.get("git_dir") == item["git_dir"])):
                        raise _Preserve("uncertain", "Disputed native management requires verified current ownership of this worktree")
                    if native_route:
                        if item["management"] == "manual" and not native_observed:
                            raise _Preserve("uncertain", "Current matching native management observation is required")
                        if any(event.get("event") == "intent" and event.get("route") != "native"
                               for event in _events(record, item["id"])) and item["management"] == "manual":
                            raise _Preserve("uncertain", "Reconcile the existing Git removal intent before using a native route")
                        if client_state.get("available") is False and client_state.get("reference"):
                            raise _Preserve("native_unavailable", "Documented native cleanup capability is unavailable: " + str(client_state["reference"]))
                        if client_state.get("available") is not True:
                            raise _Preserve("uncertain", "Native cleanup availability is not established")
                    elif not item.get("git_managed"):
                        raise _Preserve("uncertain", "Manual worktree lacks explicit ordinary-Git cleanup authority")
                    else:
                        known_native = any(other["flight"] != flight and any(
                            entry["path"] == item["identity"] and entry["management"] == "native"
                            for entry in [other["checkout"], *other["children"]]) for other in state["records"])
                        if not _ordinary_git_authorized(record, item) or known_native:
                            raise _Preserve("uncertain", "Current scoped ordinary-Git provenance is unavailable or target is Codex-managed")
                        if any(event.get("event") == "intent" and not _git_cleanup_intent(record, item, event)
                               for event in _events(record, item["id"])):
                            row["next_action"] = "Reconcile the recorded worktree intent from stable control before retrying Git removal."
                            raise _RequiredVerification("The recorded worktree intent cannot be verified as ordinary Git removal")
                    if client_state.get("safely_left") is not True:
                        raise _Preserve("active", "Actual safe-leave observation is required")
                    row["removal_route"] = "native" if native_route else "git"
                    if native_observed:
                        row["native_management"] = native_observed
                    problem = _operation_problem(record, item, retention)
                    if problem:
                        if problem.code == "native_pending":
                            intent = next(event for event in reversed(_events(record, item["id"]))
                                          if event.get("event") == "intent")
                            if (saved_preservation != row["preservation"]
                                    or intent.get("native_management") != native_observed):
                                row["next_action"] = "Restore matching request evidence or reconcile its actual result with ack-native."
                                raise _RequiredVerification("Pending native request evidence changed; reconcile the original request")
                        raise problem
            elif item["kind"] == "runtime_process":
                runtime, path, owner = _runtime_scope(registry, record, item)
                result = runtime.reconcile(path, scope=owner)
                row["runtime"] = result
                if result["state"] == "absent":
                    row["state"] = "already_absent"
                elif result["state"] == "unresolved":
                    raise _RequiredVerification(result["reason"])
                elif item.get("retain"):
                    raise _Preserve("retain_for_maintenance", "Runtime explicitly retained under the recorded policy")
                else:
                    row["existence"] = "present"
            elif item["kind"] == "external_output":
                if output_protection_error:
                    raise _RequiredVerification("External output preservation could not be verified: " + output_protection_error)
                path = _external_scope(root, registry, state["records"], record, item,
                                       output_preservation=report.get("output_preservation", ()))
                row["existence"] = "present" if _lexists(path) else "absent"
                if completed and row["existence"] == "present":
                    raise _Preserve("reappeared", "External output reappeared after verified disposal; preserve the replacement")
                row["state"] = _external_state(path, item)
                if row["state"] == "eligible":
                    problem = _operation_problem(record, item, retention)
                    if problem:
                        raise problem
            else:
                name = item["identity"][len("refs/heads/"):]
                if name in protected or name == _target_branch(record["delivery"].get("target") or current_policy["default_branch"]):
                    raise _Preserve("protected", "Protected/default/shared integration branch must be preserved")
                if item["kind"] == "local_branch":
                    observed = None if manual else _local_ref(root, item["identity"])
                    row["observed_oid"] = observed
                    if completed and observed is not None:
                        raise _Preserve("reappeared", "Branch reappeared after completed cleanup; a separate decision is required")
                    users = [x["path"] for x in worktrees if x.get("branch") == name]
                    if observed is not None and not item.get("retain") and any(path not in planned_paths for path in users):
                        raise _Preserve("checked_out", "Branch is checked out in a preserved/other active worktree")
                    row["requires"] = users if observed is not None else []
                    if not item.get("retain") and retention is not None and row["requires"]:
                        raise _Preserve("checked_out", "Branch remains checked out; retain it until that worktree is safely removed")
                else:
                    endpoint = row["endpoint"]
                    observed = None if manual else _advertised(root, endpoint, item["identity"])
                row["observed_oid"] = observed
                if item["kind"] == "remote_branch" and actual_delivery:
                    merged_ref = actual_delivery.get("head_ref")
                    requires_ref = cleanup.get("registration", {}).get("require_remote_head_ref", False)
                    if (requires_ref or merged_ref is not None or item.get("retain")) and merged_ref != item["identity"]:
                        raise _RequiredVerification("Actual merged PR does not identify this remote topic ref")
                if observed is None:
                    if manual:
                        row.update(method="owner_cli", manual_reconciliation=manual,
                                   native_archive_success=False,
                                   native_archive_coverage="Not established by owner manual removal")
                    elif any(event.get("event") == "owner_manual" for event in previous_outcomes):
                        raise _RequiredVerification("Recorded owner manual cleanup requires its exact current verification evidence")
                    row["state"] = "already_absent"
                elif completed:
                    raise _Preserve("reappeared", "Branch reappeared after completed cleanup; a separate decision is required")
                elif item.get("retain"):
                    problem = _operation_problem(record, item, retention)
                    if problem:
                        raise problem
                    row["matches_merged_head"] = observed == head
                    raise _Preserve("retain_for_maintenance", "Observed branch retained under the recorded maintenance policy")
                elif observed != head:
                    raise _Preserve("unfinished_work", "Branch advanced or differs from the frozen merged head")
                else:
                    problem = _operation_problem(record, item, retention)
                    if problem:
                        raise problem
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            row["state"] = "retained"
            row["reason_code"] = error.code if isinstance(error, _Preserve) else "uncertain"
            row["operation_state"] = error.operation_state if isinstance(error, _Preserve) else "blocked"
            if isinstance(error, _RequiredVerification):
                row["verification_blocked"] = True
            row["blockers"].append(str(error))
            if item["kind"] == "worktree":
                guidance = {
                    "protected": "Keep this checkout and review its protection with the owner from stable control.",
                    "client_protection": "Ask the owning client to resolve its protection from a safely left checkout.",
                    "native_unavailable": "Use the owning client's supported removal when available, or reconcile a separately scoped owner action.",
                    "uncertain": "Verify exact management and removal capability with the owning client, or reconcile a separately scoped owner action.",
                    "native_pending": "Use the bound request with the owning client and acknowledge its actual result.",
                    "native_failed": "Review the refusal with the owning client and reconcile its actual result.",
                    "native_unknown": "Reconcile the actual native result with ack-native before any further removal attempt.",
                }
                if row["reason_code"] in guidance:
                    row.setdefault("next_action", guidance[row["reason_code"]])
        if item["kind"] == "worktree":
            # The pre-action receipt retains the original inventory even if a
            # partial operation changes the current ignored-file set.
            proof = saved_preservation or row.get("preservation") or {}
            if proof:
                files, retained = saved_outputs if saved_outputs is not None else (
                    proof.get("files", []), proof.get("retained_outputs", []))
                row["outputs"] = [
                    {"path": entry["path"], "sha256": entry["sha256"], "copy": entry["copy"],
                     "state": "absent" if row.get("path_exists") is False else
                              _output_state(*output_root, entry["path"]) if output_root else "unknown",
                     "reason": "Verified external preservation copy"}
                    for entry in files
                ]
                for name in retained:
                    active = any(other["flight"] != flight and other["lifecycle"]["state"] != "closed"
                                 and any(Path(name) == Path(entry["path"]) or Path(entry["path"]) in Path(name).parents
                                         for entry in [other["checkout"], *other["children"]])
                                 for other in state["records"])
                    row["outputs"].append({"path": name, "state": "outside_scope",
                                           "reason": "Within another active flight's checkout" if active
                                           else "Outside the authorized worktree"})
            if row.get("reason_code") == "private_preservation":
                row["output_retention_reason"] = "Ownership or preservation is unverified. Keep ignored outputs in place."
        if item["kind"] != "worktree" and row["state"] == "already_absent":
            row["existence"] = "absent"
        report["artifacts"].append(row)
    runtime_rows = runtime_inventory(root, registry, flight)["resources"]
    report["runtime_inventory"] = runtime_rows
    runtime_grants = {row["identity"] for row in cleanup["inventory"] if row["kind"] == "runtime_process"}
    if any(row["state"] != "absent" and row.get("artifact", {}).get("identity") not in runtime_grants
           for row in runtime_rows):
        report["blockers"].append("A current flight runtime is outside the frozen cleanup/retention inventory")
    pending_runtime = any(row["kind"] == "runtime_process" and row["state"] != "already_absent"
                          and row.get("reason_code") != "retain_for_maintenance" for row in report["artifacts"])
    if pending_runtime:
        for row in report["artifacts"]:
            if row["kind"] in ("worktree", "external_output") and row["state"] == "eligible":
                row.update(state="retained", reason_code="runtime_pending", operation_state="blocked")
                row["blockers"].append("Verify the scoped runtime disposition before removing its execution or private output")
    eligible_paths = {row["identity"] for row in report["artifacts"]
                      if row["kind"] == "worktree" and row["state"] == "eligible"}
    for row in report["artifacts"]:
        if row["kind"] == "local_branch" and row["state"] == "eligible" and row.get("requires") and (
                after_apply or set(row["requires"]) - eligible_paths):
            row.update(state="retained", reason_code="checked_out", operation_state="blocked")
            row["blockers"].append("Branch remains checked out; retain it until that worktree is safely removed")
    frozen = cleanup.get("frozen_binding")
    bound_delivery = actual_delivery
    if frozen and actual_delivery and "head_ref" not in (frozen.get("delivery") or {}):
        # The artifact check uses the fresh ref. Preserve the original shape
        # of the delivery bound into the frozen lease.
        bound_delivery = {key: value for key, value in actual_delivery.items() if key != "head_ref"}
    binding = {"flight": flight, "repository": record["repository"], "inventory": cleanup["inventory"],
               "grant_sha256": cleanup["grant_sha256"], "configuration": record["configuration"]["revision"],
               "source_head": head, "delivery": bound_delivery}
    if superseded:
        binding["superseded_sha256"] = _hash(superseded)
    if retention is not None and cleanup.get("registration", {}).get("retention_policy") is not None:
        binding["retention_policy_sha256"] = _hash(cleanup["registration"]["retention_policy"])
        report["retention_policy"] = copy.deepcopy(retention)
    report.update(binding=binding, plan_sha256=_hash(binding), delivery=actual_delivery)
    if frozen is not None and frozen != binding:
        report["blockers"].append("Interrupted cleanup cannot refresh its frozen identities or leases")
    persistent_deferred = record["configuration"]["values"].get("cleanup_policy", {}).get("deferred_disposition")
    amended_deferred = next((x["decision"] for x in reversed(cleanup.get("owner_amendments", []))
                             if x.get("decision", {}).get("kind") == "deferred-disposition"), None)
    if retention and (isinstance(persistent_deferred, dict) or amended_deferred
                      or any(row.get("retain") for row in cleanup["inventory"])):
        try:
            manual_handoff = next((amendment["decision"].get("handoff")
                for event in reversed(cleanup["operations"]) if event.get("event") == "owner_manual"
                for amendment in cleanup.get("owner_amendments", [])
                if amendment["id"] == event.get("amendment_id")
                and amendment["decision"].get("kind") == "manual-removal"
                and event.get("expected_oid") == head), None)
            report["accountable_handoff"] = verify_handoff(record,
                amended_deferred["handoff"] if amended_deferred else (client_state or {}).get("handoff", manual_handoff), head)
        except (OSError, ValueError, KeyError) as error:
            report["blockers"].append(str(error))
    if post_merge_retention and any(row.get("observed_oid") != head
                                    or row.get("reason_code") != "retain_for_maintenance"
                                    for row in report["artifacts"]):
        report["blockers"].append("Release must observe all approved retained artifacts at the verified merged head")
    report["global_blockers"] = list(report["blockers"])
    if retention:
        report["retention_policy"] = copy.deepcopy(retention)
    return _dispositions(report, retention)


def plan(control_checkout, registry, flight, *, delivery=None, policy=None, client_state=None, preservation=None):
    report = _build_plan(control_checkout, registry, flight, delivery=delivery, policy=policy,
                         client_state=client_state, preservation=preservation)
    # The normal lifecycle plan command is the review queue. Preferences choose
    # concrete proposals only; they never remove mandatory disposition rows,
    # create a grant, freeze an operation, or perform cleanup from Settings.
    report["next_actions"] = []
    registry, _, record = _read(registry, flight)
    preferences = record["configuration"]["values"].get("cleanup_policy", {})
    switches = {"local_branch": "local_branches", "remote_branch": "remote_branches", "worktree": "temporary_worktrees"}
    rows = report.get("artifacts", [])
    if not report.get("global_blockers", report.get("blockers", [])):
        for row in rows:
            if (row.get("state") != "eligible" or preferences.get(switches.get(row["kind"])) is not True
                    or any(not any(item["kind"] == "worktree" and item["identity"] == path and item["state"] == "eligible"
                                   and preferences.get("temporary_worktrees") is True for item in rows)
                           for path in row.get("requires", []))):
                continue
            report["next_actions"].append({"artifact": row["id"], "kind": row["kind"], "identity": row["identity"],
                "expected_oid": row.get("expected_oid"), "requires": row.get("requires", []),
                "review": "Review this exact verified proposal before the existing scoped apply; all mandatory disposition remains required",
                "command": [sys.executable, "-B", str(Path(__file__).resolve()), "apply", "--checkout", str(Path(control_checkout).resolve()),
                            "--registry", str(registry.directory if isinstance(registry, Registry) else Path(registry)), "--flight", flight, "--plan", "REVIEWED_PLAN.json", "--artifact", row["id"]]})
    return report


def _persist(registry, flight, binding, event=None, delivery=None, *, expected_revision=None):
    registry, state, record = _read(registry, flight)
    cleanup = record["cleanup"]
    if expected_revision is not None and state["revision"] != expected_revision:
        raise LifecycleError("Registry changed before cleanup dispatch; reapply the frozen scope")
    if _hash(binding) != _hash(cleanup.get("frozen_binding", binding)):
        raise LifecycleError("Cleanup scope/lease changed during interrupted operation")
    if (cleanup["grant_sha256"] != binding["grant_sha256"] or cleanup["inventory"] != binding["inventory"]
            or _hash(_disposition_grant(record, cleanup["reference"], cleanup["inventory"])) != binding["grant_sha256"]):
        raise LifecycleError("Cleanup grant/inventory changed during operation")
    cleanup.setdefault("frozen_binding", copy.deepcopy(binding))
    cleanup.setdefault("frozen_delivery", copy.deepcopy(delivery))
    if event is not None:
        cleanup["operations"].append(copy.deepcopy(event))
    # Accepted closure is historical. New evidence and authorized actions can
    # change the current disposition and reservations through the operation log.
    closure = cleanup.get("closure") or {}
    accepted = (record["lifecycle"]["state"] == "closed"
                and cleanup.get("state") in ("complete", "closed_with_retained_artifacts")
                and closure.get("disposition_complete") is True and closure.get("binding") == binding)
    if not accepted and (event is None or event["event"] != "native_ack_rejected"):
        cleanup["state"] = "pending"
    registry.save(record, expected_revision=state["revision"])
    return record


def apply(control_checkout, registry, flight, plan, *, artifact_id=None, native_cleanup=None,
          delivery=None, policy=None, client_state=None, preservation=None):
    fresh = _build_plan(control_checkout, registry, flight, delivery=delivery, policy=policy,
                        client_state=client_state, preservation=preservation)
    if fresh.get("owner_manual_only"):
        raise LifecycleError("Prepared cleanup may only proceed through the owner manual reconciliation route")
    if not fresh.get("binding") or fresh.get("global_blockers"):
        return fresh
    if fresh.get("plan_sha256") != plan.get("plan_sha256") or fresh["binding"] != plan.get("binding"):
        raise LifecycleError("Cleanup plan identities changed; no deletion is authorized")
    registry = _registry(registry)
    root = Path(control_checkout).resolve()
    selected = [row for row in fresh["artifacts"] if artifact_id is None or row["id"] == artifact_id]
    if not selected:
        raise LifecycleError("Artifact is outside the frozen authorized inventory")
    if fresh.get("output_preservation"):
        _, state, record = _read(registry, flight)
        saved = [receipt for event in record["cleanup"]["operations"]
                 if event.get("event") == "external_preservation" for receipt in event["receipts"]]
        new = [receipt for receipt in fresh["output_preservation"] if receipt not in saved]
        if new:
            _persist(registry, flight, fresh["binding"], {"event": "external_preservation", "receipts": new},
                     fresh["delivery"], expected_revision=fresh["registry_revision"])
    order = {"runtime_process": 0, "worktree": 1, "external_output": 2,
             "remote_branch": 3, "local_branch": 4, "native_operation": 5}
    pending_requests = []
    native_acknowledgements = []
    for selected_row in sorted(selected, key=lambda row: (order[row["kind"]],
            {"supervisor": 0, "monitor": 0, "forward": 1, "listener": 2}.get(row.get("runtime", {}).get("resource", {}).get("kind"), 0))):
        current = _build_plan(root, registry, flight, delivery=delivery, policy=policy,
                              client_state=client_state, preservation=preservation)
        if current.get("global_blockers") or current.get("plan_sha256") != fresh["plan_sha256"]:
            break
        row = next(x for x in current["artifacts"] if x["id"] == selected_row["id"])
        external_request = row.get("reason_code") == "native_pending"
        if row["state"] not in ("eligible", "already_absent") and not external_request:
            continue  # Blocked/retained rows cannot suppress independent eligible actions.
        if row["state"] == "already_absent" and row.get("last_operation", {}).get("state") in ("removed", "already_absent"):
            continue  # Fresh planning verified absence; preserve the original outcome and method.
        if row["kind"] == "local_branch" and row.get("requires"):
            continue  # A selected ref alone cannot remove its checkout dependency.
        operation_id = "cleanup-" + _hash({"plan": current["plan_sha256"], "artifact": row["id"]})[:24]
        event = {"event": "intent", "artifact_id": row["id"], "operation_id": operation_id,
                 "expected_oid": row["expected_oid"], "state": "started"}
        if row["kind"] == "worktree":
            event["preservation"] = copy.deepcopy(row.get("preservation"))
            event["route"] = row.get("removal_route")
            event["attempted"] = native_cleanup is not None or event["route"] == "git"
            if "native_management" in row:
                event["native_management"] = copy.deepcopy(row["native_management"])
        _, state, record = _read(registry, flight)
        if state["revision"] != current["registry_revision"]:
            raise LifecycleError("Registry changed before cleanup dispatch; reapply the frozen scope")
        item = next(x for x in record["cleanup"]["inventory"] if x["id"] == row["id"])
        if item.get("retain"):
            continue
        existing = next((x for x in reversed(_events(record, row["id"]))
                         if x.get("event") == "intent" and x.get("operation_id") == operation_id), None)
        git_retry = existing is not None and event.get("route") == "git"
        if git_retry and not _git_cleanup_intent(record, item, existing):
            continue
        refreshed_git_proof = git_retry and existing.get("preservation") != event["preservation"]
        if existing is None or refreshed_git_proof:
            _persist(registry, flight, current["binding"], event, current["delivery"],
                     expected_revision=current["registry_revision"])
        elif external_request and native_cleanup is not None:
            _persist(registry, flight, current["binding"], dict(event, event="dispatch", attempted=True), current["delivery"],
                     expected_revision=current["registry_revision"])
        if row["state"] == "already_absent" and row["kind"] != "runtime_process":
            _persist(registry, flight, current["binding"], dict(event, event="outcome", state="already_absent"), current["delivery"])
            continue
        if row["kind"] == "runtime_process":
            try:
                runtime, path, owner = _runtime_scope(registry, record, item)
                result = runtime.reconcile(path, scope=owner, stop=True, timeout=15)
                event["runtime"] = result
                event["state"] = {"stopped": "removed", "absent": "already_absent"}.get(result["state"], "unknown")
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
                event.update(state="unknown", error=str(error))
            _persist(registry, flight, current["binding"], dict(event, event="outcome"), current["delivery"])
            continue
        if row["kind"] == "external_output":
            try:
                path = _external_scope(root, registry, state["records"], record, item,
                                       output_preservation=current.get("output_preservation", ()))
                outcome = _external_state(path, item, remove=True)
                if _external_state(path, item) != "already_absent":
                    raise LifecycleError("External output absence verification failed")
                event.update(state=outcome)
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                event.update(state="unknown", error=str(error))
            _persist(registry, flight, current["binding"], dict(event, event="outcome"), current["delivery"])
            continue
        if row["kind"] == "worktree" and event["route"] == "native":
            request = {"operation_id": operation_id, "artifact_id": row["id"], "client": item["client"],
                       "path": row["identity"], "expected_oid": row["expected_oid"], "git_dir": item["git_dir"],
                       "plan_sha256": current["plan_sha256"], "preservation": (existing or event)["preservation"]}
            if "native_management" in (existing or event):
                request["native_management"] = (existing or event)["native_management"]
            if native_cleanup is None:
                pending_requests.append(request)
                continue
            try:
                result = native_cleanup(copy.deepcopy(request))
            except Exception as error:
                _persist(registry, flight, current["binding"],
                         dict(event, event="outcome", state="unknown", operation_state="unknown",
                              error=str(error)[:4000], error_sha256=_hash(str(error))), current["delivery"])
                continue
            acknowledged = acknowledge_native(root, registry, flight, plan, row["id"], result)
            native_acknowledgements.append(acknowledged)
            continue
        if row["kind"] == "worktree":
            # Only the launch-authorized ordinary-Git worker has this path.
            if not item.get("git_managed") or item["management"] != "manual":
                continue
            command = ("worktree", "remove", "--", row["identity"])
        elif row["kind"] == "local_branch":
            if any(x.get("branch") == row["identity"][len("refs/heads/"):]
                   for x in launch_detection._worktrees(root)):
                continue
            command = ("update-ref", "--no-deref", "-d", row["identity"], row["expected_oid"])
        else:
            command = ("push", "--force-with-lease=" + row["identity"] + ":" + row["expected_oid"],
                       row["endpoint"], ":" + row["identity"])
        try:
            result = _git(root, *command, required=False, timeout=30)
            exit_code, stderr = result.returncode, os.fsdecode(result.stderr)
        except LifecycleError as error:
            exit_code, stderr = None, str(error)
        try:
            if row["kind"] == "worktree":
                after = any(x["path"] == row["identity"] for x in launch_detection._worktrees(root))
                absent = not after and not _lexists(row["identity"]) and not _lexists(item["git_dir"])
            else:
                after = (_local_ref(root, row["identity"]) if row["kind"] == "local_branch" else
                         _advertised(root, row["endpoint"], row["identity"]))
                absent = after is None
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            after, absent = None, False
            stderr += "; readback unavailable: " + str(error)
        outcome = dict(event, event="outcome", state=("removed" if exit_code == 0 else "already_absent") if absent else
                       "failed" if exit_code is not None else "unknown", exit_code=exit_code, observed_oid=after,
                       stderr=stderr[-4000:], stderr_sha256=hashlib.sha256(stderr.encode()).hexdigest(),
                       output_truncated=len(stderr) > 4000)
        _persist(registry, flight, current["binding"], outcome, current["delivery"])
    result = _build_plan(root, registry, flight, delivery=delivery, policy=policy,
                         client_state=client_state, preservation=preservation, after_apply=True)
    if pending_requests and not result.get("global_blockers"):
        pending_ids = {row["id"] for row in result["artifacts"] if row.get("reason_code") == "native_pending"}
        pending_requests = [request for request in pending_requests if request["artifact_id"] in pending_ids]
        if pending_requests:
            result.update(status="native_action_required", request=pending_requests[0], requests=pending_requests)
    if native_acknowledgements:
        result["native_acknowledgements"] = native_acknowledgements
        if len(native_acknowledgements) == 1:
            result["artifact_id"] = native_acknowledgements[0]["artifact_id"]
    return result


def acknowledge_native(control_checkout, registry, flight, plan, artifact_id, result):
    registry, state, record = _read(registry, flight)
    root = _root(control_checkout, record)
    cleanup = record.get("cleanup", {})
    binding = cleanup.get("frozen_binding")
    if binding is None or _hash(binding) != plan.get("plan_sha256") or binding != plan.get("binding"):
        raise LifecycleError("Native acknowledgement lacks the existing frozen operation plan")
    item = next((row for row in cleanup["inventory"] if row["id"] == artifact_id and row["kind"] == "worktree"), None)
    if any(x.get("event") == "owner_manual" for x in _events(record, artifact_id)):
        raise LifecycleError("This artifact was reconciled by its owner; do not relabel it with a later native acknowledgement")
    if item is None:
        raise LifecycleError("Native acknowledgement is outside worktree cleanup scope")
    events = _events(record, artifact_id)
    intent = next((row for row in reversed(events) if row.get("event") == "intent"), None)
    if intent is None or not _has_native_route(record, item):
        raise LifecycleError("Native acknowledgement requires an existing native cleanup request")
    previously_removed = _native_done(events, intent["operation_id"]) is not None
    matched = (isinstance(result, dict) and result.get("client") == item["client"] and result.get("path") == item["identity"]
               and result.get("operation_id") == intent["operation_id"])
    reported_success = matched and result.get("success") is True
    blockers = []
    if not matched:
        blockers.append("Actual native result does not match the existing client, path and operation request")
    elif not reported_success:
        blockers.append("Native client did not report successful removal")
    verification_blockers = []
    if _hash(_disposition_grant(record, cleanup["reference"], cleanup["inventory"])) != cleanup["grant_sha256"]:
        verification_blockers.append("Cleanup authority changed during the native action")
    try:
        if _lexists(item["identity"]) or _lexists(item["git_dir"]) or any(
                row["path"] == item["identity"] for row in launch_detection._worktrees(root)):
            verification_blockers.append("Native success cannot substitute for actual worktree path/admin removal")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        verification_blockers.append("Native worktree readback unavailable: " + str(error))
    if not verification_blockers and (reported_success or previously_removed):
        try:
            _saved_preservation(record, item)
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
            verification_blockers.append(str(error))
    blockers.extend(verification_blockers)
    if blockers or not previously_removed:
        event = {"artifact_id": artifact_id, "result": copy.deepcopy(result), "blockers": blockers}
        previous = next((entry for entry in reversed(events)
                         if entry.get("event") in ("native_ack", "outcome")
                         and entry.get("operation_id") == intent["operation_id"]), None)
        if previously_removed or (not matched and (not _native_dispatched(events, intent) or previous is not None)):
            event.update(event="native_ack_rejected", request_operation_id=intent["operation_id"])
        else:
            actual_outcome = ("removed" if not blockers else "failed" if matched
                              and result.get("success") is False else "unknown")
            event.update(event="native_ack", operation_id=intent["operation_id"],
                         state="failed" if blockers else "removed", operation_state=actual_outcome)
        prior = next((entry for entry in reversed(events) if entry.get("event") == event["event"]), None)
        if prior != event:
            _persist(registry, flight, binding, event, cleanup.get("frozen_delivery"), expected_revision=state["revision"])
    removed = not verification_blockers and (previously_removed or reported_success)
    return {"schema": 1, "status": "blocked" if blockers else "acknowledged", "flight": flight,
            "ready": not blockers, "complete": False, "blockers": blockers, "artifact_id": artifact_id,
            "artifacts": [{"id": artifact_id, "kind": "worktree", "identity": item["identity"],
                           "state": "removed" if removed else "retained", "expected_oid": intent.get("expected_oid"),
                           "observed_oid": None, "blockers": blockers}]}


def _evidence_file(record, value):
    if not isinstance(value, dict):
        raise LifecycleError("Expected external evidence reference and SHA-256")
    roots = [Path(x["path"]) for x in [record["checkout"], *record["children"]]
             if x["kind"] == "disposable-temporary"]
    roots.extend(Path(x["identity"]) for x in record["cleanup"]["inventory"] if x["kind"] == "worktree")
    reference = _text(value.get("reference"), "external evidence reference")
    if not Path(reference).is_absolute():
        raise LifecycleError("External evidence reference must be an absolute path")
    path = _private_file(reference, roots)
    if _file_hash(path) != value.get("sha256"):
        raise LifecycleError("External evidence digest differs: " + str(path))
    return path


def _evidence_object(record, value):
    result = json.loads(_evidence_file(record, value).read_bytes())
    if not isinstance(result, dict):
        raise LifecycleError("External evidence must contain a JSON object")
    return result


def verify_handoff(record, proof, head):
    """Verify retained controller evidence without replaying accepted source work."""
    if not isinstance(proof, dict) or proof.get("flight") != record["flight"] or proof.get("source_head") != head:
        raise LifecycleError("Accountable handoff must bind this flight and accepted source head")
    kinds = ["helper_runtime", "card_history", "private_preservation"]
    synthetic = record.get("cleanup", {}).get("registration", {}).get("synthetic_manual")
    if synthetic:
        baseline = _evidence_object(record, proof.get("test_baseline"))
        if ("source_acceptance" in proof or baseline.get("purpose") != "synthetic-test-only"
                or baseline.get("source_head") != head):
            raise LifecycleError("Synthetic baseline history must bind the exact original source without implying delivery acceptance")
        kinds.append("test_baseline")
    else:
        accepted = _evidence_object(record, proof.get("source_acceptance"))
        if (accepted.get("accepted") is not True or accepted.get("source_head") != head
                or not accepted.get("reference") or not isinstance(accepted.get("evidence"), list) or not accepted["evidence"]):
            raise LifecycleError("Accepted source/check/review evidence is unavailable; do not replay it merely for disposition")
        for value in accepted["evidence"]:
            _evidence_file(record, value)
    for kind in kinds:
        receipt = _evidence_object(record, proof.get(kind))
        if (receipt.get("schema") != 1 or receipt.get("flight") != record["flight"]
                or receipt.get("kind") != kind or receipt.get("verified") is not True
                or not isinstance(receipt.get("files"), list) or not receipt["files"]):
            raise LifecycleError("Verified external " + kind + " receipt is required")
        for file in receipt["files"]:
            _evidence_file(record, file)
    return copy.deepcopy(proof)


def _amendment_scope(record, decision):
    cleanup = record["cleanup"]
    binding = cleanup.get("frozen_binding")
    if not binding or _hash(binding) != decision.get("original_binding_sha256"):
        raise LifecycleError("Owner amendment must name the exact existing frozen binding SHA-256")
    if (decision.get("schema") != 1 or decision.get("authority") != "owner"
            or decision.get("flight") != record["flight"] or decision.get("source_head") != binding["source_head"]
            or decision.get("kind") not in ("manual-removal", "deferred-disposition")):
        raise LifecycleError("Owner amendment has wrong authority, flight, source or method")
    _text(decision.get("reference"), "explicit owner amendment decision")
    if _hash(_disposition_grant(record, cleanup["reference"], cleanup["inventory"])) != cleanup["grant_sha256"]:
        raise LifecycleError("Original cleanup grant changed; amendment cannot rewrite authority")
    rows = decision.get("artifacts")
    if (not isinstance(rows, list) or not rows or any(not isinstance(x, dict) for x in rows)
            or len({x.get("id") for x in rows}) != len(rows)):
        raise LifecycleError("Owner amendment needs unique exact artifact identities")
    for row in rows:
        item = next((x for x in cleanup["inventory"] if x["id"] == row.get("id")), None)
        if (item is None or item["kind"] == "native_operation" and decision["kind"] != "deferred-disposition"
                or row.get("identity") != item["identity"]
                or row.get("expected_oid") != binding["source_head"]
                or row.get("git_dir") != item.get("git_dir") or row.get("endpoint") != item.get("endpoint")):
            raise LifecycleError("Owner amendment artifact identity, administrative identity, endpoint or original OID differs")
        if item["kind"] == "native_operation" and row.get("reservations") != item.get("reservations"):
            raise LifecycleError("Deferred unknown operation must preserve its exact known reservations")
    verify_handoff(record, decision.get("handoff"), binding["source_head"])
    return binding


def amend_owner(control_checkout, registry, flight, decision):
    """Append a narrow owner decision; do not mutate grants, leases or artifacts."""
    registry, state, record = _read(registry, flight)
    _root(control_checkout, record)
    if not isinstance(decision, dict):
        raise LifecycleError("amend-owner requires --decision with explicit owner scope")
    binding = _amendment_scope(record, decision)
    if decision["kind"] == "deferred-disposition":
        check = copy.deepcopy(record)
        check["grants"]["retention"] = decision.get("retention")
        _approved_retention(check)
    identifier = "owner-" + _hash(decision)[:24]
    amendments = record["cleanup"].setdefault("owner_amendments", [])
    saved = next((x for x in amendments if x["id"] == identifier), None)
    if any(x["decision"].get("reference") == decision["reference"] and x["decision"] != decision for x in amendments):
        raise LifecycleError("The same owner decision reference cannot replay a changed scope or payload")
    if saved:
        return {"schema": 1, "status": "amended", "flight": flight, "amendment": identifier, "idempotent": True}
    if _manual_grant(record):
        raise LifecycleError("Prepared owner cleanup must use the original exact amendment")
    amendments.append({"id": identifier, "decision": copy.deepcopy(decision), "original_binding_sha256": _hash(binding)})
    registry.save(record, expected_revision=state["revision"])
    return {"schema": 1, "status": "amended", "flight": flight, "amendment": identifier, "idempotent": False,
            "limits": ["Original grants, registration and frozen lease preserved; no cleanup executed"]}


def _verify_archived_source(root, archive, head, *, tracked_only=False):
    """Verify Git blob content and modes without extracting or trusting tar metadata."""
    tree = _git(root, "ls-tree", "-rz", head).stdout
    with tarfile.open(archive, "r:*") as tar:
        members = {}
        for member in tar:
            name = member.name.removeprefix("./")
            if name in members or len(members) >= MAX_FILES:
                raise LifecycleError("Tracked-source archive has duplicate or unbounded entries")
            members[name] = member
        verified = set()
        for raw in tree.split(b"\0"):
            if not raw:
                continue
            fields, name_raw = raw.split(b"\t", 1)
            mode, kind, oid = fields.decode().split()
            name = os.fsdecode(name_raw)
            member = members.get(name)
            if kind != "blob" or member is None:
                raise LifecycleError("Archived source tree is incomplete or unsupported: " + name)
            if mode == "120000":
                if not member.issym():
                    raise LifecycleError("Archived source link type differs: " + name)
                data = os.fsencode(member.linkname)
            else:
                if not member.isfile() or bool(member.mode & 0o111) != (mode == "100755"):
                    raise LifecycleError("Archived source type/executable mode differs: " + name)
                data = None
            algorithm = hashlib.sha1 if len(oid) == 40 else hashlib.sha256
            digest = algorithm(b"blob " + str(len(data) if data is not None else member.size).encode() + b"\0")
            if data is not None:
                digest.update(data)
            else:
                with tar.extractfile(member) as stream:
                    for chunk in iter(lambda: stream.read(65536), b""):
                        digest.update(chunk)
            if digest.hexdigest() != oid:
                raise LifecycleError("Archived bytes differ from accepted source: " + name)
            verified.add(name)
        if tracked_only and tar.pax_headers.get("comment") not in (None, head):
            raise LifecycleError("Tracked-source archive carries a different Git commit identity")
        if tracked_only and any(name not in verified and not member.isdir() for name, member in members.items()):
            raise LifecycleError("Tracked-source archive includes entries outside the accepted source tree")
    return verified


def _verify_recovery_manifest(record, archive, manifest, head, *, complete=False):
    """Match preserved files to the independent source-bound baseline."""
    if (manifest.get("flight") != record["flight"] or manifest.get("source_head") != head
            or not isinstance(manifest.get("files"), list) or not manifest["files"]):
        raise LifecycleError("Recovery archive needs a source-bound independent baseline manifest")
    expected = {x["path"]: x for x in manifest["files"]}
    if len(expected) != len(manifest["files"]) or len(expected) > MAX_FILES:
        raise LifecycleError("Recovery manifest has duplicate or unbounded identities")
    with tarfile.open(archive, "r:*") as tar:
        members = tar.getmembers()
        if len(members) > MAX_FILES:
            raise LifecycleError("Recovery archive exceeds bounded inspection")
        found = {}
        for member in members:
            name = member.name.removeprefix("./")
            if name in found:
                raise LifecycleError("Recovery archive has duplicate path identities")
            found[name] = member
        if complete and {name for name, member in found.items() if not member.isdir()} != expected.keys():
            raise LifecycleError("Original-worktree manifest must cover every archived file and link")
        for name, entry in expected.items():
            _relative(name)
            member = found.get(name)
            if member is None or member.mode != entry.get("mode"):
                raise LifecycleError("Recovery archive baseline path/mode differs: " + name)
            if entry.get("kind", "file") == "symlink":
                if not member.issym() or member.linkname != entry.get("target"):
                    raise LifecycleError("Recovery archive symlink differs: " + name)
            elif not member.isfile():
                raise LifecycleError("Recovery archive baseline type differs: " + name)
            else:
                digest = hashlib.sha256()
                with tar.extractfile(member) as stream:
                    for chunk in iter(lambda: stream.read(65536), b""):
                        digest.update(chunk)
                if digest.hexdigest() != entry.get("sha256"):
                    raise LifecycleError("Recovery archive baseline bytes differ: " + name)
    return expected


def _verify_manual_recovery(root, record, binding, recovery, *, complete=False):
    if not isinstance(recovery, dict):
        raise LifecycleError("Manual recovery requires bundle, archive and manifest references")
    bundle = _evidence_file(record, recovery.get("bundle"))
    _git(root, "bundle", "verify", str(bundle))
    heads = _out(root, "bundle", "list-heads", str(bundle))
    if not any(line.split()[0] == binding["source_head"] for line in heads.splitlines()):
        raise LifecycleError("Recovery bundle does not preserve the exact accepted source OID")
    source_refs = {item["identity"] for item in binding["inventory"] if item["kind"] in ("local_branch", "remote_branch")}
    source_refs |= {"refs/heads/" + item["branch"] for item in binding["inventory"]
                    if item["kind"] == "worktree" and item.get("branch")}
    if any(ref in source_refs and oid != binding["source_head"]
           for oid, ref in (line.split() for line in heads.splitlines())):
        raise LifecycleError("Recovery bundle advertises a changed scoped source ref; preserve its new work")
    archive = _evidence_file(record, recovery.get("archive"))
    manifest = _evidence_object(record, recovery.get("manifest"))
    expected = _verify_recovery_manifest(record, archive, manifest, binding["source_head"], complete=complete)
    # Check both the source tree and the independent private-file baseline.
    tracked = _verify_archived_source(root, archive, binding["source_head"])
    return expected, tracked


def _directory_identities(paths):
    identities = {}
    for path in paths:
        info = Path(path).lstat()
        if not stat.S_ISDIR(info.st_mode) or Path(path).resolve(strict=True) != Path(path):
            raise LifecycleError("Approved worktree or Git administrative directory changed")
        identities[path] = [info.st_dev, info.st_ino]
    return identities


def _verify_owner_preparation(worker, proof, recovery):
    root = Path(worker["identity"])
    roots = [root]
    if not proof.get("verified") or not isinstance(proof.get("files"), list):
        raise LifecycleError("Owner cleanup needs exact private preservation before intent")
    _verify_saved_copies(proof, proof["files"], roots)
    expected, tracked = recovery
    ignored = {row["path"]: row for row in proof["files"]}
    if expected.keys() != tracked | {".git"} | ignored.keys():
        raise LifecycleError("Owner recovery must cover exactly the tracked source, original Git pointer and approved ignored files")
    pointer = hashlib.sha256(("gitdir: " + worker["git_dir"] + "\n").encode()).hexdigest()
    if expected[".git"].get("sha256") != pointer or any(
            expected[name].get(key) != row[key] for name, row in ignored.items() for key in ("sha256", "mode")):
        raise LifecycleError("Owner recovery differs from the Git identity or approved private copies")


def prepare_owner_removal(checkout, registry, flight, decision, *, client_state, preservation, evidence, policy=None):
    """Freeze one exact post-merge owner action without granting native cleanup."""
    return _prepare_owner_removal(checkout, registry, flight, decision, client_state=client_state,
                                  preservation=preservation, evidence=evidence, policy=policy)


def prepare_synthetic(checkout, registry, flight, decision, *, client_state, preservation, evidence, policy=None):
    """Freeze one exact non-delivery synthetic baseline owner action."""
    return _prepare_owner_removal(checkout, registry, flight, decision, client_state=client_state,
                                  preservation=preservation, evidence=evidence, policy=policy, synthetic=True)


def _prepare_owner_removal(checkout, registry, flight, decision, *, client_state, preservation, evidence, policy,
                           synthetic=False):
    registry, state, record = _read(registry, flight)
    root = _landing_control(checkout, record)
    if synthetic and (record["lifecycle"]["state"] != "active" or record["issues"] or record["pull_requests"]):
        raise LifecycleError("Synthetic owner preparation requires the active original test-only registration")
    cleanup = record.get("cleanup", {})
    prior = cleanup.get("registration", {}).get("synthetic_manual" if synthetic else "post_merge_manual")
    landing = record.get("landing", {})
    delivery = landing.get("verified_delivery")
    prepared = landing.get("merged_preparation")
    worker = record["checkout"]
    guard = record.get("checkout_guard", {})
    launch = guard.get("git_launch", {})
    if (record["children"] or cleanup.get("protocol") != PROTOCOL or worker["kind"] != "disposable-temporary"
            or worker["management"] != "manual" or not worker["branch"] or launch.get("control_checkout") != str(root)
            or not synthetic and (record["lifecycle"]["state"] != "merged" or not delivery or not prepared
                                  or not any(row["reference"] == prepared["reference"] and row["choice"] == "Land"
                                             for row in landing["decisions"]))):
        raise LifecycleError("Owner preparation requires the original Git-managed worker and verified Land-only merge")
    if not prior and (cleanup["inventory"] or cleanup["operations"] or cleanup.get("registration")
                      or cleanup.get("frozen_binding") or cleanup.get("owner_amendments")
                      or record["grants"].get("cleanup") or record["grants"].get("retention") is not None):
        raise LifecycleError("Owner preparation requires a record with unregistered disposition")
    if (not isinstance(decision, dict) or set(decision) != {"schema", "authority", "reference", "scope"}
            or decision["schema"] != 1 or decision["authority"] != "owner" or not isinstance(decision["scope"], dict)):
        raise LifecycleError("Owner preparation needs the exact prior scoped approval")
    reference = _text(decision["reference"], "owner preparation decision")
    topic = _ref("refs/heads/" + worker["branch"])
    endpoint = _push_endpoint(root, "origin", record["repository"]["id"])
    admin = guard["anchors"][worker["path"]]["git_dir"]
    scope = decision["scope"]
    approved_files = scope.get("ignored_files")
    directories = _directory_identities((worker["path"], admin))
    expected_scope = {"flight": flight, "repository": record["repository"],
                      "worktree": dict(worker, git_dir=admin), "topic": topic, "endpoint": endpoint,
                      "directories": directories, "ignored_files": approved_files}
    if synthetic:
        original_pin = guard.get("base", {}).get("commit")
        if not original_pin:
            raise LifecycleError("Synthetic owner preparation requires the original verified launch pin")
        expected_scope.update(purpose="synthetic-test-only", source_base=original_pin,
                              target=_target_branch(record["delivery"].get("target")),
                              original_disposition=scope.get("original_disposition"), launch=scope.get("launch"))
    else:
        expected_scope["delivery"] = delivery
    if (scope != expected_scope or not synthetic and (endpoint != prepared["endpoint"] or delivery["head_ref"] != topic)
            or not isinstance(approved_files, list) or len(approved_files) > MAX_FILES
            or any(not isinstance(row, dict) or set(row) != {"path", "sha256", "mode"} for row in approved_files)):
        raise LifecycleError("Owner approval differs from the exact original artifacts or verified merge")
    names = [_relative(row["path"]) for row in approved_files]
    if len(set(names)) != len(names):
        raise LifecycleError("Approved private-file identities must be unique")
    if synthetic:
        import checkout_guard
        if record["lifecycle"]["state"] != "active":
            raise LifecycleError("Synthetic owner preparation requires the active original baseline")
        current_policy = (checkout_guard.resolve_policy(root, record["repository"]["id"], branch_names=[worker["branch"]])
                          if policy is None else _current_policy(root, record, policy))
        _synthetic_source(root, registry, record, scope, current_policy)
    else:
        provider = _landing_pr(root, record, prepared["pull_request"], prepared["target"])
        if _normalize_delivery(provider, prepared["source_base"]) != delivery:
            raise LifecycleError("Provider no longer confirms the exact accepted merge")
    if (not isinstance(client_state, dict) or client_state.get("safely_left") is not True
            or client_state.get("client") != record["client"]["name"]):
        raise LifecycleError("Actual safe-leave observation is required before owner intent")
    safe_path = _private_file(_text(client_state.get("reference"), "safe-leave observation"), [Path(worker["path"])])
    safe_bytes = safe_path.read_bytes()
    safe = json.loads(safe_bytes)
    if (not isinstance(safe, dict) or safe.get("worker") != worker["path"]
            or safe.get("worker_has_processes") is not False):
        raise LifecycleError("Safe-leave evidence must verify that the original worker has no remaining processes")
    if not isinstance(evidence, dict) or set(evidence) != {"handoff", "recovery"}:
        raise LifecycleError("Owner preparation needs the external handoff and recovery documents")
    observation = {"reference": str(safe_path), "sha256": hashlib.sha256(safe_bytes).hexdigest()}
    request_digest = _hash([decision, observation, preservation, evidence])
    if prior:
        if request_digest != prior["request_sha256"] or cleanup["operations"]:
            raise LifecycleError("Existing owner intent cannot be replaced or replayed after owner reconciliation")
    else:
        inventory = [{"kind": "worktree", "identity": worker["path"], "git_managed": True, "owned_ignored_prefixes": names},
                     {"kind": "local_branch", "identity": topic}]
        if not synthetic:
            inventory.append({"kind": "remote_branch", "identity": topic, "remote": "origin"})
        grant = {"schema": 1, "authority": "owner", "reference": reference, "inventory": inventory,
                 "scope": scope, "request_sha256": request_digest}
        record, _ = _register_cleanup(root, registry, state, record, inventory, reference,
                                      after_merge=not synthetic, manual_grant=grant, synthetic=synthetic)
        cleanup = record["cleanup"]
    head = guard["base"]["commit"] if synthetic else delivery["head"]
    registered, *refs = cleanup["inventory"]
    if (registered["kind"] != "worktree" or registered["git_dir"] != admin
            or any(row["initial_oid"] != head for row in refs) or not synthetic and refs[-1].get("endpoint") != endpoint):
        raise LifecycleError("Observe all approved artifacts at the exact " + ("original launch pin" if synthetic else "merged head") + " before owner intent")
    report = _build_plan(root, registry, flight, policy=policy, client_state=client_state, preservation=preservation,
                         preparing_owner=(state, record))
    if (report.get("blockers") or not report.get("binding") or
            any(row["state"] != "eligible" or row["observed_oid"] != head for row in report["artifacts"])):
        raise LifecycleError("Owner preparation cannot verify every approved artifact: " + "; ".join(report["blockers"]))
    proof = report["artifacts"][0]["preservation"]
    approved = sorted(approved_files, key=lambda row: row["path"])
    copies = [{key: row[key] for key in ("path", "sha256", "mode")} for row in proof["files"]]
    if sorted(copies, key=lambda row: row["path"]) != approved:
        raise LifecycleError("Verified private-file preservation differs from the exact owner approval")
    binding = report["binding"]
    recovery = _verify_manual_recovery(root, record, binding, evidence["recovery"], complete=True)
    _verify_owner_preparation(registered, proof, recovery)
    if _directory_identities(directories) != directories or _preserved(record, registered, _ignored(worker["path"]), preservation) != proof:
        raise LifecycleError("Worker or private preservation changed during owner preparation")
    amendment = {"schema": 1, "authority": "owner", "kind": "manual-removal", "flight": flight,
                 "reference": reference, "source_head": head, "original_binding_sha256": _hash(binding),
                 "artifacts": [dict(id=row["id"], identity=row["identity"], expected_oid=head,
                                    **{key: row[key] for key in ("git_dir", "endpoint") if key in row})
                               for row in cleanup["inventory"]], "handoff": evidence["handoff"]}
    identifier = "owner-" + _hash(amendment)[:24]
    if not prior:
        cleanup.update(state="pending", frozen_binding=copy.deepcopy(binding), frozen_delivery=copy.deepcopy(delivery))
    _amendment_scope(record, amendment)
    if not prior:
        intent = {"method": "owner_cli", "removal_attempted": False, "safe_leave": observation,
                  "preservation": proof, "recovery": evidence["recovery"]}
        cleanup["owner_amendments"] = [{"id": identifier, "decision": copy.deepcopy(amendment),
                                         "original_binding_sha256": _hash(binding), "owner_intent": copy.deepcopy(intent)}]
        registry.save(record, expected_revision=state["revision"])
    return {"schema": 1, "status": "owner_prepared", "flight": flight, "amendment": identifier,
            "artifacts": amendment["artifacts"], "removal_attempted": False, "idempotent": bool(prior)}


def _verify_manual(root, record, amendment, result):
    decision = amendment["decision"]
    binding = _amendment_scope(record, decision)
    if decision["kind"] != "manual-removal" or not isinstance(result, dict):
        raise LifecycleError("Manual reconciliation requires a manual-removal owner amendment and result")
    if (result.get("schema") != 1 or result.get("flight") != record["flight"]
            or result.get("amendment") != amendment["id"] or result.get("method") != "owner_cli"
            or result.get("native_archive_performed") is not False):
        raise LifecycleError("Manual result must name exact amendment and truthful owner_cli method")
    observation = _evidence_object(record, result.get("observation"))
    if (observation.get("flight") != record["flight"] or observation.get("source_head") != binding["source_head"]
            or observation.get("artifacts") != decision["artifacts"] or observation.get("removed_by_owner") is not True
            or observation.get("preservation_verified") is not True or not observation.get("owner_action_reference")):
        raise LifecycleError("Independent owner-action provenance and exact preservation observation are required; absence alone is insufficient")
    recovery = result.get("recovery", {})
    manual = _manual_grant(record)
    intent = amendment.get("owner_intent")
    if manual:
        if not intent or intent.get("recovery") != recovery:
            raise LifecycleError("Manual result must use the recorded pre-action owner intent and recovery evidence")
        _evidence_file(record, intent["safe_leave"])
    verified_recovery = _verify_manual_recovery(root, record, binding, recovery, complete=bool(manual))
    expected, _ = verified_recovery
    worktrees = launch_detection._worktrees(root)
    remote_endpoints = {}
    for scoped in decision["artifacts"]:
        item = next(x for x in record["cleanup"]["inventory"] if x["id"] == scoped["id"])
        events = _events(record, item["id"])
        # A known refusal is history, not successful archival. A genuinely unknown
        # dispatched operation still reserves its namespace until independently resolved.
        outcomes = [x for x in events if x.get("event") in ("outcome", "native_ack", "owner_manual")]
        intents = [x for x in events if x.get("event") == "intent"]
        pending = intents and not any(x.get("operation_id") == intents[-1]["operation_id"] for x in outcomes)
        if pending or outcomes and outcomes[-1].get("operation_state", outcomes[-1].get("state")) == "unknown":
            raise _RequiredVerification("Unknown native operation remains reserved; independently reconcile its exact result first", "unknown")
        if item["kind"] == "worktree":
            if (_lexists(item["identity"]) or _lexists(item["git_dir"])
                    or any(x["path"] == item["identity"] or x.get("git_dir") == item["git_dir"] for x in worktrees)):
                raise _RequiredVerification("Worktree path or Git administration still exists, moved or reappeared", reason_code="reappeared")
            if item.get("branch") and any(x.get("branch") == item["branch"] for x in worktrees):
                raise LifecycleError("Original branch is checked out at another path; moved identity is unresolved")
            if item.get("branch"):
                current_tip = _local_ref(root, "refs/heads/" + item["branch"])
                if current_tip is not None and current_tip != binding["source_head"]:
                    raise LifecycleError("Source ref changed after accepted delivery; preserve its new work")
            if manual:
                _verify_owner_preparation(item, intent["preservation"], verified_recovery)
            else:
                _saved_preservation(record, item, allow_retained=True)
            # The preserved worktree's Git pointer binds archived bytes to the
            # registered administrative identity, rather than a lookalike path.
            pointer = expected.get(".git")
            if not pointer or pointer.get("sha256") != hashlib.sha256(("gitdir: " + item["git_dir"] + "\n").encode()).hexdigest():
                raise LifecycleError("Archived Git pointer does not bind the original worktree administrative identity")
        elif item["kind"] == "local_branch":
            if _local_ref(root, item["identity"]) is not None:
                raise _RequiredVerification("Local ref exists or changed; manual removal is not established", reason_code="reappeared")
        else:
            endpoint = _required_remote_endpoint(root, record, item)
            remote_endpoints[item["id"]] = endpoint
            if _advertised(root, endpoint, item["identity"]) is not None:
                raise _RequiredVerification("Actual remote ref exists or changed; manual removal is not established", reason_code="reappeared")
    return {"preservation": {"verified": True, "method": "owner_manual", "recovery": copy.deepcopy(recovery)},
            "result": copy.deepcopy(result), "source_head": binding["source_head"],
            "_remote_endpoints": remote_endpoints}


def _manual_done(root, record, item, head):
    for event in reversed(_events(record, item["id"])):
        if event.get("event") == "owner_manual" and event.get("state") == "removed" and event.get("expected_oid") == head:
            amendment = next((x for x in record["cleanup"].get("owner_amendments", []) if x["id"] == event.get("amendment_id")), None)
            if amendment:
                return _required_verification(_verify_manual, root, record, amendment, event.get("result"))
            raise _RequiredVerification("Recorded owner manual cleanup lacks its original scoped amendment")
    return None


def reconcile_owner(control_checkout, registry, flight, amendment_id, result, *, delivery=None, policy=None):
    """Observe completed owner cleanup. This operation contains no deletion path."""
    registry, state, record = _read(registry, flight)
    root = _root(control_checkout, record)
    amendment = next((x for x in record.get("cleanup", {}).get("owner_amendments", []) if x["id"] == amendment_id), None)
    if amendment is None:
        raise LifecycleError("Unknown amendment; use amend-owner with exact frozen scope first")
    report = _build_plan(root, registry, flight, delivery=delivery, policy=policy,
                         client_state={"handoff": amendment["decision"].get("handoff")})
    if report.get("global_blockers") or report.get("binding") != record["cleanup"].get("frozen_binding"):
        raise LifecycleError("Current source/integration/authority verification blocks owner reconciliation: " + "; ".join(report.get("blockers", [])))
    verified = _verify_manual(root, record, amendment, result)
    changed = False
    for item in amendment["decision"]["artifacts"]:
        prior = next((x for x in _events(record, item["id"]) if x.get("event") == "owner_manual" and x.get("amendment_id") == amendment_id), None)
        event = {"event": "owner_manual", "artifact_id": item["id"], "amendment_id": amendment_id,
                 "operation_id": amendment_id + ":" + item["id"], "expected_oid": item["expected_oid"],
                 "state": "removed", "method": "owner_cli", "native_archive_success": False,
                 "result": copy.deepcopy(result), "verification": verified["preservation"]}
        if prior is not None and prior != event:
            raise LifecycleError("Replayed manual result differs from its preserved observation")
        if prior is None:
            record["cleanup"]["operations"].append(event); changed = True
    if changed:
        registry.save(record, expected_revision=state["revision"])
    return {"schema": 1, "status": "owner_reconciled", "flight": flight, "amendment": amendment_id,
            "idempotent": not changed, "method": "owner_cli", "native_archive_success": False,
            "limits": ["No deletion replayed; native refusal and original authority/history retained"]}


# Retrospective reconciliation only observes artifacts. Its sole write is an
# owner amendment in the existing Registry, separate from operation outcomes.
_RETRO_KIND = "retrospective-closeout"
_OBSERVATION_ERRORS = (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, tarfile.TarError)


def _retro_gap(report, item, code, fact, action, *, acknowledgeable=False, output=None, output_binding=None):
    prefix = item["id"] if item else "flight"
    gap = {"id": prefix + ":" + code, "artifact_id": item["id"] if item else None,
           "identity": item["identity"] if item else report["flight"], "fact": fact,
           "next_action": action, "acknowledgeable": acknowledgeable}
    if output is not None:
        gap["id"] += ":" + output
        gap["output"] = output
        gap["identity"] = str(Path(item["identity"]) / output)
    if output_binding is not None:
        gap["id"] += ":" + output_binding
        gap["output_binding"] = output_binding
    report["gaps"].append(gap)


def _runtime_terminal_outcome(item, outcome):
    if not outcome or item["kind"] != "runtime_process":
        return None
    result = outcome.get("runtime") or {}
    resource = result.get("resource")
    expected = {"stopped": "removed", "absent": "already_absent"}.get(result.get("state"))
    if (expected is None or expected != outcome.get("state") or not result.get("reason")
            or not isinstance(resource, dict) or _runtime_module().digest(resource) != item["runtime_sha256"]):
        return None
    return expected


def _retro_operations(record, item, head, normal):
    events = _events(record, item["id"])
    intent = next((entry for entry in reversed(events) if entry.get("event") == "intent"), None)
    if normal.get("method") == "owner_cli" and normal.get("manual_reconciliation"):
        return intent, normal.get("last_operation"), True
    if not intent:
        return None, None, False
    outcomes = [entry for entry in events[events.index(intent) + 1:]
                if entry.get("event") in ("outcome", "native_ack")
                and entry.get("operation_id") == intent.get("operation_id")]
    outcome = _effective_outcome(outcomes)
    removed = (bool(outcome) and outcome.get("state") == "removed" and intent.get("expected_oid") == head
               and (outcome.get("event") == "native_ack" or outcome.get("exit_code") == 0
                    or _runtime_terminal_outcome(item, outcome) == "removed")
               and outcome.get("expected_oid", head) == head)
    return intent, outcome, removed


def _retro_archive(root, record, head, evidence, report):
    pointer = evidence.get("tracked_source_archive")
    result = {"scope": "tracked_source", "state": "missing"}
    if pointer is not None:
        result["reference"] = copy.deepcopy(pointer)
        try:
            _verify_archived_source(root, _evidence_file(record, pointer), head, tracked_only=True)
            result.update(state="verified", source_head=head)
        except _OBSERVATION_ERRORS as error:
            result.update(state="missing" if isinstance(error, FileNotFoundError) else "insufficient")
            _retro_gap(report, None, "tracked_source_archive", str(error),
                       "Supply the verified tracked-source archive at its current absolute location, or omit the optional reference.")
    report["evidence"]["tracked_source_archive"] = result


def _retro_worktree_proof(root, record, item, head, evidence, *, unregistered=False):
    pointer = (evidence.get("original_worktree") if unregistered
               else evidence.get("worktree_preservation", {}).get(item["id"]))
    if pointer is None:
        raise FileNotFoundError("No independent pre-removal original-worktree snapshot was referenced")
    proof = _evidence_object(record, pointer)
    artifact_id = proof.get("artifact_id", item["id"] if unregistered else None)
    if (proof.get("schema") != 1 or proof.get("kind") != "original-worktree"
            or proof.get("flight") != record["flight"] or artifact_id != item["id"]
            or proof.get("source_head") != head or proof.get("path") != item["identity"]
            or proof.get("git_dir") != item["git_dir"] or proof.get("observed_before_removal") is not True):
        raise LifecycleError("Snapshot provenance does not identify the original worktree before removal")
    _text(proof.get("capture_reference"), "original pre-removal observation reference")
    archive = _evidence_file(record, proof.get("archive"))
    manifest = _evidence_object(record, proof.get("manifest"))
    expected = _verify_recovery_manifest(record, archive, manifest, head, complete=True)
    pointer_digest = hashlib.sha256(("gitdir: " + item["git_dir"] + "\n").encode()).hexdigest()
    git_pointer = expected.get(".git", {})
    if git_pointer.get("kind", "file") != "file" or git_pointer.get("sha256") != pointer_digest:
        raise LifecycleError("The captured .git pointer must be a regular file with verified bytes binding the original Git administrative entry")
    _verify_archived_source(root, archive, head)
    return {"state": "verified", "scope": "original_worktree", "reference": copy.deepcopy(pointer)}


def _retro_file(path, name):
    """Read an exact output through a no-follow directory walk."""
    parts = PurePosixPath(_relative(name)).parts
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        with ExitStack() as opened:
            directory = os.open(path, flags)
            opened.callback(os.close, directory)
            for component in parts[:-1]:
                directory = os.open(component, flags, dir_fd=directory)
                opened.callback(os.close, directory)
            entry = os.stat(parts[-1], dir_fd=directory, follow_symlinks=False)
            if not stat.S_ISREG(entry.st_mode):
                return {"state": "changed", "observed_mode": stat.S_IMODE(entry.st_mode),
                        "observed_type": stat.S_IFMT(entry.st_mode)}
            descriptor = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(descriptor, "rb") as stream:
                if not os.path.samestat(entry, os.fstat(stream.fileno())):
                    return {"state": "unknown"}
                digest = hashlib.sha256()
                for chunk in iter(lambda: stream.read(65536), b""):
                    digest.update(chunk)
                after = os.fstat(stream.fileno())
                if entry.st_size != after.st_size or entry.st_mtime_ns != after.st_mtime_ns:
                    return {"state": "unknown"}
            return {"state": "present", "observed_sha256": digest.hexdigest(), "observed_mode": stat.S_IMODE(entry.st_mode)}
    except FileNotFoundError:
        return {"state": "currently_absent"}
    except OSError as error:
        return {"state": "unknown", "observation_error": str(error)}


def _retro_saved_outputs(proof):
    """Require the original file scope before looking for its external copies."""
    if not isinstance(proof, dict) or proof.get("verified") is not True:
        raise LifecycleError("Required pre-action preservation was not verified")
    files, retained = proof.get("files"), proof.get("retained_outputs", [])
    if (not isinstance(files, list) or not isinstance(retained, list)
            or len(files) + len(retained) > MAX_FILES):
        raise LifecycleError("Recorded private output inventory is missing or malformed")
    names = set()
    for entry in files:
        if not isinstance(entry, dict):
            raise LifecycleError("Recorded private output entry is malformed")
        name = _relative(entry.get("path"))
        if (name in names or not isinstance(entry.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", entry["sha256"])
                or type(entry.get("mode")) is not int or not 0 <= entry["mode"] <= 0o7777
                or not Path(_text(entry.get("copy"), "recorded output copy")).is_absolute()):
            raise LifecycleError("Recorded private output identity, hash, mode or copy is malformed: " + name)
        names.add(name)
    if any(not Path(_text(path, "recorded retained output")).is_absolute() for path in retained):
        raise LifecycleError("Recorded retained output lacks its absolute location")
    return files, retained


def _retro_current_output(item, row, saved, removed, report):
    """Observe the path once, against its latest recorded binding only."""
    name = saved["path"]
    seen = _retro_file(item["identity"], name)
    if seen["state"] == "present" and (seen["observed_sha256"] != saved["sha256"] or seen["observed_mode"] != saved["mode"]):
        seen["state"] = "changed"
    if seen["state"] == "currently_absent":
        if removed:
            seen["state"] = "removed"
        elif row["state"] in ("changed", "unknown"):
            seen["state"] = "unknown"
    inconsistent = row["state"] in ("currently_absent", "removed") and seen["state"] == "present"
    if inconsistent or seen["state"] in ("changed", "unknown") and row["state"] not in ("changed", "unknown"):
        _retro_gap(report, item, "output_observation", f"The current identity of {name} is {seen['state']}",
                   "Preserve the output and resolve its exact path and identity before retrying.", output=name)
    return seen


def _retro_outputs(record, item, row, intent, outcome, evidence, report):
    """Account for each recorded output version and its independently verified copy."""
    known, latest, retained, invalid = {}, {}, {}, []
    roots = [Path(entry["identity"]) for entry in record["cleanup"]["inventory"] if entry["kind"] == "worktree"]
    for entry in _events(record, item["id"]):
        if entry.get("event") != "intent":
            continue
        proof = entry.get("preservation")
        try:
            files, outside = _retro_saved_outputs(proof)
        except _OBSERVATION_ERRORS as error:
            invalid.append(f"{entry.get('operation_id', 'unknown operation')}: {error}")
            continue
        intent_digest = _hash(entry)
        for saved in files:
            name = saved["path"]
            binding = "output-" + _hash({"intent_sha256": intent_digest, "path": name})[:24]
            known.setdefault(name, {})[binding] = (entry, saved)
            latest[name] = binding
        if outside:
            try:
                _verify_saved_copies(proof, [], roots)
            except _OBSERVATION_ERRORS as error:
                for name in outside:
                    retained.setdefault(name, []).append(error)
            else:
                for name in outside:
                    retained.setdefault(name, [])
    if invalid:
        _retro_gap(report, item, "required_pre_action_preservation", "; ".join(invalid),
                   "Recover the exact verified pre-action preservation receipt and output inventory for each listed operation.")
    replacements = evidence.get("output_copies", {}).get(item["id"], {})
    row["outputs"] = []
    for name in sorted(set(replacements) - known.keys()):
        _retro_gap(report, item, "unbound_output_copy", "No original proof binds this output's content or ownership",
                   "Supply a copy only for an exact output recorded in a verified pre-action preservation receipt.", output=name)
    for name, bindings in sorted(known.items()):
        copies = replacements.get(name, {})
        if not isinstance(copies, dict):
            if len(bindings) == 1:
                copies = {latest[name]: copies}
            else:
                _retro_gap(report, item, "ambiguous_output_copy", f"More than one recorded binding owns {name}",
                           "Map the output's exact reported binding IDs to their verified external copy paths.", output=name)
                copies = {}
        if set(copies) - bindings.keys():
            _retro_gap(report, item, "unbound_output_binding", f"A supplied copy is outside the recorded bindings for {name}",
                       "Use only the binding IDs reported for this exact artifact and output path.", output=name)
        for binding, (entry, saved) in bindings.items():
            copy_path = copies.get(binding, saved["copy"])
            seen = {"state": "historical"}
            if binding == latest[name]:
                removed = (row["state"] == "removed" and outcome and outcome.get("state") == "removed" and entry == intent)
                seen = _retro_current_output(item, row, saved, removed, report)
            operation = entry.get("operation_id")
            output = {"path": name, "binding_id": binding, "operation_id": operation, "copy": copy_path,
                      "original_copy": saved["copy"], "sha256": saved["sha256"], "mode": saved["mode"], **seen}
            try:
                if not Path(_text(copy_path, "private output copy")).is_absolute():
                    raise LifecycleError("Private output copy requires its absolute external path")
                _verify_saved_copies(entry["preservation"], [dict(saved, copy=copy_path)], roots)
                output["preservation"] = "verified"
            except _OBSERVATION_ERRORS as error:
                output["preservation"] = "missing" if isinstance(error, FileNotFoundError) else "insufficient"
                _retro_gap(report, item, "output_preservation",
                           f"The pre-action proof for {name} ({operation}, {binding}) cannot be verified: {error}",
                           "Restore its exact producer evidence and copied bytes/mode, or point output_copies to the verified external copy.",
                           output=name, output_binding=binding)
            row["outputs"].append(output)
    for name, failures in sorted(retained.items()):
        output = {"path": name, "state": "retained", "scope": "outside_cleanup", "preservation": "verified"}
        if failures:
            status = "missing" if all(isinstance(error, FileNotFoundError) for error in failures) else "insufficient"
            output.update(state="unknown", preservation=status)
            details = "; ".join(dict.fromkeys(str(error) for error in failures))
            _retro_gap(report, item, "retained_output_preservation",
                       f"The original retained output producer evidence for {name} cannot be verified: {details}",
                       "Restore the exact recorded producer receipt and verify its digest before retrying.", output=name)
        row["outputs"].append(output)


def _retro_worktree(item, row, worktrees):
    path, admin = item["identity"], item["git_dir"]
    registrations = worktrees or []
    row.update(path_exists=_lexists(path), git_admin_exists=_lexists(admin),
               registrations=[entry for entry in registrations if entry["path"] == path
                              or (item.get("branch") and entry.get("branch") == item["branch"])])
    row["git_admin_state"] = "absent"
    if row["git_admin_exists"]:
        # A recycled administrative name is occupied by its new registration.
        row["git_admin_state"] = "unknown"
        try:
            with ExitStack() as opened:
                directory = os.open(admin, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                opened.callback(os.close, directory)
                descriptor = os.open("gitdir", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
                with os.fdopen(descriptor, "rb") as stream:
                    target = os.fsdecode(stream.read(4097)).rstrip("\n") if stat.S_ISREG(os.fstat(stream.fileno()).st_mode) else ""
        except OSError as error:
            row["git_admin_error"] = str(error)
        else:
            if len(target) <= 4096 and target and "\0" not in target and "\n" not in target:
                actual = Path(admin) / target
                row["git_admin_checkout"] = str(actual.parent.resolve())
                row["git_admin_state"] = "present" if row["git_admin_checkout"] == path else "changed"
                row["registrations"].extend(entry for entry in registrations if entry["path"] == row["git_admin_checkout"]
                                            and entry not in row["registrations"])
    if row["path_exists"]:
        mode = os.lstat(path).st_mode
        row["observed_path_type"] = stat.S_IFMT(mode)
        registration = next((entry for entry in row["registrations"] if entry["path"] == path), None)
        if registration and stat.S_ISDIR(mode):
            row["observed_oid"] = registration.get("commit")
            row["observed_branch"] = registration.get("branch")
            row["observed_git_dir"] = _out(path, "rev-parse", "--path-format=absolute", "--git-dir")
        return ("present" if row.get("observed_git_dir") == admin and row.get("observed_oid") == row["expected_oid"]
                and row.get("observed_branch") == item.get("branch") and row["git_admin_state"] == "present"
                else "changed")
    if row["git_admin_state"] == "changed" or any(entry["path"] != path for entry in row["registrations"]):
        return "changed"
    if row["git_admin_exists"] or row["registrations"] or worktrees is None:
        return "unknown"
    return "currently_absent"


def _retro_artifact(root, record, records, item, normal, protected, worktrees, evidence, report):
    kind, identity = item["kind"], item["identity"]
    head = report.get("binding", {}).get("source_head")
    row = {key: copy.deepcopy(item.get(key)) for key in ("id", "kind", "identity", "remote", "git_dir", "endpoint")}
    row.update(expected_oid=head, observed_oid=None, method="owner_retrospective", native_archive_success=False,
               disposition="pending", operation_state="unknown", reservations=copy.deepcopy(normal.get("reservations", {})))
    intent, outcome, removed = _retro_operations(record, item, head, normal)
    history = _events(record, item["id"])
    if history:
        row["last_operation"] = copy.deepcopy(history[-1])
    if any(event.get("event") == "owner_manual" for event in history) and not normal.get("manual_reconciliation"):
        details = "; ".join(normal.get("blockers", []))
        fact = "Recorded owner-manual removal requires its original verification evidence"
        _retro_gap(report, item, "owner_manual_verification", fact + (": " + details if details else ""),
                   "Restore the exact original owner-manual recovery and preservation proof, then rerun the lifecycle preview.")
    if intent:
        row["last_intent"] = {key: intent.get(key) for key in ("operation_id", "expected_oid", "route")}
    try:
        if kind == "worktree":
            state = _retro_worktree(item, row, worktrees)
        elif kind == "native_operation":
            state = "unknown"
        elif kind == "runtime_process":
            observation = normal.get("runtime", {})
            resource = observation.get("resource")
            if isinstance(resource, dict) and _runtime_module().digest(resource) == item["runtime_sha256"]:
                row["runtime"] = copy.deepcopy(observation)
                terminal = _runtime_terminal_outcome(item, outcome)
                if terminal:
                    row["runtime_disposition_verified"] = terminal
                state = {"absent": "currently_absent", "running": "present"}.get(observation.get("state"), "unknown")
            else:
                state = "unknown"
        elif kind == "external_output":
            state = ("currently_absent" if normal.get("state") == "already_absent"
                     else "present" if normal.get("state") == "eligible"
                     else "changed" if normal.get("reason_code") in ("unfinished_work", "reappeared")
                     else "unknown")
        else:
            if kind == "local_branch":
                row["observed_oid"] = _local_ref(root, identity)
                row["checked_out_paths"] = [entry["path"] for entry in (worktrees or [])
                                            if entry.get("branch") == identity[len("refs/heads/"):]]
            else:
                endpoint = _required_remote_endpoint(root, record, item)
                row["observed_oid"] = _advertised(root, endpoint, identity)
            state = ("currently_absent" if row["observed_oid"] is None else
                     "present" if head is None or row["observed_oid"] == head else "changed")
        if state == "present" and (removed or any(
                previous.get("id") == item["id"] and previous.get("state") in ("currently_absent", "removed")
                for previous in report["previous_observations"])):
            state = "changed"
        if state == "currently_absent" and removed:
            state = "removed"
    except _OBSERVATION_ERRORS as error:
        state = "unknown"
        row["observation_error"] = str(error)
    row["state"] = state

    # Ordinary maintenance can report actual retention, but an availability
    # failure in this observer cannot be promoted by that policy.
    accepted_retention = normal.get("disposition") == "retained_accepted" and (
        state == "present" or kind == "native_operation")
    if accepted_retention:
        row.update(state="retained", retained_observation=state,
                   **{key: normal[key] for key in ("reason", "next_action", "responsible", "policy_reference", "operation_state")})
        row["disposition"] = "retained_accepted"
    conflicts = _conflicting_reservations(records, record, item)
    branch = item.get("branch") if kind == "worktree" else identity.removeprefix("refs/heads/")
    other_active = [other for other in records if other["flight"] != record["flight"]
                    and other["lifecycle"]["state"] != "closed"]
    for other in other_active:
        checkouts = [other["checkout"], *other["children"]]
        if kind == "worktree":
            if any(entry["path"] in (identity, row.get("git_admin_checkout")) for entry in checkouts):
                conflicts.append({"flight": other["flight"]})
        elif kind in ("local_branch", "remote_branch") and (other["repository"] == record["repository"]
                or kind == "remote_branch" and other["repository"]["id"].lower() == record["repository"]["id"].lower()):
            if any(entry.get("branch") == branch for entry in checkouts):
                conflicts.append({"flight": other["flight"]})
    if conflicts:
        row["reservation_conflicts"] = conflicts
        _retro_gap(report, item, "ownership_conflict", "Another active or unresolved artifact reservation conflicts with this identity",
                   "Keep the occupied identity and have its recorded owner reconcile it before retrying this flight.")
    associated = [record["checkout"], *record["children"]]
    if (kind == "worktree" and (item.get("classification") != "disposable-temporary" or item.get("git_dir") == record["repository"]["git_common_dir"])
            or kind != "native_operation" and branch in protected
            or kind in ("local_branch", "remote_branch") and not any(entry.get("branch") == branch for entry in associated)):
        _retro_gap(report, item, "protected_identity", "Identity is protected, not disposable, or lacks an exact owning-flight checkout association",
                   "Keep the identity; resolve ownership and protection through the existing flight association and lifecycle before retrying.")
    if kind == "remote_branch" and report.get("delivery") and report["delivery"].get("head_ref") != identity:
        _retro_gap(report, item, "remote_delivery_ref", "Verified delivery does not identify this exact remote topic ref",
                   "Verify the exact merged PR head ref and original endpoint before retrying.")
    if row.get("checked_out_paths") and state in ("currently_absent", "removed"):
        _retro_gap(report, item, "checked_out", "Git still claims this ref in a worktree registration",
                   "Have the owning checkout resolve its exact registration without deleting unrelated work.")
    if state in ("present", "changed", "unknown") and not accepted_retention:
        if kind == "worktree" and row.get("git_admin_state") == "changed":
            fact = "The original Git administrative locator is occupied by " + row["git_admin_checkout"]
            action = "Keep that worktree; retry after its owner disposes of the distinct registration through its authorized lifecycle."
        elif kind == "worktree" and row.get("git_admin_exists") and not row.get("path_exists"):
            fact = "The worktree path is absent but Git administration or its registration remains"
            action = "Ask the owning client to reconcile this exact Git worktree registration; then retry from stable control."
        elif kind == "remote_branch" and state == "unknown":
            fact = "Actual remote-ref disposition is unknown: " + row.get("observation_error", "no exact readback")
            action = "Restore read access to the registered push endpoint and observe the exact remote ref; then rerun the preview."
        elif state == "present":
            fact = "The original artifact is currently present"
            action = "Use lifecycle plan/apply with the existing separately authorized cleanup route, or obtain applicable retention approval."
        else:
            fact = "The artifact is " + state + (": " + row["observation_error"] if "observation_error" in row else "")
            action = "Preserve the observed artifact and verify its exact identity or resolve its original operation before retrying."
        _retro_gap(report, item, "current_disposition", fact, action)
    if state in ("currently_absent", "removed"):
        if not intent and not removed:
            _retro_gap(report, item, "missing_intent", "No recorded removal intent binds this artifact to a prior operation",
                       "Locate the original intent or acknowledge the historical gap; retain the artifact reservation.", acknowledgeable=True)
        if state == "currently_absent" and row.get("runtime_disposition_verified") != "already_absent":
            fact = ("There is no recorded outcome for the original cleanup intent" if intent and not outcome else
                    "Current absence does not establish when, how, or by whom this artifact was removed")
            _retro_gap(report, item, "unverified_removal", fact,
                       "Reconcile an independently verified prior outcome through the existing lifecycle, or acknowledge the uncertainty.", acknowledgeable=True)
        if kind == "worktree" and not normal.get("manual_reconciliation"):
            try:
                row["preservation"] = _retro_worktree_proof(root, record, item, head, evidence)
            except _OBSERVATION_ERRORS as error:
                row["preservation"] = {"state": "missing" if isinstance(error, FileNotFoundError) else "insufficient",
                                       "scope": "original_worktree"}
                _retro_gap(report, item, "worktree_preservation", str(error),
                           "Supply independent evidence of the original worktree, or acknowledge the missing historical scope where permitted. A tracked-source archive covers Git content only.",
                           acknowledgeable=True)
    if kind == "worktree":
        row["declared_output_scope"] = copy.deepcopy(item.get("owned_ignored_prefixes", []))
        paths = row["reservations"].setdefault("paths", [])
        row["reservations"]["paths"] = sorted(set([*paths, item["git_dir"]]))
        _retro_outputs(record, item, row, intent, outcome, evidence, report)
    return row


def _retrospective_report(root, registry, state, record, evidence, *, delivery=None, policy=None):
    if not isinstance(evidence, dict) or set(evidence) - {"handoff", "tracked_source_archive", "worktree_preservation",
                                                        "output_copies", "pre_removal", "original_worktree"}:
        raise LifecycleError("Retrospective evidence must be an object with supported scoped references")
    for key in ("worktree_preservation", "output_copies"):
        if not isinstance(evidence.get(key, {}), dict):
            raise LifecycleError(key + " must map worktree artifact IDs to external evidence")
    if any(not isinstance(copies, dict) for copies in evidence.get("output_copies", {}).values()):
        raise LifecycleError("output_copies entries must map recorded relative paths to private absolute copy paths")
    active_paths = [Path(entry["path"]) for owner in state["records"] if owner["repository"] == record["repository"]
                    and (owner["flight"] == record["flight"] or owner["lifecycle"]["state"] != "closed")
                    for entry in [owner["checkout"], *owner["children"]] if entry["kind"] == "disposable-temporary"]
    if any(root == path or path in root.parents or Path.cwd().resolve() == path or path in Path.cwd().resolve().parents
           for path in active_paths):
        raise LifecycleError("Use stable same-clone control outside flight-owned disposable worktrees")
    report = {"schema": 1, "status": "blocked", "flight": record["flight"], "ready": False, "complete": False,
              "cleanup_complete": False, "disposition_complete": False, "artifacts": [], "gaps": [], "evidence": {},
              "global_blockers": [], "retrospective": True, "registry_revision": state["revision"]}
    cleanup = record.get("cleanup", {})
    inventory = cleanup.get("inventory", [])
    if {"pre_removal", "original_worktree"} & evidence.keys():
        result = _unregistered_retrospective(root, state, record, evidence, report, policy)
        if registry.read()["revision"] != state["revision"]:
            raise LifecycleError("Registry changed during observation; refresh the retrospective preview")
        return result
    if cleanup.get("protocol") != PROTOCOL or not inventory or not cleanup.get("registration"):
        _retro_gap(report, None, "registered_scope", "Existing registered cleanup inventory is unavailable",
                   "Locate the original flight's exact scoped registration in the existing Registry and reconcile its authority before retrying.")
        report["blockers"] = [gap["fact"] + ". " + gap["next_action"] for gap in report["gaps"]]
        return report
    current_policy, normal = None, {}
    try:
        current_policy = _current_policy(root, record, policy)
        normal = _build_plan(root, registry, record["flight"], delivery=delivery, policy=current_policy,
                             client_state={"handoff": evidence.get("handoff")})
    except _OBSERVATION_ERRORS as error:
        report["global_blockers"].append(str(error))
        _retro_gap(report, None, "lifecycle_verification", "Current lifecycle authority or provider policy cannot be verified",
                   "Restore access to the exact repository and provider policy, then run lifecycle plan from stable control to diagnose the remaining blocker.")
    if normal and normal["registry_revision"] != state["revision"]:
        raise LifecycleError("Registry changed during observation; refresh the retrospective preview")
    report["global_blockers"].extend(normal.get("global_blockers", []) if normal.get("binding") else normal.get("blockers", []))
    if normal.get("binding"):
        report.update(binding=normal["binding"], plan_sha256=normal["plan_sha256"], delivery=normal.get("delivery"),
                      integration=normal.get("integration"))
    else:
        # A provider failure may still allow scoped local observations. A
        # historical binding supports readback only until the policy is verified.
        frozen = cleanup.get("frozen_binding") or {}
        if (frozen.get("flight") == record["flight"] and frozen.get("repository") == record["repository"]
                and frozen.get("inventory") == inventory and frozen.get("source_head")):
            report["binding"] = frozen
    artifact_ids = {entry["id"] for entry in inventory if entry["kind"] == "worktree"}
    for key in ("worktree_preservation", "output_copies"):
        if set(evidence.get(key, {})) - artifact_ids:
            raise LifecycleError(key + " identifies an artifact outside the exact registered worktree scope")
    report["previous_observations"] = [row for entry in record["cleanup"].get("owner_amendments", [])
            if entry.get("decision", {}).get("kind") == _RETRO_KIND for row in entry.get("observations", [])]
    head = report.get("binding", {}).get("source_head")
    try:
        if head is None:
            raise LifecycleError("The bound accepted source head is unavailable")
        report["accountable_handoff"] = verify_handoff(record, evidence.get("handoff"), head)
        report["evidence"]["handoff"] = {"state": "verified"}
    except _OBSERVATION_ERRORS as error:
        report["evidence"]["handoff"] = {"state": "unverified"}
        report["global_blockers"].append("Required accountable handoff is unverified: " + str(error))
        _retro_gap(report, None, "accountable_handoff", str(error),
                   "Locate the accepted source/check/review, helper/runtime, card-history and private preservation receipts; supply the existing accountable handoff references.")
    _retro_archive(root, record, head, evidence, report)
    try:
        worktrees = launch_detection._worktrees(root)
    except _OBSERVATION_ERRORS as error:
        worktrees = None
        report["global_blockers"].append("Git worktree readback unavailable: " + str(error))
    protected = set(record["configuration"]["values"].get("protected_branches", []))
    if current_policy:
        protected.update(current_policy["protected_branches"])
        protected.add(current_policy["default_branch"])
    if normal.get("delivery"):
        protected.add(_target_branch(normal["delivery"]["target"]))
    ordinary_rows = {row["id"]: row for row in normal.get("artifacts", [])}
    for item in inventory:
        row = _retro_artifact(root, record, state["records"], item, ordinary_rows.get(item["id"], {}),
                              protected, worktrees, evidence, report)
        report["artifacts"].append(row)
    del report["previous_observations"]
    report["acknowledgeable_gaps"] = sorted(gap["id"] for gap in report["gaps"] if gap["acknowledgeable"])
    report["blockers"] = [*report["global_blockers"], *(gap["identity"] + ": " + gap["fact"] + ". " + gap["next_action"]
                           for gap in report["gaps"] if not gap["acknowledgeable"])]
    if normal.get("binding"):
        report["decision_scope"] = {"flight": record["flight"], "repository": record["repository"], "source_head": head,
                "plan_sha256": report["plan_sha256"], "observed_disposition_sha256": _hash({
                    "artifacts": report["artifacts"], "gaps": report["gaps"], "global_blockers": report["global_blockers"],
                    "evidence": evidence})}
    report["status"] = "blocked" if report["blockers"] else "review_required"
    report["ready"] = not report["blockers"]
    return report


def _retrospective_decision(report, decision):
    if (not isinstance(decision, dict) or set(decision) != {"schema", "authority", "reference", "scope", "acknowledge"}
            or decision.get("schema") != 1 or decision.get("authority") != "owner"):
        raise LifecycleError("Supply one explicit owner decision using the retrospective preview's exact scope and gaps")
    _text(decision.get("reference"), "explicit retrospective owner decision reference")
    if decision["scope"] != report.get("decision_scope"):
        report["blockers"].append("Owner decision does not match current identities, evidence and observations; obtain a fresh retrospective preview and owner decision.")
    if not isinstance(decision["acknowledge"], list) or decision["acknowledge"] != report.get("acknowledgeable_gaps"):
        report["blockers"].append("Owner acknowledgment must list the exact acknowledgeable gaps from the current preview.")
    if report["blockers"]:
        report.update(status="blocked", ready=False)
        return
    for row in report["artifacts"]:
        gaps = [gap for gap in report["gaps"] if gap["artifact_id"] == row["id"]]
        if row["state"] == "removed" and not gaps:
            row.update(disposition="cleanup_complete", operation_state="removed")
        elif row["state"] == "currently_absent" and row.get("runtime_disposition_verified") == "already_absent" and not gaps:
            row.update(disposition="cleanup_complete", operation_state="already_absent")
        elif row["disposition"] != "retained_accepted":
            row.update(disposition="retained_accepted", reason="; ".join(gap["fact"] for gap in gaps),
                       next_action=" ".join(gap["next_action"] for gap in gaps), responsible="Flight owner",
                       policy_reference=decision["reference"])
    retained = [row for row in report["artifacts"] if row["disposition"] == "retained_accepted"]
    report.update(complete=True, disposition_complete=True, cleanup_complete=not retained,
                  status="closed_with_retained_artifacts" if retained else "complete", retained_artifacts=retained,
                  owner_reference=decision["reference"])


def retrospective(control_checkout, registry, flight, *, evidence=None, decision=None, delivery=None, policy=None):
    """Preview exact observed disposition, or append the matching owner decision."""
    registry, state, record = _read(registry, flight)
    if _manual_grant(record):
        raise LifecycleError("Prepared owner cleanup requires the original owner manual reconciliation")
    root = _root(control_checkout, record)
    amendments = record.get("cleanup", {}).get("owner_amendments", [])
    prior_unregistered = next((entry for entry in reversed(amendments)
                               if entry["decision"].get("kind") == _RETRO_KIND
                               and "pre_removal" in entry.get("evidence", {})), None)
    saved = None
    if isinstance(decision, dict):
        saved = next((entry for entry in amendments if entry["decision"].get("reference") == decision.get("reference")), None)
        if saved and (saved["decision"].get("kind") != _RETRO_KIND or saved["decision"].get("input") != decision):
            raise LifecycleError("The same owner decision reference cannot replay a changed scope or payload")
        if saved and prior_unregistered and saved != prior_unregistered:
            raise LifecycleError("This owner decision was superseded by the latest accepted reconciliation")
        if not saved and prior_unregistered and "pre_removal" not in (evidence or {}):
            raise LifecycleError("Renewal requires the original unregistered reconciliation evidence")
    proof = copy.deepcopy(evidence if evidence is not None else saved["evidence"] if saved else {})
    report = _retrospective_report(root, registry, state, record, proof,
                                   delivery=delivery or (saved or {}).get("delivery"), policy=policy)
    if decision is None or not report.get("decision_scope"):
        return report
    _retrospective_decision(report, decision)
    if not report["complete"]:
        return report
    if not saved:
        if record["lifecycle"]["state"] == "closed":
            raise LifecycleError("Closed flight cannot replace its accepted release with a new retrospective decision")
        if prior_unregistered:
            prior_scope = prior_unregistered["decision"]["input"]["scope"]
            if prior_scope["plan_sha256"] != report["decision_scope"]["plan_sha256"]:
                raise LifecycleError("Renewal must preserve the original reconciliation identities")
            if prior_scope == report["decision_scope"]:
                raise LifecycleError("Replay the existing owner decision for the unchanged reconciliation scope")
        identifier = "owner-" + _hash({"kind": _RETRO_KIND, "input": decision})[:24]
        amendment = {"id": identifier,
            "decision": {"kind": _RETRO_KIND, "reference": decision["reference"], "input": copy.deepcopy(decision)},
            "evidence": proof, "delivery": report["delivery"], "observations": copy.deepcopy(report["artifacts"]),
            "gaps": copy.deepcopy(report["gaps"]), "native_archive_success": False}
        if prior_unregistered:
            amendment["supersedes"] = prior_unregistered["id"]
        record["cleanup"].setdefault("owner_amendments", []).append(amendment)
        registry.save(record, expected_revision=state["revision"])
    else:
        identifier = saved["id"]
    return dict(report, amendment=identifier, idempotent=saved is not None)


def closure_status(control_checkout, registry, flight, *, delivery=None, policy=None, client_state=None, preservation=None):
    _, _, record = _read(registry, flight)
    if not isinstance(record.get("cleanup"), dict) or record["cleanup"].get("protocol") != PROTOCOL:
        return {"schema": 1, "status": "legacy", "flight": flight, "ready": True, "complete": True,
                "blockers": [], "coverage": "Preexisting markerless record; no historical cleanup authority invented"}
    cleanup = record["cleanup"]
    accepted = None if _manual_grant(record) else next(
        (entry for entry in reversed(cleanup.get("owner_amendments", []))
         if entry.get("decision", {}).get("kind") == _RETRO_KIND), None)
    if accepted:
        return retrospective(control_checkout, registry, flight, decision=accepted["decision"]["input"],
                             delivery=delivery, policy=policy)
    result = _build_plan(control_checkout, registry, flight, delivery=delivery, policy=policy,
                         client_state=client_state, preservation=preservation)
    if not result["complete"] and result["ready"]:
        result.update(status="blocked", ready=False)
        result["blockers"].append("Required disposable cleanup/disposition remains pending inside PR & Merge")
    return result


def _post_merge_scope(root, record, policy):
    """Bind either recovery route to the same original landing and ownership."""
    landing = record.get("landing", {})
    prepared = landing.get("merged_preparation")
    delivery = landing.get("verified_delivery")
    worker = record["checkout"]
    anchor = record.get("checkout_guard", {}).get("anchors", {}).get(worker["path"], {})
    if (record["lifecycle"]["state"] not in ("merged", "closed") or not prepared or not delivery
            or not any(row.get("choice") == "Land" and row.get("reference") == prepared["reference"]
                       for row in landing.get("decisions", []))
            or record["children"] or worker["kind"] != "disposable-temporary" or worker["management"] != "manual"
            or not worker["branch"] or not anchor.get("git_dir")
            or any(anchor.get(key) != worker[key] for key in ("branch", "kind", "management", "commit"))):
        raise LifecycleError("Post-merge recovery requires one original manual worker and a verified Land-only merge")
    if Path.cwd().resolve().is_relative_to(Path(worker["path"])):
        raise LifecycleError("Use stable same-clone control outside the disposable worker")
    git_dir = anchor["git_dir"]
    if Path(git_dir).parent != Path(record["repository"]["git_common_dir"]) / "worktrees":
        raise LifecycleError("Original worker administrative entry is outside this clone's linked worktrees")
    topic = _ref("refs/heads/" + worker["branch"])
    provider = _landing_pr(root, record, prepared["pull_request"], prepared["target"])
    actual = _normalize_delivery(provider, prepared["source_base"])
    endpoint = _push_endpoint(root, "origin", record["repository"]["id"])
    if (actual != delivery or actual.get("head_ref") != topic or actual["head"] != prepared["head"]
            or endpoint != prepared["endpoint"]):
        raise LifecycleError("The original merged source, PR topic or actual target endpoint changed")
    tip = _advertised(root, endpoint, "refs/heads/" + prepared["target"], pin_endpoint=True)
    proof = integration_status(root, actual["head"], prepared["target"], delivery=actual,
                               remote_observation={"available": True, "target_tip": tip})
    if not proof["verified"]:
        raise LifecycleError("Post-merge source integration is unverified: " + "; ".join(proof["blockers"]))
    current_policy = _current_policy(root, record, policy)
    protected = (set(current_policy["protected_branches"]) | {current_policy["default_branch"], prepared["target"]}
                 | set(record["configuration"]["values"].get("protected_branches", [])))
    if worker["branch"] in protected:
        raise LifecycleError("The original topic is now protected")
    scope = {"flight": record["flight"], "repository": record["repository"], "delivery": actual,
             "worktree": dict(worker, git_dir=git_dir), "topic": topic, "endpoint": endpoint}
    return scope, proof

def _unregistered_disposition(record):
    cleanup = record.get("cleanup", {})
    return (cleanup.get("protocol") == PROTOCOL and not record["grants"].get("cleanup")
            and record["grants"].get("retention") is None
            and not any(cleanup.get(key) for key in ("inventory", "registration", "operations", "reference")))

def _post_merge_items(scope):
    worker = scope["worktree"]
    return [dict(_artifact({"kind": "worktree", "identity": worker["path"]}),
                 git_dir=worker["git_dir"], branch=worker["branch"]),
            _artifact({"kind": "local_branch", "identity": scope["topic"]}),
            dict(_artifact({"kind": "remote_branch", "identity": scope["topic"], "remote": "origin"}),
                 endpoint=scope["endpoint"])]

_REMOTE_DELETION_QUERY = """query FlightCheckRemoteDeletion($owner:String!, $repo:String!, $number:Int!) {
  repository(owner:$owner,name:$repo) { nameWithOwner pullRequest(number:$number) {
    mergedAt headRefOid mergeCommit { oid }
    timelineItems(first:100,itemTypes:[HEAD_REF_DELETED_EVENT,HEAD_REF_RESTORED_EVENT]) {
      pageInfo { hasNextPage }
      nodes {
        __typename
        ... on HeadRefDeletedEvent { createdAt actor { login } headRefName }
        ... on HeadRefRestoredEvent { createdAt }
      }
    }
  } }
}"""

def _remote_deletion_observation(scope):
    """A PR timeline event can establish only provider actor, time and branch."""
    from checkout_guard import _provider_json

    repo = scope["repository"]["id"]
    owner, name = repo.split("/")
    delivery = scope["delivery"]
    response = _provider_json(["graphql", "--method", "POST", "-f", "query=" + _REMOTE_DELETION_QUERY,
                               "-f", "owner=" + owner, "-f", "repo=" + name,
                               "-F", "number=" + str(delivery["pull_request"])], time.monotonic() + 30)
    repository = response.get("data", {}).get("repository") or {}
    pull = repository.get("pullRequest") or {}
    timeline = pull.get("timelineItems") or {}
    if (response.get("errors") or repository.get("nameWithOwner", "").lower() != repo.lower()
            or pull.get("headRefOid") != delivery["head"] or (pull.get("mergeCommit") or {}).get("oid") != delivery["merge_commit"]
            or timeline.get("pageInfo", {}).get("hasNextPage") is not False or not isinstance(timeline.get("nodes"), list)):
        raise LifecycleError("GitHub remote deletion history is unavailable or does not match this merge")
    merged_at = datetime.fromisoformat(_text(pull.get("mergedAt"), "GitHub merge time").replace("Z", "+00:00"))
    event = None
    for node in timeline["nodes"]:
        observed_at = datetime.fromisoformat(_text(node.get("createdAt"), "GitHub event time").replace("Z", "+00:00"))
        if observed_at <= merged_at:
            continue
        if node.get("__typename") == "HeadRefRestoredEvent":
            event = None
        elif node.get("__typename") == "HeadRefDeletedEvent" and node.get("headRefName") == scope["worktree"]["branch"]:
            event = {"provider": "github", "pull_request": delivery["pull_request"], "ref": scope["topic"],
                     "created_at": node["createdAt"], "actor": (node.get("actor") or {}).get("login")}
    return event

# The original issue-177 event predates the bounded capture recipe. Pin its
# complete native event so no other compound shell program can use this route.
_LEGACY_READBACK_EVENT = "cd6f46e9455d0364cd936ff9bbaa35f908cc6385ef53be9a7fbd648bf4bff93d"
_CLEAN_READBACK_SHELL = ["/usr/bin/env", "-i", "PATH=/usr/bin:/bin", "/bin/bash", "--noprofile", "--norc", "-c"]


def _verify_original_readback_execution(record, execution, branch, oid, stdout):
    """Check the retained command event and every redirected ref row."""
    error = "Retained native execution does not establish the command and exact stdout attachment"
    if not execution.get("source"):
        raise LifecycleError(error)
    original = _evidence_file(record, execution["source"]).read_bytes()
    source_digest = hashlib.sha256(original).hexdigest()
    if source_digest != execution["source"]["sha256"]:
        raise LifecycleError(error)
    event = json.loads(original)
    if not isinstance(event, dict):
        raise LifecycleError(error)
    payload = event.get("payload")
    if event.get("type") != "event_msg" or not isinstance(payload, dict) or payload.get("type") != "item_completed":
        raise LifecycleError(error)
    item = payload.get("item")
    cwd = execution["cwd"]
    if (not isinstance(item, dict) or item.get("type") != "CommandExecution"
            or item.get("status") != "completed" or item.get("exit_code") != 0
            or item.get("cwd") != Path(cwd).as_uri()):
        raise LifecycleError(error)
    invocation = item.get("command")
    if not isinstance(invocation, list) or not invocation or not isinstance(invocation[-1], str):
        raise LifecycleError(error)
    legacy_event = source_digest == _LEGACY_READBACK_EVENT
    expected_prefix = ["/opt/homebrew/bin/bash", "-lc"] if legacy_event else _CLEAN_READBACK_SHELL
    if invocation[:-1] != expected_prefix:
        raise LifecycleError("Native shell readback lacks a clean startup boundary for the exact stdout attachment")
    script = invocation[-1]
    lines = script.splitlines()
    output_assignment = [line for line in lines if line.startswith("out=")]
    template = (re.fullmatch(r"out=\$\(mktemp -d (/[A-Za-z0-9_./-]+\.)(X{6,})\)", output_assignment[0])
                if len(output_assignment) == 1 else None)
    redirect = shlex.join(execution["argv"][:-1]) + ' "$ref" > "$out/live-refs.tsv"'
    required = ['printf \'Evidence: %s\\n\' "$out"', "root=" + shlex.quote(cwd),
                "ref=" + shlex.quote(branch), 'cd "$root"', redirect]
    if template is None:
        raise LifecycleError(error)
    argv = execution["argv"]
    target = argv[4] if len(argv) == 6 else None
    if not legacy_event:
        # Match the entire sequence, including which file produces the summary.
        # A line inside a partial program is not proof the readback executed.
        expected_lines = ["set -eu", output_assignment[0], *required,
                          'oid=$(awk -v ref="$ref" \'$2 == ref { print $1 }\' "$out/live-refs.tsv")']
        if target is None:
            expected_lines.append('printf \'{"remote":"%s"}\\n\' "$oid"')
        else:
            expected_lines.extend([
                "main=$(awk -v ref=" + shlex.quote(target) + " '$2 == ref { print $1 }' \"$out/live-refs.tsv\")",
                'printf \'{"remote":"%s","main":"%s"}\\n\' "$oid" "$main"',
            ])
        expected_script = "\n".join(expected_lines)
        if argv[0] != "/usr/bin/git" or script.removesuffix("\n") != expected_script:
            raise LifecycleError("Native shell readback lacks execution provenance for the exact stdout attachment")
    elif any(lines.count(line) != 1 for line in required):
        raise LifecycleError(error)
    output = item.get("aggregated_output")
    if not isinstance(output, str):
        raise LifecycleError(error)
    first, _, remainder = output.partition("\n")
    directory = first.removeprefix("Evidence: ")
    if (directory == first or not re.fullmatch(re.escape(template[1]) + r"[A-Za-z0-9]{" + str(len(template[2])) + "}", directory)
            or execution["stdout"]["reference"] != str(Path(directory) / "live-refs.tsv")):
        raise LifecycleError(error)
    observation, consumed = json.JSONDecoder().raw_decode(remainder)
    if (not isinstance(observation, dict) or observation.get("remote") != oid
            or (not legacy_event and remainder[consumed:] != "\n")):
        raise LifecycleError(error)
    rows = {branch: oid}
    if target is not None:
        rows[target] = _oid(observation.get("main"), "captured delivery target OID")
    expected = b"".join(os.fsencode(rows[ref] + "\t" + ref + "\n") for ref in sorted(rows, key=os.fsencode))
    if stdout != expected:
        raise LifecycleError("Original native execution does not reproduce every stdout ref and OID")


def _historical_remote_readback(record, scope, pointer):
    capture = _evidence_object(record, pointer)
    expected = {"schema": 1, "repository": scope["repository"], "endpoint": scope["endpoint"],
                "ref": scope["topic"], "oid": scope["delivery"]["head"], "exit_code": 0}
    if any(capture.get(key) != value for key, value in expected.items()):
        raise LifecycleError("Original remote ref readback differs from the exact endpoint, ref or OID")
    command = capture.get("argv")
    cwd = _text(capture.get("cwd"), "remote readback working directory")
    reference = _text(capture.get("capture_reference"), "original readback capture reference")
    branch = scope["topic"]
    if (not Path(cwd).is_absolute() or not isinstance(command, list) or len(command) < 5
            or command[0] not in ("git", "/usr/bin/git") or command[1:3] != ["ls-remote", "--refs"]
            or command[4:] not in ([branch], ["refs/heads/" + scope["delivery"]["target"], branch])):
        raise LifecycleError("Original remote ref readback must identify the successful Git command and exact topic")
    supplied = command[3]
    if supplied not in ("origin", scope["endpoint"]):
        raise LifecycleError("Original Git readback names a different remote endpoint")
    # The landing preparation binds the recorded endpoint. Neither a remote
    # name nor a literal URL establishes Git's historical transport resolution.
    binding = _evidence_object(record, capture.get("origin_binding"))
    if (binding.get("repository") != scope["repository"] or binding.get("delivery") != scope["delivery"]
            or binding.get("preparation") != record["landing"]["merged_preparation"]
            or Path(cwd) != Path(scope["repository"]["git_common_dir"]).parent):
        raise LifecycleError("Historical remote readback lacks its original same-clone endpoint binding")
    method = "recorded_origin" if supplied == "origin" else "explicit_url_unresolved"
    if not capture.get("command_log"):
        raise LifecycleError("Remote readback requires an original capture binding execution and output")
    execution = _evidence_object(record, capture["command_log"])
    expected_execution = {"schema": 1, "kind": "git-ls-remote-capture", "argv": command, "cwd": cwd,
                          "exit_code": 0, "stdout": capture.get("stdout")}
    if any(execution.get(key) != value for key, value in expected_execution.items()):
        raise LifecycleError("Original execution and stdout do not match the remote readback")
    stdout = _evidence_file(record, capture.get("stdout")).read_bytes()
    if hashlib.sha256(stdout).hexdigest() != execution["stdout"]["sha256"]:
        raise LifecycleError("Original stdout changed during readback verification")
    _verify_original_readback_execution(record, execution, branch, expected["oid"], stdout)
    return {"method": method, "reference": reference, "receipt": pointer, "endpoint": scope["endpoint"],
            "ref": branch, "oid": expected["oid"]}

def _unregistered_retrospective(root, state, record, evidence, report, policy):
    if not _unregistered_disposition(record) or set(evidence) != {"pre_removal", "handoff", "original_worktree"}:
        raise LifecycleError("Unregistered reconciliation requires original pre-removal, preservation and handoff evidence")
    scope, integration = _post_merge_scope(root, record, policy)
    head = scope["delivery"]["head"]
    original = _evidence_object(record, evidence["pre_removal"])
    items = _post_merge_items(scope)
    worker, local, remote = items
    expected = {"flight": record["flight"], "repository": scope["repository"], "remote_name": "origin",
                "remote_ref": scope["topic"], "endpoint": scope["endpoint"], "head": head,
                "local": head, "remote": head, "merge": scope["delivery"]["merge_commit"],
                "worktree": worker["identity"], "git_admin": worker["git_dir"]}
    if any(original.get(key) != value for key, value in expected.items()):
        raise LifecycleError("Pre-removal evidence must bind the flight, original worktree, exact remote endpoint/ref and both OIDs to the accepted source")
    if not original.get("remote_readback"):
        raise LifecycleError("Pre-removal observations must include the original remote ref readback")
    remote_readback = _historical_remote_readback(record, scope, original["remote_readback"])
    preservation = _retro_worktree_proof(root, record, worker, head, evidence, unregistered=True)
    handoff = verify_handoff(record, evidence["handoff"], head)
    event = _remote_deletion_observation(scope)
    listing = launch_detection._worktrees(root)
    observed_worker = {"expected_oid": head}
    absent = _retro_worktree(worker, observed_worker, listing) == "currently_absent"
    local_oid = _local_ref(root, scope["topic"])
    remote_oid = _advertised(root, scope["endpoint"], scope["topic"], pin_endpoint=True)
    if not absent or local_oid is not None or remote_oid is not None:
        raise LifecycleError("Unregistered retrospective requires fresh absence of the original worktree, administration and both refs")
    if any(_conflicting_reservations(state["records"], record, item) for item in items):
        raise LifecycleError("An independent flight reserves an artifact in the historical scope")
    binding = dict(scope, source_head=head, historical_artifacts=items)
    report.update(binding=binding, plan_sha256=_hash(binding), delivery=scope["delivery"], integration=integration,
                  accountable_handoff=handoff, evidence={"handoff": {"state": "verified"}, "original_worktree": preservation,
                                                         "historical_remote_readback": remote_readback,
                                                         "pre_removal": evidence["pre_removal"]})
    observations = [observed_worker, {"observed_oid": local_oid}, {"observed_oid": remote_oid, "provider_deletion": event}]
    for item, observed in zip(items, observations):
        reservations = ({"paths": sorted([worker["identity"], worker["git_dir"]])}
                        if item == worker else {"refs": [item["identity"]]})
        row = dict(item, expected_oid=head, state="currently_absent", observed_oid=None, disposition="pending",
                   operation_state="unknown", method="owner_retrospective", native_archive_success=False,
                   reservations=reservations)
        row.update(observed)
        report["artifacts"].append(row)
        _retro_gap(report, item, "missing_intent", "No Registry removal intent exists for this artifact",
                   "Retain its reservation and historical uncertainty.", acknowledgeable=True)
        fact = ("GitHub records a remote deletion event. The deleted OID, command and lease use remain unverified"
                if item == remote and event else "The removal method, actor and time are unverified")
        _retro_gap(report, item, "unverified_removal", fact, "Accept the documented historical limit.", acknowledgeable=True)
    if remote_readback["method"] == "recorded_origin":
        _retro_gap(report, remote, "historical_origin_resolution",
                   "The historical command names origin. The recorded same-clone preparation identifies its endpoint, "
                   "but no captured URL resolution establishes the configuration at the instant of readback",
                   "Accept the distinction between the recorded endpoint and the captured command.", acknowledgeable=True)
    else:
        _retro_gap(report, remote, "historical_explicit_url_resolution",
                   "The historical command names the recorded URL, but no contemporaneous transport evidence "
                   "verifies the effective endpoint after Git URL rewriting",
                   "Accept the distinction between the captured URL argument and the endpoint actually contacted.",
                   acknowledgeable=True)
    report["acknowledgeable_gaps"] = sorted(gap["id"] for gap in report["gaps"])
    report["decision_scope"] = dict(scope, source_head=head, plan_sha256=report["plan_sha256"],
                                    observed_disposition_sha256=_hash({"artifacts": report["artifacts"],
                                                                       "gaps": report["gaps"], "evidence": evidence}))
    report.update(status="review_required", ready=True, blockers=[])
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("launch", "register", "plan", "apply", "ack-native", "amend-owner",
                                          "prepare-owner", "prepare-synthetic", "reconcile-owner", "retrospective", "status", "record-landing",
                                          "prepare-landing", "reconcile-landing-projection", "finish-landing", "finish-superseded",
                                          "runtime-inventory", "reconcile-runtime-ledger",
                                          "historical-runtime-preview", "historical-runtime-apply"))
    parser.add_argument("--checkout", type=Path, default=Path.cwd())
    parser.add_argument("--registry", type=Path, required=True)
    parser.add_argument("--flight")
    parser.add_argument("--repository")
    parser.add_argument("--issue", type=int, action="append", default=[])
    parser.add_argument("--pr", type=int, action="append", default=[])
    parser.add_argument("--current-flight")
    parser.add_argument("--inventory", type=Path)
    parser.add_argument("--reference")
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--artifact")
    parser.add_argument("--result", type=Path)
    parser.add_argument("--decision", type=Path)
    parser.add_argument("--amendment")
    parser.add_argument("--preservation", type=Path)
    parser.add_argument("--client-state", type=Path)
    parser.add_argument("--validation", type=Path, help="Private current handoff verdict validation")
    args = parser.parse_args(argv)
    read = lambda path: json.loads(path.read_bytes()) if path else None
    try:
        if args.action == "launch":
            if not args.repository:
                raise LifecycleError("launch requires --repository")
            result = launch(args.checkout, args.registry, args.repository, issues=args.issue,
                            pull_requests=args.pr, current_flight=args.current_flight)
        else:
            _text(args.flight, "flight")
            if args.action in ("record-landing", "prepare-landing"):
                _, _, flight_record = _read(args.registry, args.flight)
                disposable = [Path(row["path"]) for row in [flight_record["checkout"], *flight_record["children"]]
                              if row["kind"] == "disposable-temporary"]
                for submission in (args.decision, args.validation):
                    if submission is not None:
                        _private_file(submission, disposable)
                if args.action == "record-landing":
                    result = record_landing(args.checkout, args.registry, args.flight, read(args.decision),
                                            validation=read(args.validation))
                else:
                    if len(args.pr) != 1:
                        raise LifecycleError("prepare-landing requires exactly one --pr")
                    result = prepare_landing(args.checkout, args.registry, args.flight, pull_request=args.pr[0],
                                             validation=read(args.validation))
            elif args.action == "reconcile-landing-projection":
                if args.decision is None or args.validation is None or len(args.pr) != 1:
                    raise LifecycleError("Projection reconciliation requires the original owner decision, validation and one exact PR")
                _, _, flight_record = _read(args.registry, args.flight)
                disposable = [Path(row["path"]) for row in [flight_record["checkout"], *flight_record["children"]]
                              if row["kind"] == "disposable-temporary"]
                for submission in (args.decision, args.validation):
                    _private_file(submission, disposable)
                result = reconcile_landing_projection(args.checkout, args.registry, args.flight,
                                                      read(args.decision), read(args.validation), pull_request=args.pr[0])
            elif args.action == "finish-landing":
                if args.decision is not None:
                    _, _, flight_record = _read(args.registry, args.flight)
                    disposable = [Path(row["path"]) for row in [flight_record["checkout"], *flight_record["children"]]
                                  if row["kind"] == "disposable-temporary"]
                    _private_file(args.decision, disposable)
                result = finish_landing(args.checkout, args.registry, args.flight,
                                        client_state=read(args.client_state), preservation=read(args.preservation),
                                        decision=read(args.decision))
            elif args.action == "finish-superseded":
                if not args.decision or not args.client_state:
                    raise LifecycleError("Superseded cleanup needs the exact private owner decision and safe-leave observation")
                _, _, flight_record = _read(args.registry, args.flight)
                disposable = [Path(row["path"]) for row in [flight_record["checkout"], *flight_record["children"]]
                              if row["kind"] == "disposable-temporary"]
                for submission in (args.decision, args.client_state):
                    _private_file(submission, disposable)
                result = finish_superseded(args.checkout, args.registry, args.flight, read(args.decision),
                                           client_state=read(args.client_state))
            elif args.action in ("historical-runtime-preview", "historical-runtime-apply"):
                import runtime_historical
                registry, _, controller = _read(args.registry, args.flight)
                _root(args.checkout, controller)
                runtime = _runtime_module()
                if args.action == "historical-runtime-preview":
                    result = runtime_historical.preview(registry, read(args.inventory), runtime)
                else:
                    if not args.plan or not args.decision or not args.result:
                        raise LifecycleError("Historical apply requires exact private plan, owner decision and result path")
                    roots = [Path(row["path"]) for row in [controller["checkout"], *controller["children"]]]
                    for submission in (args.plan, args.decision):
                        _private_file(submission, roots)
                    result = runtime_historical.apply(registry, read(args.plan), read(args.decision), args.result, runtime)
            elif args.action == "reconcile-runtime-ledger":
                if args.decision is None:
                    raise LifecycleError("Runtime ledger reconciliation requires a private owner decision")
                _, _, flight_record = _read(args.registry, args.flight)
                disposable = [Path(row["path"]) for row in [flight_record["checkout"], *flight_record["children"]]
                              if row["kind"] == "disposable-temporary"]
                _private_file(args.decision, disposable)
                result = reconcile_runtime_ledger(args.checkout, args.registry, args.flight, read(args.decision))
            elif args.action == "runtime-inventory":
                result = runtime_inventory(args.checkout, args.registry, args.flight)
            elif args.action == "register":
                result = register_cleanup(args.checkout, args.registry, args.flight,
                                          inventory=read(args.inventory), reference=args.reference)
            elif args.action == "amend-owner":
                result = amend_owner(args.checkout, args.registry, args.flight, read(args.decision))
            elif args.action in ("prepare-owner", "prepare-synthetic"):
                _, _, record = _read(args.registry, args.flight)
                disposable = [Path(row["path"]) for row in [record["checkout"], *record["children"]]
                              if row["kind"] == "disposable-temporary"]
                for submission in (args.decision, args.client_state, args.preservation, args.result):
                    if submission is not None:
                        _private_file(submission, disposable)
                prepare = prepare_synthetic if args.action == "prepare-synthetic" else prepare_owner_removal
                result = prepare(args.checkout, args.registry, args.flight, read(args.decision),
                                 client_state=read(args.client_state), preservation=read(args.preservation),
                                 evidence=read(args.result))
            elif args.action == "reconcile-owner":
                result = reconcile_owner(args.checkout, args.registry, args.flight, args.amendment, read(args.result))
            elif args.action == "ack-native":
                result = acknowledge_native(args.checkout, args.registry, args.flight, read(args.plan),
                                            args.artifact, read(args.result))
            elif args.action == "retrospective":
                for submission in (args.result, args.decision):
                    if submission is not None:
                        _private_file(submission, [])
                result = retrospective(args.checkout, args.registry, args.flight, evidence=read(args.result),
                                       decision=read(args.decision))
            elif args.action == "status":
                result = closure_status(args.checkout, args.registry, args.flight,
                                        client_state=read(args.client_state), preservation=read(args.preservation))
            else:
                options = {"client_state": read(args.client_state), "preservation": read(args.preservation)}
                result = (apply(args.checkout, args.registry, args.flight, read(args.plan),
                                artifact_id=args.artifact, **options) if args.action == "apply" else
                          plan(args.checkout, args.registry, args.flight, **options))
        print(json.dumps(result, indent=2))
        return 2 if result.get("ready") is False else 0
    except (OSError, ValueError, TypeError, KeyError, tarfile.TarError, subprocess.SubprocessError) as error:
        print(json.dumps({"schema": 1, "status": "blocked", "ready": False, "complete": False, "blockers": [str(error)]}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
