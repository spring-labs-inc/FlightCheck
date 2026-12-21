"""Committed appearance and exact Settings navigation through live loopback fixtures."""

from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
import socket
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import test_card_appearance_recovery as appearance_recovery
import test_omarchy_card as appearance_tests


class SettingsNavigationRecoveryTests(appearance_recovery.Fixture, unittest.TestCase):
    setUp = appearance_recovery.CardAppearanceRecoveryTests.setUp
    listener = appearance_recovery.CardAppearanceRecoveryTests.listener
    write_palette = appearance_recovery.CardAppearanceRecoveryTests.write_palette
    endpoint = appearance_recovery.CardAppearanceRecoveryTests.endpoint
    verified_navigation = appearance_recovery.CardAppearanceRecoveryTests.verified_navigation

    def card_status(self, route, browser_origin=None):
        parsed = urlsplit(route)
        headers = {"Host": urlsplit(browser_origin).netloc} if browser_origin else {}
        connection = HTTPConnection(parsed.hostname, parsed.port, timeout=4)
        try:
            connection.request("GET", parsed.path + "status.json", headers=headers)
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            return json.loads(response.read())
        finally:
            connection.close()

    @contextmanager
    def running(self, server):
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            server.server_close()
            thread.join(3)
            self.assertFalse(thread.is_alive(), "Disposable fixture listener did not stop")

    @contextmanager
    def forwarded_context(self, worker_url):
        """Bounded relay for the real connector's read-only Settings probe only."""
        worker = urlsplit(worker_url)
        context_path = worker.path + "api/context"

        class ContextRelay(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path != context_path:
                    self.send_error(404)
                    return
                connection = HTTPConnection("127.0.0.1", worker.port, timeout=2)
                try:
                    connection.request("GET", context_path, headers={"Host": self.headers["Host"], "Origin": self.headers["Origin"]})
                    response = connection.getresponse()
                    body = response.read()
                    self.send_response(response.status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                finally:
                    connection.close()

            def log_message(self, *args):
                pass

        with self.running(ThreadingHTTPServer(("127.0.0.1", 0), ContextRelay)) as server:
            yield "http://127.0.0.1:" + str(server.server_port) + worker.path

    def register_forward(self, area, root, worker_url, browser_url, entry_origin):
        """Exercise actual connector registration and actual worker CLI over local fixture RPC."""
        assets = appearance_tests.PRODUCT / "status-card"
        sys.path.insert(0, str(assets))
        self.addCleanup(lambda: sys.path.remove(str(assets)))
        spec = importlib.util.spec_from_file_location("navigation_fixture_connector", assets / "connect.py")
        connect = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(connect)
        worker, browser = urlsplit(worker_url), urlsplit(browser_url)
        args = SimpleNamespace(ssh="fixture-only", checkout=str(root), settings_entry_origin=entry_origin)

        def private_fixture_rpc(_args, action, **values):
            values.pop("_timeout", None)
            result = subprocess.run([sys.executable, "-B", str(root / ".flightcheck/install.py"), "settings", str(root),
                                     "--connector-action", action], cwd=root, input=json.dumps(values),
                                    capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, "Fixture worker rejected connector " + action)
            return json.loads(result.stdout)

        with patch.object(connect, "settings_remote", private_fixture_rpc), patch.object(connect, "connection_state", lambda: area / "browser-state"):
            connector = connect.SettingsConnection(args)
            self.assertEqual(connector.initial["host_url"], worker_url)
            self.assertNotEqual(worker.port, browser.port)
            self.assertTrue(connect.settings_probe(browser_url, connector.project))
            connector.record = {"schema": 1, "project": connector.project, "identity": connector.identity,
                                "connection_id": "fixture-forwarded-connection", "local_port": browser.port,
                                "remote_port": worker.port, "origin": browser.scheme + "://" + browser.netloc,
                                "settings_path": browser.path, "settings_url": browser_url,
                                "recovery_url": browser.scheme + "://" + browser.netloc + "/settings/open",
                                "expires_at": time.time() + 300}
            # Represents the already-running disposable relay; the connector's
            # ordinary reuse branch must still observe its real HTTP context.
            connector.process = SimpleNamespace(poll=lambda: None)
            connector._ensure_forward()
            connector._register()

    def test_verified_local_and_forwarded_destinations_ignore_unrelated_newer_leases(self):
        self.write_palette("#112233", "#eeeeee")
        with self.config_fixture(runtime_cleanup=True) as (area, root, engine, _, _, _), self.listener() as (route, snapshot):
            service = self.service(engine, root)
            self.save(service, {"card_theme": "catppuccin-latte"})
            snapshot.with_name("reply-route.json").write_text(json.dumps({"task": "appearance-test", "checkout": str(root), "host_url": route}))
            status = lambda: self.card_status(route)
            local = self.verified_navigation(root, service, route, snapshot, "prior-local-lease", status)
            local_url = local["browser_settings_url"]
            card = urlsplit(route)
            local_entry = card.scheme + "://" + card.netloc
            forwarded_entry = "http://localhost:" + str(card.port)

            with self.forwarded_context(local_url) as browser_url:
                self.register_forward(area, root, local_url, browser_url, forwarded_entry)
                forwarded = self.card_status(route, forwarded_entry)
                self.assertEqual(forwarded["browser_settings_url"], browser_url)
                self.assertEqual(forwarded["card_appearance"], local["card_appearance"])
                # These are independent, newer private connections with no
                # verified relationship to the actual project listener.
                with socket.socket() as wrong_local, socket.socket() as wrong_forwarded:
                    wrong_local.bind(("127.0.0.1", 0))
                    wrong_forwarded.bind(("127.0.0.1", 0))
                    local_other = "http://127.0.0.1:" + str(wrong_local.getsockname()[1])
                    forwarded_other = "http://127.0.0.1:" + str(wrong_forwarded.getsockname()[1])
                    service.authority.register("unrelated-local-connection", local_other,
                        local_other + urlsplit(local_url).path + "api/reconnect", time.time() + 300,
                        local=True, entry_origin=local_entry)
                    service.authority.register("unrelated-forwarded-connection", forwarded_other,
                        forwarded_other + "/settings/open", time.time() + 300, entry_origin=forwarded_entry)
                    observed = {"local": status().get("browser_settings_url"),
                                "forwarded": self.card_status(route, forwarded_entry).get("browser_settings_url")}
                    self.assertEqual(observed, {"local": local_url, "forwarded": browser_url})

    def test_malformed_listener_response_preserves_verified_theme_and_revision(self):
        self.write_palette("#112233", "#eeeeee")
        with self.config_fixture() as (_, root, engine, _, _, _), self.listener() as (route, snapshot):
            from flightcheck_cli import settings
            service = self.service(engine, root)
            self.save(service, {"card_theme": "catppuccin-latte"})
            snapshot.with_name("reply-route.json").write_text(json.dumps({"task": "appearance-test", "checkout": str(root), "host_url": route}))
            project = settings.Settings(engine, root, reference="Fixture canonical project settings listener")

            class DamagedResponse(settings.Handler):
                def do_GET(self):
                    if self.path != self.server.route + "api/context" or self.server.damage is None:
                        super().do_GET()
                        return
                    body = self.server.damage[0]
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body) + self.server.damage[1]))
                    self.end_headers()
                    self.wfile.write(body)
                    self.close_connection = True

            server = settings.project_server(project, appearance_tests.PRODUCT / "status-card")
            server.RequestHandlerClass = DamagedResponse
            server.damage = None
            with self.running(server):
                endpoint_state = settings.tx.private_dir(settings.tx.directory(root) / "settings")
                settings.tx.atomic(endpoint_state / "endpoint.json", settings.encoded({"pid": os.getpid(),
                                   "port": server.server_port, "route": server.route, "project": project.project}))
                origin = "http://127.0.0.1:" + str(server.server_port)
                card = urlsplit(route)
                project.authority.register("damaged-response-control", origin, origin + server.route + "api/reconnect",
                                           time.time() + 300, local=True, entry_origin=card.scheme + "://" + card.netloc)
                prior = self.card_status(route)
                self.assertEqual(prior["browser_settings_url"], origin + server.route)
                self.assertEqual(prior["card_appearance"]["colors"]["canvas"], "#eff1f5")
                self.assertTrue(prior["configuration_revision"])
                prior_css = self.endpoint(route + "appearance.css")[0]
                self.assertIn("--canvas: #eff1f5", prior_css)
                for name, damage in (("array", (b"[]", 0)), ("null", (b"null", 0)),
                                     ("incomplete-body", (b'{"project":', 40))):
                    with self.subTest(response=name):
                        server.damage = damage
                        observed = self.card_status(route)
                        self.assertEqual(observed["configuration_revision"], prior["configuration_revision"])
                        self.assertEqual(observed["card_appearance"], prior["card_appearance"])
                        self.assertNotIn("browser_settings_url", observed)
                        self.assertIn("settings_unavailable_reason", observed)
                        self.assertEqual(self.endpoint(route + "appearance.css")[0], prior_css)
                server.damage = None
                recovered = self.card_status(route)
                self.assertEqual(recovered["browser_settings_url"], prior["browser_settings_url"])
                self.assertEqual(recovered["card_appearance"], prior["card_appearance"])
