"""Publish maintainer cards and check implementation replies."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import select
import signal
import subprocess
import sys
import tempfile
import time
from http.client import HTTPConnection, HTTPException
from html.parser import HTMLParser
from pathlib import Path

from task_details import review_policy, task_id
from task_status import (VERDICTS, chat_status, normalize, publication_lock, publish_locked, read_task, task_path,
                         validate_task_url)

FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
QUOTE_PREFIX = re.compile(r" {0,3}> ?")
LIST_PREFIX = re.compile(r" {0,3}(?:[-+*]|(?P<number>[0-9]{1,9})[.)])(?= |$)")
THEMATIC_BREAK = re.compile(r" {0,3}(?:(?:\* *){3,}|(?:- *){3,}|(?:_ *){3,})")
HEADING_LINE = re.compile(r" {0,3}(?:#{1,6}(?: |$)|(?:-+|=+) *$)")
COMMENT_BLOCK = re.compile(r" {0,3}<!--")
INDENT = re.compile(r"[ \t]*")
MARKDOWN_MARKER = re.compile(r">|(?:[-+*]|\d+[.)]|#{1,6})(?=[ \t])")
STATUS_FOOTER = re.compile(r"^FlightCheck:[ \t]+(?:\[)?(?:&lt;|<)[ \t]*status[ \t]*/(?:&gt;|>)")
EMPHASIS = r"(?:\*{1,3}|_{1,3})"
VERDICT_LINE = re.compile(
    rf"^{EMPHASIS}?(?:Verdict|Final disposition){EMPHASIS}?[ \t]*:[ \t]*(?P<value>[^\r\n]*)",
    re.I,
)


def git(cwd, *args):
    return subprocess.check_output(["git", "--no-optional-locks", *args], cwd=cwd)


def git_path(cwd, *args):
    return Path(os.fsdecode(git(cwd, "rev-parse", *args).rstrip(b"\n"))).resolve()


def checkout_details(checkout, task=None, binding=None, current=None):
    """Project the existing #82 association; never select, recover or adopt work."""
    checkout = Path(checkout).resolve()
    git_dir = git_path(checkout, "--path-format=absolute", "--git-dir")
    common_dir = git_path(checkout, "--path-format=absolute", "--git-common-dir")
    branch = os.fsdecode(git(checkout, "branch", "--show-current").rstrip(b"\n")) or None
    legacy = {"worktree": checkout.name} if git_dir != common_dir else {"branch": branch}
    # Keep the legacy helper's default return shape for callers that did not ask
    # to publish a task. Selected task publication always carries explicit identity.
    if task is None:
        return legacy
    current = current or candidate(checkout)
    policy = {}
    execution = {"state":"unknown", "candidate":current,
                 "reason":"No recorded identity is available for the displayed flight."}
    try:
        import sys
        helpers = next(path for path in (Path(__file__).resolve().parents[1] / "workflow/scripts", Path(__file__).resolve().parents[1] / "scripts") if (path / "flight_associations.py").is_file())
        sys.path.insert(0, str(helpers))
        from flight_associations import Registry
        from checkout_guard import default_registry, observe
        from project_config import captured_review_policy, review_policy_state
        registry = Registry(binding["registry"]) if binding else default_registry(checkout)
        records = registry.read()["records"]
        record = registry.get(binding["flight"]) if binding else next((row for row in records if row["card"] == task), None)
        if record is not None:
            if record["card"] != task:
                raise ValueError("Displayed flight and publisher checkout mismatch")
            if record["lifecycle"]["state"] == "closed":
                historical = record["checkout"]
                anchor = record.get("checkout_guard", {}).get("anchors", {}).get(historical["path"], {})
                execution.update(state="verified" if historical.get("execution_host") and anchor.get("git_dir") else "unverified", path=historical["path"], branch=historical["branch"], commit=historical["commit"], historical=True)
                execution.pop("host", None)
                execution.pop("kind", None)
                if historical.get("execution_host"):
                    execution["host"] = historical["execution_host"]
                if anchor.get("git_dir"):
                    execution["kind"] = "checkout" if anchor["git_dir"] == record["repository"]["git_common_dir"] else "worktree"
            else:
                if record["checkout"]["path"] != str(checkout):
                    raise ValueError("Displayed active flight and publisher checkout mismatch")
                actual = observe(checkout)
                anchor = record.get("checkout_guard", {}).get("anchors", {}).get(str(checkout), {})
                if (actual["git_common_dir"] != record["repository"]["git_common_dir"] or actual["git_dir"] != anchor.get("git_dir") or actual["branch"] != record["checkout"]["branch"] or actual["execution_host"] != anchor.get("execution_host")):
                    raise ValueError("Recorded execution identity requires reconciliation")
                execution = {"state":"verified", "candidate":current, "path":str(checkout),
                             "kind":"worktree" if actual["git_dir"] != actual["git_common_dir"] else "checkout",
                             "branch":actual["branch"], "commit":actual["commit"], "host":actual["execution_host"]}
            if "configuration" in record:
                policy["review_policy"] = review_policy(captured_review_policy(record))
                if record.get("review_policy_revisions"):
                    policy["review_policy_revision"] = review_policy_state(record)["revision"]
        elif binding:
            raise ValueError("Selected flight identity is missing")
    except (OSError, ValueError, KeyError, TypeError, StopIteration, ImportError, subprocess.SubprocessError):
        execution = {"state":"unknown", "candidate":current,
                     "reason":"Recorded flight identity is unavailable or mismatched; reconcile its existing checkout binding."}
    return {**legacy, "execution":execution, **policy}


