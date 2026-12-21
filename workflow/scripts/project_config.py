"""Common project configuration. Commands are recorded data, never executed checks.

The canonical flat-compatible document is private local project.json. Shared
views are allowlisted projections, never another source of defaults.
"""
import copy
import fcntl
import hashlib
import json
import os
import re
from pathlib import Path
import stat
import subprocess
import tempfile
from urllib.parse import urlsplit

DISPOSITION_REASONS = {"retain_for_maintenance", "deferred_primary", "client_protection", "native_unavailable", "native_failed", "native_unknown",
                       "checked_out", "protected", "unfinished_work", "active", "locked",
                       "private_preservation", "uncertain", "cleanup_failed", "operation_unknown"}
CONFIG = ".flightcheck/project.json"
SETTINGS_SCHEMA = 1
PRIVATE_FILES = (CONFIG, ".flightcheck/docs/status.md")
META = "_flightcheck"
CARD_THEME_CHOICES = (
    ("system", "System default"),
    ("default", "Default"),
    ("tokyo-night", "Tokyo Night"),
    ("catppuccin", "Catppuccin"),
    ("lumon", "Lumon"),
    ("ethereal", "Ethereal"),
    ("everforest", "Everforest"),
    ("gruvbox", "Gruvbox"),
    ("miasma", "Miasma"),
    ("hackerman", "Hackerman"),
    ("jade-horse", "Jade Horse"),
    ("kanagawa", "Kanagawa"),
    ("nord", "Nord"),
    ("matte-black", "Matte Black"),
    ("vantablack", "Vantablack"),
    ("ristretto", "Ristretto"),
    ("retro-82", "Retro 82"),
    ("flexoki-light", "Flexoki Light"),
    ("rose-pine", "Rose Pine"),
    ("catppuccin-latte", "Catppuccin Latte"),
    ("white", "White"),
    ("last-horizon", "Last Horizon"),
    ("lupine", "Lupine"),
    ("solitude", "Solitude"),
    ("starship", "Starship"),
)
MUTABLE = {"card_theme", "browser_settings_enabled", "checkout_policy", "protected_branches", "default_branch", "checks", "resources", "status_sync",
           "activation", "activation_reference", "required_runtimes", "preview", "cleanup_policy", "review_policy",
           "evidence_dir", "reviewer_access", "review_client", "delivery", "nit_tracker", "policy_reference"}
PUBLIC = {"browser_settings_enabled", "checkout_policy", "protected_branches", "default_branch", "activation", "review_policy"}
HOST = {"python", "observed_python", "evidence_dir", "checks", "reviewer_access", "delivery",
        "policy_reference", "activation_reference", "nit_tracker"}


def dependency_paths(values):
    """Canonical setting paths only; arrays and scalar values are leaves.

    Custom resource names come from this project's actual common model. No
    guessed child of a scalar or unknown option can declare independence.
    """
    paths = set(MUTABLE) | {"python", "observed_python"}
    def visit(value, prefix):
        paths.add(prefix)
        if isinstance(value, dict):
            for key, child in value.items():
                if isinstance(key, str) and "." not in key:
                    visit(child, prefix + "." + key)
    for key, value in values.items():
        if key in MUTABLE or key in ("python", "observed_python"):
            visit(value, key)
    return sorted(paths)


