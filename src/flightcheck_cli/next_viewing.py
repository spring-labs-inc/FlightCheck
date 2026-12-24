"""Opt-in Next SSH viewing discovery and one on-demand Registry listener.

Viewing intent is separate from the producer lease. The browser scheduler is
external; this module never registers an OS job or changes SSH configuration.
"""
import argparse
from collections import Counter
from dataclasses import asdict
from http.client import HTTPException
import json
import os
from pathlib import Path
import select
import shlex
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
import webbrowser

from .next_card import CardStore, flight_id, private_directory
from .next_card_server import CardServer, probe, registry_route, registry_route_for
from .next_controller import Blocked, atomic_write, locked, require
from .next_recovery import OpenSSHForward, RecoveryOwner, ViewingRoute, profile_fingerprint, validate_view_binding, viewing_journal

VIEW_PROTOCOL = "flightcheck-next-viewing-v1"
MODULE = "flightcheck_cli.next_viewing"
IDLE_SECONDS = 120


def private_json(path):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
            "Use a private owner-controlled viewing file")
    return json.loads(path.read_text(encoding="utf-8"))


def private_child(root, name):
    path = root / name
    path.mkdir(mode=0o700, exist_ok=True)
    require(not path.is_symlink(), "Viewing directory must belong to the private Registry")
    return private_directory(path)


def held(path):
    try:
        with locked(path, nonblocking=True):
            return False
    except Blocked:
        return True


def reap(child):
    # The foreground CLI may exit while its explicitly owned service continues.
    # In a long-running caller, reap the child when it ends normally.
    threading.Thread(target=child.wait, daemon=True).start()


def helper_environment():
    # Reuse this helper's module location. A project checkout or the scheduler's
    # working directory must not select different child module bytes.
    return {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])}