def candidate(checkout):
    digest = hashlib.sha256()
    for args in (
        ("rev-parse", "HEAD"),
        ("diff", "--no-ext-diff", "--no-textconv", "--binary", "HEAD", "--"),
        ("diff", "--cached", "--raw", "HEAD", "--"),
    ):
        digest.update(git(checkout, *args))
        digest.update(b"\0")
    for name in git(checkout, "ls-files", "--others", "--exclude-standard", "-z").split(b"\0"):
        if name:
            metadata = (checkout / os.fsdecode(name)).lstat()
            digest.update(name + b"\0")
            digest.update(repr((metadata.st_mode, metadata.st_size, metadata.st_mtime_ns,
                                metadata.st_ctime_ns)).encode() + b"\0")
    return digest.hexdigest()


def private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    metadata = path.stat()
    if path.is_symlink() or metadata.st_uid != os.geteuid() or metadata.st_mode & 0o077:
        raise ValueError("FlightCheck state directories must be private to the current user")
    return path


def state_dir(checkout):
    base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "flightcheck"
    base = Path(os.environ.get("FLIGHTCHECK_STATE_DIR") or base).expanduser()
    if not base.is_absolute() or checkout in (base.resolve(), *base.resolve().parents):
        raise ValueError("FlightCheck state must use an absolute path outside the checkout")
    common = git_path(checkout, "--path-format=absolute", "--git-common-dir")
    namespace = hashlib.sha256(os.fsencode(common)).hexdigest()[:24]
    return private_dir(private_dir(base) / namespace)


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def write_json(path, value):
    fd, pending = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream)
        os.replace(pending, path)
    finally:
        Path(pending).unlink(missing_ok=True)


def task_dir(state, task):
    return private_dir(private_dir(state / "tasks") / task_id(task))


def turn_file(state, session):
    name = hashlib.sha256(session.encode()).hexdigest()
    return private_dir(state / "turns") / f"{name}.json"


def card_url(task, port):
    return f"http://127.0.0.1:{port}{task_path(task)}"


def prepared_card_url(directory, task, port):
    url = card_url(task, port)
    route = read_json(directory / "reply-route.json")
    if route:
        if not isinstance(route, dict) or route.get("task") != task or route.get("host_url") != url:
            raise ValueError("Reconcile the prepared task route with its publication endpoint")
        url = route.get("user_url") or url
    return validate_task_url(url, task)


def fetch_card(task, port, expected_candidate, publication_port=None):
    connection = HTTPConnection("127.0.0.1", port, timeout=0.75)
    try:
        connection.request("GET", task_path(task) + "status.json")
        response = connection.getresponse()
        if response.status not in (200, 503):
            return None
        status = json.loads(response.read(1024 * 1024))
        if (
            isinstance(status, dict) and status.get("snapshot") == "live" and status.get("task") == task
            and status.get("publicationPort") == (publication_port or port) and status.get("candidate") == expected_candidate
            and (response.status == 200 or status.get("completeness", {}).get("ready") is False)
        ):
            connection.request("GET", task_path(task))
            page = connection.getresponse()
            if page.status == 200 and b"FlightCheck" in page.read(256 * 1024):
                return status
    except (OSError, ValueError, HTTPException):
        return None
    finally:
        connection.close()
    return None


