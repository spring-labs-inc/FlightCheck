"""Explicit private Settings session over the common configuration transaction.

Guide: docs/settings.md in source, .flightcheck/docs/settings.md in a copied project.
"""
import argparse
import copy
import hmac
import math
import socket
import tempfile
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
import importlib.util
import json
import os
from pathlib import Path
import secrets
import stat
import re
import sys
import threading
import subprocess
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from types import SimpleNamespace

from . import cli, transaction as tx
from .source import encoded, sha

SERVICE_REVISION = sha(b"\0".join(Path(__file__).with_name(name).read_bytes()
                                 for name in ("settings.py", "cli.py", "transaction.py", "source.py")))
_HELPER_LOCK = threading.RLock()


class Settings:
    def __init__(self, engine, root, task=None, session=None, registry=None, *, reference, project_scope=None):
        self.engine, self.root = engine, Path(root).resolve()
        if not reference:
            raise ValueError("Explicit project editing authorization required")
        self.registry = Path(registry) if registry else None
        self.repository = engine.git(self.root, "rev-parse", "--path-format=absolute", "--git-common-dir")
        self.project = sha(encoded({"root": str(self.root), "repository": self.repository}))
        self.project_scope = task is None if project_scope is None else project_scope
        if self.project_scope and self.registry is None:
            self.registry = cli.configuration_registry(engine, self.root)
        self.task = task or "project-" + self.project[:16]
        self.session = session or secrets.token_urlsafe(18)
        self.reference = reference
        self.token = secrets.token_urlsafe(32)
        self.context = {"project": self.project, "task": self.task, "session": self.session}
        self.plans = {}
        try:
            self.legacy_generation = json.loads((self.root / self.engine.CONFIG).read_bytes()).get("_flightcheck", {}).get("browser_settings_generation", 0)
        except (OSError, ValueError):
            self.legacy_generation = 0
        self.legacy_expires_at = time.time() + 30 * 60
        self._authority = None

    def verify_context(self):
        if self.engine.git(self.root, "rev-parse", "--path-format=absolute", "--git-common-dir") != self.repository:
            raise ValueError("Settings project identity changed; explicitly launch a new scoped session")

    @property
    def authority(self):
        if self._authority is None:
            self._authority = BrowserAuthority(self)
        return self._authority

    def policy(self):
        self.verify_context()
        pending = tx.pending(self.root)
        if pending:
            private, journal = pending
            if journal.get("target") != str(self.root):
                raise ValueError("Recovery journal targets another project")
            raw_current = json.loads(tx.no_links(self.root / self.engine.CONFIG).read_bytes())
            if raw_current.get("browser_settings_enabled", True) is False:
                return {"enabled": False, "generation": raw_current.get("_flightcheck", {}).get("browser_settings_generation", 0)}
            originals = {}
            for name in (self.engine.CONFIG, self.engine.STATE):
                row = next((item for item in journal["files"] if item["path"] == name), None)
                if row:
                    backup = row.get("backup")
                    if not isinstance(backup, str) or not re.fullmatch(r"backup-[a-f0-9]{32}/[0-9]+\.bin", backup):
                        raise ValueError("Invalid Settings recovery backup")
                    raw = tx.no_links(private / backup).read_bytes()
                    if sha(raw) != row["before"]: raise ValueError("Settings recovery backup changed")
                else: raw = tx.no_links(self.root / name).read_bytes()
                originals[name] = raw
            state = json.loads(originals[self.engine.STATE])
            if sha(originals[self.engine.CONFIG]) != state["files"][self.engine.CONFIG]["sha256"]:
                raise ValueError("Settings recovery configuration does not match integrity state")
            value = json.loads(originals[self.engine.CONFIG])
        else:
            cli.configuration_integrity(self.engine, self.root)
            value = cli.configuration_model(self.engine, self.root).snapshot(self.root)["values"]
        enabled = value.get("browser_settings_enabled", True)
        generation = value.get("_flightcheck", {}).get("browser_settings_generation", 0)
        if type(enabled) is not bool or type(generation) is not int or generation < 0:
            raise SettingsAccessError("context_unavailable", "Browser Settings policy is invalid")
        return {"enabled": enabled, "generation": generation}

    def require_enabled(self):
        policy = self.policy()
        if not policy["enabled"]:
            raise SettingsAccessError("browser_settings_disabled", "Browser Settings is disabled for everyone; use the validated configuration-file administration path")
        return policy

    def write_access(self, probe_directory=True):
        self.require_enabled()
        if tx.pending(self.root):
            raise ValueError("Recover the interrupted configuration transaction before opening a new Settings context")
        # Opening for write does not alter configuration. The actual kernel /
        # sandbox check and replace-directory probe establish this process's
        # transaction access; uid/root/app presence is not an authorization.
        for name in (self.engine.CONFIG, self.engine.STATE):
            path = tx.no_links(self.root / name)
            descriptor = os.open(path, os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0))
            os.close(descriptor)
            if not os.access(path.parent, os.W_OK | os.X_OK):
                raise PermissionError("Project configuration replacement is not permitted")
            if probe_directory:
                with tempfile.TemporaryFile(prefix=".settings-write-probe-", dir=path.parent):
                    pass

    def helpers(self):
        # Select this project's verified installed common helper. Ambient
        # imports from another project/session cannot replace its pinned model.
        state, _ = cli.configuration_integrity(self.engine, self.root)
        scripts = self.root / ".flightcheck/scripts"
        names = ("flight_associations.py", "repository_audit.py", "project_config.py")
        identity = tuple(state["files"][".flightcheck/scripts/" + n]["sha256"] for n in names)
        with _HELPER_LOCK:
            cached = getattr(self, "_helpers", None)
            if cached and cached[0] == identity:
                return cached[1]
            associations = cli.load_installer(scripts / "flight_associations.py")
            model = cli.configuration_model(self.engine, self.root)
            previous = {name: sys.modules.get(name) for name in ("flight_associations", "project_config")}
            try:
                sys.modules.update(flight_associations=associations, project_config=model)
                audit = cli.load_installer(scripts / "repository_audit.py")
            finally:
                for name, module in previous.items():
                    if module is None:
                        sys.modules.pop(name, None)
                    else:
                        sys.modules[name] = module
            self._helpers = (identity, (associations, audit))
            return self._helpers[1]

    def bindings(self):
        if not self.registry:
            return []
        associations, _ = self.helpers()
        return [r for r in associations.Registry(self.registry).read()["records"]
                if r["repository"]["git_common_dir"] == self.engine.git(self.root, "rev-parse", "--path-format=absolute", "--git-common-dir")]

    @contextmanager
    def review_helpers(self):
        """Use the verified project's own revision helper, with isolated imports."""
        cli.configuration_integrity(self.engine, self.root)
        with revision_helpers(self.root / ".flightcheck/scripts") as modules:
            yield modules

    def active_review_policies(self):
        if not self.project_scope or not self.registry:
            return []
        # A valid older Settings adapter can still edit future defaults even
        # when its installed checkout guard predates active policy revisions.
        if not isinstance(self, ContributorSettings) and not (self.root / ".flightcheck/scripts/checkout_guard.py").is_file():
            return []
        with self.review_helpers() as (guard, associations, _model):
            if not hasattr(guard, "review_policy_state"):
                return []  # An older pinned adapter retains its captured-policy UI.
            rows = []
            for record in associations.Registry(self.registry).read()["records"]:
                if record["repository"]["git_common_dir"] != self.repository:
                    continue
                if record["lifecycle"]["state"] not in ("active", "paused", "review"):
                    continue
                if isinstance(self, ContributorSettings) and record["configuration"]["values"].get("browser_settings_enabled", True) is not True:
                    continue
                state = guard.review_policy_state(self.registry, record["flight"])
                rows.append({"flight": record["flight"], **state})
            return rows

    def revise_policy(self, data, authorization):
        if not self.project_scope or not self.registry or not callable(authorization):
            raise SettingsAccessError("wrong_context", "Project editing authority is required to change an active flight")
        if set(data) != {"flight", "expected_revision", "policy", "confirmed"} or data["confirmed"] is not True:
            raise ValueError("Confirm the exact active-flight review policy change")
        with self.review_helpers() as (guard, associations, _model):
            record = associations.Registry(self.registry).get(data["flight"])
            if not record or record["repository"]["git_common_dir"] != self.repository:
                raise SettingsAccessError("wrong_context", "This flight does not belong to the authorized project")
            if isinstance(self, ContributorSettings) and record["configuration"]["values"].get("browser_settings_enabled", True) is not True:
                raise SettingsAccessError("browser_settings_disabled", "Browser Settings is disabled for this contributor flight")
            def authorized():
                authorization()
                self.write_access(probe_directory=False)
            return guard.request_review_policy(Path(record["checkout"]["path"]), self.registry, record["flight"],
                data["expected_revision"], data["policy"], self.reference + "#review-policy-" + secrets.token_hex(12),
                authorize=authorized)

    def read(self):
        self.verify_context()
        if not (self.root / self.engine.CONFIG).exists() or not (self.root / self.engine.STATE).exists():
            return {"status": "unconfigured", "reason": "Configure this project through shared setup before editing Settings", "context": self.context}
        self.require_enabled()
        if tx.pending(self.root):
            return {"status": "recovery_required", "reason": "An interrupted common transaction requires explicit recovery", "context": self.context}
        _, pin = cli.configuration_integrity(self.engine, self.root)
        model = cli.configuration_model(self.engine, self.root)
        current = model.snapshot(self.root)
        if getattr(model, "SETTINGS_SCHEMA", None) != 1:
            return {"status": "incompatible", **current, "context": self.context,
                    "reason": "This pinned configuration adapter predates Settings. Preview and explicitly apply the bounded configuration-adapter update before editing; workflow and runtime pins remain preserved."}
        details = getattr(self, "_board_details", None)
        board = current["values"].get("resources", {}).get("project_board")
        if not (details and isinstance(board, dict) and board.get("url", "").rstrip("/") == details["url"].rstrip("/") and details["project_id"] == current["values"]["status_sync"]["project_id"] and details["field"]["id"] == current["values"]["status_sync"]["field_id"]):
            details = None
        appearance = {"card_theme_choices": model.CARD_THEME_CHOICES} if hasattr(model, "CARD_THEME_CHOICES") else {}
        return {"status": "configuration", **current, **appearance, "context": self.context, "board_details": details,
                "authorization_scope": "project" if self.project_scope else "task",
                "active_review_policies": self.active_review_policies(),
                "repository": {"checkout": str(self.root), "git_common_dir": self.repository},
                "runtime": cli.runtime_structure(current["values"], pin["runtime"]) if pin else {"status": "unconfigured"},
                "flights": [{"flight": r["flight"], "configuration": r["configuration"], "reconfiguration": r.get("reconfiguration"),
                             "grants": r["grants"], "cleanup": r.get("cleanup"), "lifecycle": r["lifecycle"]} for r in self.bindings()],
                "capabilities": {"native_checkout": "Unavailable observation; managed in the native client's checkout settings",
                                 "runtime_reconciliation": "Explicit terminal runtime reconciliation; displayed executable is pinned",
                                 "mandatory": "Checkout verification, ownership, protected branches and safe closeout remain required"}}

    def preview(self, data):
        self.require_enabled()
        if getattr(cli.configuration_model(self.engine, self.root), "SETTINGS_SCHEMA", None) != 1:
            raise ValueError("Explicit configuration-adapter update required before Settings editing")
        # The local capability already carries the owner's explicit write
        # authorization. Record the deliberate preview/save decision internally,
        # retaining explicit references supplied by existing API callers.
        reference = data.get("reference") or self.reference + "#settings-" + secrets.token_hex(12)
        changes = copy.deepcopy(data["changes"])
        if changes.get("activation") == "default-for-coding" and "activation_reference" not in changes:
            changes["activation_reference"] = reference
        policy = changes.get("checkout_policy")
        if not data.get("reference") and policy and policy.get("git_fallback") and not policy.get("fallback_reference"):
            policy["fallback_reference"] = reference
        plan, _ = cli.configuration_plan(self.engine, self.root, changes, data["expected_revision"], reference)
        self.verify_context()
        identifier = sha(encoded(plan))
        self.plans[identifier] = plan
        current = cli.configuration_model(self.engine, self.root).snapshot(self.root)
        changed = set(data["changes"])
        active = [row for row in self.bindings() if row["lifecycle"]["state"] in ("active", "review")]
        deferred = []
        if "review_policy" in changed:
            deferred.append("Review and evidence preferences apply to new flights. Active flights retain their captured requirements.")
        if self.project_scope and active and changed - {"card_theme", "review_policy"}:
            deferred.append("Running checks finish with their captured settings. Active work adopts saved changes at its next safe execution boundary; unavailable or protected work waits for reconciliation.")
            if changed & {"checkout_policy", "default_branch", "protected_branches"}:
                deferred.append("Checkout changes wait for a compatible verified checkout. Running workers stay in place.")
            if changed & {"checks", "python", "observed_python", "required_runtimes", "preview", "evidence_dir", "reviewer_access", "review_client", "delivery", "policy_reference"}:
                deferred.append("Affected checks and delivery assumptions need validation; unaffected accepted evidence remains available.")
            if any(row["configuration"]["values"].get("status_sync", {}).get("mode") != "disabled" for row in active):
                deferred.append("Synchronization needs its existing exact-revision authority reconciled before further writes. Saving does not expand permissions.")
        scope = ("Persistent review preferences for new flights in this project" if changed == {"review_policy"}
                 else "Persistent settings for this project, applying to current and future work")
        return {"status": "configuration_preview", "plan_id": identifier, "revision": current["revision"],
                "target_revision": sha(encoded(plan["configuration"])),
                "changes": {k: {"before": current["values"].get(k), "after": plan["configuration"].get(k)} for k in data["changes"]},
                "effects": {"scope": scope, "operations": plan["operations"],
                            "deferred": deferred,
                            "revalidation": "Affected configuration assumptions only; unaffected accepted evidence remains reusable"}}

    def apply(self, data, authorization=None):
        self.require_enabled()
        identifier = data["plan_id"]
        plan = self.plans.get(identifier)
        if plan is None:
            raise ValueError("Unknown or expired preview; preview again")
        target = sha(encoded(plan["configuration"]))
        self.authority.outcome(identifier, {"status": "unknown", "expected_revision": plan["expected_revision"], "target_revision": target})
        try:
            result = cli.configuration_apply(self.engine, self.root, plan, registry=self.registry,
                adoption=self.project_scope, authorize=authorization or self.require_enabled)
        except (OSError, ValueError, KeyError, TypeError):
            self.authority.outcome(identifier, {"status": "unknown" if tx.pending(self.root) else "not_applied", "expected_revision": plan["expected_revision"], "target_revision": target})
            raise
        self.authority.outcome(identifier, {"status": "applied", "revision": result["revision"]})
        self.plans.clear()
        return result

    def reconcile(self, data):
        self.require_enabled()
        row = self.authority.outcome(data["plan_id"])
        if not row:
            return {"status": "unknown"}
        if row["status"] in ("applied", "not_applied"):
            return {key: value for key, value in row.items() if key in ("status", "revision")}
        with tx.locked(self.root):
            if tx.pending(self.root):
                return {"status": "unknown"}
            current = cli.configuration_model(self.engine, self.root).snapshot(self.root)
            if current["revision"] == row["target_revision"]:
                return {"status": "applied", "revision": current["revision"]}
        return {"status": "unknown"}

    def browse(self, data):
        """List/select project names through this exact private Settings session.

        No file contents, uploads, shell commands or client-local paths are used.
        Directory descriptors keep every traversal anchored to the project even
        when a concurrently changed path is replaced with a symlink.
        """
        self.verify_context()
        current = self.read()
        if current.get("status") != "configuration":
            raise ValueError("Configure or recover this project before browsing")
        kinds = {"resources.style_guide": "file", "resources.documentation": "directory",
                 "resources.runbook": "file", "resources.logs": "any",
                 "policy_reference": "file", "nit_tracker": "any"}
        for key in current["values"].get("resources", {}):
            if key not in ("issue_tracker", "project_board"):
                kinds.setdefault("resources." + key, "any")
        field = data.get("field")
        if field not in kinds:
            raise ValueError("This location uses an explicit host path, not project browsing")
        if data.get("start") is True:
            # Resolve only within this worker's project. A URL, unknown path or
            # outside-host path leaves the existing value intact and opens root.
            current = data.get("current", "")
            candidate = None
            if isinstance(current, str) and current and "://" not in current:
                candidate = Path(current)
                if candidate.is_absolute():
                    try:
                        candidate = candidate.relative_to(self.root)
                    except ValueError:
                        candidate = None
            choices = [candidate, candidate.parent if candidate is not None else None, Path("")]
            for choice in choices:
                if choice is None:
                    continue
                try:
                    result = self.browse({"field": field, "path": "" if str(choice) == "." else str(choice)})
                except (OSError, ValueError):
                    continue
                try:
                    selected = self.browse({"field": field, "path": str(candidate), "select": True}) if candidate is not None else None
                except (OSError, ValueError):
                    selected = None
                if selected:
                    result["selection"] = selected["selected"]
                return result
            raise ValueError("Project folder is unavailable")
        raw = data.get("path", "")
        if (not isinstance(raw, str) or "\x00" in raw or "\\" in raw
                or Path(raw).is_absolute() or any(part.startswith(".") for part in Path(raw).parts)):
            raise ValueError("Choose an ordinary file or folder inside this project")
        if not hasattr(os, "O_NOFOLLOW") or os.open not in os.supports_dir_fd:
            raise ValueError("Safe project browsing is unavailable here; enter the path directly")
        parts = Path(raw).parts
        evidence = Path(current["values"]["evidence_dir"]).expanduser()
        if not evidence.is_absolute():
            evidence = self.root / evidence
        try:
            private_parts = evidence.relative_to(self.root).parts
        except ValueError:
            private_parts = None
        if private_parts is not None and parts[:len(private_parts)] == private_parts:
            raise ValueError("Private evidence is not a project resource; enter its host path directly")
        selecting = data.get("select") is True
        directory_parts = parts[:-1] if selecting and parts else parts
        descriptor = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in directory_parts:
                next_descriptor = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
                os.close(descriptor); descriptor = next_descriptor
            if selecting:
                info = os.stat(parts[-1], dir_fd=descriptor, follow_symlinks=False) if parts else os.fstat(descriptor)
                kind = "directory" if stat.S_ISDIR(info.st_mode) else "file" if stat.S_ISREG(info.st_mode) else None
                if kind is None or kinds[field] not in ("any", kind):
                    raise ValueError("Choose a " + kinds[field] + " for this location")
                return {"selected": "/".join(parts) or ".", "kind": kind}
            entries, scanned, truncated = [], 0, False
            with os.scandir(descriptor) as stream:
                for entry in stream:
                    scanned += 1
                    if scanned > 1000 or len(entries) >= 200:
                        truncated = True; break
                    if entry.name.startswith(".") or entry.is_symlink():
                        continue
                    candidate_parts = (*parts, entry.name)
                    if private_parts is not None and candidate_parts[:len(private_parts)] == private_parts:
                        continue
                    kind = "directory" if entry.is_dir(follow_symlinks=False) else "file" if entry.is_file(follow_symlinks=False) else None
                    if kind:
                        entries.append({"name": entry.name, "path": "/".join((*parts, entry.name)), "kind": kind})
            entries.sort(key=lambda entry: (entry["kind"] != "directory", entry["name"].casefold()))
            return {"directory": "/".join(parts), "parent": "/".join(parts[:-1]) if parts else None,
                    "entries": entries, "kind": kinds[field], "truncated": truncated}
        finally:
            os.close(descriptor)

    def board_provider(self):
        """Reuse the verified installed provider's existing read-only transport."""
        state, _ = cli.configuration_integrity(self.engine, self.root)
        path = self.root / ".flightcheck/scripts/status_sync_github.py"
        expected = state["files"].get(".flightcheck/scripts/status_sync_github.py", {}).get("sha256")
        if path.is_symlink() or not expected or sha(path.read_bytes()) != expected:
            raise ValueError("Verified board provider is unavailable; use Advanced connection setup")
        provider = cli.load_installer(path)
        return provider.GitHubProjects("", self.read()["values"]["status_sync"])

    def board_discover(self, data):
        self.verify_context()
        if data.get("authorize_read") is not True:
            raise ValueError("Board details require an explicit read authorization")
        url = data.get("url")
        if not isinstance(url, str) or not re.fullmatch(r"https://github\.com/(orgs|users)/[A-Za-z0-9_.-]+/projects/[1-9][0-9]*/?", url):
            raise ValueError("Use the exact existing GitHub project URL or Advanced connection setup")
        kind, owner, _, number = urlsplit(url).path.strip("/").split("/")
        board = self.read()["values"].get("resources", {}).get("project_board")
        policy = self.read()["values"]["status_sync"]
        fields = "id title url closed fields(first:100){pageInfo{hasNextPage} nodes{... on ProjectV2SingleSelectField{id name options{id name}}}}"
        if isinstance(board, dict) and board.get("url", "").rstrip("/") == url.rstrip("/") and board.get("project_id") == policy["project_id"]:
            query = "query($project:ID!){project:node(id:$project){... on ProjectV2{" + fields + "}}}"
            variables = {"project": policy["project_id"]}
        else:
            owner_type = "organization" if kind == "orgs" else "user"
            query = "query($owner:String!,$number:Int!){owner:" + owner_type + "(login:$owner){project:projectV2(number:$number){" + fields + "}}}"
            variables = {"owner": owner, "number": int(number)}
        result = self.board_provider().query(query, variables)
        project = result.get("project") or (result.get("owner") or {}).get("project")
        if (not isinstance(project, dict) or not project.get("id") or not project.get("title")
                or project.get("url", "").rstrip("/") != url.rstrip("/") or project.get("closed") is not False):
            raise ValueError("Existing board identity or availability could not be verified")
        if "project" in variables and project["id"] != variables["project"]:
            raise ValueError("Board identity changed; reconcile its connection")
        connection = project.get("fields", {})
        if connection.get("pageInfo", {}).get("hasNextPage") is not False or not isinstance(connection.get("nodes"), list):
            raise ValueError("Board field observation is incomplete; use Advanced connection setup")
        fields = [f for f in connection["nodes"] if isinstance(f, dict) and f.get("options") is not None]
        same_board = project["id"] == policy["project_id"]
        chosen = [f for f in fields if same_board and f.get("id") == policy["field_id"]]
        if not chosen:
            chosen = [f for f in fields if f.get("name", "").casefold() == "status"]
        if len(chosen) != 1:
            raise ValueError("Status field is missing or ambiguous; use Advanced connection setup")
        field = chosen[0]
        if (not field.get("id") or not field.get("name") or not isinstance(field.get("options"), list)
                or not field["options"] or any(not isinstance(o, dict) or not o.get("id") or not o.get("name") for o in field["options"])
                or len({o["id"] for o in field["options"]}) != len(field["options"])):
            raise ValueError("Status options are incomplete; use Advanced connection setup")
        self._board_details = {"observed_at": time.time(), "provider": "github-projects-v2", "project_id": project["id"], "title": project["title"],
                "url": project["url"], "field": {"id": field["id"], "name": field["name"],
                                               "options": [{"id": o["id"], "name": o["name"]} for o in field["options"]]}}
        return copy.deepcopy(self._board_details)

    def recover(self, authorization=None):
        self.require_enabled()
        with tx.locked(self.root) as state:
            self.require_enabled()
            if authorization is not None: authorization()
            record = tx.journal(state)
            interrupted = bool(record and record["status"] in ("prepared", "rollback_required"))
            if interrupted:
                tx.restore(self.engine, self.root, state, record)
            return {"status": "rolled_back" if interrupted else "nothing_to_recover"}

    def audit(self, remote=False):
        self.require_enabled()
        if type(remote) is not bool:
            raise ValueError("Audit remote observations require an explicit boolean choice")
        if not self.registry:
            raise ValueError("Read-only audit needs the explicit private Registry locator")
        associations, audit = self.helpers()
        repository = self.engine.git(self.root, "remote", "get-url", "origin")
        repository = audit._github_repository(repository)
        if not repository:
            raise ValueError("Read-only audit needs an explicit supported repository identity")
        return audit.audit(self.root, self.registry, repository, remote=remote)