def encoded(value):
    return (json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def revision(raw):
    return hashlib.sha256(raw).hexdigest()


def command(root, args):
    result = subprocess.run(args, cwd=root, capture_output=True, text=True, timeout=10)
    if result.returncode:
        raise ValueError("Configuration validation failed: " + " ".join(args) + ": " + result.stderr.strip())
    return result.stdout.strip()


def branch(root, value):
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError("Invalid branch configuration")
    # Stored policy names must be literal refs. --branch alone expands checkout
    # history such as @{-1}, making identical saved bytes change meaning.
    try:
        command(root, ["git", "--no-optional-locks", "check-ref-format", "refs/heads/" + value])
        command(root, ["git", "--no-optional-locks", "check-ref-format", "--branch", value])
    except ValueError as error:
        raise ValueError("Invalid literal branch configuration: " + value) from error
    return value


def text(value, name):
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError("Invalid configuration field: " + name)
    return value


def normalize_review_policy(value=None, *, fresh=False):
    """Missing preferences retain the established rigorous workflow unless setup is new."""
    if value is None:
        return {"code_review": True, "detailed_evidence": not fresh, "evidence_review": not fresh}
    fields = {"code_review", "detailed_evidence", "evidence_review"}
    if (not isinstance(value, dict) or set(value) != fields
            or any(type(value[field]) is not bool for field in fields)):
        raise ValueError("review_policy requires code_review, detailed_evidence and evidence_review booleans")
    if value["evidence_review"] and not value["detailed_evidence"]:
        raise ValueError("EVIDENCE review requires detailed evidence collection")
    return copy.deepcopy(value)


def original_review_policy(record):
    """The immutable policy at selection, including older markerless flights."""
    capture = record.get("contributor_review_policy")
    if capture is not None:
        return normalize_review_policy(capture["policy"])
    initial = (record.get("configuration_history") or [record["configuration"]])[0]
    return normalize_review_policy(initial["values"].get("review_policy"))


def original_review_policy_revision(record):
    initial = (record.get("configuration_history") or [record["configuration"]])[0]
    return revision(encoded({"repository": record["repository"], "flight": record["flight"],
                             "configuration_revision": initial["revision"],
                             "policy": original_review_policy(record)}))


def review_policy_state(record):
    """Derive the effective policy only from a validated contiguous revision chain."""
    policy = original_review_policy(record)
    token = original_review_policy_revision(record)
    for event in record.get("review_policy_revisions", []):
        if event["from_revision"] != token or event["before"] != policy:
            raise ValueError("Review policy history does not match the original capture")
        selected = normalize_review_policy(event["policy"])
        expected = review_revision_token(token, selected, event["reference"])
        if event["revision"] != expected or selected == policy:
            raise ValueError("Review policy history contains an invalid revision")
        policy, token = selected, expected
    return {"revision": token, "policy": policy}


def review_revision_token(previous, policy, reference):
    text(reference, "owner review policy confirmation")
    return revision(encoded({"previous": previous, "policy": normalize_review_policy(policy),
                             "reference": reference}))


def captured_review_policy(record):
    """Original capture plus explicit revisions; project-default edits never recapture."""
    return review_policy_state(record)["policy"]


def contributor_source(checkout):
    """Recognize the maintained source repository, never an installed adopter."""
    root = Path(checkout).resolve(strict=True)
    if (root / CONFIG).exists() or (root / CONFIG).is_symlink():
        return False
    paths = {"AGENTS.md", "CONTRIBUTING.md", "pyproject.toml", "setup/install.py",
             "src/flightcheck_cli/cli.py", "workflow/skills/flightcheck/SKILL.md"}
    listed = subprocess.run(["git", "--no-optional-locks", "-C", str(root), "ls-files", "--stage", "--", *sorted(paths)],
                            capture_output=True, text=True, timeout=10)
    if listed.returncode:
        return False
    seen = set()
    for line in listed.stdout.splitlines():
        metadata, _, path = line.partition("\t")
        if metadata.split()[0:1] in (["100644"], ["100755"]) and metadata.endswith(" 0"):
            seen.add(path)
    if seen != paths:
        return False
    try:
        pyproject = root / "pyproject.toml"
        if pyproject.is_symlink():
            return False
        with pyproject.open("r", encoding="utf-8") as stream:
            manifest = stream.read(65537)
        if len(manifest) > 65536:
            return False
        sections = re.split(r"(?m)^\s*\[([^\n]+)\][ \t]*(?:#.*)?$", manifest)
        tables = dict(zip(sections[1::2], sections[2::2]))
        if not (re.search(r"""(?m)^name\s*=\s*(['"])flightcheck\1\s*(?:#.*)?$""", tables.get("project", ""))
                and re.search(r"""(?m)^flightcheck\s*=\s*(['"])flightcheck_cli\.cli:main\1\s*(?:#.*)?$""", tables.get("project.scripts", ""))):
            return False
        from checkout_guard import _remote_repository
        return (command(root, ["git", "rev-parse", "--show-toplevel"]) == str(root)
                and _remote_repository(root).lower() == "spring-labs-inc/flightcheck")
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def _contributor_preferences_path(checkout):
    if not contributor_source(checkout):
        raise ValueError("Contributor preferences require a verified FlightCheck source checkout")
    from checkout_guard import default_registry
    from flight_associations import no_links
    registry = default_registry(checkout)
    registry._private(create=False)
    return no_links(registry.directory / "contributor-review-policy.json")


def _private_preferences(path):
    if path.exists():
        info = path.stat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) & 0o077 or path.is_symlink()):
            raise ValueError("Contributor preferences must be an owner-only regular file")


