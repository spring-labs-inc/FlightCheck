"""Ordinary client through automatic viewing using locally separated disposable roles."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from http.client import HTTPConnection
import io
import json
import os
import shlex
import socket
import statistics
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

from flightcheck_cli import next_card, next_card_server, next_controller, next_recovery, next_viewing as viewing
from test_next_client import Scenario, judgment
from test_next_recovery import SimulatedForward


def until(predicate, seconds=8):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = predicate()
        if value:
            return value
        time.sleep(.05)
    raise AssertionError("Timed out waiting for disposable viewing observation")


def unavailable(port):
    with socket.socket() as connection:
        connection.settimeout(.2)
        return connection.connect_ex(("127.0.0.1", port)) != 0


def stop_worker(views):
    views.configure(False)
    until(lambda: not viewing.held(views.owner_lock))
    if views.port():
        until(lambda: unavailable(views.port()))


class ViewingTests(unittest.TestCase):
    def test_shared_worker_reads_signed_neighbors_under_a_different_path(self):
        first = Scenario(self, risk=False)
        second = Scenario(self, risk=False)
        # The ordinary projects share only the private Registry and listener.
        second.registry = first.registry
        second.controller = next_controller.Controller(second.root, first.registry, engineer=second.controller.engineer)
        views = viewing.WorkerViews(first.registry)
        views.configure(True)
        self.addCleanup(stop_worker, views)
        identities = []
        for project in (first, second):
            project.start()
            pending = project.progress("implemented")
            project.reply(pending, "CODE", judgment())
            result = project.engineer("resume")
            self.assertEqual(result["state"]["result"], "APPROVE")
            identities.append(result["state"]["flight_id"])
        store = next_card.CardStore(first.registry)
        paths = [first.controller.path, second.controller.path, *(store.path(i) for i in identities)]
        originals = {path: path.read_bytes() for path in paths}
        connector_path = os.environ["PATH"] + os.pathsep + os.environ["PATH"].split(os.pathsep)[-1]
        with patch.dict(os.environ, {"PATH": connector_path}):
            port = views.ensure()

        def read(identity):
            connection = HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                connection.request("GET", f"/card/{identity}/status.json")
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                data = json.loads(response.read())
                self.assertEqual(data["flight_id"], identity)
                return data
            finally:
                connection.close()

        for identity in identities:
            observed = read(identity)
            self.assertEqual(observed["current"]["result"], "APPROVE")
            self.assertEqual(observed["source_observation"], "full")
            self.assertEqual(read(identity)["source_observation"], "metadata")
        (second.root / "product.txt").write_text("candidate change\n")
        stale = read(identities[1])
        self.assertEqual(stale["state"], "updating")
        self.assertIsNone(stale["current"])
        self.assertEqual(stale["last_coherent"]["result"], "APPROVE")
        self.assertGreater(stale["producer_expires_at"], stale["server_time"])
        self.assertEqual(read(identities[0])["current"]["result"], "APPROVE")
        self.assertEqual(originals, {path: path.read_bytes() for path in paths})

    def test_engineering_intent_and_resume_without_listener(self):
        scenario = Scenario(self, policy="essential", risk=False, cli=True)
        views = viewing.WorkerViews(scenario.registry)
        views.configure(True)
        started = scenario.start()
        identity = started["state"]["flight_id"]
        self.assertEqual(started["viewing"], {"intent_registered": True})
        self.assertEqual(views.active(), [{"flight_id": identity, "browser_port": None}])
        self.assertFalse(views.listener.exists())
        self.assertFalse(views.owner_lock.exists())
        self.assertEqual(scenario.start()["viewing"], started["viewing"])
        scenario.progress("implemented")
        store = next_card.CardStore(scenario.registry)
        expired = store.load(identity)
        expired["snapshot"]["published_at"] -= 60
        expired["snapshot"]["activity_at"] -= 60
        expired["expires_at"] -= 60
        next_controller.atomic_write(store.path(identity), expired)
        resumed = scenario.engineer("resume")
        self.assertTrue(resumed["ok"])
        self.assertEqual(resumed["viewing"], {"intent_registered": True})
        current = store.view(identity)
        self.assertEqual(current["state"], "current")
        self.assertEqual(current["activity_at"], expired["snapshot"]["activity_at"])
        self.assertFalse(views.listener.exists())
        self.assertFalse(views.owner_lock.exists())
        views.revoke(identity)
        self.assertNotIn("viewing", scenario.engineer("resume"))
        self.assertEqual(views.active(), [])

    def test_automatic_cli_dispatch_with_disposable_ssh_and_native_opener(self):
        scenario = Scenario(self, policy="essential", risk=False, cli=True)
        views = viewing.WorkerViews(scenario.registry)
        views.configure(True)
        self.addCleanup(stop_worker, views)
        runtime = scenario.area / "browser"
        runtime.mkdir(mode=0o700)
        tools = scenario.area / "fixture-tools"
        tools.mkdir(mode=0o700)
        ssh = tools / "ssh"
        # These shims never contact another machine or a real browser. The actual
        # production subprocess entry points and command boundaries still execute.
        ssh.write_text(f"#!{sys.executable}\n" + '''import http.client,json,os,shlex,signal,subprocess,sys
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
args=sys.argv[1:]
if "-G" in args:
    print("host fixture\\nhostname fixture")
elif "-N" in args:
    local,browser,remote,worker=args[args.index("-L")+1].split(":")
    assert local==remote=="127.0.0.1"
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def do_GET(self):
            conn=http.client.HTTPConnection("127.0.0.1",int(worker),timeout=1)
            try:
                conn.request("GET",self.path,headers={"Host":self.headers["Host"]})
                res=conn.getresponse(); body=res.read()
                self.send_response(res.status)
                self.send_header("Content-Type",res.getheader("Content-Type","text/plain"))
                self.end_headers(); self.wfile.write(body)
            finally: conn.close()
    server=ThreadingHTTPServer(("127.0.0.1",int(browser)),Handler)
    server.timeout=.1
    stop=[False]
    signal.signal(signal.SIGTERM,lambda *_:stop.__setitem__(0,True))
    try:
        while not stop[0]: server.handle_request()
    finally: server.server_close()
else:
    command=shlex.split(args[-1])
    assert command[:4]==[sys.executable,"-B","-m","flightcheck_cli.next_viewing"]
    assert command[4] in ("worker-discover","worker-bind")
    assert command[5:7]==["--registry",os.environ["FIXTURE_REGISTRY"]]
    sys.exit(subprocess.call(command))
''')
        opener = tools / "open-fixture"
        opener.write_text(f"#!{sys.executable}\n" + '''import os,sys
from pathlib import Path
with Path(os.environ["FIXTURE_OPEN_LOG"]).open("a") as stream: stream.write(sys.argv[1]+"\\n")
''')
        for path in (ssh, opener):
            path.chmod(0o700)
        open_log = runtime / "opens.log"
        env = {**scenario.env, "PATH": str(tools) + os.pathsep + os.environ["PATH"],
               "BROWSER": shlex.quote(str(opener)) + " %s", "FIXTURE_REGISTRY": str(scenario.registry),
               "FIXTURE_OPEN_LOG": str(open_log)}
        cfg = runtime / "profile.json"
        command = [sys.executable, "-B", "-m", viewing.MODULE]
        def cli(*args):
            result = subprocess.run(command + list(args), env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return json.loads(result.stdout)
        cli("browser-configure", "--config", str(cfg), "--runtime-dir", str(runtime), "--profile", "fixture",
            "--registry", str(scenario.registry), "--python", sys.executable)
        self.assertFalse(views.listener.exists())
        started = scenario.start()
        identity = started["state"]["flight_id"]
        self.assertEqual(started["viewing"], {"intent_registered": True})
        self.assertFalse(views.listener.exists())
        lock = runtime / (identity + ".recovery.lock")
        self.addCleanup(lambda: (cli("browser-disable", "--config", str(cfg)), until(lambda: not viewing.held(lock))))
        result = cli("browser-reconcile", "--config", str(cfg))
        self.assertEqual(result["started"], [identity], result)
        until(lambda: open_log.exists() and open_log.read_text())
        route = next_recovery.ViewingRoute(**viewing.private_json(runtime / (identity + ".view.json"))["route"])
        self.assertEqual(open_log.read_text().splitlines(), [route.url])
        self.assertEqual(next_card_server.probe(route.browser_port, identity, route.route_id)["flight_id"], identity)
        self.assertEqual(cli("browser-reconcile", "--config", str(cfg))["started"], [])
        cli("browser-disable", "--config", str(cfg))
        until(lambda: not viewing.held(lock))
        self.assertTrue(unavailable(route.browser_port))
        self.assertEqual(open_log.read_text().splitlines(), [route.url])
        stop_worker(views)
        views.configure(True)
        # Exercise the actual idle condition with a shortened fixture-only lease.
        with patch.object(viewing, "IDLE_SECONDS", .05), redirect_stdout(io.StringIO()):
            views.serve(threading.Event())
        self.assertFalse(viewing.held(views.owner_lock))
        self.assertTrue(unavailable(route.worker_port))

    def test_ordinary_activation_discovery_duplicate_rollover_revocation_and_recovery(self):
        first = Scenario(self, policy="essential", risk=False, cli=True)
        second = Scenario(self, policy="essential", risk=False, cli=True)
        # Both actual adapters use the same Registry but distinct signed checkouts.
        second.registry = first.registry
        second.controller = next_controller.Controller(second.root, first.registry)
        second.client_command[second.client_command.index("--state-dir") + 1] = str(first.registry)
        views = viewing.WorkerViews(first.registry)
        views.configure(True)
        self.addCleanup(stop_worker, views)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda scenario: scenario.start(), (first, second)))
        identities = [result["state"]["flight_id"] for result in results]
        self.assertEqual(len(set(identities)), 2)
        self.assertTrue(all(result.get("viewing") == {"intent_registered": True} for result in results), results)
        self.assertFalse(views.listener.exists())
        self.assertFalse(views.owner_lock.exists())
        # An allowed start retry must not mint another intent or initiate transport.
        repeated = first.start()
        self.assertEqual(repeated["state"]["flight_id"], identities[0])
        self.assertEqual(repeated["viewing"], {"intent_registered": True})
        self.assertEqual(len(views.active()), 2)
        runtime = first.area / "browser-runtime"
        runtime.mkdir(mode=0o700)
        config_path = runtime / "selected-profile.json"
        store = next_card.CardStore(first.registry)
        next_controller.atomic_write(config_path, {"enabled": True, "profile": "synthetic-worker",
            "profile_digest": "a" * 64, "route_id": next_card_server.registry_route(store),
            "registry": str(first.registry), "python": "/usr/bin/python3", "source": None, "runtime_dir": str(runtime)})
        config = viewing.BrowserConfig(config_path)
        calls, opens, owners, failures = [], [], [], []
        lost_reply = [True]
        def remote(command, *args):
            calls.append(command)
            if command == "worker-discover":
                return views.discover(args[1])
            options = dict(zip(args[::2], args[1::2]))
            endpoint = views.bind(options["--flight"], int(options["--browser-port"]), options["--route-id"])
            if options["--flight"] == identities[0] and lost_reply[0]:
                lost_reply[0] = False
                raise OSError("Synthetic lost binding reply")
            return endpoint
        def launch(config, runtime, route):
            stop = threading.Event()
            def owned():
                try:
                    viewing.run_owner(config, runtime, route, stop, SimulatedForward(route), lambda url: opens.append(url) or True)
                except Exception as error:
                    failures.append(error)
            thread = threading.Thread(target=owned)
            thread.start()
            owners.append((stop, thread, route))
            until(lambda: viewing.held(runtime / (route.flight_id + ".recovery.lock")))
        def stop_owners():
            for stop, thread, _ in owners:
                stop.set()
                thread.join(10)
                self.assertFalse(thread.is_alive())
            for port in {route.browser_port for _, _, route in owners}:
                self.assertTrue(unavailable(port))
        self.addCleanup(stop_owners)
        # Discovery is deliberately delayed until after ordinary engineering progress.
        first.progress("implemented")
        before = {i: store.path(i).read_bytes() for i in identities}
        started = time.monotonic()
        result = viewing.reconcile(config, runtime, remote=remote, launch=launch)
        worker_port = views.port()
        self.assertTrue(worker_port and viewing.held(views.owner_lock))
        self.assertEqual(result["started"], [identities[1]])
        self.assertEqual([error["flight_id"] for error in result["errors"]], [identities[0]])
        result = viewing.reconcile(config, runtime, remote=remote, launch=launch)
        self.assertEqual(result["started"], [identities[0]])
        self.assertFalse(result["errors"])
        until(lambda: len(opens) == 2)
        print(f"Disposable first discovery to two opener dispatches: {time.monotonic()-started:.3f}s")
        self.assertEqual(len(set(opens)), 2)
        self.assertEqual(calls.count("worker-discover"), 2)
        self.assertEqual(calls.count("worker-bind"), 2)
        self.assertEqual(before, {i: store.path(i).read_bytes() for i in identities})
        before_cache = viewing.authorization_path(runtime, config.value["route_id"]).stat().st_mtime_ns
        durations = []
        for _ in range(5):
            started = time.monotonic()
            result = viewing.reconcile(config, runtime, remote=remote, launch=launch)
            durations.append(time.monotonic()-started)
            self.assertEqual(result["started"], [])
        print(f"Healthy two-flight reconciliation median (local metadata; simulated SSH): {statistics.median(durations)*1000:.2f}ms")
        self.assertEqual(calls.count("worker-discover"), 7)
        self.assertEqual(calls.count("worker-bind"), 2)
        self.assertEqual(before_cache, viewing.authorization_path(runtime, config.value["route_id"]).stat().st_mtime_ns)
        routes = {route.flight_id: route for _, _, route in owners}
        adopter, neighbor = (routes[i] for i in identities)
        self.assertEqual(adopter.worker_port, neighbor.worker_port)
        self.assertNotEqual(adopter.browser_port, neighbor.browser_port)
        # An occupied/changed binding or neighboring Host cannot claim the same route.
        with self.assertRaises(next_controller.Blocked):
            views.bind(adopter.flight_id, neighbor.browser_port, config.value["route_id"])
        with self.assertRaises(next_controller.Blocked):
            next_card_server.probe(neighbor.browser_port, adopter.flight_id, adopter.route_id)
        (first.root / "rollover.txt").write_text("changed candidate")
        self.assertEqual(next_card_server.probe(adopter.browser_port, adopter.flight_id, adopter.route_id)["card_state"], "updating")
        self.assertEqual(store.path(neighbor.flight_id).read_bytes(), before[neighbor.flight_id])
        # A revoked route is withdrawn without changing either saved publication.
        changed = store.path(adopter.flight_id).read_bytes()
        views.revoke(adopter.flight_id)
        viewing.reconcile(config, runtime, remote=remote, launch=launch)
        until(lambda: not viewing.held(runtime / (adopter.flight_id + ".recovery.lock")))
        self.assertEqual(store.path(adopter.flight_id).read_bytes(), changed)
        self.assertTrue(viewing.held(runtime / (neighbor.flight_id + ".recovery.lock")))
        self.assertEqual(next_card_server.probe(neighbor.browser_port, neighbor.flight_id, neighbor.route_id)["flight_id"], neighbor.flight_id)
        self.assertFalse(failures)
        # Release the viewer and worker normally; rediscovery restores the same port
        # and historical opening journal (not another opener dispatch).
        stop_owners()
        views.configure(False)
        until(lambda: not viewing.held(views.owner_lock))
        views.configure(True)
        owned_children = []
        def observe_child(child):
            owned_children.append(child)
            original_reap(child)
        original_reap = viewing.reap
        with patch.object(viewing, "reap", side_effect=observe_child):
            self.assertEqual(views.ensure(), worker_port)
        self.assertEqual(len(owned_children), 1)
        child = owned_children[0]
        def native_cost():
            return subprocess.check_output(["ps", "-p", str(child.pid), "-o", "rss=", "-o", "time="], text=True).strip()
        initial_cost = native_cost()
        time.sleep(2)
        print(f"Idle two-second worker sample RSS KiB / cumulative CPU: {initial_cost} -> {native_cost()}")
        # Expire only a disposable saved record. Discovery must restore the
        # original viewer even though the producer lease is no longer current.
        expired = store.load(neighbor.flight_id)
        expired["snapshot"]["published_at"] -= 60
        expired["snapshot"]["activity_at"] -= 60
        expired["expires_at"] -= 60
        next_controller.atomic_write(store.path(neighbor.flight_id), expired)
        expired_bytes = store.path(neighbor.flight_id).read_bytes()
        result = viewing.reconcile(config, runtime, remote=remote, launch=launch)
        self.assertEqual(result["started"], [neighbor.flight_id])
        self.assertEqual(views.port(), worker_port)
        def paused_endpoint():
            try:
                return next_card_server.probe(neighbor.browser_port, neighbor.flight_id, neighbor.route_id)["card_state"] == "paused"
            except (OSError, next_controller.Blocked):
                return False
        until(paused_endpoint)
        self.assertEqual(len(opens), 2)
        self.assertEqual(store.path(neighbor.flight_id).read_bytes(), expired_bytes)
        self.assertTrue(second.engineer("resume")["ok"])
        self.assertEqual(next_card_server.probe(neighbor.browser_port, neighbor.flight_id, neighbor.route_id)["card_state"], "current")
        self.assertEqual(store.load(neighbor.flight_id)["snapshot"]["activity_at"], expired["snapshot"]["activity_at"])
        old_session = second.session
        self.assertTrue(second.replacement(old_session, "replacement", "claude")["ok"])
        second.select_replacement("claude", "replacement")
        replaced = second.engineer("resume")
        self.assertEqual(replaced["state"]["flight_id"], neighbor.flight_id)
        self.assertEqual(replaced["viewing"], {"intent_registered": True})
        self.assertEqual(viewing.reconcile(config, runtime, remote=remote, launch=launch)["started"], [])
        self.assertEqual(len(opens), 2)
        self.assertEqual(views.active(), [{"flight_id": neighbor.flight_id, "browser_port": neighbor.browser_port}])
        next_controller.atomic_write(config_path, {**config.value, "enabled": False})
        self.assertFalse(viewing.reconcile(viewing.BrowserConfig(config_path), runtime, remote=remote, launch=launch)["enabled"])
        until(lambda: not viewing.held(runtime / (neighbor.flight_id + ".recovery.lock")))
        self.assertTrue(views.enabled())
        self.assertEqual(len(opens), 2)

    def test_disabled_incompatible_and_occupied_foreign_routes(self):
        scenario = Scenario(self, policy="essential", risk=False, cli=True)
        result = scenario.start()
        identity = result["state"]["flight_id"]
        views = viewing.WorkerViews(scenario.registry)
        self.assertFalse(views.root.exists())
        self.assertFalse(views.discover()["enabled"])
        views.configure(True)
        # Explicit resume does not retroactively register pre-opt-in cards.
        scenario.engineer("resume")
        self.assertEqual(views.active(), [])
        self.addCleanup(lambda: views.configure(False))
        runtime = scenario.area / "browser-runtime"
        runtime.mkdir(mode=0o700)
        cfg = runtime / "profile.json"
        route_id = next_card_server.registry_route(next_card.CardStore(scenario.registry))
        next_controller.atomic_write(cfg, {"enabled": True, "profile": "fixture", "profile_digest": "b"*64,
            "registry": str(scenario.registry), "python": "/usr/bin/python3", "source": None, "route_id": route_id, "runtime_dir": str(runtime)})
        config = viewing.BrowserConfig(cfg)
        with self.assertRaises(next_controller.Blocked):
            viewing.reconcile(config, runtime, remote=lambda *_: {"protocol": "old", "route_id": route_id, "enabled":True},
                              launch=lambda *_: self.fail("Incompatible helper must not launch"))
        self.assertFalse(viewing.authorization_path(runtime, route_id).exists())
        with socket.socket() as occupied:
            occupied.bind(("127.0.0.1", 0)); occupied.listen()
            browser_port = occupied.getsockname()[1]
            route = config.route(identity, 12345, browser_port)
            next_controller.atomic_write(runtime / (identity + ".view.json"), {"route": viewing.asdict(route),
                "opening": "requested", "opening_result": "unknown"})
            result = viewing.reconcile(config, runtime, remote=lambda *_: {"protocol": viewing.VIEW_PROTOCOL,
                "route_id": route_id, "enabled": True, "worker_port": 12346,
                "intents": [{"flight_id": identity, "browser_port": browser_port}]},
                launch=lambda *_: self.fail("Changed worker port must not launch"))
            self.assertTrue(result["errors"])
            self.assertEqual(viewing.private_json(viewing.authorization_path(runtime, route_id))["flights"], [])
            self.assertEqual(occupied.getsockname()[1], browser_port)
            # The real forwarding orchestration refuses a live port before SSH execution.
            with patch.object(next_recovery, "profile_fingerprint", return_value="b"*64), \
                    patch.object(next_recovery.subprocess, "Popen") as launch:
                with self.assertRaisesRegex(next_controller.Blocked, "occupied"):
                    next_recovery.OpenSSHForward(route).start()
                launch.assert_not_called()
            # A lost journal for a previously bound route has uncertain opening history.
            (runtime / (identity + ".view.json")).unlink()
            result = viewing.reconcile(config, runtime, remote=lambda *_: {"protocol": viewing.VIEW_PROTOCOL,
                "route_id": route_id, "enabled": True, "worker_port": 12345,
                "intents": [{"flight_id": identity, "browser_port": browser_port}]},
                launch=lambda *_: self.fail("Lost opening journal must not authorize another request"))
            self.assertTrue(result["errors"])

    def test_configuration_and_fixed_read_only_remote_discovery(self):
        scenario = Scenario(self, policy="essential", risk=False)
        runtime = scenario.area / "browser-runtime"
        runtime.mkdir(mode=0o700)
        config_file = runtime / "profile.json"
        route_id = next_card_server.registry_route(next_card.CardStore(scenario.registry))
        observed = {"protocol": viewing.VIEW_PROTOCOL, "enabled": True, "route_id": route_id,
                    "worker_port": None, "intents": []}
        with patch.object(viewing, "profile_fingerprint", return_value="b"*64), \
                patch.object(viewing.subprocess, "run") as ssh:
            import json
            ssh.return_value.returncode = 0
            ssh.return_value.stdout = json.dumps(observed)
            config = viewing.configure_browser(config_file, runtime, "fixture", "/private/worker Registry", "/usr/bin/python3")
            self.assertEqual(config.value["route_id"], route_id)
            result = viewing.reconcile(config, runtime, launch=lambda *_: self.fail("No flight may launch"))
            self.assertEqual(result["started"], [])
            self.assertEqual(ssh.call_count, 2)
            command = ssh.call_args.args[0]
            self.assertIn("StrictHostKeyChecking=yes", command)
            self.assertIn("ClearAllForwardings=yes", command)
            self.assertIn("--route-id " + route_id, command[-1])
            self.assertIn("'/private/worker Registry'", command[-1])
            with self.assertRaises(next_controller.Blocked):
                viewing.reconcile(config, scenario.area, launch=lambda *_: self.fail("Wrong runtime"))
            with self.assertRaises(next_controller.Blocked):
                viewing.configure_browser(config_file, runtime, "fixture", "/private/worker Registry", "/usr/bin/python3")


if __name__ == "__main__":
    unittest.main()