def current_card(task, port, expected_candidate, publication_port=None, timeout=2):
    # Per-read socket timeouts can be extended by trickled bytes. Bound the
    # whole read-only probe; it cannot start listeners or modify private state.
    try:
        if timeout <= 0:
            return None
        result = subprocess.run(
            [sys.executable, "-B", str(Path(__file__).resolve()), "probe", "--task", task,
             "--port", str(port), "--candidate", expected_candidate,
             "--publication-port", str(publication_port or port)],
            capture_output=True, text=True, timeout=min(2, timeout),
        )
        return json.loads(result.stdout) if result.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def card_matches(status, data):
    fields = ("branch", "worktree", "execution", "stages", "stages_declared", "stage_updated_at", "links", "checks", "ci", "history",
              "mode", "completeness", "check_plan", "checks_unavailable", "links_unavailable", "work_links_notice",
              "review_policy", "verdict", "verdict_candidate", "verdict_evidence")
    freshness = data.get("freshness")
    observed = status.get("freshness", {})
    protocol = (not freshness or (all(observed.get(key) == value for key, value in freshness.items()
                                    if key != "state")
                                 and "served_at" in observed
                                 and all(key in observed for key in ("activity_age_seconds", "publication_age_seconds",
                                                                    "heartbeat_age_seconds", "owner_remaining_seconds"))))
    return (all(status.get(key) == data.get(key) for key in fields)
            and status.get("activities", []) == data.get("activities", []) and protocol
            and list(status.get("stages", {})) == list(data.get("stages", {})))


def stop_outdated_listener(snapshot, data, endpoint, *, confirm, deadline):
    pid, port = endpoint.get("pid"), endpoint["port"]
    if type(pid) is not int or pid < 2:
        raise ValueError("The outdated card listener has no recorded process ID")
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ValueError("Listener recovery authorization expired before process inspection")
    try:
        process = subprocess.run(
            ["ps", "-ww", "-p", str(pid), "-o", "uid=", "-o", "command="],
            capture_output=True, text=True, timeout=remaining,
        )
    except subprocess.TimeoutExpired as error:
        raise ValueError("Listener recovery timed out during process inspection") from error
    if process.returncode == 1 and not process.stdout.strip() and not process.stderr.strip():
        return True
    process.check_returncode()
    fields = process.stdout.strip().split(maxsplit=1)
    suffixes = tuple(f"/status-card/serve.py --port {argument} --task-status {snapshot}"
                     for argument in (0, port))
    if len(fields) != 2 or fields[0] != str(os.geteuid()) or not fields[1].endswith(suffixes):
        raise ValueError("The recorded process does not match the outdated card listener")
    # Inspect the process before locking. Only the final snapshot check and
    # signal need to share the publication lock.
    with publication_lock(snapshot.parent, immediate=True) as acquired:
        if not acquired or not confirm():
            return False
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            return True
    deadline = min(deadline, time.monotonic() + 5)
    while (remaining := deadline - time.monotonic()) > 0:
        if current_card(data["task"], port, data["candidate"], timeout=remaining) is None:
            return True
        time.sleep(min(0.05, max(0, deadline - time.monotonic())))
    raise ValueError("The outdated card listener did not stop")


def start_listener(snapshot, data, port, deadline=None, *, commit_endpoint=None):
    server = Path(__file__).with_name("serve.py")
    if deadline is not None and time.monotonic() >= deadline:
        raise ValueError("Listener recovery authorization expired before startup")
    from runtime_resources import Launch
    launch = Launch("listener", data["task"], snapshot.parent)
    try:
        with (snapshot.parent / "listener.log").open("ab") as log:
            process = subprocess.Popen(
                [sys.executable, "-B", str(server), "--port", str(port), "--task-status", str(snapshot)],
                env=launch.environment, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=log, start_new_session=True,
            )
    except OSError:
        launch.abandoned(None)
        raise
    try:
        line = b""
        deadline = min(deadline, time.monotonic() + 5) if deadline is not None else time.monotonic() + 5
        while b"\n" not in line and len(line) < 4096:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([process.stdout], [], [], remaining)[0]:
                break
            chunk = os.read(process.stdout.fileno(), 4096 - len(line))
            if not chunk:
                break
            line += chunk
        prefix = b"FlightCheck status card at http://127.0.0.1:"
        actual, _, _ = line[len(prefix):].partition(b"/")
        if b"\n" not in line or not line.startswith(prefix) or not actual.isdigit():
            raise ValueError("Card listener could not start. Check listener.log in the task directory")
        actual_port = int(actual)
        status = current_card(data["task"], actual_port, data["candidate"],
                              timeout=min(2, max(0, deadline - time.monotonic())))
        if (port and actual_port != port) or not status or not card_matches(status, data):
            raise ValueError("Card listener did not serve the current task")
        endpoint = {"port": actual_port, "pid": process.pid}
        if commit_endpoint is not None:
            # A declined publication uses the normal provisional-process cleanup.
            commit_endpoint(endpoint)
        return endpoint
    except BaseException:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        launch.abandoned(process)
        raise
    finally:
        process.stdout.close()


