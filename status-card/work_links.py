"""Project confirmed Registry work onto the card without changing ownership."""
from collections import defaultdict
from pathlib import Path
import subprocess

from link_metadata import identity, iso


ASSOCIATION_NOTICE = "Work Links association unavailable. Reconcile the recorded flight and checkout."
AMBIGUITY_NOTICE = "Work Links association is ambiguous. Confirm the owning flight."
PARENT_NOTICE = "Work Links epic context unavailable. Verify the issue parent or confirmed epic association."


def registry_for(project, binding):
    # Use the shared helper in source and installed adapters.
    import sys
    root = Path(__file__).resolve().parents[1]
    scripts = next(path for path in (root / "workflow/scripts", root / "scripts")
                   if (path / "flight_associations.py").is_file())
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from checkout_guard import default_registry
    from flight_associations import Registry
    return Registry(binding["registry"]) if binding is not None else default_registry(project)


def registry_stamp(path):
    try:
        state = Path(path).stat()
        return state.st_dev, state.st_ino, state.st_mtime_ns
    except FileNotFoundError:
        return None


def scopes(project, task, repository, binding):
    source = None
    try:
        registry = registry_for(project, binding)
        source = str(registry.path), registry_stamp(registry.path)
        state = registry.read()
        from flight_associations import repository_identity
        expected = repository_identity(project, repository)
        records = [record for record in state["records"]
                   if record["card"] == task and record["repository"]["id"].casefold() == repository.casefold()
                   and record["repository"]["git_common_dir"] == expected["git_common_dir"]]
        if binding is not None and not any(record["flight"] == binding["flight"] for record in records):
            return [], ASSOCIATION_NOTICE, source
        if records:
            paths = {row["path"] for record in records for row in [record["checkout"], *record["children"]]}
            if str(project) not in paths and project != Path(expected["git_common_dir"]).parent:
                return [], ASSOCIATION_NOTICE, source
        return records, None, source
    except (OSError, ValueError, KeyError, TypeError, StopIteration, ImportError, AttributeError, subprocess.SubprocessError):
        return [], ASSOCIATION_NOTICE if binding is not None else None, source


def actual_checkout(record, row):
    from checkout_guard import _ancestor, observe
    guard = record["checkout_guard"]
    actual = observe(row["path"])
    anchor = guard["anchors"][row["path"]]
    if (guard.get("version") != 1 or guard["configuration_revision"] != record["configuration"]["revision"]
            or actual["git_common_dir"] != record["repository"]["git_common_dir"]
            or actual["git_dir"] != anchor["git_dir"] or actual["execution_host"] != anchor["execution_host"]
            or any(anchor.get(key) != row[key] for key in ("branch", "commit", "kind", "management"))
            or actual["branch"] != row["branch"]):
        raise ValueError("Unreconciled execution checkout")
    if (not _ancestor(row["path"], guard["base"]["commit"], actual["commit"])
            or not _ancestor(row["path"], row["commit"], actual["commit"])):
        raise ValueError("Execution checkout does not preserve the recorded commits")
    return actual


def checkout_signature(actual):
    keys = ("path", "git_dir", "git_common_dir", "branch", "execution_host", "unfinished_identity")
    return {key: actual[key] for key in keys}


def checkouts_current(observations):
    if not observations:
        return True
    from checkout_guard import observe

    def matches(expected):
        return checkout_signature(observe(expected["path"])) == expected

    try:
        if not all(map(matches, observations)):
            return False
        # Revisit earlier samples after reaching the last checkout so an
        # intervening state change can invalidate the entire batch.
        return all(map(matches, reversed(observations[:-1])))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return False


def work_facts(record):
    """Return candidate and durable work facts qualified to this adopted flight."""
    lifecycle = record["lifecycle"]["state"]
    sync = record.get("status_sync", {})
    scopes = {row["issue"]: row for row in sync.get("work", [])}
    observations = sync.get("card_work", {})
    if lifecycle == "closed":
        accepted = {issue: item["observed_at"] for issue in record["issues"]
                    if (item := observations.get(str(issue), {})).get("state") == "accepted"
                    and scopes.get(issue, {}).get("scope") == "full"
                    and scopes[issue].get("role") in ("implementation", "implementation_epic")}
        return None, accepted, {}, []
    if lifecycle not in ("active", "review", "paused", "merged"):
        return None, {}, {}, []
    from maintainer import candidate
    main = record["checkout"]
    observed = [actual_checkout(record, item) for item in [main, *record["children"]]]
    current = candidate(Path(main["path"]))
    base = record["checkout_guard"]["base"]["commit"]
    changed = any(item["tracked_changes"] or item["commit"] != base for item in observed)
    started = {}
    for issue in record["issues"]:
        scope = scopes.get(issue)
        if scopes and (not scope or scope.get("role") not in ("implementation", "implementation_epic")):
            continue
        note = observations.get(str(issue), {})
        if note.get("state") == "started":
            started[issue] = note["observed_at"]
        elif changed and len(record["issues"]) == 1:
            # A legacy flight may have observable authored work even when its
            # former tracker policy kept no lifecycle observations.
            started[issue] = None
    return current, {}, started, [checkout_signature(item) for item in observed]


