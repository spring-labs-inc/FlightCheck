"""Launch and verify checkouts using the shared private flight associations.

An explicit Git launch creates a linked worker. Other checkout operations
observe native or owner actions. Provider operations are bounded and read-only.
"""

import argparse
import copy
from datetime import datetime, timezone
from contextlib import contextmanager
from contextvars import ContextVar
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import time
from urllib.parse import urlparse

import launch_detection
from flight_associations import (
    AssociationError, Registry, encoded, no_links, repository_identity, reservation_conflicts, validate_record,
)
from project_config import (META, normalize, original_review_policy, protected, dependency_paths,
                            review_policy_state as record_policy_state, normalize_review_policy, review_revision_token,
                            contributor_source, contributor_policy_state, set_contributor_policy)


class CheckoutError(ValueError):
    pass


def _text(value, name):
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise CheckoutError(name + " must be explicit nonempty text")
    return value


def _digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def _git(checkout, *args, allow_failure=False, timeout=10):
    try:
        result = subprocess.run(
            ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", str(checkout), *args],
            stdin=subprocess.DEVNULL, capture_output=True,
            env=dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0"), timeout=timeout)
    except (OSError, subprocess.SubprocessError) as error:
        raise CheckoutError("Git checkout observation unavailable: " + str(error)) from error
    if result.returncode and not allow_failure:
        raise CheckoutError("Cannot verify checkout: git " + args[0] + ": " + os.fsdecode(result.stderr).strip())
    return result


def _out(checkout, *args):
    return os.fsdecode(_git(checkout, *args).stdout).rstrip("\n")


def _registry(value):
    return value if isinstance(value, Registry) else Registry(Path(value).expanduser().absolute())


def default_registry(checkout):
    """Match maintainer.state_dir's namespace without creating any directory."""
    root = Path(checkout).resolve(strict=True)
    common = Path(_out(root, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve(strict=True)
    base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "flightcheck"
    base = Path(os.environ.get("FLIGHTCHECK_STATE_DIR") or base).expanduser()
    if not base.is_absolute() or root in (base.resolve(), *base.resolve().parents):
        raise CheckoutError("FlightCheck state must be absolute and outside the checkout")
    base = base.resolve()
    namespace = hashlib.sha256(os.fsencode(common)).hexdigest()[:24]
    return Registry(base / namespace / "flight-associations")


def _unfinished(checkout, state):
    """A preservation digest, never a content snapshot or cleanup proof."""
    digest = hashlib.sha256()
    for data in (state["commit"].encode(),
                 _git(checkout, "diff", "--no-ext-diff", "--no-textconv", "--binary", "HEAD", "--").stdout,
                 _git(checkout, "diff", "--cached", "--no-ext-diff", "--no-textconv", "--binary", "HEAD", "--").stdout):
        digest.update(data + b"\0")
    for name in sorted(state["untracked"]):
        path = Path(checkout) / name
        digest.update(os.fsencode(name) + b"\0")
        digest.update(str(stat.S_IMODE(path.lstat().st_mode)).encode() + b"\0")
        if path.is_symlink():
            digest.update(b"link\0" + os.fsencode(os.readlink(path)))
        elif path.is_file():
            digest.update(b"file\0")
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(65536), b""):
                    digest.update(chunk)
        else:
            raise CheckoutError("Cannot identify unfinished untracked work: " + name)
        digest.update(b"\0")
    return digest.hexdigest()


def observe(checkout):
    try:
        root = Path(checkout).resolve(strict=True)
    except OSError as error:
        raise CheckoutError("Recorded checkout is missing or unavailable; explicitly reconcile native recovery") from error
    actual = Path(_out(root, "rev-parse", "--show-toplevel")).resolve(strict=True)
    if actual != root:
        raise CheckoutError("Execution path must be the actual checkout root")
    common = Path(_out(root, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve(strict=True)
    git_dir = Path(_out(root, "rev-parse", "--path-format=absolute", "--git-dir")).resolve(strict=True)
    rows = launch_detection._worktrees(root)
    row = next((item for item in rows if item["path"] == str(root)), None)
    if row is None or row.get("bare") or row.get("locked") or row.get("prunable"):
        raise CheckoutError("Checkout is unavailable, bare, locked or prunable; reconcile it explicitly")
    state = launch_detection._state(str(root), str(common))
    if not state.get("available") or not state.get("commit"):
        raise CheckoutError(state.get("reason", "Checkout HEAD is unavailable"))
    try:
        execution_host = _text(socket.gethostname(), "actual execution host")
    except OSError as error:
        raise CheckoutError("Actual execution host is unavailable") from error
    result = {"path": str(root), "execution_host": execution_host,
              "git_dir": str(git_dir), "git_common_dir": str(common),
              "branch": state["branch"], "commit": state["commit"], "isolated": git_dir != common,
              "dirty": state["dirty"], "tracked_changes": state["tracked_changes"], "untracked": state["untracked"]}
    result["unfinished_identity"] = _unfinished(root, result)
    return result


def _remote_repository(checkout):
    remote = _out(checkout, "remote", "get-url", "origin")
    match = re.fullmatch(r"git@github\.com:([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)", remote)
    path = match.group(1) if match else None
    if path is None:
        parsed = urlparse(remote)
        try:
            port = parsed.port
        except ValueError as error:
            raise CheckoutError("Malformed repository origin port") from error
        if (parsed.hostname != "github.com" or parsed.scheme not in ("https", "ssh")
                or parsed.password is not None or parsed.query or parsed.fragment
                or parsed.username is not None
                or port not in (None, 443 if parsed.scheme == "https" else 22)):
            raise CheckoutError("Unsupported or credential-bearing GitHub origin; reconcile repository identity")
        path = parsed.path.removeprefix("/")
    if path.endswith(".git"):
        path = path[:-4]
    if (not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", path)
            or any(part in (".", "..") for part in path.split("/"))):
        raise CheckoutError("Malformed origin repository owner/name")
    return path


def _provider_json(arguments, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise CheckoutError("Authoritative provider policy discovery deadline exceeded")
    try:
        result = subprocess.run(
            ["gh", "api", *arguments, "--hostname", "github.com", "--header",
             "Accept: application/vnd.github+json"],
            stdin=subprocess.DEVNULL, capture_output=True,
            env=dict(os.environ, GH_PROMPT_DISABLED="1", GH_PAGER="cat"), timeout=min(10, remaining))
        if result.returncode:
            raise CheckoutError("Authoritative provider policy is unavailable; reconcile GitHub read access")
        return json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        if isinstance(error, CheckoutError):
            raise
        raise CheckoutError("Authoritative provider policy is unavailable: " + str(error)) from error


def _gh(endpoint, deadline):
    return _provider_json([endpoint, "--method", "GET"], deadline)


_CLASSIC_QUERY = ("query FlightCheckBranchProtection($owner:String!, $name:String!, $cursor:String){"
                  "repository(owner:$owner,name:$name){nameWithOwner "
                  "branchProtectionRules(first:100,after:$cursor){nodes{pattern} "
                  "pageInfo{hasNextPage endCursor}}}}")


def _classic_patterns(repository, deadline):
    # GitHub REST cannot enumerate classic protection's wildcard patterns. This
    # fixed GraphQL query has read semantics despite its required HTTP POST.
    owner, name = repository.split("/")
    cursor, patterns, seen = None, [], set()
    for _ in range(10):
        value = _provider_json(["graphql", "--method", "POST", "-f", "query=" + _CLASSIC_QUERY,
                                "-f", "owner=" + owner, "-f", "name=" + name,
                                "-F", "cursor=" + (cursor or "null")], deadline)
        data = value.get("data", {}).get("repository") if isinstance(value, dict) else None
        if (not isinstance(data, dict) or data.get("nameWithOwner", "").lower() != repository.lower()
                or value.get("errors")):
            raise CheckoutError("Authoritative classic branch-protection policy is unavailable")
        connection = data.get("branchProtectionRules", {})
        nodes, page = connection.get("nodes"), connection.get("pageInfo")
        if (not isinstance(nodes, list) or not isinstance(page, dict)
                or not isinstance(page.get("hasNextPage"), bool)
                or any(not isinstance(item, dict) or not isinstance(item.get("pattern"), str) for item in nodes)):
            raise CheckoutError("Malformed authoritative classic branch-protection policy")
        patterns.extend(item["pattern"] for item in nodes)
        if not page["hasNextPage"]:
            return sorted(set(patterns))
        cursor = page.get("endCursor")
        if not isinstance(cursor, str) or not cursor or cursor in seen:
            raise CheckoutError("Malformed authoritative classic protection pagination")
        seen.add(cursor)
    raise CheckoutError("Classic branch protection exceeds bounded discovery; reconcile explicitly")


def _pages(endpoint, deadline):
    values = []
    separator = "&" if "?" in endpoint else "?"
    for page in range(1, 11):
        rows = _gh(endpoint + separator + "per_page=100&page=" + str(page), deadline)
        if not isinstance(rows, list):
            raise CheckoutError("Malformed authoritative provider policy response")
        values.extend(rows)
        if len(rows) < 100:
            return values
    raise CheckoutError("Authoritative policy exceeds bounded discovery; explicit reconciliation required")


def _pattern(pattern, branch, default):
    """GitHub ref-name fnmatch: ordinary stars do not consume slashes."""
    if pattern == "~ALL":
        return True
    if pattern == "~DEFAULT_BRANCH":
        return branch == default
    _text(pattern, "provider ref pattern")
    expression, index = "", 0
    while index < len(pattern):
        char = pattern[index]
        if pattern[index:index + 3] == "**/":
            expression += "(?:.*/)?"
            index += 3
            continue
        if pattern[index:index + 2] == "**":
            expression += ".*"
            index += 2
            continue
        if char == "*":
            expression += "[^/]*"
        elif char == "?":
            expression += "[^/]"
        elif char == "[":
            end = pattern.find("]", index + 1)
            if end == -1:
                raise CheckoutError("Unsupported provider ref pattern; reconcile protection before implementation")
            content = pattern[index + 1:end]
            if not content or "/" in content or "\\" in content:
                raise CheckoutError("Unsupported provider ref pattern; reconcile protection before implementation")
            expression += "[" + ("^" + content[1:] if content.startswith("!") else content) + "]"
            index = end
        elif char == "\\":
            index += 1
            if index == len(pattern):
                raise CheckoutError("Unsupported provider ref pattern")
            expression += re.escape(pattern[index])
        else:
            expression += re.escape(char)
        index += 1
    try:
        return re.fullmatch(expression, "refs/heads/" + branch) is not None
    except re.error as error:
        raise CheckoutError("Unsupported provider ref pattern") from error


def resolve_policy(checkout, repository_id, *, branch_names=None):
    """Read current GitHub defaults/protection, including unpublished branch rules.

    REST GETs and one fixed read-only GraphQL query each have a deadline;
    discovery has a whole-operation deadline and finite pages. Cached origin/HEAD
    is no proof.
    """
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository_id):
        raise CheckoutError("Unsupported provider repository identity; reconcile explicitly")
    remote = _remote_repository(checkout)
    if remote.lower() != repository_id.lower():
        raise CheckoutError("Actual origin repository does not match the flight repository identity")
    deadline = time.monotonic() + 45
    endpoint = "repos/" + repository_id
    repository = _gh(endpoint, deadline)
    if (not isinstance(repository, dict) or repository.get("full_name", "").lower() != repository_id.lower()
            or not repository.get("default_branch")):
        raise CheckoutError("Authoritative repository identity/default is unavailable")
    default = repository["default_branch"]
    branches = _pages(endpoint + "/branches", deadline)
    if any(not isinstance(item, dict) or not isinstance(item.get("name"), str)
           or not isinstance(item.get("protected"), bool) for item in branches):
        raise CheckoutError("Cannot establish complete authoritative branch protection")
    protected_names = {item["name"] for item in branches if item["protected"]}
    # Rulesets can protect an unpublished working branch. Query ruleset patterns
    # rather than requiring that branch to exist on the provider.
    rulesets = _pages(endpoint + "/rulesets?includes_parents=true", deadline)
    if branch_names is None:
        names = [observe(checkout)["branch"]]
    else:
        # Audit supplies metadata names; never hash untracked/private contents
        # merely to classify protection of all discoverable branch names.
        root = Path(checkout).resolve(strict=True)
        if Path(_out(root, "rev-parse", "--show-toplevel")).resolve() != root:
            raise CheckoutError("Policy observation must use the actual checkout root")
        _out(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
        if not isinstance(branch_names, (list, tuple, set)):
            raise CheckoutError("Branch policy names must be an explicit collection")
        names = []
        for name in branch_names:
            _text(name, "policy branch name")
            _git(root, "check-ref-format", "refs/heads/" + name)
            names.append(name)
        names = sorted(set(names))
    applied = []
    classic_patterns = _classic_patterns(repository_id, deadline)
    for branch in names:
        if branch and any(_pattern("refs/heads/" + pattern, branch, default) for pattern in classic_patterns):
            protected_names.add(branch)
    for summary in rulesets:
        if not isinstance(summary, dict) or not isinstance(summary.get("id"), int):
            raise CheckoutError("Malformed authoritative ruleset response")
        if summary.get("enforcement") != "active" or summary.get("target") != "branch":
            continue
        detail = _gh(endpoint + "/rulesets/" + str(summary["id"]) + "?includes_parents=true", deadline)
        condition = detail.get("conditions", {}).get("ref_name") if isinstance(detail, dict) else None
        if (not isinstance(condition, dict) or not isinstance(condition.get("include"), list)
                or not isinstance(condition.get("exclude"), list)):
            raise CheckoutError("Cannot establish authoritative ruleset branch applicability")
        for branch in names:
            if branch and any(_pattern(pattern, branch, default) for pattern in condition["include"]) and not any(
                    _pattern(pattern, branch, default) for pattern in condition["exclude"]):
                protected_names.add(branch)
                applied.append(summary["id"])
    return {"repository": repository_id, "default_branch": default,
            "protected_branches": sorted(protected_names | {default}),
            "observed_protected_branches": sorted(protected_names),
            "source": "github-api-current", "applied_rulesets": sorted(set(applied)), "classic_patterns": classic_patterns}


def _policy(checkout, repository, supplied):
    value = supplied(checkout, repository) if callable(supplied) else supplied
    if value is None:
        value = resolve_policy(checkout, repository)
    if (not isinstance(value, dict) or value.get("repository") != repository
            or not isinstance(value.get("default_branch"), str)
            or not isinstance(value.get("protected_branches"), list)
            or any(not isinstance(branch, str) or not branch for branch in value["protected_branches"])
            or not value.get("source")):
        raise CheckoutError("Authoritative repository/default/protected policy is unavailable or mismatched")
    if value.get("available") is False:
        raise CheckoutError("Authoritative repository policy is unavailable")
    return copy.deepcopy(value)


def _ancestor(checkout, previous, current):
    result = _git(checkout, "merge-base", "--is-ancestor", previous, current, allow_failure=True)
    return result.returncode == 0


def _base(checkout, value):
    if isinstance(value, dict):
        reference = value.get("ref") or value.get("commit")
        expected = value.get("commit")
    else:
        reference, expected = value, None
    _text(reference, "base")
    commit = _out(checkout, "rev-parse", "--verify", "--end-of-options", reference + "^{commit}")
    if expected and commit != expected:
        raise CheckoutError("Pinned base does not match the observed base reference")
    return {"ref": reference, "commit": commit}


def _decision(value):
    if value is None:
        return {}
    if isinstance(value, str):
        return {"reference": _text(value, "owner decision")}
    if not isinstance(value, dict):
        raise CheckoutError("Owner decision must be an explicit reference object")
    _text(value.get("reference"), "owner decision reference")
    return copy.deepcopy(value)


def _client(observation, fallback):
    if not isinstance(observation, dict):
        raise CheckoutError("Explicit client observation is required")
    name = observation.get("client") or observation.get("name") or fallback.get("name")
    sessions = observation.get("sessions")
    if sessions is None:
        session = observation.get("session")
        sessions = [session] if session else fallback.get("sessions", [])
    _text(name, "client name")
    if not isinstance(sessions, list) or not sessions or any(not isinstance(item, str) or not item for item in sessions):
        raise CheckoutError("Explicit client/session observation is required")
    capabilities = observation.get("capabilities", {})
    if not isinstance(capabilities, dict):
        raise CheckoutError("Client capabilities must distinguish observations from unavailable capabilities")
    selection = observation.get("selection", "native")
    if selection not in ("native", "manual") or not isinstance(observation.get("available", True), bool):
        raise CheckoutError("Client observation must identify actual native/manual selection and availability")
    return {"name": name, "sessions": sorted(set(sessions)),
            "available": observation.get("available", True),
            "selection": selection, "capabilities": copy.deepcopy(capabilities),
            "provenance": {key: copy.deepcopy(value) for key, value in observation.items()
                           if key not in {"client", "name", "session", "sessions", "available", "selection", "capabilities"}}}


def _configuration(checkout, record):
    config = normalize(checkout, record["configuration"]["values"], trusted_metadata=True, probe_runtime=False)
    metadata = config.get(META, {}).get("fields", {})
    if not metadata.get("default_branch", {}).get("confirmed"):
        raise CheckoutError("Default branch configuration must be explicitly confirmed before checkout adoption")
    return config


def _reserved_checkout(state, records, record):
    """Preserve retained ownership without blocking unrelated checkouts."""
    ref = "refs/heads/" + state["branch"] if state["branch"] else None
    for owner in records:
        same_clone = owner["repository"] == record["repository"]
        matches = reservation_conflicts(owner, path=state["path"], ref=ref if same_clone else None)
        if owner["flight"] == record["flight"]:
            matches = [row for row in matches if row["kind"] == "native_operation"]
        else:
            matches = [row for row in matches if row["kind"] != "remote_branch"]
        if matches:
            raise CheckoutError("Checkout/ref is reserved by retained or unresolved flight " + owner["flight"])


def _validate_checkout(state, item, record, base, policy, phase, check_identity=True):
    config = _configuration(state["path"], record)
    if state["git_common_dir"] != record["repository"]["git_common_dir"]:
        raise CheckoutError("Checkout repository/common Git directory does not match flight ownership")
    if config.get("default_branch") != policy["default_branch"]:
        raise CheckoutError("Confirmed default branch differs from current authoritative default; explicitly reconfigure")
    effective = set(protected(config)) | set(policy["protected_branches"]) | {policy["default_branch"]}
    branch = state["branch"]
    if branch in effective:
        raise CheckoutError("Implementation/delivery is forbidden on protected branch " + branch)
    mode = config.get("checkout_policy", {}).get("mode", "native-choice")
    if mode == "worktree-required" and not state["isolated"]:
        raise CheckoutError("worktree-required policy requires a separate linked flight worktree; no fallback")
    if branch is None and (not state["isolated"] or item["management"] != "native"):
        raise CheckoutError("Detached execution requires an isolated native checkout")
    if phase == "delivery" and branch is None:
        raise CheckoutError("Delivery requires a dedicated unprotected branch; reconcile the native branch first")
    if branch is not None:
        _git(state["path"], "check-ref-format", "refs/heads/" + branch)
        prefix = config.get("checkout_policy", {}).get("branch_prefix")
        if prefix and not branch.startswith(prefix):
            raise CheckoutError("Checkout branch does not match the confirmed branch-prefix policy")
        duplicates = [row for row in launch_detection._worktrees(state["path"])
                      if row.get("branch") == branch and row["path"] != state["path"]]
        if duplicates:
            raise CheckoutError("Working branch is checked out elsewhere; exclusive flight ownership is unavailable")
    fallback = config.get("checkout_policy", {})
    if item["management"] == "manual" and (fallback.get("git_fallback") is not True or not fallback.get("fallback_reference")):
        raise CheckoutError("Manual Git fallback requires explicitly confirmed scoped fallback policy")
    if not _ancestor(state["path"], base["commit"], state["commit"]):
        raise CheckoutError("Checkout does not descend from the pinned flight base")
    if check_identity:
        if state["execution_host"] != item.get("execution_host"):
            raise CheckoutError("Actual execution host differs from recorded ownership; explicitly reconcile the native context")
        if state["branch"] != item["branch"]:
            raise CheckoutError("Checkout branch identity drifted; explicitly reconcile native action before execution")
        if not _ancestor(state["path"], item["commit"], state["commit"]):
            raise CheckoutError("Checkout commit no longer preserves the recorded unfinished commit; explicit recovery required")
    return sorted(effective)


def _anchor(state, item):
    return {"unfinished_identity": state["unfinished_identity"], "git_dir": state["git_dir"],
            "execution_host": state["execution_host"],
            "branch": item["branch"], "commit": item["commit"],
            "kind": item["kind"], "management": item["management"]}


def _execution_policy(record, state, policy):
    """The freshly verified checkout scope, without unrelated branch inventory.

    Keep the full provider observation in the report. Unknown policy shapes or
    ownership/delivery scope retain the conservative whole-policy identity.
    This projection never authorizes an operation or replaces verification.
    """
    known = {"repository", "default_branch", "protected_branches", "observed_protected_branches", "source",
             "applied_rulesets", "classic_patterns", "available"}
    target = record.get("delivery", {}).get("target")
    if (set(policy) - known
            or any(not isinstance(policy.get(key), str) or not policy[key]
                   for key in ("repository", "default_branch", "source"))
            or not isinstance(target, str) or not target
            or not state.get("branch")
            or not isinstance(policy.get("protected_branches"), list)):
        return None
    if target.startswith("refs/heads/"):
        target = target[len("refs/heads/"):]
    if not target or any(c.isspace() for c in target) or target.startswith("refs/"):
        return None
    names = {policy["default_branch"], target}
    for item in [record["checkout"], *record["children"]]:
        branch = item.get("branch")
        if not isinstance(branch, str) or not branch:
            return None
        if branch:
            names.add(branch)
    if state.get("branch"):
        names.add(state["branch"])
    for item in record.get("cleanup", {}).get("inventory", []):
        if not isinstance(item, dict):
            return None
        if item.get("kind") == "runtime_process":
            # A normalized runtime generation adds no Git branch scope. Its
            # ownership and disposal authorization remain lifecycle checks.
            from flight_lifecycle import _artifact
            try:
                if _artifact(item) != item:
                    return None
            except (TypeError, ValueError):
                return None
            continue
        if item.get("kind") not in ("worktree", "local_branch", "remote_branch"):
            return None
        if item.get("kind") in ("local_branch", "remote_branch"):
            ref = item.get("identity")
            if not isinstance(ref, str) or not ref.startswith("refs/heads/"):
                return None
            names.add(ref[len("refs/heads/"):])
    patterns = policy.get("classic_patterns", [])
    rulesets = policy.get("applied_rulesets", [])
    if (not isinstance(patterns, list) or any(not isinstance(p, str) for p in patterns)
            or not isinstance(rulesets, list) or any(type(r) is not int for r in rulesets)):
        return None
    try:
        relevant_patterns = [p for p in patterns if any(
            _pattern("refs/heads/" + p, branch, policy["default_branch"]) for branch in names)]
    except (ValueError, TypeError, KeyError):
        return None
    protected_names = set(policy["protected_branches"])
    observed = policy.get("observed_protected_branches", policy["protected_branches"])
    if not isinstance(observed, list) or any(not isinstance(name, str) for name in observed):
        return None
    return {"version": 1, "repository": policy["repository"],
            "default_branch": policy["default_branch"], "source": policy["source"],
            "branches": {name: name in protected_names for name in sorted(names)},
            "observed_protection": {name: name in observed for name in sorted(names)},
            "classic_patterns": sorted(set(relevant_patterns)),
            "applied_rulesets": sorted(set(rulesets))}


def _execution_grants(record):
    """Keep separately bound landing decisions out of tracked check identity."""
    grants = record["grants"]
    landing = record.get("landing") or {}
    projection = landing.get("evidence_grant_projection")
    if projection is None:
        return grants
    from flight_lifecycle import _landing_grant_scope

    decisions = [decision for decision in landing["decisions"] if decision["reference"] in projection["references"]]
    delivery = [dict(_landing_grant_scope(decision), operation="merge") for decision in decisions]
    cleanup = [dict(_landing_grant_scope(decision),
                    inventory=[item for item in decision["inventory"] if not item.get("retain")])
               for decision in decisions if decision["choice"] == "Land and clean up"]
    execution_grants = dict(grants)
    for kind, scoped in (("delivery", delivery), ("cleanup", cleanup)):
        if isinstance(grants.get(kind), list):
            remaining = [grant for grant in grants[kind] if grant not in scoped]
            if remaining or kind in projection["keep_empty"]:
                execution_grants[kind] = remaining
            else:
                execution_grants.pop(kind)
    return execution_grants


_landing_projection_preview = ContextVar("landing_projection_preview", default=None)


@contextmanager
def preview_landing_projection(registry_path, revision, flight, candidate, projection):
    """Observe proof for the exact already-authorized Land grant before publishing its projection."""
    from flight_lifecycle import _landing_grant_scope

    registry = _registry(registry_path)
    snapshot = registry.read()
    record = next((row for row in snapshot["records"] if row["flight"] == flight), None)
    if (record is None or snapshot["revision"] != revision
            or record["lifecycle"]["state"] not in ("active", "review")):
        raise CheckoutError("Landing projection preview requires the unchanged active association")
    landing = record.get("landing") or {}
    decisions = landing.get("decisions", [])
    if (len(decisions) != 1 or landing.get("prepared") or landing.get("verified_delivery")
            or record_policy_state(record)["policy"] != {"code_review": True, "detailed_evidence": False,
                                                       "evidence_review": False}):
        raise CheckoutError("Landing projection preview requires one unprepared CODE-only Land decision")
    decision = decisions[0]
    if (decision.get("authority") != "owner" or decision.get("choice") != "Land"
            or decision.get("candidate_binding", {}).get("head") != candidate
            or decision.get("flight") != flight or decision.get("repository") != record["repository"]
            or projection.get("references") != [decision["reference"]]
            or projection.get("keep_empty") not in ([], ["delivery"], ["cleanup"], ["delivery", "cleanup"])
            or landing.get("evidence_grant_projection") not in (None, projection)
            or record["grants"].get("delivery", []).count(dict(_landing_grant_scope(decision), operation="merge")) != 1):
        raise CheckoutError("Landing projection preview requires the exact existing candidate-bound grant")
    token = _landing_projection_preview.set((str(registry.directory), revision, flight, candidate,
                                             copy.deepcopy(projection)))
    try:
        yield
    finally:
        _landing_projection_preview.reset(token)


def _report(registry, revision, record, state, phase, policy):
    preview = _landing_projection_preview.get()
    if preview is not None:
        if (preview[:4] != (str(registry.directory), revision, record["flight"], state["commit"])
                or phase not in ("review", "check") or state["path"] != record["checkout"]["path"]
                or state["dirty"] or state["untracked"]):
            raise CheckoutError("Landing projection preview is limited to the exact clean review checkout")
        record = copy.deepcopy(record)
        record["landing"]["evidence_grant_projection"] = preview[4]
    guard = record["checkout_guard"]
    main = state["path"] == record["checkout"]["path"]
    binding = {"registry": str(registry.directory), "flight": record["flight"]}
    identity = {"checkout_binding": binding, "repository": record["repository"],
                "path": state["path"], "execution_host": state["execution_host"],
                "git_dir": state["git_dir"], "branch": state["branch"],
                "role": "main" if main else "child",
                "classification": {key: next(item for item in [record["checkout"], *record["children"]]
                                              if item["path"] == state["path"])[key] for key in ("kind", "management")},
                "configuration": record["configuration"],
                "grants": _execution_grants(record), "delivery": record["delivery"], "base": guard["base"],
                "client": guard["client_observation"], "generation": guard["generation"],
                "policy": policy, "execution_open": record["lifecycle"]["state"] in ("active", "review")}
    binding_digest = _digest(identity)
    execution = {key: value for key, value in identity.items() if key != "configuration"}
    scope = _execution_policy(record, state, policy)
    scoped_identity = dict(identity, policy=scope) if scope is not None else None
    scoped_execution = ({key: value for key, value in scoped_identity.items() if key != "configuration"}
                        if scoped_identity is not None else None)
    effective = record_policy_state(record)
    return {"schema": 1, "status": "verified", "flight": record["flight"],
            "registry": str(registry.directory), "registry_revision": revision,
            "checkout_binding": binding, "phase": phase, "repository": copy.deepcopy(record["repository"]),
            "checkout": copy.deepcopy(state), "role": identity["role"],
            "configuration_revision": record["configuration"]["revision"], "review_policy": effective["policy"],
            "original_review_policy": original_review_policy(record),
            "review_policy_revision": effective["revision"],
            "review_policy_revisions": copy.deepcopy(record.get("review_policy_revisions", [])),
            "pending_review_policy": copy.deepcopy(record.get("pending_review_policy")),
            "base": copy.deepcopy(guard["base"]),
            "policy": policy, "binding_digest": binding_digest,
            "head_binding": _digest({"binding_digest": binding_digest, "commit": state["commit"]}),
            "execution_digest": _digest(execution),
            "execution_policy": scope,
            "scoped_binding_digest": _digest(scoped_identity) if scoped_identity is not None else None,
            "scoped_head_binding": (_digest({"binding_digest": _digest(scoped_identity), "commit": state["commit"]})
                                    if scoped_identity is not None else None),
            "scoped_execution_digest": _digest(scoped_execution) if scoped_execution is not None else None,
            "settings_adoptions": copy.deepcopy(record.get("settings_adoptions", [])),
            "configuration_dependency_paths": dependency_paths(dict(record["configuration"]["values"],
                                                                     review_policy=effective["policy"])),
            "unfinished_identity": state["unfinished_identity"], "generation": guard["generation"],
            "limits": ["Point-in-time verification; native selection/recovery is observed, never performed",
                       "No universal interception of external Git, native-client or provider commands",
                       "No cleanup, retention, snapshot or provider-write authority",
                       "Unfinished identity covers HEAD, tracked diffs and nonignored untracked bytes/modes; ignored files are outside that proof"]}


def configured_check(context, name, command):
    """Validate one requested private definition without exporting its catalog.

    The generic checkout report contains no check argv. Only the selected
    request's own name/classification cross this boundary; its exact command
    is compared inside the existing verified Registry snapshot.
    """
    if not isinstance(context, dict) or context.get("status") != "verified":
        raise CheckoutError("Configured checks require a verified checkout")
    if not isinstance(name, str) or not name or not isinstance(command, list) or any(not isinstance(arg, str) or not arg for arg in command):
        raise CheckoutError("Configured check needs its exact recorded name and command")
    binding = context["checkout_binding"]
    record = _registry(binding["registry"]).get(binding["flight"])
    if not record or record["configuration"]["revision"] != context["configuration_revision"]:
        raise CheckoutError("Configuration changed; reconcile the selected check")
    matches = [row for row in record["configuration"]["values"].get("checks", []) if row.get("name") == name]
    if len(matches) != 1:
        raise CheckoutError("Configured check is absent or ambiguous; reconcile the frozen request")
    if command != matches[0]["command"]:
        raise CheckoutError("Configured check command changed; reconcile the frozen request")
    return {key: matches[0][key] for key in ("name", "phase")}


@contextmanager
def settings_publication(intent):
    """Share the existing common transaction lock; never observe half a Save."""
    root = Path(intent["root"])
    state = Path(intent["transaction"])
    from flight_associations import no_links
    no_links(state)
    if (state.name != hashlib.sha256(str(root).encode()).hexdigest()[:24]
            or state.stat().st_uid != os.geteuid() or stat.S_IMODE(state.stat().st_mode) & 0o077):
        raise CheckoutError("Project settings transaction locator changed")
    descriptor = os.open(state / "lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        path = no_links(state / "transaction.json")
        journal = json.loads(path.read_bytes()) if path.exists() else None
        if journal and journal.get("status") not in ("committed", "rolled_back"):
            yield False
        else:
            yield True
    finally:
        os.close(descriptor)


def consume_project_settings(checkout, registry, flight):
    """Mutable controller boundary; verify/audit/status readers never call this."""
    registry = _registry(registry)
    observed = verify(checkout, registry, flight)
    previous = registry.read()
    record = copy.deepcopy(next(row for row in previous["records"] if row["flight"] == flight))
    pending = record.get("pending_configuration")
    if not pending:
        return observed
    cleanup = record.get("cleanup", {})
    if cleanup.get("frozen_binding") or cleanup.get("frozen_delivery"):
        return dict(observed, configuration_adoption="deferred: existing delivery lease")
    if pending.get("host") != socket.gethostname():
        return dict(observed, configuration_adoption="deferred: another host")
    source = Path(pending["root"])
    try:
        if repository_identity(source, record["repository"]["id"]) != record["repository"]:
            raise CheckoutError("Settings project identity changed")
        with settings_publication(pending) as ready:
            if not ready:
                return dict(observed, configuration_adoption="deferred: configuration Save/recovery is in progress")
            from project_config import snapshot
            configured = snapshot(source)
            candidates = [pending, *[row["intent"] for row in reversed(record.get("configuration_intents", []))]]
            intent = next((row for row in candidates if row["root"] == str(source)
                           and row["host"] == socket.gethostname() and row["revision"] == configured["revision"]), None)
            if intent is None or configured["revision"] == record["configuration"]["revision"]:
                return dict(observed, configuration_adoption="deferred: canonical publication not ready")
            from flight_associations import reconfigure
            revised = reconfigure(record, configured, intent["reference"])
            for item in [record["checkout"], *record["children"]]:
                actual = observe(item["path"])
                policy = _policy(item["path"], record["repository"]["id"], None)
                _validate_checkout(actual, item, revised, record["checkout_guard"]["base"], policy, "implementation")
            if snapshot(source)["revision"] != configured["revision"]:
                return dict(observed, configuration_adoption="deferred: settings changed at boundary")
            guard = revised["checkout_guard"]
            guard["configuration_revision"] = configured["revision"]
            guard["history"].append({"action": "settings-adopt", "reference": intent["reference"],
                                     "from_revision": record["configuration"]["revision"], "to_revision": configured["revision"]})
            revised.setdefault("settings_adoptions", []).append(copy.deepcopy(revised["reconfiguration"]))
            if pending == intent:
                revised.pop("pending_configuration", None)
            revised.setdefault("configuration_intents", []).append({"intent": copy.deepcopy(intent), "outcome": "adopted"})
            saved = registry.save(revised, expected_revision=previous["revision"])
            actual = observe(checkout)
            return _report(registry, saved["revision"], saved["record"], actual, "implementation", _policy(checkout, record["repository"]["id"], None))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        return dict(observed, configuration_adoption="deferred: " + str(error))


def _review_settings_blocker(record):
    if record["lifecycle"]["state"] not in ("active", "review"):
        return "Only verified active work can change its review policy"
    if not record.get("checkout_guard") or any(item.get("execution_host") != socket.gethostname()
                                               for item in [record["checkout"], *record["children"]]):
        return "Work needs a verified checkout on this host"
    cleanup = record.get("cleanup", {})
    if cleanup.get("frozen_binding") or cleanup.get("frozen_delivery") or record.get("landing", {}).get("verified_delivery"):
        return "An existing delivery or disposition lease is preserved"
    from flight_associations import retained_artifacts
    if any(row.get("kind") == "native_operation" for row in retained_artifacts(record)):
        return "An unresolved native operation is preserved"
    return None


def review_policy_state(registry, flight):
    """Project-scoped read projection, without taking an execution boundary."""
    record = _registry(registry).get(flight)
    if record is None:
        raise CheckoutError("Flight review policy context is unavailable")
    pending = record.get("pending_review_policy")
    blocker = _review_settings_blocker(record)
    return {**record_policy_state(record),
            "pending": {key: pending[key] for key in ("revision", "policy")} if pending else None,
            "editable": blocker is None and pending is None,
            **({"reason": blocker} if blocker else {})}


def _settings_lease(registry, flight):
    registry._private(create=False)
    path = no_links(registry.directory / ("settings-execution-" + _digest(flight)[:24] + ".lock"))
    return os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)


def bind_review_evidence_root(task, root):
    """Retain the exact private flight proof root before actual reviewer dispatch."""
    context = task.get("_checkout_context") or {}
    if context.get("status") != "verified":
        return
    locator = no_links(Path(root).absolute()).resolve(strict=True)
    info = locator.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise CheckoutError("Review admission requires its owner-only evidence directory")
    binding = context["checkout_binding"]
    registry = _registry(binding["registry"])
    previous = registry.read()
    record = next((row for row in previous["records"] if row["flight"] == binding["flight"]), None)
    if (record is None or record["repository"] != context["repository"] or _review_settings_blocker(record)
            or record["configuration"]["revision"] != context["configuration_revision"]
            or record_policy_state(record)["revision"] != context["review_policy_revision"]):
        raise CheckoutError("Flight changed before review admission; reread its current context")
    if any(locator.is_relative_to(Path(item["path"])) for item in [record["checkout"], *record["children"]]):
        raise CheckoutError("Keep review admissions outside the execution checkout")
    original = record.get("review_evidence_root")
    if original is not None:
        if original != str(locator):
            raise CheckoutError("Review admission must retain the flight's private evidence root")
        return
    record["review_evidence_root"] = str(locator)
    registry.save(record, expected_revision=previous["revision"])


def _review_admission_running(record):
    """A native controller's durable dispatch survives client interruption."""
    root = record.get("review_evidence_root", record["configuration"]["values"]["evidence_dir"])
    path = no_links(Path(root) / "review-admission.json")
    if not path.exists():
        return False
    info = path.stat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) & 0o077):
        raise CheckoutError("Review admission context is not a private regular file")
    admission = json.loads(path.read_bytes())
    if not isinstance(admission, dict) or admission.get("state") not in ("running", "completed", "interrupted", "failed", "unavailable"):
        raise CheckoutError("Review admission context is unavailable; reconcile the recorded reviewer")
    return admission["state"] == "running"


def _consume_review_policy(checkout, registry, flight, boundary):
    """Consume exactly one previously authorized intent under the exclusive lease."""
    current = registry.get(flight)
    if not current or not current.get("pending_review_policy") or _review_settings_blocker(current) or _review_admission_running(current):
        return
    observed = verify(checkout, registry, flight)
    previous = registry.read()
    record = next(row for row in previous["records"] if row["flight"] == flight)
    pending = record.get("pending_review_policy")
    if (observed["registry_revision"] != previous["revision"] or not pending or _review_settings_blocker(record)
            or _review_admission_running(record)):
        return
    record.setdefault("review_policy_revisions", []).append(dict(pending,
        effective_at=datetime.now(timezone.utc).isoformat(), boundary=boundary))
    record.pop("pending_review_policy")
    try:
        registry.save(record, expected_revision=previous["revision"])
    except AssociationError:
        # A simultaneous controller update or another authorized operation won;
        # retain the pending intent on the current durable record and retry at
        # the subsequent boundary instead of silently replacing it.
        if registry.read()["revision"] == previous["revision"]:
            raise


def activate_review_policy(checkout, task=None):
    """Controller dispatch boundary; do nothing during an existing execution lease."""
    context = guard_context(checkout, task=task)
    if context.get("status") != "verified":
        return context
    binding = context["checkout_binding"]
    registry = _registry(binding["registry"])
    if not registry.get(binding["flight"]).get("pending_review_policy"):
        return context
    descriptor = _settings_lease(registry, binding["flight"])
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return context
        _consume_review_policy(checkout, registry, binding["flight"], "controller-dispatch")
    finally:
        os.close(descriptor)
    return guard_context(checkout, task=task)


def request_review_policy(checkout, registry, flight, expected_revision, policy, reference, *, authorize=None):
    """Record the owner's scoped decision, applying only at a verified boundary."""
    if policy is None:
        raise CheckoutError("Select all three review-policy settings")
    selected = normalize_review_policy(policy)
    _text(reference, "owner review-policy confirmation")
    registry = _registry(registry)
    verified = verify(checkout, registry, flight)
    previous = registry.read()
    record = next(row for row in previous["records"] if row["flight"] == flight)
    if (verified["registry_revision"] != previous["revision"] or verified["role"] != "main"
            or verified["repository"] != record["repository"]):
        raise CheckoutError("Flight changed during review-policy authorization; reload its Settings")
    blocker = _review_settings_blocker(record)
    if blocker:
        raise CheckoutError(blocker)
    current = record_policy_state(record)
    pending = record.get("pending_review_policy")
    if current["revision"] != expected_revision or pending:
        # Exact retries after an interrupted response can only observe the
        # original request; different selections/references must reload.
        history = record.get("review_policy_revisions", [])
        prior = pending or (history[-1] if history else None)
        if (not prior or (prior["from_revision"], prior["policy"], prior["reference"])
                != (expected_revision, selected, reference)):
            raise CheckoutError("Stale or conflicting review policy revision; reload before confirming")
        if authorize is not None:
            authorize()
    elif selected == current["policy"]:
        if authorize is not None:
            authorize()
        return review_policy_state(registry, flight)
    else:
        record["pending_review_policy"] = {"from_revision": expected_revision,
            "revision": review_revision_token(expected_revision, selected, reference),
            "before": current["policy"], "policy": selected, "reference": reference,
            "requested_at": datetime.now(timezone.utc).isoformat()}
        registry.save(record, expected_revision=previous["revision"], authorize=authorize)
    # A running check/reviewer lease retains the original policy. Do not wait
    # for its completion in the browser; the next normal boundary will adopt.
    descriptor = _settings_lease(registry, flight)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return review_policy_state(registry, flight)
        _consume_review_policy(checkout, registry, flight, "owner-confirmation")
    finally:
        os.close(descriptor)
    return review_policy_state(registry, flight)


@contextmanager
def review_policy_execution(checkout, task=None):
    """Controller wrapper for one running review, retaining its original policy."""
    with settings_execution(checkout, task, adopt=False) as descriptor:
        yield descriptor


@contextmanager
def settings_execution(checkout, task=None, *, adopt=False):
    """Small recorder lease: current children finish before settings adoption.

    The foreground child inherits this descriptor. There is no daemon or claim
    to intercept arbitrary native/external commands. Read-only admissions hold
    the lease but cannot consume a project-edit decision.
    """
    context = guard_context(checkout, task=task, phase="check")
    if context.get("status") != "verified":
        yield None
        return
    binding = context["checkout_binding"]; registry = _registry(binding["registry"])
    descriptor = _settings_lease(registry, binding["flight"])
    try:
        def boundary(name):
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            _consume_review_policy(checkout, registry, binding["flight"], name)
            if adopt:
                consume_project_settings(checkout, registry, binding["flight"])
        boundary("before-execution")
        fcntl.flock(descriptor, fcntl.LOCK_SH)
        try:
            yield descriptor
        finally:
            boundary("after-execution")
    finally:
        os.close(descriptor)


@contextmanager
def _git_launch_lock(registry):
    # Serialize creation and adoption without holding the Registry's save lock.
    directory = registry._private(create=True)
    descriptor = os.open(no_links(directory / "git-launch.lock"),
                         os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise CheckoutError("Another Git worktree launch is in progress; retry the same launch after it finishes") from error
        yield
    finally:
        os.close(descriptor)


def _capture_contributor_policy(checkout, record):
    values = record["configuration"]["values"]
    if record.get("contributor_review_policy") is not None:
        return  # already captured by the explicit source launch
    metadata = values.get(META, {}).get("fields", {}).get("review_policy", {})
    if ("review_policy" not in values or metadata.get("source") == "default" and not metadata.get("confirmed")) and contributor_source(checkout):
        state = contributor_policy_state(checkout)
        record["contributor_review_policy"] = {"policy": state["policy"], "preference_revision": state["revision"]}


def launch(control_checkout, registry, record, *, base, client_observation, decision=None):
    """Create and adopt one explicitly authorized ordinary Git worktree."""
    proposed = record
    record = validate_record(proposed)
    target = no_links(proposed["checkout"]["path"])
    item = record["checkout"]
    branch = item["branch"]
    if (str(target) != item["path"] or item["kind"] != "disposable-temporary" or item["management"] != "manual"
            or not branch or record["children"] or record["lifecycle"]["state"] != "active"
            or "checkout_guard" in record or "cleanup" in record or "contributor_review_policy" in record):
        raise CheckoutError("Git launch requires one exact new manual, disposable, active branch checkout")

    registry = _registry(registry)
    control = observe(control_checkout)
    root = Path(control["path"])
    identity = repository_identity(root, record["repository"]["id"])
    if identity != record["repository"]:
        raise CheckoutError("Stable control must belong to the proposed worker's repository and clone")
    config = _configuration(root, record)
    fallback = config["checkout_policy"]
    confirmed = config[META]["fields"]["checkout_policy"]["confirmed"]
    if not confirmed or fallback["mode"] != "worktree-required" or fallback["git_fallback"] is not True:
        raise CheckoutError("Git launch requires confirmed worktree-required policy and scoped Git authorization")
    if any(path.is_relative_to(target) for path in (registry.directory, Path(config["evidence_dir"]))):
        raise CheckoutError("Keep the Registry and evidence outside the disposable execution checkout")
    protected_roots = (Path.home() / ".codex/worktrees", Path.home() / ".claude/worktrees",
                       root / ".claude/worktrees")
    if any(target.is_relative_to(path.resolve()) for path in protected_roots):
        raise CheckoutError("Git launch requires a destination outside client-managed worktree directories")

    pinned = _base(root, base)
    if item["commit"] != pinned["commit"]:
        raise CheckoutError("The proposed worker commit must match the pinned Git launch base")
    _git(root, "check-ref-format", "--branch", branch)
    client = _client(client_observation, record["client"])
    if client["name"] != record["client"]["name"]:
        raise CheckoutError("Observed client does not match the proposed flight client")
    decision = _decision(decision)
    launch_binding = {"control_checkout": str(root),
                      "request_sha256": _digest({"record": record, "base": pinned, "client": client, "decision": decision})}

    def overlaps(path):
        other = Path(path)
        return target.is_relative_to(other) or other.is_relative_to(target)

    with _git_launch_lock(registry):
        previous = registry.read()
        existing = next((row for row in previous["records"] if row["flight"] == record["flight"]), None)
        if existing is not None:
            guard = existing.get("checkout_guard", {})
            if (guard.get("git_launch") != launch_binding or guard.get("base") != pinned
                    or existing["repository"] != identity or existing["configuration"] != record["configuration"]
                    or any(existing["checkout"][key] != item[key] for key in ("path", "branch", "kind", "management"))):
                raise CheckoutError("Flight already exists with a different launch binding; verify or reconcile its recorded checkout")
            result = verify(target, registry, record["flight"],
                            session={"client": client["name"], "session": client["sessions"][0]})
            return dict(result, launch={"route": "git", "created": False, "control_checkout": str(root)})

        _capture_contributor_policy(root, record)
        if os.path.lexists(target) or any(overlaps(row["path"]) for row in launch_detection._worktrees(root)):
            raise CheckoutError("Git launch destination exists or overlaps a worktree; preserve and reconcile the exact path")
        for owner in previous["records"]:
            if owner["lifecycle"]["state"] == "closed":
                continue
            for owned in [owner["checkout"], *owner["children"]]:
                if overlaps(owned["path"]) or owner["repository"] == identity and branch == owned["branch"]:
                    raise CheckoutError("Git launch destination or branch already has an unfinished flight owner")
        _reserved_checkout(item, previous["records"], record)
        report = launch_detection.detect(root, registry, identity["id"], record["issues"], record["pull_requests"],
                                         current_flight=record["flight"])
        if report["related"] and not decision.get("dependent_flight"):
            raise CheckoutError("Related unfinished flight requires explicit resume/reuse/wait or deliberate dependent-flight decision")
        policy = resolve_policy(root, identity["id"], branch_names=[branch])
        prospective = dict(control, isolated=True, branch=branch, commit=pinned["commit"])
        _validate_checkout(prospective, item, record, pinned, policy, "implementation", check_identity=False)
        local = _git(root, "show-ref", "--verify", "--quiet", "refs/heads/" + branch, allow_failure=True)
        if local.returncode != 1:
            raise CheckoutError("Git launch requires an unused local branch; verify existing refs before retrying")
        if registry.read()["revision"] != previous["revision"]:
            raise CheckoutError("Flight associations changed before Git launch; refresh the proposed worker")
        if os.path.lexists(target):
            raise CheckoutError("Git launch destination appeared; preserve and reconcile the exact path")

        try:
            _git(root, "worktree", "add", "--no-track", "-b", branch, "--", str(target), pinned["commit"], timeout=120)
        except CheckoutError as error:
            raise CheckoutError(f"Git launch failed for {target} on {branch}. Preserve any resulting path or ref; "
                                f"inspect its actual state before retrying. {error}") from error
        try:
            result = adopt(target, registry, record, base=pinned, decision=decision or None,
                           client_observation=dict(client_observation, selection="manual"), launch_binding=launch_binding)
        except (AssociationError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            raise CheckoutError(f"Git created {target} on {branch}, but checkout adoption failed. Preserve the worker "
                                f"and ref, inspect the Registry, then reconcile or use checkout adopt for the exact worker. {error}") from error
        return dict(result, launch={"route": "git", "created": True, "control_checkout": str(root)})


def adopt(checkout, registry, record, *, base, client_observation, decision=None, policy=None, launch_binding=None):
    registry = _registry(registry)
    record = validate_record(record)
    previous = registry.read()
    decision = _decision(decision)
    existing = next((item for item in previous["records"] if item["flight"] == record["flight"]), None)
    if existing:
        if existing.get("checkout_guard") or existing["lifecycle"]["state"] == "closed" or decision.get("current_flight") is not True:
            raise CheckoutError("Flight already exists; verify/resume or explicitly reconcile it")
        for key in ("task", "card", "repository", "configuration", "grants", "delivery", "checkout", "children", "client"):
            if existing[key] != record[key]:
                raise CheckoutError("Current-flight verifier adoption must preserve existing association " + key)
        record = copy.deepcopy(existing)
    if existing is None:
        if launch_binding is None and "contributor_review_policy" in record:
            raise CheckoutError("Source preference capture is made by checkout selection; use an explicit task policy for overrides")
        _capture_contributor_policy(checkout, record)
    from flight_lifecycle import initialize
    record = initialize(record)
    state = observe(checkout)
    if state["path"] != record["checkout"]["path"]:
        raise CheckoutError("Proposed main checkout is not the actual execution checkout")
    identity = repository_identity(checkout, record["repository"]["id"])
    if identity != record["repository"]:
        raise CheckoutError("Proposed repository identity does not match the actual common Git directory")
    _reserved_checkout(state, [*previous["records"], record] if existing is None else previous["records"], record)
    client = _client(client_observation, record["client"])
    if client["name"] != record["client"]["name"]:
        raise CheckoutError("Observed native client does not match the proposed flight client")
    if client["selection"] != record["checkout"]["management"]:
        raise CheckoutError("Observed native/manual selection does not match checkout management provenance")
    record["client"] = {"name": client["name"], "sessions": client["sessions"]}
    pinned = _base(checkout, base)
    report = launch_detection.detect(checkout, registry, identity["id"], record["issues"], record["pull_requests"],
                                     current_flight=record["flight"])
    other_related = [item for item in report["related"] if item["flight"] != record["flight"]]
    if other_related and not decision.get("dependent_flight"):
        raise CheckoutError("Related unfinished flight requires explicit resume/reuse/wait or deliberate dependent-flight decision")
    anchors = {}
    main_policy = None
    for item in [record["checkout"], *record["children"]]:
        actual = state if item["path"] == state["path"] else observe(item["path"])
        _reserved_checkout(actual, [*previous["records"], record] if existing is None else previous["records"], record)
        if actual["branch"] != item["branch"] or actual["commit"] != item["commit"]:
            raise CheckoutError("Proposed checkout branch/commit differs from actual native selection; refresh the explicit adoption record")
        observed_policy = _policy(actual["path"], identity["id"], policy)
        _validate_checkout(actual, item, record, pinned, observed_policy, "implementation", check_identity=False)
        if (actual["dirty"] or actual["untracked"]) and decision.get("adopt_existing") is not True:
            raise CheckoutError("Dirty/untracked existing work has unknown ownership; explicitly reconcile adoption before edits")
        item.update(branch=actual["branch"], commit=actual["commit"], execution_host=actual["execution_host"])
        anchors[item["path"]] = _anchor(actual, item)
        if item is record["checkout"]:
            main_policy = observed_policy
    for item in [record["checkout"], *record["children"]]:
        fresh = observe(item["path"])
        if (fresh["branch"] != item["branch"] or fresh["commit"] != item["commit"]
                or fresh["git_dir"] != anchors[item["path"]]["git_dir"]
                or fresh["execution_host"] != anchors[item["path"]]["execution_host"]
                or fresh["unfinished_identity"] != anchors[item["path"]]["unfinished_identity"]):
            raise CheckoutError("Checkout changed during adoption; refresh the explicit native observation")
        if item["path"] == state["path"]:
            state = fresh
    record["checkout_guard"] = {"version": 1, "base": pinned, "generation": 1,
                                "configuration_revision": record["configuration"]["revision"],
                                "client_observation": client, "anchors": anchors,
                                "history": [{"action": "adopt", "decision": decision, "checkout": copy.deepcopy(record["checkout"]),
                                             "children": copy.deepcopy(record["children"]), "client": client}]}
    if launch_binding is not None:
        record["checkout_guard"]["git_launch"] = launch_binding
    saved = registry.save(record, expected_revision=previous["revision"])
    return _report(registry, saved["revision"], saved["record"], state, "implementation", main_policy)


def verify(checkout, registry, flight=None, *, phase="implementation", session=None, policy=None):
    registry = _registry(registry)
    state = observe(checkout)
    previous = registry.read()
    owners = [record for record in previous["records"] if record["lifecycle"]["state"] != "closed"
              and any(item["path"] == state["path"] for item in [record["checkout"], *record["children"]])]
    if flight is None:
        if len(owners) != 1:
            raise CheckoutError("Actual execution checkout has no unique active flight owner")
        record = owners[0]
    else:
        record = next((item for item in previous["records"] if item["flight"] == flight), None)
        if record is None or record["lifecycle"]["state"] == "closed":
            raise CheckoutError("Selected flight is missing or closed; explicit context cannot become unbound")
        if not owners or owners[0]["flight"] != flight:
            raise CheckoutError("Actual execution checkout is not owned by the selected flight")
    guard = record.get("checkout_guard")
    if not isinstance(guard, dict) or guard.get("version") != 1:
        raise CheckoutError("Existing association lacks verified checkout binding; explicitly reconcile it")
    expected_client = {"name": guard["client_observation"]["name"], "sessions": guard["client_observation"]["sessions"]}
    if record["client"] != expected_client:
        raise CheckoutError("Recorded client association changed without explicit checkout reconciliation")
    if guard.get("configuration_revision") != record["configuration"]["revision"]:
        raise CheckoutError("Flight configuration revision changed; explicitly reconcile required checkout/check/evidence revalidation")
    merged_runtime = phase == "runtime-reconciliation" and record["lifecycle"]["state"] == "merged"
    if record["lifecycle"]["state"] not in ("active", "review") and not merged_runtime:
        raise CheckoutError("Flight is paused or completed; explicitly reconcile resume before execution")
    if phase == "runtime-reconciliation" and not merged_runtime:
        raise CheckoutError("Post-merge runtime verification requires a merged recorded flight")
    _reserved_checkout(state, previous["records"], record)
    if session is not None:
        if isinstance(session, dict):
            client = session.get("client") or session.get("name")
            session_id = session.get("session")
            if client and client != guard["client_observation"]["name"]:
                raise CheckoutError("Native client changed; explicit cross-client reconciliation required")
        else:
            session_id = session
        if session_id not in guard["client_observation"]["sessions"]:
            raise CheckoutError("Native session is not associated with this flight; explicitly reconcile resume")
    observed_policy = None
    for item in [record["checkout"], *record["children"]]:
        actual = state if item["path"] == state["path"] else observe(item["path"])
        _reserved_checkout(actual, previous["records"], record)
        current_policy = _policy(actual["path"], record["repository"]["id"], policy)
        item_phase = phase if item["path"] == state["path"] else "implementation"
        _validate_checkout(actual, item, record, guard["base"], current_policy, item_phase)
        anchor = guard["anchors"].get(item["path"], {})
        if (actual["git_dir"] != anchor.get("git_dir") or actual["execution_host"] != anchor.get("execution_host")) or any(anchor.get(key) != item[key] for key in ("branch", "commit", "kind", "management")):
            raise CheckoutError("Checkout recorded/administrative identity drifted; explicitly reconcile restore/move")
        if item["path"] == state["path"]:
            observed_policy = current_policy
    if phase == "delivery" and record.get("pending_review_policy"):
        raise CheckoutError("A confirmed review policy change is pending; reconcile its execution boundary before delivery")
    if phase == "delivery" and state["path"] != record["checkout"]["path"]:
        raise CheckoutError("Only the main flight checkout may deliver; preserve child ownership")
    fresh = observe(checkout)
    if any(fresh[key] != state[key] for key in ("path", "execution_host", "git_dir", "git_common_dir", "branch")):
        raise CheckoutError("Checkout identity changed during verification; reconcile the actual native context")
    selected = next(item for item in [record["checkout"], *record["children"]] if item["path"] == fresh["path"])
    _validate_checkout(fresh, selected, record, guard["base"], observed_policy, phase)
    if merged_runtime:
        delivery = (record.get("landing") or {}).get("verified_delivery") or {}
        if (fresh["path"] != record["checkout"]["path"] or delivery.get("merged") is not True
                or fresh["commit"] != delivery.get("head") or fresh["dirty"] or fresh["untracked"]):
            raise CheckoutError("Post-merge runtime verification requires the exact original clean merged checkout")
    if registry.read()["revision"] != previous["revision"]:
        raise CheckoutError("Flight associations changed during verification; reread the current ownership")
    state = fresh
    return _report(registry, previous["revision"], record, state, phase, observed_policy)


def reconcile(registry, flight, checkout, reference, *, previous_path=None, client_observation=None,
              session=None, previous_observation=None, policy=None):
    registry = _registry(registry)
    _text(reference, "explicit reconciliation reference")
    previous = registry.read()
    record = next((item for item in previous["records"] if item["flight"] == flight), None)
    if record is None or record["lifecycle"]["state"] == "closed":
        raise CheckoutError("Cannot resume a missing or closed flight")
    record = copy.deepcopy(record)
    guard = record.get("checkout_guard")
    if not isinstance(guard, dict) or guard.get("version") != 1:
        raise CheckoutError("Unverified legacy association requires explicit adoption/reconfiguration, not guessed recovery")
    old_path = str(Path(previous_path).resolve()) if previous_path else record["checkout"]["path"]
    item = next((item for item in [record["checkout"], *record["children"]] if item["path"] == old_path), None)
    if item is None:
        raise CheckoutError("Reconciliation must name an existing owned main/child checkout")
    state = observe(checkout)
    if state["git_common_dir"] != record["repository"]["git_common_dir"]:
        raise CheckoutError("Cross-clone recovery cannot silently change repository ownership")
    _reserved_checkout(state, previous["records"], record)
    if not _ancestor(checkout, item["commit"], state["commit"]):
        raise CheckoutError("Reconciliation cannot establish preservation of the prior unfinished commit")
    moved = state["path"] != old_path
    old_anchor = guard["anchors"].get(old_path, {})
    restored = (state["git_dir"] != old_anchor.get("git_dir")
                or old_anchor.get("execution_host") is not None and state["execution_host"] != old_anchor["execution_host"])
    if moved and Path(old_path).exists():
        raise CheckoutError("Prior checkout still exists; preserve its unfinished ownership instead of replacing it")
    if moved or restored:
        expected = guard["anchors"].get(old_path, {}).get("unfinished_identity")
        if previous_observation is not None:
            if (not isinstance(previous_observation, dict) or previous_observation.get("flight") != flight
                    or previous_observation.get("generation") != guard["generation"]
                    or previous_observation.get("checkout", {}).get("path") != old_path
                    or previous_observation.get("checkout_binding") != {"registry": str(registry.directory), "flight": flight}):
                raise CheckoutError("Prior native move observation does not bind the current flight/checkout generation")
            expected = previous_observation.get("unfinished_identity")
        if not expected or expected != state["unfinished_identity"]:
            raise CheckoutError("Moved/restored unfinished work identity is uncertain; retain the prior checkout and reconcile evidence")
    current_policy = _policy(checkout, record["repository"]["id"], policy)
    _validate_checkout(state, item, record, guard["base"], current_policy, "implementation", check_identity=False)
    for other in [record["checkout"], *record["children"]]:
        if other is item:
            continue
        other_state = observe(other["path"])
        _reserved_checkout(other_state, previous["records"], record)
        other_policy = _policy(other["path"], record["repository"]["id"], policy)
        _validate_checkout(other_state, other, record, guard["base"], other_policy, "implementation")
        anchor = guard["anchors"].get(other["path"], {})
        if (other_state["git_dir"] != anchor.get("git_dir") or other_state["execution_host"] != anchor.get("execution_host")) or any(anchor.get(key) != other[key] for key in ("branch", "commit", "kind", "management")):
            raise CheckoutError("Another owned checkout needs explicit reconciliation before accepting flight-wide reconfiguration")
    fresh = observe(checkout)
    if any(fresh[key] != state[key] for key in ("path", "execution_host", "git_dir", "git_common_dir", "branch", "commit", "unfinished_identity")):
        raise CheckoutError("Native checkout changed during reconciliation; retain and refresh its actual observation")
    old = {"checkout": copy.deepcopy(item), "client": copy.deepcopy(record["client"]),
           "client_observation": copy.deepcopy(guard["client_observation"]), "lifecycle": copy.deepcopy(record["lifecycle"])}
    if client_observation is not None:
        client = _client(client_observation, record["client"])
    elif session is not None:
        observation = copy.deepcopy(guard["client_observation"])
        observation["sessions"] = [_text(session, "reconciled client session")]
        client = _client(observation, record["client"])
    else:
        client = guard["client_observation"]
    item.update(path=state["path"], branch=state["branch"], commit=state["commit"], execution_host=state["execution_host"])
    guard["anchors"].pop(old_path, None)
    guard["anchors"][state["path"]] = _anchor(state, item)
    guard["client_observation"] = client
    guard["configuration_revision"] = record["configuration"]["revision"]
    record["client"] = {"name": client["name"], "sessions": client["sessions"]}
    guard["generation"] += 1
    guard["history"].append({"action": "reconcile", "reference": reference, "previous": old,
                             "checkout": copy.deepcopy(item), "client_observation": client,
                             "unfinished_identity": state["unfinished_identity"],
                             "required_revalidation": ["checkout", "checks", "evidence", "review"]})
    record["lifecycle"]["state"] = "active"
    saved = registry.save(record, expected_revision=previous["revision"])
    return _report(registry, saved["revision"], saved["record"], state, "implementation", current_policy)


def release(registry, flight, reference, *, policy=None, control_checkout=None,
            client_state=None, preservation=None):
    registry = _registry(registry)
    _text(reference, "closeout/handoff reference")
    previous = registry.read()
    record = next((item for item in previous["records"] if item["flight"] == flight), None)
    if record is None:
        raise CheckoutError("Flight is missing")
    manual = record.get("cleanup", {}).get("registration", {}).get("post_merge_manual")
    if manual and reference != manual["reference"]:
        raise CheckoutError("Release must use the recorded post-merge owner decision reference")
    synthetic = record.get("cleanup", {}).get("registration", {}).get("synthetic_manual")
    if synthetic and reference != synthetic["reference"]:
        raise CheckoutError("Release must use the recorded synthetic owner decision reference")
    superseded = record.get("cleanup", {}).get("registration", {}).get("superseded")
    if superseded and reference != superseded["reference"]:
        raise CheckoutError("Release must use the recorded superseded owner decision reference")
    retention = record.get("cleanup", {}).get("registration", {}).get("post_merge_retention")
    if retention and reference != retention["reference"]:
        raise CheckoutError("Release must use the recorded post-merge retention reference")
    cleanup = record.get("cleanup", {})
    recovered = next((entry for entry in reversed(cleanup.get("owner_amendments", []))
                      if entry["decision"].get("kind") == "retrospective-closeout"
                      and "pre_removal" in entry.get("evidence", {})), None)
    if recovered and reference != recovered["decision"]["reference"]:
        raise CheckoutError("Release must use the recorded post-merge owner decision reference")
    if record["lifecycle"]["state"] == "closed":
        releases = [x for x in record.get("checkout_guard", {}).get("history", []) if x.get("action") == "release"]
        if not releases or releases[-1].get("reference") != reference:
            raise CheckoutError("Flight already closed under a different release decision")
        from flight_lifecycle import closure_status
        current = closure_status(control_checkout or record["checkout"]["path"], registry, flight,
                                 policy=policy, client_state=client_state, preservation=preservation)
        if not current.get("complete"):
            raise CheckoutError("Released disposition changed; preserve reservations and reconcile current state")
        return {"schema": 1, "status": "released", "flight": flight, "registry": str(registry.directory),
                "registry_revision": previous["revision"], "record": record, "idempotent": True}
    record = copy.deepcopy(record)
    guard = record.get("checkout_guard")
    if not isinstance(guard, dict):
        raise CheckoutError("Unverified association needs explicit closeout reconciliation")
    if isinstance(record.get("cleanup"), dict) and record["cleanup"].get("protocol") == "required-v1":
        from flight_lifecycle import closure_status
        control = control_checkout or record["checkout"]["path"]
        if not Path(control).is_dir():
            raise CheckoutError("Removed execution checkout requires an explicit retained control_checkout for closeout")
        disposition = closure_status(control, registry, flight, policy=policy,
                                     client_state=client_state, preservation=preservation)
        if not disposition.get("disposition_complete", disposition.get("complete")):
            raise CheckoutError("PR & Merge cleanup/disposition pending: " + "; ".join(disposition.get("blockers", [])))
        # A complete approved handoff may have no independently eligible
        # mutation. Freeze its verified delivery here rather than requiring the
        # owning chat to manufacture a removal merely to obtain a lease.
        record["cleanup"].setdefault("frozen_binding", copy.deepcopy(disposition.get("binding")))
        record["cleanup"].setdefault("frozen_delivery", copy.deepcopy(disposition.get("delivery")))
        record["cleanup"]["state"] = ("complete" if disposition.get("cleanup_complete", True)
                                         else "closed_with_retained_artifacts")
        record["cleanup"]["closure"] = copy.deepcopy(disposition)
    guard["history"].append({"action": "release", "reference": reference,
                             "checkout": copy.deepcopy(record["checkout"]), "children": copy.deepcopy(record["children"]),
                             "previous_lifecycle": copy.deepcopy(record["lifecycle"]),
                             "disposition": "Execution session released; retained artifact ownership/reservations survive",
                             "cleanup_complete": record.get("cleanup", {}).get("closure", {}).get("cleanup_complete")})
    guard["generation"] += 1
    record["lifecycle"]["state"] = "closed"
    if record.get("cleanup", {}).get("state") == "closed_with_retained_artifacts":
        record["lifecycle"]["disposition"] = "closed with retained artifacts"
    elif record.get("landing", {}).get("verified_delivery") and record.get("cleanup", {}).get("state") == "complete":
        record["lifecycle"]["disposition"] = "cleanup complete"
    elif synthetic and record.get("cleanup", {}).get("state") == "complete":
        record["lifecycle"]["disposition"] = "synthetic baseline cleanup complete"
    elif superseded and record.get("cleanup", {}).get("state") == "complete":
        record["lifecycle"]["disposition"] = "superseded cleanup complete"
    saved = registry.save(record, expected_revision=previous["revision"])
    return {"schema": 1, "status": "released", "flight": flight, "registry": str(registry.directory),
            "registry_revision": saved["revision"], "record": saved["record"],
            "limits": ["No files, refs, worktrees, evidence or child records removed"]}


def _binding(value):
    if not isinstance(value, dict) or set(value) != {"registry", "flight"}:
        raise CheckoutError("Selected checkout_binding requires exactly registry and flight")
    return {"registry": str(_registry(value["registry"]).directory), "flight": _text(value["flight"], "selected flight")}


def guard_context(checkout, task=None, phase="implementation", *, policy=None):
    task_binding = _binding(task["checkout_binding"]) if isinstance(task, dict) and "checkout_binding" in task else None
    registry_env, flight_env = os.environ.get("FLIGHTCHECK_REGISTRY"), os.environ.get("FLIGHTCHECK_FLIGHT")
    if bool(registry_env) != bool(flight_env):
        raise CheckoutError("Explicit flight environment requires both FLIGHTCHECK_REGISTRY and FLIGHTCHECK_FLIGHT")
    env_binding = _binding({"registry": registry_env, "flight": flight_env}) if registry_env else None
    if task_binding and env_binding and task_binding != env_binding:
        raise CheckoutError("Task and environment checkout bindings disagree; reconcile the selected context")
    binding = task_binding or env_binding
    session_id = os.environ.get("FLIGHTCHECK_SESSION") or os.environ.get("CODEX_THREAD_ID") or os.environ.get("CLAUDE_SESSION_ID")
    client = os.environ.get("FLIGHTCHECK_CLIENT")
    if not client and not os.environ.get("FLIGHTCHECK_SESSION"):
        if os.environ.get("CODEX_THREAD_ID") and os.environ.get("CLAUDE_SESSION_ID"):
            raise CheckoutError("Ambiguous native client/session context; explicitly select and reconcile the actual client")
        client = "codex" if os.environ.get("CODEX_THREAD_ID") else "claude" if os.environ.get("CLAUDE_SESSION_ID") else None
    session = {"client": client, "session": session_id} if session_id or client else None
    if binding:
        return verify(checkout, binding["registry"], binding["flight"], phase=phase, session=session, policy=policy)
    try:
        registry = default_registry(checkout)
    except CheckoutError:
        # Standalone legacy evidence helpers also run outside Git repositories.
        probe = _git(checkout, "rev-parse", "--show-toplevel", allow_failure=True)
        if probe.returncode:
            return {"schema": 1, "status": "unbound", "checkout": {"path": str(Path(checkout).resolve())},
                    "limits": ["Standalone legacy context; no selected flight checkout protection"]}
        raise
    root = str(Path(_out(checkout, "rev-parse", "--show-toplevel")).resolve())
    records = registry.read()["records"]
    owners = [record for record in records if record["lifecycle"]["state"] != "closed"
              and any(item["path"] == root for item in [record["checkout"], *record["children"]])]
    if owners:
        return verify(checkout, registry, owners[0]["flight"], phase=phase, session=session, policy=policy)
    common = str(Path(_out(checkout, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve())
    branch = _out(checkout, "branch", "--show-current")
    for owner in records:
        ref = "refs/heads/" + branch if branch and owner["repository"]["git_common_dir"] == common else None
        if any(row["kind"] != "remote_branch" for row in reservation_conflicts(owner, path=root, ref=ref)):
            raise CheckoutError("Retained or unresolved artifact requires explicit ownership reconciliation with " + owner["flight"])
    return {"schema": 1, "status": "unbound", "checkout": {"path": str(Path(checkout).resolve())},
            "limits": ["Standalone legacy context; no selected flight checkout protection"]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("launch", "adopt", "verify", "reconcile", "release", "review-policy", "revise-review-policy", "contributor-policy", "set-contributor-policy"))
    parser.add_argument("--checkout", type=Path, default=Path.cwd())
    parser.add_argument("--registry", type=Path)
    parser.add_argument("--flight")
    parser.add_argument("--phase", default="implementation", choices=("implementation", "check", "review", "delivery"))
    parser.add_argument("--record", type=Path, help="Private complete foundation association JSON")
    parser.add_argument("--base")
    parser.add_argument("--client-observation", type=Path, help="Private actual native/manual observation JSON")
    parser.add_argument("--decision", type=Path, help="Private explicit owner decision JSON")
    parser.add_argument("--reference")
    parser.add_argument("--expected-revision", help="Exact owner-reviewed policy revision")
    parser.add_argument("--review-policy", type=Path, help="Private JSON file containing the three review-policy booleans")
    parser.add_argument("--previous-path", type=Path)
    parser.add_argument("--previous-observation", type=Path)
    parser.add_argument("--session")
    parser.add_argument("--control-checkout", type=Path, help="Same-repository retained controller for completed disposable checkout")
    parser.add_argument("--client-state", type=Path, help="Current bounded client availability/safe-leave observation for closeout")
    parser.add_argument("--preservation", type=Path, help="Current exact private-asset preservation receipt for closeout")
    args = parser.parse_args(argv)
    try:
        registry = _registry(args.registry) if args.registry else default_registry(args.checkout)
        read = lambda path: json.loads(path.read_bytes()) if path else None
        if args.action in ("launch", "adopt"):
            if not args.record or not args.base or not args.client_observation:
                raise CheckoutError(args.action + " requires --record, --base and --client-observation")
            operation = launch if args.action == "launch" else adopt
            result = operation(args.checkout, registry, read(args.record), base=args.base,
                               client_observation=read(args.client_observation), decision=read(args.decision))
        elif args.action == "verify":
            result = verify(args.checkout, registry, args.flight, phase=args.phase, session=args.session)
        elif args.action == "reconcile":
            result = reconcile(registry, args.flight, args.checkout, args.reference,
                               previous_path=args.previous_path, client_observation=read(args.client_observation),
                               session=args.session, previous_observation=read(args.previous_observation))
        elif args.action == "review-policy":
            if not args.flight:
                raise CheckoutError("Specify the exact flight")
            verify(args.checkout, registry, args.flight)
            result = review_policy_state(registry, args.flight)
        elif args.action == "revise-review-policy":
            if not all((args.flight, args.reference, args.expected_revision, args.review_policy)):
                raise CheckoutError("Review policy changes require exact flight, revision, owner reference and policy")
            result = request_review_policy(args.checkout, registry, args.flight, args.expected_revision,
                                           read(args.review_policy), args.reference)
        elif args.action == "contributor-policy":
            result = contributor_policy_state(args.checkout)
        elif args.action == "set-contributor-policy":
            if not all((args.reference, args.expected_revision, args.review_policy)):
                raise CheckoutError("Contributor preferences require exact revision, owner reference and policy")
            result = set_contributor_policy(args.checkout, args.expected_revision, read(args.review_policy), args.reference)
        else:
            result = release(registry, args.flight, args.reference, control_checkout=args.control_checkout,
                             client_state=read(args.client_state), preservation=read(args.preservation))
        print(json.dumps(result, indent=2))
        return 0
    except (AssociationError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(json.dumps({"schema": 1, "status": "blocked", "reason": str(error)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