@contextmanager
def revision_helpers(scripts):
    # The checkout guard shares imports by their historical script names. Select
    # those names from the exact verified project, then restore the caller's
    # imports before releasing the same lock used by normal Settings helpers.
    scripts = Path(scripts).resolve(strict=True)
    if not all((scripts / (name + ".py")).is_file() for name in ("checkout_guard", "flight_associations", "project_config", "launch_detection")):
        raise ValueError("The project's verified review policy helper is unavailable")
    names = {path.stem for path in scripts.glob("*.py")}
    with _HELPER_LOCK:
        previous = {name: sys.modules.pop(name) for name in names if name in sys.modules}
        sys.path.insert(0, str(scripts))
        try:
            import checkout_guard, flight_associations, project_config
            yield checkout_guard, flight_associations, project_config
        finally:
            sys.path.remove(str(scripts))
            for name in names:
                sys.modules.pop(name, None)
            sys.modules.update(previous)


def contributor_control(engine, checkout):
    checkout = Path(checkout).resolve(strict=True)
    common = Path(engine.git(checkout, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve(strict=True)
    root = common.parent
    # Only an actual source clone with a retained ordinary Git control checkout
    # is eligible. Never create adopter configuration as a side effect.
    if (common.name != ".git" or not cli.contributor_checkout(engine, root)
            or not cli.contributor_checkout(engine, checkout)
            or any(path.exists() or path.is_symlink() for path in (root / ".flightcheck", checkout / ".flightcheck"))
            or Path(engine.git(root, "rev-parse", "--show-toplevel")).resolve() != root):
        raise ValueError("Verified contributor source control is unavailable")
    return root


class ContributorSettings(Settings):
    """Maintainer-owned clone preferences and owner-approved review revisions only."""
    def __init__(self, engine, checkout, task=None, session=None, registry=None, *, reference, project_scope=True, standalone=False):
        self.standalone = task is None or standalone
        self.source_checkout = Path(checkout).resolve(strict=True)
        root = contributor_control(engine, self.source_checkout)
        super().__init__(engine, root, task, session, registry, reference=reference, project_scope=project_scope)
        self.legacy_generation = self.policy()["generation"]

    @contextmanager
    def review_helpers(self):
        scripts = Path(self.engine.__file__).resolve().parent.parent / "workflow/scripts"
        with revision_helpers(scripts) as modules:
            yield modules

    def verify_context(self):
        super().verify_context()
        if contributor_control(self.engine, self.source_checkout) != self.root:
            raise ValueError("Contributor source identity changed")
        return None if self.standalone else self.source_flight()

    def source_flight(self):
        with self.review_helpers() as (_guard, associations, _model):
            record = next((row for row in associations.Registry(self.registry).read()["records"]
                if row["card"] == self.task and row["checkout"]["path"] == str(self.source_checkout)
                and row["repository"]["git_common_dir"] == self.repository), None)
            if not record or record["lifecycle"]["state"] not in ("active", "paused", "review"):
                raise ValueError("Contributor flight context is unavailable; reopen Settings from verified source control")
            anchor = record.get("checkout_guard", {}).get("anchors", {}).get(str(self.source_checkout), {})
            git_dir = self.engine.git(self.source_checkout, "rev-parse", "--path-format=absolute", "--git-dir")
            branch = self.engine.git(self.source_checkout, "symbolic-ref", "--short", "HEAD")
            if (git_dir != anchor.get("git_dir") or anchor.get("execution_host") != socket.gethostname()
                    or branch != record["checkout"]["branch"] or branch != anchor.get("branch")):
                raise ValueError("Contributor flight checkout no longer matches its recorded authority")
            return record

    def policy(self):
        record = self.verify_context()
        with self.review_helpers() as (_guard, _associations, model):
            model.contributor_policy_state(self.root)
        if record is None:
            return {"enabled": True, "generation": 0}
        values = record["configuration"]["values"]
        enabled = values.get("browser_settings_enabled", True)
        generation = values.get("_flightcheck", {}).get("browser_settings_generation", 0)
        if type(enabled) is not bool or type(generation) is not int or generation < 0:
            raise ValueError("Contributor Settings policy is invalid")
        return {"enabled": enabled, "generation": generation}

    def write_access(self, probe_directory=True):
        self.require_enabled()
        private = tx.directory(self.root, create=probe_directory)
        with self.review_helpers() as (guard, _associations, _model):
            preference_directory = guard.default_registry(self.root).directory
        if probe_directory:
            for directory in (private, preference_directory):
                tx.private_dir(directory)
                with tempfile.TemporaryFile(prefix=".contributor-settings-write-", dir=directory):
                    pass
        # The common contributor preference transaction and Registry revision
        # operation separately enforce the actual private file write authority.

    def read(self):
        self.require_enabled()
        with self.review_helpers() as (_guard, _associations, model):
            state = model.contributor_policy_state(self.root)
        return {"status": "configuration", "authorization_scope": "contributor", "revision": state["revision"],
                "values": {"review_policy": state["policy"]}, "context": self.context,
                "active_review_policies": self.active_review_policies()}

    def preview(self, data):
        self.require_enabled()
        if set(data.get("changes", {})) != {"review_policy"}:
            raise ValueError("Contributor Settings can edit only future-flight review defaults")
        current = self.read()
        if data["expected_revision"] != current["revision"]:
            raise ValueError("Stale contributor preferences; refresh Settings")
        with self.review_helpers() as (_guard, _associations, model):
            selection = data["changes"]["review_policy"]
            if not isinstance(selection, dict):
                raise ValueError("Contributor defaults require three explicit review settings")
            policy = model.normalize_review_policy(selection)
        plan = {"expected_revision": current["revision"], "policy": policy,
                "reference": self.reference + "#contributor-settings-" + secrets.token_hex(12)}
        with self.review_helpers() as (_guard, _associations, model):
            plan["target_revision"] = (current["revision"] if current["values"]["review_policy"] == policy else
                model.revision(model.encoded({"schema": 1, "policy": policy, "reference": plan["reference"], "previous_revision": current["revision"]})))
        identifier = sha(encoded(plan)); self.plans[identifier] = plan
        return {"status": "configuration_preview", "plan_id": identifier,
                "revision": current["revision"], "target_revision": plan["target_revision"], "changes": {"review_policy": {"before": current["values"]["review_policy"], "after": policy}}}

    def apply(self, data, authorization=None):
        self.require_enabled()
        identifier = data["plan_id"]; plan = self.plans.get(identifier)
        if not plan:
            raise ValueError("Unknown or expired Settings preview; review again")
        self.authority.outcome(identifier, {"status": "unknown", **plan})
        with self.review_helpers() as (_guard, _associations, model):
            result = model.set_contributor_policy(self.root, plan["expected_revision"], plan["policy"], plan["reference"],
                                                  authorize=authorization or self.require_enabled)
        self.authority.outcome(identifier, {"status": "applied", "revision": result["revision"]})
        self.plans.clear()
        return {"status": "applied", "revision": result["revision"]}

    def reconcile(self, data):
        self.require_enabled()
        result = self.authority.outcome(data["plan_id"])
        if not result or result["status"] in ("applied", "not_applied"):
            return result or {"status": "unknown"}
        current = self.read()
        if current["revision"] == result["target_revision"]:
            return {"status": "applied", "revision": current["revision"]}
        if current["revision"] == result["expected_revision"]:
            return {"status": "not_applied"}
        return {"status": "unknown"}  # Another owner change cannot prove this exact intent committed.

    def recover(self, *args, **kwargs):
        raise ValueError("Contributor Settings has no adopter configuration to recover")

    def browse(self, *args, **kwargs):
        raise ValueError("Contributor Settings has no adopter resources to browse")

    def board_discover(self, *args, **kwargs):
        raise ValueError("Contributor Settings has no adopter board to configure")

    def audit(self, *args, **kwargs):
        raise ValueError("Contributor Settings has no adopter audit scope")


class SettingsAccessError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def browser_origin(value):
    """An exact browser-machine loopback origin, including its actual port."""
    parsed = urlsplit(value)
    authority = "[::1]" if parsed.hostname == "::1" else parsed.hostname
    if parsed.port is not None:
        authority = str(authority) + ":" + str(parsed.port)
    if (parsed.scheme != "http" or parsed.hostname not in ("localhost", "127.0.0.1", "::1")
            or parsed.netloc != authority or parsed.port == 0 or parsed.path or parsed.query or parsed.fragment):
        raise ValueError("Expected an exact loopback browser origin")
    return value


class BrowserAuthority:
    """Project-private one-use handoffs and finite browser/editor capabilities.

    The HTTP caller never chooses a connection or receives its bootstrap. Only
    the native/config-writing process registers and mints through this object.
    A common configuration generation invalidates all listeners, even if none
    observed the disabled interval.
    """
    def __init__(self, settings):
        self.settings = settings
        self.directory = tx.private_dir(tx.directory(settings.root) / "settings")
        self.path = self.directory / "browser.json"

    @contextmanager
    def locked(self):
        import fcntl
        with tx.no_links(self.directory / "browser.lock").open("a+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if self.path.exists():
                tx.no_links(self.path)
                info = self.path.stat()
                if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
                    raise ValueError("Settings authorization state must remain private")
                value = json.loads(self.path.read_bytes())
            else:
                value = {"schema": 1, "project": self.settings.project, "host": socket.gethostname(),
                         **{key: {} for key in ("connections", "bootstraps", "owners", "editors", "outcomes")}}
            if value.get("schema") != 1 or value.get("project") != self.settings.project or value.get("host") != socket.gethostname():
                raise ValueError("Settings authorization belongs to another project")
            yield value
            tx.atomic(self.path, encoded(value))

    def register(self, identifier, origin, recovery_url, expires_at, *, local=False, entry_origin=None, forwarded_endpoint=None):
        self.settings.require_enabled()
        self.settings.write_access()
        browser_origin(origin)
        if entry_origin is not None:
            browser_origin(entry_origin)
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", identifier or ""):
            raise ValueError("A fixed private Settings connection identity is required")
        now = time.time()
        if not isinstance(expires_at, (float, int)) or not math.isfinite(expires_at) or not now < expires_at <= now + 8 * 60 * 60 + 2:
            raise ValueError("Settings connection lifetime must be at most eight hours")
        if recovery_url:
            route = urlsplit(recovery_url)
            browser_origin(route.scheme + "://" + route.netloc)
            if not route.path.startswith("/") or route.query or route.fragment:
                raise ValueError("Expected a fixed loopback Settings recovery endpoint")
        with self.locked() as state:
            previous = state["connections"].get(identifier)
            if previous and (previous["origin"] != origin or previous["expires_at"] < expires_at - 1):
                raise ValueError("A Settings connection cannot silently change origin or extend its lease")
            record = {"origin": origin, "recovery_url": recovery_url,
                "expires_at": expires_at, "local": bool(local), "entry_origins": list(dict.fromkeys([*((previous or {}).get("entry_origins", [])), *([entry_origin] if entry_origin else [])]))[-64:], "created_at": previous["created_at"] if previous else now}
            if forwarded_endpoint is not None:
                record["forwarded_endpoint"] = forwarded_endpoint
            state["connections"][identifier] = record
        return {"status": "registered", "project": self.settings.project, "origin": origin, "expires_at": expires_at}

    def connection(self, origin):
        browser_origin(origin)
        with self.locked() as state:
            matches = [(key, row) for key, row in state["connections"].items() if row["origin"] == origin]
            matches.sort(key=lambda pair: pair[1]["created_at"], reverse=True)
            if not matches:
                return None, None
            return matches[0]

    def recovery(self, origin):
        identifier, row = self.connection(origin)
        return {"url": row.get("recovery_url") if row else None,
                "state": "ready" if row and row["expires_at"] > time.time() else "unavailable"}

    def mint(self, identifier, origin):
        policy = self.settings.require_enabled()
        self.settings.write_access()
        browser_origin(origin)
        now = time.time()
        with self.locked() as state:
            connection = state["connections"].get(identifier)
            if not connection or connection["origin"] != origin or connection["expires_at"] <= now:
                raise SettingsAccessError("connection_unavailable", "The trusted Settings connection is unavailable")
            token = secrets.token_urlsafe(32)
            expiry = min(now + 90, connection["expires_at"])
            state["bootstraps"][sha(token.encode())] = {"origin": origin, "generation": policy["generation"],
                "expires_at": expiry, "connection": identifier, "context": self.settings.context,
                "owner_expires_at": min(now + 8 * 60 * 60, connection["expires_at"])}
            return token, expiry

    def exchange(self, token, origin):
        policy = self.settings.require_enabled()
        now = time.time()
        if not isinstance(token, str) or not token:
            raise SettingsAccessError("context_missing", "A private Settings browser handoff is required")
        with self.locked() as state:
            key = sha(token.encode()); row = state["bootstraps"].get(key)
            self._check(row, origin, policy, state, "context", now)
            if row.get("used"):
                raise SettingsAccessError("context_revoked", "This Settings handoff has already been used")
            row["used"] = True
            owner = secrets.token_urlsafe(32)
            owner_row = dict(row, expires_at=row["owner_expires_at"], used=False)
            state["owners"][sha(owner.encode())] = owner_row
            return {"status": "browser_context", "owner_capability": owner, "context": row["context"],
                    "project": self.settings.project, "expires_at": owner_row["expires_at"], "generation": policy["generation"]}

    def _check(self, row, origin, policy, state, kind, now):
        if row is None:
            raise SettingsAccessError(kind + "_missing", "The Settings browser context is unavailable")
        if row.get("origin") != origin or row.get("context", {}).get("project") != self.settings.project:
            raise SettingsAccessError("wrong_context", "This Settings context belongs to another project or browser origin")
        if row.get("revoked") or row.get("generation") != policy["generation"]:
            raise SettingsAccessError(kind + "_revoked", "This Settings authorization has been revoked")
        connection = state["connections"].get(row["connection"])
        if not connection or connection["origin"] != origin or connection["expires_at"] <= now:
            raise SettingsAccessError("connection_unavailable", "The trusted Settings connection is unavailable")
        if row["expires_at"] <= now:
            raise SettingsAccessError(kind + "_expired", "The Settings editing session has expired")

    def validate(self, token, origin, context, kind="editor"):
        policy = self.settings.require_enabled()
        with self.locked() as state:
            row = state["owners" if kind == "owner" else "editors"].get(sha(token.encode())) if isinstance(token, str) else None
            self._check(row, origin, policy, state, "context" if kind == "owner" else "editing", time.time())
            if row["context"] != context:
                raise SettingsAccessError("wrong_context", "The Settings request context does not match its credential")
            return dict(row)

    def enable(self, owner, origin, context, confirmed):
        if confirmed is not True:
            raise SettingsAccessError("confirmation_required", "Confirm editing for this project")
        policy = self.settings.require_enabled()
        with self.locked() as state:
            key = sha(owner.encode()) if isinstance(owner, str) else ""
            row = state["owners"].get(key)
            self._check(row, origin, policy, state, "context", time.time())
            if row["context"] != context:
                raise SettingsAccessError("wrong_context", "The Settings request context does not match its credential")
            editor = secrets.token_urlsafe(32); expiry = min(time.time() + 30 * 60, row["expires_at"])
            state["editors"][sha(editor.encode())] = dict(row, context=self.settings.context, expires_at=expiry, owner=key)
            return {"status": "editing_enabled", "capability": editor, "context": self.settings.context,
                    "project": self.settings.project, "expires_at": expiry, "generation": policy["generation"]}

    def clear(self, identifier):
        with self.locked() as state:
            state["connections"].pop(identifier, None)
            for group in ("bootstraps", "owners", "editors"):
                for row in state[group].values():
                    if row.get("connection") == identifier:
                        row["revoked"] = True
        return {"status": "cleared"}

    def revoke(self, token, owner=False):
        with tx.locked(self.settings.root):
            with self.locked() as state:
                key = sha(token.encode())
                row = state["owners" if owner else "editors"].get(key)
                if row:
                    row["revoked"] = True
                if owner:
                    for item in state["editors"].values():
                        if item.get("owner") == key:
                            item["revoked"] = True
        return {"status": "revoked"}

    def outcome(self, identifier, value=None):
        with self.locked() as state:
            if value is not None and state["outcomes"].get(identifier, {}).get("status") != "applied":
                state["outcomes"][identifier] = value
            return state["outcomes"].get(identifier)


class Handler(BaseHTTPRequestHandler):
    def request_origin(self, strict=False):
        hosts, origins = self.headers.get_all("Host", []), self.headers.get_all("Origin", [])
        if len(hosts) != 1 or len(origins) > 1:
            raise SettingsAccessError("wrong_context", "A single loopback Host and Origin are required")
        try:
            host_origin = browser_origin("http://" + hosts[0])
            if origins: browser_origin(origins[0])
        except ValueError as error:
            raise SettingsAccessError("wrong_context", str(error)) from error
        if origins:
            browser_origin(origins[0])
            if strict and origins[0] != host_origin:
                raise SettingsAccessError("wrong_context", "Settings requests must use their exact browser origin")
        target = self.requestline.split()[1]
        if not target.startswith("/") or target.startswith("//"):
            raise SettingsAccessError("wrong_context", "An origin-relative Settings route is required")
        return origins[0] if origins else host_origin

    def send(self, status, value, content_type="application/json; charset=utf-8"):
        raw = encoded(value) if content_type.startswith("application/json") else value
        connect = "'self'"
        try:
            recovery = self.server.settings.authority.recovery(self.request_origin())
            if recovery.get("url"):
                route = urlsplit(recovery["url"])
                connect += " " + browser_origin(route.scheme + "://" + route.netloc)
        except (OSError, ValueError, KeyError, TypeError):
            pass
        self.send_response(status)
        for key, val in {"Content-Type": content_type, "Content-Length": str(len(raw)), "Cache-Control": "no-store",
                         "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff",
                         "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src " + connect + "; base-uri 'none'; form-action 'none'; frame-ancestors 'self'"}.items():
            self.send_header(key, val)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def request_context(self):
        result = {}
        for key in ("project", "task", "session"):
            values = self.headers.get_all("X-FlightCheck-" + key.title(), [])
            if len(values) != 1:
                raise SettingsAccessError("wrong_context", "A matching Settings context is required")
            result[key] = values[0]
        return result

    def token(self):
        values = self.headers.get_all("Authorization", [])
        if len(values) != 1 or not values[0].startswith("Bearer "):
            raise SettingsAccessError("context_missing", "Enable editing for this project")
        return values[0][7:]

    def authorize(self, owner=False):
        origin = self.request_origin(); s = self.server.settings
        policy = s.require_enabled(); token = self.token(); context = self.request_context()
        if not owner and hmac.compare_digest(token, s.token):
            if context != s.context:
                raise SettingsAccessError("wrong_context", "The Settings capability belongs to another context")
            if s.legacy_generation != policy["generation"]:
                raise SettingsAccessError("editing_revoked", "The Settings capability was revoked by the project policy")
            if s.legacy_expires_at <= time.time():
                raise SettingsAccessError("editing_expired", "The Settings editing session has expired")
            return context
        s.authority.validate(token, self.request_origin(strict=True), context, "owner" if owner else "editor")
        return context

    def allowed(self, private=False):
        try:
            self.request_origin()
            if private:
                self.authorize()
            return True
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def unavailable(self, status, explanation):
        if self.command in ("GET", "HEAD") and urlsplit(self.path).path == self.server.route:
            if status == "browser_settings_disabled":
                text = ("Browser Settings is disabled for this contributor flight. Reopen Settings from verified source control after the owner re-enables browser access."
                        if isinstance(self.server.settings, ContributorSettings) else
                        "Browser Settings is disabled. Re-enable it using the documented configuration-file administration procedure.")
            else:
                text = "The trusted Settings context could not be verified. Reopen Settings from verified project control."
            body = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Settings unavailable</title></head><body><main><h1>Settings unavailable</h1><p>' + text + '</p><p><a href="../">Return to Status</a></p></main></body></html>').encode()
            self.send(403, body, "text/html; charset=utf-8")
        else:
            self.send(403, {"status": status, "error": explanation})

    def policy_gate(self):
        try:
            self.request_origin(); self.server.settings.require_enabled()
            return True
        except SettingsAccessError as error:
            self.unavailable(error.status, str(error))
        except (OSError, ValueError, KeyError, TypeError):
            self.unavailable("context_unavailable", "The project Settings configuration is unavailable")
        return False

    def metadata(self):
        s = self.server.settings; policy = s.require_enabled(); origin = self.request_origin(strict=True)
        return {"status": "editing_locked", "project": s.project, "project_name": s.root.name, "host": socket.gethostname(),
                "context": s.context, "browser_settings_enabled": True, "generation": policy["generation"],
                "recovery": s.authority.recovery(origin), "service_revision": SERVICE_REVISION}

    def do_GET(self):
        path = urlsplit(self.path).path; route = self.server.route
        try:
            self.request_origin()
            if getattr(self.server, "status_route", None) and path == self.server.status_route + "status.json":
                self.send(200, configuration_status(self.server.settings)); return
            if path == getattr(self.server, "status_route", None):
                try: enabled = self.server.settings.policy()["enabled"]
                except (OSError, ValueError, KeyError, TypeError): enabled = False
                navigation = '<nav class="surface-navigation" aria-label="Project navigation"><a class="surface-navigation-link" href="' + route + '">[ SETTINGS ]</a></nav>' if enabled else ''
                status_route = self.server.status_route
                body = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>FlightCheck · Project status</title><link rel="stylesheet" href="' + status_route + 'card.css"><link rel="stylesheet" href="' + status_route + 'shared.css"></head><body><main class="shell task-card"><header class="masthead"><div class="identity">FlightCheck / Status</div></header><section class="hero"><div><h1>Project status</h1><p class="summary">Persistent project settings apply at safe execution boundaries.</p></div></section>' + navigation + '</main></body></html>').encode()
                self.send(200, body, "text/html; charset=utf-8"); return
            status_assets = {getattr(self.server, "status_route", "") + name: name for name in ("card.css", "shared.css")}
            if path in status_assets:
                self.send(200, (self.server.assets / status_assets[path]).read_bytes(), "text/css; charset=utf-8"); return
            if not self.policy_gate(): return
            assets = {route: ("settings.html", "text/html; charset=utf-8"), **{route + name: (name, kind) for name, kind in (("settings.js", "text/javascript; charset=utf-8"), ("card.css", "text/css; charset=utf-8"), ("settings.css", "text/css; charset=utf-8"), ("shared.css", "text/css; charset=utf-8"))}}
            if path in assets:
                name, kind = assets[path]; self.send(200, (self.server.assets / name).read_bytes(), kind); return
            if path == route + "api/context":
                self.send(200, self.metadata()); return
            if path == route + "api/reconnect":
                recovery = self.server.settings.authority.recovery(self.request_origin())
                self.send(200, {"status": recovery["state"]}); return
            context = self.authorize()
            if path != route + "api/read":
                self.send(404, {"error": "Settings route not found"}); return
            self.send(200, {**self.server.settings.read(), "context": context, "service_revision": SERVICE_REVISION})
        except SettingsAccessError as error:
            self.send(403, {"status": error.status, "error": str(error)})
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.send(409, {"status": "conflict", "error": str(error)})

    do_HEAD = do_GET

    def do_POST(self):
        action = None
        route = self.server.route
        if not self.policy_gate(): return
        try:
            path = urlsplit(self.path).path
            if not path.startswith(route + "api/"):
                self.send(404, {"error": "Settings route not found"}); return
            if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) != 1:
                raise ValueError("Unsupported Settings request framing")
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 1024 * 1024:
                raise ValueError("Settings request size is invalid")
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict): raise ValueError("Settings request must be an object")
            action = path[len(route + "api/"):]; s = self.server.settings; origin = self.request_origin()
            if action in ("exchange", "enable", "renew", "reconnect"):
                origin = self.request_origin(strict=True)
            if action == "exchange":
                if set(data) != {"bootstrap"}: raise ValueError("Invalid Settings handoff request")
                self.send(200, s.authority.exchange(data["bootstrap"], origin)); return
            if action in ("enable", "renew"):
                self.authorize(owner=True)
                self.send(200, s.authority.enable(self.token(), origin, self.request_context(), data.get("confirmed"))); return
            if action == "reconnect":
                if data: raise ValueError("Settings recovery accepts only the fixed project intent")
                identifier, connection = s.authority.connection(origin)
                if not connection or not connection.get("local") or connection["expires_at"] <= time.time():
                    self.send(503, {"status": "connection_unavailable", "error": "The Settings opener is unavailable; this page cannot start a stopped connector"}); return
                with s.authority.locked() as state:
                    row = state["connections"][identifier]; now = time.time(); opens = [item for item in row.get("opens", []) if now - item < 300]
                    limited = bool(opens and (now - opens[-1] < 30 or len(opens) >= 3))
                    if not limited: row["opens"] = [*opens, now]
                if limited:
                    self.send(429, {"status": "rate_limited", "error": "A Settings opening is already in progress"}); return
                token, expiry = s.authority.mint(identifier, origin)
                import webbrowser
                private_url = origin + route + "#bootstrap=" + token
                opened = webbrowser.open(private_url)
                self.send(200 if opened else 503, {"status": "opened" if opened else "connection_unavailable"}); return
            self.authorize()
            actions = {"preview": lambda: s.preview(data), "apply": lambda: s.apply(data, authorization=self.authorize),
                       "reconcile": lambda: s.reconcile(data), "review-policy": lambda: s.revise_policy(data, self.authorize), "recover": lambda: s.recover(authorization=self.authorize), "browse": lambda: s.browse(data),
                       "board-discover": lambda: s.board_discover(data), "audit": lambda: s.audit(remote=data.get("remote", False)),
                       "revoke": lambda: s.authority.revoke(self.token())}
            if action not in actions: raise ValueError("Unsupported Settings action")
            self.send(200, actions[action]())
        except SettingsAccessError as error:
            self.send(403, {"status": error.status, "error": str(error)})
        except (OSError, ValueError, KeyError, TypeError) as error:
            uncertain = False
            if action == "apply":
                try:
                    outcome = self.server.settings.authority.outcome(data.get("plan_id"))
                    uncertain = bool(outcome and outcome["status"] != "not_applied")
                except (OSError, ValueError, KeyError, TypeError):
                    uncertain = True
            self.send(503 if uncertain else 409, {"status": "unknown" if uncertain else "conflict", "error": str(error)})

    def denied_method(self):
        if self.policy_gate(): self.send(405, {"error": "Unsupported Settings method"})
    do_PUT = do_DELETE = do_PATCH = denied_method

    def log_message(self, *args):
        pass  # Private credentials, plans and references never enter request logs.


def settings_service(engine, checkout, *args, **kwargs):
    checkout = Path(checkout).resolve(strict=True)
    if not (checkout / ".flightcheck/project.json").exists() and cli.contributor_checkout(engine, checkout):
        return ContributorSettings(engine, checkout, *args, **kwargs)
    return Settings(engine, checkout, *args, **kwargs)


def project_server(service, assets, port=0):
    """Reuse the existing private Handler for a project without a flight."""
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.settings = service
    server.assets = Path(assets)
    server.status_route = "/project/" + service.task + "/"
    server.route = server.status_route + "settings/"
    return server


def project_launch(engine, root, reference, registry=None):
    """Start/reuse the existing Settings HTTP surface in project-private state."""
    import fcntl
    service = settings_service(engine, root, registry=registry, reference=reference)
    state = tx.private_dir(tx.directory(service.root) / "settings")
    scope = "contributor" if isinstance(service, ContributorSettings) else "project"
    project_root = service.root
    if scope == "contributor" and Path(root).resolve() != project_root:
        # Keep a separate project Settings listener owned by retained source
        # control, never by a disposable flight checkout. A changed worker may
        # use its task Settings; a standalone source listener is reopened from
        # reviewed retained control after that version is available there.
        current = project_root / "src/flightcheck_cli"
        if not all((current / name).is_file() and Path(__file__).with_name(name).read_bytes() == (current / name).read_bytes()
                   for name in ("settings.py", "cli.py", "transaction.py", "source.py")):
            raise ValueError("Open separate contributor Settings from current verified source control; this worker's Settings version differs")
        root = project_root
        engine = cli.load_installer(root / "setup/install.py")
        service = ContributorSettings(engine, root, registry=registry, reference=reference)
    service.require_enabled(); service.write_access()
    binding_path, endpoint_path = state / "session.json", state / "endpoint.json"
    with (state / "launch.lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        binding = json.loads(tx.no_links(binding_path).read_bytes()) if binding_path.exists() else None
        endpoint = json.loads(tx.no_links(endpoint_path).read_bytes()) if endpoint_path.exists() else None
        def ready(binding, endpoint):
            if not binding or not endpoint or binding.get("scope") != scope or binding.get("root") != str(project_root):
                return False
            if stat.S_IMODE(binding_path.stat().st_mode) & 0o077:
                raise ValueError("Project settings session must remain private")
            service = settings_service(engine, root, registry=registry, reference=reference)
            service.task, service.session = binding["task"], binding["session"]
            service.context.update(task=service.task, session=service.session)
            service.legacy_generation = binding.get("generation", 0)
            service.legacy_expires_at = binding.get("expires_at", binding_path.stat().st_mtime + 30 * 60)
            headers = {"Authorization": "Bearer " + binding["token"], **{"X-FlightCheck-" + k.title(): v for k,v in service.context.items()}}
            connection = HTTPConnection("127.0.0.1", endpoint["port"], timeout=2)
            try:
                connection.request("GET", endpoint["route"] + "api/context")
                response = connection.getresponse(); data = json.loads(response.read())
                if response.status != 200 or not isinstance(data, dict) or data.get("project") != service.project: return False
                if data.get("service_revision") != SERVICE_REVISION:
                    return "outdated"
                return True
            except (OSError, ValueError, KeyError, HTTPException):
                return False
            finally:
                connection.close()
        health = ready(binding, endpoint)
        if health == "outdated":
            raise ValueError("Close the older authorized project Settings listener before reopening updated code")
        if not health:
            service = settings_service(engine, root, registry=registry, reference=reference)
            binding = {"schema": 1, "scope": scope, "root": str(service.root), "source_checkout": str(root), "task": service.task,
                       "session": service.session, "token": service.token, "reference": reference,
                       "registry": str(service.registry), "engine": str(Path(engine.__file__).resolve()),
                       "generation": service.policy()["generation"], "expires_at": service.legacy_expires_at}
            if binding_path.exists():
                tx.atomic(state / ("session-" + secrets.token_hex(8) + ".json"), binding_path.read_bytes())
            tx.atomic(binding_path, encoded(binding))
            endpoint_path.unlink(missing_ok=True)
            base = Path(engine.__file__).resolve().parent
            assets = base / "status-card" if base.name == ".flightcheck" else base.parent / "status-card"
            sys.path.insert(0, str(assets))
            from runtime_resources import Launch
            launch = Launch("project-settings", "project-settings", state)
            process = None
            try:
                with (state / "listener.log").open("ab") as log:
                    process = subprocess.Popen([sys.executable, "-B", str(engine.__file__), "settings", str(root),
                                      "--authorize-local-settings", reference, "--serve-project-binding", str(binding_path)],
                                     env=launch.environment, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                     start_new_session=True)
                for _ in range(50):
                    if endpoint_path.exists():
                        endpoint = json.loads(endpoint_path.read_bytes())
                        if ready(binding, endpoint): break
                    time.sleep(.1)
                else:
                    raise ValueError("Project Settings listener unavailable; inspect its private listener log")
            except BaseException as error:
                if process is not None:
                    if process.poll() is None:
                        process.terminate()
                        try:
                            process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()
                    launch.abandoned(process)
                elif isinstance(error, OSError):
                    launch.abandoned(None)
                raise
        fragment = "&".join(key + "=" + value for key,value in {"cap": binding["token"], "project": service.project,
                           "task": binding["task"], "session": binding["session"]}.items())
        return {"status": "project_settings", "host_preview_url": "http://127.0.0.1:" + str(endpoint["port"]) + endpoint["route"] + "#" + fragment,
                "project": service.project, "endpoint": str(endpoint_path), "browser_rendering": "unobserved"}


class CardRequest(Handler):
    """Use the existing task listener and its delivered browser route."""
    def __init__(self, request, service, route, assets):
        self.request = request
        self.server = SimpleNamespace(settings=service, route=route, assets=assets)

    def __getattr__(self, key):
        return getattr(self.request, key)

    def send_response(self, *args): return self.request.send_response(*args)
    def send_header(self, *args): return self.request.send_header(*args)
    def end_headers(self): return self.request.end_headers()


def verify_card_project(engine, root, status, task):
    """Bind a task transport to its canonical Git project, including workers.

    A linked checkout and its stable base share git-common-dir. Another clone
    with the same remote or friendly task name is still a different project.
    Read this private route on every request, including cached capabilities.
    """
    route_path = tx.no_links(status.parent / "reply-route.json")
    route = json.loads(route_path.read_bytes())
    snapshot = json.loads(tx.no_links(status).read_bytes())
    if route.get("task") != task or snapshot.get("task") != task or not route.get("checkout"):
        raise ValueError("Settings task lacks its matching project route")
    checkout = tx.no_links(Path(route["checkout"]).expanduser().absolute())
    common = lambda path: Path(engine.git(path, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve(strict=True)
    if common(checkout) != common(root):
        raise ValueError("Settings task transport belongs to another project repository")


def card_service(status, task, *, cached=None):
    path = status.parent / "settings-session.json"
    raw = tx.private_file_bytes(path)
    if raw is None:
        raise ValueError("No trusted Settings context is registered for this card")
    binding = json.loads(raw)
    if binding.get("task") != task:
        raise ValueError("Settings capability belongs to another task")
    engine = cli.load_installer(binding["engine"])
    root = Path(binding["root"])
    verify_card_project(engine, root, status, task)
    if cached is not None and cached[0] == sha(raw):
        service = cached[1]
    else:
        if binding.get("scope") == "contributor":
            source = Path(binding["source_checkout"])
            service = ContributorSettings(engine, source, task, binding["session"], binding.get("registry"), reference=binding["reference"])
            if service.root != root:
                raise ValueError("Contributor Settings project changed")
        else:
            service = Settings(engine, root, task, binding["session"], binding.get("registry"), reference=binding["reference"], project_scope=binding.get("scope") == "project")
        service.token = binding["token"]
        service.legacy_generation = binding.get("generation", 0)
        service.legacy_expires_at = binding.get("expires_at", path.stat().st_mtime + 30 * 60)
    service.verify_context()
    return sha(raw), service


def card_request(request, assets):
    """A private owner-only binding enables this exact task, never a snapshot."""
    task = request.server.task_route.removeprefix("/task/").rstrip("/")
    selected = card_service(request.server.task_file, task, cached=getattr(request.server, "settings_binding", None))
    request.server.settings_binding = selected
    return CardRequest(request, selected[1], request.server.task_route + "settings/", assets)


def prepare_route(engine, status, task, session, browser_observation=None):
    """Revalidate through #128's existing task lifecycle, not saved URL reuse."""
    recorded = json.loads((status.parent / "reply-route.json").read_bytes())
    if recorded.get("task") != task or not recorded.get("checkout"):
        raise ValueError("Settings route belongs to another task or lacks its checkout")
    base = Path(engine.__file__).resolve().parent
    assets = base / "status-card" if base.name == ".flightcheck" else base.parent / "status-card"
    sys.path.insert(0, str(assets))
    import reply
    args = SimpleNamespace(task=task, title=None, summary=None, details=None, verdict=None, verdict_candidate=None,
                           session=session, execution=recorded["execution"], user_url=None,
                           browser_observation=browser_observation, reconcile_route=False)
    result = reply.prepare(Path(recorded["checkout"]), status.parent.parent.parent, args)
    if result.get("task") != task:
        raise ValueError("Prepared route belongs to another task")
    return result


def ensure_settings_listener(engine, status, settings, route):
    """Refresh only a verified owned listener whose loaded Settings code is old."""
    if route.get("publication") != "verified":
        raise ValueError("The task listener is unavailable; restore it before opening Settings")
    observed = urlsplit(route["host_url"])
    if observed.hostname not in ("127.0.0.1", "localhost", "::1") or observed.scheme != "http":
        raise ValueError("Expected the supported task loopback listener")
    deadline = time.monotonic() + 15
    headers = {"Authorization": "Bearer " + settings.token,
               **{"X-FlightCheck-" + k.title(): v for k, v in settings.context.items()}}
    request = encoded([observed.hostname, observed.port, observed.path.rstrip("/") + "/settings/api/read", headers])
    # A socket timeout only bounds inactivity. Keep the authorization on
    # stdin and bound the elapsed time of the whole read-only probe.
    probe = """
import json
import sys
from http.client import HTTPConnection

host, port, path, headers = json.load(sys.stdin)
connection = HTTPConnection(host, port)
try:
    connection.request("GET", path, headers=headers)
    response = connection.getresponse()
    revision = json.load(response).get("service_revision") if response.status == 200 else None
    json.dump([response.status, revision], sys.stdout)
finally:
    connection.close()
"""
    timed_out = "Settings listener refresh timed out on the preserved task route"

    def current():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ValueError(timed_out)
        try:
            result = subprocess.run([sys.executable, "-I", "-B", "-c", probe], input=request,
                                    capture_output=True, timeout=remaining)
        except subprocess.TimeoutExpired as error:
            raise ValueError(timed_out) from error
        if time.monotonic() >= deadline:
            raise ValueError(timed_out)
        if result.returncode:
            raise ValueError("Settings listener probe failed on the preserved task route")
        code, revision = json.loads(result.stdout)
        if code == 404:
            return False
        if code != 200:
            raise ValueError("Settings configuration is unavailable; reconcile its reported conflict before opening it")
        return revision == SERVICE_REVISION
    if current():
        return
    base = Path(engine.__file__).resolve().parent
    assets = base / "status-card" if base.name == ".flightcheck" else base.parent / "status-card"
    sys.path.insert(0, str(assets))
    import fcntl, maintainer
    endpoint_path = status.parent / "endpoint.json"

    def read_snapshot():
        with status.open("rb") as stream:
            info = os.fstat(stream.fileno())
            return stream.read(), (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns)

    with (status.parent / "listener.lock").open("a") as lock:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ValueError("Settings listener refresh timed out waiting for the recorded listener")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                time.sleep(min(0.05, remaining))
        before = read_snapshot()
        endpoint = maintainer.read_json(endpoint_path)
        data = json.loads(before[0])
        changed = "Task listener changed; prepare the exact Settings session again"
        if endpoint.get("port") != observed.port or data.get("task") != settings.task or data.get("candidate") != route.get("candidate"):
            raise ValueError(changed)
        def confirm():
            return (maintainer.read_json(endpoint_path) == endpoint
                    and read_snapshot() == before
                    and time.monotonic() < deadline)

        def commit_endpoint(replacement):
            with maintainer.publication_lock(status.parent, immediate=True) as acquired:
                if not acquired or not confirm():
                    raise ValueError(changed)
                maintainer.write_json(endpoint_path, replacement)

        if not current():
            # The stop helper runs confirm under the publication lock, after
            # inspecting process ownership and immediately before any signal.
            if not maintainer.stop_outdated_listener(status, data, endpoint, confirm=confirm, deadline=deadline):
                raise ValueError(changed)
            if not confirm():
                raise ValueError(changed)
            endpoint = maintainer.start_listener(status, data, endpoint["port"], deadline=deadline,
                                                 commit_endpoint=commit_endpoint)
        if not current():
            raise ValueError("Current Settings handler is unavailable on the preserved task route")
        with maintainer.publication_lock(status.parent, immediate=True) as acquired:
            if not acquired or not confirm():
                raise ValueError(changed)



def configuration_status(service):
    """Passive ordinary Status readback; never grants Settings access.

    A protected preview identifies the exact proposed canonical bytes. Status
    may confirm those bytes only after the shared transaction has completed and
    both configuration and installed integrity verify under that same lock.
    Unknown/pending state publishes no committed revision or draft/plan data.
    """
    result = {"project": service.project, "configuration_revision": None,
              "configuration_pending": None, "browser_settings_enabled": False}
    try:
        if isinstance(service, ContributorSettings):
            policy = service.policy()
            with service.review_helpers() as (_guard, _associations, model):
                current = model.contributor_policy_state(service.root)
            return {**result, "configuration_revision": current["revision"], "configuration_pending": False,
                    "browser_settings_enabled": policy["enabled"], "card_theme": "system"}
        service.verify_context()
        with tx.locked(service.root):
            result["configuration_pending"] = bool(tx.pending(service.root))
            result["browser_settings_enabled"] = service.policy()["enabled"]
            if result["configuration_pending"]:
                return result
            cli.configuration_integrity(service.engine, service.root)
            current = cli.configuration_model(service.engine, service.root).snapshot(service.root)
            result["configuration_revision"] = current["revision"]
            result["card_theme"] = current["values"].get("card_theme", "system")
    except (OSError, ValueError, KeyError, TypeError):
        # Fail closed for completion even if an interrupted/unavailable source
        # can still render the independent read-only Status surface.
        result["configuration_revision"] = None
    return result


def project_settings_endpoint(service):
    """Observe the exact worker listener identity on its private advertised route."""
    directory = tx.directory(service.root, create=False) / "settings"
    raw = tx.private_file_bytes(directory / "endpoint.json")
    if raw is None:
        return None
    endpoint = json.loads(raw)
    task = "project-" + service.project[:16]
    route, port = endpoint["route"], endpoint["port"]
    if (endpoint.get("project") != service.project or route != "/project/" + task + "/settings/"
            or type(port) is not int or not 0 < port < 65536):
        raise ValueError("Project Settings listener identity differs")
    connection = HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        connection.request("GET", route + "api/context")
        response = connection.getresponse()
        length = int(response.getheader("Content-Length") or 0)
        if response.status != 200 or not 0 < length <= 1024 * 1024:
            return None
        body = response.read(length)
        if len(body) != length:
            return None
        observed = json.loads(body)
        if not isinstance(observed, dict):
            return None
        context = observed.get("context")
        if (observed.get("project") != service.project or observed.get("service_revision") != SERVICE_REVISION
                or not isinstance(context, dict) or context.get("project") != service.project
                or context.get("task") != task or not isinstance(context.get("session"), str) or not context["session"]):
            return None
        return {"url": "http://127.0.0.1:" + str(port) + route, "project": service.project,
                "task": task, "session": context["session"], "service_revision": SERVICE_REVISION}
    except (OSError, ValueError, HTTPException):
        return None
    finally:
        connection.close()


def policy_projection(root, origin=None, card_status=None):
    """Project policy and a verified navigation route are distinct observations."""
    root = Path(root).resolve()
    unavailable = {"browser_settings_enabled": False,
                   "settings_unavailable_reason": "Settings connection unavailable. Reopen Settings from verified project control."}
    try:
        if card_status is not None:
            status = Path(card_status)
            task = json.loads(tx.no_links(status).read_bytes())["task"]
            try:
                _, bound = card_service(status, task)
            except (OSError, ValueError, KeyError, TypeError):
                bound = None
        else:
            bound = None
        if (root / ".flightcheck/project.json").exists():
            engine = card_engine(root)
            service = Settings(engine, root, reference="Read-only browser Settings policy")
        elif isinstance(bound, ContributorSettings):
            service = bound
        elif card_status is not None and Path(__file__).resolve().parents[2] == root and (root / "setup/install.py").is_file():
            engine = cli.load_installer(root / "setup/install.py")
            service = ContributorSettings(engine, root, task, reference="Read-only contributor Settings policy")
            verify_card_project(engine, service.root, status, task)
        else:
            return unavailable
        result = configuration_status(service)
        if not result["browser_settings_enabled"]:
            if result["configuration_revision"] is None:
                result.update(unavailable)
            return result  # An explicit disabled browser policy hides navigation.
        try:
            if origin and (bound is not None or not isinstance(service, ContributorSettings)):
                browser_origin(origin)
                if isinstance(bound, ContributorSettings):
                    # Local source Settings can be served by the verified exact task
                    # listener. Its browser registration is scoped to this origin.
                    _, connection = bound.authority.connection(origin)
                    task_route = "/task/" + task + "/settings/"
                    if (connection and connection.get("local") is True and connection["expires_at"] > time.time()
                            and connection.get("recovery_url") == origin + task_route + "api/reconnect"):
                        result["browser_settings_url"] = origin + task_route
                        return result
                with service.authority.locked() as state:
                    connections = [row for row in state["connections"].values() if origin in row.get("entry_origins", []) and row["expires_at"] > time.time()]
                if connections:
                    endpoint = project_settings_endpoint(service)
                    if endpoint:
                        parsed = urlsplit(endpoint["url"])
                        worker_origin = parsed.scheme + "://" + parsed.netloc
                        # A local lease can navigate only to the exact verified
                        # listener. A distinct browser origin requires the
                        # current worker identity attested by its trusted SSH
                        # connector after probing the browser-side forward.
                        verified = [row for row in connections if (
                            row.get("local") is True and row.get("origin") == worker_origin
                            and row.get("recovery_url") == endpoint["url"] + "api/reconnect"
                        ) or (row.get("local") is False and row.get("forwarded_endpoint") == endpoint)]
                        if verified:
                            connection = max(verified, key=lambda row: row["created_at"])
                            result["browser_settings_url"] = browser_origin(connection["origin"]) + parsed.path
                            return result
        except (OSError, ValueError, KeyError, TypeError, HTTPException):
            # A missing/corrupt editing context cannot erase a canonical theme
            # and revision already verified independently of that context.
            result.update(unavailable)
            result.pop("browser_settings_url", None)
            return result
        result["settings_unavailable_reason"] = unavailable["settings_unavailable_reason"]
        return result
    except (OSError, ValueError, KeyError, TypeError):
        return unavailable


def card_engine(root):
    state_path = tx.no_links(root / ".flightcheck/installation.json")
    state = json.loads(state_path.read_bytes())
    path = tx.no_links(root / ".flightcheck/install.py")
    record = state.get("files", {}).get(".flightcheck/install.py")
    if not record or sha(path.read_bytes()) != record["sha256"]:
        raise ValueError("Installed Settings engine is unavailable or modified")
    return cli.load_installer(path)


def prepare_card_settings(checkout, directory, execution, browser_url=None):
    """Native caller hook: bind only a verified project or exact source flight."""
    root = Path(checkout).resolve()
    snapshot = json.loads(tx.no_links(directory / "status.json").read_bytes())
    task = snapshot["task"]
    if not (root / ".flightcheck/project.json").is_file():
        source = root / "setup/install.py"
        if Path(__file__).resolve().parents[2] != root or not source.is_file():
            return None
        engine = cli.load_installer(source)
        if not cli.contributor_checkout(engine, root):
            return None
        service = ContributorSettings(engine, root, task, reference="Trusted maintainer review Settings launch")
        verify_card_project(engine, service.root, directory / "status.json", task)
        scope = "contributor"
    else:
        engine = card_engine(root)
        service = Settings(engine, root, reference="Trusted configured project Settings launch")
        scope = "project"
    service.require_enabled(); service.write_access()
    binding = {"schema": 1, "scope": scope, "root": str(service.root), "source_checkout": str(root), "task": task,
               "session": service.session, "reference": service.reference,
               "registry": str(service.registry), "engine": str(Path(engine.__file__).resolve()),
               "token": service.token, "generation": service.policy()["generation"],
               "expires_at": service.legacy_expires_at}
    path = directory / "settings-session.json"
    if path.exists():
        previous = json.loads(tx.private_file_bytes(path))
        if previous.get("root") != str(service.root) or previous.get("task") != task:
            raise ValueError("Settings transport belongs to another project")
        # Never replace an existing explicitly authorized legacy/task scope.
        binding = previous
    else:
        tx.atomic(path, encoded(binding))
    if execution == "local" and binding.get("scope") == "contributor":
        # This exact local task can use its already verified card listener.
        route = json.loads(tx.no_links(directory / "reply-route.json").read_bytes())
        exact = urlsplit(browser_url or route["host_url"])
        origin = browser_origin(exact.scheme + "://" + exact.netloc)
        task_route = "/task/" + task + "/"
        if exact.path != task_route or route.get("task") != task:
            raise ValueError("Contributor Settings navigation belongs to another task")
        identifier, existing = service.authority.connection(origin)
        recovery = origin + task_route + "settings/api/reconnect"
        if not existing or existing["expires_at"] <= time.time() or existing.get("recovery_url") != recovery:
            identifier, expiry = "local-" + secrets.token_hex(12), time.time() + 8 * 60 * 60
        else:
            expiry = existing["expires_at"]
        service.authority.register(identifier, origin, recovery, expiry, local=True)
    elif execution == "local" and browser_url and binding.get("scope") == "project":
        exact = urlsplit(browser_url); entry_origin = browser_origin(exact.scheme + "://" + exact.netloc)
        launched = project_launch(engine, root, service.reference, service.registry)
        target = urlsplit(launched["host_preview_url"])
        origin = browser_origin(target.scheme + "://" + target.netloc)
        identifier, existing = service.authority.connection(origin)
        if not existing or existing["expires_at"] <= time.time():
            identifier = "local-" + secrets.token_hex(12)
            expiry = time.time() + 8 * 60 * 60
        else:
            expiry = existing["expires_at"]
        service.authority.register(identifier, origin, origin + target.path + "api/reconnect", expiry,
                                   local=True, entry_origin=entry_origin)
    return {"status": "available", "project": service.project}


def connector_action(engine, root, action, origin=None, recovery_url=None, identifier=None, expires_at=None,
                     observe_only=False, identity_only=False, entry_origin=None, forwarded_endpoint=None):
    service = settings_service(engine, root, reference="Trusted project Settings connection")
    identity = {"host": socket.gethostname(), "repository": str(Path(service.repository).resolve())}
    if action == "clear":
        return service.authority.clear(identifier)
    service.require_enabled()
    service.write_access(probe_directory=not observe_only)
    state = tx.directory(service.root, create=not observe_only) / "settings"
    endpoint_file = state / "endpoint.json"
    if action == "prepare":
        if not observe_only:
            project_launch(engine, root, service.reference)
        endpoint = json.loads(tx.no_links(endpoint_file).read_bytes()) if endpoint_file.exists() else None
        verified = project_settings_endpoint(service) if endpoint and not observe_only else None
        if not observe_only and verified is None:
            raise ValueError("The project Settings listener could not be verified")
        return {"status": "available", "project": service.project,
                "host_url": "http://127.0.0.1:" + str(endpoint["port"]) + endpoint["route"] if endpoint else None,
                "context": service.context, "connection_identity": identity, "service_revision": SERVICE_REVISION,
                "endpoint_identity": verified}
    if not origin:
        raise ValueError("The trusted connector must select its exact browser origin")
    if action == "register":
        verified = None
        if forwarded_endpoint is not None:
            verified = project_settings_endpoint(service)
            if verified is None or forwarded_endpoint != verified:
                raise ValueError("The verified worker Settings endpoint changed; reconnect the existing forward")
        return service.authority.register(identifier, origin, recovery_url, expires_at,
                                          entry_origin=entry_origin, forwarded_endpoint=verified)
    if action == "mint":
        if not endpoint_file.exists():
            raise ValueError("The project Settings service is unavailable")
        endpoint = json.loads(tx.no_links(endpoint_file).read_bytes())
        token, expiry = service.authority.mint(identifier, origin)
        return {"status": "browser_bootstrap", "private_url": origin + endpoint["route"] + "#bootstrap=" + token,
                "project": service.project, "origin": origin, "expires_at": expiry}
    raise ValueError("Unsupported Settings connector operation")


def main(argv, engine):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", nargs="?", default=".")
    parser.add_argument("--task", help="Optional legacy task-card transport")
    parser.add_argument("--session", help="Optional legacy task-card session")
    parser.add_argument("--authorize-local-settings", metavar="OWNER_REFERENCE")
    parser.add_argument("--registry")
    parser.add_argument("--card-status", type=Path, help="Optional existing private task transport")
    parser.add_argument("--project-scope", action="store_true", help="Explicit project editing authorization on an existing task transport")
    parser.add_argument("--serve-project-binding", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--browser-observation", type=Path, help="Existing fresh supported browser observation for this exact connection")
    parser.add_argument("--connector-action", choices=("prepare", "register", "mint", "clear"), help=argparse.SUPPRESS)
    parser.add_argument("--browser-origin", help=argparse.SUPPRESS)
    parser.add_argument("--recovery-url", help=argparse.SUPPRESS)
    parser.add_argument("--connection-id", help=argparse.SUPPRESS)
    parser.add_argument("--lease-expires", type=float, help=argparse.SUPPRESS)
    parser.add_argument("--open-browser", action="store_true", help="Open Settings on this browser machine using verified project context")
    args = parser.parse_args(argv)
    root = cli.target(engine, args.target)
    if args.connector_action:
        data = json.loads(sys.stdin.read() or "{}") if not sys.stdin.isatty() else {}
        result = connector_action(engine, root, args.connector_action,
            origin=args.browser_origin or data.get("origin"), recovery_url=args.recovery_url or data.get("recovery_url"),
            identifier=args.connection_id or data.get("connection_id"), expires_at=args.lease_expires or data.get("lease_expires"),
            observe_only=data.get("observe_only") is True, identity_only=data.get("identity_only") is True,
            entry_origin=data.get("entry_origin"), forwarded_endpoint=data.get("forwarded_endpoint"))
        print(json.dumps(result))  # Internal authenticated SSH capture, never a public card/log.
        return 0
    if not args.authorize_local_settings:
        args.authorize_local_settings = "Trusted configured project Settings launch"
    initial = settings_service(engine, root, reference=args.authorize_local_settings)
    initial.require_enabled(); initial.write_access()
    if args.serve_project_binding:
        path = tx.no_links(args.serve_project_binding)
        if path.stat().st_uid != os.geteuid() or stat.S_IMODE(path.stat().st_mode) & 0o077:
            raise ValueError("Private project session required")
        binding = json.loads(path.read_bytes())
        if binding["root"] != str(initial.root) or binding.get("scope") != ("contributor" if isinstance(initial, ContributorSettings) else "project"):
            raise ValueError("Project session belongs to another authorization scope")
        service = (ContributorSettings(engine, root, binding["task"], binding["session"], binding.get("registry"),
                                       reference=binding["reference"], standalone=True)
                   if isinstance(initial, ContributorSettings) else
                   Settings(engine, root, binding["task"], binding["session"], binding.get("registry"), reference=binding["reference"], project_scope=True))
        service.token = binding["token"]
        service.legacy_generation = binding.get("generation", 0)
        service.legacy_expires_at = binding.get("expires_at", path.stat().st_mtime + 30 * 60)
        base = Path(engine.__file__).resolve().parent
        assets = base / "status-card" if base.name == ".flightcheck" else base.parent / "status-card"
        sys.path.insert(0, str(assets))
        from runtime_resources import Runtime
        with project_server(service, assets) as server:
            # Project Settings has separate project ownership and is never
            # selected as a flight task listener. Qualification can still
            # dispose of its explicitly isolated project fixture.
            resource = Runtime("project-settings", "project-settings", path.parent,
                               port=server.server_port, checkout=root)
            tx.atomic(path.parent / "endpoint.json", encoded({"pid": os.getpid(), "port": server.server_port, "route": server.route, "project": service.project}))
            server.timeout = .2
            while not resource.stop_requested():
                server.handle_request()
        return 0
    if not args.card_status:
        launched = project_launch(engine, root, args.authorize_local_settings, args.registry)
        if args.open_browser:
            url = urlsplit(launched["host_preview_url"]); origin = browser_origin(url.scheme + "://" + url.netloc)
            identifier = "local-" + secrets.token_hex(12)
            initial.authority.register(identifier, origin, origin + url.path + "api/reconnect", time.time() + 8 * 60 * 60, local=True)
            token, expiry = initial.authority.mint(identifier, origin)
            import webbrowser
            opened = webbrowser.open(origin + url.path + "#bootstrap=" + token)
            print(json.dumps({"status": "opening_requested" if opened else "connection_unavailable", "project": initial.project}))
        else:
            print(json.dumps(launched))  # Explicit advanced launcher retains its private URL behavior.
        return 0
    if not args.task or not args.session:
        raise ValueError("Legacy task transport needs its matching task and session; omit it for project Settings")
    if not args.task.replace("-", "").replace("_", "").isalnum():
        raise ValueError("Invalid task identifier")
    settings = settings_service(engine, root, args.task, args.session, args.registry, reference=args.authorize_local_settings, project_scope=args.project_scope or isinstance(initial, ContributorSettings))
    status = tx.no_links(args.card_status.expanduser().absolute())
    tx.private_dir(status.parent, create=False)
    snapshot = json.loads(status.read_bytes())
    if snapshot.get("task") != args.task:
        raise ValueError("Settings must use the exact task card")
    verify_card_project(engine, root, status, args.task)
    binding = {"schema": 1, "scope": "contributor" if isinstance(settings, ContributorSettings) else "project" if args.project_scope else "task", "task": args.task, "root": str(settings.root), "source_checkout": str(root), "session": args.session,
               "registry": str(settings.registry) if settings.registry else None, "reference": args.authorize_local_settings,
               "engine": str(Path(engine.__file__).resolve()), "token": settings.token,
               "generation": settings.policy()["generation"], "expires_at": settings.legacy_expires_at}
    tx.atomic(status.parent / "settings-session.json", encoded(binding))
    fragment = "&".join(k + "=" + v for k, v in {"cap": settings.token, **settings.context}.items())
    route = prepare_route(engine, status, args.task, args.session, args.browser_observation)
    ensure_settings_listener(engine, status, settings, route)
    url = route.get("user_url") if route.get("status") == "published" else None
    if not url:
        # This result is private local output, never card publication. The host
        # target is only for a supported native-preview request, not a client URL.
        print(json.dumps({"status": "browser_route_unavailable", "task": args.task, "candidate": route.get("candidate"),
                          "host_preview_url": route["host_url"].rstrip("/") + "/settings/#" + fragment if route.get("publication") == "verified" else None,
                          "guidance": route.get("guidance")}))
        return 1
    print(url.rstrip("/") + "/settings/#" + fragment)
    return 0
