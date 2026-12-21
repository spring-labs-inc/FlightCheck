"""Recover an existing flight card in its worker or browser-machine context.

This is operational recovery, not the development workflow. It consumes the
existing Registry, active-checkouts index, task monitor and connector profiles.
It never creates a flight, edits acceptance/evidence, or grants Settings access.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

import maintainer

LIMIT = 32
RESUME_REQUEST_LIFETIME = 120


def private_object(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("Recorded recovery context is unavailable")
    info = path.stat()
    if info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("Recorded recovery context must remain private")
    value = json.loads(path.read_text())
    if not isinstance(value, dict):
        raise ValueError("Invalid recorded recovery context")
    return value


def scripts(checkout):
    root = Path(checkout)
    for folder in (root / ".flightcheck/scripts", root / "workflow/scripts"):
        if (folder / "flight_associations.py").is_file():
            if str(folder) not in sys.path:
                sys.path.append(str(folder))
            return folder
    return None


def owner(checkout, binding=None, session=None, allow_environment=True):
    """Read confirmed ownership without a provider operation or source mutation."""
    checkout = Path(checkout).resolve()
    if scripts(checkout) is None:
        if binding:
            raise ValueError("Recorded Registry helper is unavailable")
        return None
    from flight_associations import Registry
    from checkout_guard import default_registry
    registry_env, flight_env = ((os.environ.get("FLIGHTCHECK_REGISTRY"), os.environ.get("FLIGHTCHECK_FLIGHT"))
                                if allow_environment else (None, None))
    if bool(registry_env) != bool(flight_env):
        raise ValueError("Incomplete selected Registry binding; reconcile this execution context")
    explicit = {"registry": registry_env, "flight": flight_env} if registry_env else None
    if explicit and binding and explicit != binding:
        raise ValueError("Selected recovery context conflicts with the recorded flight")
    binding = explicit or binding
    registry = Registry(Path(binding["registry"])) if binding else default_registry(checkout)
    records = registry.read()["records"]
    matches = [row for row in records if row["lifecycle"]["state"] in ("active", "review")
               and any(item["path"] == str(checkout) for item in [row["checkout"], *row["children"]])]
    if binding:
        matches = [row for row in matches if row["flight"] == binding["flight"]]
    if len(matches) != 1:
        if binding or matches:
            raise ValueError("No unique active Registry owner for this exact checkout")
        return None
    row = matches[0]
    guard = row.get("checkout_guard", {})
    anchor = guard.get("anchors", {}).get(str(checkout), {})
    common = str(maintainer.git_path(checkout, "--path-format=absolute", "--git-common-dir"))
    git_dir = str(maintainer.git_path(checkout, "--path-format=absolute", "--git-dir"))
    if (guard.get("version") != 1 or row["repository"]["git_common_dir"] != common
            or anchor.get("git_dir") != git_dir or anchor.get("execution_host") != socket.gethostname()
            or guard.get("configuration_revision") != row["configuration"]["revision"]
            or row["client"] != {key: guard.get("client_observation", {}).get(key) for key in ("name", "sessions")}):
        raise ValueError("Recorded checkout identity changed; reconcile the actual flight")
    if session and session not in row["client"]["sessions"]:
        raise ValueError("This session is not associated with the flight; reconcile the client handoff")
    return {"record": row, "binding": {"registry": str(registry.directory), "flight": row["flight"]}}


def namespace(checkout):
    common = maintainer.git_path(checkout, "--path-format=absolute", "--git-common-dir")
    base = Path(os.environ.get("FLIGHTCHECK_STATE_DIR") or
                Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "flightcheck")
    return base / hashlib.sha256(os.fsencode(common)).hexdigest()[:24]


def resolve_worker(checkout, task=None, session=None):
    import progress
    checkout = Path(checkout).resolve()
    state = namespace(checkout)
    locator_path = progress.discovery_state(checkout) / "active-checkouts" / (progress.binding_key(checkout) + ".json")
    local_locator = state / "active-checkouts" / (progress.binding_key(checkout) + ".json")
    locator = private_object(local_locator) if local_locator.is_file() else private_object(locator_path) if locator_path.is_file() else {}
    if not (state / "active-checkouts" / (progress.binding_key(checkout) + ".json")).is_file() and locator_path.is_file():
        locator = private_object(locator_path)
        if locator.get("checkout") != str(checkout):
            raise ValueError("The recorded card belongs to another checkout")
        state = Path(locator["state"])
    binding = locator.get("checkout_binding")
    selected_task = task or locator.get("task")
    if selected_task:
        from task_status import task_id
        retained = private_object(state / "tasks" / task_id(selected_task) / "monitor.json")
        binding = binding or retained.get("recovery", {}).get("checkout_binding") or retained.get("source_value", {}).get("checkout_binding")
    selected = owner(checkout, binding)
    if not task and selected:
        task = selected["record"].get("card") or selected["record"].get("task")
    if not task:
        locator = private_object(state / "active-checkouts" / (progress.binding_key(checkout) + ".json"))
        if locator.get("checkout") != str(checkout):
            raise ValueError("The recorded card belongs to another checkout")
        task = locator.get("task")
    from task_status import task_id
    task = task_id(task)
    directory = state / "tasks" / task
    monitor = private_object(directory / "monitor.json")
    route = private_object(directory / "reply-route.json")
    if (monitor.get("task") != task or monitor.get("checkout") != str(checkout)
            or monitor.get("directory") != str(directory)
            or route.get("task") != task or route.get("checkout") != str(checkout)):
        raise ValueError("The existing flight/card binding does not match this checkout")
    if selected and task not in (selected["record"].get("card"), selected["record"].get("task")):
        raise ValueError("The requested task belongs to another recorded flight")
    if not selected and session and route.get("context", {}).get("session") not in (None, session):
        raise ValueError("The existing card belongs to another session; reconcile its recorded caller")
    return {"task": task, "checkout": str(checkout), "state": state, "directory": directory,
            "owner": selected, "monitor": monitor, "route": route}


def automatic(checkout, state, args, result):
    """The shared activation/explicit-recovery decision and request publisher."""
    import progress
    directory = Path(state) / "tasks" / args.task
    # Serialize the request update with the progress monitor, which also
    # replaces monitor.json from its observed configuration.
    publication_verified = result.get("publication") == "verified"
    with progress.locked(directory, immediate=not publication_verified) as locked:
        if locked is None:
            # Preserve the original contention response and any previous
            # recovery request. A successful publication will retry normally.
            return result
        monitor = private_object(directory / "monitor.json")
        binding = monitor.get("recovery", {}).get("checkout_binding") or monitor.get("source_value", {}).get("checkout_binding")
        details = getattr(args, "details", None)
        if details:
            # These are the explicit publication inputs already read by prepare;
            # unlike private route/profile records, their existing contract also
            # permits files protected by an owner-only containing directory.
            declared = maintainer.read_json(Path(details)).get("checkout_binding")
            if declared and binding and declared != binding:
                raise ValueError("Current task details conflict with the retained flight binding")
            binding = declared or binding
        selected = owner(checkout, binding,
                         session=getattr(args, "session", None))
        # Browser transport preparation is not a worker resume. Keep its locator
        # support without allowing the connector to generate its own next request.
        adapter = getattr(args, "connection_adapter", False)
        request = monitor.get("recovery")
        if not adapter or not request:
            verified = (result.get("publication") == "verified" and result.get("completeness", {}).get("ready")
                        and isinstance(result.get("context"), dict))
            request = {"task": args.task, "checkout": str(Path(checkout).resolve()),
                       "context": result.get("context"), "candidate": result.get("candidate"),
                       "requested_at": time.time(), "execution": result.get("execution", "remote"),
                       "source": "worker" if verified and not adapter else "other"}
            if selected:
                request["checkout_binding"] = selected["binding"]
            monitor["recovery"] = request
            maintainer.write_json(directory / "monitor.json", monitor)
    indexed = progress.register_locator(checkout, state, directory, args.task,
                                        selected["binding"] if selected else None,
                                        selected["record"]["configuration"]["values"]["python"] if selected else None)
    result["recovery"] = {"routine": "existing-card-v1", "request": "registered",
                          "cross_flight_discovery": "registered" if indexed else "unavailable"}
    result["layers"] = {"publication": result.get("publication", "unavailable"),
                        "native_open": result.get("browser_action", "unobserved"),
                        "inspection": result.get("browser_inspection", "unavailable"),
                        "local_execution": "worker", "ssh_profile": "browser-machine-owned",
                        "connector": "unobserved", "endpoint": result.get("browser_reachability", "unobserved"),
                        "rendering": result.get("browser_rendering", "unobserved")}
    if result.get("status") != "published" and result.get("publication") == "verified":
        result["next_action"] = {"machine": "machine displaying the browser", "context": "local execution",
                                 "codex": "$flightcheck-card", "claude": "/flightcheck-card"}
        if indexed and selected:
            result["next_action"]["selection"] = {"checkout": request["checkout"], "task": request["task"]}
        diagnostic = result.get("native_diagnostic") or (result.get("guidance") if result.get("status") == "incomplete" else None)
        next_step = ("Card published on " + socket.gethostname() + ". Attempt supported native preview opening independently of browser inspection. "
                     "A surviving watcher or an opted-in browser-machine startup job can restore the existing route. "
                     "For on-demand recovery, run $flightcheck-card in Codex or /flightcheck-card in Claude "
                     "in a local session on the machine displaying the browser. An SSH-backed desktop chat still runs on this worker.")
        result["guidance"] = (diagnostic + " " if diagnostic else "") + next_step
    return result


def targets(checkout):
    """Read the existing clone index; never search arbitrary state directories."""
    import progress
    import reply
    checkout = Path(checkout).resolve()
    expected = reply.route_context(checkout, None)
    roots = {namespace(checkout), progress.discovery_state(checkout)}
    locators = {}
    for root in roots:
        index = root / "active-checkouts"
        if not index.exists():
            continue
        maintainer.private_dir(index)
        for path in sorted(index.glob("*.json"))[:LIMIT]:
            row = private_object(path)
            key = row.get("checkout")
            if key:
                locators[key] = row
    found = []
    for row in locators.values():
        try:
            root = Path(row["checkout"]).resolve(strict=True)
            actual = reply.route_context(root, None)
            if any(actual[key] != expected[key] for key in ("host", "repository")):
                continue
            directory = Path(row["directory"])
            state = Path(row.get("state", directory.parent.parent))
            if directory != state / "tasks" / row["task"]:
                continue
            monitor = private_object(directory / "monitor.json")
            request = monitor.get("recovery", {})
            if (request.get("checkout") != str(root) or request.get("task") != row["task"]
                    or monitor.get("checkout") != str(root) or monitor.get("directory") != str(directory)):
                continue
            selected = owner(root, row.get("checkout_binding"), allow_environment=False)
            if selected and row["task"] not in (selected["record"].get("card"), selected["record"].get("task")):
                continue
            data = private_object(directory / "status.json")
            import progress as freshness
            observed = freshness.freshness_observation(data)
            if not observed or observed["state"] == "closed" or not data.get("completeness", {}).get("ready"):
                continue
            candidate = maintainer.candidate(root)
            if data.get("candidate") != candidate or request.get("candidate") != candidate:
                continue
            card_dir = ".flightcheck/status-card" if (root / ".flightcheck/status-card/reply.py").is_file() else "status-card"
            requested_at = request["requested_at"]
            resume_eligible = bool(selected and request.get("checkout_binding") == selected["binding"]
                                   and request.get("source") == "worker" and request.get("execution") == "remote"
                                   and observed["state"] == "active"
                                   and 0 <= time.time() - requested_at <= RESUME_REQUEST_LIFETIME)
            found.append({"task": row["task"], "title": data.get("title", row["task"]),
                          "checkout": str(root), "candidate": candidate, "card_dir": card_dir,
                          "remote_state_dir": str(state.parent), "context": request["context"],
                          "remote_python": selected["record"]["configuration"]["values"]["python"] if selected else row.get("remote_python"),
                          "requested_at": requested_at, "producer_state": observed["state"],
                          "resume_eligible": resume_eligible})
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            continue
    return {"status": "recovery-targets", "context": expected, "targets": found}


def blocked(layer, reason, machine="worker", **extra):
    return dict(status="blocked", failed_layer=layer, error=reason, machine=machine,
                execution_host=socket.gethostname(), footer="FlightCheck: &lt; status /&gt;",
                browser_reachability="unobserved", browser_rendering="unobserved", **extra)


def worker(args):
    import reply
    original_session = args.session
    checkout = maintainer.git_path(Path(args.project), "--show-toplevel")
    config = checkout / ".flightcheck/project.json"
    if config.is_file() and "FLIGHTCHECK_STATE_DIR" not in os.environ:
        values = json.loads(config.read_text())
        os.environ["FLIGHTCHECK_STATE_DIR"] = str(Path(values["evidence_dir"]) / "status-card")
    resolved = resolve_worker(checkout, args.task, args.session)
    args.task = resolved["task"]
    before = reply.observe(checkout, resolved["state"], args)
    result = reply.observe(checkout, resolved["state"], args, recover=True)
    if result["snapshot"].get("candidate") != result["candidate"]:
        return blocked("candidate", "The flight producer must publish its current candidate before card recovery.")
    record = resolved["route"]
    live = reply.published_card(args.task, resolved["monitor"].get("port") or
                                private_object(resolved["directory"] / "endpoint.json")["port"], result["candidate"])
    prepared = reply.observation(record, result["candidate"], live,
                                 configured=reply.configured_route(record, result["context"], checkout, resolved["directory"]))
    prepared["context"] = record.get("context", result["context"])
    if args.browser_observation:
        from task_tab import discover
        native = None
        try:
            observed = reply.browser_observation(args.browser_observation, reply.route_context(checkout, original_session))
            native = discover(args.task, result["candidate"], observed,
                              private_object(resolved["directory"] / "endpoint.json")["port"])
            if native.get("user_url"):
                current = reply.route_record(record, args.task, record["host_url"], record["execution"], native["user_url"],
                                             record["context"], args.reconcile_route)
                current["checkout"] = str(checkout)
                current["route_verification"] = {"source": "native", "candidate": result["candidate"],
                                                  "observed_at": observed["observed_at"]}
                maintainer.write_json(resolved["directory"] / "reply-route.json", current)
                prepared.update(reply.observation(current, result["candidate"], live))
                prepared.update(browser_reachability=native["browser_reachability"],
                                browser_rendering=native["browser_rendering"])
        except (OSError, ValueError, KeyError, TypeError) as error:
            inspected = native.get("inspection", "rejected") if native else "rejected"
            native = {"action": "fallback", "reason": str(error), "inspection": inspected,
                      "failed_layer": "browser-route" if native else "browser-observation"}
            prepared.update(status="unavailable", browser_rendering="unobserved")
        prepared["browser_action"] = native["action"]
        prepared["browser_inspection"] = native.get("inspection", "unavailable")
        if native.get("reason"):
            prepared["native_diagnostic"] = native["reason"]
            prepared["failed_layer"] = native.get("failed_layer", "browser-endpoint")
    # A card-only caller does not become an editing session or replace the
    # recorded controller. Keep its identity and producer lease unchanged.
    args.session = prepared["context"].get("session")
    try:
        prepared = automatic(checkout, resolved["state"], args, prepared)
    finally:
        args.session = original_session
    if prepared["status"] == "published":
        prepared["status"] = "already-connected" if before["publication"] == "verified" else "recovered"
    else:
        prepared["status"] = "blocked"
        prepared.setdefault("failed_layer", "browser-machine-execution")
    return prepared


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--machine", choices=("auto", "worker", "browser"), default="auto")
    parser.add_argument("--project", default=".")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--task")
    parser.add_argument("--profile")
    parser.add_argument("--resume-once", action="store_true",
                        help="Poll a saved browser-machine profile for a verified resume of an existing connection")
    parser.add_argument("--ssh")
    parser.add_argument("--checkout")
    parser.add_argument("--card-dir")
    parser.add_argument("--remote-python")
    parser.add_argument("--remote-state-dir")
    parser.add_argument("--local-port", type=int)
    parser.add_argument("--reconcile-route", action="store_true")
    parser.add_argument("--browser-observation", type=Path)
    parser.add_argument("--session", default=os.environ.get("CODEX_THREAD_ID") or os.environ.get("CLAUDE_SESSION_ID"))
    args = parser.parse_args(argv)
    machine = args.machine
    if machine == "auto":
        project = Path(args.project)
        machine = "worker" if ((project / ".flightcheck/project.json").is_file()
                               or os.environ.get("FLIGHTCHECK_FLIGHT") or os.environ.get("FLIGHTCHECK_REGISTRY")) else "browser"
        if machine == "browser":
            try:
                import progress
                checkout = maintainer.git_path(project, "--show-toplevel")
                key = progress.binding_key(checkout) + ".json"
                if ((namespace(checkout) / "active-checkouts" / key).exists()
                        or (progress.discovery_state(checkout) / "active-checkouts" / key).exists()):
                    # An invalid known binding remains a worker-side blocker;
                    # it must not fall through to an unrelated connection.
                    machine = "worker"
            except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                pass
    try:
        if args.resume_once:
            if (args.machine != "browser" or not args.profile
                    or any((args.ssh, args.checkout, args.task, args.card_dir, args.remote_python,
                            args.remote_state_dir, args.local_port, args.reconcile_route, args.browser_observation))):
                raise ValueError("Use --resume-once with --machine browser and one saved --profile, without route overrides")
            import connect
            result = connect.resume_once(args)
        elif machine == "browser":
            import connect
            result = connect.recover_browser(args)
        else:
            result = worker(args)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        result = blocked(getattr(error, "layer", "recorded-context" if machine == "worker" else "browser-connection"), str(error), machine)
        if getattr(error, "next_action", None):
            result["next_action"] = error.next_action
        if getattr(error, "inspection", None):
            result["browser_inspection"] = error.inspection
    result.setdefault("browser_reachability", "unobserved")
    result.setdefault("browser_rendering", "unobserved")
    result.setdefault("machine", machine)
    result.setdefault("execution_host", socket.gethostname())
    result.setdefault("layers", {"publication": result.get("publication", "unobserved"),
                                  "native_open": result.get("opening", result.get("browser_action", "unobserved")),
                                  "inspection": result.get("browser_inspection", "unavailable"),
                                  "local_execution": machine,
                                  "endpoint": result["browser_reachability"], "rendering": result["browser_rendering"]})
    if result.get("status") == "blocked":
        result.setdefault("next_action", {"machine": socket.gethostname(), "context": machine + " execution",
                                          "codex": "$flightcheck-card", "claude": "/flightcheck-card"})
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        if result.get("error") or result.get("guidance"):
            print(result.get("error") or result["guidance"])
        print(result["footer"])
    return 0 if result["status"] in ("recovered", "already-connected", "resumed", "idle") else 1


if __name__ == "__main__":
    raise SystemExit(main())