def retained_card_source(directory, checkout, task, before):
    """Read the already registered publication authority for an implicit resume."""
    from progress import LINK_SOURCE_FIELDS
    from work_links import registry_for, registry_stamp

    monitor = read_json(directory / "monitor.json")
    if not monitor:
        if before.get("execution", {}).get("state") == "verified":
            raise ValueError("Recorded flight publication needs its retained checkout binding")
        return None
    if not isinstance(monitor, dict):
        raise ValueError("Recorded card publication has an invalid checkout binding source")
    if (monitor.get("task") != task or monitor.get("checkout") != str(checkout.resolve())
            or monitor.get("directory") != str(directory)):
        raise ValueError("Recorded card publication belongs to another task or checkout")
    registered = monitor.get("source_value", {})
    recovery = monitor.get("recovery", {})
    if not isinstance(registered, dict) or not isinstance(recovery, dict):
        raise ValueError("Recorded card publication has an invalid checkout binding source")
    binding = registered.get("checkout_binding")
    recovery_binding = recovery.get("checkout_binding")
    if binding and recovery_binding and binding != recovery_binding:
        raise ValueError("Recorded card publication has conflicting checkout bindings")
    source = monitor.get("details_source")
    if source is not None and (not isinstance(source, str) or not Path(source).is_absolute()):
        raise ValueError("Recorded details source must be an absolute path")
    current = json.loads(Path(source).read_text(encoding="utf-8")) if source else {}
    if not isinstance(current, dict):
        raise ValueError("Expected the recorded details source to be an object")
    if source and current.get("checkout_binding") != registered.get("checkout_binding"):
        raise ValueError("Recorded details source has changed its checkout binding")
    binding = binding or recovery_binding
    if binding is None:
        if before.get("execution", {}).get("state") == "verified":
            raise ValueError("Recorded flight publication needs its retained checkout binding")
        return None
    if (not isinstance(binding, dict) or not isinstance(binding.get("registry"), str)
            or not Path(binding["registry"]).is_absolute() or not isinstance(binding.get("flight"), str)):
        raise ValueError("Recorded card publication has an invalid checkout binding")
    if source is not None and registered.get("checkout_binding") != binding:
        if registered.get("checkout_binding") is not None:
            raise ValueError("Recorded details source has an invalid checkout binding")
        if binding["registry"] != str(registry_for(checkout, None).directory):
            raise ValueError("Recorded external checkout binding needs its registered details source declaration")
    if source is None:
        # A ready card seeded from the default Registry can have no details
        # file. The worker request and route establish that prior publication;
        # a recovery-only pointer cannot substitute for an external source.
        route = read_json(directory / "reply-route.json")
        execution = before.get("execution", {})
        context = recovery.get("context")
        checkout_path = str(checkout.resolve())
        default_binding = (str(registry_for(checkout, None).directory) == binding["registry"]
                           and recovery_binding == binding and registered in ({}, {"checkout_binding": binding}))
        verified_execution = (before.get("task") == task and before.get("completeness", {}).get("ready")
                              and execution.get("state") == "verified" and execution.get("candidate") == before.get("candidate")
                              and execution.get("path") == checkout_path)
        # The monitor can advance the verified snapshot between worker
        # requests; the request's candidate records its earlier observation.
        worker_request = (recovery.get("source") == "worker" and recovery.get("task") == task
                          and recovery.get("checkout") == checkout_path
                          and re.fullmatch(r"[a-f0-9]{64}", str(recovery.get("candidate", "")))
                          and type(recovery.get("requested_at")) in (int, float))
        matching_route = (isinstance(context, dict) and route.get("context") == context
                          and context.get("host") == execution.get("host")
                          and context.get("repository") == str(git_path(checkout, "--path-format=absolute", "--git-common-dir"))
                          and route.get("task") == task and route.get("checkout") == checkout_path
                          and route.get("execution") == recovery.get("execution"))
        if not (default_binding and verified_execution and worker_request and matching_route):
            raise ValueError("Recorded checkout binding needs its registered details source")
    elif "source_value" not in monitor:
        raise ValueError("Recorded checkout binding needs its registered details source")
    registry = registry_for(checkout, binding)
    authority = str(registry.path), registry_stamp(registry.path)
    if authority[1] is None:
        raise ValueError("Recorded checkout binding Registry is unavailable")
    fields = {key: current[key] for key in LINK_SOURCE_FIELDS if key in current}
    fields["checkout_binding"] = binding
    return {"source": source, "value": current, "fields": fields, "authority": authority}