def configured_epics(record, repository):
    values = record["configuration"]["values"]
    resources = values.get("resources", {})
    fields = values.get("_flightcheck", {}).get("fields", {})
    from project_config import encoded, revision
    for name in ("roadmap_epic", "implementation_epic"):
        value = resources.get(name)
        metadata = fields.get("resources." + name, {})
        if (not isinstance(value, str) or metadata.get("confirmed") is not True
                or not metadata.get("confirmation_reference")
                or metadata.get("value_sha256") != revision(encoded(value))):
            continue
        try:
            key = identity({"kind": "epic", "url": value})
        except ValueError:
            continue
        if key["repository"] == repository:
            role = "roadmap_context" if name == "roadmap_epic" else "implementation_context"
            yield key["number"], role


def url_for(repository, kind, number):
    return f"https://github.com/{repository}/{'pull' if kind == 'pr' else 'issues'}/{number}"


def project_links(project, data, details, supplied, repository, *, before, parent_for, now):
    """Return scoped raw links, tracked execution observations and a safe diagnostic."""
    task, candidate = data["task"], data["candidate"]
    records, notice, source = scopes(project, task, repository, details.get("checkout_binding"))
    if not records and not notice:
        if "work_links_notice" not in before:
            return None
        notice = ASSOCIATION_NOTICE
    previous = {(row["kind"], row["url"]): row.get("work_status", {}) for row in before.get("links", [])}
    rows = {}
    for row in supplied:
        try:
            key = identity(row)
            index = row["kind"], key["url"]
        except ValueError:
            index = row["kind"], row["url"]
        row = dict(row)
        row.pop("flight", None)
        row.pop("work_status", None)
        row.pop("epic_role", None)
        rows[index] = row
    active, accepted, owned = defaultdict(list), defaultdict(list), defaultdict(list)
    pull_requests = set()
    tracked = {}
    checkout_observations = []
    context_epics = {}
    tracked_source = details.get("tracked_flights", before.get("tracked_flights", {}))
    for record in records:
        flight = record["flight"]
        for issue in record["issues"]:
            owned[issue].append(record)
        pull_requests.update(record["pull_requests"])
        try:
            head, completed, started, checkouts = work_facts(record)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
            notice = ASSOCIATION_NOTICE
            continue
        checkout_observations.extend(checkouts)
        if head is not None:
            tracked[flight] = {"candidate": head}
            observation = tracked_source.get(flight, {})
            if observation.get("candidate") == observation.get("stage_candidate") == head and observation.get("stage"):
                tracked[flight].update(stage=observation["stage"], stage_candidate=head)
        for issue, observed_at in started.items():
            active[issue].append((record, observed_at))
        for issue, observed_at in completed.items():
            accepted[issue].append((record, observed_at))

    def add(kind, number):
        url = url_for(repository, kind, number)
        return rows.setdefault((kind, url), {"kind": kind, "label": f"#{number}", "url": url})

    def qualify(row, state, basis, observed_at=None):
        old = previous.get((row["kind"], row["url"]), {})
        if observed_at is None and (old.get("state"), old.get("basis")) == (state, basis):
            observed_at = old.get("observed_at")
        row["work_status"] = {"state": state, "basis": basis, "candidate": candidate,
                              "observed_at": observed_at or iso(now)}

    for issue, owners in owned.items():
        if all(any(w.get("issue") == issue and w.get("role") == "roadmap"
                   for w in owner.get("status_sync", {}).get("work", [])) for owner in owners):
            continue
        entries = active[issue] or accepted[issue]
        if len(active[issue]) > 1 or (not active[issue] and len(accepted[issue]) > 1):
            add("issue", issue)
            notice = f"{AMBIGUITY_NOTICE} See #{issue}."
            continue
        if not entries:
            add("issue", issue)
            continue
        record, observed_at = entries[0]
        work = next((w for w in record.get("status_sync", {}).get("work", []) if w["issue"] == issue), {})
        kind = "epic" if work.get("role") == "implementation_epic" else "issue"
        row = add(kind, issue)
        if kind == "epic":
            row["epic_role"] = "implementation_epic"
            rows.pop(("issue", row["url"]), None)
        else:
            row["flight"] = record["flight"]
        if active[issue]:
            qualify(row, "active", "started", observed_at)
        else:
            qualify(row, "completed", "accepted", observed_at)
        for epic, role in configured_epics(record, repository):
            if epic != issue:
                context_epics.setdefault(epic, (role, observed_at))
        try:
            parent = parent_for(issue)
        except ValueError:
            notice = notice or PARENT_NOTICE
        else:
            if parent is not None and parent != issue:
                context_epics[parent] = "implementation_parent", observed_at
    for number, (role, observed_at) in context_epics.items():
        row = add("epic", number)
        if "work_status" not in row:
            row["epic_role"] = role
            qualify(row, "active", "started", observed_at)
    for number in pull_requests:
        add("pr", number)
    for row in rows.values():
        if "work_status" not in row:
            # Explicit unknown suppresses the legacy renderer fallback for an
            # unowned/wrong-kind row instead of deriving work from its details.
            qualify(row, "pending", "not_started")
    registered_prs = {url_for(repository, "pr", number) for number in pull_requests}
    return list(rows.values()), tracked, notice, registered_prs, source, checkout_observations