class WorkerViews:
    """One durable, minimal intent per flight; one shared listener per Registry."""
    def __init__(self, registry):
        self.registry = private_directory(registry)
        self.root = self.registry / "viewing"
        if self.root.exists():
            require(not self.root.is_symlink(), "Invalid viewing directory")
            private_directory(self.root)
        self.preference = self.root / "enabled.json"
        self.listener = self.root / "listener.json"
        self.owner_lock = self.root / "listener.lock"
        self.change_lock = self.root / "views.lock"

    def enabled(self):
        try:
            value = private_json(self.preference)
        except FileNotFoundError:
            return False
        require(isinstance(value, dict) and set(value) == {"enabled"} and type(value["enabled"]) is bool,
                "Invalid worker viewing preference")
        return value["enabled"]

    def configure(self, enabled):
        private_child(self.registry, "viewing")
        with locked(self.change_lock):
            atomic_write(self.preference, {"enabled": enabled})

    def intent_path(self, identity):
        return self.root / (flight_id(identity) + ".json")

    def intent(self, identity):
        value = private_json(self.intent_path(identity))
        require(isinstance(value, dict) and set(value) == {"revoked", "browser_port"}
                and type(value["revoked"]) is bool and (value["browser_port"] is None or
                type(value["browser_port"]) is int and 0 < value["browser_port"] <= 65535),
                "Invalid viewing intent")
        return value

    def active(self, errors=None):
        if not self.enabled():
            return []
        result = []
        for path in sorted(self.root.glob("*.json")):
            if path == self.preference or path == self.listener:
                continue
            # No checkout scans, workflow queries or producer writes during discovery.
            try:
                intent = self.intent(path.stem)
            except (Blocked, OSError, ValueError, TypeError, KeyError):
                if errors is not None:
                    errors.append({"flight_id": path.stem, "reason": "Invalid viewing intent"})
                continue  # One malformed intent must not select or hide its neighbors.
            if not intent["revoked"]:
                result.append({"flight_id": path.stem, "browser_port": intent["browser_port"]})
        return result

    def register(self, identity):
        """Called only after ordinary authorized activation and a valid publication."""
        if not self.enabled():
            return False
        with locked(self.change_lock):
            if not self.enabled():
                return False
            path = self.intent_path(identity)
            if not path.exists():
                CardStore(self.registry).load(identity)
                atomic_write(path, {"revoked": False, "browser_port": None})
            return not self.intent(identity)["revoked"]

    def revoke(self, identity):
        with locked(self.change_lock):
            value = self.intent(identity)
            atomic_write(self.intent_path(identity), {**value, "revoked": True})

    def admits(self, host, identity):
        try:
            if not self.enabled() or not isinstance(host, str):
                return False
            if identity is None:  # Static assets are shared, never card data.
                return any(row["browser_port"] is not None and host == f"127.0.0.1:{row['browser_port']}"
                           for row in self.active())
            intent = self.intent(identity)
            return not intent["revoked"] and intent["browser_port"] is not None and host == f"127.0.0.1:{intent['browser_port']}"
        except (Blocked, OSError, ValueError, TypeError, KeyError):
            return False

    def port(self):
        try:
            value = private_json(self.listener)
            port = value["port"]
            require(type(port) is int and 0 < port <= 65535, "Invalid saved worker listener port")
            return port
        except FileNotFoundError:
            return 0

    def ensure(self, identity=None):
        """Start the on-demand listener once, or reuse its held Registry ownership."""
        with locked(self.root / "start.lock"):
            require(self.enabled(), "Worker viewing disabled")
            if not held(self.owner_lock):
                require(self.active(), "No authorized viewing intents")
                saved_port = self.port()
                if saved_port:
                    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
                        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                        try:
                            listener.bind(("127.0.0.1", saved_port))
                        except OSError as error:
                            raise Blocked("Saved worker listener port is occupied; reconcile explicitly") from error
                child = subprocess.Popen([sys.executable, "-B", "-m", MODULE, "worker-serve", "--registry", str(self.registry)],
                                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                         cwd=self.registry, env=helper_environment(), start_new_session=True, text=True)
                try:
                    require(select.select([child.stdout], [], [], 5)[0], "Worker listener startup timed out")
                    response = json.loads(child.stdout.readline())
                    require(response.get("port") == self.port() and response.get("protocol") == VIEW_PROTOCOL and
                            held(self.owner_lock), "Worker listener did not establish ownership")
                finally:
                    child.stdout.close()
                    reap(child)
            port = self.port()
            require(port and held(self.owner_lock), "Worker listener unavailable")
            if identity:
                return probe(port, identity, registry_route(CardStore(self.registry)), recovery=True)
            return port

    def bind(self, identity, browser_port, expected_route):
        """Admit an exact browser Host once. A released or revoked route is never reassigned."""
        require(type(browser_port) is int and 0 < browser_port <= 65535, "Invalid browser loopback port")
        store = CardStore(self.registry)
        require(registry_route(store) == expected_route, "Worker Registry route changed")
        store.load(identity)
        worker_port = self.port()
        require(worker_port and browser_port != worker_port, "Discover the worker and select a distinct browser port")
        with locked(self.change_lock):
            require(self.enabled(), "Worker viewing disabled")
            intent = self.intent(identity)
            require(not intent["revoked"], "Viewing intent revoked")
            require(intent["browser_port"] in (None, browser_port), "Existing browser route cannot be reassigned")
            require(not any(row["flight_id"] != identity and row["browser_port"] == browser_port for row in self.active()),
                    "Browser port belongs to a neighboring flight")
            if intent["browser_port"] is None:
                atomic_write(self.intent_path(identity), {**intent, "browser_port": browser_port})
        return self.ensure(identity)

    def discover(self, expected_route=None):
        # Return a coherent snapshot, even after missed discovery or producer expiry.
        route = registry_route_for(self.registry)
        require(expected_route in (None, route), "Worker Registry route changed")
        if not self.root.exists():
            return {"protocol": VIEW_PROTOCOL, "route_id": route,
                    "enabled": False, "worker_port": None, "intents": []}
        errors = []
        with locked(self.change_lock):
            active = self.active(errors)
            enabled = self.enabled()
        port = self.ensure() if active else None
        return {"protocol": VIEW_PROTOCOL, "route_id": route,
                "enabled": enabled, "worker_port": port, "intents": active, "errors": errors}

    def serve(self, stop):
        """Foreground owner inside an on-demand subprocess, bounded by idle or revocation."""
        with locked(self.owner_lock, nonblocking=True):
            require(self.active(), "No authorized viewing intents")
            store = CardStore(self.registry)
            server = CardServer(store, self.port(), viewing=self)
            try:
                atomic_write(self.listener, {"port": server.server_address[1]})
                print(json.dumps({"protocol": VIEW_PROTOCOL, "port": server.server_address[1]}), flush=True)
                server.timeout = 1
                next_inventory = time.monotonic() + 3
                while not stop.is_set() and self.enabled() and time.monotonic() - server.last_request < IDLE_SECONDS:
                    server.handle_request()
                    # Exit after all intents are revoked; no PID-based or port-based termination.
                    if time.monotonic() >= next_inventory:
                        if not self.active():
                            break
                        next_inventory = time.monotonic() + 3
            finally:
                server.server_close()