def show_card(checkout, state, args):
    directory = task_dir(state, args.task)
    snapshot = directory / "status.json"
    endpoint_file = directory / "endpoint.json"
    from link_metadata import (PREPARE_SECONDS, LinksPublicationConflict, prepare_publication,
                               check_publication_base, work_links_current)
    from task_status import publication_lock
    before = read_task(snapshot) if snapshot.exists() else {}
    original_details = json.loads(args.details.read_text(encoding="utf-8")) if args.details else {}
    if not isinstance(original_details, dict):
        raise ValueError("Expected a details object")
    retained = retained_card_source(directory, checkout, args.task, before) if not args.details else None
    inputs = retained["fields"] if retained is not None else original_details
    prepared_candidate = candidate(checkout)
    previous_candidate = before.get("candidate")
    limits = (time.monotonic() + PREPARE_SECONDS, [0]) if retained is not None else None
    attempts = 3 if retained is not None else 1
    initial_associations = None
    for attempt in range(attempts):
        details = prepare_publication(snapshot, {"mode": "flight", "task": args.task, "candidate": prepared_candidate},
                                       inputs, checkout, before=before, limits=limits)
        associations = {key: details.get(key) for key in ("_work_links_registry", "_work_links_checkouts")}
        if retained is not None:
            if associations["_work_links_registry"] != retained["authority"] or (attempt and associations != initial_associations):
                raise ValueError("Work Links associations changed during preparation; prepare the current flight")
            initial_associations = associations
        current = candidate(checkout)
        if current != prepared_candidate:
            raise ValueError("Checkout changed during card preparation; prepare the current candidate")
        details.pop("branch", None)
        details.pop("worktree", None)
        binding = details.pop("checkout_binding", None)
        identity = checkout_details(checkout, args.task, binding, current)
        if "review_policy_revision" in details and details["review_policy_revision"] != identity.get("review_policy_revision"):
            raise ValueError("Card review policy revision does not match the verified flight")
        if ("review_policy" in identity and "review_policy" in details and details["review_policy"] != identity["review_policy"]
                and not identity.get("review_policy_revision")):
            raise ValueError("Card review policy does not match the captured flight")
        details.update(identity)
        if retained is not None and (details["execution"]["state"] != "verified"
                                     or details["execution"].get("path") != str(checkout.resolve())):
            raise ValueError("Recorded flight publication needs its verified checkout binding")
        if not work_links_current(details, lambda: candidate(checkout) == current):
            raise ValueError("Checkout or Work Links associations changed during preparation; prepare the current flight")
        if attempt and time.monotonic() >= limits[0]:
            raise conflict
        with publication_lock(directory, immediate=True) as acquired:
            if not acquired:
                conflict = ValueError("Card publication is busy; prepare the current checkout again")
            else:
                previous = read_task(snapshot) if snapshot.exists() else {}
                data = {
                    "mode": "flight",
                    "task": args.task, "title": args.title if args.title is not None else previous.get("title", "FlightCheck " + args.task),
                    "summary": args.summary if args.summary is not None else previous.get("summary", ""),
                    "candidate": current,
                    "verdict": args.verdict or previous.get("verdict"),
                    "verdict_candidate": args.verdict_candidate if args.verdict else previous.get("verdict_candidate"),
                    "verdict_evidence": previous.get("verdict_evidence"),
                }
                if args.details and json.loads(args.details.read_text(encoding="utf-8")) != original_details:
                    raise ValueError("Details source changed during card preparation")
                if retained is not None and retained_card_source(directory, checkout, args.task, previous) != retained:
                    raise ValueError("Recorded details source changed during card preparation")
                try:
                    check_publication_base(before, previous, data, details)
                except LinksPublicationConflict as error:
                    conflict = error
                else:
                    if retained is not None and candidate(checkout) != current:
                        raise ValueError("Checkout changed during card preparation; prepare the current candidate")
                    publish_locked(snapshot, data, details, record_verdict=bool(args.verdict),
                                   verified_policy_revision=identity.get("review_policy_revision"))
                    break
        if attempt + 1 == attempts or time.monotonic() >= limits[0]:
            raise conflict
        # Retry a transient preimage or lock conflict only with fresh inputs.
        # A changed authority/candidate still requires explicit reconciliation.
        if not work_links_current(details, lambda: candidate(checkout) == prepared_candidate):
            raise ValueError("Checkout or Work Links associations changed during preparation; prepare the current flight")
        time.sleep(min(.05, max(0, limits[0] - time.monotonic())))
        before = read_task(snapshot)
        if before["task"] != args.task or retained_card_source(directory, checkout, args.task, before) != retained:
            raise ValueError("Recorded details source changed during card preparation")
        if before["candidate"] not in (previous_candidate, prepared_candidate):
            raise ValueError("Candidate changed during metadata preparation")
    # Listener recovery must not hold up status producers for its 15s budget.
    # A separate lock serializes service ownership; card.lock only protects
    # snapshot and metadata reads/commits inside that lifecycle operation.
    from progress import recover_listener, register, start_monitor
    endpoint = read_json(endpoint_file)
    if endpoint:
        endpoint = recover_listener(directory, args.task, allow_incomplete=True)
    else:
        with (directory / "listener.lock").open("a") as listener_lock:
            fcntl.flock(listener_lock, fcntl.LOCK_EX)
            endpoint = read_json(endpoint_file)
            if not endpoint:
                endpoint = start_listener(snapshot, data, 0)
                write_json(endpoint_file, endpoint)
    port = endpoint["port"]
    with (directory / "card.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = read_task(snapshot)
        if data["completeness"]["ready"]:
            register(checkout, state, directory, args.task, args.details, source_value=original_details)
            start_monitor(directory)

    if args.session:
        record_path = turn_file(state, args.session)
        record = read_json(record_path)
        if record:
            record.update(task=args.task, checkout=str(checkout))
            write_json(record_path, record)
    if not data["completeness"]["ready"]:
        print("FlightCheck incomplete: " + " ".join(data["completeness"]["issues"]), file=sys.stderr)
    return chat_status(data, prepared_card_url(directory, args.task, port), "start")


class FooterHTML(HTMLParser):
    """Conservatively keep a footer outside comments and HTML containers."""

    VOID = frozenset(("area", "base", "br", "col", "embed", "hr", "img", "input",
                      "link", "meta", "param", "source", "track", "wbr"))

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.open_tags = []

    def handle_starttag(self, tag, attrs):
        if tag not in self.VOID:
            self.open_tags.append(tag)

    def handle_endtag(self, tag):
        if tag in self.open_tags:
            position = len(self.open_tags) - 1 - self.open_tags[::-1].index(tag)
            del self.open_tags[position:]

    def handle_startendtag(self, tag, attrs):
        # HTML ignores the slash on non-void tags such as <pre/> and <details/>.
        self.handle_starttag(tag, attrs)


def continued_containers(line, containers, quote_indices):
    """A quote needs its marker; a list item needs its content indentation."""
    position = 0
    quotes = 0
    end = len(line.rstrip(" "))
    for depth, indent in enumerate(containers):
        if position >= end:
            # Blank content continues list items until the next quote would
            # require its marker. Do not walk or copy the remaining stack.
            return (quote_indices[quotes] if quotes < len(quote_indices) else len(containers),
                    quotes, position)
        if indent == 0:
            quote = QUOTE_PREFIX.match(line, position)
            if quote is None:
                return depth, quotes, position
            position = quote.end()
            quotes += 1
        elif line.startswith(" " * indent, position):
            position += indent
        else:
            return depth, quotes, position
    return len(containers), quotes, position


def open_containers(line, position, containers, quote_indices, heading_text):
    checked_thematic_break = False
    while True:
        quote = QUOTE_PREFIX.match(line, position)
        if quote:
            quote_indices.append(len(containers))
            containers.append(0)
            position = quote.end()
            heading_text = False
            continue
        item = LIST_PREFIX.match(line, position)
        if not item:
            return position, False
        number = item["number"]
        if heading_text and number is not None and int(number) != 1:
            # An ordered list can interrupt a paragraph only when it starts at one.
            return position, False
        if not checked_thematic_break and THEMATIC_BREAK.fullmatch(line, position):
            return position, False
        checked_thematic_break = True
        spaces = INDENT.match(line, item.end()).end()
        if spaces == len(line):
            # An empty item cannot interrupt paragraph text. A lone hyphen
            # here may underline a setext heading.
            if heading_text:
                return position, False
            containers.append(item.end() - position + 1)
            return spaces, True
        content = spaces if spaces - item.end() <= 4 else item.end() + 1
        containers.append(content - position)
        position = content
        heading_text = False


def unfenced_lines(lines, *, for_status=False):
    """Keep raw HTML for footer placement and exclude completed status examples."""
    fence = ""
    fence_start = 0
    containers = []
    quote_indices = []
    empty_item = False
    heading_text = False
    comment_start = None
    for index, line in enumerate(lines):
        expanded = line.expandtabs(4)
        continued, quotes, position = continued_containers(expanded, containers, quote_indices)
        if empty_item and continued == len(containers) and not expanded[position:].strip(" "):
            continued -= 1
        if fence:
            if continued == len(containers):
                # New container-looking prefixes inside a fence are literal.
                match = FENCE.match(expanded[position:])
                if match and match[1].startswith(fence) and not match[2].strip(" "):
                    fence = ""
                continue
            if for_status:
                for offset in range(fence_start + 1, index):
                    yield offset, lines[offset]
            fence = ""

        if comment_start is not None:
            if continued == len(containers):
                if "-->" in expanded[position:]:
                    comment_start = None
                if not for_status:
                    yield index, line
                continue
            if for_status:
                for offset in range(comment_start, index):
                    yield offset, lines[offset]
            comment_start = None

        heading_text = heading_text and continued == len(containers)
        del containers[continued:]
        del quote_indices[quotes:]
        position, empty_item = open_containers(expanded, position, containers, quote_indices, heading_text)
        content = expanded[position:]
        comment = COMMENT_BLOCK.match(content)
        if comment:
            if "-->" not in content[comment.end():]:
                comment_start = index
            heading_text = False
            if not for_status:
                yield index, line
            continue
        match = FENCE.match(content)
        if match:
            marker, suffix = match.groups()
            if marker.startswith("~") or "`" not in suffix:
                fence = marker
                fence_start = index
                heading_text = False
                continue
        heading_text = (bool(content.strip(" ")) and not content.startswith("    ")
                        and not HEADING_LINE.match(content) and not THEMATIC_BREAK.fullmatch(content))
        yield index, line
    if for_status:
        open_start = fence_start + 1 if fence else comment_start
        if open_start is not None:
            for index in range(open_start, len(lines)):
                yield index, lines[index]


def has_footer(reply, footer):
    lines = reply.rstrip().splitlines()
    if not lines or lines[-1] != footer or (len(lines) > 1 and lines[-2].strip()):
        return False
    outside = list(unfenced_lines(lines))
    if not outside or outside[-1][0] != len(lines) - 1:
        return False
    prefix = "\n".join(line for _, line in outside[:-1])
    # Backtick spans and autolinks display literal text rather than HTML.
    prefix = re.sub(r"(?<![\\`])(`+)(?!`)(.*?)(?<!`)\1(?!`)", "", prefix, flags=re.S)
    prefix = re.sub(r"<(?:https?://|mailto:)[^<>\s]+>", "", prefix)
    html = FooterHTML()
    html.feed(prefix)
    incomplete = re.match(r"<(?:!--|/?[A-Za-z]|![A-Za-z]|\?)", html.rawdata.lstrip())
    return not html.open_tags and not incomplete


def markdown_lines(reply):
    # An unfinished literal block must not conceal a misplaced footer or verdict.
    for _, line in unfenced_lines(reply.splitlines(), for_status=True):
        position = INDENT.match(line).end()
        marker = MARKDOWN_MARKER.match(line, position)
        # Each marker and its following indentation are consumed once.
        while marker is not None:
            position = INDENT.match(line, marker.end()).end()
            marker = MARKDOWN_MARKER.match(line, position)
        yield line[position:]


def includes_status_footer(reply):
    return any(STATUS_FOOTER.match(line) for line in markdown_lines(reply))


def verdict_matches(reply, verdict):
    for line in markdown_lines(reply):
        match = VERDICT_LINE.match(line)
        if match is None:
            continue
        value = re.sub(rf"^{EMPHASIS}[ \t]+", "", match["value"].strip())
        if re.sub(rf"^{EMPHASIS}|{EMPHASIS}$", "", value).strip() != verdict:
            return False
    return True


def check_turn(checkout, state, event):
    session, turn = event.get("session_id"), event.get("turn_id")
    if not session or not turn:
        return {}
    record_path = turn_file(state, session)
    record = read_json(record_path)
    if event["hook_event_name"] == "UserPromptSubmit":
        if record.get("turn") != turn:
            write_json(record_path, {"turn": turn, "baseline": candidate(checkout)})
        return {}
    if event["hook_event_name"] != "Stop" or record.get("turn") != turn:
        return {}

    task = record.get("task")
    current = candidate(Path(record["checkout"]) if task else checkout)
    if not task and current == record["baseline"]:
        return {}
    reason = (
        "This turn contains FlightCheck implementation work. Run the maintainer card command "
        "for the current task. Initialize complete --details (nine stages, check_plan/current "
        "observations, known or unavailable issue/PR links); HTTP availability alone is not flight readiness."
    )
    if task:
        directory = task_dir(state, task)
        port = read_json(directory / "endpoint.json").get("port")
        status = current_card(task, port, current) if port else None
        route = read_json(directory / "reply-route.json")
        from reply import configured_route, execution_mode, route_context, route_caller_matches, usable_route
        selected = Path(record["checkout"])
        context = route_context(selected, session)
        if (status and status.get("completeness", {}).get("ready")
                and route.get("execution") == execution_mode("auto")
                and route_caller_matches(route, context, selected, directory)):
            message = event.get("last_assistant_message") or ""
            if not verdict_matches(message, status["verdict"]):
                reason = "The reply verdict must match the current candidate's recorded verdict."
            elif not includes_status_footer(message):
                return {}
            elif usable_route(route, current, configured_route(route, context, selected, directory)):
                footer = chat_status({"task": task}, prepared_card_url(directory, task, port), "start")
                if has_footer(message, footer):
                    return {}
                reason = "An included status footer must match the prepared card route."
    if event.get("stop_hook_active"):
        return {"systemMessage": "FlightCheck could not verify the implementation reply after a retry."}
    return {"decision": "block", "reason": reason}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    card = commands.add_parser("card")
    card.add_argument("--task", type=task_id, required=True)
    card.add_argument("--title")
    card.add_argument("--summary")
    card.add_argument("--details", type=Path)
    card.add_argument("--verdict", choices=VERDICTS)
    card.add_argument("--verdict-candidate")
    card.add_argument("--session", default=os.environ.get("CODEX_THREAD_ID"))
    card.add_argument("--execution", choices=("auto", "local", "remote"), default="auto")
    card.add_argument("--user-url", help="Explicit client-observed loopback browser route")
    card.add_argument("--browser-observation", type=Path, help="Private fresh native browser observations")
    card.add_argument("--reconcile-route", action="store_true", help="Reconcile a browser route or authorized same-flight route caller")
    commands.add_parser("hook")
    probe = commands.add_parser("probe", help="Bounded read-only checkout-host publication probe")
    probe.add_argument("--task", type=task_id, required=True)
    probe.add_argument("--port", type=int, required=True)
    probe.add_argument("--candidate", required=True)
    probe.add_argument("--publication-port", type=int)
    args = parser.parse_args()
    try:
        if args.command == "probe":
            print(json.dumps(fetch_card(args.task, args.port, args.candidate, args.publication_port)))
        elif args.command == "hook":
            event = json.load(sys.stdin)
            checkout = git_path(event["cwd"], "--show-toplevel")
            print(json.dumps(check_turn(checkout, state_dir(checkout), event)))
        else:
            if bool(args.verdict) != bool(args.verdict_candidate):
                raise ValueError("Pass --verdict and --verdict-candidate together")
            checkout = git_path(Path.cwd(), "--show-toplevel")
            # Both controller entry points use the same startup and route guard.
            from reply import prepare
            result = prepare(checkout, state_dir(checkout), args)
            print(result["footer"])
            if result["status"] != "published":
                print(result.get("error") or result["guidance"], file=sys.stderr)
                return 1
    except (KeyError, OSError, ValueError, subprocess.SubprocessError) as error:
        if args.command == "hook":
            print(json.dumps({"systemMessage": f"FlightCheck could not verify this turn: {error}"}))
        else:
            parser.error(str(error))


if __name__ == "__main__":
    raise SystemExit(main())
