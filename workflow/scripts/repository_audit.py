"""Explicit read-only branch/worktree audit; recommendations grant no authority.

The audit observes metadata. It does not start a flight, create a Registry, fetch
objects, prune refs, run configured checks, or invoke native client actions.
Keep its output private: locations and recorded session associations are local
operational information, even though file contents and credentials are omitted.
"""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time
from urllib.parse import unquote, urlsplit

from flight_associations import AssociationError, Registry, retained_artifacts, reservation_conflicts, validate_record
from project_config import PRIVATE_FILES

COMMAND_SECONDS = 10
AUDIT_SECONDS = 120
MAX_OUTPUT = 8 * 1024 * 1024
MAX_REFS = 10000
MAX_ARTIFACTS = 20000
MAX_WORKTREES = 1000
MAX_REMOTE_ENDPOINTS = 50
MAX_PATHS = 5000
_READ_COMMANDS = {"rev-parse", "symbolic-ref", "worktree", "status", "ls-files",
                  "for-each-ref", "rev-list", "merge-base", "cat-file", "config",
                  "remote", "ls-remote"}
_OID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?\Z")
_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")


class AuditUnavailable(ValueError):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat()


def _ssh_command():
    """Ignore SSH configuration and disable its state-changing conveniences."""
    binary = Path("/usr/bin/ssh")
    if not binary.is_file():
        return None
    known = str(Path.home() / ".ssh/known_hosts")
    options = [str(binary), "-F", "/dev/null", "-o", "BatchMode=yes", "-o",
               "StrictHostKeyChecking=yes", "-o", "UpdateHostKeys=no", "-o",
               "ControlMaster=no", "-o", "ControlPath=none", "-o",
               "ControlPersist=no", "-o", "PermitLocalCommand=no", "-o",
               "ProxyCommand=none", "-o", "ProxyJump=none", "-o",
               "ForwardAgent=no", "-o", "AddKeysToAgent=no", "-o",
               "IdentitiesOnly=yes", "-o", "GSSAPIAuthentication=no", "-o",
               "UserKnownHostsFile=" + known]
    return " ".join(shlex.quote(item) for item in options)


def _environment():
    env = dict(os.environ)
    for name in list(env):
        if (name in {"GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
                     "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
                     "GIT_NAMESPACE", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT",
                     "GIT_SSH", "GIT_SSH_COMMAND", "GIT_EXTERNAL_DIFF", "GIT_DIFF_OPTS",
                     "GIT_CURL_VERBOSE", "GIT_PROXY_COMMAND", "GIT_SSH_VARIANT",
                     "GIT_ASKPASS", "SSH_ASKPASS"}
                or name.startswith(("GIT_TRACE", "GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))):
            env.pop(name, None)
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null",
               GIT_ALLOW_PROTOCOL="https:ssh:file", GIT_NO_REPLACE_OBJECTS="1",
               GIT_NO_LAZY_FETCH="1",
               GIT_GRAFT_FILE="/dev/null", GIT_ASKPASS="/usr/bin/false",
               SSH_ASKPASS="/usr/bin/false", SSH_ASKPASS_REQUIRE="never",
               PYTHONDONTWRITEBYTECODE="1")
    # These also constrain the shared read-only policy/integration subprocesses.
    settings = [("core.fsmonitor", "false"), ("core.untrackedCache", "false"),
                ("core.preloadIndex", "false"), ("gc.auto", "0"),
                ("maintenance.auto", "false"), ("credential.helper", ""),
                ("credential.interactive", "false"), ("core.askPass", "/usr/bin/false"),
                ("http.extraHeader", ""), ("http.cookieFile", ""),
                ("http.saveCookies", "false"), ("protocol.ext.allow", "never"),
                ("protocol.allow", "never"), ("protocol.https.allow", "always"),
                ("protocol.ssh.allow", "always"), ("protocol.file.allow", "always"),
                ("submodule.recurse", "false")]
    ssh = _ssh_command()
    if ssh:
        settings.append(("core.sshCommand", ssh))
    env["GIT_CONFIG_COUNT"] = str(len(settings))
    for number, (key, value) in enumerate(settings):
        env["GIT_CONFIG_KEY_" + str(number)] = key
        env["GIT_CONFIG_VALUE_" + str(number)] = value
    return env


class _Reader:
    def __init__(self):
        self.deadline = time.monotonic() + AUDIT_SECONDS
        self.env = _environment()
        self.commands = {}
        self.limits = []

    def run(self, argv, label, *, seconds=COMMAND_SECONDS, allow_failure=False):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise AuditUnavailable("Audit observation deadline exhausted")
        self.commands[label] = self.commands.get(label, 0) + 1
        try:
            result = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True,
                                    env=self.env, timeout=min(seconds, remaining))
        except (OSError, subprocess.SubprocessError) as error:
            raise AuditUnavailable(label + " unavailable (" + type(error).__name__ + ")") from error
        if len(result.stdout) + len(result.stderr) > MAX_OUTPUT:
            raise AuditUnavailable(label + " exceeds bounded output coverage")
        if result.returncode and not allow_failure:
            # Transport stderr can contain private URLs or credentials.
            raise AuditUnavailable(label + " unavailable (exit " + str(result.returncode) + ")")
        return result

    def git(self, checkout, *args, allow_failure=False):
        if not args or args[0] not in _READ_COMMANDS:
            raise AuditUnavailable("Non-read-only Git command refused")
        if args[0] == "worktree" and tuple(args[1:]) != ("list", "--porcelain", "-z"):
            raise AuditUnavailable("Only worktree listing is permitted")
        if args[0] == "remote" and (len(args) < 2 or args[1] != "get-url"):
            raise AuditUnavailable("Only remote URL observation is permitted")
        if args[0] == "config" and not any(flag in args for flag in ("--get-regexp", "--get-all")):
            raise AuditUnavailable("Only configuration queries are permitted")
        if args[0] == "cat-file" and (len(args) < 2 or args[1] not in ("-e", "-t")):
            raise AuditUnavailable("File-content reads are outside metadata audit")
        return self.run(["git", "--no-optional-locks", "--no-replace-objects",
                         "-c", "core.fsmonitor=false", "-C", "/" if args[0] == "ls-remote" else str(checkout), *args],
                        "git " + args[0], allow_failure=allow_failure)

    def text(self, checkout, *args, allow_failure=False):
        return os.fsdecode(self.git(checkout, *args, allow_failure=allow_failure).stdout).rstrip("\n")

    def limit(self, values, maximum, label):
        if len(values) > maximum:
            self.limits.append(label + " truncated: observed " + str(len(values))
                               + ", reported " + str(maximum))
        return values[:maximum]


def _unknown(reason):
    return {"verified": False, "status": "unavailable", "blockers": [reason],
            "coverage": "No objects fetched and no missing evidence invented"}


def _ref_oid(reader, root, ref):
    result = reader.git(root, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}",
                        allow_failure=True)
    value = os.fsdecode(result.stdout).strip()
    return value if result.returncode == 0 and _OID.fullmatch(value) else None


def _object_available(reader, root, oid):
    if not isinstance(oid, str) or not _OID.fullmatch(oid):
        return False
    return reader.git(root, "cat-file", "-e", oid + "^{commit}", allow_failure=True).returncode == 0


def _count(reader, root, left, right):
    a, b = _ref_oid(reader, root, left), _ref_oid(reader, root, right)
    if not a or not b:
        return {"available": False, "reason": "Comparison object unavailable locally; no fetch"}
    value = reader.text(root, "rev-list", "--count", a + ".." + b, "--")
    return {"available": True, "count": int(value), "basis": "locally available object graph"}


def _worktrees(reader, root):
    raw = reader.git(root, "worktree", "list", "--porcelain", "-z").stdout
    rows, row = [], {}
    for entry in raw.split(b"\0"):
        if not entry:
            if row:
                rows.append(row)
                row = {}
            continue
        key, _, value = os.fsdecode(entry).partition(" ")
        if key == "worktree":
            row["path"] = str(Path(value).resolve())
        elif key == "HEAD":
            row["oid"] = value
        elif key == "branch":
            row["ref"] = value
        elif key in ("locked", "prunable", "bare", "detached"):
            row[key] = value or True
    if row:
        rows.append(row)
    return reader.limit(rows, MAX_WORKTREES, "Worktree enumeration")