def activate_view(controller, identity):
    """Register local viewing intent after authorized activation and publication."""
    views = WorkerViews(controller.directory)
    if views.enabled():
        with locked(controller.lock):
            state = controller.load()
            controller.ensure_engineer(state)
            require(state["flight_id"] == identity, "Flight changed before viewing activation")
            if state.get("lifecycle"):
                return None
            if views.register(identity):
                return {"intent_registered": True}
    return None


def resume_view(controller, identity):
    """Recognize an existing local intent without touching the network."""
    views = WorkerViews(controller.directory)
    if views.enabled():
        with locked(controller.lock):
            state = controller.load()
            controller.ensure_engineer(state)
            require(state["flight_id"] == identity, "Flight changed before viewing resume")
            try:
                intent = views.intent(identity)
            except FileNotFoundError:
                return None
        if not intent["revoked"]:
            return {"intent_registered": True}
    return None


class BrowserConfig:
    """One local opt-in profile/Registry binding; no producer or signing credentials."""
    def __init__(self, path):
        self.path = Path(path).absolute()
        private_directory(self.path.parent)
        value = private_json(self.path)
        require(isinstance(value, dict) and set(value) == {"enabled", "profile", "profile_digest", "route_id", "registry", "python", "source", "runtime_dir"}
                and type(value["enabled"]) is bool, "Invalid browser viewing configuration")
        for key in ("registry", "python", "runtime_dir"):
            require(isinstance(value[key], str) and Path(value[key]).is_absolute(), "Use exact configured worker paths")
        require(value["source"] is None or isinstance(value["source"], str) and Path(value["source"]).is_absolute(),
                "Use an exact verified source directory")
        self.value = value
        self.runtime = private_directory(value["runtime_dir"])
        validate_view_binding(value["route_id"], value["profile"], value["profile_digest"])
        require(bool(value["profile_digest"]), "Missing verified SSH profile binding")

    def route(self, identity, worker_port, browser_port):
        return ViewingRoute(identity, self.value["route_id"], self.value["profile"], worker_port, browser_port,
                            profile_digest=self.value["profile_digest"])

    def same_authorization(self, route):
        return self.value["enabled"] and self.route(route.flight_id, route.worker_port, route.browser_port) == route

    def remote(self, command, *args):
        return worker_command(self.value, command, *args)


def worker_command(value, command, *args):
    # Only fixed viewing entry points, with individually quoted configured arguments.
    require(command in ("worker-discover", "worker-bind"), "Unsupported remote viewing operation")
    require(value["enabled"] and profile_fingerprint(value["profile"]) == value["profile_digest"],
            "Viewing profile changed or is unavailable")
    invocation = [value["python"], "-B", "-m", MODULE, command, "--registry", value["registry"], *args]
    if value["source"] is not None:
        invocation = ["env", "PYTHONPATH=" + value["source"], *invocation]
    result = subprocess.run(["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                             "-o", "ConnectTimeout=5", "-o", "ControlMaster=no", "-o", "ControlPath=none",
                             "-o", "ForwardAgent=no", "-o", "ForwardX11=no", "-o", "PermitLocalCommand=no",
                             "-o", "ClearAllForwardings=yes", value["profile"], shlex.join(invocation)],
                            capture_output=True, text=True, timeout=12)
    require(result.returncode == 0, "Worker viewing discovery or binding unavailable")
    return json.loads(result.stdout)


def configure_browser(path, runtime, profile, registry, python, source=None):
    path = Path(path).absolute()
    private_directory(path.parent)
    runtime = private_directory(runtime)
    require(all(Path(value).is_absolute() for value in (registry, python)) and
            (source is None or Path(source).is_absolute()), "Use exact configured worker paths")
    with locked(path.with_suffix(".lock")):
        require(not path.exists(), "Browser viewing configuration already exists; reconcile explicitly")
        value = {"enabled": True, "profile": profile, "profile_digest": profile_fingerprint(profile),
                 "registry": str(registry), "python": str(python), "source": str(source) if source else None,
                 "runtime_dir": str(runtime)}
        observation = worker_command(value, "worker-discover")
        require(observation["protocol"] == VIEW_PROTOCOL and observation["enabled"] is True,
                "Opt in on the exact compatible worker Registry first")
        value["route_id"] = observation["route_id"]
        validate_view_binding(value["route_id"], profile, value["profile_digest"])
        atomic_write(path, value)
    return BrowserConfig(path)


def set_authorization(path, flights):
    value = {"flights": sorted(flights)}
    try:
        if private_json(path) == value:
            return
    except (FileNotFoundError, ValueError):
        pass
    atomic_write(path, value)


def authorization_path(runtime, route_id):
    return runtime / (route_id + ".viewing.json")