def contributor_policy_state(checkout):
    """Read the maintainer preference in the private clone namespace, without creating it."""
    path = _contributor_preferences_path(checkout)
    if not path.exists():
        initial = {"schema": 1, "policy": normalize_review_policy(fresh=True)}
        return {"revision": revision(encoded(initial)), "policy": initial["policy"]}
    _private_preferences(path)
    raw = path.read_bytes()
    value = json.loads(raw)
    if value.get("schema") != 1 or set(value) != {"schema", "policy", "reference", "previous_revision"}:
        raise ValueError("Invalid contributor review preferences; reconcile the saved record")
    text(value["reference"], "owner contributor preference confirmation")
    if (not isinstance(value["policy"], dict) or not isinstance(value["previous_revision"], str)
            or not re.fullmatch(r"[a-f0-9]{64}", value["previous_revision"])):
        raise ValueError("Invalid contributor review preference revision")
    return {"revision": revision(raw), "policy": normalize_review_policy(value["policy"])}


def set_contributor_policy(checkout, expected_revision, policy, reference, *, authorize=None):
    """Explicit future-flight preferences with the same clone's private revision CAS."""
    chosen = normalize_review_policy(policy)
    if policy is None:
        raise ValueError("Contributor review preferences require the three explicit booleans")
    text(reference, "owner contributor preference confirmation")
    path = _contributor_preferences_path(checkout)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.parent.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise ValueError("Contributor preferences require a private clone state directory")
    descriptor = os.open(path.with_suffix(".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        current = contributor_policy_state(checkout)
        if current["revision"] != expected_revision:
            raise ValueError("Stale contributor preference revision; reload before confirming")
        if authorize is not None:
            authorize()
        if chosen == current["policy"]:
            return current
        raw = encoded({"schema": 1, "policy": chosen, "reference": reference,
                       "previous_revision": current["revision"]})
        fd, temporary = tempfile.mkstemp(prefix=".contributor-policy-", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            Path(temporary).unlink(missing_ok=True)
        return {"revision": revision(raw), "policy": chosen}
    finally:
        os.close(descriptor)


def cleanup_policy(value):
    """Automatic proposal preferences; concrete grants/disposition stay separate."""
    value = copy.deepcopy({} if value is None else value)
    allowed = {"local_branches", "remote_branches", "temporary_worktrees", "retained_artifacts", "deferred_disposition"}
    if not isinstance(value, dict) or value.keys() - allowed:
        raise ValueError("Unsupported cleanup policy; mandatory preservation cannot be disabled")
    for name in allowed - {"retained_artifacts", "deferred_disposition"}:
        value.setdefault(name, False)
        if type(value[name]) is not bool:
            raise ValueError("Cleanup scopes require separate boolean preferences")
    value.setdefault("retained_artifacts", [])
    if not isinstance(value["retained_artifacts"], list):
        raise ValueError("Retained artifacts require explicit identity/reason entries")
    for row in value["retained_artifacts"]:
        if not isinstance(row, dict) or set(row) != {"identity", "reason"}:
            raise ValueError("Retention preference needs identity and reason")
        text(row["identity"], "retained identity"); text(row["reason"], "retained reason")
    if "deferred_disposition" in value:
        policy = value["deferred_disposition"]
        if policy is not False:
            if (not isinstance(policy, dict) or policy.get("schema") != 1 or policy.get("authority") != "owner"
                    or not isinstance(policy.get("allowed_reasons"), dict) or not policy["allowed_reasons"]):
                raise ValueError("Deferred disposition requires explicit owner policy, or false to deny")
            text(policy.get("reference"), "deferred disposition owner decision")
            if "include_remote_topic" in policy and type(policy["include_remote_topic"]) is not bool:
                raise ValueError("Standing remote topic retention must be a boolean")
            for reason, rule in policy["allowed_reasons"].items():
                text(reason, "deferred disposition reason")
                if reason not in DISPOSITION_REASONS:
                    raise ValueError("Unsupported deferred disposition reason: " + reason)
                if not isinstance(rule, dict):
                    raise ValueError("Deferred disposition requires next action and responsibility")
                text(rule.get("next_action"), "deferred next action")
                text(rule.get("responsible"), "deferred responsible party")
    return value


def resource(pointer, name):
    if isinstance(pointer, str):
        text(pointer, name)
        if "://" in pointer:
            parsed = urlsplit(pointer)
            if parsed.password is not None or parsed.scheme in ("http", "https") and parsed.username is not None:
                raise ValueError("Keep resource credentials in the existing credential store")
        return pointer
    if name == "resources.project_board" and isinstance(pointer, dict) and set(pointer) == {"url", "provider", "project_id"}:
        for key in pointer:
            text(pointer[key], name + "." + key)
        parsed = urlsplit(pointer["url"])
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None or parsed.password is not None
                or any(char.isspace() or ord(char) < 32 for char in pointer["url"]) or parsed.port == 0):
            raise ValueError("Board destination must be credential-free HTTPS")
        return pointer
    if not isinstance(pointer, dict) or set(pointer) != {"unavailable"}:
        raise ValueError("Resource needs a pointer or an explicit unavailable reason: " + name)
    text(pointer["unavailable"], name + ".unavailable")
    return pointer


def sync_schema():
    """Load the adjacent schema, verifying installed bytes before execution.

    The installer loads this model by filename rather than changing sys.path;
    use that same small loading boundary for its synchronization adapter.
    """
    path = Path(__file__).with_name("status_sync_config.py")
    if path.is_symlink():
        raise ValueError("Synchronization schema cannot be a symlink")
    raw = path.read_bytes()
    if path.parent.parent.name == ".flightcheck":
        state = json.loads((path.parent.parent / "installation.json").read_bytes())
        expected = state.get("files", {}).get(".flightcheck/scripts/status_sync_config.py", {}).get("sha256")
        if revision(raw) != expected:
            raise ValueError("Modified installed synchronization schema; refusing execution")
    namespace = {"__file__": str(path), "__name__": "flightcheck_status_sync_config"}
    exec(compile(raw, str(path), "exec"), namespace)
    from types import SimpleNamespace
    return SimpleNamespace(**namespace)


def normalize(root, supplied, detected=None, origin="legacy", trusted_metadata=False, probe_runtime=True, *, fresh_adopter=None):
    root = Path(root).resolve()
    if not isinstance(supplied, dict):
        raise ValueError("Configuration must be an object")
    value = copy.deepcopy(supplied)
    detected = detected or {}
    value.setdefault("browser_settings_enabled", True)
    if type(value["browser_settings_enabled"]) is not bool:
        raise ValueError("browser_settings_enabled must be a boolean")
    value.setdefault("card_theme", "system")
    if not isinstance(value["card_theme"], str) or value["card_theme"] not in dict(CARD_THEME_CHOICES):
        raise ValueError("card_theme must select System default, Default, or a bundled theme")
    if "review_policy" in value and value["review_policy"] is None:
        raise ValueError("review_policy must be an object")
    fresh = origin == "setup" and not trusted_metadata if fresh_adopter is None else fresh_adopter
    value["review_policy"] = normalize_review_policy(value.get("review_policy"), fresh=fresh)
    value.setdefault("activation", "opt-in")
    value.setdefault("delivery", "No provider writes without owner approval")
    value.setdefault("python", detected.get("python"))
    value.setdefault("default_branch", detected.get("default_branch"))
    value.setdefault("nit_tracker", None)  # Inherit the current main tracker, not a copied URL.
    pending = [k for k in ("evidence_dir", "checks", "policy_reference", "default_branch") if not value.get(k)]
    if pending:
        raise ValueError("Resolve configuration together before applying: " + ", ".join(pending))
    if value["activation"] not in ("opt-in", "default-for-coding"):
        raise ValueError("activation must be opt-in or default-for-coding")
    if value["activation"] == "default-for-coding" and not value.get("activation_reference"):
        raise ValueError("default-for-coding needs an explicit owner activation_reference")
    if value["nit_tracker"] is not None:
        text(value["nit_tracker"], "nit_tracker")
    for key in ("policy_reference", "default_branch", "delivery", "python", "evidence_dir"):
        text(value.get(key), key)
    branch(root, value["default_branch"])
    discovered = detected.get("default_branch")
    if discovered and value["default_branch"] != discovered:
        raise ValueError("Configured default_branch conflicts with discovered repository default " + discovered + "; reconcile the actual default before applying")
    evidence = Path(value["evidence_dir"]).expanduser()
    if not evidence.is_absolute() or evidence.is_symlink():
        raise ValueError("evidence_dir must be an absolute, nonsymlink path outside the checkout")
    evidence = evidence.resolve()
    if evidence == root or root in evidence.parents:
        raise ValueError("Keep evidence outside the checkout")
    if evidence.exists() and (not evidence.is_dir() or evidence.stat().st_uid != os.geteuid() or stat.S_IMODE(evidence.stat().st_mode) & 0o077):
        raise ValueError("Existing evidence directory must be owner-only (0700)")
    value["evidence_dir"] = str(evidence)
    python = Path(value["python"]).expanduser()
    if not python.is_absolute():
        python = root / python
    value["python"] = str(python)
    observed = (json.loads(command(root, [str(python), "-B", "-c", "import json,os,sys,fcntl;print(json.dumps({'platform':os.name,'version_info':list(sys.version_info[:2]),'version':sys.version}))"]))
                if probe_runtime else value.get("observed_python"))
    if (not isinstance(observed, dict) or observed.get("platform") != "posix"
            or not isinstance(observed.get("version_info"), list) or observed["version_info"] < [3, 9]):
        raise ValueError("Receipt/card tools require Python 3.9+ on POSIX")
    value["observed_python"] = observed
    if not isinstance(value["checks"], list) or not value["checks"]:
        raise ValueError("Configure the project's actual non-mutating check commands")
    for check in value["checks"]:
        if (not isinstance(check, dict) or not isinstance(check.get("name"), str) or not check["name"].strip()
                or not isinstance(check.get("command"), list) or not check["command"]
                or any(not isinstance(a, str) or not a or "\x00" in a for a in check["command"])
                or check.get("phase") not in ("cheap", "authoritative")):
            raise ValueError("Each check needs name, command argument array and cheap/authoritative phase")
    policy = value.setdefault("checkout_policy", {"mode": "native-choice", "git_fallback": False})
    if not isinstance(policy, dict) or set(policy) - {"mode", "branch_prefix", "git_fallback", "fallback_reference"}:
        raise ValueError("Invalid checkout_policy fields; protected-branch safeguards cannot be disabled")
    policy.setdefault("mode", "native-choice")
    policy.setdefault("git_fallback", False)
    if policy["mode"] not in ("native-choice", "worktree-required") or not isinstance(policy["git_fallback"], bool):
        raise ValueError("checkout_policy requires native-choice or worktree-required and boolean git_fallback")
    if policy["git_fallback"]:
        text(policy.get("fallback_reference"), "checkout_policy.fallback_reference")
    if "branch_prefix" in policy:
        text(policy["branch_prefix"], "checkout_policy.branch_prefix")
        branch(root, policy["branch_prefix"] + "flight")
    protected = value.setdefault("protected_branches", [])
    if not isinstance(protected, list):
        raise ValueError("protected_branches must be an array")
    value["protected_branches"] = sorted({branch(root, b) for b in protected} | {value["default_branch"]})
    value["status_sync"] = sync_schema().normalize(value.get("status_sync"))
    value["cleanup_policy"] = cleanup_policy(value.get("cleanup_policy"))
    for key in ("review_client", "reviewer_access", "activation_reference", "preview"):
        if key in value:
            text(value[key], key)
    runtimes = value.get("required_runtimes", [])
    if not isinstance(runtimes, list):
        raise ValueError("required_runtimes must list recorded runtime requirements")
    for item in runtimes:
        text(item, "required runtime")
    resources = value.setdefault("resources", copy.deepcopy(detected.get("resources", {})))
    if not isinstance(resources, dict):
        raise ValueError("resources must be an object")
    for key, pointer in resources.items():
        text(key, "resource name")
        resource(pointer, "resources." + key)
    board = resources.get("project_board")
    if isinstance(board, dict) and "url" in board:
        # A destination is dependent metadata, never another project choice.
        # Legacy string pointers remain readable suggestions until bound.
        if (board["provider"] != value["status_sync"]["provider"] or board["project_id"] != value["status_sync"]["project_id"]
                or not value["status_sync"]["project_id"]):
            raise ValueError("Board destination must bind the canonical status_sync provider/project identity")
    old_meta = value.get(META, {}) if trusted_metadata else {}
    if trusted_metadata and META in value and (not isinstance(old_meta, dict) or old_meta.get("schema") != 1 or not isinstance(old_meta.get("fields"), dict)):
        raise ValueError("Unsupported configuration metadata")
    fields = {}
    effective = {k: value[k] for k in set(value) - {META}}
    effective.update({"resources." + k: v for k, v in resources.items()})
    for key, field_value in effective.items():
        previous = old_meta.get("fields", {}).get(key)
        scope = "project" if key in PUBLIC or key in ("resources", "status_sync", "cleanup_policy", "card_theme") or key.startswith("resources.") else "host"
        if key.startswith("resources.") and isinstance(field_value, str) and (Path(field_value).is_absolute() or field_value.startswith(("~/", "file:", "ssh:"))):
            scope = "host"
        value_sha = revision(encoded(field_value))
        if previous is not None:
            if (not isinstance(previous, dict) or set(previous) != {"source", "scope", "confirmed", "confirmation_reference", "last_validation", "value_sha256"}
                    or previous["source"] not in ("legacy", "supplied", "discovered", "default", "explicit-update")
                    or previous["scope"] != scope or not isinstance(previous["confirmed"], bool)
                    or not isinstance(previous["last_validation"], dict)
                    or previous["last_validation"] != {"status": "valid", "validator": "project-config-v1"}
                    or not isinstance(previous["value_sha256"], str)
                    or previous["confirmation_reference"] is not None and not isinstance(previous["confirmation_reference"], str)):
                raise ValueError("Invalid field metadata: " + key)
            if previous["value_sha256"] != value_sha:
                previous = None
        present = key in supplied or key.startswith("resources.") and key.split(".", 1)[1] in supplied.get("resources", {})
        discovered_field = key in detected or key.startswith("resources.") and key.split(".", 1)[1] in detected.get("resources", {})
        source = ("supplied" if present else "discovered" if discovered_field else "default") if origin == "setup" else "legacy"
        fields[key] = previous or {"source": source, "scope": scope,
                                  "confirmed": source == "supplied", "confirmation_reference": value["policy_reference"] if source == "supplied" else None,
                                  "last_validation": {"status": "valid", "validator": "project-config-v1"}, "value_sha256": value_sha}
    generation = old_meta.get("browser_settings_generation", 0)
    if type(generation) is not int or generation < 0:
        raise ValueError("Invalid browser Settings generation")
    value[META] = {"schema": 1, "fields": fields, "browser_settings_generation": generation}
    encoded(value)  # Refuse nonfinite or unserializable extension values.
    return value


def protected(config):
    return sorted(set(config.get("protected_branches", [])) | {config["default_branch"]})


def minor_tracker(config):
    """One authoritative default, with an optional explicit local override."""
    return config.get("nit_tracker") or config.get("resources", {}).get("issue_tracker")


def shared(config):
    # Free-form references/commands can contain host paths or credentials. The
    # foundation shares only typed policy values; resource pointers are local
    # until their separate publishing validation is defined.
    result = {k: copy.deepcopy(config[k]) for k in PUBLIC if k in config}
    if "checkout_policy" in result:
        result["checkout_policy"].pop("fallback_reference", None)
    result[META] = {"schema": 1, "fields": {k: {"source": config.get(META, {}).get("fields", {}).get(k, {}).get("source", "legacy"),
                    "scope": "project", "confirmed": config.get(META, {}).get("fields", {}).get(k, {}).get("confirmed", False),
                    "last_validation": {"status": "valid", "validator": "project-config-v1"}} for k in result}}
    return result


def snapshot(root):
    path = Path(root).resolve() / CONFIG
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError("Configuration path cannot traverse symlinks")
    raw = path.read_bytes()
    return {"revision": revision(raw), "values": normalize(Path(root), json.loads(raw), trusted_metadata=True, probe_runtime=False)}


def propose(root, current, changes, expected_revision, reference, runtime_observation=None):
    if current["revision"] != expected_revision:
        raise ValueError("Stale configuration revision; read current configuration and preview again")
    text(reference, "update confirmation reference")
    if not isinstance(changes, dict) or not changes:
        raise ValueError("Configuration update requires a nonempty changes object")
    supported = MUTABLE | ({"python"} if runtime_observation is not None else set())
    unsupported = set(changes) - supported
    if unsupported:
        raise ValueError("Unsupported configuration reconciliation for: " + ", ".join(sorted(unsupported)) + "; runtime execution and actual authority need separate explicit operations")
    if "default_branch" in changes and changes["default_branch"] != current["values"].get("default_branch"):
        observed = command(root, ["git", "--no-optional-locks", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"])
        if observed.removeprefix("origin/") != changes["default_branch"]:
            raise ValueError("Changed default_branch does not match discovered repository default; reconcile actual default before updating")
    value = copy.deepcopy(current["values"])
    if runtime_observation is not None:
        value["observed_python"] = copy.deepcopy(runtime_observation)
    for key, change in changes.items():
        if key in ("resources", "cleanup_policy", "checkout_policy", "review_policy") and isinstance(change, dict):
            value[key] = {**copy.deepcopy(value.get(key, {})), **copy.deepcopy(change)}
            if key == "checkout_policy" and value[key].get("branch_prefix", "") is None:
                value[key].pop("branch_prefix")
            if key == "resources":
                # Null in the common update operation removes an optional
                # pointer. Missing configuration is not an unavailable reason.
                value[key] = {name: pointer for name, pointer in value[key].items() if pointer is not None}
        else:
            value[key] = copy.deepcopy(change)
        value.setdefault(META, {"schema": 1, "fields": {}})["fields"].pop(key, None)
        if key == "resources" and isinstance(change, dict):
            for name in change:
                value[META]["fields"].pop("resources." + name, None)
    result = normalize(root, value, trusted_metadata=True, probe_runtime=False)
    if result["browser_settings_enabled"] != current["values"].get("browser_settings_enabled", True):
        result[META]["browser_settings_generation"] += 1
    for key in changes:
        result[META]["fields"][key].update(source="explicit-update", confirmed=True, confirmation_reference=reference)
    if runtime_observation is not None:
        result[META]["fields"]["observed_python"].update(source="explicit-update", confirmed=True, confirmation_reference=reference)
    for key in changes.get("resources", {}):
        if key in result["resources"]:
            result[META]["fields"]["resources." + key].update(source="explicit-update", confirmed=True, confirmation_reference=reference)
    return result


def minor_tracker_instructions(config):
    value = minor_tracker(config)
    return "Minor follow-ups use " + (json.dumps(value) if value else "the main tracker when configured") + ". Creating or updating tracker items still requires existing write authority.\n"
