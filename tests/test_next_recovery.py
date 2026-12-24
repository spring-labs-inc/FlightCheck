"""Disposable browser/worker roles and synthetic lifecycle host observations."""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import shutil
import os
import time
import socket
import subprocess
import threading
import unittest
from unittest.mock import patch

from flightcheck_cli import next_card, next_card_server, next_controller, next_client
from flightcheck_cli import next_recovery as recovery, next_lifecycle as lifecycle
from test_next_client import Scenario


def unused_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


class SimulatedForward:
    """Two loopback machine roles; preserve the browser Host through forwarding."""
    def __init__(self, route):
        self.route = route
        self.server = self.thread = None
        self.available = True
        self.starts = 0

    def alive(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self):
        if not self.available:
            raise OSError("Synthetic transport interruption")
        route = self.route

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                connection = HTTPConnection("127.0.0.1", route.worker_port, timeout=1)
                try:
                    connection.request("GET", self.path, headers={"Host": self.headers["Host"]})
                    response = connection.getresponse()
                    body = response.read()
                    self.send_response(response.status)
                    self.send_header("Content-Type", response.getheader("Content-Type"))
                    self.end_headers()
                    self.wfile.write(body)
                finally:
                    connection.close()

        self.server = ThreadingHTTPServer(("127.0.0.1", route.browser_port), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
        self.thread.start()
        self.starts += 1

    def close(self):
        if self.server:
            self.server.shutdown()
            self.thread.join(2)
            self.server.server_close()
            self.server = self.thread = None


class RecoveryTests(unittest.TestCase):
    def test_same_route_rollover_replacement_outage_and_neighbor(self):
        scenario = Scenario(self, policy="essential", risk=False)
        initial = scenario.start()
        identity = initial["state"]["flight_id"]
        store = next_card.CardStore(scenario.registry)
        neighbor = Scenario(self, policy="essential", risk=False)
        neighboring = neighbor.start()["state"]["flight_id"]
        neighbor_path = next_card.CardStore(neighbor.registry).path(neighboring)
        neighbor_bytes = neighbor_path.read_bytes()
        runtime = scenario.area / "browser-runtime"
        runtime.mkdir(mode=0o700)
        port = unused_port()
        with next_card_server.LocalCardHost(store, browser_port=port) as worker:
            worker_status = worker.ensure(identity)
            route = recovery.ViewingRoute.from_worker(worker_status, "synthetic-worker", port)
            with self.assertRaisesRegex(next_controller.Blocked, "matching verified"):
                recovery.ViewingRoute.from_worker({**worker_status, "recovery_protocol": None}, "synthetic-worker", port)
            transport = SimulatedForward(route)
            opens = []
            clock = [1.0]
            # A noisy checkout registry cannot redirect an exact card lookup.
            for i in range(40):
                (scenario.registry / (f"stale-{i:02}.json")).write_text("{}")
            owner = recovery.RecoveryOwner(runtime, route, transport, monotonic=lambda: clock[0], healthy_interval=1)
            with owner:
                first = owner.tick(opens.append)
                self.assertTrue(first["endpoint"]["endpoint_available"])
                self.assertTrue(first["opening_requested"])
                self.assertTrue(first["page_available"])
                self.assertIsNone(first["rendered_revision"])
                self.assertIsNone(first["foreground_visible"])
                with self.assertRaisesRegex(next_controller.Blocked, "recovery owner"):
                    with recovery.RecoveryOwner(runtime, route, SimulatedForward(route)):
                        self.fail("Duplicate recovery owner")
                previous = store.path(identity).read_bytes()
                transport.close()
                transport.available = False
                clock[0] += 1
                self.assertIsNone(owner.tick(opens.append)["endpoint"])
                self.assertEqual(store.path(identity).read_bytes(), previous)
                clock[0] += 1
                self.assertIsNone(owner.tick(opens.append)["endpoint"])
                transport.available = True
                self.assertIsNone(owner.tick(opens.append)["endpoint"])
                clock[0] += 2
                recovered = owner.tick(opens.append)
                self.assertEqual(recovered["card_url"], first["card_url"])
                self.assertEqual(len(opens), 1)
                # A broken workflow observation preserves the valid endpoint.
                state_bytes = scenario.controller.path.read_bytes()
                scenario.controller.path.write_text("{invalid")
                clock[0] += 1
                self.assertEqual(owner.tick(opens.append)["endpoint"]["card_state"], "degraded")
                scenario.controller.path.write_bytes(state_bytes)
                finished = scenario.progress("implemented")
                self.assertEqual(finished["state"]["stage"], "PR_MERGE")
                clock[0] += 1
                self.assertEqual(owner.tick()["endpoint"]["candidate"], finished["state"]["candidate"])
                (scenario.root / "rollover.txt").write_text("new candidate work")
                clock[0] += 1
                self.assertEqual(owner.tick()["endpoint"]["card_state"], "updating")
                original = scenario.session
                old = next_client.Adapter(scenario.controller, "codex", original)
                self.assertTrue(scenario.replacement(original, "replacement", "claude")["ok"])
                with self.assertRaises(next_controller.EngineeringSessionBlocked):
                    store.publish(old.controller, identity, (scenario.registry / f"adapter-{identity}.producer-key").read_bytes())
                scenario.select_replacement("claude", "replacement")
                resumed = scenario.engineer("resume")
                self.assertEqual(resumed["state"]["flight_id"], identity)
                clock[0] += 1
                self.assertEqual(owner.tick()["endpoint"]["card_state"], "current")
            with self.assertRaisesRegex(next_controller.Blocked, "no longer holds"):
                owner.tick()
            with recovery.RecoveryOwner(runtime, route, SimulatedForward(route)) as replacement:
                restored = replacement.tick(opens.append)
                self.assertEqual(restored["card_url"], route.url)
                self.assertFalse(restored["opening_requested"])
            self.assertEqual(opens, [route.url])
            self.assertEqual(neighbor_path.read_bytes(), neighbor_bytes)
            with self.assertRaisesRegex(next_controller.Blocked, "differs"):
                with recovery.RecoveryOwner(runtime, recovery.ViewingRoute(identity, route.route_id, "other-worker", worker.port, port), transport):
                    pass



    def test_concurrent_neighbors_and_uncertain_opening(self):
        from test_next_card import CardTests
        fixture = CardTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        parent, parent_id = fixture.flight("parent", {"issue": "https://github.com/example/demo/issues/272"})
        helper, helper_id = fixture.flight("helper", {"parent_flight_id": parent_id})
        fixture.publish(parent, parent_id)
        fixture.publish(helper, helper_id)
        runtime = fixture.root / "browser-runtime"
        runtime.mkdir(mode=0o700)
        parent_port, helper_port = unused_port(), unused_port()
        while helper_port == parent_port:
            helper_port = unused_port()
        clock = [1.0]
        with next_card_server.LocalCardHost(fixture.store, browser_port=parent_port) as parent_host, \
                next_card_server.LocalCardHost(fixture.store, browser_port=helper_port) as helper_host:
            route_a = recovery.ViewingRoute.from_worker(parent_host.ensure(parent_id), "fixture", parent_port)
            route_b = recovery.ViewingRoute.from_worker(helper_host.ensure(helper_id), "fixture", helper_port)
            transport_a, transport_b = SimulatedForward(route_a), SimulatedForward(route_b)
            a = recovery.RecoveryOwner(runtime, route_a, transport_a, monotonic=lambda: clock[0], healthy_interval=1)
            b = recovery.RecoveryOwner(runtime, route_b, transport_b, monotonic=lambda: clock[0], healthy_interval=1)
            opened = []
            def uncertain(url):
                opened.append(url)
                raise OSError("Lost native opener reply")
            with a, b, ThreadPoolExecutor(max_workers=2) as pool:
                results = [pool.submit(a.tick, uncertain), pool.submit(b.tick, opened.append)]
                observed = [future.result() for future in results]
                self.assertEqual([item["endpoint"]["flight_id"] for item in observed], [parent_id, helper_id])
                self.assertEqual(observed[0]["opening_result"], "unknown")
                self.assertFalse(a.tick(uncertain)["opening_requested"])
                collision = recovery.ViewingRoute(helper_id, route_b.route_id, "fixture", helper_host.port, parent_port)
                other_runtime = fixture.root / "other-browser-runtime"
                other_runtime.mkdir(mode=0o700)
                with recovery.RecoveryOwner(other_runtime, collision, SimulatedForward(collision)) as foreign:
                    self.assertIsNone(foreign.tick()["endpoint"])
                helper_bytes = fixture.store.path(helper_id).read_bytes()
                transport_a.close()
                transport_a.available = False
                clock[0] += 1
                self.assertIsNone(a.tick(uncertain)["endpoint"])
                self.assertEqual(b.tick()["endpoint"]["flight_id"], helper_id)
                self.assertEqual(fixture.store.path(helper_id).read_bytes(), helper_bytes)
            with recovery.RecoveryOwner(runtime, route_a, SimulatedForward(route_a)) as replacement:
                self.assertEqual(replacement.tick(uncertain)["opening_result"], "unknown")
            self.assertCountEqual(opened, [route_a.url, route_b.url])

    def test_profile_change_and_additional_forwards_fail_closed(self):
        profile = b"hostname fixture.invalid\nuser fixture\nport 22\n"
        with patch.object(recovery.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, profile, b"")):
            digest = recovery.profile_fingerprint("fixture")
        with patch.object(recovery.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, profile + b"localforward 123:localhost:456\n", b"")):
            with self.assertRaisesRegex(next_controller.Blocked, "additional forwards"):
                recovery.profile_fingerprint("fixture")
        identity = "00000000-0000-4000-8000-000000000001"
        route = recovery.ViewingRoute(identity, "a" * 64, "fixture", 12345, 23456, profile_digest=digest)
        with patch.object(recovery, "profile_fingerprint", return_value="b" * 64), patch.object(recovery.subprocess, "Popen") as launch:
            with self.assertRaisesRegex(next_controller.Blocked, "identity changed"):
                recovery.OpenSSHForward(route).start()
            launch.assert_not_called()


    def test_queued_open_is_bounded_and_not_repeated(self):
        scenario = Scenario(self, policy="essential", risk=False)
        state = scenario.start()["state"]
        route = recovery.ViewingRoute(state["flight_id"], "a" * 64, "fixture", 12345, 23456)
        runtime = scenario.area / "opening-runtime"
        runtime.mkdir(mode=0o700)
        queued = threading.Event()
        release = threading.Event()
        finished = threading.Event()
        opens = []
        def opener(url):
            opens.append(url)
            queued.set()
            release.wait(10)
            finished.set()
        class Transport:
            def alive(self):
                return True
            def close(self):
                pass
        try:
            with patch.object(recovery, "probe", return_value={"endpoint_available": True}), patch.object(recovery, "probe_page", return_value=True):
                with recovery.RecoveryOwner(runtime, route, Transport()) as owner:
                    started = time.monotonic()
                    result = owner.tick(opener)
                    self.assertLess(time.monotonic() - started, 4)
                    self.assertTrue(queued.is_set())
                    self.assertEqual(result["opening_result"], "unknown")
                with recovery.RecoveryOwner(runtime, route, Transport()) as replacement:
                    self.assertFalse(replacement.tick(opener)["opening_requested"])
                self.assertEqual(opens, [route.url])
        finally:
            release.set()
            finished.wait(2)

    def test_renderer_through_simulated_transport(self):
        from test_next_card_browser import CHROME, Chromium
        executable = os.environ.get("NEXT_CARD_CHROME") or (str(CHROME) if CHROME.is_file() else shutil.which("chromium") or shutil.which("google-chrome"))
        if not executable or not shutil.which("node"):
            self.skipTest("Local Chromium and Node WebSocket support required")
        scenario = Scenario(self, policy="essential", risk=False)
        result = scenario.start()
        identity = result["state"]["flight_id"]
        store = next_card.CardStore(scenario.registry)
        runtime = scenario.area / "browser-runtime"
        runtime.mkdir(mode=0o700)
        browser = Chromium(executable, scenario.area / "browser-profile", headed=False)
        self.addCleanup(browser.close)
        port = unused_port()
        clock = [1.0]
        opens = []
        def open_browser(url):
            opens.append(url)
            browser.call("open", url=url)
        with next_card_server.LocalCardHost(store, browser_port=port) as worker:
            worker_observation = worker.ensure(identity)
            route = recovery.ViewingRoute.from_worker(worker_observation, "synthetic-worker", port)
            transport = SimulatedForward(route)
            with recovery.RecoveryOwner(runtime, route, transport, monotonic=lambda: clock[0], healthy_interval=1) as owner:
                started = time.monotonic()
                before = owner.tick(open_browser)
                rendered = browser.wait(lambda state: state.get("flight_id") == identity and state["state"] == "current", "first forwarded render")
                first_render = time.monotonic() - started
                self.assertEqual(rendered["revision"], before["endpoint"]["publication_revision"])
                transport.close()
                transport.available = False
                lost = time.monotonic()
                clock[0] += 1
                self.assertIsNone(owner.tick(open_browser)["endpoint"])
                disconnected = browser.wait(lambda state: state["state"] == "disconnected", "forward loss")
                warning_delay = time.monotonic() - lost
                self.assertEqual(disconnected["flight_id"], identity)
                self.assertEqual(disconnected["verdict"], "Pending")
                finished = scenario.progress("implemented")
                transport.available = True
                restored = time.monotonic()
                clock[0] += 1
                after = owner.tick(open_browser)
                endpoint_delay = time.monotonic() - restored
                rendered = browser.wait(lambda state: state["state"] == "current" and state["revision"] == after["endpoint"]["publication_revision"], "same-route recovery")
                render_delay = time.monotonic() - restored
                self.assertEqual(rendered["url"], route.url)
                self.assertEqual(rendered["verdict"], finished["state"]["result"])
                self.assertEqual(opens, [route.url])
                print(f"Synthetic browser: first DOM {first_render:.3f}s; disconnected DOM {warning_delay:.3f}s; restored endpoint {endpoint_delay:.3f}s; restored DOM {render_delay:.3f}s; physical foreground unknown")

    def test_landing_cleanup_interruption_and_history(self):
        scenario = Scenario(self, policy="essential", risk=False)
        scenario.start()
        result = scenario.progress("implemented")
        identity = result["state"]["flight_id"]
        self.assertEqual(result["state"]["result"], "CHECKS_PASSED")
        store = next_card.CardStore(scenario.registry)
        snapshot = store.load(identity)["snapshot"]
        target = "synthetic repository target"
        with self.assertRaises(ValueError):
            lifecycle.prepare_landing(scenario.controller, identity, target, scenario.keys["CODE"])
        changed_path = os.environ["PATH"] + os.pathsep + "/usr/bin"
        with patch.dict(os.environ, {"PATH": changed_path}):
            self.assertEqual(store.view(identity)["current"]["result"], "CHECKS_PASSED")
            with self.assertRaises(next_controller.Blocked):
                lifecycle.prepare_landing(scenario.controller, identity, target, scenario.keys["OWNER"])
        lifecycle.prepare_landing(scenario.controller, identity, target, scenario.keys["OWNER"])
        self.assertEqual(store.view(identity)["state"], "paused")
        self.assertIsNone(store.view(identity)["current"])
        self.assertEqual(lifecycle.status(store, identity)["landing"], "prepared")
        self.assertEqual(lifecycle.verify_delivery_basis(scenario.controller, identity)["candidate"], result["state"]["candidate"])
        with patch.dict(os.environ, {"PATH": changed_path}):
            with self.assertRaises(next_controller.Blocked):
                lifecycle.verify_delivery_basis(scenario.controller, identity)
        edit = scenario.root / "late-edit.txt"
        edit.write_text("changed after preparation")
        with self.assertRaises(next_controller.Blocked):
            lifecycle.verify_delivery_basis(scenario.controller, identity)
        edit.unlink()
        receipt = {"flight_id": identity, "target": target, "candidate": result["state"]["candidate"],
                   "reference": "Synthetic trusted host receipt", "delivered": True}
        with self.assertRaises(next_controller.Blocked):
            lifecycle.reconcile_landing(store, identity, lambda _: {**receipt, "flight_id": "wrong"}, scenario.keys["OWNER"])
        with self.assertRaises(next_controller.Blocked):
            lifecycle.cleanup(store, identity, None, scenario.keys["OWNER"])
        with self.assertRaises(ValueError):
            lifecycle.reconcile_landing(store, identity, lambda _: self.fail("Untrusted observer"), scenario.keys["CODE"])
        lifecycle.reconcile_landing(store, identity, lambda _: None, scenario.keys["OWNER"])
        lifecycle.reconcile_landing(store, identity, lambda _: receipt, scenario.keys["OWNER"])
        lifecycle.reconcile_landing(store, identity, lambda _: self.fail("Duplicate delivery observation"), scenario.keys["OWNER"])
        self.assertEqual(lifecycle.status(store, identity)["landing"], "confirmed")
        self.assertEqual(lifecycle.status(store, identity)["cleanup"], "not-authorized")
        resource = {"flight_id": identity, "kind": "checkout", "machine": "synthetic-worker", "generation": "fixture-1",
                    "locator": str(scenario.controller.root), "disposable": True}
        other = {**resource, "kind": "forward", "machine": "synthetic-browser", "generation": "fixture-2", "locator": "loopback fixture"}
        with self.assertRaises(next_controller.Blocked):
            lifecycle.authorize_cleanup(store, identity, [{**other, "flight_id": "neighbor"}], scenario.keys["OWNER"])
        with self.assertRaisesRegex(next_controller.Blocked, "retained Registry"):
            lifecycle.authorize_cleanup(store, identity, [{**resource, "kind": "scratch", "locator": str(scenario.registry)}], scenario.keys["OWNER"])
        lifecycle.authorize_cleanup(store, identity, [resource, other], scenario.keys["OWNER"])
        with self.assertRaises(next_controller.Blocked):
            lifecycle.authorize_cleanup(store, identity, [other], scenario.keys["OWNER"])

        class Runtime:
            def __init__(self):
                self.owned = {"fixture-1", "fixture-2"}
                self.releases = []
                self.original_forward_absent = False

            def inspect(self, item):
                if item["generation"] == "fixture-2":
                    return "absent" if self.original_forward_absent else "foreign"  # Reused endpoint is outside this grant.
                return "owned" if item["generation"] in self.owned else "absent"

            def release(self, item):
                self.releases.append(item["generation"])
                self.owned.remove(item["generation"])
                shutil.rmtree(scenario.root)  # Exact disposable fixture, no real checkout.
                raise OSError("Synthetic lost cleanup reply")

        runtime = Runtime()
        with self.assertRaises(OSError):
            lifecycle.cleanup(store, identity, runtime, scenario.keys["OWNER"])
        self.assertEqual(lifecycle.status(store, identity)["cleanup"], "unresolved")
        lifecycle.cleanup(store, identity, runtime, scenario.keys["OWNER"])
        lifecycle.cleanup(store, identity, runtime, scenario.keys["OWNER"])
        self.assertEqual(runtime.releases, ["fixture-1"])
        self.assertEqual(lifecycle.status(store, identity)["cleanup"], "unresolved")
        runtime.original_forward_absent = True
        lifecycle.cleanup(store, identity, runtime, scenario.keys["OWNER"])
        self.assertEqual(lifecycle.status(store, identity)["cleanup"], "complete")
        self.assertEqual(runtime.releases, ["fixture-1"])
        history = next_card.CardStore(scenario.registry).view(identity)
        self.assertEqual(history["state"], "paused")
        self.assertIn("Landing confirmed", history["warning"])
        self.assertEqual(history["last_coherent"], snapshot["data"])
        self.assertIsNone(history["current"])

    def test_cancel_preparation_requires_non_delivery_and_owner(self):
        scenario = Scenario(self, policy="essential", risk=False)
        scenario.start()
        result = scenario.progress("implemented")
        identity = result["state"]["flight_id"]
        store = next_card.CardStore(scenario.registry)
        lifecycle.prepare_landing(scenario.controller, identity, "fixture-target", scenario.keys["OWNER"])
        with self.assertRaises(next_controller.Blocked):
            lifecycle.cancel_preparation(store, identity, lambda _: None, scenario.keys["OWNER"])
        receipt = {"flight_id": identity, "target": "fixture-target", "candidate": result["state"]["candidate"],
                   "reference": "Synthetic absence proof", "delivered": False}
        with self.assertRaises(ValueError):
            lifecycle.cancel_preparation(store, identity, lambda _: receipt, scenario.keys["CODE"])
        lifecycle.cancel_preparation(store, identity, lambda _: receipt, scenario.keys["OWNER"])
        self.assertEqual(scenario.engineer("resume")["state"]["stage"], "PR_MERGE")
        self.assertEqual(lifecycle.status(store, identity)["landing"], "not-prepared")
        self.assertEqual(store.view(identity)["state"], "current")