def available_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def launch_owner(config, runtime, route):
    child = subprocess.Popen([sys.executable, "-B", "-m", MODULE, "browser-owner", "--config", str(config.path),
                              "--flight", route.flight_id, "--worker-port", str(route.worker_port),
                              "--browser-port", str(route.browser_port)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, cwd=runtime, env=helper_environment(), start_new_session=True)
    # Give the child a bounded chance to acquire the existing owner lock. Even
    # if it is delayed, the shared lock and durable opening journal fence duplicates.
    try:
        deadline = time.monotonic() + 2
        while child.poll() is None and time.monotonic() < deadline:
            if held(runtime / (route.flight_id + ".recovery.lock")):
                return
            time.sleep(.05)
        raise Blocked("Recovery owner startup not yet verified; reconcile the original route")
    finally:
        reap(child)


def reconcile(config, runtime, *, remote=None, launch=launch_owner):
    """One inexpensive scheduler tick; at most one discovery SSH invocation."""
    runtime = private_directory(runtime)
    require(runtime == config.runtime, "Use the configured browser recovery runtime")
    value = config.value
    route_id = value["route_id"]
    with locked(runtime / (route_id + ".discovery.lock"), nonblocking=True):
        config = BrowserConfig(config.path)
        require(config.runtime == runtime and config.value["route_id"] == route_id, "Viewing configuration changed; reconcile again")
        value = config.value
        cache = authorization_path(runtime, route_id)
        if not value["enabled"]:
            set_authorization(cache, [])
            return {"enabled": False, "started": [], "errors": []}
        remote = remote or config.remote
        observed = remote("worker-discover", "--route-id", route_id)
        require(observed["protocol"] == VIEW_PROTOCOL and observed["route_id"] == route_id and
                type(observed["enabled"]) is bool, "Worker viewing capability or Registry identity changed")
        active = {}
        for intent in observed["intents"]:
            identity = flight_id(intent["flight_id"])
            port = intent["browser_port"]
            require(identity not in active and (port is None or type(port) is int and 0 < port <= 65535), "Invalid viewing discovery")
            active[identity] = port
        require(observed["enabled"] or not active, "Disabled worker returned active viewing intents")
        worker_port = observed["worker_port"]
        require(not active or type(worker_port) is int and 0 < worker_port <= 65535, "Worker listener unavailable")
        authorized, pending, errors = [], [], list(observed.get("errors", []))
        bound_ports = Counter(port for port in active.values() if port is not None)
        for identity, port in active.items():
            try:
                require(port is None or bound_ports[port] == 1, "Conflicting browser port in worker discovery")
                running = held(runtime / (identity + ".recovery.lock"))
                journal_path = runtime / (identity + ".view.json")
                if journal_path.exists():
                    route = ViewingRoute(**private_json(journal_path)["route"])
                    require(config.same_authorization(route) and route.worker_port == worker_port and port in (None, route.browser_port),
                            "Existing viewing route changed; reconcile explicitly")
                    record = viewing_journal(journal_path, route)
                    if port is None:
                        require(not running and record["opening"] == "none", "Pending route requires reconciliation")
                else:
                    require(not running and port is None, "Existing viewing journal unavailable; reconcile explicitly")
                    selected = available_port()
                    if selected == worker_port:
                        selected = available_port()
                    require(selected != worker_port, "Browser port must differ from worker listener")
                    route = config.route(identity, worker_port, selected)
                if port is None:
                    # Reserve the existing opening journal before sending the remote binding.
                    # A lost binding reply may be retried on exactly this pending route.
                    with locked(runtime / (identity + ".recovery.lock"), nonblocking=True):
                        viewing_journal(journal_path, route, create=True)
                        endpoint = remote("worker-bind", "--flight", identity, "--browser-port", str(route.browser_port), "--route-id", route_id)
                        require(ViewingRoute.from_worker(endpoint, value["profile"], route.browser_port, value["profile_digest"]) == route,
                                "Worker bound another viewing route")
                authorized.append(identity)
                if not running:
                    pending.append(route)
            except (Blocked, OSError, ValueError, KeyError, TypeError, HTTPException, subprocess.SubprocessError) as error:
                errors.append({"flight_id": identity, "reason": str(error)[:180]})
        set_authorization(cache, authorized)
        started = []
        for route in pending:
            try:
                launch(config, runtime, route)
                started.append(route.flight_id)
            except (Blocked, OSError, ValueError, subprocess.SubprocessError) as error:
                errors.append({"flight_id": route.flight_id, "reason": str(error)[:180]})
        return {"enabled": observed["enabled"], "started": started, "errors": errors}


def run_owner(config, runtime, route, stop, transport=None, opener=webbrowser.open):
    runtime = private_directory(runtime)
    require(runtime == config.runtime, "Use the configured browser recovery runtime")
    def authorized():
        try:
            current = BrowserConfig(config.path)
            return (current.runtime == runtime and current.same_authorization(route) and
                    route.flight_id in private_json(authorization_path(runtime, route.route_id))["flights"])
        except (Blocked, OSError, ValueError, KeyError, TypeError):
            return False
    if not authorized():
        return
    last = None

    def report(observation):
        nonlocal last
        # Keep only the latest health transition, not a new journal or publication.
        health = {key: observation[key] for key in ("flight_id", "route_id", "forward_running", "page_available",
                                                    "opening_result", "warning")}
        health["endpoint_available"] = observation["endpoint"] is not None
        if health != last:
            atomic_write(runtime / (route.flight_id + ".viewing-health.json"),
                         {**health, "observed_at": observation["observed_at"]})
            last = health
    with RecoveryOwner(runtime, route, transport or OpenSSHForward(route)) as owner:
        owner.maintain(stop, opener, report, authorized=authorized)
    if last is not None:
        atomic_write(runtime / (route.flight_id + ".viewing-health.json"),
                     {**last, "forward_running": False, "endpoint_available": False,
                      "page_available": False, "warning": "Viewing owner released", "observed_at": time.time()})


def main(argv=None):
    root = argparse.ArgumentParser(description="Opt-in Next viewing: existing Registry and recovery owner")
    commands = root.add_subparsers(dest="command", required=True)
    for name in ("worker-enable", "worker-disable", "worker-discover", "worker-bind", "worker-revoke", "worker-serve"):
        parser = commands.add_parser(name)
        parser.add_argument("--registry", required=True, type=Path)
        if name in ("worker-bind", "worker-revoke"):
            parser.add_argument("--flight", required=True)
        if name == "worker-bind":
            parser.add_argument("--browser-port", required=True, type=int)
            parser.add_argument("--route-id", required=True)
        elif name == "worker-discover":
            parser.add_argument("--route-id")
    for name in ("browser-reconcile", "browser-owner"):
        parser = commands.add_parser(name)
        parser.add_argument("--config", required=True, type=Path)
        if name == "browser-owner":
            parser.add_argument("--flight", required=True)
            parser.add_argument("--worker-port", required=True, type=int)
            parser.add_argument("--browser-port", required=True, type=int)
    configure = commands.add_parser("browser-configure")
    configure.add_argument("--config", required=True, type=Path)
    configure.add_argument("--runtime-dir", required=True, type=Path)
    configure.add_argument("--profile", required=True)
    configure.add_argument("--registry", required=True)
    configure.add_argument("--python", required=True)
    configure.add_argument("--source")
    for name in ("browser-disable", "browser-enable"):
        parser = commands.add_parser(name)
        parser.add_argument("--config", required=True, type=Path)
    args = root.parse_args(argv)
    stop = threading.Event()
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: stop.set())
    try:
        if args.command.startswith("worker-"):
            views = WorkerViews(args.registry)
            if args.command in ("worker-enable", "worker-disable"):
                views.configure(args.command == "worker-enable")
                result = {"enabled": views.enabled()}
            elif args.command == "worker-revoke":
                views.revoke(args.flight)
                result = {"revoked": True}
            elif args.command == "worker-discover":
                result = views.discover(args.route_id)
            elif args.command == "worker-bind":
                result = views.bind(args.flight, args.browser_port, args.route_id)
            else:
                views.serve(stop)
                return 0
        elif args.command == "browser-configure":
            configure_browser(args.config, args.runtime_dir, args.profile, args.registry, args.python, args.source)
            result = {"enabled": True}
        elif args.command in ("browser-disable", "browser-enable"):
            with locked(args.config.with_suffix(".lock")):
                config = BrowserConfig(args.config)
                enabled = args.command == "browser-enable"
                atomic_write(config.path, {**config.value, "enabled": enabled})
            result = {"enabled": enabled}
        else:
            config = BrowserConfig(args.config)
            if args.command == "browser-owner":
                run_owner(config, config.runtime, config.route(args.flight, args.worker_port, args.browser_port), stop)
                return 0
            result = reconcile(config, config.runtime)
        print(json.dumps(result, sort_keys=True))
        return 0
    except (Blocked, OSError, ValueError, KeyError, TypeError, HTTPException, subprocess.SubprocessError) as error:
        print(json.dumps({"ok": False, "reason": str(error)[:180]}), flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
