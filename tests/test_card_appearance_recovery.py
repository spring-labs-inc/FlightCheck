"""Card appearance treats an unavailable committed preference as unknown."""

from contextlib import contextmanager
import json
import time
import unittest
from urllib.parse import urlsplit

import test_omarchy_card as appearance_tests
from test_settings_authorization import Fixture


class CardAppearanceRecoveryTests(Fixture, unittest.TestCase):
    setUp = appearance_tests.OmarchyCardTests.setUp
    listener = appearance_tests.OmarchyCardTests.listener
    write_palette = appearance_tests.OmarchyCardTests.write_palette
    endpoint = appearance_tests.OmarchyCardTests.endpoint

    @contextmanager
    def missing(self, path):
        temporary = path.with_name(path.name + ".fixture-saved")
        path.rename(temporary)
        try:
            yield
        finally:
            temporary.rename(path)

    def verified_navigation(self, root, service, route, snapshot, identifier, status):
        from flightcheck_cli import settings
        worker_origin = urlsplit(route).scheme + "://" + urlsplit(route).netloc
        service.authority.register(identifier, "http://127.0.0.1:49001",
                                   "http://127.0.0.1:49001/fixed-opener", time.time() + 300,
                                   entry_origin=worker_origin)
        lease_only = status()
        self.assertTrue(lease_only["browser_settings_enabled"])
        self.assertNotIn("browser_settings_url", lease_only)
        self.assertIn("settings_unavailable_reason", lease_only)
        self.assertEqual(lease_only["card_appearance"]["colors"]["canvas"], "#eff1f5")
        # Use the normal publisher integration, which starts a real project
        # listener with a verified private endpoint and registers its origin.
        prepared = settings.prepare_card_settings(root, snapshot.parent, "local", route)
        self.assertEqual(prepared["status"], "available")
        endpoint = json.loads((settings.tx.directory(root) / "settings/endpoint.json").read_bytes())
        observed = status()
        self.assertTrue(observed["browser_settings_enabled"])
        self.assertEqual(observed["browser_settings_url"],
                         "http://127.0.0.1:" + str(endpoint["port"]) + endpoint["route"])
        self.assertNotIn("settings_unavailable_reason", observed)
        return observed

    def test_http_retains_committed_theme_when_preference_is_unknown(self):
        self.write_palette("#112233", "#eeeeee")
        with self.config_fixture(runtime_cleanup=True) as (_, root, engine, _, _, _), self.listener() as (route, snapshot):
            service = self.service(engine, root)
            self.save(service, {"card_theme": "catppuccin-latte"})
            route_path = snapshot.with_name("reply-route.json")
            valid_route = {"task": "appearance-test", "checkout": str(root), "host_url": route}
            status = lambda: json.loads(self.endpoint(route + "status.json")[0])
            css = lambda: self.endpoint(route + "appearance.css")[0]
            original = snapshot.read_bytes()

            # The normal low-level standalone publication can follow its system.
            self.assertEqual(status()["card_appearance"]["colors"]["canvas"], "#112233")
            route_path.write_text(json.dumps(valid_route))
            self.assertEqual(status()["card_appearance"]["colors"]["canvas"], "#eff1f5")
            self.assertIn("--canvas: #eff1f5", css())

            def unknown():
                data = status()
                self.assertNotIn("card_appearance", data)
                self.assertNotIn("card_theme", data)
                self.assertEqual(data["task"], "appearance-test")
                self.assertEqual(data["candidate"], "candidate-test")
                self.assertEqual(css(), ":root { color-scheme: dark; }\n")
                self.assertEqual(snapshot.read_bytes(), original)

            # Card Settings engine fails before the canonical status reader.
            with self.missing(root / ".flightcheck/install.py"):
                unknown()
            self.assertEqual(status()["card_appearance"]["colors"]["canvas"], "#eff1f5")

            # Once a valid configured route has been observed, complete
            # disappearance is an outage, not a new standalone publication.
            with self.missing(route_path):
                unknown()
                self.assertFalse(status()["browser_settings_enabled"])
                self.assertNotIn("browser_settings_url", status())
            self.assertEqual(status()["card_appearance"]["colors"]["canvas"], "#eff1f5")

            # Missing data in a previously configured project is unavailable.
            with self.missing(root / ".flightcheck/project.json"):
                unknown()
            self.assertEqual(status()["card_appearance"]["colors"]["canvas"], "#eff1f5")

            # An existing malformed configuration path is also unavailable.
            configuration = root / ".flightcheck"
            with self.missing(configuration):
                configuration.symlink_to(self.home / "missing-settings")
                try:
                    unknown()
                finally:
                    configuration.unlink()

            # Confirm a valid route can see its legitimate existing Settings
            # connection before trying malformed and mismatched route metadata.
            authority = service.authority
            connected = self.verified_navigation(root, service, route, snapshot, "fixture-editing", status)
            self.assertTrue(connected["browser_settings_enabled"])
            self.assertIn("browser_settings_url", connected)

            # Existing wrong or unreadable routes are different from no route.
            original_route = route_path.read_bytes()
            try:
                for broken in ('{"checkout":', json.dumps({**valid_route, "task": "different-task"}),
                               json.dumps({**valid_route, "host_url": "http://127.0.0.1:1/task/appearance-test/"})):
                    route_path.write_text(broken)
                    unknown()
                    data = status()
                    self.assertFalse(data["browser_settings_enabled"])
                    self.assertNotIn("browser_settings_url", data)
                    self.assertNotIn("project", data)
                route_path.unlink()
                route_path.symlink_to(self.home / "missing-route.json")
                unknown()
            finally:
                if route_path.is_symlink():
                    route_path.unlink()
                route_path.write_bytes(original_route)
            self.assertEqual(status()["card_appearance"]["colors"]["canvas"], "#eff1f5")

            # A failure of the editing-context lookup cannot erase the already
            # verified canonical preference. No real browser profile is used.
            authority_bytes = authority.path.read_bytes()
            authority.path.write_text("{malformed fixture authority")
            try:
                data = status()
                self.assertEqual(data["card_appearance"]["colors"]["canvas"], "#eff1f5")
                self.assertFalse(data["browser_settings_enabled"])
                self.assertNotIn("browser_settings_url", data)
            finally:
                authority.path.write_bytes(authority_bytes)

            # A genuinely unconfigured, recorded project still follows its
            # supported system instead of being treated as an unknown save.
            bare = self.home / "unconfigured"
            bare.mkdir()
            self.config_git(bare, "init", "-q", "-b", "trunk")
            route_path.write_text(json.dumps({**valid_route, "checkout": str(bare)}))
            self.assertEqual(status()["card_appearance"]["colors"]["canvas"], "#112233")
            route_path.write_bytes(original_route)
            self.assertEqual(status()["card_appearance"]["colors"]["canvas"], "#eff1f5")

            self.save(service, {"card_theme": "system"})
            self.palette.unlink()
            self.assertIsNone(status()["card_appearance"])
            self.assertEqual(css(), ":root { color-scheme: dark; }\n")
            self.assertEqual(snapshot.read_bytes(), original)

    def test_registered_card_without_route_is_not_standalone(self):
        self.write_palette("#112233", "#eeeeee")
        with self.listener() as (route, snapshot):
            standalone = json.loads(self.endpoint(route + "status.json")[0])
            self.assertEqual(standalone["card_appearance"]["colors"]["canvas"], "#112233")

        # On a restarted listener, the existing private registration still
        # distinguishes this card from a never-registered standalone example.
        monitor = self.home / "monitor.json"
        monitor.write_text(json.dumps({"task": "appearance-test", "checkout": str(self.home),
                                       "directory": str(self.home), "token": "synthetic-monitor"}))
        with self.listener() as (route, snapshot):
            data = json.loads(self.endpoint(route + "status.json")[0])
            self.assertNotIn("card_appearance", data)
            self.assertFalse(data["browser_settings_enabled"])
            self.assertEqual(self.endpoint(route + "appearance.css")[0], ":root { color-scheme: dark; }\n")

    def test_http_stays_unknown_when_observed_project_config_directory_disappears(self):
        self.write_palette("#112233", "#eeeeee")
        with self.config_fixture(runtime_cleanup=True) as (_, root, engine, _, _, _), self.listener() as (route, snapshot):
            service = self.service(engine, root)
            self.save(service, {"card_theme": "catppuccin-latte"})
            route_path = snapshot.with_name("reply-route.json")
            bound = {"task": "appearance-test", "checkout": str(root), "host_url": route}
            status = lambda: json.loads(self.endpoint(route + "status.json")[0])
            css = lambda: self.endpoint(route + "appearance.css")[0]
            original = snapshot.read_bytes()

            self.assertEqual(status()["card_appearance"]["colors"]["canvas"], "#112233",
                             "Never-bound standalone follows its system")
            route_path.write_text(json.dumps(bound))
            prior = self.verified_navigation(root, service, route, snapshot, "fixture-directory-outage", status)
            self.assertEqual(prior["card_appearance"]["colors"]["canvas"], "#eff1f5")
            self.assertTrue(prior["browser_settings_enabled"])
            self.assertIn("browser_settings_url", prior)
            self.assertIn("--canvas: #eff1f5", css())
            owned_route = route_path.read_bytes()

            def verify_directory_outage():
                directory = root / ".flightcheck"
                with self.missing(directory):
                    self.assertFalse(directory.exists())
                    self.assertFalse(directory.is_symlink())
                    data = status()
                    self.assertNotIn("card_appearance", data)
                    self.assertNotIn("card_theme", data)
                    self.assertFalse(data["browser_settings_enabled"])
                    self.assertNotIn("browser_settings_url", data)
                    self.assertEqual((data["task"], data["candidate"]), (prior["task"], prior["candidate"]))
                    self.assertEqual(css(), ":root { color-scheme: dark; }\n")
                    self.assertEqual(route_path.read_bytes(), owned_route)
                    self.assertEqual(snapshot.read_bytes(), original)
                restored = status()
                self.assertEqual(restored["card_appearance"], prior["card_appearance"])
                self.assertEqual(restored["browser_settings_url"], prior["browser_settings_url"])
                self.assertTrue(restored["browser_settings_enabled"])

            verify_directory_outage()
            # A distinct genuine unconfigured checkout is a separate case, not
            # loss of the previously observed configuration in the same checkout.
            bare = self.home / "truly-unconfigured"
            bare.mkdir()
            self.config_git(bare, "init", "-q", "-b", "trunk")
            route_path.write_text(json.dumps({**bound, "checkout": str(bare)}))
            self.assertEqual(status()["card_appearance"]["colors"]["canvas"], "#112233")
            route_path.write_bytes(owned_route)
            self.assertEqual(status()["card_appearance"], prior["card_appearance"])
            verify_directory_outage()