def _worktree_state(reader, path, common):
    if not Path(path).is_dir():
        return {"available": False, "reason": "Checkout path absent; native recovery/disposition must be reconciled"}
    observed = Path(reader.text(path, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
    top = Path(reader.text(path, "rev-parse", "--show-toplevel")).resolve()
    if str(observed) != common or str(top) != str(Path(path).resolve()):
        return {"available": False, "reason": "Checkout/common repository identity mismatch"}
    result = reader.git(path, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored=matching")
    tracked, untracked, ignored = [], [], []
    entries = result.stdout.split(b"\0")
    index = 0
    while index < len(entries):
        raw = entries[index]
        index += 1
        if not raw:
            continue
        code, name = raw[:2], os.fsdecode(raw[3:])
        (untracked if code == b"??" else ignored if code == b"!!" else tracked).append(name)
        if b"R" in code or b"C" in code:
            index += 1
    private = [name for name in PRIVATE_FILES if (Path(path) / name).exists()]
    return {"available": True, "dirty": bool(tracked),
            "tracked_changes": reader.limit(tracked, MAX_PATHS, "Tracked checkout paths"),
            "untracked": reader.limit(untracked, MAX_PATHS, "Untracked checkout paths"),
            "untracked_count": len(untracked), "ignored_count": len(ignored),
            "ignored": reader.limit(ignored, MAX_PATHS, "Ignored checkout entries"),
            "ignored_count_kind": "Git-reported entries; ignored directories may be collapsed",
            "ignored_preservation": "unknown" if ignored else "no ignored entries reported",
            "private_data_count": len(private), "known_private_paths": private,
            "metadata_only": True, "truncated": max(len(tracked), len(untracked), len(ignored)) > MAX_PATHS}


def _refs(reader, root):
    output = reader.text(root, "for-each-ref", "--count=" + str(MAX_REFS + 1),
                         "--format=%(refname)%00%(objectname)%00%(upstream)%00%(symref)",
                         "refs/heads/", "refs/remotes/")
    values = []
    for line in output.splitlines():
        fields = line.split("\0")
        if len(fields) != 4 or not _OID.fullmatch(fields[1]):
            raise AuditUnavailable("Malformed local ref metadata")
        values.append({"ref": fields[0], "oid": fields[1], "upstream": fields[2] or None,
                       "symbolic_target": fields[3] or None})
    return reader.limit(values, MAX_REFS, "Local ref enumeration")


def _endpoint(value):
    """Return a safe, credential-free literal endpoint or an honest limitation."""
    if not isinstance(value, str) or not value or any(ord(char) < 32 for char in value):
        return None, "Invalid configured endpoint"
    scp = re.fullmatch(r"([A-Za-z0-9_.-]+)@([A-Za-z0-9][A-Za-z0-9.-]*):([A-Za-z0-9_./-]+)", value)
    if scp:
        if not _ssh_command():
            return None, "Safe noninteractive SSH is unavailable"
        return {"url": value, "transport": "ssh", "repository": _github_repository(value)}, None
    if value.startswith("/"):
        return {"url": str(Path(value).resolve()), "transport": "file", "repository": None}, None
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None, "Malformed configured endpoint; value omitted"
    if parsed.password is not None or (parsed.username is not None and parsed.scheme != "ssh"):
        return None, "Embedded endpoint credentials are unsupported and omitted"
    if parsed.query or parsed.fragment:
        return None, "Endpoint queries/fragments are unsupported and omitted"
    if parsed.scheme == "https" and parsed.hostname and parsed.path:
        return {"url": value, "transport": "https", "repository": _github_repository(value)}, None
    if parsed.scheme == "file" and parsed.netloc in ("", "localhost") and parsed.path.startswith("/"):
        decoded = unquote(parsed.path)
        if any(ord(char) < 32 for char in decoded):
            return None, "Invalid encoded file endpoint; value omitted"
        return {"url": str(Path(decoded).resolve()), "transport": "file", "repository": None}, None
    if (parsed.scheme == "ssh" and parsed.hostname and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*", parsed.hostname)
            and (parsed.username is None or re.fullmatch(r"[A-Za-z0-9_.-]+", parsed.username))
            and re.fullmatch(r"/[A-Za-z0-9_./-]+", parsed.path or "")):
        if not _ssh_command():
            return None, "Safe noninteractive SSH is unavailable"
        return {"url": value, "transport": "ssh", "repository": _github_repository(value)}, None
    return None, "Unsupported/custom remote transport; no helper was executed"


def _github_repository(value):
    scp = re.fullmatch(r"git@github\.com:([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?", value)
    if scp:
        return scp[1]
    parsed = urlsplit(value)
    if parsed.hostname == "github.com" and parsed.scheme in ("https", "ssh"):
        path = parsed.path.lstrip("/")
        if path.endswith(".git"):
            path = path[:-4]
        return path if _REPOSITORY.fullmatch(path) else None
    return None


def _remotes(reader, root, enabled):
    # Configuration is read, never applied. Detect rewrites before transport.
    names_result = reader.git(root, "config", "--includes", "--get-regexp", r"^remote\..*\.url$", allow_failure=True)
    if names_result.returncode not in (0, 1):
        raise AuditUnavailable("Effective remote configuration is unavailable")
    names = os.fsdecode(names_result.stdout).rstrip("\n")
    aliases = []
    for line in names.splitlines():
        key, _, _value = line.partition(" ")
        if key.startswith("remote.") and key.endswith(".url"):
            aliases.append(key[len("remote."):-len(".url")])
    dangerous_result = reader.git(root, "config", "--includes", "--get-regexp",
                                  r"^(url\..*\.(insteadof|pushinsteadof)|remote\..*\.(uploadpack|receivepack|proxy)|core\.gitproxy)$",
                                  allow_failure=True)
    if dangerous_result.returncode not in (0, 1):
        raise AuditUnavailable("Effective transport configuration is unavailable")
    dangerous = os.fsdecode(dangerous_result.stdout).rstrip("\n")
    rows = []
    for alias in sorted(set(aliases)):
        for role, extra in (("fetch", []), ("push", ["--push"])):
            try:
                urls = reader.text(root, "remote", "get-url", *extra, "--all", "--", alias).splitlines()
            except AuditUnavailable as error:
                rows.append({"remote": alias, "roles": [role], "endpoint": None,
                             "repository": None, "transport": "unknown", "available": False,
                             "heads": {}, "observed_at": None, "reason": str(error)})
                continue
            if not urls:
                rows.append({"remote": alias, "roles": [role], "endpoint": None,
                             "repository": None, "transport": "unknown", "available": False,
                             "heads": {}, "observed_at": None, "reason": "Configured endpoint is empty"})
            for value in urls:
                safe, reason = _endpoint(value)
                row = {"remote": alias, "roles": [role], "endpoint": safe["url"] if safe else None,
                       "repository": safe.get("repository") if safe else None,
                       "transport": safe.get("transport") if safe else "unsupported", "available": False,
                       "heads": {}, "observed_at": None}
                existing = next((item for item in rows if safe is not None and item["remote"] == alias and item["endpoint"] == row["endpoint"]
                                 and item["transport"] == row["transport"]), None)
                if existing:
                    existing["roles"].append(role)
                    continue
                if reason:
                    row["reason"] = reason
                elif dangerous.strip():
                    row["reason"] = "Configured transport/URL helper override is outside safe audit coverage"
                elif not enabled:
                    row["reason"] = "Offline audit: only cached remote metadata is available"
                elif len(rows) >= MAX_REMOTE_ENDPOINTS:
                    row["reason"] = "Remote endpoint observation limit reached"
                    reader.limits.append("Remote endpoint observation truncated")
                else:
                    try:
                        observed = reader.git(root, "ls-remote", "--heads", "--upload-pack=git-upload-pack", "--", safe["url"])
                        for line in os.fsdecode(observed.stdout).splitlines():
                            fields = line.split("\t")
                            if len(fields) != 2 or not _OID.fullmatch(fields[0]) or not fields[1].startswith("refs/heads/"):
                                raise AuditUnavailable("Malformed advertised remote head")
                            row["heads"][fields[1]] = fields[0]
                        if len(row["heads"]) > MAX_REFS:
                            row["heads"] = dict(sorted(row["heads"].items())[:MAX_REFS])
                            row["truncated"] = True
                            reader.limits.append("Advertised remote heads truncated")
                        row.update(available=True, observed_at=_now())
                    except AuditUnavailable as error:
                        row["reason"] = str(error)
                rows.append(row)
    return rows


def _policy(reader, root, repository_id, branch_names, supplied, enabled):
    try:
        if supplied is not None:
            value = supplied(root, repository_id) if callable(supplied) else supplied
        elif enabled:
            code = ("import sys,json;sys.path.insert(0,sys.argv[1]);from checkout_guard import resolve_policy;"
                    "print(json.dumps(resolve_policy(sys.argv[2],sys.argv[3],branch_names=json.loads(sys.argv[4]))))")
            result = reader.run([sys.executable, "-I", "-B", "-c", code, str(Path(__file__).resolve().parent),
                                 str(root), repository_id, json.dumps(sorted(branch_names))],
                                "provider policy", seconds=45)
            value = json.loads(result.stdout)
        else:
            raise AuditUnavailable("Offline audit has no fresh authoritative protection observation")
        if (not isinstance(value, dict) or value.get("repository", "").lower() != repository_id.lower()
                or not isinstance(value.get("default_branch"), str) or not value.get("default_branch")
                or not isinstance(value.get("protected_branches"), list)
                or any(not isinstance(name, str) for name in value["protected_branches"])):
            raise AuditUnavailable("Malformed authoritative protection observation")
        return dict(value, available=True)
    except (AuditUnavailable, ValueError, TypeError, OSError):
        return {"available": False, "reason": "Authoritative protection unavailable within the read-only boundary"}


def _minimal_owner(record, identity_match=None):
    result = {"flight": record["flight"], "issues": record["issues"], "pull_requests": record["pull_requests"],
            "client": record["client"], "lifecycle": record["lifecycle"]["state"],
            "identity_match": identity_match, "source": "explicit repository-qualified Registry association"}
    cleanup = record.get("cleanup", {})
    result["disposition"] = {
        "state": cleanup.get("state"),
        "cleanup_complete": cleanup.get("closure", {}).get("cleanup_complete"),
        "disposition_complete": cleanup.get("closure", {}).get("disposition_complete"),
        "owner_amendments": [{"id": x.get("id"), "kind": x.get("decision", {}).get("kind"),
                              "reference": x.get("decision", {}).get("reference"),
                              "artifacts": [a.get("id") for a in x.get("decision", {}).get("artifacts", [])]}
                             for x in cleanup.get("owner_amendments", [])],
        "actual_operations": [{key: x.get(key) for key in ("event", "artifact_id", "state", "operation_state", "method", "native_archive_success")}
                              for x in cleanup.get("operations", []) if x.get("event") in ("native_ack", "outcome", "owner_manual")],
        "native_archive_coverage": "Manual owner removal and retained disposition do not establish native archival success"}
    exception = record.get("cleanup", {}).get("owner_accepted_disposition")
    if isinstance(exception, dict):
        result["owner_accepted_disposition"] = {key: exception.get(key) for key in
                                               ("reference", "disposition", "cleanup_complete")}
        result["owner_accepted_disposition"]["normal_policy_binding"] = False
    return result


def _owners(records, *, path=None, ref=None):
    result = []
    for record in records:
        for item in [record["checkout"], *record["children"]]:
            matches = item["path"] == path if path is not None else (
                ref is not None and item["branch"] is not None and ref == "refs/heads/" + item["branch"])
            if matches:
                result.append(record)
                break
        else:
            # Explicit accepted artifact identities retain ownership after
            # session release. An uncertain native name/ref is a reservation,
            # not proof that a newly observed physical artifact belongs to it.
            if any((path is not None and row["kind"] == "worktree" and row["identity"] == path)
                   or (ref is not None and row["kind"] == "local_branch" and row["identity"] == ref)
                   for row in retained_artifacts(record)):
                result.append(record)
    return result


def _provider_delivery(reader, root, repository_id, record, remotes, enabled):
    if not _REPOSITORY.fullmatch(repository_id) or not enabled or not any(row.get("repository", "").lower() == repository_id.lower()
                              for row in remotes if row.get("repository")):
        raise AuditUnavailable("Fresh provider delivery metadata is unavailable")
    base = record.get("checkout_guard", {}).get("base", {}).get("commit")
    if not isinstance(base, str) or not _OID.fullmatch(base):
        raise AuditUnavailable("Pinned source base is unavailable")
    for number in record["pull_requests"]:
        if type(number) is not int or number <= 0:
            continue
        response = reader.run(["gh", "api", "repos/" + repository_id + "/pulls/" + str(number),
                               "--method", "GET", "--hostname", "github.com",
                               "--header", "Accept: application/vnd.github+json"], "provider PR metadata")
        value = json.loads(response.stdout)
        if not isinstance(value, dict):
            raise AuditUnavailable("Malformed provider PR metadata")
        head_data = value.get("head") or {}
        base_data = value.get("base") or {}
        if not isinstance(head_data, dict) or not isinstance(base_data, dict):
            raise AuditUnavailable("Malformed provider head/base metadata")
        base_repo = base_data.get("repo") or {}
        head_repo = head_data.get("repo") or {}
        if not all(isinstance(item, dict) for item in (head_data, base_data, base_repo, head_repo)):
            raise AuditUnavailable("Malformed provider repository metadata")
        head = head_data.get("sha")
        target = base_data.get("ref")
        repository = base_repo.get("full_name", "")
        expected = record.get("delivery", {}).get("head")
        if (value.get("merged") is True and repository.lower() == repository_id.lower()
                and head_repo.get("full_name", "").lower() == repository_id.lower()
                and isinstance(head, str) and _OID.fullmatch(head)
                and head == expected and isinstance(target, str)
                and _OID.fullmatch(value.get("merge_commit_sha") or "")):
            return {"repository": repository_id, "merged": True, "source_base": base,
                    "head": head, "merge_commit": value["merge_commit_sha"], "target": target,
                    "pull_request": number, "head_ref": head_data.get("ref"),
                    "head_repository": head_repo.get("full_name"),
                    "method": "provider-confirmed integration", "source": "fresh bounded GitHub GET"}
    raise AuditUnavailable("No actual merged PR matches the recorded delivered source head")


def _target(reader, root, target, remotes):
    if not target:
        return {"ref": None, "oid": None, "freshness": "unavailable", "reason": "No target recorded or observed"}
    if target.startswith("refs/remotes/"):
        pieces = target[len("refs/remotes/"):].split("/", 1)
        if len(pieces) == 2:
            remote, branch = pieces
            endpoints = [row for row in remotes if row["remote"] == remote and "fetch" in row["roles"]]
            if len(endpoints) > 1:
                return {"ref": target, "oid": None, "freshness": "unavailable",
                        "reason": "Multiple fetch endpoints need explicit target identity reconciliation"}
            endpoint = endpoints[0] if endpoints else None
            if endpoint and endpoint["available"]:
                oid = endpoint["heads"].get("refs/heads/" + branch)
                return {"ref": target, "oid": oid, "freshness": "actual-remote",
                        "reason": None if oid else "Actual remote target is absent"}
            return {"ref": target, "oid": _ref_oid(reader, root, target), "freshness": "cached",
                    "reason": "Fresh remote target unavailable; cached ref is not current remote proof"}
    return {"ref": target, "oid": _ref_oid(reader, root, target), "freshness": "local-current"}


def _integration(reader, root, oid, record, target, delivery):
    if not _object_available(reader, root, oid):
        return _unknown("Source object is absent locally; audit does not fetch")
    if not record or not delivery:
        return _unknown("No uniquely associated, fresh verified delivery metadata")
    if not target.get("oid") or target.get("freshness") != "actual-remote":
        return _unknown(target.get("reason") or "Actual remote target observation unavailable; local/cached comparison is not current remote proof")
    try:
        # Isolate inherited Git configuration/environment without changing the
        # caller's process state. The shared function is a read-only assessor.
        code = ("import sys,json;sys.path.insert(0,sys.argv[1]);from flight_lifecycle import integration_status;"
                "print(json.dumps(integration_status(sys.argv[2],sys.argv[3],sys.argv[4],"
                "delivery=json.loads(sys.argv[5]),remote_observation=json.loads(sys.argv[6]))))")
        response = reader.run([sys.executable, "-I", "-B", "-c", code, str(Path(__file__).resolve().parent),
                               str(root), oid, target["ref"], json.dumps(delivery),
                               json.dumps({"available": True, "target_tip": target["oid"]})],
                              "integration metadata", seconds=30)
        value = json.loads(response.stdout)
        if not isinstance(value, dict) or not isinstance(value.get("verified"), bool):
            raise AuditUnavailable("Shared integration result malformed")
        return value
    except (AuditUnavailable, ValueError, TypeError):
        return _unknown("Shared integration assessment unavailable within read-only coverage")


def _protection(branch, policy, configured):
    if branch and branch in configured:
        return {"status": "protected", "source": "confirmed recorded configuration/default/target"}
    if policy.get("available"):
        return {"status": "protected" if branch in policy["protected_branches"] else "unprotected",
                "source": policy.get("source", "supplied protection observation")}
    return {"status": "unknown", "source": "authoritative protection unavailable"}


def _activity(owners, observations, path):
    known = [row for row in owners if row["lifecycle"]["state"] != "closed"]
    value = observations.get(path) if isinstance(observations, dict) else None
    native = "unknown"
    if (isinstance(value, dict) and value.get("available") is True
            and type(value.get("active")) is bool and value.get("source") and value.get("observed_at")):
        try:
            age = time.time() - datetime.fromisoformat(value["observed_at"].replace("Z", "+00:00")).timestamp()
            if -5 <= age <= AUDIT_SECONDS:
                native = "active" if value["active"] else "inactive"
        except (AttributeError, TypeError, ValueError):
            pass
    return {"recorded_unfinished_owner": bool(known), "native": native,
            "source": value.get("source") if isinstance(value, dict) else "Native client activity unavailable"}


def _recommendation(row):
    state, active, protected = row["state"], row["active"], row["protected"]
    identity = row["identity"]
    label = identity.get("path") or identity.get("ref") or row["id"]
    prerequisites = ["A separate explicit grant naming this exact artifact and repository",
                     "Fresh ownership, identity, protection, integration and checkout-state revalidation"]
    if protected["status"] == "protected" or row.get("repository_main"):
        classification, reason, action = "preserve", "Repository main/default/protected/shared artifact", "Preserve " + label
    elif row.get("retained_obligations"):
        classification, reason = "preserve", "Retained ownership or unresolved native operation remains recorded"
        action = "; ".join(dict.fromkeys(item["next_action"] for item in row["retained_obligations"]))
    elif active["recorded_unfinished_owner"] or active["native"] == "active" or row.get("checked_out_in"):
        classification, reason, action = "preserve", "Unfinished owner, active client or checked-out branch", "Resume or coordinate the recorded owner of " + label
    elif state.get("locked") or state.get("dirty") or state.get("untracked_count"):
        classification, reason, action = "preserve", "Locked, dirty or untracked work must be preserved", "Preserve unfinished work at " + label
    elif state.get("ignored_count") or state.get("private_data_count"):
        classification, reason, action = "preserve", "Ignored/private data lacks established preservation proof", "Investigate private-data preservation before any action on " + label
    elif not row["owners"] or len(row["owners"]) != 1:
        classification, reason, action = "investigate", "Ownership is unknown or ambiguous; naming supplies no grant", "Identify the owner and intended disposition of " + label
    elif not state.get("available", True) or state.get("truncated") or protected["status"] == "unknown":
        classification, reason, action = "investigate", "Required state/protection coverage is unavailable", "Resolve the reported observation limits for " + label
    elif active["native"] == "unknown" and row["kind"] in ("worktree", "recorded_checkout"):
        classification, reason, action = "investigate", "Native session activity is unavailable", "Confirm native inactivity and preservation for " + label
    elif row["kind"] == "remote_tracking_ref":
        classification, reason, action = "investigate", "Cached tracking metadata is not an actual remote branch", "Reconcile cached versus actual remote observations for " + label
    elif not row["integration"].get("verified"):
        classification, reason, action = "investigate", "Integration/preservation is not established", "Resolve integration evidence for " + label
    else:
        classification, reason, action = "cleanup_candidate", "Known closed ownership and integration; not an execution grant", "Consider separately authorized cleanup of " + label
    return {"classification": classification, "action": action, "reason": reason,
            "prerequisites": prerequisites, "cleanup_authorized": False}


MAX_PROVIDER_PAGES = 3
MAX_HISTORY_COMMITS = 2000


def _provider_inventory(reader, repository, enabled):
    coverage = {'status': 'offline' if not enabled else 'unavailable', 'source': 'bounded GitHub GET',
                'observed_at': _now(), 'pages_observed': 0, 'limits': [], 'omitted': False}
    if not enabled or not _REPOSITORY.fullmatch(repository):
        coverage['limits'].append('Live provider associations not observed in explicit offline mode'
                                  if not enabled else 'Supported provider identity unavailable')
        return [], coverage
    rows = []
    for page in range(1, MAX_PROVIDER_PAGES + 1):
        try:
            response = reader.run(['gh', 'api', 'repos/' + repository + '/pulls?state=all&per_page=100&page=' + str(page),
                                   '--method', 'GET', '--hostname', 'github.com', '--header',
                                   'Accept: application/vnd.github+json'], 'provider association listing', allow_failure=True)
            if response.returncode:
                denied = bool(re.search(rb'\b(401|403)\b|forbidden|denied', response.stderr, re.I))
                raise AuditUnavailable('Provider association access denied' if denied else 'Provider association source unavailable')
            values = json.loads(response.stdout)
            if not isinstance(values, list):
                raise AuditUnavailable('Provider association page malformed')
            coverage['pages_observed'] += 1
            rows.extend(value for value in values[:100] if isinstance(value, dict))
            if len(values) < 100:
                coverage['status'] = 'complete'
                break
            coverage['omitted'] = True
        except (AuditUnavailable, OSError, ValueError) as error:
            coverage['status'] = 'partial' if rows else ('denied' if 'denied' in str(error).lower() else 'unavailable')
            coverage['omitted'] = bool(rows)
            coverage['limits'].append('Association page ' + str(page) + ': ' + str(error))
            break
    else:
        coverage['status'] = 'partial'
        coverage['limits'].append('Association pagination stopped at bounded page ' + str(MAX_PROVIDER_PAGES))
    if coverage['status'] == 'complete':
        coverage['omitted'] = False
    return rows, coverage


def _associations(row, pulls, repository):
    identity = row['identity']; ref = identity.get('ref') or ''
    name = ref.removeprefix('refs/heads/') if ref.startswith('refs/heads/') else None
    if ref.startswith('refs/remotes/'):
        name = ref[len('refs/remotes/'):].partition('/')[2]
    result, matched = [], []
    for owner in row['owners']:
        for kind, field, segment in [('issue', 'issues', 'issues'), ('pull_request', 'pull_requests', 'pull')]:
            for number in owner[field]:
                result.append({'kind': kind, 'number': number, 'basis': 'registry', 'source': owner['flight'],
                               'url': 'https://github.com/' + repository + '/' + segment + '/' + str(number)})
    for pull in pulls:
        head, base = pull.get('head') or {}, pull.get('base') or {}
        head_repo, base_repo = head.get('repo') or {}, base.get('repo') or {}
        if (head_repo.get('full_name', '').lower() != repository.lower()
                or base_repo.get('full_name', '').lower() != repository.lower()):
            continue
        exact = (identity.get('oid') == head.get('sha') and name == head.get('ref'))
        merge_identity = identity.get('oid') == pull.get('merge_commit_sha') and _OID.fullmatch(identity.get('oid') or '')
        if not exact and not merge_identity:
            continue
        number = pull.get('number')
        if type(number) is not int or number <= 0:
            continue
        matched.append(pull)
        result.append({'kind': 'pull_request', 'number': number, 'basis': 'exact_source_identity' if exact else 'merge_identity',
                       'repository': repository, 'head_ref': head.get('ref'), 'head_oid': head.get('sha'),
                       'title': pull.get('title', ''), 'state': pull.get('state'),
                       'url': 'https://github.com/' + repository + '/pull/' + str(number), 'source': 'fresh provider metadata'})
        body = pull.get('body') or ''
        if not isinstance(body, str):
            body = ''
        closing = {int(n) for n in re.findall(r'(?i)\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)\b', body)}
        references = {int(n) for n in re.findall(r'(?<![A-Za-z0-9_/])#(\d+)\b', body)}
        for issue in sorted(closing | references):
            result.append({'kind': 'issue', 'number': issue,
                           'basis': 'closing_metadata' if issue in closing else 'reference_metadata',
                           'source': 'PR ' + str(number) + ' body directive/reference; not an issue-completion observation',
                           'url': 'https://github.com/' + repository + '/issues/' + str(issue)})
    if name:
        for number in set(re.findall(r'(?i)\bissue[-_/]?(\d+)\b', name)):
            result.append({'kind': 'issue', 'number': int(number), 'basis': 'name_hint',
                           'source': 'Branch spelling only; no ownership, completion or authority',
                           'url': 'https://github.com/' + repository + '/issues/' + number})
    unique = []
    for value in result:
        if value not in unique:
            unique.append(value)
    return unique, matched


def _actual_target(reader, root, branch, remotes, repository, fallback):
    branch = branch or fallback.get('ref') or ''
    branch = branch.removeprefix('refs/heads/')
    if branch.startswith('refs/remotes/'):
        branch = branch[len('refs/remotes/'):].partition('/')[2]
    endpoints = [x for x in remotes if (x.get('repository') or '').lower() == repository.lower()
                 and 'fetch' in x.get('roles', [])]
    preferred = [x for x in endpoints if x['remote'] == 'origin']
    endpoints = preferred or endpoints
    if len(endpoints) == 1 and endpoints[0]['available']:
        endpoint = endpoints[0]
        oid = endpoint['heads'].get('refs/heads/' + branch)
        return {'ref': 'refs/remotes/' + endpoint['remote'] + '/' + branch, 'oid': oid,
                'freshness': 'actual-remote', 'remote': endpoint['remote'], 'endpoint': endpoint['endpoint'],
                'reason': None if oid else 'Actual advertised target is absent'}
    if not endpoints:
        reason = 'No matching repository fetch endpoint establishes the actual target'
    elif len(endpoints) != 1:
        reason = 'Multiple matching fetch endpoints require exact actual-target reconciliation'
    else:
        reason = 'Actual target advertisement unavailable: ' + (endpoints[0].get('reason') or 'No live observation')
    return {'ref': 'refs/heads/' + branch if branch else None, 'oid': None,
            'freshness': 'unavailable', 'reason': reason}


def _associated_delivery(reader, root, oid, pull, records):
    if not (pull.get('merged') is True or pull.get('merged_at')):
        return None
    merge, head = pull.get('merge_commit_sha'), (pull.get('head') or {}).get('sha')
    if (oid not in (head, merge) or not _OID.fullmatch(head or '')
            or not _OID.fullmatch(merge or '')):
        return None
    base = next((x.get('checkout_guard', {}).get('base', {}).get('commit') for x in records
                 if x.get('delivery', {}).get('head') == head), None)
    if not base:
        # The integration's first parent identifies the pre-integration target;
        # use its common ancestor with the exact original source, never current main.
        parent = reader.git(root, 'rev-parse', '--verify', '--end-of-options', merge + '^1', allow_failure=True)
        if parent.returncode:
            return None
        prior = os.fsdecode(parent.stdout).strip()
        answer = reader.git(root, 'merge-base', head, prior, allow_failure=True)
        base = os.fsdecode(answer.stdout).strip() if not answer.returncode else None
    if not _OID.fullmatch(base or ''):
        return None
    return {'repository': (pull.get('base', {}).get('repo') or {}).get('full_name'), 'merged': True,
            'source_base': base, 'head': head, 'merge_commit': merge, 'target': pull.get('base', {}).get('ref'),
            'pull_request': pull['number'], 'method': 'Exact provider source and local integration-parent preservation'}


def _remnant(path, deadline=None):
    import stat
    result = {'status': 'absent', 'metadata_only': True, 'followed_symlinks': False,
              'directories': 0, 'files': 0, 'symlinks': 0, 'entries_observed': 0, 'limits': []}
    parent_fd = root_fd = None
    unreadable = truncated = False
    try:
        target = Path(path).absolute()
        parent_fd = _output_directory(target.parent)
        info = os.stat(target.name or '.', dir_fd=parent_fd, follow_symlinks=False)
        if not stat.S_ISDIR(info.st_mode):
            result.update(status='nonempty', symlinks=int(stat.S_ISLNK(info.st_mode)), files=int(not stat.S_ISLNK(info.st_mode)))
            return result
        root_fd = os.open(target.name or '.', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
        os.close(parent_fd)
        parent_fd = None
        opened = os.fstat(root_fd)
        if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
            raise AuditUnavailable('Remnant root changed before observation')
        # Queue relative identities, never pathname scans. Reopen every
        # component from the pinned root with no-follow and inode checks.
        pending = [()]
        while pending:
            if deadline is not None and time.monotonic() >= deadline:
                truncated = True
                break
            chain = pending.pop()
            descriptor = os.dup(root_fd)
            try:
                for name, expected in chain:
                    if deadline is not None and time.monotonic() >= deadline:
                        truncated = True
                        break
                    child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
                    os.close(descriptor)
                    descriptor = child
                    observed = os.fstat(descriptor)
                    if (observed.st_dev, observed.st_ino) != expected:
                        raise AuditUnavailable('Remnant directory entry changed before observation')
                if truncated:
                    break
                with os.scandir(descriptor) as entries:
                    for entry in entries:
                        if result['entries_observed'] >= MAX_PATHS:
                            truncated = True
                            break
                        result['entries_observed'] += 1
                        info = entry.stat(follow_symlinks=False)
                        if stat.S_ISLNK(info.st_mode):
                            result['symlinks'] += 1
                        elif stat.S_ISDIR(info.st_mode):
                            result['directories'] += 1
                            pending.append((*chain, (entry.name, (info.st_dev, info.st_ino))))
                        else:
                            result['files'] += 1
            except (OSError, ValueError, NotImplementedError, TypeError):
                unreadable = True
            finally:
                os.close(descriptor)
            if truncated:
                break
    except FileNotFoundError:
        return result
    except (OSError, ValueError, NotImplementedError, TypeError):
        unreadable = True
    finally:
        if parent_fd is not None:
            os.close(parent_fd)
        if root_fd is not None:
            os.close(root_fd)
    result['status'] = ('unreadable' if unreadable else 'truncated' if truncated else 'nonempty'
                        if result['files'] or result['symlinks'] else 'empty_skeleton' if result['directories'] else 'empty')
    if unreadable:
        result['limits'].append('Subtree metadata denied, changed or descriptor observation unavailable; remaining content is unknown and no symlink is followed')
    if truncated:
        result['limits'].append('Metadata traversal stopped at ' + str(MAX_PATHS) + ' entries')
    return result


def _qualification_document_kind(value):
    if not isinstance(value, dict) or any(key in value for key in ('authority', 'repository', 'flight', 'retained_artifacts', 'dependencies', 'native_operation')):
        return None
    if not _runtime_text(value.get('attempt')):
        return None
    if value.get('schema') == 2 and all(_absolute_metadata_path(value.get(key)) for key in ('checkout', 'common_dir')):
        if (isinstance(value.get('host'), str) and type(value.get('uid')) is int
                and isinstance(value.get('controller'), dict) and isinstance(value.get('scratch_identity'), dict)
                and all(isinstance(value.get(key), dict) for key in ('ledgers', 'scopes', 'workers'))):
            return 'plan'
    if (value.get('schema') == 1 and type(value.get('clean')) is bool
            and value.get('scratch_disposition') in ('pending', 'retained', 'removed', 'already_absent')
            and all(isinstance(value.get(key), list) for key in ('scopes', 'local_scopes', 'workers', 'blockers'))):
        return 'receipt'
    return None


def _known_dependencies(paths, repository, common, limits, records, worktrees, runtime_documents):
    """Read explicitly supplied observations without rebinding the Registry.

    Existing public records and post-setup owner decisions are consumed directly.
    Their authority/closure semantics remain observations, never new grants.
    """
    import stat
    dependencies, roots, sources = [], [], []
    selected = [x for x in records if x['repository']['id'] == repository
                and x['repository']['git_common_dir'] == common]
    for supplied in list(paths or [])[:50]:
        path = Path(supplied).expanduser().absolute()
        roots.append(str(path))
        observation = {'path': str(path), 'source': 'explicit authorized context', 'observed_at': _now(),
                       'qualification': 'unqualified'}
        sources.append(observation)
        source_start = len(dependencies)
        try:
            parent_fd = descriptor = None
            try:
                parent_fd = _output_directory(path.parent.resolve(strict=True))
                checked = os.stat(path.name, dir_fd=parent_fd, follow_symlinks=False)
                if not stat.S_ISREG(checked.st_mode) or checked.st_size > 1024 * 1024:
                    raise ValueError('Explicit context must be bounded regular metadata, not a symlink')
                descriptor = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
                def observed_identity(info):
                    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_size,
                            info.st_mtime_ns, info.st_ctime_ns)
                def verify_source():
                    current_parent = _output_directory(path.parent.resolve(strict=True))
                    try:
                        current = os.fstat(current_parent); pinned = os.fstat(parent_fd)
                        if (current.st_dev, current.st_ino) != (pinned.st_dev, pinned.st_ino):
                            raise ValueError('Explicit context parent changed before qualification')
                    finally:
                        os.close(current_parent)
                    opened = os.fstat(descriptor)
                    current = os.stat(path.name, dir_fd=parent_fd, follow_symlinks=False)
                    if not stat.S_ISREG(opened.st_mode) or observed_identity(opened) != observed_identity(checked) or observed_identity(current) != observed_identity(checked):
                        raise ValueError('Explicit context file changed before qualification')
                # Bind both the pinned parent and actual regular inode before any
                # read. Recheck ordinary drift before attributing the bytes.
                verify_source()
                data = bytearray()
                while len(data) < 1024 * 1024 + 1:
                    chunk = os.read(descriptor, min(65536, 1024 * 1024 + 1 - len(data)))
                    if not chunk:
                        break
                    data.extend(chunk)
                if len(data) > 1024 * 1024:
                    raise ValueError('Explicit context exceeds the metadata byte limit')
                verify_source()
            finally:
                if descriptor is not None:
                    os.close(descriptor)
                if parent_fd is not None:
                    os.close(parent_fd)
            value = json.loads(data)
            producer_kind = _qualification_document_kind(value)
            if producer_kind:
                if checked.st_uid != os.geteuid() or checked.st_mode & 0o077 or path != path.resolve():
                    raise ValueError('Explicit native qualification metadata is not an exact private owner-only file')
                import hashlib
                observation.update(producer_metadata=producer_kind, runtime_projection='unavailable',
                                   binding_limit='Exact explicit native metadata only; no owner or cleanup authority established')
                scratch = _absolute_metadata_path(value.get('scratch'))
                if not scratch or not Path(scratch).name.startswith('fc-q-'):
                    raise ValueError('Explicit qualification scratch pathname is invalid or outside the producer scope')
                # The validated scratch path qualifies for output protection
                # even if its nested receipt observations are damaged.
                roots.append(scratch)
                runtime_documents.append((path, producer_kind, value, hashlib.sha256(data).hexdigest(), observation))
                if producer_kind == 'receipt':
                    _qualification_observation_shape(value)
                observation['qualification'] = 'qualified'
                continue
            if not isinstance(value, dict) or value.get('schema') != 1:
                raise ValueError('Unsupported explicit metadata document')
            # Retain the exact recorded distinctions even when clone binding
            # cannot be established. Do not translate a later retention decision
            # into setup approval, protocol closure, release or native success.
            semantics = {key: value[key] for key in ('kind', 'flight', 'source', 'reason', 'responsible', 'next_action',
                'deletion_authority', 'represents_setup_retention_approval', 'automatic_protocol_closed_status_claimed') if key in value}
            if isinstance(value.get('native_operation'), dict):
                semantics['native_operation'] = {key: value['native_operation'][key] for key in
                    ('operation_id', 'outcome', 'request', 'raw_result', 'material_observation', 'instruction')
                    if key in value['native_operation']}
            observation['recorded_semantics'] = semantics
            identity = value.get('repository')
            if identity is not None and (not isinstance(identity, dict) or identity.get('id') != repository
                                         or identity.get('git_common_dir') != common):
                raise ValueError('Explicit context repository/clone conflicts with this audit')
            raw_dependencies = None
            if 'checkout' in value and 'flight' in value and isinstance(identity, dict):
                public = validate_record(value)
                if identity.get('id') != repository or identity.get('git_common_dir') != common:
                    raise ValueError('Explicit public record belongs to another repository/clone')
                observation['public_owner'] = _minimal_owner(public)
                observation['binding_limit'] = 'Explicit public-record history only; selected Registry binding and current native/physical facts remain independent'
                raw_dependencies = []
                for obligation in retained_artifacts(public):
                    observation.setdefault('retained_obligations', []).append(obligation)
                    if obligation['kind'] in ('worktree', 'local_branch'):
                        raw_dependencies.append({'target': obligation['identity'], 'artifact_kind': obligation['kind'],
                            'kind': 'owner_retention', 'reason': obligation['reason'],
                            'responsible': obligation.get('responsible') or 'Original flight owner',
                            'next_action': obligation['next_action']})
                provenance = 'Explicit existing public record ' + public['flight']
            elif isinstance(value.get('retained_artifacts'), list):
                if value.get('authority') != 'owner' or not value.get('flight'):
                    raise ValueError('Existing retention decision lacks owner/flight provenance')
                artifacts = value['retained_artifacts']
                candidates = []
                for record in selected:
                    if record['flight'] != value['flight']:
                        continue
                    checkouts = [record['checkout'], *record['children']]
                    matched = True
                    for artifact in artifacts:
                        if not isinstance(artifact, dict):
                            matched = False; break
                        kind, target = artifact.get('kind'), artifact.get('identity')
                        if kind == 'worktree':
                            owned = [x for x in checkouts if x['path'] == target]
                            expected = artifact.get('expected_source_head')
                        elif kind == 'local_branch':
                            owned = [x for x in checkouts if x.get('branch') and 'refs/heads/' + x['branch'] == target]
                            expected = artifact.get('expected_oid')
                        else:
                            matched = False; break
                        if len(owned) != 1:
                            matched = False; break
                        observed = [x.get('oid') for x in worktrees if x['path'] == owned[0]['path']]
                        identities = [owned[0]['commit'], record.get('delivery', {}).get('head'), *observed]
                        if expected is not None and expected not in identities:
                            matched = False; break
                    if matched and artifacts:
                        candidates.append(record)
                if len(candidates) != 1:
                    raise ValueError('Retention decision has no unique selected Registry flight/clone/path/artifact identity; no name-only association')
                bound = candidates[0]
                observation['repository_binding'] = {'basis': 'Unique selected Registry flight and exact artifact identity',
                                                     'flight': bound['flight'], 'git_common_dir': common}
                raw_dependencies = []
                for artifact in artifacts:
                    raw_dependencies.append({'target': artifact['identity'], 'artifact_kind': artifact['kind'],
                        'kind': 'owner_retention', 'reason': value.get('reason') or value.get('owner_instruction') or 'Owner retention',
                        'responsible': value.get('responsible') or 'Original flight owner',
                        'next_action': value.get('next_action') or 'Original owner resolves this explicit retention before any conflicting action',
                        'recorded_semantics': semantics})
                installation = value.get('installation_dependency')
                if isinstance(installation, dict):
                    observation['installation_dependency'] = installation
                    targets = [x['identity'] for x in artifacts if x['kind'] == 'worktree']
                    for link in installation.get('user_skill_paths', [])[:MAX_PATHS]:
                        if len(targets) == 1 and isinstance(link, str) and Path(link).is_absolute():
                            raw_dependencies.append({'target': targets[0], 'artifact_kind': 'worktree', 'kind': 'installed_skill',
                                'path': link, 'responsible': value.get('responsible') or 'Owner / runtime maintainer',
                                'next_action': installation.get('instruction') or 'Preserve and verify runtime/link relocation before source retirement',
                                'recorded_semantics': semantics})
                provenance = value.get('source') or value.get('decision_id') or 'Explicit post-setup owner decision'
            else:
                if not isinstance(identity, dict) or identity.get('id') != repository or identity.get('git_common_dir') != common:
                    raise ValueError('Explicit context repository/clone does not match this audit')
                if value.get('authority') != 'owner' or not value.get('reference'):
                    raise ValueError('Explicit dependency context lacks owner provenance')
                raw_dependencies = value.get('dependencies', [])
                provenance = value['reference']
            if not isinstance(raw_dependencies, list):
                raise ValueError('Dependencies must be a bounded list')
            for item in raw_dependencies[:MAX_PATHS]:
                if not isinstance(item, dict) or not isinstance(item.get('target'), str):
                    raise ValueError('Dependency target must be exact text')
                if not Path(item['target']).is_absolute() and not (item.get('artifact_kind') == 'local_branch' and item['target'].startswith('refs/heads/')):
                    raise ValueError('Dependency needs an exact absolute path or confirmed local branch identity')
                row = dict(item, source=str(path), git_common_dir=common, provenance=provenance)
                if not all(isinstance(row.get(key), str) and row[key] for key in ('kind', 'responsible', 'next_action')):
                    raise ValueError('Dependency needs kind, responsibility and next action')
                if row.get('path'):
                    observed = Path(row['path']); roots.append(str(observed))
                    try:
                        observed.lstat()
                        row['observation'] = {'exists': True, 'symlink': observed.is_symlink(),
                                              'link_target': os.readlink(observed) if observed.is_symlink() else None}
                    except OSError:
                        row['observation'] = {'exists': None, 'reason': 'Exact dependency metadata unavailable'}
                dependencies.append(row)
                if Path(row['target']).is_absolute():
                    roots.append(row['target'])
            for item in value.get('input_roots', []):
                if isinstance(item, str) and Path(item).is_absolute():
                    roots.append(item)
            observation['qualification'] = 'qualified'
        except (OSError, ValueError, TypeError, RuntimeError) as error:
            del dependencies[source_start:]
            observation['limit'] = str(error)
            limits.append('Explicit known context ' + str(path) + ': ' + str(error))
    if len(paths or []) > 50:
        limits.append('Explicit context source list truncated at 50')
    return dependencies, roots, sources


def _detail(row):
    label = row['identity'].get('path') or row['identity'].get('ref') or row['identity'].get('operation') or row['id']
    prerequisites = [{'kind': 'authorization', 'target': label, 'responsible': 'Owner / flight PM',
                      'next_action': 'Separately authorize the exact target after fresh execution-time ownership, protection, integration and preservation checks'}]
    protected = row['protected']['status'] == 'protected' or row.get('repository_main')
    active = row['active']['recorded_unfinished_owner'] or row['active']['native'] == 'active'
    state = row['state']; fs = row.get('filesystem', {})
    dependencies = row.get('dependencies', [])
    open_pr = any(x.get('state') == 'open' for x in row.get('associations', []))
    if protected:
        category, reason, action = 'preserve_active_or_protected', 'Main/default/protected/shared target', 'Preserve this exact protected/shared target'
    elif dependencies or row.get('retained_obligations'):
        category, reason = 'retain_explicit_purpose', 'Explicit retention/runtime/history or unresolved native obligation'
        action = '; '.join(x.get('next_action', '') for x in dependencies + row.get('retained_obligations', []))
    elif active or open_pr or state.get('locked') or state.get('dirty') or state.get('untracked_count') or state.get('ignored_count') or state.get('private_data_count'):
        category, reason = 'preserve_active_or_protected', 'Active/open/locked or unfinished/private checkout work'
        action = 'Recorded owner preserves unfinished/private work and resolves the actual active/open/locked condition before revalidation'
    elif row['kind'] in ('recorded_checkout', 'worktree') and not state.get('available', True) and fs.get('status') in ('absent', 'empty', 'empty_skeleton'):
        category, reason, action = 'stale_registration_candidate', 'Stale registration or historical remnant with bounded physical metadata', 'Owning native client or authorized Git maintainer reconciles this exact stale registration/remnant; preserve historical Registry/evidence records'
    elif row['kind'] == 'remote_tracking_ref' and state.get('stale') is True:
        category, reason, action = 'stale_cache_candidate', 'Actual remote is absent or differs from this cached tip', 'Review exact original-history preservation, then separately authorize this precise cache reconciliation; no prune is performed'
    elif row['integration'].get('verified'):
        category, reason, action = 'delivered_retirement_candidate', 'Exact delivered source preservation supports conditional retirement', 'Owner confirms retention/ownership purpose and separately authorizes this exact delivered target after listed prerequisites'
    else:
        category, reason = 'blocked_unresolved', 'Specific ownership, integration, protection or native/physical evidence is unresolved'
        missing = row['integration'].get('blockers') or ([state['reason']] if state.get('reason') else [])
        action = 'Owner / original native mechanism verifies ' + ('; '.join(missing) if missing else 'the exact ownership, intended disposition and unavailable source/native evidence') + '; retain historical Registry/evidence records'
    if row.get('checked_out_in'):
        for path in row['checked_out_in']:
            prerequisites.insert(0, {'kind': 'checkout', 'target': path, 'responsible': 'Owning native client / authorized Git maintainer',
                                    'next_action': 'Preserve and separately dispose or release the checkout before retiring its checked-out local ref; retain historical records'})
    if not row['owners'] and category == 'delivered_retirement_candidate':
        prerequisites.append({'kind': 'ownership', 'target': label, 'responsible': 'Owner / flight PM',
                              'next_action': 'Confirm the actual artifact owner and absence of a retention purpose; additional tracker associations are optional'})
    for dependency in dependencies + row.get('retained_obligations', []):
        prerequisites.insert(0, {'kind': 'retention', 'target': dependency.get('target') or dependency.get('identity') or label,
                                'responsible': dependency.get('responsible') or 'Original owner / native mechanism',
                                'next_action': dependency.get('next_action') or 'Reconcile the original unresolved operation and reservations'})
    return {'category': category, 'confidence': 'high' if protected or dependencies or row['integration'].get('verified') or fs.get('status') in ('absent', 'empty', 'empty_skeleton') else 'limited',
            'reason': reason, 'responsible': 'Owner / original flight or native maintainer', 'next_action': action,
            'eligibility': {'status': 'conditional' if 'candidate' in category else 'blocked',
                            'reason': 'Fresh execution-time checks and exact separate authority remain necessary'},
            'authorization': 'not_authorized', 'prerequisites': prerequisites}


def _history(reader, root, rows, refs, worktrees, remotes):
    proposed = {x['identity']['ref'] for x in rows if x['kind'] in ('local_branch', 'remote_tracking_ref')
                and x['recommendation_details']['category'] in ('delivered_retirement_candidate', 'stale_cache_candidate')}
    result = {'status': 'complete', 'proposed_refs': sorted(proposed), 'at_risk_commits': [],
              'surviving_anchors': [], 'preservation_prerequisites': [], 'limits': [],
              'meaning': 'Combined proposed retirements excluded together; delivered content and exact original identities are distinct'}
    anchors = {x['oid'] for x in refs if x['ref'] not in proposed and not x.get('symbolic_target')}
    anchors.update(x.get('oid') for x in worktrees if x.get('oid'))
    anchors.discard(None)
    result['surviving_anchors'] = sorted(anchors)
    sources = {x['oid'] for x in refs if x['ref'] in proposed}
    available = []
    for oid in sorted(anchors | sources):
        if not _object_available(reader, root, oid):
            result['status'] = 'unavailable'; result['limits'].append('Exact history object unavailable locally: ' + oid)
        elif oid in anchors:
            available.append(oid)
    if result['status'] == 'complete' and sources:
        try:
            argv = ['rev-list', '--max-count=' + str(MAX_HISTORY_COMMITS + 1), *sorted(sources), '--not', *available]
            commits = reader.text(root, *argv).splitlines()
            if len(commits) > MAX_HISTORY_COMMITS:
                result['status'] = 'partial'; result['limits'].append('Combined history traversal truncated at ' + str(MAX_HISTORY_COMMITS))
            result['at_risk_commits'] = commits[:MAX_HISTORY_COMMITS]
        except AuditUnavailable as error:
            result['status'] = 'unavailable'; result['limits'].append(str(error))
    if result['at_risk_commits'] or result['status'] != 'complete':
        result['preservation_prerequisites'] = [{'target': ref, 'responsible': 'Evidence/runtime owner and repository maintainer',
            'next_action': 'Independently establish and verify durable exact-commit preservation before any separately authorized combined retirement; audit creates no anchors'} for ref in sorted(proposed)]
    return result


# Inventory is intentionally limited to existing flight and recorder associations.
RUNTIME_AUDIT_SECONDS = 60
QUALIFICATION_METADATA_SECONDS = 10
MAX_RUNTIME_FLIGHTS = 100
MAX_RUNTIME_ROWS = 1000
MAX_RUNTIME_RESOURCES = 5000
MAX_QUALIFICATION_PLANS = 50
MAX_RUNTIME_METADATA = 8 * 1024 * 1024


def _runtime_budget(reader, label):
    if time.monotonic() < reader.deadline:
        return True
    reason = 'Runtime metadata deadline exhausted; ' + label + ' coverage truncated'
    if reason not in reader.limits:
        reader.limits.append(reason)
    return False


def _metadata_json(path, *, with_digest=False):
    """Read only an exact, bounded, private regular metadata file; reject links."""
    import stat
    path = Path(path)
    if not path.is_absolute() or path != path.resolve():
        raise ValueError('Metadata path is not an exact absolute nonsymlink path')
    directory = _output_directory(path.parent)
    try:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        try:
            first = os.fstat(fd)
            if (not stat.S_ISREG(first.st_mode) or first.st_uid != os.geteuid()
                    or stat.S_IMODE(first.st_mode) & 0o077 or first.st_size > MAX_RUNTIME_METADATA):
                raise ValueError('Metadata is not a bounded owner-only regular file')
            with os.fdopen(fd, 'rb', closefd=False) as stream:
                raw = stream.read(MAX_RUNTIME_METADATA + 1)
            last = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
            identity = lambda info: (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            if (len(raw) > MAX_RUNTIME_METADATA or identity(first) != identity(os.fstat(fd))
                    or identity(first) != identity(last) or identity(os.fstat(directory)) != identity(path.parent.lstat())):
                raise ValueError('Metadata changed during observation')
            value = json.loads(raw)
            if not isinstance(value, dict):
                raise ValueError('Expected private metadata object')
            if with_digest:
                import hashlib
                return value, hashlib.sha256(raw).hexdigest()
            return value
        finally:
            os.close(fd)
    finally:
        os.close(directory)


def _exact_children(path, prefixes, limit):
    """List at most a bounded number of direct names without following links."""
    if path != path.resolve():
        raise ValueError('Metadata directory identity is not exact')
    fd = _output_directory(path)
    try:
        matches = []
        scanned = 0
        with os.scandir(fd) as entries:
            for entry in entries:
                scanned += 1
                if entry.name.startswith(prefixes):
                    matches.append(path / entry.name)
                if scanned >= MAX_PATHS or len(matches) >= limit:
                    return sorted(matches), True
        return sorted(matches), False
    finally:
        os.close(fd)


def _runtime_inventory(reader, root, registry_path, flight):
    # Run the existing inventory with exactly the audit's read-only Git
    # environment, deadline, and isolated interpreter. Never invoke the target
    # checkout's own helpers or project commands.
    code = ("import sys,json;sys.path.insert(0,sys.argv[1]);from flight_lifecycle import runtime_inventory;"
            "print(json.dumps(runtime_inventory(sys.argv[2],sys.argv[3],sys.argv[4])))")
    result = reader.run([sys.executable, '-I', '-B', '-c', code, str(Path(__file__).resolve().parent),
                         str(root), str(registry_path), flight], 'runtime inventory', seconds=25)
    return json.loads(result.stdout)


def _qualification_scope_observations(plan):
    """Check original directory identities before any producer traversal.

    Missing scope remains meaningful evidence for the existing preview. A
    present replacement, symlink, or unverifiable scope cannot be traversed.
    """
    scratch = Path(plan['scratch'])
    original = _directory_metadata(scratch)
    match = (original.get('identity') == plan.get('scratch_identity') and original.get('private') is True
             if original['state'] == 'present' else None)
    result = {'scratch_state': original['state'], 'scratch_identity_match': match, 'shards': [], 'conflicts': []}
    if original['state'] != 'absent' and match is not True:
        result['conflicts'].append('Original qualification scratch directory identity changed or unavailable')
        return result
    scopes = plan.get('scopes') if isinstance(plan.get('scopes'), dict) else {}
    for name in ('c', '1', '2'):
        observed = _directory_metadata(scratch / name)
        match = (observed.get('identity') == scopes.get(name) and observed.get('private') is True
                 if observed['state'] == 'present' else None)
        result['shards'].append({'scope': name, 'state': observed['state'], 'identity_match': match})
        if observed['state'] != 'absent' and match is not True:
            result['conflicts'].append('Native shard scratch identity changed or unavailable: ' + name)
    return result


def _qualification_preview(reader, root, reports, plan_sha):
    # Contributor tooling is not part of an installed adopter helper bundle.
    # Only use the qualification producer colocated with THIS source helper.
    scripts = Path(__file__).resolve().parent
    source_tools = scripts.parents[1] / 'tools'
    producer = source_tools / 'qualify.py'
    if scripts.parent.name != 'workflow' or not producer.is_file():
        raise AuditUnavailable('Trusted source qualification preview is unavailable in this helper installation')
    code = ("import json,sys\nfrom pathlib import Path\nsys.path[:0]=[sys.argv[1],sys.argv[2]]\n"
            "from qualify import runtime_recovery,private_directory\n"
            "from repository_audit import _metadata_json,_qualification_scope_observations\nroot=Path(sys.argv[3])\n"
            "try:\n reports=private_directory(Path(sys.argv[4]),root)\n"
            " plan,digest=_metadata_json(reports/'runtime-plan.json',with_digest=True)\n"
            " if digest!=sys.argv[5] or _qualification_scope_observations(plan)['conflicts']:\n"
            "  result={'unavailable':'Original scratch or plan identity changed before preview'}\n"
            " else:\n  result=runtime_recovery(root,reports)\n"
            "except (OSError,ValueError,KeyError,TypeError) as error:\n result={'unavailable':str(error)}\n"
            "print(json.dumps(result))")
    result = reader.run([sys.executable, '-I', '-B', '-c', code, str(source_tools), str(scripts), str(root), str(reports), plan_sha],
                        'qualification runtime preview', seconds=25)
    return json.loads(result.stdout)


def _runtime_text(value):
    # Only identity-like fields are exposed; never echo the process command,
    # connection profile, arbitrary content or stderr from an observation.
    return value if isinstance(value, str) and len(value) <= 160 and re.fullmatch(r'[A-Za-z0-9_.:@+\-]+', value) else None


def _runtime_reason(value):
    if not isinstance(value, str):
        return 'Runtime evidence unavailable or malformed'
    if value.startswith('Legacy runtime has no verified creation-time generation') and 'observation failed' in value:
        return 'Legacy process or endpoint observation unavailable; exact original runtime ownership unverified'
    # These are the established observer's classifications. Arbitrary suffixes
    # (notably subprocess exceptions containing command text) remain private.
    reasons = {
        'Exact registered process identity is present': 'Exact registered process identity is present',
        'Recorded process and endpoint are absent': 'Recorded process and endpoint are absent',
        'Recorded generation previously verified absent': 'Recorded generation previously verified absent',
        'Verified registered process and endpoint absence': 'Verified registered process and endpoint absence',
        'Recorded process exited but its endpoint is occupied': 'Recorded process exited but its endpoint is occupied',
        'Recorded forward owner exited': 'Recorded forward owner exited; SSH child identity requires reconciliation',
        'Process identity changed': 'Process identity changed; preserve the current owner',
        'Another unfinished flight shares the card identity': 'Another unfinished flight shares the card identity',
        'Original local runtime ledger identity or generation binding changed': 'Original local runtime ledger identity or generation binding changed',
        'Original local runtime generation or reservation evidence is missing or changed': 'Original local runtime generation or reservation evidence is missing or changed',
        'Original local runtime ledger': 'Original local runtime ledger unavailable or changed',
        'Runtime resource is outside its authorized scope': 'Runtime resource host or authorized scope differs',
        'Runtime card owner does not match': 'Runtime card owner does not match the registered flight',
        'Connector ownership, endpoint or verified project identity changed': 'Connector ownership, endpoint or verified project identity changed',
        'Connector runtime does not match': 'Connector runtime does not match recorded checkout or local connection state',
        'Runtime generation does not match': 'Runtime generation does not match selected flight and frozen identity',
        'Legacy runtime has no verified creation-time generation': 'Legacy runtime has no verified creation-time generation; reconcile exact owner and scope',
        'Runtime registration changed during inventory': 'Runtime registration changed during inventory',
        'Runtime registered after the observed inventory': 'Runtime registered after the observed inventory',
        'Detached launch has no reconciled generation': 'Detached launch has no reconciled generation or verified startup exit',
        'Direct owner verified startup exit without registration': 'Direct owner verified startup exit without registration',
        'Original runtime launch reservation changed': 'Original runtime launch reservation changed',
        'Runtime registration has no matching original launch reservation': 'Runtime registration has no matching original launch reservation',
        'Required external runtime ledger': 'Required external runtime ledger unavailable or changed',
        'Original external runtime ledger': 'Original external runtime ledger identity or generation evidence changed',
        'Original scratch': 'Original scratch directory identity unavailable or changed',
        'Original runtime scratch is absent without a verified prior removal': 'Original runtime scratch is absent without a verified prior removal',
        'Original runtime ledger identity changed': 'Original runtime ledger identity changed',
        'Required runtime ledger unavailable': 'Required runtime ledger unavailable',
        'Native shard scratch identity changed': 'Native shard scratch identity changed or was never recorded',
        'Recorded native shard scratch is missing': 'Recorded native shard scratch is missing',
        'Native shard scratch identity unavailable': 'Native shard scratch identity unavailable',
        'Native worker remains live': 'Native worker remains live',
        'Native worker process identity changed': 'Native worker process identity changed',
        'Native worker identity unavailable': 'Native worker identity unavailable',
        'Native worker launch was not reconciled': 'Native worker launch was not reconciled',
        'Local fixture runtime teardown unresolved': 'Local fixture runtime teardown unresolved',
        'Runtime teardown unresolved': 'Runtime teardown unresolved',
        'Original qualification controller remains active': 'Original qualification controller remains active; preserve its runtime',
    }
    return next((label for prefix, label in reasons.items() if value.startswith(prefix)),
                'Runtime operation or identity evidence unavailable; inspect the original private record')


def _absolute_metadata_path(value):
    if not isinstance(value, str) or len(value) > 4096 or '\0' in value:
        return None
    try:
        encoded = os.fsencode(value)
    except (UnicodeError, ValueError):
        return None
    return value if len(encoded) <= 4096 and Path(value).is_absolute() else None


def _directory_metadata(path):
    """Filesystem existence is independent of original runtime ownership."""
    import stat
    try:
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or path != path.resolve():
            return {'state': 'unresolved', 'reason': 'Path is no longer the exact nonsymlink directory'}
        return {'state': 'present', 'identity': {'device': info.st_dev, 'inode': info.st_ino, 'uid': info.st_uid},
                'private': info.st_uid == os.geteuid() and not stat.S_IMODE(info.st_mode) & 0o077}
    except FileNotFoundError:
        try:
            if path != path.resolve():
                return {'state': 'unresolved', 'reason': 'Path is no longer the exact nonsymlink directory'}
        except (OSError, ValueError, RuntimeError):
            return {'state': 'unknown', 'reason': 'Directory metadata unavailable'}
        return {'state': 'absent'}
    except (OSError, ValueError, RuntimeError):
        return {'state': 'unknown', 'reason': 'Directory metadata unavailable'}


def _process_metadata(process, runtime):
    if not isinstance(process, dict):
        return None
    started = process.get('started')
    return {'pid': process.get('pid') if type(process.get('pid')) is int else None,
            'uid': process.get('uid') if type(process.get('uid')) is int else None,
            'started': started if isinstance(started, str) and re.fullmatch(r'[A-Z][a-z]{2} [A-Z][a-z]{2} +[0-9]{1,2} [0-9]{2}:[0-9]{2}:[0-9]{2} [0-9]{4}', started) else None,
            'identity_sha256': runtime.digest(process)}


def _runtime_generation(value, runtime):
    if not isinstance(value, dict):
        return {}
    process = _process_metadata(value.get('process'), runtime)
    child = _process_metadata(value.get('child_process'), runtime)
    return {'kind': _runtime_text(value.get('kind')), 'generation': _runtime_text(value.get('id')),
            'generation_sha256': runtime.digest(value), 'host': _runtime_text(value.get('host')),
            'checkout': _absolute_metadata_path(value.get('checkout')),
            'owner': _absolute_metadata_path(value.get('owner')),
            'scope': _absolute_metadata_path(value.get('scope')),
            'pid': process.get('pid') if process else None, 'process_identity': process, 'child_process_identity': child,
            'port': value.get('port') if type(value.get('port')) is int else None}


def _runtime_rows(raw, runtime, reader, excluded, *, record=None, historical=False):
    rows = []
    if not isinstance(raw, list):
        return rows
    for item in reader.limit(raw, MAX_RUNTIME_ROWS, 'Runtime resource observations'):
        if not _runtime_budget(reader, 'resource'):
            break
        remaining = getattr(reader, 'runtime_resources_remaining', MAX_RUNTIME_RESOURCES)
        if remaining <= 0:
            if 'Total runtime resource observations truncated' not in reader.limits:
                reader.limits.append('Total runtime resource observations truncated')
            break
        reader.runtime_resources_remaining = remaining - 1
        if not isinstance(item, dict):
            continue
        reason = item.get('reason')
        state = item.get('state') if item.get('state') in ('running', 'stopped', 'absent', 'unresolved', 'unknown') else 'unknown'
        artifact = item.get('artifact') if isinstance(item.get('artifact'), dict) else {}
        path = _absolute_metadata_path(artifact.get('identity') or item.get('record'))
        value = item.get('resource') or item.get('intent')
        row = {'kind': _runtime_text(artifact.get('runtime_kind')), 'record': path, 'state': state,
               'reason': _runtime_reason(reason), 'ownership': 'unverified', 'observed_existence': 'unknown',
               'observation': 'current' if state in ('running', 'stopped', 'absent') else 'unavailable', 'orphan_candidate': False,
               'cleanup_authorized': False, 'cleanup_eligibility': 'Requires separate owner authority and fresh lifecycle proof'}
        if historical:
            if isinstance(value, dict):
                row.update(_runtime_generation(value, runtime))
            elif artifact:
                # An older receipt can retain an artifact identity/digest even
                # when it does not embed the original generation bytes.
                row['generation_sha256'] = _runtime_text(artifact.get('runtime_sha256'))
            row.update(observation='historical', observed_existence='unknown', ownership='recorded-association', orphan_candidate=False,
                       next_action='Preserve the original receipt; recover missing generation evidence through separately authorized lifecycle proof')
            rows.append(row)
            continue
        if path:
            excluded.add(str(Path(path).parent))
        if artifact and path:
            try:
                value = _metadata_json(path)
                if runtime.digest(value) != artifact.get('runtime_sha256'):
                    raise ValueError('Runtime generation changed after inventory')
                row.update(_runtime_generation(value, runtime), ownership='verified', ownership_scope='original registered generation')
            except (OSError, ValueError, TypeError):
                row.update(state='unresolved', reason='Exact runtime generation metadata unavailable or changed after inventory')
        elif isinstance(value, dict):
            row.update(_runtime_generation(value, runtime))
            # A qualification scope or reconciled artifact may report observed
            # existence. A bare reservation remains only recorded association.
            if record is None and item.get('resource') and state in ('running', 'stopped', 'absent'):
                row['ownership'] = 'scope-associated'
        elif path and Path(path).name not in ('endpoint.json', 'monitor.json', 'connection.json', runtime.LOCAL_LEDGER_BINDING):
            try:
                generation = _metadata_json(path)
                if generation.get('schema') == 1 and generation.get('id'):
                    row.update(_runtime_generation(generation, runtime))
            except (OSError, ValueError, TypeError):
                pass
        if isinstance(value, dict):
            for field in ('owner', 'scope'):
                if row.get(field):
                    excluded.add(row[field])
        if row['state'] == 'running':
            row['observed_existence'] = 'present'
        elif row['state'] in ('stopped', 'absent'):
            if reason in ('Recorded generation previously verified absent', 'Direct owner verified startup exit without registration'):
                row['observation'] = 'historical'
            else:
                row['observed_existence'] = 'absent'
        if path and isinstance(value, dict) and artifact and row['ownership'] == 'verified':
            try:
                outcome = _metadata_json(Path(path).with_suffix('.outcome'))
                if outcome == {'record_sha256': runtime.digest(value), 'state': 'verified_absent'}:
                    row['retained_outcome'] = {'state': 'verified_absent', 'source': str(Path(path).with_suffix('.outcome'))}
            except (OSError, ValueError, TypeError):
                pass
        if isinstance(reason, str) and reason.startswith('Legacy runtime has no verified creation-time generation'):
            row['kind'] = {'endpoint.json': 'listener', 'monitor.json': 'monitor', 'connection.json': 'connector'}.get(Path(path).name if path else '')
            row['pid'] = item.get('pid') if type(item.get('pid')) is int else None
            row['port'] = item.get('port') if type(item.get('port')) is int else None
            if row['kind'] == 'connector':
                if row['port'] is not None:
                    row['kind'] = 'forward'
                elif path:
                    try:
                        connection = _metadata_json(path)
                        if row['pid'] is not None and row['pid'] == connection.get('supervisor_pid') and row['pid'] != connection.get('pid'):
                            row['kind'] = 'supervisor'
                    except (OSError, ValueError):
                        pass
            # Legacy discovery reports a candidate only after an actual process
            # or endpoint observation. Probe failures alone supply no existence.
            if 'observation failed' not in reason:
                row.update(orphan_candidate=True, observed_existence='present', observation='current')
        import socket
        row['observation_host'] = socket.gethostname()
        row['next_action'] = ('Preserve original generation evidence and request fresh independently authorized lifecycle disposition'
                              if row['ownership'] == 'verified' and row['state'] != 'unresolved'
                              else 'Investigate exact runtime ownership and missing identity observations before any separately authorized cleanup')
        rows.append(row)
    return rows


def _card_history(card_roots, record, runtime, reader, excluded, gaps, *, ambiguous=False):
    rows = []
    for owner in sorted(card_roots):
        if not _runtime_budget(reader, 'card history'):
            gaps.append('Card history observation deadline exhausted')
            break
        excluded.add(str(owner))
        directory = _directory_metadata(owner)
        if directory['state'] == 'absent':
            continue
        row = {'path': str(owner), 'state': directory['state'], 'observation': 'retained metadata only',
               'cleanup_authorized': False, 'next_action': 'Preserve private card history; independently reconcile current publication or authorized retention'}
        rows.append(row)
        try:
            status = _metadata_json(owner / 'status.json')
            if not directory.get('private') or status.get('task') != record['card']:
                raise ValueError('Snapshot owner or task does not match Registry card')
            if ambiguous:
                row.update(state='unresolved', ownership='unverified', reason='Ambiguous card association: multiple Registry flights share the card identity; snapshot task alone cannot verify flight ownership')
                gaps.append(row['reason'])
            else:
                row.update(state='recorded', ownership='recorded-association')
                row['candidate'] = _runtime_text(status.get('candidate'))
                freshness = status.get('freshness') if isinstance(status.get('freshness'), dict) else {}
                row['observed_at'] = _runtime_text(freshness.get('published_at') or status.get('updated_at') or status.get('observed_at'))
                row['freshness'] = {key: _runtime_text(freshness.get(key)) for key in ('published_at', 'activity_at', 'publisher_heartbeat_at', 'owner_expires_at')}
                row['freshness']['recorded_state'] = _runtime_text(freshness.get('state'))
                if type(freshness.get('revision')) is int:
                    row['freshness']['revision'] = freshness['revision']
                row['history_count'] = len(status['history']) if isinstance(status.get('history'), list) else None
                row['recorded_verdict'] = (status.get('verdict') if status.get('verdict') in
                    ('Pending', 'APPROVE', 'APPROVE_WITH_NITS', 'APPROVE_WITH_OBSERVATIONS', 'REVISE', 'CHECKS_PASSED') else None)
                row['verdict_candidate'] = _runtime_text(status.get('verdict_candidate'))
                workflow_version = status.get('workflow_version')
                if workflow_version in ('legacy-v1', 'ui-after-plan-v1'):
                    row['workflow_version'] = workflow_version
                review = status.get('review_policy')
                if isinstance(review, dict) and all(type(review.get(key)) is bool for key in ('code_review', 'detailed_evidence', 'evidence_review')):
                    row['review_policy'] = {key: review[key] for key in ('code_review', 'detailed_evidence', 'evidence_review')}
                    row['review_policy_revision'] = _runtime_text(status.get('review_policy_revision'))
                stage_names = ('Plan', 'Interactive UI Approval', 'Implement', 'Cheap Tests', 'Independent Code Review',
                               'Authoritative Gates', 'Skeptical Evidence Review', 'Final Verdict', 'PR & Merge')
                stages = status.get('stages')
                if isinstance(stages, dict):
                    row['stages'] = {name: stages[name] for name in stage_names
                                     if stages.get(name) in ('completed', 'current', 'skipped', 'pending')}
                clocks = status.get('stage_updated_at')
                if isinstance(clocks, dict):
                    row['stage_updated_at'] = {name: _runtime_text(clocks.get(name)) for name in stage_names if name in clocks}
                if isinstance(status.get('events'), list):
                    row['event_count'] = len(status['events'])
        except (OSError, ValueError, TypeError):
            row.update(state='unavailable', reason='Retained card snapshot is missing, unreadable or mismatched')
            gaps.append(row['reason'] + ': ' + str(owner))
        binding_path = owner / runtime.LOCAL_LEDGER_BINDING
        try:
            binding = _metadata_json(binding_path)
            if binding.get('owner') != str(owner) or binding.get('ledger') != str(owner / 'runtime-resources'):
                raise ValueError('Binding scope mismatch')
            prior = {key: binding.get(key) for key in ('host', 'owner_identity', 'ledger_identity')}
            def identity_fields(value):
                return {key: value.get(key) for key in ('device', 'inode') if type(value.get(key)) is int} if isinstance(value, dict) else None
            row['ledger_binding'] = {'path': str(binding_path), 'sha256': runtime.digest(binding),
                                     'ownership': 'unverified' if ambiguous else 'recorded-association',
                                     'recorded_host': _runtime_text(prior['host']),
                                     'recorded_owner_identity': identity_fields(prior['owner_identity']),
                                     'recorded_ledger_identity': identity_fields(prior['ledger_identity'])}
            observed = runtime.local_ledger_identity(owner, owner / 'runtime-resources')
            row['ledger_binding'].update(observed_host=observed['host'], observed_owner_identity=observed['owner_identity'],
                                         observed_ledger_identity=observed['ledger_identity'])
            try:
                runtime.verify_local_ledger(owner)
                row['ledger_binding']['state'] = 'verified'
            except (OSError, ValueError, KeyError, TypeError):
                prior_owner, prior_ledger = prior['owner_identity'], prior['ledger_identity']
                reboot = (isinstance(prior_owner, dict) and isinstance(prior_ledger, dict)
                          and prior['host'] == observed['host']
                          and all(prior[key].get('inode') == observed[key]['inode'] and prior[key].get('device') != observed[key]['device']
                                  for key in ('owner_identity', 'ledger_identity'))
                          and prior_owner.get('device') == prior_ledger.get('device')
                          and observed['owner_identity']['device'] == observed['ledger_identity']['device'])
                row['ledger_binding'].update(state='unresolved', device_only_change_observed=bool(reboot),
                    reason='Original card ledger binding does not verify; device-only identity change may require reboot reconciliation' if reboot
                    else 'Original card ledger binding or generation evidence does not verify',
                    next_action='Use lifecycle reconcile-runtime-ledger only with exact verified idle generation proof and separate owner decision')
                gaps.append(row['ledger_binding']['reason'])
        except FileNotFoundError:
            row.setdefault('ledger_binding', {'path': str(binding_path), 'state': 'unavailable', 'reason': 'Original runtime ledger binding missing'})
            row['ledger_binding']['state'] = 'unavailable'
            gaps.append('Original local runtime ledger binding or its directory is missing')
        except (OSError, ValueError, KeyError, TypeError):
            row.setdefault('ledger_binding', {'path': str(binding_path)})
            row['ledger_binding'].update(state='unresolved', reason='Original card ledger metadata or directory identity unavailable')
            gaps.append(row['ledger_binding']['reason'])
        try:
            files, truncated = _exact_children(owner, ('runtime-resources.reconciliation-',), MAX_QUALIFICATION_PLANS)
            if truncated:
                gaps.append('Card ledger reconciliation history enumeration truncated')
            row['reconciliation_history'] = []
            for path in files:
                if not _runtime_budget(reader, 'card ledger reconciliation history'):
                    gaps.append('Card ledger reconciliation history observation deadline exhausted')
                    break
                try:
                    receipt = _metadata_json(path)
                    old, new = receipt['original_binding'], receipt['renewed_binding']
                    decision = receipt['decision']
                    if not all(isinstance(value, dict) for value in (old, new, decision)):
                        raise ValueError('Malformed reconciliation binding or decision')
                    if ambiguous and decision.get('flight') != record['flight']:
                        continue
                    digest = runtime.digest(old)
                    if (receipt.get('schema') != 1 or path.name != 'runtime-resources.reconciliation-' + digest + '.json'
                            or old.get('owner') != str(owner) or new.get('owner') != str(owner)
                            or decision.get('flight') != record['flight'] or decision.get('repository') != record['repository']
                            or decision.get('original_binding_sha256') != digest):
                        raise ValueError('Receipt identity mismatch')
                    row['reconciliation_history'].append({'path': str(path), 'state': 'recorded', 'observation': 'historical',
                        'original_binding_sha256': digest, 'renewed_binding_sha256': runtime.digest(new),
                        'candidate': _runtime_text(decision.get('candidate'))})
                except (OSError, ValueError, TypeError, KeyError):
                    reason = 'Reconciliation history unavailable or mismatched'
                    row['reconciliation_history'].append({'path': str(path), 'state': 'unresolved', 'reason': reason})
                    gaps.append(reason + ': ' + str(path))
        except (OSError, ValueError):
            gaps.append('Retained ledger reconciliation history unavailable: ' + str(owner))
    if not rows:
        gaps.append('No retained local card directory observed; card history and remote publication are unknown')
    return rows


def _qualification_observation_shape(raw):
    """Validate list/record structure without resolving recorded pathnames."""
    def entries(container, name):
        rows = container.get(name, [])
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError('Malformed qualification ' + name + ' entries')
        return rows

    def blockers(container):
        values = container.get('blockers', [])
        if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
            raise ValueError('Malformed qualification blockers entries')

    def resources(container):
        for row in entries(container, 'resources'):
            if any(row.get(key) is not None and not isinstance(row[key], dict)
                   for key in ('resource', 'intent', 'artifact')):
                raise ValueError('Malformed qualification resource record')

    blockers(raw)
    for worker in entries(raw, 'workers'):
        if worker.get('record') is not None and not isinstance(worker['record'], dict):
            raise ValueError('Malformed qualification worker record')
    for name in ('scopes', 'local_scopes'):
        for scope in entries(raw, name):
            blockers(scope)
            resources(scope)
            if name == 'local_scopes':
                for ledger in entries(scope, 'ledgers'):
                    resources(ledger)


def _qualification_observations(raw, runtime, reader, excluded, *, historical=False):
    _qualification_observation_shape(raw)
    # Producer data includes raw process commands, command failures and receipts;
    # project only states, scope identities, and bounded known reasons.
    result = {'blockers': [_runtime_reason(x) for x in reader.limit(raw.get('blockers', []), MAX_RUNTIME_ROWS, 'Qualification blockers')],
              'workers': [], 'scopes': [], 'local_scopes': []}
    for worker in reader.limit(raw.get('workers', []), MAX_RUNTIME_ROWS, 'Qualification workers'):
        if not _runtime_budget(reader, 'qualification worker'):
            break
        entry = {'scope': _runtime_text(worker.get('scope')), 'state': _runtime_text(worker.get('state'))}
        saved = worker.get('record') or {}
        if type(saved.get('exit_code')) is int:
            entry['recorded_exit_code'] = saved['exit_code']
        entry['process_identity'] = _process_metadata(saved.get('process'), runtime)
        entry['observation'] = 'historical' if historical or entry['state'] == 'terminal' else 'current'
        result['workers'].append(entry)
    for name in ('scopes', 'local_scopes'):
        for scope in reader.limit(raw.get(name, []), MAX_RUNTIME_ROWS, 'Qualification ' + name):
            if not _runtime_budget(reader, 'qualification scope'):
                break
            path = _absolute_metadata_path(scope.get('scope'))
            if path and not historical:
                excluded.add(path)
            entry = {'scope': path, 'resources': _runtime_rows(scope.get('resources', []), runtime, reader, excluded, historical=historical),
                     'blockers': [_runtime_reason(x) for x in reader.limit(scope.get('blockers', []), MAX_RUNTIME_ROWS, 'Qualification scope blockers')]}
            if type(scope.get('clean')) is bool:
                entry['recorded_clean'] = scope['clean']
            if name == 'local_scopes':
                entry['ledgers'] = []
                for ledger in reader.limit(scope.get('ledgers', []), MAX_RUNTIME_ROWS, 'Local fixture runtime ledgers'):
                    if not _runtime_budget(reader, 'qualification local ledger'):
                        break
                    ledger_path = _absolute_metadata_path(ledger.get('ledger'))
                    if ledger_path and not historical:
                        excluded.add(ledger_path)
                    entry['ledgers'].append({'ledger': ledger_path,
                        'resources': _runtime_rows(ledger.get('resources', []), runtime, reader, excluded, historical=historical)})
            result[name].append(entry)
    return result


def _explicit_qualification_documents(documents, runtime, reader, excluded, gaps, repository, checkout_owners, evidence_roots):
    import platform
    rows = []
    for path, kind, value, digest, source in documents:
        if source['qualification'] != 'qualified':
            gaps.append('Explicit qualification metadata unqualified: ' + str(path) + ': ' + source['limit'])
            continue
        if not _runtime_budget(reader, 'explicit qualification document'):
            gaps.append('Explicit qualification metadata observation deadline exhausted: ' + str(path))
            continue
        try:
            before_limits = len(reader.limits)
            scratch = value['scratch']
            row = {'source': str(path), 'attempt': _runtime_text(value['attempt']), 'scratch': scratch,
                   'state': 'unresolved', 'ownership': 'unverified', 'scratch_state': 'unknown', 'orphan_candidate': False,
                   'cleanup_authorized': False, 'cleanup_eligibility': 'Requires separate owner authority and fresh producer recovery proof',
                   'next_action': 'Preserve exact qualification evidence; independently verify scope and owner before recovery',
                   'cleanup_history': [], 'preview': {'state': 'unavailable', 'reason': 'Explicit metadata only; no sibling or current process observation'}}
            if kind == 'receipt':
                row['reason'] = 'Explicit historical qualification receipt provides recorded outcomes only; plan and current owner remain unverified'
                row['cleanup_history'].append({'path': str(path), 'state': 'recorded', 'observation': 'historical', 'receipt_sha256': digest,
                    'scratch_disposition': value['scratch_disposition'], 'recorded_clean': value['clean'],
                    **_qualification_observations(value, runtime, reader, excluded, historical=True)})
            else:
                row.update(plan=str(path), plan_sha256=digest, candidate=_runtime_text(value.get('candidate')),
                           recorded_checkout=_absolute_metadata_path(value.get('checkout')), host=_runtime_text(value.get('host')),
                           controller_identity=_process_metadata(value.get('controller'), runtime), state='unknown', flight=None)
                if value.get('common_dir') != repository['git_common_dir']:
                    row['reason'] = 'Explicit qualification plan clone identity does not match this audit'
                elif value.get('host') != platform.node() or value.get('uid') != os.geteuid():
                    row['reason'] = 'Explicit qualification plan host or user differs; current scratch state unknown'
                else:
                    observed = _directory_metadata(Path(scratch))
                    row['scratch_state'] = observed['state']
                    row['scratch_identity_match'] = (observed.get('identity') == value.get('scratch_identity') and observed.get('private') is True
                                                     if observed['state'] == 'present' else None)
                    owners = checkout_owners.get(value.get('checkout'), [])
                    flight = owners[0] if len(owners) == 1 else None
                    # A second observation under a registered evidence root is
                    # already covered by its flight-qualified inventory. External
                    # plan metadata cannot independently verify a flight owner.
                    associated = path.name == 'runtime-plan.json' and _in_qualification_evidence(path.parent, evidence_roots.get(flight))
                    if associated and row['scratch_identity_match'] is not False:
                        row.update(ownership='recorded-association', flight=flight)
                    else:
                        row['orphan_candidate'] = observed['state'] == 'present'
                    row['reason'] = 'Explicit qualification plan is retained metadata; verify original scope and owner independently'
            rows.append(row)
            source['runtime_projection'] = ('recorded' if before_limits == len(reader.limits) else 'partial')
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
            source.update(qualification='unqualified', runtime_projection='unavailable',
                          limit='Explicit qualification metadata observations malformed or unavailable')
            gaps.append(source['limit'] + ': ' + str(path))
    return rows


def _in_qualification_evidence(reports_dir, root):
    return root is not None and (reports_dir == root or reports_dir.parent == root and reports_dir.name.startswith('collect-')
                                 or reports_dir.name == 'reports' and reports_dir.parent.parent == root
                                 and reports_dir.parent.name.startswith('check-'))


def _qualification_plans(record, excluded, gaps, metadata_deadline, *, repository, checkout_owners, evidence_roots):
    """Read each original plan once, protecting known scratch before optional runtime observation."""
    import platform
    rows, plans = [], []
    if time.monotonic() >= metadata_deadline:
        gaps.append('Qualification metadata deadline exhausted; recorded scratch containment is partial')
        return rows, plans, False
    evidence = _absolute_metadata_path(record['configuration']['values'].get('evidence_dir'))
    if not evidence:
        gaps.append('No confirmed private evidence root for qualification runtime observations')
        return rows, plans, False
    evidence = Path(evidence)
    try:
        attempts, truncated = _exact_children(evidence, ('check-', 'collect-'), MAX_QUALIFICATION_PLANS)
    except FileNotFoundError:
        gaps.append('Configured private qualification evidence root absent: ' + str(evidence))
        return rows, plans, True
    except (OSError, ValueError, RuntimeError):
        gaps.append('Configured private qualification evidence root unavailable: ' + str(evidence))
        return rows, plans, False
    complete = not truncated
    if truncated:
        gaps.append('Qualification attempt enumeration truncated: ' + str(evidence))
    reports = [evidence, *[attempt / 'reports' if attempt.name.startswith('check-') else attempt for attempt in attempts]]
    for reports_dir in reports:
        if time.monotonic() >= metadata_deadline:
            gaps.append('Qualification metadata deadline exhausted; recorded scratch containment is partial')
            complete = False
            break
        plan_path = reports_dir / 'runtime-plan.json'
        try:
            plan, plan_sha = _metadata_json(plan_path, with_digest=True)
        except FileNotFoundError:
            continue
        except (OSError, ValueError, RuntimeError):
            rows.append({'plan': str(plan_path), 'state': 'unknown', 'reason': 'Private qualification runtime plan cannot be observed',
                         'ownership': 'unverified', 'cleanup_authorized': False, 'next_action': 'Preserve and recover the original qualification plan'})
            complete = False
            continue
        scratch = _absolute_metadata_path(plan.get('scratch'))
        row = {'plan': str(plan_path), 'attempt': _runtime_text(plan.get('attempt')), 'candidate': _runtime_text(plan.get('candidate')),
               'host': _runtime_text(plan.get('host')), 'scratch': scratch, 'plan_sha256': plan_sha,
               'recorded_checkout': _absolute_metadata_path(plan.get('checkout')),
               'controller_identity': None, 'state': 'unknown', 'ownership': 'unverified',
               'orphan_candidate': False, 'scratch_state': 'unknown', 'cleanup_authorized': False,
               'cleanup_eligibility': 'Requires separate owner authority and fresh producer recovery proof',
               'next_action': 'Preserve qualification evidence and scratch pending exact producer recovery and separate owner authorization',
               'cleanup_history': [], 'preview': {'state': 'unavailable'}}
        rows.append(row)
        bound_flights = checkout_owners.get(plan.get('checkout'), []) if isinstance(plan.get('checkout'), str) else []
        flight_id = record['flight']
        plan_in_recorded_evidence = _in_qualification_evidence(reports_dir, evidence_roots.get(flight_id))
        associated = flight_id is not None and bound_flights == [flight_id] and plan_in_recorded_evidence
        row['flight'] = flight_id if associated else None
        if (plan.get('schema') != 2 or not scratch or not Path(scratch).name.startswith('fc-q-')
                or plan.get('common_dir') != repository['git_common_dir']):
            row['reason'] = 'Qualification plan scope or clone identity is unverified'
            complete = False
            continue
        # Retain the path protection even when the original flight, host, or
        # current process observation cannot establish cleanup ownership.
        excluded.add(scratch)
        local_host = plan.get('host') == platform.node() and plan.get('uid') == os.geteuid()
        if not associated:
            row['reason'] = ('Qualification plan checkout is shared by multiple Registry flights; exact historical owner is unverified'
                             if len(bound_flights) > 1 else 'Qualification plan checkout is outside this flight association or owner is unverified')
            gaps.append(row['reason'])
        if not local_host:
            row['reason'] = 'Qualification scratch host or user differs; current runtime observation unavailable'
            gaps.append(row['reason'])
        observed = _directory_metadata(Path(scratch)) if local_host else {'state': 'unknown'}
        row['scratch_state'] = observed['state']
        row['scratch_identity_match'] = (observed.get('identity') == plan.get('scratch_identity') and observed.get('private') is True
                                         if observed['state'] == 'present' else None)
        if associated:
            row['ownership'] = 'recorded-association'
        elif local_host and observed['state'] == 'present':
            row['orphan_candidate'] = not bound_flights or len(bound_flights) > 1 or not plan_in_recorded_evidence
        if observed['state'] == 'present' and row['scratch_identity_match'] is False:
            row.update(ownership='unverified', orphan_candidate=True, state='unresolved', reason='Original qualification scratch identity changed')
        plans.append((reports_dir, plan, row, associated, local_host))
    return rows, plans, complete


def _qualification_reports(reader, root, plans, runtime, excluded, gaps):
    """Enrich the already protected plan observations with optional producer history and preview."""
    for reports_dir, plan, row, associated, local_host in plans:
        if not _runtime_budget(reader, 'qualification plan'):
            gaps.append('Qualification runtime observation deadline exhausted')
            row['preview']['reason'] = 'Qualification runtime observation deadline exhausted'
            continue
        scratch, plan_sha = row['scratch'], row['plan_sha256']
        row['controller_identity'] = _process_metadata(plan.get('controller'), runtime)
        row['ledgers'] = []
        ledgers = plan.get('ledgers') if isinstance(plan.get('ledgers'), dict) else {}
        for name in ('c', '1', '2'):
            ledger = reports_dir / 'runtime-resources' / name
            current = _directory_metadata(ledger)
            saved = ledgers.get(name)
            row['ledgers'].append({'scope': name, 'path': str(ledger), 'state': current['state'],
                'identity_match': (saved == {'path': str(ledger), 'identity': current.get('identity')} and current.get('private') is True
                                   if local_host and current['state'] == 'present' else None)})
        try:
            history, history_truncated = _exact_children(reports_dir, ('runtime-cleanup.json', 'runtime-recovery-'), MAX_QUALIFICATION_PLANS)
            if history_truncated:
                gaps.append('Qualification runtime cleanup history enumeration truncated')
            for path in history:
                if not _runtime_budget(reader, 'qualification cleanup history'):
                    gaps.append('Qualification cleanup history observation deadline exhausted')
                    break
                try:
                    receipt = _metadata_json(path)
                    if (_qualification_document_kind(receipt) != 'receipt' or receipt.get('attempt') != plan.get('attempt')
                            or receipt.get('scratch') != scratch):
                        raise ValueError('Qualification receipt outcome or identity is unverified')
                    row['cleanup_history'].append({'path': str(path), 'state': 'recorded', 'observation': 'historical',
                        'scratch_disposition': _runtime_text(receipt['scratch_disposition']), 'recorded_clean': receipt['clean'],
                        **_qualification_observations(receipt, runtime, reader, excluded, historical=True)})
                except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
                    reason = 'Original cleanup receipt outcome unavailable or mismatched'
                    row['cleanup_history'].append({'path': str(path), 'state': 'unresolved', 'reason': reason})
                    gaps.append(reason + ': ' + str(path))
        except (OSError, ValueError, RuntimeError):
            gaps.append('Qualification cleanup history unavailable: ' + str(reports_dir))
        if not associated or not local_host:
            row['preview']['reason'] = 'Original flight ownership or local host identity is unverified; no current process preview attempted'
            continue
        scopes = _qualification_scope_observations(plan)
        row.update(scratch_state=scopes['scratch_state'], scratch_identity_match=scopes['scratch_identity_match'], shards=scopes['shards'])
        if scopes['conflicts']:
            reason = '; '.join(scopes['conflicts'])
            row.update(state='unresolved', ownership='unverified', reason=reason,
                       orphan_candidate=row['scratch_state'] == 'present' or any(shard['state'] == 'present' for shard in scopes['shards'] if shard['identity_match'] is False))
            row['preview']['reason'] = 'Original scope identity is unverified; no current process preview attempted'
            gaps.append(reason)
            continue
        try:
            preview = _qualification_preview(reader, root, reports_dir, plan_sha)
            if preview.get('unavailable'):
                row['preview']['reason'] = _runtime_reason(preview['unavailable'])
                raise ValueError('Qualification preview unavailable')
            if preview.get('attempt') != plan.get('attempt') or preview.get('scratch') != scratch or preview.get('plan_sha256') != plan_sha:
                raise ValueError('Qualification preview identity mismatch')
            before_limits = len(reader.limits)
            projected = _qualification_observations(preview, runtime, reader, excluded)
            complete_projection = len(reader.limits) == before_limits and getattr(reader, 'runtime_resources_remaining', 1) > 0
            row['preview'] = {'state': 'observed', **projected}
            runtime_rows = [item for group in ('scopes', 'local_scopes') for scope in projected[group]
                            for item in scope['resources']]
            runtime_rows.extend(item for scope in projected['local_scopes'] for ledger in scope.get('ledgers', [])
                                for item in ledger['resources'])
            unresolved = (projected['blockers'] or any(item['state'] in ('unresolved', 'unknown', 'running') for item in runtime_rows)
                          or any(scope.get('recorded_clean') is False or scope['blockers'] for scope in projected['local_scopes']))
            if not complete_projection:
                row.update(state='unresolved', reason='Qualification preview projection incomplete within bounded runtime observation coverage')
            elif unresolved:
                row.update(state='unresolved', reason='Original qualification cleanup remains unresolved; see producer preview blockers and runtime scopes')
            elif row['scratch_state'] == 'absent':
                row.update(state='absent', reason='Producer preview reports no current teardown blockers; original scratch absent')
            else:
                row.update(state='unresolved', reason='Original qualification scratch remains present; no disposal was requested')
        except (AuditUnavailable, OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
            row['preview'].setdefault('reason', 'Current producer preview unavailable; recover original controller and trusted source helper observation')
            row.setdefault('reason', 'Original qualification cleanup status is unknown without producer preview')
            gaps.append(row['preview']['reason'])
        # A recorded removed receipt is historical context only. Missing scratch
        # without a successful producer preview remains a recovery obligation.
        if row['scratch_state'] == 'absent' and row['preview']['state'] != 'observed':
            row['state'] = 'unresolved'
            row['reason'] = 'Original qualification scratch is absent; current verified removal proof unavailable'


def _runtime_report(reader, root, registry, records, foreign, excluded, association_coverage, repository, runtime_documents, registry_records):
    import socket
    report = {'observed_at': _now(), 'observer_host': socket.gethostname(), 'flights': [], 'evidence_gaps': [], 'explicit_qualification': [],
              'cleanup_authorized': False}
    if association_coverage['status'] != 'observed' or not association_coverage.get('registry_present', True):
        report['evidence_gaps'].append('Registry unavailable; no runtime ownership inferred')
    elif not records:
        report['evidence_gaps'].append('No matching Registry flight records observed; no runtime ownership inferred')
    if foreign:
        report['evidence_gaps'].append('Foreign-clone Registry runtime observations unavailable in this checkout: ' + ', '.join(x['flight'] for x in reader.limit(foreign, MAX_RUNTIME_FLIGHTS, 'Foreign clone runtime associations')))
    report['evidence_gaps'].append('Browser-machine SSH/renderer observations are unavailable outside local registered connection state; missing observations do not establish absence')
    # Preserve existing card and connection state even if the observer fails.
    if registry is not None:
        excluded.update((str(registry.directory.parent / 'tasks'), str(registry.directory.parent.parent / 'connections')))
    if os.environ.get('FLIGHTCHECK_STATE_DIR'):
        excluded.add(str(Path(os.environ['FLIGHTCHECK_STATE_DIR']).resolve()))
    checkout_owners = {}
    evidence_roots = {}
    card_associations = {}
    checkout_associations = {}
    # An explicitly selected Registry may contain records from several clones.
    # Its shared task directory can still be ambiguous across those records.
    for association in registry_records:
        card_associations[association['card']] = card_associations.get(association['card'], 0) + 1
        for item in [association['checkout'], *association['children']]:
            checkout_associations.setdefault(item['path'], set()).add(association['flight'])
    for record in records:
        root_path = _absolute_metadata_path(record['configuration']['values'].get('evidence_dir'))
        if root_path:
            evidence_roots[record['flight']] = Path(root_path)
        for item in [record['checkout'], *record['children']]:
            checkout_owners.setdefault(item['path'], []).append(record['flight'])
    selected = reader.limit(records, MAX_RUNTIME_FLIGHTS, 'Registry runtime flights')
    metadata_complete = (len(selected) == len(records) and not foreign and association_coverage['status'] == 'observed'
                         and association_coverage.get('registry_present', True))
    metadata_deadline = time.monotonic() + QUALIFICATION_METADATA_SECONDS
    flights = []
    for record in selected:
        row = {'flight': record['flight'], 'card': record['card'], 'lifecycle': record['lifecycle']['state'],
               'checkout_host': _runtime_text(record['checkout'].get('execution_host')), 'resources': [], 'card_history': [],
               'qualification': [], 'state': 'unknown', 'evidence_gaps': [], 'cleanup_authorized': False}
        report['flights'].append(row)
        gaps = row['evidence_gaps']
        gaps.append('Browser-machine runtime beyond local registered connection observations is unavailable; absence is unknown')
        observations, plans, complete = _qualification_plans(record, excluded, gaps, metadata_deadline,
            repository=repository, checkout_owners=checkout_owners, evidence_roots=evidence_roots)
        row['qualification'] = observations
        metadata_complete = metadata_complete and complete
        flights.append((record, row, plans))
    report['qualification_metadata'] = {'state': 'observed' if metadata_complete else 'partial',
        'scope': 'Bounded original plans in recorded flight evidence roots', 'deadline_seconds': QUALIFICATION_METADATA_SECONDS}
    if not metadata_complete:
        report['evidence_gaps'].append('Automatic qualification scratch containment is partial; unverified qualification scratch destinations are excluded from report publication')
    previous = sys.dont_write_bytecode
    try:
        sys.dont_write_bytecode = True
        from flight_lifecycle import _runtime_card_roots, _runtime_module
        runtime = _runtime_module()
    except (OSError, ImportError, ValueError):
        report['evidence_gaps'].append('Trusted local runtime observation helper unavailable')
        for _, row, plans in flights:
            row['evidence_gaps'].append('Trusted local runtime observation helper unavailable')
            for _, _, qualification, _, _ in plans:
                qualification['preview']['reason'] = 'Trusted local runtime observation helper unavailable'
        return report
    finally:
        sys.dont_write_bytecode = previous
    for record, row, plans in flights:
        gaps = row['evidence_gaps']
        if not _runtime_budget(reader, 'flight'):
            gaps.append('Runtime observation deadline exhausted')
            for _, _, qualification, _, _ in plans:
                qualification['preview']['reason'] = 'Runtime observation deadline exhausted'
            continue
        card_roots = None
        try:
            # Task card IDs are canonical single path components (task_details.task_id).
            # A historical Registry association alone does not qualify arbitrary paths.
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', record['card']):
                raise ValueError('Invalid recorded task card ID')
            card_roots = _runtime_card_roots(registry, record)
            excluded.update(str(x) for x in card_roots)
            source = _runtime_inventory(reader, root, registry.directory, record['flight'])
            if source.get('flight') != record['flight'] or not isinstance(source.get('resources'), list):
                raise ValueError('Inventory flight mismatch')
            before_limits = len(reader.limits)
            row['resources'] = _runtime_rows(source['resources'], runtime, reader, excluded, record=record)
            row['state'] = 'observed' if before_limits == len(reader.limits) else 'partial'
            if row['state'] == 'partial':
                gaps.append('Runtime resource observations truncated within bounded coverage')
            if not row['resources']:
                gaps.append('No matching local registered runtime observations; running or stopped resources elsewhere remain unknown')
            for resource in row['resources']:
                if (card_associations.get(record['card'], 0) > 1 and resource['ownership'] == 'verified'
                        and checkout_associations.get(resource.get('checkout')) != {record['flight']}):
                    resource['ownership'] = 'unverified'
                    resource['ownership_scope'] = 'Ambiguous recorded task identity without an independently unique checkout association'
                    resource['next_action'] = 'Reconcile exact generation and flight ownership before any separately authorized cleanup'
                    gaps.append(resource['ownership_scope'])
                if resource['state'] in ('unknown', 'unresolved'):
                    gaps.append(resource['reason'])
                if resource.get('host') and resource['host'] != report['observer_host']:
                    gaps.append('Recorded resource belongs to another host; current process and endpoint observation unavailable')
        except (AuditUnavailable, OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, subprocess.SubprocessError):
            if card_roots is None:
                gaps.append('Recorded card path identity unavailable or invalid; no card runtime or history inferred')
            else:
                gaps.append('Existing lifecycle runtime inventory unavailable for this flight; ownership and liveness remain unknown')
        if row['checkout_host'] != report['observer_host']:
            gaps.append('Recorded checkout host is different or unavailable; local process inventory cannot establish remote browser or worker state')
        if card_roots is not None:
            try:
                row['card_history'] = _card_history(card_roots, record, runtime, reader, excluded, gaps,
                                                    ambiguous=card_associations.get(record['card'], 0) > 1)
            except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
                gaps.append('Retained card history unavailable or malformed')
        try:
            _qualification_reports(reader, root, plans, runtime, excluded, gaps)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
            gaps.append('Retained qualification evidence unavailable or malformed')
        if not row['qualification']:
            gaps.append('No bounded original qualification runtime plan observed; interrupted fixture history and scratch elsewhere remain unknown')
    if runtime_documents:
        report['explicit_qualification'] = _explicit_qualification_documents(runtime_documents, runtime, reader, excluded, report['evidence_gaps'],
                                                                             repository, checkout_owners, evidence_roots)
    return report



def _enrich_report(report, reader, root, records, refs, worktrees, remotes, policy, context):
    repository = report['repository']['id']; common = report['repository']['git_common_dir']
    pulls, provider = _provider_inventory(reader, repository, report.pop('_remote_enabled'))
    report['coverage']['provider'] = provider
    dependencies, context_roots, context_sources = context
    report['coverage']['explicit_context'] = context_sources
    excluded = {str(root), common, report.pop('_registry_root'), *context_roots, *report.pop('_runtime_roots')}
    for record in records:
        excluded.update(x['path'] for x in [record['checkout'], *record['children']])
        evidence_root = record['configuration']['values'].get('evidence_dir')
        if isinstance(evidence_root, str) and Path(evidence_root).is_absolute():
            excluded.add(evidence_root)
        for obligation in retained_artifacts(record):
            excluded.update(obligation.get('reservations', {}).get('paths', []))
    integration_observations, delivery_observations = {}, {}
    integration_records = [x for x in records if x['repository']['id'] == repository
                           and x['repository']['git_common_dir'] == common]
    for row in report['artifacts']:
        path = row['identity'].get('path')
        if path:
            excluded.add(path)
        row['dependencies'] = [x for x in dependencies
                               if (x['target'] == path and x.get('artifact_kind') in (None, 'worktree'))
                               or (row['kind'] == 'local_branch' and x.get('artifact_kind') == 'local_branch'
                                   and x['target'] == row['identity'].get('ref'))]
        row['associations'], matched = _associations(row, pulls, repository)
        if row['kind'] in ('worktree', 'recorded_checkout') and not row['state'].get('available', True):
            row['filesystem'] = _remnant(path, reader.deadline)
        else:
            row['filesystem'] = {'status': 'git_checkout' if path else 'not_applicable', 'metadata_only': True, 'followed_symlinks': False}
        # Direct Registry delivery and bulk associations are independent
        # observations. Keep each proof paired with the target it assessed.
        outcomes = [(row['integration'], row['target'])] if row['integration'].get('verified') else []
        oid = row['identity'].get('oid')
        if matched and oid:
            for pull in matched:
                # A source/merge/target observation is shared by local, live,
                # cached and checkout rows, and by duplicate provider entries.
                # Association provenance remains on each row; repeated process
                # launches cannot improve the same exact preservation proof.
                head, base = pull.get('head') or {}, pull.get('base') or {}
                target = _actual_target(reader, root, base.get('ref'), remotes, repository, row['local_comparison'])
                declared_bases = tuple(sorted({x.get('checkout_guard', {}).get('base', {}).get('commit') or ''
                                              for x in integration_records if x.get('delivery', {}).get('head') == head.get('sha')}))
                source_key = (common, repository, oid, (head.get('repo') or {}).get('full_name'),
                              head.get('ref'), head.get('sha'), (base.get('repo') or {}).get('full_name'),
                              base.get('ref'), pull.get('merge_commit_sha'), declared_bases,
                              pull.get('merged') is True or bool(pull.get('merged_at')))
                try:
                    if source_key not in delivery_observations:
                        delivery_observations[source_key] = _associated_delivery(reader, root, oid, pull, integration_records)
                    delivered = delivery_observations[source_key]
                    if delivered:
                        # A reused preservation result never replaces the
                        # provenance of the particular provider association.
                        delivery = dict(delivered, pull_request=pull['number'])
                        key = (common, repository, delivery['source_base'], delivery['head'],
                               delivery['merge_commit'], delivery['target'], delivery['method'],
                               target.get('ref'), target.get('oid'), target.get('endpoint'), target.get('freshness'))
                        if key not in integration_observations:
                            integration_observations[key] = _integration(reader, root, delivery['head'], {'flight': 'provider-associated'}, target, delivery)
                        value = dict(integration_observations[key])
                        # Preserve the original PR head in its shared proof;
                        # the audited ref may instead name the exact merge.
                        value['audited_tip'] = oid
                        if 'delivery' in value:
                            value['delivery'] = dict(value['delivery'], pull_request=pull['number'])
                        outcomes.append((value, target))
                    elif pull.get('merged') is True or pull.get('merged_at'):
                        outcomes.append((_unknown('Exact merged integration/source-base objects or identity unavailable locally; no fetch'), target))
                except AuditUnavailable as error:
                    outcomes.append((_unknown(str(error)), target))
        if outcomes:
            row['integration'], row['target'] = next((x for x in outcomes if x[0].get('verified')), outcomes[0])
        row['association_limit'] = None if row['associations'] else 'No supported issue/PR association observed; naming never supplies authority'
        row['recommendation_details'] = _detail(row)
    branches = {}
    for row in report['artifacts']:
        ref = row['identity'].get('ref', '')
        if row['kind'] == 'local_branch':
            name, source = ref.removeprefix('refs/heads/'), 'local'
        elif row['kind'] == 'remote_branch':
            name, source = ref.removeprefix('refs/heads/'), 'live'
        elif row['kind'] == 'remote_tracking_ref' and not row['state'].get('symbolic_target'):
            name, source = ref.removeprefix('refs/remotes/').partition('/')[2], 'cached'
        else:
            continue
        group = branches.setdefault(name, {'name': name, 'local': None, 'live': [], 'cached': [], 'artifact_ids': []})
        observation = dict(row['identity'], artifact_id=row['id'])
        if source == 'local': group[source] = observation
        else: group[source].append(observation)
        group['artifact_ids'].append(row['id'])
    for group in branches.values():
        def relation(a, b):
            return 'unobserved_or_absent' if not a or not b else 'equal' if a.get('oid') == b.get('oid') else 'different'
        live = group['live'][0] if len(group['live']) == 1 else None
        cached = group['cached'][0] if len(group['cached']) == 1 else None
        group['relationships'] = {'local_live': relation(group['local'], live), 'cached_live': relation(cached, live),
                                  'local_cached': relation(group['local'], cached)}
    report['branches'] = [branches[key] for key in sorted(branches)]
    default = policy.get('default_branch') or next((x['configuration']['values'].get('default_branch') for x in records), None)
    report['main_observations'] = branches.get(default, {'name': default, 'local': None, 'live': [], 'cached': []})
    report['coverage']['reconciled_branch_names'] = len(branches)
    try:
        history = _history(reader, root, report['artifacts'], refs, worktrees, remotes)
    except AuditUnavailable as error:
        history = {'status': 'unavailable', 'proposed_refs': [], 'at_risk_commits': [], 'surviving_anchors': [],
                   'preservation_prerequisites': [], 'limits': [str(error)]}
    report['history_analysis'] = history
    actions = []
    if history['preservation_prerequisites']:
        actions.append({'id': 'preserve-original-history', 'target': ', '.join(history['proposed_refs']),
                        'responsible': 'Evidence/runtime owner', 'next_action': 'Preserve/verify exact original commits or resolve missing graph coverage before retiring the combined refs',
                        'authorization': 'not_authorized', 'depends_on': [], 'priority': 0})
    priority = {'retain_explicit_purpose': 1, 'preserve_active_or_protected': 2, 'blocked_unresolved': 3,
                'stale_registration_candidate': 4, 'delivered_retirement_candidate': 5, 'stale_cache_candidate': 6}
    for row in report['artifacts']:
        detail = row['recommendation_details']; label = row['identity'].get('path') or row['identity'].get('ref') or row['id']
        depends = []
        if row['identity'].get('ref') in history['proposed_refs'] and history['preservation_prerequisites']:
            depends.append('preserve-original-history')
            detail['prerequisites'].insert(0, {'kind': 'history', 'target': row['identity']['ref'],
                'responsible': 'Evidence/runtime owner', 'next_action': 'Resolve the combined exact-history preservation prerequisites first'})
        actions.append({'id': row['id'], 'target': label, 'responsible': detail['responsible'], 'next_action': detail['next_action'],
                        'reason': detail['reason'], 'prerequisites': detail['prerequisites'], 'authorization': 'not_authorized',
                        'depends_on': depends, 'priority': priority[detail['category']]})
    report['actions'] = sorted(actions, key=lambda x: (x['priority'], x['target']))
    report['excluded_output_roots'] = sorted(excluded)
    report['coverage']['limits'].extend(provider['limits'])
    report['coverage']['snapshot'] = 'Bounded timestamped observations, not an atomic snapshot; unobserved concurrent changes may exist. No state is restored or overwritten.'
    return report



def audit(checkout, registry, repository_id, remote=True, policy=None, client_observations=None, known_context=None):
    """Report current metadata and recommendations without granting or doing cleanup."""
    if not isinstance(repository_id, str) or not repository_id.strip():
        raise AuditUnavailable("Explicit repository identity is required")
    root = Path(checkout).resolve(strict=True)
    reader = _Reader()
    common = str(Path(reader.text(root, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve())
    top = Path(reader.text(root, "rev-parse", "--show-toplevel")).resolve()
    if top != root:
        raise AuditUnavailable("Audit checkout must be the actual repository root")
    registry_reader = None
    try:
        registry_reader = registry if isinstance(registry, Registry) else Registry(Path(registry))
        saved = registry_reader.read()
        records = [row for row in saved["records"] if row["repository"]["id"] == repository_id
                   and row["repository"]["git_common_dir"] == common]
        foreign = [row for row in saved["records"] if row["repository"]["id"] == repository_id
                   and row["repository"]["git_common_dir"] != common]
        association_coverage = {"status": "observed", "records": len(records), "foreign_clone_records": len(foreign),
                                "registry_present": saved["revision"] is not None}
    except (OSError, ValueError):
        saved, records, foreign = {"revision": None, "records": []}, [], []
        association_coverage = {"status": "unavailable", "reason": "Private Registry unavailable; no ownership inferred"}
    worktrees = _worktrees(reader, root)
    refs = _refs(reader, root)
    try:
        remotes = _remotes(reader, root, remote)
    except (AuditUnavailable, OSError, ValueError):
        reader.limits.append("Remote configuration/endpoint collection unavailable within bounded coverage")
        remotes = []
    names = {row["ref"][len("refs/heads/"):] for row in refs if row["ref"].startswith("refs/heads/")}
    names.update(ref[len("refs/heads/"):] for row in remotes for ref in row["heads"])
    protection = _policy(reader, root, repository_id, names, policy, remote)
    configured = set()
    for record in records:
        values = record["configuration"]["values"]
        configured.update(values.get("protected_branches", []))
        if values.get("default_branch"):
            configured.add(values["default_branch"])
    if protection.get("available"):
        configured.add(protection["default_branch"])
    deliveries = {}
    for record in records:
        try:
            deliveries[record["flight"]] = _provider_delivery(reader, root, repository_id, record, remotes, remote)
        except (AuditUnavailable, ValueError, TypeError):
            deliveries[record["flight"]] = None
    artifacts, states, integration_cache = [], {}, {}
    omitted_artifacts = [0]
    checked = {}
    for row in worktrees:
        if row.get("ref"):
            checked.setdefault(row["ref"], []).append(row["path"])
    default_target = "refs/heads/" + protection["default_branch"] if protection.get("available") else None

    def make(kind, identity, matching, state, *, branch=None, checked_paths=None, primary=False,
             origin_policy=True, retained_rows=None):
        if len(artifacts) >= MAX_ARTIFACTS:
            omitted_artifacts[0] += 1
            return None
        target_ref = matching[0]["delivery"].get("target") if len(matching) == 1 else default_target
        if not target_ref and len(matching) == 1:
            value = matching[0]["configuration"]["values"].get("default_branch")
            target_ref = "refs/heads/" + value if value else default_target
        try:
            target = _target(reader, root, target_ref, remotes)
        except AuditUnavailable as error:
            target = {"ref": target_ref, "oid": None, "freshness": "unavailable", "reason": str(error)}
        owner = matching[0] if len(matching) == 1 else None
        delivered = deliveries.get(owner["flight"]) if owner else None
        proof_target = _actual_target(reader, root, (delivered or {}).get("target") or target_ref,
                                      remotes, repository_id, target)
        oid = identity.get("oid")
        key = (oid, owner["flight"] if owner else None, proof_target.get("ref"), proof_target.get("oid"),
               proof_target.get("endpoint"), proof_target.get("freshness"))
        if key not in integration_cache:
            try:
                integration_cache[key] = _integration(reader, root, oid, owner, proof_target, delivered)
            except AuditUnavailable as error:
                integration_cache[key] = _unknown(str(error))
        indicator = {"unmerged": {"available": False, "reason": "No usable local target/source"},
                     "unpushed": {"available": False, "reason": "No usable upstream comparison"}}
        if oid and target_ref:
            try:
                comparison = target.get("oid") if target.get("freshness") != "cached" else target_ref
                if comparison:
                    indicator["unmerged"] = dict(_count(reader, root, comparison, oid), freshness=target.get("freshness"))
            except (AuditUnavailable, ValueError):
                pass
        upstream = state.get("upstream")
        if oid and upstream:
            try:
                upstream_state = _target(reader, root, upstream, remotes)
                comparison = upstream_state.get("oid") if upstream_state.get("freshness") != "cached" else upstream
                if comparison:
                    indicator["unpushed"] = dict(_count(reader, root, comparison, oid), freshness=upstream_state.get("freshness"))
            except (AuditUnavailable, ValueError):
                pass
        row = {"id": ":".join(str(item) for item in [kind, identity.get("remote"), identity.get("endpoint"),
                                                   identity.get("path") or identity.get("ref") or identity.get("operation") or identity.get("artifact_id")] if item),
               "kind": kind, "identity": identity,
               "owners": [_minimal_owner(item, oid in [entry["commit"] for entry in [item["checkout"], *item["children"]]] + [item["delivery"].get("head")]) for item in matching],
               "state": state, "checked_out_in": checked_paths or [], "repository_main": primary,
               "active": _activity(matching, client_observations, identity.get("path")),
               "protected": _protection(branch, protection if origin_policy else {}, configured if origin_policy else set()),
               "target": proof_target, "local_comparison": target,
               "integration": integration_cache[key], "branch_indicators": indicator,
               "cleanup_authorized": False}
        obligations = list(retained_rows) if retained_rows is not None else []
        if retained_rows is None:
            for item in records:
                for obligation in reservation_conflicts(item, path=identity.get("path"), ref=identity.get("ref"),
                                                        endpoint=identity.get("endpoint")):
                    if obligation["kind"] == "remote_branch" and (kind != "remote_branch" or not origin_policy):
                        continue
                    if kind == "remote_branch" and obligation["kind"] not in ("remote_branch", "native_operation"):
                        continue
                    obligations.append(obligation)
        if obligations:
            row["retained_obligations"] = obligations
        row["recorded_cleanup_scopes"] = [{"flight": item["flight"], "artifact_id": artifact.get("id"),
                                            "authority": "Recorded scope only; not ownership or a current execution grant"}
                                           for item in records for artifact in item.get("cleanup", {}).get("inventory", [])
                                           if artifact.get("kind") == kind and artifact.get("identity") == (identity.get("path") or identity.get("ref"))
                                           and (kind != "remote_branch" or artifact.get("remote") == identity.get("remote"))]
        row["recommendation"] = _recommendation(row)
        artifacts.append(row)
        return row

    for number, worktree in enumerate(worktrees):
        path = worktree["path"]
        if worktree.get("bare"):
            state = {"available": True, "bare": True}
        else:
            try:
                state = _worktree_state(reader, path, common)
            except AuditUnavailable as error:
                state = {"available": False, "reason": str(error)}
        state.update(locked=worktree.get("locked", False), prunable=worktree.get("prunable", False))
        states[path] = state
        branch = worktree.get("ref", "").removeprefix("refs/heads/") or None
        make("worktree", {"path": path, "ref": worktree.get("ref"), "oid": worktree.get("oid")},
             _owners(records, path=path), state, branch=branch, primary=number == 0)
    present = {row["path"] for row in worktrees}
    for record in records + foreign:
        for item in [record["checkout"], *record["children"]]:
            if item["path"] not in present:
                present.add(item["path"])
                make("recorded_checkout", {"path": item["path"], "ref": "refs/heads/" + item["branch"] if item["branch"] else None,
                                          "oid": item["commit"]}, [record],
                     {"available": False, "reason": "Recorded checkout is absent from this clone's native worktree inventory"},
                     branch=item["branch"])
    for ref in refs:
        if ref["ref"].startswith("refs/heads/"):
            branch = ref["ref"][len("refs/heads/"):]
            paths = checked.get(ref["ref"], [])
            state = {"available": True, "upstream": ref["upstream"], "object_available": True}
            state["checkout_observation_ids"] = ["worktree:" + path for path in paths]
            # Uncommitted/ignored work belongs to its checkout, never the ref.
            make("local_branch", {"ref": ref["ref"], "oid": ref["oid"]}, _owners(records, ref=ref["ref"]),
                 state, branch=branch, checked_paths=paths)
        else:
            suffix = ref["ref"][len("refs/remotes/"):]
            alias, _, branch = suffix.partition("/")
            endpoint = next((row for row in remotes if row["remote"] == alias and "fetch" in row["roles"]), None)
            advertised = endpoint["heads"].get("refs/heads/" + branch) if endpoint and endpoint["available"] else None
            make("remote_tracking_ref", {"ref": ref["ref"], "oid": ref["oid"], "remote": alias}, [],
                 {"available": True, "cached": True, "upstream": None, "symbolic_target": ref["symbolic_target"],
                  "advertised_oid": advertised, "actual_remote_available": bool(endpoint and endpoint["available"]),
                  "stale": advertised != ref["oid"] if endpoint and endpoint["available"] and not ref["symbolic_target"] else None}, branch=branch)
    for endpoint in remotes:
        for ref, oid in endpoint["heads"].items():
            if len(artifacts) >= MAX_ARTIFACTS:
                omitted_artifacts[0] += 1
                continue
            matching = []
            for record in records:
                delivery = deliveries.get(record["flight"])
                if (delivery and delivery.get("head_ref") == ref[len("refs/heads/"):]
                        and (delivery.get("head_repository") or "").lower() == (endpoint.get("repository") or "").lower()):
                    matching.append(record)
            if (endpoint.get("repository") or "").lower() == repository_id.lower():
                for record in records:
                    if record in matching:
                        continue
                    if any(row["kind"] == "remote_branch" and row["identity"] == ref
                           for row in retained_artifacts(record)):
                        matching.append(record)
            try:
                available = _object_available(reader, root, oid)
            except AuditUnavailable:
                available = False
            make("remote_branch", {"remote": endpoint["remote"], "endpoint": endpoint["endpoint"],
                                   "roles": endpoint["roles"], "ref": ref, "oid": oid}, matching,
                 {"available": True, "object_available": available, "fresh": True},
                 branch=ref[len("refs/heads/"):],
                 origin_policy=endpoint.get("repository", "").lower() == repository_id.lower()
                 if endpoint.get("repository") else False)
    # Keep every retained obligation visible, including operations whose actual
    # checkout identity/existence is unknown or absent from this observation.
    represented = {(row["flight"], row.get("id")) for artifact in artifacts
                   for row in artifact.get("retained_obligations", [])}
    for record in records + foreign:
        for obligation in retained_artifacts(record):
            if obligation["kind"] != "native_operation" and (record["flight"], obligation.get("id")) in represented:
                continue
            kind = obligation["kind"]
            identity = {"artifact_id": obligation.get("id"), "recorded_kind": kind,
                        "recorded_identity": obligation["identity"]}
            if kind == "native_operation":
                identity.update(operation=obligation["identity"], requested_name=obligation.get("requested_name"))
            elif kind in ("worktree", "external_output", "runtime_process"):
                identity["path"] = obligation["identity"]
            else:
                identity.update(ref=obligation["identity"], remote=obligation.get("remote"),
                                endpoint=obligation.get("endpoint"))
            make("native_operation" if kind == "native_operation" else "retained_artifact", identity, [record],
                 {"available": False, "existence": "unknown", "operation_state": obligation.get("operation_state"),
                  "reason": "Retained obligation has no authoritative physical artifact observation in this bounded inventory"},
                 retained_rows=[obligation])
    # Preserve the existing context parser and its owner-retention semantics.
    # Content-qualified native producer documents are passed as the exact bytes
    # observed by that same parser, without another read or sibling discovery.
    runtime_documents = []
    context = _known_dependencies(known_context, repository_id, common, reader.limits, records + foreign, worktrees, runtime_documents)
    runtime_roots = set()
    # Runtime evidence has a separate finite budget. Charging this observation
    # to the original branch reader would silently degrade its proven provider
    # and exact-history coverage on repositories with many historical flights.
    runtime_reader = _Reader()
    runtime_start = time.monotonic()
    runtime_reader.deadline = runtime_start + RUNTIME_AUDIT_SECONDS
    try:
        runtime = _runtime_report(runtime_reader, root, registry_reader, records, foreign, runtime_roots, association_coverage,
                                  {'id': repository_id, 'git_common_dir': common}, runtime_documents, saved['records'])
    finally:
        reader.deadline += time.monotonic() - runtime_start
    unqualified_context = [source for source in context[2] if source['qualification'] != 'qualified']
    runtime['evidence_gaps'].extend('Explicit context unavailable or unqualified: ' + source['path']
                                    for source in unqualified_context)
    runtime['qualification_metadata']['scope'] += '; explicitly supplied context'
    # Incomplete explicit context may conceal a separate retained scratch root
    # even when the Registry's automatic plan enumeration is complete.
    if unqualified_context or len(known_context or []) > len(context[2]):
        runtime['qualification_metadata']['state'] = 'partial'
        runtime['evidence_gaps'].append('Explicit qualification scratch containment is partial; unverified qualification scratch destinations are excluded from report publication')
    runtime['coverage'] = {'operation_timeout_seconds': RUNTIME_AUDIT_SECONDS, 'commands': runtime_reader.commands,
                           'limits': runtime_reader.limits, 'scope': 'Registry-associated and explicitly supplied metadata only'}
    try:
        after = registry_reader.read()["revision"] if registry_reader is not None else None
    except (OSError, ValueError):
        after = None
    if after != saved["revision"]:
        runtime['qualification_metadata']['state'] = 'partial'
        reader.limits.append("Registry changed during audit; ownership observations need fresh reconciliation")
        runtime['evidence_gaps'].append('Registry changed during audit; runtime ownership requires fresh reconciliation')
        for flight in runtime['flights']:
            flight['evidence_gaps'].append('Registry revision changed during runtime observation')
            for resource in flight['resources']:
                resource['ownership'] = 'unverified'
            for qualification in flight['qualification']:
                qualification['ownership'] = 'unverified'
        for qualification in runtime['explicit_qualification']:
            qualification['ownership'] = 'unverified'
        for row in artifacts:
            row["recommendation"] = {"classification": "investigate", "action": "Re-audit current ownership for " + row["id"],
                                     "reason": "Registry observation changed", "prerequisites": ["Fresh separate authorized action"],
                                     "cleanup_authorized": False}
    if omitted_artifacts[0]:
        reader.limits.append("Artifact report truncated: " + str(omitted_artifacts[0]) + " additional observations omitted")
    report = {"schema": 1, "status": "reported", "read_only": True, "cleanup_authorized": False,
            "repository": {"id": repository_id, "git_common_dir": common}, "registry_revision": saved["revision"],
            "observed_at": _now(), "privacy": "Local paths and associations: retain report privately; file contents and credentials omitted",
            "coverage": {"local_branches": {"count": sum(row["kind"] == "local_branch" for row in artifacts)},
                         "worktrees": {"count": len(worktrees)}, "associations": association_coverage,
                         "remotes": [{key: value for key, value in row.items() if key != "heads"} | {"head_count": len(row["heads"])} for row in remotes],
                         "policy": {key: value for key, value in protection.items() if key in ("available", "reason", "source", "default_branch")},
                         "client": "Recorded associations only; native activity unknown unless an available sourced observation falls within this audit window",
                         "limits": reader.limits, "truncated": any("truncat" in value.lower() for value in reader.limits), "commands": reader.commands,
                         "command_timeout_seconds": COMMAND_SECONDS, "operation_timeout_seconds": AUDIT_SECONDS,
                         "artifact_limit": MAX_ARTIFACTS, "omitted_artifacts": omitted_artifacts[0],
                         "remote_tracking": "Cached refs are reported separately and never substituted for actual remote observations",
                         "integration": "Local objects and fresh recorded-PR provider metadata only; missing objects remain unavailable",
                         "git_configuration": "Global/system Git configuration ignored; safe explicit endpoints only. Configured executable/URL helpers are not invoked"},
            "artifacts": artifacts,
            "retention_policies": [{"flight": record["flight"],
                                    "policy": record.get("cleanup", {}).get("registration", {}).get("retention_policy")}
                                   for record in records + foreign
                                   if record.get("cleanup", {}).get("registration", {}).get("retention_policy")],
            "recommendations": [{"artifact_id": row["id"], **row["recommendation"]} for row in artifacts]}
    report['runtime'] = runtime
    report['_runtime_roots'] = sorted(runtime_roots)
    report['_remote_enabled'] = remote
    report['_registry_root'] = str(registry.directory if isinstance(registry, Registry) else Path(registry).absolute())
    return _enrich_report(report, reader, root, records + foreign, refs, worktrees, remotes, protection, context)


REPORT_CSS = 'body{font:15px/1.5 system-ui,sans-serif;max-width:1600px;margin:32px auto;padding:0 20px;color:#17212b;background:#f7f9fb}h1,h2{line-height:1.2}header,section{background:white;padding:22px;margin:18px 0;border:1px solid #dce2e8;border-radius:10px}code{font-size:12px;overflow-wrap:anywhere}a{color:#0757a8}table{border-collapse:collapse;width:100%;font-size:13px}th,td{text-align:left;vertical-align:top;padding:10px;border-bottom:1px solid #dce2e8}th{background:#edf2f7;position:sticky;top:0}td:last-child{min-width:260px}td:first-child{min-width:190px}.scroll{overflow:auto}input,select{font:inherit;padding:8px;margin-right:10px;border:1px solid #aab7c4;border-radius:4px}tr[data-category=candidate]{background:#f0faf4}tr[data-category=metadata]{background:#fff8e8}.muted{color:#586879}.stats{font-size:17px;font-weight:600}nav a{margin-right:18px}.controls{position:sticky;top:0;background:#f7f9fb;padding:12px 0;z-index:5}.controls input{width:min(550px,70vw)}@media print{.controls{display:none}body{background:white;margin:0}section{page-break-inside:auto}.scroll{overflow:visible}th{position:static}}'
REPORT_FILTER_JS = "const search=document.querySelector('#search'),category=document.querySelector('#category');function filter(){const q=search.value.toLowerCase(),c=category.value;let n=0;document.querySelectorAll('tbody tr').forEach(r=>{const ok=(!q||r.textContent.toLowerCase().includes(q))&&(!c||r.dataset.category===c);r.hidden=!ok;if(ok)n++;});document.querySelector('#visible').textContent=n+' rows shown';}search.addEventListener('input',filter);category.addEventListener('change',filter);filter();"

def render_html(report):
    """Render the complete shared model using the approved private report shell."""
    import html
    escape = lambda value: html.escape(str(value), quote=True)
    packed = lambda value: escape(json.dumps(value, ensure_ascii=False, indent=2))
    by_id = {x['id']: x for x in report['artifacts']}
    categories = {'delivered_retirement_candidate': 'candidate', 'stale_cache_candidate': 'candidate',
                  'stale_registration_candidate': 'metadata', 'retain_explicit_purpose': 'hold',
                  'preserve_active_or_protected': 'hold', 'blocked_unresolved': 'review'}
    def links(values):
        parts = []
        for value in values:
            url = value.get('url', '')
            parsed = urlsplit(url)
            safe = parsed.scheme == 'https' and parsed.hostname == 'github.com' and not parsed.username and not parsed.password
            label = escape(value.get('kind', '') + ' #' + str(value.get('number', '')))
            parts.append(('<a href="' + escape(url) + '">' + label + '</a>' if safe else label)
                         + ' · ' + escape(value.get('basis', '')) + ' · ' + escape(value.get('title', '')))
        return '<br>'.join(parts) or 'No supported association observed'
    def recommendation(row):
        detail = row['recommendation_details']
        return '<b>' + escape(detail['category']) + '</b><br>' + escape(detail['reason']) + '<br>' + escape(detail['next_action']) + '<pre><code>' + packed(detail) + '</code></pre>'
    result = ['<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">',
              '<title>FlightCheck branch and worktree inspection</title><style>', REPORT_CSS, '</style><header><h1>Branch and worktree inspection</h1>',
              '<p class="muted">Private report · ', escape(report['observed_at']), ' · read-only; recommendations grant no cleanup authority</p>',
              '<p class="stats">', str(len(report['branches'])), ' distinct branch names · ', str(len(report['artifacts'])), ' bounded artifact observations</p>',
              '<p>Selected repository: ', escape(report['repository']['id']), '</p><p>Observed main local/live/cached: <code>', packed(report['main_observations']), '</code></p>',
              '<nav><a href="#actions">Ordered actions</a><a href="#branches">Branches</a><a href="#worktrees">Worktrees</a><a href="#cache">Stale cache</a><a href="#history">Historical paths</a><a href="#operations">Unknown operations</a><a href="#limits">Sources and limits</a><a href="report.json">JSON data</a></nav></header>',
              '<div class="controls"><input id="search" placeholder="Filter by branch, issue, PR, path or reason" aria-label="Search report rows"><select id="category" aria-label="Recommendation filter"><option value="">All recommendations</option><option value="candidate">Retirement candidates</option><option value="metadata">Stale registration first</option><option value="hold">Hold / preserve</option><option value="review">Further review</option></select><span id="visible" class="muted"></span></div>',
              '<section id="actions"><h2>Prioritized actions and prerequisites</h2><ol>']
    for action in report['actions']:
        result += ['<li><b>', escape(action['target']), '</b> · ', escape(action['responsible']), '<br>',
                   escape(action['next_action']), '<pre><code>', packed(action), '</code></pre></li>']
    result += ['</ol></section><section id="branches"><h2>Local, live remote and cached branch comparison</h2><div class="scroll"><table><thead><tr><th>Branch</th><th>Local</th><th>Actual remote</th><th>Cached</th><th>Association basis</th><th>Recommendation and reason</th></tr></thead><tbody>']
    for branch in report['branches']:
        rows = [by_id[x] for x in branch['artifact_ids']]
        category = categories[rows[0]['recommendation_details']['category']]
        result += ['<tr data-category="', category, '"><td><code>', escape(branch['name']), '</code></td><td><code>', packed(branch['local']),
                   '</code></td><td><code>', packed(branch['live']), '</code></td><td><code>', packed(branch['cached']), '</code></td><td>',
                   '<hr>'.join(links(x['associations']) for x in rows), '</td><td>', '<hr>'.join(recommendation(x) for x in rows), '</td></tr>']
    result += ['</tbody></table></div></section>']
    sections = [('branch-details', 'Detailed local and actual remote targets', {'local_branch', 'remote_branch'}),
                ('worktrees', 'Registered worktrees and filesystem findings', {'worktree'}),
                ('cache', 'Cached refs and combined exact-history preservation', {'remote_tracking_ref'}),
                ('history', 'Historical Registry paths; retain evidence records', {'recorded_checkout'}),
                ('operations', 'Unknown native operations and retained obligations', {'native_operation', 'retained_artifact'})]
    for anchor, title, kinds in sections:
        result += ['<section id="', anchor, '"><h2>', title, '</h2><div class="scroll"><table><thead><tr><th>Exact target / state</th><th>Association and evidence</th><th>Recommendation, reason and next action</th></tr></thead><tbody>']
        for row in report['artifacts']:
            if row['kind'] not in kinds:
                continue
            detail = row['recommendation_details']
            result += ['<tr data-artifact-id="', escape(row['id']), '" data-category="', categories[detail['category']], '"><td><code>',
                       packed({'kind': row['kind'], 'identity': row['identity'], 'state': row['state'], 'filesystem': row['filesystem']}), '</code></td><td>',
                       links(row['associations']), '<pre><code>', packed({k: v for k, v in row.items() if k not in ('identity', 'state', 'filesystem', 'recommendation_details', 'associations')}),
                       '</code></pre></td><td>', recommendation(row), '</td></tr>']
        result += ['</tbody></table></div></section>']
    result += ['<section id="retained"><h2>Explicit retention/runtime sources and original outcomes</h2><pre><code>', packed({'explicit_context': report['coverage'].get('explicit_context', []), 'runtime': report.get('runtime', {})}), '</code></pre></section><section id="limits"><h2>Sources, coverage and uncertainty</h2><pre><code>',
               packed({'context': report.get('context'), 'coverage': report['coverage'], 'history_analysis': report['history_analysis'],
                       'retention_policies': report['retention_policies']}), '</code></pre></section><script>', REPORT_FILTER_JS, '</script></html>']
    return ''.join(result)


def _output_directory(path):
    """Open a canonical existing directory through non-following descriptors."""
    if not getattr(os, 'O_DIRECTORY', 0) or not getattr(os, 'O_NOFOLLOW', 0):
        raise AuditUnavailable('Required no-follow directory observation is unavailable')
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    descriptor = os.open('/', flags)
    try:
        for part in path.parts[1:]:
            child = os.open(part, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        return descriptor
    except (NotImplementedError, TypeError) as error:
        os.close(descriptor)
        raise AuditUnavailable('Required descriptor-relative directory observation is unavailable') from error
    except BaseException:
        os.close(descriptor)
        raise


def save_reports(report):
    """The CLI's sole write allowance: a fresh private report directory.

    In-process audit() remains pure. Existing output/input targets are never
    overwritten. Directory descriptors prevent a symlink swap from redirecting
    report writes into an audited root after containment validation.
    """
    import secrets
    import stat
    import tempfile
    supplied = os.environ.get('TMPDIR')
    # This stdlib function only lists names. gettempdir() must not be used:
    # its cold-cache writability probe writes before containment validation.
    candidates = [supplied] if supplied is not None else tempfile._candidate_tempdir_list()
    excluded = [Path(x).resolve(strict=False) for x in report['excluded_output_roots']]
    containment_partial = report.get('runtime', {}).get('qualification_metadata', {}).get('state') == 'partial'
    common = Path(report['repository']['git_common_dir']).resolve(strict=False) if containment_partial else None
    descriptor = None
    for candidate in candidates:
        try:
            raw = Path(candidate).expanduser()
            if not raw.is_absolute():
                raise AuditUnavailable('Report TMPDIR must be an existing absolute safe directory')
            parent = raw.resolve(strict=True)
            if not parent.is_dir():
                raise AuditUnavailable('Report TMPDIR is not a directory; no existing target is overwritten')
            if any(parent == root or root in parent.parents for root in excluded):
                raise AuditUnavailable('Report TMPDIR is within an audited checkout, Git, Registry/state or supplied input root')
            if containment_partial:
                # A source clone can itself be inside another qualification's
                # disposable shard. Only separately located potential scratch
                # needs the name-based fallback; known roots are excluded above.
                if any(path.name.startswith('fc-q-') and path not in common.parents and path != common
                       for path in (parent, *parent.parents)):
                    raise AuditUnavailable('Report TMPDIR may be qualification scratch; original containment metadata is incomplete')
            # Metadata-only availability check; never create a discovery file.
            if supplied is None and not os.access(parent, os.W_OK | os.X_OK):
                continue
            descriptor = _output_directory(parent)
            break
        except (OSError, ValueError):
            if supplied is not None:
                raise
    if descriptor is None:
        raise AuditUnavailable('No permitted default report parent is available; no discovery probe was written')
    child_fd = None
    completed = {}
    try:
        for attempt in range(32):
            name = 'flightcheck-audit-' + secrets.token_hex(12)
            child = parent / name
            if any(child == root or root in child.parents or child in root.parents for root in excluded):
                continue
            try:
                os.mkdir(name, 0o700, dir_fd=descriptor)
            except FileExistsError:
                continue
            child_fd = os.open(name, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0), dir_fd=descriptor)
            break
        if child_fd is None:
            raise AuditUnavailable('No unique safe report directory available; existing paths preserved')
        info = os.fstat(child_fd)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise AuditUnavailable('New report directory does not establish owner-only privacy')
        report['report_files'] = {'html': str(child / 'report.html'), 'json': str(child / 'report.json')}
        values = {'report.html': render_html(report).encode(),
                  'report.json': (json.dumps(report, indent=2) + '\n').encode()}
        for filename, content in values.items():
            temporary = '.' + filename + '.tmp'
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600, dir_fd=child_fd)
            completed[filename] = fd
            if stat.S_IMODE(os.fstat(fd).st_mode) != 0o600:
                raise AuditUnavailable('Report file does not establish owner-only privacy')
            remaining = memoryview(content)
            while remaining:
                written = os.write(fd, remaining)
                if not written:
                    raise OSError('Incomplete report write')
                remaining = remaining[written:]
            os.fsync(fd)
            # linkat publishes a completed file without clobbering even a raced
            # existing name; all names belong to this newly created directory.
            os.link(temporary, filename, src_dir_fd=child_fd, dst_dir_fd=child_fd, follow_symlinks=False)
            os.unlink(temporary, dir_fd=child_fd)
        actual = child.lstat()
        if child.is_symlink() or (actual.st_dev, actual.st_ino) != (info.st_dev, info.st_ino):
            raise AuditUnavailable('Report directory path changed during production; no usable links claimed')
        current_parent = parent.lstat(); opened_parent = os.fstat(descriptor)
        if (current_parent.st_dev, current_parent.st_ino) != (opened_parent.st_dev, opened_parent.st_ino):
            raise AuditUnavailable('Report parent changed during production; no usable links claimed')
        # Keep both completed descriptors open through publication and verify
        # each final name without following a substituted symlink.
        for filename, fd in completed.items():
            written = os.fstat(fd)
            published = os.stat(filename, dir_fd=child_fd, follow_symlinks=False)
            if (not stat.S_ISREG(published.st_mode) or not stat.S_ISREG(written.st_mode)
                    or published.st_uid != os.geteuid() or written.st_uid != os.geteuid()
                    or stat.S_IMODE(published.st_mode) != 0o600 or stat.S_IMODE(written.st_mode) != 0o600
                    or (published.st_dev, published.st_ino) != (written.st_dev, written.st_ino)
                    or published.st_size != len(values[filename]) or written.st_size != len(values[filename])):
                raise AuditUnavailable('Published report changed during production; no usable links claimed')
    finally:
        for fd in completed.values():
            os.close(fd)
        if child_fd is not None:
            os.close(child_fd)
        os.close(descriptor)
    return report['report_files']



def resolve_context(checkout, registry=None, repository_id=None):
    """Explicit values win; otherwise reuse the selected binding or clone Registry.

    The existing flight environment identifies one Registry and flight together.
    Read that binding without verifying/activating a flight or contacting a
    provider. An absent default Registry stays absent; no private paths are
    searched. Missing or conflicting identity is a limitation.
    """
    root = Path(checkout).resolve(strict=True)
    binding = None
    if registry is not None:
        registry_source = "explicit"
    else:
        from checkout_guard import _binding, default_registry
        registry_env, flight_env = os.environ.get("FLIGHTCHECK_REGISTRY"), os.environ.get("FLIGHTCHECK_FLIGHT")
        binding_hint = "; reconcile FLIGHTCHECK_REGISTRY/FLIGHTCHECK_FLIGHT or pass --registry explicitly"
        if bool(registry_env) != bool(flight_env):
            raise AuditUnavailable("Confirmed audit binding requires both FLIGHTCHECK_REGISTRY and FLIGHTCHECK_FLIGHT"
                                   + binding_hint)
        if registry_env:
            binding = _binding({"registry": registry_env, "flight": flight_env})
            registry, registry_source = Path(binding["registry"]), "environment"
        else:
            registry, registry_source = default_registry(root).directory, "default"
    reader = Registry(Path(registry))
    context = {"registry": {"source": registry_source, "exists": reader.path.exists()}}
    if repository_id is not None and binding is None:
        context["repository"] = {"source": "explicit"}
        return Path(registry), repository_id, context
    common = str(Path(_Reader().text(root, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve())
    try:
        records = reader.read()["records"]
    except (OSError, ValueError) as error:
        if binding is not None:
            raise AuditUnavailable("Confirmed audit binding Registry is unavailable" + binding_hint) from error
        records = []
        context["registry"]["readable"] = False
    if binding is not None:
        selected = next((row for row in records if row["flight"] == binding["flight"]), None)
        if selected is None:
            raise AuditUnavailable("Confirmed audit binding names no recorded flight" + binding_hint)
        if selected["repository"]["git_common_dir"] != common:
            raise AuditUnavailable("Confirmed audit binding belongs to a different clone" + binding_hint)
    if repository_id is not None:
        context["repository"] = {"source": "explicit"}
        return Path(registry), repository_id, context
    recorded = sorted({row["repository"]["id"] for row in records
                       if row["repository"]["git_common_dir"] == common})
    origin = _Reader().git(root, "config", "--get-all", "remote.origin.url", allow_failure=True)
    origins = os.fsdecode(origin.stdout).split()
    observed = _github_repository(origins[0]) if len(origins) == 1 else None
    hint = "; pass --repository owner/repo"
    if len(recorded) > 1:
        raise AuditUnavailable("Registry records several repositories for this clone (" + ", ".join(recorded) + ")" + hint)
    if recorded and observed and recorded[0] != observed:
        raise AuditUnavailable("Registry repository " + recorded[0] + " conflicts with origin " + observed + hint)
    if recorded:
        context["repository"] = {"source": "registry"}
        return Path(registry), recorded[0], context
    if observed:
        context["repository"] = {"source": "origin"}
        return Path(registry), observed, context
    raise AuditUnavailable("No confirmed repository identity: no Registry association for this clone and no GitHub origin" + hint)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, default=Path.cwd())
    parser.add_argument("--registry", type=Path, help="Private Registry; default: confirmed flight binding, then this clone's Registry")
    parser.add_argument("--repository", help="owner/repo; default: this clone's recorded association, else origin")
    parser.add_argument("--offline", action="store_true", help="Report cached remote limits without network queries")
    parser.add_argument("--known-context", type=Path, action="append", default=[], help="Explicit authorized retention/runtime metadata; no private-directory discovery")
    args = parser.parse_args(argv)
    try:
        registry, repository, context = resolve_context(args.checkout, args.registry, args.repository)
        result = audit(args.checkout, registry, repository, remote=not args.offline, known_context=args.known_context)
        result["context"] = context
        save_reports(result)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(json.dumps({"schema": 1, "status": "unavailable", "read_only": True,
                          "cleanup_authorized": False, "reason": str(error)}))
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
